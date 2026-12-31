"""`deploy-affected`: which deployed stacks a push to `main` affects (framework/ci.md §3).

    python3 -I -S src/kluster/scripts/deploy_affected.py

`deploy.yml`'s `detect` step. For each deployed stack (`physical`, `dns`,
`k8s-base`, `apps`), it writes `<stack>=true` or `<stack>=false` to the file
`GITHUB_OUTPUT` names and prints a concise summary of the classification to
standard output.

**The paths that changed since the live commit decide, where there is one**, a
commit that every stack holds. GitHub records it: a job that takes an
Environment leaves a deployment with its commit, ahead of its first step. Each
job of the chain that applies takes one, and the last job of a chain that has
applied everything it selected takes `conventions.forge.DEPLOYED`. So where the
newest deployment is of that one, its commit is live, and nothing has been
applied since. Where it is of another, an apply has begun that no whole chain
has ended, and every deployed stack is selected.

GitHub's API answers in two requests, one for the newest deployment and one for
the paths that changed since its commit, so the job checks out no history.

Classification is a fail-closed leaf-node path allowlist backed by structural
boundaries (`import-linter` Contracts 7 and 8 in `pyproject.toml` and
stack-scoped loading in `kluster.lib.versions`):

-   Inert paths (docs, tests, operator stacks, workstation/non-deploy scripts)
    affect no deployed stack.
-   `apps` leaf paths (`versions/apps.yaml`, `Pulumi.apps.yaml`,
    `src/kluster/stacks/apps.py`, and subdirectories under
    `src/kluster/components/apps/`) affect only `apps`.
-   Everything else — top-level files under `src/kluster/components/apps/`,
    other `versions/*.yaml` files, `Pulumi.yaml`, shared code, and unknown
    paths — affects every deployed stack.

**Every answer that is not a whole list of paths over an ancestor range selects
every deployed stack** as well: an event other than a push, a request that fails
or an answer of another shape, a comparison whose status is not `ahead`, and one
at the length where the API cuts its list (`COMPARE_FILES_LIMIT`).

The API is reached over `urllib.request` through an injectable `HttpRequest`, so
tests can stand in for it. The `detect` job carries no project virtualenv, so
this module runs by path under the runner's `python3 -I -S`, puts the
checkout's `src/` on `sys.path` itself when `not __package__`, and imports only
the standard library and `kluster.conventions`.
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import sys
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

if not __package__:
    # Run by path, as the job runs it: the checkout's `src/` is not on the path
    # of an interpreter with no environment of this project's.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from kluster import conventions

#: Deployed stacks in deploy-chain order.
DEPLOYED_STACKS: tuple[str, ...] = (
    conventions.STACK_NAMES.physical,
    conventions.STACK_NAMES.dns,
    conventions.STACK_NAMES.k8s_base,
    conventions.STACK_NAMES.apps,
)

#: All deployed stacks as a frozen set, used for conservative fallbacks.
ALL_STACKS: frozenset[str] = frozenset(DEPLOYED_STACKS)

#: The leaf stack whose exclusive paths can deploy without running earlier stacks.
APPS_STACK = conventions.STACK_NAMES.apps
APPS_ONLY: frozenset[str] = frozenset({APPS_STACK})

#: Exact paths belonging exclusively to the `apps` leaf stack.
APPS_LEAF_FILES: frozenset[str] = frozenset(
    {
        'versions/apps.yaml',
        f'Pulumi.{APPS_STACK}.yaml',
        'src/kluster/stacks/apps.py',
    }
)

#: Prefix under which subdirectories are application subpackages owned solely
#: by `apps` (enforced by `import-linter` Contract 7 in `pyproject.toml`).
#: Top-level modules directly under this prefix (such as `storage.py`) are
#: shared with `k8s-base` and therefore fall back to all deployed stacks.
APPS_COMPONENTS_PREFIX = 'src/kluster/components/apps/'

#: Exact repository-relative paths that affect no deployed stack.
INERT_FILES: frozenset[str] = frozenset({'.gitignore', 'renovate.json5', 'justfile'})

#: Per-stack Pulumi config files for operator stacks, which `deploy.yml` never applies.
OPERATOR_STACK_FILES: frozenset[str] = frozenset(f'Pulumi.{stack}.yaml' for stack in conventions.OPERATOR_STACKS)

#: Stack entrypoint modules for operator stacks, which `deploy.yml` never applies.
OPERATOR_STACK_SOURCES: frozenset[str] = frozenset(
    f'src/kluster/stacks/{stack.replace("-", "_")}.py' for stack in conventions.OPERATOR_STACKS
)

#: Top-level directory prefixes that affect no deployed stack.
INERT_PREFIXES: tuple[str, ...] = (
    'docs/',
    '.vscode/',
    'checkpoints/',
    'tests/',
    'docker/',
    'escrow/',
    'bin/',
    '.claude/',
)

#: Top-level entries under `src/kluster/scripts/` that are workstation- or
#: non-deploy-CI-only. `import-linter` Contract 8 in `pyproject.toml` forbids
#: every deploy script from importing any of these modules, and a test holds
#: this set equal to that contract's `forbidden_modules`.
INERT_SCRIPTS: frozenset[str] = frozenset(
    {
        'dispatch',
        'drill',
        'perf',
        'update_crds',
        'make_again',
        'operator_stack',
        'etcd_snapshot',
        'backup_bucket',
        'ci_stack.py',
        'prose.py',
        'typecheck.py',
        'room.py',
        'ltex_config.py',
        'images.py',
        'alert.py',
        'noop_automerge.py',
        'interpreter.py',
        'manual_run.py',
    }
)

GITHUB_API_URL = 'https://api.github.com'
API_TIMEOUT_SECONDS = 15

#: How many files a comparison lists at most, on its first page alone and with
#: nothing said of the rest ("Compare two commits", GitHub's REST API). A list
#: this long may be cut, so it is read as one that is.
COMPARE_FILES_LIMIT = 300


#: Asks for the newest deployment. GraphQL takes the order as an argument, where
#: the listing of the REST API documents none.
NEWEST_DEPLOYMENT = """
query($owner: String!, $name: String!) {
  repository(owner: $owner, name: $name) {
    deployments(first: 1, orderBy: {field: CREATED_AT, direction: DESC}) { nodes { environment commitOid } }
  }
}
"""


#: Performs an HTTP request, a POST of the body where one is given and else a GET, returning
#: `(status_code, response_body)`; may raise `OSError` or `HTTPException`.
HttpRequest = Callable[[str, Mapping[str, str], bytes | None], tuple[int, str]]


def http_request(url: str, headers: Mapping[str, str], body: bytes | None) -> tuple[int, str]:
    """Perform an HTTP request against `url` under `API_TIMEOUT_SECONDS`."""
    request = urllib.request.Request(url, data=body, headers=dict(headers))
    try:
        with urllib.request.urlopen(request, timeout=API_TIMEOUT_SECONDS) as response:
            status = int(response.status)
            return status, cast('bytes', response.read()).decode('utf-8', errors='replace')
    except urllib.error.HTTPError as error:
        return int(error.code), ''


@dataclass(frozen=True)
class Detection:
    """Affected deployed stacks and the human-readable reasons behind the verdict."""

    stacks: frozenset[str]
    reasons: tuple[str, ...]
    fallback: bool = False


class _ConservativeFallback(Exception):
    """Raised internally when classification must fall back to all deployed stacks."""


def _is_inert_path(path: str) -> bool:
    if path in INERT_FILES or path in OPERATOR_STACK_FILES or path in OPERATOR_STACK_SOURCES:
        return True
    if path.endswith('.md'):
        return True
    if '/' not in path and path.startswith('LICENSE'):
        return True
    if any(path.startswith(prefix) for prefix in INERT_PREFIXES):
        return True
    if path.startswith('src/kluster/scripts/'):
        rest = path.removeprefix('src/kluster/scripts/')
        head = rest.split('/', 1)[0]
        return head in INERT_SCRIPTS and ('/' not in rest or not head.endswith('.py'))
    return False


def _is_apps_leaf_path(path: str) -> bool:
    if path in APPS_LEAF_FILES:
        return True
    if path.startswith(APPS_COMPONENTS_PREFIX):
        return '/' in path.removeprefix(APPS_COMPONENTS_PREFIX)
    return False


def _api_object(path: str, token: str, fetcher: HttpRequest, asked: object = None) -> dict[str, object]:
    """The JSON object GitHub's API answers for `path`, `asked` posted to it if given; raises the fallback on any other."""
    headers: dict[str, str] = {
        'Accept': 'application/vnd.github+json',
        'User-Agent': 'kluster-deploy-affected',
        'X-GitHub-Api-Version': '2022-11-28',
    }
    if token:
        headers['Authorization'] = f'Bearer {token}'
    try:
        status, body = fetcher(
            f'{GITHUB_API_URL}/{path}', headers, None if asked is None else json.dumps(asked).encode()
        )
    except (OSError, http.client.HTTPException) as error:
        raise _ConservativeFallback(f'{path} failed: {error}') from error
    if status != 200:
        raise _ConservativeFallback(f'{path} returned HTTP {status}')
    try:
        return _fields(json.loads(body))
    except json.JSONDecodeError as error:
        raise _ConservativeFallback(f'{path} returned invalid JSON: {error}') from error


def _fields(value: object) -> dict[str, object]:
    """The fields of a JSON object, and none for any other value."""
    return cast('dict[str, object]', value) if isinstance(value, dict) else {}


def _live_commit(repository: str, token: str, fetcher: HttpRequest) -> str:
    """The commit that every stack holds; raises the fallback where the newest deployment is not of a whole chain."""
    owner, _, name = repository.partition('/')
    asked = {'query': NEWEST_DEPLOYMENT, 'variables': {'owner': owner, 'name': name}}
    answer = _api_object('graphql', token, fetcher, asked)
    # GraphQL answers a refusal with HTTP 200.
    if answer.get('errors'):
        raise _ConservativeFallback(f'the newest deployment was not answered: {answer["errors"]}')
    listed = _fields(_fields(_fields(answer.get('data')).get('repository')).get('deployments')).get('nodes')
    newest = _fields(cast('list[object]', listed)[0]) if isinstance(listed, list) and listed else {}
    environment, commit = newest.get('environment'), newest.get('commitOid')
    if environment != conventions.forge.DEPLOYED.name or not isinstance(commit, str):
        raise _ConservativeFallback(f'the newest deployment is {environment!r} at {commit!r}, not of a whole chain')
    return commit


def _changed_paths(repository: str, base: str, head: str, token: str, fetcher: HttpRequest) -> list[str]:
    """Every path that differs between `base` and its descendant `head`, a renamed file under both its names."""
    # `per_page` bounds the commits, which nothing here reads: the files come
    # whole with the first page whatever it is, and with no other page.
    payload = _api_object(f'repos/{repository}/compare/{base}...{head}?per_page=1', token, fetcher)
    status = payload.get('status')
    if status != 'ahead':
        raise _ConservativeFallback(f'the comparison of {base[:12]} with {head[:12]} is {status!r}, not ahead')
    files = payload.get('files')
    if not isinstance(files, list):
        raise _ConservativeFallback('the comparison lists no files')
    entries = cast('list[object]', files)
    if len(entries) >= COMPARE_FILES_LIMIT:
        raise _ConservativeFallback(f'the comparison lists {len(entries)} files, where the API cuts its list')
    paths: list[str] = []
    for entry in entries:
        changed = _fields(entry)
        names = [changed.get('filename')]
        if changed.get('status') == 'renamed' or 'previous_filename' in changed:
            names.append(changed.get('previous_filename'))
        for name in names:
            if not isinstance(name, str) or not name:
                raise _ConservativeFallback('the comparison lists a file without its name')
            paths.append(name)
    return paths


def detect_affected(
    *,
    event_name: str,
    head: str,
    repository: str,
    token: str = '',
    fetcher: HttpRequest = http_request,
) -> Detection:
    """The deployed stacks that `head`, pushed to `repository`'s `main`, changes from what is live."""
    try:
        if event_name != 'push':
            raise _ConservativeFallback(f'event {event_name!r} is no push')
        live = _live_commit(repository, token, fetcher)
        affected: set[str] = set()
        reasons: list[str] = [f'changes since the live commit, {live[:12]}..{head[:12]}']
        for path in _changed_paths(repository, live, head, token, fetcher):
            if _is_inert_path(path):
                reasons.append(f'{path} -> inert')
                continue
            if _is_apps_leaf_path(path):
                affected.update(APPS_ONLY)
                reasons.append(f'{path} -> {APPS_STACK}')
                continue
            raise _ConservativeFallback(f'shared or non-leaf path {path!r}')
    except _ConservativeFallback as fallback:
        return Detection(ALL_STACKS, (f'conservative fallback: {fallback}',), fallback=True)

    return Detection(frozenset(affected), tuple(reasons))


def _parse_args(argv: Sequence[str], environ: Mapping[str, str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description='Detect the deployed Pulumi stacks a push to main affects.')
    parser.add_argument('--event', default=environ.get('EVENT_NAME', ''), help='GitHub event name')
    parser.add_argument('--head', default=environ.get('HEAD_SHA', ''), help='Head commit SHA')
    parser.add_argument('--repository', default=environ.get('GITHUB_REPOSITORY', ''), help='GitHub owner/repo')
    return parser.parse_args(list(argv))


def main(
    argv: Sequence[str] | None = None,
    environ: Mapping[str, str] = os.environ,
    fetcher: HttpRequest = http_request,
) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv, environ)
    result = detect_affected(
        event_name=cast('str', args.event),
        head=cast('str', args.head),
        repository=cast('str', args.repository),
        token=environ.get('GITHUB_TOKEN', ''),
        fetcher=fetcher,
    )

    affected_list = [stack for stack in DEPLOYED_STACKS if stack in result.stacks]
    summary = ', '.join(affected_list) if affected_list else 'none'
    print(f'Affected stacks: {summary}', flush=True)
    for reason in result.reasons:
        print(f'  - {reason}', flush=True)

    output_path = environ.get('GITHUB_OUTPUT', '')
    if output_path:
        with Path(output_path).open('a', encoding='utf-8') as sink:
            for stack in DEPLOYED_STACKS:
                value = 'true' if stack in result.stacks else 'false'
                _ = sink.write(f'{stack}={value}\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
