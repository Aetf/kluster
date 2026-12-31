"""The offline store, exercised against real databases in a temp directory.

Worth testing now that it is a library call rather than a `keepassxc-cli`
invocation: `bootstrap` and `rotate` both create a database and write every
seed into it (credentials.md §4), so a silent failure here is a kit that looks
written and is not.
"""

from __future__ import annotations

import errno
import logging
import os
import shutil
import types
from collections.abc import Callable
from pathlib import Path

import pytest
from credentials_command_tree import named_commands
from keyring import errors as keyring_errors

from kluster.lib import Refused
from kluster.scripts.credentials import cli, kdbx

PASSWORD = 'correct horse battery staple'


@pytest.fixture
def store(tmp_path: Path) -> kdbx.KdbxStore:
    return kdbx.KdbxStore.create(tmp_path / 'kit.kdbx', PASSWORD)


@pytest.fixture
def secret_store(monkeypatch: pytest.MonkeyPatch) -> dict[tuple[str, str], str]:
    """The desktop secret store as a dictionary, for the length of one test.

    A stand-in rather than the real thing: the tests below both read and write
    it, and a suite that writes to the operator's login keyring leaves entries
    behind on a machine it does not own.
    """
    stored: dict[tuple[str, str], str] = {}

    def get_password(service: str, account: str) -> str | None:
        return stored.get((service, account))

    def set_password(service: str, account: str, password: str) -> None:
        stored[(service, account)] = password

    def delete_password(service: str, account: str) -> None:
        if stored.pop((service, account), None) is None:
            raise keyring_errors.PasswordDeleteError(account)

    monkeypatch.setattr('keyring.get_password', get_password)
    monkeypatch.setattr('keyring.set_password', set_password)
    monkeypatch.setattr('keyring.delete_password', delete_password)
    monkeypatch.setattr('keyring.get_keyring', lambda: types.SimpleNamespace(name='a dictionary'))
    return stored


def test_created_database_round_trips_a_secret(store: kdbx.KdbxStore) -> None:
    store.put('seeds/B2 seed key', 'key-id', 'key-secret')

    assert store.get('seeds/B2 seed key') == 'key-secret'
    assert store.get('seeds/B2 seed key', attribute='UserName') == 'key-id'


def test_a_kit_named_by_neither_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    # `locate` rather than `from_env`, which refuses a path where no file is:
    # a path guessed here would pass unseen behind that second refusal.
    monkeypatch.delenv(kdbx.PATH_ENV, raising=False)

    with pytest.raises(kdbx.KdbxError):
        _ = kdbx.locate()


def test_the_environment_names_the_kit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    synced = tmp_path / 'sync' / 'kluster.kdbx'
    _ = kdbx.KdbxStore.create(synced, PASSWORD)
    monkeypatch.setenv(kdbx.PATH_ENV, str(synced))

    assert kdbx.KdbxStore.from_env().path == synced


def test_kdbx_wins_over_the_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # `--kdbx` names a kit for one run: a stick out of its envelope, or a
    # successor being checked, beside the kit the environment names.
    synced = kdbx.KdbxStore.create(tmp_path / 'sync' / 'kit.kdbx', PASSWORD)
    stick = kdbx.KdbxStore.create(tmp_path / 'stick' / 'kit.kdbx', PASSWORD)
    monkeypatch.setenv(kdbx.PATH_ENV, str(synced.path))

    assert kdbx.KdbxStore.from_env(stick.path).path == stick.path


def test_create_refuses_an_existing_file(tmp_path: Path) -> None:
    path = tmp_path / 'kit.kdbx'
    _ = kdbx.KdbxStore.create(path, PASSWORD)
    before = path.read_bytes()

    # Rotation writes a new file; the retired one outlives it (§2.2).
    with pytest.raises(kdbx.KdbxError):
        _ = kdbx.KdbxStore.create(path, PASSWORD)
    assert path.read_bytes() == before


def _reopened(path: Path) -> kdbx.KdbxStore:
    store = kdbx.KdbxStore(path=path)
    store.unlock_with(PASSWORD)
    return store


def test_a_database_has_a_uuid_of_its_own_that_a_copy_shares(tmp_path: Path) -> None:
    """`uuid` tells two databases apart and tells a copy from neither.

    `pykeepass` copies one blank database for every `create`, so the UUID has
    to be given rather than inherited: two databases created one after the
    other answer differently, a save and a reopen keep the answer, and a
    `shutil.copy` -- the same database under another name -- keeps it too.
    """
    path = tmp_path / 'kit.kdbx'
    store = kdbx.KdbxStore.create(path, PASSWORD)
    other = kdbx.KdbxStore.create(tmp_path / 'other.kdbx', PASSWORD)

    assert store.uuid != other.uuid
    store.put('seeds/one', 'a', 'x')
    assert _reopened(path).uuid == store.uuid
    _ = shutil.copy(path, tmp_path / 'copy.kdbx')
    assert _reopened(tmp_path / 'copy.kdbx').uuid == store.uuid


def test_the_lineage_marker_round_trips_and_a_fresh_database_carries_none(tmp_path: Path) -> None:
    # What `rotate` writes into a successor and reads back on the re-run
    # (§4.2): the predecessor's `uuid`, in the file's own description.
    path = tmp_path / 'successor.kdbx'
    successor = kdbx.KdbxStore.create(path, PASSWORD)
    predecessor = kdbx.KdbxStore.create(tmp_path / 'kit.kdbx', PASSWORD)
    assert successor.predecessor_uuid() is None

    successor.mark_successor_of(predecessor.uuid)

    assert _reopened(path).predecessor_uuid() == predecessor.uuid
    # The marker is about the file, not a row: writing rows leaves it as it is.
    successor.put('seeds/one', 'a', 'x')
    assert _reopened(path).predecessor_uuid() == predecessor.uuid


def test_writes_survive_a_reopen(tmp_path: Path) -> None:
    path = tmp_path / 'kit.kdbx'
    kdbx.KdbxStore.create(path, PASSWORD).put('seeds/Recovery key', 'age1identifier', 'AAAA')

    # Every put saves, so an interrupted bring-up keeps what it already wrote.
    reopened = kdbx.KdbxStore(path=path)
    reopened.unlock_with(PASSWORD)
    assert reopened.get('seeds/Recovery key') == 'AAAA'


def test_an_edit_survives_a_reopen(tmp_path: Path) -> None:
    # The rewrite of an existing row is saved like an addition: `b2.rotate_seed`
    # rewrites the seed row in place and then retires the old key, so an edit
    # held only in memory would leave the file naming a key that no longer
    # exists.
    path = tmp_path / 'kit.kdbx'
    store = kdbx.KdbxStore.create(path, PASSWORD)
    store.put('seeds/B2 seed key', 'old-id', 'old-secret')

    store.put('seeds/B2 seed key', 'new-id', 'new-secret')

    reopened = _reopened(path)
    assert reopened.get('seeds/B2 seed key', attribute='UserName') == 'new-id'
    assert reopened.get('seeds/B2 seed key') == 'new-secret'


def test_nested_groups_are_created_on_demand(store: kdbx.KdbxStore) -> None:
    store.put('seeds/providers/oci/API key', 'ocid1', 'pem')

    assert store.entries('seeds/providers') == ['seeds/providers/oci/API key']


def test_entries_are_filtered_by_group(store: kdbx.KdbxStore) -> None:
    store.put('seeds/one', 'a', 'x')
    store.put('other/two', 'b', 'y')

    assert store.entries('seeds') == ['seeds/one']
    assert store.entries() == ['other/two', 'seeds/one']


def test_put_is_idempotent(store: kdbx.KdbxStore) -> None:
    store.put('seeds/one', 'a', 'x')
    store.put('seeds/one', 'a2', 'x2')

    assert store.entries('seeds') == ['seeds/one']
    assert store.get('seeds/one') == 'x2'
    assert store.get('seeds/one', attribute='UserName') == 'a2'


def test_a_missing_entry_is_refused(store: kdbx.KdbxStore) -> None:
    with pytest.raises(kdbx.KdbxError):
        _ = store.get('seeds/absent')


def test_describe_omits_the_password(store: kdbx.KdbxStore) -> None:
    store.put('seeds/one', 'a', 'the-secret')

    described = store.describe('seeds/one')

    assert described['Title'] == 'one'
    assert described['UserName'] == 'a'
    assert 'the-secret' not in described.values()


def test_a_wrong_password_is_refused(tmp_path: Path) -> None:
    path = tmp_path / 'kit.kdbx'
    _ = kdbx.KdbxStore.create(path, PASSWORD)

    # A rotation must fail before it mints anything, not halfway through.
    with pytest.raises(kdbx.KdbxError):
        kdbx.KdbxStore(path=path).unlock_with('wrong')


def test_a_mistyped_password_is_refused_rather_than_read_as_a_missing_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / 'kit.kdbx'
    kdbx.KdbxStore.create(path, PASSWORD).put('seeds/one', 'a', 'x')
    monkeypatch.setattr('getpass.getpass', _types('mistyped'))

    with pytest.raises(kdbx.KdbxError):
        _ = kdbx.KdbxStore(path=path).has('seeds/one')


@pytest.mark.parametrize('command', [['ls'], ['password', 'remember'], ['bootstrap']], ids=' '.join)
def test_ending_the_password_prompt_ends_the_command_as_a_refusal(
    command: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / 'kit.kdbx'
    if command != ['bootstrap']:
        _ = kdbx.KdbxStore.create(path, PASSWORD)

    def ended(_prompt: str) -> str:
        raise EOFError

    monkeypatch.setattr('getpass.getpass', ended)

    assert cli.main(['--kdbx', str(path), 'kit', *command]) == 1

    # `bootstrap` was to make the kit under the password it asked for.
    assert path.exists() == (command != ['bootstrap'])


@pytest.mark.skipif(os.geteuid() == 0, reason='root writes a directory whatever its mode')
def test_a_kit_named_by_a_link_is_judged_and_saved_where_the_link_leads(tmp_path: Path) -> None:
    held = tmp_path / 'synced'
    kit = kdbx.KdbxStore.create(held / 'kit.kdbx', PASSWORD)
    link = tmp_path / 'link.kdbx'
    link.symlink_to(kit.path)
    named = kdbx.KdbxStore(link)
    named.unlock_with(PASSWORD)

    held.chmod(0o500)
    try:
        with pytest.raises(Refused):
            named.open_for_writing()
    finally:
        held.chmod(0o700)
    named.put('seeds/a row', 'an-identifier', 'a-secret')

    behind = kdbx.KdbxStore(kit.path)
    behind.unlock_with(PASSWORD)
    assert behind.get('seeds/a row') == 'a-secret'
    assert link.is_symlink()


def _a_link_that_leads_nowhere(at: Path) -> tuple[Path, str]:
    at.symlink_to(at.with_name('stick') / 'kit.kdbx')
    return at, str(at.with_name('stick'))


def _below_a_link_that_leads_nowhere(at: Path) -> tuple[Path, str]:
    at.symlink_to(at.with_name('stick'))
    return at / 'kit.kdbx', str(at.with_name('stick'))


def _below_a_directory_not_to_be_entered(at: Path) -> tuple[Path, str]:
    at.mkdir(mode=0o000)
    return at / 'kit.kdbx', os.strerror(errno.EACCES)


@pytest.mark.parametrize('command', [['bootstrap'], ['ls'], ['rotate', '--into']], ids=' '.join)
@pytest.mark.parametrize(
    'named',
    [
        _a_link_that_leads_nowhere,
        _below_a_link_that_leads_nowhere,
        pytest.param(
            _below_a_directory_not_to_be_entered,
            marks=pytest.mark.skipif(os.geteuid() == 0, reason='root enters a directory whatever its mode'),
        ),
    ],
)
def test_a_path_that_cannot_be_followed_is_refused_by_name_and_no_kit_is_made_there(
    named: Callable[[Path], tuple[Path, str]],
    command: list[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    path, why = named(tmp_path / 'there')
    in_hand = kdbx.KdbxStore.create(tmp_path / 'in hand' / 'kit.kdbx', PASSWORD).path
    monkeypatch.setattr(kdbx.KdbxStore, '_remembered', _stored(PASSWORD))
    # A new kit is made under a password asked for, so a prompt is a kit about to be made.
    monkeypatch.setattr('getpass.getpass', _refuse)
    before = {entry: entry.is_symlink() for entry in tmp_path.rglob('*')}

    arguments = [str(in_hand), 'kit', *command, str(path)] if '--into' in command else [str(path), 'kit', *command]
    assert cli.main(['--kdbx', *arguments]) == 1

    (refusal,) = [record.getMessage() for record in caplog.records if record.levelno == logging.ERROR]
    assert str(path) in refusal
    assert why in refusal
    assert {entry: entry.is_symlink() for entry in tmp_path.rglob('*')} == before


def test_links_that_lead_somewhere_are_followed_to_a_kit_and_to_a_place_for_one(tmp_path: Path) -> None:
    (tmp_path / 'stick').mkdir()
    folder = tmp_path / 'folder'
    folder.symlink_to(tmp_path / 'stick')
    link = tmp_path / 'link.kdbx'
    link.symlink_to(folder / 'kits' / 'kit.kdbx')

    made = kdbx.KdbxStore.create(folder / 'kits' / 'kit.kdbx', PASSWORD)

    found = kdbx.KdbxStore.from_env(link)
    found.unlock_with(PASSWORD)
    assert found.uuid == made.uuid


def _cut_short(path: Path) -> None:
    _ = path.write_bytes(path.read_bytes()[:-64])


def _in_a_later_format(path: Path) -> None:
    kit = bytearray(path.read_bytes())
    # The major format version, which `pykeepass` parses without an error
    # where it does not know it.
    kit[10] = 5
    _ = path.write_bytes(kit)


@pytest.mark.parametrize(
    'spoil', [Path.unlink, _cut_short, _in_a_later_format], ids=['gone', 'cut-short', 'a-later-format']
)
def test_a_kit_no_password_opens_is_refused_without_asking_for_one(
    spoil: Callable[[Path], None], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / 'kit.kdbx'
    kdbx.KdbxStore.create(path, PASSWORD).put('seeds/one', 'a', 'x')
    spoil(path)
    # The stored password is the right one: taking the refusal for its fault
    # would prompt, and a caller that asks again would never stop.
    monkeypatch.setattr(kdbx.KdbxStore, '_remembered', _stored(PASSWORD))
    monkeypatch.setattr('getpass.getpass', _refuse)

    with pytest.raises(Refused):
        _ = kdbx.KdbxStore(path=path).has('seeds/one')


def test_a_remembered_password_skips_the_prompt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / 'kit.kdbx'
    _ = kdbx.KdbxStore.create(path, PASSWORD)

    store = kdbx.KdbxStore(path=path)
    monkeypatch.setattr(kdbx.KdbxStore, '_remembered', _stored(PASSWORD))
    monkeypatch.setattr('getpass.getpass', _refuse)

    store.unlock()
    assert store.entries() == []


def test_a_stale_stored_password_falls_through_to_the_prompt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / 'kit.kdbx'
    _ = kdbx.KdbxStore.create(path, PASSWORD)

    store = kdbx.KdbxStore(path=path)
    # The database's password was changed since it was remembered: one typed
    # password, not a failed run.
    monkeypatch.setattr(kdbx.KdbxStore, '_remembered', _stored('stale'))
    monkeypatch.setattr('getpass.getpass', _types(PASSWORD))

    store.unlock()
    assert store.entries() == []


def test_no_secret_store_is_not_an_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / 'kit.kdbx'
    _ = kdbx.KdbxStore.create(path, PASSWORD)

    store = kdbx.KdbxStore(path=path)

    # A headless machine has no Secret Service at all; that is the case the
    # prompt exists for, not a failure.
    def explode(*_args: object, **_kwargs: object) -> str:
        raise RuntimeError('no backend')

    monkeypatch.setattr('keyring.get_password', explode)
    monkeypatch.setattr('getpass.getpass', _types(PASSWORD))

    store.unlock()
    assert store.entries() == []


def test_a_kit_in_another_directory_opens_with_the_stored_password(
    tmp_path: Path, secret_store: dict[tuple[str, str], str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # The kit remembered at one path, then found at another: the synced folder
    # on a second workstation, or the same folder after a move.
    first = tmp_path / 'sync' / 'kit.kdbx'
    first.parent.mkdir()
    _ = kdbx.KdbxStore.create(first, PASSWORD)
    kdbx.KdbxStore(path=first).remember(PASSWORD)
    moved = tmp_path / 'moved' / 'kit.kdbx'
    moved.parent.mkdir()
    _ = shutil.move(first, moved)
    monkeypatch.setattr('getpass.getpass', _refuse)

    store = kdbx.KdbxStore(path=moved)
    store.unlock()

    assert store.entries() == []
    assert len(secret_store) == 1


def test_forget_removes_the_entry_from_another_directory(
    tmp_path: Path, secret_store: dict[tuple[str, str], str], monkeypatch: pytest.MonkeyPatch
) -> None:
    kit = tmp_path / 'sync' / 'kit.kdbx'
    kit.parent.mkdir()
    _ = kdbx.KdbxStore.create(kit, PASSWORD)
    kdbx.KdbxStore(path=kit).remember(PASSWORD)
    elsewhere = tmp_path / 'elsewhere'
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)

    # Relative to a directory the kit is not in, and no file there at all:
    # forgetting needs only the name.
    kdbx.KdbxStore(path=Path('kit.kdbx')).forget()

    assert not secret_store


def test_the_prompt_names_the_command_that_stops_it(
    tmp_path: Path,
    secret_store: dict[tuple[str, str], str],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # A ceremony is a dozen commands; a machine that has never opted in
    # prompts on each one, and nothing in the prompt says that is a choice.
    path = tmp_path / 'kit.kdbx'
    _ = kdbx.KdbxStore.create(path, PASSWORD)
    monkeypatch.setattr('getpass.getpass', _types(PASSWORD))
    caplog.set_level(logging.INFO)

    kdbx.KdbxStore(path=path).unlock()

    assert not secret_store
    ((leaf, _),) = named_commands(caplog.text)
    assert leaf == ('kit', 'password', 'remember')


def _refuse(_prompt: str) -> str:
    raise AssertionError('the operator was prompted despite a stored password')


def _stored(password: str | None) -> Callable[[kdbx.KdbxStore], str | None]:
    return lambda _self: password


def _types(password: str) -> Callable[[str], str]:
    return lambda _prompt: password
