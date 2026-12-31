"""`dispatch gates <pr>`, its model half: every gate the change triggers, asked, and the findings comment posted.

It runs after `prcheck`'s deterministic checks, on the same pull request
read from the same local store. A gate runs where the change touches a path
its trigger matches, and is shown each file and commit message its trigger
matches (`view.parts`), and its tools read the repository at the pull
request's head and at its merge base with the base branch (`tree`); its
canonical section is read from the tree at the head, so a change to the
canon is judged by the canon it makes. How a gate is made ready to ask,
and how the gates are asked, is shared with the claim, which asks the gates about a brief (`prepare`, `asked`): a gate's
status is its calibration record's only while that record measured the
gate as it now runs (`calibration.standing`); a gate whose canonical
section does not read asks nothing, and its line in the comment says why;
so does every gate where no model can be asked, for a key this workstation
does not hold (`messages`). So does every gate of a run whose record would
not fit in one comment even as verdicts alone (`comment.fits`): their
answers are dropped, and the comment says why.

A pull request's run draws each gate's examples from every case of its
history (`examples`). The claim asks about a brief without them: its
verdict blocks nothing, and no record measures how a gate reads a brief
(model-gates.md §2.2), so nothing would show whether examples help it.

The comment of a run at the head the pull request already has a comment of
is edited in place, keeping the appeals that comment records; a run at a new
head posts a new one. A run no gate's trigger matches posts nothing.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace

from ..prcheck import Git
from . import ask, calibration, comment, examples, view
from . import gate as model_gate
from .change import Change, change
from .forge import GateForge, PullComment
from .model import KeyMissing, Messages, Model, key
from .tree import Tree, TreeGit

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Posted:
    """What a run left on the pull request."""

    evidence: comment.Evidence
    #: Whether it edited a comment the head already had, rather than posting one.
    edited: bool

    @property
    def unasked(self) -> bool:
        """Whether none of the gates that were triggered could be asked, so that the run judged nothing."""
        return bool(self.evidence.gates) and all(not ran.asked and not ran.dropped for ran in self.evidence.gates)


def findings_comment(comments: Sequence[PullComment], head: str) -> PullComment | None:
    """The findings comment of `head` this account wrote, the latest where there are several."""
    found = [c for c in comments if c.mine and comment.head_of(c.body) == head]
    return found[-1] if found else None


def messages() -> Model:
    """The model the gates ask, through the key this workstation holds for them. Raises `KeyMissing`."""
    return Messages.with_key(key())


@dataclass(frozen=True)
class Prepared:
    """A gate ready to ask: the gate, the link to its rule, its status and why, and what it asks."""

    gate: model_gate.Gate
    rule: str
    status: calibration.Status
    why: str
    asked: ask.Asked


def _unasked(g: model_gate.Gate, status: calibration.Status, why: str, rule: str = '') -> comment.Ran:
    return comment.Ran(g.name, g.spec.model, status, why, rule, (), asked=False)


def prepare(
    g: model_gate.Gate,
    canon: Callable[[str], str | None],
    changed: Change,
    tree: Tree,
    at: str | None = None,
    examples: examples.Library | None = None,
) -> Prepared | comment.Ran:
    """`g` ready to ask about `changed`, its tools reading `tree`, its canonical section read through `canon`; where it cannot ask, why.

    Its status is what its calibration record earns against the gate as it
    now runs. A gate whose section does not read asks nothing, and stays
    blocking where its record earned that: a canon moved out from under a
    gate does not open it. `at` is the commit whose tree `canon` reads, which
    the link to the rule names; a tree that is no commit, a checkout, gives
    no link. With `examples`, its prompt carries the examples drawn from
    every case of its history for the paths it is shown; without, none.
    """
    try:
        section = g.canon(canon)
    except model_gate.GateUnreadable as exc:
        record = g.record()
        status = (
            calibration.Status.BLOCKING if record is not None and not record.shortfalls() else calibration.Status.SHADOW
        )
        log.error('%s asks nothing: %s', g.name, exc)
        return _unasked(g, status, f'its canonical section does not read: {exc}')
    status, why = calibration.standing(g.record(), g.hashes(section.text))
    rule = g.rule(at, section) if at is not None else ''
    parts = view.parts(changed, g.spec.trigger)
    shown = '' if examples is None else examples.prompt(g.name, g.cases(), [p.path for p in parts])
    asking = ask.Asked(system=g.system(section.text), model=g.spec.model, parts=parts, tree=tree, examples=shown)
    return Prepared(g, rule, status, why, asking)


def asked(prepared: Sequence[Prepared], model: Callable[[], Model]) -> list[comment.Ran]:
    """Each prepared gate, asked; each recorded as asking nothing where no model can be asked.

    How many items each gate's samples judged clean, which were set aside,
    is logged by call (`ask.findings`); the findings they made on no line the
    change writes are logged, by path, and dropped (`ask.written`).
    """
    try:
        judged = ask.judge([p.asked for p in prepared], model)
    except KeyMissing as exc:
        log.error('the gates ask nothing: %s', exc)
        return [_unasked(p.gate, p.status, f'no model could be asked: {exc}', p.rule) for p in prepared]
    for p, found in zip(prepared, judged, strict=True):
        ask.log_clean(p.gate.name, found.clean)
        ask.log_dropped(p.gate.name, found.dropped)
    return [
        comment.Ran(
            gate=p.gate.name,
            model=p.gate.spec.model,
            status=p.status,
            why=p.why,
            rule=p.rule,
            entries=tuple(found.entries),
        )
        for p, found in zip(prepared, judged, strict=True)
    ]


def review(
    forge: GateForge, git: Git, number: int, gates: Sequence[model_gate.Gate], model: Callable[[], Model]
) -> Posted | None:
    """Run every gate pull request `number` triggers and post or edit its findings comment; None where none ran."""
    pull = forge.pull_request(number)
    base = git.merge_base(pull.base, pull.head)
    changed = change(git, base, pull.head)
    triggered = [g for g in gates if g.triggered(changed.paths)]
    if not triggered:
        log.info('#%d: no model gate is triggered by the paths it changes', number)
        return None
    log.info('#%d: running %s', number, ', '.join(g.name for g in triggered))
    prepared: list[Prepared] = []
    unread: list[comment.Ran] = []
    library = examples.Library(git, forge)
    tree = Tree(TreeGit(git.root), pull.head, base)
    for g in triggered:
        ready = prepare(g, lambda path: git.text(pull.head, path), changed, tree, pull.head, library)
        if isinstance(ready, Prepared):
            prepared.append(ready)
        else:
            unread.append(ready)
    ran = asked(prepared, model)
    if not comment.fits(comment.Evidence(pull.head, tuple(ran + unread))):
        log.error('#%d: the gates answered more than one findings comment holds; their answers are dropped', number)
        ran = [
            replace(
                r,
                why=f'its {len(r.entries)} places would not fit in one comment, with the other gates',
                entries=(),
                asked=False,
                dropped=True,
            )
            for r in ran
        ]
    held = findings_comment(forge.pull_comments(number), pull.head)
    evidence = comment.Evidence(pull.head, tuple(ran + unread)).appealed(comment.parse(held.body) if held else None)
    body = comment.render(evidence)
    if held is not None:
        log.info('#%d: editing the findings comment of %s', number, pull.head[:12])
        forge.edit(held.id, body)
    else:
        log.info('#%d: posting the findings comment of %s', number, pull.head[:12])
        forge.post(number, body)
    return Posted(evidence, edited=held is not None)


def refuses(deterministic: int, posted: Posted | None) -> bool:
    """Whether `dispatch gates` exits non-zero: on a deterministic finding, or where a blocking gate cannot pass.

    So does a run whose triggered gates could none of them be asked
    (`Posted.unasked`), which judged nothing. A blocking gate cannot pass while
    it holds a finding or a place its samples left undecided that no appeal
    answers, or asked nothing, so a gate that blocks never fails open. A shadow
    gate decides nothing here, whatever it found, or failed to ask beside one
    that was.
    """
    if deterministic:
        return True
    if posted is None:
        return False
    evidence = posted.evidence
    return (
        posted.unasked
        or bool(evidence.unanswered)
        or any(r.status is calibration.Status.BLOCKING and r.unheard for r in evidence.gates)
    )
