"""Which deployed stacks `deploy.yml`'s `detect` job selects for a push to `main` (framework/ci.md §3).

`deploy_affected` inspects the commit range's changed paths against each
deployed stack's AST import closure and `Pulumi.yaml`'s `versions:*` pins,
falling back conservatively to all deployed stacks whenever impact cannot
be statically proven.

The cases below verify:
- every `versions:*` key currently in `Pulumi.yaml` resolves to a non-empty
  subset of deployed stacks (with `not fallback` for every wired key), with
  exact spot-checks across literals, imported module constants (`STACK_CHART`),
  gateway service pins, and component-level version reads;
- real repository import closures for stack modules, embedded `.py` template
  programs loaded via `templates.load`, shared conventions, data and template
  files, deleted/renamed paths, deploy scripts, and operator-only stacks;
- effective base widening against the last successful `deploy.yml` run on
  `main` so cancelled pending runs and failed deploys are never skipped;
- fail-closed `versions` AST scanning for bare/relative imports and
  non-subscripted or dynamic accesses;
- inert paths that affect no deployed stack;
- conservative fallbacks on `workflow_dispatch`, missing/zero SHAs, API and
  tool failures, non-`versions:` `Pulumi.yaml` edits, unknown `versions:*`
  keys, and shared infrastructure files;
- standalone execution under `python3 -I -S` with no virtualenv.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import process_sessions
import pytest
import yaml
from workflow_files import GITHUB, mapping, read_workflow, workflow_jobs

from kluster.scripts import deploy_affected

ROOT = Path(__file__).parent.parent
DEPLOY = GITHUB / 'workflows' / 'deploy.yml'
BASE = 'b' * 40
HEAD = 'a' * 40
EARLIER = 'c' * 40
DIVERGED = 'd' * 40

#: Wave D pins present in `Pulumi.yaml` before `apps.py` wires them in.
UNWIRED_VERSION_KEYS: frozenset[str] = frozenset({'versions:image-qbittorrent', 'versions:image-seedwatch'})


def _diff_z(*entries: tuple[str, ...]) -> str:
    """Format entries as `git diff --name-status -z` NUL-delimited output."""
    tokens: list[str] = []
    for entry in entries:
        tokens.extend(entry)
    return '\0'.join(tokens) + '\0' if tokens else ''


@dataclass
class FakeRunner:
    """Stand-in for `git` and `yq`, parsing YAML via PyYAML."""

    diff_stdout: str = ''
    diff_by_range: dict[str, str] = field(default_factory=dict)
    diff_returncode: int = 0
    files: dict[tuple[str, str], str] = field(default_factory=dict)
    ancestors: set[tuple[str, str]] = field(default_factory=set)
    merge_base_error: bool = False
    yq_fails: bool = False
    diff_ranges_called: list[str] = field(default_factory=list)

    def __call__(self, command: Sequence[str], stdin: str) -> deploy_affected.Ran:
        if command[0] == 'yq':
            if self.yq_fails:
                return deploy_affected.Ran(1, '', 'yq error')
            return deploy_affected.Ran(0, json.dumps(yaml.safe_load(stdin)), '')
        if command[0] == 'git':
            # Format: ['git', '-C', '<root>', subcommand, ...]
            sub = command[3] if len(command) > 3 and command[1] == '-C' else command[1]
            if sub == 'diff':
                spec = command[-1]
                self.diff_ranges_called.append(spec)
                if self.diff_returncode:
                    return deploy_affected.Ran(self.diff_returncode, '', 'diff failed')
                stdout = self.diff_by_range.get(spec, self.diff_stdout)
                return deploy_affected.Ran(0, stdout, '')
            if sub == 'merge-base' and '--is-ancestor' in command:
                if self.merge_base_error:
                    return deploy_affected.Ran(128, '', 'fatal: Not a valid commit name')
                ancestor, descendant = command[-2], command[-1]
                is_anc = ancestor == descendant or (ancestor, descendant) in self.ancestors
                return deploy_affected.Ran(0 if is_anc else 1, '', '')
            if sub == 'show':
                spec = command[-1]
                rev, _, path = spec.partition(':')
                if (rev, path) not in self.files:
                    return deploy_affected.Ran(128, '', f'path {spec} not found')
                return deploy_affected.Ran(0, self.files[(rev, path)], '')
        raise AssertionError(f'unexpected command: {command}')


@dataclass
class FakeFetcher:
    """Stand-in for GitHub Actions REST API GET calls."""

    status: int = 200
    body: str = ''
    error: OSError | None = None
    calls: list[tuple[str, Mapping[str, str]]] = field(default_factory=list)

    def __call__(self, url: str, headers: Mapping[str, str]) -> tuple[int, str]:
        self.calls.append((url, dict(headers)))
        if self.error is not None:
            raise self.error
        return self.status, self.body


@pytest.fixture(scope='module')
def repo_graph() -> deploy_affected.RepoGraph:
    """Build the repository's static import and version-consumer graph once for the module."""
    return deploy_affected.build_repo_graph(ROOT)


def _detect(
    *entries: tuple[str, ...],
    graph: deploy_affected.RepoGraph | None = None,
    event_name: str = 'push',
    base: str = BASE,
    head: str = HEAD,
    files: dict[tuple[str, str], str] | None = None,
    diff_returncode: int = 0,
    yq_fails: bool = False,
) -> deploy_affected.Detection:
    runner = FakeRunner(
        diff_stdout=_diff_z(*entries),
        diff_returncode=diff_returncode,
        files=files or {},
        yq_fails=yq_fails,
    )
    return deploy_affected.detect_affected(
        event_name=event_name,
        base=base,
        head=head,
        root=ROOT,
        runner=runner,
        graph=graph,
    )


# --------------------------------------------------------------------------
# Pulumi.yaml versions:* key resolution.


def test_every_versions_key_in_pulumi_yaml_resolves_to_non_empty_deployed_stacks(
    repo_graph: deploy_affected.RepoGraph,
) -> None:
    """Every wired `versions:*` key resolves without fallback; unwired Wave D keys fall back conservatively."""
    raw = (ROOT / 'Pulumi.yaml').read_text(encoding='utf-8')
    doc = cast('dict[str, object]', yaml.safe_load(raw))
    config = cast('dict[str, object]', doc['config'])
    version_keys = sorted(key for key in config if key.startswith(deploy_affected.VERSIONS_PREFIX))
    assert version_keys, 'no versions:* keys found in Pulumi.yaml'

    # Static consumer map must have no unresolved dynamic subscripts on the real tree.
    assert repo_graph.unresolved_version_kinds == {}

    for key in version_keys:
        mutated_doc = {
            **doc,
            'config': {**config, key: 'mutated-sentinel-value'},
        }
        mutated_yaml = yaml.safe_dump(mutated_doc, sort_keys=False)
        result = _detect(
            ('M', 'Pulumi.yaml'),
            graph=repo_graph,
            files={(BASE, 'Pulumi.yaml'): raw, (HEAD, 'Pulumi.yaml'): mutated_yaml},
        )
        assert result.stacks, f'{key} resolved to empty stack set'
        assert result.stacks <= deploy_affected.ALL_STACKS
        if key in UNWIRED_VERSION_KEYS:
            assert result.fallback, f'{key} is now wired; remove it from UNWIRED_VERSION_KEYS'
        else:
            assert not result.fallback, f'wired key {key} unexpectedly fell back to all stacks: {result.reasons}'


@pytest.mark.parametrize(
    ('key', 'expected'),
    [
        ('versions:image-immich-database', frozenset({'apps'})),
        ('versions:chart-cilium', frozenset({'k8s-base'})),
        ('versions:chart-victoria-metrics-k8s-stack', frozenset({'k8s-base'})),
        ('versions:manifest-gateway-api', frozenset({'k8s-base'})),
        ('versions:image-gateway-caddy', frozenset({'physical'})),
        ('versions:image-gateway-adguard-alice', frozenset({'physical'})),
        ('versions:image-start-wait', frozenset({'apps'})),
        ('versions:image-claim-release', frozenset({'apps', 'k8s-base'})),
        ('versions:talos', frozenset({'physical'})),
        ('versions:kubernetes', frozenset({'physical'})),
    ],
)
def test_versions_key_exact_stack_mappings(
    repo_graph: deploy_affected.RepoGraph, key: str, expected: frozenset[str]
) -> None:
    """Spot-check exact stack attribution across literals, imported constants, gateway pins, and components."""
    assert repo_graph.version_consumers[key] == expected

    base_yaml = f'name: kluster-py\nconfig:\n  {key}: old\n'
    head_yaml = f'name: kluster-py\nconfig:\n  {key}: new\n'
    result = _detect(
        ('M', 'Pulumi.yaml'),
        graph=repo_graph,
        files={(BASE, 'Pulumi.yaml'): base_yaml, (HEAD, 'Pulumi.yaml'): head_yaml},
    )
    assert result.stacks == expected
    assert not result.fallback


def test_pulumi_yaml_comment_only_change_affects_no_stacks(repo_graph: deploy_affected.RepoGraph) -> None:
    base_yaml = 'name: kluster-py\n# old comment\nconfig:\n  versions:talos: v1.0.0\n'
    head_yaml = 'name: kluster-py\n# new comment\nconfig:\n  versions:talos: v1.0.0\n'
    result = _detect(
        ('M', 'Pulumi.yaml'),
        graph=repo_graph,
        files={(BASE, 'Pulumi.yaml'): base_yaml, (HEAD, 'Pulumi.yaml'): head_yaml},
    )
    assert result.stacks == frozenset()
    assert not result.fallback


def test_pulumi_yaml_multiple_keys_union_their_stacks(repo_graph: deploy_affected.RepoGraph) -> None:
    base_yaml = 'name: kluster-py\nconfig:\n  versions:talos: v1.0.0\n  versions:image-immich-database: a\n'
    head_yaml = 'name: kluster-py\nconfig:\n  versions:talos: v1.1.0\n  versions:image-immich-database: b\n'
    result = _detect(
        ('M', 'Pulumi.yaml'),
        graph=repo_graph,
        files={(BASE, 'Pulumi.yaml'): base_yaml, (HEAD, 'Pulumi.yaml'): head_yaml},
    )
    assert result.stacks == frozenset({'physical', 'apps'})
    assert not result.fallback


# --------------------------------------------------------------------------
# Real repository import closures and src/ paths.


@pytest.mark.parametrize(
    ('path', 'expected'),
    [
        ('src/kluster/components/apps/immich/__init__.py', frozenset({'apps'})),
        ('src/kluster/components/dns/zone.py', frozenset({'dns', 'k8s-base', 'apps'})),
        ('src/kluster/components/gateway/unifi.py', frozenset({'physical'})),
        ('src/kluster/conventions/routes.py', deploy_affected.ALL_STACKS),
        ('src/kluster/components/homelab/templates/domain.xslt.j2', frozenset({'physical'})),
        ('src/kluster/components/apps/authelia/templates/configuration.yml.j2', frozenset({'apps'})),
        ('src/kluster/components/local_path/templates/setup', frozenset({'k8s-base'})),
        ('src/kluster/stacks/github.py', frozenset[str]()),
        ('src/kluster/stacks/state_backend.py', frozenset[str]()),
        ('Pulumi.physical.yaml', frozenset({'physical'})),
        ('Pulumi.dns.yaml', frozenset({'dns'})),
        ('Pulumi.k8s-base.yaml', frozenset({'k8s-base'})),
        ('Pulumi.apps.yaml', frozenset({'apps'})),
    ],
)
def test_real_repo_paths_map_to_expected_stacks(
    repo_graph: deploy_affected.RepoGraph, path: str, expected: frozenset[str]
) -> None:
    result = _detect(('M', path), graph=repo_graph)
    assert result.stacks == expected
    assert not result.fallback


def test_deleted_and_renamed_python_files_use_both_paths_and_enclosing_package(
    repo_graph: deploy_affected.RepoGraph,
) -> None:
    deleted = _detect(('D', 'src/kluster/components/apps/immich/removed_helper.py'), graph=repo_graph)
    assert deleted.stacks == frozenset({'apps'})
    assert not deleted.fallback

    renamed = _detect(
        ('R100', 'src/kluster/components/gateway/removed_helper.py', 'src/kluster/components/apps/immich/__init__.py'),
        graph=repo_graph,
    )
    assert renamed.stacks == frozenset({'physical', 'apps'})
    assert not renamed.fallback


# --------------------------------------------------------------------------
# Inert paths.


@pytest.mark.parametrize(
    'path',
    [
        'docs/framework/ci.md',
        'README.md',
        'AGENTS.md',
        'tests/test_deploy_affected.py',
        'docker/seedwatch.conf',
        'renovate.json5',
        '.vscode/ltex.dictionary.en-US.txt',
        '.gitignore',
        'checkpoints/state-backend.json',
        'escrow/RECIPIENTS',
        'bin/prepare-container',
        '.claude/settings.json',
        'justfile',
        'LICENSE-MIT',
        'Pulumi.github.yaml',
        'Pulumi.state-backend.yaml',
        'src/kluster/scripts/dispatch/cli.py',
        'src/kluster/scripts/credentials/cli.py',
        'src/kluster/scripts/alert.py',
        'src/kluster/scripts/noop_automerge.py',
    ],
)
def test_inert_paths_affect_no_deployed_stacks(repo_graph: deploy_affected.RepoGraph, path: str) -> None:
    result = _detect(('M', path), graph=repo_graph)
    assert result.stacks == frozenset()
    assert not result.fallback


# --------------------------------------------------------------------------
# Conservative fallbacks.


def test_workflow_dispatch_falls_back_to_all_stacks(repo_graph: deploy_affected.RepoGraph) -> None:
    result = _detect(('M', 'docs/framework/ci.md'), graph=repo_graph, event_name='workflow_dispatch')
    assert result.stacks == deploy_affected.ALL_STACKS
    assert result.fallback


@pytest.mark.parametrize(
    ('base', 'head'),
    [
        ('', HEAD),
        ('0' * 40, HEAD),
        (BASE, ''),
    ],
    ids=['empty-base', 'zero-base', 'empty-head'],
)
def test_missing_or_zero_sha_falls_back_to_all_stacks(
    repo_graph: deploy_affected.RepoGraph, base: str, head: str
) -> None:
    result = _detect(('M', 'docs/framework/ci.md'), graph=repo_graph, base=base, head=head)
    assert result.stacks == deploy_affected.ALL_STACKS
    assert result.fallback


def test_git_diff_failure_falls_back_to_all_stacks(repo_graph: deploy_affected.RepoGraph) -> None:
    result = _detect(graph=repo_graph, diff_returncode=128)
    assert result.stacks == deploy_affected.ALL_STACKS
    assert result.fallback


@pytest.mark.parametrize(
    ('base_yaml', 'head_yaml'),
    [
        (
            'name: kluster-py\npackages:\n  b2:\n    version: 1.0.0\nconfig:\n  versions:talos: v1.0.0\n',
            'name: kluster-py\npackages:\n  b2:\n    version: 1.1.0\nconfig:\n  versions:talos: v1.0.0\n',
        ),
        (
            'name: kluster-py\nconfig:\n  other:key: true\n',
            'name: kluster-py\nconfig:\n  other:key: 1\n',
        ),
        (
            'name: kluster-py\nconfig:\n  versions:image-nonexistent: a\n',
            'name: kluster-py\nconfig:\n  versions:image-nonexistent: b\n',
        ),
    ],
    ids=['packages-block-changed', 'non-versions-config-retyped', 'unknown-versions-key'],
)
def test_pulumi_yaml_ambiguous_changes_fall_back_to_all_stacks(
    repo_graph: deploy_affected.RepoGraph, base_yaml: str, head_yaml: str
) -> None:
    result = _detect(
        ('M', 'Pulumi.yaml'),
        graph=repo_graph,
        files={(BASE, 'Pulumi.yaml'): base_yaml, (HEAD, 'Pulumi.yaml'): head_yaml},
    )
    assert result.stacks == deploy_affected.ALL_STACKS
    assert result.fallback


def test_yq_failure_falls_back_to_all_stacks(repo_graph: deploy_affected.RepoGraph) -> None:
    yaml_text = 'name: kluster-py\nconfig:\n  versions:talos: v1.0.0\n'
    result = _detect(
        ('M', 'Pulumi.yaml'),
        graph=repo_graph,
        files={(BASE, 'Pulumi.yaml'): yaml_text, (HEAD, 'Pulumi.yaml'): yaml_text},
        yq_fails=True,
    )
    assert result.stacks == deploy_affected.ALL_STACKS
    assert result.fallback


@pytest.mark.parametrize(
    'path',
    [
        '.github/workflows/deploy.yml',
        'mise.toml',
        'mise.lock',
        'pyproject.toml',
        'uv.lock',
        '.python-version',
        '__main__.py',
        'sdks/b2/pulumi_b2/provider.py',
        'packages/crds/crds.yaml',
        'src/kluster/stacks/__init__.py',
        'src/kluster/main.py',
        'src/kluster/scripts/stack_up.py',
        'src/kluster/scripts/state_backend/locks.py',
        'src/kluster/scripts/credentials/workstation.py',
        'src/kluster/scripts/deploy_affected.py',
        'src/kluster/scripts/unclassified_new_script.py',
        'src/kluster/lib/state_only.py',
    ],
)
def test_shared_and_deploy_script_paths_fall_back_to_all_stacks(
    repo_graph: deploy_affected.RepoGraph, path: str
) -> None:
    result = _detect(('M', path), graph=repo_graph)
    assert result.stacks == deploy_affected.ALL_STACKS
    assert result.fallback


# --------------------------------------------------------------------------
# Standalone `python3 -I -S` execution and workflow wiring.


def test_runs_under_isolated_python_without_site_packages(tmp_path: Path) -> None:
    """`deploy_affected.py` runs under `python3 -I -S` with no virtualenv and writes all stack outputs."""
    output_file = tmp_path / 'github_output'
    output_file.touch()

    done = process_sessions.run(
        [sys.executable, '-I', '-S', 'src/kluster/scripts/deploy_affected.py'],
        cwd=ROOT,
        env={
            'PATH': os.environ.get('PATH', '/usr/bin:/bin'),
            'EVENT_NAME': 'workflow_dispatch',
            'BASE_SHA': '',
            'HEAD_SHA': '',
            'GITHUB_OUTPUT': str(output_file),
        },
        text=True,
        timeout=30,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    written = dict(line.split('=', 1) for line in output_file.read_text(encoding='utf-8').splitlines())
    assert written == dict.fromkeys(deploy_affected.DEPLOYED_STACKS, 'true')


def test_deploy_workflow_detect_job_wires_script_and_outputs() -> None:
    """`deploy.yml`'s `detect` job runs `deploy_affected.py` under `python3 -I -S` with API access and stack outputs."""
    jobs = workflow_jobs(read_workflow(DEPLOY), 'deploy.yml')
    detect = jobs['detect']
    permissions = mapping(detect.get('permissions'), 'deploy.yml detect permissions:')
    assert permissions == {'contents': 'read', 'actions': 'read'}

    outputs = mapping(detect.get('outputs'), 'deploy.yml detect outputs:')
    assert set(outputs) == set(deploy_affected.DEPLOYED_STACKS)

    steps = [mapping(step, 'deploy.yml detect step') for step in cast('list[object]', detect.get('steps'))]
    (run_step,) = [step for step in steps if 'deploy_affected.py' in str(step.get('run', ''))]
    assert 'python3 -I -S src/kluster/scripts/deploy_affected.py' in str(run_step['run'])
    env = mapping(run_step.get('env'), 'deploy.yml detect step env:')
    assert env['GITHUB_REPOSITORY'] == '${{ github.repository }}'
    assert env['GITHUB_TOKEN'] == '${{ github.token }}'


# --------------------------------------------------------------------------
# Embedded `.py` template programs loaded via `templates.load` (Blocking 1).


@pytest.mark.parametrize(
    ('path', 'expected'),
    [
        ('src/kluster/components/gateway/ddns_program.py', frozenset({'physical'})),
        ('src/kluster/components/apps/memhub/server.py', frozenset({'apps'})),
        ('src/kluster/components/apps/restore_drill.py', frozenset({'apps', 'k8s-base'})),
        ('src/kluster/components/monitoring/commenter.py', frozenset({'apps', 'k8s-base'})),
        ('src/kluster/components/monitoring/node_disk_check.py', frozenset({'apps', 'k8s-base'})),
        ('src/kluster/components/monitoring/oci_pull.py', frozenset({'apps', 'k8s-base'})),
        ('src/kluster/components/monitoring/state_backend_check.py', frozenset({'apps', 'k8s-base'})),
        ('src/kluster/components/monitoring/state_backend_checkpoint.py', frozenset({'apps', 'k8s-base'})),
    ],
)
def test_embedded_python_template_programs_attribute_to_enclosing_package(
    repo_graph: deploy_affected.RepoGraph, path: str, expected: frozenset[str]
) -> None:
    """Existing `.py` files loaded as text via `templates.load` never silently skip their owning stack."""
    result = _detect(('M', path), graph=repo_graph)
    assert result.stacks == expected
    assert not result.fallback


def test_unwired_component_python_file_falls_back_conservatively(repo_graph: deploy_affected.RepoGraph) -> None:
    """An existing `.py` file neither in any deployed stack nor in an operator-only stack falls back to all stacks."""
    result = _detect(('M', 'src/kluster/components/apps/qbittorrent/settings.py'), graph=repo_graph)
    assert result.stacks == deploy_affected.ALL_STACKS
    assert result.fallback


# --------------------------------------------------------------------------
# Effective base widening via Actions API (Blocking 2).


def _runs_payload(head_sha: str | None) -> str:
    runs = [] if head_sha is None else [{'head_sha': head_sha}]
    return json.dumps({'workflow_runs': runs})


def test_matching_last_deployed_sha_diffs_base_to_head(repo_graph: deploy_affected.RepoGraph) -> None:
    runner = FakeRunner(
        diff_by_range={f'{BASE}..{HEAD}': _diff_z(('M', 'docs/framework/ci.md'))},
        ancestors={(BASE, HEAD)},
    )
    fetcher = FakeFetcher(status=200, body=_runs_payload(BASE))

    result = deploy_affected.detect_affected(
        event_name='push',
        base=BASE,
        head=HEAD,
        root=ROOT,
        runner=runner,
        graph=repo_graph,
        repository='Aetf/kluster',
        token='tok-test',
        fetcher=fetcher,
    )
    assert result.stacks == frozenset()
    assert not result.fallback
    assert runner.diff_ranges_called == [f'{BASE}..{HEAD}']
    assert len(fetcher.calls) == 1
    url, headers = fetcher.calls[0]
    assert 'repos/Aetf/kluster/actions/workflows/deploy.yml/runs?branch=main&status=success&per_page=1' in url
    assert headers['Authorization'] == 'Bearer tok-test'


def test_widened_last_deployed_sha_covers_cancelled_pending_commit(repo_graph: deploy_affected.RepoGraph) -> None:
    """When a pending `apps` commit was cancelled before a docs-only push, widening to `EARLIER` catches `apps`."""
    runner = FakeRunner(
        diff_by_range={
            f'{BASE}..{HEAD}': _diff_z(('M', 'docs/framework/ci.md')),
            f'{EARLIER}..{HEAD}': _diff_z(
                ('M', 'src/kluster/components/apps/immich/__init__.py'),
                ('M', 'docs/framework/ci.md'),
            ),
        },
        ancestors={(EARLIER, BASE), (EARLIER, HEAD), (BASE, HEAD)},
    )
    fetcher = FakeFetcher(status=200, body=_runs_payload(EARLIER))

    result = deploy_affected.detect_affected(
        event_name='push',
        base=BASE,
        head=HEAD,
        root=ROOT,
        runner=runner,
        graph=repo_graph,
        repository='Aetf/kluster',
        token='tok-test',
        fetcher=fetcher,
    )
    assert result.stacks == frozenset({'apps'})
    assert not result.fallback
    assert runner.diff_ranges_called == [f'{EARLIER}..{HEAD}']
    assert any('widened base' in reason for reason in result.reasons)


def test_widened_base_is_also_used_for_pulumi_yaml_diff(repo_graph: deploy_affected.RepoGraph) -> None:
    """A `Pulumi.yaml` edit from a cancelled run is diffed against `EARLIER`, not `BASE`."""
    old_yaml = 'name: kluster-py\nconfig:\n  versions:image-immich-database: old\n'
    new_yaml = 'name: kluster-py\nconfig:\n  versions:image-immich-database: new\n'
    runner = FakeRunner(
        diff_by_range={f'{EARLIER}..{HEAD}': _diff_z(('M', 'Pulumi.yaml'), ('M', 'docs/framework/ci.md'))},
        files={(EARLIER, 'Pulumi.yaml'): old_yaml, (HEAD, 'Pulumi.yaml'): new_yaml},
        ancestors={(EARLIER, BASE), (EARLIER, HEAD), (BASE, HEAD)},
    )
    fetcher = FakeFetcher(status=200, body=_runs_payload(EARLIER))

    result = deploy_affected.detect_affected(
        event_name='push',
        base=BASE,
        head=HEAD,
        root=ROOT,
        runner=runner,
        graph=repo_graph,
        repository='Aetf/kluster',
        fetcher=fetcher,
    )
    assert result.stacks == frozenset({'apps'})
    assert not result.fallback


def test_last_deployed_between_base_and_head_keeps_base(repo_graph: deploy_affected.RepoGraph) -> None:
    runner = FakeRunner(
        diff_by_range={f'{BASE}..{HEAD}': _diff_z(('M', 'docs/framework/ci.md'))},
        ancestors={(BASE, HEAD)},
    )
    fetcher = FakeFetcher(status=200, body=_runs_payload(HEAD))

    result = deploy_affected.detect_affected(
        event_name='push',
        base=BASE,
        head=HEAD,
        root=ROOT,
        runner=runner,
        graph=repo_graph,
        repository='Aetf/kluster',
        fetcher=fetcher,
    )
    assert result.stacks == frozenset()
    assert not result.fallback
    assert runner.diff_ranges_called == [f'{BASE}..{HEAD}']


@pytest.mark.parametrize(
    'fetcher',
    [
        pytest.param(FakeFetcher(status=500, body=''), id='http-500'),
        pytest.param(FakeFetcher(status=403, body=''), id='http-403'),
        pytest.param(FakeFetcher(error=OSError('network down')), id='transport-error'),
        pytest.param(FakeFetcher(status=200, body='not-json'), id='invalid-json'),
        pytest.param(FakeFetcher(status=200, body=_runs_payload(None)), id='no-prior-runs'),
    ],
)
def test_actions_api_failure_falls_back_to_all_stacks(
    repo_graph: deploy_affected.RepoGraph, fetcher: FakeFetcher
) -> None:
    runner = FakeRunner(diff_stdout=_diff_z(('M', 'docs/framework/ci.md')))
    result = deploy_affected.detect_affected(
        event_name='push',
        base=BASE,
        head=HEAD,
        root=ROOT,
        runner=runner,
        graph=repo_graph,
        repository='Aetf/kluster',
        fetcher=fetcher,
    )
    assert result.stacks == deploy_affected.ALL_STACKS
    assert result.fallback


def test_non_ancestor_last_deployed_sha_falls_back_to_all_stacks(repo_graph: deploy_affected.RepoGraph) -> None:
    runner = FakeRunner(
        diff_stdout=_diff_z(('M', 'docs/framework/ci.md')),
        ancestors={(BASE, HEAD)},  # DIVERGED is not an ancestor of HEAD
    )
    fetcher = FakeFetcher(status=200, body=_runs_payload(DIVERGED))
    result = deploy_affected.detect_affected(
        event_name='push',
        base=BASE,
        head=HEAD,
        root=ROOT,
        runner=runner,
        graph=repo_graph,
        repository='Aetf/kluster',
        fetcher=fetcher,
    )
    assert result.stacks == deploy_affected.ALL_STACKS
    assert result.fallback


def test_merge_base_error_falls_back_to_all_stacks(repo_graph: deploy_affected.RepoGraph) -> None:
    runner = FakeRunner(diff_stdout=_diff_z(('M', 'docs/framework/ci.md')), merge_base_error=True)
    fetcher = FakeFetcher(status=200, body=_runs_payload(EARLIER))
    result = deploy_affected.detect_affected(
        event_name='push',
        base=BASE,
        head=HEAD,
        root=ROOT,
        runner=runner,
        graph=repo_graph,
        repository='Aetf/kluster',
        fetcher=fetcher,
    )
    assert result.stacks == deploy_affected.ALL_STACKS
    assert result.fallback


# --------------------------------------------------------------------------
# Fail-closed `versions` AST scanning (Should-fix 3).


def _write_mini_repo(tmp_path: Path, apps_body: str, k8s_body: str = '') -> Path:
    """Create a minimal repo layout under `tmp_path` with the deployed stack entrypoints."""
    src = tmp_path / 'src' / 'kluster'
    (src / '__init__.py').parent.mkdir(parents=True)
    (src / '__init__.py').write_text('', encoding='utf-8')
    (src / 'lib').mkdir()
    (src / 'lib' / '__init__.py').write_text('', encoding='utf-8')
    (src / 'lib' / 'versions.py').write_text('versions = None\n', encoding='utf-8')
    (src / 'stacks').mkdir()
    (src / 'stacks' / '__init__.py').write_text('', encoding='utf-8')
    for stack in ('physical', 'dns', 'github', 'state_backend'):
        (src / 'stacks' / f'{stack}.py').write_text('', encoding='utf-8')
    (src / 'stacks' / 'k8s_base.py').write_text(k8s_body, encoding='utf-8')
    (src / 'stacks' / 'apps.py').write_text(apps_body, encoding='utf-8')
    return tmp_path


def test_versions_scanner_resolves_bare_and_relative_imports(tmp_path: Path) -> None:
    mini = _write_mini_repo(
        tmp_path,
        apps_body="import kluster.lib.versions\nX = kluster.lib.versions.versions.image['bare-img']\n",
        k8s_body="from ..lib.versions import versions as v\nY = v.chart['rel-chart']\n",
    )
    graph = deploy_affected.build_repo_graph(mini)
    assert graph.unresolved_version_kinds == {}
    assert graph.version_consumers['versions:image-bare-img'] == frozenset({'apps'})
    assert graph.version_consumers['versions:chart-rel-chart'] == frozenset({'k8s-base'})


def test_versions_scanner_fails_closed_on_unsubscripted_mapping_and_helper_passing(tmp_path: Path) -> None:
    mini = _write_mini_repo(
        tmp_path,
        apps_body='from kluster.lib.versions import versions\nIMGS = versions.image\n',
        k8s_body="from kluster.lib.versions import versions\nX = versions.image['shared']\n",
    )
    graph = deploy_affected.build_repo_graph(mini)
    assert graph.unresolved_version_kinds == {'image': frozenset({'apps'})}

    base_yaml = 'name: kluster-py\nconfig:\n  versions:image-shared: old\n'
    head_yaml = 'name: kluster-py\nconfig:\n  versions:image-shared: new\n'
    runner = FakeRunner(
        diff_stdout=_diff_z(('M', 'Pulumi.yaml')),
        files={(BASE, 'Pulumi.yaml'): base_yaml, (HEAD, 'Pulumi.yaml'): head_yaml},
    )
    result = deploy_affected.detect_affected(
        event_name='push',
        base=BASE,
        head=HEAD,
        root=mini,
        runner=runner,
        graph=graph,
    )
    # `k8s-base` reads it directly, and `apps` has an unresolved `.image` reference -> both run!
    assert result.stacks == frozenset({'k8s-base', 'apps'})
    assert not result.fallback


@pytest.mark.parametrize(
    'apps_body',
    [
        pytest.param('from kluster.lib.versions import versions\nf(versions)\n', id='passed-to-helper'),
        pytest.param('from kluster.lib.versions import *\n', id='star-import'),
        pytest.param("from kluster.lib.versions import versions\ngetattr(versions, 'talos')\n", id='getattr-versions'),
    ],
)
def test_versions_scanner_fails_closed_on_unrecognized_versions_uses(tmp_path: Path, apps_body: str) -> None:
    mini = _write_mini_repo(tmp_path, apps_body=apps_body)
    graph = deploy_affected.build_repo_graph(mini)
    for kind in deploy_affected.ALL_VERSION_KINDS:
        assert 'apps' in graph.unresolved_version_kinds.get(kind, frozenset())
