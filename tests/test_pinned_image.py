"""What `pinned_image` does with a pull before podman's answer reaches a case: the census, the record and the turn of a pull in the run, and the `Images` step's retries.

The step's pulls run against a stand-in for `podman` first on `PATH`, which
has its primary store alone and no image in it, answers each `pull` with the
next answer its script holds, and reports a size for each image it pulled. The
waits between retries go to a list rather than the clock.
"""

from __future__ import annotations

import fcntl
import json
import os
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import image_busybox
import pinned_image
import pytest

from kluster.lib.versions import ImagePin

IMAGE = ImagePin('registry.example.invalid/app', '1.0', f'sha256:{"a" * 64}')

#: A stand-in for `podman`: `info` names no additional store, no image is
#: local, a `pull` exits with the next answer of its script, an exit status and
#: the error it writes, and an `image inspect` reports a size, `STAND_IN_SIZE`
#: where that is set.
STAND_IN = f"""#!{sys.executable}
import json, os, pathlib, sys
state = pathlib.Path(os.environ['STAND_IN_STATE'])
if sys.argv[1] == 'info':
    print(json.dumps({{'store': {{'graphOptions': {{}}}}}}))
    sys.exit(0)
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
    assert f'{IMAGE}, 98 MB on disk' in capsys.readouterr().out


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


def test_a_module_that_finds_an_images_files_in_the_cache_is_recorded_with_the_image(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another module filled the cache here; in the next run it may be this one, whose part has to pull the image then."""
    _ = _podman(tmp_path, monkeypatch, [])
    monkeypatch.setattr(pinned_image, 'asked_for', asked_for := set[str]())
    image, other = pinned_image.pinned('metrics-restore'), pinned_image.pinned('metrics-history')

    def filled(cache: Path, key: str, fill: Callable[[Path], None]) -> Path:
        return cache / key

    monkeypatch.setattr(image_busybox, 'cached', filled)

    _ = image_busybox.extracted(image, tmp_path)
    _ = image_busybox.copied(other, '/a/file', tmp_path)

    assert asked_for == {image.repository, other.repository}


#: A stand-in for `podman` that says on the pipe it is given that it was asked
#: for an image, which is local once a file is there, and notes each pull.
WATCHED = f"""#!{sys.executable}
import os, pathlib, sys
directory = pathlib.Path(os.environ['STAND_IN_STATE'])
if sys.argv[1:3] == ['image', 'exists']:
    local = (directory / 'local').exists()
    if not local:
        (directory / 'asked').write_text('asked')
    sys.exit(not local)
(directory / 'pulls').open('a').write('pull')
"""


def test_a_pull_that_waited_for_its_turn_does_not_fetch_what_another_worker_has(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The case is the other worker: it holds the turn, and the image is local when it gives the turn up."""
    _ = _podman(tmp_path, monkeypatch, [])
    (tmp_path / 'bin' / 'podman').write_text(WATCHED)
    monkeypatch.setenv('STAND_IN_STATE', str(tmp_path))
    monkeypatch.setattr(pinned_image, 'census', lambda: {IMAGE})
    monkeypatch.setattr(pinned_image, 'asked_for', set[str]())
    monkeypatch.setattr(pinned_image, 'PULL_LOCK', tmp_path / 'lock')
    os.mkfifo(tmp_path / 'asked')

    with ThreadPoolExecutor(1) as other:
        with (tmp_path / 'lock').open('a') as turn:
            fcntl.flock(turn, fcntl.LOCK_EX)
            waiting = other.submit(pinned_image.pulled, IMAGE)
            assert (tmp_path / 'asked').read_text() == 'asked'
            (tmp_path / 'local').touch()
        assert waiting.result() == pinned_image.source(IMAGE)

    assert not (tmp_path / 'pulls').exists()


#: A stand-in for `podman` whose pull fails where nobody holds the turn: it
#: can then take the lock itself.
PULLS_IN_TURN = f"""#!{sys.executable}
import fcntl, os, sys
if sys.argv[1] == 'pull':
    try:
        fcntl.flock(open(os.environ['STAND_IN_STATE'], 'a'), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit(0)
sys.exit(1)
"""


def test_a_pull_in_the_run_holds_the_turn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _ = _podman(tmp_path, monkeypatch, [])
    (tmp_path / 'bin' / 'podman').write_text(PULLS_IN_TURN)
    monkeypatch.setenv('STAND_IN_STATE', str(tmp_path / 'lock'))
    monkeypatch.setattr(pinned_image, 'census', lambda: {IMAGE})
    monkeypatch.setattr(pinned_image, 'asked_for', set[str]())
    monkeypatch.setattr(pinned_image, 'PULL_LOCK', tmp_path / 'lock')

    assert pinned_image.pulled(IMAGE) == pinned_image.source(IMAGE)


def test_a_podman_command_around_the_pull_that_fails_is_named_with_the_image(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _ = _podman(tmp_path, monkeypatch, [PULLED])
    monkeypatch.setenv('STAND_IN_SIZE', 'not a size')

    assert pinned_image.pull_images([IMAGE], wait=lambda _: None) == 1
    assert f'failed to pull {IMAGE}: ' in capsys.readouterr().out
