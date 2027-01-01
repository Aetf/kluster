"""vmagent's scrape of the homelab host: the node exporter it reads there, and the series it keeps.

The host is no node of the cluster, so the stack's node exporter does not run
on it. One of its own does, declared by the host's configuration management,
at the host's leg on the cluster VLAN and at no other address
(physical/homelab-host.md §4). It runs the collectors the host's rules read
(`rules.HOST_RULES`) and no other. Its textfile collector serves what the
exporter has no collector for, each from a file that a timer of the host
writes (`Textfile`, `TEXTFILES`): the NVMe commands that timed out and the
global OOM kills, counted over the current boot, so each count starts again at
a reboot; and when the newest snapshot of a dataset that is to have them was
taken.

**The scrape keeps the series the rules read, and nothing else** (`KEPT`), a
state series in the states they read alone, since the exporter serves one
series per unit and state. A store holds nothing of the host that no rule
reads.

**It is read from the home site alone**: no cloud node has a route to the
leg, which is why vmagent is held there
(`components.monitoring.VMAGENT_CONSTRAINTS`).
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from dataclasses import dataclass

from kluster import conventions

__all__ = (
    'BTRFS_INFO',
    'BTRFS_SIZE',
    'BTRFS_UNUSED',
    'JOB',
    'KEPT',
    'KERNEL_LOG',
    'MEMORY_STALLED',
    'NEWEST_SNAPSHOT',
    'NVME_INFO',
    'NVME_TIMEOUTS',
    'OOM_KILLS',
    'POOL_STATE',
    'SNAPSHOT_AGE',
    'SNAPSHOT_PERIOD',
    'TEXTFILES',
    'TEXTFILE_TIME',
    'UNIT_STATE',
    'Textfile',
    'scrape_spec',
)

#: The job the host's series carry.
JOB = 'homelab-host'

#: A btrfs filesystem's label, by `uuid`, and each of its devices' size and
#: unallocated space, which carry the `uuid` alone.
BTRFS_INFO = 'node_btrfs_info'
BTRFS_SIZE = 'node_btrfs_device_size_bytes'
BTRFS_UNUSED = 'node_btrfs_device_unused_bytes'

#: An imported ZFS pool's state, one series per state, 1 for the one it is
#: in. A pool that is not imported has none.
POOL_STATE = 'node_zfs_zpool_state'

#: The time every task that was not idle stood waiting for memory.
MEMORY_STALLED = 'node_pressure_memory_stalled_seconds_total'

#: A unit of the system manager, one series per state, 1 for the one it is in.
UNIT_STATE = 'node_systemd_unit_state'

#: An NVMe controller's model and serial, by its `device`.
NVME_INFO = 'node_nvme_info'

#: The kernel-log counter's counts, over the current boot: the commands each
#: NVMe controller timed out on, by its `device`, and the OOM kills of the
#: whole host, which a memory cgroup's own is not.
NVME_TIMEOUTS = 'kernel_log_nvme_command_timeouts_total'
OOM_KILLS = 'kernel_log_global_oom_kills_total'

#: When the newest snapshot of a ZFS dataset was taken, by its `dataset`, and 0
#: where it has none. It is of the snapshots the host takes on a clock alone: one
#: taken by hand moves it nowhere.
NEWEST_SNAPSHOT = 'homelab_zfs_newest_snapshot_timestamp_seconds'

#: How often the host takes one.
SNAPSHOT_PERIOD = dt.timedelta(days=1)

#: When a file the textfile collector serves was last written, by its `file`.
#: The exporter serves it of a file it could read, so a file that is missing
#: or unreadable has none.
TEXTFILE_TIME = 'node_textfile_mtime_seconds'


@dataclass(frozen=True, kw_only=True)
class Textfile:
    """A file the textfile collector serves, which a timer of the host writes."""

    writer: str
    """The timer's name and its service's, without what systemd puts after the dot."""
    path: str
    """The file, as the exporter names it."""
    period: dt.timedelta
    """How often the timer has it written."""


#: The kernel-log counter's, which holds `NVME_TIMEOUTS` and `OOM_KILLS`.
KERNEL_LOG = Textfile(
    writer='kernel-log-counter', path='/run/kernel-log-counter/kernel-log.prom', period=dt.timedelta(minutes=1)
)

#: The one that holds `NEWEST_SNAPSHOT`.
SNAPSHOT_AGE = Textfile(
    writer='zfs-snapshot-age', path='/run/zfs-snapshot-age/snapshots.prom', period=dt.timedelta(minutes=15)
)

#: Every such file a rule reads a series of.
TEXTFILES = (KERNEL_LOG, SNAPSHOT_AGE)

#: The series the scrape keeps: each metric, and the states it keeps of one
#: that serves a series per state, `None` where the metric has no `state` the
#: rules read.
KEPT: Mapping[str, tuple[str, ...] | None] = {
    BTRFS_INFO: None,
    BTRFS_SIZE: None,
    BTRFS_UNUSED: None,
    POOL_STATE: ('online', 'degraded'),
    MEMORY_STALLED: None,
    UNIT_STATE: ('failed',),
    NVME_INFO: None,
    NVME_TIMEOUTS: None,
    OOM_KILLS: None,
    NEWEST_SNAPSHOT: None,
    TEXTFILE_TIME: None,
}


def scrape_spec() -> dict[str, object]:
    """The static scrape of the host's exporter at its leg, over plain HTTP, its job stated and its series held to `KEPT`.

    The `keep` matches a series' name and its `state` in full, joined by the
    default separator, so a metric kept in every state takes any `state`, its
    absence, read as empty, included.
    """
    return {
        'jobName': JOB,
        'targetEndpoints': [
            {
                'targets': [f'{conventions.HOMELAB_HOST_LEG_IPV4}:{conventions.HOMELAB_HOST_EXPORTER_PORT}'],
                'path': '/metrics',
                'scheme': 'http',
                'metricRelabelConfigs': [
                    {
                        'action': 'keep',
                        'sourceLabels': ['__name__', 'state'],
                        'regex': '|'.join(
                            f'{metric};{".*" if states is None else f"({'|'.join(states)})"}'
                            for metric, states in KEPT.items()
                        ),
                    }
                ],
            }
        ],
    }
