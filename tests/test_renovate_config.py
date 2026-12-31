"""`renovate_config.py` reads `renovate.json5` as renovate parses it, and its match patterns as renovate reads them.

Renovate's reading of a pattern is `lib/util/string-match.ts`, cited here at
renovate 45.47.1
(https://github.com/renovatebot/renovate/blob/45.47.1/lib/util/string-match.ts):

-   `isRegexMatch` (lines 73-80) takes a pattern as a regex when it opens
    with `/` or `!/` and closes with `/` or `/i`; `parseRegexMatch` (82-92)
    strips both ends and ignores case when the pattern ends in `i`, and
    `getRegexPredicate` (94-106) searches for it. A regex the engine refuses
    to compile falls through to the glob.
-   Anything else is a glob, matched by `minimatch` with `dot` and `nocase`
    (line 17), and a lone `*` matches everything (line 22).
-   A leading `!` negates the pattern, and a list with negated patterns
    matches only where every one of them does (lines 29-60).

The suites hold `renovate.json5` with the reading, and clear a rule when it
says the rule misses, so the reading may report a match renovate would not
make but never miss one renovate makes. The cases below spell each pattern
as its value, the string renovate reads once the file is parsed.

A custom manager's reading of a file is
`lib/modules/manager/custom/regex/strategies.ts` and `utils.ts` beside it,
at renovate 45.47.1
(https://github.com/renovatebot/renovate/tree/45.47.1/lib/modules/manager/custom/regex).
It is held the other way about: a manager the reading does not hold fails it,
since a pin read that renovate does not read is one that never moves.

A versioning's reading of a tag is `lib/modules/versioning/docker/index.ts`
and `lib/modules/versioning/regex/index.ts`, at renovate 45.47.1
(https://github.com/renovatebot/renovate/tree/45.47.1/lib/modules/versioning).
Most tags the docker cases read are from its `index.spec.ts` and `readme.md`
there, with the answers those give. The rest, a leading `v`, a longer suffix,
another number of parts and a prerelease's suffix, follow `_parse` and
`isCompatible` of its `index.ts`.

The last cases hold what `renovate.json5` offers by two rules of
docs/operations.md §1: the patches of the images behind the internet's routes
and raw ports, and of what else answers there, are offered whatever newer
minor is out; and a bound admits the pin it is on.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

import apps_program
import k8s_base_installation
import pytest
from mock_monitor import Recorder
from rendered_pods import the_one
from renovate_config import (
    Json5Object,
    Pin,
    Version,
    allowed_versions,
    as_version,
    effective,
    enabled,
    looked_up,
    matches,
    merged,
    next_line,
    pins_off,
    pins_read,
    presented,
    provably_matches,
    reaches,
    reads,
    renovate_config,
    versioning,
)

from kluster import conventions
from kluster.lib.k8s import lb_pool_labels
from kluster.lib.state_backend import settings
from kluster.lib.versions import Versions, read_versions

ROOT = Path(__file__).parent.parent


def test_renovate_json5_is_json5() -> None:
    """Renovate refuses a configuration it cannot parse, and opens no pull request until it is fixed."""
    assert renovate_config()['packageRules']


#: Patterns renovate matches against the value, each with the rule that makes
#: it a match.
RENOVATE_MATCHES = [
    pytest.param(r'/^Pulumi\.yaml$/', 'Pulumi.yaml', id='a-regex-is-the-strings-value'),
    pytest.param('/^talosctl$/i', 'TalosCtl', id='a-final-i-ignores-case'),
    pytest.param('/talos/', 'siderolabs/talos-linux', id='a-regex-is-searched-for'),
    pytest.param('/', 'talosctl', id='a-lone-slash-is-the-empty-regex'),
    pytest.param('Talosctl', 'talosctl', id='a-literal-ignores-case'),
    pytest.param('SideroLabs/*', 'siderolabs/talos', id='a-glob-ignores-case'),
    pytest.param('*', 'docker/talos', id='a-lone-star-matches-everything'),
    pytest.param('docker/*', 'docker/.hidden', id='a-glob-matches-a-dotfile'),
    pytest.param('**/Pulumi.yaml', 'Pulumi.yaml', id='a-globstar-spans-no-directory'),
    pytest.param('{talosctl,kubectl}', 'talosctl', id='braces-expand'),
    pytest.param('@(talosctl|kubectl)', 'kubectl', id='an-extglob'),
    pytest.param(r'talos\*', 'talos*', id='an-escaped-glob-character-is-literal'),
    pytest.param('[[:alpha:]]alosctl', 'talosctl', id='a-posix-class'),
    pytest.param('[^k]alosctl', 'talosctl', id='a-caret-negates-a-class'),
]

#: Patterns renovate does not match against the value, and that the reading
#: settles as misses: without them a reading that matched everything would pass.
RENOVATE_MISSES = [
    pytest.param(r'/^Pulumi\.yaml$/', 'PulumiXyaml', id='an-escaped-dot-is-a-dot'),
    pytest.param('/^talosctl$/', 'TalosCtl', id='a-regex-without-i-keeps-case'),
    pytest.param('/^talos$/', 'talosctl', id='a-regex-anchors'),
    pytest.param('talosctl', 'kubectl', id='a-literal'),
    pytest.param('siderolabs/*', 'docker/talos', id='a-glob'),
    pytest.param('[^t]alosctl', 'talosctl', id='a-caret-class-excludes'),
]

#: Patterns whose answer the reading cannot settle, which it takes as matching
#: whatever renovate's answer: a negated pattern's depends on its list, a
#: regex Python cannot compile is not one Python can search for, one RE2
#: refuses -- lookaround, a backreference -- renovate reads as a glob instead,
#: and a POSIX class is a class to RE2 and a set and a `]` to Python.
UNSETTLED = [
    pytest.param('!talosctl', 'talosctl', id='a-negated-glob'),
    pytest.param('!/^talosctl$/', 'kubectl', id='a-negated-regex'),
    pytest.param('/^(?!kube)talosctl$/', 'kubectl', id='lookaround-re2-refuses'),
    pytest.param(r'/^(t)\1$/', 'tx', id='a-backreference-re2-refuses'),
    pytest.param('/^(talos$/', 'talosctl', id='a-regex-nothing-compiles'),
    pytest.param('/^(?<tool>talos)ctl$/', 'talosctl', id='a-named-group-python-does-not-compile'),
    pytest.param('/^[[:alpha:]]+$/', 'talosctl', id='a-posix-class-in-a-regex'),
]


@pytest.mark.parametrize(('pattern', 'value'), RENOVATE_MATCHES)
def test_what_renovate_matches_is_matched(pattern: str, value: str) -> None:
    assert matches(pattern, value)


@pytest.mark.parametrize(('pattern', 'value'), RENOVATE_MISSES)
def test_what_renovate_misses_and_the_reading_settles_is_missed(pattern: str, value: str) -> None:
    assert not matches(pattern, value)


@pytest.mark.parametrize(('pattern', 'value'), UNSETTLED)
def test_what_the_reading_cannot_settle_is_taken_as_matching(pattern: str, value: str) -> None:
    assert matches(pattern, value)


@pytest.mark.parametrize(
    'listing',
    [[r'/^TALOSCTL$/i'], [r'/^talos\.?ctl$/'], ['TalosCtl'], ['{talosctl,kubectl}'], ['kubectl', 'talosctl']],
    ids=['regex-with-i', 'escaped-regex', 'glob-in-another-case', 'brace-glob', 'second-of-two'],
)
def test_a_rule_reaching_the_update_by_renovates_reading_is_not_cleared(listing: list[str]) -> None:
    assert reaches({'matchDepNames': listing, 'groupName': 'tools'}, {'matchDepNames': ('talosctl',)})


def test_only_a_matcher_that_provably_misses_clears_a_rule() -> None:
    """A key the update presents no value for, a matcher set to no list and an exclusion all leave the rule standing."""
    rule = {'matchDepNames': ['talosctl'], 'matchUpdateTypes': ['major'], 'excludeDepNames': ['kubectl']}
    assert reaches(rule, {'matchDepNames': ('talosctl',)})
    assert reaches(rule, {'matchDepNames': ('talosctl',), 'excludeDepNames': ('talosctl',)})
    assert not reaches(rule, {'matchDepNames': ('kubectl',)})
    versioned = {'matchDepNames': ['talosctl'], 'matchCurrentVersion': '<1.0.0'}
    assert reaches(versioned, {'matchDepNames': ('talosctl',), 'matchCurrentVersion': ('2.0.0',)})


def test_a_rule_setting_a_key_renovate_merges_into_another_is_not_cleared() -> None:
    """Renovate appends `matchDepPatterns` to `matchDepNames` before matching, so the rule reaches `talosctl`."""
    assert reaches({'matchDepNames': ['kubectl'], 'matchDepPatterns': ['^talos']}, {'matchDepNames': ('talosctl',)})


def test_the_effective_rule_is_the_last_that_sets_the_key_and_can_match() -> None:
    config = {
        'packageRules': [
            {'matchDepNames': ['talosctl'], 'schedule': ['* 0-3 1 * *']},
            {'matchDepNames': ['talosctl'], 'schedule': ['* 0-3 2 * *']},
            {'matchDepNames': ['kubectl'], 'schedule': ['* 0-3 3 * *']},
        ]
    }
    found = effective(config, {'matchDepNames': ('talosctl',)}, 'schedule')
    assert found is not None
    assert found['schedule'] == ['* 0-3 2 * *']
    assert effective(config, {'matchDepNames': ('talosctl',)}, 'groupName') is None


def _patches_off(*rules: Json5Object) -> Json5Object:
    """A configuration with the top-level `patch` object turning patches off, and `rules` as its package rules."""
    return {'packageRules': list(rules), 'patch': {'automerge': False, 'enabled': False}}


#: A rule turning one dependency's patches back on.
TALOSCTL_PATCHES = {'matchDepNames': ['talosctl'], 'matchUpdateTypes': ['patch'], 'enabled': True}


def test_an_update_type_is_kept_as_renovate_merges_the_rules_over_its_object() -> None:
    """A matching rule setting `enabled` beats the update type's object from anywhere in the rules."""
    config = _patches_off(TALOSCTL_PATCHES)
    assert enabled(config, {'matchDepNames': ('talosctl',), 'matchUpdateTypes': ('patch',)})
    assert not enabled(config, {'matchDepNames': ('kubectl',), 'matchUpdateTypes': ('patch',)})
    assert enabled(config, {'matchDepNames': ('kubectl',), 'matchUpdateTypes': ('minor',)})
    later = _patches_off(TALOSCTL_PATCHES, {'matchUpdateTypes': ['patch'], 'enabled': False})
    assert not enabled(later, {'matchDepNames': ('talosctl',), 'matchUpdateTypes': ('patch',)})


def test_a_rule_is_proven_to_match_only_by_matchers_each_settled_on_a_value_presented() -> None:
    rule = {'matchDepNames': ['talosctl', '{kubectl,cmctl}'], 'matchUpdateTypes': ['patch']}
    patch = {'matchDepNames': ('talosctl',), 'matchUpdateTypes': ('patch',)}
    assert provably_matches(rule, patch)
    assert not provably_matches(rule, {'matchDepNames': ('talosctl',)})
    assert not provably_matches(rule, {**patch, 'matchDepNames': ('kubectl',)})


def test_a_glob_proves_a_match_only_without_a_wildcard() -> None:
    """`fnmatch` matches `*` across a `/`, which `minimatch` does not, so only a glob's miss settles through it."""
    path = 'src/kluster/lib/state_backend/settings.py'
    wildcard = {'matchFileNames': ['src/*/settings.py']}
    assert reaches(wildcard, {'matchFileNames': (path,)})
    assert not provably_matches(wildcard, {'matchFileNames': (path,)})
    assert not reaches(wildcard, {'matchFileNames': ('docs/settings.md',)})
    assert provably_matches({'matchFileNames': [path]}, {'matchFileNames': (path,)})
    assert provably_matches({'matchFileNames': ['*']}, {'matchFileNames': (path,)})


@pytest.mark.parametrize(
    'setting',
    [{'matchCurrentVersion': '<1.0.0'}, {'excludeDepNames': ['kubectl']}, {'matchDepNames': ['!kubectl']}],
    ids=['a-matcher-not-presented', 'an-exclusion', 'a-negated-pattern'],
)
def test_a_rule_that_might_not_apply_does_not_decide_whether_an_update_is_kept(setting: Json5Object) -> None:
    """The last rule setting `enabled` that the reading cannot clear decides only where it provably applies."""
    rule = {**TALOSCTL_PATCHES, **setting}
    patch = {'matchDepNames': ('talosctl',), 'matchUpdateTypes': ('patch',)}
    assert reaches(rule, patch)
    assert not provably_matches(rule, patch)
    with pytest.raises(AssertionError):
        _ = enabled(_patches_off(rule), patch)


@pytest.mark.parametrize(
    ('pattern', 'admits', 'refuses'),
    [(r'/^5\.3\./', '5.3.1', '5.30.0'), (r'/^v1\.36\./i', 'V1.36.2', 'v1.37.0')],
    ids=['an-escaped-regex', 'a-final-i'],
)
def test_a_bound_is_the_regex_renovate_reads(pattern: str, admits: str, refuses: str) -> None:
    bound = allowed_versions({'allowedVersions': pattern})
    assert bound is not None
    assert bound.search(admits)
    assert not bound.search(refuses)


def test_a_rule_without_a_bound_has_none() -> None:
    assert allowed_versions({'matchDepNames': ['talosctl']}) is None


@pytest.mark.parametrize(
    'pattern',
    ['<2.0.0', r'!/^2\./', r'/^{{major}}\./', r'/^(?!2\.)/'],
    ids=['range', 'negated', 'template', 're2-refuses'],
)
def test_a_bound_the_reading_does_not_hold_fails(pattern: str) -> None:
    """A range is read in the dependency's versioning, a negation inverts, a template is expanded first.

    And a lookahead RE2 refuses leaves renovate with no regex, so it rejects the setting.
    """
    with pytest.raises(AssertionError, match=re.escape(pattern)):
        _ = allowed_versions({'allowedVersions': pattern})


@pytest.mark.parametrize(
    ('version', 'following'),
    [('1.36.6', '1.37.0'), ('v1.36.3', '1.37.0'), ('2.9.1', '2.10.0'), ('5.3.1', '5.4.0'), ('17.11', '17.12.0')],
)
def test_the_next_line_is_the_next_minor(version: str, following: str) -> None:
    assert next_line(version) == following


#: A custom manager that reads `tool = <owner>/<name> <version>`, and a file of two such lines and one with no version.
TOOLS: Json5Object = {
    'customType': 'regex',
    'managerFilePatterns': [r'/^tools\.txt$/'],
    'matchStrings': [r'tool = (?<depName>[\w-]+/(?<short>[\w-]+)) ?(?<currentValue>\d[\d.]*)?'],
    'datasourceTemplate': 'github-releases',
}
TOOLS_FILE = 'tool = siderolabs/talos 1.13.9\ntool = aetf/unversioned\ntool = FiloSottile/age 1.2.1\n'


def test_a_custom_managers_pin_is_each_match_with_a_name_a_data_source_and_a_version() -> None:
    """A match of any of the match strings is one, and one with neither version nor digest is dropped.

    A digest alone is enough, and a package's name alone is the pin's name. A
    class is ASCII's, so the first match string captures no version after a
    name with an accent in it.
    """
    by_digest = r'image = (?<packageName>\S+)@(?<currentDigest>\S+)'
    another = r'tool = (?<depName>FiloSottile/age) (?<currentValue>\S+)'
    text = f'{TOOLS_FILE}tool = siderolabs/tal\u00f3s 1.0\nimage = example.invalid/app@sha256:ab\n'
    pins = pins_read({**TOOLS, 'matchStrings': [*TOOLS['matchStrings'], another, by_digest]}, text)

    assert [(pin.datasource, pin.name, pin.package, pin.value, pin.digest) for pin in pins] == [
        ('github-releases', 'siderolabs/talos', 'siderolabs/talos', '1.13.9', None),
        ('github-releases', 'FiloSottile/age', 'FiloSottile/age', '1.2.1', None),
        ('github-releases', 'FiloSottile/age', 'FiloSottile/age', '1.2.1', None),
        ('github-releases', 'example.invalid/app', 'example.invalid/app', None, 'sha256:ab'),
    ]
    assert pins_read({key: value for key, value in TOOLS.items() if key != 'datasourceTemplate'}, TOOLS_FILE) == []


def test_a_managers_template_wins_over_the_capture_and_is_expanded_with_the_groups() -> None:
    templates = {'depNameTemplate': 'the-tool', 'packageNameTemplate': 'mirror/{{{short}}}'}
    (talos, _) = pins_read({**TOOLS, **templates}, TOOLS_FILE)

    assert (talos.name, talos.package) == ('the-tool', 'mirror/talos')


def test_a_recursive_managers_pins_are_the_last_patterns_matches_inside_the_first_ones() -> None:
    """Each pin carries the groups of every match around it, and a match outside the first pattern's is none."""
    recursive: Json5Object = {
        **TOOLS,
        'matchStringsStrategy': 'recursive',
        'matchStrings': [r'(?<depName>\w+) = \[[^\]]*\]', r'"(?<currentValue>[^"]+)"'],
    }
    pins = pins_read(recursive, 'inside = ["1.0", "2.0"]\noutside = "3.0"\n')

    assert [(pin.name, pin.value) for pin in pins] == [('inside', '1.0'), ('inside', '2.0')]


@pytest.mark.parametrize(
    'setting',
    [
        {'customType': 'jsonata'},
        {'matchStringsStrategy': 'combination'},
        {'enabled': False},
        {'packageNameTemplate': 'mirror/{{short}}'},
        {'packageNameTemplate': '{{{absent}}}'},
        {'matchStrings': [r'tool = (?!aetf)(?<depName>\S+) (?<currentValue>\S+)']},
        {'matchStrings': [r'tool = (?<depName>\S+) (?<currentValue>\S+)$']},
        {'matchStrings': [r'tool = (?<depName>\S++) (?<currentValue>\S+)']},
        {'matchStrings': [r'tool = (?<depName>\S+) (?<currentValue>\d[\d.]{,3})']},
    ],
    ids=[
        'another-type',
        'combination',
        'a-key-not-known',
        'another-template-syntax',
        'a-group-not-captured',
        're2-refuses',
        'an-end-of-text',
        'a-possessive-quantifier',
        'a-bound-with-no-lower-end',
    ],
)
def test_a_manager_the_reading_does_not_hold_fails_it(setting: Json5Object) -> None:
    """Each is the manager the cases above read with, with one thing set that might read another pin or none."""
    with pytest.raises(AssertionError):
        _ = pins_read({**TOOLS, **setting}, TOOLS_FILE)


def test_a_manager_that_only_might_read_a_file_fails_the_reading() -> None:
    assert reads(TOOLS, 'tools.txt')
    assert not reads(TOOLS, 'docs/tools.txt')
    with pytest.raises(AssertionError):
        _ = reads({**TOOLS, 'managerFilePatterns': ['tools.*']}, 'tools.txt')


def test_a_merged_value_is_the_deciding_rules_or_the_top_levels_and_never_a_rules_that_might_not_apply() -> None:
    presents = {'matchDepNames': ('talosctl',)}
    config: Json5Object = {
        'rebaseWhen': 'conflicted',
        'packageRules': [
            {'matchDepNames': ['kubectl'], 'rebaseWhen': 'never'},
            {'matchDepNames': ['talosctl', 'kubectl'], 'groupSlug': 'tools'},
        ],
    }
    assert merged(config, presents, 'rebaseWhen') == 'conflicted'
    assert merged(config, presents, 'groupSlug') == 'tools'
    assert merged(config, presents, 'schedule') is None
    config['packageRules'].append({'matchDepNames': ['talos*'], 'groupSlug': 'talos'})
    with pytest.raises(AssertionError):
        _ = merged(config, presents, 'groupSlug')


def test_a_merged_value_an_update_types_object_sets_is_that_types_and_unread_where_the_type_is_not_known() -> None:
    """The object is merged after the rules, which are then applied again over it, so a rule still wins."""
    config: Json5Object = {
        'schedule': ['* * * * *'],
        'digest': {'schedule': ['* 0-3 1 * *']},
        'packageRules': [{'matchDepNames': ['kubectl'], 'schedule': ['* 0-3 2 * *']}],
    }
    assert merged(config, {'matchDepNames': ('talosctl',), 'matchUpdateTypes': ('digest',)}, 'schedule') == [
        '* 0-3 1 * *'
    ]
    assert merged(config, {'matchDepNames': ('talosctl',), 'matchUpdateTypes': ('minor',)}, 'schedule') == ['* * * * *']
    assert merged(config, {'matchDepNames': ('kubectl',), 'matchUpdateTypes': ('digest',)}, 'schedule') == [
        '* 0-3 2 * *'
    ]
    with pytest.raises(AssertionError):
        _ = merged(config, {'matchDepNames': ('talosctl',)}, 'schedule')


@pytest.mark.parametrize(
    ('datasource', 'managers', 'rules', 'expected'),
    [
        ('docker', None, None, 'docker'),
        ('docker', 'loose', None, 'loose'),
        ('docker', 'loose', 'semver', 'semver'),
        ('pypi', None, 'semver', 'semver'),
    ],
    ids=['the-data-sources', 'the-managers', 'a-rules', 'a-rules-over-a-default-not-read'],
)
def test_a_pins_versioning_is_a_rules_before_its_managers_before_its_data_sources(
    datasource: str, managers: str | None, rules: str | None, expected: str
) -> None:
    pin = Pin('', datasource, 'tool', 'tool', '1.0', None, None, managers, None)
    naming = [] if rules is None else [{'matchDepNames': ['tool'], 'versioning': rules}]
    assert versioning({'packageRules': naming}, pin, 'tools.txt') == expected


def test_a_default_versioning_the_reading_does_not_hold_fails() -> None:
    pin = Pin('', 'pypi', 'tool', 'tool', '1.0', None, None, None, None)
    with pytest.raises(AssertionError):
        _ = versioning({'packageRules': []}, pin, 'tools.txt')


@pytest.mark.parametrize(
    ('tag', 'expected'),
    [
        ('1.2.3', True),
        ('18.04', True),
        ('3', True),
        ('v1.2.3', True),
        ('12.15.0-alpine', True),
        ('foo', False),
        ('0a1b2c3', False),
        ('0a1b2c3d4e5f6a7b8c9d0a1b2c3d4e5f6a7b8c9d', False),
        ('123098140293', True),
        ('01aecc#v2.1.0', False),
    ],
)
def test_docker_versioning_reads_a_version_where_renovate_does(tag: str, expected: bool) -> None:
    assert (as_version('docker', tag) is not None) == expected


@pytest.mark.parametrize(
    ('tag', 'replaces'),
    [
        ('12.16.0-alpine', True),
        ('v12.16.0-alpine', True),
        ('12.16.0', False),
        ('12.16.0-stretch', False),
        ('12.16.0-alpine-slim', False),
        ('12.16-alpine', False),
    ],
)
def test_docker_versioning_holds_the_suffix_and_the_number_of_parts(tag: str, replaces: bool) -> None:
    pinned, other = as_version('docker', '12.15.0-alpine'), as_version('docker', tag)
    assert pinned is not None
    assert other is not None
    assert (other.compatibility == pinned.compatibility) == replaces


def test_docker_versioning_reads_letters_after_the_numbers_as_a_prerelease() -> None:
    read = [as_version('docker', tag) for tag in ('3.7.0b1', '3.7.0b1-alpine', '3.7.0-b1')]
    assert [version is not None and version.prerelease for version in read] == [True, True, False]


def test_a_regex_versioning_searches_for_its_pattern_and_holds_its_compatibility() -> None:
    pattern = r'regex:(?<major>\d+)\.(?<minor>\d+)(?<prerelease>rc\d+)?-(?<compatibility>\w+)$'
    assert as_version(pattern, 'release-1.2-noble') == Version(prerelease=False, compatibility=('noble',))
    assert as_version(pattern, '1.3rc1-noble') == Version(prerelease=True, compatibility=('noble',))
    assert as_version(pattern, '1.2-noble-slim') is None


@pytest.mark.parametrize(
    'named',
    ['loose', r'regex:^(?<release>\d+)$', r'regex:^(?!2)(?<major>\d+)$'],
    ids=['loose', 'no-part', 're2-refuses'],
)
def test_a_versioning_the_reading_does_not_hold_fails(named: str) -> None:
    """Renovate refuses a pattern that captures no part of a release, and with it the configuration."""
    with pytest.raises(AssertionError):
        _ = as_version(named, '1')


SERVICE = 'kubernetes:core/v1:Service'
WORKLOADS = tuple(f'kubernetes:apps/v1:{kind}' for kind in ('Deployment', 'StatefulSet', 'DaemonSet'))
HTTP_ROUTE = 'crds:gateway.networking.k8s.io/v1:HTTPRoute'

#: The Gateways that clients on the internet reach, and the labels that put a raw port's Service at one's address.
INTERNET = {name: entry for name, entry in conventions.GATEWAYS.items() if entry.audience == 'internet'}
INTERNET_POOLS = [lb_pool_labels(entry.pool) for entry in INTERNET.values()]

#: The Services behind a route that a chart installs, by namespace and name, each with the pin that brings the image
#: that answers: the image's own where one is laid over the chart's, and the chart's where none is.
OF_A_CHART = {('monitoring', 'monitoring-grafana'): 'versions:image-grafana'}

#: What answers the internet beside a Service: Cilium's Envoy, and the APIs of the nodes at the balancer.
BESIDE_A_SERVICE = ('versions:chart-cilium', 'versions:talos', 'versions:kubernetes')


def _dialed_from_the_internet(monitor: Recorder) -> Iterator[tuple[str, str, int]]:
    """Each Service port behind a route of an `internet` Gateway, or at a raw port's address of one: its namespace, name and port."""
    for route in monitor.of_type(HTTP_ROUTE):
        namespace, spec = route.inputs['metadata']['namespace'], route.inputs['spec']
        if any(parent['name'] in INTERNET for parent in spec['parentRefs']):
            for backend in (backend for rule in spec['rules'] for backend in rule.get('backendRefs', [])):
                yield backend.get('namespace', namespace), backend['name'], int(backend['port'])
    for service in monitor.of_type(SERVICE):
        metadata = service.inputs['metadata']
        if any(labels.items() <= metadata.get('labels', {}).items() for labels in INTERNET_POOLS):
            for port in service.inputs['spec']['ports']:
                yield metadata['namespace'], metadata['name'], int(port['port'])


def _answering(monitor: Recorder, namespace: str, name: str, port: int) -> list[str]:
    """The image of each container that answers the port of the Service; a Service the program does not declare is refused."""
    spec = the_one(monitor, SERVICE, name, namespace=namespace)['spec']
    (target,) = {it.get('targetPort', it['port']) for it in spec['ports'] if it['port'] == port}
    answering = [
        container['image']
        for typ in WORKLOADS
        for workload in monitor.of_type(typ)
        if workload.inputs['metadata'].get('namespace') == namespace
        and spec['selector'].items() <= workload.inputs['spec']['template']['metadata']['labels'].items()
        for container in workload.inputs['spec']['template']['spec']['containers']
        if any(target in (it.get('name'), it['containerPort']) for it in container.get('ports', []))
    ]
    assert answering, f'no container says that it answers port {port} of {namespace}/{name}'
    return answering


@pytest.mark.asyncio
async def test_the_patches_of_what_answers_the_internet_are_offered_whatever_minor_is_out() -> None:
    """A security fix there is mostly a patch, and one that is not offered is reported nowhere (docs/operations.md §1).

    The images are those of the containers that answer a route or a raw port
    on its internet side, as the two programs declare them, and the state
    backend's pooler, which its box declares. The programs run
    on stand-in pins, each of which is found by its key. Renovate proposes the
    newest of a dependency's minors and patches alone, unless it is told to
    look for the two apart.
    """
    keys = {pin: key for key, pin in k8s_base_installation.VERSIONS_CONFIG.items() if isinstance(pin, str)}
    reached = {
        key
        for monitor in (await apps_program.declared(), (await k8s_base_installation.applied()).monitor)
        for namespace, name, port in _dialed_from_the_internet(monitor)
        for key in (
            [OF_A_CHART[namespace, name]]
            if (namespace, name) in OF_A_CHART
            else [keys[image] for image in _answering(monitor, namespace, name, port)]
        )
    }
    assert reached
    config = renovate_config()
    pins = {
        key[0]: (path, pin)
        for path in ('versions/apps.yaml', 'versions/k8s-base.yaml', 'versions/physical.yaml', 'versions/shared.yaml')
        for pin in pins_off(config, path)
        if (key := re.match(r'versions:[\w-]+', pin.text))
    }
    answering = [(pin.name, looked_up(pin, path)) for path, pin in (pins[key] for key in (*reached, *BESIDE_A_SERVICE))]
    pooler = settings.PGBOUNCER_REPOSITORY
    answering.append((pooler, presented(config, 'src/kluster/lib/state_backend/settings.py', pooler)))
    held_back = set[str]()
    for name, found in answering:
        # A custom manager gives these pins no type.
        presents = {**found, 'matchDepTypes': ()}
        patch = {**presents, 'matchUpdateTypes': ('patch',)}
        if (
            not enabled(config, patch)
            or merged(config, presents, 'separateMinorPatch') is not True
            or merged(config, patch, 'dependencyDashboardApproval')
        ):
            held_back.add(name)
    assert not held_back, 'renovate does not offer the patches of these, which answer the internet'


def _bounds(matcher: str, name: str) -> list[re.Pattern[str]]:
    """The `allowedVersions` of each rule that `name` alone is listed for under `matcher`."""
    return [
        bound
        for rule in renovate_config()['packageRules']
        if rule.get(matcher) == [name] and (bound := allowed_versions(rule)) is not None
    ]


def test_the_interpreters_bound_admits_the_pin() -> None:
    """A bound that its pin has left behind offers the pin nothing, and renovate reports it nowhere."""
    pinned = (ROOT / '.python-version').read_text().strip()
    assert all(bound.search(pinned) for bound in _bounds('matchManagers', 'pyenv'))


def test_the_gateway_apis_bound_admits_the_pins_line_and_not_the_next() -> None:
    pin = Versions(read_versions(ROOT / 'versions')).manifest['gateway-api']
    (bound,) = _bounds('matchDepNames', pin.repository)
    assert bound.search(pin.release), f'the bound {bound.pattern} refuses the pinned {pin.release}'
    assert not bound.search(f'v{next_line(pin.release)}'), f'the bound {bound.pattern} admits the next line'
