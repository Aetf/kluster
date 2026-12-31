"""The operators `k8s-base` installs that need no secret, declared against mocks.

The program runs whole, against a `physical` that has published its addresses
(`k8s_base_installation`), and the cases read what it handed the provider:
the sealing controller, cert-manager, reloader and the runner controller
(rfc-007 §6.1, §8), the namespaces each creates, and the order they are
installed in (declarative/cluster-infra.md §1). The run's configuration is
what the stack file holds, every sealed value the stack declares sealed in,
and the rule every child's name keeps is held over that run.

Literals written here are upstream contracts: the name and namespace
`kubeseal` looks for the controller under, the charts' value names, and
Kubernetes' own label keys and Pod Security levels. What the program derives
from a pin is held to that pin.

The namespace helper every one of those namespaces is created through is
held at the end, on its own.
"""

from __future__ import annotations

import pytest
import pytest_asyncio
from k8s_base_installation import VERSIONS, Run, applied
from mock_monitor import Recorder, declaring, run_with

from kluster.lib.k8s import LooserLevel, PodSecurity, namespace

CHART = 'kubernetes:helm.sh/v4:Chart'
NAMESPACE = 'kubernetes:core/v1:Namespace'
SEALED_SECRET = 'crds:bitnami.com/v1alpha1:SealedSecret'

#: The name and namespace `kubeseal` fetches the controller's certificate from
#: unless told otherwise (`cmd/kubeseal/main.go` at v0.41.2, `controllerName`
#: and `controllerNs`).
KUBESEAL_CONTROLLER = ('sealed-secrets-controller', 'kube-system')

#: The label the Pod Security admission controller reads a namespace's level
#: from.
ENFORCE = 'pod-security.kubernetes.io/enforce'

#: The logical name of each component the program declares, which its chart
#: or its objects carry.
SEALING = 'sealed-secrets'
CERT_MANAGER = 'cert-manager'
RELOADER = 'reloader'
RUNNER_CONTROLLER = 'actions-runner-controller'
CILIUM = 'cilium'


@pytest_asyncio.fixture(scope='module', loop_scope='module', name='applied')
async def applied_fixture() -> Run:
    """The whole program against a `physical` that has published every output, with what the stack file holds."""
    return await applied()


# -- Each chart, from its pin -------------------------------------------------


@pytest.mark.parametrize(
    ('chart', 'pinned'),
    [
        (SEALING, 'sealed-secrets'),
        (CERT_MANAGER, 'cert-manager'),
        (RELOADER, 'reloader'),
        (RUNNER_CONTROLLER, 'gha-runner-scale-set-controller'),
    ],
)
def test_each_chart_is_installed_from_its_pin(applied: Run, chart: str, pinned: str) -> None:
    """The reference and the version are the pin's; an HTTP repository's address is passed beside the name."""
    pin = VERSIONS.chart[pinned]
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


@pytest.mark.parametrize('chart', [CERT_MANAGER, RELOADER, RUNNER_CONTROLLER])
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
