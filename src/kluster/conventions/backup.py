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


#: How often each backed claim's spot-restore runs, whatever its class's
#: period: weekly. A run judges the newest copy, and the copy before it where
#: the claim declares a database, so two consecutive copies are judged each
#: week and the copies between two runs are not (operations.md §4).
SPOT_RESTORE_PERIOD = dt.timedelta(weeks=1)
#: How many hours after its class's backup a spot-restore starts: the backups
#: of a class all start at one time and take minutes, so the drill reads the
#: copy that day's backup made.
SPOT_RESTORE_DELAY = 2
#: The day a spot-restore runs on where its class backs up every day: Sunday,
#: cron's 0.
SPOT_RESTORE_WEEKDAY = 0
_HOURS_PER_DAY = 24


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

    @property
    def spot_restore(self) -> str:
        """Cron expression for the weekly spot-restore of a claim under the class.

        Derived, never written, as `max_age` is: `SPOT_RESTORE_DELAY` after
        the backup's time of day, on the backup's own weekday where its
        schedule names one and on `SPOT_RESTORE_WEEKDAY` otherwise, so every
        class's drill runs once a week (`SPOT_RESTORE_PERIOD`) and after a
        backup of that day. A schedule whose minute and hour are not single
        numbers, or whose backup is too late in the day for the drill to
        follow it on the same day, has no such line and is refused.
        """
        minute, hour, _, _, weekday = self.schedule.split()
        if not (minute.isdigit() and hour.isdigit()) or int(hour) + SPOT_RESTORE_DELAY >= _HOURS_PER_DAY:
            raise ValueError(
                f'the class {self.name!r} backs up at {self.schedule!r}, which no spot-restore '
                f'{SPOT_RESTORE_DELAY} hours later on the same day follows'
            )
        day = weekday if weekday.isdigit() else str(SPOT_RESTORE_WEEKDAY)
        return f'{minute} {int(hour) + SPOT_RESTORE_DELAY} * * {day}'


#: Daily, a month deep — the default every stateful app gets.
STANDARD = RetentionClass(name='standard', schedule='0 3 * * *', period=dt.timedelta(days=1), daily=30)
#: Irreplaceable data: a month of dailies plus a year of monthlies.
PRECIOUS = RetentionClass(name='precious', schedule='0 3 * * *', period=dt.timedelta(days=1), daily=30, monthly=12)
#: Large and slow-changing; weekly is enough and cheaper to store. The rule
#: gives its threshold as ten and a half days (`252h`): a missed Sunday run is
#: reported on the Wednesday after, not on the Tuesday a hand-picked nine days
#: would have.
BULKY = RetentionClass(name='bulky', schedule='0 4 * * 0', period=dt.timedelta(weeks=1), weekly=4)

RETENTION_CLASSES = (STANDARD, PRECIOUS, BULKY)


#: One bucket layout, so the backup inventory is derivable from the program.
def volsync_repo_path(namespace: str, pvc: str, land_generation: int = 0) -> str:
    """The restic repository of a claim's base name, in one land generation.

    A land retried after a revert takes the next land generation, and so a
    repository of its own: restic opens a repository only under the password
    that initialized it, the retried land's password is a new one, and no
    writer key can clear the path (storage.md §4). Generation 0 is the bare
    base name; any other is joined to it by `_`, which no Kubernetes name
    holds, so no base name can spell another's later generation. The bucket
    remembers every path written, so a change to this layout strands each
    repository already at the path it gave.
    """
    path = f'volsync/{namespace}/{pvc}'
    return path if land_generation == 0 else f'{path}_land{land_generation}'


def barman_repo_path(namespace: str, cluster: str) -> str:
    return f'cnpg/{namespace}/{cluster}'


def metrics_repo_path(namespace: str, store: str) -> str:
    return f'vm/{namespace}/{store}'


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
#: outside this program.
BUCKET_BACKUP = 'aetf-kluster-backup'

#: How long the backup bucket keeps a prior version before its lifecycle rule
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
    begin with, so one namespace's keys never share a prefix (storage.md §4).
    """

    VOLSYNC = 'volsync'
    """The restic repositories of the namespace's claims under a retention
    class, at `volsync_repo_path`."""
    BARMAN = 'cnpg'
    """The archives of the namespace's databases, at `barman_repo_path`."""
    VM = 'vm'
    """The `vmbackup` copies of the namespace's VictoriaMetrics stores, one
    per store, at `metrics_repo_path`."""


def writer_scope(namespace: str, family: BackupFamily) -> str:
    """The name of one namespace's writer key of one family on the bucket.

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
