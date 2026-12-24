"""The appliance's machine as values, rendered into Ignition, and digested.

The Butane template in `machine/` is the box; this module supplies the values
it is rendered with and hands the result to `butane` for validation and
conversion. The keys and recipients -- the certificates the escrowed CA
signs, the box's SSH identity, the age recipients, the write-only B2
key -- are arguments: the `state-backend` stack reads them from its
configuration, its state and the files committed beside the template, and
`state-backend render` mints and recovers them for a scratch box
(`kluster.scripts.state_backend`), so nothing here opens the escrow.

The files in `machine/` are read through `kluster.lib.templates`, relative to
this package, so a render needs the package and nothing around it.
"""

from __future__ import annotations

import hashlib
import json
import logging
import subprocess as sp
from dataclasses import dataclass, field, fields
from importlib import resources
from typing import Annotated

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from kluster import conventions
from kluster.lib import Refused, bucket, templates
from kluster.lib import config as lib_config
from kluster.lib.secret import Secret, marked

from . import settings, state

log = logging.getLogger(__name__)

#: The package the machine's files are found relative to, and the directory
#: inside it that holds them.
PACKAGE = 'kluster.lib.state_backend'
MACHINE = 'machine'

TEMPLATE = 'butane.yaml.j2'
DUMP_SCRIPT = 'state-dump.sh'
OPERATOR_KEYS = 'operator-keys.txt'


def machine_file(name: str) -> str:
    """One file of the machine, exactly as it is committed."""
    return templates.load(PACKAGE, f'{MACHINE}/{name}')


def operator_keys() -> tuple[str, ...]:
    """The public keys that may log in to the appliance.

    Refused by name when the file is missing or holds nothing: an empty list
    renders a Butane document that `butane --strict` accepts and that boots an
    appliance nobody can reach, which is a failure discovered an hour later
    after an image import and a launch.
    """
    with resources.as_file(resources.files(PACKAGE).joinpath(MACHINE, OPERATOR_KEYS)) as path:
        try:
            return lib_config.lines(path, 'the appliance operator keys')
        except (FileNotFoundError, ValueError) as exc:
            raise Refused(str(exc)) from None


@dataclass(frozen=True)
class Machine:
    """Everything the Butane template needs: the machine, as values.

    A record rather than a mapping because two things read it — the renderer,
    and the bill of materials a planned replacement names what moved by
    (`bill_of_materials`). A field the template uses but this does not carry
    would be a change no plan names, and the type checker is what holds the
    two lists together.
    """

    operator_keys: tuple[str, ...]
    postgres_uid: int
    postgres_image: str
    shared_buffers_mib: int
    pgbouncer_image: str
    pgbouncer_uid: int
    pgbouncer_gid: int
    #: The pooler's cap on the statements Postgres runs at once, the clients
    #: it holds, and how long a client waits for a statement beyond the cap
    #: before it is refused, in seconds.
    pool_cap: int
    max_clients: int
    pool_wait_seconds: int
    port: int
    database: str
    session_database: str
    ci_role: str
    operator_role: str
    upkeep_role: str
    #: The CA's certificate; its private half stays in the escrow.
    ca_cert: str
    #: The server's certificate, for the reserved address. Rotating it, and the
    #: key below with it, is a reissue into the stack's configuration and then
    #: the replacement `--force` asks for.
    server_cert: str
    server_key: Annotated[str, Secret] = field(repr=False, compare=False)
    #: The box's SSH identity, in OpenSSH's own private-key format. Its public
    #: half is what `state-backend ssh` pins the connection against, committed
    #: beside the template.
    ssh_host_key: Annotated[str, Secret] = field(repr=False, compare=False)
    age_recipients: tuple[str, ...]
    age_url: str
    age_sha256: str
    b2_dump_key_id: str
    #: A credential. Its identity is `b2_dump_key_id`, which moves with it;
    #: hashing the secret into cloud metadata buys nothing.
    b2_dump_key: Annotated[str, Secret] = field(repr=False, compare=False)
    #: The bucket the dumps go to, by its name, which is how S3 addresses it.
    b2_bucket: str
    b2_prefix: str
    #: The environment that configures rclone's remote on the bucket's
    #: account for an upload, every variable but the key's two halves
    #: (`kluster.lib.bucket.uploader`).
    b2_remote: tuple[tuple[str, str], ...]
    #: The image the dump is uploaded from, which the box pulls at boot.
    rclone_image: str
    dump_script: str
    dump_schedule: str
    reboot_day: str
    reboot_time: str
    reboot_window_minutes: int


def machine(
    *,
    ca_cert: str,
    server_cert: str,
    server_key: str,
    ssh_host_key: str,
    age_recipients: tuple[str, ...],
    dump_key_id: str,
    dump_key: str,
) -> Machine:
    """The machine this commit describes, around the keys and recipients given.

    The certificates are PEM, the host key is OpenSSH's own private-key
    format, and the recipients are age's public halves. Every other value is
    this commit's: the pins, the pool cap and the dump bucket in `settings`,
    the client tools' transfer bound in `state`, the bucket's account in
    `conventions`, the operator keys and the dump script in `machine/`.
    """
    return Machine(
        operator_keys=operator_keys(),
        postgres_uid=settings.POSTGRES_UID,
        postgres_image=settings.POSTGRES_IMAGE,
        shared_buffers_mib=settings.SHARED_BUFFERS_MIB,
        pgbouncer_image=settings.PGBOUNCER_IMAGE,
        pgbouncer_uid=settings.PGBOUNCER_UID,
        pgbouncer_gid=settings.PGBOUNCER_GID,
        pool_cap=settings.POOL_CAP,
        max_clients=settings.MAX_CLIENTS,
        # A client waits behind the longest session a healthy client holds,
        # which is a dump or a restore, bounded by the client's own deadline.
        pool_wait_seconds=state.TRANSFER_TIMEOUT,
        port=settings.PORT,
        session_database=settings.SESSION_DATABASE,
        database=settings.DATABASE,
        ci_role=settings.CI_ROLE,
        operator_role=settings.OPERATOR_ROLE,
        upkeep_role=settings.UPKEEP_ROLE,
        ca_cert=ca_cert,
        server_cert=server_cert,
        server_key=server_key,
        ssh_host_key=ssh_host_key,
        age_recipients=age_recipients,
        age_url=settings.AGE_URL,
        age_sha256=settings.AGE_SHA256,
        b2_dump_key_id=dump_key_id,
        b2_dump_key=dump_key,
        b2_bucket=settings.B2_BUCKET,
        b2_prefix=settings.B2_PREFIX,
        b2_remote=tuple(bucket.uploader(conventions.B2_ACCOUNT).items()),
        rclone_image=settings.RCLONE_IMAGE,
        dump_script=machine_file(DUMP_SCRIPT).strip(),
        dump_schedule=settings.DUMP_SCHEDULE,
        reboot_day=settings.REBOOT_DAY,
        reboot_time=settings.REBOOT_TIME,
        reboot_window_minutes=settings.REBOOT_WINDOW_MINUTES,
    )


def butane(values: Machine) -> str:
    """The Butane document for this machine: the template in `machine/`, rendered.

    Through `kluster.lib.templates`, whose settings make a forgotten parameter
    an error at render time rather than an empty line in the machine. The
    template reads the machine's fields and one name derived from a field
    rather than stored beside it: the host key's public half, which the box
    carries as `ssh_host_key_pub` so that its fingerprint reaches the console
    banner. Derived rather than carried by `Machine`, because a second field
    could hold the public half of a different key than the private one beside
    it. It also reads the two variables rclone's remote takes the dump key's
    halves under, `access_key_id` and `secret_access_key`, which are the
    client's names (`kluster.lib.bucket`) rather than the machine's.
    """
    carried = {spec.name: getattr(values, spec.name) for spec in fields(values)}
    return templates.render(
        PACKAGE,
        f'{MACHINE}/{TEMPLATE}',
        **carried,
        ssh_host_key_pub=host_public_key(values),
        access_key_id=bucket.ACCESS_KEY_ID,
        secret_access_key=bucket.SECRET_ACCESS_KEY,
    )


def _to_ignition(document: str) -> str:
    """One Butane document, validated and converted by the pinned `butane`, or refused in `butane`'s words."""
    proc = sp.run(
        ['butane', '--strict'],
        input=document,
        capture_output=True,
        text=True,
        timeout=120,
    )
    if proc.returncode != 0:
        raise Refused(f'butane rejected the config:\n{proc.stderr}')
    return proc.stdout


def render_ignition(values: Machine) -> str:
    """The machine as Ignition: Butane in, validated Ignition out.

    Takes the machine rather than building one, so the Ignition and the bill
    of materials beside it (`bill_of_materials`) describe the one machine.
    """
    document = butane(values)
    log.info('handing %s to butane for validation and conversion to Ignition', TEMPLATE)
    return _to_ignition(document)


def user_data(values: Machine) -> str:
    """The document a box boots from: the machine's Ignition, compressed.

    An Ignition document whose only content is `ignition.config.replace`,
    which holds the machine (`render_ignition`) as gzip in a `data:` URL that
    Butane writes. Ignition decompresses it and runs it in the document's
    place. The cloud bounds an instance's metadata, and the machine is most
    of it.
    """
    machine = render_ignition(values)
    # JSON is YAML, so the machine goes in as one quoted string.
    outer = {'variant': 'fcos', 'version': '1.5.0', 'ignition': {'config': {'replace': {'inline': machine}}}}
    return _to_ignition(json.dumps(outer))


def host_public_key(values: Machine) -> str:
    """The `ssh-ed25519 AAAA...` line for the host key this machine carries.

    What the box's console banner shows and what the bill of materials reads
    the host key by, derived from the private half rather than stored beside
    it: there is one value, so neither can name a key the box was never given.

    The type is checked rather than assumed: `load_ssh_private_key` answers
    for every algorithm OpenSSH has, and only this one is what `state-backend
    ssh` tells the client to accept.
    """
    key = serialization.load_ssh_private_key(values.ssh_host_key.encode(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise TypeError(f'the machine carries a {type(key).__name__} host key, and ed25519 is what is pinned')
    return (
        key.public_key()
        .public_bytes(
            encoding=serialization.Encoding.OpenSSH,
            format=serialization.PublicFormat.OpenSSH,
        )
        .decode()
    )


def _server_public_key(values: Machine) -> str:
    """The server key's public half, as DER SubjectPublicKeyInfo in hex: what the certificate beside it must carry."""
    key = serialization.load_pem_private_key(values.server_key.encode(), password=None)
    return (
        key.public_key()
        .public_bytes(encoding=serialization.Encoding.DER, format=serialization.PublicFormat.SubjectPublicKeyInfo)
        .hex()
    )


#: The fields of `Machine` that carry credential material: those its
#: declaration marks (`kluster.lib.secret`). The bill of materials travels in
#: cloud metadata in the clear, so none of these is digested as its value.
_SECRETS = marked(Machine)

#: How the stack's bill of materials reads each secret field: by its public
#: half, which names the key without being it. The dump key's secret has none,
#: and is read through its id (`b2_dump_key_id`), which moves with it.
_PUBLIC_HALVES = {
    'server_key': _server_public_key,
    'ssh_host_key': host_public_key,
}


def bill_of_materials(values: Machine) -> dict[str, str]:
    """A digest per component of the machine, for a box whose keys are stable (rfc-006 §4.4).

    The map the `state-backend` stack carries in the instance's
    `extendedMetadata`, in the clear: a planned replacement names there what
    moved, beside a `metadata` the diff can show only as secret. Every
    component is read as it is, the certificates whole, because the stack
    renders from keys that outlive every render; and each secret by its public
    half, so that rotating a key moves its own entry. The template itself is a
    component, comments included: it is the machine's definition, and a change
    to it is named without every value it interpolates changing. Nothing
    compares the map but the engine.
    """
    parts = {'butane': machine_file(TEMPLATE)}
    for spec in fields(values):
        if spec.name not in _SECRETS:
            parts[spec.name] = json.dumps(getattr(values, spec.name), sort_keys=True, default=str)
        elif (public := _PUBLIC_HALVES.get(spec.name)) is not None:
            parts[spec.name] = public(values)
    return {key: hashlib.sha256(value.encode()).hexdigest()[:16] for key, value in sorted(parts.items())}
