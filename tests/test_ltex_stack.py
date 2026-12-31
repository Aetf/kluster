"""The two defects of the pinned prose checker that this repository works around still stand.

Each hangs a run for good, and each workaround goes with its defect:

- **The overflow.** ltex-ls-plus parses a markdown block's inline math with a
  `java.util.regex` lazy loop that runs from a lone `$` to the end of the
  block, and Java's regex engine recurses once per character of it. Past a
  few hundred words after the `$`, the server's worker overflows the default
  thread stack; the server swallows the `StackOverflowError`, publishes no
  diagnostics, and `ltex-cli-plus` waits for them. The workaround is
  `JAVA_OPTS` in `mise.toml`'s `[env]`, a stack that clears it.
- **The unread log.** `ltex-cli-plus` never reads the pipe it gives its
  server's standard error, and a server that has filled it blocks. The
  workaround is `SERVER_LOG` in `kluster.scripts.ltex_config`.

One start of the checker, with neither workaround, shows both: the first
document fills the log, the case then empties it as the checker would, and
the server goes on to the second document and overflows. That both
workarounds do their work is `tests/test_prose_step.py`.
"""

from __future__ import annotations

import os
import select
import stat
from pathlib import Path

import ltex_checker
import pinned_tools
import process_sessions
import psutil
import pytest
import waiting


def _emptied_if_full(checker: int) -> bool:
    """Whether the log of the server the checker started took nothing more, in which case it is emptied."""
    for server in psutil.Process(checker).children():
        try:
            log = os.open(f'/proc/{server.pid}/fd/2', os.O_RDWR | os.O_NONBLOCK)
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            # It is starting or ending: Linux refuses the files of a process
            # that is past its memory, as it does one that is gone.
            continue
        try:
            # A child that is not the server yet has the standard error the
            # checker was given, which is no pipe.
            if stat.S_ISFIFO(os.fstat(log).st_mode):
                poll = select.poll()
                poll.register(log, select.POLLOUT)
                if not poll.poll(0):
                    _ = os.read(log, 1 << 20)
                    return True
        finally:
            os.close(log)
    return False


def _overflowed(logs: Path) -> bool:
    return any('java/lang/StackOverflowError' in log.read_text() for log in logs.glob('exceptions-*.log'))


def test_the_pinned_checker_still_has_both_defects(tmp_path: Path, subtests: pytest.Subtests) -> None:
    """While a claim passes, its workaround is needed. When it fails, that workaround and the claim go."""
    logged = tmp_path / 'logged.md'
    _ = logged.write_text(ltex_checker.LOGGED)
    lone_dollar = tmp_path / 'lone-dollar.md'
    _ = lone_dollar.write_text(ltex_checker.LONE_DOLLAR)
    configuration = tmp_path / 'ltex.json'
    _ = configuration.write_text('{}')
    logs = tmp_path / 'logs'
    logs.mkdir()
    argv = [
        pinned_tools.located('ltex-cli-plus'),
        f'--client-configuration={configuration}',
        *(str(logged), str(lone_dollar)),
    ]
    environment = {
        **os.environ,
        # Empty, the archive's launchers run the JRE it bundles, which is the pinned one.
        'JAVA_HOME': '',
        # Every exception the JVMs throw is logged, one file per JVM: the
        # overflow is the server's, and nothing the client prints shows it.
        'JAVA_OPTS': f'-Xlog:exceptions=info:file={logs}/exceptions-%p.log',
    }
    filled = False

    with process_sessions.started(
        argv, env=environment, stdout=process_sessions.DEVNULL, stderr=process_sessions.DEVNULL
    ) as command:

        def look() -> tuple[int | None, bool]:
            nonlocal filled
            # A checker that has exited writes no more of either log, so its
            # status is read first.
            exited = command.poll()
            if exited is None:
                filled = _emptied_if_full(command.pid) or filled
            return exited, _overflowed(logs)

        exited, overflowed = waiting.until(
            look,
            'the checker overflows its stack or exits',
            within=ltex_checker.STOP_LOSS,
            holds=lambda seen: seen != (None, False),
        )

    with subtests.test('the checker leaves the log of its server unread'):
        assert filled, (
            f'the pinned ltex-cli-plus read what its server logged (exit {exited}): '
            'remove SERVER_LOG from kluster.scripts.ltex_config and this claim'
        )
    with subtests.test('a lone dollar overflows the default stack'):
        assert overflowed, (
            f'the pinned ltex-cli-plus checked the lone dollar on the default stack and exited {exited}: '
            'the overflow is fixed upstream, so remove JAVA_OPTS from mise.toml and this claim'
        )
