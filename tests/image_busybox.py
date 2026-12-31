"""The busybox a pinned image carries, read out of the image by its digest and laid out to run on the host.

The monitoring stack's backup and restore scripts run in the curl and
`vmrestore` images, whose `/bin/sh` and every tool the scripts call are the
busybox each carries. The suite runs each script under the bytes of the image
its container runs: `extracted` reads `/bin/busybox` out of the image a pin
names, so a move of the pin moves the suite's shell with it.

The binary is dynamically linked. Its interpreter, the ELF program header's
`PT_INTERP`, is the one other file it needs: Alpine builds busybox against
musl, whose dynamic loader is also its C library, the `libc.musl-*` the binary
names as its one `NEEDED` entry. The host has no file at that path, so the
loader is read out beside the binary, and `applets` lays out each applet,
`busybox` among them, as a script whose interpreter line runs the image's
loader on the image's binary. The kernel hands the script's path on as the
next argument, and busybox, run as `busybox <path> <args>`, runs the applet
the path's last component names, the form busybox keeps for `#!/bin/busybox`
wrappers. A busybox with no interpreter takes the same line with the loader
left out. Both files are the image's bytes, unchanged. What a process sees of
itself differs from the pod in two files no script reads: `/proc/<pid>/exe`
is the loader, and `/proc/<pid>/cmdline` carries the loader's and the
binary's paths ahead of the applet's.

**Any other file of an image** is read out by `copied`: the history store's
own binary, which `tests/test_perf.py` runs as the store it imports into, so
that store is the one the pin deploys.

**The files a suite runs are its image's, by how they are read**, so no case
compares the two:

-   The image is the pin's, pulled by its digest as `pinned_image` has it, and
    the files are kept under that digest (`cached`), with the path beside it
    for `copied`. One image's file is never found under another's key.
-   A file is copied out whole, under the name of the path asked for, or the
    reading fails. `podman cp` copies a tar archive, whose header states the
    file's length, so a copy that ends early is an error, where a file read off
    a container's standard output ends early as it ends whole. A key's
    directory takes its name once every file is in it.
-   A suite reads the pin it names. One that looks the pin up by a declared
    container's `image` (`pins_of`), or by the history store's
    (`history_store_pin`), follows the declaration to another pin. One
    that names its pin itself does not: its script goes on running under the
    files of the pin it names.

The files are copied out of a container of the image created and never
started, with `--rm` and the module's label as every container a case creates
has, and named for the teardown that removes it, armed before the `podman
create` (framework/testing.md §1.2). The reading runs where podman is on
`PATH`, as `pinned_image` has it.

They are kept under pytest's cache directory, so the pull and the read
happen once for a pin, and a worker that finds another reading waits for
it. A run with that cache turned off, as
framework/testing.md §6's mutation runs are, reads into a temporary
directory of its own instead.
"""

from __future__ import annotations

import fcntl
import hashlib
import shutil
import struct
import uuid
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from pathlib import Path, PurePosixPath

import process_sessions
import pytest
from mock_monitor import Recorder
from pinned_image import COMMAND_TIMEOUT, ask_for, pulled, require_podman

# Reached through this module by the suites that read a pinned image's busybox.
from pinned_image import pinned as pinned
from pinned_image import source as source

from kluster.components.monitoring.operator_objects import type_token
from kluster.lib.versions import ImagePin

#: Where an Alpine image keeps its busybox, which `/bin/sh` and every applet link to.
BINARY = '/bin/busybox'

#: The directory of `applets`' layout that holds the image's own files, apart
#: from the applets on `PATH`.
IMAGE = 'image'

#: The label a container created here carries, and so the census of what a run
#: has left: `podman ps --all --filter label=kluster-test=image_busybox`.
LABEL = f'kluster-test={Path(__file__).stem}'

#: Why a case that reads an image's files needs podman.
WHY = 'the files a case runs are read out of a pinned image with it'

#: The longest interpreter line the kernel reads, `#!` and the newline
#: included (`BINPRM_BUF_SIZE`); a longer one fails the `exec`.
INTERPRETER_LINE_LIMIT = 256

#: The ELF program header type naming the interpreter.
_PT_INTERP = 3


def interpreter(binary: bytes) -> str | None:
    """The path a 64-bit little-endian ELF executable names as its interpreter, `None` where it names none."""
    if binary[:6] != b'\x7fELF\x02\x01':
        raise ValueError('not a 64-bit little-endian ELF file')
    (table,) = struct.unpack_from('<Q', binary, 0x20)
    size, count = struct.unpack_from('<HH', binary, 0x36)
    for header in range(table, table + size * count, size):
        (kind,) = struct.unpack_from('<I', binary, header)
        if kind == _PT_INTERP:
            offset, _, _, length = struct.unpack_from('<QQQQ', binary, header + 8)
            return binary[offset : offset + length].rstrip(b'\0').decode()
    return None


def pins_of(config: Mapping[str, object]) -> dict[str, str]:
    """The name of the pin each image reference `config` configures an installation with comes from, by the reference.

    A suite's installation is configured with references of its own, which no
    registry serves, so the name is what a declared container's `image` and the
    pin its files are read from (`pinned`) have in common. Two pins at one
    reference are refused, since the reference then names neither.
    """
    prefix = 'versions:image-'
    images = {
        key.removeprefix(prefix): value
        for key, value in config.items()
        if key.startswith(prefix) and isinstance(value, str)
    }
    names: dict[str, str] = {}
    for name, reference in images.items():
        first = names.setdefault(reference, name)
        assert first == name, f'the image pins {first} and {name} are both configured as {reference}'
    return names


def history_store_pin(monitor: Recorder, config: Mapping[str, object]) -> ImagePin:
    """The pin of the image the history store a run declared names, the run's installation configured with `config`.

    Its operator takes the image as two fields, the repository, and the tag
    with the digest after it.
    """
    (store,) = monitor.of_type(type_token('VMSingle'))
    image = store.inputs['spec']['image']
    return pinned(pins_of(config)[f'{image["repository"]}:{image["tag"]}'])


def _podman(*args: str) -> None:
    done = process_sessions.run(['podman', *args], timeout=COMMAND_TIMEOUT)
    if done.returncode != 0:
        raise AssertionError(f'podman {" ".join(args[:2])} failed: {done.stderr.decode().strip()}')


@contextmanager
def _created(image: ImagePin) -> Generator[Callable[[str, Path], Path]]:
    """A container of `image`, created and never started: the function that copies a file of it into a directory and returns the copy."""
    name = f'kluster-test-copied-{uuid.uuid4().hex[:12]}'

    def copy(path: str, into: Path) -> Path:
        # The destination is named: into a directory, `podman cp` names the
        # copy of a symbolic link after the link's target.
        found = into / PurePosixPath(path).name
        _podman('cp', f'{name}:{path}', str(found))
        return found

    with process_sessions.removing(name, timeout=COMMAND_TIMEOUT):
        _podman('create', '--rm', '--label', LABEL, process_sessions.LOG_TO_FILE, '--name', name, pulled(image))
        yield copy


def cache_directory(config: pytest.Config, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Where `extracted` keeps the files: pytest's cache directory, or the run's temporary one where that is turned off."""
    if config.pluginmanager.has_plugin('cacheprovider'):
        return config.cache.mkdir('image-files')
    return tmp_path_factory.mktemp('image-files')


def cached(cache: Path, key: str, fill: Callable[[Path], None]) -> Path:
    """The directory `key` under `cache`, which `fill` fills on the first call for the key.

    A worker that finds another filling it waits for it. A partial fill never
    takes the key's name: `fill` writes into a directory of the caller's own,
    which is renamed into place whole.
    """
    done = cache / key
    with (cache / f'{key}.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not done.is_dir():
            partial = cache / f'{key}.{uuid.uuid4().hex[:12]}'
            partial.mkdir()
            try:
                fill(partial)
                partial.rename(done)
            finally:
                shutil.rmtree(partial, ignore_errors=True)
    return done


def extracted(image: ImagePin, cache: Path) -> Path:
    """The directory under `cache` holding `image`'s busybox and its interpreter, read on the first call for the digest."""
    require_podman(WHY)
    ask_for(image)

    def fill(into: Path) -> None:
        with _created(image) as copy:
            loader = interpreter(copy(BINARY, into).read_bytes())
            if loader is not None:
                _ = copy(loader, into)

    return cached(cache, image.digest.removeprefix('sha256:'), fill)


def copied(image: ImagePin, path: str, cache: Path) -> Path:
    """The file `path` of `image`, read out under `cache` on the first call for the digest and the path.

    Its key is the digest and the path, so it never shares a directory with
    `extracted`'s, or with another path's.
    """
    require_podman(WHY)
    ask_for(image)
    key = f'{image.digest.removeprefix("sha256:")}-{hashlib.sha256(path.encode()).hexdigest()[:12]}'

    def fill(into: Path) -> None:
        with _created(image) as copy:
            _ = copy(path, into)

    return cached(cache, key, fill) / PurePosixPath(path).name


def applets(files: Path, into: Path) -> Path:
    """`into`, holding a script for each applet the busybox in `files` lists, and the busybox and its interpreter under `IMAGE`."""
    image = into / IMAGE
    image.mkdir()
    binary = image / PurePosixPath(BINARY).name
    launch = [binary]
    loader = interpreter((files / binary.name).read_bytes())
    if loader is not None:
        launch.insert(0, image / PurePosixPath(loader).name)
    for path in launch:
        _ = shutil.copyfile(files / path.name, path)
        path.chmod(0o755)
    line = f'#!{" ".join(map(str, launch))}\n'
    assert not any(any(it.isspace() for it in str(path)) for path in launch), f'the kernel splits {line!r} at a space'
    assert len(line) <= INTERPRETER_LINE_LIMIT, f'the kernel refuses the {len(line)}-byte interpreter line {line!r}'
    listed = process_sessions.run([*map(str, launch), '--list'], text=True, timeout=COMMAND_TIMEOUT, check=True)
    for applet in {*listed.stdout.split(), binary.name}:
        script = into / applet
        _ = script.write_text(line)
        script.chmod(0o755)
    return into
