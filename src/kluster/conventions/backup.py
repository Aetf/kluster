"""Backups: the retention classes an app picks from, and the layout of the bucket."""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType

from kluster.conventions.cluster import MONITORING_NAMESPACE


def max_age(period: dt.timedelta) -> dt.timedelta:
    """How old the newest object of a scheduled backup may be before the backup is stale.

    One and a half periods: a run that is merely late -- a slow dump, a
    retried upload -- is still inside it, and a run that was missed is half a
    period overdue by the time it runs out. The one rule for every cadence, so
    a freshness probe and a retention class's threshold cannot disagree about
    what stale means.
    """
    return period * 3 / 2


#: The units the alert rules' duration syntax reads, largest first, each as
#: the length it stands for.
DURATION_UNITS = (
    ('w', dt.timedelta(weeks=1)),
    ('d', dt.timedelta(days=1)),
    ('h', dt.timedelta(hours=1)),
    ('m', dt.timedelta(minutes=1)),
    ('s', dt.timedelta(seconds=1)),
)


def duration(delta: dt.timedelta) -> str:
    """A length of time in the alert rules' duration syntax: one count, one unit.

    The largest unit that divides it exactly, so the same length always reads
    the same way and no length is rounded: a day and a half is `36h`, and ten
    and a half days is `252h`. The syntax has no fractions, which is why the
    unit is chosen by divisibility rather than by size.
    """
    for unit, length in DURATION_UNITS:
        if delta % length == dt.timedelta(0):
            return f'{delta // length}{unit}'
    raise ValueError(f'{delta} is not a whole number of seconds')


@dataclass(frozen=True)
class RetentionClass:
    """A backup retention policy, shared by VolSync/restic and CNPG/barman.

    An app picks a class; nobody writes retain counts or cron lines inline.
    Changing a class is one diff that previews across every affected app.
    """

    name: str
    schedule: str
    """Cron expression for the recurring backup."""
    period: dt.timedelta
    """How often `schedule` fires: the cadence `max_age` is derived from.

    Two spellings of one cadence, as `settings.DUMP_SCHEDULE` and
    `settings.DUMP_PERIOD` are for the appliance's dump: the scheduler reads
    the cron line, the freshness threshold reads the period, and a test holds
    the shape of the one to the other.
    """
    hourly: int | None = None
    daily: int | None = None
    weekly: int | None = None
    monthly: int | None = None

    @property
    def max_age(self) -> str:
        """Freshness threshold for the central vmalert rule family, in its duration syntax.

        Derived, never written: `max_age` over `period` is the one rule for
        stale, and a class carrying a threshold of its own would be the one
        row on which the rule was not one.
        """
        # The module's `max_age`: a method body resolves the bare name at
        # module scope, not on the class.
        return duration(max_age(self.period))


# The schedules are in UTC, and at the home site's night, when its uplink and
# its disks, which most copies go over, are least in use: 11:00 is 03:00 there in
# winter and 04:00 in summer.

#: Daily, a month deep — the default every stateful app gets.
STANDARD = RetentionClass(name='standard', schedule='0 11 * * *', period=dt.timedelta(days=1), daily=30)
#: Irreplaceable data: a month of dailies plus a year of monthlies.
PRECIOUS = RetentionClass(name='precious', schedule='0 11 * * *', period=dt.timedelta(days=1), daily=30, monthly=12)
#: Large and slow-changing; weekly is enough and cheaper to store. The rule
#: gives its threshold as ten and a half days (`252h`): a missed Sunday run is
#: reported on the Wednesday after, not on the Tuesday a hand-picked nine days
#: would have. An hour after the daily ones, so that the two do not start
#: together.
BULKY = RetentionClass(name='bulky', schedule='0 12 * * 0', period=dt.timedelta(weeks=1), weekly=4)

RETENTION_CLASSES = (STANDARD, PRECIOUS, BULKY)


ETCD_SNAPSHOT_PREFIX = 'etcd'
#: The name of the etcd snapshots' scope on the backup bucket: the name
#: `physical` mints the scope's writer key under and exports it by, which
#: `credentials` reads it by when it seals it for the snapshot
#: (`conventions.sealed.ETCD_WRITER_KEY`).
ETCD_SCOPE = 'etcd'
#: The name of the etcd snapshots' read-only scope on the backup bucket: the
#: name `physical` mints the key that lists and reads the snapshots under and
#: exports it by, which `credentials` reads it by when it seals it for the
#: restore-verify (`conventions.sealed.ETCD_READER_KEY`).
ETCD_READER_SCOPE = 'etcd-reader'
STATE_DUMP_PREFIX = 'pulumi-state'

#: The etcd restore-verify's age identity, public half: one recipient, in a
#: file `credentials derived etcd-drill-age-identity generate` writes in the
#: checkout and the operator commits, in the same run that seals the private
#: half into `k8s-base` (`conventions.sealed.ETCD_DRILL_IDENTITY`). A
#: convention rather than a script's constant because the file has two
#: programs: the command that writes it, and the stack that encrypts each
#: etcd snapshot to it beside the escrowed backup generations, whose read
#: lands after the file does (credentials.md §1 rule 6). It sits in this
#: package, which a script and a stack program can both import, so the
#: program finds it with no checkout around it.
ETCD_DRILL_RECIPIENT = Path(__file__).with_name('etcd-drill-recipient.txt')

#: The backup bucket, and it is not on the provider whose loss it insures
#: (storage.md §4): a backup kept at that provider is not a backup. The name is
#: explicit because a B2 bucket name is global and the bucket is addressed from
#: outside this program. A prefix added here lengthens the listings of the
#: prefixes that sort before it: storage.md §4 says which bucket it belongs in.
BUCKET_BACKUP = 'aetf-kluster-backup'

#: The databases' own backup bucket, on the same account, and apart from
#: `BUCKET_BACKUP` by storage.md §4's rule on listings. Its name is explicit
#: for the reason `BUCKET_BACKUP`'s is.
BUCKET_DATABASES = 'aetf-kluster-backup-databases'

#: The archive bucket, for the copies of files that are written once and read
#: back only after a loss, and the AWS region it belongs in. It is on
#: `providers.AWS_ACCOUNT` rather than on the backup buckets' account for the
#: storage class: S3 Glacier Deep Archive keeps a gigabyte at about a seventh of
#: B2's price, and hands an object back within 48 hours, which a restore of such
#: files can wait for and a database's cannot. The name is explicit because an S3
#: bucket name is global, and because the keys of the bucket are confined to it
#: by name (`kluster.scripts.credentials.aws`): a rename is a new mint of both.
BUCKET_ARCHIVE = 'aetf-kluster-archive'
BUCKET_ARCHIVE_REGION = 'us-west-2'

#: The size of the packs a repository in the archive bucket is written in, in
#: MiB, and so what tells them apart there: restic closes a pack once it has
#: reached this size, so a full one is over it, and the bucket archives what is
#: over it and nothing under it (storage.md §4). The trees, which every backup
#: reads, stay under it for as long as one backup writes less of them. A change
#: is for the packs written after it, and one that raises it leaves those before
#: archived.
ARCHIVE_PACK_MIB = 64

#: How long a backup bucket keeps a prior version before its lifecycle rule
#: removes it. Nothing in automation holds a delete capability, so a restic or
#: barman deletion degrades to a hide — and this is how long that hide has to
#: be recoverable before it ages out (storage.md §4).
BACKUP_VERSION_RETENTION_DAYS = 30

#: How long an etcd snapshot under `ETCD_SNAPSHOT_PREFIX` stays current before
#: the bucket hides it (storage.md §4, §5 item 1). Retention of the snapshots
#: is the bucket's job rather than a prune's: each snapshot is a whole backup
#: on its own, so its age alone says it is no longer needed. A hidden snapshot
#: then ages out on `BACKUP_VERSION_RETENTION_DAYS` like any other version.
ETCD_SNAPSHOT_RETENTION_DAYS = 14


class BackupFamily(StrEnum):
    """What fills a namespace's prefix of the bucket, one writer key each.

    A family's value is the word its prefix of the bucket and its key's scope
    begin with (`repo_path`, `writer_scope`), so one namespace's keys never
    share a prefix (storage.md §4). The bucket remembers every path written, so
    a change to a value strands each backup already under it. Which bucket a
    family belongs in is storage.md §4's rule on listings.
    """

    VOLSYNC = 'volsync'
    """The restic repositories of the namespace's claims under a retention
    class, each named by its claim's base name."""
    BARMAN = 'cnpg'
    """The archives of the namespace's databases, each named by its database's server name."""
    VM = 'vm'
    """The `vmbackup` copies of the namespace's VictoriaMetrics stores, each
    named by its store."""

    @property
    def bucket(self) -> str:
        """The bucket that holds the family's prefixes, which its writer keys (`writer_scope`) reach."""
        match self:
            case BackupFamily.BARMAN:
                return BUCKET_DATABASES
            case BackupFamily.VOLSYNC | BackupFamily.VM:
                return BUCKET_BACKUP


def repo_path(family: BackupFamily, namespace: str, name: str = '') -> str:
    """Where one of a family's stores is in the family's bucket: the restic repository, the archive or the copy `name`.

    With no name it is the prefix of every store of the family in the
    namespace, with its trailing `/`. It is the one layout of the families'
    stores, so what each family backs up is derivable from the program, and a
    change to it strands each backup already at the path it gave.
    """
    return f'{family.value}/{namespace}/{name}'


def writer_scope(namespace: str, family: BackupFamily) -> str:
    """The name of one namespace's writer key of one family, on the family's bucket (`BackupFamily.bucket`).

    The scope name `physical` mints the key under and exports it by, which is
    how `credentials` finds the key it seals for the namespace.
    """
    return f'{family.value}-{namespace}'


#: Every namespace something backs up into the bucket, with the families that
#: fill its prefix: a namespace with a claim under a retention class backs up
#: through VolSync, one with a database through barman, one with a
#: VictoriaMetrics store through `vmbackup`, and a namespace with none of them
#: is not here (rfc-008 §4.2). Three programs agree on it: `physical` declares
#: each family's writer key from it, `credentials` seals those keys into the
#: configuration of the stack that declares what reads them
#: (`conventions.sealed.NAMESPACE_WRITER_KEYS`), and that stack declares the claims,
#: databases and stores that use them -- `apps` for an application's
#: namespace, `k8s-base` for the platform's. It names every namespace the
#: waves back up from the start, so that the `physical` apply after it mints
#: every key the migration needs.
#:
#: An application's namespace is named after the application it holds, except
#: where a ported ciphertext fixes it: a legacy SealedSecret is sealed
#: namespace-wide, and opens only in the namespace it was sealed to
#: (declarative/workloads.md §5).
BACKED_NAMESPACES: Mapping[str, frozenset[BackupFamily]] = MappingProxyType(
    {
        'serving-system': frozenset({BackupFamily.VOLSYNC}),
        'splitpro': frozenset({BackupFamily.BARMAN, BackupFamily.VOLSYNC}),
        'matrix': frozenset({BackupFamily.VOLSYNC}),
        'syncthing': frozenset({BackupFamily.VOLSYNC}),
        'webdav': frozenset({BackupFamily.VOLSYNC}),
        'golinks': frozenset({BackupFamily.VOLSYNC}),
        'emailproxy': frozenset({BackupFamily.VOLSYNC}),
        'spoolman': frozenset({BackupFamily.VOLSYNC}),
        'shoko': frozenset({BackupFamily.VOLSYNC}),
        'immich': frozenset({BackupFamily.BARMAN}),
        'jellyfin': frozenset({BackupFamily.VOLSYNC}),
        'qbittorrent': frozenset({BackupFamily.VOLSYNC}),
        MONITORING_NAMESPACE: frozenset({BackupFamily.VM}),
    }
)
