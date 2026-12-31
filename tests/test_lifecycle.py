"""Bootstrap and rotation, driven against real KeePass files.

The properties worth holding are the ones that only show up on the second
run or on the day something is lost: that an interrupted bootstrap resumes
instead of duplicating, that an interrupted rotation resumes into the
successor it was writing and mints nothing twice, that a rotation leaves the
retired kit exactly as it was, and that a credential no API can create stops
the run with instructions rather than being invented.
"""

from __future__ import annotations

import argparse
import functools
import io
import json
import logging
import re
import shutil
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any
from uuid import uuid4

import oci_clock
import pinned_tools
import pytest
import requests
from aws_account import AwsAccount
from b2_api import ACCOUNT_ID as B2_ACCOUNT
from b2_api import FakeApi as B2Api
from cloudflare_api import ACCOUNT_ID as CLOUDFLARE_ACCOUNT
from cloudflare_api import MINTING_POLICY, console_seed
from cloudflare_api import FakeApi as CloudflareApi
from credentials_command_tree import named_commands, named_leaves
from fake_pulumi import RecordedPulumi
from keyring.backends import fail as fail_keyring
from memory_keyring import installed
from oci_clock import SimulatedClock
from oci_conventions import with_tenancy_ocid
from oci_tenancy import ROOT_USER, TENANCY, Tenancy

from kluster import conventions
from kluster.lib import pulumi_cli, stack_environment
from kluster.scripts.credentials import (
    age,
    aws,
    b2,
    cli,
    cloudflare,
    devices,
    entries,
    escrow,
    kdbx,
    lifecycle,
    masters,
    oci_iam,
    pulumi_config,
    sealing,
    workstation,
)
from kluster.scripts.credentials import slots as slot_map

PASSWORD = 'kit-password'


@pytest.fixture
def pinned_age() -> None:
    """The pinned `age` and `age-keygen`, refused when either is missing rather than skipped."""
    pinned_tools.require(*pinned_tools.AGE)


needs_age = pytest.mark.usefixtures('pinned_age')


def _answers(*values: str) -> Callable[[str], str]:
    """A prompt that hands back canned answers in order."""
    remaining = list(values)

    def prompt(_message: str) -> str:
        if not remaining:
            raise AssertionError('the run asked more questions than expected')
        return remaining.pop(0)

    return prompt


def _pastes(*values: str | type[BaseException]) -> Callable[[str], str]:
    """`_answers` for a hidden prompt, where an answer may be the keystroke that ends it."""
    remaining = list(values)

    def prompt(_message: str) -> str:
        if not remaining:
            raise AssertionError('the run asked more questions than expected')
        answer = remaining.pop(0)
        if isinstance(answer, str):
            return answer
        raise answer

    return prompt


def _refuse(_message: str) -> str:
    raise AssertionError('the run prompted when it should not have')


@pytest.fixture(autouse=True)
def unhurried(monkeypatch: pytest.MonkeyPatch) -> SimulatedClock:
    """`oci_iam`'s propagation waits, which every OCI mint here reaches, run on `oci_clock`'s clock."""
    return oci_clock.install(monkeypatch)


def test_the_propagation_waits_run_on_the_simulated_clock() -> None:
    assert oci_clock.one_refusal_outwaited() == [oci_iam.PROPAGATION_INTERVAL]


@pytest.fixture
def kit(tmp_path: Path) -> kdbx.KdbxStore:
    return kdbx.KdbxStore.create(tmp_path / 'kit.kdbx', PASSWORD)


@pytest.fixture
def registry(tmp_path: Path) -> escrow.Registry:
    return escrow.Registry.open(tmp_path / 'escrow')


def _unlocked(path: Path) -> kdbx.KdbxStore:
    """An existing database, opened the way the command opens one."""
    store = kdbx.KdbxStore(path=path)
    store.unlock_with(PASSWORD)
    return store


def _successor(path: Path) -> lifecycle.Successor:
    """Where a rotation under test writes: opened when the file exists, created when it does not."""
    return lifecycle.Successor(path=path, open=_unlocked, create=lambda path: kdbx.KdbxStore.create(path, PASSWORD))


@needs_age
def test_the_recovery_key_is_generated_without_asking_anyone(kit: kdbx.KdbxStore, registry: escrow.Registry) -> None:
    created = lifecycle.bootstrap(kit, prompt=_refuse, only='recovery', registry=registry)

    assert created == ['recovery']
    # Both halves land in one act: the private one in the kit, the public one
    # in the file every ciphertext is written to.
    assert kit.get(escrow.RECOVERY_ENTRY).startswith(age.SECRET_PREFIX)
    assert registry.recipients() == [kit.get(escrow.RECOVERY_ENTRY, attribute='UserName')]


@needs_age
def test_bootstrap_resumes_rather_than_repeating(kit: kdbx.KdbxStore, registry: escrow.Registry) -> None:
    _ = lifecycle.bootstrap(kit, prompt=_refuse, only='recovery', registry=registry)
    before = kit.get(escrow.RECOVERY_ENTRY)

    # The second run must not overwrite it: every ciphertext under escrow/
    # opens with this key and nothing else (§2.2).
    created = lifecycle.bootstrap(kit, prompt=_refuse, only='recovery', registry=registry)

    assert created == []
    assert kit.get(escrow.RECOVERY_ENTRY) == before


def test_a_console_only_seed_is_stored_from_what_the_operator_pastes(
    kit: kdbx.KdbxStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A row of §2's shape rather than one of its members: the generic
    # console-only path -- an identifier typed, a secret pasted hidden, no key
    # file -- is what a seed on a platform with no API falls to, and it has to
    # keep working whether or not the register happens to hold such a row
    # today. Every member §2 does hold has a branch of its own in `create_seed`.
    seed = entries.Seed(
        member='example',
        title='Example console seed',
        identifier='the name the console shows it under',
        kind='console',
        mints='a successor of its own class',
        mints_own_successor=False,
        console='the provider console → API tokens → New token.',
    )
    monkeypatch.setattr('getpass.getpass', _answers('a-pasted-secret'))

    lifecycle.create_seed(seed, kit=kit, prompt=_answers('an-identifier'))

    assert kit.get(seed.entry) == 'a-pasted-secret'
    assert kit.get(seed.entry, attribute='UserName') == 'an-identifier'


@pytest.mark.usefixtures('slots')
def test_an_account_root_is_read_at_the_moment_it_is_needed(monkeypatch: pytest.MonkeyPatch) -> None:
    # A mint borrows its account root from the desktop secret store, or from
    # the operator when there is none (§2). No database but the kit is opened
    # for it, and nothing is read before the row that needs it is reached.
    # The chain's file layer is `slots`', the case's own and empty, so no
    # layer of the chain answers and the borrow below reaches the operator.
    def nothing_remembered(_account: str) -> str | None:
        return None

    monkeypatch.setattr('kluster.scripts.credentials.kdbx.remembered', nothing_remembered)
    monkeypatch.setattr('getpass.getpass', _answers('master-key'))

    credential = lifecycle.root('b2', _answers('account-id'))

    assert (credential['account-id'], credential['key']) == ('account-id', 'master-key')


def test_every_seed_that_needs_a_root_has_one_registered() -> None:
    # A minter whose account root is not in the register is one that can only
    # fail at the moment it is reached.
    for member, seed in entries.SEEDS.items():
        if seed.kind != 'minted':
            continue
        assert member in masters.ROOTS


def test_an_unknown_member_is_refused(kit: kdbx.KdbxStore) -> None:
    with pytest.raises(kdbx.KdbxError):
        _ = lifecycle.bootstrap(kit, prompt=_refuse, only='nonesuch')


def _never(_path: Path) -> kdbx.KdbxStore:
    raise AssertionError('the run touched its successor kit when it should have refused first')


def test_an_unknown_member_is_refused_before_the_successor_is_written(kit: kdbx.KdbxStore, tmp_path: Path) -> None:
    # A rotation that matches no row would otherwise report an empty list as a
    # finished run, leaving a successor kit with nothing in it.
    untouched = lifecycle.Successor(path=tmp_path / 'successor.kdbx', open=_never, create=_never)

    with pytest.raises(kdbx.KdbxError):
        _ = lifecycle.rotate(kit, untouched, prompt=_refuse, only='nonesuch')


@needs_age
def test_rotating_the_recovery_key_re_wraps_rather_than_re_generating(
    kit: kdbx.KdbxStore, registry: escrow.Registry, tmp_path: Path
) -> None:
    _ = lifecycle.bootstrap(kit, prompt=_refuse, only='recovery', registry=registry)
    passphrase = escrow.generate(escrow.Vault.open(kit, registry), escrow.PASSPHRASE)
    retired = kit.get(escrow.RECOVERY_ENTRY)

    rotated = lifecycle.rotate(
        kit, _successor(tmp_path / 'successor.kdbx'), prompt=_refuse, only='recovery', registry=registry
    )

    successor = _unlocked(tmp_path / 'successor.kdbx')
    assert rotated == ['recovery']
    assert successor.get(escrow.RECOVERY_ENTRY) != retired
    # The plaintext is untouched, which is what makes this rotation free of
    # production consequences -- and the retired kit destroyable.
    assert escrow.Vault.open(successor, registry).recover(escrow.PASSPHRASE) == passphrase
    assert kit.get(escrow.RECOVERY_ENTRY) == retired


@dataclass
class WholeKit:
    """A kit with every row the walk rotates, and the fake platforms behind them.

    A recovery key, an OCI seed in the fake tenancy `conventions` records, a B2
    seed in the fake account it records, an AWS seed in the one it records, and
    a Cloudflare dashboard that hands the walk a token it accepts. The kit's
    rotation runs entirely against the fakes: the tenancy reaches `rotate_seed`
    through the parameter `lifecycle` has no way to pass, and one `requests`
    module serves the platforms spoken to by it, so its `get` is routed to the
    fake the URL is for.
    """

    tenancy: Tenancy
    b2_api: B2Api
    fake_aws: AwsAccount
    dashboard: CloudflareApi
    user_id: str
    oci_key: str
    b2_key: str
    #: Every console prompt the walk made.
    console_visits: list[str]


def whole_kit(
    kit: kdbx.KdbxStore, registry: escrow.Registry, monkeypatch: pytest.MonkeyPatch, fake_aws: AwsAccount
) -> WholeKit:
    _ = lifecycle.bootstrap(kit, prompt=_refuse, only='recovery', registry=registry)
    tenancy = Tenancy()
    with_tenancy_ocid(monkeypatch, TENANCY)
    oci_root = masters.Credential(
        root=masters.ROOTS[masters.OCI],
        values={
            masters.OCI_TENANCY: TENANCY,
            masters.OCI_USER: ROOT_USER,
            masters.OCI_PRIVATE_KEY: oci_iam.generate_key().private_pem,
        },
    )
    user_id = oci_iam.create_seed(root=oci_root, seeds=kit, seed_entry=entries.SEEDS['oci'].entry, connect=tenancy)
    monkeypatch.setattr(oci_iam, 'rotate_seed', functools.partial(oci_iam.rotate_seed, connect=tenancy))
    b2_api = B2Api()
    dashboard = CloudflareApi()

    def get(url: str, **request: Any) -> requests.Response:
        return b2_api.get(url, **request) if url == b2.AUTHORIZE_URL else dashboard.get(url, **request)

    monkeypatch.setattr(requests, 'get', get)
    monkeypatch.setattr(requests, 'post', b2_api.post)
    monkeypatch.setattr(requests, 'request', dashboard.request)
    monkeypatch.setattr(conventions, 'B2_ACCOUNT', conventions.B2Account(region='us-west-002', account_id=B2_ACCOUNT))
    b2_root = masters.Credential(
        root=masters.ROOTS[masters.B2], values={'account-id': b2_api.master.key_id, 'key': b2_api.master.secret}
    )
    b2_key = b2.create_seed(root=b2_root, seeds=kit, seed_entry=entries.SEEDS['b2'].entry)
    _ = aws.create_seed(root=fake_aws.root(), seeds=kit, seed_entry=entries.SEEDS['aws'].entry)
    _ = dashboard.add_zone(conventions.ZONE_PRIMARY)
    monkeypatch.setattr(conventions, 'CLOUDFLARE_ACCOUNT', conventions.CloudflareAccount(account_id=CLOUDFLARE_ACCOUNT))
    console_visits: list[str] = []

    def console(message: str) -> str:
        console_visits.append(message)
        return console_seed(dashboard)

    monkeypatch.setattr('getpass.getpass', console)
    return WholeKit(
        tenancy=tenancy,
        b2_api=b2_api,
        fake_aws=fake_aws,
        dashboard=dashboard,
        user_id=user_id,
        oci_key=oci_iam.fingerprint(oci_iam.load_seed(kit, entries.SEEDS['oci'].entry).private_key),
        b2_key=b2_key,
        console_visits=console_visits,
    )


@needs_age
def test_the_whole_kit_rotates_row_by_row_into_the_successor(
    kit: kdbx.KdbxStore,
    registry: escrow.Registry,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_aws: AwsAccount,
) -> None:
    whole = whole_kit(kit, registry, monkeypatch, fake_aws)

    rotated = lifecycle.rotate(kit, _successor(tmp_path / 'successor.kdbx'), prompt=_refuse, registry=registry)

    successor = _unlocked(tmp_path / 'successor.kdbx')
    # Every row of the register, in its order, and each row's successor is the
    # one credential its platform is left with -- the account checks up front
    # pass a correct kit through, and the console row was asked for once.
    assert rotated == list(entries.SEEDS)
    assert successor.entries() == sorted(seed.entry for seed in entries.SEEDS.values())
    assert whole.tenancy.identity.keys[whole.user_id] == [
        oci_iam.fingerprint(oci_iam.load_seed(successor, entries.SEEDS['oci'].entry).private_key)
    ]
    assert whole.b2_api.named(b2.SEED.name) == [successor.get(entries.SEEDS['b2'].entry, attribute='UserName')]
    assert whole.fake_aws.keys(aws.SEED_NAME) == [successor.get(entries.SEEDS['aws'].entry, attribute='UserName')]
    assert len(whole.console_visits) == 1


@needs_age
def test_a_refusal_knowable_in_advance_rotates_nothing(
    kit: kdbx.KdbxStore,
    registry: escrow.Registry,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_aws: AwsAccount,
) -> None:
    """A B2 account refusal during `kit rotate` leaves every other row un-rotated.

    OCI rotates ahead of B2 in the walk and retires its predecessor the moment
    its successor is stored, so a refusal raised where B2's own rotation raises
    it would land with OCI's old-kit key already gone and a second run owed.
    Every account check therefore runs before any row rotates, and the
    property is that such a refusal costs nothing: no key retired, no row
    written, no successor file made, no console visit asked for.
    """
    whole = whole_kit(kit, registry, monkeypatch, fake_aws)
    # The one thing wrong with the kit: its B2 seed belongs to an account that
    # is not the one `conventions` records.
    monkeypatch.setattr(
        conventions, 'B2_ACCOUNT', conventions.B2Account(region='us-west-002', account_id='some-other-account')
    )
    successor = tmp_path / 'successor.kdbx'

    with pytest.raises(masters.CredentialRejected, match=f'{B2_ACCOUNT}.*some-other-account'):
        _ = lifecycle.rotate(kit, _successor(successor), prompt=_refuse, registry=registry)

    # The OCI row is un-rotated: its old key is the one key on the user, and
    # the kit's row still holds it. Nothing else moved either.
    assert whole.tenancy.identity.keys[whole.user_id] == [whole.oci_key]
    assert oci_iam.fingerprint(oci_iam.load_seed(kit, entries.SEEDS['oci'].entry).private_key) == whole.oci_key
    assert whole.b2_api.named(b2.SEED.name) == [whole.b2_key]
    assert not successor.exists()
    assert whole.console_visits == []


def _wrong_template(dashboard: CloudflareApi) -> str:
    """A console-made token from the template as the dashboard offers it: zone work, no minting."""
    return dashboard.add('kluster-seed', [{**MINTING_POLICY, 'permission_groups': [{'id': 'g'}]}])


@needs_age
def test_a_refused_paste_at_the_console_row_is_asked_again(
    kit: kdbx.KdbxStore,
    registry: escrow.Registry,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    fake_aws: AwsAccount,
) -> None:
    """A Cloudflare token the dashboard made wrong is re-asked for, not raised.

    The token does not exist before the walk reaches its row, so no pre-flight
    can see it, and by then the recovery and OCI rows have retired their
    predecessors -- a refusal there would cost a second run and a second
    console visit. The operator is on the page that fixes it, so the walk
    says why and asks again; the row is written once, with the token that was
    accepted.
    """
    whole = whole_kit(kit, registry, monkeypatch, fake_aws)
    accepted = console_seed(whole.dashboard)
    monkeypatch.setattr('getpass.getpass', _answers(_wrong_template(whole.dashboard), accepted))

    rotated = lifecycle.rotate(kit, _successor(tmp_path / 'successor.kdbx'), prompt=_refuse, registry=registry)

    successor = _unlocked(tmp_path / 'successor.kdbx')
    assert rotated == list(entries.SEEDS)
    assert successor.get(entries.SEEDS['cloudflare'].entry) == accepted
    assert successor.get(entries.SEEDS['cloudflare'].entry, attribute='UserName') == whole.dashboard.values[accepted]
    # The refusal names what the paste lacked, while the operator can still act on it.
    assert any(cloudflare.MINTING_PERMISSION in record.message for record in caplog.records)
    # And the walk went on: the row after the console one rotated as usual.
    assert whole.b2_api.named(b2.SEED.name) == [successor.get(entries.SEEDS['b2'].entry, attribute='UserName')]


@needs_age
def test_the_re_ask_at_the_console_row_names_no_command_but_the_paste(
    kit: kdbx.KdbxStore,
    registry: escrow.Registry,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    fake_aws: AwsAccount,
) -> None:
    """What a refused paste prints under `rotate` sends the operator back to the prompt and nowhere else.

    The refusal for a token that lists no zone is the one that used to end
    with a command, `seed cloudflare create` (Aetf/kluster-ops#347). Run while
    `rotate` waits at this prompt, that command writes the token into the
    retired kit, the default `--kdbx`, so neither the refusal nor the hint
    after it may name it: the refusal says what the token must carry, and the
    hint says the paste goes here.
    """
    whole = whole_kit(kit, registry, monkeypatch, fake_aws)
    blind, accepted = console_seed(whole.dashboard), console_seed(whole.dashboard)
    pastes = _answers(blind, accepted)

    def paste(message: str) -> str:
        # The fake's zone listing is per account rather than per token, so
        # the first paste is made blind by the flag and the second is not.
        whole.dashboard.seed_sees_zones = not whole.dashboard.seed_sees_zones
        return pastes(message)

    whole.dashboard.seed_sees_zones = True
    monkeypatch.setattr('getpass.getpass', paste)

    _ = lifecycle.rotate(kit, _successor(tmp_path / 'successor.kdbx'), prompt=_refuse, registry=registry)

    assert _unlocked(tmp_path / 'successor.kdbx').get(entries.SEEDS['cloudflare'].entry) == accepted
    # The refusal is the record above info that names the missing permission,
    # and the hint the line after it.
    messages = [record.getMessage() for record in caplog.records]
    refused = next(
        i
        for i, record in enumerate(caplog.records)
        if record.levelno > logging.INFO and cloudflare.ZONE_VISIBILITY_PERMISSION in record.getMessage()
    )
    refusal, hint = messages[refused], messages[refused + 1]
    for line in (refusal, hint):
        assert not re.search(r'seed \S+ create', line), line
        assert '`credentials ' not in line, line


def _dashboard_unreachable(monkeypatch: pytest.MonkeyPatch) -> None:
    """The network dies for the Cloudflare API and no other platform."""
    routed = requests.get

    def unreachable(url: str, **request: Any) -> requests.Response:
        if url.startswith(cloudflare.API):
            raise requests.ConnectionError('the network')
        return routed(url, **request)

    monkeypatch.setattr(requests, 'get', unreachable)


@needs_age
def test_a_transport_failure_at_the_console_row_is_raised_not_asked_again(
    kit: kdbx.KdbxStore,
    registry: escrow.Registry,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_aws: AwsAccount,
) -> None:
    """The re-ask boundary is `masters.CredentialRejected` and nothing wider: no dashboard page fixes the network."""
    whole = whole_kit(kit, registry, monkeypatch, fake_aws)
    monkeypatch.setattr('getpass.getpass', _answers(console_seed(whole.dashboard)))
    _dashboard_unreachable(monkeypatch)

    with pytest.raises(requests.ConnectionError):
        _ = lifecycle.rotate(kit, _successor(tmp_path / 'successor.kdbx'), prompt=_refuse, registry=registry)

    assert not _unlocked(tmp_path / 'successor.kdbx').has(entries.SEEDS['cloudflare'].entry)


@needs_age
@pytest.mark.parametrize('stop', [EOFError, KeyboardInterrupt], ids=['end-of-input', 'ctrl-c'])
def test_stopping_at_the_paste_says_what_each_kit_holds(
    kit: kdbx.KdbxStore,
    registry: escrow.Registry,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stop: type[BaseException],
    fake_aws: AwsAccount,
) -> None:
    """Ctrl-C or end of input at the paste is the stop, and the error says where that leaves things.

    An empty paste is not: it is asked again, like a refused one. The rows
    before the console one have rotated and are in the successor; the console
    row itself and every row after it are not, and the same command with the
    same `--into` picks up at this row. The message is the only thing that
    tells the operator all of that -- and it arrives as the error the command
    prints, not as a traceback.
    """
    whole = whole_kit(kit, registry, monkeypatch, fake_aws)
    monkeypatch.setattr('getpass.getpass', _pastes(_wrong_template(whole.dashboard), '', stop))

    with pytest.raises(kdbx.KdbxError) as caught:
        _ = lifecycle.rotate(kit, _successor(tmp_path / 'successor.kdbx'), prompt=_refuse, registry=registry)

    successor = _unlocked(tmp_path / 'successor.kdbx')
    assert isinstance(caught.value.__cause__, stop)
    # What the successor holds: every row before the console one, and none
    # from it on.
    members = list(entries.SEEDS)
    console = next(member for member, seed in entries.SEEDS.items() if seed.console)
    held = [member for member in members if successor.has(entries.SEEDS[member].entry)]
    assert held == members[: members.index(console)]
    # And the error says so: the successor it wrote, the rows in it, and the
    # row it stopped at.
    message = str(caught.value)
    assert str(tmp_path / 'successor.kdbx') in message
    assert console in message
    assert all(member in message for member in held)
    # Before the row: rotated, with the OCI user's one key the successor's.
    assert successor.has(entries.SEEDS['recovery'].entry)
    assert whole.tenancy.identity.keys[whole.user_id] == [
        oci_iam.fingerprint(oci_iam.load_seed(successor, entries.SEEDS['oci'].entry).private_key)
    ]
    # The row itself and the one after it: untouched in both kits and at the platform.
    assert not successor.has(entries.SEEDS['cloudflare'].entry)
    assert not successor.has(entries.SEEDS['b2'].entry)
    assert whole.b2_api.named(b2.SEED.name) == [whole.b2_key]


class Interrupted(Exception):
    """The run died here: a crash, not a refusal, so nothing catches it."""


def _rows(store: kdbx.KdbxStore) -> dict[str, tuple[str, str]]:
    """Every seed row the store holds, by entry: its identifier and its secret (the OCI row's is its key file)."""
    rows: dict[str, tuple[str, str]] = {}
    for seed in entries.SEEDS.values():
        if not store.has(seed.entry):
            continue
        if seed.member == entries.OCI:
            secret = store.attachment(seed.entry, entries.OCI_KEY_ATTACHMENT).decode()
        else:
            secret = store.get(seed.entry)
        rows[seed.entry] = (store.get(seed.entry, attribute='UserName'), secret)
    return rows


def _oci_key(store: kdbx.KdbxStore) -> str:
    return oci_iam.fingerprint(oci_iam.load_seed(store, entries.SEEDS['oci'].entry).private_key)


def _interrupt_mid_rewrap(patch: pytest.MonkeyPatch, _successor: Path) -> None:
    """Dies after the re-wrap has written one ciphertext and before the next.

    One file is under the successor key and the other under the retired one,
    `escrow/RECIPIENTS` still names the retired key, and the successor holds
    the only copy of the key the first file opens with.
    """
    encrypted = age.encrypt
    written: list[str] = []

    def one_then_die(plaintext: str, recipients: list[str]) -> str:
        if written:
            raise Interrupted('the second ciphertext was never written')
        written.append(plaintext)
        return encrypted(plaintext, recipients)

    patch.setattr(age, 'encrypt', one_then_die)


def _interrupt_after_oci_store(patch: pytest.MonkeyPatch, successor: Path) -> None:
    """Dies once the successor's OCI row is stored and before the run signs as it to sweep.

    The user holds the predecessor and the successor both, and the successor
    kit holds the only private half of the second. The first listing of the
    user's keys after the row is stored is the sweep's.
    """
    listed = oci_iam.Iam.key_fingerprints

    def until_stored(iam: oci_iam.Iam, user_id: str) -> list[str]:
        if oci_iam.holds_seed(_unlocked(successor), entries.SEEDS['oci'].entry):
            raise Interrupted('died before the sweep as the successor')
        return listed(iam, user_id)

    patch.setattr(oci_iam.Iam, 'key_fingerprints', until_stored)


def _interrupt_after_b2_put(patch: pytest.MonkeyPatch, _successor: Path) -> None:
    """Dies once the successor's B2 row is stored and before the predecessor is deleted."""

    def die(*_args: Any, **_kwargs: Any) -> None:
        raise Interrupted('died before retiring the predecessor')

    patch.setattr(b2, 'retire_others', die)


def _interrupt_after_aws_put(patch: pytest.MonkeyPatch, _successor: Path) -> None:
    """Dies once the successor's AWS row is stored and before the predecessor is deleted."""

    def die(*_args: Any, **_kwargs: Any) -> None:
        raise Interrupted('died before retiring the predecessor')

    patch.setattr(aws, 'retire_others', die)


@dataclass(frozen=True)
class Interruption:
    """Where a first run dies, and which rows the successor holds when it has."""

    arrange: Callable[[pytest.MonkeyPatch, Path], None]
    held: tuple[str, ...]


INTERRUPTIONS: dict[str, Interruption] = {
    'mid-rewrap': Interruption(_interrupt_mid_rewrap, ('recovery',)),
    'after-oci-store': Interruption(_interrupt_after_oci_store, ('recovery', 'oci')),
    'at-cloudflare': Interruption(lambda patch, _successor: _dashboard_unreachable(patch), ('recovery', 'oci')),
    'after-b2-put': Interruption(_interrupt_after_b2_put, ('recovery', 'oci', 'cloudflare', 'b2')),
    'after-aws-put': Interruption(_interrupt_after_aws_put, ('recovery', 'oci', 'cloudflare', 'b2', 'aws')),
}


@needs_age
@pytest.mark.parametrize('interruption', list(INTERRUPTIONS), ids=list(INTERRUPTIONS))
def test_a_rotation_interrupted_at_any_row_resumes_into_the_same_successor(
    kit: kdbx.KdbxStore,
    registry: escrow.Registry,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    interruption: str,
    fake_aws: AwsAccount,
) -> None:
    """Re-running the same command with the same `--into` ends where a clean run ends.

    Whatever row the first run died at, the second opens the successor it was
    writing, finishes every row already in it -- the key it stored is the one
    the platform is left with, and nothing is minted or pasted a second time
    -- and rotates the rest. The retired kit is read and never written.
    """
    whole = whole_kit(kit, registry, monkeypatch, fake_aws)
    passphrase = escrow.generate(escrow.Vault.open(kit, registry), escrow.PASSPHRASE)
    _ = escrow.generate(escrow.Vault.open(kit, registry), escrow.CA)
    retired = kit.path.read_bytes()
    successor = _successor(tmp_path / 'successor.kdbx')

    with pytest.MonkeyPatch.context() as first_run, pytest.raises((Interrupted, requests.ConnectionError)):
        INTERRUPTIONS[interruption].arrange(first_run, successor.path)
        _ = lifecycle.rotate(kit, successor, prompt=_refuse, registry=registry)
    died_at = _unlocked(successor.path)
    stored = _rows(died_at)
    assert set(stored) == {entries.SEEDS[member].entry for member in INTERRUPTIONS[interruption].held}
    stored_oci = _oci_key(died_at) if entries.SEEDS['oci'].entry in stored else None
    visits_before = len(whole.console_visits)

    rotated = lifecycle.rotate(kit, successor, prompt=_refuse, registry=registry)

    resumed = _unlocked(successor.path)
    assert rotated == list(entries.SEEDS)
    # Every row the first run stored is the row the successor ends with.
    assert {entry: row for entry, row in _rows(resumed).items() if entry in stored} == stored
    # And each platform is left with exactly the successor's key.
    assert whole.tenancy.identity.keys[whole.user_id] == [_oci_key(resumed)]
    assert stored_oci is None or _oci_key(resumed) == stored_oci
    assert escrow.Vault.open(resumed, registry).recover(escrow.PASSPHRASE) == passphrase
    assert registry.recipients() == [age.recipient(resumed.get(escrow.RECOVERY_ENTRY))]
    assert whole.b2_api.named(b2.SEED.name) == [resumed.get(entries.SEEDS['b2'].entry, attribute='UserName')]
    assert whole.fake_aws.keys(aws.SEED_NAME) == [resumed.get(entries.SEEDS['aws'].entry, attribute='UserName')]
    # The console is visited by the second run only where the first run never
    # stored the token -- once, whether or not it had asked before dying.
    asked_again = entries.SEEDS['cloudflare'].entry not in stored
    assert len(whole.console_visits) == visits_before + (1 if asked_again else 0)
    assert kit.path.read_bytes() == retired


@needs_age
def test_a_completed_rotation_re_run_is_a_no_op_at_every_platform(
    kit: kdbx.KdbxStore,
    registry: escrow.Registry,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_aws: AwsAccount,
) -> None:
    whole = whole_kit(kit, registry, monkeypatch, fake_aws)
    passphrase = escrow.generate(escrow.Vault.open(kit, registry), escrow.PASSPHRASE)
    successor = _successor(tmp_path / 'successor.kdbx')
    _ = lifecycle.rotate(kit, successor, prompt=_refuse, registry=registry)
    done = _unlocked(successor.path)
    rows, oci_key, b2_calls = _rows(done), _oci_key(done), len(whole.b2_api.calls)

    rotated = lifecycle.rotate(kit, successor, prompt=_refuse, registry=registry)

    again = _unlocked(successor.path)
    assert rotated == list(entries.SEEDS)
    assert _rows(again) == rows
    assert whole.tenancy.identity.keys[whole.user_id] == [oci_key]
    assert whole.b2_api.named(b2.SEED.name) == [rows[entries.SEEDS['b2'].entry][0]]
    assert whole.fake_aws.keys(aws.SEED_NAME) == [rows[entries.SEEDS['aws'].entry][0]]
    assert 'b2_create_key' not in whole.b2_api.calls[b2_calls:]
    assert escrow.Vault.open(again, registry).recover(escrow.PASSPHRASE) == passphrase
    assert len(whole.console_visits) == 1


@needs_age
def test_the_pre_flight_reads_a_rotated_row_from_the_successor(
    kit: kdbx.KdbxStore,
    registry: escrow.Registry,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_aws: AwsAccount,
) -> None:
    """A row already rotated into the successor is checked as the successor holds it.

    B2's account is knowable only by authorizing as the seed, and once the
    row has rotated the retired kit's key is one the account refuses: a
    pre-flight reading it there would refuse a sound resume before the walk.
    """
    whole = whole_kit(kit, registry, monkeypatch, fake_aws)
    successor = _successor(tmp_path / 'successor.kdbx')
    _ = lifecycle.rotate(kit, successor, prompt=_refuse, only='b2', registry=registry)
    b2_key = _unlocked(successor.path).get(entries.SEEDS['b2'].entry, attribute='UserName')

    rotated = lifecycle.rotate(kit, successor, prompt=_refuse, registry=registry)

    assert rotated == list(entries.SEEDS)
    assert whole.b2_api.named(b2.SEED.name) == [b2_key]
    assert _unlocked(successor.path).get(entries.SEEDS['b2'].entry, attribute='UserName') == b2_key


def _not_this_kits_successor(which: str, kit: kdbx.KdbxStore, tmp_path: Path) -> Path:
    """An existing file that is not the successor `kit` was writing."""
    path = tmp_path / f'{which}.kdbx'
    match which:
        case 'the-kit-itself':
            return kit.path
        case 'a-copy':
            _ = shutil.copy(kit.path, path)
        case 'a-bootstrapped-kit':
            _ = lifecycle.bootstrap(
                kdbx.KdbxStore.create(path, PASSWORD),
                prompt=_refuse,
                only='recovery',
                registry=escrow.Registry.open(tmp_path / 'another-escrow'),
            )
        case 'another-kits-successor':
            kdbx.KdbxStore.create(path, PASSWORD).mark_successor_of(str(uuid4()))
        case _:  # pragma: no cover - the parametrization names each case
            raise AssertionError(which)
    return path


@needs_age
@pytest.mark.parametrize('which', ['the-kit-itself', 'a-copy', 'a-bootstrapped-kit', 'another-kits-successor'])
def test_an_existing_into_that_is_not_this_kits_successor_is_refused_before_anything(
    kit: kdbx.KdbxStore,
    registry: escrow.Registry,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    which: str,
    fake_aws: AwsAccount,
) -> None:
    """The successor file names its predecessor, and `--into` is refused where it names another (§4.2).

    The kit itself and a copy of it share one database identity; a kit
    `bootstrap` wrote carries no marker; a retired kit of this installation,
    or a successor written from some other kit, carries a marker naming a kit
    that is not this one. Each is refused before any key is retired or
    any console visit asked for, and the file is left byte for byte.
    """
    whole = whole_kit(kit, registry, monkeypatch, fake_aws)
    path = _not_this_kits_successor(which, kit, tmp_path)
    before = path.read_bytes()

    with pytest.raises(kdbx.KdbxError):
        _ = lifecycle.rotate(kit, _successor(path), prompt=_refuse, registry=registry)

    assert path.read_bytes() == before
    assert whole.tenancy.identity.keys[whole.user_id] == [whole.oci_key]
    assert whole.b2_api.named(b2.SEED.name) == [whole.b2_key]
    assert whole.console_visits == []
    assert _rows(kit) == _rows(_unlocked(kit.path))


@needs_age
def test_a_successor_that_died_before_its_first_row_is_resumed_from_that_row(
    kit: kdbx.KdbxStore,
    registry: escrow.Registry,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_aws: AwsAccount,
) -> None:
    # The marker is written at creation and before any row, so a successor
    # that exists and is empty is this kit's and the re-run starts at the top.
    whole = whole_kit(kit, registry, monkeypatch, fake_aws)
    successor = _successor(tmp_path / 'successor.kdbx')

    def die(*_args: Any, **_kwargs: Any) -> None:
        raise Interrupted('died before the first row')

    with pytest.MonkeyPatch.context() as first_run, pytest.raises(Interrupted):
        first_run.setattr(escrow, 'rotate_recovery', die)
        _ = lifecycle.rotate(kit, successor, prompt=_refuse, registry=registry)
    assert _unlocked(successor.path).entries() == []

    rotated = lifecycle.rotate(kit, successor, prompt=_refuse, registry=registry)

    resumed = _unlocked(successor.path)
    assert rotated == list(entries.SEEDS)
    assert whole.tenancy.identity.keys[whole.user_id] == [_oci_key(resumed)]
    assert whole.b2_api.named(b2.SEED.name) == [resumed.get(entries.SEEDS['b2'].entry, attribute='UserName')]
    assert len(whole.console_visits) == 1


@needs_age
def test_a_successor_whose_marker_was_never_written_is_refused_naming_kit_ls(
    kit: kdbx.KdbxStore,
    registry: escrow.Registry,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_aws: AwsAccount,
) -> None:
    # An existing file with no marker: the refusal says how to tell a
    # successor that died before its marker (empty; deleted by hand) from a
    # kit that is simply not this one's successor (rows).
    whole = whole_kit(kit, registry, monkeypatch, fake_aws)
    path = tmp_path / 'successor.kdbx'
    _ = kdbx.KdbxStore.create(path, PASSWORD)

    with pytest.raises(kdbx.KdbxError) as refused:
        _ = lifecycle.rotate(kit, _successor(path), prompt=_refuse, registry=registry)

    ((leaf, args),) = named_commands(str(refused.value))
    assert (args['kdbx'], leaf) == (path, ('kit', 'ls'))
    assert whole.tenancy.identity.keys[whole.user_id] == [whole.oci_key]
    assert whole.console_visits == []


def test_a_self_reproducing_family_with_no_account_check_is_refused_before_the_walk(kit: kdbx.KdbxStore) -> None:
    # A row of §2's shape whose platform can mint its successor, and whose
    # account check nobody has added to the pre-flight: refused by name, where
    # walking past it would let its rotation retire behind a refusal that
    # should have come first. A console-made row has nothing to check up
    # front and is passed through.
    minting = entries.Seed(
        member='example',
        title='Example minting seed',
        identifier='its key id',
        kind='minted',
        mints='a successor of its own class',
        mints_own_successor=True,
    )
    console_made = entries.Seed(
        member='pasted',
        title='Example console seed',
        identifier='the name the console shows it under',
        kind='console',
        mints='a successor of its own class',
        mints_own_successor=False,
        console='the provider console → API tokens → New token.',
    )

    with pytest.raises(kdbx.KdbxError):
        lifecycle.prove_account(kit, minting)
    lifecycle.prove_account(kit, console_made)


@needs_age
def test_the_environment_recovers_the_passphrase_and_reads_the_url(
    kit: kdbx.KdbxStore, registry: escrow.Registry, tmp_path: Path
) -> None:
    _ = lifecycle.bootstrap(kit, prompt=_refuse, only='recovery', registry=registry)
    passphrase = escrow.generate(escrow.Vault.open(kit, registry), escrow.PASSPHRASE)
    bundle = tmp_path / 'bundle'
    bundle.mkdir()
    _ = (bundle / 'backend-url').write_text('postgres://operator@192.0.2.10:5432/pulumi_state\n')

    found = lifecycle.environment(kit, bundle, registry)

    # The one place it exists outside its consumers is a committed ciphertext
    # nobody can open without the kit.
    assert found.stack_passphrase() == passphrase
    assert found.url is not None and found.url.startswith('postgres://operator@')


@needs_age
def test_a_missing_bundle_still_yields_the_passphrase(
    kit: kdbx.KdbxStore, registry: escrow.Registry, tmp_path: Path
) -> None:
    _ = lifecycle.bootstrap(kit, prompt=_refuse, only='recovery', registry=registry)
    _ = escrow.generate(escrow.Vault.open(kit, registry), escrow.PASSPHRASE)

    found = lifecycle.environment(kit, tmp_path / 'absent', registry)

    # The appliance not existing yet is the normal case during bring-up.
    assert found.stack_passphrase()
    assert found.url is None


@needs_age
def test_the_environment_unlocks_the_kit_at_the_first_stack_under_the_stack_passphrase_and_not_before(
    kit: kdbx.KdbxStore, registry: escrow.Registry, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Building it reads nothing; the first stack under the stack passphrase unlocks the kit, and only once."""
    _ = lifecycle.bootstrap(kit, prompt=_refuse, only='recovery', registry=registry)
    passphrase = escrow.generate(escrow.Vault.open(kit, registry), escrow.PASSPHRASE)
    asked: list[str] = []

    def getpass(prompt: str = '') -> str:
        asked.append(prompt)
        return PASSWORD

    monkeypatch.setattr('getpass.getpass', getpass)

    found = lifecycle.environment(kdbx.KdbxStore(path=kit.path), tmp_path / 'absent', registry)

    assert asked == []
    for name in pulumi_config.ON_STACK_PASSPHRASE:
        assert found.variables(name)[pulumi_config.PASSPHRASE_ENV] == passphrase, name
    assert len(asked) == 1


@pytest.fixture
def slots(credential_files: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """The chain's store and file layers, the case's own: no store, and the running checkout's slots under `tmp_path`.

    Nobody is at a terminal either, so a run the chain does not answer is
    refused rather than left at a prompt.
    """
    monkeypatch.setattr('sys.stdin', io.StringIO())
    with installed(fail_keyring.Keyring()):
        yield credential_files


@needs_age
def test_an_operator_stack_is_given_the_passphrase_the_chain_finds(
    kit: kdbx.KdbxStore, registry: escrow.Registry, tmp_path: Path, slots: Path
) -> None:
    """The `credentials` commands find the operator passphrase as the driver does, not by opening the escrow.

    The escrow holds a generation of its own here, different from the slot's,
    so a run that recovered it instead of asking the chain is told apart by
    the value.
    """
    _ = lifecycle.bootstrap(kit, prompt=_refuse, only='recovery', registry=registry)
    stack_passphrase = escrow.generate(escrow.Vault.open(kit, registry), escrow.PASSPHRASE)
    escrowed = escrow.generate(escrow.Vault.open(kit, registry), escrow.OPERATOR_PASSPHRASE)
    slots.mkdir(parents=True)
    _ = (slots / stack_environment.OPERATOR_PASSPHRASE_SLOT).write_text('from-the-slot\n')
    assert conventions.OPERATOR_STACKS, 'nothing to exercise: the census holds no operator stack'

    found = lifecycle.environment(kit, tmp_path / 'absent', registry)

    for stack in conventions.OPERATOR_STACKS:
        passphrase = found.variables(stack)[pulumi_config.PASSPHRASE_ENV]
        assert passphrase == 'from-the-slot'
        assert passphrase != escrowed
    # And every other stack is still on the stack passphrase.
    assert found.variables(conventions.STACK_NAMES.dns)[pulumi_config.PASSPHRASE_ENV] == stack_passphrase


@needs_age
def test_an_operator_stack_the_chain_does_not_answer_for_is_refused_naming_recover(
    kit: kdbx.KdbxStore, registry: escrow.Registry, tmp_path: Path, slots: Path
) -> None:
    """The escrow is the recovery path the refusal names, not a place a run reads from on its own.

    The escrow holds a generation, which is the state of every machine that
    holds the kit; the chain holds nothing, so the run is refused and told
    what fills it.
    """
    _ = lifecycle.bootstrap(kit, prompt=_refuse, only='recovery', registry=registry)
    _ = escrow.generate(escrow.Vault.open(kit, registry), escrow.PASSPHRASE)
    _ = escrow.generate(escrow.Vault.open(kit, registry), escrow.OPERATOR_PASSPHRASE)
    assert not slots.exists()

    found = lifecycle.environment(kit, tmp_path / 'absent', registry)

    assert conventions.OPERATOR_STACKS, 'nothing to exercise: the census holds no operator stack'
    for stack in conventions.OPERATOR_STACKS:
        with pytest.raises(pulumi_config.MachineRefused) as refusal:
            _ = found.variables(stack)
        assert ('derived', stack_environment.OPERATOR_PASSPHRASE_ROW, 'recover') in named_leaves(str(refusal.value))


@needs_age
def test_with_no_bundle_every_stack_in_the_backend_is_refused_and_no_committed_one(
    kit: kdbx.KdbxStore, registry: escrow.Registry, tmp_path: Path, slots: Path
) -> None:
    """Which stacks need the bundle is the census's to say: those whose state is in the backend, an operator stack's too.

    The same stacks are refused nothing with a bundle in place, so the bundle
    is all that separates the two runs.
    """
    _ = lifecycle.bootstrap(kit, prompt=_refuse, only='recovery', registry=registry)
    vault = escrow.Vault.open(kit, registry)
    for label in (escrow.PASSPHRASE, escrow.PHYSICAL_PASSPHRASE):
        _ = escrow.generate(vault, label)
    slots.mkdir(parents=True)
    _ = (slots / stack_environment.OPERATOR_PASSPHRASE_SLOT).write_text('from-the-slot\n')
    bundle = tmp_path / 'bundle'
    bundle.mkdir()
    _ = (bundle / 'backend-url').write_text('postgres://operator@192.0.2.10:5432/pulumi_state\n')
    absent = lifecycle.environment(kit, tmp_path / 'absent', registry)
    present = lifecycle.environment(kit, bundle, registry)
    names = set(conventions.STACK_NAMES)

    refused: set[str] = set()
    for name in names:
        pulumi_config.Stack(name=name, directory=tmp_path, environment=present).require_backend()
        try:
            pulumi_config.Stack(name=name, directory=tmp_path, environment=absent).require_backend()
        except pulumi_config.MachineRefused:
            refused.add(name)

    committed = {name for name in names if stack_environment.home(name) is conventions.StateHome.COMMITTED}
    in_backend = {name for name, where in conventions.OPERATOR_STACKS.items() if where is conventions.StateHome.BACKEND}
    assert committed, 'nothing to exercise: no stack keeps its state committed'
    assert in_backend, 'nothing to exercise: no operator stack keeps its state in the backend'
    assert refused == names - committed


@needs_age
def test_an_empty_backend_url_is_no_backend(kit: kdbx.KdbxStore, registry: escrow.Registry, tmp_path: Path) -> None:
    """A bundle whose URL file is empty names no backend, so it is refused as no bundle is, naming the file."""
    _ = lifecycle.bootstrap(kit, prompt=_refuse, only='recovery', registry=registry)
    _ = escrow.generate(escrow.Vault.open(kit, registry), escrow.PASSPHRASE)
    bundle = tmp_path / 'bundle'
    bundle.mkdir()
    _ = (bundle / 'backend-url').write_text('\n')
    found = lifecycle.environment(kit, bundle, registry)
    (name, *_) = (
        name
        for name in pulumi_config.ON_STACK_PASSPHRASE
        if stack_environment.home(name) is not conventions.StateHome.COMMITTED
    )

    assert found.url is None
    with pytest.raises(pulumi_config.MachineRefused) as refused:
        pulumi_config.Stack(name=name, directory=tmp_path, environment=found).require_backend()
    assert str(bundle / 'backend-url') in str(refused.value)


class _Terminal(io.StringIO):
    """Standard input that answers as a terminal does, so the chain's last layer asks."""

    def isatty(self) -> bool:
        return True


@needs_age
def test_a_command_asks_for_the_operator_passphrase_at_most_once(
    kit: kdbx.KdbxStore, registry: escrow.Registry, tmp_path: Path, slots: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every `pulumi` call a command makes builds its environment again; the chain is walked for the first alone.

    `Stack.env` is read once per `pulumi` call -- a `fill` makes three -- so a
    chain that ends at a prompt would otherwise ask on each of them, and each
    call would run under whatever was typed for it.
    """
    _ = lifecycle.bootstrap(kit, prompt=_refuse, only='recovery', registry=registry)
    _ = escrow.generate(escrow.Vault.open(kit, registry), escrow.PASSPHRASE)
    assert not slots.exists()
    monkeypatch.setattr('sys.stdin', _Terminal())
    asked: list[str] = []

    def typed(question: str) -> str:
        asked.append(question)
        return 'typed-at-the-terminal'

    monkeypatch.setattr('getpass.getpass', typed)
    assert conventions.OPERATOR_STACKS, 'nothing to exercise: the census holds no operator stack'
    stack = next(iter(conventions.OPERATOR_STACKS))

    found = lifecycle.environment(kit, tmp_path / 'absent', registry)
    given = [found.variables(stack)[pulumi_config.PASSPHRASE_ENV] for _ in range(3)]

    assert given == ['typed-at-the-terminal'] * 3
    assert len(asked) == 1


def test_a_kit_with_no_recovery_key_is_refused_the_same_way_for_every_stack_that_needs_it(
    kit: kdbx.KdbxStore, registry: escrow.Registry, tmp_path: Path
) -> None:
    """`physical` and a stack under the stack passphrase meet one refusal, which `derived sync` treats as one."""
    found = lifecycle.environment(kit, tmp_path / 'absent', registry)

    for name in (pulumi_config.PHYSICAL, pulumi_config.ON_STACK_PASSPHRASE[0]):
        with pytest.raises(escrow.EscrowError):
            _ = found.variables(name)


@needs_age
def test_physical_is_given_its_own_passphrase_recovered_with_the_kit(
    kit: kdbx.KdbxStore, registry: escrow.Registry, tmp_path: Path
) -> None:
    """`physical` opens under the newest generation of its own label, and no other stack does.

    Recovered only when `physical` is asked for and at most once, as the
    operator passphrase is found: a command that writes three keys into the
    stack builds its environment three times.
    """
    _ = lifecycle.bootstrap(kit, prompt=_refuse, only='recovery', registry=registry)
    stack_passphrase = escrow.generate(escrow.Vault.open(kit, registry), escrow.PASSPHRASE)
    _ = escrow.generate(escrow.Vault.open(kit, registry), escrow.PHYSICAL_PASSPHRASE)
    newest = escrow.generate(escrow.Vault.open(kit, registry), escrow.PHYSICAL_PASSPHRASE)

    found = lifecycle.environment(kit, tmp_path / 'absent', registry)
    given = [found.variables(pulumi_config.PHYSICAL)[pulumi_config.PASSPHRASE_ENV] for _ in range(3)]

    assert given == [newest] * 3
    assert newest != stack_passphrase
    assert found.variables(conventions.STACK_NAMES.dns)[pulumi_config.PASSPHRASE_ENV] == stack_passphrase


@needs_age
def test_physical_with_nothing_escrowed_is_refused_naming_the_command_that_files_it(
    kit: kdbx.KdbxStore, registry: escrow.Registry, tmp_path: Path
) -> None:
    """A kit with no generation of `physical`'s passphrase refuses that stack and only that stack.

    And never by handing it the stack passphrase, which every Environment a
    pull request can reach holds.
    """
    _ = lifecycle.bootstrap(kit, prompt=_refuse, only='recovery', registry=registry)
    stack_passphrase = escrow.generate(escrow.Vault.open(kit, registry), escrow.PASSPHRASE)

    found = lifecycle.environment(kit, tmp_path / 'absent', registry)

    assert found.variables(conventions.STACK_NAMES.dns)[pulumi_config.PASSPHRASE_ENV] == stack_passphrase
    with pytest.raises(pulumi_config.MachineRefused) as refusal:
        _ = found.variables(pulumi_config.PHYSICAL)
    assert ('derived', pulumi_config.PHYSICAL_ROW, 'generate') in named_leaves(str(refusal.value))


#: A kubeconfig `physical`'s state exports, standing in for the cluster's credential; no tool reads it.
KUBECONFIG = 'apiVersion: v1\nkind: Config\n'


def _physical_state(given: list[str]) -> pulumi_cli.Runner:
    """A `pulumi` holding `physical`'s state and a kubeconfig in it: each run's passphrase is appended to `given`."""

    def run(args: Sequence[str], *, cwd: Path, env: Mapping[str, str], stdin: str | None) -> str:
        _ = cwd, stdin
        given.append(env[pulumi_config.PASSPHRASE_ENV])
        match list(args):
            case ['stack', 'ls', '--json']:
                return json.dumps([{'name': pulumi_config.PHYSICAL}])
            case ['stack', 'output', '--json', '--show-secrets', '--stack', pulumi_config.PHYSICAL]:
                return json.dumps({conventions.PHYSICAL_OUTPUTS.kubeconfig: KUBECONFIG})
            case unknown:  # pragma: no cover - a run reading `physical`'s state makes no other
                raise AssertionError(f'unexpected pulumi invocation {unknown}')

    return run


def _write_slot(slots: Path, name: str, content: str | None) -> None:
    """The workstation slot `name` holding `content`; None leaves it absent."""
    if content is None:
        return
    slots.mkdir(parents=True, exist_ok=True)
    _ = (slots / name).write_text(content)


@dataclass(frozen=True)
class Slotted:
    """An escrowed passphrase a `credentials` run reads from its workstation slot ahead of the kit."""

    label: str
    #: The slot's name under `.credentials/`.
    slot: str
    #: A stack whose runs are given it, its state in the backend.
    stack: str
    #: The command that moves the stacks under it onto its newest generation.
    re_encrypt: Callable[[kdbx.KdbxStore, Path, escrow.Registry], object]


SLOTTED = [
    Slotted(escrow.PASSPHRASE, workstation.PASSPHRASE, conventions.STACK_NAMES.k8s_base, lifecycle.re_encrypt_stacks),
    Slotted(
        escrow.PHYSICAL_PASSPHRASE,
        workstation.PHYSICAL_PASSPHRASE,
        pulumi_config.PHYSICAL,
        lifecycle.re_encrypt_physical,
    ),
]
SLOTTED_IDS = [escrow.row_name(slotted.label) for slotted in SLOTTED]


def _file_every_passphrase(kit: kdbx.KdbxStore, registry: escrow.Registry, label: str) -> tuple[str, str]:
    """The recovery key, a generation of every slotted label, and a second of `label`: its earlier and newest."""
    _ = lifecycle.bootstrap(kit, prompt=_refuse, only='recovery', registry=registry)
    vault = escrow.Vault.open(kit, registry)
    for other in SLOTTED:
        if other.label != label:
            _ = escrow.generate(vault, other.label)
    return escrow.generate(vault, label), escrow.generate(vault, label)


@needs_age
def test_physical_is_read_under_its_workstation_slot_and_the_kit_is_never_unlocked(
    kit: kdbx.KdbxStore, registry: escrow.Registry, tmp_path: Path, slots: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A step that reaches `physical` alone: reading the cluster's kubeconfig out of its state.

    The kit is handed in locked and every prompt fails the case, so a run that
    opened the escrow would stop at the master password. The escrow holds a
    generation of its own, different from the slot's, so a run given the
    recovered one is told apart by the value too.
    """
    _ = lifecycle.bootstrap(kit, prompt=_refuse, only='recovery', registry=registry)
    escrowed = escrow.generate(escrow.Vault.open(kit, registry), escrow.PHYSICAL_PASSPHRASE)
    _write_slot(slots, workstation.PHYSICAL_PASSPHRASE, 'from-the-slot\n')
    _unasked(monkeypatch)
    given: list[str] = []
    found = lifecycle.environment(kdbx.KdbxStore(path=kit.path), _with_a_bundle(tmp_path), registry)
    physical = pulumi_config.Stack(
        name=pulumi_config.PHYSICAL, directory=tmp_path, environment=found, run=_physical_state(given)
    )

    assert sealing.cluster_kubeconfig(physical) == KUBECONFIG
    assert given and set(given) == {'from-the-slot'}
    assert escrowed != 'from-the-slot'


@needs_age
def test_every_stack_under_the_stack_passphrase_is_given_its_workstation_slot_and_the_kit_is_never_unlocked(
    kit: kdbx.KdbxStore, registry: escrow.Registry, tmp_path: Path, slots: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stack passphrase from its slot, as `physical`'s is: the kit handed in locked, and every prompt failing the case.

    The escrow holds a generation of its own, different from the slot's.
    """
    _ = lifecycle.bootstrap(kit, prompt=_refuse, only='recovery', registry=registry)
    escrowed = escrow.generate(escrow.Vault.open(kit, registry), escrow.PASSPHRASE)
    _write_slot(slots, workstation.PASSPHRASE, 'from-the-slot\n')
    _unasked(monkeypatch)

    found = lifecycle.environment(kdbx.KdbxStore(path=kit.path), tmp_path / 'absent', registry)

    for name in pulumi_config.ON_STACK_PASSPHRASE:
        assert found.variables(name)[pulumi_config.PASSPHRASE_ENV] == 'from-the-slot', name
    assert escrowed != 'from-the-slot'


@needs_age
@pytest.mark.parametrize('slotted', SLOTTED, ids=SLOTTED_IDS)
@pytest.mark.parametrize('slot', [None, '', ' \n'], ids=['absent', 'empty', 'blank'])
def test_a_slot_holding_no_passphrase_gives_way_to_the_newest_generation_recovered_with_the_kit(
    kit: kdbx.KdbxStore,
    registry: escrow.Registry,
    tmp_path: Path,
    slots: Path,
    monkeypatch: pytest.MonkeyPatch,
    slotted: Slotted,
    slot: str | None,
) -> None:
    """On a machine whose slot holds no passphrase the kit is unlocked once, and the newest generation is given."""
    _, newest = _file_every_passphrase(kit, registry, slotted.label)
    _write_slot(slots, slotted.slot, slot)
    asked: list[str] = []

    def getpass(prompt: str = '') -> str:
        asked.append(prompt)
        return PASSWORD

    monkeypatch.setattr('getpass.getpass', getpass)

    found = lifecycle.environment(kdbx.KdbxStore(path=kit.path), tmp_path / 'absent', registry)

    assert [found.variables(slotted.stack)[pulumi_config.PASSPHRASE_ENV] for _ in range(2)] == [newest] * 2
    assert len(asked) == 1


@pytest.mark.parametrize('slotted', SLOTTED, ids=SLOTTED_IDS)
def test_a_slot_that_cannot_be_read_is_refused_rather_than_passed_over_for_the_kit(
    kit: kdbx.KdbxStore,
    registry: escrow.Registry,
    tmp_path: Path,
    slots: Path,
    monkeypatch: pytest.MonkeyPatch,
    slotted: Slotted,
) -> None:
    """A slot that is there is the one meant: one that cannot be read refuses its stacks by its path, and asks for nothing."""
    unreadable = slots / slotted.slot
    unreadable.mkdir(parents=True)
    _unasked(monkeypatch)

    found = lifecycle.environment(kdbx.KdbxStore(path=kit.path), tmp_path / 'absent', registry)

    with pytest.raises(pulumi_config.MachineRefused) as refused:
        _ = found.variables(slotted.stack)
    assert str(unreadable) in str(refused.value)


@needs_age
@pytest.mark.parametrize('slot_holds_newest', [False, True], ids=['no-slot', 'slot'])
def test_physical_is_moved_from_the_stack_passphrase_or_an_earlier_generation_of_its_own(
    kit: kdbx.KdbxStore,
    registry: escrow.Registry,
    tmp_path: Path,
    slots: Path,
    monkeypatch: pytest.MonkeyPatch,
    slot_holds_newest: bool,
) -> None:
    """What `re-encrypt` may find the stack under: the stack passphrase first, then its own generations, newest first.

    The newest generation is what it is moved onto, so it is never among them,
    whether the workstation slot gives it or the kit does.
    """
    _ = lifecycle.bootstrap(kit, prompt=_refuse, only='recovery', registry=registry)
    stack_passphrase = escrow.generate(escrow.Vault.open(kit, registry), escrow.PASSPHRASE)
    first, second, newest = (
        escrow.generate(escrow.Vault.open(kit, registry), escrow.PHYSICAL_PASSPHRASE) for _ in range(3)
    )
    _write_slot(slots, workstation.PHYSICAL_PASSPHRASE, newest if slot_holds_newest else None)
    seen: list[tuple[str, Sequence[str], str]] = []

    def moved(stack: pulumi_config.Stack, *, former: Sequence[str]) -> bool:
        seen.append((stack.name, former, stack.env[pulumi_config.PASSPHRASE_ENV]))
        return True

    monkeypatch.setattr(pulumi_config.Stack, 're_encrypt', moved)
    monkeypatch.setattr(pulumi_config, 'project_dir', lambda: tmp_path)

    assert lifecycle.re_encrypt_physical(kit, tmp_path / 'absent', registry)
    assert seen == [(pulumi_config.PHYSICAL, [stack_passphrase, second, first], newest)]


@needs_age
@pytest.mark.parametrize('slotted', SLOTTED, ids=SLOTTED_IDS)
def test_re_encrypting_under_a_slot_behind_the_escrow_is_refused_naming_recover(
    kit: kdbx.KdbxStore,
    registry: escrow.Registry,
    tmp_path: Path,
    slots: Path,
    monkeypatch: pytest.MonkeyPatch,
    slotted: Slotted,
) -> None:
    """A slot holding an earlier generation, as one left behind by a rotation filed elsewhere does: nothing is moved.

    Moved under it, the stacks would land on that generation while `derived
    sync` pushes the newest into their Environments.
    """
    earlier, _ = _file_every_passphrase(kit, registry, slotted.label)
    _write_slot(slots, slotted.slot, earlier)
    started = _recording_pulumi(monkeypatch)

    with pytest.raises(pulumi_config.MachineRefused) as refused:
        _ = slotted.re_encrypt(kit, _with_a_bundle(tmp_path), registry)

    assert ('derived', escrow.row_name(slotted.label), 'recover') in named_leaves(str(refused.value))
    assert started == []


def _incorrect_passphrase(args: Sequence[str], *, cwd: Path, env: Mapping[str, str], stdin: str | None) -> str:
    """A `pulumi` refusing every run as the real one refuses a passphrase the stack file's salt does not verify."""
    _ = cwd, env, stdin
    raise pulumi_config.SlotRefused(f'`pulumi {" ".join(args)}` failed: error: incorrect passphrase')


@pytest.mark.parametrize('slotted', SLOTTED, ids=SLOTTED_IDS)
def test_a_passphrase_from_a_slot_that_pulumi_refuses_names_the_command_that_writes_the_newest(
    kit: kdbx.KdbxStore,
    registry: escrow.Registry,
    tmp_path: Path,
    slots: Path,
    monkeypatch: pytest.MonkeyPatch,
    slotted: Slotted,
) -> None:
    """A slot written before a rotation filed elsewhere: the run is refused as this machine's, naming the slot and `recover`."""
    for other in SLOTTED:
        _write_slot(slots, other.slot, f'{other.slot}-held-here\n')
    _unasked(monkeypatch)
    found = lifecycle.environment(kdbx.KdbxStore(path=kit.path), _with_a_bundle(tmp_path), registry)
    stack = pulumi_config.Stack(name=slotted.stack, directory=tmp_path, environment=found, run=_incorrect_passphrase)

    with pytest.raises(pulumi_config.MachineRefused) as refused:
        _ = stack.get('aKey')

    assert 'incorrect passphrase' in str(refused.value)
    assert str(slots / slotted.slot) in str(refused.value)
    assert named_leaves(str(refused.value)) == [('derived', escrow.row_name(slotted.label), 'recover')]


@needs_age
@pytest.mark.parametrize('slotted', SLOTTED, ids=SLOTTED_IDS)
def test_a_passphrase_recovered_with_the_kit_that_pulumi_refuses_is_refused_as_pulumi_said(
    kit: kdbx.KdbxStore,
    registry: escrow.Registry,
    tmp_path: Path,
    slots: Path,
    slotted: Slotted,
) -> None:
    """No slot gave it, so no slot's command is named: the refusal is `pulumi`'s own."""
    _ = _file_every_passphrase(kit, registry, slotted.label)
    assert not slots.exists()
    found = lifecycle.environment(kit, _with_a_bundle(tmp_path), registry)
    stack = pulumi_config.Stack(name=slotted.stack, directory=tmp_path, environment=found, run=_incorrect_passphrase)

    with pytest.raises(pulumi_config.SlotRefused) as refused:
        _ = stack.get('aKey')

    assert not isinstance(refused.value, pulumi_config.MachineRefused)
    assert named_leaves(str(refused.value)) == []


@needs_age
@pytest.mark.parametrize('slot_holds_newest', [False, True], ids=['no-slot', 'slot'])
def test_the_stacks_under_the_stack_passphrase_are_moved_from_its_earlier_generations(
    kit: kdbx.KdbxStore,
    registry: escrow.Registry,
    tmp_path: Path,
    slots: Path,
    monkeypatch: pytest.MonkeyPatch,
    slot_holds_newest: bool,
) -> None:
    """What `pulumi-passphrase re-encrypt` hands the move: the newest generation, and every earlier one, newest first.

    The newest is what the environment gives the stacks, whether the
    workstation slot gives it or the kit does, so it is never among the
    passphrases a stack may be moved from, and `physical`'s own passphrase is
    not among them either.
    """
    _ = lifecycle.bootstrap(kit, prompt=_refuse, only='recovery', registry=registry)
    first, second, newest = (escrow.generate(escrow.Vault.open(kit, registry), escrow.PASSPHRASE) for _ in range(3))
    _write_slot(slots, workstation.PASSPHRASE, newest if slot_holds_newest else None)
    seen: list[tuple[str | None, Sequence[str]]] = []

    def moving(environment: pulumi_config.BackendEnvironment, *, former: Sequence[str]) -> list[str]:
        seen.append((environment.stack_passphrase(), former))
        return list(pulumi_config.ON_STACK_PASSPHRASE)

    monkeypatch.setattr(pulumi_config, 're_encrypt_on_stack_passphrase', moving)

    assert lifecycle.re_encrypt_stacks(kit, tmp_path / 'absent', registry) == list(pulumi_config.ON_STACK_PASSPHRASE)
    assert seen == [(newest, [second, first])]


# -- with no client bundle, no command starts `pulumi` ------------------------
#
# A `pulumi` run started with no `PULUMI_BACKEND_URL` of its own does not
# refuse: a run against a stack that is no operator stack lays its variables
# over the caller's environment (`pulumi_config.Stack`), so it answers from
# whatever backend that names, under `mise x` the shell's own export; an
# operator stack's run, and any run whose caller names none, answers from the
# CLI's stored login. So each command that reaches a stack whose state is in
# the backend is run here on the environment a `credentials` run builds on a
# machine with no client bundle, every passphrase recoverable, with a backend
# the caller's environment names and a runner in place of the CLI that
# records which backend each run would have answered from. The runner is
# `kluster.lib.pulumi_cli`'s, beneath every `pulumi` run this package makes,
# so no case can reach the pinned CLI with the placeholder: `pulumi` is never
# started, and the refusal names the bundle directory looked in.

#: A backend the caller's environment names, which no run here may answer from.
CALLERS_BACKEND = 'postgres://the-callers-backend.invalid/pulumi_state'


@dataclass(frozen=True)
class NoBundle:
    """A machine with no client bundle: where one was looked for, what a run builds, and every `pulumi` started."""

    bundle_dir: Path
    environment: pulumi_config.BackendEnvironment
    #: Each run's arguments, and the backend it would have answered from.
    started: list[tuple[list[str], str | None]]

    def stack(self, name: str) -> pulumi_config.Stack:
        """`name`, opened the way a command opens it: under the run's environment, with the default runner."""
        return pulumi_config.Stack(name=name, directory=pulumi_config.project_dir(), environment=self.environment)

    def refused(self, refusal: BaseException) -> None:
        """`refusal` is the backend's, naming the bundle directory, and no `pulumi` ran."""
        assert self.started == []
        assert isinstance(refusal, pulumi_config.MachineRefused)
        assert str(self.bundle_dir) in str(refusal)


@pytest.fixture
def no_bundle(
    kit: kdbx.KdbxStore, registry: escrow.Registry, tmp_path: Path, slots: Path, monkeypatch: pytest.MonkeyPatch
) -> NoBundle:
    """The escrow holds the stack passphrase and `physical`'s, the chain the operator passphrase, and there is no bundle.

    So a refusal can only be the backend's.
    """
    _escrow_the_stack_passphrases(kit, registry)
    slots.mkdir(parents=True)
    _ = (slots / stack_environment.OPERATOR_PASSPHRASE_SLOT).write_text('from-the-slot\n')
    monkeypatch.setenv(pulumi_config.BACKEND_URL_ENV, CALLERS_BACKEND)
    started = _recording_pulumi(monkeypatch)
    bundle_dir = tmp_path / 'no-bundle'
    return NoBundle(
        bundle_dir=bundle_dir, environment=lifecycle.environment(kit, bundle_dir, registry), started=started
    )


def _escrow_the_stack_passphrases(kit: kdbx.KdbxStore, registry: escrow.Registry) -> None:
    """The kit's recovery key, and the stack passphrase and `physical`'s escrowed under it: every passphrase but the operator's."""
    _ = lifecycle.bootstrap(kit, prompt=_refuse, only='recovery', registry=registry)
    vault = escrow.Vault.open(kit, registry)
    for label in (escrow.PASSPHRASE, escrow.PHYSICAL_PASSPHRASE):
        _ = escrow.generate(vault, label)


def _recording_pulumi(monkeypatch: pytest.MonkeyPatch) -> list[tuple[list[str], str | None]]:
    """`pulumi_cli.run_pulumi` replaced for the case: each run's arguments, and the backend it would have answered from."""
    started: list[tuple[list[str], str | None]] = []

    def run(
        args: Sequence[str], *, cwd: Path, env: Mapping[str, str], stdin: str | None, timeout: float | None = None
    ) -> str:
        _ = cwd, stdin, timeout
        # What `pulumi_cli.run_pulumi` would start the process with.
        started.append((list(args), env.get(pulumi_config.BACKEND_URL_ENV)))
        return ''

    monkeypatch.setattr(pulumi_cli, 'run_pulumi', run)
    return started


class _Unread(io.StringIO):
    """Standard input as a pipe that fails the case when it is read: nothing is to be piped in."""

    def read(self, size: int | None = -1, /) -> str:
        raise AssertionError(f'standard input was read ({size}) for a value nothing was to ask for')


def _unasked(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every hidden prompt and every read of standard input fails the case, as `_refuse` does the plain prompt.

    Nothing is to be asked for.
    """
    monkeypatch.setattr('getpass.getpass', _refuse)
    monkeypatch.setattr('sys.stdin', _Unread())


def _unprinted(device: devices.Device | devices.SealedRecord, caplog: pytest.LogCaptureFixture) -> None:
    """None of `device`'s console steps reached the log."""
    steps = [line.strip() for line in device.console.splitlines() if line.strip()]
    assert steps, f'nothing to exercise: {device.member} has no console steps'
    for step in steps:
        assert step not in caplog.text


def _sync_context(machine: NoBundle, kit: kdbx.KdbxStore, registry: escrow.Registry) -> slot_map.Context:
    """What `derived sync` may reach for, opened by the command's own `cli._sync_context`.

    The forge among it: its admin token is read out of the `github` stack the
    context opens, so a walk refused there is refused as the command's is.
    """
    command = cli._Context(  # pyright: ignore[reportPrivateUsage]
        argparse.Namespace(bundle_dir=machine.bundle_dir, escrow=registry.root)
    )
    # The fixture's kit, unlocked already, where the command opens the one it is pointed at.
    command.kit = kit
    return cli._sync_context(command)  # pyright: ignore[reportPrivateUsage]


def test_derived_sync_with_no_kit_named_is_refused_before_its_walk_starts(monkeypatch: pytest.MonkeyPatch) -> None:
    """The refusal is raised where the walk's context is made, so it comes once, ahead of any row."""
    monkeypatch.delenv(kdbx.PATH_ENV, raising=False)
    command = cli._Context(argparse.Namespace(kdbx=None))  # pyright: ignore[reportPrivateUsage]

    with pytest.raises(kdbx.KdbxError, match='no kit named'):
        _ = cli._sync_context(command)  # pyright: ignore[reportPrivateUsage]


#: The rows a `derived sync --only <row>` reads or writes a stack for: a state
#: read, or a copy into a stack's configuration, of a row with a slot to fill
#: (one with none is refused before anything is read). Read off the map, so a
#: row added to it is covered here.
REACHING_A_STACK = tuple(
    name
    for name, row in slot_map.ROWS.items()
    if (row.sinks or row.config_sinks) and (row.config_sinks or isinstance(row.source, slot_map.StateRead))
)


@needs_age
@pytest.mark.parametrize('only', REACHING_A_STACK)
def test_derived_sync_of_a_row_on_a_machine_with_no_bundle_starts_no_pulumi(
    no_bundle: NoBundle, kit: kdbx.KdbxStore, registry: escrow.Registry, only: str
) -> None:
    with pytest.raises(pulumi_config.MachineRefused) as refused:
        _ = slot_map.sync(_sync_context(no_bundle, kit, registry), only=only)

    no_bundle.refused(refused.value)


@needs_age
def test_derived_sync_of_the_whole_map_on_a_machine_with_no_bundle_starts_no_pulumi(
    no_bundle: NoBundle, kit: kdbx.KdbxStore, registry: escrow.Registry
) -> None:
    """The bare form: refused at the first stack a row reaches, the `github` stack's admin token among them."""
    with pytest.raises(pulumi_config.MachineRefused) as refused:
        _ = slot_map.sync(_sync_context(no_bundle, kit, registry))

    no_bundle.refused(refused.value)


@needs_age
@pytest.mark.parametrize('member', [member for member, device in devices.DEVICES.items() if device.sealed is None])
def test_recording_a_row_with_no_seal_on_a_machine_with_no_bundle_is_refused_before_its_console_steps(
    no_bundle: NoBundle, member: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """`derived <row> record`: refused before the operator is sent to make the credential, and no `pulumi` started.

    The row's own stack is created where the backend has none, which needs the
    backend too; and the console steps have the operator make a credential
    the console shows once, so a refusal after them leaves it made and in no
    slot.
    """
    device = devices.DEVICES[member]
    _unasked(monkeypatch)

    with pytest.raises(pulumi_config.MachineRefused) as refused:
        _ = devices.deliver(device, stack=no_bundle.stack(device.stack), prompt=_refuse)

    no_bundle.refused(refused.value)
    _unprinted(device, caplog)


@needs_age
def test_reading_the_admin_token_on_a_machine_with_no_bundle_starts_no_pulumi(no_bundle: NoBundle) -> None:
    """`devices.borrow`, ahead of every command that pushes a GitHub secret, lets the refusal through as it is.

    Not dressed as a token the stack does not hold, which would send the
    operator to `github-admin record`.
    """
    admin = devices.DEVICES[devices.GITHUB_ADMIN]

    with pytest.raises(pulumi_config.MachineRefused) as refused:
        _ = devices.borrow(admin, stack=no_bundle.stack(admin.stack))

    no_bundle.refused(refused.value)


@needs_age
@pytest.mark.parametrize('member', [member for member, device in devices.DEVICES.items() if device.sealed is not None])
def test_sealing_a_recorded_row_on_a_machine_with_no_bundle_starts_no_pulumi(no_bundle: NoBundle, member: str) -> None:
    """`derived <row> seal` lets the refusal through as it is, not dressed as a value nobody recorded."""
    device = devices.DEVICES[member]

    def unreached(args: Sequence[str], *, stdin: str | None) -> str:
        raise AssertionError(f'kubeseal was started ({args}) for a value nothing read')

    sealer = sealing.Sealer(open_stack=no_bundle.stack, run=unreached)

    with pytest.raises(pulumi_config.MachineRefused) as refused:
        devices.seal(device, stack=no_bundle.stack(device.stack), sealer=sealer)

    no_bundle.refused(refused.value)


@needs_age
def test_re_encrypting_physical_on_a_machine_with_no_bundle_starts_no_pulumi(
    no_bundle: NoBundle, kit: kdbx.KdbxStore, registry: escrow.Registry
) -> None:
    """`derived physical-passphrase re-encrypt`, which would otherwise move whatever `physical` the caller's backend holds."""
    with pytest.raises(pulumi_config.MachineRefused) as refused:
        _ = lifecycle.re_encrypt_physical(kit, no_bundle.bundle_dir, registry)

    no_bundle.refused(refused.value)


@needs_age
def test_re_encrypting_the_stacks_on_the_stack_passphrase_on_a_machine_with_no_bundle_starts_no_pulumi(
    no_bundle: NoBundle, kit: kdbx.KdbxStore, registry: escrow.Registry
) -> None:
    """`derived pulumi-passphrase re-encrypt`, refused at the first stack it would move."""
    with pytest.raises(pulumi_config.MachineRefused) as refused:
        _ = lifecycle.re_encrypt_stacks(kit, no_bundle.bundle_dir, registry)

    no_bundle.refused(refused.value)


# -- `derived <row> record` finds its stack before it prints the console steps -
#
# The steps send the operator to a console that shows the credential once, so
# whatever would refuse the fill -- no backend to reach the stack in, no stack
# there, no passphrase that opens it -- refuses before them
# (`devices.deliver`), on the environment a `credentials` run builds.


@needs_age
def test_recording_the_admin_token_with_no_operator_passphrase_is_refused_before_its_console_steps(
    kit: kdbx.KdbxStore,
    registry: escrow.Registry,
    tmp_path: Path,
    slots: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """`derived github-admin record` on a machine the operator passphrase is not on, with a bundle in place.

    So the refusal can only be the passphrase's: the escrow holds every other
    one, and the chain holds nothing for the `github` stack.
    """
    _escrow_the_stack_passphrases(kit, registry)
    assert not slots.exists()
    bundle = tmp_path / 'bundle'
    bundle.mkdir()
    _ = (bundle / 'backend-url').write_text('postgres://operator@192.0.2.10:5432/pulumi_state\n')
    started = _recording_pulumi(monkeypatch)
    admin = devices.DEVICES[devices.GITHUB_ADMIN]
    stack = pulumi_config.Stack(
        name=admin.stack,
        directory=pulumi_config.project_dir(),
        environment=lifecycle.environment(kit, bundle, registry),
    )
    _unasked(monkeypatch)

    with pytest.raises(pulumi_config.MachineRefused) as refused:
        _ = devices.deliver(admin, stack=stack, prompt=_refuse)

    assert ('derived', stack_environment.OPERATOR_PASSPHRASE_ROW, 'recover') in named_leaves(str(refused.value))
    assert started == []
    _unprinted(admin, caplog)


@needs_age
@pytest.mark.parametrize(
    'backend',
    [
        pytest.param(RecordedPulumi(), id='a-backend-owed-a-restore'),
        pytest.param(
            RecordedPulumi(stacks=[pulumi_config.PHYSICAL], salted_under='another-generation'),
            id='a-passphrase-of-another-generation',
        ),
    ],
)
def test_recording_a_row_into_a_stack_that_cannot_take_it_is_refused_before_its_console_steps(
    kit: kdbx.KdbxStore,
    registry: escrow.Registry,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    backend: RecordedPulumi,
) -> None:
    """The backend answers and a passphrase is found: what is missing is the stack, or the passphrase it is under."""
    _escrow_the_stack_passphrases(kit, registry)
    device = devices.DEVICES['unifi']
    stack = pulumi_config.Stack(
        name=device.stack,
        directory=pulumi_config.project_dir(),
        environment=lifecycle.environment(kit, _with_a_bundle(tmp_path), registry),
        run=backend,
    )
    _unasked(monkeypatch)

    with pytest.raises(pulumi_config.SlotRefused):
        _ = devices.deliver(device, stack=stack, prompt=_refuse)

    _unprinted(device, caplog)


# -- a sealed row finds its declaring stack first -----------------------------
#
# The stack the sealed copy is written into is not the row's own -- `k8s-base`
# for the session password and alertmanager's webhook, `apps` for the DKIM
# key -- and it is found before the console steps too (`sealing.Sealer.stack`),
# and before a drawn row draws anything, on the environment a `credentials` run
# builds.

#: Every row sealed to the cluster by its `record` or its `generate`: the
#: device row whose configuration is sealed too, and the rows whose seal is
#: the whole delivery.
SEALED_ROWS = (
    *(member for member, device in devices.DEVICES.items() if device.sealed is not None),
    *devices.SEALED_RECORDS,
    *devices.SEALED_DRAWS,
)


def _sealed_row(member: str) -> devices.Device | devices.SealedRecord | devices.SealedDraw:
    if member in devices.DEVICES:
        return devices.DEVICES[member]
    return devices.SEALED_RECORDS[member] if member in devices.SEALED_RECORDS else devices.SEALED_DRAWS[member]


def _undrawn() -> Mapping[str, str]:
    """A draw that fails the case if it runs: the declaring stack was refused, so there is nothing to seal."""
    raise AssertionError('a value was drawn before the declaring stack was found')


def _unshown(member: str, caplog: pytest.LogCaptureFixture) -> None:
    """None of the row's console steps reached the log, for a row that has any."""
    row = _sealed_row(member)
    if not isinstance(row, devices.SealedDraw):
        _unprinted(row, caplog)


def _kubeseal_unstarted(args: Sequence[str], *, stdin: str | None) -> str:
    """A `kubeseal` that fails the case if it is started: nothing was asked for, so there is nothing to seal."""
    _ = stdin
    raise AssertionError(f'kubeseal was started ({args}) before the declaring stack was found')


def _record_sealed_row(member: str, *, open_stack: Callable[[str], pulumi_config.Stack]) -> None:
    """`derived <member> record`, or `generate` for a drawn row, as the command runs it."""
    sealer = sealing.Sealer(open_stack=open_stack, run=_kubeseal_unstarted)
    if member in devices.DEVICES:
        device = devices.DEVICES[member]
        _ = devices.deliver(device, stack=open_stack(device.stack), prompt=_refuse, sealer=sealer)
    elif member in devices.SEALED_DRAWS:
        devices.generate_sealed(replace(devices.SEALED_DRAWS[member], draw=_undrawn), sealer=sealer)
    else:
        devices.record_sealed(devices.SEALED_RECORDS[member], sealer=sealer, prompt=_refuse)


def _with_a_bundle(tmp_path: Path) -> Path:
    """A client bundle naming a backend, so no refusal in the case is the backend's."""
    bundle = tmp_path / 'bundle'
    bundle.mkdir()
    _ = (bundle / 'backend-url').write_text('postgres://operator@192.0.2.10:5432/pulumi_state\n')
    return bundle


@needs_age
@pytest.mark.parametrize('member', SEALED_ROWS)
def test_recording_a_sealed_row_whose_declaring_stack_has_no_passphrase_is_refused_before_its_console_steps(
    kit: kdbx.KdbxStore,
    registry: escrow.Registry,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    member: str,
) -> None:
    """A kit holding `physical`'s passphrase and nothing under the stack passphrase's label, with a bundle in place.

    So `physical`, the session password's own stack, opens, and the stack the
    sealed copy is written into does not: refused before the operator is sent
    to make the value or pipe it in, and before any `pulumi` starts.
    """
    _ = lifecycle.bootstrap(kit, prompt=_refuse, only='recovery', registry=registry)
    _ = escrow.generate(escrow.Vault.open(kit, registry), escrow.PHYSICAL_PASSPHRASE)
    environment = lifecycle.environment(kit, _with_a_bundle(tmp_path), registry)
    started = _recording_pulumi(monkeypatch)
    assert pulumi_config.PASSPHRASE_ENV in environment.variables(pulumi_config.PHYSICAL)
    _unasked(monkeypatch)

    with pytest.raises(escrow.EscrowError):
        _record_sealed_row(
            member,
            open_stack=lambda name: pulumi_config.Stack(
                name=name, directory=pulumi_config.project_dir(), environment=environment
            ),
        )

    assert started == []
    _unshown(member, caplog)


@needs_age
@pytest.mark.parametrize('member', SEALED_ROWS)
def test_recording_a_sealed_row_before_its_declaring_stack_exists_is_refused_before_its_console_steps(
    kit: kdbx.KdbxStore,
    registry: escrow.Registry,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    member: str,
) -> None:
    """Every stack opens, and the backend holds every one but the stack the sealed copy is written into."""
    _escrow_the_stack_passphrases(kit, registry)
    environment = lifecycle.environment(kit, _with_a_bundle(tmp_path), registry)
    sealed = _sealed_row(member).sealed
    assert sealed is not None
    backend = RecordedPulumi(stacks=[name for name in conventions.STACK_NAMES if name != sealed.stack])
    _unasked(monkeypatch)

    with pytest.raises(pulumi_config.SlotRefused):
        _record_sealed_row(
            member,
            open_stack=lambda name: pulumi_config.Stack(
                name=name, directory=pulumi_config.project_dir(), environment=environment, run=backend
            ),
        )

    assert backend.config == {}
    _unshown(member, caplog)
