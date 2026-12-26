"""A run of one operator stack: `plan`, `up`, and everything else passed to `pulumi`.

What every run shares (framework/pulumi.md §3.3):

-   **The environment is the driver's**, set on the process it starts: the
    stack's backend and the operator passphrase, and none of the
    caller's variables that could steer `pulumi` or its backend
    (`kluster.lib.stack_environment`); and CI's Helm environment over it,
    Helm's homes under the empty directory the command line hands the run
    and none of the caller's Helm settings (`manual_run.ci_helm`).
-   **Every command starts from the forge's `main`**: a working copy behind
    it is refused before `pulumi` starts (`manual_run.require_main`).
-   **The stack is the driver's argument**, never a flag it passes through,
    nor is the program or the stack's configuration file; and a run refuses
    inside a `jj` workspace under `.claude/`, where the slots do not answer.
    The command line holds all three, and a temporary directory inside the
    checkout, before the run opens (`manual_run.preflight`).
-   **`plan` is a refreshed preview** that exits 0 when nothing is planned
    and 1 when something is. Where the refreshed preview plans no step, a
    second preview, without a refresh, reads what an `up` would write with
    no step (`kluster.lib.state_only`). **`up` refreshes, previews, asks, and
    applies**, and runs no `up` at all when nothing is planned: an `up` over
    nothing would still rewrite a committed checkpoint's timestamp and every
    ciphertext in it.
-   **Anything else goes to `pulumi`** under the same environment, but an
    `import` or a `stack import` into a stack whose state is committed, which
    would record what it brings in without the program's secret markings, and
    any command but `stack init` and `stack ls` on a stack its backend does
    not hold (`manual_run.require_held`).
-   **A ^C is `pulumi`'s to answer** (`Cli`).
-   **A stack whose state is committed** is checked for a conflicted
    checkpoint before every command, and after every command that can write
    (`checkpoint`). Every command that can write is given the ledger issue
    it is made under, refuses while a landing stands or where its
    checkpoint could not land, and lands what it wrote (`landing`); `plan`
    names a landing that stands.
-   **A stack with a gate of its own** has it applied around `plan` and `up`:
    the `state-backend` stack's, which holds a replacement of the box for
    `--force` and reads the estate's backend after every run (`appliance`).
    With `--force` or `--replace` it starts only while no `deploy` run is
    going, since one could write the backend between the box's dump and its
    delete (`Run._require_no_deploy`).
    The replacement permission the gate grants is set on the one `pulumi`
    process `up --force` starts, and removed from every other `pulumi` run of
    the stack, so a caller's shell that carries it grants nothing; so is the
    bundle `--dump-bundle` names for that replacement's dump.
"""

from __future__ import annotations

import json
import logging
import os
import shlex
import subprocess as sp
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, Protocol, cast

from kluster import conventions
from kluster.lib import Refused, bundle, pulumi_cli, stack_environment, state_only, workstation
from kluster.lib.secret import Secret
from kluster.lib.state_backend import permission
from kluster.scripts import manual_run
from kluster.scripts.dispatch import forge as dispatch_forge
from kluster.scripts.operator_stack import appliance, checkpoint, landing, progress
from kluster.scripts.operator_stack.preview import Preview, read_preview, show, show_failure

log = logging.getLogger(__name__)

#: `plan`'s answers, and `up`'s when it applies nothing.
NOTHING_PLANNED = 0
PLANNED = 1
#: A refusal, a failed preview, or a committed checkpoint that failed its
#: checks: nothing the operator can push as it stands.
FAILED = 2
#: A gated stack's answers after the run, by what the estate's backend says
#: (`appliance.Gate.backend`): it answers and lacks a stack it keeps -- a box
#: owed a restore, or a stack before its first `stack init` -- or it does not
#: answer at all. An `up` that failed keeps its own status over a backend that
#: lacks some of its stacks and serves others (`Run._settle`).
RESTORE_OWED = 3
BACKEND_SILENT = 4
#: A committed stack's answer, in place of any status but 3, when a command
#: wrote and checked its checkpoint and the checkpoint did not land: the
#: refusal names what stands and `operator-stack <stack> land --issue N`. A failed
#: check lands nothing, so the driver's own 2 never meets it; a `pulumi`
#: that answered 2 after a write that passed its checks does.
NOT_LANDED = 5

#: What makes `pulumi preview --json` print the engine's events, one JSON
#: object per line, rather than one document at the end: the variable the
#: flag's own help names. The events are what carry the steps as they are
#: planned, with the outputs a refresh or an import read.
STREAMING_JSON_ENV = 'PULUMI_ENABLE_STREAMING_JSON_PREVIEW'


class Pulumi(Protocol):
    """How the driver starts `pulumi`. Substituted in tests.

    `doing` is what a run the driver composes is doing, the phrase it logs
    before it starts the run: where it is given, the run's progress is said
    where `pulumi` does not show it (`progress`). A passed-through command,
    a query, and the preview without a refresh are given none: that
    preview's event log is the one the reading needs (`Run._unrefreshed`).
    """

    def stream(self, args: Sequence[str], *, cwd: Path, env: Mapping[str, str], doing: str | None = None) -> int:
        """Run `pulumi` with the terminal's own output, returning its exit code."""
        ...

    def events(
        self, args: Sequence[str], *, cwd: Path, env: Mapping[str, str], doing: str | None = None
    ) -> tuple[int, str]:
        """Run `pulumi` with its standard output captured and its standard error on the terminal."""
        ...

    def capture(self, args: Sequence[str], *, cwd: Path, env: Mapping[str, str]) -> str:
        """Run `pulumi` for its standard output, refused as `pulumi_cli.PulumiRefused` when it fails or outlasts its bound."""
        ...


@dataclass
class Cli:
    """The pinned `pulumi` on `PATH`, started with exactly the environment it is handed.

    **A run handed `doing` is observed** (`progress`): the refreshed preview
    always, since its standard output is the events and `pulumi` shows
    nothing of it;
    the apply only where `pulumi`'s display is not live, since a line written
    beside a live display is erased by its redraw. The wait on such a run
    ticks at `progress.INTERVAL`, on `communicate`'s own timeout, which loses
    no output when it is retried; `clock` times what the narration says.

    **A ^C is `pulumi`'s to answer** in a run handed to `stream` or `events`
    (`manual_run.started_leaving_sigint`): cancelling gracefully, it records
    the steps in flight and releases its lock.

    **A query is `pulumi_cli.run_pulumi`'s** (`capture`): bounded, and
    refused as `pulumi_cli.PulumiRefused` naming the command when it fails,
    and the backend too when it does not answer in time. The refusal never
    quotes the query's output, which carries secrets.
    """

    clock: Callable[[], float] = time.time

    def stream(self, args: Sequence[str], *, cwd: Path, env: Mapping[str, str], doing: str | None = None) -> int:
        if doing is None or progress.live(env):
            return self._run(args, cwd=cwd, env=env, stdout=None)[0]
        return self._observed(args, cwd=cwd, env=env, stdout=None, doing=doing, shown=True)[0]

    def events(
        self, args: Sequence[str], *, cwd: Path, env: Mapping[str, str], doing: str | None = None
    ) -> tuple[int, str]:
        if doing is None:
            return self._run(args, cwd=cwd, env=env, stdout=sp.PIPE)
        return self._observed(args, cwd=cwd, env=env, stdout=sp.PIPE, doing=doing, shown=False)

    def _observed(
        self, args: Sequence[str], *, cwd: Path, env: Mapping[str, str], stdout: int | None, doing: str, shown: bool
    ) -> tuple[int, str]:
        with progress.observed(doing, shown=shown, clock=self.clock) as observation:
            return self._run(
                manual_run.ahead_of_double_dash(args, observation.args),
                cwd=cwd,
                env=dict(env) | observation.env,
                stdout=stdout,
                beat=observation.beat,
            )

    @staticmethod
    def _run(
        args: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        stdout: int | None,
        beat: Callable[[], None] | None = None,
    ) -> tuple[int, str]:
        with manual_run.started_leaving_sigint(['pulumi', *args], cwd=cwd, env=env, stdout=stdout) as child:
            while True:
                try:
                    printed, _ = child.communicate(timeout=None if beat is None else progress.INTERVAL)
                except sp.TimeoutExpired:
                    assert beat is not None
                    beat()
                    continue
                return child.returncode, printed or ''

    def capture(self, args: Sequence[str], *, cwd: Path, env: Mapping[str, str]) -> str:
        return pulumi_cli.run_pulumi(args, cwd=cwd, env=env, stdin=None)


def operator_variables(stack: str, checkout: Path) -> dict[str, str]:
    """Every variable a run of operator stack `stack` is given, for `checkout` (`stack_environment.variables`).

    The passphrase is the operator passphrase, found through the chain
    (`stack_environment.operator_passphrase`); a stack under any other is
    refused, naming the census. The backend is the stack's home: the
    committed one, or the estate's, reached with the `operator` client bundle
    whose URL and three files are all read from its one slot, refused where
    the slot holds none.
    """

    def not_operator() -> str:
        raise stack_environment.EnvironmentRefused(
            f'{stack} is not an operator stack; the census holds {sorted(conventions.OPERATOR_STACKS)}'
        )

    slot = workstation.slots(checkout) / stack_environment.BUNDLE_SLOT
    url = None
    if stack_environment.home(stack) is conventions.StateHome.BACKEND:
        url = bundle.read(slot, bundle.Purpose.PULUMI)
        if url is None:
            raise stack_environment.EnvironmentRefused(
                f'no client bundle in {slot}, so there is no backend to reach the {stack} stack in: '
                '`state-backend bundle operator` writes it'
            )
    return stack_environment.variables(
        stack,
        operator=lambda: stack_environment.operator_passphrase(checkout),
        physical=not_operator,
        stack_passphrase=not_operator,
        url=url,
        bundle_dir=slot,
        checkout=checkout,
    )


def ask(question: str) -> bool:
    """A yes from the terminal; anything else, an end of input included, is a no."""
    try:
        return input(f'{question} [y/N] ').strip().lower() in {'y', 'yes'}
    except EOFError:
        return False


@dataclass
class Run:
    """One operator stack, run from one checkout."""

    stack: str
    checkout: Path
    #: The variables the stack's runs are given (`operator_variables`).
    variables: Annotated[Mapping[str, str], Secret] = field(repr=False, compare=False)
    #: The directory Helm's homes are under for every `pulumi` run of the stack
    #: (`manual_run.ci_helm`): the command line's, empty when the run opens
    #: and removed with it (`manual_run.helm_homes`).
    helm_homes: Path = field(repr=False)
    #: The checkout's repository and the forge a committed checkpoint lands
    #: through (`landing`).
    vcs: landing.Vcs = field(repr=False)
    forge: landing.Forge = field(default_factory=landing.Gh, repr=False)
    #: The ledger issue the run is made under, which every command that can
    #: write against a committed stack is given and lands its checkpoint for.
    issue: int | None = None
    pulumi: Pulumi = field(default_factory=Cli)
    confirm: Callable[[str], bool] = ask
    #: The environment the driver itself was started in, which every run
    #: inherits less what `stack_environment` decides.
    base: Annotated[Mapping[str, str], Secret] = field(
        default_factory=lambda: dict(os.environ), repr=False, compare=False
    )
    #: The stack's own gate, where it has one (`appliance`).
    gate: appliance.Gate | None = None
    #: The forge's `main` the run started from, read before a committed
    #: stack's command.
    _main: str | None = field(default=None, init=False, repr=False)
    #: What became of the landing of the checkpoint the run wrote.
    _outcome: landing.Landed | landing.NotLanded | None = field(default=None, init=False, repr=False)

    @classmethod
    def open(cls, stack: str, checkout: Path, *, helm_homes: Path, **overrides: Any) -> Run:
        """The run of `stack` from `checkout`, refused where the checkout holds no slots.

        `checkout` has passed the manual-run preflight (`manual_run.preflight`),
        which refuses a `jj` workspace under the primary checkout's `.claude/`:
        it holds no slots of its own, and is not where a checkpoint lands.
        """
        if stack == appliance.STACK and 'gate' not in overrides:
            overrides['gate'] = appliance.Gate.for_checkout(checkout)
        run = cls(
            stack=stack,
            checkout=checkout,
            variables=operator_variables(stack, checkout),
            helm_homes=helm_homes,
            vcs=overrides.pop('vcs', None) or landing.Jj(checkout),
            **overrides,
        )
        if run.committed:
            # A `file://` backend refuses a root that does not exist, and the
            # directory holds no file before the first `stack init` writes one.
            (checkout / stack_environment.CHECKPOINTS).mkdir(exist_ok=True)
        return run

    @property
    def env(self) -> dict[str, str]:
        """The environment every `pulumi` run of the stack is given, the replacement permission never among it.

        The stack's (`stack_environment.process`), with CI's Helm environment
        laid over it (`manual_run.ci_helm`): the Kubernetes provider takes
        its Helm settings from the environment, so a chart a run renders
        reads no repository, cache or configuration of the caller's.

        `up --force` grants the permission on the one `pulumi up` it starts
        (`_write`); a caller's shell that exported it grants nothing, to a
        passed-through `up` least of all. The backend read and the `git` and
        `jj` checks start processes of their own environment, which run no
        program and so act on no permission. The dump's bundle goes the same
        way: `up --force --dump-bundle` names it on that one `pulumi up`, and a
        caller's shell steers no dump.
        """
        env = manual_run.ci_helm(stack_environment.process(self.base, self.variables), self.helm_homes)
        _ = env.pop(permission.ENV, None)
        _ = env.pop(permission.DUMP_BUNDLE_ENV, None)
        return env

    @property
    def committed(self) -> bool:
        return stack_environment.home(self.stack) is conventions.StateHome.COMMITTED

    @property
    def _landing(self) -> landing.Landing:
        return landing.Landing(self.stack, self.checkout, self.vcs, self.forge)

    def plan(self) -> int:
        """Preview with a refresh, and without one where that plans no step; 0 when nothing is planned, 1 when something is.

        A gated stack answers 3 or 4 instead where the estate's backend lacks
        a stack it keeps or does not answer (`_settle`). A committed stack's
        landing that stands is named, and refuses nothing: `plan` writes nothing.
        """
        self._require_current(writes=False)
        if self.gate is not None:
            self.gate.ready()
        if (recorded := self._recorded()) is not None:
            log.warning(
                '%s stands: the checkpoint failed its checks, or a write was never checked. '
                '`operator-stack %s up --issue %s` runs the checks again: %s',
                recorded.relative_to(self.checkout),
                self.stack,
                self.issue if self.issue is not None else 'N',
                recorded.read_text().strip(),
            )
        preview = self._preview()
        if self.gate is not None:
            self.gate.report(preview)
        return self._settle(PLANNED if preview.stepped or self._unrefreshed() else NOTHING_PLANNED)

    def up(self, *, yes: bool, force: bool = False, replace: bool = False, dump_bundle: Path | None = None) -> int:
        """Preview as `plan` does, and apply what is planned once the operator agrees.

        With nothing planned no `up` runs, and the answer is `plan`'s — unless
        a committed checkpoint's record stands, in which case the `up` is what
        rewrites the file under the program's current secret markings and
        checks it again.

        A gated stack holds a create, replacement or delete of its box for
        `force`, naming what moved, and refuses a create beside a held address
        and a replacement of an adopted resource whatever it is given
        (`appliance.Gate.hold`); `replace` replaces the box whether or not
        anything moved, and grants the permission as `force` does. The
        preview `replace` makes again plans that replacement, so it is made
        with no preview without a refresh. Either is refused, before anything
        is previewed, while a `deploy` run is not over
        (`_require_no_deploy`).

        `dump_bundle` is the client bundle the replacement's dump connects
        with, in place of the slot's, which the restore and the backend read
        after the run still use. It goes with `force` or `replace`, is refused
        where the directory holds no bundle or one for another backend than the
        slot's (`permission.refuse_another_backend`, which the dump hook runs
        again), and is handed to the run beside the permission.
        """
        if (force or replace or dump_bundle is not None) and self.gate is None:
            raise Refused(
                '--force, --replace and --dump-bundle hold a replacement of the state-backend box; '
                f'the {self.stack} stack has none'
            )
        if dump_bundle is not None:
            if not (force or replace):
                raise Refused(
                    '--dump-bundle names the bundle a replacement dumps over, and goes with --force or --replace'
                )
            permission.refuse_another_backend(
                workstation.slots(self.checkout) / stack_environment.BUNDLE_SLOT, dump_bundle
            )
        self._require_current(writes=True)
        if force or replace:
            self._require_no_deploy()
        if self.gate is not None:
            self.gate.ready()
        preview = self._preview()
        urn: str | None = None
        if replace and self.gate is not None:
            urn = appliance.instance_urn(preview)
            log.info('previewing again with the box replaced: %s', urn)
            preview = self._preview(replace=urn)
        recorded = self._recorded()
        if self.gate is not None:
            held = self.gate.hold(preview, force=force or replace)
            self.gate.report(preview)
            if held is not None:
                log.error('%s', held)
                return PLANNED
        planned = preview.stepped or (not replace and self._unrefreshed())
        if not planned and recorded is None:
            log.info('nothing is planned for the %s stack; nothing to apply', self.stack)
            return self._settle(NOTHING_PLANNED)
        if planned and not yes and not self.confirm(f'apply these changes to the {self.stack} stack?'):
            log.info('nothing applied to the %s stack', self.stack)
            return PLANNED
        if not planned:
            log.info('nothing is planned, but %s stands: running up to rewrite the checkpoint and check it', recorded)
        doing = f'applying the {self.stack} stack'
        log.info('%s', doing)
        granted = {permission.ENV: permission.GRANTED} if force or replace else {}
        if dump_bundle is not None:
            granted[permission.DUMP_BUNDLE_ENV] = str(dump_bundle.resolve())
        replacing = ['--replace', urn] if urn is not None else []
        command = ' '.join(['up', *(['--force'] if force else []), *(['--replace'] if replace else [])])
        return self._finish(
            self._settle(
                self._write(
                    ['up', '--refresh', '--yes', '--skip-preview', *replacing],
                    command=command,
                    granted=granted,
                    doing=doing,
                ),
                applied=True,
            )
        )

    def passthrough(self, args: Sequence[str]) -> int:
        """`pulumi <args>` against this stack, under its environment.

        The words that name a stack, or point `pulumi` elsewhere, are the
        command line's preflight's to refuse (`manual_run.preflight`).
        """
        if not args or args[0].startswith('-'):
            issue = f'--issue {self.issue if self.issue is not None else "N"} ' if self.committed else ''
            raise Refused(
                f'name the pulumi command first, as in `operator-stack {self.stack} pulumi {issue}stack --show-urns`'
            )
        # `import` among the words wherever it stands, `stack import` and a
        # global flag's value ahead of it included (`manual_run.command_words`).
        imports = 'import' in manual_run.command_words(args)
        if self.committed and imports:
            raise Refused(
                f'the {self.stack} stack keeps its state in this repository, and `pulumi {" ".join(args)}` '
                "would record what it brings in without the program's secret markings: import through the "
                "program's `import_` option"
            )
        self._require_current(writes=True)
        manual_run.require_held(self.stack, args, checkout=self.checkout, env=self.env, ask=self.pulumi.capture)
        # A `pulumi` killed by signal N answers 128+N, as `ci-stack`'s does.
        return self._finish(manual_run.exit_status(self._write(list(args), command=shlex.join(['pulumi', *args]))))

    def land(self) -> int:
        """Land the checkpoint a run wrote and did not land: 0 once it is landing, or with nothing to land; 5 where it does not land.

        It pushes the commit on the landing's bookmark where the forge lacks
        it, and commits what the working copy holds first where no commit is
        made; it opens the pull request where none is open, and names the
        open one. Before anything is published it runs the post-write checks
        again over the working copy's checkpoint, against a fresh export and
        the configuration's secrets, and it refuses while a failed or
        unfinished check is recorded (`_recorded`), as it refuses a working
        copy behind the forge's `main` and a conflicted checkpoint.
        """
        if not self.committed:
            raise Refused(
                f"the {self.stack} stack keeps its state in the estate's backend: it has no checkpoint to land"
            )
        issue = self._issue()
        log.info("checking the working copy against the forge's main")
        main = checkpoint.require_current(self.checkout, stack_environment.checkpoint(self.checkout, self.stack))
        if (recorded := self._recorded()) is not None:
            raise Refused(
                f'{recorded.relative_to(self.checkout)} stands, so the checkpoint is not to be published: '
                f'`operator-stack {self.stack} up --issue {issue}` checks it again and lands what passes'
            )
        try:
            landed = self._landing.land(main, issue, check=self._check_again)
        except landing.VcsError as exc:
            raise manual_run.CheckRefused(f'the landing of {self.stack} cannot be read: {exc}') from exc
        except landing.NotLanded as exc:
            log.error('%s', exc)
            return NOT_LANDED
        if landed is not None:
            print(landed, flush=True)
        return NOTHING_PLANNED

    # ----------------------------------------------------------------------

    def _with_stack(self, args: Sequence[str]) -> list[str]:
        return manual_run.with_stack(args, self.stack)

    def _issue(self) -> int:
        """The ledger issue a committed stack's command that can write is made under, refused where none was given."""
        if self.issue is None:
            raise Refused(
                f'the {self.stack} stack keeps its state in this repository, and a command that can write lands its '
                f'checkpoint under the ledger issue it is made under: give it as `operator-stack {self.stack} up '
                f'--issue N`, or ahead of the words passed to pulumi, `operator-stack {self.stack} pulumi --issue N '
                '<command>`'
            )
        return self.issue

    def _require_current(self, *, writes: bool) -> None:
        """Refuse, as `manual_run.CheckRefused`, a run that may not start from this working copy.

        For every stack, a working copy behind the forge's `main`. For a
        committed stack, then a conflicted checkpoint; and for a command that
        can write, which is refused first where it names no issue, a landing
        that stands and a checkpoint that could not land (`landing`). `plan`
        names a landing that stands and goes on.
        """
        if not self.committed:
            log.info("checking the working copy against the forge's main")
            _ = manual_run.require_main(self.checkout)
            return
        issue = self._issue() if writes else self.issue
        log.info("checking the working copy against the forge's main")
        self._main = checkpoint.require_current(self.checkout, stack_environment.checkpoint(self.checkout, self.stack))
        log.info('checking for a landing of the %s checkpoint that stands', self.stack)
        try:
            stands = self._landing.standing(self._main, issue, unchecked=self._recorded() is not None)
        except landing.VcsError as exc:
            if writes:
                raise manual_run.CheckRefused(
                    f'whether a landing of {self.stack} stands cannot be read: {exc}'
                ) from exc
            log.warning('whether a landing of %s stands cannot be read: %s', self.stack, exc)
            return
        if stands is not None and not writes:
            log.warning('%s', stands)
        elif stands is not None:
            raise manual_run.CheckRefused(stands)
        if issue is not None and writes:
            self._landing.require_ready(self._main, issue)

    def _require_no_deploy(self) -> None:
        """Refuse, as `manual_run.CheckRefused`, a replacement of the box while a `deploy` run is not over, or none can say.

        What such a run writes to the backend between the box's dump and its
        delete goes with the box. It is refused whether or not the backend
        answers: a run that does not end by itself is cancelled, which makes
        it one that is over (physical/state-backend.md §7.5). A run that a
        merge starts after this reading is not seen.
        """
        log.info('reading the `deploy` runs that are not over, which takes some seconds')
        try:
            going = self.forge.deploys()
        except dispatch_forge.ForgeError as exc:
            raise manual_run.CheckRefused(
                f'whether a `deploy` run is going cannot be read, so the box is not replaced: {exc}'
            ) from exc
        if going:
            raise manual_run.CheckRefused(
                '\n'.join(
                    [
                        'the box is not replaced while a `deploy` run is not over, since what one writes after the '
                        'dump goes with the old box:',
                        *(f'    {run}' for run in going),
                        'Let each end, and run again. One that does not end by itself, as at an approval or behind a '
                        'box that is gone, is cancelled: docs/physical/state-backend.md §7.5, "Replacing the box", '
                        'has how.',
                    ]
                )
            )

    def _finish(self, code: int) -> int:
        """`code`, with what became of the landing as the run's last lines; 5 where it did not land, for any `code` but 3."""
        match self._outcome:
            case None:
                return code
            case landing.Landed() as landed:
                print(landed, flush=True)
                return code
            case landing.NotLanded() as refusal:
                log.error('%s', refusal)
                return code if code == RESTORE_OWED else NOT_LANDED

    def _settle(self, code: int, *, applied: bool = False) -> int:
        """`code`, unless the gate reads the estate's backend as owed a restore or not answering.

        A refusal or a failed check keeps its own answer: the checkpoint is
        not to be pushed, whatever the backend holds. `applied` says that
        `code` is the status of the `up` itself, where a 1 is a failure and
        not something planned. A failed one keeps its status over a backend
        that lacks some of its stacks, which a stack still to be made is
        enough for. Over an empty one the restore owed is the answer all the
        same: a run that has nothing to restore fails for that alone.
        """
        if self.gate is None or code == FAILED:
            return code
        match self.gate.backend():
            case appliance.Backend.EMPTY:
                return RESTORE_OWED
            case appliance.Backend.LACKING:
                return code if applied and code != NOTHING_PLANNED else RESTORE_OWED
            case appliance.Backend.SILENT:
                return BACKEND_SILENT if code in (NOTHING_PLANNED, PLANNED) else code
            case appliance.Backend.SERVING:
                return code

    def _preview(self, *, replace: str | None = None) -> Preview:
        """Run the refreshed preview, show what it planned, and return it.

        Read from `pulumi preview --json` with its events streamed
        (`STREAMING_JSON_ENV`), the documented machine-readable form. What the
        engine reports as it runs is an event on that standard output, the
        errors of a preview that fails among them: the messages are shown from
        the events, ahead of the refusal where it failed. An error that is no
        event `pulumi` writes to standard error, which is the terminal's: a
        passphrase or a backend it refuses, or a provider it cannot load for
        the refresh.
        """
        doing = f'previewing the {self.stack} stack with a refresh'
        log.info('%s', doing)
        replacing = ['--replace', replace] if replace is not None else []
        code, printed = self.pulumi.events(
            self._with_stack(['preview', '--refresh', '--json', *replacing]),
            cwd=self.checkout,
            env=self.env | {STREAMING_JSON_ENV: 'true'},
            doing=doing,
        )
        if code != 0:
            show_failure(printed)
            raise Refused(f'the preview of the {self.stack} stack failed (exit {code})')
        preview = read_preview(printed)
        show(preview)
        return preview

    def _unrefreshed(self) -> bool:
        """Whether an `up` would write with no step, by a second preview without a refresh, whose answer it shows.

        Made where the refreshed preview plans no step. What it reads is
        `kluster.lib.state_only`'s: a field it finds is printed under its
        resource and planned, and so is a step it plans that the refreshed
        preview did not. Its event log goes in a fresh temporary directory,
        removed on every way out the driver lives through, and holds every
        value the program does not mark secret; the command line's preflight
        has held the temporary directory outside the checkout, where `jj`
        would snapshot the log (`manual_run.preflight`). Any other exit than 0
        and a step's refusal, and a record that does not say what an `up`
        writes, refuse the run: "nothing to write" is the answer that stays
        quiet.
        """
        # The fields are read off a second preview, without a refresh, and not
        # off the refreshed one. The comparison is the program's registration
        # against the state the backend holds, and at the pinned 3.281.0 a
        # refreshed preview's old state is the provider's reading instead:
        # `preview --refresh` refreshes the base checkpoint before the program
        # runs (https://github.com/pulumi/pulumi/blob/v3.281.0/pkg/resource/deploy/deployment_executor.go#L180-L184),
        # and a refresh takes the inputs the provider's `Read` hands back
        # (https://github.com/pulumi/pulumi/blob/v3.281.0/pkg/resource/deploy/step.go#L1784-L1788),
        # so a provider that fills in or normalizes an input would read as a
        # field every `up` writes. And the JSON document of a refreshed preview
        # lists the refresh's own steps (`shouldShow`,
        # https://github.com/pulumi/pulumi/blob/v3.281.0/pkg/backend/display/display.go#L316-L336),
        # rewriting one whose refresh found a difference into an `update` or a
        # `delete` (https://github.com/pulumi/pulumi/blob/v3.281.0/pkg/backend/display/json.go#L230-L249),
        # so drift would read as a field the program changed.
        log.info(
            'the refreshed preview of %s plans no step; previewing it again without a refresh, as JSON with an event '
            'log, for the state an `up` would write with no step; it takes about as long as a preview',
            self.stack,
        )
        with tempfile.TemporaryDirectory(prefix='operator-stack-state-only-') as directory:
            events = Path(directory) / 'events.jsonl'
            # No `doing`: `--event-log` names one file, and that file is the
            # reading's, so `progress` cannot hand the run a log of its own.
            code, printed = self.pulumi.events(
                self._with_stack(state_only.arguments(events)),
                cwd=self.checkout,
                env=self.env | state_only.ENVIRONMENT,
            )
            try:
                written = state_only.answer(code, printed, events)
            except state_only.Failed as failed:
                recorded = [*failed.diagnostics, *([failed.unrecorded] if failed.unrecorded is not None else [])]
                raise Refused(
                    '\n'.join(
                        [
                            f'the preview of {self.stack} without a refresh failed (exit {failed.status}), so what an '
                            '`up` would write with no step is unknown',
                            *recorded,
                        ]
                    )
                ) from failed
            except state_only.Unreadable as exc:
                raise Refused(
                    f'the preview of {self.stack} without a refresh does not say what an `up` would write: {exc}'
                ) from exc
        match written:
            case state_only.Stepped():
                log.warning(
                    'previewed against the state the backend holds, %s plans a step the refreshed preview does not: '
                    "that state is behind what the provider reads, and an `up`'s refresh writes it",
                    self.stack,
                )
                return True
            case state_only.Fields(changes=()):
                log.info('an `up` of %s would write nothing', self.stack)
                return False
            case state_only.Fields(changes=found):
                print(state_only.section(self.stack, found), flush=True)
                return True

    def _recorded(self) -> Path | None:
        """This stack's record of a failed or unfinished check, where one stands."""
        if not self.committed:
            return None
        record = checkpoint.record(self.checkout, self.stack)
        return record if record.is_file() else None

    def _export(self) -> dict[str, Any]:
        return cast('dict[str, Any]', json.loads(self._query('stack', 'export', '--show-secrets')))

    def _query(self, *args: str) -> str:
        return self.pulumi.capture(self._with_stack(args), cwd=self.checkout, env=self.env)

    def _write(
        self,
        args: Sequence[str],
        *,
        command: str,
        granted: Mapping[str, str] | None = None,
        doing: str | None = None,
    ) -> int:
        """Run a command that can write, hold a committed checkpoint to what it may publish, and land it.

        **The record goes down before the command and comes off only when the
        checks pass.** Whatever stops the run between the write and the checks
        — a ^C, a query that fails or times out — then leaves the record
        standing, and the next `up` checks the file again rather than finding
        nothing to do.

        **A checkpoint that passed lands**, whatever `pulumi` answered, since
        the file records every step that finished (`landing.Landing.publish`);
        `command` is the driver's command, as the landing names it. What
        became of the landing is kept for the run's last lines (`_finish`).
        """
        env = self.env | dict(granted or {})
        if not self.committed:
            return self.pulumi.stream(self._with_stack(args), cwd=self.checkout, env=env, doing=doing)
        record = checkpoint.record(self.checkout, self.stack)
        if not record.is_file():
            _ = record.write_text(f'unchecked: `pulumi {" ".join(args)}` may have written the checkpoint\n')
        path = stack_environment.checkpoint(self.checkout, self.stack)
        before = path.read_bytes() if path is not None else None
        if path is not None:
            log.info('reading the %s state before the write, to check the checkpoint against', self.stack)
        started = self._export() if path is not None else None
        code = self.pulumi.stream(self._with_stack(args), cwd=self.checkout, env=env, doing=doing)
        log.info('checking the %s checkpoint', self.stack)
        findings = [
            checkpoint.Finding(str(stray.relative_to(self.checkout)), checkpoint.Kind.STRAY)
            for stray in checkpoint.strays(self.checkout, self.stack)
        ]
        path = stack_environment.checkpoint(self.checkout, self.stack)
        if path is not None:
            ended = self._export()
            rewritten = before is not None and path.read_bytes() != before
            if rewritten and before is not None and started is not None and checkpoint.same_deployment(started, ended):
                _ = path.write_bytes(before)
                log.info('the deployment is unchanged; %s keeps the bytes it had', path.relative_to(self.checkout))
            findings += self._findings(path, started, ended)
        if self._refused(findings):
            return FAILED
        if path is not None:
            assert self._main is not None and self.issue is not None, 'a committed write starts after its checks'
            try:
                self._outcome = self._landing.publish(self._main, self.issue, command=command, status=code)
            except landing.NotLanded as refusal:
                self._outcome = refusal
        return code

    def _refused(self, findings: Sequence[checkpoint.Finding]) -> bool:
        """Whether the checkpoint is refused: each finding logged and recorded; the record taken off where there is none."""
        record = checkpoint.record(self.checkout, self.stack)
        if not findings:
            record.unlink(missing_ok=True)
            return False
        _ = record.write_text(''.join(f'{finding}\n' for finding in findings))
        for finding in findings:
            log.error('%s', finding)
        log.error(
            'the %s checkpoint must not be pushed as it stands. Mark each property above secret in the program, '
            'move each stray file out of the checkout, and run `operator-stack %s up --issue %s`: it checks again '
            'even with nothing planned while %s stands.',
            self.stack,
            self.stack,
            self.issue if self.issue is not None else 'N',
            record.relative_to(self.checkout),
        )
        return True

    def _check_again(self) -> None:
        """Run the post-write checks over the checkpoint as it stands, against a fresh export; refused where they find anything."""
        log.info('checking the %s checkpoint again, against a fresh export of its state', self.stack)
        path = stack_environment.checkpoint(self.checkout, self.stack)
        findings = [
            checkpoint.Finding(str(stray.relative_to(self.checkout)), checkpoint.Kind.STRAY)
            for stray in checkpoint.strays(self.checkout, self.stack)
        ]
        if path is not None:
            findings += self._findings(path, None, self._export())
        if self._refused(findings):
            raise Refused(f'the {self.stack} checkpoint failed its checks, and is not landed')

    def _findings(
        self, path: Path, started: Mapping[str, Any] | None, ended: Mapping[str, Any]
    ) -> list[checkpoint.Finding]:
        """What the checkpoint would publish that it must not: secret values in the clear, and declared-secret properties in the clear.

        The secrets searched for are the configuration's and the state's
        both before and after the command: a value whose only marking the
        command removed — a provider release that stops marking a field, a
        `stack import` of an edited export — is secret before it and plain
        after it.
        """
        document = cast('dict[str, Any]', json.loads(path.read_text()))
        config = cast('dict[str, Any]', json.loads(self._query('config', '--show-secrets', '--json') or '{}'))
        secrets = checkpoint.config_secrets(config) | checkpoint.export_secrets(ended)
        if started is not None:
            known = set(secrets.values())
            for where, value in checkpoint.export_secrets(started).items():
                if value not in known:
                    secrets[f'{where} before the command'] = value
        return checkpoint.cleartext(document, secrets) + checkpoint.undeclared(document)
