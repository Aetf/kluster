"""What the dispatches' directories are held to: the release age of an install there, and their end (dispatch.md §1.2).

Which settings an install from a directory reads is `uv`'s to say, so the
case of the age installs with the pinned `uv`, from an index of its own.

The rest are of the end of a directory that holds what another user wrote.
Whose files a container leaves, and what the root of another container may
remove, are rootless podman's mapping of users, which nothing here declares.
So the first of them runs real containers: one leaves the files as a user
other than its root, as PostgreSQL's image does, and `products.Products.remove`
starts its own. The cases of a removal that fails need no such files.
"""

from __future__ import annotations

import errno
import functools
import json
import shutil
import sys
import threading
import uuid
import zipfile
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from http import server as http_server
from pathlib import Path

import process_sessions
import pytest
from pinned_image import APPLIANCE_RCLONE, COMMAND_TIMEOUT, CONTAINER_TIMEOUT, PULL_TIMEOUT, pulled, require_podman

from kluster.scripts.dispatch import products

pytestmark = pytest.mark.images(APPLIANCE_RCLONE)

#: The label a container started here carries (framework/testing.md §1.2).
LABEL = f'kluster-test={Path(__file__).stem}'
#: A user of a container that is not its root: PostgreSQL's in its own image.
USER = '999:999'
WORKSPACE = 'b-foreign'
#: The releases the case's index serves of its one package, `probe`, by how long ago each was uploaded.
AGED, YOUNG = '1.0', '2.0'
UPLOADED = {AGED: timedelta(days=30), YOUNG: timedelta(hours=1)}
#: How long one `uv` over a local index is given: a stop-loss, below the case's own bound.
UV_TIMEOUT = 20


@contextmanager
def _index(directory: Path) -> Generator[str]:
    """A package index on `127.0.0.1` serving `UPLOADED`, at the URL it yields."""
    files: list[dict[str, object]] = []
    (directory / 'probe').mkdir(parents=True)
    for version, age in UPLOADED.items():
        wheel, info = f'probe-{version}-py3-none-any.whl', f'probe-{version}.dist-info'
        with zipfile.ZipFile(directory / wheel, 'w') as archive:
            archive.writestr(f'{info}/METADATA', f'Metadata-Version: 2.1\nName: probe\nVersion: {version}\n')
            archive.writestr(f'{info}/WHEEL', 'Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n')
            archive.writestr(f'{info}/RECORD', '')
        now = datetime.now(UTC)  # noqa: TID251 -- the date: `uv` reads the real one for a release's age
        uploaded = (now - age).strftime('%Y-%m-%dT%H:%M:%SZ')
        files.append({'filename': wheel, 'url': f'/{wheel}', 'hashes': {}, 'upload-time': uploaded})
    simple = {'meta': {'api-version': '1.1'}, 'name': 'probe', 'versions': list(UPLOADED), 'files': files}
    _ = (directory / 'probe' / 'index.html').write_text(json.dumps(simple))

    class Serving(http_server.SimpleHTTPRequestHandler):
        # The directory's index is JSON by the simple API's own type, which carries the upload time.
        extensions_map = {'.html': 'application/vnd.pypi.simple.v1+json', '.whl': 'application/zip'}  # noqa: RUF012 -- the base class's own

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002 -- the base class's own name
            pass

    server = http_server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(Serving, directory=str(directory)))
    serving = threading.Thread(target=server.serve_forever, daemon=True)
    serving.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}/'
    finally:
        server.shutdown()
        server.server_close()
        serving.join()


def _installed(directory: Path, index: str, cache: Path, *flags: str) -> str:
    """The release of `probe` that `uv pip install`, given `flags`, takes from `index` when run in `directory`."""
    directory.mkdir(parents=True)
    _ = process_sessions.run(
        [
            *('uv', 'pip', 'install', '--python', sys.executable, '--target', 'installed'),
            *('--cache-dir', str(cache), '--default-index', index, *flags, 'probe'),
        ],
        cwd=directory,
        timeout=UV_TIMEOUT,
        check=True,
    )
    (info,) = (directory / 'installed').glob('probe-*.dist-info')
    return info.name.removeprefix('probe-').removesuffix('.dist-info')


@pytest.mark.skipif(shutil.which('uv') is None, reason='the pinned uv is not on PATH')
def test_an_install_from_a_dispatchs_directory_takes_no_release_younger_than_the_projects_bound(
    tmp_path: Path,
) -> None:
    """Whatever depth below the root it runs at; the same install takes the young release where `uv` reads no settings."""
    checkout, root = tmp_path / 'checkout', tmp_path / 'dispatch'
    checkout.mkdir()
    _ = (checkout / 'pyproject.toml').write_text('[tool.uv]\nexclude-newer = "7 days"\n')
    built = products.Products(root)

    built.hold_release_age(checkout)

    with _index(tmp_path / 'index') as index:
        assert _installed(built.of('b-probe') / 'nested', index, tmp_path / 'cache') == AGED
        assert _installed(built.of('b-unheld'), index, tmp_path / 'cache', '--no-config') == YOUNG


def _in_container(image: str, user: str, mounted: Path, script: str) -> None:
    """Run `script` as `user` in a container of `image` that has `mounted` at `/mounted`."""
    name = f'kluster-test-products-{uuid.uuid4().hex[:12]}'
    with process_sessions.removing(name, timeout=COMMAND_TIMEOUT):
        _ = process_sessions.run(
            [
                *('podman', 'run', '--rm', '--timeout', str(CONTAINER_TIMEOUT), '--label', LABEL),
                *(process_sessions.LOG_TO_FILE, '--name', name, '--network', 'none', '--user', user),
                *('--volume', f'{mounted}:/mounted', '--entrypoint', 'sh', image, '-c', script),
            ],
            timeout=COMMAND_TIMEOUT,
            check=True,
        )


@contextmanager
def _foreign(directory: Path, image: str) -> Generator[Path]:
    """A directory in `directory` that only `USER` of a container can open, with a file in it, gone with the block.

    Left behind by a failed case, it would stop `pytest` from removing the
    run's `--basetemp`, and so the next run that names the same one.
    """
    directory.chmod(0o777)
    try:
        _in_container(image, USER, directory, 'mkdir -m 700 /mounted/data && touch /mounted/data/held')
        yield directory / 'data'
    finally:
        _in_container(image, '0:0', directory.parent, f'rm -rf /mounted/{directory.name}/data')


# The pull, the two containers the case starts and their removals, and the one the removal starts.
@pytest.mark.timeout(PULL_TIMEOUT + 5 * COMMAND_TIMEOUT)
def test_a_directory_holding_another_users_files_is_removed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """With no podman to reach, the removal leaves the files and gives the command; with it, they go, and nothing beside them."""
    require_podman('the files a container of another user leaves are made with it')
    built = products.Products(tmp_path, pulled(APPLIANCE_RCLONE))
    directory, beside = built.of(WORKSPACE), built.of('b-live')
    for made in (directory, beside):
        made.mkdir()

    with _foreign(directory, built.image) as left:
        with monkeypatch.context() as without, pytest.raises(products.NotRemoved) as refused:
            without.setenv('PATH', str(beside))
            built.remove(WORKSPACE)
        assert built.by_hand(directory) in str(refused.value)
        assert left.is_dir()

        built.remove(WORKSPACE)

        assert list(tmp_path.iterdir()) == [beside]


@contextmanager
def _refusing(root: Path) -> Generator[None]:
    """`root` without the permission to remove an entry of it, for the block."""
    root.chmod(0o555)
    try:
        yield
    finally:
        root.chmod(0o755)


def test_a_container_that_leaves_an_entry_has_failed_whatever_it_exits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Busybox's `find` names the entry it could not delete and exits 0, which the stand-in podman does."""
    tools, root = tmp_path / 'bin', tmp_path / 'dispatch'
    built = products.Products(root)
    for made in (tools, built.of(WORKSPACE)):
        made.mkdir(parents=True)
    podman = tools / 'podman'
    _ = podman.write_text('#!/bin/sh\necho "find: /dispatch/data: Directory not empty" >&2\n')
    podman.chmod(0o755)
    monkeypatch.setenv('PATH', str(tools))

    with _refusing(root), pytest.raises(products.NotRemoved, match='find: /dispatch/data: Directory not empty'):
        built.remove(WORKSPACE)


def test_a_link_in_the_directorys_place_is_never_handed_to_podman(tmp_path: Path) -> None:
    """Neither by the removal nor by the command it gives, since podman would mount what the link leads to."""
    root, outside = tmp_path / 'dispatch', tmp_path / 'outside'
    built = products.Products(root)
    for made in (root, outside):
        made.mkdir()
    _ = (outside / 'held').write_text('')
    built.of(WORKSPACE).symlink_to(outside)

    with _refusing(root), pytest.raises(products.NotRemoved) as refused:
        built.remove(WORKSPACE)

    assert 'podman' not in str(refused.value)
    assert (outside / 'held').exists()


def test_a_removal_that_fails_for_another_reason_leaves_the_directory_by_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As where a process of the dispatch still writes in it: no container is started, and the caller has one exception to meet."""

    def busy(path: Path, what: str) -> None:
        raise OSError(errno.ENOTEMPTY, 'Directory not empty', str(path))

    monkeypatch.setattr(products, 'remove', busy)
    monkeypatch.setenv('PATH', str(tmp_path))
    built = products.Products(tmp_path)

    with pytest.raises(products.NotRemoved, match='Directory not empty') as refused:
        built.remove(WORKSPACE)
    assert 'the container to empty it failed' not in str(refused.value)
