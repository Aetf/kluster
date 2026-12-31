"""`dispatch claim` asks the model gates that read briefs about the brief, once its preconditions pass.

The gate is this repository's `conclusion`, its canon read from the
checkout, beside copies of it the tests build, and the model a recorded
reply that finds one line of the brief. Each gate is shown the brief whole. Its findings land in the
dispatcher's log and the claim goes ahead, whatever status the gate's
calibration earns: a record that earns `blocking`, written here against a
copy of the gate, refuses nothing, and neither does such a gate where no
model can be asked, its canonical section does not read, or its samples
leave the brief undecided, each of which the log names. A gate whose
trigger names no brief, as a trigger of every path does not, asks nothing
about one. The command line hands the claim the brief's file, so
`dispatch claim` asks the gates as the step does.

A claim whose issue lost its label, or closed, between its check and its last
step, to a merge or an abandonment, still ends live on an open issue.

The command line names the claim's session from its environment, where Claude
Code's hook has put the name, and refuses one without a name of the form.

Of two sessions that claim one issue at once, one holds it, wherever the
second one's claim falls in the first one's (`_Stepped`). A claim that has
been quiet is ended by any session, with the time given to each step.

A claim handed the dispatches' directories writes the project's release age
at their root, or refuses with the forge untouched. The rest of the claim's
preconditions are `test_dispatch_ledger.py`'s.
"""

from __future__ import annotations

import itertools
import json
import logging
import re
import shlex
import shutil
import tomllib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import timedelta
from pathlib import Path
from typing import Any, cast

import process_sessions
import pytest
from gate_stub import Recorded, reply
from memory_forge import MemoryForge

from kluster.lib import workstation
from kluster.scripts.dispatch import brief, channel, claim, cli, ledger, products, record
from kluster.scripts.dispatch.forge import BODY, CODE, LEDGER, ForgeError, Pull, Update
from kluster.scripts.dispatch.gates import calibration, conclusion
from kluster.scripts.dispatch.gates import gate as model_gate
from kluster.scripts.dispatch.gates.model import KeyMissing, Model

ISSUE = 917
SESSION = 'session-a'
OTHER_SESSION = 'session-b'
#: Where the claim shows the brief of an issue in `area/cluster`, and the line of it the recorded reply finds.
SHOWN = ':brief/cluster/b-917-demo.md'
FOUND = 10

#: A brief whose prose holds a sentence of the gate's kind: a node to run on.
TEXT = """---
issue: 917
role: builder
done: The component merges and the gate passes.
owned: [src/kluster/components/apps/demo/]
closes: true
workspace: b-917-demo
---
Write the component.
Pin its pods to the worker node with a node selector.
"""


def _checkout(path: str) -> str | None:
    file = workstation.repo_root() / path
    return file.read_text() if file.is_file() else None


def _replies() -> Recorded:
    return Recorded([reply([{'path': SHOWN, 'line': FOUND, 'end_line': FOUND, 'why': 'It pins the pods to a node.'}])])


def _asking(*gates: model_gate.Gate, model: Callable[[], Model] | None = None) -> claim.Asking:
    return claim.Asking(gates or (model_gate.named('conclusion'),), _checkout, model or _replies().model)


def _forge(*labels: str, kind: type[MemoryForge] = MemoryForge) -> MemoryForge:
    forge = kind()
    forge.add(ISSUE, *(labels or ('area/cluster', 'kind/task')))
    return forge


def _dispatch() -> claim.Dispatch:
    return claim.Dispatch(brief=brief.read(TEXT.encode()), session=SESSION, file='b-917-demo.md')


def _blocking(tmp_path: Path) -> model_gate.Gate:
    """A copy of `conclusion` whose calibration record earns `blocking` for it as the checkout holds it."""
    copy = tmp_path / 'conclusion'
    _ = shutil.copytree(Path(conclusion.__file__).parent, copy, ignore=shutil.ignore_patterns('__pycache__'))
    gate = model_gate.Gate.load(copy, conclusion.GATE)
    canon = gate.canon(_checkout).text
    measured = calibration.Calibration(
        gate.hashes(canon),
        gate.measured(canon),
        'unread here',
        pull_requests=calibration.PULL_REQUESTS,
        findings=calibration.FINDINGS,
        recovered=calibration.FINDINGS,
        false_findings=0,
    )
    _ = (copy / model_gate.RECORD).write_text(measured.to_json())
    assert gate.record() == measured
    return gate


def _triggered_by(tmp_path: Path, name: str, *trigger: str) -> model_gate.Gate:
    """A copy of `conclusion` called `name`, whose trigger is `trigger`."""
    copy = tmp_path / name
    _ = shutil.copytree(Path(conclusion.__file__).parent, copy, ignore=shutil.ignore_patterns('__pycache__'))
    return model_gate.Gate.load(copy, replace(conclusion.GATE, trigger=trigger))


def _no_key() -> Model:
    raise KeyMissing('no model gates key on this machine')


def test_a_shadow_gates_findings_on_the_brief_are_logged_and_the_claim_goes_ahead(
    caplog: pytest.LogCaptureFixture,
) -> None:
    forge = _forge()
    replies = _replies()

    with caplog.at_level(logging.WARNING):
        verdict = claim.claim(forge, _dispatch(), ISSUE, _asking(model=replies.model))

    # Each gate is shown the brief whole, its front matter included.
    assert replies.requests
    assert all(line in r['messages'][0]['content'] for r in replies.requests for line in TEXT.splitlines())
    assert verdict.brief_evidence is not None
    found = {(r.gate, r.status, e.place) for r in verdict.brief_evidence.gates for e in r.findings}
    assert found == {('conclusion', calibration.Status.SHADOW, f'{SHOWN}:{FOUND}')}
    assert f'{SHOWN}:{FOUND}' in caplog.text
    assert ledger.CLAIMED in forge.issues_[ISSUE].labels


def test_the_brief_of_an_issue_outside_the_cluster_area_is_not_the_conclusion_gates(tmp_path: Path) -> None:
    asking = _asking(model_gate.named('conclusion'), _triggered_by(tmp_path, 'every-brief', ':brief/**'))

    verdict = claim.claim(_forge('area/dns', 'kind/task'), _dispatch(), ISSUE, asking)

    assert verdict.brief_evidence is not None
    assert [r.gate for r in verdict.brief_evidence.gates] == ['every-brief']


def test_a_blocking_gates_finding_on_the_brief_is_logged_and_refuses_nothing(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    forge = _forge()
    asking = _asking(_blocking(tmp_path))

    with caplog.at_level(logging.WARNING):
        verdict = claim.claim(forge, _dispatch(), ISSUE, asking)

    assert verdict.brief_evidence is not None
    assert [(r.status, [e.place for e in r.findings]) for r in verdict.brief_evidence.gates] == [
        (calibration.Status.BLOCKING, [f'{SHOWN}:{FOUND}'])
    ]
    assert f'conclusion, blocking: {SHOWN}:{FOUND}' in caplog.text
    assert ledger.CLAIMED in forge.issues_[ISSUE].labels


def test_where_no_model_can_be_asked_the_gates_ask_nothing_and_the_claim_goes_ahead(tmp_path: Path) -> None:
    shadow = claim.claim(_forge(), _dispatch(), ISSUE, _asking(model=_no_key))
    blocking = claim.claim(_forge(), _dispatch(), ISSUE, _asking(_blocking(tmp_path), model=_no_key))

    assert shadow.brief_evidence is not None
    assert [(r.gate, r.asked) for r in shadow.brief_evidence.gates] == [('conclusion', False)]
    assert blocking.brief_evidence is not None
    assert [(r.status, r.asked) for r in blocking.brief_evidence.gates] == [(calibration.Status.BLOCKING, False)]


def test_a_place_a_blocking_gate_left_undecided_on_the_brief_is_logged_and_the_claim_goes_ahead(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    unread = {**reply([]), 'content': [{'type': 'text', 'text': 'not a reply in the schema'}]}
    forge = _forge()
    model = Recorded([*_replies().bodies, unread, unread]).model

    with caplog.at_level(logging.WARNING):
        verdict = claim.claim(forge, _dispatch(), ISSUE, _asking(_blocking(tmp_path), model=model))

    assert verdict.brief_evidence is not None
    assert f'conclusion, blocking: {SHOWN}:{FOUND}: no verdict' in caplog.text
    assert f'conclusion, blocking: {SHOWN}:1–' in caplog.text
    assert ledger.CLAIMED in forge.issues_[ISSUE].labels


def test_a_blocking_gate_whose_canon_does_not_read_logs_that_it_asked_nothing_and_the_claim_goes_ahead(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    forge = _forge()

    def unread(_: str) -> str | None:
        return None

    asking = replace(_asking(_blocking(tmp_path)), canon=unread)

    with caplog.at_level(logging.INFO):
        verdict = claim.claim(forge, _dispatch(), ISSUE, asking)

    assert verdict.brief_evidence is not None
    assert 'conclusion on the brief, blocking: asked nothing: its canonical section does not read' in caplog.text
    assert ledger.CLAIMED in forge.issues_[ISSUE].labels


@pytest.mark.parametrize('closed', [False, True], ids=['its-issue-open', 'its-issue-closed'])
def test_a_claim_is_live_on_an_open_issue_though_the_last_dispatch_there_ended_since_its_check(closed: bool) -> None:
    """The check found the label, and it came off before the record landed: abandoned, or merged and closed."""
    forge = _forge()
    earlier = brief.read(TEXT.replace('b-917-demo', 'b-917-earlier').encode())
    _ = claim.claim(forge, claim.Dispatch(earlier, SESSION), ISSUE)

    def answers() -> Model:
        _ = claim.abandon(forge, ISSUE, SESSION, None)
        forge.issues_[ISSUE].open = not closed
        return _replies().model()

    _ = claim.claim(forge, _dispatch(), ISSUE, _asking(model=answers))

    # `claims` lists the open issues alone.
    assert [d.name.workspace for d in ledger.claims(forge).live[ISSUE]] == ['b-917-demo']


@dataclass
class _TakesOff(MemoryForge):
    """A forge on which another command's removal of the label lands right after the claim first puts it on."""

    taken: bool = False

    def relabel(self, number: int, *, add: Sequence[str] = (), remove: Sequence[str] = ()) -> None:
        super().relabel(number, add=add, remove=remove)
        if not self.taken:
            self.taken = True
            self.issues_[number].labels.discard(ledger.CLAIMED)


def test_a_claim_whose_label_came_off_as_it_went_on_labels_its_issue_again() -> None:
    forge = _forge(kind=_TakesOff)

    _ = claim.claim(forge, _dispatch(), ISSUE, _asking())

    assert [d.name.workspace for d in ledger.claims(forge).live[ISSUE]] == ['b-917-demo']


def test_the_command_line_hands_the_claim_the_brief_and_prints_what_the_gates_and_the_links_say(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    forge = _forge()
    forge.add(ISSUE + 1, 'area/cluster', 'kind/task', title='the reading')
    forge.link(ISSUE + 1, ISSUE)
    written = tmp_path / 'b-917-demo.md'
    _ = written.write_text(TEXT)
    monkeypatch.setattr(cli, 'Gh', lambda: forge)
    monkeypatch.setattr(claim, 'workstation_asking', _asking)
    built = products.Products(tmp_path / 'dispatch')
    monkeypatch.setattr(products, 'Products', lambda: built)
    monkeypatch.setenv(cli.SESSION, SESSION)

    with caplog.at_level(logging.WARNING):
        assert cli.main(['claim', str(ISSUE), str(written)]) == cli.DONE

    assert f'conclusion, shadow: {SHOWN}:{FOUND}' in caplog.text
    assert f'#{ISSUE + 1} (the reading)' in caplog.text
    assert ledger.CLAIMED in forge.issues_[ISSUE].labels
    assert (built.root / products.UV_SETTINGS).is_file()


@pytest.mark.parametrize('name', [None, '', 'two words', 'session/a', 'session-a\n'])
def test_a_claim_by_a_session_with_no_name_of_the_form_is_refused_with_the_forge_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str | None
) -> None:
    forge = _forge()
    written = tmp_path / 'b-917-demo.md'
    _ = written.write_text(TEXT)
    monkeypatch.setattr(cli, 'Gh', lambda: forge)
    if name is None:
        monkeypatch.delenv(cli.SESSION, raising=False)
    else:
        monkeypatch.setenv(cli.SESSION, name)

    assert cli.main(['claim', str(ISSUE), str(written)]) == cli.REFUSED

    assert not forge.issues_[ISSUE].comments
    assert ledger.CLAIMED not in forge.issues_[ISSUE].labels


@pytest.mark.parametrize(
    ('conversation', 'expected'),
    [({}, 'session-a'), ({'CLAUDE_CODE_REMOTE_SESSION_ID': 'cse_01ab'}, 'cse_01ab')],
    ids=['on a workstation', 'in a cloud container'],
)
def test_the_hook_at_a_sessions_start_names_it_to_the_commands_after(
    tmp_path: Path, conversation: dict[str, str], expected: str
) -> None:
    """Over the name of a session it was started from, whose environment it inherits."""
    settings = json.loads((workstation.repo_root() / '.claude' / 'settings.json').read_text())
    [hook] = [
        hook['command']
        for entry in settings['hooks']['SessionStart']
        for hook in entry['hooks']
        if cli.SESSION in hook['command']
    ]
    file = tmp_path / 'environment'
    env = {'CLAUDE_CODE_SESSION_ID': SESSION, 'CLAUDE_ENV_FILE': str(file), cli.SESSION: 'its-parent', **conversation}

    _ = process_sessions.run(['/bin/sh', '-c', hook], env=env, check=True, timeout=60)
    read = ['/bin/sh', '-c', f'. "$0" && printf %s "${cli.SESSION}"', str(file)]
    named = process_sessions.run(read, env=env, check=True, timeout=60, text=True).stdout

    assert named == expected
    assert cli.SESSION_NAME.fullmatch(named)


def test_a_gate_whose_trigger_names_no_brief_asks_nothing_about_one(tmp_path: Path) -> None:
    asking = _asking(model_gate.named('conclusion'), _triggered_by(tmp_path, 'everything', '**'))

    verdict = claim.claim(_forge(), _dispatch(), ISSUE, asking)

    assert verdict.brief_evidence is not None
    assert [r.gate for r in verdict.brief_evidence.gates] == ['conclusion']


def test_a_claim_leaves_the_projects_release_age_over_the_dispatches_directories(tmp_path: Path) -> None:
    """The one `uv` holds the project itself to, whatever stood there before."""
    built = products.Products(tmp_path / 'dispatch')
    built.root.mkdir()
    _ = (built.root / products.UV_SETTINGS).write_text('exclude-newer = "0 days"\n')

    _ = claim.claim(_forge(), _dispatch(), ISSUE, _asking(), built)

    project = tomllib.loads((workstation.repo_root() / 'pyproject.toml').read_text())['tool']['uv']
    held = tomllib.loads((built.root / products.UV_SETTINGS).read_text())
    assert held == {'exclude-newer': project['exclude-newer']}


def test_a_claim_that_cannot_write_the_release_age_leaves_the_forge_as_it_was(tmp_path: Path) -> None:
    """A file stands in the root's place, which refuses a write to every user."""
    root = tmp_path / 'dispatch'
    _ = root.write_text('')
    forge = _forge()

    with pytest.raises(OSError, match=root.name):
        _ = claim.claim(forge, _dispatch(), ISSUE, _asking(), products.Products(root))

    assert not forge.comments(ISSUE)
    assert ledger.CLAIMED not in forge.issues_[ISSUE].labels


# -- two at once ---------------------------------------------------------------


class _Stepped:
    """`forge`, with each of `before` run before the call to it of that number, counted from 1."""

    def __init__(self, forge: MemoryForge, before: dict[int, Callable[[], object]]) -> None:
        self.forge, self.before, self.calls, self.clock = forge, before, 0, forge.clock

    def __getattr__(self, name: str) -> Callable[..., object]:
        called = cast(Callable[..., object], getattr(self.forge, name))

        def call(*args: Any, **kwargs: Any) -> object:
            self.calls += 1
            if self.calls in self.before:
                _ = self.before[self.calls]()
            return called(*args, **kwargs)

        return call


def _claims(forge: MemoryForge, session: str) -> bool:
    """Whether the claim of the issue by `session`, under a workspace of its own, goes through."""
    own = brief.read(TEXT.replace('b-917-demo', f'b-917-{session}').encode())
    try:
        _ = claim.claim(forge, claim.Dispatch(own, session), ISSUE, now=forge.clock.now)
    except claim.Refused as exc:
        assert {refusal.precondition for refusal in exc.refusals} == {claim.Precondition.CLAIMED}
        return False
    return True


def _holders(forge: MemoryForge) -> list[str]:
    return [d.live.session for d in ledger.claims(forge).live.get(ISSUE, ())]


def _drops(_: object = None) -> None:
    raise ForgeError('unexpected EOF')


def _unclaimed(_: MemoryForge) -> None:
    """Nobody has claimed it before."""


def _after_a_death(forge: MemoryForge) -> None:
    """The second session has a claim there that died before its label, some time ago."""
    assert _claims(forge, OTHER_SESSION)
    forge.relabel(ISSUE, remove=[ledger.CLAIMED])
    forge.clock.now += claim.LABELS


def _met(before: Callable[[MemoryForge], object], falls: int, dies: int | None) -> tuple[bool, bool]:
    """Have a second session claim the issue right before the first one's call to the forge of number `falls`.

    The first one stops at its call `dies`, where one is given, and runs again.
    Of the two that say they hold the issue there is one, and the ledger names
    it. Whether each of the two calls was made.
    """
    forge, second = _forge(), list[bool]()
    _ = before(forge)
    steps: dict[int, Callable[[], object]] = {falls: lambda: second.append(_claims(forge, OTHER_SESSION))}
    stepped = _Stepped(forge, steps if dies is None else {**steps, dies: _drops})
    try:
        first = _claims(cast(MemoryForge, stepped), SESSION)
    except ForgeError:
        first = _claims(forge, SESSION)
    if second:
        assert [first, *second].count(True) == 1, (falls, dies)
        assert _holders(forge) == [SESSION if first else OTHER_SESSION], (falls, dies)
    return stepped.calls >= falls, dies is None or stepped.calls >= dies


@pytest.mark.parametrize('before', [_unclaimed, _after_a_death], ids=['unclaimed', 'claimed-once-and-died'])
def test_of_two_claims_at_once_one_holds_wherever_the_second_falls_in_the_first_and_the_first_stops(
    before: Callable[[MemoryForge], object],
) -> None:
    met = next(falls for falls in itertools.count(1) if not _met(before, falls, None)[0]) - 1
    assert met > 8, 'the claim makes a call for each thing it reads and writes'
    for falls in range(1, met + 1):
        _ = next(dies for dies in itertools.count(falls + 1) if not _met(before, falls, dies)[1])


def test_a_claim_holds_though_another_checked_before_it_is_recorded_right_after_it() -> None:
    forge, elsewhere = _forge(), _forge()
    assert _claims(elsewhere, OTHER_SESSION)
    [late] = elsewhere.comments(ISSUE)

    def follows(_: str) -> None:
        forge.after_write = None
        forge.comment(ISSUE, late.body)

    forge.after_write = follows

    assert _claims(forge, SESSION)
    assert _holders(forge) == [SESSION]


def test_a_claim_that_came_second_is_refused_again_while_the_first_ones_label_is_on_its_way() -> None:
    """Its own record, which holds nothing, stands after the first one's, and older ones before both."""
    forge = _forge()
    _after_a_death(forge)

    def first_one() -> None:
        forge.after_write = _drops
        with pytest.raises(ForgeError):
            _ = _claims(forge, 'session-c')
        forge.after_write = None

    # The first two calls read the issue and its comments.
    assert not _claims(cast(MemoryForge, _Stepped(forge, {3: first_one})), SESSION)
    assert len(forge.comments(ISSUE)) == 3
    assert not _claims(forge, SESSION)


def test_a_claim_that_died_before_its_label_holds_off_another_for_minutes_alone() -> None:
    forge = _forge()
    forge.after_write = _drops
    with pytest.raises(ForgeError):
        _ = _claims(forge, SESSION)
    forge.after_write = None

    forge.clock.now += claim.LABELS / 2
    assert not _claims(forge, OTHER_SESSION)
    forge.clock.now += claim.LABELS / 2
    assert _claims(forge, OTHER_SESSION)
    assert _holders(forge) == [OTHER_SESSION]


# -- the brief on the record ---------------------------------------------------


def test_the_record_shows_the_brief_to_the_letter_and_reads_whatever_the_brief_holds() -> None:
    forge = _forge()
    text = f'{TEXT}\n```json\n{{"event": "end"}}\n```\n\n~~~~\nfenced\n~~~~\n\n{record.HEADING}\n'

    _ = claim.claim(forge, claim.Dispatch(brief.read(text.encode()), SESSION), ISSUE)

    [comment] = forge.comments(ISSUE)
    assert f'\n~~~~~markdown\n{text}\n~~~~~\n' in comment.body
    assert _holders(forge) == [SESSION]


def test_a_brief_that_fits_no_comment_is_refused_by_as_much_as_it_is_too_long() -> None:
    """Before a gate is asked about it."""

    def claims(text: str) -> MemoryForge:
        forge = _forge()
        _ = claim.claim(forge, claim.Dispatch(brief.read(text.encode()), SESSION, file='b.md'), ISSUE, asking)
        return forge

    replies = _replies()
    asking = _asking(model=replies.model)
    text = f'{TEXT}{"a" * BODY}'

    with pytest.raises(claim.Refused) as refused:
        _ = claims(text)

    [refusal] = refused.value.refusals
    assert refusal.precondition is claim.Precondition.BRIEF_SIZE
    assert not replies.requests
    over = int(next(word for word in refusal.detail.split() if word.isdigit()))
    with pytest.raises(claim.Refused, match=' 1 character'):
        _ = claims(text[: 1 - over])
    [comment] = claims(text[:-over]).comments(ISSUE)
    assert len(comment.body) <= BODY


# -- a quiet claim -------------------------------------------------------------

#: The pull request that names the issue, one of another issue, and that issue.
PULL, OTHER_PULL, OTHER = 70, 71, 918
BRANCH = 'b-917-work'


def _held() -> MemoryForge:
    """A forge on which `SESSION` claimed the issue 30 hours ago, and has a pull request open."""
    forge = _forge()
    forge.add(OTHER, 'area/ops', 'kind/task')
    held = brief.read(TEXT.replace('workspace:', f'branch: {BRANCH}\nworkspace:').encode())
    _ = claim.claim(forge, claim.Dispatch(held, SESSION), ISSUE)
    forge.pulls_.append(Pull(PULL, f'Closes {LEDGER}#{ISSUE}', frozenset(), by_bot=False))
    forge.pulls_.append(Pull(OTHER_PULL, f'Closes {LEDGER}#{OTHER}', frozenset(), by_bot=False))
    forge.clock.now += timedelta(hours=30)
    return forge


def _taken(forge: MemoryForge) -> str:
    """The `end` record by which another session ends the claim an hour from now."""
    now = forge.clock.now + timedelta(hours=1)
    assert not claim.abandon(forge, ISSUE, OTHER_SESSION, None, now=now).standing
    assert not _holders(forge)
    return forge.comments(ISSUE)[-1].body


def _pushed(forge: MemoryForge, branch: str) -> None:
    forge.moves[branch] = [Update('a' * 40, 'b' * 40, forge.clock.now, mine=True)]


def _decided(forge: MemoryForge) -> None:
    forge.relabel(ISSUE, add=['decision/pending'])
    forge.relabel(ISSUE, remove=['decision/pending'])


#: What each says of the session that holds the claim, by whether it is a sign of it.
SIGNS: dict[str, tuple[Callable[[MemoryForge], object], bool]] = {
    'its-message-to-all': (lambda f: channel.say(f, SESSION, 'all', 'I read the disks.'), True),
    'its-words-on-another-pull-request': (lambda f: channel.say(f, SESSION, f'{CODE}#{OTHER_PULL}', 'Mine too.'), True),
    'a-review-of-its-pull-request': (lambda f: f.tell(CODE, PULL, '## Review\n\nFine.'), True),
    'a-persons-words-on-its-issue': (lambda f: f.tell(LEDGER, ISSUE, 'Go on.'), True),
    'a-push': (lambda f: _pushed(f, BRANCH), True),
    'a-ruling': (_decided, True),
    'nothing': (lambda f: None, False),
    'another-sessions-words-on-its-issue': (
        lambda f: channel.say(f, OTHER_SESSION, f'{LEDGER}#{ISSUE}', 'Hello?'),
        False,
    ),
    'a-review-of-anothers-pull-request': (lambda f: f.tell(CODE, OTHER_PULL, '## Review\n\nFine.'), False),
    'a-strangers-words-on-its-pull-request': (lambda f: f.write(CODE, PULL, f'**{SESSION}**', author='eve'), False),
    'a-push-to-anothers-branch': (lambda f: _pushed(f, 'b-918-work'), False),
}


@pytest.mark.parametrize(('happens', 'sign'), SIGNS.values(), ids=SIGNS)
def test_a_claim_is_quiet_once_its_session_has_given_no_sign_for_a_day(
    happens: Callable[[MemoryForge], object], sign: bool
) -> None:
    forge = _held()
    forge.add(30, 'area/ops-repo', 'kind/ops', channel.CHANNEL)
    _ = happens(forge)
    if sign:
        with pytest.raises(claim.Refused) as refused:
            _ = _taken(forge)
        assert [r.precondition for r in refused.value.refusals] == [claim.Precondition.CLAIMED]
        assert f'{forge.clock.now:%Y-%m-%d %H:%M}' in str(refused.value)
        assert _holders(forge) == [SESSION]
        forge.clock.now += timedelta(hours=23)

    ended = _taken(forge)

    assert f'dispatcher session `{SESSION}`' in ended
    if not sign:
        assert forge.posts[0].url in ended


@pytest.mark.parametrize('label', sorted(ledger.WAITS))
def test_a_claim_that_waits_for_the_operator_is_never_quiet(label: str) -> None:
    forge = _held()
    forge.relabel(ISSUE, add=[label])
    forge.clock.now += timedelta(days=9)

    with pytest.raises(claim.Refused, match=label):
        _ = _taken(forge)

    assert 'He is gone.' in _on_the_word(forge)


def test_a_claim_whose_pull_request_is_in_the_queue_is_never_quiet() -> None:
    forge = _held()
    forge.queue.append(PULL)
    forge.clock.now += timedelta(days=9)

    with pytest.raises(claim.Refused, match=f'#{PULL} is in the queue'):
        _ = _taken(forge)


def _on_the_word(forge: MemoryForge) -> str:
    _ = claim.abandon(forge, ISSUE, OTHER_SESSION, 'He is gone.', now=forge.clock.now)
    return forge.comments(ISSUE)[-1].body


@pytest.mark.parametrize('named', [None, 'b-917-demo'], ids=['the-claim', 'by-name'])
def test_an_abandonment_that_stopped_before_the_label_came_off_is_finished_by_any_session(named: str | None) -> None:
    forge = _held()
    forge.after_write = _drops
    with pytest.raises(ForgeError):
        _ = claim.abandon(forge, ISSUE, SESSION, None, named)
    forge.after_write = None
    assert ledger.CLAIMED in forge.issues_[ISSUE].labels

    _ = claim.abandon(forge, ISSUE, OTHER_SESSION, None, named, now=forge.clock.now)

    assert _claims(forge, OTHER_SESSION)


# -- sibling finished issue-only designs --------------------------------------

DESIGN_TEXT = """---
issue: 917
role: design
done: The design stands on the issue.
owned: []
workspace: d-917
---
Write the design on the issue.
"""


def _claim_design(forge: MemoryForge) -> None:
    _ = claim.claim(forge, claim.Dispatch(brief.read(DESIGN_TEXT.encode()), SESSION), ISSUE, now=forge.clock.now)


def test_claiming_beside_a_finished_issue_design_warns_without_recording_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    forge = _forge()
    _claim_design(forge)
    forge.clock.now += timedelta(minutes=15)
    forge.comment(ISSUE, '# Design: split\n\nReady.')
    written = tmp_path / 'b-917-demo.md'
    _ = written.write_text(TEXT)
    monkeypatch.setattr(cli, 'Gh', lambda: forge)
    monkeypatch.setattr(claim, 'workstation_asking', _asking)
    built = products.Products(tmp_path / 'dispatch')
    monkeypatch.setattr(products, 'Products', lambda: built)
    monkeypatch.setenv(cli.SESSION, SESSION)

    with caplog.at_level(logging.WARNING):
        assert cli.main(['claim', str(ISSUE), str(written)]) == cli.DONE

    assert 'workspace d-917' in caplog.text
    assert '2026-12-24 12:15 UTC' in caplog.text
    assert f"`dispatch abandon {ISSUE} --dispatch 'workspace d-917'`" in caplog.text
    posted = forge.thread(ISSUE)[-1]
    data = record.carried(ISSUE, posted, record.HEADING, record.VERSION)
    assert data is not None and 'finished_designs' not in data
    assert 'd-917' not in posted.body
    assert {d.name.workspace for d in ledger.claims(forge).live[ISSUE]} == {'d-917', 'b-917-demo'}


_REVIEW_TEXT = '---\nissue: 917\nrole: review\ndone: Review posted.\nowned: []\nworkspace: r-917\npr: 42\n---\n'


@pytest.mark.parametrize(
    'next_brief',
    [DESIGN_TEXT.replace('The design stands', 'Round 2 stands'), _REVIEW_TEXT],
    ids=['the-same-design', 'a-review'],
)
def test_claiming_the_finished_design_again_or_a_review_beside_it_does_not_warn(next_brief: str) -> None:
    forge = _forge()
    _claim_design(forge)
    forge.comment(ISSUE, '# Design: round 1')

    verdict = claim.claim(forge, claim.Dispatch(brief.read(next_brief.encode()), SESSION), ISSUE, now=forge.clock.now)

    assert verdict.finished_designs == ()


# -- dispatches of one issue that share a workspace or a branch ---------------

#: One issue's live dispatches: a design's workspace built in on two branches, and one of those branches with another
#: workspace and with none.
SHARING = [
    record.Name('d-917', None),
    record.Name('d-917', 'one'),
    record.Name('d-917', 'two'),
    record.Name('b-917', 'one'),
    record.Name(None, 'one'),
]


def _claim_as(forge: MemoryForge, name: record.Name, **front: object) -> claim.Verdict:
    """Claim the issue as `name`: a design where it has no branch, and a build otherwise."""
    fields = {
        'issue': ISSUE,
        'role': 'builder' if name.branch else 'design',
        'done': 'It stands.',
        'owned': ['x.py'] if name.branch else [],
        **({'closes': False} if name.branch else {}),
        **{key: value for key, value in name.as_json().items() if value is not None},
        **front,
    }
    text = ''.join(f'{key}: {json.dumps(value)}\n' for key, value in fields.items())
    dispatch = claim.Dispatch(brief.read(f'---\n{text}---\n'.encode()), SESSION)
    return claim.claim(forge, dispatch, dispatch.brief.front.issue, now=forge.clock.now)


def _type(forge: MemoryForge, said: str) -> tuple[record.Name, ...]:
    """Run the one `dispatch abandon` that `said` prints, as a shell reads it, and give what it ended."""
    (command,) = re.findall(r'`dispatch (abandon [^`]+)`', said)
    args = cli.build_parser().parse_args(shlex.split(command))
    return claim.abandon(forge, args.issue, SESSION, None, args.dispatch, now=forge.clock.now).ended


@pytest.mark.parametrize('name', SHARING, ids=str)
def test_the_command_printed_for_a_dispatch_ends_it_and_none_that_shares_its_workspace_or_branch(
    name: record.Name,
) -> None:
    forge = _forge()
    for one in SHARING:
        _ = _claim_as(forge, one)

    assert _type(forge, ledger.ending(ISSUE, name)) == (name,)

    assert [d.name for d in ledger.claims(forge).live[ISSUE]] == [one for one in SHARING if one != name]


def test_a_workspace_that_several_dispatches_have_ends_none_and_is_told_what_ends_each() -> None:
    forge = _forge()
    design, build = record.Name('d-917', None), record.Name('d-917', 'one')
    for one in (design, build):
        _ = _claim_as(forge, one)

    with pytest.raises(claim.Refused) as refused:
        _ = claim.abandon(forge, ISSUE, SESSION, None, 'd-917')

    (refusal,) = refused.value.refusals
    assert refusal.precondition is claim.Precondition.AMBIGUOUS
    assert all(ledger.ending(ISSUE, one) in refusal.detail for one in (design, build))
    assert [d.name for d in ledger.claims(forge).live[ISSUE]] == [design, build]


def test_a_session_that_builds_is_told_what_ends_its_build_and_not_the_review_beside_it() -> None:
    forge = _forge()
    build = record.Name('b-917', 'one')
    _ = _claim_as(forge, build, session_builds=True)
    _ = _claim_as(forge, record.Name('r-917', None), role='review', pr=42)
    forge.add(918, 'area/cluster', 'kind/task')

    with pytest.raises(claim.Refused) as refused:
        _ = _claim_as(forge, record.Name('b-918', 'two'), issue=918)

    assert _type(forge, str(refused.value)) == (build,)
