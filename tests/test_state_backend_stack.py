"""The `state-backend` program, its component, its hooks and its two dynamic resources (rfc-006 §4).

Under mocks, one run of the whole program is read back for what its
resources hold of each other: the subnet and its one list and table, where
the box launches, what is secret, where the dump key may write and where the
hooks are bound. The security list's openings, the instance's options, the
secret outputs and the dump key's grant are not restated here: each carries
its reason at its declaration. The hooks are then exercised as functions, over
`kluster.lib.state_backend.state` with its tools replaced, and the two dynamic
resources' refusals over a fake stream and a local TLS server, and the
artifact object's deletes over a fake bucket.

The files committed beside the Butane template are written into a directory
of the run's own and pointed at, since the checkout's may not hold them yet.
"""

from __future__ import annotations

import base64
import dataclasses
import datetime as dt
import gzip
import hashlib
import importlib
import inspect
import ipaddress
import json
import lzma
import random
import re
import shlex
import shutil
import site
import socket
import ssl
import subprocess as sp
import threading
import uuid
from collections.abc import AsyncGenerator, Callable, Generator, Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
from typing import Any, cast
from urllib import parse as urllib_parse

import process_sessions
import pulumi
import pulumi.dynamic as dynamic
import pulumi_b2 as b2
import pulumi_oci as oci
import pytest
import pytest_asyncio
from credentials_command_tree import named_commands
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from mock_monitor import Recorder, declaring, run_under_backstop

# The SDK ships no stubs.
from oci.exceptions import ServiceError  # pyright: ignore[reportMissingTypeStubs]
from scratch_projects import scratch_project

from kluster import conventions
from kluster.components import state_backend as component
from kluster.components.state_backend import hooks
from kluster.lib import bundle, stack_environment
from kluster.lib.state_backend import committed, permission, render, settings, state, table
from kluster.providers import oci_objects, postgres_tls
from kluster.scripts.credentials import age, derived, escrow, pki
from kluster.stacks import state_backend as program

NAME = conventions.STATE_BACKEND

#: How a secret arrives on the wire: Pulumi's special-signature key, carrying
#: the signature that means "secret", beside the value itself.
SECRET_SIG = '4dabf18193072939515e22adb298388d'
SECRET_MARK = '1b47061264138c4ac30d75fd1eb44270'

#: Stand-ins that open nothing and say so if they reach a diff.
OCI_USER = 'ocid1.user.oc1..a-fake-appliance-user'
OCI_FINGERPRINT = 'aa:bb:cc:a-fake-fingerprint'
OCI_KEY = 'a-fake-oci-private-key-that-signs-nothing'
B2_KEY_ID = 'a-fake-b2-management-key-id'
B2_KEY = 'a-fake-b2-management-key'
DUMP_KEY_ID = 'a-fake-dump-key-id-0000001'
DUMP_KEY = 'a-fake-dump-key-that-writes-nothing'
#: Where the Ignition writes the dump's environment, the dump key among it.
DUMP_ENV_FILE = '/etc/kluster/state-dump.env'
DUMP_BUCKET_ID = 'a-fake-dump-bucket-id'
#: Where the Ignition writes the recipients the dump is encrypted to.
RECIPIENTS_FILE = '/etc/kluster/age-recipients.txt'

#: The alphabet of an age recipient's data part.
BECH32 = 'qpzry9x8gf2tvdw0s3jn54khce6mua7l'

#: Recipients in the form `age-keygen` draws, which is all a program reader
#: holds one to.
CURRENT = 'age1currentcurrentcurrentcurrentcurrentcurrentcurrentcurrentzz'
AHEAD = 'age1aheadaheadaheadaheadaheadaheadaheadaheadaheadaheadaheadzz'
DRILL = 'age1drilldrilldrilldrilldrilldrilldrilldrilldrilldrilldrillzzzz'

#: The availability domain that offers the shape, among two that are listed.
OFFERING = 'Uocm:PHX-AD-2'

INSTANCE = 'oci:Core/instance:Instance'
SECURITY_LIST = 'oci:Core/securityList:SecurityList'
SUBNET = 'oci:Core/subnet:Subnet'
ROUTE_TABLE = 'oci:Core/routeTable:RouteTable'
INTERNET_GATEWAY = 'oci:Core/internetGateway:InternetGateway'
#: The engine's type token for a provider resource, before the package it serves.
PROVIDER = 'pulumi:providers:'
PUBLIC_IP = 'oci:Core/publicIp:PublicIp'
DUMP_BUCKET = 'b2:index/bucket:Bucket'
DUMP_KEY_TYPE = 'b2:index/applicationKey:ApplicationKey'
READINESS = 'pulumi-python:dynamic/postgres_tls:Readiness'


def _host_key() -> str:
    return (
        Ed25519PrivateKey.generate()
        .private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH, serialization.NoEncryption())
        .decode()
    )


@dataclasses.dataclass(frozen=True)
class Machine:
    """The keys the box is rendered from, and the committed files beside them."""

    keys: component.Keys
    authority: pki.Authority
    directory: Path


def _machine(directory: Path) -> Machine:
    authority = pki.Authority.from_pem(pki.generate_ca_key())
    server = authority.issue_server(settings.ADDRESS)
    keys = component.Keys(
        ca_certificate=authority.certificate().cert_pem.decode(),
        server_certificate=server.cert_pem.decode(),
        server_key=server.key_pem.decode(),
        ssh_host_key=_host_key(),
    )
    directory.mkdir(parents=True, exist_ok=True)
    _ = (directory / committed.HOST_KEY.name).write_text(f'{committed.public_host_key(keys.ssh_host_key)}\n')
    (current, *_) = committed.backup_window()
    _ = (directory / committed.BACKUP_RECIPIENTS.name).write_text(f'# comment\n{current} {CURRENT}\n')
    _ = (directory / committed.DRILL_RECIPIENT.name).write_text(f'{DRILL}\n')
    return Machine(keys=keys, authority=authority, directory=directory)


@contextmanager
def _files_in(monkeypatch: pytest.MonkeyPatch, directory: Path) -> Generator[None]:
    for attribute in ('HOST_KEY', 'BACKUP_RECIPIENTS', 'DRILL_RECIPIENT'):
        path: Path = getattr(committed, attribute)
        monkeypatch.setattr(committed, attribute, directory / path.name)
    yield


def _config(keys: component.Keys) -> dict[str, str]:
    return {
        f'kluster:{program.OCI_USER_OCID}': OCI_USER,
        f'kluster:{program.OCI_FINGERPRINT}': OCI_FINGERPRINT,
        f'kluster:{program.OCI_PRIVATE_KEY}': OCI_KEY,
        f'kluster:{program.B2_KEY_ID}': B2_KEY_ID,
        f'kluster:{program.B2_KEY}': B2_KEY,
        f'kluster:{program.CA_CERTIFICATE}': keys.ca_certificate,
        f'kluster:{program.SERVER_CERTIFICATE}': keys.server_certificate,
        f'kluster:{program.SERVER_KEY}': keys.server_key,
        f'kluster:{program.SSH_HOST_KEY}': keys.ssh_host_key,
    }


class Appliance(Recorder):
    """What OCI and B2 answer that the program's inputs do not carry."""

    def __init__(self, *, address: str = settings.ADDRESS) -> None:
        super().__init__()
        self.address = address

    def computed(self, args: pulumi.runtime.MockResourceArgs) -> dict[str, Any]:
        match args.typ:
            case 'oci:Core/publicIp:PublicIp':
                return {'ipAddress': self.address}
            case 'b2:index/applicationKey:ApplicationKey':
                return {'applicationKeyId': DUMP_KEY_ID, 'applicationKey': DUMP_KEY}
            case 'b2:index/bucket:Bucket':
                return {'bucketId': DUMP_BUCKET_ID}
            case _:
                return {}

    def answer(self, args: pulumi.runtime.MockCallArgs) -> dict[str, Any]:
        match args.token:
            case 'oci:ObjectStorage/getNamespace:getNamespace':
                return {'namespace': 'a-namespace'}
            case 'oci:Identity/getAvailabilityDomains:getAvailabilityDomains':
                return {'availabilityDomains': [{'name': 'Uocm:PHX-AD-1'}, {'name': OFFERING}]}
            case 'oci:Core/getShapes:getShapes':
                offered = cast('dict[str, Any]', args.args).get('availabilityDomain') == OFFERING
                return {'shapes': [{'name': settings.SHAPE if offered else 'VM.Standard.E4.Flex'}]}
            case 'oci:Core/getVnicAttachments:getVnicAttachments':
                return {'vnicAttachments': [{'vnicId': 'a-vnic', 'state': 'ATTACHED'}]}
            case 'oci:Core/getPrivateIps:getPrivateIps':
                return {'privateIps': [{'id': 'secondary', 'isPrimary': False}, {'id': 'primary', 'isPrimary': True}]}
            case _:
                return {}


async def _run(monitor: Appliance, machine: Machine, *, generation: int | None = None) -> Appliance:
    config = _config(machine.keys)
    if generation is not None:
        config[f'kluster:{program.DUMP_KEY_GENERATION}'] = str(generation)
    pulumi.runtime.set_all_config(config)
    _ = await run_under_backstop(monitor, stack=NAME)
    async with declaring():
        await program.main()
    return monitor


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def run(tmp_path_factory: pytest.TempPathFactory) -> AsyncGenerator[Appliance]:
    """The whole program, declared once: every case below reads the same run."""
    machine = _machine(tmp_path_factory.mktemp('machine'))
    with pytest.MonkeyPatch.context() as monkeypatch, _files_in(monkeypatch, machine.directory):
        yield await _run(Appliance(), machine)


def _id_of(run: Appliance, typ: str) -> str:
    """The id the monitor hands the one resource of `typ` the run declares."""
    (declared,) = run.of_type(typ)
    return f'{declared.name}_id'


def _one(run: Appliance, typ: str) -> dict[str, Any]:
    (declared,) = run.of_type(typ)
    return declared.inputs


def _secret(value: object) -> bool:
    return isinstance(value, dict) and cast('dict[str, object]', value).get(SECRET_SIG) == SECRET_MARK


# --------------------------------------------------------------------------
# The network.
# --------------------------------------------------------------------------


def test_the_subnet_carries_only_the_programs_list_and_table(run: Appliance) -> None:
    subnet = _one(run, SUBNET)

    assert subnet['securityListIds'] == [_id_of(run, SECURITY_LIST)]
    assert subnet['routeTableId'] == _id_of(run, ROUTE_TABLE)
    assert _one(run, ROUTE_TABLE)['routeRules'] == [
        {'networkEntityId': _id_of(run, INTERNET_GATEWAY), 'destination': '0.0.0.0/0', 'destinationType': 'CIDR_BLOCK'}
    ]


def _route_table_ids(inputs: object) -> Iterator[object]:
    """Every `routeTableId` an input holds, at any depth."""
    if isinstance(inputs, dict):
        for key, value in cast('dict[str, object]', inputs).items():
            if key == 'routeTableId':
                yield value
            yield from _route_table_ids(value)
    elif isinstance(inputs, list):
        for value in cast('list[object]', inputs):
            yield from _route_table_ids(value)


def test_the_subnet_is_the_only_resource_handed_a_route_table(run: Appliance) -> None:
    """No route table on the interface's address or on the internet gateway (state-backend.md §1).

    OCI attaches one in two more places: to a private address, the
    interface's included, and to an internet gateway for ingress routing.
    The stack declares neither, so Pulumi compares neither, and declaring
    one later is this case going red rather than a silent change.
    """
    holding = {(declared.typ, declared.name) for declared in run.declared if list(_route_table_ids(declared.inputs))}

    assert holding == {(SUBNET, declared.name) for declared in run.of_type(SUBNET)}
    assert run.of_type('oci:Core/privateIp:PrivateIp') == []
    assert len(run.of_type(ROUTE_TABLE)) == 1


# --------------------------------------------------------------------------
# What the program brings in.
# --------------------------------------------------------------------------


def test_no_resource_the_program_declares_is_imported(run: Appliance) -> None:
    """Every resource is the program's own: none carries an import id.

    An import is a lost state's repair, made as a change of its own and taken
    out once applied (physical/state-backend.md §7.5, "Losing it"). A
    declaration that keeps one is a resource the engine refuses to replace, so
    the driver refuses every run that would replace it.
    """
    imported = sorted(request.type for request in run.requested if request.importId)

    assert run.requested, 'the program declared nothing, so the assertion below is vacuous'
    assert not imported, f'declared with an import id: {", ".join(imported)}'


# --------------------------------------------------------------------------
# The server certificate's expiry, a stack output.
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_program_exports_when_the_configured_certificate_expires(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    machine = _machine(tmp_path)
    exported: dict[str, object] = {}

    def export(name: str, value: object) -> None:
        exported[name] = value

    monkeypatch.setattr(program.pulumi, 'export', export)

    with _files_in(monkeypatch, machine.directory):
        _ = await _run(Appliance(), machine)

    certificate = pki.not_valid_after(machine.keys.server_certificate.encode())
    assert exported == {settings.CERTIFICATE_EXPIRY_OUTPUT: certificate.isoformat()}


# --------------------------------------------------------------------------
# The box.
# --------------------------------------------------------------------------


def test_metadata_is_secret_as_an_input(run: Appliance) -> None:
    assert _secret(_one(run, INSTANCE)['metadata'])


def test_metadata_carries_the_ignition_and_nothing_else(run: Appliance) -> None:
    # A second entry would be a secret value of its own, which the driver
    # searches the checkpoint for in the clear: the dump key's id beside the
    # Ignition would refuse every write, since that id is the key's resource id.
    metadata = _one(run, INSTANCE)['metadata']['value']

    assert set(metadata) == {'user_data'}
    assert DUMP_KEY_ID in _file(_booted(metadata), DUMP_ENV_FILE)


def _booted(metadata: dict[str, str]) -> dict[str, Any]:
    """The machine an instance's `metadata` boots, read as Ignition reads it: the document `replace` names in it."""
    document = json.loads(base64.b64decode(metadata['user_data']))
    return json.loads(_contents(document['ignition']['config']['replace']))


def _post_quantum_recipients(count: int) -> tuple[str, ...]:
    """Strings the size of post-quantum age recipients, and as hard to compress."""
    drawn = random.Random(count)
    prefix = f'{age.PUBLIC_PREFIX}pq1'
    return tuple(prefix + ''.join(drawn.choices(BECH32, k=1959 - len(prefix))) for _ in range(count))


def test_a_box_with_three_post_quantum_recipients_fits_its_metadata(tmp_path: Path) -> None:
    """The backup window and the drill's identity, each a recipient of the larger kind, leave the box within the bound."""
    recipients = _post_quantum_recipients(3)
    machine = dataclasses.replace(_render_machine(_machine(tmp_path).keys), age_recipients=recipients)

    metadata = component.launch_metadata(machine)

    assert _file(_booted(metadata), RECIPIENTS_FILE).split() == list(recipients)


@pytest.mark.asyncio
async def test_a_box_over_the_metadata_bound_is_refused_before_anything_is_declared(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OCI would refuse the launch after the old box is gone, so the plan refuses it, whatever it knows of the keys."""
    machine = _machine(tmp_path)
    monitor = Appliance()

    def many() -> tuple[str, ...]:
        return _post_quantum_recipients(20)

    monkeypatch.setattr(committed, 'age_recipients', many)
    with _files_in(monkeypatch, machine.directory), pytest.raises(ValueError, match='extendedMetadata'):
        _ = await _run(monitor, machine)

    assert {declared.typ for declared in monitor.declared if not declared.typ.startswith(PROVIDER)} == set()


def test_the_bill_of_materials_is_in_the_clear_and_names_no_secret(run: Appliance, tmp_path: Path) -> None:
    extended = _one(run, INSTANCE)['extendedMetadata']

    assert not _secret(extended)
    # Every component the bill names, whatever the keys: its names do not
    # depend on the values it digests.
    assert set(extended) == set(render.bill_of_materials(_render_machine(_machine(tmp_path).keys)))
    assert 'b2_dump_key' not in extended


def test_the_box_launches_where_the_shape_is_offered_into_the_programs_subnet(run: Appliance) -> None:
    instance = _one(run, INSTANCE)

    assert instance['availabilityDomain'] == OFFERING
    assert instance['createVnicDetails']['subnetId'] == _id_of(run, SUBNET)


def test_the_reserved_address_points_at_the_primary_private_address(run: Appliance) -> None:
    assert _one(run, PUBLIC_IP)['privateIpId'] == 'primary'


def test_the_readiness_resource_names_the_instance_and_waits_on_the_held_address(run: Appliance) -> None:
    readiness = _one(run, READINESS)

    assert readiness['instance_id'] == _id_of(run, INSTANCE)
    assert readiness['address'] == settings.ADDRESS


@pytest.mark.asyncio
async def test_a_reservation_at_another_address_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    machine = _machine(tmp_path)

    with (
        _files_in(monkeypatch, machine.directory),
        pytest.raises(ValueError, match=rf'reserved address is 192\.0\.2\.99, .* {settings.ADDRESS}'),
    ):
        _ = await _run(Appliance(address='192.0.2.99'), machine)


# --------------------------------------------------------------------------
# What is secret.
# --------------------------------------------------------------------------


def test_the_oci_providers_user_and_fingerprint_are_secret(run: Appliance) -> None:
    provider = _one(run, 'pulumi:providers:oci')

    assert provider['userOcid'] == {SECRET_SIG: SECRET_MARK, 'value': OCI_USER}
    assert provider['fingerprint'] == {SECRET_SIG: SECRET_MARK, 'value': OCI_FINGERPRINT}
    assert _secret(provider['privateKey'])


def _sdk_class(token: str) -> type:
    """The SDK class a type token registers: `<package>:<module>/<camel>:<Class>`."""
    package, module, name = token.split(':')
    root: ModuleType = {'oci': oci, 'b2': b2}[package]
    area = module.split('/')[0]
    found: ModuleType = root if area == 'index' else importlib.import_module(f'{root.__name__}.{area.lower()}')
    cls: type = getattr(found, name)
    return cls


def _output_names(cls: type) -> set[str]:
    names: set[str] = set()
    for klass in cls.__mro__:
        for attribute in vars(klass).values():
            if isinstance(attribute, property) and (name := getattr(attribute.fget, '_pulumi_name', None)):
                names.add(name)
    return names


def test_every_additional_secret_output_names_an_output_of_its_resource(run: Appliance) -> None:
    # A name spelled wrong -- `createdby` -- leaves the real output in the
    # clear, and neither the engine nor the checkpoint check notices.
    declared = {
        request.type: list(request.additionalSecretOutputs)
        for request in run.requested
        if request.additionalSecretOutputs
        and not request.type.startswith(('pulumi:providers:', 'pulumi-python:'))
        and request.custom
    }

    assert declared
    for token, names in declared.items():
        assert set(names) <= _output_names(_sdk_class(token)), token


def test_the_output_name_reader_reads_names_rather_than_attributes() -> None:
    # The control for the case above: a misspelled name is outside the set.
    names = _output_names(oci.objectstorage.Bucket)

    assert 'createdBy' in names
    assert 'createdby' not in names
    assert 'created_by' not in names


# --------------------------------------------------------------------------
# The dump bucket and its key.
# --------------------------------------------------------------------------


def test_the_dump_key_is_confined_to_the_dump_bucket_and_the_retained_prefix(run: Appliance) -> None:
    key = _one(run, DUMP_KEY_TYPE)

    assert key['bucketIds'] == [DUMP_BUCKET_ID]
    # Where the key may write is where the retention rule reads.
    (rule,) = _one(run, DUMP_BUCKET)['lifecycleRules']
    assert key['namePrefix'] == rule['fileNamePrefix']


@pytest.mark.asyncio
async def test_a_new_dump_key_generation_is_a_new_key_name(
    run: Appliance, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bumping the generation is the dump key's rotation, and the name is the one input a bump changes: a bump that kept it would replace no key."""
    machine = _machine(tmp_path)

    with _files_in(monkeypatch, machine.directory):
        bumped = await _run(Appliance(), machine, generation=program.FIRST_DUMP_KEY_GENERATION + 1)

    assert _one(bumped, DUMP_KEY_TYPE)['keyName'] != _one(run, DUMP_KEY_TYPE)['keyName']


def test_the_dump_buckets_retention_is_one_rule_on_the_dump_prefix(run: Appliance) -> None:
    (rule,) = _one(run, DUMP_BUCKET)['lifecycleRules']

    assert rule['fileNamePrefix']
    assert rule['daysFromUploadingToHiding']


# --------------------------------------------------------------------------
# Where the hooks are bound.
# --------------------------------------------------------------------------


def _bound(request: Any) -> dict[str, list[str]]:
    binding = request.hooks
    kinds = ('before_create', 'after_create', 'before_update', 'after_update', 'before_delete', 'after_delete')
    return {kind: list(getattr(binding, kind)) for kind in kinds if list(getattr(binding, kind))}


def test_the_stacks_own_providers_sign_every_resource_and_every_call(run: Appliance) -> None:
    # A default provider configures itself from the workstation's own OCI
    # configuration, and nothing in this stack's configuration disables it
    # yet: the program's two are what keep every write on the appliance's
    # own credentials (rfc-006 §4.1).
    expected = {
        declared.typ.removeprefix(PROVIDER): f'::{declared.name}::'
        for declared in run.declared
        if declared.typ.startswith(PROVIDER)
    }
    native = [declaration for declaration in run.declared if declaration.typ.split(':')[0] in expected]
    tokens = {call.token for call in run.called}

    assert {'oci', 'b2'} <= set(expected)
    assert native
    for declaration in native:
        assert expected[declaration.typ.split(':')[0]] in declaration.provider, (declaration.typ, declaration.name)
    assert tokens
    for token in tokens:
        assert expected['oci'] in run.called_through(token), token


# --------------------------------------------------------------------------
# Refused before anything is declared.
# --------------------------------------------------------------------------


def _commands_named(refusal: BaseException) -> list[list[str]]:
    """The leaf of each `credentials` command a refusal names, in its order, refused unless the parser carries it.

    A refusal names its remedy in backticks. What is returned is the leaf as
    the parser reads it -- subject, row, verb -- so the options after it (a
    `--rotate`) and their values are left out, and a row named only as an
    option's value is not taken for the row. The parser is read when the
    refusal is, since the backup generations' rows are the window the settings
    name at that moment.
    """
    named = named_commands(str(refusal))
    assert named, f'{refusal} names no `credentials` command'
    return [['credentials', *leaf] for leaf, _ in named]


def _command_named(refusal: BaseException) -> list[str]:
    """The words of the one `credentials` command a refusal names, refused unless the parser carries it."""
    (named,) = _commands_named(refusal)
    return named


@pytest.mark.asyncio
async def test_a_host_key_the_committed_line_does_not_name_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    machine = _machine(tmp_path)
    _ = (tmp_path / committed.HOST_KEY.name).write_text(f'{committed.public_host_key(_host_key())}\n')

    with _files_in(monkeypatch, machine.directory), pytest.raises(ValueError) as refused:
        _ = await _run(Appliance(), machine)

    assert derived.STATE_BACKEND_HOST_KEY_ROW in _command_named(refused.value)


@pytest.mark.asyncio
async def test_a_server_key_that_does_not_open_its_certificate_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    machine = _machine(tmp_path)
    other = machine.authority.issue_server(settings.ADDRESS)
    keys = dataclasses.replace(machine.keys, server_key=other.key_pem.decode())

    with _files_in(monkeypatch, machine.directory), pytest.raises(ValueError) as refused:
        _ = await _run(Appliance(), dataclasses.replace(machine, keys=keys))

    assert derived.STATE_BACKEND_SERVER_ROW in _command_named(refused.value)


#: Each committed file, and the `credentials derived` rows that write it in
#: the order a refusal names them, as the writers spell their rows.
ABSENT = {
    'host-key': (committed.HOST_KEY.name, (derived.STATE_BACKEND_HOST_KEY_ROW,)),
    'backup-recipients': (committed.BACKUP_RECIPIENTS.name, tuple(map(escrow.row_name, escrow.backup_labels()))),
    'drill-recipient': (committed.DRILL_RECIPIENT.name, (derived.DRILL_AGE_IDENTITY_ROW,)),
}


def _generating(rows: Iterable[str]) -> list[list[str]]:
    """The command that writes each row's file, as a refusal names it."""
    return [['credentials', 'derived', row, 'generate'] for row in rows]


@pytest.mark.asyncio
@pytest.mark.parametrize(('file', 'rows'), ABSENT.values(), ids=ABSENT.keys())
async def test_a_committed_file_absent_is_refused_naming_its_writers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, file: str, rows: tuple[str, ...]
) -> None:
    machine = _machine(tmp_path)
    (tmp_path / file).unlink()

    with _files_in(monkeypatch, machine.directory), pytest.raises(committed.Refused) as refused:
        _ = await _run(Appliance(), machine)

    assert _commands_named(refused.value) == _generating(rows)


@pytest.mark.parametrize(
    ('generation', 'width'),
    [(committed.FIRST_GENERATION, 1), (committed.FIRST_GENERATION + 1, 2)],
    ids=['first', 'after-a-rotation'],
)
def test_an_absent_recipients_file_names_each_generation_of_the_window_current_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, generation: int, width: int
) -> None:
    monkeypatch.setattr(settings, 'AGE_GENERATION', generation)

    with pytest.raises(committed.Refused) as refused:
        _ = committed.backup_recipients(tmp_path / committed.BACKUP_RECIPIENTS.name)

    window = escrow.backup_labels()
    assert (window[0], len(window)) == (f'{escrow.BACKUP}/{generation}', width)
    assert _commands_named(refused.value) == _generating(map(escrow.row_name, window))


def test_a_recipients_file_that_stops_at_the_generation_before_is_refused_naming_the_current_ones_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A rotation between its pin bump and its row.
    monkeypatch.setattr(settings, 'AGE_GENERATION', committed.FIRST_GENERATION + 1)
    current, previous = committed.backup_window()
    backup, drill = tmp_path / 'backup', tmp_path / 'drill'
    _ = backup.write_text(f'{previous} {CURRENT}\n')
    _ = drill.write_text(f'{DRILL}\n')

    with pytest.raises(ValueError) as refused:
        _ = committed.age_recipients(backup=backup, drill=drill)

    assert _commands_named(refused.value) == _generating([escrow.row_name(current)])


@pytest.mark.parametrize(
    'ahead', [(0, 1), (1,), (1, 2)], ids=['ordinary', 'compromise, one row run', 'compromise, both rows run']
)
def test_a_recipients_file_with_a_newer_generation_is_refused_naming_the_pin_and_no_command(
    tmp_path: Path, ahead: tuple[int, ...]
) -> None:
    # A rotation whose pin bump is missing: every line the box needs may be
    # there, and the new generation's would go unused. After a compromise the
    # current generation's row would make the compromised key a recipient
    # again.
    labels = [f'{escrow.BACKUP}/{settings.AGE_GENERATION + step}' for step in ahead]
    backup, drill = tmp_path / 'backup', tmp_path / 'drill'
    _ = backup.write_text(''.join(f'{label} {AHEAD}\n' for label in labels))
    _ = drill.write_text(f'{DRILL}\n')

    with pytest.raises(ValueError) as refused:
        _ = committed.age_recipients(backup=backup, drill=drill)

    assert named_commands(str(refused.value)) == []
    assert 'settings.AGE_GENERATION' in str(refused.value)


def test_a_line_the_window_has_left_is_refused_naming_the_row_that_drops_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, 'AGE_GENERATION', committed.FIRST_GENERATION + 2)
    current, previous = committed.backup_window()
    left = f'{escrow.BACKUP}/{committed.FIRST_GENERATION}'
    backup, drill = tmp_path / 'backup', tmp_path / 'drill'
    _ = backup.write_text(f'{left} {AHEAD}\n{previous} {AHEAD}\n{current} {CURRENT}\n')
    _ = drill.write_text(f'{DRILL}\n')

    with pytest.raises(ValueError) as refused:
        _ = committed.age_recipients(backup=backup, drill=drill)

    assert left in str(refused.value)
    assert _commands_named(refused.value) == _generating([escrow.row_name(current)])


def test_the_box_encrypts_to_the_window_then_the_drill(tmp_path: Path) -> None:
    (current, *_) = committed.backup_window()
    backup, drill = tmp_path / 'backup', tmp_path / 'drill'
    _ = backup.write_text(f'{current} {CURRENT}\n')
    _ = drill.write_text(f'{DRILL}\n')

    assert committed.age_recipients(backup=backup, drill=drill) == (CURRENT, DRILL)


@pytest.mark.parametrize(
    'line',
    [
        'AGE-SECRET-KEY-1QQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQ',
        'age1pq1notclassic',
        'ssh-ed25519 AAAA',
    ],
)
def test_a_recipient_not_in_the_drawn_form_is_refused_unquoted(tmp_path: Path, line: str) -> None:
    (current, *_) = committed.backup_window()
    backup = tmp_path / 'backup'
    _ = backup.write_text(f'{current} {line.replace(" ", "")}\n')

    with pytest.raises(committed.Refused) as refused:
        _ = committed.backup_recipients(backup)

    assert line.replace(' ', '')[4:] not in str(refused.value)


# --------------------------------------------------------------------------
# The two spellings held equal.
# --------------------------------------------------------------------------


def test_the_readers_spell_what_the_writers_spell() -> None:
    assert committed.BACKUP_LABEL_PREFIX == escrow.BACKUP
    assert committed.backup_window() == escrow.backup_labels()
    assert committed.HOST_KEY_ROW == derived.STATE_BACKEND_HOST_KEY_ROW
    assert committed.DRILL_RECIPIENT_ROW == derived.DRILL_AGE_IDENTITY_ROW
    assert component.SERVER_ROW == derived.STATE_BACKEND_SERVER_ROW
    assert all(committed.backup_row(label) == escrow.row_name(label) for label in escrow.backup_labels())


def test_the_program_reads_the_keys_the_rows_write() -> None:
    assert (program.OCI_USER_OCID, program.OCI_FINGERPRINT, program.OCI_PRIVATE_KEY) == (
        derived.OCI_USER_KEY,
        derived.OCI_FINGERPRINT_KEY,
        derived.OCI_PRIVATE_KEY_KEY,
    )
    assert (oci_objects.USER_CONFIG, oci_objects.FINGERPRINT_CONFIG, oci_objects.PRIVATE_KEY_CONFIG) == (
        derived.OCI_USER_KEY,
        derived.OCI_FINGERPRINT_KEY,
        derived.OCI_PRIVATE_KEY_KEY,
    )
    assert (program.B2_KEY_ID, program.B2_KEY) == (derived.B2_KEY_ID_KEY, derived.B2_KEY_KEY)
    assert (program.SERVER_KEY, program.SERVER_CERTIFICATE, program.CA_CERTIFICATE, program.SSH_HOST_KEY) == (
        derived.SERVER_KEY_KEY,
        derived.SERVER_CERT_KEY,
        derived.CA_CERT_KEY,
        derived.HOST_KEY_KEY,
    )


# --------------------------------------------------------------------------
# The render: a function of the commit (rfc-006 §4.4).
# --------------------------------------------------------------------------


def _render_machine(keys: component.Keys) -> render.Machine:
    return render.machine(
        ca_cert=keys.ca_certificate,
        server_cert=keys.server_certificate,
        server_key=keys.server_key,
        ssh_host_key=keys.ssh_host_key,
        age_recipients=(CURRENT, DRILL),
        dump_key_id=DUMP_KEY_ID,
        dump_key=DUMP_KEY,
    )


def test_two_renders_from_the_same_inputs_are_equal_byte_for_byte(tmp_path: Path) -> None:
    keys = _machine(tmp_path).keys

    first, second = _render_machine(keys), _render_machine(keys)

    assert render.render_ignition(first) == render.render_ignition(second)
    assert render.bill_of_materials(first) == render.bill_of_materials(second)


def _changed(field: str, value: object, machine: Machine) -> object:
    """Another valid value for one field of the render."""
    other = _machine(machine.directory / 'other')
    match field:
        case 'ca_cert':
            return other.keys.ca_certificate
        case 'server_cert':
            return machine.authority.issue_server(settings.ADDRESS).cert_pem.decode()
        case 'server_key':
            return other.keys.server_key
        case 'ssh_host_key':
            return other.keys.ssh_host_key
        case _:
            pass
    if isinstance(value, tuple):
        return (*value, 'another')  # pyright: ignore[reportUnknownVariableType]
    if isinstance(value, int):
        return value + 1
    return f'{value}-another'


@pytest.mark.parametrize('field', [spec.name for spec in dataclasses.fields(render.Machine)])
def test_each_single_input_change_moves_exactly_its_own_digest(tmp_path: Path, field: str) -> None:
    machine = _machine(tmp_path)
    before = _render_machine(machine.keys)
    after = dataclasses.replace(before, **{field: _changed(field, getattr(before, field), machine)})

    old, new = render.bill_of_materials(before), render.bill_of_materials(after)
    moved = {key for key in old.keys() | new.keys() if old.get(key) != new.get(key)}

    # The dump key's secret has no public half; it is named by its id, which
    # moves with it.
    assert moved == (set() if field == 'b2_dump_key' else {field})


# --------------------------------------------------------------------------
# The rendered box: what a client on the network can reach.
# --------------------------------------------------------------------------


def _containers(ignition: dict[str, Any]) -> dict[str, list[str]]:
    """Each unit that runs a container, by name: its `ExecStart` as an argument vector."""
    found: dict[str, list[str]] = {}
    for unit in ignition['systemd']['units']:
        lines = str(unit.get('contents', '')).replace('\\\n', ' ').splitlines()
        for line in lines:
            if line.startswith('ExecStart=/usr/bin/podman run '):
                found[unit['name']] = shlex.split(line.removeprefix('ExecStart='))
    return found


def _options(argv: list[str], option: str) -> list[str]:
    return [argv[at + 1] for at, arg in enumerate(argv) if arg == option]


def _image(argv: list[str]) -> str:
    (image,) = [arg for arg in argv if '@sha256:' in arg]
    return image


def _contents(resource: dict[str, Any]) -> str:
    """The text an Ignition resource holds in its `data:` URL, decompressed where it says so."""
    head, _, body = str(resource['source']).partition(',')
    raw = base64.b64decode(body) if head.endswith(';base64') else urllib_parse.unquote_to_bytes(body)
    return (gzip.decompress(raw) if resource.get('compression') == 'gzip' else raw).decode()


def _file(ignition: dict[str, Any], path: str) -> str:
    (entry,) = [entry for entry in ignition['storage']['files'] if entry['path'] == path]
    return _contents(entry['contents'])


def _host_path(argv: list[str], inside: str) -> str:
    """The host path behind a path inside the container, through the unit's `--volume`s."""
    for volume in _options(argv, '--volume'):
        host, mounted, *_ = volume.split(':')
        if inside.startswith(mounted.rstrip('/') + '/'):
            return host + inside.removeprefix(mounted)
    raise AssertionError(f'{inside} is under no volume of {argv}')


def _rules(text: str) -> list[list[str]]:
    return [line.split() for line in text.splitlines() if line.strip() and not line.lstrip().startswith('#')]


@pytest.fixture(scope='module')
def rendered(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    machine = _machine(tmp_path_factory.mktemp('rendered'))
    return json.loads(render.render_ignition(_render_machine(machine.keys)))


def test_the_network_reaches_the_pinned_pooler_alone(rendered: dict[str, Any]) -> None:
    """One container is published, on the clients' port, and it runs the pooler's pin; Postgres has no network."""
    containers = _containers(rendered)
    published = {name: _options(argv, '--publish') for name, argv in containers.items() if '--publish' in argv}

    assert len(published) == 1
    ((pooler, ports),) = published.items()
    assert ports == [f'{settings.PORT}:{settings.PORT}']
    assert _image(containers[pooler]) == settings.PGBOUNCER_IMAGE
    (postgres,) = [name for name, argv in containers.items() if _image(argv) == settings.POSTGRES_IMAGE]
    assert _options(containers[postgres], '--network') == ['none']


def test_postgres_admits_no_one_from_a_network(rendered: dict[str, Any]) -> None:
    """Every line of the `pg_hba.conf` Postgres reads is for a local socket."""
    (argv,) = [argv for argv in _containers(rendered).values() if _image(argv) == settings.POSTGRES_IMAGE]
    (setting,) = [arg for arg in argv if arg.startswith('hba_file=')]
    rules = _rules(_file(rendered, _host_path(argv, setting.removeprefix('hba_file='))))

    assert rules
    assert {rule[0] for rule in rules} == {'local'}


def test_the_pooler_admits_the_client_roles_into_the_state_by_certificate_alone(rendered: dict[str, Any]) -> None:
    """From the network, the pooler's `hba.conf` admits a client role, into the state's entries, by its certificate.

    The session entry, which `pg_dump` and `pg_restore` use, admits `operator`
    alone; `upkeep`, the role the state table's daily upkeep connects as, is
    admitted into the transaction entry alone.
    """
    (argv,) = [argv for argv in _containers(rendered).values() if _image(argv) == settings.PGBOUNCER_IMAGE]
    config = _file(rendered, _host_path(argv, '/etc/pgbouncer/pgbouncer.ini'))
    (hba,) = [line.split('=', 1)[1].strip() for line in config.splitlines() if line.startswith('auth_hba_file')]
    network = [rule for rule in _rules(_file(rendered, _host_path(argv, hba))) if rule[0] != 'local']

    admitted = {
        settings.DATABASE: {settings.CI_ROLE, settings.OPERATOR_ROLE, settings.UPKEEP_ROLE},
        settings.SESSION_DATABASE: {settings.OPERATOR_ROLE},
    }
    assert {rule[1] for rule in network} == set(admitted)
    for kind, database, users, _address, *method in network:
        assert (kind, method) == ('hostssl', ['cert'])
        assert set(users.split(',')) <= admitted[database]


def test_the_socket_postgres_serves_the_pooler_on_is_the_pooler_groups_and_no_one_elses(
    rendered: dict[str, Any],
) -> None:
    """The directory both containers mount is closed to every user but its owner and the pooler's group."""
    first, *rest = [
        {volume.split(':')[0] for volume in _options(argv, '--volume')} for argv in _containers(rendered).values()
    ]
    (shared,) = first.intersection(*rest)
    (entry,) = [entry for entry in rendered['storage']['directories'] if entry['path'] == shared]

    assert entry['mode'] & 0o007 == 0
    assert (entry['user']['id'], entry['group']['id']) == (settings.POSTGRES_UID, settings.PGBOUNCER_GID)


# --------------------------------------------------------------------------
# The hooks, as functions.
# --------------------------------------------------------------------------


@dataclasses.dataclass
class Tools:
    """`state`'s tools, replaced: what each was asked, and what the backend serves."""

    calls: list[str] = dataclasses.field(default_factory=list[str])
    served: list[str] = dataclasses.field(default_factory=list[str])
    dump_fails: bool = False
    verify_fails: bool = False
    restore_fails: bool = False
    #: A restore that lands and leaves the backend listing no stack.
    restore_lists_nothing: bool = False
    #: Each tool that reached the backend, and the bundle directory its
    #: connection was built from.
    connected: list[tuple[str, Path]] = dataclasses.field(default_factory=list[tuple[str, Path]])
    #: Bundle directories whose connection string names another backend.
    elsewhere: set[Path] = dataclasses.field(default_factory=set[Path])

    def over(self, tool: str) -> list[Path]:
        """The bundle directory each call of `tool` connected with."""
        return [directory for called, directory in self.connected if called == tool]

    def reached(self, target: table.Connection, tool: str) -> None:
        # The connection names its bundle's files, as `state.connection` does.
        self.connected.append((tool, Path(target.env[bundle.CA_ENV]).parent))


@pytest.fixture
def tools(monkeypatch: pytest.MonkeyPatch) -> Tools:
    found = Tools()

    def connection(bundle_dir: Path) -> table.Connection:
        host = 'elsewhere' if bundle_dir in found.elsewhere else 'box'
        return table.Connection(url=f'postgres://operator@{host}:5432/pulumi_state', env=bundle.ssl_env(bundle_dir))

    def pg_dump(target: table.Connection, destination: Path) -> None:
        found.calls.append('pg_dump')
        found.reached(target, 'pg_dump')
        if found.dump_fails:
            raise table.StateError('pg_dump against postgres://box failed: connection refused')
        _ = destination.write_bytes(b'PGDMP the archive')

    def verify_dump(archive: Path) -> list[str]:
        found.calls.append('verify_dump')
        if found.verify_fails:
            raise table.StateError(f'{archive} holds no stack checkpoint')
        return [str(archive)]

    def encrypt(source: Path, destination: Path, recipients: tuple[str, ...]) -> None:
        found.calls.append(f'encrypt to {len(recipients)}')
        _ = destination.write_bytes(b'age-encryption.org/' + source.read_bytes())

    def pg_restore(target: table.Connection, archive: Path) -> None:
        found.calls.append(f'pg_restore {archive.read_bytes().decode()}')
        found.reached(target, 'pg_restore')
        if found.restore_fails:
            raise table.StateError('pg_restore into postgres://box failed: connection reset')
        if not found.restore_lists_nothing:
            found.served.append('organization/kluster-py/physical')

    def stacks(target: table.Connection) -> list[str]:
        found.calls.append('stacks')
        found.reached(target, 'stacks')
        return list(found.served)

    for name, replacement in {
        'connection': connection,
        'pg_dump': pg_dump,
        'verify_dump': verify_dump,
        'encrypt': encrypt,
        'pg_restore': pg_restore,
        'stacks': stacks,
    }.items():
        monkeypatch.setattr(state, name, replacement)
    return found


def _replacement(tmp_path: Path, *, granted: bool) -> hooks.Replacement:
    return hooks.Replacement(
        bundle_dir=tmp_path / 'bundle',
        recipients=(CURRENT, DRILL),
        dump_directory=tmp_path,
        granted=lambda: granted,
    )


@pytest.mark.parametrize('hook', ['permit_now', 'dump_now'])
def test_without_the_permission_the_create_and_delete_hooks_refuse_and_nothing_is_dumped(
    tools: Tools, tmp_path: Path, hook: str
) -> None:
    replacement = _replacement(tmp_path, granted=False)

    with pytest.raises(RuntimeError) as refused:
        _ = getattr(replacement, hook)()

    assert permission.REMEDY in str(refused.value)
    assert tools.calls == []
    assert replacement.archive is None
    assert not list(tmp_path.glob('*.dump.age'))


def test_with_the_permission_the_delete_hook_dumps_and_keeps_the_plaintext(tools: Tools, tmp_path: Path) -> None:
    replacement = _replacement(tmp_path, granted=True)

    dumped = replacement.dump_now()

    assert dumped.parent == tmp_path
    assert dumped.name.endswith('.dump.age')
    assert dumped.read_bytes().startswith(b'age-encryption.org/')
    assert replacement.archive is not None
    assert replacement.archive.read_bytes() == b'PGDMP the archive'
    assert not replacement.archive.is_relative_to(tmp_path)


def test_a_failed_dump_raises_and_keeps_nothing(tools: Tools, tmp_path: Path) -> None:
    tools.dump_fails = True
    replacement = _replacement(tmp_path, granted=True)

    with pytest.raises(table.StateError, match='connection refused'):
        _ = replacement.dump_now()

    assert replacement.archive is None
    assert not list(tmp_path.glob('*.dump.age'))


def test_a_dump_that_does_not_verify_is_neither_encrypted_nor_kept(tools: Tools, tmp_path: Path) -> None:
    tools.verify_fails = True
    replacement = _replacement(tmp_path, granted=True)

    with pytest.raises(table.StateError):
        _ = replacement.dump_now()

    assert not [call for call in tools.calls if call.startswith('encrypt')]
    assert replacement.archive is None
    assert not list(tmp_path.glob('*.dump.age'))


def test_the_restore_hook_restores_from_the_plaintext(tools: Tools, tmp_path: Path) -> None:
    replacement = _replacement(tmp_path, granted=True)
    _ = replacement.dump_now()

    held = replacement.restore_now()

    assert held == ['organization/kluster-py/physical']


def test_without_a_plaintext_over_a_backend_that_holds_no_stack_the_restore_hook_refuses(
    tools: Tools, tmp_path: Path
) -> None:
    replacement = _replacement(tmp_path, granted=True)

    with pytest.raises(RuntimeError):
        _ = replacement.restore_now()

    assert not [call for call in tools.calls if call.startswith('pg_restore')]


def test_a_restore_after_which_the_backend_lists_no_stack_refuses_naming_the_dump(tools: Tools, tmp_path: Path) -> None:
    tools.restore_lists_nothing = True
    replacement = _replacement(tmp_path, granted=True)
    dumped = replacement.dump_now()

    with pytest.raises(RuntimeError) as refused:
        _ = replacement.restore_now()

    assert str(dumped) in str(refused.value)
    assert [call for call in tools.calls if call.startswith('pg_restore')]


def test_a_restore_that_fails_refuses_naming_the_dump(tools: Tools, tmp_path: Path) -> None:
    tools.restore_fails = True
    replacement = _replacement(tmp_path, granted=True)
    dumped = replacement.dump_now()

    with pytest.raises(table.StateError) as refused:
        _ = replacement.restore_now()

    assert str(dumped) in str(refused.value)


def test_without_a_plaintext_over_a_backend_that_holds_stacks_the_restore_hook_passes(
    tools: Tools, tmp_path: Path
) -> None:
    # A readiness resource re-created against a box this run did not replace
    # (the refused replacement, rfc-006 slice 0's X1) finds the state there.
    tools.served.append('organization/kluster-py/dns')
    replacement = _replacement(tmp_path, granted=False)

    assert replacement.restore_now() == ['organization/kluster-py/dns']
    assert not [call for call in tools.calls if call.startswith('pg_restore')]


def test_the_restore_hook_never_restores_over_a_backend_that_serves_a_stack(tools: Tools, tmp_path: Path) -> None:
    # The guard `state-backend restore` runs before the same `pg_restore --clean`.
    replacement = _replacement(tmp_path, granted=True)
    dumped = replacement.dump_now()
    tools.served.append('organization/kluster-py/dns')

    with pytest.raises(RuntimeError) as refused:
        _ = replacement.restore_now()

    assert str(dumped) in str(refused.value)
    assert not [call for call in tools.calls if call.startswith('pg_restore')]


def test_the_permission_is_the_one_value_in_the_one_variable() -> None:
    assert permission.granted({permission.ENV: permission.GRANTED})
    assert not permission.granted({permission.ENV: 'yes'})
    assert not permission.granted({})


def test_a_dump_bundle_for_another_backend_than_the_slots_is_refused_before_anything_is_dumped(
    tools: Tools, tmp_path: Path
) -> None:
    # A bundle for a scratch box carries the scratch box's address, and a dump
    # over it would restore the scratch box's state into the new one.
    scratch = tmp_path / 'scratch'
    tools.elsewhere.add(scratch)
    replacement = dataclasses.replace(_replacement(tmp_path, granted=True), dump_bundle=lambda: scratch)

    with pytest.raises(table.StateError):
        _ = replacement.dump_now()

    assert 'pg_dump' not in tools.calls
    assert replacement.archive is None
    assert not list(tmp_path.glob('*.dump.age'))


# --------------------------------------------------------------------------
# The hooks the engine calls: the ones the program registers.
# --------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class Wired:
    """A run of the whole program, its registered hooks, and where they should reach."""

    run: Appliance
    #: The `operator` client bundle's slot, as the program should name it.
    bundle: Path
    #: The directory the program runs in, where a dump is written.
    work: Path


@pytest_asyncio.fixture
async def wired(tools: Tools, tmp_path: Path, credential_files: Path, monkeypatch: pytest.MonkeyPatch) -> Wired:
    machine = _machine(tmp_path / 'machine')
    work = tmp_path / 'work'
    work.mkdir()
    monkeypatch.chdir(work)
    monkeypatch.delenv(permission.ENV, raising=False)
    monkeypatch.delenv(permission.DUMP_BUNDLE_ENV, raising=False)
    with _files_in(monkeypatch, machine.directory):
        run = await _run(Appliance(), machine)
    assert tools.calls == []
    return Wired(run=run, bundle=credential_files / stack_environment.BUNDLE_SLOT, work=work)


async def _call(wired: Wired, hook: str, typ: str) -> None:
    """Call a registered hook the way the engine does: by its name, with the resource it runs for."""
    args = pulumi.ResourceHookArgs(urn=f'urn:pulumi:{NAME}::kluster::{typ}::x', id='x', name='x', type=typ)
    called = wired.run.hooks[f'{NAME}-{hook}'].callback(args)
    if inspect.isawaitable(called):
        await called


@pytest.mark.asyncio
@pytest.mark.parametrize('hook', ['permit', 'dump'])
async def test_without_the_permission_the_registered_instance_hooks_refuse_and_dump_nothing(
    wired: Wired, tools: Tools, hook: str
) -> None:
    with pytest.raises(RuntimeError):
        await _call(wired, hook, INSTANCE)

    assert tools.calls == []
    assert not list(wired.work.glob('*.dump.age'))


@pytest.mark.asyncio
@pytest.mark.parametrize('named', [False, True], ids=['slot', 'dump-bundle'])
async def test_with_the_permission_the_registered_hooks_dump_over_the_runs_dump_bundle_and_restore_over_the_slot(
    wired: Wired, tools: Tools, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, named: bool
) -> None:
    """The dump connects with the bundle the run names, and with the slot's where it names none; the restore and its reads, with the slot's."""
    outgoing = tmp_path / 'outgoing'
    monkeypatch.setenv(permission.ENV, permission.GRANTED)
    if named:
        monkeypatch.setenv(permission.DUMP_BUNDLE_ENV, str(outgoing))

    await _call(wired, 'permit', INSTANCE)
    assert tools.calls == []

    await _call(wired, 'dump', INSTANCE)
    (dumped,) = wired.work.glob('*.dump.age')
    assert dumped.read_bytes().startswith(b'age-encryption.org/')

    await _call(wired, 'restore', READINESS)
    assert [call for call in tools.calls if call.startswith('pg_restore')]
    assert tools.over('pg_dump') == [(outgoing if named else wired.bundle).resolve()]
    assert {directory for tool, directory in tools.connected if tool != 'pg_dump'} == {wired.bundle.resolve()}


@pytest.mark.asyncio
async def test_the_hook_that_dumps_runs_before_the_instance_goes_and_the_one_that_restores_after_readiness(
    wired: Wired, tools: Tools, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each registered hook is told apart by what calling it does, then found where it is bound (rfc-006 §4.3)."""
    monkeypatch.setenv(permission.ENV, permission.GRANTED)
    did: dict[str, list[str]] = {name: [] for name in wired.run.hooks}
    # Twice over: a restore refuses until a dump has left a plaintext.
    for _ in range(2):
        for name, hook in wired.run.hooks.items():
            before = len(tools.calls)
            args = pulumi.ResourceHookArgs(
                urn=f'urn:pulumi:{NAME}::kluster::{INSTANCE}::x', id='x', name='x', type=INSTANCE
            )
            try:
                called = hook.callback(args)
                if inspect.isawaitable(called):
                    await called
            except RuntimeError:
                # A restore before any dump, or a second dump in the same second.
                pass
            did[name] += tools.calls[before:]
    (dumping,) = [name for name, calls in did.items() if 'pg_dump' in calls]
    (restoring,) = [name for name, calls in did.items() if any(call.startswith('pg_restore') for call in calls)]
    (permitting,) = [name for name, calls in did.items() if not calls]
    bound = {request.type: _bound(request) for request in wired.run.requested if _bound(request)}

    assert bound == {
        INSTANCE: {'before_create': [permitting], 'before_delete': [dumping]},
        READINESS: {'after_create': [restoring]},
    }


# --------------------------------------------------------------------------
# The dump hook under the engine: what a failed dump leaves of the old box.
# --------------------------------------------------------------------------

#: How long the engine case may take: its project's set-up and the commands it
#: runs. On four cores it took 5 s with four times as many busy processes as
#: cores. Twice `COMMAND_TIMEOUT`, so a stalled command fails naming itself
#: before this fires; a stop-loss, which nothing asserts on.
CASE_TIMEOUT = 240

#: How long one `pulumi` command may take before the case fails naming it: a
#: stop-loss, below the case bound.
COMMAND_TIMEOUT = 120

#: A stand-in for the box, declared as the instance is where the dump hook is
#: concerned: replaced by a change of `metadata`, the old one deleted first,
#: with the real hook before the delete. Each create and delete is a line in
#: the log.
REPLACED_BOX = """\
import os
import pathlib
import uuid

import pulumi
from pulumi.dynamic import CreateResult, DiffResult, Resource, ResourceProvider

from kluster.components.state_backend.hooks import Replacement

LOG = pathlib.Path(os.environ['PROBE_LOG'])


def log(line):
    with LOG.open('a') as handle:
        handle.write(line + '\\n')


class Box(ResourceProvider):
    def create(self, props):
        log('create')
        return CreateResult(id_=uuid.uuid4().hex, outs=dict(props))

    def diff(self, _id, olds, news):
        replaces = ['metadata'] if olds['metadata'] != news['metadata'] else []
        return DiffResult(changes=bool(replaces), replaces=replaces)

    def delete(self, _id, _props):
        log('delete')


class Stand(Resource):
    def __init__(self, name, props, opts):
        super().__init__(Box(), name, props, opts)


replacement = Replacement(
    bundle_dir=pathlib.Path(os.environ['PROBE_BUNDLE']), recipients=(), dump_directory=pathlib.Path.cwd()
)
Stand(
    'box',
    {'metadata': os.environ['PROBE_METADATA']},
    pulumi.ResourceOptions(
        delete_before_replace=True,
        hooks=pulumi.ResourceHookBinding(before_delete=[pulumi.ResourceHook('dump', replacement.dump)]),
    ),
)
"""


@pytest.mark.skipif(
    shutil.which('pulumi') is None or shutil.which('uv') is None,
    reason='the pinned pulumi CLI or uv is not on PATH',
)
@pytest.mark.timeout(CASE_TIMEOUT)
def test_a_replacement_whose_dump_fails_keeps_the_old_box_and_says_why(tmp_path: Path) -> None:
    """The dump cannot connect, there being no bundle, and the engine deletes nothing."""
    scratch = scratch_project(tmp_path, REPLACED_BOX)
    # An editable install's `.pth` is not read through a path, so the test
    # run's site directories are made ones of the program's environment.
    (site_packages,) = (tmp_path / 'venv').glob('lib/python*/site-packages')
    _ = (site_packages / 'kluster.pth').write_text(
        ''.join(f'import site; site.addsitedir({directory!r})\n' for directory in site.getsitepackages())
    )
    log = tmp_path / 'engine.log'
    absent = tmp_path / 'no-bundle'

    def pulumi_run(*args: str, metadata: str = 'old') -> sp.CompletedProcess[str]:
        return process_sessions.run(
            ['pulumi', '--non-interactive', *args],
            cwd=scratch.directory,
            env=scratch.env
            | {
                'PROBE_LOG': str(log),
                'PROBE_BUNDLE': str(absent),
                'PROBE_METADATA': metadata,
                permission.ENV: permission.GRANTED,
            },
            text=True,
            timeout=COMMAND_TIMEOUT,
        )

    for prepared in (pulumi_run('stack', 'init', 'probe'), pulumi_run('up', '--yes', '--skip-preview')):
        assert prepared.returncode == 0, prepared.stdout + prepared.stderr

    replaced = pulumi_run('up', '--yes', '--skip-preview', metadata='new')

    assert replaced.returncode != 0
    assert str(absent) in replaced.stdout + replaced.stderr
    assert log.read_text().splitlines() == ['create']


# --------------------------------------------------------------------------
# The image upload.
# --------------------------------------------------------------------------

ARTIFACT = lzma.compress(b'a disk image ' * 4096)


class _Stream:
    def __init__(self, body: bytes) -> None:
        self.body = body

    def __enter__(self) -> _Stream:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def iter_content(self, size: int) -> Iterator[bytes]:
        for start in range(0, len(self.body), size):
            yield self.body[start : start + size]


@pytest.fixture
def uploaded(monkeypatch: pytest.MonkeyPatch) -> Callable[[bytes], list[bytes]]:
    """Serve `body` as the artifact, and answer what reached the bucket."""
    sent: list[bytes] = []

    def serve(body: bytes) -> list[bytes]:
        def fetch(_url: str) -> _Stream:
            return _Stream(body)

        def upload(_config: object, _props: object, path: Path) -> str:
            sent.append(path.read_bytes())
            return f'an-etag-{len(sent)}'

        monkeypatch.setattr(oci_objects, 'fetch', fetch)
        monkeypatch.setattr(oci_objects, 'upload', upload)
        return sent

    return serve


def _artifact_provider() -> oci_objects.ArtifactObjectProvider:
    provider = oci_objects.ArtifactObjectProvider()
    provider.user, provider.fingerprint, provider.private_key = OCI_USER, OCI_FINGERPRINT, OCI_KEY
    return provider


def _props(sha256: str) -> dict[str, Any]:
    return {
        'url': 'https://example.invalid/artifact.qcow2.xz',
        'sha256': sha256,
        'region': 'us-phoenix-1',
        'tenancy': 'ocid1.tenancy.oc1..test',
        'namespace': 'a-namespace',
        'bucket': settings.IMAGE_BUCKET,
        'object_name': 'artifact.qcow2',
    }


def test_the_upload_says_each_long_step_before_it_starts(monkeypatch: pytest.MonkeyPatch) -> None:
    # Through the engine's diagnostics, the channel `pulumi` draws while the
    # run goes: the standard `logging` module's `info` is dropped in the
    # process a dynamic provider runs in.
    events: list[tuple[str, str]] = []

    def said(message: str, *_args: object, **_kwargs: object) -> None:
        events.append(('said', message))

    def fetch(url: str) -> _Stream:
        events.append(('fetched', url))
        return _Stream(ARTIFACT)

    def upload(_config: object, props: dict[str, Any], _path: Path) -> str:
        events.append(('uploaded', str(props['object_name'])))
        return 'an-etag'

    monkeypatch.setattr(oci_objects.pulumi.log, 'info', said)
    monkeypatch.setattr(oci_objects, 'fetch', fetch)
    monkeypatch.setattr(oci_objects, 'upload', upload)
    props = _props(hashlib.sha256(ARTIFACT).hexdigest())

    _ = _artifact_provider().create(props)

    assert [kind for kind, _ in events] == ['said', 'fetched', 'said', 'said', 'uploaded']
    fetching, decompressing, uploading = (text for kind, text in events if kind == 'said')
    assert props['url'] in fetching, fetching
    assert props['url'] in decompressing, decompressing
    assert 'decompress' in decompressing, decompressing
    assert f'{props["object_name"]} to {props["namespace"]}/{props["bucket"]}' in uploading, uploading


def test_the_upload_sends_the_decompressed_artifact(uploaded: Callable[[bytes], list[bytes]]) -> None:
    sent = uploaded(ARTIFACT)

    created = _artifact_provider().create(_props(hashlib.sha256(ARTIFACT).hexdigest()))

    assert sent == [lzma.decompress(ARTIFACT)]
    assert created.id == f'a-namespace/{settings.IMAGE_BUCKET}/artifact.qcow2'


def test_the_upload_refuses_an_artifact_with_the_wrong_digest(uploaded: Callable[[bytes], list[bytes]]) -> None:
    sent = uploaded(ARTIFACT)

    with pytest.raises(RuntimeError, match=hashlib.sha256(ARTIFACT).hexdigest()):
        _ = _artifact_provider().create(_props(hashlib.sha256(b'another artifact').hexdigest()))

    assert sent == []


def test_the_upload_refuses_a_truncated_artifact(uploaded: Callable[[bytes], list[bytes]]) -> None:
    # The digest is the truncated bytes' own, so only the end of the stream
    # can tell.
    truncated = ARTIFACT[: len(ARTIFACT) // 2]
    sent = uploaded(truncated)

    props = _props(hashlib.sha256(truncated).hexdigest())

    with pytest.raises(RuntimeError, match=re.escape(props['url'])):
        _ = _artifact_provider().create(props)

    assert sent == []


def test_a_wrong_digest_is_refused_before_a_byte_is_decompressed(
    uploaded: Callable[[bytes], list[bytes]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A stream of zeros compresses some thousands to one: decompressed before
    # its digest was compared, a small download would fill the disk.
    bomb = lzma.compress(bytes(64 << 20), preset=9)
    _ = uploaded(bomb)
    opened: list[int] = []
    monkeypatch.setattr(oci_objects.lzma, 'LZMADecompressor', lambda: opened.append(1))
    path = tmp_path / 'artifact'

    with pytest.raises(RuntimeError, match=hashlib.sha256(bomb).hexdigest()):
        oci_objects.materialize('https://example.invalid/bomb.xz', hashlib.sha256(b'other').hexdigest(), path)

    assert opened == []
    assert list(tmp_path.iterdir()) == []


def test_a_matching_artifact_is_decompressed_a_bounded_amount_at_a_time(
    uploaded: Callable[[bytes], list[bytes]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    whole = bytes(16 << 20)
    compressed = lzma.compress(whole, preset=9)
    _ = uploaded(compressed)
    largest: list[int] = []
    real = lzma.LZMADecompressor

    class Measured:
        def __init__(self) -> None:
            self.inner = real()

        @property
        def eof(self) -> bool:
            return self.inner.eof

        @property
        def needs_input(self) -> bool:
            return self.inner.needs_input

        def decompress(self, data: bytes, max_length: int = -1) -> bytes:
            out = self.inner.decompress(data, max_length)
            largest.append(len(out))
            return out

    monkeypatch.setattr(oci_objects.lzma, 'LZMADecompressor', Measured)
    path = tmp_path / 'artifact'

    oci_objects.materialize('https://example.invalid/zeros.xz', hashlib.sha256(compressed).hexdigest(), path)

    assert path.read_bytes() == whole
    assert max(largest) <= oci_objects.CHUNK_BYTES
    assert [entry.name for entry in tmp_path.iterdir()] == ['artifact']


def test_a_replacement_that_keeps_the_objects_name_deletes_the_old_one_first() -> None:
    # The two being one object, the old one's delete makes room before the
    # create, so the replacement does not rest on the ETag that delete is
    # conditioned on.
    provider = _artifact_provider()
    olds = provider.check({}, _props('a' * 64)).inputs
    corrected = provider.check({}, _props('b' * 64)).inputs
    renamed = provider.check({}, {**_props('b' * 64), 'object_name': 'next.qcow2'}).inputs

    assert provider.diff('id', olds, corrected).delete_before_replace is True
    assert provider.diff('id', olds, renamed).delete_before_replace is False


def test_the_appliances_object_is_named_for_its_digest(run: Appliance) -> None:
    (artifact,) = run.of_type('pulumi-python:dynamic/oci_objects:ArtifactObject')

    assert settings.FCOS_ARTIFACT_SHA256[:12] in artifact.inputs['object_name']


def test_a_rotation_alone_re_stamps_and_a_release_bump_replaces(uploaded: Callable[[bytes], list[bytes]]) -> None:
    provider = _artifact_provider()
    olds = provider.check({}, _props('a' * 64)).inputs
    provider.private_key = 'a-rotated-key'
    rotated = provider.check({}, _props('a' * 64)).inputs
    bumped = provider.check({}, {**_props('b' * 64), 'object_name': 'next.qcow2'}).inputs

    assert provider.diff('id', olds, rotated).replaces == []
    assert provider.diff('id', olds, rotated).changes is True
    assert set(provider.diff('id', olds, bumped).replaces or ()) == {'sha256', 'object_name'}
    assert uploaded(ARTIFACT) == []


@dataclasses.dataclass
class _Stored:
    body: bytes
    etag: str


_NO_HEADERS: dict[str, str] = {}


@dataclasses.dataclass
class _Answer:
    headers: dict[str, str]


class _Bucket:
    """One OCI bucket with versioning disabled, as the provider's upload, `head_object` and `delete_object` meet it.

    It also serves `ARTIFACT` as the fetch, and keeps the warnings the
    provider says.

    Every upload mints an ETag of its own, whatever its bytes: OCI's ETag
    names the write. In the CLI reference's examples, which upload one file
    under one name again and again
    (https://docs.oracle.com/en-us/iaas/tools/oci-cli/latest/oci_cli_docs/cmdref/os/object/put.html),
    the plain put, `--force` and `--verify-checksum` store the same
    zero-byte body (`1B2M2Y8AsgTpgAmY7PhCfg==` is the MD5 of nothing) with
    nothing else changed, and answer three different ETags; and every ETag
    shown is a version-4, random, UUID, which no digest of the body yields.
    A delete whose `if_match` is not the object's ETag is refused with
    `412 NoEtagMatch`
    (https://docs.oracle.com/en-us/iaas/Content/API/References/apierrors.htm).
    A name that holds nothing answers `404` before any `if_match` is
    compared: a server ignores the preconditions of a request that would
    not succeed without them (RFC 9110 §13.2.1).
    The bucket stands in for the client whatever account it is opened with.
    """

    def __init__(self) -> None:
        self.objects: dict[str, _Stored] = {}
        self.warnings: list[str] = []

    def upload(self, _config: object, props: dict[str, Any], path: Path) -> str:
        etag = str(uuid.uuid4())
        self.objects[str(props['object_name'])] = _Stored(path.read_bytes(), etag)
        return etag

    def _stored(self, name: str) -> _Stored:
        if (stored := self.objects.get(name)) is None:
            raise ServiceError(404, 'ObjectNotFound', _NO_HEADERS, f'{name} not found')
        return stored

    def head_object(self, _namespace: str, _bucket: str, name: str) -> _Answer:
        return _Answer(headers={'etag': self._stored(name).etag})

    def delete_object(self, _namespace: str, _bucket: str, name: str, *, if_match: str | None = None) -> _Answer:
        stored = self._stored(name)
        if if_match is not None and if_match != stored.etag:
            raise ServiceError(412, 'NoEtagMatch', _NO_HEADERS, f'{if_match} is not the ETag of {name}')
        del self.objects[name]
        return _Answer(headers=_NO_HEADERS)

    def client(self, _config: object) -> _Bucket:
        return self

    def fetch(self, _url: str) -> _Stream:
        return _Stream(ARTIFACT)

    def warn(self, message: str, *_args: object, **_kwargs: object) -> None:
        self.warnings.append(message)


@pytest.fixture
def bucket(monkeypatch: pytest.MonkeyPatch) -> _Bucket:
    """A bucket the provider uploads `ARTIFACT` into and deletes from, and the warnings it says."""
    found = _Bucket()
    monkeypatch.setattr(oci_objects, 'fetch', found.fetch)
    monkeypatch.setattr(oci_objects, 'upload', found.upload)
    monkeypatch.setattr('oci.object_storage.ObjectStorageClient', found.client)
    monkeypatch.setattr(oci_objects.pulumi.log, 'warn', found.warn)
    return found


def _artifact_props() -> dict[str, Any]:
    return _artifact_provider().check({}, _props(hashlib.sha256(ARTIFACT).hexdigest())).inputs


def _refreshed(provider: oci_objects.ArtifactObjectProvider, created: dynamic.CreateResult) -> dict[str, Any]:
    return provider.read(created.id, dict(created.outs or {})).outs or {}


@pytest.mark.parametrize('handed', [False, True], ids=['as-created', 'as-refreshed'])
def test_a_replacement_created_first_with_the_same_bytes_survives_the_originals_delete(
    bucket: _Bucket, *, handed: bool
) -> None:
    # A `--replace` asks no diff: the replacement uploads the same artifact
    # under the same name, and the original is deleted after it with the
    # original's outputs -- or with what a refresh made of them, which reads
    # the original too.
    provider = _artifact_provider()
    original = provider.create(_artifact_props())
    replacement = provider.create(_artifact_props())
    outs = _refreshed(provider, original) if handed else dict(original.outs or {})

    provider.delete(original.id, outs)

    name = _artifact_props()['object_name']
    assert bucket.objects[name].body == lzma.decompress(ARTIFACT)
    assert bucket.objects[name].etag == (replacement.outs or {})[oci_objects.ETAG]
    (warning,) = bucket.warnings
    assert original.id in warning, warning


def test_a_re_stamp_keeps_the_etag_its_create_recorded_whatever_wrote_the_name_since(bucket: _Bucket) -> None:
    # A re-stamp writes nothing, so the write its delete is conditioned on
    # stays the create's own, and not whatever the object holds by then.
    provider = _artifact_provider()
    original = provider.create(_artifact_props())
    replacement = provider.create(_artifact_props())
    provider.private_key = 'a-rotated-key'
    stamped = provider.update(original.id, dict(original.outs or {}), _artifact_props()).outs or {}

    provider.delete(original.id, stamped)
    assert _artifact_props()['object_name'] in bucket.objects

    provider.delete(replacement.id, dict(replacement.outs or {}))
    assert bucket.objects == {}


def test_a_resource_that_recorded_no_etag_deletes_the_object_unconditionally(bucket: _Bucket) -> None:
    provider = _artifact_provider()
    created = provider.create(_artifact_props())
    _ = provider.create(_artifact_props())

    provider.delete(created.id, {k: v for k, v in (created.outs or {}).items() if k != oci_objects.ETAG})

    assert bucket.objects == {}
    assert bucket.warnings == []


def test_a_delete_of_an_object_already_gone_is_done(bucket: _Bucket) -> None:
    provider = _artifact_provider()
    created = provider.create(_artifact_props())
    bucket.objects.clear()

    provider.delete(created.id, dict(created.outs or {}))

    assert bucket.warnings == []


def test_a_re_stamp_of_a_resource_that_recorded_no_etag_records_the_objects_current_one(bucket: _Bucket) -> None:
    # What every resource holds after an upload made before the ETag was
    # recorded: the re-stamp takes the object's, and a replacement created
    # first after that survives the delete.
    provider = _artifact_provider()
    created = provider.create(_artifact_props())
    unrecorded = {k: v for k, v in (created.outs or {}).items() if k != oci_objects.ETAG}

    stamped = provider.update(created.id, unrecorded, _artifact_props()).outs or {}
    _ = provider.create(_artifact_props())
    provider.delete(created.id, stamped)

    assert stamped[oci_objects.ETAG] == (created.outs or {})[oci_objects.ETAG]
    assert _artifact_props()['object_name'] in bucket.objects


def test_a_re_stamp_that_finds_no_object_leaves_a_later_replacement_to_survive_the_delete(bucket: _Bucket) -> None:
    # The object deleted behind the state, the re-stamp finds none, and the
    # recovery is a `--replace` of the artifact: a create-first replacement,
    # which the original's delete must not remove.
    provider = _artifact_provider()
    created = provider.create(_artifact_props())
    bucket.objects.clear()
    unrecorded = {k: v for k, v in (created.outs or {}).items() if k != oci_objects.ETAG}

    stamped = provider.update(created.id, unrecorded, _artifact_props()).outs or {}
    replacement = provider.create(_artifact_props())
    provider.delete(created.id, stamped)

    assert bucket.objects[_artifact_props()['object_name']].etag == (replacement.outs or {})[oci_objects.ETAG]
    (warning,) = bucket.warnings
    assert created.id in warning, warning


# --------------------------------------------------------------------------
# The readiness wait.
# --------------------------------------------------------------------------

LOOPBACK = '127.0.0.1'


@contextmanager
def _postgres_tls(credential: pki.Credential, directory: Path) -> Generator[int]:
    """A server on the loopback that answers one `SSLRequest` and then a TLS handshake with `credential`."""
    cert, key = directory / 'server.crt', directory / 'server.key'
    _ = cert.write_bytes(credential.cert_pem)
    _ = key.write_bytes(credential.key_pem)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    listener = socket.create_server((LOOPBACK, 0))

    def serve() -> None:
        connection, _ = listener.accept()
        with connection:
            _ = connection.recv(len(postgres_tls.SSL_REQUEST))
            connection.sendall(b'S')
            try:
                with context.wrap_socket(connection, server_side=True):
                    pass
            except (ssl.SSLError, OSError):
                pass

    server = threading.Thread(target=serve, daemon=True)
    server.start()
    try:
        yield listener.getsockname()[1]
    finally:
        listener.close()
        server.join(timeout=10)


def test_the_wait_takes_a_certificate_that_chains_to_the_ca_and_names_the_address(tmp_path: Path) -> None:
    authority = pki.Authority.from_pem(pki.generate_ca_key())

    with _postgres_tls(authority.issue_server(LOOPBACK), tmp_path) as port:
        postgres_tls.wait(LOOPBACK, port, authority.certificate().cert_pem.decode(), timeout=30)


def _without_authority_key_identifier(authority: pki.Authority, address: str) -> pki.Credential:
    """A server certificate the CA signed, for `address`, as `pki` issued them before it named the CA's key."""
    key = ec.generate_private_key(pki.CURVE)
    now = dt.datetime.now(dt.UTC)  # noqa: TID251 -- the date: the TLS handshake holds the certificate to the real one
    cert = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, address)]))
        .issuer_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, pki.CA_COMMON_NAME)]))
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now)
        .not_valid_after(now + pki.LEAF_VALIDITY)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(address))]), critical=False)
        .sign(authority.key, hashes.SHA256())
    )
    return pki.Credential(
        key_pem=key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        ),
        cert_pem=cert.public_bytes(serialization.Encoding.PEM),
    )


def test_the_wait_holds_the_chain_to_strict_checks_on_every_interpreter(tmp_path: Path, clock: _Clock) -> None:
    # Python's default context is strict from 3.13 only; the wait sets it
    # itself, so a chain one interpreter refuses is refused on all of them.
    # The certificate is otherwise sound -- signed by the CA, for the address
    # -- so what refuses it is the strict check alone.
    authority = pki.Authority.from_pem(pki.generate_ca_key())
    credential = _without_authority_key_identifier(authority, LOOPBACK)
    x509.load_pem_x509_certificate(credential.cert_pem).verify_directly_issued_by(
        x509.load_pem_x509_certificate(authority.certificate().cert_pem)
    )

    with (
        _postgres_tls(credential, tmp_path) as port,
        pytest.raises(RuntimeError, match='Authority Key Identifier'),
    ):
        postgres_tls.wait(LOOPBACK, port, authority.certificate().cert_pem.decode(), timeout=30)

    assert clock.now == 0, 'a wrong certificate is refused at once'


def test_the_wait_refuses_a_certificate_naming_another_address(tmp_path: Path, clock: _Clock) -> None:
    authority = pki.Authority.from_pem(pki.generate_ca_key())

    with (
        _postgres_tls(authority.issue_server('192.0.2.10'), tmp_path) as port,
        pytest.raises(RuntimeError, match='IP address mismatch'),
    ):
        postgres_tls.wait(LOOPBACK, port, authority.certificate().cert_pem.decode(), timeout=30)

    assert clock.now == 0, 'a wrong certificate is refused at once'


def test_the_wait_refuses_a_certificate_from_another_authority(tmp_path: Path, clock: _Clock) -> None:
    authority = pki.Authority.from_pem(pki.generate_ca_key())
    other = pki.Authority.from_pem(pki.generate_ca_key())

    with (
        _postgres_tls(other.issue_server(LOOPBACK), tmp_path) as port,
        pytest.raises(RuntimeError, match='unable to get local issuer certificate'),
    ):
        postgres_tls.wait(LOOPBACK, port, authority.certificate().cert_pem.decode(), timeout=30)

    assert clock.now == 0, 'a wrong certificate is refused at once'


@dataclasses.dataclass
class _Clock:
    """`postgres_tls`'s clock in the wait's cases: only the wait's own sleeps move it, and each read is counted.

    It replaces `postgres_tls`'s own name `time` rather than anything in the
    `time` module, so the wait is the one thing that reads it and everything
    else the case runs keeps the real clock.
    """

    now: float = 0.0
    reads: int = 0

    def monotonic(self) -> float:
        self.reads += 1
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def read(self) -> float:
        """The time an attempt is made at, refused if the wait took its deadline from another clock.

        The wait reads its clock for the deadline before its first attempt, so
        an attempt that finds this clock unread is one about to be waited out
        in real seconds, and the case stops there instead of paying them.
        """
        assert self.reads, '`postgres_tls.wait` read another clock for its deadline'
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    found = _Clock()
    monkeypatch.setattr(postgres_tls, 'time', found)
    return found


def test_the_wait_waits_out_a_box_that_does_not_answer_yet(clock: _Clock) -> None:
    attempts: list[float] = []

    def attempt(_address: str, _port: int, _ca: str) -> None:
        attempts.append(clock.read())
        if len(attempts) < 3:
            raise postgres_tls.NotAnswering('connection refused')

    postgres_tls.wait(LOOPBACK, 5432, 'unused', timeout=postgres_tls.TIMEOUT, attempt=attempt)

    assert attempts == [0, postgres_tls.INTERVAL, 2 * postgres_tls.INTERVAL]


def test_the_wait_waits_out_a_connection_refused(clock: _Clock) -> None:
    # The real attempt, at an address where nothing listens, as on a box that
    # is still booting. The port stays bound, so that nothing else takes it.
    ca = pki.Authority.from_pem(pki.generate_ca_key()).certificate().cert_pem.decode()
    with socket.socket() as unheard:
        unheard.bind((LOOPBACK, 0))
        port = unheard.getsockname()[1]
        with pytest.raises(RuntimeError, match=f'{LOOPBACK}:{port}'):
            postgres_tls.wait(LOOPBACK, port, ca, timeout=postgres_tls.INTERVAL)

    assert clock.now == postgres_tls.INTERVAL, 'a refused connection is tried again until the deadline'


def test_the_wait_says_what_it_waits_on_before_it_starts_and_after_each_attempt_that_finds_no_answer(
    clock: _Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Through the engine's diagnostics, the channel `pulumi` draws while the
    # run goes: the standard `logging` module's `info` is dropped in the
    # process a dynamic provider runs in.
    events: list[tuple[str, str]] = []

    def said(message: str, *_args: object, **_kwargs: object) -> None:
        events.append(('said', message))

    def attempt(_address: str, _port: int, _ca: str) -> None:
        events.append(('attempt', str(clock.read())))
        if sum(1 for kind, _ in events if kind == 'attempt') < 3:
            raise postgres_tls.NotAnswering('connection refused')

    monkeypatch.setattr(postgres_tls.pulumi.log, 'info', said)

    postgres_tls.wait(LOOPBACK, 5432, 'unused', timeout=postgres_tls.TIMEOUT, attempt=attempt)

    assert [kind for kind, _ in events] == ['said', 'attempt', 'said', 'attempt', 'said', 'attempt', 'said']
    said_lines = [text for kind, text in events if kind == 'said']
    before, *between, answered = said_lines
    for text in (before, *between, answered):
        assert f'{LOOPBACK}:5432' in text, text
    assert f'{postgres_tls.INTERVAL}s' in before, before
    assert f'{postgres_tls.TIMEOUT}s' in before, before
    for text in between:
        assert 'connection refused' in text, text
    assert 'answered' in answered, answered


def test_the_wait_gives_up_on_a_box_that_never_answers(clock: _Clock) -> None:
    attempts: list[float] = []

    def attempt(_address: str, _port: int, _ca: str) -> None:
        attempts.append(clock.read())
        raise postgres_tls.NotAnswering('connection refused')

    # What ends the wait names what it waited on and for how long, which the
    # last attempt's own refusal does not.
    with pytest.raises(RuntimeError, match=rf'{LOOPBACK}:5432.*{postgres_tls.TIMEOUT}s.*connection refused'):
        postgres_tls.wait(LOOPBACK, 5432, 'unused', timeout=postgres_tls.TIMEOUT, attempt=attempt)

    assert attempts[-1] <= postgres_tls.TIMEOUT < attempts[-1] + postgres_tls.INTERVAL
