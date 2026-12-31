"""`drill rebuild`: operations.md §3.5's steps as the script runs them, against stand-ins for every tool.

Every command a step starts goes to `Estate`, which answers as the estate
would -- `pulumi`, `kubectl`, `kubeseal`, `talosctl`, `doggo`, `gh`,
`credentials` -- and records what was started, in which mode and under which
environment. The operator is `Operator`, answering each question by what it
asks. What is under test is the script's own: which commands run in which
order, what is refused before anything runs, what a reading is judged, and
what reaches the run's directory.

The seam between §3.5 and the script is held here too: the runbook's step
headings and `steps.STEPS` are one list, each heading naming its own
`drill rebuild <n>`. And the scope's patterns are held to the URNs the
`physical` program registers, the side of that seam the drill does not write.
"""

from __future__ import annotations

import base64
import contextlib
import dataclasses
import datetime as dt
import functools
import itertools
import json
import logging
import os
import re
import shutil
import signal
import socket
import sys
import tomllib
from collections.abc import Callable, Generator, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast, override

import image_busybox
import process_sessions
import pytest
import pytest_asyncio
import waiting
from committed_stack_files import StackFiles
from engine_urns import engine_urns
from mock_monitor import declaring
from physical_installation import install
from pulumi.runtime import rpc

import kluster.conventions.schedule as schedule
from kluster import conventions
from kluster.components import certificates
from kluster.components.monitoring import stores as monitoring_stores
from kluster.lib import Refused, workstation
from kluster.lib.monitoring.vmsingle import STACK_CHART, STACK_RELEASE
from kluster.scripts import manual_run
from kluster.scripts.backup_bucket import hide
from kluster.scripts.backup_bucket.repository import Snapshot
from kluster.scripts.credentials import age, escrow, kdbx, oci_recovery, sealing
from kluster.scripts.drill import (
    budget,
    capacity,
    chain,
    cli,
    holder,
    jobs,
    kept,
    readings,
    record,
    scope,
    steps,
    stores,
    tools,
)
from kluster.scripts.drill.readings import NoReading, NotTaken
from kluster.scripts.drill.record import RunMode, Verdict
from kluster.scripts.drill.tools import Completed, Mode
from kluster.scripts.make_again import cli as make_again
from kluster.scripts.make_again import live
from kluster.scripts.make_again import run as make_again_run
from kluster.scripts.make_again.declared import Claim, Database, Declared, Resource
from kluster.scripts.make_again.objects import (
    BACKUP,
    CLAIM,
    DATABASE,
    DEPLOYMENT,
    DESTINATION,
    JOB,
    KINDS,
    POD,
    SOURCE,
    Ref,
)
from kluster.scripts.perf import cluster
from kluster.stacks import physical

pytestmark = pytest.mark.images(image_busybox.pinned('metrics-restore'))

ROOT = Path(__file__).parent.parent
RUNBOOK = ROOT / 'docs' / 'operations.md'

#: A fixed moment every case's clock reads.
NOW = dt.datetime(2026, 11, 21, 8, 0, tzinfo=dt.UTC)

#: The time of the history store's earliest sample, as a query answers it: days
#: before `NOW`, well inside what the store keeps.
EARLIEST = f'{(NOW - dt.timedelta(days=4)).timestamp():.0f}'

#: The environment `mise x` starts the drill with: the stack passphrase and
#: the estate's backend, both from the checkout's slots.
BASE = {
    'PATH': os.environ.get('PATH', ''),
    'PULUMI_CONFIG_PASSPHRASE': 'the-stack-passphrase',
    'PULUMI_BACKEND_URL': 'postgres://operator@192.0.2.10:5432/pulumi_state',
}

#: The commit of the forge's `main`, and the one it moves to.
MAIN, MOVED = 'a' * 40, 'b' * 40

#: What the stand-in prints under `--show-secrets` and nowhere else.
SECRET = 'a-value-only-show-secrets-prints'

COMMITTED_CERTIFICATE = conventions.SEALING_CERTIFICATE.read_text()

NODES = {'cp1': '10.20.0.11', 'cp2': '10.20.0.12', 'cp3': '10.20.0.13'}
VOLUME = next(iter(conventions.NODE_VOLUMES))


# --------------------------------------------------------------------------
# The stand-ins.
# --------------------------------------------------------------------------

type Reply = Completed | Callable[[tuple[str, ...]], Completed]


@dataclass(frozen=True)
class Call:
    argv: tuple[str, ...]
    mode: Mode
    env: dict[str, str]
    stdin: str | None = None


def _holds(argv: Sequence[str], needle: Sequence[str]) -> bool:
    """Whether every word of `needle` is in `argv`, in order."""
    words = iter(argv)
    return all(any(word == wanted for word in words) for wanted in needle)


def done(out: str = '', *, exit: int = 0, err: str = '') -> Completed:  # noqa: A002 -- named as `Completed` names it
    return Completed((), exit, out, err)


def _would_ask(argv: Sequence[str]) -> bool:
    """Whether a `pulumi` started so confirms at its own prompt, which refuses where no terminal is attached."""
    writes = argv[0] == 'pulumi' and {'up', 'destroy', 'refresh', 'unprotect'} & set(argv[1:3])
    return bool(writes) and not {'--yes', '--preview-only'} & set(argv)


@dataclass
class Estate:
    """Every tool a step starts, answering by the words of its command line; the last rule given wins."""

    rules: list[tuple[tuple[str, ...], Reply]] = field(default_factory=list[tuple[tuple[str, ...], Reply]])
    calls: list[Call] = field(default_factory=list[Call])

    def answer(self, *needle: str, reply: Reply) -> None:
        self.rules.insert(0, (needle, reply))

    def __call__(
        self, argv: Sequence[str], *, env: dict[str, str] | Any, cwd: Path, mode: Mode, stdin: str | None = None
    ) -> Completed:
        del cwd
        self.calls.append(Call(tuple(argv), mode, dict(env), stdin))
        if _would_ask(argv) and mode is not Mode.ATTACHED:
            return Completed(tuple(argv), 255, '', 'error: --yes must be passed in to proceed in non-interactive mode')
        for needle, reply in self.rules:
            if _holds(argv, needle):
                got = reply(tuple(argv)) if callable(reply) else reply
                return Completed(tuple(argv), got.exit, got.out, got.err)
        return Completed(tuple(argv), 127, '', f'no stand-in answers {" ".join(argv)}')

    def ran(self, *needle: str) -> list[Call]:
        return [call for call in self.calls if _holds(call.argv, needle)]


@dataclass
class Operator:
    """The person at the terminal: each question answered by the first key it contains, in turn."""

    answers: dict[str, list[str]] = field(default_factory=dict[str, list[str]])
    asked: list[str] = field(default_factory=list[str])

    def __call__(self, question: str) -> str | None:
        self.asked.append(question)
        for key, queue in self.answers.items():
            if key in question:
                return queue.pop(0) if queue else None
        return None


def _resource(urn: str, *, protect: bool = False, secret: str = 'ciphertext') -> dict[str, Any]:
    return {'urn': urn, 'type': urn.split('::')[2].rsplit('$', 1)[-1], 'protect': protect, 'outputs': {'value': secret}}


#: `physical`'s state as the stand-in exports it: the node volume, outside
#: the scope and protected; the three instances, each in an availability
#: domain of its own; and the dedicated VIP's reserved address.
PROTECTED_URN = 'urn:pulumi:physical::kluster::oci:Core/volume:Volume::kluster-hath-cache'
IN_SCOPE_URN = f'urn:pulumi:physical::kluster::{scope.CLOUD_NODES}$oci:Core/instance:Instance::kluster-cp1'
INSTANCES = [f'kluster-{node}' for node in conventions.CLOUD_NODES]
DOMAINS = [f'ZRbp:PHX-AD-{index}' for index in range(1, len(INSTANCES) + 1)]
VIP_OCID = 'ocid1.publicip.vip1'
#: The worker's image and both its disks.
IMAGE_URN = f'urn:pulumi:physical::kluster::pulumi-python:dynamic:{scope.FACTORY_IMAGE}::{scope.WORKER_IMAGE}'
SYSTEM_DISK_URN, POOL_DISK_URN = (
    f'urn:pulumi:physical::kluster::{scope.HOMELAB_HOST}$libvirt:index/volume:Volume::{name}'
    for name in (scope.WORKER_DISK, scope.WORKER_POOL_DISK)
)
#: The worker's domain by the UUID the state records, and by one that a definition made apart from it has.
DOMAIN_UUID, ANOTHER_UUID = '0f0b6c1e-7a52-4c39-9d0e-3b7f1d5a2c64', 'c2a1f7d8-94be-4f07-8a36-61e0d9b4f513'
DOMAIN_URN = f'urn:pulumi:physical::kluster::{scope.HOMELAB_HOST}$libvirt:index/domain:Domain::{scope.WORKER_DOMAIN}'
#: How a state holds a secret value, and an export without `--show-secrets` prints it.
CIPHERTEXT = 'v1:ciphertext'
VOLUME_OCID = 'ocid1.volume.hath-cache'
#: Each instance's boot volume, by the instance's name.
BOOT_VOLUMES = {name: f'ocid1.bootvolume.{name}' for name in INSTANCES}
DYNAMIC_PROVIDER_URN = f'urn:pulumi:physical::kluster{readings.DYNAMIC_PROVIDER_SUFFIX}'


def _resources(*, private_ip_id: str = '') -> list[dict[str, Any]]:
    """What `physical`'s program declares, as its state holds it: every value a ciphertext, the reserved address on `private_ip_id`."""
    volume = _resource(PROTECTED_URN, protect=True, secret=CIPHERTEXT)
    volume |= {'id': VOLUME_OCID, 'outputs': {'displayName': f'kluster-{VOLUME}', 'value': CIPHERTEXT}}
    instances = [
        {
            'urn': f'urn:pulumi:physical::kluster::{scope.CLOUD_NODES}$oci:Core/instance:Instance::{name}',
            'type': steps.INSTANCE,
            'id': f'ocid1.instance.{name}',
            'outputs': {
                'displayName': name,
                'availabilityDomain': domain,
                'bootVolumeId': BOOT_VOLUMES[name],
                'value': CIPHERTEXT,
            },
        }
        for name, domain in zip(INSTANCES, DOMAINS, strict=True)
    ]
    vip = {
        'urn': f'urn:pulumi:physical::kluster::{scope.CLOUD_NODES}$oci:Core/publicIp:PublicIp::{steps.VIP}',
        'type': steps.PUBLIC_IP,
        'id': VIP_OCID,
        'outputs': {'displayName': steps.VIP, 'privateIpId': private_ip_id},
    }
    day1 = [
        _resource(f'urn:pulumi:physical::kluster::{scope.TALOS_DAY1}$talos:x:Y::n{index}', secret=CIPHERTEXT)
        for index in range(scope.DAY1.count)
    ]
    disks = [
        _resource(urn, protect=True) | {'created': '2026-09-01T08:00:00.123456789Z'}
        for urn in (SYSTEM_DISK_URN, POOL_DISK_URN)
    ]
    image = _resource(IMAGE_URN) | {'created': '2026-09-01T08:00:00.123456789Z'}
    network = _resource('urn:pulumi:physical::kluster::oci:Core/vcn:Vcn::kluster', secret=CIPHERTEXT) | {
        'modified': '2026-09-01T08:00:00.123456789Z',
        'dependencies': [IMAGE_URN, DYNAMIC_PROVIDER_URN],
    }
    provider = _resource(DYNAMIC_PROVIDER_URN, secret=CIPHERTEXT)
    return [volume, *instances, vip, *day1, image, *disks, network, provider]


def _exported(
    resources: list[dict[str, Any]], argv: tuple[str, ...], *, metadata: Mapping[str, object] | None = None
) -> Completed:
    printed = json.dumps({'deployment': {'resources': resources, 'metadata': metadata or {}}})
    return done(printed.replace(CIPHERTEXT, SECRET) if '--show-secrets' in argv else printed)


@dataclass
class State:
    """`physical`'s state: each command changes it as `pulumi` would, and a preview is clean while it holds what the program declares."""

    checkout: Path
    resources: list[dict[str, Any]] = field(default_factory=_resources)
    #: The deployment's `metadata`, where `pulumi` from 3.280.0 on notes the last edit by hand.
    metadata: dict[str, object] = field(default_factory=dict[str, object])

    def install(self, stand: Estate) -> None:
        stand.answer('pulumi', 'preview', '--stack', steps.PHYSICAL, reply=self._preview)
        stand.answer('pulumi', 'stack', '--show-urns', reply=self._listed)
        stand.answer('pulumi', 'stack', 'export', reply=self.exported)
        stand.answer('pulumi', 'stack', 'import', reply=self._imported)
        stand.answer('pulumi', 'state', 'delete', reply=self.deleted)
        stand.answer('pulumi', 'state', 'unprotect', reply=self.unprotected)
        stand.answer('pulumi', 'preview', '--json', '--stack', steps.PHYSICAL, reply=self._planned)
        stand.answer('pulumi', 'up', '--diff', '--stack', steps.PHYSICAL, reply=self.upped)

    def exported(self, argv: tuple[str, ...]) -> Completed:
        return _exported(self.resources, argv, metadata=self.metadata)

    def _edited(self, command: str, argv: tuple[str, ...]) -> None:
        flags = sorted(word for word in argv if word.startswith('--'))
        self.metadata = {'manual_edit': {'command': f'pulumi {command}', 'flags': flags}}

    def _refused(self, argv: tuple[str, ...]) -> Completed | None:
        """The engine's refusal where `argv` replaces a resource the state protects."""
        protected = [each['urn'] for each in self.resources if each.get('protect')]
        refused = [urn for urn in protected if f'--replace={urn}' in argv]
        return done(exit=1, err=f'unable to replace {refused}: marked for protection') if refused else None

    def _planned(self, argv: tuple[str, ...]) -> Completed:
        replaced = [word.removeprefix('--replace=') for word in argv if word.startswith('--replace=')]
        return self._refused(argv) or done(json.dumps({'steps': [{'op': 'replace', 'urn': urn} for urn in replaced]}))

    def upped(self, argv: tuple[str, ...]) -> Completed:
        """Each replacement made, and the disks protected again as the program declares them."""
        if (refused := self._refused(argv)) is not None:
            return refused
        self.remake(*(word.removeprefix('--replace=') for word in argv if word.startswith('--replace=')))
        self.metadata = {}
        return done()

    def remake(self, *urns: str) -> None:
        """Each of `urns` made anew after the loss; the image's original waits for its delete, as one created first does."""
        made = (NOW + dt.timedelta(minutes=5)).isoformat()
        self.resources = [
            it
            for each in self.resources
            for it in (
                [each | {'created': made, 'protect': each['urn'] != IMAGE_URN}]
                + ([each | {'delete': True}] if each['urn'] == IMAGE_URN else [])
                if each['urn'] in urns and not each.get('delete')
                else [each]
            )
        ]

    def _preview(self, argv: tuple[str, ...]) -> Completed:
        del argv
        return done() if self.resources == _resources() else done(exit=1, err='changes are planned')

    def _listed(self, argv: tuple[str, ...]) -> Completed:
        del argv
        return done('\n'.join(f'    URN: {each["urn"]}' for each in self.resources))

    def _imported(self, argv: tuple[str, ...]) -> Completed:
        kept = json.loads((self.checkout / argv[argv.index('--file') + 1]).read_text())
        self.resources = kept['deployment']['resources']
        self._edited('stack import', argv)
        return done('Import complete.')

    def deleted(self, argv: tuple[str, ...]) -> Completed:
        """Each URN of `argv` out of state in one edit, as `test_day1_state_delete_engine.py` reads the CLI make it."""
        targets = {word for word in argv if word.startswith('urn:')}
        if absent := targets - {each['urn'] for each in self.resources}:
            return done(exit=255, err=f'error: No such resource {absent} exists in the current state')
        self.resources = [each for each in self.resources if each['urn'] not in targets]
        # The name the CLI notes; `delete` is its alias.
        self._edited('state remove', argv)
        return done(f'{len(targets)} resources deleted')

    def unprotected(self, argv: tuple[str, ...]) -> Completed:
        # The CLI writes a protection that is off by leaving it out.
        self.resources = [
            {key: value for key, value in each.items() if key != 'protect'} if each['urn'] in argv else each
            for each in self.resources
        ]
        self._edited('state unprotect', argv)
        return done()


@dataclass
class Cloud:
    """What OCI says of each instance, and of the reserved address and the volume once the instances are gone."""

    states: dict[str, str] = field(default_factory=lambda: {f'ocid1.instance.{name}': 'RUNNING' for name in INSTANCES})

    #: ... and of the node volume, and of each boot volume.
    volume: str = 'AVAILABLE'
    volume_attached: str = '-'
    boot_volumes: dict[str, str] = field(default_factory=lambda: dict.fromkeys(BOOT_VOLUMES, 'TERMINATED'))

    #: The private IP OCI answers the reserved address is assigned to, `-` where it is on none.
    vip_assigned: str = '-'

    #: What OCI answers the drill's own capacity report.
    capacity: Completed = field(default_factory=lambda: done('\n'.join(f'{each} AVAILABLE null' for each in DOMAINS)))

    def refuses_the_report(self) -> None:
        self.capacity = done(exit=1, err='HTTP 404 NotAuthorizedOrNotFound')

    def install(self, stand: Estate) -> None:
        stand.answer('credentials', 'derived', 'oci-physical', 'read', reply=self._read)
        stand.answer('credentials', 'derived', 'oci-physical', 'terminate', reply=self.terminated)
        stand.answer('credentials', 'derived', 'oci-physical', 'capacity', reply=lambda _: self.capacity)

    def _read(self, argv: tuple[str, ...]) -> Completed:
        """The lines `oci-physical read` prints, each name as OCI gives it; one OCI no longer holds has neither a name nor details."""

        def line(kind: str, ocid: str, name: str, state: str, *details: str) -> str:
            held = state != 'absent'
            return oci_recovery.Reading(kind, ocid, name if held else '-', state, details if held else ()).line()

        size = ('shape=VM.Standard.A1.Flex', 'ocpus=4', 'memory-gb=24')
        address = ('address=203.0.113.20', 'lifetime=RESERVED', f'assigned={self.vip_assigned}')
        lines = {
            VIP_OCID: line('public-ip', VIP_OCID, steps.VIP, 'AVAILABLE', *address),
            VOLUME_OCID: line(
                'volume', VOLUME_OCID, f'kluster-{VOLUME}', self.volume, f'attached-to={self.volume_attached}'
            ),
            **{
                BOOT_VOLUMES[name]: line('boot-volume', BOOT_VOLUMES[name], f'{name} (Boot Volume)', state)
                for name, state in self.boot_volumes.items()
            },
            **{
                ocid: line('instance', ocid, ocid.rpartition('.')[2], state, *size)
                for ocid, state in self.states.items()
            },
        }
        return done('\n'.join(lines[ocid] for ocid in argv if ocid.startswith('ocid1.')) + '\n')

    def terminated(self, argv: tuple[str, ...]) -> Completed:
        self.states |= {ocid: 'TERMINATED' for ocid in argv if ocid in self.states}
        return done()


def _discovered(uuid: str | None, partition_uuid: str | None, *, label: str = f'u-{VOLUME}') -> str:
    spec = {'partition_label': label, 'name': 'xfs', 'uuid': uuid, 'partition_uuid': partition_uuid}
    other = {'partition_label': 'EPHEMERAL', 'name': 'xfs', 'uuid': 'e', 'partition_uuid': 'e'}
    return '\n'.join(json.dumps({'node': '10.20.0.11', 'spec': each}, indent=2) for each in (other, spec))


def _pci(at: str = '0000:03:00.0', *, device: str = '56a5', driver: str | None = 'vfio-pci') -> str:
    """`lspci -Dnvmmk` on the homelab host, cut to three devices: one that has no driver, the A380 as the arguments have it, and the audio function on its board."""
    held = '' if driver is None else f'Driver:\t{driver}\n'
    return (
        'Slot:\t0000:00:14.2\nClass:\t0500\nVendor:\t8086\nDevice:\t7aa7\nSVendor:\t1043\nSDevice:\t8694\n'
        'Rev:\t11\nProgIf:\t00\nIOMMUGroup:\t7\n\n'
        f'Slot:\t{at}\nClass:\t0300\nVendor:\t8086\nDevice:\t{device}\nSVendor:\t1849\nSDevice:\t6004\n'
        f'Rev:\t05\nProgIf:\t00\n{held}Module:\ti915\nModule:\txe\nIOMMUGroup:\t23\n\n'
        'Slot:\t0000:05:00.0\nClass:\t0403\nVendor:\t8086\nDevice:\t4f92\nSVendor:\t1849\nSDevice:\t6004\n'
        'ProgIf:\t00\nDriver:\tsnd_hda_intel\nModule:\tsnd_hda_intel\nIOMMUGroup:\t24\n\n'
    )


_DELEGATED_PREFIX = '2001:db8:83:1710::/60'


def estate() -> Estate:
    """The estate as a rebuild meets it: every read answers whole, every write succeeds."""
    stand = Estate()
    outputs = dict(
        zip(readings.OUTPUTS, ('203.0.113.10', '2001:db8::10', '203.0.113.20', _DELEGATED_PREFIX), strict=True)
    )
    stand.answer('gh', reply=done())
    stand.answer('pulumi', reply=done())
    for name, value in outputs.items():
        stand.answer('pulumi', 'stack', 'output', name, reply=done(value + '\n'))
    stand.answer('pulumi', 'stack', 'output', '--json', '--show-secrets', reply=done(json.dumps({'keys': SECRET})))
    for name in (conventions.PHYSICAL_OUTPUTS.kubeconfig, conventions.PHYSICAL_OUTPUTS.talosconfig):
        stand.answer('pulumi', 'stack', 'output', name, '--show-secrets', reply=done(f'{name}: {SECRET}\n'))
    stand.answer('pulumi', 'stack', 'output', 'node_private_ips', '--json', reply=done(json.dumps(NODES)))
    anchors = {
        readings.ANCHORS[0]: '203.0.113.10\n',
        readings.ANCHORS[1]: '2001:db8::10\n',
    }
    for (name, kind), printed in anchors.items():
        stand.answer('doggo', '--short', name, kind, reply=done(printed))
    stand.answer('talosctl', 'get', 'discoveredvolumes', reply=done(_discovered('fs-uuid', 'gpt-guid')))
    stand.answer('kubeseal', reply=done(COMMITTED_CERTIFICATE))
    stand.answer('kubectl', reply=done())
    stand.answer(
        'kubectl',
        'get',
        '--raw',
        cluster.history('/metrics'),
        reply=done('vm_rows{type="storage/big"} 100\nvm_rows{type="storage/small"} 20\n'),
    )
    stand.answer(
        'kubectl',
        'get',
        '--raw',
        cluster.history(readings.EARLIEST_QUERY),
        reply=done(f'{{"data":{{"result":[{{"value":[0,"{EARLIEST}"]}}]}}}}'),
    )
    stand.answer('ssh', reply=done())
    stand.answer('lspci', reply=done(_pci()))
    stand.answer('credentials', reply=done())
    stand.answer('perf', reply=done())
    stand.answer('make-again', reply=done('every database is read as whole or kept'))
    _holds_certificates(stand)
    stand.answer('curl', budget.LOGS, reply=_logs_read())
    for zone in conventions.routes.served_zones():
        _answers(stand, zone, _shown(zone))
    return stand


# --------------------------------------------------------------------------
# The certificates, and what a log shows of them.
# --------------------------------------------------------------------------

#: A certificate's namespace and name, and the names it is for.
type Held = dict[tuple[str, str], list[str]]
PAIR = [conventions.ZONE_PRIMARY, f'*.{conventions.ZONE_PRIMARY}']
PORT = [f'syncapi.{conventions.ZONE_PRIMARY}']
CERTIFICATES: Held = {
    **{(conventions.GATEWAY_NAMESPACE, zone): [zone, f'*.{zone}'] for zone in conventions.routes.served_zones()},
    ('stdiscosrv', 'stdiscosrv'): PORT,
}


def _holds_certificates(stand: Estate, held: Held = CERTIFICATES, *, primary: float = 2000) -> None:
    """The cluster with `held` from the program's issuer, the primary's with its not-before `primary` hours ago, beside one of a chart's own."""

    def certificate(namespace: str, name: str, names: list[str], kind: str, issuer: str) -> dict[str, Any]:
        since = NOW - dt.timedelta(hours=primary if name == conventions.ZONE_PRIMARY else 2000)
        return {
            'metadata': {'namespace': namespace, 'name': name},
            'spec': {'dnsNames': names, 'issuerRef': {'kind': kind, 'name': issuer}},
            'status': {'notBefore': since.isoformat()},
        }

    listed = [certificate(*key, names, 'ClusterIssuer', certificates.ISSUER) for key, names in held.items()]
    listed.append(certificate('cnpg-system', 'barman', ['barman-cloud'], 'Issuer', 'selfsigned'))
    stand.answer('kubectl', 'get', 'certificates.cert-manager.io', reply=done(json.dumps({'items': listed})))


#: One log Cert Spotter reads, in the columns of its list, as read to its end a minute before `NOW`.
LOG = {
    'name': 'a-log',
    'enabled': 'true',
    'max_sth_size': '9',
    'verified_position': '9',
    'num_sth_attempts_1': '9',
    'num_sth_errors_1': '1',
    'verified_max_timestamp': str(int((NOW - dt.timedelta(minutes=1)).timestamp() * 1000)),
}


def _logs_read(*others: dict[str, str]) -> Completed:
    """Cert Spotter's list with `LOG`, one it no longer reads, and `others`, each as it differs from `LOG`."""
    dead = {'name': 'a-dead-log', 'enabled': 'false', 'verified_position': '1', 'verified_max_timestamp': ''}
    rows = [','.join((LOG | row).values()) for row in ({}, dead, *others)]
    return done('\n'.join([','.join(LOG), *rows]))


def _issued(names: list[str], *hours: float, by: str = "Let's Encrypt") -> list[dict[str, Any]]:
    """Cert Spotter's rows for certificates of `names` whose not-before is each of `hours` before `NOW`."""
    return [
        {
            'id': f'{by} {names} {ago}',
            'issuer': {'name': f'C=US, O={by}, CN=YR1'},
            'dns_names': sorted(names),
            'not_before': (NOW - dt.timedelta(hours=ago)).isoformat(),
        }
        for ago in hours
    ]


def _shown(zone: str) -> list[dict[str, Any]]:
    """The rows of the certificates the cluster holds for names in `zone`."""
    return [row for names in CERTIFICATES.values() if names[0].endswith(zone) for row in _issued(names, 2000)]


def _answers(stand: Estate, zone: str, *pages: list[dict[str, Any]]) -> None:
    """Cert Spotter's answers for `zone`, each of `pages` read on from the one before it, and then none."""
    after: str | None = None
    for page in (*pages, list[dict[str, Any]]()):
        stand.answer('curl', budget.query(zone, after), reply=done(json.dumps(page)))
        after = page[-1]['id'] if page else after


# --------------------------------------------------------------------------
# The stores a rebuild carries.
# --------------------------------------------------------------------------

#: A claim with files, and the application that writes it.
FILES, WEB = Ref('web', SOURCE, 'files'), Ref('web', DEPLOYMENT, 'web')
#: A claim nothing has written a file to, beside a database and its application.
UPLOADS, DB, LEDGER = (
    Ref('ledger', SOURCE, 'uploads'),
    Ref('ledger', DATABASE, 'db'),
    Ref('ledger', DEPLOYMENT, 'ledger'),
)
#: An application with no store.
BLOG = Ref('blog', DEPLOYMENT, 'blog')
COUNTS = {WEB: 2, LEDGER: 1, BLOG: 1}
STORES = {'web/files', 'ledger/uploads', 'ledger/db', *schedule.METRICS_BACKUPS}

#: Each metrics store's Deployment, by the store's name, as the monitoring
#: component declares it at the stack's release.
DECLARED_STORES = {it.name: it.workload for it in monitoring_stores.stores(STACK_RELEASE, STACK_CHART)}
METRICS_NAMESPACE = steps.HISTORY_BACKUP.namespace


def _deployed(*, available: bool) -> str:
    """A Deployment as `kubectl` prints it, whose pods are up or are not."""
    return json.dumps({'status': {'conditions': [{'type': 'Available', 'status': str(available)}]}})


@dataclass
class Stores:
    """The cluster that holds them, as `kubectl` reads and changes it: each whole reading of it finds it one step on.

    `writing` says of each copy, by the store and what names the copy,
    whether an application ran as it was asked for.
    """

    stand: Estate
    objects: dict[Ref, dict[str, Any]] = field(default_factory=dict[Ref, dict[str, Any]])
    files: set[Ref] = field(default_factory=lambda: {FILES})
    fails: set[str] = field(default_factory=set[str])
    #: The claims whose mover's log names no copy.
    silent: set[Ref] = field(default_factory=set[Ref])
    #: What each repository lists, by its path.
    repositories: dict[str, list[str]] = field(default_factory=dict[str, list[str]])
    #: Whether the database is declared to start from its own archive, and the copy a claim is declared to start from.
    own_archive: bool = True
    point: str | None = None
    #: The place in the WAL the database writes at, and the history of its timeline.
    position: str = '00000002|0/7000100'
    history: str = ''
    restored: dict[str, int] = field(default_factory=dict[str, int])
    writing: dict[str, dict[str, bool]] = field(default_factory=dict[str, dict[str, bool]])
    most_movers: int = 0
    #: The readings a pod outlasts the stop of its workload by, and whether a connection that outlasts it is still open.
    ending: int = 9
    connected: bool = True
    _serial: int = 0

    #: The sources of the claims the program declares.
    sources: list[Ref] = field(default_factory=lambda: [FILES, UPLOADS])

    def __post_init__(self) -> None:
        for source in self.sources:
            self.source(source)
        # A claim on the NAS, backed up as the others are, of which a rebuild asks no copy.
        self.put(Ref('photos', CLAIM, 'masters'), spec={'storageClassName': conventions.SC_NAS})
        self.put(
            Ref('photos', SOURCE, 'masters'),
            labels={conventions.RETENTION_LABEL: conventions.PRECIOUS.name},
            spec={
                'sourcePVC': 'masters',
                'trigger': {'schedule': '0 3 * * *'},
                'restic': {'repository': 'masters'},
            },
        )
        for workload, count in COUNTS.items():
            labels = {'app': workload.name}
            self.put(workload, spec={'replicas': count, 'selector': {'matchLabels': labels}})
            self.put(workload._replace(kind=POD), labels=labels)
        self.put(
            DB,
            spec={'plugins': [{'isWALArchiver': True}]},
            status={'currentPrimary': 'db-1', 'conditions': [{'type': 'Ready', 'status': 'True'}]},
        )
        self.objects[DB]['metadata']['uid'] = 'first'

    def install(self) -> None:
        answers: dict[tuple[str, ...], Reply] = {
            ('get', ','.join(KINDS.values()), '-A'): self._read,
            ('get', 'scheduledbackups.postgresql.cnpg.io'): done(json.dumps({'spec': {'cluster': {'name': 'db'}}})),
            ('patch', KINDS[SOURCE]): self._trigger,
            ('scale',): self.scaled,
            ('create', 'job'): self._create_job,
            ('create', '-f', '-'): self._create_backup,
            ('exec',): self._query,
            ('logs',): self._log,
            ('get', KINDS[DEPLOYMENT]): self._deployment,
        }
        for words, reply in answers.items():
            self.stand.answer('kubectl', *words, reply=reply)

    def put(self, ref: Ref, *, labels: dict[str, str] | None = None, **more: Any) -> None:
        self.objects[ref] = {
            'kind': ref.kind,
            'metadata': {'namespace': ref.namespace, 'name': ref.name, 'labels': labels or {}},
            **more,
        }

    def source(self, ref: Ref) -> None:
        self.put(
            ref,
            labels={conventions.RETENTION_LABEL: 'standard'},
            spec={'trigger': {'schedule': '0 3 * * *'}, 'restic': {'repository': f'{ref.name}-base'}},
        )

    def count(self, workload: Ref) -> int:
        return self.objects[workload]['spec']['replicas']

    def start(self, workload: Ref) -> None:
        """`workload` at its count again, by a hand that is not the drill's."""
        self.objects[workload]['spec']['replicas'] = COUNTS[workload]
        self.put(workload._replace(kind=POD), labels={'app': workload.name})

    # What the drill asks of it.

    def _read(self, _: tuple[str, ...]) -> Completed:
        held = done(json.dumps({'items': list(self.objects.values())}))
        self._move_on()
        return held

    def _asked(self, store: str, copy: str) -> None:
        self.writing.setdefault(store, {})[copy] = any(
            ref.kind == POD and ref.namespace != BLOG.namespace for ref in self.objects
        )

    def _trigger(self, argv: tuple[str, ...]) -> Completed:
        ref = Ref(argv[argv.index('-n') + 1], SOURCE, argv[argv.index(KINDS[SOURCE]) + 1])
        tag = json.loads(argv[-1])['spec']['trigger']['manual']
        self.objects[ref]['spec']['trigger']['manual'] = tag
        if tag is not None:
            assert 'lastSyncStartTime' not in self.objects[ref].get('status', {}), 'a copy under way took the tag'
            self._serial += 1
            self._asked(stores.key(ref), f'{self._serial:08x}')
            self.objects[ref]['status'] = {
                **self.objects[ref].get('status', {}),
                'lastSyncStartTime': 'now',
                'next': f'{self._serial:08x}',
            }
            moving = sum(
                'lastSyncStartTime' in it.get('status', {})
                for other, it in self.objects.items()
                if other.kind == SOURCE
            )
            self.most_movers = max(self.most_movers, moving)
        return done()

    def scaled(self, argv: tuple[str, ...]) -> Completed:
        (count,) = [int(word.removeprefix('--replicas=')) for word in argv if word.startswith('--replicas=')]
        (name,) = [word.partition('/')[2] for word in argv if word.startswith('deployments.apps/')]
        workload = Ref(argv[argv.index('-n') + 1], DEPLOYMENT, name)
        self.objects[workload]['spec']['replicas'] = count
        if count:
            self.put(workload._replace(kind=POD), labels={'app': workload.name})
        return done()

    def _create_job(self, argv: tuple[str, ...]) -> Completed:
        name, cronjob = argv[-2], argv[-1].removeprefix('--from=cronjob/')
        for store in [it for it, job in schedule.METRICS_BACKUPS.items() if job.cronjob == cronjob]:
            running = [ref.name for ref, it in self.objects.items() if ref.kind == JOB and self.runs(it, cronjob)]
            assert not running, f'{name} runs beside {running}, which copies the same store'
            self._asked(store, name)
        self.job(name, cronjob, argv[argv.index('-n') + 1])
        return done()

    def job(self, name: str, cronjob: str, namespace: str = METRICS_NAMESPACE) -> None:
        ref = Ref(namespace, JOB, name)
        self.put(ref, status={'active': 1})
        self.objects[ref]['metadata']['ownerReferences'] = [{'kind': 'CronJob', 'name': cronjob}]

    @staticmethod
    def runs(job: dict[str, Any], cronjob: str) -> bool:
        owners = job['metadata'].get('ownerReferences', [])
        return bool(job['status'].get('active')) and any(it['name'] == cronjob for it in owners)

    def _create_backup(self, _: tuple[str, ...]) -> Completed:
        assert not self.connected, 'the base backup was asked for beside a client that can still write'
        asked = json.loads(self.stand.calls[-1].stdin or '')
        self._asked('ledger/db', asked['metadata']['name'])
        self.put(Ref(DB.namespace, BACKUP, asked['metadata']['name']), spec=asked['spec'])
        return done()

    def _query(self, argv: tuple[str, ...]) -> Completed:
        if stores.CLIENTS in argv:
            if LEDGER._replace(kind=POD) in self.objects:
                return done('1\n')
            clients, self.connected = int(self.connected), False
            return done(f'{clients}\n')
        if 'cat' in argv:
            return done(self.history)
        if any('pg_current_wal_lsn' in word for word in argv):
            assert not self.connected, 'the position was read beside a client that can still write'
            return done(self.position)
        return done()

    def _deployment(self, argv: tuple[str, ...]) -> Completed:
        """A metrics store's Deployment, which has come out of its restore; any other Deployment does not exist."""
        name = argv[argv.index(KINDS[DEPLOYMENT]) + 1]
        if name in DECLARED_STORES.values():
            return done(_deployed(available=True))
        return done(exit=1, err=f'Error from server (NotFound): deployments.apps "{name}" not found\n')

    def _log(self, argv: tuple[str, ...]) -> Completed:
        for store, workload in DECLARED_STORES.items():
            if f'deployments.apps/{workload}' in argv:
                size = self.restored.get(store)
                said = 'the store starts without a restore' if size is None else f'restored {size} bytes from backup in'
                return done(f'{said} 84.0 seconds; deleted 0 bytes; downloaded 7 bytes\n')
        return done('complete; backed up 4863344721 bytes in 13.790 seconds; server-side deleted 0 bytes\n')

    def declared(self, checkout: Path, base: Mapping[str, str]) -> Declared:
        """What `apps` declares of the stores."""
        del checkout, base

        def made(ref: Ref) -> Resource:
            return Resource(ref, f'urn:{ref}', recorded=True)

        claims = [
            Claim(
                made(source._replace(kind=CLAIM)),
                (made(source._replace(kind=DESTINATION)),),
                self.point if source == FILES else None,
            )
            for source in self.sources
        ]
        return Declared(tuple(claims), (Database(made(DB), self.own_archive),), {})

    def snapshots(self, prefix: hide.Prefix, outputs: Mapping[str, object]) -> Sequence[str]:
        assert outputs == {'keys': SECRET}
        return self.repositories.get(prefix.path, [])

    # What becomes of it.

    def _move_on(self) -> None:
        for ref, it in list(self.objects.items()):
            status: dict[str, Any] = it.setdefault('status', {})
            failing = bool(
                self.fails & {stores.key(ref), *(o['name'] for o in it['metadata'].get('ownerReferences', []))}
            )
            if status.get('readings left', 0):
                status['readings left'] -= 1
            elif ref.kind == SOURCE and 'next' in status:
                said = f'snapshot {status["next"]} saved' if ref in self.files else stores.HELD_NOTHING
                if ref in self.silent:
                    said = 'restic is done'
                taken = {'result': 'Successful', 'logs': said}
                if failing:
                    status['latestMoverStatus'] = {'result': 'Failed', 'logs': 'the store refused the key'}
                    continue
                it['status'] = {'lastManualSync': it['spec']['trigger'].get('manual'), 'latestMoverStatus': taken}
            elif ref.kind == JOB and status.get('active'):
                it['status'] = {'conditions': FAILED if failing else COMPLETE}
            elif ref.kind == BACKUP:
                failing = stores.key(DB) in self.fails
                status['phase'] = 'running' if 'phase' not in status else 'failed' if failing else 'completed'
            elif ref.kind == POD and not (
                ref._replace(kind=DEPLOYMENT) in self.objects and self.count(ref._replace(kind=DEPLOYMENT))
            ):
                status['ended'] = status.get('ended', 0) + 1
                if status['ended'] > self.ending:
                    del self.objects[ref]


#: A finished Job's conditions as Kubernetes 1.36's controller leaves them: two
#: of them true.
COMPLETE = [{'type': 'SuccessCriteriaMet', 'status': 'True'}, {'type': 'Complete', 'status': 'True'}]
FAILED = [{'type': 'FailureTarget', 'status': 'True'}, {'type': 'Failed', 'status': 'True'}]


def operator(**extra: list[str]) -> Operator:
    """The operator of a deliberate run: the one word."""
    return Operator({f'Type `{steps.GO}`': [steps.GO], **extra})


#: A paste in which every AD passes.
PASTED = [f'{DOMAINS[0]} AVAILABLE null', *(f'{each} AVAILABLE 3' for each in DOMAINS[1:]), '']

#: The kit's master password, and the recovery key the kit holds.
PASSWORD = 'correct horse battery staple'
RECOVERY = 'AGE-SECRET-KEY-OF-THE-CASE'


@dataclass
class Recorder:
    """A peak recorder: running until it is stopped, or from the start ended as `how` says."""

    how: str | None
    estate: Estate
    stopped_after: int | None = None

    def ended(self) -> str | None:
        return self.how

    def stop(self) -> None:
        self.stopped_after = len(self.estate.calls)

    def identity(self) -> tuple[int, str] | None:
        return None


class Holders(kept.Holder):
    """The holders the drill left, in the case's own memory: each one's value, until it is ended."""

    def __init__(self) -> None:
        self.holding: dict[kept.Identity, bytes] = {}
        #: Whether ending one fails.
        self.sticks = False

    @override
    def start(self, directory: Path, value: bytes, *, lasts: dt.timedelta = kept.LASTS) -> kept.Identity:
        identity = (4242, str(len(self.holding)))
        self.holding[identity] = value
        return identity

    @override
    def ask(self, directory: Path, identity: kept.Identity) -> bytes:
        if identity not in self.holding:
            raise kept.NotKept('it is gone')
        return self.holding[identity]

    @override
    def end(self, directory: Path, identity: kept.Identity) -> None:
        if self.sticks:
            raise kept.NotKept('it is not ended')
        _ = self.holding.pop(identity, None)


@dataclass
class Drill:
    """One checkout's rebuild, run against the stand-ins."""

    checkout: Path
    stand: Estate
    person: Operator
    stores: Stores
    state: State
    cloud: Cloud
    kit: kdbx.KdbxStore
    said: list[str] = field(default_factory=list[str])
    #: What is typed at each prompt for the kit's password in turn, `PASSWORD`
    #: once these run out and `None` for Ctrl-D, and how many commands had run
    #: at each prompt.
    typed: list[str | None] = field(default_factory=list[str | None])
    prompts: list[int] = field(default_factory=list[int])
    #: The sealing key each restore was given, and a refusal the next one ends on.
    restored: list[kept.Generations] = field(default_factory=list[kept.Generations])
    refuses: Refused | None = None
    holders: Holders = field(default_factory=Holders)
    recorders: list[Recorder] = field(default_factory=list[Recorder])
    #: How each recorder started from now on ends by itself, or None.
    dies: str | None = None
    #: What the drill's clock reads.
    now: dt.datetime = NOW

    @property
    def directory(self) -> Path:
        return self.checkout / record.DIRECTORY

    def record(self) -> record.Record:
        return record.Record.open(self.directory)

    def password(self, _prompt: str) -> str:
        self.prompts.append(len(self.stand.calls))
        answer = self.typed.pop(0) if self.typed else PASSWORD
        if answer is None:
            raise EOFError
        return answer

    def _restore(self, keys: kept.Generations) -> sealing.Restore:
        if (refused := self.refuses) is not None:
            self.refuses = None
            raise refused
        self.restored.append(keys)
        return sealing.Restore(write=(1,), retire=())

    def _background(self, argv: Sequence[str], **_: object) -> tools.Background:
        assert tuple(argv) == ('perf', 'record', str(steps.PEAKS))
        self.recorders.append(Recorder(self.dies, self.stand))
        return cast('tools.Background', self.recorders[-1])

    def configure(self, context: steps.Context) -> None:
        context.clock = lambda: self.now
        context.pause = lambda _: None
        context.kubeconfig = self.checkout / 'home' / 'kubeconfig'
        context.talosconfig = self.checkout / 'home' / 'talosconfig'
        context.declares = self.stores.declared
        context.snapshots = self.stores.snapshots

    def run(
        self,
        step: str | None = None,
        *,
        require_main: Callable[[Path], None] = lambda _: None,
        forge_main: Callable[[Path], str] = lambda _: MAIN,
        base: dict[str, str] = BASE,
        legacy: str | None = None,
        loss: bool = False,
    ) -> int:
        given = cli.build_parser().parse_args(
            ['rebuild', *(['--loss'] if loss else []), *([] if legacy is None else ['--legacy-context', legacy])]
        )
        return cli.rebuild(
            self.checkout,
            step,
            loss=given.loss,
            base=base,
            helm=self.checkout / 'helm',
            ask=self.person,
            say=self.said.append,
            exec=self.stand,
            physical=lambda: 'physicals-own-passphrase',
            require_main=require_main,
            forge_main=forge_main,
            configure=self.configure,
            sitting=steps.Sitting(
                legacy=given.legacy_context,
                # A kit nobody has opened, as each process finds it.
                kit=lambda: kdbx.KdbxStore(path=self.kit.path),
                restore=self._restore,
                holder=self.holders,
                background=self._background,
            ),
        )

    def passed(self, *keys: str, parts: dict[str, Sequence[str]] | None = None) -> None:
        """Record `keys` as passed with every part of theirs, the word with step 0, and `parts` of a step as passed within it."""
        kept = self.record()

        def unsaved(_record: record.Record) -> None: ...

        # Written once and not after each part, as a run writes it.
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(record.Record, 'save', unsaved)
            for key in keys:
                kept.started(key, NOW)
                for step in steps.STEPS:
                    for part in step.parts_of(kept.mode or RunMode.DELIBERATE) if step.key == key else ():
                        kept.part_passed(key, part.name)
                if key == '0':
                    kept.keep_fact(steps.WORD, NOW.isoformat())
                kept.ended(key, Verdict.PASS, NOW)
            for key, names in (parts or {}).items():
                for name in names:
                    kept.part_passed(key, name)
        kept.save()

    def kept(self, kind: readings.Kind[Any], reading: object) -> None:
        self.record().keep_baseline(kind.name, kind.keep(reading))

    def transcripts(self) -> str:
        return '\n'.join(path.read_text() for path in sorted(self.directory.iterdir()))


@pytest.fixture
def drill(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Drill:
    checkout = tmp_path / 'kluster'
    checkout.mkdir()
    _ = (checkout / 'Pulumi.yaml').write_text((ROOT / 'Pulumi.yaml').read_text())
    versions_dir = checkout / 'versions'
    versions_dir.mkdir()
    for pin_file in (ROOT / 'versions').glob('*.yaml'):
        _ = (versions_dir / pin_file.name).write_text(pin_file.read_text())
    stand = estate()
    held = Stores(stand)
    held.install()
    state, cloud = State(checkout), Cloud()
    state.install(stand)
    cloud.install(stand)
    kit = kdbx.KdbxStore.create(tmp_path / 'kit.kdbx', PASSWORD)
    kit.put(escrow.RECOVERY_ENTRY, '', RECOVERY)
    drill = Drill(checkout=checkout, stand=stand, person=operator(), stores=held, state=state, cloud=cloud, kit=kit)
    monkeypatch.setattr('getpass.getpass', drill.password)
    _escrows(drill, 1)

    def decrypt(path: Path, identities: Sequence[str]) -> str:
        assert path.is_file()
        assert list(identities) == [RECOVERY]
        return generation_1().value

    monkeypatch.setattr(age, 'decrypt', decrypt)
    return drill


#: The legacy cluster's context, for a case that names one.
LEGACY = 'legacy'
#: When the rebuilt cluster's generation 1 starts, a legacy key that starts ahead of it, and one that starts after.
FIRST_START = dt.datetime(2026, 9, 15, tzinfo=dt.UTC)


@functools.cache
def _drawn(days: int) -> sealing.SealingKey:
    """The key that starts `days` after `FIRST_START`, of the shape the controller draws."""
    return sealing.SealingKey.parse(sealing.draw_key(now=FIRST_START + dt.timedelta(days=days)))


def generation_1() -> sealing.SealingKey:
    return _drawn(0)


def carried_key() -> sealing.SealingKey:
    return _drawn(-30)


def left_key() -> sealing.SealingKey:
    return _drawn(30)


def _escrows(drill: Drill, generation: int) -> None:
    """The checkout's escrow holds generation `generation` of the sealing key."""
    path = escrow.Registry.open(drill.checkout / escrow.DIRECTORY).path(escrow.SEALING_KEY, generation)
    path.parent.mkdir(parents=True, exist_ok=True)
    _ = path.write_text('a ciphertext')


def _encoded(text: str) -> str:
    return base64.b64encode(text.encode()).decode()


def _key_rows(keys: Mapping[str, sealing.SealingKey]) -> str:
    return ''.join(f'{name} {sealing.ACTIVE} {_encoded(key.certificate)}\n' for name, key in keys.items())


def _legacy_keys(drill: Drill, keys: Mapping[str, sealing.SealingKey]) -> None:
    """The rebuilt cluster with its generation 1, and the legacy cluster with `keys`."""
    stand = drill.stand
    stand.answer(
        'kubectl', 'get', 'secrets', '--selector', reply=done(_key_rows({sealing.key_secret_name(1): generation_1()}))
    )
    stand.answer('kubectl', 'apply', '--server-side', reply=done())
    stand.answer('kubectl', 'get', 'deployment', conventions.SEALING_CONTROLLER, '--ignore-not-found', reply=done())
    legacy = ('kubectl', '--context', LEGACY, 'get')
    stand.answer(*legacy, 'secrets', '--selector', reply=done(_key_rows(keys)))
    for name, key in keys.items():
        stand.answer(*legacy, 'secret', name, reply=done(_encoded(key.key)))


def _whole_baselines(drill: Drill) -> None:
    drill.kept(readings.PROTECTED, frozenset({PROTECTED_URN}))
    drill.kept(readings.OUTSIDE, 'digest')
    drill.kept(readings.METRICS, readings.Metrics(rows=120, earliest=EARLIEST))


# --------------------------------------------------------------------------
# The seam with operations.md §3.5.
# --------------------------------------------------------------------------


def _rebuild_section() -> str:
    """§3.5, from its label to the next runbook of the census, or to §4 where none follows it."""
    text = RUNBOOK.read_text()
    start = text.index('**§3.5 ')
    ends = [end for end in (text.find('\n-   **§3.', start), text.find('\n## 4. ', start)) if end != -1]
    return text[start : min(ends)]


def test_the_runbooks_steps_are_the_scripts_steps_in_order() -> None:
    """§3.5's `**Step N: …**` headings are `steps.STEPS`, in order: a step added to either side alone fails here."""
    headings = re.findall(r'\*\*Step (\d+):', _rebuild_section())

    assert headings == [step.key for step in steps.STEPS]


def test_each_step_of_the_runbook_opens_with_the_command_that_runs_it() -> None:
    """Each step's paragraph names `drill rebuild <n>` with its own number, before the next step begins."""
    section = _rebuild_section()
    starts = [match.start() for match in re.finditer(r'\*\*Step \d+:', section)]
    paragraphs = [section[start:end] for start, end in zip(starts, [*starts[1:], len(section)], strict=True)]

    named = [re.findall(r'`drill rebuild (\w+)`', ' '.join(paragraph.split()))[:1] for paragraph in paragraphs]

    assert named == [[step.key] for step in steps.STEPS]


def test_the_runbooks_rebuild_carries_no_shell_block() -> None:
    """The commands are the script's: §3.5 keeps no indented block of them."""
    # A block inside the section's list item is indented eight spaces; a
    # nested list item is too, behind its marker.
    blocks = re.findall(r'\n\n( {8}(?![-*] |\d+\. )\S[^\n]*)', _rebuild_section())

    assert blocks == []


# --------------------------------------------------------------------------
# Every step starts from the forge's main.
# --------------------------------------------------------------------------

GIT_ENV = {
    'GIT_CONFIG_GLOBAL': os.devnull,
    'GIT_CONFIG_NOSYSTEM': '1',
    'GIT_AUTHOR_NAME': 'probe',
    'GIT_AUTHOR_EMAIL': 'probe@example.invalid',
    'GIT_COMMITTER_NAME': 'probe',
    'GIT_COMMITTER_EMAIL': 'probe@example.invalid',
}


def _git(*args: str, cwd: Path) -> None:
    _ = process_sessions.run(['git', *args], cwd=cwd, env=os.environ | GIT_ENV, text=True, check=True, timeout=60)


@pytest.fixture
def behind(drill: Drill, tmp_path: Path) -> Drill:
    """The drill's checkout, a clone whose forge has moved on since, and has been fetched."""
    forge, other = tmp_path / 'forge.git', tmp_path / 'other'
    _git('init', '-q', '--bare', '-b', 'main', str(forge), cwd=tmp_path)
    _git('init', '-q', '-b', 'main', cwd=drill.checkout)
    _git('remote', 'add', 'origin', str(forge), cwd=drill.checkout)
    _git('add', 'Pulumi.yaml', cwd=drill.checkout)
    _git('commit', '-q', '-m', 'first', cwd=drill.checkout)
    _git('push', '-q', 'origin', 'main', cwd=drill.checkout)
    _git('clone', '-q', str(forge), str(other), cwd=tmp_path)
    _ = (other / 'landed.txt').write_text('a change that landed\n')
    _git('add', 'landed.txt', cwd=other)
    _git('commit', '-q', '-m', 'landed', cwd=other)
    _git('push', '-q', 'origin', 'main', cwd=other)
    _git('fetch', '-q', 'origin', cwd=drill.checkout)
    return drill


@pytest.mark.parametrize('step', [step.key for step in steps.SEQUENCE])
def test_a_step_from_a_working_copy_behind_main_is_refused_before_any_command_runs(behind: Drill, step: str) -> None:
    behind.passed(*(each.key for each in steps.SEQUENCE[: [each.key for each in steps.SEQUENCE].index(step)]))

    exit_status = behind.run(require_main=manual_run.require_main)

    assert exit_status == cli.REFUSED
    assert behind.stand.calls == []
    assert behind.person.asked == []
    assert behind.record().verdict(step) is None
    assert any('refused before any command ran' in line for line in behind.said)


@pytest.mark.parametrize(('missing', 'step'), [*itertools.pairwise(step.key for step in steps.SEQUENCE), ('2', '5')])
def test_a_named_step_is_refused_until_every_one_before_it_has_passed(drill: Drill, missing: str, step: str) -> None:
    drill.passed(*(each.key for each in steps.SEQUENCE if each.key not in (missing, step)))

    assert drill.run(step) == cli.REFUSED

    assert drill.stand.calls == []
    assert any(f'step {missing} is not' in line for line in drill.said)


def test_a_run_the_manual_run_preflight_refuses_starts_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    checkout = tmp_path / '.claude' / 'workspaces' / 'probe'
    checkout.mkdir(parents=True)
    monkeypatch.setattr(workstation, 'repo_root', lambda: checkout)

    assert cli.main(['rebuild', '0']) == cli.REFUSED
    assert list(checkout.iterdir()) == []


# --------------------------------------------------------------------------
# Step 0: the baselines, and the go.
# --------------------------------------------------------------------------


def test_a_whole_estate_takes_every_baseline_and_goes(drill: Drill) -> None:
    assert drill.run('0') == cli.DONE

    assert drill.record().verdict('0') is Verdict.PASS
    assert (
        steps.unwhole_baselines(steps.Context(drill.checkout, drill.record(), cast('Any', None), drill.person, print))
        == []
    )
    assert drill.stand.ran('gh', 'workflow', 'disable', chain.WORKFLOW)


def _no_answer(argv: tuple[str, ...]) -> Completed:
    del argv
    return done(exit=1, err='connection timed out')


#: Each way a baseline read comes back not whole, as the stand-in's answer
#: that makes it so.
NOT_WHOLE: dict[str, tuple[tuple[str, ...], Reply]] = {
    'protected: an export with nothing protected': (
        ('pulumi', 'stack', 'export'),
        done(json.dumps({'deployment': {'resources': [_resource(IN_SCOPE_URN)]}})),
    ),
    'outside: an export that failed': (('pulumi', 'stack', 'export', '--show-secrets'), _no_answer),
    'anchors: a query with no answer': (('doggo', '--short', readings.ANCHORS[0][0], 'A'), _no_answer),
    'anchors: a name with no address': (('doggo', '--short', readings.ANCHORS[1][0], 'AAAA'), done('')),
    'ids: no partition found': (('talosctl', 'get', 'discoveredvolumes'), done(_discovered('u', 'p', label='other'))),
    'ids: a partition with no GUID': (('talosctl', 'get', 'discoveredvolumes'), done(_discovered('u', None))),
    'ids: a read that failed': (('talosctl', 'get', 'discoveredvolumes'), _no_answer),
    'ids: a node whose address is not one': (
        ('pulumi', 'stack', 'output', 'node_private_ips', '--json'),
        done(json.dumps(dict.fromkeys(NODES, 'not an address'))),
    ),
    'metrics: a read that failed, so no rows': (('kubectl', 'get', '--raw', cluster.history('/metrics')), _no_answer),
    'metrics: no earliest sample': (
        ('kubectl', 'get', '--raw', cluster.history(readings.EARLIEST_QUERY)),
        done('{"data":{"result":[]}}'),
    ),
    'outputs: one that holds nothing': (('pulumi', 'stack', 'output', readings.OUTPUTS[3]), done('\n')),
}


@pytest.mark.parametrize('case', list(NOT_WHOLE))
def test_the_go_is_refused_over_each_kind_of_reading_that_is_not_whole(drill: Drill, case: str) -> None:
    needle, reply = NOT_WHOLE[case]
    drill.stand.answer(*needle, reply=reply)

    assert drill.run('0') == cli.STOPPED

    assert drill.record().verdict('0') is Verdict.NO_READING
    assert not any('Type `go`' in question for question in drill.person.asked)
    assert not drill.stand.ran('kubectl', 'create', 'job')


def _up_to_the_go(drill: Drill) -> None:
    """Every part of step 0 passed that comes ahead of the go, in the mode of the record."""
    parts = [part.name for part in steps.STEPS[0].parts_of(drill.record().mode or RunMode.DELIBERATE)]
    drill.passed(parts={'0': parts[: parts.index('go')]})


def test_a_baseline_not_whole_refuses_the_go_however_the_step_resumes(drill: Drill) -> None:
    """The go reads the kept baselines itself, so a resume that skips the readings meets the same refusal."""
    _up_to_the_go(drill)
    _whole_baselines(drill)
    drill.kept(readings.OUTSIDE, NoReading('the export of physical with its secrets failed'))

    assert drill.run() == cli.STOPPED

    assert drill.record().verdict('0') is Verdict.NO_READING
    assert not any('Type `go`' in question for question in drill.person.asked)


def test_a_capacity_reading_that_does_not_pass_stands_the_run_down(drill: Drill) -> None:
    drill.cloud.capacity = done(
        '\n'.join([f'{DOMAINS[0]} OUT_OF_HOST_CAPACITY 0', *(f'{each} AVAILABLE 3' for each in DOMAINS[1:])])
    )

    assert drill.run('0') == cli.STOPPED

    assert drill.person.asked == []
    assert drill.stand.ran('gh', 'workflow', 'enable', chain.WORKFLOW)
    assert drill.stand.ran('kubectl', 'patch') == [], 'no schedule was suspended yet'
    assert drill.record().passed_parts('0') == (), 'a run that stood down resumes at the freeze'


#: Each reading of the budget that refuses the run: what was issued for the
#: primary's pair, by how many hours ago its not-before is, and the not-before
#: of the certificate the cluster holds for it.
SPENT: dict[str, tuple[Sequence[float], float]] = {
    'four at once': ((2, 2.1, 2.2, 2.3), 2),
    'four over the time a bucket takes to fill': ((3, 60, 120, 170), 3),
    "a fourth that is the cluster's own, which no log shows yet": ((60, 90, 120), 1),
}


@pytest.mark.parametrize('case', list(SPENT))
def test_a_set_of_names_issued_too_often_of_late_stands_the_run_down(drill: Drill, case: str) -> None:
    hours, held = SPENT[case]
    _answers(drill.stand, conventions.ZONE_PRIMARY, [*_shown(conventions.ZONE_PRIMARY), *_issued(PAIR, *hours)])
    _holds_certificates(drill.stand, primary=held)

    assert drill.run('0') == cli.STOPPED

    assert drill.person.asked == []
    assert drill.stand.ran('gh', 'workflow', 'enable', chain.WORKFLOW)
    assert drill.record().passed_parts('0') == ()
    # The oldest of the four leaves the window five refills, and the hour of the not-before, after its own.
    until = NOW - dt.timedelta(hours=max(*hours, held)) + 5 * dt.timedelta(hours=34) + dt.timedelta(hours=1)
    assert any(record.stamp(until) in line for line in drill.said)


def test_what_leaves_a_set_room_for_the_run_and_one_more_goes(drill: Drill) -> None:
    _answers(
        drill.stand,
        conventions.ZONE_PRIMARY,
        [
            *_shown(conventions.ZONE_PRIMARY),
            # Three of the pair in the window, one of them the cluster's, and more behind it.
            *_issued(PAIR, 2, 60, 170, 172, 173),
            *_issued(PAIR, 3, 4, by='Google Trust Services'),
            # Another set, which holds the pair's names, and one that shares its zone.
            *_issued([*PAIR, f'*.hosts.{conventions.ZONE_PRIMARY}'], 5, 6),
            *_issued(PORT, 7, 8, 9),
        ],
    )
    _holds_certificates(drill.stand, primary=2)
    # A log with entries still to be read, the newest one read a minute ago, and one read to its end that takes no more.
    drill.stand.answer(
        'curl', budget.LOGS, reply=_logs_read({'verified_position': '8'}, {'verified_max_timestamp': LONG_AGO})
    )

    assert drill.run('0') == cli.DONE

    assert [f'Type `{steps.GO}`' in question for question in drill.person.asked] == [True]


def test_the_answers_for_a_zone_are_read_until_one_is_empty(drill: Drill) -> None:
    _answers(
        drill.stand,
        conventions.ZONE_PRIMARY,
        _shown(conventions.ZONE_PRIMARY),
        _issued(PAIR, 4, 3),
        _issued(PAIR, 2, 1),
    )

    assert drill.run('0') == cli.STOPPED

    assert drill.record().verdict('0') is Verdict.FAIL


@pytest.mark.parametrize('lacking', [PAIR, PORT], ids=['the pair', 'a name under the zone'])
def test_an_answer_without_the_certificate_the_cluster_holds_is_no_reading_of_its_set(
    drill: Drill, lacking: list[str]
) -> None:
    """The answers hold every unexpired certificate, so such a one is blind to the set, and its count is no zero."""
    shown = [row for row in _shown(conventions.ZONE_PRIMARY) if row['dns_names'] != sorted(lacking)]
    _answers(drill.stand, conventions.ZONE_PRIMARY, shown)

    assert drill.run('0') == cli.STOPPED

    assert drill.record().verdict('0') is Verdict.NO_READING
    (asked,) = [question for question in drill.person.asked if 'Count by hand' in question]
    assert [' and '.join(sorted(names)) + ' (' in asked for names in CERTIFICATES.values()] == [
        names == lacking for names in CERTIFICATES.values()
    ]


def test_a_certificate_for_a_name_in_no_zone_stops_the_step_by_name(drill: Drill) -> None:
    _holds_certificates(drill.stand, {**CERTIFICATES, ('stray', 'stray'): ['stray.example.invalid']})

    assert drill.run('0') == cli.STOPPED

    assert any('the certificate stray' in line for line in drill.said)
    assert _offered(drill)


LONG_AGO = str(int((NOW - dt.timedelta(days=2)).timestamp() * 1000))
#: Each way the budget is not read, as the stand-in's answer that makes it so.
BUDGET_NOT_READ: dict[str, tuple[str, Reply]] = {
    'the logs are not read': (budget.LOGS, _no_answer),
    'the list of the logs is something else': (budget.LOGS, done('<html>')),
    'a log is far behind': (budget.LOGS, _logs_read({'verified_position': '8', 'verified_max_timestamp': LONG_AGO})),
    'a log answers nothing': (budget.LOGS, _logs_read({'num_sth_errors_1': '9'})),
    'nothing of today is read': (budget.LOGS, done(_logs_read().out.replace(LOG['verified_max_timestamp'], LONG_AGO))),
    'a zone is not answered': (budget.query(conventions.ZONE_PRIMARY, None), _no_answer),
    'a zone is answered with an error': (budget.query(conventions.ZONE_PRIMARY, None), done('{"code":"rate_limited"}')),
}


@pytest.mark.parametrize('case', list(BUDGET_NOT_READ))
def test_a_budget_that_is_not_read_goes_no_further_without_a_count(drill: Drill, case: str) -> None:
    url, reply = BUDGET_NOT_READ[case]
    drill.stand.answer('curl', url, reply=reply)

    assert drill.run('0') == cli.STOPPED

    assert drill.record().verdict('0') is Verdict.NO_READING
    assert drill.record().fact(steps.WORD) is None


@pytest.mark.parametrize(('count', 'verdict'), [('3', Verdict.PASS), ('4', Verdict.FAIL)])
def test_a_count_made_by_hand_is_held_to_the_same_rule(drill: Drill, count: str, verdict: Verdict) -> None:
    drill.stand.answer('curl', budget.LOGS, reply=_no_answer)
    _holds_certificates(drill.stand, primary=2)
    drill.person.answers['Type the largest of the counts'] = [count]

    _ = drill.run('0')

    assert drill.record().verdict('0') is verdict
    # The count is to hold the cluster's own, which no log may show yet.
    assert record.stamp(NOW - dt.timedelta(hours=2)) in drill.person.asked[0]


def test_a_stand_down_resumes_the_backup_schedules_the_run_suspended(drill: Drill) -> None:
    drill.stores.fails.add('web/files')
    _by_hand(drill, steps.STAND_DOWN, steps.STAND_DOWN)

    assert drill.run('0') == cli.STOPPED

    patched = [call.argv[-1] for call in drill.stand.ran('kubectl', 'patch', 'cronjob')]
    assert patched == [
        f'{{"spec":{{"suspend":{suspended}}}}}' for suspended in ('true', 'false') for _ in schedule.METRICS_BACKUPS
    ]
    assert not drill.record().fact(steps.SUSPENDED)


def test_a_capacity_report_oci_refuses_is_pasted_once_at_the_opening_and_stands_to_the_termination(
    drill: Drill,
) -> None:
    drill.cloud.refuses_the_report()
    _by_hand(drill, 'paste its lines', *PASTED)

    _ = drill.run()

    assert drill.record().verdict('3') is Verdict.PASS
    opening = [f'Type `{steps.GO}`' in question for question in drill.person.asked]
    assert opening == [*(False for _ in PASTED), True]


def test_everything_the_operator_gives_is_given_once_and_ahead_of_any_stop(drill: Drill) -> None:
    drill.typed = ['mistyped']
    scaled: list[int] = []
    drill.stand.answer(
        'kubectl',
        'scale',
        reply=lambda argv: scaled.append(len(drill.stand.calls)) or drill.stores.scaled(argv),
    )

    _ = drill.run()

    assert drill.record().verdict('3') is Verdict.PASS
    assert [f'Type `{steps.GO}`' in question for question in drill.person.asked] == [True]
    assert len(drill.prompts) == 2
    assert max(drill.prompts) < min(scaled)


def test_ending_the_kits_prompt_stands_the_run_down_before_anything_is_stopped(drill: Drill) -> None:
    drill.typed = [None]

    assert drill.run() == cli.STOPPED

    assert len(drill.prompts) == 1
    assert drill.record().verdict('3') is not Verdict.PASS


def test_the_kits_password_reaches_the_restore_and_nothing_the_run_starts_or_writes(drill: Drill) -> None:
    _step_8_estate(drill)

    assert drill.run('8') == cli.DONE

    assert [dict(keys.keys) for keys in drill.restored] == [{1: generation_1()}]
    reached = [drill.transcripts(), *drill.said, *(repr(call) for call in drill.stand.calls)]
    assert not any(secret in text for text in reached for secret in (PASSWORD, RECOVERY, generation_1().key))


def test_a_run_gone_on_from_later_has_the_sealing_key_an_earlier_process_opened_and_asks_for_no_password(
    drill: Drill,
) -> None:
    _step_8_estate(drill)
    drill.refuses = sealing.ToolRefused('kubectl refused')
    assert drill.run('8') == cli.STOPPED
    (held,) = drill.holders.holding.values()
    assert not any(secret.encode() in held for secret in (PASSWORD, RECOVERY))

    assert drill.run('8') == cli.DONE

    assert len(drill.prompts) == 1
    assert [dict(keys.keys) for keys in drill.restored] == [{1: generation_1()}]
    assert not drill.holders.holding, 'what was held outlives the step that needs it'


def _holder_gone(drill: Drill) -> None:
    drill.holders.holding.clear()


def _holds_no_key(drill: Drill) -> None:
    drill.holders.holding.update(dict.fromkeys(drill.holders.holding, b'{"1": "no key"}'))


def _escrow_moved_on(drill: Drill) -> None:
    _escrows(drill, 2)


@pytest.mark.parametrize('spoiled', [_holder_gone, _holds_no_key, _escrow_moved_on])
def test_a_sealing_key_that_is_not_had_from_an_earlier_process_costs_a_prompt_and_no_run(
    drill: Drill, spoiled: Callable[[Drill], None]
) -> None:
    _step_8_estate(drill)
    drill.refuses = sealing.ToolRefused('kubectl refused')
    assert drill.run('8') == cli.STOPPED
    spoiled(drill)

    assert drill.run('8') == cli.DONE

    assert len(drill.prompts) == 2


def test_a_run_stood_down_leaves_nothing_held(drill: Drill) -> None:
    drill.person.answers[f'Type `{steps.GO}`'] = ['no']

    assert drill.run() == cli.STOPPED

    assert len(drill.prompts) == 1
    assert not drill.holders.holding


def test_a_holder_that_cannot_be_ended_keeps_no_step_from_its_pass(drill: Drill) -> None:
    _step_8_estate(drill)
    drill.holders.sticks = True

    assert drill.run('8') == cli.DONE


VALUE = b'what the kit opened'


@pytest.fixture
def held(tmp_path: Path) -> Generator[tuple[Path, kept.Identity]]:
    """A run's directory, deeper than a socket's address reaches, and the process that holds `VALUE` for it."""
    directory = tmp_path / ('deep' * 30) / 'drill'
    directory.mkdir(parents=True)
    identity = kept.Holder().start(directory, VALUE, lasts=dt.timedelta(minutes=2))
    try:
        yield directory, identity
    finally:
        _ = tools.stop_left(*identity)


def test_a_holder_gives_its_value_to_each_that_asks_until_it_is_ended(held: tuple[Path, kept.Identity]) -> None:
    directory, identity = held

    assert [kept.Holder().ask(directory, identity) for _ in range(2)] == [VALUE, VALUE]
    # The operator's user alone connects, and the value is in no file beside the socket.
    assert [each.name for each in directory.iterdir()] == [holder.SOCKET]
    assert (directory / holder.SOCKET).stat().st_mode & 0o777 == 0o600

    # No signal of the terminal it was started from reaches it.
    assert os.getsid(identity[0]) != os.getsid(0)

    kept.Holder().end(directory, identity)

    _wait_ended(identity)
    with pytest.raises(kept.NotKept):
        _ = kept.Holder().ask(directory, identity)


def test_a_holder_another_run_left_is_not_asked(held: tuple[Path, kept.Identity]) -> None:
    directory, (pid, started) = held

    with pytest.raises(kept.NotKept):
        _ = kept.Holder().ask(directory, (pid, f'{started}0'))


def test_a_process_that_answers_in_a_living_holders_place_is_not_believed(held: tuple[Path, kept.Identity]) -> None:
    directory, identity = held
    other = kept.Holder().start(directory, b'a value of its own', lasts=dt.timedelta(minutes=2))
    try:
        with pytest.raises(kept.NotKept):
            _ = kept.Holder().ask(directory, identity)
    finally:
        _ = tools.stop_left(*other)


def test_a_holder_that_is_frozen_is_given_up_on(
    held: tuple[Path, kept.Identity], monkeypatch: pytest.MonkeyPatch
) -> None:
    directory, identity = held
    monkeypatch.setattr(holder, 'EXCHANGE_SECONDS', 0)
    os.kill(identity[0], signal.SIGSTOP)
    try:
        with pytest.raises(kept.NotKept):
            _ = kept.Holder().ask(directory, identity)
    finally:
        os.kill(identity[0], signal.SIGCONT)


def test_a_restore_is_refused_a_generation_the_run_did_not_open() -> None:
    with pytest.raises(kept.NotKept):
        _ = kept.Generations({2: generation_1()}).numbered([1, 2])


#: How long a holder's process may take to end once nothing keeps it: a stop-loss.
ENDS_TIMEOUT = 30.0


def _wait_ended(identity: kept.Identity) -> None:
    _ = waiting.until(lambda: tools.started_at(identity[0]) != identity[1], 'the holder ends', within=ENDS_TIMEOUT)


@dataclass
class Quiet:
    """A holder's clock, and its wait for a connection while nobody asks: each wait moves the clock by all it was given."""

    now: float = 1000.0
    waits: list[float] = field(default_factory=list[float])
    #: What happens while a wait lasts.
    during: Callable[[], object] = lambda: None

    def connection(self, server: socket.socket, seconds: float) -> None:
        del server
        self.during()
        self.waits.append(seconds)
        self.now += seconds


def _looped(directory: Path, quiet: Quiet, *, seconds: float) -> None:
    """A holder's loop over a socket of its own in `directory`, for `seconds` from now on the clock of `quiet`."""
    there = os.open(directory, os.O_PATH | os.O_DIRECTORY)
    try:
        path = holder.address(there)
        with socket.socket(socket.AF_UNIX) as server:
            server.bind(path)
            holder.serve(
                VALUE,
                server,
                path,
                os.lstat(path).st_ino,
                seconds,
                now=lambda: quiet.now,
                connection=quiet.connection,
            )
    finally:
        os.close(there)


def test_a_holder_ends_with_the_record_of_its_run(tmp_path: Path) -> None:
    directory = tmp_path / 'drill'
    directory.mkdir()
    quiet = Quiet(during=lambda: shutil.rmtree(directory, ignore_errors=True))

    _looped(directory, quiet, seconds=3600)

    # It ends at the first look after, which comes within `LOOK_SECONDS`.
    (waited,) = quiet.waits
    assert waited <= holder.LOOK_SECONDS


def test_a_holder_nobody_asks_lasts_its_time_and_no_longer(tmp_path: Path) -> None:
    quiet = Quiet()
    ends = quiet.now + 2.5 * holder.LOOK_SECONDS

    _looped(tmp_path, quiet, seconds=2.5 * holder.LOOK_SECONDS)

    assert quiet.now == ends
    assert not (tmp_path / holder.SOCKET).exists()


def test_a_holders_wait_for_a_connection_gives_up_where_none_comes(tmp_path: Path) -> None:
    with socket.socket(socket.AF_UNIX) as server, contextlib.chdir(tmp_path):
        server.bind(holder.SOCKET)
        server.listen()

        assert holder.next_connection(server, 0) is None


def test_a_holder_started_with_no_time_ends_at_once(tmp_path: Path) -> None:
    argv = [sys.executable, '-I', '-m', holder.__name__, str(tmp_path), '0']
    with process_sessions.started(
        argv, stdin=process_sessions.PIPE, stdout=process_sessions.PIPE, stderr=process_sessions.PIPE
    ) as started:
        said, wrong = started.communicate(VALUE, timeout=ENDS_TIMEOUT)
        assert said.strip().isdigit(), wrong

        _ = waiting.until(
            lambda: not (tmp_path / holder.SOCKET).exists(), 'the holder takes its socket with it', within=ENDS_TIMEOUT
        )


def test_a_run_stood_down_is_licensed_by_no_earlier_word(drill: Drill) -> None:
    _before_the_loss(drill)
    drill.stores.fails.add('web/files')
    _by_hand(drill, steps.STAND_DOWN, steps.STAND_DOWN)
    assert drill.run('3') == cli.STOPPED
    drill.stores.fails.clear()
    stopped = len(drill.stand.ran('kubectl', 'scale'))

    assert drill.run() == cli.STOPPED

    assert f'Type `{steps.GO}`' in drill.person.asked[-1]
    assert len(drill.stand.ran('kubectl', 'scale')) == stopped
    assert not _terminated(drill)


@pytest.mark.parametrize(('hours', 'asks'), [(5, False), (25, True)])
def test_a_word_is_asked_for_again_once_it_is_a_day_old(drill: Drill, hours: int, asks: bool) -> None:
    _instances(drill)
    drill.record().keep_fact(steps.WORD, (NOW - dt.timedelta(hours=hours)).isoformat())
    drill.person.answers.clear()

    assert drill.run('3') == (cli.STOPPED if asks else cli.DONE)

    assert any(f'Type `{steps.GO}`' in question for question in drill.person.asked) is asks
    assert _terminated(drill) is not asks


# --------------------------------------------------------------------------
# The copies a rebuild carries: the first in step 0, the last in step 3.
# --------------------------------------------------------------------------


def _before_the_loss(drill: Drill) -> None:
    for key in ('0', '1', '2'):
        assert drill.run(key) == cli.DONE


def _last_copies(drill: Drill) -> dict[str, dict[str, Any]]:
    return cast('dict[str, dict[str, Any]]', drill.record().fact(steps.LAST_COPIES) or {})


def _terminated(drill: Drill) -> bool:
    return bool(drill.stand.ran('credentials', 'derived', 'oci-physical', 'terminate'))


def _offered(drill: Drill) -> bool:
    """Whether a stopped step offered to give everything back."""
    return any(f'Type `{steps.STAND_DOWN}`' in question for question in drill.person.asked)


def _by_hand(drill: Drill, key: str, *answers: str) -> None:
    """The operator's answers to the question that holds `key`, from now on."""
    drill.person.answers[key] = [*answers]


def test_every_store_is_copied_while_its_application_runs_and_again_once_nothing_writes(drill: Drill) -> None:
    _before_the_loss(drill)
    assert drill.stand.ran('kubectl', 'scale') == []

    assert drill.run('3') == cli.DONE

    last = _last_copies(drill)
    assert {name for copies in last.values() for name in copies} == STORES
    copies = {name: list(asked.values()) for name, asked in drill.stores.writing.items()}
    # A base backup is whole every time, so a first one would spare the last nothing.
    assert copies == {name: [True, False] for name in STORES} | {'ledger/db': [False]}
    taken = list(drill.stores.writing['web/files'])
    assert last[stores.CLAIMS] == {'web/files': taken[-1], 'ledger/uploads': None}
    assert last[stores.DATABASES]['ledger/db']['written'] == '0/7000100'
    assert [drill.stores.count(it) for it in (WEB, LEDGER, BLOG)] == [0, 0, COUNTS[BLOG]]
    assert any('hold no file' in line and 'ledger/uploads' in line for line in drill.said)
    assert _terminated(drill)


def test_the_copies_run_at_once_up_to_the_bound(drill: Drill) -> None:
    for index in range(stores.MOVERS + 3):
        drill.stores.sources.append(Ref('web', SOURCE, f'more-{index}'))
        drill.stores.source(drill.stores.sources[-1])

    assert drill.run('0') == cli.DONE

    assert drill.stores.most_movers == stores.MOVERS


def test_a_copy_waits_for_the_one_under_way_before_it_and_says_why_that_one_lasts(drill: Drill) -> None:
    """The stand-in refuses a tag given to a source that copies, and a job of a store beside another."""
    drill.stores.objects[FILES]['status'] = {
        'lastSyncStartTime': 'before',
        'next': '0badc0de',
        'latestMoverStatus': {'result': 'Failed', 'logs': 'the store refused the key'},
        'readings left': 3,
    }
    job = schedule.METRICS_BACKUPS['recent']
    drill.stores.job(f'{job.cronjob}-1', job.cronjob)
    drill.stores.objects[Ref(METRICS_NAMESPACE, JOB, f'{job.cronjob}-1')]['status']['readings left'] = 3

    assert drill.run('0') == cli.DONE

    assert len(drill.stores.writing['web/files']) == len(drill.stores.writing['recent']) == 1
    assert any('waiting for' in line and 'the store refused the key' in line for line in drill.said)


def _fails(name: str) -> Callable[[Drill], None]:
    return lambda drill: drill.stores.fails.add(name)


BROKEN: dict[str, tuple[str, Callable[[Drill], None]]] = {
    'a claim': ('web/files', _fails('web/files')),
    'a claim whose log names no copy': ('web/files', lambda drill: drill.stores.silent.add(FILES)),
    'a database': ('ledger/db', _fails('ledger/db')),
    'a metrics store': ('recent', _fails(schedule.METRICS_BACKUPS['recent'].cronjob)),
}


@pytest.mark.parametrize('case', list(BROKEN))
def test_a_copy_that_fails_stops_the_rebuild_by_name_and_the_applications_come_back(drill: Drill, case: str) -> None:
    store, break_it = BROKEN[case]
    _before_the_loss(drill)
    break_it(drill)
    _by_hand(drill, steps.STAND_DOWN, steps.STAND_DOWN)

    assert drill.run('3') == cli.STOPPED

    (named,) = [line for line in drill.said if line.startswith('NOT COPIED')]
    assert store in named
    assert not _terminated(drill)
    assert {it: drill.stores.count(it) for it in COUNTS} == COUNTS
    assert all(
        it['spec']['trigger'].get('manual') is None for ref, it in drill.stores.objects.items() if ref.kind == SOURCE
    )


def test_a_claim_found_empty_is_no_copy_while_its_repository_holds_one_with_files(drill: Drill) -> None:
    """A rebuild would fill it from that one, so the run stops until the repository is hidden, however often it resumes."""
    _before_the_loss(drill)
    path = f'{conventions.repo_path(conventions.BackupFamily.VOLSYNC, "web", "files-base")}/'
    drill.stores.repositories[path] = ['0ff74383']
    drill.stores.files.clear()

    assert drill.run('3') == cli.STOPPED
    assert drill.run() == cli.STOPPED
    assert sum('NOT COPIED: web/files' in line for line in drill.said) == 2
    assert not _terminated(drill)

    drill.stores.repositories.clear()
    _ = drill.run()

    assert _last_copies(drill)[stores.CLAIMS]['web/files'] is None
    assert _terminated(drill)


def test_a_cluster_that_stops_answering_during_the_last_copies_is_no_reading_and_the_step_goes_on_from_there(
    drill: Drill,
) -> None:
    _before_the_loss(drill)

    def refused(_: tuple[str, ...]) -> Completed:
        drill.stores.install()
        return done(exit=1, err='connection refused')

    drill.stand.answer('kubectl', 'create', '-f', '-', reply=refused)

    assert drill.run('3') == cli.STOPPED
    assert drill.record().verdict('3') is Verdict.NO_READING
    assert 'connection refused' in '\n'.join(drill.said)
    _ = drill.run()

    assert drill.record().verdict('3') is Verdict.PASS
    assert set(_last_copies(drill)[stores.DATABASES]) == {'ledger/db'}


def test_an_application_started_between_two_tries_of_the_last_copies_is_stopped_again_first(drill: Drill) -> None:
    _before_the_loss(drill)
    drill.stores.fails = {'web/files'}
    assert drill.run('3') == cli.STOPPED
    drill.stores.fails.clear()
    drill.stores.start(WEB)

    _ = drill.run()

    assert _terminated(drill)
    assert list(drill.stores.writing['web/files'].values()) == [True, False, False]


@pytest.mark.parametrize('case', ["a database that starts from a land's bootstrap", 'a claim that names an older copy'])
def test_a_store_that_would_not_start_from_its_last_copy_refuses_the_rebuild_in_step_0(drill: Drill, case: str) -> None:
    named = 'ledger/db' if case.startswith('a database') else 'web/files'
    if named == 'ledger/db':
        drill.stores.own_archive = False
    else:
        drill.stores.point = 'the newest copy at or before 2026-12-01T00:00:00Z'

    assert drill.run('0') == cli.STOPPED

    assert drill.record().verdict('0') is Verdict.FAIL
    assert any(named in line and 'declared to' in line for line in drill.said)


#: Each way the worker's card is not one a start of its domain takes: what the
#: host answers, the verdict, what the refusal names, and whether binding the card is the way on.
CARD_NOT_READY: dict[str, tuple[Completed, Verdict, str, bool]] = {
    'on another driver': (done(_pci(driver='i915')), Verdict.FAIL, 'i915', True),
    'on no driver': (done(_pci(driver=None)), Verdict.FAIL, 'no driver', True),
    'at another address': (done(_pci('0000:04:00.0')), Verdict.FAIL, 'at 0000:04:00.0', False),
    'another device at its address': (done(_pci(device='4680')), Verdict.FAIL, '8086:4680', False),
    'not read': (done(exit=255, err='connection timed out'), Verdict.NO_READING, 'connection timed out', False),
    'a list that names no device': (done(), Verdict.NO_READING, 'names none', False),
}


@pytest.mark.parametrize('case', list(CARD_NOT_READY))
def test_a_card_the_workers_domain_would_not_start_with_refuses_the_rebuild_in_step_0(drill: Drill, case: str) -> None:
    answer, verdict, named, bind = CARD_NOT_READY[case]
    drill.stand.answer('lspci', reply=answer)

    assert drill.run() == cli.STOPPED

    assert drill.record().verdict('0') is verdict
    assert not any(f'Type `{steps.GO}`' in question for question in drill.person.asked)
    (said,) = [line for line in drill.said if "worker's card" in line]
    assert named in said
    assert (steps.BIND_CARD in said) is bind


def _undeclared(drill: Drill, ref: Ref, *, archiving: bool) -> None:
    drill.stores.put(ref, spec={'plugins': [{'isWALArchiver': True}]} if archiving else {})


def _declares_no_database(drill: Drill) -> None:
    """A reading that passes over the databases' type, over a cluster read the same way."""
    declared = drill.stores.declared
    drill.stores.declared = lambda checkout, base: dataclasses.replace(declared(checkout, base), databases=())
    del drill.stores.objects[DB]


#: Each way the stores come up short of what there is to carry, and one that is none.
SHORT: dict[str, tuple[Callable[[Drill], object], int]] = {
    'a claim the program does not name': (lambda drill: drill.stores.sources.remove(FILES), cli.STOPPED),
    'a claim the cluster does not back up': (lambda drill: drill.stores.objects.pop(FILES), cli.STOPPED),
    'a database the program does not name': (
        lambda drill: _undeclared(drill, Ref('wiki', DATABASE, 'db'), archiving=True),
        cli.STOPPED,
    ),
    'a database the cluster does not have': (lambda drill: drill.stores.objects.pop(DB), cli.STOPPED),
    'no database at all': (_declares_no_database, cli.STOPPED),
    "a restore drill's throwaway cluster": (
        lambda drill: _undeclared(drill, Ref('ledger', DATABASE, 'db-drill'), archiving=False),
        cli.DONE,
    ),
}


@pytest.mark.parametrize('case', list(SHORT))
def test_a_reading_that_passes_over_a_store_stops_the_rebuild_in_step_0(drill: Drill, case: str) -> None:
    change, exit_status = SHORT[case]
    _ = change(drill)

    assert drill.run('0') == exit_status


def test_an_application_stopped_as_the_run_is_killed_has_its_count_back_at_the_stand_down(drill: Drill) -> None:
    _before_the_loss(drill)

    def killed(argv: tuple[str, ...]) -> Completed:
        _ = drill.stores.scaled(argv)
        drill.stores.install()
        raise KeyboardInterrupt

    drill.stand.answer('kubectl', 'scale', reply=killed)
    _by_hand(drill, steps.STAND_DOWN, steps.STAND_DOWN)

    assert drill.run('3') == cli.STOPPED

    assert any('interrupted at stop' in line for line in drill.said)
    assert {it: drill.stores.count(it) for it in COUNTS} == COUNTS


def test_a_stand_down_cut_short_is_offered_again(drill: Drill) -> None:
    """What is given back is judged by what the record holds, and not by the parts a stand-down has dropped."""
    _by_hand(drill, 'Type `go`', '')
    _by_hand(drill, steps.STAND_DOWN, steps.STAND_DOWN)

    def killed(_: tuple[str, ...]) -> Completed:
        drill.stand.answer('gh', 'workflow', 'enable', reply=done())
        raise KeyboardInterrupt

    drill.stand.answer('gh', 'workflow', 'enable', reply=killed)

    assert drill.run('0') == cli.STOPPED

    assert len(drill.stand.ran('gh', 'workflow', 'enable', chain.WORKFLOW)) == 2
    assert not drill.record().fact(steps.DISABLED)
    assert not drill.record().fact(steps.SUSPENDED)


def test_a_step_0_run_again_gives_the_applications_back_before_it_reads_them(drill: Drill) -> None:
    """The counts survive a stand-down that did not take: the previews plan none, and the stop records them afresh."""
    _before_the_loss(drill)
    _by_hand(drill, steps.STAND_DOWN, steps.STAND_DOWN)
    drill.stand.answer('kubectl', 'scale', '--replicas=2', reply=done(exit=1, err='connection refused'))
    assert drill.run('3', require_main=_left_main_at_the_termination()) == cli.STOPPED
    assert drill.stores.count(WEB) == 0
    drill.stand.answer('kubectl', 'scale', '--replicas=2', reply=drill.stores.scaled)
    drill.person.answers.update(operator().answers)
    counts: list[int] = []
    drill.stand.answer(
        'pulumi', 'preview', '--stack', steps.APPS, reply=lambda _: counts.append(drill.stores.count(WEB)) or done()
    )

    assert drill.run('0') == cli.DONE

    assert counts == [COUNTS[WEB]]


def _asked_again(drill: Drill) -> None:
    drill.stores.objects[FILES]['spec']['trigger']['manual'] = None


def _copying(drill: Drill) -> None:
    drill.stores.objects[FILES]['status'] |= {'lastSyncStartTime': 'now', 'next': '0badc0de', 'readings left': 2}


def _pod_left(drill: Drill) -> None:
    drill.stores.put(LEDGER._replace(kind=POD), labels={'app': LEDGER.name})


def _counted_again(drill: Drill) -> None:
    """An application at its count, of which no pod runs yet."""
    drill.stores.objects[WEB]['spec']['replicas'] = COUNTS[WEB]


def _a_pod_of_none(drill: Drill) -> None:
    """A pod by hand, of no workload, on a backed claim."""
    drill.stores.put(
        Ref('web', POD, 'by-hand'),
        spec={'volumes': [{'persistentVolumeClaim': {'claimName': 'files'}}]},
        status={'phase': 'Running'},
    )


#: What says that a store may have been written, or copied, after its last copy.
NOT_THE_LAST: dict[str, Callable[[Drill], None]] = {
    'an application that is back': _counted_again,
    'a pod of one that is stopped': _pod_left,
    'a pod of no workload on a claim': _a_pod_of_none,
    'a claim back on its schedule': _asked_again,
    'a claim that is being copied': _copying,
}


@pytest.mark.parametrize('case', list(NOT_THE_LAST))
def test_nothing_is_terminated_over_copies_that_may_not_be_the_last_and_the_next_run_takes_them_again(
    drill: Drill, case: str
) -> None:
    _before_the_loss(drill)
    assert drill.run('3', require_main=_left_main_at_the_termination()) == cli.STOPPED
    NOT_THE_LAST[case](drill)

    assert drill.run() == cli.STOPPED

    assert not _terminated(drill)
    assert drill.record().verdict('3') is Verdict.FAIL
    copies = len(drill.stores.writing['web/files'])

    _ = drill.run()

    assert _terminated(drill)
    assert len(drill.stores.writing['web/files']) == copies + 1


def _left_main_at_the_termination() -> Callable[[Path], None]:
    """A working copy that leaves `main` between the step's start and its termination."""
    checks = itertools.count()

    def moved(_: Path) -> None:
        if next(checks):
            raise manual_run.CheckRefused("the forge's main moved")

    return moved


def _changed_by_somebody(drill: Drill) -> None:
    drill.state.resources = drill.state.resources[1:]


def test_a_run_stood_down_after_steps_1_and_2_leaves_the_state_as_it_found_it_and_starts_over(drill: Drill) -> None:
    _before_the_loss(drill)
    kept = drill.checkout / steps.STATE_KEPT
    assert kept.stat().st_mode & 0o777 == 0o600
    assert SECRET not in kept.read_text()
    drill.stores.fails.add('web/files')
    _by_hand(drill, steps.STAND_DOWN, steps.STAND_DOWN)

    assert drill.run('3') == cli.STOPPED

    assert drill.state.resources == _resources()
    assert not kept.exists()
    calls = [call.argv for call in drill.stand.calls]
    (imported,) = [index for index, argv in enumerate(calls) if 'import' in argv]
    assert not any('enable' in argv for argv in calls[:imported])
    assert any('enable' in argv for argv in calls[imported:])
    drill.stores.fails.clear()
    drill.person.answers.update(operator().answers)
    assert drill.run('0') == cli.DONE


def _day_1_urns(drill: Drill) -> list[str]:
    return scope.DAY1.of([each['urn'] for each in drill.state.resources])


def test_step_1_takes_the_day_1_chain_out_of_state_in_one_command_and_nothing_else(drill: Drill) -> None:
    assert drill.run('0') == cli.DONE
    chain_, before = _day_1_urns(drill), list(drill.state.resources)

    assert drill.run('1') == cli.DONE

    (command,) = drill.stand.ran('pulumi', 'state')
    assert command.argv == ('pulumi', 'state', 'delete', *chain_, '--yes', '--stack', steps.PHYSICAL)
    assert drill.stand.ran('pulumi', 'destroy') == []
    assert len(chain_) == scope.DAY1.count
    assert drill.state.resources == [each for each in before if each['urn'] not in chain_]


def _refuses(argv: tuple[str, ...]) -> Completed:
    del argv
    return done(exit=255, err="error: it can't be safely deleted because the following resources depend on it")


def _interrupted(argv: tuple[str, ...]) -> Completed:
    del argv
    raise KeyboardInterrupt


def _stopped_at_the_command(drill: Drill, step: str, reply: Reply) -> None:
    """The steps ahead of `step` passed, and `step` stopped at its command, which ends as `reply` has it and is itself again after."""
    command, itself = {
        '1': (('pulumi', 'state', 'delete'), drill.state.deleted),
        '2': (('pulumi', 'state', 'unprotect'), drill.state.unprotected),
    }[step]
    for key in ('0', '1')[: int(step)]:
        assert drill.run(key) == cli.DONE
    drill.stand.answer(*command, reply=reply)
    assert drill.run(step) == cli.STOPPED
    drill.stand.answer(*command, reply=itself)


def test_a_delete_pulumi_refuses_leaves_nothing_to_put_back(drill: Drill) -> None:
    """A change that lands beside the refused command is not the run's either: the chain stands."""

    def refused(argv: tuple[str, ...]) -> Completed:
        _changed_by_somebody(drill)
        return _refuses(argv)

    _by_hand(drill, steps.STAND_DOWN, steps.STAND_DOWN)

    _stopped_at_the_command(drill, '1', refused)

    assert drill.state.resources == _resources()[1:]
    (question,) = [each for each in drill.person.asked if steps.STAND_DOWN in each]
    assert 'the day-1 chain' not in question
    assert drill.stand.ran('pulumi', 'stack', 'import') == []
    assert drill.stand.ran('gh', 'workflow', 'enable', chain.WORKFLOW)


def _killed_at(drill: Drill, step: str, *, took: bool) -> None:
    """The drill ended at the command of `step`, behind its edit of the state or ahead of it."""

    def killed(argv: tuple[str, ...]) -> Completed:
        if took:
            _ = (drill.state.deleted if step == '1' else drill.state.unprotected)(argv)
        return _interrupted(argv)

    _stopped_at_the_command(drill, step, killed)


@pytest.mark.parametrize('named', [False, True], ids=['resumed', 'by name'])
@pytest.mark.parametrize('took', [True, False], ids=['behind its edit', 'ahead of it'])
@pytest.mark.parametrize('step', ['1', '2'])
def test_a_step_killed_at_its_change_of_the_state_goes_on(drill: Drill, step: str, took: bool, named: bool) -> None:
    _killed_at(drill, step, took=took)

    _ = drill.run(step if named else None)

    assert drill.record().verdict(step) is Verdict.PASS
    if step == '1' and named:
        assert drill.run('2') == cli.DONE


def _behind_main(_: Path) -> None:
    raise manual_run.CheckRefused("the forge's main moved")


@pytest.mark.parametrize('took', [True, False], ids=['behind its edit', 'ahead of it'])
@pytest.mark.parametrize('step', ['1', '2'])
def test_a_step_killed_at_its_change_of_the_state_is_stood_down(drill: Drill, step: str, took: bool) -> None:
    _killed_at(drill, step, took=took)
    _by_hand(drill, steps.STAND_DOWN, steps.STAND_DOWN)

    assert drill.run(require_main=_behind_main) == cli.REFUSED

    assert drill.state.resources == _resources()
    assert drill.stand.ran('gh', 'workflow', 'enable', chain.WORKFLOW)


@pytest.mark.parametrize('order', ['changed, stood down', 'changed, resumed', 'resumed, changed'])
@pytest.mark.parametrize('took', [True, False], ids=['behind its edit', 'ahead of it'])
@pytest.mark.parametrize('step', ['1', '2'])
def test_what_somebody_else_changed_behind_a_kill_is_never_taken_back(
    drill: Drill, step: str, took: bool, order: str
) -> None:
    """Whether the drill's command made the edit of the step, or somebody else did after the kill, beside another change."""
    _killed_at(drill, step, took=took)
    if order == 'resumed, changed':
        for key in ('1', '2')[int(step) - 1 :]:
            assert drill.run(key) == cli.DONE
        drill.stores.fails.add('web/files')
    elif not took:
        edit = drill.state.deleted if step == '1' else drill.state.unprotected
        _ = edit(tuple(_day_1_urns(drill) if step == '1' else (SYSTEM_DISK_URN, POOL_DISK_URN)))
    _changed_by_somebody(drill)
    changed = list(drill.state.resources)
    _by_hand(drill, steps.STAND_DOWN, steps.STAND_DOWN)

    _ = drill.run(require_main=_behind_main if order == 'changed, stood down' else lambda _: None)

    assert not _terminated(drill)
    assert drill.state.resources == changed
    assert drill.stand.ran('pulumi', 'stack', 'import') == []
    assert drill.stand.ran('gh', 'workflow', 'enable') == []
    assert any('stays disabled' in line and str(steps.STATE_KEPT) in line for line in drill.said)


@pytest.mark.parametrize('step', ['1', '2'])
def test_a_change_that_lands_beside_the_command_stops_the_step_that_ran_it(drill: Drill, step: str) -> None:
    """It is found right behind the command, and not first at the stop of step 3."""
    itself = drill.state.deleted if step == '1' else drill.state.unprotected

    def beside(argv: tuple[str, ...]) -> Completed:
        ran = itself(argv)
        _changed_by_somebody(drill)
        return ran

    _by_hand(drill, steps.STAND_DOWN, steps.STAND_DOWN)

    _stopped_at_the_command(drill, step, beside)

    assert drill.stand.ran('pulumi', 'stack', 'import') == []


@pytest.mark.parametrize('resumed', [True, False], ids=['resumed first', 'stood down at once'])
def test_a_chain_that_is_partly_back_behind_a_kill_leaves_the_deploy_disabled(drill: Drill, resumed: bool) -> None:
    """Somebody's `up` makes the applies again and fails at the `Bootstrap`, so the next one would fail as well."""
    chain_ = _day_1_urns(drill)
    _killed_at(drill, '1', took=True)
    drill.state.resources += [each for each in _resources() if each['urn'] in chain_[:4]]
    partly = list(drill.state.resources)
    _by_hand(drill, steps.STAND_DOWN, steps.STAND_DOWN)

    _ = drill.run(require_main=(lambda _: None) if resumed else _behind_main)

    assert drill.state.resources == partly
    assert drill.stand.ran('gh', 'workflow', 'enable') == []
    assert any('stays disabled' in line and str(steps.STATE_KEPT) in line for line in drill.said)


def test_a_state_with_an_operation_pending_is_refused_ahead_of_the_delete(drill: Drill) -> None:
    """A killed deploy leaves one, which step 0's preview passes over and an import would drop."""
    assert drill.run('0') == cli.DONE
    pending = {'resource': _resource(IN_SCOPE_URN), 'type': 'creating'}
    held = json.dumps({'deployment': {'resources': drill.state.resources, 'pending_operations': [pending]}})
    drill.stand.answer('pulumi', 'stack', 'export', reply=done(held))

    assert drill.run('1') == cli.STOPPED

    assert any('framework/ci.md §3.3' in line for line in drill.said)
    assert drill.stand.ran('pulumi', 'state') == []
    assert not (drill.checkout / steps.STATE_KEPT).exists()


@pytest.mark.parametrize('flags', [(), ('--show-secrets',)], ids=['protected', 'outside'])
def test_a_state_that_does_not_answer_at_step_1_is_no_reading_and_not_a_change(
    drill: Drill, flags: tuple[str, ...]
) -> None:
    """A stand-down would give up the opening and the first copies over one read that failed."""
    assert drill.run('0') == cli.DONE
    answers = itertools.count()

    def export(argv: tuple[str, ...]) -> Completed:
        # The step reads the state itself ahead of its baselines.
        whole = ('--show-secrets' in argv) != bool(flags) or (bool(flags) and next(answers) == 0)
        return drill.state.exported(argv) if whole else _no_answer(argv)

    drill.stand.answer('pulumi', 'stack', 'export', reply=export)

    assert drill.run('1') == cli.STOPPED

    assert drill.record().verdict('1') is Verdict.NO_READING
    assert not any(steps.BACK_TO_THE_BASELINES in line for line in drill.said)


@pytest.mark.parametrize('reply', [_refuses, _interrupted])
@pytest.mark.parametrize('step', [None, '1'])
def test_a_state_changed_ahead_of_the_delete_leads_back_to_step_0(drill: Drill, reply: Reply, step: str | None) -> None:
    """Past the loss nothing takes the baselines again, which step 6 holds the state to."""
    _stopped_at_the_command(drill, '1', reply)
    _changed_by_somebody(drill)
    changed = list(drill.state.resources)
    _by_hand(drill, steps.STAND_DOWN, steps.STAND_DOWN)

    assert drill.run(step) == cli.STOPPED

    assert any(steps.BACK_TO_THE_BASELINES in line for line in drill.said)
    assert len(drill.stand.ran('pulumi', 'state', 'delete')) == 1
    assert drill.state.resources == changed
    assert drill.stand.ran('pulumi', 'stack', 'import') == []
    assert drill.stand.ran('gh', 'workflow', 'enable', chain.WORKFLOW)
    assert drill.record().passed_parts('0') == ()


def _rewrote_the_dynamic_provider(drill: Drill) -> None:
    """What an `up` of another commit writes even where it changes no resource: `outside` leaves this one out."""
    (provider,) = [each for each in drill.state.resources if each['urn'] == DYNAMIC_PROVIDER_URN]
    provider['inputs'] = {'config': 'another commit'}


def _moved_a_dependency(drill: Drill) -> None:
    drill.state.resources[0]['dependencies'] = [VIP_OCID]


@pytest.mark.parametrize('change', [_changed_by_somebody, _rewrote_the_dynamic_provider, _moved_a_dependency])
def test_a_state_somebody_else_has_changed_is_not_taken_back(drill: Drill, change: Callable[[Drill], None]) -> None:
    _before_the_loss(drill)
    change(drill)
    left = list(drill.state.resources)
    drill.stores.fails.add('web/files')
    _by_hand(drill, steps.STAND_DOWN, steps.STAND_DOWN)

    assert drill.run('3') == cli.STOPPED

    assert drill.state.resources == left
    assert drill.stand.ran('gh', 'workflow', 'enable') == []
    assert any('stays disabled' in line and str(steps.STATE_KEPT) in line for line in drill.said)
    assert (drill.checkout / steps.STATE_KEPT).exists()


def test_step_2_is_refused_over_a_state_somebody_else_has_changed(drill: Drill) -> None:
    """The state it left would read as the drill's own, and a stand-down would take the change back."""
    for key in ('0', '1'):
        assert drill.run(key) == cli.DONE
    _changed_by_somebody(drill)

    assert drill.run('2') == cli.STOPPED

    assert drill.stand.ran('pulumi', 'state', 'unprotect') == []


@pytest.mark.parametrize('stopped', [False, True], ids=['ahead of the stop', 'behind the last copies'])
def test_no_instance_is_terminated_over_a_state_somebody_has_changed_since_step_2(drill: Drill, stopped: bool) -> None:
    _before_the_loss(drill)
    _by_hand(drill, steps.STAND_DOWN, steps.STAND_DOWN)
    # Step 3 checks `main` as it starts, and again ahead of the termination.
    changes = iter([False, True] if stopped else [True])

    def beside(_: Path) -> None:
        if next(changes):
            _changed_by_somebody(drill)

    assert drill.run('3', require_main=beside) == cli.STOPPED

    assert not _terminated(drill)
    # Down and back at the stand-down, or never touched.
    assert bool(drill.stand.ran('kubectl', 'scale')) is stopped
    assert drill.stores.objects[WEB]['spec']['replicas'] == COUNTS[WEB]


def _ask_to_terminate(drill: Drill, *, ended: int, state: str = 'TERMINATED') -> None:
    """Steps 0 to 3 up to a `terminate` that fails with `ended` of the instances in `state`."""
    _before_the_loss(drill)

    def refused(argv: tuple[str, ...]) -> Completed:
        del argv
        drill.cloud.states |= dict.fromkeys(tuple(drill.cloud.states)[:ended], state)
        return done(exit=1, err='HTTP 500')

    drill.stand.answer('credentials', 'derived', 'oci-physical', 'terminate', reply=refused)
    assert drill.run('3') == cli.STOPPED
    drill.cloud.install(drill.stand)


def _cluster_away(drill: Drill) -> None:
    drill.stand.answer('kubectl', reply=done(exit=1, err='connection refused'))


def test_a_terminate_that_ended_nothing_is_offered_the_stand_down(drill: Drill) -> None:
    _ask_to_terminate(drill, ended=0)

    assert _offered(drill)


@pytest.mark.parametrize('step', [None, '3'])
def test_a_cluster_that_does_not_answer_is_not_gone_while_its_instances_run(drill: Drill, step: str | None) -> None:
    _ask_to_terminate(drill, ended=0)
    asked = len(drill.stand.ran('credentials', 'derived', 'oci-physical', 'terminate'))
    drill.stores.start(WEB)
    _cluster_away(drill)

    assert drill.run(step) == cli.STOPPED

    assert len(drill.stand.ran('credentials', 'derived', 'oci-physical', 'terminate')) == asked
    assert drill.record().verdict('3') is Verdict.NO_READING


@pytest.mark.parametrize('step', [None, '3'])
@pytest.mark.parametrize('state', ['TERMINATED', 'TERMINATING'])
def test_once_an_instance_has_ended_the_copies_stand_and_the_rest_are_terminated(
    drill: Drill, step: str | None, state: str
) -> None:
    _ask_to_terminate(drill, ended=1, state=state)
    assert not _offered(drill)
    copies, taken = _last_copies(drill), len(drill.stores.writing['web/files'])

    assert drill.run(step) in (cli.DONE, cli.STOPPED)

    assert drill.record().verdict('3') is Verdict.PASS
    assert set(drill.cloud.states.values()) == {'TERMINATED'}
    assert _last_copies(drill) == copies
    assert len(drill.stores.writing['web/files']) == taken


def test_a_state_changed_once_an_instance_has_ended_holds_the_rest_up_no_longer(drill: Drill) -> None:
    _ask_to_terminate(drill, ended=1)
    _changed_by_somebody(drill)

    _ = drill.run('3')

    assert set(drill.cloud.states.values()) == {'TERMINATED'}


def test_a_step_that_has_passed_is_not_run_over_once_an_instance_has_ended(drill: Drill) -> None:
    """Step 1 run over drops its pass first, and with that gone no later step runs."""
    _ask_to_terminate(drill, ended=1)

    assert drill.run('1') == cli.REFUSED

    assert drill.record().verdict('1') is Verdict.PASS


def test_an_application_that_runs_once_an_instance_has_ended_stops_the_termination_and_keeps_the_copies(
    drill: Drill,
) -> None:
    _ask_to_terminate(drill, ended=1)
    copies = _last_copies(drill)
    drill.stores.start(WEB)

    assert drill.run() == cli.STOPPED

    assert list(drill.cloud.states.values()).count('TERMINATED') == 1
    assert any('kubectl scale' in line and str(WEB) in line for line in drill.said)
    assert _last_copies(drill) == copies
    assert not _offered(drill)


@pytest.mark.parametrize('state', ['TERMINATED', 'TERMINATING'])
def test_without_a_quorum_the_rest_are_terminated_over_a_cluster_that_does_not_answer(drill: Drill, state: str) -> None:
    _ask_to_terminate(drill, ended=2, state=state)
    _cluster_away(drill)

    assert drill.run('3') == cli.DONE

    assert set(drill.cloud.states.values()) == {'TERMINATED'}


def test_a_cloud_that_does_not_answer_for_every_instance_terminates_nothing(drill: Drill) -> None:
    _ask_to_terminate(drill, ended=0)
    drill.person.asked.clear()
    asked = len(drill.stand.ran('credentials', 'derived', 'oci-physical', 'terminate'))
    answer = oci_recovery.Reading('instance', f'ocid1.instance.{INSTANCES[0]}', INSTANCES[0], 'TERMINATED')
    drill.stand.answer('credentials', 'derived', 'oci-physical', 'read', reply=done(answer.line()))

    assert drill.run('3') == cli.STOPPED

    assert drill.record().verdict('3') is Verdict.NO_READING
    assert len(drill.stand.ran('credentials', 'derived', 'oci-physical', 'terminate')) == asked
    assert not _offered(drill)
    assert any('nothing is offered back' in line for line in drill.said)


@pytest.mark.parametrize('ended', [1, 2])
def test_an_instance_that_ended_ahead_of_the_last_copies_stops_the_step_and_leaves_the_stand_down(
    drill: Drill, ended: int
) -> None:
    """A node lost on its own while the run stood between steps: no copy can be taken of a claim that was on it."""
    _before_the_loss(drill)
    _ = drill.cloud.terminated(tuple(drill.cloud.states)[:ended])

    assert drill.run('3') == cli.STOPPED

    assert drill.stand.ran('kubectl', 'scale') == []
    assert drill.stand.ran('credentials', 'derived', 'oci-physical', 'terminate') == []
    assert _offered(drill)


def test_a_resume_refused_from_behind_main_offers_the_stand_down(drill: Drill) -> None:
    _before_the_loss(drill)
    assert drill.run('3', require_main=_left_main_at_the_termination()) == cli.STOPPED
    _by_hand(drill, steps.STAND_DOWN, steps.STAND_DOWN)

    def moved(_: Path) -> None:
        raise manual_run.CheckRefused("the forge's main moved")

    assert drill.run(require_main=moved) == cli.REFUSED

    assert {it: drill.stores.count(it) for it in COUNTS} == COUNTS
    assert not drill.record().fact(steps.DISABLED)


# --------------------------------------------------------------------------
# The run after an actual loss.
# --------------------------------------------------------------------------

#: What reads the cluster: every read of it a step makes starts one of them.
CLUSTER_TOOLS = ('kubectl', 'kubeseal', 'talosctl', 'make-again')


def _lose(drill: Drill, *states: str) -> None:
    """The control planes lost ahead of any run, each instance in the state `states` gives, and the cluster silent."""
    drill.cloud.states = dict(zip(drill.cloud.states, states or ['TERMINATED'] * len(INSTANCES), strict=True))
    _cluster_away(drill)
    for tool in CLUSTER_TOOLS:
        drill.stand.answer(tool, reply=_no_answer)


def _after_a_loss(drill: Drill, *passed: str) -> None:
    """The record of a run after a loss, with the steps `passed` behind it."""
    kept = drill.record()
    _ = kept.begin(RunMode.LOSS)
    kept.save()
    drill.passed(*passed)


def _baselines_of_a_loss(drill: Drill) -> None:
    """The baselines as step 0 of such a run records them, of an estate whose state nothing has moved since."""
    _whole_baselines(drill)
    for kind in (readings.METRICS, readings.ids_kind(VOLUME)):
        drill.kept(kind, NotTaken('lost with the cluster'))


@pytest.mark.parametrize(
    'states',
    [('TERMINATED',) * 3, ('absent',) * 3, ('TERMINATED', 'absent', 'TERMINATED')],
    ids=['terminated', 'gone', 'some of each'],
)
def test_a_cluster_that_is_lost_is_admitted_and_nothing_of_it_is_read(drill: Drill, states: tuple[str, ...]) -> None:
    _lose(drill, *states)

    assert drill.run('0', loss=True) == cli.DONE

    assert [drill.stand.ran(tool) for tool in CLUSTER_TOOLS] == [[]] * len(CLUSTER_TOOLS)
    assert [call.argv[-1] for call in drill.stand.ran('pulumi', 'preview')] == [steps.DNS]
    assert [f'Type `{steps.GO}`' in question for question in drill.person.asked] == [True]
    # What the run would bring back unread is named with the word, and kept for the close.
    assert any('declares each store to start from' in each for each in _unjudged(drill))


@pytest.mark.parametrize('loss', [False, True], ids=['a deliberate run', 'after a loss'])
def test_step_0_leaves_this_workstation_the_files_that_open_the_cluster_now(drill: Drill, loss: bool) -> None:
    home = drill.checkout / 'home'
    home.mkdir(exist_ok=True)
    _ = (home / 'talosconfig').write_text('of the cluster before this one')
    if loss:
        _lose(drill)

    assert drill.run('0', loss=loss) == cli.DONE

    for name in ('kubeconfig', 'talosconfig'):
        assert SECRET in (home / name).read_text()
        assert (home / name).stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize('loss', [False, True], ids=['a deliberate run', 'after a loss'])
def test_pulumis_unknown_marker_is_written_over_no_client_file(drill: Drill, loss: bool) -> None:
    outputs = conventions.PHYSICAL_OUTPUTS
    drill.stand.answer(
        'pulumi', 'stack', 'output', outputs.kubeconfig, '--show-secrets', reply=done(f'{rpc.UNKNOWN}\n')
    )
    home = drill.checkout / 'home'
    home.mkdir(exist_ok=True)
    for name in ('kubeconfig', 'talosconfig'):
        _ = (home / name).write_text('held')
    if loss:
        _lose(drill)

    # After a loss nothing ahead of step 5 could write the output, so a refusal would have no way on.
    assert drill.run('0', loss=loss) == (cli.DONE if loss else cli.STOPPED)

    assert (home / 'kubeconfig').read_text() == 'held'
    assert (SECRET in (home / 'talosconfig').read_text()) is loss
    assert any('ci-stack physical up' in line for line in drill.said) is not loss


def _unjudged(drill: Drill) -> list[str]:
    return cast('list[str]', drill.record().fact(steps.NOT_JUDGED) or [])


def _volume_away(drill: Drill) -> None:
    drill.cloud.volume = 'absent'


def _cloud_silent(drill: Drill) -> None:
    drill.stand.answer('credentials', 'derived', 'oci-physical', 'read', reply=_no_answer)


def _another_instance(drill: Drill) -> None:
    """An instance the state records beside the control planes, which runs."""
    beside = {'urn': f'{IN_SCOPE_URN}-beside', 'type': steps.INSTANCE, 'id': 'ocid1.instance.beside'}
    drill.state.resources.append(beside | {'outputs': {'displayName': 'beside'}})
    drill.cloud.states['ocid1.instance.beside'] = 'RUNNING'


def _address_assigned(drill: Drill) -> None:
    drill.cloud.vip_assigned = 'ocid1.privateip.unknown-to-the-state'


def _volume_attached(drill: Drill) -> None:
    drill.cloud.volume_attached = 'ocid1.instance.unknown-to-the-state'


def _volume_ended(drill: Drill) -> None:
    drill.cloud.volume = 'TERMINATED'


#: What the loss leaves, held by an instance the state does not name, or gone as well.
NOT_LEFT = [_address_assigned, _volume_attached, _volume_ended]


def _out_of_state(*names: str) -> Callable[[Drill], None]:
    """The instances `names` in the state no more, as after a refresh that read them gone."""
    gone = {f'ocid1.instance.{name}' for name in names}

    def change(drill: Drill) -> None:
        drill.state.resources = [each for each in drill.state.resources if each.get('id') not in gone]

    return change


#: Each reading that is no loss: what OCI answers for the instances, what else is so, how the step ends, and the
#: runbook it is sent to.
NO_LOSS: dict[str, tuple[tuple[str, ...], Callable[[Drill], None] | None, Verdict, str | None]] = {
    'every instance runs': (('RUNNING',) * 3, None, Verdict.FAIL, '§3.7'),
    'one is lost': (('RUNNING', 'TERMINATED', 'RUNNING'), None, Verdict.FAIL, '§3.1'),
    'two are lost': (('absent', 'TERMINATED', 'RUNNING'), None, Verdict.FAIL, '§3.6'),
    'one is stopped': (('TERMINATED', 'STOPPED', 'TERMINATED'), None, Verdict.FAIL, '§3.4'),
    'a state nobody names': (('TERMINATED', 'TERMINATED', 'MOVING'), None, Verdict.FAIL, '§3.6'),
    'one is still ending': (('TERMINATED', 'TERMINATING', 'TERMINATED'), None, Verdict.NO_READING, None),
    'one beside them runs': (('TERMINATED',) * 3, _another_instance, Verdict.FAIL, None),
    'OCI does not answer': (('TERMINATED',) * 3, _cloud_silent, Verdict.NO_READING, None),
    'OCI answers as to a key that may read nothing': (('absent',) * 3, _volume_away, Verdict.NO_READING, None),
    'an instance the state does not name holds the address': (
        ('TERMINATED',) * 3,
        _address_assigned,
        Verdict.FAIL,
        None,
    ),
    'an instance the state does not name holds the node volume': (
        ('absent',) * 3,
        _volume_attached,
        Verdict.FAIL,
        None,
    ),
    'the node volume has ended too': (('TERMINATED',) * 3, _volume_ended, Verdict.FAIL, None),
    'two run, and the state records the third no longer': (
        ('TERMINATED', 'RUNNING', 'RUNNING'),
        _out_of_state(INSTANCES[0]),
        Verdict.FAIL,
        '§3.1',
    ),
    'one runs, and the state records no other': (
        ('TERMINATED', 'TERMINATED', 'RUNNING'),
        _out_of_state(*INSTANCES[:2]),
        Verdict.FAIL,
        '§3.6',
    ),
    'one runs of the two the state records': (
        ('TERMINATED', 'RUNNING', 'TERMINATED'),
        _out_of_state(INSTANCES[0]),
        Verdict.FAIL,
        '§3.6',
    ),
    'the state records one no longer': (('TERMINATED',) * 3, _out_of_state(INSTANCES[0]), Verdict.NO_READING, '§3.7'),
}


@pytest.mark.parametrize('case', list(NO_LOSS))
def test_a_cluster_that_is_not_read_as_lost_is_refused_with_nothing_changed(drill: Drill, case: str) -> None:
    states, change, verdict, runbook = NO_LOSS[case]
    _lose(drill, *states)
    if change is not None:
        change(drill)

    assert drill.run(loss=True) == cli.STOPPED

    assert drill.record().verdict('0') is verdict
    assert set(drill.record().passed_parts('0')) <= {'loss'}
    assert {call.argv[0] for call in drill.stand.calls} <= {'pulumi', 'credentials'}
    assert {call.argv[1:3] for call in drill.stand.ran('pulumi')} == {('stack', 'export')}
    assert not _terminated(drill)
    assert drill.person.asked == []
    # What this run has not read may run, so it hands out nothing that ends an instance or makes one.
    assert not any('terminate`' in line or 'physical up' in line for line in drill.said)
    # The state from before is offered only where nothing that is read runs.
    assert any(steps.STATE_KEPT.name in line for line in drill.said) is (case == 'the state records one no longer')
    assert runbook is None or any(f'operations.md {runbook}' in line or f'or {runbook}' in line for line in drill.said)


def test_an_instance_that_runs_by_the_go_refuses_it(drill: Drill) -> None:
    """The part that admitted the run may have passed hours before."""
    _after_a_loss(drill)
    _baselines_of_a_loss(drill)
    _up_to_the_go(drill)
    _lose(drill, 'TERMINATED', 'RUNNING', 'TERMINATED')

    assert drill.run() == cli.STOPPED

    assert drill.record().verdict('0') is Verdict.FAIL
    assert not any(f'Type `{steps.GO}`' in question for question in drill.person.asked)


@pytest.mark.parametrize('case', [case for case in NOT_WHOLE if case.split(':')[0] not in ('ids', 'metrics')])
def test_the_go_after_a_loss_is_refused_over_each_baseline_that_outlives_the_cluster(drill: Drill, case: str) -> None:
    _lose(drill)
    if case.startswith('protected'):
        # The instances are read off the same export, so what protects them is what is gone from it.
        drill.state.resources = [each | {'protect': False} for each in drill.state.resources]
    else:
        needle, reply = NOT_WHOLE[case]
        drill.stand.answer(*needle, reply=reply)

    assert drill.run('0', loss=True) == cli.STOPPED

    assert drill.record().verdict('0') is Verdict.NO_READING
    assert not any(f'Type `{steps.GO}`' in question for question in drill.person.asked)


@pytest.mark.parametrize(
    ('loss', 'reading'),
    [(True, NoReading('the cluster did not answer')), (False, NotTaken('nobody took it'))],
    ids=['a failed read after a loss', 'a baseline not taken in a deliberate run'],
)
def test_a_reading_that_failed_and_one_not_taken_never_stand_in_for_each_other(
    drill: Drill, loss: bool, reading: object
) -> None:
    if loss:
        _lose(drill)
    assert drill.run('0', loss=loss) == cli.DONE
    drill.person.asked.clear()
    drill.record().forget('0')
    _up_to_the_go(drill)
    drill.kept(readings.METRICS, reading)

    assert drill.run() == cli.STOPPED

    assert drill.record().verdict('0') is Verdict.NO_READING
    assert not any(f'Type `{steps.GO}`' in question for question in drill.person.asked)


def test_a_run_after_a_loss_is_one_by_its_record_whatever_the_later_runs_are_given(drill: Drill) -> None:
    _lose(drill)
    assert drill.run('0', loss=True) == cli.DONE
    # A day and more later, with no capacity to be read: neither the word nor a reading licenses anything here.
    drill.now = NOW + 2 * steps.WORD_LASTS
    drill.cloud.refuses_the_report()

    assert drill.run('1') == cli.DONE
    assert drill.run('2', loss=True) == cli.DONE
    _ = drill.run()

    assert drill.record().verdict('3') is Verdict.PASS
    assert len(drill.person.asked) == 1
    assert [drill.stand.ran(tool) for tool in CLUSTER_TOOLS] == [[]] * len(CLUSTER_TOOLS)
    assert not _terminated(drill)
    assert drill.recorders == [], 'a recorder was started with no control plane to read'


@pytest.mark.parametrize('names_its_mode', [True, False])
def test_the_record_of_a_deliberate_run_is_not_gone_on_with_after_a_loss(drill: Drill, names_its_mode: bool) -> None:
    assert drill.run('0') == cli.DONE
    if not names_its_mode:
        kept = drill.record()
        del kept.data['mode']
        kept.save()
    _lose(drill)
    before, ran = (drill.directory / record.RUN).read_text(), len(drill.stand.calls)

    assert drill.run(loss=True) == cli.REFUSED

    assert _offered(drill)
    assert len(drill.stand.calls) == ran
    assert (drill.directory / record.RUN).read_text() == before


def _flagged(drill: Drill) -> list[str]:
    """What `--loss` says over the record of a deliberate run, which it goes on with in nothing."""
    drill.said.clear()
    drill.person.asked.clear()
    states, ran = dict(drill.cloud.states), len(drill.stand.calls)
    assert drill.run(loss=True) == cli.REFUSED
    assert not any(line.startswith('-- ') for line in drill.said), 'a part of the deliberate run was taken'
    assert drill.cloud.states == states
    assert not any('terminate' in call.argv for call in drill.stand.calls[ran:])
    # No text names a plain run without what it does to a cluster that runs.
    assert not any(
        'drill rebuild`' in line and 'ENDS EVERY INSTANCE' not in line for line in [*drill.said, *drill.person.asked]
    )
    return [line for line in drill.said if not line.startswith('running: ')]


def test_the_flag_over_a_deliberate_run_offers_all_it_holds_back(drill: Drill) -> None:
    assert drill.run('0') == cli.DONE
    held = steps.held_by(drill.record())
    assert len(held) == 3, 'the workflows, the schedules of the metrics stores and those of the claims'

    said = _flagged(drill)

    (question,) = drill.person.asked
    assert all(each in question and each in said[-1] for each in held)

    _by_hand(drill, steps.STAND_DOWN, steps.STAND_DOWN)
    _ = _flagged(drill)

    assert steps.held_by(drill.record()) == []


def test_the_flag_over_a_deliberate_run_with_its_last_copies_stands_it_down_while_every_instance_runs(
    drill: Drill,
) -> None:
    """Days after the word, which nothing asks for again once the applications have stopped."""
    _ask_to_terminate(drill, ended=0)
    drill.now = NOW + 9 * steps.WORD_LASTS

    said = _flagged(drill)

    assert _offered(drill)
    assert 'ENDS EVERY INSTANCE' in said[-1]
    assert not any('rm -r' in line for line in said)

    _by_hand(drill, steps.STAND_DOWN, steps.STAND_DOWN)
    _ = _flagged(drill)

    assert {it: drill.stores.count(it) for it in COUNTS} == COUNTS
    assert drill.state.resources == _resources()
    assert set(drill.cloud.states.values()) == {'RUNNING'}


@pytest.mark.parametrize('silent', [False, True], ids=['one has ended', 'the cloud does not answer'])
def test_the_flag_over_a_deliberate_run_offers_nothing_back_once_the_copies_may_be_all_there_is(
    drill: Drill, silent: bool
) -> None:
    _ask_to_terminate(drill, ended=0 if silent else 1)
    if silent:
        _cloud_silent(drill)

    said = _flagged(drill)

    assert not _offered(drill)
    assert not any('rm -r' in line for line in said)
    # The state from before is no way back once an instance has ended, so it is not named as one.
    assert not any(str(steps.STATE_KEPT) in line for line in said)


def test_the_flag_over_a_deliberate_run_that_changed_the_state_keeps_its_record(drill: Drill) -> None:
    _before_the_loss(drill)

    said = _flagged(drill)

    # The deletion would take the one copy of the state with it.
    assert str(steps.STATE_KEPT) in said[-1]
    assert not any('rm -r' in line for line in said)


def test_the_flag_over_a_deliberate_run_that_rebuilds_offers_nothing_of_the_cluster_it_ended(drill: Drill) -> None:
    drill.passed('0', '1', '2', '3', '4')
    for fact in (steps.SUSPENDED, steps.STATE_CHANGED):
        drill.record().keep_fact(fact, True)
    drill.record().keep_fact(steps.LAST_COPIES, LAST)
    drill.record().keep_fact(steps.SCOPE_CHECKS, [['urn:a-plan-that-was-refused'], []])

    assert drill.run(loss=True) == cli.REFUSED

    assert drill.person.asked == []
    assert drill.stand.calls == []
    assert 'rm -r' in drill.said[-1]


def _types_nothing(_: str) -> str:
    return ''


def test_the_flag_on_the_command_line_is_what_the_run_goes_by(
    drill: Drill, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert drill.run('0') == cli.DONE
    before = (drill.directory / record.RUN).read_text()
    monkeypatch.setattr(workstation, 'repo_root', lambda: drill.checkout)
    monkeypatch.setattr('builtins.input', _types_nothing)

    assert cli.main(['rebuild', '--loss']) == cli.REFUSED

    # The deliberate run goes on at its step 1, which the flag does not reach.
    assert steps.STEPS[1].title not in capsys.readouterr().out
    assert (drill.directory / record.RUN).read_text() == before


def test_a_stop_of_the_opening_after_a_loss_enables_the_workflows_and_reaches_for_no_cluster(drill: Drill) -> None:
    _lose(drill)
    drill.stand.answer('pulumi', 'preview', reply=done(exit=1, err='1 change planned'))
    _by_hand(drill, steps.STAND_DOWN, steps.STAND_DOWN)

    assert drill.run(loss=True) == cli.STOPPED

    assert _offered(drill)
    assert {call.argv[3] for call in drill.stand.ran('gh', 'workflow', 'enable')} == set(steps.FROZEN_WORKFLOWS)
    assert drill.stand.ran('kubectl') == []
    assert not any('still frozen' in line for line in drill.said)
    # What is run next starts over, and is still the run after a loss.
    drill.stand.answer('pulumi', 'preview', reply=done())
    assert drill.run('0') == cli.DONE
    assert drill.stand.ran('kubectl') == []


def test_a_card_on_another_driver_stops_a_run_after_a_loss_ahead_of_its_word(drill: Drill) -> None:
    _lose(drill)
    drill.stand.answer('lspci', reply=done(_pci(driver='i915')))

    assert drill.run(loss=True) == cli.STOPPED

    assert drill.record().verdict('0') is Verdict.FAIL
    assert not any(f'Type `{steps.GO}`' in question for question in drill.person.asked)


def test_a_word_not_given_after_a_loss_stands_the_run_down_and_holds_no_key(drill: Drill) -> None:
    _lose(drill)
    drill.person.answers[f'Type `{steps.GO}`'] = ['no']

    assert drill.run(loss=True) == cli.STOPPED

    assert drill.stand.ran('gh', 'workflow', 'enable', chain.WORKFLOW)
    assert not drill.holders.holding
    assert drill.record().passed_parts('0') == ()


def test_a_stop_past_the_opening_after_a_loss_offers_nothing_back(drill: Drill) -> None:
    _lose(drill)
    drill.stand.answer('pulumi', 'state', 'unprotect', reply=done(exit=1, err='HTTP 500'))

    assert drill.run(loss=True) == cli.STOPPED

    # The kit was opened at the opening, ahead of the first change of the state.
    (deleted,) = [at for at, call in enumerate(drill.stand.calls) if 'delete' in call.argv]
    assert [at < deleted for at in drill.prompts] == [True]
    assert drill.holders.holding
    assert drill.record().verdict('2') is Verdict.FAIL
    assert not _offered(drill)
    assert drill.stand.ran('gh', 'workflow', 'enable') == []
    assert not _names_the_address(drill)
    # The state is put back by hand alone, from the file the run kept.
    assert any('stack import' in line and str(steps.STATE_KEPT) in line for line in drill.said)
    assert (drill.checkout / steps.STATE_KEPT).is_file()


def test_a_state_that_moved_ahead_of_step_1_after_a_loss_is_met_by_a_run_from_the_start(drill: Drill) -> None:
    """The way a deliberate run has from there, its stand-down, is not offered, so it is not what is named either."""
    _lose(drill)
    assert drill.run('0', loss=True) == cli.DONE
    drill.state.resources.append(_resource(f'{PROTECTED_URN}-beside', protect=True))
    held = list(drill.state.resources)

    assert drill.run() == cli.STOPPED

    assert drill.record().verdict('1') is Verdict.FAIL
    assert drill.state.resources == held
    assert not any(steps.BACK_TO_THE_BASELINES in line for line in drill.said)
    assert any(f'rm -r {record.DIRECTORY}' in line for line in drill.said)
    shutil.rmtree(drill.directory)
    drill.person.answers.update(operator().answers)
    assert drill.run('0', loss=True) == cli.DONE
    assert drill.run('1') == cli.DONE


def _imports_by_hand(drill: Drill) -> bool:
    """Whether the last run said how the state is put back by hand."""
    return any('stack import' in line and str(steps.STATE_KEPT) in line for line in drill.said)


def _names_the_address(drill: Drill) -> bool:
    """Whether what the kept state may differ in from an export names the reserved address."""
    return any(steps.VIP in line and str(steps.STATE_KEPT) in line for line in drill.said)


def _to_step_4_after_a_loss(drill: Drill) -> None:
    """Steps 0 to 3 of a run after a loss taken, and a refresh that drops the instances from the state."""
    _lose(drill)
    for step in ('0', '1', '2', '3'):
        assert drill.run(step, loss=True) == cli.DONE
    drill.said.clear()


def _drops_the_instances(drill: Drill) -> None:
    drill.state.resources = [each for each in drill.state.resources if each.get('type') != steps.INSTANCE]


def test_a_stop_of_step_4_after_a_loss_says_how_the_run_is_ended_and_that_way_leads_to_another(drill: Drill) -> None:
    _to_step_4_after_a_loss(drill)
    _drops_the_instances(drill)

    assert drill.run() == cli.STOPPED

    assert drill.record().verdict('4') is Verdict.FAIL
    assert _imports_by_hand(drill)
    # The refresh writes what it read into the address, so a difference there is the run's own.
    assert _names_the_address(drill)
    assert not _offered(drill)
    # By hand, in the order the stop gives: the import, and then the deletion of the record that holds the file.
    drill.state.resources = json.loads((drill.checkout / steps.STATE_KEPT).read_text())['deployment']['resources']
    shutil.rmtree(drill.directory)
    drill.person.answers.update(operator().answers)
    assert drill.run('0', loss=True) == cli.DONE


#: Each way step 5 stops at its `up`: the command that ends so, its answer, and whether nothing was applied by then.
STEP_5_STOPS: dict[str, tuple[tuple[str, ...], Reply, bool]] = {
    'no plan': (('pulumi', 'preview', '--json'), _no_answer, True),
    'a plan outside the scope': (
        ('pulumi', 'preview', '--json'),
        done(json.dumps({'steps': [{'op': 'update', 'urn': PROTECTED_URN}]})),
        True,
    ),
    'an `up` that failed': (('pulumi', 'up'), done(exit=1, err='OUT_OF_HOST_CAPACITY'), False),
}


@pytest.mark.parametrize('case', list(STEP_5_STOPS))
def test_a_stop_of_step_5_after_a_loss_is_ended_by_hand_only_while_nothing_was_applied(drill: Drill, case: str) -> None:
    command, reply, by_hand = STEP_5_STOPS[case]
    _to_step_4_after_a_loss(drill)
    drill.passed('4')
    drill.stand.answer(*command, reply=reply)

    assert drill.run() == cli.STOPPED

    assert drill.record().verdict('5') is not Verdict.PASS
    assert _imports_by_hand(drill) is by_hand
    # Without this, an import of the file would name a fleet that is not the one the `up` made.
    assert any('never imported' in line for line in drill.said) is not by_hand


def test_a_deliberate_run_that_stops_past_its_loss_says_nothing_of_an_import(drill: Drill) -> None:
    drill.passed('0', '1', '2', '3', '4')
    drill.record().keep_fact(steps.STATE_CHANGED, True)
    drill.stand.answer('pulumi', 'preview', '--json', reply=_no_answer)

    assert drill.run() == cli.STOPPED

    assert not _imports_by_hand(drill)


def test_step_3_after_a_loss_reads_it_and_stops_copies_and_terminates_nothing(drill: Drill) -> None:
    _after_a_loss(drill, '0', '1', '2')
    _lose(drill)
    left = BOOT_VOLUMES[INSTANCES[1]]
    drill.cloud.boot_volumes |= {INSTANCES[0]: 'absent', INSTANCES[1]: 'AVAILABLE'}

    assert drill.run('3') == cli.DONE

    assert [drill.stand.ran(tool) for tool in CLUSTER_TOOLS] == [[]] * len(CLUSTER_TOOLS)
    assert not _terminated(drill)
    assert drill.stand.ran('credentials', 'derived', 'oci-physical', 'capacity') == []
    (owed,) = _owed(drill)
    assert left in owed


def test_boot_volumes_that_are_not_read_hold_nothing_up_and_are_owed(drill: Drill) -> None:
    _after_a_loss(drill, '0', '1', '2')
    _lose(drill)
    drill.stand.answer('credentials', 'derived', 'oci-physical', 'read', *BOOT_VOLUMES.values(), reply=_no_answer)

    assert drill.run('3') == cli.DONE

    assert _owed(drill) == [steps.BOOT_VOLUMES_OWED]


def test_an_instance_that_runs_by_step_3_after_a_loss_stops_it(drill: Drill) -> None:
    _after_a_loss(drill, '0', '1', '2')
    _lose(drill, 'TERMINATED', 'TERMINATED', 'RUNNING')

    assert drill.run('3') == cli.STOPPED

    assert drill.record().verdict('3') is Verdict.FAIL
    assert not _terminated(drill)
    assert not _offered(drill)


@pytest.mark.parametrize('change', NOT_LEFT)
def test_what_the_loss_does_not_leave_free_stops_step_3_after_a_loss(
    drill: Drill, change: Callable[[Drill], None]
) -> None:
    _after_a_loss(drill, '0', '1', '2')
    _lose(drill)
    change(drill)

    assert drill.run('3') == cli.STOPPED

    assert drill.record().verdict('3') is Verdict.FAIL
    assert drill.record().passed_parts('3') == ('gone',)


def test_the_recorder_after_a_loss_starts_once_the_nodes_are_made(drill: Drill) -> None:
    _after_a_loss(drill, '0', '1', '2', '3', '4', '5')

    _ = drill.run('6')

    assert '-- converged' in drill.said
    assert len(drill.recorders) == 1


@pytest.mark.parametrize(
    ('reply', 'passes'),
    [
        (done(_discovered('fs', 'gpt')), True),
        (done(_discovered(None, 'gpt')), False),
        (done(_discovered('fs', None)), False),
        (done(_discovered('fs', 'gpt', label='other')), False),
        (_no_answer, False),
    ],
    ids=['whole', 'no filesystem', 'no GUID', 'none found', 'not read'],
)
def test_a_node_volume_with_no_baseline_is_judged_alone_and_named_as_not_compared(
    drill: Drill, reply: Reply, passes: bool
) -> None:
    _after_a_loss(drill, '0', '1', '2', '3', '4', '5', '6')
    _baselines_of_a_loss(drill)
    parts = [part.name for part in steps.STEPS[7].parts]
    drill.passed(parts={'7': parts[: parts.index('ids')]})
    drill.stand.answer('talosctl', 'get', 'discoveredvolumes', reply=reply)

    _ = drill.run()

    assert ('ids' in drill.record().passed_parts('7')) is passes
    assert [f'ids {VOLUME}' in each for each in _unjudged(drill)] == [True]


def _earliest_sample(at: dt.datetime) -> Completed:
    return done(json.dumps({'data': {'result': [{'value': [0, str(at.timestamp())]}]}}))


#: What the history answers for its earliest sample, beside `NOW`, when the run began.
PREDATES: dict[str, tuple[Reply, bool]] = {
    'older than the run': (_earliest_sample(NOW - dt.timedelta(seconds=1)), True),
    "the rebuilt cluster's own": (_earliest_sample(NOW + dt.timedelta(seconds=1)), False),
    'no sample': (done('{"data":{"result":[]}}'), False),
    'not read': (_no_answer, False),
}


@pytest.mark.parametrize('case', list(PREDATES))
def test_a_history_with_no_baseline_is_held_to_the_start_of_the_run(drill: Drill, case: str) -> None:
    _step_9_after_a_loss(drill)
    reply, passes = PREDATES[case]
    drill.stand.answer('kubectl', 'get', '--raw', cluster.history(readings.EARLIEST_QUERY), reply=reply)

    assert drill.run('9') == (cli.DONE if passes else cli.STOPPED)

    assert ('history' in drill.record().passed_parts('9')) is passes
    assert [readings.METRICS.name in each.split(',')[0] for each in _unjudged(drill)][:1] == [True]


def _step_9_after_a_loss(drill: Drill) -> None:
    """Steps 0 to 8 of a run after a loss passed, and the rebuilt estate, with nothing of the stores in the record."""
    _after_a_loss(drill)
    _step_9_estate(drill)
    _baselines_of_a_loss(drill)
    for fact in (steps.DATABASES, steps.LAST_COPIES):
        drill.record().keep_fact(fact, None)


def _to_the_close_after_a_loss(drill: Drill) -> None:
    """Step 9 and the pass readings of a run after a loss ahead, over a rebuilt cluster that serves."""
    _estate_to_the_close(drill)
    taken = drill.record().data['baselines']
    shutil.rmtree(drill.directory)
    _step_9_after_a_loss(drill)
    for kind in (readings.PROTECTED, readings.OUTSIDE, readings.ANCHOR_READINGS, readings.OUTPUT_READINGS):
        drill.record().keep_baseline(kind.name, taken[kind.name])


def test_stores_with_no_last_copy_are_not_judged_and_the_close_names_what_was_not(drill: Drill) -> None:
    _to_the_close_after_a_loss(drill)
    # Short of any copy a deliberate run would hold them to, which nobody is asked about here.
    drill.stores.restored = dict.fromkeys(schedule.METRICS_BACKUPS, 1)

    assert drill.run() == cli.DONE

    assert drill.person.asked == []
    unjudged = _unjudged(drill)
    assert any('against its last copy' in each for each in unjudged)
    (summary,) = [line for line in drill.said if line.startswith('| Step |')]
    (close,) = [line for line in drill.said if line.startswith('Not judged')]
    assert all(each in summary and each in close for each in unjudged)
    assert '--loss' in summary


def test_a_recovery_that_fails_is_named_in_a_run_whose_record_names_no_database(drill: Drill) -> None:
    _step_9_after_a_loss(drill)
    Chain(drill.stand, ['failure'], [], errored=None).install()
    drill.stores.objects[DB]['metadata']['uid'] = 'the-database'
    _recovery_fails(drill)

    assert drill.run('9') == cli.STOPPED

    assert any('delete pod db-1' in line for line in drill.said)


def test_a_database_is_kept_by_the_name_the_cluster_holds_it_under(drill: Drill) -> None:
    _step_9_after_a_loss(drill)
    keep = ('--keep', 'ledger/db@first')
    drill.stand.answer('make-again', reply=done('db stopped SHORT of its archive', exit=1))
    drill.stand.answer('make-again', *keep, reply=done())
    drill.person.answers['make-again left'] = ['--keep ledger/another@first', ' '.join(keep)]

    assert drill.run('9') == cli.DONE

    assert drill.record().fact(steps.KEPT) == {'ledger/db': 'first'}


# --------------------------------------------------------------------------
# What reaches the run's directory.
# --------------------------------------------------------------------------


def test_a_value_printed_under_show_secrets_never_reaches_the_run_directory(drill: Drill) -> None:
    for name in ('kubeconfig', 'talosconfig'):
        drill.stand.answer(
            *('pulumi', 'stack', 'output', name, '--show-secrets'),
            reply=done(f'kubeconfig: {SECRET}\n', err=f'warning {SECRET}'),
        )
    assert drill.run('0') == cli.DONE
    drill.passed('1', '2', '3', '4')
    _ = drill.run('5')

    written = drill.transcripts()
    assert written, 'the run wrote nothing to look through'
    assert SECRET not in written
    assert record.WITHHELD in written
    assert SECRET in (drill.checkout / 'home' / 'kubeconfig').read_text(), 'the client configuration was not written'


@pytest.mark.parametrize('backend', [None, ''], ids=['absent', 'empty'])
def test_a_pulumi_run_whose_environment_names_no_backend_is_refused_before_it_starts(
    drill: Drill, backend: str | None
) -> None:
    base = {name: value for name, value in BASE.items() if name != 'PULUMI_BACKEND_URL'}
    if backend is not None:
        base['PULUMI_BACKEND_URL'] = backend

    assert drill.run('0', base=base) == cli.STOPPED

    assert drill.stand.ran('pulumi') == []
    assert 'names no PULUMI_BACKEND_URL' in (drill.directory / 'step-0.log').read_text()


# --------------------------------------------------------------------------
# Steps 1 to 5.
# --------------------------------------------------------------------------


def _reading(at: dt.datetime, *, failing: str | None = None, leaving_out: str | None = None) -> dict[str, object]:
    """A capacity reading taken `at`, one line per AD of the instances in state but `leaving_out`."""
    return capacity.Capacity(
        tuple(
            capacity.Domain(each, 'OUT_OF_HOST_CAPACITY' if each == failing else capacity.AVAILABLE, None)
            for each in DOMAINS
            if each != leaving_out
        ),
        at,
    ).dump()


def _instances(drill: Drill) -> None:
    """Steps 0 to 2 passed, the word and a capacity reading given at the opening, and OCI refusing a report of the drill's own."""
    _before_the_loss(drill)
    drill.person.asked.clear()
    drill.cloud.refuses_the_report()
    drill.record().keep_fact(steps.CLAIMS, ['web/files', 'ledger/uploads'])
    drill.record().keep_fact(steps.DATABASES, ['ledger/db'])
    drill.record().keep_fact(steps.CAPACITY, _reading(NOW))


def test_step_3_is_refused_over_a_capacity_reading_in_which_an_ad_fails(drill: Drill) -> None:
    _instances(drill)
    drill.record().keep_fact(steps.CAPACITY, _reading(NOW, failing=DOMAINS[1]))
    drill.person.answers['paste its lines'] = [f'{DOMAINS[1]} OUT_OF_HOST_CAPACITY 0', '']

    assert drill.run('3') == cli.STOPPED

    assert drill.stand.ran('kubectl', 'scale') == []
    assert not _terminated(drill)


def test_a_capacity_reading_that_leaves_out_an_instances_domain_is_refused(drill: Drill) -> None:
    _instances(drill)
    drill.record().keep_fact(steps.CAPACITY, _reading(NOW, leaving_out=DOMAINS[2]))
    drill.person.answers['paste its lines'] = [f'{each} AVAILABLE null' for each in DOMAINS[:2]] + ['']

    assert drill.run('3') == cli.STOPPED

    assert drill.stand.ran('kubectl', 'scale') == []
    assert not _terminated(drill)
    assert any(DOMAINS[2] in line for line in drill.said)


def test_a_capacity_paste_naming_a_domain_twice_is_not_read() -> None:
    with pytest.raises(capacity.Unreadable):
        _ = capacity.parse([f'{DOMAINS[0]} AVAILABLE null', f'{DOMAINS[0]} AVAILABLE 3'], NOW)


def test_step_3_is_refused_over_a_capacity_reading_that_is_stale(drill: Drill) -> None:
    _instances(drill)
    drill.record().keep_fact(steps.CAPACITY, _reading(NOW - dt.timedelta(hours=3)))
    drill.person.answers['paste its lines'] = ['']

    assert drill.run('3') == cli.STOPPED

    assert drill.stand.ran('kubectl', 'scale') == []
    assert not _terminated(drill)
    assert drill.record().verdict('3') is Verdict.FAIL


def test_a_resume_over_a_reading_hours_old_stops_nothing(drill: Drill) -> None:
    _instances(drill)
    drill.record().keep_fact(steps.CAPACITY, _reading(NOW - dt.timedelta(hours=5)))

    assert drill.run() == cli.STOPPED

    assert drill.record().passed_parts('3') == ()
    assert drill.stand.ran('kubectl', 'scale') == []


def test_a_word_and_a_paste_that_lapse_after_the_stop_still_license_the_termination(drill: Drill) -> None:
    """What licensed the stop runs on to the termination, the last copies between them taking however long they take."""
    _instances(drill)

    def later(argv: tuple[str, ...]) -> Completed:
        drill.now = NOW + steps.WORD_LASTS + capacity.FRESH
        return drill.stores.scaled(argv)

    drill.stand.answer('kubectl', 'scale', reply=later)

    assert drill.run('3') == cli.DONE

    assert _terminated(drill)


def test_the_termination_is_judged_on_a_report_made_as_it_starts(drill: Drill) -> None:
    """A passing reading from the step's start does not outweigh what OCI answers ahead of the termination."""
    _instances(drill)
    answers = iter(['AVAILABLE', 'AVAILABLE', 'OUT_OF_HOST_CAPACITY'])
    drill.stand.answer(
        *('credentials', 'derived', 'oci-physical', 'capacity'),
        reply=lambda _: done('\n'.join(f'{each} {status} null' for status in [next(answers)] for each in DOMAINS)),
    )

    assert drill.run('3') == cli.STOPPED

    assert drill.record().passed_parts('3')[-1] == 'last copies'
    assert not _terminated(drill)


def test_the_termination_is_refused_from_a_working_copy_that_left_main_during_the_step(drill: Drill) -> None:
    _instances(drill)
    checks: list[Path] = []

    def moved(checkout: Path) -> None:
        checks.append(checkout)
        if len(checks) > 1:
            raise manual_run.CheckRefused("the forge's main moved")

    assert drill.run('3', require_main=moved) == cli.STOPPED

    assert len(checks) == 2
    assert drill.stand.ran('credentials', 'derived', 'oci-physical', 'terminate') == []


def test_a_whole_step_3_terminates_and_reads_the_loss(drill: Drill) -> None:
    _instances(drill)

    assert drill.run('3') == cli.DONE

    assert drill.stand.ran('credentials', 'derived', 'oci-physical', 'read', VIP_OCID, VOLUME_OCID)


def test_a_gateway_that_cannot_be_read_after_the_loss_is_owed_and_holds_nothing_up(drill: Drill) -> None:
    _instances(drill)
    drill.stand.answer('ssh', reply=done(exit=255, err='connection timed out'))

    assert drill.run('3') == cli.DONE

    assert not any('gateway-health' in question for question in drill.person.asked)
    assert drill.record().fact(steps.OWED)


@pytest.mark.parametrize('left', [5, 0])
def test_a_chain_short_before_the_run_touched_it_runs_nothing(drill: Drill, left: int) -> None:
    """A chain that is gone passes step 1 only where this run may have taken it, and not where one stood down before it did."""
    assert (drill.run('0'), drill.run('1')) == (cli.DONE, cli.DONE)
    _by_hand(drill, steps.STAND_DOWN, steps.STAND_DOWN)
    assert drill.run(require_main=_behind_main) == cli.REFUSED
    drill.person.answers.update(operator().answers)
    assert drill.run('0') == cli.DONE
    commands = len(drill.stand.ran('pulumi', 'state'))
    gone = _day_1_urns(drill)[left:]
    drill.state.resources = [each for each in drill.state.resources if each['urn'] not in gone]

    assert drill.run('1') == cli.STOPPED

    assert len(drill.stand.ran('pulumi', 'state')) == commands


def test_a_plan_stepping_outside_the_scope_is_not_applied(drill: Drill) -> None:
    drill.passed('0', '1', '2', '3', '4')
    beyond = 'urn:pulumi:physical::kluster::oci:Core/volume:Volume::kluster-hath-cache'
    drill.stand.answer(
        'pulumi', 'preview', '--json', reply=done(json.dumps({'steps': [{'op': 'replace', 'urn': beyond}]}))
    )

    assert drill.run('5') == cli.STOPPED

    assert drill.stand.ran('pulumi', 'up') == []
    assert drill.stand.ran('talosctl', 'reset') == []
    assert drill.record().fact(steps.SCOPE_CHECKS) == [[beyond]]


def test_a_plan_refused_and_not_applied_leaves_the_run_able_to_pass_and_is_named_at_the_close(drill: Drill) -> None:
    _estate_to_the_close(drill)
    drill.record().keep_fact(steps.SCOPE_CHECKS, [[PROTECTED_URN], []])

    assert drill.run() == cli.DONE

    assert drill.record().verdict(steps.PASS_READINGS_KEY) is Verdict.PASS
    assert any(line.startswith('| Step |') and PROTECTED_URN in line for line in drill.said)


def test_a_plan_outside_the_scope_applied_by_hand_ends_the_runs_claim_to_pass(drill: Drill) -> None:
    _estate_to_the_close(drill)
    drill.record().keep_fact(steps.SCOPE_CHECKS, [[PROTECTED_URN], []])
    (volume,) = [each for each in drill.state.resources if each['urn'] == PROTECTED_URN]
    volume['outputs'] = {**volume['outputs'], 'value': 'a volume made anew'}
    # The program declares what was applied, so its preview is clean.
    drill.stand.answer('pulumi', 'preview', '--stack', steps.PHYSICAL, reply=done())

    assert drill.run() == cli.STOPPED

    assert drill.record().verdict(steps.STEP_9) is Verdict.PASS
    assert drill.record().verdict(steps.PASS_READINGS_KEY) is Verdict.FAIL


def _ephemeral_reads(drill: Drill, gib: float) -> None:
    """The worker's EPHEMERAL at `gib` less the nine MiB that alignment takes."""
    size = int(gib * (1 << 30)) - (9 << 20)
    drill.stand.answer('talosctl', 'get', 'volumestatus', reply=done(json.dumps({'spec': {'size': size}})))


@pytest.mark.parametrize(
    ('gib', 'verdict'),
    [(conventions.HOMELAB_DISK_GIB - 4, Verdict.PASS), (conventions.HOMELAB_DISK_GIB - 5, Verdict.FAIL)],
    ids=['the declared disk', 'a smaller one'],
)
def test_the_workers_ephemeral_is_held_to_the_declared_disk(drill: Drill, gib: int, verdict: Verdict) -> None:
    drill.passed('0', '1', '2', '3', '4', parts={'5': ['rebuild']})
    _ephemeral_reads(drill, gib)

    _ = drill.run()

    assert drill.record().verdict('5') is verdict


def test_step_5_writes_the_client_files_ahead_of_its_reading_of_the_new_worker(drill: Drill) -> None:
    """A loss can leave this workstation no talosconfig, and the step is then the first that can write one."""
    talosconfig = drill.checkout / 'home' / 'talosconfig'
    drill.passed('0', '1', '2', '3', '4')
    drill.state.resources = [each | {'protect': False} for each in drill.state.resources]

    def ephemeral(_: tuple[str, ...]) -> Completed:
        if not talosconfig.exists():
            return done(exit=1, err='failed to determine endpoints')
        return done(json.dumps({'spec': {'size': (conventions.HOMELAB_DISK_GIB - 4) << 30}}))

    drill.stand.answer('talosctl', 'get', 'volumestatus', reply=ephemeral)

    assert drill.run('5') == cli.DONE


@pytest.mark.parametrize(
    ('remade', 'left'),
    [
        ((), {IMAGE_URN, SYSTEM_DISK_URN, POOL_DISK_URN}),
        # The system disk is made from the file the image's replacement fetches.
        ((IMAGE_URN, POOL_DISK_URN), {IMAGE_URN, SYSTEM_DISK_URN}),
        ((IMAGE_URN, SYSTEM_DISK_URN), {POOL_DISK_URN}),
        ((IMAGE_URN, SYSTEM_DISK_URN, POOL_DISK_URN), set[str]()),
    ],
    ids=['nothing', 'the image and the pool disk', 'the image and the system disk', 'everything'],
)
def test_step_5_run_again_after_an_up_that_failed_replaces_only_what_is_left(
    drill: Drill, remade: tuple[str, ...], left: set[str]
) -> None:
    drill.passed('0', '1', '2', '3', '4')
    drill.state.resources = [each | {'protect': False} for each in drill.state.resources]

    def refused(_: tuple[str, ...]) -> Completed:
        drill.state.remake(*remade)
        return done(exit=1, err='OUT_OF_HOST_CAPACITY')

    drill.stand.answer('pulumi', 'up', '--diff', '--stack', steps.PHYSICAL, reply=refused)
    assert drill.run() == cli.STOPPED
    drill.state.install(drill.stand)
    _ephemeral_reads(drill, conventions.HOMELAB_DISK_GIB - 4)

    _ = drill.run()

    assert drill.record().verdict('5') is Verdict.PASS
    ups = drill.stand.ran('pulumi', 'up', '--diff', '--stack', steps.PHYSICAL)
    assert len(ups) == 2
    replaced = [word.removeprefix('--replace=') for word in ups[1].argv if word.startswith('--replace=')]
    assert set(replaced) == left


@pytest.mark.parametrize(
    ('replacing', 'defined', 'way_on'),
    [
        (True, ANOTHER_UUID, 'undefine'),
        (True, None, None),
        (False, DOMAIN_UUID, None),
        (False, None, 'refresh'),
        (False, ANOTHER_UUID, 'refresh'),
    ],
    ids=[
        'left defined',
        'deleted and not defined again',
        'in state',
        'in state and not on the host',
        'in state and another of its name on the host',
    ],
)
def test_an_up_that_fails_with_the_workers_domain_on_one_side_alone_gives_the_way_on(
    drill: Drill, replacing: bool, defined: str | None, way_on: str | None
) -> None:
    drill.passed('0', '1', '2', '3', '4')
    domain = _resource(DOMAIN_URN) | {'id': DOMAIN_UUID}
    drill.state.resources = [each | {'protect': False} for each in [*drill.state.resources, domain]]
    # As `virsh list --uuid --name` prints it: a UUID and a name a line, and an empty line behind them.
    listed = {'5d3c4a52-0b63-4bb0-8d41-0a1f6d1c7e90': 'haos'} | ({defined: scope.WORKER_DOMAIN} if defined else {})

    def failed(_: tuple[str, ...]) -> Completed:
        # As the engine leaves the old domain once it is deleted and its replacement's create has failed.
        if replacing:
            drill.state.resources[-1] = domain | {'pendingReplacement': True}
        return done('error creating libvirt domain: Requested operation is not valid', exit=1)

    drill.stand.answer('pulumi', 'up', reply=failed)
    drill.stand.answer('virsh', 'list', reply=done(''.join(f'{uuid} {name}\n' for uuid, name in listed.items()) + '\n'))

    assert drill.run('5') == cli.STOPPED

    commands = {
        'undefine': f'undefine {scope.WORKER_DOMAIN}',
        'refresh': f"refresh --run-program --target '{DOMAIN_URN}'",
    }
    assert [name for name, command in commands.items() if any(command in line for line in drill.said)] == (
        [] if way_on is None else [way_on]
    )


def test_the_old_worker_leaves_the_discovery_service_ahead_of_the_up_that_replaces_it(drill: Drill) -> None:
    drill.passed('0', '1', '2', '3', '4')
    drill.state.resources = [each | {'protect': False} for each in drill.state.resources]
    drill.stand.answer('talosctl', 'reset', reply=done())

    _ = drill.run('5')

    reset, up = drill.stand.ran('talosctl', 'reset'), drill.stand.ran('pulumi', 'up')
    assert (len(reset), len(up)) == (1, 1)
    assert drill.stand.calls.index(reset[0]) < drill.stand.calls.index(up[0])


def test_a_card_lost_since_step_0_stops_step_5_with_the_old_worker_as_it_was(drill: Drill) -> None:
    drill.passed('0', '1', '2', '3', '4')
    drill.state.resources = [each | {'protect': False} for each in drill.state.resources]
    drill.stand.answer('lspci', reply=done(_pci(driver='i915')))

    assert drill.run('5') == cli.STOPPED

    assert drill.stand.ran('talosctl', 'reset') == []
    assert drill.stand.ran('pulumi', 'up') == []


def test_a_worker_made_since_the_loss_is_not_reset(drill: Drill) -> None:
    drill.passed('0', '1', '2', '3', '4')
    drill.state.resources = [each | {'protect': False} for each in drill.state.resources]
    drill.state.remake(IMAGE_URN, SYSTEM_DISK_URN)

    _ = drill.run('5')

    assert drill.stand.ran('talosctl', 'reset') == []
    assert len(drill.stand.ran('pulumi', 'up')) == 1


#: What the wait of step 5 says where no read of the peers gave a count.
PEERS_UNREAD = 'whether that entry held the worker is not known'
#: ... and where each count found no second one.
NO_SECOND_PEER = 'no second peer labeled'


@pytest.mark.parametrize(
    ('peers_gone', 'peers_read', 'answers', 'waited', 'says'),
    [
        # The old entry expires, and the new worker answers.
        (20, True, 21, 21, set[str]()),
        # The old entry expired, and the worker is broken; the first count is a minute in.
        (0, True, None, 1 + steps.ANSWERS_WITHIN // dt.timedelta(minutes=1), {NO_SECOND_PEER}),
        # The old peer outlasts any entry the old worker can have had.
        (None, True, None, steps.ENTRY_LIFETIME // dt.timedelta(minutes=1), set[str]()),
        # No control plane says which it is.
        (0, False, None, steps.ENTRY_LIFETIME // dt.timedelta(minutes=1), {PEERS_UNREAD}),
    ],
    ids=['late', 'broken', 'past the bound', 'peers unread'],
)
def test_a_worker_the_up_did_not_reach_is_waited_for_while_its_old_peer_stands(
    drill: Drill, peers_gone: int | None, peers_read: bool, answers: int | None, waited: int, says: set[str]
) -> None:
    drill.passed('0', '1', '2', '3', '4')
    drill.state.resources = [
        each | {'protect': False, 'outputs': each['outputs'] | {'privateIp': NODES['cp1']}}
        for each in drill.state.resources
    ]

    def unreached(argv: tuple[str, ...]) -> Completed:
        _ = drill.state.upped(argv)
        drill.state.install(drill.stand)
        return done(f'dial tcp {conventions.HOMELAB_NODE_IPV4}:50000: i/o timeout', exit=1)

    def minutes() -> int:
        return (drill.now - NOW) // dt.timedelta(minutes=1)

    def version(_: tuple[str, ...]) -> Completed:
        if answers is not None and minutes() >= answers:
            return done()
        return done(exit=1, err='i/o timeout')

    def peers(_: tuple[str, ...]) -> Completed:
        drill.now += dt.timedelta(minutes=1)
        if not peers_read:
            return done(exit=1, err='i/o timeout')
        held = 2 if peers_gone is None or minutes() < peers_gone else 1
        labels = ['cp2', 'cp3', *([conventions.HOMELAB_NODE] * held)]
        return done('\n'.join(json.dumps({'spec': {'label': label}}) for label in labels))

    drill.stand.answer('pulumi', 'up', '--diff', '--stack', steps.PHYSICAL, reply=unreached)
    drill.stand.answer('talosctl', 'version', reply=version)
    drill.stand.answer('talosctl', '-n', NODES['cp1'], 'get', 'kubespanpeerstatuses', reply=peers)
    _ephemeral_reads(drill, conventions.HOMELAB_DISK_GIB - 4)

    _ = drill.run('5')

    assert minutes() == waited
    assert {
        sentence for sentence in (PEERS_UNREAD, NO_SECOND_PEER) if any(sentence in said for said in drill.said)
    } == says
    ups = drill.stand.ran('pulumi', 'up')
    assert len(ups) == (1 if answers is None else 2)
    assert drill.record().verdict('5') is (Verdict.FAIL if answers is None else Verdict.PASS)


@pytest.mark.parametrize('step', steps.UP_TO_THE_REBUILD)
@pytest.mark.parametrize('passed', [('0', '1', '2', '3'), ('0', '1', '2', '3', '4', '5')], ids=['lost', 'rebuilt'])
def test_a_step_up_to_the_rebuild_is_not_run_over_once_the_loss_has_passed(
    drill: Drill, step: str, passed: tuple[str, ...]
) -> None:
    drill.passed(*passed)

    assert drill.run(step) == cli.REFUSED

    assert drill.stand.calls == []
    assert drill.person.asked == []
    assert all(drill.record().verdict(each) is Verdict.PASS for each in passed)


# --------------------------------------------------------------------------
# Step 7's comparison of the node volume's partition.
# --------------------------------------------------------------------------


def _ids(uuid: str | None, partition_uuid: str | None, *, found: int = 1) -> readings.Ids:
    return readings.Ids(tuple(readings.Partition('xfs', uuid, partition_uuid) for _ in range(found)))


IDS_CASES: dict[str, tuple[readings.Reading[readings.Ids], readings.Reading[readings.Ids], bool]] = {
    'matching UUIDs': (_ids('fs', 'gpt'), _ids('fs', 'gpt'), True),
    'a baseline read on the boot that provisioned the volume': (_ids(None, 'gpt'), _ids('fs', 'gpt'), True),
    'a rebuilt partition with a fresh GUID': (_ids('fs', 'gpt'), _ids('fs', 'another-gpt'), False),
    'a rebuilt filesystem with a fresh UUID': (_ids('fs', 'gpt'), _ids('another-fs', 'gpt'), False),
    'a rebuilt partition discovery found empty': (_ids(None, 'gpt'), _ids(None, 'gpt'), False),
    '0 found on the rebuilt node': (_ids('fs', 'gpt'), _ids('fs', 'gpt', found=0), False),
    'a read of the rebuilt node that failed': (_ids('fs', 'gpt'), NoReading('failed'), False),
    'a baseline with no GUID': (_ids('fs', None), _ids('fs', None), False),
}


@pytest.mark.parametrize('case', list(IDS_CASES))
def test_the_node_volumes_partition_is_judged_by_step_7s_rule(case: str) -> None:
    baseline, rebuilt, passes = IDS_CASES[case]

    assert readings.ids_pass(baseline, rebuilt) is passes


def test_a_null_uuid_is_read_from_talos_as_none() -> None:
    read = readings.ids(VOLUME, Completed((), 0, _discovered('null', 'gpt')))

    assert read == _ids(None, 'gpt')


def test_an_empty_outside_never_compares_equal_to_an_empty_baseline() -> None:
    empty = Completed((), 0, json.dumps({'deployment': {'resources': []}}))
    failed = Completed((), 1, '', 'the backend did not answer')

    readings_taken = [readings.outside(each, scope.SCOPE) for each in (empty, failed)]

    assert all(isinstance(each, NoReading) for each in readings_taken)
    assert not any(readings.same(baseline, now) for baseline in readings_taken for now in readings_taken)


# --------------------------------------------------------------------------
# Step 7's link-local and EUI-64 global address item.
# --------------------------------------------------------------------------


def _worker_addresses(*entries: dict[str, Any]) -> str:
    """A concatenated JSON stream of Talos `AddressStatus` resources, as `talosctl get addresses -o json` prints it."""
    return '\n'.join(json.dumps({'spec': entry}) for entry in entries) + '\n'


_WORKER_LINK_LOCAL_SPEC: dict[str, Any] = {
    'family': 'inet6',
    'scope': 'link',
    'address': f'{conventions.HOMELAB_NODE_LINK_LOCAL}/64',
}
_WORKER_EUI64_GUA = '2001:db8:83:1713:5054:ff:fe07:a/64'
_WORKER_EUI64_GUA_SPEC: dict[str, Any] = {
    'family': 'inet6',
    'scope': 'global',
    'address': _WORKER_EUI64_GUA,
    'flags': 'noprefixroute',
}


def _link_step_7(drill: Drill, addresses: Completed, prefix: Completed | None = None) -> None:
    """Steps 0 to 6 and step 7's `versions` passed, ready to run step 7's `link-local` part."""
    drill.passed('0', '1', '2', '3', '4', '5', '6', parts={'7': ['versions']})
    drill.stand.answer(
        'talosctl', '-n', str(conventions.HOMELAB_NODE_IPV4), 'get', 'addresses', '-o', 'json', reply=addresses
    )
    if prefix is not None:
        drill.stand.answer('pulumi', 'stack', 'output', conventions.PHYSICAL_OUTPUTS.delegated_prefix, reply=prefix)


def test_step_7_link_passes_with_link_local_and_preferred_eui64_gua_inside_delegated_prefix(drill: Drill) -> None:
    """Link-local plus a preferred EUI-64 GUA inside `delegated_prefix` passes, even beside ULA and a deprecated GUA."""
    _link_step_7(
        drill,
        done(
            _worker_addresses(
                _WORKER_LINK_LOCAL_SPEC,
                {'family': 'inet6', 'scope': 'global', 'address': 'fd1a:665f:8bcb:70:5054:ff:fe07:a/64'},
                {
                    'family': 'inet6',
                    'scope': 'global',
                    'address': '2001:db8:83:1712:5054:ff:fe07:a/64',
                    'flags': 'deprecated,noprefixroute',
                },
                _WORKER_EUI64_GUA_SPEC,
            )
        ),
    )

    _ = drill.run()

    assert 'link-local' in drill.record().passed_parts('7')


@pytest.mark.parametrize(
    'specs',
    [
        # GUA inside delegated_prefix with wrong (non-EUI-64) IID.
        [_WORKER_LINK_LOCAL_SPEC, {'family': 'inet6', 'scope': 'global', 'address': '2001:db8:83:1713::42/64'}],
        # EUI-64 GUA outside delegated_prefix.
        [
            _WORKER_LINK_LOCAL_SPEC,
            {'family': 'inet6', 'scope': 'global', 'address': '2001:db8:84:23:5054:ff:fe07:a/64'},
        ],
        # EUI-64 GUA inside delegated_prefix marked deprecated.
        [_WORKER_LINK_LOCAL_SPEC, {**_WORKER_EUI64_GUA_SPEC, 'flags': 'deprecated,noprefixroute'}],
        # EUI-64 GUA inside delegated_prefix marked tentative.
        [_WORKER_LINK_LOCAL_SPEC, {**_WORKER_EUI64_GUA_SPEC, 'flags': 'tentative'}],
        # EUI-64 GUA inside delegated_prefix marked dadfailed.
        [_WORKER_LINK_LOCAL_SPEC, {**_WORKER_EUI64_GUA_SPEC, 'flags': 'dadfailed'}],
        # Missing link-local even when preferred EUI-64 GUA is present.
        [_WORKER_EUI64_GUA_SPEC],
    ],
    ids=[
        'wrong-iid',
        'outside-delegated-prefix',
        'deprecated-gua',
        'tentative-gua',
        'dadfailed-gua',
        'missing-link-local',
    ],
)
def test_step_7_link_fails_when_link_local_or_preferred_eui64_gua_is_missing(
    drill: Drill, specs: list[dict[str, Any]]
) -> None:
    _link_step_7(drill, done(_worker_addresses(*specs)))

    assert drill.run() == cli.STOPPED

    assert drill.record().verdict('7') is Verdict.FAIL
    assert 'link-local' not in drill.record().passed_parts('7')


@pytest.mark.parametrize(
    'prefix_reply',
    [
        done(exit=1, err='stack output failed'),
        done('not-a-prefix\n'),
        done('2001:db8:83:1713::1/60\n'),
        done('192.0.2.0/24\n'),
    ],
    ids=['output-failed', 'not-a-network', 'host-bits-set', 'ipv4-network'],
)
def test_step_7_link_returns_no_reading_when_delegated_prefix_output_is_unusable(
    drill: Drill, prefix_reply: Completed
) -> None:
    _link_step_7(drill, done(_worker_addresses(_WORKER_LINK_LOCAL_SPEC, _WORKER_EUI64_GUA_SPEC)), prefix=prefix_reply)

    assert drill.run() == cli.STOPPED

    assert drill.record().verdict('7') is Verdict.NO_READING
    assert 'link-local' not in drill.record().passed_parts('7')


# --------------------------------------------------------------------------
# Step 7's etcd item: figures printed as a diagnostic.
# --------------------------------------------------------------------------


def _slow_disks(drill: Drill) -> None:
    """Steps 0 to 6 and step 7's parts ahead of the etcd item passed, on control planes whose disks stall etcd."""
    drill.passed('0', '1', '2', '3', '4', '5', '6', parts={'7': ['versions', 'link-local']})
    drill.stand.answer(
        'kubectl', 'get', 'nodes', '-l', steps.CONTROL_PLANE_LABEL, reply=done(' '.join(conventions.CLOUD_NODES))
    )
    within = f'etcd_disk_wal_fsync_duration_seconds_bucket{{le="{steps.FSYNC_BUCKET}"}}'
    for name in conventions.CLOUD_NODES:
        drill.stand.answer(
            'kubectl',
            'get',
            '--raw',
            cluster.etcd_metrics(name),
            reply=done(f'{within} 37\netcd_disk_wal_fsync_duration_seconds_count 1000\n'),
        )
    drill.stand.answer('talosctl', 'logs', 'etcd', reply=done('slow fdatasync\n' * 13))


def test_slow_disks_pass_the_etcd_item_with_each_control_planes_figures_printed(drill: Drill) -> None:
    _slow_disks(drill)

    _ = drill.run()

    assert 'etcd' in drill.record().passed_parts('7')
    for name in conventions.CLOUD_NODES:
        printed = [line for line in drill.said if line.startswith(f'{name}:')]
        assert any('37' in line and '1000' in line for line in printed), f'no share printed for {name}'
        assert any('13' in line for line in printed), f'no stalls printed for {name}'


UNREAD: dict[str, tuple[tuple[str, ...], Completed]] = {
    "a control plane's metrics": (
        ('kubectl', 'get', '--raw', cluster.etcd_metrics(next(iter(conventions.CLOUD_NODES)))),
        done(exit=1, err='Error from server (ServiceUnavailable)'),
    ),
    "a control plane's etcd log": (('talosctl', 'logs', 'etcd'), done(exit=1, err='rpc error: code = Unavailable')),
    'a control plane the label misses': (
        ('kubectl', 'get', 'nodes', '-l', steps.CONTROL_PLANE_LABEL),
        done(' '.join(list(conventions.CLOUD_NODES)[1:])),
    ),
}


@pytest.mark.parametrize('case', list(UNREAD))
def test_a_control_plane_the_etcd_item_did_not_read_is_no_reading(drill: Drill, case: str) -> None:
    _slow_disks(drill)
    needle, reply = UNREAD[case]
    drill.stand.answer(*needle, reply=reply)

    assert drill.run() == cli.STOPPED

    assert drill.record().verdict('7') is Verdict.NO_READING
    assert 'etcd' not in drill.record().passed_parts('7')


# --------------------------------------------------------------------------
# Steps 8 and 9: the sealing key, the dispatched chain, the controller.
# --------------------------------------------------------------------------


def _run_row(run_id: int) -> dict[str, Any]:
    return {'databaseId': run_id, 'url': f'https://forge.invalid/runs/{run_id}'}


#: What the carry's question holds, and no other.

#: When every run's `Up apps` started, and a time before and one after it.
EARLIER, STARTED, LATER = '2026-01-02T03:00:00Z', '2026-01-02T04:00:00Z', '2026-01-02T04:15:00.123456789Z'


#: The ids of two jobs of every run.
CLUSTER_ID, DNS_ID = 71, 72


def _viewed(**conclusions: str) -> Completed:
    """A run's view: how the applying step of `k8s_base` and that of `apps` ended, success where neither names it."""
    ended = {chain.K8S_BASE_STEP: 'success', chain.APPS_STEP: 'success'} | {
        {'k8s_base': chain.K8S_BASE_STEP, 'apps': chain.APPS_STEP}[stack]: conclusion
        for stack, conclusion in conclusions.items()
    }
    steps = [{'name': step, 'conclusion': conclusion, 'startedAt': STARTED} for step, conclusion in ended.items()]
    overall = 'failure' if conclusions else 'success'
    jobs = [{'name': chain.CLUSTER_JOB, 'databaseId': CLUSTER_ID, 'conclusion': overall, 'steps': steps}]
    return done(json.dumps({'attempt': 1, 'conclusion': overall, 'jobs': jobs}))


#: The last copies of a rebuild whose step 9 the estate meets.
LAST: dict[str, dict[str, object]] = {
    stores.CLAIMS: {'web/files': '0ff74383', 'ledger/uploads': None},
    stores.DATABASES: {'ledger/db': {'backup': 'db-drill-1', 'timeline': '00000002', 'written': '0/7000100'}},
    stores.METRICS: dict.fromkeys(schedule.METRICS_BACKUPS, 4863344721),
}


def _restore(held: Stores, source: Ref, logs: str) -> None:
    """The restore of the claim of `source`, its log as VolSync keeps it."""
    held.put(source._replace(kind=DESTINATION), status={'latestMoverStatus': {'logs': logs}})


def _step_9_estate(drill: Drill) -> None:
    """Steps 0 to 8 passed, and the estate as step 9 meets it."""
    drill.passed('0', '1', '2', '3', '4', '5', '6', '7', '8')
    _whole_baselines(drill)
    drill.record().keep_fact('dispatched before', [1])
    stand = drill.stand
    stand.answer(
        'gh', 'run', 'list', '--event', 'workflow_dispatch', reply=done(json.dumps([_run_row(1), _run_row(2)]))
    )
    stand.answer('gh', 'run', 'view', reply=_viewed())
    drill.record().keep_fact(steps.DATABASES, ['ledger/db'])
    drill.record().keep_fact(steps.LAST_COPIES, LAST)
    _restore(drill.stores, FILES, 'restoring snapshot 0ff74383 of [/data] at 2026-12-20 by root@volsync to .')
    _restore(drill.stores, UPLOADS, 'No eligible snapshots found')
    drill.stores.restored = dict.fromkeys(schedule.METRICS_BACKUPS, 4863344721)
    drill.stores.connected = False
    drill.stores.position = '00000003|0/9000028'
    drill.stores.history = '1\t0/5000000\tno recovery target specified\n\n2\t0/8000000\tno recovery target specified\n'
    nodes = [
        {'metadata': {'name': name}, 'status': {'conditions': [{'type': 'Ready', 'status': 'True'}]}}
        for name in conventions.ALL_NODES
    ]
    stand.answer('kubectl', 'get', 'nodes', '-o', 'json', reply=done(json.dumps({'items': nodes})))
    stand.answer('kubectl', 'get', 'daemonset', 'kube-proxy', reply=done(exit=1, err='Error from server (NotFound)'))
    drill.directory.mkdir(parents=True, exist_ok=True)
    _ = (drill.checkout / steps.PEAKS).write_text('a line\n')
    stand.answer('perf', 'import', reply=done())
    _queued(drill, [])


#: vmagent's Service, by the labels and in the shape the operator gives it.
VMAGENT = 'vmagent-monitoring-victoria-metrics-k8s-stack'
VMAGENT_LISTED = f'/api/v1/namespaces/{METRICS_NAMESPACE}/services?labelSelector=app.kubernetes.io%2Fname%3Dvmagent'
VMAGENT_METRICS = f'/api/v1/namespaces/{METRICS_NAMESPACE}/services/{VMAGENT}:8429/proxy/metrics'


def _queued(drill: Drill, mib: Iterable[float]) -> None:
    """What vmagent holds queued for the history store, in MiB and minute by minute, and nothing behind the last."""
    service = {'metadata': {'name': VMAGENT}, 'spec': {'ports': [{'name': 'http', 'port': 8429}]}}
    minutes = iter(mib)

    def metrics(_: tuple[str, ...]) -> Completed:
        drill.now += dt.timedelta(minutes=1)
        held = {'1:secret-url': 0, '2:secret-url': next(minutes, 0) * 2**20}
        return done(
            ''.join(f'vmagent_remotewrite_pending_data_bytes{{url="{url}"}} {size:g}\n' for url, size in held.items())
        )

    drill.stand.answer('kubectl', 'get', '--raw', VMAGENT_LISTED, reply=done(json.dumps({'items': [service]})))
    drill.stand.answer('kubectl', 'get', '--raw', VMAGENT_METRICS, reply=metrics)


def _fetched(lacked: str, percent: float) -> str:
    return (
        f'downloaded 1Gi out of {lacked} bytes ({percent:.2f}%) from S3{{bucket: "b", dir: "d"}} to fslocal "/d" in '
        '10.1s; estimated time to completion: 1h2m3.4s\n'
    )


#: A minute in which the API server does not answer.
AWAY = None


def _restoring(drill: Drill, restore: Iterable[str | None]) -> None:
    """The history store as step 9 meets it: `restore` is what its restore logs minute by minute, and it is up behind the last."""
    _step_9_estate(drill)
    store, minutes, log = DECLARED_STORES[conventions.HISTORY_STORE], iter(restore), ''

    def deployment(_: tuple[str, ...]) -> Completed:
        nonlocal log
        drill.now += dt.timedelta(minutes=1)
        try:
            logged = next(minutes)
        except StopIteration:
            log = 'restored 4863344721 bytes from backup in 1.0 seconds'
            return done(_deployed(available=True))
        if logged is None:
            return done(exit=1, err='The connection to the server 192.0.2.1:6443 was refused')
        log += logged
        return done(_deployed(available=False))

    drill.stand.answer('kubectl', 'get', KINDS[DEPLOYMENT], store, reply=deployment)
    drill.stand.answer('kubectl', 'logs', f'{KINDS[DEPLOYMENT]}/{store}', reply=lambda _: done(log))


@pytest.mark.parametrize(
    'restore',
    [
        [_fetched('24Gi', minute / 100) for minute in range(8 * 60)],
        # Its container failed after three hours, and fetches anew each file it had not finished.
        [_fetched('24Gi', minute / 100) for minute in range(180)]
        + [_fetched('20Gi', minute / 100) for minute in range(100)],
        [_fetched('24Gi', 1), *[AWAY] * 20, *(_fetched('24Gi', minute) for minute in range(2, 50))],
    ],
    ids=['longer than the bound', 'started again', 'the cluster away for a while'],
)
def test_a_metrics_store_is_waited_for_as_long_as_its_restore_moves(
    drill: Drill, restore: Sequence[str | None]
) -> None:
    _restoring(drill, restore)

    _ = drill.run('9')

    assert 'stores' in drill.record().passed_parts('9')


@pytest.mark.parametrize(
    'restore',
    [
        itertools.repeat(''),
        itertools.chain([_fetched('24Gi', it) for it in range(9)], itertools.repeat(_fetched('24Gi', 9))),
        itertools.cycle(_fetched('24Gi', it) for it in range(9)),
    ],
    ids=['nothing comes in', 'nothing more comes in', 'dies at one place'],
)
def test_a_metrics_store_whose_restore_stands_still_fails_the_step(drill: Drill, restore: Iterable[str]) -> None:
    _restoring(drill, restore)

    assert drill.run('9') == cli.STOPPED

    assert 'stores' not in drill.record().passed_parts('9')
    assert drill.record().verdict('9') is Verdict.FAIL


def test_a_metrics_store_whose_container_never_starts_fails_the_step_with_what_refuses_its_log(drill: Drill) -> None:
    _restoring(drill, itertools.repeat(''))
    waiting = 'container "restore" is waiting to start: trying and failing to pull image'
    drill.stand.answer('kubectl', 'logs', reply=done(exit=1, err=waiting))

    assert drill.run('9') == cli.STOPPED

    assert drill.record().verdict('9') is Verdict.FAIL
    assert waiting in drill.said[-2]


def test_a_cluster_that_stays_away_from_a_metrics_stores_restore_is_no_reading(drill: Drill) -> None:
    _restoring(drill, itertools.chain([_fetched('24Gi', 39)], itertools.repeat(AWAY)))

    assert drill.run('9') == cli.STOPPED

    assert 'stores' not in drill.record().passed_parts('9')
    assert drill.record().verdict('9') is Verdict.NO_READING


def test_the_peaks_are_imported_once_a_queue_that_falls_for_hours_is_sent(drill: Drill) -> None:
    _step_9_estate(drill)
    _queued(drill, range(1024, 0, -2))

    assert drill.run('9') == cli.DONE

    assert len(drill.stand.ran('perf', 'import')) == 1


@pytest.mark.parametrize(
    'mib',
    [
        itertools.chain(range(1024, 512, -8), itertools.repeat(512)),
        # At its cap a queue holds more or less of a block below it.
        (512 - minute / 100 for minute in itertools.count()),
    ],
    ids=['falls no further', 'sways at its cap'],
)
def test_a_queue_that_stands_still_stops_the_step_ahead_of_the_import_with_what_is_left(
    drill: Drill, mib: Iterable[float]
) -> None:
    _step_9_estate(drill)
    _queued(drill, mib)

    assert drill.run('9') == cli.STOPPED

    assert drill.record().verdict('9') is Verdict.FAIL
    assert 'peaks' not in drill.record().passed_parts('9')
    assert drill.stand.ran('perf', 'import') == []
    assert re.search(r'\b51[12]\.\d MiB', drill.said[-2])


def test_the_pinned_restore_says_how_far_it_is_as_the_drill_reads_it(
    request: pytest.FixtureRequest, tmp_path: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """`vmrestore` run over a backup of one file, whose log the drill reads in place of the pod's."""
    cache = image_busybox.cache_directory(request.config, tmp_path_factory)
    binary = image_busybox.copied(image_busybox.pinned('metrics-restore'), '/vmrestore-prod', cache)
    backup, content = tmp_path / 'backup', b'a part'
    size = f'{len(content):016X}'
    (backup / 'data' / 'file').mkdir(parents=True)
    # The size of the whole file, and the place and the size of the part (`lib/backup/common/part.go`).
    _ = (backup / 'data' / 'file' / f'{size}_{0:016X}_{size}').write_bytes(content)
    _ = (backup / 'backup_complete.ignore').write_text('')
    argv = [str(binary), f'-src=fs://{backup}', f'-storageDataPath={tmp_path / "store"}', '-httpListenAddr=']
    ran = process_sessions.run(argv, text=True, timeout=30)

    def logged(argv: Sequence[str], *, stdin: str | None) -> Completed:
        del stdin
        return Completed(tuple(argv), 0, ran.stderr)

    kubectl = stores.Kubectl(tmp_path, logged)

    fetched = stores.metrics_fetched(kubectl, conventions.HISTORY_STORE)

    assert fetched is not None, ran.stderr
    assert fetched.percent == 100
    assert stores.metrics_restored(kubectl, conventions.HISTORY_STORE) == len(content)


def test_a_dispatched_run_is_the_one_listed_after_the_dispatch_and_not_before() -> None:
    before = [1, 2]
    after = [chain.Run(number, f'u{number}') for number in (1, 2, 7)]

    assert chain.created(before, after) == after[2]
    assert chain.created(before, after[:2]) is None
    with pytest.raises(chain.Ambiguous):
        _ = chain.created([1], after)


def test_no_chain_is_dispatched_over_a_cluster_that_was_not_given_the_sealing_key(drill: Drill) -> None:
    drill.refuses = sealing.ToolRefused('kubectl refused')
    _step_8_estate(drill)

    assert drill.run() == cli.STOPPED

    assert drill.record().verdict('8') is Verdict.NO_READING
    assert drill.stand.ran('pulumi', 'refresh') == []
    assert drill.stand.ran('gh', 'workflow') == []


def _step_8_estate(drill: Drill) -> None:
    """Steps 0 to 7 passed, `physical` read at the forge's `main`."""
    drill.passed('0', '1', '2', '3', '4', '5', '6', '7')
    drill.record().keep_fact(steps.READ_AT, MAIN)
    drill.stand.answer('gh', 'run', 'list', reply=done(json.dumps([_run_row(1)])))


@pytest.mark.parametrize(('commit', 'read_again'), [(MAIN, False), (MOVED, True)], ids=['unmoved', 'moved'])
def test_the_chain_is_dispatched_over_the_commit_physical_was_read_at(
    drill: Drill, commit: str, read_again: bool
) -> None:
    _step_8_estate(drill)
    drill.record().keep_fact(steps.READ_AT, None)
    _ = drill.run('6')
    drill.passed('6')
    drill.stand.calls.clear()

    assert drill.run('8', forge_main=lambda _: commit) == cli.DONE

    words = [call.argv for call in drill.stand.calls]
    (dispatched,) = [index for index, argv in enumerate(words) if argv[:3] == ('gh', 'workflow', 'run')]
    read = [index for index, argv in enumerate(words) if argv[:2] == ('pulumi', 'preview')]
    assert [index < dispatched for index in read] == [True] * read_again


def test_a_merge_that_physical_plans_a_change_for_is_not_deployed_until_it_reads_clean(drill: Drill) -> None:
    _step_8_estate(drill)
    drill.stand.answer('pulumi', 'preview', '--stack', steps.PHYSICAL, reply=done(exit=1))

    assert drill.run('8', forge_main=lambda _: MOVED) == cli.STOPPED

    assert drill.stand.ran('gh', 'workflow') == []
    drill.state.install(drill.stand)
    _ = drill.run(forge_main=lambda _: MOVED)
    assert drill.record().verdict('8') is Verdict.PASS


def test_a_merge_that_lands_as_the_workflows_are_enabled_is_not_deployed_unread(drill: Drill) -> None:
    _step_8_estate(drill)

    def moving(_: Path) -> str:
        return MOVED if drill.stand.ran('gh', 'workflow', 'enable') else MAIN

    assert drill.run('8', forge_main=moving) == cli.STOPPED

    assert drill.stand.ran('gh', 'workflow', 'run') == []
    assert [call.argv[2] for call in drill.stand.ran('gh', 'workflow')][-len(steps.FROZEN_WORKFLOWS) :] == [
        'disable' for _ in steps.FROZEN_WORKFLOWS
    ]


def test_only_a_legacy_key_that_starts_ahead_of_generation_1_is_carried_and_no_private_half_is_kept(
    drill: Drill,
) -> None:
    _step_8_estate(drill)
    _legacy_keys(drill, {'sealed-secrets-old': carried_key(), 'sealed-secrets-new': left_key()})

    assert drill.run('8', legacy=LEGACY) == cli.DONE

    (applied,) = drill.stand.ran('kubectl', 'apply', '--server-side')
    assert LEGACY not in applied.argv
    manifest = json.loads(applied.stdin or '')
    assert manifest['metadata']['name'] == 'sealed-secrets-old'
    assert base64.b64decode(manifest['data']['tls.key']).decode() == carried_key().key
    written = '\n'.join([drill.transcripts(), *drill.said])
    assert not any(_encoded(key.key) in written or key.key in written for key in (carried_key(), left_key()))
    assert re.search(r'carried \S+ sealed-secrets-old', written)
    assert re.search(r'left \S+ sealed-secrets-new', written)


def test_a_failed_write_of_a_sealing_key_that_quotes_it_reaches_neither_the_transcript_nor_the_screen(
    drill: Drill, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    def quoting(_: tuple[str, ...]) -> Completed:
        given = f'{carried_key().key}{drill.stand.calls[-1].stdin}'
        return done(given, exit=7, err=f'error: cannot take {given}')

    _step_8_estate(drill)
    _legacy_keys(drill, {'sealed-secrets-old': carried_key()})
    drill.stand.answer('kubectl', 'apply', '--server-side', reply=quoting)

    with caplog.at_level(logging.DEBUG):
        assert drill.run('8', legacy=LEGACY) == cli.STOPPED

    assert drill.record().verdict('8') is Verdict.NO_READING
    said = '\n'.join(drill.said)
    written = '\n'.join([drill.transcripts(), said, caplog.text, *capsys.readouterr()])
    # A line of the PEM as it stands, since a transcript stamps each line.
    assert not any(quoted in written for quoted in (_encoded(carried_key().key), carried_key().key.splitlines()[1]))
    assert 'exit 7' in said


def test_a_carry_with_no_key_to_carry_dispatches_nothing(drill: Drill) -> None:
    _step_8_estate(drill)
    _legacy_keys(drill, {'sealed-secrets-new': left_key()})

    assert drill.run('8', legacy=LEGACY) == cli.STOPPED

    assert drill.record().verdict('8') is Verdict.FAIL
    assert drill.stand.ran('gh', 'workflow') == []


@pytest.mark.parametrize('program_ends', [0, 1], ids=['the program ends', 'the program fails'])
def test_a_stack_whose_state_records_a_kubeconfig_that_opens_no_cluster_is_refreshed(
    drill: Drill, program_ends: int
) -> None:
    _step_8_estate(drill)
    current: set[str] = set()

    def refreshed(argv: tuple[str, ...]) -> Completed:
        """As the engine opens the cluster: with the program's copy, or with the recorded one. It records the first unless the program fails in a preview."""
        stack = argv[argv.index('--stack') + 1]
        if '--run-program' in argv:
            if program_ends == 0 or '--skip-preview' in argv:
                current.add(stack)
            return done(exit=program_ends)
        return done(exit=0 if stack in current else 1, err='the server has asked for the client to provide credentials')

    drill.stand.answer('pulumi', 'refresh', reply=refreshed)

    assert drill.run('8') == cli.DONE

    assert current == {steps.K8S_BASE, steps.APPS}


@pytest.mark.parametrize(
    'stopped',
    [done('^C received; cancelling.\nerror: update canceled', exit=1), done(exit=-signal.SIGINT)],
    ids=['taken', 'before it is taken'],
)
def test_a_refresh_stopped_by_a_ctrl_c_is_followed_by_no_other_refresh(drill: Drill, stopped: Completed) -> None:
    _step_8_estate(drill)
    drill.stand.answer('pulumi', 'refresh', reply=stopped)

    assert drill.run('8') == cli.STOPPED

    assert len(drill.stand.ran('pulumi', 'refresh')) == 1
    assert drill.stand.ran('gh', 'workflow') == []


def test_a_legacy_cluster_that_does_not_answer_stops_the_run_ahead_of_any_stop(drill: Drill) -> None:
    drill.stand.answer('kubectl', '--context', LEGACY, reply=done(exit=1, err='connection refused'))

    assert drill.run(legacy=LEGACY) == cli.STOPPED

    assert drill.record().verdict('0') is Verdict.NO_READING
    assert drill.stand.ran('kubectl', 'scale') == []


def test_a_run_that_names_no_legacy_cluster_reads_none_and_dispatches(drill: Drill) -> None:
    _step_8_estate(drill)

    assert drill.run('8') == cli.DONE

    assert drill.stand.ran('kubectl', '--context') == []
    assert drill.stand.ran('kubectl', 'apply') == []


@pytest.mark.parametrize(
    ('step', 'ahead_of'),
    [('0', f'? Type `{steps.GO}`'), ('3', 'stopping ')],
    ids=['the word at the opening', 'the stop of step 3 by name'],
)
def test_a_run_that_names_no_legacy_cluster_says_what_it_leaves_closed_ahead_of_the_word_and_the_stop(
    drill: Drill, committed_stack_files: StackFiles, step: str, ahead_of: str
) -> None:
    ported = {'relay': {'password': 'AgCiphertext'}}
    row = conventions.sealed.DKIM_EXIM
    sealed_here = {row.name: dict.fromkeys(row.keys, 'AgCiphertext')}
    held = {f'{committed_stack_files.project}:{conventions.sealed.CONFIG_KEY}': ported | sealed_here}
    _ = (drill.checkout / f'Pulumi.{row.stack}.yaml').write_text(json.dumps({'config': held}))
    if step == '3':
        _instances(drill)

    assert drill.run(step) == cli.DONE

    transcript = (drill.directory / f'step-{step}.log').read_text()
    assert f'relay ({row.stack})' in transcript[: transcript.index(ahead_of)]
    assert f'{row.name} (' not in transcript
    assert drill.stand.ran('kubectl', '--context') == []


@pytest.mark.parametrize(
    'content',
    ['config: {{"{key}": a scalar}}', 'config: [a, list]', 'config: {{unclosed'],
    ids=['a value of another shape', 'a configuration that is no mapping', 'no YAML'],
)
@pytest.mark.parametrize('step', ['0', '8'])
def test_a_stack_file_that_does_not_read_stops_no_run_that_names_no_legacy_cluster(
    drill: Drill, committed_stack_files: StackFiles, step: str, content: str
) -> None:
    if step == '8':
        _step_8_estate(drill)
    key = f'{committed_stack_files.project}:{conventions.sealed.CONFIG_KEY}'
    _ = (drill.checkout / 'Pulumi.apps.yaml').write_text(content.format(key=key))

    assert drill.run(step) == cli.DONE


def test_none_is_refused_as_a_legacy_context_before_any_command_runs(drill: Drill) -> None:
    with pytest.raises(SystemExit):
        _ = drill.run('0', legacy='none')

    assert drill.stand.calls == []


@pytest.mark.parametrize(('carried_from', 'told'), [(None, True), (LEGACY, False)], ids=['none named', 'keys carried'])
def test_a_legacy_cluster_named_after_the_carry_is_answered_with_step_8_only_where_that_carried_nothing(
    drill: Drill, carried_from: str | None, told: bool
) -> None:
    _step_8_estate(drill)
    _legacy_keys(drill, {'sealed-secrets-old': carried_key()})
    assert drill.run('8', legacy=carried_from) == cli.DONE
    drill.said.clear()

    _ = drill.run('9', legacy=LEGACY)

    assert (f'`drill rebuild 8 --legacy-context {LEGACY}`' in '\n'.join(drill.said)) is told


def _watched(drill: Drill) -> list[str]:
    return [call.argv[3] for call in drill.stand.ran('gh', 'run', 'watch')]


def test_a_whole_step_9_waits_for_the_dispatched_chain(drill: Drill) -> None:
    _step_9_estate(drill)

    assert drill.run('9') == cli.DONE

    assert _watched(drill) == ['2']


def test_the_dispatched_run_is_waited_for_until_the_forge_lists_it(drill: Drill) -> None:
    _step_9_estate(drill)
    listings = iter([[_run_row(1)], [_run_row(1)], [_run_row(1), _run_row(2)]])
    drill.stand.answer('gh', 'run', 'list', reply=lambda _: done(json.dumps(next(listings))))

    assert drill.run('9') == cli.DONE

    assert _watched(drill) == ['2']


@pytest.mark.parametrize(('step', 'next_part'), [('0', 'declared'), (steps.STEP_9, 'chain')])
def test_a_controller_serving_another_certificate_than_the_committed_one_stops_the_step(
    drill: Drill, step: str, next_part: str
) -> None:
    if step == steps.STEP_9:
        _step_9_estate(drill)
    drill.stand.answer('kubeseal', reply=done(sealing.draw_key(now=drill.now)))

    assert drill.run(step) == cli.STOPPED

    assert f'-- {next_part}' not in drill.said


# --------------------------------------------------------------------------
# A chain that ended while a claim still restored.
# --------------------------------------------------------------------------


def _failed_on(name: str, *reasons: str, modified: str = LATER) -> dict[str, Any]:
    """An object of `apps`'s state that did not come up, as the provider records it."""
    return {
        'type': 'kubernetes:apps/v1:Deployment',
        'id': f'apps/{name}',
        'modified': modified,
        'initErrors': [f"'{name}' timed out waiting to be Ready", *reasons],
    }


def _unbound(*claims: str) -> str:
    return f'Failed to bind PersistentVolumeClaim(s): "{",".join(claims)}"'


@dataclass
class Chain:
    """The forge's dispatched runs and `apps`'s state: each dispatch lists the next run, which ends as `ends` says."""

    stand: Estate
    #: How each dispatched run's `Up apps` ends, the first one's from step 8.
    ends: list[str]
    #: What `apps`'s state holds once a failed run has ended, and how many resources its log counts as failed.
    resources: list[dict[str, Any]]
    errored: int | None = 1
    #: How many resources `up-dns` failed on in the same runs, where it failed.
    dns_errored: int | None = None
    #: The node the scheduler chose for the pod of `one`, the claim that restores itself.
    node: str | None = 'cp1'

    def install(self) -> None:
        self.stand.answer('gh', 'run', 'list', reply=lambda _: done(json.dumps(self._listed())))
        self.stand.answer('gh', 'run', 'view', reply=self._view)
        self.stand.answer('gh', 'run', 'view', '--log-failed', reply=self._log)
        self.stand.answer(
            *('pulumi', 'stack', 'export', '--stack', steps.APPS),
            reply=done(json.dumps({'deployment': {'resources': self.resources}})),
        )
        source = {'dataSourceRef': {'kind': 'ReplicationDestination', 'name': 'one'}}
        chosen = {steps.SELECTED_NODE: self.node} if self.node is not None else {}
        claims = [
            {'metadata': {'namespace': 'apps', 'name': 'one', 'annotations': chosen}, 'spec': source},
            {'metadata': {'namespace': 'apps', 'name': 'plain', 'annotations': chosen}, 'spec': {}},
        ]
        self.stand.answer('kubectl', 'get', 'persistentvolumeclaims', reply=done(json.dumps({'items': claims})))

    def dispatched(self) -> int:
        return len(self.stand.ran('gh', 'workflow', 'run', chain.WORKFLOW))

    def _listed(self) -> list[dict[str, Any]]:
        return [_run_row(run) for run in range(1, self.dispatched() + 3)]

    def _log(self, argv: tuple[str, ...]) -> Completed:
        """The failed steps' log of the job `argv` names, or of each job that failed where it names none, as `gh` prints it."""
        logs = {
            job: f'{name} 2026 45 unchanged\n'
            + ('' if errored is None else f'{name} 2026 <{{%fg 1%}}>{errored} errored<{{%reset%}}>\n')
            for job, name, errored in (
                (CLUSTER_ID, 'up-cluster Up apps', self.errored),
                (DNS_ID, 'up-dns Up', self.dns_errored),
            )
            if job == CLUSTER_ID or errored is not None
        }
        return done(logs[int(argv[argv.index('--job') + 1])] if '--job' in argv else ''.join(logs.values()))

    def _view(self, argv: tuple[str, ...]) -> Completed:
        return _viewed(apps=end) if (end := self.ends[int(argv[3]) - 2]) != 'success' else _viewed()


def test_a_chain_that_outran_a_restore_is_dispatched_again_once_the_claim_is_bound(drill: Drill) -> None:
    """The further run is judged as the first was, and asks for no key, carry or refresh."""
    _step_9_estate(drill)
    runs = Chain(drill.stand, ['failure', 'failure', 'success'], [_failed_on('web', _unbound('one'))])
    runs.install()

    assert drill.run('9') == cli.DONE

    assert _watched(drill) == ['2', '3', '4']
    words = [call.argv for call in drill.stand.calls]
    bound = [index for index, argv in enumerate(words) if 'pvc/one' in argv and 'wait' in argv]
    again = [index for index, argv in enumerate(words) if argv[:3] == ('gh', 'workflow', 'run')]
    assert len(bound) == len(again) == 2
    assert all(before < after for before, after in zip(bound, again, strict=True))
    assert drill.stand.ran('credentials') == []
    assert drill.stand.ran('pulumi', 'refresh') == []


def test_a_dns_that_failed_beside_the_applications_is_not_read_as_their_failure(drill: Drill) -> None:
    """The two jobs run side by side, so both can fail in one run, and the count of the one says nothing of the other."""
    _step_9_estate(drill)
    runs = Chain(drill.stand, ['failure', 'success'], [_failed_on('web', _unbound('one'))], dns_errored=3)
    runs.install()

    assert drill.run('9') == cli.DONE

    assert _watched(drill) == ['2', '3']


OTHER_CAUSES: dict[str, tuple[list[dict[str, Any]], int | None]] = {
    'a workload whose claims were bound': ([_failed_on('web', 'Minimum number of live Pods was not attained')], 1),
    'a claim that restores nothing': ([_failed_on('web', _unbound('plain'))], 1),
    'a resource the API refused beside one that waited': ([_failed_on('web', _unbound('one'))], 2),
    'a program that failed': ([], None),
    'a refused resource, beside one an earlier run left waiting': (
        [_failed_on('web', _unbound('one'), modified=EARLIER)],
        1,
    ),
}


@pytest.mark.parametrize('cause', list(OTHER_CAUSES))
def test_a_chain_that_failed_on_anything_else_is_not_dispatched_again(drill: Drill, cause: str) -> None:
    _step_9_estate(drill)
    resources, errored = OTHER_CAUSES[cause]
    runs = Chain(drill.stand, ['failure'], resources, errored=errored)
    runs.install()

    assert drill.run('9') == cli.STOPPED

    assert drill.record().verdict(steps.STEP_9) is Verdict.FAIL
    assert runs.dispatched() == 0


def test_a_claim_whose_pod_is_not_placed_is_not_waited_for(drill: Drill) -> None:
    _step_9_estate(drill)
    runs = Chain(drill.stand, ['failure'], [_failed_on('web', _unbound('one'))], node=None)
    runs.install()

    assert drill.run('9') == cli.STOPPED

    assert drill.record().verdict(steps.STEP_9) is Verdict.FAIL
    assert drill.stand.ran('kubectl', 'wait', 'pvc/one') == []
    assert runs.dispatched() == 0


@pytest.mark.parametrize(
    ('mover', 'verdict'),
    [({'result': 'Failed', 'logs': 'Fatal: no key found'}, Verdict.FAIL), (None, Verdict.NO_READING)],
)
def test_a_restore_that_does_not_end_stops_the_step(
    drill: Drill, mover: dict[str, str] | None, verdict: Verdict
) -> None:
    """A failed mover ends the wait with its log; one that has not reported yet ends it at the bound."""
    _step_9_estate(drill)
    runs = Chain(drill.stand, ['failure'], [_failed_on('web', _unbound('one'))])
    runs.install()
    drill.stand.answer('kubectl', 'wait', 'pvc/one', reply=done(exit=1, err='error: timed out waiting for it'))
    destination = {'status': {'latestMoverStatus': mover} if mover is not None else {}}
    drill.stand.answer('kubectl', 'get', 'replicationdestination', 'one', reply=done(json.dumps(destination)))

    assert drill.run('9') == cli.STOPPED

    assert drill.record().verdict(steps.STEP_9) is verdict
    assert runs.dispatched() == 0
    assert any('Fatal: no key found' in line for line in drill.said) == (mover is not None)


def test_a_chain_that_failed_on_anything_else_is_dispatched_again_on_the_word_alone(drill: Drill) -> None:
    """The word may come after the step stopped, and no key, carry or refresh is asked for with it."""
    _step_9_estate(drill)
    runs = Chain(drill.stand, ['failure', 'success'], [], errored=None)
    runs.install()
    drill.person.answers[f'`{steps.AGAIN}`'] = ['', steps.AGAIN]

    assert drill.run('9') == cli.STOPPED
    assert runs.dispatched() == 0
    _ = drill.run()

    assert drill.record().verdict(steps.STEP_9) is Verdict.PASS
    assert _watched(drill) == ['2', '2', '3']
    assert drill.stand.ran('credentials', *steps.RESTORE[1:]) == []
    assert drill.restored == []
    assert drill.stand.ran('pulumi', 'refresh') == []


def test_a_chain_whose_platform_stack_failed_is_not_dispatched_again(drill: Drill) -> None:
    _step_9_estate(drill)
    runs = Chain(drill.stand, ['failure'], [_failed_on('web', _unbound('one'))])
    runs.install()
    drill.stand.answer('gh', 'run', 'view', '--json', reply=_viewed(k8s_base='failure', apps='skipped'))

    assert drill.run('9') == cli.STOPPED

    assert drill.record().verdict(steps.STEP_9) is Verdict.FAIL
    assert runs.dispatched() == 0


def test_a_step_stopped_after_the_second_dispatch_resumes_on_the_run_it_created(drill: Drill) -> None:
    _step_9_estate(drill)
    runs = Chain(drill.stand, ['failure', 'success'], [_failed_on('web', _unbound('one'))])
    runs.install()
    drill.stand.answer('gh', 'run', 'view', '3', reply=done(exit=1, err='HTTP 502'))

    assert drill.run('9') == cli.STOPPED
    drill.stand.answer('gh', 'run', 'view', '3', reply=_viewed())
    assert drill.run() == cli.STOPPED  # at the pass readings, which nothing here sets up

    assert drill.record().verdict(steps.STEP_9) is Verdict.PASS
    assert _watched(drill) == ['2', '3', '3']
    assert runs.dispatched() == 1


# --------------------------------------------------------------------------
# A chain that ended while a database still recovered.
# --------------------------------------------------------------------------

#: While a workload was waited for in a run that ended at `LATER`, and before that wait began.
DURING_THE_WAIT, BEFORE_THE_WAIT = '2026-01-02T04:14:00Z', '2026-01-02T04:04:00Z'

RAN: dict[str, Any] = {'state': {'running': {'startedAt': STARTED}}}
NOT_READY = 'Minimum number of live Pods was not attained'


def _waits(reason: str) -> dict[str, Any]:
    return {'state': {'waiting': {'reason': reason}}}


def _answers_since(moment: str | None) -> list[dict[str, Any]]:
    """The database's conditions as CloudNativePG writes them: answering since `moment`, or not yet."""
    return [{'type': 'Ready', 'status': str(moment is not None), 'lastTransitionTime': moment or STARTED}]


def _failed_ledger(*, selector: str = 'ledger') -> list[dict[str, Any]]:
    """The ledger's Deployment and the Service in front of it, neither of which came up."""
    service = {'spec': {'selector': {'app': selector}, 'ports': [{'port': 80}]}}
    return [
        _failed_on('ledger', NOT_READY) | {'id': 'ledger/ledger'},
        _failed_on('ledger', 'Service does not target any Pods. Selected Pods may not be ready')
        | {'type': 'kubernetes:core/v1:Service', 'id': 'ledger/ledger', 'inputs': service},
    ]


def _recovering(
    drill: Drill,
    *,
    answers: str | None = None,
    secret: str = 'db-owner',
    init: Sequence[dict[str, Any]] = (),
    containers: Sequence[dict[str, Any]] = (RAN,),
) -> None:
    """The ledger reads `secret`, and its database, which owns `db-owner`, has answered since `answers`."""
    held = drill.stores.objects
    held[DB]['metadata']['uid'] = 'the-database'
    held[DB]['status']['conditions'] = _answers_since(answers)
    env = [{'name': 'DB', 'valueFrom': {'secretKeyRef': {'name': secret, 'key': 'uri'}}}]
    held[LEDGER]['spec']['template'] = {
        'metadata': {'labels': {'app': 'ledger', 'tier': 'server'}},
        'spec': {'containers': [{'name': 'server', 'env': env}]},
    }
    held[LEDGER._replace(kind=POD)]['status'] = {
        'initContainerStatuses': list(init),
        'containerStatuses': list(containers),
    }
    owned = 'web the-session \nledger db-owner the-database\nledger another somebody-else\n'
    drill.stand.answer('kubectl', 'get', 'secrets', reply=done(owned))


#: A recovery whose try failed: as the next one runs, and between the two.
RUNS_AGAIN: dict[str, Any] = {'state': {'running': {}}, 'lastState': {'terminated': {'exitCode': 1}}}
HELD_BACK: dict[str, Any] = {'state': {'waiting': {}}, 'lastState': {'terminated': {'exitCode': 1}}}


def _instance(drill: Drill, recovery: dict[str, Any]) -> None:
    """The database's pod, whose recovery stands at `recovery`."""
    statuses: list[dict[str, Any]] = [
        {'name': 'bootstrap-controller', 'ready': True, 'state': {'terminated': {'exitCode': 0}}},
        {'name': 'plugin-barman-cloud', 'ready': True, 'state': {'running': {}}},
        {'name': 'bootstrap-instance', 'ready': False, **recovery},
    ]
    waiting = [{'name': 'postgres', 'ready': False, 'state': {'waiting': {'reason': 'PodInitializing'}}}]
    pod = Ref(DB.namespace, POD, 'db-1')
    drill.stores.put(pod, status={'initContainerStatuses': statuses, 'containerStatuses': waiting})
    drill.stores.objects[pod]['metadata']['ownerReferences'] = [{'kind': DATABASE, 'name': 'db', 'uid': 'the-database'}]


def _recovery_fails(drill: Drill, stands: dict[str, Any] = RUNS_AGAIN) -> None:
    """A try of the recovery failed, and it now `stands` there."""
    drill.stores.objects[DB]['status'] |= {
        'conditions': _answers_since(None),
        'phase': live.UNRECOVERABLE,
        'phaseReason': 'bootstrap-instance failed.',
    }
    _instance(drill, stands)


def _waits_for_the_database(drill: Drill, *, then: Callable[[Drill], None], timed_out: bool = False) -> None:
    """The wait for the database, during which `then` happens to it."""

    def wait(_: tuple[str, ...]) -> Completed:
        then(drill)
        return done(exit=1, err='error: timed out waiting for the condition on clusters/db') if timed_out else done()

    drill.stand.answer('kubectl', 'wait', f'{KINDS[DATABASE]}/db', '--for=condition=Ready', reply=wait)


def _goes_on(drill: Drill) -> None:
    """The recovery neither ends nor fails."""
    drill.stores.objects[DB]['status']['phase'] = 'Setting up primary'
    _instance(drill, {'state': {'running': {}}})


def _comes_to_answer(drill: Drill) -> None:
    drill.stores.objects[DB]['status'] |= {
        'conditions': _answers_since('2026-01-02T04:20:00Z'),
        'phase': 'Cluster in healthy state',
    }


def test_a_chain_that_outran_a_recovery_is_dispatched_again_once_the_database_answers(drill: Drill) -> None:
    """The Service in front of the application failed with it, and a claim another workload waited for is waited for too."""
    _step_9_estate(drill)
    _recovering(drill, init=[RAN], containers=[_waits('PodInitializing')])
    _waits_for_the_database(drill, then=_comes_to_answer)
    runs = Chain(
        drill.stand, ['failure', 'success'], [*_failed_ledger(), _failed_on('web', _unbound('one'))], errored=3
    )
    runs.install()

    assert drill.run('9') == cli.DONE

    assert _watched(drill) == ['2', '3']
    waited, bound, again = (
        next(index for index, call in enumerate(drill.stand.calls) if _holds(call.argv, words))
        for words in (('wait', f'{KINDS[DATABASE]}/db'), ('wait', 'pvc/one'), ('gh', 'workflow', 'run'))
    )
    assert max(waited, bound) < again


def test_a_database_that_came_to_answer_as_its_application_was_waited_for_is_not_waited_for_again(
    drill: Drill,
) -> None:
    _step_9_estate(drill)
    _recovering(drill, answers=DURING_THE_WAIT)
    runs = Chain(drill.stand, ['failure', 'success'], _failed_ledger(), errored=2)
    runs.install()

    assert drill.run('9') == cli.DONE

    assert _watched(drill) == ['2', '3']
    assert drill.stand.ran('kubectl', 'wait', f'{KINDS[DATABASE]}/db') == []


def test_a_database_explains_one_run_until_the_operator_speaks(drill: Drill) -> None:
    """It came to answer anew within every run's wait, as one does that its own application takes down."""
    _step_9_estate(drill)
    _recovering(drill, answers=DURING_THE_WAIT)
    runs = Chain(drill.stand, ['failure'] * 4, _failed_ledger(), errored=2)
    runs.install()
    drill.person.answers[f'`{steps.AGAIN}`'] = ['', steps.AGAIN, '']

    assert drill.run('9') == cli.STOPPED
    assert drill.record().verdict(steps.STEP_9) is Verdict.FAIL
    assert runs.dispatched() == 1
    # The step run again is no word: the same run is read as it was, and the word is asked for.
    assert drill.run() == cli.STOPPED

    assert drill.record().verdict(steps.STEP_9) is Verdict.FAIL
    # One more on the word, and one by itself after it.
    assert runs.dispatched() == 3
    assert drill.person.answers[f'`{steps.AGAIN}`'] == []


UNEXPLAINED: dict[str, tuple[Callable[[Drill], None], list[dict[str, Any]]]] = {
    'a database that answered before the wait began': (
        lambda drill: _recovering(drill, answers=BEFORE_THE_WAIT),
        _failed_ledger(),
    ),
    'an image that is not pulled': (
        lambda drill: _recovering(drill, containers=[_waits('ImagePullBackOff')]),
        _failed_ledger(),
    ),
    'an image not pulled beside a container that runs': (
        lambda drill: _recovering(drill, containers=[RAN, _waits('ImagePullBackOff')]),
        _failed_ledger(),
    ),
    'a pod that is not placed': (lambda drill: _recovering(drill, containers=[]), _failed_ledger()),
    'a Secret its database did not make': (
        lambda drill: _recovering(drill, secret='another'),
        _failed_ledger(),
    ),
    'a Service of other pods': (_recovering, _failed_ledger(selector='nothing')),
    'a workload with no database, beside one that waited': (
        _recovering,
        [*_failed_ledger(), _failed_on('web', NOT_READY)],
    ),
}


@pytest.mark.parametrize('cause', list(UNEXPLAINED))
def test_a_database_still_recovering_explains_no_failure_but_its_applications_wait(drill: Drill, cause: str) -> None:
    _step_9_estate(drill)
    arrange, resources = UNEXPLAINED[cause]
    arrange(drill)
    runs = Chain(drill.stand, ['failure'], resources, errored=len(resources))
    runs.install()

    assert drill.run('9') == cli.STOPPED

    assert drill.record().verdict(steps.STEP_9) is Verdict.FAIL
    assert drill.stand.ran('kubectl', 'wait', f'{KINDS[DATABASE]}/db') == []
    assert runs.dispatched() == 0


def _ledger_waits_for_a_claim(drill: Drill, ends: list[str]) -> Chain:
    """A run whose ledger ended waiting for a claim of its own, which restores itself."""
    runs = Chain(drill.stand, ends, [_failed_on('ledger', _unbound('uploads')) | {'id': 'ledger/ledger'}])
    runs.install()
    claim = {
        'metadata': {'namespace': 'ledger', 'name': 'uploads', 'annotations': {steps.SELECTED_NODE: 'cp1'}},
        'spec': {'dataSourceRef': {'kind': DESTINATION, 'name': 'uploads'}},
    }
    drill.stand.answer('kubectl', 'get', 'persistentvolumeclaims', reply=done(json.dumps({'items': [claim]})))
    return runs


def test_an_application_with_its_claim_and_its_database_still_to_come_has_both_waited_for(drill: Drill) -> None:
    _step_9_estate(drill)
    _recovering(drill, containers=[])
    _waits_for_the_database(drill, then=_comes_to_answer)
    runs = _ledger_waits_for_a_claim(drill, ['failure', 'success'])

    assert drill.run('9') == cli.DONE

    assert len(drill.stand.ran('kubectl', 'wait', 'pvc/uploads')) == 1
    assert len(drill.stand.ran('kubectl', 'wait', f'{KINDS[DATABASE]}/db')) == 1
    assert runs.dispatched() == 1


def test_a_recovery_that_fails_is_said_once_and_waited_for_until_the_database_answers(drill: Drill) -> None:
    _step_9_estate(drill)
    _recovering(drill)
    turns = iter((_recovery_fails, _recovery_fails, _comes_to_answer))

    def wait(_: tuple[str, ...]) -> Completed:
        turn = next(turns)
        turn(drill)
        return done() if turn is _comes_to_answer else done(exit=1, err='error: timed out waiting for the condition')

    drill.stand.answer('kubectl', 'wait', f'{KINDS[DATABASE]}/db', '--for=condition=Ready', reply=wait)
    runs = Chain(drill.stand, ['failure', 'success'], _failed_ledger(), errored=2)
    runs.install()

    assert drill.run('9') == cli.DONE

    assert len([line for line in drill.said if 'delete pod db-1' in line]) == 1
    assert runs.dispatched() == 1


@pytest.mark.parametrize('then', [_recovery_fails, _goes_on], ids=['fails', 'goes on'])
def test_a_recovery_that_does_not_end_in_the_hour_is_no_reading(drill: Drill, then: Callable[[Drill], None]) -> None:
    _step_9_estate(drill)
    _recovering(drill)
    _waits_for_the_database(drill, then=then, timed_out=True)
    runs = Chain(drill.stand, ['failure'], _failed_ledger(), errored=2)
    runs.install()

    assert drill.run('9') == cli.STOPPED

    assert drill.record().verdict(steps.STEP_9) is Verdict.NO_READING
    assert len(drill.stand.ran('kubectl', 'wait', f'{KINDS[DATABASE]}/db')) == steps.BOUND_TURNS
    assert runs.dispatched() == 0
    assert any('delete pod db-1' in line for line in drill.said) == (then is _recovery_fails)


def _web_restored_from(logs: str) -> Callable[[Drill], None]:
    return lambda drill: _restore(drill.stores, FILES, logs)


def _recent_restored(size: int) -> Callable[[Drill], None]:
    return lambda drill: drill.stores.restored.update(recent=size)


def _recovered(history: str, *, timeline: str = '00000003') -> Callable[[Drill], None]:
    def change(drill: Drill) -> None:
        drill.stores.position, drill.stores.history = f'{timeline}|0/9000028', history

    return change


CAME_BACK: dict[str, tuple[Callable[[Drill], None], str, Verdict]] = {
    'a claim from an older copy': (
        _web_restored_from('restoring snapshot 40dc1520 of [/data] at 2026-12-01 by root@volsync to .'),
        'web/files',
        Verdict.FAIL,
    ),
    'a claim that had a copy, empty': (_web_restored_from('No eligible snapshots found'), 'web/files', Verdict.FAIL),
    'a claim whose restore says nothing': (_web_restored_from(''), 'web/files', Verdict.NO_READING),
    'a claim of no file, with files': (
        lambda drill: _restore(drill.stores, UPLOADS, 'restoring snapshot 40dc1520 of [/data] at 2026-12-01 by x to .'),
        'ledger/uploads',
        Verdict.FAIL,
    ),
    'a database recovered short of its last write': (_recovered('2\t0/7000000\tx\n'), 'ledger/db', Verdict.FAIL),
    'a database recovered to exactly its last write': (_recovered('2\t0/7000100\tx\n'), 'ledger/db', Verdict.PASS),
    'a database recovered twice': (
        _recovered('2\t0/8000000\tx\n3\t0/9000000\tx\n', timeline='00000004'),
        'ledger/db',
        Verdict.PASS,
    ),
    'a database of another history': (_recovered('1\t0/9000000\tx\n'), 'ledger/db', Verdict.FAIL),
    'a database that began afresh': (_recovered('', timeline='00000001'), 'ledger/db', Verdict.FAIL),
    'a metrics store from another backup': (_recent_restored(4802864568), 'recent', Verdict.FAIL),
    'a metrics store from a larger backup': (_recent_restored(4900000000), 'recent', Verdict.FAIL),
    'the history store from another backup': (
        lambda drill: drill.stores.restored.update(history=4802864568),
        'history',
        Verdict.FAIL,
    ),
}


@pytest.mark.parametrize('case', list(CAME_BACK))
def test_each_store_is_held_to_its_last_copy(drill: Drill, case: str) -> None:
    _step_9_estate(drill)
    change, store, verdict = CAME_BACK[case]
    change(drill)

    assert drill.run('9') == (cli.DONE if verdict is Verdict.PASS else cli.STOPPED)

    assert drill.record().verdict(steps.STEP_9) is verdict
    assert any(line.startswith(f'{verdict}: ') and store in line for line in drill.said)


@pytest.mark.parametrize(
    ('typed', 'exit_status'), [('4863344721', cli.DONE), ('4802864568', cli.STOPPED), ('', cli.STOPPED)]
)
def test_a_metrics_store_whose_first_pod_is_gone_is_held_to_the_bytes_the_operator_reads(
    drill: Drill, typed: str, exit_status: int
) -> None:
    _step_9_estate(drill)
    del drill.stores.restored['recent']
    drill.person.answers['names no bytes restored'] = [typed]

    assert drill.run('9') == exit_status


def test_a_short_recovery_stops_the_close_until_the_database_is_kept(drill: Drill) -> None:
    """The word holds across a stop of the step until the database is recovered again, and what the drill read of the chain is not read again."""
    _step_9_estate(drill)
    keep = ('--keep', 'ledger/db@first')
    drill.stand.answer('make-again', reply=done('db stopped SHORT of its archive', exit=1))
    drill.stand.answer('make-again', *keep, reply=done())
    # The database misspelled, then the uid left out, then a timeline in its place, then both as `make-again` takes them.
    drill.person.answers['make-again left'] = [
        '',
        '--keep ledger/bd@first',
        '--keep ledger/db',
        '--keep ledger/db@00000002',
        ' '.join(keep),
    ]

    assert drill.run('9') == cli.STOPPED
    assert 'make-again' not in drill.record().passed_parts(steps.STEP_9)
    _ = drill.run()

    assert drill.record().verdict(steps.STEP_9) is Verdict.PASS
    assert drill.stand.ran('make-again')[-1].argv[-2:] == keep
    assert _watched(drill) == ['2']
    assert 'stopped SHORT' in (drill.directory / 'step-9.log').read_text()

    drill.stores.objects[DB]['metadata']['uid'] = 'second'
    assert drill.run('9') == cli.STOPPED


#: The claims of `FILES` and `UPLOADS`, and what a restore's log says of one that comes back empty.
FILES_CLAIM, UPLOADS_CLAIM = FILES._replace(kind=CLAIM), UPLOADS._replace(kind=CLAIM)
EMPTY = 'No eligible snapshots found'


def _made(drill: Drill, claim: Ref, logs: str, *, uid: str, at: dt.datetime = NOW) -> None:
    """`claim` as made at `at` under `uid`, bound, with what its restore logged."""
    drill.stores.put(claim, status={'phase': 'Bound'})
    drill.stores.objects[claim]['metadata'] |= {'uid': uid, 'creationTimestamp': at.isoformat()}
    _restore(drill.stores, claim, logs)


@dataclass
class _Repositories:
    """The backup bucket as `make-again` reads it: one copy of each claim, taken since it was made."""

    def snapshots(self, claim: Claim) -> tuple[Snapshot, ...]:
        del claim
        return (Snapshot('5f1e', hidden=False, stored=NOW + dt.timedelta(minutes=5)),)


@dataclass
class _Reading:
    """The cluster as `make-again` reads it where nothing is gone."""

    held: Stores

    def read(self) -> live.Live:
        return live.Live(self.held.objects)


def _makes_again(drill: Drill) -> None:
    """`make-again` itself over the claims of the estate, by the command line the drill starts it with."""

    def apply(urns: Sequence[str], *, take_over: bool) -> int:
        pytest.fail(f'an apply of {urns}, taking over: {take_over}')

    def run(argv: tuple[str, ...]) -> Completed:
        given, said = make_again.build_parser().parse_args(argv[1:]), list[str]()
        claims = drill.stores.declared(drill.checkout, {}).claims
        code = make_again_run.Run(
            declared=Declared(claims, (), {}),
            cluster=cast('live.Cluster', _Reading(drill.stores)),
            buckets=cast('make_again_run.Buckets', _Repositories()),
            apply=apply,
            keep=dict(given.keep),
            say=said.append,
            pause=lambda: pytest.fail('nothing is waited for'),
            now=lambda: drill.now,
            rebuilt=given.rebuilt,
            accept_empty=dict(given.accept_empty),
            accept_unread=dict(given.accept_unread),
        ).go()
        return done('\n'.join(said) + '\n', exit=code)

    drill.stand.answer('make-again', reply=run)


def _emptied(drill: Drill) -> None:
    """Step 9 after a loss, over a claim that came back empty and was backed up since, beside one that was filled."""
    _step_9_after_a_loss(drill)
    _makes_again(drill)
    _made(drill, FILES_CLAIM, EMPTY, uid='first')
    _made(drill, UPLOADS_CLAIM, 'restoring snapshot 0ff74383 of [/data] at 2026-12-20 by root@volsync to .', uid='u')


def test_a_claim_accepted_as_empty_is_not_asked_about_again_until_it_is_made_again(drill: Drill) -> None:
    _emptied(drill)
    drill.person.answers['make-again left'] = ['--accept-empty web/files@first']

    assert [drill.run('9') for _ in range(2)] == [cli.DONE, cli.DONE]
    assert len(drill.person.asked) == 1

    _made(drill, FILES_CLAIM, EMPTY, uid='second')
    assert drill.run('9') == cli.STOPPED


#: What is typed of an emptied claim, and is not what `make-again` printed of it.
NOT_TAKEN: dict[str, str] = {
    'of an earlier making': '--accept-empty web/files@zeroth',
    'of no making': '--accept-empty web/files',
    'without its claim': '--accept-empty',
    'of another claim': '--accept-empty web/another@first',
    'of a claim that was filled': '--accept-unread ledger/uploads@u',
    'by the flag for another reading': '--accept-unread web/files@first',
    'beside another that is right': '--accept-empty web/files@first --accept-empty ledger/uploads@first',
    'by the answer to another question': 'accept claim web/files',
}


@pytest.mark.parametrize('typed', list(NOT_TAKEN.values()), ids=list(NOT_TAKEN))
def test_an_answer_that_accepts_nothing_make_again_left_is_asked_for_again(drill: Drill, typed: str) -> None:
    _emptied(drill)
    drill.person.answers['make-again left'] = [typed, '']

    assert drill.run('9') == cli.STOPPED

    assert len(drill.person.asked) == 2
    assert not drill.record().fact(steps.ACCEPTED_EMPTY)
    assert not drill.record().fact(steps.ACCEPTED_UNREAD)
    # `make-again` takes minutes, and is not run again for a slip of the hand.
    assert len(drill.stand.ran('make-again')) == 1


def test_the_command_make_again_printed_is_an_answer_whole(drill: Drill) -> None:
    _emptied(drill)
    _made(drill, UPLOADS_CLAIM, '', uid='u')
    printed = 'mise x uv -- uv run make-again --rebuilt --accept-empty web/files@first --accept-unread ledger/uploads@u'
    drill.person.answers['make-again left'] = [f'`{printed}`']

    assert drill.run('9') == cli.DONE


def _one_accepted_as_empty_beside_an_unread_one(drill: Drill) -> None:
    """Step 9 stopped with `web/files` accepted, and `ledger/uploads` left."""
    _emptied(drill)
    _made(drill, UPLOADS_CLAIM, '', uid='u')
    drill.person.answers['make-again left'] = ['--accept-empty web/files@first', '']
    assert drill.run('9') == cli.STOPPED


def test_the_commands_printed_after_an_accepted_claim_was_made_again_are_taken_whole(drill: Drill) -> None:
    _one_accepted_as_empty_beside_an_unread_one(drill)
    _made(drill, FILES_CLAIM, EMPTY, uid='second')
    drill.person.answers['make-again left'] = ['']
    assert drill.run('9') == cli.STOPPED

    log = (drill.directory / 'step-9.log').read_text()
    for_files, for_uploads = re.findall(r' {4}(mise x uv -- uv run make-again .*)$', log, re.MULTILINE)[-2:]
    drill.person.answers['make-again left'] = [for_files, for_uploads]
    assert drill.run('9') == cli.DONE


def test_an_accepted_claim_that_is_declared_without_a_backup_since_does_not_hold_the_step(drill: Drill) -> None:
    """`make-again` refuses an acceptance of such a claim ahead of any work."""
    _one_accepted_as_empty_beside_an_unread_one(drill)
    drill.stores.sources = [UPLOADS]
    for kind in (SOURCE, DESTINATION):
        del drill.stores.objects[FILES._replace(kind=kind)]

    drill.person.answers['make-again left'] = ['--accept-unread ledger/uploads@u']
    assert drill.run('9') == cli.DONE


def _to_the_close_with_an_unread_claim(drill: Drill) -> None:
    """A deliberate run whose restores of `FILES`, which had a copy, says nothing, and of `UPLOADS`, which had none, came back empty."""
    _estate_to_the_close(drill)
    _makes_again(drill)
    _made(drill, FILES_CLAIM, '', uid='the-uid-of-files')
    _made(drill, UPLOADS_CLAIM, EMPTY, uid='the-uid-of-uploads')
    drill.person.answers['make-again left'] = [
        '--accept-empty ledger/uploads@the-uid-of-uploads --accept-unread web/files@the-uid-of-files'
    ]


def _summary(drill: Drill) -> str:
    return next(line for line in reversed(drill.said) if line.startswith('| Step |'))


def test_a_deliberate_run_over_a_claim_accepted_unread_ends_and_names_the_copy_it_was_not_compared_with(
    drill: Drill,
) -> None:
    _to_the_close_with_an_unread_claim(drill)

    assert drill.run() == cli.DONE

    assert len(drill.person.asked) == 1
    assert re.search(r'web/files.*the-uid-of-files.*0ff74383', _summary(drill))
    assert re.search(r'ledger/uploads.*the-uid-of-uploads', _summary(drill))


def test_a_claim_made_again_after_its_acceptance_is_held_to_its_last_copy_and_named_no_more(drill: Drill) -> None:
    """A resume runs no part again that has passed, so what `make-again` took is read against what stands."""
    _to_the_close_with_an_unread_claim(drill)
    _recovered('2\t0/7000000\tx\n')(drill)
    drill.person.answers['came back short'] = ['no', 'accept database ledger/db']
    assert drill.run() == cli.STOPPED

    _made(drill, FILES_CLAIM, '', uid='another')
    assert drill.run() == cli.STOPPED
    assert drill.record().verdict(steps.STEP_9) is Verdict.NO_READING

    _web_restored_from('restoring snapshot 0ff74383 of [/data] at 2026-12-20 by root@volsync to .')(drill)
    assert drill.run() == cli.DONE
    assert 'web/files' not in _summary(drill)
    assert 'the-uid-of-uploads' in _summary(drill)


#: What the store is called that the operator may accept, by the case of `CAME_BACK`.
SHORT_STORES: dict[str, str] = {
    'a claim from an older copy': 'claim web/files',
    'a claim that had a copy, empty': 'claim web/files',
    'a database recovered short of its last write': 'database ledger/db',
    'a database of another history': 'database ledger/db',
    'a database that began afresh': 'database ledger/db',
    'a metrics store from another backup': 'metrics store recent',
}


def _accepted(drill: Drill) -> dict[str, dict[str, Any]]:
    return cast('dict[str, dict[str, Any]]', drill.record().fact(steps.ACCEPTED) or {})


@pytest.mark.parametrize('case', [case for case, (_, _, verdict) in CAME_BACK.items() if verdict is not Verdict.PASS])
def test_a_store_that_came_back_short_is_accepted_by_its_name_and_no_other_store_is(drill: Drill, case: str) -> None:
    _step_9_estate(drill)
    CAME_BACK[case][0](drill)
    store = SHORT_STORES.get(case)
    drill.person.answers['came back short'] = [f'accept {store}']

    assert drill.run('9') == (cli.STOPPED if store is None else cli.DONE)

    assert set(_accepted(drill)) == ({store} if store else set())
    assert len(drill.person.asked) == (1 if store else 0)


def test_a_history_short_of_its_baseline_stops_the_step_and_is_not_offered(drill: Drill) -> None:
    _step_9_estate(drill)
    drill.kept(readings.METRICS, readings.Metrics(rows=150, earliest=EARLIEST))

    assert drill.run('9') == cli.STOPPED

    assert drill.person.asked == []


@pytest.mark.parametrize(('days', 'back'), [(730, True), (725, True), (690, False), (1, False)], ids=lambda it: str(it))
def test_a_history_whose_retention_deletes_came_back_where_it_reaches_as_far_as_it_keeps(days: int, back: bool) -> None:
    """Its earliest sample has moved since the baseline and its oldest rows have gone; a store that starts later than that is short."""
    baseline = readings.Metrics(rows=1_000, earliest=f'{(NOW - dt.timedelta(days=731)).timestamp():.0f}')
    reading = readings.Metrics(rows=900, earliest=f'{(NOW - dt.timedelta(days=days)).timestamp():.0f}')

    assert readings.history_back(baseline, reading, at=NOW) is back


#: A store that came back short, and the same one come back from something else or less far.
ANOTHER_SHORTFALL: dict[str, tuple[str, Callable[[Drill], None], Callable[[Drill], None]]] = {
    'a claim from another snapshot': (
        'claim web/files',
        _web_restored_from('restoring snapshot 40dc1520 of [/data] at 2026-12-01 by root@volsync to .'),
        _web_restored_from('restoring snapshot 1b7e09aa of [/data] at 2026-11-01 by root@volsync to .'),
    ),
    'a claim that is empty now': (
        'claim web/files',
        _web_restored_from('restoring snapshot 40dc1520 of [/data] at 2026-12-01 by root@volsync to .'),
        _web_restored_from('No eligible snapshots found'),
    ),
    'a database that came less far': (
        'database ledger/db',
        _recovered('2\t0/7000000\tx\n'),
        _recovered('2\t0/6000000\tx\n'),
    ),
    'a metrics store from a larger backup': (
        'metrics store recent',
        _recent_restored(4802864568),
        _recent_restored(4850000000),
    ),
}


@pytest.mark.parametrize('case', list(ANOTHER_SHORTFALL))
def test_an_acceptance_holds_for_its_own_shortfall_and_no_other(drill: Drill, case: str) -> None:
    store, accepted, another = ANOTHER_SHORTFALL[case]
    _step_9_estate(drill)
    accepted(drill)
    drill.person.answers['came back short'] = [f'accept {store}']

    assert [drill.run('9') for _ in range(2)] == [cli.DONE, cli.DONE]
    assert len(drill.person.asked) == 1

    another(drill)
    assert drill.run('9') == cli.STOPPED
    assert len(drill.person.asked) == 2


@pytest.mark.parametrize(
    'answer', ['yes', 'accept database ledger/db', None], ids=['another word', 'another store', 'none']
)
def test_an_answer_that_does_not_name_the_store_stops_the_step_and_asks_of_no_other(
    drill: Drill, answer: str | None
) -> None:
    _step_9_estate(drill)
    _web_restored_from('No eligible snapshots found')(drill)
    _recovered('2\t0/7000000\tx\n')(drill)
    drill.person.answers['came back short'] = [] if answer is None else [answer]

    assert drill.run('9') == cli.STOPPED

    assert len(drill.person.asked) == 1
    assert _accepted(drill) == {}


def test_an_answer_copied_with_what_stands_around_it_is_no_other_answer(drill: Drill) -> None:
    _step_9_estate(drill)
    _recovered('2\t0/7000000\tx\n')(drill)
    drill.person.answers['came back short'] = ['`accept database ledger/db` ']

    assert drill.run('9') == cli.DONE


@pytest.mark.parametrize('case', ['the history store from another backup', 'a claim whose restore says nothing'])
def test_a_short_store_is_named_and_not_asked_about_while_another_reading_stops_the_step(
    drill: Drill, case: str
) -> None:
    _step_9_estate(drill)
    CAME_BACK[case][0](drill)
    _recovered('2\t0/7000000\tx\n')(drill)
    drill.person.answers['came back short'] = ['accept database ledger/db']

    assert drill.run('9') == cli.STOPPED

    assert drill.person.asked == []
    assert _accepted(drill) == {}
    # The bytes from 0/7000000 to 0/7000100.
    assert any('database ledger/db' in line and '256' in line for line in drill.said)


def test_a_question_for_a_stores_bytes_left_unanswered_is_the_last(drill: Drill) -> None:
    _step_9_estate(drill)
    drill.stores.restored.clear()

    assert drill.run('9') == cli.STOPPED

    assert len(drill.person.asked) == 1


def test_a_store_that_came_back_whole_after_all_is_no_longer_recorded_as_short(drill: Drill) -> None:
    _step_9_estate(drill)
    _recovered('2\t0/7000000\tx\n')(drill)
    drill.person.answers['came back short'] = ['accept database ledger/db']
    assert drill.run('9') == cli.DONE

    _recovered('2\t0/7000100\tx\n')(drill)

    assert drill.run('9') == cli.DONE
    assert _accepted(drill) == {}


def _estate_to_the_close(drill: Drill) -> None:
    """Step 9 and the pass readings ahead, over the baselines step 0 takes of the estate, and a rebuilt cluster that serves."""
    assert drill.run('0') == cli.DONE
    taken = drill.record().data['baselines']
    _step_9_estate(drill)
    for name, reading in taken.items():
        drill.record().keep_baseline(name, reading)
    drill.record().keep_fact(steps.SCOPE_CHECKS, [list[str]()])
    drill.stand.answer(
        *('gh', 'workflow', 'list'),
        reply=done(
            json.dumps([{'path': f'.github/workflows/{it}', 'state': 'active'} for it in steps.FROZEN_WORKFLOWS])
        ),
    )
    _serves(drill)
    drill.person.asked.clear()


def test_a_run_with_a_kept_database_closes_and_says_what_the_database_lacks(drill: Drill) -> None:
    _estate_to_the_close(drill)
    _recovered('2\t0/7000000\tx\n')(drill)
    keep = ('--keep', 'ledger/db@first')
    drill.stand.answer('make-again', reply=done('db stopped SHORT of its archive', exit=1))
    drill.stand.answer('make-again', *keep, reply=done())
    drill.person.answers |= {
        'make-again left': [' '.join(keep)],
        'came back short': ['accept database ledger/db'],
    }

    assert drill.run() == cli.DONE

    assert drill.record().verdict(steps.PASS_READINGS_KEY) is Verdict.PASS
    lacks = _accepted(drill)['database ledger/db']['lacks']
    # The bytes from 0/7000000 to 0/7000100.
    assert '256' in lacks
    assert any(line.startswith('| Step |') and lacks in line for line in drill.said)


@pytest.mark.parametrize('stands', [RUNS_AGAIN, HELD_BACK], ids=['runs again', 'held back'])
def test_a_recovery_that_fails_is_named_with_the_log_of_the_try_that_failed(
    drill: Drill, stands: dict[str, Any]
) -> None:
    """While the next try runs, the container's own log is that one's, and the kubelet has the other as the previous."""
    _step_9_estate(drill)
    Chain(drill.stand, ['failure'], [], errored=None).install()
    drill.stores.objects[DB]['metadata']['uid'] = 'the-database'
    _recovery_fails(drill, stands)
    recovery = ('kubectl', 'logs', 'pod/db-1', 'bootstrap-instance')
    failed = done('FATAL: WAL ends before end of online backup')
    drill.stand.answer(*recovery, reply=done('Starting webserver') if stands is RUNS_AGAIN else failed)
    drill.stand.answer(
        *recovery,
        '--previous',
        reply=failed if stands is RUNS_AGAIN else done('unable to retrieve container logs'),
    )

    assert drill.run('9') == cli.STOPPED

    (named,) = [line for line in drill.said if 'does not come up' in line]
    assert 'delete pod db-1' in named
    assert 'FATAL: WAL ends before end of online backup' in named
    assert 'Starting webserver' not in named


# --------------------------------------------------------------------------
# The pass readings.
# --------------------------------------------------------------------------

POOL = conventions.LAN_POOL
BRIDGE = 'br7'
LINK_LOCAL = str(conventions.HOMELAB_NODE_LINK_LOCAL)
#: What each Gateway asks for, and its Service then holds.
ASKED: dict[str, list[str]] = {
    conventions.GATEWAY_INTERNET: ['10.20.0.11', '2001:db8::a', '203.0.113.10', '2001:db8::10'],
    conventions.GATEWAY_LAN: [str(POOL.default_vip.v4), str(POOL.default_vip.v6)],
}
UPLOAD = 'Uploading kluster-2026-11-21T08:05:00Z.snap.age to bucket b with key '
WAITED = [job for job in schedule.SCHEDULED_JOBS if jobs.soon(job)]


def _gateway_services(drill: Drill, held: dict[str, list[str]]) -> None:
    """The Services Cilium made for the Gateways, holding the addresses of `held`, beside one that is no Gateway's."""
    services = [
        {
            'metadata': {'name': f'cilium-gateway-{name}', 'ownerReferences': [{'kind': 'Gateway', 'name': name}]},
            'status': {'loadBalancer': {'ingress': [{'ip': address} for address in addresses]}},
        }
        for name, addresses in held.items()
    ]
    other: dict[str, Any] = {'metadata': {'name': 'node-check'}, 'status': {'loadBalancer': {}}}
    drill.stand.answer('kubectl', 'get', 'services', reply=done(json.dumps({'items': [*services, other]})))


def _bgp_routes(drill: Drill, *, v4: Sequence[str], v6: Sequence[str], link_local: str = LINK_LOCAL) -> None:
    """The gateway's kernel table, with a route to each of `v4` and `v6`, in the lines `ip` prints."""
    routes4 = [f'{vip} nhid 41 via {conventions.HOMELAB_NODE_IPV4} dev {BRIDGE} metric 20' for vip in v4]
    routes6 = [f'{vip} nhid 43 via {link_local} dev {BRIDGE} metric 20 pref medium' for vip in v6]
    drill.stand.answer('ssh', 'ip', 'route', reply=done('\n'.join(routes4) + '\n'))
    drill.stand.answer('ssh', 'ip', '-6', 'route', reply=done('\n'.join(routes6) + '\n'))


VIPS4, VIPS6 = zip(*((str(vip.v4), str(vip.v6)) for vip in (POOL.default_vip, POOL.media_vip)), strict=True)


def _neighbors(*rows: str) -> Reply:
    return done(''.join(f'{LINK_LOCAL} {row}\n' for row in rows))


def _uploaded(drill: Drill, key: str) -> None:
    drill.stand.answer('kubectl', 'logs', f'jobs.batch/{schedule.ETCD_SNAPSHOT.cronjob}-1', reply=done(UPLOAD + key))


def _gateways(drill: Drill, asked: dict[str, list[str]]) -> None:
    held = [
        {
            'metadata': {'name': name},
            'spec': {'addresses': [{'type': 'IPAddress', 'value': address} for address in addresses]},
        }
        for name, addresses in asked.items()
    ]
    drill.stand.answer('kubectl', 'get', 'gateways.gateway.networking.k8s.io', reply=done(json.dumps({'items': held})))


def _serves(drill: Drill) -> None:
    """The rebuilt cluster as one that serves, by each reading of it, and the gateway that routes to it."""
    # It holds no run of before the loss.
    for ref in [ref for ref in drill.stores.objects if ref.kind == JOB]:
        del drill.stores.objects[ref]
    for job in WAITED:
        drill.stores.job(f'{job.cronjob}-1', job.cronjob, job.namespace)
    _uploaded(drill, 'etcd/kluster-2026-11-21T08:05:00Z.snap.age')
    _gateways(drill, ASKED)
    # In the order Cilium assigned them, which is its own.
    _gateway_services(drill, {name: addresses[::-1] for name, addresses in ASKED.items()})
    _bgp_routes(drill, v4=VIPS4, v6=VIPS6)
    drill.stand.answer(
        'ssh', 'ip', '-6', 'neigh', reply=_neighbors(f'dev {BRIDGE} lladdr {conventions.HOMELAB_NODE_MAC} REACHABLE')
    )


def _pass_estate(drill: Drill) -> None:
    """The pass readings alone ahead, with step 9 passed."""
    _estate_to_the_close(drill)
    drill.passed(steps.STEP_9)
    drill.stand.calls.clear()


def test_a_cluster_that_serves_passes_with_the_rest_named_as_the_operators(drill: Drill) -> None:
    _pass_estate(drill)

    assert drill.run('pass') == cli.DONE

    (owed,) = _owed(drill)
    assert schedule.STATE_UPKEEP.cronjob in owed
    assert any(owed in line for line in drill.said)


def _owed(drill: Drill) -> list[str]:
    return cast('list[str]', drill.record().fact(steps.OWED))


def _certificate_wait(said: str, namespace: str) -> Callable[[Drill], None]:
    """The wait for the certificates of `namespace` failing with what `kubectl` says, its standard error in its output."""
    return lambda drill: drill.stand.answer('kubectl', '-n', namespace, 'wait', reply=done(said, exit=1))


def _holds_all_but(key: tuple[str, str]) -> Callable[[Drill], None]:
    held = {each: names for each, names in CERTIFICATES.items() if each != key}
    return lambda drill: _holds_certificates(drill.stand, held)


def _not_read(kind: str) -> Callable[[Drill], None]:
    return lambda drill: drill.stand.answer('kubectl', 'get', kind, reply=_no_answer)


#: Each way a rebuilt cluster does not serve, by the part that reads it.
NOT_SERVED: dict[str, tuple[Callable[[Drill], None], str, Verdict]] = {
    "a zone's certificate that is not issued": (
        _certificate_wait(
            'error: timed out waiting for the condition on certificates/a', conventions.GATEWAY_NAMESPACE
        ),
        'certificates',
        Verdict.FAIL,
    ),
    "a raw port's certificate that is not issued": (
        _certificate_wait('error: timed out waiting for the condition on certificates/a', 'stdiscosrv'),
        'certificates',
        Verdict.FAIL,
    ),
    'a wait for the certificates that was not had': (
        _certificate_wait('Unable to connect to the server: connect: connection timed out', 'stdiscosrv'),
        'certificates',
        Verdict.NO_READING,
    ),
    'no certificate for a served zone': (
        _holds_all_but((conventions.GATEWAY_NAMESPACE, conventions.routes.served_zones()[-1])),
        'certificates',
        Verdict.FAIL,
    ),
    'certificates that are not read': (
        _not_read('certificates.cert-manager.io'),
        'certificates',
        Verdict.NO_READING,
    ),
    'Gateways that are not read': (
        _not_read('gateways.gateway.networking.k8s.io'),
        'addresses',
        Verdict.NO_READING,
    ),
    'Services that are not read': (_not_read('services'), 'addresses', Verdict.NO_READING),
    'a Gateway that asks for a name': (
        lambda drill: _gateways(drill, {conventions.GATEWAY_LAN: ['lan.invalid']}),
        'addresses',
        Verdict.NO_READING,
    ),
    'a Gateway short of an address': (
        lambda drill: _gateway_services(drill, ASKED | {conventions.GATEWAY_LAN: [str(POOL.default_vip.v4)]}),
        'addresses',
        Verdict.FAIL,
    ),
    'a Gateway with an address of another': (
        lambda drill: _gateway_services(
            drill,
            ASKED | {conventions.GATEWAY_LAN: [*ASKED[conventions.GATEWAY_LAN], str(POOL.media_vip.v4)]},
        ),
        'addresses',
        Verdict.FAIL,
    ),
    'a Gateway with no Service': (
        lambda drill: _gateway_services(drill, {conventions.GATEWAY_INTERNET: ASKED[conventions.GATEWAY_INTERNET]}),
        'addresses',
        Verdict.FAIL,
    ),
    'no Gateway': (lambda drill: _gateways(drill, {}), 'addresses', Verdict.FAIL),
    'a VIP the gateway has no IPv4 route to': (
        lambda drill: _bgp_routes(drill, v4=VIPS4[:1], v6=VIPS6),
        'routes',
        Verdict.FAIL,
    ),
    'no IPv6 route at all': (lambda drill: _bgp_routes(drill, v4=VIPS4, v6=()), 'routes', Verdict.FAIL),
    'an IPv6 route through another next hop': (
        lambda drill: _bgp_routes(drill, v4=VIPS4, v6=VIPS6, link_local='::ffff:192.168.70.10'),
        'routes',
        Verdict.FAIL,
    ),
    'a next hop nothing answers at': (
        lambda drill: drill.stand.answer('ssh', 'ip', '-6', 'neigh', reply=_neighbors(f'dev {BRIDGE} FAILED')),
        'routes',
        Verdict.FAIL,
    ),
    'a next hop that answers on another link alone': (
        lambda drill: drill.stand.answer(
            'ssh', 'ip', '-6', 'neigh', reply=_neighbors(f'dev br0 lladdr {conventions.HOMELAB_NODE_MAC} STALE')
        ),
        'routes',
        Verdict.FAIL,
    ),
    'a scheduled job whose runs fail': (
        lambda drill: drill.stores.fails.add(schedule.OCI_METRICS_PULL.cronjob),
        'first runs',
        Verdict.FAIL,
    ),
    'a snapshot whose log names no object': (lambda drill: _uploaded(drill, ''), 'first runs', Verdict.FAIL),
    'a snapshot that does not restore': (
        lambda drill: drill.stores.fails.add(schedule.ETCD_RESTORE_VERIFY.cronjob),
        'first runs',
        Verdict.FAIL,
    ),
}


@pytest.mark.parametrize('case', list(NOT_SERVED))
def test_a_cluster_that_does_not_serve_stops_the_pass_readings_at_the_part_that_reads_it(
    drill: Drill, case: str
) -> None:
    _pass_estate(drill)
    change, part, verdict = NOT_SERVED[case]
    change(drill)

    assert drill.run('pass') == cli.STOPPED

    parts = [each.name for each in steps.PASS_READINGS.parts]
    assert drill.record().passed_parts('pass') == tuple(parts[: parts.index(part)])
    assert drill.record().verdict('pass') is verdict


@pytest.mark.parametrize(
    'unread',
    [('ssh',), ('ssh', 'ip', '-6', 'route'), ('ssh', 'ip', '-6', 'neigh')],
    ids=['anything', 'the IPv6 routes', 'the neighbor table'],
)
def test_a_gateway_that_is_not_read_from_here_is_owed_until_it_is(drill: Drill, unread: tuple[str, ...]) -> None:
    _pass_estate(drill)
    within_reach = drill.stand.rules.copy()
    drill.stand.answer(*unread, reply=done(exit=255, err='connection timed out'))

    assert drill.run('pass') == cli.DONE
    assert steps.ROUTES_OWED in _owed(drill)

    drill.stand.rules = within_reach
    assert drill.run('pass') == cli.DONE
    assert steps.ROUTES_OWED not in _owed(drill)


def test_a_run_that_comes_as_late_as_its_row_allows_is_waited_for(drill: Drill) -> None:
    """Its time has just passed at the first reading, and the next run starts and ends as late as it may."""

    def latest(job: schedule.ScheduledJob) -> dt.timedelta:
        return job.period + (job.starting_deadline or dt.timedelta(0)) + job.deadline

    _pass_estate(drill)
    job = max(WAITED, key=latest)
    # The stand-in is complete to the second reading after these.
    late = drill.stores.objects[Ref(job.namespace, JOB, f'{job.cronjob}-1')]
    late['status']['readings left'] = latest(job) // jobs.PAUSE - 2

    assert drill.run('pass') == cli.DONE


def test_a_job_whose_schedule_has_not_fired_is_waited_for_and_then_no_reading(drill: Drill) -> None:
    """The wait has an end: a CronJob that never runs leaves the run stopped, and not waiting."""
    _pass_estate(drill)
    del drill.stores.objects[Ref(schedule.ETCD_SNAPSHOT.namespace, JOB, f'{schedule.ETCD_SNAPSHOT.cronjob}-1')]

    assert drill.run('pass') == cli.STOPPED

    assert drill.record().verdict('pass') is Verdict.NO_READING


def test_a_run_that_failed_is_passed_over_once_the_next_one_completes(drill: Drill) -> None:
    _pass_estate(drill)
    pull = schedule.OCI_METRICS_PULL
    drill.stores.put(Ref(pull.namespace, JOB, f'{pull.cronjob}-0'), status={'conditions': FAILED})
    drill.stores.objects[Ref(pull.namespace, JOB, f'{pull.cronjob}-0')]['metadata']['ownerReferences'] = [
        {'kind': 'CronJob', 'name': pull.cronjob}
    ]

    assert drill.run('pass') == cli.DONE

    assert any(f'{pull.cronjob}-0 failed' in line for line in drill.said)


def test_the_pass_readings_start_the_restore_verify_alone_and_once(drill: Drill) -> None:
    """The writers of the backup bucket and of the state table run on their schedules."""
    _pass_estate(drill)

    assert drill.run('pass') == cli.DONE
    assert drill.run('pass') == cli.DONE

    (started,) = drill.stand.ran('kubectl', 'create', 'job')
    assert started.argv[-1] == f'--from=cronjob/{schedule.ETCD_RESTORE_VERIFY.cronjob}'


# --------------------------------------------------------------------------
# Resuming.
# --------------------------------------------------------------------------


def test_a_run_resumes_at_the_first_part_not_recorded_as_a_pass(drill: Drill) -> None:
    drill.passed('0', '1', '2', '3', parts={'4': ['refresh']})

    _ = drill.run()

    assert '-- refresh' not in drill.said
    assert [line for line in drill.said if line.startswith('-- ')][1] == '-- recorded'


def test_naming_a_step_runs_it_from_its_first_part(drill: Drill) -> None:
    drill.passed('0', '1', '2', '3', '4', '5', parts={'6': ['recorder']})

    _ = drill.run('6')

    assert [line for line in drill.said if line.startswith('-- ')][1] == '-- recorder'


# --------------------------------------------------------------------------
# The scope, against the URNs the `physical` program registers.
# --------------------------------------------------------------------------


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def registered(tmp_path_factory: pytest.TempPathFactory) -> list[str]:
    """Every URN of the `physical` program, at the engine's form: each type qualified by its whole chain of parents."""
    with pytest.MonkeyPatch.context() as patch:
        recorded = await install(patch, tmp_path_factory.mktemp('checkout'))
        async with declaring():
            await physical.main()
    return list(engine_urns(recorded.registrations).values())


TARGETS = {
    'day-1 chain': scope.DAY1,
    "worker's disks": scope.DISKS,
    "worker's image and disks": scope.WORKER,
    "worker's domain": scope.DOMAIN,
}


@pytest.mark.parametrize('name', list(TARGETS))
def test_each_steps_targets_find_their_count_in_the_program(registered: list[str], name: str) -> None:
    targets = TARGETS[name]

    assert len(targets.of(registered)) == targets.count


def test_step_1_names_every_resource_the_day_1_component_holds(registered: list[str]) -> None:
    """One it left in state would stand there as made before the loss, and the rebuild would not make it again."""
    held = [urn for urn in registered if f'::{scope.TALOS_DAY1}$' in urn]

    assert scope.DAY1.of(registered) == held


def test_the_losss_targets_find_their_count_in_the_program(registered: list[str]) -> None:
    sets = sum(1 for urn in registered if scope.BACKEND_SETS.search(urn))
    targets = scope.loss(sets)

    assert sets > 0
    assert len(targets.of(registered)) == targets.count


def test_the_scope_holds_every_target_and_leaves_out_what_the_rebuild_keeps(registered: list[str]) -> None:
    targeted = {urn for targets in (*TARGETS.values(), scope.loss(1)) for urn in targets.of(registered)}
    # What a new system disk takes with it is in the plan and among no step's targets.
    targeted |= {urn for urn in registered if re.search(r'\$libvirt:index/(domain|volume):', urn)}
    kept = [
        urn
        for urn in registered
        if re.search(
            r'oci:Core/volume:Volume::|backendSet:BackendSet::|networkLoadBalancer:NetworkLoadBalancer::|Core/vcn:Vcn::',
            urn,
        )
    ]

    assert {urn for urn in targeted if not scope.SCOPE.search(urn)} == set()
    assert kept, 'the program registers none of what the rebuild keeps'
    assert [urn for urn in kept if scope.SCOPE.search(urn)] == []


def test_a_dispatch_starts_step_9_over(drill: Drill) -> None:
    drill.passed('0', '1', '2', '3', '4', '5', '6', '7', '9', parts={'9': ['dispatched']})
    drill.stand.answer('gh', 'run', 'list', reply=done(json.dumps([_run_row(1)])))

    assert drill.run('8') == cli.DONE

    assert drill.record().verdict(steps.STEP_9) is None
    assert drill.record().passed_parts(steps.STEP_9) == ()


# --------------------------------------------------------------------------
# Refusals that keep secrets, Jobs, the freeze.
# --------------------------------------------------------------------------


def test_a_failed_show_secrets_command_names_its_exit_alone(drill: Drill) -> None:
    drill.stand.answer(
        'pulumi', 'stack', 'export', '--show-secrets', reply=done(exit=1, err=f'error: decrypting {SECRET} failed')
    )

    assert drill.run('0') == cli.STOPPED

    assert SECRET not in drill.transcripts()
    assert not any(SECRET in line for line in drill.said)


def test_a_step_0_that_stops_after_the_freeze_says_so_and_stands_down_on_the_word(drill: Drill) -> None:
    drill.stand.answer('pulumi', 'preview', reply=done(exit=1, err='1 change planned'))
    drill.person.answers[steps.STAND_DOWN] = [steps.STAND_DOWN]

    assert drill.run('0') == cli.STOPPED

    (question,) = [each for each in drill.person.asked if steps.STAND_DOWN in each]
    assert 'deploy.yml and noop-automerge.yml are disabled' in question
    assert drill.stand.ran('gh', 'workflow', 'enable', chain.WORKFLOW)
    assert drill.record().passed_parts('0') == ()


def test_a_step_0_left_frozen_says_what_is_still_frozen(drill: Drill) -> None:
    drill.stores.fails.add('web/files')

    assert drill.run('0') == cli.STOPPED

    (question,) = [each for each in drill.person.asked if steps.STAND_DOWN in each]
    assert "the metrics stores' backup schedules are suspended" in question
    assert drill.stand.ran('gh', 'workflow', 'enable') == []
    assert any('left frozen' in line for line in drill.said)


def test_a_stand_down_that_did_not_take_says_what_is_still_frozen(drill: Drill) -> None:
    drill.stand.answer('gh', 'workflow', 'enable', reply=done(exit=1, err='HTTP 502'))
    _by_hand(drill, f'Type `{steps.GO}`', '')

    assert drill.run('0') == cli.STOPPED

    assert any('still frozen' in line and 'gh workflow enable' in line for line in drill.said)


#: The private IP the reserved address was on before the loss.
OLD_PRIVATE_IP = 'ocid1.privateip.old'


def _loss_state(drill: Drill) -> None:
    """Steps 0 to 3 passed, and a state that drops the instances and the attachments once it is refreshed.

    The reserved address keeps its `privateIpId` through the refresh, as the
    provider leaves it where OCI answers none.
    """
    drill.passed('0', '1', '2', '3')
    gone = [
        *(f'urn:pulumi:physical::kluster::{scope.CLOUD_NODES}$oci:Core/instance:Instance::{it}' for it in INSTANCES),
        *(
            f'urn:pulumi:physical::kluster::{scope.NODE_VOLUME}$oci:Core/volumeAttachment:VolumeAttachment::{volume}'
            for volume in conventions.NODE_VOLUMES
        ),
    ]
    urns = [
        'urn:pulumi:physical::kluster::kluster:cloud:Balancer$oci:NetworkLoadBalancer/backendSet:BackendSet::set',
        f'urn:pulumi:physical::kluster::{scope.CLOUD_NODES}$oci:Core/publicIp:PublicIp::{steps.VIP}',
        *(
            f'urn:pulumi:physical::kluster::{scope.CLOUD_NODES}$oci:NetworkLoadBalancer/backend:Backend::b-{node}'
            for node in conventions.CLOUD_NODES
        ),
    ]
    drill.stand.answer(
        'pulumi', 'stack', '--show-urns', reply=lambda _: done('\n'.join(f'    URN: {it}' for it in (*urns, *gone)))
    )
    drill.stand.answer('pulumi', 'refresh', reply=lambda _: gone.clear() or done())
    drill.stand.answer(
        'pulumi', 'stack', 'export', reply=lambda argv: _exported(_resources(private_ip_id=OLD_PRIVATE_IP), argv)
    )


@pytest.mark.parametrize(('assigned', 'verdict'), [('-', Verdict.PASS), (OLD_PRIVATE_IP, Verdict.FAIL)])
def test_step_4_goes_by_what_oci_says_the_reserved_ip_is_on(drill: Drill, assigned: str, verdict: Verdict) -> None:
    _loss_state(drill)
    drill.cloud.vip_assigned = assigned

    _ = drill.run()

    assert drill.record().verdict('4') is verdict


def test_a_node_reporting_disk_pressure_fails_the_gate(drill: Drill) -> None:
    _step_9_estate(drill)
    nodes = [
        {
            'metadata': {'name': name},
            'status': {'conditions': [{'type': 'Ready', 'status': 'True'}, {'type': 'DiskPressure', 'status': 'True'}]},
        }
        for name in conventions.ALL_NODES
    ]
    drill.stand.answer('kubectl', 'get', 'nodes', '-o', 'json', reply=done(json.dumps({'items': nodes})))

    assert drill.run('9') == cli.STOPPED

    assert drill.record().passed_parts(steps.STEP_9)[-1] == 'make-again'


# --------------------------------------------------------------------------
# The second review round.
# --------------------------------------------------------------------------


@pytest.mark.parametrize('later', ['1', '3', steps.STEP_9])
def test_step_0_is_not_run_again_once_a_later_step_has_started(drill: Drill, later: str) -> None:
    drill.passed('0')
    drill.record().started(later, NOW)

    assert drill.run('0') == cli.REFUSED

    assert drill.stand.calls == []
    assert any(f'step {later} has started' in line for line in drill.said)
    assert drill.record().verdict('0') is Verdict.PASS
    assert drill.record().times(later)[0] is not None


def test_a_ctrl_c_during_step_0s_first_copies_says_what_is_still_frozen(drill: Drill) -> None:
    drill.stand.answer('kubectl', 'create', 'job', reply=_interrupted)

    assert drill.run('0') == cli.STOPPED

    assert any('interrupted at first copies' in line for line in drill.said)
    (left,) = [line for line in drill.said if 'left frozen' in line]
    assert "the metrics stores' backup schedules are suspended" in left
    assert "the backed claims' sources are off their schedules" in left


def test_a_stand_down_whose_patch_did_not_take_still_counts_the_schedules_suspended(drill: Drill) -> None:
    drill.stand.answer('kubectl', 'patch', 'cronjob', '{"spec":{"suspend":false}}', reply=done(exit=1, err='Forbidden'))
    drill.stores.fails.add('web/files')
    _by_hand(drill, steps.STAND_DOWN, steps.STAND_DOWN)

    assert drill.run('0') == cli.STOPPED

    assert drill.record().fact(steps.SUSPENDED) is True


# --------------------------------------------------------------------------
# The tools a step starts.
# --------------------------------------------------------------------------


#: Each step a case runs whole, from the estate it meets.
WHOLE_STEPS: dict[str, Callable[[Drill], None]] = {
    '0': lambda _: None,
    '3': _instances,
    '8': _step_8_estate,
    '9': _step_9_estate,
    'pass': _pass_estate,
}


@pytest.mark.parametrize('step', list(WHOLE_STEPS))
def test_every_command_a_whole_step_starts_is_a_pin_a_console_script_or_the_hosts(drill: Drill, step: str) -> None:
    WHOLE_STEPS[step](drill)
    pinned = set(tomllib.loads((ROOT / 'mise.toml').read_text())['tools'])
    scripts = set(tomllib.loads((ROOT / 'pyproject.toml').read_text())['project']['scripts'])

    assert drill.run(step) == cli.DONE

    started = {call.argv[0] for call in drill.stand.calls}
    assert started - pinned - scripts - tools.HOST_TOOLS == set()


@pytest.mark.parametrize('step', list(WHOLE_STEPS))
def test_a_whole_step_asks_for_the_word_alone_and_hands_the_terminal_to_no_command_that_would(
    drill: Drill, step: str
) -> None:
    WHOLE_STEPS[step](drill)

    assert drill.run(step) == cli.DONE

    assert len(drill.person.asked) == (1 if step == '0' else 0)
    assert {call.argv[:3] for call in drill.stand.calls if call.mode is Mode.ATTACHED} <= {('gh', 'run', 'watch')}


# --------------------------------------------------------------------------
# The peak recorder.
# --------------------------------------------------------------------------


def test_a_recorder_that_dies_is_named_and_started_again_and_stops_no_step(drill: Drill) -> None:
    drill.dies = 'exit 1, no control plane answers'
    _step_9_estate(drill)

    assert drill.run('9') == cli.DONE

    assert len(drill.recorders) > 1
    assert any('no control plane answers' in line for line in drill.said)


def test_the_recorder_is_stopped_ahead_of_the_import_and_with_a_run_that_stops(drill: Drill) -> None:
    _step_9_estate(drill)
    drill.stand.answer('perf', 'import', reply=done(exit=1))

    assert drill.run('9') == cli.STOPPED

    (recorder,) = drill.recorders
    imports = [index for index, call in enumerate(drill.stand.calls) if call.argv[:2] == ('perf', 'import')]
    assert recorder.stopped_after is not None
    assert recorder.stopped_after <= imports[0]


def test_the_recorder_ends_with_a_run_that_stops(drill: Drill) -> None:
    assert drill.run('0') == cli.DONE
    drill.stand.answer('pulumi', 'state', 'delete', reply=done(exit=1))

    assert drill.run('1') == cli.STOPPED

    (recorder,) = drill.recorders
    assert recorder.stopped_after is not None


def test_a_recorder_an_earlier_drill_left_running_is_stopped_before_another_starts(
    drill: Drill, tmp_path: Path
) -> None:
    left = tools.Background.start(['sleep', '600'], env=BASE, cwd=tmp_path, log=tmp_path / 'left.log')
    identity = left.identity()
    assert identity is not None
    drill.passed('0')
    drill.record().keep_fact(steps.RECORDER, list(identity))

    try:
        _ = drill.run('1')

        assert left.process.poll() is not None
        assert len(drill.recorders) == 1
    finally:
        left.stop()


def test_a_process_that_only_shares_the_recorders_pid_is_left_alone(tmp_path: Path) -> None:
    other = tools.Background.start(['sleep', '600'], env=BASE, cwd=tmp_path, log=tmp_path / 'other.log')
    try:
        assert not tools.stop_left(other.process.pid, 'another start')
        assert other.ended() is None
    finally:
        other.stop()


def test_a_command_in_the_background_ends_when_it_is_stopped_and_says_how_it_ended_by_itself(tmp_path: Path) -> None:
    runs = tools.Background.start(['sleep', '600'], env=BASE, cwd=tmp_path, log=tmp_path / 'runs.log')
    assert runs.ended() is None
    runs.stop()
    assert runs.process.returncode is not None

    said = [sys.executable, '-c', 'import sys; print("why"); sys.exit(3)']
    ended = tools.Background.start(said, env=BASE, cwd=tmp_path, log=tmp_path / 'ended.log')
    _ = ended.process.wait()
    assert ended.ended() == 'exit 3, why'


def test_remote_homelab_reads_dial_the_declared_host_name(drill: Drill, monkeypatch: pytest.MonkeyPatch) -> None:
    """Off the homelab host, `_on_the_homelab_host` dials `conventions.hosts.HOMELAB.name` over ssh."""

    class _RemoteSocket:
        def __init__(self, *_: object, **__: object) -> None:
            pass

        def __enter__(self) -> _RemoteSocket:
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def bind(self, _address: object) -> None:
            raise OSError('Cannot assign requested address')

    monkeypatch.setattr(steps.socket, 'socket', _RemoteSocket)

    assert drill.run('0') == cli.DONE

    (call,) = drill.stand.ran('ssh', 'lspci')
    assert call.argv[-3:] == (conventions.hosts.HOMELAB.name, 'lspci', '-Dnvmmk')
    assert call.argv[-3].endswith(f'.{conventions.HOSTS_ZONE}')
