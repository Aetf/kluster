"""The self-built images: what they are built from, and that a published tag never moves.

`images.yml` builds `docker/<image>.Containerfile` with the build args its
`.conf` resolves to, and publishes the result under a tag the image-conf action
derives. Two properties keep a tag the cluster pins serving what was reviewed,
and the cases below hold both (framework/ci.md §4):

- **What an image is built from is written down whole.** Every base is pinned
  by digest, so a rebuild pulls what the files name rather than what a tag
  upstream points to that day.
- **A published tag is never pushed again.** The tag carries a fingerprint of
  those files, so a change to what the image is built from moves the tag and a
  comment edit does not; and a push run whose tag the registry already serves
  pushes nothing for that image.

An image that runs this repository's Python is held besides to the
interpreter line and the package ranges that code is checked against, and
renovate to offering it nothing past them; and the image a cluster job reaches
the state backend with, to a client of the server's major: the last sections
below.

The action's step is bash in YAML, and the cases run it as it is written, with
the one command that reaches the network -- `skopeo` -- replaced by a fake that
answers the way the registry does.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from itertools import product
from pathlib import Path
from typing import Any, cast

import process_sessions
import pytest
import yaml
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from renovate_text import Json5Object, allowed_versions, as_python_spells_it, custom_manager, renovate_config
from workflow_files import Condition

from kluster.lib.state_backend import settings

ROOT = Path(__file__).parent.parent
DOCKER = ROOT / 'docker'
ACTION = ROOT / '.github' / 'actions' / 'image-conf' / 'action.yml'
WORKFLOW = ROOT / '.github' / 'workflows' / 'images.yml'

#: The owner the workflow runs under, as GitHub spells it; the reference is
#: lowercase, because ghcr paths are.
OWNER = 'Aetf'


def _images() -> list[str]:
    """Every image the workflow builds: it globs the Containerfiles the same way."""
    return sorted(path.name.removesuffix('.Containerfile') for path in DOCKER.glob('*.Containerfile'))


def _load(path: Path) -> dict[str, Any]:
    return cast(dict[str, Any], yaml.safe_load(path.read_text()))


def _architectures() -> list[str]:
    """The architectures `build` runs for, read off its matrix rather than listed again."""
    platforms = cast(list[dict[str, str]], _load(WORKFLOW)['jobs']['build']['strategy']['matrix']['platform'])
    return [platform['arch'] for platform in platforms]


def _conf_step() -> dict[str, Any]:
    steps = cast(list[dict[str, Any]], _load(ACTION)['runs']['steps'])
    (step,) = [step for step in steps if step.get('id') == 'conf']
    return step


# --------------------------------------------------------------------------
# Running the action's step.

#: A stand-in for `skopeo inspect`, answering as the registry does in each of
#: the three cases the step tells apart. The absent case is worded as the
#: skopeo on the runners words it: that one exits 1 for an unknown manifest,
#: where later releases exit 2, so the words are what the step can rely on.
FAKE_SKOPEO = r"""#!/bin/bash
printf '%s\n' "$*" >> "$FAKE_SKOPEO_LOG"
case $FAKE_REGISTRY in
  serves) exit 0 ;;
  unknown)
    echo "level=fatal msg=\"Error parsing image name $3: reading manifest x in y: manifest unknown\"" >&2
    exit 1 ;;
  unreachable)
    echo 'level=fatal msg="pinging container registry ghcr.io: dial tcp: i/o timeout"' >&2
    exit 1 ;;
esac
exit 99
"""


@dataclass(frozen=True)
class Conf:
    returncode: int
    outputs: dict[str, str]
    args: dict[str, str]
    inspected: list[str]
    stderr: str

    @property
    def ref(self) -> str:
        return self.outputs['ref']


def _run_conf(tree: Path, scratch: Path, image: str, *, arch: str = '', registry: str = 'unknown') -> Conf:
    """Run the conf step from `tree`, the way the runner does from a checkout."""
    scratch.mkdir(parents=True, exist_ok=True)
    fake = scratch / 'bin' / 'skopeo'
    fake.parent.mkdir(exist_ok=True)
    fake.write_text(FAKE_SKOPEO)
    fake.chmod(0o755)
    output = scratch / 'output'
    output.write_text('')
    log = scratch / 'skopeo.log'
    log.write_text('')
    temp = scratch / 'runner-temp'
    temp.mkdir(exist_ok=True)
    env = {
        'PATH': f'{fake.parent}{os.pathsep}{os.environ["PATH"]}',
        'IMAGE_NAME': image,
        'ARCH': arch,
        'RUNNER_TEMP': str(temp),
        'GITHUB_OUTPUT': str(output),
        'GITHUB_REPOSITORY_OWNER': OWNER,
        'FAKE_REGISTRY': registry,
        'FAKE_SKOPEO_LOG': str(log),
    }
    done = process_sessions.run(
        ['bash', '-c', cast(str, _conf_step()['run'])],
        cwd=tree,
        env=env,
        text=True,
        timeout=30,
        check=False,
    )
    outputs = dict(line.split('=', 1) for line in output.read_text().splitlines())
    args: dict[str, str] = {}
    if 'args-file' in outputs:
        for line in Path(outputs['args-file']).read_text().splitlines():
            key, value = line.split('=', 1)
            args[key] = value
    return Conf(done.returncode, outputs, args, log.read_text().splitlines(), done.stderr)


def _copy_docker(tmp_path: Path) -> Path:
    tree = tmp_path / 'tree'
    shutil.copytree(DOCKER, tree / 'docker')
    return tree


def test_the_step_the_cases_run_is_the_one_the_runner_runs() -> None:
    """The inputs arrive through the environment, so the script above is the whole step.

    An `${{ inputs.* }}` expression written into the script would be
    substituted by the runner and not by these cases, which would then be
    running a different script from the one that publishes.
    """
    step = _conf_step()
    assert step['env'] == {'IMAGE_NAME': '${{ inputs.image }}', 'ARCH': '${{ inputs.arch }}'}
    assert '${{' not in step['run']


# --------------------------------------------------------------------------
# What an image is built from.

FROM = re.compile(r'^FROM\s+(?:--platform=\S+\s+)?(?P<image>\S+)(?:\s+AS\s+(?P<stage>\S+))?\s*$', re.IGNORECASE)
VARIABLE = re.compile(r'\$(?:\{(\w+)\}|(\w+))')

#: A base named by tag and digest both: the digest is what is pulled, the tag
#: is what renovate reads the next version off and what a reader recognizes.
PINNED = re.compile(r'^[^\s@$]+:[\w][\w.-]*@sha256:[0-9a-f]{64}$')


#: An image a `COPY` or a `RUN` mount reads from, where it names one rather
#: than a stage: `COPY --from=<ref>`, `RUN --mount=…,from=<ref>`.
FROM_OPTION = re.compile(r'(?:--from=|--mount=\S*?\bfrom=)(?P<image>[^\s,]+)')


def _substituted(text: str, args: dict[str, str]) -> str:
    """`text` with the build args substituted, as the build substitutes them; an arg not given is left as written."""
    return VARIABLE.sub(lambda m: args.get(m.group(1) or m.group(2), m.group(0)), text)


def _bases(recipe: str, args: dict[str, str]) -> list[str]:
    """Every image the recipe pulls, with the build args substituted.

    A stage's base, and an image a `COPY --from=` or a mount's `from=` names
    directly -- each is pulled the way a base is, so each is pinned the same
    way. Stages built earlier, by name or by index, and `scratch` are left out.
    """
    stages: set[str] = set()
    bases: list[str] = []
    count = 0

    def resolve(image: str) -> str:
        return _substituted(image, args)

    for line in recipe.splitlines():
        found = FROM.match(line)
        if found is not None:
            image = resolve(found.group('image'))
            if image != 'scratch' and image not in stages:
                bases.append(image)
            if found.group('stage'):
                stages.add(found.group('stage'))
            stages.add(str(count))
            count += 1
            continue
        for option in FROM_OPTION.finditer(line):
            image = resolve(option.group('image'))
            if image not in stages:
                bases.append(image)
    return bases


@pytest.mark.parametrize('image', _images())
def test_every_base_is_pinned_by_digest(image: str, tmp_path: Path) -> None:
    """Every `FROM` resolves, for every architecture built, to a tag with its digest.

    Resolved the way the build resolves it -- with the build args the conf
    step writes for that architecture, and `TARGETARCH` -- because a base
    spelled through a build arg is pinned in the conf rather than in the
    Containerfile, and one pinned per architecture is pinned in a key only that
    architecture's build reads.
    """
    recipe = (DOCKER / f'{image}.Containerfile').read_text()
    for arch in _architectures():
        conf = _run_conf(ROOT, tmp_path / arch, image, arch=arch)
        assert conf.returncode == 0, conf.stderr
        bases = _bases(recipe, {**conf.args, 'TARGETARCH': arch})
        assert bases, f'{image} names no base'
        unpinned = [base for base in bases if not PINNED.match(base)]
        assert unpinned == [], f'{image} ({arch}) builds from a base not pinned by digest: {unpinned}'


PINNED_DIGEST = 'sha256:' + '0' * 64

#: Recipes reading an image other than through `FROM`, each with whether
#: what it reads is pinned.
READS_BESIDE_FROM = {
    'COPY --from=, by tag': ('FROM scratch\nCOPY --from=docker.io/library/alpine:3.22 /a /a\n', False),
    'COPY --from=, by tag and digest': (
        f'FROM scratch\nCOPY --from=docker.io/library/alpine:3.22@{PINNED_DIGEST} /a /a\n',
        True,
    ),
    'a mount from=, by tag': (
        'FROM scratch AS base\nRUN --mount=type=bind,from=docker.io/library/alpine:3.22,target=/x true\n',
        False,
    ),
    'a mount from=, by tag and digest': (
        f'FROM scratch AS base\nRUN --mount=type=bind,from=docker.io/library/alpine:3.22@{PINNED_DIGEST},target=/x true\n',
        True,
    ),
    'COPY --from= a stage, by name and by index': (
        f'FROM docker.io/library/alpine:3.22@{PINNED_DIGEST} AS src\nFROM scratch\n'
        'COPY --from=src /a /a\nCOPY --from=0 /b /b\nRUN --mount=from=src,target=/x true\n',
        True,
    ),
}


@pytest.mark.parametrize('case', READS_BESIDE_FROM)
def test_an_image_read_beside_from_is_pinned_like_a_base(case: str) -> None:
    """The census above reads these too: a `COPY --from=` an image is a pull the fingerprint cannot see move."""
    recipe, pinned = READS_BESIDE_FROM[case]
    bases = _bases(recipe, {})
    assert bases or pinned, case
    assert all(PINNED.match(base) for base in bases) == pinned, bases


#: How a Containerfile reads a file: from another stage, or from a URL.
COPY_OR_ADD = re.compile(r'^(COPY|ADD)\s+(?P<rest>.*)$', re.IGNORECASE | re.MULTILINE)

#: A `RUN` mount, whose options say where its files come from.
MOUNT = re.compile(r'--mount=(?P<options>\S+)')


@pytest.mark.parametrize('image', _images())
def test_nothing_is_read_from_the_build_context(image: str) -> None:
    """The fingerprint reads the Containerfile and the conf, so nothing else may shape the image.

    A `COPY` of a file from the build context -- the repository root, the way
    the workflow calls buildah -- would be an input the fingerprint does not
    see: a change to that file would rebuild the image under the tag it already
    has, and the publish would leave the old image standing without a word.
    """
    recipe = (DOCKER / f'{image}.Containerfile').read_text()
    for found in COPY_OR_ADD.finditer(recipe):
        rest = found.group('rest')
        sources = [word for word in rest.split()[:-1] if not word.startswith('--')]
        from_stage = any(word.startswith('--from=') for word in rest.split())
        from_url = all(source.startswith(('https://', 'http://')) for source in sources)
        assert from_stage or from_url, f'{image} reads the build context: {found.group(0)}'
    # A bind mount's source is the build context unless it names a stage, and
    # `bind` is the type a mount has when it names none.
    for found in MOUNT.finditer(recipe):
        options: dict[str, str] = {}
        for option in found.group('options').split(','):
            key, _, value = option.partition('=')
            options[key] = value
        if options.get('type', 'bind') == 'bind':
            assert 'from' in options, f'{image} mounts the build context: {found.group(0)}'


# --------------------------------------------------------------------------
# The tag.

FINGERPRINTED = re.compile(r'^(?P<name>ghcr\.io/[^:]+):(?P<tag>.+)-(?P<fingerprint>[0-9a-f]{12})$')


def _conf_tag(tree: Path, image: str) -> tuple[str, str]:
    """The conf's own IMAGE and TAG, sourced the way the step sources them."""
    done = process_sessions.run(
        ['bash', '-c', 'set -a; . "docker/$1.conf"; printf "%s\\n%s\\n" "$IMAGE" "$TAG"', 'conf', image],
        cwd=tree,
        text=True,
        timeout=30,
        check=True,
    )
    name, tag = done.stdout.splitlines()
    return name, tag


@pytest.mark.parametrize('image', _images())
def test_the_tag_is_the_conf_tag_and_a_fingerprint(image: str, tmp_path: Path) -> None:
    """One reference per image, whatever the architecture: the manifest stitches the two under it."""
    name, tag = _conf_tag(ROOT, image)
    refs = {_run_conf(ROOT, tmp_path / (arch or 'none'), image, arch=arch).ref for arch in ['', *_architectures()]}
    (ref,) = refs
    found = FINGERPRINTED.match(ref)
    assert found is not None, ref
    assert found.group('name') == f'ghcr.io/{OWNER.lower()}/{name}'
    assert found.group('tag') == tag


def _edit(path: Path, old: str, new: str) -> None:
    text = path.read_text()
    assert text.count(old) >= 1, f'{path.name} carries no {old!r}'
    path.write_text(text.replace(old, new, 1))


@pytest.mark.parametrize('image', _images())
def test_a_comment_edit_keeps_the_tag(image: str, tmp_path: Path) -> None:
    """A comment or a blank line, in either file, is not something the image is built from."""
    tree = _copy_docker(tmp_path)
    before = _run_conf(tree, tmp_path / 'before', image).ref
    for path in (tree / 'docker' / f'{image}.Containerfile', tree / 'docker' / f'{image}.conf'):
        path.write_text('# a comment\n\n' + path.read_text().replace('\n#', '\n# reworded\n#', 1) + '\n  # trailing\n')
    assert _run_conf(tree, tmp_path / 'after', image).ref == before


def _flip_hex_after(anchor: str) -> Callable[[Path], None]:
    """Change the first hex digit after `anchor`, whatever it is, as a bump of that value does.

    Whatever it is, so that the edit is one whichever value the file holds:
    a digit spelled out here would be the one a renovate refresh replaces.
    """

    def change(path: Path) -> None:
        text = path.read_text()
        found = re.search(f'(?:{anchor})([0-9a-f])', text)
        assert found is not None, f'{path.name} carries nothing after {anchor!r}'
        flipped = '1' if found.group(1) == '0' else '0'
        path.write_text(text[: found.start(1)] + flipped + text[found.end(1) :])

    return change


_flip_digest = _flip_hex_after('sha256:')


#: Edits to what an image is built from, each of which has to move its tag.
BUILT_FROM_EDITS: dict[str, tuple[str, str, Callable[[Path], None]]] = {
    'a digest in the Containerfile': ('emailproxy', 'Containerfile', _flip_digest),
    'a digest in the conf': ('pgcron-cnpg', 'conf', _flip_digest),
    'a per-architecture digest in the conf': (
        'vchord-cnpg',
        'conf',
        _flip_hex_after(r'_ARM64=[^@\s]+@sha256:'),
    ),
    'an instruction': ('golinks', 'Containerfile', lambda path: _edit(path, 'EXPOSE 8067', 'EXPOSE 8068')),
    'a build arg the tag does not carry': (
        'golinks',
        'conf',
        _flip_hex_after('GOLINKS_COMMIT='),
    ),
}


@pytest.mark.parametrize('edit', BUILT_FROM_EDITS)
def test_what_an_image_is_built_from_moves_its_tag(edit: str, tmp_path: Path) -> None:
    """Otherwise the change would be built under a tag already published, and never published at all."""
    image, suffix, change = BUILT_FROM_EDITS[edit]
    tree = _copy_docker(tmp_path)
    before = _run_conf(tree, tmp_path / 'before', image).ref
    change(tree / 'docker' / f'{image}.{suffix}')
    assert _run_conf(tree, tmp_path / 'after', image).ref != before


def test_a_per_architecture_key_reaches_only_its_own_build(tmp_path: Path) -> None:
    """`<KEY>_<ARCH>` reaches the build for that architecture as `<KEY>`, and the other's does not."""
    for arch in _architectures():
        conf = _run_conf(ROOT, tmp_path / arch, 'vchord-cnpg', arch=arch)
        assert conf.args['PGVECTO_RS'] == conf.args[f'PGVECTO_RS_{arch.upper()}']
        # The relation the conf states, not today's release: the tag names
        # the server major the base carries, and this architecture.
        pattern = rf'pg{conf.args["PG_MAJOR"]}-v[\w.]+-{arch}@sha256:[0-9a-f]{{64}}'
        assert re.fullmatch(pattern, conf.args['PGVECTO_RS']), conf.args['PGVECTO_RS']
    assert 'PGVECTO_RS' not in _run_conf(ROOT, tmp_path / 'none', 'vchord-cnpg').args


@pytest.mark.parametrize('image', _images())
def test_per_architecture_pins_name_one_release(image: str, tmp_path: Path) -> None:
    """The architectures' references to one upstream differ by the architecture alone.

    Upstream has published releases for one architecture only, so a grouped
    renovate pull request can move one line and not the other, and a bump
    under `docker/` previews as a zero diff, so no preview would show it: the
    image would ship each architecture a different release under one tag.
    """
    arches = _architectures()
    conf = _run_conf(ROOT, tmp_path, image)
    stems: dict[str, dict[str, str]] = {}
    for key, value in conf.args.items():
        for arch in arches:
            if key.endswith(f'_{arch.upper()}'):
                stems.setdefault(key.removesuffix(f'_{arch.upper()}'), {})[arch] = value
    for stem, values in stems.items():
        assert sorted(values) == sorted(arches), f'{stem} is pinned for {sorted(values)} only'
        releases: set[str] = set()
        for arch, value in values.items():
            tag = value.split('@', 1)[0]
            assert tag.endswith(f'-{arch}'), f'{stem}_{arch.upper()} names {tag}, not an {arch} image'
            releases.add(tag.removesuffix(f'-{arch}'))
        assert len(releases) == 1, f'{stem} names more than one release: {sorted(releases)}'


def test_a_conf_key_cannot_replace_the_architecture_being_built(tmp_path: Path) -> None:
    """The conf is sourced with every key exported, and it does not get to say which build this is."""
    tree = _copy_docker(tmp_path)
    conf_file = tree / 'docker' / 'vchord-cnpg.conf'
    conf_file.write_text(conf_file.read_text() + '\nARCH=arm64\n')
    conf = _run_conf(tree, tmp_path / 'run', 'vchord-cnpg', arch='amd64')
    assert conf.returncode == 0, conf.stderr
    assert conf.args['PGVECTO_RS'] == conf.args['PGVECTO_RS_AMD64']


# --------------------------------------------------------------------------
# The selection.


def _select_step() -> dict[str, Any]:
    steps = cast(list[dict[str, Any]], _load(WORKFLOW)['jobs']['select-images']['steps'])
    (step,) = [step for step in steps if step.get('id') == 'select']
    return step


#: Each git call's bound, and the selection step's. A case makes one
#: selection, so summed they stay below its 60 s bound, and whichever hangs is
#: named by its own timeout.
GIT_TIMEOUT = 5
STEP_TIMEOUT = 10


def _git_environment(home: Path) -> dict[str, str]:
    """git as the case built it: the caller's `PATH` and none of their git.

    No `GIT_*` variable of the caller's reaches it -- an inherited `GIT_DIR`
    would point it at another repository -- and neither does their global or
    system configuration, where a signing helper or an excludes file would
    decide what the selection sees.
    """
    return {
        'PATH': os.environ['PATH'],
        'HOME': str(home),
        'GIT_CONFIG_GLOBAL': os.devnull,
        'GIT_CONFIG_NOSYSTEM': '1',
    }


def _git(tree: Path, *args: str) -> None:
    process_sessions.run(
        ['git', '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', *args],
        cwd=tree,
        env=_git_environment(tree.parent),
        timeout=GIT_TIMEOUT,
        check=True,
    )


def _select(tmp_path: Path, event: str, changed: str) -> list[str]:
    """What the selection picks when the last commit changed `changed`, as a run of `event` sees it."""
    tree = tmp_path / event
    for name in ('alpha', 'beta'):
        (tree / 'docker').mkdir(parents=True, exist_ok=True)
        (tree / 'docker' / f'{name}.Containerfile').write_text('FROM scratch\n')
    (tree / '.github' / 'workflows').mkdir(parents=True)
    (tree / '.github' / 'workflows' / 'images.yml').write_text('name: images\n')
    _git(tree, 'init', '-q')
    _git(tree, 'add', '-A')
    _git(tree, 'commit', '-qm', 'base')
    (tree / changed).write_text((tree / changed).read_text() + '# changed\n')
    _git(tree, 'commit', '-qam', 'change')
    output = tree.parent / f'{event}.output'
    output.write_text('')
    step = _select_step()
    env = {
        **_git_environment(tree.parent),
        'EVENT': event,
        'BASE': cast(str, step['env']['BASE']),
        'GITHUB_OUTPUT': str(output),
    }
    process_sessions.run(['bash', '-c', cast(str, step['run'])], cwd=tree, env=env, timeout=STEP_TIMEOUT, check=True)
    (line,) = output.read_text().splitlines()
    return cast(list[str], json.loads(line.removeprefix('images=')))


def test_the_selection_step_the_cases_run_is_the_one_the_runner_runs() -> None:
    step = _select_step()
    # The cases set `EVENT` themselves and take `BASE` from the step as it
    # stands, so `BASE` has to be a value the runner passes through unchanged.
    assert set(step['env']) == {'EVENT', 'BASE'}
    assert '${{' not in step['env']['BASE']
    assert '${{' not in step['run']


@pytest.mark.parametrize('event', ['push', 'workflow_dispatch'])
def test_a_run_on_main_selects_every_image(event: str, tmp_path: Path) -> None:
    """The published check skips what is there; a push narrowed by its diff would lose images.

    The concurrency group keeps one push run waiting and a newer push cancels
    it, so an image changed only by the cancelled run would be selected by no
    run at all, and nothing would report it.
    """
    assert _select(tmp_path, event, 'docker/alpha.Containerfile') == ['alpha', 'beta']


def test_a_pull_request_selects_the_images_it_changes(tmp_path: Path) -> None:
    assert _select(tmp_path, 'pull_request', 'docker/alpha.Containerfile') == ['alpha']


def test_a_pull_request_changing_the_machinery_selects_every_image(tmp_path: Path) -> None:
    assert _select(tmp_path, 'pull_request', '.github/workflows/images.yml') == ['alpha', 'beta']


# --------------------------------------------------------------------------
# The publish.


def test_a_tag_the_registry_serves_reads_as_published(tmp_path: Path) -> None:
    conf = _run_conf(ROOT, tmp_path, 'emailproxy', registry='serves')
    assert conf.returncode == 0, conf.stderr
    assert conf.outputs['published'] == 'true'
    assert conf.inspected == [f'inspect --raw docker://{conf.ref}']


def test_a_tag_the_registry_does_not_know_reads_as_unpublished(tmp_path: Path) -> None:
    conf = _run_conf(ROOT, tmp_path, 'emailproxy', registry='unknown')
    assert conf.returncode == 0, conf.stderr
    assert conf.outputs['published'] == 'false'


def test_a_registry_that_does_not_answer_stops_the_job(tmp_path: Path) -> None:
    """Fail closed: read as absent, an outage would push over whatever the tag serves."""
    conf = _run_conf(ROOT, tmp_path, 'emailproxy', registry='unreachable')
    assert conf.returncode != 0
    assert 'published' not in conf.outputs


#: What pushes a tag, in a step of the workflow.
PUSH = re.compile(r'\bbuildah\s+(?:manifest\s+)?push\b')
#: The conf step's answer to whether the registry serves the tag already.
PUBLISHED = 'steps.conf.outputs.published'
REF = 'github.ref'
MAIN = 'refs/heads/main'
#: A value no condition compares a path with, standing for every such value.
UNNAMED = 'a value no condition names'


@dataclass(frozen=True)
class Push:
    job: str
    step: str
    after_conf: bool
    #: Its job's condition and its own, both of which GitHub requires to run it.
    conditions: tuple[Condition, Condition]

    def values(self, path: str) -> list[str]:
        """Every value `path` can hold, as far as the conditions can tell two apart.

        A condition only compares a path with a literal, so the values of a
        path fall into the literals it is compared with and the rest, which no
        comparison tells apart: each literal and `UNNAMED` cover them all.
        """
        compared = {literal for condition in self.conditions for read, literal in condition.comparisons if read == path}
        assert UNNAMED not in compared, f'{self.job}: a condition compares {path} with {UNNAMED!r}'
        return sorted(compared | {UNNAMED})

    def runs_with(self, path: str, value: str) -> bool:
        """Whether the step runs with `path` holding `value`, for some value of every other path its conditions read.

        `success()` is taken to hold: a condition reads it only as the implicit
        `success() && (...)`, so its failing can stop the step and never run it.
        """
        others = sorted({read for condition in self.conditions for read in condition.paths} - {path})
        for combination in product(*(self.values(other) for other in others)):
            given = {path: value, **dict(zip(others, combination, strict=True))}
            if all(condition.runs(given, succeeded=True) for condition in self.conditions):
                return True
        return False


def _pushes() -> list[Push]:
    """Every step of the workflow that pushes a tag, with what gates it."""
    found: list[Push] = []
    for name, job in cast(dict[str, dict[str, Any]], _load(WORKFLOW)['jobs']).items():
        after_conf = False
        for step in cast(list[dict[str, Any]], job.get('steps', [])):
            if step.get('uses') == './.github/actions/image-conf' and step.get('id') == 'conf':
                after_conf = True
            if PUSH.search(cast(str, step.get('run', ''))):
                where = f'images.yml: {name}'
                conditions = (
                    Condition(str(job.get('if', '')), where),
                    Condition(str(step.get('if', '')), f'{where}: {step.get("name", "")}'),
                )
                found.append(Push(name, cast(str, step.get('name', '')), after_conf, conditions))
    return found


def test_every_push_is_held_by_the_published_check() -> None:
    """Every step that pushes runs only when its job's conf step found the tag unpublished.

    Read off the workflow rather than trusted to the two steps written today,
    and read as GitHub evaluates the job's condition and the step's: no value
    of anything else they read lets a push run on a tag the registry already
    serves. A push added to the build step, whose condition names the check
    beside an `||` that lets every pull request through, would push over a
    published tag.
    """
    pushes = _pushes()
    assert len(pushes) >= 2, 'the census found neither the per-architecture push nor the manifest push'
    for push in pushes:
        assert push.after_conf, f'{push.job}: a push before the conf step: {push.step}'
        assert not push.runs_with(PUBLISHED, 'true'), f'{push.job}: a push not held by the published check: {push.step}'


def test_only_main_publishes() -> None:
    """A dispatch from a branch builds, and pushes nothing.

    Otherwise it would publish an unreviewed image under a well-formed tag,
    or, with `main`'s files, race `main`'s own run from its own concurrency
    group and stitch the same tag twice.
    """
    for push in _pushes():
        off_main = [ref for ref in push.values(REF) if ref.casefold() != MAIN and push.runs_with(REF, ref)]
        assert off_main == [], f'{push.job}: publishes off main, from {off_main}: {push.step}'


# --------------------------------------------------------------------------
# Renovate keeps the pins current.

#: What `renovate.json5` reads a conf's pins with, as renovate reads each
#: pattern: a version with its digest on the next line, and a whole
#: `<tag>@<digest>` in one value.
CONF_VERSION_MATCH_STRING = (
    r'# renovate: datasource=(?<datasource>\S+) depName=(?<depName>\S+)'
    r'(?: versioning=(?<versioning>\S+))?(?: extractVersion=(?<extractVersion>\S+))?'
    r'\s+[A-Za-z_][A-Za-z0-9_]*=(?<currentValue>\d[\w.+-]*)'
    r'(?:\s+[A-Za-z_][A-Za-z0-9_]*_DIGEST=(?<currentDigest>sha256:[0-9a-f]{64}))?'
)
CONF_REFERENCE_MATCH_STRING = (
    r'# renovate: datasource=(?<datasource>\S+) depName=(?<depName>\S+)(?: versioning=(?<versioning>\S+))?'
    r'\s+[A-Za-z_][A-Za-z0-9_]*=(?<currentValue>[A-Za-z][\w.-]*)@(?<currentDigest>sha256:[0-9a-f]{64})'
)


@pytest.mark.parametrize('image', _images())
def test_renovate_reads_every_digest_a_conf_pins(image: str) -> None:
    """Every digest in a conf is one renovate captures, beside the tag it belongs to.

    Renovate reads its configuration from the default branch, so a digest
    that no pattern reaches would sit unrefreshed and report nothing -- or,
    beside a version renovate does move, stay behind when the version moves,
    and a build pulls by digest, so it would build the old image under the new
    version's name.
    """
    _ = custom_manager(renovate_config(), CONF_VERSION_MATCH_STRING)
    _ = custom_manager(renovate_config(), CONF_REFERENCE_MATCH_STRING)

    text = (DOCKER / f'{image}.conf').read_text()
    pinned = set(re.findall(r'sha256:[0-9a-f]{64}', text))
    captured: set[str] = set()
    for pattern in (CONF_VERSION_MATCH_STRING, CONF_REFERENCE_MATCH_STRING):
        for found in as_python_spells_it(pattern).finditer(text):
            if found.group('currentDigest'):
                assert found.group('datasource') == 'docker', found.group(0)
                assert found.group('currentValue'), found.group(0)
                captured.add(found.group('currentDigest'))
    assert captured == pinned


@pytest.mark.parametrize('image', _images())
def test_a_reference_pin_names_a_versioning_its_tag_reads_under(image: str) -> None:
    """A `<tag>@<digest>` pin is one renovate reads releases off, not only digest refreshes.

    Its tag is not a version by itself (`pg15-v0.3.0-amd64`), so under the
    default versioning renovate would refresh the digest and never offer a
    release: the pin would sit on its release without a word. The hint's
    regex versioning is what reads one, and it has to match the tag it sits
    above.
    """
    text = (DOCKER / f'{image}.conf').read_text()
    for found in as_python_spells_it(CONF_REFERENCE_MATCH_STRING).finditer(text):
        versioning = found.group('versioning') or ''
        assert versioning.startswith('regex:'), f'{found.group("currentValue")} names no regex versioning'
        assert as_python_spells_it(versioning.removeprefix('regex:')).fullmatch(found.group('currentValue')), versioning


# --------------------------------------------------------------------------
# An image that runs this repository's Python.
#
# It carries the interpreter line `.python-version` names and, of each package
# it installs for that code, a release inside the range `pyproject.toml`
# declares (framework/ci.md §4). The package census is every image whose conf
# pins, under a `pypi` hint, a package `pyproject.toml` declares: a package of
# this repository's is installed for this repository's code. Equality with
# `uv.lock` is not the rule, because lock maintenance moves a package inside
# its range and the image would have to be rebuilt after every move. An image
# that runs this repository's code on the standard library alone installs none
# of the declared packages, so it is outside that census; review puts it under
# renovate's bound on the interpreter line, and the line census -- the package
# census and every image the bound names -- holds its base to the line.

#: The base an image takes its interpreter from, by the name the dockerfile
#: manager reads it under, and so the name renovate's rules match.
PYTHON_IMAGE = 'docker.io/library/python'


@dataclass(frozen=True)
class PypiPin:
    package: str
    version: str


def _pypi_pins(conf_text: str) -> list[PypiPin]:
    """The conf's `pypi` pins, read with the pattern renovate reads them with."""
    return [
        PypiPin(found.group('depName'), found.group('currentValue'))
        for found in as_python_spells_it(CONF_VERSION_MATCH_STRING).finditer(conf_text)
        if found.group('datasource') == 'pypi'
    ]


def _declared() -> dict[str, Requirement]:
    """`pyproject.toml`'s `[project] dependencies`, by canonical name."""
    pyproject = tomllib.loads((ROOT / 'pyproject.toml').read_text())
    held = [Requirement(line) for line in cast(list[str], pyproject['project']['dependencies'])]
    return {canonicalize_name(requirement.name): requirement for requirement in held}


def _python_images() -> list[str]:
    declared = _declared()
    return [
        image
        for image in _images()
        if any(canonicalize_name(pin.package) in declared for pin in _pypi_pins((DOCKER / f'{image}.conf').read_text()))
    ]


def _python_bounds() -> list[Json5Object]:
    """The `allowedVersions` rules that bound a `python` base: each names its Containerfiles by file."""
    return [
        rule
        for rule in renovate_config()['packageRules']
        if rule.get('matchDepNames') == [PYTHON_IMAGE] and 'allowedVersions' in rule
    ]


def _line_images() -> list[str]:
    """The package census, and every image whose Containerfile a bound on the `python` base names."""
    bounded = {
        path.removeprefix('docker/').removesuffix('.Containerfile')
        for rule in _python_bounds()
        for path in rule.get('matchFileNames', [])
    }
    return [image for image in _images() if image in bounded or image in _python_images()]


def _python_line() -> str:
    """The `<major>.<minor>` of the interpreter `.python-version` pins."""
    major, minor = (ROOT / '.python-version').read_text().strip().split('.')[:2]
    return f'{major}.{minor}'


def _off_the_line(bases: list[str], line: str) -> list[str]:
    """What keeps `bases` from carrying the interpreter `line`: every base but one `python` tag on it."""
    pythons = [base for base in bases if base.split('@', 1)[0].rsplit(':', 1)[0] == PYTHON_IMAGE]
    if len(pythons) != 1:
        return [f'{len(pythons)} {PYTHON_IMAGE} bases among {bases}']
    tag = pythons[0].split('@', 1)[0].rsplit(':', 1)[1]
    return [] if re.match(rf'{re.escape(line)}(?![\d])', tag) else [f'{tag} is not on {line}']


def _outside_the_range(pins: list[PypiPin], declared: dict[str, Requirement]) -> list[str]:
    """Each pin `pyproject.toml` does not declare, or whose release its range refuses."""
    found: list[str] = []
    for pin in pins:
        requirement = declared.get(canonicalize_name(pin.package))
        if requirement is None:
            found.append(f'{pin.package} is not a dependency pyproject.toml declares')
        elif not requirement.specifier.contains(pin.version, prereleases=True):
            found.append(f'{pin.package}=={pin.version} is outside {requirement.specifier}')
    return found


def test_the_census_finds_an_image_running_this_repositorys_python() -> None:
    """Not vacuous: the OCI SDK runtime is one today, so an empty census is a census that broke."""
    assert _python_images()


def test_the_line_census_holds_an_image_of_the_standard_library_alone() -> None:
    """Not vacuous: the Postgres client runtime is one today, under the bound and outside the package census."""
    assert set(_line_images()) - set(_python_images())


@pytest.mark.parametrize('image', _line_images())
def test_an_image_running_this_repositorys_python_is_on_its_line(image: str, tmp_path: Path) -> None:
    """The base carries the line the gate type-checks and tests at, on every architecture built."""
    recipe = (DOCKER / f'{image}.Containerfile').read_text()
    for arch in _architectures():
        conf = _run_conf(ROOT, tmp_path / arch, image, arch=arch)
        assert conf.returncode == 0, conf.stderr
        assert _off_the_line(_bases(recipe, {**conf.args, 'TARGETARCH': arch}), _python_line()) == []


@pytest.mark.parametrize('image', _python_images())
def test_an_image_running_this_repositorys_python_installs_inside_its_ranges(image: str) -> None:
    pins = _pypi_pins((DOCKER / f'{image}.conf').read_text())
    assert _outside_the_range(pins, _declared()) == []


PYTHON_BASE = f'{PYTHON_IMAGE}:{{}}@{PINNED_DIGEST}'

#: Bases, each with whether it carries the line 3.12.
LINE_CASES = {
    'the line': ([PYTHON_BASE.format('3.12-slim')], True),
    'a release of the line': ([PYTHON_BASE.format('3.12.15-slim')], True),
    'the next line': ([PYTHON_BASE.format('3.13-slim')], False),
    'a line the pinned one is a prefix of': ([PYTHON_BASE.format('3.120-slim')], False),
    'another image': ([f'docker.io/library/debian:13-slim@{PINNED_DIGEST}'], False),
    'two interpreters': ([PYTHON_BASE.format('3.12-slim'), PYTHON_BASE.format('3.13-slim')], False),
}


@pytest.mark.parametrize('case', LINE_CASES)
def test_a_base_carries_the_line_only_on_its_tag(case: str) -> None:
    bases, on = LINE_CASES[case]
    assert (_off_the_line(bases, '3.12') == []) == on


#: Pins, each with whether `oci>=2.184.2,<3` admits it.
RANGE_CASES = {
    'a release inside the range': ([PypiPin('oci', '2.191.0')], True),
    'the next major': ([PypiPin('oci', '3.0.0')], False),
    'below the floor': ([PypiPin('oci', '2.184.1')], False),
    'a package pyproject.toml does not declare': ([PypiPin('oci-cli', '3.70.0')], False),
    'a name spelled otherwise': ([PypiPin('OCI', '2.191.0')], True),
}


@pytest.mark.parametrize('case', RANGE_CASES)
def test_a_pin_is_held_to_the_declared_range(case: str) -> None:
    pins, inside = RANGE_CASES[case]
    assert (_outside_the_range(pins, {'oci': Requirement('oci>=2.184.2,<3')}) == []) == inside


def _python_tag(bases: list[str]) -> str:
    """The tag of the one `python` base among `bases`."""
    (base,) = [base for base in bases if base.split('@', 1)[0].rsplit(':', 1)[0] == PYTHON_IMAGE]
    return base.split('@', 1)[0].rsplit(':', 1)[1]


def _next_line(tag: str) -> str:
    """The first tag of the line after `tag`'s, in its form: its next minor."""
    found = re.match(r'(\d+)\.(\d+)(\.\d+)?(.*)$', tag)
    assert found is not None, f'{tag} is not a version tag'
    return f'{found[1]}.{int(found[2]) + 1}{".0" if found[3] else ""}{found[4]}'


@pytest.mark.parametrize(
    ('tag', 'following'), [('3.12-slim', '3.13-slim'), ('3.12.15-slim', '3.13.0-slim'), ('3.9-slim', '3.10-slim')]
)
def test_the_next_line_of_a_tag_is_its_next_minor(tag: str, following: str) -> None:
    assert _next_line(tag) == following


def _bound(path: str) -> re.Pattern[str]:
    """The `allowedVersions` of the one rule naming the `python` base of `path`, as a regular expression."""
    named = [
        bound
        for rule in _python_bounds()
        if path in rule.get('matchFileNames', []) and (bound := allowed_versions(rule)) is not None
    ]
    assert len(named) == 1, f'{len(named)} rules bound the base of {path}; renovate needs one'
    return named[0]


@pytest.mark.parametrize('image', _line_images())
def test_renovate_bounds_the_base_to_its_line(image: str, tmp_path: Path) -> None:
    """The bound admits the base's tag and not the next line's, so renovate offers the base no move off its line.

    The tag is held to `.python-version` by the line test above, so the bound
    is held to the line through it.
    """
    conf = _run_conf(ROOT, tmp_path, image)
    assert conf.returncode == 0, conf.stderr
    tag = _python_tag(_bases((DOCKER / f'{image}.Containerfile').read_text(), conf.args))
    line = _bound(f'docker/{image}.Containerfile')
    assert line.search(tag), f'{image}: the bound {line.pattern} refuses the base {tag}'
    assert not line.search(_next_line(tag)), f'{image}: the bound {line.pattern} admits {_next_line(tag)}'


# --------------------------------------------------------------------------
# The Postgres client of the state backend.
#
# A cluster job reaches the state backend with the client this image carries.
# The image installs the client of the major its conf names, and the
# appliance's server is whatever major `settings.POSTGRES_TAG` names. They
# are held equal, as `tests/test_postgres_client.py` holds the workstation's
# client, so that moving the server is red until the client has moved with it.
# The package is held apart from the directory its binaries are reached in:
# an unversioned package installs whatever major the base's Debian release
# defaults to, which a directory of the right major on `PATH` would not reveal.

#: The image a cluster job reaches the state backend with.
STATE_CLIENT = 'postgres-client'

#: The major of a versioned client package the recipe installs.
CLIENT_PACKAGE = re.compile(r'\bpostgresql-client-(\d+)\b')

#: The major of a directory under `/usr/lib/postgresql/` the recipe reaches binaries in.
CLIENT_DIRECTORY = re.compile(r'/usr/lib/postgresql/(\d+)/')


def _majors(recipe: str) -> tuple[set[str], set[str]]:
    """The majors of the client packages `recipe` installs, and of the directories it reaches binaries in."""
    return set(CLIENT_PACKAGE.findall(recipe)), set(CLIENT_DIRECTORY.findall(recipe))


def _server_major() -> str:
    found = re.match(r'\d+', settings.POSTGRES_TAG)
    assert found is not None, f'{settings.POSTGRES_TAG!r} does not start with a major'
    return found.group()


#: Recipes, each with the majors of the packages it installs and of the directories it reaches.
MAJOR_CASES: dict[str, tuple[str, tuple[set[str], set[str]]]] = {
    'the package and its directory': (
        'RUN apt-get install postgresql-client-17\nENV PATH=/usr/lib/postgresql/17/bin:$PATH\n',
        ({'17'}, {'17'}),
    ),
    'a directory of another major': (
        'RUN apt-get install postgresql-client-17\nENV PATH=/usr/lib/postgresql/16/bin:$PATH\n',
        ({'17'}, {'16'}),
    ),
    'the unversioned package beside a directory': (
        'RUN apt-get install postgresql-client\nENV PATH=/usr/lib/postgresql/17/bin:$PATH\n',
        (set(), {'17'}),
    ),
}


@pytest.mark.parametrize('case', MAJOR_CASES)
def test_the_majors_a_recipe_names_are_read(case: str) -> None:
    recipe, majors = MAJOR_CASES[case]
    assert _majors(recipe) == majors


def test_the_state_client_is_on_the_servers_major(tmp_path: Path) -> None:
    """The package the recipe installs and the directory it reaches are each of the server's major, on every architecture.

    Resolved the way the build resolves the recipe, with the build args the
    conf step writes for each architecture.
    """
    recipe = (DOCKER / f'{STATE_CLIENT}.Containerfile').read_text()
    instructions = '\n'.join(line for line in recipe.splitlines() if not line.lstrip().startswith('#'))
    for arch in _architectures():
        conf = _run_conf(ROOT, tmp_path / arch, STATE_CLIENT, arch=arch)
        assert conf.returncode == 0, conf.stderr
        packages, directories = _majors(_substituted(instructions, conf.args))
        assert packages == {_server_major()}, f'{arch}: the client packages installed are of {packages}'
        assert directories == {_server_major()}, f'{arch}: the client directories reached are of {directories}'
