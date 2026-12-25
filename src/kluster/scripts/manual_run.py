"""What a run a person starts with this repository's tools shares with a CI job's (framework/pulumi.md §3.3, §3.4).

A CI job starts from a fresh checkout of the forge's `main`, under a runner
whose home holds no Helm configuration, with the stack's own passphrase and
the estate's backend set on the step that runs `pulumi`. A run started on a
workstation has none of these for free, and each tool that starts one takes
them from here:

-   **`preflight`**: what a run may not start from or with, checked once at
    a tool's entry, ahead of anything the run makes: a checkout under
    `.claude/`, a temporary directory inside the checkout, and a word passed
    through to `pulumi` that names a stack (`stack_word`) or points it
    elsewhere (`elsewhere_word`). Every temporary directory a tool makes
    after it is a plain one. `require_plain_temporary` is the check of that
    directory alone.
-   **`primary`**: the checkout that holds the slots, for a run started in
    another workspace of the same repository.
-   **`require_main`**: the working copy holds the forge's current `main`;
    `forge_main` also answers that `main`'s commit. A run from an older one
    plans against older code, and for a stack whose state is committed,
    against an older checkpoint too.
-   **`ci_helm`**: the environment a child is started with carries none of
    the caller's Helm settings, and Helm's homes are under a directory of
    the run's own (`helm_homes`), empty when the run starts. Left to the
    caller's, a repository that a workstation's `repositories.yaml` names
    with no cache reaches every chart a preview renders; CI's runner has
    neither.
-   **`Environments`**: the environment of a `pulumi` run against a stack CI
    deploys, chosen per stack by `stack_environment.variables`, the one
    place that maps a stack to its passphrase, under `ci_helm`. A run
    whose environment names no backend is refused (`NoBackend`).
-   **`require_held`**: a passed-through command on a stack the backend does
    not hold is refused with what brings the stack there, ahead of the empty
    one `pulumi` offers to make on a terminal.
-   **`attached`**: a command on the operator's terminal, its standard
    input, output and error the terminal's, with a ^C left to it.
-   **`started_leaving_sigint`**: a child started with a ^C left to it:
    the tool ignores SIGINT while it waits, and the child starts with it
    at its default, whether the child is attached to the terminal or its
    output is read. `attached` starts its command this way.
-   **`stack_word`**: a word of a passed-through `pulumi` command that names
    a stack, which a tool that runs one stack refuses; and `elsewhere_word`,
    one that points `pulumi` at another program or configuration.

Each is a step of its own, and none implies another.
"""

from __future__ import annotations

import contextlib
import shlex
import shutil
import signal
import subprocess as sp
import tempfile
from collections.abc import Callable, Generator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Protocol

from kluster.lib import Refused, pulumi_cli, stack_environment
from kluster.lib.secret import Secret
from kluster.scripts.credentials import oci_recovery, pulumi_config

#: Where the forge's `main` is read from, as `git ls-remote` names it.
REMOTE = 'origin'
MAIN = 'refs/heads/main'

#: How many seconds one `git` or `jj` query may take; one that takes longer is
#: stopped, and the run refused. `ls-remote` talks to the forge.
TIMEOUT = 60

#: The prefixes of the caller's variables that steer Helm: Helm's own, read
#: by the CLI and by the SDK the Kubernetes provider embeds (`helmcli.New()`),
#: and the provider's overrides of the SDK's paths and driver.
HELM_STEERING = ('HELM_', 'PULUMI_K8S_HELM_')

#: The variables that put Helm's homes somewhere, each a directory under the
#: run's own, by the name `ci_helm` gives it. Every path Helm keeps --
#: `repositories.yaml`, the repository cache, the registry configuration,
#: the plugins -- defaults to one under them.
HELM_HOMES = {'HELM_CONFIG_HOME': 'config', 'HELM_CACHE_HOME': 'cache', 'HELM_DATA_HOME': 'data'}


def spelled(*commands: Sequence[str]) -> str:
    """The commands that clear a refusal, as its sentence names them: each in backticks, in the order they run."""
    return ', then '.join(f'`{shlex.join(command)}`' for command in commands)


class CheckRefused(Refused):
    """A run by hand may not start: from this working copy, or with these words.

    Where commands clear it, the message names them, as a reader runs them
    (`spelled`).
    """


# --------------------------------------------------------------------------
# What a run may not start from, or with.
# --------------------------------------------------------------------------


def preflight(checkout: Path, *, passthrough: tuple[str, Sequence[str]] | None = None) -> None:
    """Refuse, as `CheckRefused`, a run by hand that may not start from `checkout`, or with the words it passes through.

    Every tool that runs a stack by hand calls it once, at its entry, before
    it makes anything. In this order, it refuses:

    -   a checkout under a `.claude/` directory, which is where `jj`
        workspaces live: the slots do not answer there;
    -   in `passthrough`, a tool's stack and the words it passes through to
        `pulumi` against it, a word that names a stack (`stack_word`) or
        points `pulumi` at another program or configuration
        (`elsewhere_word`). A tool that passes no words through gives none;
    -   a temporary directory (`tempfile.gettempdir`, which `TMPDIR` sets)
        inside the checkout, where `jj` would snapshot whatever a run
        writes there: Helm's homes, a preview's event log. Every temporary
        directory a tool makes is under it, so none is checked again.
    """
    if '.claude' in checkout.absolute().parts:
        raise CheckRefused(
            f'{checkout} is under a .claude/ directory, which is where jj workspaces live: the slots do not answer '
            'there. Run from the checkout that holds .credentials/.'
        )
    if passthrough is not None:
        stack, args = passthrough
        if (word := stack_word(args)) is not None:
            raise CheckRefused(f'`{word}` names a stack, or may: this run is against {stack} alone')
        if (word := elsewhere_word(args)) is not None:
            raise CheckRefused(
                f'`{word}` points pulumi at another program or configuration: this run is of the program in '
                f"{checkout}, under the {stack} stack's own configuration"
            )
    require_plain_temporary(checkout)


def require_plain_temporary(checkout: Path) -> None:
    """Refuse, as `CheckRefused`, a temporary directory (`tempfile.gettempdir`) inside `checkout`."""
    temporary = Path(tempfile.gettempdir())
    if temporary.resolve().is_relative_to(checkout.resolve()):
        raise CheckRefused(
            f'the temporary directory {temporary} is inside {checkout}, where `jj` would snapshot what a run '
            'writes there: set TMPDIR outside the checkout'
        )


# --------------------------------------------------------------------------
# The working copy holds the forge's main.
# --------------------------------------------------------------------------


def require_main(checkout: Path) -> None:
    """The forge's `main`, read without writing a ref, must be an ancestor of the working copy (`forge_main`)."""
    _ = forge_main(checkout)


def forge_main(checkout: Path) -> str:
    """The commit of the forge's `main`, read without writing a ref, refused unless it is an ancestor of the working copy.

    `git merge-base --is-ancestor` answers 0 when it is, 1 when it is not, and
    128 when the commit is not in this repository at all — the forge's `main`
    never fetched. Every answer but 0 is a refusal, and the remedy is the
    step that is missing. A forge that cannot be read is a refusal too: a
    run that cannot say which `main` is current does not start.
    """
    listed = _out(['git', 'ls-remote', REMOTE, MAIN], checkout, what="reading the forge's main")
    fields = listed.split()
    if not fields:
        raise CheckRefused(f'`git ls-remote {REMOTE} {MAIN}` names no commit, so there is no main to start from')
    forge_main = fields[0]
    head = working_copy(checkout)
    answer = _run(
        ['git', 'merge-base', '--is-ancestor', forge_main, head],
        checkout,
        what="comparing the working copy with the forge's main",
    )
    # Onto the forge's main as the remote bookmark names it, which is what was
    # checked: a local `main` that does not track it would leave the working
    # copy where it is.
    rebase = ('jj', 'rebase', '-b', '@', '-d', f'main@{REMOTE}')
    if answer.returncode == 1:
        raise CheckRefused(
            f"the forge's main ({forge_main[:12]}) is fetched but the working copy is not on it: "
            f'{spelled(rebase)}, then run again'
        )
    if answer.returncode != 0:
        raise CheckRefused(
            f"the forge's main ({forge_main[:12]}) is not in this repository: "
            f'{spelled(("jj", "git", "fetch"), rebase)}, then run again'
        )
    return forge_main


def working_copy(checkout: Path) -> str:
    """The commit the working copy is: `jj`'s `@` in a `jj` checkout, git's `HEAD` in a plain clone.

    `jj` snapshots the working copy first, as every `jj` command does, and
    refuses one that is stale — one whose `@` another workspace rewrote, by a
    rebase or by a fetch that abandoned what `@` sat on. The files on disk are
    then not `@`'s, and they are what the run reads, so a stale working copy
    is refused here rather than read past.
    """
    if (checkout / '.jj').is_dir():
        command = ['jj', 'log', '--no-graph', '-r', '@', '-T', 'commit_id']
    else:
        command = ['git', 'rev-parse', 'HEAD']
    return _out(command, checkout, what='reading the working copy').strip()


def primary(checkout: Path) -> Path:
    """The primary checkout of the repository `checkout` is a workspace of: `checkout` itself where it is the primary.

    The primary is the workspace `jj` names `default`, which `jj git init`
    and `jj git clone` make, and which holds the repository every other
    workspace shares. `jj` records where each workspace stands, so the
    answer does not depend on where `checkout` does. It is asked without a
    snapshot, so neither working copy is written to the repository. A clone
    `jj` holds no workspace in is its own primary, as `working_copy` reads
    it, wherever it stands.
    """
    if not (checkout / '.jj').is_dir():
        return checkout
    command = ['jj', '--ignore-working-copy', 'workspace', 'root', '--name', 'default']
    return Path(_out(command, checkout, what='finding the primary checkout').strip())


def _run(command: Sequence[str], cwd: Path, *, what: str) -> sp.CompletedProcess[str]:
    """`command`, run to an exit of its own, whatever that is; refused where it does not start or outlasts `TIMEOUT`."""
    try:
        return sp.run(list(command), cwd=cwd, capture_output=True, text=True, timeout=TIMEOUT, check=False)
    except sp.TimeoutExpired as exc:
        raise CheckRefused(
            f'{what} failed: `{" ".join(command)}` did not finish within {TIMEOUT}s and was stopped'
        ) from exc
    except OSError as exc:
        raise CheckRefused(f'{what} failed: `{" ".join(command)}` did not start: {exc}') from exc


def _out(command: Sequence[str], cwd: Path, *, what: str) -> str:
    """What `command` prints; refused, quoting its standard error, where it exits with anything but 0."""
    completed = _run(command, cwd, what=what)
    if completed.returncode != 0:
        raise CheckRefused(f'{what} failed: `{" ".join(command)}`: {completed.stderr.strip() or completed.returncode}')
    return completed.stdout


# --------------------------------------------------------------------------
# CI's Helm environment.
# --------------------------------------------------------------------------


def ci_helm(base: Mapping[str, str], directory: Path) -> dict[str, str]:
    """`base` less every variable that steers Helm, with Helm's homes under `directory`.

    `directory` is the run's own, made empty for it and removed with it, so
    Helm finds no configuration, no repository and no cache there that the
    run did not write: what a CI runner's empty home gives a job. The caller's
    Helm variables go as well as its homes, because a variable that names one
    path outright -- `HELM_REPOSITORY_CONFIG`, or the provider's
    `PULUMI_K8S_HELM_REPOSITORY_CACHE` -- wins over the home that path would
    otherwise be under.
    """
    kept = {name: value for name, value in base.items() if not name.startswith(HELM_STEERING)}
    return kept | {name: str(directory / under) for name, under in HELM_HOMES.items()}


@contextlib.contextmanager
def helm_homes(*, prefix: str) -> Generator[Path]:
    """A directory of the run's own for Helm's homes: empty, and removed on the way out.

    It is in the temporary directory, which `preflight` has held outside the
    checkout. The directory goes on every way out the caller lives through;
    a caller ended by a signal it does not handle (SIGKILL, SIGTERM, a
    hang-up) leaves it in the temporary directory.
    """
    directory = Path(tempfile.mkdtemp(prefix=prefix))
    try:
        yield directory
    finally:
        shutil.rmtree(directory, ignore_errors=True)


# --------------------------------------------------------------------------
# The environment of a `pulumi` run, per stack.
# --------------------------------------------------------------------------

#: The variable that names a passphrase file, which `pulumi` refuses beside
#: `PULUMI_CONFIG_PASSPHRASE`, and which a caller's shell may export.
PASSPHRASE_FILE_ENV = 'PULUMI_CONFIG_PASSPHRASE_FILE'


class NoBackend(stack_environment.EnvironmentRefused):
    """A `pulumi` run's environment names no backend, so `pulumi` would fall back to the one its own login names."""


@dataclass
class Environments:
    """The environment of each command a run starts: the caller's own, per stack for `pulumi`, under CI's Helm.

    `base` is the environment `mise x` started the caller with, whose
    `PULUMI_CONFIG_PASSPHRASE` is the stack passphrase and whose
    `PULUMI_BACKEND_URL` is the estate's backend, both from the checkout's
    slots. `helm` is the run's own directory for Helm's homes, empty when
    the run starts (`helm_homes`).
    """

    base: Annotated[Mapping[str, str], Secret] = field(repr=False, compare=False)
    helm: Path
    #: Where `physical`'s passphrase is read: its workstation slot, refused
    #: with the command that fills it where it holds none.
    physical: Callable[[], str] = oci_recovery.slot_passphrase

    def backend(self) -> pulumi_config.BackendEnvironment:
        passphrase = self.base.get(stack_environment.PASSPHRASE_ENV)
        return pulumi_config.BackendEnvironment(
            passphrase=(lambda: passphrase) if passphrase else None, physical=self.physical
        )

    def pulumi(self, stack: str) -> dict[str, str]:
        """The environment of a `pulumi` run against `stack`; `NoBackend` where it names no backend.

        `physical`'s passphrase where the stack is `physical`, the caller's
        stack passphrase for every other stack CI deploys, and never a
        passphrase file of the caller's, which `pulumi` would refuse beside
        the passphrase. An empty `PULUMI_BACKEND_URL` is none: it is what
        `mise.toml` renders where the checkout holds no backend slot.
        """
        own = {name: value for name, value in self.base.items() if name != PASSPHRASE_FILE_ENV}
        env = ci_helm(own | self.backend().variables(stack), self.helm)
        if not env.get(stack_environment.BACKEND_URL_ENV):
            raise NoBackend(
                f'the environment of a run against {stack} names no {stack_environment.BACKEND_URL_ENV}, so '
                "`pulumi` would fall back to the backend its own login names. `mise x` sets it from the checkout's "
                'state-backend slot: run through `mise x`, from the checkout that holds .credentials/'
            )
        return env

    def tool(self) -> dict[str, str]:
        """The environment of every other command."""
        return ci_helm(self.base, self.helm)


# --------------------------------------------------------------------------
# The backend holds the stack.
# --------------------------------------------------------------------------


#: The commands that may run against a stack its backend does not hold, by the
#: words they open with: the one that makes it, and the one that reads which
#: stacks the backend serves, on which the way to bring it back turns
#: (`pulumi_config.Stack.restore_or_create`).
NEED_NO_STACK = (['stack', 'init'], ['stack', 'ls'])


class Query(Protocol):
    """How a bounded `pulumi` query is made: its standard output, or a refusal where it fails."""

    def __call__(self, args: Sequence[str], /, *, cwd: Path, env: Mapping[str, str]) -> str: ...


def query(args: Sequence[str], *, cwd: Path, env: Mapping[str, str]) -> str:
    """`pulumi_cli.run_pulumi`, given nothing on its standard input."""
    return pulumi_cli.run_pulumi(args, cwd=cwd, env=env, stdin=None)


def require_held(
    stack: str, args: Sequence[str], *, checkout: Path, env: Mapping[str, str], ask: Query = query
) -> None:
    """Refuse, as `CheckRefused`, a passed-through command on a stack that the backend in `env` does not hold.

    On a terminal `pulumi` offers to make a stack it does not find, for a read
    as for an `up`, and one ENTER takes the offer. The offer says nothing of a
    restore, which an empty stack is in the way of. What makes `pulumi` offer
    is what makes it ask before an `up` and draw its live display
    (`cmdutil.Interactive`), so no switch turns off the offer alone, and the
    question is asked here, before `pulumi` has the terminal.

    A command that needs no stack is let through unasked (`NEED_NO_STACK`),
    recognized only where its words open the command: a flag's value written
    as a word of its own ahead of them is taken for a command, and refused.
    A backend that cannot be read is `ask`'s refusal, which says so and
    nothing of the stack.
    """
    if command_words(args)[:2] in NEED_NO_STACK:
        return
    held = pulumi_config.Stack.stack_names(ask(['stack', 'ls', '--json'], cwd=checkout, env=env))
    if stack not in held:
        backend = pulumi_cli.backend_named(env.get(stack_environment.BACKEND_URL_ENV))
        raise CheckRefused(
            f'{backend} holds no {stack} stack. {pulumi_config.Stack(name=stack, directory=checkout).restore_or_create}'
        )


# --------------------------------------------------------------------------
# A command on the operator's terminal.
# --------------------------------------------------------------------------


def attached(argv: Sequence[str], *, env: Mapping[str, str], cwd: Path) -> int:
    """Run `argv` on the terminal, its standard streams this process's, and return its exit.

    A ^C is the command's to answer (`started_leaving_sigint`). A command
    killed by signal N exits 128+N, as a shell reports it, rather than
    `subprocess`'s -N, which a caller's own `sys.exit` would turn into 256-N
    (`exit_status`). A command not found raises `FileNotFoundError`, as
    `subprocess` does.
    """
    with started_leaving_sigint(argv, cwd=cwd, env=env) as child:
        return exit_status(child.wait())


def exit_status(code: int) -> int:
    """`subprocess`'s return code as the exit status a shell reports: 128+N for a child killed by signal N."""
    return 128 - code if code < 0 else code


@contextlib.contextmanager
def started_leaving_sigint(
    argv: Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
    stdin: int | None = None,
    stdout: int | None = None,
    stderr: int | None = None,
) -> Generator[sp.Popen[str]]:
    """Start `argv` with a ^C left to it, and yield it; leaving the block waits for it.

    **A ^C is the child's to answer.** The terminal sends SIGINT to the
    whole foreground process group, the child included, and `pulumi`
    answers the first one by cancelling gracefully: it finishes the steps in
    flight, records them, and releases its lock. So in the block this
    process ignores SIGINT, and waits for the child rather than killing it
    partway through that cancel, as `subprocess` does a quarter of a second
    after a `KeyboardInterrupt`. The child gets SIGINT back at its default
    before it starts, since an ignored disposition is inherited across
    `exec`: a program that installs no handler of its own would otherwise
    never see the ^C. The disposition this process had is restored when
    the block ends, and when the start raises.

    The streams are the caller's: none for a child attached to the terminal,
    pipes for one whose output is read. Text is decoded as `text=True` does.
    """
    previous = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        with sp.Popen(
            list(argv),
            cwd=cwd,
            env=dict(env),
            stdin=stdin,
            stdout=stdout,
            stderr=stderr,
            text=True,
            preexec_fn=_default_sigint,
        ) as child:
            yield child
    finally:
        _ = signal.signal(signal.SIGINT, previous)


def _default_sigint() -> None:
    """In a child about to `exec`: SIGINT back at its default, whatever disposition it inherited."""
    _ = signal.signal(signal.SIGINT, signal.SIG_DFL)


# --------------------------------------------------------------------------
# A passed-through command that names a stack.
# --------------------------------------------------------------------------


def stack_word(args: Sequence[str]) -> str | None:
    """The first word of a passed-through `pulumi` command that names a stack, or may; None where none does.

    A tool that runs one stack takes it as its own argument and adds it, so a
    word that names a stack is refused rather than overridden: a caller who
    wrote one meant some other stack. Such a word is `--stack` in either
    spelling, a single-dash cluster holding an `s` -- `-s dev`, `-sdev` and
    `-ys dev` all reach the `-s` shorthand -- and, in a `config` command, a
    `--dest` or a cluster holding its `-d` shorthand: `config copy` (alias
    `cp`) names the stack it copies into with it. Only the words ahead of a
    `--` are read, past which a word is an argument rather than a flag.

    **The `config` command is found among its words wherever it stands**,
    since `pulumi` takes a flag anywhere among them, global ones ahead of the
    command included. A flag's value written as a word of its own
    (`--color never`) is among the words too, because which flags take a
    value is `pulumi`'s to know. And the destination is refused under any
    `config` subcommand rather than under a list of `copy`'s names, so an
    alias a release adds does not reopen it: no other `config` subcommand
    takes either flag.
    """
    copies = 'config' in command_words(args)
    for arg in _flags(args):
        if (
            _short_cluster(arg, 's')
            or _long(arg, '--stack')
            or (copies and (_short_cluster(arg, 'd') or _long(arg, '--dest')))
        ):
            return arg
    return None


def elsewhere_word(args: Sequence[str]) -> str | None:
    """The first word of a passed-through `pulumi` command that points it at another program or configuration.

    `-C`/`--cwd` runs `pulumi` as if started in another directory, so on
    whatever program and stack files that directory holds, which the main
    check of this checkout says nothing about; `--config-file` reads a
    stack's configuration from another file, another stack's among them; and
    `--client` points the engine at a language host already running, so the
    program is whatever that host runs. A single-dash cluster holding a `C`
    reaches the `-C` shorthand. Only the words ahead of a `--` are read.
    """
    for arg in _flags(args):
        if _short_cluster(arg, 'C') or any(_long(arg, name) for name in ('--cwd', '--config-file', '--client')):
            return arg
    return None


def with_stack(args: Sequence[str], stack: str) -> list[str]:
    """`args` with `--stack <stack>` ahead of any `--`."""
    return ahead_of_double_dash(args, ['--stack', stack])


def ahead_of_double_dash(args: Sequence[str], words: Sequence[str]) -> list[str]:
    """`args` with `words` added ahead of any `--`, past which a word is not a flag."""
    at = list(args).index('--') if '--' in args else len(args)
    return [*args[:at], *words, *args[at:]]


def command_words(args: Sequence[str]) -> list[str]:
    """Every word of `args` ahead of a `--` that is not a flag.

    `pulumi` takes a flag anywhere among a command's words, so a refusal that
    read only the words ahead of the first flag would miss
    `stack --color=never import`. A flag's value written as a word of its own
    (`--color never`) is among these too, since which flags take a value is
    `pulumi`'s to know: a refusal asks whether a word is among them rather
    than where it stands, which such a value cannot hide.
    """
    return [arg for arg in _flags(args) if not arg.startswith('-')]


def _flags(args: Sequence[str]) -> list[str]:
    """The words of `args` ahead of a `--`."""
    return list(args[: args.index('--')] if '--' in args else args)


def _long(arg: str, name: str) -> bool:
    return arg == name or arg.startswith(f'{name}=')


def _short_cluster(arg: str, letter: str) -> bool:
    return arg.startswith('-') and not arg.startswith('--') and letter in arg[1:]
