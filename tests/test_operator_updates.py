"""The layer that makes the VictoriaMetrics operator's updates whole (`components.monitoring.operator_updates`), and its tripwire.

**The tripwire** runs the operator image the cluster runs
(`pinned_image.VICTORIA_METRICS_OPERATOR`) against the control plane's API
server in containers (`tests/control_plane.py`), with the release's
controller manager running the workload controllers beside it, so that a
workload is reported ready and the operator finishes each reconcile. The operator watches one namespace,
with its webhook off, as the server's admin, and its definitions are the
bundle `update_crds` writes from the charts the cluster installs
(`packages/crds/crds.yaml`). Each case is run on
a `VMAgent`, which the operator renders as a Deployment, and on a
`VMAlertmanager`, which it renders as a StatefulSet, each of zero replicas,
since no node runs a pod here. The first generation of each places its pod
(`PLACED`); the second is the case's (`generations`).

**One pass drives them all** (`driven`): it creates every resource, waits
for the operator, replaces every resource and waits again, so the cases wait
as long as the slowest of them rather than one after another. Each case has a
resource of its own per kind and reads that resource's workload by its name,
and a resource that fell short in the pass fails its own case alone, with
what the pass found of it.

No case judges by elapsed time. A resource counts once the operator has
finished reconciling the generation the pass wrote (`finished`): the
resource's `metadata.generation` and `status.observedGeneration` both at that
number, with `status.updateStatus` `operational`, which the operator writes
once the workload is ready and in one patch with the generation
(`reconcile/status.go` L398-440 at operator v0.74.0).
`control_plane.READY_TIMEOUT` is the stop-loss.

-   **The defect**: a second generation that drops the three fields leaves
    the workload carrying them. Red once the operator applies a removed
    field by itself, which is the layer's removal condition.
-   **The detour**: the same two generations, each marked by the layer,
    leave the workload carrying none of them and the second's mark. Red
    once what the layer leans on moves.
-   **The control**: a second generation that changes one of the fields
    reaches the workload, so a case that reads a field kept has a reconcile
    of its second generation behind it.

The image is held to the release the stack chart installs, the `appVersion`
of its operator subchart, by the record `update_crds` keeps of it
(`packages/crds/app-versions.json`): the pin's tag, and the release the image
at the pin's digest, which is what the tripwire runs, declares in its label.
So a chart bump that moves the operator is red here until both halves of the
pin have moved with it, by hand.

The layer's own cases need no container: each digest moves with what the
resource is rendered from and with nothing else, and every resource of a
kind that carries `spec.managedMetadata` is marked, the chart's by the
record `update_crds` keeps of the chart's values
(`packages/crds/chart-values.json`), the component's own by the bundle's
definitions.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import pinned_image
import process_sessions
import pytest
import pytest_asyncio
import yaml
from control_plane import COMMAND_TIMEOUT, CONTROL_PLANE_PINS, READY_TIMEOUT, ApiServer, running
from k8s_base_installation import Run, applied

from kluster.components.monitoring import VMALERT_CONSTRAINTS, history_store_spec, memory, stack_values
from kluster.components.monitoring.operator_objects import GROUP
from kluster.components.monitoring.operator_updates import RENDERED_FROM, marked_spec, marked_values
from kluster.lib.monitoring.vmsingle import STACK_CHART
from kluster.lib.versions import CHART as CHART_PIN
from kluster.lib.versions import NAMESPACE as PIN_NAMESPACE
from kluster.lib.versions import ChartPin, ImagePin, Versions, read_versions
from kluster.scripts.update_crds import record, sources

ROOT = Path(__file__).resolve().parents[1]
#: The definitions of the charts the cluster installs, as `update_crds` bundles them.
BUNDLE = ROOT / 'packages' / 'crds' / 'crds.yaml'
#: The version the tripwire's kinds, `VMAgent` and `VMAlertmanager`, are served at.
TRIPWIRE_VERSION = f'{GROUP}/v1beta1'

#: The controllers a workload of the tripwire's needs to be reported ready.
CONTROLLERS = ('deployment', 'replicaset', 'statefulset')
#: The label an image's build names its release in (the OCI image specification's annotations).
RELEASE_LABEL = 'org.opencontainers.image.version'
#: The label a container started here carries, the census of what a run left.
LABEL = 'kluster-test=test_operator_updates'
#: The namespace the operator watches, and every resource here is in.
WATCHED = 'monitoring'

#: The bound on a tripwire case, past the suite's own: the first a worker
#: runs starts the server and the controllers behind the pulls of the control
#: plane's pins and the operator's, and waits for the server, the
#: definitions and the two generations of the pass.
TRIPWIRE_TIMEOUT = (len(CONTROL_PLANE_PINS) + 1) * pinned_image.PULL_TIMEOUT + 4 * READY_TIMEOUT

#: What a first generation sets: each of the three fields a pod's constraints
#: emit (`kluster.lib.k8s.Constraints.pod_fields_json`), set whole.
PLACED: dict[str, Any] = {
    'affinity': {
        'nodeAffinity': {
            'requiredDuringSchedulingIgnoredDuringExecution': {
                'nodeSelectorTerms': [
                    {'matchExpressions': [{'key': 'kluster.test/site', 'operator': 'In', 'values': ['home']}]}
                ]
            }
        }
    },
    'tolerations': [{'key': 'kluster.test/held', 'operator': 'Exists', 'effect': 'NoSchedule'}],
    'priorityClassName': 'kluster-test-first',
}

#: The workload each kind is rendered as, and the prefix of its name
#: (`PrefixedName`, `vmagent_types.go` and `vmalertmanager_types.go` at
#: operator v0.74.0).
WORKLOADS = {'VMAgent': ('deployment', 'vmagent'), 'VMAlertmanager': ('statefulset', 'vmalertmanager')}
#: What a kind takes beside the case's fields: a VMAgent writes somewhere.
REQUIRED: dict[str, dict[str, Any]] = {
    'VMAgent': {'remoteWrite': [{'url': 'http://store.invalid:8428/api/v1/write'}]},
    'VMAlertmanager': {},
}


#: The cases of the tripwire, which name the resources each reads.
DEFECT, DETOUR, CONTROL = 'defect', 'detour', 'control'


def stack_chart() -> ChartPin:
    """The stack chart as `versions/k8s-base.yaml` pins it, which installs the operator."""
    return Versions(read_versions(ROOT / 'versions')).chart[STACK_CHART]


def definitions() -> list[dict[str, Any]]:
    """The bundle's definitions of the operator's group."""
    found: list[dict[str, Any]] = []
    for document in yaml.safe_load_all(BUNDLE.read_text()):
        if isinstance(document, dict):
            typed = cast('dict[str, Any]', document)
            if typed.get('kind') == 'CustomResourceDefinition' and typed['spec']['group'] == GROUP:
                found.append(typed)
    assert found, f'{BUNDLE} defines nothing of {GROUP}'
    return found


@dataclass(frozen=True)
class Operated:
    """The server, with the operator watching `WATCHED` beside it, in the container `operator`."""

    apiserver: ApiServer
    operator: str


@pytest.fixture(scope='module')
def operated(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Operated]:
    pinned_image.require_podman('the tripwire runs the operator image the cluster runs')
    operator = pinned_image.pulled(pinned_image.VICTORIA_METRICS_OPERATOR)
    files = tmp_path_factory.mktemp('apiserver')
    with running(LABEL, files, controllers=CONTROLLERS) as apiserver:
        apiserver.defined(*definitions())
        _ = apiserver.must('create', 'namespace', WATCHED)
        with apiserver.alongside('vm-operator', operator, env={'WATCH_NAMESPACE': WATCHED}) as container:
            yield Operated(apiserver, container)


@dataclass(frozen=True)
class Resource:
    """The resource of `kind` a case of the tripwire reads, named for the case and the kind."""

    case: str
    kind: str

    @property
    def name(self) -> str:
        return f'{self.case}-{self.kind.lower()}'

    @property
    def workload(self) -> str:
        """The name of the workload the operator renders the resource as."""
        return f'{WORKLOADS[self.kind][1]}-{self.name}'

    def __str__(self) -> str:
        return f'{self.kind}/{self.name}'


def manifest(resource: Resource, spec: Mapping[str, Any]) -> dict[str, Any]:
    """`resource`, of zero replicas, with `spec` beside what its kind requires."""
    return {
        'apiVersion': TRIPWIRE_VERSION,
        'kind': resource.kind,
        'metadata': {'name': resource.name, 'namespace': WATCHED},
        'spec': {'replicaCount': 0, **REQUIRED[resource.kind], **spec},
    }


def objects(apiserver: ApiServer, kinds: Iterable[str]) -> dict[str, dict[str, Any]]:
    """Every object of `kinds` in the watched namespace, by its name."""
    found = json.loads(apiserver.must('get', ','.join(kinds), '--namespace', WATCHED, '-o', 'json'))
    return {it['metadata']['name']: it for it in cast('list[dict[str, Any]]', found['items'])}


def finished(stored: Mapping[str, Any], generation: int) -> bool:
    """Whether `stored`, the object the server holds for a resource, is at `generation` and reconciled there."""
    status = stored.get('status', {})
    return (
        stored['metadata']['generation'] == status.get('observedGeneration') == generation
        and status.get('updateStatus') == 'operational'
    )


@dataclass(frozen=True)
class Reached:
    """What the server holds for a resource the operator has finished reconciling: its own object, and its workload's."""

    stored: dict[str, Any]
    workload: dict[str, Any]


def reconciled(
    operated: Operated, verb: str, generation: int, manifests: Mapping[Resource, Mapping[str, Any]]
) -> tuple[dict[Resource, Reached], dict[Resource, str]]:
    """Send `manifests` through `verb`, which makes each resource's `generation`, and wait for every one.

    Returns the resources the operator finished, and what was found of each
    it did not. `kubectl wait` watches one resource after another under a
    single bound, so it reports every resource behind one that never finished
    as unfinished too. Its status therefore decides nothing: each resource is
    judged by its own state, read after the wait. The workloads are read
    after the resources, so each is the one of a reconcile already seen
    finished.
    """
    apiserver = operated.apiserver
    sent = apiserver.kubectl(verb, '-f', '-', document=list(manifests.values()))
    waited = apiserver.kubectl(
        'wait', f'--for=jsonpath={{.status.observedGeneration}}={generation}',
        '--for=jsonpath={.status.updateStatus}=operational', *(str(it) for it in manifests),
        '--namespace', WATCHED, f'--timeout={READY_TIMEOUT}s', timeout=READY_TIMEOUT + COMMAND_TIMEOUT,
    )  # fmt: skip
    stored = objects(apiserver, WORKLOADS)
    workloads = objects(apiserver, (typ for typ, _ in WORKLOADS.values()))
    reached = {
        it: Reached(stored[it.name], workloads[it.workload])
        for it in manifests
        if it.name in stored and it.workload in workloads and finished(stored[it.name], generation)
    }
    if len(reached) == len(manifests):
        return reached, {}
    logs = process_sessions.run(
        ['podman', 'logs', '--tail', '40', operated.operator], text=True, timeout=COMMAND_TIMEOUT
    )
    said = '\n'.join((sent.stderr, waited.stderr, logs.stdout + logs.stderr))
    return reached, {
        it: f'the operator finished no reconcile of generation {generation} of {it}, stored as '
        f'{json.dumps(stored.get(it.name))}\n{said}'
        for it in manifests
        if it not in reached
    }


def pod_fields(rendered: Mapping[str, Any]) -> dict[str, Any]:
    """Each field of `PLACED` the workload's pod template carries."""
    pod = rendered['spec']['template']['spec']
    return {key: pod[key] for key in PLACED if key in pod}


def generations() -> dict[str, tuple[dict[str, Any], dict[str, Any]]]:
    """The two specs each case's resources are given, one after the other, by the case."""
    chart = stack_chart()
    return {
        DEFECT: (PLACED, {}),
        DETOUR: (marked_spec(chart, PLACED), marked_spec(chart, {})),
        CONTROL: (PLACED, {**PLACED, 'priorityClassName': 'kluster-test-second'}),
    }


@dataclass(frozen=True)
class Driven:
    """What the pass left of each resource: its workload after the second generation, or what it fell short with."""

    workloads: Mapping[Resource, dict[str, Any]]
    missed: Mapping[Resource, str]

    def rendered(self, case: str, kind: str) -> dict[str, Any]:
        """The workload of the resource `case` has of `kind`; a resource that fell short fails the caller, and it alone."""
        resource = Resource(case, kind)
        assert resource not in self.missed, self.missed[resource]
        return self.workloads[resource]


@pytest.fixture(scope='module')
def driven(operated: Operated) -> Driven:
    """Every resource of the tripwire's cases, taken through its two generations at once.

    A first generation that did not reach its workload leaves nothing for
    the second to take away, so that resource is not taken further.
    """
    specs = generations()
    resources = [Resource(case, kind) for case in specs for kind in WORKLOADS]
    first, missed = reconciled(operated, 'create', 1, {it: manifest(it, specs[it.case][0]) for it in resources})
    seconds: dict[Resource, dict[str, Any]] = {}
    for it, reached in first.items():
        if (found := pod_fields(reached.workload)) == PLACED:
            seconds[it] = {**reached.stored, 'spec': manifest(it, specs[it.case][1])['spec']}
        else:
            missed[it] = f'the first generation of {it} did not reach its workload, which carries {found}'
    second, fell_short = reconciled(operated, 'replace', 2, seconds)
    return Driven({it: reached.workload for it, reached in second.items()}, {**missed, **fell_short})


@pytest.mark.timeout(TRIPWIRE_TIMEOUT)
@pytest.mark.parametrize('kind', sorted(WORKLOADS))
def test_the_operator_leaves_on_the_workload_a_field_its_resource_stops_setting(driven: Driven, kind: str) -> None:
    """The defect: a second generation that sets none of the three fields leaves the workload carrying all three.

    The comparison skips a difference whose desired value is a nil pointer,
    an empty string or an empty slice, and nothing else changed. Red once
    the operator applies the removal by itself: `operator_updates` then goes.
    """
    assert pod_fields(driven.rendered(DEFECT, kind)) == PLACED


@pytest.mark.timeout(TRIPWIRE_TIMEOUT)
@pytest.mark.parametrize('kind', sorted(WORKLOADS))
def test_a_resource_the_layer_marks_reaches_its_workload_whole(driven: Driven, kind: str) -> None:
    """The detour: the same two generations, each marked, leave the workload with none of the three, and the second's mark.

    The operator copies the mark onto the workload and, on a changed
    annotation, replaces the workload's whole spec. Red once either stops.
    """
    _, second = generations()[DETOUR]

    rendered = driven.rendered(DETOUR, kind)

    assert pod_fields(rendered) == {}
    assert rendered['metadata']['annotations'][RENDERED_FROM] == mark_of(second)


@pytest.mark.timeout(TRIPWIRE_TIMEOUT)
@pytest.mark.parametrize('kind', sorted(WORKLOADS))
def test_a_field_its_resource_changes_reaches_the_workload(driven: Driven, kind: str) -> None:
    """The control: a second generation that changes one field reaches the workload, so the second is reconciled."""
    _, second = generations()[CONTROL]

    assert pod_fields(driven.rendered(CONTROL, kind)) == second


def installed_operator() -> str:
    """The release of the operator the stack chart installs: its operator subchart's `appVersion`, as `update_crds` recorded it."""
    path = BUNDLE.parent / record.APP_VERSIONS_FILE_NAME
    entry = json.loads(path.read_text())[f'{PIN_NAMESPACE}:{CHART_PIN}-{STACK_CHART}']
    return cast('str', entry['subcharts']['victoria-metrics-operator'])


def move_the_pin(release: str) -> str:
    """What a pin that is not at `release` is told: where it is and what it moves to."""
    return (
        'move VICTORIA_METRICS_OPERATOR, in tests/pinned_image.py, to '
        f'{pinned_image.VICTORIA_METRICS_OPERATOR.repository}:{release} and the digest the registry serves for it'
    )


def test_the_values_leave_the_operator_and_its_image_to_the_chart() -> None:
    """The premise of the two cases below: the subchart is installed, at its default tag, which is its own `appVersion`."""
    operator = cast('dict[str, Any]', stack_values(RELEASE, stack_chart(), restore=[])['victoria-metrics-operator'])

    assert operator.get('enabled', True) is True
    assert 'image' not in operator


def test_the_operators_pin_names_the_release_the_stack_chart_installs() -> None:
    """The pin's tag, which needs no podman; the next case holds the image itself."""
    release = installed_operator()

    assert pinned_image.VICTORIA_METRICS_OPERATOR.tag == release, move_the_pin(release)


def test_the_operator_image_the_tripwire_runs_is_the_release_the_stack_chart_installs() -> None:
    """The image at the pin's digest, which is what the tripwire pulls, whatever the tag beside it says.

    A tripwire on an older operator would hold the defect, and so the layer,
    past the release that fixes it. The image's own label names its release,
    so a tag moved without its digest is red here.
    """
    pinned_image.require_podman('the operator image names its release in its own label')
    release = installed_operator()
    image = pinned_image.pulled(pinned_image.VICTORIA_METRICS_OPERATOR)

    inspected = process_sessions.run(
        ['podman', 'image', 'inspect', '--format', f'{{{{index .Config.Labels "{RELEASE_LABEL}"}}}}', image],
        text=True,
        timeout=COMMAND_TIMEOUT,
        check=True,
    )

    assert inspected.stdout.strip() == release, move_the_pin(release)


# The layer's own cases.

#: The release the stack is installed as here, which names nothing the layer reads.
RELEASE = 'monitoring'


def pinned(version: str) -> ChartPin:
    return ChartPin(
        name=STACK_CHART,
        repository='oci://registry.example/charts',
        version=version,
        digest=f'sha256:{version}',
        definitions=True,
    )


def mark_of(spec: object) -> str | None:
    """The mark `spec` carries, or `None`."""
    if not isinstance(spec, Mapping):
        return None
    metadata = cast('Mapping[str, Any]', spec).get('managedMetadata', {})
    return cast('str | None', metadata.get('annotations', {}).get(RENDERED_FROM))


def marks(values: Mapping[str, Any]) -> dict[str, str]:
    """Each resource the values mark, by its key, with its mark."""
    found: dict[str, str] = {}
    for key, entry in values.items():
        if isinstance(entry, Mapping):
            mark = mark_of(cast('Mapping[str, Any]', entry).get('spec'))
            if mark is not None:
                found[key] = mark
    return found


def unmarked_spec(spec: Mapping[str, Any]) -> dict[str, Any]:
    """`spec` without its mark, and without a `managedMetadata` that held only the mark."""
    copied = copy.deepcopy(dict(spec))
    metadata = copied.get('managedMetadata')
    if metadata is None:
        return copied
    annotations = metadata.get('annotations', {})
    annotations.pop(RENDERED_FROM, None)
    if not annotations:
        metadata.pop('annotations', None)
    if not metadata:
        del copied['managedMetadata']
    return copied


def unmarked(values: Mapping[str, Any]) -> dict[str, Any]:
    """The values without any resource's mark."""
    result = dict(values)
    for key in marks(values):
        result[key] = {**values[key], 'spec': unmarked_spec(values[key]['spec'])}
    return result


def history(restore: list[dict[str, Any]]) -> dict[str, object]:
    image = ImagePin('docker.io/victoriametrics/victoria-metrics', 'v1.0.0', 'sha256:a')
    return history_store_spec(image=image, restore=restore)


def test_a_field_dropped_from_a_resource_moves_its_mark() -> None:
    """A field a resource stops setting gives it another mark: a constraint off vmalert, a store without its restore.

    A free pod emits none of the fields its constraints would, and a store
    with no restore emits an empty list of init containers: both are shapes
    the defect skips.
    """
    chart = pinned('1.0.0')
    held = unmarked(stack_values(RELEASE, chart, restore=[]))
    constrained = VMALERT_CONSTRAINTS.pod_fields_json()
    spec = {name: value for name, value in held['vmalert']['spec'].items() if name not in constrained}
    free = {**held, 'vmalert': {**held['vmalert'], 'spec': spec}}
    restoring = [{'name': 'restore', 'image': 'example.invalid/restore:1'}]

    before, after = marks(marked_values(chart, held)), marks(marked_values(chart, free))
    assert before.keys() == after.keys()
    assert all(before[key] != after[key] for key in before)
    assert mark_of(marked_spec(chart, history(restoring))) != mark_of(marked_spec(chart, history([])))


def test_a_mark_moves_with_the_chart() -> None:
    """Another chart release renders through another operator, so it gives every resource another mark."""
    values = unmarked(stack_values(RELEASE, pinned('1.0.0'), restore=[]))
    spec = history([])

    first, bumped = pinned('1.0.0'), pinned('1.0.1')
    assert set(marks(marked_values(first, values)).values()).isdisjoint(marks(marked_values(bumped, values)).values())
    assert mark_of(marked_spec(first, spec)) != mark_of(marked_spec(bumped, spec))


def test_the_same_inputs_give_the_same_marks() -> None:
    """A run that changes nothing a resource is rendered from writes nothing to it."""
    chart = pinned('1.0.0')

    assert stack_values(RELEASE, chart, restore=[]) == stack_values(RELEASE, chart, restore=[])
    assert marked_spec(chart, history([])) == marked_spec(chart, history([]))


def test_the_layer_adds_the_mark_and_nothing_else() -> None:
    """Without its mark, what the layer hands on is what it was handed, a `managedMetadata` of the caller's kept."""
    chart = pinned('1.0.0')
    labelled = {'managedMetadata': {'labels': {'team': 'a'}, 'annotations': {'note': 'kept'}}}
    values = memory.merged(unmarked(stack_values(RELEASE, chart, restore=[])), {'vmsingle': {'spec': labelled}})
    spec = {**history([]), **labelled}

    assert unmarked(marked_values(chart, values)) == values
    assert unmarked_spec(marked_spec(chart, spec)) == spec
    assert unmarked_spec(marked_spec(chart, history([]))) == history([])


def test_a_spec_that_sets_the_mark_itself_is_refused() -> None:
    """The mark is the layer's alone, so a spec carrying one would have it overwritten."""
    spec = {'managedMetadata': {'annotations': {RENDERED_FROM: 'the caller'}}}

    with pytest.raises(ValueError, match=RENDERED_FROM):
        _ = marked_spec(pinned('1.0.0'), spec)


@pytest_asyncio.fixture(scope='module', loop_scope='module', name='applied')
async def applied_fixture() -> Run:
    """The whole program against a `physical` that has published every output."""
    return await applied()


#: The registration the program installs the stack chart under.
STACK = 'monitoring'


def test_every_resource_the_chart_renders_from_the_values_is_marked(applied: Run) -> None:
    """Each key the values configure that the chart renders a resource from is marked, and only a key whose kind takes the mark.

    The record `update_crds` keeps of the pinned chart's values names
    `<key>.spec` for every top-level key the chart renders a resource's spec
    from, and `<key>.spec.managedMetadata.annotations` where the record
    passes that resource's definition through. A key is configured where the
    values hold it and do not switch it off. A configured key left unmarked
    is a resource whose workload keeps a removed field; a marked key the
    record has no such path for is a rename, or a kind whose definition the
    record does not pass through, which asks for a decision.
    """
    values = applied.values(STACK)
    marked = set(marks(values))

    assert marked  # Not vacuous.
    assert unmarked_resources(values) == set()
    assert marked <= {key for key in rendered_keys() if f'{key}.spec.managedMetadata.annotations' in record_paths()}


def test_a_resource_the_values_switch_on_unmarked_is_found() -> None:
    """A key the chart renders a resource from, switched on in the values and left unmarked, is named."""
    values = stack_values(RELEASE, pinned('1.0.0'), restore=[])

    assert unmarked_resources({**values, 'vmauth': {'enabled': True}}) == {'vmauth'}


def record_paths() -> set[str]:
    """The paths the record `update_crds` keeps of the pinned stack chart's values."""
    written = sources.bundle_path(ROOT / 'Pulumi.yaml').parent / record.CHART_VALUES_FILE_NAME
    entry = json.loads(written.read_text())[f'{PIN_NAMESPACE}:{CHART_PIN}-{STACK_CHART}']
    return set(cast('list[str]', entry['paths']))


def rendered_keys() -> set[str]:
    """Each top-level key of the values whose `spec` the chart renders a resource from."""
    paths = record_paths()
    return {path.removesuffix('.spec') for path in paths if path.endswith('.spec') and path.count('.') == 1}


def unmarked_resources(values: Mapping[str, Any]) -> set[str]:
    """Each key the values configure, and the chart renders a resource from, that the values leave unmarked."""
    configured = {
        key
        for key, entry in values.items()
        if isinstance(entry, Mapping) and cast('Mapping[str, Any]', entry).get('enabled') is not False
    }
    return (rendered_keys() & configured) - set(marks(values))


def test_every_resource_the_component_declares_of_a_kind_that_takes_managed_metadata_is_marked(applied: Run) -> None:
    """Each object of the operator's group, at whichever of its versions, whose kind's definition has `spec.managedMetadata` carries the mark."""
    taking = {
        it['spec']['names']['kind']
        for it in definitions()
        if any('managedMetadata' in v['schema']['openAPIV3Schema']['properties']['spec'].get('properties', {})
               for v in it['spec']['versions'])
    }  # fmt: skip
    declared = [it for it in applied.monitor.declared if it.typ.startswith(f'kubernetes:{GROUP}/')]
    taken = [it for it in declared if it.typ.rsplit(':', 1)[1] in taking]

    assert taken  # Not vacuous: the stores the component declares are among them.
    assert [it.name for it in taken if mark_of(it.inputs.get('spec')) is None] == []
