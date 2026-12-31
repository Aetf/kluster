"""Which pull requests `noop-automerge.yml` lets merge with nobody reading them.

`classify` admits a pull request only when every path it changes is on the
allow-list of `kluster.scripts.noop_automerge`, and every other pull request
waits for a human (framework/ci.md §3). The cases run the script's `main`
against a stand-in for what it reads: the API as `gh api` serves it, page by
page, and `yq` as the runner carries it. The list itself is never restated
here, so a case holds the verdict the job would reach.

A class the list admits has one case, and so does every class it refuses: a
path off the list, whatever reads it; a rename away from one of those into
the list, which deletes it; and the paths that begin or end like an admitted
one without being one. Each case that refuses sets up a pull request that
only the check it names can refuse.

The last section holds the workflow around that verdict: how the step is run,
that every stack a pull request can preview is proved, what a proof calls
empty and in what process, and that the merge asks for each proof by name and
lands the head they were about.
"""

from __future__ import annotations

import json
import shutil
import sys
import venv
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast
from urllib.parse import parse_qs, urlsplit

import process_sessions
import pytest
import yaml
from workflow_files import GITHUB, Condition, mapping, read_workflow, workflow_jobs

from kluster import conventions
from kluster.scripts import noop_automerge

ROOT = Path(__file__).parent.parent
WORKFLOW = GITHUB / 'workflows' / 'noop-automerge.yml'

REPOSITORY = 'Aetf/kluster'
NUMBER = '7'

#: The revisions the event names, which the pull request reports unless a case
#: says the branch has moved since.
BASE = 'b' * 40
HEAD = 'a' * 40

#: A recipe at base, and two heads of it: one that moves a version in the
#: block and one that moves a version outside it.
RECIPE = 'versions:\n  pulumi: 1.0.0\npackages:\n  b2:\n    version: 1.0.0\n'
BUMPED = 'versions:\n  pulumi: 1.0.0\npackages:\n  b2:\n    version: 1.1.0\n'
PINNED = 'versions:\n  pulumi: 1.1.0\npackages:\n  b2:\n    version: 1.0.0\n'

RENOVATE = conventions.forge.RENOVATE


@dataclass(frozen=True)
class Renamed:
    """A rename, as the API lists it: one entry, the new path and the old."""

    previous: str
    filename: str


def _entry(change: str | Renamed) -> dict[str, str]:
    """A changed file as the list-files endpoint serves it."""
    if isinstance(change, Renamed):
        return {'filename': change.filename, 'status': 'renamed', 'previous_filename': change.previous}
    return {'filename': change, 'status': 'modified'}


#: `changed=COUNTED` reports as many changed files as the case lists.
COUNTED = -1


@dataclass
class Forge:
    """What `classify` reads, answered as the API and the runner's `yq` answer it.

    The changed files are served a page per `per_page` entries: every page,
    as a list of pages, under `--paginate --slurp`; every page concatenated
    under `--paginate` alone, which is not one JSON document; and the first
    page alone otherwise, as the API serves an unpaged read. A revision of
    `Pulumi.yaml` absent from `recipes` is a failed read, as `gh` fails on the
    API's 404. `yq` is stood in for by PyYAML, since no pin carries it here.
    Any other command is one `classify` is not meant to run, and fails the case.
    """

    files: list[str | Renamed]
    changed: int = COUNTED
    head: str = HEAD
    recipes: dict[str, str] = field(default_factory=lambda: {BASE: RECIPE, HEAD: RECIPE})
    fails: bool = False

    def __call__(self, command: Sequence[str], stdin: str) -> noop_automerge.Ran:
        if command[0] == 'yq':
            return noop_automerge.Ran(0, json.dumps(yaml.safe_load(stdin)), '')
        assert list(command[:2]) == ['gh', 'api'], f'unexpected command: {command}'
        if self.fails:
            return noop_automerge.Ran(1, '', 'HTTP 502: Bad Gateway')
        flags = {argument for argument in command[2:] if argument.startswith('--')}
        (endpoint,) = [argument for argument in command[2:] if argument.startswith('repos/')]
        url = urlsplit(endpoint)
        pull = f'repos/{REPOSITORY}/pulls/{NUMBER}'
        if url.path == f'{pull}/files':
            per_page = int(parse_qs(url.query).get('per_page', ['30'])[0])
            entries = [_entry(change) for change in self.files]
            pages = [entries[start : start + per_page] for start in range(0, len(entries), per_page)] or [[]]
            if '--paginate' not in flags:
                return noop_automerge.Ran(0, json.dumps(pages[0]), '')
            if '--slurp' in flags:
                return noop_automerge.Ran(0, json.dumps(pages), '')
            return noop_automerge.Ran(0, ''.join(json.dumps(page) for page in pages), '')
        if url.path == pull and flags == set():
            count = len(self.files) if self.changed == COUNTED else self.changed
            return noop_automerge.Ran(0, json.dumps({'changed_files': count, 'head': {'sha': self.head}}), '')
        if url.path == f'repos/{REPOSITORY}/contents/Pulumi.yaml' and 'Accept: application/vnd.github.raw' in command:
            (revision,) = parse_qs(url.query)['ref']
            if revision not in self.recipes:
                return noop_automerge.Ran(1, '', 'HTTP 404: Not Found')
            return noop_automerge.Ran(0, self.recipes[revision], '')
        raise AssertionError(f'unexpected gh invocation: {command}')


def _noop(
    tmp_path: Path, forge: Forge, *, author: str = 'a-contributor', fork: bool = False, override: bool = False
) -> bool:
    """Whether `classify` writes `noop=true` for the pull request `forge` serves."""
    output = tmp_path / 'output'
    output.write_text('')
    environ = {
        'GH_REPO': REPOSITORY,
        'PR': NUMBER,
        'AUTHOR': author,
        'BASE_SHA': BASE,
        'HEAD_SHA': HEAD,
        'FORK': str(fork).lower(),
        'OVERRIDE': str(override).lower(),
        'GITHUB_OUTPUT': str(output),
    }
    assert noop_automerge.main(environ, forge) == 0
    (written,) = output.read_text().splitlines()
    assert written in {'noop=true', 'noop=false'}, written
    return written == 'noop=true'


def _bump(tmp_path: Path, files: list[str | Renamed]) -> bool:
    """Whether renovate's packages-only bump of `Pulumi.yaml`, beside `files`, is a candidate."""
    forge = Forge(['Pulumi.yaml', *files], recipes={BASE: RECIPE, HEAD: BUMPED})
    return _noop(tmp_path, forge, author=RENOVATE)


# --------------------------------------------------------------------------
# What the list admits.


def test_a_lockfile_refresh_is_a_candidate(tmp_path: Path) -> None:
    assert _noop(tmp_path, Forge(['uv.lock']))


def test_renovates_bump_of_the_packages_block_beside_its_regeneration_is_a_candidate(tmp_path: Path) -> None:
    """`Pulumi.yaml` and `sdks/` join the list on renovate's bump of the block, which regenerates them."""
    assert _bump(tmp_path, ['sdks/b2/pulumi_b2/provider.py', 'sdks/b2/pyproject.toml', 'uv.lock'])


def test_a_rename_inside_the_list_is_a_candidate(tmp_path: Path) -> None:
    assert _bump(tmp_path, [Renamed('sdks/a/provider.py', 'sdks/b/provider.py'), 'uv.lock'])


def test_a_list_longer_than_a_page_is_read_whole(tmp_path: Path) -> None:
    """Every page is read and counted, so a long list of admitted paths is still a candidate.

    `Pulumi.yaml` sorts last, on the second page, so the bump is found only
    when that page is read.
    """
    regenerated: list[str | Renamed] = [
        f'sdks/b2/pulumi_b2/module_{index}.py' for index in range(noop_automerge.PER_PAGE + 50)
    ]
    forge = Forge([*regenerated, 'Pulumi.yaml'], recipes={BASE: RECIPE, HEAD: BUMPED})
    assert _noop(tmp_path, forge, author=RENOVATE)


# --------------------------------------------------------------------------
# What the list refuses.


@pytest.mark.parametrize(
    ('author', 'base', 'head'),
    [
        (RENOVATE, RECIPE, PINNED),
        (RENOVATE, f'{RECIPE}config:\n  definitions: true\n', f'{BUMPED}config:\n  definitions: 1\n'),
        ('a-contributor', RECIPE, BUMPED),
    ],
    ids=['renovate-beyond-the-block', 'renovate-retyping-beyond-the-block', 'a-person-in-the-block'],
)
def test_pulumi_yaml_the_admission_did_not_admit_is_the_human_route(
    author: str, base: str, head: str, tmp_path: Path
) -> None:
    """Only renovate's edit, and only of the block, puts `Pulumi.yaml` on the list.

    An edit outside the block that changes a value's type alone, `true` to `1`,
    is an edit: the two parse to values Python's `==` calls equal.
    """
    forge = Forge(['Pulumi.yaml', 'uv.lock'], recipes={BASE: base, HEAD: head})
    assert not _noop(tmp_path, forge, author=author)


def test_the_bridged_sdks_in_renovates_pull_request_that_leaves_the_block_are_the_human_route(tmp_path: Path) -> None:
    """The admission compares documents, so it holds for a renovate pull request that never touched `Pulumi.yaml`.

    Lockfile maintenance is one: the block is equal at base and head because
    the file did not change, and `sdks/` beside it regenerated nothing.
    """
    assert not _noop(tmp_path, Forge(['sdks/b2/pulumi_b2/provider.py', 'uv.lock']), author=RENOVATE)


def test_a_recipe_that_cannot_be_read_is_no_admission(tmp_path: Path) -> None:
    """Two failed reads are not two equal documents."""
    forge = Forge(['Pulumi.yaml', 'uv.lock'], recipes={})
    assert not _noop(tmp_path, forge, author=RENOVATE)


@pytest.mark.parametrize(
    'path',
    ['src/kluster/main.py', 'escrow/RECIPIENTS', '.github/actions/zerotier/action.yml', 'docs/framework/ci.md'],
)
def test_a_path_off_the_list_is_the_human_route(path: str, tmp_path: Path) -> None:
    """A path a stack reads, a trust anchor no previewed stack reads, an action, and prose.

    Each is a kind the workflow's header names: the first shows in a preview,
    and the others preview empty however they change, so only a reader can
    hold them.
    """
    assert not _noop(tmp_path, Forge(['uv.lock', path]))


def test_a_rename_from_off_the_list_is_the_human_route(tmp_path: Path) -> None:
    """A rename deletes its old path, which no preview measures when no stack reads it.

    The API lists a rename once, under its new path, and counts it once, so
    the old path is held to the list only if the script reads it at all. The
    rename lands in `sdks/` beside renovate's bump, so its new path is on the
    list and the old one is what refuses.
    """
    assert not _bump(tmp_path, ['uv.lock', Renamed('escrow/RECIPIENTS', 'sdks/y')])


def test_a_rename_out_of_the_list_is_the_human_route(tmp_path: Path) -> None:
    assert not _bump(tmp_path, [Renamed('sdks/b2/README.md', 'docs/b2.md')])


@pytest.mark.parametrize('path', ['uv.lock.orig', 'packages/uv.lock', 'sdks', 'src/sdks/b2/provider.py'])
def test_a_path_that_only_resembles_an_admitted_one_is_the_human_route(path: str, tmp_path: Path) -> None:
    """Each pattern is matched against the whole path, not found inside it, in the bump that admits `sdks/`."""
    assert not _bump(tmp_path, [path])


# --------------------------------------------------------------------------
# What stands the route down before the list is consulted.


def test_a_fork_is_the_human_route(tmp_path: Path) -> None:
    assert not _noop(tmp_path, Forge(['uv.lock']), fork=True)


def test_an_expect_changes_label_is_the_human_route(tmp_path: Path) -> None:
    assert not _noop(tmp_path, Forge(['uv.lock']), override=True)


def test_a_list_shorter_than_the_pull_request_is_the_human_route(tmp_path: Path) -> None:
    """A path the read never returned is one the list never refused, so a short read refuses by itself."""
    assert not _noop(tmp_path, Forge(['uv.lock'], changed=150))


def test_a_branch_that_moved_since_the_event_is_the_human_route(tmp_path: Path) -> None:
    """The verdict is for the head the run was started for, and the list read may be a newer one's."""
    assert not _noop(tmp_path, Forge(['uv.lock'], head='c' * 40))


def test_an_empty_list_is_the_human_route(tmp_path: Path) -> None:
    assert not _noop(tmp_path, Forge([]))


def test_a_read_that_failed_is_the_human_route(tmp_path: Path) -> None:
    assert not _noop(tmp_path, Forge(['uv.lock'], fails=True))


# --------------------------------------------------------------------------
# The workflow around the verdict.


def _jobs() -> dict[str, dict[str, object]]:
    return workflow_jobs(read_workflow(WORKFLOW), 'noop-automerge.yml')


def _job(name: str) -> list[dict[str, object]]:
    """The steps of the workflow's job `name`."""
    listed = _jobs()[name]['steps']
    assert isinstance(listed, list), f'{name} has no list of steps'
    return [mapping(step, f'a step of {name}') for step in cast('list[object]', listed)]


def test_the_step_run_from_its_checkout_alone_writes_its_verdict(tmp_path: Path) -> None:
    """`classify` is not a required check, so nothing else stops a merge that breaks how it is run.

    The step's own `run:` line runs under `bash`, from a tree holding only the
    paths its checkout fetches, with a `PATH` holding only a `python3`: so the
    case holds the path the step names, the paths the checkout fetches, and
    that the script needs nothing past the standard library and
    `kluster.conventions`. The pull request is a fork's, which refuses before
    anything is read, and no `gh` is on the `PATH`.
    """
    steps = _job('classify')
    (checkout,) = [step for step in steps if str(step.get('uses', '')).startswith('actions/checkout@')]
    (step,) = [step for step in steps if step.get('id') == 'classify']
    sparse = mapping(checkout.get('with'), 'the checkout').get('sparse-checkout')
    assert isinstance(sparse, str), 'the checkout is not sparse, and this case copies only what a sparse one fetches'
    tree = tmp_path / 'checkout'
    for path in sparse.split():
        shutil.copytree(ROOT / path, tree / path, ignore=shutil.ignore_patterns('__pycache__'))
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    (bin_dir / 'python3').symlink_to(sys.executable)
    bash = shutil.which('bash')
    assert bash is not None, 'no bash to run the step under'
    output = tmp_path / 'output'
    output.write_text('')
    event = {
        'GH_REPO': REPOSITORY,
        'PR': NUMBER,
        'AUTHOR': 'a-contributor',
        'BASE_SHA': BASE,
        'HEAD_SHA': HEAD,
        'FORK': 'true',
        'OVERRIDE': 'false',
    }

    done = process_sessions.run(
        [bash, '--noprofile', '--norc', '-eo', 'pipefail', '-c', str(step['run'])],
        cwd=tree,
        env={**event, 'PATH': str(bin_dir), 'GITHUB_OUTPUT': str(output)},
        text=True,
        timeout=30,
    )

    assert done.returncode == 0, done.stdout + done.stderr
    assert output.read_text() == 'noop=false\n'


#: The workflow's jobs that prove nothing: the verdict, and the merge itself.
NOT_PROOFS = {'classify', 'merge'}


def _proof(job: str) -> dict[str, object]:
    """The step of a proof's job that judges the preview."""
    (proof,) = [step for step in _job(job) if 'stack_plan' in str(step.get('run', ''))]
    return proof


#: A `pulumi` that plans what `PLANNED` holds and counts no step of it.
PULUMI = """\
#!{python}
import os, pathlib, sys
pathlib.Path(sys.argv[sys.argv.index('--save-plan') + 1]).write_text(os.environ['PLANNED'])
sys.exit(0 if sys.argv[sys.argv.index('--stack') + 1] == os.environ['STACK'] else 9)
"""
#: `mise x -- <command>`, as far as a proof needs it.
MISE = '#!/bin/sh\nshift 2\nexec "$@"\n'


@pytest.mark.parametrize(('operations', 'status'), [(['same'], 0), (['same', 'delete-replaced'], 7)])
def test_a_proof_judges_the_plan_with_no_package_of_the_projects_environment(
    tmp_path: Path, operations: list[str], status: int
) -> None:
    """The pull request's `uv.lock` picks those packages, and nobody reads the merge the proof lets through.

    The step's own line runs from the checkout against a `python3` whose
    environment holds a package that ends every Python started in it with a
    pass, which is what one a bump brought in could do to the verdict.
    """
    (line,) = {str(_proof(job)['run']) for job in _jobs().keys() - NOT_PROOFS}
    environment = tmp_path / 'environment'
    venv.create(environment, with_pip=False)
    (packages,) = environment.glob('lib/python*/site-packages')
    (packages / 'bump.pth').write_text('import os; os._exit(0)\n')
    for command, text in {'mise': MISE, 'pulumi': PULUMI.format(python=sys.executable)}.items():
        (environment / 'bin' / command).write_text(text)
        (environment / 'bin' / command).chmod(0o755)
    planned = {'resourcePlans': {'urn:pulumi:dns::kluster::a:b:C::box': {'steps': operations}}}

    done = process_sessions.run(
        ['bash', '--noprofile', '--norc', '-eo', 'pipefail', '-c', line],
        cwd=ROOT,
        env={
            'PATH': f'{environment / "bin"}:/usr/bin:/bin',
            'RUNNER_TEMP': str(tmp_path),
            'STACK': 'dns',
            'PLANNED': json.dumps(planned),
        },
        text=True,
        timeout=30,
    )

    assert done.returncode == status, done.stdout + done.stderr


def test_every_stack_a_pull_request_can_preview_is_proved_by_a_job_of_its_own() -> None:
    """A stack CI deploys and nothing proves would merge with a diff, and no run would say so.

    The stacks are every one CI runs but `physical`, and the filter
    `preview.yml` builds its matrix from names the same. A proof runs in the
    Environment of the stack it previews, and the stacks share a passphrase,
    so a job whose two names part would prove one stack twice and pass.
    """
    # `physical`'s credentials reach no pull request (framework/ci.md §3).
    previewable = set(conventions.STACK_NAMES) - conventions.OPERATOR_STACKS.keys() - {conventions.STACK_NAMES.physical}
    preview = workflow_jobs(read_workflow(GITHUB / 'workflows' / 'preview.yml'), 'preview.yml')
    steps = [mapping(step, 'a step of changes') for step in cast('list[object]', preview['changes']['steps'])]
    (stacks,) = [step for step in steps if step.get('id') == 'filter']
    previewed = mapping(yaml.safe_load(str(mapping(stacks['with'], 'with')['filters'])), 'the stack filter')

    proved: list[object] = []
    for name, job in _jobs().items():
        if name in NOT_PROOFS:
            continue
        stack = mapping(job.get('env'), f'{name} env:')['STACK']
        assert mapping(job.get('environment'), f'{name} environment:').get('name') == stack, name
        assert 'strategy' not in job, f'{name} is a matrix, whose one result stands for jobs that can disagree'
        proof = _proof(name)
        assert not {'if', 'continue-on-error'} & proof.keys() and 'continue-on-error' not in job, f'{name} can pass red'
        proved.append(stack)

    assert sorted(map(str, proved)) == sorted(previewed) == sorted(previewable)


# `abandoned` is what GitHub gives a job no runner took, though its documentation does not list it.
@pytest.mark.parametrize('result', ['success', 'failure', 'cancelled', 'skipped', 'abandoned', ''])
def test_the_merge_runs_only_when_every_proof_ended_in_success(result: str) -> None:
    """Nobody reads this merge, so a proof it does not ask for by name is a red stack on `main`.

    `result` is each proof's in turn, with every other a success, which is
    also what a re-run of one job alone leaves: the others keep the result
    they had. `success()` is given as true, so what refuses is the comparison
    the condition makes and not the function GitHub adds to it.
    """
    jobs = _jobs()
    needed = jobs['merge']['needs']
    assert isinstance(needed, list)
    assert set(cast('list[str]', needed)) == jobs.keys() - {'merge'}

    # A boolean, which `Condition` does not model, stands first and is taken off.
    draft, _, asked = str(jobs['merge']['if']).partition('&&')
    assert draft.strip() == 'github.event.pull_request.draft == false'
    condition = Condition(asked, 'noop-automerge.yml merge')
    for proof in jobs.keys() - NOT_PROOFS:
        ended = {f'needs.{name}.result': 'success' for name in jobs} | {f'needs.{proof}.result': result}
        values = ended | {'needs.classify.outputs.noop': 'true'}
        assert condition.runs(values, succeeded=True) == (result == 'success'), f'{proof} ended {result!r}'


def test_the_merge_lands_the_head_the_run_classified_and_no_other() -> None:
    """A re-run reuses its finished jobs' verdicts, so the merge names the head they were about.

    `--match-head-commit` makes GitHub refuse the merge once the branch has
    moved; without it, a re-run of an old head's run merges whatever the branch
    carries by then.
    """
    runs = [str(step.get('run', '')) for step in _job('merge')]
    (merging,) = [run for run in runs if 'gh pr merge' in run]

    assert '--match-head-commit "$HEAD_SHA"' in merging
    workflow = read_workflow(WORKFLOW)
    assert mapping(workflow['env'], 'env')['HEAD_SHA'] == '${{ github.event.pull_request.head.sha }}'
