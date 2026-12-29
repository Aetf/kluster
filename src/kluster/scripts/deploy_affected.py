"""`deploy-affected`: which deployed stacks a push to `main` affects (framework/ci.md §3).

    python3 -I -S src/kluster/scripts/deploy_affected.py

`deploy.yml`'s `detect` step, run from the root of a checkout. For each
deployed stack (`physical`, `dns`, `k8s-base`, `apps`), it writes
`<stack>=true` or `<stack>=false` to the file `GITHUB_OUTPUT` names and prints
a concise summary of the classification to standard output.

Classification is a fail-closed leaf-node path allowlist backed by structural
boundaries (`import-linter` Contracts 7 and 8 in `pyproject.toml` and
stack-scoped loading in `kluster.lib.versions`):

-   Inert paths (docs, tests, operator stacks, workstation/non-deploy scripts)
    affect no deployed stack.
-   `apps` leaf paths (`versions/apps.yaml`, `Pulumi.apps.yaml`,
    `src/kluster/stacks/apps.py`, and subdirectories under
    `src/kluster/components/apps/`) affect only `apps`.
-   Everything else — including `workflow_dispatch`, an empty or all-zero base
    revision, a failed Actions API or `git` call, a non-ancestor last-deployed
    commit, top-level files under `src/kluster/components/apps/`, other
    `versions/*.yaml` files, `Pulumi.yaml`, shared code, and unknown paths —
    falls back conservatively to all deployed stacks.

When `GITHUB_REPOSITORY` is set on a `push` event, the script queries GitHub's
Actions API (over `urllib.request`, with no external `gh` dependency) for the
last successful `deploy.yml` run on `main` and widens the diff base to that
commit whenever it precedes `BASE_SHA`, ensuring commits from cancelled pending
runs or failed deploys are never skipped.

Everything external (`git` and the Actions API GET) goes through injectable
callables (`Runner` and `HttpGet`) so tests can stand in for them. The `detect`
job carries no project virtualenv, so this module runs by path under the
runner's `python3 -I -S`, puts the checkout's `src/` on `sys.path` itself when
`not __package__`, and imports only the standard library and
`kluster.conventions`.
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple, cast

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

#: GitHub REST API coordinates for looking up the last successful deploy on `main`.
GITHUB_API_URL = 'https://api.github.com'
DEPLOY_WORKFLOW = 'deploy.yml'
DEPLOY_BRANCH = 'main'
API_TIMEOUT_SECONDS = 15


class Ran(NamedTuple):
    """A finished command: its exit code and what it printed on each stream."""

    returncode: int
    stdout: str
    stderr: str


#: Runs a command with text on standard input and returns its exit and streams;
#: never raises for a non-zero exit code.
Runner = Callable[[Sequence[str], str], Ran]

#: Performs an HTTP GET returning `(status_code, response_body)`; may raise `OSError` or `HTTPException`.
HttpGet = Callable[[str, Mapping[str, str]], tuple[int, str]]


def run(command: Sequence[str], stdin: str) -> Ran:
    """Run `command` with `stdin` on standard input and capture text output."""
    try:
        done = subprocess.run(command, input=stdin, capture_output=True, text=True, check=False)
    except OSError as error:
        return Ran(127, '', str(error))
    return Ran(done.returncode, done.stdout, done.stderr)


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


def _parse_git_diff_z(output: str) -> list[str]:
    """Parse `git diff --name-status -z` output, returning both old and new paths for renames/copies."""
    if not output:
        return []
    tokens = output.split('\0')
    if tokens and tokens[-1] == '':
        tokens.pop()
    paths: list[str] = []
    index = 0
    while index < len(tokens):
        status = tokens[index]
        index += 1
        if not status:
            raise _ConservativeFallback('malformed empty status in git diff --name-status -z')
        code = status[0]
        if code in {'R', 'C'}:
            if index + 1 >= len(tokens):
                raise _ConservativeFallback(f'truncated rename/copy entry for status {status!r}')
            paths.append(tokens[index].removeprefix('./'))
            paths.append(tokens[index + 1].removeprefix('./'))
            index += 2
        else:
            if index >= len(tokens):
                raise _ConservativeFallback(f'truncated path entry for status {status!r}')
            paths.append(tokens[index].removeprefix('./'))
            index += 1
    return paths


def _last_successful_deploy_sha(repository: str, token: str, fetcher: HttpGet) -> str:
    """Head SHA of the latest successful `deploy.yml` run on `main` via GitHub's REST API."""
    url = (
        f'{GITHUB_API_URL}/repos/{repository}/actions/workflows/{DEPLOY_WORKFLOW}/runs'
        f'?branch={DEPLOY_BRANCH}&status=success&per_page=1'
    )
    headers: dict[str, str] = {
        'Accept': 'application/vnd.github+json',
        'User-Agent': 'kluster-deploy-affected',
        'X-GitHub-Api-Version': '2022-11-28',
    }
    if token:
        headers['Authorization'] = f'Bearer {token}'
    try:
        status, body = fetcher(url, headers)
    except (OSError, http.client.HTTPException) as error:
        raise _ConservativeFallback(f'Actions API request failed: {error}') from error
    if status != 200:
        raise _ConservativeFallback(f'Actions API returned HTTP {status}')
    try:
        payload: object = json.loads(body)
    except json.JSONDecodeError as error:
        raise _ConservativeFallback(f'Actions API returned invalid JSON: {error}') from error
    if not isinstance(payload, dict):
        raise _ConservativeFallback('Actions API payload is not an object')
    runs = cast('dict[str, object]', payload).get('workflow_runs')
    if not isinstance(runs, list) or not runs:
        raise _ConservativeFallback(f'no prior successful {DEPLOY_WORKFLOW} run on {DEPLOY_BRANCH}')
    first: object = cast('list[object]', runs)[0]
    if not isinstance(first, dict):
        raise _ConservativeFallback('Actions API workflow_runs entry is not an object')
    head_sha = cast('dict[str, object]', first).get('head_sha')
    if not isinstance(head_sha, str) or not head_sha or head_sha.strip('0') == '':
        raise _ConservativeFallback('Actions API workflow_runs entry missing head_sha')
    return head_sha


def _is_ancestor(runner: Runner, root: Path, ancestor: str, descendant: str) -> bool:
    """Whether `ancestor` is an ancestor of `descendant` in `root`; raises fallback on git errors."""
    done = runner(['git', '-C', str(root), 'merge-base', '--is-ancestor', ancestor, descendant], '')
    if done.returncode == 0:
        return True
    if done.returncode == 1:
        return False
    raise _ConservativeFallback(f'git merge-base --is-ancestor {ancestor} {descendant} failed: {done.stderr.strip()}')


def _resolve_effective_base(
    *,
    root: Path,
    runner: Runner,
    base: str,
    head: str,
    repository: str,
    token: str,
    fetcher: HttpGet,
) -> tuple[str, str | None]:
    """Resolve the effective diff base against the last successful deploy on `main`.

    When a concurrency-collapsed pending run or a prior failed deploy sits
    between the last successful deploy and `base`, widens the diff base to the
    last successful deploy's head commit so no unapplied commit is skipped.
    """
    if not repository:
        return base, None
    last_deployed = _last_successful_deploy_sha(repository, token, fetcher)
    if not _is_ancestor(runner, root, last_deployed, head):
        raise _ConservativeFallback(f'last successful deploy {last_deployed} is not an ancestor of {head}')
    if last_deployed == base:
        return base, None
    if _is_ancestor(runner, root, last_deployed, base):
        return last_deployed, f'widened base from {base[:12]} to last successful deploy {last_deployed[:12]}'
    return base, None


def detect_affected(
    *,
    event_name: str,
    base: str,
    head: str,
    root: Path,
    runner: Runner = run,
    repository: str = '',
    token: str = '',
    fetcher: HttpGet = http_get,
) -> Detection:
    """Return the set of deployed stacks affected by `base..head` in `root`."""
    if event_name == 'workflow_dispatch':
        return Detection(ALL_STACKS, ('workflow_dispatch always runs all stacks',), fallback=True)
    if not base or not head or base.strip('0') == '' or head.strip('0') == '':
        return Detection(ALL_STACKS, (f'missing or zero revision (base={base!r}, head={head!r})',), fallback=True)

    try:
        effective_base, widen_reason = _resolve_effective_base(
            root=root,
            runner=runner,
            base=base,
            head=head,
            repository=repository if event_name == 'push' else '',
            token=token,
            fetcher=fetcher,
        )

        diff = runner(['git', '-C', str(root), 'diff', '--name-status', '-z', f'{effective_base}..{head}'], '')
        if diff.returncode != 0:
            raise _ConservativeFallback(f'git diff {effective_base}..{head} failed: {diff.stderr.strip()}')

        changed_paths = _parse_git_diff_z(diff.stdout)
        if not changed_paths:
            empty_reasons = (
                (widen_reason, 'no changed paths in commit range')
                if widen_reason
                else ('no changed paths in commit range',)
            )
            return Detection(frozenset(), empty_reasons)

        affected: set[str] = set()
        reasons: list[str] = [widen_reason] if widen_reason else []

        for path in changed_paths:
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
    parser = argparse.ArgumentParser(description='Detect deployed Pulumi stacks affected by a commit range.')
    parser.add_argument('--event', default=environ.get('EVENT_NAME', ''), help='GitHub event name')
    parser.add_argument('--base', default=environ.get('BASE_SHA', ''), help='Base commit SHA')
    parser.add_argument('--head', default=environ.get('HEAD_SHA', ''), help='Head commit SHA')
    parser.add_argument('--repository', default=environ.get('GITHUB_REPOSITORY', ''), help='GitHub owner/repo')
    parser.add_argument('--root', type=Path, default=Path('.'), help='Repository root path')
    return parser.parse_args(list(argv))


def main(
    argv: Sequence[str] | None = None,
    environ: Mapping[str, str] = os.environ,
    runner: Runner = run,
    fetcher: HttpGet = http_get,
) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv, environ)
    result = detect_affected(
        event_name=cast('str', args.event),
        base=cast('str', args.base),
        head=cast('str', args.head),
        root=cast('Path', args.root),
        runner=runner,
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
