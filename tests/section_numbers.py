"""The section numbers a markdown document offers a `§` reference to land on.

Every suite that resolves a `§N` against a document reads them here, by
`kluster.scripts.dispatch.paths.sections`, which states what a number lands on
and by which an owned path narrowed to a section is held to its lines.
`test_docs_sections`' docstring is where it is argued.
"""

from __future__ import annotations

from kluster.scripts.dispatch import paths


def sections(text: str) -> set[str]:
    """Every number a reference into this text can land on."""
    return set(paths.sections(text))
