"""The appliance's rclone image is pinned the way its Postgres image is.

The pin -- the repository, the release's tag and the digest the box pulls
and uploads its dumps with -- is read by one renovate manager as the settings
hold it, a move of its digest replaces the box, so the rule for those moves
gives them the window the other images' refreshes have, apart from the
appliance's releases.
"""

from __future__ import annotations

from pathlib import Path

from renovate_config import Json5Object, as_python_spells_it, custom_manager, effective, renovate_config

from kluster.lib.state_backend import settings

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
