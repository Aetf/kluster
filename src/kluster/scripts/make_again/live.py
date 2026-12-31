"""What the cluster holds, as one reading of it, and what a run asks of it.

`Kubectl` is the cluster through the pinned client under the cluster's
administrator's kubeconfig. Its one reading takes every kind of
`objects.KINDS` at once, so what a decision compares is of one moment.

**An object stands** where it is there, is not being deleted, and, where a
claim owns it, that claim stands: the garbage collector deletes it soon after
its claim, and until then it is of the making before.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import NamedTuple, Protocol, cast

from kluster.lib import Refused

from .objects import BACKUP, CLAIM, KINDS, POD, SOURCE, WORKLOADS, Object, Ref, at, items, owners
from .verdict import Position, lsn

#: The label CloudNativePG puts on the claims and the pods of a database.
DATABASE_LABEL = 'cnpg.io/cluster'

#: What CloudNativePG says (`PhaseUnrecoverable`, api/v1/cluster_types.go) of a
#: database none of whose claims is left; of one whose recovery has failed and
#: is tried again, until a try succeeds; and of one whose instance keeps
#: ending, while the kubelet holds its next start back. The claims of the last
#: two stand.
UNRECOVERABLE = 'Cluster is unrecoverable and needs manual intervention'

#: Where the data directory is in a database's pod (`PgData`,
#: pkg/specs/pods.go).
PGDATA = '/var/lib/postgresql/data/pgdata'

#: How many of a container's last lines are read for why it ended: after
#: PostgreSQL's own reason, a recovery that fails writes some twenty more.
LOG_TAIL = 30

#: What one `kubectl` call is given: a read across the internet of every
#: object of the kinds above ends well inside it, and a server that does not
#: answer ends the run, which a run again goes on from.
KUBECTL_TIMEOUT = 120


class ContainerLog(NamedTuple):
    """One log of a container."""

    container: str
    previous: bool
    """Whether it is of the run that ended last, the container running again."""


@dataclass(frozen=True)
class Live:
    """Every object of `objects.KINDS` the cluster held at one moment."""

    objects: Mapping[Ref, Object]

    def of(self, kind: str, namespace: str) -> Iterable[tuple[Ref, Object]]:
        """Every object of `kind` in `namespace`."""
        return ((ref, it) for ref, it in self.objects.items() if ref.kind == kind and ref.namespace == namespace)

    def get(self, ref: Ref, *path: str) -> object:
        """What the object `ref` holds under `path`, or None where either is not there."""
        return at(self.objects.get(ref), *path)

    def stands(self, ref: Ref) -> bool:
        """Whether `ref` is there to stay."""
        held = self.objects.get(ref)
        if held is None or at(held, 'metadata', 'deletionTimestamp') is not None:
            return False
        claims = {at(it, 'metadata', 'uid') for _, it in self.of(CLAIM, ref.namespace)}
        return all(uid in claims for uid, kind in owners(held).items() if kind == CLAIM)

    def claims_of(self, database: Ref) -> tuple[Ref, ...]:
        """The claims of the database `database`, those being deleted included."""
        return tuple(
            ref
            for ref, it in self.of(CLAIM, database.namespace)
            if at(it, 'metadata', 'labels', DATABASE_LABEL) == database.name
        )

    def gone(self, database: Ref) -> bool:
        """Whether `database` is to be made again: it does not stand, or it stands with no claim left to run from; refused where it answers and its claim is not found.

        One just made has no claim either, so the operator's own word, or a
        claim of it being deleted, is what tells the two apart.
        """
        if not self.stands(database):
            return True
        claims = self.claims_of(database)
        if not claims and self.ready(database):
            raise Refused(
                f'{database} answers, and no claim carries the label {DATABASE_LABEL} for it, so none is read'
            )
        if any(self.stands(it) for it in claims):
            return False
        return bool(claims) or self.get(database, 'status', 'phase') == UNRECOVERABLE

    def ready(self, database: Ref) -> bool:
        """Whether `database` answers."""
        conditions = items(self.objects.get(database), 'status', 'conditions')
        return any(at(it, 'type') == 'Ready' and at(it, 'status') == 'True' for it in conditions)

    def failing(self, database: Ref) -> Ref | None:
        """The pod of `database`, where CloudNativePG says that it does not come up; None where it says nothing of the kind, or no pod is there."""
        if self.get(database, 'status', 'phase') != UNRECOVERABLE:
            return None
        uid = str(self.get(database, 'metadata', 'uid'))
        return next((ref for ref, it in self.of(POD, database.namespace) if uid in owners(it)), None)

    def why(self, pod: Ref) -> tuple[ContainerLog, ...]:
        """The logs that say why `pod` does not come up, in the order its containers start in.

        One for each container that has started and not succeeded. A container
        that ended and runs again has nothing to say of that yet, so there it
        is the log of the run that ended.
        """
        logs: list[ContainerLog] = []
        for kind in ('initContainerStatuses', 'containerStatuses'):
            for it in items(self.objects.get(pod), 'status', kind):
                ended = at(it, 'lastState', 'terminated') is not None
                if at(it, 'state', 'terminated', 'exitCode') == 0 or (
                    at(it, 'state', 'waiting') is not None and not ended
                ):
                    continue
                again = ended and at(it, 'state', 'running') is not None and at(it, 'ready') is not True
                logs.append(ContainerLog(str(at(it, 'name')), again))
        return tuple(logs)

    def count(self, workload: Ref) -> int:
        """The count `workload` is held at; zero where it is not there."""
        if workload not in self.objects:
            return 0
        replicas = self.get(workload, 'spec', 'replicas')
        return replicas if isinstance(replicas, int) else 1

    def workloads(self, namespace: str) -> tuple[Ref, ...]:
        return tuple(ref for kind in WORKLOADS for ref, _ in self.of(kind, namespace))

    def pods(self, namespace: str) -> Iterable[tuple[Ref, Object]]:
        """Every pod of `namespace` that has not ended."""
        return (
            (r, it) for r, it in self.of(POD, namespace) if at(it, 'status', 'phase') not in ('Succeeded', 'Failed')
        )

    def pods_of(self, workload: Ref) -> tuple[Ref, ...]:
        """The pods `workload` selects that have not ended."""
        wanted = self.get(workload, 'spec', 'selector', 'matchLabels')
        if not isinstance(wanted, Mapping):
            return ()
        return tuple(
            ref
            for ref, it in self.pods(workload.namespace)
            if all(at(it, 'metadata', 'labels', k) == v for k, v in cast('Mapping[str, object]', wanted).items())
        )

    def made(self, ref: Ref) -> datetime:
        """When `ref` was made; refused where the cluster does not say."""
        moment = self.get(ref, 'metadata', 'creationTimestamp')
        if not isinstance(moment, str):
            raise Refused(f'the cluster does not say when {ref} was made')
        return datetime.fromisoformat(moment)

    def uid(self, ref: Ref) -> str:
        """The uid of `ref`; refused where the cluster does not say."""
        found = self.get(ref, 'metadata', 'uid')
        if not isinstance(found, str) or not found:
            raise Refused(f'the cluster names no uid of {ref}')
        return found

    def last_run(self, claim: Ref) -> datetime | None:
        """When the source of `claim` last ran, a run that found nothing to copy included, or None where it records none."""
        moment = self.get(Ref(claim.namespace, SOURCE, claim.name), 'status', 'lastSyncTime')
        return datetime.fromisoformat(moment) if isinstance(moment, str) else None

    def last_log(self, claim: Ref) -> str:
        """What VolSync keeps of the log of the last run of the source of `claim`, empty where it keeps none."""
        return str(
            self.get(Ref(claim.namespace, SOURCE, claim.name), 'status', 'latestMoverStatus', 'logs') or ''
        ).strip()


def mounts(pod: object, claim: Ref) -> bool:
    """Whether `pod`, a pod or a workload's template of one, mounts `claim`."""
    return any(at(it, 'persistentVolumeClaim', 'claimName') == claim.name for it in items(pod, 'spec', 'volumes'))


class Cluster(Protocol):
    """What a run asks of the cluster."""

    def read(self) -> Live: ...

    def scale(self, workload: Ref, count: int) -> None: ...

    def delete(self, ref: Ref) -> None:
        """Ask for `ref` to be deleted once everything it owns is; returns at once."""
        ...

    def back_up(self, database: Ref, name: str) -> None:
        """Ask for a base backup of `database`, as its schedule takes one."""
        ...

    def position(self, database: Ref, pod: str) -> Position: ...

    def history(self, database: Ref, pod: str, timeline: str) -> str:
        """The history file the timeline began with."""
        ...

    def log(self, pod: Ref, of: Sequence[ContainerLog]) -> str:
        """The last lines of each log in `of`, a log of a container of `pod`."""
        ...


@dataclass(frozen=True)
class Kubectl:
    """The cluster under the kubeconfig at `kubeconfig`."""

    kubeconfig: Path

    def _run(self, *arguments: str, what: str, stdin: str | None = None) -> str:
        argv = ['kubectl', '--kubeconfig', str(self.kubeconfig), *arguments]
        try:
            done = subprocess.run(
                argv, input=stdin, capture_output=True, text=True, timeout=KUBECTL_TIMEOUT, check=False
            )
        except FileNotFoundError as exc:
            raise Refused('kubectl is not on PATH: mise.toml pins it, so run this under `mise x`') from exc
        except subprocess.TimeoutExpired as exc:
            raise Refused(f'{what}: kubectl did not answer within {KUBECTL_TIMEOUT} seconds') from exc
        if done.returncode != 0:
            said = [line for line in done.stderr.splitlines() if line.strip()]
            raise Refused(f'{what}: kubectl exited {done.returncode}: {said[-1] if said else "no output"}')
        return done.stdout

    def read(self) -> Live:
        printed = self._run('get', ','.join(KINDS.values()), '-A', '-o', 'json', what='the reading of the cluster')
        held: dict[Ref, Object] = {}
        for it in items(json.loads(printed), 'items'):
            ref = Ref(str(at(it, 'metadata', 'namespace')), str(at(it, 'kind')), str(at(it, 'metadata', 'name')))
            held[ref] = cast('Object', it)
        return Live(held)

    def scale(self, workload: Ref, count: int) -> None:
        _ = self._run(
            'scale', '-n', workload.namespace, f'{KINDS[workload.kind]}/{workload.name}', f'--replicas={count}',
            what=f'scaling {workload} to {count}',
        )  # fmt: skip

    def delete(self, ref: Ref) -> None:
        _ = self._run(
            'delete', '-n', ref.namespace, KINDS[ref.kind], ref.name,
            '--cascade=foreground', '--wait=false', '--ignore-not-found',
            what=f'deleting {ref}',
        )  # fmt: skip

    def back_up(self, database: Ref, name: str) -> None:
        what = f'the base backup {name} of {database}'
        schedule: object = json.loads(
            self._run(
                'get', '-n', database.namespace, 'scheduledbackups.postgresql.cnpg.io', database.name, '-o', 'json',
                what=what,
            )
        )  # fmt: skip
        backup = {
            'apiVersion': at(schedule, 'apiVersion'),
            'kind': BACKUP,
            'metadata': {'name': name, 'namespace': database.namespace},
            'spec': {it: at(schedule, 'spec', it) for it in ('cluster', 'method', 'pluginConfiguration')},
        }
        _ = self._run('create', '-f', '-', what=what, stdin=json.dumps(backup))

    def _in_pod(self, database: Ref, pod: str, *command: str, what: str) -> str:
        return self._run('exec', '-n', database.namespace, pod, '-c', 'postgres', '--', *command, what=what)

    def position(self, database: Ref, pod: str) -> Position:
        query = 'select substr(pg_walfile_name(at), 1, 8), at from pg_current_wal_lsn() at'
        what = f'the position of {database}'
        printed = self._in_pod(database, pod, 'psql', '-d', 'postgres', '-AtXqc', query, what=what)
        timeline, _, written = printed.strip().partition('|')
        return Position(timeline, lsn(written))

    def history(self, database: Ref, pod: str, timeline: str) -> str:
        path = f'{PGDATA}/pg_wal/{timeline}.history'
        return self._in_pod(database, pod, 'cat', path, what=f'the history of timeline {timeline} of {database}')

    def log(self, pod: Ref, of: Sequence[ContainerLog]) -> str:
        return '\n'.join(
            f'[{container}]\n'
            + self._run(
                'logs', '-n', pod.namespace, f'pod/{pod.name}', '-c', container, *(['--previous'] if previous else []),
                f'--tail={LOG_TAIL}', what=f'the log of {container} in {pod}',
            )
            for container, previous in of
        )  # fmt: skip
