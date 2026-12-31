"""What the cases that start the pinned prose checker share: the bound on a run, and the two documents it can hang on.

`ltex-cli-plus` starts a JVM and a language server cold on every run, so a
run's duration is mostly start-up, and that grows with the machine's load
far more than the document's length does. The suite runs beside its own
workers (framework/testing.md §1), any of which may be starting the checker
too, and CI's runner is a shared machine.

Each document hangs a checker that lacks one of this repository's two
workarounds: `LOGGED` without `kluster.scripts.ltex_config`'s `SERVER_LOG`,
and `LONE_DOLLAR` without the stack `mise.toml`'s `JAVA_OPTS` gives.
"""

from __future__ import annotations

from pathlib import Path

#: How long a case lets one run of the checker take: a stop-loss, which
#: nothing asserts on, inside the suite's 60 s case bound with time left to
#: end the run's processes. A run over a few documents takes 5 to 11 s on a
#: 24-core workstation at loads of 6 to 17, and 16 to 27 s on a hosted runner
#: beside the suite's other workers.
STOP_LOSS = 50

#: A document the server logs more about, at its default level, than the
#: 64 KiB of a pipe. A magic comment ends the stretch of text the server
#: checks at once, and it logs each stretch in some 300 bytes. Each is a text
#: of its own, since the server checks none twice.
LOGGED = '# Notes\n\n' + ''.join(f'<!-- LTeX: enabled=true -->\n\nThis is note {i}.\n\n' for i in range(400))

#: A draft of a bullet of `docs/declarative/physical.md` whose lone `$`
#: overflows the default stack of the server's threads. It is kept as `.txt`
#: so the prose step, which checks every markdown file, never reads it.
LONE_DOLLAR = (Path(__file__).parent / 'data' / 'ltex-lone-dollar.txt').read_text()
