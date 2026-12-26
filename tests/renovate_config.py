"""`renovate.json5` as renovate reads it, and which of its rules reach an update.

The file is parsed by `json5`, which reads JSON5 as renovate's
`JSON5.parse` does: comments, either quote, trailing commas, and a key set
twice taking its last value. A suite holds a rule by reading its parsed
value, so a string is the value renovate reads, every escape undone, and a
file that is not JSON5 fails every suite that reads it, as it stops renovate.

A custom manager's `matchStrings` are regular expressions, and no suite
writes one out: `pins_off` applies the managers of `renovate.json5` to a file
of the repository as renovate does, and gives each pin with what renovate
looks it up and moves it by, which a suite holds to the pins the program
reads. A manager set in a way that reading does not hold fails it.

A suite that holds which rules an update reaches reads each rule's match
patterns the way renovate does: `matches` for one pattern, `reaches` for a
rule and `effective` for the rule a key is taken from. The reading fails
closed. A pattern whose answer it cannot settle is taken as matching, so a
rule is cleared only by a matcher that provably misses, and a reading that
says no rule after another can reach an update holds in renovate too.
`tests/test_renovate_config.py` holds `matches` to renovate's own rules.
Where what is wanted is the key's value, `merged` reads it, and fails on a
rule that only might match.

What renovate can move a pin to starts from its versioning: `versioning` is
the one it looks the pin up under, and `as_version` how that one reads a
tag. No suite reads a registry, and how renovate orders the releases it
finds there is renovate's own to hold.

Whether renovate keeps an update at all is `enabled`, which reads the
matching rules and the top-level object named for the update's type the
way renovate merges them.
"""

from __future__ import annotations

import fnmatch
import functools
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import json5

#: A JSON5 object as `json5` parses it: the configuration, a rule, a manager.
type Json5Object = dict[str, Any]

#: The values an update presents to a rule's matchers, by matcher.
type Presents = dict[str, tuple[str, ...]]

ROOT = Path(__file__).parent.parent


@functools.cache
def renovate_config() -> Json5Object:
    """`renovate.json5` at the repository's root, parsed.

    Every case a process runs shares the value this returns, a worker's
    cases or all of a run that has no workers, so a case that needs a
    variant copies it first, with `copy.deepcopy`.
    """
    return json5.loads((ROOT / 'renovate.json5').read_text())


def matchers(rule: Json5Object) -> list[str]:
    """The keys a rule matches on, in the order it sets them: renovate tells them from the rest by their prefix."""
    return [key for key in rule if key.startswith(('match', 'exclude'))]


def group(rule: Json5Object) -> list[str]:
    """The group name and slug a rule sets, in the order it writes them."""
    return [rule[key] for key in rule if key in {'groupName', 'groupSlug'}]


def as_python_spells_it(pattern: str) -> re.Pattern[str]:
    """`pattern` compiled as Python spells it: a named group is `(?P<...>`, renovate's regex engine writes `(?<...>`.

    A class such as `\\w` holds ASCII alone, as it does to that engine.
    """
    return re.compile(pattern.replace('(?<', '(?P<'), re.ASCII)


def _regex(pattern: str) -> tuple[str, re.RegexFlag] | None:
    """The source and flags of the regular expression renovate reads `pattern` as, or `None` for a glob.

    Renovate's `isRegexMatch` and `parseRegexMatch`: a pattern is one when it
    opens with `/` or `!/` and closes with `/` or `/i`, which a lone `/`
    does too, as the empty expression; a final `i` ignores case.
    """
    if not (re.match(r'!?/', pattern) and re.search(r'/i?$', pattern)):
        return None
    source = re.sub(r'/i?$', '', re.sub(r'^!?/', '', pattern))
    return source, re.IGNORECASE if pattern.endswith('i') else re.NOFLAG


#: Regular-expression syntax renovate's engine and Python's do not read
#: alike. RE2 refuses lookaround, backreferences, atomic groups and possessive
#: quantifiers, a comment, a conditional and `\Z`: renovate then reads a match
#: pattern as a glob, and refuses the whole configuration over a match string.
#: Two it reads otherwise: a POSIX class, which Python reads as a set followed
#: by a literal `]`, and `{,n}`, which is literal text to RE2. The groups that
#: are read alike are listed instead, `(?:...)` and `(?<name>...)`, so any other
#: `(?` is taken as one the engines part on.
_UNSETTLED_REGEX = re.compile(r'\(\?(?!:|<\w)|\\[1-9Z]|\[:|[*+?}]\+|\{,')


def _settled(pattern: str, value: str) -> bool | None:
    """Whether one renovate match pattern matches `value`, or `None` where this reading cannot settle it.

    Unsettled are what `matches` names, and a glob's match through a
    wildcard or a class, which `fnmatch` makes across a `/` where
    `minimatch` does not; a glob's miss is settled.
    """
    if pattern.startswith('!'):
        return None
    regex = _regex(pattern)
    if regex is not None:
        source, flags = regex
        if _UNSETTLED_REGEX.search(source):
            return None
        try:
            return re.search(source, value, flags) is not None
        except re.error:
            return None
    if any(char in pattern for char in '{(\\') or '[:' in pattern:
        return None
    if pattern == '*':
        # Renovate matches a lone `*` against everything, before `minimatch`.
        return True
    # `fnmatch` spells a negated class `[!…]` alone; `minimatch` takes `[^…]`
    # too. A `**/` segment spans zero or more directories, which `fnmatch`'s
    # `*`, crossing `/`, covers. That crossing makes `fnmatch` match more than
    # `minimatch`, whose `*`, `?` and classes stop at a `/`, so a miss is
    # settled and a match through any of them is not.
    if not fnmatch.fnmatchcase(value.lower(), pattern.lower().replace('[^', '[!').replace('**/', '*')):
        return False
    return None if any(char in pattern for char in '*?[') else True


def matches(pattern: str, value: str) -> bool:
    """Whether one renovate match pattern -- a `/regex/` or `/regex/i`, a glob or a literal -- might match `value`.

    A regex is searched for, and a glob is matched ignoring case, as
    renovate's `minimatch` call is. What this reading cannot settle is taken
    as matching: a negated pattern (`!…`), whose effect depends on the rest
    of its list; a regex Python cannot compile, or one the two engines read
    apart; and glob syntax `fnmatch` does not share with `minimatch` --
    braces, extglobs, escapes and POSIX classes.
    """
    return _settled(pattern, value) is not False


def _patterns(rule: Json5Object, key: str) -> list[str] | None:
    """The patterns a rule lists under the matcher `key`; `None` where it sets no list there."""
    value = rule.get(key)
    return cast('list[str]', value) if isinstance(value, list) else None


#: A deprecated matcher renovate merges into another matcher's list before
#: matching.
_MERGED_MATCHER = re.compile(r'match\w+(?:Patterns|Prefixes)')


def reaches(rule: Json5Object, presents: Presents) -> bool:
    """Whether a rule can match an update presenting these values to its matchers.

    A `match…` key clears the rule when no pattern it lists matches any value
    the update presents for it. A key the update presents no value for, and
    a key set to something other than a list -- `matchCurrentVersion` takes
    a string -- are taken as matching, so a rule is only cleared by a
    matcher that provably misses. An `exclude…` key never clears it: an
    exclusion takes effect on a match, and `matches` can prove only a miss.
    A rule setting a deprecated key renovate merges into another matcher's
    list before matching -- `match…Patterns`, `match…Prefixes` -- is taken
    as matching.
    """
    if any(_MERGED_MATCHER.fullmatch(key) for key in rule):
        return True
    for key in filter(re.compile(r'match\w+').fullmatch, rule):
        values = presents.get(key)
        patterns = _patterns(rule, key)
        if values is None or not patterns:
            continue
        if not any(matches(pattern, value) for pattern in patterns for value in values):
            return False
    return True


def effective(config: Json5Object, presents: Presents, key: str) -> Json5Object | None:
    """The rule renovate takes `key` from for an update: the last one that sets it and can match.

    Every matching rule is merged in order, so a later one overrides an
    earlier one on any key both set. `None` when no rule sets the key.
    """
    setting = [rule for rule in config['packageRules'] if key in rule and reaches(rule, presents)]
    return setting[-1] if setting else None


#: The update types a top-level object can be named for, as `major: { ... }`
#: is (renovate 45.47.1, `UpdateTypesOptions` of `lib/config/types.ts`), but
#: for lock file maintenance, which is no update of a pin.
_UPDATE_TYPES = ('major', 'minor', 'patch', 'pin', 'digest', 'pinDigest', 'rollback', 'replacement')


def merged(config: Json5Object, presents: Presents, key: str) -> object:
    """The value of `key` renovate holds for an update once it has merged what sets it; `None` where nothing does.

    A rule's value wins over that of the object named for the update's type,
    and that one over the top level's, in the order `enabled` gives. The
    rule has to be one that matches for certain (`provably_matches`), since
    one that might not would leave the value another's. Where `presents`
    names no update type, a value that an object of one sets fails the
    reading, because whether it holds turns on the type.
    """
    rule = effective(config, presents, key)
    if rule is not None:
        assert provably_matches(rule, presents), f'whether this rule applies is not read here:\n{rule}'
        return rule[key]
    types = presents.get('matchUpdateTypes', _UPDATE_TYPES)
    of_its_type = [config[named][key] for named in types if key in config.get(named, {})]
    if not of_its_type:
        return config.get(key)
    assert len(types) == 1, f'{key} is set for one type of update, and which type this is is not known here'
    return of_its_type[0]


def provably_matches(rule: Json5Object, presents: Presents) -> bool:
    """Whether a rule matches an update presenting these values, as far as this reading can prove it.

    Every `match…` key the rule sets has a value presented for it, lists its
    patterns, holds no negated pattern, and has a pattern this reading
    settles as matching one of those values (`matches`); and the rule sets no
    `exclude…` key, nor a deprecated key renovate merges into another
    matcher's list (`reaches`). A rule this cannot prove may still match.
    Each value presented is one the update holds once renovate has merged
    its rules, not one it might hold, as `reaches` also allows: a value
    presented in excess would prove a match on it.
    """
    if any(key.startswith('exclude') or _MERGED_MATCHER.fullmatch(key) for key in rule):
        return False
    for key in filter(re.compile(r'match\w+').fullmatch, rule):
        values = presents.get(key)
        patterns = _patterns(rule, key)
        if values is None or not patterns or any(pattern.startswith('!') for pattern in patterns):
            return False
        if not any(_settled(pattern, value) for pattern in patterns for value in values):
            return False
    return True


@dataclass(frozen=True)
class Pin:
    """One pin a custom manager reads off a file, by the fields renovate looks it up and moves it by.

    `name` is what a rule's `matchDepNames` sees and `package` what the data
    source is asked for; each is the other where the manager gives one alone.
    """

    text: str
    """The text the manager matched, which holds the pin."""

    datasource: str
    name: str
    package: str
    value: str | None
    digest: str | None
    registry: str | None
    """The registry's URL as the manager gives it, before renovate normalizes it."""

    versioning: str | None
    extract_version: str | None


#: The fields a custom manager gives a pin, by renovate's names, each from the
#: match string's group of that name or from the manager's `<field>Template`.
_FIELDS = (
    'datasource',
    'depName',
    'packageName',
    'currentValue',
    'currentDigest',
    'registryUrl',
    'versioning',
    'extractVersion',
)

#: Every key of a custom manager this reading holds; `depType` says which rules
#: see the pin and not which pin is read. Another key, such as `enabled`,
#: might change that.
_MANAGER_KEYS = {
    'customType',
    'description',
    'managerFilePatterns',
    'matchStrings',
    'matchStringsStrategy',
    'depTypeTemplate',
    *(f'{field}Template' for field in _FIELDS),
}

#: A group's captured text in a template, unescaped; the rest of the template
#: language is not read here.
_CAPTURED = re.compile(r'\{\{\{(\w+)\}\}\}')


def _groups(patterns: list[re.Pattern[str]], text: str, *, recursive: bool) -> Iterator[tuple[str, dict[str, Any]]]:
    """Each match of a manager's match strings: the text matched, and what its groups captured.

    By default, renovate's `any`, each pattern is searched for in the whole
    text and each match is a pin. `recursive` searches for each pattern after
    the first inside each match of the one before it, and the last one's
    matches are the pins, each with every group on the way to it.
    """
    if not recursive:
        yield from ((found[0], found.groupdict()) for pattern in patterns for found in pattern.finditer(text))
        return
    first, *rest = patterns
    for found in first.finditer(text):
        if not rest:
            yield found[0], found.groupdict()
            continue
        for matched, captured in _groups(rest, found[0], recursive=True):
            yield matched, found.groupdict() | captured


def _expanded(template: str, captured: dict[str, Any]) -> str:
    """A manager's template with each group it names filled in."""
    names = _CAPTURED.findall(template)
    assert '{{' not in _CAPTURED.sub('', template), f'{template} is a template this reading does not expand'
    assert all(captured.get(name) for name in names), f'{template} names a group the match does not capture'
    return _CAPTURED.sub(lambda named: captured[named[1]], template)


def pins_read(manager: Json5Object, text: str) -> list[Pin]:
    """The pins a custom manager reads off `text`, in the order it reads them.

    Renovate's `regex` manager
    (https://github.com/renovatebot/renovate/tree/45.47.1/lib/modules/manager/custom/regex):
    a field is the manager's template for it, or else the group of that name,
    where it captured anything; and a match with no name, no data source, or
    neither a version nor a digest is dropped without a word, as it is here.

    A manager set in a way this reading does not hold fails it: another
    `customType`, the `combination` strategy, a key or a template it does not
    know, and a match string the two regex engines read apart, one with a `$`
    among them, which Python also matches before a file's last newline.
    """
    unread = manager.keys() - _MANAGER_KEYS
    assert not unread, f'{sorted(unread)} might change what renovate reads, which is not read here:\n{manager}'
    assert manager.get('customType') == 'regex', f'a manager of another type is not read here:\n{manager}'
    strategy = manager.get('matchStringsStrategy', 'any')
    assert strategy in {'any', 'recursive'}, f'the {strategy} strategy is not read here:\n{manager}'
    for written in manager['matchStrings']:
        unsettled = _UNSETTLED_REGEX.search(written) or re.search(r'(?<!\\)\$', written)
        assert not unsettled, f'{written} is no match string this reading holds'

    pins: list[Pin] = []
    patterns = [as_python_spells_it(written) for written in manager['matchStrings']]
    for matched, captured in _groups(patterns, text, recursive=strategy == 'recursive'):
        fields = {
            field: _expanded(manager[f'{field}Template'], captured)
            if f'{field}Template' in manager
            else captured.get(field) or None
            for field in _FIELDS
        }
        datasource = fields['datasource']
        name = fields['depName'] or fields['packageName']
        if not datasource or not name or not (fields['currentValue'] or fields['currentDigest']):
            continue
        pins.append(
            Pin(
                text=matched,
                datasource=datasource,
                name=name,
                package=fields['packageName'] or name,
                value=fields['currentValue'],
                digest=fields['currentDigest'],
                registry=fields['registryUrl'],
                versioning=fields['versioning'],
                extract_version=fields['extractVersion'],
            )
        )
    return pins


def reads(manager: Json5Object, path: str) -> bool:
    """Whether a custom manager reads the file at `path`, given from the repository's root.

    A manager whose file patterns might match the path and are not proved to
    (`matches`) fails the reading.
    """
    patterns = manager['managerFilePatterns']
    if not any(matches(pattern, path) for pattern in patterns):
        return False
    assert provably_matches({'matchFileNames': patterns}, {'matchFileNames': (path,)}), (
        f'whether this manager reads {path} is not read here:\n{manager}'
    )
    return True


def pins_off(config: Json5Object, path: str) -> list[Pin]:
    """Every pin the custom managers read off the repository's file at `path`, manager by manager.

    A pin two managers read is given twice. What keeps renovate from the file
    altogether, `ignorePaths` or a preset's, is not read.
    """
    text = (ROOT / path).read_text()
    return [pin for manager in config['customManagers'] if reads(manager, path) for pin in pins_read(manager, text)]


def looked_up(pin: Pin, path: str) -> Presents:
    """What a pin of the file at `path` presents to a rule's matchers when renovate looks it up.

    Its manager's name is `custom.regex` and no other: renovate puts the
    prefix before a custom manager's name for `matchManagers`, so a rule that
    lists the bare `regex` matches no pin (renovate 45.47.1,
    `lib/util/package-rules/managers.ts`).

    The type of an update is not known until the lookup has found one, so it
    is not among them.
    """
    return {
        'matchDepNames': (pin.name,),
        'matchPackageNames': (pin.package,),
        'matchManagers': ('custom.regex',),
        'matchFileNames': (path,),
        'matchDatasources': (pin.datasource,),
    }


def presented(config: Json5Object, path: str, name: str) -> Presents:
    """What the pins of this name in the file at `path` present (`looked_up`): one name may be pinned under many keys.

    A name no manager reads there fails the reading, and so does one whose
    pins present apart, since no one update stands for them.
    """
    read = [looked_up(pin, path) for pin in pins_off(config, path) if pin.name == name]
    assert read, f'the custom managers read no {name} off {path}'
    assert all(presents == read[0] for presents in read), f'the pins of {name} in {path} present apart: {read}'
    return read[0]


def versioning(config: Json5Object, pin: Pin, path: str) -> str:
    """The versioning renovate looks a pin of the file at `path` up under.

    A package rule's wins over the one its manager gives the pin, and where
    neither gives one it is the data source's default (renovate 45.47.1,
    `lib/workers/repository/process/fetch.ts`). Of those defaults the docker
    data source's alone is read here.
    """
    presents = looked_up(pin, path)
    if effective(config, presents, 'versioning') is None and pin.versioning is not None:
        return pin.versioning
    named = merged(config, presents, 'versioning')
    if named is None:
        assert pin.datasource == 'docker', f'the default versioning of {pin.datasource} is not read here'
        return 'docker'
    assert isinstance(named, str), f'versioning is set to {named!r}, which renovate does not read'
    return named


@dataclass(frozen=True)
class Version:
    """A tag a versioning reads as a version, by what bears on which others may take its place."""

    prerelease: bool
    """Whether it is one, which renovate does not offer in place of a release."""

    compatibility: tuple[object, ...]
    """What another version has to share with it to replace it, or to be replaced by it."""


#: The two patterns docker versioning reads a tag by: a commit's hash, which
#: is no version unless it is all digits, and what stands before the first
#: hyphen of any other tag.
_COMMIT_HASH = re.compile(r'[a-f0-9]{7,40}')
_DOCKER_VERSION = re.compile(r'(?P<release>\d+(?:\.\d+)*)(?P<prerelease>\w*)', re.ASCII)


def as_version(versioning: str, tag: str) -> Version | None:
    """`tag` as renovate reads it under `versioning`, or `None` where that reads no version in it.

    Two versionings are read, and any other fails. `docker` holds fixed what
    follows the first hyphen, and the number of parts the release has.
    `regex:` searches for its pattern, and holds fixed what the pattern
    captures as `compatibility`. (Renovate 45.47.1,
    `lib/modules/versioning/docker/index.ts` and `regex/index.ts` beside it.)
    """
    if versioning == 'docker':
        if _COMMIT_HASH.fullmatch(tag) and not tag.isdecimal():
            return None
        numbers, _, suffix = re.sub(r'^[vV]', '', tag).partition('-')
        read = _DOCKER_VERSION.fullmatch(numbers)
        if read is None:
            return None
        return Version(bool(read['prerelease']), (suffix, read['release'].count('.')))
    kind, _, pattern = versioning.partition(':')
    assert kind == 'regex', f'{versioning} is no versioning this reading holds'
    assert not _UNSETTLED_REGEX.search(pattern), f'{pattern} is no regex this reading holds'
    compiled = as_python_spells_it(pattern)
    assert compiled.groupindex.keys() & {'major', 'minor', 'patch'}, f'{pattern} captures no part of a release'
    found = compiled.search(tag)
    if found is None:
        return None
    captured = found.groupdict()
    return Version(bool(captured.get('prerelease')), (captured.get('compatibility'),))


def _enabled(setting: Json5Object) -> bool | None:
    """The `enabled` a rule or a top-level object sets; `None` where it sets none."""
    value = setting.get('enabled')
    assert value is None or isinstance(value, bool), f'enabled is set to {value!r}, which renovate does not read'
    return value


def enabled(config: Json5Object, presents: Presents) -> bool:
    """Whether renovate keeps an update enabled once it merges its package rules over its update type's object.

    Renovate merges the package rules, then the top-level object named for
    the update's type -- `patch: { enabled: false }` -- and then the package
    rules again, and drops an update whose `enabled` ends up `false`
    (renovate 45.47.1, `lib/workers/repository/updates/flatten.ts`). So
    the last matching rule that sets `enabled` decides, wherever it sits
    among the rules; where none sets it, the object for the update's type
    does, and where that sets nothing, the update is enabled. `presents`
    names the update's one type under `matchUpdateTypes`.

    The reading fails closed. The rules that set `enabled` are walked from
    the last, passing over each that provably misses the update (`reaches`);
    the first one left decides only when it provably matches
    (`provably_matches`), and otherwise fails, since a rule this reading
    cannot settle might not apply.

    Only that merge is read. What else drops or keeps an update is not:
    `ignoreDeps`, `ignorePaths`, `enabledManagers`, an `enabled` set at the
    top level or on a manager, and whatever a preset in `extends` sets.
    """
    (update_type,) = presents['matchUpdateTypes']
    for rule in reversed([rule for rule in config['packageRules'] if 'enabled' in rule]):
        if not reaches(rule, presents):
            continue
        assert provably_matches(rule, presents), f'whether this rule applies to the update is not read here:\n{rule}'
        return _enabled(rule) is not False
    block = config.get(update_type, {})
    assert isinstance(block, dict), f'the top-level {update_type} is no object'
    return _enabled(cast('Json5Object', block)) is not False


def allowed_versions(rule: Json5Object) -> re.Pattern[str] | None:
    """The `allowedVersions` a rule sets, as the regular expression renovate reads; `None` when it sets none.

    Renovate reads the setting as a regex when it is spelled as one and RE2
    compiles it, and otherwise as a range in the dependency's versioning,
    which this reading does not hold: a setting that is no regex fails here,
    as does a negated one, one with a template in it, which renovate expands
    first, and one the two engines read apart.
    """
    pattern = rule.get('allowedVersions')
    if pattern is None:
        return None
    regex = _regex(pattern)
    assert regex is not None, f'allowedVersions {pattern} is not a pattern'
    assert not pattern.startswith('!'), f'allowedVersions {pattern} is negated'
    assert '{{' not in pattern, f'allowedVersions {pattern} is a template'
    source, flags = regex
    assert not _UNSETTLED_REGEX.search(source), f'allowedVersions {pattern} is no regex this reading holds'
    return re.compile(source, flags)


def next_line(version: str) -> str:
    """The first release of the line after `version`'s: its next minor, with or without a leading `v`."""
    major, minor = version.removeprefix('v').split('.')[:2]
    return f'{major}.{int(minor) + 1}.0'
