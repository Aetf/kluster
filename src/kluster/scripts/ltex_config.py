"""`ltex-config`: the prose checker's client configuration, the repository's two word lists whole and a quiet server.

    mise x uv -- uv run ltex-config <output>

`ltex-cli-plus` reads neither `.vscode/ltex.dictionary.en-US.txt` nor
`.vscode/ltex.disabledRules.en-US.txt` on its own, and a `":<path>"`
reference to one in its configuration is dropped in silence, so the words go
into the configuration whole (AGENTS.md, "Writing the prose"). This writes
`<output>` as that configuration, JSON with the dictionary under
`dictionary` and the disabled rules under `disabledRules`, each keyed by the
language. Each list is read from the checkout in the current directory, an
entry to each whitespace-separated word, in the file's order and with its
case kept: the dictionary is case-sensitive, so `homelab` and `Homelab` are
two entries and both go in. Beside them stands the server's log level
(`SERVER_LOG`), without which a run over enough text never ends.

What it writes is what the checker reads, so this module is part of the
prose gate's machinery (`kluster.scripts.prose`): a change to it checks every
markdown file, as a change to either word list does (framework/ci.md §3).
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping
from pathlib import Path

#: The language both lists are for, which keys each in the configuration.
LANGUAGE = 'en-US'

#: The configuration's two entries, each named as the list file it carries.
ENTRIES = ('dictionary', 'disabledRules')

#: The level the checker's language server logs at, which works around a
#: defect of `ltex-cli-plus`: it starts the server with a pipe for its standard
#: error and never reads that pipe. At its default level the server logs each
#: stretch of text it checks, so once those records fill the pipe the server
#: blocks in the write, and the run waits for it for good. How much text that
#: takes is the pipe's size: 64 KiB, or the 8 KiB Linux gives a user who holds
#: many pipes, where one long document is enough (`pipe-user-pages-soft`,
#: pipe(7)). `severe` is the quietest level the server takes, an unknown one
#: such as `off` leaving it at the default, and nobody misses a record: no
#: level reaches the output of `ltex-cli-plus`. What a check still logs at
#: `severe` can fill the pipe too: a line for each magic comment whose
#: `language=` the server does not know, and, for each stretch of text that
#: LanguageTool fails on, the stack trace of the failure.
#:
#: This entry is the whole workaround, and it goes once `ltex-cli-plus` reads
#: what its server logs, which a claim of `tests/test_ltex_stack.py` turns red
#: on.
SERVER_LOG: Mapping[str, Mapping[str, str]] = {'ltex-ls': {'logLevel': 'severe'}}


def word_list(checkout: Path, entry: str) -> Path:
    """The list file the configuration's `entry` carries, in `checkout`."""
    return checkout / '.vscode' / f'ltex.{entry}.{LANGUAGE}.txt'


def configuration(checkout: Path) -> dict[str, Mapping[str, str | list[str]]]:
    """The client configuration for `checkout`: each list's words, whole and in order, and the server's log level."""
    lists = {entry: {LANGUAGE: word_list(checkout, entry).read_text().split()} for entry in ENTRIES}
    return {**lists, **SERVER_LOG}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='ltex-config',
        description="Write ltex-cli-plus's client configuration for the checkout, its two word lists whole.",
    )
    _ = parser.add_argument('output', type=Path, help='the file the configuration is written to')
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    output: Path = args.output
    _ = output.write_text(json.dumps(configuration(Path.cwd())))
    return 0


if __name__ == '__main__':
    sys.exit(main())
