"""`drill`: the command line.

    drill rebuild            resume at the first step not recorded as a pass, and run on
    drill rebuild <step>     run one step again from its first part: 0 to 9, or `pass`
    drill rebuild --loss     the run after an actual loss of every control plane

`--loss` starts the record of such a run, and every later run goes by the
record, whether it is given the flag again or not. A record of one kind of run
is never gone on with as the other.

`--legacy-context` names the legacy cluster whose sealing keys step 8 carries,
by its context in the workstation's `$XDG_CONFIG_HOME/kube/config`. Without it
no legacy cluster is read and no key is carried, and the run says at its
opening which values stay closed. No record keeps it, so a run gone on from
later is given it again.

Run as `mise x -- uv run drill rebuild` from the root of the checkout that
holds `.credentials/`, as every command of operations.md §3.5 is. Before
anything else, the manual-run preflight refuses a run under a `.claude/`
directory, where `jj` workspaces live, since the slots do not answer there and
the run's directory would be the workspace's; and a temporary directory inside
the checkout (`manual_run.preflight`).
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from pathlib import Path

from kluster.lib import Refused, workstation
from kluster.scripts import manual_run
from kluster.scripts.credentials import oci_recovery, pulumi_config
from kluster.scripts.drill import record, steps
from kluster.scripts.drill.record import Verdict
from kluster.scripts.drill.tools import Exec, Session, shell

#: Every step that ran passed.
DONE = 0
#: A step ended on a failure, or on a reading that is no reading.
STOPPED = 1
#: Refused: before any command of the step ran, or by a refusal no step
#: records as its verdict.
REFUSED = 2


def _legacy_context(value: str) -> str:
    """The context `value` names; `none` is refused here, where it would otherwise be looked up as a context."""
    if value == 'none':
        raise argparse.ArgumentTypeError('it names a context; leave the option out to carry no legacy key')
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='drill',
        description='Run the drills of operations.md §4 that a script runs: today the whole-cluster rebuild, §3.5.',
    )
    commands = parser.add_subparsers(dest='command', required=True)
    rebuild = commands.add_parser(
        'rebuild',
        help='operations.md §3.5, step by step',
        description=(
            'Run operations.md §3.5: with no step, from the first step `.claude/drill/run.json` does not record as a '
            'pass, on through the rest until one does not pass; with a step, that step alone, from its first part. '
            'Each step writes `.claude/drill/step-<step>.log`. What the operator gives is asked for in step 0, ahead of '
            'anything that stops, or at the start of a run gone on from later; after that the run asks only where '
            'something failed. After an actual loss of every control plane, the run is started with `--loss`.'
        ),
    )
    _ = rebuild.add_argument('step', nargs='?', choices=[step.key for step in steps.SEQUENCE])
    _ = rebuild.add_argument(
        '--loss',
        action='store_true',
        help=(
            'start the run after an actual loss, which OCI has to answer for: every instance the state records has '
            'ended. The record keeps it, so a run gone on from later needs no flag'
        ),
    )
    _ = rebuild.add_argument(
        '--legacy-context',
        type=_legacy_context,
        metavar='<context>',
        help=(
            "the legacy cluster's context in the workstation's $XDG_CONFIG_HOME/kube/config, whose sealing keys "
            'step 8 carries; '
            'given to each run until it has. Without it no legacy cluster is read and no key of one is carried'
        ),
    )
    return parser


def _ask(question: str) -> str | None:
    try:
        return input(f'{question} ')
    except (EOFError, KeyboardInterrupt):
        # An end of input, or a ^C at the prompt, is no answer: the part that
        # asked stops as it stops for any answer it cannot take.
        return None


def _say(text: str) -> None:
    print(text, flush=True)


def rebuild(
    checkout: Path,
    step: str | None,
    *,
    loss: bool = False,
    base: Mapping[str, str],
    helm: Path,
    ask: steps.Ask = _ask,
    say: Callable[[str], None] = _say,
    exec: Exec = shell,  # noqa: A002 -- the name `Session` gives the same field
    physical: Callable[[], str] = oci_recovery.slot_passphrase,
    require_main: Callable[[Path], None] = manual_run.require_main,
    forge_main: Callable[[Path], str] = manual_run.forge_main,
    configure: Callable[[steps.Context], None] = lambda _: None,
    sitting: steps.Sitting | None = None,
) -> int:
    """Run `step`, or resume at the first step not recorded as a pass and run on; an exit of `DONE`, `STOPPED` or `REFUSED`.

    `loss` starts the run after an actual loss where nothing is recorded, and
    over the record of a deliberate one goes on with nothing: it offers to
    stand that run down.

    `configure` adjusts each step's context before its first part runs, as a
    case points the client configurations into its own directory. `sitting`
    is what the run holds across its steps, and what runs beside them ends
    with the run.
    """
    directory = checkout / record.DIRECTORY
    kept = record.Record.open(directory)
    environments = manual_run.Environments(base=base, helm=helm, physical=physical)
    sitting = sitting or steps.Sitting()

    @contextmanager
    def taking(key: str) -> Generator[steps.Context]:
        """The context of step `key`, with its transcript open."""
        with record.Transcript(directory / f'step-{key}.log') as transcript:
            context = steps.Context(
                checkout=checkout,
                record=kept,
                session=Session(checkout=checkout, transcript=transcript, environments=environments, exec=exec),
                ask=ask,
                say=say,
                require_main=require_main,
                forge_main=forge_main,
                sitting=sitting,
            )
            configure(context)
            yield context

    if loss and kept.mode is record.RunMode.DELIBERATE:
        stands_at = next((each.key for each in steps.SEQUENCE if kept.verdict(each.key) is not Verdict.PASS), None)
        with taking(stands_at or steps.PASS_READINGS_KEY) as context:
            steps.stand_down_ahead_of_a_loss(context)
        return REFUSED
    mode = kept.begin(record.RunMode.LOSS if loss else record.RunMode.DELIBERATE)
    if step is not None:
        at = next(index for index, each in enumerate(steps.SEQUENCE) if each.key == step)
        chosen = [steps.SEQUENCE[at]]
        started = [each.key for each in steps.SEQUENCE[1:] if kept.times(each.key)[0] is not None]
        if at == 0 and started:
            say(
                f'step 0 is not run again once step {started[0]} has started: its freeze and its baselines are what '
                'that step stood on. '
                + (
                    'After an actual loss the way is forward only from there.'
                    if mode is record.RunMode.LOSS
                    else f'A step that stops before an instance has ended offers `{steps.STAND_DOWN}`, which gives '
                    'everything back and leads to step 0 again; from there on the way is forward only.'
                )
                + ' `drill rebuild` resumes where the run stands, and `drill rebuild <n>` runs a later step again.'
            )
            return REFUSED
        owed = next((each.key for each in steps.SEQUENCE[:at] if kept.verdict(each.key) is not Verdict.PASS), None)
        if owed is not None:
            say(
                f'step {step} runs by name only once every step before it is recorded as a pass, since it stands on '
                f'what they did, and step {owed} is not. The run after an actual loss starts as `drill rebuild --loss`.'
            )
            return REFUSED
        done = next((each for each in (steps.LOSS, step) if kept.verdict(each) is Verdict.PASS), None)
        if step in steps.UP_TO_THE_REBUILD and done is not None:
            why = 'the instances have ended, and the way is forward only' if done == steps.LOSS else 'its work is done'
            say(
                f'step {step} does not run by name once step {done} has passed: {why}. `drill rebuild` goes on from '
                'where the run stands.'
            )
            return REFUSED
    else:
        pending = [each for each in steps.SEQUENCE if kept.verdict(each.key) is not Verdict.PASS]
        if not pending:
            say(f'every step of the rebuild is recorded as a pass. {steps.KEEP_THEN_DELETE}')
            return DONE
        chosen = pending
    sitting.ahead = tuple(each.key for each in chosen)
    try:
        for each in chosen:
            with taking(each.key) as context:
                verdict = _step(context, each, mode, again=step is not None, first=each is chosen[0])
            if verdict is None:
                return REFUSED
            if verdict is not Verdict.PASS:
                return STOPPED
        return DONE
    finally:
        sitting.end()


def _step(
    context: steps.Context, step: steps.Step, mode: record.RunMode, *, again: bool, first: bool
) -> Verdict | None:
    """Run `step`, by the parts a run in `mode` has, from its first part not recorded as passed, or from its first where `again`; None where refused.

    The `first` step of a run starts by having what the run lacks of the opening.
    """
    context.note(f'step {step.key}: {step.title}')
    try:
        context.require_main(context.checkout)
    except manual_run.CheckRefused as exc:
        context.note(f'refused before any command ran: {exc}')
        # What an earlier stop left frozen is given back from no working copy.
        if step.on_stop is not None:
            step.on_stop(context)
        return None
    if again:
        context.record.forget(step.key)
    context.record.started(step.key, record.now())
    passed = context.record.passed_parts(step.key)
    parts = [part for part in step.parts_of(mode) if part.name not in passed]
    for part in [*([steps.Part(AT_START, steps.at_start)] if first else []), *parts]:
        context.note(f'-- {part.name}')
        if part.name != AT_START:
            steps.keep_recorder(context, step.key)
        verdict = _act(context, part)
        if verdict is not Verdict.PASS:
            context.note(f'step {step.key} stops at {part.name}: {verdict}')
            context.record.ended(step.key, verdict, record.now())
            if step.on_stop is not None:
                step.on_stop(context)
            return verdict
        if part.name != AT_START:
            context.record.part_passed(step.key, part.name)
    context.note(f'step {step.key}: pass')
    context.record.ended(step.key, Verdict.PASS, record.now())
    return Verdict.PASS


#: What a run does ahead of its first part, which no record keeps: the next run does it again.
AT_START = 'at the start'


def _act(context: steps.Context, part: steps.Part) -> Verdict:
    """The verdict `part` ends on, a refusal or a ^C among them."""
    try:
        return part.act(context)
    except (pulumi_config.MachineRefused, manual_run.NoBackend) as exc:
        # `physical`'s passphrase, or another a `pulumi` run needs, that this
        # machine cannot give; or a backend the drill's environment does not
        # name.
        context.note(str(exc))
        return Verdict.FAIL
    except Refused as exc:
        # A reading the part stands on that was not had: of the cluster, or of
        # what a stack declares.
        context.note(str(exc))
        return Verdict.NO_READING
    except KeyboardInterrupt:
        # A ^C between commands: a command that was running answers it itself
        # (`tools.shell`), so this is the drill's own, and the step stops as
        # for any other stop, saying what it leaves.
        context.note(f'interrupted at {part.name}')
        return Verdict.FAIL


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
    args = build_parser().parse_args(argv)
    try:
        checkout = workstation.repo_root()
        manual_run.preflight(checkout)
        with manual_run.helm_homes(prefix='drill-helm-') as helm:
            sitting = steps.Sitting(legacy=args.legacy_context)
            return rebuild(checkout, args.step, loss=args.loss, base=dict(os.environ), helm=helm, sitting=sitting)
    except Refused as exc:
        print(exc, file=sys.stderr)
        return REFUSED
