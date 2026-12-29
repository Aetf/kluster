"""`backup-bucket` -- an operator's act on the backup buckets from a workstation.

`hide <namespace>` hides each `--claim`'s restic repository and each
`--database`'s barman archive in the namespace, each in its family's bucket
(`conventions.BackupFamily.bucket`), every name under each prefix, so the
store takes the prefix as empty; the versions stay stored for the bucket's
version retention (cluster/storage.md §5). It refuses while the namespace
exists in the cluster, or when the cluster cannot be read, unless
`--live` is given, and it refuses a prefix that still lists a name after the
hide. It prints, per prefix, how many names it hid. A `--claim` or
`--database` that is no Kubernetes object name is refused before anything
is read: an empty one would address every repository or archive of the
namespace.

`hide <namespace> --database <name> --timeline <T>` hides one timeline of
that database's archive and each later one, which takes back a recovery that
stopped short (`timeline`). It shows what it would hide, and where the next
recovery would start, and asks once. Its presence guard checks for a
`Cluster` named `<name>`, refusing while that `Cluster` stands or when the
cluster cannot be read, and `--live` does not go with it; where a database's
Barman `serverName` differs from its `Cluster` name, the guard does not
detect the standing `Cluster` under its own name, so ensure that `Cluster`
is deleted first. It goes on where a run of it was cut off.

What either reads, and from where: the namespace's writer key of each family
it hides, and the cluster's kubeconfig, both out of the `physical` stack's
state. The stack opens under its own passphrase, read from its workstation
slot, and its state is reached through the client bundle. It lists and hides
with the pinned `rclone`, the key in its environment, and reads the
cluster with the pinned `kubectl`, so it runs under `mise x`. No key is
printed and nothing is minted.
"""

from __future__ import annotations

import argparse
import logging
import re
import sys
from pathlib import Path

from kluster.lib import Refused
from kluster.lib.state_backend import table
from kluster.scripts.credentials import oci_recovery, sealing, workstation

from . import archive, hide, rclone, timeline

log = logging.getLogger(__name__)

#: A Kubernetes object name, an RFC 1123 subdomain: what a claim's base name
#: and a database's name are.
OBJECT_NAME = re.compile(r'[a-z0-9]([-a-z0-9]*[a-z0-9])?(\.[a-z0-9]([-a-z0-9]*[a-z0-9])?)*')
OBJECT_NAME_MAX = 253


def object_name(value: str) -> str:
    """`value`, refused unless it is a Kubernetes object name.

    A prefix is a namespace's family prefix joined to the name, so a name
    that is empty, or holds a `/` or a `..`, would address more than the one
    claim's or database's prefix: the empty one addresses every repository
    or archive of the namespace.
    """
    if len(value) > OBJECT_NAME_MAX or not OBJECT_NAME.fullmatch(value):
        raise argparse.ArgumentTypeError(
            f'{value!r} is no Kubernetes object name (an RFC 1123 subdomain of at most {OBJECT_NAME_MAX} '
            'characters), so it names no claim or database'
        )
    return value


def timeline_name(value: str) -> str:
    """`value`, refused unless it is a timeline as WAL files are named by it: eight hexadecimal digits.

    The timeline PostgreSQL prints elsewhere is a decimal number, and `10` is
    another timeline by each reading.
    """
    if not archive.TIMELINE.fullmatch(value):
        raise argparse.ArgumentTypeError(
            f'{value!r} is no timeline as a WAL file is named by it, eight hexadecimal digits such as 0000000A'
        )
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='backup-bucket', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    actions = parser.add_subparsers(dest='action', required=True)
    hiding = actions.add_parser(
        'hide',
        help="hide a claim's repository or a database's archive, every name under its prefix",
        description=hide.__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _ = hiding.add_argument('namespace', help='the namespace the claims and databases are declared in')
    _ = hiding.add_argument(
        '--claim',
        action='append',
        type=object_name,
        default=[],
        metavar='NAME',
        help="a backed claim's base name, whose restic repository is hidden; may be given more than once",
    )
    _ = hiding.add_argument(
        '--database',
        action='append',
        type=object_name,
        default=[],
        metavar='NAME',
        help='the Barman serverName of a database archive to hide '
        '(its Cluster name unless moved on a major upgrade); may be given more than once',
    )
    _ = hiding.add_argument(
        '--timeline',
        type=timeline_name,
        metavar='T',
        help="hide of the one --database's archive this timeline and every later one, and nothing else of it; "
        'eight hexadecimal digits, as its WAL files are named; its presence guard checks for a Cluster of the '
        'same name as --database, so where serverName differs from the Cluster name ensure that Cluster is '
        'deleted first',
    )
    _ = hiding.add_argument(
        '--live',
        action='store_true',
        help='hide while the namespace exists, for a source that cannot open what its prefix holds and so writes '
        'nothing there; for a database, this hides the archive the running database writes to and starts from when '
        'it is made again',
    )
    _ = hiding.add_argument(
        '--bundle',
        type=Path,
        default=workstation.bundle_dir(),
        help="the client bundle whose state backend holds the physical stack's state",
    )
    return parser


def arguments(argv: list[str] | None) -> argparse.Namespace:
    """`argv`, refused where its arguments do not go together."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.claim and not args.database:
        parser.error('hide takes at least one --claim or --database')
    if args.timeline is not None and (args.claim or len(args.database) != 1 or args.live):
        parser.error('--timeline is of the archive of one --database, with no --claim, and its guard has no --live')
    return args


def run_hide_timeline(args: argparse.Namespace) -> int:
    namespace: str = args.namespace
    (prefix,) = hide.prefixes(namespace, claims=(), databases=args.database)
    (name,) = args.database
    stack = oci_recovery.physical_stack(args.bundle)
    log.info("reading the namespace's writer key out of the %s stack's state", stack.name)
    environment = rclone.environment(rclone.scope_key(stack.outputs(), prefix.scope, stack=stack.name))
    gone = hide.cluster_gone(namespace, name)
    log.info('reading whether %s still exists, with the kubeconfig in %s', gone.what, stack.name)
    hide.refuse_while_present(gone, hide.read_object(gone, sealing.cluster_kubeconfig(stack)))
    log.info('reading what %s holds', prefix.address)
    taken = timeline.later(archive.read(prefix, environment), args.timeline)
    print(f'to hide under {prefix.address}:', *taken.lines(), sep='\n')
    try:
        answer = input('Hide them? Only `yes` does: ')
    except EOFError:
        answer = ''
    if answer.strip() != 'yes':
        raise Refused('not answered with `yes`, so nothing is hidden')
    timeline.hide(prefix, taken, environment)
    print(f'hid timeline(s) {", ".join(reversed(taken.timelines))} under {prefix.address}')
    return 0


def run_hide(args: argparse.Namespace) -> int:
    namespace: str = args.namespace
    prefixes = hide.prefixes(namespace, claims=args.claim, databases=args.database)
    stack = oci_recovery.physical_stack(args.bundle)
    log.info("reading the namespace's writer keys out of the %s stack's state", stack.name)
    outputs = stack.outputs()
    keys = {scope: rclone.scope_key(outputs, scope, stack=stack.name) for scope in {it.scope for it in prefixes}}
    if args.live:
        log.info('--live: hiding without reading whether the namespace %s exists', namespace)
    else:
        gone = hide.namespace_gone(namespace)
        log.info('reading whether %s still exists, with the kubeconfig in %s', gone.what, stack.name)
        hide.refuse_while_present(gone, hide.read_object(gone, sealing.cluster_kubeconfig(stack)))
    for prefix in prefixes:
        hid = hide.hide(prefix, rclone.environment(keys[prefix.scope]))
        print(f'hid {hid} names under {prefix.address}' if hid else f'nothing listed under {prefix.address}')
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
    args = arguments(argv)
    try:
        match args.action:
            case 'hide':
                return run_hide(args) if args.timeline is None else run_hide_timeline(args)
            case _:  # pragma: no cover - argparse rejects everything else
                raise ValueError(f'unhandled action {args.action}')
    except (Refused, table.StateError) as exc:
        log.error('%s', exc)
        return 1


if __name__ == '__main__':
    sys.exit(main())
