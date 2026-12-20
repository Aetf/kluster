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

What it reads, and from where: the namespace's writer key of each family it
hides, and the cluster's kubeconfig, both out of the `physical` stack's
state. The stack opens under its own passphrase, read from its workstation
slot, and its state is reached through the client bundle. It lists and hides
with the pinned `rclone`, the key in its environment, and reads the
namespace with the pinned `kubectl`, so it runs under `mise x`. No key is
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

from . import hide, rclone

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
        help="a database's name, whose barman archive is hidden; may be given more than once",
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
        log.info('reading whether the namespace %s still exists, with the kubeconfig in %s', namespace, stack.name)
        hide.refuse_while_present(namespace, hide.read_namespace(namespace, sealing.cluster_kubeconfig(stack)))
    for prefix in prefixes:
        hid = hide.hide(prefix, rclone.environment(keys[prefix.scope]))
        print(f'hid {hid} names under {prefix.address}' if hid else f'nothing listed under {prefix.address}')
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.action == 'hide' and not args.claim and not args.database:
        parser.error('hide takes at least one --claim or --database')
    try:
        match args.action:
            case 'hide':
                return run_hide(args)
            case _:  # pragma: no cover - argparse rejects everything else
                raise ValueError(f'unhandled action {args.action}')
    except (Refused, table.StateError) as exc:
        log.error('%s', exc)
        return 1


if __name__ == '__main__':
    sys.exit(main())
