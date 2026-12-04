"""The backup bucket, and the keys that may fill it but not empty it.

The bucket lives on Backblaze B2 rather than beside the cluster, and that is
the whole point: a backup kept at the provider whose loss it insures is not a
backup, and tenancy termination is an enumerated risk (storage.md §4,
nodes.md §3.1). Everything the cluster's durability rests on lands here —
etcd snapshots, VolSync's restic repositories, CNPG's barman archives, and
the `vmbackup` copies of the monitoring stack's VictoriaMetrics stores
(storage.md §5).

**Backups are the HA mechanism, so their deletability is a threat.** A
compromised app namespace or a runaway CI job must not be able to destroy the
safety net it lives inside, and the design answers that with two rules which
only work together (storage.md §4, backup-integrity rules):

-   **No key in automation carries `deleteFiles`.** A store's writer key is
    `listFiles + readFiles + writeFiles` — list and read included because
    restic and barman cannot *back up* without reading their own index, and
    `vmbackup` lists the destination to upload only the parts it lacks, so a
    literally write-only key is not an option for them. The etcd snapshots'
    uploader reads nothing, and its key is `writeFiles` alone; the key that
    reads the snapshots back is `listFiles + readFiles`, and writes nothing.
    Without the delete capability a B2 deletion degrades to a **hide**: the
    version stops being current and stays recoverable.
-   **A key whose consumer keeps a store in the bucket also carries
    `listBuckets`.** restic, barman and `vmbackup` each read a name that may
    not exist yet — a repository's config, an archive's object, a backup's
    completion marker — and take only a "not found" for absence. B2's S3 API
    answers that read with 403 instead of 404 unless the key holds
    `listBuckets`, so without it a store's first backup cannot start. The
    capability reads this bucket's own settings and nothing in it. The etcd
    snapshots' keys go without: the uploader reads nothing, and the reader
    downloads only a file it has just listed, so it never asks after a name
    that may be missing.
-   **A lifecycle rule is what finally removes a hidden version**, after
    `conventions.BACKUP_VERSION_RETENTION_DAYS`. That is the floor under both
    ransomware and a fat finger, and it is also what lets each consumer keep
    running its own prune on its own retention class — the prune's deletions
    are hides, and the hides age out. Retention semantics survive; nothing in
    automation can destroy a version before its time.

**A consumer whose objects are each a whole backup leaves its retention to the
bucket.** The etcd snapshots are that consumer: a second rule on their prefix
hides a snapshot a fixed number of days after its upload, and the whole-bucket
rule purges it after that like any hidden version, so nothing prunes them. A
restic repository, a barman archive and a `vmbackup` copy are not such
consumers: each is a store a newer backup builds on, so an old file in it can
be part of the newest backup, its prefix carries no hiding rule, and its prune
stays its own (storage.md §4).

**Each key reaches one prefix.** An app's restic key sees
`volsync/<its-namespace>/` and nothing else; barman's `cnpg/<namespace>/`,
`vmbackup`'s `vm/<namespace>/` and the etcd snapshots likewise. The prefixes are not restated here — they come from the one bucket
layout in `conventions`, so the inventory of what is backed up stays derivable
from the program rather than from a key list.

The **management key** this component authenticates as is minted by the
`credentials` family from the B2 seed (docs/credentials.md §3) and read here,
at the line that builds the provider — this component is the account's only
consumer, so the connection is its own (rfc-002 §8.1). Not here at all: the
state-backend appliance's write-only dump key, which belongs to a different
bucket entirely (`kluster-state-backend`) because the dumps must have
somewhere to land before Pulumi exists.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import pulumi
import pulumi_b2 as b2
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.lib import bucket
from putils import Component, own_provider_opts, with_provider

#: The base set of a writer key whose consumer keeps a store in the bucket.
#: `readFiles` and `listFiles` are not generosity: restic and barman read their
#: own index before every write, and `vmbackup` lists what the destination
#: holds, so a key without them cannot take a backup at all.
WRITER_CAPABILITIES: tuple[str, ...] = ('listFiles', 'readFiles', 'writeFiles')

#: What a writer whose consumer keeps a store in the bucket needs: the above,
#: and `listBuckets` so that B2 can say a name is missing.
#:
#: restic, barman and `vmbackup` each read a name that may not exist yet, as
#: part of an ordinary run -- restic's `init` stats the repository's config,
#: barman heads its objects, `vmbackup` gets its completion marker before
#: every backup -- and each takes only a 404 (`NoSuchKey`) for absence, any
#: other answer being a failure. B2's S3 API answers a GET or HEAD of a
#: missing name with 403 `Cannot access bucket` instead of 404 unless the key
#: holds `listBuckets` (kopia/kopia#5329, bisected over single capabilities;
#: Aetf/kluster-ops#864, probed under this bucket's own `vmbackup` key).
#: Backblaze documents the capability as list and head bucket, and on a key
#: restricted to one bucket that is a read of that bucket's own settings:
#: nothing on files, nothing beyond the bucket, and no write.
#:
#: The grant stands apart from the base set so that it comes out whole: if B2
#: ever answers a missing name with 404 without it, this line is the change.
STORE_WRITER_CAPABILITIES: tuple[str, ...] = (*WRITER_CAPABILITIES, 'listBuckets')

#: What an uploader that keeps no store needs: it puts objects and reads none.
#: The etcd snapshot's calls are `PutObject` and, for a snapshot large enough,
#: the multipart upload's create, part, complete and abort, and B2 asks
#: `writeFiles` of every one of them.
UPLOADER_CAPABILITIES: tuple[str, ...] = ('writeFiles',)

#: What a consumer that reads a prefix back needs: it lists the names and
#: downloads a file it listed, and writes nothing.
READER_CAPABILITIES: tuple[str, ...] = ('listFiles', 'readFiles')

#: Unfinished large files are the invisible half of an object-storage bill: a
#: multipart upload killed mid-flight bills for its parts forever and appears
#: in no listing. A day is far longer than any mover's retry window.
UNFINISHED_UPLOAD_DAYS = 1

#: Where the backup account's key pair is read — here, at the line that builds
#: the provider, and nowhere else (rfc-002 §8.1). Both halves are secrets: the
#: id is not the key, but it names the one key of that name the account holds,
#: and the pair is one credential.
#:
#: The provider is built inside this component because this component is its
#: only consumer. If a second one ever declares against the account — a second
#: bucket, a restore drill with a credential of its own — it moves up to the
#: stack program, by the same test that puts the cloud provider there.
APPLICATION_KEY_ID = 'b2ApplicationKeyId'
APPLICATION_KEY = 'b2ApplicationKey'


class UnseparatedPrefix(ValueError):
    """A scope whose prefix has no trailing separator, and so matches its siblings too."""

    def __init__(self, message: str, *, scope: str, prefix: str) -> None:
        super().__init__(message)
        self.scope: str = scope
        self.prefix: str = prefix


class NonPositiveHideAge(ValueError):
    """A hide age under a day, which would give the scope no hiding rule.

    B2 takes a hide age of a day or more, and the provider sends a zero as
    unset, so a scope asking to be hidden at once would be kept forever
    instead; a negative age means nothing.
    """

    def __init__(self, message: str, *, scope: str, days: int) -> None:
        super().__init__(message)
        self.scope: str = scope
        self.days: int = days


class OverlappingHide(ValueError):
    """A hiding scope whose prefix also covers files another scope writes.

    B2 applies a rule to every file whose name starts with its prefix, so a
    hide on a prefix that encloses or repeats another writer's would retire
    that consumer's files on the same timer, current backups included. A
    scope that writes nothing puts no file there for the hide to reach.
    """

    def __init__(self, message: str, *, scope: str, other: str) -> None:
        super().__init__(message)
        self.scope: str = scope
        self.other: str = other


class DuplicateScope(ValueError):
    """Two scopes under one name, which is the key's name too."""

    def __init__(self, message: str, *, scope: str) -> None:
        super().__init__(message)
        self.scope: str = scope


@dataclass(frozen=True)
class Scope:
    """One consumer of the bucket: the prefix its key reaches, what the key may do there, and whether the bucket retires its files.

    The prefix ends in a separator, and that is load-bearing rather than
    cosmetic — B2 matches a name prefix as plain text, so `volsync/app` also
    matches `volsync/apple/…`. The trailing slash is what makes a prefix mean
    a directory.
    """

    name: str
    prefix: str
    hide_after_days: int | None = None
    """How many days after its upload the bucket hides a file under the prefix.

    Set for a consumer that leaves its retention to the bucket, which is safe
    only where every object is a whole backup on its own, so that age alone
    says an object is no longer needed. `None` for a consumer that prunes its
    own store, where an old file can still be part of the newest backup and a
    hide on a timer would delete a live one.
    """
    capabilities: tuple[str, ...] = WRITER_CAPABILITIES
    """The B2 capabilities the scope's key carries, as few as its consumer needs.

    The base writer set unless the consumer needs another: a consumer that
    keeps a store in the bucket takes `STORE_WRITER_CAPABILITIES`, an uploader
    that reads nothing `UPLOADER_CAPABILITIES`, and one that only reads the
    prefix back `READER_CAPABILITIES`.
    """


def etcd_scope() -> Scope:
    """The control plane's hourly snapshots, which a CronJob in the cluster ships (`components.backup.etcd`).

    The scope is declared with the bucket, and its writer key with it, which
    the snapshot uploads with once `credentials` has sealed it into `k8s-base`
    (`conventions.sealed.ETCD_WRITER_KEY`). Its retention is the bucket's: a
    snapshot is hidden `ETCD_SNAPSHOT_RETENTION_DAYS` after its upload, since
    every snapshot is a whole backup on its own. Its key is an uploader's,
    `writeFiles` alone: `talos-backup` puts the object, in parts when it is
    large, and lists and reads nothing, so it never asks B2 about a missing
    name either. Reading the snapshots back is `etcd_reader_scope`'s.
    """
    return Scope(
        name=conventions.ETCD_SCOPE,
        prefix=f'{conventions.ETCD_SNAPSHOT_PREFIX}/',
        hide_after_days=conventions.ETCD_SNAPSHOT_RETENTION_DAYS,
        capabilities=UPLOADER_CAPABILITIES,
    )


def etcd_reader_scope() -> Scope:
    """The etcd snapshots read back: a listing of the prefix and a download of what it lists, and no write.

    Its own key rather than the uploader's, because whoever reads the
    snapshots must not be able to write one. A recovery and the
    restore-verify both take the newest name under the prefix, so a key that
    could upload would let any code its consumer runs plant the snapshot a
    recovery bootstraps the cluster from. It is sealed into `k8s-base` for the
    restore-verify (`conventions.sealed.ETCD_READER_KEY`). It hides nothing:
    the prefix's retention is `etcd_scope`'s rule, and this scope, writing
    nothing, puts no file under it. No `listBuckets`: the consumer downloads a
    file it has just listed, so it never needs B2 to tell a missing name from
    a refused one.
    """
    return Scope(
        name=conventions.ETCD_READER_SCOPE,
        prefix=f'{conventions.ETCD_SNAPSHOT_PREFIX}/',
        capabilities=READER_CAPABILITIES,
    )


def volsync_scope(namespace: str) -> Scope:
    """One namespace's restic repositories — every backed-up PVC it owns.

    Named as `conventions` names the family's scope, which is the name
    `credentials` reads the key by when it seals it.
    """
    return Scope(
        name=conventions.writer_scope(namespace, conventions.BackupFamily.VOLSYNC),
        prefix=conventions.volsync_repo_path(namespace, ''),
        capabilities=STORE_WRITER_CAPABILITIES,
    )


def barman_scope(namespace: str) -> Scope:
    """One namespace's database archives, base backups and WAL alike, under its family's scope (`writer_scope`)."""
    return Scope(
        name=conventions.writer_scope(namespace, conventions.BackupFamily.BARMAN),
        prefix=conventions.barman_repo_path(namespace, ''),
        capabilities=STORE_WRITER_CAPABILITIES,
    )


def metrics_scope(namespace: str) -> Scope:
    """One namespace's `vmbackup` copies, every VictoriaMetrics store it holds, under its family's scope."""
    return Scope(
        name=conventions.writer_scope(namespace, conventions.BackupFamily.VM),
        prefix=conventions.metrics_repo_path(namespace, ''),
        capabilities=STORE_WRITER_CAPABILITIES,
    )


class BackupBucket(Component, pulumi_type='kluster:backup:BackupBucket'):
    """The backup bucket, its lifecycle rules, and one key per consumer.

    `scopes` is the roll of consumers, and it arrives from the caller: which
    namespaces exist is not this module's to know, and the consumers that exist
    whether or not any application does are no more this module's than the
    rest.
    """

    def __init__(
        self,
        name: str,
        *,
        bucket_name: str,
        retention_days: int,
        scopes: Sequence[Scope],
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        _check(scopes)
        config = pulumi.Config()
        provider = b2.Provider(
            f'{name}-b2',
            application_key_id=config.require_secret(APPLICATION_KEY_ID),
            application_key=config.require_secret(APPLICATION_KEY),
            opts=own_provider_opts(opts),
        )
        super().__init__(name, opts=with_provider(opts, provider))
        self.provider = provider
        self.bucket_name = bucket_name
        self.scopes = tuple(scopes)

        self.bucket = b2.Bucket(
            f'{name}-backup',
            bucket_name=bucket_name,
            bucket_type='allPrivate',
            lifecycle_rules=[
                b2.BucketLifecycleRuleArgs(
                    # The whole bucket: every consumer's versions age out on
                    # the same floor, because the floor is a property of the
                    # bucket rather than a favor each consumer does itself.
                    file_name_prefix='',
                    # Deliberately no `days_from_uploading_to_hiding` here:
                    # that one hides *current* files on a timer, which on a
                    # prefix whose consumer prunes for itself means deleting
                    # live backups on a schedule.
                    days_from_hiding_to_deleting=retention_days,
                    days_from_starting_to_canceling_unfinished_large_files=UNFINISHED_UPLOAD_DAYS,
                ),
                # One hiding rule per consumer that leaves its retention to
                # the bucket. Its prefix overlaps the rule above, and B2
                # applies to a file the smallest value each property takes
                # among the rules whose prefix its name starts with, so the
                # file is hidden on this rule's timer and purged on the floor
                # above. That is why this rule states the hide alone: the
                # floor stays the whole-bucket rule's to set.
                *(
                    b2.BucketLifecycleRuleArgs(
                        file_name_prefix=scope.prefix,
                        days_from_uploading_to_hiding=scope.hide_after_days,
                    )
                    for scope in scopes
                    if scope.hide_after_days is not None
                ),
            ],
            opts=self.child_opts(
                # The safety net every other resource's destroy path assumes.
                protect=True,
                # A bucket's name is unique across all of B2, which refuses a
                # second bucket under it, so a replacement created before the
                # delete would fail.
                delete_before_replace=True,
            ),
        )

        # Keys are not protected. They are the one thing here meant to be
        # replaced freely — rotation is a mint and a retire, and a protected
        # key would turn routine rotation into an unprotect diff.
        self.keys = {
            scope.name: b2.ApplicationKey(
                f'{name}-backup-{scope.name}',
                key_name=f'{bucket_name}-{scope.name}',
                capabilities=list(scope.capabilities),
                # `bucket_ids` rather than the deprecated singular field; the
                # key sees this bucket and no other in the account.
                bucket_ids=[self.bucket.bucket_id],
                name_prefix=scope.prefix,
                opts=self.child_opts(),
            )
            for scope in scopes
        }

        self.register_outputs({})

    @property
    def bucket_id(self) -> pulumi.Output[str]:
        """The bucket's id, which is what a key is scoped against."""
        return self.bucket.bucket_id

    @property
    def endpoint(self) -> str:
        """The S3-compatible endpoint every client of the bucket speaks: the account's."""
        return conventions.B2_ACCOUNT.s3_endpoint

    def key_id(self, scope: str) -> pulumi.Output[str]:
        """The public half of one consumer's credential."""
        return self.keys[scope].application_key_id

    def key_secret(self, scope: str) -> pulumi.Output[str]:
        """The secret half. The provider classifies it; this only passes it on."""
        return self.keys[scope].application_key


#: Each variable rclone reads a half of the key from (`kluster.lib.bucket`),
#: and the key of a backup key's Secret that half is sealed under
#: (`conventions.WRITER_KEY_FIELDS`).
KEY_VARIABLES: Mapping[str, str] = {
    bucket.ACCESS_KEY_ID: 'AWS_ACCESS_KEY_ID',
    bucket.SECRET_ACCESS_KEY: 'AWS_SECRET_ACCESS_KEY',
}


def bucket_environment(secret: str) -> list[k8s.core.v1.EnvVarArgs]:
    """A bucket step's environment: rclone's remote on the backup account, its key from the Secret `secret`.

    The remote's settings go in as values (`kluster.lib.bucket.remote`), and
    the key's two halves by `secretKeyRef`, from the keys a backup key's
    Secret carries them under (`KEY_VARIABLES`). Only the container handed
    this environment holds the key.
    """
    return [
        *(
            k8s.core.v1.EnvVarArgs(name=name, value=value)
            for name, value in bucket.remote(conventions.B2_ACCOUNT).items()
        ),
        *(
            k8s.core.v1.EnvVarArgs(
                name=name,
                value_from=k8s.core.v1.EnvVarSourceArgs(
                    secret_key_ref=k8s.core.v1.SecretKeySelectorArgs(name=secret, key=field)
                ),
            )
            for name, field in KEY_VARIABLES.items()
        ),
    ]


def _check(scopes: Sequence[Scope]) -> None:
    """Refuse a scope set that would hand a key more than its own prefix, or a hide more than its own files.

    A hide age under a day is refused too: B2 takes one of a day or more, and
    the provider sends a zero as unset, so the scope would get no hiding rule.
    """
    seen: set[str] = set()
    for scope in scopes:
        if not scope.prefix.endswith('/'):
            raise UnseparatedPrefix(
                f'scope {scope.name!r} has prefix {scope.prefix!r}: a prefix without a trailing '
                'separator also matches its siblings, which is the opposite of prefix-scoping',
                scope=scope.name,
                prefix=scope.prefix,
            )
        if scope.hide_after_days is not None and scope.hide_after_days <= 0:
            raise NonPositiveHideAge(
                f'scope {scope.name!r} asks to be hidden {scope.hide_after_days} days after upload: '
                'B2 takes a day or more, and the provider sends a zero as unset, so the scope would get '
                'no hiding rule',
                scope=scope.name,
                days=scope.hide_after_days,
            )
        if scope.name in seen:
            raise DuplicateScope(f'scope {scope.name!r} is declared twice', scope=scope.name)
        seen.add(scope.name)
    # A hide stays on its own consumer's files: a hiding scope inside another
    # scope's prefix is fine, one enclosing or repeating the prefix of a scope
    # that writes is not. A scope whose key cannot write puts no file under
    # its prefix, so the hide can retire nothing of its.
    for scope in scopes:
        if scope.hide_after_days is None:
            continue
        for other in scopes:
            if other is scope or 'writeFiles' not in other.capabilities:
                continue
            if other.prefix.startswith(scope.prefix):
                raise OverlappingHide(
                    f'scope {scope.name!r} hides files under {scope.prefix!r} {scope.hide_after_days} days after '
                    f'upload, and scope {other.name!r} writes under {other.prefix!r}: B2 would hide that '
                    "consumer's files on the same timer, current backups included",
                    scope=scope.name,
                    other=other.name,
                )
