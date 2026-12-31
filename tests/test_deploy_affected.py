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
- the paths changed since the live commit decide where the newest deployment
  names one, and where it names none, or an answer is not a whole list of paths
  over an ancestor range, every deployed stack is selected;
- the step runs as `deploy.yml` writes it, from the paths its checkout fetches.
"""

from __future__ import annotations

import http.client
import json
import shutil
import sys
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast
from urllib.parse import urlsplit

import process_sessions
import pytest
from workflow_files import GITHUB, mapping, read_workflow, workflow_jobs

from kluster.lib.versions import VERSIONS_DIR, Versions, read_versions
from kluster.scripts import deploy_affected

ROOT = Path(__file__).parent.parent
DEPLOY = GITHUB / 'workflows' / 'deploy.yml'
REPOSITORY = 'Aetf/kluster'
TOKEN = 'tok-test'
LIVE = 'b' * 40
HEAD = 'a' * 40

#: What GitHub answers a request with: a status and a body, or the error the request ends in.
Answer = tuple[int, str] | Exception


def _json(payload: object) -> Answer:
    return 200, json.dumps(payload)


def _deployment(environment: str, commit: str = LIVE) -> dict[str, str]:
    return {'environment': environment, 'commitOid': commit}


#: The deployments of a chain that applied all it selected, newest first.
WHOLE_CHAIN = tuple(_deployment(name) for name in ('deployed', 'apps', 'k8s-base', 'dns', 'physical-plan'))


@dataclass
class FakeGitHub:
    """GitHub's answers for a repository whose `main` is pushed to `HEAD`, by default over a whole chain at `LIVE`.

    It answers the two requests `detect` makes and only as GitHub would be
    asked for them: the first of the deployments, which are newest first where
    the query says so, and the comparison of `LIVE` with `HEAD`. `answered`
    takes the place of the first answer. Anything else is `404`, as a commit
    GitHub does not have is.
    """

    comparison: Answer
    deployments: Sequence[dict[str, str]] = WHOLE_CHAIN
    answered: Answer | None = None

    def __call__(self, url: str, headers: Mapping[str, str], body: bytes | None) -> tuple[int, str]:
        parts = urlsplit(url)
        answer: Answer = 404, ''
        if headers.get('Authorization') != f'Bearer {TOKEN}':
            answer = 401, ''
        elif parts.path == '/graphql' and body is not None:
            answer = self.answered or self._first_deployment(json.loads(body))
        elif parts.path == f'/repos/{REPOSITORY}/compare/{LIVE}...{HEAD}':
            answer = self.comparison
        if isinstance(answer, Exception):
            raise answer
        return answer

    def _first_deployment(self, asked: dict[str, object]) -> Answer:
        assert asked['variables'] == dict(zip(('owner', 'name'), REPOSITORY.split('/'), strict=True))
        newest_first = 'orderBy: {field: CREATED_AT, direction: DESC}' in str(asked['query'])
        listed = self.deployments if newest_first else self.deployments[::-1]
        return _json({'data': {'repository': {'deployments': {'nodes': listed[:1]}}}})


def _modified(*paths: str) -> list[dict[str, str]]:
    """Entries of a comparison's `files` for edited paths, with the fields that name them."""
    return [{'filename': path, 'status': 'modified'} for path in paths]


def _compared(files: Sequence[object], status: str = 'ahead') -> Answer:
    return _json({'status': status, 'files': files})


INERT = _modified('docs/framework/ci.md')


def _detect(github: FakeGitHub, *, event_name: str = 'push', head: str = HEAD) -> deploy_affected.Detection:
    return deploy_affected.detect_affected(
        event_name=event_name, head=head, repository=REPOSITORY, token=TOKEN, fetcher=github
    )


def _detect_paths(*paths: str) -> deploy_affected.Detection:
    return _detect(FakeGitHub(_compared(_modified(*paths))))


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
    result = _detect_paths(path)
    assert result.stacks == frozenset({'apps'})
    assert not result.fallback


def test_a_renamed_file_counts_under_both_its_names() -> None:
    """The API lists a rename once, under the new name, with the old one beside it."""

    def renamed(old: str, new: str) -> deploy_affected.Detection:
        entry = {'filename': new, 'status': 'renamed', 'previous_filename': old}
        return _detect(FakeGitHub(_compared([entry])))

    assert renamed('versions/apps.yaml', 'docs/old.md').stacks == frozenset({'apps'})
    assert renamed('docs/old.md', 'versions/apps.yaml').stacks == frozenset({'apps'})
    assert renamed('src/kluster/lib/helper.py', 'tests/helper.py').stacks == deploy_affected.ALL_STACKS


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
    result = _detect_paths(path)
    assert result.stacks == frozenset()
    assert not result.fallback


def test_inert_plus_apps_leaf_selects_apps_only() -> None:
    result = _detect_paths('docs/framework/ci.md', 'versions/apps.yaml')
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
    result = _detect_paths(path)
    assert result.stacks == deploy_affected.ALL_STACKS
    assert result.fallback


# --------------------------------------------------------------------------
# The range, as GitHub's API answers for it.


@pytest.mark.parametrize(
    'newest',
    [
        pytest.param(_deployment('apps', HEAD), id='chain-that-stopped'),
        pytest.param(_deployment('dns'), id='job-of-the-live-commit-run-again'),
        pytest.param(_deployment('physical-plan', 'c' * 40), id='older-run-run-again'),
    ],
)
def test_an_apply_newer_than_the_mark_selects_every_stack(newest: dict[str, str]) -> None:
    """It has written since the last whole chain, and no difference between two commits shows what."""
    result = _detect(FakeGitHub(_compared(INERT), deployments=[newest, *WHOLE_CHAIN]))
    assert result.stacks == deploy_affected.ALL_STACKS
    assert result.fallback


@pytest.mark.parametrize(
    'github',
    [
        pytest.param(FakeGitHub(_compared([], status='identical')), id='identical'),
        pytest.param(FakeGitHub(_compared([], status='behind')), id='behind'),
        pytest.param(FakeGitHub(_compared(INERT, status='diverged')), id='diverged'),
        pytest.param(FakeGitHub(_compared(INERT * 300)), id='list-cut-at-300-files'),
        pytest.param(FakeGitHub(_json({'status': 'ahead'})), id='no-list'),
        pytest.param(FakeGitHub(_compared([*INERT, {'status': 'modified'}])), id='file-without-name'),
        pytest.param(
            FakeGitHub(_compared([{'filename': 'docs/new.md', 'status': 'renamed'}])), id='rename-without-old-name'
        ),
        pytest.param(FakeGitHub((404, '')), id='comparison-http-404'),
        pytest.param(FakeGitHub(OSError('network down')), id='comparison-transport-error'),
        pytest.param(FakeGitHub(http.client.IncompleteRead(b'')), id='comparison-cut-short'),
        pytest.param(FakeGitHub((200, '{"status": "ahead", ')), id='comparison-invalid-json'),
        pytest.param(FakeGitHub(_json([])), id='comparison-no-object'),
        pytest.param(FakeGitHub(_compared(INERT), answered=(500, '')), id='deployment-http-500'),
        pytest.param(FakeGitHub(_compared(INERT), answered=OSError('down')), id='deployment-transport-error'),
        pytest.param(FakeGitHub(_compared(INERT), answered=_json([])), id='deployment-no-object'),
        pytest.param(FakeGitHub(_compared(INERT), answered=_json({'data': {'repository': None}})), id='no-repository'),
        pytest.param(FakeGitHub(_compared(INERT), deployments=[]), id='no-deployment'),
        pytest.param(FakeGitHub(_compared(INERT), deployments=[{'environment': 'deployed'}]), id='mark-without-commit'),
        pytest.param(
            FakeGitHub(
                _compared(INERT),
                answered=_json(
                    {
                        'data': {'repository': {'deployments': {'nodes': WHOLE_CHAIN[:1]}}},
                        'errors': [{'type': 'FORBIDDEN'}],
                    }
                ),
            ),
            id='deployment-beside-errors',
        ),
    ],
)
def test_a_range_not_read_whole_selects_every_stack(github: FakeGitHub) -> None:
    result = _detect(github)
    assert result.stacks == deploy_affected.ALL_STACKS
    assert result.fallback


@pytest.mark.parametrize(
    'files', [INERT * 299, _modified()], ids=['one-file-under-the-cut', 'push-that-changes-nothing']
)
def test_a_whole_list_that_reaches_no_stack_selects_none(files: list[dict[str, str]]) -> None:
    result = _detect(FakeGitHub(_compared(files)))
    assert result.stacks == frozenset()
    assert not result.fallback


def test_an_event_other_than_a_push_and_a_push_without_a_commit_select_every_stack() -> None:
    github = FakeGitHub(_compared(INERT))
    assert _detect(github).stacks == frozenset()
    assert _detect(github, event_name='workflow_dispatch').stacks == deploy_affected.ALL_STACKS
    assert _detect(github, head='').stacks == deploy_affected.ALL_STACKS


# --------------------------------------------------------------------------
# The output, and the step as `deploy.yml` runs it.


def test_main_writes_github_output_flags(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    output = tmp_path / 'github_output'
    rc = deploy_affected.main(
        argv=['--event', 'push', '--head', HEAD, '--repository', REPOSITORY],
        environ={'GITHUB_OUTPUT': str(output), 'GITHUB_TOKEN': TOKEN},
        fetcher=FakeGitHub(_compared(_modified('versions/apps.yaml'))),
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


def _detect_job() -> dict[str, object]:
    return workflow_jobs(read_workflow(DEPLOY), 'deploy.yml')['detect']


def _detect_steps() -> list[dict[str, object]]:
    return [mapping(step, 'deploy.yml detect step') for step in cast('list[object]', _detect_job()['steps'])]


def test_the_step_runs_from_its_checkout_alone(tmp_path: Path) -> None:
    """A path the script imports and the checkout does not fetch would stop every deploy at its first job.

    The step's own `run:` line runs under `bash`, from a tree holding only the
    paths the job's checkout fetches, with a `PATH` holding only a `python3`.
    The event is a dispatch, for which nothing is asked of the API.
    """
    (checkout,) = [step for step in _detect_steps() if str(step.get('uses', '')).startswith('actions/checkout@')]
    (step,) = [step for step in _detect_steps() if step.get('id') == 'detect']
    sparse = mapping(checkout.get('with'), 'the checkout').get('sparse-checkout')
    assert isinstance(sparse, str), 'the checkout is not sparse, and this case copies only what a sparse one fetches'
    tree = tmp_path / 'checkout'
    for path in sparse.split():
        _ = shutil.copytree(ROOT / path, tree / path, ignore=shutil.ignore_patterns('__pycache__'))
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    (bin_dir / 'python3').symlink_to(sys.executable)
    bash = shutil.which('bash')
    assert bash is not None, 'no bash to run the step under'
    output = tmp_path / 'github_output'

    done = process_sessions.run(
        [bash, '--noprofile', '--norc', '-eo', 'pipefail', '-c', str(step['run'])],
        cwd=tree,
        env={'PATH': str(bin_dir), 'EVENT_NAME': 'workflow_dispatch', 'GITHUB_OUTPUT': str(output)},
        text=True,
        timeout=30,
    )

    assert done.returncode == 0, done.stdout + done.stderr
    assert output.read_text(encoding='utf-8').splitlines() == [
        'physical=true',
        'dns=true',
        'k8s-base=true',
        'apps=true',
    ]


def test_deploy_workflow_detect_job_wires_script_and_outputs() -> None:
    """Without a permission or the token, `detect` selects every stack each time and stays green."""
    detect = _detect_job()
    permissions = mapping(detect.get('permissions'), 'deploy.yml detect permissions:')
    assert permissions == {'contents': 'read', 'deployments': 'read'}

    outputs = mapping(detect.get('outputs'), 'deploy.yml detect outputs:')
    assert set(outputs) == set(deploy_affected.DEPLOYED_STACKS)

    (step,) = [step for step in _detect_steps() if step.get('id') == 'detect']
    env = mapping(step.get('env'), 'deploy.yml detect step env:')
    assert env['GITHUB_REPOSITORY'] == '${{ github.repository }}'
    assert env['GITHUB_TOKEN'] == '${{ github.token }}'
