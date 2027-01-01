"""Every application component in one run, and every client of the portal in it held to reaching the issuer.

The run declares every application component the installation defines, which
is derived from the package tree: each package directly under
`kluster.components.apps` that defines an application component, or a function
returning one, has a helper module `tests/apps_<package>.py`, whose
`declared()` declares the package's components with the rows, pins and
ciphertexts the package's test module `test_apps_<package>.py` shares from it.
A package whose helper or `declared()` is missing fails by name, and so does
one whose `declared()` leaves out a component the package defines, so a new
application joins the run from its own helper and needs no edit here. A client
of the portal is declared there with the portal's issuer and the census's
client (`sso_portal`).

What a pod carries for the claims it mounts is not read here: `pod`
(`kluster.components.apps.pod`) writes it, `test_apps_storage.py` holds that
function, and ruff refuses a claim's volume written past it.
"""

from __future__ import annotations

import importlib
import inspect
import pkgutil
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast, get_args

import component_census
import pytest
import pytest_asyncio
from k8s_base_installation import VERSIONS_CONFIG
from mock_monitor import Autonaming, Recorder, declaring, run_with
from sso_portal import ISSUER

from kluster import conventions
from kluster.components import apps
from kluster.components.apps.authelia import Authelia
from kluster.conventions.sso import Client
from kluster.lib.versions import set_pins
from putils import Component

DEPLOYMENT = 'kubernetes:apps/v1:Deployment'
NAMESPACE = 'kubernetes:core/v1:Namespace'
SERVICE = 'kubernetes:core/v1:Service'
HTTP_ROUTE = 'crds:gateway.networking.k8s.io/v1:HTTPRoute'
#: The type tokens of the application components, which `kluster.components.apps` defines.
APPS = 'kluster:apps:'

#: The function each application's helper module declares its components with.
FACTORY = 'declared'


@dataclass(frozen=True)
class Application:
    """One package under `kluster.components.apps` that defines an application component, and the helper module that declares it."""

    package: str
    defines: frozenset[type[Component]]
    """Every application component class the package defines, or a function of it returns."""
    module: str
    """The helper module under `tests/` that declares the package's components, `apps_<package>`."""
    factory: Callable[[], Sequence[Component]] | None
    """The module's `declared()`, or `None` where the module or the function is missing."""
    found: bool
    """Whether the helper module is there."""


def mentioned(annotation: object) -> set[object]:
    """Every type an annotation is built from, through unions and generics: `Authelia | None` and `tuple[Authelia, ...]` each mention `Authelia`."""
    if isinstance(annotation, list):  # a `Callable`'s parameters
        return {it for argument in cast('list[object]', annotation) for it in mentioned(argument)}
    return {annotation, *(it for argument in get_args(annotation) for it in mentioned(argument))}


def _package_of(module: str) -> str:
    """The package directly under `kluster.components.apps` that `module` is, or lies in."""
    package, _, _ = module.removeprefix(f'{apps.__name__}.').partition('.')
    assert module.startswith(f'{apps.__name__}.'), (
        f'{module} defines an application component outside any package under {apps.__name__}, '
        'so no helper module is named for it'
    )
    return package


def applications() -> list[Application]:
    """Every package under `kluster.components.apps` that defines an application component, or a function returning one."""
    application_classes = {
        cls
        for cls in component_census.components()
        if (token := component_census.stated(cls)) is not None and token.startswith(APPS)
    }
    defined: dict[str, set[type[Component]]] = {}
    for cls in application_classes:
        defined.setdefault(_package_of(cls.__module__), set()).add(cls)
    for found in pkgutil.walk_packages(apps.__path__, f'{apps.__name__}.'):
        module = importlib.import_module(found.name)
        for value in vars(module).values():
            if inspect.isfunction(value) and value.__module__ == module.__name__:
                returned = mentioned(inspect.get_annotations(value, eval_str=True).get('return'))
                for cls in application_classes & returned:
                    defined.setdefault(_package_of(module.__name__), set()).add(cls)

    listed: list[Application] = []
    for package, classes in sorted(defined.items()):
        name = f'apps_{package}'
        try:
            module = importlib.import_module(name)
        except ModuleNotFoundError as missing:
            if missing.name != name:
                raise
            listed.append(Application(package, frozenset(classes), name, None, found=False))
        else:
            factory = cast('Callable[[], Sequence[Component]] | None', getattr(module, FACTORY, None))
            listed.append(Application(package, frozenset(classes), name, factory, found=True))
    return listed


@dataclass(frozen=True)
class Declared:
    """One component the run declared: its namespaces, and the clients its routes serve."""

    name: str
    """Its URN."""
    namespaces: frozenset[str]
    """Every namespace a resource below it declares."""
    client: bool
    """Whether it is handed a client of the portal."""
    serves: frozenset[str]
    """The census's clients whose name a route in its namespaces serves."""


def handed_a_client(kind: type) -> bool:
    """Whether a parameter of the class's constructor takes a client of the portal, alone or within its annotation."""
    return any(Client in mentioned(it.annotation) for it in inspect.signature(kind, eval_str=True).parameters.values())


def _namespaces_below(monitor: Recorder, urn: str) -> frozenset[str]:
    """Every namespace a registration below the component at `urn` declares, through any chain of parents.

    A component that declares none runs in a namespace another declares, as
    seedwatch runs in qBittorrent's: it is read in the namespaces its own
    registrations are in.
    """

    def below(request: Any) -> bool:
        parent = request.parent
        while parent in monitor.registrations:
            if parent == urn:
                return True
            parent = monitor.registrations[parent].parent
        return False

    declared = frozenset(
        str(request.object['metadata']['name'])
        for request in monitor.registrations.values()
        if request.type == NAMESPACE and below(request)
    )
    if declared:
        return declared
    return frozenset(
        str(request.object['metadata']['namespace'])
        for request in monitor.registrations.values()
        if below(request) and 'metadata' in request.object and 'namespace' in request.object['metadata']
    )


def _served(monitor: Recorder, namespaces: frozenset[str]) -> frozenset[str]:
    """The census's clients whose name a route in `namespaces` serves."""
    hostnames = {
        name
        for it in monitor.of_type(HTTP_ROUTE)
        if it.inputs['metadata']['namespace'] in namespaces
        for name in it.inputs['spec'].get('hostnames', [])
    }
    return frozenset(client.name for client in conventions.sso.CLIENTS if f'{client.host}.{client.zone}' in hostnames)


async def _declared(monitor: Recorder, component: Component) -> Declared:
    """What the run reads of one component it declared: whether it takes a client off its class, the rest off its registrations."""
    urn = await component.urn.future()
    assert urn is not None
    namespaces = _namespaces_below(monitor, urn)
    return Declared(
        urn,
        namespaces,
        handed_a_client(type(component)),
        _served(monitor, namespaces),
    )


@dataclass(frozen=True)
class Program:
    """What the run declared: each application and the components its helper declared, each component, and the recorder."""

    applications: Mapping[Application, tuple[type[Component], ...]]
    """Each application, with the class of each component its `declared()` declared."""
    components: Sequence[Declared]
    monitor: Recorder


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def program() -> Program:
    """Every application component, each declared by its application's helper module, in one run."""
    monitor = await run_with(Autonaming(), stack='apps')
    set_pins(VERSIONS_CONFIG)
    declared: dict[Application, Sequence[Component]] = {}
    async with declaring():
        for application in applications():
            declared[application] = () if application.factory is None else application.factory()
    return Program(
        {application: tuple(type(it) for it in found) for application, found in declared.items()},
        [await _declared(monitor, it) for found in declared.values() for it in found],
        monitor,
    )


class _OptionalClient:
    def __init__(self, *, client: Client | None = None) -> None: ...


class _NoClient:
    def __init__(self, name: str, *, clients: tuple[str, ...] = ()) -> None: ...


@pytest.mark.parametrize(
    ('annotation', 'mentions'),
    [
        pytest.param(Authelia, True, id='the class'),
        pytest.param(Authelia | None, True, id='optional'),
        pytest.param(tuple[Authelia, ...], True, id='a tuple of them'),
        pytest.param(Sequence[Authelia] | None, True, id='nested'),
        pytest.param(Callable[[int], Authelia], True, id='a callable returning one'),
        pytest.param(tuple[str, ...], False, id='another type'),
    ],
)
def test_a_function_returning_an_application_component_in_any_shape_mentions_it(
    annotation: object, mentions: bool
) -> None:
    """A factory joins the run whatever shape its return annotation wraps the component in."""
    assert (Authelia in mentioned(annotation)) is mentions


@pytest.mark.parametrize(
    ('kind', 'handed'),
    [
        pytest.param(_OptionalClient, True, id='an optional client'),
        pytest.param(_NoClient, False, id='no client'),
    ],
)
def test_a_component_handed_a_client_in_any_shape_is_a_client(kind: type, handed: bool) -> None:
    """A component that may be handed a client is held to the relation of one, whatever its annotation wraps the client in."""
    assert handed_a_client(kind) is handed


def test_every_application_is_declared_by_its_helper_module(program: Program) -> None:
    """The run reaches an application only through `declared()` in its helper module, which declares every component the package defines.

    A package the run did not reach renders nowhere here, and the relation
    below would pass without it; so would a component that declares no
    namespace and has nothing in one, since the relation finds a component's
    routes by its namespaces.
    """
    missing = sorted(
        f'{application.package}: tests/{application.module}.py '
        + (f'defines no `{FACTORY}()`' if application.found else 'is missing')
        for application in program.applications
        if application.factory is None
    )
    left_out = sorted(
        f'{application.package}: `{application.module}.{FACTORY}()` declares no {kind.__name__}'
        for application, declared in program.applications.items()
        for kind in application.defines
        if kind not in declared
    )
    unplaced = sorted(it.name for it in program.components if not it.namespaces)

    assert program.applications
    assert not missing, missing
    assert not left_out, left_out
    assert not unplaced, unplaced


@dataclass(frozen=True)
class Pod:
    """One pod of a workload the run declared."""

    name: str
    namespace: str
    spec: Mapping[str, Any]
    labels: Mapping[str, str]
    """Its labels, which a Service selects it by."""


def pods(monitor: Recorder) -> Iterator[Pod]:
    """The pod of each Deployment the run declares, which is the workload every application serves its name from."""
    for it in monitor.of_type(DEPLOYMENT):
        metadata, template = it.inputs['metadata'], it.inputs['spec']['template']
        yield Pod(metadata['name'], metadata['namespace'], template['spec'], template['metadata']['labels'])


def answering(route: Mapping[str, Any], path: str) -> Mapping[str, Any]:
    """The rule of `route` that a request for `path` is under, the longest it matches, as the Gateway API ranks them; a rule with no match takes every path."""

    def under(rule: Mapping[str, Any]) -> int:
        prefixes = [it['path']['value'] for it in rule.get('matches', [])] or ['']
        return max((len(it) for it in prefixes if path == it or path.startswith(f'{it}/')), default=-1)

    found: Mapping[str, Any] = max(route['spec']['rules'], key=under)
    return found


def serving(monitor: Recorder, client: Client) -> list[Pod]:
    """Every pod the run declares that a browser is sent back to at `client`'s name: the pods a Service selects that a route on the name forwards one of its redirect paths to."""
    name = f'{client.host}.{client.zone}'
    backends = {
        (it.inputs['metadata']['namespace'], ref['name'])
        for it in monitor.of_type(HTTP_ROUTE)
        if name in it.inputs['spec'].get('hostnames', [])
        for path in client.paths
        for ref in answering(it.inputs, path).get('backendRefs', [])
    }
    selectors = [
        (it.inputs['metadata']['namespace'], cast('Mapping[str, str]', it.inputs['spec']['selector']))
        for it in monitor.of_type(SERVICE)
        if (it.inputs['metadata']['namespace'], it.inputs['metadata']['name']) in backends
    ]
    return [
        pod
        for pod in pods(monitor)
        if any(
            pod.namespace == namespace and selector.items() <= pod.labels.items() for namespace, selector in selectors
        )
    ]


def test_every_pod_that_serves_a_client_of_the_portal_reaches_the_issuers_name_at_the_issuers_addresses(
    program: Program,
) -> None:
    """The server a sign-in returns to calls the issuer by its public name, which no resolver a pod asks answers inside the cluster.

    A path of the name that another server answers is none of it. Read over
    every client of the census whose name a route of the run serves, so a
    component that serves a client and forgets the alias fails here whichever
    component it is. Each component handed a client serves one
    of the census's, at pods a route's Service selects: one declared with a
    client of its own would escape the alias it is held to.
    """
    served = {client.name: found for client in conventions.sso.CLIENTS if (found := serving(program.monitor, client))}
    aliased = {(str(address), (ISSUER.host,)) for address in ISSUER.addresses}
    handed = [it for it in program.components if it.client]

    assert ISSUER.addresses
    assert handed
    for component in handed:
        assert component.serves, component.name
        assert component.serves <= served.keys(), (component.name, sorted(component.serves - served.keys()))
    for name, found in served.items():
        for pod in found:
            aliases = {(it['ip'], tuple(it['hostnames'])) for it in pod.spec.get('hostAliases', [])}
            assert aliases == aliased, (name, pod.namespace, pod.name)
