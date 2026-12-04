# The OCI SDK ships no type information (no py.typed, no stubs), so every
# value that crosses its boundary is Unknown to a strict checker. Suppressing
# that here, in a module that is glue over the SDK, keeps the rest of the
# component under the full standard.
# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false
# pyright: reportUnknownArgumentType=false, reportMissingTypeStubs=false
"""One run of the state backend's checkpoint reading from the cluster: the box its address serves, against `main`'s checkpoint.

**A program of its own.** The monitoring component renders this file into a
ConfigMap beside the run's settings (`components.monitoring.state_backend`),
and the `oci-sdk` image runs it with the interpreter and the `oci` SDK it
carries (framework/ci.md §4). So it imports nothing of `kluster` and nothing
beside the standard library and `oci`: the image holds nothing else, and a
test holds the imports to that. Every name and number the reading compares
against is a field of the settings, rendered from `conventions` and
`kluster.lib.state_backend.settings`, so the program carries none of its own.

**One reading a run**, `<settings> <credentials>` its arguments, the command
of its own CronJob, a row of the scheduled-job family. The row names
physical/state-backend.md §6, which routes the finding to its playbook, and
the run's log is where the finding is read: the verdict is printed as a line
of its own, `checkpoint: FAILED — <what was read>; playbook: <document>
§<section>`, or `checkpoint: ok — <what was read>` for a pass. A run exits 0
when the verdict passed and 1 otherwise. Before each read a run says what it
is about to read.

**Recorded** is what the checkpoint on the forge's `main` holds, fetched at
run time from the URL the settings name: the reserved public IP carrying the
address, its OCID and the private IP it records the address assigned to
(`privateIpId`), and the instance. **Live** is OCI's answer under the address
reader's key: `GetPublicIpByIpAddress` gives the address's OCID and the
private IP it is assigned to (`assignedEntityId`), and where that is another
private IP than the recorded one, `GetPrivateIp` gives its VNIC (`vnicId`)
and its creation (`timeCreated`), which is the box's launch, and
`ListVnicAttachments` on the VNIC the instance (`instanceId`).

**The verdict** is one equality, the live assignment against the recorded
one, with the grace measured from the launch for a box `main` does not record
yet (physical/state-backend.md §6 holds the table): equal passes; another box
launched within the grace passes, naming when its landing is due; one
launched longer ago fails into §7.7, as does an address `main` records under
another OCID or not at all; an address assigned to nothing fails into §7.3. A
forge or an OCI that does not answer fails pointing back to §6, since nothing
is known that run; an OCI that refuses the key, 401 or 403, and a key the SDK
cannot load fail into the mint, named by the key's Secret and never by its user
or fingerprint.
"""

from __future__ import annotations

import argparse
import datetime as dt
import http.client
import json
import logging
import sys
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import oci

__all__ = (
    'CHECKPOINT',
    'CHECKPOINT_PLAYBOOK',
    'CREDENTIAL_KEYS',
    'INSTANCE',
    'KEY_PLAYBOOK',
    'MONITORING_PLAYBOOK',
    'PUBLIC_IP',
    'REBUILD_PLAYBOOK',
    'REFUSED_KEY',
    'USER_AGENT',
    'Clients',
    'Fetch',
    'Recorded',
    'Settings',
    'SettingsRefused',
    'Verdict',
    'clients_for',
    'fetch',
    'main',
    'reading',
    'recorded',
)

log = logging.getLogger('state-backend-checkpoint')

#: The reading, as its verdict names it.
CHECKPOINT = 'checkpoint'

#: The playbooks a finding sends the reader to, in the form an alert's
#: `playbook` field takes (`conventions.alert.Playbook`): a box `main` does not
#: record is §7.7, an address assigned to nothing starts from the rebuild path,
#: a forge or an OCI that did not answer points back to the check's own
#: section, and a refused key is the mint's.
CHECKPOINT_PLAYBOOK = 'docs/physical/state-backend.md §7.7'
REBUILD_PLAYBOOK = 'docs/physical/state-backend.md §7.3'
MONITORING_PLAYBOOK = 'docs/physical/state-backend.md §6'
KEY_PLAYBOOK = 'docs/credentials.md §4'

#: The checkpoint's types of the two resources read off it.
PUBLIC_IP = 'oci:Core/publicIp:PublicIp'
INSTANCE = 'oci:Core/instance:Instance'

#: The files the credential directory holds, one per key of the sealed value,
#: named as the SDK's configuration names them.
CREDENTIAL_KEYS = ('fingerprint', 'key_content', 'user')

#: The statuses OCI answers a key it does not accept with: one it cannot
#: authenticate, and one whose user is not let do the operation.
REFUSED_KEY = frozenset({401, 403})

#: The User-Agent the fetch of the checkpoint sends: the program's name, and
#: nothing that identifies a person.
USER_AGENT = 'kluster-state-backend-checkpoint'

#: How long the fetch of the checkpoint and each OCI request may take, in
#: seconds. Wall-clock: a forge or an OCI past it is one that did not answer.
_TIMEOUT = 60


class SettingsRefused(ValueError):
    """The run's settings are not what a run reads; the message names the field and what is wrong with it."""


@dataclass(frozen=True, kw_only=True)
class Settings:
    """What a run reads and compares against."""

    address: str
    """The reserved public IPv4 the box serves at."""
    checkpoint_url: str
    """Where the forge serves the checkpoint on `main`, fetched each run."""
    compartment: str
    """The state backend's compartment, which `ListVnicAttachments` is asked in."""
    tenancy: str
    region: str
    grace: dt.timedelta
    """How long after its launch a box may serve the address with `main` recording another."""
    key_secret: str
    """The Secret the key opens into, `<namespace>/<name>`, which a refusal names in place of the key."""
    mint: str
    """The command that mints the key again."""

    @staticmethod
    def read(path: Path) -> Settings:
        """The settings in `path`, refused by name unless each field is what a run reads."""
        try:
            raw: object = json.loads(path.read_text())
        except json.JSONDecodeError as exc:
            raise SettingsRefused(f'{path} is not JSON: {exc}') from exc
        if not isinstance(raw, dict):
            raise SettingsRefused('the settings must be a JSON object')
        fields = cast('dict[str, object]', raw)

        def text(name: str) -> str:
            value = fields.get(name)
            if not isinstance(value, str) or not value:
                raise SettingsRefused(f'the settings field {name!r} must be a non-empty string')
            return value

        grace = fields.get('grace_seconds')
        if isinstance(grace, bool) or not isinstance(grace, int) or grace <= 0:
            raise SettingsRefused("the settings field 'grace_seconds' must be a positive whole number")
        return Settings(
            address=text('address'),
            checkpoint_url=text('checkpoint_url'),
            compartment=text('compartment'),
            tenancy=text('tenancy'),
            region=text('region'),
            grace=dt.timedelta(seconds=grace),
            key_secret=text('key_secret'),
            mint=text('mint'),
        )


@dataclass(frozen=True)
class Verdict:
    """What the reading found, and where a failure sends the reader: a pass names no playbook.

    Both carry what was read, because a pass whose log says nothing about what
    it read cannot be told from one that read nothing.
    """

    check: str
    observed: str
    playbook: str | None = None

    @property
    def passed(self) -> bool:
        return self.playbook is None

    def __str__(self) -> str:
        if self.playbook is None:
            return f'{self.check}: ok — {self.observed}'
        return f'{self.check}: FAILED — {self.observed}; playbook: {self.playbook}'


# -- What `main` records ----------------------------------------------------------


class _Unreadable(ValueError):
    """The document the forge served is not a checkpoint of the shape this program reads."""


@dataclass(frozen=True)
class Recorded:
    """What the checkpoint records of the box: the address's OCID, the private IP it is assigned to, and the instances."""

    address_id: str
    private_ip_id: str
    instances: tuple[str, ...]


def _mapping(value: object, what: str) -> Mapping[str, object]:
    if not isinstance(value, dict):
        raise _Unreadable(f'{what} is not a JSON object')
    return cast('Mapping[str, object]', value)


def recorded(document: object, address: str) -> Recorded | None:
    """What `document`, a checkpoint as the forge serves it, records of the box at `address`; None where it holds no such address.

    The reserved public IP is the one whose `ipAddress` output is `address`.
    A document whose shape is not a checkpoint's is refused (`_Unreadable`).
    """
    checkpoint = _mapping(_mapping(document, 'the document').get('checkpoint'), 'its checkpoint')
    resources = _mapping(checkpoint.get('latest'), 'its latest deployment').get('resources')
    if not isinstance(resources, list):
        raise _Unreadable('its latest deployment holds no list of resources')
    addresses: list[Recorded] = []
    instances: list[str] = []
    for item in cast('list[object]', resources):
        resource = _mapping(item, 'a resource')
        kind, ocid = resource.get('type'), resource.get('id')
        if not isinstance(ocid, str):
            continue
        if kind == INSTANCE:
            instances.append(ocid)
        elif kind == PUBLIC_IP:
            outputs = _mapping(resource.get('outputs', {}), f'the outputs of {ocid}')
            private_ip = outputs.get('privateIpId')
            if outputs.get('ipAddress') == address:
                addresses.append(Recorded(ocid, private_ip if isinstance(private_ip, str) else '', ()))
    if not addresses:
        return None
    if len(addresses) > 1:
        raise _Unreadable(f'it records {address} on {len(addresses)} public IPs')
    (held,) = addresses
    return Recorded(held.address_id, held.private_ip_id, tuple(instances))


# -- The forge ----------------------------------------------------------------------

#: The seam the run fetches the checkpoint through: the URL, and the bytes it serves.
Fetch = Callable[[str], bytes]


def fetch(url: str) -> bytes:
    """The bytes the forge serves at `url`, bounded; an error status raises, as `urllib` raises it."""
    request = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
    with urllib.request.urlopen(request, timeout=_TIMEOUT) as response:
        return cast('bytes', response.read())


# -- OCI ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Clients:
    """OCI's two clients a run reads through: the network's, for the addresses, and compute's, for the attachments."""

    network: Any
    compute: Any


def clients_for(settings: Settings, credentials: Path) -> Clients:
    """OCI's clients, signing with the key in `credentials` and nothing read from a file of the SDK's.

    The key is handed to the SDK in memory, as `key_content`, and reaches no
    argument of any process. The SDK does not retry: the Job runs the pod
    again, inside the row's deadline.
    """
    # An empty file, which a Secret's empty value mounts as, is left out like
    # a missing one, so the SDK's own validation names it.
    config: dict[str, str] = {key: text for key in CREDENTIAL_KEYS if (text := (credentials / key).read_text().strip())}
    config |= {'tenancy': settings.tenancy, 'region': settings.region}
    oci.config.validate_config(config)
    options: dict[str, Any] = {'retry_strategy': oci.retry.NoneRetryStrategy(), 'timeout': _TIMEOUT}
    return Clients(
        network=oci.core.VirtualNetworkClient(config, **options),
        compute=oci.core.ComputeClient(config, **options),
    )


class _Failed(Exception):
    """A read that ended the run's reading: the verdict it ends on."""

    def __init__(self, verdict: Verdict) -> None:
        super().__init__(str(verdict))
        self.verdict: Verdict = verdict


def _asked[T](settings: Settings, operation: str, call: Callable[[], T]) -> T:
    """`call`, OCI's answer to `operation`; a refusal of the key or no answer ends the reading."""
    log.info('asking OCI: %s', operation)
    try:
        return call()
    except oci.exceptions.ServiceError as exc:
        status, code = cast('int', exc.status), cast('str', exc.code)
        if status in REFUSED_KEY:
            raise _Failed(
                Verdict(
                    CHECKPOINT,
                    f"OCI refused the address reader's key, the Secret {settings.key_secret}, with {status} {code} "
                    f'on {operation}: `{settings.mint}` mints it again',
                    KEY_PLAYBOOK,
                )
            ) from exc
        raise _Failed(
            Verdict(
                CHECKPOINT,
                f'OCI answered {operation} with {status} {code}: nothing is known of the box this run',
                MONITORING_PLAYBOOK,
            )
        ) from exc
    # The SDK's transport errors derive from the vendored `requests`'s, which
    # are `OSError`s, as `urllib`'s are.
    except OSError as exc:
        raise _Failed(
            Verdict(
                CHECKPOINT,
                f'OCI did not answer {operation}: {exc!r}; nothing is known of the box this run',
                MONITORING_PLAYBOOK,
            )
        ) from exc


def _stamp(at: dt.datetime) -> str:
    return at.astimezone(dt.UTC).isoformat(timespec='seconds')


# -- The reading ----------------------------------------------------------------------


def reading(settings: Settings, *, clients: Clients, now: dt.datetime, get: Fetch = fetch) -> Verdict:
    """The verdict of one reading: the address's live assignment against what `main`'s checkpoint records."""
    try:
        return _reading(settings, clients=clients, now=now, get=get)
    except _Failed as failed:
        return failed.verdict


def _reading(settings: Settings, *, clients: Clients, now: dt.datetime, get: Fetch) -> Verdict:
    address, url = settings.address, settings.checkpoint_url
    log.info("reading main's checkpoint at %s", url)
    try:
        document: object = json.loads(get(url))
        held = recorded(document, address)
    # A response cut short raises `http.client`'s own error, which is no
    # `OSError`.
    except (OSError, http.client.HTTPException) as exc:
        return Verdict(CHECKPOINT, f"the forge did not serve main's checkpoint at {url}: {exc!r}", MONITORING_PLAYBOOK)
    except ValueError as exc:
        return Verdict(
            CHECKPOINT, f'what the forge served at {url} is no checkpoint this reads: {exc}', MONITORING_PLAYBOOK
        )
    if held is None:
        return Verdict(
            CHECKPOINT, f"main's checkpoint at {url} records no reserved public IP {address}", CHECKPOINT_PLAYBOOK
        )
    on_record = f'instance {", ".join(held.instances) or "none"} on the private IP {held.private_ip_id or "none"}'

    details = oci.core.models.GetPublicIpByIpAddressDetails(ip_address=address)
    public_ip = _asked(
        settings,
        f'GetPublicIpByIpAddress {address}',
        lambda: clients.network.get_public_ip_by_ip_address(details).data,
    )
    if public_ip.id != held.address_id:
        return Verdict(
            CHECKPOINT,
            f"{address} is the public IP {public_ip.id}, and main's checkpoint records it as {held.address_id}",
            CHECKPOINT_PLAYBOOK,
        )
    assigned = cast('str | None', public_ip.assigned_entity_id)
    if not assigned:
        return Verdict(
            CHECKPOINT,
            f"{address} ({public_ip.id}) is assigned to nothing: the box is lost or being replaced, and main's "
            f'checkpoint records {on_record}',
            REBUILD_PLAYBOOK,
        )
    if assigned == held.private_ip_id:
        return Verdict(CHECKPOINT, f"{address} is assigned to the private IP main's checkpoint records, {on_record}")

    private_ip = _asked(settings, f'GetPrivateIp {assigned}', lambda: clients.network.get_private_ip(assigned).data)
    vnic, launched = cast('str', private_ip.vnic_id), cast('dt.datetime', private_ip.time_created)
    attachments = _asked(
        settings,
        f'ListVnicAttachments for the VNIC {vnic}',
        lambda: clients.compute.list_vnic_attachments(settings.compartment, vnic_id=vnic).data,
    )
    # A VNIC has one attachment, whose instance is the box in every state of
    # the attachment's, a box being terminated among them.
    live = sorted({cast('str', it.instance_id) for it in attachments})
    serving = f'instance {", ".join(live) or "none"} on the private IP {assigned}, launched {_stamp(launched)}'
    due = launched + settings.grace
    if now <= due:
        return Verdict(
            CHECKPOINT,
            f"{address} serves {serving}, which main's checkpoint does not record yet (it records {on_record}); "
            f'its landing has until {_stamp(due)}',
        )
    return Verdict(
        CHECKPOINT,
        f"{address} serves {serving}, and main's checkpoint records {on_record}: the landing that records the box "
        f'was due by {_stamp(due)}',
        CHECKPOINT_PLAYBOOK,
    )


# -- The run --------------------------------------------------------------------------


def main(
    argv: Sequence[str] | None = None,
    *,
    now: dt.datetime | None = None,
    clients: Callable[[Settings, Path], Clients] = clients_for,
    get: Fetch = fetch,
) -> int:
    """The reading, its verdict printed: 0 when it passed, 1 otherwise.

    A key the SDK cannot load, a file of it missing or malformed, is a verdict
    into the mint like a key OCI refuses, so that every run that starts ends
    on a verdict line.
    """
    parser = argparse.ArgumentParser(description="Read the state backend's address against main's checkpoint, once.")
    parser.add_argument('settings', type=Path, help='the run settings, a JSON file')
    parser.add_argument('credentials', type=Path, help='the directory the sealed key opens into')
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s', stream=sys.stderr)

    settings = Settings.read(cast('Path', args.settings))
    try:
        built = clients(settings, cast('Path', args.credentials))
    except (oci.exceptions.ClientError, OSError) as exc:
        verdict = Verdict(
            CHECKPOINT,
            f"the address reader's key, the Secret {settings.key_secret}, does not load: {type(exc).__name__}: "
            f'{exc}; `{settings.mint}` mints it again',
            KEY_PLAYBOOK,
        )
    else:
        verdict = reading(settings, clients=built, now=now or dt.datetime.now(dt.UTC), get=get)
    if verdict.passed:
        log.info('%s', verdict)
        return 0
    log.error('%s', verdict)
    return 1


if __name__ == '__main__':
    sys.exit(main())
