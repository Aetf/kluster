"""`renovate.json5` as renovate reads it, and which of its rules reach an update.

The file is parsed by `json5`, which reads JSON5 as renovate's
`JSON5.parse` does: comments, either quote, trailing commas, and a key set
twice taking its last value. A suite holds a rule by reading its parsed
value, so a string is the value renovate reads, every escape undone, and a
file that is not JSON5 fails every suite that reads it, as it stops renovate.

A custom manager's `matchStrings` are regular expressions, which a suite
holds by writing each one out in Python and checking it two ways: that
`renovate.json5` holds exactly that pattern (`custom_manager`), and that the
pattern matches the file it is meant to read (`as_python_spells_it`).

A suite that holds which rules an update reaches reads each rule's match
patterns the way renovate does: `matches` for one pattern, `reaches` for a
rule and `effective` for the rule a key is taken from. The reading fails
closed. A pattern whose answer it cannot settle is taken as matching, so a
rule is cleared only by a matcher that provably misses, and a reading that
says no rule after another can reach an update holds in renovate too.
`tests/test_renovate_config.py` holds `matches` to renovate's own rules.

Whether renovate keeps an update at all is `enabled`, which reads the
matching rules and the top-level object named for the update's type the
way renovate merges them.
"""

from __future__ import annotations

import fnmatch
import functools
import re
from pathlib import Path
from typing import Any, cast

import json5

#: A JSON5 object as `json5` parses it: the configuration, a rule, a manager.
type Json5Object = dict[str, Any]

#: The values an update presents to a rule's matchers, by matcher.
type Presents = dict[str, tuple[str, ...]]


@functools.cache
def renovate_config() -> Json5Object:
    """`renovate.json5` at the repository's root, parsed.

    Every case a process runs shares the value this returns, a worker's
    cases or all of a run that has no workers, so a case that needs a
    variant copies it first, with `copy.deepcopy`.
    """
    return json5.loads((Path(__file__).parent.parent / 'renovate.json5').read_text())


def custom_manager(config: Json5Object, match_string: str) -> Json5Object:
    """The one custom manager whose `matchStrings` hold `match_string`, as renovate reads the string."""
    holding = [manager for manager in config['customManagers'] if match_string in manager['matchStrings']]
    assert len(holding) == 1, f'{len(holding)} custom managers read with {match_string}'
    return holding[0]


def matchers(rule: Json5Object) -> list[str]:
    """The keys a rule matches on, in the order it sets them: renovate tells them from the rest by their prefix."""
    return [key for key in rule if key.startswith(('match', 'exclude'))]


def group(rule: Json5Object) -> list[str]:
    """The group name and slug a rule sets, in the order it writes them."""
    return [rule[key] for key in rule if key in {'groupName', 'groupSlug'}]


def as_python_spells_it(pattern: str) -> re.Pattern[str]:
    """`pattern` compiled as Python spells it: a named group is `(?P<...>`, renovate's regex engine writes `(?<...>`."""
    return re.compile(pattern.replace('(?<', '(?P<'))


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
#: alike: lookaround and backreferences, which RE2 refuses (renovate then
#: reads the pattern as a glob), and a POSIX class, which RE2 reads as a
#: class and Python as a set followed by a literal `]`.
_UNSETTLED_REGEX = re.compile(r'\(\?<?[=!]|\\[1-9]|\[:')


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
    (renovate 44.249.1, `lib/workers/repository/updates/flatten.ts`). So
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
