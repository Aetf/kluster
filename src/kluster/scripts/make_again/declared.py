"""What the program of `apps` declares that a run may have to make again, read from a preview of it.

The program is what says what should exist, and it says it here through
`pulumi preview --json --show-sames`, so nothing is declared to this package
a second time. A claim is one of `conventions.SC_LOCAL`, and what is made
with it is what names it as its owner. A database is a `Cluster`, and an
application is each Deployment and StatefulSet of a namespace, with its
count.

**The state says only what it holds** (`Resource.recorded`). An apply that
ends part way leaves it short: of what it found gone and had not come to, and
of what it had made and was killed before writing down.

**An object the state holds under another URN is no such thing**, and is
refused. It is a resource renamed with no alias and not deployed yet: made
under its new name here, it would be deleted under the old one by the next
deploy.

**A preview that is read short is refused.** What is missed would be read as
nothing lost. So what is copied is held to what was read: the restic source
of a claim names the claim, and the schedule of a database's base backups
names the database. Each has to be read, and a claim of `local` with the
restore that fills it. What names a claim as its owner has to be of a kind
that is read.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from kluster import conventions
from kluster.lib import Refused, state_only

from .objects import CLAIM, DATABASE, DESTINATION, KINDS, SOURCE, WORKLOADS, Ref, at, items, kind_of

#: What has the base backups of a database taken.
SCHEDULE = 'ScheduledBackup'


@dataclass(frozen=True)
class Resource:
    """One object the program declares, and the URN an apply makes it by."""

    ref: Ref
    urn: str
    recorded: bool
    """Whether the refreshed state holds it: False for one that is gone, and for one that stands and was never written down."""


@dataclass(frozen=True)
class Claim:
    """One claim of `local`, with what is made again with it."""

    resource: Resource
    owned: tuple[Resource, ...]
    """What names the claim as its owner: its restore and that restore's release."""
    point: str | None
    """The copy the declaration names for the restore to start from, where it names one."""
    may_be_empty: str | None = None
    """Why the claim may hold no file, where its source is declared to say so (`conventions.MAY_BE_EMPTY`)."""
    repository: str | None = None
    """The restic repository name its restore and source address, or None for a claim made empty."""

    @property
    def ref(self) -> Ref:
        return self.resource.ref

    @property
    def restore(self) -> Ref | None:
        """The restore that fills the claim, or None for one that is made empty."""
        return next((it.ref for it in self.owned if it.ref.kind == DESTINATION), None)

    @property
    def resources(self) -> tuple[Resource, ...]:
        return (self.resource, *self.owned)


@dataclass(frozen=True)
class Database:
    """One database."""

    resource: Resource
    own_archive: bool
    """Whether it is declared to start from the archive it writes."""
    server_name: str = ''
    """The Barman archive server name its WAL archiver writes under; defaults to its `Cluster` name."""

    def __post_init__(self) -> None:
        if not self.server_name:
            object.__setattr__(self, 'server_name', self.resource.ref.name)

    @property
    def ref(self) -> Ref:
        return self.resource.ref


@dataclass(frozen=True)
class Declared:
    """What a run reads of the program of `apps`."""

    claims: tuple[Claim, ...]
    databases: tuple[Database, ...]
    counts: Mapping[Ref, int]
    """The count of each workload."""


def parse(printed: str) -> Declared:
    """What `printed`, the document of a refreshed `pulumi preview --json --show-sames`, declares; refused where it does not say, is read short, or a count is not read."""
    # A resource has a step for its refresh and then the one the program plans for it. A delete has no state after it.
    read = state_only.read_steps(printed)
    steps = {it.urn: it for it in read}
    found: list[tuple[Resource, object]] = []
    for urn, step in steps.items():
        ref = _ref(step.new)
        if ref is not None:
            found.append((Resource(ref, urn, recorded=bool(step.old)), step.new))

    claims: list[Claim] = []
    databases: list[Database] = []
    counts: dict[Ref, int] = {}
    for resource, it in found:
        ref, inputs = resource.ref, at(it, 'inputs')
        if ref.kind == CLAIM:
            if at(inputs, 'spec', 'storageClassName') == conventions.SC_LOCAL:
                claims.append(_claim(resource, found))
        elif ref.kind == DATABASE:
            databases.append(Database(resource, _own_archive(inputs), _server_name(inputs, fallback=ref.name)))
        elif ref.kind in WORKLOADS:
            counts[ref] = _count(ref, at(inputs, 'spec', 'replicas'))
    _refuse_short(found, claims, databases)
    if not claims and not databases:
        raise Refused('the preview of `apps` declares no claim of `local` and no database')
    held = [(_ref(it.old), it.urn) for it in read]
    for it in (*(made for claim in claims for made in claim.resources), *(it.resource for it in databases)):
        other = next((urn for ref, urn in held if ref == it.ref and urn != it.urn), None)
        if not it.recorded and other is not None:
            raise Refused(
                f'{it.ref} is declared as {it.urn}, and the state holds it as {other}, which the next deploy would '
                'delete it by. Give the resource an alias to that name, merge it, and run this again'
            )
    return Declared(
        tuple(sorted(claims, key=lambda it: it.ref)),
        tuple(sorted(databases, key=lambda it: it.ref)),
        counts,
    )


def _refuse_short(found: list[tuple[Resource, object]], claims: list[Claim], databases: list[Database]) -> None:
    """Refuse a preview that declares copies of what was not read, or of a claim of `local` whose restore was not, or whose source and restore disagree on `spec.restic.repository`.

    What declares the copies is found by the `kind` it is declared with and
    not by its type, so a type that is read wrong cannot hide what names it.
    """
    handed = [(it.ref, at(state, 'inputs')) for it, state in found]
    declared = dict(handed)
    sources = [
        (ref, it)
        for ref, it in handed
        if at(it, 'kind') == SOURCE and at(it, 'spec', 'restic') is not None and not copies_the_nas(ref, declared)
    ]
    backed = {_copied(ref, it) for ref, it in sources}
    archived = {
        ref._replace(kind=DATABASE, name=str(at(it, 'spec', 'cluster', 'name')))
        for ref, it in handed
        if at(it, 'kind') == SCHEDULE
    }
    read = {*(it.ref for it in claims), *(it.ref for it in databases)}
    if unread := sorted((backed | archived) - read):
        raise Refused(f'the preview of `apps` is read short: it declares copies of {unread[0]}, which is not read')
    if bare := sorted(it.ref for it in claims if it.ref in backed and it.restore is None):
        raise Refused(
            f'the preview of `apps` is read short: it declares copies of {bare[0]}, and no {DESTINATION} of it is read'
        )
    by_claim = {it.ref: it for it in claims}
    for ref, it in sources:
        claim = by_claim[_copied(ref, it)]
        source_repo = at(it, 'spec', 'restic', 'repository')
        if not isinstance(source_repo, str) or not source_repo:
            raise Refused(
                f'the preview of `apps` is read short: {ref} declares no `spec.restic.repository` for {claim.ref}'
            )
        if source_repo != claim.repository:
            raise Refused(
                f'{ref} declares repository {source_repo!r} for {claim.ref}, '
                f'and {claim.restore} declares {claim.repository!r}'
            )


def _ref(resource: object) -> Ref | None:
    """The object `resource` declares, or None where it is no namespaced object of Kubernetes."""
    metadata = at(resource, 'inputs', 'metadata')
    namespace, name = at(metadata, 'namespace'), at(metadata, 'name')
    if not isinstance(namespace, str) or not isinstance(name, str):
        return None
    return Ref(namespace, kind_of(str(at(resource, 'type'))), name)


def _claim(resource: Resource, found: list[tuple[Resource, object]]) -> Claim:
    """The claim of `resource`, with what of `found` names it as its owner."""
    owned = [(it, at(state, 'inputs')) for it, state in found if _owns(resource.ref, it.ref, at(state, 'inputs'))]
    if unread := [it.ref for it, _ in owned if it.ref.kind not in KINDS]:
        raise Refused(
            f'the preview of `apps` is read short: {resource.ref} owns {unread[0]}, of a kind that is not read '
            '(objects.KINDS)'
        )
    destination = next(((found_ref, it) for found_ref, it in owned if found_ref.ref.kind == DESTINATION), None)
    restic = at(destination[1], 'spec', 'restic') if destination is not None else None
    repository: str | None = None
    if destination is not None:
        repo = at(restic, 'repository')
        if not isinstance(repo, str) or not repo:
            raise Refused(
                f'the preview of `apps` is read short: {destination[0].ref} declares no `spec.restic.repository` '
                f'for {resource.ref}'
            )
        repository = repo
    moment, previous = at(restic, 'restoreAsOf'), at(restic, 'previous')
    named = [f'the newest copy at or before {moment}'] if moment is not None else []
    if previous:
        named.insert(0, f'the copy {previous} before')
    return Claim(
        resource,
        tuple(it for it, _ in owned),
        ' '.join(named) or None,
        _may_be_empty(resource.ref, found),
        repository,
    )


def _may_be_empty(claim: Ref, found: list[tuple[Resource, object]]) -> str | None:
    """The reason the source of `claim` is annotated with, or None where it carries none."""
    for resource, state in found:
        inputs = at(state, 'inputs')
        if at(inputs, 'kind') == SOURCE and _copied(resource.ref, inputs) == claim:
            reason = at(inputs, 'metadata', 'annotations', conventions.MAY_BE_EMPTY)
            return None if reason is None else str(reason)
    return None


def copies_the_nas(source: Ref, objects: Mapping[Ref, object]) -> bool:
    """Whether the `ReplicationSource` `source` copies a claim on the NAS, by `objects`, which hold both, as they are declared or as they stand.

    What such a claim holds is the NAS's, so the claim is no store of the
    cluster's: nothing makes it again, and a rebuild neither copies nor
    restores it.
    """
    return at(objects.get(_copied(source, objects[source])), 'spec', 'storageClassName') == conventions.SC_NAS


def _copied(source: Ref, inputs: object) -> Ref:
    """The claim that `source`, declared with `inputs`, copies."""
    return source._replace(kind=CLAIM, name=str(at(inputs, 'spec', 'sourcePVC')))


def _owns(claim: Ref, ref: Ref, inputs: object) -> bool:
    """Whether `inputs`, what `ref` is declared with, name `claim` as its owner: by name, since a claim still to be made has no uid."""
    named = [(at(it, 'kind'), at(it, 'name')) for it in items(inputs, 'metadata', 'ownerReferences')]
    return ref.namespace == claim.namespace and (CLAIM, claim.name) in named


def _archiver(cluster: object) -> object:
    """The plugin `cluster` declares as its WAL archiver, or None where it declares none."""
    return next((it for it in items(cluster, 'spec', 'plugins') if at(it, 'isWALArchiver')), None)


def _server_name(cluster: object, *, fallback: str) -> str:
    """The Barman `serverName` `cluster`'s WAL archiver declares, or `fallback` where none is declared."""
    name = at(_archiver(cluster), 'parameters', 'serverName')
    return name if isinstance(name, str) and name else fallback


def _own_archive(cluster: object) -> bool:
    """Whether the recovery `cluster` declares starts from the archive its own WAL goes to."""
    writes = _archiver(cluster)
    source = at(cluster, 'spec', 'bootstrap', 'recovery', 'source')
    reads = next((it for it in items(cluster, 'spec', 'externalClusters') if at(it, 'name') == source), None)
    archive = at(writes, 'parameters')
    return source is not None and archive is not None and at(reads, 'plugin', 'parameters') == archive


def _count(ref: Ref, replicas: object) -> int:
    """The count `replicas` declares, one where it declares none, as Kubernetes reads it."""
    if replicas is None:
        return 1
    if isinstance(replicas, bool) or not isinstance(replicas, int | float) or replicas != int(replicas):
        raise Refused(f'`apps` declares the count of {ref} as {replicas!r}')
    return int(replicas)
