"""`alert`: post one alert to the ops repository's dispatch intake (cluster/architecture.md §4.3).

    python3 -I -S src/kluster/scripts/alert.py

The alert producer's one step, `alert.yml`'s, run from the root of a checkout.
It posts one `repository_dispatch` into `conventions.forge.OPS` whose event
type is `conventions.alert.EVENT` and whose client payload carries every one
of `conventions.alert.FIELDS`, through `gh api` and the token in `GH_TOKEN`.

What the caller decides arrives in the environment, one variable per field it
passes, named for the field upper-cased (`TIER`, `SUMMARY`, ...); an empty
`KEY` is the source. What the run already knows is read from the variables
GitHub sets on every step. The source is `<repository>/<workflow>`, the
workflow being its file's name without the suffix, read off
`GITHUB_WORKFLOW_REF`: inside a called workflow GitHub's context is the
caller's, so that names the workflow that raised the alert. A reference that
does not take the form `<owner>/<repository>/<path>@<ref>` is refused by name
before anything is posted.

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
from pathlib import Path, PurePosixPath

if not __package__:
    # Run by path, as the producer runs it: the checkout's `src/` is not on
    # the path of an interpreter with no environment of this project's.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from kluster import conventions
from kluster.lib import Refused

#: Posts a request body to a GitHub API endpoint and returns the exit code.
Post = Callable[[str, bytes], int]


def gh_post(endpoint: str, body: bytes) -> int:
    """`gh api --method POST <endpoint>`, the body on its standard input; `gh` prints its own failure."""
    return subprocess.run(
        ['gh', 'api', '--method', 'POST', endpoint, '--input', '-'], input=body, check=False
    ).returncode


def source(workflow_ref: str) -> str:
    """`<repository>/<workflow>` from a `GITHUB_WORKFLOW_REF`, refused for one of another form."""
    path, at, ref = workflow_ref.partition('@')
    match path.split('/', 2):
        case [owner, repository, file] if at and ref and owner and repository and file:
            return f'{repository}/{PurePosixPath(file).stem}'
        case _:
            raise Refused(f'GITHUB_WORKFLOW_REF {workflow_ref!r} is not of the form <owner>/<repository>/<path>@<ref>')


def fields(environ: Mapping[str, str]) -> dict[str, str]:
    """Every field of the client payload, in `conventions.alert.FIELDS` order, from the run's environment."""
    computed = {
        'source': source(environ.get('GITHUB_WORKFLOW_REF', '')),
        'run': f'{environ["GITHUB_SERVER_URL"]}/{environ["GITHUB_REPOSITORY"]}/actions/runs/{environ["GITHUB_RUN_ID"]}',
    }
    passed = {field: environ.get(field.upper(), '') for field in conventions.alert.FIELDS if field not in computed}
    passed['key'] = passed['key'] or computed['source']
    found = computed | passed
    return {field: found[field] for field in conventions.alert.FIELDS}


def main(environ: Mapping[str, str] = os.environ, post: Post = gh_post) -> int:
    try:
        alert = fields(environ)
    except Refused as refused:
        print(f'::error::{refused}', flush=True)
        return 1
    target = conventions.forge.OPS.full_name
    print(f'Posting the {alert["tier"]} alert from {alert["source"]} to {target}: {alert["summary"]}', flush=True)
    body = json.dumps({'event_type': conventions.alert.EVENT, 'client_payload': alert})
    code = post(f'repos/{target}/dispatches', body.encode())
    if code == 0:
        print("Posted; the ops repository's dispatch handler delivers it from here.", flush=True)
    return code


if __name__ == '__main__':
    sys.exit(main())
