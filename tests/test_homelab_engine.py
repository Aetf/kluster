"""The homelab worker's rebuild (operations.md §3.2), run by the pinned `pulumi` itself.

What decides a rebuild is the program's own: the guard on the disk's delete
(`components.homelab.rebuild`'s `SourceGuard`) and the image it guards
(`providers.talos_factory`'s `FactoryImage`). So each case runs the CLI
`mise.toml` pins over a `file://` backend and a `PULUMI_HOME` of the case's
own, against a program (`PROGRAM`) that declares the worker's image, its disk,
and the seed and domain that hang off the disk, with the options
`components.homelab` gives them. The state they start from is made once
(`applied`), and each case runs over a copy of it.

The image is the real `FactoryImage`, fetching from a server of the module's
own into a cache under the case's project, at a path relative to it, so a copy
of the project has a cache of its own; the server appends
`fetch image` to the running case's log when it is asked for the artifact. The disk is a
stand-in that opens its `source` at its create and nowhere before, as the
pinned libvirt provider does: its volume schema gives `source` no validation
and the resource no `CustomizeDiff`, and its create opens the file to probe
for a QCOW2 header before it asks libvirt for the volume
(terraform-provider-libvirt v0.8.1, which `pulumi-libvirt` 0.5.4 bridges,
`libvirt/resource_libvirt_volume.go` and `libvirt/volume_image.go`). Like the
worker's disk, it is protected, deleted before it is replaced and ignores
changes to `source`, and it carries the worker's disk's guard: its `source`
and its `before_delete` hook come from the real `SourceGuard`, as they do in
`HomelabHost`, except in a run with `PROBE_UNGUARDED` set, which binds no hook.

Every provider method appends a line to a log, so the log is the order the
engine ran them in. The project around the program is `scratch_projects`',
and every command leads a POSIX session of its own that ends with it
(`process_sessions`), so a `pulumi` stopped at its bound takes its plugins
with it.
"""

from __future__ import annotations

import json
import lzma
import re
import shutil
import subprocess as sp
import threading
from collections.abc import Generator
from dataclasses import dataclass
from http import server as http_server
from pathlib import Path
from typing import Any, cast

import process_sessions
import pytest
from scratch_projects import ScratchProject, copied, scratch_project

import kluster

#: How long one case may take: its project's set-up and every command it runs
#: against the engine. On 24 cores at a load average of about 16, under the
#: suite's four workers, the slowest case took 4 s, its module's state
#: included. Twice `COMMAND_TIMEOUT`, so a stalled command fails naming itself before this
#: fires; a stop-loss, which nothing asserts on.
CASE_TIMEOUT = 240

#: How long one `pulumi` command may take before the case fails naming it: a
#: stop-loss, several times the slowest whole case measured under load, and
#: below the case bound.
COMMAND_TIMEOUT = 120

pytestmark = [
    pytest.mark.skipif(
        shutil.which('pulumi') is None or shutil.which('uv') is None,
        reason='the pinned pulumi CLI or uv is not on PATH',
    ),
    pytest.mark.timeout(CASE_TIMEOUT),
]

STACK = 'probe'


@dataclass
class Engine:
    """One scratch project and its backend, and the commands a case runs against it."""

    project: Path
    env: dict[str, str]
    log_file: Path

    def pulumi(self, *args: str) -> sp.CompletedProcess[str]:
        return process_sessions.run(
            ['pulumi', '--non-interactive', *args], cwd=self.project, env=self.env, text=True, timeout=COMMAND_TIMEOUT
        )

    def up(self, *args: str) -> sp.CompletedProcess[str]:
        return self.pulumi('up', '--yes', '--skip-preview', *args)

    def urn(self, name: str) -> str:
        return str(self.resources()[name]['urn'])

    def log(self) -> list[str]:
        """What ran since the last read, in order, and nothing before it."""
        lines = self.log_file.read_text().splitlines() if self.log_file.exists() else []
        self.log_file.unlink(missing_ok=True)
        return lines

    def resources(self) -> dict[str, dict[str, Any]]:
        exported = self.pulumi('stack', 'export')
        assert exported.returncode == 0, exported.stderr
        deployment = cast('dict[str, Any]', json.loads(exported.stdout))['deployment']
        found = cast('list[dict[str, Any]]', deployment.get('resources') or [])
        return {str(resource['urn']).rsplit('::', 1)[1]: resource for resource in found}


def _ran(result: sp.CompletedProcess[str]) -> str:
    return result.stdout + result.stderr


PROGRAM = """\
import os
import pathlib
import uuid

import pulumi
from pulumi.dynamic import CreateResult, DiffResult, Resource, ResourceProvider

from kluster.components.homelab.rebuild import SourceGuard
from kluster.providers import talos_factory

def log(line):
    # Read as it runs: state carries the provider, and with it the values it was made with.
    with open(os.environ['PROBE_LOG'], 'a') as handle:
        handle.write(line + '\\n')


class Disk(ResourceProvider):
    \"\"\"A volume created from a file, which it opens at its create and nowhere before.\"\"\"

    def create(self, props):
        content = pathlib.Path(props['source']).read_bytes()
        log(f'create disk from {content.decode()}')
        return CreateResult(id_='disk', outs=dict(props))

    def diff(self, _id, olds, news):
        return DiffResult(changes=False)

    def delete(self, _id, _props):
        log('delete disk')


class Replaced(ResourceProvider):
    \"\"\"A resource every input of which replaces it, as every field of a libvirt volume does.\"\"\"

    def __init__(self, kind, key):
        self.kind = kind
        self.key = key

    def create(self, props):
        log(f'create {self.kind} {self.key}={props[self.key]}')
        return CreateResult(id_=f'{self.kind}-{uuid.uuid4().hex[:8]}', outs=dict(props))

    def diff(self, _id, olds, news):
        replaces = [self.key] if olds.get(self.key) != news.get(self.key) else []
        return DiffResult(changes=bool(replaces), replaces=replaces)

    def delete(self, id_, _props):
        log(f'delete {self.kind}')


class Stand(Resource):
    def __init__(self, name, provider, props, opts):
        super().__init__(provider, name, props, opts)


image = talos_factory.FactoryImage('image', url=os.environ['PROBE_URL'], path=os.environ['PROBE_IMAGE'])
guard = SourceGuard()
disk = Stand(
    'disk',
    Disk(),
    {'source': guard.source(image.path)},
    pulumi.ResourceOptions(
        protect=True,
        ignore_changes=['source'],
        delete_before_replace=True,
        hooks=None if os.environ.get('PROBE_UNGUARDED') else guard.hooks('disk-source'),
    ),
)
seed = Stand(
    'seed',
    Replaced('seed', 'source'),
    {'source': 'r1'},
    pulumi.ResourceOptions(ignore_changes=['source'], replace_with=[disk], delete_before_replace=True),
)
Stand(
    'domain',
    Replaced('domain', 'disks'),
    {'disks': pulumi.Output.all(disk.id, seed.id).apply(lambda ids: ','.join(ids))},
    pulumi.ResourceOptions(delete_before_replace=True),
)
"""

#: What the case's factory serves, compressed as the Image Factory serves
#: `nocloud`, and what the disk is created from once it is decompressed.
ARTIFACT = b'talos'


class Factory:
    """An Image Factory on the loopback: it serves the artifact, and logs every request where `log_file` says."""

    log_file: Path

    def __init__(self) -> None:
        compressed = lzma.compress(ARTIFACT)
        factory = self

        class Serving(http_server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                with factory.log_file.open('a') as handle:
                    _ = handle.write('fetch image\n')
                self.send_response(200)
                self.send_header('Content-Length', str(len(compressed)))
                self.end_headers()
                _ = self.wfile.write(compressed)

            def log_message(self, format: str, *args: object) -> None:  # noqa: A002 -- the base class's own name
                pass

        # The standard library's server on its own thread, the way its own
        # documentation runs one beside a client.
        self.server = http_server.ThreadingHTTPServer(('127.0.0.1', 0), Serving)
        self.serving = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.serving.start()

    @property
    def url(self) -> str:
        return f'http://127.0.0.1:{self.server.server_port}/nocloud-amd64.raw.xz'

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.serving.join()


@pytest.fixture(scope='module')
def factory() -> Generator[Factory]:
    serving = Factory()
    try:
        yield serving
    finally:
        serving.stop()


#: The file the image caches the artifact in, in the project.
CACHED = 'cache/talos.raw'


def _engine(scratch: ScratchProject, factory: Factory) -> Engine:
    factory.log_file = scratch.directory.parent / 'engine.log'
    return Engine(
        project=scratch.directory,
        env=scratch.env
        | {
            'PULUMI_STACK': STACK,
            'PROBE_LOG': str(factory.log_file),
            'PROBE_URL': factory.url,
            'PROBE_IMAGE': CACHED,
            # The factory is on the loopback, and a proxy the test run's
            # environment names would not reach it. Both spellings, since
            # `requests` reads the lowercase one first.
            'no_proxy': '127.0.0.1',
            'NO_PROXY': '127.0.0.1',
        },
        log_file=factory.log_file,
    )


@pytest.fixture(scope='module')
def applied(tmp_path_factory: pytest.TempPathFactory, factory: Factory) -> ScratchProject:
    """The worker's image, disk, seed and domain, the disk created before its guard and guarded by a plain `up` since.

    A delete runs the hooks state recorded with the resource, so a disk whose
    state names none is deleted without the guard, whatever the run deleting
    it registers. Any plain `up` records the program's binding, which is what
    puts the guard in force on a disk created before it
    (`components.homelab.rebuild`), and so on every case's here.
    """
    root = tmp_path_factory.mktemp('applied')
    scratch = scratch_project(root, PROGRAM)
    # The test run's packages reach the program through the paths of its
    # site directories, and an editable install's own `.pth` there is not
    # read through a path, so the provider's tree is named for the program.
    (site_packages,) = (root / 'venv').glob('lib/python*/site-packages')
    _ = (site_packages / 'kluster.pth').write_text(f'{Path(kluster.__file__).parent.parent}\n')
    engine = _engine(scratch, factory)
    # The backend in hand is the module's own, and holds nothing yet
    # (framework/testing.md §5.1).
    listed = engine.pulumi('stack', 'ls', '--all', '--json')
    assert listed.returncode == 0, listed.stderr
    assert json.loads(listed.stdout) == []
    initialized = engine.pulumi('stack', 'init', STACK)
    assert initialized.returncode == 0, initialized.stderr

    engine.env['PROBE_UNGUARDED'] = '1'
    first = engine.up()
    assert first.returncode == 0, _ran(first)
    created = _ids_elided(engine.log())
    # The seed waits on nothing, so where it falls among the rest is the
    # engine's to choose.
    assert sorted(created) == sorted([*CREATED, 'create seed source=r1'])
    assert [line for line in created if line.split()[1] != 'seed'] == CREATED
    assert not engine.resources()['disk'].get('resourceHooks')

    del engine.env['PROBE_UNGUARDED']
    recorded = engine.up()
    assert recorded.returncode == 0, _ran(recorded)
    assert engine.log() == []
    return scratch


@pytest.fixture
def engine(tmp_path: Path, applied: ScratchProject, factory: Factory) -> Engine:
    """The case's own copy of `applied`, with the log empty."""
    return _engine(copied(applied, tmp_path), factory)


#: What the first `up` runs, besides the seed's create: the image fetches, the
#: disk is created from what it fetched, and the domain attaches both volumes.
CREATED = ['fetch image', f'create disk from {ARTIFACT.decode()}', 'create domain disks=disk,seed-<id>']


def _ids_elided(log: list[str]) -> list[str]:
    return [re.sub(r'seed-[0-9a-f]{8}', 'seed-<id>', line) for line in log]


def _unprotected(engine: Engine) -> str:
    """The disk's URN, once its state's protection is lifted, as the rebuild's first command lifts it."""
    disk = engine.urn('disk')
    unprotected = engine.pulumi('state', 'unprotect', '--yes', disk)
    assert unprotected.returncode == 0, _ran(unprotected)
    return disk


def test_a_rebuild_naming_the_disk_alone_is_refused_with_no_image_and_keeps_the_disk(engine: Engine) -> None:
    """The guard on the disk's delete (`components.homelab.rebuild`, operations.md §3.2).

    The image's resource has nothing to do in a run that replaces only the
    disk, so nothing brings back a cached file that is gone, and the disk's
    create would be the first thing to open it: after the delete. The disk's
    `before_delete` hook refuses instead, once the seed and the domain, which
    depend on the disk, are deleted, and its refusal names the run that
    replaces the image too. A plain `up` then creates those two again on the
    kept disk.
    """
    (engine.project / CACHED).unlink()
    disk = _unprotected(engine)

    refused = engine.up('--replace', disk)

    assert refused.returncode != 0
    assert "--replace '<image URN>'" in _ran(refused)
    assert f"--replace '{disk}'" in _ran(refused)
    assert sorted(engine.log()) == ['delete domain', 'delete seed']
    assert not engine.resources()['disk'].get('pendingReplacement')

    restored = engine.up()

    assert restored.returncode == 0, _ran(restored)
    assert _ids_elided(engine.log()) == ['create seed source=r1', 'create domain disks=disk,seed-<id>']
    # The program's `protect` protects the kept disk again.
    assert engine.resources()['disk'].get('protect') is True


def test_a_rebuild_naming_the_image_too_has_the_image_in_place_before_it_deletes_the_disk(engine: Engine) -> None:
    """The rebuild's `up`, replacing the image and the disk (operations.md §3.2).

    The image's replacement is created before the disk's delete-first
    replacement begins: it fetches the artifact the cache has lost, so the
    disk's guard finds the file and lets the delete run. The image's original
    is deleted last, and finds the replacement's write at the path, so the
    file stands. Where the cache still holds the artifact, the replacement
    reuses it, by the provider's own code (`tests/test_image.py`).
    """
    cached = engine.project / CACHED
    cached.unlink()
    disk = _unprotected(engine)

    result = engine.up('--replace', engine.urn('image'), '--replace', disk)

    assert result.returncode == 0, _ran(result)
    log = _ids_elided(engine.log())
    on_the_disk = [line for line in log if line.split()[1] in {'image', 'disk'}]
    assert on_the_disk == ['fetch image', 'delete disk', f'create disk from {ARTIFACT.decode()}']
    # The disk goes after its dependents and before anything is created again.
    assert log.index('delete disk') > max(log.index('delete seed'), log.index('delete domain'))
    assert cached.read_bytes() == ARTIFACT


def test_a_disk_replaced_after_its_image_moved_is_guarded_on_the_path_this_run_declares(engine: Engine) -> None:
    """The guard reads the path this run declares, not the one the disk was created from (`components.homelab.rebuild`).

    A new Talos release moves the image's path: a plain `up` replaces the
    image, which fetches the new file, and plans nothing on the disk, whose
    state keeps the old `source`, where no file is left.
    """
    # As the replaced image's own delete leaves it on the machine that wrote
    # the file. In a copy it leaves the file, which is not the one the image
    # recorded (`scratch_projects.copied`), and a file at the old path would
    # have the guard pass whichever path it read.
    (engine.project / CACHED).unlink()
    engine.env['PROBE_IMAGE'] = 'cache/next.raw'
    moved = engine.up()
    assert moved.returncode == 0, _ran(moved)
    assert engine.log() == ['fetch image']
    disk = _unprotected(engine)

    result = engine.up('--replace', disk)

    assert result.returncode == 0, _ran(result)
    assert f'create disk from {ARTIFACT.decode()}' in engine.log()
