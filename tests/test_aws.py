"""The AWS credential family: what the seed can make, what the archive bucket's keys can do, and what a re-run leaves.

Each command runs against an AWS account in the process (`aws_account`), which
authorizes a call as IAM does, the permissions boundary included. So what a
key may do is asked of the account with the key, and no case reads the
policy the program wrote.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, override

import pytest
from aws_account import ACCOUNT_ID, AwsAccount, refusal
from fake_kubeseal import sealed_as_marked
from fake_pulumi import RecordedPulumi
from memory_kit import MemoryKit

from kluster import conventions
from kluster.lib import Refused
from kluster.scripts.credentials import aws, derived, entries, pulumi_config, sealing
from kluster.scripts.credentials.delivery import Delivery
from kluster.scripts.credentials.masters import CredentialRejected

SEED_ENTRY = entries.SEEDS['aws'].entry
BUCKET = conventions.BUCKET_ARCHIVE
ROLES = [pytest.param(aws.MANAGEMENT, id='management'), pytest.param(aws.WRITER, id='writer')]

BOUNDARY_ARN = f'arn:aws:iam::{ACCOUNT_ID}:policy{aws.PATH}{aws.BOUNDARY_NAME}'
#: A policy that allows whatever its holder is not otherwise kept from.
EVERYTHING = '{"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": "*", "Resource": "*"}]}'


@pytest.fixture
def kit(fake_aws: AwsAccount) -> MemoryKit:
    """A kit whose AWS seed the account root has made."""
    made = MemoryKit()
    _ = aws.create_seed(root=fake_aws.root(), seeds=made, seed_entry=SEED_ENTRY)
    return made


def _in(kit: MemoryKit) -> aws.AccessKey:
    """The seed's key, as the kit holds it."""
    return aws.AccessKey(key_id=kit.get(SEED_ENTRY, attribute='UserName'), secret=kit.get(SEED_ENTRY))


def _mint(kit: MemoryKit, role: aws.Role) -> aws.AccessKey:
    """Mint in `role`, into a slot that takes it."""
    delivered: list[aws.AccessKey] = []
    _ = Delivery.deliver(
        open_slot=lambda: None,
        mint=lambda: aws.mint_archive_key(kit, seed_entry=SEED_ENTRY, role=role),
        push=delivered.append,
    )
    return delivered[0]


# -- the seed ---------------------------------------------------------------


def test_the_kit_holds_the_one_key_of_the_seed(fake_aws: AwsAccount, kit: MemoryKit) -> None:
    assert fake_aws.keys(aws.SEED_NAME) == [_in(kit).key_id]
    assert refusal(fake_aws.client('iam', _in(kit)).list_access_keys, UserName=aws.SEED_NAME) is None


def test_creating_the_seed_again_repairs_what_stands_and_replaces_its_key(fake_aws: AwsAccount, kit: MemoryKit) -> None:
    before, bounds = _in(kit), fake_aws.boundary()

    # More times than IAM keeps versions of one policy.
    for _ in range(6):
        fake_aws.rewrite_boundary(json.loads(EVERYTHING))
        _ = aws.create_seed(root=fake_aws.root(), seeds=kit, seed_entry=SEED_ENTRY)

        assert fake_aws.boundary() == bounds

    assert before.key_id != _in(kit).key_id
    assert fake_aws.keys(aws.SEED_NAME) == [_in(kit).key_id]


def test_a_user_of_the_seeds_name_that_is_somebody_elses_is_left_alone(fake_aws: AwsAccount, kit: MemoryKit) -> None:
    """Under another path the seed could not reach its own user, and a policy on it would be a stranger's grant."""
    fake_aws.stranger(aws.WRITER.name)

    with pytest.raises(CredentialRejected):
        _ = _mint(kit, aws.WRITER)

    assert fake_aws.keys(aws.WRITER.name) == []


def test_a_seeds_user_that_is_somebody_elses_is_given_no_key_and_loses_none(fake_aws: AwsAccount) -> None:
    """The account root may do anything, so nothing but the check keeps it off a user it did not make."""
    fake_aws.stranger(aws.SEED_NAME)
    theirs = fake_aws.add_key(aws.SEED_NAME)

    with pytest.raises(CredentialRejected):
        _ = aws.create_seed(root=fake_aws.root(), seeds=MemoryKit(), seed_entry=SEED_ENTRY)

    assert fake_aws.keys(aws.SEED_NAME) == [theirs.key_id]
    assert 'PutUserPolicy' not in fake_aws.asked


def test_the_seed_rotates_itself_without_the_account_root(fake_aws: AwsAccount, kit: MemoryKit) -> None:
    before = _in(kit)

    _ = aws.rotate_seed(kit, seed_entry=SEED_ENTRY)

    assert before.key_id != _in(kit).key_id
    assert fake_aws.keys(aws.SEED_NAME) == [_in(kit).key_id]


@pytest.mark.parametrize('stray_first', [False, True], ids=['stray is newer', 'stray is older'])
def test_a_rotation_of_a_seed_with_two_keys_never_deletes_the_one_it_signs_with(
    fake_aws: AwsAccount, kit: MemoryKit, stray_first: bool
) -> None:
    """The kit names the live key, so which of the two is older says nothing."""
    other = fake_aws.add_key(aws.SEED_NAME)
    if stray_first:
        # The kit then holds the newer of the two.
        kit.put(SEED_ENTRY, other.key_id, other.secret)

    _ = aws.rotate_seed(kit, seed_entry=SEED_ENTRY)

    assert fake_aws.keys(aws.SEED_NAME) == [_in(kit).key_id]


def test_a_rotation_into_a_kit_that_holds_the_successor_finishes_it(fake_aws: AwsAccount, kit: MemoryKit) -> None:
    into = MemoryKit()
    successor = fake_aws.add_key(aws.SEED_NAME)
    into.put(SEED_ENTRY, successor.key_id, successor.secret)

    assert aws.rotate_seed(kit, seed_entry=SEED_ENTRY, into=into) == successor.key_id

    assert fake_aws.keys(aws.SEED_NAME) == [successor.key_id]
    # And once more, when the retired kit's own key is gone.
    assert aws.rotate_seed(kit, seed_entry=SEED_ENTRY, into=into) == successor.key_id


# -- what the seed can hand out ------------------------------------------------


def test_the_seed_makes_no_user_that_could_reach_past_the_bucket(fake_aws: AwsAccount, kit: MemoryKit) -> None:
    iam = fake_aws.client('iam', _in(kit))
    user = f'{conventions.CLUSTER_NAME}-another'

    assert refusal(iam.create_user, UserName=user, Path=aws.PATH) == 'AccessDenied'
    assert refusal(iam.create_user, UserName=user, PermissionsBoundary=BOUNDARY_ARN) == 'AccessDenied'
    assert refusal(iam.create_user, UserName=user, Path=aws.PATH, PermissionsBoundary=BOUNDARY_ARN) is None
    # Bounded, so that whatever the seed writes on it is worth the archive bucket and no more.
    assert refusal(iam.put_user_policy, UserName=user, PolicyName='all', PolicyDocument=EVERYTHING) is None
    minted = iam.create_access_key(UserName=user)['AccessKey']
    key = aws.AccessKey(key_id=minted['AccessKeyId'], secret=minted['SecretAccessKey'])
    s3 = fake_aws.client('s3', key)
    assert refusal(s3.create_bucket, Bucket='elsewhere', CreateBucketConfiguration=_HERE) == 'AccessDenied'
    assert refusal(s3.create_bucket, Bucket=BUCKET, CreateBucketConfiguration=_HERE) is None
    assert refusal(fake_aws.client('iam', key).create_user, UserName='free') == 'AccessDenied'


_HERE = {'LocationConstraint': conventions.BUCKET_ARCHIVE_REGION}


def test_the_seed_can_widen_neither_itself_nor_the_boundary(fake_aws: AwsAccount, kit: MemoryKit) -> None:
    iam = fake_aws.client('iam', _in(kit))
    _ = _mint(kit, aws.WRITER)

    for refused in (
        refusal(iam.delete_user_permissions_boundary, UserName=aws.WRITER.name),
        refusal(iam.put_user_policy, UserName=aws.SEED_NAME, PolicyName=aws.SEED_NAME, PolicyDocument=EVERYTHING),
        refusal(
            iam.attach_user_policy, UserName=aws.SEED_NAME, PolicyArn='arn:aws:iam::aws:policy/AdministratorAccess'
        ),
        refusal(iam.put_user_permissions_boundary, UserName=aws.SEED_NAME, PermissionsBoundary=BOUNDARY_ARN),
        refusal(iam.create_policy_version, PolicyArn=BOUNDARY_ARN, PolicyDocument=EVERYTHING, SetAsDefault=True),
    ):
        assert refused == 'AccessDenied'


# -- the archive bucket's keys ----------------------------------------------------


def test_what_the_writer_deletes_and_overwrites_can_be_brought_back(fake_aws: AwsAccount, kit: MemoryKit) -> None:
    fake_aws.create_archive_bucket()
    s3 = fake_aws.client('s3', _mint(kit, aws.WRITER))
    first = s3.put_object(Bucket=BUCKET, Key='a', Body=b'first')['VersionId']
    _ = s3.put_object(Bucket=BUCKET, Key='a', Body=b'second')
    _ = s3.delete_object(Bucket=BUCKET, Key='a')

    assert refusal(s3.delete_object, Bucket=BUCKET, Key='a', VersionId=first) == 'AccessDenied'

    assert s3.get_object(Bucket=BUCKET, Key='a', VersionId=first)['Body'].read() == b'first'


def test_the_writer_changes_no_setting_of_the_bucket(fake_aws: AwsAccount, kit: MemoryKit) -> None:
    """The versioning and the lifecycle are what keep a deleted version, so the key that deletes sets neither."""
    fake_aws.create_archive_bucket()
    s3 = fake_aws.client('s3', _mint(kit, aws.WRITER))

    suspended: dict[str, Any] = {'Status': 'Suspended'}
    assert refusal(s3.put_bucket_versioning, Bucket=BUCKET, VersioningConfiguration=suspended) == 'AccessDenied'
    assert refusal(s3.put_bucket_lifecycle_configuration, Bucket=BUCKET, LifecycleConfiguration=_EXPIRY) == (
        'AccessDenied'
    )


_EXPIRY: dict[str, Any] = {
    'Rules': [{'ID': 'old', 'Status': 'Enabled', 'Filter': {}, 'NoncurrentVersionExpiration': {'NoncurrentDays': 400}}]
}


def test_the_management_key_declares_the_bucket_and_reaches_no_object(fake_aws: AwsAccount, kit: MemoryKit) -> None:
    s3 = fake_aws.client('s3', _mint(kit, aws.MANAGEMENT))

    for taken in (
        refusal(s3.create_bucket, Bucket=BUCKET, CreateBucketConfiguration=_HERE),
        refusal(s3.put_bucket_versioning, Bucket=BUCKET, VersioningConfiguration={'Status': 'Enabled'}),
        refusal(s3.put_bucket_lifecycle_configuration, Bucket=BUCKET, LifecycleConfiguration=_EXPIRY),
        refusal(s3.put_bucket_tagging, Bucket=BUCKET, Tagging={'TagSet': [{'Key': 'a', 'Value': 'b'}]}),
        refusal(s3.head_bucket, Bucket=BUCKET),
        refusal(s3.get_bucket_lifecycle_configuration, Bucket=BUCKET),
    ):
        assert taken is None
    writer = fake_aws.client('s3', _mint(kit, aws.WRITER))
    _ = writer.put_object(Bucket=BUCKET, Key='a', Body=b'original')
    for refused in (
        refusal(s3.get_object, Bucket=BUCKET, Key='a'),
        refusal(s3.put_object, Bucket=BUCKET, Key='a', Body=b'other'),
        refusal(s3.delete_object, Bucket=BUCKET, Key='a'),
        refusal(s3.delete_bucket, Bucket=BUCKET),
    ):
        assert refused == 'AccessDenied'


@pytest.mark.parametrize('role', ROLES)
def test_a_second_mint_leaves_its_own_key_and_the_other_roles(
    fake_aws: AwsAccount, kit: MemoryKit, role: aws.Role
) -> None:
    """Before the bucket stands, too, which is when both keys are first made."""
    others = {other.name: _mint(kit, other).key_id for other in (aws.MANAGEMENT, aws.WRITER) if other is not role}
    first = _mint(kit, role)

    second = _mint(kit, role)

    assert second.key_id != first.key_id
    assert fake_aws.keys(role.name) == [second.key_id]
    assert {name: fake_aws.keys(name) for name in others} == {name: [key] for name, key in others.items()}


def test_a_mint_that_finds_two_keys_leaves_the_older_until_its_own_is_delivered(
    fake_aws: AwsAccount, kit: MemoryKit
) -> None:
    """A run that stopped at its delivery left the older in the slot, and this one may stop there too."""
    live = _mint(kit, aws.WRITER)
    _ = fake_aws.add_key(aws.WRITER.name)
    at_the_push: list[list[str]] = []

    def push(key: aws.AccessKey) -> None:
        at_the_push.append(fake_aws.keys(aws.WRITER.name))
        assert fake_aws.keys(aws.WRITER.name) == [live.key_id, key.key_id]

    minted, _ = Delivery.deliver(
        open_slot=lambda: None,
        mint=lambda: aws.mint_archive_key(kit, seed_entry=SEED_ENTRY, role=aws.WRITER),
        push=push,
    )

    assert at_the_push
    assert fake_aws.keys(aws.WRITER.name) == [minted.key_id]


def test_a_listing_that_still_holds_a_deleted_key_fails_no_mint(
    fake_aws: AwsAccount, kit: MemoryKit, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ = _mint(kit, aws.WRITER)
    gone = fake_aws.add_key(aws.WRITER.name)
    fake_aws.remove_key(aws.WRITER.name, gone.key_id)
    listed = aws.Session.keys

    def lagging(session: aws.Session, name: str) -> tuple[str, ...]:
        return (gone.key_id, *listed(session, name))

    monkeypatch.setattr(aws.Session, 'keys', lagging)

    key = _mint(kit, aws.WRITER)

    assert fake_aws.keys(aws.WRITER.name) == [key.key_id]
    assert fake_aws.clock.slept == []


def test_a_retirement_that_is_refused_names_the_key_delivered_and_the_one_left(
    fake_aws: AwsAccount, kit: MemoryKit
) -> None:
    """The mint has delivered by then, and running it again would delete what it delivered."""
    live = _mint(kit, aws.WRITER)
    fake_aws.denied.add('iam:DeleteAccessKey')
    delivered: list[aws.AccessKey] = []

    with pytest.raises(Refused) as refused:
        _ = Delivery.deliver(
            open_slot=lambda: None,
            mint=lambda: aws.mint_archive_key(kit, seed_entry=SEED_ENTRY, role=aws.WRITER),
            push=delivered.append,
        )

    (key,) = delivered
    assert fake_aws.keys(aws.WRITER.name) == [live.key_id, key.key_id]
    assert key.key_id in str(refused.value)
    assert live.key_id in str(refused.value)


# -- IAM's delay --------------------------------------------------------------------


@pytest.mark.parametrize('role', ROLES)
def test_a_key_aws_does_not_know_yet_is_waited_for_and_not_delivered_before(
    fake_aws: AwsAccount, kit: MemoryKit, role: aws.Role
) -> None:
    fake_aws.lag = 3

    key = _mint(kit, role)

    assert fake_aws.unknown[key.key_id] == 0
    assert fake_aws.clock.slept


def test_a_key_aws_never_takes_ends_the_mint_with_the_live_one_standing(fake_aws: AwsAccount, kit: MemoryKit) -> None:
    live = _mint(kit, aws.WRITER)
    fake_aws.lag = 1_000_000

    with pytest.raises(CredentialRejected):
        _ = _mint(kit, aws.WRITER)

    assert fake_aws.keys(aws.WRITER.name)[0] == live.key_id
    assert fake_aws.clock.now <= aws.PROPAGATION_DEADLINE + aws.PROPAGATION_INTERVAL


# -- the account ----------------------------------------------------------------------


def test_no_key_is_made_in_an_account_that_is_not_the_recorded_one(
    fake_aws: AwsAccount, kit: MemoryKit, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(conventions, 'AWS_ACCOUNT', conventions.AwsAccount(account_id='000000000000'))
    root, before = fake_aws.root(), _in(kit)
    fake_aws.asked.clear()

    for run in (
        lambda: aws.create_seed(root=root, seeds=kit, seed_entry=SEED_ENTRY),
        lambda: aws.rotate_seed(kit, seed_entry=SEED_ENTRY),
        lambda: _mint(kit, aws.WRITER).key_id,
    ):
        with pytest.raises(CredentialRejected, match=ACCOUNT_ID):
            _ = run()

    assert fake_aws.asked == []
    assert _in(kit) == before


# -- the rows ----------------------------------------------------------------------------


def _stack(pulumi: RecordedPulumi) -> pulumi_config.Stack:
    return pulumi_config.Stack(
        name=derived.ARCHIVE_STACK,
        directory=pulumi_config.project_dir(),
        environment=pulumi_config.BackendEnvironment(passphrase=lambda: 'a-passphrase', url='postgres://nowhere'),
        run=pulumi,
    )


def test_the_management_row_fills_the_stack_with_the_live_key_as_secrets(fake_aws: AwsAccount, kit: MemoryKit) -> None:
    pulumi = RecordedPulumi(stacks=[derived.ARCHIVE_STACK])

    key_id = derived.aws_archive_management(kit, stack=_stack(pulumi))

    assert fake_aws.keys(aws.MANAGEMENT.name) == [key_id]
    assert pulumi.secrets == {conventions.AWS_ACCESS_KEY_ID, conventions.AWS_SECRET_ACCESS_KEY}
    delivered = aws.AccessKey(
        key_id=pulumi.config[conventions.AWS_ACCESS_KEY_ID], secret=pulumi.config[conventions.AWS_SECRET_ACCESS_KEY]
    )
    assert fake_aws.client('sts', delivered).get_caller_identity()['Arn'].endswith(aws.MANAGEMENT.name)


@dataclass(frozen=True)
class RecordedSealer(sealing.Sealer):
    """A sealer whose writes go no further than `written`, by data key."""

    written: dict[str, str] = field(default_factory=dict[str, str])

    @override
    def write(self, value: conventions.sealed.SealedValue, sealed: Mapping[str, str]) -> None:
        self.written.update(sealed)


def _sealer(run: sealing.Kubeseal = sealed_as_marked) -> RecordedSealer:
    return RecordedSealer(open_stack=lambda _: _stack(RecordedPulumi(stacks=[derived.ARCHIVE_STACK])), run=run)


def test_the_writer_row_seals_the_live_key_under_the_fields_a_mover_reads(fake_aws: AwsAccount, kit: MemoryKit) -> None:
    sealer = _sealer()

    key_id = derived.aws_archive_writer(kit, sealer=sealer)

    assert fake_aws.keys(aws.WRITER.name) == [key_id]
    # The stand-in for `kubeseal` marks a value and leaves it readable.
    opened = {
        name: value.removeprefix(sealed_as_marked([], stdin='').strip()) for name, value in sealer.written.items()
    }
    delivered = aws.AccessKey(key_id=opened['AWS_ACCESS_KEY_ID'], secret=opened['AWS_SECRET_ACCESS_KEY'])
    assert fake_aws.client('sts', delivered).get_caller_identity()['Arn'].endswith(aws.WRITER.name)


def _refusing(args: Sequence[str], *, stdin: str | None) -> str:
    del args, stdin
    raise pulumi_config.SlotRefused('kubeseal refused the value')


def test_a_seal_that_fails_leaves_the_key_the_cluster_holds_live(fake_aws: AwsAccount, kit: MemoryKit) -> None:
    live = derived.aws_archive_writer(kit, sealer=_sealer())

    for _ in range(2):
        with pytest.raises(pulumi_config.SlotRefused):
            _ = derived.aws_archive_writer(kit, sealer=_sealer(_refusing))

        assert fake_aws.keys(aws.WRITER.name)[0] == live
