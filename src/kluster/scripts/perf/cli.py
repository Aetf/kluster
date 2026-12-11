"""`perf`: the command line.

    perf record <file>
    perf import <file>
    perf gate --window <window start>/<soak end> [--exclude <start>/<end>]... [--uplink-down <start>/<end>]...
              --baseline <start>/<end> [--baseline-exclude <start>/<end>]... [--baseline-uplink-down <start>/<end>]...

Run from the root of the checkout that holds `.credentials/`, under `mise x`,
which puts the pinned `talosctl`, `kubectl` and `pulumi` on `PATH`.
`--kubeconfig` defaults to the workstation's kubeconfig, which
`credentials derived sync` writes (`kluster.lib.workstation.kubeconfig`), and
`--talosconfig` to where the operator keeps the talosconfig
(`cluster.TALOSCONFIG`).
"""

from __future__ import annotations

import argparse
import datetime as dt
import logging
from collections.abc import Callable
from pathlib import Path

from kluster.lib import Refused, workstation
from kluster.lib.monitoring.readings import READINGS
from kluster.scripts.perf import cluster, exposition, gate, history, record

log = logging.getLogger(__name__)

#: The exit of a run that did what it was asked.
DONE = 0
#: The exit of a run refused before it recorded or wrote anything, or of a
#: gate that judged nothing.
REFUSED = 1
#: The exit of a gate on which a bound was breached or unread on a member: `2`
#: is argparse's, for a command line it cannot read.
BREACHED = 3


def _argument[T](parse: Callable[[str], T]) -> Callable[[str], T]:
    """`parse` as an argument's type, whose refusal argparse prints rather than discards, as it does a `ValueError`'s."""

    def parsed(text: str) -> T:
        try:
            return parse(text)
        except gate.Refused as exc:
            raise argparse.ArgumentTypeError(str(exc)) from exc

    return parsed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='perf',
        description=(
            "Record the control planes' peaks the cluster cannot see of itself, import the recording into the "
            "metrics history (Aetf/kluster-ops#790 §4.5), and judge a wave's window against the readings' budgets."
        ),
        epilog=(
            'When: around every run that creates nodes or applies k8s-base from empty -- a bring-up, a control '
            "plane's or the worker's replacement, a whole-cluster rebuild -- from the moment physical holds the "
            "control planes' addresses; the import once "
            'the history store runs and vmagent has sent it what it queued. docs/operations.md §8.5 is the procedure.'
        ),
    )
    _ = parser.add_argument(
        '--kubeconfig', type=Path, default=workstation.kubeconfig(), help=f'default: {workstation.KUBECONFIG_NAME}'
    )
    commands = parser.add_subparsers(dest='command', required=True)
    recording = commands.add_parser(
        'record',
        help='sample every control plane until stopped (Ctrl-C), appending to the file',
        description=(
            f"Every {record.INTERVAL.total_seconds():g} s, read each control plane's pressure, disk statistics, load "
            "and memory through Talos and etcd's metrics through the API server, and append them to the file, until "
            "SIGINT or SIGTERM, once the reads under way have answered. The control planes are `physical`'s "
            '`node_private_ips`, read when it starts; a node whose hostname is not its name has its files left out.'
        ),
    )
    _ = recording.add_argument('file', type=Path, help='the recording, appended to')
    _ = recording.add_argument(
        '--talosconfig', type=Path, default=cluster.TALOSCONFIG, help=f'default: {cluster.TALOSCONFIG}'
    )
    importing = commands.add_parser(
        'import',
        help='write a recording into the history store, where the store holds nothing near it',
        description=(
            'Write the recording into the history store through the API server, leaving out every line inside a '
            "stretch of the cluster's own scrape of the same node and job, and every line an earlier import wrote, "
            "each stretch of the recording between two of the cluster's a series of its own. Refused while vmagent "
            'holds data queued for the stores.'
        ),
    )
    _ = importing.add_argument('file', type=Path, help='a recording `perf record` wrote')
    gating = commands.add_parser(
        'gate',
        help="judge a wave's window against every reading's budgets, beside the previous soak's",
        description=(
            "Read every reading over the wave's window, less its exclusions and its spells of the home uplink "
            'down, from the history store through the API server, and judge each budget on every member it binds, '
            "printing each beside the baseline's value, and each series no budget binds beside its baseline. A "
            'budget that holds throughout is read through the exclusions, and not through the spells of the uplink '
            'down, in which a scraper at the home site sees nothing of the cluster. A budget that passes a glitch is judged by '
            'its spells outside its limit. Exits 0 where every bound held, 3 where any was breached or had no value on a member over '
            'part of the window, but for a short gap it reads across, 1 where nothing was judged. Times are RFC 3339 '
            'with their zone, and an interval is two of them joined by `/`.'
        ),
        epilog='docs/operations.md §8.6 is the procedure, and cluster/migration.md §0 rule 6 the rule.',
    )
    _ = gating.add_argument(
        '--window',
        type=_argument(gate.interval),
        required=True,
        help="the wave's window, from its start, the cut or hath's client start, to its soak's end",
    )
    _ = gating.add_argument(
        '--exclude',
        type=_argument(gate.interval),
        action='append',
        default=[],
        help="a peak or a planned stop the wave's issue records",
    )
    _ = gating.add_argument(
        '--uplink-down',
        type=_argument(gate.interval),
        action='append',
        default=[],
        help="a spell of the home uplink down the wave's issue records",
    )
    _ = gating.add_argument(
        '--baseline', type=_argument(gate.interval), required=True, help="the previous soak's window"
    )
    _ = gating.add_argument(
        '--baseline-exclude',
        type=_argument(gate.interval),
        action='append',
        default=[],
        help='a peak the previous soak excluded',
    )
    _ = gating.add_argument(
        '--baseline-uplink-down',
        type=_argument(gate.interval),
        action='append',
        default=[],
        help="a spell of the home uplink down in the previous soak's window",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
    args = build_parser().parse_args(argv)
    kubeconfig: Path = args.kubeconfig.expanduser()
    api = cluster.Kubectl(kubeconfig)
    if args.command == 'record':
        return _record(args.file, cluster.Talosctl(args.talosconfig.expanduser()), api)
    if args.command == 'gate':
        arguments = gate.Arguments(
            window=args.window,
            exclude=tuple(args.exclude),
            baseline=args.baseline,
            baseline_exclude=tuple(args.baseline_exclude),
            uplink_down=tuple(args.uplink_down),
            baseline_uplink_down=tuple(args.baseline_uplink_down),
        )
        try:
            with cluster.proxied(kubeconfig, under=cluster.history('/'), timeout=QUERY_TIMEOUT) as api:
                return _gate(arguments, api, now=dt.datetime.now(dt.UTC))
        except Refused as exc:
            log.error('nothing was judged: %s', exc)
            return REFUSED
    return _import(args.file, cluster.Kubectl(kubeconfig, timeout=IMPORT_TIMEOUT))


#: The bound of one import request, a `history.CHUNK` of lines through the
#: API server: a stop-loss.
IMPORT_TIMEOUT = 300.0

#: The bound of one of the gate's requests, a range query of
#: `gate.REQUEST_POINTS` points a series through `kubectl proxy` and the API
#: server: a stop-loss.
QUERY_TIMEOUT = 300.0


def _gate(arguments: gate.Arguments, api: cluster.Api, *, now: dt.datetime) -> int:
    """The gate's lines on standard output, its run's command line first; its exit."""
    print(arguments, flush=True)
    try:
        judged = gate.judge(arguments, api, now=now)
    except Refused as exc:
        log.error('nothing was judged: %s', exc)
        return REFUSED
    for line in judged.lines:
        print(line)
    for line in judged.failed:
        log.error('%s on %s: %s', line.record, line.member, line.verdict)
    return BREACHED if judged.failed else DONE


def _record(path: Path, talos: cluster.Talos, api: cluster.Api) -> int:
    log.info("reading the control planes from `physical`'s outputs")
    try:
        nodes = cluster.control_planes()
    # A `ValueError` is the JSON decode of the output `physical` printed.
    except (Refused, ValueError) as exc:
        log.error('no control planes to record: %s', exc)
        return REFUSED
    recorder = record.Recorder(nodes=nodes, talos=talos, api=api, keep=exposition.etcd_families(READINGS))
    stop = record.stopping()
    log.info(
        'recording %s every %gs into %s; stop with Ctrl-C',
        ', '.join(node.name for node in nodes),
        record.INTERVAL.total_seconds(),
        path,
    )
    with record.appending(path) as out:
        recorded = record.record(recorder, out, wait=stop.wait)
    log.info(
        'recorded %d rounds into %s: %s',
        recorded.rounds,
        path,
        ', '.join(f'{node} {count} lines' for node, count in sorted(recorded.lines.items())) or 'no line',
    )
    return DONE


def _import(path: Path, api: cluster.Api) -> int:
    try:
        imported = history.import_file(path, api)
    # An `OSError` is the recording the operator named, unreadable; a
    # `ValueError`, a number or a JSON answer the history store printed that
    # does not decode.
    except (Refused, OSError, ValueError) as exc:
        log.error('%s was not imported whole: %s', path, exc)
        return REFUSED
    for key in sorted(imported.written.keys() | imported.scraped.keys() | imported.imported.keys()):
        node, job = key
        log.info(
            '%s on %s: %d lines written, %d left out as the cluster scraped them, %d as an earlier import wrote them',
            job,
            node,
            imported.written.get(key, 0),
            imported.scraped.get(key, 0),
            imported.imported.get(key, 0),
        )
    return DONE
