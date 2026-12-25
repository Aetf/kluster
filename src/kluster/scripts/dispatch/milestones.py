"""The design a milestone waits for, which is all that a claim reads of one (dispatch.md §3.1, §4).

A milestone is a goal of any project, and its title says nothing here. One
that opens with a design names the design's issue in its description, on a
line of its own, `Design: Aetf/kluster-ops#N`, and a builder's work on it goes
ahead once that design has passed: its issue is approved, open or closed, and
nothing that blocks it is open. So an order between two milestones is the
forge's "blocked by" link: the review checkpoint of the earlier one blocks the
design issue of the later, and has passed once it is closed. A milestone that
names no design holds nothing back.
"""

from __future__ import annotations

import re

from .forge import LEDGER, Forge, Milestone

#: A line of a milestone's description that names its design, by whatever it
#: says after the word: marked up, indented or in any case, since one that is
#: not recognized would read as no gate.
_DESIGN = re.compile(r'^[\W_]*design[ \t*_]*:[ \t*_]*(?P<named>[^\r\n]*?)[ \t]*\r?$', re.M | re.I)
#: How such a line names the issue, which is read strictly.
_ISSUE = re.compile(rf'{re.escape(LEDGER)}#(?P<number>\d+)')

#: The label an operator's approval is recorded as (dispatch.md §4.1).
APPROVED = 'decision/lgtm'


def designs(milestone: Milestone) -> list[str]:
    """What each `Design:` line of `milestone`'s description names; empty where it has none."""
    return [line['named'] for line in _DESIGN.finditer(milestone.description)]


def waits(forge: Forge, design: str) -> list[str]:
    """What work that is built from `design`, as a milestone names it, still waits for; empty once it goes ahead."""
    named = _ISSUE.fullmatch(design)
    if named is None:
        return [f'the milestone names its design as {design!r}, and not on a line `Design: {LEDGER}#N`']
    number = int(named['number'])
    approved = APPROVED in forge.issue(number).labels
    return [
        *([] if approved else [f'the design issue #{number} is not approved (`{APPROVED}`)']),
        *(f'the design issue #{number} is blocked by {blocker}' for blocker in forge.blockers(number) if blocker.open),
    ]
