"""The operators `k8s-base` installs that need no secret, declared against mocks.

The program runs whole, against a `physical` that has published its addresses
(`k8s_base_installation`), and the cases read what it handed the provider:
the sealing controller, cert-manager, local-path-provisioner and reloader
(rfc-007 §6.1, §8), the namespaces each creates, and the order they are
installed in (declarative/cluster-infra.md §1). The run's configuration is
what the stack file holds, every sealed value the stack declares sealed in,
and the rule every child's name keeps is held over that run.

Literals written here are upstream contracts: the name and namespace
`kubeseal` looks for the controller under, the charts' value names, the
provisioner's configuration format, and Kubernetes' own label and annotation
keys and Pod Security levels. What the program derives from a convention or a
pin is held to that convention or pin.

The namespace helper every one of those namespaces is created through is
held at the end, on its own.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
import yaml
from k8s_base_installation import AUTONAME_SUFFIX, Run, applied
from mock_monitor import Recorder, declaring, run_with
from renovate_text import as_python_spells_it, custom_manager, renovate_config

from kluster import conventions
from kluster.components import talos
from kluster.lib.k8s import LooserLevel, PodSecurity, namespace
from kluster.lib.versions import versions

ROOT = Path(__file__).resolve().parents[1]

CHART = 'kubernetes:helm.sh/v4:Chart'
NAMESPACE = 'kubernetes:core/v1:Namespace'
CONFIG_MAP = 'kubernetes:core/v1:ConfigMap'
DEPLOYMENT = 'kubernetes:apps/v1:Deployment'
STORAGE_CLASS = 'kubernetes:storage.k8s.io/v1:StorageClass'
SERVICE_ACCOUNT = 'kubernetes:core/v1:ServiceAccount'
ROLE = 'kubernetes:rbac.authorization.k8s.io/v1:Role'
ROLE_BINDING = 'kubernetes:rbac.authorization.k8s.io/v1:RoleBinding'
CLUSTER_ROLE = 'kubernetes:rbac.authorization.k8s.io/v1:ClusterRole'
CLUSTER_ROLE_BINDING = 'kubernetes:rbac.authorization.k8s.io/v1:ClusterRoleBinding'
SEALED_SECRET = 'crds:bitnami.com/v1alpha1:SealedSecret'

#: The name and namespace `kubeseal` fetches the controller's certificate from
#: unless told otherwise (`cmd/kubeseal/main.go` at v0.39.1, `controllerName`
#: and `controllerNs`).
KUBESEAL_CONTROLLER = ('sealed-secrets-controller', 'kube-system')

#: The label the Pod Security admission controller reads a namespace's level
#: from.
ENFORCE = 'pod-security.kubernetes.io/enforce'

#: The annotation that makes a StorageClass the cluster's default.
DEFAULT_CLASS = 'storageclass.kubernetes.io/is-default-class'

#: The provisioner's configuration key for "every node not listed by name".
EVERY_NODE = 'DEFAULT_PATH_FOR_NON_LISTED_NODES'

#: The provisioner's permissions as the release's own manifest grants them, rule
#: for rule (`deploy/local-path-storage.yaml` at v0.0.37,
#: https://github.com/rancher/local-path-provisioner/blob/v0.0.37/deploy/local-path-storage.yaml):
#: the helper pods it creates and deletes in its own namespace, and the
#: volumes it creates and deletes for the whole cluster.
RELEASE_ROLE_RULES = [
    {
        'apiGroups': [''],
        'resources': ['pods'],
        'verbs': ['get', 'list', 'watch', 'create', 'patch', 'update', 'delete'],
    },
]
RELEASE_CLUSTER_ROLE_RULES = [
    {
        'apiGroups': [''],
        'resources': ['nodes', 'persistentvolumeclaims', 'configmaps', 'pods', 'pods/log'],
        'verbs': ['get', 'list', 'watch'],
    },
    {
        'apiGroups': [''],
        'resources': ['persistentvolumes'],
        'verbs': ['get', 'list', 'watch', 'create', 'patch', 'update', 'delete'],
    },
    {'apiGroups': [''], 'resources': ['events'], 'verbs': ['create', 'patch']},
    {'apiGroups': ['storage.k8s.io'], 'resources': ['storageclasses'], 'verbs': ['get', 'list', 'watch']},
]

#: The logical name of each component the program declares, which its chart
#: or its objects carry.
SEALING = 'sealed-secrets'
CERT_MANAGER = 'cert-manager'
LOCAL_PATH = 'local-path'
RELOADER = 'reloader'
CILIUM = 'cilium'


def local_path_configuration(run: Run) -> dict[str, str]:
    """What the provisioner's ConfigMap holds: its configuration, the helper pod's template and its scripts."""
    return run.inputs(CONFIG_MAP, LOCAL_PATH)['data']


@pytest_asyncio.fixture(scope='module', loop_scope='module', name='applied')
async def applied_fixture() -> Run:
    """The whole program against a `physical` that has published every output, with what the stack file holds."""
    return await applied()


# -- Each chart, from its pin -------------------------------------------------


@pytest.mark.parametrize('chart', [SEALING, CERT_MANAGER, RELOADER])
def test_each_chart_is_installed_from_its_pin(applied: Run, chart: str) -> None:
    """The reference and the version are the pin's; an HTTP repository's address is passed beside the name."""
    pin = versions.chart[chart]
    inputs = applied.inputs(CHART, chart)

    assert (inputs['chart'], inputs['version']) == (pin.reference, pin.version)
    assert inputs.get('repositoryOpts', {}).get('repo') == (None if pin.oci else pin.repository)


# -- The sealing controller ---------------------------------------------------


def test_the_controller_is_named_and_placed_where_kubeseal_looks_for_it(applied: Run) -> None:
    """The chart's own name would be `sealed-secrets`, which `kubeseal` would not find without a flag."""
    inputs = applied.inputs(CHART, SEALING)

    assert (inputs['values']['fullnameOverride'], inputs['namespace']) == KUBESEAL_CONTROLLER


# -- cert-manager ---------------------------------------------------------------


def test_cert_managers_definitions_are_installed_and_its_start_up_check_is_off(applied: Run) -> None:
    """The definitions are behind a value, off by default; the start-up check is a hook `helm.v4.Chart` would drop."""
    values = applied.values(CERT_MANAGER)

    assert values['crds']['enabled'] is True
    assert values['startupapicheck']['enabled'] is False


# -- local-path-provisioner ------------------------------------------------------


def test_local_paths_configuration_hands_each_class_its_pool_on_every_node(applied: Run) -> None:
    """`local-path`'s volumes are under the user volume, each node volume's class's under the volume's mount.

    No class has a path outside its pool, and none is keyed by a node's name.
    """
    configuration = json.loads(local_path_configuration(applied)['config.json'])

    assert configuration['nodePathMap'] == []
    # Keyed by the class the component declares, at the path Talos mounts the
    # user volume its machine configuration declares.
    storage_class = applied.inputs(STORAGE_CLASS, LOCAL_PATH)['metadata']['name']
    mounted = conventions.node_volume_mount(talos.local_path_volume_document()['name'])
    node_volume_pools = {
        applied.inputs(STORAGE_CLASS, f'{LOCAL_PATH}-{row}')['metadata']['name']: conventions.node_volume_mount(row)
        for row in conventions.NODE_VOLUMES
    }
    assert configuration['storageClassConfigs'] == {
        klass: {'nodePathMap': [{'node': EVERY_NODE, 'paths': [path]}]}
        for klass, path in {storage_class: mounted, **node_volume_pools}.items()
    }


@pytest.mark.parametrize('row', sorted(conventions.NODE_VOLUMES))
def test_a_node_volumes_class_retains_names_each_claims_directory_and_hands_out_local_volumes(
    applied: Run, row: str
) -> None:
    """The class `conventions.node_volume_class` names, served by the same provisioner.

    Its data is preserved rather than backed up, so it is retained; a claim
    made again under its name finds its directory; and its volumes are
    `local`, whose path the kubelet checks at every start. The volume type is
    read off the class's annotations and the pattern off its parameters at the
    pinned release, so each in the other place is ignored.
    """
    storage_class = applied.inputs(STORAGE_CLASS, f'{LOCAL_PATH}-{row}')

    assert storage_class['metadata']['name'] == conventions.node_volume_class(row)
    assert storage_class['provisioner'] == applied.inputs(STORAGE_CLASS, LOCAL_PATH)['provisioner']
    assert storage_class['reclaimPolicy'] == 'Retain'
    assert storage_class['volumeBindingMode'] == 'WaitForFirstConsumer'
    assert storage_class['parameters'].keys() == {'pathPattern'}
    # The provisioner refuses every claim of a class whose rendered path does
    # not start with the claim's namespace and name (`provisioner.go` at
    # v0.0.37, the `pathPattern` check).
    rendered = re.sub(
        r'{{\s*\.PVC\.(\w+)\s*}}',
        lambda field: {'Namespace': 'some-namespace', 'Name': 'some-claim'}[field.group(1)],
        storage_class['parameters']['pathPattern'],
    )
    assert rendered.startswith('some-namespace/some-claim/')
    assert storage_class['metadata']['annotations'] == {'defaultVolumeType': 'local'}


def _admits(topologies: list[dict[str, Any]], labels: dict[str, str]) -> bool:
    """Whether a node with `labels` satisfies a class's `allowedTopologies`, as the scheduler decides it.

    Kubernetes' `MatchTopologySelectorTerms` (`pkg/apis/core/v1/helper`): no
    terms admit every node; otherwise a node is admitted by any term all of
    whose expressions it satisfies, an expression by the node's value of its
    key being one of its values, and a term without expressions admits none.
    """
    return not topologies or any(
        term.get('matchLabelExpressions')
        and all(labels.get(it['key']) in it['values'] for it in term['matchLabelExpressions'])
        for term in topologies
    )


@pytest.mark.parametrize('row', sorted(conventions.NODE_VOLUMES))
def test_a_node_volumes_class_admits_the_node_carrying_it_and_no_other(applied: Run, row: str) -> None:
    """The scheduler places a consumer of the class only on the node its machine configuration labels with the row.

    Every other node is dropped from the consumer's candidates, so a consumer
    that selects no node lands on the volume's node, and one that selects
    another node is unschedulable rather than placed where nothing mounts the
    volume. The labels are those the Talos configuration gives the volume's
    node, a node carrying another volume and a node carrying none.
    """
    topologies = applied.inputs(STORAGE_CLASS, f'{LOCAL_PATH}-{row}').get('allowedTopologies', [])

    def labels(volume: str) -> dict[str, str]:
        return talos.node_volume_label_patch(volume)['machine']['nodeLabels']

    assert _admits(topologies, labels(row))
    assert not _admits(topologies, labels(f'not-{row}'))
    assert not _admits(topologies, {})


def test_local_path_is_the_default_class_hands_out_local_volumes_reclaims_delete_and_binds_on_scheduling(
    applied: Run,
) -> None:
    """The class the configuration names, served by the provisioner the Deployment runs.

    Its volumes are `local`, which the kubelet gives to the `fsGroup` of the
    pod that mounts them; the type is read off the class's annotations at the
    pinned release.
    """
    storage_class = applied.inputs(STORAGE_CLASS, LOCAL_PATH)

    assert storage_class['metadata']['annotations'] == {DEFAULT_CLASS: 'true', 'defaultVolumeType': 'local'}
    assert storage_class['reclaimPolicy'] == 'Delete'
    assert storage_class['volumeBindingMode'] == 'WaitForFirstConsumer'
    # The release's default provisioner name, which the Deployment sets no other.
    (container,) = applied.inputs(DEPLOYMENT, LOCAL_PATH)['spec']['template']['spec']['containers']
    assert storage_class['provisioner'] == 'rancher.io/local-path'
    assert '--provisioner-name' not in container['command']
    assert 'PROVISIONER_NAME' not in {variable['name'] for variable in container['env']}


def test_both_local_path_images_come_from_their_pins(applied: Run) -> None:
    """The provisioner's image is its container's, and the helper's is the helper pod template's."""
    (container,) = applied.inputs(DEPLOYMENT, LOCAL_PATH)['spec']['template']['spec']['containers']
    helper = yaml.safe_load(local_path_configuration(applied)['helperPod.yaml'])

    assert container['image'] == str(versions.image['local-path-provisioner'])
    assert [it['image'] for it in helper['spec']['containers']] == [str(versions.image['local-path-helper'])]


def test_the_provisioner_reads_the_configmap_the_component_declares(applied: Run) -> None:
    """Named by the provider, so the Deployment takes the name from the ConfigMap rather than spelling one."""
    (container,) = applied.inputs(DEPLOYMENT, LOCAL_PATH)['spec']['template']['spec']['containers']
    command = container['command']
    configmap = applied.monitor.inputs_of(LOCAL_PATH, CONFIG_MAP)

    assert command[command.index('--configmap-name') + 1] == f'{LOCAL_PATH}-{AUTONAME_SUFFIX}'
    assert 'name' not in configmap['metadata']
    assert {'setup', 'teardown'} <= local_path_configuration(applied).keys()


def test_the_helper_pods_run_under_the_account_the_component_declares(applied: Run) -> None:
    """The provisioner sets the account it is told on every helper pod, and its default names none that exists.

    So the name is read off the provisioner's own pod, whose account is the
    one declared beside it.
    """
    account = applied.inputs(SERVICE_ACCOUNT, LOCAL_PATH)['metadata']
    pod = applied.inputs(DEPLOYMENT, LOCAL_PATH)['spec']['template']['spec']
    (container,) = pod['containers']
    told = {variable['name']: variable for variable in container['env']}['SERVICE_ACCOUNT_NAME']

    assert told == {'name': 'SERVICE_ACCOUNT_NAME', 'valueFrom': {'fieldRef': {'fieldPath': 'spec.serviceAccountName'}}}
    assert pod['serviceAccountName'] == account['name']
    (namespace,) = [
        it.inputs['metadata']['name'] for it in applied.monitor.of_type(NAMESPACE) if it.name.startswith(LOCAL_PATH)
    ]
    assert account['namespace'] == namespace


@pytest.mark.parametrize(
    ('binding', 'role', 'rules'),
    [(ROLE_BINDING, ROLE, RELEASE_ROLE_RULES), (CLUSTER_ROLE_BINDING, CLUSTER_ROLE, RELEASE_CLUSTER_ROLE_RULES)],
    ids=['helper-pods', 'volumes'],
)
def test_the_account_is_granted_the_releases_permissions(
    applied: Run, binding: str, role: str, rules: list[dict[str, list[str]]]
) -> None:
    """Each role carries the release's rules and is bound to the provisioner's account, and to nothing else."""
    account = applied.inputs(SERVICE_ACCOUNT, LOCAL_PATH)['metadata']
    granted = applied.inputs(role, LOCAL_PATH)
    bound = applied.inputs(binding, LOCAL_PATH)
    kind = role.rsplit(':', 1)[-1]

    assert granted['rules'] == rules
    assert bound['roleRef'] == {
        'apiGroup': 'rbac.authorization.k8s.io',
        'kind': kind,
        'name': granted['metadata']['name'],
    }
    assert bound['subjects'] == [{'kind': 'ServiceAccount', 'name': account['name'], 'namespace': account['namespace']}]


#: The image manager's pattern, as renovate reads it: the dependency
#: is the reference before the tag, the version the tag.
IMAGE_MATCH_STRING = (
    r'versions:image-[\w-]+:\s*(?<depName>\S+?):(?<currentValue>[^\s:@/]+)@(?<currentDigest>sha256:[0-9a-f]{64})'
)


def test_the_provisioners_patches_are_named_by_a_rule_of_its_own() -> None:
    """Every provisioner release is `v0.0.N`, a patch to docker versioning, and one rule names the provisioner alone.

    The rule names the dependency the image manager reads off the pin's line,
    matches patch updates and nothing else, and names no other dependency: an
    image whose releases are patches is named by a rule of its own, and a pin
    no such rule names keeps its patches folded into its minors. Whether
    renovate proposes the next release, which turns on how it merges that
    rule with the global `patch` object, is
    `test_versions.py::test_renovate_offers_the_next_release_of_every_image_pin`.
    """
    config = renovate_config()
    pin = re.search(r'^\s*versions:image-local-path-provisioner:.*$', (ROOT / 'Pulumi.yaml').read_text(), re.MULTILINE)
    assert pin is not None
    read = as_python_spells_it(IMAGE_MATCH_STRING).search(pin[0])
    assert read is not None
    rules = [rule for rule in config['packageRules'] if read['depName'] in rule.get('matchDepNames', [])]

    _ = custom_manager(config, IMAGE_MATCH_STRING)
    assert re.fullmatch(r'v0\.0\.\d+', read['currentValue'])
    assert len(rules) == 1
    (rule,) = rules
    assert rule['matchDepNames'] == [read['depName']]
    assert rule.get('matchUpdateTypes') == ['patch']


# -- reloader -----------------------------------------------------------------


def test_reloaders_container_drops_every_capability_and_refuses_privilege_escalation(applied: Run) -> None:
    """What `restricted` asks of a container, which the chart leaves empty, on the chart's read-only root."""
    values = applied.values(RELOADER)['reloader']

    assert values['deployment']['containerSecurityContext'] == {
        'allowPrivilegeEscalation': False,
        'capabilities': {'drop': ['ALL']},
    }
    assert values['readOnlyRootFileSystem'] is True


# -- Namespaces ---------------------------------------------------------------


@pytest.mark.parametrize('chart', [CERT_MANAGER, RELOADER])
def test_each_chart_installs_into_the_namespace_its_component_creates(applied: Run, chart: str) -> None:
    """Into the namespace that states the level, and behind it, so the namespace exists before the chart's objects."""
    created = applied.inputs(NAMESPACE, f'{chart}-namespace')['metadata']['name']

    assert applied.inputs(CHART, chart)['namespace'] == created
    assert applied.urn(NAMESPACE, f'{chart}-namespace') in applied.dependencies(CHART, chart)


def test_the_sealing_controller_creates_no_namespace(applied: Run) -> None:
    """`kube-system` is under Talos' Pod Security exemption, and nobody else's to create."""
    assert 'kube-system' not in {it.inputs['metadata']['name'] for it in applied.monitor.of_type(NAMESPACE)}


# -- Order --------------------------------------------------------------------


def _behind(run: Run, urn: str) -> set[str]:
    """Every resource `urn` waits for, through the dependencies of what it depends on."""
    registrations = run.monitor.registrations
    reached: set[str] = set()
    frontier = list(registrations[urn].dependencies)
    while frontier:
        dependency = frontier.pop()
        if dependency in reached:
            continue
        reached.add(dependency)
        if dependency in registrations:
            frontier.extend(registrations[dependency].dependencies)
    return reached


def test_every_child_of_every_component_is_installed_behind_the_cni(applied: Run) -> None:
    """Nothing schedules before the CNI (cluster-infra.md §1).

    Held on every resource each component registers, since a component's own
    `depends_on` reaches none of its children, and through the chain the
    standing set is installed in: a component ordered after another waits for
    the CNI by way of it.
    """
    registrations = applied.monitor.registrations
    cni = applied.urn(CHART, CILIUM)
    components = [
        urn
        for urn, request in registrations.items()
        if request.type.startswith('kluster:') and urn != registrations[cni].parent
    ]

    assert components
    for component in components:
        children = [urn for urn, request in registrations.items() if request.parent == component]
        assert children, component
        assert [urn for urn in children if cni not in _behind(applied, urn)] == []


def test_cert_managers_children_are_installed_behind_the_sealing_controller(applied: Run) -> None:
    """Its solver credential is a sealed value, which only the controller can open (cluster-infra.md §1)."""
    registrations = applied.monitor.registrations
    parent = registrations[applied.urn(CHART, CERT_MANAGER)].parent
    children = [urn for urn, request in registrations.items() if request.parent == parent]
    sealing = applied.urn(CHART, SEALING)

    assert children
    assert [urn for urn in children if sealing not in _behind(applied, urn)] == []


@pytest.mark.parametrize('binding', [ROLE_BINDING, CLUSTER_ROLE_BINDING], ids=['helper-pods', 'volumes'])
def test_the_provisioner_is_created_behind_each_of_its_bindings(applied: Run, binding: str) -> None:
    """It needs its permissions from its first API call, and names neither binding, so it is declared behind both."""
    assert applied.urn(binding, LOCAL_PATH) in applied.dependencies(DEPLOYMENT, LOCAL_PATH)


def test_every_child_carries_its_components_name(applied: Run) -> None:
    """The SealedSecrets are children too."""
    assert applied.monitor.of_type(SEALED_SECRET)
    assert applied.monitor.children_not_named_for_their_component() == {}


# -- The namespace helper ------------------------------------------------------


@pytest.mark.asyncio
async def test_a_namespace_enforces_restricted_unless_it_declares_a_looser_level() -> None:
    """The level is the admission controller's label, with the value it reads, and the namespace keeps its name.

    A namespace that names no exception is held to `restricted`. The exception
    is the level furthest from it: every looser level takes the same path to
    the label, and a helper that wrote `restricted` whatever it was handed
    would pass for the default itself.
    """
    monitor = await run_with(Recorder(), stack='test')
    async with declaring():
        _ = namespace('plain-namespace', name='plain')
        _ = namespace(
            'loose-namespace',
            name='loose',
            looser=LooserLevel(level=PodSecurity.PRIVILEGED, reason='a stand-in for what the pods need of the host'),
        )

    assert monitor.inputs_of('plain-namespace', NAMESPACE)['metadata'] == {
        'name': 'plain',
        'labels': {ENFORCE: 'restricted'},
    }
    assert monitor.inputs_of('loose-namespace', NAMESPACE)['metadata'] == {
        'name': 'loose',
        'labels': {ENFORCE: 'privileged'},
    }


def test_the_levels_are_the_pod_security_standards_own() -> None:
    """The admission controller refuses a label whose value is not one of its levels."""
    assert {level.value for level in PodSecurity} == {'privileged', 'baseline', 'restricted'}
