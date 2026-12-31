"""`stack-plan --stack <name>`: the command line, and the runs of the pinned CLI behind it.

    stack-plan --stack physical
    stack-plan --stack physical --save-state-only-plan physical.plan.json
    stack-plan --stack physical --save-plan physical.plan.json
    stack-plan --stack physical --save-plan physical.plan.json --refresh --run-program
    python3 -I -S src/kluster/scripts/stack_plan/cli.py --stack dns --save-plan dns.plan.json

Run by path, as the last line does, it needs nothing past the standard
library and the checkout it is in: no package of the project's environment
runs in the process that gives the answer.

It runs in the current directory, under the environment it is started
with, as `pulumi preview` itself would: the checkout holding `Pulumi.yaml`,
with the stack's backend and passphrase already set. The answer takes one
preview, and a second only where the first cannot be shown to a reviewer:

1.  The JSON + event-log preview of `kluster.lib.state_only`, its output
    kept off the terminal (passing `--save-plan <file>` too when
    `--save-state-only-plan` is given). When it plans no resource step:
    with no state fields changed the answer is `NOTHING` (removing any
    saved plan file); with state fields changed the answer is `STATE_ONLY`,
    printed under the section it writes, after verifying any saved plan
    file against `guard` (removing it if refused or unreadable).
2.  When it plans a resource step -- whether counted (`REFUSED`), uncounted
    (such as a replaced resource's left-over old copy), or allowed by a
    saved plan `guard` refuses -- the answer is `STEP` (any saved plan file
    removed), and its diff is printed for the reviewer from its own event
    log (`replay`). Where that would leave something out, or fails, `pulumi
    preview --diff --show-replacement-steps --expect-no-changes` runs and
    prints it, and a failure of that preview is `NO_ANSWER`.

With `--save-plan` the command answers whether an `up` held to the plan it
saves could change a resource, and says nothing of state: one terminal run
with `--save-plan`, and then the operations the file allows (`guard`). It
is `STEP` where the run or the file holds one that changes a resource, and
`HELD` where neither does. `--refresh` and `--run-program` are the preview's
own, which then plans against what the providers read. They come only with
`--save-plan`: after a refresh the JSON preview's old states are the
providers' readings, so the fields that differ are not only an `up`'s to
write.

Any other exit is `NO_ANSWER`, and so is a run stopped at its bound and a
document, an event log or a saved plan file that does not say what an `up`
would write. A JSON preview that fails writes its error into the document's
`diagnostics` and nothing on standard error, so those are printed. Each run
is bounded, and ends with the command whatever signal ends it (`preview`).
On GitHub Actions, a plan that makes a resource step or rewrites state is
also an annotation on the run's page (`GITHUB_ACTIONS_ENV`): the step's is
the plan's digest (`digest`), read from the first run's event log, and one
that cannot be written changes no answer.

Beside an answer other than `NO_ANSWER`, and without `--save-plan`, the same
event log gives the words that a later `up` stands down on (`words`), written
to the file `GITHUB_OUTPUT` names.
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

from kluster.lib import Refused, state_only
from kluster.lib.state_only import REFUSED
from kluster.scripts.stack_plan import digest, event_log, guard, preview, replay, words

log = logging.getLogger(__name__)

#: An `up` would write nothing, short of the secret written with no step
#: whose value alone changed, which the JSON preview prints as a
#: placeholder on both sides (`kluster.lib.state_only` says which that is).
NOTHING = 0
#: No answer: a preview failed, or what it recorded does not say. Python
#: exits with it on an uncaught exception, and `argparse` exits 2 on a bad
#: argument; both are no answer too.
NO_ANSWER = 1
#: An `up` would make a resource step: create, update, replace or delete
#: something a provider holds. The code the preview refuses a step with, and the
#: answer for a step its exit does not count as well.
STEP = REFUSED
#: An `up` would make no resource step and would rewrite the stack's state: a
#: resource option on an unchanged resource, or an output. The preview has no
#: exit for it, which is the gap this layer stands in for, so the code is one
#: the pinned CLI's table of exits does not hold; the command never passes a
#: preview's own exit on, so a code a later release adds cannot be read as it.
STATE_ONLY = 12

#: With `--save-plan`: an `up` held to the saved plan can change no resource.
HELD = 0

#: The variable a GitHub Actions runner sets on every step. Under it a plan
#: that makes a step, or rewrites state alone, also writes a `::notice::`
#: workflow command, which the run's page shows as an annotation.
GITHUB_ACTIONS_ENV = 'GITHUB_ACTIONS'


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='stack-plan',
        description=(
            "Print a stack's plan and exit by what an `up` would write: nothing, a resource step, or only fields "
            "of the stack's state that the preview plans no step for, such as a resource option or an output."
        ),
        epilog=f'exit status: {NOTHING} an up would write nothing; {STEP} an up would make a resource step; '
        f'{STATE_ONLY} an up would rewrite state and make no step; anything else, no answer, because a preview '
        f'failed. With --save-plan: {HELD} an up held to the saved plan changes no resource; {STEP} it could.',
    )
    _ = parser.add_argument('--stack', required=True, help='the stack to preview, as `pulumi --stack` takes it')
    plan_file = parser.add_mutually_exclusive_group()
    _ = plan_file.add_argument(
        '--save-plan',
        type=Path,
        metavar='FILE',
        help='save the update plan `pulumi up --plan` takes, and refuse one that could change a resource',
    )
    _ = plan_file.add_argument(
        '--save-state-only-plan',
        type=Path,
        metavar='FILE',
        help='on a state-only plan, save and guard the update plan `pulumi up --plan` takes',
    )
    for flag, does in {
        '--refresh': 'with --save-plan: refresh the state first, as `pulumi preview --refresh` does',
        '--run-program': 'with --save-plan: run the program to refresh, as `pulumi preview --run-program` does',
    }.items():
        _ = parser.add_argument(flag, action='append_const', const=flag, dest='refreshing', default=[], help=does)
    return parser


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
    parser = build_parser()
    args = parser.parse_args(argv)
    stack: str = args.stack
    saved: Path | None = args.save_plan
    save_state_only: Path | None = args.save_state_only_plan
    refreshing: list[str] = args.refreshing
    if refreshing and saved is None:
        parser.error(f'{" ".join(refreshing)} without --save-plan')
    return answered(
        stack,
        lambda: (
            plan(stack, save_state_only_plan=save_state_only) if saved is None else save_plan(stack, saved, *refreshing)
        ),
    )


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


def _shown(stack: str, *options: str, env: Mapping[str, str] | None = None, cwd: Path | None = None) -> int:
    """Preview `stack` on the terminal: 0, or the answer of a preview that plans a counted step or that failed."""
    # `--show-replacement-steps`, or a left-over old copy's delete is not
    # printed, and the log is what an approver reads.
    status, _ = preview.run(
        ['preview', '--stack', stack, '--diff', '--show-replacement-steps', '--expect-no-changes', *options],
        env=env,
        cwd=cwd,
    )
    if status == REFUSED:
        log.info('the preview of %s plans a step, so an `up` would make a resource step', stack)
        return STEP
    if status != 0:
        log.error('the preview of %s failed (exit %d), so there is no answer', stack, status)
        return NO_ANSWER
    return 0


def _reviewed(stack: str, printed: str, events: Path, *, env: Mapping[str, str], cwd: Path | None) -> int:
    """Print the diff of a plan that makes a step: `STEP`, or `NO_ANSWER` where that took a second preview, which failed.

    `printed` and `events` are what the preview of the plan recorded under `env`.
    """
    try:
        replay.show(stack, printed, events, env=env, cwd=cwd)
    except Exception as exc:  # noqa: BLE001 -- whatever stops the replay, a second preview prints the diff
        log.warning('previewing %s again for its diff, which its event log does not give: %r', stack, exc)
        if _shown(stack, env=env, cwd=cwd) == NO_ANSWER:
            return NO_ANSWER
    if _on_actions():
        _annotate(stack, events)
    return STEP


def save_plan(stack: str, saved: Path, *refreshing: str) -> int:
    """Save `stack`'s update plan to `saved`, and return whether it could change a resource: `HELD`, `STEP` or `NO_ANSWER`."""
    if (status := _shown(stack, '--save-plan', str(saved), *refreshing)) != 0:
        return status
    if found := guard.refused(saved.read_text()):
        for operation in found:
            log.error('the saved plan of %s allows an `up` to %s', stack, operation)
        return STEP
    log.info('an `up` of %s held to %s can change no resource', stack, saved)
    return HELD


def _discard(saved: Path | None) -> None:
    if saved is not None:
        saved.unlink(missing_ok=True)


def plan(
    stack: str,
    *,
    save_state_only_plan: Path | None = None,
    env: Mapping[str, str] | None = None,
    cwd: Path | None = None,
) -> int:
    """Print `stack`'s plan and return what an `up` would write: `NOTHING`, `STEP`, `STATE_ONLY` or `NO_ANSWER`.

    Runs the JSON + event-log preview, and prints the diff of a resource step
    from what it recorded (`_reviewed`). When
    `save_state_only_plan` is given, the update plan is saved and guarded on
    `STATE_ONLY`, and removed on every other outcome. The runs are in
    `cwd`, under `env`; None is this process's own.
    """
    recording = {**(os.environ if env is None else env), **state_only.ENVIRONMENT}
    with tempfile.TemporaryDirectory(prefix='stack-plan-') as directory:
        events = Path(directory) / 'events.jsonl'
        command = [
            *state_only.arguments(events),
            *(('--save-plan', str(save_state_only_plan)) if save_state_only_plan is not None else ()),
            '--stack',
            stack,
        ]
        try:
            status, printed = preview.run(command, env=recording, cwd=cwd, captured=True)
            written = state_only.answer(status, printed, events)
        except state_only.Failed as failed:
            _discard(save_state_only_plan)
            log.error('the JSON preview of %s failed (exit %d), so there is no answer', stack, failed.status)
            _print_diagnostics(failed)
            return NO_ANSWER
        except BaseException:
            _discard(save_state_only_plan)
            raise
        given = _judged(stack, written, printed, events, save_state_only_plan, env=recording, cwd=cwd)
        if given != NO_ANSWER:
            words.say(f'the plan of {stack}', 'outputs', lambda: words.outputs(event_log.read(events.read_text())))
            words.say(
                f'the plan of {stack}',
                'reads-cluster',
                lambda: words.reads_cluster(stack, event_log.read(events.read_text())),
            )
        return given


def _judged(
    stack: str,
    written: state_only.Fields | state_only.Stepped,
    printed: str,
    events: Path,
    save_state_only_plan: Path | None,
    *,
    env: Mapping[str, str],
    cwd: Path | None,
) -> int:
    """Print what the preview of `stack` says an `up` would write, `written`, and return it as `plan` does."""
    match written:
        case state_only.Stepped(uncounted=found):
            _discard(save_state_only_plan)
            for step in found:
                # An old copy shares its URN with the live resource, and its id tells it apart.
                log.warning(
                    'the preview of %s plans a step its exit does not count: %s %s, id %s',
                    stack,
                    step.op,
                    step.urn,
                    step.old.get('id'),
                )
            return _reviewed(stack, printed, events, env=env, cwd=cwd)
        case state_only.Fields(changes=()):
            _discard(save_state_only_plan)
            print(f'An `up` of {stack} would write nothing.', flush=True)
            return NOTHING
        case state_only.Fields(changes=found):
            if save_state_only_plan is not None:
                try:
                    refused = guard.refused(save_state_only_plan.read_text())
                except (Refused, OSError) as exc:
                    _discard(save_state_only_plan)
                    log.error('no answer for %s: %s', stack, exc)
                    return NO_ANSWER
                if refused:
                    _discard(save_state_only_plan)
                    for operation in refused:
                        log.error('the saved plan of %s allows an `up` to %s', stack, operation)
                    return _reviewed(stack, printed, events, env=env, cwd=cwd)
            print(state_only.section(stack, found), flush=True)
            if _on_actions():
                print(
                    f"::notice::the plan of {stack} changes no resource and rewrites the stack's state",
                    flush=True,
                )
            return STATE_ONLY


def _on_actions() -> bool:
    return os.environ.get(GITHUB_ACTIONS_ENV) == 'true'


def _annotate(stack: str, events: Path) -> None:
    """Write the digest of a plan that waits for its reviewer, from the event log of the preview that planned it."""
    try:
        written = digest.text(stack, events.read_text(), digest.carried(os.environ))
        print(digest.command(stack, written), flush=True)
    except Exception as exc:  # noqa: BLE001 -- whatever stops the digest, the plan has its answer, and the reviewer the log
        log.warning('the plan of %s has no digest: %r', stack, exc)


def _print_diagnostics(failed: state_only.Failed) -> None:
    """The error and warning messages a failed JSON preview's document carries, or what stands in their way."""
    if failed.unrecorded is not None:
        log.error('%s', failed.unrecorded)
    for line in failed.diagnostics:
        print(line, flush=True)


if __name__ == '__main__':
    sys.exit(main())
