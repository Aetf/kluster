"""`refresh-before-update`'s refusals, its release and its tripwire, against a stand-in `pulumi` and a recorded release.

The stand-in is an executable first on `PATH`. Asked for `stack export`, it
prints the export the case wrote; asked for anything else, it logs its own
pid and the arguments it was given and exits with the status the case
gives it. The release is replaced by one that records what it was handed;
what it does with that against a backend is `tests/test_release_lock.py`'s.
What the engine does with the refresh the command runs is
`tests/test_refresh_before_update_engine.py`'s.
"""

from __future__ import annotations

import json
import os
import shlex
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from kluster.scripts import refresh_before_update
from kluster.scripts.state_backend import locks

STACK = 'physical'

PULUMI_STAND_IN = """#!/bin/sh
if [ "$1" = stack ] && [ "$2" = export ]; then
  exec cat "$EXPORT_FILE"
fi
printf '%s %s\\n' "$$" "$*" >> "$STAND_IN_LOG"
exit "$REFRESH_EXIT"
"""

#: A census entry's type, and a type outside the census.
SELECTED = refresh_before_update.CENSUS[0].token
UNSELECTED = 'oci:Core/instance:Instance'


def _resource(name: str, token: str, *, marked: bool = False) -> dict[str, object]:
    record: dict[str, object] = {'urn': f'urn:pulumi:{STACK}::kluster-py::{token}::{name}', 'type': token}
    if marked:
        record['refreshBeforeUpdate'] = True
    return record


@dataclass
class Releases:
    """The release the command calls, answering success, and what each call was handed."""

    calls: list[tuple[str, locks.Start]] = field(default_factory=list)

    def __call__(self, stack: str, start: locks.Start, bundle: Path) -> bool:
        self.calls.append((stack, start))
        return True


@dataclass(frozen=True)
class Setup:
    log: Path
    export: Path
    releases: Releases
    monkeypatch: pytest.MonkeyPatch

    def run(self, resources: list[dict[str, object]], *argv: str, refresh_exit: int = 0) -> tuple[int, list[str]]:
        """The command over a state holding `resources`, the refresh exiting `refresh_exit`; its status and runs."""
        _ = self.export.write_text(json.dumps({'version': 3, 'deployment': {'resources': resources}}))
        self.monkeypatch.setenv('REFRESH_EXIT', str(refresh_exit))
        status = refresh_before_update.main(list(argv))
        return status, self.log.read_text().splitlines()


@pytest.fixture
def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Setup:
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    pulumi = bin_dir / 'pulumi'
    _ = pulumi.write_text(PULUMI_STAND_IN)
    pulumi.chmod(0o755)
    log = tmp_path / 'log'
    log.touch()
    export = tmp_path / 'export.json'
    monkeypatch.setenv('PATH', f'{bin_dir}{os.pathsep}{os.environ["PATH"]}')
    monkeypatch.setenv('STAND_IN_LOG', str(log))
    monkeypatch.setenv('EXPORT_FILE', str(export))
    releases = Releases()
    monkeypatch.setattr(refresh_before_update.stack_up, 'release', releases)
    return Setup(log=log, export=export, releases=releases, monkeypatch=monkeypatch)


@pytest.mark.parametrize(
    'selecting',
    [
        ['--target', 'urn'],
        ['--target=urn'],
        ['-t', 'urn'],
        ['-yt', 'urn'],
        ['--exclude', 'urn'],
        ['-x', 'urn'],
        ['--target-dependents'],
        ['--exclude-dependents'],
    ],
)
def test_an_option_that_selects_resources_is_refused_before_anything_runs(setup: Setup, selecting: list[str]) -> None:
    """The selection is the census's: a target or an exclusion of the caller's would narrow it or widen it."""
    with pytest.raises(SystemExit) as refused:
        _ = setup.run([_resource('set', SELECTED)], '--stack', STACK, '--yes', *selecting)

    assert refused.value.code == 2
    assert setup.log.read_text() == ''


@pytest.mark.parametrize('refresh_exit', [0, 1, 255])
def test_the_lock_the_refresh_left_is_released_and_its_status_kept(setup: Setup, refresh_exit: int) -> None:
    """The `Up` step that follows refuses on a lock the refresh left, so its process's lock is released, failed or not."""
    status, runs = setup.run(
        [_resource('set', SELECTED), _resource('node', UNSELECTED)],
        '--stack',
        STACK,
        '--run-program',
        '--yes',
        refresh_exit=refresh_exit,
    )

    assert status == refresh_exit
    (ran,) = runs
    pid, arguments = ran.split(' ', 1)
    ((stack, start),) = setup.releases.calls
    assert (stack, start.pid) == (STACK, int(pid))
    # The one resource of the census, by its URN, and nothing else.
    assert shlex.split(arguments)[-2:] == ['--target', str(_resource('set', SELECTED)['urn'])]


@pytest.mark.parametrize(('marks', 'warns'), [((True, True), True), ((True, False), False)])
def test_every_selected_resource_the_provider_marks_names_its_entry_as_removable(
    setup: Setup, capsys: pytest.CaptureFixture[str], marks: tuple[bool, ...], warns: bool
) -> None:
    """The bridge marking the type is a removal condition of the layer, and the command is where it shows.

    It warns only where the mark is on every selected resource of the entry,
    since one resource without it is one the engine would not refresh.
    """
    resources = [_resource(f'set-{index}', SELECTED, marked=marked) for index, marked in enumerate(marks)]

    status, _ = setup.run(resources, '--stack', STACK, '--yes')

    assert status == 0
    warning = f'::warning::every {SELECTED} in {STACK} is marked'
    assert (warning in capsys.readouterr().out) is warns
