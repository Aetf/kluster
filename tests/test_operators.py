"""The database, backup and GPU operators `k8s-base` installs, declared against mocks.

The program runs whole, against a `physical` that has published its addresses
(`k8s_base_installation`), and the cases read what it handed the provider:
CloudNativePG and its Barman Cloud plugin, VolSync and the volume snapshot
definitions it watches, NFD and the Intel GPU plugin (rfc-007 §8), the
namespaces each creates, the order they are installed
in (declarative/cluster-infra.md §1), the policy that holds the name, labels,
annotations and `inheritedMetadata` of a database drill's cluster to its
manifest, which the database operator declares, and what keeps the GPU plugin inert until the worker's GPU is bound.
NFD's worker and the GPU plugin run at the class the node exporter runs at;
the plugin's comes from a mutating admission policy, which the API server the
cluster runs applies here to DaemonSets the way the operator writes its own.
A VolSync mover runs at the held class, which a policy of the same kind sets
on the Job VolSync makes for it, applied here by the same API server.
The operator's serving certificate is held to a subject the chart gives it none
of, until the chart gives it one, and the plugin's object is replaced with its
image, until the operator rewrites a DaemonSet that stands.

Literals written here are upstream contracts: the charts' value names, the
label the GPU plugin chart's `NodeFeatureRule` sets. What the program derives
from a pin is held to that pin.
"""

from __future__ import annotations

import copy
import functools
import json
from collections.abc import Awaitable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import pinned_image
import pulumi
import pytest
import pytest_asyncio
import waiting
import yaml
from control_plane import CASE_TIMEOUT, READY_TIMEOUT, SERVER_PINS, ApiServer, running, typed
from k8s_base_installation import Run, applied

from kluster import conventions
from kluster.components import gpu
from kluster.components.apps import storage
from kluster.lib.versions import Versions, read_versions

pytestmark = pytest.mark.images(*SERVER_PINS)

CHART = 'kubernetes:helm.sh/v4:Chart'
NAMESPACE = 'kubernetes:core/v1:Namespace'
CONFIG_GROUP = 'kubernetes:yaml/v2:ConfigGroup'
ADMISSION_POLICY = 'kubernetes:admissionregistration.k8s.io/v1:ValidatingAdmissionPolicy'
ADMISSION_BINDING = 'kubernetes:admissionregistration.k8s.io/v1:ValidatingAdmissionPolicyBinding'
MUTATING_POLICY = 'kubernetes:admissionregistration.k8s.io/v1:MutatingAdmissionPolicy'
MUTATING_BINDING = 'kubernetes:admissionregistration.k8s.io/v1:MutatingAdmissionPolicyBinding'
PRIORITY_CLASS = 'kubernetes:scheduling.k8s.io/v1:PriorityClass'

#: The label the GPU plugin chart's `NodeFeatureRule` puts on a node with an
#: Intel display-class PCI device whose kernel has `i915` or `xe`
#: (`templates/gpu.yaml` of `intel-device-plugins-gpu` 0.37.3).
INTEL_GPU_NODE_LABEL = 'intel.feature.node.kubernetes.io/gpu'


def operators_daemonset(plugin: str) -> str:
    """The name the device-plugin operator gives the DaemonSet it creates for the `GpuDevicePlugin` named `plugin`.

    `NewDaemonSet` in its `pkg/controllers/gpu/controller.go` at v0.37.3
    suffixes the name of the DaemonSet in its embedded manifest,
    `intel-gpu-plugin`, with the plugin's name, joined by `-`.
    """
    return f'intel-gpu-plugin-{plugin}'


#: The logical name of each component the program declares, and of each chart.
CNPG = 'cloudnative-pg'
BARMAN_CLOUD = 'cloudnative-pg-barman-cloud'
VOLSYNC = 'volsync'
NFD = 'node-feature-discovery'
INTEL = 'intel-device-plugins'
INTEL_OPERATOR = 'intel-device-plugins-operator'
INTEL_GPU = 'intel-device-plugins-gpu'
CERT_MANAGER = 'cert-manager'
CILIUM = 'cilium'
SNAPSHOT_DEFINITIONS = 'snapshot-definitions'

#: Each chart, by its logical name, and the `versions:chart-<name>` pin it is
#: installed from.
PINS = {
    CNPG: 'cloudnative-pg',
    BARMAN_CLOUD: 'plugin-barman-cloud',
    VOLSYNC: 'volsync',
    NFD: 'node-feature-discovery',
    INTEL_OPERATOR: 'intel-device-plugins-operator',
    INTEL_GPU: 'intel-device-plugins-gpu',
}

POSTGRES_OPERATOR = 'kluster:postgres:PostgresOperator'
VOLSYNC_OPERATOR = 'kluster:backup:VolSync'
NODE_FEATURE_DISCOVERY = 'kluster:gpu:NodeFeatureDiscovery'
INTEL_GPU_PLUGIN = 'kluster:gpu:IntelGpuPlugin'
#: The monitoring stack's chart, whose node exporter is the per-node agent the
#: others are held to.
MONITORING_STACK = 'monitoring'


@pytest_asyncio.fixture(scope='module', loop_scope='module', name='applied')
async def applied_fixture() -> Run:
    """The whole program against a `physical` that has published every output."""
    return await applied()


# -- Each chart, from its pin -------------------------------------------------


@pytest.mark.parametrize(('chart', 'pin'), PINS.items(), ids=list(PINS))
def test_each_chart_is_installed_from_its_pin(applied: Run, chart: str, pin: str) -> None:
    """The reference and the version are the pin's; an HTTP repository's address is passed beside the name."""
    from k8s_base_installation import VERSIONS

    pinned = VERSIONS.chart[pin]
    inputs = applied.inputs(CHART, chart)

    assert (inputs['chart'], inputs['version']) == (pinned.reference, pinned.version)
    assert inputs.get('repositoryOpts', {}).get('repo') == (None if pinned.oci else pinned.repository)


# -- NFD ------------------------------------------------------------------------


def test_nfds_post_delete_cleanup_is_off(applied: Run) -> None:
    """The cleanup is a Helm hook, which `helm.v4.Chart` drops; it is switched off rather than left to vanish."""
    assert applied.values(NFD)['postDeleteCleanup'] is False


def node_exporters_class(applied: Run) -> str:
    """The class the node exporter runs at, which `tests/test_monitoring.py` holds above every pod the scheduler places."""
    return applied.values(MONITORING_STACK)['prometheus-node-exporter']['priorityClassName']


def test_nfds_worker_runs_at_the_class_the_node_exporter_runs_at(applied: Run) -> None:
    """Its DaemonSet keeps it on its node, so no pod placed there, a held one preempting included, may take its room."""
    assert applied.values(NFD)['worker']['priorityClassName'] == node_exporters_class(applied)


# -- The GPU plugin -------------------------------------------------------------


def test_the_gpu_plugin_runs_only_on_nodes_its_own_rule_labels(applied: Run) -> None:
    """Inert until the worker's GPU is bound: no node carries the label before, so its DaemonSet schedules nowhere.

    The rule is the chart's, evaluated by NFD; the selector is the label that
    rule sets, and nothing else.
    """
    values = applied.values(INTEL_GPU)

    assert values['nodeFeatureRule'] is True
    assert values['nodeSelector'] == {INTEL_GPU_NODE_LABEL: 'true'}


def test_the_device_plugin_operator_runs_the_gpus_controller_alone(applied: Run) -> None:
    """The operator manages every Intel device kind unless told which; this cluster has a GPU and nothing else."""
    assert applied.values(INTEL_OPERATOR)['manager']['devices'] == {'gpu': True}


# -- The device-plugin operator's serving certificate ---------------------------


def serving_certificate(**spec: Any) -> dict[str, Any]:
    """The operator's `Certificate` as its chart renders it (`templates/operator.yaml` at 0.37.3), with `spec` added."""
    service = 'inteldeviceplugins-webhook-service.inteldeviceplugins-system.svc'
    return {
        'apiVersion': 'cert-manager.io/v1',
        'kind': 'Certificate',
        'metadata': {'name': 'inteldeviceplugins-serving-cert', 'namespace': 'inteldeviceplugins-system'},
        'spec': {
            'dnsNames': [service, f'{service}.cluster.local'],
            'issuerRef': {'kind': 'Issuer', 'name': 'inteldeviceplugins-selfsigned-issuer'},
            'secretName': 'webhook-server-cert',
            **spec,
        },
    }


@dataclass(frozen=True)
class Transformed:
    """An object of a chart, as the transforms the program installs the chart with leave it."""

    props: Mapping[str, Any]
    opts: pulumi.ResourceOptions


def transformed(applied: Run, chart: str, rendered: Mapping[str, Any]) -> Transformed:
    """`rendered`, an object `chart` renders, through the transforms the program installs that chart with."""
    left = Transformed(rendered, pulumi.ResourceOptions())
    for transform in applied.monitor.transforms_of(chart, CHART):
        result = transform(
            pulumi.ResourceTransformArgs(
                custom=True,
                type_=f'kubernetes:{rendered["apiVersion"]}:{rendered["kind"]}',
                name=f'{chart}:{rendered["metadata"].get("name")}',
                props=left.props,
                opts=left.opts,
            )
        )
        assert not isinstance(result, Awaitable)
        if result is not None:
            left = Transformed(dict(result.props), result.opts)
    return left


def test_the_operators_serving_certificate_names_a_subject_and_is_otherwise_the_charts(applied: Run) -> None:
    """Its issuer is self-signed, so its issuer DN is its subject, which a common name fills (64 characters at most)."""
    rendered = serving_certificate()

    spec = transformed(applied, INTEL_OPERATOR, rendered).props['spec']

    assert 0 < len(spec.pop('commonName')) <= 64
    assert spec == rendered['spec']


@pytest.mark.parametrize(
    'named',
    [{'commonName': 'webhook'}, {'subject': {'organizations': ['intel']}}, {'literalSubject': 'CN=webhook'}],
    ids=['commonName', 'subject', 'literalSubject'],
)
def test_a_chart_that_names_its_certificates_subject_is_refused_while_the_layer_stands_in(
    applied: Run, named: dict[str, Any]
) -> None:
    """The layer's tripwire: the preview of the chart that no longer needs it fails, and the layer goes."""
    with pytest.raises(ValueError):
        _ = transformed(applied, INTEL_OPERATOR, serving_certificate(**named))


# -- The plugin made anew -------------------------------------------------------

#: What a reader of another release of the operator looks for in its source, and what each finding decides.
OPERATOR_TO_READ = """\
Read each passage in the release's source, then add the release to `OPERATOR_READ`, or remove `made_anew` with its layer.

-   Whether the operator still writes the plugin's resources and its `automountServiceAccountToken` only into a
    DaemonSet it makes: `pkg/controllers/gpu/controller.go`, `UpdateDaemonSet`, beside what the embedded manifest
    sets (`deployments/gpu_plugin/base/intel-gpu-plugin.yaml`). Once it writes them into one that stands, the layer
    goes.
-   Whether the DaemonSet still goes with the object: the owner reference of `createDaemonSet`,
    `pkg/controllers/reconciler.go`.
"""


def test_the_operators_chart_is_a_release_the_plugins_replacement_was_read_at() -> None:
    """A release that rewrites a DaemonSet that stands would leave the layer standing for nothing, unseen."""
    version = Versions(read_versions(pinned_image.ROOT / 'versions')).chart['intel-device-plugins-operator'].version

    assert version in gpu.OPERATOR_READ, (
        f'the Intel operator {version} is none of the releases read, {", ".join(gpu.OPERATOR_READ)}.\n{OPERATOR_TO_READ}'
    )


def test_the_plugins_object_is_replaced_when_its_image_changes_and_nothing_else_of_its_chart_is(applied: Run) -> None:
    """A new image comes with a whole DaemonSet, whose memory limit and mounts the operator writes only as it makes one."""
    versions = {'GpuDevicePlugin': 'deviceplugin.intel.com/v1', 'NodeFeatureRule': 'nfd.k8s-sigs.io/v1alpha1'}

    options = {
        kind: transformed(applied, INTEL_GPU, {'apiVersion': version, 'kind': kind, 'metadata': {}, 'spec': {}}).opts
        for kind, version in versions.items()
    }

    plugin, rule = options['GpuDevicePlugin'], options['NodeFeatureRule']
    assert (plugin.replace_on_changes, plugin.delete_before_replace) == (['spec.image'], True)
    assert (rule.replace_on_changes, rule.delete_before_replace) == (None, None)


# -- Namespaces ---------------------------------------------------------------


@pytest.mark.parametrize(
    ('chart', 'component'),
    [
        (CNPG, CNPG),
        (BARMAN_CLOUD, CNPG),
        (VOLSYNC, VOLSYNC),
        (NFD, NFD),
        (INTEL_OPERATOR, INTEL),
        (INTEL_GPU, INTEL),
    ],
    ids=list(PINS),
)
def test_each_chart_installs_into_the_namespace_its_component_creates(applied: Run, chart: str, component: str) -> None:
    """Behind it, so it exists first; the backup plugin shares the database operator's, the GPU plugin the operator's."""
    created = applied.inputs(NAMESPACE, f'{component}-namespace')['metadata']['name']

    assert applied.inputs(CHART, chart)['namespace'] == created
    assert applied.urn(NAMESPACE, f'{component}-namespace') in applied.dependencies(CHART, chart)


# -- Order --------------------------------------------------------------------


@pytest.mark.parametrize(
    ('component', 'after'),
    [
        (POSTGRES_OPERATOR, CERT_MANAGER),
        (VOLSYNC_OPERATOR, CERT_MANAGER),
        (NODE_FEATURE_DISCOVERY, CILIUM),
        (INTEL_GPU_PLUGIN, CERT_MANAGER),
        (INTEL_GPU_PLUGIN, NFD),
    ],
    ids=['database-cert-manager', 'backup-cert-manager', 'nfd-cilium', 'gpu-cert-manager', 'gpu-nfd'],
)
def test_every_child_is_installed_behind_what_its_component_is_ordered_after(
    applied: Run, component: str, after: str
) -> None:
    """The database and backup operators come after cert-manager (cluster-infra.md §1); NFD needs only the CNI.

    The GPU plugin's operator declares a cert-manager `Issuer` and
    `Certificate`, and its plugin chart NFD's `NodeFeatureRule`s. Held on every
    resource the component registers, since a component's own `depends_on`
    reaches none of its children; the chart is what the preceding entry
    installs.
    """
    children = applied.children(component)
    behind = applied.urn(CHART, after)

    assert children
    assert [(typ, name) for typ, name, dependencies in children if behind not in dependencies] == []


def test_volsync_is_installed_behind_the_snapshot_definitions_it_watches(applied: Run) -> None:
    """Its controller's caches wait on `VolumeSnapshot`, so a cluster that does not serve the kind never runs it.

    Held on every resource the component registers, as the order above is.
    """
    children = applied.children(VOLSYNC_OPERATOR)
    behind = applied.urn(CONFIG_GROUP, SNAPSHOT_DEFINITIONS)

    assert children
    assert [(typ, name) for typ, name, dependencies in children if behind not in dependencies] == []


@pytest.mark.parametrize(
    ('chart', 'after'),
    [(BARMAN_CLOUD, CNPG), (INTEL_GPU, INTEL_OPERATOR)],
    ids=['barman-cloud', 'gpu'],
)
def test_a_plugin_chart_is_installed_behind_its_operators(applied: Run, chart: str, after: str) -> None:
    """The backup plugin is the database operator's; the `GpuDevicePlugin` is the device-plugin operator's definition."""
    assert applied.urn(CHART, after) in applied.dependencies(CHART, chart)


# -- The drills' admission policy ----------------------------------------------


def test_the_database_operator_declares_the_drills_policy_and_its_binding_behind_its_chart(applied: Run) -> None:
    """Both are cluster-scoped, so `k8s-base`'s, and judge `Cluster`s, whose definition the operator's chart serves.

    What the policy admits is judged by the API server in
    `tests/test_apps_database.py`; here, that the program declares it at all,
    and its binding binds it.
    """
    children = {(typ, name): dependencies for typ, name, dependencies in applied.children(POSTGRES_OPERATOR)}
    (policy,) = (name for typ, name in children if typ == ADMISSION_POLICY)
    (binding,) = (name for typ, name in children if typ == ADMISSION_BINDING)
    behind = applied.urn(CHART, CNPG)

    assert behind in children[ADMISSION_POLICY, policy]
    assert behind in children[ADMISSION_BINDING, binding]
    assert (
        applied.inputs(ADMISSION_BINDING, binding)['spec']['policyName']
        == applied.inputs(ADMISSION_POLICY, policy)['metadata']['name']
    )


# -- The GPU plugin's class -----------------------------------------------------


def priority_policy(applied: Run, component: str) -> tuple[str, str]:
    """The logical names of the one mutating admission policy `component` declares, and of its binding."""
    children = applied.children(component)
    (policy,) = (name for typ, name, _ in children if typ == MUTATING_POLICY)
    (binding,) = (name for typ, name, _ in children if typ == MUTATING_BINDING)
    return policy, binding


def test_the_plugins_class_policy_matches_the_daemonset_the_operator_creates_for_the_programs_plugin(
    applied: Run,
) -> None:
    """The DaemonSet named after the chart's `GpuDevicePlugin`, in the namespace the operator runs in, on every write.

    The operator creates the plugin's DaemonSet in its own namespace, which is
    the one the plugin's chart installs into, and names it after the
    `GpuDevicePlugin` the chart declares (`operators_daemonset`).
    """
    policy, binding = priority_policy(applied, INTEL_GPU_PLUGIN)
    match = applied.inputs(MUTATING_POLICY, policy)['spec']['matchConstraints']
    (rule,) = match['resourceRules']

    assert rule['resourceNames'] == [operators_daemonset(applied.values(INTEL_GPU)['name'])]
    assert (rule['apiGroups'], rule['resources'], sorted(rule['operations'])) == (
        ['apps'],
        ['daemonsets'],
        ['CREATE', 'UPDATE'],
    )
    assert match['namespaceSelector'] == {
        'matchLabels': {'kubernetes.io/metadata.name': applied.inputs(CHART, INTEL_OPERATOR)['namespace']}
    }
    assert (
        applied.inputs(MUTATING_BINDING, binding)['spec']['policyName']
        == applied.inputs(MUTATING_POLICY, policy)['metadata']['name']
    )


#: The definitions the operator's chart serves, as the program installs them.
BUNDLE = Path(__file__).resolve().parents[1] / 'packages' / 'crds' / 'crds.yaml'
GPU_DEVICE_PLUGINS = 'gpudeviceplugins.deviceplugin.intel.com'


@functools.cache
def bundle() -> dict[str, dict[str, Any]]:
    """Every bundled definition by its name, as the cluster installs it; parsed once, since the text takes seconds."""
    documents = cast('Iterator[dict[str, Any]]', yaml.load_all(BUNDLE.read_text(), Loader=yaml.CSafeLoader))
    return {document['metadata']['name']: document for document in documents}


def properties(schema: Mapping[str, Any], path: tuple[str, ...] = ()) -> Iterator[tuple[str, ...]]:
    """The path of every property `schema` declares, at any depth, items of arrays included."""
    for key, below in schema.get('properties', {}).items():
        yield (*path, key)
        yield from properties(below, (*path, key))
    if isinstance(items := schema.get('items'), Mapping):
        yield from properties(cast('Mapping[str, Any]', items), path)


def priority_fields(definition: str) -> list[tuple[str, str]]:
    """Each field of the bundled `definition`'s spec named for a priority, by its version and its path."""
    return [
        (version['name'], '.'.join(path))
        for version in bundle()[definition]['spec']['versions']
        for path in properties(version['schema']['openAPIV3Schema']['properties']['spec'])
        if 'priorit' in path[-1].lower()
    ]


def test_no_gpu_device_plugin_names_a_priority_class_while_the_policy_stands_in() -> None:
    """The class policy's removal condition, red the day the operator's `GpuDevicePlugin` takes a class itself.

    Then `gpu_values` sets the class, and the policy and its binding go
    (`components.gpu.plugin_priority` names everything they take with them).
    """
    found = priority_fields(GPU_DEVICE_PLUGINS)

    assert found == [], f'{GPU_DEVICE_PLUGINS} now takes a priority class ({found}): remove the class policy'


def test_the_plugins_chart_is_installed_behind_the_policy_and_its_binding(applied: Run) -> None:
    """The operator creates the DaemonSet once the `GpuDevicePlugin` exists, so the policy is written to the API first.

    Writing it orders nothing about when the API server takes it in, which
    `components.gpu.plugin_priority` says.
    """
    policy, binding = priority_policy(applied, INTEL_GPU_PLUGIN)
    dependencies = applied.dependencies(CHART, INTEL_GPU)

    assert applied.urn(MUTATING_POLICY, policy) in dependencies
    assert applied.urn(MUTATING_BINDING, binding) in dependencies


# The policy is applied by the API server the cluster runs
# (`tests/control_plane.py`).

#: A namespace other than the operator's.
ELSEWHERE = 'elsewhere'
#: The label a container started here carries, the census of what a run left.
LABEL = 'kluster-test=test_operators'


def written(apiserver: ApiServer, verb: str, document: Mapping[str, Any]) -> dict[str, Any]:
    """`document` as admission leaves it for a `create` or a `replace`, nothing stored."""
    done = apiserver.written(verb, document)
    assert done.returncode == 0, done.stderr
    return cast('dict[str, Any]', json.loads(done.stdout))


def daemonset(name: str, namespace: str) -> dict[str, Any]:
    """A DaemonSet as the operator writes the plugin's: its embedded manifest's shape, naming no class."""
    labels = {'app': 'intel-gpu-plugin'}
    return {
        'apiVersion': 'apps/v1',
        'kind': 'DaemonSet',
        'metadata': {'name': name, 'namespace': namespace, 'labels': labels},
        'spec': {
            'selector': {'matchLabels': labels},
            'template': {
                'metadata': {'labels': labels},
                'spec': {'containers': [{'name': 'intel-gpu-plugin', 'image': 'registry.example.invalid/plugin:1'}]},
            },
        },
    }


def priority_class(document: Mapping[str, Any]) -> str | None:
    """The class the pod template of `document`, a DaemonSet or a Job, names."""
    return document['spec']['template']['spec'].get('priorityClassName')


def policy_documents(applied: Run, component: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """The mutating admission policy `component` declares, and its binding, as the API server takes them."""
    policy, binding = priority_policy(applied, component)
    group = 'admissionregistration.k8s.io/v1'
    return (
        typed(group, 'MutatingAdmissionPolicy', applied.inputs(MUTATING_POLICY, policy)),
        typed(group, 'MutatingAdmissionPolicyBinding', applied.inputs(MUTATING_BINDING, binding)),
    )


@dataclass(frozen=True)
class Plugin:
    """The API server holding the plugin's class policy, and where the operator writes the program's plugin."""

    apiserver: ApiServer
    name: str
    namespace: str


@pytest.fixture(scope='module')
def apiserver(tmp_path_factory: pytest.TempPathFactory) -> Iterator[ApiServer]:
    """The control plane's API server, for the cases of the GPU plugin's policy, on DaemonSets, and of the movers', on Jobs."""
    pinned_image.require_podman('the class policies are applied by the API server image the cluster runs')
    with running(LABEL, tmp_path_factory.mktemp('apiserver')) as server:
        _ = server.must('create', 'namespace', ELSEWHERE)
        yield server


@pytest.fixture(scope='module')
def plugin(applied: Run, apiserver: ApiServer) -> Plugin:
    """The API server holding the policy the program declares for the GPU plugin's class."""
    namespace = applied.inputs(CHART, INTEL_OPERATOR)['namespace']
    _ = apiserver.must('create', 'namespace', namespace)
    _ = apiserver.must('create', '-f', '-', document=policy_documents(applied, INTEL_GPU_PLUGIN))
    name = operators_daemonset(applied.values(INTEL_GPU)['name'])
    # The server takes in a policy behind its informers, so the first
    # writes can come before it applies; this is the first it mutates.
    _ = waiting.until(
        lambda: priority_class(written(apiserver, 'create', daemonset(name, namespace))) is not None,
        'the server applies the policy',
        within=READY_TIMEOUT,
    )
    return Plugin(apiserver, name, namespace)


@pytest.mark.timeout(CASE_TIMEOUT)
def test_the_operators_daemonset_is_created_at_the_class_the_node_exporter_runs_at(
    applied: Run, plugin: Plugin
) -> None:
    """The operator's first write of the plugin's DaemonSet names no class; the policy gives it the node exporter's."""
    created = written(plugin.apiserver, 'create', daemonset(plugin.name, plugin.namespace))

    assert priority_class(created) == node_exporters_class(applied)


@pytest.mark.timeout(CASE_TIMEOUT)
def test_an_update_of_the_operators_daemonset_keeps_the_class(applied: Run, plugin: Plugin) -> None:
    """The operator writes the whole DaemonSet back when the plugin's spec changes; a write that drops the class gets it again."""
    _ = plugin.apiserver.must('create', '-f', '-', document=daemonset(plugin.name, plugin.namespace))
    try:
        stored = cast('dict[str, Any]', json.loads(plugin.apiserver.must(
            'get', 'daemonset', plugin.name, '--namespace', plugin.namespace, '-o', 'json'
        )))  # fmt: skip
        del stored['spec']['template']['spec']['priorityClassName']

        assert priority_class(written(plugin.apiserver, 'replace', stored)) == node_exporters_class(applied)
    finally:
        _ = plugin.apiserver.must('delete', 'daemonset', plugin.name, '--namespace', plugin.namespace)


@pytest.mark.timeout(CASE_TIMEOUT)
@pytest.mark.parametrize(
    ('name', 'namespace'),
    [('intel-gpu-plugin-other', None), (None, ELSEWHERE)],
    ids=['another name in its namespace', 'its name in another namespace'],
)
def test_no_other_daemonset_is_given_the_class(plugin: Plugin, name: str | None, namespace: str | None) -> None:
    """The policy is a layer over the operator's one DaemonSet, and leaves every other DaemonSet as written."""
    created = written(plugin.apiserver, 'create', daemonset(name or plugin.name, namespace or plugin.namespace))

    assert priority_class(created) is None


# -- A mover's class -------------------------------------------------------------

#: The definitions the program asks VolSync for a mover by.
MOVED_BY = ('replicationsources.volsync.backube', 'replicationdestinations.volsync.backube')

#: The label VolSync puts on each mover's Job (`SetOwnedByVolSync` in its
#: `internal/controller/utils/labels.go` at v0.16.0).
MADE_BY_VOLSYNC = {'app.kubernetes.io/created-by': 'volsync'}
#: The kinds of mover the program asks for.
MOVERS = ('backup', 'restore')


def test_the_movers_class_policy_and_its_binding_are_declared_behind_the_class(applied: Run) -> None:
    """A mover's pods are refused while the class its Job names is absent, so the class is made first and deleted last."""
    policy, binding = priority_policy(applied, VOLSYNC_OPERATOR)
    (declared,) = applied.monitor.of_type(PRIORITY_CLASS)
    behind = applied.urn(PRIORITY_CLASS, declared.name)

    assert declared.inputs['metadata']['name'] == conventions.HELD_PRIORITY_CLASS
    assert behind in applied.dependencies(MUTATING_POLICY, policy)
    assert behind in applied.dependencies(MUTATING_BINDING, binding)


@pytest.mark.parametrize('definition', MOVED_BY)
def test_nothing_volsync_serves_names_a_movers_priority_class_while_the_policy_stands_in(definition: str) -> None:
    """The movers' class policy's removal condition, red the day VolSync's definitions take a class themselves.

    Then `components.apps.storage` sets the class on each source and
    destination, and the policy and its binding go
    (`components.backup.volsync` names everything they take with them).
    """
    found = priority_fields(definition)

    assert found == [], f'{definition} now takes a priority class ({found}): remove the class policy'


def job(mover: str, namespace: str, labels: Mapping[str, str]) -> dict[str, Any]:
    """The Job of the `mover` of a claim named `library`, as VolSync writes it but for its own label, which `labels` stands for.

    `ensureJob` of v0.16.0 writes it (`internal/controller/mover/restic/mover.go`).
    The policy is applied over the Job read whole through the API's schema,
    and a Job that cannot be read so is admitted without the class, so the
    shape is the whole one: the fields VolSync sets, with what
    `kluster.components.apps.storage` asks for of each mover. A restore's
    carries the affinity that has it run beside the workload's pod. The
    environment leaves out the optional variables the program's Secret does
    not hold.
    """
    source = mover == 'backup'
    name = 'volsync-src-library' if source else 'volsync-dst-library'
    secret = [
        {'name': key, 'valueFrom': {'secretKeyRef': {'name': 'library', 'key': key, 'optional': optional}}}
        for key, optional in (
            ('RESTIC_REPOSITORY', False),
            ('RESTIC_PASSWORD', False),
            ('AWS_ACCESS_KEY_ID', True),
            ('AWS_SECRET_ACCESS_KEY', True),
        )
    ]
    values = {
        'FORGET_OPTIONS': ' --keep-daily 7' if source else '--keep-last 1',
        'DATA_DIR': '/data',
        'RESTIC_CACHE_DIR': '/cache',
        'RESTORE_AS_OF': '',
        'SELECT_PREVIOUS': '0',
        'RESTORE_OPTIONS': '',
        'PRIVILEGED_MOVER': '0',
    }
    pod: dict[str, Any] = {
        'restartPolicy': 'Never',
        'serviceAccountName': name,
        'securityContext': {
            'runAsUser': 1000,
            'runAsGroup': 1000,
            'fsGroup': 1000,
            'fsGroupChangePolicy': 'OnRootMismatch',
            'runAsNonRoot': True,
            'seccompProfile': {'type': 'RuntimeDefault'},
        },
        'containers': [
            {
                'name': 'restic',
                'image': 'registry.example.invalid/mover:1',
                'command': ['/mover-restic/entry.sh'],
                'args': ['backup', 'prune'] if source else ['restore'],
                'env': [*({'name': key, 'value': value} for key, value in values.items()), *secret],
                'resources': storage.MOVER_RESOURCES.rendered(),
                'securityContext': {
                    'allowPrivilegeEscalation': False,
                    'capabilities': {'drop': ['ALL']},
                    'privileged': False,
                    'readOnlyRootFilesystem': True,
                },
                'volumeMounts': [
                    {'name': 'data', 'mountPath': '/data'},
                    {'name': 'cache', 'mountPath': '/cache'},
                    {'name': 'tempdir', 'mountPath': '/tmp'},
                ],
            }
        ],
        'volumes': [
            {
                'name': 'data',
                'persistentVolumeClaim': {
                    'claimName': f'volsync-library-{"src" if source else "dest"}',
                    'readOnly': False,
                },
            },
            {'name': 'cache', 'persistentVolumeClaim': {'claimName': f'{name}-cache'}},
            {'name': 'tempdir', 'emptyDir': {'medium': 'Memory'}},
        ],
    }
    if not source:
        beside = {
            'labelSelector': {'matchLabels': {storage.CLAIM_LABEL: 'library'}},
            'topologyKey': 'kubernetes.io/hostname',
        }
        pod['affinity'] = {'podAffinity': {'requiredDuringSchedulingIgnoredDuringExecution': [beside]}}
    owner = '5f0c0e4e-0f5c-4a57-9d2b-6f3f0c1f7a10'
    return {
        'apiVersion': 'batch/v1',
        'kind': 'Job',
        'metadata': {
            'name': name,
            'namespace': namespace,
            'labels': {**labels, 'volsync.backube/cleanup': owner},
            'ownerReferences': [
                {
                    'apiVersion': 'volsync.backube/v1alpha1',
                    'kind': 'ReplicationSource' if source else 'ReplicationDestination',
                    'name': 'library',
                    'uid': owner,
                    'controller': True,
                    'blockOwnerDeletion': True,
                }
            ],
        },
        'spec': {
            'backoffLimit': 8,
            'parallelism': 1,
            'template': {'metadata': {'name': name, 'labels': {**labels, storage.MOVER_LABEL: 'library'}}, 'spec': pod},
        },
    }


@pytest.fixture(scope='module')
def movers(applied: Run, apiserver: ApiServer) -> ApiServer:
    """The API server holding the held class and the policy that sets it, and the claims' namespace `media` beside `ELSEWHERE`."""
    _ = apiserver.must('create', 'namespace', 'media')
    (declared,) = applied.monitor.of_type(PRIORITY_CLASS)
    _ = apiserver.must('create', '-f', '-', document=typed('scheduling.k8s.io/v1', 'PriorityClass', declared.inputs))
    _ = apiserver.must('create', '-f', '-', document=policy_documents(applied, VOLSYNC_OPERATOR))
    # The server takes in a policy behind its informers, so the first
    # writes can come before it applies; this is the first it mutates.
    _ = waiting.until(
        lambda: priority_class(written(apiserver, 'create', job('backup', 'media', MADE_BY_VOLSYNC))) is not None,
        'the server applies the policy',
        within=READY_TIMEOUT,
    )
    return apiserver


@pytest.mark.timeout(CASE_TIMEOUT)
@pytest.mark.parametrize('mover', MOVERS)
def test_a_mover_of_every_kind_runs_at_the_held_class_in_any_namespace(movers: ApiServer, mover: str) -> None:
    """VolSync makes the Job in the claim's namespace, naming no class, and the class is all the policy changes of its pod."""
    unmatched = written(movers, 'create', job(mover, 'media', {}))['spec']['template']['spec']

    assert [
        written(movers, 'create', job(mover, namespace, MADE_BY_VOLSYNC))['spec']['template']['spec']
        for namespace in ('media', ELSEWHERE)
    ] == [{**unmatched, 'priorityClassName': conventions.HELD_PRIORITY_CLASS}] * 2


@pytest.mark.timeout(CASE_TIMEOUT)
def test_a_job_volsync_did_not_make_is_given_no_class(movers: ApiServer) -> None:
    """The label tells a mover's Job from every other, one that shares its name included."""
    other = job('restore', 'media', {'app.kubernetes.io/created-by': 'someone-else'})

    assert priority_class(written(movers, 'create', other)) is None


@pytest.mark.timeout(CASE_TIMEOUT)
def test_an_update_of_a_movers_job_made_before_the_policy_is_admitted(movers: ApiServer) -> None:
    """A Job's template cannot change, so a policy that set the class on an update would have the update refused.

    VolSync deletes a Job whose update is refused so, which would end the
    mover. The stored Job here names no class, as one made before the policy
    does, because it gains the label in the update alone.
    """
    unmatched = job('backup', 'media', {})
    name = unmatched['metadata']['name']
    _ = movers.must('create', '-f', '-', document=unmatched)
    try:
        stored = cast(
            'dict[str, Any]', json.loads(movers.must('get', 'job', name, '--namespace', 'media', '-o', 'json'))
        )
        assert priority_class(stored) is None
        stored['metadata']['labels'].update(MADE_BY_VOLSYNC)

        assert priority_class(written(movers, 'replace', stored)) is None
    finally:
        _ = movers.must('delete', 'job', name, '--namespace', 'media')


@pytest.mark.timeout(CASE_TIMEOUT)
def test_a_movers_job_the_policy_fails_on_is_admitted_as_volsync_wrote_it(applied: Run, movers: ApiServer) -> None:
    """A policy that fails costs a mover its class, never its Job, so no backup or restore stops for it.

    The policy here is the program's with an expression that fails on a Job
    without the annotation it reads, and a label of its own to match by, so
    that the program's own does not answer for it. A Job with the annotation
    shows the server has taken it in.
    """
    policy, binding = copy.deepcopy(policy_documents(applied, VOLSYNC_OPERATOR))
    label = {'kluster-test/policy': 'failing'}
    policy['metadata']['name'] = binding['metadata']['name'] = binding['spec']['policyName'] = 'failing'
    policy['spec']['matchConstraints']['objectSelector'] = {'matchLabels': label}
    (mutation,) = policy['spec']['mutations']
    literal = json.dumps(conventions.HELD_PRIORITY_CLASS)
    assert literal in mutation['applyConfiguration']['expression']
    mutation['applyConfiguration']['expression'] = mutation['applyConfiguration']['expression'].replace(
        literal, "object.metadata.annotations['class']"
    )
    evaluated = job('backup', 'media', label)
    evaluated['metadata']['annotations'] = {'class': conventions.HELD_PRIORITY_CLASS}
    _ = movers.must('create', '-f', '-', document=(policy, binding))
    _ = waiting.until(
        lambda: priority_class(written(movers, 'create', evaluated)) is not None,
        'the server applies the policy',
        within=READY_TIMEOUT,
    )

    assert priority_class(written(movers, 'create', job('backup', 'media', label))) is None
