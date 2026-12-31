"""A command line that may hold a secret, refused without being repeated.

A secret reaches a command as the path of a file, never as a value. A person
who gives the value all the same, behind a shortened option (`--token <value>`)
or where the path belongs (`--token-file <value>`), is refused here, and the
refusal says which option and what was wrong, and never what was given: a
terminal's scrollback is one more place a secret would have to be cleared from.
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path
from typing import Any, NoReturn, override

from . import Refused

#: Why a refusal is vaguer than it could be, as every one of them ends.
WITHHELD = 'what was given is not repeated here, since it could be a secret'

#: How `argparse` opens its refusal of what no parser took, which it then
#: repeats as typed, word after word.
_UNRECOGNIZED = 'unrecognized arguments: '

#: An option in front of all that was not taken, up to its value. Lowercase
#: letters alone, so that no secret that starts with a dash, as a PEM key
#: does, is taken for an option's name; an option with a digit in it goes
#: unnamed for that.
_OPTION = re.compile(r'--[a-z]+(?:-[a-z]+)*(?=[= ]|$)')

#: The refusals of `argparse` that repeat nothing typed: what an argument is
#: missing or stands beside, by the names the parser declares.
_ITS_OWN_WORDS = re.compile(
    r'(argument [^:]+: )?(expected |not allowed with argument )'
    r'|the following arguments are required: |one of the arguments '
)

#: The refusals of `argparse` that quote what was typed, up to the quote.
_AHEAD_OF_A_QUOTE = re.compile(
    r"""((?:argument [^:]+: )?(?:invalid choice|invalid \w+ value|ignored explicit argument)):? ['"]"""
)

#: What `argparse` puts between the word it quotes and the values that a
#: parser declares.
_CHOICES = ' (choose from '

#: What a wrong word in the place of a subcommand, or of any argument that is
#: no option, is most often: `argparse` passes over an option it does not know,
#: and reads its value as that argument.
_LEFT_BY_AN_OPTION = (
    "; an option ahead of it that is misspelled, or is not this command's, leaves its value in that place"
)


class CommandParser(argparse.ArgumentParser):
    """A parser that takes an option only as spelled whole, and repeats no word it refuses but such an option's name.

    `argparse` takes any unambiguous beginning of an option for the option, by
    which a value behind `--token` becomes the path that `--token-file` names,
    and it quotes what it refuses.

    `add_subparsers` makes each subcommand's parser of its parent's class, so
    a tree whose root is one of these has no other kind in it.
    """

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(allow_abbrev=False, **kwargs)

    @override
    def error(self, message: str) -> NoReturn:
        """Refuse the command line; every refusal of `argparse` comes through here, as the sentence it would print.

        A refusal of the program's own, of arguments that do not go together,
        is a `Refused`: here its sentence would be withheld as well.
        """
        super().error(_without_what_was_typed(message))


def _without_what_was_typed(message: str) -> str:
    """`argparse`'s refusal without the words of the command line that it repeats.

    A sentence is passed on only as far as it is known to be the parser's own
    words. One that is not known, as another Python may have it, is withheld
    whole.
    """
    if message.startswith(_UNRECOGNIZED):
        option = _OPTION.match(message.removeprefix(_UNRECOGNIZED))
        if option is None:
            return f'the command line holds an argument that the command does not take; {WITHHELD}'
        return (
            f'{option.group()} is no option here: an option is spelled whole, as the --help of its command lists it; '
            f'{WITHHELD}'
        )
    ahead = _AHEAD_OF_A_QUOTE.match(message)
    if ahead is None:
        return message if _ITS_OWN_WORDS.match(message) else f'the command line is refused; {WITHHELD}'
    said = ahead.group(1)
    if said.endswith('invalid choice'):
        # From the last one on: the declared values stand behind whatever was typed.
        _, opening, choices = message.rpartition(_CHOICES)
        if opening:
            said = f'{said}{opening}{choices}'
        if not said.startswith('argument -'):
            said = f'{said}{_LEFT_BY_AN_OPTION}'
    return f'{said}; {WITHHELD}'


def read_named_file(path: str | Path, *, named_by: str) -> str:
    """The text of the file at `path`, refused in one line where it cannot be read.

    `named_by` is where the path was given, for the refusal to name: an
    option, or a prompt. The path itself is not in it, since a path that leads
    nowhere can be the secret, pasted where its file's name belongs.
    """
    try:
        return Path(path).expanduser().read_text()
    except OSError as exc:
        why = exc.strerror
    except UnicodeDecodeError:
        why = 'what it holds is not text'
    except RuntimeError:
        # What `expanduser` raises for a `~name` that is no user's.
        why = 'its ~ stands for no home directory'
    raise Refused(f'{named_by} takes the path of a file, and none can be read there: {why}; {WITHHELD}')
