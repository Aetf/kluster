"""The dash the suite runs the device's scripts under is the device's own package, at the version the device runs.

`mise.toml`'s `http:dash` pin installs the amd64 build of the device's
`dash` package, and its version is that package's Debian version, revision
included. `DEVICE_BASE.dash_version` is what `gateway-health` reads the
device's package against, so the two are one fact stated twice: the reading
says when the device moved, and the pin is what has to move with it. Moved
alone, either one leaves the suite running a dash the device does not, with
the reading silent or the pin stale.

Its `postinstall` unpacks the Debian `.deb` archive in pure Python standard
library, replacing `usr/bin/dash` atomically with the regular binary from
`data.tar.*` and failing loudly if the downloaded file is not a POSIX `ar`
archive.
"""

from __future__ import annotations

import io
import os
import stat
import subprocess
import tarfile
import tomllib
from pathlib import Path
from typing import cast

import process_sessions

from kluster.components import gateway

ROOT = Path(__file__).parent.parent

#: Bound for running `http:dash`'s postinstall extractor in a unit test.
POSTINSTALL_TIMEOUT = 30


def _dash_pin() -> dict[str, object]:
    return cast('dict[str, object]', tomllib.loads((ROOT / 'mise.toml').read_text())['tools']['http:dash'])


def _ar_archive(members: list[tuple[str, bytes]]) -> bytes:
    """Build a POSIX `ar` archive with 60-byte headers and 2-byte alignment."""
    chunks = [b'!<arch>\n']
    for name, body in members:
        header = (f'{name:<16}{"0":<12}{"0":<6}{"0":<6}{"100644":<8}{len(body):<10}').encode('ascii') + b'\x60\n'
        assert len(header) == 60
        chunks.append(header)
        chunks.append(body)
        if len(body) % 2:
            chunks.append(b'\n')
    return b''.join(chunks)


def _run_postinstall(install_dir: Path) -> subprocess.CompletedProcess[str]:
    script = str(_dash_pin()['postinstall'])
    return process_sessions.run(
        ['sh', '-e', '-c', script],
        env=os.environ | {'MISE_TOOL_INSTALL_PATH': str(install_dir)},
        text=True,
        timeout=POSTINSTALL_TIMEOUT,
        check=False,
    )


def test_the_pin_is_the_package_the_device_base_declares() -> None:
    assert _dash_pin()['version'] == gateway.DEVICE_BASE.dash_version


def test_postinstall_unpacks_dash_from_a_debian_archive(tmp_path: Path) -> None:
    """`postinstall` walks odd-padded `ar` entries, extracts `./usr/bin/dash` alone, and marks it executable."""
    payload = b'#!/bin/sh\necho extracted-dash\n'
    tar_buf = io.BytesIO()
    with tarfile.open(fileobj=tar_buf, mode='w:xz') as tf:
        binary = tarfile.TarInfo('./usr/bin/dash')
        binary.size = len(payload)
        binary.mode = 0o755
        tf.addfile(binary, io.BytesIO(payload))
        # Sibling symlink in Debian's package that must not land on PATH.
        link = tarfile.TarInfo('./usr/bin/sh')
        link.type = tarfile.SYMTYPE
        link.linkname = 'dash'
        tf.addfile(link)

    deb = _ar_archive(
        [
            ('debian-binary', b'2.0\n'),
            # Odd length exercises the 1-byte ar alignment pad before data.tar.xz.
            ('control.tar.xz', b'12345'),
            ('data.tar.xz', tar_buf.getvalue()),
        ]
    )

    bin_dir = tmp_path / 'usr' / 'bin'
    bin_dir.mkdir(parents=True)
    target = bin_dir / 'dash'
    _ = target.write_bytes(deb)

    done = _run_postinstall(tmp_path)

    assert done.returncode == 0, done.stderr or done.stdout
    assert target.read_bytes() == payload
    assert stat.S_IMODE(target.stat().st_mode) == 0o755
    assert sorted(path.name for path in bin_dir.iterdir()) == ['dash']


def test_postinstall_refuses_a_non_ar_binary(tmp_path: Path) -> None:
    """A downloaded ELF binary (e.g. from a future mise that unpacks `.deb` natively) fails loud."""
    elf = b'\x7fELF\x02\x01\x01\x00not-an-ar-archive'
    bin_dir = tmp_path / 'usr' / 'bin'
    bin_dir.mkdir(parents=True)
    target = bin_dir / 'dash'
    _ = target.write_bytes(elf)

    done = _run_postinstall(tmp_path)

    assert done.returncode != 0
    assert 'ar archive' in done.stderr, done.stderr
    assert target.read_bytes() == elf
