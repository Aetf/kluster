"""Which deployed stacks `deploy.yml`'s `detect` job selects for a push to `main` (framework/ci.md §3).

`deploy_affected` applies a fail-closed leaf-node path allowlist backed by
structural boundaries (`import-linter` Contracts 7 and 8 in `pyproject.toml`
and stack-scoped version loading in `kluster.lib.versions`).

The cases below verify:
- Contract 7 in `pyproject.toml` covers every application subpackage under
  `src/kluster/components/apps/` and Contract 8's `forbidden_modules` stays
  equal to `deploy_affected.INERT_SCRIPTS` (with `credentials` excluded);
- every `versions/*.yaml` file loads under its stack scope and non-`apps`
  stacks cannot read keys from `versions/apps.yaml`;
- `apps` leaf paths (`versions/apps.yaml`, `Pulumi.apps.yaml`,
  `src/kluster/stacks/apps.py`, and subdirectories under
  `src/kluster/components/apps/`) narrow deploys to `apps` alone;
- top-level files under `src/kluster/components/apps/`, `credentials/`
  scripts, non-`apps` `versions/*.yaml` files, `Pulumi.yaml`, non-`apps`
  stack files, shared code, and unknown paths fall back conservatively to all
  deployed stacks;
- inert paths (docs, tests, operator stacks, workstation/non-deploy scripts)
  affect no deployed stack;
- effective base widening against the last successful `deploy.yml` run on
  `main` covers cancelled pending runs and failed deploys, and fails closed
  on API/transport/git errors (`OSError` and `http.client.HTTPException`);
- standalone execution under `python3 -I -S` with no virtualenv.
"""

from __future__ import annotations

import http.client
import json
import os
import sys
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import process_sessions
import pytest
from workflow_files import GITHUB, mapping, read_workflow, workflow_jobs

from kluster.lib.versions import VERSIONS_DIR, Versions, read_versions
from kluster.scripts import deploy_affected

ROOT = Path(__file__).parent.parent
DEPLOY = GITHUB / 'workflows' / 'deploy.yml'
BASE = 'b' * 40
HEAD = 'a' * 40
EARLIER = 'c' * 40
DIVERGED = 'd' * 40


def _diff_z(*entries: tuple[str, ...]) -> str:
    """Format entries as `git diff --name-status -z` NUL-delimited output."""
    tokens: list[str] = []
    for entry in entries:
        tokens.extend(entry)
    return '\0'.join(tokens) + '\0' if tokens else ''


@dataclass
class FakeRunner:
    """Stand-in for `git` commands invoked by `deploy_affected`."""

    diff_stdout: str = ''
    diff_by_range: dict[str, str] = field(default_factory=dict)
    diff_returncode: int = 0
    ancestors: set[tuple[str, str]] = field(default_factory=set)
    merge_base_error: bool = False
    diff_ranges_called: list[str] = field(default_factory=list)

    def __call__(self, command: Sequence[str], stdin: str) -> deploy_affected.Ran:
        _ = stdin
        if command[0] == 'git':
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
        return deploy_affected.Ran(1, '', f'unexpected command: {command!r}')


@dataclass
class FakeFetcher:
    """Stand-in for `deploy_affected.HttpGet`."""

    status: int = 200
    body: str = ''
    error: Exception | None = None
    calls: list[tuple[str, Mapping[str, str]]] = field(default_factory=list)

    def __call__(self, url: str, headers: Mapping[str, str]) -> tuple[int, str]:
        self.calls.append((url, dict(headers)))
        if self.error is not None:
            raise self.error
        return self.status, self.body


def _detect(
    *entries: tuple[str, ...],
    event_name: str = 'push',
    base: str = BASE,
    head: str = HEAD,
    diff_returncode: int = 0,
) -> deploy_affected.Detection:
    runner = FakeRunner(diff_stdout=_diff_z(*entries), diff_returncode=diff_returncode)
    return deploy_affected.detect_affected(
        event_name=event_name,
        base=base,
        head=head,
        root=ROOT,
        runner=runner,
    )


def _import_contracts() -> list[dict[str, object]]:
    config = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))
    linter = cast('dict[str, object]', cast('dict[str, object]', config['tool'])['importlinter'])
    return cast('list[dict[str, object]]', linter['contracts'])


# --------------------------------------------------------------------------
# Structural contract alignment with `pyproject.toml` and `versions/`.


def test_inert_scripts_matches_import_linter_contract_8() -> None:
    """`deploy_affected.INERT_SCRIPTS` and Contract 8's `forbidden_modules` stay one list."""
    (contract,) = [c for c in _import_contracts() if c.get('name') == 'Deploy scripts import no inert scripts']
    forbidden = set(cast('list[str]', contract['forbidden_modules']))
    expected = {f'kluster.scripts.{entry.removesuffix(".py")}' for entry in deploy_affected.INERT_SCRIPTS}
    assert forbidden == expected
    assert 'credentials' not in deploy_affected.INERT_SCRIPTS


def test_app_subpackage_contract_7_covers_every_app_subpackage() -> None:
    """Contract 7 forbids every subdirectory under `src/kluster/components/apps/` from non-`apps` stacks."""
    (contract,) = [
        c for c in _import_contracts() if c.get('name') == 'Only the apps stack imports application subpackages'
    ]
    forbidden = set(cast('list[str]', contract['forbidden_modules']))
    apps_dir = ROOT / 'src' / 'kluster' / 'components' / 'apps'
    subpackages = {
        f'kluster.components.apps.{entry.name}'
        for entry in apps_dir.iterdir()
        if entry.is_dir() and not entry.name.startswith('_')
    }
    assert subpackages, 'no application subpackages found'
    assert forbidden == subpackages


def test_stack_scoped_versions_files_isolate_apps_yaml() -> None:
    """Every `versions/*.yaml` parses under its stack scope, and non-`apps` stacks never see `versions/apps.yaml`."""
    apps_only_keys = set(read_versions(VERSIONS_DIR, stack='apps').keys()) - set(
        read_versions(VERSIONS_DIR, stack='shared').keys()
    )
    assert apps_only_keys, 'versions/apps.yaml holds no apps-only pins'
    sample_image = next(
        k.removeprefix('versions:image-') for k in sorted(apps_only_keys) if k.startswith('versions:image-')
    )

    assert Versions(read_versions(VERSIONS_DIR, stack='apps')).image[sample_image].digest
    assert Versions(read_versions(VERSIONS_DIR, stack='physical')).talos
    assert Versions(read_versions(VERSIONS_DIR, stack='k8s-base')).chart['cilium'].version

    for stack in ('physical', 'dns', 'k8s-base'):
        scoped = Versions(read_versions(VERSIONS_DIR, stack=stack))
        with pytest.raises(KeyError, match=f'versions:image-{sample_image}'):
            _ = scoped.image[sample_image]


# --------------------------------------------------------------------------
# Leaf `apps` paths.


@pytest.mark.parametrize(
    'path',
    [
        'versions/apps.yaml',
        'Pulumi.apps.yaml',
        'src/kluster/stacks/apps.py',
        'src/kluster/components/apps/immich/__init__.py',
        'src/kluster/components/apps/authelia/templates/configuration.yml.j2',
        'src/kluster/components/apps/memhub/server.py',
        'src/kluster/components/apps/qbittorrent/settings.py',
    ],
)
def test_apps_leaf_paths_select_apps_only(path: str) -> None:
    result = _detect(('M', path))
    assert result.stacks == frozenset({'apps'})
    assert not result.fallback


def test_deleted_and_renamed_paths_check_both_sides() -> None:
    deleted = _detect(('D', 'src/kluster/components/apps/immich/removed_helper.py'))
    assert deleted.stacks == frozenset({'apps'})
    assert not deleted.fallback

    inert_to_apps = _detect(('R100', 'docs/old.md', 'versions/apps.yaml'))
    assert inert_to_apps.stacks == frozenset({'apps'})
    assert not inert_to_apps.fallback

    apps_to_shared = _detect(
        ('R100', 'src/kluster/components/apps/immich/helper.py', 'src/kluster/components/apps/storage.py')
    )
    assert apps_to_shared.stacks == deploy_affected.ALL_STACKS
    assert apps_to_shared.fallback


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
        'src/kluster/stacks/github.py',
        'src/kluster/stacks/state_backend.py',
        'src/kluster/scripts/dispatch/cli.py',
        'src/kluster/scripts/alert.py',
        'src/kluster/scripts/noop_automerge.py',
        'src/kluster/scripts/prose.py',
    ],
)
def test_inert_paths_affect_no_deployed_stacks(path: str) -> None:
    result = _detect(('M', path))
    assert result.stacks == frozenset()
    assert not result.fallback


def test_inert_plus_apps_leaf_selects_apps_only() -> None:
    result = _detect(('M', 'docs/framework/ci.md'), ('M', 'versions/apps.yaml'))
    assert result.stacks == frozenset({'apps'})
    assert not result.fallback


# --------------------------------------------------------------------------
# Conservative fallbacks (everything outside inert and `apps` leaf).


@pytest.mark.parametrize(
    'path',
    [
        'versions/physical.yaml',
        'versions/k8s-base.yaml',
        'versions/shared.yaml',
        'Pulumi.yaml',
        'Pulumi.physical.yaml',
        'Pulumi.dns.yaml',
        'Pulumi.k8s-base.yaml',
        'src/kluster/components/apps/storage.py',
        'src/kluster/components/apps/database.py',
        'src/kluster/components/apps/exposure.py',
        'src/kluster/components/apps/__init__.py',
        'src/kluster/components/gateway/unifi.py',
        'src/kluster/components/dns/zone.py',
        'src/kluster/components/monitoring/oci_pull.py',
        'src/kluster/conventions/routes.py',
        'src/kluster/lib/versions.py',
        'src/kluster/providers/device_files/provider.py',
        'src/kluster/scripts/credentials/workstation.py',
        'src/kluster/scripts/stack_up.py',
        'src/kluster/scripts/deploy_affected.py',
        'src/kluster/scripts/__init__.py',
        'src/kluster/main.py',
        'pyproject.toml',
        'uv.lock',
        'mise.toml',
        '.github/workflows/deploy.yml',
        'sdks/crds/pulumi_crds/__init__.py',
        'packages/crds/crds.yaml',
        'unknown/top-level/file.txt',
    ],
)
def test_non_leaf_and_shared_paths_fall_back_to_all_stacks(path: str) -> None:
    result = _detect(('M', path))
    assert result.stacks == deploy_affected.ALL_STACKS
    assert result.fallback


def test_workflow_dispatch_falls_back_to_all_stacks() -> None:
    result = _detect(('M', 'docs/framework/ci.md'), event_name='workflow_dispatch')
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
def test_missing_or_zero_sha_falls_back_to_all_stacks(base: str, head: str) -> None:
    result = _detect(('M', 'docs/framework/ci.md'), base=base, head=head)
    assert result.stacks == deploy_affected.ALL_STACKS
    assert result.fallback


def test_git_diff_failure_falls_back_to_all_stacks() -> None:
    result = _detect(diff_returncode=128)
    assert result.stacks == deploy_affected.ALL_STACKS
    assert result.fallback


def test_empty_diff_affects_no_stacks() -> None:
    result = _detect()
    assert result.stacks == frozenset()
    assert not result.fallback


# --------------------------------------------------------------------------
# Effective base widening via Actions API.


def _runs_payload(head_sha: str | None) -> str:
    runs = [] if head_sha is None else [{'head_sha': head_sha}]
    return json.dumps({'workflow_runs': runs})


def test_matching_last_deployed_sha_diffs_base_to_head() -> None:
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


def test_widened_last_deployed_sha_covers_cancelled_pending_commit() -> None:
    """When a pending `apps` commit was cancelled before a docs-only push, widening to `EARLIER` catches `apps`."""
    runner = FakeRunner(
        diff_by_range={
            f'{BASE}..{HEAD}': _diff_z(('M', 'docs/framework/ci.md')),
            f'{EARLIER}..{HEAD}': _diff_z(
                ('M', 'versions/apps.yaml'),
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
        repository='Aetf/kluster',
        token='tok-test',
        fetcher=fetcher,
    )
    assert result.stacks == frozenset({'apps'})
    assert not result.fallback
    assert runner.diff_ranges_called == [f'{EARLIER}..{HEAD}']
    assert any('widened base' in reason for reason in result.reasons)


def test_last_deployed_between_base_and_head_keeps_base() -> None:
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
        pytest.param(FakeFetcher(error=http.client.IncompleteRead(b'')), id='http-exception'),
        pytest.param(FakeFetcher(status=200, body='not-json'), id='invalid-json'),
        pytest.param(FakeFetcher(status=200, body=_runs_payload(None)), id='no-prior-runs'),
    ],
)
def test_actions_api_failure_falls_back_to_all_stacks(fetcher: FakeFetcher) -> None:
    runner = FakeRunner(diff_stdout=_diff_z(('M', 'docs/framework/ci.md')))
    result = deploy_affected.detect_affected(
        event_name='push',
        base=BASE,
        head=HEAD,
        root=ROOT,
        runner=runner,
        repository='Aetf/kluster',
        fetcher=fetcher,
    )
    assert result.stacks == deploy_affected.ALL_STACKS
    assert result.fallback


def test_non_ancestor_last_deployed_sha_falls_back_to_all_stacks() -> None:
    runner = FakeRunner(
        diff_stdout=_diff_z(('M', 'docs/framework/ci.md')),
        ancestors={(BASE, HEAD)},
    )
    fetcher = FakeFetcher(status=200, body=_runs_payload(DIVERGED))
    result = deploy_affected.detect_affected(
        event_name='push',
        base=BASE,
        head=HEAD,
        root=ROOT,
        runner=runner,
        repository='Aetf/kluster',
        fetcher=fetcher,
    )
    assert result.stacks == deploy_affected.ALL_STACKS
    assert result.fallback


def test_merge_base_error_falls_back_to_all_stacks() -> None:
    runner = FakeRunner(diff_stdout=_diff_z(('M', 'docs/framework/ci.md')), merge_base_error=True)
    fetcher = FakeFetcher(status=200, body=_runs_payload(EARLIER))
    result = deploy_affected.detect_affected(
        event_name='push',
        base=BASE,
        head=HEAD,
        root=ROOT,
        runner=runner,
        repository='Aetf/kluster',
        fetcher=fetcher,
    )
    assert result.stacks == deploy_affected.ALL_STACKS
    assert result.fallback


# --------------------------------------------------------------------------
# CLI output, `deploy.yml` contract, and standalone `python3 -I -S` execution.


def test_main_writes_github_output_flags(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    output = tmp_path / 'github_output'
    runner = FakeRunner(diff_stdout=_diff_z(('M', 'versions/apps.yaml')))
    rc = deploy_affected.main(
        argv=['--event', 'push', '--base', BASE, '--head', HEAD, '--root', str(ROOT)],
        environ={'GITHUB_OUTPUT': str(output)},
        runner=runner,
    )
    assert rc == 0
    captured = capsys.readouterr().out
    assert 'Affected stacks: apps' in captured
    assert output.read_text(encoding='utf-8').splitlines() == [
        'physical=false',
        'dns=false',
        'k8s-base=false',
        'apps=true',
    ]


def test_standalone_isolated_python_execution(tmp_path: Path) -> None:
    """`python3 -I -S src/kluster/scripts/deploy_affected.py` runs with zero third-party packages."""
    output = tmp_path / 'github_output'
    env = {
        'PATH': os.environ.get('PATH', ''),
        'EVENT_NAME': 'workflow_dispatch',
        'GITHUB_OUTPUT': str(output),
    }
    done = process_sessions.run(
        [sys.executable, '-I', '-S', 'src/kluster/scripts/deploy_affected.py'],
        cwd=ROOT,
        env=env,
        text=True,
        timeout=30,
    )
    assert done.returncode == 0, done.stderr
    assert 'Affected stacks: physical, dns, k8s-base, apps' in done.stdout
    assert output.read_text(encoding='utf-8').splitlines() == [
        'physical=true',
        'dns=true',
        'k8s-base=true',
        'apps=true',
    ]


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
