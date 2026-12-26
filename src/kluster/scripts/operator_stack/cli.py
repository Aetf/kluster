"""`operator-stack <stack> plan|up|pulumi …`: the command line of the driver.

    operator-stack github plan
    operator-stack github up
    operator-stack state-backend up --force --issue 1020
    operator-stack state-backend up --force --issue 1020 --dump-bundle <directory>
    operator-stack state-backend land --issue 1020
    operator-stack github pulumi config get githubAdminToken

The stack is the first argument and one of the operator-stack census
(`conventions.identity.OPERATOR_STACKS`); everything after `pulumi` goes to
`pulumi` whole, with the stack added. Before the run opens, the manual-run
preflight refuses a checkout under `.claude/`, a passed-through word that
names a stack or points `pulumi` elsewhere, and a temporary directory inside
the checkout (`manual_run.preflight`); the run's Helm homes are then a
directory of its own (`manual_run.helm_homes`). A `pulumi` query that fails,
or a backend that does not answer one in time, is a refusal. Exit codes are `driver`'s: `plan` answers 0 when nothing is planned
and 1 when something is, and 2 is a refusal or a failed check. The
`state-backend` stack's `plan` and `up` answer 3 while the estate's backend
lacks a stack it keeps and 4 while it does not answer, a failed `up` keeping
its own status while the backend serves some of them, and its `up` holds a
replacement of the box for `--force` (`appliance`), whose dump connects with
the bundle `--dump-bundle` names where the slot's no longer opens the outgoing
box.

A stack whose state is committed is given `--issue N`, the ledger issue the
run is made under, on every command that can write, and that command lands
the checkpoint it wrote, answering 5 where it does not land; `land` finishes
such a landing (`landing`).
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

from kluster import conventions
from kluster.lib import Refused, workstation
from kluster.lib.state_backend import table
from kluster.scripts import manual_run
from kluster.scripts.operator_stack import appliance, driver

log = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='operator-stack',
        description=(
            'Run a stack no CI job runs, under its own backend and the operator passphrase, found in '
            'the desktop secret store, its slot or KLUSTER_OPERATOR_PASSPHRASE, or asked for at the '
            'terminal (docs/framework/pulumi.md §3.3).'
        ),
        epilog=(
            f'exit status: {driver.NOTHING_PLANNED} nothing planned, or applied; {driver.PLANNED} something '
            f'planned and not applied; {driver.FAILED} a refusal or a failed check. The {appliance.STACK} stack '
            f"answers {driver.RESTORE_OWED} while the estate's backend lacks a stack it keeps, which the run names "
            f'-- a restore owed, or a stack before its first stack init -- and {driver.BACKEND_SILENT} while it '
            "does not answer. A failed `pulumi up` keeps pulumi's own status over a backend that serves some of its "
            f'stacks. A stack whose state is committed answers {driver.NOT_LANDED} where a command wrote its checkpoint and the '
            f'checkpoint did not land, in place of any status but {driver.RESTORE_OWED} (a failed check lands '
            'nothing): `land` finishes the landing.'
        ),
    )
    _ = parser.add_argument('stack', choices=sorted(conventions.OPERATOR_STACKS), help='the operator stack to run')
    commands = parser.add_subparsers(dest='command', required=True, metavar='command')
    _ = commands.add_parser('plan', help='preview with a refresh: exit 0 when nothing is planned, 1 when something is')
    up = commands.add_parser('up', help='preview with a refresh, then apply what it plans once confirmed')
    _ = up.add_argument('--yes', '-y', action='store_true', help='apply without asking')
    _issue(up)
    _ = up.add_argument(
        '--force',
        action='store_true',
        help=f'{appliance.STACK} alone: apply a create, replacement or delete of the box, dumping it before it goes',
    )
    _ = up.add_argument(
        '--replace',
        action='store_true',
        help=f'{appliance.STACK} alone: replace the box whether or not anything moved, as --force does',
    )
    _ = up.add_argument(
        '--dump-bundle',
        type=Path,
        metavar='DIRECTORY',
        help=f'{appliance.STACK} alone, with --force or --replace: the client bundle the dump of the outgoing box '
        "connects with, such as the slot's copy from before a CA regeneration; the restore and every other read "
        "use the slot's",
    )
    passthrough = commands.add_parser(
        'pulumi', help='any other pulumi command against the stack, as in `pulumi config get <key>`'
    )
    _issue(passthrough)
    _ = passthrough.add_argument('args', nargs=argparse.REMAINDER, help='the pulumi command and its arguments')
    land = commands.add_parser(
        'land',
        help='a stack whose state is committed: push the checkpoint a run wrote and did not land, and open its '
        'pull request, or name the open one',
    )
    _issue(land, required=True)
    return parser


def _ahead_of_double_dash(words: list[str]) -> list[str]:
    return words[: words.index('--')] if '--' in words else words


def _issue(command: argparse.ArgumentParser, *, required: bool = False) -> None:
    _ = command.add_argument(
        '--issue',
        type=int,
        required=required,
        metavar='N',
        help='the ledger issue the run is made under, which a stack whose state is committed lands its checkpoint '
        'for; required there on every command that can write',
    )


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
    args = build_parser().parse_args(argv)
    stack: str = args.stack
    passed = list[str](args.args) if args.command == 'pulumi' else []
    if any(word == '--issue' or word.startswith('--issue=') for word in _ahead_of_double_dash(passed)):
        log.error(
            "--issue is the driver's, and goes ahead of the words passed to pulumi: "
            '`operator-stack %s pulumi --issue N <command>`',
            stack,
        )
        return driver.FAILED
    try:
        checkout = workstation.repo_root()
        manual_run.preflight(checkout, passthrough=(stack, passed))
        with manual_run.helm_homes(prefix='operator-stack-helm-') as helm:
            issue: int | None = getattr(args, 'issue', None)
            run = driver.Run.open(stack, checkout, helm_homes=helm, issue=issue)
            match args.command:
                case 'plan':
                    return run.plan()
                case 'up':
                    return run.up(
                        yes=bool(args.yes),
                        force=bool(args.force),
                        replace=bool(args.replace),
                        dump_bundle=args.dump_bundle,
                    )
                case 'land':
                    return run.land()
                case _:
                    return run.passthrough(passed)
    except (Refused, table.StateError) as exc:
        log.error('%s', exc)
        return driver.FAILED
