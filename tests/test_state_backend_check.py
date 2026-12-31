"""The state backend's certificate and dumps checks from the cluster: the certificate program against its seam and in its image, and the dumps script against an S3 server.

The certificate program runs in-process through its seam, `openssl`,
answered here with a handshake's transcript and the leaf's fields as
`openssl x509` prints them, under a clock the case pins, so a verdict is a
function of the leaf's dates and `now`, never of how long the case took
(framework/testing.md §7 item 5). The settings are the ones the component
renders (`components.monitoring.state_backend.settings`), read as the
program reads them, so each boundary is the threshold the cluster runs with.
One case runs the program in the pinned `oci-sdk` image, its interpreter and
its `openssl`, against a listener in the same container that speaks
Postgres's SSL request and then TLS, so the real tool's output is held to the
program's reading of it. That case runs where podman is on `PATH`; anywhere
else it is skipped, naming why, except on CI's runner, where it fails.

The dumps script runs as the declared CronJob's container says, read off the
whole `k8s-base` program: its command, its environment and its working
directory, each path mapped to a directory of the case's. Its `/bin/sh`,
every applet it calls and `rclone` are those of the image its pin names,
read out of it (`image_busybox`). The bucket is a local S3 server
(`s3_server`), which the script reaches with the declared remote, the
account's endpoint and the key replaced by the server's own. The script
reads the clock itself, so a dump is stamped an hour or more inside or
outside the greatest age, and the age a verdict prints is held to the
bracket of the run.
"""

from __future__ import annotations

import ast
import datetime as dt
import json
import logging
import os
import re
import shutil
import socket
import subprocess as sp
import sys
import uuid
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import image_busybox
import pinned_image
import process_sessions
import pytest
import pytest_asyncio
import s3_server
from credentials_command_tree import commands, named_leaves
from cryptography import x509
from fences import prose
from k8s_base_installation import AUTONAME_SUFFIX, VERSIONS_CONFIG, Run, applied
from moto.core.models import DEFAULT_ACCOUNT_ID
from moto.iam.models import iam_backends
from state_dump_box import Box, Bucket, pinned_rclone

import kluster.conventions.schedule as schedule
from kluster import conventions
from kluster.components.monitoring import state_backend
from kluster.components.monitoring import state_backend_check as check
from kluster.lib import bucket
from kluster.lib.state_backend import settings, state
from kluster.scripts.credentials import b2, derived, pki
from kluster.scripts.dispatch.paths import sections

pytestmark = pytest.mark.images(
    pinned_image.pinned('state-backend-dumps'), pinned_image.pinned('oci-sdk'), pinned_image.APPLIANCE_RCLONE
)

ROOT = Path(__file__).resolve().parents[1]
UTC = dt.UTC
NOW = dt.datetime(2026, 11, 19, 6, 23, tzinfo=UTC)
CRONJOB = 'kubernetes:batch/v1:CronJob'
CONFIGMAP = 'kubernetes:core/v1:ConfigMap'
#: The leaf that mints the freshness key again, as a refusal naming it is read.
MINT = ('derived', derived.B2_FRESHNESS_DUMPS_ROW, 'mint')


def _rendered(tmp_path: Path, **edits: object) -> check.Settings:
    """The settings the component renders, with `edits` laid over them, as the program reads them."""
    path = tmp_path / state_backend.SETTINGS_FILE
    path.write_text(json.dumps(json.loads(state_backend.settings()) | edits))
    return check.Settings.read(path)


@pytest.fixture
def rendered(tmp_path: Path) -> check.Settings:
    return _rendered(tmp_path)


# -- The settings and the relations -----------------------------------------------


def test_the_settings_the_component_renders_are_the_backends_as_the_program_reads_them(
    rendered: check.Settings,
) -> None:
    assert rendered == check.Settings(
        address=settings.ADDRESS, port=settings.PORT, alert_margin=settings.EXPIRY_ALERT_MARGIN
    )


@pytest.mark.parametrize(
    ('edit', 'named'),
    [
        ({'address': 'not-an-address'}, 'not-an-address'),
        ({'port': 0}, 'port'),
        ({'alert_margin_seconds': '30d'}, 'alert_margin_seconds'),
    ],
    ids=['an address that is none', 'no port', 'a margin that is no number'],
)
def test_settings_a_run_cannot_read_are_refused_by_the_field(
    tmp_path: Path, edit: dict[str, object], named: str
) -> None:
    with pytest.raises(ValueError, match=re.escape(named)):
        _ = _rendered(tmp_path, **edit)


def test_the_alert_margin_opens_after_the_renewal_margin() -> None:
    # The check is the backstop for an appliance whose stack nobody has run: a
    # backstop that fires before a run of the stack would have named the
    # reissue is the first reporter rather than the last.
    assert dt.timedelta(0) < settings.EXPIRY_ALERT_MARGIN < settings.RENEWAL_MARGIN


def test_the_program_imports_nothing_beside_the_standard_library() -> None:
    """The `oci-sdk` image holds the interpreter and the SDK, and no code of this repository."""
    tree = ast.parse(Path(check.__file__).read_text())
    imported = {
        name.split('.')[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.Import | ast.ImportFrom)
        for name in ([alias.name for alias in node.names] if isinstance(node, ast.Import) else [node.module or ''])
    }

    assert imported <= set(sys.stdlib_module_names) | {'__future__'}


#: A playbook as the program writes it: a document from the repository's root, and a section.
PLAYBOOK = re.compile(r'(?P<document>docs/\S+\.md) §(?P<section>\d+(?:\.\d+)*)')


def _playbooks_carried() -> set[str]:
    """The module names the program's failed verdicts are built with as their playbook, read off its source."""
    carried: set[str] = set()
    for node in ast.walk(ast.parse(Path(check.__file__).read_text())):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'Verdict'):
            continue
        given = [*node.args[2:], *(keyword.value for keyword in node.keywords if keyword.arg == 'playbook')]
        carried |= {value.id for value in given if isinstance(value, ast.Name)}
    return carried


def test_every_playbook_a_verdict_names_is_a_section_that_exists() -> None:
    """A finding whose playbook does not resolve sends its reader to nothing.

    The references are read off the module, so a playbook added later is held
    to this without an edit here, and every failed verdict is built with one
    of them.
    """
    references = {
        name: value for name, value in vars(check).items() if isinstance(value, str) and PLAYBOOK.fullmatch(value)
    }
    carried = _playbooks_carried()

    assert carried, 'no verdict of the program names a playbook'
    assert carried <= set(references), carried - set(references)
    for name, reference in references.items():
        match = PLAYBOOK.fullmatch(reference)
        assert match is not None
        document = ROOT / match['document']
        assert document.is_file(), f'{name}: {reference}'
        assert match['section'] in sections(prose(document.read_text())), f'{name}: {reference}'


def test_the_mint_a_refusal_names_is_a_command_of_the_tree() -> None:
    assert list(MINT) in commands()


# -- The certificate --------------------------------------------------------------


@pytest.fixture(scope='module')
def authority() -> pki.Authority:
    return pki.Authority.from_pem(pki.generate_ca_key())


def _transcript(*certificates: bytes) -> str:
    """What `openssl s_client -showcerts` prints for a chain: the leaf first, each block after its index line."""
    chain = ''.join(f' {index} s:CN=x\n   i:CN=y\n{pem.decode()}' for index, pem in enumerate(certificates))
    return f'CONNECTED(00000003)\n---\nCertificate chain\n{chain}---\nServer certificate\nsubject=CN=x\n'


def _x509_fields(pem: str) -> str:
    """What `openssl x509 -noout -startdate -enddate -ext subjectAltName -dateopt iso_8601` prints for a certificate.

    The case in the pinned image holds the program's reading of it to the
    image's own `openssl`.
    """
    certificate = x509.load_pem_x509_certificate(pem.encode())
    stamp = '%Y-%m-%d %H:%M:%SZ'
    lines = [
        f'notBefore={certificate.not_valid_before_utc.strftime(stamp)}',
        f'notAfter={certificate.not_valid_after_utc.strftime(stamp)}',
    ]
    try:
        san = certificate.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except x509.ExtensionNotFound:
        return '\n'.join(lines) + '\n'
    addresses = ', '.join(f'IP Address:{it}' for it in san.get_values_for_type(x509.IPAddress))
    return '\n'.join([*lines, 'X509v3 Subject Alternative Name: ', f'    {addresses}']) + '\n'


class Openssl:
    """`openssl` as a case sets it up: `s_client` answers with what the case put there, `x509` reads what it is handed."""

    def __init__(self, stdout: str = '', returncode: int = 0, stderr: str = '', hangs: bool = False) -> None:
        self.stdout: str = stdout
        self.returncode: int = returncode
        self.stderr: str = stderr
        self.hangs: bool = hangs
        self.calls: list[list[str]] = []

    def __call__(self, argv: Sequence[str], stdin: str) -> sp.CompletedProcess[str]:
        self.calls.append(list(argv))
        if argv[0] == 'x509':
            return sp.CompletedProcess(args=list(argv), returncode=0, stdout=_x509_fields(stdin), stderr='')
        if self.hangs:
            raise sp.TimeoutExpired(cmd=list(argv), timeout=check.HANDSHAKE_TIMEOUT)
        return sp.CompletedProcess(args=list(argv), returncode=self.returncode, stdout=self.stdout, stderr=self.stderr)


def _serving(authority: pki.Authority, *, issued: dt.datetime, address: str = settings.ADDRESS) -> Openssl:
    """A box serving a leaf issued at `issued`, with the CA after it in the chain."""
    leaf = authority.issue_server(address, now=issued)
    return Openssl(_transcript(leaf.cert_pem, authority.certificate(now=issued).cert_pem))


def _left(days: int) -> dt.datetime:
    """The issuance that leaves a leaf `days` of validity at `NOW`."""
    return NOW - pki.LEAF_VALIDITY + dt.timedelta(days=days)


def _numbers(observed: str) -> list[str]:
    return re.findall(r'\d+', observed)


def _certificate(rendered: check.Settings, run: Openssl) -> list[check.Verdict]:
    return check.certificate(rendered, now=NOW, run=run)


def test_the_handshake_is_the_postgres_starttls_one_with_the_chain_printed(rendered: check.Settings) -> None:
    run = Openssl()

    _ = _certificate(rendered, run)

    # `-starttls postgres` because the port speaks Postgres before TLS, and
    # `-showcerts` because the leaf is read off the transcript.
    assert run.calls[0] == [
        's_client',
        '-connect',
        f'{settings.ADDRESS}:{settings.PORT}',
        '-starttls',
        'postgres',
        '-showcerts',
    ]


def test_the_programs_own_openssl_closes_its_stdin_and_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}

    def fake_run(argv: list[str], **kwargs: object) -> Any:
        seen.update(kwargs)
        return sp.CompletedProcess(args=argv, returncode=0, stdout='', stderr='')

    monkeypatch.setattr(check.sp, 'run', fake_run)

    _ = check.openssl(['s_client'], '')

    # A handshake that succeeded ends at the end of its input, rather than
    # holding the connection open until the bound.
    assert seen['input'] == ''
    assert 0 < float(str(seen['timeout'])) < float('inf')


@pytest.mark.parametrize('days', [settings.EXPIRY_ALERT_MARGIN.days + 1, 400])
def test_a_leaf_with_more_than_the_margin_left_passes_naming_the_address(
    authority: pki.Authority, rendered: check.Settings, days: int
) -> None:
    (verdict,) = _certificate(rendered, _serving(authority, issued=_left(days)))

    assert verdict.passed
    assert settings.ADDRESS in verdict.observed
    assert str(days) in _numbers(verdict.observed)


def test_a_leaf_inside_the_margin_fails_into_the_reissue_playbook(
    authority: pki.Authority, rendered: check.Settings
) -> None:
    inside = settings.EXPIRY_ALERT_MARGIN.days - 1

    (verdict,) = _certificate(rendered, _serving(authority, issued=_left(inside)))

    assert verdict.playbook == check.REISSUE_PLAYBOOK
    assert str(inside) in _numbers(verdict.observed)
    assert str(settings.EXPIRY_ALERT_MARGIN.days) in _numbers(verdict.observed)


def test_an_expired_leaf_fails_by_its_date(authority: pki.Authority, rendered: check.Settings) -> None:
    run = _serving(authority, issued=_left(-1))

    (verdict,) = _certificate(rendered, run)

    assert verdict.playbook == check.REISSUE_PLAYBOOK
    assert (_left(-1) + pki.LEAF_VALIDITY).date().isoformat() in verdict.observed
    assert 'expired' in verdict.observed


def test_a_leaf_not_yet_valid_fails(authority: pki.Authority, rendered: check.Settings) -> None:
    (verdict,) = _certificate(rendered, _serving(authority, issued=NOW + dt.timedelta(days=1)))

    assert verdict.playbook == check.REISSUE_PLAYBOOK
    assert 'not valid until' in verdict.observed


def test_a_leaf_naming_another_address_fails_naming_both(authority: pki.Authority, rendered: check.Settings) -> None:
    # Every client connects with `sslmode=verify-full` by the address, so a
    # leaf with years left that names another one refuses them all.
    (verdict,) = _certificate(rendered, _serving(authority, issued=_left(400), address='192.0.2.10'))

    assert verdict.playbook == check.REISSUE_PLAYBOOK
    assert '192.0.2.10' in verdict.observed
    assert settings.ADDRESS in verdict.observed


def test_an_expired_leaf_naming_another_address_is_two_findings(
    authority: pki.Authority, rendered: check.Settings
) -> None:
    """Every finding a run has is printed: the log is what routes, and the alert is one either way."""
    verdicts = _certificate(rendered, _serving(authority, issued=_left(-1), address='192.0.2.10'))

    assert [it.playbook for it in verdicts] == [check.REISSUE_PLAYBOOK] * 2
    assert any('expired' in it.observed for it in verdicts)
    assert any('192.0.2.10' in it.observed for it in verdicts)


@pytest.mark.parametrize(
    ('run', 'said'),
    [
        (Openssl(returncode=1, stderr='connect:errno=111\nmore'), 'connect:errno=111'),
        (Openssl(hangs=True), f'{check.HANDSHAKE_TIMEOUT}s'),
        (Openssl(stdout='CONNECTED\n---\n'), 'served no certificate'),
    ],
    ids=['refused', 'no answer within the bound', 'no certificate'],
)
def test_a_box_that_completes_no_handshake_with_a_leaf_fails_into_the_rebuild_playbook(
    rendered: check.Settings, run: Openssl, said: str
) -> None:
    (verdict,) = _certificate(rendered, run)

    assert verdict.playbook == check.REBUILD_PLAYBOOK
    assert said in verdict.observed
    # Nothing is known of a leaf that was not served: no `x509` read follows.
    assert [call[0] for call in run.calls] == ['s_client']


def test_the_certificate_check_says_what_it_checks_before_the_handshake(
    rendered: check.Settings, caplog: pytest.LogCaptureFixture
) -> None:
    said: list[str] = []

    class Recording(Openssl):
        def __call__(self, argv: Sequence[str], stdin: str) -> sp.CompletedProcess[str]:
            said.extend(record.getMessage() for record in caplog.records)
            return super().__call__(argv, stdin)

    with caplog.at_level(logging.INFO, logger=check.log.name):
        _ = _certificate(rendered, Recording(returncode=1))

    assert any(f'{settings.ADDRESS}:{settings.PORT}' in line for line in said)


# -- The dumps, run ----------------------------------------------------------------------

#: Where the dumps container's image keeps `rclone` beside its busybox.
BINARY_DIR = '/usr/local/bin'
#: The shell the container's command names, the image's busybox.
SHELL = '/bin/sh'
#: The bound on one run of the script, which lists a few names: a stop-loss
#: under the case bound, which nothing asserts on.
RUN_TIMEOUT = 45

#: Where each kind of finding sends the reader.
REBUILD_PLAYBOOK = 'docs/physical/state-backend.md §7.3'
MONITORING_PLAYBOOK = 'docs/physical/state-backend.md §6'
KEY_PLAYBOOK = 'docs/credentials.md §4'


@pytest_asyncio.fixture(scope='module', loop_scope='module', name='applied')
async def applied_fixture() -> Run:
    """The stack as its file holds it: every sealed value it declares, sealed in."""
    return await applied()


def _dumps_pod(run: Run) -> dict[str, Any]:
    (job,) = [
        it.inputs
        for it in run.monitor.of_type(CRONJOB)
        if it.inputs.get('metadata', {}).get('name') == schedule.STATE_BACKEND_DUMPS.cronjob
    ]
    return job['spec']['jobTemplate']['spec']['template']['spec']


def _script(run: Run) -> str:
    """The dumps check's script, off the ConfigMap under a generated name that its pod mounts."""
    (mounted,) = [it['configMap']['name'] for it in _dumps_pod(run)['volumes'] if 'configMap' in it]
    (configmap,) = [
        it.inputs
        for it in run.monitor.of_type(CONFIGMAP)
        if 'name' not in it.inputs['metadata'] and f'{it.name}-{AUTONAME_SUFFIX}' == mounted
    ]
    return configmap['data'][state_backend.DUMPS_SCRIPT]


def _references(container: dict[str, Any]) -> dict[str, dict[str, str]]:
    """Each variable `container` takes from a Secret, and the Secret's name and key it takes it from."""
    return {
        it['name']: it['valueFrom']['secretKeyRef']
        for it in container['env']
        if 'secretKeyRef' in it.get('valueFrom', {})
    }


def test_the_check_lists_the_prefix_its_key_is_minted_for_with_the_halves_the_mint_seals(applied: Run) -> None:
    """The writer of the key and its reader: the mint confines the key to `b2.DUMP_PREFIX` and seals its halves under the Secret's keys."""
    (container,) = _dumps_pod(applied)['containers']
    environment = {it['name']: it['value'] for it in container['env'] if 'value' in it}
    sealed = derived._freshness_data(b2.AppKey(key_id='an-id', key='a-key'))  # pyright: ignore[reportPrivateUsage] -- the writer the references are held to
    references = _references(container)

    assert environment['PREFIX'] == b2.DUMP_PREFIX
    assert {it['name'] for it in references.values()} == {conventions.sealed.B2_FRESHNESS_DUMPS.name}
    assert sealed[references[bucket.ACCESS_KEY_ID]['key']] == 'an-id'
    assert sealed[references[bucket.SECRET_ACCESS_KEY]['key']] == 'a-key'


@dataclass(frozen=True)
class Image:
    """The dumps image's busybox applets, and a directory holding its `rclone`."""

    applets: Path
    binaries: Path

    @property
    def path(self) -> str:
        """The `PATH` the script runs under: `rclone`, then the busybox."""
        return f'{self.binaries}:{self.applets}'


@pytest.fixture(scope='module', name='image')
def image_fixture(applied: Run, request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Image:
    """The files of the pin the dumps container's `image` comes from."""
    (container,) = _dumps_pod(applied)['containers']
    cache = image_busybox.cache_directory(request.config, tmp_path_factory)
    pinned = image_busybox.pinned(image_busybox.pins_of(VERSIONS_CONFIG)[container['image']])
    applets = image_busybox.applets(image_busybox.extracted(pinned, cache), tmp_path_factory.mktemp('busybox'))
    binaries = tmp_path_factory.mktemp('binaries')
    (binaries / 'rclone').symlink_to(image_busybox.copied(pinned, f'{BINARY_DIR}/rclone', cache))
    return Image(applets, binaries)


class Dumps:
    """The declared container, run against the local S3 server, its paths the case's own.

    The key's halves are what the mint seals under each key of the Secret, for
    the key the server holds, and the account's endpoint is the server's.
    """

    def __init__(self, run: Run, image: Image, tmp_path: Path, server: s3_server.S3Server) -> None:
        pod = _dumps_pod(run)
        (self.container,) = pod['containers']
        self.image, self.server = image, server
        self.endpoint = server.endpoint
        self.key = b2.AppKey(key_id=server.key.id, key=server.key.secret)
        program, self.work = tmp_path / 'program', tmp_path / 'work'
        program.mkdir()
        self.work.mkdir()
        _ = (program / state_backend.DUMPS_SCRIPT).write_text(_script(run))
        self.local = {state_backend.PROGRAM_DIR: str(program), state_backend.WORK_DIR: str(self.work)}
        values = {it['name']: it['value'] for it in self.container['env'] if 'value' in it}
        self.bucket = values['BUCKET'].removeprefix(f'{bucket.REMOTE}:')
        self.prefix = values['PREFIX']
        server.bucket(self.bucket)

    def here(self, value: str) -> str:
        """`value` with each path of the pod written as the case's directory for it."""
        for remote, path in self.local.items():
            value = value.replace(remote, path)
        return value

    def put(self, name: str) -> str:
        """An object named `name` in the bucket, empty: the check reads names alone."""
        self.server.put(self.bucket, name, b'')
        return name

    def run(self, **extra: str) -> sp.CompletedProcess[str]:
        """The declared container's run, `extra` set over its declared environment."""
        sealed = derived._freshness_data(self.key)  # pyright: ignore[reportPrivateUsage] -- the writer the Secret's keys are held to
        environment = {'PATH': self.image.path}
        for it in self.container['env']:
            if 'value' not in it:
                environment[it['name']] = sealed[it['valueFrom']['secretKeyRef']['key']]
            elif it['value'] == conventions.B2_ACCOUNT.s3_endpoint:
                environment[it['name']] = self.endpoint
            else:
                environment[it['name']] = self.here(it['value'])
        argv = [str(self.image.applets / 'sh') if arg == SHELL else self.here(arg) for arg in self.container['command']]
        return process_sessions.run(argv, env=environment | extra, text=True, timeout=RUN_TIMEOUT)


@pytest.fixture(name='server')
def server_fixture() -> Iterator[s3_server.S3Server]:
    with s3_server.serving() as server:
        yield server


@pytest.fixture(name='dumps')
def dumps_fixture(applied: Run, image: Image, tmp_path: Path, server: s3_server.S3Server) -> Dumps:
    return Dumps(applied, image, tmp_path, server)


def _now() -> dt.datetime:
    now = dt.datetime.now(UTC)  # noqa: TID251 -- the date: the script's `date` reads the real one
    return now.replace(microsecond=0)


def _dump(taken: dt.datetime) -> str:
    """The object the appliance uploads for a dump taken at `taken`."""
    return f'{b2.DUMP_PREFIX}{taken.strftime("%Y%m%dT%H%M%SZ")}.dump.age'


#: An hour either side of the greatest age: a newest dump `FRESH` old passes, and one `STALE` old fails.
FRESH = settings.DUMP_MAX_AGE - dt.timedelta(hours=1)
STALE = settings.DUMP_MAX_AGE + dt.timedelta(hours=1)

#: A verdict line of the script: the check, then what was measured, and the playbook of a failure.
VERDICT = re.compile(r'^dumps: (?:ok — (?P<passed>.+)|FAILED — (?P<failed>.+); playbook: (?P<playbook>.+))$')


@dataclass(frozen=True)
class Found:
    """A verdict the script printed: what it measured, and the playbook of a failure, `None` for a pass."""

    observed: str
    playbook: str | None


def _verdicts(run: sp.CompletedProcess[str]) -> list[Found]:
    """Every verdict line of a run, which exits 0 exactly when every verdict passed."""
    found: list[Found] = []
    for line in run.stdout.splitlines():
        match = VERDICT.match(line)
        if match is not None:
            found.append(Found(match['passed'] or match['failed'], match['playbook']))
    assert found, (run.stdout, run.stderr)
    assert (run.returncode == 0) == all(it.playbook is None for it in found), (run.returncode, run.stdout)
    return found


def _age(observed: str) -> float:
    """The age in hours a verdict says the newest dump was taken at."""
    match = re.search(r'was taken (-?\d+\.\d) h ago', observed)
    assert match is not None, observed
    return float(match[1])


def test_a_dump_younger_than_the_age_passes_naming_it_and_its_age(dumps: Dumps) -> None:
    taken = _now() - FRESH
    _ = dumps.put(_dump(taken - dt.timedelta(days=2)))
    newest = dumps.put(_dump(taken))

    before = dt.datetime.now(UTC)  # noqa: TID251 -- the date: the script's `date` reads the real one
    run = dumps.run()
    after = dt.datetime.now(UTC)  # noqa: TID251 -- the date: the script's `date` reads the real one

    (verdict,) = _verdicts(run)
    assert verdict.playbook is None
    assert newest in verdict.observed
    # Read as the moment the stamp names: the bracket is the run itself, so
    # a stall widens it and decides nothing.
    hours = dt.timedelta(hours=1)
    assert (before - taken) / hours - 0.05 <= _age(verdict.observed) <= (after - taken) / hours + 0.05


def test_a_dump_older_than_the_age_fails_into_the_rebuild_playbook(dumps: Dumps) -> None:
    stale = dumps.put(_dump(_now() - STALE))

    (verdict,) = _verdicts(dumps.run())

    assert verdict.playbook == REBUILD_PLAYBOOK
    assert stale in verdict.observed
    assert _age(verdict.observed) >= STALE / dt.timedelta(hours=1)


def test_an_empty_prefix_is_its_own_finding(dumps: Dumps) -> None:
    _ = dumps.put('etcd/snapshot')

    (verdict,) = _verdicts(dumps.run())

    # No dump holding state has landed: the box refuses to upload one that
    # holds no stack, or its timer never fired. Neither is a dump that
    # stopped, so the message is its own, and it says which prefix.
    assert verdict.playbook == REBUILD_PLAYBOOK
    assert f'no dump under {b2.DUMP_PREFIX}' in verdict.observed


#: Objects under the prefix that are no dump: one beside the dumps, and one
#: below them, which a listing of the prefix's own level would not see.
STRANGERS = ('notes.txt', '2026/20261101T000000Z.dump.age')


@pytest.mark.parametrize('stranger', STRANGERS)
def test_a_stranger_is_reported_by_name_beside_a_stale_newest_dump(dumps: Dumps, stranger: str) -> None:
    named = dumps.put(f'{b2.DUMP_PREFIX}{stranger}')
    _ = dumps.put(_dump(_now() - STALE))

    verdicts = _verdicts(dumps.run())

    assert [it.playbook for it in verdicts] == [REBUILD_PLAYBOOK] * 2
    assert any(named in it.observed for it in verdicts)
    assert any('is the most a backup on this timer may be behind' in it.observed for it in verdicts)


@pytest.mark.parametrize('stranger', STRANGERS)
def test_a_stranger_beside_a_young_dump_is_the_one_finding(dumps: Dumps, stranger: str) -> None:
    named = dumps.put(f'{b2.DUMP_PREFIX}{stranger}')
    _ = dumps.put(_dump(_now() - FRESH))

    (verdict,) = _verdicts(dumps.run())

    assert verdict.playbook == REBUILD_PLAYBOOK
    assert named in verdict.observed


def _listing_only(server: s3_server.S3Server) -> b2.AppKey:
    """A key the server holds that may read objects and not list them: a key re-scoped away from the listing."""
    iam = iam_backends[DEFAULT_ACCOUNT_ID]['global']
    user = 'kluster-test-reader'
    _ = iam.create_user(s3_server.REGION, user)
    policy = {'Version': '2012-10-17', 'Statement': [{'Effect': 'Allow', 'Action': 's3:GetObject', 'Resource': '*'}]}
    iam.put_user_policy(user, 'read', json.dumps(policy))
    minted = iam.create_access_key(user)
    return b2.AppKey(key_id=minted.access_key_id, key=minted.secret_access_key)


@pytest.mark.parametrize('refused', ['a key the server does not hold', 'a wrong secret', 'a key refused the listing'])
def test_a_key_b2_refuses_goes_to_the_mint_naming_neither_half(
    dumps: Dumps, server: s3_server.S3Server, refused: str
) -> None:
    """S3's own refusals of a key: `InvalidAccessKeyId`, `SignatureDoesNotMatch` and `AccessDenied`."""
    _ = dumps.put(_dump(_now()))
    if refused == 'a key the server does not hold':
        dumps.key = b2.AppKey(key_id='AKIAKLUSTERTESTRETIRED', key=dumps.key.key)
    elif refused == 'a wrong secret':
        dumps.key = b2.AppKey(key_id=dumps.key.key_id, key='a-key-b2-no-longer-holds')
    else:
        dumps.key = _listing_only(server)

    run = dumps.run()

    (verdict,) = _verdicts(run)
    assert verdict.playbook == KEY_PLAYBOOK
    assert MINT in named_leaves(verdict.observed)
    assert conventions.sealed.B2_FRESHNESS_DUMPS.name in verdict.observed
    assert dumps.key.key not in run.stdout + run.stderr
    assert dumps.key.key_id not in verdict.observed


def test_b2_not_answering_goes_to_the_monitoring_section(dumps: Dumps) -> None:
    _ = dumps.put(_dump(_now()))
    with socket.socket() as bound:
        bound.bind((s3_server.HOST, 0))
        port = bound.getsockname()[1]
    dumps.endpoint = f'http://{s3_server.HOST}:{port}'

    (verdict,) = _verdicts(dumps.run(**s3_server.NO_BACKOFF))

    assert verdict.playbook == MONITORING_PLAYBOOK
    assert 'did not answer' in verdict.observed


def test_every_playbook_the_script_names_is_a_section_that_exists() -> None:
    """A finding whose playbook does not resolve sends its reader to nothing."""
    script = state_backend.checks_files()[state_backend.DUMPS_SCRIPT]
    references = list(PLAYBOOK.finditer(script))

    assert {match[0] for match in references} >= {REBUILD_PLAYBOOK, MONITORING_PLAYBOOK, KEY_PLAYBOOK}
    for match in references:
        document = ROOT / match['document']
        assert document.is_file(), match[0]
        assert match['section'] in sections(prose(document.read_text())), match[0]


# -- The name a dump is uploaded under ---------------------------------------------------


@pytest.fixture(scope='module', name='box_rclone')
def box_rclone_fixture(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The `rclone` the box uploads its dumps with, read out of the image it pulls."""
    return pinned_rclone(image_busybox.cache_directory(request.config, tmp_path_factory))


def test_the_check_reads_the_name_the_box_uploads_under(dumps: Dumps, box_rclone: Path, tmp_path: Path) -> None:
    """The seam is the box's writer: the objects under the prefix are named by the appliance's own script.

    The script is run as the box runs it, over fakes of what it calls
    (`state_dump_box`), and uploads into the bucket the check lists, so the
    name the check reads is the one the script gives, from its own format
    literal and its own clock.
    """
    (tmp_path / 'box').mkdir()
    written = Bucket(dumps.server, box_rclone)
    box = Box(tmp_path / 'box', written)

    ran = box.run(env={'B2_PREFIX': conventions.STATE_DUMP_PREFIX})

    assert ran.returncode == 0, ran.stderr
    (name,) = written.objects()
    (verdict,) = _verdicts(dumps.run())
    assert verdict.playbook is None
    assert name in verdict.observed


def test_the_operators_dump_carries_the_same_stamp(dumps: Dumps) -> None:
    # `state-backend dump` names a hand-taken dump by the same stamp
    # (`state.dump_name`), which is what makes it interchangeable with a
    # nightly one on disk; this holds the two writers to each other.
    stamp = state.dump_name(_now()).removeprefix(f'{settings.NAME}-').removesuffix('.dump.age')
    name = dumps.put(f'{b2.DUMP_PREFIX}{stamp}.dump.age')

    (verdict,) = _verdicts(dumps.run())

    assert verdict.playbook is None
    assert name in verdict.observed


# -- The run ----------------------------------------------------------------------


def test_a_run_prints_every_verdict_and_exits_one_on_a_finding(
    authority: pki.Authority, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / state_backend.SETTINGS_FILE
    path.write_text(state_backend.settings())
    run = _serving(authority, issued=_left(-1), address='192.0.2.10')

    with caplog.at_level(logging.INFO, logger=check.log.name):
        status = check.main([str(path)], now=NOW, run=run)

    failed = [record for record in caplog.records if ': FAILED — ' in record.getMessage()]
    assert status == 1
    assert len(failed) == 2
    assert all(record.levelno == logging.ERROR for record in failed)
    assert all(f'playbook: {check.REISSUE_PLAYBOOK}' in record.getMessage() for record in failed)


def test_a_run_whose_every_verdict_passed_exits_zero(
    authority: pki.Authority, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / state_backend.SETTINGS_FILE
    path.write_text(state_backend.settings())

    with caplog.at_level(logging.INFO, logger=check.log.name):
        status = check.main([str(path)], now=NOW, run=_serving(authority, issued=_left(400)))

    assert status == 0
    assert any(record.getMessage().startswith(f'{check.CERTIFICATE}: ok — ') for record in caplog.records)


# -- The certificate check in its image -----------------------------------------------

#: The label a container started here carries, and so the census of what a run
#: has left: `podman ps --all --filter label=kluster-test=test_state_backend_check`.
LABEL = f'kluster-test={Path(__file__).stem}'
#: The bounds on a pull, which reaches a registry, and on each other podman
#: command: stop-losses below the case bound, which nothing asserts on.
PULL_TIMEOUT = 45
COMMAND_TIMEOUT = 60
#: How long the container may run: the run's outer bound (framework/testing.md §1.2).
CONTAINER_TIMEOUT = 3600
#: The port the listener takes inside the container's own network namespace.
LISTENER_PORT = 15432

#: What runs in the container: it writes the files it is handed on its
#: standard input, listens on the loopback as the box's pooler does --
#: Postgres's 8-byte SSL request, answered `S`, and then TLS, so a client
#: that sends anything else first fails the handshake -- and runs the
#: program's certificate check against it, exiting with its status.
DRIVER = r"""
import json, os, socket, ssl, struct, subprocess, sys, tempfile, threading

given = json.load(sys.stdin)
work = tempfile.mkdtemp()
for name, text in given['files'].items():
    with open(os.path.join(work, name), 'w') as out:
        out.write(text)
context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
context.load_cert_chain(os.path.join(work, 'leaf.crt'), os.path.join(work, 'leaf.key'))
listener = socket.create_server(('127.0.0.1', given['port']))
SSL_REQUEST = struct.pack('!ii', 8, 80877103)


def serve():
    while True:
        connection, _ = listener.accept()
        with connection:
            if connection.recv(8, socket.MSG_WAITALL) != SSL_REQUEST:
                continue
            connection.sendall(b'S')
            try:
                with context.wrap_socket(connection, server_side=True) as tls:
                    tls.recv(1)
            except OSError:
                pass


threading.Thread(target=serve, daemon=True).start()
done = subprocess.run(
    [sys.executable, '-I', '-B', os.path.join(work, given['program']), os.path.join(work, 'settings.json')]
)
sys.exit(done.returncode)
"""


def _require_podman() -> None:
    if shutil.which('podman') is not None:
        return
    why = 'podman is not on PATH, and the certificate check runs in the pinned oci-sdk image with it'
    # GitHub sets `GITHUB_ACTIONS` on every job's runner, which has podman.
    if os.environ.get('GITHUB_ACTIONS') == 'true':
        pytest.fail(f'{why}; CI runs this case')
    pytest.skip(why)


def _in_image(leaf: pki.Credential, *, margin: dt.timedelta) -> sp.CompletedProcess[bytes]:
    """The certificate check, run by the pinned image's interpreter and `openssl`, against a listener serving `leaf`."""
    _require_podman()
    reference = pinned_image.pulled(pinned_image.pinned('oci-sdk'), timeout=PULL_TIMEOUT)
    rendered = json.loads(state_backend.settings()) | {
        'address': '127.0.0.1',
        'port': LISTENER_PORT,
        'alert_margin_seconds': int(margin.total_seconds()),
    }
    given = {
        'port': LISTENER_PORT,
        'program': state_backend.PROGRAM_FILE,
        'files': {
            state_backend.PROGRAM_FILE: state_backend.checks_files()[state_backend.PROGRAM_FILE],
            'settings.json': json.dumps(rendered),
            'leaf.crt': leaf.cert_pem.decode(),
            'leaf.key': leaf.key_pem.decode(),
        },
    }
    name = f'kluster-test-state-backend-check-{uuid.uuid4().hex[:12]}'
    with process_sessions.removing(name, timeout=COMMAND_TIMEOUT):
        return process_sessions.run(
            [
                'podman',
                'run',
                '--rm',
                '--interactive',
                '--timeout',
                str(CONTAINER_TIMEOUT),
                '--label',
                LABEL,
                process_sessions.LOG_TO_FILE,
                '--name',
                name,
                '--network',
                'none',
                '--read-only',
                '--user',
                f'{state_backend.CHECK_USER}:{state_backend.CHECK_USER}',
                '--entrypoint',
                'python',
                reference,
                '-I',
                '-B',
                '-c',
                DRIVER,
            ],
            input=json.dumps(given).encode(),
            timeout=COMMAND_TIMEOUT + PULL_TIMEOUT,
        )


@pytest.fixture(scope='module')
def served(authority: pki.Authority) -> pki.Credential:
    """A leaf for the loopback address, issued now: the container's clock is the host's."""
    return authority.issue_server('127.0.0.1')


def _verdict_lines(output: bytes) -> list[str]:
    return [line.split(' ', 3)[-1] for line in output.decode().splitlines() if f'{check.CERTIFICATE}: ' in line]


def test_in_its_image_a_leaf_outside_the_margin_passes(served: pki.Credential) -> None:
    done = _in_image(served, margin=settings.EXPIRY_ALERT_MARGIN)

    assert done.returncode == 0, done.stderr.decode()
    (line,) = _verdict_lines(done.stderr)
    expires = x509.load_pem_x509_certificate(served.cert_pem).not_valid_after_utc.date().isoformat()
    assert line.startswith(f'{check.CERTIFICATE}: ok — the server certificate names 127.0.0.1 and expires on {expires}')


def test_in_its_image_a_leaf_inside_the_margin_fails_into_the_reissue_playbook(served: pki.Credential) -> None:
    done = _in_image(served, margin=pki.LEAF_VALIDITY + dt.timedelta(days=1))

    assert done.returncode == 1, done.stderr.decode()
    (line,) = _verdict_lines(done.stderr)
    assert line.startswith(f'{check.CERTIFICATE}: FAILED — ')
    assert line.endswith(f'alert margin; playbook: {check.REISSUE_PLAYBOOK}')
