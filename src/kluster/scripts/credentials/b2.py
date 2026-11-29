"""The B2 credential family (docs/credentials.md §2–§3).

The account-wide credentials, in three lifetimes:

-   the **account master key** — an account root (`masters.py`), held outside
    the kit and used only to create the seed if it is ever lost;
-   the **seed key** — offline, and the only B2 credential that ever gets
    stored: it mints the management keys and, because `b2_create_key` needs
    nothing but `writeKeys`, its own successor, which is what makes B2
    rotation a script rather than a console visit;
-   the **management keys** — what a stack that declares B2 resources runs
    on, one per such stack (`physical`'s, and `state-backend`'s for the
    appliance's dump bucket and dump key), each minted straight into its
    stack's slots and never written to the offline store.

Seed and management carry the same capabilities: what separates them is
lifetime and reach, not permission. Neither carries file capabilities at
all — the credential that manages the backup buckets cannot read a byte out
of them. The keys that touch files are confined to one prefix of one bucket
each, and the three on the dump prefix are ordered by what they may do: the
appliance's uploader writes and can neither list nor read
(`DUMP_CAPABILITIES`, which the `state-backend` stack declares), the rebuild drill's reader lists and reads and can write nothing, and the
freshness key the cluster's dump-age check holds lists and nothing more —
names, never a byte (`drill_reads`, `freshness_dumps`).

One command reads files with a key of this family rather than minting one:
`etcd-snapshot fetch` takes an etcd snapshot out of the backup bucket with the
snapshots' read-only key (`BucketSession`), which `physical` declares
restricted to that bucket and that prefix.

**Every answer B2 sends crosses into a typed value at one parser** (`payload`):
`post` hands back the decoded JSON as an `object`, and the `_…` functions below
turn each response shape into a record. A field B2 does not send, or sends as
something else, is refused there by name instead of surfacing as a `KeyError`
from inside a mint.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any

import requests

from kluster.lib.secret import Secret

from ... import conventions
from . import masters, payload
from .delivery import Delivery
from .kdbx import KdbxError, KdbxStore
from .masters import CredentialRejected

log = logging.getLogger(__name__)


class EntryIncomplete(KdbxError, ValueError):
    """A kit entry missing a half of the B2 key it holds: `missing` names the empty attributes.

    A `KdbxError`, as every refusal of what the kit holds is, so a command
    reports it in one line; and still the `ValueError` it was before.
    """

    def __init__(self, message: str, *, entry: str, missing: tuple[str, ...]) -> None:
        super().__init__(message)
        self.entry: str = entry
        self.missing: tuple[str, ...] = missing


#: The one fixed host `b2_authorize_account` answers on, before a session
#: knows the account's own.
AUTHORIZE_HOST = 'https://api.backblazeb2.com'

#: Version 3 of B2's native API, which `Session` speaks. Every key it
#: authorizes is the account's master key or one this module mints itself, on
#: v3 `b2_create_key` with a single `bucketId` or none, which v3 authorizes. A
#: key a stack mints with `bucket_ids` is a multi-bucket key, which B2
#: authorizes on v4 alone (`BucketSession`, `state-dump.sh`).
ACCOUNT_KEY_VERSION = 'v3'
AUTHORIZE_URL = f'{AUTHORIZE_HOST}/b2api/{ACCOUNT_KEY_VERSION}/b2_authorize_account'

#: How many keys to ask for per `b2_list_keys` page. B2 caps a single Class C
#: transaction at a thousand keys and pages beyond that, so this is a
#: transaction-size choice rather than a limit on what a listing sees.
PAGE_SIZE = 1000

#: Bucket and key administration. Managing a bucket never requires touching
#: its contents, so listFiles/readFiles/writeFiles/deleteFiles are absent;
#: writeKeys/deleteKeys are what let the seed replace itself and mint the
#: prefix-scoped writer keys.
CAPABILITIES: tuple[str, ...] = (
    'listBuckets',
    'readBuckets',
    'writeBuckets',
    'deleteBuckets',
    'readBucketEncryption',
    'writeBucketEncryption',
    'readBucketRetentions',
    'writeBucketRetentions',
    'readBucketReplications',
    'writeBucketReplications',
    'readBucketNotifications',
    'writeBucketNotifications',
    'listKeys',
    'writeKeys',
    'deleteKeys',
)

#: The appliance's uploader's whole permission, which the `state-backend` stack
#: declares on its dump key: it cannot list, read, or delete, so a compromised
#: appliance cannot walk the dump history (storage.md §4). The two roles below
#: hold none of it.
DUMP_CAPABILITIES: tuple[str, ...] = ('writeFiles',)

#: The rebuild drill's whole permission over the dump prefix: list the dumps
#: and read one. No write, no delete, no key capability -- an exposed drill
#: key can read every object under the prefix and change nothing, and the
#: objects it reads are age-encrypted (state-backend.md §5).
DRILL_READ_CAPABILITIES: tuple[str, ...] = ('listFiles', 'readFiles')

#: The freshness key's whole permission over the same prefix: list the
#: dumps, so that how old the newest one is can be read off its name. No
#: read, so an exposed freshness key discloses what the dumps are called and
#: not what they hold; the rest is absent for the reasons the drill's are.
FRESHNESS_CAPABILITIES: tuple[str, ...] = ('listFiles',)

#: How many names to ask for per `b2_list_file_names` page. B2 caps a page at
#: a thousand and bills a call per page, so this is a transaction-size choice
#: rather than a limit on what a listing sees.
FILE_PAGE_SIZE = 1000


@dataclass(frozen=True)
class Role:
    """What a B2 key is called, and the whole of what it may do.

    One of the provider roles credentials.md §3 describes, in this platform's
    own vocabulary.

    The fields are B2's own grant vocabulary -- capabilities, and the bucket
    and prefix they are confined to. Carrying them together is also what lets
    "is the key on that box still the intended one" be a comparison against
    the same value the mint was given (`describes`), rather than a second
    reading of it that can drift from the first.
    """

    name: str
    capabilities: tuple[str, ...]
    #: `None` on an account-wide key, which is confined to neither.
    bucket_id: str | None = None
    name_prefix: str | None = None

    def body(self, account_id: str) -> dict[str, Any]:
        """The role as `b2_create_key` takes it.

        The two scope fields are sent only when the role has them: B2 reads a
        present `bucketId` as a confinement, so an account-wide key states
        neither rather than stating them empty.
        """
        asked: dict[str, Any] = {
            'accountId': account_id,
            'keyName': self.name,
            'capabilities': list(self.capabilities),
        }
        if self.bucket_id is not None:
            asked['bucketId'] = self.bucket_id
        if self.name_prefix is not None:
            asked['namePrefix'] = self.name_prefix
        return asked

    def describes(self, key: ListedKey) -> bool:
        """Whether a listed key is one this role would mint.

        Capabilities are compared as sets: what a key may do is a grant rather
        than a sequence, and B2 answers a listing in its own order.
        """
        return (
            key.name == self.name
            and key.bucket_id == self.bucket_id
            and key.name_prefix == self.name_prefix
            and sorted(key.capabilities) == sorted(self.capabilities)
        )


#: The account-wide roles. Seed and management carry the same capabilities --
#: what separates them is lifetime and reach, not permission (module
#: docstring) -- so they differ in name alone, and saying that here is what
#: keeps a mint from having to know it.
#:
#: The names are stable, because they are what retirement matches on: one live
#: key per role is the invariant a re-run restores. That is also why each stack
#: that manages B2 has a management role of its own: under one name, minting
#: the `state-backend` stack's key would retire the one `physical` holds.
SEED = Role(name='kluster-seed', capabilities=CAPABILITIES)
MANAGEMENT = Role(name='kluster-management', capabilities=CAPABILITIES)
STATE_BACKEND_MANAGEMENT = Role(
    name=f'{conventions.CLUSTER_NAME}-{conventions.STATE_BACKEND}-management', capabilities=CAPABILITIES
)

#: What the drill's reader is called, on the same terms as the names above: `kluster-drill` is
#: the name its OCI principal carries (`oci_iam.Identity.name_for`), and the
#: suffix says which of the drill's two keys this is.
#:
#: This name and the freshness key's below are held by live keys in the
#: account, and retirement matches on the name alone (`retire_others`). So a
#: rename is a migration rather than an edit: the next mint creates a key
#: under the new name and retires nothing, and the key under the old one stays
#: live until it is deleted by hand.
DRILL_READ_NAME = f'{conventions.CLUSTER_NAME}-{conventions.DRILL}-read'

#: What the freshness key is called, on the same terms: the state dumps are
#: what it lists.
FRESHNESS_DUMPS_NAME = f'{conventions.CLUSTER_NAME}-freshness-dumps'

#: The prefix every dump-prefix role is confined to: the one `conventions`
#: names, with the `/` B2 matches a `namePrefix` on literally, which is the
#: prefix the `state-backend` stack confines its dump key to as well. One
#: value, so the readers cannot be confined to prefixes that differ by a
#: separator.
DUMP_PREFIX = f'{conventions.STATE_DUMP_PREFIX}/'


def drill_reads(bucket_id: str) -> Role:
    """The rebuild drill's role: read-only, and confined to the prefix the appliance's uploader writes.

    A function rather than a value, because a confined role is not complete
    until B2 has assigned the bucket an id -- and the bucket id is the only
    part of it B2 decides. The name and the prefix are this repository's, so
    they are stated here rather than handed in by whoever is minting: a caller
    that could name the key could mint one this module's own retirement does
    not match. The capabilities are the two the drill's one act needs -- list
    the objects, download the newest -- and nothing in this repository can
    hand the mint a wider one.
    """
    return Role(
        name=DRILL_READ_NAME,
        capabilities=DRILL_READ_CAPABILITIES,
        bucket_id=bucket_id,
        name_prefix=DUMP_PREFIX,
    )


def freshness_dumps(bucket_id: str) -> Role:
    """The freshness key's role: list-only, and confined to the same prefix the drill's reader reads.

    A function for the reason `drill_reads` is one, and the drill's reader narrowed
    to its first act: the cluster's dump-age check asks which object is newest
    and never opens one, so the grant is the listing alone. Nothing in this repository can
    hand the mint a wider one.
    """
    return Role(
        name=FRESHNESS_DUMPS_NAME,
        capabilities=FRESHNESS_CAPABILITIES,
        bucket_id=bucket_id,
        name_prefix=DUMP_PREFIX,
    )


@dataclass(frozen=True)
class AppKey:
    """One B2 application key: what addresses it, and what authenticates as it.

    Two indistinguishable strings, so they travel together rather than as a
    pair a caller is free to hand over the other way round. B2 discloses the
    secret half once, at creation, which is why nothing here can recover from
    getting them the wrong way.

    The id prints and the key does not: the id is what an operator matches
    against a B2 console listing, and the key is the credential itself.
    """

    key_id: str
    key: Annotated[str, Secret] = field(repr=False, compare=False)


@dataclass(frozen=True)
class ListedKey:
    """One row of `b2_list_keys`: what names a key, and what it may do.

    Scope is the two nullable halves — an account-wide key is confined to
    neither a bucket nor a prefix — and together with the capabilities they are
    what a role's retirement matches a key on (`Role.describes`).
    """

    key_id: str
    name: str
    capabilities: tuple[str, ...]
    bucket_id: str | None
    name_prefix: str | None


@dataclass(frozen=True)
class KeyPage:
    """One page of `b2_list_keys`, and where the page after it starts.

    B2 chooses the page size, so `next_key_id` — absent on the last page — is
    the only thing that says a listing is complete.
    """

    keys: tuple[ListedKey, ...]
    next_key_id: str | None


@dataclass(frozen=True)
class FilePage:
    """One page of `b2_list_file_names`, and where the page after it starts.

    Names alone: what a dump is called carries its timestamp
    (`src/kluster/lib/state_backend/machine/state-dump.sh`), so the newest
    object and how old it is are both read off the name. `next_file_name` --
    absent on the last page -- is the only thing that says a listing is
    complete.
    """

    names: tuple[str, ...]
    next_file_name: str | None


@dataclass(frozen=True)
class Bucket:
    """A bucket as `b2_list_buckets` describes it: its id, which every confined key and file call names.

    The name is not part of it — a listing is asked for one name, so the
    answer's copy adds nothing. The bucket itself is the `state-backend`
    stack's to declare; this package only looks it up.
    """

    bucket_id: str


def _created_key(answer: object) -> AppKey:
    """`b2_create_key`: the id, and the secret B2 discloses exactly once."""
    body = payload.Payload.of(answer, 'b2_create_key')
    return AppKey(key_id=body.text('applicationKeyId'), key=body.text('applicationKey'))


def _listed_key(entry: payload.Payload) -> ListedKey:
    """One `b2_list_keys` row."""
    return ListedKey(
        key_id=entry.text('applicationKeyId'),
        name=entry.text('keyName'),
        capabilities=entry.texts('capabilities'),
        bucket_id=entry.optional_text('bucketId'),
        name_prefix=entry.optional_text('namePrefix'),
    )


def _key_page(answer: object) -> KeyPage:
    """`b2_list_keys`: one page of rows, and the cursor for the next."""
    body = payload.Payload.of(answer, 'b2_list_keys')
    return KeyPage(
        keys=tuple(_listed_key(entry) for entry in body.objects('keys')),
        next_key_id=body.optional_text('nextApplicationKeyId'),
    )


def _file_page(answer: object) -> FilePage:
    """`b2_list_file_names`: one page of names, and the cursor for the next."""
    body = payload.Payload.of(answer, 'b2_list_file_names')
    return FilePage(
        names=tuple(entry.text('fileName') for entry in body.objects('files')),
        next_file_name=body.optional_text('nextFileName'),
    )


def _bucket(body: payload.Payload) -> Bucket:
    """A bucket object, wherever it is being described."""
    return Bucket(bucket_id=body.text('bucketId'))


def _listed_buckets(answer: object) -> tuple[Bucket, ...]:
    """`b2_list_buckets`: the buckets matching what was asked for."""
    body = payload.Payload.of(answer, 'b2_list_buckets')
    return tuple(_bucket(entry) for entry in body.objects('buckets'))


def _authorization(key_id: str, key: str) -> object:
    """`b2_authorize_account` as a key, answered with decoded JSON for a parser to read."""
    resp = requests.get(AUTHORIZE_URL, auth=(key_id, key), timeout=30)
    if resp.status_code == 401:
        # The id is not the secret; naming it is what makes a wrong
        # username field (an account e-mail, say) diagnosable at a glance.
        raise CredentialRejected(
            f"B2 rejected key id {key_id!r} — the entry's username must be the key id "
            '(for the master key, that is the account id) and its password the key itself'
        )
    resp.raise_for_status()
    return resp.json()


def _post(api_url: str, version: str, api: str, body: dict[str, Any], token: str) -> object:
    """One API call on `api_url` under `version`, answered with decoded JSON for a parser to read.

    Deliberately untyped on the way out: what a response holds is B2's
    business until one of the `_…` parsers above has said so.
    """
    resp = requests.post(f'{api_url}/b2api/{version}/{api}', json=body, headers={'Authorization': token}, timeout=30)
    resp.raise_for_status()
    return resp.json()


@dataclass(frozen=True)
class Session:
    """An authorized B2 API session.

    The authorization token does not print. It is short-lived rather than
    permanent, which lowers the stakes without changing them: for the hours it
    is valid it is the account, and a transcript outlives that.
    """

    account_id: str
    api_url: str
    token: Annotated[str, Secret] = field(repr=False, compare=False)

    @classmethod
    def authorize(cls, key_id: str, key: str) -> Session:
        return cls._authorized(_authorization(key_id, key))

    @classmethod
    def _authorized(cls, answer: object) -> Session:
        """`b2_authorize_account`, whose three fields are exactly a session.

        The API host is the account's own, handed out here: every later call
        goes to it rather than to the authorization endpoint.
        """
        body = payload.Payload.of(answer, 'b2_authorize_account')
        return cls(
            account_id=body.text('accountId'),
            api_url=body.nested('apiInfo').nested('storageApi').text('apiUrl'),
            token=body.text('authorizationToken'),
        )

    @classmethod
    def from_entry(cls, store: KdbxStore, entry: str) -> Session:
        """Authorize with a credential held in the offline store.

        The seed leaves the database for the duration of one call and never
        reaches an environment variable or a shell history.
        """
        key_id = store.get(entry, attribute='UserName')
        key = store.get(entry)
        missing = tuple(name for name, value in (('UserName', key_id), ('Password', key)) if not value)
        if missing:
            raise EntryIncomplete(
                f'{entry!r} must hold the key id as its username and the key as its password',
                entry=entry,
                missing=missing,
            )
        return cls.authorize(key_id, key)

    def post(self, api: str, body: dict[str, Any]) -> object:
        """One API call, answered with decoded JSON for a parser to read (`_post`)."""
        return _post(self.api_url, ACCOUNT_KEY_VERSION, api, body, self.token)

    def create_key(self, role: Role) -> AppKey:
        """Mint one key in this role. The one call that creates a B2 credential.

        A role rather than a name and an ambient capability list, so the
        account-wide keys and the prefix-scoped readers are the same call with
        different roles instead of two spellings of one request.
        """
        return _created_key(self.post('b2_create_key', role.body(self.account_id)))

    def keys(self) -> tuple[ListedKey, ...]:
        """Every application key on the account, following the pages.

        The page size is the server's choice, not the caller's: a listing that
        stopped at the first answer would report keys that exist as gone --
        which retires nothing and rebuilds an appliance that was fine.
        """
        found: list[ListedKey] = []
        start: str | None = None
        while True:
            body: dict[str, Any] = {'accountId': self.account_id, 'maxKeyCount': PAGE_SIZE}
            if start is not None:
                body['startApplicationKeyId'] = start
            page = _key_page(self.post('b2_list_keys', body))
            found.extend(page.keys)
            start = page.next_key_id
            if not start:
                return tuple(found)

    def file_names(self, bucket_id: str, *, prefix: str) -> tuple[str, ...]:
        """Every object name under `prefix` in one bucket, following the pages.

        The one file call a mint makes: the verification of both keys
        that list the dump prefix -- a key confined to a prefix is refused by
        B2 for a listing outside it, so listing the prefix *as the new key*
        proves the grant is the one asked for. Paged for the reason `keys` is: a listing that stopped at
        the first answer would call an old dump the newest.
        """
        found: list[str] = []
        start: str | None = None
        while True:
            body: dict[str, Any] = {'bucketId': bucket_id, 'prefix': prefix, 'maxFileCount': FILE_PAGE_SIZE}
            if start is not None:
                body['startFileName'] = start
            page = _file_page(self.post('b2_list_file_names', body))
            found.extend(page.names)
            start = page.next_file_name
            if not start:
                return tuple(found)

    def buckets(self, name: str | None = None) -> tuple[Bucket, ...]:
        """The account's buckets, or the one called `name`."""
        body: dict[str, Any] = {'accountId': self.account_id}
        if name is not None:
            body['bucketName'] = name
        return _listed_buckets(self.post('b2_list_buckets', body))

    def delete_key(self, key_id: str) -> None:
        _ = self.post('b2_delete_key', {'applicationKeyId': key_id})


#: The native API version a backup bucket key speaks. `physical` restricts
#: each such key to the bucket through `bucket_ids`, which makes it what B2
#: calls a multi-bucket key, and B2 authorizes one of those on
#: `b2_authorize_account` v4 alone. The calls after it are on v4 too: a new
#: version serves every call, and the calls it did not change behave under
#: it as under the version before ("Native API Versions",
#: https://www.backblaze.com/docs/cloud-storage-native-api-versions).
BUCKET_KEY_VERSION = 'v4'

#: The `action` of a file version that holds bytes. The others a listing of
#: versions answers are `hide`, the marker that hides a name from
#: `b2_list_file_names`, `start`, a large file whose upload is not finished,
#: and `folder` (https://www.backblaze.com/apidocs/b2-list-file-versions).
UPLOAD_ACTION = 'upload'

#: How long one download may go without a byte before it fails. A snapshot is
#: tens of megabytes, so the transfer as a whole is the network's to bound;
#: what this bounds is a connection that stopped answering.
DOWNLOAD_TIMEOUT = 60

#: The size of each piece a download is written to disk in.
DOWNLOAD_CHUNK = 1 << 20


@dataclass(frozen=True)
class StoredFile:
    """One version of one file, as a listing of the bucket answers it.

    `uploaded_ms` is B2's `uploadTimestamp`, milliseconds since the epoch. A
    listing of the current files answers each name's newest version, whose
    `action` is `upload` there; a listing of versions answers every version,
    a hidden name's `hide` marker among them, newest first within a name.
    """

    file_id: str
    name: str
    action: str
    uploaded_ms: int

    @property
    def stored(self) -> bool:
        """Whether this version holds bytes, which a download by its id answers with."""
        return self.action == UPLOAD_ACTION


@dataclass(frozen=True)
class StoredPage:
    """One page of `b2_list_file_names` or `b2_list_file_versions`, and where the page after it starts.

    `next_name` is absent on the last page. A listing of versions pages
    within a name as well, so it names the version to start from too.
    """

    files: tuple[StoredFile, ...]
    next_name: str | None
    next_id: str | None


def _stored_file(entry: payload.Payload) -> StoredFile:
    """One file entry of a listing."""
    uploaded = entry.optional_whole('uploadTimestamp')
    if uploaded is None:
        raise payload.ResponseRejected(
            entry.where, field='uploadTimestamp', expected=payload.Expected.WHOLE_NUMBER, found='null'
        )
    return StoredFile(
        file_id=entry.text('fileId'), name=entry.text('fileName'), action=entry.text('action'), uploaded_ms=uploaded
    )


def _stored_page(answer: object, where: str) -> StoredPage:
    """A listing's page: its files, and the cursor for the next."""
    body = payload.Payload.of(answer, where)
    return StoredPage(
        files=tuple(_stored_file(entry) for entry in body.objects('files')),
        next_name=body.optional_text('nextFileName'),
        next_id=body.optional_text('nextFileId'),
    )


class BucketScopeRefused(CredentialRejected):
    """A key whose authorization restricts it to no bucket, or to more than one, where a bucket key is restricted to one."""


@dataclass(frozen=True)
class BucketSession:
    """A session authorized as a key restricted to one bucket: that bucket's files, listed and downloaded.

    What `Session` is to the account, this is to one bucket's contents, on
    the version such a key speaks (`BUCKET_KEY_VERSION`). The bucket is the
    one the authorization names, so the key needs no `listBuckets` to find
    its id. Downloads go to `download_url` and every other call to `api_url`,
    both from the authorization. The token does not print, for `Session`'s
    reason.
    """

    api_url: str
    download_url: str
    bucket_id: str
    token: Annotated[str, Secret] = field(repr=False, compare=False)

    @classmethod
    def authorize(cls, key: AppKey) -> BucketSession:
        """`b2_authorize_account` as `key`, at `AUTHORIZE_HOST`; a 401 is refused naming the key's id, never the key."""
        resp = requests.get(
            f'{AUTHORIZE_HOST}/b2api/{BUCKET_KEY_VERSION}/b2_authorize_account', auth=(key.key_id, key.key), timeout=30
        )
        if resp.status_code == 401:
            raise CredentialRejected(f'B2 rejected key id {key.key_id!r}')
        resp.raise_for_status()
        return cls._authorized(resp.json())

    @classmethod
    def _authorized(cls, answer: object) -> BucketSession:
        """The v4 answer: the token at the top, the addresses and the key's one bucket under `apiInfo.storageApi`."""
        body = payload.Payload.of(answer, 'b2_authorize_account')
        storage = body.nested('apiInfo').nested('storageApi')
        buckets = storage.nested('allowed').objects('buckets')
        if len(buckets) != 1:
            raise BucketScopeRefused(
                f'the key is restricted to {len(buckets)} buckets, where a backup bucket key is restricted to one'
            )
        return cls(
            api_url=storage.text('apiUrl'),
            download_url=storage.text('downloadUrl'),
            bucket_id=buckets[0].text('id'),
            token=body.text('authorizationToken'),
        )

    def post(self, api: str, body: dict[str, Any]) -> object:
        """One call on the API host, answered with decoded JSON for a parser to read (`_post`)."""
        return _post(self.api_url, BUCKET_KEY_VERSION, api, body, self.token)

    def current(self, *, prefix: str) -> tuple[StoredFile, ...]:
        """Every current file under `prefix`, in name order, following the pages (`b2_list_file_names`).

        A hidden name is not among them: B2 leaves a name whose newest version
        is a `hide` marker out of this listing, so `versions` is what reaches
        such a file. Paged for the reason `Session.file_names` is.
        """
        found: list[StoredFile] = []
        start: str | None = None
        while True:
            body: dict[str, Any] = {'bucketId': self.bucket_id, 'prefix': prefix, 'maxFileCount': FILE_PAGE_SIZE}
            if start is not None:
                body['startFileName'] = start
            page = _stored_page(self.post('b2_list_file_names', body), 'b2_list_file_names')
            found.extend(page.files)
            start = page.next_name
            if not start:
                return tuple(found)

    def versions(self, *, prefix: str) -> tuple[StoredFile, ...]:
        """Every version of every file under `prefix`, hidden ones and hide markers included (`b2_list_file_versions`).

        In name order, and newest first within a name. A page can end inside
        a name, so the next one starts at a name and a version both.
        """
        found: list[StoredFile] = []
        start: tuple[str, str | None] | None = None
        while True:
            body: dict[str, Any] = {'bucketId': self.bucket_id, 'prefix': prefix, 'maxFileCount': FILE_PAGE_SIZE}
            if start is not None:
                body['startFileName'] = start[0]
                if start[1] is not None:
                    body['startFileId'] = start[1]
            page = _stored_page(self.post('b2_list_file_versions', body), 'b2_list_file_versions')
            found.extend(page.files)
            if not page.next_name:
                return tuple(found)
            start = (page.next_name, page.next_id)

    def download(self, file_id: str, destination: Path) -> None:
        """The bytes of the version `file_id`, written to `destination`, which must not exist (`b2_download_file_by_id`).

        By id rather than by name, so a version a `hide` marker hides is
        reached as a current one is. The file is created at mode `0600`
        before a byte arrives.
        """
        with requests.post(
            f'{self.download_url}/b2api/{BUCKET_KEY_VERSION}/b2_download_file_by_id',
            json={'fileId': file_id},
            headers={'Authorization': self.token},
            timeout=DOWNLOAD_TIMEOUT,
            stream=True,
        ) as resp:
            resp.raise_for_status()
            descriptor = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, 'wb') as out:
                for chunk in resp.iter_content(chunk_size=DOWNLOAD_CHUNK):
                    _ = out.write(chunk)


@dataclass(frozen=True)
class MintedKey:
    """A freshly created key, and a session authorized as it.

    The session is part of the answer because retirement has to run as a
    credential that outlives the deletions (`retire_others`).
    """

    session: Session
    app_key: AppKey


def _mint_verified(session: Session, role: Role) -> MintedKey:
    """Create a key in this role and prove it works before anything relies on it."""
    app_key = session.create_key(role)
    minted = Session.authorize(app_key.key_id, app_key.key)
    _ = minted.buckets()
    log.info('minted %s (%s), verified against the API', role.name, app_key.key_id)
    return MintedKey(session=minted, app_key=app_key)


def retire_others(session: Session, role: Role, *, keep: str) -> None:
    """Delete every other key of this role's name, as a credential that survives it.

    The name rather than the whole role, and B2 key names are not unique, so
    what is retired is "everything called this except the one in hand" rather
    than one known predecessor: a run that died after minting left a key nobody
    holds the secret of, and a predecessor scoped differently is exactly what a
    changed role supersedes.

    `session` must be a credential that is still valid once the deletions are
    done -- an authorization token is a token *of a key*, so a session that
    deletes its own key cannot delete the next one.

    Every caller runs this only once the successor is written down somewhere
    durable: the seed rows once it is in the kit, and each mint once the
    caller's push has returned (`delivery.py`).
    """
    for existing in session.keys():  # noqa: SIM118 -- an API call that pages b2_list_keys; a Session is not iterable
        if existing.name == role.name and existing.key_id != keep:
            log.info('deleting superseded %s %s', role.name, existing.key_id)
            session.delete_key(existing.key_id)


#: How a refusal names the credential in hand, and what replacing it takes,
#: by which credential that is. A seed is re-created from the recorded
#: account's master key; a master key is forgotten, so that the re-run prompts
#: for the recorded account's. The command named for the seed is not the one
#: that refused on the seed paths, and the one named for the root is not the
#: one that refused on the root path: each repair changes what the re-run
#: holds, where re-running the refused command unchanged would refuse again.
_SEED_REPAIR = (
    'seed',
    "re-create it from the recorded account's master key with `credentials seed b2 create`",
)
_ROOT_REPAIR = (
    'account root',
    "run `credentials root b2 forget` so that the re-run prompts for the recorded account's master key — or "
    'unset the variable, where `credentials root ls` says the one in hand came from the environment',
)


def verify_account(account_id: str, *, root: bool = False) -> None:
    """Hold the account a credential authorizes as against the one `conventions` records.

    The account is a fact rather than a credential, so it has one home
    (`conventions.B2_ACCOUNT`) and a mint copies nothing: the credential belongs
    to whichever account the operator made it in, and all that is left is to
    prove that account is this installation's. The two ways it can fail to be
    are the ways the fact goes stale -- a kit re-seeded from another B2
    account, a master key typed in from the wrong console, an identifier
    written down wrong -- and all of them would leave live keys in an account
    nothing here manages.

    Both accounts are named, because which of the two is stale is the
    operator's question and neither one alone answers it -- and both repairs
    are named, because each answer has a different one: a wrong record is a
    one-line edit to `conventions`, a wrong credential is replaced by whatever
    replaces that kind of credential. `root` says which kind the caller holds:
    `create_seed` authorizes with the account master key and every other path
    with the seed, and the repair for each is not the same command
    (`_SEED_REPAIR`, `_ROOT_REPAIR`). Either way the command that refused is
    then re-run; the check is what every B2 path here does first, so a re-run
    resumes from nothing created.

    An installation that has recorded no account is refused rather than waved
    through, and the refusal carries the identifier to record: skipping the
    check where the fact is missing is exactly the state that lets a mint run
    against any account at all.
    """
    noun, repair = _ROOT_REPAIR if root else _SEED_REPAIR
    intended = conventions.B2_ACCOUNT.account_id
    if intended is None:
        raise CredentialRejected(
            f'this B2 {noun} authorizes as the account {account_id}, and `conventions.B2_ACCOUNT` records no '
            'account to hold it against: record it as the `account_id` of `conventions.B2_ACCOUNT` and commit '
            'that line, then re-run — until the account is written down, nothing here can tell this one from '
            'the account a kit seeded somewhere else would mint in'
        )
    if account_id != intended:
        raise CredentialRejected(
            f'this B2 {noun} authorizes as {account_id}, but `conventions.B2_ACCOUNT` records {intended} as the '
            'account this installation backs up into: one of the two is stale, and minting here would leave a '
            'live key in an account nothing here manages. If the record is wrong, correct the `account_id` of '
            f'`conventions.B2_ACCOUNT` and commit that line; if the {noun} is, {repair}. Then re-run this command'
        )
    log.info('the %s authorizes as %s, which is the account `conventions` records', noun, account_id)


def create_seed(*, root: masters.Credential, seeds: KdbxStore, seed_entry: str) -> str:
    """Create the seed key from the account master key. Returns its key id.

    The account master key is not part of the seed kit (credentials.md §2): it
    comes from the desktop secret store or a prompt (`masters.py`), is held
    for the length of this call, and the seed it mints is what the kit gets.

    Needed once at bring-up, and again only if the seed is lost — routine
    rotation is `rotate_seed`, which never touches the account root.

    The account is proven before the first key exists, as it is for every mint
    here: an account root typed in from the wrong console would otherwise put
    this installation's whole B2 chain somewhere nothing records.
    """
    session = Session.authorize(root[masters.B2_ACCOUNT_ID], root[masters.B2_KEY])
    verify_account(session.account_id, root=True)
    minted = _mint_verified(session, SEED)
    seeds.put(seed_entry, minted.app_key.key_id, minted.app_key.key)
    # Stored first, retired second: an interrupted run leaves a key the kit does
    # not name, and this is the only thing that can clear it -- a seed key whose
    # secret nobody holds is a live permission, not a spare.
    retire_others(minted.session, SEED, keep=minted.app_key.key_id)
    return minted.app_key.key_id


def holds_seed(store: KdbxStore, entry: str) -> bool:
    """Whether `entry` is a complete seed row: both halves `Session.from_entry` needs."""
    return store.has(entry) and bool(store.get(entry, attribute='UserName')) and bool(store.get(entry))


def rotate_seed(store: KdbxStore, *, seed_entry: str, into: KdbxStore | None = None) -> str:
    """Have the seed mint its successor, store it, and delete the old keys.

    The old key is deleted only after the new one is stored and verified, so
    an interrupted rotation leaves a working seed either way.

    `into` is where the successor is written, defaulting to the database the
    predecessor came from. A whole-kit rotation writes a *new* file (§4.2) and
    the retired one must stay exactly as it was, so it passes the successor
    explicitly rather than letting this edit the kit it is reading.

    **A successor that already holds a complete row is finished, not minted
    over.** That is the state a rotation interrupted after its `put` leaves,
    and once the retirement has reached the predecessor the successor's key is
    the only live one either kit names. So `into` is tested before `store` is
    authorized as: the re-run authorizes as the successor's key, deletes every
    other key of the seed's name, and returns the key id the successor holds.
    A successor row whose key the account no longer accepts is refused at
    that authorization, and its repair is `credentials seed b2 create` into
    that file.

    The account is held against `conventions` before any of it, because the
    rotation's second act is to delete every other key of the seed's name: a
    kit re-seeded from another account would sweep that account's keys.
    """
    if into is not None and holds_seed(into, seed_entry):
        successor = Session.from_entry(into, seed_entry)
        verify_account(successor.account_id)
        kept = into.get(seed_entry, attribute='UserName')
        log.info('the successor kit already holds a seed key (%s); deleting every other key of that name', kept)
        retire_others(successor, SEED, keep=kept)
        return kept

    session = Session.from_entry(store, seed_entry)
    verify_account(session.account_id)
    previous = store.get(seed_entry, attribute='UserName')

    minted = _mint_verified(session, SEED)
    (into or store).put(seed_entry, minted.app_key.key_id, minted.app_key.key)

    # As the successor, not as the predecessor: the predecessor is one of the
    # keys being deleted, and its session stops working the moment it is.
    retire_others(minted.session, SEED, keep=minted.app_key.key_id)
    log.info('seed rotated: %s -> %s', previous, minted.app_key.key_id)
    return minted.app_key.key_id


def mint_management(store: KdbxStore, *, seed_entry: str, role: Role = MANAGEMENT) -> Delivery[AppKey]:
    """Mint a management key in `role` for the bring-up pipeline to place in its slots.

    `role` is `MANAGEMENT`, `physical`'s, unless the caller names the
    `state-backend` stack's (`STATE_BACKEND_MANAGEMENT`); the retirement
    matches that role's name alone, so minting one leaves the other live.

    Deliberately returns the credential instead of storing it: the offline
    store holds seeds, never the credentials automation consumes
    (credentials.md §1 rule 2).

    The retirement comes back with it rather than happening here, so it runs
    after the caller's push and not before it (`delivery.py`, and the
    register's §4 for why). The closure carries the *seed's* session because
    the seed signs the deletions and is not among the keys being deleted.

    The account is proven before anything is created, so a seed belonging to an
    account this installation does not own is refused while the refusal still
    costs nothing. Checked afterward it would leave a live key behind in that
    foreign account, recorded nowhere and known to nobody who could revoke it.
    """
    session = Session.from_entry(store, seed_entry)
    verify_account(session.account_id)
    minted = _mint_verified(session, role)
    return Delivery.of(minted.app_key, lambda: retire_others(session, role, keep=minted.app_key.key_id))


def mint_drill_read_key(session: Session, *, bucket_id: str) -> Delivery[AppKey]:
    """A read-only key confined to the dump prefix of one bucket, for the rebuild drill.

    The same bucket and the same prefix as the appliance's dump key, and the
    disjoint capabilities: the uploader writes what this key lists and reads. What is
    verified is the grant itself, by the one act the drill performs -- the new
    key lists the prefix, as itself, before anything is delivered. B2 refuses
    a prefix-confined key a listing outside its prefix, so the listing that
    succeeds is the listing the grant allows, and a key minted narrower than
    its job is refused here rather than on the drill's first run.

    The retirement comes back with the key rather than happening here, so it
    runs after the caller's push and not before it (`delivery.py`, and the
    register's §4 for why). The closure retires as `session`, the seed that
    minted the key: a read-only key carries no `deleteKeys` and could retire
    nothing, its predecessor least of all.

    The account is held against `conventions` before the key exists, as every
    mint here does: a session for another account would otherwise put a key
    that can read every dump into a bucket nothing here reads back from.
    """
    verify_account(session.account_id)
    role = drill_reads(bucket_id)
    minted = session.create_key(role)
    reader = Session.authorize(minted.key_id, minted.key)
    listed = reader.file_names(bucket_id, prefix=DUMP_PREFIX)
    log.info('minted %s (%s), which lists %d object(s) under %s', role.name, minted.key_id, len(listed), DUMP_PREFIX)
    return Delivery.of(minted, lambda: retire_others(session, role, keep=minted.key_id))


def mint_freshness_dumps_key(session: Session, *, bucket_id: str) -> Delivery[AppKey]:
    """A list-only key confined to the dump prefix of one bucket, for the cluster's dump-age check.

    The same bucket and the same prefix as the appliance's dump key and
    `mint_drill_read_key`, and the narrowest grant of the three: the check
    asks what the newest object is called, and this key can ask that and
    nothing else. Verified the way the drill's key is, by the one act its
    holder performs -- the new key lists the prefix, as itself, before
    anything is delivered.

    The retirement comes back with the key rather than happening here, so it
    runs after the caller's push and not before it (`delivery.py`, and the
    register's §4 for why). The closure retires as `session`, the seed that
    minted the key: a list-only key carries no `deleteKeys` and could retire
    nothing, its predecessor least of all.

    The account is held against `conventions` before the key exists, as every
    mint here does: a session for another account would otherwise put a key
    that names every dump into a bucket nothing here reads back from.
    """
    verify_account(session.account_id)
    role = freshness_dumps(bucket_id)
    minted = session.create_key(role)
    lister = Session.authorize(minted.key_id, minted.key)
    listed = lister.file_names(bucket_id, prefix=DUMP_PREFIX)
    log.info('minted %s (%s), which lists %d object(s) under %s', role.name, minted.key_id, len(listed), DUMP_PREFIX)
    return Delivery.of(minted, lambda: retire_others(session, role, keep=minted.key_id))
