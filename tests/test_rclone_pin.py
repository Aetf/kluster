"""The appliance's rclone image is pinned the way its Postgres image is.

The pin -- the repository, the release's tag and the digest the box pulls
and uploads its dumps with -- is read by one renovate manager as the settings
hold it, a move of its digest replaces the box, so the rule for those moves
gives them the window the other images' refreshes have, apart from the
appliance's releases, and `state-backend pins` asks Docker Hub, the registry
the image lives in, whether it serves the pinned digest.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from renovate_text import Json5Object, as_python_spells_it, custom_manager, effective, renovate_config

from kluster.lib.state_backend import settings
from kluster.scripts.state_backend import provision

ROOT = Path(__file__).parent.parent

#: The file every pin of the appliance lives in, which renovate groups by.
APPLIANCE = 'src/kluster/lib/state_backend/settings.py'

#: The image manager's pattern, as Python writes it out: the repository, the
#: tag and the digest on three consecutive lines, captured together.
IMAGE_MATCH_STRING = (
    r"RCLONE_REPOSITORY = '(?<depName>[\w./-]+)'\nRCLONE_TAG = '(?<currentValue>[\w.-]+)'"
    r"\nRCLONE_DIGEST = '(?<currentDigest>sha256:[0-9a-f]{64})'"
)


def _update(kind: str) -> dict[str, tuple[str, ...]]:
    """An update of the image the manager reads off the settings, of `kind`, as renovate presents it to its rules."""
    (found,) = as_python_spells_it(IMAGE_MATCH_STRING).finditer((ROOT / APPLIANCE).read_text())
    return {
        'matchDepNames': (found['depName'],),
        'matchPackageNames': (found['depName'],),
        'matchManagers': ('custom.regex', 'regex'),
        'matchFileNames': (APPLIANCE,),
        'matchDatasources': ('docker',),
        'matchUpdateTypes': (kind,),
    }


def _slug(config: Json5Object, update: dict[str, tuple[str, ...]]) -> str:
    rule = effective(config, update, 'groupSlug')
    assert rule is not None, f'no rule names the branch of {update}'
    return str(rule['groupSlug'])


def test_renovate_reads_the_image_the_box_runs() -> None:
    """The image manager captures the repository, tag and digest the image's reference is made of."""
    _ = custom_manager(renovate_config(), IMAGE_MATCH_STRING)

    (found,) = as_python_spells_it(IMAGE_MATCH_STRING).finditer((ROOT / APPLIANCE).read_text())

    assert f'{found["depName"]}:{found["currentValue"]}@{found["currentDigest"]}' == settings.RCLONE_IMAGE


def test_the_images_digest_moves_with_the_other_images_refreshes_apart_from_the_releases() -> None:
    """A digest move replaces the box, so it travels on the branch the Postgres image's moves do, under their window.

    That branch opens on the window of the update it sorts first, so a
    digest of this image with another window, or none, would open it on any
    day (`tests/test_postgres_pin.py`). On the releases' branch the move
    would wait for no window at all.
    """
    config = renovate_config()
    postgres = {
        **_update('digest'),
        'matchDepNames': (settings.POSTGRES_REPOSITORY,),
        'matchPackageNames': (settings.POSTGRES_REPOSITORY,),
    }

    assert _slug(config, _update('digest')) == _slug(config, postgres)
    assert _slug(config, _update('digest')) != _slug(config, _update('minor'))
    window, postgres_window = effective(config, _update('digest'), 'schedule'), effective(config, postgres, 'schedule')
    assert window is not None, 'no rule gives the digest a window, so each rebuild opens a pull request'
    assert postgres_window is not None
    assert window['schedule'] == postgres_window['schedule']


@pytest.mark.parametrize(
    ('served', 'passes'),
    [(settings.RCLONE_DIGEST, True), ('sha256:' + 'f' * 64, False)],
    ids=['the-pin', 'another-digest'],
)
def test_the_pins_check_holds_the_image_to_the_digest_the_registry_serves(
    monkeypatch: pytest.MonkeyPatch, served: str, *, passes: bool
) -> None:
    """`pins` asks for the image's own pin, its digest and its tag, and fails on a digest the registry does not serve."""
    asked: list[tuple[str, str]] = []

    def image_digest(repository: str, reference: str) -> str:
        asked.append((repository, reference))
        return served

    monkeypatch.setattr(provision, '_image_digest', image_digest)

    assert provision._rclone_pin_ok() is passes  # pyright: ignore[reportPrivateUsage]
    assert set(asked) == {
        (settings.RCLONE_REPOSITORY, settings.RCLONE_DIGEST),
        (settings.RCLONE_REPOSITORY, settings.RCLONE_TAG),
    }
