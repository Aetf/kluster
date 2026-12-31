"""The archive bucket: where the restic repositories of files on the NAS lie, in S3 Glacier Deep Archive (cluster/storage.md §4, "The archive bucket").

**The bucket archives by size, and restic writes what makes that work.** A
backup reads a repository's index, its snapshots and its trees, and never the
packs that hold the files. Trees and files are both packs under `data/`, and
VolSync can have restic write neither in a class of its own
(backube/volsync#2247). So the repositories are written in packs of
`conventions.ARCHIVE_PACK_MIB`, and a lifecycle rule moves every object under
a repository's `data/` that is over that size to `DEEP_ARCHIVE`: a full pack is
over it, and one of trees would be only where a single backup wrote that much of
them. What is under it, and over the 128 KiB that is the least S3 bills an
object of the class for, goes to `GLACIER_IR`, which is read at once. All else
stays in `STANDARD`.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence

import pulumi
import pulumi_aws as aws

from kluster import conventions
from putils import Component

__all__ = ('ArchiveBucket',)

#: How long the parts of an upload that was cut off are kept. A copy that
#: starts again uploads the pack from its beginning.
_UNFINISHED_UPLOAD_DAYS = 7

#: The size over which a pack is a full one, in bytes.
_FULL_PACK = conventions.ARCHIVE_PACK_MIB * 2**20

#: The least S3 bills an object of `GLACIER_IR` for, in bytes. By default it
#: moves no smaller one either.
_LEAST_MOVED = 128 * 2**10

#: At the first midnight UTC after the upload, which is the soonest a lifecycle
#: acts: S3 rounds the days of a rule up to the next one.
_AT_ONCE = 0


class ArchiveBucket(Component, pulumi_type='kluster:backup:ArchiveBucket'):
    """The archive bucket: private, versioned, archiving the full packs of each of `repositories`, paths in the bucket.

    A version that is no longer current goes after `retention_days`. No rule
    ends a current object. The provider arrives in `opts`.
    """

    bucket: aws.s3.Bucket

    def __init__(
        self,
        name: str,
        *,
        bucket_name: str,
        retention_days: int,
        repositories: Sequence[str],
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        super().__init__(name, opts=opts)

        self.bucket = aws.s3.Bucket(
            name,
            bucket=bucket_name,
            opts=self.child_opts(
                # The copies themselves.
                protect=True,
                # A bucket's name is unique across all of S3, which refuses a
                # second bucket under it.
                delete_before_replace=True,
            ),
        )
        _ = aws.s3.BucketPublicAccessBlock(
            f'{name}-private',
            bucket=self.bucket.bucket,
            block_public_acls=True,
            block_public_policy=True,
            ignore_public_acls=True,
            restrict_public_buckets=True,
            opts=self.child_opts(),
        )
        versioning = aws.s3.BucketVersioning(
            f'{name}-versions',
            bucket=self.bucket.bucket,
            versioning_configuration=aws.s3.BucketVersioningVersioningConfigurationArgs(status='Enabled'),
            # Its deletion suspends versioning, and a deletion in the bucket is
            # then for good.
            opts=self.child_opts(protect=True),
        )
        _ = aws.s3.BucketLifecycleConfiguration(
            f'{name}-lifecycle',
            bucket=self.bucket.bucket,
            rules=[
                _expiry(retention_days),
                *(rule for repository in repositories for rule in _archiving(repository)),
            ],
            opts=self.child_opts(depends_on=[versioning]),
        )

        self.register_outputs({})


def _expiry(retention_days: int) -> aws.s3.BucketLifecycleConfigurationRuleArgs:
    """The rule of the whole bucket that ends what is left behind: old versions, markers with none behind them, unfinished uploads."""
    return aws.s3.BucketLifecycleConfigurationRuleArgs(
        id='noncurrent',
        status='Enabled',
        filter=aws.s3.BucketLifecycleConfigurationRuleFilterArgs(prefix=''),
        noncurrent_version_expiration=aws.s3.BucketLifecycleConfigurationRuleNoncurrentVersionExpirationArgs(
            noncurrent_days=retention_days
        ),
        # The marker of an object whose last version is gone. It ends no object.
        expiration=aws.s3.BucketLifecycleConfigurationRuleExpirationArgs(expired_object_delete_marker=True),
        abort_incomplete_multipart_upload=aws.s3.BucketLifecycleConfigurationRuleAbortIncompleteMultipartUploadArgs(
            days_after_initiation=_UNFINISHED_UPLOAD_DAYS
        ),
    )


def _archiving(repository: str) -> Iterator[aws.s3.BucketLifecycleConfigurationRuleArgs]:
    """The rules that move the packs of `repository` by size. Both bounds of a filter leave their own value out."""
    for storage_class, over, under in (
        ('DEEP_ARCHIVE', _FULL_PACK, None),
        ('GLACIER_IR', _LEAST_MOVED, _FULL_PACK + 1),
    ):
        yield aws.s3.BucketLifecycleConfigurationRuleArgs(
            id=f'{repository} {storage_class}',
            status='Enabled',
            filter=aws.s3.BucketLifecycleConfigurationRuleFilterArgs(
                and_=aws.s3.BucketLifecycleConfigurationRuleFilterAndArgs(
                    prefix=f'{repository}/data/', object_size_greater_than=over, object_size_less_than=under
                )
            ),
            transitions=[
                aws.s3.BucketLifecycleConfigurationRuleTransitionArgs(days=_AT_ONCE, storage_class=storage_class)
            ],
        )
