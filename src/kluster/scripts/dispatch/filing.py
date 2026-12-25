"""`dispatch file`: a task filed only with what dispatch.md §4 says every task carries."""

from __future__ import annotations

import logging
from collections.abc import Sequence

from . import ledger
from .forge import Forge, ForgeError

log = logging.getLogger(__name__)


class FilingRefused(ValueError):
    """The issue lacks a label family, or names a milestone that is not open."""


def file(
    forge: Forge,
    *,
    title: str,
    body: str,
    labels: Sequence[str],
    milestone: str | None = None,
    blocks: int | None = None,
) -> str:
    """File the task; its URL. Nothing is filed when anything is lacking.

    With `blocks`, the new issue blocks that one, by the forge's own link. A
    `ForgeError` that says the issue is filed leaves the link to be set.
    """
    lacks = ledger.missing(labels)
    if lacks:
        raise FilingRefused(f'the issue lacks {", ".join(lacks)} (dispatch.md §4)')
    if milestone is not None:
        log.info('reading the open milestones')
        if not any(m.open and m.title == milestone for m in forge.milestones()):
            raise FilingRefused(f'{milestone!r} is not an open milestone of the ledger')
    if blocks is not None and not forge.issue(blocks).open:
        raise FilingRefused(f'#{blocks} is closed, so nothing waits for what blocks it')
    log.info('filing %r', title)
    url = forge.create(title=title, body=body, labels=labels, milestone=milestone)
    if blocks is not None:
        log.info('linking it as what blocks #%d', blocks)
        try:
            forge.link(int(url.rsplit('/', 1)[1]), blocks)
        except ForgeError as exc:
            raise ForgeError(
                f'{url} is filed, and not linked, so #{blocks} does not wait for it: set "blocked by" on the page of '
                f'#{blocks}, and file nothing again: {exc}'
            ) from exc
    return url
