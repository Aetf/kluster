"""`stack-plan --stack <name> --save-plan <file>`: the command line, and what its preview answers.

    stack-plan --stack physical --save-plan physical.plan.json
    stack-plan --stack physical --save-plan physical.plan.json --refresh --run-program
    python3 -I -S src/kluster/scripts/stack_plan/cli.py --stack dns --save-plan dns.plan.json

Run by path, as the last line does, it needs nothing past the standard
library and the checkout it is in: no package of the project's environment
runs in the process that gives the answer.

It runs in the current directory, under the environment it is started
with, as `pulumi preview` itself would: the checkout holding `Pulumi.yaml`,
with the stack's backend and passphrase already set. It makes one run,
`pulumi preview --diff --show-replacement-steps --expect-no-changes
--save-plan <file>`, on the terminal, and answers whether an `up` held to
that file could change a resource:

-   `STEP` where the preview plans a step it counts. The CLI saves no plan
    then.
-   `STEP` too where the saved plan allows an operation that changes a
    resource (`guard`): the delete of a left-over old copy, which the
    preview's exit leaves out. The file is then removed.
-   `HELD` where neither does.
-   `NO_ANSWER` for any other exit, and for a run stopped at its bound or a
    saved plan that does not say which operations it allows.

`--refresh` and `--run-program` are the preview's own, which then plans
against what the providers read. The run is bounded, and ends with the
command whatever signal ends it (`preview`). On GitHub Actions a `STEP` is
also an annotation on the run's page (`GITHUB_ACTIONS_ENV`), the plan's
digest (`digest`), read from the event log the preview writes beside its
diff; one that cannot be written changes no answer.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path

if not __package__:
    # Run by path: the checkout's `src/` is not on the path of an interpreter
    # with no environment of this project's.
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from kluster.lib import Refused, pulumi_engine
from kluster.lib.state_only import REFUSED
from kluster.scripts.stack_plan import digest, guard, preview

log = logging.getLogger(__name__)

#: An `up` held to the saved plan can change no resource. Whether it has
#: state to write is `pulumi`'s to find.
HELD = 0
#: No answer: the preview failed, or the plan it saved does not say. Python
#: exits with it on an uncaught exception, and `argparse` exits 2 on a bad
#: argument; both are no answer too.
NO_ANSWER = 1
#: An `up` could change a resource: create, update, replace or delete something
#: a provider holds. The code the preview refuses a step with, and the answer
#: for a step its exit does not count as well.
STEP = REFUSED

#: What the preview runs with beside its caller's environment.
#: `PULUMI_DEBUG_COMMANDS` makes the CLI take `--event-log`.
#: `PULUMI_PARALLEL_DIFF` is the CLI's own switch (`ParallelDiff`,
#: sdk/go/common/env) for asking the `diff`s of a stack's resources side by
#: side. Without it the engine waits for each before it looks at the next
#: resource, and a `diff` that reads its target, as a device file's does,
#: costs a round trip or two of every plan. It is set where a stack is only
#: planned: no `up` runs with it, since the engine that writes state has it
#: off by default. A release that drops it turns
#: `test_the_diffs_of_a_plan_are_asked_side_by_side` red.
ENVIRONMENT = {pulumi_engine.DEBUG_COMMANDS_ENV: 'true', 'PULUMI_PARALLEL_DIFF': 'true'}

#: The variable a GitHub Actions runner sets on every step. Under it a plan
#: that could change a resource also writes a `::notice::` workflow command,
#: which the run's page shows as an annotation.
GITHUB_ACTIONS_ENV = 'GITHUB_ACTIONS'


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='stack-plan',
        description=(
            "Print a stack's plan, save it, and exit by whether an `up` held to it could change a resource. "
            'It does not say whether an `up` has state to write.'
        ),
        epilog=f'exit status: {HELD} an up held to the saved plan changes no resource; {STEP} it could; '
        'anything else, no answer, because the preview failed.',
    )
    _ = parser.add_argument('--stack', required=True, help='the stack to preview, as `pulumi --stack` takes it')
    _ = parser.add_argument(
        '--save-plan',
        required=True,
        type=Path,
        metavar='FILE',
        help='where to save the update plan `pulumi up --plan` takes; removed where it could change a resource',
    )
    for flag, does in {
        '--refresh': 'refresh the state first, as `pulumi preview --refresh` does',
        '--run-program': 'run the program to refresh, as `pulumi preview --run-program` does',
    }.items():
        _ = parser.add_argument(flag, action='append_const', const=flag, dest='refreshing', default=[], help=does)
    return parser


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
    args = build_parser().parse_args(argv)
    stack: str = args.stack
    saved: Path = args.save_plan
    refreshing: list[str] = args.refreshing
    return answered(stack, lambda: plan(stack, saved, *refreshing))


def answered(stack: str, answer: Callable[[], int]) -> int:
    """What `answer` returns for `stack`, or `NO_ANSWER` where it refuses; a signal it was told to stop by ends this process."""
    try:
        return answer()
    # An `OSError` is a `pulumi` that does not start, the event log in its
    # temporary directory, or the saved plan.
    except (Refused, OSError) as exc:
        log.error('no answer for %s: %s', stack, exc)
        return NO_ANSWER
    except preview.Signalled as signalled:
        # Here, past every block `answer` holds open, so its temporary
        # directories are gone before the command is.
        log.error('no answer for %s: %s', stack, signalled)
        preview.die_of(signalled.signum)


def plan(
    stack: str, saved: Path, *refreshing: str, env: Mapping[str, str] | None = None, cwd: Path | None = None
) -> int:
    """Print `stack`'s plan, save it to `saved`, and return whether it could change a resource: `HELD`, `STEP` or `NO_ANSWER`.

    `refreshing` is what of `--refresh` and `--run-program` the preview is
    given. It runs in `cwd`, under `env`; None is this process's own.
    """
    with tempfile.TemporaryDirectory(prefix='stack-plan-') as directory:
        events = Path(directory) / 'events.jsonl'
        status = preview.run(
            # `--show-replacement-steps`, or a left-over old copy's delete is
            # not printed, and the log is what an approver reads.
            [
                *('preview', '--stack', stack, '--diff', '--show-replacement-steps', '--expect-no-changes'),
                *('--save-plan', str(saved), '--event-log', str(events), *refreshing),
            ],
            env={**(os.environ if env is None else env), **ENVIRONMENT},
            cwd=cwd,
        )
        if status == 0:
            found = guard.refused(saved.read_text())
            if not found:
                log.info('an `up` of %s held to %s can change no resource', stack, saved)
                return HELD
            saved.unlink()
            for operation in found:
                log.error('the saved plan of %s allows an `up` to %s', stack, operation)
        elif status == REFUSED:
            log.info('the preview of %s plans a step, so an `up` would change a resource', stack)
        else:
            log.error('the preview of %s failed (exit %d), so there is no answer', stack, status)
            return NO_ANSWER
        if os.environ.get(GITHUB_ACTIONS_ENV) == 'true':
            _annotate(stack, events)
        return STEP


def _annotate(stack: str, events: Path) -> None:
    """Write the digest of a plan that waits for its reviewer, from the event log of the preview that planned it."""
    try:
        written = digest.text(stack, events.read_text(), digest.carried(os.environ))
        print(digest.command(stack, written), flush=True)
    except Exception as exc:  # noqa: BLE001 -- whatever stops the digest, the plan has its answer, and the reviewer the log
        log.warning('the plan of %s has no digest: %r', stack, exc)


if __name__ == '__main__':
    sys.exit(main())
