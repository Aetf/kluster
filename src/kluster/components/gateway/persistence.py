"""The device's persistence mechanism: what re-establishes customization at boot.

Only `/data` is promised across a firmware update, so every customization is a
file under it plus the boot chain that puts it back into effect with no Pulumi
reachable (physical/gateway.md §1.2). This module owns the chain,
`udm-boot.service`, `05-networkd.sh`, `10-packages.sh` and `20-units.sh`, and
the custom root's skeleton.

-   **A layer above asks through a method and gets back a resource of its
    own**, at a path, mode and hook this module decides, parented to the
    component that asked and named for it (`_asker`). The name keeps nothing
    off a path: two components asking for one file are two resources at one
    place, which the path census over the physical program refuses
    (`tests/test_physical_stack.py`).
-   **The package set is constructor data**: `10-packages.sh` is one file
    rendered whole when its resource is created, so `Gateway` passes the
    union of what each consumer requires.
-   **A hook runs after a write and after a delete**, and tells them apart by
    whether the source is there; that is how the apply that stops declaring
    a unit, a drop-in or a file of networkd's configuration retires it. A
    delete that finds a write at the path other than its own resource's last
    one leaves the file and runs no hook (`providers.device_files`).
-   **`dpkg/` and the `dpkg.*` paths beside it are `10-packages.sh`'s
    alone**: this layer declares that the directory exists and nothing in or
    beside it.
-   **A directory is a resource** (`skeleton_dir`), compared against the
    device and removed only while empty. A `<unit>.d` is the exception: its
    name is the amended unit's, so the first drop-in in it creates it and the
    last one's delete removes it (`dropin_hook`).
-   **networkd's configuration is delivered and never judged here**, and no
    delete restarts networkd (`networkd_hook`).
-   **New device automation is a unit plus an executable** unless it
    manipulates systemd's own configuration, which makes it a boot-chain
    script; what the unit running it cannot state, a drop-in does.
"""

from __future__ import annotations

import shlex
from collections.abc import Sequence
from dataclasses import dataclass
from typing import final

import pulumi

from kluster import conventions
from kluster.lib import templates
from kluster.providers.device_files import provider
from putils import Component

__all__ = (
    'BIN',
    'BIN_DIR',
    'DIRECTORY_MODE',
    'DPKG',
    'DPKG_BASE_DIR',
    'DPKG_DIR',
    'DPKG_HISTORY',
    'DPKG_STATUS',
    'DROPIN_DIR_SUFFIX',
    'DROPIN_SUFFIX',
    'FILE_LOCKS',
    'FILE_MODE',
    'FIRMWARE_PACKAGE_RESTORE',
    'FIRMWARE_RELEASE',
    'FIRMWARE_UPDATE_MARK',
    'LIVE_UNIT_DIR',
    'NETWORK',
    'NETWORKD_CONF',
    'NETWORKD_CONF_D',
    'NETWORKD_DIRECTORIES',
    'NETWORKD_NETWORK',
    'NETWORKD_SCRIPT',
    'NETWORKD_UNIT',
    'PACKAGES_SCRIPT',
    'SCRIPT_MODE',
    'SKELETON',
    'TEMPLATE_PACKAGE',
    'UDM_BOOT_UNIT',
    'UNITS',
    'UNITS_SCRIPT',
    'UNIT_SOURCE_DIR',
    'UNIT_SUFFIX',
    'DevicePersistence',
    'NetworkdDirectory',
    'dropin_dir',
    'dropin_hook',
    'dropin_source',
    'executable_hook',
    'executable_path',
    'live_dropin_dir',
    'networkd_hook',
    'networkd_script',
    'networkd_source',
    'on_boot_hook',
    'on_boot_path',
    'packages_script',
    'skeleton_path',
    'udm_boot_unit',
    'unit_hook',
    'unit_source',
    'units_script',
)

#: The package `importlib.resources` resolves the `templates/` directory
#: against. Stated here rather than imported from the modules that declare the
#: services, because the layer underneath them depends on nothing above it.
TEMPLATE_PACKAGE = 'kluster.components.gateway'

# ---------------------------------------------------------------------------
# Where the mechanism lives on the device
# ---------------------------------------------------------------------------

#: The custom root's skeleton: executables, the offline deb cache, the unit
#: sources `20-units.sh` converges, and the sources of networkd's configuration
#: `05-networkd.sh` delivers, one directory for each directory networkd reads
#: (`NETWORKD_DIRECTORIES`). Every other directory under the custom root
#: arrives through `skeleton_dir`, except the `dpkg.*` siblings
#: `10-packages.sh` writes itself.
#:
#: The names and the three paths are unpacked from that same tuple, so a
#: directory added to the skeleton without a name to reach it by fails here.
#: The names index `DevicePersistence.skeleton`, which is how a file waits on
#: the directory it lands in.
SKELETON = ('bin', 'dpkg', 'units', 'network', 'networkd.conf.d')
BIN, DPKG, UNITS, NETWORK, NETWORKD_CONF_D = SKELETON
BIN_DIR, DPKG_DIR, UNIT_SOURCE_DIR = (f'{conventions.gateway.CUSTOM_ROOT}/{name}' for name in (BIN, DPKG, UNITS))

#: Where `10-packages.sh` keeps the firmware base, the dpkg database the running
#: firmware shipped, as `status`, beside `release`, a copy of
#: `FIRMWARE_RELEASE`: what every refresh of the cache is resolved against
#: (physical/gateway.md §1.2).
DPKG_BASE_DIR = f'{DPKG_DIR}.base'

#: Where `10-packages.sh` keeps its record of each run that finds part of the
#: set missing: what it found at dpkg's lock, and how its install ended
#: (physical/gateway.md §1.2).
DPKG_HISTORY = f'{DPKG_DIR}.history'

#: dpkg's database on the running system, which the base is saved from. The
#: path is dpkg's, not this program's, and so is the frontend lock beside it
#: that every dpkg and apt run on the device takes.
DPKG_STATUS = '/var/lib/dpkg/status'

#: The kernel's table of file locks, which names the process holding dpkg's
#: frontend lock.
FILE_LOCKS = '/proc/locks'

#: The firmware's release string, one line in the read-only image, of the form
#: `UDMPROSE.al324.v5.1.33.44ce47b.260909.0025`. It is part of the image, so it
#: changes with every firmware update and with nothing else.
FIRMWARE_RELEASE = '/usr/lib/version'

#: Where systemd reads the units `20-units.sh` installs, which is off `/data`
#: and therefore nothing a firmware update promises to keep.
LIVE_UNIT_DIR = '/etc/systemd/system'

#: The files this layer is. The numbers are the boot order: networkd's
#: configuration first (physical/gateway.md §1.2); packages next, because
#: everything after them may need what they install; the unit store next,
#: because a converger that installs units cannot be one.
NETWORKD_SCRIPT = '05-networkd.sh'
PACKAGES_SCRIPT = '10-packages.sh'
UNITS_SCRIPT = '20-units.sh'
UDM_BOOT_UNIT = 'udm-boot.service'

#: The firmware's package restore, which runs on the boot after a firmware
#: update, and the file whose presence is that boot's mark, the restore's own
#: condition. `10-packages.sh` waits for the restore on that boot alone, before
#: it touches dpkg (physical/gateway.md §1.2).
FIRMWARE_PACKAGE_RESTORE = 'ubnt-dpkg-restore.service'
FIRMWARE_UPDATE_MARK = '/boot/.fwupdate'

#: The firmware's own network daemon, which `05-networkd.sh` restarts and
#: nothing here installs, enables or stops (physical/gateway.md §1.2).
NETWORKD_UNIT = 'systemd-networkd.service'


@final
@dataclass(frozen=True)
class NetworkdDirectory:
    """One directory systemd-networkd reads its configuration from, and where its sources sit.

    Both of networkd's directories under `/etc` are shared with the firmware,
    so a source is delivered beside whatever else is there and nothing is
    removed for want of a source (physical/gateway.md §1.2).
    """

    #: The skeleton directory under the custom root the sources sit in.
    source: str
    #: The directory networkd reads, off `/data`.
    live: str
    #: The file suffixes networkd reads in it: a file of any other suffix
    #: would land there and be read by nothing.
    suffixes: tuple[str, ...]


#: networkd's two directories: its `.network` and `.netdev` files, and the
#: drop-ins on `networkd.conf`, which the daemon reads only when it starts.
#: The paths and suffixes are systemd's (systemd.network(5),
#: networkd.conf(5)); the order is the order `05-networkd.sh` copies in, and
#: either order is safe, because one restart follows every copy.
NETWORKD_DIRECTORIES = (
    NetworkdDirectory(source=NETWORKD_CONF_D, live='/etc/systemd/networkd.conf.d', suffixes=('.conf',)),
    NetworkdDirectory(source=NETWORK, live='/etc/systemd/network', suffixes=('.network', '.netdev')),
)
NETWORKD_CONF, NETWORKD_NETWORK = NETWORKD_DIRECTORIES

#: The unit kind `20-units.sh` converges, which is the one glob it walks. A
#: source of any other kind would land on the device and be installed by
#: nothing, so `unit` refuses it rather than delivering a file with no effect.
UNIT_SUFFIX = '.service'

#: What a drop-in is, in the two halves systemd reads it by: a directory named
#: for the unit it amends, and inside it the one file suffix systemd opens. Both
#: are systemd's spelling rather than this program's choice, and the converger
#: walks the source directory by the same pair.
DROPIN_DIR_SUFFIX = '.d'
DROPIN_SUFFIX = '.conf'

#: A script and an executable are run; a unit file is read; a directory is
#: entered and written in, which is the same bit a script needs for a different
#: reason and so is a mode of its own.
SCRIPT_MODE = '0755'
FILE_MODE = '0644'
DIRECTORY_MODE = '0755'


def on_boot_path(name: str) -> str:
    """Where one script of the boot chain sits. The directory is udm-boot's."""
    return f'{conventions.gateway.ON_BOOT_D}/{name}'


def executable_path(name: str) -> str:
    """Where one executable sits. Neighbors placed by hand are left alone."""
    return f'{BIN_DIR}/{name}'


def unit_source(name: str) -> str:
    """Where one unit's source sits, before `20-units.sh` installs it."""
    return f'{UNIT_SOURCE_DIR}/{name}'


def dropin_dir(unit: str) -> str:
    """Where one unit's drop-ins sit, beside the unit sources they amend."""
    return f'{unit_source(unit)}{DROPIN_DIR_SUFFIX}'


def dropin_source(unit: str, name: str) -> str:
    """Where one drop-in sits, before `20-units.sh` installs it."""
    return f'{dropin_dir(unit)}/{name}'


def live_dropin_dir(unit: str) -> str:
    """Where systemd reads one unit's drop-ins, which is off `/data`."""
    return f'{LIVE_UNIT_DIR}/{unit}{DROPIN_DIR_SUFFIX}'


def skeleton_path(name: str) -> str:
    """One directory of the custom root, by its name under that root."""
    return f'{conventions.gateway.CUSTOM_ROOT}/{name}'


def networkd_source(directory: NetworkdDirectory, name: str) -> str:
    """Where one of networkd's files sits, before `05-networkd.sh` delivers it."""
    return f'{skeleton_path(directory.source)}/{name}'


def on_boot_hook(name: str) -> str:
    """Run the script that just landed, the way udm-boot runs it at boot.

    Guarded, because the same command runs after the delete: a script this
    program no longer declares is gone from the device, and the hook has
    nothing left to converge.
    """
    path = shlex.quote(on_boot_path(name))
    return f'if [ -x {path} ]; then {path}; fi'


def executable_hook(name: str) -> str:
    """Run one executable of `bin/`, for a file that names it as its hook.

    An executable is delivered with no hook of its own (`executable`), but a
    file another component declares may need one run once it lands — which is
    how a converger's boot path and its push path stay one program. The guard
    is `on_boot_hook`'s: the same command runs after the delete, and by then
    the program may be gone with the resource that declared it.
    """
    path = shlex.quote(executable_path(name))
    return f'if [ -x {path} ]; then {path}; fi'


def unit_hook(name: str) -> str:
    """Converge the unit, or retire it, whichever the delivery just meant.

    With the source there it runs `20-units.sh`; with it gone it disables the
    unit and removes the live copy, in the same session that removed the
    source (physical/gateway.md §1.2).
    """
    source = shlex.quote(unit_source(name))
    live = shlex.quote(f'{LIVE_UNIT_DIR}/{name}')
    unit = shlex.quote(name)
    return (
        f'if [ -e {source} ]; then {on_boot_hook(UNITS_SCRIPT)}; '
        f'else systemctl disable --now {unit} || true; rm -f {live}; systemctl daemon-reload; fi'
    )


def dropin_hook(unit: str, name: str) -> str:
    """Converge the drop-in, or take it back off the unit it amended.

    With the source there it runs `20-units.sh`, which installs the drop-in
    and reloads systemd. With it gone, since the converger walks only
    sources, it removes the live copy itself, removes the live and the source
    `<unit>.d` once the last drop-in in each is gone, and reloads: the unit
    loses the statement, not the unit.
    """
    source = shlex.quote(dropin_source(unit, name))
    source_dir = shlex.quote(dropin_dir(unit))
    live = shlex.quote(f'{live_dropin_dir(unit)}/{name}')
    live_dir = shlex.quote(live_dropin_dir(unit))
    return (
        f'if [ -e {source} ]; then {on_boot_hook(UNITS_SCRIPT)}; '
        f'else rm -f {live}; rmdir {live_dir} {source_dir} 2>/dev/null || true; systemctl daemon-reload; fi'
    )


def networkd_hook(directory: NetworkdDirectory, name: str) -> str:
    """Deliver one of networkd's files, or take it back out of the directory networkd reads.

    The write branch is `05-networkd.sh`, which restarts networkd when the
    file changed. The delete branch removes the live copy and restarts
    nothing, so the removal takes effect at networkd's next start
    (physical/gateway.md §1.2).
    """
    source = shlex.quote(networkd_source(directory, name))
    live = shlex.quote(f'{directory.live}/{name}')
    return f'if [ -e {source} ]; then {on_boot_hook(NETWORKD_SCRIPT)}; else rm -f {live}; fi'


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


@final
@dataclass(frozen=True)
class _NetworkdDelivery:
    """One directory `05-networkd.sh.j2` delivers into, every value already quoted for the shell."""

    source: str
    live: str
    suffixes: tuple[str, ...]


def networkd_script() -> str:
    """The boot-chain script that delivers networkd's configuration and restarts networkd onto it.

    Every source in each of `NETWORKD_DIRECTORIES` is copied into the live
    directory when the copy there differs, and once every copy is done, a
    networkd that is running is restarted once if any of them changed and
    none failed. A copy that failed means no restart and a non-zero exit. It
    only adds, since both live directories are shared with the firmware
    (`networkd_hook` retires this program's own files). Why each of these is
    so is physical/gateway.md §1.2.
    """
    return templates.render(
        TEMPLATE_PACKAGE,
        f'templates/{NETWORKD_SCRIPT}.j2',
        cluster=conventions.CLUSTER_NAME,
        directories=tuple(
            _NetworkdDelivery(
                source=shlex.quote(skeleton_path(directory.source)),
                live=shlex.quote(directory.live),
                suffixes=tuple(shlex.quote(suffix) for suffix in directory.suffixes),
            )
            for directory in NETWORKD_DIRECTORIES
        ),
        unit=shlex.quote(NETWORKD_UNIT),
    )


def packages_script(
    packages: Sequence[str],
    *,
    cache: str = DPKG_DIR,
    base: str = DPKG_BASE_DIR,
    status: str = DPKG_STATUS,
    release: str = FIRMWARE_RELEASE,
    locks: str = FILE_LOCKS,
    history: str = DPKG_HISTORY,
    fwupdate: str = FIRMWARE_UPDATE_MARK,
) -> str:
    """The boot-chain script that reinstalls what a firmware update wiped.

    The set is data and everything else is mechanism (physical/gateway.md
    §1.2): one transaction, an offline cache resolved against the saved
    firmware base and refreshed on the boot apt succeeded, that cache as the
    fallback for the boot where apt is unreachable, a wait for the firmware's
    package restore on the boot after a firmware update, and a wait for
    dpkg's lock before every dpkg it runs.

    The set is sorted and deduplicated, so the file the device holds is a
    function of what the installation requires rather than of the order it
    was stated in, and each name is quoted for the shell that reads the
    array, so a name carrying a space stays one entry.

    `cache` is the offline cache; the directory apt downloads the set into
    sits beside it. `base` is the directory the firmware base is saved in
    (`DPKG_BASE_DIR`), `status` the live database it is saved from
    (`DPKG_STATUS`), and `release` the running firmware's release it is saved
    under (`FIRMWARE_RELEASE`). `locks` is the kernel's table of file locks
    (`FILE_LOCKS`), read for what holds dpkg's lock, `history` the file the
    script keeps what it found there in (`DPKG_HISTORY`), and `fwupdate` the
    mark of the boot after a firmware update (`FIRMWARE_UPDATE_MARK`). Each
    defaults to the device's own, and is a parameter so the script can be run
    against a tree that is not a device.
    """
    return templates.render(
        TEMPLATE_PACKAGE,
        f'templates/{PACKAGES_SCRIPT}.j2',
        cluster=conventions.CLUSTER_NAME,
        packages=tuple(shlex.quote(package) for package in sorted(set(packages))),
        cache=cache,
        base=base,
        status=status,
        release=release,
        locks=locks,
        history=history,
        restore_unit=FIRMWARE_PACKAGE_RESTORE,
        fwupdate=fwupdate,
    )


def units_script() -> str:
    """The boot-chain script that installs, enables and restarts the units.

    It never restarts `udm-boot.service`, which is the oneshot running it, and
    it converges the drop-in directories before the unit files. It only adds
    to the unit store, from which `unit_hook` retires a unit, and mirrors
    deletions into a `<unit>.d` it has a source for (physical/gateway.md
    §1.2).
    """
    return templates.render(
        TEMPLATE_PACKAGE,
        f'templates/{UNITS_SCRIPT}.j2',
        cluster=conventions.CLUSTER_NAME,
        unit_source_dir=UNIT_SOURCE_DIR,
        live_unit_dir=LIVE_UNIT_DIR,
        # The suffixes come with the directories, because the globs the script
        # walks and the kinds `unit` and `dropin` accept are one decision: a
        # source this layer hands over is a source that script picks up.
        unit_suffix=UNIT_SUFFIX,
        dropin_dir_suffix=DROPIN_DIR_SUFFIX,
        dropin_suffix=DROPIN_SUFFIX,
    )


def udm_boot_unit() -> str:
    """The vendored oneshot that runs the boot chain, exactly as upstream has it.

    Not rendered: the pin in its header says which upstream commit these bytes
    are, and a file assembled from parameters could not carry that claim.
    """
    return templates.load(TEMPLATE_PACKAGE, f'templates/{UDM_BOOT_UNIT}')


def _asker(opts: pulumi.ResourceOptions) -> str:
    """The name of the component that asked for a resource, read off the `opts` it handed over.

    A child's logical name carries the `name` of the component the URN places
    it under (style/pulumi.md), and the URN places it under `opts.parent`; so
    the name is read off that one fact rather than passed beside it, and the
    two cannot disagree. An `opts` whose parent is not a component — none, or
    a custom resource — is refused here, before anything is registered: the
    rule has no name to give such a resource, and a file parented on a custom
    resource is a shape no layer above the mechanism declares.
    """
    parent = opts.parent
    if not isinstance(parent, Component):
        raise ValueError(
            f'a device resource is named for the component the URN places it under (style/pulumi.md), '
            f'so `opts` must carry a component as its parent; it carries {parent!r}'
        )
    return parent.pulumi_resource_name


class DevicePersistence(Component, pulumi_type='kluster:gateway:DevicePersistence'):
    """The boot chain, the custom root's skeleton, and the way in for the layers above."""

    def __init__(
        self,
        name: str,
        *,
        connection: provider.Connection,
        packages: Sequence[str],
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        """Declare the mechanism, with `packages` as the set the device must hold.

        `packages` is the union of what the layers above require. An empty set
        is refused rather than rendered: the script expands the set into one
        `apt-get install`, and an empty expansion under `set -u` fails the boot
        it was supposed to repair. The refusal comes before the registration, so
        a rejected argument leaves no half-built component behind for the parent
        backstop to blame the next resource on (framework/pulumi.md §1.3).
        """
        if not packages:
            raise ValueError(
                'DevicePersistence needs at least one package: the device holds none of its own, and an '
                'empty set renders a script that fails on the boot it exists to repair'
            )
        super().__init__(name, opts=opts)
        self._connection: provider.Connection = connection

        # The unit converger comes first because every unit delivered through
        # this layer runs it as its hook, and a hook that runs a script the
        # device has not been given fails its own apply; networkd's converger
        # is the same to networkd's files.
        self.units: provider.DeviceFile = self.on_boot_script(UNITS_SCRIPT, units_script(), opts=self.child_opts())
        self.networkd: provider.DeviceFile = self.on_boot_script(
            NETWORKD_SCRIPT, networkd_script(), opts=self.child_opts()
        )
        self.packages: provider.DeviceFile = self.on_boot_script(
            PACKAGES_SCRIPT, packages_script(packages), opts=self.child_opts()
        )
        self.skeleton: dict[str, provider.DeviceDirectory] = {
            directory: self.skeleton_dir(directory, opts=self.child_opts()) for directory in SKELETON
        }
        # The anchor of the chain, delivered as a unit source like any other:
        # what makes a wiped `/etc` recoverable is that the device already holds
        # the file, and `20-units.sh` is what puts it back.
        self.udm_boot: provider.DeviceFile = self.unit(UDM_BOOT_UNIT, udm_boot_unit(), opts=self.child_opts())

        self.register_outputs({})

    def on_boot_script(
        self, name: str, content: pulumi.Input[str], *, opts: pulumi.ResourceOptions
    ) -> provider.DeviceFile:
        """One script of the boot chain, run once it lands.

        The delivery runs it, so the path that recovers a device after a
        firmware update is the path every apply exercises. `name` carries the
        numeric prefix that orders it, and `opts` is the calling component's
        `child_opts()`.
        """
        return self._declare(
            'on-boot',
            name,
            path=on_boot_path(name),
            content=content,
            mode=SCRIPT_MODE,
            hook=on_boot_hook(name),
            opts=opts,
        )

    def executable(
        self,
        name: str,
        content: pulumi.Input[str],
        *,
        hook: str | None = None,
        opts: pulumi.ResourceOptions,
    ) -> provider.DeviceFile:
        """One executable under `bin/`, delivered with an optional post-apply hook.

        Defaults to no hook: whatever runs it finds it at its path when it runs
        (physical/gateway.md §1.2), and a long-running service may pass a hook
        that restarts its unit when the executable changes. Only the file named
        is managed, so an executable placed by hand beside it is left alone.

        It waits on the directory it lands in, which is the edge a destroy
        needs: Pulumi deletes in reverse dependency order, and a directory
        deleted before the files in it refuses to go and fails the run
        (`provider.DeviceDirectory`).
        """
        return self._declare(
            'bin',
            name,
            path=executable_path(name),
            content=content,
            mode=SCRIPT_MODE,
            hook=hook,
            opts=opts,
            after=(self.skeleton[BIN],),
        )

    def unit(self, name: str, content: pulumi.Input[str], *, opts: pulumi.ResourceOptions) -> provider.DeviceFile:
        """One systemd unit, converged into the live store — and retired from it.

        The source lands under the custom root, where a firmware update leaves
        it, and the hook is `20-units.sh`: installed, enabled, and restarted if
        its file changed. The delete of this resource is what retires the unit,
        in the same session (`unit_hook`).

        Only a `.service` is accepted, because that is the one glob the
        converger walks: another kind would sit on the device installed by
        nothing, which this mechanism cannot report.

        It waits on the converger, which its hook runs, and on the directory it
        lands in for the reason `executable` does.
        """
        if not name.endswith(UNIT_SUFFIX):
            raise ValueError(
                f'{name!r} is not a {UNIT_SUFFIX} unit, and {UNITS_SCRIPT} converges no other kind: '
                f'a source it does not walk would land on the device and be installed by nothing'
            )
        return self._declare(
            'unit',
            name,
            path=unit_source(name),
            content=content,
            mode=FILE_MODE,
            hook=unit_hook(name),
            opts=opts,
            after=(self.units, self.skeleton[UNITS]),
        )

    def dropin(
        self, unit: str, name: str, content: pulumi.Input[str], *, opts: pulumi.ResourceOptions
    ) -> provider.DeviceFile:
        """One drop-in on a unit, converged into the live store, and taken back off it.

        A drop-in amends a unit, which may be one this program never writes,
        such as an instance of systemd's own `systemd-nspawn@.service`. The
        source lands in `<unit>.d` under the unit sources, and the hook is
        `20-units.sh`: installed, and systemd reloaded, with nothing enabled or
        started (physical/gateway.md §1.2). The delete of this resource takes
        the statement off again, in the same session (`dropin_hook`).

        Both suffixes are held to what systemd reads, and to what the converger
        therefore walks: anything else would land on the device and be read by
        nobody. It waits on the converger and on the unit source directory for
        the reasons `unit` does.
        """
        if not unit.endswith(UNIT_SUFFIX):
            raise ValueError(
                f'{unit!r} is not a {UNIT_SUFFIX} unit, and {UNITS_SCRIPT} converges the drop-ins of no other '
                f'kind: a directory it does not walk would land on the device and be read by nothing'
            )
        if not name.endswith(DROPIN_SUFFIX):
            raise ValueError(
                f'{name!r} is not a {DROPIN_SUFFIX} drop-in, and systemd opens no other file in a '
                f'{DROPIN_DIR_SUFFIX} directory: it would land on the device and be read by nothing'
            )
        return self._declare(
            'dropin',
            f'{unit}{DROPIN_DIR_SUFFIX}/{name}',
            path=dropin_source(unit, name),
            content=content,
            mode=FILE_MODE,
            hook=dropin_hook(unit, name),
            opts=opts,
            after=(self.units, self.skeleton[UNITS]),
        )

    def networkd_file(
        self, directory: NetworkdDirectory, name: str, content: pulumi.Input[str], *, opts: pulumi.ResourceOptions
    ) -> provider.DeviceFile:
        """One file of systemd-networkd's configuration, delivered into the directory networkd reads.

        `directory` is one of `NETWORKD_DIRECTORIES`. The source lands under
        the custom root, where a firmware update leaves it, and the hook is
        `05-networkd.sh`: copied into place, and networkd restarted onto it if
        it changed. The delete of this resource takes the live copy away and
        restarts nothing (`networkd_hook`).

        The suffix is held to what networkd reads in that directory, and to
        what the converger therefore walks: a file of another suffix would land
        on the device and be read by nobody.

        It waits on the converger and on the directory it lands in, for the
        reasons `unit` does.
        """
        if directory not in NETWORKD_DIRECTORIES:
            raise ValueError(
                f'{directory!r} is not a directory {NETWORKD_SCRIPT} delivers into, so a file there would land on '
                f'the device and be read by nothing'
            )
        if not name.endswith(directory.suffixes):
            raise ValueError(
                f'{name!r} is not one of {", ".join(directory.suffixes)}, the files networkd reads in '
                f'{directory.live}: it would land on the device and be read by nothing'
            )
        return self._declare(
            'networkd',
            f'{directory.source}/{name}',
            path=networkd_source(directory, name),
            content=content,
            mode=FILE_MODE,
            hook=networkd_hook(directory, name),
            opts=opts,
            after=(self.networkd, self.skeleton[directory.source]),
        )

    def skeleton_dir(self, name: str, *, opts: pulumi.ResourceOptions) -> provider.DeviceDirectory:
        """One directory under the custom root, whose contents are the caller's.

        What is declared is the directory itself and nothing inside it, so a
        directory this program stops declaring is removed only while it is
        empty. No hook.
        """
        return provider.DeviceDirectory(
            f'{_asker(opts)}-skeleton-{name}',
            connection=self._connection,
            path=skeleton_path(name),
            mode=DIRECTORY_MODE,
            owner=conventions.gateway.SSH_USER,
            opts=opts,
        )

    def _declare(
        self,
        kind: str,
        name: str,
        *,
        path: str,
        content: pulumi.Input[str],
        mode: str,
        hook: str | None,
        opts: pulumi.ResourceOptions,
        after: Sequence[pulumi.Resource] = (),
    ) -> provider.DeviceFile:
        """One file of the mechanism, however it was asked for.

        The resource is named for the component that asked (`_asker`), the
        kind, and the file's own name — suffix included — so that two files
        that merely share a stem stay two resources, and `…-bin-x.sh` and
        `…-unit-x.service` stay apart. The name refuses nothing about the
        path: two components asking for one file register two URNs at one
        place, and the path census over the program is what catches that.
        """
        return provider.DeviceFile(
            f'{_asker(opts)}-{kind}-{name}',
            connection=self._connection,
            path=path,
            content=content,
            mode=mode,
            owner=conventions.gateway.SSH_USER,
            hook=hook,
            opts=pulumi.ResourceOptions.merge(pulumi.ResourceOptions(depends_on=list(after)), opts),
        )
