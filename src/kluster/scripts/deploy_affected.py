"""`deploy-affected`: which deployed stacks a push to `main` affects (framework/ci.md §3).

    python3 -I -S src/kluster/scripts/deploy_affected.py

`deploy.yml`'s `detect` step, run from the root of a checkout. For each
deployed stack (`physical`, `dns`, `k8s-base`, `apps`), it writes
`<stack>=true` or `<stack>=false` to the file `GITHUB_OUTPUT` names and prints
a concise summary of the classification to standard output.

Any path or condition whose impact cannot be statically proven falls back
conservatively to all deployed stacks: `workflow_dispatch`, an empty or
all-zero base revision, a failed Actions API / `git` / `yq` call, a non-ancestor
last-deployed commit, a `Pulumi.yaml` edit outside `config.versions:*` or
touching a `versions:*` key with no resolved consumer, any unknown path, and
any shared infrastructure path.

When `GITHUB_REPOSITORY` is set on a `push` event, the script queries GitHub's
Actions API (over `urllib.request`, with no external `gh` dependency) for the
last successful `deploy.yml` run on `main` and widens the diff base to that
commit whenever it precedes `BASE_SHA`, ensuring commits from cancelled pending
runs or failed deploys are never skipped.

Everything external (`git`, `yq`, and the Actions API GET) goes through
injectable callables (`Runner` and `HttpGet`) so tests can stand in for them.
The `detect` job carries no project virtualenv, so this module runs by path
under the runner's `python3 -I -S`, puts the checkout's `src/` on `sys.path`
itself when `not __package__`, and imports only the standard library and
`kluster.conventions`.
"""

from __future__ import annotations

import argparse
import ast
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

#: Entry-point module of each deployed stack program.
STACK_MODULES: Mapping[str, str] = {
    conventions.STACK_NAMES.physical: 'kluster.stacks.physical',
    conventions.STACK_NAMES.dns: 'kluster.stacks.dns',
    conventions.STACK_NAMES.k8s_base: 'kluster.stacks.k8s_base',
    conventions.STACK_NAMES.apps: 'kluster.stacks.apps',
}

#: Per-stack Pulumi config files for deployed stacks.
DEPLOYED_STACK_FILES: Mapping[str, str] = {f'Pulumi.{stack}.yaml': stack for stack in DEPLOYED_STACKS}

#: Per-stack Pulumi config files for operator stacks, which `deploy.yml` never applies.
OPERATOR_STACK_FILES: frozenset[str] = frozenset(f'Pulumi.{stack}.yaml' for stack in conventions.OPERATOR_STACKS)

#: The project-level Pulumi manifest holding `versions:*` pins.
PROJECT_FILE = 'Pulumi.yaml'

#: The config namespace inside `Pulumi.yaml` parsed at key granularity.
VERSIONS_PREFIX = 'versions:'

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

#: Exact repository-relative paths that affect no deployed stack.
INERT_FILES: frozenset[str] = frozenset({'.gitignore', 'renovate.json5', 'justfile'})

#: Core program entrypoints whose edits conservatively affect all deployed stacks.
SHARED_ENTRYPOINTS: frozenset[str] = frozenset(
    {
        'src/kluster/stacks/__init__.py',
        'src/kluster/main.py',
        'src/kluster/__main__.py',
    }
)

#: Script modules invoked by `deploy.yml` or its local composite actions.
#: Their transitive import closure is computed via AST so shared helpers under
#: `kluster.scripts` or `kluster.lib` conservatively trigger all deployed stacks.
DEPLOY_SCRIPT_ROOTS: tuple[str, ...] = (
    'kluster.scripts.stack_plan.cli',
    'kluster.scripts.stack_up',
    'kluster.scripts.refresh_before_update',
    'kluster.scripts.ci_bundle',
    'kluster.scripts.kubernetes_upgrade',
    'kluster.scripts.zt_reading',
    'kluster.scripts.state_backend.locks',
    'kluster.scripts.deploy_affected',
)

#: Top-level entries under `src/kluster/scripts/` that are workstation- or
#: non-deploy-CI-only. Anything in `DEPLOY_SCRIPT_ROOTS`'s transitive import
#: closure is checked first and still triggers all deployed stacks.
INERT_SCRIPTS: frozenset[str] = frozenset(
    {
        'dispatch',
        'credentials',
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

#: First-party top-level packages under `src/` followed during AST import analysis.
FIRST_PARTY_ROOTS: frozenset[str] = frozenset({'kluster', 'putils'})

#: Parent packages excluded from automatic parent-package fan-out during import
#: closure traversal (`kluster.stacks/__init__.py` imports every stack;
#: `kluster.scripts` groups independent scripts).
NO_PARENT_FANOUT: frozenset[str] = frozenset({'kluster.stacks', 'kluster.scripts'})

#: Entry-point modules of operator stacks, which `deploy.yml` never applies.
OPERATOR_STACK_MODULES: tuple[str, ...] = tuple(
    f'kluster.stacks.{stack.replace("-", "_")}' for stack in conventions.OPERATOR_STACKS
)

#: Version pin kinds accessed by subscript (`versions.<kind>[name]`).
VERSION_SUBSCRIPT_KINDS: frozenset[str] = frozenset({'image', 'chart', 'manifest'})

#: Singleton version pin properties (`versions.<attr>`).
VERSION_ATTR_KEYS: Mapping[str, str] = {
    'talos': f'{VERSIONS_PREFIX}talos',
    'kubernetes': f'{VERSIONS_PREFIX}kubernetes',
}

#: Every version pin kind tracked for fail-closed unresolved attribution.
ALL_VERSION_KINDS: frozenset[str] = VERSION_SUBSCRIPT_KINDS | frozenset(VERSION_ATTR_KEYS)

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

#: Performs an HTTP GET returning `(status_code, response_body)`; may raise `OSError`.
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
    """Raised internally when static classification must fall back to all deployed stacks."""


@dataclass(frozen=True)
class RepoGraph:
    """Static import closures and version-pin consumers derived from `src/`."""

    root: Path
    src: Path
    stack_closures: Mapping[str, frozenset[str]]
    deploy_script_closure: frozenset[str]
    operator_only_modules: frozenset[str]
    version_consumers: Mapping[str, frozenset[str]]
    unresolved_version_kinds: Mapping[str, frozenset[str]]


def _module_to_file(src: Path, module: str) -> Path | None:
    """Resolve a dotted first-party module name under `src` to its `.py` file."""
    parts = module.split('.')
    if not parts or parts[0] not in FIRST_PARTY_ROOTS:
        return None
    package = src.joinpath(*parts, '__init__.py')
    if package.is_file():
        return package
    leaf = src.joinpath(*parts[:-1], f'{parts[-1]}.py')
    if leaf.is_file():
        return leaf
    return None


def _is_package(src: Path, module: str) -> bool:
    return src.joinpath(*module.split('.'), '__init__.py').is_file()


def _path_to_module(path: str) -> str | None:
    """Map a `src/.../*.py` repository-relative path to its dotted module name."""
    if not path.startswith('src/') or not path.endswith('.py'):
        return None
    relative = path.removeprefix('src/')
    parts = relative.split('/')
    if parts[-1] == '__init__.py':
        parts = parts[:-1]
    else:
        parts[-1] = parts[-1].removesuffix('.py')
    if not parts or parts[0] not in FIRST_PARTY_ROOTS:
        return None
    return '.'.join(parts)


def _enclosing_package(src: Path, repo_path: str) -> str | None:
    """Nearest existing Python package directory under `src/` enclosing `repo_path`."""
    if not repo_path.startswith('src/'):
        return None
    current = (src.parent / repo_path).parent
    while current != src and current != current.parent:
        if (current / '__init__.py').is_file():
            try:
                rel = current.relative_to(src)
            except ValueError:
                return None
            parts = rel.parts
            if parts and parts[0] in FIRST_PARTY_ROOTS:
                return '.'.join(parts)
            return None
        current = current.parent
    return None


def _parse_module(path: Path) -> ast.Module:
    try:
        return ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
    except (OSError, SyntaxError, UnicodeDecodeError) as error:
        raise _ConservativeFallback(f'failed to parse {path}: {error}') from error


def _direct_imports(src: Path, module: str, trees: dict[str, ast.Module]) -> set[str]:
    """Direct first-party imports of `module`, including parent packages outside `NO_PARENT_FANOUT`."""
    path = _module_to_file(src, module)
    if path is None:
        return set()
    tree = trees.get(module)
    if tree is None:
        tree = _parse_module(path)
        trees[module] = tree
    pkg_parts = module.split('.') if _is_package(src, module) else module.split('.')[:-1]
    found: set[str] = set()

    def add_target(target: str) -> None:
        parts = target.split('.')
        if not parts or parts[0] not in FIRST_PARTY_ROOTS:
            return
        if _module_to_file(src, target) is None:
            return
        found.add(target)
        for length in range(1, len(parts)):
            parent = '.'.join(parts[:length])
            if parent in NO_PARENT_FANOUT:
                continue
            if _module_to_file(src, parent) is not None:
                found.add(parent)

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                add_target(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                up = node.level - 1
                if up > len(pkg_parts):
                    continue
                base = pkg_parts[:-up] if up else pkg_parts
                base_mod = '.'.join([*base, *([node.module] if node.module else [])])
            else:
                base_mod = node.module or ''
            if base_mod:
                add_target(base_mod)
            for alias in node.names:
                if alias.name == '*':
                    continue
                candidate = f'{base_mod}.{alias.name}' if base_mod else alias.name
                add_target(candidate)
    return found


def _import_closure(src: Path, roots: Sequence[str], trees: dict[str, ast.Module]) -> frozenset[str]:
    """Transitive first-party import closure starting from `roots`."""
    seen: set[str] = {root for root in roots if _module_to_file(src, root) is not None}
    queue = list(seen)
    while queue:
        current = queue.pop()
        for imported in _direct_imports(src, current, trees):
            if imported not in seen:
                seen.add(imported)
                queue.append(imported)
    return frozenset(seen)


def _direct_string_constants(tree: ast.Module) -> dict[str, str]:
    """Top-level `NAME = 'literal'` and `NAME: str = 'literal'` bindings in `tree`."""
    constants: dict[str, str] = {}
    for statement in tree.body:
        if isinstance(statement, ast.Assign):
            if isinstance(statement.value, ast.Constant) and isinstance(statement.value.value, str):
                for target in statement.targets:
                    if isinstance(target, ast.Name):
                        constants[target.id] = statement.value.value
        elif (
            isinstance(statement, ast.AnnAssign)
            and isinstance(statement.target, ast.Name)
            and isinstance(statement.value, ast.Constant)
            and isinstance(statement.value.value, str)
        ):
            constants[statement.target.id] = statement.value.value
    return constants


def _resolve_module_string_constants(
    src: Path,
    module: str,
    trees: dict[str, ast.Module],
    cache: dict[str, dict[str, str]],
    visiting: set[str],
) -> dict[str, str]:
    """Top-level string constants in `module`, including those imported from first-party modules."""
    if module in cache:
        return cache[module]
    if module in visiting:
        return {}
    path = _module_to_file(src, module)
    if path is None:
        return {}
    visiting.add(module)
    tree = trees.get(module)
    if tree is None:
        tree = _parse_module(path)
        trees[module] = tree
    constants = _direct_string_constants(tree)
    pkg_parts = module.split('.') if _is_package(src, module) else module.split('.')[:-1]
    for statement in tree.body:
        if not isinstance(statement, ast.ImportFrom):
            continue
        if statement.level > 0:
            up = statement.level - 1
            if up > len(pkg_parts):
                continue
            base = pkg_parts[:-up] if up else pkg_parts
            target_mod = '.'.join([*base, *([statement.module] if statement.module else [])])
        else:
            target_mod = statement.module or ''
        if not target_mod or target_mod.split('.')[0] not in FIRST_PARTY_ROOTS:
            continue
        imported_constants = _resolve_module_string_constants(src, target_mod, trees, cache, visiting)
        for alias in statement.names:
            if alias.name in imported_constants:
                local_name = alias.asname or alias.name
                constants.setdefault(local_name, imported_constants[alias.name])
    visiting.discard(module)
    cache[module] = constants
    return constants


def _resolve_import_from(module: str, is_pkg: bool, node: ast.ImportFrom) -> str:
    """Resolve an absolute or relative `ast.ImportFrom` target module name."""
    if node.level == 0:
        return node.module or ''
    pkg_parts = module.split('.') if is_pkg else module.split('.')[:-1]
    up = node.level - 1
    if up > len(pkg_parts):
        return ''
    base = pkg_parts[:-up] if up else pkg_parts
    return '.'.join([*base, *([node.module] if node.module else [])])


def _versions_local_names(tree: ast.Module, module: str, is_pkg: bool) -> tuple[set[str], set[str], bool, bool]:
    """Local names bound to `kluster.lib.versions` (`singleton_names`, `module_names`, `bare_import`, `star_import`)."""
    singleton_names: set[str] = set()
    module_names: set[str] = set()
    bare_module_import = False
    star_import = False
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            target = _resolve_import_from(module, is_pkg, node)
            if target == 'kluster.lib.versions':
                for alias in node.names:
                    if alias.name == '*':
                        star_import = True
                    elif alias.name == 'versions':
                        singleton_names.add(alias.asname or alias.name)
            elif target == 'kluster.lib':
                for alias in node.names:
                    if alias.name == '*':
                        star_import = True
                    elif alias.name == 'versions':
                        module_names.add(alias.asname or alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == 'kluster.lib.versions':
                    if alias.asname:
                        module_names.add(alias.asname)
                    else:
                        bare_module_import = True
    return singleton_names, module_names, bare_module_import, star_import


def _is_bare_versions_singleton(expr: ast.expr) -> bool:
    """Whether `expr` is the dotted expression `kluster.lib.versions.versions`."""
    return (
        isinstance(expr, ast.Attribute)
        and expr.attr == 'versions'
        and isinstance(expr.value, ast.Attribute)
        and expr.value.attr == 'versions'
        and isinstance(expr.value.value, ast.Attribute)
        and expr.value.value.attr == 'lib'
        and isinstance(expr.value.value.value, ast.Name)
        and expr.value.value.value.id == 'kluster'
    )


def _is_versions_expr(
    expr: ast.expr, singleton_names: set[str], module_names: set[str], bare_module_import: bool
) -> bool:
    """Whether `expr` refers to `kluster.lib.versions.versions`."""
    if isinstance(expr, ast.Name) and isinstance(expr.ctx, ast.Load) and expr.id in singleton_names:
        return True
    if (
        isinstance(expr, ast.Attribute)
        and expr.attr == 'versions'
        and isinstance(expr.value, ast.Name)
        and isinstance(expr.value.ctx, ast.Load)
        and expr.value.id in module_names
    ):
        return True
    return bare_module_import and _is_bare_versions_singleton(expr)


def _is_gateway_image_pin_call(expr: ast.expr) -> bool:
    """Whether `expr` is a call to `conventions.gateway.image_pin(...)` (or `gateway.image_pin(...)`)."""
    if not isinstance(expr, ast.Call):
        return False
    func = expr.func
    if not isinstance(func, ast.Attribute) or func.attr != 'image_pin':
        return False
    owner = func.value
    if isinstance(owner, ast.Name) and owner.id == 'gateway':
        return True
    return (
        isinstance(owner, ast.Attribute)
        and owner.attr == 'gateway'
        and isinstance(owner.value, ast.Name)
        and owner.value.id == 'conventions'
    )


def _gateway_image_keys() -> tuple[str, ...]:
    """Every `versions:image-*` key generated for `conventions.gateway.SERVICES`."""
    return tuple(
        f'{VERSIONS_PREFIX}image-{conventions.gateway.image_pin(service)}' for service in conventions.gateway.SERVICES
    )


def _scan_module_version_keys(
    src: Path,
    module: str,
    trees: dict[str, ast.Module],
    constants_cache: dict[str, dict[str, str]],
) -> tuple[set[str], set[str]]:
    """Version keys accessed in `module`, plus any kinds accessed via an unrecognized or dynamic pattern."""
    if module == 'kluster.lib.versions':
        return set(), set()
    tree = trees.get(module)
    if tree is None:
        path = _module_to_file(src, module)
        if path is None:
            return set(), set()
        tree = _parse_module(path)
        trees[module] = tree

    singleton_names, module_names, bare_module_import, star_import = _versions_local_names(
        tree, module, _is_package(src, module)
    )
    if star_import:
        return set(), set(ALL_VERSION_KINDS)
    if not singleton_names and not module_names and not bare_module_import:
        return set(), set()

    constants = _resolve_module_string_constants(src, module, trees, constants_cache, set())
    gateway_pin_vars: set[str] = set()
    parents: dict[int, ast.AST] = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parents[id(child)] = parent
        if isinstance(parent, ast.Assign) and _is_gateway_image_pin_call(parent.value):
            for target in parent.targets:
                if isinstance(target, ast.Name):
                    gateway_pin_vars.add(target.id)
        elif (
            isinstance(parent, ast.AnnAssign)
            and isinstance(parent.target, ast.Name)
            and parent.value is not None
            and _is_gateway_image_pin_call(parent.value)
        ):
            gateway_pin_vars.add(parent.target.id)

    keys: set[str] = set()
    unresolved_kinds: set[str] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id in module_names:
            parent = parents.get(id(node))
            if not (isinstance(parent, ast.Attribute) and parent.value is node):
                unresolved_kinds.update(ALL_VERSION_KINDS)
        if not isinstance(node, ast.expr) or not _is_versions_expr(
            node, singleton_names, module_names, bare_module_import
        ):
            continue
        parent = parents.get(id(node))
        if not (isinstance(parent, ast.Attribute) and parent.value is node):
            unresolved_kinds.update(ALL_VERSION_KINDS)
            continue
        if parent.attr in VERSION_ATTR_KEYS:
            keys.add(VERSION_ATTR_KEYS[parent.attr])
            continue
        if parent.attr not in VERSION_SUBSCRIPT_KINDS:
            unresolved_kinds.update(ALL_VERSION_KINDS)
            continue
        kind = parent.attr
        grandparent = parents.get(id(parent))
        if not (isinstance(grandparent, ast.Subscript) and grandparent.value is parent):
            unresolved_kinds.add(kind)
            continue
        index = grandparent.slice
        if isinstance(index, ast.Constant) and isinstance(index.value, str):
            keys.add(f'{VERSIONS_PREFIX}{kind}-{index.value}')
        elif isinstance(index, ast.Name) and index.id in constants:
            keys.add(f'{VERSIONS_PREFIX}{kind}-{constants[index.id]}')
        elif kind == 'image' and (
            (isinstance(index, ast.Name) and index.id in gateway_pin_vars) or _is_gateway_image_pin_call(index)
        ):
            keys.update(_gateway_image_keys())
        else:
            unresolved_kinds.add(kind)

    return keys, unresolved_kinds


def build_repo_graph(root: Path) -> RepoGraph:
    """Build import closures and `versions:*` consumer maps for all deployed stacks."""
    src = root / 'src'
    trees: dict[str, ast.Module] = {}
    stack_closures: dict[str, frozenset[str]] = {
        stack: _import_closure(src, (module,), trees) for stack, module in STACK_MODULES.items()
    }
    deploy_script_closure = _import_closure(src, DEPLOY_SCRIPT_ROOTS, trees)
    deployed_modules: frozenset[str] = frozenset(module for modules in stack_closures.values() for module in modules)
    operator_closure = _import_closure(src, OPERATOR_STACK_MODULES, trees)
    operator_only_modules = operator_closure - deployed_modules - deploy_script_closure

    constants_cache: dict[str, dict[str, str]] = {}
    consumers: dict[str, set[str]] = {}
    unresolved_kinds: dict[str, set[str]] = {}
    for stack, modules in stack_closures.items():
        for module in modules:
            keys, unresolved = _scan_module_version_keys(src, module, trees, constants_cache)
            for key in keys:
                consumers.setdefault(key, set()).add(stack)
            for kind in unresolved:
                unresolved_kinds.setdefault(kind, set()).add(stack)

    return RepoGraph(
        root=root,
        src=src,
        stack_closures=stack_closures,
        deploy_script_closure=deploy_script_closure,
        operator_only_modules=operator_only_modules,
        version_consumers={key: frozenset(stacks) for key, stacks in consumers.items()},
        unresolved_version_kinds={kind: frozenset(stacks) for kind, stacks in unresolved_kinds.items()},
    )


def stack_import_closures(root: Path) -> dict[str, frozenset[str]]:
    """Public helper returning each deployed stack's transitive first-party module closure."""
    return dict(build_repo_graph(root).stack_closures)


def version_key_consumers(root: Path) -> dict[str, frozenset[str]]:
    """Public helper returning each statically resolved `versions:*` key's consuming deployed stacks."""
    return dict(build_repo_graph(root).version_consumers)


def unresolved_version_kinds(root: Path) -> dict[str, frozenset[str]]:
    """Public helper returning any version pin kinds accessed with an unresolved dynamic subscript."""
    return dict(build_repo_graph(root).unresolved_version_kinds)


def _canonical(value: object) -> str:
    """Canonical JSON representation distinguishing scalar types (`true` vs `1`, `1` vs `1.0`)."""
    return json.dumps(value, sort_keys=True)


def _read_yaml_at_revision(runner: Runner, root: Path, revision: str, path: str) -> dict[str, object]:
    """Read and parse `path` at `revision` using `git show` and `yq`."""
    shown = runner(['git', '-C', str(root), 'show', f'{revision}:{path}'], '')
    if shown.returncode != 0:
        raise _ConservativeFallback(f'git show {revision}:{path} failed: {shown.stderr.strip()}')
    parsed = runner(['yq', '--output-format=json', '--indent=0', '.'], shown.stdout)
    if parsed.returncode != 0:
        raise _ConservativeFallback(f'yq failed on {revision}:{path}: {parsed.stderr.strip()}')
    try:
        document: object = json.loads(parsed.stdout)
    except json.JSONDecodeError as error:
        raise _ConservativeFallback(f'invalid JSON from yq for {revision}:{path}: {error}') from error
    if not isinstance(document, dict):
        raise _ConservativeFallback(f'{revision}:{path} is not a YAML mapping')
    return cast('dict[str, object]', document)


def _classify_project_file(graph: RepoGraph, runner: Runner, base: str, head: str) -> tuple[frozenset[str], list[str]]:
    """Classify a change to `Pulumi.yaml` at `versions:*` key granularity."""
    base_doc = _read_yaml_at_revision(runner, graph.root, base, PROJECT_FILE)
    head_doc = _read_yaml_at_revision(runner, graph.root, head, PROJECT_FILE)

    base_other = {k: v for k, v in base_doc.items() if k != 'config'}
    head_other = {k: v for k, v in head_doc.items() if k != 'config'}
    if _canonical(base_other) != _canonical(head_other):
        raise _ConservativeFallback(f'{PROJECT_FILE} changed outside `config:`')

    base_cfg_raw = base_doc.get('config', {})
    head_cfg_raw = head_doc.get('config', {})
    if not isinstance(base_cfg_raw, dict) or not isinstance(head_cfg_raw, dict):
        raise _ConservativeFallback(f'{PROJECT_FILE} `config:` is not a mapping')
    base_cfg = cast('dict[str, object]', base_cfg_raw)
    head_cfg = cast('dict[str, object]', head_cfg_raw)

    changed_keys = sorted(
        key
        for key in (base_cfg.keys() | head_cfg.keys())
        if key not in base_cfg or key not in head_cfg or _canonical(base_cfg[key]) != _canonical(head_cfg[key])
    )
    if not changed_keys:
        return frozenset(), [f'{PROJECT_FILE}: no semantic config change']

    affected: set[str] = set()
    reasons: list[str] = []
    for key in changed_keys:
        if not key.startswith(VERSIONS_PREFIX):
            raise _ConservativeFallback(f'{PROJECT_FILE} changed non-versions config key {key!r}')
        stacks = set(graph.version_consumers.get(key, ()))
        suffix = key.removeprefix(VERSIONS_PREFIX)
        if suffix in VERSION_ATTR_KEYS:
            stacks.update(graph.unresolved_version_kinds.get(suffix, ()))
        else:
            for kind in VERSION_SUBSCRIPT_KINDS:
                if suffix.startswith(f'{kind}-'):
                    stacks.update(graph.unresolved_version_kinds.get(kind, ()))
        if not stacks:
            raise _ConservativeFallback(f'{PROJECT_FILE} key {key!r} has no resolved deployed stack consumer')
        affected.update(stacks)
        reasons.append(f'{PROJECT_FILE} ({key}) -> {", ".join(sorted(stacks))}')
    return frozenset(affected), reasons


def _is_inert_path(path: str) -> bool:
    if path in INERT_FILES or path in OPERATOR_STACK_FILES:
        return True
    if path.endswith('.md'):
        return True
    if '/' not in path and path.startswith('LICENSE'):
        return True
    return any(path.startswith(prefix) for prefix in INERT_PREFIXES)


def _stacks_importing(graph: RepoGraph, module: str) -> frozenset[str]:
    return frozenset(stack for stack, modules in graph.stack_closures.items() if module in modules)


def _classify_by_enclosing_package(graph: RepoGraph, path: str, label: str) -> tuple[frozenset[str], str]:
    """Attribute `path` under `src/` to the deployed stacks importing its nearest existing enclosing package."""
    package = _enclosing_package(graph.src, path)
    if package is None or package in NO_PARENT_FANOUT or package in graph.deploy_script_closure:
        raise _ConservativeFallback(f'{label} {path} could not be narrowed to a stack subset')
    stacks = _stacks_importing(graph, package)
    if not stacks:
        raise _ConservativeFallback(f'{label} {path} (package {package}) has no resolved stack consumer')
    return stacks, f'{path} ({label}, package {package}) -> {", ".join(sorted(stacks))}'


def _classify_src_path(graph: RepoGraph, path: str) -> tuple[frozenset[str], str]:
    """Classify a repository-relative path under `src/`."""
    if path in SHARED_ENTRYPOINTS:
        raise _ConservativeFallback(f'{path} is a shared stack entrypoint')

    if path.startswith('src/kluster/scripts/'):
        rest = path.removeprefix('src/kluster/scripts/')
        head = rest.split('/', 1)[0]
        if head == '__init__.py':
            raise _ConservativeFallback(f'{path} is the scripts package init')
        module = _path_to_module(path)
        if module is not None and module in graph.deploy_script_closure:
            raise _ConservativeFallback(f'{path} is imported by deploy scripts')
        if head in INERT_SCRIPTS:
            return frozenset(), f'{path} -> inert script'
        raise _ConservativeFallback(f'{path} is a deploy or unknown script')

    full = graph.root / path
    if path.endswith('.py'):
        module = _path_to_module(path)
        if module is None:
            raise _ConservativeFallback(f'{path} is outside first-party packages')
        if full.is_file():
            stacks = _stacks_importing(graph, module)
            if stacks == ALL_STACKS:
                return stacks, f'{path} -> {", ".join(sorted(stacks))}'
            if module in graph.deploy_script_closure:
                raise _ConservativeFallback(f'{path} is imported by deploy scripts')
            if stacks:
                return stacks, f'{path} -> {", ".join(sorted(stacks))}'
            if module in graph.operator_only_modules:
                return frozenset(), f'{path} -> operator stack only'
            # Existing `.py` file not imported by any deployed or operator stack
            # (for example, an embedded program loaded as text via `templates.load`).
            return _classify_by_enclosing_package(graph, path, 'embedded module')
        # Deleted or renamed away: attribute to the nearest enclosing existing package.
        if module in STACK_MODULES.values():
            raise _ConservativeFallback(f'{path} was a deployed stack module')
        return _classify_by_enclosing_package(graph, path, 'deleted')

    # Non-`.py` data/template file under `src/`.
    return _classify_by_enclosing_package(graph, path, 'data file')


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
    except OSError as error:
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
    if _is_ancestor(runner, root, base, last_deployed):
        return base, None
    raise _ConservativeFallback(f'cannot order base {base} and last successful deploy {last_deployed}')


def detect_affected(
    *,
    event_name: str,
    base: str,
    head: str,
    root: Path = Path('.'),
    runner: Runner = run,
    graph: RepoGraph | None = None,
    repository: str = '',
    token: str = '',
    fetcher: HttpGet = http_get,
) -> Detection:
    """Determine which deployed stacks are affected by `base..head` under `event_name`."""
    if event_name == 'workflow_dispatch':
        return Detection(ALL_STACKS, ('workflow_dispatch triggers all deployed stacks',), fallback=True)
    if not base or base.strip('0') == '' or not head:
        return Detection(ALL_STACKS, (f'missing or zero base/head SHA (base={base!r}, head={head!r})',), fallback=True)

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

        repo_graph = graph
        affected: set[str] = set()
        reasons: list[str] = [widen_reason] if widen_reason else []

        for path in changed_paths:
            if _is_inert_path(path):
                reasons.append(f'{path} -> inert')
                continue
            if path in DEPLOYED_STACK_FILES:
                stack = DEPLOYED_STACK_FILES[path]
                affected.add(stack)
                reasons.append(f'{path} -> {stack}')
                continue
            if path == PROJECT_FILE:
                if repo_graph is None:
                    repo_graph = build_repo_graph(root)
                stacks, project_reasons = _classify_project_file(repo_graph, runner, effective_base, head)
                affected.update(stacks)
                reasons.extend(project_reasons)
                continue
            if path.startswith('src/'):
                if repo_graph is None:
                    repo_graph = build_repo_graph(root)
                stacks, reason = _classify_src_path(repo_graph, path)
                affected.update(stacks)
                reasons.append(reason)
                continue
            raise _ConservativeFallback(f'shared or unclassified path {path!r}')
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
