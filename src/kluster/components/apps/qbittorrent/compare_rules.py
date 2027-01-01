"""Hold the rules that qui runs to the ones it was given at its start.

Run as the one container of the CronJob that
`kluster.components.apps.qbittorrent.qui` declares, under the interpreter of
the torrent server's image, so it imports nothing beyond the standard library.

qui lets whoever is signed in change what it was given: a rule, the server the
rules run on, or the rules that run on every server. So a run signs in with
qui's local account, reads the three back, signs out, and prints each
difference on a line of its own that starts with `FAIL:`. It exits 1 where it
found one, and 0 after a line that starts with `passed:`. A call that fails
ends the run with a traceback, which says nothing of the rules.

What it reads is its environment: `QUI_URL`, `ACCOUNT` and `ACCOUNT_PASSWORD`,
`SERVER_NAME` and `SERVER_URL`, which qui was given the server under, and
`RULES`, the directory that holds each rule as the request that made it.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

__all__ = ('differences', 'main')

#: The bound on each call, in seconds.
_CALL_TIMEOUT = 30

#: What qui says of a rule beside what it was given.
_ADDED = ('id', 'instanceId', 'sortOrder', 'createdAt', 'updatedAt')


def differences(
    server: Mapping[str, Any],
    rules: Sequence[Mapping[str, Any]],
    *,
    servers: Sequence[Mapping[str, Any]],
    running: Sequence[Mapping[str, Any]],
    everywhere: Sequence[Mapping[str, Any]],
) -> list[str]:
    """Each way in which what qui runs is not `rules` on the one `server`, a sentence each.

    `servers` are qui's servers, `running` the rules of the first of them, and
    `everywhere` the rules qui runs on each, as its API answers them.
    """
    found: list[str] = []
    held = [{field: it.get(field) for field in server} for it in servers]
    if held != [server]:
        found.append(f'qui has the servers {held}, and was given {[server]}')
    bare = [{field: value for field, value in rule.items() if field not in _ADDED} for rule in running]
    found += [f'this rule does not run as it was given: {rule["name"]}' for rule in rules if rule not in bare]
    found += [
        f'this rule was not given: {json.dumps(rule, ensure_ascii=False)}'
        for rule in [*bare, *everywhere]
        if rule not in rules
    ]
    return found


class _Session:
    """qui's API, as whoever signed in last."""

    def __init__(self, url: str) -> None:
        self.url = url
        self.cookie = ''

    def ask(self, path: str, body: Mapping[str, Any] | None = None) -> Any:
        """The answer to a `GET`, or, with a `body`, to a `POST`.

        qui marks its session's cookie as one for HTTPS alone, which is how a
        browser reaches it, and a run asks its Service in the clear. So the
        cookie is sent back by hand, and not by the library's jar, which
        would keep it.
        """
        request = urllib.request.Request(
            f'{self.url}{path}',
            data=None if body is None else json.dumps(body).encode(),
            headers={'Content-Type': 'application/json', 'X-Requested-With': 'compare-rules', 'Cookie': self.cookie},
        )
        with urllib.request.urlopen(request, timeout=_CALL_TIMEOUT) as answer:
            if given := answer.headers['Set-Cookie']:
                self.cookie, _, _ = given.partition(';')
            return json.load(answer)


def main() -> int:
    env = os.environ
    rules = [json.loads(path.read_text(encoding='utf-8')) for path in sorted(Path(env['RULES']).glob('rule-*.json'))]
    if not rules:
        raise ValueError(f'{env["RULES"]} holds no rule to compare with')
    qui = _Session(env['QUI_URL'])
    print(f'signing in to {qui.url} and reading its rules', flush=True)
    _ = qui.ask('/api/auth/login', {'username': env['ACCOUNT'], 'password': env['ACCOUNT_PASSWORD']})
    try:
        servers = qui.ask('/api/instances')
        found = differences(
            {
                'name': env['SERVER_NAME'],
                'host': env['SERVER_URL'],
                'hasLocalFilesystemAccess': True,
                'isActive': True,
            },
            rules,
            servers=servers,
            running=qui.ask(f'/api/instances/{servers[0]["id"]}/automations') if servers else [],
            everywhere=qui.ask('/api/automations/global'),
        )
    finally:
        _ = qui.ask('/api/auth/logout', {})
    for sentence in found:
        print(f'FAIL: {sentence}', file=sys.stderr, flush=True)
    if not found:
        print(f'passed: qui runs the {len(rules)} rules it was given')
    return 1 if found else 0


if __name__ == '__main__':
    sys.exit(main())
