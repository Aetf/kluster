"""The nspawn runtime: what it declares, and what its convergers do to a device.

Nothing here contacts a device, and nothing here knows what a container
service is: the runtime is the framework, so what is exercised is what it does
for *a* machine. Which file lands where, what runs after one lands, and what a
rollback moves.

The two convergers, the hook a machine's file runs once it lands, and the
rollback are exercised by **running them**, against a directory tree this
module builds and a `systemctl` it can read back. That is the tier a script
handed no machines needs: every claim about which machines it acts on is a
claim about what it finds on a disk, and reading the rendered text back would
only restate the template. The cases therefore disagree with the declaration
on purpose — a tree with no settings, a settings file that went away under a
running machine, a half-written file a push abandoned, a named pipe where a
file was expected — because that is the device state the operator meets and
no declaration describes it. Each script leads a POSIX session of its own
(`process_sessions`), so a converger that waits on such a pipe fails at its
bound and leaves nothing waiting behind it.

The bridge watchdog is run as well, over a stand-in `ip` whose links a case
sets: what it decides is which machine a port belongs to, and that is read
from what it attaches.

The other renderers are plain functions over plain data, so those cases read
their output directly; the component is declared once against mocks, which is
where a wiring mistake would surface.
"""

from __future__ import annotations

import errno
import fnmatch
import os
import re
import shlex
import subprocess
from collections.abc import Callable, Generator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import IO, final

import process_sessions
import psutil
import pulumi
import pytest
import pytest_asyncio
from device_places import DEVICE_DIRECTORY, DEVICE_FILE
from fake_systemd import FakeSystemd
from mock_monitor import Declaration, Recorder, declaring, run_with

from kluster import conventions
from kluster.components.gateway import nspawn, persistence
from kluster.components.gateway.nspawn import NspawnRuntime
from kluster.components.gateway.persistence import DevicePersistence
from kluster.providers.device_files.provider import SUPERSEDED_SUFFIX, Connection, DeviceFile, marker_path
from kluster.providers.device_files.ssh import STAGING_SUFFIX
from putils import Component

NAME = 'runtime'
#: The mechanism the runtime asks. The path discipline is layer one's, and the
#: resource that comes back is the runtime's: parented on it and named for it,
#: so nothing below keys on this name but the mechanism's own files.
MECHANISM = 'mechanism'
#: A component that has a machine, whose drop-in is therefore named for it.
WORKLOAD = 'workload'
HOST = str(conventions.overlay.UDM)
HOST_KEY = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIexample'

#: A machine to declare files for, named so that it is not a service of this
#: repository's own: the runtime knows no service and neither does this suite.
MACHINE = 'plain'


class Workload(Component, pulumi_type='test:gateway:Workload'):
    """A component that has a machine, which is what declares that machine's drop-in.

    It stands in for `container.Container`: the runtime is the framework and
    knows no service, so the file that carries one machine's restart policy and
    bridge binding is the workload's, like every other file of that machine.
    """

    def __init__(self, name: str, *, runtime: NspawnRuntime, opts: pulumi.ResourceOptions | None = None) -> None:
        super().__init__(name, opts=opts)
        self.dropin: DeviceFile = runtime.dropin(MACHINE, bridge='br5', opts=self.child_opts())
        self.register_outputs({})


@pytest_asyncio.fixture(scope='module', loop_scope='module', autouse=True)
async def monitor() -> Recorder:
    """What the run registered, for the cases that read declarations directly.

    One run for the module, which cases add to as they go: a case that
    declares a `Workload` registers its drop-in here. So a case that reads the
    run as a whole reads only the runtime's own registrations
    (`runtime_declarations`), and what it finds does not depend on which cases
    ran before it.
    """
    return await run_with(Recorder(), stack='physical')


@pytest_asyncio.fixture(scope='module', loop_scope='module', autouse=True)
async def mechanism(monitor: Recorder) -> DevicePersistence:
    """The layer this one is built on, declared the way `Gateway` declares it."""
    async with declaring():
        layer_one = DevicePersistence(
            MECHANISM,
            connection=Connection(host=HOST, host_key=HOST_KEY, username=conventions.gateway.SSH_USER),
            packages=NspawnRuntime.REQUIRED_PACKAGES,
        )
    return layer_one


@pytest_asyncio.fixture(scope='module', loop_scope='module', autouse=True)
async def runtime(mechanism: DevicePersistence) -> NspawnRuntime:
    """The runtime on that mechanism, declared once."""
    async with declaring():
        framework = NspawnRuntime(NAME, mechanism=mechanism)
    return framework


def runtime_declarations(monitor: Recorder) -> list[Declaration]:
    """What the runtime itself declared, at any depth below it, and none a case added."""
    return [
        declaration
        for declaration in monitor.declared
        if _below_runtime(monitor, monitor.options_of(declaration.name, declaration.typ).parent)
    ]


def _below_runtime(monitor: Recorder, parent: str) -> bool:
    """Whether the resource whose parent is `parent` sits anywhere below the runtime."""
    while parent:
        if parent.endswith(f'::{NAME}'):
            return True
        parent = monitor.registrations[parent].parent if parent in monitor.registrations else ''
    return False


##
## What the runtime puts on the device
##


def test_the_framework_reaches_the_device_only_through_the_mechanism(monitor: Recorder) -> None:
    """Every piece is a file layer one placed, and each belongs to this layer.

    The runtime decides what it needs on the device; where a boot-chain script,
    an executable, a unit, a file of networkd's configuration or a directory
    goes and what runs once it lands is layer one's, and the resource comes
    back as a child of the component that asked.
    """
    for name in (
        f'{NAME}-on-boot-{nspawn.NSPAWN_UNITS_SCRIPT}',
        f'{NAME}-on-boot-{nspawn.MACHINES_SCRIPT}',
        f'{NAME}-bin-{nspawn.ROLLBACK_PROGRAM}',
        f'{NAME}-bin-{nspawn.WATCHDOG_WORKER}',
        f'{NAME}-unit-{nspawn.WATCHDOG_UNIT}',
        f'{NAME}-skeleton-{nspawn.SKELETON}',
        f'{NAME}-networkd-{persistence.NETWORKD_CONF.source}/{nspawn.NETWORKD_DROPIN}',
        f'{NAME}-networkd-{persistence.NETWORKD_NETWORK.source}/{nspawn.MACHINES_NETWORK}',
    ):
        assert monitor.options_of(name).parent.endswith(f'::{NAME}'), name


def test_the_watchdog_is_a_unit_and_an_executable_rather_than_a_boot_script() -> None:
    """The local rule: it configures nothing of systemd's, so it is not a script.

    What it needs of the device is a place its unit can find it and the
    directory whose files say which bridge a container belongs to — both of
    them paths another layer decides, so the pair is only correct as long as it
    agrees with them.
    """
    unit = nspawn.watchdog_unit()
    worker = nspawn.watchdog_worker()

    assert f'ExecStart={persistence.executable_path(nspawn.WATCHDOG_WORKER)}' in unit
    assert 'Restart=always' in unit
    assert nspawn.LIVE_NSPAWN_DIR in worker


##
## What a machine's unit says that its settings file cannot
##


#: The `Restart=` values under which systemd restarts a service that exited,
#: as systemd.service(5) lists them: every value but `no`.
RESTARTING = frozenset({'always', 'on-success', 'on-failure', 'on-abnormal', 'on-abort', 'on-watchdog'})


def _restart(unit: str) -> str:
    """The value of the one `Restart=` line a unit file carries."""
    (value,) = (line.removeprefix('Restart=') for line in unit.splitlines() if line.startswith('Restart='))
    return value


def test_every_machine_is_kept_running_by_a_policy_the_template_unit_has_none_of() -> None:
    """Without it a machine that died stays down until the next boot or push.

    The policy is on the machine's own instance of the template unit, which is
    the only place it can be: `systemd-nspawn@.service` is shared by every
    machine on the device, and a settings file describes the container rather
    than the unit.
    """
    for bridge in (None, 'br5'):
        rendered = nspawn.machine_dropin('plain', bridge=bridge)

        assert _restart(rendered) in RESTARTING, bridge

    assert nspawn.MACHINE_DROPIN.endswith(persistence.DROPIN_SUFFIX)


def test_a_machine_on_a_bridge_is_ordered_after_that_bridge_and_bound_to_nothing() -> None:
    """Ordering, and deliberately no binding on the same device unit.

    The ordering holds a start systemd queues while the bridge is coming up.
    A binding would additionally stop the machine when the bridge went away,
    and nothing would start it back up: a dependency stop forbids the restart
    policy from acting, so the machine would sit stopped until the next boot or
    the next push. Its absence is the statement being pinned here.

    The assertions read rendered directive lines and ignore comments. A
    whole-file negative check is unusable — the template's comment names
    `BindsTo=` while explaining its absence, so it is red on a correct
    template — and a whole-file positive check on `After=` would be satisfied
    by comment text alone. Editing either the comment or these assertions
    touches both.
    """
    rendered = nspawn.machine_dropin('plain', bridge='br5')
    unit = nspawn.interface_device_unit('br5')

    directives = [line for line in rendered.splitlines() if not line.startswith('#')]

    assert unit == 'sys-subsystem-net-devices-br5.device'
    assert f'After={unit}' in directives
    assert not [line for line in directives if line.startswith(('BindsTo', 'Requires'))]


def test_a_machine_in_the_hosts_namespace_names_no_bridge_at_all() -> None:
    """It has no bridge to be ordered after, and the file says nothing about one.

    The overlay daemon runs in the host's network namespace, so the section an
    ordering would go in is absent rather than empty — a machine that named a
    device unit nothing creates would name an ordering against something that
    never activates, which holds nothing back and leaves a start that fails on
    the missing bridge.
    """
    rendered = nspawn.machine_dropin('plain', bridge=None)

    assert '[Unit]' not in rendered
    assert not [line for line in rendered.splitlines() if line.startswith(('After', 'BindsTo', 'Requires'))]


def test_an_interfaces_device_unit_is_its_escaped_sysfs_path() -> None:
    """systemd names a device unit after its path, and escapes what a path may not carry.

    A bridge whose name carries a hyphen is the case that separates the escaped
    name from the plain one: unescaped, the unit would name a device that does
    not exist, and the ordering would be against something that never activates.
    """
    assert nspawn.interface_device_unit('br-lan') == 'sys-subsystem-net-devices-br\\x2dlan.device'


@pytest.mark.asyncio
async def test_a_machines_drop_in_is_a_resource_of_the_component_that_has_the_machine(
    monitor: Recorder, runtime: NspawnRuntime
) -> None:
    """The runtime decides what the unit must say; the file belongs to the caller.

    A machine's drop-in is declared when that machine is, by the component that
    declares the machine, so the statement comes off the unit in the update
    that stops declaring it — while where such a file goes and what runs once it
    lands stays layer one's.
    """
    unit = nspawn.machine_unit('plain')
    async with declaring():
        workload = Workload(WORKLOAD, runtime=runtime)

    inputs = monitor.inputs_of(f'{WORKLOAD}-dropin-{unit}.d/{nspawn.MACHINE_DROPIN}')

    assert _restart(str(inputs['content'])) in RESTARTING
    assert str(await workload.dropin.urn.future()).endswith(f'{nspawn.MACHINE_DROPIN}')
    assert monitor.options_of(f'{WORKLOAD}-dropin-{unit}.d/{nspawn.MACHINE_DROPIN}').parent.endswith(f'::{WORKLOAD}')


##
## What runs after a machine's file lands
##


#: What the machine converger's stand-in exits with, read from its environment.
MACHINES_STATUS = 'MACHINES_STATUS'


@final
@dataclass(frozen=True)
class _Hooked:
    """The device tree with the boot chain and `bin/` beside it, for a machine's hook to run on.

    The hook is the production one, pointed at the tree by the layout it is
    built from. The two convergers and the rollback are stand-ins that write
    their name and arguments to `ran` as they run, and the machine converger
    exits with what the case hands it; what the scripts themselves do is held
    by their own cases below, and these hold what the hook does with them.
    """

    device: _Device
    ran: Path

    def run(self, hook: str, *, converger_status: int = 0) -> tuple[int, list[str]]:
        """Run `hook` under the host's `/bin/sh`, and say what it ran, in order.

        The push runs it under root's login shell instead, the way the
        `device_files` `ssh` module docstring describes.
        """
        completed = process_sessions.run(
            ['/bin/sh', '-c', hook],
            env={'PATH': f'{self.device.systemd.tools}:/usr/bin:/bin', MACHINES_STATUS: str(converger_status)},
            timeout=CONVERGER_TIMEOUT,
        )
        ran = self.ran.read_text(encoding='utf-8').splitlines() if self.ran.exists() else []
        self.ran.unlink(missing_ok=True)
        return completed.returncode, ran


@pytest.fixture
def hooked(device: _Device, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Hooked:
    on_boot = tmp_path / 'on_boot.d'
    executables = tmp_path / 'bin'
    on_boot.mkdir()
    executables.mkdir()
    monkeypatch.setattr(conventions.gateway, 'ON_BOOT_D', str(on_boot))
    monkeypatch.setattr(persistence, 'BIN_DIR', str(executables))
    monkeypatch.setattr(nspawn, 'MACHINES', str(device.machines))
    box = _Hooked(device=device, ran=tmp_path / 'ran')
    for path, status in (
        (Path(persistence.on_boot_path(nspawn.NSPAWN_UNITS_SCRIPT)), '0'),
        (Path(persistence.on_boot_path(nspawn.MACHINES_SCRIPT)), f'"${MACHINES_STATUS}"'),
        (Path(persistence.executable_path(nspawn.ROLLBACK_PROGRAM)), '0'),
    ):
        _ = path.write_text(
            f'#!/bin/sh\nprintf \'%s\\n\' "${{0##*/}}${{1:+ $*}}" >> {shlex.quote(str(box.ran))}\nexit {status}\n',
            encoding='utf-8',
        )
        path.chmod(0o755)
    return box


def rolled_back(ran: list[str]) -> list[str]:
    """The rollbacks among what a hook ran."""
    return [line for line in ran if line.split()[0] == nspawn.ROLLBACK_PROGRAM]


def test_a_machine_that_did_not_come_up_is_rolled_back_and_the_push_fails(hooked: _Hooked) -> None:
    """Converging is not evidence that the machine runs, so systemd is asked.

    A machine that did not reach active leaves the device on the tree this push
    displaced and the operation non-zero: the resource is not recorded as
    applied, so the next preview still has the work to do, and the operator
    finds a red apply rather than a resolver that has been down since a push
    that reported success. The same push over a machine that came up rolls
    nothing back.
    """
    _ = declare(hooked.device, 'plain')
    hook = nspawn.machine_hook('plain', nspawn.rootfs_path('plain'), rollback=True)

    status, ran = hooked.run(hook)

    assert status != 0
    # The whole run, in order: a gate that asked before the convergers ran
    # would ask about the tree the machine was running before this push.
    assert ran == [nspawn.NSPAWN_UNITS_SCRIPT, nspawn.MACHINES_SCRIPT, f'{nspawn.ROLLBACK_PROGRAM} plain']

    hooked.device.systemd.activate(nspawn.machine_unit('plain'))
    status, ran = hooked.run(hook)

    assert status == 0
    assert not rolled_back(ran)


def test_only_the_root_filesystems_hook_rolls_anything_back(hooked: _Hooked) -> None:
    """The tree is the only piece of a machine with a displaced copy beside it.

    A configuration file's hook that swapped it would replace a tree that had
    nothing to do with the failure and leave the bad configuration in place —
    so the next push would deliver it again, fail again, and swap again. Such a
    hook fails without touching the tree.
    """
    _ = declare(hooked.device, 'plain', files={'Caddyfile': 'one\n'})

    status, ran = hooked.run(nspawn.machine_hook('plain', nspawn.machine_file('plain', 'Caddyfile'), rollback=False))

    assert status != 0
    assert not rolled_back(ran)


def test_the_health_gate_holds_only_a_machine_that_could_have_started(hooked: _Hooked) -> None:
    """Two cases the push produces, and the gate has to survive both.

    The same command runs after a delete: a machine being retired is *supposed*
    not to be active, and holding the delete to an active unit would fail the
    delete that was removing it. And on the push that creates a machine its
    configuration lands before its root filesystem does, so the converger skips
    it — a gate that fired then would fail every file of every new machine.
    Neither machine here is running.
    """
    _ = declare(hooked.device, 'retired')
    _ = declare(hooked.device, 'arriving', tree=False, files={'Caddyfile': 'one\n'})

    for machine in ('retired', 'arriving'):
        status, ran = hooked.run(
            nspawn.machine_hook(machine, nspawn.machine_file(machine, 'Caddyfile'), rollback=False)
        )

        assert status == 0, machine
        # The convergers run either way: a file that has just gone is a change
        # the device still has to be told about.
        assert set(ran) == {nspawn.NSPAWN_UNITS_SCRIPT, nspawn.MACHINES_SCRIPT}, machine


def test_the_convergers_exit_status_reaches_the_apply(hooked: _Hooked) -> None:
    """It reports what only it learns, and a hook that dropped it would lie.

    A machine of this push's set that failed to start, or a live directory the
    script refused to touch, is a failure no `is-active` of *this* machine
    would see — and a green apply over a device that printed a failure is the
    one outcome this mechanism must not produce. This machine is up, so nothing
    of its own is rolled back.
    """
    _ = declare(hooked.device, 'plain')
    hooked.device.systemd.activate(nspawn.machine_unit('plain'))

    status, ran = hooked.run(
        nspawn.machine_hook('plain', nspawn.rootfs_path('plain'), rollback=True), converger_status=4
    )

    assert status == 4
    assert not rolled_back(ran)


def test_the_settings_are_mirrored_before_the_machines_are_started(hooked: _Hooked) -> None:
    """A machine started against settings not yet mirrored is on the wrong network.

    The hook runs the two scripts in the order the boot chain runs them, which
    is what the numeric prefixes are for.
    """
    _ = declare(hooked.device, 'plain')
    hooked.device.systemd.activate(nspawn.machine_unit('plain'))

    _, ran = hooked.run(nspawn.machine_hook('plain', nspawn.nspawn_path('plain'), rollback=False))

    assert ran == [nspawn.NSPAWN_UNITS_SCRIPT, nspawn.MACHINES_SCRIPT]


def test_a_machine_keeps_no_file_whose_name_the_runtime_already_uses() -> None:
    """Two things at one path is the machine directory's one failure mode.

    Everything a machine is lives in one directory, so a mounted file called
    `rootfs` or `stamp` would be the tree or the content stamp — and whichever
    was written last would decide what the machine booted. `initial-state` is
    the one whose collision is silent rather than loud: the converger would
    copy a mounted file into a state directory that has never held any and go
    on running.
    """
    _ = nspawn.machine_file('plain', 'Caddyfile')

    reserved = [
        PurePosixPath(path).name
        for path in (
            nspawn.rootfs_path('plain'),
            marker_path(nspawn.rootfs_path('plain')),
            nspawn.state_path('plain'),
            nspawn.stamp_path('plain'),
            nspawn.nspawn_path('plain'),
        )
    ]
    reserved.append(PurePosixPath(nspawn.initial_state_path('plain', 'AdGuardHome.yaml')).parent.name)
    for name in reserved:
        with pytest.raises(ValueError):
            _ = nspawn.machine_file('plain', name)

    # Any settings name and not only this machine's: the mirror keys the live
    # directory by machine name, so a second one here would be installed as
    # another machine's settings and removed as stale in the same run.
    with pytest.raises(ValueError):
        _ = nspawn.machine_file('plain', f'other{nspawn.NSPAWN_SUFFIX}')


def test_a_machine_keeps_no_file_the_content_stamp_cannot_see() -> None:
    """A hidden name is delivered, read by the container, and never stamped.

    The stamp covers the machine's directory as the shell globs it, and a glob
    skips leading-dot names — so a mounted file called `.env` would be pushed,
    bound in, and changing it would restart nothing. That failure is silent
    where the others here are loud, which is why the name is refused at the one
    place a caller can be held to a name at all.
    """
    with pytest.raises(ValueError):
        _ = nspawn.machine_file('plain', '.env')

    _ = nspawn.machine_file('plain', 'resolv.conf')


##
## What the convergers say
##


@final
@dataclass(frozen=True)
class _Device:
    """A device the converger can be run against: its two directories and a systemd.

    `systemd` is the stand-in the script's `systemctl` reaches, carrying the
    two units a device's firmware ships and this converger asks about: the
    target machines hang off, and the template every machine is an instance
    of. What it holds afterwards is which machines are enabled and running,
    and every call the script made to get them there.
    """

    script: Path
    machines: Path
    live: Path
    complaints: Path
    systemd: FakeSystemd


@pytest.fixture
def device(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Device:
    """The production converger, rendered with a tree as its two roots, and a systemd that can be read back."""
    box = _Device(
        script=tmp_path / nspawn.MACHINES_SCRIPT,
        machines=tmp_path / 'machines',
        live=tmp_path / 'live',
        complaints=tmp_path / 'complaints',
        systemd=FakeSystemd(tmp_path / 'systemd'),
    )
    box.machines.mkdir()
    box.systemd.ship('machines.target')
    box.systemd.ship(f'{nspawn.UNIT_TEMPLATE}.service', '[Install]\nWantedBy=machines.target\n')

    monkeypatch.setattr(nspawn, 'MACHINES', str(box.machines))
    monkeypatch.setattr(nspawn, 'LIVE_MACHINES_DIR', str(box.live))
    _ = box.script.write_text(nspawn.machines_script(), encoding='utf-8')
    return box


def declare(
    device: _Device,
    machine: str,
    *,
    settings: str | None = 'machine\n',
    tree: bool = True,
    files: dict[str, str] | None = None,
    initial_state: dict[str, str] | None = None,
) -> Path:
    """Put a machine on the device, the way a push leaves one.

    Every part is optional because the states a push passes through are what
    the converger has to survive: a directory whose settings have not landed
    yet, one whose tree has not, one whose settings were taken away by the
    delete that retired it.
    """
    directory = device.machines / machine
    directory.mkdir(exist_ok=True)
    if settings is not None:
        _ = (directory / f'{machine}{nspawn.NSPAWN_SUFFIX}').write_text(settings, encoding='utf-8')
    if tree:
        (directory / nspawn.ROOTFS).mkdir(exist_ok=True)
        _ = (directory / f'{nspawn.ROOTFS}{nspawn.MARKER_SUFFIX}').write_text('sha256:one\n', encoding='utf-8')
    for name, content in (files or {}).items():
        _ = (directory / name).write_text(content, encoding='utf-8')
    for name, content in (initial_state or {}).items():
        initial = directory / nspawn.INITIAL_STATE / name
        initial.parent.mkdir(parents=True, exist_ok=True)
        _ = initial.write_text(content, encoding='utf-8')
    return directory


#: How long one run of a converger, or of a program a hook runs, may take. A
#: converger that does not return is the failure this bounds: the device runs
#: it from the boot chain, where waiting forever and doing nothing look the
#: same from outside. Below the case bound, so such a run fails as a
#: `TimeoutExpired` naming the script.
CONVERGER_TIMEOUT = 30


def converge(
    device: _Device, *, environment: dict[str, str] | None = None, timeout: float = CONVERGER_TIMEOUT
) -> tuple[int, list[str]]:
    """Run the converger once, and read back what it asked of systemd.

    What it wrote to the boot log's error stream is kept beside that, because
    on this device the log is the whole of what an unattended boot reports.
    The script leads a POSIX session of its own, so whatever it started is
    gone however the run ends, a run cut off at `timeout` included.
    """
    _ = device.systemd.take_calls()
    completed = process_sessions.run(
        ['/bin/bash', str(device.script)],
        env={'PATH': f'{device.systemd.tools}:/usr/bin:/bin', **(environment or {})},
        timeout=timeout,
    )
    _ = device.complaints.write_bytes(completed.stderr)
    return completed.returncode, device.systemd.take_calls()


def started(commands: list[str]) -> set[str]:
    """The machines the converger restarted, by name."""
    return {
        line.removeprefix(f'restart {nspawn.UNIT_TEMPLATE}').removesuffix('.service')
        for line in commands
        if line.startswith('restart ')
    }


def test_the_converger_is_told_no_machines_and_finds_them_anyway(device: _Device) -> None:
    """The whole of the change: what exists is what is on the disk.

    The rendered script names no machine — there is no list in it to fall out
    of step with the declarations, and adding a service rewrites none of it —
    and two machines that were never mentioned to it are linked, enabled and
    started because their directories are there.
    """
    _ = declare(device, 'alice')
    _ = declare(device, 'bob')

    status, commands = converge(device)

    assert 'alice' not in device.script.read_text(encoding='utf-8')
    assert status == 0
    assert started(commands) == {'alice', 'bob'}
    for machine in ('alice', 'bob'):
        assert (device.live / machine).resolve() == device.machines / machine / nspawn.ROOTFS
    assert device.systemd.enabled == {'machines.target', nspawn.machine_unit('alice'), nspawn.machine_unit('bob')}


def test_a_device_with_no_machines_on_it_converges_to_nothing(device: _Device) -> None:
    """The first push of a device delivers the framework before anything runs on it.

    So an empty machines root is a legitimate state and not an error — the
    converger is on the box before any service is, and it is also the state a
    factory reset leaves.
    """
    status, commands = converge(device)

    assert status == 0
    assert started(commands) == set()
    assert device.live.is_dir()


def test_a_directory_with_no_settings_file_is_not_a_machine(device: _Device) -> None:
    """A tree alone cannot make one, which is what bounds what a leftover can do.

    The settings file is what `30-nspawn-units.sh` mirrors on, so making it the
    same test here keeps the two convergers from disagreeing about what exists.
    A directory holding only a tree is a machine whose first push has not
    finished or one whose delete has — and starting either would boot a
    container on the template unit's defaults, which for a bridged machine is a
    virtual ethernet pair attached to nothing.
    """
    _ = declare(device, 'partial', settings=None)

    status, commands = converge(device)

    assert status == 0
    assert started(commands) == set()
    assert not (device.live / 'partial').exists()


def test_a_machine_whose_settings_went_away_is_retired_and_its_tree_cannot_bring_it_back(
    device: _Device,
) -> None:
    """The delete that stops declaring a machine is what retires it on the device.

    Removing a `Container` deletes its files, and the settings file going is
    the event: the machine is disabled and unlinked on that hook, and stays
    that way on every boot afterwards even though the tree its artifact left
    behind is still on the disk. A converger that took a tree for a machine
    would restart a service the declaration no longer holds, once, at the next
    firmware update — with nothing to connect the two.
    """
    directory = declare(device, 'alice')
    _ = converge(device)

    (directory / f'alice{nspawn.NSPAWN_SUFFIX}').unlink()
    status, commands = converge(device)

    assert status == 0
    assert nspawn.machine_unit('alice') not in device.systemd.enabled | device.systemd.active
    assert not (device.live / 'alice').exists()
    assert device.complaints.read_text(encoding='utf-8') == '', (
        "the links a retirement removes are not the boot log's to report; the converger says what it retired"
    )
    assert (directory / nspawn.ROOTFS).is_dir(), 'the tree is exactly what is left behind'

    status, commands = converge(device)

    assert status == 0
    assert started(commands) == set()
    assert not (device.live / 'alice').exists()


def test_a_machine_whose_tree_has_not_landed_is_skipped_and_its_siblings_are_not(device: _Device) -> None:
    """Every file of a machine runs this script, and the tree lands last.

    So the settings of a machine being created arrive at a converger that
    cannot start it yet. That is not an error and it is not a reason to leave
    the rest of the device unconverged: the tree's own delivery is what starts
    that machine, and until then its sibling converges normally.
    """
    _ = declare(device, 'arriving', tree=False)
    _ = declare(device, 'settled')

    status, commands = converge(device)

    assert status == 0
    assert started(commands) == {'settled'}
    assert not (device.live / 'arriving').exists()


def test_a_converged_machine_is_left_alone_by_the_next_run(device: _Device) -> None:
    """Otherwise every push would restart the machine carrying its own connection.

    The converger runs as the hook of every file of every machine, so a run
    that found work where there is none would bounce the whole device on each
    of them.
    """
    _ = declare(device, 'alice', files={'Caddyfile': 'one\n'})
    _ = converge(device)

    status, commands = converge(device)

    assert status == 0
    assert started(commands) == set()
    assert not [command for command in commands if 'enable' in command.split()], 'what is enabled stays enabled'


def test_a_machine_that_went_down_is_started_again_though_nothing_about_it_moved(device: _Device) -> None:
    """The stamp says what the machine was last started on, not that it is running.

    A machine that exited, or that somebody stopped, has a stamp that still
    matches every file it is made of, so the stamp alone would call it
    converged — and the boot or push that was meant to bring it back would
    leave it down with nothing reporting it.
    """
    _ = declare(device, 'alice')
    _ = declare(device, 'bob')
    _ = converge(device)

    device.systemd.stop(nspawn.machine_unit('alice'))
    status, commands = converge(device)

    assert status == 0
    assert started(commands) == {'alice'}
    assert device.systemd.active == {nspawn.machine_unit('alice'), nspawn.machine_unit('bob')}


def test_a_machine_is_restarted_when_a_file_it_mounts_changes(device: _Device) -> None:
    """The content stamp covers the machine's directory, so the change is seen.

    Nothing tells the converger which files those are — a machine that mounts
    one more file needs no push of this script — and the file's content is what
    decides, so a file rewritten to what it already said restarts nothing.
    """
    directory = declare(device, 'alice', files={'Caddyfile': 'one\n'})
    _ = converge(device)

    _ = (directory / 'Caddyfile').write_text('two\n', encoding='utf-8')
    status, commands = converge(device)

    assert status == 0
    assert started(commands) == {'alice'}


def test_a_stamp_covers_the_settings_and_the_pin_as_well_as_what_is_mounted(device: _Device) -> None:
    """Those two are what every machine has, and each is a reason to restart one.

    The digest marker is how a new root filesystem reaches the stamp at all —
    the tree is represented by the marker beside it, because walking a root
    filesystem to learn it has not changed costs more than the restart it would
    save — so a machine that skipped it would take a new image and go on
    running the old one until something else moved.
    """
    directory = declare(device, 'alice', settings='left\n')
    _ = converge(device)

    _ = (directory / f'alice{nspawn.NSPAWN_SUFFIX}').write_text('right\n', encoding='utf-8')
    _, commands = converge(device)
    assert started(commands) == {'alice'}

    _ = (directory / f'{nspawn.ROOTFS}{nspawn.MARKER_SUFFIX}').write_text('sha256:two\n', encoding='utf-8')
    _, commands = converge(device)
    assert started(commands) == {'alice'}


def test_a_stamp_is_a_sequence_and_not_a_bag(device: _Device) -> None:
    """Two files that traded contents are a machine that changed, and it says so.

    A checksum over a set that ignored order would call this machine unchanged
    — which is why the order is fixed in the script rather than left to
    whatever a walk returns.
    """
    directory = declare(device, 'alice', settings='left\n', files={'Caddyfile': 'right\n'})
    _ = converge(device)

    _ = (directory / f'alice{nspawn.NSPAWN_SUFFIX}').write_text('right\n', encoding='utf-8')
    _ = (directory / 'Caddyfile').write_text('left\n', encoding='utf-8')
    status, commands = converge(device)

    assert status == 0
    assert started(commands) == {'alice'}


def test_the_converger_reads_what_is_a_file_and_walks_past_what_is_not(device: _Device) -> None:
    """It runs at boot, unattended, so it may not meet anything that waits.

    The stamp is taken over the machine's directory, and a converger that read
    whatever it found there would open a named pipe and block until a writer
    that is not coming arrives — leaving a device that boots, starts nothing,
    and reports nothing. Anything that is not a regular file is skipped, which
    keeps it out of the stamp as well.
    """
    directory = declare(device, 'alice', files={'Caddyfile': 'one\n'})
    _ = converge(device)

    os.mkfifo(directory / 'nobody-writes-here')
    status, commands = converge(device)

    assert status == 0
    assert started(commands) == set()


def test_the_two_files_every_machine_has_are_read_by_kind_like_the_rest(device: _Device) -> None:
    """Naming a file is not knowing what is at that path.

    The settings file and the digest marker are the two the converger reaches
    for by name rather than by walking, and a converger that read them because
    it knew their names would wait forever on a named pipe at either — the same
    hazard the walk is already guarded against, at the two paths most likely to
    be mid-delivery.
    """
    directory = declare(device, 'alice')
    marker = directory / f'{nspawn.ROOTFS}{nspawn.MARKER_SUFFIX}'
    marker.unlink()
    os.mkfifo(marker)

    status, commands = converge(device)

    assert status == 0
    assert started(commands) == {'alice'}, 'a machine whose marker is unreadable still converges'


def test_a_named_pipe_wearing_the_stamps_name_is_taken_away_rather_than_read(device: _Device) -> None:
    """The stamp is the one name under a machine that is the script's own.

    Nothing declares it and nothing but this script writes it, so whatever else
    is at that path is debris. Reading around it would not be enough — the
    write that follows a restart blocks on a named pipe exactly as the read
    does — so it is removed, and the run ends with a stamp the next run can
    compare against.
    """
    directory = declare(device, 'alice')
    os.mkfifo(directory / nspawn.STAMP)

    status, commands = converge(device)

    assert status == 0
    assert started(commands) == {'alice'}
    assert (directory / nspawn.STAMP).is_file()

    status, commands = converge(device)

    assert status == 0
    assert started(commands) == set(), 'the stamp it wrote is the one it reads back'


def test_a_directory_wearing_the_stamps_name_is_taken_away_too(device: _Device) -> None:
    """Otherwise every write fails and the machine is restarted on every run.

    A converger that removed only the kinds it could read past would leave this
    one to bounce a machine forever — including, on a push, the machine
    carrying the deployment's own connection.
    """
    directory = declare(device, 'alice')
    (directory / nspawn.STAMP).mkdir()

    _ = converge(device)
    status, commands = converge(device)

    assert status == 0
    assert (directory / nspawn.STAMP).is_file()
    assert started(commands) == set()


def test_a_link_wearing_the_stamps_name_is_taken_away_and_its_target_left_alone(device: _Device) -> None:
    """A link is the kind that answers for a file that is somewhere else.

    `-e` and `-f` both follow one, so a link is what would pass a kind test and
    still send the write it guards to a path this script never named. It goes
    the way the other debris goes, and what it pointed at is not this script's
    to touch.
    """
    directory = declare(device, 'alice')
    elsewhere = device.machines.parent / 'not-ours'
    _ = elsewhere.write_text('somebody else\n', encoding='utf-8')
    (directory / nspawn.STAMP).symlink_to(elsewhere)

    status, commands = converge(device)

    assert status == 0
    assert started(commands) == {'alice'}
    assert not (directory / nspawn.STAMP).is_symlink()
    assert elsewhere.read_text(encoding='utf-8') == 'somebody else\n'


def test_a_machine_is_a_settings_file_and_not_a_path_that_answers(device: _Device) -> None:
    """What sits at the settings path decides whether there is a machine there.

    Anything that is not a regular file there is a machine the push has not
    finished with or never wrote, so it is not started and its unit is not
    enabled — and the converger does not read it on the way to deciding that.
    """
    directory = declare(device, 'alice')
    (directory / f'alice{nspawn.NSPAWN_SUFFIX}').unlink()
    os.mkfifo(directory / f'alice{nspawn.NSPAWN_SUFFIX}')

    status, commands = converge(device)

    assert status == 0
    assert started(commands) == set()
    assert not (device.live / 'alice').exists()


def test_a_healthy_device_gives_the_boot_log_nothing_to_read(device: _Device) -> None:
    """Nobody watches this box, so what it prints is what a later reader has.

    Every part of a machine's directory that is not a file — the tree, the
    trees a push parks beside it, the state, the initial state — is walked past
    rather than read, and the links enabling a machine makes are enabled
    quietly — the converger says on its output what it enabled — so a
    converged device is silent and anything on that stream is a device that
    needs somebody.
    """
    _ = declare(device, 'alice', files={'Caddyfile': 'one\n'}, initial_state={'AdGuardHome.yaml': 'listen\n'})
    (device.machines / 'alice' / f'{nspawn.ROOTFS}{SUPERSEDED_SUFFIX}').mkdir()

    status, _ = converge(device)

    assert status == 0
    assert device.complaints.read_text(encoding='utf-8') == ''

    status, _ = converge(device)

    assert status == 0
    assert device.complaints.read_text(encoding='utf-8') == ''


#: The locale an SSH login carries on the device at push time, where the boot chain runs in `C`.
PUSH_LOCALE = 'en_US.utf8'


def glob_order(directory: Path, locale: str, names: set[str]) -> list[str]:
    """The order a bash started in `locale` globs `names` of `directory` in."""
    completed = process_sessions.run(
        ['/bin/bash', '-c', 'cd "$1" && printf "%s\\n" *', 'glob', str(directory)],
        env={'PATH': '/usr/bin:/bin', 'LC_ALL': locale},
        text=True,
        check=True,
        timeout=CONVERGER_TIMEOUT,
    )
    return [name for name in completed.stdout.splitlines() if name in names]


def test_the_stamp_does_not_move_with_the_locale_the_script_was_started_in(device: _Device) -> None:
    """The device runs this from systemd at boot and over an SSH login at push time.

    Those two environments carry different locales, and collation is what
    decides the order a glob comes back in: `_beta` sorts after `Caddyfile` in
    one and before it in the other. A stamp that moved with it would bounce
    every machine on the device on each alternation between the two.

    Where this host does not order the two names differently in those two
    locales -- the second one is not installed, and bash falls back to `C`
    with a warning -- the runs could not differ, and the case says so rather
    than passing.
    """
    files = {'Caddyfile': 'one\n', '_beta': 'two\n'}
    directory = declare(device, 'alice', files=files)
    if glob_order(directory, 'C', set(files)) == glob_order(directory, PUSH_LOCALE, set(files)):
        pytest.skip(f'{PUSH_LOCALE} globs {sorted(files)} in the order C does on this host, so no run could move')
    _ = converge(device, environment={'LC_ALL': 'C'})

    status, commands = converge(device, environment={'LC_ALL': PUSH_LOCALE})

    assert status == 0
    assert started(commands) == set()


def test_a_stamp_ignores_a_write_a_push_has_in_flight_or_abandoned(device: _Device) -> None:
    """A push writes to a staged name and renames; the machines are pushed in parallel.

    So one machine's converger hook runs while another machine's file is
    part-written, and a run that counted the staged name would stamp a machine
    differently depending on when it was taken — restarting services for a
    neighbor's write. The same file is what a push that died mid-write leaves
    behind, and it must not become a reason to bounce anything either.
    """
    directory = declare(device, 'alice', files={'Caddyfile': 'one\n'})
    _ = converge(device)

    _ = (directory / f'Caddyfile{STAGING_SUFFIX}').write_text('half\n', encoding='utf-8')
    status, commands = converge(device)

    assert status == 0
    assert started(commands) == set()


def test_a_machine_that_has_never_run_is_given_what_its_initial_state_holds(device: _Device) -> None:
    """The initial state lands where the declaration put it, and nothing carries a mapping.

    What the converger copies is the shape of the machine's initial-state
    directory onto its state directory, so a nested path is delivered as one —
    and the state directory exists either way, because it is a bind source and
    nspawn refuses to start a machine whose bind source is missing.
    """
    directory = declare(device, 'alice', initial_state={'AdGuardHome.yaml': 'listen\n', 'nested/other.yaml': 'deep\n'})
    _ = declare(device, 'bob')

    status, _ = converge(device)

    assert status == 0
    assert (directory / nspawn.STATE / 'AdGuardHome.yaml').read_text(encoding='utf-8') == 'listen\n'
    assert (directory / nspawn.STATE / 'nested' / 'other.yaml').read_text(encoding='utf-8') == 'deep\n'
    assert (device.machines / 'bob' / nspawn.STATE).is_dir(), (
        'a machine with no initial state still gets the bind source'
    )


def test_a_machine_that_has_run_keeps_its_own_state_and_is_not_bounced_for_its_initial_state(device: _Device) -> None:
    """The software behind it rewrites those files the moment it accepts a change.

    Emptiness of the state directory is the test rather than the absence of a
    file: a resolver that took a rewrite through its API owns the file it
    rewrote. And the initial state is out of the content stamp by where it
    sits, so re-declaring it — a listen address that moved, a template that
    changed — is not a reason to restart an instance that has already made it
    its own.
    """
    directory = declare(device, 'alice', initial_state={'AdGuardHome.yaml': 'listen\n'})
    _ = converge(device)
    _ = (directory / nspawn.STATE / 'AdGuardHome.yaml').write_text('rewritten by the instance\n', encoding='utf-8')

    _ = (directory / nspawn.INITIAL_STATE / 'AdGuardHome.yaml').write_text('listen elsewhere\n', encoding='utf-8')
    status, commands = converge(device)

    assert status == 0
    assert started(commands) == set()
    assert (directory / nspawn.STATE / 'AdGuardHome.yaml').read_text(encoding='utf-8') == (
        'rewritten by the instance\n'
    )


def test_something_at_the_live_name_that_is_not_this_programs_link_is_refused(device: _Device) -> None:
    """A machine of that name already exists on the box, and it is not ours.

    Replacing it would take a container away from whoever put it there, so the
    converger says so and fails the run instead — and the failure reaches the
    apply, because the exit status is carried out to the hook.
    """
    _ = declare(device, 'alice')
    device.live.mkdir()
    (device.live / 'alice').mkdir()

    status, commands = converge(device)

    assert status == 1
    assert started(commands) == set()


def test_a_live_link_that_points_outside_the_machines_root_is_not_retired(device: _Device) -> None:
    """Anything under the live directory that is not ours stays where it is.

    The retirement pass is the one place this script deletes something, so what
    it may consider is bounded by where the link points rather than by what it
    is called.
    """
    device.live.mkdir()
    elsewhere = device.live.parent / 'elsewhere'
    elsewhere.mkdir()
    (device.live / 'stranger').symlink_to(elsewhere)

    status, commands = converge(device)

    assert status == 0
    assert (device.live / 'stranger').is_symlink()
    assert not [line for line in commands if line.startswith('disable')]


def test_a_machine_that_failed_to_start_fails_the_run_and_leaves_its_stamp_unwritten(device: _Device) -> None:
    """The converger is a hook as well as a boot script, and a hook reports.

    A machine that could not be started is the one thing this script learns
    that nothing else on the device would report. Its stamp stays unwritten, so
    the next run has the work to do again rather than believing it done — and
    the machines beside it are converged regardless, because one broken service
    is not a reason to leave the device half configured.
    """
    broken = declare(device, 'alice')
    _ = declare(device, 'bob')
    device.systemd.failing(nspawn.machine_unit('alice'))

    status, commands = converge(device)

    assert status == 1
    assert started(commands) == {'alice', 'bob'}
    assert not (broken / nspawn.STAMP).exists()
    assert (device.machines / 'bob' / nspawn.STAMP).exists()


@final
@dataclass(frozen=True)
class _Mirror:
    """The settings mirror rendered against two directories of a temporary tree."""

    script: Path
    machines: Path
    live: Path


@pytest.fixture
def mirror(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Mirror:
    """The production settings mirror, rendered with a tree as its two roots."""
    box = _Mirror(script=tmp_path / nspawn.NSPAWN_UNITS_SCRIPT, machines=tmp_path / 'machines', live=tmp_path / 'live')
    box.machines.mkdir()
    monkeypatch.setattr(nspawn, 'MACHINES', str(box.machines))
    monkeypatch.setattr(nspawn, 'LIVE_NSPAWN_DIR', str(box.live))
    _ = box.script.write_text(nspawn.nspawn_units_script(), encoding='utf-8')
    return box


def settings_of(mirror: _Mirror, machine: str) -> Path:
    """Where the push puts a machine's settings, whatever is actually there."""
    (mirror.machines / machine).mkdir(exist_ok=True)
    return mirror.machines / machine / f'{machine}{nspawn.NSPAWN_SUFFIX}'


def installed_as(mirror: _Mirror, machine: str) -> Path:
    """Where the mirror installs them, whatever is actually there."""
    return mirror.live / f'{machine}{nspawn.NSPAWN_SUFFIX}'


def mirror_once(mirror: _Mirror, *, timeout: float = CONVERGER_TIMEOUT) -> tuple[int, str]:
    """Run the mirror once, bounded and ended the way `converge` is: hanging is the failure."""
    completed = process_sessions.run(
        ['/bin/bash', str(mirror.script)], env={'PATH': '/usr/bin:/bin'}, text=True, timeout=timeout
    )
    return completed.returncode, completed.stdout


def test_the_mirror_installs_a_settings_file_once_and_removes_it_with_its_source(mirror: _Mirror) -> None:
    """A true mirror, both ways: what the cases after this one are measured against."""
    _ = settings_of(mirror, 'alice').write_text('one\n', encoding='utf-8')

    status, log = mirror_once(mirror)
    assert (status, installed_as(mirror, 'alice').read_text(encoding='utf-8')) == (0, 'one\n')

    status, log = mirror_once(mirror)
    assert (status, log) == (0, ''), 'an installed copy that matches its source is left alone'

    settings_of(mirror, 'alice').unlink()
    status, log = mirror_once(mirror)
    assert status == 0
    assert not installed_as(mirror, 'alice').exists(), 'a retired machine is retired on a recovery boot too'


def test_a_settings_path_that_is_not_a_regular_file_is_neither_read_nor_a_machine(mirror: _Mirror) -> None:
    """The mirror runs at boot, unattended, so it may not open anything that waits.

    A named pipe where the settings should be is a machine the push has not
    finished with or never wrote; `cmp` on it would block until a writer that
    is not coming arrived, and take the rest of the boot chain with it. The
    kind is the test, and it is the same test `40-machines.sh` starts a machine
    by — so a copy installed while the file was real goes as stale, and the
    two convergers agree that there is no machine here.
    """
    _ = settings_of(mirror, 'alice').write_text('one\n', encoding='utf-8')
    _ = settings_of(mirror, 'bob').write_text('two\n', encoding='utf-8')
    _ = mirror_once(mirror)

    settings_of(mirror, 'alice').unlink()
    os.mkfifo(settings_of(mirror, 'alice'))

    status, _ = mirror_once(mirror)

    assert status == 0
    assert not installed_as(mirror, 'alice').exists()
    assert installed_as(mirror, 'bob').read_text(encoding='utf-8') == 'two\n', 'its siblings are still mirrored'


def test_debris_at_the_live_name_is_taken_away_and_the_settings_installed_over_it(mirror: _Mirror) -> None:
    """The live name is the mirror's own, so what wears it is not read around.

    `cmp` opens both of its arguments, so a named pipe on the live side wedges
    exactly as one on the source side does; and `cp` would write through a link
    to wherever it pointed. Either is removed first, and the link's target is
    left alone. Debris with no source goes the same way: a dangling link, which
    `-e` cannot see, and a directory, which a plain `rm` refuses.
    """
    _ = settings_of(mirror, 'alice').write_text('one\n', encoding='utf-8')
    _ = settings_of(mirror, 'bob').write_text('two\n', encoding='utf-8')
    mirror.live.mkdir()
    os.mkfifo(installed_as(mirror, 'alice'))
    elsewhere = mirror.live.parent / 'elsewhere'
    _ = elsewhere.write_text('not the settings\n', encoding='utf-8')
    installed_as(mirror, 'bob').symlink_to(elsewhere)
    installed_as(mirror, 'carol').symlink_to(mirror.live.parent / 'nowhere')
    installed_as(mirror, 'dave').mkdir()

    status, _ = mirror_once(mirror)

    assert status == 0
    assert installed_as(mirror, 'alice').read_text(encoding='utf-8') == 'one\n'
    assert not installed_as(mirror, 'bob').is_symlink()
    assert installed_as(mirror, 'bob').read_text(encoding='utf-8') == 'two\n'
    assert elsewhere.read_text(encoding='utf-8') == 'not the settings\n'
    assert not installed_as(mirror, 'carol').is_symlink(), 'a dangling link with no source is taken away'
    assert not installed_as(mirror, 'dave').exists(), 'a directory with no source is taken away'


##
## A converger that does not return
##


#: The bound a planted stall is cut off at. Its reader has to have started by
#: then for the case to hold anything, which takes a shell a fork and an exec,
#: so it is far above that; and far below `CONVERGER_TIMEOUT`, which the case
#: would otherwise wait out. A bound that fell first fails the case by name.
STALL_TIMEOUT = 5

#: A converger that reads what it should have walked past, as a regression in
#: either script would: below the shell, a reader opens a named pipe nobody
#: writes and waits for a writer. Before it does, the reader writes who it is
#: -- its pid, its start time and its POSIX session, as the kernel records
#: them -- to the report, and then becomes the reader the case names.
STALLING = """\
(
    read -r stat < /proc/$BASHPID/stat
    set -- ${{stat##*) }}
    echo "$BASHPID ${{20}} $4" > {report}
    exec {reader}
)
exit $?
"""


@pytest.fixture
def unwritten(tmp_path: Path) -> Iterator[Path]:
    """A named pipe nobody writes while the case runs, opened for writing once as it ends.

    That one open lets a reader still waiting on it -- which only a converger
    left running would be -- read end-of-file and exit by itself, so a case
    that goes red leaves nothing behind and signals nothing to get there.
    """
    path = tmp_path / 'nobody-writes-here'
    os.mkfifo(path)
    yield path
    try:
        written = os.open(path, os.O_WRONLY | os.O_NONBLOCK)
    except OSError as error:
        if error.errno == errno.ENXIO:  # nobody is waiting on it
            return
        raise
    os.close(written)


def plant_stall(script: Path, report: Path, reader: list[str]) -> None:
    """Put the stalling converger where the case's converger is."""
    _ = script.write_text(STALLING.format(report=shlex.quote(str(report)), reader=shlex.join(reader)), encoding='utf-8')


def left_running(report: Path) -> list[str]:
    """What is still running of the planted stall: its reader, and anything else in its POSIX session.

    The reader's own report says which process and which POSIX session to look
    for, so the answer does not rest on what the helper that ended them says
    it killed. A zombie is dead, and is not counted.
    """
    assert report.exists(), 'the bound fell before the planted reader started, so the case holds nothing'
    pid, starttime, session = report.read_text(encoding='utf-8').split()
    assert int(session) != os.getsid(0), "the converger ran in this process's own POSIX session"
    running: list[str] = []
    for member in psutil.pids():
        try:
            if os.getsid(member) != int(session):
                continue
            process = psutil.Process(member)
            if process.status() != psutil.STATUS_ZOMBIE:
                running.append(f'{member} {" ".join(process.cmdline())}')
        except (ProcessLookupError, psutil.NoSuchProcess):
            continue
    try:
        reader_starttime = Path(f'/proc/{pid}/stat').read_text(encoding='utf-8').rsplit(')', 1)[1].split()[19]
    except FileNotFoundError:
        reader_starttime = None
    if reader_starttime == starttime and not any(line.startswith(f'{pid} ') for line in running):
        running.append(f'{pid}, the reader, outside its POSIX session')
    return running


def test_a_machine_converger_that_does_not_return_fails_naming_bash_and_leaves_no_reader(
    device: _Device, unwritten: Path, tmp_path: Path
) -> None:
    """A stalled converger fails at its bound naming the script, and the `cat` below it goes with it.

    Killing the shell alone would leave the `cat` waiting on the pipe after
    the case, and after `tmp_path` is gone nothing could ever write to it.
    """
    report = tmp_path / 'reader'
    plant_stall(device.script, report, ['cat', str(unwritten)])

    with pytest.raises(subprocess.TimeoutExpired) as expired:
        _ = converge(device, timeout=STALL_TIMEOUT)

    assert expired.value.cmd == ['/bin/bash', str(device.script)]
    assert left_running(report) == []


def test_a_settings_mirror_that_does_not_return_fails_naming_bash_and_leaves_no_reader(
    mirror: _Mirror, unwritten: Path, tmp_path: Path
) -> None:
    """The mirror's reader is `cmp`, and it goes the same way."""
    report = tmp_path / 'reader'
    plant_stall(mirror.script, report, ['cmp', '-s', str(unwritten), '/dev/null'])

    with pytest.raises(subprocess.TimeoutExpired) as expired:
        _ = mirror_once(mirror, timeout=STALL_TIMEOUT)

    assert expired.value.cmd == ['/bin/bash', str(mirror.script)]
    assert left_running(report) == []


##
## The rollback
##


@pytest.fixture
def rollback(device: _Device, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The production rollback, rendered with the device tree as its machines root."""
    monkeypatch.setattr(nspawn, 'MACHINES', str(device.machines))
    program = tmp_path / nspawn.ROLLBACK_PROGRAM
    _ = program.write_text(nspawn.rollback_program(), encoding='utf-8')
    return program


def roll_back(device: _Device, program: Path, machine: str, *, tools: Path | None = None) -> tuple[int, list[str]]:
    """Run the rollback for `machine`, as the health gate or an operator does, and read back what it asked of systemd.

    `tools` is a directory searched before every other, for a case that
    stands a failing command in for the device's own.
    """
    _ = device.systemd.take_calls()
    first = f'{tools}:' if tools is not None else ''
    completed = process_sessions.run(
        ['/bin/bash', str(program), machine],
        env={'PATH': f'{first}{device.systemd.tools}:/usr/bin:/bin'},
        timeout=CONVERGER_TIMEOUT,
    )
    _ = device.complaints.write_bytes(completed.stderr)
    return completed.returncode, device.systemd.take_calls()


def test_a_rollback_swaps_the_trees_and_withdraws_the_claim_about_them(device: _Device, rollback: Path) -> None:
    """The marker says which published artifact the live tree came from.

    After a swap that claim is false, and a marker left in place would make the
    next preview see a device that already holds the pin — so the rollback
    takes it away, leaving a tree of unknown provenance, which is work the next
    push does. The machine is stopped before the swap and started after it, so
    what it runs is the tree that was swapped in.
    """
    directory = declare(device, 'plain')
    live = directory / nspawn.ROOTFS
    superseded = directory / f'{nspawn.ROOTFS}{SUPERSEDED_SUFFIX}'
    superseded.mkdir()
    _ = (live / 'release').write_text('pushed\n', encoding='utf-8')
    _ = (superseded / 'release').write_text('displaced\n', encoding='utf-8')
    unit = nspawn.machine_unit('plain')
    # The machine reads its tree as it starts, so what it was started on says which tree that was.
    device.systemd.ship(unit, reads=(live / 'release',))
    device.systemd.activate(unit)

    status, commands = roll_back(device, rollback, 'plain')

    assert status == 0, device.complaints.read_text(encoding='utf-8')
    assert (live / 'release').read_text(encoding='utf-8') == 'displaced\n'
    assert (superseded / 'release').read_text(encoding='utf-8') == 'pushed\n'
    assert not Path(marker_path(str(live))).exists()
    assert commands == [f'stop {unit}', f'start {unit}']
    started_on = device.systemd.started_on(unit)
    assert started_on is not None
    assert started_on.reads == {str(live / 'release'): 'displaced\n'}


def test_a_rename_that_fails_stops_the_rollback_where_it_is(device: _Device, rollback: Path, tmp_path: Path) -> None:
    """A half-swapped machine is a machine on neither tree, so the program goes no further.

    A rollback that ran on past a failed rename would take the marker away,
    start the machine on whatever the remaining renames left, and exit 0 —
    and the operator who took the manual door would be told it worked. So the
    first rename that fails ends the run non-zero, with the machine stopped
    and the marker still claiming the tree that is there.
    """
    directory = declare(device, 'plain')
    (directory / f'{nspawn.ROOTFS}{SUPERSEDED_SUFFIX}').mkdir()
    unit = nspawn.machine_unit('plain')
    device.systemd.activate(unit)
    failing = tmp_path / 'failing'
    failing.mkdir()
    _ = (failing / 'mv').write_text('#!/bin/sh\necho "mv: refused" >&2\nexit 1\n', encoding='utf-8')
    (failing / 'mv').chmod(0o755)

    status, commands = roll_back(device, rollback, 'plain', tools=failing)

    assert status != 0
    assert commands == [f'stop {unit}']
    assert Path(marker_path(str(directory / nspawn.ROOTFS))).exists()


def test_a_rollback_with_nothing_to_roll_back_to_refuses(device: _Device, rollback: Path) -> None:
    """The push leaves the displaced tree beside the live one until the next push.

    Outside that window there is nothing to swap in, and swapping in something
    else would be worse than failing: the health gate that calls this reports
    the failure either way. The tree, its marker and the machine are left as
    they were.
    """
    directory = declare(device, 'plain')
    _ = (directory / nspawn.ROOTFS / 'release').write_text('pushed\n', encoding='utf-8')
    before = {path: path.read_bytes() if path.is_file() else None for path in directory.rglob('*')}

    status, commands = roll_back(device, rollback, 'plain')

    assert status != 0
    assert {path: path.read_bytes() if path.is_file() else None for path in directory.rglob('*')} == before
    assert commands == []


@pytest.mark.asyncio
async def test_a_machines_file_waits_for_the_convergers_that_act_on_it(
    runtime: NspawnRuntime, mechanism: DevicePersistence
) -> None:
    """A hook that runs a script the device has not been given fails its apply.

    So what a machine's files must be behind is the two convergers, the
    rollback the health gate reaches for, the directory they all work in — and
    the package script, because the two programs the device pulls and unpacks a
    root filesystem with are not on the box until it has run. And networkd's two
    files, because a started machine is a port, and a port networkd may
    configure under its defaults costs the firmware its policy routing.
    """
    urns = {str(await resource.urn.future()) for resource in runtime.convergers}

    assert urns == {
        str(await mechanism.packages.urn.future()),
        str(await runtime.skeleton.urn.future()),
        str(await runtime.nspawn_units.urn.future()),
        str(await runtime.machines.urn.future()),
        str(await runtime.rollback.urn.future()),
        str(await runtime.networkd_dropin.urn.future()),
        str(await runtime.machines_network.urn.future()),
    }


def test_the_watchdog_unit_is_installed_by_the_layer_below(monitor: Recorder) -> None:
    """It is a unit source like any other, so `20-units.sh` is what installs it.

    Which is layer one's decision and not this one's: what the runtime states
    is that the watchdog is a unit, not where a unit goes.
    """
    _ = monitor.inputs_of(f'{NAME}-unit-{nspawn.WATCHDOG_UNIT}')


def test_the_rollback_is_delivered_with_nothing_told_about_it(monitor: Recorder) -> None:
    """It converges nothing: it is a command something else takes when it must.

    An executable with a hook would run at delivery, and running a rollback
    because a rollback was installed is the opposite of what it is for.
    """
    inputs = monitor.inputs_of(f'{NAME}-bin-{nspawn.ROLLBACK_PROGRAM}')

    assert inputs.get('hook') is None


def test_the_convergers_run_themselves_once_they_land(monitor: Recorder) -> None:
    """The recovery path is the push path, for the scripts as for everything else."""
    for script in (nspawn.NSPAWN_UNITS_SCRIPT, nspawn.MACHINES_SCRIPT):
        inputs = monitor.inputs_of(f'{NAME}-on-boot-{script}')

        assert inputs['path'] in inputs['hook']


def test_no_machine_is_declared_a_unit_of_its_own(monitor: Recorder) -> None:
    """systemd's template unit is what runs a machine, and it is systemd's.

    A unit per machine would be a second place a machine says what it is, and
    the one this program wrote would be the one `machinectl` did not read.
    """
    units = [
        declaration.name
        for declaration in runtime_declarations(monitor)
        if str(declaration.inputs.get('path', '')).startswith(persistence.UNIT_SOURCE_DIR)
    ]

    assert units == [f'{NAME}-unit-{nspawn.WATCHDOG_UNIT}']
    assert nspawn.machine_unit('plain') == 'systemd-nspawn@plain.service'


def test_the_runtime_declares_no_machine_of_its_own(monitor: Recorder) -> None:
    """The framework is not a workload: it fills nothing under a machine.

    What a machine holds is the workload's, and the runtime is told nothing
    about which workloads there are — so a device running one service and a
    device running five get the same files from this component.
    """
    written = [
        str(declaration.inputs['path'])
        for declaration in runtime_declarations(monitor)
        if str(declaration.inputs.get('path', '')).startswith(f'{nspawn.MACHINES}/')
    ]

    assert written == []


def test_the_settings_converger_is_declared_before_the_machine_converger(monitor: Recorder) -> None:
    """Numeric order in the boot directory is what expresses the dependency.

    udm-boot runs the directory in name order and this layer's two scripts are
    numbered for it, so nothing else has to say which comes first.
    """
    assert nspawn.NSPAWN_UNITS_SCRIPT < nspawn.MACHINES_SCRIPT


def test_the_pieces_of_one_machine_are_all_under_its_own_directory() -> None:
    """A machine can be inspected, moved or deleted whole, which is the point.

    Everything the runtime keeps for a machine derives from one directory, so
    there is no second place a piece of it could be left behind.
    """
    directory = PurePosixPath(nspawn.machine_path('plain'))
    pieces = (
        nspawn.rootfs_path('plain'),
        nspawn.state_path('plain'),
        nspawn.stamp_path('plain'),
        marker_path(nspawn.rootfs_path('plain')),
    )

    assert [PurePosixPath(piece).parent for piece in pieces] == [directory] * len(pieces)
    initial_state = PurePosixPath(nspawn.initial_state_path('plain', 'nested/AdGuardHome.yaml'))
    assert directory in initial_state.parents
    # Apart from the state it seeds, which a machine that has run owns.
    assert PurePosixPath(nspawn.state_path('plain')) not in initial_state.parents
    # Of the pieces' names only the settings file's is a contract: what the
    # mirror installs is read by systemd-nspawn as `<machine>.nspawn`.
    assert nspawn.nspawn_path('plain') == f'{directory}/plain.nspawn'


##
## networkd, told before the first port exists
##


#: The roots of the device the boot chain writes under, which a run here moves
#: under a temporary tree: the persistent root, systemd's configuration, and
#: the directory machines are linked into.
DEVICE_ROOTS = ('/data', '/etc/systemd', nspawn.LIVE_MACHINES_DIR)


def _relocated(text: str, tree: Path) -> str:
    """`text` with every path under one of `DEVICE_ROOTS` moved under `tree`."""
    roots = '|'.join(re.escape(root) for root in DEVICE_ROOTS)
    return re.sub(rf'(?<![\w.~/-])({roots})(?![\w.-])', lambda match: f'{tree}{match[1]}', text)


def _materialize(monitor: Recorder, tree: Path) -> None:
    """Put on a tree what the mechanism and the runtime declare, as a device holds it after the apply that wrote it.

    Every directory and file of the two components, at its path moved under
    `tree` and with every path in its content moved the same way, so the
    scripts act on the tree and on nothing outside it. The package script is
    the one stand-in: it needs an apt and a dpkg, and its own suite runs it
    (`test_device_persistence`).
    """
    ours = (f'{MECHANISM}-', f'{NAME}-')
    for declaration in monitor.of_type(DEVICE_DIRECTORY):
        if declaration.name.startswith(ours):
            Path(_relocated(declaration.inputs['path'], tree)).mkdir(parents=True, exist_ok=True)
    for declaration in monitor.of_type(DEVICE_FILE):
        if not declaration.name.startswith(ours):
            continue
        path = Path(_relocated(declaration.inputs['path'], tree))
        content = _relocated(declaration.inputs['content'], tree)
        if path.name == persistence.PACKAGES_SCRIPT:
            content = '#!/bin/sh\nexit 0\n'
        assert not re.search(r'(?<![\w.~/-])/data(?![\w.-])', content), f'{path} still names the device'
        path.parent.mkdir(parents=True, exist_ok=True)
        _ = path.write_text(content, encoding='utf-8')
        path.chmod(int(declaration.inputs['mode'], 8))


def _boot_chain(tree: Path) -> list[str]:
    """The boot chain as `udm-boot.service` runs it: its own `ExecStart`, over the tree's `on_boot.d`."""
    (exec_start,) = re.findall(r'^ExecStart=(.*)$', persistence.udm_boot_unit(), re.MULTILINE)
    return shlex.split(_relocated(exec_start.replace('%n', persistence.UDM_BOOT_UNIT), tree))


def _effective(reads: dict[str, str], directory: Path) -> dict[str, str]:
    """The `[Network]` assignments of every drop-in read from `directory`, in name order, the last one winning."""
    settings: dict[str, str] = {}
    for path in sorted(path for path in reads if Path(path).parent == directory):
        section = ''
        for line in reads[path].splitlines():
            line = line.strip()
            if line.startswith('['):
                section = line.strip('[]')
            elif section == 'Network' and '=' in line and not line.startswith(('#', ';')):
                option, _, value = line.partition('=')
                settings[option.strip()] = value.strip()
    return settings


def _unmanaged(reads: dict[str, str], directory: Path, port: str) -> bool:
    """Whether a `.network` read from `directory` matches `port` by name and marks it unmanaged."""
    for path, content in reads.items():
        if Path(path).parent != directory or not path.endswith('.network'):
            continue
        names = re.findall(r'^Name=(.*)$', content, re.MULTILINE)
        if any(fnmatch.fnmatchcase(port, glob) for name in names for glob in name.split()):
            return re.search(r'^Unmanaged=yes$', content, re.MULTILINE) is not None
    return False


def test_networkd_is_restarted_onto_its_configuration_before_the_first_machine_starts(
    monitor: Recorder, tmp_path: Path
) -> None:
    """A device whose `/etc` was wiped boots with networkd under its defaults, and the chain constrains it first.

    The firmware enables networkd, and networkd under its defaults removes the
    firmware's policy rules from any link it configures; a machine started is
    such a link, its host-side port. So what is read back after the whole
    chain has run, from `udm-boot.service`'s own `ExecStart`, is what
    networkd's last start read, and where that start falls among the
    machines': foreign management off, the machine's port held unmanaged, and
    both before any machine came up. A networkd still on its defaults, or
    restarted only after a machine started, is the outage this guards against.
    """
    tree = tmp_path / 'device'
    _materialize(monitor, tree)
    # What the firmware ships, which a wiped /etc keeps: the unit directory and
    # networkd's own, and the units this program starts without writing.
    for directory in ('etc/systemd/system', 'etc/systemd/network'):
        (tree / directory).mkdir(parents=True, exist_ok=True)
    live = tuple(Path(_relocated(directory.live, tree)) for directory in persistence.NETWORKD_DIRECTORIES)
    systemd = FakeSystemd(tmp_path / 'systemd', unit_path=(tree / 'etc/systemd/system',))
    systemd.ship('machines.target')
    systemd.ship(f'{nspawn.UNIT_TEMPLATE}.service', '[Install]\nWantedBy=machines.target\n')
    systemd.ship(persistence.NETWORKD_UNIT, reads=live)
    systemd.activate(persistence.NETWORKD_UNIT)
    # One machine on the device, as a push leaves one.
    machine = Path(_relocated(nspawn.machine_path(MACHINE), tree))
    machine.mkdir(parents=True)
    _ = (machine / f'{MACHINE}{nspawn.NSPAWN_SUFFIX}').write_text('[Network]\nBridge=br5\n', encoding='utf-8')
    (machine / nspawn.ROOTFS).mkdir()
    _ = (machine / f'{nspawn.ROOTFS}{nspawn.MARKER_SUFFIX}').write_text('sha256:one\n', encoding='utf-8')
    _ = systemd.take_calls()

    completed = process_sessions.run(
        _boot_chain(tree), env={'PATH': f'{systemd.tools}:/usr/bin:/bin'}, check=False, timeout=CONVERGER_TIMEOUT
    )
    calls = [call.split() for call in systemd.take_calls()]

    assert completed.returncode == 0, completed.stderr
    starts = [
        (position, words[-1])
        for position, words in enumerate(calls)
        if next(word for word in words if not word.startswith('-')) in {'start', 'restart', 'try-restart'}
    ]
    networkd = [position for position, unit in starts if unit == persistence.NETWORKD_UNIT]
    machines = [position for position, unit in starts if unit.startswith(nspawn.UNIT_TEMPLATE)]
    assert machines, calls
    assert networkd and networkd[-1] < machines[0], calls
    started_on = systemd.started_on(persistence.NETWORKD_UNIT)
    assert started_on is not None
    conf, network = (
        Path(_relocated(it.live, tree)) for it in (persistence.NETWORKD_CONF, persistence.NETWORKD_NETWORK)
    )
    assert _effective(started_on.reads, conf) == dict.fromkeys(nspawn.FOREIGN_MANAGEMENT, 'no')
    # The host-side port systemd-nspawn creates for a machine on a bridge.
    assert _unmanaged(started_on.reads, network, f'vb-{MACHINE}')


##
## The bridge watchdog, and the machine a port belongs to
##


#: The line that ends the stand-in `ip monitor link`.
MONITOR_ENDS = 'the monitor ends'

#: `ip` over a directory holding one file per link, `<index> <peer> <master>`
#: with `-` for a field the link lacks, printing what iproute2 prints in the
#: forms a watchdog asks for. `ip monitor link` prints the events raised on the
#: named pipe `events`, which the case holds open, so an event raised before the
#: monitor started waits there for it, and ends at the line `MONITOR_ENDS`. A
#: `set` says what it attached once it is done, which the real one does not:
#: that line is how a case hears of it.
FAKE_IP = """\
#!/bin/sh
cd {root} || exit 1
one() {{
    [ -e "links/$1" ] || {{ echo "Device \\"$1\\" does not exist." >&2; return 1; }}
    read -r index peer master <"links/$1"
    [ "$peer" = - ] && peer= || peer=@$peer
    [ "$master" = - ] && master= || master="master $master "
    printf '%s: %s%s: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc noqueue %sstate UP' "$index" "$1" "$peer" "$master"
    printf ' mode DEFAULT group default qlen 1000%s    link/ether 02:00:00:00:00:%s brd ff:ff:ff:ff:ff:ff\\n' "$sep" "$index"
}}
sep='
'
while :; do
    case $1 in
    -o) sep='\\'; shift ;;
    -d) shift ;;
    *) break ;;
    esac
done
case "$*" in
'link show') for link in links/*; do one "${{link#links/}}"; done ;;
'link show '*) one "$3" ;;
'link set dev '*' master '*)
    read -r index peer _ <"links/$4"
    echo "$index $peer $6" >staged && mv staged "links/$4"
    one "$4" >events
    echo "attached $4 to $6" ;;
'monitor link') exec sed -u '/^{end}$/Q' events ;;
*) echo "stand-in ip: not modeled: $*" >&2; exit 1 ;;
esac
"""

#: `machinectl` over a file per registered machine holding its leader, which
#: writes the machine it is asked for to the named pipe `asked`. A named
#: pipe in a file's place is a question that is never answered, here and in
#: `FAKE_NSENTER`.
FAKE_MACHINECTL = """\
#!/bin/sh
[ "$1 $2" = 'show --property=Leader' ] && [ "$3" = --value ] || {{ echo "stand-in machinectl: not modeled: $*" >&2; exit 1; }}
echo "$4" >"{root}/asked"
[ -e "{root}/leaders/$4" ] || {{ echo "Could not get path to machine: No machine '$4' known" >&2; exit 1; }}
exec cat "{root}/leaders/$4"
"""

#: `nsenter` into a leader's network namespace, which is asked for its `host0` alone.
FAKE_NSENTER = """\
#!/bin/sh
[ "$1 $3 $4 $5" = '--target --net -- ip' ] && [ "$6 $7 $8 $9" = '-o link show host0' ] ||
    {{ echo "stand-in nsenter: not modeled: $*" >&2; exit 1; }}
exec cat "{root}/host0/$2"
"""

#: `timeout` with the time already passed: a question that is never answered is
#: cut off at once, with the status the real one gives, and any other is run.
FAKE_TIMEOUT = """\
#!/bin/sh
shift
case $1 in
machinectl) asked=leaders/$5 ;;
nsenter) asked=host0/$3 ;;
*) echo "stand-in timeout: not modeled: $*" >&2; exit 1 ;;
esac
[ ! -p "{root}/$asked" ] || exit 124
exec "$@"
"""

#: The watchdog's wait before it looks again, by its key, and what a case that
#: needs the next look sets it to: no time to speak of, and not the zero that
#: `read` takes as a question of its own.
_RETRY_SECONDS = re.compile(r'^(?P<key>RETRY_SECONDS=).*$', re.MULTILINE)
RETRY = '0.01'


def looking_often(worker: str) -> str:
    """The watchdog's script with `RETRY_SECONDS` at `RETRY`, and every other byte as shipped.

    A script that does not set it exactly once fails the case by the key's
    name: the case would wait a time it did not choose.
    """
    changed, found = _RETRY_SECONDS.subn(rf'\g<key>{RETRY}', worker)
    assert found == 1, f'the watchdog sets `RETRY_SECONDS` {found} times, where one is replaced'
    return changed


#: How the stand-in `ip` begins the line that says what it attached.
ATTACHED = 'attached '


def _attachment(line: str) -> bool:
    return line.startswith(ATTACHED)


@final
@dataclass(frozen=True)
class _Watchdog:
    """The watchdog running, by what it says.

    Every read waits for the next line rather than for a time, and the case's
    bound is the hang guard. Each line is printed as it is read, so a case that
    failed shows how far the watchdog got.
    """

    journal: IO[str]

    def until(self, reached: Callable[[str], bool]) -> list[str]:
        """The lines it says from here to the first that `reached` holds for, that one included."""
        said: list[str] = []
        while not said or not reached(said[-1]):
            line = self.journal.readline()
            assert line, 'the watchdog ended'
            print(line, end='')
            said.append(line.rstrip('\n'))
        return said

    def attaches(self) -> str:
        """The next attachment it makes, as `<port> to <bridge>`."""
        return self.until(_attachment)[-1].removeprefix(ATTACHED)

    def rest(self) -> str:
        """What it says from here until it ends by itself."""
        return self.journal.read()


@final
@dataclass(frozen=True)
class _Bridges:
    """A device whose links and machines a case sets, and the watchdog's script to run on it.

    A stand-in `ip` rather than a real network namespace: the script needs bash
    and iproute2 side by side, and no image the suite pulls holds both.
    """

    root: Path

    def link(self, name: str, index: int, *, peer: str = '-') -> None:
        """Put a link with no master on the device, raising no event: one that was there before the watchdog."""
        staged = self.root / 'case'
        _ = staged.write_text(f'{index} {peer} -\n', encoding='utf-8')
        _ = staged.rename(self.root / 'links' / name)

    def port(self, name: str, index: int) -> None:
        """Put the host end of a machine's pair on the device, attached to nothing."""
        self.link(name, index, peer='if2')

    def detach(self, name: str, index: int) -> None:
        """Take the port's master away, and raise the kernel's event for it."""
        self.port(name, index)
        shown = process_sessions.run(
            [str(self.root / 'tools' / 'ip'), 'link', 'show', name], timeout=CONVERGER_TIMEOUT, text=True, check=True
        )
        _ = (self.root / 'events').write_text(shown.stdout, encoding='utf-8')

    def settings(self, machine: str, bridge: str) -> None:
        directory = Path(_relocated(nspawn.LIVE_NSPAWN_DIR, self.root))
        directory.mkdir(parents=True, exist_ok=True)
        _ = (directory / f'{machine}{nspawn.NSPAWN_SUFFIX}').write_text(
            f'[Exec]\nBoot=on\n\n[Network]\nBridge={bridge}\n', encoding='utf-8'
        )

    def register(self, machine: str, *, port: int) -> None:
        """Make `machine` one machined knows, whose own end of its pair names the link index `port`.

        nspawn does this after it created the port, and no link changes with it.
        """
        leader = 4000 + port
        _ = (self.root / 'host0' / str(leader)).write_text(
            f'2: host0@if{port}: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc noqueue state UP mode DEFAULT group '
            'default qlen 1000\\    link/ether 02:00:00:00:02:00 brd ff:ff:ff:ff:ff:ff link-netnsid 0\n',
            encoding='utf-8',
        )
        _ = (self.root / 'leaders' / machine).write_text(f'{leader}\n', encoding='utf-8')

    def end_monitor(self) -> None:
        """End `ip monitor` once it has printed every event raised so far."""
        _ = (self.root / 'events').write_text(f'{MONITOR_ENDS}\n', encoding='utf-8')

    def asked(self, times: int) -> None:
        """Return once `machinectl` has been asked `times` times since the case began, or since the last such wait."""
        with (self.root / 'asked').open('rb', buffering=0) as asked:
            for _ in range(times):
                _ = asked.readline()

    def hang(self, answer: str) -> None:
        """Leave the question whose answer is the file `answer` unanswered for good."""
        (self.root / answer).unlink()
        os.mkfifo(self.root / answer)

    @contextmanager
    def watched(self, *, often: bool = False) -> Generator[_Watchdog]:
        """The watchdog running over the device, as its unit starts it, or `often`: at a wait no case waits out."""
        worker = nspawn.watchdog_worker()
        script = self.root / nspawn.WATCHDOG_WORKER
        _ = script.write_text(_relocated(looking_often(worker) if often else worker, self.root), encoding='utf-8')
        with process_sessions.started(
            ['/bin/bash', str(script)],
            env={'PATH': f'{self.root / "tools"}:/usr/bin:/bin'},
            stdout=process_sessions.PIPE,
            stderr=process_sessions.STDOUT,
            text=True,
        ) as command:
            assert command.stdout is not None
            yield _Watchdog(command.stdout)


@pytest.fixture
def bridges(tmp_path: Path) -> Iterator[_Bridges]:
    """A device with the two bridges a case's machines name, and no machine on it yet."""
    device = _Bridges(tmp_path)
    for directory in ('links', 'leaders', 'host0', 'tools'):
        (tmp_path / directory).mkdir()
    tools = {'ip': FAKE_IP, 'machinectl': FAKE_MACHINECTL, 'nsenter': FAKE_NSENTER, 'timeout': FAKE_TIMEOUT}
    for tool, body in tools.items():
        path = tmp_path / 'tools' / tool
        _ = path.write_text(body.format(root=tmp_path, end=MONITOR_ENDS), encoding='utf-8')
        path.chmod(0o755)
    device.link('br5', 2)
    device.link('br9', 3)
    # Each open for the whole case, both ways, so that no writer waits for a
    # reader and no reader meets the end of what is written.
    held: list[int] = []
    try:
        for pipe in ('events', 'asked'):
            os.mkfifo(tmp_path / pipe)
            held.append(os.open(tmp_path / pipe, os.O_RDWR))
        yield device
    finally:
        for descriptor in held:
            os.close(descriptor)


#: The longest name of a machine whose `vb-` name is an interface name whole.
WHOLE_MACHINE = 'resolver-abe'

#: Two machines whose `vb-` names are one character longer than an interface
#: name may be, and what nspawn makes of them: the front the two share, and four
#: characters of a hash (systemd.net-naming-scheme(7), `v245`).
LONG_MACHINE = 'resolver-lima'
SHORTENED_PORT = 'vb-resolver7_Qx'
OTHER_LONG_MACHINE = 'resolver-alfa'
OTHER_SHORTENED_PORT = 'vb-resolverKd2-'


def test_a_port_is_held_to_the_bridge_its_machine_names_whatever_the_port_is_called(bridges: _Bridges) -> None:
    """A shortened name does not give its machine back, so the bridge is read from the machine that holds the other end.

    Both when the watchdog finds the port detached at its start and when the
    port loses its master under it, and once each time: the event its own
    attachment raises finds nothing to do.
    """
    bridges.settings(MACHINE, 'br5')
    bridges.settings(LONG_MACHINE, 'br9')
    bridges.port(f'vb-{MACHINE}', 10)
    bridges.port(SHORTENED_PORT, 11)
    bridges.register(MACHINE, port=10)
    bridges.register(LONG_MACHINE, port=11)

    with bridges.watched() as watchdog:
        assert watchdog.attaches() == f'vb-{MACHINE} to br5'
        assert watchdog.attaches() == f'{SHORTENED_PORT} to br9'

        bridges.detach(SHORTENED_PORT, 11)
        assert watchdog.attaches() == f'{SHORTENED_PORT} to br9'
        bridges.detach(f'vb-{MACHINE}', 10)
        assert watchdog.attaches() == f'vb-{MACHINE} to br5'


def test_a_port_whose_name_is_whole_is_attached_though_machined_knows_no_machine(bridges: _Bridges) -> None:
    """The name is the machine's own, so there is nothing to ask, and nothing that does not answer keeps the port off."""
    bridges.settings(WHOLE_MACHINE, 'br9')
    bridges.port(f'vb-{WHOLE_MACHINE}', 10)

    with bridges.watched() as watchdog:
        assert watchdog.attaches() == f'vb-{WHOLE_MACHINE} to br9'

        bridges.detach(f'vb-{WHOLE_MACHINE}', 10)
        assert watchdog.attaches() == f'vb-{WHOLE_MACHINE} to br9'


def test_a_port_whose_machine_is_not_registered_yet_waits_for_it_and_is_given_no_bridge(bridges: _Bridges) -> None:
    """nspawn creates the port before machined knows the machine, and no link event follows the registration.

    So the port is left as it is while no machine is found for it, and the
    watchdog looks again by itself until there is one. It says so once and not
    at every look, since a port no settings file accounts for is looked at for
    as long as it exists.
    """
    bridges.settings(LONG_MACHINE, 'br9')
    bridges.port(SHORTENED_PORT, 11)

    with bridges.watched(often=True) as watchdog:
        waiting = watchdog.until(lambda line: SHORTENED_PORT in line)[-1]
        # Each look asks for the one machine once, so at the third question the
        # second look has said all it says.
        bridges.asked(3)

        bridges.register(LONG_MACHINE, port=11)
        # Up to the first attachment there is, so none was made before the machine was known.
        said = watchdog.until(_attachment)
        assert said[-1] == f'{ATTACHED}{SHORTENED_PORT} to br9'
        assert waiting not in said


@pytest.mark.parametrize('unanswered', [f'leaders/{OTHER_LONG_MACHINE}', 'host0/4010'], ids=['machinectl', 'nsenter'])
def test_a_machine_that_does_not_answer_holds_no_other_machines_port_back(bridges: _Bridges, unanswered: str) -> None:
    """The loop waits on each question it asks, so each is bounded, and a machine that is not heard is one not found."""
    bridges.settings(OTHER_LONG_MACHINE, 'br5')
    bridges.settings(LONG_MACHINE, 'br9')
    bridges.port(OTHER_SHORTENED_PORT, 10)
    bridges.port(SHORTENED_PORT, 11)
    bridges.register(OTHER_LONG_MACHINE, port=10)
    bridges.register(LONG_MACHINE, port=11)
    bridges.hang(unanswered)

    # The settings files are read in name order, so the silent machine is asked first.
    assert OTHER_LONG_MACHINE < LONG_MACHINE
    with bridges.watched() as watchdog:
        assert watchdog.attaches() == f'{SHORTENED_PORT} to br9'


def test_the_watchdog_ends_when_its_monitor_does(bridges: _Bridges) -> None:
    """With no monitor there is no event to wake on, and its unit restarts only what has ended.

    A watchdog that took the monitor's end for its own timer would look again
    without pause instead, with the unit active and nothing to show for it.
    """
    bridges.settings(LONG_MACHINE, 'br9')
    bridges.port(SHORTENED_PORT, 11)
    bridges.register(LONG_MACHINE, port=11)

    with bridges.watched() as watchdog:
        assert watchdog.attaches() == f'{SHORTENED_PORT} to br9'

        bridges.end_monitor()
        assert watchdog.rest() == ''
