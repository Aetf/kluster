"""`backup-bucket hide`, of a prefix and of a timeline, against a local S3 server, `s3_server`'s, with the pinned `rclone`; and what it refuses before that.

The buckets are versioned buckets of the server, one for each bucket a backup
family is in and named as it is, which `rclone` reaches over S3 with the
remote `kluster.lib.bucket` configures: only the endpoint, the server's, and
the key, one it holds, differ from what a run against B2 hands it. What the
hide left is read off the server itself rather than through `rclone`.
"""

from __future__ import annotations

import io
import json
import re
import subprocess
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pinned_tools
import pytest
import s3_server
from moto.core.models import DEFAULT_ACCOUNT_ID
from moto.s3.models import s3_backends

from kluster import conventions
from kluster.lib import Refused
from kluster.scripts.backup_bucket import archive, cli, hide, rclone, timeline
from kluster.scripts.credentials import b2, oci_recovery, sealing

NAMESPACE = 'ledger'
VOLSYNC, BARMAN = conventions.BackupFamily.VOLSYNC, conventions.BackupFamily.BARMAN


@pytest.fixture(name='server')
def server_fixture(monkeypatch: pytest.MonkeyPatch) -> Iterator[s3_server.S3Server]:
    pinned_tools.require(rclone.RCLONE)
    # The loopback is reached directly, whatever proxy the environment names.
    monkeypatch.setenv('no_proxy', s3_server.HOST)
    monkeypatch.setenv('NO_PROXY', s3_server.HOST)
    with s3_server.serving() as server:
        for bucket in {family.bucket for family in conventions.BackupFamily}:
            server.bucket(bucket)
        yield server


def _environment(server: s3_server.S3Server) -> dict[str, str]:
    """rclone's environment as the command builds it, with the server's endpoint and key."""
    built = rclone.environment(b2.AppKey(key_id=server.key.id, key=server.key.secret))
    return {
        name: server.endpoint if value == conventions.B2_ACCOUNT.s3_endpoint else value for name, value in built.items()
    }


def _current(family: conventions.BackupFamily) -> list[str]:
    """The names in the family's bucket whose current version is no delete marker."""
    backend = s3_backends[DEFAULT_ACCOUNT_ID]['aws']
    keys, *_ = backend.list_objects(backend.get_bucket(family.bucket), '', None, None, 1000)
    return sorted(key.name for key in keys)


def _stored(family: conventions.BackupFamily) -> list[tuple[str, str]]:
    """Every version stored in the family's bucket, current or not, delete markers aside, by name and version id."""
    versions, *_ = s3_backends[DEFAULT_ACCOUNT_ID]['aws'].list_object_versions(family.bucket, prefix='')
    return sorted((version.name, str(version.version_id)) for version in versions)


def test_the_hide_leaves_every_version_stored_and_nothing_current_under_its_prefixes_alone(
    server: s3_server.S3Server,
) -> None:
    repository = conventions.repo_path(VOLSYNC, NAMESPACE, 'data')
    archive = conventions.repo_path(BARMAN, NAMESPACE, 'db')
    objects = [
        f'{repository}/config',
        # A second version of one name: a non-current version survives the hide too.
        f'{repository}/data/00/00aa',
        f'{repository}/data/00/00aa',
        f'{repository}/snapshots/5f1e',
    ]
    archived = [
        f'{archive}/wals/0000000100000000/000000010000000000000001',
        f'{archive}/base/20261205T030000/data.tar',
    ]
    # One name extends the claim's last part, and one is its path without
    # the separator: neither is under the repository.
    beside = [f'{conventions.repo_path(VOLSYNC, NAMESPACE, "data-cache")}/config', repository]
    for name in [*objects, *beside]:
        server.put(VOLSYNC.bucket, name, b'a version')
    for name in archived:
        server.put(BARMAN.bucket, name, b'a version')
    stored = {family: _stored(family) for family in (VOLSYNC, BARMAN)}
    environment = _environment(server)

    for prefix in hide.prefixes(NAMESPACE, claims=['data'], databases=['db']):
        _ = hide.hide(prefix, environment)

    assert {family: _stored(family) for family in stored} == stored
    assert (_current(VOLSYNC), _current(BARMAN)) == (sorted(beside), [])


def _kubectl(returncode: int, stdout: str = '', stderr: str = '') -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(['kubectl'], returncode, stdout, stderr)


def _cluster_list(*entries: object) -> str:
    return json.dumps({'apiVersion': 'v1', 'kind': 'List', 'items': list(entries)})


def _guard(read: subprocess.CompletedProcess[str]) -> Callable[[], object]:
    """The guard's reading of `kubectl`'s run."""
    return lambda: hide.namespace_gone(NAMESPACE, read)


def _cluster_guard(read: subprocess.CompletedProcess[str], *, server_name: str = 'db') -> Callable[[], object]:
    """The reading of `kubectl`'s run by the guard of a timeline."""
    return lambda: hide.cluster_gone(NAMESPACE, server_name, read)


def _command(*arguments: str) -> Callable[[], object]:
    """The command's reading of `hide` with `arguments`."""
    return lambda: cli.arguments(['hide', NAMESPACE, *arguments])


def _claim(name: str) -> Callable[[], object]:
    """The command's reading of `--claim name`."""
    return lambda: cli.build_parser().parse_args(['hide', NAMESPACE, '--claim', name])


@pytest.mark.parametrize(
    ('act', 'refused', 'named'),
    [
        pytest.param(_guard(_kubectl(0, f'namespace/{NAMESPACE}\n')), True, NAMESPACE, id='the namespace exists'),
        pytest.param(_guard(_kubectl(0)), False, NAMESPACE, id='the namespace is gone'),
        pytest.param(
            _guard(_kubectl(1, stderr='The connection to the server was refused\n')),
            True,
            NAMESPACE,
            id='the cluster could not be read',
        ),
        pytest.param(_claim(''), True, "''", id='an empty name, which addresses the whole family prefix'),
        pytest.param(_claim('../data'), True, "'../data'", id='a name that is no Kubernetes name'),
        pytest.param(_claim('data-cache'), False, 'data-cache', id='a Kubernetes name'),
        pytest.param(
            _cluster_guard(
                _kubectl(
                    0,
                    _cluster_list(
                        {
                            'metadata': {'name': 'db'},
                            'spec': {
                                'plugins': [
                                    {
                                        'name': 'barman-cloud.cloudnative-pg.io',
                                        'isWALArchiver': True,
                                        'parameters': {'barmanObjectName': 'db-backup', 'serverName': 'db'},
                                    }
                                ]
                            },
                        }
                    ),
                )
            ),
            True,
            'db',
            id="a timeline's database stands",
        ),
        pytest.param(_cluster_guard(_kubectl(0, _cluster_list())), False, 'db', id="a timeline's database is gone"),
        pytest.param(
            _command('--database', 'db', '--timeline', '10'), True, "'10'", id='a timeline that may be a decimal number'
        ),
        pytest.param(
            _command('--database', 'db', '--timeline', '0000000A', '--live'),
            True,
            '--live',
            id='a timeline past its guard',
        ),
        pytest.param(
            _command('--database', 'db', '--database', 'other', '--timeline', '0000000A'),
            True,
            '--timeline',
            id='a timeline of two databases',
        ),
        pytest.param(_command('--database', 'db', '--timeline', '0000000A'), False, 'db', id='a timeline of one'),
    ],
)
def test_the_hide_proceeds_only_on_names_it_can_address_where_kubectl_read_nothing_that_writes_there(
    act: Callable[[], object], refused: bool, named: str, capsys: pytest.CaptureFixture[str]
) -> None:
    if refused:
        with pytest.raises((Refused, SystemExit)) as caught:
            _ = act()
        assert named in f'{caught.value} {capsys.readouterr().err}'
    else:
        _ = act()


@pytest.mark.parametrize(
    ('server_name', 'entries', 'standing'),
    [
        pytest.param(
            'immich-db-pg19',
            [
                {
                    'metadata': {'name': 'immich-db'},
                    'spec': {
                        'plugins': [
                            {
                                'name': 'barman-cloud.cloudnative-pg.io',
                                'isWALArchiver': True,
                                'parameters': {'barmanObjectName': 'immich-db-backup', 'serverName': 'immich-db-pg19'},
                            }
                        ]
                    },
                }
            ],
            ('immich-db', 'immich-db-pg19'),
            id='standing Cluster with distinct serverName matches target',
        ),
        pytest.param(
            'immich-db',
            [
                {
                    'metadata': {'name': 'immich-db'},
                    'spec': {
                        'plugins': [
                            {
                                'name': 'barman-cloud.cloudnative-pg.io',
                                'isWALArchiver': True,
                                'parameters': {'barmanObjectName': 'immich-db-backup', 'serverName': 'immich-db-pg19'},
                            }
                        ]
                    },
                }
            ],
            (),
            id='standing Cluster with matching metadata.name archives under a different serverName',
        ),
        pytest.param(
            'db',
            [
                {
                    'metadata': {'name': 'db'},
                    'spec': {
                        'plugins': [
                            {
                                'name': 'barman-cloud.cloudnative-pg.io',
                                'isWALArchiver': True,
                                'parameters': {'barmanObjectName': 'db-backup'},
                            }
                        ]
                    },
                }
            ],
            ('db',),
            id='standing Cluster with omitted serverName defaults to metadata.name',
        ),
        pytest.param(
            'db',
            [
                {
                    'metadata': {'name': 'db'},
                    'spec': {'plugins': [{'name': 'barman-cloud.cloudnative-pg.io', 'isWALArchiver': True}]},
                }
            ],
            ('db',),
            id='standing Cluster with omitted plugin parameters defaults to metadata.name',
        ),
        pytest.param(
            'db',
            [
                {
                    'metadata': {'name': 'db'},
                    'spec': {
                        'plugins': [
                            {'name': 'other-plugin', 'isWALArchiver': False, 'parameters': {'serverName': 'db'}}
                        ]
                    },
                },
                {'metadata': {'name': 'db-drill'}, 'spec': {}},
            ],
            (),
            id='Clusters without an active WAL archiver do not block',
        ),
        pytest.param(
            'db-pg19',
            [
                {
                    'metadata': {'name': 'other-db'},
                    'spec': {'plugins': [{'isWALArchiver': True, 'parameters': {'serverName': 'other-db'}}]},
                },
                {
                    'metadata': {'name': 'db'},
                    'spec': {
                        'plugins': [
                            {'isWALArchiver': False, 'parameters': {'serverName': 'ignored'}},
                            {'isWALArchiver': True, 'parameters': {'serverName': 'db-pg19'}},
                        ]
                    },
                },
            ],
            ('db', 'db-pg19'),
            id='multiple Clusters and plugins: WAL archiver matching target refuses',
        ),
    ],
)
def test_the_timeline_guard_matches_by_wal_archiver_server_name_rather_than_cluster_name(
    server_name: str, entries: list[object], standing: tuple[str, ...]
) -> None:
    read = _kubectl(0, _cluster_list(*entries))
    if standing:
        with pytest.raises(Refused) as caught:
            hide.cluster_gone(NAMESPACE, server_name, read)
        for token in standing:
            assert token in str(caught.value)
    else:
        hide.cluster_gone(NAMESPACE, server_name, read)


@pytest.mark.parametrize(
    'read',
    [
        pytest.param(_kubectl(1, stderr='The connection to the server was refused\n'), id='kubectl exited non-zero'),
        pytest.param(_kubectl(0, '{not json'), id='unreadable JSON'),
        pytest.param(_kubectl(0, ''), id='empty stdout'),
        pytest.param(_kubectl(0, '[]'), id='top-level JSON is not an object'),
        pytest.param(_kubectl(0, json.dumps({'kind': 'List'})), id='missing items list'),
        pytest.param(_kubectl(0, _cluster_list('not-an-object')), id='Cluster entry is not an object'),
        pytest.param(_kubectl(0, _cluster_list({'metadata': {}, 'spec': {}})), id='missing metadata.name'),
        pytest.param(_kubectl(0, _cluster_list({'metadata': {'name': 'db'}})), id='missing spec'),
        pytest.param(
            _kubectl(0, _cluster_list({'metadata': {'name': 'db'}, 'spec': {'plugins': {}}})),
            id='spec.plugins is not a list',
        ),
        pytest.param(
            _kubectl(0, _cluster_list({'metadata': {'name': 'db'}, 'spec': {'plugins': [{'isWALArchiver': 'yes'}]}})),
            id='non-boolean isWALArchiver',
        ),
        pytest.param(
            _kubectl(
                0,
                _cluster_list(
                    {
                        'metadata': {'name': 'db'},
                        'spec': {'plugins': [{'isWALArchiver': True, 'parameters': {'serverName': 123}}]},
                    }
                ),
            ),
            id='non-string serverName',
        ),
    ],
)
def test_the_timeline_guard_refuses_when_cluster_listing_fails_or_is_malformed(
    read: subprocess.CompletedProcess[str],
) -> None:
    with pytest.raises(Refused):
        hide.cluster_gone(NAMESPACE, 'db', read)


@pytest.mark.parametrize(
    'failure',
    [
        pytest.param(FileNotFoundError('kubectl'), id='kubectl missing from PATH'),
        pytest.param(subprocess.TimeoutExpired(['kubectl'], hide.KUBECTL_TIMEOUT), id='kubectl timed out'),
    ],
)
def test_reading_clusters_refuses_when_kubectl_is_missing_or_times_out(
    monkeypatch: pytest.MonkeyPatch, failure: Exception
) -> None:
    def fail(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        raise failure

    monkeypatch.setattr(subprocess, 'run', fail)

    with pytest.raises(Refused):
        _ = hide.read_clusters(NAMESPACE, 'apiVersion: v1\nkind: Config\n')


def test_reading_clusters_writes_a_private_kubeconfig_for_the_call_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[Path, int]] = []

    def capture(argv: Sequence[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        path = Path(argv[argv.index('--kubeconfig') + 1])
        seen.append((path, path.stat().st_mode & 0o777))
        return _kubectl(0, _cluster_list())

    monkeypatch.setattr(subprocess, 'run', capture)

    _ = hide.read_clusters(NAMESPACE, 'apiVersion: v1\nkind: Config\n')

    assert len(seen) == 1
    path, mode = seen[0]
    assert mode == 0o600
    assert not path.exists()


ARCHIVE = conventions.repo_path(BARMAN, NAMESPACE, 'db')
(DATABASE,) = hide.prefixes(NAMESPACE, claims=(), databases=['db'])


def _wal(tli: str, *files: str) -> list[str]:
    """The names barman archives segments of the timeline `tli` by, each of `files` a segment's last two digits and what follows them."""
    return [f'{ARCHIVE}/wals/{tli}00000000/{tli}00000000000000{file}.snappy' for file in files]


def _base(backup_id: str) -> list[str]:
    return [f'{ARCHIVE}/base/{backup_id}/{name}' for name in ('backup.info', 'data.tar')]


def _record(tli: str, status: str = 'DONE') -> bytes:
    """The lines of a `backup.info` that say what the backup is, as barman writes them."""
    return f'backup_label=None\nbegin_wal=None\nstatus={status}\nsystemid=1\ntimeline={tli}\n'.encode()


#: An archive whose database was on timeline 10, recovered short onto 11 and
#: from there onto 12, with a base backup on each. Barman's records number a
#: timeline in decimal and the WAL names in hexadecimal. What is left once 11
#: is taken back is everything of timeline 10, its partial last segment too.
BEFORE = [
    *_base('20261201T030000'),
    *_base('20261203T030000'),
    *_wal('0000000A', '01', '02', '03', '04', '05.partial'),
]
SHORT = [
    *_base('20261205T030000'),
    *_base('20261206T030000'),
    f'{ARCHIVE}/wals/0000000B.history.snappy',
    f'{ARCHIVE}/wals/0000000C.history.snappy',
    *_wal('0000000B', '02', '02.00000028.backup', '03'),
    *_wal('0000000C', '03'),
]


def _recovered_short(server: s3_server.S3Server) -> None:
    """The archive of `BEFORE` and `SHORT`, as the bucket holds it."""
    records = {
        '20261201T030000': _record('10'),
        '20261203T030000': _record('10'),
        '20261205T030000': _record('11'),
        '20261206T030000': _record('12', 'FAILED'),
    }
    for name in [*BEFORE, *SHORT]:
        body = records[name.split('/')[-2]] if name.endswith('backup.info') else b'a version'
        server.put(BARMAN.bucket, name, body)


def test_the_names_of_a_timeline_are_listed_as_they_stood_at_a_moment(server: s3_server.S3Server) -> None:
    """What a recovery opened its timeline over: a name hidden since was there, and one stored since was not."""
    begun, hidden, stored = (
        datetime(2026, 12, 1, tzinfo=UTC),
        datetime(2026, 12, 3, tzinfo=UTC),
        datetime(2026, 12, 5, tzinfo=UTC),
    )
    (early, late, other) = (*_wal('0000000B', '02', '03'), *_wal('0000000A', '02'))
    backend = s3_backends[DEFAULT_ACCOUNT_ID]['aws']

    def dated(name: str, moment: datetime) -> None:
        backend.get_bucket(BARMAN.bucket).keys.getlist(name)[-1].last_modified = moment.replace(tzinfo=None)

    for name, moment in ((early, begun), (other, begun), (late, stored)):
        server.put(BARMAN.bucket, name, b'a version')
        dated(name, moment)
    _ = backend.delete_object(BARMAN.bucket, early)
    dated(early, hidden)

    def listed(day: int) -> list[str | None]:
        moment = datetime(2026, 12, day, tzinfo=UTC)
        names = archive.names_at(DATABASE, _environment(server), timeline='0000000B', moment=moment)
        return [it.segment for it in names]

    assert [listed(day) for day in (2, 4, 6)] == [['0000000000000002'], [], ['0000000000000003']]


def _take_back(server: s3_server.S3Server, tli: str) -> None:
    """What the command does once its guard has passed and its question is answered."""
    environment = _environment(server)
    timeline.hide(DATABASE, timeline.later(archive.read(DATABASE, environment), tli), environment)


class _CutOff(Exception):
    """The run was stopped, as a person or a lost connection stops it."""


def test_a_timeline_is_hidden_with_every_later_one_wherever_a_run_before_was_cut_off(
    server: s3_server.S3Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A run cut off must leave the archive so that the same command finds the rest: an order that hid the timeline named first, or a backup's record ahead of its data, would leave names no later run takes."""
    run = rclone.run
    cut, completed = 0, False
    while not completed:
        _recovered_short(server)
        stored = _stored(BARMAN)
        hides = 0

        def until_cut(
            arguments: Sequence[str], environment: Mapping[str, str], *, scope: str, what: str, after: int = cut
        ) -> str:
            nonlocal hides
            if arguments[0] == 'delete':
                if hides == after:
                    raise _CutOff
                hides += 1
            return run(arguments, environment, scope=scope, what=what)

        monkeypatch.setattr(rclone, 'run', until_cut)
        try:
            _take_back(server, '0000000B')
            completed = True
        except _CutOff:
            monkeypatch.setattr(rclone, 'run', run)
            _take_back(server, '0000000B')

        assert (_current(BARMAN), _stored(BARMAN)) == (sorted(BEFORE), stored), f'cut off after {cut} hides'
        cut += 1


@pytest.mark.parametrize(
    ('tli', 'bodies', 'named'),
    [
        pytest.param('0000000D', {}, '0000000D', id='the archive lists nothing of the timeline'),
        pytest.param('0000000A', {}, 'from before timeline 0000000A', id='no base backup from before it'),
        pytest.param(
            '0000000B',
            {BEFORE[0]: _record('10', 'FAILED'), BEFORE[2]: _record('10', 'STARTED')},
            'from before timeline 0000000B',
            id='the ones from before it never completed',
        ),
        pytest.param('0000000B', {BEFORE[0]: b''}, '20261201T030000', id='a record that says nothing'),
        pytest.param('0000000B', {f'{ARCHIVE}/wals/notes': b''}, 'wals/notes', id='a name of no timeline'),
    ],
)
def test_a_timeline_is_refused_with_nothing_hidden_where_the_archive_would_not_recover_without_it(
    server: s3_server.S3Server, tli: str, bodies: dict[str, bytes], named: str
) -> None:
    _recovered_short(server)
    for name, body in bodies.items():
        server.put(BARMAN.bucket, name, body)
    held = _current(BARMAN)

    with pytest.raises(Refused, match=named):
        _take_back(server, tli)

    assert _current(BARMAN) == held


@pytest.mark.parametrize(
    ('name', 'tli', 'segment'),
    [
        pytest.param('0000000A00000001/0000000A00000001000000FF.snappy', '0000000A', '00000001000000FF', id='segment'),
        pytest.param('0000000A00000001/0000000A0000000100000003.partial.snappy', '0000000A', None, id='partial'),
        pytest.param('0000000A00000001/0000000A0000000100000003.00000028.backup', '0000000A', None, id='label'),
        pytest.param('0000000A.history.snappy', '0000000A', None, id='history'),
    ],
)
def test_a_name_is_read_as_a_segment_only_where_it_is_a_whole_one(name: str, tli: str, segment: str | None) -> None:
    """A timeline's last whole segment is read from these, so a partial one or a label, each named after a segment, must not pass for one."""
    read = archive.wal_name(name, datetime(2026, 12, 5, tzinfo=UTC))

    assert (read.timeline, read.segment) == (tli, segment)


def test_what_is_shown_ahead_of_the_question_tells_a_short_timeline_from_a_whole_one(
    server: s3_server.S3Server,
) -> None:
    """A person tells them apart by where the timeline begins and where the one left ends, so each line carries its own timeline's segments, and the last one the base backup the recovery starts from."""
    _recovered_short(server)

    taken = timeline.later(archive.read(DATABASE, _environment(server)), '0000000B')

    shown = [[int(it, 16) for it in re.findall(r'\b[0-9A-F]{16}\b', line)] for line in taken.lines()]
    assert shown == [[2, 3], [3, 3], [1, 4]]
    assert (taken.start.id, taken.end) == ('20261203T030000', '0000000A')


@pytest.mark.parametrize(
    ('answer', 'clusters', 'hides'),
    [
        pytest.param('yes\n', (), True, id='yes'),
        pytest.param('no\n', (), False, id='no'),
        pytest.param('\n', (), False, id='an empty answer'),
        pytest.param('', (), False, id='no answer'),
        pytest.param(
            'yes\n',
            (
                {
                    'metadata': {'name': 'db'},
                    'spec': {'plugins': [{'isWALArchiver': True, 'parameters': {'serverName': 'db'}}]},
                },
            ),
            False,
            id='yes, with the Cluster standing',
        ),
        pytest.param(
            'yes\n',
            (
                {
                    'metadata': {'name': 'immich-db'},
                    'spec': {'plugins': [{'isWALArchiver': True, 'parameters': {'serverName': 'db'}}]},
                },
            ),
            False,
            id='yes, with a differently named Cluster archiving under the target serverName',
        ),
        pytest.param(
            'yes\n',
            (
                {
                    'metadata': {'name': 'db'},
                    'spec': {'plugins': [{'isWALArchiver': True, 'parameters': {'serverName': 'db-pg19'}}]},
                },
            ),
            True,
            id='yes, with a same-named Cluster archiving under another serverName',
        ),
    ],
)
def test_the_command_hides_a_timeline_only_on_a_yes_and_with_the_cluster_gone(
    server: s3_server.S3Server, monkeypatch: pytest.MonkeyPatch, answer: str, clusters: tuple[object, ...], hides: bool
) -> None:
    _recovered_short(server)
    held = _current(BARMAN)
    key = b2.AppKey(key_id=server.key.id, key=server.key.secret)
    environment = _environment(server)
    stack = SimpleNamespace(name='physical', outputs=dict[str, object])

    def physical_stack(_bundle: Path) -> SimpleNamespace:
        return stack

    def scope_key(_outputs: object, _scope: str, *, stack: str) -> b2.AppKey:
        del stack
        return key

    def of_the_server(_key: b2.AppKey) -> dict[str, str]:
        return environment

    def kubeconfig(_stack: object) -> str:
        return ''

    def read_clusters(_namespace: str, _kubeconfig: str) -> subprocess.CompletedProcess[str]:
        return _kubectl(0, _cluster_list(*clusters))

    monkeypatch.setattr(oci_recovery, 'physical_stack', physical_stack)
    monkeypatch.setattr(sealing, 'cluster_kubeconfig', kubeconfig)
    monkeypatch.setattr(rclone, 'scope_key', scope_key)
    monkeypatch.setattr(rclone, 'environment', of_the_server)
    monkeypatch.setattr(hide, 'read_clusters', read_clusters)
    monkeypatch.setattr('sys.stdin', io.StringIO(answer))

    ended = cli.main(['hide', NAMESPACE, '--database', 'db', '--timeline', '0000000B'])

    assert (ended, _current(BARMAN)) == ((0, sorted(BEFORE)) if hides else (1, held))
