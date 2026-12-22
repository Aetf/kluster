"""The `credentials` command tree: walked to every leaf a caller can run, and read off a message.

Shared by the suites that hold the tree against something else: the CLI's
`--escrow` census drives each leaf through `main`, the slot map's test holds
each `credentials derived` command a row names against the leaves that exist,
and the help suite renders every parser `tree` reaches, the inner ones
included.
The CLI and `derived` suites split one claim over the commands
`derived_commands_taking` finds, so the two hold it over the same rows.
The walks read the real parser, so a subcommand added later is in every suite
that walks it without anyone editing one.

A refusal or a prompt names its remedy as a `credentials …` command in a code
span. `named_commands` parses each with the CLI's own parser, and
`named_leaves` reads off what each runs, so a case that reads a message here
fails where the message names a leaf the tree no longer carries, rather than
matching a literal that the same formula rebuilt.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any, NamedTuple, cast

import pytest

from kluster.scripts.credentials import cli


def _subparsers(parser: argparse.ArgumentParser) -> argparse._SubParsersAction[argparse.ArgumentParser] | None:  # pyright: ignore[reportPrivateUsage]
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):  # pyright: ignore[reportPrivateUsage]
            return cast('argparse._SubParsersAction[argparse.ArgumentParser]', action)  # pyright: ignore[reportPrivateUsage]
    return None


def _fill(parser: argparse.ArgumentParser, into: list[str]) -> None:
    """Append whatever this level insists on, so a leaf can be reached at all.

    Values are placeholders: a caller that runs a leaf stubs what its handler
    reaches, so only the handler sees them. Required-ness is read off the parser rather
    than listed here, which is what keeps a newly required option from
    silently going untested.
    """
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction | argparse._HelpAction):  # pyright: ignore[reportPrivateUsage]
            continue
        placeholder = 'placeholder.kdbx' if action.type is Path else 'placeholder'
        if action.option_strings:
            if action.required:
                into.extend((action.option_strings[0], placeholder))
        elif action.nargs not in ('?', '*'):
            into.append(placeholder)


def tree(
    parser: argparse.ArgumentParser, path: tuple[str, ...] = ()
) -> Iterator[tuple[tuple[str, ...], argparse.ArgumentParser]]:
    """Every parser under `parser`, itself and the inner ones included, each with the words that reach it."""
    yield path, parser
    subparsers = _subparsers(parser)
    if subparsers is not None:
        for name, child in subparsers.choices.items():
            yield from tree(child, (*path, name))


def leaves(parser: argparse.ArgumentParser) -> Iterator[list[str]]:
    """Every command that can actually be run, as the argv that runs it."""
    prefix: list[str] = []
    _fill(parser, prefix)
    subparsers = _subparsers(parser)
    if subparsers is None:
        yield prefix
        return
    for name, child in subparsers.choices.items():
        for tail in leaves(child):
            yield [*prefix, name, *tail]


def commands() -> list[list[str]]:
    """Every leaf of `credentials`, each as the shortest argv that reaches it."""
    return list(leaves(cli.build_parser()))


#: A kit entry no register row names: the value a census hands an option that
#: takes an entry, and the entry the cases over that census keep a seed at, so
#: a mint that reads its seed there can only have been pointed at it.
ELSEWHERE_ENTRY = 'seeds/elsewhere'


def derived_commands_taking(option: str) -> list[list[str]]:
    """Every `derived` command whose parser takes `option`, as the argv that reaches it.

    Read off the command's surface rather than off the function it reaches,
    so a row leaves the census only when its flag leaves the CLI: a function
    whose parameter is renamed stays in, and fails its own case by name.
    `option` must be one that takes an entry: the probe hands it
    `ELSEWHERE_ENTRY`.

    A census that collects nothing reports green, so an empty one is refused
    here; a suite that parametrizes over it calls this at import, where the
    refusal fails the collection rather than no case at all.
    """
    parser = cli.build_parser()
    found = [
        argv
        for argv in commands()
        if argv[:1] == ['derived'] and not parser.parse_known_args([*argv, option, ELSEWHERE_ENTRY])[1]
    ]
    assert found, f'no `derived` command takes `{option}`, so a census over it collects nothing'
    return found


#: A `credentials …` command where prose names one, in a code span.
QUOTED = re.compile(r'`credentials ([^`]+)`')


def quoted_commands(message: str) -> list[list[str]]:
    """Every `credentials …` command `message` names in a code span, in order, as argv without the program name.

    Words and nothing more. Whether each is a command the tree carries is
    `named_commands`' to hold; a caller reads the words alone only where a
    command may rightly be absent from the tree, as an unbuilt row's is.
    """
    return [command.split() for command in QUOTED.findall(message)]


#: The words that reach a leaf's parser, options and their values left out:
#: `('derived', 'oci-physical', 'mint')`, `('kit', 'bootstrap')`.
Leaf = tuple[str, ...]


class NamedCommand(NamedTuple):
    """One command a message names: the leaf it runs, and what the CLI's parser reads its arguments as."""

    leaf: Leaf
    #: The parsed namespace, by `dest`: each argument, and what the leaf sets by default.
    args: dict[str, Any]


#: The key the words of a parser are kept under while it reads. Not an
#: identifier, so no argument's `dest` is spelled the same.
_WORDS = 'words that reach the parser'


def parse(argv: list[str], parser: argparse.ArgumentParser | None = None) -> NamedCommand:
    """`argv`, the words after the program name, as the CLI's parser reads them; one it refuses fails the case.

    The failure names the command and the parser's own error line: a renamed
    leaf, a row the tree no longer carries, an option the leaf does not take.
    So does a command the parser exits on without an error (a `--help`), which
    runs nothing. `parser` is built here when the caller has none.

    An option is read only as spelled whole: abbreviation is turned off on
    every parser of the tree before it reads, so a message quoting `--onl`
    for `--only` fails here. The CLI itself accepts such a prefix, until a
    sibling option makes it ambiguous and a message that named it stops
    working.

    The leaf's words are the ones `tree` reaches its parser by, set as a
    default on every parser of the tree: a subcommand's defaults replace its
    parent's, so what the namespace holds is the innermost parser's.
    """
    parser = parser or cli.build_parser()
    for words, node in tree(parser):
        node.allow_abbrev = False
        node.set_defaults(**{_WORDS: words})
    complaint = io.StringIO()
    try:
        with contextlib.redirect_stderr(complaint), contextlib.redirect_stdout(io.StringIO()):
            parsed = parser.parse_args(argv)
    except SystemExit as exited:
        lines = complaint.getvalue().strip().splitlines()
        error = lines[-1] if lines else f'it exits with status {exited.code}'
        pytest.fail(f'`credentials {" ".join(argv)}` is not a command the parser carries: {error}')
    args = vars(parsed)
    return NamedCommand(args.pop(_WORDS), args)


def named_commands(message: str) -> list[NamedCommand]:
    """Every `credentials …` command `message` names, in order, each read by `parse`.

    The parser is built at the call, so where the tree follows a setting --
    the backup generations' rows follow the age pin -- it is the tree in force
    when the message was made.
    """
    parser = cli.build_parser()
    return [parse(argv, parser) for argv in quoted_commands(message)]


def named_leaves(message: str) -> list[Leaf]:
    """The leaf each `credentials …` command `message` names runs, in order, as `named_commands` parses it.

    The leaf alone: an option and its value are left out, so a row named only
    as an option's value (`derived sync --only <row>`) is not taken for the
    row the command runs.
    """
    return [leaf for leaf, _ in named_commands(message)]
