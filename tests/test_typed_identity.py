"""An age identity typed where a command wants its file is refused, and is not in what the command prints.

The commands are the ones that open a backup with `--identity-file`. Those of
`credentials` are held to the same in `test_credentials_command_line.py`.
"""

from __future__ import annotations

import logging
import types
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from kluster.lib.state_backend import state
from kluster.scripts.backup_bucket import rclone
from kluster.scripts.credentials.kdbx import KdbxStore
from kluster.scripts.etcd_snapshot import cli as etcd_snapshot
from kluster.scripts.etcd_snapshot import fetch
from kluster.scripts.state_backend import cli as state_backend

#: What must not come back, in the form of an age identity. Nothing drew it.
SECRET = 'AGE-SECRET-KEY-1MADEUPMADEUPMADEUPMADEUPMADEUPMADEUPMADEUPMADEUPMADEUP00'

#: Three identities as `age-keygen` writes each to its file, which is longer than
#: a file's name may be.
WHOLE_FILES = f'# created: 2026-12-30T00:00:00Z\n# public key: age1madeup\n{SECRET}\n' * 3

RESTORE = ['restore', 'state.dump.age']
FETCH = ['fetch', '--output', 'out.snapshot']


@pytest.fixture(autouse=True)
def nothing_opened(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A directory with a dump and an identity in it, and stand-ins for what a run opens before it reads either."""

    def answering(answer: Any) -> Callable[..., Any]:
        def answered(*_args: Any, **_kwargs: Any) -> Any:
            return answer

        return answered

    monkeypatch.chdir(tmp_path)
    _ = Path('state.dump.age').write_bytes(state.AGE_MAGIC)
    _ = Path('identity.txt').write_text('AGE-SECRET-KEY-1ANOTHER\n')
    monkeypatch.setattr(KdbxStore, 'from_env', answering(None))
    monkeypatch.setattr(state, 'connection', answering(None))
    monkeypatch.setattr(state, 'served', answering(()))
    outputs = {rclone.BACKUP_KEYS: {fetch.READER_SCOPE: {'id': 'a-key-id', 'secret': 'a-key'}}}
    monkeypatch.setattr(
        etcd_snapshot, 'physical', answering(types.SimpleNamespace(name='physical', outputs=answering(outputs)))
    )


@pytest.mark.parametrize(
    ('main', 'argv'),
    [
        pytest.param(main, argv, id=f'{command}-{where}')
        for command, main, whole, instead in (
            ('restore', state_backend.main, RESTORE, ['restore']),
            ('fetch', etcd_snapshot.main, FETCH, [*FETCH, '--identity-file', 'identity.txt']),
        )
        for where, argv in {
            'behind-the-option': [*whole, '--identity-file', SECRET],
            'behind-an-equals-sign': [*whole, f'--identity-file={SECRET}'],
            'behind-the-option-shortened': [*whole, '--identity', SECRET],
            'behind-the-option-shortened-and-an-equals-sign': [*whole, f'--identity={SECRET}'],
            'as-the-positional-argument': [*instead, SECRET],
            'as-the-positional-argument-in-whole-files': [*instead, WHOLE_FILES],
            'as-one-argument-too-many': [*whole, 'etcd/', SECRET],
            'where-the-action-belongs': ['--identity-file', SECRET, *whole],
        }.items()
    ],
)
def test_an_identity_typed_in_place_of_its_file_is_not_repeated(
    main: Callable[[list[str]], int],
    argv: list[str],
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    # The steps are announced as they start, so what a run says ahead of its
    # refusal counts as well.
    caplog.set_level(logging.DEBUG)
    try:
        status = main(argv)
    except SystemExit as exited:
        status = exited.code

    printed = capsys.readouterr()
    assert status in (1, 2)
    assert SECRET not in f'{printed.out}{printed.err}{caplog.text}'
