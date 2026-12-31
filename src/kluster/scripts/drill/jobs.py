"""The first run of each job of `conventions.schedule.SCHEDULED_JOBS` on the rebuilt cluster (docs/operations.md §3.5).

A rebuilt cluster holds no run of before the loss, so a run that completed is
one of its own, made with what the rebuild gave it.

**How a job's first run is had follows from how often its schedule fires.**
One that fires every `SOON` or oftener is waited for. Of the others, the drill
starts those of `STARTED`, and every other one is the operator's to read: a
job that joins the census is started by nobody until it is known here to write
nothing outside the cluster.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Callable, Mapping, Sequence

import kluster.conventions.schedule as schedule
from kluster import conventions
from kluster.conventions.schedule import ScheduledJob
from kluster.scripts.drill.record import Verdict
from kluster.scripts.drill.stores import Kubectl, Pause
from kluster.scripts.make_again.live import Live
from kluster.scripts.make_again.objects import JOB, Ref, at, items

#: The longest period of a job whose own schedule is waited for.
SOON = dt.timedelta(hours=1)
#: The jobs of a longer period that the drill starts: each reads, and writes
#: nothing outside the cluster.
STARTED = (schedule.ETCD_RESTORE_VERIFY,)

#: The pause between two readings of the cluster while a run is waited for.
PAUSE = dt.timedelta(minutes=1)

#: The object `talos-backup` names in its log as it uploads a snapshot
#: (`PushSnapshot`, pkg/s3/s3.go at v0.1.0).
UPLOADED = re.compile(
    rf'with key (?P<object>{re.escape(f"{conventions.ETCD_SNAPSHOT_PREFIX}/{conventions.CLUSTER_NAME}-")}\S+)'
)


def soon(job: ScheduledJob) -> bool:
    """Whether the schedule of `job` is waited for."""
    return job.period <= SOON


def scheduled_within(job: ScheduledJob) -> dt.timedelta:
    """How long from any moment the next run of `job` that its schedule makes may take to end."""
    return job.period + (job.starting_deadline or dt.timedelta(0)) + job.deadline


def _runs(held: Live, job: ScheduledJob, ended: str) -> list[Ref]:
    """The runs of `job` that ended so: `Complete` or `Failed`."""
    return sorted(
        ref
        for ref, it in held.of(JOB, job.namespace)
        if any(at(owner, 'name') == job.cronjob for owner in items(it, 'metadata', 'ownerReferences'))
        and any(
            at(each, 'type') == ended and at(each, 'status') == 'True' for each in items(it, 'status', 'conditions')
        )
    )


def completed(held: Live, job: ScheduledJob) -> Ref | None:
    """A run of `job` that is `Complete`, or None where there is none."""
    return next(iter(_runs(held, job, 'Complete')), None)


def _missing(held: Live, job: ScheduledJob) -> str:
    """What `job` has in place of a complete run."""
    if failed := _runs(held, job, 'Failed'):
        return f'{job.cronjob}: {", ".join(it.name for it in failed)} failed ({job.playbook})'
    return f'{job.cronjob}: no run has ended'


def wait(
    cluster: Kubectl,
    waited: Sequence[ScheduledJob],
    within: dt.timedelta,
    *,
    usual: str,
    say: Callable[[str], None],
    pause: Pause,
) -> Mapping[ScheduledJob, Ref] | Verdict:
    """A complete run of each of `waited`, waited for `within` at most; the verdict where one has none by then.

    A run that failed ends no wait, since the next one may complete: it is
    named as it is found, and is what fails the reading once the time is over.
    `usual` says how long the wait mostly is.
    """
    say(f'waiting for a complete run of {", ".join(job.cronjob for job in waited)}, {within} at most: {usual}')
    turns = within // PAUSE
    named: list[str] = []
    while True:
        held = cluster.read()
        complete = {job: run for job in waited if (run := completed(held, job)) is not None}
        lacking = [job for job in waited if job not in complete]
        if not lacking:
            say(f'complete: {", ".join(run.name for run in complete.values())}')
            return complete
        if (missing := [_missing(held, job) for job in lacking]) != named:
            say(f'still waited for: {"; ".join(missing)}')
            named = missing
        if not turns:
            return Verdict.FAIL if any(_runs(held, job, 'Failed') for job in lacking) else Verdict.NO_READING
        turns -= 1
        pause(PAUSE.total_seconds())
