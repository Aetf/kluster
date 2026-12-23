"""Reading configuration that is not a plain string.

Most of what this program needs is a decision, and decisions are code. A few
things are not: an address was written into every lease on the LAN long before
this program existed, a machine reported a global address one boot after it was
declared, an operator supplies the list of people an alert goes to, an operator
supplies the public keys that may log in to an appliance. Those arrive as
configuration, from a stack's configuration object or from a file beside the
code that reads it.

Either way it arrives untyped — `require_object` hands back whatever the YAML
held, `require_secret_object` the same inside a secret output, and a file is
bytes — so it crosses into the program through here, at one narrow place that
turns it into something the type checker can see and reports a shape mistake
by name instead of by traceback (rfc-002 §10.4).
"""

from __future__ import annotations

from pathlib import Path
from typing import cast

from kluster.lib import Refused

__all__ = ('ShapeRefused', 'lines', 'strings', 'text')


class ShapeRefused(Refused, TypeError):
    """A configuration value refused for its shape, by name and never by value.

    A `TypeError` as well, so that a reader that turns a `TypeError` of a
    value's shape into a refusal of its own receives it. Its sentence names the value as the caller gave it, and
    what the value was instead.
    """


def text(value: object, what: str) -> str:
    """`value` as a non-empty string, or a `ShapeRefused` saying what it is instead.

    The single-value case of `strings`, for the places a structured answer
    would otherwise be coerced into one silently — a `None` that becomes the
    four characters `null`, an object that becomes its JSON.

    **The refusal names the type and never the value**, so every caller may
    hand it a value that must not reach a log — a credential, or ciphertext
    — and log what it raises: a stack output on its way into a GitHub secret
    (`credentials.slots.StateRead`), and a sealed value's ciphertext on its way
    into a SealedSecret (`kluster.lib.k8s.sealed_ciphertext`). What the
    operator has to fix is the value's shape, which the type is, and `what`
    already names which value it was.
    """
    if not isinstance(value, str):
        raise ShapeRefused(f'{what} must be a non-empty string, and is {type(value).__name__}')
    if not value:
        raise ShapeRefused(f'{what} must be a non-empty string, and is empty')
    return value


def strings(value: object, what: str) -> tuple[str, ...]:
    """`value` as a list of non-empty strings, or a `ValueError` saying what shape it is.

    **The refusal names the shape and never the value**, for `text`'s reason:
    what this raises is logged, and a list that arrives this way may be
    private — the budget alerts' recipients are personal mailboxes. What the
    operator has to correct is the line they wrote, so the refusal says which
    entry is wrong by its position and what it is instead: a type, or empty.

    A `ValueError` and not `text`'s `ShapeRefused`, since only a declaration
    calls this (style/python.md, "The receiver of a refusal decides its
    type").
    """
    if not isinstance(value, list):
        raise ValueError(f'{what} must be a list, not {type(value).__name__}')
    entries = cast('list[object]', value)
    for position, entry in enumerate(entries, start=1):
        if not isinstance(entry, str):
            raise ValueError(
                f'{what} must be a list of non-empty strings, and entry {position} is {type(entry).__name__}'
            )
        if not entry:
            raise ValueError(f'{what} must be a list of non-empty strings, and entry {position} is empty')
    return tuple(cast('list[str]', entries))


#: What introduces a comment in the line-per-value files this repository reads
#: — SSH `authorized_keys`, an `age` identity as `age-keygen` prints it, a
#: recipient list. All three spell it the same way.
COMMENT = '#'


def lines(path: Path, what: str) -> tuple[str, ...]:
    """`path` as its non-empty, non-comment lines, or a `FileNotFoundError`/`ValueError` saying which file.

    The shape a line-per-value file has: blank lines and `#` comments are the
    author's, everything else is a value. An absent file and an empty one are
    both refused by name, because a caller asking for this asks for values —
    a silent empty answer is how a missing operator key becomes an appliance
    nobody can log in to.
    """
    if not path.is_file():
        raise FileNotFoundError(f'{what}: no such file {path}')
    found = tuple(
        stripped
        for line in path.read_text().splitlines()
        if (stripped := line.strip()) and not stripped.startswith(COMMENT)
    )
    if not found:
        raise ValueError(f'{what}: {path} holds no values, only blank and commented lines')
    return found
