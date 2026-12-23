"""The marker a field carrying credential material is declared with.

A record field is marked as holding a credential by the type it is declared
with, `Annotated[<its type>, Secret]` — `Annotated[str, Secret]`,
`Annotated[pulumi.Input[str], Secret]` — and a marked field is kept out of the
record's repr and out of its comparison:

    password: Annotated[str, Secret] = field(repr=False, compare=False)

**The marker says what the field is; the two annotations are what protect
it**, and `tests/test_secret_reprs.py` holds every marked field in the package
to both, reading the fields off the marker rather than off a list. Each
annotation covers a different printer. `repr=False` keeps the value out of the
record's repr, which a log line's `%r` and the first line of a failed
assertion print. `compare=False` keeps it out of pytest's explanation of a
failed `==` between two records, which drills into every compared field
whatever its repr. A record is a dataclass here, because a `NamedTuple` or a
`TypedDict` has no per-field repr control, and so may carry no marked field at
all.

**The marker changes nothing the type checker sees.** `Annotated[str,
Secret]` is `str` to it, so the field takes what it took before and its
readers read a `str`. A distinct type would let the checker refuse something,
but not the thing that leaks: a `NewType` over `str` refuses a bare `str` into
a marked field, which is harmless, and accepts a marked value into an unmarked
`str` field, because it is a subtype of `str` — and that is the leak. A
wrapper that is not a `str` would refuse that direction too, but only once
every reader unwraps it and every credential arrives wrapped from its source,
and no single such type spans what credential fields hold: strings, Pulumi
inputs, mappings of either, and library objects that carry a key inside them.
The marker spans all of them.

**What nothing here stops is a credential in a field nobody marked.** Neither
the checker nor the case can tell an unmarked `str` that holds a password from
one that holds a host name, and no case asks which of the two a new field
holds, so a new secret field is held to the two annotations from the commit
that marks it, and not before.

**What is marked is read in one place, `marked`**: the repr checks, the state
backend's bill of materials and the device files' secret outputs all ask it,
so the three cannot disagree about which field is a secret.
"""

from __future__ import annotations

import inspect
import sys
from typing import Annotated, ForwardRef, final, get_args, get_origin


@final
class Secret:
    """The `Annotated` metadata that marks a field as carrying credential material.

    Used as the class itself, never instantiated: what is read is whether the
    field's declared type names it, and what marks a field is that its author
    wrote it there.
    """


def marked(record: type) -> frozenset[str]:
    """The names `record` declares with the marker, its bases' included.

    At any depth of the declared type, because a marked type wrapped again is
    still marked: `Annotated[str, Secret] | None` is a secret field that may be
    absent, and a mapping of marked values is a field of secrets.

    Each annotation is evaluated in the module of the class that declares it,
    and no further than its own text: the marker sits in that text, while
    resolving the whole type would also have to resolve `pulumi.Input`, whose
    definition names `Output` by a string only Pulumi's own module can
    evaluate. A `NamedTuple` or a `TypedDict` keeps each annotation as a
    forward reference rather than a string, so that is evaluated the same way.
    A base outside this package is not read, the record itself aside: only
    code that imports `kluster` can declare its marker, and a library's
    annotations are written for its type checker rather than to evaluate at
    run time (`pulumi.Resource` names an `Input` it imports for the checker
    alone). So a record defined elsewhere, a test's double of a marked record
    among them, keeps the marker its `kluster` bases declare.
    """
    package = __name__.partition('.')[0]
    declared: dict[str, object] = {}
    for base in reversed(record.__mro__):
        if base is not record and base.__module__.partition('.')[0] != package:
            continue
        for name, annotation in inspect.get_annotations(base, eval_str=True).items():
            if isinstance(annotation, ForwardRef):
                module = annotation.__forward_module__ or base.__module__
                annotation = eval(annotation.__forward_arg__, vars(sys.modules[module]))
            declared[name] = annotation
    return frozenset(name for name, annotation in declared.items() if _carries(annotation))


def _carries(annotation: object) -> bool:
    """Whether a declared type names `Secret` as `Annotated` metadata, at any depth."""
    if get_origin(annotation) is Annotated and Secret in getattr(annotation, '__metadata__', ()):
        return True
    return any(_carries(argument) for argument in get_args(annotation))
