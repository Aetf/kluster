"""The end of a dispatch's directory that holds what another user wrote (dispatch.md §1.2).

Whose files a container leaves, and what the root of another container may
remove, are rootless podman's mapping of users, which nothing here declares.
So the first case runs real containers: one leaves the files as a user other
than its root, as PostgreSQL's image does, and `Products.remove` starts its
own. The cases of a removal that fails need no such files.
"""

from __future__ import annotations

import errno
import uuid
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

import process_sessions
import pytest
from pinned_image import APPLIANCE_RCLONE, COMMAND_TIMEOUT, CONTAINER_TIMEOUT, PULL_TIMEOUT, pulled, require_podman

from kluster.scripts.dispatch import products
from kluster.scripts.dispatch.products import NotRemoved, Products

#: The label a container started here carries (framework/testing.md §1.2).
LABEL = f'kluster-test={Path(__file__).stem}'
#: A user of a container that is not its root: PostgreSQL's in its own image.
USER = '999:999'
WORKSPACE = 'b-foreign'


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
    built = Products(tmp_path, pulled(APPLIANCE_RCLONE))
    directory, beside = built.of(WORKSPACE), built.of('b-live')
    for made in (directory, beside):
        made.mkdir()

    with _foreign(directory, built.image) as left:
        with monkeypatch.context() as without, pytest.raises(NotRemoved) as refused:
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
    built = Products(root)
    for made in (tools, built.of(WORKSPACE)):
        made.mkdir(parents=True)
    podman = tools / 'podman'
    _ = podman.write_text('#!/bin/sh\necho "find: /dispatch/data: Directory not empty" >&2\n')
    podman.chmod(0o755)
    monkeypatch.setenv('PATH', str(tools))

    with _refusing(root), pytest.raises(NotRemoved, match='find: /dispatch/data: Directory not empty'):
        built.remove(WORKSPACE)


def test_a_link_in_the_directorys_place_is_never_handed_to_podman(tmp_path: Path) -> None:
    """Neither by the removal nor by the command it gives, since podman would mount what the link leads to."""
    root, outside = tmp_path / 'dispatch', tmp_path / 'outside'
    built = Products(root)
    for made in (root, outside):
        made.mkdir()
    _ = (outside / 'held').write_text('')
    built.of(WORKSPACE).symlink_to(outside)

    with _refusing(root), pytest.raises(NotRemoved) as refused:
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
    built = Products(tmp_path)

    with pytest.raises(NotRemoved, match='Directory not empty') as refused:
        built.remove(WORKSPACE)
    assert 'the container to empty it failed' not in str(refused.value)
