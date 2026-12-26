"""A slot-map source that needs nothing, and a row over it that needs the forge alone.

What a walk of the map delivers whatever became of the backend. Its own named
module for the reason `fake_gh` is one: `conftest` is not a name an import can
aim at.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from kluster import conventions
from kluster.scripts.credentials import slots
from kluster.scripts.credentials.github_secrets import Slot


@dataclass(frozen=True)
class AtHand(slots.SingleValue):
    """A source that answers with the value it was made with: no backend, no kit and no forge."""

    kind: ClassVar[str] = 'at-hand'

    text: str

    def describe(self) -> str:
        return 'a value of this case'

    def value(self, context: slots.Context) -> str:
        _ = context
        return self.text


#: A row pushed into a GitHub secret: one that needs the forge and no backend.
INTO_THE_FORGE = slots.Row(
    register='a value pushed into a repository secret',
    source=AtHand('a-pushed-copy'),
    targets=(Slot(repository=conventions.forge.DEPLOYMENT.full_name, name='A_PUSHED_COPY'),),
)
