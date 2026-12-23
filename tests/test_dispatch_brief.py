"""A brief's front matter: what a design's must carry once it opens a pull request (dispatch.md §1.1)."""

from __future__ import annotations

import pytest

from kluster.scripts.dispatch import brief

DESIGN = 'issue: 17\nrole: design\ndone: The document merges.\nworkspace: tl-17\n'
WRITES = 'owned: [docs/rfc/]\ncloses: true\n'


def _read(fields: str) -> brief.FrontMatter:
    return brief.read(f'---\n{DESIGN}{fields}---\n'.encode()).front


@pytest.mark.parametrize('opened', ['branch: tl-17-rfc\n', 'pr: 924\n'], ids=['branch', 'pr'])
@pytest.mark.parametrize(
    ('fields', 'refused'),
    [('owned: []\ncloses: true\n', '`owned` is empty'), ('owned: [docs/rfc/]\n', '`closes` is missing')],
    ids=['owned', 'closes'],
)
def test_a_design_with_a_pull_request_says_what_it_owns_and_closes(opened: str, fields: str, refused: str) -> None:
    with pytest.raises(brief.BriefRefused, match=refused):
        _ = _read(fields + opened)
    assert _read(WRITES + opened).closes is True


def test_a_design_written_on_its_issue_owes_neither() -> None:
    assert _read('owned: []\nbranch: null\npr: null\n').owned == ()
