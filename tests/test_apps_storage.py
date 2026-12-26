"""The application base's storage, declared against mocks: `claim`, `off`, the static pairs of `nas_claim` and `node_volume_claim`, and the pod that mounts any of them (`pod`).

Every claim here is the test's own, each in a namespace of its own, so what is
held is how a claim's arguments decide what is emitted. The retention class is
the test's own too, with a schedule and counts no class of `conventions`
carries, so a source scheduled from anything but the class it is handed reads
differently. The writer keys are the test's own ciphertext, one per namespace,
handed to the claims under a class and to none under `off`.

A run that reads what is keyed by a claim's uid is `restoring`'s, whose monitor
answers it as the API server would.

Literals written here are the upstream projects' contracts: VolSync's fields,
restic's environment, and Cilium's policy fields.
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlsplit

import process_sessions
import pulumi
import pulumi_kubernetes as k8s
import pytest
import pytest_asyncio
from k8s_base_installation import VERSIONS_CONFIG
from mock_monitor import Recorder, declaring, run_with
from pulumi import runtime
from rendered_pods import container_of, environment, in_namespace, the_one

from kluster import conventions
from kluster.components.apps import storage
from kluster.components.apps.pod import Mounted, pod
from kluster.components.apps.storage import (
    AsOf,
    Claim,
    NasClaim,
    NodeVolumeClaim,
    backed,
    claim,
    nas_claim,
    node_volume_claim,
    off,
)
from kluster.lib.k8s import (
    UNCONSTRAINED,
    Ciphertext,
    node_selector,
)

CLAIM = 'kubernetes:core/v1:PersistentVolumeClaim'
VOLUME = 'kubernetes:core/v1:PersistentVolume'
SOURCE = 'crds:volsync.backube/v1alpha1:ReplicationSource'
DESTINATION = 'crds:volsync.backube/v1alpha1:ReplicationDestination'
SEALED_SECRET = 'crds:bitnami.com/v1alpha1:SealedSecret'
POLICY = 'crds:cilium.io/v2:CiliumNetworkPolicy'
PASSWORD = 'random:index/randomPassword:RandomPassword'
JOB = 'kubernetes:batch/v1:Job'

#: What the random provider generates for every password, as it would into state.
GENERATED = 'generated-in-state'

#: A class of the test's own, unlike any of `conventions`.
WEEKDAY = conventions.RetentionClass(
    name='weekday', schedule='17 5 * * 2', period=dt.timedelta(weeks=1), daily=9, monthly=2
)

#: The labels of every workload's pod, of the test's own.
LABELS = {'example.com/workload': 'app'}

#: The container of every workload's pod, which no case reads.
CONTAINER = k8s.core.v1.ContainerArgs(name='app', image='example.com/app')

UID = 1234

#: A node volume, the first the table holds, and its class.
NODE_VOLUME = next(iter(conventions.NODE_VOLUMES))
NODE_VOLUME_CLASS = conventions.node_volume_class(NODE_VOLUME)


def writer_key_data(namespace: str) -> dict[str, str]:
    """The ciphertext a namespace's writer key holds, naming the namespace."""
    return {'AWS_ACCESS_KEY_ID': f'{namespace}-id', 'AWS_SECRET_ACCESS_KEY': f'{namespace}-secret'}


def writer_key(namespace: str) -> Ciphertext:
    """A namespace's sealed writer key of the VolSync family (`writer_key_data`)."""
    return Ciphertext(
        conventions.sealed.writer_key(namespace, conventions.BackupFamily.VOLSYNC), writer_key_data(namespace)
    )


class Generating(Recorder):
    """A monitor that answers a password's `result` as the random provider would."""

    def computed(self, args: runtime.MockResourceArgs) -> dict[str, Any]:
        return {'result': GENERATED} if args.typ == PASSWORD else {}


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def declared() -> Recorder:
    """One of each kind of claim, each in its own namespace, and a NAS claim."""
    monitor = await run_with(Generating(), stack='apps')
    pulumi.runtime.set_all_config(VERSIONS_CONFIG)
    async with declaring():
        # Two backed claims in one namespace, of two workloads.
        _ = claim(
            'notes',
            'data',
            2,
            backed(WEEKDAY, writer_key('notes')),
            namespace='notes',
            uid=UID,
        )
        _ = claim(
            'notes-index',
            'index',
            1,
            backed(WEEKDAY, writer_key('notes'), may_be_empty='nothing is indexed until a note is written'),
            namespace='notes',
            uid=UID,
        )
        _ = claim(
            'models',
            'models',
            11,
            off('re-derived on start'),
            namespace='models',
            uid=UID,
            storage_class=NODE_VOLUME_CLASS,
        )
        # A protected claim on a node's shared disk that nothing backs up.
        _ = claim(
            'scratch',
            'data',
            3,
            off('re-derived on start'),
            namespace='scratch',
            uid=UID,
            protect=True,
        )
        # A backed claim alone in its namespace.
        _ = claim(
            'anywhere',
            'data',
            1,
            backed(WEEKDAY, writer_key('anywhere')),
            namespace='anywhere',
            uid=UID,
        )
        _ = nas_claim('library', 'library', 'Photos/Library', namespace='photos', read_only=False)
    return monitor


def names(monitor: Recorder, typ: str, namespace: str) -> list[str]:
    return sorted(it['metadata']['name'] for it in in_namespace(monitor, typ, namespace))


def movers(monitor: Recorder, namespace: str | None = None) -> Iterator[tuple[str, dict[str, Any]]]:
    """Every mover the run declared, in one namespace or in all, by its resource's name, with its mover's spec."""
    for typ in (SOURCE, DESTINATION):
        for it in monitor.of_type(typ):
            if namespace is None or it.inputs['metadata']['namespace'] == namespace:
                yield it.name, it.inputs['spec']['restic']


def egress(monitor: Recorder, namespace: str) -> list[dict[str, Any]]:
    return the_one(monitor, POLICY, namespace=namespace)['spec']['egress']


# -- off ----------------------------------------------------------------------


def test_off_emits_the_claim_alone(declared: Recorder) -> None:
    """No source, no repository Secret, no password and no allow: nothing a mover would need."""
    assert names(declared, CLAIM, 'models') == ['models-g0']
    for typ in (SOURCE, DESTINATION, SEALED_SECRET, POLICY):
        assert in_namespace(declared, typ, 'models') == [], typ
    assert not [it for it in declared.of_type(PASSWORD) if it.name.startswith('models')]


@pytest.mark.parametrize('reason', ['', '   '])
def test_a_decision_on_record_refuses_an_empty_reason(reason: str) -> None:
    with pytest.raises(ValueError, match='reason'):
        _ = off(reason)
    with pytest.raises(ValueError, match='reason'):
        _ = backed(WEEKDAY, writer_key('refused'), may_be_empty=reason)


# -- a backed claim -----------------------------------------------------------


def test_a_backed_claims_source_schedules_by_its_class_and_keeps_its_counts(declared: Recorder) -> None:
    (source,) = [it for it in in_namespace(declared, SOURCE, 'notes') if it['spec']['sourcePVC'] == 'data-g0']
    restic = source['spec']['restic']

    assert source['spec']['trigger'] == {'schedule': WEEKDAY.schedule}
    assert restic['retain'] == {'daily': WEEKDAY.daily, 'monthly': WEEKDAY.monthly}
    assert source['metadata']['labels'][conventions.RETENTION_LABEL] == WEEKDAY.name


def test_the_source_of_a_claim_that_may_be_empty_says_why_and_no_other_says_so(declared: Recorder) -> None:
    """The backup-sizes reader passes over a source that carries the annotation, so one on another claim would hide its empty copy."""
    said = {
        it['spec']['sourcePVC']: it['metadata'].get('annotations', {}).get(conventions.MAY_BE_EMPTY)
        for it in in_namespace(declared, SOURCE, 'notes')
    }

    assert said == {'data-g0': None, 'index-g0': 'nothing is indexed until a note is written'}


def test_a_backed_claims_source_writes_to_the_repository_of_its_namespace_and_name(declared: Recorder) -> None:
    """The source names the Secret of the claim's base name, whose repository is the bucket layout's path for it."""
    sources = {it['spec']['sourcePVC']: it for it in in_namespace(declared, SOURCE, 'notes')}
    secrets = {it['metadata']['name']: it for it in in_namespace(declared, SEALED_SECRET, 'notes')}

    for base in ('data', 'index'):
        repository = secrets[sources[f'{base}-g0']['spec']['restic']['repository']]
        assert repository['metadata']['name'] == base
        endpoint = conventions.B2_ACCOUNT.s3_endpoint
        assert repository['spec']['template']['data']['RESTIC_REPOSITORY'] == (
            f's3:{endpoint}/{conventions.BUCKET_BACKUP}/{conventions.repo_path(conventions.BackupFamily.VOLSYNC, "notes", base)}'
        )


def test_the_repository_secret_carries_the_namespaces_writer_key_and_a_password_generated_in_state(
    declared: Recorder,
) -> None:
    """Every claim's Secret in a namespace carries that namespace's one ciphertext, which opens under any name in it."""
    secrets = in_namespace(declared, SEALED_SECRET, 'notes')

    assert sorted(it['metadata']['name'] for it in secrets) == ['data', 'index']
    for secret in secrets:
        assert secret['spec']['encryptedData'] == writer_key_data('notes')
        assert secret['metadata']['annotations'] == {'sealedsecrets.bitnami.com/namespace-wide': 'true'}
        assert secret['spec']['template']['data']['RESTIC_PASSWORD'] == GENERATED
    assert {it.name for it in declared.of_type(PASSWORD)} >= {'notes-restic-password', 'notes-index-restic-password'}


def test_a_claim_of_less_than_a_gib_is_refused() -> None:
    with pytest.raises(ValueError, match='1 GiB'):
        _ = claim(
            'empty',
            'data',
            0,
            backed(WEEKDAY, writer_key('empty')),
            namespace='empty',
            uid=UID,
        )


def test_a_backed_claims_password_is_protected_and_template_safe(declared: Recorder) -> None:
    """The repository's only key, so a replace is refused; and with no special character, nothing the template reads."""
    assert declared.options_of('notes-restic-password', PASSWORD).protect is True
    assert declared.inputs_of('notes-restic-password', PASSWORD)['special'] is False


def test_a_protected_claim_is_registered_protected(declared: Recorder) -> None:
    assert declared.options_of('scratch-g0', CLAIM).protect is True
    assert not declared.options_of('models-g0', CLAIM).protect


# -- the writer key -----------------------------------------------------------


@pytest.mark.asyncio
async def test_a_claim_handed_the_ciphertext_of_another_row_than_its_namespaces_writer_key_is_refused() -> None:
    """Sealed to another row's name or namespace, it would not open in the claim's repository Secret."""
    handed = writer_key('another')
    _ = await run_with(Recorder(), stack='apps')
    volsync = conventions.sealed.writer_key('notes', conventions.BackupFamily.VOLSYNC)
    with pytest.raises(ValueError, match=f'{volsync.name!r} .* read for {handed.value.name!r}'):
        async with declaring():
            _ = claim(
                'notes',
                'data',
                2,
                backed(WEEKDAY, handed),
                namespace='notes',
                uid=UID,
            )


def test_a_backed_retention_cannot_be_made_without_a_writer_key() -> None:
    """Its repository Secret carries the namespace's writer key, which its restic mover writes to the bucket with.

    The ignore is the half the type check holds: were the key optional, it
    would suppress nothing, which the type check refuses.
    """
    with pytest.raises(TypeError, match='writer_key'):
        backed(WEEKDAY)  # pyright: ignore[reportCallIssue]


def test_a_claim_takes_no_writer_key_beside_its_retention() -> None:
    """A key travels in `backed` alone, so an `off` claim, which has no writer scope, has nowhere to be handed one.

    The ignore is the half the type check holds, as above.
    """
    with pytest.raises(TypeError, match='writer_key'):
        claim(
            'keyed',
            'cache',
            1,
            off('a cache'),
            namespace='keyed',
            uid=UID,
            writer_key=writer_key('keyed'),  # pyright: ignore[reportCallIssue]
        )


# -- a claim that restores itself ---------------------------------------------


class Making(Generating):
    """A monitor that answers each claim's uid as the API server would for one making of it."""

    def __init__(self, uid: str) -> None:
        super().__init__()
        self.uid = uid

    def computed(self, args: runtime.MockResourceArgs) -> dict[str, Any]:
        outputs = super().computed(args)
        if args.typ == CLAIM:
            outputs['metadata'] = cast('dict[str, Any]', args.inputs)['metadata'] | {'uid': self.uid}
        return outputs


#: A copy named by a time in another zone than UTC, and one copy before it.
NAMED_COPY = AsOf(dt.datetime(2026, 12, 1, 8, 30, tzinfo=dt.timezone(dt.timedelta(hours=8))), previous=1)


async def restoring(uid: str = 'a-uid', restore_as_of: AsOf | None = None) -> Recorder:
    """One making of a backed claim of `local`, the claim's uid in it, restored from the newest copy or a named one."""
    monitor = await run_with(Making(uid), stack='apps')
    pulumi.runtime.set_all_config(VERSIONS_CONFIG)
    async with declaring():
        _ = claim(
            'restored',
            'data',
            7,
            backed(WEEKDAY, writer_key('restored'), restore_as_of),
            namespace='restored',
            uid=UID,
            generation=2,
        )
    return monitor


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def restored() -> Recorder:
    """One making of a backed claim of `local`."""
    return await restoring()


def test_a_claims_data_source_is_a_restore_of_its_own_repository_into_a_volume_like_it(restored: Recorder) -> None:
    """VolSync fills a claim from the image of the destination its data source names, so a destination that differs in any of this never fills it."""
    declared_claim = the_one(restored, CLAIM, namespace='restored')
    destination = the_one(restored, DESTINATION, namespace='restored')
    source = the_one(restored, SOURCE, namespace='restored')
    spec, restic = declared_claim['spec'], destination['spec']['restic']

    assert spec['dataSourceRef'] == {
        'apiGroup': 'volsync.backube',
        'kind': 'ReplicationDestination',
        'name': destination['metadata']['name'],
    }
    assert restic['copyMethod'] == 'Snapshot'
    assert (restic['capacity'], restic['accessModes'], restic['storageClassName']) == (
        spec['resources']['requests']['storage'],
        spec['accessModes'],
        spec['storageClassName'],
    )
    assert (
        restic['repository'] == source['spec']['restic']['repository'] == names(restored, SEALED_SECRET, 'restored')[0]
    )


@pytest.mark.asyncio
async def test_a_claim_made_again_is_restored_and_its_image_released_again() -> None:
    """VolSync restores once for each manual tag, and a Job runs once for each template: both differ between two makings of one claim."""
    tags: list[str] = []
    templates: list[dict[str, Any]] = []
    for uid in ('first', 'second'):
        monitor = await restoring(uid)
        destination = the_one(monitor, DESTINATION, namespace='restored')
        release = the_one(monitor, JOB, namespace='restored')
        tags.append(destination['spec']['trigger']['manual'])
        templates.append(release['spec']['template'])

    assert tags[0] != tags[1]
    assert templates[0] != templates[1]


#: A `kubectl` that answers the release Job's calls as the API would for a
#: claim, `data-g2`, whose restore has made its image: it is bound, its node
#: is `CLAIM_NODE` and its mover's volume's is `MOVER_NODE`, each empty where
#: none is named, and a read of the volume ends in `READ_STATUS`. A wait for a
#: node nobody names fails, as one does at its end. Every object it is asked
#: to delete goes on a line of `DELETED`, and it uses the shell alone.
KUBECTL = r"""#!/bin/sh
case "$1 $2" in
'wait pvc/data-g2')
	case "$3" in
	*phase*) ;;
	*selected-node*) test -n "$CLAIM_NODE" ;;
	*) exit 99 ;;
	esac
	;;
'get pvc/volsync-data-g2-dest') printf '%s' "$MOVER_NODE"; exit "$READ_STATUS" ;;
'get replicationdestination.volsync.backube/data-g2') printf image ;;
'delete '*) shift; echo "$*" >>"$DELETED" ;;
*) echo "unexpected: $*" >&2; exit 99 ;;
esac
"""


@pytest.mark.parametrize(
    ('claim_node', 'mover_node', 'read_status', 'deleted'),
    [
        pytest.param('a', '', 0, ['job.batch/volsync-dst-data-g2', 'volumesnapshot'], id='a mover with no node'),
        pytest.param('a', 'a', 0, ['volumesnapshot'], id='a mover with a node'),
        pytest.param('', '', 0, [], id='a claim with no node'),
        pytest.param('a', '', 1, [], id='a mover that cannot be read'),
    ],
)
def test_a_restores_mover_is_made_again_only_where_it_has_no_node_and_its_claim_has_one(
    restored: Recorder, tmp_path: Path, claim_node: str, mover_node: str, read_status: int, deleted: list[str]
) -> None:
    """Deleting the Job of a mover that has a node ends a restore that runs, and keeping one that has none costs the scheduler's five minutes: neither says anything."""
    container = container_of(the_one(restored, JOB, namespace='restored')['spec']['template'])
    stub, record = tmp_path / 'kubectl', tmp_path / 'deleted'
    _ = stub.write_text(KUBECTL)
    stub.chmod(0o755)
    record.touch()

    _ = process_sessions.run(
        container['command'],
        env={
            **environment(container),
            'PATH': str(tmp_path),
            'CLAIM_NODE': claim_node,
            'MOVER_NODE': mover_node,
            'READ_STATUS': str(read_status),
            'DELETED': str(record),
        },
        timeout=30,
    )

    assert [line.split()[0].split('.snapshot')[0] for line in record.read_text().splitlines()] == deleted


@pytest.mark.asyncio
async def test_a_named_copy_is_warned_of_at_every_run_and_the_newest_is_not(monkeypatch: pytest.MonkeyPatch) -> None:
    """A copy left named is restored at every later making, so no run passes over it in silence: the warning names the claim and the copy.

    The copy reaches the destination as the instant it names, whatever zone
    it was written in.
    """
    warned: list[str] = []

    def warn(message: str, *_: object, **__: object) -> None:
        warned.append(message)

    monkeypatch.setattr(pulumi.log, 'warn', warn)

    _ = await restoring()
    assert warned == []

    destination = the_one(await restoring(restore_as_of=NAMED_COPY), DESTINATION, namespace='restored')
    restic = destination['spec']['restic']
    (warning,) = warned
    assert 'restored/data-g2' in warning
    assert restic['restoreAsOf'] in warning
    assert dt.datetime.fromisoformat(restic['restoreAsOf']) == NAMED_COPY.time
    assert restic['previous'] == NAMED_COPY.previous


@pytest.mark.parametrize(
    ('time', 'previous'),
    [(dt.datetime(2026, 12, 1, 8, 30), 0), (NAMED_COPY.time, -1)],
    ids=['a time with no zone', 'a count that goes back'],
)
def test_a_copy_that_names_no_one_copy_is_refused(time: dt.datetime, previous: int) -> None:
    with pytest.raises(ValueError):
        _ = AsOf(time, previous)


def test_a_backed_claim_of_a_name_past_what_its_restores_pods_may_carry_is_refused() -> None:
    """The Job VolSync restores it in is named after it, and past that length no pod of the Job is admitted, so the claim would wait for good."""
    with pytest.raises(ValueError, match='63'):
        _ = claim(
            'refused',
            'x' * 50,
            1,
            backed(WEEKDAY, writer_key('refused')),
            namespace='refused',
            uid=UID,
        )


# -- every mover --------------------------------------------------------------


def test_every_mover_states_its_security_context_and_resources(declared: Recorder) -> None:
    """`restricted` refuses a mover without its context, and the context is the workload's user."""
    found = list(movers(declared))
    # The backed claims' sources and restores.
    assert sorted(name for name, _ in found) == sorted(
        [
            'notes-restic-g0',
            'notes-index-restic-g0',
            'anywhere-restic-g0',
            'notes-restore-g0',
            'notes-index-restore-g0',
            'anywhere-restore-g0',
        ]
    )
    for name, spec in found:
        context = spec['moverSecurityContext']
        assert context['runAsUser'] == context['runAsGroup'] == context['fsGroup'] == UID, name
        assert context['runAsNonRoot'] is True, name
        assert context['seccompProfile'] == {'type': 'RuntimeDefault'}, name
        assert spec['moverResources']['limits']['cpu'], name
        assert spec['moverResources']['requests']['memory'], name


def test_every_mover_is_selected_by_a_movers_allow_in_its_namespace(declared: Recorder) -> None:
    """The allow for its traffic selects each mover, a source's and a restore's.

    The allow's first egress rule is what denies a mover the rest, so a mover
    it does not select reaches whatever the namespace's own policy leaves it.
    """
    for namespace in ('notes', 'anywhere'):
        allows = [
            it['spec']['endpointSelector']['matchLabels']
            for it in in_namespace(declared, POLICY, namespace)
            if storage.MOVER_LABEL in it['spec']['endpointSelector'].get('matchLabels', {})
        ]
        found = list(movers(declared, namespace))
        assert found, namespace
        for name, spec in found:
            assert any(selected.items() <= spec['moverPodLabels'].items() for selected in allows), name


def kind(rule: dict[str, Any]) -> str:
    """What one egress rule of a movers' policy admits, or `other`.

    The namespace's own pods, with no port named; the cluster's DNS on 53
    through Cilium's DNS proxy, which is how a `toFQDNs` rule learns its
    addresses; or one host by name on 443.
    """
    if rule == {'toEndpoints': [{}]}:
        return 'namespace'
    if rule.get('toEndpoints') == [
        {'matchLabels': {'io.kubernetes.pod.namespace': 'kube-system', 'k8s-app': 'kube-dns'}}
    ]:
        (ports,) = rule['toPorts']
        if {(it['port'], it['protocol']) for it in ports['ports']} == {('53', 'UDP'), ('53', 'TCP')} and ports.get(
            'rules'
        ) == {'dns': [{'matchPattern': '*'}]}:
            return 'dns'
    if rule.keys() == {'toFQDNs', 'toPorts'} and rule['toPorts'] == [{'ports': [{'port': '443', 'protocol': 'TCP'}]}]:
        return 'bucket'
    return 'other'


def test_a_movers_traffic_stays_inside_its_namespace_but_for_the_clusters_dns_and_the_bucket(
    declared: Recorder,
) -> None:
    """Every rule is one of the kinds a mover needs, and nothing else: its first egress rule denies the rest."""
    assert sorted(kind(rule) for rule in egress(declared, 'anywhere')) == ['bucket', 'dns', 'namespace']


def test_a_mover_reaches_the_host_its_repository_names(declared: Recorder) -> None:
    secret = the_one(declared, SEALED_SECRET, namespace='anywhere')
    repository: str = secret['spec']['template']['data']['RESTIC_REPOSITORY']

    (rule,) = [rule for rule in egress(declared, 'anywhere') if 'toFQDNs' in rule]
    assert rule['toFQDNs'] == [{'matchName': urlsplit(repository.removeprefix('s3:')).hostname}]


# -- the NAS ------------------------------------------------------------------


def test_a_nas_claim_is_its_volume_under_the_export_bound_to_it_alone(declared: Recorder) -> None:
    volume = the_one(declared, VOLUME)
    bound = the_one(declared, CLAIM, namespace='photos')

    assert volume['spec']['nfs'] == {
        'server': str(conventions.HOMELAB_HOST_LEG_IPV4),
        'path': f'{conventions.NAS_EXPORT}/Photos/Library',
        'readOnly': False,
    }
    assert volume['spec']['claimRef'] == {'namespace': 'photos', 'name': bound['metadata']['name']}
    assert bound['spec']['volumeName'] == volume['metadata']['name']
    assert volume['spec']['persistentVolumeReclaimPolicy'] == 'Retain'
    assert bound['spec']['storageClassName'] == volume['spec']['storageClassName']


@dataclass(frozen=True)
class Rendered:
    """One static pair's volume and claim, as one run declared them."""

    volume: dict[str, Any]
    claim: dict[str, Any]

    @property
    def fixed(self) -> tuple[str, str]:
        """What the Kubernetes API refuses to change on each object once it exists.

        A volume's source, node affinity and volume mode
        (`ValidatePersistentVolumeUpdate`), and a claim's spec, whose request
        may only grow and which no class here grows
        (`ValidatePersistentVolumeClaimUpdate`; both in
        `pkg/apis/core/validation/validation.go`, Kubernetes v1.36.3). The
        claim's `volumeName` is left out: it is the volume's name.
        """
        volume = {key: self.volume['spec'].get(key) for key in ('nfs', 'local', 'nodeAffinity', 'volumeMode')}
        claim = {key: value for key, value in self.claim['spec'].items() if key != 'volumeName'}
        return json.dumps(volume, sort_keys=True), json.dumps(claim, sort_keys=True)


def on_the_nas(path: str = 'Photos/Library', *, read_only: bool = False) -> NasClaim:
    return nas_claim('library', 'library', path, namespace='photos', read_only=read_only)


def on_a_node_volume() -> NodeVolumeClaim:
    return node_volume_claim('library', 'library', NODE_VOLUME, namespace='photos')


def another_directory(row: str) -> str:
    return f'{conventions.node_volume_mount(row)}/elsewhere'


async def rendered(declare: Callable[[], NasClaim | NodeVolumeClaim]) -> Rendered:
    """A static pair declared alone in a run of its own."""
    monitor = await run_with(Recorder(), stack='apps')
    async with declaring():
        _ = declare()
    return Rendered(volume=the_one(monitor, VOLUME), claim=the_one(monitor, CLAIM, namespace='photos'))


#: The home site's selector replaced by another site's, typed and as JSON.
ELSEWHERE = node_selector('example.com/site', 'elsewhere')


@pytest.mark.asyncio
async def test_a_static_pair_is_named_by_what_neither_object_can_change(monkeypatch: pytest.MonkeyPatch) -> None:
    """A change to any field the API server holds fixed is a volume and claim of new names; no other change is.

    So the change is a pair created beside the old one rather than an update
    the server refuses, and the same declaration rendered again keeps its
    names. Each variant changes one declared value of a NAS claim's pair or of
    a node volume's: the path, the access, the node affinity, the class, the
    size.
    """
    renders = [
        await rendered(on_the_nas),
        await rendered(lambda: on_the_nas('Photos/Other')),
        await rendered(lambda: on_the_nas(read_only=True)),
        await rendered(on_a_node_volume),
    ]
    for declare, changed in (
        (
            on_the_nas,
            {(storage, 'HOME_NODE_SELECTOR'): ELSEWHERE[0], (storage, 'HOME_NODE_SELECTOR_JSON'): ELSEWHERE[1]},
        ),
        (on_the_nas, {(conventions, 'SC_NAS'): 'nas-elsewhere'}),
        (on_the_nas, {(storage, '_NOMINAL_SIZE'): '2Gi'}),
        (on_a_node_volume, {(conventions, 'node_volume_directory'): another_directory}),
        (on_a_node_volume, {(conventions, 'NODE_VOLUME_LABEL'): 'example.com/node-volume'}),
        (on_a_node_volume, {(conventions, 'SC_NODE_VOLUME'): 'node-volume-elsewhere'}),
        (on_a_node_volume, {(storage, '_NOMINAL_SIZE'): '2Gi'}),
    ):
        with monkeypatch.context() as patched:
            for (module, attribute), value in changed.items():
                patched.setattr(module, attribute, value)
            renders.append(await rendered(declare))
    distinct = len(renders)
    renders += [await rendered(on_the_nas), await rendered(on_a_node_volume)]

    assert len({it.fixed for it in renders}) == distinct
    for one in renders:
        for other in renders:
            same = one.fixed == other.fixed
            assert (one.volume['metadata']['name'] == other.volume['metadata']['name']) == same
            assert (one.claim['metadata']['name'] == other.claim['metadata']['name']) == same


@pytest.mark.asyncio
@pytest.mark.parametrize('declare', [on_the_nas, on_a_node_volume])
async def test_a_static_claim_binds_the_volume_named_for_it_and_carries_its_base_name(
    declare: Callable[[], NasClaim | NodeVolumeClaim],
) -> None:
    it = await rendered(declare)

    assert it.claim['metadata']['name'].startswith('library-')
    assert it.claim['spec']['volumeName'] == it.volume['metadata']['name']
    assert it.volume['spec']['claimRef'] == {'namespace': 'photos', 'name': it.claim['metadata']['name']}


@pytest.mark.parametrize('path', ['/Photos', 'Photos/../Downloads', '..'])
def test_a_nas_path_stays_under_the_export(path: str) -> None:
    with pytest.raises(ValueError, match='export'):
        _ = nas_claim('escape', 'escape', path, namespace='escape', read_only=True)


# -- the pod ------------------------------------------------------------------


async def template(declare: Callable[[], Mounted]) -> tuple[Recorder, dict[str, Any]]:
    """The template of a pod whose component declares no constraint and which mounts what `declare` declares, with the run it is of."""
    monitor = await run_with(Recorder(), stack='apps')
    pulumi.runtime.set_all_config(VERSIONS_CONFIG)
    async with declaring():
        _ = k8s.core.v1.PodTemplate(
            'mounting',
            template=pod(UNCONSTRAINED, labels=LABELS, volumes={'mounted': declare()}, containers=[CONTAINER]),
        )
    return monitor, monitor.inputs_of('mounting')['template']


def on_a_shared_disk() -> Claim:
    return claim('library', 'library', 1, backed(WEEKDAY, writer_key('photos')), namespace='photos', uid=UID)


@pytest.mark.parametrize(
    ('declare', 'by_label'),
    [(on_a_shared_disk, False), (on_the_nas, True), (on_a_node_volume, False)],
)
@pytest.mark.asyncio
async def test_a_pod_is_held_by_what_it_mounts(declare: Callable[[], Mounted], by_label: bool) -> None:
    """It outranks the free pods that could fill the nodes it is left with, whichever kind of claim leaves them.

    A pod that mounts the NAS states its volume's nodes as well, and stays at
    home through an outage. One whose claim is on a node states nothing the
    scheduler reads from the volume itself.
    """
    monitor, made = await template(declare)
    affinity = made['spec'].get('affinity', {}).get('nodeAffinity', {})

    assert made['spec']['priorityClassName'] == conventions.HELD_PRIORITY_CLASS
    if by_label:
        required = the_one(monitor, VOLUME)['spec']['nodeAffinity']['required']
        assert affinity['requiredDuringSchedulingIgnoredDuringExecution'] == required
    else:
        assert affinity == {}


@pytest.mark.asyncio
async def test_the_pod_of_a_backed_claim_writes_in_the_capped_class_and_carries_the_label_its_restore_follows() -> None:
    """Its disk is the one etcd shares where its node is a control plane, and a restore's mover that finds no such pod never runs."""
    monitor, made = await template(on_a_shared_disk)
    affinity = the_one(monitor, DESTINATION)['spec']['restic']['moverAffinity']['podAffinity']
    (term,) = affinity['requiredDuringSchedulingIgnoredDuringExecution']

    assert made['metadata']['annotations'] == {conventions.BLOCKIO_POD_ANNOTATION: conventions.ETCD_DISK_WRITER.name}
    assert LABELS.items() | term['labelSelector']['matchLabels'].items() == made['metadata']['labels'].items()


@pytest.mark.asyncio
async def test_the_pod_of_a_claim_on_a_node_volume_writes_in_no_class() -> None:
    """A node volume is a disk of its own, apart from the one etcd shares."""
    _, made = await template(
        lambda: claim(
            'models', 'models', 1, off('scratch'), namespace='models', uid=UID, storage_class=NODE_VOLUME_CLASS
        )
    )

    assert conventions.BLOCKIO_POD_ANNOTATION not in made['metadata'].get('annotations', {})


@pytest.mark.asyncio
async def test_a_pod_of_two_claims_and_one_that_names_a_user_beside_its_claims_are_refused() -> None:
    """A pod carries one claim's label and runs as one user, which its claim's movers share."""
    _ = await run_with(Recorder(), stack='apps')
    async with declaring():
        one, other = (claim(name, 'data', 1, off('scratch'), namespace=name, uid=UID) for name in ('one', 'other'))

    with pytest.raises(ValueError, match='one `Claim` at most'):
        _ = pod(UNCONSTRAINED, labels=LABELS, volumes={'one': one, 'other': other}, containers=[CONTAINER])
    with pytest.raises(ValueError, match='names none'):
        _ = pod(UNCONSTRAINED, labels=LABELS, volumes={'one': one}, containers=[CONTAINER], user=UID + 1)


@pytest.mark.asyncio
async def test_a_pod_carries_a_read_only_nas_claims_flag_onto_container_and_init_mounts() -> None:
    """A read-only NAS claim marks its volume and every container mount of it read-only without mutating caller inputs.

    A writable NAS claim leaves its mounts untouched, so a container may still
    mount a writable claim read-only where it needs to.
    """
    monitor = await run_with(Recorder(), stack='apps')
    pulumi.runtime.set_all_config(VERSIONS_CONFIG)
    ro_mount = k8s.core.v1.VolumeMountArgs(name='ro', mount_path='/ro')
    rw_mount = k8s.core.v1.VolumeMountArgs(name='rw', mount_path='/rw')
    rw_capped = k8s.core.v1.VolumeMountArgs(name='rw', mount_path='/rw-ro', read_only=True)
    init_mount = k8s.core.v1.VolumeMountArgs(name='ro', mount_path='/init-ro')
    main = k8s.core.v1.ContainerArgs(name='app', image='example.com/app', volume_mounts=[ro_mount, rw_mount, rw_capped])
    init = k8s.core.v1.ContainerArgs(name='init', image='example.com/init', volume_mounts=[init_mount])

    async with declaring():
        ro = nas_claim('ro', 'ro', 'Media', namespace='photos', read_only=True)
        rw = nas_claim('rw', 'rw', 'Derived', namespace='photos', read_only=False)
        _ = k8s.core.v1.PodTemplate(
            'mounting',
            template=pod(
                UNCONSTRAINED,
                labels=LABELS,
                volumes={'ro': ro, 'rw': rw},
                containers=[main],
                init_containers=[init],
            ),
        )

    spec = monitor.inputs_of('mounting')['template']['spec']
    volumes = {it['name']: it['persistentVolumeClaim'] for it in spec['volumes']}
    main_mounts = {it['mountPath']: it for it in spec['containers'][0]['volumeMounts']}
    init_mounts = {it['mountPath']: it for it in spec['initContainers'][0]['volumeMounts']}

    assert volumes['ro']['readOnly'] is True
    assert not volumes['rw'].get('readOnly', False)
    assert main_mounts['/ro']['readOnly'] is True
    assert init_mounts['/init-ro']['readOnly'] is True
    assert not main_mounts['/rw'].get('readOnly', False)
    assert main_mounts['/rw-ro']['readOnly'] is True
    assert ro_mount.read_only is None
    assert init_mount.read_only is None


@pytest.mark.parametrize('read_only', [True, False])
@pytest.mark.parametrize('init', [False, True])
@pytest.mark.asyncio
async def test_a_pod_refuses_an_explicit_read_only_flag_on_a_mount_of_a_read_only_nas_claim(
    read_only: bool, init: bool
) -> None:
    """The claim already decides read-only, so a mount that repeats or contradicts it is refused."""
    _ = await run_with(Recorder(), stack='apps')
    async with declaring():
        ro = nas_claim('ro', 'ro', 'Media', namespace='photos', read_only=True)

    offending = k8s.core.v1.ContainerArgs(
        name='app',
        image='example.com/app',
        volume_mounts=[k8s.core.v1.VolumeMountArgs(name='ro', mount_path='/ro', read_only=read_only)],
    )
    with pytest.raises(ValueError, match='read-only flag'):
        _ = pod(
            UNCONSTRAINED,
            labels=LABELS,
            volumes={'ro': ro},
            containers=[CONTAINER] if init else [offending],
            init_containers=[offending] if init else None,
        )


@pytest.mark.asyncio
async def test_a_pod_with_a_read_only_nas_claim_refuses_deferred_mount_inputs() -> None:
    """A read-only NAS claim cannot carry its flag onto mounts hidden behind a deferred Pulumi output."""
    _ = await run_with(Recorder(), stack='apps')
    async with declaring():
        ro = nas_claim('ro', 'ro', 'Media', namespace='photos', read_only=True)
        deferred_list = k8s.core.v1.ContainerArgs(
            name='app', image='example.com/app', volume_mounts=pulumi.Output.from_input([])
        )
        deferred_mount = k8s.core.v1.ContainerArgs(
            name='app',
            image='example.com/app',
            volume_mounts=[pulumi.Output.from_input(k8s.core.v1.VolumeMountArgs(name='ro', mount_path='/ro'))],
        )
        deferred_name = k8s.core.v1.ContainerArgs(
            name='app',
            image='example.com/app',
            volume_mounts=[k8s.core.v1.VolumeMountArgs(name=pulumi.Output.from_input('ro'), mount_path='/ro')],
        )

    for container in (deferred_list, deferred_mount, deferred_name):
        with pytest.raises(ValueError, match='deferred input'):
            _ = pod(UNCONSTRAINED, labels=LABELS, volumes={'ro': ro}, containers=[container])
