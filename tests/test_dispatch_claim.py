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

A claim handed the dispatches' directories writes the project's release age
at their root, or refuses with the forge untouched. The rest of the claim's
preconditions are `test_dispatch_ledger.py`'s.
"""

from __future__ import annotations

import json
import logging
import shutil
import tomllib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

import process_sessions
import pytest
from gate_stub import Recorded, reply
from memory_forge import MemoryForge

from kluster.lib import workstation
from kluster.scripts.dispatch import brief, claim, cli, ledger, products, serialized
from kluster.scripts.dispatch.claim import Asking, BriefFile
from kluster.scripts.dispatch.forge import Milestone
from kluster.scripts.dispatch.gates import conclusion
from kluster.scripts.dispatch.gates.calibration import FINDINGS, PULL_REQUESTS, Calibration, Status
from kluster.scripts.dispatch.gates.gate import RECORD, Gate, named
from kluster.scripts.dispatch.gates.model import KeyMissing, Model
from kluster.scripts.dispatch.products import UV_SETTINGS, Products

PARALLEL = 'Parallel — non-blocking'
ISSUE = 917
SESSION = 'session-a'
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


def _asking(*gates: Gate, model: Callable[[], Model] | None = None) -> Asking:
    return Asking(gates or (named('conclusion'),), _checkout, model or _replies().model)


def _forge(*labels: str, kind: type[MemoryForge] = MemoryForge) -> MemoryForge:
    forge = kind()
    forge.milestones_[PARALLEL] = Milestone(PARALLEL, open=True, description='Beside the mainline.')
    forge.add(ISSUE, PARALLEL, *(labels or ('area/cluster', 'kind/task')))
    return forge


def _dispatch() -> claim.Dispatch:
    return claim.Dispatch(brief=brief.read(TEXT.encode()), session=SESSION, file=BriefFile('b-917-demo.md', TEXT))


def _blocking(tmp_path: Path) -> Gate:
    """A copy of `conclusion` whose calibration record earns `blocking` for it as the checkout holds it."""
    copy = tmp_path / 'conclusion'
    _ = shutil.copytree(Path(conclusion.__file__).parent, copy, ignore=shutil.ignore_patterns('__pycache__'))
    gate = Gate.load(copy, conclusion.GATE)
    canon = gate.canon(_checkout).text
    measured = Calibration(
        gate.hashes(canon),
        gate.measured(canon),
        'unread here',
        pull_requests=PULL_REQUESTS,
        findings=FINDINGS,
        recovered=FINDINGS,
        false_findings=0,
    )
    _ = (copy / RECORD).write_text(measured.to_json())
    assert gate.record() == measured
    return gate


def _triggered_by(tmp_path: Path, name: str, *trigger: str) -> Gate:
    """A copy of `conclusion` called `name`, whose trigger is `trigger`."""
    copy = tmp_path / name
    _ = shutil.copytree(Path(conclusion.__file__).parent, copy, ignore=shutil.ignore_patterns('__pycache__'))
    return Gate.load(copy, replace(conclusion.GATE, trigger=trigger))


def _no_key() -> Model:
    raise KeyMissing('no model gates key on this machine')


def test_a_shadow_gates_findings_on_the_brief_are_logged_and_the_claim_goes_ahead(
    caplog: pytest.LogCaptureFixture,
) -> None:
    forge = _forge()
    replies = _replies()

    with caplog.at_level(logging.WARNING):
        verdict = claim.claim(forge, _dispatch(), ISSUE, serialized.read(), _asking(model=replies.model))

    # Each gate is shown the brief whole, its front matter included.
    assert replies.requests
    assert all(line in r['messages'][0]['content'] for r in replies.requests for line in TEXT.splitlines())
    assert verdict.brief_evidence is not None
    found = {(r.gate, r.status, e.place) for r in verdict.brief_evidence.gates for e in r.findings}
    assert found == {('conclusion', Status.SHADOW, f'{SHOWN}:{FOUND}')}
    assert f'{SHOWN}:{FOUND}' in caplog.text
    assert ledger.CLAIMED in forge.issues_[ISSUE].labels


def test_the_brief_of_an_issue_outside_the_cluster_area_is_not_the_conclusion_gates(tmp_path: Path) -> None:
    asking = _asking(named('conclusion'), _triggered_by(tmp_path, 'every-brief', ':brief/**'))

    verdict = claim.claim(_forge('area/dns', 'kind/task'), _dispatch(), ISSUE, serialized.read(), asking)

    assert verdict.brief_evidence is not None
    assert [r.gate for r in verdict.brief_evidence.gates] == ['every-brief']


def test_a_blocking_gates_finding_on_the_brief_is_logged_and_refuses_nothing(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    forge = _forge()
    asking = _asking(_blocking(tmp_path))

    with caplog.at_level(logging.WARNING):
        verdict = claim.claim(forge, _dispatch(), ISSUE, serialized.read(), asking)

    assert verdict.brief_evidence is not None
    assert [(r.status, [e.place for e in r.findings]) for r in verdict.brief_evidence.gates] == [
        (Status.BLOCKING, [f'{SHOWN}:{FOUND}'])
    ]
    assert f'conclusion, blocking: {SHOWN}:{FOUND}' in caplog.text
    assert ledger.CLAIMED in forge.issues_[ISSUE].labels


def test_where_no_model_can_be_asked_the_gates_ask_nothing_and_the_claim_goes_ahead(tmp_path: Path) -> None:
    shadow = claim.claim(_forge(), _dispatch(), ISSUE, serialized.read(), _asking(model=_no_key))
    blocking = claim.claim(_forge(), _dispatch(), ISSUE, serialized.read(), _asking(_blocking(tmp_path), model=_no_key))

    assert shadow.brief_evidence is not None
    assert [(r.gate, r.asked) for r in shadow.brief_evidence.gates] == [('conclusion', False)]
    assert blocking.brief_evidence is not None
    assert [(r.status, r.asked) for r in blocking.brief_evidence.gates] == [(Status.BLOCKING, False)]


def test_a_place_a_blocking_gate_left_undecided_on_the_brief_is_logged_and_the_claim_goes_ahead(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    unread = {**reply([]), 'content': [{'type': 'text', 'text': 'not a reply in the schema'}]}
    forge = _forge()
    model = Recorded([*_replies().bodies, unread, unread]).model

    with caplog.at_level(logging.WARNING):
        verdict = claim.claim(forge, _dispatch(), ISSUE, serialized.read(), _asking(_blocking(tmp_path), model=model))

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
        verdict = claim.claim(forge, _dispatch(), ISSUE, serialized.read(), asking)

    assert verdict.brief_evidence is not None
    assert 'conclusion on the brief, blocking: asked nothing: its canonical section does not read' in caplog.text
    assert ledger.CLAIMED in forge.issues_[ISSUE].labels


@pytest.mark.parametrize('closed', [False, True], ids=['its-issue-open', 'its-issue-closed'])
def test_a_claim_is_live_on_an_open_issue_though_the_last_dispatch_there_ended_since_its_check(closed: bool) -> None:
    """The check found the label, and it came off before the record landed: abandoned, or merged and closed."""
    forge = _forge()
    earlier = brief.read(TEXT.replace('b-917-demo', 'b-917-earlier').encode())
    _ = claim.claim(forge, claim.Dispatch(earlier, SESSION), ISSUE, serialized.read())

    def answers() -> Model:
        _ = claim.abandon(forge, ISSUE, SESSION, None)
        forge.issues_[ISSUE].open = not closed
        return _replies().model()

    _ = claim.claim(forge, _dispatch(), ISSUE, serialized.read(), _asking(model=answers))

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

    _ = claim.claim(forge, _dispatch(), ISSUE, serialized.read(), _asking())

    assert [d.name.workspace for d in ledger.claims(forge).live[ISSUE]] == ['b-917-demo']


def test_the_command_line_hands_the_claim_the_brief_and_the_gates_ask_about_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    forge = _forge()
    written = tmp_path / 'b-917-demo.md'
    _ = written.write_text(TEXT)
    monkeypatch.setattr(cli, 'Gh', lambda: forge)
    monkeypatch.setattr(claim, 'workstation_asking', _asking)
    built = Products(tmp_path / 'dispatch')
    monkeypatch.setattr(products, 'Products', lambda: built)
    monkeypatch.setenv(cli.SESSION, SESSION)

    with caplog.at_level(logging.WARNING):
        assert cli.main(['claim', str(ISSUE), str(written)]) == cli.DONE

    assert f'conclusion, shadow: {SHOWN}:{FOUND}' in caplog.text
    assert ledger.CLAIMED in forge.issues_[ISSUE].labels
    assert (built.root / UV_SETTINGS).is_file()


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
    asking = _asking(named('conclusion'), _triggered_by(tmp_path, 'everything', '**'))

    verdict = claim.claim(_forge(), _dispatch(), ISSUE, serialized.read(), asking)

    assert verdict.brief_evidence is not None
    assert [r.gate for r in verdict.brief_evidence.gates] == ['conclusion']


def test_a_claim_leaves_the_projects_release_age_over_the_dispatches_directories(tmp_path: Path) -> None:
    """The one `uv` holds the project itself to, whatever stood there before."""
    built = Products(tmp_path / 'dispatch')
    built.root.mkdir()
    _ = (built.root / UV_SETTINGS).write_text('exclude-newer = "0 days"\n')

    _ = claim.claim(_forge(), _dispatch(), ISSUE, serialized.read(), _asking(), built)

    project = tomllib.loads((workstation.repo_root() / 'pyproject.toml').read_text())['tool']['uv']
    held = tomllib.loads((built.root / UV_SETTINGS).read_text())
    assert held == {'exclude-newer': project['exclude-newer']}


def test_a_claim_that_cannot_write_the_release_age_leaves_the_forge_as_it_was(tmp_path: Path) -> None:
    """A file stands in the root's place, which refuses a write to every user."""
    root = tmp_path / 'dispatch'
    _ = root.write_text('')
    forge = _forge()

    with pytest.raises(OSError, match=root.name):
        _ = claim.claim(forge, _dispatch(), ISSUE, serialized.read(), _asking(), Products(root))

    assert not forge.comments(ISSUE)
    assert ledger.CLAIMED not in forge.issues_[ISSUE].labels
