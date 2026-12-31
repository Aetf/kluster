"""`images`: which self-built images a run has work for, each one's references and build arguments, and what is published.

    python3 -I -S src/kluster/scripts/images.py select <event> [<base>]
    python3 -I -S src/kluster/scripts/images.py conf <image> [--arch <arch>]
    python3 -I -S src/kluster/scripts/images.py current <image>

Run from the root of a checkout. Each writes its results to the file
`GITHUB_OUTPUT` names, one `<name>=<value>` line each, which is how a step of
`images.yml` hands a value to the steps and jobs after it. What the
subcommands decide, and why, is framework/ci.md §4.

**`select`** writes `build` and `manifest`, each a JSON array of
`docker/*.Containerfile` basenames: the images the run builds, and the ones
whose manifest it stitches or whose version's tag it points. A pull request
(`<event>` `pull_request`) builds the images whose own files the commits from
`<base>` to `HEAD` changed, and publishes none: a fingerprinted tag is a
function of the image's own `.conf` and `.Containerfile`, so an image the
change does not touch keeps the tag it has. A pull request whose `<base>` names
no commit, or that changes the machinery (`MACHINERY`), which has to be proven
against every image, builds every image.

Every other event asks the registry about every image. `build` has each one
whose `ref` it does not serve, and `manifest` has those and each one whose
`version-ref` does not serve what `ref` does (both under `conf`, below). A push
cannot narrow by its diff: the workflow's concurrency group keeps one run
waiting and a newer push cancels it, so an image changed only by the cancelled
run would be selected by no run at all, and neither would one whose run failed
before the version's tag moved. A registry that does not answer for an image
fails the run without writing either list.

**`conf`** writes `ref`, the ghcr reference to build and publish, whose tag is
the conf's `TAG` and a fingerprint; `version-ref`, the same image at `TAG`
alone; `args-file`, the conf reduced to build arguments for `buildah
--build-arg-file`, written under `RUNNER_TEMP`; and `published`, `true` when
the registry already serves `ref` and `false` when it answers that the tag is
unknown. Any other answer from the registry fails the run without writing
`published`, because reading it as absent would push over whatever the tag
serves.

**`current`** writes `current`, `true` when `main` as the remote holds it now
has the image's files and the machinery as `HEAD` has them, and `false` when
it does not. A run builds the commit it was started for, which a run started
or re-run late can find behind `main`; every change to those files on `main`
starts a run of its own, so the image at `main`'s recipe is that run's to
name.

The conf is a shell file and is *sourced* by `bash`, because a value may be an
expression over the other keys (such as `TAG="${ETCD%%@*}"`),
which keeps a version bump the one-line edit renovate makes. `IMAGE` and
`TAG` address the registry and every other key the Containerfile, so the two
are reserved. The image and architecture are arguments, so no key of the conf
can replace them.

Everything the run does outside this process -- `git`, the `bash` that sources
a conf, `skopeo` -- goes through one `Runner`, which a caller can stand in for.
The jobs that run this have no environment of this project's, so it is run by
path under the runner's `python3 -I -S`. Run that way it puts the checkout's
`src/` on `sys.path` itself and needs nothing past the standard library and
`kluster.lib`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import NamedTuple, cast

if not __package__:
    # Run by path, as the jobs run it: the checkout's `src/` is not on the
    # path of an interpreter with no environment of this project's.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from kluster.lib import Refused

#: The directory the images' files live in, from the checkout's root.
DOCKER = 'docker'

#: The files that build every image without being what any image is built
#: from: a pull request changing one builds every image, and none of them is
#: in the fingerprint (framework/ci.md §4). A path ending in `/` is a
#: directory and everything under it.
MACHINERY = (
    '.github/workflows/images.yml',
    '.github/actions/image-conf/',
    'src/kluster/scripts/images.py',
)

#: The branch whose recipes the versions' tags follow.
MAIN = 'refs/heads/main'

#: The conf's keys that address the registry rather than the Containerfile.
RESERVED = ('IMAGE', 'TAG')

#: A key assignment on a line of a conf, as the key list is read off it.
ASSIGNMENT = re.compile(r'^[ \t\n\v\f\r]*([A-Za-z_][A-Za-z0-9_]*)=')

#: What `skopeo inspect` says when the registry does not know the tag. The
#: words are what can be relied on: the exit code for it differs by release.
UNKNOWN = 'manifest unknown'

#: The lines `bash` runs to source a conf and print the value of each key
#: named after it, each followed by a NUL. An unset key fails the run by name.
SOURCE = """set -euo pipefail
. "$1"
shift
for key; do printf '%s\\0' "${!key}"; done
"""


class Ran(NamedTuple):
    """A finished command: its exit code and what it printed on each stream."""

    returncode: int
    stdout: str
    stderr: str


#: Runs a command in the checkout and returns what it did; it never raises
#: for a non-zero exit.
Runner = Callable[[Sequence[str]], Ran]


def run(command: Sequence[str]) -> Ran:
    """`command` in the current directory, its output captured as text."""
    done = subprocess.run(command, capture_output=True, text=True, check=False)
    return Ran(done.returncode, done.stdout, done.stderr)


def _checked(runner: Runner, command: Sequence[str]) -> str:
    ran = runner(command)
    if ran.returncode != 0:
        raise Refused(f'{command[0]} exited {ran.returncode}: {ran.stderr.strip()}')
    return ran.stdout


def every_image(checkout: Path) -> list[str]:
    """Every image the checkout builds: the basename of each `docker/*.Containerfile`, sorted."""
    return sorted(path.name.removesuffix('.Containerfile') for path in (checkout / DOCKER).glob('*.Containerfile'))


def _machinery(path: str) -> bool:
    return any(path.startswith(entry) if entry.endswith('/') else path == entry for entry in MACHINERY)


def _changed(runner: Runner, before: str, after: str) -> list[str]:
    return _checked(runner, ['git', 'diff', '--name-only', '-z', before, after]).split('\0')


def _rebuilds(image: str, changed: Sequence[str]) -> bool:
    """Whether a change to the paths `changed` is one to build `image` for: its own files, or the machinery."""
    return any(_machinery(path) or path.startswith(f'{DOCKER}/{image}.') for path in changed)


def touched(checkout: Path, runner: Runner, base: str) -> list[str]:
    """The images a pull request builds: those the commits from `base` changed, or every one where `base` is no commit."""
    images = every_image(checkout)
    if not base or runner(['git', 'cat-file', '-e', f'{base}^{{commit}}']).returncode:
        return images
    changed = _changed(runner, base, 'HEAD')
    return [image for image in images if _rebuilds(image, changed)]


def current(runner: Runner, image: str) -> bool:
    """Whether `main`, fetched from the remote now, builds `image` from what `HEAD` does."""
    _ = _checked(runner, ['git', 'fetch', '--quiet', 'origin', MAIN])
    return not _rebuilds(image, _changed(runner, 'HEAD', 'FETCH_HEAD'))


@dataclass(frozen=True)
class Conf:
    """An image's reference and build arguments, as its files resolve them."""

    #: The ghcr reference to build and publish: the conf's `TAG` and the fingerprint.
    ref: str
    #: The version's reference: the same image at the conf's `TAG` alone.
    version_ref: str
    #: The build-argument file's content, one `<key>=<value>` line each.
    args: str


def keys(conf: str) -> list[str]:
    """The build-argument keys a conf assigns, reserved ones left out, sorted bytewise and once each.

    The order is part of the fingerprint, so it is the bytes' order and no
    locale's.
    """
    found = {match.group(1) for line in conf.split('\n') if (match := ASSIGNMENT.match(line))}
    return sorted(found - set(RESERVED))


def recipe(containerfile: bytes) -> bytes:
    """A Containerfile without its comment lines and blank lines, each line kept newline-terminated."""
    lines = containerfile.split(b'\n')
    if containerfile.endswith(b'\n'):
        lines.pop()
    return b''.join(line + b'\n' for line in lines if line.lstrip(b' \t\n\v\f\r')[:1] not in (b'', b'#'))


def fingerprint(containerfile: bytes, args: str) -> str:
    """Twelve hex digits of what an image is built from: its recipe and every resolved build argument.

    Both architectures' arguments are in it and neither architecture's
    unsuffixed copy is, so the two builds of one image share a reference. A
    comment edit leaves it where it was; a moved digest, version or
    instruction moves it.
    """
    return hashlib.sha256(recipe(containerfile) + b'\0' + args.encode()).hexdigest()[:12]


def resolved(runner: Runner, conf: Path, names: Sequence[str]) -> dict[str, str]:
    """The value of each of `names` once `bash` has sourced `conf`."""
    printed = _checked(runner, ['bash', '-c', SOURCE, 'bash', str(conf), *names])
    values = printed.split('\0')[: len(names)]
    return dict(zip(names, values, strict=True))


def conf(checkout: Path, runner: Runner, image: str, arch: str, owner: str) -> Conf:
    """`image`'s references under `owner`'s ghcr namespace, and its build arguments for `arch` (none for empty).

    A key ending in the architecture's name, upper-cased, reaches that
    architecture's build a second time without the suffix, after the
    fingerprint is taken: an upstream published per architecture is pinned
    once per architecture, and the Containerfile names it once.
    """
    conf_file = checkout / DOCKER / f'{image}.conf'
    built = keys(conf_file.read_text())
    values = resolved(runner, conf_file, [*RESERVED, *built])
    args = ''.join(f'{key}={values[key]}\n' for key in built)
    digest = fingerprint((checkout / DOCKER / f'{image}.Containerfile').read_bytes(), args)
    if arch:
        suffix = f'_{arch.upper()}'
        args += ''.join(f'{key.removesuffix(suffix)}={values[key]}\n' for key in built if key.endswith(suffix))
    # ghcr paths are lowercase and an owner's login need not be.
    version_ref = f'ghcr.io/{owner.lower()}/{values["IMAGE"]}:{values["TAG"]}'
    return Conf(ref=f'{version_ref}-{digest}', version_ref=version_ref, args=args)


def _is_manifest(body: str) -> bool:
    """Whether `body` is an image's manifest or index: a JSON object with the `schemaVersion` each form of them has."""
    try:
        document = cast('object', json.loads(body))
    except ValueError:
        return False
    return isinstance(document, dict) and 'schemaVersion' in document


def served(runner: Runner, ref: str) -> str | None:
    """The manifest the registry serves as `ref`, or `None` on its answer that the tag is unknown.

    Anything else raises `Refused`, a body that is no manifest included, which
    `skopeo` prints as it came: read as one, the same page at both tags of an
    image would pass for a finished publish. The caller logs in first: without a
    login the registry refuses to say that a package which is private, or not
    there yet, has no such tag.
    """
    ran = runner(['skopeo', 'inspect', '--raw', f'docker://{ref}'])
    if ran.returncode == 0:
        if not _is_manifest(ran.stdout):
            raise Refused(f'the registry answered for {ref} with what is no manifest: {ran.stdout[:200]!r}')
        return ran.stdout
    if UNKNOWN in ran.stderr.lower():
        return None
    raise Refused(f'could not tell whether {ref} is published:\n{ran.stderr.strip()}')


class Work(NamedTuple):
    """What is left to do for one image on `main`."""

    #: The registry does not serve the build's tag.
    build: bool
    #: The build's tag is to be stitched, or the version's tag to be pointed at it.
    manifest: bool


def work(checkout: Path, runner: Runner, owner: str, image: str) -> Work:
    """What the registry lacks of `image` as `checkout` has it.

    A tag's digest is its manifest's, so the version's tag is the build's
    where the registry serves one manifest as both.
    """
    refs = conf(checkout, runner, image, '', owner)
    build = served(runner, refs.ref)
    if build is None:
        return Work(build=True, manifest=True)
    return Work(build=False, manifest=served(runner, refs.version_ref) != build)


def _write_outputs(environ: Mapping[str, str], outputs: Mapping[str, str]) -> None:
    with Path(environ['GITHUB_OUTPUT']).open('a') as sink:
        _ = sink.write(''.join(f'{name}={value}\n' for name, value in outputs.items()))


def _conf(environ: Mapping[str, str], runner: Runner, image: str, arch: str) -> None:
    checkout = Path.cwd()
    found = conf(checkout, runner, image, arch, environ['GITHUB_REPOSITORY_OWNER'])
    args_file = Path(environ['RUNNER_TEMP']) / f'{image}.build-args'
    _ = args_file.write_text(found.args)
    _write_outputs(environ, {'ref': found.ref, 'version-ref': found.version_ref, 'args-file': str(args_file)})
    print(f'Checking whether {found.ref} is already published...', flush=True)
    if served(runner, found.ref) is not None:
        print(f'{found.ref} is already published; a push run leaves it alone.', flush=True)
        _write_outputs(environ, {'published': 'true'})
    else:
        print(f'{found.ref} is not published yet.', flush=True)
        _write_outputs(environ, {'published': 'false'})


def _select(environ: Mapping[str, str], runner: Runner, event: str, base: str) -> None:
    checkout = Path.cwd()
    if event == 'pull_request':
        build, manifest = touched(checkout, runner, base), list[str]()
    else:
        images, owner = every_image(checkout), environ['GITHUB_REPOSITORY_OWNER']
        print(f'Asking the registry for the tags of {len(images)} images...', flush=True)
        with ThreadPoolExecutor() as pool:
            found = dict(zip(images, pool.map(partial(work, checkout, runner, owner), images), strict=True))
        build = [image for image, left in found.items() if left.build]
        manifest = [image for image, left in found.items() if left.manifest]
    print(f'to build: {", ".join(build) or "no image"}', flush=True)
    print(f'to stitch or point: {", ".join(manifest) or "no image"}', flush=True)
    lists = {'build': build, 'manifest': manifest}
    _write_outputs(environ, {name: json.dumps(listed, separators=(',', ':')) for name, listed in lists.items()})


def _current(environ: Mapping[str, str], runner: Runner, image: str) -> None:
    print(f'Fetching main to compare its {image} recipe with this run...', flush=True)
    if current(runner, image):
        print(f'main builds {image} from what this run does.', flush=True)
        _write_outputs(environ, {'current': 'true'})
    else:
        print(
            f'main has changed what {image} is built from since this commit; its own run names the build.', flush=True
        )
        _write_outputs(environ, {'current': 'false'})


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog='images', description=__doc__.splitlines()[0] if __doc__ else None)
    commands = parser.add_subparsers(dest='command', required=True)
    selecting = commands.add_parser('select', help='write the images this run builds, and those it publishes')
    _ = selecting.add_argument('event', help='the event the run is for, as `github.event_name` names it')
    _ = selecting.add_argument(
        'base', nargs='?', default='', help="the commit a pull request's change is diffed against"
    )
    resolving = commands.add_parser(
        'conf', help="write an image's references and build arguments, and whether it is published"
    )
    _ = resolving.add_argument('image', help='the docker/<image>.conf basename')
    _ = resolving.add_argument(
        '--arch', default='', help='the architecture being built; empty for a job that builds nothing'
    )
    comparing = commands.add_parser('current', help='write whether main still builds the image from what HEAD does')
    _ = comparing.add_argument('image', help='the docker/<image>.conf basename')
    return parser


def main(argv: list[str] | None = None, runner: Runner = run, environ: Mapping[str, str] = os.environ) -> int:
    arguments = build_parser().parse_args(argv)
    try:
        match cast('str', arguments.command):
            case 'select':
                _select(environ, runner, cast('str', arguments.event), cast('str', arguments.base))
            case 'current':
                _current(environ, runner, cast('str', arguments.image))
            case _:
                _conf(environ, runner, cast('str', arguments.image), cast('str', arguments.arch))
    except Refused as refused:
        print(f'::error::{refused}', file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
