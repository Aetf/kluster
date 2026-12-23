"""A ledger and a code repository held in memory: the forge `dispatch` reads and writes, for the cases.

Its own named module because the cases of `dispatch` and of `dispatch-hook`
both run against it, and a test module is not imported by another
(`tests/test_suite_imports.py`). A record `dispatch claim` writes into it is
read back through the same calls `dispatch` makes of GitHub. `requests` holds
each pull request as `gh pr view` reads it whole.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from kluster.scripts.dispatch.forge import Carrier, Comment, ForgeError, Issue, LabelEvent, Milestone, Pull, PullRequest


@dataclass
class _Issue:
    number: int
    title: str
    milestone: str | None
    labels: set[str] = field(default_factory=set[str])
    open: bool = True
    comments: list[Comment] = field(default_factory=list[Comment])


@dataclass
class MemoryForge:
    """A ledger and a code repository held in memory."""

    issues_: dict[int, _Issue] = field(default_factory=dict[int, _Issue])
    milestones_: dict[str, Milestone] = field(default_factory=dict[str, Milestone])
    pulls_: list[Pull] = field(default_factory=list[Pull])
    #: Each pull request, by number, as `gh pr view` reads it whole.
    requests: dict[int, PullRequest] = field(default_factory=dict[int, PullRequest])
    #: The labels the code repository has.
    defined: set[str] = field(default_factory=set[str])
    #: Each label on a pull request, by both, with the event that put it on.
    carried: dict[tuple[int, str], LabelEvent] = field(default_factory=dict[tuple[int, str], LabelEvent])
    _label_events: int = 0

    def add(self, number: int, milestone: str | None, *labels: str, title: str = 'a task', open_: bool = True) -> None:
        self.issues_[number] = _Issue(number, title, milestone, set(labels), open_)

    def issue(self, number: int) -> Issue:
        i = self.issues_[number]
        return Issue(i.number, i.title, i.open, frozenset(i.labels), i.milestone)

    def issues(self, *, label: str | None = None, milestone: str | None = None, closed: bool = False) -> list[Issue]:
        return [
            self.issue(i.number)
            for i in self.issues_.values()
            if (closed or i.open) and (label is None or label in i.labels) and (milestone in (None, i.milestone))
        ]

    def milestones(self) -> list[Milestone]:
        return list(self.milestones_.values())

    def comments(self, number: int) -> list[Comment]:
        return list(self.issues_[number].comments)

    def comment(self, number: int, body: str) -> None:
        self.issues_[number].comments.append(Comment(body, mine=True))

    def relabel(self, number: int, *, add: Sequence[str] = (), remove: Sequence[str] = ()) -> None:
        labels = self.issues_[number].labels
        assert not set(remove) - labels, 'gh refuses to remove a label the issue does not carry'
        labels.difference_update(remove)
        labels.update(add)

    def reopen(self, number: int, comment: str) -> None:
        self.issues_[number].open = True
        self.comment(number, comment)

    def create(self, *, title: str, body: str, labels: Sequence[str], milestone: str) -> str:
        number = max(self.issues_, default=0) + 1
        self.add(number, milestone, *labels, title=title)
        return f'https://github.com/Aetf/kluster-ops/issues/{number}'

    def pulls(self) -> list[Pull]:
        return list(self.pulls_)

    def pull_request(self, number: int) -> PullRequest:
        return self.requests[number]

    def defines_label(self, label: str) -> bool:
        return label in self.defined

    def carriers(self, label: str) -> list[Carrier]:
        return [
            Carrier(number, self.pull_request(number).head, updated=f'by event {event.id}')
            for (number, carried), event in self.carried.items()
            if carried == label and self.requests[number].state == 'OPEN'
        ]

    def labeled(self, number: int, label: str) -> LabelEvent | None:
        return self.carried.get((number, label))

    def label_pull(self, number: int, label: str) -> None:
        # GitHub creates a label the repository does not have.
        self.defined.add(label)
        if (number, label) not in self.carried:
            self._label_events += 1
            # All in one second, which the event's id orders.
            self.carried[number, label] = LabelEvent('2026-12-23T12:00:00Z', self._label_events)

    def unlabel_pull(self, number: int, label: str) -> None:
        if self.carried.pop((number, label), None) is None:
            raise ForgeError('Label does not exist (HTTP 404)')
