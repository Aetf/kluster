"""Scheduled work: the shape the scheduled-job rule family reads a CronJob by, and the rows of the jobs it is shared for.

**Every CronJob a stack program declares is watched by the scheduled-job
family** (operations.md §4), through a `ScheduledJob`: what the component
declaring the CronJob and the family's rules share, so that it is spelled
once. The component names the CronJob, places it and cuts each run off at the
job's deadline, and the rules derive the family's two alerts from the same
job, both `routine` and both naming the job's playbook. *Stale* is the last
success older than `backup.max_age` of the period. *Failed* is a run scheduled
after the last success, held for the deadline, by which the run has either
succeeded or been cut off.

**Where a job is spelled follows from who reads it.** Where the CronJob and its
rules are declared by two components, the job is a row of `SCHEDULED_JOBS`
here, which both import, and `components.monitoring` declares the rules of
every row. Where one component declares both, the job is that component's,
and it declares the rules beside the CronJob
(`components.monitoring.rules.scheduled_job_rules`).
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType

from kluster.conventions.alert import Citation
from kluster.conventions.backup import max_age
from kluster.conventions.cluster import (
    ETCD_BACKUP_NAMESPACE,
    HISTORY_STORE,
    MONITORING_NAMESPACE,
    RECENT_STORE,
    STATE_UPKEEP_NAMESPACE,
)

#: How long a change of a CronJob's status takes to reach the family's rules:
#: kube-state-metrics publishes it at the next scrape, and vmalert reads it at
#: the next evaluation after that. A deadline leaves it free, so a success at
#: the deadline is read before the stale alert would fire; a test holds the
#: scrape and the evaluation interval the monitoring component declares to it.
REPORT_LAG = dt.timedelta(minutes=1)


@dataclass(frozen=True, kw_only=True)
class ScheduledJob:
    """A CronJob that does the installation's own scheduled work, as the scheduled-job rule family reads it."""

    alert: str
    """The stem of its alerts' names, `<alert>Stale` and `<alert>Failed`.

    Jobs that one playbook answers share it: each alert carries its job's
    namespace and CronJob, which tell the two apart."""
    does: str
    """What the job does, as a Chinese noun phrase that its alerts' titles
    open with, `<does>失败` and `<does>太久没成功`
    (`components.monitoring.rules.failed` and `stale`)."""
    means: str
    """What it means that the job does not succeed, in Chinese: both of its alerts' meaning."""
    namespace: str
    cronjob: str
    """The CronJob's name, which its alerts select it by and name."""
    period: dt.timedelta
    """How often its schedule fires, the period `max_age` is derived from.

    Two spellings of one cadence, as a retention class's are: the component
    writes the cron line, and a test holds the one to the other."""
    deadline: dt.timedelta
    """How long a run may take before it is cut off, which the component
    sets as the Job's `activeDeadlineSeconds`; with `starting_deadline`,
    inside `slack`, and refused otherwise."""
    playbook: Citation
    """Where the response to either alert is written: the section holding an entry that names both (operations.md §5)."""
    starting_deadline: dt.timedelta | None = None
    """How late after its scheduled time a run may still start, which the
    component sets as the CronJob's `startingDeadlineSeconds`; a run the
    controller cannot start by then is skipped. `None` is a CronJob that sets
    none. A run that starts this late succeeds this much later, so the
    starting deadline and `deadline` together fit `slack`."""

    def __post_init__(self) -> None:
        if self.starting_deadline is not None and self.starting_deadline <= dt.timedelta(0):
            raise ValueError(
                f'the CronJob {self.cronjob!r} in {self.namespace!r} would skip every run, starting none '
                f'within {self.starting_deadline} of its time'
            )
        late = self.starting_deadline or dt.timedelta(0)
        if not dt.timedelta(0) < self.deadline <= self.slack - late:
            raise ValueError(
                f'the CronJob {self.cronjob!r} in {self.namespace!r} would cut a run off at {self.deadline} '
                f'after starting up to {late} late, outside the {self.slack} its period of {self.period} leaves: '
                'a run that succeeds that late would already be reported stale'
            )

    @property
    def slack(self) -> dt.timedelta:
        """The longest a run may take, from its scheduled time, under which a run that succeeds is never reported stale.

        The stale alert fires once the last success is `max_age` old. The next
        run is scheduled one period after the one that succeeded was, so at
        the latest one period after that success; it starts by its starting
        deadline after that, succeeds, if it does, by its deadline after the
        start, and its success reaches the rules `REPORT_LAG` later. So the
        slack is `max_age` of the period, less the period and the lag, and the
        starting deadline and the deadline share it. A deadline inside it also
        has the failed alert, held for the deadline, fire before the stale
        one.
        """
        return max_age(self.period) - self.period - REPORT_LAG


#: The metrics stores' backups, one CronJob per store, by the store's name
#: (`components.monitoring.stores`): hourly, each cut off at 25 minutes,
#: inside the slack.
METRICS_BACKUPS: Mapping[str, ScheduledJob] = MappingProxyType(
    {
        store: ScheduledJob(
            alert='MetricsBackup',
            does='监控数据备份',
            means='监控数据的备份停在上次成功时，存储坏了会丢掉那之后的监控数据。',
            namespace=MONITORING_NAMESPACE,
            cronjob=f'vmbackup-{store}',
            period=dt.timedelta(hours=1),
            deadline=dt.timedelta(minutes=25),
            playbook=Citation('docs/operations.md', '6.2'),
        )
        for store in (RECENT_STORE, HISTORY_STORE)
    }
)

#: The pull of OCI's volume and VNIC series into the stores
#: (`components.monitoring.oci_metrics`), hourly and cut off as the backups
#: are.
OCI_METRICS_PULL = ScheduledJob(
    alert='OciMetricsPull',
    does='云盘和网卡数据拉取',
    means='云上机器的磁盘和网络数据缺了这一段，看不出它们有没有被限速。',
    namespace=MONITORING_NAMESPACE,
    cronjob='oci-metrics-pull',
    period=dt.timedelta(hours=1),
    deadline=dt.timedelta(minutes=25),
    playbook=Citation('docs/operations.md', '6.3'),
)

#: The hourly etcd snapshot (`components.backup.etcd`), the period storage.md
#: §5 gives its RPO. A run streams one snapshot and uploads it, so it is cut
#: off well inside the hour, and a run the controller could not start within
#: ten minutes is left to the next hour's.
ETCD_SNAPSHOT = ScheduledJob(
    alert='EtcdSnapshot',
    does='集群数据库快照',
    means='集群数据库的备份停在上次成功时；控制面全坏时会丢掉那之后的集群改动。',
    namespace=ETCD_BACKUP_NAMESPACE,
    cronjob='etcd-snapshot',
    period=dt.timedelta(hours=1),
    deadline=dt.timedelta(minutes=15),
    starting_deadline=dt.timedelta(minutes=10),
    playbook=Citation('docs/operations.md', '7.1'),
)

#: The etcd snapshots' daily restore-verify (`components.backup.etcd`): the
#: newest snapshot restored into a scratch etcd that has to serve it. A run
#: downloads, decrypts and restores one snapshot in about a minute, so it is
#: cut off at 20 minutes; a run the controller could not start within the hour
#: is left to the next day's.
ETCD_RESTORE_VERIFY = ScheduledJob(
    alert='EtcdRestoreVerify',
    does='集群数据库快照恢复演练',
    means='无法确认最新的快照真能恢复。',
    namespace=ETCD_BACKUP_NAMESPACE,
    cronjob='etcd-restore-verify',
    period=dt.timedelta(days=1),
    deadline=dt.timedelta(minutes=20),
    starting_deadline=dt.timedelta(hours=1),
    playbook=Citation('docs/operations.md', '7.2'),
)

#: The state table's daily upkeep (`components.state_upkeep`): the census,
#: the prune of the rows the retention rule expires and the ceiling, as the
#: role `upkeep` (physical/state-backend.md §2). A run is a handful of
#: statements, each cut off at `table.LISTING_TIMEOUT`, so it is cut off at a
#: quarter of an hour; a run the controller could not start within the hour
#: is left to the next day's.
STATE_UPKEEP = ScheduledJob(
    alert='StateUpkeep',
    does='部署状态库每日维护',
    means='部署状态库的旧记录没清理，会一直涨到上限。',
    namespace=STATE_UPKEEP_NAMESPACE,
    cronjob='state-upkeep',
    period=dt.timedelta(days=1),
    deadline=dt.timedelta(minutes=15),
    starting_deadline=dt.timedelta(hours=1),
    playbook=Citation('docs/physical/state-backend.md', '7.6'),
)

#: The state backend's checks from the cluster
#: (`components.monitoring.state_backend`): the age of its newest dump, the
#: server certificate it serves, and the box its address is assigned to
#: against the one the checkpoint on the forge's `main` records. Hourly, each
#: a CronJob of its own, so a finding of one never hides a later finding of
#: another behind an alert already firing; a run retries a dropped connection
#: twice and is cut off at a quarter of an hour. Each names
#: physical/state-backend.md §6, which holds an entry for each and routes each
#: finding, which the run's log names, to its own.
STATE_BACKEND_DUMPS = ScheduledJob(
    alert='StateBackendDumps',
    does='部署状态库备份检查',
    means='状态库的最新备份可能太旧，或者检查没能跑完。',
    namespace=MONITORING_NAMESPACE,
    cronjob='state-backend-dumps',
    period=dt.timedelta(hours=1),
    deadline=dt.timedelta(minutes=15),
    playbook=Citation('docs/physical/state-backend.md', '6'),
)
STATE_BACKEND_CERTIFICATE = ScheduledJob(
    alert='StateBackendCertificate',
    does='部署状态库证书检查',
    means='状态库的证书可能有问题或快过期，或者检查没能跑完。',
    namespace=MONITORING_NAMESPACE,
    cronjob='state-backend-certificate',
    period=dt.timedelta(hours=1),
    deadline=dt.timedelta(minutes=15),
    playbook=Citation('docs/physical/state-backend.md', '6'),
)
STATE_BACKEND_CHECKPOINT = ScheduledJob(
    alert='StateBackendCheckpoint',
    does='部署状态库地址检查',
    means='状态库的地址可能指向了记录之外的机器，或者检查没能跑完。',
    namespace=MONITORING_NAMESPACE,
    cronjob='state-backend-checkpoint',
    period=dt.timedelta(hours=1),
    deadline=dt.timedelta(minutes=15),
    playbook=Citation('docs/physical/state-backend.md', '6'),
)

#: The nodes' disk check (`components.monitoring.node_disks`): whether any
#: node's kernel log, in the log store, holds a failed read or write of a disk.
#: Hourly and cut off as the state backend's checks are, since it runs as they
#: do: a run retries a dropped connection twice. The alerts name the check, and
#: the run's log the node.
NODE_DISK_CHECK = ScheduledJob(
    alert='NodeDiskCheck',
    does='节点磁盘读写检查',
    means='有节点的内核报告磁盘读写出错，那块盘上的数据可能已经坏了；或者检查没能跑完。',
    namespace=MONITORING_NAMESPACE,
    cronjob='node-disk-check',
    period=dt.timedelta(hours=1),
    deadline=dt.timedelta(minutes=15),
    playbook=Citation('docs/operations.md', '12.5'),
)

#: Every job whose CronJob and rules two components declare, as a row of the
#: family: `components.monitoring.rules` derives the family's alerts from each
#: row, and `tests/test_monitoring.py` holds every CronJob the programs declare
#: to a row or to the family's rules declared for it, and every row and every
#: such rule to a CronJob some program declares.
SCHEDULED_JOBS: Sequence[ScheduledJob] = (
    *METRICS_BACKUPS.values(),
    OCI_METRICS_PULL,
    ETCD_SNAPSHOT,
    ETCD_RESTORE_VERIFY,
    STATE_UPKEEP,
    STATE_BACKEND_DUMPS,
    STATE_BACKEND_CERTIFICATE,
    STATE_BACKEND_CHECKPOINT,
    NODE_DISK_CHECK,
)
