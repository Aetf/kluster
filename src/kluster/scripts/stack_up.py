"""`stack-up --stack <name> [<pulumi up option>...]`: a deploy's `pulumi up`, its timing, and the release of its lock.

    stack-up --stack physical --yes --diff

Every `up` job of `deploy.yml` runs it as its `Up` step. Its arguments but
`--record-steps` (below) are
`pulumi up`'s, `--stack` among them, and `pulumi up` runs with them in the
current directory, under the environment the command was started with and
the variable that has the CLI know `--event-log`, which the command adds.

**A run leaves its per-resource timing whether `pulumi` passed, failed or was
killed.** The step's log has every step the update took on a custom resource,
but `same`: its start, counted from the update's first event, how long it
took, its operation, its type and its name. `gh run view <run> --log` fetches
it for as long as the forge keeps the run's logs. The job's summary
(`GITHUB_STEP_SUMMARY`, where that is set) has the slowest of them, and the
stretches in which one step alone was in flight. Times are whole seconds, as
the engine stamps its events. The preview ahead of the update is not timed,
and a component is not listed: its step stays open until the program is done
with it. A step that had not ended when the events stop is shown with a `+`
after the time it had run. An update that took no step to list, and a run
that failed in its preview, leave one line in the log and nothing in the
summary. Where no file can be made for the events, `pulumi up` runs without
one; that, and a timing that cannot be read, is one warning, and changes
neither the run nor the exit status.

**Of an event the timing keeps its time, and its step's operation, type and
URN, and nothing else** (`moments`). The engine's events carry each
resource's inputs and outputs, in the clear where the program does not mark
them secret. So the event log is a file in `RUNNER_TEMP`, or the system's
temporary directory where that is unset, that is private to its owner and
has no name: `pulumi` opens it through the descriptor it inherits, and it is
gone with the last process that holds it, whatever ended them. A warning
quotes nothing of an event either.

The processes `pulumi` starts, the language host and every provider plugin,
inherit that descriptor too, and can read the whole log. That is accepted:
the actor is code the installation runs and did not write (threat-model.md
§2.5), and the finding fails the second clause of threat-model.md §4, since
that code already runs with the stack's passphrase and the backend's
credentials in its environment, which open the whole state.

**With `--record-steps <file>` a run leaves which steps it made** (`record`),
for `handed-down` to judge (`kluster.scripts.handed_down`): the operation and
the URN of each step but `same`, components included, and nothing else of an
event. The file is there only where `pulumi` exited 0 and its log is whole and
is of an update that succeeded, and it ends by saying so. A run that failed,
was killed or lost an event leaves none. One that was there is removed before
`pulumi` starts, and where it cannot be, the command fails there with nothing
applied, since it would be read as this run's. A record that cannot be written
is one warning, and changes neither the run nor the exit status.

**What a node answers a configuration it refuses is kept out of the log**
(`Withholding`). The log is public, and such an answer can quote the node's
secrets, which the engine does not hide (declarative/physical.md §2,
framework/pulumi.md §5.2). So `pulumi` writes to this command, which prints
each line as it comes, `pulumi`'s two streams each to its own. A message that
carries a node's answer it prints up to the line that names the failure, and
then the items of a list of errors. In place of the rest, whatever it holds,
stands one line that says where to look for it (operations.md §2.7). Two
things stay open, since an answer is known by its wording. An error whose
lines ahead of the quote hold none of what is looked for (`ANSWERED`) is
printed whole. And one that quotes with no `diff:` ahead of it has the quote
printed in three places: on the answer's own line; under an answer that reads
as a row of the progress display; and, in an error printed flush left, under
an answer that stands below a line that reads as a resource's header.

`pulumi` therefore has no terminal to write to, and shows its progress as it
does in a log. Started from a terminal, it refuses to run without `--yes`.

**Once `pulumi` has exited by itself, failed or not, the lock it still
holds on the stack is deleted** (`kluster.scripts.state_backend.locks`). The
lock is there when the backend did not answer `pulumi`'s own delete, or when
`pulumi` crashed, which ends it by itself and may leave the delete untried
(framework/pulumi.md §3.5). What proves the lock is that process's is what
`pulumi` wrote into it: the command reads the time before it starts `pulumi`
and the pid of the process it starts, which is `pulumi`'s own: the `pulumi`
on `PATH` is the pinned CLI itself, which the step's `mise x` puts there. The
release deletes no lock but one naming that pid and this machine, taken no
earlier than that time. A release that could not finish fails the command
with an annotation naming the stack, because the next `up` refuses on the
lock it may have left (framework/ci.md §3.3).

**A `pulumi` that a signal ended keeps its lock.** `pulumi` traps SIGINT and
SIGTERM during an update, cancels and exits by itself, so the signal that
ends one is a signal it does not trap, in practice SIGKILL: a killed apply,
which never tried its own delete, and whose lock is left for the hand
procedure of framework/ci.md §3.3. This command outlives a SIGINT and a
SIGTERM while `pulumi` runs (`outliving_interrupts`): a `pulumi` whose reader
is gone dies at the next line it writes, partway through its update. A
SIGKILL of this command alone, such as the kernel's when memory runs out,
does that to it.

A process `pulumi` started can outlive it and hold its streams open. The
command waits for none: once `pulumi` has exited, it prints what is already
written and goes on.

The command exits as `pulumi` did, as a shell reports it: its own status,
or 128 plus the number of the signal that ended it. A release that could
not finish turns a success into 1.
"""

from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import itertools
import json
import logging
import os
import re
import selectors
import signal
import socket
import subprocess as sp
import sys
import tempfile
from collections.abc import Generator, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any, BinaryIO, cast

from kluster.lib import Refused, pulumi_engine
from kluster.lib.state_backend import state, table
from kluster.scripts.credentials import workstation
from kluster.scripts.stack_plan import event_log as whole_log
from kluster.scripts.state_backend import locks

log = logging.getLogger(__name__)

#: What a shell adds to the number of the signal that ended a command, which
#: is how the step reports such an end.
SIGNALLED = 128

#: What a node's answer to a configuration it does not take is printed with:
#: the provider's name for the failure (`Error applying configuration`,
#: `terraform-provider-talos` v0.11.0), a gRPC error, which is how any answer
#: of the node reaches the provider, whatever its status, and the refusal that
#: quotes the document (`CanApplyImmediate`, `v1alpha1_runtime.go`, Talos
#: v1.13.9). `pulumi` prints one refusal as two errors, and in the first the
#: provider's name comes after the quote (`[ERROR] <detail>: <summary>`,
#: `formatDiagnosticMessage`, `pulumi-terraform-bridge` v3.129.0). So the
#: other two alone start the withholding there, and the gRPC error is the one
#: of them that Talos does not word.
ANSWERED = re.compile(r"Error applying configuration|rpc error: code = |can't be applied in immediate mode")

#: The prefix `pulumi` opens an error or a warning with.
MESSAGE = re.compile(r'(?:error|warning):(?: |$)')

#: The line `pulumi` puts over the messages of one resource, `<type> (<name>):`,
#: and how far it indents every line of those messages. Outside such a list it
#: prints a message flush left.
HEADER = re.compile(r'  \S+ \(.*\):')
MARGIN = 4

#: A row of the progress display, `<operation> <type> <name> …`, that ends in
#: the first line of a message. `pulumi` prints no more of the message there.
ROW = re.compile(r' *(?:\S{1,2} +)?[\w./-]+:[\w./-]+:[\w./-]+ .*(?:error|warning): ')

#: What Talos sets ahead of the lines it quotes.
QUOTE = 'diff:'

#: A terminal's control sequence, such as a color.
CONTROL = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]')

#: What stands in the log in place of the lines withheld.
WITHHELD = (
    'withheld: the rest of an answer that can quote a configuration and the secrets in it; '
    'docs/operations.md §2.7 says how to find the lines'
)

#: The most one read of a stream takes, in bytes.
CHUNK = 65536

#: The field with which a record of an update's steps says that it holds them all.
COMPLETE = 'complete'

#: How many steps, and how many stretches, the job's summary names.
SUMMARIZED = 20


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='stack-up',
        description=(
            'Run `pulumi up` with the arguments given, leave its per-resource timing in the log and the job summary, '
            'then delete the lock that run of `pulumi` left on the stack, and no other: the `Up` step of a deploy job. '
            'Every argument but `--stack` and `--record-steps` is passed on as it is given.'
        ),
        epilog=(
            'exit status: the status `pulumi up` exited with, or 128 plus the signal that ended it; 1 for a success '
            'whose lock may be left, because the release did not finish: the backend did not answer within '
            f'{locks.duration(locks.WAIT)}, this checkout holds no client bundle, or the release failed otherwise.'
        ),
        # Every option but these two is `pulumi up`'s, so none may be read as
        # an abbreviation of one.
        allow_abbrev=False,
    )
    _ = parser.add_argument('-s', '--stack', required=True, help='the stack to apply, as `pulumi --stack` takes it')
    _ = parser.add_argument(
        '--record-steps',
        type=Path,
        metavar='FILE',
        help='where the run succeeds, write the operation and the URN of each step it made to FILE',
    )
    return parser


@contextmanager
def event_log(stack: str) -> Generator[IO[bytes] | None]:
    """A file with no name for the events of the `up` of `stack`, or `None`, with a warning, where none can be made."""
    try:
        events = tempfile.TemporaryFile(  # noqa: SIM115 -- the `with` that closes it is below, outside the `try`
            dir=os.environ.get('RUNNER_TEMP') or None
        )
    except OSError as exc:
        log.warning('`pulumi up` on %s runs untimed, because no file can be made for its events: %s', stack, exc)
        events = None
    if events is None:
        yield None
        return
    with events:
        yield events


class Withholding:
    """One stream of `pulumi`'s output, line by line, without what a node's answer quotes of its configuration.

    Any line that carries such an answer (`ANSWERED`) starts it, wherever in
    its message the line stands and whether the message has a prefix or not.
    That line is printed. Of the lines after it, an item of a list of errors
    is printed, which opens with a tab and an asterisk, and everything else is
    withheld, whatever it is, until a line that is no part of the message.
    That is a line that opens the next error or warning, or one that stands
    further left. No line `pulumi` prints of the document reads as either: it
    indents every line of a message alike, and a line of a diff opens with
    its sign, a space included.

    A row of the progress display (`ROW`) starts nothing by itself, since
    other rows follow it. But once any line has carried an answer, a line that
    opens with `QUOTE` starts the withholding too, whatever the layout: under
    a row that carries its whole message, or where a line inside a message
    reads as a `HEADER` and the quote then stands left of the margin.
    """

    def __init__(self) -> None:
        #: How far the messages of the list being printed are indented.
        self._margin = 0
        #: Whether the message being printed carries an answer, and whether what follows of it is being withheld.
        self._answer = False
        self._withheld = False
        #: Whether any line so far has carried an answer.
        self._answered = False

    def __call__(self, line: str) -> str:
        """What to print of `line`, which is all of it, nothing, or the line that says something is withheld."""
        plain = CONTROL.sub('', line).rstrip()
        text = plain.lstrip(' ')
        indent = len(plain) - len(text)
        if self._answer and text:
            opens = indent == self._margin and MESSAGE.match(text) is not None
            self._answer = not opens and indent >= self._margin
        if self._answer:
            if self._withheld:
                return ''
            if not text or (plain.startswith('\t* ', self._margin) and QUOTE not in plain):
                return line
            self._withheld = True
            return f'{" " * self._margin}{WITHHELD}\n'
        if HEADER.fullmatch(plain):
            self._margin = MARGIN
        elif text and indent < self._margin:
            self._margin = 0
        if ANSWERED.search(plain) is None and not (self._answered and text.startswith(QUOTE)):
            return line
        self._answered = True
        if ROW.match(plain) is None:
            self._answer = True
        # The quote can stand on this very line.
        before, quoted, _ = plain.partition(QUOTE)
        self._withheld = bool(quoted)
        return f'{before}{WITHHELD}\n' if quoted else line


class Relay:
    """What `pulumi` writes to one of its streams, printed to `out` by whole lines, each as soon as it ends."""

    def __init__(self, out: BinaryIO) -> None:
        self._out = out
        self._withholding = Withholding()
        self._begun = b''

    def feed(self, chunk: bytes) -> None:
        *whole, self._begun = (self._begun + chunk).split(b'\n')
        self._print(line + b'\n' for line in whole)

    def close(self) -> None:
        """Print the last line, which no line end closed."""
        if self._begun:
            self._print([self._begun])

    def _print(self, lines: Iterable[bytes]) -> None:
        for line in lines:
            _ = self._out.write(
                self._withholding(line.decode(errors='surrogateescape')).encode(errors='surrogateescape')
            )
        self._out.flush()


def relay(child: sp.Popen[bytes], relays: Mapping[int, Relay]) -> None:
    """Feed each of `relays` what `child` writes to the pipe it is keyed by, until `child` exits.

    What ends it is the exit and not the end of the pipes, which a process
    `child` started can hold open. What `child` wrote is then in the pipes
    already, and no more than a pipe holds.
    """
    exited = os.pidfd_open(child.pid)
    try:
        with selectors.DefaultSelector() as selector:
            for fd in (exited, *relays):
                _ = selector.register(fd, selectors.EVENT_READ)
            while exited not in (ready := [key.fd for key, _ in selector.select()]):
                for fd in ready:
                    if chunk := os.read(fd, CHUNK):
                        relays[fd].feed(chunk)
                    else:
                        _ = selector.unregister(fd)
    finally:
        os.close(exited)
    for fd, each in relays.items():
        os.set_blocking(fd, False)
        left = fcntl.fcntl(fd, fcntl.F_GETPIPE_SZ)
        with suppress(BlockingIOError):
            while left > 0 and (chunk := os.read(fd, min(left, CHUNK))):
                each.feed(chunk)
                left -= len(chunk)
        each.close()


@contextmanager
def outliving_interrupts() -> Generator[None]:
    """In the block, a SIGINT or a SIGTERM does not end this process, and one a child is sent is the child's to answer.

    Neither is passed on. A terminal's ^C reaches the child as well, and a
    second signal has `pulumi` give up the cancel that the first one began.
    Each is caught rather than ignored, since a child inherits what is
    ignored.
    """
    previous = {
        number: signal.signal(number, lambda _number, _frame: None) for number in (signal.SIGINT, signal.SIGTERM)
    }
    try:
        yield
    finally:
        for number, handler in previous.items():
            _ = signal.signal(number, handler)


def up(stack: str, options: Sequence[str], events: IO[bytes] | None) -> tuple[locks.Start, int]:
    """`pulumi up --stack <stack> <options>`, its events written to `events`, if any, and its output relayed: what proves the lock its process took, and its return code."""
    inherited = [] if events is None else [events.fileno()]
    logged = [] if events is None else ['--event-log', f'/dev/fd/{events.fileno()}']
    at = dt.datetime.now(dt.UTC)
    sys.stdout.flush()
    with (
        outliving_interrupts(),
        sp.Popen(
            ['pulumi', 'up', '--stack', stack, *logged, *options],
            env=os.environ | {pulumi_engine.DEBUG_COMMANDS_ENV: 'true'},
            pass_fds=inherited,
            stdout=sp.PIPE,
            stderr=sp.PIPE,
        ) as child,
    ):
        assert child.stdout is not None
        assert child.stderr is not None
        relay(
            child,
            {child.stdout.fileno(): Relay(sys.stdout.buffer), child.stderr.fileno(): Relay(sys.stderr.buffer)},
        )
        returncode = child.wait()
    return locks.Start(pid=child.pid, at=at), returncode


@dataclass(frozen=True)
class Subject:
    """The step an event is about: one operation on one custom resource."""

    operation: str
    type: str
    urn: str


@dataclass(frozen=True)
class Moment:
    """What the timing keeps of an engine event: its time in Unix seconds, and the step it opens or closes, if any."""

    at: int
    opens: Subject | None = None
    closes: Subject | None = None


@dataclass(frozen=True)
class Step:
    """One step on a custom resource, in seconds from the update's first event; `ended` says whether its end was recorded."""

    start: int
    end: int
    ended: bool
    subject: Subject

    @property
    def duration(self) -> int:
        return self.end - self.start

    @property
    def took(self) -> str:
        return f'{self.duration}{"" if self.ended else "+"}'

    @property
    def name(self) -> str:
        """The resource's name out of `urn:pulumi:<stack>::<project>::<types>::<name>`; a name may hold `::`."""
        return self.subject.urn.split('::', 3)[-1]


@dataclass(frozen=True)
class Stretch:
    """A span in which `step` alone was in flight, in seconds from the update's first event."""

    start: int
    end: int
    step: Step

    @property
    def duration(self) -> int:
        return self.end - self.start


@dataclass(frozen=True)
class Timing:
    """An update's steps by start, how many seconds its events span, and when the first of them was."""

    began: dt.datetime
    duration: int
    steps: list[Step]

    @property
    def counted(self) -> str:
        return f'{len(self.steps)} step{"" if len(self.steps) == 1 else "s"}'


def moments(lines: Iterable[bytes]) -> Iterator[Moment]:
    """The named fields of each event of an update, from its log's lines, one JSON object to a line.

    A step event of a preview is left out: where the preview ahead of an
    update fails, the log is the preview's. So is a line that is no event,
    which is how the log of a killed `pulumi` can end.
    """
    for line in lines:
        try:
            event = cast('dict[str, Any]', json.loads(line))
        except ValueError:
            continue
        at = int(event['timestamp'])
        kind = next((kind for kind in (pulumi_engine.STEP_STARTED, *pulumi_engine.STEP_ENDED) if kind in event), None)
        if kind is None:
            yield Moment(at)
            continue
        body = cast('dict[str, Any]', event[kind])
        if body.get('planning'):
            continue
        metadata = cast('dict[str, Any]', body['metadata'])
        described = cast('dict[str, Any]', metadata.get('new') or metadata.get('old') or {})
        if not described.get('custom') or metadata['op'] == pulumi_engine.SAME:
            yield Moment(at)
            continue
        subject = Subject(operation=str(metadata['op']), type=str(metadata['type']), urn=str(metadata['urn']))
        yield Moment(at, opens=subject) if kind == pulumi_engine.STEP_STARTED else Moment(at, closes=subject)


def timing(events: Iterable[Moment]) -> Timing | None:
    """The steps `events` open, each ended by the event that closes it, or by the last event of all; `None` without an event."""
    times: list[int] = []
    opened: dict[Subject, int] = {}
    spans: list[tuple[int, int, bool, Subject]] = []
    for event in events:
        times.append(event.at)
        if event.opens is not None:
            opened[event.opens] = event.at
        elif event.closes is not None and event.closes in opened:
            spans.append((opened.pop(event.closes), event.at, True, event.closes))
    if not times:
        return None
    began, last = times[0], times[-1]
    spans += [(start, last, False, subject) for subject, start in opened.items()]
    return Timing(
        began=dt.datetime.fromtimestamp(began, tz=dt.UTC),
        duration=last - began,
        steps=sorted(
            (Step(start - began, end - began, ended, subject) for start, end, ended, subject in spans),
            key=lambda step: (step.start, step.end),
        ),
    )


def alone(steps: Sequence[Step]) -> list[Stretch]:
    """Every stretch in which one of `steps` was in flight and no other, in order."""
    edges = sorted({edge for step in steps for edge in (step.start, step.end)})
    stretches: list[Stretch] = []
    for start, end in itertools.pairwise(edges):
        in_flight = [step for step in steps if step.start <= start and end <= step.end]
        if len(in_flight) != 1:
            continue
        (step,) = in_flight
        # An edge inside a stretch is a step that took no time.
        if stretches and stretches[-1].step is step and stretches[-1].end == start:
            stretches[-1] = Stretch(stretches[-1].start, end, step)
        else:
            stretches.append(Stretch(start, end, step))
    return stretches


def full_table(stack: str, timed: Timing) -> str:
    """Every step by its start, as a group of the job's log."""
    rows = [('start', 'took', 'operation', 'type', 'name')] + [
        (str(step.start), step.took, step.subject.operation, step.subject.type, step.name) for step in timed.steps
    ]
    return '\n'.join(
        [
            f'::group::Timing of {stack}: {timed.counted} over {timed.duration} s from {timed.began:%FT%TZ}',
            *(
                f'{start:>6} {took:>6}  {operation:<18}  {type_}  {name}'
                for start, took, operation, type_, name in rows
            ),
            '::endgroup::',
        ]
    )


def summary(stack: str, timed: Timing) -> str:
    """The slowest steps and the longest stretches of one step alone, as the job's summary shows them."""

    def rows_of(headings: tuple[str, str], rows: Iterable[tuple[str, int, Step]]) -> list[str]:
        return [
            f'| {headings[0]} | {headings[1]} | Operation | Type | Name |',
            '| ---: | ---: | --- | --- | --- |',
            *(
                f'| {seconds} | {start} | {step.subject.operation} | {cell(step.subject.type)} | {cell(step.name)} |'
                for seconds, start, step in rows
            ),
            '',
        ]

    def cell(text: str) -> str:
        # A bar ends a table's cell, inside a code span as well.
        escaped = text.replace('|', r'\|')
        return f'`{escaped}`'

    slowest = sorted(timed.steps, key=lambda step: step.duration, reverse=True)[:SUMMARIZED]
    stretches = alone(timed.steps)
    longest = sorted(stretches, key=lambda stretch: stretch.duration, reverse=True)[:SUMMARIZED]
    lines = [
        f'### Timing of `{stack}`',
        '',
        f'{timed.counted} on custom resources over {timed.duration} s from {timed.began:%FT%TZ}, in seconds. '
        'Every step is in the log of the job.',
        '',
        'The slowest (`+`: had not ended):',
        '',
        *rows_of(('Took', 'Start'), ((step.took, step.start, step) for step in slowest)),
    ]
    if longest:
        lines += [
            f'One step alone was in flight for {sum(stretch.duration for stretch in stretches)} s; the longest:',
            '',
        ]
        lines += rows_of(('Alone', 'From'), ((str(each.duration), each.start, each.step) for each in longest))
    return '\n'.join(lines) + '\n'


def leave_timing(stack: str, events: IO[bytes]) -> None:
    """Write the timing of the update whose event log `events` is to the log and the job's summary, or warn that it could not be."""
    try:
        timed = timing(moments(events))
        if timed is None:
            log.warning('`pulumi up` on %s recorded no event, so it has no timing', stack)
            return
        if not timed.steps:
            log.info('`pulumi up` on %s took no step on a custom resource, so there is nothing to time', stack)
            return
        print(full_table(stack, timed), flush=True)
        if path := os.environ.get('GITHUB_STEP_SUMMARY'):
            with Path(path).open('a', encoding='utf-8') as job_summary:
                _ = job_summary.write(summary(stack, timed))
    except Exception as exc:  # noqa: BLE001 -- the timing decides nothing, and the exception's text can quote an event
        log.warning('the timing of %s could not be left: %s', stack, type(exc).__name__)


def record(file: Path, events: IO[bytes]) -> None:
    """Write to `file` the steps of the successful update whose event log `events` is, or warn that it could not be."""
    try:
        _ = events.seek(0)
        logged = whole_log.read(events.read().decode())
        ended = [
            cast('dict[str, object]', event[pulumi_engine.SUMMARY])
            for event in logged
            if pulumi_engine.SUMMARY in event
        ]
        if [(summary.get('isPreview'), summary.get('result')) for summary in ended] != [(False, 'succeeded')]:
            raise Refused('the event log is not of one update that succeeded')
        made = [
            [step.op, step.urn]
            for step in whole_log.steps(logged, pulumi_engine.STEP_STARTED, *pulumi_engine.STEP_ENDED)
            if step.op != pulumi_engine.SAME
        ]
        _ = file.write_text(json.dumps({'steps': made, COMPLETE: True}))
    except Refused as refusal:
        log.warning('the steps of this run are not recorded: %s', refusal)
    except Exception as exc:  # noqa: BLE001 -- the record decides nothing here, and the exception's text can quote an event
        log.warning('the steps of this run are not recorded: %s', type(exc).__name__)


def recorded(file: Path) -> list[tuple[str, str]]:
    """The operation and the URN of each step in the record at `file`, which `record` wrote. Refuses one that is not complete."""
    document = cast('dict[str, object]', json.loads(file.read_text()))
    if document.get(COMPLETE) is not True:
        raise Refused('the record of the steps does not say that it is complete')
    return [(op, urn) for op, urn in cast('list[tuple[str, str]]', document['steps'])]


def release(stack: str, start: locks.Start, bundle: Path) -> bool:
    """Delete the lock on `stack` that the process `start` names took on this machine; whether the backend answered, refused where the slot holds no connection."""
    target = state.connection(bundle)
    return locks.release(target, stack=stack, start=start, hostname=socket.gethostname()) == 0


def signal_name(signum: int) -> str:
    """`SIGKILL` for 9; the number itself for a signal Python names no member for, a real-time one."""
    try:
        return signal.Signals(signum).name
    except ValueError:
        return f'signal {signum}'


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
    args, options = build_parser().parse_known_args(argv)
    stack: str = args.stack
    steps: Path | None = args.record_steps
    if steps is not None:
        steps.unlink(missing_ok=True)
    with event_log(stack) as events:
        start, returncode = up(stack, options, events)
        if events is not None:
            leave_timing(stack, events)
            if steps is not None and returncode == 0:
                record(steps, events)
    if returncode < 0:
        log.error(
            '`pulumi up` on %s was ended by %s, so the lock it holds is left for framework/ci.md §3.3',
            stack,
            signal_name(-returncode),
        )
        return SIGNALLED - returncode
    # Whatever stopped the release, the lock may be left, and the step says
    # so and keeps `pulumi`'s status rather than ending there: a refusal in
    # its one line, anything else with its traceback.
    try:
        released = release(stack, start, workstation.bundle_dir())
    except (Refused, table.StateError) as refusal:
        log.error('%s', refusal)
        released = False
    except Exception:
        log.exception('the release of the lock on %s failed', stack)
        released = False
    if released:
        return returncode
    print(f'::error::the lock this run took on {stack} may be left, so the next up refuses: framework/ci.md §3.3')
    return returncode or 1


if __name__ == '__main__':
    sys.exit(main())
