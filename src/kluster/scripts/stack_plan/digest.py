"""What a plan that waits for its reviewer changes, in the words of a push to the operator's phone (operations.md §4).

`text` is the digest: how many resources the plan changes by each operation,
each of those resources by type and name, and what the push that started the
run carries. It holds no value of a property and no address, since the log
and the annotations of a public repository's run are public. It is read from
the event log of the preview that planned the steps, so it says what that
preview printed.

**A digest that is too long loses resources from its end**, and one line says
how many. They are in the order of `WORDS`, so a delete and a replacement are
the last to go. The counts are of the whole plan whatever is left out.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import subprocess as sp
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path
from typing import cast

from kluster.lib import Refused, pulumi_engine
from kluster.lib.state_only import CHANGES_NO_RESOURCE
from kluster.scripts.stack_plan import guard

log = logging.getLogger(__name__)

#: The most characters a digest has. A push to a phone is at most 4096 bytes
#: whole (https://firebase.google.com/docs/cloud-messaging/error-codes), and a
#: Chinese character is three of them, so this leaves a quarter for its title,
#: buttons and links. The runner cuts an annotation's message at 4096
#: characters, from its end and without a mark (`_maxIssueMessageLength`,
#: https://github.com/actions/runner/blob/v2.339.1/src/Runner.Worker/ExecutionContext.cs#L146),
#: which a digest never reaches.
LENGTH = 1000

#: The most changes of the push a digest gives by title, and the most
#: characters of each title: together about half of `LENGTH`, which leaves
#: the other half to the resources.
CARRIED = 5
TITLE_LENGTH = 80

#: What a stack holds, in the words of the person who reads the push; one that
#: is not here goes by its name.
HOLDS = {'physical': '节点和网关'}

#: What each operation is called, in the order the digest lists them, the ones
#: that lose something first. One that is not here goes by the engine's own
#: name, ahead of them all.
WORDS = {
    'delete': '删除',
    pulumi_engine.OLD_COPY_DELETE: '删除旧副本',
    'replace': '替换',
    'create': '新建',
    'import': '接管',
    'update': '更新',
}

#: The operations that delete what a provider holds.
DELETING = frozenset({'delete', pulumi_engine.OLD_COPY_DELETE, 'replace'})

#: Where a GitHub Actions runner puts the event that started the run.
EVENT_PATH_ENV = 'GITHUB_EVENT_PATH'

#: How long the forge may take to list its pull requests' heads: a stop-loss.
HEADS_TIMEOUT = 30

#: What could be an address: `ipaddress` says which of them is one.
_ADDRESS = re.compile(
    r'(?<![0-9A-Za-z.:])(?:\d{1,3}(?:\.\d{1,3}){3}(?![0-9A-Za-z])'
    r'|[0-9A-Fa-f]*:[0-9A-Fa-f:]*:[0-9A-Fa-f]*(?![0-9A-Za-z:]))'
)


@dataclass(frozen=True)
class Change:
    """One operation of the plan on one resource, by the last part of the resource's type and its name."""

    op: str
    kind: str
    name: str


@dataclass(frozen=True)
class Carried:
    """One change of a push: a pull request by its number, or a commit that is no pull request's, with none."""

    number: int | None
    title: str


def text(stack: str, events: str, carried: Sequence[Carried]) -> str:
    """The digest of `stack`'s plan, from the preview's event log and what the push carries, at most `LENGTH` long.

    Refuses a log that was cut short, or that plans no change.
    """
    found = changes(events)
    ops = [change.op for change in found]
    counts = '、'.join(f'{_word(op)} {len(list(same))} 个' for op, same in groupby(ops))
    head = [f'{HOLDS.get(stack, f"{stack} ")}要改：{counts}']
    if DELETING.intersection(ops):
        head.append('被删除或替换的资源，里面的数据可能会丢')
    tail = ['这次推送：'] if carried else []
    tail += [
        change.title if change.number is None else f'#{change.number} {change.title}' for change in carried[:CARRIED]
    ]
    if rest := carried[CARRIED:]:
        numbers = '、'.join(f'#{change.number}' for change in rest if change.number is not None)
        tail.append(f'另有 {len(rest)} 项' + (f'：{numbers}' if numbers else ''))
    for named in range(len(found), -1, -1):
        lines = [
            f'{_word(op)} {kind}：{"、".join(change.name for change in same)}'
            for (op, kind), same in groupby(found[:named], key=lambda change: (change.op, change.kind))
        ]
        if left := len(found) - named:
            lines.append(f'另有 {left} 个资源没列出，在运行日志里')
        digest = _without_addresses('\n'.join([*head, *lines, *tail]))
        if len(digest) <= LENGTH:
            return digest
    raise Refused(f'the digest of {stack} is longer than {LENGTH} characters with no resource named')


def _word(op: str) -> str:
    return WORDS.get(op, op)


def changes(events: str) -> list[Change]:
    """Each operation of the event log that changes a resource, in the digest's order; a replacement's steps are one.

    A replacement deletes one old copy, so a second such delete is a copy left
    over from before it, and is said beside it. A default provider is no
    resource a provider holds (`guard`).
    """
    ops: dict[str, list[str]] = {}
    summarized = False
    for line in filter(str.strip, events.splitlines()):
        try:
            event = cast('dict[str, dict[str, dict[str, str]]]', json.loads(line))
        except ValueError as exc:
            raise Refused(f'the event log holds a line that is not JSON: {exc}') from exc
        summarized = summarized or pulumi_engine.SUMMARY in event
        if (started := event.get(pulumi_engine.STEP_STARTED)) is None:
            continue
        step = started['metadata']
        if step['op'] not in CHANGES_NO_RESOURCE and not guard.default_provider(step['urn']):
            ops.setdefault(step['urn'], []).append(step['op'])
    if not summarized:
        raise Refused('the event log ends before the preview summary, so it was cut short')
    if not ops:
        raise Refused('the event log plans no change of a resource')
    order = list(WORDS)
    return sorted(
        (
            Change(op=op, kind=urn.split('::')[2].rpartition(':')[2], name=urn.split('::', 3)[3])
            for urn, planned in ops.items()
            for op in _said(planned)
        ),
        key=lambda change: (order.index(change.op) if change.op in WORDS else -1, change.op, change.kind, change.name),
    )


def _said(planned: Sequence[str]) -> list[str]:
    """The operations the digest says of one resource, from the steps the engine plans on it."""
    if 'replace' not in planned:
        return list(dict.fromkeys(planned))
    left_over = planned.count(pulumi_engine.OLD_COPY_DELETE) > 1
    return ['replace', pulumi_engine.OLD_COPY_DELETE] if left_over else ['replace']


def _without_addresses(digest: str) -> str:
    """`digest` with every IPv4 and IPv6 address in it replaced."""

    def replaced(found: re.Match[str]) -> str:
        try:
            _ = ipaddress.ip_address(found[0])
        except ValueError:
            return found[0]
        return '<address>'

    return _ADDRESS.sub(replaced, digest)


def carried(environ: Mapping[str, str]) -> list[Carried]:
    """What the push that started this run carries: each pull request by number and title, oldest first.

    A run no push started carries nothing. A landing is a fast-forward of
    `main` (dispatch.md §2.1), so a pull request's head is a commit of the
    push, and the commits since the head before it are its own. Git carries no
    pull request's title, so the title is the head's, and says that it is one
    of several where it is. A commit after the last such head stands by itself, with no
    number, as every commit does where the forge does not list the heads.
    """
    if (path := environ.get(EVENT_PATH_ENV)) is None:
        return []
    event = json.loads(Path(path).read_text())
    commits: list[dict[str, str]] = event.get('commits') or []
    if not commits:
        return []
    heads = _heads(event['repository']['clone_url'])
    entries: list[Carried] = []
    own: list[str] = []
    for commit in commits:
        own.append(commit['message'].partition('\n')[0])
        if (number := heads.get(commit['id'])) is not None:
            several = f'（共 {len(own)} 个提交，这是最后一个）' if len(own) > 1 else ''
            entries.append(Carried(number, _clipped(own[-1]) + several))
            own = []
    return entries + [Carried(None, _clipped(title)) for title in own]


def _clipped(title: str) -> str:
    """`title` on one line, of at most `TITLE_LENGTH` characters."""
    title = ' '.join(title.split())
    return title if len(title) <= TITLE_LENGTH else f'{title[: TITLE_LENGTH - 1]}…'


def _heads(repository: str) -> dict[str, int]:
    """The number of the pull request each head on the forge is of, by commit; none where the forge does not answer.

    A head that several pull requests have is the newest one's: one closed and opened again has a new number.
    Read over git, which asks for no token: the step that runs the program holds none (ci.md §3).
    """
    log.info("reading the heads of %s's pull requests, for the ones this push carries", repository)
    try:
        listed = sp.run(
            ['git', 'ls-remote', repository, 'refs/pull/*/head'],
            stdin=sp.DEVNULL,
            stdout=sp.PIPE,
            env={**os.environ, 'GIT_TERMINAL_PROMPT': '0'},
            text=True,
            check=True,
            timeout=HEADS_TIMEOUT,
        ).stdout
    except (OSError, sp.SubprocessError) as exc:
        log.warning('the heads of the pull requests were not read, so the digest numbers none: %s', exc)
        return {}
    numbered = ((commit, int(ref.split('/')[2])) for commit, ref in map(str.split, listed.splitlines()))
    # A later pair of one commit replaces the earlier, so the highest number stands.
    return dict(sorted(numbered, key=lambda pair: pair[1]))


def command(stack: str, digest: str) -> str:
    """The workflow command that makes `digest` an annotation of the job, titled `the <stack> plan`."""
    data = digest.replace('%', '%25').replace('\r', '%0D').replace('\n', '%0A')
    return f'::notice title=the {stack} plan::{data}'
