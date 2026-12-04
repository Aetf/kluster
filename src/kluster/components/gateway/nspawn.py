"""The nspawn runtime: what turns a directory on the device into a running machine.

The framework the container services run on (physical/gateway.md §1.1, §1.2).
It owns no service and knows no image: it owns the layout of
`machines/<name>/`, the two boot-chain scripts that converge it, the drop-in
each machine's unit carries, the bridge watchdog, what systemd-networkd is told
about the machines' ports, and `machine-rollback`.

**Everything one machine is lives in one directory**:

```text
machines/<name>/
    rootfs/                 the tree systemd-nspawn boots, unpacked from the pin
    rootfs.digest           which published artifact that tree came from
    state/                  the writable state, bind-mounted into the container
    initial-state/          what a state directory that has never held any is given
    <name>.nspawn           the machine's settings, mirrored into /etc/systemd/nspawn
    stamp                   what the converger last acted on
    <other files>           whatever the machine mounts
```

-   **A machine is a directory holding a settings file.** Neither converger is
    given a list, so the set of machines is what the push left on the disk,
    and a tree with no settings beside it is not a machine.
-   **`30-nspawn-units.sh`** mirrors each machine's settings into
    `/etc/systemd/nspawn`, deletions included; **`40-machines.sh`** links each
    root filesystem, installs initial state, and restarts a machine whose
    stamped set changed. Both run at boot and as the post-apply hook of every
    file a machine is made of.
-   **The machine set is unordered**: the order a push needs is the dependency
    graph's (`Container`'s `after`).
-   **`systemd-nspawn@.service` is the unit**, and one drop-in on each
    instance says what a settings file cannot (`machine_dropin`).
-   **networkd is given none of the machines' ports**, and its foreign
    management is off (`machines_network`, `FOREIGN_MANAGEMENT`); both files
    are among the convergers every machine's file waits on.
-   **A push that leaves a machine down fails**, and the root filesystem's own
    hook swaps the tree back (`machine_hook`).
"""

from __future__ import annotations

import fnmatch
import shlex
import string
from collections.abc import Mapping
from types import MappingProxyType
from typing import ClassVar

import pulumi

from kluster import conventions
from kluster.components.gateway import persistence
from kluster.components.gateway.persistence import DevicePersistence
from kluster.lib import templates
from kluster.providers.device_files.provider import SUPERSEDED_SUFFIX, DeviceDirectory, DeviceFile, marker_path
from kluster.providers.device_files.ssh import STAGING_SUFFIX
from putils import Component

__all__ = (
    'FOREIGN_MANAGEMENT',
    'INITIAL_STATE',
    'LIVE_MACHINES_DIR',
    'LIVE_NSPAWN_DIR',
    'MACHINES',
    'MACHINES_NETWORK',
    'MACHINES_SCRIPT',
    'MACHINE_DROPIN',
    'MACHINE_PORT_KIND',
    'MACHINE_PORT_NAME',
    'MARKER_SUFFIX',
    'NETWORKD_DROPIN',
    'NETWORKD_SECTION',
    'NSPAWN_SUFFIX',
    'NSPAWN_UNITS_SCRIPT',
    'REJECTED_SUFFIX',
    'RESERVED_NAMES',
    'RESTART_DELAY',
    'RESTART_POLICY',
    'ROLLBACK_PROGRAM',
    'ROOTFS',
    'SKELETON',
    'STAMP',
    'STATE',
    'UNIT_TEMPLATE',
    'WATCHDOG_UNIT',
    'WATCHDOG_WORKER',
    'NspawnRuntime',
    'ReservedName',
    'UnstampedName',
    'foreign_management_settings',
    'initial_state_path',
    'interface_device_unit',
    'machine_dropin',
    'machine_file',
    'machine_hook',
    'machine_path',
    'machine_unit',
    'machines_network',
    'machines_script',
    'networkd_dropin',
    'nspawn_path',
    'nspawn_units_script',
    'rollback_program',
    'rootfs_path',
    'stamp_path',
    'state_path',
    'watchdog_unit',
    'watchdog_worker',
)

# ---------------------------------------------------------------------------
# Where the runtime lives on the device
# ---------------------------------------------------------------------------

#: The directory of the custom root this layer asks the mechanism for, and the
#: root every machine's directory sits under. Stated here rather than in
#: `conventions` because nothing outside the gateway derives a path from it:
#: the layout below is the runtime's own, the way the boot chain's is the
#: persistence layer's.
SKELETON = 'machines'
MACHINES = persistence.skeleton_path(SKELETON)

#: The two directories off `/data` that hold what a machine needs to run, and
#: which a firmware update therefore does not promise to keep: the settings
#: `systemd-nspawn@.service` reads, and the roots systemd resolves a machine
#: name through.
LIVE_NSPAWN_DIR = '/etc/systemd/nspawn'
LIVE_MACHINES_DIR = '/var/lib/machines'

#: The two scripts this layer is. The numbers are the boot order: the settings
#: have to be in place before a machine is started against them.
NSPAWN_UNITS_SCRIPT = '30-nspawn-units.sh'
MACHINES_SCRIPT = '40-machines.sh'

#: The bridge watchdog, which re-attaches a container's `vb-*` interface that
#: came back off its bridge (physical/gateway.md §1): a unit and an executable,
#: since it configures nothing of systemd's (§1.2).
WATCHDOG_UNIT = 'nspawn-bridge-watchdog.service'
WATCHDOG_WORKER = 'nspawn-bridge-watchdog.sh'

#: The one command a rollback is, on the device: the manual door as well as the
#: one the health gate takes.
ROLLBACK_PROGRAM = 'machine-rollback'

#: systemd's own template unit, which is what runs a machine. A machine states
#: what it needs in its settings file, so there is no unit per machine to
#: write, install or retire.
UNIT_TEMPLATE = 'systemd-nspawn@'

#: The one drop-in each machine carries on its instance of that template
#: (`machine_dropin`). The name places it among the firmware's
#: (systemd.unit(5)): drop-ins of the instance and of the template with
#: different names apply together in lexicographic order, so the number
#: decides where it falls, and one with the same name shadows the other
#: outright, so the cluster's name keeps it from shadowing a firmware drop-in.
#: The instance's directory holds nothing else (physical/gateway.md §1.2).
MACHINE_DROPIN = f'10-{conventions.CLUSTER_NAME}.conf'

#: The restart policy that drop-in carries, and its delay (physical/gateway.md
#: §1).
RESTART_POLICY = 'always'
RESTART_DELAY = '5s'

#: The host-side port systemd-nspawn creates for a machine on a bridge: a veth
#: whose name it prefixes `vb-` (systemd-nspawn(1), `--network-bridge=`). The
#: pair is the `[Match]` of systemd's own `80-container-vb.network`, so the
#: file below matches exactly the links that one does.
MACHINE_PORT_KIND = 'veth'
MACHINE_PORT_NAME = 'vb-*'

#: The `.network` that holds those ports out of networkd's hands, and the
#: `networkd.conf` drop-in that turns networkd's foreign management off. Both
#: names carry the cluster's, as `MACHINE_DROPIN` does and for the same reason,
#: in directories the firmware shares. The `.network`'s number places it ahead
#: of `80-container-vb.network` (physical/gateway.md §1.2), and the drop-in's
#: places it among networkd's other drop-ins, of which a later one that turns
#: an option back on is a finding of `gateway-health` (§1.6).
MACHINES_NETWORK = f'10-{conventions.CLUSTER_NAME}-machines.network'
NETWORKD_DROPIN = f'10-{conventions.CLUSTER_NAME}.conf'

#: What the drop-in sets, in the one section of `networkd.conf` that holds
#: these options (networkd.conf(5)): each off, so networkd neither enumerates
#: nor removes the routes, next hops and routing policy rules it did not create.
#: The health reading reads the device against this same mapping.
#:
#: This is a workaround layer, of the firmware's networkd defaults: it is this
#: mapping, `NETWORKD_DROPIN` and the declaration of that file, and it goes
#: when the firmware sets these itself or stops running networkd, while the
#: `.network`, the delivery and the other readings stay (physical/gateway.md
#: §1.2).
NETWORKD_SECTION = 'Network'
FOREIGN_MANAGEMENT: Mapping[str, bool] = MappingProxyType(
    {
        'ManageForeignRoutingPolicyRules': False,
        'ManageForeignRoutes': False,
        'ManageForeignNextHops': False,
    }
)

#: The escaped sysfs path every network interface's device unit is named
#: under, and the characters that escaping leaves alone — every other byte
#: becomes `\xNN`, which for an interface name is the hyphen a bridge may
#: carry. "Device" here is the kernel's, not this package's: everywhere else in
#: the gateway a device is the box itself.
_NET_DEVICE_UNIT_PREFIX = 'sys-subsystem-net-devices'
_UNESCAPED = frozenset(string.ascii_letters + string.digits + ':_.')

#: The names inside `machines/<name>/` that belong to the runtime and to the
#: push. Everything else in there is the machine's own (`machine_file`).
ROOTFS = 'rootfs'
STATE = 'state'
STAMP = 'stamp'
NSPAWN_SUFFIX = '.nspawn'

#: The directory a machine's initial state is delivered into, laid out as the
#: state directory it is copied into and outside the content stamp, which walks
#: files (physical/gateway.md §1.1).
INITIAL_STATE = 'initial-state'

#: Those same names as the glob patterns a machine's own file is refused by.
#: One list, so what `machine_file` refuses and what its refusal names cannot
#: disagree. `rootfs*` covers the tree and the digest beside it; `*.nspawn` is
#: every settings name and not only this machine's, because the mirror keys the
#: live directory by machine name.
RESERVED_NAMES = (STATE, STAMP, INITIAL_STATE, f'{ROOTFS}*', f'*{NSPAWN_SUFFIX}')

#: What the push appends to a tree's path for the marker naming the pin that
#: tree came from. Taken from the provider that writes it rather than restated,
#: because a rollback takes the marker away with the swap and a suffix that
#: disagreed would take nothing away. The push's other suffix — the tree it
#: displaced — is the provider's constant, used as it stands.
MARKER_SUFFIX = marker_path('')

#: Where the tree being rolled *out of* waits while the swap happens. A swap
#: needs a third name, and this one exists only between two renames.
REJECTED_SUFFIX = f'.{conventions.CLUSTER_NAME}-rejected'


def machine_path(machine: str) -> str:
    """One machine's directory: everything that machine is, in one place."""
    return f'{MACHINES}/{machine}'


def rootfs_path(machine: str) -> str:
    """The tree the machine boots, which the push owns and replaces whole."""
    return f'{machine_path(machine)}/{ROOTFS}'


def state_path(machine: str) -> str:
    """The writable state, bind-mounted in so a new tree keeps the identity."""
    return f'{machine_path(machine)}/{STATE}'


def nspawn_path(machine: str) -> str:
    """The machine's settings, as `30-nspawn-units.sh` finds them."""
    return f'{machine_path(machine)}/{machine}{NSPAWN_SUFFIX}'


def stamp_path(machine: str) -> str:
    """What `40-machines.sh` last acted on, as a checksum over the stamped set."""
    return f'{machine_path(machine)}/{STAMP}'


def initial_state_path(machine: str, into: str) -> str:
    """Where one of the machine's initial-state files is delivered, named for where it lands.

    `into` is the path inside the machine's state directory, and it is also the
    path inside `initial-state/`: the converger copies the one tree onto the
    other, so the declaration decides where an initial-state file ends up and
    no mapping travels beside the file to be disagreed with.
    """
    return f'{machine_path(machine)}/{INITIAL_STATE}/{into}'


def machine_unit(machine: str) -> str:
    """The unit that runs the machine: systemd's template, instanced by name."""
    return f'{UNIT_TEMPLATE}{machine}.service'


def interface_device_unit(interface: str) -> str:
    """The systemd device unit one network interface is known by.

    Named for the escaped sysfs path of the kernel device, so this is
    `systemd-escape --path --suffix=device` over `/sys/subsystem/net/devices/`
    and the interface. Written out rather than shelled out to, because the name
    is decided here, where there is no box and no systemd to ask.
    """
    escaped = ''.join(character if character in _UNESCAPED else f'\\x{ord(character):02x}' for character in interface)
    return f'{_NET_DEVICE_UNIT_PREFIX}-{escaped}.device'


class ReservedName(ValueError):
    """A machine file named like a piece the runtime keeps in the machine's directory."""


class UnstampedName(ValueError):
    """A machine file whose leading dot hides it from the content stamp."""


def machine_file(machine: str, name: str) -> str:
    """One file of the machine's own, beside the pieces the runtime keeps.

    Refused, before anything reaches the device:

    -   **a name the runtime or the push uses** (`RESERVED_NAMES`), which would
        share a path with that piece. Any settings-file name is refused, since
        the mirror keys the live directory by machine name, and so is
        `initial-state`, which the converger reads as a kind of content;
    -   **a leading dot** (`UnstampedName`): the content stamp covers the
        directory as the shell globs it, and a glob skips such a name, so the
        file would never restart the machine that reads it.
    """
    if name.startswith('.'):
        raise UnstampedName(
            f'{name!r} would sit in {machine_path(machine)} where the content stamp cannot see it: '
            f'the converger walks that directory with a glob, which skips leading-dot names, so the file '
            f'would be delivered and would never restart the machine that reads it'
        )
    if any(fnmatch.fnmatchcase(name, pattern) for pattern in RESERVED_NAMES):
        raise ReservedName(
            f'{name!r} is a name the nspawn runtime keeps under {machine_path(machine)}: '
            f'{", ".join(RESERVED_NAMES)} are the machine itself, not files it reads'
        )
    return f'{machine_path(machine)}/{name}'


# ---------------------------------------------------------------------------
# What runs after a machine's file lands
# ---------------------------------------------------------------------------


def machine_hook(machine: str, path: str, *, rollback: bool) -> str:
    """Converge, then hold this machine to having come up (physical/gateway.md §1.1).

    A machine that did not reach active fails the operation, and with
    `rollback`, which is the root filesystem's own hook's alone, its tree is
    swapped back first. The gate holds only a machine that could have started:
    one whose `path`, the file whose delivery ran this hook, is still there,
    since the delete that retires a machine removes it, and whose root
    filesystem has landed, since the converger skips one that has not.

    The converger's own exit status is the hook's otherwise, so a failure it
    reports for another machine fails this resource too, swapping nothing of
    this machine's.
    """
    rescue = (
        f'{shlex.quote(persistence.executable_path(ROLLBACK_PROGRAM))} {shlex.quote(machine)}; ' if rollback else ''
    )
    return (
        f'{persistence.on_boot_hook(NSPAWN_UNITS_SCRIPT)}; '
        f'{persistence.on_boot_hook(MACHINES_SCRIPT)}; rc=$?; '
        f'if [ -e {shlex.quote(path)} ] && [ -d {shlex.quote(rootfs_path(machine))} ]; then '
        f'systemctl is-active --quiet {shlex.quote(machine_unit(machine))} || '
        f'{{ {rescue}exit 1; }}; fi; '
        f'exit $rc'
    )


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def machine_dropin(machine: str, *, bridge: str | None) -> str:
    """What the template unit does not say about one machine in particular.

    A restart policy (`RESTART_POLICY`, `RESTART_DELAY`), and for a machine on
    a bridge an ordering after the bridge's device unit, with no binding to it.
    Both are about the unit rather than the container, so neither can live in
    a settings file (physical/gateway.md §1). A machine in the host's network
    namespace has no bridge and gets no ordering.
    """
    return templates.render(
        persistence.TEMPLATE_PACKAGE,
        'templates/machine-dropin.conf.j2',
        cluster=conventions.CLUSTER_NAME,
        machine=machine,
        restart=RESTART_POLICY,
        restart_delay=RESTART_DELAY,
        # The unit name rather than the interface, which the unit name carries:
        # a second spelling of the same fact would be one the file could
        # disagree with.
        bridge_device=None if bridge is None else interface_device_unit(bridge),
    )


def foreign_management_settings() -> tuple[tuple[str, str], ...]:
    """`FOREIGN_MANAGEMENT` as networkd spells it: each option with `yes` or `no`.

    One spelling, for the drop-in that sets the options and for the health
    reading that holds the device to them.
    """
    return tuple((option, 'yes' if on else 'no') for option, on in FOREIGN_MANAGEMENT.items())


def machines_network() -> str:
    """The `.network` that marks every machine's host-side port `Unmanaged=yes`.

    It matches what `80-container-vb.network` matches. A networkd that manages
    no link runs none of the removals that delete the firmware's policy
    routing (physical/gateway.md §1.2).
    """
    return templates.render(
        persistence.TEMPLATE_PACKAGE,
        'templates/machines.network.j2',
        cluster=conventions.CLUSTER_NAME,
        kind=MACHINE_PORT_KIND,
        name=MACHINE_PORT_NAME,
    )


def networkd_dropin() -> str:
    """The `networkd.conf` drop-in that turns networkd's foreign management off."""
    return templates.render(
        persistence.TEMPLATE_PACKAGE,
        'templates/networkd-dropin.conf.j2',
        cluster=conventions.CLUSTER_NAME,
        machines_network=MACHINES_NETWORK,
        section=NETWORKD_SECTION,
        settings=foreign_management_settings(),
    )


def nspawn_units_script() -> str:
    """The boot-chain script that mirrors each machine's settings where systemd reads them.

    A mirror, deletions included, since the live directory holds nothing that
    is not this program's (physical/gateway.md §1.2).
    """
    return templates.render(
        persistence.TEMPLATE_PACKAGE,
        f'templates/{NSPAWN_UNITS_SCRIPT}.j2',
        cluster=conventions.CLUSTER_NAME,
        machines_root=MACHINES,
        live_nspawn_dir=LIVE_NSPAWN_DIR,
        suffix=NSPAWN_SUFFIX,
    )


def machines_script() -> str:
    """The boot-chain script that links, stamps and starts the machines.

    It takes no machines, and the file it renders names none: a machine is a
    directory under the custom root holding a settings file, and every fact the
    script needs about one is a shape of that directory (physical/gateway.md
    §1.1). The push puts the settings file down after the files the machine
    mounts and before its tree, and takes it away in the reverse order
    (`Container`), so the only half-states are a directory that is not yet a
    machine and a machine whose tree has not landed, and both are skipped.
    """
    return templates.render(
        persistence.TEMPLATE_PACKAGE,
        f'templates/{MACHINES_SCRIPT}.j2',
        cluster=conventions.CLUSTER_NAME,
        machines_root=MACHINES,
        live_machines_dir=LIVE_MACHINES_DIR,
        unit_template=UNIT_TEMPLATE,
        rootfs=ROOTFS,
        state=STATE,
        stamp=STAMP,
        initial_state=INITIAL_STATE,
        nspawn_suffix=NSPAWN_SUFFIX,
        # The push's suffixes rather than the layout's, here as the rollback's
        # are: the content stamp skips what a write leaves behind while it is
        # in flight, and a suffix that disagreed with the one the provider
        # writes would skip nothing.
        marker_suffix=MARKER_SUFFIX,
        staging_suffix=STAGING_SUFFIX,
    )


def rollback_program() -> str:
    """The command that puts one machine back on the tree the last push displaced.

    It swaps rather than restores, so running it twice returns to where it
    started, and it takes the digest marker away with the swap, so the next
    preview sees the pin's tree as work to do (physical/gateway.md §1.1).
    """
    return templates.render(
        persistence.TEMPLATE_PACKAGE,
        f'templates/{ROLLBACK_PROGRAM}.j2',
        cluster=conventions.CLUSTER_NAME,
        machines_root=MACHINES,
        unit_template=UNIT_TEMPLATE,
        rootfs=ROOTFS,
        marker_suffix=MARKER_SUFFIX,
        superseded_suffix=SUPERSEDED_SUFFIX,
        rejected_suffix=REJECTED_SUFFIX,
    )


def watchdog_unit() -> str:
    """The watchdog's unit, vendored: what it says about itself is upstream's."""
    return templates.load(persistence.TEMPLATE_PACKAGE, f'templates/{WATCHDOG_UNIT}')


def watchdog_worker() -> str:
    """The watchdog itself, vendored beside its unit."""
    return templates.load(persistence.TEMPLATE_PACKAGE, f'templates/{WATCHDOG_WORKER}')


class NspawnRuntime(Component, pulumi_type='kluster:gateway:NspawnRuntime'):
    """The framework the machines run on: the boot chain's half of it, and the watchdog."""

    #: What this layer requires of the device's package set: the tooling that
    #: boots a directory as a machine, the name-service module that resolves the
    #: machines it started, and the two programs the device pulls and unpacks
    #: its own root filesystems with (physical/gateway.md §1.2).
    REQUIRED_PACKAGES: ClassVar[tuple[str, ...]] = ('systemd-container', 'libnss-mymachines', 'skopeo', 'umoci')

    def __init__(
        self,
        name: str,
        *,
        mechanism: DevicePersistence,
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        """Declare the runtime, which knows of no machine in particular.

        What machines exist is what `Container` declarations put on the disk,
        so no file this component writes changes when the roll of services
        does.
        """
        super().__init__(name, opts=opts)
        self._packages: DeviceFile = mechanism.packages
        # Kept because a machine's drop-in is declared when that machine is, and
        # by the component that has the machine: what the runtime supplies is
        # the content and the unit it goes on (`dropin`).
        self._mechanism: DevicePersistence = mechanism

        self.skeleton: DeviceDirectory = mechanism.skeleton_dir(SKELETON, opts=self.child_opts())
        # The settings converger before the machine converger, in the order the
        # boot chain runs them and a hook re-runs them.
        self.nspawn_units: DeviceFile = mechanism.on_boot_script(
            NSPAWN_UNITS_SCRIPT, nspawn_units_script(), opts=self.child_opts()
        )
        self.machines: DeviceFile = mechanism.on_boot_script(MACHINES_SCRIPT, machines_script(), opts=self.child_opts())
        # The rollback the health gate takes when a machine does not come up. It
        # is a converger of nothing, so it has no hook of its own; what it needs
        # is to be on the device before a hook can reach for it.
        self.rollback: DeviceFile = mechanism.executable(ROLLBACK_PROGRAM, rollback_program(), opts=self.child_opts())
        self.watchdog_worker: DeviceFile = mechanism.executable(
            WATCHDOG_WORKER, watchdog_worker(), opts=self.child_opts()
        )
        self.watchdog: DeviceFile = mechanism.unit(WATCHDOG_UNIT, watchdog_unit(), opts=self.child_opts())
        # networkd told before any machine creates a port for it to act on, the
        # guard first, so the restart the `.network` file's delivery causes is
        # under foreign management already off (physical/gateway.md §1.2).
        self.networkd_dropin: DeviceFile = mechanism.networkd_file(
            persistence.NETWORKD_CONF, NETWORKD_DROPIN, networkd_dropin(), opts=self.child_opts()
        )
        self.machines_network: DeviceFile = mechanism.networkd_file(
            persistence.NETWORKD_NETWORK,
            MACHINES_NETWORK,
            machines_network(),
            opts=self.child_opts(depends_on=[self.networkd_dropin]),
        )

        self.register_outputs({})

    @property
    def convergers(self) -> tuple[pulumi.Resource, ...]:
        """What has to be on the device before a machine's first file lands.

        The two scripts and the rollback each file's hook runs; the package
        script, which installs the programs a root filesystem is pulled and
        unpacked with; the directory the machines sit in; and networkd's two
        files, since a started machine is a port networkd must already be told
        of (physical/gateway.md §1.2).
        """
        return (
            self._packages,
            self.skeleton,
            self.nspawn_units,
            self.machines,
            self.rollback,
            self.networkd_dropin,
            self.machines_network,
        )

    def dropin(self, machine: str, *, bridge: str | None, opts: pulumi.ResourceOptions) -> DeviceFile:
        """One machine's drop-in on the template unit, as a resource of the caller's.

        The runtime decides the content and the unit it goes on; the file
        belongs to the component that declares the machine, so it goes away
        with it. `bridge` is the machine's
        (`container.ContainerDeclaration.bridge`).
        """
        return self._mechanism.dropin(
            machine_unit(machine), MACHINE_DROPIN, machine_dropin(machine, bridge=bridge), opts=opts
        )

    def hook(self, machine: str, path: str, *, rollback: bool = False) -> str:
        """The post-apply hook one file of `machine` runs once it lands (`machine_hook`)."""
        return machine_hook(machine, path, rollback=rollback)
