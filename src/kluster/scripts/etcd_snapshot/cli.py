"""`etcd-snapshot` -- take an etcd snapshot out of the backup bucket for a recovery.

`fetch` takes the newest snapshot under `etcd/` of the backup bucket, or the
newest whose name begins with the one given, decrypts it, checks etcd's hash
at its end, and writes it at mode `0600` to the file `--output` names,
outside any working copy, ready for `talosctl bootstrap --recover-from`. It prints the object
it took and the snapshot's hash, revision, key count and size in the form
that command prints them, so a recovery can compare the two
(operations.md §3.7).

What it reads, and from where:

-   the snapshots' read-only key, `etcd-reader`, out of the `physical`
    stack's state, where `physical` exports it under `backup_keys`. The stack
    opens under its own passphrase, read from its workstation slot, and its
    state is reached through the client bundle;
-   the identities that open the snapshot: the backup window's generations,
    recovered with the kit, or the identities in `--identity-file`, which
    needs no kit.

It lists the bucket and downloads the snapshot with the pinned `rclone`, the
key in its environment, and checks the snapshot with the pinned `etcdutl`,
so it runs under `mise x`. No key is printed and nothing is minted.
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from kluster.lib import Refused
from kluster.lib.command_line import CommandParser
from kluster.lib.state_backend import state, table
from kluster.scripts.backup_bucket import rclone
from kluster.scripts.credentials import escrow, oci_recovery, workstation
from kluster.scripts.credentials.kdbx import KdbxStore
from kluster.scripts.state_backend import config as appliance

from . import fetch

log = logging.getLogger(__name__)


def build_parser() -> CommandParser:
    parser = CommandParser(
        prog='etcd-snapshot', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    actions = parser.add_subparsers(dest='action', required=True)
    fetching = actions.add_parser(
        'fetch',
        help='take the newest etcd snapshot, or a named one, out of the backup bucket, opened and checked',
        description=fetch.__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _ = fetching.add_argument(
        'name',
        nargs='?',
        default=fetch.PREFIX,
        help=f'the start of the name of the object to take, as the bucket names it '
        f'(`{fetch.PREFIX}kluster-<RFC 3339 UTC>.snap.age`): the newest snapshot whose name begins with it, '
        'such as `etcd/kluster-2026-11-17T05` for the newest of that hour (default: the newest of all)',
    )
    _ = fetching.add_argument(
        '--output',
        type=Path,
        required=True,
        help='where to write the decrypted snapshot, a file that does not exist yet, in a directory outside any '
        '`jj` or git working copy, such as ~/.talos/kluster-etcd-recover.snapshot',
    )
    _ = fetching.add_argument(
        '--identity-file',
        type=Path,
        default=None,
        help='decrypt with the age identities in this file instead of opening the escrow with the kit',
    )
    _ = fetching.add_argument('--kdbx', type=Path, default=None, help='the cluster KeePassXC database')
    _ = fetching.add_argument(
        '--escrow',
        type=Path,
        default=None,
        help=f'the escrow registry (default: the {escrow.DIRECTORY}/ directory of this checkout)',
    )
    _ = fetching.add_argument(
        '--bundle',
        type=Path,
        default=workstation.bundle_dir(),
        help="the client bundle whose state backend holds the physical stack's state",
    )
    return parser


def identities(args: argparse.Namespace) -> Sequence[str]:
    """The identities to open the snapshot with: the file's, or the backup window's generations."""
    if args.identity_file is not None:
        log.info('reading the age identities in the file --identity-file names')
        return state.identity_file(args.identity_file, named_by='--identity-file')
    log.info("opening the escrow with the kit, for the identities of the backup window's generations")
    vault = escrow.Vault.open(KdbxStore.from_env(args.kdbx), escrow.Registry.open(args.escrow))
    return appliance.backup_identities(vault)


#: `physical`, opened under its own passphrase from its workstation slot and no
#: kit, through the client bundle.
physical = oci_recovery.physical_stack


def run_fetch(args: argparse.Namespace) -> int:
    destination = fetch.check_destination(args.output)
    opening = identities(args)
    stack = physical(args.bundle)
    log.info("reading the etcd snapshots' read-only key out of the %s stack's state", stack.name)
    key = rclone.scope_key(stack.outputs(), fetch.READER_SCOPE, stack=stack.name)
    fetched = fetch.fetch(rclone.environment(key), start=args.name, destination=destination, identities=opening)
    hidden = ', a version the bucket hides' if fetched.stored.hidden else ''
    print(f'fetched {fetched.stored.name}, uploaded {fetched.stored.when()}{hidden}, to {fetched.path}')
    print(f'snapshot info: {fetched.status.line()}')
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
    args = build_parser().parse_args(argv)
    try:
        match args.action:
            case 'fetch':
                return run_fetch(args)
            case _:  # pragma: no cover - argparse rejects everything else
                raise ValueError(f'unhandled action {args.action}')
    except (Refused, table.StateError) as exc:
        log.error('%s', exc)
        return 1


if __name__ == '__main__':
    sys.exit(main())
