"""The state backend's checkpoint reading: the verdict table over recorded checkpoints and canned OCI answers.

The program runs in-process through its two seams: the fetch of the
checkpoint, answered with a checkpoint built here in the shape the committed
one has, and OCI's two clients, answered with the SDK's own models and its own
`ServiceError`, whose constructors refuse a field the SDK does not define. A
clock the case pins decides every grace boundary (framework/testing.md §7 item
5). The settings are the ones the component renders
(`components.monitoring.state_backend.checkpoint_settings`), read as the
program reads them, so each case runs with the address, the grace and the key's
names the cluster runs with. A verdict is asserted by its class, its playbook,
and the ids it names, never by its wording.

The committed checkpoint is read too, as the program reads it. The real fetch
runs against a loopback HTTP server, which answers with that checkpoint, and
against a port nothing listens on.
"""

# The OCI SDK ships no type information; the waiver the program itself carries.
# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false
# pyright: reportUnknownVariableType=false, reportUnknownArgumentType=false

from __future__ import annotations

import ast
import dataclasses
import datetime as dt
import http.server
import json
import logging
import re
import socket
import sys
import threading
import urllib.error
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from email.message import Message
from pathlib import Path
from typing import Any, ClassVar

import oci
import pytest
from credentials_command_tree import commands
from fences import prose
from section_numbers import sections

from kluster import conventions
from kluster.components.monitoring import state_backend
from kluster.components.monitoring import state_backend_checkpoint as reader
from kluster.lib import stack_environment
from kluster.lib.state_backend import settings

ROOT = Path(__file__).resolve().parents[1]
UTC = dt.UTC
NOW = dt.datetime(2026, 12, 4, 12, 0, tzinfo=UTC)
#: The box `main` records, and the one a replacement launched beside it.
ADDRESS_ID = 'ocid1.publicip.oc1.phx.recorded'
RECORDED_IP = 'ocid1.privateip.oc1.phx.recorded'
RECORDED_INSTANCE = 'ocid1.instance.oc1.phx.recorded'
LIVE_IP = 'ocid1.privateip.oc1.phx.live'
LIVE_VNIC = 'ocid1.vnic.oc1.phx.live'
LIVE_INSTANCE = 'ocid1.instance.oc1.phx.live'


@pytest.fixture
def rendered(tmp_path: Path) -> reader.Settings:
    """The settings the component renders, as the program reads them."""
    path = tmp_path / state_backend.CHECKPOINT_SETTINGS_FILE
    path.write_text(state_backend.checkpoint_settings())
    return reader.Settings.read(path)


# -- The settings and the relations -----------------------------------------------


def test_the_settings_the_component_renders_are_the_backends_and_the_keys_as_the_program_reads_them(
    rendered: reader.Settings,
) -> None:
    key = conventions.sealed.OCI_ADDRESS_READER

    assert rendered == reader.Settings(
        address=settings.ADDRESS,
        checkpoint_url=state_backend.checkpoint_url(),
        compartment=conventions.OCI_TENANCY.compartments[conventions.STATE_BACKEND].require(),
        tenancy=conventions.OCI_TENANCY.tenancy_ocid,
        region=conventions.OCI_TENANCY.region,
        grace=settings.CHECKPOINT_GRACE,
        key_secret=f'{key.namespace}/{key.name}',
        mint=str(key.sealed_by),
    )


@pytest.mark.parametrize(
    ('edit', 'named'),
    [
        ({'checkpoint_url': ''}, "'checkpoint_url'"),
        ({'grace_seconds': '1d'}, "'grace_seconds'"),
        ({'grace_seconds': 0}, "'grace_seconds'"),
    ],
    ids=['no URL', 'a grace that is no number', 'no grace'],
)
def test_settings_a_run_cannot_read_are_refused_by_the_field(
    tmp_path: Path, edit: dict[str, object], named: str
) -> None:
    path = tmp_path / state_backend.CHECKPOINT_SETTINGS_FILE
    path.write_text(json.dumps(json.loads(state_backend.checkpoint_settings()) | edit))

    with pytest.raises(reader.SettingsRefused, match=re.escape(named)):
        _ = reader.Settings.read(path)


def test_the_committed_checkpoint_records_the_address_as_the_program_reads_it() -> None:
    """The shape the program reads is the shape the stack's runs write."""
    committed = stack_environment.checkpoint(ROOT, conventions.STACK_NAMES.state_backend)
    assert committed is not None

    held = reader.recorded(json.loads(committed.read_bytes()), settings.ADDRESS)

    assert held is not None
    assert held.address_id.startswith('ocid1.publicip.')
    assert held.private_ip_id.startswith('ocid1.privateip.')
    assert held.instances
    assert all(it.startswith('ocid1.instance.') for it in held.instances)


def test_the_program_imports_nothing_beside_the_standard_library_and_oci() -> None:
    """The `oci-sdk` image holds the interpreter and the SDK, and no code of this repository."""
    tree = ast.parse(Path(reader.__file__).read_text())
    imported = {
        name.split('.')[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.Import | ast.ImportFrom)
        for name in ([alias.name for alias in node.names] if isinstance(node, ast.Import) else [node.module or ''])
    }

    assert imported <= set(sys.stdlib_module_names) | {'__future__', 'oci'}


#: A playbook as the program writes it: a document from the repository's root, and a section.
PLAYBOOK = re.compile(r'(?P<document>docs/\S+\.md) §(?P<section>\d+(?:\.\d+)*)')


def test_every_playbook_the_program_names_is_a_section_that_exists() -> None:
    """A finding whose playbook does not resolve sends its reader to nothing; the references are read off the module."""
    references = {
        name: value for name, value in vars(reader).items() if isinstance(value, str) and PLAYBOOK.fullmatch(value)
    }

    assert references
    for name, reference in references.items():
        match = PLAYBOOK.fullmatch(reference)
        assert match is not None
        document = ROOT / match['document']
        assert document.is_file(), f'{name}: {reference}'
        assert match['section'] in sections(prose(document.read_text())), f'{name}: {reference}'


def test_the_mint_a_refusal_names_is_a_command_of_the_tree(rendered: reader.Settings) -> None:
    assert rendered.mint.split()[1:] in commands()


# -- Recorded checkpoints and canned OCI answers ----------------------------------------


def _checkpoint(*, address: str = settings.ADDRESS, address_id: str = ADDRESS_ID) -> bytes:
    """A checkpoint in the shape the committed one has, recording the box at `address`."""
    resources: list[dict[str, Any]] = [
        {'type': 'pulumi:pulumi:Stack', 'urn': 'urn:pulumi:state-backend::kluster-py::pulumi:pulumi:Stack::x'},
        {
            'type': reader.INSTANCE,
            'id': RECORDED_INSTANCE,
            'outputs': {'id': RECORDED_INSTANCE, 'state': 'RUNNING'},
        },
        {
            'type': reader.PUBLIC_IP,
            'id': address_id,
            'outputs': {
                'id': address_id,
                'ipAddress': address,
                'lifetime': 'RESERVED',
                'privateIpId': RECORDED_IP,
                'assignedEntityId': RECORDED_IP,
            },
        },
    ]
    return json.dumps({'version': 4, 'checkpoint': {'latest': {'resources': resources}}}).encode()


@dataclass
class Forge:
    """The forge as a case sets it up: it serves `body`, or raises `error`."""

    body: bytes = field(default_factory=_checkpoint)
    error: OSError | None = None
    asked: list[str] = field(default_factory=list[str])

    def __call__(self, url: str) -> bytes:
        self.asked.append(url)
        if self.error is not None:
            raise self.error
        return self.body


@dataclass
class Oci:
    """OCI as a case sets it up: the address assigned to `assigned`, a private IP launched at `launched`.

    `failing` maps an operation's method name to what it raises instead of
    answering. The one object serves as both clients, their methods being
    distinct.
    """

    assigned: str | None = RECORDED_IP
    address_id: str = ADDRESS_ID
    launched: dt.datetime = NOW - dt.timedelta(days=30)
    attachments: tuple[str, ...] = (LIVE_INSTANCE,)
    failing: dict[str, Exception] = field(default_factory=dict[str, Exception])
    asked: list[str] = field(default_factory=list[str])

    def clients(self) -> reader.Clients:
        return reader.Clients(network=self, compute=self)

    def _answer(self, operation: str, data: object) -> oci.response.Response:
        self.asked.append(operation)
        if operation in self.failing:
            raise self.failing[operation]
        return oci.response.Response(200, {}, data, None)

    def get_public_ip_by_ip_address(
        self, get_public_ip_by_ip_address_details: oci.core.models.GetPublicIpByIpAddressDetails
    ) -> oci.response.Response:
        address = get_public_ip_by_ip_address_details.ip_address
        assert address == settings.ADDRESS
        return self._answer(
            'get_public_ip_by_ip_address',
            oci.core.models.PublicIp(
                id=self.address_id,
                ip_address=address,
                lifetime='RESERVED',
                assigned_entity_id=self.assigned,
                assigned_entity_type='PRIVATE_IP' if self.assigned else None,
                lifecycle_state='ASSIGNED' if self.assigned else 'AVAILABLE',
            ),
        )

    def get_private_ip(self, private_ip_id: str) -> oci.response.Response:
        assert private_ip_id == self.assigned
        return self._answer(
            'get_private_ip',
            oci.core.models.PrivateIp(id=private_ip_id, vnic_id=LIVE_VNIC, time_created=self.launched, is_primary=True),
        )

    def list_vnic_attachments(self, compartment_id: str, *, vnic_id: str) -> oci.response.Response:
        assert compartment_id == conventions.OCI_TENANCY.compartments[conventions.STATE_BACKEND].require()
        assert vnic_id == LIVE_VNIC
        return self._answer(
            'list_vnic_attachments',
            [
                oci.core.models.VnicAttachment(instance_id=it, vnic_id=vnic_id, lifecycle_state='ATTACHED')
                for it in self.attachments
            ],
        )


def _read(rendered: reader.Settings, box: Oci, forge: Forge | None = None) -> reader.Verdict:
    return reader.reading(rendered, clients=box.clients(), now=NOW, get=forge or Forge())


def _replaced(age: dt.timedelta) -> Oci:
    """The address moved to a box launched `age` before now."""
    return Oci(assigned=LIVE_IP, launched=NOW - age)


def _service_error(status: int, code: str) -> oci.exceptions.ServiceError:
    return oci.exceptions.ServiceError(status, code, {}, f'{code} as OCI answers it')


# -- The verdict table ------------------------------------------------------------------


def test_the_address_on_the_private_ip_main_records_passes_naming_the_instance(rendered: reader.Settings) -> None:
    box = Oci()

    verdict = _read(rendered, box)

    assert verdict.passed
    assert RECORDED_INSTANCE in verdict.observed
    assert RECORDED_IP in verdict.observed
    assert box.asked == ['get_public_ip_by_ip_address']


def test_a_box_main_does_not_record_launched_within_the_grace_passes_naming_both(rendered: reader.Settings) -> None:
    """The boundary itself is inside: a landing still has until the launch plus the grace."""
    box = _replaced(settings.CHECKPOINT_GRACE)

    verdict = _read(rendered, box)

    assert verdict.passed
    for named in (LIVE_INSTANCE, LIVE_IP, RECORDED_INSTANCE):
        assert named in verdict.observed, named
    assert box.asked == ['get_public_ip_by_ip_address', 'get_private_ip', 'list_vnic_attachments']


def test_a_box_main_does_not_record_launched_before_the_grace_fails_into_its_playbook(
    rendered: reader.Settings,
) -> None:
    """A second past the boundary fails: a landing that never came."""
    verdict = _read(rendered, _replaced(settings.CHECKPOINT_GRACE + dt.timedelta(seconds=1)))

    assert verdict.playbook == reader.CHECKPOINT_PLAYBOOK
    for named in (LIVE_INSTANCE, LIVE_IP, RECORDED_INSTANCE, RECORDED_IP):
        assert named in verdict.observed, named


def test_an_address_assigned_to_nothing_fails_into_the_rebuild_playbook(rendered: reader.Settings) -> None:
    box = Oci(assigned=None)

    verdict = _read(rendered, box)

    assert verdict.playbook == reader.REBUILD_PLAYBOOK
    assert ADDRESS_ID in verdict.observed
    assert box.asked == ['get_public_ip_by_ip_address']


def test_an_address_main_records_under_another_ocid_fails_into_its_playbook_naming_both(
    rendered: reader.Settings,
) -> None:
    other = 'ocid1.publicip.oc1.phx.other'

    verdict = _read(rendered, Oci(address_id=other))

    assert verdict.playbook == reader.CHECKPOINT_PLAYBOOK
    assert other in verdict.observed
    assert ADDRESS_ID in verdict.observed


def test_a_checkpoint_that_records_no_such_address_fails_into_its_playbook_asking_oci_nothing(
    rendered: reader.Settings,
) -> None:
    box = Oci()

    verdict = _read(rendered, box, Forge(_checkpoint(address='192.0.2.10')))

    assert verdict.playbook == reader.CHECKPOINT_PLAYBOOK
    assert settings.ADDRESS in verdict.observed
    assert box.asked == []


@pytest.mark.parametrize(
    'error',
    [
        urllib.error.URLError(ConnectionRefusedError(111, 'Connection refused')),
        urllib.error.HTTPError('https://raw.githubusercontent.com/x', 503, 'Service Unavailable', Message(), None),
        TimeoutError('timed out'),
    ],
    ids=['refused', 'an error status', 'no answer in time'],
)
def test_a_forge_that_does_not_serve_the_checkpoint_points_back_to_the_monitoring_section(
    rendered: reader.Settings, error: OSError
) -> None:
    box = Oci()

    verdict = _read(rendered, box, Forge(error=error))

    assert verdict.playbook == reader.MONITORING_PLAYBOOK
    assert rendered.checkpoint_url in verdict.observed
    assert box.asked == []


@pytest.mark.parametrize(
    'body',
    [b'<html>rate limited</html>', b'[]', json.dumps({'checkpoint': {'latest': {}}}).encode()],
    ids=['not JSON', 'not an object', 'no resources'],
)
def test_a_document_that_is_no_checkpoint_points_back_to_the_monitoring_section(
    rendered: reader.Settings, body: bytes
) -> None:
    verdict = _read(rendered, Oci(), Forge(body))

    assert verdict.playbook == reader.MONITORING_PLAYBOOK
    assert rendered.checkpoint_url in verdict.observed


#: Each operation the reading asks OCI, in the order it asks.
OPERATIONS = ('get_public_ip_by_ip_address', 'get_private_ip', 'list_vnic_attachments')


@pytest.mark.parametrize('operation', OPERATIONS)
#: OCI's answers to a key it does not accept: one it cannot authenticate, and
#: one whose user is not let do the operation.
@pytest.mark.parametrize('status', [401, 403])
def test_a_key_oci_refuses_fails_into_the_mint_naming_its_secret(
    rendered: reader.Settings, operation: str, status: int
) -> None:
    box = _replaced(dt.timedelta(hours=1))
    box.failing[operation] = _service_error(status, 'NotAuthenticated' if status == 401 else 'NotAuthorized')

    verdict = _read(rendered, box)

    assert verdict.playbook == reader.KEY_PLAYBOOK
    assert rendered.key_secret in verdict.observed
    assert rendered.mint in verdict.observed
    assert box.asked == list(OPERATIONS[: OPERATIONS.index(operation) + 1])


@pytest.mark.parametrize('operation', OPERATIONS)
@pytest.mark.parametrize(
    'error',
    [
        _service_error(500, 'InternalServerError'),
        _service_error(404, 'NotAuthorizedOrNotFound'),
        oci.exceptions.RequestException('Connection aborted.'),
        oci.exceptions.ConnectTimeout('Connect timeout'),
    ],
    ids=['an error status', 'not found', 'a dropped connection', 'no connection in time'],
)
def test_an_oci_that_does_not_answer_points_back_to_the_monitoring_section(
    rendered: reader.Settings, operation: str, error: Exception
) -> None:
    box = _replaced(dt.timedelta(hours=1))
    box.failing[operation] = error

    verdict = _read(rendered, box)

    assert verdict.playbook == reader.MONITORING_PLAYBOOK
    assert rendered.key_secret not in verdict.observed


# -- The run ----------------------------------------------------------------------------


@pytest.fixture
def run_files(tmp_path: Path) -> list[str]:
    """The run's two arguments: the settings file the component renders, and a credential directory."""
    path = tmp_path / state_backend.CHECKPOINT_SETTINGS_FILE
    path.write_text(state_backend.checkpoint_settings())
    credentials = tmp_path / 'credentials'
    credentials.mkdir()
    return [str(path), str(credentials)]


def _run(
    argv: list[str], box: Oci, get: Callable[[str], bytes], caplog: pytest.LogCaptureFixture
) -> tuple[int, list[logging.LogRecord]]:
    with caplog.at_level(logging.INFO, logger=reader.log.name):
        status = reader.main(argv, now=NOW, clients=lambda _settings, _credentials: box.clients(), get=get)
    verdicts = [it for it in caplog.records if it.getMessage().startswith(f'{reader.CHECKPOINT}: ')]
    return status, verdicts


def test_a_run_that_passes_exits_zero_on_one_ok_line(run_files: list[str], caplog: pytest.LogCaptureFixture) -> None:
    status, verdicts = _run(run_files, Oci(), Forge(), caplog)

    assert status == 0
    (verdict,) = verdicts
    assert verdict.levelno == logging.INFO
    assert ': ok — ' in verdict.getMessage()


def test_a_run_that_fails_exits_one_on_one_failed_line_naming_its_playbook(
    run_files: list[str], caplog: pytest.LogCaptureFixture
) -> None:
    status, verdicts = _run(run_files, _replaced(dt.timedelta(days=16)), Forge(), caplog)

    assert status == 1
    (verdict,) = verdicts
    assert verdict.levelno == logging.ERROR
    assert verdict.getMessage().endswith(f'; playbook: {reader.CHECKPOINT_PLAYBOOK}')


@pytest.mark.parametrize(
    'files',
    [
        {},
        {'fingerprint': 'malformed', 'key_content': 'not a key', 'user': 'ocid1.user.oc1..reader'},
        {
            'fingerprint': 'aa:bb:cc:dd:ee:ff:00:11:22:33:44:55:66:77:88:99',
            'key_content': '',
            'user': 'ocid1.user.oc1..reader',
        },
    ],
    ids=['no file of the key', 'files the SDK cannot load', 'empty key'],
)
def test_a_key_the_sdk_cannot_load_ends_the_run_on_a_failed_line_into_the_mint(
    run_files: list[str], files: dict[str, str], caplog: pytest.LogCaptureFixture
) -> None:
    """The run builds its clients from the mounted files as the cluster does, and a key that does not load is the mint's."""
    for name, content in files.items():
        (Path(run_files[1]) / name).write_text(content)
    rendered = reader.Settings.read(Path(run_files[0]))

    with caplog.at_level(logging.INFO, logger=reader.log.name):
        status = reader.main(run_files, now=NOW, get=Forge())

    (verdict,) = [it.getMessage() for it in caplog.records if it.getMessage().startswith(f'{reader.CHECKPOINT}: ')]
    assert status == 1
    assert verdict.endswith(f'; playbook: {reader.KEY_PLAYBOOK}')
    assert rendered.key_secret in verdict
    assert rendered.mint in verdict
    assert 'not a key' not in verdict


class _Served(http.server.BaseHTTPRequestHandler):
    """Serves the committed checkpoint at every path, and records each request's User-Agent.

    Where `short` is set, it promises more bytes than it sends and closes: a
    response cut short.
    """

    agents: ClassVar[list[str | None]] = []
    body: ClassVar[bytes] = b''
    short: ClassVar[bool] = False

    def do_GET(self) -> None:
        type(self).agents.append(self.headers.get('User-Agent'))
        self.send_response(200)
        self.send_header('Content-Type', 'text/plain')
        self.send_header('Content-Length', str(len(self.body) + (1000 if self.short else 0)))
        self.end_headers()
        _ = self.wfile.write(self.body)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 -- the base class's own parameter name
        pass


@pytest.fixture
def loopback() -> Iterator[str]:
    """A loopback HTTP server serving the committed checkpoint, by its URL."""
    committed = stack_environment.checkpoint(ROOT, conventions.STACK_NAMES.state_backend)
    assert committed is not None
    _Served.body, _Served.agents, _Served.short = committed.read_bytes(), [], False
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), _Served)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{server.server_address[1]}/checkpoint.json'
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def test_the_fetch_reads_what_the_forge_serves_under_the_programs_own_agent(
    loopback: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ('http_proxy', 'HTTP_PROXY', 'all_proxy', 'ALL_PROXY'):
        monkeypatch.delenv(name, raising=False)

    served = reader.fetch(loopback)

    assert reader.recorded(json.loads(served), settings.ADDRESS) is not None
    assert _Served.agents == [reader.USER_AGENT]


def test_a_forge_nothing_listens_for_points_back_to_the_monitoring_section(
    rendered: reader.Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ('http_proxy', 'HTTP_PROXY', 'all_proxy', 'ALL_PROXY'):
        monkeypatch.delenv(name, raising=False)
    with socket.socket() as bound:
        bound.bind(('127.0.0.1', 0))
        port = bound.getsockname()[1]
    closed = dataclasses.replace(rendered, checkpoint_url=f'http://127.0.0.1:{port}/checkpoint.json')

    verdict = reader.reading(closed, clients=Oci().clients(), now=NOW)

    assert verdict.playbook == reader.MONITORING_PLAYBOOK
    assert closed.checkpoint_url in verdict.observed


def test_a_response_cut_short_points_back_to_the_monitoring_section(
    rendered: reader.Settings, loopback: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ('http_proxy', 'HTTP_PROXY', 'all_proxy', 'ALL_PROXY'):
        monkeypatch.delenv(name, raising=False)
    _Served.short = True
    cut = dataclasses.replace(rendered, checkpoint_url=loopback)

    verdict = reader.reading(cut, clients=Oci().clients(), now=NOW)

    assert verdict.playbook == reader.MONITORING_PLAYBOOK
    assert cut.checkpoint_url in verdict.observed
