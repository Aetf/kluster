"""The AWS credential family (docs/credentials.md §2–§3).

Three credentials, in three lifetimes:

-   the **account root** (`masters.py`), a key of whoever administers the
    account, held for one run and used only to create the seed;
-   the **seed**, an access key of an IAM user of its own, in the kit: it
    makes the users below and their keys, and its own successor;
-   a **key of the archive bucket** (§3), one IAM user for each role
    (`MANAGEMENT`, `WRITER`), whose key goes straight into its consumer's
    slot.

**The seed can hand out the archive bucket and nothing else.** Every user it
makes carries one managed policy as its permissions boundary, which allows S3
on that bucket and its objects; the seed's own policy lets it make a user, or
put a policy on one, only where the user carries that boundary
(`iam:PermissionsBoundary`), and grants no call that changes the boundary, a
user's hold on it, or the policy of a user without it, the seed's own user
among them. So a change of the boundary or of the seed's policy is
`create_seed`'s, which the account root signs, and a re-run of it converges
both.

**IAM is eventually consistent**: a user, a policy or a key it has just
confirmed can be unknown to the next call for some seconds. So each call that
rests on something this module has just made is asked again until AWS takes it
or `PROPAGATION_DEADLINE` passes (`_ask`), and a new key is used as itself
before anything is told of it (`_prove`).

**IAM allows a user two access keys**, so a mint that finds two has to delete
one before it can make its own, and `_make_room` says which.
"""

# botocore builds its clients at run time and ships no type information; this
# module is the whole of its untyped surface here.
# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false
# pyright: reportUnknownVariableType=false, reportUnknownArgumentType=false

from __future__ import annotations

import datetime as dt
import json
import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Annotated, Any

import botocore.session
from botocore.exceptions import BotoCoreError, ClientError

from kluster.lib import Refused
from kluster.lib.secret import Secret

from ... import conventions
from . import kdbx, masters
from .delivery import Delivery
from .payload import Payload

log = logging.getLogger(__name__)

#: The IAM path of every user and policy here, which is what confines the
#: seed to its own: IAM matches a policy's resource on it. It and the names
#: below are held by live users in the account, and a mint finds its user by
#: them, so a rename is a migration: the users under the old one are deleted
#: by hand.
PATH = f'/{conventions.CLUSTER_NAME}/'

#: The seed's user, and the one policy on it.
SEED_NAME = f'{conventions.CLUSTER_NAME}-seed'

#: The managed policy that bounds every user the seed makes.
BOUNDARY_NAME = f'{conventions.CLUSTER_NAME}-archive-boundary'

#: How long a call that rests on something just made is asked again before its
#: refusal is taken as real, and how long between two tries. A change usually
#: reaches every endpoint of IAM within seconds.
PROPAGATION_DEADLINE = 120.0
PROPAGATION_INTERVAL = 2.0

#: The refusals of a call that rests on something IAM has not spread yet: a
#: key it does not know, by the names IAM and S3 have for that; a user it does
#: not know, or knows without its policy or its boundary; and the count of a
#: user's keys, which can still include one just deleted.
_NOT_YET = frozenset({'InvalidClientTokenId', 'InvalidAccessKeyId', 'NoSuchEntity', 'AccessDenied', 'LimitExceeded'})

#: IAM's own limit, and no quota an account can have raised.
KEYS_PER_USER = 2

_BUCKET = f'arn:aws:s3:::{conventions.BUCKET_ARCHIVE}'
_OBJECTS = f'{_BUCKET}/*'


def _allow(actions: Sequence[str], resources: Sequence[str], **rest: object) -> dict[str, object]:
    """One statement of an IAM policy."""
    return {'Effect': 'Allow', 'Action': list(actions), 'Resource': list(resources), **rest}


def _document(*statements: dict[str, object]) -> dict[str, object]:
    return {'Version': '2012-10-17', 'Statement': list(statements)}


@dataclass(frozen=True)
class Role:
    """What an archive key's user is called, the whole of what it may do, and the call that shows it can.

    One of the provider roles credentials.md §3 describes, in this platform's
    own vocabulary: S3 actions, on the bucket itself and on its objects.
    """

    name: str
    on_bucket: tuple[str, ...]
    on_objects: tuple[str, ...]
    #: One read the role allows, made as the new key on the S3 client it is handed.
    proof: Callable[[Any], object]

    def policy(self) -> dict[str, object]:
        statements = [_allow(self.on_bucket, [_BUCKET])]
        if self.on_objects:
            statements.append(_allow(self.on_objects, [_OBJECTS]))
        return _document(*statements)


#: The key the archive bucket is declared with. It reaches no object, and it
#: deletes no bucket.
#:
#: The list is what `pulumi-aws` 7 asks for: at 7.58.0 it bridges
#: terraform-provider-aws 6.75.0, whose `internal/service/s3` makes these
#: calls, and AWS's service reference
#: (servicereference.us-east-1.amazonaws.com/v1/s3/s3.json) names the action
#: that authorizes each. Every read is of the bucket resource itself
#: (`bucket.go`, `resourceBucketRead`), which reads each setting a bucket can
#: have, whether or not one is declared, and fails on a refusal. The writes are the
#: settings the bucket is declared with, each by a resource of its own, whose
#: deletion the same `Put…` action authorizes.
#:
#: `ListBucket` is what `HeadBucket` is authorized by, the first call of every
#: read. It also lists the objects' names, which the platform cannot scope away.
#: The tags take both APIs: the provider asks for `ListTagsForResource` and
#: `TagResource` first and for `GetBucketTagging` and `PutBucketTagging` where
#: S3 refuses those (`tags.go`).
MANAGEMENT = Role(
    name=f'{conventions.CLUSTER_NAME}-archive-management',
    on_bucket=(
        's3:CreateBucket',
        's3:ListBucket',
        's3:GetAccelerateConfiguration',
        's3:GetBucketAcl',
        's3:GetBucketCORS',
        's3:GetBucketLocation',
        's3:GetBucketLogging',
        's3:GetBucketObjectLockConfiguration',
        's3:GetBucketOwnershipControls',
        's3:GetBucketPolicy',
        's3:GetBucketPublicAccessBlock',
        's3:GetBucketRequestPayment',
        's3:GetBucketTagging',
        's3:GetBucketVersioning',
        's3:GetBucketWebsite',
        's3:GetEncryptionConfiguration',
        's3:GetLifecycleConfiguration',
        's3:GetReplicationConfiguration',
        's3:ListTagsForResource',
        's3:PutBucketOwnershipControls',
        's3:PutBucketPublicAccessBlock',
        's3:PutBucketTagging',
        's3:PutBucketVersioning',
        's3:PutLifecycleConfiguration',
        's3:TagResource',
        's3:UntagResource',
    ),
    on_objects=(),
    proof=lambda s3: s3.get_bucket_versioning(Bucket=conventions.BUCKET_ARCHIVE),
)

#: The key the copy is written with, and restored with. It deletes an object
#: and never a version of one: without `s3:DeleteObjectVersion` a deletion or
#: an overwrite leaves the version behind it, for as long as the bucket's
#: lifecycle keeps one, whatever holds the key.
WRITER = Role(
    name=f'{conventions.CLUSTER_NAME}-archive-writer',
    on_bucket=(
        's3:GetBucketLocation',
        's3:ListBucket',
        's3:ListBucketMultipartUploads',
        's3:ListBucketVersions',
    ),
    on_objects=(
        's3:AbortMultipartUpload',
        's3:DeleteObject',
        's3:GetObject',
        's3:GetObjectVersion',
        's3:ListMultipartUploadParts',
        's3:PutObject',
        's3:RestoreObject',
    ),
    proof=lambda s3: s3.list_objects_v2(Bucket=conventions.BUCKET_ARCHIVE, MaxKeys=1),
)


def _boundary() -> dict[str, object]:
    """What any user the seed makes may do at most: S3, on the archive bucket and its objects."""
    return _document(_allow(['s3:*'], [_BUCKET, _OBJECTS]))


def _boundary_arn(account_id: str) -> str:
    return f'arn:aws:iam::{account_id}:policy{PATH}{BOUNDARY_NAME}'


def _seed_policy(account_id: str) -> dict[str, object]:
    """What the seed may do, and the whole of it: users under `PATH`, and only bounded ones where it matters.

    The condition is on the calls that decide what a user may do, which are
    the ones IAM gives the key `iam:PermissionsBoundary` (its service
    reference). The seed's own user carries no boundary, so the seed cannot
    put a policy on itself; it lies under `PATH`, so it does make and retire
    its own keys. IAM deletes no user that still has a policy, so the seed
    cannot delete itself either.
    """
    users = f'arn:aws:iam::{account_id}:user{PATH}*'
    return _document(
        _allow(
            ['iam:CreateUser', 'iam:PutUserPolicy', 'iam:DeleteUserPolicy'],
            [users],
            Condition={'StringEquals': {'iam:PermissionsBoundary': _boundary_arn(account_id)}},
        ),
        _allow(
            ['iam:GetUser', 'iam:DeleteUser', 'iam:CreateAccessKey', 'iam:DeleteAccessKey', 'iam:ListAccessKeys'],
            [users],
        ),
    )


def _ask[T](what: str, call: Callable[[], T], *, just_made: str | None = None) -> T:
    """One call to AWS, whose refusal is raised in one line naming `what` was asked.

    `just_made` names what the call rests on that IAM may not have spread
    yet: a refusal that can mean only that (`_NOT_YET`) is then asked again,
    until `PROPAGATION_DEADLINE`, and is raised like any other after it. A
    call AWS did not answer at all is refused in one line as well.
    """
    deadline = time.monotonic() + PROPAGATION_DEADLINE
    waited = False
    while True:
        try:
            return call()
        except BotoCoreError as exc:
            raise Refused(f'AWS did not answer {what}: {exc}') from exc
        except ClientError as exc:
            error = Payload.of(exc.response, what).nested('Error')
            code = error.text('Code')
            if just_made is None or code not in _NOT_YET or time.monotonic() >= deadline:
                raise masters.CredentialRejected(
                    f'AWS refused {what}: {code}: {error.optional_text("Message")}'
                ) from exc
            if not waited:
                log.info(
                    'waiting for AWS to know %s everywhere (%s), which usually takes seconds and gets %.0f',
                    just_made,
                    code,
                    PROPAGATION_DEADLINE,
                )
                waited = True
            time.sleep(PROPAGATION_INTERVAL)


@dataclass(frozen=True)
class AccessKey:
    """One IAM access key: what names it, and what signs as it. AWS discloses the secret once, at creation."""

    key_id: str
    secret: Annotated[str, Secret] = field(repr=False, compare=False)


@dataclass(frozen=True)
class Session:
    """A key AWS has answered to, and the account it belongs to."""

    account_id: str
    #: botocore's clients of the two services, which carry the key.
    iam: Annotated[Any, Secret] = field(repr=False, compare=False)
    s3: Annotated[Any, Secret] = field(repr=False, compare=False)

    @classmethod
    def authenticate(
        cls, key_id: str, secret: str, token: str | None = None, *, just_made: str | None = None
    ) -> Session:
        """Ask AWS whose key this is, which any key it knows may."""
        clients = botocore.session.Session()

        def client(service: str) -> Any:
            return clients.create_client(
                service,
                region_name=conventions.BUCKET_ARCHIVE_REGION,
                aws_access_key_id=key_id,
                aws_secret_access_key=secret,
                aws_session_token=token,
            )

        identity = _ask(f'the access key {key_id!r}', client('sts').get_caller_identity, just_made=just_made)
        return cls(
            account_id=Payload.of(identity, 'GetCallerIdentity').text('Account'), iam=client('iam'), s3=client('s3')
        )

    @classmethod
    def from_entry(cls, store: kdbx.KdbxStore, entry: str) -> Session:
        """Authenticate as the seed held in the offline store."""
        log.info('opening the AWS seed from the kit')
        if not holds_seed(store, entry):
            raise kdbx.KdbxError(
                f'the kit holds no AWS seed at {entry!r}, which has the access key id as its username and the secret '
                'as its password; `credentials seed aws create` makes one from the account root'
            )
        return cls.authenticate(store.get(entry, attribute='UserName'), store.get(entry))

    def keys(self, name: str) -> tuple[str, ...]:
        """The ids of a user's access keys, oldest first."""
        answer = _ask(
            f'the listing of the access keys of {name}',
            lambda: self.iam.list_access_keys(UserName=name),
            just_made=f'the user {name}',
        )
        listed: list[tuple[dt.datetime, str]] = []
        for entry in Payload.of(answer, 'ListAccessKeys').objects('AccessKeyMetadata'):
            created = entry.value('CreateDate')
            if not isinstance(created, dt.datetime):
                raise masters.CredentialRejected(f'{entry.where}: AWS gives the key no date of creation')
            listed.append((created, entry.text('AccessKeyId')))
        return tuple(key_id for _, key_id in sorted(listed, key=lambda key: key[0]))

    def delete_key(self, name: str, key_id: str) -> None:
        """Delete a user's access key; one that is gone already is as good, since a listing can still hold it."""
        iam = self.iam

        def delete() -> None:
            try:
                iam.delete_access_key(UserName=name, AccessKeyId=key_id)
            except iam.exceptions.NoSuchEntityException as exc:
                # The same refusal, naming the user, is a user IAM has not spread yet.
                if key_id not in str(exc):
                    raise
                log.info('the access key %s of %s was gone already', key_id, name)

        _ask(f'the deletion of the access key {key_id} of {name}', delete, just_made='the key this is signed with')


def verify_account(account_id: str, *, root: bool = False) -> None:
    """Hold the account a key belongs to against the one `conventions` records, ahead of every write.

    A key made in an account nothing here manages would be live, recorded
    nowhere and known to nobody who could revoke it. `root` says which
    credential the caller holds, since what replaces each is a different act.
    """
    noun = 'account root' if root else 'seed'
    intended = conventions.AWS_ACCOUNT.account_id
    if account_id != intended:
        repair = (
            'sign in to the recorded account'
            if root
            else 're-create it from the recorded account with `credentials seed aws create`'
        )
        raise masters.CredentialRejected(
            f'this AWS {noun} belongs to the account {account_id}, but `conventions.AWS_ACCOUNT` records {intended}: '
            f'one of the two is stale. If the record is, correct it and commit that line; if the {noun} is, {repair}. '
            'Then re-run this command'
        )
    log.info('the %s belongs to %s, which is the account `conventions` records', noun, account_id)


def _converge_boundary(session: Session) -> None:
    """Make the boundary, or give the one that stands this checkout's text."""
    arn = _boundary_arn(session.account_id)
    wanted = _boundary()
    iam = session.iam

    def create() -> bool:
        try:
            iam.create_policy(PolicyName=BOUNDARY_NAME, Path=PATH, PolicyDocument=json.dumps(wanted))
        except iam.exceptions.EntityAlreadyExistsException:
            return False
        return True

    if _ask(f'the creation of the policy {BOUNDARY_NAME}', create):
        log.info('created the policy %s, the permissions boundary', BOUNDARY_NAME)
        return
    listed = _ask(f'the versions of {BOUNDARY_NAME}', lambda: iam.list_policy_versions(PolicyArn=arn))
    versions = Payload.of(listed, 'ListPolicyVersions').objects('Versions')
    current = next(version.text('VersionId') for version in versions if version.truth('IsDefaultVersion'))
    held = _ask(f'the text of {BOUNDARY_NAME}', lambda: iam.get_policy_version(PolicyArn=arn, VersionId=current))
    if Payload.of(held, 'GetPolicyVersion').nested('PolicyVersion').value('Document') == wanted:
        log.info('the policy %s stands as this checkout has it', BOUNDARY_NAME)
        return
    # IAM keeps five versions and refuses a sixth, and none but the default says anything.
    for version in versions:
        if (superseded := version.text('VersionId')) != current:
            _ = _ask(
                f'the deletion of version {superseded} of {BOUNDARY_NAME}',
                lambda version_id=superseded: iam.delete_policy_version(PolicyArn=arn, VersionId=version_id),
            )
    _ = _ask(
        f'a new version of {BOUNDARY_NAME}',
        lambda: iam.create_policy_version(PolicyArn=arn, PolicyDocument=json.dumps(wanted), SetAsDefault=True),
    )
    log.info('gave the policy %s the text this checkout has', BOUNDARY_NAME)


def _converge_user(session: Session, name: str, policy: dict[str, object], *, bounded: bool) -> None:
    """Make the user, or adopt the one that stands, and give it `policy` as its one inline policy.

    Created first and looked up only where IAM says it stands: the seed may
    read users under `PATH` alone, and IAM answers a read of a user that does
    not exist by the bare name, which the seed is refused.

    One that stands outside `PATH`, or without the boundary it is to carry, or
    with one it is not to, is somebody else's and is refused as it is found.
    """
    iam = session.iam
    boundary = _boundary_arn(session.account_id) if bounded else None

    def create() -> bool:
        try:
            iam.create_user(UserName=name, Path=PATH, **({} if boundary is None else {'PermissionsBoundary': boundary}))
        except iam.exceptions.EntityAlreadyExistsException:
            return False
        return True

    if _ask(f'the creation of the user {name}', create, just_made='the permissions boundary' if bounded else None):
        log.info('created the user %s%s', PATH, name)
    else:
        found = _ask(
            f'a read of the user {name}, which stands, and under {PATH} if this program made it',
            lambda: iam.get_user(UserName=name),
        )
        user = Payload.of(found, 'GetUser').nested('User')
        carries = (
            user.nested('PermissionsBoundary').text('PermissionsBoundaryArn')
            if (user.fields.get('PermissionsBoundary') is not None)
            else None
        )
        if user.text('Path') != PATH or carries != boundary:
            raise masters.CredentialRejected(
                f'the account already has a user {name}, under the path {user.text("Path")} and with '
                f'{carries or "no permissions boundary"}, where this program makes it under {PATH} with '
                f'{boundary or "none"}: it is not one this program made, so delete it in the console and re-run'
            )
        log.info('the user %s%s stands', PATH, name)
    _ = _ask(
        f'the policy of {name}',
        lambda: iam.put_user_policy(UserName=name, PolicyName=name, PolicyDocument=json.dumps(policy)),
        just_made=f'the user {name}',
    )


def _make_room(session: Session, name: str, *, held: str | None) -> None:
    """Where the user has as many keys as IAM allows, delete the one that is no consumer's, so that a mint has room.

    Two keys are what a run that stopped between its mint and its retirement
    leaves. `held` is the one the slot is known to hold, which stays: the kit
    can be read, so a seed's is known. A derived key's slot is not read, and
    there the newer goes: a run that stopped at its delivery, the likelier
    one, left the older in the slot. Where the run had delivered, the newer is
    the consumer's, and the run in hand replaces it, as every mint replaces
    the key it finds.
    """
    keys = session.keys(name)
    if len(keys) < KEYS_PER_USER:
        return
    stray = next(key for key in reversed(keys) if key != held)
    log.warning(
        '%s has the %d access keys IAM allows a user; deleting %s to make room (%s stays until the new one is delivered)',
        name,
        KEYS_PER_USER,
        stray,
        ', '.join(key for key in keys if key != stray),
    )
    session.delete_key(name, stray)


def _create_key(session: Session, name: str, *, held: str | None) -> AccessKey:
    """Mint one access key of the user, with room made for it first (`_make_room`)."""
    _make_room(session, name, held=held)
    answer = _ask(
        f'a new access key of {name}',
        lambda: session.iam.create_access_key(UserName=name),
        just_made=f'the user {name}, and the deletion of a key of it',
    )
    minted = Payload.of(answer, 'CreateAccessKey').nested('AccessKey')
    key = AccessKey(key_id=minted.text('AccessKeyId'), secret=minted.text('SecretAccessKey'))
    log.info('minted the access key %s of %s; using it as itself before anything relies on it', key.key_id, name)
    return key


def _prove(key: AccessKey, act: Callable[[Session], object], *, what: str) -> Session:
    """Use the new key until AWS takes it, for its own identity and then for `act`, which its grant allows."""
    just_made = f'the access key {key.key_id}'
    session = Session.authenticate(key.key_id, key.secret, just_made=just_made)
    _ = _ask(f'{what} as {key.key_id}', lambda: act(session), just_made=just_made)
    log.info('AWS takes %s', key.key_id)
    return session


def retire_others(session: Session, name: str, *, keep: str) -> None:
    """Delete every key of the user but `keep`, which is delivered, as a key that survives it.

    A refusal here comes after the mint has done its work, and says so, with
    what clears it. The kit names the seed's live key, so the same command
    run again deletes any other. A derived key's slot is not read, and a mint
    run again could delete the one in it (`_make_room`), so there the key that
    is left is deleted by hand.
    """
    left = '<its id>'
    try:
        for key_id in session.keys(name):
            if key_id != keep:
                left = key_id
                log.info('deleting the superseded access key %s of %s', key_id, name)
                session.delete_key(name, key_id)
    except Refused as exc:
        delivered = f'the access key {keep} of {name} is delivered, and the one it replaces is still live: {exc}.'
        if name == SEED_NAME:
            raise Refused(f'{delivered} Run the same command again, which leaves the seed one key') from exc
        raise Refused(
            f'{delivered} Do not mint again to clear that: signed in to the account, '
            f'`aws iam list-access-keys --user-name {name}` shows the keys, and '
            f'`aws iam delete-access-key --user-name {name} --access-key-id {left}` deletes the old one'
        ) from exc


def holds_seed(store: kdbx.KdbxStore, entry: str) -> bool:
    """Whether `entry` is a complete seed row: both halves `Session.from_entry` needs."""
    return store.has(entry) and bool(store.get(entry, attribute='UserName')) and bool(store.get(entry))


def _pending_seed(session: Session, *, held: str | None) -> Delivery[AccessKey]:
    """A seed key minted by `session`, which retires the seed's others once it is stored.

    Retired as the key just minted: the predecessor is one of the keys being
    deleted, and may be the one `session` signs with.
    """
    key = _create_key(session, SEED_NAME, held=held)
    successor = _prove(key, lambda minted: minted.keys(SEED_NAME), what="the listing of the seed's own keys")
    return Delivery.of(key, lambda: retire_others(successor, SEED_NAME, keep=key.key_id))


def _keep_seed(kit: kdbx.KdbxStore, entry: str, mint: Callable[[], Delivery[AccessKey]]) -> str:
    """Store in `kit` the seed key `mint` makes. Returns its id."""
    key, _ = Delivery.deliver(
        open_slot=kit.open_for_writing, mint=mint, push=lambda key: kit.put(entry, key.key_id, key.secret)
    )
    return key.key_id


def create_seed(*, root: masters.Credential, seeds: kdbx.KdbxStore, seed_entry: str) -> str:
    """Converge the boundary, the seed's user and its policy as the account root, and mint its key. Returns the key id.

    Everything it finds standing is adopted and given this checkout's text, so
    it is also how a change of the boundary or of the seed's policy reaches
    the account, and the repair of a seed whose key is lost.
    """

    def mint() -> Delivery[AccessKey]:
        session = Session.authenticate(
            root[masters.AWS_ACCESS_KEY_ID],
            root[masters.AWS_SECRET_ACCESS_KEY],
            root.optional(masters.AWS_SESSION_TOKEN),
        )
        verify_account(session.account_id, root=True)
        _converge_boundary(session)
        _converge_user(session, SEED_NAME, _seed_policy(session.account_id), bounded=False)
        held = seeds.get(seed_entry, attribute='UserName') if holds_seed(seeds, seed_entry) else None
        return _pending_seed(session, held=held)

    return _keep_seed(seeds, seed_entry, mint)


def rotate_seed(store: kdbx.KdbxStore, *, seed_entry: str, into: kdbx.KdbxStore | None = None) -> str:
    """Have the seed mint its successor, store it, and delete the others.

    `into` is where the successor is written, `store` itself unless a
    whole-kit rotation names the new file (§4.2). **A successor that already
    holds a complete row is finished, not minted over**: once a run has
    stored it, the retirement may have reached the predecessor, and the
    successor's key is then the only one that works.
    """
    if into is not None and holds_seed(into, seed_entry):
        successor = Session.from_entry(into, seed_entry)
        verify_account(successor.account_id)
        kept = into.get(seed_entry, attribute='UserName')
        log.info('the successor kit already holds a seed key (%s); deleting every other key of the seed', kept)
        retire_others(successor, SEED_NAME, keep=kept)
        return kept

    def mint() -> Delivery[AccessKey]:
        session = Session.from_entry(store, seed_entry)
        verify_account(session.account_id)
        return _pending_seed(session, held=store.get(seed_entry, attribute='UserName'))

    current = _keep_seed(into or store, seed_entry, mint)
    log.info('seed rotated: %s signs from now on', current)
    return current


def _use(role: Role, session: Session) -> None:
    """The role's own read of the archive bucket, which shows nothing of the grant before the bucket stands."""
    try:
        role.proof(session.s3)
    except ClientError as exc:
        if Payload.of(exc.response, 'the archive bucket').nested('Error').text('Code') != 'NoSuchBucket':
            raise
        log.warning(
            'there is no bucket %s yet, so the key is shown to authenticate and not to reach it',
            conventions.BUCKET_ARCHIVE,
        )


def mint_archive_key(store: kdbx.KdbxStore, *, seed_entry: str, role: Role) -> Delivery[AccessKey]:
    """Mint a key of the archive bucket in `role`, on a user the seed converges first.

    The user's policy is this checkout's from the converge on, for the key
    that is live as well. The retirement comes back with the key and is signed
    by the seed, since neither role may delete one.
    """
    session = Session.from_entry(store, seed_entry)
    verify_account(session.account_id)
    _converge_user(session, role.name, role.policy(), bounded=True)
    key = _create_key(session, role.name, held=None)
    _ = _prove(key, lambda minted: _use(role, minted), what=f'a read of {conventions.BUCKET_ARCHIVE}')
    return Delivery.of(key, lambda: retire_others(session, role.name, keep=key.key_id))
