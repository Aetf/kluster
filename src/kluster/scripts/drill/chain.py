"""The deploy chain on the forge, as `gh` reports it: which run a dispatch created, and how that run ended.

**A dispatched run is named without a clock**, and without reading what
`gh workflow run` prints, which is a release's to decide: a time filter would
compare the forge's clock with the workstation's. So the drill lists the
dispatched runs of `deploy.yml` before the dispatch, and the run it created is
the one listed afterwards that was not listed before (`created`). Run ids
only grow, so a run that was listed before is never mistaken for the new one.

**A failed `Up apps` is read for what it waited for** (`held`). The apply
gives a workload ten minutes, and a claim that restores itself or a database
that recovers may take longer (cluster/storage.md §3.1, §5), so a chain over an
empty cluster can end there with nothing wrong. What the apply records tells
that end from every other one: the stack's state keeps, for each object that was
created and did not come up, the provider's reasons, which name the claims still
unbound as its wait ran out.

**A database is named by no reason**: the provider says of its application only
that the pods are not ready. So the tie is read where it is declared. The pod
reads its credential from a Secret, CloudNativePG makes that Secret, and the
Secret names the `Cluster` as its owner. The application waited for the database
where the database came to answer after that wait began, or does not answer yet.

**A database explains one run**, until the operator speaks. One whose pod
restarts has come to answer anew each time, so an application that takes its
database down would otherwise have the chain dispatched without end. What an
application also has wrong therefore hides behind its database for one run.

**The Service in front of it fails beside it.** The provider waits for a
Service as long as a pod it selects has an address and is not ready. A pod that
waits for its claim has no address yet, and one that waits for its database has.

An object the API refused leaves nothing in the state, so the failures the
state explains are held to the number the step's own summary counts. An object
this apply never came to keeps the reasons of an earlier one, and its last
write, which the state dates, is before the step's start.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast

from kluster import conventions
from kluster.scripts.make_again.live import Live
from kluster.scripts.make_again.objects import DATABASE, WORKLOADS, Ref, at, items, kind_of

REPOSITORY = f'{conventions.forge.ACCOUNT.login}/{conventions.forge.DEPLOYMENT.name}'
#: The deploy chain's workflow, `.github/workflows/deploy.yml`.
WORKFLOW = 'deploy.yml'
#: The job of the chain that applies the two stacks a rebuild brings back, and
#: its step for each, in their order.
CLUSTER_JOB = 'up-cluster'
K8S_BASE_STEP, APPS_STEP = 'Up k8s-base', 'Up apps'
APPLYING_STEPS = (K8S_BASE_STEP, APPS_STEP)

#: The `gh run list` of `deploy.yml`'s dispatched runs on `main`, its limit
#: far more runs than a rebuild dispatches.
LISTING = (
    *('gh', 'run', 'list', '--repo', REPOSITORY, '--workflow', WORKFLOW, '--branch', 'main'),
    *('--event', 'workflow_dispatch', '--limit', '50', '--json', 'databaseId,url'),
)


@dataclass(frozen=True)
class Run:
    id: int
    url: str


def runs(rows: Sequence[object]) -> list[Run]:
    """The runs `LISTING` printed, parsed, oldest first; `KeyError` or `TypeError` where a row is no run."""
    return sorted(
        (
            Run(id=int(row['databaseId']), url=str(row.get('url', '')))
            for row in (cast('dict[str, Any]', each) for each in rows)
        ),
        key=lambda run: run.id,
    )


class Ambiguous(ValueError):
    """More than one run appeared where the dispatch created one."""


def created(before: Collection[int], after: Sequence[Run]) -> Run | None:
    """The dispatched run listed after the dispatch and not before; None where none is listed yet."""
    new = [run for run in after if run.id not in before]
    if len(new) > 1:
        raise Ambiguous(f'{len(new)} dispatched runs appeared: {", ".join(run.url for run in new)}')
    return new[0] if new else None


def unconverged(view: Mapping[str, Any]) -> dict[str, str]:
    """Each applying step a viewed run did not converge, with how it ended; empty where the run converged both.

    A job that ran no step, skipped or taken by no runner, lists none, and
    each of its steps is `absent`. A run of more than one attempt converged
    neither: its steps' conclusions are its last attempt's, and the stacks are
    to converge in one.
    """
    if (attempt := int(view.get('attempt', 1))) != 1:
        return dict.fromkeys(APPLYING_STEPS, f'attempt {attempt}')
    ended = {str(step.get('name')): str(step.get('conclusion')) for step in _steps(view)}
    return {name: ended.get(name, 'absent') for name in APPLYING_STEPS if ended.get(name) != 'success'}


def started(view: Mapping[str, Any], step: str) -> dt.datetime:
    """When the applying step `step` of a viewed run started."""
    (at,) = [each['startedAt'] for each in _steps(view) if each['name'] == step]
    return dt.datetime.fromisoformat(str(at))


def job_id(view: Mapping[str, Any]) -> str:
    """The id of `CLUSTER_JOB` in a viewed run, by which its log is read apart from that of another job that failed."""
    (job,) = _cluster_job(view)
    return str(job['databaseId'])


def _steps(view: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [step for job in _cluster_job(view) for step in cast('list[dict[str, Any]]', job.get('steps') or [])]


def _cluster_job(view: Mapping[str, Any]) -> list[dict[str, Any]]:
    """`CLUSTER_JOB` in a viewed run, or nothing where the run has none."""
    return [job for job in cast('list[dict[str, Any]]', view.get('jobs') or []) if job.get('name') == CLUSTER_JOB]


#: The uids of what owns each Secret, by the Secret's namespace and name.
type Owners = Mapping[tuple[str, str], Collection[str]]


class AnotherCause(ValueError):
    """An `Up apps` failed on something else than a claim that had not bound or a database that had not recovered."""


@dataclass(frozen=True)
class Claim:
    namespace: str
    name: str

    def __str__(self) -> str:
        return f'{self.namespace}/{self.name}'


@dataclass(frozen=True)
class Held:
    """What a failed `Up apps` waited for."""

    claims: tuple[Claim, ...]
    databases: tuple[Ref, ...]
    """Each that explains an object or does not answer yet: a further run is dispatched for it, and it explains no other."""
    coming: tuple[Ref, ...]
    """Those of `databases` that do not answer yet, their recovery not given up."""


#: The count `pulumi`'s summary gives of the resources its update failed on.
_ERRORED = re.compile(r'(\d+) errored')
#: The provider's reason for a Deployment whose claims were not all bound as
#: its wait ran out, the claims' names between the quotes.
_UNBOUND = re.compile(r'Failed to bind PersistentVolumeClaim\(s\): "([^"]+)"')
#: How long the provider waits for a workload, and for a Service's pods, where
#: the program sets no time of its own, as `apps` does not:
#: `DefaultDeploymentTimeoutMins` and `DefaultServiceTimeoutMins` of
#: pulumi-kubernetes' `provider/pkg/await`, at v4.34.2.
WAIT = dt.timedelta(minutes=10)
_SERVICE = 'kubernetes:core/v1:Service'
#: What a pod's container says while an init container ahead of it runs.
_BEHIND_INIT = 'PodInitializing'


def held(
    log: str,
    resources: Sequence[Mapping[str, Any]],
    live: Live,
    owners: Owners,
    *,
    since: dt.datetime,
    spent: Collection[Ref],
) -> Held:
    """What a failed `Up apps` waited for: from the log of its job's failed steps, its start, `apps`'s resources in the state after it, the cluster, and what owns each Secret.

    `spent` are the databases a run was already dispatched for, which explain
    nothing more. Raises `AnotherCause`, saying which, where the step failed on
    anything but objects that each waited for an unbound claim or for a
    database not among them, or where the recovery of a database one of them
    reads gave up.
    """
    counted = _ERRORED.findall(log)
    if not counted:
        raise AnotherCause('its log counts no failed resource, so no workload is what it failed on')
    claims: list[Claim] = []
    found: list[Ref] = []
    failed = [
        resource
        for resource in resources
        if resource.get('initErrors') and dt.datetime.fromisoformat(str(resource['modified'])) >= since
    ]
    for resource in failed:
        what = f'{resource.get("type")} {resource.get("id")} did not come up'
        # The provider's id of a namespaced object is `<namespace>/<name>`.
        namespace = str(resource.get('id')).partition('/')[0]
        unbound = _UNBOUND.search('\n'.join(map(str, cast('list[object]', resource['initErrors']))))
        workloads = _workloads(resource, live)
        databases = [it for workload in workloads for it in _databases(workload, live, owners)]
        if gave_up := [it for it in databases if not live.ready(it) and live.gave_up(it)]:
            raise AnotherCause(f'{what}, and the recovery of {gave_up[0]}, which it reads, gave up')
        if unbound is not None:
            claims += [Claim(namespace, name) for name in unbound.group(1).split(',')]
        elif not databases:
            raise AnotherCause(f'{what}, waited for no claim, and reads no database')
        elif not all(_runs(it, live) for it in workloads):
            raise AnotherCause(
                f'{what}, and it has no pod, or one of them is not placed or has a container not started'
            )
        else:
            # The engine dates an object it made or updated once the wait for it
            # has ended, by the runner's clock, and the database's condition is
            # dated by the cluster's. One behind the runner's reads a database
            # that came to answer just after the wait began as one that answered
            # throughout, and the operator is asked. One ahead explains a run
            # more, which is the last that database explains.
            began = dt.datetime.fromisoformat(str(resource['modified'])) - WAIT
            late = [it for it in databases if not _answers(it, live, by=began)]
            if not late:
                raise AnotherCause(
                    f'{what}, and {", ".join(map(str, databases))} answered all the while it was waited for'
                )
            new = [it for it in late if it not in spent]
            if not new:
                raise AnotherCause(
                    f'{what}, and the chain was already dispatched once for {", ".join(map(str, late))}, which it reads'
                )
            found += new
        found += [it for it in databases if not live.ready(it)]
    if int(counted[-1]) != len(failed):
        raise AnotherCause(
            f'it failed on {counted[-1]} resource(s), and the state holds {len(failed)} that did not come up'
        )
    named = tuple(dict.fromkeys(found))
    return Held(tuple(claims), named, tuple(it for it in named if not live.ready(it)))


def _workloads(resource: Mapping[str, Any], live: Live) -> tuple[Ref, ...]:
    """The workload `resource` is, or those whose pods it selects where it is a Service; none for any other object."""
    namespace, _, name = str(resource.get('id')).partition('/')
    token = str(resource.get('type'))
    if (kind := kind_of(token)) in WORKLOADS:
        return (Ref(namespace, kind, name),)
    selector = at(resource, 'inputs', 'spec', 'selector') if token == _SERVICE else None
    if not isinstance(selector, Mapping) or not selector:
        return ()
    return tuple(
        workload
        for workload in live.workloads(namespace)
        if all(
            live.get(workload, 'spec', 'template', 'metadata', 'labels', label) == value
            for label, value in cast('Mapping[str, object]', selector).items()
        )
    )


def _databases(workload: Ref, live: Live, owners: Owners) -> list[Ref]:
    """The databases that own a Secret the pods of `workload` read."""
    owning = {
        uid
        for name in _secrets(live.get(workload, 'spec', 'template', 'spec'))
        for uid in owners.get((workload.namespace, name), ())
    }
    return [ref for ref, it in live.of(DATABASE, workload.namespace) if at(it, 'metadata', 'uid') in owning]


def _secrets(pod: object) -> set[str]:
    """The name of every Secret that `pod`, the spec of one, reads: into a variable, or as a volume."""
    if isinstance(pod, list):
        return {name for it in cast('list[object]', pod) for name in _secrets(it)}
    if not isinstance(pod, Mapping):
        return set()
    # A volume's own names it `secretName`, and every other reference `name`.
    return {
        name
        for key, it in cast('Mapping[str, object]', pod).items()
        for name in (
            {str(named) for named in (at(it, 'name'), at(it, 'secretName')) if named is not None}
            if key in ('secretKeyRef', 'secretRef', 'secret')
            else _secrets(it)
        )
    }


def _runs(workload: Ref, live: Live) -> bool:
    """Whether `workload` has pods, and in each every container has run, but for those behind an init container that has."""
    pods = [live.objects[it] for it in live.pods_of(workload)]
    return bool(pods) and all(_started(it) for it in pods)


def _started(pod: object) -> bool:
    containers = [
        *items(pod, 'status', 'initContainerStatuses'),
        *items(pod, 'status', 'containerStatuses'),
    ]
    ran = [
        it
        for it in containers
        if any(
            at(it, *state) is not None
            for state in (('state', 'running'), ('state', 'terminated'), ('lastState', 'terminated'))
        )
    ]
    return bool(ran) and all(it in ran or at(it, 'state', 'waiting', 'reason') == _BEHIND_INIT for it in containers)


def _answers(database: Ref, live: Live, *, by: dt.datetime) -> bool:
    """Whether `database` answers, and has since `by` or earlier."""
    return any(
        at(it, 'type') == 'Ready'
        and at(it, 'status') == 'True'
        and dt.datetime.fromisoformat(str(at(it, 'lastTransitionTime'))) <= by
        for it in items(live.objects[database], 'status', 'conditions')
    )
