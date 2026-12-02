"""What `pinned_image` does with a pull before podman's answer reaches a case: the census, and the `Images` step's retries.

The step's pulls run against a stand-in for `podman` first on `PATH`, which
holds no image, answers each `pull` with the next answer its script holds,
and reports a size for each image it pulled. The waits between retries go to
a list rather than the clock.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pinned_image
import pytest

from kluster.lib.versions import ImagePin

IMAGE = ImagePin('registry.example.invalid/app', '1.0', f'sha256:{"a" * 64}')

#: A stand-in for `podman`: no image is local, a `pull` exits with the next
#: answer of its script, an exit status and the error it writes, and an
#: `image inspect` reports a size, `STAND_IN_SIZE` where that is set.
STAND_IN = f"""#!{sys.executable}
import json, os, pathlib, sys
state = pathlib.Path(os.environ['STAND_IN_STATE'])
if sys.argv[1:3] == ['image', 'exists']:
    sys.exit(1)
if sys.argv[1] == 'pull':
    answers = json.loads(state.read_text())
    code, error = answers.pop(0)
    state.write_text(json.dumps(answers))
    sys.stderr.write(error)
    sys.exit(code)
if sys.argv[1:3] == ['image', 'inspect']:
    print(os.environ.get('STAND_IN_SIZE', 98000000))
    sys.exit(0)
sys.exit(2)
"""

TOO_MANY = (125, 'Error: initializing source docker://mirror.gcr.io/app: too many requests to registry\n')
PULLED = (0, '')


def _podman(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answers: list[tuple[int, str]]) -> Path:
    """The stand-in, first on `PATH`, holding `answers`; the file they are kept in."""
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    podman = bin_dir / 'podman'
    podman.write_text(STAND_IN)
    podman.chmod(0o755)
    state = tmp_path / 'answers.json'
    state.write_text(json.dumps(answers))
    monkeypatch.setenv('STAND_IN_STATE', str(state))
    monkeypatch.setenv('PATH', f'{bin_dir}{os.pathsep}{os.environ["PATH"]}')
    return state


def test_a_pull_the_registry_refuses_for_too_many_requests_is_tried_again_after_a_growing_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    state = _podman(tmp_path, monkeypatch, [TOO_MANY, TOO_MANY, PULLED])
    waits: list[float] = []

    assert pinned_image.pull_images([IMAGE], wait=waits.append) == 0
    assert waits == [pinned_image.RATE_LIMIT_FIRST_WAIT, 2 * pinned_image.RATE_LIMIT_FIRST_WAIT]
    assert json.loads(state.read_text()) == []
    assert f'pulled {IMAGE}: 98 MB on disk' in capsys.readouterr().out


def test_a_registry_that_keeps_refusing_fails_the_pull_by_the_images_name_at_the_last_attempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    state = _podman(tmp_path, monkeypatch, [TOO_MANY] * (pinned_image.RATE_LIMIT_ATTEMPTS + 1))
    waits: list[float] = []

    assert pinned_image.pull_images([IMAGE], wait=waits.append) == 1
    assert len(waits) == pinned_image.RATE_LIMIT_ATTEMPTS - 1
    assert json.loads(state.read_text()) == [list(TOO_MANY)]
    assert f'failed to pull {IMAGE}: Error: initializing source' in capsys.readouterr().out


def test_any_other_failure_fails_the_pull_by_the_images_name_without_a_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _ = _podman(tmp_path, monkeypatch, [(125, 'Error: manifest unknown\n'), PULLED])
    waits: list[float] = []

    assert pinned_image.pull_images([IMAGE], wait=waits.append) == 1
    assert waits == []
    assert f'failed to pull {IMAGE}: Error: manifest unknown' in capsys.readouterr().out


def test_a_case_that_pulls_an_image_the_census_does_not_hold_fails_naming_it() -> None:
    with pytest.raises(
        pytest.fail.Exception, match=r'registry\.example\.invalid/app:1\.0@sha256:a+ is not in the census'
    ):
        _ = pinned_image.pulled(IMAGE)


def test_a_podman_command_around_the_pull_that_fails_is_named_with_the_image(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _ = _podman(tmp_path, monkeypatch, [PULLED])
    monkeypatch.setenv('STAND_IN_SIZE', 'not a size')

    assert pinned_image.pull_images([IMAGE], wait=lambda _: None) == 1
    assert f'failed to pull {IMAGE}: ' in capsys.readouterr().out
