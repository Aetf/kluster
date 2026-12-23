"""How a step of the rebuild starts a command, and the environment the command gets.

**Every command is a pinned tool on `PATH`, or one of the host's.** The
drill runs as `mise x -- uv run drill rebuild`, from the root of the checkout
that holds `.credentials/`: `mise x` puts the pins of `mise.toml` on `PATH`,
`gh` among them, and `uv run` the project's console scripts, `credentials`
and `perf` among them, so a step names each tool bare and starts the pin.
`HOST_TOOLS` are the commands found on `PATH` by the same name with no pin
behind them, which run the host's own release.

**A command is started in one of three modes** (`Mode`), and its transcript
keeps what that mode lets it keep:

-   `CAPTURED`: read for its output, which goes to the transcript unless the
    step marks it secret, when the transcript says it withheld it. Bounded,
    since such a read answers in seconds. One that reads a document from its
    standard input is handed it, and is secret unless its caller states that
    the document holds none.
-   `SHOWN`: what the operator reads as it happens, a preview's diff, a wait;
    standard error is merged into standard output, which is echoed line by
    line and kept.
-   `ATTACHED`: the terminal itself, for a command that redraws what it shows
    until it ends, as `gh run watch` does. Nothing it prints is kept.

A `CAPTURED` command and a `SHOWN` one have an empty standard input, so a tool
that would ask for a word on it ends instead of waiting. What runs beside the
steps is a `Background`.

**A ^C is the command's to answer**, in every mode
(`manual_run.started_leaving_sigint`).

**The environment is chosen per stack** (`manual_run.Environments`):
`physical`'s passphrase where the stack is `physical`, `mise.toml`'s for every
other stack, chosen by `stack_environment.variables`, which is the one place
that maps a stack to its passphrase, and a `pulumi` run whose
environment names no backend is refused. CI's Helm environment is laid under
every command (`manual_run.ci_helm`).
"""

from __future__ import annotations

import enum
import os
import select
import signal
import subprocess as sp
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Protocol

from kluster.lib.secret import Secret
from kluster.scripts import manual_run
from kluster.scripts.drill import record

#: The commands a step starts from the host's `PATH`, with no pin of
#: `mise.toml` behind them: `ssh`, which reaches the gateway and the homelab
#: host with the operator's own keys and configuration; `curl`; and what reads
#: the homelab host where the drill runs on it, its files (`cat`), its PCI
#: devices (`lspci`) and its libvirt (`virsh`). Every other command a step
#: starts is a pin or a console script of the project.
HOST_TOOLS = frozenset({'cat', 'curl', 'lspci', 'ssh', 'virsh'})

#: The bound of a `CAPTURED` command: a stop-loss, since every such read
#: answers within seconds. A `pulumi` export reads the backend, which is the
#: slowest of them.
CAPTURED_TIMEOUT = 300.0


class Mode(enum.Enum):
    CAPTURED = 'captured'
    SHOWN = 'shown'
    ATTACHED = 'attached'


@dataclass(frozen=True)
class Completed:
    """A command that ran: its exit, and what it printed where its mode keeps that."""

    argv: tuple[str, ...]
    exit: int
    out: Annotated[str, Secret] = field(default='', repr=False, compare=False)
    err: str = ''

    @property
    def ok(self) -> bool:
        return self.exit == 0

    @property
    def said(self) -> str:
        """The last line of standard error, or the exit where there is none: what a refusal quotes."""
        lines = self.err.strip().splitlines()
        return lines[-1] if lines else f'exit {self.exit}'


class Exec(Protocol):
    """How a command is started. Substituted in tests."""

    def __call__(
        self, argv: Sequence[str], *, env: Mapping[str, str], cwd: Path, mode: Mode, stdin: str | None = None
    ) -> Completed: ...


def shell(argv: Sequence[str], *, env: Mapping[str, str], cwd: Path, mode: Mode, stdin: str | None = None) -> Completed:
    """Start `argv` in `mode`, a `CAPTURED` one with `stdin` on its input, with SIGINT left to it while it runs; a command not found exits 127."""
    try:
        if mode is Mode.ATTACHED:
            return Completed(tuple(argv), manual_run.attached(argv, env=env, cwd=cwd))
        if mode is Mode.CAPTURED:
            with manual_run.started_leaving_sigint(
                argv,
                cwd=cwd,
                env=env,
                stdin=sp.DEVNULL if stdin is None else sp.PIPE,
                stdout=sp.PIPE,
                stderr=sp.PIPE,
            ) as child:
                try:
                    out, err = child.communicate(stdin, timeout=CAPTURED_TIMEOUT)
                except sp.TimeoutExpired:
                    child.kill()
                    _ = child.wait()
                    raise
            return Completed(tuple(argv), child.returncode, out, err)
        lines: list[str] = []
        with manual_run.started_leaving_sigint(
            argv, cwd=cwd, env=env, stdin=sp.DEVNULL, stdout=sp.PIPE, stderr=sp.STDOUT
        ) as child:
            assert child.stdout is not None
            for line in child.stdout:
                _ = sys.stdout.write(line)
                lines.append(line)
            _ = sys.stdout.flush()
        return Completed(tuple(argv), child.returncode, ''.join(lines))
    except FileNotFoundError as exc:
        return Completed(tuple(argv), 127, '', str(exc))
    except sp.TimeoutExpired as exc:
        return Completed(tuple(argv), 124, '', f'stopped at its bound of {exc.timeout:g}s')


#: How long a command in the background may take to end once it is asked to.
STOP_SECONDS = 60.0


@dataclass
class Background:
    """A command that runs beside the steps until it is stopped, what it prints kept in `log`.

    It is in the drill's own process group, so a ^C or a hang-up of the
    terminal reaches it as it reaches the drill.
    """

    process: sp.Popen[bytes]
    log: Path

    @classmethod
    def start(cls, argv: Sequence[str], *, env: Mapping[str, str], cwd: Path, log: Path) -> Background:
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open('ab') as out:
            process = sp.Popen(list(argv), env=dict(env), cwd=cwd, stdin=sp.DEVNULL, stdout=out, stderr=sp.STDOUT)
        return cls(process, log)

    def ended(self) -> str | None:
        """How it ended by itself, its exit and the last line it printed; None while it runs."""
        if (code := self.process.poll()) is None:
            return None
        lines = self.log.read_text(errors='replace').strip().splitlines()
        return f'exit {manual_run.exit_status(code)}{f", {lines[-1]}" if lines else ""}'

    def identity(self) -> tuple[int, str] | None:
        """Its pid and the time the kernel records it started at, which `stop_left` takes; None once it has ended."""
        pid = self.process.pid
        return None if (started := started_at(pid)) is None else (pid, started)

    def stop(self) -> None:
        """Ask it to end and wait until it has; one that does not end within `STOP_SECONDS` is killed."""
        self.process.terminate()
        try:
            _ = self.process.wait(STOP_SECONDS)
        except sp.TimeoutExpired:
            self.process.kill()
            _ = self.process.wait()


def started_at(pid: int) -> str | None:
    """When the process `pid` started, in clock ticks since boot as `/proc` gives it; None where there is none."""
    try:
        stat = Path(f'/proc/{pid}/stat').read_text()
    except OSError:
        return None
    # The fields after the command's name, which is in parentheses and may hold
    # spaces; the start time is the 22nd field, the 20th after it.
    return stat.rpartition(')')[2].split()[19]


def stop_left(pid: int, started: str) -> bool:
    """Stop the process an earlier drill started as `pid` at `started`, where it still runs; whether one was stopped.

    A pid is reused once its process has ended, so the start time is what
    tells the process from another: a process descriptor is taken first and
    the time read after it, so the process signalled is the one read.
    """
    try:
        handle = os.pidfd_open(pid)
    except ProcessLookupError:
        return False
    try:
        if started_at(pid) != started:
            return False
        for sent in (signal.SIGTERM, signal.SIGKILL):
            try:
                signal.pidfd_send_signal(handle, sent)
            except ProcessLookupError:
                break
            # The descriptor reads as ready once the process has ended.
            if select.select([handle], [], [], STOP_SECONDS)[0]:
                break
        return True
    finally:
        os.close(handle)


@dataclass
class Session:
    """The commands one step starts, each written to the step's transcript."""

    checkout: Path
    transcript: record.Transcript
    environments: manual_run.Environments
    exec: Exec = shell

    def run(
        self,
        argv: Sequence[str],
        *,
        stack: str | None = None,
        mode: Mode = Mode.CAPTURED,
        secret: bool = False,
        quiet: bool = False,
        stdin: str | None = None,
        public_stdin: bool = False,
    ) -> Completed:
        """Start `argv` from the checkout and write it to the transcript; `stack` picks a `pulumi` environment.

        A `secret` command is `CAPTURED`, and its transcript keeps its exit and
        none of what it printed. Its standard error is not handed back either,
        so a refusal built from it names the exit alone. A command given a
        document on `stdin` is one too, since what it prints may quote the
        document, unless `public_stdin` states that the document holds no
        secret. A `quiet` one keeps the size of what it printed in place of an
        export too long to read.
        """
        secret = secret or (stdin is not None and not public_stdin)
        env = self.environments.pulumi(stack) if stack is not None else self.environments.tool()
        if secret:
            mode = Mode.CAPTURED
        started = record.now()
        done = self.exec(argv, env=env, cwd=self.checkout, mode=mode, stdin=stdin)
        if secret:
            printed = record.WITHHELD
            done = Completed(done.argv, done.exit, done.out)
        elif quiet:
            printed = f'(output not kept: {len(done.out)} characters){chr(10) + done.err if done.err.strip() else ""}'
        elif mode is Mode.ATTACHED:
            printed = record.ATTACHED
        else:
            printed = done.out + (f'\n{done.err}' if done.err.strip() else '')
        self.transcript.command(argv, started=started, exit=done.exit, printed=printed)
        return done
