"""The `k8s-base` and `apps` programs, declared against mocks.

What is held here is where each program's providers' credentials come from --
the kubeconfig and the zones token, both out of the stack's own configuration,
the kubeconfig read so that anything but a kubeconfig stops the run -- what
each reads across a StackReference, read so that anything but the machine fact
it names stops the run, that each reads every sealed value its stack holds
through the read that refuses an absent one, that what `apps` reads reaches
the applications it wires, that no route either declares serves a gated name
without its gate, that the discovery server it wires admits the syncthing
instance it wires, and that each committed stack file turns a missed provider
into an error. What `k8s-base` installs is `test_cilium.py`'s and
`test_standing_set.py`'s; what an application's component declares is
`test_apps.py`'s.

Every run here is under the parent backstop `kluster.main` installs before a
real run declares anything, so a resource the program leaves unparented fails
the run here rather than in `pulumi preview`.
"""

import json
import xml.etree.ElementTree as ET
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.parse import urlsplit

import invented_hosts
import pulumi
import pytest
import pytest_asyncio
from client_kubeconfig import KUBECONFIG
from committed_stack_files import StackFiles
from k8s_base_installation import (
    PORTED,
    PUBLISHED,
    VERSIONS_CONFIG,
    Physical,
    ending_at,
    release_assets,
    sealed_values,
)
from mock_monitor import declaring, run_under_backstop
from pulumi.output import UNKNOWN
from pulumi.runtime.rpc import UNKNOWN as UNKNOWN_SENTINEL
from referenced_stack import reading_back

from kluster import conventions, stacks
from kluster.components.apps import stdiscosrv as stdiscosrv_app
from kluster.components.apps import syncthing as syncthing_app
from kluster.components.apps.exposure import PORTAL
from kluster.components.monitoring import grafana
from kluster.conventions.routes import (
    PROXIED,
    REWRITE,
    Apex,
    Gate,
    Held,
    Passthrough,
    PortRedirect,
    Route,
    Ungated,
)
from kluster.lib.k8s import KUBECONFIG_KEY, Ciphertext, PortedSecret, sealed_ciphertext
from kluster.lib.stack_addresses import UnusableAddressOutput
from kluster.stacks import apps, k8s_base

#: A stand-in for the zones token, which says what it is if it ever reaches a
#: diff.
ZONES_TOKEN = 'a-fake-zones-token-that-opens-nothing'

KUBERNETES_PROVIDER = 'pulumi:providers:kubernetes'
CLOUDFLARE_PROVIDER = 'pulumi:providers:cloudflare'
DEPLOYMENT = 'kubernetes:apps/v1:Deployment'
CONFIG_MAP = 'kubernetes:core/v1:ConfigMap'
SEALED_SECRET = 'crds:bitnami.com/v1alpha1:SealedSecret'
POLICY = 'crds:cilium.io/v2:CiliumNetworkPolicy'
HTTP_ROUTE = 'crds:gateway.networking.k8s.io/v1:HTTPRoute'
GRANT = 'crds:gateway.networking.k8s.io/v1:ReferenceGrant'
GATEWAY = 'crds:gateway.networking.k8s.io/v1:Gateway'

#: The prefix every provider resource's type carries; what follows it is the
#: package the provider serves.
PROVIDER_PREFIX = 'pulumi:providers:'

#: The outputs of `physical` the `internet` pool and its raw ports' fronts are
#: made of (rfc-007 §4.4, rfc-008 §4.1): `k8s-base` and `apps` read them across
#: a StackReference.
POOL_OUTPUTS = frozenset(
    {
        conventions.PHYSICAL_OUTPUTS.node_private_ips,
        conventions.PHYSICAL_OUTPUTS.node_guas,
        conventions.PHYSICAL_OUTPUTS.cluster_endpoint,
        conventions.PHYSICAL_OUTPUTS.cluster_endpoint_v6,
    }
)

#: Type prefixes that name no provider package: the engine's own (the stack,
#: every provider resource), the dynamic resources' (whose default provider
#: must stay enabled -- rfc-002 §8.1), and this repository's components, which
#: no provider serves.
NOT_PACKAGES = frozenset({'pulumi', 'pulumi-python', 'kluster'})

#: The checkout this file sits in, where the stack files are committed.
CHECKOUT = Path(__file__).resolve().parents[1]


def _extensions() -> dict[str, str]:
    """Extension package → the provider that serves it, read off each generated SDK's plugin record.

    The record is the SDK generator's, so a package added under `sdks/` is
    counted under the provider it says serves it without anyone listing it.
    """
    served: dict[str, str] = {}
    for record in sorted((CHECKOUT / 'sdks').glob('*/pulumi_*/pulumi-plugin.json')):
        plugin = json.loads(record.read_text())
        extension = plugin.get('extensionParameterization')
        if extension is not None:
            served[extension['name']] = plugin['name']
    return served


#: Extension package → the provider that serves it: the CRD SDK's `crds`,
#: which the `kubernetes` provider serves.
EXTENSIONS = _extensions()

#: What each program reads across a StackReference, by stack: the pools'
#: outputs; and for `k8s-base`, the volumes' and the VNICs' OCIDs the pull of
#: OCI's volume and VNIC series is configured with.
READS: dict[str, frozenset[str]] = {
    conventions.STACK_NAMES.k8s_base: POOL_OUTPUTS
    | {
        conventions.PHYSICAL_OUTPUTS.volume_ids,
        conventions.PHYSICAL_OUTPUTS.vnic_ids,
    },
    conventions.STACK_NAMES.apps: POOL_OUTPUTS,
}

#: Stack name → the program it runs, asked of the dispatch, so a case
#: parametrized over it asks about the program `pulumi up -s <name>` runs.
PROGRAMS: dict[str, Callable[[], Awaitable[None]]] = {
    name: stacks.program(name) for name in (conventions.STACK_NAMES.k8s_base, conventions.STACK_NAMES.apps)
}

#: Stack name → the module its program is in, and the first component that
#: program declares, by which it has read every output of another stack that it
#: hands more than one of them and has built its Kubernetes provider.
MODULES: dict[str, ModuleType] = {conventions.STACK_NAMES.k8s_base: k8s_base, conventions.STACK_NAMES.apps: apps}
FIRST_COMPONENT: dict[str, str] = {conventions.STACK_NAMES.k8s_base: 'Cilium', conventions.STACK_NAMES.apps: 'Authelia'}

#: A configured kubeconfig that is present and no kubeconfig, and the part of
#: the refusal that names it.
UNUSABLE: dict[str, tuple[str, str]] = {
    'empty': ('', 'a blank string'),
    'blank': (' \n', 'a blank string'),
    # The unknown sentinel a targeted apply of `physical` exports, as a copy
    # of that output would carry it: an ordinary string.
    'sentinel': (UNKNOWN_SENTINEL, 'unknown sentinel'),
}

#: The command a refusal sends the operator to, which fills the key: the
#: copy, confined to that key's row, as `filled_by` reads it.
FILLED_BY = ('derived', 'sync', KUBECONFIG_KEY)


def filled_by(message: str) -> list[tuple[str | None, ...]]:
    """Each `credentials` command `message` names, as the parser reads it: its leaf's words, and the row `--only` names.

    The `--only` value is held as well as the leaf: `derived sync` alone
    copies every row it can, which reads the admin token, and the copy this
    key needs is the one that reads none.
    """
    from credentials_command_tree import named_commands

    return [(*leaf, args.get('only')) for leaf, args in named_commands(message)]


#: What `physical` publishes as its kubeconfig in this suite: a string no other
#: fixture holds, so a registration carrying it carries the reference's
#: kubeconfig, however the program reached it.
PUBLISHED_KUBECONFIG = 'the-kubeconfig-physical-published-which-no-registration-may-carry'


class Run(Physical):
    """One program's run against a fully applied `physical`, and every output it read across a StackReference by name."""

    def __init__(self) -> None:
        super().__init__(PUBLISHED | {conventions.PHYSICAL_OUTPUTS.kubeconfig: PUBLISHED_KUBECONFIG})
        #: The output names asked of any StackReference, in the order asked.
        self.read_across: list[str] = []
        #: The name and namespace of each sealed value the program read, in the order read.
        self.sealed_read: list[tuple[str, str]] = []


def _unread(name: str) -> list[conventions.sealed.SealedValue]:
    """The values the stack `name` holds that the census marks as having no reader yet."""
    return [value for value in conventions.sealed.VALUES.values() if value.stack == name and value.unread]


async def declare(
    name: str,
    *,
    kubeconfig: str | None = KUBECONFIG,
    zones_token: str | None = ZONES_TOKEN,
    preview: bool = False,
    grafana_routes: tuple[grafana.GrafanaRoute, ...] | None = None,
    until: str | None = None,
) -> Run:
    """One program, declared once, with `kubeconfig` and `zones_token` in its configuration, or either absent.

    The configuration holds no sealed value but those marked as having no
    reader, which are there for a reader of any kind to find. The program's one
    reader of the others, `sealed_ciphertext`, records what it is asked for and
    answers with the ciphertext the committed stack file would hold
    (`sealed_values`), so a value read some other way, or read only where it is
    present, is not among what the run read (`Run.sealed_read`).
    `grafana_routes` is the roll `k8s-base` hands the
    monitoring component, the program's own unless given; given, the
    component is handed no client, whose address is the program's own row.
    `until` names the component the run ends at, where given (`ending_at`).

    The reads through a StackReference's by-name methods -- `get_output`,
    `require_output`, `get_output_details` -- are recorded on the way through.
    The reference's `outputs` mapping is no by-name read and is not recorded,
    which is why the kubeconfig is also held by value: `physical` publishes it
    here as `PUBLISHED_KUBECONFIG`.
    """
    # The archive bucket's management key, which `apps` alone reads.
    secrets = {
        f'kluster:{conventions.AWS_ACCESS_KEY_ID}': 'a-key-id-of-no-account',
        f'kluster:{conventions.AWS_SECRET_ACCESS_KEY}': 'a-key-of-no-account',
    }
    if zones_token is not None:
        secrets[f'kluster:{conventions.CLOUDFLARE_API_TOKEN}'] = zones_token
    if kubeconfig is not None:
        secrets[f'kluster:{KUBECONFIG_KEY}'] = kubeconfig
    from kluster.lib.versions import set_pins

    held = sealed_values(name)
    unread = {value.name: held[value.name] for value in _unread(name)}
    pulumi.runtime.set_all_config(
        secrets | {f'kluster:{conventions.sealed.CONFIG_KEY}': json.dumps(unread)}, secret_keys=list(secrets)
    )
    set_pins(VERSIONS_CONFIG)
    monitor = await run_under_backstop(Run(), stack=name, preview=preview)

    def recording(read: Callable[..., Any]) -> Callable[..., Any]:
        def read_by_name(reference: pulumi.StackReference, output: str) -> Any:
            monitor.read_across.append(output)
            return read(reference, output)

        return read_by_name

    def reading(value: conventions.sealed.SealedValue | PortedSecret, configured: object) -> Ciphertext:
        assert configured == unread, f"{value.name} is read out of something other than the stack's sealed values"
        monitor.sealed_read.append((value.name, value.namespace))
        return sealed_ciphertext(value, held)

    with pytest.MonkeyPatch.context() as patch, release_assets():
        for method in ('get_output', 'require_output', 'get_output_details'):
            patch.setattr(pulumi.StackReference, method, recording(getattr(pulumi.StackReference, method)))
        patch.setattr(MODULES[name], 'sealed_ciphertext', reading)
        if grafana_routes is not None:
            patch.setattr(k8s_base, 'GRAFANA_ROUTES', grafana_routes)
            patch.setattr(k8s_base, 'GRAFANA_SSO_CLIENT', None)
        async with declaring():
            with ending_at(MODULES[name], until):
                await PROGRAMS[name]()
    return monitor


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def applied() -> dict[str, Run]:
    """Each program, declared whole against a `physical` that has published."""
    return {name: await declare(name) for name in PROGRAMS}


@pytest.mark.parametrize('name', PROGRAMS)
def test_each_program_builds_one_kubernetes_provider_from_its_configured_kubeconfig(
    applied: dict[str, Run], name: str
) -> None:
    """One provider, opened with the kubeconfig under the key the copy fills, kept secret.

    One, because every component of the stack is declared through it and a
    second would be a cluster some of them reach and others do not. The value
    is compared rather than its presence, so a program reading some other key
    fails here; and it reaches the provider as a secret, since it is the
    cluster-admin credential.
    """
    built = applied[name].of_type(KUBERNETES_PROVIDER)

    assert len(built) == 1
    assert built[0].inputs['kubeconfig']['value'] == KUBECONFIG
    assert ':' not in KUBECONFIG_KEY


@pytest.mark.parametrize('name', PROGRAMS)
def test_no_program_reads_the_kubeconfig_across_a_stack_reference(applied: dict[str, Run], name: str) -> None:
    """Each program reads only its machine facts from `physical`, and no kubeconfig crosses.

    `physical` is encrypted under a passphrase of its own (rfc-005 §5.1), and a
    StackReference from a stack that cannot decrypt it hands back `{}` for the
    kubeconfig; the copy in the stack's own configuration is the only route.
    What does cross is plain machine facts a program declares something
    from: the pools' members, which `k8s-base` builds its pools from and
    `apps` hands a raw port's Service (rfc-007 §3.1, §4.4; rfc-008 §4.1);
    and the volumes' and the VNICs' OCIDs, which
    `k8s-base` configures the pull of OCI's volume and VNIC series with
    (`READS`).

    Held two ways. By name, the by-name reads are the program's machine facts
    and nothing else. By value, the kubeconfig `physical` publishes here
    reaches no registration's inputs, providers included, which a read
    through the reference's `outputs` mapping would otherwise get past.
    """
    run = applied[name]
    read = set(run.read_across)
    carrying = [
        f'{request.type}::{request.name}' for request in run.requested if PUBLISHED_KUBECONFIG in str(request.object)
    ]

    assert carrying == []
    assert conventions.PHYSICAL_OUTPUTS.kubeconfig not in read
    assert read == READS[name]


@pytest.mark.parametrize('name', PROGRAMS)
@pytest.mark.asyncio
async def test_a_stack_with_no_kubeconfig_configured_stops_the_run_naming_the_copy(name: str) -> None:
    """Absent, it is refused at the read, sending the operator to the command that fills it.

    Not `require_secret`'s refusal, which tells the operator to `pulumi config
    set` a value by hand: the copy is a command, and the refusal names it.
    """
    with pytest.raises(ValueError) as refused:
        _ = await declare(name, kubeconfig=None)

    assert FILLED_BY in filled_by(str(refused.value))


@pytest.mark.parametrize('found', UNUSABLE)
@pytest.mark.parametrize('name', PROGRAMS)
@pytest.mark.asyncio
async def test_a_configured_kubeconfig_that_is_not_one_stops_the_run(name: str, found: str) -> None:
    """Anything but a non-blank string that is not the sentinel is refused by name, and opens no provider.

    The provider reads a kubeconfig it cannot load as an unreachable cluster,
    so the run would go on against something other than this installation's
    cluster. The refusal says what it found, and names the copy that replaces
    it. Only the sentinel sends the operator to apply `physical` first: it is
    what a targeted apply leaves, while a blank copy is replaced by the copy
    alone.
    """
    value, named = UNUSABLE[found]

    with pytest.raises(ValueError, match=named) as refused:
        _ = await declare(name, kubeconfig=value, until=FIRST_COMPONENT[name])

    assert FILLED_BY in filled_by(str(refused.value))
    assert ('apply physical in full' in str(refused.value).lower()) == (found == 'sentinel')


@pytest.mark.parametrize('name', PROGRAMS)
def test_each_program_reads_every_sealed_value_its_stack_holds_and_none_that_has_no_reader(
    applied: dict[str, Run], name: str
) -> None:
    """Every value the census has the stack declare, and every Secret ported to it, goes through the read that refuses an absent one.

    What the read refuses is `test_k8s.py`'s. A value read some other way, or
    read only where it is present, would let a run go on without it and
    declare a consumer of a Secret that is not there; a ciphertext that no
    component reads would be a value the stack holds for nothing.

    A value marked as having no reader yet (`SealedValue.unread`) is held to
    the marker: a reader written while the marker stands is one too many here,
    or, where it reads some other way, declares the value's SealedSecret. And
    taking the marker off with no reader is one too few.
    """
    run, unread = applied[name], _unread(name)
    census = [value for value in conventions.sealed.VALUES.values() if value.stack == name and value not in unread]
    metadata = [it.inputs['metadata'] for it in run.of_type(SEALED_SECRET)]

    assert set(run.sealed_read) == {(value.name, value.namespace) for value in (*census, *PORTED.get(name, ()))}
    assert {(it.get('name'), it.get('namespace')) for it in metadata}.isdisjoint(
        (value.name, value.namespace) for value in unread
    )


def test_the_kubeconfig_is_copied_under_the_key_both_programs_read() -> None:
    """The slot map's targets for the kubeconfig are both stacks, under the programs' key.

    `sync` writes the key the map names, so a key renamed in the programs alone
    leaves the copy filling a slot nothing reads while both stacks refuse for a
    value that is there under its old name; and a stack dropped from the map is
    one the copy never reaches.
    """
    from kluster.scripts.credentials import slots

    copied = {(target.stack, target.key) for target in slots.ROWS['kubeconfig'].config_sinks}

    assert copied == {(name, KUBECONFIG_KEY) for name in PROGRAMS}
    assert slots.KUBECONFIG_KEY == KUBECONFIG_KEY


def test_apps_builds_its_cloudflare_provider_from_its_own_configuration(applied: dict[str, Run]) -> None:
    """The zones token is read at the line that builds the provider it opens.

    One provider for every zone, opened with the value under this project's
    key rather than with anything the provider package would find for itself.
    """
    built = applied[conventions.STACK_NAMES.apps].of_type(CLOUDFLARE_PROVIDER)

    assert len(built) == 1
    assert built[0].inputs['apiToken']['value'] == ZONES_TOKEN


#: A row of Grafana's roll that publishes its name, and one the legacy VPS
#: holds, which publishes none.
PUBLISHED_ROW = Route('graphs', internet=PROXIED, lan=REWRITE)
HELD_ROW = Held(PUBLISHED_ROW)


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def published_roll() -> Run:
    """`k8s-base` with a roll that publishes a name."""
    return await declare(conventions.STACK_NAMES.k8s_base, grafana_routes=(PUBLISHED_ROW,), until='Monitoring')


@pytest.mark.asyncio
async def test_k8s_base_builds_a_cloudflare_provider_from_the_zones_token_only_for_a_roll_that_publishes_a_name(
    published_roll: Run,
) -> None:
    """Grafana's records are the one use `k8s-base` has for Cloudflare, so a roll that publishes none reads no token.

    An empty roll and one of a held row publish no name. Each is declared with
    no zones token configured, so a token read regardless stops the run, and a
    provider built from some other read is counted. The empty one is refused
    where it is taken for an exposure, which has a route. Where the roll
    publishes a name, the provider is opened with the configured token.
    """

    def opened(run: Run) -> list[object]:
        return [it.inputs['apiToken']['value'] for it in run.of_type(CLOUDFLARE_PROVIDER)]

    assert opened(published_roll) == [ZONES_TOKEN]
    for unpublished in ((), (HELD_ROW,)):
        run = await declare(
            conventions.STACK_NAMES.k8s_base, zones_token=None, grafana_routes=unpublished, until='Monitoring'
        )
        assert opened(run) == [], unpublished


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def dns_run() -> Physical:
    """The `dns` program, declared once with the zones token configured."""
    from kluster.stacks import dns

    exported: dict[str, Any] = {}
    pulumi.runtime.set_all_config({f'kluster:{conventions.CLOUDFLARE_API_TOKEN}': ZONES_TOKEN})
    monitor = await run_under_backstop(Physical(), stack=conventions.STACK_NAMES.dns)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(pulumi, 'export', exported.__setitem__)
        async with declaring():
            with invented_hosts.standing_in():
                await dns.main()
    return monitor


def test_dns_apps_and_k8s_base_open_cloudflare_with_the_zones_token_only_where_its_row_delivers_it(
    applied: dict[str, Run], published_roll: Run, dns_run: Physical
) -> None:
    """The token's one mint writes every stack that reads it, so a program that reads it from a stack it never reaches stops.

    Every program this suite declares, as its stack file has it, and
    `k8s-base` once more with a roll that publishes a name, the one way it
    opens Cloudflare.
    """
    from kluster.scripts.credentials import derived, slots

    runs: list[tuple[str, Physical]] = [
        *applied.items(),
        (conventions.STACK_NAMES.k8s_base, published_roll),
        (conventions.STACK_NAMES.dns, dns_run),
    ]
    opening = {
        name
        for name, run in runs
        if any(it.inputs['apiToken']['value'] == ZONES_TOKEN for it in run.of_type(CLOUDFLARE_PROVIDER))
    }
    targets = {
        target.stack
        for target in slots.ROWS[derived.ZONES_ROW].targets
        if isinstance(target, slots.PulumiConfig) and target.key == conventions.CLOUDFLARE_API_TOKEN
    }

    assert opening
    assert opening <= targets


@pytest.mark.parametrize('name', PROGRAMS)
def test_each_stack_file_disables_the_defaults_of_every_package_its_program_uses(
    applied: dict[str, Run], name: str, committed_stack_files: StackFiles
) -> None:
    """The committed configuration turns a missed provider into an error.

    A resource that misses its explicit provider falls back to the package's
    default, which configures itself from ambient namespaces. Disabling it is
    decided per package, so the list names every package the program uses:
    those it builds a provider for, those it declares a resource of, and those
    it calls through. An extension package's resources are served by the
    provider it extends, and a missed one asks for that provider's default, so
    it counts as that provider (`EXTENSIONS`). The equality runs the other way
    too, so a package the program no longer uses is a stale entry.
    """
    run = applied[name]

    def serving(package: str) -> str:
        return EXTENSIONS.get(package, package)

    built = {typ.removeprefix(PROVIDER_PREFIX) for typ in run.types if typ.startswith(PROVIDER_PREFIX)}
    used = {serving(typ.partition(':')[0]) for typ in run.types} | {
        serving(token.partition(':')[0]) for token, _ in run.called
    }
    config = committed_stack_files.config(name)

    assert set(config.get('pulumi:disable-default-providers', ())) == built | (used - NOT_PACKAGES)


@pytest.mark.parametrize(
    ('output', 'value', 'refusal'),
    [
        (conventions.PHYSICAL_OUTPUTS.node_private_ips, UNKNOWN, UnusableAddressOutput),
        (conventions.PHYSICAL_OUTPUTS.cluster_endpoint_v6, None, ValueError),
    ],
    ids=['node-ips-unknown', 'cluster-endpoint-v6-absent'],
)
@pytest.mark.asyncio
async def test_a_front_apps_reads_that_is_not_an_address_stops_its_run_by_name(
    output: str, value: object, refusal: type[Exception]
) -> None:
    """`apps` reads the fronts' addresses so that anything but an address stops the run, naming the output.

    The run stops whether or not a component it wires declares a raw port:
    a Service declared from what a targeted apply of `physical` left behind
    would carry `"None"` as its address.
    """
    with reading_back({output: value}), pytest.raises(refusal) as refused:
        _ = await declare(conventions.STACK_NAMES.apps, preview=value is UNKNOWN, until='Authelia')

    assert repr(output) in str(refused.value)


#: The pins of the Deployments' containers of the applications `apps` wires,
#: each by its key under `versions:image-`.
APPS_WORKLOAD_PINS = (
    'exim',
    'authelia',
    'authelia-redis',
    'splitpro',
    'matrix',
    'syncthing',
    'syncthing-config',
    'webdav',
    'stdiscosrv',
    'static-site',
    'static-site-git-sync',
    'hath',
    'hath-exporter',
    'device-relay',
    'golinks',
    'emailproxy',
    'spoolman',
    'memhub',
    'immich-server',
    'immich-machine-learning',
    'immich-redis',
    'immich-redis-exporter',
    'jellyfin',
    'iptv',
    'shoko',
    'qbittorrent',
    'qui',
    'seedwatch',
)


def test_apps_runs_each_application_it_wires_from_its_pins(applied: dict[str, Run]) -> None:
    """Each pin runs in some Deployment's containers or init containers.

    A pin reaches a workload only through the program's wiring of its
    application, with the ciphertexts the stack holds for it.
    """
    images = {
        container['image']
        for deployment in applied[conventions.STACK_NAMES.apps].by_name(DEPLOYMENT).values()
        for kind in ('initContainers', 'containers')
        for container in deployment['spec']['template']['spec'].get(kind, ())
    }

    assert {VERSIONS_CONFIG[f'versions:image-{pin}'] for pin in APPS_WORKLOAD_PINS} <= images


def _served_names() -> list[str]:
    """Each name a route row of the census answers at through a Gateway's proxy, held or not.

    A `Route` answers at its host in each of its zones, an `Apex` at each of
    its zones, and a `PortRedirect` at its host in the primary. A
    `Passthrough` is no route of the Gateways' proxy.
    """
    names: list[str] = []
    for exposure in conventions.routes.EXPOSURES.values():
        for row in map(conventions.routes.unwrapped, exposure.routes):
            match row:
                case Route():
                    names += [f'{row.host}.{zone}' for zone in row.zones]
                case Apex():
                    names += row.zones
                case PortRedirect():
                    names.append(f'{row.host}.{conventions.ZONE_PRIMARY}')
                case Passthrough():
                    pass
    return names


def test_every_name_a_route_row_serves_is_a_route_apps_or_k8s_base_declares(applied: dict[str, Run]) -> None:
    """A route row arrives with its application's land, so each name it serves is carried by a route a program declares.

    The program is the one that declares the application, `apps` or
    `k8s-base`. A row whose application is not wired leaves its name answered
    by a Gateway with no route behind it.
    """
    routed = {
        name
        for run in applied.values()
        for route in run.of_type(HTTP_ROUTE)
        for name in route.inputs['spec'].get('hostnames', ())
    }

    assert [name for name in _served_names() if name not in routed] == []


def _ungranted_gates(run: Run) -> list[str]:
    """The namespace of each route carrying the gate whose reference to the portal no grant in the portal's namespace allows."""
    allowed = {
        (source['namespace'], grant['metadata']['namespace'], target['name'])
        for grant in (it.inputs for it in run.of_type(GRANT))
        for source in grant['spec']['from']
        if (source['group'], source['kind']) == ('gateway.networking.k8s.io', 'HTTPRoute')
        for target in grant['spec']['to']
        if (target['group'], target['kind']) == ('', 'Service')
    }
    return sorted(
        route.inputs['metadata']['namespace']
        for route in run.of_type(HTTP_ROUTE)
        for rule in route.inputs['spec']['rules']
        for found in rule.get('filters', ())
        if found['type'] == 'ExternalAuth'
        and (
            route.inputs['metadata']['namespace'],
            found['externalAuth']['backendRef']['namespace'],
            found['externalAuth']['backendRef']['name'],
        )
        not in allowed
    )


def test_every_gated_route_apps_declares_may_name_the_portal_across_namespaces(applied: dict[str, Run]) -> None:
    """The portal's grant names the namespace of each gated route the program wires, which is what lets its gate ask the portal.

    A route whose gate names a Service no grant lets it reach is marked
    invalid, and serves nothing (`kluster.components.apps.exposure.PORTAL`).
    """
    assert _ungranted_gates(applied[conventions.STACK_NAMES.apps]) == []


def _gated_names() -> list[tuple[str, str, Gate]]:
    """Each name a row of the census serves behind a gate, held or not, for each audience its gate stands before, with the form of its gate."""
    return [
        (f'{row.host}.{zone}', audience, row.gate)
        for exposure in conventions.routes.EXPOSURES.values()
        for row in map(conventions.routes.unwrapped, exposure.routes)
        if isinstance(row, Route) and row.gate is not None
        for audience, side in _sides(row)
        if side is not None and not isinstance(side, Ungated)
        for zone in row.zones
    ]


def _sides(row: Route) -> tuple[tuple[str, object], ...]:
    return ('internet', row.internet), ('lan', row.lan), ('media', row.media)


def _takes(hostnames: Sequence[str], name: str) -> bool:
    """Whether a route or a listener with these hostnames takes a request for `name`: with none it takes any, and `*.<zone>` takes every name under the zone."""
    return not hostnames or any(
        name == hostname or (hostname.startswith('*.') and name.endswith(hostname[1:])) for hostname in hostnames
    )


#: The kinds of route an HTTP or HTTPS listener takes where it names no kinds,
#: as no listener of a Gateway here does.
ROUTE_KINDS = frozenset({'HTTPRoute', 'GRPCRoute'})


def _routes(run: Run) -> list[dict[str, Any]]:
    """Every route of `ROUTE_KINDS` a run declares, by the object's own group and kind, whichever class declared it."""
    return [
        it.inputs
        for it in run.declared
        if it.inputs.get('kind') in ROUTE_KINDS
        and str(it.inputs.get('apiVersion')).partition('/')[0] == 'gateway.networking.k8s.io'
    ]


def _is_node_check(rule: dict[str, Any], listener: dict[str, Any], namespace: str) -> bool:
    """Whether a rule of a route in `namespace` serves the node check alone at a listener.

    That is `conventions.NODE_CHECK_PATH` on the plain HTTP port, which that
    declaration makes public for any host, forwarded to the Gateways' own
    namespace, which holds the check's responder and no application
    (`kluster.components.cilium.node_check`).
    """
    exact = {'path': {'type': 'Exact', 'value': conventions.NODE_CHECK_PATH}}
    return (
        listener['port'] == conventions.GATEWAY_PORTS.http
        and rule.get('matches') == [exact]
        and all(ref.get('namespace', namespace) == conventions.GATEWAY_NAMESPACE for ref in rule['backendRefs'])
    )


def _forwarding(applied: dict[str, Run], name: str, audience: str) -> list[tuple[str, dict[str, Any]]]:
    """Each rule of either program that forwards a request for `name` to a backend at a Gateway that serves `audience`, after the route it is in.

    A route is read at each listener its parent reference picks: every one of
    the Gateway's where it names no section and no port. Whether the listener
    admits the route's namespace is not read, since a label on the namespace
    changes that with no edit to the route.
    """
    listeners = {
        (it.inputs['metadata']['namespace'], it.inputs['metadata']['name']): it.inputs['spec']['listeners']
        for run in applied.values()
        for it in run.of_type(GATEWAY)
        if conventions.GATEWAYS[it.inputs['metadata']['name']].audience == audience
    }
    found: list[tuple[str, dict[str, Any]]] = []
    for program, run in applied.items():
        for route in _routes(run):
            namespace, spec = route['metadata']['namespace'], route['spec']
            if not _takes(spec.get('hostnames', ()), name):
                continue
            attached = [
                listener
                for ref in spec['parentRefs']
                for listener in listeners.get((ref.get('namespace', namespace), ref['name']), ())
                if ref.get('sectionName', listener['name']) == listener['name']
                and ref.get('port', listener['port']) == listener['port']
                and _takes([listener['hostname']] if 'hostname' in listener else (), name)
            ]
            if not attached:
                continue
            found += [
                (f'{program}: {route["kind"]} {namespace}/{route["metadata"]["name"]}', rule)
                for rule in spec['rules']
                if rule.get('backendRefs')
                and not all(_is_node_check(rule, listener, namespace) for listener in attached)
            ]
    return found


def _carries(rule: dict[str, Any], gate: Gate) -> bool:
    """Whether a rule asks the portal first, at the endpoint of this form of the gate."""
    portal = {'name': PORTAL.service, 'namespace': PORTAL.namespace, 'port': PORTAL.port}
    return any(
        it['type'] == 'ExternalAuth'
        and it['externalAuth']['backendRef'] == portal
        and it['externalAuth']['http']['path'] == PORTAL.paths[gate]
        for it in rule.get('filters', ())
    )


@pytest.mark.parametrize(
    ('name', 'audience', 'gate'), _gated_names(), ids=[f'{name}-{audience}' for name, audience, _ in _gated_names()]
)
def test_every_route_that_forwards_a_gated_name_where_its_gate_stands_carries_the_gate(
    applied: dict[str, Run], name: str, audience: str, gate: Gate
) -> None:
    """A gated name is served to each audience its gate stands before, and at no Gateway of it by a rule that leaves out the gate its row states.

    A gate is a filter on a rule, not on a name, so any other route that
    takes the name is a way around it. One that names the hostname takes
    every request its match ranks ahead of the gated rule's, which matches
    every path and nothing else: by a closer path, or by a method, a header
    or a query parameter beside it, and on a full tie by being the older
    route. One under a wildcard, or with no hostname, ranks below the gated
    route and takes the name once that route is gone. A `GRPCRoute` has no
    such filter, so none may take a gated name. A home side whose row says
    that it is `Ungated` is not read.
    """
    forwarding = _forwarding(applied, name, audience)

    assert forwarding, f'no route of either program serves {name} on {audience}'
    assert [f'{route} serves {name} without its gate' for route, rule in forwarding if not _carries(rule, gate)] == []


def admits(peer: dict[str, Any], namespace: str, labels: dict[str, str], *, policy_namespace: str) -> bool:
    """Whether a policy's endpoint selector picks a pod of `namespace` carrying `labels`.

    Cilium reads a selector's namespace from the pod's namespace label, with
    or without its `k8s:` source, and a namespaced policy's selector that
    names none picks pods of the policy's own namespace alone.
    """
    if peer.get('matchExpressions'):
        return False
    wanted = {key.removeprefix('k8s:'): value for key, value in peer.get('matchLabels', {}).items()}
    if wanted.pop('io.kubernetes.pod.namespace', policy_namespace) != namespace:
        return False
    return wanted.items() <= labels.items()


def test_the_discovery_server_admits_the_pods_of_the_instance_that_announces_to_it_on_the_port_it_dials(
    applied: dict[str, Run],
) -> None:
    """The NAS's instance reaches the server's pod through its own node, so it arrives as itself.

    The world's allow does not admit a pod of the cluster, and the server's
    namespace's default-deny drops what no allow admits. Read off what the
    program declares, so the pods the program names to the server are held
    against the instance's own.
    """
    run = applied[conventions.STACK_NAMES.apps]

    def in_namespace(typ: str, namespace: str) -> list[dict[str, Any]]:
        return [it.inputs for it in run.of_type(typ) if it.inputs['metadata'].get('namespace') == namespace]

    (instance,) = in_namespace(DEPLOYMENT, syncthing_app.NAME)
    (config,) = [
        it['data']['config.xml']
        for it in in_namespace(CONFIG_MAP, syncthing_app.NAME)
        if 'config.xml' in it.get('data', {})
    ]
    (announced,) = [it.text or '' for it in ET.fromstring(config).iterfind('options/globalAnnounceServer')]
    dialed = {'port': str(urlsplit(announced).port), 'protocol': 'TCP'}
    (server,) = in_namespace(DEPLOYMENT, stdiscosrv_app.NAME)
    server_labels = server['spec']['template']['metadata']['labels']
    # A policy holds one rule set under `spec`, or several under `specs`.
    rules = [
        rule
        for policy in in_namespace(POLICY, stdiscosrv_app.NAME)
        for spec in ([policy['spec']] if 'spec' in policy else policy['specs'])
        if spec['endpointSelector'].get('matchLabels', {}).items() <= server_labels.items()
        for rule in spec.get('ingress', [])
    ]

    assert any(
        any(
            admits(
                peer,
                instance['metadata']['namespace'],
                instance['spec']['template']['metadata']['labels'],
                policy_namespace=stdiscosrv_app.NAME,
            )
            for peer in rule.get('fromEndpoints', [])
        )
        and any(dialed in ports['ports'] for ports in rule.get('toPorts', []))
        for rule in rules
    )
