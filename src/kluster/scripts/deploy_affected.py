"""`deploy-affected`: which deployed stacks a push to `main` affects (framework/ci.md §3).

    python3 -I -S src/kluster/scripts/deploy_affected.py

`deploy.yml`'s `detect` step. For each deployed stack (`physical`, `dns`,
`k8s-base`, `apps`), it writes `<stack>=true` or `<stack>=false` to the file
`GITHUB_OUTPUT` names and prints a concise summary of the classification to
standard output.

**Paths decide only where the last successful deploy is the commit the push
started from**, `github.event.before`. In every other case each deployed stack
is selected: a run between the two may have applied some of its stacks before it
failed, and no difference between two commits shows that. Where the push reverts
the commit whose run failed, the difference from the last deploy is empty, and
the stacks still hold what that run wrote. With nothing between them, the push's
own changes are all that an apply can find, so a push that changes no file
selects no stack.

GitHub's REST API answers in two requests, one for the last successful
`deploy.yml` run and one for the paths the push changes, so the job checks out
no history.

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

The API is reached over `urllib.request` through an injectable `HttpGet`, so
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
        'gate_run.py',
        'ltex_config.py',
        'appliance_image.py',
        'images.py',
        'alert.py',
        'noop_automerge.py',
        'interpreter.py',
        'manual_run.py',
    }
)

GITHUB_API_URL = 'https://api.github.com'
#: The workflow and the branch whose last successful run is what is deployed.
DEPLOY_WORKFLOW = 'deploy.yml'
DEPLOY_BRANCH = 'main'
API_TIMEOUT_SECONDS = 15

#: How many files a comparison lists at most, on its first page alone and with
#: nothing said of the rest ("Compare two commits", GitHub's REST API). A list
#: this long may be cut, so it is read as one that is.
COMPARE_FILES_LIMIT = 300


#: Performs an HTTP GET returning `(status_code, response_body)`; may raise `OSError` or `HTTPException`.
HttpGet = Callable[[str, Mapping[str, str]], tuple[int, str]]


def http_get(url: str, headers: Mapping[str, str]) -> tuple[int, str]:
    """Perform an HTTP GET against `url` under `API_TIMEOUT_SECONDS`."""
    request = urllib.request.Request(url, headers=dict(headers))
    try:
        with urllib.request.urlopen(request, timeout=API_TIMEOUT_SECONDS) as response:
            status = int(response.status)
            body = cast('bytes', response.read()).decode('utf-8', errors='replace')
            return status, body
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


def _api_object(path: str, token: str, fetcher: HttpGet) -> dict[str, object]:
    """The JSON object GitHub's REST API answers a GET of `path` with; raises the fallback on any other answer."""
    headers: dict[str, str] = {
        'Accept': 'application/vnd.github+json',
        'User-Agent': 'kluster-deploy-affected',
        'X-GitHub-Api-Version': '2022-11-28',
    }
    if token:
        headers['Authorization'] = f'Bearer {token}'
    try:
        status, body = fetcher(f'{GITHUB_API_URL}/{path}', headers)
    except (OSError, http.client.HTTPException) as error:
        raise _ConservativeFallback(f'GET {path} failed: {error}') from error
    if status != 200:
        raise _ConservativeFallback(f'GET {path} returned HTTP {status}')
    try:
        payload: object = json.loads(body)
    except json.JSONDecodeError as error:
        raise _ConservativeFallback(f'GET {path} returned invalid JSON: {error}') from error
    if not isinstance(payload, dict):
        raise _ConservativeFallback(f'GET {path} returned no JSON object')
    return cast('dict[str, object]', payload)


def _require_deployed(repository: str, commit: str, token: str, fetcher: HttpGet) -> None:
    """Raise the fallback unless the latest successful `deploy.yml` run on `main` is one of `commit`."""
    payload = _api_object(
        f'repos/{repository}/actions/workflows/{DEPLOY_WORKFLOW}/runs?branch={DEPLOY_BRANCH}&status=success&per_page=1',
        token,
        fetcher,
    )
    runs = payload.get('workflow_runs')
    last = cast('list[object]', runs)[0] if isinstance(runs, list) and runs else None
    deployed = cast('dict[str, object]', last).get('head_sha') if isinstance(last, dict) else None
    if deployed != commit:
        raise _ConservativeFallback(f'the push started from {commit!r}, and the last successful deploy is {deployed!r}')


def _changed_paths(repository: str, base: str, head: str, token: str, fetcher: HttpGet) -> list[str]:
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
        if not isinstance(entry, dict):
            raise _ConservativeFallback('the comparison lists a file that is not an object')
        changed = cast('dict[str, object]', entry)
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
    base: str,
    head: str,
    repository: str,
    token: str = '',
    fetcher: HttpGet = http_get,
) -> Detection:
    """The deployed stacks that the push of `repository`'s `main` from `base` to `head` affects."""
    try:
        if event_name != 'push':
            raise _ConservativeFallback(f'event {event_name!r} is no push')
        _require_deployed(repository, base, token, fetcher)
        affected: set[str] = set()
        reasons: list[str] = [f'the push {base[:12]}..{head[:12]}, from the last successful deploy']
        for path in _changed_paths(repository, base, head, token, fetcher):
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
    parser.add_argument('--base', default=environ.get('BASE_SHA', ''), help='SHA of the commit the push started from')
    parser.add_argument('--head', default=environ.get('HEAD_SHA', ''), help='Head commit SHA')
    parser.add_argument('--repository', default=environ.get('GITHUB_REPOSITORY', ''), help='GitHub owner/repo')
    return parser.parse_args(list(argv))


def main(
    argv: Sequence[str] | None = None,
    environ: Mapping[str, str] = os.environ,
    fetcher: HttpGet = http_get,
) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv, environ)
    result = detect_affected(
        event_name=cast('str', args.event),
        base=cast('str', args.base),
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
