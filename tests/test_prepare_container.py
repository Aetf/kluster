"""`bin/prepare-container`: the mise it installs is CI's, held to the bytes the script records, and renovate moves both.

What the script does with the tools it installs is a container's to show, not
the suite's: it takes a machine that has none of them, and the network.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import tarfile
from dataclasses import dataclass
from pathlib import Path

import pinned_tools
import process_sessions
from renovate_config import Pin, looked_up, merged, pins_off, renovate_config
from workflow_files import mise_action_versions

ROOT = Path(__file__).parent.parent

SCRIPT = 'bin/prepare-container'

#: The programs the script runs from the machine it is on, but curl, which the
#: case brings. mise is not among them, so the script installs it, and into the
#: case's own home, since `/usr/local/bin` is not on the path either.
FOUND = ('dirname', 'git', 'gzip', 'mkdir', 'mktemp', 'mv', 'rm', 'sha256sum', 'sort', 'tar', 'uname')

#: A stop-loss for a script that ends in milliseconds.
TIMEOUT = 30


def _pin() -> Pin:
    """The one pin renovate's custom managers read off the script."""
    (pin,) = pins_off(renovate_config(), SCRIPT)
    return pin


@dataclass(frozen=True)
class Download:
    """A machine that has no mise, and what its curl serves: an archive whose `mise` leaves a mark and then fails."""

    root: Path

    @property
    def archive(self) -> Path:
        return self.root / 'served.tar.gz'

    def serve(self) -> None:
        program = self.root / 'served' / 'mise' / 'bin' / 'mise'
        program.parent.mkdir(parents=True)
        _ = program.write_text(f'#!/bin/sh\n: > {self.root}/ran\nexit 1\n')
        program.chmod(0o755)
        with tarfile.open(self.archive, 'w:gz') as packed:
            packed.add(program.parent.parent, 'mise')

        path = self.root / 'path'
        path.mkdir()
        for name in (*FOUND, 'cp'):
            host = shutil.which(name)
            assert host is not None, f'this machine has no {name}'
            (path / name).symlink_to(host)
        curl = path / 'curl'
        _ = curl.write_text(f"""\
#!/bin/sh
while [ "$1" != --output ]; do shift; done
cp {self.archive} "$2"
echo "$3" > {self.root}/asked
""")
        curl.chmod(0o755)

    def run(self, script: str) -> str:
        """Runs `script` as a clone's, which ends at the `mise` above at the latest, and gives the URL it asked for."""
        clone = self.root / 'clone' / 'bin'
        clone.mkdir(parents=True)
        program = clone / 'prepare-container'
        _ = program.write_text(script)
        done = process_sessions.run(
            [pinned_tools.located('dash'), os.fspath(program)],
            timeout=TIMEOUT,
            env={'PATH': os.fspath(self.root / 'path'), 'HOME': os.fspath(self.root)},
            text=True,
        )
        assert done.returncode != 0
        asked = self.root / 'asked'
        assert asked.exists(), done.stderr
        return asked.read_text().strip()

    @property
    def ran(self) -> bool:
        """Whether anything ran the `mise` of the archive."""
        return (self.root / 'ran').exists()


def test_a_download_with_other_bytes_is_not_run(tmp_path: Path) -> None:
    download = Download(tmp_path)
    download.serve()

    _ = download.run((ROOT / SCRIPT).read_text())

    assert not download.ran


def test_a_bump_of_renovates_moves_the_release_and_its_sum(tmp_path: Path) -> None:
    """The script asks for the release a bump names, and takes the bytes of the sum the bump brings.

    Renovate writes the new tag and digest over the old ones inside the text
    its manager matched, and that is what this does to the script.
    """
    download = Download(tmp_path)
    download.serve()
    pin = _pin()
    assert pin.datasource == 'github-release-attachments'
    assert pin.value is not None
    assert pin.digest is not None

    release = 'v2099.1.0'
    moved = pin.text.replace(pin.value, release).replace(
        pin.digest, hashlib.sha256(download.archive.read_bytes()).hexdigest()
    )
    asked = download.run((ROOT / SCRIPT).read_text().replace(pin.text, moved))

    assert asked == f'https://github.com/{pin.package}/releases/download/{release}/mise-{release}-linux-x64.tar.gz'
    assert download.ran


def test_it_installs_the_mise_ci_installs() -> None:
    """One pull request moves both; where renovate finds no archive to take a sum from, the script would stay behind."""
    versions = mise_action_versions()

    # A census that found no step would hold nothing.
    assert versions
    assert set(versions.values()) == {(_pin().value or '').removeprefix('v')}


def test_its_mise_travels_with_the_others() -> None:
    """The branch of the mise `renovate.json5` constrains renovate to, which moves with the workflows'."""
    config = renovate_config()
    constraint = {
        'matchDepNames': ('mise',),
        'matchPackageNames': ('jdx/mise',),
        'matchManagers': ('renovate-config',),
        'matchFileNames': ('renovate.json5',),
        'matchDatasources': ('github-releases',),
    }

    slug = merged(config, looked_up(_pin(), SCRIPT), 'groupSlug')

    assert slug is not None
    assert slug == merged(config, constraint, 'groupSlug')
