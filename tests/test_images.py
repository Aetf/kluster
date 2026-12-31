"""The self-built images: what they are built from, and which build each of their tags serves.

`images.yml` builds `docker/<image>.Containerfile` with the build args its
`.conf` resolves to, and publishes the result under a tag the image-conf action
derives. The cases below hold these properties of it (framework/ci.md §4):

- **What an image is built from is written down whole.** Every base is pinned
  by digest, so a rebuild pulls what the files name rather than what a tag
  upstream points to that day, and every `ADD` names the bytes it fetches, or
  is listed as a signed fetch, whose signature the recipe checks.
- **A build's tag is never pushed again.** The tag carries a fingerprint of
  those files, so a change to what the image is built from moves the tag and a
  comment edit does not; and a push run whose tag the registry already serves
  pushes no build for that image.
- **A run on `main` has a job for each image the registry lacks something of,
  and for no other.** What it lacks is read off the registry for every image,
  so a run answers for whatever an earlier one was cancelled or failed before
  publishing.
- **The version's tag never goes back.** The conf's `TAG` alone names the build
  of the recipe `main` holds, so only a run whose recipe is still `main`'s
  points it.

An image that runs this repository's Python is held besides to the
interpreter line and the package ranges that code is checked against, and
renovate to offering it nothing past them; and the image a cluster job reaches
the state backend with, to a client of the server's major: the last sections
below.

The action's step and the selection are `kluster.scripts.images`, and the
cases run its functions with the commands it starts -- `git`, and the `bash`
that sources a conf -- running for real, and the one that reaches the network,
`skopeo`, answered the way the registry answers.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tomllib
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from itertools import product
from pathlib import Path
from typing import Any, cast

import process_sessions
import pytest
import yaml
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from renovate_config import Json5Object, Pin, allowed_versions, as_version, pins_off, renovate_config, versioning
from workflow_files import Condition, mapping, read_workflow, workflow_on

from kluster.lib import Refused
from kluster.lib.state_backend import settings
from kluster.lib.versions import IMAGE, Versions, read_versions
from kluster.scripts import images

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


# --------------------------------------------------------------------------
# Running the module.

#: Each command's bound, the `git` and `bash` the module starts.
COMMAND_TIMEOUT = 30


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


def _runner(tree: Path) -> images.Runner:
    """The module's commands run in `tree` as a runner does, each in a session of its own."""

    def run(command: Sequence[str]) -> images.Ran:
        done = process_sessions.run(
            command, cwd=tree, env=_git_environment(tree.parent), text=True, timeout=COMMAND_TIMEOUT
        )
        return images.Ran(done.returncode, cast(str, done.stdout), cast(str, done.stderr))

    return run


@dataclass(frozen=True)
class Conf:
    ref: str
    version_ref: str
    args: dict[str, str]


def _run_conf(tree: Path, image: str, *, arch: str = '') -> Conf:
    """`image`'s reference and build arguments, as the conf step resolves them from `tree`."""
    found = images.conf(tree, _runner(tree), image, arch, OWNER)
    args = dict(line.split('=', 1) for line in found.args.splitlines())
    return Conf(found.ref, found.version_ref, args)


def _copy_docker(tmp_path: Path) -> Path:
    tree = tmp_path / 'tree'
    shutil.copytree(DOCKER, tree / 'docker')
    return tree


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


#: A line of a recipe continued on the next.
CONTINUED = re.compile(r'\\[ \t]*\n')


def _instructions(recipe: str) -> list[str]:
    """The recipe's instructions, each on one line, without its comments."""
    return [line.strip() for line in CONTINUED.sub(' ', images.recipe(recipe.encode()).decode()).splitlines()]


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

    for line in _instructions(recipe):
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
def test_every_base_is_pinned_by_digest(image: str) -> None:
    """Every `FROM` resolves, for every architecture built, to a tag with its digest.

    Resolved the way the build resolves it -- with the build args the conf
    step writes for that architecture, and `TARGETARCH` -- because a base
    spelled through a build arg is pinned in the conf rather than in the
    Containerfile, and one pinned per architecture is pinned in a key only that
    architecture's build reads.
    """
    recipe = (DOCKER / f'{image}.Containerfile').read_text()
    for arch in _architectures():
        conf = _run_conf(ROOT, image, arch=arch)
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


def test_an_indented_from_is_read() -> None:
    """A recipe may indent an instruction, and the base it names is pulled all the same."""
    assert _bases('FROM scratch\n  FROM docker.io/library/alpine:3.22 AS extra\n', {}) == [
        'docker.io/library/alpine:3.22'
    ]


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
    recipe = '\n'.join(_instructions((DOCKER / f'{image}.Containerfile').read_text()))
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


#: What names the bytes an `ADD` fetches: the checksum it is held to, or the
#: commit a forge serves an archive by. A commit is written whole, because a
#: branch or a tag can be named like an abbreviation of one.
CHECKSUM = re.compile(r'--checksum=sha256:[0-9a-f]{64}')
COMMIT = re.compile(r'[0-9a-f]{40}')

SYNCTHING_SOURCE = (
    'https://github.com/syncthing/syncthing/releases/download/v${SYNCTHING_VERSION}/'
    'syncthing-source-v${SYNCTHING_VERSION}.tar.gz'
)

DATASOURCE_RELEASE = (
    'https://github.com/VictoriaMetrics/victorialogs-datasource/releases/download/'
    'v${VICTORIALOGS_DATASOURCE_VERSION}/victoriametrics-logs-datasource-v${VICTORIALOGS_DATASOURCE_VERSION}.tar.gz'
)

#: The census of signed fetches: each `ADD` that names no bytes, by its image
#: and the URL as the recipe writes it. An entry is for a file for which the
#: recipe checks a signature that covers what it builds with, under a key it
#: holds by checksum or by fingerprint. That is read in the recipe when an
#: entry is written: no case here checks it.
SIGNED_FETCHES = {
    ('syncthing', SYNCTHING_SOURCE),
    ('syncthing', f'{SYNCTHING_SOURCE}.asc'),
    ('victorialogs-datasource', DATASOURCE_RELEASE),
}


def _unnamed_fetches(recipe: str, args: dict[str, str]) -> set[str]:
    """Each source of an `ADD` that does not name its bytes, as the recipe writes it.

    A source that is no URL is read like one, and names no bytes either.
    """
    unnamed: set[str] = set()
    for instruction in _instructions(recipe):
        found = COPY_OR_ADD.match(instruction)
        if found is None or found.group(1).upper() != 'ADD':
            continue
        words = found.group('rest').split()[:-1]
        if any(CHECKSUM.fullmatch(_substituted(word, args)) for word in words):
            continue
        for source in (word for word in words if not word.startswith('--')):
            values = [args.get(name.group(1) or name.group(2), '') for name in VARIABLE.finditer(source)]
            if not any(COMMIT.fullmatch(value) for value in values):
                unnamed.add(source)
    return unnamed


def _unnamed_fetches_of(image: str) -> set[str]:
    """`_unnamed_fetches` of an image's own recipe and conf, over every architecture built."""
    recipe = (DOCKER / f'{image}.Containerfile').read_text()
    unnamed: set[str] = set()
    for arch in _architectures():
        unnamed |= _unnamed_fetches(recipe, _run_conf(ROOT, image, arch=arch).args)
    return unnamed


@pytest.mark.parametrize('image', _images())
def test_every_add_names_its_bytes_or_is_a_signed_fetch(image: str) -> None:
    """An `ADD` of a URL alone builds whatever the URL serves that day, under a tag that does not move with it."""
    unsigned = [url for url in _unnamed_fetches_of(image) if (image, url) not in SIGNED_FETCHES]
    assert unsigned == [], f'{image} fetches by neither a checksum nor a whole commit: {unsigned}'


@pytest.mark.parametrize(('image', 'url'), sorted(SIGNED_FETCHES))
def test_a_signed_fetch_is_one_its_recipe_makes(image: str, url: str) -> None:
    """An entry whose `ADD` is gone, or names its bytes now, excuses nothing."""
    assert image in _images(), f'{image} is built no more, and its signed fetch stands: {url}'
    assert url in _unnamed_fetches_of(image), f'{image} has no such fetch: {url}'


#: `ADD` instructions, each with the sources in it that name no bytes, under a
#: conf of `ADD_ARGS`.
ADD_ARGS = {'COMMIT': 'a0' * 20, 'SHORT': 'a0' * 6, 'VERSION': '1.2.3', 'SUM': PINNED_DIGEST}
ADDS: dict[str, tuple[str, set[str]]] = {
    'a URL alone': ('ADD https://example.invalid/a /a\n', {'https://example.invalid/a'}),
    'a version': ('ADD https://example.invalid/v${VERSION} /a\n', {'https://example.invalid/v${VERSION}'}),
    'a whole commit': ('ADD https://example.invalid/${COMMIT}.tar.gz /a\n', set()),
    'an abbreviated commit': ('ADD https://example.invalid/${SHORT} /a\n', {'https://example.invalid/${SHORT}'}),
    'a checksum': (f'ADD --checksum={PINNED_DIGEST} https://example.invalid/a /a\n', set()),
    'a checksum in the conf': ('ADD --checksum=${SUM} https://example.invalid/a /a\n', set()),
    'a checksum the conf does not carry': (
        'ADD --checksum=${GONE} https://example.invalid/a /a\n',
        {'https://example.invalid/a'},
    ),
    'a URL alone, on a continued line': (
        'ADD \\\n  # a comment\n  https://example.invalid/a /a\n',
        {'https://example.invalid/a'},
    ),
    'a URL alone beside a commit': (
        'ADD https://example.invalid/${COMMIT} https://example.invalid/b /a/\n',
        {'https://example.invalid/b'},
    ),
}


@pytest.mark.parametrize('case', ADDS)
def test_an_add_names_its_bytes_by_a_checksum_or_a_whole_commit(case: str) -> None:
    instruction, unnamed = ADDS[case]
    assert _unnamed_fetches(f'FROM scratch\n{instruction}', ADD_ARGS) == unnamed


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
def test_the_tags_are_the_conf_tag_with_a_fingerprint_and_alone(image: str) -> None:
    """One pair of references per image, whatever the architecture: the manifest stitches the two builds under the first."""
    name, tag = _conf_tag(ROOT, image)
    refs = {
        (conf.ref, conf.version_ref) for conf in (_run_conf(ROOT, image, arch=arch) for arch in ['', *_architectures()])
    }
    ((ref, version_ref),) = refs
    found = FINGERPRINTED.match(ref)
    assert found is not None, ref
    assert found.group('name') == f'ghcr.io/{OWNER.lower()}/{name}'
    assert found.group('tag') == tag
    assert version_ref == f'{found.group("name")}:{tag}'


def _edit(path: Path, old: str, new: str) -> None:
    text = path.read_text()
    assert text.count(old) >= 1, f'{path.name} carries no {old!r}'
    path.write_text(text.replace(old, new, 1))


@pytest.mark.parametrize('image', _images())
def test_a_comment_edit_keeps_the_tag(image: str, tmp_path: Path) -> None:
    """A comment or a blank line, in either file, is not something the image is built from."""
    tree = _copy_docker(tmp_path)
    before = _run_conf(tree, image).ref
    for path in (tree / 'docker' / f'{image}.Containerfile', tree / 'docker' / f'{image}.conf'):
        path.write_text('# a comment\n\n' + path.read_text().replace('\n#', '\n# reworded\n#', 1) + '\n  # trailing\n')
    assert _run_conf(tree, image).ref == before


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
    before = _run_conf(tree, image).ref
    change(tree / 'docker' / f'{image}.{suffix}')
    assert _run_conf(tree, image).ref != before


def test_a_per_architecture_key_reaches_only_its_own_build(tmp_path: Path) -> None:
    """`<KEY>_<ARCH>` reaches the build for that architecture as `<KEY>`, moves the fingerprint, and is absent otherwise."""
    docker_dir = tmp_path / 'docker'
    docker_dir.mkdir()
    (docker_dir / 'sample.Containerfile').write_text('ARG TOOL\nFROM registry.example.invalid/tool:${TOOL}\n')
    conf_path = docker_dir / 'sample.conf'
    conf_path.write_text(
        '\n'.join(
            [
                'IMAGE=sample',
                f'TOOL_AMD64=1.0.0-amd64@sha256:{"0" * 64}',
                f'TOOL_ARM64=1.0.0-arm64@sha256:{"1" * 64}',
                'TAG=1.0.0',
                '',
            ]
        )
    )
    for arch in _architectures():
        conf = _run_conf(tmp_path, 'sample', arch=arch)
        assert conf.args['TOOL'] == conf.args[f'TOOL_{arch.upper()}']
    before = _run_conf(tmp_path, 'sample')
    assert 'TOOL' not in before.args
    _flip_hex_after(r'_ARM64=[^@\s]+@sha256:')(conf_path)
    assert _run_conf(tmp_path, 'sample').ref != before.ref


@pytest.mark.parametrize('image', _images())
def test_per_architecture_pins_name_one_release(image: str) -> None:
    """The architectures' references to one upstream differ by the architecture alone.

    Upstream has published releases for one architecture only, so a grouped
    renovate pull request can move one line and not the other, and a bump
    under `docker/` previews as a zero diff, so no preview would show it: the
    image would ship each architecture a different release under one tag.
    """
    arches = _architectures()
    conf = _run_conf(ROOT, image)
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


# --------------------------------------------------------------------------
# The selection.

#: A file of each machinery entry: the entry itself, or one under it.
MACHINE_FILES = [entry + 'action.yml' if entry.endswith('/') else entry for entry in images.MACHINERY]


def _git(tree: Path, *args: str) -> None:
    process_sessions.run(
        ['git', '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', *args],
        cwd=tree,
        env=_git_environment(tree.parent),
        timeout=COMMAND_TIMEOUT,
        check=True,
    )


def _changed(tmp_path: Path, changed: str) -> Path:
    """A repository of two images whose last commit changed `changed`, its parent the base."""
    tree = tmp_path / 'tree'
    for path in ['docker/alpha.Containerfile', 'docker/beta.Containerfile', *MACHINE_FILES]:
        (tree / path).parent.mkdir(parents=True, exist_ok=True)
        (tree / path).write_text('FROM scratch\n')
    _git(tree, 'init', '-q', '-b', 'main')
    _git(tree, 'add', '-A')
    _git(tree, 'commit', '-qm', 'base')
    (tree / changed).write_text((tree / changed).read_text() + '# changed\n')
    _git(tree, 'commit', '-qam', 'change')
    return tree


def _touched(tmp_path: Path, changed: str) -> list[str]:
    """What a pull request builds when it changed `changed`."""
    tree = _changed(tmp_path, changed)
    return images.touched(tree, _runner(tree), 'HEAD^1')


def test_a_pull_request_selects_the_images_it_changes(tmp_path: Path) -> None:
    assert _touched(tmp_path, 'docker/alpha.Containerfile') == ['alpha']


@pytest.mark.parametrize('machine', MACHINE_FILES)
def test_a_pull_request_changing_the_machinery_selects_every_image(machine: str, tmp_path: Path) -> None:
    assert _touched(tmp_path, machine) == ['alpha', 'beta']


def test_a_pull_request_with_no_base_selects_every_image(tmp_path: Path) -> None:
    tree = _changed(tmp_path, 'docker/alpha.Containerfile')
    assert images.touched(tree, _runner(tree), 'a0' * 20) == ['alpha', 'beta']


#: What the registry serves of an image as a run on `main` starts: the
#: manifest at the build's tag and the one at the version's, `None` for a tag
#: it does not know. With each, whether the image is to be built, and whether
#: it is to be stitched or pointed.
SERVED: dict[str, tuple[str | None, str | None, bool, bool]] = {
    'done': ('its build', 'its build', False, False),
    'never-published': (None, None, True, True),
    'changed-since': (None, 'an earlier build', True, True),
    'never-pointed': ('its build', None, False, True),
    'pointed-elsewhere': ('its build', 'another build', False, True),
}


def _select_on_main(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    event: str,
    unanswered: tuple[str, str] | None = None,
    answer: str = '',
) -> tuple[int, dict[str, list[str]]]:
    """The exit and the lists of a selection over one image in each state of `SERVED`.

    The registry gives `answer`, of `NO_ANSWER`, for `unanswered`, an image and
    which of its tags, `build` or `version`. The tree is no repository, so nothing here can
    be read off a commit.
    """
    tree = tmp_path / 'tree'
    (tree / 'docker').mkdir(parents=True)
    for image in SERVED:
        (tree / 'docker' / f'{image}.Containerfile').write_text('FROM scratch\n')
        (tree / 'docker' / f'{image}.conf').write_text(f'IMAGE={image}\nTAG=1.0\n')
    real = _runner(tree)

    def run(command: Sequence[str]) -> images.Ran:
        if command[0] != 'skopeo':
            return real(command)
        name, tag = command[-1].removeprefix(f'docker://ghcr.io/{OWNER.lower()}/').split(':')
        kind = 'version' if tag == '1.0' else 'build'
        if (name, kind) == unanswered:
            return NO_ANSWER[answer]
        build, version, _, _ = SERVED[name]
        manifest = {'build': build, 'version': version}[kind]
        if manifest is None:
            return REGISTRY['unknown']
        return images.Ran(0, json.dumps({'schemaVersion': 2, 'annotations': {'served': manifest}}), '')

    output = tmp_path / 'output'
    output.write_text('')
    monkeypatch.chdir(tree)
    environ = {'GITHUB_OUTPUT': str(output), 'GITHUB_REPOSITORY_OWNER': OWNER}
    code = images.main(['select', event, 'HEAD^1'], runner=run, environ=environ)
    written = dict(line.split('=', 1) for line in output.read_text().splitlines())
    return code, {name: cast('list[str]', json.loads(listed)) for name, listed in written.items()}


@pytest.mark.parametrize('event', ['push', 'workflow_dispatch'])
def test_a_run_on_main_selects_the_images_the_registry_lacks_something_of(
    event: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every state a cancelled or a failed run can leave an image in is one the next run has a job for.

    The concurrency group keeps one push run waiting and a newer push cancels
    it, so a selection by the push's own diff would leave an image changed
    only by the cancelled run to no run at all, and nothing would report it.
    """
    assert _select_on_main(tmp_path, monkeypatch, event) == (
        0,
        {
            'build': sorted(image for image, (_, _, build, _) in SERVED.items() if build),
            'manifest': sorted(image for image, (_, _, _, manifest) in SERVED.items() if manifest),
        },
    )


#: What `skopeo inspect --raw` does where the registry says neither what the
#: tag serves nor that it is unknown. It prints the body of a 200 whatever it is.
NO_ANSWER = {
    'no connection': images.Ran(1, '', 'level=fatal msg="pinging container registry ghcr.io: dial tcp: i/o timeout"\n'),
    'an empty body': images.Ran(0, '', ''),
    'JSON that is no manifest': images.Ran(0, '{"errors": []}', ''),
}


@pytest.mark.parametrize('tag', ['build', 'version'])
@pytest.mark.parametrize('answer', NO_ANSWER)
def test_a_selection_the_registry_does_not_answer_fails(
    answer: str, tag: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Read as nothing to do, an outage would end the run green with an image left unpublished."""
    assert _select_on_main(tmp_path, monkeypatch, 'push', ('done', tag), answer) == (1, {})


@dataclass(frozen=True)
class Selected:
    """How a run's selection ended and what it listed, how its builds ended, and whether its manifest job runs."""

    selection: str
    build: str
    to_build: tuple[str, ...]
    to_point: tuple[str, ...]
    points: bool


SELECTED = {
    'an image to build and a version to point': Selected('success', 'success', ('alpha',), ('alpha', 'beta'), True),
    'a version to point alone': Selected('success', 'skipped', (), ('beta',), True),
    'nothing to do': Selected('success', 'skipped', (), (), False),
    'a build failed': Selected('success', 'failure', ('alpha',), ('alpha',), False),
    'a build was cancelled': Selected('success', 'cancelled', ('alpha',), ('alpha',), False),
    'the selection failed': Selected('failure', 'skipped', (), (), False),
}

#: The list a matrix takes its images from.
IMAGE_MATRIX = re.compile(r'^\$\{\{ fromJSON\((?P<path>[\w.-]+)\) \}\}$')


def _matrix_images(job: str, given: dict[str, str], *, succeeded: bool) -> list[str] | None:
    """The images `job` runs for, with every path its condition and its matrix read as in `given`; `None` where it is skipped."""
    shape = _load(WORKFLOW)['jobs'][job]
    if not Condition(str(shape['if']), f'images.yml: {job}').runs(given, succeeded=succeeded):
        return None
    found = IMAGE_MATRIX.match(str(shape['strategy']['matrix']['image']))
    assert found is not None, f'{job} takes its images from no list'
    return cast('list[str]', json.loads(given[found.group('path')]))


@pytest.mark.parametrize('case', SELECTED)
def test_each_job_runs_for_its_own_list_and_a_version_is_never_pointed_past_a_failed_build(case: str) -> None:
    """A job is skipped where its list is empty, which GitHub would fail as a matrix of nothing.

    GitHub skips a job whose needed job was skipped unless its condition says
    otherwise, and one that says so runs past a failed one too.
    """
    ended = SELECTED[case]
    listed = {'build': ended.to_build, 'manifest': ended.to_point}
    given = {
        'github.event_name': 'push',
        REF: MAIN,
        'needs.select-images.result': ended.selection,
        'needs.build.result': ended.build,
        **{
            f'needs.select-images.outputs.{name}': json.dumps(names) if ended.selection == 'success' else ''
            for name, names in listed.items()
        },
    }
    selection = ended.selection == 'success'
    assert _matrix_images('build', given, succeeded=selection) == (list(ended.to_build) or None)
    assert _matrix_images('manifest', given, succeeded=selection and ended.build == 'success') == (
        list(ended.to_point) if ended.points else None
    )


def test_a_change_to_the_machinery_runs_the_workflow() -> None:
    """A pull request changing the machinery is the one that proves it against every image, so it has to run.

    The workflow's trigger is filtered by path, and a machinery file outside
    the filter would be merged with no run at all. Each entry is in the filter
    as written, a directory as everything under it.
    """
    triggers = mapping(workflow_on(read_workflow(WORKFLOW)), 'on:')
    wanted = {entry + '**' if entry.endswith('/') else entry for entry in images.MACHINERY}
    for event in ('push', 'pull_request'):
        paths = set(cast('list[str]', mapping(triggers[event], event)['paths']))
        assert wanted <= paths, f'{event} runs on no change to {sorted(wanted - paths)}'


def test_the_selection_run_by_path_writes_its_output(tmp_path: Path) -> None:
    """The job has no environment of this project's: the script runs on the standard library and `kluster.lib`.

    Run as the job runs it, by path under `python3 -I -S`, and its outputs are
    the JSON arrays the matrices read.
    """
    tree = _changed(tmp_path, 'docker/beta.Containerfile')
    output = tmp_path / 'output'
    output.write_text('')
    process_sessions.run(
        [sys.executable, '-I', '-S', str(Path(images.__file__)), 'select', 'pull_request', 'HEAD^1'],
        cwd=tree,
        env={**_git_environment(tmp_path), 'GITHUB_OUTPUT': str(output)},
        timeout=COMMAND_TIMEOUT,
        check=True,
    )
    assert output.read_text() == 'build=["beta"]\nmanifest=[]\n'


#: What `main` changed after the commit a run was started for, and whether the
#: run's `alpha` is still the one `main` builds.
MOVES_OF_MAIN = {
    "the image's own file": ('docker/alpha.Containerfile', 'false'),
    "another image's file": ('docker/beta.Containerfile', 'true'),
    'the machinery': (MACHINE_FILES[-1], 'false'),
}


@pytest.mark.parametrize('case', MOVES_OF_MAIN)
def test_a_run_behind_main_sees_whether_its_recipe_still_stands(
    case: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A re-run builds the commit it was first run for, and must not point the version's tag back at its recipe.

    The checkout is the runner's: one commit deep, `main` past it known to the
    remote alone.
    """
    changed, expected = MOVES_OF_MAIN[case]
    remote = _changed(tmp_path, changed)
    _git(remote, 'branch', 'started-for', 'HEAD^1')
    checkout = tmp_path / 'checkout'
    _git(tmp_path, 'clone', '-q', '--depth=1', '--branch=started-for', remote.as_uri(), str(checkout))
    output = tmp_path / 'output'
    monkeypatch.chdir(checkout)

    code = images.main(['current', 'alpha'], runner=_runner(checkout), environ={'GITHUB_OUTPUT': str(output)})

    assert (code, output.read_text()) == (0, f'current={expected}\n')


# --------------------------------------------------------------------------
# The publish.

#: What `skopeo inspect` answers in each of the three cases the conf step
#: tells apart. The absent case is worded as the skopeo on the runners words
#: it: that one exits 1 for an unknown manifest, where later releases exit 2,
#: so the words are what the step can rely on.
REGISTRY = {
    'serves': images.Ran(0, '{"schemaVersion": 2}', ''),
    'unknown': images.Ran(
        1, '', 'level=fatal msg="Error parsing image name: reading manifest x in y: manifest unknown"\n'
    ),
    'unreachable': NO_ANSWER['no connection'],
}


def _registry(answer: str, asked: list[list[str]]) -> images.Runner:
    """The registry answering `answer` to every `skopeo` command, each recorded in `asked`; any other runs."""
    real = _runner(ROOT)

    def run(command: Sequence[str]) -> images.Ran:
        if command[0] != 'skopeo':
            return real(command)
        asked.append(list(command))
        return REGISTRY[answer]

    return run


def test_a_tag_the_registry_serves_reads_as_published() -> None:
    asked: list[list[str]] = []
    assert images.served(_registry('serves', asked), 'ghcr.io/o/i:t-0') == REGISTRY['serves'].stdout
    assert asked == [['skopeo', 'inspect', '--raw', 'docker://ghcr.io/o/i:t-0']]


def test_a_tag_the_registry_does_not_know_reads_as_unpublished() -> None:
    assert images.served(_registry('unknown', []), 'ghcr.io/o/i:t-0') is None


def test_a_registry_that_does_not_answer_stops_the_job() -> None:
    """Fail closed: read as absent, an outage would push over whatever the tag serves."""
    with pytest.raises(Refused, match='i/o timeout'):
        _ = images.served(_registry('unreachable', []), 'ghcr.io/o/i:t-0')


#: An output of the action, as it passes on one the conf step writes.
STEP_OUTPUT = re.compile(r'^\$\{\{ steps\.conf\.outputs\.([\w-]+) \}\}$')


@pytest.mark.parametrize('answer', REGISTRY)
def test_the_conf_step_writes_what_the_action_reads(
    answer: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each output the action passes on is one the step writes, and `published` only on the registry's answer.

    An output the action names that the step never writes is an empty string
    at every reader -- and an empty `published` reads as unpublished, which
    is a push over the tag.
    """
    named: set[str] = set()
    for name, output in mapping(_load(ACTION)['outputs'], 'outputs').items():
        found = STEP_OUTPUT.match(str(mapping(output, name)['value']))
        assert found is not None, f'{name} passes on no output of the conf step'
        named.add(found.group(1))
    output_file = tmp_path / 'output'
    output_file.write_text('')
    environ = {'GITHUB_OUTPUT': str(output_file), 'RUNNER_TEMP': str(tmp_path), 'GITHUB_REPOSITORY_OWNER': OWNER}
    monkeypatch.chdir(ROOT)

    code = images.main(['conf', 'emailproxy', '--arch', 'amd64'], runner=_registry(answer, []), environ=environ)

    written = dict(line.split('=', 1) for line in output_file.read_text().splitlines())
    expected = images.conf(ROOT, _runner(ROOT), 'emailproxy', 'amd64', OWNER)
    assert (written['ref'], written['version-ref']) == (expected.ref, expected.version_ref)
    assert Path(written['args-file']).read_text() == expected.args
    if answer == 'unreachable':
        assert (code, set(written)) == (1, named - {'published'})
    else:
        assert (code, set(written)) == (0, named)
        assert written['published'] == ('true' if answer == 'serves' else 'false')


#: What pushes a tag, in a line of a step's script.
PUSH = re.compile(r'\b(?:buildah\s+(?:manifest\s+)?push|skopeo\s+copy)\b')
#: The last word of such a line, which is the reference it pushes.
DESTINATION = re.compile(r'\s"(?:docker://)?(?P<reference>[^"\s]+)"\s*$')
#: The conf step's answer to whether the registry serves the tag already.
PUBLISHED = 'steps.conf.outputs.published'
#: The answer to whether `main` still builds the image from what the run does.
CURRENT = 'steps.main.outputs.current'
#: The one tag a push may move, as a push's destination names it.
VERSION_REF = '${{ steps.conf.outputs.version-ref }}'
REF = 'github.ref'
MAIN = 'refs/heads/main'
#: A value no condition compares a path with, standing for every such value.
UNNAMED = 'a value no condition names'


@dataclass(frozen=True)
class Push:
    job: str
    step: str
    #: The reference it pushes, the step's `env:` substituted.
    destination: str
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
            env = cast(dict[str, str], step.get('env', {}))
            for line in CONTINUED.sub(' ', cast(str, step.get('run', ''))).splitlines():
                if not PUSH.search(line):
                    continue
                pushed = DESTINATION.search(line)
                assert pushed is not None, f'{name}: a push whose destination is not read here: {line}'
                destination = _substituted(pushed.group('reference'), env)
                where = f'images.yml: {name}'
                conditions = (
                    Condition(str(job.get('if', '')), where),
                    Condition(str(step.get('if', '')), f'{where}: {step.get("name", "")}'),
                )
                found.append(Push(name, cast(str, step.get('name', '')), destination, after_conf, conditions))
    return found


def test_every_push_of_a_build_is_held_by_the_published_check() -> None:
    """Every step that pushes runs only when its job's conf step found the tag unpublished, the version's tag aside.

    Read off the workflow rather than trusted to the steps written today, and
    read as GitHub evaluates the job's condition and the step's: no value of
    anything else they read lets a push run on a tag the registry already
    serves. A push added to the build step, whose condition names the check
    beside an `||` that lets every pull request through, would push over a
    published tag.
    """
    pushes = [push for push in _pushes() if push.destination != VERSION_REF]
    assert len(pushes) >= 2, 'the census found neither the per-architecture push nor the manifest push'
    for push in pushes:
        assert push.after_conf, f'{push.job}: a push before the conf step: {push.step}'
        assert not push.runs_with(PUBLISHED, 'true'), f'{push.job}: a push not held by the published check: {push.step}'


def test_the_versions_tag_moves_only_to_the_recipe_main_holds() -> None:
    """Every step that points the version's tag runs only where the run's recipe was found to be `main`'s still.

    A re-run of an older run would otherwise point the tag back at the older
    build, and renovate would offer that one as the newest. It runs for a
    build published already too: that is what repairs a run that failed
    before the copy, and what follows a recipe that went back.
    """
    pushes = [push for push in _pushes() if push.destination == VERSION_REF]
    assert pushes, "the census found no push of the version's tag"
    for push in pushes:
        assert push.runs_with(PUBLISHED, 'true'), f'{push.job}: a published build leaves the tag behind: {push.step}'
        behind = [value for value in push.values(CURRENT) if value != 'true' and push.runs_with(CURRENT, value)]
        assert behind == [], f'{push.job}: points the tag behind main: {push.step}'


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


def _read_by_renovate(image: str) -> list[Pin]:
    """The pins renovate's custom managers read off an image's conf."""
    return pins_off(renovate_config(), f'docker/{image}.conf')


#: A pin's hint, and the version on the line under it, up to the digest a
#: `<tag>@<digest>` value goes on with; a hint over anything else has none.
HINT = re.compile(r'^# renovate: (.+)\n(?:\w+=([^\s@]+))?', re.MULTILINE)


def _hinted(image: str) -> list[tuple[dict[str, str], str]]:
    """Each hint of an image's conf, by the fields it names, and the version under it."""
    hints = HINT.findall((DOCKER / f'{image}.conf').read_text())
    return [(dict(field.split('=', 1) for field in hint.split()), value) for hint, value in hints]


@pytest.mark.parametrize('image', _images())
def test_renovate_reads_every_hinted_pin_as_its_hint_says(image: str) -> None:
    """Every pin under a `# renovate:` hint is read once, with each field the hint names and the version whole.

    A pin no pattern reaches sits on its release without a word, and one read
    without its hint's `versioning` or `extractVersion` is offered releases
    by another scheme than the hint was written for, or none.
    """
    written: list[tuple[str, ...]] = []
    for fields, value in _hinted(image):
        named = [fields.pop(field, '') for field in ('datasource', 'depName', 'versioning', 'extractVersion')]
        assert not fields, f'the hint names {sorted(fields)}, which no case here holds renovate to'
        written.append((*named, value))
    read = [
        (pin.datasource, pin.name, pin.versioning or '', pin.extract_version or '', pin.value or '')
        for pin in _read_by_renovate(image)
    ]

    assert sorted(read) == sorted(written)


@pytest.mark.parametrize('image', _images())
def test_renovate_reads_every_digest_a_conf_pins(image: str) -> None:
    """Every digest in a conf is one renovate captures, beside the tag it belongs to.

    Renovate reads its configuration from the default branch, so a digest
    that no pattern reaches would sit unrefreshed and report nothing -- or,
    beside a version renovate does move, stay behind when the version moves,
    and a build pulls by digest, so it would build the old image under the new
    version's name.
    """
    text = (DOCKER / f'{image}.conf').read_text()
    pinned = re.findall(r'sha256:[0-9a-f]{64}', text)
    captured: list[str] = []
    for pin in _read_by_renovate(image):
        if pin.digest is not None:
            assert pin.datasource == 'docker', pin.text
            assert pin.value, pin.text
            captured.append(pin.digest)
    assert sorted(captured) == sorted(pinned)


@pytest.mark.parametrize('image', _images())
def test_a_reference_pin_names_a_versioning_its_tag_reads_under(image: str) -> None:
    """A `<tag>@<digest>` pin is one renovate reads releases off, not only digest refreshes.

    Its tag is not read cleanly under the default versioning (or shares a
    repository with unrelated tag shapes), so under the default versioning
    renovate would refresh the digest and never offer a release: the pin would
    sit on its release without a word. The hint's regex versioning is what
    reads one, and it has to find a version in the tag it sits above.
    """
    config = renovate_config()
    for pin in _read_by_renovate(image):
        if f'{pin.value}@{pin.digest}' not in pin.text:
            continue
        assert pin.value is not None
        scheme = versioning(config, pin, f'docker/{image}.conf')
        assert as_version(scheme, pin.value) is not None, f'{pin.value} is no version under {scheme}'


@pytest.mark.parametrize('image', _images())
def test_renovate_offers_a_self_built_image_by_its_versions_tag_and_no_other(image: str) -> None:
    """The tag `main` gives an image's version is a release to renovate, and a build's own tags never replace it.

    A conf moves to a new version before the pin does, so the pin's own tag
    being a release does not say that the next one is. And a pin of a build's
    own tag, or of one architecture's, would never see the version rebuilt,
    so no pin is written that way either.
    """
    conf = _run_conf(ROOT, image)
    (name, tag), (_, build) = (ref.rsplit(':', 1) for ref in (conf.version_ref, conf.ref))
    files = read_versions(ROOT / 'versions')
    pinned = [pin for key in files.names(IMAGE) if (pin := Versions(files).image[key]).repository == name]
    if not pinned:
        pytest.skip(f'versions/ pins no {name}')
    of_a_build = re.compile(rf'-[0-9a-f]{{12}}(?:-(?:{"|".join(_architectures())}))?$')
    assert [pin.tag for pin in pinned if of_a_build.search(pin.tag)] == [], f'{name} is pinned at the tag of a build'

    config = renovate_config()
    (scheme,) = {
        versioning(config, pin, rel)
        for path in sorted((ROOT / 'versions').glob('*.yaml'))
        for rel in (str(path.relative_to(ROOT)),)
        for pin in pins_off(config, rel)
        if pin.name == name
    }

    version = as_version(scheme, tag)
    assert version is not None, f'{tag} is no version under {scheme}'
    assert not version.prerelease, f'{tag} is a prerelease under {scheme}'
    for own in [build, *(f'{build}-{arch}' for arch in _architectures())]:
        read = as_version(scheme, own)
        assert read is None or read.compatibility != version.compatibility, f'{own} replaces {tag} under {scheme}'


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


def _pypi_pins(image: str) -> list[PypiPin]:
    """The `pypi` pins of the image's conf, off their hints.

    Cases are parametrized by these, so they are not read through renovate's
    managers: a manager the reading refuses would fail the module's
    collection, and every case with it. That renovate reads each as its hint
    says is `test_renovate_reads_every_hinted_pin_as_its_hint_says`.
    """
    return [PypiPin(fields['depName'], value) for fields, value in _hinted(image) if fields['datasource'] == 'pypi']


def _declared() -> dict[str, Requirement]:
    """`pyproject.toml`'s `[project] dependencies`, by canonical name."""
    pyproject = tomllib.loads((ROOT / 'pyproject.toml').read_text())
    held = [Requirement(line) for line in cast(list[str], pyproject['project']['dependencies'])]
    return {canonicalize_name(requirement.name): requirement for requirement in held}


def _python_images() -> list[str]:
    declared = _declared()
    return [
        image for image in _images() if any(canonicalize_name(pin.package) in declared for pin in _pypi_pins(image))
    ]


def _python_bounds() -> list[Json5Object]:
    """The `allowedVersions` rules that bound a `python` base: each names its Containerfiles by file."""
    return [
        rule
        for rule in renovate_config()['packageRules']
        if rule.get('matchDepNames') == [PYTHON_IMAGE] and 'allowedVersions' in rule
    ]


def _line_images() -> list[str]:
    """The package census, and every image whose Containerfile a bound on the `python` base names.

    Read by a case and never for a parametrization: every worker of the suite
    would read renovate's configuration, half a second of it, to collect.
    """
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


def test_an_image_running_this_repositorys_python_is_on_its_line() -> None:
    """The base carries the line the gate type-checks and tests at, on every architecture built."""
    for image in _line_images():
        recipe = (DOCKER / f'{image}.Containerfile').read_text()
        for arch in _architectures():
            conf = _run_conf(ROOT, image, arch=arch)
            off = _off_the_line(_bases(recipe, {**conf.args, 'TARGETARCH': arch}), _python_line())
            assert off == [], f'{image} on {arch}'


@pytest.mark.parametrize('image', _python_images())
def test_an_image_running_this_repositorys_python_installs_inside_its_ranges(image: str) -> None:
    pins = _pypi_pins(image)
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


def test_renovate_bounds_the_base_to_its_line() -> None:
    """The bound admits the base's tag and not the next line's, so renovate offers the base no move off its line.

    The tag is held to `.python-version` by the line test above, so the bound
    is held to the line through it.
    """
    for image in _line_images():
        conf = _run_conf(ROOT, image)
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


def test_the_state_client_is_on_the_servers_major() -> None:
    """The package the recipe installs and the directory it reaches are each of the server's major, on every architecture.

    Resolved the way the build resolves the recipe, with the build args the
    conf step writes for each architecture.
    """
    recipe = (DOCKER / f'{STATE_CLIENT}.Containerfile').read_text()
    instructions = '\n'.join(line for line in recipe.splitlines() if not line.lstrip().startswith('#'))
    for arch in _architectures():
        conf = _run_conf(ROOT, STATE_CLIENT, arch=arch)
        packages, directories = _majors(_substituted(instructions, conf.args))
        assert packages == {_server_major()}, f'{arch}: the client packages installed are of {packages}'
        assert directories == {_server_major()}, f'{arch}: the client directories reached are of {directories}'
