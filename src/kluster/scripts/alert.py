"""`alert`: write one alert to its issue in the ops repository (cluster/architecture.md §4.3).

    python3 -I -S src/kluster/scripts/alert.py

The alert producer's one step, `alert.yml`'s, run from the root of a checkout.
An alert is one issue in `conventions.forge.OPS` per `key`: the step lists
that repository's open issues labeled `conventions.forge.ALERT` and takes the
newest whose body holds the key's marker line (`marker`) as the alert's
issue. With none, it opens one, labeled and carrying the marker; with one, it
comments on it. A closed issue is never reopened, so the first alert of a key
after its issue was closed opens a fresh one. Every call goes through
`gh api` and the token in `GH_TOKEN`, and a failed one fails the step.

A workflow's alert is `routine` (cluster/architecture.md §4.3): any other tier
is refused by name before anything is read, as is a key that cannot stand in
the marker's HTML comment.

What the caller decides arrives in the environment, one variable per field it
passes, named for the field upper-cased (`TIER`, `SUMMARY`, ...); an empty
`KEY` is the source. What the run already knows is read from the variables
GitHub sets on every step. The source is `<repository>/<workflow>`, the
workflow being its file's name without the suffix, read off
`GITHUB_WORKFLOW_REF`: inside a called workflow GitHub's context is the
caller's, so that names the workflow that raised the alert. A reference that
does not take the form `<owner>/<repository>/<path>@<ref>` is refused by name
before anything is read.

The producer's job has no environment of this project's, so this is run by
path under the runner's `python3 -I -S`. Run that way it puts the checkout's
`src/` on `sys.path` itself and needs nothing past the standard library,
`kluster.conventions` and `kluster.lib`.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import cast
from urllib.parse import urlencode

if not __package__:
    # Run by path, as the producer runs it: the checkout's `src/` is not on
    # the path of an interpreter with no environment of this project's.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from kluster import conventions
from kluster.lib import Refused

#: Calls the GitHub API with a method, an endpoint and a JSON request body,
#: or `None` for a read, which takes every page; returns the response body.
#: A failed call raises `Refused`.
Api = Callable[[str, str, bytes | None], str]

#: The one tier the producer writes: a workflow's alert is `routine`
#: (cluster/architecture.md §4.3), and any other is refused.
TIER = conventions.alert.Tier.ROUTINE


@dataclass(frozen=True)
class Issue:
    """An open alert issue, as far as finding an alert's issue needs it."""

    number: int
    body: str


def gh_api(method: str, endpoint: str, body: bytes | None) -> str:
    """`gh api --method <method> <endpoint>`: a read takes every page as one array of pages, a write its body on standard input.

    `gh` prints its own failure, so the refusal names the call alone.
    """
    paging = ['--paginate', '--slurp'] if body is None else ['--input', '-']
    done = subprocess.run(
        ['gh', 'api', '--method', method, endpoint, *paging],
        input=body,
        stdout=subprocess.PIPE,
        check=False,
    )
    if done.returncode != 0:
        raise Refused(f'gh api --method {method} {endpoint} exited {done.returncode}')
    return done.stdout.decode()


def source(workflow_ref: str) -> str:
    """`<repository>/<workflow>` from a `GITHUB_WORKFLOW_REF`, refused for one of another form."""
    path, at, ref = workflow_ref.partition('@')
    match path.split('/', 2):
        case [owner, repository, file] if at and ref and owner and repository and file:
            return f'{repository}/{PurePosixPath(file).stem}'
        case _:
            raise Refused(f'GITHUB_WORKFLOW_REF {workflow_ref!r} is not of the form <owner>/<repository>/<path>@<ref>')


def fields(environ: Mapping[str, str]) -> dict[str, str]:
    """Every field of the alert, in `conventions.alert.FIELDS` order, from the run's environment."""
    computed = {
        'source': source(environ.get('GITHUB_WORKFLOW_REF', '')),
        'run': f'{environ["GITHUB_SERVER_URL"]}/{environ["GITHUB_REPOSITORY"]}/actions/runs/{environ["GITHUB_RUN_ID"]}',
    }
    passed = {field: environ.get(field.upper(), '') for field in conventions.alert.FIELDS if field not in computed}
    passed['key'] = passed['key'] or computed['source']
    found = computed | passed
    return {field: found[field] for field in conventions.alert.FIELDS}


def marker(key: str) -> str:
    """The line an alert issue's body holds to name its key: an HTML comment, which no rendered page shows.

    Refused for a key that would end the comment early, or that `str.splitlines`
    breaks into more than one line, since the line is found again by splitting
    the body.
    """
    if '-->' in key or key.splitlines() != [key]:
        raise Refused(f'the key {key!r} cannot stand in an HTML comment on a line of its own')
    return f'<!-- alert-key: {key} -->'


def open_issues(api: Api) -> list[Issue]:
    """The ops repository's open issues labeled for alerts, every page of them, pull requests left out."""
    query = urlencode({'state': 'open', 'labels': conventions.forge.ALERT.name, 'per_page': 100})
    pages = cast(
        'list[list[dict[str, object]]]',
        json.loads(api('GET', f'repos/{conventions.forge.OPS.full_name}/issues?{query}', None)),
    )
    return [
        Issue(number=int(cast('int', item['number'])), body=str(item.get('body') or ''))
        for page in pages
        for item in page
        if 'pull_request' not in item
    ]


def issue_for(key: str, issues: list[Issue]) -> Issue | None:
    """The newest of `issues` whose body holds the key's marker line, or `None`."""
    line = marker(key)
    holding = [issue for issue in issues if line in issue.body.splitlines()]
    return max(holding, key=lambda issue: issue.number, default=None)


def _paragraphs(*paragraphs: str) -> str:
    return '\n\n'.join(paragraph for paragraph in paragraphs if paragraph) + '\n'


def write(alert: Mapping[str, str], api: Api) -> str:
    """Open the alert's issue, or comment on the one already open; returns what was written, for the log."""
    target = conventions.forge.OPS.full_name
    raised = f'Raised by `{alert["source"]}` in {alert["run"]}.'
    print(f'Looking for the open issue of the alert keyed {alert["key"]} in {target}', flush=True)
    found = issue_for(alert['key'], open_issues(api))
    if found is not None:
        body = _paragraphs(raised, alert['details'])
        _ = api('POST', f'repos/{target}/issues/{found.number}/comments', json.dumps({'body': body}).encode())
        return f'commented on {target}#{found.number}'
    issue = {
        'title': f'{alert["key"]}: {alert["summary"]}',
        'body': _paragraphs(
            alert['summary'], f'Playbook: `{alert["playbook"]}`.', raised, alert['details'], marker(alert['key'])
        ),
        'labels': [conventions.forge.ALERT.name],
    }
    opened = cast('dict[str, object]', json.loads(api('POST', f'repos/{target}/issues', json.dumps(issue).encode())))
    return f'opened {target}#{opened["number"]}'


def main(environ: Mapping[str, str] = os.environ, api: Api = gh_api) -> int:
    try:
        alert = fields(environ)
        if alert['tier'] != TIER:
            raise Refused(f'tier {alert["tier"]!r}: an alert a workflow raises is {TIER.value!r}')
        _ = marker(alert['key'])
        print(f'Writing the alert from {alert["source"]}: {alert["summary"]}', flush=True)
        done = write(alert, api)
    except Refused as refused:
        print(f'::error::{refused}', flush=True)
        return 1
    print(f'Done: {done}.', flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
