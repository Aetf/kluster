"""One run of the nodes' disk check: whether any node's kernel reported a read or a write of a disk that failed.

**A program of its own.** The monitoring component renders this file into a
ConfigMap beside the run's settings (`components.monitoring.node_disks`), and
the `oci-sdk` image runs it with the interpreter it carries (framework/ci.md
§4). So it imports nothing of `kluster` and nothing beside the standard
library. The settings name where the log store answers, the file a kernel's
lines carry there, the nodes and the playbook. What counts as a failure, and
the two spans it is read over, are the program's own.

**It asks the store twice.** The first query is for the lines a kernel wrote
of a failure (`FAILURES`) that the agents read in the last `REACH`, and the
second for the times of each node's first and last line. The kernel's own time
is in a line's text, and the store's time of it is when the agent read it. So a
line an agent read late is found, and one an agent sent again is found again,
under the time the kernel gave it. **A line that reached the store late can be
found by no run**: one an agent held for more than about two hours, while the
store was away or cut off from the node, can be older than `REACH` at the next
run. What was sent after such a time is asked of the store by hand, over the
whole of it (operations.md §12.5).

**A node that says nothing is a finding too**, once it has said nothing for
`SILENCE`: a check whose lines stopped arriving would otherwise pass for good.
It is judged only where the store has held kernel lines for that long, since
one that started empty holds no line of a quiet node, and that says nothing of
the node. Such a store holds a kernel's line from its start on, because the
volume it starts on is mounted then and the node's kernel says so. So one that
holds none at all is no new store, and every node is a finding.

**The check cannot find itself**, though its log is in the store it reads and
quotes the kernel's lines. A query reads the stream of the kernel's file, and
a container's line is in no stream that has a file. A failure is also a line
that opens with `kern:`, as every line of this log opens with its time.

**The run's log is where a finding is read.** Before each query it says what it
asks, the query included, and every verdict is a line of its own, `<node>:
FAILED — <what was found>; playbook: <document> §<section>` or `<node>: ok —
<what was read>`. A run exits 0 when every verdict passed and 1 otherwise,
which moves the CronJob's last success, or holds it where it was for the
scheduled-job family's alerts. A store that does not answer is a finding of
its own, and nothing else is known that run.
"""

from __future__ import annotations

import argparse
import datetime as dt
import http.client
import json
import logging
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

__all__ = (
    'FAILURES',
    'QUOTED',
    'REACH',
    'SILENCE',
    'Settings',
    'Verdict',
    'main',
    'verdicts',
)

log = logging.getLogger('node-disk-check')

#: The lines that say a read or a write failed, as an expression over the text
#: Talos keeps, `kern:     err: [<time>]: <message>`. Its first word is
#: `kern` for the kernel's own lines alone: a program that writes to the
#: kernel's log is marked as another facility, whatever it writes
#: (`devkmsg_write`, `kernel/printk/printk.c`). Each form is Linux' at 6.18,
#: and both the disk's and the filesystem's are needed: a thin volume can
#: answer an error with no request to a disk behind it, which only its
#: filesystem reports.
#:
#: - A request a disk failed, for any reason (`blk_print_req_error`,
#:   `block/blk-mq.c`). Reads, writes and flushes alone: a discard or a zeroing
#:   a disk refuses loses nothing.
#: - A block the buffer cache could not read or write (`buffer_io_error`,
#:   `fs/buffer.c`).
#: - A file's data that did not reach its volume (`fs/iomap/ioend.c`).
#: - XFS, on its metadata or its log: an I/O error, a checksum that does not
#:   match, corruption, or the shutdown that follows (`fs/xfs/xfs_buf.c`,
#:   `xfs_log.c`, `xfs_log_recover.c`, `xfs_error.c` and `xfs_fsops.c`). The
#:   log's last record torn by a crash, which a mount cuts off and goes on
#:   from, is worded otherwise, as a CRC failure, and is none.
FAILURES = (
    r'^kern: .*('
    r'error, dev \S+, sector \d+ op 0x[0-9a-f]+:\((READ|WRITE|FLUSH)\)'
    r'|Buffer I/O error on dev '
    r'|: writeback error on inode '
    r'|XFS \(\S+\): .*(I/O error|CRC (error|mismatch)|[Cc]orruption|shut down|Shutting down)'
    r')'
)

#: How far back a run reads for a failure, by when the agents read the lines.
#: The check runs hourly, so a line is in reach of three runs, and one run lost,
#: or a store out of a node's reach for two hours, hides nothing. It is under
#: the four hours after which alertmanager repeats an alert that still fires,
#: so an issue closed at once is not reopened by the line it was closed for.
REACH = dt.timedelta(hours=3)

#: How long a node may say nothing. Its kernel is quiet for almost two days in
#: ordinary use, so this holds two such stretches with a day the store lost
#: between them. What it is there to notice, a Talos release that moves the
#: file or a flag the agents lost, is not urgent, and a node that boots writes
#: thousands of lines.
SILENCE = dt.timedelta(days=7)

#: How many distinct lines of one node a run quotes, the earliest the kernel
#: wrote. A disk that dies writes one several times a second, and the first few
#: say what was hit.
QUOTED = 5

#: How long an answer may take. Wall-clock. The store ends a query at 30 s, and
#: the Envoy in front of it asks one that ended so again (`logs`), so a query
#: too slow for the store runs into this, without the store's word for it.
_TIMEOUT = 60


@dataclass(frozen=True, kw_only=True)
class Settings:
    """Where a run reads the kernels' lines, and of which nodes."""

    store: str
    """The log store's address, `http://<service>:<port>`."""
    file: str
    """The value of the `file` field a kernel's line carries."""
    nodes: tuple[str, ...]
    """The nodes the installation has, by the name their lines carry as `node`."""
    playbook: str
    """Where a finding sends the reader, in the form an alert's `playbook` field takes."""

    @staticmethod
    def read(path: Path) -> Settings:
        raw = json.loads(path.read_text())
        return Settings(store=raw['store'], file=raw['file'], nodes=tuple(raw['nodes']), playbook=raw['playbook'])


@dataclass(frozen=True)
class Verdict:
    """What a run found of one node, or of the store, and where a failure sends the reader: a pass names no playbook."""

    subject: str
    observed: str
    playbook: str | None = None

    def __str__(self) -> str:
        if self.playbook is None:
            return f'{self.subject}: ok — {self.observed}'
        return f'{self.subject}: FAILED — {self.observed}; playbook: {self.playbook}'


def _asked(store: str, query: str) -> list[dict[str, Any]]:
    """The rows the store answers `query` with, a JSON object a line."""
    log.info('asking the log store at %s, which answers in seconds: %s', store, query)
    body = urllib.parse.urlencode({'query': query}).encode()
    with urllib.request.urlopen(f'{store}/select/logsql/query', data=body, timeout=_TIMEOUT) as answer:
        return [json.loads(line) for line in answer.read().splitlines() if line.strip()]


def _hours(span: dt.timedelta) -> str:
    return f'{span // dt.timedelta(hours=1)}h'


def verdicts(settings: Settings, *, now: dt.datetime) -> list[Verdict]:
    """Every node's verdict, one per distinct line of a node whose kernel reported a failure, or the store's alone where it did not answer."""
    kernel = f'{{file={json.dumps(settings.file)}}}'
    try:
        failures = _asked(
            settings.store,
            f'_time:{_hours(REACH)} {kernel} _msg:~`{FAILURES}`'
            ' | extract "[<said>]: <line>" from _msg'
            # A line an agent sent again is the same line.
            ' | uniq by (node, said, line)'
            f' | first {QUOTED} by (said) partition by (node)',
        )
        spans = _asked(settings.store, f'{kernel} | stats by (node) min(_time) first, max(_time) last')
        failed: dict[str, list[str]] = {}
        for row in sorted(failures, key=lambda row: (row['said'], row['line'])):
            failed.setdefault(row['node'], []).append(f'{row["said"]} {row["line"]}')
        first = {row['node']: dt.datetime.fromisoformat(row['first']) for row in spans}
        last = {row['node']: dt.datetime.fromisoformat(row['last']) for row in spans}
    # A `KeyError` is a row without a field it was asked for, as of a line whose time is not in brackets.
    except (OSError, http.client.HTTPException, ValueError, KeyError) as error:
        why = f'{type(error).__name__}: {error}'
        if isinstance(error, urllib.error.HTTPError):
            why = f'{why}: {error.read().decode(errors="replace").strip()}'
        return [Verdict('the log store', f'no answer that can be read from {settings.store}: {why}', settings.playbook)]

    found: list[Verdict] = []
    held_since = min(first.values(), default=None)
    # A node no longer among the installation's may have said its last within the reach.
    for node in dict.fromkeys([*settings.nodes, *failed]):
        if node in failed:
            found.extend(Verdict(node, line, settings.playbook) for line in failed[node])
        elif node in last and last[node] > now - SILENCE:
            found.append(
                Verdict(node, f"no failed read or write in its kernel's log, last read {last[node]:%Y-%m-%dT%H:%MZ}")
            )
        elif held_since is not None and held_since > now - SILENCE:
            found.append(
                Verdict(
                    node,
                    f"no line of its kernel's log yet, in a store whose first kernel line is of "
                    f'{held_since:%Y-%m-%dT%H:%MZ}: a silence is judged at {SILENCE.days} days',
                )
            )
        else:
            found.append(
                Verdict(
                    node,
                    f"no line of its kernel's log in {SILENCE.days} days, so a failed read or write there would not be seen",
                    settings.playbook,
                )
            )
    return found


def main(argv: Sequence[str] | None = None) -> int:
    """The check, each verdict printed: 0 when every verdict passed, 1 otherwise."""
    parser = argparse.ArgumentParser(description="Check every node's kernel log for a failed read or write, once.")
    parser.add_argument('settings', type=Path, help='the run settings, a JSON file')
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s', stream=sys.stderr)

    found = verdicts(Settings.read(args.settings), now=dt.datetime.now(dt.UTC))
    for verdict in found:
        log.log(logging.INFO if verdict.playbook is None else logging.ERROR, '%s', verdict)
    return 0 if all(verdict.playbook is None for verdict in found) else 1


if __name__ == '__main__':
    sys.exit(main())
