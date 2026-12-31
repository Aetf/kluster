"""An AWS account in the test process: moto's, with the authorization that moto leaves out.

moto answers IAM, STS and S3 in the process, checks each request's signature
against the keys its IAM holds, and reads a user's policies by action. It
does not evaluate a policy's resource for a call to IAM, nor a condition of
an identity policy, nor a permissions boundary at all, and those are what
confine the AWS seed. `_permitted` below is IAM's own evaluation of them,
as its user guide has it ("Policy evaluation logic", "Permissions boundaries
for IAM entities"): a call is taken where the caller's policies allow it and
none denies it, and where the caller's boundary, if it carries one, allows it
too. `account` puts it in the place of moto's.

What the evaluation reads of a request:

-   the action, under the name IAM authorizes it by, where moto's differs
    (`_ACTIONS`);
-   the resource, which for a user that does not exist is named with no path,
    as IAM names one it cannot find;
-   `iam:PermissionsBoundary`, for the calls that carry it (`_SETS_BOUNDARY`,
    `_READS_BOUNDARY`).

It reads no other condition key, and refuses a policy that names one, so a
grant this module cannot judge fails its case rather than passing it.

**It is this suite's reading of AWS and not AWS.** What a live run has to
show is what the evaluator and moto are assumed to have right.
"""

# moto and botocore are partly typed at best, and this module reaches moto's
# request objects, which are not.
# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false
# pyright: reportUnknownVariableType=false, reportUnknownArgumentType=false
# pyright: reportPrivateUsage=false

from __future__ import annotations

import fnmatch
import json
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, cast

import botocore.session
import pytest
from botocore.exceptions import ClientError
from moto import mock_aws
from moto.core.authorization import disable_iam_authentication, enable_iam_authentication
from moto.core.models import DEFAULT_ACCOUNT_ID
from moto.iam import access_control
from moto.iam.models import User, iam_backends
from moto.s3.models import s3_backends
from oci_clock import SimulatedClock

from kluster import conventions
from kluster.scripts.credentials import aws, masters

ACCOUNT_ID = DEFAULT_ACCOUNT_ID

#: The role the account root's sign-in stands for, whose keys carry a session
#: token as those of `aws login` do.
_ADMINISTRATOR = 'administrator'

#: moto's name of an S3 action where it is not the one IAM authorizes the call
#: by (AWS's service reference for S3).
_ACTIONS = {
    's3:HeadBucket': 's3:ListBucket',
    's3:GetPublicAccessBlock': 's3:GetBucketPublicAccessBlock',
    's3:PutPublicAccessBlock': 's3:PutBucketPublicAccessBlock',
    's3:DeletePublicAccessBlock': 's3:PutBucketPublicAccessBlock',
}

#: The calls about a user that carry `iam:PermissionsBoundary` (AWS's service
#: reference for IAM), and none other does. For the first two it is the
#: boundary the call asks for, and for the rest the one the user carries: the
#: guide's example of delegating with a boundary, "Permissions boundaries for
#: IAM entities", conditions both kinds on one key and says what each then
#: allows.
_SETS_BOUNDARY = frozenset({'iam:CreateUser', 'iam:PutUserPermissionsBoundary'})
_READS_BOUNDARY = frozenset(
    {
        'iam:AttachUserPolicy',
        'iam:DeleteUserPermissionsBoundary',
        'iam:DeleteUserPolicy',
        'iam:DetachUserPolicy',
        'iam:PutUserPolicy',
    }
)


def _client(service: str, **signing: Any) -> Any:
    return botocore.session.Session().create_client(service, **signing)


def _listed(value: str | Sequence[str]) -> list[str]:
    return [value] if isinstance(value, str) else list(value)


def _concerns(statement: Mapping[str, Any], action: str, resource: str, context: Mapping[str, str]) -> bool:
    """Whether a statement is about this call: its action, its resource and its conditions all match."""
    if not any(fnmatch.fnmatchcase(action.lower(), each.lower()) for each in _listed(statement['Action'])):
        return False
    if not any(fnmatch.fnmatchcase(resource, each) for each in _listed(statement['Resource'])):
        return False
    conditions = cast('dict[str, dict[str, str]]', statement.get('Condition', {}))
    for operator, wanted in conditions.items():
        assert operator == 'StringEquals', f'the evaluator reads no {operator}'
        assert set(wanted) <= {'iam:PermissionsBoundary'}, f'the evaluator reads no {sorted(wanted)}'
        if any(context.get(key) != value for key, value in wanted.items()):
            return False
    return True


def _allows(documents: Sequence[Mapping[str, Any]], action: str, resource: str, context: Mapping[str, str]) -> bool:
    effects = {
        statement['Effect']
        for document in documents
        for statement in cast('list[dict[str, Any]]', document['Statement'])
        if _concerns(statement, action, resource, context)
    }
    return effects == {'Allow'}


@dataclass
class AwsAccount:
    """The account a case runs against: what administers it, what stands in it, and what it was asked."""

    clock: SimulatedClock
    #: The calls to IAM that were taken, by action, in order.
    asked: list[str] = field(default_factory=list[str])
    #: How many more requests signed with a key are refused as though IAM had
    #: not spread it yet, by key id; a key made from now on begins at `lag`.
    lag: int = 0
    unknown: dict[str, int] = field(default_factory=dict[str, int])
    #: The permissions boundary each user was created with, by name; moto keeps none.
    boundaries: dict[str, str] = field(default_factory=dict[str, str])
    #: Actions the account refuses whoever asks, as a case has it.
    denied: set[str] = field(default_factory=set[str])
    _root: masters.Credential | None = None

    @property
    def _iam(self) -> Any:
        return iam_backends[ACCOUNT_ID]['aws']

    def root(self) -> masters.Credential:
        """A short-lived key of the administrator, as `masters` hands one over."""
        if self._root is None:
            with disable_iam_authentication():
                self._iam.create_role(_ADMINISTRATOR, '{}', '/', None, None, [], '3600')
                signed_in = _client(
                    'sts', region_name='us-east-1', aws_access_key_id='any', aws_secret_access_key='any'
                ).assume_role(RoleArn=f'arn:aws:iam::{ACCOUNT_ID}:role/{_ADMINISTRATOR}', RoleSessionName='operator')
            self._iam.put_role_policy(
                _ADMINISTRATOR,
                'everything',
                json.dumps(
                    {'Version': '2012-10-17', 'Statement': [{'Effect': 'Allow', 'Action': '*', 'Resource': '*'}]}
                ),
            )
            held = signed_in['Credentials']
            self._root = masters.Credential(
                root=masters.ROOTS[masters.AWS],
                values={
                    masters.AWS_ACCESS_KEY_ID: held['AccessKeyId'],
                    masters.AWS_SECRET_ACCESS_KEY: held['SecretAccessKey'],
                    masters.AWS_SESSION_TOKEN: held['SessionToken'],
                },
            )
        return self._root

    def keys(self, name: str) -> list[str]:
        """The ids of a user's access keys, oldest first."""
        return [key.access_key_id for key in self._iam.get_user(name).access_keys]

    def add_key(self, name: str) -> aws.AccessKey:
        """A key of the user that no run of ours is holding."""
        key = self._iam.create_access_key(name)
        return aws.AccessKey(key_id=key.access_key_id, secret=key.secret_access_key)

    def remove_key(self, name: str, key_id: str) -> None:
        self._iam.delete_access_key(key_id, name)

    def stranger(self, name: str) -> None:
        """A user made by somebody else: at the root path, with no boundary and no policy."""
        self._iam.create_user('us-east-1', name)

    def boundary(self) -> dict[str, Any]:
        """The permissions boundary's text in force."""
        policy = self._iam.get_policy(f'arn:aws:iam::{ACCOUNT_ID}:policy{aws.PATH}{aws.BOUNDARY_NAME}')
        (default,) = [version for version in policy.versions if version.is_default]
        return json.loads(default.document)

    def rewrite_boundary(self, document: Mapping[str, Any]) -> None:
        """Give the boundary another text, as an earlier checkout had."""
        arn = f'arn:aws:iam::{ACCOUNT_ID}:policy{aws.PATH}{aws.BOUNDARY_NAME}'
        self._iam.create_policy_version(arn, json.dumps(document), 'true')

    def create_archive_bucket(self) -> None:
        """The archive bucket, versioned, as the stack is to declare it."""
        backend = s3_backends[ACCOUNT_ID]['aws']
        _ = backend.create_bucket(conventions.BUCKET_ARCHIVE, conventions.BUCKET_ARCHIVE_REGION)
        backend.put_bucket_versioning(conventions.BUCKET_ARCHIVE, 'Enabled')

    def client(self, service: str, key: aws.AccessKey) -> Any:
        """botocore's client of a service, signing with `key`."""
        return _client(
            service,
            region_name=conventions.BUCKET_ARCHIVE_REGION,
            aws_access_key_id=key.key_id,
            aws_secret_access_key=key.secret,
        )

    def _permitted(self, request: access_control.IAMRequestBase, resource: str) -> bool:
        action = _ACTIONS.get(request._action, request._action)
        if action == 'sts:GetCallerIdentity':
            return True
        context: dict[str, str] = {}
        if action.startswith('iam:'):
            resource, context = self._iam_request(cast('Mapping[str, Any]', request._data), action)
        caller = request._access_key
        documents = [json.loads(self._text(policy)) for policy in caller.collect_policies()]
        if not _allows(documents, action, resource, context):
            return False
        name = getattr(caller, '_owner_user_name', None)
        boundary = None if name is None else self.boundaries.get(name)
        if boundary is not None:
            return _allows([json.loads(self._text(self._iam.get_policy(boundary)))], action, resource, context)
        return True

    @staticmethod
    def _text(policy: Any) -> str:
        """A policy's text, in whichever of moto's shapes it arrives."""
        if isinstance(policy, str):
            return policy
        if isinstance(policy, dict):
            return cast('dict[str, str]', policy)['policy_document']
        (default,) = [version for version in policy.versions if version.is_default]
        return default.document

    def _user(self, name: str) -> Any | None:
        return next((user for user in self._iam.list_users('/') if user.name == name), None)

    @staticmethod
    def _parameter(asked: Mapping[str, Any], name: str) -> str | None:
        """One parameter of a request to IAM, which moto holds as a list."""
        value = asked.get(name)
        return value[0] if isinstance(value, list) else value

    def _iam_request(self, asked: Mapping[str, Any], action: str) -> tuple[str, dict[str, str]]:
        """The resource IAM judges a call by, and `iam:PermissionsBoundary` where the call has it.

        The user wherever a call names one, a policy named beside it or not,
        and otherwise the policy, as AWS's service reference for IAM gives
        each action its resource. A group's calls name a user as well and are
        judged by the group, which nothing here has.
        """
        assert self._parameter(asked, 'GroupName') is None, f'the evaluator judges no {action}'
        name = self._parameter(asked, 'UserName')
        if name is None:
            return self._parameter(asked, 'PolicyArn') or '*', {}
        user = self._user(name)
        path = self._parameter(asked, 'Path') if action == 'iam:CreateUser' else ('/' if user is None else user.path)
        boundary = None
        if action in _SETS_BOUNDARY:
            boundary = self._parameter(asked, 'PermissionsBoundary')
        elif action in _READS_BOUNDARY:
            boundary = self.boundaries.get(name)
        return (
            f'arn:aws:iam::{ACCOUNT_ID}:user{path or "/"}{name}',
            {} if boundary is None else {'iam:PermissionsBoundary': boundary},
        )

    def described_boundary(self, name: str) -> dict[str, str] | None:
        """A user's boundary as IAM describes it, or None for a user without one."""
        held = self.boundaries.get(name)
        return None if held is None else {'PermissionsBoundaryType': 'Policy', 'PermissionsBoundaryArn': held}

    def check(self, request: access_control.IAMRequestBase, resource: str) -> None:
        """What stands in for moto's `check_action_permitted`."""
        key_id = request._access_key._access_key_id
        if self.unknown.get(key_id, 0) > 0:
            self.unknown[key_id] -= 1
            request._raise_invalid_access_key('InvalidId')
        if request._action in self.denied or not self._permitted(request, resource):
            request._raise_access_denied()
        if request._action.startswith('iam:'):
            self.asked.append(request._action.removeprefix('iam:'))
        if request._action == 'iam:CreateUser':
            name, boundary = (self._parameter(request._data, each) for each in ('UserName', 'PermissionsBoundary'))
            if boundary is not None and self._user(str(name)) is None:
                self.boundaries[str(name)] = boundary


def refusal(call: Any, /, **parameters: object) -> str | None:
    """The code AWS refuses `call` with, or None where it takes it."""
    try:
        call(**parameters)
    except ClientError as exc:
        return exc.response['Error']['Code']
    return None


@contextmanager
def account(monkeypatch: pytest.MonkeyPatch) -> Generator[AwsAccount]:
    """An empty account that `conventions` records, with the waits of `aws` on a simulated clock."""
    clock = SimulatedClock()
    monkeypatch.setattr(aws, 'time', clock)
    monkeypatch.setattr(conventions, 'AWS_ACCOUNT', conventions.AwsAccount(account_id=ACCOUNT_ID))
    # Nothing of the machine's own: botocore reads the shared files for whatever
    # a client is not told.
    monkeypatch.setenv('AWS_CONFIG_FILE', '/dev/null')
    monkeypatch.setenv('AWS_SHARED_CREDENTIALS_FILE', '/dev/null')
    with mock_aws(), enable_iam_authentication():
        held = AwsAccount(clock=clock)
        monkeypatch.setattr(
            access_control.IAMRequestBase,
            'check_action_permitted',
            lambda request, resource: held.check(request, resource),  # pyright: ignore[reportUnknownLambdaType]
        )
        monkeypatch.setattr(
            User,
            'permissions_boundary',
            property(lambda user: held.described_boundary(user.name)),
            raising=False,
        )
        create = type(iam_backends[ACCOUNT_ID]['aws']).create_access_key

        def lagging(backend: Any, *args: Any, **kwargs: Any) -> Any:
            key = create(backend, *args, **kwargs)
            held.unknown[key.access_key_id] = held.lag
            return key

        monkeypatch.setattr(type(iam_backends[ACCOUNT_ID]['aws']), 'create_access_key', lagging)
        yield held
