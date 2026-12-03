"""`operator-stack <stack> plan|up|pulumi …`: the command line of the driver.

    operator-stack github plan
    operator-stack github up
    operator-stack state-backend up --force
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
serves no stack and 4 while it does not answer, and its `up` holds a
replacement of the box for `--force` (`appliance`).
"""

from __future__ import annotations

import argparse
import logging

from kluster import conventions
from kluster.lib import pulumi_cli, stack_environment, workstation
from kluster.scripts import manual_run
from kluster.scripts.operator_stack import appliance, driver, preview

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
            f"answers {driver.RESTORE_OWED} while the estate's backend serves no stack -- a restore owed, or a "
            f'site before its first stack init -- and {driver.BACKEND_SILENT} while it does not answer.'
        ),
    )
    _ = parser.add_argument('stack', choices=sorted(conventions.OPERATOR_STACKS), help='the operator stack to run')
    commands = parser.add_subparsers(dest='command', required=True, metavar='command')
    _ = commands.add_parser('plan', help='preview with a refresh: exit 0 when nothing is planned, 1 when something is')
    up = commands.add_parser('up', help='preview with a refresh, then apply what it plans once confirmed')
    _ = up.add_argument('--yes', '-y', action='store_true', help='apply without asking')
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
    passthrough = commands.add_parser(
        'pulumi', help='any other pulumi command against the stack, as in `pulumi config get <key>`'
    )
    _ = passthrough.add_argument('args', nargs=argparse.REMAINDER, help='the pulumi command and its arguments')
    return parser


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
    args = build_parser().parse_args(argv)
    stack: str = args.stack
    passed = list[str](args.args) if args.command == 'pulumi' else []
    try:
        checkout = workstation.repo_root()
        manual_run.preflight(checkout, passthrough=(stack, passed))
        with manual_run.helm_homes(prefix='operator-stack-helm-') as helm:
            run = driver.Run.open(stack, checkout, helm_homes=helm)
            match args.command:
                case 'plan':
                    return run.plan()
                case 'up':
                    return run.up(yes=bool(args.yes), force=bool(args.force), replace=bool(args.replace))
                case _:
                    return run.passthrough(passed)
    except (
        driver.Refused,
        appliance.Refused,
        preview.Unreadable,
        manual_run.CheckRefused,
        pulumi_cli.PulumiRefused,
        stack_environment.EnvironmentRefused,
        workstation.WorkstationError,
    ) as exc:
        log.error('%s', exc)
        return driver.FAILED
