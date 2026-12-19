"""The deploy chain on the forge, as `gh` reports it: which run a dispatch created, and how that run ended.

**A dispatched run is named without a clock**, and without reading what
`gh workflow run` prints, which is a release's to decide: a time filter would
compare the forge's clock with the workstation's. So the drill lists the
dispatched runs of `deploy.yml` before the dispatch, and the run it created is
the one listed afterwards that was not listed before (`created`). Run ids
only grow, so a run that was listed before is never mistaken for the new one.

**A failed `up-apps` is read for what it waited for** (`held`). The apply
gives a workload ten minutes, and a claim that restores itself may take longer
(cluster/storage.md §3.1), so a chain over an empty cluster can end there with
nothing wrong. What the apply records tells that end from every other one: the
stack's state keeps, for each object that was created and did not come up, the
provider's reasons, which name the claims still unbound as its wait ran out.
An object the API refused leaves nothing in the state, so the failures the
state explains are held to the number the job's own summary counts. An object
this apply never came to keeps the reasons of an earlier one, and its last
write, which the state dates, is before the job's start.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast

from kluster.conventions import forge

REPOSITORY = f'{forge.ACCOUNT.login}/{forge.DEPLOYMENT.name}'
#: The deploy chain's workflow, `.github/workflows/deploy.yml`.
WORKFLOW = 'deploy.yml'
#: The jobs of the chain that apply the two stacks a rebuild brings back.
K8S_BASE_JOB, APPS_JOB = 'up-k8s-base', 'up-apps'
APPLYING_JOBS = (K8S_BASE_JOB, APPS_JOB)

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
    """Each applying job a viewed run did not converge, with how it ended; empty where the run converged both.

    A run of more than one attempt converged neither: its jobs' conclusions
    are its last attempt's, and the stacks are to converge in one.
    """
    if (attempt := int(view.get('attempt', 1))) != 1:
        return dict.fromkeys(APPLYING_JOBS, f'attempt {attempt}')
    jobs = {
        str(job.get('name')): str(job.get('conclusion')) for job in cast('list[dict[str, Any]]', view.get('jobs') or [])
    }
    return {name: jobs.get(name, 'absent') for name in APPLYING_JOBS if jobs.get(name) != 'success'}


def started(view: Mapping[str, Any], job: str) -> dt.datetime:
    """When `job` of a viewed run started."""
    (at,) = [each['startedAt'] for each in cast('list[dict[str, Any]]', view['jobs']) if each['name'] == job]
    return dt.datetime.fromisoformat(str(at))


class AnotherCause(ValueError):
    """An `up-apps` failed on something else than a claim that had not bound."""


@dataclass(frozen=True)
class Claim:
    namespace: str
    name: str

    def __str__(self) -> str:
        return f'{self.namespace}/{self.name}'


#: The count `pulumi`'s summary gives of the resources its update failed on.
_ERRORED = re.compile(r'(\d+) errored')
#: The provider's reason for a Deployment whose claims were not all bound as
#: its wait ran out, the claims' names between the quotes.
_UNBOUND = re.compile(r'Failed to bind PersistentVolumeClaim\(s\): "([^"]+)"')


def held(log: str, resources: Sequence[Mapping[str, Any]], *, since: dt.datetime) -> list[Claim]:
    """The claims a failed `up-apps` waited for: from the job's log, its start, and `apps`'s resources in the state after it.

    Raises `AnotherCause`, saying which, where the job failed on anything
    but objects that each waited for such a claim.
    """
    counted = _ERRORED.findall(log)
    if not counted:
        raise AnotherCause('its log counts no failed resource, so no workload is what it failed on')
    waiting: list[Claim] = []
    failed = [
        resource
        for resource in resources
        if resource.get('initErrors') and dt.datetime.fromisoformat(str(resource['modified'])) >= since
    ]
    for resource in failed:
        # The provider's id of a namespaced object is `<namespace>/<name>`.
        namespace = str(resource.get('id')).partition('/')[0]
        unbound = _UNBOUND.search('\n'.join(map(str, cast('list[object]', resource['initErrors']))))
        if unbound is None:
            raise AnotherCause(f'{resource.get("type")} {resource.get("id")} did not come up, and waited for no claim')
        waiting += [Claim(namespace, name) for name in unbound.group(1).split(',')]
    if int(counted[-1]) != len(failed):
        raise AnotherCause(
            f'it failed on {counted[-1]} resource(s), and the state holds {len(failed)} that did not come up'
        )
    return waiting
