"""The appliance's rclone image is pinned the way its Postgres image is.

A move of the pin's digest replaces the box, so the rule for those moves
gives them the window the other images' refreshes have, apart from the
appliance's releases. `tests/test_postgres_pin.py` holds that renovate reads
the pin.
"""

from __future__ import annotations

from renovate_config import Json5Object, effective, renovate_config

from kluster.lib.state_backend import settings

#: The file every pin of the appliance lives in, which renovate groups by.
APPLIANCE = 'src/kluster/lib/state_backend/settings.py'


def _update(kind: str) -> dict[str, tuple[str, ...]]:
    """An update of the image, of `kind`, as renovate presents it to its rules."""
    return {
        'matchDepNames': (settings.RCLONE_REPOSITORY,),
        'matchPackageNames': (settings.RCLONE_REPOSITORY,),
        'matchManagers': ('custom.regex', 'regex'),
        'matchFileNames': (APPLIANCE,),
        'matchDatasources': ('docker',),
        'matchUpdateTypes': (kind,),
    }


def _slug(config: Json5Object, update: dict[str, tuple[str, ...]]) -> str:
    rule = effective(config, update, 'groupSlug')
    assert rule is not None, f'no rule names the branch of {update}'
    return str(rule['groupSlug'])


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
