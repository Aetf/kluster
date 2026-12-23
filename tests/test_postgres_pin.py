"""Renovate reads the local Postgres client's pin, and moves its major with the appliance's.

`mise.toml`'s `postgres` and `settings.POSTGRES_IMAGE` are held to one major
(`tests/test_postgres_client.py`), so a major release has to move both in one
pull request: apart, each half fails that test on its own. The image is in
the appliance's group by its file; `renovate.json5` puts the client's major
there too, and leaves its minor releases in the toolchain group, since the
image's tag names no minor.

Every image the box runs is a row of `settings.IMAGES`, and each row is read
by one custom manager as the settings hold it: the repository, the tag and
the digest. A move of the Postgres image's digest replaces the box, so the
rule for those moves gives them a window of one day a month, in a group of
the appliance's image refreshes apart from its releases. Renovate opens a
group's branch on the window of the update it sorts first, so every update on
either branch carries that branch's one window.

The client is read at all only through a rule of its own. The mise manager
resolves the pin to the conda datasource under the bare package name, which
api.anaconda.org does not answer, so the rule names the package as
`<channel>/<name>`, with the channel `mise.toml` writes.
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import cast

import pytest
from renovate_config import (
    Json5Object,
    Presents,
    as_python_spells_it,
    effective,
    group,
    matchers,
    matches,
    provably_matches,
    reaches,
    renovate_config,
)

from kluster.lib.state_backend import render, settings

ROOT = Path(__file__).parent.parent

#: The key `mise.toml` pins the client under, which is the name the mise
#: manager gives the dependency.
PIN = 'postgres'

#: The conda package mise's registry resolves `postgres` to (`mise registry
#: postgres` answers `conda:postgresql`).
PACKAGE = 'postgresql'

#: The file every pin of the appliance lives in, which renovate groups by.
APPLIANCE = 'src/kluster/lib/state_backend/settings.py'


def _for_the_client(rule: Json5Object) -> bool:
    return rule.get('matchDatasources') == ['conda'] and rule.get('matchDepNames') == [PIN]


def _client_rules(config: Json5Object) -> list[Json5Object]:
    return [rule for rule in config['packageRules'] if _for_the_client(rule)]


def _appliance_rule(config: Json5Object) -> Json5Object:
    """The rule grouping the appliance's releases: the one a release of the Postgres image takes its branch from."""
    rule = effective(config, APPLIANCE_UPDATES['Postgres image major'], 'groupSlug')
    assert rule is not None, 'no rule names the branch a release of the appliance travels on'
    return rule


def test_renovate_reads_the_client_from_the_channel_mise_installs_it_from() -> None:
    config = renovate_config()
    pin = cast('dict[str, str]', tomllib.loads((ROOT / 'mise.toml').read_text())['tools'][PIN])

    named = [rule for rule in _client_rules(config) if 'overridePackageName' in rule]
    assert len(named) == 1, 'no rule names the conda package, so renovate looks up a name nothing answers'
    (rule,) = named
    assert matchers(rule) == ['matchDatasources', 'matchDepNames']
    assert rule['overridePackageName'] == f'{pin["channel"]}/{PACKAGE}'


def test_renovate_moves_the_clients_major_with_the_appliance() -> None:
    config = renovate_config()
    appliance_rule = _appliance_rule(config)

    grouping = [(at, rule) for at, rule in enumerate(config['packageRules']) if _for_the_client(rule) and group(rule)]
    assert len(grouping) == 1, "no rule puts the client's major in the appliance's group"
    ((at, rule),) = grouping
    assert matchers(rule) == ['matchDatasources', 'matchDepNames', 'matchUpdateTypes']
    assert rule['matchUpdateTypes'] == ['major']
    assert len(group(appliance_rule)) == 2
    assert group(rule) == group(appliance_rule)

    # The last match wins a field, so the rule sits after the one grouping the
    # whole mise manager as the toolchain.
    (toolchain_at,) = [
        at
        for at, found in enumerate(config['packageRules'])
        if 'mise' in found.get('matchManagers', []) and 'matchDepNames' not in found
    ]
    assert toolchain_at < at


#: The fields renovate looks a pin up and moves it by.
PIN_FIELDS = ('datasource', 'depName', 'currentValue', 'currentDigest')


def _pins_read_off_the_settings(config: Json5Object) -> list[tuple[str | None, ...]]:
    """`PIN_FIELDS` of each pin the custom managers read off the settings, one for every match of a match string.

    A field is the manager's template for it, or else the group of that name
    its match string captures, and `None` where it has neither. A manager
    whose file patterns might match the settings and are not proved to
    (`matches` in `renovate_config.py`) fails the reading.
    """
    text = (ROOT / APPLIANCE).read_text()
    pins: list[tuple[str | None, ...]] = []
    for manager in config['customManagers']:
        patterns = manager['managerFilePatterns']
        if not any(matches(pattern, APPLIANCE) for pattern in patterns):
            continue
        assert provably_matches({'matchFileNames': patterns}, {'matchFileNames': (APPLIANCE,)}), (
            f'whether this manager reads the settings is not read here:\n{manager}'
        )
        for written in manager['matchStrings']:
            for found in as_python_spells_it(written).finditer(text):
                captured = found.groupdict()
                pins.append(tuple(manager.get(f'{field}Template', captured.get(field)) for field in PIN_FIELDS))
    return pins


@pytest.mark.parametrize('image', sorted(settings.IMAGES))
def test_renovate_reads_every_image_of_the_box(image: str) -> None:
    """One custom manager reads the image's row off the settings: the repository, the tag and the digest, together.

    Renovate says nothing of a pin no manager reads, and the pin stays where
    it is. The readings are counted by the repository's name, so a row no
    manager reads fails at none and one that two managers read at two; a
    single reading of another tag, digest or data source fails by its value.
    """
    repository, tag, digest = settings.IMAGES[image]
    pins = _pins_read_off_the_settings(renovate_config())

    read = [pin for pin in pins if pin[PIN_FIELDS.index('depName')] == repository]
    assert len(read) == 1, f'the custom managers read {repository} off the settings {len(read)} times, not once: {pins}'
    assert read == [('docker', repository, tag, digest)]


def test_the_box_is_rendered_with_the_images_of_the_rows() -> None:
    """The references the box is rendered with are those the rows of `settings.IMAGES` pin, and no other.

    The case above and `state-backend pins` read the rows, so a reference
    written out by hand would stay behind when its row moves, or be an image
    neither of them checks. Each is the machine's `<row>_image`, so a
    reference taken from another image's row fails as well.
    """
    box = render.machine(
        ca_cert='',
        server_cert='',
        server_key='',
        ssh_host_key='',
        age_recipients=(),
        dump_key_id='',
        dump_key='',
    )

    rendered = {field: value for field, value in vars(box).items() if isinstance(value, str) and '@sha256:' in value}
    assert rendered == {
        f'{image}_image': f'{repository}:{tag}@{digest}' for image, (repository, tag, digest) in settings.IMAGES.items()
    }


def test_the_images_digest_moves_monthly_apart_from_the_appliances_releases() -> None:
    """A digest move replaces the box, so renovate offers one on one day of every month, apart from the releases.

    Docker Hub rebuilds the major line's tag for every minor release and every
    new Debian base, and each move of the pin is a dump, a new box and a
    restore. A window on more days than one a month puts that replacement up
    for merging after each rebuild; one that skips a month leaves a Postgres
    security release off the box for longer than a month. In the releases'
    group the window would not hold: that group's branch takes the window of
    the update it sorts first, and a release takes none
    (`test_every_update_on_an_appliance_branch_carries_that_branchs_window`).

    What renovate gives the update is the last matching rule that sets each
    key, so a later, broader rule setting `schedule` or a group overrides the
    narrow one; the update is resolved against every rule, the way renovate
    merges them.
    """
    config = renovate_config()
    # The custom manager reads the image from the appliance's settings, off Docker's data source.
    digest = {
        'matchDepNames': (settings.POSTGRES_REPOSITORY,),
        'matchPackageNames': (settings.POSTGRES_REPOSITORY,),
        'matchManagers': ('custom.regex', 'regex'),
        'matchFileNames': (APPLIANCE,),
        'matchDatasources': ('docker',),
        'matchUpdateTypes': ('digest',),
    }

    scheduling = effective(config, digest, 'schedule')
    assert scheduling is not None, 'no rule gives the digest a window, so each rebuild opens a pull request'
    windows = [entry.split() for entry in scheduling['schedule']]
    assert windows, f'the window renovate takes is not a list of cron entries:\n{scheduling}'
    for window in windows:
        # Minute, hour, day of the month, month, day of the week: any hours of
        # one day that every month has, in every month, whatever its weekday.
        assert len(window) == 5, f'not a cron entry: {window}'
        minute, _hours, day, month, weekday = window
        assert (minute, month, weekday) == ('*', '*', '*'), f'not every month, or not every weekday: {window}'
        assert day.isdigit(), f'more than one day a month: {window}'
        assert 1 <= int(day) <= 28, f'a day some month does not have: {window}'
    assert len({day for _minute, _hours, day, _month, _weekday in windows}) == 1, (
        f'more than one day a month: {windows}'
    )

    grouping = effective(config, digest, 'groupSlug')
    assert grouping is not None, "no rule names the digest's branch"
    assert grouping['groupSlug'] != _appliance_rule(config)['groupSlug'], (
        "the digest moves on the releases' branch, on whichever update's window sorts first"
    )


#: The updates renovate can make of the appliance's pins, each as it presents
#: itself to a rule's matchers: each pin the custom managers read off the
#: appliance's files (`test_every_pin_of_the_appliance_is_an_update_listed`),
#: and the two `mise.toml` pins rules take into the appliance's group. An
#: update has one type, so each type a pin can move by is an update of its
#: own; a type a rule disables is listed all the same, since an update listed
#: in excess only adds to what is checked. A value an update would present
#: that is not settled here is left out, and a matcher with nothing presented
#: to it is taken as matching (`reaches` in `renovate_config.py`).
_RELEASES = ('major', 'minor', 'patch')
_IN_SETTINGS = {'matchManagers': ('custom.regex', 'regex'), 'matchFileNames': (APPLIANCE,)}
_IN_MISE = {'matchManagers': ('mise',), 'matchFileNames': ('mise.toml',)}
APPLIANCE_UPDATES: dict[str, dict[str, tuple[str, ...]]] = {
    **{
        f'{name} {kind}': {
            'matchDepNames': (repository,),
            'matchPackageNames': (repository,),
            'matchDatasources': ('docker',),
            'matchUpdateTypes': (kind,),
            **_IN_SETTINGS,
        }
        for name, repository in (
            ('Postgres image', settings.POSTGRES_REPOSITORY),
            ('PgBouncer image', settings.PGBOUNCER_REPOSITORY),
            ('rclone image', settings.RCLONE_REPOSITORY),
        )
        for kind in ('digest', *_RELEASES)
    },
    **{
        f'Fedora CoreOS {kind}': {
            'matchDepNames': ('fedora-coreos',),
            'matchPackageNames': ('fedora-coreos',),
            'matchDatasources': ('custom.fedora-coreos-stable',),
            'matchUpdateTypes': (kind,),
            **_IN_SETTINGS,
        }
        for kind in ('digest', *_RELEASES)
    },
    **{
        f'settings age {kind}': {
            'matchDepNames': ('FiloSottile/age',),
            'matchPackageNames': ('FiloSottile/age',),
            'matchDatasources': ('github-releases',),
            'matchUpdateTypes': (kind,),
            **_IN_SETTINGS,
        }
        for kind in _RELEASES
    },
    **{
        f'mise age {kind}': {
            'matchDepNames': ('age',),
            # The aqua backend's data source, and the one the age rule overrides it with.
            'matchDatasources': ('github-tags', 'github-releases'),
            'matchUpdateTypes': (kind,),
            **_IN_MISE,
        }
        for kind in _RELEASES
    },
    'client major': {
        'matchDepNames': (PIN,),
        'matchDatasources': ('conda',),
        'matchUpdateTypes': ('major',),
        **_IN_MISE,
    },
}


def _branch(config: Json5Object, update: Presents) -> str | None:
    """The group slug that names the update's branch: the last matching rule's that sets one."""
    rule = effective(config, update, 'groupSlug')
    return None if rule is None else rule['groupSlug']


def _window(config: Json5Object, update: Presents) -> tuple[str, ...]:
    """The cron entries the update carries, from the last matching rule that sets them; none for no window."""
    rule = effective(config, update, 'schedule')
    return () if rule is None else tuple(rule['schedule'])


def test_every_update_on_an_appliance_branch_carries_that_branchs_window() -> None:
    """Every update on either of the appliance's branches carries one window, and the releases' branch none.

    Renovate opens a group's branch, or updates it, on the schedule of the
    update it sorts first in the group (`generate.ts`, the branch config
    taken from `upgrades[0]`), so a window held by some of a branch's updates
    and not by others holds on the days the sort favors it: a rebuild of an
    image would travel on a release's day, and a release would wait for the
    rebuilds' window. One window per branch is what makes the sort
    immaterial. The releases' branch takes none, so a release is offered the
    day renovate finds it. Every update listed travels on one of the two,
    since a pin of the appliance moving on a branch of its own is a
    replacement of the box that the appliance's pull requests do not show.

    The two branches are the appliance rule's and the one its rebuilds take,
    and each rule that names either is reached by some update listed here, so
    a rule bringing a dependency onto either branch names one this check
    does not hold until it is listed; a pin the appliance rule brings in by
    its file is held to the list by the census below, and a pin of the same
    dependencies in any other file is held off both branches by the case
    after this one.
    """
    config = renovate_config()
    releases = _appliance_rule(config)['groupSlug']
    rebuilds = _branch(config, APPLIANCE_UPDATES['Postgres image digest'])
    assert releases is not None
    assert rebuilds is not None

    windows: dict[str, set[tuple[str, ...]]] = {releases: set(), rebuilds: set()}
    for name, update in APPLIANCE_UPDATES.items():
        branch = _branch(config, update)
        assert branch in windows, f'the {name} travels on {branch}, apart from the appliance'
        windows[branch].add(_window(config, update))
    for branch, carried in windows.items():
        assert len(carried) == 1, f'{branch} opens on the window of whichever update sorts first: {carried}'
    assert windows[releases] == {()}, f'a release of the appliance is held to a window: {windows[releases]}'

    naming = [rule for rule in config['packageRules'] if rule.get('groupSlug') in windows]
    for rule in naming:
        assert any(effective(config, update, 'groupSlug') == rule for update in APPLIANCE_UPDATES.values()), (
            f'a rule brings onto an appliance branch an update this check does not hold:\n{rule}'
        )


#: Files the appliance rule does not match that a pin of one of its
#: dependencies could sit in: a module beside the settings, in their package,
#: and a settings module of another package.
ELSEWHERE = ('src/kluster/lib/state_backend/images.py', 'src/kluster/lib/settings.py')


def test_a_pin_of_the_appliances_dependencies_in_another_file_joins_neither_branch() -> None:
    """The census reads only the appliance's files, which covers every update on its branches because no other can join.

    A second pin of the Postgres image in another file, with a rule giving it
    a window of its own, would otherwise join the refreshes' branch by name,
    and the branch would open on whichever window sorts first, unseen by the
    census, which reads the appliance's files, and by the check above, which
    holds the updates listed. So no rule naming either branch can reach an
    update of a pin the custom managers read off the settings, presented
    from a file the appliance rule does not match and by any manager. That
    is a miss `reaches` in `renovate_config.py` proves, whichever rule
    renovate would take the update's group from.
    """
    config = renovate_config()
    patterns = _appliance_rule(config)['matchFileNames']
    branches = {
        _appliance_rule(config)['groupSlug'],
        _branch(config, APPLIANCE_UPDATES['Postgres image digest']),
    }
    assert None not in branches
    naming = [rule for rule in config['packageRules'] if rule.get('groupSlug') in branches]

    for path in ELSEWHERE:
        assert not any(matches(pattern, path) for pattern in patterns), f'the appliance rule matches {path}'
        for name, update in APPLIANCE_UPDATES.items():
            if update['matchFileNames'] != (APPLIANCE,):
                continue
            stray = {key: value for key, value in update.items() if key != 'matchManagers'}
            stray['matchFileNames'] = (path,)
            joining = [rule for rule in naming if reaches(rule, stray)]
            assert not joining, f'a {name} pinned in {path} can join an appliance branch:\n' + '\n'.join(
                map(str, joining)
            )


def _appliance_files(config: Json5Object) -> list[str]:
    """Every file under the appliance's package that the appliance rule's file patterns match."""
    patterns = _appliance_rule(config)['matchFileNames']
    package = ROOT / 'src/kluster/lib/state_backend'
    paths = [path.relative_to(ROOT).as_posix() for path in sorted(package.rglob('*')) if path.is_file()]
    return [path for path in paths if any(matches(pattern, path) for pattern in patterns)]


def test_every_pin_of_the_appliance_is_an_update_listed() -> None:
    """Each dependency a custom manager reads off the appliance's files is one `APPLIANCE_UPDATES` presents.

    The appliance rule groups by file, so a pin added to the settings with a
    manager of its own joins the releases' branch with no rule naming it, and
    the check above would not see it. A manager's dependency is the name its
    template gives, or the `depName` its match strings capture in the files it
    reads; a manager whose dependency this census cannot read fails it.
    """
    config = renovate_config()
    files = _appliance_files(config)
    assert APPLIANCE in files
    listed_names = {name for update in APPLIANCE_UPDATES.values() for name in update['matchDepNames']}

    for entry in config['customManagers']:
        read = [
            path for path in files if any(matches(pattern, path) for pattern in entry.get('managerFilePatterns', []))
        ]
        if not read:
            continue
        template = entry.get('depNameTemplate')
        if template is not None:
            names = {template}
        else:
            names = {
                found['depName']
                for written in entry.get('matchStrings', [])
                for path in read
                for found in as_python_spells_it(written).finditer((ROOT / path).read_text())
            }
        assert names, f'a manager on the appliance reads a dependency this census cannot name:\n{entry}'
        assert names <= listed_names, f'{sorted(names - listed_names)} move on an appliance branch unlisted'
