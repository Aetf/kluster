"""Every job that runs steps names its runner image by release and carries a time bound.

Both are rules of framework/ci.md §3. A runner label that floats is a breaking
upgrade that lands without a pull request, the way an unpinned tool would; a
job with no bound holds its runner, and a joining job its stack's `zt-<stack>`
group, for GitHub's six-hour default. Written as a definition -- every job in
every workflow that runs steps -- so a job added later is held to both without
anyone remembering to list it. A job that calls a reusable workflow runs no
step and names no runner of its own; the called workflow's jobs are read here
too, which is what makes that job exempt.

The same section pins what the jobs run besides the runner: every action from
outside this repository by commit, and ZeroTier, which the composite action
installs from its Debian package repository, by release and by signing key. Only jobs
running in `physical` or `physical-plan` deny the Actions cache, with
`cache-mode: none` and `cache: false`; every other workflow and job allows it
(threat-model.md §2.5). The environment a stack job makes stays as it was
made: under what `stack-tools` exports, the sync pulumi runs ahead of every
program installs nothing. And every
job that joins the overlay is held to the wait its identity calls for: a
`physical` join waits for every shell it dials, a `dns` join for the first
resolver API to answer. Which jobs join, and the lock they take, are held as
relations (framework/ci.md §2): a joining job enters its identity's one
job-level group, which no other identity's join enters; every entry of such a
group declares `queue: max`; and no job a pull request runs both runs
`pulumi` and joins.

And the merge chain applies in the order that section gives it: `detect`
decides which stacks a push affects, `plan-physical` runs when `physical` is
selected, and `up-dns` and `up-cluster` both run directly behind `detect` and
the physical gate independently of each other. `up-cluster` applies `k8s-base`
and then `apps`, each where it is selected, and `apps` behind no `k8s-base`
that failed. `deployed` marks the commit as live where each stack selected was
applied. The conditions are read by `workflow_files.Condition`, a model of how GitHub
evaluates a job's `if:`, and evaluated over every result the jobs up the
chain can end in and every output `detect` can write, so a condition written
another way is held to what it does rather than to how it is spelled.

And every refresh of `physical` that a workflow or a composite action runs
puts the program first (physical/homelab-host.md §6), read off the `pulumi`
commands the steps run in each matrix combination rather than off one step.
And every `up` of `physical` that can update a resource, one held to no
`--plan`, is preceded in its job by a `refresh-before-update` of that stack
that writes (framework/ci.md §3).

And the plan behind `physical`'s approval gate is read as three outcomes,
held by running the plan step against a stand-in for what it runs: an `up`
that could change a resource, one that could not, and no answer, which fails
the job rather than reading as a verdict. Each of the first two runs an apply,
so no chain that plans `physical` leaves it unapplied. The `up` that waits for
no reviewer makes no resource step and writes whatever state there is to
write, both held by running the steps as written against the pinned CLI over a
scratch stack named `physical`: a `protect` set with no other change, and a
secret output whose value alone changed, are in the state after it; a changed
input waits for the reviewer; and one that appears after the verdict is
refused by that `up` with every resource as it was. Whether an apply waits for
a reviewer is
read from the Environment its job names, as `kluster.conventions.forge`
declares it.
Every job that runs the program installs its plugins first,
authenticated with the job's token, and that token reaches no step that runs
the program, a console script that runs a `pulumi` subcommand of the program
read as that subcommand.

And `checks`, the one job of the gate branch protection requires, answers for
every other job of its workflow (framework/ci.md §3): it needs each of them
but the alert, runs for a pull request whatever they came to, and passes only
when all of them succeeded. Every `jdx/mise-action` step in `checks.yml`
scopes its tools with `install_args` under `MISE_EXEC_AUTO_INSTALL=false`,
with every pin of `mise.toml` and `mise.ci.toml` classified against the
`tests-*` jobs; and `.github/actions/stack-tools` together with every workflow
step that calls it omits `postgres` and names only tools pinned in `mise.toml`.

And every `Up` step that applies a stack whose objects start pods on the
control planes runs `pulumi up` at the parallelism the workflow's own `env`
holds (cluster/nodes.md §1.2), held by running the step against stand-ins for
`mise` and `uv`.

The workflow files are read the way the other seams read them, through the
loaders in `workflow_files`.
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
import shlex
import shutil
import sys
import tomllib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Network
from itertools import product
from pathlib import Path
from typing import cast
from urllib.parse import parse_qs, urlsplit

import process_sessions
import pytest
from renovate_config import looked_up, merged, pins_off, renovate_config
from scratch_projects import scratch_project
from workflow_files import (
    GITHUB,
    Condition,
    github_name,
    mapping,
    read_workflow,
    workflow_jobs,
    workflow_triggers,
    workflows_and_actions,
)

from kluster import conventions
from kluster.components.overlay.flow_rules import SSH_PORT
from kluster.conventions import forge
from kluster.lib import pulumi_engine, stack_environment, versions
from kluster.scripts import kubernetes_upgrade, noop_automerge
from kluster.scripts.credentials import slots
from kluster.scripts.stack_plan import cli as stack_plan_cli

ROOT = Path(__file__).parent.parent

#: A runner label that names a release: an image name and a version that starts
#: with a digit, with any suffix after it (`ubuntu-24.04`, `ubuntu-24.04-arm`).
#: This is also the shape renovate's github-actions manager reads a label as a
#: versioned runner in; a `-latest` label has no version, and nothing bumps it.
PINNED_RUNNER = re.compile(r'^[a-z]+-\d[\w.]*(?:-[a-z0-9]+)*$')
#: A `runs-on:` that a matrix feeds, as the whole expression.
MATRIX_RUNNER = re.compile(r'^\$\{\{\s*matrix\.([\w-]+(?:\.[\w-]+)*)\s*\}\}$')
#: GitHub's own ceiling for a job on a hosted runner; a larger bound is clamped
#: to it, so writing one would state a bound that does not hold.
HOSTED_JOB_LIMIT_MINUTES = 360

#: The data source a matrix-fed runner label is read through, by a custom
#: manager in `renovate.json5`: the github-actions manager reads only a label
#: written in `runs-on:` itself.
RUNNERS = 'github-runners'


def _step_running_jobs() -> dict[str, dict[str, object]]:
    """Every job of every workflow that runs steps, as `<file>: <job>`."""
    return {
        f'{github_name(path)}: {name}': job
        for path in workflows_and_actions()
        if path.parent.name == 'workflows'
        for name, job in workflow_jobs(read_workflow(path), github_name(path)).items()
        if 'uses' not in job
    }


def _matrix_values(job: dict[str, object], where: str, reference: str) -> list[object]:
    """What `matrix.<reference>` takes across a job's matrix, axes and `include` entries alike.

    A matrix written as an expression (`fromJSON(...)`) has no values to read
    here, and neither has a reference that no entry carries; both fail, since
    a label nothing can read is not one anyone has pinned.
    """
    strategy = mapping(job.get('strategy'), f'{where} strategy:')
    matrix = strategy.get('matrix')
    assert isinstance(matrix, dict), f'{where}: runs-on reads a matrix that is not written out'
    matrix = cast('dict[str, object]', matrix)
    axis, *path = reference.split('.')
    rows: list[object] = []
    if isinstance(values := matrix.get(axis), list):
        rows.extend(cast('list[object]', values))
    for entry in cast('list[object]', matrix.get('include', [])):
        included = mapping(entry, f'{where} include entry')
        if axis in included:
            rows.append(included[axis])
    found: list[object] = []
    for row in rows:
        for key in path:
            row = mapping(row, f'{where} matrix.{axis}').get(key)
        found.append(row)
    assert found, f'{where}: no matrix entry carries matrix.{reference}'
    return found


def _runner_labels(job: dict[str, object], where: str) -> tuple[list[object], bool]:
    """The labels a job can run on, and whether a matrix fed them."""
    runs_on = job.get('runs-on')
    labels = cast('list[object]', runs_on) if isinstance(runs_on, list) else [runs_on]
    resolved: list[object] = []
    from_matrix = False
    for label in labels:
        if isinstance(label, str) and (reference := MATRIX_RUNNER.match(label)):
            resolved.extend(_matrix_values(job, where, reference.group(1)))
            from_matrix = True
        else:
            resolved.append(label)
    return resolved, from_matrix


def test_every_job_that_runs_steps_has_a_time_bound() -> None:
    jobs = _step_running_jobs()

    # A read that stopped finding jobs would pass the loop below on nothing.
    assert jobs, 'no workflow job that runs steps was found'

    findings: list[str] = []
    for where, job in sorted(jobs.items()):
        bound = job.get('timeout-minutes')
        if bound is None:
            findings.append(f'{where} has no timeout-minutes')
        elif not isinstance(bound, int) or isinstance(bound, bool):
            findings.append(f'{where}: timeout-minutes is {bound!r}, not a number of minutes')
        elif not 0 < bound <= HOSTED_JOB_LIMIT_MINUTES:
            findings.append(f'{where}: timeout-minutes {bound} is outside 1..{HOSTED_JOB_LIMIT_MINUTES}')

    assert findings == [], findings


def test_every_job_that_runs_steps_names_its_runner_by_release() -> None:
    jobs = _step_running_jobs()
    assert jobs, 'no workflow job that runs steps was found'

    findings: list[str] = []
    fed_by_a_matrix: list[str] = []
    for where, job in sorted(jobs.items()):
        labels, from_matrix = _runner_labels(job, where)
        if from_matrix:
            fed_by_a_matrix.append(where)
        findings.extend(
            f'{where} runs on {label!r}, which names no release'
            for label in labels
            if not (isinstance(label, str) and PINNED_RUNNER.match(label))
        )

    # The matrix half of the read is exercised, not only written: a job
    # picks its runner from a matrix.
    assert fed_by_a_matrix, 'no job reads its runner from a matrix'
    assert findings == [], findings


def test_renovate_reads_every_runner_label_a_matrix_names() -> None:
    """A matrix-fed label is one the github-actions manager never sees.

    That manager reads a label written in `runs-on:` and skips an expression,
    so a label reached through `${{ matrix... }}` would stay on its release
    while every other job moved. The custom manager in `renovate.json5` reads
    the `runner:` key those labels are written under; every label a matrix
    feeds has to be one it reads, in the file it is written in.
    Renovate reads its configuration from the default branch, so nothing on a
    pull request would go red for a label it missed.
    """
    fed: dict[str, list[str]] = {}
    for where, job in _step_running_jobs().items():
        labels, from_matrix = _runner_labels(job, where)
        if from_matrix:
            fed.setdefault(where.split(': ')[0], []).extend(str(label) for label in labels)
    assert fed, 'no job reads its runner from a matrix'

    missed: list[str] = []
    for name, labels in sorted(fed.items()):
        pins = pins_off(renovate_config(), str((GITHUB / name).relative_to(ROOT)))
        read = {f'{pin.name}-{pin.value}' for pin in pins if pin.datasource == RUNNERS}
        missed.extend(f'{name}: {label}' for label in labels if label not in read)
    assert missed == [], f'renovate reads no matrix-fed label here: {missed}'


def test_the_runner_images_rule_outranks_the_github_actions_group() -> None:
    """Order is what keeps the labels written in `runs-on:` in the runner-images group.

    The github-actions manager reads those labels, and the rule matching that
    manager puts every dependency it reads in the `github actions` group;
    `packageRules` apply in order and the last match wins a field, so the rule
    matching the `github-runners` data source has to come after it. Above it,
    those labels go back to the actions group while the matrix-fed ones stay in
    their own, which is two pull requests moving one runner image, and nothing
    on a pull request goes red for it: renovate reads its configuration from
    the default branch.
    """
    rules = renovate_config()['packageRules']

    (actions,) = [index for index, rule in enumerate(rules) if 'github-actions' in rule.get('matchManagers', [])]
    (runners,) = [index for index, rule in enumerate(rules) if rule.get('matchDatasources') == [RUNNERS]]
    assert runners > actions, 'the runner-images rule must follow the github-actions rule'


def test_renovate_keeps_every_bump_of_the_packages_block_up_to_date() -> None:
    """A bump of the recipe's block that falls behind `main` is one the unattended merge drops.

    `main` takes no branch behind it, and `noop-automerge.yml` brings none up
    to date, so a bump it admits has to be one renovate rebases on every
    advance of `main`, which `renovate.json5` asks for on the rule that groups
    the bump. The pins are whatever its managers read in the block, so an SDK
    read by a manager of its own is held here too. A bump that moves a
    requirement of `pyproject.toml` beside the block waits for a reader, and
    is left out. Nothing on a pull request goes red for a bump that is
    missed: it falls behind and waits, with nobody told.
    """
    config = renovate_config()
    project = tomllib.loads((ROOT / 'pyproject.toml').read_text())['project']
    required = {re.split(r'[^\w.-]', requirement, maxsplit=1)[0] for requirement in project['dependencies']}
    recipe = (ROOT / noop_automerge.RECIPE).read_text()
    block = re.search(rf'^{noop_automerge.BLOCK}:\n(?:[ #].*\n|\n)+', recipe, re.MULTILINE)
    assert block is not None, f'{noop_automerge.RECIPE} holds no `{noop_automerge.BLOCK}:`'

    moving = [
        pin for pin in pins_off(config, noop_automerge.RECIPE) if pin.text in block[0] and pin.name not in required
    ]
    assert moving, 'renovate moves nothing of the block alone'

    dropped = [
        pin.name
        for pin in moving
        if merged(config, looked_up(pin, noop_automerge.RECIPE), 'rebaseWhen') != 'behind-base-branch'
    ]
    assert dropped == [], f'renovate leaves the bumps of these behind `main`: {dropped}'


#: How an action from outside this repository is referenced (framework/ci.md
#: §3): by the commit, with the release it resolves to as a trailing comment.
#: The comment is where renovate's pin-digest preset reads the release from,
#: and it rewrites the two together.
PINNED_ACTION = re.compile(r'[\w.-]+/[\w.-]+(?:/[\w./-]+)?@[0-9a-f]{40} # v\S+')
#: A `uses:` naming a path in this repository, which is pinned by being here.
LOCAL_ACTION = re.compile(r'[\'"]?(?:\./|\$/)')
#: Every line that sets a `uses:` key, with what follows it; a comment line
#: starts with `#` and is not one.
USES_LINE = re.compile(r'^[ \t-]*uses:[ \t]*(.*?)[ \t]*$', re.MULTILINE)


def _parsed_uses(path: Path) -> list[object]:
    """Every `uses:` value a workflow's jobs and steps, or an action's steps, set, a step an alias repeats read once."""
    where = github_name(path)
    document = read_workflow(path)
    if path.parent.name == 'workflows':
        jobs = list(workflow_jobs(document, where).values())
    else:
        jobs = [mapping(document.get('runs'), f'{where} runs:')]
    found: list[object] = []
    #: By identity: the YAML read hands every alias the one object its anchor is.
    steps: dict[int, dict[str, object]] = {}
    for job in jobs:
        if 'uses' in job:
            found.append(job['uses'])
        for step in cast('list[object]', job.get('steps', [])):
            steps[id(step)] = mapping(step, f'{where} step')
    return found + [step['uses'] for step in steps.values() if 'uses' in step]


def test_every_action_from_outside_this_repository_is_pinned_by_commit() -> None:
    """A tag is a pointer its publisher can move, and a moved tag runs in a job holding secrets.

    A step owns the runner for every step after it, so a pin only on the step
    that touches a key is the wrong shape: the rule is every `uses:` that is
    not a path in this repository, in the workflows and in the composite
    actions alike. The comment has to be read off the file's text, which the
    YAML read drops, so the two reads are held to the same count: a `uses:`
    written in a form the line read misses fails that count instead of
    escaping it.
    """
    findings: list[str] = []
    external = 0
    for path in workflows_and_actions():
        written = [found.group(1) for found in USES_LINE.finditer(path.read_text())]
        parsed = _parsed_uses(path)
        if len(written) != len(parsed):
            findings.append(f'{github_name(path)}: {len(parsed)} uses: keys, {len(written)} read off its lines')
        for value in written:
            if LOCAL_ACTION.match(value):
                continue
            external += 1
            if not PINNED_ACTION.fullmatch(value):
                findings.append(f'{github_name(path)}: uses: {value}')

    # A read that stopped finding them would pass the loop above on nothing.
    assert external, 'no action from outside this repository was found'
    assert findings == [], f'not pinned as `<action>@<commit> # v<release>`: {findings}'


#: The composite action that installs tools, dependencies and Pulumi plugins for a stack job.
STACK_TOOLS_ACTION = './.github/actions/stack-tools'
#: The external action that installs mise and its tools.
MISE_ACTION_PREFIX = 'jdx/mise-action@'
#: The external action that restores and saves the Actions cache.
CACHE_ACTION_PREFIX = 'actions/cache@'


def _job_environments(job: dict[str, object], workflow: dict[str, object], where: str) -> set[str]:
    """Every Environment name `job` can run in across its matrix rows.

    A job whose matrix is written as an expression (`fromJSON(...)`) cannot be
    expanded statically; such a job is permitted only in a pull-request-only
    workflow, which can never hold `PHYSICAL_ENVIRONMENTS`.
    """
    environment = job.get('environment')
    if environment is None:
        return set()
    if isinstance(environment, dict):
        environment = cast('dict[str, object]', environment).get('name')
    rows = _matrix_rows(job, where)
    if rows is None:
        text = str(environment)
        if '${{' not in text:
            return {text}
        assert workflow_triggers(workflow) <= PULL_REQUEST_EVENTS, (
            f'{where}: environment {text!r} depends on an unread matrix outside a pull-request-only workflow'
        )
        return set()
    return {_resolved(environment, row, where) for row in rows}


def _cache_input_is_false(step: dict[str, object], where: str) -> bool:
    """Whether a step passes `cache: false` (boolean or string) in its `with:` block."""
    inputs = mapping(step.get('with', {}), f'{where} with:')
    value = inputs.get('cache')
    return value is False or (isinstance(value, str) and value.strip().lower() == 'false')


def test_only_physical_environment_jobs_deny_the_actions_cache() -> None:
    """Jobs in `physical` or `physical-plan` deny the Actions cache; non-physical workflows allow it.

    Every job whose resolved Environment (including matrix rows) is in
    `slots.PHYSICAL_ENVIRONMENTS` declares `cache-mode: none`, passes
    `cache: false` to `stack-tools` / `jdx/mise-action`, and runs no
    `actions/cache` step directly (threat-model.md §2.5). Every other
    workflow and job omits `cache-mode: none` and allows the Actions cache.
    """
    physical_envs = frozenset(slots.PHYSICAL_ENVIRONMENTS)
    workflows = {
        github_name(path): read_workflow(path) for path in workflows_and_actions() if path.parent.name == 'workflows'
    }
    assert workflows

    workflow_denying = [name for name, workflow in workflows.items() if workflow.get('cache-mode') == 'none']
    assert workflow_denying == [], f'workflows setting workflow-level cache-mode: none: {workflow_denying}'

    physical_jobs: list[str] = []
    non_physical_jobs: list[str] = []
    findings: list[str] = []
    for wf_name, workflow in sorted(workflows.items()):
        for job_name, job in workflow_jobs(workflow, wf_name).items():
            if 'uses' in job:
                continue
            where = f'{wf_name}: {job_name}'
            envs = _job_environments(job, workflow, where)
            steps = _steps(job, where)
            cache_steps = [
                step
                for step in steps
                if step.get('uses') == STACK_TOOLS_ACTION or str(step.get('uses', '')).startswith(MISE_ACTION_PREFIX)
            ]
            direct_cache_steps = [step for step in steps if str(step.get('uses', '')).startswith(CACHE_ACTION_PREFIX)]
            if envs & physical_envs:
                physical_jobs.append(where)
                if not envs <= physical_envs:
                    findings.append(f'{where}: mixes physical and non-physical environments {sorted(envs)}')
                if job.get('cache-mode') != 'none':
                    findings.append(f'{where}: physical job missing job-level cache-mode: none')
                for step in cache_steps:
                    if not _cache_input_is_false(step, where):
                        findings.append(f'{where}: {step.get("uses")} does not pass cache: false')
                for step in direct_cache_steps:
                    findings.append(f'{where}: physical job uses {step.get("uses")} directly')
            else:
                non_physical_jobs.append(where)
                if job.get('cache-mode') == 'none':
                    findings.append(f'{where}: non-physical job sets cache-mode: none')
                for step in cache_steps:
                    if _cache_input_is_false(step, where):
                        findings.append(f'{where}: non-physical job passes cache: false to {step.get("uses")}')

    # The composite action itself: its cache steps are gated on `inputs.cache == 'true'`, and the mise action keeps none.
    stack_tools = read_workflow(GITHUB / 'actions' / 'stack-tools' / 'action.yml')
    stack_tools_steps = _steps(mapping(stack_tools.get('runs'), 'stack-tools runs:'), 'stack-tools')
    cache_action_steps = [
        step for step in stack_tools_steps if str(step.get('uses', '')).startswith(CACHE_ACTION_PREFIX)
    ]
    assert cache_action_steps, 'stack-tools has no actions/cache step'
    for step in cache_action_steps:
        if str(step.get('if', '')).strip() != "inputs.cache == 'true'":
            findings.append(f'stack-tools {step.get("name")}: actions/cache step is not gated on inputs.cache')
    (mise_step,) = [step for step in stack_tools_steps if str(step.get('uses', '')).startswith(MISE_ACTION_PREFIX)]
    if not _cache_input_is_false(mise_step, 'stack-tools jdx/mise-action'):
        findings.append('stack-tools: jdx/mise-action does not pass cache: false, so a physical job would restore one')

    # Positive controls: both physical and non-physical jobs were read.
    assert {
        'workflows/deploy.yml: plan-physical',
        'workflows/deploy.yml: up-physical',
        'workflows/drift.yml: drift-physical',
    } <= set(physical_jobs), physical_jobs
    assert non_physical_jobs, 'no non-physical jobs found'
    assert findings == [], findings


#: The step of `stack-tools` that makes the Python environment, and exports what keeps it as it was made.
ENVIRONMENT_STEP = 'Install the tools and the Python environment'


def test_no_later_command_adds_to_the_environment_stack_tools_made(tmp_path: Path) -> None:
    """Under what `stack-tools` exports, `uv sync --inexact` asks for the runtime packages from outside and no more.

    Pulumi's language host runs that sync of its own ahead of every program
    (`Command` in the pinned CLI's `sdk/python/toolchain/uv.go`) and prints
    nothing of it. With uv's defaults it installs the `dev` group on every run,
    and builds this repository's own packages again, whose files a checkout has
    just written. The step runs against a `mise` that does nothing, and the
    sync, as a dry run, against an environment that holds no package.

    A `uv run` of a later step syncs as well, and builds those packages
    whatever keeps them out of a `uv sync`. Here it runs offline over the same
    environment, where a sync of its own finds no package and fails.
    """
    action = read_workflow(GITHUB / 'actions' / 'stack-tools' / 'action.yml')
    steps = _steps(mapping(action.get('runs'), 'stack-tools runs:'), 'stack-tools')
    (step,) = [step for step in steps if step.get('name') == ENVIRONMENT_STEP]
    bin_dir = _stand_ins_on_path(tmp_path, {'mise': '#!/bin/sh\n'})
    exported = tmp_path / 'github_env'
    written = process_sessions.run(
        ['bash', '--noprofile', '--norc', '-eo', 'pipefail', '-c', str(step['run'])],
        cwd=ROOT,
        env={
            'HOME': str(tmp_path),
            'PATH': f'{bin_dir}{os.pathsep}{os.environ["PATH"]}',
            'TOOLS': 'uv',
            'MOUNTED': 'true',
            'GITHUB_ENV': str(exported),
        },
        text=True,
        timeout=60,
    )
    assert written.returncode == 0, written.stdout + written.stderr

    def uv(variables: Mapping[str, str], *command: str) -> tuple[int, str]:
        done = process_sessions.run(
            ['uv', *command],
            cwd=ROOT,
            env={
                'HOME': str(tmp_path),
                'PATH': os.environ['PATH'],
                'UV_OFFLINE': '1',
                'UV_PYTHON': sys.executable,
                'UV_PROJECT_ENVIRONMENT': str(tmp_path / 'environment'),
                **variables,
            },
            text=True,
            timeout=60,
        )
        return done.returncode, cast('str', done.stdout) + cast('str', done.stderr)

    def wanted(variables: Mapping[str, str]) -> set[str]:
        status, output = uv(variables, 'sync', '--inexact', '--dry-run')
        assert status == 0, output
        return set(re.findall(r'^ \+ ([\w.-]+)(?:==| @ )', output, re.M))

    exports = dict(line.split('=', 1) for line in exported.read_text().splitlines())
    bare = wanted({})
    kept = wanted(exports)

    project = tomllib.loads((ROOT / 'pyproject.toml').read_text())
    unwanted = {'kluster', *project['tool']['uv']['sources'], 'pytest', 'ruff'}
    # Without the variables the sync wants them all, so their absence below is the variables' doing.
    assert unwanted <= bare, bare
    assert 'pulumi' in kept, kept
    assert kept & unwanted == set(), kept & unwanted

    status, output = uv(exports, 'run', 'python', '-c', 'pass')
    assert status == 0, output


CHECKS = GITHUB / 'workflows' / 'checks.yml'
#: One job's own result, as an expression reads it.
NEEDED_RESULT = re.compile(r'\$\{\{ needs\.([\w-]+)\.result \}\}')
#: Tools pinned in `mise.toml` for workstation workflows alone, omitted from
#: `checks.yml`'s test jobs. Adding a pin to `mise.toml` or `mise.ci.toml`
#: fails `test_checks_scopes_every_mise_install` until it is added to the test
#: jobs' `install_args` or classified here.
WORKSTATION_ONLY_TOOLS = frozenset({'cmctl', 'doggo', 'gh'})


def test_checks_scopes_every_mise_install() -> None:
    """Every `jdx/mise-action` step in `checks.yml` scopes its tools via `install_args` with auto-install off.

    Without `install_args`, `static` and `prose` install the whole toolchain;
    without `MISE_EXEC_AUTO_INSTALL=false`, later `mise x -- ...` calls install
    the omitted tools anyway (framework/ci.md §3). Classifying every tool in
    `mise.toml` and `mise.ci.toml` against `tests-*` keeps a newly added pin
    from drifting out of sync with the suite's install list.
    """
    document = read_workflow(CHECKS)
    workflow_env = mapping(document.get('env', {}), 'checks.yml env:')
    jobs = workflow_jobs(document, 'checks.yml')
    mise_tools = set(tomllib.loads((ROOT / 'mise.toml').read_text())['tools'])
    mise_ci_tools = set(tomllib.loads((ROOT / 'mise.ci.toml').read_text())['tools'])

    assert mise_tools >= WORKSTATION_ONLY_TOOLS, (
        f'WORKSTATION_ONLY_TOOLS names tools absent from mise.toml: {sorted(WORKSTATION_ONLY_TOOLS - mise_tools)}'
    )

    scoped: dict[str, set[str]] = {}
    for name, job in jobs.items():
        if 'uses' in job:
            continue
        mise_steps = [
            step
            for step in _steps(job, f'checks.yml: {name}')
            if str(step.get('uses', '')).startswith(MISE_ACTION_PREFIX)
        ]
        if not mise_steps:
            continue
        assert len(mise_steps) == 1, f'checks.yml: {name} has {len(mise_steps)} jdx/mise-action steps'
        effective_env = {**workflow_env, **mapping(job.get('env', {}), f'checks.yml: {name} env:')}
        assert effective_env.get('MISE_EXEC_AUTO_INSTALL') == 'false', (
            f'checks.yml: {name} runs jdx/mise-action without MISE_EXEC_AUTO_INSTALL=false'
        )
        inputs = mapping(mise_steps[0].get('with', {}), f'checks.yml: {name} jdx/mise-action with:')
        raw_args = inputs.get('install_args')
        assert isinstance(raw_args, str) and raw_args.strip(), (
            f'checks.yml: {name} jdx/mise-action step must set non-empty install_args'
        )
        listed = raw_args.split()
        assert len(listed) == len(set(listed)), f'checks.yml: {name} install_args repeats a tool: {listed}'
        tools = set(listed)
        declared = mise_tools | mise_ci_tools if effective_env.get('MISE_ENV') == 'ci' else mise_tools
        unknown = sorted(tools - declared)
        assert not unknown, f'checks.yml: {name} install_args names undeclared tools: {unknown}'
        scoped[name] = tools

    test_jobs = sorted(name for name in scoped if name.startswith('tests-'))
    assert test_jobs, 'checks.yml has no tests-* job running jdx/mise-action'
    assert set(scoped) == {'static', 'prose', *test_jobs}, sorted(scoped)
    assert scoped['static'] == {'uv'}
    assert scoped['prose'] == {'uv', 'github:ltex-plus/ltex-ls-plus'}
    expected_test_tools = (mise_tools | mise_ci_tools) - WORKSTATION_ONLY_TOOLS
    for name in test_jobs:
        assert scoped[name] == expected_test_tools, (
            f'checks.yml: {name} install_args drifted: '
            f'missing={sorted(expected_test_tools - scoped[name])}, '
            f'extra={sorted(scoped[name] - expected_test_tools)}'
        )


def test_stack_tools_and_its_callers_omit_postgres_and_declare_known_tools() -> None:
    """`stack-tools` and every workflow step calling it omit `postgres` and name only tools pinned in `mise.toml`.

    Lock release runs through `psycopg[binary]`, so no deploy, preview, drift,
    or noop-automerge job needs the `postgres` (`conda:postgresql`) mise pin.
    """
    mise_tools = set(tomllib.loads((ROOT / 'mise.toml').read_text())['tools'])
    action = read_workflow(GITHUB / 'actions' / 'stack-tools' / 'action.yml')
    inputs = mapping(action.get('inputs'), 'stack-tools inputs:')
    tools_input = mapping(inputs.get('tools'), 'stack-tools inputs.tools:')
    raw_default = tools_input.get('default')
    assert isinstance(raw_default, str) and raw_default.strip(), 'stack-tools inputs.tools.default must be non-empty'
    default_listed = raw_default.split()
    assert len(default_listed) == len(set(default_listed)), f'stack-tools default repeats a tool: {default_listed}'
    default_tools = set(default_listed)
    assert default_tools <= mise_tools, (
        f'stack-tools default names undeclared tools: {sorted(default_tools - mise_tools)}'
    )
    assert 'postgres' not in default_tools, f'stack-tools default still includes postgres: {default_listed}'

    action_steps = _steps(mapping(action.get('runs'), 'stack-tools runs:'), 'stack-tools')
    (mise_step,) = [step for step in action_steps if str(step.get('uses', '')).startswith(MISE_ACTION_PREFIX)]
    mise_inputs = mapping(mise_step.get('with', {}), 'stack-tools jdx/mise-action with:')
    action_tools = str(mise_inputs.get('install_args', '')).split()
    assert action_tools, 'stack-tools jdx/mise-action names no tool, so it installs every one in mise.toml'
    assert set(action_tools) <= default_tools, (
        f'stack-tools jdx/mise-action installs {action_tools}, not all of them in the tools input: {default_listed}'
    )
    auto_install_export = re.compile(
        r"""^\s*echo\s+['"]?MISE_EXEC_AUTO_INSTALL=false['"]?\s*>>\s*['"]?\$GITHUB_ENV['"]?\s*$""",
        re.M,
    )
    export_steps = [
        index
        for index, step in enumerate(action_steps)
        if isinstance(run := step.get('run'), str) and auto_install_export.search(run)
    ]
    assert export_steps, 'stack-tools does not export MISE_EXEC_AUTO_INSTALL=false to $GITHUB_ENV'
    bare_mise = re.compile(r'^\s*(?!#).*\bmise\s+x\s+--', re.M)
    bare_mise_steps = [
        index
        for index, step in enumerate(action_steps)
        if isinstance(run := step.get('run'), str) and bare_mise.search(run)
    ]
    assert all(export_steps[0] < index for index in bare_mise_steps), (
        'stack-tools runs `mise x --` before exporting MISE_EXEC_AUTO_INSTALL=false to $GITHUB_ENV'
    )

    callers: list[str] = []
    findings: list[str] = []
    for path in workflows_and_actions():
        if path.parent.name != 'workflows':
            continue
        for name, job in workflow_jobs(read_workflow(path), github_name(path)).items():
            if 'uses' in job:
                continue
            where = f'{github_name(path)}: {name}'
            for step in _steps(job, where):
                if step.get('uses') != STACK_TOOLS_ACTION:
                    continue
                callers.append(where)
                step_with = mapping(step.get('with', {}), f'{where} stack-tools with:')
                if 'tools' not in step_with:
                    continue
                raw = step_with['tools']
                if not isinstance(raw, str) or not raw.strip():
                    findings.append(f'{where}: stack-tools tools input must be a non-empty string, got {raw!r}')
                    continue
                listed = raw.split()
                if len(listed) != len(set(listed)):
                    findings.append(f'{where}: stack-tools tools repeats a tool: {listed}')
                tools = set(listed)
                unknown = sorted(tools - mise_tools)
                if unknown:
                    findings.append(f'{where}: stack-tools tools names undeclared tools: {unknown}')
                if 'postgres' in tools:
                    findings.append(f'{where}: stack-tools tools still includes postgres: {listed}')

    assert {
        'workflows/deploy.yml: plan-physical',
        'workflows/deploy.yml: up-physical',
        'workflows/deploy.yml: up-dns',
        'workflows/drift.yml: drift-physical',
        'workflows/preview.yml: preview',
    } <= set(callers), callers
    assert findings == [], findings


def test_the_parts_of_the_suite_are_the_whole_of_it() -> None:
    """A module whose part no job runs is a module CI never runs, and nothing else says so."""
    workflow = read_workflow(CHECKS)
    parts = [
        mapping(job.get('env'), f'{name} env:')['PART']
        for name, job in workflow_jobs(workflow, 'checks.yml').items()
        if any('--part "$PART/$PARTS"' in str(step.get('run')) for step in _steps(job, name))
    ]

    assert parts, 'no job of checks.yml runs a part of the suite'
    assert sorted(cast('list[int]', parts)) == list(range(cast('int', mapping(workflow.get('env'), 'env:')['PARTS'])))


# `abandoned` is what GitHub gives a job no runner took, though its documentation does not list it.
@pytest.mark.parametrize('result', ['success', 'failure', 'cancelled', 'skipped', 'abandoned', ''])
def test_the_required_context_passes_only_when_every_job_of_the_gate_succeeded(tmp_path: Path, result: str) -> None:
    """A job of the gate that `checks` does not need, or whose result it lets by, reports and never blocks.

    `result` is each job's in turn, with every other a success. A required
    context whose job is skipped counts as passed, so the condition is held to
    run the job whatever the ones it needs came to. No job of the gate is a
    matrix, whose one result stands for jobs that can disagree.
    """
    jobs = workflow_jobs(read_workflow(CHECKS), 'checks.yml')
    verdict = jobs['checks']
    needed = set(_needs(verdict))
    assert needed == set(jobs) - {'checks', 'alert'}
    assert [name for name in needed if 'strategy' in jobs[name]] == []

    condition = Condition(str(verdict.get('if', '')), 'checks.yml checks')
    assert condition.runs({'github.event_name': 'pull_request'}, succeeded=result == 'success')

    (step,) = _steps(verdict, 'checks.yml checks')
    env = mapping(step.get('env'), 'checks.yml checks env:')
    for name in needed:

        def as_ended(read: re.Match[str], bad: str = name) -> str:
            return result if read.group(1) == bad else 'success'

        done = process_sessions.run(
            ['bash', '-e', '-c', str(step['run'])],
            cwd=tmp_path,
            env=os.environ | {key: NEEDED_RESULT.sub(as_ended, str(value)) for key, value in env.items()},
            timeout=PLAN_STEP_TIMEOUT,
        )
        assert (done.returncode == 0) == (result == 'success'), f'{name} ended {result!r}'


ZEROTIER = GITHUB / 'actions' / 'zerotier' / 'action.yml'
#: The data source the ZeroTier release is read through, by a custom manager
#: in `renovate.json5`: the one `deb` source there is.
ZEROTIER_DATASOURCE = 'deb'


def _zerotier_install() -> tuple[dict[str, str], str]:
    """The composite action's install step: its environment and its script."""
    runs = mapping(read_workflow(ZEROTIER).get('runs'), 'zerotier runs:')
    steps = [mapping(step, 'zerotier step') for step in cast('list[object]', runs.get('steps'))]
    (install,) = (step for step in steps if step.get('name') == 'Install ZeroTier')
    env = mapping(install.get('env'), 'the ZeroTier install env:')
    return {key: str(value) for key, value in env.items()}, str(install.get('run'))


def _install_flags(run: str) -> tuple[list[str], dict[str, str]]:
    """Leading command words and `--flag value` pairs of the ZeroTier install step's script."""
    words = shlex.split(run)
    flags: dict[str, str] = {}
    position = words.index('install')
    head = words[: position + 1]
    index = position + 1
    while index + 1 < len(words):
        if words[index].startswith('--'):
            flags[words[index]] = words[index + 1]
            index += 2
        else:
            index += 1
    return head, flags


def test_zerotier_is_a_pinned_release_signed_by_a_pinned_key() -> None:
    """What the CI member runs moves only by a pull request, whatever happens on ZeroTier's host.

    The action pins both the package release and the repository signing key's
    primary fingerprint, and hands both with the suite, repository URL and
    deadline to `zt_reading.py install` under isolated stdlib `python3 -I -S`.
    """
    env, run = _zerotier_install()

    version = env['ZEROTIER_VERSION']
    assert re.fullmatch(r'\d+\.\d+\.\d+(?:-\d+)?', version), f'ZeroTier is not pinned to a release: {version!r}'
    assert re.fullmatch(r'[0-9A-F]{40}', env.get('ZEROTIER_KEY_FINGERPRINT', '')), (
        'no signing-key fingerprint is pinned'
    )
    script = env.get('ZT_READING', '').replace('${{ github.action_path }}', str(ZEROTIER.parent))
    assert Path(script).resolve() == (ROOT / 'src' / 'kluster' / 'scripts' / 'zt_reading.py').resolve()

    head, flags = _install_flags(run)
    assert head == ['python3', '-I', '-S', '$ZT_READING', 'install'], head
    assert flags['--version'] == '$ZEROTIER_VERSION'
    assert flags['--suite'] == '$ZEROTIER_SUITE'
    assert flags['--fingerprint'] == '$ZEROTIER_KEY_FINGERPRINT'
    assert flags['--deadline'] == '$DEADLINE'
    assert flags.get('--repo', '').startswith('https://')


#: The record of the vendored ZeroTier rule compiler `test_flow_rules_compile`
#: runs over the overlay's flow rules.
RULE_COMPILER = Path(__file__).parent / 'vendor' / 'zerotier-rule-compiler' / 'source.toml'


def test_the_rule_compiler_is_the_release_the_ci_member_runs() -> None:
    """The flow rules are compiled by the release this installation runs, and move with it.

    Renovate moves the action's release and nothing else; the vendored
    compiler is taken again by hand, as `source.toml` says. So the pull request
    that moves the release is red here until the compiler it vendors is the
    same release's.
    """
    env, _ = _zerotier_install()
    vendored = tomllib.loads(RULE_COMPILER.read_text())['version']

    assert vendored == env['ZEROTIER_VERSION'], (
        f'the vendored rule compiler is {vendored} and the CI member installs {env["ZEROTIER_VERSION"]}; '
        f'take it again from the new tag as {RULE_COMPILER.relative_to(ROOT)} says'
    )


def test_renovate_reads_the_zerotier_release_for_the_suite_the_action_installs_from() -> None:
    """Renovate reads the release off the package index of the suite the action installs it from.

    Its registry URL is written in `renovate.json5` and the suite in the
    action, two spellings of one repository: apart, renovate would offer a
    release the runner's repository does not carry. Renovate reads its
    configuration from the default branch, so nothing on a pull request would
    go red for a pattern that stopped matching.
    """
    env, run = _zerotier_install()
    read = pins_off(renovate_config(), str(ZEROTIER.relative_to(ROOT)))
    (pin,) = [pin for pin in read if pin.datasource == ZEROTIER_DATASOURCE]
    assert pin.value == env['ZEROTIER_VERSION']

    assert pin.registry is not None
    url = urlsplit(pin.registry)
    suite = env['ZEROTIER_SUITE']
    assert parse_qs(url.query)['suite'] == [suite]
    _, flags = _install_flags(run)
    assert flags.get('--suite') == '$ZEROTIER_SUITE'
    repo = flags.get('--repo')
    assert repo is not None, 'the install names no repository URL for the suite the action pins'
    assert repo.replace('${ZEROTIER_SUITE}', suite) == f'{url.scheme}://{url.netloc}{url.path}'


#: How a step names the composite action that joins the overlay.
JOIN_ACTION = './.github/actions/zerotier'
#: A value that is a matrix property and nothing else.
MATRIX_VALUE = re.compile(r'^\$\{\{\s*matrix\.([\w-]+)\s*\}\}$')
#: The two step conditions a join is written under: a matrix property compared
#: with a literal, and a matrix property read as a flag.
MATRIX_EQUALS = re.compile(r"^matrix\.([\w-]+) == '([^']*)'$")
MATRIX_FLAG = re.compile(r'^matrix\.([\w-]+)$')


#: An expression anywhere in a value.
EXPRESSION = re.compile(r'\$\{\{.*?\}\}')


@dataclass(frozen=True)
class Concurrency:
    """A `concurrency` block as one matrix combination makes it.

    `group` is the group's name as GitHub compares it, without regard to
    case, and empty for a block that is absent. A part of it this read cannot
    evaluate -- an expression other than a matrix property the combination
    carries -- stays in it as written and stands for any text (`enters`).
    `cancels` is whether the block may cancel what is in progress, an
    expression counting as one that may. `queue` is the `queue` value as
    written, empty where the block leaves it out.
    """

    group: str
    cancels: bool
    queue: str

    @property
    def literal(self) -> bool:
        """Whether the group's name is known whole."""
        return '${{' not in self.group

    def enters(self, group: str) -> bool:
        """Whether this block's group can be `group`, an unread expression matching any text."""
        if not self.group:
            return False
        pattern = ''.join(
            '.*' if EXPRESSION.fullmatch(part) else re.escape(part) for part in re.split(r'(\$\{\{.*?\}\})', self.group)
        )
        return re.fullmatch(pattern, group.casefold()) is not None


def _concurrency(block: object, row: dict[str, object] | None) -> Concurrency:
    """A `concurrency` block, workflow- or job-level, in one matrix combination, in either shape GitHub takes it.

    `row` is `None` where the combination cannot be read, which leaves every
    matrix property unread.
    """
    if block is None:
        return Concurrency('', cancels=False, queue='')
    if not isinstance(block, dict):
        block = {'group': block}
    block = cast('dict[str, object]', block)

    def matrix(reference: re.Match[str]) -> str:
        if row is None or reference.group(1) not in row:
            return reference.group(0)
        return str(row[reference.group(1)])

    group = MATRIX_REFERENCE.sub(matrix, str(block.get('group', ''))).casefold()
    cancels = block.get('cancel-in-progress', False)
    return Concurrency(group, cancels=cancels is not False, queue=str(block.get('queue', '')))


@dataclass(frozen=True)
class Join:
    """One way a job can join the overlay: where, in which Environment, what it routes, and what it waits for.

    `wait_for` holds the targets every one of which has to answer, and
    `wait_for_any` the targets the first answer among which ends their wait.
    """

    where: str
    environment: str
    routes: str
    wait_for: str
    wait_for_any: str
    #: The job-level concurrency group the job enters in this combination.
    concurrency: Concurrency


def _matrix_rows(job: dict[str, object], where: str) -> list[dict[str, object]] | None:
    """Every combination a job's matrix runs, or `None` for a matrix with an axis written as an expression.

    Axes and `include` entries are read, but not both in one matrix: GitHub
    merges an `include` entry into the combinations it matches, which no join
    here relies on, so a matrix that mixes them is refused rather than read
    wrongly.
    """
    strategy = job.get('strategy')
    if strategy is None:
        return [{}]
    matrix = mapping(strategy, f'{where} strategy:').get('matrix')
    if not isinstance(matrix, dict):
        return None
    matrix = cast('dict[str, object]', matrix)
    include = [mapping(entry, f'{where} include entry') for entry in cast('list[object]', matrix.get('include', []))]
    axes = {key: values for key, values in matrix.items() if key not in {'include', 'exclude'}}
    # An axis written as an expression (`fromJSON(...)`) has no values to read.
    if not all(isinstance(values, list) for values in axes.values()):
        return None
    assert not (axes and include), f'{where}: a matrix with both axes and include entries is not read here'
    if include:
        return include
    rows: list[dict[str, object]] = [{}]
    for key, values in axes.items():
        rows = [row | {key: value} for row in rows for value in cast('list[object]', values)]
    return rows


def _resolved(value: object, row: dict[str, object], where: str) -> str:
    """A step or job value as one matrix combination makes it."""
    text = '' if value is None else str(value)
    if reference := MATRIX_VALUE.match(text):
        assert reference.group(1) in row, f'{where}: matrix.{reference.group(1)} is not in {row}'
        return str(row[reference.group(1)])
    assert '${{' not in text, f'{where}: {text!r} is an expression this case does not read'
    return text


def _joins() -> list[Join]:
    """Every join any workflow can make, one per matrix combination its step runs in."""
    joins: list[Join] = []
    for where, job in sorted(_step_running_jobs().items()):
        steps = [mapping(step, f'{where} step') for step in cast('list[object]', job.get('steps', []))]
        for step in steps:
            if step.get('uses') != JOIN_ACTION:
                continue
            rows = _matrix_rows(job, where)
            condition = step.get('if')
            if isinstance(condition, str) and (equals := MATRIX_EQUALS.match(condition)):
                key, value = equals.groups()
                only: dict[str, object] = {key: value}
                rows = [only] if rows is None else [row for row in rows if str(row.get(key)) == value]
            elif isinstance(condition, str) and (flag := MATRIX_FLAG.match(condition)):
                assert rows is not None, f'{where}: a join under {condition!r} over a matrix this case cannot read'
                rows = [row for row in rows if row.get(flag.group(1)) is True]
            else:
                assert condition is None, f'{where}: a join under {condition!r}, a condition this case does not read'
                assert rows is not None, f'{where}: a join over a matrix this case cannot read'
            # A join no combination runs would leave the step unread.
            assert rows, f'{where}: no matrix combination runs its join under {condition!r}'
            environment = job.get('environment')
            if isinstance(environment, dict):
                environment = cast('dict[str, object]', environment).get('name')
            inputs = mapping(step.get('with', {}), f'{where} join with:')
            joins.extend(
                Join(
                    where,
                    _resolved(environment, row, where),
                    _resolved(inputs.get('routes'), row, where),
                    _resolved(inputs.get('wait_for'), row, where),
                    _resolved(inputs.get('wait_for_any'), row, where),
                    _concurrency(job.get('concurrency'), row),
                )
                for row in rows
            )
    return joins


def _routes(text: str) -> set[tuple[IPv4Network, IPv4Address]]:
    """A join's `routes` input as the action reads it: one `<target> via <next hop>` per line."""
    routes: set[tuple[IPv4Network, IPv4Address]] = set()
    for line in text.splitlines():
        if not line.strip():
            continue
        target, word, hop = line.split()
        assert word == 'via', line
        routes.add((IPv4Network(target), IPv4Address(hop)))
    return routes


def test_a_physical_join_waits_for_every_shell_it_dials_and_a_dns_join_routes_to_and_waits_for_the_resolvers() -> None:
    """Which identity a job joins with decides what its join routes and waits on.

    The identity is the Environment's secret, so the Environment decides it
    (`slots.ZEROTIER_PHYSICAL`, `slots.ZEROTIER_DNS`). A `physical` run dials
    two members over the overlay: the gateway's shell, which the device-files
    push connects to, and the homelab host's, which the libvirt provider
    connects to. The flow rules can drop a fresh member's first packets to
    each peer (physical/gateway.md §2.3), so its join waits for both shells,
    every one of them; the gateway's readiness line is where §2.4 there reads
    items 4 and 7. It dials members only, and installs no route.

    A `dns` run dials the resolvers' APIs at their container-VLAN addresses,
    which the network carries no route to: a route only one run needs is that
    run's own (framework/ci.md §2). So its join installs a host route to each
    resolver the census lists, via the gateway, and nothing wider -- a route
    the census lacks would be one the flow rules drop anyway, and a resolver
    left out one the run cannot reach -- and waits for those same APIs, any
    one answering. Held against the resolver census, the API port, and the
    gateway's and the homelab host's overlay addresses, which the workflows
    spell as text no import reaches.
    """
    joins = _joins()
    physical = [join for join in joins if join.environment in slots.ZEROTIER_PHYSICAL]
    dns = [join for join in joins if join.environment in slots.ZEROTIER_DNS]

    # A read that stopped finding either kind would pass on nothing.
    assert physical, 'no job joins with the physical identity'
    assert dns, 'no job joins with the dns identity'
    # An Environment holding neither identity has nothing to join with.
    assert [join for join in joins if join not in physical + dns] == []
    homelab = conventions.overlay.member(conventions.overlay.MEMBER_HOMELAB).address
    shells = {f'{conventions.overlay.UDM}:{SSH_PORT}', f'{homelab}:{SSH_PORT}'}
    assert [join.where for join in physical if set(join.wait_for.split()) != shells] == []
    assert [join.where for join in physical if join.wait_for_any.strip()] == []
    assert [join for join in physical if join.routes.strip()] == []

    resolvers = [resolver.address for resolver in conventions.gateway.RESOLVERS]
    routes = {(IPv4Network(f'{address}/32'), conventions.overlay.UDM) for address in resolvers}
    apis = {f'{address}:{conventions.gateway.ADGUARD_API_PORT}' for address in resolvers}
    assert [join.where for join in dns if _routes(join.routes) != routes] == []
    assert [join.where for join in dns if set(join.wait_for_any.split()) != apis] == []
    assert [join.where for join in dns if join.wait_for.strip()] == []


def _identity(environment: str) -> tuple[str, ...]:
    """The identity a job in `environment` joins with, as the Environments that carry it."""
    (identity,) = [carriers for carriers in (slots.ZEROTIER_PHYSICAL, slots.ZEROTIER_DNS) if environment in carriers]
    return identity


def test_a_joining_job_takes_its_identitys_one_group_and_no_other_identity_shares_it() -> None:
    """The lock that keeps an identity live in one job at a time is a group named for the identity.

    ZeroTier maps a member to one endpoint at a time, and the jobs that join
    with one identity sit in different workflows, so the lock is a job-level
    group, which is repository-wide (framework/ci.md §2). Held as relations
    rather than names: every combination a join runs in enters a job-level
    group; every join with one identity enters the same one; and no two
    identities share a group, which would serialize one against the other for
    nothing.
    """
    joins = _joins()
    # A read that stopped finding joins would pass on nothing.
    assert joins, 'no job joins the overlay'

    assert [join.where for join in joins if not join.concurrency.group] == []
    # A group this read cannot name could be any identity's.
    assert [join.where for join in joins if not join.concurrency.literal] == []
    groups: dict[tuple[str, ...], set[str]] = {}
    for join in joins:
        groups.setdefault(_identity(join.environment), set()).add(join.concurrency.group)
    assert {identity: entered for identity, entered in groups.items() if len(entered) != 1} == {}
    entered = [group for each in groups.values() for group in each]
    assert len(set(entered)) == len(entered), groups


#: The `queue` value that keeps up to GitHub's ceiling of entries pending in a
#: group rather than one, which a newer entry cancels.
QUEUE_MAX = 'max'


def _group_entries() -> list[tuple[str, Concurrency]]:
    """Every group any workflow or job enters, one per matrix combination where it can be read, with where.

    A workflow's own group is read beside its jobs', and a job that calls a
    reusable workflow beside a job that runs steps: each is an entrant of
    the group it names. A matrix this read cannot expand leaves the matrix
    properties in the group unread.
    """
    entries: list[tuple[str, Concurrency]] = []
    for path in workflows_and_actions():
        if path.parent.name != 'workflows':
            continue
        workflow = read_workflow(path)
        if 'concurrency' in workflow:
            entries.append((github_name(path), _concurrency(workflow['concurrency'], {})))
        for name, job in workflow_jobs(workflow, github_name(path)).items():
            if 'concurrency' not in job:
                continue
            where = f'{github_name(path)}: {name}'
            rows: list[dict[str, object]] | list[None] = _matrix_rows(job, where) or [None]
            entries.extend((where, _concurrency(job['concurrency'], row)) for row in rows)
    return entries


def test_every_group_a_joining_job_enters_queues() -> None:
    """A group delays a joining job and never cancels it.

    With GitHub's default, a group keeps one pending entry and a newer one
    cancels it, and a cancelled job is neither success nor failure: a deploy
    job cancelled that way silently does not apply, and a drift check silently
    does not run (framework/ci.md §2). `queue: max` keeps the pending entries
    in order instead. Held for every entry of every such group, a job that
    does not join included, since one entry that cancels is enough to cancel
    the joining job pending beside it. A workflow's own group is an entrant
    too, group names compare without regard to case, as GitHub compares
    them, and a group this read cannot name counts as an entrant of every
    group it could be.
    """
    joining = {join.concurrency.group for join in _joins()}
    entries = [(where, entry) for where, entry in _group_entries() if any(entry.enters(group) for group in joining)]

    # A read that stopped finding the groups would pass on nothing.
    assert entries, 'no job enters a group a joining job enters'
    failing = [(where, entry) for where, entry in entries if entry.queue != QUEUE_MAX or entry.cancels]
    # A group this read cannot name whole is read as entering each joining
    # group its literal text admits, whatever it evaluates to on the forge.
    assert [where for where, entry in failing if not entry.literal] == [], (
        'a group this read cannot name whole counts as an entrant of each joining group its literal text admits: '
        'give it a literal prefix no joining group shares, or queue it'
    )
    assert [where for where, _ in failing] == []


#: The events that run a workflow for a pull request.
PULL_REQUEST_EVENTS = frozenset({'pull_request', 'pull_request_target'})
#: A job that calls a reusable workflow of this repository.
LOCAL_WORKFLOW = re.compile(r'^\./\.github/workflows/([\w.-]+)$')


def _pull_request_jobs() -> dict[str, dict[str, object]]:
    """Every job that runs steps for a pull request, the jobs of a workflow a pull request's run calls included."""
    workflows = {path.name: read_workflow(path) for path in workflows_and_actions() if path.parent.name == 'workflows'}
    reached = [name for name, workflow in workflows.items() if workflow_triggers(workflow) & PULL_REQUEST_EVENTS]
    for name in reached:
        for job in workflow_jobs(workflows[name], name).values():
            called = LOCAL_WORKFLOW.match(str(job.get('uses', '')))
            if called and called.group(1) not in reached:
                reached.append(called.group(1))
    return {
        f'workflows/{name}: {job_name}': job
        for name in reached
        for job_name, job in workflow_jobs(workflows[name], name).items()
        if 'uses' not in job
    }


def _steps(job: dict[str, object], where: str) -> list[dict[str, object]]:
    return [mapping(step, f'{where} step') for step in cast('list[object]', job.get('steps', []))]


def test_no_job_that_runs_pulumi_for_a_pull_request_joins() -> None:
    """A job joins only when its run dials something over the overlay.

    A pull request's `pulumi` runs are previews without `--refresh` of `dns`,
    `k8s-base` and `apps`. The `dns` preview calls its dynamic providers'
    `configure`, `check` and `diff`, none of which dials
    (`test_dns_preview_dials_nothing`), and the other two reach nothing on
    the LAN. A join there would hold the
    identity's lock, wait on the gateway, and fail the preview when the
    gateway is down, for nothing (framework/ci.md §2). So no job a pull request
    runs both runs `pulumi` and joins.
    """
    jobs = _pull_request_jobs()
    running = {
        where
        for where, job in jobs.items()
        for step in _steps(job, where)
        if isinstance(run := step.get('run'), str) and _pulumi_commands(run, where)
    }
    joining = {where for where, job in jobs.items() for step in _steps(job, where) if step.get('uses') == JOIN_ACTION}

    # A read that stopped finding the previews would pass on nothing.
    assert running, 'no job runs pulumi for a pull request'
    assert running & joining == set()


#: Every result a job a condition reads can end in; a job no runner took ends
#: `abandoned` (framework/ci.md §3).
JOB_RESULTS: tuple[str, ...] = ('success', 'failure', 'cancelled', 'skipped', 'abandoned')

DEPLOY = GITHUB / 'workflows' / 'deploy.yml'


def _needs(job: dict[str, object]) -> list[str]:
    """The jobs a job names in `needs:`, written as one name or a list."""
    needs = job.get('needs', [])
    return [needs] if isinstance(needs, str) else [str(need) for need in cast('list[object]', needs)]


def _deploy_job(name: str) -> tuple[list[str], list[str], Condition]:
    """A `deploy.yml` job's needs, every job up its chain, and its condition."""
    jobs = workflow_jobs(read_workflow(DEPLOY), github_name(DEPLOY))
    needs = _needs(jobs[name])
    chain: list[str] = []
    pending = list(needs)
    while pending:
        if (above := pending.pop()) not in chain:
            chain.append(above)
            pending.extend(_needs(jobs[above]))
    condition = jobs[name].get('if')
    where = f'{github_name(DEPLOY)}: {name}'
    return needs, sorted(chain), Condition('' if condition is None else str(condition), where)


#: Every value a `detect` stack output can hold when evaluated in a condition.
DETECT_OUTPUTS: tuple[str, ...] = ('true', 'false', '')


def _physical_gate_passed(results: Mapping[str, str]) -> bool:
    """The physical gate (framework/ci.md §3): skipped when unaffected, or planned and applied without error."""
    return all(results[job] in {'success', 'skipped'} for job in ('plan-physical', 'up-physical'))


def test_plan_physical_runs_only_when_detect_selects_physical() -> None:
    """`plan-physical` needs `detect` and runs iff `detect` succeeded with `physical == 'true'`."""
    needs, chain, _ = _deploy_job('plan-physical')

    assert needs == ['detect'], needs
    assert chain == ['detect'], chain
    assert (
        _runs_exactly_on(
            'plan-physical',
            ('physical',),
            lambda results, selected: results['detect'] == 'success' and selected == ('true',),
        )
        == []
    )


def test_up_dns_and_up_cluster_run_in_parallel_behind_the_physical_gate() -> None:
    """`up-dns` and `up-cluster` both run directly behind `detect` and the physical gate, independent of each other.

    So a `dns` that fails or waits holds up no apply of the cluster
    (framework/ci.md §3). Both conditions are evaluated over every combination
    of results up their chains and every `detect` output: a failed, timed-out,
    refused, cancelled or abandoned `detect` or `physical` job stops each,
    while a skipped `physical` job stops neither where `detect` selected a
    stack of theirs.
    """
    for name, stacks in {'up-dns': ('dns',), 'up-cluster': CLUSTER_STACKS}.items():
        _, chain, _ = _deploy_job(name)
        assert not {'up-dns', 'up-cluster'} & set(chain), (name, chain)
        assert (
            _runs_exactly_on(
                name,
                stacks,
                lambda results, selected: (
                    results['detect'] == 'success' and 'true' in selected and _physical_gate_passed(results)
                ),
            )
            == []
        )


#: The stacks `up-cluster` applies, in the order it applies them.
CLUSTER_STACKS = (conventions.STACK_NAMES.k8s_base, conventions.STACK_NAMES.apps)


@pytest.mark.parametrize('selected', list(product(DETECT_OUTPUTS, repeat=len(CLUSTER_STACKS))))
def test_up_cluster_applies_each_selected_stack_and_none_behind_one_that_failed(selected: tuple[str, ...]) -> None:
    """A stack `detect` did not select is not applied, and `apps` never runs over a `k8s-base` that did not converge."""
    asked = {f'needs.detect.outputs.{stack}': output for stack, output in zip(CLUSTER_STACKS, selected, strict=True)}
    steps = [(command.stack, step) for name, command, step in _up_steps() if name == 'up-cluster']
    assert [stack for stack, _ in steps] == list(CLUSTER_STACKS)

    for ended in (True, False):
        applied = [
            stack
            for stack, step in steps
            if Condition(str(step.get('if', '')), f'up-cluster {stack}').runs(asked, succeeded=ended)
        ]

        assert applied == [
            stack for stack, output in zip(CLUSTER_STACKS, selected, strict=True) if ended and output == 'true'
        ]


def _environment_jobs(workflow: str) -> dict[str, dict[str, object]]:
    """The jobs of a workflow that take an Environment."""
    return {
        name: job
        for name, job in workflow_jobs(read_workflow(GITHUB / 'workflows' / workflow), workflow).items()
        if 'environment' in job
    }


def test_the_jobs_that_leave_a_deployment_are_those_of_the_merge_chain() -> None:
    """The newest deployment says what is live (framework/ci.md §3).

    An apply that left none would hide behind the mark before it, and `detect`
    would skip what it wrote. Any other job that left one would stand before
    the mark, and the next push would run the whole chain.
    """
    leaving: set[str] = set()
    for path in workflows_and_actions():
        if path.parent.name != 'workflows':
            continue
        for name, job in _environment_jobs(path.name).items():
            environment = job['environment']
            if not (
                isinstance(environment, dict) and cast('dict[str, object]', environment).get('deployment') is False
            ):
                leaving.add(f'{path.name}: {name}')

    assert leaving == {f'deploy.yml: {name}' for name in _environment_jobs('deploy.yml')}


def test_the_mark_is_left_where_every_selected_stack_was_applied() -> None:
    """`deployed` marks the commit as live, so it needs each job that applies, and says of each what it came to.

    Its condition is held over what the jobs can come to, whether or not the
    chain can bring it about: a stack that was selected and whose job was
    skipped was not applied, whatever skipped it, but for a `physical` whose
    plan had no resource step, which `plan-physical` applies itself.
    """
    needs, _, condition = _deploy_job('deployed')
    applying = sorted(_environment_jobs('deploy.yml').keys() - {'deployed'})
    assert sorted(needs) == sorted(['detect', *applying])

    stacks = ('physical', 'dns', 'k8s-base', 'apps')
    wrong: list[object] = []
    # A result is compared with those it may be, so `failure` stands for each other that is no success.
    for detected, *came_to in product(('success', 'failure'), *[('success', 'skipped', 'failure')] * len(applying)):
        results = dict(zip(applying, came_to, strict=True))
        for attempt, verdict, *selections in product(
            ('1', '2'), ('state-only', 'step', ''), *[('true', 'false')] * len(stacks)
        ):
            selected = {stack for stack, selection in zip(stacks, selections, strict=True) if selection == 'true'}
            unstepped = results['up-physical'] == 'skipped' and verdict == 'state-only'
            applied = {
                'physical': results['plan-physical'] == 'success'
                and (results['up-physical'] == 'success' or unstepped),
                'dns': results['up-dns'] == 'success',
                'k8s-base': results['up-cluster'] == 'success',
                'apps': results['up-cluster'] == 'success',
            }
            values = {
                'github.run_attempt': attempt,
                'needs.detect.result': detected,
                'needs.plan-physical.outputs.verdict': verdict,
                **{f'needs.{job}.result': result for job, result in results.items()},
                **{f'needs.detect.outputs.{stack}': str(stack in selected).lower() for stack in stacks},
            }
            live = detected == 'success' and attempt == '1' and selected and all(applied[stack] for stack in selected)
            if condition.runs(values, succeeded=False) != bool(live):
                wrong.append(values)
    assert wrong == []


def _runs_exactly_on(
    name: str, stacks: Sequence[str], gate: Callable[[Mapping[str, str], Sequence[str]], bool]
) -> list[str]:
    """Each combination of results up `name`'s chain and `detect`'s outputs for `stacks` under which its condition and `gate` disagree."""
    needs, chain, condition = _deploy_job(name)
    findings: list[str] = []
    for combination in product(JOB_RESULTS, repeat=len(chain)):
        results = dict(zip(chain, combination, strict=True))
        succeeded = all(result == 'success' for result in results.values())
        # A condition reads the result of a job it needs, and `detect`'s stack outputs.
        base_read = {f'needs.{job}.result': results[job] for job in needs}
        for selected in product(DETECT_OUTPUTS, repeat=len(stacks)):
            read = base_read | {
                f'needs.detect.outputs.{stack}': output for stack, output in zip(stacks, selected, strict=True)
            }
            runs = condition.runs(read, succeeded=succeeded)
            if runs != gate(results, selected):
                findings.append(f'{name} under {results} ({stacks}={selected}): runs={runs}, not as its gate')
    return findings


@pytest.mark.parametrize(
    ('condition', 'runs'),
    [("github.ref == 'a'", False), ("always() && github.ref == 'a'", True)],
    ids=['default-success', 'always'],
)
def test_a_condition_with_no_status_function_runs_only_on_success(condition: str, runs: bool) -> None:
    """A condition is read with the status check GitHub applies by default.

    GitHub's expressions reference, "Status check functions": "A default
    status check of `success()` is applied unless you include one of these
    functions". So with a job up the chain failed, a condition that holds
    does not run its job unless it names `always()`. The deploy chain's cases
    depend on it: a chain job that lost its `always()` is told apart from one
    that kept it by this default alone.
    """
    assert Condition(condition, 'a condition').runs({'github.ref': 'a'}, succeeded=False) is runs


#: A matrix property spelled inside a step's text, wherever it sits.
MATRIX_REFERENCE = re.compile(r'\$\{\{\s*matrix\.([\w-]+)\s*\}\}')
#: The `pulumi` options that take a value, so that the value is not read as
#: the subcommand.
PULUMI_VALUE_OPTIONS = frozenset({'--stack', '-s', '--cwd', '-C'})
#: The subcommands that refresh when given `--refresh`.
REFRESHING_UPDATES = frozenset({'preview', 'up', 'update'})


@dataclass(frozen=True)
class PulumiCommand:
    """One `pulumi` invocation a step runs: where, the arguments after `pulumi`, and the console script that runs it.

    `script` is the console script of this repository that runs the
    subcommand over its own arguments (`SCRIPT_SUBCOMMANDS`), or None for a
    `pulumi` the step runs itself.
    """

    where: str
    arguments: tuple[str, ...]
    script: str | None = None

    def _option(self, *names: str) -> str | None:
        for index, argument in enumerate(self.arguments):
            for name in names:
                if argument == name and index + 1 < len(self.arguments):
                    return self.arguments[index + 1]
                if argument.startswith(f'{name}='):
                    return argument.removeprefix(f'{name}=')
        return None

    @property
    def subcommand(self) -> str | None:
        """The first argument that is no option and no option's value."""
        skip = False
        for argument in self.arguments:
            if skip:
                skip = False
            elif argument in PULUMI_VALUE_OPTIONS:
                skip = True
            elif not argument.startswith('-'):
                return argument
        return None

    @property
    def stack(self) -> str | None:
        return self._option('--stack', '-s')

    @property
    def parallel(self) -> str | None:
        return self._option('--parallel', '-p')

    @property
    def plan(self) -> str | None:
        """The update plan an `up` is constrained to, `--plan`'s value."""
        return self._option('--plan')

    @property
    def refreshes(self) -> bool:
        """`pulumi refresh`, or an update or preview told to refresh first."""
        if self.subcommand == 'refresh':
            return True
        if self.subcommand not in REFRESHING_UPDATES:
            return False
        flags = [argument for argument in self.arguments if argument in {'--refresh', '-r'}]
        valued = [argument.split('=', 1)[1] for argument in self.arguments if argument.startswith('--refresh=')]
        return bool(flags) or any(value != 'false' for value in valued)

    @property
    def runs_the_program(self) -> bool:
        return '--run-program' in self.arguments or '--run-program=true' in self.arguments


#: The console scripts `pyproject.toml` declares, each by the path of the module it runs.
PROJECT_SCRIPTS: Mapping[str, str] = {
    name: f'src/{entry.partition(":")[0].replace(".", "/")}.py'
    for name, entry in tomllib.loads((ROOT / 'pyproject.toml').read_text())['project']['scripts'].items()
}
#: Every console script a step runs, by the `pulumi` subcommand it runs over
#: the arguments it is given, or `None` for one that runs no `pulumi`
#: subcommand of the program: `stack-plan` previews the stack it is given
#: (`kluster.scripts.stack_plan.cli`), `stack-up` runs `pulumi up` with the
#: arguments it is given (`kluster.scripts.stack_up`), `refresh-before-update`
#: runs `pulumi refresh` with the arguments it is given and targets of its own
#: (`kluster.scripts.refresh_before_update`), `state-backend` prints
#: pins, `typecheck` runs `basedpyright`, `prose` runs the prose checker,
#: `kubernetes-upgrade` reads `physical`'s outputs with `pulumi stack output`
#: and runs no program (`kluster.scripts.kubernetes_upgrade`), and
#: `interpreter`, `ltex-config`, `ci-bundle`, `images`,
#: `alert`, `noop-automerge`, `deploy-affected` and `zt-reading` run nothing of `pulumi`'s.
SCRIPT_SUBCOMMANDS: Mapping[str, str | None] = {
    'stack-plan': 'preview',
    'stack-up': 'up',
    'refresh-before-update': 'refresh',
    'state-backend': None,
    'typecheck': None,
    'interpreter': None,
    'ltex-config': None,
    'prose': None,
    'ci-bundle': None,
    'kubernetes-upgrade': None,
    'images': None,
    'alert': None,
    'noop-automerge': None,
    'deploy-affected': None,
    'zt-reading': None,
}


def _script(simple: list[str], where: str) -> tuple[str, list[str]] | None:
    """The console script of this repository a simple command starts, and its arguments, if it starts one.

    One is started through `uv run`, or as the file it is, by its path in the
    checkout.

    An option between `uv run` and what it runs (`--frozen`, `--`) fails
    here rather than reading as no script, since the script behind it could
    run the program.
    """
    for index, token in enumerate(simple[:-2]):
        if token != 'uv' or simple[index + 1] != 'run':
            continue
        started = simple[index + 2]
        assert not started.startswith('-'), (
            f'{where}: `uv run` takes {started!r} ahead of what it runs, which this read does not follow'
        )
        if started in PROJECT_SCRIPTS:
            return started, simple[index + 3 :]
    for index, token in enumerate(simple):
        for name, path in PROJECT_SCRIPTS.items():
            if token == path or token.endswith(f'/{path}'):
                return name, simple[index + 1 :]
    return None


def _expanded(text: str, row: dict[str, object] | None) -> str:
    """A step's text as one matrix combination makes it, or as written when the matrix cannot be read.

    A property the combination does not carry expands to the empty string, as
    GitHub dereferences a property an object lacks.
    """
    if row is None:
        return text
    return MATRIX_REFERENCE.sub(lambda reference: str(row.get(reference.group(1), '')), text)


def _pulumi_commands(text: str, where: str) -> list[PulumiCommand]:
    """Every `pulumi` invocation in a step's shell text, one simple command at a time.

    The text is split as the shell splits words, a quoted string across lines
    included, and cut at every newline and control operator, so `if mise x --
    pulumi preview …; then` reads as the preview it runs. A backslash that
    continues a line is read as the space it stands for. A step whose text
    never names `pulumi`, a `uv run` or the scripts' directory runs none and
    is not split at all.

    A console script of this repository is read, however it is started, as the
    `pulumi` subcommand `SCRIPT_SUBCOMMANDS` gives it, over the script's own
    arguments, and one that table does not name fails here, since it could
    run the program.
    """
    if not any(named in text for named in ('pulumi', 'uv run', 'src/kluster/scripts/')):
        return []
    lexer = shlex.shlex(text.replace('\\\n', ' '), posix=True, punctuation_chars='();<>|&\n')
    lexer.whitespace = ' \t\r'
    lexer.whitespace_split = True
    try:
        tokens = list(lexer)
    except ValueError as error:
        raise AssertionError(f'{where}: a step does not split as shell words ({error})') from error
    commands: list[PulumiCommand] = []
    simple: list[str] = []
    for token in [*tokens, ';']:
        if token and set(token) <= set('();<>|&\n'):
            if 'pulumi' in simple:
                start = simple.index('pulumi') + 1
                commands.append(PulumiCommand(where, tuple(simple[start:])))
            elif (started := _script(simple, where)) is not None:
                script, arguments = started
                assert script in SCRIPT_SUBCOMMANDS, (
                    f'{where}: runs the console script {script!r}, which SCRIPT_SUBCOMMANDS does not read'
                )
                if (subcommand := SCRIPT_SUBCOMMANDS[script]) is not None:
                    commands.append(PulumiCommand(where, (subcommand, *arguments), script))
            simple = []
        else:
            simple.append(token)
    return commands


def _every_pulumi_command() -> list[PulumiCommand]:
    """Every `pulumi` invocation any workflow or composite action runs, one per matrix combination."""
    found: list[PulumiCommand] = []
    for path in workflows_and_actions():
        document = read_workflow(path)
        groups: dict[str, tuple[object, list[dict[str, object]] | None]]
        if path.parent.name == 'workflows':
            jobs = workflow_jobs(document, github_name(path))
            groups = {
                f'{github_name(path)}: {name}': (job.get('steps'), _matrix_rows(job, f'{github_name(path)}: {name}'))
                for name, job in jobs.items()
            }
        else:
            runs = mapping(document.get('runs'), f'{github_name(path)} runs:')
            groups = {github_name(path): (runs.get('steps'), [{}])}
        for where, (steps, rows) in groups.items():
            for step in cast('list[object]', steps or []):
                run = mapping(step, f'{where} step').get('run')
                if not isinstance(run, str):
                    continue
                for row in [None] if rows is None else rows:
                    found.extend(_pulumi_commands(_expanded(run, row), where))
    return found


def test_every_refresh_of_physical_runs_the_program_first() -> None:
    """A refresh builds each provider from state, before the program runs.

    `physical`'s libvirt provider reads its identity and its `known_hosts` by
    path, and only the program writes them (physical/homelab-host.md §6), so a
    refresh of that stack on a runner, whose checkout is fresh, dials with
    neither unless the program runs first. Every `pulumi` command a workflow or
    a composite action runs is read, in every matrix combination of its job,
    and each one that refreshes `physical` -- `pulumi refresh`, or a preview or
    update with `--refresh` -- must carry `--run-program`. A refresh whose
    stack this read cannot resolve fails here too, since it could be
    `physical`'s.
    """
    commands = _every_pulumi_command()
    refreshes = [command for command in commands if command.refreshes]
    unread = [command for command in refreshes if command.stack is None or '$' in command.stack]
    physical = [command for command in refreshes if command.stack == conventions.STACK_NAMES.physical]

    # A read that stopped finding the drift check's refresh would pass on nothing.
    assert physical, 'no workflow step refreshes physical'
    assert unread == [], f'refreshes whose stack is not read here: {unread}'
    assert [command for command in physical if not command.runs_the_program] == []


#: The console script that refreshes, ahead of an `up`, what the `up`'s
#: update would read from state (`kluster.scripts.refresh_before_update`).
REFRESH_BEFORE_UPDATE = 'refresh-before-update'


def test_every_up_of_physical_that_can_update_runs_a_written_refresh_before_update_first() -> None:
    """An update of a census type is sent from state, which is true only once refreshed (framework/ci.md §3).

    Every job of `deploy.yml` that runs an `up` of `physical` not held to a
    `--plan`, which could update a resource, runs earlier in the same job a
    `refresh-before-update` of that stack that writes: no `--preview-only`. An
    `up` whose stack this read cannot resolve fails here, since it could be
    `physical`'s.
    """
    where = github_name(DEPLOY)
    physical = conventions.STACK_NAMES.physical
    held: list[str] = []
    findings: list[str] = []
    for name, job in workflow_jobs(read_workflow(DEPLOY), where).items():
        label = f'{where}: {name}'
        commands = [
            command
            for step in cast('list[object]', job.get('steps') or [])
            for command in _step_pulumi_commands(mapping(step, f'{label} step'), label)
        ]
        for index, command in enumerate(commands):
            if command.subcommand not in {'up', 'update'}:
                continue
            assert command.stack is not None and '$' not in command.stack, f'{label}: an up whose stack is not read'
            if command.stack != physical or command.plan is not None:
                continue
            held.append(name)
            written = [
                earlier
                for earlier in commands[:index]
                if earlier.script == REFRESH_BEFORE_UPDATE
                and earlier.stack == physical
                and not any(argument.startswith('--preview-only') for argument in earlier.arguments)
            ]
            if not written:
                findings.append(f'{label}: an up of {physical} with no written {REFRESH_BEFORE_UPDATE} before it')

    # A read that stopped finding the gated apply would pass on nothing.
    assert 'up-physical' in held, held
    assert findings == [], findings


#: A stand-in for the whole of what the plan step runs, `mise x -- uv run
#: stack-plan …`: it exits with the code the case hands it.
VERDICT_STAND_IN = """#!/bin/sh
exit "$STAND_IN_EXIT"
"""
#: The step's bound in a case whose stand-in exits at once, so a step still
#: running at this bound is a hang.
PLAN_STEP_TIMEOUT = 20

#: The plan step's verdict, as a job that needs `plan-physical` reads it.
VERDICT = 'needs.plan-physical.outputs.verdict'


def _plan_physical_steps() -> list[dict[str, object]]:
    jobs = workflow_jobs(read_workflow(DEPLOY), github_name(DEPLOY))
    return [mapping(step, 'a plan-physical step') for step in cast('list[object]', jobs['plan-physical'].get('steps'))]


def _plan_step() -> dict[str, object]:
    """`deploy.yml`'s `plan-physical` step that previews `physical` through `stack-plan`, and writes the preview's verdict."""
    where = f'{github_name(DEPLOY)}: plan-physical'
    (step,) = [
        step
        for step in _plan_physical_steps()
        if any(command.script == 'stack-plan' for command in _step_pulumi_commands(step, where))
    ]
    return step


#: A step output as an expression reads it.
STEP_OUTPUT = re.compile(r'^\$\{\{\s*steps\.([\w-]+)\.outputs\.([\w-]+)\s*\}\}$')


def _reading_step() -> dict[str, object]:
    """`deploy.yml`'s `plan-physical` step whose verdict the job hands on: the Kubernetes reading."""
    jobs = workflow_jobs(read_workflow(DEPLOY), github_name(DEPLOY))
    outputs = mapping(jobs['plan-physical'].get('outputs'), 'deploy.yml plan-physical outputs:')
    reference = STEP_OUTPUT.fullmatch(str(outputs.get('verdict')))
    assert reference, f'plan-physical outputs.verdict is not a step output: {outputs.get("verdict")!r}'
    (step,) = [step for step in _plan_physical_steps() if step.get('id') == reference.group(1)]
    return step


def _routed(verdict: str) -> dict[str, str]:
    """The jobs and `plan-physical` steps of `deploy.yml` that `verdict` runs, each with the Environment it runs in.

    A job runs on the verdict when its condition, evaluated with the verdict
    holding that value and `plan-physical` succeeded, runs it. A step inside
    `plan-physical` runs when its condition, evaluated with the Kubernetes
    reading step's `verdict` holding that value, runs it. Every condition that
    names a verdict, in any case, is evaluated, so one that reads anything
    beside this verdict fails here, since this read could not say which
    verdicts run it.
    """
    where = github_name(DEPLOY)
    jobs = workflow_jobs(read_workflow(DEPLOY), where)
    routed: dict[str, str] = {}
    for name, job in jobs.items():
        text = str(job.get('if', ''))
        # `deployed` reads the verdict too, and applies nothing.
        if 'verdict' not in text.casefold() or name == 'deployed':
            continue
        if Condition(text, f'{where}: {name}').runs({VERDICT: verdict}, succeeded=True):
            routed[name] = str(job.get('environment'))
    plan_steps = _plan_physical_steps()
    reading_step = _reading_step()
    reading_id = reading_step.get('id')
    assert isinstance(reading_id, str), reading_id
    reading_index = plan_steps.index(reading_step)
    step_verdict = f'steps.{reading_id}.outputs.verdict'
    plan_env = str(jobs['plan-physical'].get('environment'))
    for index, step in enumerate(plan_steps):
        text = str(step.get('if', ''))
        if 'verdict' not in text.casefold():
            continue
        step_name = str(step.get('name'))
        assert index > reading_index, f'{where}: plan-physical {step_name} must run after {reading_step.get("name")}'
        if Condition(text, f'{where}: plan-physical {step_name}').runs({step_verdict: verdict}, succeeded=True):
            routed[f'plan-physical: {step_name}'] = plan_env
    return routed


def _run_plan_step(
    tmp_path: Path, stand_ins: Mapping[str, str], env: Mapping[str, str], *, cwd: Path, timeout: float
) -> tuple[int, str, dict[str, str]]:
    """Run the plan step with `stand_ins` first on `PATH`, under `env`, in `cwd`.

    `stand_ins` maps a command's name to the script that stands in for it.
    Returns the step's exit, what it printed, and the outputs it wrote.
    """
    step = _plan_step()
    assert 'shell' not in step, 'the plan step names a shell, which this case does not model'
    run = step.get('run')
    assert isinstance(run, str)
    bin_dir = _stand_ins_on_path(tmp_path, stand_ins)
    outputs = tmp_path / 'outputs'
    outputs.touch()
    runner_temp = tmp_path / 'runner-temp'
    runner_temp.mkdir(exist_ok=True)
    path = env.get('PATH', os.environ['PATH'])
    full = {
        **env,
        'PATH': f'{bin_dir}:{path}',
        'GITHUB_OUTPUT': str(outputs),
        'RUNNER_TEMP': str(env.get('RUNNER_TEMP', runner_temp)),
    }
    # A step that names no shell runs as `bash -e {0}` on a Linux runner.
    done = process_sessions.run(['bash', '-e', '-c', run], cwd=cwd, env=full, text=True, timeout=timeout)
    written = dict(line.split('=', 1) for line in outputs.read_text().splitlines())
    return done.returncode, done.stdout + done.stderr, written


def _stand_ins_on_path(tmp_path: Path, stand_ins: Mapping[str, str]) -> Path:
    """`stand_ins`, each command's name mapped to its script, written as executables into a directory of their own."""
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir(parents=True)
    for name, text in stand_ins.items():
        _ = (bin_dir / name).write_text(text)
        (bin_dir / name).chmod(0o755)
    return bin_dir


def _run_plan_step_on_a_verdict(tmp_path: Path, verdict: int) -> tuple[int, str, dict[str, str]]:
    """Run the plan step with what it runs answering `verdict`."""
    env = {'HOME': str(tmp_path), 'STAND_IN_EXIT': str(verdict)}
    return _run_plan_step(tmp_path, {'mise': VERDICT_STAND_IN}, env, cwd=tmp_path, timeout=PLAN_STEP_TIMEOUT)


def _waits_for_a_reviewer(routed: Mapping[str, str]) -> set[bool]:
    """Whether each routed job waits for a reviewer: whether the Environment it names is gated, as declared."""
    declared = {environment.name: environment for environment in forge.DEPLOYMENT.environments}
    unknown = sorted(set(routed.values()) - set(declared))
    assert not unknown, f'routed jobs name Environments the forge does not declare: {unknown}'
    return {declared[environment].gated for environment in routed.values()}


#: A stand-in for a CLI the reading step runs, `kubectl`, `talosctl` or
#: `pulumi`: it prints the recording named for itself and the first of its
#: arguments that names one, `<tool>.<argument>` in `RECORDED`.
RECORDED_STAND_IN = """#!/bin/sh
for word in "$@"; do
  if [ -f "$RECORDED/$(basename "$0").$word" ]; then exec cat "$RECORDED/$(basename "$0").$word"; fi
done
echo "no recording answers $(basename "$0") $*" >&2
exit 90
"""


#: The nodes of the recorded cluster, the control planes first, each with its address.
RECORDED_NODES = {'cp-1': '10.0.0.11', 'cp-2': '10.0.0.12', 'cp-3': '10.0.0.13', 'worker-1': '10.0.0.21'}


def _listed(items: list[dict[str, object]]) -> str:
    """What `kubectl get … -o json` prints for a list of objects."""
    return json.dumps({'apiVersion': 'v1', 'items': items, 'kind': 'List', 'metadata': {'resourceVersion': ''}})


def _recorded_cluster(directory: Path, *, behind: bool) -> None:
    """The recordings the reading step reads, for a cluster at the pin `versions/physical.yaml` holds, or one release behind it.

    Each `kubectl` listing carries the fields of a `Node` and a `Pod` the
    reading reads, as Kubernetes v1.36 serves them; `tests/test_kubernetes_upgrade.py`
    says where each recording's form comes from. The pin trails the pinned
    Talos release's default by deferred minors alone, if by any, so a cluster
    at it is at the pin.
    """
    pinned = versions.Versions(versions.read_versions(ROOT / 'versions'))
    pin = kubernetes_upgrade.Release.parse(pinned.kubernetes)
    running = str(kubernetes_upgrade.Release(pin.major, pin.minor - 1, 0) if behind else pin)
    nodes: list[dict[str, object]] = [
        {
            'kind': 'Node',
            'metadata': {
                'name': name,
                'labels': {kubernetes_upgrade.CONTROL_PLANE_LABEL: ''} if name.startswith('cp-') else {},
            },
            'status': {
                'addresses': [{'address': address, 'type': 'InternalIP'}],
                'conditions': [{'type': 'Ready', 'status': 'True'}],
                'nodeInfo': {'kubeletVersion': running, 'osImage': f'Talos ({pinned.talos})'},
            },
        }
        for name, address in RECORDED_NODES.items()
    ]
    pods: list[dict[str, object]] = [
        {
            'kind': 'Pod',
            'metadata': {'name': f'{app}-{name}', 'namespace': 'kube-system', 'labels': {'k8s-app': app}},
            'spec': {'nodeName': name, 'containers': [{'name': app, 'image': f'registry.k8s.io/{app}:{running}'}]},
        }
        for app in kubernetes_upgrade.CONTROL_PLANE
        for name in RECORDED_NODES
        if name.startswith('cp-')
    ]
    names = conventions.PHYSICAL_OUTPUTS
    directory.mkdir(parents=True)
    recordings = {
        'kubectl.nodes': _listed(nodes),
        'kubectl.pods': _listed(pods),
        'kubectl.diff': '',
        'talosctl.images': f'registry.k8s.io/kube-apiserver:{pin}\n',
        'talosctl.manifests': '',
        'pulumi.output': json.dumps(
            {
                names.kubeconfig: 'apiVersion: v1\nkind: Config\n',
                names.talosconfig: 'context: kluster\n',
                names.kubernetes_version: str(pin),
            }
        ),
    }
    for name, text in recordings.items():
        _ = (directory / name).write_text(text)


def _run_plan_job(tmp_path: Path, answer: int, *, behind: bool) -> dict[str, str]:
    """`plan-physical`'s preview and reading steps in turn, as written, with the preview answering `answer`.

    The reading step takes the preview's outputs through the expressions in
    its `env:`, its secrets as stand-in text, and runs its console script
    against `RECORDED_STAND_IN` for each CLI. Returns what the job hands on.
    """
    code, output, preview = _run_plan_step_on_a_verdict(tmp_path / 'preview', answer)
    assert code == 0, output
    preview_id = _plan_step().get('id')
    reading = _reading_step()
    env: dict[str, str] = {}
    for name, value in mapping(reading.get('env') or {}, 'the reading step env:').items():
        reference = STEP_OUTPUT.fullmatch(str(value))
        if reference is not None:
            assert reference.group(1) == preview_id, f'{name} reads step {reference.group(1)!r}, not the preview'
            env[name] = preview[reference.group(2)]
        else:
            env[name] = 'stand-in' if '${{' in str(value) else str(value)
    uv = shutil.which('uv')
    assert uv is not None
    stand_ins = {
        'mise': MISE_STAND_IN,
        'uv': UV_RUNS_THE_PROJECTS_SCRIPT.format(
            python=shlex.quote(sys.executable),
            stack_up_released=STACK_UP_RELEASED,
            scripts=' '.join(shlex.quote(script) for script in sorted(PROJECT_SCRIPTS)),
            installed=shlex.quote(str(Path(sys.executable).parent)),
            uv=shlex.quote(uv),
        ),
        'kubectl': RECORDED_STAND_IN,
        'talosctl': RECORDED_STAND_IN,
        'pulumi': RECORDED_STAND_IN,
    }
    job = tmp_path / 'reading'
    _recorded_cluster(job / 'recorded', behind=behind)
    bin_dir = _stand_ins_on_path(job, stand_ins)
    outputs = job / 'outputs'
    outputs.touch()
    (job / 'runner').mkdir()
    full = {
        **env,
        'HOME': str(tmp_path),
        'PATH': f'{bin_dir}:{os.environ["PATH"]}',
        'GITHUB_OUTPUT': str(outputs),
        'RUNNER_TEMP': str(job / 'runner'),
        'RECORDED': str(job / 'recorded'),
    }
    run = reading.get('run')
    assert isinstance(run, str)
    # A step that names no shell runs as `bash -e {0}` on a Linux runner.
    done = process_sessions.run(['bash', '-e', '-c', run], cwd=job, env=full, text=True, timeout=ENGINE_COMMAND_TIMEOUT)
    assert done.returncode == 0, done.stdout + done.stderr
    # A value of one line is written `<name>=<value>`; the summary, which
    # spans lines, under a delimiter, which this read steps over.
    return dict(line.split('=', 1) for line in outputs.read_text().splitlines() if re.fullmatch(r'[\w-]+=.*', line))


@pytest.mark.parametrize(
    ('answer', 'behind', 'reviewed'),
    [
        pytest.param(stack_plan_cli.STEP, False, {True}, id='a resource step'),
        pytest.param(stack_plan_cli.HELD, False, {False}, id='no resource step'),
        pytest.param(stack_plan_cli.HELD, True, {True}, id='no resource step, Kubernetes behind its pin'),
    ],
)
def test_each_answer_of_the_plan_runs_the_apply_it_calls_for(
    tmp_path: Path, answer: int, behind: bool, reviewed: set[bool]
) -> None:
    """A resource step waits for the reviewer, and any other plan is applied without one: none is left unapplied.

    The job's verdict is the Kubernetes reading's, which is handed the
    preview's: at the pin it is the preview's, and with the cluster behind
    its pin it waits for the reviewer whatever the preview found, so a gap
    never reaches the ungated apply. The verdict is read through the
    conditions of the jobs that act on it, so a verdict no condition names,
    or one that two name, fails here rather than skipping an apply or
    running two.
    """
    written = _run_plan_job(tmp_path, answer, behind=behind)

    routed = _routed(written['verdict'])
    assert len(routed) == len(reviewed), routed
    assert _waits_for_a_reviewer(routed) == reviewed, routed


def test_the_upgrade_step_outlasts_the_bound_the_script_stops_upgrade_k8s_at() -> None:
    """`kubernetes-upgrade apply` stops `upgrade-k8s` itself, so the report says where it stopped.

    That holds only while the step's own bound fires later: a step killed at
    its bound writes no report, and the issue hears nothing.
    """
    where = f'{github_name(DEPLOY)}: up-physical'
    steps = [
        mapping(step, f'{where} step')
        for step in cast(
            'list[object]', workflow_jobs(read_workflow(DEPLOY), github_name(DEPLOY))['up-physical']['steps']
        )
    ]
    (step,) = [step for step in steps if 'kubernetes-upgrade apply' in str(step.get('run', ''))]
    bound = step.get('timeout-minutes')
    assert isinstance(bound, int)
    assert bound * 60 > kubernetes_upgrade.UPGRADE_TIMEOUT


@pytest.mark.parametrize('verdict', [stack_plan_cli.NO_ANSWER, 2, 255])
def test_a_plan_with_no_answer_fails_its_job_by_name_and_proposes_nothing(tmp_path: Path, verdict: int) -> None:
    """A preview that failed -- a plugin it could not install, a provider it could not reach -- is no plan.

    Read as a verdict, it would leave `up-physical` waiting for an approval
    with nothing to approve, holding the deploy group, or
    let `Apply state-only` run with a plan nobody read.
    """
    code, output, written = _run_plan_step_on_a_verdict(tmp_path, verdict)

    assert code != 0, output
    assert written == {}
    assert f'::error::the physical plan has no answer (exit {verdict})' in output


#: A program of one stand-in resource, a control plane, which it declares
#: protected while `PROBE_PROTECT` is `true` and whose one input is
#: `PROBE_VALUE`, `AS_IT_WAS` when that is unset. A changed input is an update,
#: which its provider applies. It exports a secret, `PROBE_SECRET`.
PROTECTED_PROGRAM = """\
import os

import pulumi
from pulumi.dynamic import CreateResult, DiffResult, Resource, ResourceProvider, UpdateResult


class Provider(ResourceProvider):
    def create(self, props):
        return CreateResult(id_='stand-in', outs=dict(props))

    def diff(self, _id, olds, news):
        return DiffResult(changes=olds.get('value') != news.get('value'))

    def update(self, _id, _olds, news):
        return UpdateResult(outs=dict(news))


class Stand(Resource):
    def __init__(self, name, props, opts=None):
        super().__init__(Provider(), name, props, opts)


Stand(
    'control-plane',
    {'value': os.environ.get('PROBE_VALUE', 'as it was')},
    pulumi.ResourceOptions(protect=os.environ.get('PROBE_PROTECT') == 'true'),
)
pulumi.export('token', pulumi.Output.secret(os.environ.get('PROBE_SECRET', 'as it was')))
"""
#: The program's input as the baseline `up` declares it.
AS_IT_WAS = 'as it was'

#: `uv run <script>` runs the console script of that name the test run has
#: installed, for every script `pyproject.toml` declares, but `stack-up`, whose
#: release of the lock its `pulumi` left reads a Postgres backend, and is
#: answered with success instead: a case's backend is a directory, where
#: `pulumi` deletes its own lock. Anything else is the real `uv`'s, which the
#: program's language host also calls.
UV_RUNS_THE_PROJECTS_SCRIPT = """#!/bin/sh
if [ "$1" = run ] && [ "$2" = stack-up ]; then
  shift 2
  exec {python} -c '{stack_up_released}' "$@"
fi
if [ "$1" = run ]; then
  for script in {scripts}; do
    if [ "$2" = "$script" ]; then
      shift 2
      exec {installed}/"$script" "$@"
    fi
  done
fi
exec {uv} "$@"
"""

#: The bound of a case that runs the pinned CLI: the plan step, in some cases
#: the guarded state-only `up`, and in the first the module's set-up, a
#: project, its stack's creation and a baseline `up`. On 24 cores at a load average under 10, each case
#: took under 10 s. A stop-loss, which nothing asserts on, set as
#: `tests/test_stack_plan_engine.py` sets its own, which runs the same command
#: against a larger program.
ENGINE_CASE_TIMEOUT = 240
#: `stack-up`, its release answered with success, for `UV_RUNS_THE_PROJECTS_SCRIPT`.
STACK_UP_RELEASED = (
    'import sys; from kluster.scripts import stack_up; '
    'stack_up.release = lambda stack, start, bundle: True; '
    'sys.exit(stack_up.main(sys.argv[1:]))'
)
#: The bound of one command of such a case, the plan step's included: a
#: stop-loss below the case's, so a stalled command fails naming itself.
ENGINE_COMMAND_TIMEOUT = 120

#: A case that runs the pinned CLI runs only where it and `uv` are on `PATH`.
PINNED_CLI = pytest.mark.skipif(
    shutil.which('pulumi') is None or shutil.which('uv') is None, reason='the pinned pulumi CLI or uv is not on PATH'
)


@dataclass(frozen=True)
class Launched:
    """A scratch stack named `physical` after a baseline `up`: its project, its backend, and how its steps run."""

    directory: Path
    backend: Path
    env: dict[str, str]
    stand_ins: dict[str, str]

    def pulumi(self, *arguments: str) -> str:
        done = process_sessions.run(
            ['pulumi', '--non-interactive', *arguments],
            cwd=self.directory,
            env=self.env,
            text=True,
            timeout=ENGINE_COMMAND_TIMEOUT,
        )
        assert done.returncode == 0, done.stdout + done.stderr
        return done.stdout

    def resources(self) -> dict[str, dict[str, object]]:
        """Each resource as the state holds it, its secrets in the clear, by its name."""
        exported = json.loads(
            self.pulumi('stack', 'export', '--show-secrets', '--stack', conventions.STACK_NAMES.physical)
        )
        resources = cast('list[dict[str, object]]', exported['deployment']['resources'])
        return {str(resource['urn']).rpartition('::')[2]: resource for resource in resources}


@pytest.fixture(scope='module')
def baseline(tmp_path_factory: pytest.TempPathFactory) -> Launched:
    """`PROTECTED_PROGRAM` over a scratch backend, its stack `physical` after a baseline `up` of it as it was.

    Its steps run with `mise` running their command, `uv run` the console
    script this test run installed, and `pulumi` the pinned CLI over the
    scratch backend (framework/testing.md §8), under the switches
    `mise.toml` gives every CI run.
    """
    root = tmp_path_factory.mktemp('scratch')
    scratch = scratch_project(root, PROTECTED_PROGRAM)
    stack = conventions.STACK_NAMES.physical
    uv = shutil.which('uv')
    assert uv is not None
    launched = Launched(
        directory=scratch.directory,
        backend=root / 'state',
        env=scratch.env | stack_environment.state_switches(),
        stand_ins={
            'mise': MISE_STAND_IN,
            'uv': UV_RUNS_THE_PROJECTS_SCRIPT.format(
                python=shlex.quote(sys.executable),
                stack_up_released=STACK_UP_RELEASED,
                scripts=' '.join(shlex.quote(script) for script in sorted(PROJECT_SCRIPTS)),
                installed=shlex.quote(str(Path(sys.executable).parent)),
                uv=shlex.quote(uv),
            ),
        },
    )
    # The backend in hand is the module's own, and holds nothing yet
    # (framework/testing.md §5.1): the `up` below is of a stack named
    # `physical`.
    assert json.loads(launched.pulumi('stack', 'ls', '--all', '--json')) == []
    _ = launched.pulumi('stack', 'init', stack)
    _ = launched.pulumi('up', '--yes', '--skip-preview', '--stack', stack)
    return launched


@pytest.fixture
def launched(baseline: Launched, tmp_path: Path) -> Launched:
    """The baseline's project over a backend of the case's own, which holds what the baseline's does."""
    backend = tmp_path / 'state'
    _ = shutil.copytree(baseline.backend, backend)
    return dataclasses.replace(baseline, backend=backend, env=baseline.env | {'PULUMI_BACKEND_URL': backend.as_uri()})


def _state_only_steps() -> list[dict[str, object]]:
    """`plan-physical`'s plan step and state-only apply step, in order."""
    (target,) = _routed('state-only')
    prefix = 'plan-physical: '
    assert target.startswith(prefix), target
    apply_name = target.removeprefix(prefix)
    (apply_step,) = [step for step in _plan_physical_steps() if step.get('name') == apply_name]
    return [_plan_step(), apply_step]


def _run_steps(
    tmp_path: Path, launched: Launched, steps: list[dict[str, object]], programs: Sequence[Mapping[str, str]]
) -> tuple[list[tuple[int, str]], dict[str, str]]:
    """Run each step in turn over `launched`, the program under the matching entry of `programs`, until one fails.

    Returns each step's exit and what it printed, and the outputs they wrote.

    The steps share a `RUNNER_TEMP` and `GITHUB_OUTPUT`, as a job's do, and
    each takes the variables its own `env:` writes out; a secret it reads is
    the scratch stack's own, which `launched` carries.
    """
    bin_dir = _stand_ins_on_path(tmp_path, launched.stand_ins)
    runner_temp = tmp_path / 'runner-temp'
    runner_temp.mkdir()
    outputs = tmp_path / 'outputs'
    outputs.touch()
    ran: list[tuple[int, str]] = []
    for step, program in zip(steps, programs, strict=True):
        assert 'shell' not in step, 'a step names a shell, which this case does not model'
        run = step.get('run')
        assert isinstance(run, str)
        env = {
            **launched.env,
            **_written_env(step.get('env'), 'a step env:'),
            **program,
            'PATH': f'{bin_dir}:{launched.env.get("PATH", os.environ["PATH"])}',
            'RUNNER_TEMP': str(runner_temp),
            'GITHUB_OUTPUT': str(outputs),
        }
        # A step that names no shell runs as `bash -e {0}` on a Linux runner.
        done = process_sessions.run(
            ['bash', '-e', '-c', run], cwd=launched.directory, env=env, text=True, timeout=ENGINE_COMMAND_TIMEOUT
        )
        ran.append((done.returncode, done.stdout + done.stderr))
        if done.returncode != 0:
            break
    return ran, dict(line.split('=', 1) for line in outputs.read_text().splitlines())


#: The program as the baseline `up` declares it, with the control plane
#: protected: a change no step carries.
PROTECT_SET = {'PROBE_PROTECT': 'true'}
#: The same, with the control plane's input changed too: an update.
PROTECT_SET_AND_INPUT_CHANGED = PROTECT_SET | {'PROBE_VALUE': 'changed'}


# The plan step, run as written against the pinned CLI: a changed input waits
# for a reviewer, and no other plan does. Every plan is routed to an apply, one
# that finds the program unchanged too: what an `up` writes with no step, a
# `protect` or a secret output, is `pulumi`'s to find, and a `protect` never
# written is one the engine, which reads it from the state, does not enforce.


@PINNED_CLI
@pytest.mark.timeout(ENGINE_CASE_TIMEOUT)
def test_the_plan_of_an_unchanged_program_is_routed_to_the_unattended_apply(tmp_path: Path, launched: Launched) -> None:
    ran, written = _run_steps(tmp_path / 'job', launched, [_plan_step()], [{}])

    assert [code for code, _ in ran] == [0], ran
    assert set(written) == {'verdict'}, ran
    assert _waits_for_a_reviewer(_routed(written['verdict'])) == {False}


@PINNED_CLI
@pytest.mark.timeout(ENGINE_CASE_TIMEOUT)
def test_a_plan_with_no_resource_step_is_applied_unattended_and_lands_in_the_state(
    tmp_path: Path, launched: Launched
) -> None:
    """`plan-physical`'s plan and apply steps run as written, and what no step carries is in the state.

    A `protect`, and the value of a secret output, which no preview shows.
    """
    steps = _state_only_steps()

    ran, written = _run_steps(tmp_path / 'job', launched, steps, [PROTECT_SET | {'PROBE_SECRET': 'moved'}] * len(steps))

    assert [code for code, _ in ran] == [0] * len(steps), ran
    assert _waits_for_a_reviewer(_routed(written['verdict'])) == {False}
    resources = launched.resources()
    assert resources['control-plane'].get('protect') is True
    (stack,) = [resource for resource in resources.values() if resource['type'] == pulumi_engine.STACK_TYPE]
    secret = mapping(mapping(stack['outputs'], 'the stack outputs')['token'], 'the secret output')
    assert json.loads(str(secret['plaintext'])) == 'moved'


@pytest.mark.parametrize('appears', ['before Plan runs', 'after Plan, before Apply state-only'])
@PINNED_CLI
@pytest.mark.timeout(ENGINE_CASE_TIMEOUT)
def test_a_resource_step_that_appears_after_the_verdict_is_refused_with_every_resource_as_it_was(
    tmp_path: Path, launched: Launched, appears: str
) -> None:
    """`plan-physical`'s unattended apply makes no resource step, however late the step appears.

    When an input changes before `Plan` runs, there is no saved plan and the
    gated job is the one that runs, so `Apply state-only` fails even if
    invoked; when an input changes between the two, `pulumi up --plan` refuses
    the step before it runs.
    """
    steps = _state_only_steps()
    early = appears.startswith('before')
    programs = [PROTECT_SET_AND_INPUT_CHANGED if early else PROTECT_SET, PROTECT_SET_AND_INPUT_CHANGED]
    before = launched.resources()

    ran, written = _run_steps(tmp_path / 'job', launched, steps, programs)

    assert _waits_for_a_reviewer(_routed(written['verdict'])) == {early}
    assert len(ran) == len(steps), ran
    assert ran[-1][0] != 0, ran
    assert launched.resources() == before


#: Stand-ins for what a deploy's `Up` step runs: `mise x -- <command>` runs the
#: command, and `uv` logs what it was asked to run.
MISE_STAND_IN = """#!/bin/sh
[ "$1" = x ] && [ "$2" = -- ] || exit 90
shift 2
exec "$@"
"""
UV_STAND_IN = """#!/bin/sh
printf 'uv %s\\n' "$*" >> "$STAND_IN_LOG"
"""
#: The step's bound in a case: every stand-in exits at once.
UP_STEP_TIMEOUT = 20


def _up_steps() -> list[tuple[str, PulumiCommand, dict[str, object]]]:
    """Every step of `deploy.yml` that runs `pulumi up`, with its job's name and that command, in the order they are written."""
    where = github_name(DEPLOY)
    found: list[tuple[str, PulumiCommand, dict[str, object]]] = []
    for name, job in workflow_jobs(read_workflow(DEPLOY), where).items():
        for entry in cast('list[object]', job.get('steps') or []):
            step = mapping(entry, f'{where}: {name} step')
            found.extend(
                (name, command, step)
                for command in _step_pulumi_commands(step, f'{where}: {name}')
                if command.subcommand == 'up'
            )
    # A read that stopped finding the applies would pass on nothing.
    assert 'up-physical' in {name for name, _, _ in found}, found
    return found


def _run_up_step(tmp_path: Path, step: dict[str, object], env: Mapping[str, str], where: str) -> PulumiCommand:
    """The `pulumi up` the step asks for, run against the stand-ins with `env` as the runner gives a step its `env`."""
    assert 'shell' not in step, 'the Up step names a shell, which this case does not model'
    run = step.get('run')
    assert isinstance(run, str)
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir(parents=True)
    for name, text in {'mise': MISE_STAND_IN, 'uv': UV_STAND_IN}.items():
        _ = (bin_dir / name).write_text(text)
        (bin_dir / name).chmod(0o755)
    log = tmp_path / 'log'
    log.touch()
    env = {**env, 'PATH': f'{bin_dir}:{os.environ["PATH"]}', 'HOME': str(tmp_path), 'STAND_IN_LOG': str(log)}
    # A step that names no shell runs as `bash -e {0}` on a Linux runner.
    done = process_sessions.run(['bash', '-e', '-c', run], cwd=tmp_path, env=env, text=True, timeout=UP_STEP_TIMEOUT)
    assert done.returncode == 0, f'{where}: {done.stdout}{done.stderr}'
    (command,) = _pulumi_commands(log.read_text(), where)
    return command


#: The variable of `deploy.yml`'s own `env` that holds how many resource
#: operations an apply of a stack in `CLUSTER_OBJECT_STACKS` runs at once.
APPLY_PARALLEL = 'CLUSTER_APPLY_PARALLEL'
#: The stacks whose objects start pods on the control planes, so whose first
#: `up` writes beside etcd on their boot volumes (cluster/nodes.md §1.2).
CLUSTER_OBJECT_STACKS: frozenset[str] = frozenset({conventions.STACK_NAMES.k8s_base, conventions.STACK_NAMES.apps})


def _written_env(block: object, where: str) -> dict[str, str]:
    """The variables of an `env:` block whose values are written out, as the runner hands them to a step: as text."""
    if block is None:
        return {}
    return {name: str(value) for name, value in mapping(block, where).items() if '${{' not in str(value)}


def test_every_up_of_a_stack_that_starts_pods_runs_at_the_workflows_apply_parallelism(tmp_path: Path) -> None:
    """`--parallel` bounds how many workloads start together on a control plane's boot volume (nodes.md §1.2).

    The bound is held in one place, the workflow's own `env`, so each case
    runs every `Up` step with that variable set to a value the workflow does
    not hold, layered under the job's and the step's own `env` as the runner
    layers them: an apply of a stack in `CLUSTER_OBJECT_STACKS` passes that
    value, and so reads the bound from that place rather than from a copy of
    it, in its command or in a job's `env`.
    """
    where = github_name(DEPLOY)
    workflow = read_workflow(DEPLOY)
    held = _written_env(workflow.get('env'), f'{where} env:')
    assert APPLY_PARALLEL in held, f'{where} holds no {APPLY_PARALLEL} in its own env'
    stand_in = str(int(held[APPLY_PARALLEL]) + 1)
    jobs = workflow_jobs(workflow, where)
    applied: set[str] = set()
    for index, (job, _, step) in enumerate(_up_steps()):
        env = {
            **held,
            APPLY_PARALLEL: stand_in,
            **_written_env(jobs[job].get('env'), f'{where}: {job} env:'),
            **_written_env(step.get('env'), f'{where}: {job} Up env:'),
        }
        command = _run_up_step(tmp_path / str(index), step, env, f'{where}: {job}')

        assert command.subcommand == 'up', f'{job}: {command.arguments}'
        if command.stack in CLUSTER_OBJECT_STACKS:
            applied.add(command.stack)
            assert command.parallel == stand_in, f'{job}: {command.arguments}'
    # A read that stopped finding these applies would pass on nothing.
    assert applied == CLUSTER_OBJECT_STACKS


#: The `pulumi` subcommands that run the program, and with it every plugin it
#: needs.
PROGRAM_SUBCOMMANDS = frozenset({'preview', 'up', 'update', 'refresh', 'destroy'})
#: The job's own token, as a step spells it.
JOB_TOKEN = re.compile(r'^\$\{\{\s*(?:github\.token|secrets\.GITHUB_TOKEN)\s*\}\}$')


def _step_pulumi_commands(step: dict[str, object], where: str) -> list[PulumiCommand]:
    run = step.get('run')
    return _pulumi_commands(run, where) if isinstance(run, str) else []


#: A step's `uses:` of an action in this repository, by its directory.
LOCAL_ACTION_DIRECTORY = re.compile(r'^(?:\./|\$/)(?P<path>[^\s@]+)$')


def _steps_as_run(steps: list[dict[str, object]], where: str) -> list[tuple[str, dict[str, object]]]:
    """`steps` in the order the runner runs them, with where each is, and a local action's steps in its step's place.

    A composite action of this repository runs its own steps where the step
    that uses it stands, each under that step's `env:` and then its own, so
    each is read here as a step of the job carrying both.
    """
    found: list[tuple[str, dict[str, object]]] = []
    for index, step in enumerate(steps):
        label = f'{where} step {index}'
        local = LOCAL_ACTION_DIRECTORY.match(str(step.get('uses', '')))
        if local is None:
            found.append((label, step))
            continue
        (action,) = [path for path in workflows_and_actions() if path.parent == ROOT / local['path']]
        runs = mapping(read_workflow(action).get('runs'), f'{github_name(action)} runs:')
        outer = mapping(step.get('env', {}), f'{label} env:')
        inner = [
            mapping(entry, f'{github_name(action)} step') for entry in cast('list[object]', runs.get('steps') or [])
        ]
        for inner_label, inner_step in _steps_as_run(inner, f'{label} -> {github_name(action)}'):
            env = {**outer, **mapping(inner_step.get('env', {}), f'{inner_label} env:')}
            found.append((inner_label, {**inner_step, 'env': env}))
    return found


def _installs_the_projects_plugins(command: PulumiCommand) -> bool:
    """`pulumi plugin install` with no plugin named: the set the project's packages name."""
    arguments = [argument for argument in command.arguments if not argument.startswith('-')]
    return arguments == ['plugin', 'install']


def test_every_job_that_runs_the_program_installs_its_plugins_first_with_the_jobs_token() -> None:
    """A plugin fetched in the middle of a run fails it at random; the token is the install's alone.

    The talos provider's plugin is fetched through GitHub's API, which limits
    an unauthenticated address, and a runner's address is shared
    (framework/ci.md §3). So every job whose steps run the program installs
    the project's plugins in a step before the first of them, with
    `GITHUB_TOKEN` set to the job's own token, which the CLI sends. And no
    step that runs the program, nor the job around it, carries
    `GITHUB_TOKEN`, which the github provider takes as its credential.

    A job's steps are read as the runner runs them, a composite action of
    this repository's steps in the place of the step that uses it
    (`_steps_as_run`), so the install in `stack-tools` is a step of every job
    that uses that action, and a program an action runs is ordered against it.
    """
    held: list[str] = []
    findings: list[str] = []
    for path in workflows_and_actions():
        if path.parent.name != 'workflows':
            continue
        for name, job in workflow_jobs(read_workflow(path), github_name(path)).items():
            where = f'{github_name(path)}: {name}'
            steps = _steps_as_run(
                [mapping(step, f'{where} step') for step in cast('list[object]', job.get('steps') or [])], where
            )
            program = [
                index
                for index, (label, step) in enumerate(steps)
                if any(command.subcommand in PROGRAM_SUBCOMMANDS for command in _step_pulumi_commands(step, label))
            ]
            if not program:
                continue
            held.append(where)
            job_env = mapping(job.get('env', {}), f'{where} env:')
            if 'GITHUB_TOKEN' in job_env:
                findings.append(f'{where}: the job sets GITHUB_TOKEN for every step')
            installs = [
                (label, step)
                for label, step in steps[: program[0]]
                if any(_installs_the_projects_plugins(command) for command in _step_pulumi_commands(step, label))
            ]
            if not installs:
                findings.append(f'{where}: no step installs the project plugins before {steps[program[0]][0]}')
            for label, step in installs:
                token = mapping(step.get('env', {}), f'{label} env:').get('GITHUB_TOKEN')
                if not (isinstance(token, str) and JOB_TOKEN.match(token)):
                    findings.append(f"{label}: the plugin install's GITHUB_TOKEN is {token!r}")
            for index in program:
                label, step = steps[index]
                if 'GITHUB_TOKEN' in mapping(step.get('env', {}), f'{label} env:'):
                    findings.append(f'{label}: runs the program with GITHUB_TOKEN set')

    # A read that stopped finding the plan and the apply would pass on nothing.
    assert {'workflows/deploy.yml: plan-physical', 'workflows/deploy.yml: up-physical'} <= set(held), held
    assert findings == [], findings
