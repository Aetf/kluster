"""The OCI seed: the IAM objects it needs, the row it writes, and its rotation.

IAM is driven against a fake tenancy (`oci_tenancy`) rather than a real one —
the point being tested is the shape of what the minter does, which is fixed,
rather than what Oracle does with it. The kit half is a real KeePass file,
because the row shape (§2) is the other half of the same decision.
"""

# The SDK ships no stubs; the same waiver `oci_iam.py` itself carries.
# pyright: reportMissingTypeStubs=false

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, cast

import oci
import oci_clock
import pytest
from credentials_command_tree import named_leaves
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from memory_kit import MemoryKit
from oci_clock import SimulatedClock
from oci_conventions import with_compartment, with_recorded_compartment, with_tenancy_ocid, with_unrecorded_compartment
from oci_tenancy import (
    DELETIONS,
    DOMAIN_URL,
    KEY_LISTINGS,
    ROOT_USER,
    TENANCY,
    DomainPolicy,
    DomainResource,
    FakeDomain,
    FakeIdentity,
    Response,
    Tenancy,
    named,
    uploaded_fingerprint,
)

from kluster import conventions
from kluster.components.monitoring import oci_pull
from kluster.scripts.credentials import derived, entries, kdbx, masters, oci_iam
from kluster.scripts.credentials.delivery import Delivery

PASSWORD = 'kit-password'
#: An account that is not the one the fake tenancy is, for the checks that
#: hold the seed's account against what `conventions` records.
ELSEWHERE = 'ocid1.tenancy.oc1..elsewhere'
SEED_ENTRY = entries.SEEDS['oci'].entry
#: The repair a row written before its identity-domain attribute is sent to.
DOMAIN_REPAIR = ('seed', entries.OCI, 'domain')


def _warned(caplog: pytest.LogCaptureFixture, *words: str) -> bool:
    """Whether one record at warning level or above carries every one of `words`."""
    return any(
        record.levelno >= logging.WARNING and all(word in record.getMessage() for word in words)
        for record in caplog.records
    )


def _shim_refusal(endpoint: str) -> oci.exceptions.ServiceError:
    """What the legacy conversion shim answers when it will not convert.

    401 `IdcsConversionError` with a message that names nothing: the refusal
    a live bring-up met on `DeleteApiKey` every time and on `ListApiKeys`
    intermittently, minutes after the same endpoint and the same credential
    had served the identical call.
    """
    return oci.exceptions.ServiceError(
        status=401,
        code='IdcsConversionError',
        headers=dict[str, str](),
        message=f'Client is unauthorized. null ({endpoint})',
    )


#: Every legacy endpoint that is a conversion shim over the identity domain,
#: under the name the shim answers with. These are the calls the domains API
#: also serves, and therefore the ones a refusal must be survivable on.
#: `ListPolicies`, `CreatePolicy`, `UpdatePolicy`, `ListCompartments`,
#: `CreateCompartment` and `ListDomains` are absent because they are IAM's own
#: concepts: no domain endpoint answers them, so a refusal there has nowhere to
#: fall back to.
SHIMMED_ENDPOINTS = (
    'ListUsers',
    'CreateUser',
    'ListGroups',
    'CreateGroup',
    'ListUserGroupMemberships',
    'AddUserToGroup',
    'UploadApiKey',
    'ListApiKeys',
    'DeleteApiKey',
)

#: Every identity-domains operation this module makes, under the SDK's name
#: for it. Each one has a legacy counterpart, which is what makes a refusal on
#: any single one survivable rather than fatal.
DOMAIN_OPERATIONS = (
    'list_groups',
    'create_group',
    'list_users',
    'create_user',
    'get_group',
    'patch_group',
    'list_api_keys',
    'create_api_key',
    'delete_api_key',
    'list_my_api_keys',
    'create_my_api_key',
    'delete_my_api_key',
)


@pytest.fixture
def kit(tmp_path: Path) -> kdbx.KdbxStore:
    return kdbx.KdbxStore.create(tmp_path / 'kit.kdbx', PASSWORD)


@pytest.fixture
def tenancy() -> Tenancy:
    return Tenancy()


@pytest.fixture(autouse=True)
def recorded_tenancy(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the fake tenancy the account `conventions` records.

    Every OCI command in this module proves the tenancy before it acts --
    `create_seed`, `rotate_seed` and `mint_api_key` before they create
    anything, `adopt_domain` before it authorizes -- so a suite driving a fake
    account has to be that account for the ordinary path to be the one under
    test. The tests that want the two to disagree say so for themselves; the
    call measurement in the fault sweep, which runs at import where no fixture
    has, says so for itself too.
    """
    with_tenancy_ocid(monkeypatch, TENANCY)


@pytest.fixture(autouse=True)
def unhurried(monkeypatch: pytest.MonkeyPatch) -> SimulatedClock:
    """Every bounded wait in this module happens instantly, on `oci_clock`'s clock.

    What those waits wait for is a remote service catching up, which a fake
    has no way of not having done. The clock still moves -- by each interval
    the wait sleeps -- so a deadline is still reachable and a test can still
    assert that one was reached; only the sleeping is skipped. A test that
    cares how many intervals were spent reads them off the clock, or patches
    `sleep` again on top of this.
    """
    return oci_clock.install(monkeypatch)


def test_the_propagation_waits_run_on_the_simulated_clock() -> None:
    assert oci_clock.one_refusal_outwaited() == [oci_iam.PROPAGATION_INTERVAL]


@pytest.fixture
def root() -> masters.Credential:
    private_pem = oci_iam.generate_key().private_pem
    return masters.Credential(
        root=masters.ROOTS[masters.OCI],
        values={
            masters.OCI_TENANCY: TENANCY,
            masters.OCI_USER: ROOT_USER,
            masters.OCI_PRIVATE_KEY: private_pem,
        },
    )


def _delivered[T](pending: Delivery[T]) -> T:
    """The credential a register row is left holding once its push has returned.

    A row cannot read the credential directly (`delivery.py`), so this is how
    a test comes by one at all — and it is the route that retires, which is
    what these cases are about. The push is the identity function:
    what is under test is the order, and the slot this key goes into belongs to
    another module.
    """
    return Delivery.deliver(open_slot=lambda: None, mint=lambda: pending, push=lambda credential: credential)[0]


#: A public key, and the fingerprint the procedure Oracle documents prints for
#: it: `openssl rsa -pubin -outform DER | openssl md5 -c`. A value OCI computes,
#: recorded from a source other than this module.
RECORDED_PUBLIC_KEY = """\
-----BEGIN PUBLIC KEY-----
MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAi4NDXlM+0E0tykbtG4HM
Pdv9GY+1JjJQXWhiBXtQ5/UuGukYCivnNeeKMUkaegd8vzlGSGo+GWlZXoJEwoCZ
DbbzZXX3QQohL4Ge8SOpDIPqkX2LnKet2w/zG2FcBrQ3xQBWejQdZTvZWkPcbWz3
n8A2hLwkeQSuVTqnmS2wrcFTm1pTcMISN+yZd7XiftjMDOWlz/XlVeSG88ji6Vk5
5mU4i7TQIDYzobauELRc+2rk6k7aCbb20q610LOczfInECrxcO3+T+XMRKl+4WTl
6syW9qhhehhcXwOSCUe+j3fU9QPVoZw4H2Yo4hy0qAh+6fuY+aEQsswA0ZmZIeN7
ZQIDAQAB
-----END PUBLIC KEY-----
"""
RECORDED_FINGERPRINT = 'ce:d0:6c:26:d6:53:9d:9b:96:37:19:3c:ee:77:d7:82'


def test_the_fingerprint_of_a_public_key_is_the_one_openssl_prints() -> None:
    """The module's derivation, and the fake tenancy's own that a mint is checked against."""
    assert oci_iam.fingerprint_of_public(RECORDED_PUBLIC_KEY) == RECORDED_FINGERPRINT
    assert uploaded_fingerprint(RECORDED_PUBLIC_KEY) == RECORDED_FINGERPRINT


def test_generate_key_makes_a_fresh_key_of_the_production_size(
    generated_keys: None, key_pool: list[oci_iam.KeyPair]
) -> None:
    """Asking for `generated_keys` reaches the real function: none of its keys is one of the pool's."""
    first, second = oci_iam.generate_key(), oci_iam.generate_key()

    assert first.public_pem != second.public_pem
    assert {first.public_pem, second.public_pem}.isdisjoint(key.public_pem for key in key_pool)
    public = serialization.load_pem_public_key(first.public_pem.encode())
    assert isinstance(public, rsa.RSAPublicKey)
    # OCI's documented minimum for an API signing key.
    assert public.key_size >= 2048


def test_every_key_a_case_draws_is_its_own_past_what_the_pool_holds(key_pool: list[oci_iam.KeyPair]) -> None:
    """The suite's pool stands in for `generate_key` without changing what a case can tell apart."""
    keys = [oci_iam.generate_key() for _ in range(len(key_pool) + 2)]

    assert len({key.public_pem for key in keys}) == len(keys)
    for key in keys:
        public = serialization.load_pem_public_key(key.public_pem.encode())
        assert isinstance(public, rsa.RSAPublicKey)
        assert public.key_size == oci_iam.KEY_SIZE


def test_the_fingerprint_is_the_one_oci_computes() -> None:
    # Colon-grouped MD5 of the public key in DER, and a function of the key
    # alone -- which is why it is never stored (§2).
    pair = oci_iam.generate_key()
    private_pem, public_pem = pair.private_pem, pair.public_pem

    computed = oci_iam.fingerprint(private_pem)

    assert computed == oci_iam.fingerprint_of_public(public_pem)
    assert len(computed) == 47
    assert computed.count(':') == 15


def test_creating_the_seed_builds_the_user_group_and_policy(
    kit: kdbx.KdbxStore, tenancy: Tenancy, root: masters.Credential
) -> None:
    user_id = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)

    identity = tenancy.identity
    assert [group.name for group in identity.groups.values()] == [oci_iam.SEED_NAME]
    assert [user.name for user in identity.users.values()] == [oci_iam.SEED_NAME]
    assert (user_id, next(iter(identity.groups))) in identity.memberships
    # The policy is the whole of what the seed may do, so it is worth being a
    # literal comparison rather than a substring.
    assert [policy.statements for policy in identity.policies.values()] == [list(oci_iam.STATEMENTS)]


def test_the_row_is_the_shape_the_register_specifies(
    kit: kdbx.KdbxStore, tenancy: Tenancy, root: masters.Credential
) -> None:
    user_id = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)

    # UserName is the public half, as every row; the PEM is a file, so it is
    # an attachment; the tenancy has nowhere else to go, so it is a protected
    # custom attribute (§2).
    assert kit.get(SEED_ENTRY, attribute='UserName') == user_id
    assert kit.attachments(SEED_ENTRY) == [entries.OCI_KEY_ATTACHMENT]
    assert kit.attribute(SEED_ENTRY, entries.OCI_TENANCY_ATTRIBUTE) == TENANCY
    assert kit.attachment(SEED_ENTRY, entries.OCI_KEY_ATTACHMENT).startswith(b'-----BEGIN PRIVATE KEY-----')
    # The password field stays empty rather than holding a second copy of the
    # key, which a listing would reveal.
    assert kit.describe(SEED_ENTRY)['UserName'] == user_id
    assert kit.get(SEED_ENTRY) == ''


def test_the_stored_row_is_what_the_minter_reads_back(
    kit: kdbx.KdbxStore, tenancy: Tenancy, root: masters.Credential
) -> None:
    user_id = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)

    row = oci_iam.load_seed(kit, SEED_ENTRY)
    tenancy_ocid, stored_user, private_pem = row.tenancy, row.user, row.private_key

    assert (tenancy_ocid, stored_user) == (TENANCY, user_id)
    assert oci_iam.fingerprint(private_pem) in tenancy.identity.keys[user_id]


def test_the_minted_key_is_verified_by_being_used(kit: kdbx.KdbxStore, root: masters.Credential) -> None:
    # A key that the control plane accepted but the signing path refuses: the
    # account root's upload is taken, and every call signed as the seed is
    # answered 401 for good.
    tenancy = Tenancy(signers=frozenset({oci_iam.fingerprint(root[masters.OCI_PRIVATE_KEY])}))

    with pytest.raises(oci.exceptions.ServiceError, match='not accepted'):
        _ = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)

    # The run stops before the row is written, so the kit never names a key
    # that does not sign -- and what stopped it is a call signed as that key,
    # not a listing the root made on the seed's behalf.
    assert not kit.has(SEED_ENTRY)
    (user_id,) = tenancy.identity.users
    (minted,) = tenancy.identity.keys[user_id]
    assert [call for call in tenancy.made(KEY_LISTINGS) if (call.user, call.fingerprint) == (user_id, minted)]


def test_a_rotated_key_is_verified_by_being_used(
    kit: kdbx.KdbxStore, tenancy: Tenancy, root: masters.Credential
) -> None:
    _ = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)
    before = oci_iam.load_seed(kit, SEED_ENTRY).private_key
    # The predecessor still signs and its successor never will. A rotation is
    # the case where the minting session and the new key are the same user,
    # so only the key tells a verification as the successor from one made
    # through the predecessor's own session.
    tenancy.signers = frozenset({oci_iam.fingerprint(before)})

    with pytest.raises(oci.exceptions.ServiceError, match='not accepted'):
        _ = oci_iam.rotate_seed(kit, seed_entry=SEED_ENTRY, connect=tenancy)

    # The row is written back into the kit it was read from, so a successor
    # that does not sign would replace the only working seed row there is.
    assert oci_iam.load_seed(kit, SEED_ENTRY).private_key == before


def test_creating_twice_reuses_the_iam_objects(
    kit: kdbx.KdbxStore, tenancy: Tenancy, root: masters.Credential, tmp_path: Path
) -> None:
    _ = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)
    second = kdbx.KdbxStore.create(tmp_path / 'second.kdbx', PASSWORD)

    _ = oci_iam.create_seed(root=root, seeds=second, seed_entry=SEED_ENTRY, connect=tenancy)

    # Repair after a lost kit re-mints the key, not the identity around it:
    # a second user would need a second policy and would drift from §2.
    assert len(tenancy.identity.users) == 1
    assert len(tenancy.identity.groups) == 1
    assert len(tenancy.identity.policies) == 1


def test_a_drifted_policy_is_put_back(kit: kdbx.KdbxStore, tenancy: Tenancy, root: masters.Credential) -> None:
    _ = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)
    policy = next(iter(tenancy.identity.policies.values()))
    policy.statements = ['Allow group kluster-seed to manage all-resources in tenancy']

    _ = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)

    # The statements are the register's, not whatever a console visit left.
    assert policy.statements == list(oci_iam.STATEMENTS)


def test_a_policy_the_first_page_does_not_show_is_still_found(
    kit: kdbx.KdbxStore, tenancy: Tenancy, root: masters.Credential
) -> None:
    # A tenancy holds more policies than one listing returns, and the seed's
    # need not be among the first of them. Walking the listing rather than
    # asking for the name reports an existing policy as absent, and creating it
    # again is a 409 rather than a second policy -- so a re-run that is
    # supposed to converge fails instead, on a tenancy that had merely grown.
    _ = tenancy.identity.create_policy(
        type('Details', (), {'name': 'someone-elses-policy', 'statements': ['Allow group other to read all-resources']})
    )
    _ = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)

    _ = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)

    assert sorted(policy.name for policy in tenancy.identity.policies.values()) == [
        oci_iam.SEED_NAME,
        'someone-elses-policy',
    ]


def test_the_converged_policy_comes_back_as_a_record(tenancy: Tenancy, root: masters.Credential) -> None:
    # A policy leaves this module as the three things converging it speaks --
    # OCID, name, statements -- rather than as the model the SDK answered
    # with, so the statements the tenancy holds and the statements the
    # register describes are compared as one shape against the same shape.
    iam = oci_iam.Iam.authorize(TENANCY, ROOT_USER, root['private-key'], connect=tenancy)

    converged = iam.policy(oci_iam.SEED)

    assert converged == oci_iam.Policy(
        ocid=f'ocid1.policy.oc1..{oci_iam.SEED_NAME}', name=oci_iam.SEED_NAME, statements=oci_iam.STATEMENTS
    )


def test_a_policy_put_back_comes_back_as_it_now_stands(tenancy: Tenancy, root: masters.Credential) -> None:
    # The correction is returned, not the drift that was found: a caller that
    # acted on what came back would otherwise act on statements the tenancy
    # no longer has.
    iam = oci_iam.Iam.authorize(TENANCY, ROOT_USER, root['private-key'], connect=tenancy)
    _ = iam.policy(oci_iam.SEED)
    next(iter(tenancy.identity.policies.values())).statements = ['Allow group kluster-seed to read all-resources']

    converged = iam.policy(oci_iam.SEED)

    assert converged.statements == oci_iam.STATEMENTS


def test_rotation_replaces_the_key_and_retires_the_predecessor(
    kit: kdbx.KdbxStore, tenancy: Tenancy, root: masters.Credential, tmp_path: Path
) -> None:
    user_id = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)
    before = oci_iam.load_seed(kit, SEED_ENTRY).private_key
    successor = kdbx.KdbxStore.create(tmp_path / 'successor.kdbx', PASSWORD)

    current = oci_iam.rotate_seed(kit, seed_entry=SEED_ENTRY, into=successor, connect=tenancy)

    # One key on the user afterwards, and it is the new one: the predecessor
    # goes only after the successor is stored and verified.
    assert tenancy.identity.keys[user_id] == [current]
    assert current != oci_iam.fingerprint(before)
    # §4.2: the retired kit is left byte-for-byte as it was.
    assert oci_iam.load_seed(kit, SEED_ENTRY).private_key == before
    assert oci_iam.load_seed(successor, SEED_ENTRY).user == user_id


def test_creating_the_seed_in_an_unrecorded_tenancy_builds_nothing_at_all(
    kit: kdbx.KdbxStore, tenancy: Tenancy, root: masters.Credential, monkeypatch: pytest.MonkeyPatch
) -> None:
    with_tenancy_ocid(monkeypatch, ELSEWHERE)

    # Both accounts are named, because which of the two is stale -- a root
    # typed for another tenancy, or an OCID recorded wrong -- is the operator's
    # question and neither one alone answers it.
    with pytest.raises(masters.CredentialRejected) as refused:
        _ = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)
    assert TENANCY in str(refused.value)
    assert ELSEWHERE in str(refused.value)

    # The check is above `ensure`, which is where this path's first write is:
    # the group, the user, the membership and the policy are made before any
    # key, so a refusal one line lower would leave four IAM principals and a
    # live signing key in an account nothing here records. Worse, the kit would
    # then record that account and every later mint would refuse correctly --
    # so nothing would ever name the orphans again.
    assert tenancy.identity.groups == {}
    assert tenancy.identity.users == {}
    assert tenancy.identity.policies == {}
    assert tenancy.identity.keys == {}
    assert not kit.has(SEED_ENTRY)


def test_rotating_a_seed_from_an_unrecorded_tenancy_retires_nothing(
    kit: kdbx.KdbxStore, tenancy: Tenancy, root: masters.Credential, monkeypatch: pytest.MonkeyPatch
) -> None:
    user_id = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)
    before = oci_iam.load_seed(kit, SEED_ENTRY).private_key
    with_tenancy_ocid(monkeypatch, ELSEWHERE)

    with pytest.raises(masters.CredentialRejected):
        _ = oci_iam.rotate_seed(kit, seed_entry=SEED_ENTRY, connect=tenancy)

    # This path's first write is a sweep, which deletes: creating no principals
    # makes the stakes lower than `create_seed`'s and the shape identical, and
    # a check below it would have spent keys in an account this program has no
    # business acting in. The kit and the user are as they were.
    assert tenancy.identity.keys[user_id] == [oci_iam.fingerprint(before)]
    assert oci_iam.load_seed(kit, SEED_ENTRY).private_key == before


def test_rotation_defaults_to_the_database_it_read(
    kit: kdbx.KdbxStore, tenancy: Tenancy, root: masters.Credential
) -> None:
    _ = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)
    before = oci_iam.load_seed(kit, SEED_ENTRY).private_key

    current = oci_iam.rotate_seed(kit, seed_entry=SEED_ENTRY, connect=tenancy)

    # Rotating one seed on its own (`seed oci rotate`) writes back into the
    # kit; only a whole-kit rotation writes a new file.
    after = oci_iam.load_seed(kit, SEED_ENTRY).private_key
    assert after != before
    assert oci_iam.fingerprint(after) == current


def _stored(kit: kdbx.KdbxStore, *, user_id: str, private_pem: str) -> None:
    """The seed row as `_store` writes it (§2): the three saves, and the domain."""
    kit.put(SEED_ENTRY, user_id, '')
    kit.attach(SEED_ENTRY, entries.OCI_KEY_ATTACHMENT, private_pem.encode())
    kit.set_attribute(SEED_ENTRY, entries.OCI_TENANCY_ATTRIBUTE, TENANCY)
    kit.set_attribute(SEED_ENTRY, entries.OCI_DOMAIN_ATTRIBUTE, DOMAIN_URL)


def _registered(tenancy: Tenancy, user_id: str) -> oci_iam.KeyPair:
    """A key on the user whose private half a run may or may not have stored."""
    pair = oci_iam.generate_key()
    _ = tenancy.identity.register_key(user_id, pair.public_pem)
    return pair


def test_rotation_into_a_kit_already_holding_the_successor_mints_nothing(
    kit: kdbx.KdbxStore, tenancy: Tenancy, root: masters.Credential, tmp_path: Path
) -> None:
    user_id = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)
    before = oci_iam.load_seed(kit, SEED_ENTRY).private_key
    # A rotation that stored its successor and died before its sweep: the
    # successor kit holds a complete row, and the user holds the predecessor,
    # the successor's key, and a stray the predecessor's sweep did not reach.
    successor = kdbx.KdbxStore.create(tmp_path / 'successor.kdbx', PASSWORD)
    stored = _registered(tenancy, user_id)
    _stored(successor, user_id=user_id, private_pem=stored.private_pem)
    _ = _registered(tenancy, user_id)
    uploaded = set(tenancy.identity.uploaded)
    connections = len(tenancy.domain_connections)

    current = oci_iam.rotate_seed(kit, seed_entry=SEED_ENTRY, into=successor, connect=tenancy)

    # The key the successor holds is the one kept; every other goes.
    assert current == oci_iam.fingerprint(stored.private_pem)
    assert tenancy.identity.keys[user_id] == [current]
    # Nothing minted, and the row untouched: a fresh key would have replaced
    # the only private half of the key the user was left with.
    assert set(tenancy.identity.uploaded) == uploaded
    assert oci_iam.load_seed(successor, SEED_ENTRY).private_key == stored.private_pem
    assert oci_iam.load_seed(kit, SEED_ENTRY).private_key == before
    # As the successor's key, and never as the predecessor's: on a resume the
    # predecessor may already be retired, and a session as it is a 401 before
    # any presence test could run.
    opened = [key for _, _, key in tenancy.domain_connections[connections:]]
    assert opened == [current]


def test_resuming_into_a_successor_from_an_unrecorded_tenancy_retires_nothing(
    kit: kdbx.KdbxStore, tenancy: Tenancy, root: masters.Credential, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    user_id = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)
    # A rotation that stored its successor and died before its sweep, as in
    # the case above, resumed in an account `conventions` does not record.
    successor = kdbx.KdbxStore.create(tmp_path / 'successor.kdbx', PASSWORD)
    stored = _registered(tenancy, user_id)
    _stored(successor, user_id=user_id, private_pem=stored.private_pem)
    held = list(tenancy.identity.keys[user_id])
    tenancy.calls.clear()
    with_tenancy_ocid(monkeypatch, ELSEWHERE)

    with pytest.raises(masters.CredentialRejected):
        _ = oci_iam.rotate_seed(kit, seed_entry=SEED_ENTRY, into=successor, connect=tenancy)

    # The resume's first act is the sweep of every key but the successor's,
    # the predecessor's included, so a check below it would have spent the
    # key the retired kit still holds in an account this program has no
    # business acting in.
    assert tenancy.made(DELETIONS) == []
    assert tenancy.identity.keys[user_id] == held


def test_a_successor_row_without_its_key_is_written_over(
    kit: kdbx.KdbxStore, tenancy: Tenancy, root: masters.Credential, tmp_path: Path
) -> None:
    user_id = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)
    successor = kdbx.KdbxStore.create(tmp_path / 'successor.kdbx', PASSWORD)
    # `_store`'s first save and nothing after it: the row exists, and the
    # reader would raise on it.
    successor.put(SEED_ENTRY, user_id, '')

    current = oci_iam.rotate_seed(kit, seed_entry=SEED_ENTRY, into=successor, connect=tenancy)

    assert oci_iam.fingerprint(oci_iam.load_seed(successor, SEED_ENTRY).private_key) == current
    assert tenancy.identity.keys[user_id] == [current]


@pytest.mark.parametrize('missing', ['UserName', entries.OCI_TENANCY_ATTRIBUTE, entries.OCI_KEY_ATTACHMENT])
def test_a_row_missing_any_part_the_reader_reads_is_not_held(memory_kit: kdbx.KdbxStore, missing: str) -> None:
    private_pem = oci_iam.generate_key().private_pem
    memory_kit.put(SEED_ENTRY, '' if missing == 'UserName' else 'ocid1.user.oc1..seed', '')
    if missing != entries.OCI_TENANCY_ATTRIBUTE:
        memory_kit.set_attribute(SEED_ENTRY, entries.OCI_TENANCY_ATTRIBUTE, TENANCY)
    if missing != entries.OCI_KEY_ATTACHMENT:
        memory_kit.attach(SEED_ENTRY, entries.OCI_KEY_ATTACHMENT, private_pem.encode())

    assert not oci_iam.holds_seed(memory_kit, SEED_ENTRY)


def test_a_complete_row_is_held(memory_kit: kdbx.KdbxStore) -> None:
    _stored(memory_kit, user_id='ocid1.user.oc1..seed', private_pem=oci_iam.generate_key().private_pem)

    assert oci_iam.holds_seed(memory_kit, SEED_ENTRY)


# -- the compartment a consumer's key is confined to -------------------------


@pytest.fixture
def seeded(kit: kdbx.KdbxStore, tenancy: Tenancy, root: masters.Credential) -> kdbx.KdbxStore:
    """A kit holding the OCI seed, which is what a mint reads."""
    _ = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)
    return kit


@pytest.fixture
def unrecorded(monkeypatch: pytest.MonkeyPatch) -> None:
    """`conventions` before the physical compartment's first mint.

    These tests exercise the paths a consumer's first mint takes -- creation,
    adoption by name, the announce -- whatever the live entry records.
    """
    _ = with_unrecorded_compartment(monkeypatch, conventions.PHYSICAL)


def _compartments(tenancy: Tenancy) -> list[str]:
    return sorted(found.name for found in tenancy.identity.compartments.values())


def _policy(tenancy: Tenancy, name: str) -> list[str]:
    return next(policy.statements for policy in tenancy.identity.policies.values() if policy.name == name)


def _compartment_grants(tenancy: Tenancy, name: str) -> list[str]:
    """The statements of the policy of that name that grant inside a compartment.

    What a case about which compartment the mint confined a key to reads: the
    `physical` key also holds families in the tenancy itself, which
    `test_physical_reach` holds against what its stack declares there.
    """
    return [statement for statement in _policy(tenancy, name) if ' in compartment ' in statement]


def test_a_mint_creates_the_compartment_conventions_names_for_the_consumer(
    seeded: kdbx.KdbxStore, tenancy: Tenancy, unrecorded: None
) -> None:
    intended = conventions.OCI_TENANCY.compartments[conventions.PHYSICAL]

    _ = oci_iam.mint_api_key(seeded, consumer=conventions.PHYSICAL, seed_entry=SEED_ENTRY, connect=tenancy)

    # Nothing had to exist first: the boundary is named in `conventions`, and
    # the run that mints the key confined to it is the run that makes it.
    assert _compartments(tenancy) == [intended.name]
    created = next(iter(tenancy.identity.compartments.values()))
    name = oci_iam.Identity.name_for(conventions.PHYSICAL)
    assert _compartment_grants(tenancy, name) == [
        f'Allow group {name} to manage all-resources in compartment id {created.id}'
    ]


def test_converging_the_policy_corrects_its_statements_and_rotates_no_key(
    seeded: kdbx.KdbxStore, tenancy: Tenancy, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorded = named('compartment', conventions.OCI_TENANCY.compartments[conventions.PHYSICAL].name)
    tenancy.identity.compartments[recorded.id] = recorded
    with_compartment(
        monkeypatch, conventions.Compartment(consumer=conventions.PHYSICAL, name=recorded.name, ocid=recorded.id)
    )
    _ = oci_iam.mint_api_key(seeded, consumer=conventions.PHYSICAL, seed_entry=SEED_ENTRY, connect=tenancy)
    name = oci_iam.Identity.name_for(conventions.PHYSICAL)
    minted = _policy(tenancy, name)
    (live,) = [policy for policy in tenancy.identity.policies.values() if policy.name == name]
    live.statements = minted[:1]
    keys = {user: list(held) for user, held in tenancy.identity.keys.items()}

    oci_iam.converge_policy(seeded, consumer=conventions.PHYSICAL, seed_entry=SEED_ENTRY, connect=tenancy)

    assert _policy(tenancy, name) == minted
    assert {user: list(held) for user, held in tenancy.identity.keys.items()} == keys


def test_the_ocid_of_a_new_compartment_is_announced_as_the_line_to_commit(
    seeded: kdbx.KdbxStore, tenancy: Tenancy, caplog: pytest.LogCaptureFixture, unrecorded: None
) -> None:
    with caplog.at_level(logging.WARNING):
        _ = oci_iam.mint_api_key(seeded, consumer=conventions.PHYSICAL, seed_entry=SEED_ENTRY, connect=tenancy)

    # The OCID is a site fact, and the file that carries it is committed: the
    # stack reads it there and refuses until it is written, so the run that
    # learns it says so rather than leaving it in a console it created.
    created = next(iter(tenancy.identity.compartments.values()))
    assert created.id in caplog.text


def test_a_compartment_that_is_already_there_is_adopted_by_name(
    seeded: kdbx.KdbxStore, tenancy: Tenancy, unrecorded: None
) -> None:
    _ = oci_iam.mint_api_key(seeded, consumer=conventions.PHYSICAL, seed_entry=SEED_ENTRY, connect=tenancy)
    first = next(iter(tenancy.identity.compartments.values())).id

    _ = oci_iam.mint_api_key(seeded, consumer=conventions.PHYSICAL, seed_entry=SEED_ENTRY, connect=tenancy)

    # Idempotent like the user and the group above it: a second compartment of
    # the same name is not something the service would make anyway -- the
    # create is answered with a 409 -- so re-running the mint has to find the
    # one that is there.
    assert len(tenancy.identity.compartments) == 1
    assert next(iter(tenancy.identity.compartments.values())).id == first


def test_a_compartment_being_deleted_is_not_adopted(seeded: kdbx.KdbxStore, tenancy: Tenancy, unrecorded: None) -> None:
    intended = conventions.OCI_TENANCY.compartments[conventions.PHYSICAL]
    going = named('compartment', intended.name)
    going.lifecycle_state = 'DELETED'
    tenancy.identity.compartments[going.id] = going

    _ = oci_iam.mint_api_key(seeded, consumer=conventions.PHYSICAL, seed_entry=SEED_ENTRY, connect=tenancy)

    # The name survives the compartment while it goes, so adopting on the name
    # alone would confine the key to a boundary on its way out.
    live = [found for found in tenancy.identity.compartments.values() if found.lifecycle_state == 'ACTIVE']
    assert [found.name for found in live] == [intended.name]


def test_a_recorded_compartment_is_used_rather_than_re_created(
    seeded: kdbx.KdbxStore, tenancy: Tenancy, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorded = named('compartment', 'kluster')
    tenancy.identity.compartments[recorded.id] = recorded
    with_compartment(
        monkeypatch,
        conventions.Compartment(consumer=conventions.STATE_BACKEND, name=recorded.name, ocid=recorded.id),
    )

    minted = _delivered(
        oci_iam.mint_api_key(seeded, consumer=conventions.STATE_BACKEND, seed_entry=SEED_ENTRY, connect=tenancy)
    )

    name = oci_iam.Identity.name_for(conventions.STATE_BACKEND)
    assert _policy(tenancy, name) == [f'Allow group {name} to manage all-resources in compartment id {recorded.id}']
    assert minted.user in tenancy.identity.keys


def test_a_recorded_compartment_the_tenancy_does_not_have_is_refused(
    seeded: kdbx.KdbxStore, tenancy: Tenancy, monkeypatch: pytest.MonkeyPatch
) -> None:
    with_compartment(
        monkeypatch,
        conventions.Compartment(consumer=conventions.STATE_BACKEND, name='kluster', ocid='ocid1.compartment.oc1..gone'),
    )

    # Refused rather than created: a recorded OCID that answers to nothing is a
    # fact gone stale, and making a second compartment beside it would hide
    # that behind a key confined to somewhere the stack does not act.
    with pytest.raises(masters.CredentialRejected):
        _ = oci_iam.mint_api_key(seeded, consumer=conventions.STATE_BACKEND, seed_entry=SEED_ENTRY, connect=tenancy)
    assert tenancy.identity.compartments == {}


def test_a_compartment_whose_ocid_disagrees_with_the_mapping_is_refused(
    seeded: kdbx.KdbxStore, tenancy: Tenancy, monkeypatch: pytest.MonkeyPatch
) -> None:
    live = named('compartment', 'kluster')
    tenancy.identity.compartments[live.id] = live
    with_compartment(
        monkeypatch,
        conventions.Compartment(consumer=conventions.STATE_BACKEND, name=live.name, ocid='ocid1.compartment.oc1..old'),
    )

    with pytest.raises(masters.CredentialRejected):
        _ = oci_iam.mint_api_key(seeded, consumer=conventions.STATE_BACKEND, seed_entry=SEED_ENTRY, connect=tenancy)


def test_the_drill_compartment_is_recorded_apart_from_every_other() -> None:
    """The drill's OCI key administers a compartment with nothing else in it.

    That bound is a fact about the tenancy, and what this repository can hold
    of it is the record: the compartment is named for the drill and for no
    stack, its name is nobody else's, and nothing a stack declares reads its
    entry -- so a resource can reach it only through the drill's own key.
    Before the first mint prints the OCID, `Compartment.require` refuses by
    naming the composite row rather than an `oci-drill` mint that does not
    exist.
    """
    compartments = conventions.OCI_TENANCY.compartments
    drill = compartments[conventions.DRILL]

    assert drill.consumer == conventions.DRILL
    assert drill.name not in {other.name for other in compartments.values() if other is not drill}
    assert drill.ocid is None or drill.ocid not in {other.ocid for other in compartments.values() if other is not drill}
    with pytest.raises(conventions.CompartmentMissing) as refusal:
        _ = replace(drill, ocid=None).require()
    assert named_leaves(str(refusal.value)) == [('derived', derived.DRILL_CREDENTIALS_ROW, 'mint')]


def test_the_drill_identity_administers_its_compartment_and_reaches_nothing_outside_it() -> None:
    identity = oci_iam.Identity.for_consumer(conventions.DRILL, compartment_id='ocid1.compartment.oc1..drill')

    # Exactly one statement, and it is the consumer template's: every verb a
    # rebuild drill needs -- launch and terminate, a network, an address, an
    # image import -- is "manage" inside one compartment, and a verb-by-verb
    # policy would be a list the next `provision` change silently outgrows.
    # No statement reaches the tenancy: the compartment is the whole grant.
    assert identity.statements == (
        f'Allow group {identity.name} to manage all-resources in compartment id ocid1.compartment.oc1..drill',
    )
    assert not [statement for statement in identity.statements if 'in tenancy' in statement]


def test_a_drill_mint_creates_the_drill_compartment_and_confines_the_key_to_it(
    seeded: kdbx.KdbxStore, tenancy: Tenancy, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    intended = with_unrecorded_compartment(monkeypatch, conventions.DRILL)

    with caplog.at_level(logging.WARNING):
        _ = oci_iam.mint_api_key(seeded, consumer=conventions.DRILL, seed_entry=SEED_ENTRY, connect=tenancy)

    # Before the first mint the entry carries no OCID, so this is the
    # create-and-announce path: the compartment the policy names is the one
    # this run made, under the drill's own name, and its OCID is printed as
    # the line to record.
    assert _compartments(tenancy) == [intended.name]
    created = next(iter(tenancy.identity.compartments.values()))
    name = oci_iam.Identity.name_for(conventions.DRILL)
    assert _policy(tenancy, name) == [f'Allow group {name} to manage all-resources in compartment id {created.id}']
    assert created.id in caplog.text


def test_a_drill_mint_confines_the_key_to_the_recorded_drill_compartment_and_creates_nothing(
    seeded: kdbx.KdbxStore, tenancy: Tenancy, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorded = with_recorded_compartment(monkeypatch, conventions.DRILL, 'ocid1.compartment.oc1..drill-recorded')
    tenancy.identity.hold(recorded)

    _ = oci_iam.mint_api_key(seeded, consumer=conventions.DRILL, seed_entry=SEED_ENTRY, connect=tenancy)

    # Once the OCID is recorded the mint is held to it: the compartment is
    # adopted rather than made again, and the policy names the recorded one.
    assert list(tenancy.identity.compartments) == [recorded.ocid]
    name = oci_iam.Identity.name_for(conventions.DRILL)
    assert _policy(tenancy, name) == [f'Allow group {name} to manage all-resources in compartment id {recorded.ocid}']


def test_the_metrics_reader_reads_the_namespaces_of_the_compartment_it_is_given_and_nothing_else() -> None:
    identity = oci_iam.Identity.metrics_reader(
        compartment_id='ocid1.compartment.oc1..given', namespaces=('a_namespace', 'b_namespace')
    )

    # One statement, at `read` -- the lowest verb that covers summarizing a
    # series -- on metrics alone, narrowed by OCI's condition syntax to the
    # given namespaces, any one of them, and confined to the one compartment:
    # no resource it can see, change or create, and nothing in the tenancy.
    assert identity.statements == (
        f'Allow group {identity.name} to read metrics in compartment id ocid1.compartment.oc1..given '
        "where any {target.metrics.namespace='a_namespace', target.metrics.namespace='b_namespace'}",
    )


@pytest.fixture
def physical_recorded(tenancy: Tenancy, monkeypatch: pytest.MonkeyPatch) -> conventions.Compartment:
    """`physical`'s compartment, recorded in `conventions` and held by the tenancy, as it is once that stack is minted."""
    recorded = with_recorded_compartment(monkeypatch, conventions.PHYSICAL, 'ocid1.compartment.oc1..physical')
    tenancy.identity.hold(recorded)
    return recorded


def test_the_metrics_reader_reads_the_volumes_and_vnics_of_physicals_compartment(
    seeded: kdbx.KdbxStore, tenancy: Tenancy, physical_recorded: conventions.Compartment
) -> None:
    minted = _delivered(oci_iam.mint_metrics_reader(seeded, seed_entry=SEED_ENTRY, connect=tenancy))

    # The volumes and the VNICs are `physical`'s, so its compartment is the
    # reader's scope, and the reader creates none: the tenancy holds the one
    # it held before. The namespaces are exactly those the pull asks OCI for.
    name = oci_iam.Identity.name_for(oci_iam.METRICS_READER)
    (statement,) = _policy(tenancy, name)
    assert statement.startswith(f'Allow group {name} to read metrics in compartment id {physical_recorded.ocid} where ')
    assert set(re.findall(r"target\.metrics\.namespace='([^']+)'", statement)) == set(oci_pull.METRICS)
    assert list(tenancy.identity.compartments) == [physical_recorded.ocid]
    assert minted.user == _user(tenancy, name)
    assert tenancy.identity.keys[minted.user] == [minted.fingerprint]


def _user(tenancy: Tenancy, name: str) -> str:
    (user_id,) = [user.id for user in tenancy.identity.users.values() if user.name == name]
    return user_id


def test_the_metrics_reader_is_refused_before_physicals_compartment_is_recorded(
    seeded: kdbx.KdbxStore, tenancy: Tenancy, unrecorded: None
) -> None:
    users = dict(tenancy.identity.users)

    # The compartment is `physical`'s to create, so the refusal names the
    # command that creates it, and the reader leaves nothing behind -- no
    # compartment, and no principal confined to one that does not exist.
    with pytest.raises(conventions.CompartmentMissing) as refused:
        _ = oci_iam.mint_metrics_reader(seeded, seed_entry=SEED_ENTRY, connect=tenancy)
    assert named_leaves(str(refused.value)) == [('derived', derived.OCI_PHYSICAL_ROW, 'mint')]
    assert tenancy.identity.compartments == {}
    assert tenancy.identity.users == users


def test_the_metrics_reader_is_refused_when_physicals_recorded_compartment_is_gone(
    seeded: kdbx.KdbxStore, tenancy: Tenancy, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ = with_recorded_compartment(monkeypatch, conventions.PHYSICAL, 'ocid1.compartment.oc1..gone')
    users = dict(tenancy.identity.users)

    with pytest.raises(masters.CredentialRejected):
        _ = oci_iam.mint_metrics_reader(seeded, seed_entry=SEED_ENTRY, connect=tenancy)
    assert tenancy.identity.compartments == {}
    assert tenancy.identity.users == users


def test_the_metrics_reader_from_a_seed_of_another_tenancy_creates_nothing(
    seeded: kdbx.KdbxStore,
    tenancy: Tenancy,
    monkeypatch: pytest.MonkeyPatch,
    physical_recorded: conventions.Compartment,
) -> None:
    with_tenancy_ocid(monkeypatch, ELSEWHERE)
    users = dict(tenancy.identity.users)
    policies = sorted(policy.name for policy in tenancy.identity.policies.values())

    with pytest.raises(masters.CredentialRejected):
        _ = oci_iam.mint_metrics_reader(seeded, seed_entry=SEED_ENTRY, connect=tenancy)
    assert tenancy.identity.users == users
    assert sorted(policy.name for policy in tenancy.identity.policies.values()) == policies


def test_rotating_the_metrics_reader_retires_its_own_key_and_no_other_principals(
    seeded: kdbx.KdbxStore, tenancy: Tenancy, physical_recorded: conventions.Compartment
) -> None:
    physical = _delivered(
        oci_iam.mint_api_key(seeded, consumer=conventions.PHYSICAL, seed_entry=SEED_ENTRY, connect=tenancy)
    )
    first = _delivered(oci_iam.mint_metrics_reader(seeded, seed_entry=SEED_ENTRY, connect=tenancy))

    second = _delivered(oci_iam.mint_metrics_reader(seeded, seed_entry=SEED_ENTRY, connect=tenancy))

    # A principal of its own: the re-run converges the same user and leaves it
    # one key, while the stack whose compartment it reads keeps its own.
    assert second.user == first.user != physical.user
    assert tenancy.identity.keys[second.user] == [second.fingerprint]
    assert tenancy.identity.keys[physical.user] == [physical.fingerprint]


#: A statement confined to one compartment, in the form OCI's policy language
#: gives it, read into the parts a grant is made of.
COMPARTMENT_STATEMENT = re.compile(
    r'Allow group (?P<group>\S+) to (?P<verb>\S+) (?P<resource>\S+) in compartment id (?P<compartment>\S+)'
)

#: OCI's verbs, each covering every one before it (the policy reference's
#: "Verbs" table).
VERBS = ('inspect', 'read', 'use', 'manage')

#: The resource types whose `read` covers `GetInstance`: the type itself, the
#: family that includes it, and every type there is.
INSTANCE_TYPES = frozenset({'instances', 'instance-family', 'all-resources'})


def test_the_address_reader_holds_its_declared_grant_in_the_compartment_it_is_given_and_nothing_else() -> None:
    identity = oci_iam.Identity.address_reader(compartment_id='ocid1.compartment.oc1..given')

    # Every statement is one resource type of the grant at its verb, for the
    # reader's own group, inside the one compartment: a statement of any
    # other shape -- in the tenancy, under a condition, for another group --
    # fails to parse here.
    parsed = [COMPARTMENT_STATEMENT.fullmatch(statement) for statement in identity.statements]
    grants = [match.groupdict() for match in parsed if match is not None]
    assert len(grants) == len(identity.statements), identity.statements
    assert {grant['group'] for grant in grants} == {identity.name}
    assert {grant['compartment'] for grant in grants} == {'ocid1.compartment.oc1..given'}
    assert {grant['resource']: grant['verb'] for grant in grants} == oci_iam.ADDRESS_READER_GRANT
    assert len(grants) == len(oci_iam.ADDRESS_READER_GRANT)


def test_the_address_reader_reads_no_instance_and_manages_nothing() -> None:
    identity = oci_iam.Identity.address_reader(compartment_id='ocid1.compartment.oc1..given')

    # `read` on a type that includes instances covers `GetInstance`, whose
    # answer carries the instance's metadata: the state backend's Ignition.
    granted = [
        match.groups()
        for match in map(re.compile(r'Allow group \S+ to (\S+) (\S+) ').match, identity.statements)
        if match
    ]
    assert len(granted) == len(identity.statements), identity.statements
    for verb, resource in granted:
        assert verb in VERBS, verb
        assert verb != 'manage', resource
        if resource in INSTANCE_TYPES:
            assert VERBS.index(verb) < VERBS.index('read'), (verb, resource)


@pytest.fixture
def state_backend_recorded(tenancy: Tenancy, monkeypatch: pytest.MonkeyPatch) -> conventions.Compartment:
    """The state backend's compartment, recorded in `conventions` and held by the tenancy, as it is once that stack is minted."""
    recorded = with_recorded_compartment(monkeypatch, conventions.STATE_BACKEND, 'ocid1.compartment.oc1..state-backend')
    tenancy.identity.hold(recorded)
    return recorded


def test_the_address_reader_reads_the_state_backends_compartment_beside_the_metrics_reader(
    seeded: kdbx.KdbxStore,
    tenancy: Tenancy,
    physical_recorded: conventions.Compartment,
    state_backend_recorded: conventions.Compartment,
) -> None:
    metrics = _delivered(oci_iam.mint_metrics_reader(seeded, seed_entry=SEED_ENTRY, connect=tenancy))

    minted = _delivered(oci_iam.mint_address_reader(seeded, seed_entry=SEED_ENTRY, connect=tenancy))

    # The address, the box and its network are the state backend's, so its
    # compartment is the reader's scope, and the reader creates none. A
    # principal of its own: minting it leaves the metrics reader's key alone.
    name = oci_iam.Identity.name_for(oci_iam.ADDRESS_READER)
    policy = _policy(tenancy, name)
    assert policy
    assert all(statement.endswith(f' in compartment id {state_backend_recorded.ocid}') for statement in policy)
    assert set(tenancy.identity.compartments) == {physical_recorded.ocid, state_backend_recorded.ocid}
    assert minted.user == _user(tenancy, name) != metrics.user
    assert tenancy.identity.keys[minted.user] == [minted.fingerprint]
    assert tenancy.identity.keys[metrics.user] == [metrics.fingerprint]


def test_a_compartment_named_on_the_command_line_is_taken_as_given(seeded: kdbx.KdbxStore, tenancy: Tenancy) -> None:
    drill = 'ocid1.compartment.oc1..drill'

    _ = oci_iam.mint_api_key(
        seeded, consumer=conventions.PHYSICAL, compartment_id=drill, seed_entry=SEED_ENTRY, connect=tenancy
    )

    # The override is for a tenancy that is not this installation's, where
    # neither the names nor the OCIDs `conventions` records mean anything -- so
    # nothing is looked up, nothing is created, and nothing is compared.
    assert tenancy.identity.compartments == {}
    name = oci_iam.Identity.name_for(conventions.PHYSICAL)
    assert _compartment_grants(tenancy, name) == [
        f'Allow group {name} to manage all-resources in compartment id {drill}'
    ]


def test_a_seed_from_another_tenancy_creates_nothing(
    seeded: kdbx.KdbxStore, tenancy: Tenancy, monkeypatch: pytest.MonkeyPatch, unrecorded: None
) -> None:
    with_tenancy_ocid(monkeypatch, ELSEWHERE)
    before = dict(tenancy.identity.users)

    # Both accounts are named, because which of the two is stale -- a kit
    # re-seeded from another tenancy, or an OCID recorded wrong -- is the
    # operator's question and neither one alone answers it.
    with pytest.raises(masters.CredentialRejected) as refused:
        _ = oci_iam.mint_api_key(seeded, consumer=conventions.PHYSICAL, seed_entry=SEED_ENTRY, connect=tenancy)
    assert TENANCY in str(refused.value)
    assert ELSEWHERE in str(refused.value)

    # The seed's row names its tenancy, so opening the kit is enough to know
    # it and the refusal costs nothing. Held against `conventions` after the
    # mint instead, the same run -- from the unrecorded state, where the mint
    # creates the compartment -- would refuse and leave a compartment, a user,
    # a group, a policy and a live signing key behind in an account this
    # installation does not own.
    assert tenancy.identity.compartments == {}
    assert tenancy.identity.users == before
    assert sorted(policy.name for policy in tenancy.identity.policies.values()) == [oci_iam.SEED_NAME]


def test_a_seed_from_another_tenancy_does_not_converge_its_own_policy_there(
    seeded: kdbx.KdbxStore, tenancy: Tenancy, monkeypatch: pytest.MonkeyPatch
) -> None:
    with_tenancy_ocid(monkeypatch, ELSEWHERE)
    # A tenancy this installation does not own holds no `kluster-seed` policy,
    # so converging one is a create rather than the read-only no-op it is in a
    # tenancy a bring-up has already run in -- and it is the *first* thing a
    # mint writes, ahead of the compartment and everything under it. A check
    # that sat one line below it would leave an IAM policy behind in that
    # account, which is the orphan class in its earliest form.
    tenancy.identity.policies.clear()

    with pytest.raises(masters.CredentialRejected):
        _ = oci_iam.mint_api_key(seeded, consumer=conventions.PHYSICAL, seed_entry=SEED_ENTRY, connect=tenancy)

    assert tenancy.identity.policies == {}


def test_a_drill_tenancy_is_not_held_against_the_recorded_account(
    seeded: kdbx.KdbxStore, tenancy: Tenancy, monkeypatch: pytest.MonkeyPatch
) -> None:
    with_tenancy_ocid(monkeypatch, ELSEWHERE)

    minted = _delivered(
        oci_iam.mint_api_key(
            seeded,
            consumer=conventions.PHYSICAL,
            compartment_id='ocid1.compartment.oc1..drill',
            seed_entry=SEED_ENTRY,
            connect=tenancy,
        )
    )

    # A run that names its own compartment is pointed at a tenancy none of the
    # names `conventions` records describe -- the same escape the compartment
    # lookup already takes as given -- so the account it mints in is whatever
    # the seed's row says.
    assert minted.tenancy == TENANCY


def test_a_mint_sweeps_nothing_until_the_key_has_been_delivered(seeded: kdbx.KdbxStore, tenancy: Tenancy) -> None:
    drill = 'ocid1.compartment.oc1..drill'
    previous = _delivered(
        oci_iam.mint_api_key(
            seeded, consumer=conventions.PHYSICAL, compartment_id=drill, seed_entry=SEED_ENTRY, connect=tenancy
        )
    )

    pending = oci_iam.mint_api_key(
        seeded, consumer=conventions.PHYSICAL, compartment_id=drill, seed_entry=SEED_ENTRY, connect=tenancy
    )

    # The private half of a freshly minted key exists in this process and
    # nowhere else until the caller has pushed it. Swept inside the mint, a run
    # whose push then failed would leave the slot naming a key the tenancy has
    # deleted, and the key that works gone with the process. Asserted against
    # the tenancy rather than against the new key, because reading that key is
    # delivering it.
    held = tenancy.identity.keys[previous.user]
    assert previous.fingerprint in held
    assert len(held) == 2

    current = _delivered(pending)

    assert tenancy.identity.keys[current.user] == [current.fingerprint]


def test_a_minted_key_is_used_before_it_is_handed_over(seeded: kdbx.KdbxStore, tenancy: Tenancy) -> None:
    tenancy.calls.clear()

    _ = oci_iam.mint_api_key(
        seeded,
        consumer=conventions.PHYSICAL,
        compartment_id='ocid1.compartment.oc1..drill',
        seed_entry=SEED_ENTRY,
        connect=tenancy,
    )

    # Nothing has been delivered, so nothing has been swept: every call signed
    # as the new key so far is the verification, and there has to be one. The
    # key is read off the tenancy, because reading it off the mint is
    # delivering it.
    name = oci_iam.Identity.name_for(conventions.PHYSICAL)
    (user_id,) = [user.id for user in tenancy.identity.users.values() if user.name == name]
    (minted,) = tenancy.identity.keys[user_id]
    signed = [call.operation for call in tenancy.calls if (call.user, call.fingerprint) == (user_id, minted)]
    assert signed
    assert set(signed) <= KEY_LISTINGS


def test_a_mint_sweeps_as_the_key_it_minted(seeded: kdbx.KdbxStore, tenancy: Tenancy) -> None:
    drill = 'ocid1.compartment.oc1..drill'
    previous = _delivered(
        oci_iam.mint_api_key(
            seeded, consumer=conventions.PHYSICAL, compartment_id=drill, seed_entry=SEED_ENTRY, connect=tenancy
        )
    )
    tenancy.calls.clear()

    current = _delivered(
        oci_iam.mint_api_key(
            seeded, consumer=conventions.PHYSICAL, compartment_id=drill, seed_entry=SEED_ENTRY, connect=tenancy
        )
    )

    # The predecessor's deletion is signed as the key that replaced it, not as
    # the seed that minted both: the self-service endpoints authorize on
    # authentication alone, so retiring it asks nothing of the seed's policy.
    assert previous.fingerprint != current.fingerprint
    assert [(call.user, call.fingerprint) for call in tenancy.made(DELETIONS)] == [(current.user, current.fingerprint)]
    assert tenancy.identity.keys[current.user] == [current.fingerprint]


def test_a_mint_converges_the_seeds_own_policy_before_it_acts(
    seeded: kdbx.KdbxStore, tenancy: Tenancy, unrecorded: None
) -> None:
    seed_policy = next(policy for policy in tenancy.identity.policies.values() if policy.name == oci_iam.SEED_NAME)
    # A seed whose policy predates the compartment statement: it can still
    # write policy in the tenancy, which is what makes this self-repairing.
    seed_policy.statements = [line for line in oci_iam.STATEMENTS if 'compartments' not in line]

    _ = oci_iam.mint_api_key(seeded, consumer=conventions.PHYSICAL, seed_entry=SEED_ENTRY, connect=tenancy)

    # The converge rides the mint rather than living in a verb of its own: the
    # mint is the one command that needs the statement, and a converge an
    # operator has to remember is one that is forgotten -- with the failure
    # landing as a refusal to create the compartment, mid-run.
    assert seed_policy.statements == list(oci_iam.STATEMENTS)


@dataclass
class LaggingIdentity(FakeIdentity):
    """An identity endpoint the new key has not reached yet.

    Listing keys as the freshly minted user fails with 401 for a while, the
    way the real service does before the key propagates.
    """

    lag: int = 2
    denied: int = 0

    def check_read_lag(self) -> None:
        # What lags is the freshly uploaded key -- on the legacy and the
        # domains endpoint alike -- so an empty user (the pre-mint quota
        # check) answers normally.
        if any(self.keys.values()) and self.denied < self.lag:
            self.denied += 1
            raise oci.exceptions.ServiceError(
                status=401,
                code='NotAuthenticated',
                headers=dict[str, str](),
                message='required information was not provided',
            )

    def list_api_keys(self, user_id: str) -> Response:
        self.check_read_lag()
        return super().list_api_keys(user_id)


def test_verification_outwaits_key_propagation(
    kit: kdbx.KdbxStore, root: masters.Credential, monkeypatch: pytest.MonkeyPatch
) -> None:
    # One poll consults the domain and then the legacy fallback, so one
    # interval of patience clears two denials.
    tenancy = Tenancy(identity=LaggingIdentity(lag=4))
    naps: list[float] = []
    monkeypatch.setattr(oci_iam.time, 'sleep', naps.append)

    user_id = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)

    # Four denials, two endpoints consulted per poll: two intervals, no more.
    assert naps == [oci_iam.PROPAGATION_INTERVAL] * 2
    private_pem = oci_iam.load_seed(kit, SEED_ENTRY).private_key
    assert oci_iam.fingerprint(private_pem) in tenancy.identity.keys[user_id]


def test_a_persistent_401_is_raised_when_the_deadline_passes(
    kit: kdbx.KdbxStore, root: masters.Credential, monkeypatch: pytest.MonkeyPatch
) -> None:
    tenancy = Tenancy(identity=LaggingIdentity(lag=10_000))
    clock = iter(float(tick) for tick in range(0, 10_000, 60))
    monkeypatch.setattr(oci_iam.time, 'monotonic', lambda: next(clock))

    def no_nap(_interval: float) -> None:
        return None

    monkeypatch.setattr(oci_iam.time, 'sleep', no_nap)

    with pytest.raises(oci.exceptions.ServiceError):
        _ = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)


def test_an_orphaned_key_is_swept_when_the_seed_is_recreated(
    kit: kdbx.KdbxStore, tenancy: Tenancy, root: masters.Credential, tmp_path: Path
) -> None:
    # A run that died between upload and store: the key exists at OCI, its
    # private half exists nowhere.
    _ = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)
    second = kdbx.KdbxStore.create(tmp_path / 'second.kdbx', PASSWORD)

    user_id = oci_iam.create_seed(root=root, seeds=second, seed_entry=SEED_ENTRY, connect=tenancy)

    # Only the key whose private half was just stored survives; a user holds
    # at most three keys, so orphans would eventually block minting.
    private_pem = oci_iam.load_seed(second, SEED_ENTRY).private_key
    assert tenancy.identity.keys[user_id] == [oci_iam.fingerprint(private_pem)]


@dataclass
class ShimRefusals(FakeIdentity):
    """A legacy layer that refuses some of the endpoints the domain also serves.

    Which ones is a parameter because live runs have met several shapes of the
    same defect: `DeleteApiKey` refused to everyone every time, `ListApiKeys`
    refused intermittently to the key's own user minutes after serving the
    identical call, and `CreateUser` refused for a field it cannot represent.
    The domains endpoints keep working throughout, which is the whole reason
    those calls go there.
    """

    #: Endpoints refused every time.
    refuses: frozenset[str] = frozenset()
    #: Endpoints refused the first time and taken afterwards -- the shape a
    #: caller that treats one 401 as final gives up on for good.
    refuses_once: set[str] = field(default_factory=set[str])

    def check_shim(self, endpoint: str) -> None:
        super().check_shim(endpoint)
        if endpoint in self.refuses_once:
            self.refuses_once.discard(endpoint)
            raise _shim_refusal(endpoint)
        if endpoint in self.refuses:
            raise _shim_refusal(endpoint)


@dataclass
class RefusingIdentity(ShimRefusals):
    """A tenancy whose legacy identity layer refuses key deletion outright.

    What an identity-domains tenancy does with
    `DELETE /users/{id}/apiKeys/{fingerprint}`: refused for the account root
    and for the key's own user alike, every time. Its domains endpoint still
    works, which is the whole reason deletion goes there.
    """

    refuses: frozenset[str] = frozenset({'DeleteApiKey'})


@dataclass
class UnreadableIdentity(RefusingIdentity):
    """A tenancy whose legacy layer refuses even `list_api_keys` to the seed.

    Observed live: the identical listing worked for hours as the key's own
    user, then answered 401 IdcsConversionError. The domains endpoint kept
    working throughout, which is why listing goes there when a domain is
    known.
    """

    refuses: frozenset[str] = frozenset({'DeleteApiKey', 'ListApiKeys'})


@dataclass
class HiddenDomains(FakeIdentity):
    """A tenancy that will not name its identity domains to this caller.

    Reading them is an administrator's call; a seed whose policy covers
    users, groups and policies need not have it. This is what a kit written
    before the domain attribute meets when it tries to discover one.
    """

    def list_domains(self, compartment_id: str) -> Response:
        raise oci.exceptions.ServiceError(
            status=404,
            code='NotAuthorizedOrNotFound',
            headers=dict[str, str](),
            message='Authorization failed or requested resource not found',
        )


@dataclass
class SealedIdentity(RefusingIdentity, HiddenDomains):
    """Both refusals at once: no legacy delete, and no domain to reach.

    The only state in which a superseded key really cannot be retired, and
    the one the console errand exists for.
    """


@dataclass
class FlakyDeletes(FakeIdentity):
    """A tenancy that refuses a whole delete attempt and takes the next one.

    Observed live: a sweep running as a key minted seconds earlier could not
    delete the key it superseded, and the identical delete for the same
    fingerprint and user succeeded moments later. The refusal carries no
    `code` at all -- status and message are all it says -- which is why a log
    line naming only the code says nothing.

    The count is in calls, not attempts, because one attempt is two calls:
    the domain delete and then the legacy fallback. Two is therefore the
    smallest refusal that is a refusal of the operation rather than of one of
    its endpoints -- and the operation is what the live failure lost.
    """

    refusals: int = 2
    refused: int = 0

    def check_delete_flake(self) -> None:
        if self.refused < self.refusals:
            self.refused += 1
            raise oci.exceptions.ServiceError(
                status=401,
                code=None,
                headers=dict[str, str](),
                message='The required information to complete authentication was not provided.',
            )


def _same_tenancy(identity: FakeIdentity) -> FakeIdentity:
    """The same tenancy, seen by a caller that may read its identity domains.

    State is shared rather than copied: what differs between the two views is
    the caller, not the account.
    """
    return FakeIdentity(
        groups=identity.groups,
        users=identity.users,
        policies=identity.policies,
        memberships=identity.memberships,
        keys=identity.keys,
        uploaded=identity.uploaded,
    )


def test_the_row_records_the_identity_domain(kit: kdbx.KdbxStore, tenancy: Tenancy, root: masters.Credential) -> None:
    _ = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)

    # Discovered with the account root, at the one moment it is in hand, and
    # stored beside the tenancy OCID: rotation retires keys through the
    # domains API and must never need the root to find it.
    assert kit.attribute(SEED_ENTRY, entries.OCI_DOMAIN_ATTRIBUTE) == DOMAIN_URL
    assert oci_iam.load_domain(kit, SEED_ENTRY) == DOMAIN_URL


def test_keys_are_retired_through_the_domain_not_the_legacy_call(
    kit: kdbx.KdbxStore, root: masters.Credential, tmp_path: Path
) -> None:
    tenancy = Tenancy(identity=RefusingIdentity())
    _ = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)
    second = kdbx.KdbxStore.create(tmp_path / 'second.kdbx', PASSWORD)

    user_id = oci_iam.create_seed(root=root, seeds=second, seed_entry=SEED_ENTRY, connect=tenancy)

    # The legacy delete is refused for everyone in this tenancy, so the
    # orphan can only have gone through the domain's self-service endpoint --
    # signed as the seed's own new key.
    kept = oci_iam.fingerprint(oci_iam.load_seed(second, SEED_ENTRY).private_key)
    assert tenancy.identity.keys[user_id] == [kept]
    deletions = [(call.user, call.fingerprint, call.operation) for call in tenancy.made(DELETIONS)]
    assert deletions == [(user_id, kept, 'delete_my_api_key')]


def test_rotation_retires_through_the_domain_the_row_names(
    kit: kdbx.KdbxStore, root: masters.Credential, tmp_path: Path
) -> None:
    tenancy = Tenancy(identity=RefusingIdentity())
    user_id = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)
    successor = kdbx.KdbxStore.create(tmp_path / 'successor.kdbx', PASSWORD)

    current = oci_iam.rotate_seed(kit, seed_entry=SEED_ENTRY, into=successor, connect=tenancy)

    # No account root is borrowed: the URL comes off the row, and the
    # predecessor goes even though the legacy call would refuse it.
    assert tenancy.identity.keys[user_id] == [current]
    assert successor.attribute(SEED_ENTRY, entries.OCI_DOMAIN_ATTRIBUTE) == DOMAIN_URL


def test_a_re_mint_retires_its_predecessor_through_the_domain_the_seed_row_names(
    kit: kdbx.KdbxStore, root: masters.Credential
) -> None:
    tenancy = Tenancy(identity=RefusingIdentity())
    _ = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)
    drill = 'ocid1.compartment.oc1..drill'
    previous = _delivered(
        oci_iam.mint_api_key(
            kit, consumer=conventions.PHYSICAL, compartment_id=drill, seed_entry=SEED_ENTRY, connect=tenancy
        )
    )

    current = _delivered(
        oci_iam.mint_api_key(
            kit, consumer=conventions.PHYSICAL, compartment_id=drill, seed_entry=SEED_ENTRY, connect=tenancy
        )
    )

    # The sweep signs as the consumer's new key, and that session speaks the
    # domain the seed's row names: the legacy delete is refused for everyone
    # here, so a sweep without the domain would leave the predecessor on the
    # user, and every later rotation would add one more until the quota
    # refuses the mint.
    assert previous.fingerprint != current.fingerprint
    assert tenancy.identity.keys[current.user] == [current.fingerprint]


def test_a_row_written_before_the_domain_finds_it_at_rotation(kit: kdbx.KdbxStore, root: masters.Credential) -> None:
    hidden = HiddenDomains()
    user_id = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=Tenancy(identity=hidden))
    assert entries.OCI_DOMAIN_ATTRIBUTE not in kit.attributes(SEED_ENTRY)

    tenancy = Tenancy(identity=_same_tenancy(hidden))
    current = oci_iam.rotate_seed(kit, seed_entry=SEED_ENTRY, connect=tenancy)

    # Where the tenancy will tell the seed, no repair is needed: rotation
    # discovers the domain, retires through it, and writes it onto the row.
    assert tenancy.identity.keys[user_id] == [current]
    assert kit.attribute(SEED_ENTRY, entries.OCI_DOMAIN_ATTRIBUTE) == DOMAIN_URL


def test_a_domain_that_cannot_be_discovered_names_the_repair(
    kit: kdbx.KdbxStore, root: masters.Credential, caplog: pytest.LogCaptureFixture
) -> None:
    tenancy = Tenancy(identity=SealedIdentity())
    _ = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)
    caplog.clear()

    _ = oci_iam.rotate_seed(kit, seed_entry=SEED_ENTRY, connect=tenancy)

    # The one thing a rotation must not do is require the account root, so a
    # tenancy that will not answer the seed gets a warning naming the errand
    # rather than a failure -- and the successor still stands.
    assert DOMAIN_REPAIR in named_leaves(caplog.text)
    assert entries.OCI_DOMAIN_ATTRIBUTE not in kit.attributes(SEED_ENTRY)


def test_the_repair_reads_the_domain_with_the_account_root(kit: kdbx.KdbxStore, root: masters.Credential) -> None:
    sealed = SealedIdentity()
    _ = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=Tenancy(identity=sealed))

    url = oci_iam.adopt_domain(kit, seed_entry=SEED_ENTRY, root=root, connect=Tenancy(identity=_same_tenancy(sealed)))

    # One command, one borrowing of the root, and the row can retire its own
    # keys from then on.
    assert url == DOMAIN_URL
    assert oci_iam.load_domain(kit, SEED_ENTRY) == DOMAIN_URL


def test_adopting_a_domain_from_an_unrecorded_tenancy_records_nothing(
    kit: kdbx.KdbxStore, root: masters.Credential, monkeypatch: pytest.MonkeyPatch
) -> None:
    sealed = SealedIdentity()
    _ = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=Tenancy(identity=sealed))
    with_tenancy_ocid(monkeypatch, ELSEWHERE)
    tenancy = Tenancy(identity=_same_tenancy(sealed))

    # Both accounts are named, because which of the two is stale -- a root
    # typed for another tenancy, or an OCID recorded wrong -- is the operator's
    # question and neither one alone answers it.
    with pytest.raises(masters.CredentialRejected) as refused:
        _ = oci_iam.adopt_domain(kit, seed_entry=SEED_ENTRY, root=root, connect=tenancy)
    assert TENANCY in str(refused.value)
    assert ELSEWHERE in str(refused.value)

    # This command's whole effect is the URL it records, so the row is what a
    # refusal has to leave untouched -- a foreign one written here would be
    # accepted at the time and would split every later rotation between two
    # tenancies. Held above the authorization besides, so the account root is
    # never carried into a tenancy this installation does not manage and that
    # tenancy's identity domains are never listed.
    assert entries.OCI_DOMAIN_ATTRIBUTE not in kit.attributes(SEED_ENTRY)
    assert tenancy.connections == []
    assert tenancy.domain_connections == []


def test_the_tenancys_domains_come_back_as_records(tenancy: Tenancy, root: masters.Credential) -> None:
    # The listing is read into what picking one takes and nothing else: the
    # endpoint to address, whether it is the default, and the name the
    # refusal above puts in front of an operator.
    iam = oci_iam.Iam.authorize(TENANCY, ROOT_USER, root['private-key'], connect=tenancy)

    assert iam.domains() == [oci_iam.TenancyDomain(url=DOMAIN_URL, display_name='Default', kind='DEFAULT')]


def test_a_session_carries_the_endpoint_its_domain_was_opened_at(tenancy: Tenancy, root: masters.Credential) -> None:
    iam = oci_iam.Iam.authorize(TENANCY, ROOT_USER, root['private-key'], connect=tenancy, domain_url=DOMAIN_URL)

    # The client and the endpoint it was opened at are one value, which is
    # what a session hands on to the session of a key it has just minted.
    assert iam.domain is not None
    assert iam.domain.url == DOMAIN_URL
    assert iam.domain_url == DOMAIN_URL


def test_a_session_without_a_domain_names_no_endpoint(tenancy: Tenancy, root: masters.Credential) -> None:
    iam = oci_iam.Iam.authorize(TENANCY, ROOT_USER, root['private-key'], connect=tenancy)

    # A tenancy that has no domains, and a row written before the attribute
    # existed, are the same state here: no client and no endpoint, never one
    # without the other.
    assert iam.domain is None
    assert iam.domain_url is None


def test_a_domain_cannot_be_opened_without_saying_where(tenancy: Tenancy) -> None:
    # An endpoint no client was opened at, and a client whose endpoint nobody
    # recorded, are both half a domain: a rotation would either address the
    # domains API with no client or mint a successor it cannot tell where to
    # look, so the two are one argument list.
    client = FakeDomain(identity=tenancy.identity, user_id=ROOT_USER)

    with pytest.raises(TypeError, match='url'):
        _ = oci_iam.Domain(client=client)  # pyright: ignore[reportCallIssue]


def test_a_session_cannot_be_opened_without_the_user_it_signs_as(tenancy: Tenancy) -> None:
    # The caller is what tells the self-service half of the domains API from
    # the administrative one. A session that did not know whose it was would
    # match no subject at all and would send every self-service call to the
    # endpoints that need domain-admin rights, which the seed does not hold.
    with pytest.raises(TypeError, match='caller'):
        _ = oci_iam.Iam(tenancy=TENANCY, identity=tenancy.identity)  # pyright: ignore[reportCallIssue]


def test_a_key_signs_only_while_it_is_on_its_user(tenancy: Tenancy) -> None:
    # The fake refuses what the service refuses: a signature from a key its
    # user does not hold. Without it, a session that deleted its own key would
    # go on working here and nowhere else.
    user = 'ocid1.user.oc1..someone'
    pair = oci_iam.generate_key()
    stranger = oci_iam.generate_key().private_pem
    _ = tenancy.identity.register_key(user, pair.public_pem)
    held = oci_iam.fingerprint(pair.private_pem)

    assert oci_iam.Iam.authorize(TENANCY, user, pair.private_pem, connect=tenancy).key_fingerprints(user) == [held]
    with pytest.raises(oci.exceptions.ServiceError, match='not accepted'):
        _ = oci_iam.Iam.authorize(TENANCY, user, stranger, connect=tenancy).key_fingerprints(user)
    tenancy.identity.keys[user] = []
    with pytest.raises(oci.exceptions.ServiceError, match='not accepted'):
        _ = oci_iam.Iam.authorize(TENANCY, user, pair.private_pem, connect=tenancy).key_fingerprints(user)


def test_a_refused_sweep_does_not_fail_the_bring_up(
    kit: kdbx.KdbxStore, root: masters.Credential, tmp_path: Path
) -> None:
    tenancy = Tenancy(identity=SealedIdentity())
    _ = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)
    second = kdbx.KdbxStore.create(tmp_path / 'second.kdbx', PASSWORD)

    # The seed is stored and returned; the orphan stays behind as a console
    # errand rather than a crash.
    user_id = oci_iam.create_seed(root=root, seeds=second, seed_entry=SEED_ENTRY, connect=tenancy)

    private_pem = oci_iam.load_seed(second, SEED_ENTRY).private_key
    assert oci_iam.fingerprint(private_pem) in tenancy.identity.keys[user_id]
    assert len(tenancy.identity.keys[user_id]) == 2


def test_the_sweep_runs_as_the_seed_itself(kit: kdbx.KdbxStore, root: masters.Credential, tmp_path: Path) -> None:
    tenancy = Tenancy()
    _ = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)
    second = kdbx.KdbxStore.create(tmp_path / 'second.kdbx', PASSWORD)

    user_id = oci_iam.create_seed(root=root, seeds=second, seed_entry=SEED_ENTRY, connect=tenancy)

    # The orphan's deletion is signed by the key the row now holds, not by the
    # account root that minted it. The root would not be refused: it is the
    # domain administrator, and an identity-domains tenancy refuses the legacy
    # delete to the seed just as it does to the root (docs/credentials.md
    # §4.3). The sweep is the self-service one every path runs, a rotation with
    # no root in hand included, and it needs nothing but authentication.
    kept = oci_iam.fingerprint(oci_iam.load_seed(second, SEED_ENTRY).private_key)
    assert [(call.user, call.fingerprint) for call in tenancy.made(DELETIONS)] == [(user_id, kept)]
    assert tenancy.identity.keys[user_id] == [kept]


def test_a_refused_sweep_does_not_fail_rotation_either(
    kit: kdbx.KdbxStore, root: masters.Credential, tmp_path: Path
) -> None:
    tenancy = Tenancy(identity=SealedIdentity())
    _ = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)

    current = oci_iam.rotate_seed(kit, seed_entry=SEED_ENTRY, connect=tenancy)

    # The successor is minted and stored; the predecessor survives as a
    # console errand rather than blocking the rotation.
    private_pem = oci_iam.load_seed(kit, SEED_ENTRY).private_key
    assert oci_iam.fingerprint(private_pem) == current


def test_a_transient_refusal_is_outwaited_instead_of_becoming_an_errand(
    kit: kdbx.KdbxStore, root: masters.Credential, caplog: pytest.LogCaptureFixture
) -> None:
    flaky = FlakyDeletes()
    tenancy = Tenancy(identity=flaky)
    user_id = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)
    (predecessor,) = flaky.keys[user_id]
    caplog.clear()

    current = oci_iam.rotate_seed(kit, seed_entry=SEED_ENTRY, connect=tenancy)

    # The refusal really happened, and the predecessor is gone anyway: a
    # sweep that gave up on the first answer would have left it standing and
    # sent an operator to the console for a key the next call would have
    # taken.
    assert flaky.refused == flaky.refusals
    assert flaky.keys[user_id] == [current]
    assert not _warned(caplog, predecessor)


def test_a_refusal_that_outlives_the_deadline_is_logged_with_what_it_said(
    kit: kdbx.KdbxStore, root: masters.Credential, caplog: pytest.LogCaptureFixture
) -> None:
    tenancy = Tenancy(identity=SealedIdentity())
    user_id = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)
    (predecessor,) = tenancy.identity.keys[user_id]
    caplog.clear()

    _ = oci_iam.rotate_seed(kit, seed_entry=SEED_ENTRY, connect=tenancy)

    # Status and message, not the code alone: an identity-domains refusal
    # carries no code, so a line naming only that one says nothing about what
    # was refused or why.
    assert _warned(caplog, predecessor, str(cast('int', _shim_refusal('DeleteApiKey').status)))
    assert 'Client is unauthorized' in caplog.text


def test_rotation_sweeps_as_the_successor_not_the_predecessor(
    kit: kdbx.KdbxStore, tenancy: Tenancy, root: masters.Credential
) -> None:
    user_id = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)
    tenancy.calls.clear()

    current = oci_iam.rotate_seed(kit, seed_entry=SEED_ENTRY, connect=tenancy)

    # Deleting with the predecessor's own session would saw off the key it
    # signs with mid-sweep; the predecessor's deletion is signed as the
    # successor.
    assert [(call.user, call.fingerprint) for call in tenancy.made(DELETIONS)] == [(user_id, current)]
    assert tenancy.identity.keys[user_id] == [current]


def test_rotation_makes_room_before_minting(kit: kdbx.KdbxStore, tenancy: Tenancy, root: masters.Credential) -> None:
    user_id = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)
    # Fill the quota with orphans behind the stored key's back.
    for _ in range(oci_iam.KEY_QUOTA - 1):
        public_pem = oci_iam.generate_key().public_pem
        _ = tenancy.identity.upload_api_key(user_id, oci.identity.models.CreateApiKeyDetails(key=public_pem))

    current = oci_iam.rotate_seed(kit, seed_entry=SEED_ENTRY, connect=tenancy)

    # The orphans were swept to make room, the successor minted, the
    # predecessor retired: exactly one key stands.
    assert tenancy.identity.keys[user_id] == [current]


def test_a_full_consumer_user_says_its_live_key_cannot_be_told_apart(seeded: kdbx.KdbxStore, tenancy: Tenancy) -> None:
    drill = 'ocid1.compartment.oc1..drill'
    minted = _delivered(
        oci_iam.mint_api_key(
            seeded, consumer=conventions.PHYSICAL, compartment_id=drill, seed_entry=SEED_ENTRY, connect=tenancy
        )
    )
    for _ in range(oci_iam.KEY_QUOTA - 1):
        public_pem = oci_iam.generate_key().public_pem
        _ = tenancy.identity.upload_api_key(minted.user, oci.identity.models.CreateApiKeyDetails(key=public_pem))

    with pytest.raises(masters.CredentialRejected) as refusal:
        _ = oci_iam.mint_api_key(
            seeded, consumer=conventions.PHYSICAL, compartment_id=drill, seed_entry=SEED_ENTRY, connect=tenancy
        )

    # The other answer: this consumer's key is in a slot this program never
    # reads, delivered there as a secret, so it cannot say which of the three
    # is live. Naming one to keep here would be a guess.
    message = str(refusal.value)
    assert all(held in message for held in tenancy.identity.keys[minted.user])
    assert len(tenancy.identity.keys[minted.user]) == oci_iam.KEY_QUOTA


def test_a_full_user_no_key_of_which_can_go_names_the_errand(
    kit: kdbx.KdbxStore, root: masters.Credential, tmp_path: Path
) -> None:
    tenancy = Tenancy(identity=SealedIdentity())
    user_id = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)
    for _ in range(oci_iam.KEY_QUOTA - 1):
        public_pem = oci_iam.generate_key().public_pem
        _ = tenancy.identity.upload_api_key(user_id, oci.identity.models.CreateApiKeyDetails(key=public_pem))

    # The sweep is refused wholesale, so rotation must refuse to mint -- with
    # the fingerprints in hand, not a bare quota 400.
    with pytest.raises(masters.CredentialRejected) as refusal:
        _ = oci_iam.rotate_seed(kit, seed_entry=SEED_ENTRY, connect=tenancy)

    # Every held key is named.
    message = str(refusal.value)
    assert all(held in message for held in tenancy.identity.keys[user_id])
    assert len(tenancy.identity.keys[user_id]) == oci_iam.KEY_QUOTA

    # And on *this* path the live key is knowable -- the kit holds its private
    # half and the session signs with it -- so the refusal names it as the one
    # to keep. Telling a rotation that deleting all of them is safe would
    # invite spending the seed's own key, after which the row comes back only
    # from the account root. The errand has to end somewhere the operator can
    # act, so it names the re-run too.
    kept = oci_iam.fingerprint(oci_iam.load_seed(kit, SEED_ENTRY).private_key)
    # Named once, and once only. A message that says "keep X" and then lists X
    # among the ones to delete contradicts itself on the single point this
    # whole path turns on, and the operator resolves the contradiction at a
    # console with no way to check. Counting is what catches that: asserting
    # the list is complete and asserting the kept key is named both stay true
    # while it is in both halves.
    assert message.count(kept) == 1
    # And the errand ends at the repair, not at the symptom: a sweep that could
    # not make room is what a row predating its identity-domain attribute
    # produces, so clearing the strays by hand strands another next rotation.
    assert DOMAIN_REPAIR in named_leaves(message)


class Interrupted(RuntimeError):
    """A run that stopped mid-flight, the way a lost process or a 500 does."""


@dataclass
class Ledger:
    """One run's remote calls, and where it is to stop.

    Shared by every client a run is handed, because "the k-th call" has to
    mean the k-th call of the run: the legacy service and the identity domain
    are two endpoints of one operation, and a sweep that counted them apart
    would leave the crossing between them uncovered.
    """

    fail_at: int | None = None
    when: str = 'after'
    calls: list[str] = field(default_factory=list[str])


class Interruptible:
    """A client that counts remote calls and stops the run at the k-th.

    Two ways to stop, because they leave different worlds behind: `before`
    never reaches the service, `after` lets the service act and loses the
    answer -- which is the one that strands a key whose private half the
    caller never got to store.
    """

    def __init__(self, target: Any, ledger: Ledger) -> None:
        self.target: Any = target
        self.ledger: Ledger = ledger

    def __getattr__(self, name: str) -> Any:
        target = getattr(self.target, name)

        def counted(*args: Any, **kwargs: Any) -> Any:
            self.ledger.calls.append(name)
            fatal = len(self.ledger.calls) == self.ledger.fail_at
            if fatal and self.ledger.when == 'before':
                raise Interrupted(f'call {self.ledger.fail_at} ({name}) never reached the service')
            result = target(*args, **kwargs)
            if fatal:
                raise Interrupted(f'call {self.ledger.fail_at} ({name}) reached the service; the answer was lost')
            return result

        return counted


@dataclass
class FaultyTenancy:
    """`Tenancy`, with every client it hands out wired through one ledger."""

    identity: FakeIdentity = field(default_factory=FakeIdentity)
    connections: list[tuple[str, str]] = field(default_factory=list[tuple[str, str]])
    fail_at: int | None = None
    when: str = 'after'
    ledger: Ledger = field(default_factory=Ledger)

    def __post_init__(self) -> None:
        self.ledger = Ledger(fail_at=self.fail_at, when=self.when)

    def __call__(
        self, tenancy: str, user: str, private_key_pem: str, *, domain_url: str | None = None
    ) -> Interruptible:
        self.connections.append((user, oci_iam.fingerprint(private_key_pem)))
        if domain_url is not None:
            return Interruptible(FakeDomain(identity=self.identity, user_id=user, admin=user == ROOT_USER), self.ledger)
        return Interruptible(self.identity, self.ledger)

    @property
    def counted(self) -> int:
        return len(self.ledger.calls)


def _kit_never_lies(kit: kdbx.KdbxStore, identity: FakeIdentity) -> None:
    """Whatever the kit holds must be a key the tenancy would accept.

    The invariant an interrupted run is most likely to break: a row written
    before the key works, or left behind after the key was deleted, is a kit
    that answers a question wrongly rather than not at all.
    """
    if not kit.has(SEED_ENTRY):
        return
    row = oci_iam.load_seed(kit, SEED_ENTRY)
    user_id, private_pem = row.user, row.private_key
    assert oci_iam.fingerprint(private_pem) in identity.keys.get(user_id, []), 'the kit holds a key the tenancy has not'


def _keys_are_bounded(identity: FakeIdentity) -> None:
    """No user may collect more keys than it can hold; the quota is three."""
    for user_id, held in identity.keys.items():
        assert len(held) <= oci_iam.KEY_QUOTA, f'{user_id} holds {len(held)} keys'


def _fresh_root() -> masters.Credential:
    private_pem = oci_iam.generate_key().private_pem
    return masters.Credential(
        root=masters.ROOTS[masters.OCI],
        values={
            masters.OCI_TENANCY: TENANCY,
            masters.OCI_USER: ROOT_USER,
            masters.OCI_PRIVATE_KEY: private_pem,
        },
    )


def _create(tenancy: FaultyTenancy, kit: kdbx.KdbxStore) -> None:
    _ = oci_iam.create_seed(root=_fresh_root(), seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)


def _rotate(tenancy: FaultyTenancy, kit: kdbx.KdbxStore) -> None:
    _ = oci_iam.rotate_seed(kit, seed_entry=SEED_ENTRY, connect=tenancy)


def _calls_made(operation: Callable[[FaultyTenancy, kdbx.KdbxStore], None], *, prepared: bool) -> int:
    """How many remote calls one uninterrupted run of `operation` makes.

    Measured rather than written down, so the sweep below covers exactly the
    calls the operation makes today and widens by itself when it grows one.
    It runs at import, before any fixture exists, so it puts `oci_iam`'s
    waits on the simulated clock itself rather than leaving them to
    `unhurried`.
    """
    tenancy = FaultyTenancy()
    kit = MemoryKit()
    with pytest.MonkeyPatch.context() as patch:
        with_tenancy_ocid(patch, TENANCY)
        _ = oci_clock.install(patch)
        if prepared:
            _create(tenancy, kit)
        before = tenancy.counted
        operation(tenancy, kit)
    return tenancy.counted - before


CREATE_CALLS = _calls_made(_create, prepared=False)
ROTATE_CALLS = _calls_made(_rotate, prepared=True)

#: Both ways a run can stop at call k: without the service having acted, and
#: with the service having acted and the answer lost on the way back. The
#: second is the one that strands a key nobody holds the private half of.
CRASH_POINTS = 'before', 'after'


def _survived(tenancy: FaultyTenancy, kit: kdbx.KdbxStore) -> None:
    """The invariants an interrupted run has to leave standing.

    Checked after the crash and again after the re-run, because a kit that
    lies is just as wrong while the operator is still deciding whether to
    re-run it.
    """
    _kit_never_lies(kit, tenancy.identity)
    _keys_are_bounded(tenancy.identity)


@pytest.mark.parametrize('when', CRASH_POINTS)
@pytest.mark.parametrize('failing_call', range(1, CREATE_CALLS + 1))
def test_creating_the_seed_heals_from_a_failure_at_any_call(failing_call: int, when: str) -> None:
    identity = FakeIdentity()
    kit = MemoryKit()
    crashed = FaultyTenancy(identity=identity, fail_at=failing_call, when=when)

    with pytest.raises(Interrupted):
        _create(crashed, kit)
    _survived(crashed, kit)

    # 'Idempotent by probing' (docs/credentials.md) means exactly this: the
    # repair is the same command, with nothing remembered about where it
    # stopped.
    healed = FaultyTenancy(identity=identity)
    _create(healed, kit)

    _survived(healed, kit)
    row = oci_iam.load_seed(kit, SEED_ENTRY)
    user_id, private_pem = row.user, row.private_key
    # And the orphan a lost run left behind is gone, not merely tolerated:
    # the user holds one key, the one the kit holds the private half of.
    assert identity.keys[user_id] == [oci_iam.fingerprint(private_pem)]


@pytest.mark.parametrize('when', CRASH_POINTS)
@pytest.mark.parametrize('failing_call', range(1, ROTATE_CALLS + 1))
def test_rotating_the_seed_heals_from_a_failure_at_any_call(failing_call: int, when: str) -> None:
    identity = FakeIdentity()
    kit = MemoryKit()
    _create(FaultyTenancy(identity=identity), kit)
    crashed = FaultyTenancy(identity=identity, fail_at=failing_call, when=when)

    with pytest.raises(Interrupted):
        _rotate(crashed, kit)
    # A rotation interrupted anywhere leaves a working seed: whichever key the
    # kit holds afterwards, predecessor or successor, still authenticates.
    _survived(crashed, kit)

    healed = FaultyTenancy(identity=identity)
    _rotate(healed, kit)

    _survived(healed, kit)
    row = oci_iam.load_seed(kit, SEED_ENTRY)
    user_id, private_pem = row.user, row.private_key
    assert identity.keys[user_id] == [oci_iam.fingerprint(private_pem)]


def _rotate_into(tenancy: FaultyTenancy, kit: kdbx.KdbxStore, successor: kdbx.KdbxStore) -> None:
    _ = oci_iam.rotate_seed(kit, seed_entry=SEED_ENTRY, into=successor, connect=tenancy)


def _rotate_into_a_fresh_kit(tenancy: FaultyTenancy, kit: kdbx.KdbxStore) -> None:
    _rotate_into(tenancy, kit, MemoryKit())


ROTATE_INTO_CALLS = _calls_made(_rotate_into_a_fresh_kit, prepared=True)

#: The three ways a key gets onto a user, as the fake tenancy names them: the
#: domain's self-service create, its administrative create, and the legacy
#: upload. A resume that mints shows as any one of them.
MINTS = frozenset({'create_my_api_key', 'create_api_key', 'upload_api_key'})


@pytest.mark.parametrize('when', CRASH_POINTS)
@pytest.mark.parametrize('failing_call', range(1, ROTATE_INTO_CALLS + 1))
def test_rotating_into_a_second_kit_heals_from_a_failure_at_any_call(failing_call: int, when: str) -> None:
    identity = FakeIdentity()
    kit = MemoryKit()
    successor = MemoryKit()
    _create(FaultyTenancy(identity=identity), kit)
    retired = oci_iam.load_seed(kit, SEED_ENTRY).private_key
    crashed = FaultyTenancy(identity=identity, fail_at=failing_call, when=when)

    with pytest.raises(Interrupted):
        _rotate_into(crashed, kit, successor)
    # Whichever kit the interruption left the live key in, that kit does not
    # lie about it: the successor names a key the tenancy has or nothing, and
    # where it names nothing the retired kit's key still authenticates.
    _survived(crashed, successor)
    stored = oci_iam.holds_seed(successor, SEED_ENTRY)
    if not stored:
        _kit_never_lies(kit, identity)
    held = oci_iam.fingerprint(oci_iam.load_seed(successor, SEED_ENTRY).private_key) if stored else None

    # The repair is the same command into the same successor.
    healed = FaultyTenancy(identity=identity)
    _rotate_into(healed, kit, successor)

    _survived(healed, successor)
    row = oci_iam.load_seed(successor, SEED_ENTRY)
    assert identity.keys[row.user] == [oci_iam.fingerprint(row.private_key)]
    # A successor that already held its key keeps it, and the re-run mints
    # nothing: a second mint would replace the only private half of a key
    # the first run may already have swept the predecessor as.
    minted = [call for call in healed.ledger.calls if call in MINTS]
    if held is not None:
        assert minted == []
        assert oci_iam.fingerprint(row.private_key) == held
    else:
        assert len(minted) == 1
    # §4.2: the retired kit is never written, whichever path the re-run took.
    assert oci_iam.load_seed(kit, SEED_ENTRY).private_key == retired


@dataclass
class ShimlessIdentity(ShimRefusals):
    """A tenancy whose legacy identity layer answers nothing the domain owns.

    Users, groups, memberships and API keys live in the identity domain, and
    the legacy endpoints for them are a conversion shim over it that a live
    bring-up found unreliable in every direction. This is that tenancy with
    the shim taken away entirely: whatever still works here worked through the
    domain, which is what makes it worth asserting.

    Policies, compartments and `list_domains` are IAM's own concepts rather
    than the domain's, so they keep answering.
    """

    refuses: frozenset[str] = frozenset(SHIMMED_ENDPOINTS)


def test_the_seed_is_built_in_the_identity_domain(kit: kdbx.KdbxStore, root: masters.Credential) -> None:
    tenancy = Tenancy(identity=ShimlessIdentity())

    user_id = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)

    # Nothing the domain owns could have come from the legacy layer here, so
    # the user, the group, the membership and the first key are each proof
    # that the call went to the domain -- named one by one, because each is a
    # separate endpoint that has to be right on its own.
    assert tenancy.policy.served.count('create_user') == 1
    assert tenancy.policy.served.count('create_group') == 1
    assert tenancy.policy.served.count('patch_group') == 1
    assert tenancy.policy.served.count('create_api_key') == 1
    assert [user.name for user in tenancy.identity.users.values()] == [oci_iam.SEED_NAME]
    assert (user_id, next(iter(tenancy.identity.groups))) in tenancy.identity.memberships
    private_pem = oci_iam.load_seed(kit, SEED_ENTRY).private_key
    assert tenancy.identity.keys[user_id] == [oci_iam.fingerprint(private_pem)]
    # The policy is IAM's own concept, not the domain's, and stays legacy.
    assert [policy.statements for policy in tenancy.identity.policies.values()] == [list(oci_iam.STATEMENTS)]


def test_the_seed_is_reused_rather_than_remade_in_the_domain(kit: kdbx.KdbxStore, root: masters.Credential) -> None:
    tenancy = Tenancy(identity=ShimlessIdentity())
    _ = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)

    _ = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)

    # The domain search is what makes the second run a no-op, so it has to
    # find what the first run made rather than collide with it.
    assert tenancy.policy.served.count('create_user') == 1
    assert tenancy.policy.served.count('create_group') == 1
    assert len(tenancy.identity.users) == len(tenancy.identity.groups) == 1


def test_rotation_registers_the_successor_as_the_seed_itself(kit: kdbx.KdbxStore, root: masters.Credential) -> None:
    tenancy = Tenancy(identity=ShimlessIdentity())
    user_id = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)

    current = oci_iam.rotate_seed(kit, seed_entry=SEED_ENTRY, connect=tenancy)

    # The seed is not a domain administrator, so the administrative create
    # would be refused it and the legacy upload does not exist here: the only
    # way a successor can stand is the self-service endpoint, which takes no
    # subject because it can only ever mean the caller.
    assert tenancy.policy.served.count('create_my_api_key') == 1
    # And the administrative endpoint was used once in the whole story: by the
    # account root at bring-up, for a user that was not its own.
    assert tenancy.policy.served.count('create_api_key') == 1
    assert tenancy.identity.keys[user_id] == [current]


def test_a_tenancy_without_identity_domains_uses_the_legacy_calls(
    kit: kdbx.KdbxStore, root: masters.Credential, tmp_path: Path
) -> None:
    # `HiddenDomains` answers no domain to anyone, which is also what a
    # tenancy that simply has none looks like from here.
    tenancy = Tenancy(identity=HiddenDomains())

    user_id = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)
    successor = kdbx.KdbxStore.create(tmp_path / 'successor.kdbx', PASSWORD)
    current = oci_iam.rotate_seed(kit, seed_entry=SEED_ENTRY, into=successor, connect=tenancy)

    # Every call fell back to the legacy service and the whole flow still
    # completes: no domain endpoint was ever addressed, and the user, group,
    # membership, key and rotation are all there.
    assert tenancy.domain_connections == []
    assert tenancy.policy.served == []
    assert [user.name for user in tenancy.identity.users.values()] == [oci_iam.SEED_NAME]
    assert [group.name for group in tenancy.identity.groups.values()] == [oci_iam.SEED_NAME]
    assert (user_id, next(iter(tenancy.identity.groups))) in tenancy.identity.memberships
    assert tenancy.identity.keys[user_id] == [current]
    assert entries.OCI_DOMAIN_ATTRIBUTE not in successor.attributes(SEED_ENTRY)


def test_a_domain_that_refuses_a_call_falls_back_to_the_legacy_one(
    kit: kdbx.KdbxStore, root: masters.Credential
) -> None:
    # The refusal seen live runs both ways: the domain has answered 401 to a
    # call the legacy shim then took. Refusing user creation is the sharpest
    # case, because everything downstream is then named the legacy way.
    tenancy = Tenancy(policy=DomainPolicy(always=frozenset({'create_user'})))

    user_id = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)

    # The user came from the legacy call, so it is known only by its OCID --
    # which the domain will not accept as a group member or as a key's
    # subject, so those fall back in turn and the seed still stands.
    assert [user.name for user in tenancy.identity.users.values()] == [oci_iam.SEED_NAME]
    assert (user_id, next(iter(tenancy.identity.groups))) in tenancy.identity.memberships
    private_pem = oci_iam.load_seed(kit, SEED_ENTRY).private_key
    assert tenancy.identity.keys[user_id] == [oci_iam.fingerprint(private_pem)]


def test_a_domain_that_refuses_once_is_not_given_up_on(
    kit: kdbx.KdbxStore, root: masters.Credential, tmp_path: Path
) -> None:
    # The refusal that is not an answer: the identical call, same credential
    # and same subject, taken moments later. A run that treated the first 401
    # as final would leave the tenancy half legacy for good.
    tenancy = Tenancy(policy=DomainPolicy(once={'create_group', 'create_api_key'}))

    _ = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)
    second = kdbx.KdbxStore.create(tmp_path / 'second.kdbx', PASSWORD)
    user_id = oci_iam.create_seed(root=root, seeds=second, seed_entry=SEED_ENTRY, connect=tenancy)

    # Both refusals really happened and the legacy call carried the first run;
    # the second run found the domain willing and used it.
    assert tenancy.policy.once == set()
    assert tenancy.policy.served.count('create_api_key') == 1
    private_pem = oci_iam.load_seed(second, SEED_ENTRY).private_key
    assert tenancy.identity.keys[user_id] == [oci_iam.fingerprint(private_pem)]


def test_the_self_service_listing_is_not_used_for_another_users_keys(tenancy: Tenancy) -> None:
    # `Me` endpoints report the caller and nobody else, so the subject decides
    # which half of the domains API answers. Answering about a different user
    # with the caller's own keys would be worse than failing: the quota check
    # would pass on the wrong user's count and the sweep would retire the
    # wrong keys.
    private_pem = oci_iam.generate_key().private_pem
    tenancy.identity.keys[ROOT_USER] = ['the:root:key']
    tenancy.identity.keys['ocid1.user.oc1..kluster-seed'] = ['the:seed:key']
    iam = oci_iam.Iam.authorize(TENANCY, ROOT_USER, private_pem, connect=tenancy, domain_url=DOMAIN_URL)

    assert iam.key_fingerprints('ocid1.user.oc1..kluster-seed') == ['the:seed:key']
    assert iam.key_fingerprints(ROOT_USER) == ['the:root:key']
    # Administrative for somebody else, self-service for the caller, and the
    # legacy shim for neither.
    assert tenancy.policy.served == ['list_api_keys', 'list_my_api_keys']
    assert tenancy.identity.shim_calls == []


def test_another_users_keys_are_read_through_the_domain_not_the_shim(
    kit: kdbx.KdbxStore, root: masters.Credential
) -> None:
    # The live rotation drill failed here, on a read: the legacy listing
    # answered 401 IdcsConversionError minutes after serving the identical
    # call. Both halves of the domains API can list keys, so the subject
    # being somebody else is no reason to be exposed to the shim.
    tenancy = Tenancy(identity=UnreadableIdentity())
    user_id = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)
    iam = oci_iam.Iam.authorize(TENANCY, ROOT_USER, root['private-key'], connect=tenancy, domain_url=DOMAIN_URL)

    private_pem = oci_iam.load_seed(kit, SEED_ENTRY).private_key
    assert iam.key_fingerprints(user_id) == [oci_iam.fingerprint(private_pem)]


def test_another_users_key_is_retired_through_the_domain_not_the_shim(
    kit: kdbx.KdbxStore, root: masters.Credential
) -> None:
    # The administrative delete names the key by the id the administrative
    # listing gave it, so the two are one operation; the legacy delete is
    # refused to everyone in a tenancy with domains.
    tenancy = Tenancy(identity=RefusingIdentity())
    user_id = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)
    iam = oci_iam.Iam.authorize(TENANCY, ROOT_USER, root['private-key'], connect=tenancy, domain_url=DOMAIN_URL)
    private_pem = oci_iam.load_seed(kit, SEED_ENTRY).private_key

    iam.retire_key(user_id, oci_iam.fingerprint(private_pem))

    assert tenancy.identity.keys[user_id] == []
    assert tenancy.policy.served[-2:] == ['list_api_keys', 'delete_api_key']


def test_a_domain_resource_without_an_ocid_is_refused() -> None:
    # The OCID goes into the row and into every signing configuration that
    # follows; a SCIM id in its place would be stored, would look like an
    # answer, and would fail at the next authentication.
    with pytest.raises(masters.CredentialRejected):
        _ = oci_iam.Principal.domain(DomainResource(id='user-scim-id', ocid=''), kind='user')


def test_rotation_survives_a_legacy_layer_that_refuses_even_reads(
    kit: kdbx.KdbxStore, root: masters.Credential, tmp_path: Path
) -> None:
    tenancy = Tenancy(identity=UnreadableIdentity())
    user_id = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)
    successor = kdbx.KdbxStore.create(tmp_path / 'successor.kdbx', PASSWORD)

    current = oci_iam.rotate_seed(kit, seed_entry=SEED_ENTRY, into=successor, connect=tenancy)

    # Listing, verification and retirement all went through the domain: the
    # legacy layer answered 401 to every read and delete throughout.
    assert tenancy.identity.keys[user_id] == [current]
    private_pem = oci_iam.load_seed(successor, SEED_ENTRY).private_key
    assert oci_iam.fingerprint(private_pem) == current


def test_a_healthy_domain_is_never_asked_through_the_shim(
    kit: kdbx.KdbxStore, tenancy: Tenancy, root: masters.Credential, tmp_path: Path
) -> None:
    user_id = oci_iam.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)
    successor = kdbx.KdbxStore.create(tmp_path / 'successor.kdbx', PASSWORD)
    current = oci_iam.rotate_seed(kit, seed_entry=SEED_ENTRY, into=successor, connect=tenancy)

    # A bring-up and two rotations' worth of reads and writes, and not one of
    # them touched a conversion-shim endpoint: users, groups, membership and
    # every API-key read, write and delete were served by the domain. This is
    # what "the legacy client is for IAM-native concepts only" means when a
    # domain answers -- the shim is a fallback, never a step on the happy path.
    assert tenancy.identity.shim_calls == []
    assert tenancy.identity.keys[user_id] == [current]
    # Policies are IAM's own concept and are not shim-converted, so the legacy
    # client is still the one that wrote them.
    assert [policy.statements for policy in tenancy.identity.policies.values()] == [list(oci_iam.STATEMENTS)]


def _survives_a_bring_up_and_a_rotation(tenancy: Tenancy) -> None:
    """Build the seed and rotate it, and assert exactly one key is left standing.

    The whole flow rather than a single call, because which endpoint answers
    decides what shape the principal downstream has: a user found the legacy
    way is known only by its OCID, which the domain then refuses as a group
    member and as a key's subject. A refusal is survivable only if everything
    after it survives too.
    """
    kit = MemoryKit()
    user_id = oci_iam.create_seed(root=_fresh_root(), seeds=kit, seed_entry=SEED_ENTRY, connect=tenancy)

    current = oci_iam.rotate_seed(kit, seed_entry=SEED_ENTRY, connect=tenancy)

    assert tenancy.identity.keys[user_id] == [current]
    assert oci_iam.fingerprint(oci_iam.load_seed(kit, SEED_ENTRY).private_key) == current


@pytest.mark.parametrize('endpoint', SHIMMED_ENDPOINTS)
@pytest.mark.parametrize('shape', ('always', 'once'))
def test_a_refused_shim_endpoint_does_not_stop_the_seed(endpoint: str, shape: str) -> None:
    """No conversion-shim endpoint is load-bearing while the domain answers.

    The scan is over every shim-converted endpoint and both shapes the refusal
    takes live: refused for good, and refused once and served on the next
    identical call. A tenancy whose domain answers owes the shim nothing, so
    each of these is either never reached at all or falls back onto a call
    that is -- which is what the live drill's failed verification was not.
    """
    once = shape == 'once'
    refusals = ShimRefusals(
        refuses=frozenset() if once else frozenset({endpoint}),
        refuses_once={endpoint} if once else set[str](),
    )

    _survives_a_bring_up_and_a_rotation(Tenancy(identity=refusals))


@pytest.mark.parametrize('operation', DOMAIN_OPERATIONS)
def test_a_refused_domain_operation_falls_back_to_the_legacy_call(operation: str) -> None:
    """The fallback runs the other way too, one domain operation at a time.

    Either side has been seen to refuse a call the other then accepted, so the
    direction only says which client is tried first. The scan is what keeps
    that true as endpoints are added: a domains call whose legacy counterpart
    is missing strands the flow here rather than in a bring-up.
    """
    tenancy = Tenancy(policy=DomainPolicy(always=frozenset({operation})))

    _survives_a_bring_up_and_a_rotation(tenancy)

    assert operation not in tenancy.policy.served
