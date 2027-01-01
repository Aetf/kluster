"""qui's rules, rendered from the policy that seedwatch reads.

A rule is one of qui's automations (`AutomationPayload`,
`internal/api/handlers/automations.go` at v1.40.0), and there are two kinds of
them, as seedwatch has two steps (`kluster.components.apps.qbittorrent.seedwatch`):

-   **one marks**: a finished torrent of a managed category, past the grace,
    that nothing outside the torrents has a hard link to, gets `MARKED`;
-   **the others delete** what is marked and has seeded enough, one for each
    tracker that the policy names and one for every other torrent.

A torrent with the tag `KEPT` is neither marked nor deleted. The files go with
a torrent unless another one has them too, which is qui's
`deleteWithFilesPreserveCrossSeeds`.

**A torrent is a tracker's by the host it announces at**: the policy's key
itself, or a name under it. Of several keys that take one host the first
holds, as seedwatch reads the policy.

**Where qui and seedwatch differ**, each by its source at the pinned release:

-   **Which files count.** qui looks at every file of a torrent, and seedwatch
    at its video and music alone. So a torrent of which the library still
    links some other file, an `.nfo`, or that misses such a file on disk, is
    marked by seedwatch and waits with qui; and one that has no video or music
    in it is left by seedwatch and treated as any other by qui.
-   **Whose link counts.** qui leaves out a hard link that another torrent's
    file is, and seedwatch counts every link. So torrents that link each other
    and nothing of the library are marked by qui, and are the library's to
    seedwatch. qui's reading stands: nothing of the library needs them, and a
    deletion of one takes that one's names off the files, which the other
    keeps under its own.
-   **The case of a tag**, which qui leaves out: `todelete` marks for qui and
    `keep` holds, and neither says anything to seedwatch.
-   **A torrent being checked** is not deleted by qui.
-   **A finished torrent with no time of completion** is unfinished to
    seedwatch, and may be deleted by qui.
-   **A torrent with several trackers** is held by qui to the first key of the
    policy that takes any of them, and by seedwatch to the key that takes the
    one the server reports.

Each rule is written as qui answers it, with what it fills in by itself, so
that a reader of its API can hold the two to each other
(`compare_rules.py`).
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from kluster.components.apps.qbittorrent.seedwatch import Policy, Tracker

__all__ = ('KEPT', 'MARKED', 'rule_files', 'rules')

#: The tag of a torrent that is to be deleted once it has seeded enough, and
#: of one that is to stay. Both are seedwatch's own words (`scan.py` at the
#: pinned commit), and a person sets either by hand too.
MARKED = 'ToDelete'
KEPT = 'Keep'

_DAY = 86400


def _is(field: str, operator: str, value: str) -> dict[str, Any]:
    return {'field': field, 'operator': operator, 'value': value}


def _all(*conditions: Mapping[str, Any]) -> dict[str, Any]:
    return {'operator': 'AND', 'conditions': list(conditions)}


def _any(*conditions: Mapping[str, Any]) -> dict[str, Any]:
    return {'operator': 'OR', 'conditions': list(conditions)}


_FINISHED = _is('AMOUNT_LEFT', 'EQUAL', '0')
_NOT_KEPT = _is('TAGS', 'NOT_EQUAL', KEPT)


def _rule(policy: Policy, name: str, trackers: str, conditions: Mapping[str, Any], *, dry_run: bool) -> dict[str, Any]:
    return {
        'name': name,
        'trackerPattern': trackers,
        'conditions': {'schemaVersion': '1', **conditions},
        'enabled': True,
        'dryRun': dry_run,
        'notify': False,
        'intervalSeconds': round(policy.interval_minutes * 60),
    }


def _delete(policy: Policy, name: str, trackers: str, done: Tracker, *, dry_run: bool) -> dict[str, Any]:
    """The rule that deletes what is marked, of the trackers the pattern `trackers` takes, once it has seeded as `done` says."""
    seeded = _is('RATIO', 'GREATER_THAN_OR_EQUAL', str(float(done.ratio)))
    if done.or_seed_days is not None:
        seeded = _any(seeded, _is('SEEDING_TIME', 'GREATER_THAN_OR_EQUAL', str(round(done.or_seed_days * _DAY))))
    condition = _all(_is('TAGS', 'EQUAL', MARKED), _NOT_KEPT, _FINISHED, seeded)
    action = {'enabled': True, 'mode': 'deleteWithFilesPreserveCrossSeeds', 'condition': condition}
    return _rule(policy, name, trackers, {'delete': action}, dry_run=dry_run)


def _hosts(key: str, sign: str = '') -> str:
    """The pattern of the tracker host `key` and every name under it; with `!` for its `sign`, the one that leaves them out.

    At v1.40.0 a leading dot takes the names under a host and not the host
    (`tokenMatchesDomain`, `internal/services/automations/rule_scope.go`),
    though qui's manual says that it takes both.
    """
    return f'{sign}{key},{sign}.{key}'


def rules(policy: Policy, *, dry_run: bool) -> Sequence[Mapping[str, Any]]:
    """Each rule, in the order qui tries them; under `dry_run` each says what it would do and does nothing."""
    unused = _all(
        _any(*(_is('CATEGORY', 'EQUAL', category) for category in policy.managed_categories)),
        _FINISHED,
        # An age, in seconds.
        _is('COMPLETION_ON', 'GREATER_THAN_OR_EQUAL', str(round(policy.grace_hours * 3600))),
        # A torrent whose files qui cannot all read meets no condition on this
        # field, this one among them.
        _is('HARDLINK_SCOPE', 'NOT_EQUAL', 'outside_qbittorrent'),
        _NOT_KEPT,
    )
    mark = {'enabled': True, 'tags': [MARKED], 'mode': 'add', 'condition': unused}
    # qui answers a tag action under both names.
    marking = _rule(policy, 'mark what the library has dropped', '*', {'tag': mark, 'tags': [mark]}, dry_run=dry_run)
    deleting: list[Mapping[str, Any]] = []
    # What an earlier rule takes, and no later one.
    taken: list[str] = []
    for key, tracker in policy.trackers.items():
        trackers = ','.join((_hosts(key), *taken))
        deleting.append(_delete(policy, f'delete what has seeded enough, {key}', trackers, tracker, dry_run=dry_run))
        taken.append(_hosts(key, '!'))
    default = Tracker(ratio=policy.default_ratio)
    others = ','.join(taken) or '*'
    deleting.append(
        _delete(policy, 'delete what has seeded enough, every other tracker', others, default, dry_run=dry_run)
    )
    return [marking, *deleting]


def rule_files(policy: Policy, *, dry_run: bool) -> Mapping[str, str]:
    """Each rule as a file, its request to qui's API, under names that sort in the rules' order."""
    return {
        f'rule-{number:02}.json': json.dumps(rule, ensure_ascii=False, indent=1) + '\n'
        for number, rule in enumerate(rules(policy, dry_run=dry_run), start=1)
    }
