"""No `credentials` command asks a platform for anything while the store it writes to is shut.

A credential minted before its store is found not to open is live at its
provider and held by nobody. So the whole command tree is run on a machine
where no store takes a value, and what is held is that nothing left the
machine. The walk reads the real parser (`credentials_command_tree`), so a
mint written later is held with no edit here. A row that fills the forge is
the exception: it stops here at the `github` stack its token is read from, so
its order is held in its own suite (`test_drill_credentials.py`).
"""

from __future__ import annotations

import contextlib
import io
import os
import socket
import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, NoReturn

import pytest
from credentials_command_tree import commands, parse
from oci_tenancy import ROOT_USER

from kluster import conventions
from kluster.lib import pulumi_cli
from kluster.lib import workstation as lib_workstation
from kluster.scripts.credentials import cli, entries, kdbx, masters, oci_iam
from kluster.scripts.credentials.kdbx import PATH_ENV, KdbxStore

PASSWORD = 'kit-password'

#: The command that makes no credential and writes to no store here: it sets
#: a live policy to the register's statements. It reads the OCI seed and asks
#: the platform, so it is also what shows that a contact is seen.
CONVERGES_A_POLICY = ('derived', cli.derived.OCI_PHYSICAL_ROW, 'policy')


def _types(password: str) -> Callable[[str], str]:
    return lambda _prompt='': password


@pytest.fixture
def kit(tmp_path: Path) -> Iterator[Path]:
    """A kit holding every row whole, in a directory of its own, which is where the commands run."""
    directory = tmp_path / 'medium'
    path = directory / 'kit.kdbx'
    store = KdbxStore.create(path, PASSWORD)
    oci = entries.SEEDS[entries.OCI].entry
    for seed in entries.SEEDS.values():
        store.put(seed.entry, ROOT_USER if seed.entry == oci else 'an-identifier', 'a-secret')
    store.attach(oci, entries.OCI_KEY_ATTACHMENT, oci_iam.generate_key().private_pem.encode())
    store.set_attribute(oci, entries.OCI_TENANCY_ATTRIBUTE, conventions.OCI_TENANCY.tenancy_ocid)
    yield path
    directory.chmod(0o700)


@pytest.fixture
def reached(kit: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every host a command looks up, on a machine that holds the account roots and nothing a stack opens with.

    There is no client bundle, no slot with a passphrase in it and no program
    to run, so a stack, a seal and the forge are each refused.
    """
    hosts: list[str] = []

    def look_up(host: Any, *_: Any, **__: Any) -> NoReturn:
        hosts.append(str(host))
        raise RuntimeError(f'{host} was asked for')

    def no_program(*_: Any, **__: Any) -> NoReturn:
        raise FileNotFoundError('no program runs here')

    def nothing_remembered(_account: str) -> None:
        return None

    def nobody(_prompt: str = '') -> NoReturn:
        raise EOFError

    checkout = tmp_path / 'checkout'
    checkout.mkdir()
    _ = (checkout / 'Pulumi.yaml').write_text('name: kluster\n')
    monkeypatch.setattr(pulumi_cli, 'project_dir', lambda: checkout)
    monkeypatch.setattr(lib_workstation, 'repo_root', lambda: checkout)
    monkeypatch.chdir(kit.parent)
    monkeypatch.setenv(PATH_ENV, str(kit))
    monkeypatch.setattr(kdbx, 'remembered', nothing_remembered)
    # Nobody answers a plain prompt, so `root <name> remember` keeps nothing
    # that a later command would find ahead of the environment's.
    monkeypatch.setattr('builtins.input', nobody)
    for root in masters.ROOTS.values():
        for field in root.fields:
            monkeypatch.setenv(field.env, 'a-value')
    oci = masters.ROOTS[masters.OCI]
    monkeypatch.setenv(oci.field(masters.OCI_TENANCY).env, conventions.OCI_TENANCY.tenancy_ocid)
    monkeypatch.setenv(oci.field(masters.OCI_USER).env, ROOT_USER)
    monkeypatch.setenv(oci.field(masters.OCI_PRIVATE_KEY).env, oci_iam.generate_key().private_pem)
    monkeypatch.setattr(socket, 'getaddrinfo', look_up)
    monkeypatch.setattr(subprocess, 'Popen', no_program)
    return hosts


def _asking(reached: list[str], monkeypatch: pytest.MonkeyPatch) -> dict[tuple[str, ...], list[str]]:
    """The leaves that looked a host up, each with the hosts, every leaf of the tree having run."""
    asking: dict[tuple[str, ...], list[str]] = {}
    for argv in commands():
        reached.clear()
        monkeypatch.setattr('sys.stdin', io.StringIO('a-value'))
        # How a command ends is its own suite's: what it asked is held here.
        with contextlib.suppress(Exception):
            _ = cli.main(argv)
        if reached:
            asking[parse(argv).leaf] = list(reached)
    return asking


def test_no_command_asks_a_platform_with_a_kit_that_does_not_open(
    reached: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr('getpass.getpass', _types('mistyped'))

    assert _asking(reached, monkeypatch) == {}


@pytest.mark.skipif(os.geteuid() == 0, reason='root writes a directory whatever its mode')
def test_no_command_that_makes_a_credential_asks_a_platform_with_no_store_to_write(
    kit: Path, reached: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The kit opens and cannot be saved, so every seed can be read and none of the stores takes a value."""
    monkeypatch.setattr('getpass.getpass', _types(PASSWORD))
    kit.parent.chmod(0o500)

    assert list(_asking(reached, monkeypatch)) == [CONVERGES_A_POLICY]


def test_a_rotation_under_a_mistyped_password_leaves_no_successor(
    tmp_path: Path, reached: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """One row of a console's, whose pre-flight reads nothing out of the kit in hand."""
    monkeypatch.setattr('getpass.getpass', _types('mistyped'))
    successor = tmp_path / 'successor.kdbx'

    assert cli.main(['kit', 'rotate', '--into', str(successor), '--only', entries.CLOUDFLARE]) == 1

    assert not successor.exists()
    assert reached == []
