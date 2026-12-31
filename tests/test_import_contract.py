"""The import contract refuses the edges it names, run as the gate runs it.

`lint-imports` reads the contract in `pyproject.toml` and checks the tree it
finds on the import path, so a contract that names the wrong module, or one a
later edit weakens, keeps passing on a tree that never took the edge. These
cases hand the real contract a tree of empty packages of the same names, whose
only imports are the one each case adds, and read the verdict.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import cast

import process_sessions
import pytest

ROOT = Path(__file__).parent.parent
CONTRACT = ROOT / 'pyproject.toml'

#: The contract a program's reach into a script breaks.
NO_SCRIPT = 'Nothing a program runs imports a script'
#: The contract a non-`apps` stack reaching into an application subpackage breaks.
ONLY_APPS_IMPORTS_APP_SUBPACKAGES = 'Only the apps stack imports application subpackages'
#: The contract a deploy script reaching into an inert script breaks.
NO_INERT_SCRIPT_IN_DEPLOY = 'Deploy scripts import no inert scripts'

#: Every package a program runs from: the layers above `putils`.
PROGRAM = ('kluster.stacks', 'kluster.components', 'kluster.providers', 'kluster.lib', 'kluster.conventions')
#: Every non-`apps` stack module Contract 7 guards.
NON_APPS_STACKS = (
    'kluster.stacks.physical',
    'kluster.stacks.dns',
    'kluster.stacks.k8s_base',
    'kluster.stacks.github',
    'kluster.stacks.state_backend',
)
#: Representative deploy script packages Contract 8 guards (including `stack_plan`'s package root).
DEPLOY_SCRIPTS = (
    'kluster.scripts.stack_plan',
    'kluster.scripts.stack_up',
    'kluster.scripts.state_backend',
    'kluster.scripts.deploy_affected',
)


def _contract_layout() -> tuple[tuple[str, ...], list[tuple[str, str]]]:
    """Every package and ignored import edge named in `pyproject.toml`'s `[tool.importlinter]` tables."""
    config = tomllib.loads(CONTRACT.read_text())
    linter = cast('dict[str, object]', cast('dict[str, object]', config['tool'])['importlinter'])
    names: set[str] = set(cast('list[str]', linter.get('root_packages', [])))
    ignored: list[tuple[str, str]] = []
    for contract in cast('list[dict[str, object]]', linter.get('contracts', [])):
        for field in ('layers', 'source_modules', 'forbidden_modules'):
            for entry in cast('list[str]', contract.get(field, [])):
                names.add(entry.split()[0])
        for rule in cast('list[str]', contract.get('ignored_imports', [])):
            importer, _, imported = rule.partition('->')
            left, right = importer.strip(), imported.strip()
            if left and right and '*' not in left and '*' not in right:
                names.update((left, right))
                ignored.append((left, right))
    expanded: set[str] = set()
    for name in names:
        parts = name.split('.')
        for depth in range(1, len(parts) + 1):
            expanded.add('.'.join(parts[:depth]))
    return tuple(sorted(expanded)), ignored


def _tree(root: Path, edges: dict[str, str]) -> Path:
    """The packages under `root`, baseline ignored edges, and a module per edge: `{importer: imported}`."""
    packages, ignored = _contract_layout()
    for package in packages:
        directory = root.joinpath(*package.split('.'))
        directory.mkdir(parents=True, exist_ok=True)
        _ = (directory / '__init__.py').write_text('')
    _ = (root / 'kluster' / 'scripts' / 'tool.py').write_text('')
    imports_by_module: dict[str, list[str]] = {}
    for importer, imported in [*ignored, *edges.items()]:
        imports_by_module.setdefault(importer, []).append(imported)
    for importer, imported_modules in imports_by_module.items():
        body = ''.join(f'import {module}\n' for module in imported_modules)
        target = root.joinpath(*importer.split('.'))
        if target.is_dir():
            _ = (target / '__init__.py').write_text(body)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            _ = target.with_suffix('.py').write_text(body)
    return root


def _lint(tree: Path) -> subprocess.CompletedProcess[str]:
    """`lint-imports` under the repository's contract, over `tree` alone."""
    return process_sessions.run(
        [str(Path(sys.executable).with_name('lint-imports')), '--config', str(CONTRACT), '--no-cache'],
        text=True,
        cwd=tree,
        env={**os.environ, 'PYTHONPATH': str(tree)},
        timeout=50,
        check=False,
    )


def test_a_tree_of_empty_packages_keeps_every_contract(tmp_path: Path) -> None:
    # The control: the verdicts below are about the edge each one adds.
    linted = _lint(_tree(tmp_path, {}))

    assert linted.returncode == 0, linted.stdout + linted.stderr
    assert f'{NO_SCRIPT} KEPT' in linted.stdout
    assert f'{ONLY_APPS_IMPORTS_APP_SUBPACKAGES} KEPT' in linted.stdout
    assert f'{NO_INERT_SCRIPT_IN_DEPLOY} KEPT' in linted.stdout


@pytest.mark.parametrize('layer', PROGRAM)
def test_a_program_module_importing_a_script_is_refused(layer: str, tmp_path: Path) -> None:
    linted = _lint(_tree(tmp_path, {f'{layer}.reach': 'kluster.scripts.tool'}))

    assert linted.returncode != 0
    assert f'{NO_SCRIPT} BROKEN' in linted.stdout
    assert f'{layer}.reach -> kluster.scripts.tool' in linted.stdout


@pytest.mark.parametrize('stack', NON_APPS_STACKS)
def test_a_non_apps_stack_importing_an_app_subpackage_is_refused(stack: str, tmp_path: Path) -> None:
    linted = _lint(_tree(tmp_path, {stack: 'kluster.components.apps.immich'}))

    assert linted.returncode != 0
    assert f'{ONLY_APPS_IMPORTS_APP_SUBPACKAGES} BROKEN' in linted.stdout
    assert f'{stack} -> kluster.components.apps.immich' in linted.stdout


@pytest.mark.parametrize('script', DEPLOY_SCRIPTS)
def test_a_deploy_script_importing_an_inert_script_is_refused(script: str, tmp_path: Path) -> None:
    linted = _lint(_tree(tmp_path, {script: 'kluster.scripts.prose'}))

    assert linted.returncode != 0
    assert f'{NO_INERT_SCRIPT_IN_DEPLOY} BROKEN' in linted.stdout
    assert f'{script} -> kluster.scripts.prose' in linted.stdout


def test_stack_plan_root_importing_ci_stack_is_refused_while_local_is_allowed(tmp_path: Path) -> None:
    allowed = _lint(_tree(tmp_path / 'allowed', {}))
    assert allowed.returncode == 0, allowed.stdout + allowed.stderr
    assert f'{NO_INERT_SCRIPT_IN_DEPLOY} KEPT' in allowed.stdout

    forbidden = _lint(_tree(tmp_path / 'forbidden', {'kluster.scripts.stack_plan': 'kluster.scripts.ci_stack'}))
    assert forbidden.returncode != 0
    assert f'{NO_INERT_SCRIPT_IN_DEPLOY} BROKEN' in forbidden.stdout
    assert 'kluster.scripts.stack_plan -> kluster.scripts.ci_stack' in forbidden.stdout
