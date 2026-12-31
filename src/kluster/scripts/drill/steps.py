"""operations.md §3.5's steps, each as the commands that run it, and the pass readings after them.

What each step changes, why, what it reads and how a reading is judged, and
what a failure leaves, is §3.5's; a part here cites the step it implements
and says no more than its code needs. The step headings of §3.5 and `STEPS`
are one list, held so by `tests/test_drill.py`.

**A step is parts run in order** (`Part`), and the first that does not pass
ends it, its verdict the step's. `run.json` records each part that passed, so
`drill rebuild` resumes a step at its first part that did not, while
`drill rebuild <step>` runs the step from its first part again.

**Every step first checks that the working copy holds the forge's `main`**
(`manual_run.require_main`), since a rebuild spans hours and merges move
`main` during it; a working copy that does not is refused before any command
of the step runs. The termination checks it again as it starts, since the last
copies stand between it and its step's start, and so does the dispatch of the
chain, which deploys `main` as it stands then (`_dispatch`).

**What the operator gives is given at the opening** (`_go`), in step 0 and
ahead of anything that stops: the kit's password, a capacity reading where OCI
refuses the drill its own, and the word (`WORD`) that licenses the rest. A run
that goes on from later is given what it lacks ahead of its first part
(`at_start`), so no part after either asks for anything unless something has
failed. What the kit's password opened, it does not lack: the process that
opened it left it with a holder (`kept`).

A step runs by name only once every step before it is recorded as a pass, and
one of `UP_TO_THE_REBUILD` only until it or the loss is.

**A run after an actual loss takes the same steps** (`after_a_loss`). A part
that only one kind of run has says so (`Part.only`), and what such a run
cannot compare it names rather than judges (`_not_judged`).
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import ipaddress
import itertools
import json
import re
import shlex
import socket
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from functools import cache, partial
from pathlib import Path
from typing import Annotated, Any, Protocol, Self, cast

from pulumi.runtime import rpc

from kluster import conventions
from kluster.conventions import schedule
from kluster.lib import Refused, stack_addresses, versions, workstation
from kluster.lib.secret import Secret
from kluster.scripts import manual_run
from kluster.scripts.backup_bucket import hide
from kluster.scripts.credentials import derived, escrow, oci_recovery, pulumi_config, sealing
from kluster.scripts.credentials import workstation as slots
from kluster.scripts.credentials.kdbx import KdbxError, KdbxStore
from kluster.scripts.drill import budget, capacity, chain, jobs, readings, record, scope, stores
from kluster.scripts.drill.kept import Generations, Holder, Identity, NotKept
from kluster.scripts.drill.readings import Baseline, NoReading, NotTaken, Reading
from kluster.scripts.drill.record import Record, RunMode, Verdict, now
from kluster.scripts.drill.tools import Background, Completed, Mode, Session, stop_left
from kluster.scripts.make_again import cli as make_again
from kluster.scripts.make_again.declared import Declared
from kluster.scripts.make_again.live import Live
from kluster.scripts.make_again.objects import CLAIM, DATABASE, DESTINATION, KINDS, SOURCE, Ref, at, items
from kluster.scripts.make_again.plan import NO_COPY, RESTORING
from kluster.scripts.perf import cluster, history

PASS, FAIL, NO_READING = Verdict.PASS, Verdict.FAIL, Verdict.NO_READING

#: The question a step asks, and the answer typed; None where input ended.
type Ask = Callable[[str], str | None]

PHYSICAL = conventions.PHYSICAL
#: The stacks that read the cluster and are previewed around the rebuild.
DNS, K8S_BASE, APPS = 'dns', 'k8s-base', 'apps'

#: Where the peak recorder appends, in the run's directory (operations.md §8.5).
PEAKS = record.DIRECTORY / 'peaks'
#: What the recorder itself prints.
PEAKS_LOG = record.DIRECTORY / 'peaks.log'
#: The cluster's CA, written for the fronts item's IPv4 request.
CLUSTER_CA = record.DIRECTORY / 'kluster-ca.pem'
#: `physical`'s state as step 1 found it, which a stand-down imports: readable
#: by the operator alone, its secrets as the state itself holds them.
STATE_KEPT = record.DIRECTORY / 'physical-before.json'

HISTORY_BACKUP = schedule.METRICS_BACKUPS[conventions.HISTORY_STORE]

#: How a command that only reads is started on the site gateway.
ON_THE_GATEWAY = ('ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', 'gw')

#: How `gateway-health` is run, in the form physical/gateway.md §1.6 gives:
#: `--state`, which holds the device to its declaration and leaves out what it
#: recorded of its past. Nothing the drill changes reaches the device, so
#: an event the device recorded, a carrier loss on its WAN port among them, is
#: none of the drill's.
GATEWAY_HEALTH = (*ON_THE_GATEWAY, '/data/custom/bin/gateway-health', '--state')

#: The label Talos gives every control plane.
CONTROL_PLANE_LABEL = 'node-role.kubernetes.io/control-plane'

#: The edge of etcd's WAL fsync histogram bucket the etcd item counts syncs
#: within, 8 ms: the bucket nearest under the 10 ms of cluster/nodes.md §1.2
#: rule 1 (declarative/physical.md §6).
FSYNC_BUCKET = '0.008'


def _restore_sealing_key(keys: Generations) -> sealing.Restore:
    """`credentials derived sealing-key restore`, over the generations already open."""
    return derived.restore_opened_sealing_keys(
        keys.numbered,
        registry=escrow.Registry.open(),
        physical=oci_recovery.physical_stack(slots.bundle_dir()),
        certificate_file=derived.SEALING_CERTIFICATE_FILE,
    )


@dataclass
class Sitting:
    """What one run of the drill holds across its steps, in memory alone."""

    #: The context of the legacy cluster whose sealing keys step 8 carries, or
    #: None, under which no legacy cluster is read and nothing is carried.
    legacy: str | None = None
    #: The keys of the steps this run takes, unless one stops.
    ahead: tuple[str, ...] = ()
    #: The sealing key's generations, had at the start of a run that restores
    #: them: opened with the kit, or from the holder an earlier process left.
    keys: Annotated[Generations | None, Secret] = field(default=None, repr=False, compare=False)
    #: The peak recorder, once a step has started it.
    recorder: Background | None = None

    kit: Callable[[], KdbxStore] = KdbxStore.from_env
    restore: Callable[[Generations], sealing.Restore] = _restore_sealing_key
    #: What keeps `keys` for the run's later processes.
    holder: Holder = field(default_factory=Holder)
    background: Callable[..., Background] = Background.start

    def end(self) -> None:
        """Stop what runs beside the steps."""
        if self.recorder is not None:
            self.recorder.stop()
            self.recorder = None


@dataclass
class Context:
    """What every part of a step reads and acts through."""

    checkout: Path
    #: The run's `run.json`.
    record: Record
    session: Session
    ask: Ask
    say: Callable[[str], None]
    sitting: Sitting = field(default_factory=Sitting)
    clock: Callable[[], dt.datetime] = now
    #: The pause between two reads of something no command waits for.
    pause: Callable[[float], None] = time.sleep
    #: The check that the working copy holds the forge's `main`, which a
    #: step makes before its first command and again before an act that
    #: writes from the working copy.
    require_main: Callable[[Path], None] = manual_run.require_main
    #: The commit of the forge's `main`, refused as `require_main` refuses: read
    #: where a step goes by which commit it is.
    forge_main: Callable[[Path], str] = manual_run.forge_main
    #: The cluster's client configurations, the workstation's two files,
    #: each looked up when the context is made rather than bound here, since
    #: the test harness replaces both functions.
    kubeconfig: Path = field(default_factory=lambda: workstation.kubeconfig())
    talosconfig: Path = field(default_factory=lambda: workstation.talosconfig())

    #: What `apps` declares, as `make-again` reads it.
    declares: Callable[[Path, Mapping[str, str]], Declared] = make_again.declared
    #: The snapshots a claim's repository lists, under the keys in `physical`'s outputs.
    snapshots: Callable[[hide.Prefix, Mapping[str, object]], Sequence[str]] = lambda prefix, outputs: stores.snapshots(
        prefix, outputs, stack=PHYSICAL
    )

    def note(self, text: str) -> None:
        """Say `text` to the operator, and write it to the step's transcript."""
        self.say(text)
        self.session.transcript.line(text)

    def answer(self, question: str) -> str | None:
        """Ask the operator, writing the question and the answer to the transcript."""
        self.session.transcript.line(f'? {question}')
        got = self.ask(question)
        self.session.transcript.line(f'> {got if got is not None else "(no answer)"}')
        return got

    def run(
        self, argv: Sequence[str], *, mode: Mode = Mode.CAPTURED, secret: bool = False, quiet: bool = False
    ) -> Completed:
        self.say(f'running: {" ".join(argv)}')
        return self.session.run(argv, mode=mode, secret=secret, quiet=quiet)

    def pulumi(
        self, stack: str, *args: str, mode: Mode = Mode.CAPTURED, secret: bool = False, quiet: bool = False
    ) -> Completed:
        argv = ['pulumi', *args, '--stack', stack]
        self.say(f'running: {" ".join(argv)}')
        return self.session.run(argv, stack=stack, mode=mode, secret=secret, quiet=quiet)

    def kubectl(self, *args: str, mode: Mode = Mode.CAPTURED, quiet: bool = False) -> Completed:
        return self.run(['kubectl', '--kubeconfig', str(self.kubeconfig), *args], mode=mode, quiet=quiet)

    def cluster(self) -> stores.Kubectl:
        """The cluster as `make_again` reads it; each command is in the transcript, what it printed by its size."""

        def start(argv: Sequence[str], *, stdin: str | None) -> Completed:
            # The one document `make_again` hands `kubectl` is a database's
            # `Backup`, which holds no secret, and `make-again` run alone
            # prints the error of its create.
            return self.session.run(argv, stdin=stdin, quiet=True, public_stdin=True)

        return stores.Kubectl(self.kubeconfig, start)

    def talosctl(self, *args: str) -> Completed:
        return self.run(['talosctl', '--talosconfig', str(self.talosconfig), *args])

    def gh(self, *args: str, mode: Mode = Mode.CAPTURED, quiet: bool = False) -> Completed:
        return self.run(['gh', *args], mode=mode, quiet=quiet)

    # -- reads every step shares -----------------------------------------------

    def urns(self) -> list[str] | NoReading:
        listed = self.pulumi(PHYSICAL, 'stack', '--show-urns')
        if not listed.ok:
            return readings.failed(listed, "the list of physical's URNs")
        return scope.urns(listed.out)

    def export(self) -> Completed:
        return self.pulumi(PHYSICAL, 'stack', 'export', quiet=True)

    def output(self, name: str, *, json_form: bool = False) -> Completed:
        return self.pulumi(PHYSICAL, 'stack', 'output', name, *(['--json'] if json_form else []))

    def node_addresses(self) -> dict[str, str] | NoReading:
        """Each cloud node's VCN address, from `physical`'s `node_private_ips`, read as `perf` reads it.

        Anything but a mapping of names to IPv4 addresses is no reading
        (`stack_addresses.usable_addresses`), saying what it held and never
        the value itself.
        """
        output = conventions.PHYSICAL_OUTPUTS.node_private_ips
        done = self.output(output, json_form=True)
        if not done.ok:
            return readings.failed(done, f'the read of {output}')
        try:
            found = cast('object', json.loads(done.out or 'null'))
        except ValueError:
            return NoReading(f'what {output} printed is not JSON')
        try:
            return stack_addresses.usable_addresses(output, 4, found)
        except stack_addresses.UnusableAddressOutput as exc:
            return NoReading(str(exc))

    def served_certificate(self) -> Completed:
        return self.run(
            [
                'kubeseal',
                '--kubeconfig',
                str(self.kubeconfig),
                '--fetch-cert',
                '--controller-namespace',
                conventions.SEALING_NAMESPACE,
                '--controller-name',
                conventions.SEALING_CONTROLLER,
            ]
        )

    def sealing_cluster(self, kubeconfig: Path, *context: str) -> sealing.Cluster:
        """The sealing controller's namespace of the cluster `kubeconfig` names; the transcript keeps no key's content."""

        def run(args: Sequence[str], *, stdin: str | None, timeout: float) -> str:
            del timeout
            done = self.session.run(['kubectl', *context, *args], stdin=stdin, quiet=True)
            if not done.ok:
                raise Refused(readings.failed(done, f'`kubectl` under {kubeconfig}').why)
            return done.out

        return sealing.Cluster(kubeconfig, run=run)

    def legacy_cluster(self, context: str) -> sealing.Cluster:
        """The legacy cluster's, by its context in the workstation's `$XDG_CONFIG_HOME/kube/config`."""
        return self.sealing_cluster(self.legacy_kubeconfig, '--context', context)

    @property
    def legacy_kubeconfig(self) -> Path:
        return self.kubeconfig.with_name('config')

    def legacy_key(self, context: str, key: sealing.ClusterKey) -> sealing.SealingKey:
        """A sealing key of the legacy cluster with its private half, which reaches this process's memory and nothing else."""
        done = self.session.run(
            [
                *('kubectl', '--kubeconfig', str(self.legacy_kubeconfig), '--context', context),
                *('--namespace', conventions.SEALING_NAMESPACE, 'get', 'secret', key.name),
                *('--output', r'jsonpath={.data.tls\.key}'),
            ],
            quiet=True,
        )
        if not done.ok or not done.out:
            raise Refused(readings.failed(done, f"the read of the legacy cluster's {key.name}").why)
        return sealing.SealingKey(certificate=key.certificate, key=base64.b64decode(done.out).decode())


@dataclass(frozen=True)
class Part:
    """One act of a step, with the verdict it ends on."""

    name: str
    act: Callable[[Context], Verdict]
    #: The one mode whose runs have it, or None where every run does.
    only: RunMode | None = None


@dataclass(frozen=True)
class Step:
    """One step of §3.5, by its number, or the pass readings, by `PASS_READINGS_KEY`."""

    key: str
    title: str
    parts: tuple[Part, ...]
    #: What the step does once it has stopped short of a pass.
    on_stop: Callable[[Context], None] | None = None

    def parts_of(self, mode: RunMode) -> tuple[Part, ...]:
        """The parts a run in `mode` has."""
        return tuple(part for part in self.parts if part.only in (None, mode))


def after_a_loss(ctx: Context) -> bool:
    """Whether this run is the one after an actual loss, by its record."""
    return ctx.record.mode is RunMode.LOSS


def _not_judged(ctx: Context, what: str, why: str) -> None:
    """Name what the run does not judge, for want of what it would be held to: in the transcript now, and at the close."""
    said = f'{what}: {why}'
    ctx.note(f'not judged: {said}')
    if said not in (others := _unjudged(ctx)):
        ctx.record.keep_fact(NOT_JUDGED, [*others, said])


def _unjudged(ctx: Context) -> list[str]:
    return cast('list[str]', ctx.record.fact(NOT_JUDGED) or [])


def _verdict(ok: bool) -> Verdict:
    return PASS if ok else FAIL


def _at_main(ctx: Context) -> bool:
    """The working copy checked against the forge's `main` again, ahead of an act that writes from it."""
    try:
        ctx.require_main(ctx.checkout)
    except manual_run.CheckRefused as exc:
        ctx.note(f'refused: {exc}')
        return False
    return True


def _json(ctx: Context, done: Completed, what: str) -> object | None:
    """What `done` printed, as JSON; None, said, where the command failed or printed something else."""
    if not done.ok:
        ctx.note(readings.failed(done, f'the read of {what}').why)
        return None
    try:
        return cast('object', json.loads(done.out))
    except ValueError:
        ctx.note(f'what the read of {what} printed is not JSON')
        return None


def _items(ctx: Context, done: Completed, what: str) -> list[dict[str, Any]] | None:
    """The `items` of a `kubectl get -o json` list; None where there is no such list."""
    parsed = _json(ctx, done, what)
    if not isinstance(parsed, dict):
        return None
    items = cast('dict[str, Any]', parsed).get('items')
    return (
        [cast('dict[str, Any]', item) for item in cast('list[object]', items) if isinstance(item, dict)]
        if isinstance(items, list)
        else None
    )


def _name(item: dict[str, Any]) -> str:
    return str(cast('dict[str, Any]', item.get('metadata') or {}).get('name'))


# --------------------------------------------------------------------------
# The baselines, as step 0 takes them and later steps read them again.
# --------------------------------------------------------------------------


def _protected(ctx: Context) -> Reading[frozenset[str]]:
    return readings.protected(ctx.export())


def _outside(ctx: Context) -> Reading[str]:
    # Only the digest leaves the export: the transcript keeps its exit alone.
    export = ctx.pulumi(PHYSICAL, 'stack', 'export', '--show-secrets', secret=True)
    return readings.outside(export, scope.SCOPE)


def _anchors(ctx: Context) -> Reading[tuple[readings.Anchor, ...]]:
    return tuple(
        readings.anchor(name, kind, ctx.run(['doggo', '--short', name, kind, readings.RESOLVER]))
        for name, kind in readings.ANCHORS
    )


def _ids(ctx: Context, volume: str) -> Reading[readings.Ids]:
    addresses = ctx.node_addresses()
    if isinstance(addresses, NoReading):
        return addresses
    node = conventions.NODE_VOLUMES[volume].attached_node
    return readings.ids(volume, ctx.talosctl('-n', addresses[node], 'get', 'discoveredvolumes', '-o', 'json'))


def _metrics(ctx: Context) -> Reading[readings.Metrics]:
    return readings.metrics(
        ctx.kubectl('get', '--raw', cluster.history('/metrics')),
        ctx.kubectl('get', '--raw', cluster.history(readings.EARLIEST_QUERY)),
    )


def _outputs(ctx: Context) -> Reading[dict[str, str]]:
    return readings.outputs({name: ctx.output(name) for name in readings.OUTPUTS})


def _baselines(ctx: Context) -> list[tuple[readings.Kind[Any], Callable[[Context], Reading[Any]]]]:
    return [
        (readings.PROTECTED, _protected),
        (readings.OUTSIDE, _outside),
        (readings.ANCHOR_READINGS, _anchors),
        *((readings.ids_kind(volume), lambda c, v=volume: _ids(c, v)) for volume in readings.volumes()),
        (readings.METRICS, _metrics),
        (readings.OUTPUT_READINGS, _outputs),
    ]


def baseline[T](ctx: Context, kind: readings.Kind[T]) -> Baseline[T]:
    return kind.restore(ctx.record.baseline(kind.name))


def _takes(ctx: Context, kind: readings.Kind[Any]) -> bool:
    """Whether the run takes the baseline `kind`: after a loss, none that is read through the cluster."""
    return not (after_a_loss(ctx) and kind.through_the_cluster)


def unwhole_baselines(ctx: Context) -> list[str]:
    """Every baseline that is not whole, or is not left alone where the run takes none, each with why: what refuses the go."""

    def why_not(kind: readings.Kind[Any]) -> str | None:
        kept = baseline(ctx, kind)
        if _takes(ctx, kind):
            return kind.why_not_whole(kept)
        return None if isinstance(kept, NotTaken) else f'not recorded as not taken ({kind.shown(kept)})'

    return [f'{kind.name}: {why}' for kind, _ in _baselines(ctx) if (why := why_not(kind)) is not None]


def _compare[T](ctx: Context, kind: readings.Kind[T], reading: Reading[T]) -> bool:
    kept = baseline(ctx, kind)
    ctx.note(f'baseline  {kind.shown(kept)}')
    ctx.note(f'now       {kind.shown(reading)}')
    return readings.same(kept, reading)


# --------------------------------------------------------------------------
# Readings several steps take.
# --------------------------------------------------------------------------


def _gateway(ctx: Context) -> Verdict:
    """`GATEWAY_HEALTH`: clean when it prints nothing and exits 0, and no reading where it cannot run here."""
    done = ctx.run(list(GATEWAY_HEALTH))
    if done.exit == 0 and not done.out.strip():
        ctx.note('gateway-health is clean')
        return PASS
    if done.exit == 1 and done.out.strip():
        ctx.note(f'gateway-health reports findings:\n{done.out.rstrip()}')
        return FAIL
    ctx.note(f'gateway-health did not run from here: {done.said}')
    return NO_READING


def _gateway_at_the_opening(ctx: Context) -> Verdict:
    if (read := _gateway(ctx)) is not NO_READING:
        return read
    got = ctx.answer(
        'Run `gateway-health --state` as physical/gateway.md §1.6 gives, and type `clean` if it printed nothing and '
        'exited 0:'
    )
    return _verdict(got is not None and got.strip() == 'clean')


def _gateway_still_clean(ctx: Context) -> Verdict:
    """The same reading once the instances are gone, where one that cannot run is owed and holds nothing up."""
    if (read := _gateway(ctx)) is not NO_READING:
        return read
    _owe(ctx, '`gateway-health --state`, which did not run from here, after step 3 and at the end')
    return PASS


def _on_the_homelab_host(ctx: Context, *command: str, quiet: bool = False) -> Completed:
    """`command`, which only reads, run on the homelab host: here where this machine holds the host's address, and over `ssh` elsewhere."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            # A socket binds to an address this machine holds, and to no other.
            probe.bind((str(conventions.HOMELAB_HOST.v4), 0))
        except OSError:
            command = (
                'ssh',
                '-o',
                'BatchMode=yes',
                '-o',
                'ConnectTimeout=10',
                conventions.hosts.HOMELAB.name,
                *command,
            )
    return ctx.run(command, quiet=quiet)


#: The driver a start of the worker's domain takes its card from.
CARD_DRIVER = 'vfio-pci'
#: What binds the card to it, on the host (physical/homelab-host.md §3).
BIND_CARD = (
    f'sudo virsh -c qemu:///system nodedev-detach pci_{re.sub("[:.]", "_", str(conventions.HOMELAB_GPU.address))}'
)


def _card(ctx: Context) -> tuple[Verdict, str]:
    """Whether a start of the worker's domain finds its card, and the line that says so or gives the way on (physical/homelab-host.md §3)."""
    found = readings.pci_devices(_on_the_homelab_host(ctx, 'lspci', '-Dnvmmk', quiet=True))
    if isinstance(found, NoReading):
        return NO_READING, f"the driver of the worker's card on the homelab host is not read: {found.why}"
    card, at = conventions.HOMELAB_GPU, str(conventions.HOMELAB_GPU.address)
    device = found.get(at)
    if device is None or device.identifier != card.identifier:
        elsewhere = ', '.join(address for address, it in found.items() if it.identifier == card.identifier)
        return FAIL, (
            f'the homelab host has {"no device" if device is None else device.identifier} at {at}, where '
            f"`conventions.HOMELAB_GPU` puts the worker's card, {card.identifier}, which is "
            + (
                f'at {elsewhere}: the convention moves to that address, merged ahead of any run'
                if elsewhere
                else 'nowhere on the bus: no address changes, and the card is what is put right'
            )
            + ' (physical/homelab-host.md §3)'
        )
    if device.driver != CARD_DRIVER:
        return FAIL, (
            f"the worker's card at {at} is on {device.driver or 'no driver'}, and the worker's domain starts only with "
            f'it on {CARD_DRIVER}: bind it on the homelab host with `{BIND_CARD}` (physical/homelab-host.md §3)'
        )
    return PASS, f"the worker's card at {at} is on {CARD_DRIVER}"


def _card_bound(ctx: Context) -> Verdict:
    verdict, said = _card(ctx)
    ctx.note(said)
    return verdict


def _owe(ctx: Context, what: str, *, still: bool = True) -> None:
    """Have the close name `what` as the operator's to read, or name it no longer where it is not `still` owed."""
    others = set(cast('list[str]', ctx.record.fact(OWED) or [])) - {what}
    ctx.record.keep_fact(OWED, sorted(others | ({what} if still else set())))


def _serves_committed(ctx: Context) -> Verdict:
    """Whether the sealing controller serves the committed certificate, the one every value `credentials` seals is sealed to.

    A controller that does not would leave those values closed, and what puts
    it right is the same wherever this is read, so the note names it.
    """
    done = ctx.served_certificate()
    if not done.ok:
        ctx.note(readings.failed(done, 'the fetch of the sealing certificate').why)
        return NO_READING
    try:
        committed = sealing.committed_certificate(conventions.SEALING_CERTIFICATE)
        serves = sealing.same_certificate(done.out, committed)
    except pulumi_config.SlotRefused as exc:
        ctx.note(f'the certificates are not compared: {exc}')
        return NO_READING
    if serves:
        ctx.note('the sealing controller serves the committed certificate')
        return PASS
    ctx.note(
        'the sealing controller serves another certificate than the committed one: it lacks the escrowed key, or '
        f'holds one that starts later. `{" ".join(RESTORE)}` writes the first, retires the second and restarts the '
        'controller; `drill rebuild` then goes on from here'
    )
    return FAIL


def _preview(ctx: Context, stack: str) -> bool:
    """A refreshed preview that plans no change: `physical` with its program run, as every preview of it is."""
    program = ['--run-program'] if stack == PHYSICAL else []
    return ctx.pulumi(stack, 'preview', '--refresh', *program, '--expect-no-changes', mode=Mode.SHOWN).ok


def _keep_capacity(ctx: Context, lines: Sequence[str]) -> bool:
    try:
        taken = capacity.parse(lines, ctx.clock())
    except capacity.Unreadable as exc:
        ctx.note(f'the reading is not read: {exc}')
        return False
    ctx.record.keep_fact(CAPACITY, taken.dump())
    return True


def _report_capacity(ctx: Context) -> bool:
    """A capacity reading made now with `physical`'s key, in the recorded one's place; False, said, where OCI makes none."""
    done = ctx.run(['credentials', 'derived', 'oci-physical', 'capacity'])
    if not done.ok:
        ctx.note(
            f'{readings.failed(done, "the capacity report").why}. Where OCI refused it, the live policy lacks the '
            'statement `credentials derived oci-physical policy` writes'
        )
    return done.ok and _keep_capacity(ctx, done.out.splitlines())


def _paste_capacity(ctx: Context) -> None:
    ctx.note(
        "Take operations.md §3.4's capacity reading in the OCI console's Cloud Shell, at "
        f'{conventions.NODE_OCPUS} OCPUs and {conventions.NODE_MEMORY_GB} GB, for every AD of the region.'
    )
    lines: list[str] = []
    while (line := ctx.answer('paste its lines, one AD each, then an empty line:')) not in (None, ''):
        lines.append(line)
    _ = _keep_capacity(ctx, lines)


def _recorded_capacity(ctx: Context) -> capacity.Capacity | None:
    kept = ctx.record.fact(CAPACITY)
    return capacity.Capacity.load(cast('dict[str, object]', kept)) if isinstance(kept, dict) else None


def _give_back(ctx: Context) -> list[Completed]:
    """Each application back at the count it was stopped at, and each claim's source on its schedule; what did not take."""
    counted = cast('list[tuple[str, str, str, int]]', ctx.record.fact(STOPPED) or [])
    scaled = [
        ctx.kubectl('scale', '-n', namespace, f'{KINDS[kind]}/{name}', f'--replicas={count}')
        for namespace, kind, name, count in counted
    ]
    tagged = [stores.named(SOURCE, name) for name in cast('list[str]', ctx.record.fact(TAGGED) or [])]
    untagged = [ctx.kubectl(*stores.patch(source, stores.trigger(None))) for source in tagged]
    # What did not take stays recorded whole, so that the next stop names it and the next freeze tries it again.
    for fact, ran in ((STOPPED, scaled), (TAGGED, untagged)):
        if all(done.ok for done in ran):
            ctx.record.keep_fact(fact, [])
    return [done for done in (*scaled, *untagged) if not done.ok]


def _stand_down(ctx: Context) -> None:
    """A run that does not go: what its record says it stopped, suspended or changed given back, and `deploy.yml` enabled."""
    workflows = ' and '.join(FROZEN_WORKFLOWS)
    ctx.note(
        f'the run does not go: enabling {workflows}, which is all it changed'
        if after_a_loss(ctx)
        else "the run does not go: giving back what it stopped, suspended or changed in `physical`'s state, and enabling "
        'deploy.yml'
    )
    # The next run starts at the freeze again, asks for the word again, and
    # takes its last copies again: an application that is back writes past the
    # ones taken.
    for step in STEPS:
        ctx.record.forget(step.key)
        if step.key == LOSS:
            break
    ctx.record.keep_fact(LAST_COPIES, {})
    given = _give_back(ctx)
    resumed = [
        ctx.kubectl('-n', job.namespace, 'patch', 'cronjob', job.cronjob, '-p', '{"spec":{"suspend":false}}')
        for job in (schedule.METRICS_BACKUPS.values() if ctx.record.fact(SUSPENDED) else ())
    ]
    # Recorded as resumed only once every schedule took its patch, so that a
    # later stop still names the schedules a failed patch left suspended.
    if all(done.ok for done in resumed):
        ctx.record.keep_fact(SUSPENDED, False)
    left = [f'`{shlex.join(done.argv)}` ({done.said})' for done in (*given, *resumed) if not done.ok]
    # The chain applies `physical`, so it runs again only over the state as it was.
    if (why := _put_back(ctx)) is not None:
        left.append(
            f"deploy.yml, which stays disabled while `physical`'s state is not as step 1 found it: {why}. That state "
            f'is in {STATE_KEPT}: hold it to a fresh `stack export`, and put it back with `mise x uv -- uv run '
            f'ci-stack physical stack import --file {STATE_KEPT}`'
        )
    else:
        enabled = _enable(ctx)
        if not enabled:
            ctx.record.keep_fact(DISABLED, False)
        left += [f'`{shlex.join(done.argv)}` ({done.said})' for done in enabled]
    _ = _let_go(ctx)
    if left:
        ctx.note(f'still frozen, since these did not take; put each right by hand: {"; ".join(left)}')
        return
    ctx.note(
        f'{workflows} are enabled'
        if after_a_loss(ctx)
        else 'the applications have their counts, deploy.yml is enabled, and every backup is on its schedule'
    )


# --------------------------------------------------------------------------
# `physical`'s state, which steps 1 and 2 change and a stand-down puts back.
# --------------------------------------------------------------------------

type Deployment = dict[str, Any]


def _deployment(ctx: Context) -> Deployment:
    """`physical`'s whole state as it stands, its secrets readable; refused where it is not read.

    Every resource with every field, and the operations left pending, less the
    two blocks that describe the last write and not the state: the manifest,
    whose time each write moves, and `metadata`, which names the command that
    last edited the state by hand, this run's own among them, and the error of
    a write that broke the state. What either did is in what is left.
    """
    export = ctx.pulumi(PHYSICAL, 'stack', 'export', '--show-secrets', secret=True)
    if not export.ok:
        raise Refused(readings.failed(export, 'the export of physical with its secrets').why)
    if not scope.resources(export.out):
        raise Refused(readings.NOT_AN_EXPORT.why)
    deployment = cast('Deployment', json.loads(export.out)['deployment'])
    return {key: value for key, value in deployment.items() if key not in ('manifest', 'metadata')}


def _entries(held: Deployment) -> list[dict[str, Any]]:
    return cast('list[dict[str, Any]]', held['resources'])


def _urns(held: Deployment) -> list[str]:
    return [str(resource.get('urn')) for resource in _entries(held)]


def _digest(held: Deployment) -> str:
    return hashlib.sha256(json.dumps(held, sort_keys=True).encode()).hexdigest()


def _keep_state(ctx: Context) -> Verdict:
    """The state as it stands ahead of the day-1 chain's delete, kept; a state the run has changed already is not kept over it."""
    if ctx.record.fact(STATE_CHANGED):
        return PASS
    held = _deployment(ctx)
    if pending := cast('list[object]', held.get('pending_operations') or []):
        # An import drops them, and with them the record of what a killed create may have made.
        ctx.note(
            f"`physical`'s state holds {len(pending)} operation(s) pending. {_back_to_the_baselines(ctx)} once "
            'framework/ci.md §3.3 has settled them'
        )
        return FAIL
    # Step 6 holds the state to the baselines, and past the loss nothing takes them again.
    moved = _nothing_else_moved(ctx)
    if moved is FAIL:
        ctx.note(f"`physical`'s state does not read as its baselines do. {_back_to_the_baselines(ctx)}")
    if moved is not PASS:
        return moved
    ctx.record.keep_fact(STATE_FOUND, _digest(held))
    export = ctx.export()
    if not export.ok:
        ctx.note(readings.failed(export, 'the export of physical').why)
        return NO_READING
    _ = workstation.write(ctx.checkout / STATE_KEPT, export.out)
    ctx.note(f"kept `physical`'s state in {STATE_KEPT}")
    return PASS


def _change_state(ctx: Context, held: Deployment, leaves: list[dict[str, Any]], *command: str) -> Verdict:
    """One `pulumi` command that leaves `physical`'s state as `held` with `leaves` as its resources.

    Both states are recorded ahead of it, so that a run killed at the command
    still tells what the command left from what somebody else changed since.
    """
    ctx.record.keep_fact(STATE_OURS, [_digest(held), _digest(held | {'resources': leaves})])
    ctx.record.keep_fact(STATE_CHANGED, True)
    return _verdict(ctx.pulumi(PHYSICAL, *command, '--yes', mode=Mode.SHOWN).ok)


def _ours(ctx: Context) -> list[str]:
    return cast('list[str]', ctx.record.fact(STATE_OURS) or [])


def _state_left(ctx: Context) -> Verdict:
    """The state held to the one the run's last change of it leaves, which is the run's from here on."""
    left = _ours(ctx)[-1:]
    if [_digest(_deployment(ctx))] != left:
        ctx.note(
            f"`physical`'s state is not the one the drill's last change of it leaves: {SOMEBODY_ELSES}. The stand-down "
            'is the way on, and leaves that change in the state'
        )
        return FAIL
    ctx.record.keep_fact(STATE_OURS, left)
    return PASS


def _state_is_back(ctx: Context) -> None:
    ctx.record.keep_fact(STATE_CHANGED, False)
    (ctx.checkout / STATE_KEPT).unlink(missing_ok=True)


def _put_back(ctx: Context) -> str | None:
    """`physical`'s state as step 1 found it, imported unless somebody else has changed it since; why it is not back, or None."""
    if not ctx.record.fact(STATE_CHANGED):
        return None
    found = ctx.record.fact(STATE_FOUND)
    try:
        # An import writes over whatever stands, so the state is read right ahead of it and held to
        # what this run knows of it. A run stopped behind its import finds the state back already.
        if (now := _digest(_deployment(ctx))) != found:
            if now not in _ours(ctx):
                return SOMEBODY_ELSES
            done = ctx.pulumi(PHYSICAL, 'stack', 'import', '--file', str(STATE_KEPT))
            if not done.ok:
                return readings.failed(done, 'the import').why
            if _digest(_deployment(ctx)) != found:
                return 'the state the import left is another one'
        _state_is_back(ctx)
        if not _preview(ctx, PHYSICAL):
            ctx.note(
                "`physical`'s state is as step 1 found it, and the preview above says what its program would change"
            )
    except Refused as exc:
        return str(exc)
    return None


#: The command that gives a cluster the escrowed sealing key (credentials.md §4).
RESTORE = ('credentials', 'derived', 'sealing-key', 'restore')

#: When the operator gave the word that licenses the run. Step 0 asks for it each time it runs.
WORD = 'word'
#: How long the word licenses a stop and a termination: a run gone on from
#: later the same day stands on it, and one left for longer asks again.
WORD_LASTS = dt.timedelta(hours=24)
#: The last capacity reading.
CAPACITY = 'capacity'
#: What the run could not read and the operator reads after it.
OWED = 'owed'
#: The peak recorder's pid and start time, while the run that started it may still run it.
RECORDER = 'recorder'
#: The pid and start time of the process that holds the sealing key's generations for a run gone on from later.
HOLDER = 'holder'

#: The workflows that write the estate or move `main` with nobody reading:
#: the deploy chain, and the merge of a Renovate pull request whose previews
#: plan nothing, after which the next step's check of `main` stops the run.
FROZEN_WORKFLOWS = (chain.WORKFLOW, 'noop-automerge.yml')
#: The fact that step 0 has disabled them.
DISABLED = 'deploy.yml disabled'
#: The fact that step 0 has suspended the metrics stores' backup schedules.
SUSPENDED = 'schedules suspended'
#: The backed claims whose sources the drill has taken off their schedules.
TAGGED = 'claims off their schedules'
#: Each workload step 3 has held at zero, and the count it had.
STOPPED = 'stopped'
#: The fact that the run has changed `physical`'s state, in steps 1 and 2.
STATE_CHANGED = 'state changed'
#: A digest of that state as step 1 found it.
STATE_FOUND = 'state found'
#: The digests of the state the run's last change of it met and of the one it
#: leaves; once its step has passed, of the second alone.
STATE_OURS = 'state ours'
#: The backed claims `apps` declares.
CLAIMS = 'claims'
#: The databases `apps` declares.
DATABASES = 'databases'
#: What the last copy of each store left, which step 9 holds the store to.
LAST_COPIES = 'last copies'
#: The tag the claims' sources took those copies under.
LAST_TAG = 'last tag'
#: The timeline each database is kept on, as the operator told `make-again`.
KEPT = 'kept databases'
#: The uid of the making each claim is accepted for as starting empty, as the operator told `make-again`.
ACCEPTED_EMPTY = 'claims accepted as empty'
#: The same of each claim accepted although its restore's log says nothing of a copy.
ACCEPTED_UNREAD = 'claims accepted unread'
#: What each store that came back short of its last copy lacks, as the operator accepted it.
ACCEPTED = 'accepted shortfalls'
#: What a run after a loss did not judge, each with why.
NOT_JUDGED = 'not judged'
#: The commit of `main` at which `physical` was last read to plan no change after the rebuild.
READ_AT = 'physical read at'
#: What each plan read in step 5 planned outside the scope, by URN. One that planned any was not applied.
SCOPE_CHECKS = 'scope checks'

#: The step that terminates.
LOSS = '3'
#: The steps that do not run by name once they, or `LOSS`, have passed: their work is not done over.
UP_TO_THE_REBUILD = ('1', '2', LOSS, '4')

#: The answer that stands a stopped run down.
STAND_DOWN = 'stand down'
#: What a state changed ahead of the run's own change of it leads to, where the run can be stood down.
BACK_TO_THE_BASELINES = f'Answer `{STAND_DOWN}`, which leaves it as it is, and step 0 takes the baselines again'
#: Why a state that is neither side of the run's last change of it is left as it is.
SOMEBODY_ELSES = "it is not one the drill's last change of it met or leaves, so an import may take back a change"


def _back_to_the_baselines(ctx: Context) -> str:
    """The way on from a state that changed ahead of the run's own change of it, and so with nothing of the run's in it."""
    if after_a_loss(ctx):
        return (
            f'This run has changed nothing in it: `rm -r {record.DIRECTORY}` ends the run, its transcripts kept first, '
            'and `drill rebuild --loss` takes the baselines again'
        )
    return BACK_TO_THE_BASELINES


def _disable(ctx: Context) -> Verdict:
    """`FROZEN_WORKFLOWS` disabled, each tried whether another took or not."""
    disabled = [ctx.gh('workflow', 'disable', name, '--repo', chain.REPOSITORY).ok for name in FROZEN_WORKFLOWS]
    return _verdict(all(disabled))


def _enable(ctx: Context) -> list[Completed]:
    """`FROZEN_WORKFLOWS` enabled again; the commands that did not take."""
    enabled = [ctx.gh('workflow', 'enable', name, '--repo', chain.REPOSITORY) for name in FROZEN_WORKFLOWS]
    return [done for done in enabled if not done.ok]


def held_by(kept: Record) -> list[str]:
    """What the run recorded in `kept` has frozen, stopped or changed, and not given back, ahead of the loss."""
    held = [
        said
        for fact, said in (
            (DISABLED, f'{" and ".join(FROZEN_WORKFLOWS)} are disabled'),
            (SUSPENDED, "the metrics stores' backup schedules are suspended"),
            (TAGGED, "the backed claims' sources are off their schedules"),
            (STATE_CHANGED, "the day-1 chain, or the protection of the worker's disks, is out of `physical`'s state"),
        )
        if kept.fact(fact)
    ]
    if stopped := cast('list[object]', kept.fact(STOPPED) or []):
        held.append(f'the applications are stopped, {len(stopped)} workload(s) held at zero')
    return held


def rebuild_begun(kept: Record) -> bool:
    """Whether step 5 of the run recorded in `kept` has started an `up`, which it does behind each plan inside the scope alone."""
    return [] in cast('list[list[str]]', kept.fact(SCOPE_CHECKS) or [])


def _still_frozen(ctx: Context) -> None:
    """A step that stops between the freeze and the loss: what the run still holds, and the offer to give it back now.

    After an actual loss the offer ends with step 0: from there nothing the
    run holds would bring back what the loss took.
    """
    if after_a_loss(ctx) and ctx.record.verdict(STEPS[0].key) is PASS:
        _say_the_way_after_a_loss(ctx)
        return
    _offer_it_back(ctx, 'leave it and run `drill rebuild` to go on from where it stopped')


def _offer_it_back(ctx: Context, otherwise: str) -> None:
    """The offer to stand the run down, where it holds something and no instance has ended; `otherwise` is what another answer leaves."""
    # No instance is terminated before the last copies are recorded.
    if _last(ctx):
        try:
            ended = [each.name for each in _instances(ctx) if each.ended]
        except Refused as exc:
            ctx.note(f'nothing is offered back, since whether the cloud still runs every instance is not read: {exc}')
            return
        if ended:
            ctx.note(f'the way is forward only: {", ".join(ended)} ended')
            return
    frozen = held_by(ctx.record)
    if not frozen:
        return
    got = ctx.answer(f'{"; ".join(frozen)}. Type `{STAND_DOWN}` to undo that now, or {otherwise}:')
    if got == STAND_DOWN:
        _stand_down(ctx)
    else:
        ctx.note(f'left frozen: {"; ".join(frozen)}')


def stand_down_ahead_of_a_loss(ctx: Context) -> None:
    """What `--loss` does over the record of a deliberate run: offer to stand it down, and say how its record ends; it goes on with nothing."""
    ctx.note(
        f'{record.DIRECTORY} is the record of a deliberate run, which does not become the run after a loss, and is not '
        'gone on with here'
    )
    delete = (
        f'Once the OCI console shows that every instance has ended, and not before, `rm -r {record.DIRECTORY}` ends the '
        'record, its transcripts kept first, and `drill rebuild --loss` starts'
    )
    if rebuild_begun(ctx.record):
        ctx.note(f'its rebuild has begun, and `drill rebuild` goes on with that, ending no instance any more. {delete}')
        return
    _offer_it_back(ctx, 'anything else to leave it as it is')
    if _last(ctx):
        ctx.note(
            'its record alone names the last copies of the stores, so it is not deleted. A plain `drill rebuild` goes on '
            'from them: IT ENDS EVERY INSTANCE THAT STILL RUNS, WITH NO FURTHER QUESTION. It is the run to go on with '
            'only where the cluster is lost, or where that run itself had begun to end it'
        )
    elif ctx.record.fact(STATE_CHANGED):
        ctx.note(
            f"its record holds the only copy of `physical`'s state from before, {STATE_KEPT}, so it is not deleted while "
            f'that state is not back: `drill rebuild --loss` offers `{STAND_DOWN}` again. A plain `drill rebuild` goes on '
            'to the termination: IT ENDS EVERY INSTANCE, WITH NO FURTHER QUESTION'
        )
    else:
        held = held_by(ctx.record)
        ctx.note(f'{f"it still holds this, which nothing else names: {'; '.join(held)}. " if held else ""}{delete}')


def _say_the_way_after_a_loss(ctx: Context) -> None:
    """That nothing is offered back, and how the run is ended by hand while no node has been made."""
    if rebuild_begun(ctx.record):
        ctx.note(
            f"the way is forward only: step 5's `up` has started, so {STATE_KEPT} is no longer true of the cloud and is "
            'never imported. `drill rebuild` goes on from where the run stands'
        )
        return
    refreshed = (
        ". Step 4's refresh has started, so it can lack the instances and the volume's attachment too, and differ in "
        f"what the refresh read into {VIP} and the balancer's backends, and in the stack's outputs"
        if ctx.record.times('4')[0] is not None
        else ''
    )
    put_back = (
        f"`physical`'s state as step 1 found it is in {STATE_KEPT}. Hold it to a fresh `stack export`: that lacks the "
        f"day-1 chain, or the protection of the worker's disks, which this run took out{refreshed}. A difference in "
        "anything else but the times and `metadata`, `pulumi`'s note of the last edit, is a change of somebody else. "
        'Put it back with '
        f'`mise x uv -- uv run ci-stack physical stack import --file {STATE_KEPT}`, and only then'
        if ctx.record.fact(STATE_CHANGED)
        else "`physical`'s state is as the run found it, so"
    )
    ctx.note(
        'nothing is offered back in a run after a loss: `drill rebuild` goes on from where the run stands. Until step '
        "5's `up` the run can also be ended by hand. "
        f'{put_back} `rm -r {record.DIRECTORY}` ends it, its transcripts kept first. operations.md §3.7 can follow, where '
        f'a snapshot restores after all, or `drill rebuild --loss` from its start. {" and ".join(FROZEN_WORKFLOWS)} stay '
        'disabled until each is enabled'
    )


def _past_the_loss(ctx: Context) -> None:
    """A stop of step 4 or 5: after an actual loss, the way that is left; a deliberate run made its loss itself, and goes on."""
    if after_a_loss(ctx):
        _say_the_way_after_a_loss(ctx)


# --------------------------------------------------------------------------
# Step 0: the baseline, and the go.
# --------------------------------------------------------------------------


def _freeze(ctx: Context) -> Verdict:
    # A step 0 run again over applications it had stopped starts as the first
    # did: the previews below plan a count that is not the declared one.
    for done in (failed := _give_back(ctx)):
        ctx.note(f'`{shlex.join(done.argv)}` did not take: {done.said}')
    if failed:
        return FAIL
    ctx.record.keep_fact(OWED, [])
    # Recorded ahead of the command, so that a run killed at it still names it.
    ctx.record.keep_fact(DISABLED, True)
    return _disable(ctx)


def _converged(ctx: Context) -> Verdict:
    if after_a_loss(ctx):
        # The others' programs read the cluster, and a preview of `physical` would plan the loss itself.
        return _verdict(_preview(ctx, DNS))
    # Every preview runs, so that a diff in one does not hide another's.
    clean = [_preview(ctx, stack) for stack in (PHYSICAL, DNS, K8S_BASE, APPS)]
    if not all(clean):
        return FAIL
    _state_is_back(ctx)
    return PASS


def _take_baselines(ctx: Context) -> Verdict:
    for kind, read in _baselines(ctx):
        reading = read(ctx) if _takes(ctx, kind) else NotTaken('it is read through the cluster, which is lost')
        ctx.record.keep_baseline(kind.name, kind.keep(reading))
        ctx.note(kind.shown(reading))
    unwhole = unwhole_baselines(ctx)
    for each in unwhole:
        ctx.note(f'not whole, taken again: {each}')
    return NO_READING if unwhole else PASS


def _declared(ctx: Context) -> Verdict:
    """Every database and every claim of `apps` is declared to start from its own newest copy, which the last copy becomes."""
    ctx.note('reading what `apps` declares: a preview of it, which refreshes every resource of the stack first')
    read = ctx.declares(ctx.checkout, ctx.session.environments.base)
    elsewhere = [stores.key(it.ref) for it in read.databases if not it.own_archive]
    if elsewhere:
        ctx.note(
            f'declared to start from another origin than its own archive: {", ".join(elsewhere)}. A rebuild would '
            'bring such a database back as it landed, without what was written since: it runs once the cut has the '
            'declaration name the archive (cluster/storage.md §5)'
        )
    older = {stores.key(it.ref): it.point for it in read.claims if it.point is not None}
    for claim, point in older.items():
        ctx.note(
            f'{claim} is declared to restore from {point}, so a rebuild would pass its last copy over: take the '
            'restore point out of its declaration, and merge and deploy that first'
        )
    ctx.record.keep_fact(CLAIMS, [stores.key(it.ref) for it in read.claims if it.restore is not None])
    ctx.record.keep_fact(DATABASES, [stores.key(it.ref) for it in read.databases])
    sources, databases = _carried(ctx, ctx.cluster().read())
    ctx.note(f'the stores: {len(sources)} claim(s), {len(databases)} database(s), {len(schedule.METRICS_BACKUPS)} more')
    return _verdict(not elsewhere and not older)


#: The program's one `ClusterIssuer`, which signs every certificate it declares
#: for a name in a zone. A certificate of a chart's own names an `Issuer`.
#: A script imports no component, so the name is spelled here, and
#: `tests/test_drill.py` holds it to `components.certificates`.
ISSUER = 'letsencrypt'


def _certificates(ctx: Context) -> list[dict[str, Any]] | Verdict:
    """Every certificate the cluster holds from `ISSUER`, one for each served zone among them; or the verdict where it is not so.

    They are the ones the program declares, since both stacks have converged
    wherever this is read.
    """
    listing = ctx.kubectl('get', 'certificates.cert-manager.io', '-A', '-o', 'json', quiet=True)
    if (listed := _items(ctx, listing, 'the certificates')) is None:
        return NO_READING
    held = [
        it
        for it in listed
        if (at(it, 'spec', 'issuerRef', 'kind'), at(it, 'spec', 'issuerRef', 'name')) == ('ClusterIssuer', ISSUER)
    ]
    if missing := [
        zone
        for zone in conventions.routes.served_zones()
        if not any(zone in items(it, 'spec', 'dnsNames') for it in held)
    ]:
        ctx.note(f'the cluster holds no certificate from {ISSUER} for {", ".join(missing)}')
        return FAIL
    return held


def _budget(ctx: Context) -> Verdict:
    """What Let's Encrypt has issued for each set of names of late, which has to leave room for this run."""
    held = _certificates(ctx)
    if isinstance(held, Verdict):
        return held
    now = ctx.clock()
    since = record.stamp(now - budget.WINDOW)
    stale = budget.stale(ctx.run([*CURL, budget.LOGS], quiet=True), now)

    @cache
    def issued(zone: str) -> Reading[list[budget.Issued]]:
        return stale or _issued(ctx, zone)

    refused, unread = False, list[str]()
    for certificate in held:
        names = frozenset(map(str, items(certificate, 'spec', 'dnsNames')))
        shown = ' and '.join(sorted(names))
        zone = next((zone for zone in conventions.ALL_ZONES if any(name.endswith(zone) for name in names)), None)
        if zone is None:
            raise Refused(f'the certificate {_name(certificate)} from {ISSUER} is for no name of a zone: {shown}')
        since_held = at(certificate, 'status', 'notBefore')
        not_before = dt.datetime.fromisoformat(since_held) if isinstance(since_held, str) else None
        read = issued(zone)
        counted = read if isinstance(read, NoReading) else budget.spent(read, names, not_before, now)
        if isinstance(counted, NoReading):
            ctx.note(f'{shown}: no reading ({counted.why})')
            unread.append(f'{shown}{f" (the cluster holds one from {record.stamp(not_before)})" if not_before else ""}')
            continue
        ctx.note(f'{shown}: {len(counted)} issued since {since}: {", ".join(map(record.stamp, counted)) or "none"}')
        if (when := budget.admitted_at(counted)) is not None:
            refused = True
            ctx.note(f'{shown}: more than {budget.MOST}, until {record.stamp(when)}')
    if unread and not refused:
        got = ctx.answer(
            f"Count by hand, by the crt.sh read of declarative/dns.md §1.2, what Let's Encrypt has issued since {since} "
            f'for each of these exact sets of names: {"; ".join(unread)}. The one the cluster holds counts too, where '
            'the read does not show it. Type the largest of the counts, or nothing to stop here:'
        )
        if got is None or not got.strip().isdecimal():
            return NO_READING
        refused = int(got) > budget.MOST
    if refused:
        ctx.note("the budget of Let's Encrypt's certificates does not carry this run, which waits until it does")
        _stand_down(ctx)
        return FAIL
    return PASS


#: How a source outside the estate is read: an error of its own is a failure,
#: and one that may pass is tried again, unless the source asks for a longer
#: wait than the minute all tries have. `-q`, which `curl` reads only as its
#: first argument, keeps it from any configuration file.
CURL = ('curl', '-q', '-fsS', '--max-time', '60', '--retry', '3', '--retry-max-time', '60')


def _issued(ctx: Context, zone: str) -> Reading[list[budget.Issued]]:
    """Every unexpired certificate Cert Spotter has for `zone` and the names under it."""
    found: list[budget.Issued] = []
    while True:
        read = budget.page(ctx.run([*CURL, budget.query(zone, found[-1].id if found else None)], quiet=True))
        if isinstance(read, NoReading):
            return read
        if not read:
            return found
        found += read


def _carried(ctx: Context, held: Live) -> tuple[tuple[Ref, ...], tuple[Ref, ...]]:
    """The claims' sources and the databases `held` has, which are those step 0 read off the program."""
    return stores.carried(
        held,
        claims=cast('list[str]', ctx.record.fact(CLAIMS) or []),
        databases=cast('list[str]', ctx.record.fact(DATABASES) or []),
    )


def _copy(ctx: Context, tag: str, *, with_databases: bool) -> dict[str, dict[str, object]] | None:
    """Copy every backed claim, both metrics stores and, where asked, every database, all at once; what each copy left, or None where one is broken."""
    cluster = ctx.cluster()
    sources, databases = _carried(ctx, cluster.read())
    if not with_databases:
        databases = ()
    ctx.record.keep_fact(TAGGED, [stores.key(it) for it in sources])
    ctx.note(
        f'copying {len(sources)} claim(s), {len(databases)} database(s) and {len(schedule.METRICS_BACKUPS)} metrics '
        'stores at once'
    )

    @cache
    def outputs() -> Mapping[str, object]:
        done = ctx.pulumi(PHYSICAL, 'stack', 'output', '--json', '--show-secrets', secret=True)
        if not done.ok:
            raise Refused(readings.failed(done, "the writer keys in `physical`'s outputs").why)
        try:
            return record.as_mapping(json.loads(done.out))
        except ValueError:
            raise Refused("what the read of `physical`'s outputs printed is not JSON") from None

    copies: list[stores.Copy] = [
        *(stores.ClaimCopy(it, cluster, tag, lambda prefix: ctx.snapshots(prefix, outputs())) for it in sources),
        *(stores.DatabaseCopy(it, cluster, f'{it.name}-{tag}') for it in databases),
        *(stores.MetricsCopy(it, cluster, f'{tag}-{it}') for it in schedule.METRICS_BACKUPS),
    ]
    kept, whole = stores.copy_all(cluster, copies, say=ctx.note, pause=ctx.pause)
    return kept if whole else None


def _tag(ctx: Context, round_: str) -> str:
    """The name a round's copies go by, which no other round has."""
    return f'drill-{round_}-{ctx.clock():%Y%m%d%H%M%S}'


def _first_copies(ctx: Context) -> Verdict:
    """A copy of every claim and metrics store while the applications run, which leaves the last one little to send."""
    ctx.record.keep_fact(SUSPENDED, True)
    for job in schedule.METRICS_BACKUPS.values():
        if not ctx.kubectl('-n', job.namespace, 'patch', 'cronjob', job.cronjob, '-p', '{"spec":{"suspend":true}}').ok:
            return FAIL
    return _verdict(_copy(ctx, _tag(ctx, 'first'), with_databases=False) is not None)


def _domains(ctx: Context) -> frozenset[str] | None:
    """The availability domain of every cloud node `physical`'s state holds an instance of."""
    export = ctx.export()
    listed = scope.resources(export.out) if export.ok else None
    if listed is None:
        ctx.note(f'the availability domains of the instances are not read: {export.said}')
        return None
    return scope.domains(listed, INSTANCE, [_display(node) for node in conventions.CLOUD_NODES])


def _open_kit(ctx: Context) -> None:
    """The sealing key's generations opened with the kit, and left with a holder; refused where no password is typed.

    The password and the recovery key go with this function's own names.
    """
    ctx.note('opening the kit, for the sealing key step 8 writes into the cluster')
    kit = ctx.sitting.kit()
    while True:
        try:
            kit.unlock()
            break
        except KdbxError as exc:
            ctx.note(str(exc))
    vault = escrow.Vault.open(kit, _registry(ctx))
    ctx.sitting.keys = keys = Generations(derived.sealing_keys(vault))
    _ = _let_go(ctx)
    try:
        ctx.record.keep_fact(HOLDER, list(ctx.sitting.holder.start(ctx.record.path.parent, keys.packed())))
    except NotKept as exc:
        ctx.note(f"a run gone on from later asks for the kit's password again: {exc}")


def _registry(ctx: Context) -> escrow.Registry:
    return escrow.Registry.open(ctx.checkout / escrow.DIRECTORY)


def _holder(ctx: Context) -> Identity | None:
    if not isinstance(left := ctx.record.fact(HOLDER), list):
        return None
    pid, started = cast('list[Any]', left)
    return int(pid), str(started)


def _had_kept(ctx: Context) -> bool:
    """The generations from the holder an earlier process of this run left; False, saying why, where it left one and they are not had."""
    if (identity := _holder(ctx)) is None:
        return False
    try:
        keys = Generations.unpacked(ctx.sitting.holder.ask(ctx.record.path.parent, identity))
        if (has := sorted(keys.keys)) != (escrowed := _registry(ctx).generations(escrow.SEALING_KEY)):
            raise NotKept(f'it is generations {has}, and the escrow holds {escrowed} now')
    except NotKept as exc:
        ctx.note(f'the sealing key an earlier process of this run opened is not taken: {exc}')
        return False
    ctx.note(f'the sealing key is the one an earlier process of this run opened, held by pid {identity[0]}')
    ctx.sitting.keys = keys
    return True


def _let_go(ctx: Context) -> Verdict:
    """End the holder this run left, where it left one: nothing after it needs what the kit opened.

    One that is not ended stops nothing, since it ends by itself (`kept.LASTS`).
    """
    if (identity := _holder(ctx)) is not None:
        try:
            ctx.sitting.holder.end(ctx.record.path.parent, identity)
        except NotKept as exc:
            ctx.note(str(exc))
        else:
            ctx.record.keep_fact(HOLDER, None)
            ctx.note(f'the process that held the sealing key, pid {identity[0]}, is ended')
    return PASS


def _have_the_keys(ctx: Context) -> None:
    """What step 8 needs of this machine, had ahead of the first step where this run comes to it: the sealing key."""
    if KEYS not in ctx.sitting.ahead or 'sealing' in ctx.record.passed_parts(KEYS):
        return
    if ctx.sitting.keys is None and not _had_kept(ctx):
        _open_kit(ctx)


def _word_refusal(ctx: Context) -> str | None:
    """Why the recorded word licenses nothing now, or None where it does."""
    given = cast('str | None', ctx.record.fact(WORD))
    if given is None:
        return 'no word is given'
    if ctx.clock() - (at := dt.datetime.fromisoformat(given)) > WORD_LASTS:
        return f'the word was given at {at:%Y-%m-%d %H:%M}Z, more than {WORD_LASTS} before now'
    return None


def _ask_the_word(ctx: Context) -> bool:
    names = ', '.join(_display(node) for node in conventions.CLOUD_NODES)
    licensed = (
        "the stacks' state is rewritten, the worker is replaced with its disks, and the cluster is built from an empty "
        'etcd and the newest copy its schedules left of each store'
        if after_a_loss(ctx)
        else f"the applications stop, the instances {names} are terminated, the stacks' state is rewritten, and the "
        'cluster is rebuilt from its last copies'
    )
    got = ctx.answer(
        f'Type `{GO}` to license the rest of the run, with no further question unless something fails: {licensed}. '
        'Anything else licenses nothing:'
    )
    if got != GO:
        return False
    ctx.record.keep_fact(WORD, ctx.clock().isoformat())
    return True


#: The operator's word.
GO = 'go'


def _baselines_whole(ctx: Context) -> bool:
    """Every baseline shown as it is recorded, and whether each is what the go stands on."""
    for kind, _ in _baselines(ctx):
        ctx.note(kind.shown(baseline(ctx, kind)))
    if unwhole := unwhole_baselines(ctx):
        ctx.note(
            f'the go is refused while a baseline is not whole: {"; ".join(unwhole)}. '
            f'`drill rebuild {STEPS[0].key}` takes them again'
        )
    return not unwhole


def _go(ctx: Context) -> Verdict:
    """The opening: everything the operator gives, ahead of anything that stops."""
    if not _baselines_whole(ctx):
        return NO_READING
    _legacy_at_the_opening(ctx)
    _have_the_keys(ctx)
    if not _report_capacity(ctx):
        _paste_capacity(ctx)
    if (refusal := _capacity_refusal(ctx)) is not None:
        ctx.note(f'the capacity reading does not pass: {refusal}; the run waits for another day')
    if refusal is not None or not _ask_the_word(ctx):
        _stand_down(ctx)
        return FAIL
    return PASS


def at_start(ctx: Context) -> Verdict:
    """What a run that goes on past the opening lacks of it, given ahead of its first part; a run still to come to the opening is given it there."""
    if 'go' not in ctx.record.passed_parts(STEPS[0].key):
        return PASS
    _legacy_at_the_opening(ctx)
    _have_the_keys(ctx)
    if after_a_loss(ctx) or 'stop' in ctx.record.passed_parts(LOSS):
        # The word and the reading licensed the stop, and what they licensed runs on to the termination. After an
        # actual loss there is neither, and the word stands for the run.
        return PASS
    # Whether the reading passes is judged where something stands on it.
    if not _report_capacity(ctx) and _capacity_refusal(ctx) is not None:
        _paste_capacity(ctx)
    return _verdict(_word_refusal(ctx) is None or _ask_the_word(ctx))


def keep_recorder(ctx: Context, step: str) -> None:
    """The peak recorder, running from step 1 until step 9 imports what it recorded; one that ended is named and started again.

    After an actual loss it runs from step 6, which starts it over the nodes
    step 5 made: until then there is no control plane for it to read.
    """
    if step in (STEPS[0].key, PASS_READINGS_KEY) or 'peaks' in ctx.record.passed_parts(STEP_9):
        return
    if after_a_loss(ctx) and 'recorder' not in ctx.record.passed_parts(STEP_6):
        return
    if (running := ctx.sitting.recorder) is not None:
        if (how := running.ended()) is None:
            return
        ctx.note(f'the peak recorder ended by itself: {how}')
    _start_recorder(ctx)


def _start_recorder(ctx: Context) -> None:
    """A recorder of this run's own, recorded so that a drill started after this one ends it where it outlives this one."""
    if isinstance(left := ctx.record.fact(RECORDER), list):
        pid, started = cast('list[Any]', left)
        if stop_left(int(pid), str(started)):
            ctx.note(f'stopped the peak recorder an earlier run left running, pid {pid}')
        ctx.record.keep_fact(RECORDER, None)
    argv = ['perf', 'record', str(PEAKS)]
    ctx.note(f'starting the peak recorder beside the steps: {shlex.join(argv)}, which prints to {PEAKS_LOG}')
    try:
        ctx.sitting.recorder = ctx.sitting.background(
            argv, env=ctx.session.environments.tool(), cwd=ctx.checkout, log=ctx.checkout / PEAKS_LOG
        )
    except OSError as exc:
        ctx.sitting.recorder = None
        ctx.note(f'the peak recorder did not start, and the run goes on without it: {exc}')
        return
    if (identity := ctx.sitting.recorder.identity()) is not None:
        ctx.record.keep_fact(RECORDER, list(identity))


# --------------------------------------------------------------------------
# Steps 1 and 2: the day-1 chain leaves state, and the worker's disks lose their protection.
# --------------------------------------------------------------------------


def _targets(ctx: Context, targets: scope.Targets, what: str) -> list[str] | None:
    """The URNs `targets` selects, printed; None where the list is not the count its step holds it to."""
    found = ctx.urns()
    if isinstance(found, NoReading):
        ctx.note(found.why)
        return None
    return _selected(ctx, targets, found, what)


def _selected(ctx: Context, targets: scope.Targets, found: Sequence[str], what: str) -> list[str] | None:
    """Those of `found` that `targets` selects, printed; None where they are not the count its step holds them to."""
    selected = targets.of(found)
    ctx.note('\n'.join(selected) or '(none)')
    if len(selected) != targets.count:
        ctx.note(f'{what}: the list holds {len(selected)}, not {targets.count}; nothing is run')
        return None
    return selected


def _day1_standing(ctx: Context, held: Deployment) -> list[str]:
    """The day-1 chain as `held` lists it; where it stands whole, the run has taken none of it.

    A part of it says nothing of what the run did: somebody's `up` behind the
    command makes some of the chain again and fails at the rest.
    """
    standing = scope.DAY1.of(_urns(held))
    if len(standing) == scope.DAY1.count:
        ctx.record.keep_fact(STATE_CHANGED, False)
    return standing


def _day1(ctx: Context) -> Verdict:
    """The day-1 chain out of state by one edit of it, which `pulumi` makes whole or not at all."""
    held = _deployment(ctx)
    if not _day1_standing(ctx, held) and ctx.record.fact(STATE_CHANGED):
        # `state left` holds the rest of the state to what the command leaves.
        ctx.note('the day-1 chain is out of state already')
        return PASS
    selected = _selected(ctx, scope.DAY1, _urns(held), 'the day-1 chain')
    if selected is None:
        return FAIL
    if _digest(held) != ctx.record.fact(STATE_FOUND):
        ctx.note(f"nothing is run: `physical`'s state is not the one this step kept. {_back_to_the_baselines(ctx)}")
        return FAIL
    leaves = [each for each in _entries(held) if each.get('urn') not in selected]
    taken = _change_state(ctx, held, leaves, 'state', 'delete', *selected)
    if taken is not PASS:
        _ = _day1_standing(ctx, _deployment(ctx))
    return taken


def _unprotect(ctx: Context) -> Verdict:
    held = _deployment(ctx)
    selected = _selected(ctx, scope.DISKS, _urns(held), "the worker's disks")
    if selected is None:
        return FAIL
    if _digest(held) not in _ours(ctx):
        ctx.note(f"nothing is run on `physical`'s state: {SOMEBODY_ELSES}")
        return FAIL
    # A protection that is off is left out of the state.
    leaves = [
        {key: value for key, value in each.items() if key != 'protect'} if each.get('urn') in selected else each
        for each in _entries(held)
    ]
    return _change_state(ctx, held, leaves, 'state', 'unprotect', *selected)


# --------------------------------------------------------------------------
# Step 3: the loss.
# --------------------------------------------------------------------------

INSTANCE = 'oci:Core/instance:Instance'
PUBLIC_IP = 'oci:Core/publicIp:PublicIp'
VOLUME = 'oci:Core/volume:Volume'
#: The dedicated VIP's reserved public address, by its display name.
VIP = f'{conventions.CLUSTER_NAME}-vip1'


def _display(name: str) -> str:
    return f'{conventions.CLUSTER_NAME}-{name}'


def _capacity_refusal(ctx: Context) -> str | None:
    """Why the recorded capacity reading does not license a termination now, or None where it does."""
    if (required := _domains(ctx)) is None:
        return 'the availability domains of the instances are not read'
    kept = _recorded_capacity(ctx)
    return 'no reading is recorded' if kept is None else kept.refusal(ctx.clock(), required)


#: What the cloud answers for a resource it no longer holds, which is also what it answers a key that may not read it.
ABSENT = 'absent'
#: The states of a resource that has ended.
GONE = frozenset({oci_recovery.TERMINATED, ABSENT})


@dataclass(frozen=True)
class Instance:
    """One control plane's instance, as `physical`'s state names it and the cloud answers for it."""

    name: str
    ocid: str
    state: str

    @property
    def terminated(self) -> bool:
        return self.state in GONE

    @property
    def ended(self) -> bool:
        return self.terminated or self.state == 'TERMINATING'


def _cloud(ctx: Context, ocids: Sequence[str]) -> dict[str, list[str]]:
    """The words of the cloud's answer for each of `ocids`, from its state on; refused where one has none.

    A line is the resource's kind, its name, its OCID and those words, and a
    name may hold spaces: OCI calls a boot volume `<instance> (Boot Volume)`.
    """
    read = ctx.run(['credentials', 'derived', 'oci-physical', 'read', *ocids])
    if not read.ok:
        raise Refused(readings.failed(read, 'the reading of the cloud').why)
    lines = [line.split() for line in read.out.splitlines()]
    answered = {ocid: words[words.index(ocid) + 1 :] for ocid in ocids for words in lines if ocid in words}
    if silent := [ocid for ocid in ocids if not answered.get(ocid)]:
        raise Refused(f'the cloud was not read for {", ".join(silent)}')
    return answered


def _instances(ctx: Context) -> list[Instance]:
    """Every control plane's instance, read off the cloud now; refused where one is not."""
    names = [_display(node) for node in conventions.CLOUD_NODES]
    ocids = _one_each(ctx, ctx.export(), INSTANCE, names)
    if ocids is None:
        raise Refused("the instances are not read off `physical`'s state")
    answered = _cloud(ctx, ocids)
    return [Instance(name, ocid, answered[ocid][0]) for name, ocid in zip(names, ocids, strict=True)]


def _copies_stand(ctx: Context) -> bool:
    """Whether an instance has ended, from where the recorded copies are the last there can be; refused where it has none to stand on."""
    ended = [each.name for each in _instances(ctx) if each.ended]
    if not ended:
        return False
    if not _last(ctx):
        raise Refused(
            f'{", ".join(ended)} ended ahead of the last copies, and not by this run: a node that is lost is '
            'replaced by operations.md §3.1, with this run stood down'
        )
    ctx.note(f'{", ".join(ended)} ended, so the copies recorded ahead of it stand')
    return True


def _stop_applications(ctx: Context) -> Verdict:
    """The applications stopped, under a word and a capacity reading that license the termination after it.

    Both are judged here, where a refusal costs no outage, and so is the state
    they are terminated over.
    """
    if _copies_stand(ctx):
        return PASS
    _ = _report_capacity(ctx)
    if (refusal := _word_refusal(ctx) or _capacity_refusal(ctx)) is not None:
        ctx.note(f'nothing is stopped: {refusal}. `drill rebuild` asks for what it lacks as it starts')
        return FAIL
    if (state := _state_left(ctx)) is not PASS:
        ctx.note('nothing is stopped')
        return state
    _hold_stopped(ctx)
    return PASS


def _beside(ctx: Context) -> frozenset[str]:
    """The namespaces of the stores, whose workloads are what writes them."""
    return frozenset(
        stores.named(DATABASE, it).namespace
        for fact in (CLAIMS, DATABASES)
        for it in cast('list[str]', ctx.record.fact(fact) or [])
    )


def _hold_stopped(ctx: Context) -> None:
    """Every workload beside a backed claim or a database at zero, and its pods gone."""

    def record_counts(running: Mapping[Ref, int]) -> None:
        before = cast('list[tuple[str, str, str, int]]', ctx.record.fact(STOPPED) or [])
        counts = {Ref(*it[:3]): it[3] for it in before} | dict(running)
        ctx.record.keep_fact(STOPPED, [[*ref, count] for ref, count in sorted(counts.items())])

    stores.stop(ctx.cluster(), _beside(ctx), record=record_counts, say=ctx.note, pause=ctx.pause)


def _last_copies(ctx: Context) -> Verdict:
    """The copies the rebuilt cluster starts from: of every claim, database and metrics store, with no application running."""
    if _copies_stand(ctx):
        return PASS
    # An earlier round's are the last of nothing once this one begins.
    ctx.record.keep_fact(LAST_COPIES, {})
    # A step resumed here finds them stopped, unless somebody has started one since.
    _hold_stopped(ctx)
    tag = _tag(ctx, 'last')
    kept = _copy(ctx, tag, with_databases=True)
    if kept is None:
        return FAIL
    ctx.record.keep_fact(LAST_COPIES, kept)
    ctx.record.keep_fact(LAST_TAG, tag)
    if empty := sorted(name for name, snapshot in kept.get(stores.CLAIMS, {}).items() if snapshot is None):
        ctx.note(f'these claims hold no file and have no copy, and come back empty: {", ".join(empty)}')
    return PASS


def _last(ctx: Context) -> dict[str, dict[str, object]]:
    return _last_of(ctx.record)


def _last_of(kept: Record) -> dict[str, dict[str, object]]:
    return cast('dict[str, dict[str, object]]', kept.fact(LAST_COPIES) or {})


def _still_last(ctx: Context) -> bool:
    """Whether the last copies are still the last, by what the cloud says of the instances and the cluster of the stores."""
    instances = _instances(ctx)
    up = [each for each in instances if not each.ended]
    if 2 * len(up) <= len(instances):
        # No quorum is left, so nothing has been started since it went.
        return True
    try:
        held = ctx.cluster().read()
    except Refused as exc:
        if len(up) == len(instances):
            raise
        raise Refused(
            f'{exc}. An instance ended, and of the others {", ".join(f"{it.name} is {it.state}" for it in up)}. '
            'Start each one that is stopped and run `drill rebuild` again; or, where nothing was started since the '
            'last copies, end them by hand with `credentials derived oci-physical terminate '
            f'{" ".join(it.ocid for it in up)}`, after which step {LOSS} passes'
        ) from exc
    since = stores.writing(held, _beside(ctx))
    if len(up) < len(instances):
        if since:
            ctx.note(
                f'nothing more is terminated: {"; ".join(since)}. An instance ended, so the copies cannot be taken '
                'again: hold it at zero with `kubectl scale`, and `drill rebuild` goes on. What it wrote since the '
                'copies is lost'
            )
        return not since
    sources, _ = _carried(ctx, held)
    since += stores.asked_since(held, sources, tag=str(ctx.record.fact(LAST_TAG)))
    if since:
        ctx.note(
            f'nothing is terminated: the last copies may not be the last. {"; ".join(since)}. `drill rebuild` stops '
            'the applications and takes the copies again'
        )
        ctx.record.forget(LOSS)
        ctx.record.keep_fact(LAST_COPIES, {})
    return not since


def _one_each(ctx: Context, export: Completed, kind: str, names: Sequence[str]) -> list[str] | None:
    if not export.ok:
        ctx.note(readings.failed(export, 'the export of physical').why)
        return None
    if (listed := scope.resources(export.out)) is None:
        ctx.note(readings.NOT_AN_EXPORT.why)
        return None
    found = {name: scope.ocid(listed, kind, name) for name in names}
    if any(len(ids) != 1 for ids in found.values()):
        ctx.note('; '.join(f'{name}: {len(ids)} found, not one' for name, ids in found.items() if len(ids) != 1))
        return None
    return [ids[0] for ids in found.values()]


def _terminate(ctx: Context) -> Verdict:
    instances = _instances(ctx)
    standing = [each for each in instances if not each.terminated]
    if not standing:
        ctx.note('every instance is terminated already')
        return PASS
    ctx.note('\n'.join(f'{each.name} {each.ocid} {each.state}' for each in standing))
    # The word and a pasted reading were judged at the stop, which licensed
    # this; what is judged again here is the cloud, where OCI makes the
    # drill's own report.
    if _report_capacity(ctx) and (refusal := _capacity_refusal(ctx)) is not None:
        ctx.note(f'nothing is terminated: {refusal}')
        return FAIL
    if not _at_main(ctx):
        ctx.note('nothing is terminated')
        return FAIL
    # Once one has ended the way is forward only, and step 6 holds the state to the baselines.
    if not any(each.ended for each in instances) and (state := _state_left(ctx)) is not PASS:
        ctx.note('nothing is terminated')
        return state
    if not _still_last(ctx):
        return FAIL
    ocids = [each.ocid for each in standing]
    return _verdict(ctx.run(['credentials', 'derived', 'oci-physical', 'terminate', *ocids], mode=Mode.SHOWN).ok)


def _unassigned(answered: Sequence[str]) -> bool:
    """Whether the words of the cloud's answer for the reserved IP read it as kept, on no private IP."""
    return {'lifetime=RESERVED', 'assigned=-'} <= set(answered)


def _left(ctx: Context) -> Verdict:
    volumes = [_display(volume) for volume in readings.volumes()]
    export = ctx.export()
    vip = _one_each(ctx, export, PUBLIC_IP, [VIP])
    held = _one_each(ctx, export, VOLUME, volumes)
    if vip is None or held is None:
        return FAIL
    answered = _cloud(ctx, [*vip, *held])
    reserved = _unassigned(answered[vip[0]])
    detached = all(answered[ocid][0] == 'AVAILABLE' and 'attached-to=-' in answered[ocid] for ocid in held)
    ctx.note(f'{VIP} reserved and unassigned: {reserved}; every node volume available and detached: {detached}')
    return _verdict(reserved and detached)


# --------------------------------------------------------------------------
# Steps 0 and 3 of a run after an actual loss: the loss is read, and never made.
# --------------------------------------------------------------------------


def _instance_entries(export: Completed) -> list[dict[str, Any]]:
    return [each for each in scope.resources(export.out) or [] if each.get('type') == INSTANCE]


def _recorded_instances(ctx: Context) -> tuple[list[Instance], list[str]]:
    """Every instance `physical`'s state records, read off the cloud now, and the control planes it records none of; refused where one is not read.

    A node volume, which the loss leaves, is read by the same call: where OCI
    answers for none, it does not say that it holds no instance either, since
    one policy statement gives the key both.
    """
    export = ctx.export()
    recorded = {str(each.get('id')): str(scope.displayed(each)) for each in _instance_entries(export)}
    names = [_display(node) for node in conventions.CLOUD_NODES]
    here = [name for name in names if name in recorded.values()]
    volumes = _one_each(ctx, export, VOLUME, [_display(volume) for volume in readings.volumes()])
    if volumes is None or _one_each(ctx, export, INSTANCE, here) is None:
        raise Refused("the instances and the node volumes are not read off `physical`'s state")
    answered = _cloud(ctx, [*recorded, *volumes])
    found = [Instance(name, ocid, answered[ocid][0]) for ocid, name in recorded.items()]
    if any(each.state == ABSENT for each in found) and any(answered[ocid][0] == ABSENT for ocid in volumes):
        raise Refused(
            f'OCI answers `{ABSENT}` for the node volume as well, as it does to a key that may not read either, so this '
            'is no reading of the instances. Where the volume is gone too, this is not the loss that is rebuilt here '
            '(operations.md §3.5, "What is kept")'
        )
    return found, [name for name in names if name not in here]


def _all_ended(ctx: Context) -> Verdict:
    """Whether every control plane has ended, by the cloud's word alone; where not, what was read, and the runbook that begins by reading the rest."""
    read, unrecorded = _recorded_instances(ctx)
    ctx.note(
        '\n'.join(
            [
                *(f'{each.name} {each.ocid} {each.state}' for each in read),
                *(f"{name}: `physical`'s state records none, so it is not read" for name in unrecorded),
            ]
        )
    )
    if up := [each for each in read if not each.ended]:
        ctx.note(
            f'not every instance has ended: {", ".join(each.name for each in up)} did not. {_runbook_of(up, read)}'
        )
        return FAIL
    if ending := [each.name for each in read if not each.terminated]:
        ctx.note(f'not ended yet: {", ".join(ending)}. That is no reading of a loss, and is read again')
        return NO_READING
    if unrecorded:
        ctx.note(
            f"every instance `physical`'s state records has ended, and it records no {', '.join(unrecorded)}, as after a "
            'refresh that read it gone. Whether that has ended is not read then, however often this is run. Where step 4 '
            f'of a run of this drill dropped it, the {STATE_KEPT.name} of that run puts it back, imported while no `up` '
            'has run since. Otherwise operations.md §3.7 is taken from its start, whose step 1 reads each control plane'
        )
        return NO_READING
    ctx.note(f"every instance `physical`'s state records has ended, as OCI answers at {record.stamp(ctx.clock())}")
    return PASS


def _runbook_of(up: Sequence[Instance], read: Sequence[Instance]) -> str:
    """Where a cluster belongs of whose instances `up` have not ended: by the quorum over the control planes declared, whether the state records each or not."""
    names = [_display(node) for node in conventions.CLOUD_NODES]
    serving = [each for each in up if each.name in names]
    if any(each.state in ('STOPPING', 'STOPPED') for each in up):
        return 'An instance that is stopped keeps its data, and is started from the console (operations.md §3.4)'
    if not serving:
        return 'It is no control plane the program declares, and the OCI console says what it is'
    if len(serving) == len(names) and len(up) == len(read):
        return (
            'There is no loss. A cluster that does not answer over them may only be out of reach, and one whose etcd '
            'is gone is recovered by operations.md §3.6 or §3.7'
        )
    if 2 * len(serving) > len(names):
        return 'Etcd has its quorum in them, and operations.md §3.1 replaces what is lost'
    return 'What is left may hold the data of etcd, and operations.md §3.6 recovers from it'


def _lost(ctx: Context) -> Verdict:
    """The reading that admits the run, ahead of anything it would freeze."""
    return _ahead_of_the_freeze(ctx, _all_ended(ctx))


def _nothing_holds_on(ctx: Context) -> Verdict:
    """The reserved address and the node volumes free, which an instance that runs unknown to the state would hold; what its reading of the instances alone cannot see."""
    read = _left(ctx)
    if read is FAIL:
        ctx.note(
            'what the instances held is not free. Where an instance holds it, a cluster runs that the state does not '
            'name, as under a state older than its last rebuild: it is not lost, and the state is what is put right, by '
            'what the OCI console shows. Where the node volume has ended too, this is not the loss that is rebuilt here'
        )
    return _ahead_of_the_freeze(ctx, read)


def _ahead_of_the_freeze(ctx: Context, read: Verdict) -> Verdict:
    """`read`, with how a run it refuses ends, which has nothing to give back."""
    if read is FAIL and not ctx.record.fact(DISABLED):
        ctx.note(f'this run has changed nothing. `rm -r {record.DIRECTORY}` ends it, where another runbook is the one')
    return read


def _go_after_a_loss(ctx: Context) -> Verdict:
    """The opening after an actual loss, over a reading of the loss made now: what the run does not read is said, and the kit and the word are given."""
    if (read := _all_ended(ctx)) is not PASS:
        return read
    if not _baselines_whole(ctx):
        return NO_READING
    _legacy_at_the_opening(ctx)
    _have_the_keys(ctx)
    _not_judged(
        ctx,
        f'what `{APPS}` declares each store to start from',
        "that is read through the cluster. A database whose declared origin is a land's bootstrap comes back as it "
        'landed, and a claim that names a restore point starts from that one',
    )
    compared = ', '.join(kind.name for kind, _ in _baselines(ctx) if not _takes(ctx, kind))
    ctx.note(
        'THIS RUN IS AFTER AN ACTUAL LOSS. It starts from an empty etcd and replaces the worker with its disks. What a '
        'claim on the worker holds past the newest copy its schedule took is lost. operations.md §3.7 keeps that, and '
        'every object, and comes first wherever a snapshot in the backup bucket restores'
    )
    ctx.note(
        f'nothing is compared with a baseline of {compared}, and no store with a last copy: there is none. What '
        "Let's Encrypt still issues is not read either: a set of names it has nothing left for holds step 9 up until "
        'the time its `Order` names'
    )
    if not _ask_the_word(ctx):
        _stand_down(ctx)
        return FAIL
    return PASS


#: What the operator reads where the boot volumes were not read once the instances had ended.
BOOT_VOLUMES_OWED = 'whether the loss left a boot volume behind, which was not read after it'


def _gone(ctx: Context) -> Verdict:
    """The loss read again where the state is about to record it, and each boot volume it left, which is the operator's to remove."""
    if (read := _all_ended(ctx)) is not PASS:
        return read
    recorded = _instance_entries(ctx.export())
    volumes = {
        str(volume): str(scope.displayed(each))
        for each in recorded
        if (volume := cast('dict[str, Any]', each.get('outputs') or {}).get('bootVolumeId'))
    }
    try:
        answered = _cloud(ctx, list(volumes)) if volumes else {}
    except Refused as exc:
        ctx.note(f'the boot volumes are not read, which holds nothing up: {exc}')
        answered = {}
    _owe(ctx, BOOT_VOLUMES_OWED, still=not recorded or len(answered) < len(recorded))
    for volume, words in answered.items():
        ctx.note(f'the boot volume of {volumes[volume]}, {volume}: {words[0]}')
        _owe(
            ctx,
            f'the boot volume {volume} of {volumes[volume]}, which the loss left, to be removed in the OCI console',
            still=words[0] not in GONE,
        )
    return PASS


# --------------------------------------------------------------------------
# Step 4: the state records the loss.
# --------------------------------------------------------------------------


def _backend_sets(ctx: Context) -> int | None:
    found = ctx.urns()
    if isinstance(found, NoReading):
        ctx.note(found.why)
        return None
    return sum(1 for urn in found if scope.BACKEND_SETS.search(urn))


def _refresh_loss(ctx: Context) -> Verdict:
    sets = _backend_sets(ctx)
    if not sets:
        ctx.note('no backend set is in state; nothing is run')
        return FAIL
    selected = _targets(ctx, scope.loss(sets), 'the loss')
    if selected is None:
        return FAIL
    targets = [f'--target={urn}' for urn in selected]
    return _verdict(ctx.pulumi(PHYSICAL, 'refresh', '--run-program', *targets, '--yes', mode=Mode.SHOWN).ok)


def _loss_recorded(ctx: Context) -> Verdict:
    found = ctx.urns()
    if isinstance(found, NoReading):
        ctx.note(found.why)
        return NO_READING
    stayed_behind = [urn for urn in found if scope.LEFT_STATE.search(urn)]
    kept = [urn for urn in found if scope.STAYED.search(urn)]
    sets = sum(1 for urn in found if scope.BACKEND_SETS.search(urn))
    expected = 1 + len(conventions.CLOUD_NODES) * sets
    if stayed_behind:
        ctx.note(
            'still in state, where the refresh drops it: '
            + ', '.join(stayed_behind)
            + '. An attachment that stays takes the fallback of declarative/physical.md §6.'
        )
    if len(kept) != expected:
        ctx.note(f'the reserved IP and the backends: {len(kept)} in state, not {expected}')
    export = ctx.export()
    if not export.ok or scope.resources(export.out) is None:
        ctx.note(f"the reserved IP's OCID is not read: {export.said}")
        return NO_READING
    if (vip := _one_each(ctx, export, PUBLIC_IP, [VIP])) is None:
        return FAIL
    # OCI's answer and not the state's `privateIpId`, which the provider
    # leaves as it was where OCI answers none.
    unassigned = _unassigned(_cloud(ctx, vip)[vip[0]])
    ctx.note(f'{VIP} reserved and unassigned: {unassigned}')
    return _verdict(not stayed_behind and len(kept) == expected and unassigned)


# --------------------------------------------------------------------------
# Steps 5 and 6: the rebuild, and `physical` converges.
# --------------------------------------------------------------------------


def _to_replace(ctx: Context) -> list[str] | None:
    """The worker's image and disks made before the loss; None, said, where the state is not read or is short of one.

    An `up` that failed after remaking some of them has protected those disks
    again, as the program declares them, and a replacement of one is refused.
    The image goes with the system disk, remade or not: the disk is made from
    the file the image's replacement fetches where the cache has lost it.
    """
    export = ctx.export()
    if not export.ok or (listed := scope.resources(export.out)) is None:
        ctx.note(f"`physical`'s state is not read: {export.said}")
        return None
    selected = _selected(ctx, scope.WORKER, scope.standing(listed), "the worker's image and disks")
    if selected is None:
        return None
    loss = dt.datetime.fromisoformat(cast('str', ctx.record.times(LOSS)[1]))
    older = scope.made_before(listed, selected, loss)
    with_disk = any(urn.endswith(f'::{scope.WORKER_DISK}') for urn in older)
    named = [urn for urn in selected if urn in older or (with_disk and urn.endswith(f'::{scope.WORKER_IMAGE}'))]
    if remade := [urn for urn in selected if urn not in named]:
        ctx.note(f'made since the loss, and not replaced again: {", ".join(remade)}')
    return named


#: How long the discovery service keeps a node's entry after its last renewal (operations.md §3.5, step 5).
ENTRY_LIFETIME = dt.timedelta(minutes=30)
#: How long a worker that no second peer stands beside may take to answer (operations.md §3.5, step 5).
ANSWERS_WITHIN = dt.timedelta(minutes=5)
#: The pause between two reads of a worker waited for, in seconds.
WORKER_PAUSE = 30.0
#: The minutes `talosctl` follows the old worker's reset for, inside the bound of a captured command.
RESET_MINUTES = 4


def _old_worker_leaves(ctx: Context) -> None:
    """Reset the old worker, dialed itself, which asks it to delete its discovery entry (operations.md §3.5, step 5).

    One that does not answer holds nothing up: `_worker_comes` waits its entry out.
    """
    worker = str(conventions.HOMELAB_NODE_IPV4)
    ctx.note(
        f'resetting the old worker at {worker}, and waiting until it stops its services: '
        f'{RESET_MINUTES} minutes at most'
    )
    left = ctx.talosctl(
        *('-e', worker, '-n', worker, 'reset', '--graceful=false', '--wipe-mode', 'system-disk'),
        *('--timeout', f'{RESET_MINUTES}m'),
    )
    ctx.note(
        'the old worker was reset, and so asked to delete its entry in the discovery service'
        if left.ok
        else f'the old worker did not say that it was reset, so its entry may stand until it expires: {left.said}'
    )


def _control_plane(ctx: Context) -> str | None:
    """The address of a control plane; None, said, where the state holds none.

    It is read off the instances: the stack's outputs are unknown after an
    `up` that failed.
    """
    for resource in scope.resources(ctx.export().out) or []:
        address = cast('dict[str, Any]', resource.get('outputs') or {}).get('privateIp')
        if resource.get('type') == INSTANCE and address:
            return str(address)
    ctx.note("no control plane to ask for its peers is read off `physical`'s state")
    return None


def _worker_peers(ctx: Context, control_plane: str) -> int | None:
    """How many KubeSpan peers labeled as the worker `control_plane` holds; None, said, where they are not read."""
    read = ctx.talosctl('-n', control_plane, 'get', 'kubespanpeerstatuses', '-o', 'json')
    if (documents := _documents(ctx, read, "a control plane's peers")) is None:
        return None
    return [readings.specification(each).get('label') for each in documents].count(conventions.HOMELAB_NODE)


def _worker_comes(ctx: Context, up: Completed) -> bool:
    """Whether `up` failed on a worker that was out of reach, and it answers within the wait of operations.md §3.5, step 5.

    Only peers that were read call the worker broken: a read that failed says
    nothing of a second one, and the wait goes on to its bound.
    """
    worker, label = str(conventions.HOMELAB_NODE_IPV4), conventions.HOMELAB_NODE
    if f'dial tcp {worker}:{conventions.MANAGEMENT_PORTS.talos}' not in up.out:
        return False
    begun = ctx.clock()
    ctx.note(
        f'the `up` did not reach the worker: waiting for {worker} to answer, until {begun + ENTRY_LIFETIME:%H:%M:%SZ} '
        "at most, while a control plane may hold the old worker's peer beside the new one's"
    )
    control_plane: str | None = None
    # Whether any read gave a count, and since when each count has found no second peer.
    counted, alone = False, None
    while not ctx.talosctl('-n', worker, 'version', '--short').ok:
        control_plane = control_plane or _control_plane(ctx)
        peers = _worker_peers(ctx, control_plane) if control_plane is not None else None
        at = ctx.clock()
        if peers is not None:
            counted = True
            alone = None if peers > 1 else alone or at
        if at - begun >= ENTRY_LIFETIME:
            ctx.note(f'no answer in {ENTRY_LIFETIME}, in which any entry of the old worker has expired')
            if not counted:
                ctx.note(f'the peers labeled {label} were not read, so whether that entry held the worker is not known')
            return False
        if peers is not None and alone is not None and at - alone >= ANSWERS_WITHIN:
            ctx.note(
                f"no answer, and for {ANSWERS_WITHIN} no second peer labeled {label}: the old worker's entry is not "
                "what holds it, and operations.md §3's steps 4 and 5 read what does"
            )
            return False
        ctx.note(f'no answer yet; peers labeled {label}: {"not read" if peers is None else peers}')
        ctx.pause(WORKER_PAUSE)
    ctx.note('the worker answers, and `up` goes on')
    return True


def _rebuild(ctx: Context) -> Verdict:
    # Read in this part, so that a resume reads it again: a restart of the host since step 0 can have taken the card.
    if (card := _card_bound(ctx)) is not PASS:
        return card
    up = _up_replacing(ctx)
    if isinstance(up, Completed) and not up.ok and _worker_comes(ctx, up):
        up = _up_replacing(ctx)
    if isinstance(up, Completed) and not up.ok:
        _say_domain_apart(ctx)
    return up if isinstance(up, Verdict) else _verdict(up.ok)


def _say_domain_apart(ctx: Context) -> None:
    """The way on, said, where one of `physical`'s state and the host has the worker's domain and the other has not, under which every later `up` fails (operations.md §3.2)."""
    export = ctx.export()
    if not export.ok or (listed := scope.resources(export.out)) is None:
        ctx.note(f"whether `physical`'s state holds the worker's domain is not read: {export.said}")
        return
    held = scope.held_domain(listed)
    # A read-only connection, since polkit is asked for any other, and a session over `ssh` has no agent to answer it.
    defined = _on_the_homelab_host(ctx, 'virsh', '-r', '-c', 'qemu:///system', 'list', '--all', '--uuid', '--name')
    if not defined.ok:
        ctx.note(readings.failed(defined, "the read of the homelab host's domains").why)
        return
    # The provider looks the domain of the state up by its UUID, and libvirt refuses to define another of the same name.
    names = {uuid: name for uuid, _, name in (line.partition(' ') for line in defined.out.splitlines())}
    on_host = scope.WORKER_DOMAIN in names.values()
    if held is not None and held.get('id') not in names:
        ctx.note(
            f"`physical`'s state holds the domain {scope.WORKER_DOMAIN} by the UUID {held.get('id')}, and the homelab host "
            'defines none of that UUID, so every `up` that replaces it fails at deleting it. Take it out of the state '
            f'with `mise x uv -- uv run ci-stack physical refresh --run-program --target {shlex.quote(str(held["urn"]))}`. '
            '`drill rebuild` then runs the step again, which makes the domain only where the host has kept its storage '
            'pools (operations.md §3.5, step 5)'
            + (
                '. The host defines another domain of that name, which that run fails on, naming its removal'
                if on_host
                else ''
            )
        )
    elif held is None and on_host:
        verdict, card = _card(ctx)
        why = ', and the error of the `up` says why the domain did not start' if verdict is PASS else ''
        ctx.note(
            f"the homelab host has the domain {scope.WORKER_DOMAIN} defined, and `physical`'s state does not hold it: "
            'the provider defines a domain, starts it, and records it only then. While it is defined, every `up` fails at '
            f'making another; {card}{why}. Once what kept the domain down is put right, remove the definition on the '
            f'host, which keeps the volumes: `sudo virsh -c qemu:///system undefine {scope.WORKER_DOMAIN}`. Where the domain '
            f'runs by then, as after a restart of the host, `sudo virsh -c qemu:///system destroy {scope.WORKER_DOMAIN}` '
            'goes first. `drill rebuild` then runs the step again (operations.md §3.2)'
        )


def _up_replacing(ctx: Context) -> Completed | Verdict:
    """The `up` over what is left to replace; the verdict instead where nothing was applied."""
    selected = _to_replace(ctx)
    if selected is None:
        return FAIL
    replace = [f'--replace={urn}' for urn in selected]
    planned = ctx.pulumi(PHYSICAL, 'preview', '--json', *replace, quiet=True)
    if not planned.ok:
        ctx.note(readings.failed(planned, 'the scope check').why)
        return NO_READING
    if (beyond := scope.outside_scope(planned.out)) is None:
        ctx.note('what the preview printed is not a plan: the scope check is no reading')
        return NO_READING
    ctx.note('\n'.join([str(len(beyond)), *beyond]))
    checks = cast('list[object]', ctx.record.fact(SCOPE_CHECKS) or [])
    ctx.record.keep_fact(SCOPE_CHECKS, [*checks, beyond])
    if beyond:
        ctx.note('the plan steps outside the scope: nothing is applied until it has been read')
        return FAIL
    if any(urn.endswith(f'::{scope.WORKER_DISK}') for urn in selected):
        _old_worker_leaves(ctx)
    return ctx.pulumi(PHYSICAL, 'up', '--diff', *replace, '--yes', mode=Mode.SHOWN)


def _client_outputs(ctx: Context) -> dict[str, tuple[Path, str]] | None:
    """Each client file by its output of `physical`, with what the output holds; None, said, where one is not read."""
    held: dict[str, tuple[Path, str]] = {}
    for name, path in (
        (conventions.PHYSICAL_OUTPUTS.kubeconfig, ctx.kubeconfig),
        (conventions.PHYSICAL_OUTPUTS.talosconfig, ctx.talosconfig),
    ):
        done = ctx.pulumi(PHYSICAL, 'stack', 'output', name, '--show-secrets', secret=True)
        if not done.ok or not done.out.strip():
            ctx.note(f'the {name} output was not read: {done.said}')
            return None
        held[name] = path, done.out
    return held


def _unknown(held: Mapping[str, tuple[Path, str]]) -> list[str]:
    """The outputs of `held` that hold Pulumi's unknown marker, which `stack output` prints as it prints a value."""
    return [name for name, (_, text) in held.items() if text.strip() == rpc.UNKNOWN]


def _clients(ctx: Context) -> Verdict:
    """The workstation's kubeconfig and talosconfig, written from the outputs of `physical` over whatever they held; neither where one is unknown."""
    if (held := _client_outputs(ctx)) is None:
        return FAIL
    if unknown := _unknown(held):
        ctx.note(
            f"neither client file is written: Pulumi's unknown marker stands in {' and '.join(unknown)}, which a run of "
            '`physical` with targets leaves there. `mise x uv -- uv run ci-stack physical up`, with no targets, writes '
            'the outputs, and `drill rebuild` then goes on'
        )
        return FAIL
    for path, text in held.values():
        ctx.note(f'wrote {workstation.write(path, text)}')
    return PASS


def _clients_after_a_loss(ctx: Context) -> Verdict:
    """The two files as `_clients` writes them, but one whose output is unknown left as it is: with the cluster lost, no `up` ahead of step 5 writes the output."""
    if (held := _client_outputs(ctx)) is None:
        return FAIL
    unknown = _unknown(held)
    for name, (path, text) in held.items():
        if name in unknown:
            left = (
                'is left as it is'
                if path.exists()
                else 'is not there, and stays so until step 5 has rebuilt the cluster'
            )
            ctx.note(f"{path} {left}: the {name} output holds Pulumi's unknown marker")
        else:
            ctx.note(f'wrote {workstation.write(path, text)}')
    return PASS


#: What a system disk holds beside EPHEMERAL, in GiB: the image's boot
#: partitions, for UEFI and for BIOS alike. Talos deletes the set the machine
#: does not boot from and makes STATE in the room it leaves, and EPHEMERAL
#: gets none of it.
BESIDE_EPHEMERAL_GIB = 4
#: How far EPHEMERAL may read from that, in bytes: what the alignment of the
#: partitions takes, and far less than two declared sizes are apart.
EPHEMERAL_SLACK = 256 << 20


def _ephemeral(ctx: Context) -> Verdict:
    worker = str(conventions.HOMELAB_NODE_IPV4)
    done = ctx.talosctl('-n', worker, 'get', 'volumestatus', 'EPHEMERAL', '-o', 'json')
    if (documents := _documents(ctx, done, "the worker's EPHEMERAL")) is None:
        return NO_READING
    sizes = [size for each in documents if isinstance(size := readings.specification(each).get('size'), int)]
    if len(sizes) != 1:
        ctx.note(f'EPHEMERAL: {len(sizes)} sizes read, not one')
        return NO_READING
    expected = (conventions.HOMELAB_DISK_GIB - BESIDE_EPHEMERAL_GIB) << 30
    ctx.note(f'EPHEMERAL: {sizes[0] / (1 << 30):.2f} GiB; {expected / (1 << 30):.0f} GiB expected')
    # For the reader of the transcript, beside the time of the domain's create above.
    up = ctx.talosctl('-n', worker, 'read', '/proc/uptime')
    ctx.note(f'the worker has been up for {up.out.split()[0]} s' if up.ok and up.out.split() else 'uptime not read')
    return _verdict(abs(sizes[0] - expected) <= EPHEMERAL_SLACK)


def _restart_recorder(ctx: Context) -> Verdict:
    """The peak recorder started anew, since it reads the control planes' addresses once, as it starts."""
    ctx.sitting.end()
    _start_recorder(ctx)
    return PASS


def _physical_converges(ctx: Context) -> Verdict:
    """`physical` read to plan no change, and the commit of `main` it was read at kept.

    What is previewed is the working copy, which holds that commit: one of
    its own on top is read with it, and is not in what the chain deploys.
    """
    commit = ctx.forge_main(ctx.checkout)
    # A preview and no `up`, which would apply an unexpected change ahead of refusing it.
    if _preview(ctx, PHYSICAL):
        ctx.record.keep_fact(READ_AT, commit)
        return PASS
    ctx.note(
        f'`physical` plans a change after the rebuild, at {commit[:12]}, which the preview above shows. Where it is the '
        'stack converging and touches nothing outside the scope, apply it with `mise x uv -- uv run ci-stack '
        'physical up`. Where a merge brought it, take that back on `main` until the run is over. `drill rebuild` then '
        'reads it again. Anything else is a diff nobody expected'
    )
    return FAIL


def _nothing_else_moved(ctx: Context) -> Verdict:
    protected, outside = _protected(ctx), _outside(ctx)
    kept = _compare(ctx, readings.PROTECTED, protected)
    digest = _compare(ctx, readings.OUTSIDE, outside)
    if isinstance(protected, NoReading) or isinstance(outside, NoReading):
        return NO_READING
    return _verdict(kept and digest)


# --------------------------------------------------------------------------
# Step 7: the readings that need no network plugin.
# --------------------------------------------------------------------------


def _talos_pin(ctx: Context) -> str:
    return versions.Versions(versions.read_versions(ctx.checkout / 'versions')).talos


def _all_nodes(ctx: Context) -> list[str] | None:
    addresses = ctx.node_addresses()
    if isinstance(addresses, NoReading):
        ctx.note(addresses.why)
        return None
    return [*addresses.values(), str(conventions.HOMELAB_NODE_IPV4)]


def _versions(ctx: Context) -> Verdict:
    nodes = _all_nodes(ctx)
    if nodes is None:
        return NO_READING
    pin = _talos_pin(ctx)
    answered = {node: ctx.talosctl('-n', node, 'version', '--short') for node in nodes}
    off = [node for node, done in answered.items() if not done.ok or pin not in done.out.partition('Server:')[2]]
    ctx.note(f'every node answers at {pin}' if not off else f'not at {pin}, or no answer: {", ".join(off)}')
    return _verdict(not off)


def _documents(ctx: Context, done: Completed, what: str) -> list[object] | None:
    """The resources a `talosctl -o json` printed; None, said, where it failed or printed something else."""
    if not done.ok:
        ctx.note(readings.failed(done, f'the read of {what}').why)
        return None
    try:
        return readings.json_stream(done.out)
    except ValueError:
        ctx.note(f'what the read of {what} printed is not JSON')
        return None


#: Interface address flags that disqualify a global IPv6 address as preferred
#: in a Talos `AddressStatus` spec (comma-separated flag names from
#: `nethelpers.AddressFlags`).
_UNPREFERRED_ADDRESS_FLAGS = frozenset({'deprecated', 'tentative', 'dadfailed'})
_LOW_64 = (1 << 64) - 1


def _address_flags(spec: Mapping[str, Any]) -> frozenset[str]:
    """The flag names a Talos `AddressStatus` spec carries, empty where none are present."""
    raw = spec.get('flags')
    if isinstance(raw, str):
        return frozenset(part.strip().lower() for part in raw.split(',') if part.strip())
    return frozenset()


def _eui64_gua(spec: Mapping[str, Any], delegated: ipaddress.IPv6Network, iid: int) -> ipaddress.IPv6Address | None:
    """The preferred global IPv6 address `spec` holds if it lies in `delegated` with interface identifier `iid`."""
    if spec.get('family') != 'inet6' or spec.get('scope') != 'global':
        return None
    if _address_flags(spec) & _UNPREFERRED_ADDRESS_FLAGS:
        return None
    raw = spec.get('address')
    if not isinstance(raw, str):
        return None
    try:
        ip = ipaddress.IPv6Interface(raw).ip
    except ValueError:
        return None
    if ip not in delegated or (int(ip) & _LOW_64) != iid:
        return None
    return ip


def _link(ctx: Context) -> Verdict:
    worker = str(conventions.HOMELAB_NODE_IPV4)
    done = ctx.talosctl('-n', worker, 'get', 'addresses', '-o', 'json')
    prefix_out = ctx.output(conventions.PHYSICAL_OUTPUTS.delegated_prefix)
    documents = _documents(ctx, done, "the worker's addresses")
    if documents is None:
        return NO_READING
    if not prefix_out.ok:
        ctx.note(f'the read of {conventions.PHYSICAL_OUTPUTS.delegated_prefix} failed: {prefix_out.said}')
        return NO_READING
    raw_prefix = prefix_out.out.strip()
    try:
        delegated = ipaddress.IPv6Network(raw_prefix, strict=True)
    except ValueError:
        ctx.note(f'{conventions.PHYSICAL_OUTPUTS.delegated_prefix} reads {raw_prefix!r}, not an IPv6 network')
        return NO_READING
    specs = [readings.specification(document) for document in documents]
    link_local = f'{conventions.HOMELAB_NODE_LINK_LOCAL}/64'
    forms = any(
        spec.get('family') == 'inet6' and spec.get('scope') == 'link' and spec.get('address') == link_local
        for spec in specs
    )
    iid = int(conventions.eui64_address(ipaddress.IPv6Network('::/64'), conventions.HOMELAB_NODE_MAC))
    matched = [ip for spec in specs if (ip := _eui64_gua(spec, delegated, iid)) is not None]
    holds = bool(matched)
    found = ', '.join(str(ip) for ip in matched) if matched else 'none'
    ctx.note(f'the worker forms {link_local}: {forms}; preferred EUI-64 GUA inside {delegated}: {found}')
    return _verdict(forms and holds)


def _samples(exposition: str) -> dict[str, float]:
    """Each series of a Prometheus exposition with no timestamp, by its name and labels; a line of anything else is not one."""
    found: dict[str, float] = {}
    for line in exposition.splitlines():
        fields = line.split()
        if len(fields) == 2 and not line.startswith('#'):
            try:
                found[fields[0]] = float(fields[1])
            except ValueError:
                continue
    return found


def _etcd(ctx: Context) -> Verdict:
    """Each control plane's share of WAL syncs within 8 ms and its count of `slow fdatasync` stalls, printed.

    The figures are a diagnostic (declarative/physical.md §6): whatever they
    read, the part passes once every control plane has given both. A control
    plane the label misses, or whose metrics or etcd log were not read, is no
    reading.
    """
    addresses = ctx.node_addresses()
    listed = ctx.kubectl('get', 'nodes', '-l', CONTROL_PLANE_LABEL, '-o', 'jsonpath={.items[*].metadata.name}')
    if isinstance(addresses, NoReading) or not listed.ok:
        return NO_READING
    names = listed.out.split()
    read = len(names) == len(conventions.CLOUD_NODES)
    if not read:
        ctx.note(f'not read: {len(names)} control planes labelled, {len(conventions.CLOUD_NODES)} declared')
    within_bucket = f'etcd_disk_wal_fsync_duration_seconds_bucket{{le="{FSYNC_BUCKET}"}}'
    for name in names:
        scraped = ctx.kubectl('get', '--raw', cluster.etcd_metrics(name))
        values = _samples(scraped.out) if scraped.ok else {}
        within, count = values.get(within_bucket), values.get('etcd_disk_wal_fsync_duration_seconds_count')
        if within is None or count is None:
            ctx.note(f'{name}: syncs within 8 ms not read')
        else:
            ctx.note(f'{name}: {within:.0f} of {count:.0f} syncs within 8 ms')
        log = ctx.talosctl('-n', addresses.get(name, name), 'logs', 'etcd')
        slow = log.out.count('slow fdatasync') if log.ok else None
        ctx.note(f'{name}: slow fdatasync {slow if slow is not None else "not read"}')
        read = read and within is not None and count is not None and slow is not None
    return PASS if read else NO_READING


def _fronts(ctx: Context) -> Verdict:
    authority = ctx.kubectl(
        'config', 'view', '--raw', '-o', 'jsonpath={.clusters[0].cluster.certificate-authority-data}'
    )
    v4 = ctx.output(conventions.PHYSICAL_OUTPUTS.cluster_endpoint)
    v6 = ctx.output(conventions.PHYSICAL_OUTPUTS.cluster_endpoint_v6)
    if not (authority.ok and v4.ok and v6.ok):
        return NO_READING
    _ = (ctx.checkout / CLUSTER_CA).write_bytes(base64.b64decode(authority.out.strip()))
    common = [
        'curl',
        '--noproxy',
        '*',
        '--connect-timeout',
        '10',
        '--max-time',
        '20',
        '-sS',
        '-o',
        '/dev/null',
        '-w',
        '%{http_code}',
    ]
    answers = [
        ctx.run([*common, '--cacert', str(ctx.checkout / CLUSTER_CA), f'https://{v4.out.strip()}:6443/version']),
        ctx.run([*common, '-k', f'https://[{v6.out.strip()}]:6443/version']),
    ]
    for done in answers:
        ctx.note(f'{done.argv[-1]}: {done.out.strip() or "000"} exit {done.exit} {done.err.strip()}')
    return _verdict(all(done.ok and done.out.strip() == '401' for done in answers))


def _volume_ids(ctx: Context) -> Verdict:
    ok = True
    for volume in readings.volumes():
        kind = readings.ids_kind(volume)
        rebuilt, kept = _ids(ctx, volume), baseline(ctx, kind)
        ctx.record.keep_fact(f'{kind.name} rebuilt', kind.keep(rebuilt))
        if isinstance(kept, NotTaken):
            _not_judged(ctx, f'{kind.name} against its baseline', kept.why)
            passes = readings.ids_alone(rebuilt)
        else:
            passes = readings.ids_pass(kept, rebuilt)
        ctx.note(f'baseline  {kind.shown(kept)}')
        ctx.note(f'rebuilt   {kind.shown(rebuilt)}')
        ctx.note(f'ids {volume} {"pass" if passes else "fail"}')
        ok = ok and passes
    return _verdict(ok)


def _node_label(ctx: Context) -> Verdict:
    ok = True
    for volume, entry in conventions.NODE_VOLUMES.items():
        done = ctx.kubectl('get', 'node', entry.attached_node, '-o', 'json')
        parsed = _json(ctx, done, f'the node {entry.attached_node}')
        node = cast('dict[str, Any]', parsed) if isinstance(parsed, dict) else {}
        labels = cast('dict[str, str]', cast('dict[str, Any]', node.get('metadata') or {}).get('labels') or {})
        held = labels.get(conventions.NODE_VOLUME_LABEL)
        ctx.note(f'{entry.attached_node}: {conventions.NODE_VOLUME_LABEL}={held}')
        ok = ok and held == volume
    return _verdict(ok)


# --------------------------------------------------------------------------
# Step 8: the sealing keys, then `k8s-base` and `apps` from empty, by a dispatched chain.
# --------------------------------------------------------------------------


def _restore_key(ctx: Context) -> Verdict:
    if (keys := ctx.sitting.keys) is None:
        ctx.note('the sealing key is not open in this run; `drill rebuild` has it as it starts')
        return NO_READING
    ctx.note(f'`{" ".join(RESTORE)}`, over the generations opened with the kit')
    restored = ctx.sitting.restore(keys)
    ctx.note(f'generations written: {list(restored.write)}; keys retired: {list(restored.retire)}')
    return PASS


# The carry of the legacy sealing keys is a layer that goes with the legacy
# cluster. It is everything from here to `_carry`, the part `carry`, each call
# of `_legacy_at_the_opening`, `Context.sealing_cluster` with the `legacy_*`
# members beside it, `Sitting.legacy`, and `--legacy-context`. It is removed
# once no value on `main` opens under a legacy key alone: when the decommission
# has sealed every ported one again under the escrowed key (cluster/migration.md
# §4 item 4).

#: The names of the legacy keys the last carry left in the cluster; none where no legacy cluster was named.
CARRIED = 'legacy keys carried'


def _say_left_closed(ctx: Context) -> None:
    """The values a rebuild that carries no legacy key leaves closed, read off `main` with no cluster asked.

    It stops no run: stack files that do not read are said to be so, in place of the list.
    """
    try:
        ported = {f'{it.name} ({it.stack})' for it in sealing.ported(sealing.committed_ciphertexts(ctx.checkout))}
    except Exception as exc:  # noqa: BLE001 -- the list is advice, and a file that does not read in any way costs the list alone
        ctx.note(
            'NO LEGACY SEALING KEY IS CARRIED, since no legacy cluster is named. Which values on `main` that leaves '
            f'closed is not read ({type(exc).__name__}: {exc})'
        )
        return
    if not ported:
        ctx.note('no legacy cluster is named, and `main` holds no value ported from one: no legacy key is carried')
        return
    ctx.note(
        'NO LEGACY SEALING KEY IS CARRIED, since no legacy cluster is named. The rebuilt cluster opens none of the '
        f'values ported from one, and an application that reads one does not start: {", ".join(sorted(ported))}. Where '
        'the legacy cluster still answers, `--legacy-context <context>` carries its keys: give it to every run until step '
        f'{KEYS} has carried them, or run `drill rebuild {KEYS}` with it afterward. Where it is gone, credentials.md '
        '§2.2 says how each value is had again'
    )


def _legacy_at_the_opening(ctx: Context) -> None:
    """Ahead of anything that stops: the named legacy cluster answering, or what stays closed where none is named.

    A run that names one only once the carry has passed with none named is
    told that the step has to run again for it.
    """
    legacy = ctx.sitting.legacy
    if 'carry' in ctx.record.passed_parts(KEYS):
        if legacy is not None and ctx.record.fact(CARRIED) == []:
            ctx.note(
                f'the carry of step {KEYS} passed with no legacy cluster named, and this run makes none: `drill '
                f'rebuild {KEYS} --legacy-context {legacy}` carries the keys'
            )
        return
    if legacy is None:
        _say_left_closed(ctx)
    elif KEYS in ctx.sitting.ahead:
        ctx.note(f'the legacy cluster answers, and holds {len(ctx.legacy_cluster(legacy).keys())} sealing key(s)')


def _carry(ctx: Context) -> Verdict:
    """Each legacy sealing key that starts before generation 1 does, written into the cluster (cluster/migration.md §1 item 5)."""
    if (context := ctx.sitting.legacy) is None:
        _say_left_closed(ctx)
        ctx.record.keep_fact(CARRIED, [])
        return PASS
    legacy, cluster = ctx.legacy_cluster(context).keys(), ctx.sealing_cluster(ctx.kubeconfig)
    present = cluster.keys()
    held = {key.name: key for key in present}
    if (first := held.get(sealing.key_secret_name(1))) is None:
        ctx.note('generation 1 of the sealing key is not in the cluster, so no legacy key is held to its start')
        return NO_READING
    starts = {key: sealing.not_before(key.certificate) for key in legacy if key.state == sealing.ACTIVE}
    early = [key for key, start in starts.items() if start < sealing.not_before(first.certificate)]
    missing = [key for key in early if key.name not in held]
    for key in missing:
        cluster.write(key.name, ctx.legacy_key(context, key))
    for key, start in starts.items():
        ctx.note(f'{"carried" if key in early else "left"} {record.stamp(start)} {key.name}')
    if missing and cluster.controller_runs():
        cluster.restart_controller()
    if not early:
        ctx.note(
            f'no sealing key of the context {context} starts before generation 1. Either the context names another '
            'cluster than the legacy one, the rebuilt one among them: `--legacy-context` names the right one; or the '
            'legacy cluster holds no key any more: a run without `--legacy-context` carries none'
        )
        return FAIL
    ctx.record.keep_fact(CARRIED, sorted(key.name for key in early))
    return PASS


#: What `pulumi` prints as it takes a ^C, whether it then ends as `preview canceled` or as `update canceled`; its exit
#: is that of a run that failed. One that comes before it takes the signal over kills it, with nothing printed.
INTERRUPTED = '^C received'


def _refresh_cluster_stacks(ctx: Context) -> Verdict:
    # Both are refreshed, so that one that fails does not hide the other's failure.
    refreshed = [_refreshed(ctx, stack) for stack in (K8S_BASE, APPS)]
    return _verdict(all(refreshed))


def _refreshed(ctx: Context, stack: str) -> bool:
    """`stack`'s state refreshed off the cluster, which its program opens with the kubeconfig copy on `main`.

    The program can fail over a cluster this empty. With no preview ahead of
    it, it has recorded that copy where it came as far as its provider, and
    the refresh without it then opens the cluster with the recorded one.
    """
    if _refresh(ctx, stack, '--run-program', '--skip-preview'):
        return True
    ctx.note(
        f'the refresh of {stack} failed with its program run, and is made again without it. The chain runs the same '
        'program next, and may fail as well'
    )
    return _refresh(ctx, stack)


def _refresh(ctx: Context, stack: str, *options: str) -> bool:
    """One refresh of `stack`, and whether it passed; a ^C it took is the step's as well, since the next would drop what it was stopped from dropping."""
    ran = ctx.pulumi(stack, 'refresh', *options, '--yes', mode=Mode.SHOWN)
    if ran.exit < 0 or INTERRUPTED in ran.out:
        raise KeyboardInterrupt
    return ran.ok


def _listed(ctx: Context) -> list[chain.Run] | None:
    done = ctx.run(chain.LISTING)
    if not isinstance(parsed := _json(ctx, done, "deploy.yml's dispatched runs"), list):
        return None
    try:
        return chain.runs(cast('list[object]', parsed))
    except (KeyError, TypeError, ValueError):
        ctx.note("what the list of deploy.yml's dispatched runs printed is not a list of runs")
        return None


#: The databases the chain was dispatched for since the operator last spoke:
#: each explains no further run (`chain.held`). It is in the record because a
#: step run again by another process goes on with the same run, and is no word.
DISPATCHED_FOR = 'dispatched for'


def _run_workflow(ctx: Context, databases: Sequence[Ref] = ()) -> Verdict:
    """Dispatch `deploy.yml`, and keep the runs listed before it, which is what tells the new one, and the `databases` it is dispatched for."""
    before = _listed(ctx)
    if before is None:
        return NO_READING
    if not ctx.gh('workflow', 'run', chain.WORKFLOW, '--repo', chain.REPOSITORY, '--ref', 'main').ok:
        return FAIL
    # First, so that a stop between the two leaves the old run to be read as one dispatched for already.
    ctx.record.keep_fact(DISPATCHED_FOR, sorted({stores.key(it) for it in databases}))
    ctx.record.keep_fact('dispatched before', [run.id for run in before])
    return PASS


def _still_where_physical_was_read(ctx: Context) -> bool:
    """Whether the forge's `main` is the commit `physical` was read at; False, said, where it is not read."""
    try:
        return ctx.forge_main(ctx.checkout) == ctx.record.fact(READ_AT)
    except manual_run.CheckRefused as exc:
        ctx.note(f'refused: {exc}')
        return False


def _dispatch(ctx: Context) -> Verdict:
    """The chain dispatched over the commit `physical` was read at, read again where `main` has moved since.

    A merge starts a run of the chain of its own only once the workflows are
    enabled, so `main` is held to that commit behind the enabling: the
    dispatched run would deploy one that landed ahead of it with nobody having
    read it.
    """
    # A dispatch starts step 9 over, on the run it creates.
    ctx.record.forget(STEP_9)
    if (commit := ctx.forge_main(ctx.checkout)) != ctx.record.fact(READ_AT):
        ctx.note(f'`physical` has not been read at {commit[:12]}, where `main` is now, and is read again')
        if (read := _physical_converges(ctx)) is not PASS:
            return read
    if _enable(ctx):
        return FAIL
    if not _still_where_physical_was_read(ctx):
        again = 'disabled again' if _disable(ctx) is PASS else 'not all disabled again'
        ctx.note(
            f'`main` is not read to be where `physical` was: the drill dispatches nothing, and the workflows are {again}. '
            'A merge that landed once they were enabled has a run of its own, which that does not end: `mise x -- gh run '
            f'list --repo {chain.REPOSITORY} --workflow {chain.WORKFLOW} --event push` shows it. Once there is none, or '
            'it has ended, `drill rebuild` goes on from here'
        )
        return FAIL
    return _run_workflow(ctx)


# --------------------------------------------------------------------------
# Step 9: the controller serves the escrowed key, and the chain converges.
# --------------------------------------------------------------------------


#: How often the forge's list is read for a run just dispatched, and how far apart in seconds.
LIST_READS, LIST_PAUSE = 12, 10.0


def _named(ctx: Context) -> chain.Run | Verdict:
    """The run the last dispatch created, kept as `dispatched` once listed; the verdict where the list never held it."""
    before = cast('list[int]', ctx.record.fact('dispatched before') or [])
    kept = record.as_mapping(ctx.record.fact('dispatched'))
    if kept and kept['id'] not in before:
        return chain.Run(id=cast('int', kept['id']), url=str(kept['url']))
    ctx.note(f'waiting for the dispatched run to be listed, {LIST_READS * LIST_PAUSE:g} seconds at most')
    for read in range(LIST_READS):
        if read:
            ctx.pause(LIST_PAUSE)
        if (after := _listed(ctx)) is None:
            return NO_READING
        try:
            run = chain.created(before, after)
        except chain.Ambiguous as exc:
            ctx.note(str(exc))
            return FAIL
        if run is not None:
            ctx.record.keep_fact('dispatched', {'id': run.id, 'url': run.url})
            ctx.note(f'the dispatched run: {run.url}')
            return run
    ctx.note('the dispatch has created no run yet; `drill rebuild` reads it again')
    return NO_READING


def _dispatched(ctx: Context) -> Verdict:
    named = _named(ctx)
    return PASS if isinstance(named, chain.Run) else named


def _controller(ctx: Context) -> Verdict:
    deployment = f'deployment/{conventions.SEALING_CONTROLLER}'
    ctx.note(f'waiting for {deployment} in {conventions.SEALING_NAMESPACE} to be created, then Available')
    waited = (
        ctx.kubectl(
            '-n', conventions.SEALING_NAMESPACE, 'wait', deployment, '--for=create', '--timeout=1h', mode=Mode.SHOWN
        ).ok
        and ctx.kubectl(
            '-n',
            conventions.SEALING_NAMESPACE,
            'wait',
            deployment,
            '--for=condition=Available',
            '--timeout=15m',
            mode=Mode.SHOWN,
        ).ok
    )
    if not waited:
        url = record.as_mapping(ctx.record.fact('dispatched')).get('url')
        ctx.note(f'a bound elapsed: read the run {url} for where the chain stands')
    return _verdict(waited)


#: The annotation the scheduler writes on an unbound claim, naming the node it chose for the claim's pod.
SELECTED_NODE = 'volume.kubernetes.io/selected-node'


def _dispatched_for(ctx: Context) -> list[Ref]:
    return [stores.named(DATABASE, it) for it in cast('list[str]', ctx.record.fact(DISPATCHED_FOR) or [])]


def _held(ctx: Context, run: chain.Run, view: dict[str, Any]) -> chain.Held | Verdict:
    """What `run`'s failed `up-apps` waited for, each claim restoring itself and each database recovering; FAIL, said, for any other cause."""
    log = ctx.gh('run', 'view', str(run.id), '--repo', chain.REPOSITORY, '--log-failed', quiet=True)
    state = ctx.pulumi(APPS, 'stack', 'export', quiet=True)
    listing = ctx.kubectl('get', 'persistentvolumeclaims', '-A', '-o', 'json', quiet=True)
    resources = scope.resources(state.out)
    claims = _items(ctx, listing, 'the claims')
    if not (log.ok and state.ok) or resources is None or claims is None:
        ctx.note(f'what {chain.APPS_JOB} failed on is not read; `drill rebuild` reads it again')
        return NO_READING
    kubectl = ctx.cluster()
    try:
        live, owners = kubectl.read(), kubectl.secret_owners()
    except Refused as exc:
        ctx.note(f'what {chain.APPS_JOB} waited for is not read: {exc}; `drill rebuild` reads it again')
        return NO_READING
    restoring = {
        chain.Claim(str(claim['metadata']['namespace']), _name(claim))
        for claim in claims
        if cast('dict[str, Any]', claim['spec'].get('dataSourceRef') or {}).get('kind') == 'ReplicationDestination'
        # The restore runs on the node the scheduler chose for the pod: a claim
        # that names none waits for a pod that is refused or not placed.
        and cast('dict[str, Any]', claim['metadata'].get('annotations') or {}).get(SELECTED_NODE)
    }
    try:
        held = chain.held(
            log.out, resources, live, owners, since=chain.started(view, chain.APPS_JOB), spent=_dispatched_for(ctx)
        )
    except chain.AnotherCause as exc:
        ctx.note(f'{chain.APPS_JOB}: {exc}')
        return FAIL
    if strangers := [str(claim) for claim in held.claims if claim not in restoring]:
        ctx.note(
            f'{chain.APPS_JOB} waited for a claim that is not restoring: {", ".join(strangers)}. It has no restore to '
            'wait for, or no pod of it is placed (operations.md §12.2)'
        )
        return FAIL
    if not held.claims and not held.coming:
        ctx.note(f'{chain.APPS_JOB} waited for databases alone, and each answers by now')
    return held


#: The wait for the claims a run failed on, and the one for its databases: an
#: hour each, in turns, each turn `kubectl`'s own `--timeout`.
BOUND_TURNS, BOUND_TURN = 30, '2m'


def _bound(ctx: Context, claims: Sequence[chain.Claim]) -> Verdict:
    """Wait for each of `claims` to be bound, the end of its restore; FAIL where one's last mover failed.

    After each turn that ends with a claim unbound, the destination of every
    one still waited for is read. A mover that has not been scheduled yet is
    no failure (operations.md §12.2).
    """
    waiting = list(claims)
    ctx.note(
        f'waiting an hour at most for {", ".join(map(str, waiting))} to be Bound: a restore takes as long as its copy '
        'is large, and operations.md §12.2, "A claim that restores itself", reads where each stands'
    )
    for _ in range(BOUND_TURNS):
        claim = waiting[0]
        waited = ctx.kubectl(
            *('-n', claim.namespace, 'wait', f'pvc/{claim.name}', '--for=jsonpath={.status.phase}=Bound'),
            f'--timeout={BOUND_TURN}',
        )
        if waited.ok:
            ctx.note(f'{claim} is bound')
            _ = waiting.pop(0)
            if not waiting:
                return PASS
            continue
        if 'timed out' not in waited.err:
            ctx.note(readings.failed(waited, f'the wait for {claim}').why)
            return NO_READING
        for each in waiting:
            read = ctx.kubectl('-n', each.namespace, 'get', 'replicationdestination', each.name, '-o', 'json')
            if not isinstance(parsed := _json(ctx, read, f'the destination of {each}'), dict):
                return NO_READING
            status = cast('dict[str, Any]', cast('dict[str, Any]', parsed).get('status') or {})
            mover = cast('dict[str, Any]', status.get('latestMoverStatus') or {})
            if mover.get('result') == 'Failed':
                ctx.note(
                    f'the last mover of {each} failed, and operations.md §12.2 says what its log means. Run '
                    f'`drill rebuild` again once the claim is Bound. Its log:\n{mover.get("logs")}'
                )
                return FAIL
    ctx.note(
        f'{", ".join(map(str, waiting))} did not bind in the hour: operations.md §12.2 reads whether the restore is '
        'long or stuck, and `drill rebuild` waits again'
    )
    return NO_READING


def _recovered(ctx: Context, databases: Sequence[Ref]) -> Verdict:
    """Wait for each of `databases` to answer, the end of its recovery; FAIL where the recovery of one gave up.

    After each turn that ends with a database not answering, every one still
    waited for is read.
    """
    waiting = list(databases)
    ctx.note(
        f'waiting an hour at most for {", ".join(map(str, waiting))} to answer: a recovery takes as long as its base '
        'backup and the WAL after it are large'
    )
    kubectl = ctx.cluster()
    for _ in range(BOUND_TURNS):
        database = waiting[0]
        waited = ctx.kubectl(
            *('-n', database.namespace, 'wait', f'{KINDS[DATABASE]}/{database.name}', '--for=condition=Ready'),
            f'--timeout={BOUND_TURN}',
        )
        if waited.ok:
            ctx.note(f'{database} answers')
            _ = waiting.pop(0)
            if not waiting:
                return PASS
            continue
        if 'timed out' not in waited.err:
            ctx.note(readings.failed(waited, f'the wait for {database}').why)
            return NO_READING
        try:
            live = kubectl.read()
        except Refused as exc:
            ctx.note(f'how the recoveries stand is not read: {exc}')
            return NO_READING
        if any(not live.ready(it) and live.gave_up(it) for it in waiting):
            _say_recoveries(ctx)
            ctx.note('Once that Job is deleted, `drill rebuild` waits for the recovery that follows it')
            return FAIL
    ctx.note(
        f'{", ".join(map(str, waiting))} did not answer in the hour: operations.md §3.8 reads whether a recovery is '
        'long or stuck, and `drill rebuild` waits again'
    )
    return NO_READING


def _awaited(ctx: Context, held: chain.Held) -> Verdict:
    """Wait for all that `held` names: the claims, then the databases."""
    ended = _bound(ctx, held.claims) if held.claims else PASS
    return _recovered(ctx, held.coming) if ended is PASS and held.coming else ended


#: The operator's answer once the cause of a failure is gone.
AGAIN = 'again'


def _say_recoveries(ctx: Context) -> None:
    """Each database whose recovery gave up, with the last of its log and what has it tried again."""
    cluster = ctx.cluster()
    try:
        held = cluster.read()
        for database in stores.archived(held):
            if not held.ready(database) and (job := held.gave_up(database)) is not None:
                ctx.note(
                    f'the recovery of {stores.key(database)} gave up, and nothing tries it again by itself. Put right '
                    f'what its log names, then `kubectl -n {job.namespace} delete job {job.name}`. The last of its '
                    f'log:\n{cluster.log(job)}'
                )
    except Refused as exc:
        ctx.note(f'how the recoveries stand is not read: {exc}')


def _chain(ctx: Context) -> Verdict:
    """The dispatched chain to its end, dispatched again after a run that did not converge.

    Where all that failed waited for a claim still restoring or a database
    still recovering, the further run comes by itself once each claim is bound
    and each database answers. A claim that is bound and a database the chain
    was dispatched for explain no later run, so those runs end with them.
    After any other failure it comes on the operator's word. Each turn starts
    by naming the run the last dispatch created, so a step resumed here goes on
    with that one.
    """
    while True:
        run = _named(ctx)
        if not isinstance(run, chain.Run):
            return run
        _ = ctx.gh('run', 'watch', str(run.id), '--repo', chain.REPOSITORY, '--exit-status', mode=Mode.ATTACHED)
        viewed = ctx.gh('run', 'view', str(run.id), '--repo', chain.REPOSITORY, '--json', 'attempt,conclusion,jobs')
        if not isinstance(parsed := _json(ctx, viewed, run.url), dict):
            return NO_READING
        view = cast('dict[str, Any]', parsed)
        failing = chain.unconverged(view)
        if not failing:
            ctx.note(f'{run.url}: {" and ".join(chain.APPLYING_JOBS)} converged in one run')
            return PASS
        ctx.note(f'{run.url}: {"; ".join(f"{job} {ended}" for job, ended in failing.items())}')
        dispatched_for: list[Ref] = []
        held = _held(ctx, run, view) if failing == {chain.APPS_JOB: 'failure'} else FAIL
        if held is FAIL:
            _say_recoveries(ctx)
            if ctx.answer(f'Once the cause is gone, type `{AGAIN}` to dispatch the chain again:') != AGAIN:
                return FAIL
        elif isinstance(held, Verdict):
            return held
        elif (ended := _awaited(ctx, held)) is not PASS:
            return ended
        else:
            dispatched_for = [*_dispatched_for(ctx), *held.databases]
        if (again := _run_workflow(ctx, dispatched_for)) is not PASS:
            return again


def _make_again(ctx: Context) -> Verdict:
    """`make-again` to an end with nothing left: every claim and database stands, and each is whole, kept or accepted.

    It runs with `--rebuilt` each time, so that a claim that came back empty is
    left also where a copy was taken of it since. An answer that is not taken
    is asked for again, without another run. It is given the acceptances of
    claims that `_accept` would take now, since it refuses one of a claim that
    is no longer declared with a backup, and prints each it is given again.
    """
    while True:
        live = ctx.cluster().read()
        told = [
            word
            for flag, (fact, _) in TOLD.items()
            for store, value in sorted(_recorded(ctx, fact).items())
            if fact == KEPT or (store in _standing(ctx, fact, live) and _taken_by(live, store) == flag)
            for word in (flag, f'{store}@{value}')
        ]
        command = ['make-again', '--rebuilt', *told]
        if ctx.run(command, mode=Mode.SHOWN).ok:
            return PASS
        question = (
            'make-again left something, above. Each of these has it run again:\n'
            f'  `{AGAIN}`, once what it names is done\n'
            '  the arguments that it printed to keep a database or to accept a claim, or that whole command: '
            '`--keep …`, `--accept-empty …`, `--accept-unread …`\n'
            f'An apply it has to make asks for a terminal: run `mise x uv -- uv run {" ".join(command)}` in one, and '
            f'type `{AGAIN}` here. An empty line stops the step:'
        )
        while got := (ctx.answer(question) or '').replace('`', '').strip():
            if got == AGAIN or _told(ctx, got):
                break
        else:
            return FAIL


def _told(ctx: Context, got: str) -> bool:
    """Whether the record now holds what `got` says of what was left; none of it does, said, where a part is not taken."""
    words = got.split()
    # Of a whole command, its arguments; `--rebuilt` is on every run here.
    if 'make-again' in words:
        words = words[words.index('make-again') + 1 :]
    arguments = [it for it in words if it != '--rebuilt']
    taken: list[tuple[str, dict[str, str]]] = []
    for flag, value in itertools.zip_longest(arguments[::2], arguments[1::2], fillvalue=''):
        if flag not in TOLD:
            ctx.note(f'not taken: `{got}`. Type `{AGAIN}`, or the arguments as make-again printed them')
            return False
        fact, read = TOLD[flag]
        if not (named := read(ctx, value)):
            return False
        taken.append((fact, named))
    for fact, named in taken:
        ctx.record.keep_fact(fact, {**_recorded(ctx, fact), **named})
    return True


def _recorded(ctx: Context, fact: str) -> dict[str, str]:
    """What the operator told `make-again` under `fact`, one of `TOLD`'s."""
    return cast('dict[str, str]', ctx.record.fact(fact) or {})


def _keep(ctx: Context, value: str) -> dict[str, str]:
    """The database `value` names, by the timeline it is kept on; none, said, where `make-again` would refuse it."""
    try:
        database, timeline = make_again.kept(value)
    except argparse.ArgumentTypeError as exc:
        ctx.note(f'not taken: {exc}. Type the argument as make-again printed it')
        return {}
    try:
        held = stores.archived(ctx.cluster().read())
    except Refused as exc:
        ctx.note(f'not taken: whether {database} is there is not read: {exc}. Type the same once the cluster answers')
        return {}
    if database not in held:
        ctx.note(f'not taken: {database} is not in the cluster. Type the argument as make-again printed it')
        return {}
    return {stores.key(database): timeline}


def _accept(ctx: Context, value: str, *, flag: str) -> dict[str, str]:
    """The claim `value` names, by the uid of the making it is accepted for; none, said, where the claim that stands is not of it, or `flag` is not for what its restore says."""
    try:
        claim, uid = make_again.accepted(value)
    except argparse.ArgumentTypeError as exc:
        ctx.note(f'not taken: {exc}. Type the argument as make-again printed it')
        return {}
    store = stores.key(claim)
    try:
        live = ctx.cluster().read()
    except Refused as exc:
        ctx.note(f'not taken: whether {store} has this uid is not read: {exc}. Type the same once the cluster answers')
        return {}
    if live.get(claim, 'metadata', 'uid') != uid:
        ctx.note(
            f'not taken: no claim {store} stands with the uid {uid}. Where it was made again since, type `{AGAIN}`, '
            'which judges the new one. Else type the argument as make-again printed it'
        )
        return {}
    if flag != (takes := _taken_by(live, store)):
        ctx.note(
            f'not taken: `{flag}` is not for what the restore of {store} says. '
            + (
                f'make-again printed `{takes}` for it: read what stands there, and type that'
                if takes
                else f'Nothing of it is to be accepted: type `{AGAIN}`'
            )
        )
        return {}
    return {store: uid}


def _taken_by(live: Live, claim: str) -> str | None:
    """The flag that accepts `claim` as its restore's log has it; None where that names the copy it restored, or there is no restore."""
    restore = stores.named(DESTINATION, claim)
    log = str(live.get(restore, 'status', 'latestMoverStatus', 'logs') or '')
    if restore not in live.objects or RESTORING.search(log):
        return None
    return '--accept-empty' if NO_COPY in log else '--accept-unread'


#: What the operator tells `make-again` of a store it left, by its flag: the fact that holds it, each store's name to the
#: value behind the `@`, and what reads one that is typed.
TOLD: Mapping[str, tuple[str, Callable[[Context, str], dict[str, str]]]] = {
    '--keep': (KEPT, _keep),
    '--accept-empty': (ACCEPTED_EMPTY, partial(_accept, flag='--accept-empty')),
    '--accept-unread': (ACCEPTED_UNREAD, partial(_accept, flag='--accept-unread')),
}


def _standing(ctx: Context, fact: str, live: Live) -> dict[str, str]:
    """The claims accepted under `fact` that stand as the making they were accepted for, each by its uid."""
    return {
        it: uid
        for it, uid in _recorded(ctx, fact).items()
        if live.get(stores.named(CLAIM, it), 'metadata', 'uid') == uid
    }


def _true(node: dict[str, Any], kind: str) -> bool:
    """Whether `node` reports the condition `kind` true."""
    conditions: object = cast('dict[str, Any]', node.get('status') or {}).get('conditions') or []
    return any(
        each.get('type') == kind and each.get('status') == 'True' for each in cast('list[dict[str, Any]]', conditions)
    )


def _no_disk_pressure(ctx: Context, nodes: Sequence[dict[str, Any]]) -> bool:
    pressed = [_name(node) for node in nodes if _true(node, 'DiskPressure')]
    ctx.note(f'DiskPressure: {", ".join(pressed) or "no node"}')
    return not pressed


def _gate(ctx: Context) -> Verdict:
    if (nodes := _items(ctx, ctx.kubectl('get', 'nodes', '-o', 'json'), 'the nodes')) is None:
        return NO_READING
    ready = [_name(node) for node in nodes if _true(node, 'Ready')]
    every = len(ready) == len(nodes) == len(conventions.ALL_NODES)
    pressure = _no_disk_pressure(ctx, nodes)
    proxy = ctx.kubectl('-n', 'kube-system', 'get', 'daemonset', 'kube-proxy')
    no_proxy = not proxy.ok and 'NotFound' in proxy.err
    ctx.note(f'every node Ready: {every}; no kube-proxy DaemonSet: {no_proxy}')
    ctx.note(f"the homelab host's available memory, with the worker running: {_host_memory(ctx)}")
    return _verdict(every and pressure and no_proxy)


def _host_memory(ctx: Context) -> str:
    """`MemAvailable` on the homelab host."""
    printed = _on_the_homelab_host(ctx, 'cat', '/proc/meminfo').out
    found = re.search(r'^MemAvailable:\s+(\d+) kB$', printed, re.M)
    return f'{int(found[1]) / (1 << 20):.1f} GiB' if found else 'not read from here'


#: How long something that is waited for may come no nearer. All that shows no progress is shorter: a store's pod placed
#: and its images pulled, the five minutes at most before the kubelet starts a failed container again, the last files of
#: a restore synced to the disk and the store opened on them, and the minute at most between two tries of vmagent's.
STANDS_STILL = dt.timedelta(minutes=30)
#: The pause between two looks at it, in seconds, and how many looks go by from one line that says how far it is to the next.
LOOK_PAUSE, LOOKS_A_LINE = 60.0, 15


class Progress(Protocol):
    """How far something that is waited for has come."""

    def beyond(self, furthest: Self | None) -> bool: ...


@dataclass(frozen=True)
class Look[P: Progress]:
    """What a look at something that is not so yet finds."""

    said: str
    at: P | None = None
    """How far it is, or None where nothing says."""


def _becomes_so[P: Progress](ctx: Context, what: str, look: Callable[[], Look[P] | None], *, why: str) -> bool:
    """Whether `what` becomes so, waited for however long it takes, until it has come no nearer for `STANDS_STILL`.

    `look` gives None once it is so. Where the look that ends the wait is
    refused, so is this: it may have come nearer all the while. `why` names
    where it is read why one stands still.
    """
    furthest, moved = None, ctx.clock()
    looks = 0
    while True:
        try:
            seen, refused = look(), None
        except Refused as exc:
            seen, refused = Look[P](str(exc)), exc
        if seen is None:
            ctx.note(what)
            return True
        if seen.at is not None and seen.at.beyond(furthest):
            furthest, moved = seen.at, ctx.clock()
        if ctx.clock() - moved >= STANDS_STILL:
            if refused is not None:
                raise Refused(f'whether {what} is not read: {refused}; `drill rebuild` waits again') from refused
            ctx.note(
                f'waited until {what}, which came no nearer in {STANDS_STILL}: {seen.said}. {why}, and `drill rebuild` '
                'waits again'
            )
            return False
        if looks % LOOKS_A_LINE == 0:
            ctx.note(f'waiting until {what}, as long as that comes nearer: {seen.said}')
        looks += 1
        ctx.pause(LOOK_PAUSE)


def _stores(ctx: Context) -> Verdict:
    # Each is waited for, so that one that stands still does not hide how the other fares.
    out_of_init = [_starts(ctx, store) for store in schedule.METRICS_BACKUPS]
    return _verdict(all(out_of_init))


def _starts(ctx: Context, store: str) -> bool:
    """Whether the metrics store `store` starts, waited for as long as its restore moves."""
    cluster = ctx.cluster()

    def restored() -> Look[stores.Fetched] | None:
        if cluster.available(stores.metrics_store(store)):
            return None
        try:
            fetched = stores.metrics_fetched(cluster, store)
        except Refused as exc:
            # The Deployment was read as not up, and what refuses its log says why.
            return Look(str(exc))
        return Look('its log names nothing fetched yet' if fetched is None else fetched.said, fetched)

    return _becomes_so(ctx, f'the {store} store has started', restored, why='operations.md §6.2 step 7 reads why')


def _came_back(ctx: Context) -> Verdict:
    """Every store held to its last copy, or accepted as short of it: each claim's snapshot, how far each database's recovery came, each metrics store's bytes.

    The operator is asked about a short store only where no other reading
    stops the step, and is asked nothing more once an answer stops it.
    """
    if after_a_loss(ctx):
        _not_judged(
            ctx,
            'every claim, database and metrics store against its last copy',
            'none was taken, so each started from the newest one its schedule had left',
        )
        return PASS
    last, cluster = _last(ctx), ctx.cluster()
    if not last:
        ctx.note('no last copy is recorded to hold the stores to')
        return NO_READING
    held = cluster.read()
    unread = _standing(ctx, ACCEPTED_UNREAD, held)
    read = [
        *(
            _claim_back(held, it, cast('str | None', left), accepted=it in unread)
            for it, left in last.get(stores.CLAIMS, {}).items()
        ),
        *(
            stores.database_back(cluster, held, it, record.as_mapping(left))
            for it, left in last.get(stores.DATABASES, {}).items()
        ),
    ]
    for store, copied in last.get(stores.METRICS, {}).items():
        read.append(back := _metrics_back(ctx, cluster, store, copied))
        if back.verdict is NO_READING:
            break
    for back in read:
        ctx.note(f'{back.verdict}: {back.said}')
    verdicts = {back.verdict for back in read if back.shortfall is None}
    if verdicts <= {PASS}:
        return _verdict(all(_accepted(ctx, back) for back in read))
    for back in read:
        if back.shortfall is not None and not _covered(ctx, back.store, back.shortfall):
            ctx.note(
                f'not asked about: the {back.store}, which lacks {back.shortfall.lacks}. It is asked about once no '
                'other reading stops the step'
            )
    return FAIL if FAIL in verdicts else NO_READING


def _claim_back(held: Live, claim: str, snapshot: str | None, *, accepted: bool) -> stores.Back:
    """`stores.claim_back`, and a pass where nothing says what `claim` was restored from and it was `accepted` so."""
    back = stores.claim_back(held, claim, snapshot)
    if back.verdict is not NO_READING:
        return back
    if accepted:
        return replace(back, verdict=PASS, said=f'{back.said}; accepted so, {_uncompared(snapshot)}')
    return replace(back, said=f'{back.said}. `drill rebuild {STEP_9}` has make-again print what accepts it')


def _uncompared(snapshot: object) -> str:
    return f'and not compared with its last copy, {snapshot or "which is of no file"}'


def _acceptances(ctx: Context) -> dict[str, dict[str, Any]]:
    return cast('dict[str, dict[str, Any]]', ctx.record.fact(ACCEPTED) or {})


def _covered(ctx: Context, store: str, shortfall: stores.LastCopyShortfall) -> bool:
    """Whether what the operator accepted of `store` covers `shortfall`."""
    kept = _acceptances(ctx).get(store)
    return kept is not None and shortfall.within(stores.LastCopyShortfall(**kept))


def _accepted(ctx: Context, back: stores.Back) -> bool:
    """Whether `back` is whole, or the operator accepts what it lacks, by the store's name.

    The acceptance is recorded, and covers a later reading as
    `stores.LastCopyShortfall.within` says. A store that is whole loses its own.
    """
    accepted = _acceptances(ctx)
    if (shortfall := back.shortfall) is None:
        if back.store in accepted:
            ctx.record.keep_fact(ACCEPTED, {store: it for store, it in accepted.items() if store != back.store})
        return True
    if not _covered(ctx, back.store, shortfall):
        accept = f'accept {back.store}'
        got = ctx.answer(
            f'The {back.store} came back short of its last copy. It lacks {shortfall.lacks}. Type `{accept}` to go on '
            'without that, which the record then says; anything else stops the step:'
        )
        if got is None or got.replace('`', '').strip() != accept:
            ctx.note(f'not accepted: the {back.store}, which came back short; `drill rebuild` asks again')
            return False
    ctx.record.keep_fact(ACCEPTED, {**accepted, back.store: asdict(shortfall)})
    ctx.note(f'accepted: the {back.store} lacks {shortfall.lacks}')
    return True


def _metrics_back(ctx: Context, cluster: stores.Kubectl, store: str, copied: object) -> stores.Back:
    """Whether the metrics store `store` restored the `copied` bytes, asked of the operator where its first pod is gone."""
    restored = stores.metrics_restored(cluster, store)
    if restored is None:
        got = ctx.answer(
            f"The {store} store's pod names no bytes restored: it started on data or on none. Where another pod of it "
            'ran before, read its line `restored <n> bytes from backup` in the log store, and type <n>:'
        )
        if got is None or not got.strip().isdigit():
            said = f'the {store} store: no line names the bytes it restored'
            return stores.Back(f'metrics store {store}', NO_READING, said)
        restored = int(got)
    return stores.metrics_back(store, restored=restored, copied=cast('int', copied))


def _history(ctx: Context) -> Verdict:
    kept = baseline(ctx, readings.METRICS)
    read = _metrics(ctx)
    ctx.note(f'baseline  {readings.METRICS.shown(kept)}')
    ctx.note(f'now       {readings.METRICS.shown(read)}')
    if isinstance(kept, NotTaken):
        _not_judged(ctx, f'{readings.METRICS.name}, its earliest sample and its rows, against its baseline', kept.why)
        begun = cast('str', ctx.record.times(STEPS[0].key)[0])
        back = readings.history_predates(read, dt.datetime.fromisoformat(begun))
        ctx.note(f'the history holds a sample of before this run began, at {begun}: {back}')
        return _verdict(back)
    back = readings.history_back(kept, read, at=ctx.clock())
    if back and not readings.history_unmoved(kept, read):
        ctx.note(
            f'the history reaches as far back as it keeps, {conventions.HISTORY_RETENTION.days} days, and deletes what '
            'is older as it runs: its earliest sample and its rows move, and the bytes it restored say whether it is whole'
        )
    return _verdict(back)


@dataclass(frozen=True)
class Queued:
    """What vmagent holds queued for the metrics stores."""

    size: float
    """In bytes."""

    def beyond(self, furthest: Queued | None) -> bool:
        """Whether more of it is sent than at `furthest`, by more than the figure sways where nothing is: at its cap a queue gives up its oldest block for each new one."""
        return furthest is None or self.size < furthest.size - history.QUEUE_SLACK


def _import_peaks(ctx: Context) -> Verdict:
    ctx.sitting.end()
    if not (recorded := ctx.checkout / PEAKS).exists() or not recorded.stat().st_size:
        ctx.note(f'the recorder left nothing to import; {PEAKS_LOG} says why')
        return PASS
    cluster = ctx.cluster()

    def drained() -> Look[Queued] | None:
        size = history.vmagent_pending(cluster)
        return None if size <= history.QUEUE_SLACK else Look(f'{size / (1 << 20):.1f} MiB left', Queued(size))

    # The import is refused until then.
    sent = 'vmagent has sent the metrics stores what it queued for them'
    if not _becomes_so(ctx, sent, drained, why="operations.md §6.4 step 4 reads vmagent's log, which says why"):
        return FAIL
    return _verdict(ctx.run(['perf', 'import', str(PEAKS)], mode=Mode.SHOWN).ok)


# --------------------------------------------------------------------------
# The pass readings.
# --------------------------------------------------------------------------


def _physical_unchanged(ctx: Context) -> Verdict:
    clean = _preview(ctx, PHYSICAL)
    return _verdict(_compare(ctx, readings.OUTSIDE, _outside(ctx)) and clean)


def _dns_unchanged(ctx: Context) -> Verdict:
    clean = _preview(ctx, DNS)
    held = _compare(ctx, readings.OUTPUT_READINGS, _outputs(ctx))
    anchored = _compare(ctx, readings.ANCHOR_READINGS, _anchors(ctx))
    return _verdict(clean and held and anchored)


def _scoped(ctx: Context) -> Verdict:
    """The plans step 5 refused, named for whoever closes the run.

    Nothing is judged: step 5 passes only behind a plan inside the scope, and
    applies no other. A refused plan applied by hand fails
    `_physical_unchanged` where it changed a resource that `readings.outside`
    digests, and shows nowhere else.
    """
    refused = _refused_plans(ctx)
    ctx.note('\n'.join([f'{len(refused)} plan(s) refused at step 5 as outside the scope', *refused]))
    return PASS


def _refused_plans(ctx: Context) -> list[str]:
    """What each plan step 5 refused planned outside the scope, a line for each plan."""
    checks = cast('list[list[str]]', ctx.record.fact(SCOPE_CHECKS) or [])
    return [f'- {", ".join(each)}' for each in checks if each]


def _enabled(ctx: Context) -> Verdict:
    listed = ctx.gh('workflow', 'list', '--repo', chain.REPOSITORY, '--all', '--json', 'path,state')
    if not isinstance(parsed := _json(ctx, listed, "the repository's workflows"), list):
        return NO_READING
    rows = [cast('dict[str, Any]', row) for row in cast('list[object]', parsed) if isinstance(row, dict)]
    states = {str(row.get('path')).rsplit('/', 1)[-1]: str(row.get('state')) for row in rows}
    ctx.note('; '.join(f'{name}: {states.get(name)}' for name in FROZEN_WORKFLOWS))
    return _verdict(all(states.get(name) == 'active' for name in FROZEN_WORKFLOWS))


#: How long the certificates are waited for, all of them together. The chain
#: that asked for them has ended by then, and cert-manager waits an hour after
#: a try that failed, so a longer wait would only delay the word of it.
CERTIFICATE_BOUND = dt.timedelta(minutes=15)


def _certificates_ready(ctx: Context) -> Verdict:
    """Every certificate the program declares for a name in a zone is issued and ready."""
    held = _certificates(ctx)
    if isinstance(held, Verdict):
        return held
    ctx.note(
        f'waiting for {len(held)} certificate(s) to be Ready, {CERTIFICATE_BOUND} at most: they are already, most often'
    )
    late, until = False, ctx.clock() + CERTIFICATE_BOUND
    for namespace in sorted({str(at(it, 'metadata', 'namespace')) for it in held}):
        names = [_name(it) for it in held if at(it, 'metadata', 'namespace') == namespace]
        # A wait of no time at all fails with another message than one that ran out.
        left = max(1, int((until - ctx.clock()).total_seconds()))
        waited = ctx.kubectl(
            *('-n', namespace, 'wait', *(f'certificates.cert-manager.io/{name}' for name in names)),
            *('--for=condition=Ready', f'--timeout={left}s'),
            mode=Mode.SHOWN,
        )
        if waited.ok:
            continue
        # What `kubectl wait` ends on once its bound is over, and on nothing else.
        if 'timed out waiting for the condition' not in waited.out:
            ctx.note(readings.failed(waited, f'the wait for the certificates in {namespace}').why)
            return NO_READING
        late = True
    if late:
        ctx.note(
            '`mise x -- kubectl describe orders.acme.cert-manager.io,challenges.acme.cert-manager.io -A`, from the root '
            'of the checkout, says why one is not issued. operations.md §14.1 item 4 is for an order refused for the '
            'rate limit'
        )
    return _verdict(not late)


def _addresses(ctx: Context) -> Verdict:
    """The Service of each Gateway holds the addresses the Gateway asks for, and no other."""
    read = {
        kind: _items(ctx, ctx.kubectl('-n', conventions.GATEWAY_NAMESPACE, 'get', kind, '-o', 'json', quiet=True), what)
        for kind, what in (('gateways.gateway.networking.k8s.io', 'the Gateways'), ('services', 'their Services'))
    }
    gateways, services = read.values()
    if gateways is None or services is None:
        return NO_READING
    ok = bool(gateways)
    if not ok:
        ctx.note(f'no Gateway is in {conventions.GATEWAY_NAMESPACE}')
    for gateway in gateways:
        asked = _parsed(items(gateway, 'spec', 'addresses'), 'value', of=_name(gateway))
        # Cilium makes the Service, and names the Gateway as its owner.
        own = [
            service
            for service in services
            if any(
                (at(it, 'kind'), at(it, 'name')) == ('Gateway', _name(gateway))
                for it in items(service, 'metadata', 'ownerReferences')
            )
        ]
        held = [
            _parsed(items(service, 'status', 'loadBalancer', 'ingress'), 'ip', of=_name(service)) for service in own
        ]
        ctx.note(f'{_name(gateway)} asks for {_listed_addresses(asked)}')
        for each in held or [frozenset()]:
            ctx.note(f'{_name(gateway)} holds {_listed_addresses(each)}')
        ok = ok and bool(asked) and held == [asked]
    return _verdict(ok)


type _Address = ipaddress.IPv4Address | ipaddress.IPv6Address


def _parsed(rows: Sequence[object], field_: str, *, of: str) -> frozenset[_Address]:
    """The address under `field_` of each of `rows` that has one; refused, naming the object `of`, where one is none."""
    try:
        return frozenset(ipaddress.ip_address(value) for row in rows if isinstance(value := at(row, field_), str))
    except ValueError as exc:
        raise Refused(f'the addresses of {of} are not read: {exc}') from exc


def _listed_addresses(addresses: frozenset[_Address]) -> str:
    return ', '.join(sorted(map(str, addresses))) or 'none'


#: What the operator reads where the gateway's kernel table is not read from here.
ROUTES_OWED = (
    "the site gateway's routes to the `lan` pool's VIPs, which were not read from here (physical/gateway-cutover.md §5)"
)


def _routes(ctx: Context) -> Verdict:
    """The gateway routes each fixed VIP of the `lan` pool to the worker, which answers there; owed where it is not read from here."""
    found = _kernel_table(ctx)
    _owe(ctx, ROUTES_OWED, still=found is None)
    if found is None:
        return PASS
    hops, mac = found
    pool = conventions.LAN_POOL
    wanted = {
        str(address): str(worker)
        for vip in (pool.default_vip, pool.media_vip)
        for address, worker in (
            (vip.v4, conventions.HOMELAB_NODE_IPV4),
            (vip.v6, conventions.HOMELAB_NODE_LINK_LOCAL),
        )
    }
    routed = {vip: hop.via if (hop := hops.get(vip)) is not None else 'nothing' for vip in wanted}
    ctx.note('; '.join(f'{vip} via {routed[vip]}, {worker} expected' for vip, worker in wanted.items()))
    ctx.note(f'{conventions.HOMELAB_NODE_LINK_LOCAL} at {mac}, {conventions.HOMELAB_NODE_MAC} expected')
    return _verdict(routed == wanted and mac == conventions.HOMELAB_NODE_MAC)


def _kernel_table(ctx: Context) -> tuple[dict[str, readings.NextHop], str | None] | None:
    """The gateway's BGP routes, and the MAC its neighbor table holds for the worker's link-local; None, said, where one is not read.

    A route through a link-local stands with nothing answering there, so the
    worker is reached once ahead of the neighbor table's reading.
    """

    def on_the_gateway(*command: str) -> str | None:
        done = ctx.run([*ON_THE_GATEWAY, *command])
        if not done.ok:
            ctx.note(readings.failed(done, f'`{" ".join(command)}` on the gateway').why)
        return done.out if done.ok else None

    link_local = str(conventions.HOMELAB_NODE_LINK_LOCAL)
    v4 = on_the_gateway('ip', 'route', 'show', 'proto', 'bgp')
    v6 = on_the_gateway('ip', '-6', 'route', 'show', 'proto', 'bgp') if v4 is not None else None
    if v4 is None or v6 is None:
        return None
    hops = readings.next_hops(v4) | readings.next_hops(v6)
    route = hops.get(str(conventions.LAN_POOL.default_vip.v6))
    if route is None:
        return hops, None
    # Its exit says whether the worker answered, which the table says as well.
    _ = ctx.run([*ON_THE_GATEWAY, 'ping', '-6', '-c1', '-w5', f'{link_local}%{route.dev}'])
    neighbors = on_the_gateway('ip', '-6', 'neigh', 'show', link_local)
    return None if neighbors is None else (hops, readings.neighbor(neighbors, route.dev))


def _first_runs(ctx: Context) -> Verdict:
    """A complete run of each scheduled job but those that are owed, and the object the etcd snapshot's names."""
    cluster = ctx.cluster()
    waited = [job for job in schedule.SCHEDULED_JOBS if jobs.soon(job)]
    complete = jobs.wait(
        cluster,
        waited,
        max(map(jobs.scheduled_within, waited)),
        usual='each has one already, most often',
        say=ctx.note,
        pause=ctx.pause,
    )
    if isinstance(complete, Verdict):
        return complete
    snapshot = complete[schedule.ETCD_SNAPSHOT]
    if (uploaded := jobs.UPLOADED.search(cluster.said(snapshot))) is None:
        ctx.note(f'the log of {snapshot} names no object it uploaded')
        return FAIL
    ctx.note(f'{snapshot.name} uploaded {uploaded["object"]}')

    # Behind the snapshot, which is then the one the restore-verify reads.
    held = cluster.read()
    for job in jobs.STARTED:
        if jobs.completed(held, job) is None:
            cluster.run_now(job, f'{job.cronjob}-{_tag(ctx, "first")}')
    started = jobs.wait(
        cluster,
        jobs.STARTED,
        max(it.deadline for it in jobs.STARTED),
        usual='a run takes about a minute',
        say=ctx.note,
        pause=ctx.pause,
    )
    if isinstance(started, Verdict):
        return started

    held = cluster.read()
    for job in schedule.SCHEDULED_JOBS:
        if not jobs.soon(job) and job not in jobs.STARTED:
            _owe(
                ctx,
                f'a complete run of {job.cronjob} in {job.namespace}, which the drill does not start ({job.playbook})',
                still=jobs.completed(held, job) is None,
            )
    return PASS


def _pressure_through(ctx: Context) -> Verdict:
    """No node reports `DiskPressure` once the history's first backup is complete, as at the gate."""
    if (nodes := _items(ctx, ctx.kubectl('get', 'nodes', '-o', 'json'), 'the nodes')) is None:
        return NO_READING
    return _verdict(_no_disk_pressure(ctx, nodes))


def summary(ctx: Context) -> str:
    """The table of steps, verdicts and times that goes on the issue recording the run, with what was not judged, each claim accepted at step 9 that still stands, what each store accepted as short lacks and each plan refused."""
    rows = ['| Step | Verdict | Started | Ended |', '| --- | --- | --- | --- |']
    for step in SEQUENCE:
        started, ended = ctx.record.times(step.key)
        rows.append(
            f'| {step.key}: {step.title} | {ctx.record.verdict(step.key) or "-"} | {started or "-"} | {ended or "-"} |'
        )
    if (url := record.as_mapping(ctx.record.fact('dispatched')).get('url')) is not None:
        rows.append(f'\nThe dispatched run: {url}')
    if after_a_loss(ctx):
        rows += ['\nA run after an actual loss (`drill rebuild --loss`). Not judged:\n']
        rows += [f'- {each}' for each in _unjudged(ctx)]
    if _recorded(ctx, ACCEPTED_EMPTY) or _recorded(ctx, ACCEPTED_UNREAD):
        # One made again since holds something else than what was accepted.
        live, last = ctx.cluster().read(), _last(ctx).get(stores.CLAIMS, {})
        if empty := _standing(ctx, ACCEPTED_EMPTY, live):
            rows += ['\nCame back empty, and accepted so:\n']
            rows += [f'- claim {claim}, uid {uid}' for claim, uid in sorted(empty.items())]
        if unread := _standing(ctx, ACCEPTED_UNREAD, live):
            rows += ['\nThe restore says nothing of a copy, and accepted so:\n']
            rows += [
                f'- claim {claim}, uid {uid}{f", {_uncompared(last[claim])}" if claim in last else ""}'
                for claim, uid in sorted(unread.items())
            ]
    if accepted := _acceptances(ctx):
        rows += ['\nCame back short of the last copy, and accepted:\n']
        rows += [f'- the {store} lacks {it["lacks"]}' for store, it in sorted(accepted.items())]
    if refused := _refused_plans(ctx):
        rows += ['\nPlanned outside the scope at step 5, and refused:\n', *refused]
    return '\n'.join(rows)


def _close(ctx: Context) -> Verdict:
    ctx.note(summary(ctx))
    owed = [
        'an `urgent` alert reaching the phone, which the operator alone sees (credentials.md §4.1 stage 11)',
        *cast('list[str]', ctx.record.fact(OWED) or []),
    ]
    if unjudged := _unjudged(ctx):
        ctx.note(f'Not judged by this run: {"; ".join(unjudged)}.')
    ctx.note(f'Still owed: {"; ".join(owed)}.')
    ctx.note(KEEP_THEN_DELETE)
    return PASS


#: What ends a run, once every step has passed.
KEEP_THEN_DELETE = (
    'Post the summary and the transcripts on the issue that records the run, and then delete the record: '
    f'`rm -r {record.DIRECTORY}`. The next rebuild starts once it is gone.'
)

#: The step that starts the peak recorder over the rebuilt control planes.
STEP_6 = '6'
#: The step that gives the cluster its sealing keys.
KEYS = '8'
#: The step a dispatch starts over.
STEP_9 = '9'

#: The key the pass readings are recorded under, after the steps.
PASS_READINGS_KEY = 'pass'

STEPS: tuple[Step, ...] = (
    Step(
        '0',
        'the baseline, and the go',
        (
            Part('loss', _lost, only=RunMode.LOSS),
            Part('left', _nothing_holds_on, only=RunMode.LOSS),
            Part('freeze', _freeze),
            Part('converged', _converged),
            # The baselines open the cluster with these files, and step 5 resets the old worker with the second.
            # Behind its `up` that step writes both again.
            Part('clients', _clients, only=RunMode.DELIBERATE),
            Part('clients', _clients_after_a_loss, only=RunMode.LOSS),
            Part('baselines', _take_baselines),
            Part('sealing', _serves_committed, only=RunMode.DELIBERATE),
            Part('declared', _declared, only=RunMode.DELIBERATE),
            Part('gateway-health', _gateway_at_the_opening),
            Part('card', _card_bound),
            Part('budget', _budget, only=RunMode.DELIBERATE),
            Part('go', _go, only=RunMode.DELIBERATE),
            Part('go', _go_after_a_loss, only=RunMode.LOSS),
            Part('first copies', _first_copies, only=RunMode.DELIBERATE),
        ),
        on_stop=_still_frozen,
    ),
    Step(
        '1',
        'the day-1 chain leaves state',
        (Part('state kept', _keep_state), Part('state delete', _day1), Part('state left', _state_left)),
        on_stop=_still_frozen,
    ),
    Step(
        '2',
        "the worker's disks lose their protection",
        (Part('unprotect', _unprotect), Part('state left', _state_left)),
        on_stop=_still_frozen,
    ),
    Step(
        LOSS,
        'the loss',
        (
            Part('stop', _stop_applications, only=RunMode.DELIBERATE),
            Part('last copies', _last_copies, only=RunMode.DELIBERATE),
            Part('terminate', _terminate, only=RunMode.DELIBERATE),
            Part('gone', _gone, only=RunMode.LOSS),
            Part('left', _left),
            Part('gateway-health', _gateway_still_clean),
        ),
        on_stop=_still_frozen,
    ),
    Step(
        '4',
        'the state records the loss',
        (Part('refresh', _refresh_loss), Part('recorded', _loss_recorded)),
        on_stop=_past_the_loss,
    ),
    Step(
        '5',
        'the rebuild',
        (
            Part('rebuild', _rebuild),
            # Ahead of every reading of the new cluster and its nodes: the `up` has issued the kubeconfig anew, and
            # after an actual loss there may have been no file until now.
            Part('clients', _clients),
            Part('ephemeral', _ephemeral),
        ),
        on_stop=_past_the_loss,
    ),
    Step(
        STEP_6,
        '`physical` converges',
        (
            Part('recorder', _restart_recorder),
            Part('converged', _physical_converges),
            Part('unchanged', _nothing_else_moved),
        ),
    ),
    Step(
        '7',
        'the readings that need no network plugin',
        (
            Part('versions', _versions),
            Part('link-local', _link),
            Part('etcd', _etcd),
            Part('fronts', _fronts),
            Part('ids', _volume_ids),
            Part('node label', _node_label),
        ),
    ),
    Step(
        KEYS,
        'the sealing keys, then `k8s-base` and `apps` from empty, by a dispatched chain',
        (
            Part('sealing', _restore_key),
            Part('carry', _carry),
            Part('refresh', _refresh_cluster_stacks),
            Part('dispatch', _dispatch),
            Part('let go', _let_go),
        ),
    ),
    Step(
        '9',
        'the controller serves the escrowed key, and the chain converges',
        (
            Part('dispatched', _dispatched),
            Part('controller', _controller),
            Part('sealing', _serves_committed),
            Part('chain', _chain),
            Part('make-again', _make_again),
            Part('gate', _gate),
            Part('stores', _stores),
            Part('history', _history),
            Part('peaks', _import_peaks),
            # Last: a store that came back short stops the step until it is
            # accepted, and the readings ahead of it are wanted either way.
            Part('came back', _came_back),
        ),
    ),
)

PASS_READINGS = Step(
    PASS_READINGS_KEY,
    'the pass readings',
    (
        Part('gateway-health', _gateway_still_clean),
        # Ahead of the previews: until these hold, the applications that came
        # back are not all reached.
        Part('certificates', _certificates_ready),
        Part('addresses', _addresses),
        Part('routes', _routes),
        Part('physical', _physical_unchanged),
        Part('dns', _dns_unchanged),
        Part('scope', _scoped),
        Part('deploy.yml', _enabled),
        # An hour and more, so behind every reading that takes minutes, and
        # ahead of the one that is to hold until the history is backed up.
        Part('first runs', _first_runs),
        Part('disk pressure', _pressure_through),
        Part('close', _close),
    ),
)

#: Every step in the order a run takes them.
SEQUENCE: tuple[Step, ...] = (*STEPS, PASS_READINGS)
