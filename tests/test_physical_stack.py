"""The physical program as a whole.

A smoke test with teeth: it declares the entire stack against mocks, which is
what catches wiring mistakes — a resource argument the provider would reject,
or a dependency ordered so that the endpoint is needed before it exists.

The stack is also an inventory, and as of the homelab worker it is a complete
one: every area the design calls for is written, so `main` runs end to end
here rather than stopping at a named gap. What replaces that gap as a test is
the same worry stated positively — each provider of the design has to appear in
what the run registered, because an area that quietly declared nothing would
leave a stack that comes up looking whole.

Every run here is under the parent backstop `kluster.main` installs before a
real run declares anything, so a resource a component leaves unparented fails
the run here rather than in `pulumi preview`.

The program runs once under the configuration as committed (`ran`), and the
cases about that run read the one recording; a case that needs the program
under anything else runs it itself (`setup`).
"""

import inspect
import json
import re
import traceback
from collections import Counter
from dataclasses import dataclass
from ipaddress import ip_address
from pathlib import Path, PurePosixPath
from typing import Any, cast
from urllib.parse import parse_qs, urlsplit

import pinned_tools
import process_sessions
import pulumi
import pytest
import pytest_asyncio
import yaml
from committed_stack_files import StackFiles
from device_places import DEVICE_FILE, DEVICE_TYPE_PREFIX, PLACES, stated_type
from engine_urns import ROOT, engine_urns
from google.protobuf import json_format
from mock_monitor import Recorder, declaring, run_under_backstop
from oci_conventions import with_compartment
from physical_installation import (
    ACCOUNT_CONFIG,
    AVAILABILITY_DOMAIN,
    BUDGET_RECIPIENTS,
    COMPARTMENT,
    DIGEST,
    KUBECONFIG,
    LB_ADDRESS,
    LB_ADDRESS_V6,
    LIBVIRT_KEY,
    ROOTFS_TAG,
    STACK_CONFIG,
    TALOSCONFIG,
    TENANCY_ID,
    VERSIONS_CONFIG,
    VIP1_ADDRESS,
    WORKER_GUA,
    Installation,
    install,
)
from unifi_controller import zone_id

from kluster import conventions
from kluster.components.backup import (
    BackupBucket,
    etcd_reader_scope,
    etcd_scope,
    family_scope,
)
from kluster.components.cloud.guardrails import Guardrails
from kluster.components.gateway import Gateway, nspawn, persistence
from kluster.components.gateway.container import CaddyService, Container
from kluster.components.gateway.routing import SiteRouting
from kluster.components.gateway.unifi import SiteFirewall
from kluster.components.overlay import Overlay, flow_rules
from kluster.components.talos import TalosCluster
from kluster.components.talos import image as talos_image
from kluster.components.talos.image import TalosArtifact
from kluster.providers.talos_factory import FactoryImage
from kluster.stacks import physical

#: A LAN address for the gateway, as the first-bring-up knob carries one. It is
#: a literal address because the knob takes nothing else (`gateway.md` §2.5),
#: and it is from the documentation range like every other invented address
#: the suite uses; what the cases below need of it is that it is not the overlay address.
BOOTSTRAP_HOST = '192.0.2.1'
#: The shape the knob forbids, spelled out for the case that proves the refusal.
BOOTSTRAP_NAME = 'gateway.invalid'

#: One file the gateway is sent, as the sample of how every one of them reaches
#: the device: its host, its port and the key it pins. The health executable is
#: the gateway's own, so it is there whatever the gateway's components are.
DEVICE_SAMPLE = f'{conventions.CLUSTER_NAME}-bin-gateway-health'


@dataclass(frozen=True)
class Run:
    """The whole program, run once under the configuration as committed.

    Most cases here hold one property of what that run declared, and the run
    is the same for every one of them, so it is made once for the module and
    each of those cases reads it. Reading is all such a case does: the
    recording is one object every later case reads too, so a case that wrote
    to it would leave the verdict of whatever runs after it to the collection
    order. A case that needs the program under anything else -- a knob set, a
    key removed, an installation that answers differently, a run that is
    refused -- runs it itself, against `setup`.
    """

    #: What the run declared and called, as the installation recorded it.
    recorded: Installation
    #: The checkout root the run was pointed at, where it wrote the libvirt
    #: session's files.
    root: Path
    #: Every stack export, by name, as the program handed it to `pulumi.export`.
    exported: dict[str, object]


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def ran(tmp_path_factory: pytest.TempPathFactory) -> Run:
    root = tmp_path_factory.mktemp('checkout')
    exported: dict[str, object] = {}
    export = pulumi.export

    def record(name: str, value: object) -> None:
        exported[name] = value
        export(name, value)

    # Undone once the run has settled, so a case that runs the program itself
    # afterwards starts from what its own `setup` installs.
    with pytest.MonkeyPatch.context() as patch:
        recorded = await install(patch, root)
        patch.setattr(physical.pulumi, 'export', record)
        async with declaring():
            await physical.main()
    return Run(recorded=recorded, root=root, exported=exported)


#: What a case that awaits one of the run's outputs is marked with: the
#: outputs were made on the loop the module's run ran on, so the case runs
#: there too.
on_the_runs_loop = pytest.mark.asyncio(loop_scope='module')

#: The type a B2 application key is registered under.
APPLICATION_KEY = 'b2:index/applicationKey:ApplicationKey'


@pytest_asyncio.fixture
async def setup(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Installation:
    """A fresh installation, for a case that runs the program itself."""
    return await install(monkeypatch, tmp_path)


#: The census parameters the rule below holds, as the component that receives
#: one and the parameter it arrives on. Stated rather than discovered, because
#: what makes a table a census is what it says and not how it is typed, and
#: added to by hand when a component gains one. Each entry names a parameter
#: and never its value: the roll itself is `conventions`' or the component's
#: to state, and a copy here would be a mirror (style/testing.md).
CENSUS_PARAMETERS = (
    (SiteFirewall, 'static_hosts'),
    (Gateway, 'static_hosts'),
    (Gateway, 'resolvers'),
    (Gateway, 'keys'),
    (CaddyService, 'vhosts'),
    (CaddyService, 'legacy'),
    (BackupBucket, 'scopes'),
    (Guardrails, 'alert_rules'),
    (Overlay, 'roster'),
    (Overlay, 'managed_routes'),
    (Overlay, 'dns'),
    (TalosCluster, 'nodes'),
    (TalosCluster, 'volumes'),
    # Handed down by the two artifact subclasses rather than by this program:
    # each states the schematic it is, and the base that renders it takes the
    # roll with no default to fall back on.
    (TalosArtifact, 'extensions'),
)


def test_no_census_parameter_carries_a_default() -> None:
    """A census lives beside the component that receives it, never inside it.

    A default is the loophole that lets it live in both places at once: the
    signature reads as though the caller decides, while a caller that passes
    nothing gets the roll the component chose. So the parameter is required,
    and a component with nothing to declare is handed an empty roll explicitly.
    """
    for component, parameter in CENSUS_PARAMETERS:
        default = inspect.signature(component.__init__).parameters[parameter].default
        assert default is inspect.Parameter.empty, (
            f'{component.__name__}.{parameter} defaults to {default!r}: a census parameter has no default '
            f'(style/pulumi.md), because a default is a roll the component owns behind a signature that says '
            f'it does not'
        )


def test_the_controller_is_dialed_where_the_roster_placed_the_gateway(ran: Run) -> None:
    """The controller's address is derived, not recorded beside its key.

    The gateway's overlay address is handed out by this program's own ZeroTier
    roster, so every client of the gateway reads it from the same constant:
    the shell the desired state travels over, the controller's API endpoint,
    and the next hop of the default route, the tunnel into the site. A value typed in
    beside the API key would be a second copy of that, free to disagree with
    the roster that decides it.
    """
    controller = urlsplit(cast('str', ran.recorded.inputs_of(f'{conventions.CLUSTER_NAME}-firewall-unifi')['apiUrl']))
    pushed = ran.recorded.inputs_of(DEVICE_SAMPLE)['host']
    routes = ran.recorded.inputs_of(f'{conventions.CLUSTER_NAME}-network')['routes']
    hops = {route['via'] for route in routes if route.get('via')}
    assert controller.scheme == 'https'
    assert controller.hostname == pushed
    assert controller.hostname in hops
    # The steady state is the knob's absence, so nothing has to be unset to
    # reach this.
    assert f'kluster:{physical.GATEWAY_BOOTSTRAP_HOST}' not in STACK_CONFIG


def test_the_cluster_zone_is_opened_to_the_home_with_the_iot_vlan_carved_out(ran: Run) -> None:
    """The zone matrix as the whole run declares it, not as one component does.

    A zone the controller has just been told about is blocked to and from
    `Internal`, so each direction to the home the design wants open is a
    policy the stack has to declare — and the one direction it does not want
    open, the IoT VLAN into the node subnet, is a drop that has to be ordered
    *ahead* of the zone-wide allow beside it. Both properties are wiring: they
    hold only if the stack reaches this arm of the gateway at all, which is
    what running the program rather than the component proves.
    """
    name = f'{conventions.CLUSTER_NAME}-firewall'
    zone = f'{name}-zone_id'
    internal = zone_id('Internal')

    outward = ran.recorded.inputs_of(f'{name}-cluster-internal')
    assert outward['action'] == 'ALLOW'
    assert outward['source']['zoneId'] == zone
    assert outward['destination']['zoneId'] == internal

    inward = ran.recorded.inputs_of(f'{name}-internal-cluster')
    assert inward['action'] == 'ALLOW'
    assert inward['source']['zoneId'] == internal
    assert inward['destination']['zoneId'] == zone

    # Two drops, one per family, because the source is the IoT VLAN's address
    # group and a group holds one family.
    for suffix, subnet in (('v4', str(conventions.IOT_VLAN.v4)), ('v6', str(conventions.IOT_VLAN.v6))):
        drop = ran.recorded.inputs_of(f'{name}-iot-cluster-{suffix}')
        assert drop['action'] == 'BLOCK'
        assert drop['source']['ipGroupId'] == f'{name}-iot-{suffix}_id'
        assert 'ips' not in drop['source']
        assert ran.recorded.inputs_of(f'{name}-iot-{suffix}', 'unifi:index/firewallGroup:FirewallGroup')['members'] == [
            subnet
        ]
        assert drop['destination']['zoneId'] == zone

    # The drops ahead of the allow: it is the broad one here, so an allow
    # declared ahead of them would answer for the IoT VLAN as well. Only the
    # return-only row leads them, and it matches no connection the VLAN opens.
    assert ran.recorded.inputs_of(f'{name}-internal-cluster-order')['policy_ids'] == [
        f'{name}-cluster-replies_id',
        f'{name}-iot-cluster-v4_id',
        f'{name}-iot-cluster-v6_id',
        f'{name}-internal-cluster_id',
    ]
    assert ran.recorded.inputs_of(f'{name}-cluster-internal-order')['policy_ids'] == [f'{name}-cluster-internal_id']


def test_the_libvirt_session_is_dialed_where_the_roster_placed_the_host(ran: Run) -> None:
    """The libvirt endpoint is derived from the roster and the checkout.

    Nothing about this URI can be recorded in committed configuration. The
    address belongs to the overlay roster the same run authorizes the host on,
    and the two paths in it exist only on the machine running the program — a
    workstation on one run and a continuous-integration runner on the next — so
    a URI typed into the stack would be wrong for one of them and stale for
    both.
    """
    uri = cast('str', ran.recorded.inputs_of(f'{conventions.CLUSTER_NAME}-libvirt')['uri'])
    parts = urlsplit(uri)
    assert parts.scheme == 'qemu+ssh'
    assert parts.path == '/system'

    # The files the provider opens, named relative to the checkout root — an
    # absolute path here would record the path this machine happened to have
    # in a resource input, and every other machine would then diff against it
    # forever (rfc-002 §8.4).
    query = parse_qs(parts.query)
    (keyfile,) = query['keyfile']
    (known_hosts,) = query['knownhosts']
    assert not PurePosixPath(keyfile).is_absolute()
    assert not PurePosixPath(known_hosts).is_absolute()
    assert (ran.root / keyfile).read_text() == LIBVIRT_KEY
    # The pin is written against the address the URI dials: a `known_hosts`
    # entry keyed on anything else matches nothing the session sees.
    assert (ran.root / known_hosts).read_text() == f'{parts.hostname} {conventions.HOMELAB_HOST_KEY}\n'


def test_the_workers_disk_waits_on_what_writes_its_source(ran: Run) -> None:
    """The worker's disk is created from a file a resource it waits on writes.

    The rebuild's order rests on this edge (operations.md §3.2): the disk
    registers only once the resource that puts its `source` in place has
    settled, so a replacement of that resource, named in the same run, has
    the file there before the disk's delete-first replacement begins. A disk
    handed a path that nothing it waits on writes would race the fetch
    against its own delete.
    """
    disk = f'{conventions.CLUSTER_NAME}-{conventions.HOMELAB_NODE}-disk'
    volume = 'libvirt:index/volume:Volume'
    source = ran.recorded.inputs_of(disk, volume)['source']
    waited_on = cast('list[str]', list(ran.recorded.options_of(disk, volume).propertyDependencies['source'].urns))
    writers = [
        urn
        for urn in waited_on
        if json_format.MessageToDict(ran.recorded.registrations[urn].object).get('path') == source
    ]
    assert writers, f'{disk} waits on {waited_on} for its source {source}, and none of them declares that path'


async def _ran_before_delete(hooks: list[pulumi.ResourceHook], args: pulumi.ResourceHookArgs) -> None:
    """Call each hook as the engine calls a resource's `before_delete` hooks: in order, awaiting each."""
    for hook in hooks:
        called = hook.callback(args)
        if inspect.isawaitable(called):
            await called


@pytest.mark.asyncio
async def test_the_workers_disk_is_not_deleted_while_no_file_is_at_its_source(
    setup: Installation, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """What the disk's delete runs first refuses until the file the disk is created from is there (operations.md §3.2).

    The hook bound to the disk is called as the engine calls it, before the
    disk's delete, and it reads the path the disk's own `source` names: a
    hook that read any other path, or none, would let a rebuild delete the
    disk ahead of a create that cannot open its file.
    """
    monkeypatch.setattr(talos_image, 'IMAGE_CACHE', tmp_path / 'cache')
    async with declaring():
        await physical.main()
    disk = f'{conventions.CLUSTER_NAME}-{conventions.HOMELAB_NODE}-disk'
    volume = 'libvirt:index/volume:Volume'
    source = Path(setup.inputs_of(disk, volume)['source'])
    run_before_delete = [setup.hooks[name] for name in setup.options_of(disk, volume).hooks.before_delete]
    args = pulumi.ResourceHookArgs(
        urn=f'urn:pulumi:physical::kluster::{volume}::{disk}', id=disk, name=disk, type=volume
    )

    assert run_before_delete
    with pytest.raises(RuntimeError):
        await _ran_before_delete(run_before_delete, args)

    source.parent.mkdir(parents=True)
    _ = source.write_bytes(b'')
    await _ran_before_delete(run_before_delete, args)


def test_the_overlay_carries_rules_composed_from_the_roster_and_the_resolvers(ran: Run) -> None:
    """The policy is composed here, out of the facts the program already holds.

    `Overlay` declares none of it (rfc-002 §6), so this is where what each run
    may reach is decided — and each destination is read from the table that
    also declares the thing it names. A second statement of any of those
    addresses would be free to disagree with the one the packets are matched
    against: the homelab host is at the address the roster authorizes it on,
    and the resolvers at the site addresses the service census gives them,
    which is what their packets carry after the gateway routes them. Each
    identity is named by the node address its own identity resource minted,
    which is the one fact the component fills in.
    """
    homelab_address = conventions.overlay.member(conventions.overlay.MEMBER_HOMELAB).address

    rendered = cast('str', ran.recorded.inputs_of(f'{conventions.CLUSTER_NAME}-network')['flowRules'])
    minted = {member: f'{conventions.CLUSTER_NAME}-identity-{member}-node' for member in conventions.overlay.CI_MEMBERS}
    ci_physical = minted[conventions.overlay.MEMBER_CI_PHYSICAL]
    ci_dns = minted[conventions.overlay.MEMBER_CI_DNS]
    assert f'accept ztsrc {ci_physical} and ipdest {homelab_address}/32 and dport {flow_rules.SSH_PORT} ' in rendered
    assert (
        f'accept ztsrc {ci_physical} and ipdest {conventions.overlay.UDM}/32 and dport {flow_rules.SSH_PORT} '
        in rendered
    )
    for resolver in conventions.gateway.RESOLVERS:
        port = conventions.gateway.ADGUARD_API_PORT
        assert f'accept ztsrc {ci_dns} and ipdest {resolver.address}/32 and dport {port} ' in rendered
    for node in minted.values():
        assert f'drop ztsrc {node};' in rendered
        assert f'drop ztdest {node};' in rendered


def test_every_adoption_is_by_the_conventions_id_and_one_the_design_accounts_for(ran: Run) -> None:
    """The program's imports are the overlay network and the site's gateway settings, by the ids `conventions` states.

    The overlay network predates the program, and every member is an upsert
    on its node id that needs no adoption (physical/gateway.md §2.5). The
    site's gateway settings are the controller's own, made with the site,
    and the census owns their UPnP block (physical/gateway.md §4.2 rule 8).
    An `importId` on anything else
    would be a resource the first run reads from a provider instead of
    creating, which is a shape no other declaration here has. The ids are the
    conventions', not literals here: the stack hands on what `conventions`
    says each object is.
    """
    adopted = sorted((request.type, request.importId) for request in ran.recorded.requested if request.importId)

    assert adopted == sorted(
        [
            ('zerotier:index/network:Network', conventions.overlay.NETWORK_ID),
            (
                'unifi:index/settingUsg:SettingUsg',
                f'{conventions.gateway.UNIFI_SITE}:{conventions.gateway.UNIFI_SETTING_USG_ID}',
            ),
        ]
    )


#: The cutover runbook, whose window applies this stack under `--target`.
RUNBOOK = Path(__file__).parent.parent / 'docs' / 'physical' / 'gateway-cutover.md'

#: How the runbook starts a `pulumi` command against `physical` (framework/pulumi.md §3.4).
CI_STACK = 'mise x uv -- uv run ci-stack physical '


def _runbook_targets() -> dict[str, list[str]]:
    """The `-t` arguments of each targeted `physical` command the runbook spells, by its verb.

    A verb spelled twice is refused rather than either block standing for
    it, since only one of them could be the command the other is checked
    against.
    """
    # A block inside a list item is indented with it.
    blocks = [block.lstrip() for block in re.findall(r'```sh\n(.*?)```', RUNBOOK.read_text(), re.DOTALL)]
    targeted = [
        (block.removeprefix(CI_STACK).split()[0], re.findall(r"-t '([^']*)'", block))
        for block in blocks
        if block.startswith(CI_STACK) and ' -t ' in block
    ]
    verbs = [verb for verb, _ in targeted]
    assert len(verbs) == len(set(verbs)), verbs
    return dict(targeted)


def _selects(target: str, urn: str) -> bool:
    """Whether a `--target` value selects `urn`, by the engine's rule: `**` is `.*`, `*` is `[^:]*`."""
    if '*' not in target:
        return target == urn
    pattern = re.escape(target).replace(r'\*\*', '.*').replace(r'\*', '[^:]*')
    return re.fullmatch(pattern, urn) is not None


def test_the_windows_targets_take_the_gateway_and_what_the_runs_adoption_depends_on(ran: Run) -> None:
    """The cutover's targets select the gateway's subtree and the adoption's dependencies, and nothing else.

    The window (physical/gateway-cutover.md §3 and §4 step 3) applies this
    stack for the first time under `--target`, and the URNs it names are
    derived from the declarations because no state exists to read them off.
    A target naming a type the program does not declare selects nothing
    without erroring, so the runbook is read here, as the side of the seam
    this program does not write. The preview before the window and the `up`
    inside it have to name the same list, or the preview proves the wrong
    command.

    A run restricted by `--target` imports a resource that declares
    `import_` whether or not it is targeted, and then holds it to every
    resource it depends on, its parent among them (framework/pulumi.md §1.4).
    So the selection is exactly the `Gateway` component's subtree, what the
    engine targets implicitly -- the stack and the providers -- and the
    closure of every adoption the targets leave out. A dependency of the
    adoption that the targets miss is the window's `up` failing on a
    checkpoint it has already written; a target that takes more than this
    takes an overlay member, which is an admission at Central, or the
    network's converge, which belongs to the run with no targets.

    Every edge is read at the engine's URN, which the mock's does not carry:
    the mock qualifies a type by the immediate parent's type alone
    (framework/testing.md §3.1), and the engine by the whole chain.
    """
    commands = _runbook_targets()
    assert set(commands) == {'preview', 'up'}, commands
    assert commands['preview'] == commands['up']
    targets = commands['up']

    registrations = ran.recorded.registrations
    engine = engine_urns(registrations)

    def edges(urn: str) -> set[str]:
        request = registrations[urn]
        found = {request.parent, request.deletedWith, *request.dependencies, *request.replace_with}
        for dependencies in request.propertyDependencies.values():
            found.update(dependencies.urns)
        return found - {''}

    implicit = {
        urn
        for urn in registrations
        if registrations[urn].type == ROOT or registrations[urn].type.startswith('pulumi:providers:')
    }
    selected = {urn for urn in registrations if any(_selects(target, engine[urn]) for target in targets)}
    (gateway,) = [urn for urn in registrations if registrations[urn].type == Gateway.__pulumi_type__]

    def below(urn: str) -> bool:
        parent = registrations[urn].parent
        return parent == gateway or (parent in registrations and below(parent))

    subtree = {gateway} | {urn for urn in registrations if below(urn)}
    closure: set[str] = set()
    pending = [edge for urn in registrations.keys() - selected if registrations[urn].importId for edge in edges(urn)]
    while pending:
        urn = pending.pop()
        if urn not in closure:
            closure.add(urn)
            pending.extend(edges(urn) if urn in registrations else ())

    def named(urns: set[str]) -> list[str]:
        return sorted(engine.get(urn, urn) for urn in urns)

    assert named(selected - implicit) == named((subtree | closure) - implicit)
    unselected = {engine[urn]: named(edges(urn) - selected - implicit) for urn in selected}
    assert {urn: missing for urn, missing in unselected.items() if missing} == {}


def test_the_overlay_pushes_the_conventions_domain_and_the_resolvers_it_admits_a_run_to(ran: Run) -> None:
    """The managed DNS reaches the network from `conventions`, not composed here.

    The domain is the convention's -- the zone the home-only names are
    published in, which `test_conventions` holds it to -- and the servers are
    the resolver census the flow rules above admit a run to, at the same
    container-VLAN addresses, because the resolvers have no others. A value
    composed in the program would be a second spelling of either, free to
    disagree with the zone or the census.
    """
    network = ran.recorded.inputs_of(f'{conventions.CLUSTER_NAME}-network')
    ci_dns = f'{conventions.CLUSTER_NAME}-identity-{conventions.overlay.MEMBER_CI_DNS}-node'
    admitted = set(re.findall(rf'accept ztsrc {re.escape(ci_dns)} and ipdest (\S+)/32 ', network['flowRules']))
    (dns,) = network['dns']
    assert dns['domain']
    assert dns['servers']
    assert set(dns['servers']) <= admitted


@pytest.mark.asyncio
async def test_the_bootstrap_knob_moves_both_doors_to_the_gateway_at_once(setup: Installation) -> None:
    """First bring-up dials the device over the LAN, on both channels.

    The overlay address answers only once the overlay daemon's container is on
    the device, and that container is what this run delivers. Where the device
    answers is the whole of what the knob decides, and it decides it for both
    providers that reach the gateway — the desired-state push over SSH and the
    controller's API — because they are the same box behind two ports, and an
    override that moved one of them would leave the run half able to reach it.
    """
    pulumi.runtime.set_all_config(dict(STACK_CONFIG) | {f'kluster:{physical.GATEWAY_BOOTSTRAP_HOST}': BOOTSTRAP_HOST})

    async with declaring():
        await physical.main()

    assert setup.inputs_of(DEVICE_SAMPLE)['host'] == BOOTSTRAP_HOST
    assert setup.inputs_of(f'{conventions.CLUSTER_NAME}-firewall-unifi')['apiUrl'] == f'https://{BOOTSTRAP_HOST}'
    assert setup.inputs_of(f'{conventions.CLUSTER_NAME}-routing-bgp')['api_url'] == f'https://{BOOTSTRAP_HOST}'
    # Nothing else about the channels moves — the pin in particular is a bare
    # key with no host name in front of it, so it matches the device at either
    # address (`test_device_files`).
    assert setup.inputs_of(DEVICE_SAMPLE)['port'] == 22


@pytest.mark.usefixtures('setup')
@pytest.mark.asyncio
async def test_a_bootstrap_host_that_is_a_name_is_refused_before_the_window_opens() -> None:
    """The one apply this knob exists for has no resolver behind it.

    The cutover window stops both home resolvers for its whole length, so a
    name is unresolvable at the only moment the key is read. Nothing later
    would catch it kindly: the providers would dial the name inside the window,
    after the device's live state has already moved. So the run refuses at the
    read, and says why rather than only that the value is wrong.
    """
    pulumi.runtime.set_all_config(dict(STACK_CONFIG) | {f'kluster:{physical.GATEWAY_BOOTSTRAP_HOST}': BOOTSTRAP_NAME})

    with pytest.raises(ValueError) as refused:
        await physical.main()
    assert str(refused.value).startswith(f'{physical.GATEWAY_BOOTSTRAP_HOST} ')


def test_the_pin_a_preview_shows_is_the_constant_the_repository_holds(ran: Run) -> None:
    """A pin nobody can read is a pin nobody reviews (rfc-002 §11).

    The key the device must present is a public key and a decision of this
    repository, so it is a constant rather than a configuration secret — which
    is what puts it in the preview a reviewer reads, in the clear, instead of
    behind the redaction a secret-typed value carries wherever it goes.
    """
    declared = ran.recorded.inputs_of(DEVICE_SAMPLE)['host_key']
    assert not isinstance(declared, dict), 'the pin reached the engine marked secret'


def test_the_device_is_told_to_keep_accepting_the_key_this_stack_dials_with(ran: Run) -> None:
    """The door this program comes through is one it declares, or an update closes it.

    `/root` is off `/data`, so the key that authorizes every push is exactly as
    perishable as the rest of the customization. The stack passes the public
    half of its own credential, and nothing else: the operator's keys are on
    the device already and the converger takes none of them away.
    """
    name = f'{conventions.CLUSTER_NAME}-{conventions.PHYSICAL}'
    _ = ran.recorded.inputs_of(f'{conventions.CLUSTER_NAME}-access-key-{name}')


def test_every_child_carries_its_components_name(ran: Run) -> None:
    """The rule, held on the whole program rather than on the census happening not to collide.

    The gateway is where it bites: the persistence mechanism declares a file on
    behalf of whichever component asked, and the URN places that file under the
    asker, so it is the asker's name the file carries (style/pulumi.md). A
    file named for the mechanism instead registers cleanly today -- one
    `SiteRouting`, one `AuthorizedKeys`, one `NspawnRuntime` -- and collides the
    day a second instance of one of them asks for a file of the same kind.
    """
    assert ran.recorded.children_not_named_for_their_component() == {}


def test_no_two_resources_claim_one_place_on_the_device(ran: Run) -> None:
    """One path on the device, one resource -- an invariant over the inputs, not over the names.

    Two components asking the mechanism for one `bin/` name, or one declaring a
    mounted file where another declares its converger, are two URNs at one
    path: the engine accepts the run, each `create` writes the file, and either
    `delete` takes it from under the other. Nothing in a name catches that
    (style/pulumi.md), so the program is read back by the place each device
    resource claims. The map is held complete first, since a device type it
    does not name is a type the census cannot see.
    """
    device_types = {typ for typ in ran.recorded.types if typ.startswith(DEVICE_TYPE_PREFIX)}
    assert device_types <= set(PLACES), device_types - set(PLACES)
    assert ran.recorded.places_claimed_more_than_once(PLACES) == {}


def test_every_machines_resources_wait_on_what_networkd_is_told(ran: Run) -> None:
    """No machine's file lands, and so no machine starts, before networkd's two files are on the device.

    A started machine is a port, and networkd under its defaults removes the
    firmware's policy rules from a port it configures. So each device resource
    of every machine the program declares, the overlay member's included,
    depends on the `.network` that holds the ports unmanaged and on the drop-in
    that turns networkd's foreign management off. The two are found by the
    places the runtime declares them at, and the machines by their component.
    """
    registrations = ran.recorded.registrations
    places = {
        persistence.networkd_source(persistence.NETWORKD_CONF, nspawn.NETWORKD_DROPIN),
        persistence.networkd_source(persistence.NETWORKD_NETWORK, nspawn.MACHINES_NETWORK),
    }
    told = {
        urn
        for urn, request in registrations.items()
        if request.type == DEVICE_FILE and ran.recorded.inputs_of(request.name, DEVICE_FILE)['path'] in places
    }
    assert len(told) == len(places), told
    containers = {urn for urn, request in registrations.items() if request.type == Container.__pulumi_type__}
    machine_resources = {
        urn: request
        for urn, request in registrations.items()
        if request.parent in containers and request.type.startswith(DEVICE_TYPE_PREFIX)
    }
    assert {request.parent for request in machine_resources.values()} == containers

    missing = {urn: sorted(told - set(request.dependencies)) for urn, request in machine_resources.items()}
    assert {urn: edges for urn, edges in missing.items() if edges} == {}


def test_the_network_file_waits_on_the_drop_in_that_turns_foreign_management_off(ran: Run) -> None:
    """On a push the drop-in lands first, so the restart the `.network` file's delivery causes is already guarded.

    That restart reconfigures whatever links `networkd` still manages, and
    under its defaults each such configuration removes the firmware's policy
    rules. Both files are found by the places the runtime declares them at.
    """
    registrations = ran.recorded.registrations

    def at(place: str) -> str:
        (urn,) = [
            urn
            for urn, request in registrations.items()
            if request.type == DEVICE_FILE and ran.recorded.inputs_of(request.name, DEVICE_FILE)['path'] == place
        ]
        return urn

    dropin = at(persistence.networkd_source(persistence.NETWORKD_CONF, nspawn.NETWORKD_DROPIN))
    network = at(persistence.networkd_source(persistence.NETWORKD_NETWORK, nspawn.MACHINES_NETWORK))

    assert dropin in registrations[network].dependencies


def test_no_two_resources_declare_one_image_file(ran: Run) -> None:
    """One file on the machine running the program, one `FactoryImage` -- the half of the rule a stack holds itself.

    An image's delete tells its own create's write apart from its
    replacement's and from no other resource's (`talos_factory.materialize`),
    so two images at one path would share a file that is the last writer's,
    and that writer's delete would take it from under the other. The stack's
    directory keeps other stacks off the path; within the stack only the
    inputs do, so the program is read back by the path each image declares.
    The installation names a schematic by its content, as the factory does,
    so two images of one artifact reach the census at one path whatever
    their resource names.
    """
    image_type = stated_type(FactoryImage)
    assert image_type in ran.recorded.types, 'the census reads no image at all'
    assert ran.recorded.places_claimed_more_than_once({image_type: 'path'}) == {}


@pytest.mark.asyncio
async def test_the_peer_forward_waits_for_qbittorrent_to_run_on_the_worker(setup: Installation) -> None:
    """With `qbittorrentOnWorker` absent, the peer port's forward is not declared.

    That is the state of every apply before qbittorrent's own wave, the
    gateway cutover window's included (physical/gateway.md §4.2 rule 6).
    Nothing else goes with the forward: the pinhole names the worker's own
    address, which nothing else holds.
    """
    pulumi.runtime.set_all_config(
        {key: value for key, value in STACK_CONFIG.items() if key != f'kluster:{physical.QBITTORRENT_ON_WORKER}'}
    )

    async with declaring():
        await physical.main()

    declared = setup.names_declared
    assert f'{conventions.CLUSTER_NAME}-firewall-peer-v4' not in declared
    assert 'unifi:index/portForward:PortForward' not in setup.types
    assert f'{conventions.CLUSTER_NAME}-firewall-peer-v6' in declared
    assert f'{conventions.CLUSTER_NAME}-firewall-network' in declared


def test_the_peer_forward_lands_on_the_worker_once_qbittorrent_runs_there(ran: Run) -> None:
    """With the key set, the forward is back and sends the peer port to the worker.

    The destination is the worker's node address, which the cluster masquerades
    the application's outbound peer traffic to, on the port the census holds at
    both ends.
    """
    forward = ran.recorded.inputs_of(f'{conventions.CLUSTER_NAME}-firewall-peer-v4')
    pinhole = ran.recorded.inputs_of(f'{conventions.CLUSTER_NAME}-firewall-peer-v6')['destination']
    assert int(forward['dstPort']) == int(forward['fwdPort']) == int(pinhole['port'])


def test_the_gateway_routes_ipv6_through_the_link_local_the_workers_declared_mac_forms(ran: Run) -> None:
    """The next hop the routing configuration sets is the one the worker's interface will form.

    The worker forms its link-local from the MAC its domain declares, and the
    gateway routes every IPv6 VIP through the address the session names. A next
    hop that is not that address installs routes that go nowhere, and the
    session stays up and reports nothing, so the two are read here off what
    the run declared: the domain's interface and the configuration the
    gateway's controller is given.
    """
    domain = f'{conventions.CLUSTER_NAME}-{conventions.HOMELAB_NODE}'
    (interface,) = ran.recorded.inputs_of(domain, 'libvirt:index/domain:Domain')['networkInterfaces']
    config = _unwrapped(ran.recorded.inputs_of(f'{conventions.CLUSTER_NAME}-routing-bgp')['config'])

    next_hops = re.findall(r'^ set ipv6 next-hop local (\S+)$', config, re.M)
    assert next_hops == [str(conventions.eui64_link_local(interface['mac']))]


@pytest.mark.usefixtures('setup')
@pytest.mark.asyncio
async def test_a_flag_that_is_not_a_boolean_refuses_the_run() -> None:
    """A misspelled value is not read as absent.

    Read as absent, a misspelled value would leave the forward undeclared after
    the wave that set it: qbittorrent on the worker with no inbound IPv4, and
    nothing reporting it.
    """
    pulumi.runtime.set_all_config({**STACK_CONFIG, f'kluster:{physical.QBITTORRENT_ON_WORKER}': 'yes'})

    with pytest.raises(pulumi.ConfigTypeError, match=physical.QBITTORRENT_ON_WORKER):
        await physical.main()


def test_the_pinhole_admits_the_address_the_run_derives_from_the_read_prefix(ran: Run) -> None:
    """The pinhole is declared from the first apply, naming the worker's address under the prefix the run read.

    No key holds the address: the read of the delegated prefix is part of the
    run, so the pinhole carries the derived address, on the port the census
    holds, into the zone the worker sits in. The port is not configured beside
    it: two firewall rules name it and they have to agree, so it is the port of
    the exposure census's row through the site's forward, in `conventions`
    (rfc-002 §11).
    """
    destination = ran.recorded.inputs_of(f'{conventions.CLUSTER_NAME}-firewall-peer-v6')['destination']
    assert destination['ips'] == [WORKER_GUA]


@pytest.mark.usefixtures('setup')
@pytest.mark.asyncio
async def test_a_compartment_that_does_not_exist_yet_names_the_command_that_makes_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The one state the mapping can be in that the stack cannot act on: the
    # compartment is named but has never been created, so there is no OCID to
    # declare anything in. What matters is that the refusal names the command
    # that produces one -- a lookup failure here would say nothing at all.
    from credentials_command_tree import named_leaves

    from kluster.scripts.credentials import derived

    with_compartment(monkeypatch, conventions.Compartment(consumer=conventions.PHYSICAL, name=COMPARTMENT.name))

    with pytest.raises(conventions.CompartmentMissing) as refusal:
        await physical.main()
    assert named_leaves(str(refusal.value)) == [('derived', derived.OCI_PHYSICAL_ROW, 'mint')]


class ExportedPhysical(Recorder):
    """A `physical` whose StackReference hands out exactly what the program exported.

    Each output's value is the one the program exported, resolved, so a read of
    a name the program never exported is an absence -- which the `dns` anchors
    refuse by name -- rather than an invented address.
    """

    def __init__(self, exported: dict[str, object]) -> None:
        super().__init__()
        self.exported = exported

    def computed(self, args: pulumi.runtime.MockResourceArgs) -> dict[str, Any]:
        if args.typ == 'pulumi:pulumi:StackReference':
            return {'outputs': self.exported}
        return {}


@pytest.mark.usefixtures('setup')
@pytest.mark.asyncio
async def test_every_output_dns_reads_across_the_reference_is_one_this_program_exports(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The seam between the two programs, held by running both.

    Both spell the names from `conventions.PHYSICAL_OUTPUTS`, so what is left
    to disagree is the programs themselves: an export this one dropped, or a
    member `dns` reads that nothing here writes under. The anchors are declared
    against a reference carrying this program's exports, resolved, and nothing
    else. An output the reference does not carry is one the anchors refuse,
    naming it (`ValueError`), so a dropped export fails the run here;
    and each anchor is checked to carry the address of its own family, or a
    dual-stack anchor could be two records of one family.
    """
    from kluster.stacks import dns

    exported: dict[str, object] = {}

    def record(name: str, value: object) -> None:
        exported[name] = value

    monkeypatch.setattr(physical.pulumi, 'export', record)
    async with declaring():
        await physical.main()
    resolved = {name: await pulumi.Output.from_input(value).future() for name, value in exported.items()}

    pulumi.runtime.set_all_config({f'kluster:{conventions.CLOUDFLARE_API_TOKEN}': 'a-zones-token'})
    reader = await run_under_backstop(ExportedPhysical(resolved), stack='dns')
    async with declaring():
        await dns.main()

    anchors = [
        reader.inputs_of(f'{conventions.ZONE_PRIMARY}-{anchor}-{family}')['content']
        for anchor, family in (
            (conventions.ANCHOR_CLUSTER, 'a'),
            (conventions.ANCHOR_CLUSTER, 'aaaa'),
            (conventions.ANCHOR_VIP1, 'a'),
        )
    ]
    assert anchors == [LB_ADDRESS, LB_ADDRESS_V6, VIP1_ADDRESS]


def test_the_program_exports_every_name_the_enumeration_carries_and_nothing_else(ran: Run) -> None:
    """`PHYSICAL_OUTPUTS` is the contract and the export its implementation, both ways.

    A member nothing exports is what its reader receives as `None`; an export
    under a name the enumeration does not carry is one no reader can ask for.
    Either passes the type checker, so the run is what holds them together.
    """
    assert set(ran.exported) == set(conventions.PHYSICAL_OUTPUTS)


@on_the_runs_loop
async def test_the_workers_gua_is_exported_as_the_run_derives_it(ran: Run) -> None:
    """The worker's own pool and a `SiteForward` port's Service read it across the reference (rfc-008 §4.1).

    It is the address the gateway's pinhole names too, derived from the prefix
    the run read, so the pool, the Service and the pinhole agree on one address.
    """
    exported = cast('pulumi.Output[str]', ran.exported[conventions.PHYSICAL_OUTPUTS.worker_gua])
    assert await exported.future() == WORKER_GUA


@pytest.mark.asyncio
async def test_every_cloud_nodes_vnic_and_gua_are_exported_under_its_name(
    setup: Installation, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The `internet` pool's IPv6 members (rfc-007 §4.4), and the VNICs OCI's VNIC series are named by.

    One of each per cloud node, keyed by the node and carrying that node's own
    primary VNIC and the address it reads back with; the worker holds no
    member of that pool. The installation answers one VNIC, and one GUA, for
    every instance, so this case gives each instance a VNIC of its own and
    each VNIC a GUA of its own: an export that handed every node one node's
    VNIC or address, or crossed two, fails on the node that carries it.
    """
    guas = {
        f'ocid1.vnic.{conventions.CLUSTER_NAME}-{node}_id': f'2001:db8:1::{index + 1:x}'
        for index, node in enumerate(conventions.CLOUD_NODES)
    }
    answer = setup.answer

    def own_vnics(args: pulumi.runtime.MockCallArgs) -> dict[str, Any]:
        fields = cast('dict[str, Any]', args.args)
        match args.token:
            case 'oci:Core/getVnicAttachments:getVnicAttachments':
                return {'vnicAttachments': [{'vnicId': f'ocid1.vnic.{fields["instanceId"]}'}]}
            case 'oci:Core/getVnic:getVnic':
                return {'ipv6addresses': [guas[str(fields['vnicId'])]]}
            case _:
                return answer(args)

    monkeypatch.setattr(setup, 'answer', own_vnics)
    exported: dict[str, object] = {}

    def record(name: str, value: object) -> None:
        exported[name] = value

    monkeypatch.setattr(physical.pulumi, 'export', record)

    await physical.main()

    exports = cast('dict[str, pulumi.Output[str]]', exported[conventions.PHYSICAL_OUTPUTS.node_guas])
    assert {node: await gua.future() for node, gua in exports.items()} == {
        node: guas[f'ocid1.vnic.{conventions.CLUSTER_NAME}-{node}_id'] for node in conventions.CLOUD_NODES
    }
    vnics = cast('dict[str, pulumi.Output[str]]', exported[conventions.PHYSICAL_OUTPUTS.vnic_ids])
    assert {node: await vnic.future() for node, vnic in vnics.items()} == {
        node: f'ocid1.vnic.{conventions.CLUSTER_NAME}-{node}_id' for node in conventions.CLOUD_NODES
    }


@pytest.mark.asyncio
async def test_every_cloud_nodes_volumes_are_exported_under_the_node_that_holds_them(
    setup: Installation, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What names a block-volume series by node and volume, which OCI names by the volume's OCID alone.

    Every cloud node carries its boot volume under `BOOT_VOLUME`, each one the
    OCID its own instance reports, and every block volume sits under the node
    its attachment lands on, carrying the OCID that attachment attaches. The
    installation answers no boot volume at all, so this case gives each
    instance one of its own. The committed table attaches one volume, so this
    case adds a row on a node the table leaves bare, and the volumes are then
    on two nodes: a map that handed every node one node's boot volume, or
    filed a block volume under a node it is not attached to, fails on the
    entry that carries it.
    """
    bare = [
        node
        for node in conventions.CLOUD_NODES
        if node not in {row.attached_node for row in conventions.NODE_VOLUMES.values()}
    ]
    monkeypatch.setattr(
        conventions,
        'NODE_VOLUMES',
        {
            **conventions.NODE_VOLUMES,
            'scratch': conventions.NodeVolumeEntry(node=bare[-1], size_gb=10, directory='data'),
        },
    )
    computed = setup.computed

    def own_boot_volumes(args: pulumi.runtime.MockResourceArgs) -> dict[str, Any]:
        fields = computed(args)
        if args.typ == 'oci:Core/instance:Instance':
            return fields | {'bootVolumeId': f'ocid1.bootvolume.{args.name}'}
        return fields

    monkeypatch.setattr(setup, 'computed', own_boot_volumes)
    exported: dict[str, object] = {}

    def record(name: str, value: object) -> None:
        exported[name] = value

    monkeypatch.setattr(physical.pulumi, 'export', record)

    async with declaring():
        await physical.main()

    node_of_instance = {instance: node for node, instance in INSTANCE_IDS.items()}
    expected = {
        node: {conventions.BOOT_VOLUME: f'ocid1.bootvolume.{conventions.CLUSTER_NAME}-{node}'}
        for node in conventions.CLOUD_NODES
    }
    for name in conventions.NODE_VOLUMES:
        attachment = setup.inputs_of(f'{conventions.CLUSTER_NAME}-{name}-attachment')
        expected[node_of_instance[attachment['instanceId']]][name] = attachment['volumeId']
    exports = cast('dict[str, dict[str, pulumi.Output[str]]]', exported[conventions.PHYSICAL_OUTPUTS.volume_ids])
    assert {
        node: {volume: await ocid.future() for volume, ocid in volumes.items()} for node, volumes in exports.items()
    } == expected


@on_the_runs_loop
async def test_the_ci_join_credentials_are_exported_under_the_names_the_slot_map_reads(ran: Run) -> None:
    """The identities CI joins the overlay with, by the names `derived sync` reads.

    The slot map's half of that contract is a stack output name
    (`slots.StateRead`) and this program's half is the export. Both spell it
    from `conventions.PHYSICAL_OUTPUTS`, so what this holds is the map rather
    than the spelling: that it declares a read of every identity export, and
    that every read it declares of this stack names a member of the
    enumeration -- the case above holds members to exports, so a row can then only name
    something the program exports. The map's own tests supply the output by
    hand, so a read of an export this program dropped would otherwise surface
    first as a bring-up that cannot fill `ZEROTIER_IDENTITY`. Which member each export carries is part
    of the contract rather than cosmetic: an identity live in two jobs at once
    flaps, which is why there is one per joining stack (gateway.md §2.6). The
    marking is checked for the same reason it is on the cluster credentials
    below — a join credential printed into a deployment log is a leaked one.
    """
    from kluster.scripts.credentials import slots

    contracted = {
        row.source.output
        for row in slots.ROWS.values()
        if isinstance(row.source, slots.StateRead) and row.source.stack == slots.PHYSICAL_STACK
    }
    # The map reads every identity export there is -- one it did not would
    # join no job, having no secret pushed -- and everything the map reads out
    # of this stack's state, identities or not, is a name the enumeration
    # carries.
    assert contracted >= set(conventions.PHYSICAL_OUTPUTS.ci_identity.values())
    assert contracted <= set(conventions.PHYSICAL_OUTPUTS)

    for member, output in conventions.PHYSICAL_OUTPUTS.ci_identity.items():
        identity = cast('pulumi.Output[str]', ran.exported[output])
        assert await identity.is_secret()
        assert await identity.future() == f'{conventions.CLUSTER_NAME}-identity-{member}-secret'


@on_the_runs_loop
async def test_the_cluster_credentials_are_exported_and_stay_secret(ran: Run) -> None:
    """The two outputs every stack that speaks to the cluster is built on.

    They are cluster-admin credentials, so the interesting half of this is not
    that they exist but that they carry their secret marking all the way out to
    the stack export — an export that lost it would print the cluster's keys in
    a deployment log.
    """
    kubeconfig = cast('pulumi.Output[str]', ran.exported[conventions.PHYSICAL_OUTPUTS.kubeconfig])
    talosconfig = cast('pulumi.Output[str]', ran.exported[conventions.PHYSICAL_OUTPUTS.talosconfig])
    assert await kubeconfig.is_secret()
    assert await talosconfig.is_secret()
    assert await kubeconfig.future() == KUBECONFIG
    assert await talosconfig.future() == TALOSCONFIG


def test_the_worker_is_configured_through_the_cluster_endpoint(ran: Run) -> None:
    """The worker's apid is reached without a route to its LAN address.

    apid routes by the node a call names, so the worker's configuration apply
    names the cluster-VLAN address the machine answers on and dials the
    balancer, which forwards the machine API port to whichever control plane it
    likes; that control plane proxies the call the rest of the way over the
    mesh. Nothing outside the site therefore needs a path to the worker, which
    is why a continuous-integration run whose flow rules name no Talos node
    can still carry a worker configuration change.
    """
    worker = ran.recorded.inputs_of(f'{conventions.CLUSTER_NAME}-{conventions.HOMELAB_NODE}-config')
    assert worker['endpoint'] == LB_ADDRESS
    # And the balancer forwards the machine API, or the endpoint above is a
    # closed door: the port is one of the two it declared a listener on.
    assert conventions.MANAGEMENT_PORTS.talos in listener_ports(ran.recorded)


def test_no_talos_call_is_dialed_into_the_cluster_vlan(ran: Run) -> None:
    """A run names the worker's address, and dials none on its VLAN.

    No managed route names the cluster VLAN, a run installs none to it, and
    the flow rules give a run no leg into it (physical/gateway.md §2.2,
    §2.3), so a Talos call the run dialed at an address there would fail
    from continuous integration while passing from a workstation. Every address one
    is dialed at is read here (`talos_dialed`), the worker's apply among them.
    """
    invoked = ran.recorded.invoked
    dialed = talos_dialed(ran.recorded)
    assert LB_ADDRESS in dialed
    assert {token for token, args in invoked if 'endpoints' in args} >= {
        'talos:cluster/getHealth:getHealth',
        'talos:client/getConfiguration:getConfiguration',
    }
    assert not [address for address in dialed if ip_address(address) in conventions.CLUSTER_VLAN.v4], dialed


def talos_dialed(recorded: Installation) -> list[str]:
    """Every address a Talos call of the run is dialed at: each resource's `endpoint`, each invoke's `endpoints`."""
    dialed = [
        str(declaration.inputs['endpoint'])
        for declaration in recorded.declared
        if declaration.typ.startswith('talos:') and 'endpoint' in declaration.inputs
    ]
    return dialed + [
        str(endpoint)
        for token, args in recorded.invoked
        if token.startswith('talos:')
        for endpoint in args.get('endpoints', ())
    ]


def rendered(configuration: dict[str, Any]) -> list[dict[str, Any]]:
    """The patches one machine configuration was rendered from, as documents."""
    return [json.loads(str(patch)) for patch in cast('list[Any]', configuration['configPatches'])]


def apid_sans(configuration: dict[str, Any]) -> set[str]:
    """What one rendering puts into apid's certificate: `machine.certSANs` of its `v1alpha1` patches."""
    return {
        str(san)
        for document in rendered(configuration)
        if 'kind' not in document
        for san in cast('list[Any]', document.get('machine', {}).get('certSANs', []))
    }


def api_server_sans(configuration: dict[str, Any]) -> set[str]:
    """What one rendering puts into the API server's certificate, beside what Talos adds itself."""
    return {
        str(san)
        for document in rendered(configuration)
        if 'kind' not in document
        for san in cast('list[Any]', document.get('cluster', {}).get('apiServer', {}).get('certSANs', []))
    }


def api_server_flags(configuration: dict[str, Any], flag: str) -> list[str]:
    """The entries one rendering lists for a flag of the API server, in order; Talos repeats the flag for each."""
    return [
        str(entry)
        for document in rendered(configuration)
        if 'kind' not in document
        for entry in cast(
            'list[Any]', document.get('cluster', {}).get('apiServer', {}).get('extraArgs', {}).get(flag, [])
        )
    ]


def test_every_address_a_talos_call_dials_is_in_every_control_planes_apid_certificate(ran: Run) -> None:
    """A call verifies apid's certificate against the address it dialed, on whichever control plane answers.

    Every control-plane rendering of the run is read, which is what each
    node boots with and day 1 applies. The installation gives the balancer an
    address no other resource holds, so a call dialed anywhere but the
    balancer fails here.
    """
    dialed = set(talos_dialed(ran.recorded))
    assert dialed, 'the run dialed no Talos call'
    control_planes = [it for it in ran.recorded.configurations if it['machineType'] == 'controlplane']
    assert len(control_planes) == len(conventions.CLOUD_NODES), 'a control plane rendering is missing'
    for configuration in control_planes:
        assert dialed <= apid_sans(configuration), dialed


@pytest.mark.asyncio
async def test_every_control_plane_is_ready_for_the_address_reserved_for_the_balancer(
    setup: Installation, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The address the balancer is created with next is in both certificates of every control plane, and signs its tokens.

    It is found from the balancer's own registration, and each reserved
    address of the run reads back apart from the others, so the dedicated
    VIP's in its place fails here. The two lists carry it beside the address
    the balancer holds now, and no call is dialed at it yet.

    Talos hands the API server the cluster endpoint as its one issuer and
    audience, and what a configuration lists replaces that. So the endpoint
    each configuration is generated with has to be an entry, spelled as it is
    there, or every token signed before the change is refused, and the
    endpoint the reserved address makes has to be the first, which signs.
    """
    computed = setup.computed
    addresses: dict[str, str] = {}

    def with_addresses(args: pulumi.runtime.MockResourceArgs) -> dict[str, Any]:
        outputs = computed(args)
        if args.typ == 'oci:Core/publicIp:PublicIp':
            outputs['ipAddress'] = addresses[f'{args.name}_id'] = f'the address of {args.name}'
        return outputs

    monkeypatch.setattr(setup, 'computed', with_addresses)
    async with declaring():
        await physical.main()

    (balancer,) = setup.of_type('oci:NetworkLoadBalancer/networkLoadBalancer:NetworkLoadBalancer')
    (reserved,) = [addresses[entry['id']] for entry in balancer.inputs['reservedIps']]
    assert len(addresses) > 1, f'the run declares one address only, so this case tells none apart: {addresses}'
    control_planes = [it for it in setup.configurations if it['machineType'] == 'controlplane']
    assert len(control_planes) == len(conventions.CLOUD_NODES), 'a control plane rendering is missing'
    for configuration in control_planes:
        assert apid_sans(configuration) == api_server_sans(configuration) == {LB_ADDRESS, reserved}
        current = str(configuration['clusterEndpoint'])
        assert LB_ADDRESS in current, current
        signs_and_accepts = [current.replace(LB_ADDRESS, reserved), current]
        assert api_server_flags(configuration, 'service-account-issuer') == signs_and_accepts
        assert api_server_flags(configuration, 'api-audiences') == signs_and_accepts
    assert reserved not in talos_dialed(setup)


#: Each cloud node's private and public address, as the case below has the
#: installation answer its instance with: distinct per node and per kind, so a
#: name that crossed two nodes or took the public address names a wrong one.
NODE_PRIVATE = {node: f'10.20.0.{index + 11}' for index, node in enumerate(conventions.CLOUD_NODES)}
NODE_PUBLIC = {node: f'198.51.100.{index + 11}' for index, node in enumerate(conventions.CLOUD_NODES)}


@pytest.mark.asyncio
async def test_every_node_a_talos_call_names_is_an_address_that_node_holds(
    setup: Installation, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A control plane forwards a call to the node it names and verifies it against that name.

    A node's certificate carries the addresses it holds on its links, and a
    cloud node's public IPv4 is a mapping on none of them. So each apply names
    its own node by an address that node holds: a cloud node's private
    address, which the platform leases onto its VNIC, and the worker's own
    static address. The bootstrap and the kubeconfig read name the first
    control plane, and the health check and the client configuration name
    every node as the applies do, which is how the gate matches them to the
    addresses Kubernetes reports.
    """
    computed = setup.computed

    def with_addresses(args: pulumi.runtime.MockResourceArgs) -> dict[str, Any]:
        outputs = computed(args)
        for node in conventions.CLOUD_NODES:
            if args.typ == 'oci:Core/instance:Instance' and args.name == f'{conventions.CLUSTER_NAME}-{node}':
                outputs |= {'privateIp': NODE_PRIVATE[node], 'publicIp': NODE_PUBLIC[node]}
        return outputs

    monkeypatch.setattr(setup, 'computed', with_addresses)
    async with declaring():
        await physical.main()

    worker = [it for it in setup.configurations if it['machineType'] == 'worker']
    held = {
        **{node: {address} for node, address in NODE_PRIVATE.items()},
        conventions.HOMELAB_NODE: {
            str(address['address']).partition('/')[0]
            for configuration in worker
            for document in rendered(configuration)
            if document.get('kind') == 'LinkConfig'
            for address in document['addresses']
        },
    }
    for node, addresses in held.items():
        assert addresses, f'{node} holds no address the run declares'
        assert setup.inputs_of(f'{conventions.CLUSTER_NAME}-{node}-config')['node'] in addresses, node
    first = held[conventions.CLOUD_NODES[0]]
    assert setup.inputs_of(f'{conventions.CLUSTER_NAME}-bootstrap')['node'] in first
    assert setup.inputs_of(f'{conventions.CLUSTER_NAME}-kubeconfig')['node'] in first
    invoked = dict(setup.invoked)
    health = invoked['talos:cluster/getHealth:getHealth']
    names = [*health['controlPlaneNodes'], *health['workerNodes']]
    names += invoked['talos:client/getConfiguration:getConfiguration']['nodes']
    every = {address for addresses in held.values() for address in addresses}
    assert [name for name in names if name not in every] == [], set(NODE_PUBLIC.values()) & set(names)


#: The type a balancer backend is registered under.
BACKEND = 'oci:NetworkLoadBalancer/backend:Backend'


def test_no_talos_call_is_registered_without_the_forward_it_is_dialed_through(ran: Run) -> None:
    """The balancer's machine-API listener and every backend behind it come before any call through them.

    The address a call dials exists before the forward does, so no input
    carries the order: a call whose registration does not depend on the
    listener and on each control plane's backend can start while the balancer
    forwards to nothing. The forward is read off the run: the IPv4 listener on
    the machine API's port, and the backends on that port that name an
    instance.
    """
    recorded = ran.recorded
    port = conventions.MANAGEMENT_PORTS.talos

    def urns(typ: str, names: set[str]) -> set[str]:
        return {urn for urn, request in recorded.registrations.items() if request.type == typ and request.name in names}

    listener = urns(
        LISTENER,
        {name for name, it in recorded.by_name(LISTENER).items() if it['port'] == port and it['ipVersion'] == 'IPV4'},
    )
    backends = urns(
        BACKEND, {name for name, it in recorded.by_name(BACKEND).items() if it['port'] == port and 'targetId' in it}
    )
    assert len(listener) == 1
    assert len(backends) == len(conventions.CLOUD_NODES)
    calls = {
        declaration.name
        for declaration in recorded.declared
        if declaration.typ.startswith('talos:') and 'endpoint' in declaration.inputs
    }
    assert calls, 'the run made no Talos call'
    for name in sorted(calls):
        assert listener | backends <= set(recorded.depends_on(name)), name


#: What stands in for `ci-stack physical` when a case runs a runbook block over
#: the program's URNs: `stack --show-urns` lists them as the CLI does, one
#: `URN:` line each, `stack export` prints a state that holds nothing, and
#: `refresh` and `up` each record their arguments instead of running. The
#: cloud's own tools, `credentials`, do nothing.
CI_STACK_STAND_IN = """\
mise() {
    if [ "${*:1:7}" != 'x uv -- uv run ci-stack physical' ]; then
        command mise "$@"
        return
    fi
    shift 7
    case "$1" in
        stack) if [ "$2" = export ]; then echo '{}'; else sed 's/^/    URN: /' "$URNS"; fi ;;
        refresh) shift; printf '%s\\n' "$@" > "$REFRESHED" ;;
        up) shift; printf '%s\\n' "$@" > "$ARGS" ;;
    esac
}
credentials() { :; }
"""


def test_the_recoverys_first_run_targets_cp3s_instance_and_everything_in_state_that_names_it(
    ran: Run, tmp_path: Path
) -> None:
    """Run 1's block, run over the program's own URNs, targets the instance and its every dependent but Talos.

    A dependent left out of the targeted refresh and `up` that re-create the
    instance keeps naming the terminated one, and is never moved to the new
    instance. Talos day 1 depends on the instance as well, and is the one
    dependent run 1 leaves out: it is in no state when the recovery runs, so
    leaving it untargeted leaves it uncreated. The dependents are read off
    the run, transitively, so a backend on a new port or a volume attached
    to the node is one the block has to select too. `tests/test_node_replacement_engine.py` holds what
    the engine then does with these flags.
    """
    registrations = ran.recorded.registrations
    engine = engine_urns(registrations)
    (instance,) = [
        urn
        for urn, request in registrations.items()
        if request.type == 'oci:Core/instance:Instance' and request.name == f'{conventions.CLUSTER_NAME}-cp3'
    ]

    def edges(urn: str) -> set[str]:
        request = registrations[urn]
        found = set(request.dependencies)
        for dependencies in request.propertyDependencies.values():
            found.update(dependencies.urns)
        return found

    dependents = {instance}
    grown = True
    while grown:
        more = {urn for urn in registrations if urn not in dependents and edges(urn) & dependents}
        dependents |= more
        grown = bool(more)
    cloud = {engine[urn] for urn in dependents if not registrations[urn].type.startswith('talos:')}
    assert len(cloud) > 1, 'no backend names the instance'

    (block,) = [
        block
        for block in re.findall(r'```sh\n(.*?)```', RUNBOOK.read_text(), re.DOTALL)
        if 'ci-stack physical up' in block and 'Instance::kluster-cp3' in block
    ]
    urns = tmp_path / 'urns'
    _ = urns.write_text(''.join(f'{urn}\n' for urn in engine.values()))
    refreshed = tmp_path / 'refreshed'
    arguments = tmp_path / 'arguments'
    locations = f"URNS='{urns}' REFRESHED='{refreshed}' ARGS='{arguments}'\n"
    # In a directory of its own: the block writes its list under `.claude/`.
    _ = process_sessions.run(
        ['bash', '-c', locations + CI_STACK_STAND_IN + block], timeout=60, cwd=tmp_path, check=True
    )
    for ran_with in (arguments, refreshed):
        assert ran_with.exists(), f'the block ran no step that wrote {ran_with.name}'
        passed = ran_with.read_text().splitlines()
        assert {argument.removeprefix('--target=') for argument in passed if argument.startswith('--target=')} == cloud


def test_each_component_the_runbook_excludes_is_excluded_whole_and_alone(ran: Run) -> None:
    """A component exclusion the runbook spells (the recovery's `…:Gateway**`) selects that component's subtree.

    An exclusion that names a type the program does not declare excludes
    nothing and is no error, and the recovery's second run leaves the
    gateway out so that it writes nothing to the controller or the device
    (physical/gateway-cutover.md §4 step 5). Each pattern is read off the
    runbook and matched against the run's URNs as the engine spells them,
    which qualify a type by the whole chain of parents' types.
    """
    registrations = ran.recorded.registrations

    def below(urn: str, top: str) -> bool:
        parent = registrations[urn].parent
        return parent == top or (parent in registrations and below(parent, top))

    engine = engine_urns(registrations)
    patterns = sorted(
        set(re.findall(r"'(urn:pulumi:[^'$]*:([A-Za-z0-9]+:[A-Za-z0-9]+:[A-Za-z0-9]+)\*\*)'", RUNBOOK.read_text()))
    )
    assert {component for _, component in patterns} >= {Gateway.__pulumi_type__}
    for pattern, component in patterns:
        (top,) = [urn for urn in registrations if registrations[urn].type == component]
        subtree = {top} | {urn for urn in registrations if below(urn, top)}
        selected = {urn for urn in registrations if _selects(pattern, engine[urn])}
        assert selected == subtree, pattern


#: What stands in for `mise` when a case runs the retirement's block
#: (physical/gateway-cutover.md §7). Under `ci-stack physical`, `stack export`
#: prints the state the case built, and `preview` and `up` each record their
#: arguments instead of running; `mise x --` runs the pinned tool it is handed.
RETIREMENT_STAND_IN = """\
mise() {
    if [ "$1 $2" = 'x --' ]; then
        shift 2
        "$@"
        return
    fi
    [ "${*:1:7}" = 'x uv -- uv run ci-stack physical' ] || return 99
    shift 7
    case "$1" in
        stack) cat "$STATE" ;;
        preview) shift; printf '%s\\n' "$@" > "$PREVIEWED" ;;
        up) shift; printf '%s\\n' "$@" > "$APPLIED" ;;
        *) return 99 ;;
    esac
}
"""


def test_the_retirements_run_targets_every_resource_whose_state_dependencies_name_a_retired_one(
    ran: Run, tmp_path: Path
) -> None:
    """The retirement's block, run over a state the program wrote, targets each dependent of the four it deletes.

    The engine deletes a resource named under `--target` only when nothing
    outside the targets still depends on it in the state, so the run that
    retires the routing files targets every resource whose state names one
    of them, and the block reads those off the state. The state is built
    from the run as the program wrote it before the retirement: the files
    the runbook retires sit under `SiteRouting`, the program declares none
    of them now, and a dependency on a component reaches the engine as one
    on each resource under it (the SDK expands it), so a resource that
    names `SiteRouting`'s configuration today named the retired files as
    well when they were its children. The block's preview and `up` have to
    name the same targets, or the preview proves the wrong command.
    """
    pinned_tools.require('jq')
    registrations = ran.recorded.registrations
    engine = engine_urns(registrations)
    (block,) = [
        block for block in re.findall(r'```sh\n(.*?)```', RUNBOOK.read_text(), re.DOTALL) if 'RETIRED=(' in block
    ]
    listed = re.search(r'^RETIRED=\((.*?)^\)', block, re.MULTILINE | re.DOTALL)
    assert listed is not None, block
    retired = re.findall(r"'([^']*)'", listed[1])
    assert retired, block

    (routing,) = [urn for urn, request in registrations.items() if request.type == SiteRouting.__pulumi_type__]
    below_routing = {urn for urn, request in registrations.items() if request.parent == routing}
    assert below_routing, 'SiteRouting declares no resource'
    for urn in retired:
        assert urn not in engine.values(), f'the program still declares {urn}'
        assert urn.rsplit('::', 1)[0].rsplit('$', 1)[0] == engine[routing].rsplit('::', 1)[0], urn

    def named(urns: Any) -> list[str]:
        return sorted(engine[urn] for urn in urns if urn)

    waiting = {urn for urn, request in registrations.items() if below_routing & set(request.dependencies)}
    state: list[dict[str, Any]] = [
        {
            'urn': engine[urn],
            'type': request.type,
            'parent': engine.get(request.parent),
            'deletedWith': engine.get(request.deletedWith),
            'dependencies': named(request.dependencies) + (retired if urn in waiting else []),
            'propertyDependencies': {key: named(value.urns) for key, value in request.propertyDependencies.items()},
        }
        for urn, request in registrations.items()
    ]
    state += [
        {'urn': urn, 'type': urn.split('::')[2].rsplit('$', 1)[1], 'parent': engine[routing], 'dependencies': retired}
        for urn in retired
    ]
    dependents = {
        resource['urn']
        for resource in state
        if resource['urn'] not in retired and set(resource['dependencies']) & set(retired)
    }
    assert dependents, 'nothing in the run waits on SiteRouting, so the state names no dependent'

    files = {name: tmp_path / name for name in ('state', 'previewed', 'applied')}
    _ = files['state'].write_text(json.dumps({'deployment': {'resources': state}}))
    locations = f"STATE='{files['state']}' PREVIEWED='{files['previewed']}' APPLIED='{files['applied']}'\n"
    _ = process_sessions.run(['bash', '-c', locations + RETIREMENT_STAND_IN + block], timeout=60, check=True)
    previewed = files['previewed'].read_text().splitlines()
    applied = files['applied'].read_text().splitlines()
    assert previewed == applied
    flags = list(zip(applied[::2], applied[1::2], strict=True))
    assert {flag for flag, _ in flags} == {'-t'}, applied
    targets = [value for _, value in flags]
    assert len(targets) == len(set(targets)), targets
    declared = set(targets) - set(retired) - dependents
    assert declared <= set(engine.values()), sorted(declared - set(engine.values()))
    assert set(retired) | dependents <= set(targets)


def listener_ports(setup: Installation) -> set[int]:
    """The ports the balancer declared a listener on, out of the run."""
    return {int(inputs['port']) for inputs in setup.by_name(LISTENER).values()}


def test_the_cluster_endpoint_names_a_port_the_balancer_forwards_and_the_nodes_open(ran: Run) -> None:
    """One structure, three declarations: the endpoint, the listener, the opening.

    The endpoint every machine configuration names is the balancer's address on
    the Kubernetes API port. That port is worth nothing unless the balancer
    forwards it and the nodes accept it, and the three are declared in three
    places -- this program, the balancer component, the Talos firewall patch --
    so what is held is that the run's own declarations agree, read off the
    run: the URL's port is among the listeners, and among the firewall's
    openings. The scheme is the earned literal: the machine configuration
    takes an HTTPS URL, and a bare address here is a cluster that never
    forms.
    """
    assert ran.recorded.configurations, 'no machine configuration was rendered'
    for configuration in ran.recorded.configurations:
        endpoint = str(configuration['clusterEndpoint'])
        parts = urlsplit(endpoint)
        assert parts.scheme == 'https', endpoint
        assert parts.hostname == LB_ADDRESS, endpoint
        assert parts.port in listener_ports(ran.recorded), endpoint
        assert parts.port in firewall_openings(configuration), endpoint


def firewall_openings(configuration: dict[str, Any]) -> set[int]:
    """Every port one machine's ingress firewall opens, out of its rendered patches."""
    documents = [json.loads(str(patch)) for patch in cast('list[Any]', configuration['configPatches'])]
    return {
        int(port)
        for document in documents
        if document.get('kind') == 'NetworkRuleConfig'
        for port in document['portSelector']['ports']
    }


LISTENER = 'oci:NetworkLoadBalancer/listener:Listener'


#: The instance id the mock answers a node's declaration with, which is how an
#: attachment can be asserted to have landed on the node the volume table names.
INSTANCE_IDS = {node: f'{conventions.CLUSTER_NAME}-{node}_id' for node in conventions.CLOUD_NODES}


def test_every_volume_is_attached_to_the_node_the_table_names(ran: Run) -> None:
    """A block volume attaches only within its own availability domain.

    Both halves come off the instance rather than out of a constant, because
    the domain a node lands in is itself decided at apply time from what the
    region offers - a volume pinned to a remembered domain would fail to
    attach the first time the placement list came back in another order. Which
    instance each one lands on is the table's answer, and for the following
    volume that answer is the node holding the dedicated VIP.
    """
    for name, volume in conventions.NODE_VOLUMES.items():
        declared = ran.recorded.inputs_of(f'{conventions.CLUSTER_NAME}-{name}-volume')
        attachment = ran.recorded.inputs_of(f'{conventions.CLUSTER_NAME}-{name}-attachment')
        assert declared['availabilityDomain'] == AVAILABILITY_DOMAIN
        assert attachment['instanceId'] == INSTANCE_IDS[volume.attached_node]

    following = ran.recorded.inputs_of(f'{conventions.CLUSTER_NAME}-hath-cache-attachment')
    assert following['instanceId'] == INSTANCE_IDS[conventions.DEDICATED_VIP_NODE]


def test_every_volume_the_program_attaches_is_mounted_by_a_machine_configuration(ran: Run) -> None:
    """One table, two readers: the attachments above, and the configurations the nodes boot.

    A volume attached and mounted nowhere leaves the workload that expects the
    preserved dataset writing to the node's own disk instead, and nothing
    fails at apply. Read off every configuration the run rendered, which is
    what each node boots with and day 1 applies, and each one mounts at most
    one volume and labels its node with that one.
    """
    assert conventions.NODE_VOLUMES
    mounted: set[str] = set()
    for configuration in ran.recorded.configurations:
        documents = [json.loads(str(patch)) for patch in cast('list[Any]', configuration['configPatches'])]
        names = [
            str(document['name'])
            for document in documents
            if document.get('kind') == 'UserVolumeConfig' and document['volumeType'] == 'partition'
        ]
        labels = {
            key: value
            for document in documents
            if 'kind' not in document
            for key, value in cast('dict[str, str]', document.get('machine', {}).get('nodeLabels', {})).items()
        }
        assert len(names) <= 1, names
        assert labels.get(conventions.NODE_VOLUME_LABEL) == next(iter(names), None)
        mounted |= set(names)
    assert mounted == set(conventions.NODE_VOLUMES)


def test_each_node_is_labelled_with_the_site_the_stack_creates_it_at(ran: Run) -> None:
    """A node this stack creates as an OCI instance is at the cloud site, and the libvirt domain is at home.

    The machines are read from what the run declared, each under the node's
    name, and the label from every configuration the run rendered, named by
    its hostname, so a node the stack put at one site and labelled with the
    other fails here whichever role it has.
    """
    prefix = f'{conventions.CLUSTER_NAME}-'
    machines = {
        **{
            name.removeprefix(prefix): conventions.Site.CLOUD
            for name in ran.recorded.by_name('oci:Core/instance:Instance')
        },
        **{
            name.removeprefix(prefix): conventions.Site.HOME
            for name in ran.recorded.by_name('libvirt:index/domain:Domain')
        },
    }
    assert set(machines) == set(conventions.ALL_NODES)
    labelled: dict[str, set[str]] = {}
    for configuration in ran.recorded.configurations:
        documents = [json.loads(str(patch)) for patch in cast('list[Any]', configuration['configPatches'])]
        (hostname,) = [str(document['hostname']) for document in documents if document.get('kind') == 'HostnameConfig']
        labelled.setdefault(hostname, set()).update(
            str(value)
            for document in documents
            if 'kind' not in document
            for key, value in cast('dict[str, str]', document.get('machine', {}).get('nodeLabels', {})).items()
            if key == conventions.SITE_LABEL
        )
    assert labelled == {node: {site.value} for node, site in machines.items()}


def test_the_backup_endpoint_is_exported_for_the_stacks_that_fill_the_buckets(ran: Run) -> None:
    """Nothing downstream re-derives the endpoint and hopes it matches: the export is the contract."""
    assert (
        ran.exported[conventions.PHYSICAL_OUTPUTS.backup_endpoint]
        == f'https://s3.{conventions.B2_ACCOUNT.region}.backblazeb2.com'
    )


def bucket_reached(recorded: Installation, key: str) -> str:
    """The name of the bucket the declared key `key` reaches: the one its `bucketIds` is an output of."""
    (request,) = (r for r in recorded.requested if r.type == APPLICATION_KEY and r.name == key)
    (bucket,) = request.propertyDependencies['bucketIds'].urns
    return cast('str', recorded.inputs_of(recorded.registrations[bucket].name)['bucketName'])


@pytest.mark.asyncio
async def test_each_exported_key_reaches_the_bucket_and_the_prefix_its_scope_names(
    setup: Installation, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The census of backed namespaces decides the keys, and a family's keys are on the family's bucket.

    Run under a census of the case's own, so a roll written into the program
    in place of the census -- today's namespaces, or any other -- declares the
    wrong keys here. Each key is exported under the scope `credentials` reads
    it by when it seals the key for the stack that declares what reads it.
    """
    census = {
        'alpha': frozenset({conventions.BackupFamily.VOLSYNC, conventions.BackupFamily.BARMAN}),
        'beta': frozenset({conventions.BackupFamily.BARMAN}),
        'gamma': frozenset({conventions.BackupFamily.VM}),
    }
    monkeypatch.setattr(conventions, 'BACKED_NAMESPACES', census)
    exported: dict[str, object] = {}
    export = pulumi.export

    def record(name: str, value: object) -> None:
        exported[name] = value
        export(name, value)

    monkeypatch.setattr(physical.pulumi, 'export', record)

    async with declaring():
        await physical.main()

    declared = {
        f'{name}-key-id': (bucket_reached(setup, name), inputs['namePrefix'], frozenset(inputs['capabilities']))
        for name, inputs in setup.by_name(APPLICATION_KEY).items()
    }
    keys = cast('dict[str, dict[str, pulumi.Output[str]]]', exported[conventions.PHYSICAL_OUTPUTS.backup_keys])
    ids = {scope: await key['id'].future() for scope, key in keys.items()}
    # Every key minted is exported, and none under two names.
    assert sorted(declared) == sorted(str(key_id) for key_id in ids.values())

    shared, databases = conventions.BUCKET_BACKUP, conventions.BUCKET_DATABASES
    expected = [
        (shared, etcd_scope()),
        (shared, etcd_reader_scope()),
        (shared, family_scope('alpha', conventions.BackupFamily.VOLSYNC)),
        (shared, family_scope('gamma', conventions.BackupFamily.VM)),
        (databases, family_scope('alpha', conventions.BackupFamily.BARMAN)),
        (databases, family_scope('beta', conventions.BackupFamily.BARMAN)),
    ]
    assert {scope: declared[str(key_id)] for scope, key_id in ids.items()} == {
        scope.name: (bucket, scope.prefix, frozenset(scope.capabilities)) for bucket, scope in expected
    }


def test_the_quota_names_the_compartment_this_program_decided(ran: Run) -> None:
    """A quota statement has no OCID form and names its compartment by name.

    Which is why that name is a convention rather than something read back from
    the tenancy, and why the stack hands the component both halves: the budget
    beside it targets the same compartment by OCID. The statements' own
    content - deny before allow, every family capped - is `test_guardrails`.
    """
    statements = cast('list[str]', ran.recorded.inputs_of(f'{conventions.CLUSTER_NAME}-quota')['statements'])
    assert statements
    assert all(text.endswith(f'in compartment {COMPARTMENT.name}') for text in statements)


def test_the_budget_alerts_reach_the_addresses_configuration_names(ran: Run) -> None:
    """The only signal this stack raises that does not go through the cluster.

    The addresses are the one thing about the guardrails an operator supplies,
    so what this holds is the path from the configuration key to the rule. They
    are private mailboxes, so the path is a secret one: each rule receives them
    marked, and `_unwrapped` refuses a plaintext value.
    """
    alerts = [
        declaration.inputs
        for declaration in ran.recorded.declared
        if declaration.name.startswith(f'{conventions.CLUSTER_NAME}-budget-')
    ]
    assert alerts
    for alert in alerts:
        assert _unwrapped(alert['recipients']) == ','.join(BUDGET_RECIPIENTS)


@pytest.mark.usefixtures('setup')
@pytest.mark.asyncio
async def test_a_recipient_list_that_is_not_a_list_of_addresses_is_refused() -> None:
    """Named at the boundary, so the operator is told which key to fix, and by its shape alone.

    The value is read as a secret, so its shape is checked inside the secret and
    the refusal arrives when the rules consume it rather than at the read. What
    it says is the key and the shape: the addresses are private, and a refusal
    is logged.
    """
    pulumi.runtime.set_all_config(
        dict(STACK_CONFIG) | {'kluster:budgetAlertRecipients': json.dumps('one@example.invalid')}
    )

    with pytest.raises(ValueError) as refused:
        async with declaring():
            await physical.main()
    assert str(refused.value).startswith(f'{physical.BUDGET_ALERT_RECIPIENTS} ')
    assert 'one@example.invalid' not in str(refused.value)


@pytest.mark.usefixtures('setup')
@pytest.mark.asyncio
async def test_a_recipient_list_that_is_not_json_is_refused_without_its_value() -> None:
    """The value an operator types at `pulumi config set` for two addresses, refused by the key's name.

    The SDK's own refusal of a value that is not JSON quotes the value, and a
    run's error lands in a public log. So the whole traceback is read, the
    exception's chain included: a refusal raised while the SDK's is still
    being handled carries that one along beneath it.
    """
    pulumi.runtime.set_all_config(
        dict(STACK_CONFIG) | {'kluster:budgetAlertRecipients': 'one@example.invalid,two@example.invalid'}
    )

    with pytest.raises(ValueError) as refused:
        await physical.main()
    assert str(refused.value).startswith(f'{physical.BUDGET_ALERT_RECIPIENTS} ')
    printed = ''.join(traceback.format_exception(refused.value))
    assert 'one@example.invalid' not in printed
    assert 'two@example.invalid' not in printed


def test_the_signing_configuration_is_read_from_the_keys_the_mint_writes() -> None:
    """Each account's values, written by one command and read at one line.

    None of them is configuration of this program's own: they are the signing
    configuration the credential mints install, and the stack program reads
    them where it builds each account's provider. Asserting against the minters'
    constants is what keeps the reader from drifting onto keys nothing fills.
    """
    from kluster.scripts.credentials import derived

    assert physical.OCI_USER_OCID == derived.OCI_USER_KEY
    assert physical.OCI_FINGERPRINT == derived.OCI_FINGERPRINT_KEY
    assert physical.OCI_PRIVATE_KEY == derived.OCI_PRIVATE_KEY_KEY

    assert physical.B2_KEY_ID == derived.B2_KEY_ID_KEY
    assert physical.B2_KEY == derived.B2_KEY_KEY


def test_no_provider_namespace_is_configured_at_all(committed_stack_files: StackFiles) -> None:
    """Every key the committed configuration holds belongs to this repository or the engine (rfc-002 §8.1, §10.3).

    A provider namespace is configuration acting at a distance: the same
    program run somewhere else declares against a different account, and
    nothing in the program says so. With every provider built explicitly there
    is nothing left for one to carry, so the committed files hold none: the
    stack file's keys are the project's own and the engine's `pulumi:`
    options, and the project file's are the `versions:` pins every stack
    program reads (framework/pulumi.md §3.2). The packages are the ones the
    stack file disables the defaults of.
    """
    project = yaml.safe_load((committed_stack_files.directory / 'Pulumi.yaml').read_text())
    stack = committed_stack_files.config(conventions.PHYSICAL)
    namespaces = {key.partition(':')[0] for key in [*stack, *project['config']]}
    packages = set(stack['pulumi:disable-default-providers'])

    assert packages, 'the stack file names no package'
    assert namespaces.isdisjoint(packages), sorted(namespaces & packages)
    assert namespaces <= {project['name'], 'pulumi', 'versions'}, sorted(namespaces)


#: Every site fact the stack takes as configuration, and every secret its two
#: providers are built from. A first `up` is run against a half-filled
#: configuration more often than not, so what matters is that each missing
#: value stops the run by naming itself rather than failing later inside a
#: provider call.
SITE_FACTS = [
    'kluster:budgetAlertRecipients',
    'kluster:libvirtPrivateKey',
    *ACCOUNT_CONFIG,
    *VERSIONS_CONFIG,
]


@pytest.mark.usefixtures('setup')
@pytest.mark.parametrize('key', SITE_FACTS)
@pytest.mark.asyncio
async def test_a_site_fact_the_configuration_lacks_refuses_by_name(key: str) -> None:
    pulumi.runtime.set_all_config({name: value for name, value in STACK_CONFIG.items() if name != key})

    # A version pin is refused by its accessor rather than by Pulumi, because
    # the accessor is what knows the kind and can name the whole key.
    expected = KeyError if key.startswith('versions:') else pulumi.ConfigMissingError
    with pytest.raises(expected, match=key):
        await physical.main()


@pytest.mark.usefixtures('setup')
@pytest.mark.asyncio
async def test_the_program_never_reads_the_devices_own_credential() -> None:
    """`gatewayPrivateKey` configures a provider, so the provider reads it.

    For a dynamic provider that line is `configure`, in the plugin's process
    (framework/pulumi.md §5.2) — so the key is absent from every read this
    program performs, and a run whose configuration lacks it gets as far as
    declaring the gateway.
    What the device-files provider does with a configuration that lacks it is
    the provider's own test.
    """
    pulumi.runtime.set_all_config(
        {name: value for name, value in STACK_CONFIG.items() if name != 'kluster:gatewayPrivateKey'}
    )

    async with declaring():
        physical._gateway(pulumi.Config())  # pyright: ignore[reportPrivateUsage]


@pytest.mark.usefixtures('setup')
def test_a_root_filesystem_pin_is_the_whole_reference_a_push_pulls_by() -> None:
    """The pin carries repository, tag and digest, because that is what an image is.

    The two resolvers have a key each even though one build serves both, which
    is what lets a new resolver be proven on one instance before the other
    (rfc-002 §11.1).
    """
    caddy = conventions.gateway.CADDY
    pin = physical._rootfs(caddy)  # pyright: ignore[reportPrivateUsage]

    assert pin.digest == DIGEST
    assert pin.tag == ROOTFS_TAG
    assert pin.repository == conventions.gateway.image_repository(caddy.artifact)

    alice, bob = conventions.gateway.RESOLVERS
    assert conventions.gateway.image_pin(alice) != conventions.gateway.image_pin(bob)
    assert physical._rootfs(alice).repository == physical._rootfs(bob).repository  # pyright: ignore[reportPrivateUsage]


@pytest.mark.usefixtures('setup')
def test_a_pin_naming_a_repository_that_does_not_publish_the_build_is_refused() -> None:
    """The census says which build a service runs, and one repository publishes it.

    Without this check two references could put the resolvers on two different
    images — a state the design says is impossible and nothing else would
    catch, since each pin is separately well-formed.
    """
    alice, _ = conventions.gateway.RESOLVERS
    key = f'versions:image-{conventions.gateway.image_pin(alice)}'
    pulumi.runtime.set_all_config(dict(STACK_CONFIG) | {key: f'ghcr.io/somebody/else:{ROOTFS_TAG}@{DIGEST}'})

    with pytest.raises(ValueError, match=key):
        _ = physical._rootfs(alice)  # pyright: ignore[reportPrivateUsage]


def _unwrapped(value: Any) -> Any:
    """One provider input, as the engine received it.

    A secret input reaches the monitor as Pulumi's own marked mapping rather
    than as the value, so a case that wants the value has to look inside it --
    and the marking is itself the property worth seeing.
    """
    assert isinstance(value, dict), f'{value!r} is not a marked secret'
    return cast('dict[str, Any]', value)['value']


#: The engine's type token for a provider resource, before the package it serves.
PROVIDER_PREFIX = 'pulumi:providers:'


def _providers(ran: Run) -> dict[str, str]:
    """The provider resource the run declared for each package, by the package its type token names."""
    declared = [d for d in ran.recorded.declared if d.typ.startswith(PROVIDER_PREFIX)]
    by_package = {d.typ.removeprefix(PROVIDER_PREFIX): d.name for d in declared}
    assert len(by_package) == len(declared), 'a package has more than one provider'
    return by_package


def test_every_resource_is_signed_by_the_provider_its_owner_built(ran: Run) -> None:
    """The whole point of the slice, as one assertion over the whole program.

    Every resource in the stack authenticates through a provider some component
    built explicitly, and no resource names one: each inherits it from its
    parent, transitively, because a provider set on a component is the default
    for its subtree. A resource that lost its parent would inherit the stack's
    providers instead -- which, with default providers disabled, is nothing at
    all.
    """
    providers = _providers(ran)
    checked = Counter[str]()
    for declaration in ran.recorded.declared:
        # A provider resource's own type token is `pulumi:providers:<package>`,
        # so its package is `pulumi` and it never checks itself.
        package = declaration.typ.partition(':')[0]
        if package not in providers:
            continue
        assert providers[package] in declaration.provider, f'{declaration.name} is not signed by {providers[package]}'
        checked[package] += 1

    # Per family, because a total is met by whichever family has the most
    # resources: a stack that declared nothing at all under one package still
    # clears a total on its OCI resources alone, and the family that vanished
    # is the one nothing then says anything about.
    assert set(checked) == set(providers), checked


def test_the_cloud_provider_is_the_stack_programs_and_is_shared(ran: Run) -> None:
    """One account, six components, one provider -- built where they meet.

    A provider built inside any one of them would be reached into by the other
    five, which is the test rfc-002 §8.1 gives for what the stack program owns.
    Neither its region nor its tenancy is configuration: both are permanent
    properties of the account and live in `conventions`, so the line that
    builds it reads exactly the three secrets -- which is also the whole of
    what the committed file has to carry for this account.
    """
    built = ran.recorded.inputs_of(f'{conventions.CLUSTER_NAME}-oci')
    # The account's own identifiers arrive in the clear because they identify
    # rather than authenticate.
    assert built['tenancyOcid'] == TENANCY_ID
    # The three secrets arrive wrapped: the engine sees a marked value, which
    # is what keeps a signing key -- and the identifier that says whose it is
    # -- out of a preview and out of a log. `_unwrapped` asserts the marking,
    # so a value that lost it fails here rather than reaching a diff in the
    # clear.
    assert _unwrapped(built['userOcid']) == ACCOUNT_CONFIG['kluster:ociUserOcid']
    assert _unwrapped(built['fingerprint']) == ACCOUNT_CONFIG['kluster:ociFingerprint']
    assert _unwrapped(built['privateKey']) == ACCOUNT_CONFIG['kluster:ociPrivateKey']

    signed = {d.provider for d in ran.recorded.declared if d.typ.startswith('oci:')}
    assert len(signed) == 1, 'the cloud account has more than one provider'


def test_the_backup_accounts_provider_is_built_from_its_own_key_pair_and_both_halves_stay_secret(ran: Run) -> None:
    built = ran.recorded.inputs_of(f'{conventions.CLUSTER_NAME}-b2')
    assert _unwrapped(built['applicationKeyId']) == ACCOUNT_CONFIG['kluster:b2ApplicationKeyId']
    assert _unwrapped(built['applicationKey']) == ACCOUNT_CONFIG['kluster:b2ApplicationKey']


def test_the_placement_lookups_name_the_provider_they_sign_with(ran: Run) -> None:
    """A stack program's own invoke has no parent to inherit from.

    Both regional lookups are made outside any component, so nothing carries a
    provider to them: they name it. With default providers disabled an invoke
    that forgot would fail rather than sign as nobody.
    """
    for token in (
        'oci:Identity/getAvailabilityDomains:getAvailabilityDomains',
        'oci:Identity/getFaultDomains:getFaultDomains',
    ):
        assert _providers(ran)['oci'] in ran.recorded.called_through(token), f'{token} signed as nobody'


def test_every_talos_call_is_signed_by_the_stack_programs_provider(ran: Run) -> None:
    """The Talos chain's invokes inherit its provider through their parents.

    The images, the machine configurations and day 1 each carry the provider
    the stack program built, and an invoke takes a provider only from the
    parent it names -- so an invoke that names none goes through the
    package's default instead, which the committed configuration disables.
    Every call is checked rather than every token: a token is called once per
    node or per artifact, and one call that lost its parent is the mistake.
    """
    calls = [(token, provider) for token, provider in ran.recorded.called if token.startswith('talos:')]
    assert calls, 'the Talos chain made no call at all'
    built = _providers(ran)['talos']
    for token, provider in calls:
        assert built in provider, f'{token} signed as nobody'


#: The type-token namespaces a run declares under that are no provider
#: package: the engine's own (`pulumi:`, the stack and every provider
#: resource), the dynamic resources' (`pulumi-python:`, whose default provider
#: is the one this program must keep -- rfc-002 §8.1), and this repository's
#: components (`kluster:`), which no provider serves.
NOT_PACKAGES = frozenset({'pulumi', 'pulumi-python', 'kluster'})


def test_every_package_the_program_uses_has_its_default_disabled(ran: Run, committed_stack_files: StackFiles) -> None:
    """The committed configuration turns a missed provider into an error.

    A resource or invoke that misses its explicit provider falls back to the
    package's default, which configures itself from ambient namespaces and
    signs as whatever it finds there. Disabling the default is what makes that
    fallback fail instead, and it is decided per package, so the list has to
    name every package the program uses -- which the run says, as the packages
    it declared a resource of or called through. Derived from that rather than
    from the providers the program built, because a package used entirely
    through its default has no provider resource at all, and it is exactly the
    one the list must not miss. The equality runs the other way too: a package
    the program no longer uses is a stale entry, and nothing else would notice
    it.
    """
    used = {typ.partition(':')[0] for typ in ran.recorded.types} | {
        token.partition(':')[0] for token, _ in ran.recorded.called
    }
    config = committed_stack_files.config(conventions.PHYSICAL)

    assert set(config['pulumi:disable-default-providers']) == used - NOT_PACKAGES
