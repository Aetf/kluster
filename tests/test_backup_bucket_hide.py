"""`backup-bucket hide` against a local S3 server, `s3_server`'s, with the pinned `rclone`; and what it refuses before that.

The buckets are versioned buckets of the server, one for each bucket a backup
family is in and named as it is, which `rclone` reaches over S3 with the
remote `kluster.lib.bucket` configures: only the endpoint, the server's, and
the key, one it holds, differ from what a run against B2 hands it. What the
hide left is read off the server itself rather than through `rclone`.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Iterator

import pinned_tools
import pytest
import s3_server
from moto.core.models import DEFAULT_ACCOUNT_ID
from moto.s3.models import s3_backends

from kluster import conventions
from kluster.lib import Refused
from kluster.scripts.backup_bucket import cli, hide, rclone
from kluster.scripts.credentials import b2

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
    repository = conventions.volsync_repo_path(NAMESPACE, 'data')
    archive = conventions.barman_repo_path(NAMESPACE, 'db')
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
    beside = [f'{conventions.volsync_repo_path(NAMESPACE, "data-cache")}/config', repository]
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


def _guard(read: subprocess.CompletedProcess[str]) -> Callable[[], object]:
    """The guard's reading of `kubectl`'s run."""
    return lambda: hide.refuse_while_present(NAMESPACE, read)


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
    ],
)
def test_the_hide_proceeds_only_on_a_kubernetes_name_where_kubectl_read_no_namespace(
    act: Callable[[], object], refused: bool, named: str, capsys: pytest.CaptureFixture[str]
) -> None:
    if refused:
        with pytest.raises((Refused, SystemExit)) as caught:
            _ = act()
        assert named in f'{caught.value} {capsys.readouterr().err}'
    else:
        _ = act()
