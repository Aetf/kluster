"""What a `StackReference` hands back in place of an output's value, and the read that refuses it.

A machine fact crosses a stack boundary as a stack output read through a
`StackReference` (framework/pulumi.md §3.1), and what the reference reads back
is not always what the producer published. Measured at the pinned SDK
(framework/pulumi.md §1.4, §3.1), in place of a value it can hand over:

-   `None`, for an output the producer has not published -- the state of a
    stack that has never been applied, or was applied before it exported that
    output -- and, in an update, for one a targeted apply of the producer wrote
    as Pulumi's unknown sentinel;
-   an unknown, in a preview, for every output of a producer that holds that
    sentinel in any of them;
-   `{}`, for a secret the reading stack cannot decrypt;
-   no key at all, for an entry the producer holds as null, at any depth: the
    SDK drops every key whose value reads back as `None`, so a mapping whose
    entry the producer holds as null arrives without that entry, and an entry
    holding the unknown sentinel does the same in an update.

Carried on unchecked, each of them becomes something a resource takes as a
value -- `str(None)` is `"None"`, a mapping without the entry a reader needs
quietly finds nothing -- so a program that hands an output to a resource reads
it through a reader built on this module, and anything but a usable value
stops the run at the read, naming the output and what it held and never the
value itself.

What every such reader shares is here: `read`, which hands the output to the
reader's check unknowns included (`run_with_unknowns`), so a preview refuses
what an update would; and the classification that finds, whatever the value's
shape, what stands in its place, and says it in words for the reader's
refusal -- `not_a_mapping` where a mapping goes, `not_a_string` where a string
goes, `not_an_ocid` where an OCI resource's OCID goes, `not_a_name` where a
mapping's key goes. Each answers with that
sentence, or `None` for a value of its shape, and the reader raises its own
refusal with the sentence in it. A missing key is caught only where the
reader knows to expect it, so that check stays with each reader.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import cast

import pulumi
from pulumi.output import Unknown

__all__ = (
    'OCID_PREFIX',
    'not_a_mapping',
    'not_a_name',
    'not_a_string',
    'not_an_ocid',
    'read',
)

#: What every OCID starts with: the version of its format, which is the only one
#: OCI issues (`ocid1.<resource type>.<realm>.[region].<unique id>`).
OCID_PREFIX = 'ocid1.'

#: Why a value can be absent or unknown, said once for every refusal that finds one.
_UNAPPLIED = (
    "a targeted apply of the producing stack wrote it as Pulumi's unknown sentinel (framework/pulumi.md §1.4), "
    'and the rest of that stack has to be applied first'
)


def read[T](reference: pulumi.StackReference, output: str, check: Callable[[object], T]) -> pulumi.Output[T]:
    """The output `output` of the referenced stack, passed through `check`, in a preview as in an update.

    A plain `apply` does not run on an unknown in a preview, which would go on
    over nothing; this one does, so `check` refuses an unknown where it finds
    one.
    """
    return reference.get_output(output).apply(check, run_with_unknowns=True)


def not_a_mapping(value: object) -> str | None:
    """What `value` is, in words, if it is not a non-empty mapping; `None` if it is one."""
    if isinstance(value, Mapping):
        if cast('Mapping[object, object]', value):
            return None
        return (
            'an empty mapping, which is also how a StackReference reads back a secret it could not decrypt: '
            "either the producing stack published no entries, or this stack cannot open the producer's secrets"
        )
    return _absent_or_other(value)


def not_a_string(value: object) -> str | None:
    """What `value` is, in words, if it is not a non-empty string; `None` if it is one.

    A non-empty string is what a reader parses further.
    """
    if isinstance(value, str):
        return None if value else 'an empty string'
    if isinstance(value, Mapping):
        return (
            'a mapping, which is how a StackReference reads back a secret it could not decrypt: this stack '
            "cannot open the producing stack's secrets"
        )
    return _absent_or_other(value)


def not_an_ocid(value: object) -> str | None:
    """What `value` is, in words, if it is not an OCID; `None` if it is one."""
    said = not_a_string(value)
    if said is not None:
        return said
    return None if cast('str', value).startswith(OCID_PREFIX) else 'a string that is not an OCID'


def not_a_name(key: object) -> str | None:
    """What `key`, a mapping's key, is, in words, if it is not a name; `None` if it is one."""
    return None if isinstance(key, str) else f'a {type(key).__name__} key'


def _absent_or_other(value: object) -> str:
    """What `value` is, for a value that is neither a string nor a mapping."""
    if value is None:
        return f'absent: the producing stack has not published it, or {_UNAPPLIED}'
    if isinstance(value, Unknown):
        return (
            "unknown, which is how a preview reads every output of a stack holding Pulumi's unknown sentinel in any "
            f'of them: {_UNAPPLIED}'
        )
    return f'a {type(value).__name__}'
