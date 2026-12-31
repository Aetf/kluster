"""The device-files provider: convergence against a device that is not there.

Every test below runs the provider's real code against a fake device. What is
doubled is the wire -- the SSH session -- and nothing above it: the shell
one-liners, the quoting, the key parsing and the diff logic are the shipped
ones. The device pulls its own images, so a suite that has replaced the session
has replaced everything that leaves the runner, and no test opens a socket.

**A provider under test is configured first**, because a provider in production
is: the plugin deserializes it out of a resource's `__provider` property and
calls `configure` before handing it any operation (framework/pulumi.md §5.3
E2). `configured` below does that with a `ConfigureRequest` built the way the
plugin builds one -- the same class, the same project namespace -- so what the
tests exercise is the real ordering rather than an attribute set by hand.
"""

from __future__ import annotations

import asyncio
import itertools
import os
import re
import shlex
from collections.abc import AsyncGenerator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, final

import asyncssh
import process_sessions
import pulumi.dynamic as dynamic
import pytest
import pytest_asyncio
from asyncssh.known_hosts import match_known_hosts
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from device_places import DEVICE_ARTIFACT, DEVICE_DIRECTORY, DEVICE_FILE
from mock_monitor import Recorder, declaring, run_with
from pulumi.runtime import rpc
from serialized_provider import serialized

from kluster.lib.secret import marked
from kluster.providers.configured import FINGERPRINT_LENGTH, PROVIDER_VERSION, SESSION
from kluster.providers.device_files import paths, provider, ssh


def private_key() -> str:
    """A fresh client credential, in the OpenSSH form the stack configuration holds."""
    key = Ed25519PrivateKey.generate()
    return key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.OpenSSH,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode()


def public_key(private: str) -> str:
    """The matching public half, in the `ssh-ed25519 <blob>` form the pin takes."""
    key = serialization.load_ssh_private_key(private.encode(), password=None)
    return (
        key.public_key()
        .public_bytes(
            encoding=serialization.Encoding.OpenSSH,
            format=serialization.PublicFormat.OpenSSH,
        )
        .decode()
    )


# Real key material, generated once. The provider tests never parse it, but the
# transport tests do, and one pair for both keeps the two sets comparable. It is
# generated rather than checked in: a repository is no place for a private key,
# even a throwaway one.
PRIVATE_KEY = private_key()
HOST_KEY = public_key(private_key())

HOST = '10.144.1.1'
CONFIG_PATH = '/data/frr/frr.conf'
CONFIG = 'router bgp 65000\n'
HOOK = "vtysh -c 'configure terminal'"

DIRECTORY_PATH = '/data/custom/machines'
DIRECTORY_HOOK = 'systemctl daemon-reload'
#: What the fake's `stat` finds where a directory is. The fake keeps files, and a
#: directory is an entry whose contents nothing reads.
DIRECTORY_ENTRY = b'a directory, as far as `stat` is concerned'

ROOTFS_REPOSITORY = 'registry.invalid/installation/adguard'
#: Deliberately unlike everything else here, so that a test asserting the pull
#: does not name the tag can tell the difference.
ROOTFS_TAG = 'v7.2.1'
#: The manifest digest that is the pin, and the only thing a pull is performed
#: by. Nothing on the runner ever hashes anything to compare against it: the
#: verification belongs to the device's own `skopeo`.
ROOTFS_DIGEST = f'sha256:{"e" * 64}'
ROOTFS_REFERENCE = f'{ROOTFS_REPOSITORY}@{ROOTFS_DIGEST}'
ROOTFS_TREE = '/data/services/roots/adguard'
#: What the device's `stat` sees where a tree is. The fake keeps files, and a
#: directory is a file whose contents nothing reads.
TREE_ENTRY = b'a directory, as far as `stat` is concerned'
#: The command fragments a test refuses to make one step of a push fail.
SKOPEO = 'skopeo copy'
UMOCI = 'umoci raw unpack'
HOOK_COMMAND = 'systemctl restart adguard'


#: The file numbers the double hands out, one per entry it makes, as a rename
#: puts a new file at a path on every write.
FILE_NUMBERS = itertools.count(1)


def minted() -> str:
    """A new identity, in the form `ssh.IDENTITY_FORMAT` prints one."""
    return f'{next(FILE_NUMBERS)} 1700000000'


@final
@dataclass
class Entry:
    """A file as the device holds it.

    `kind` is what `stat` would call it, because a path holding the wrong kind
    of thing is one of the answers the providers act on. `resolves` is what a
    link at this path points at -- the kind the shell tests that follow a link
    would find, or `None` for one pointing at nothing -- and it is read for no
    other kind. `identity` is the entry's own and every entry's another, which
    is what a staged write's rename gives a path; it is left out of equality,
    so an expected entry is written without one.
    """

    data: bytes
    mode: str = '0644'
    owner: str = 'root'
    group: str = 'root'
    kind: str = ssh.REGULAR_FILE
    resolves: str | None = ssh.REGULAR_FILE
    identity: str = field(default_factory=minted, compare=False)


@final
@dataclass
class Device:
    """A device with files on it, and a memory of what it was asked to do.

    `log` is the whole point: several of the design's guarantees are about
    *order* -- a hook that runs after the tree is in place and after the marker
    that announces it -- and an unordered set of assertions cannot see them.
    """

    files: dict[str, Entry] = field(default_factory=dict[str, Entry])
    log: list[str] = field(default_factory=list[str])
    sessions: int = 0
    devices: list[ssh.Device] = field(default_factory=list[ssh.Device])
    hook_status: int = 0
    #: Commands whose text contains one of these exit non-zero. A sequence's
    #: guarantees are about which step failed, so a test has to be able to
    #: refuse one of them and let the rest through.
    refuse: tuple[str, ...] = ()
    #: The same, where the status itself is what the provider reads: the
    #: fragment that identifies the command, and what it exits with.
    statuses: dict[str, int] = field(default_factory=dict[str, int])
    #: Commands whose text contains one of these never answer at all: the
    #: session drops, or the command overruns the timeout it was given. That
    #: failure reaches the provider as an exception rather than as an exit
    #: status, which is a different path through the same code.
    interrupt: tuple[str, ...] = ()

    @property
    def commands(self) -> list[str]:
        return [line.removeprefix('run ') for line in self.log if line.startswith('run ')]

    def open(self, device: ssh.Device) -> Any:
        self.devices.append(device)
        self.sessions += 1

        @asynccontextmanager
        async def session() -> AsyncGenerator[ssh.Transport]:
            yield Transport(self)

        return session()


@final
class Transport:
    """`ssh.Transport` against a dictionary."""

    def __init__(self, device: Device) -> None:
        self.device: Device = device

    async def read(self, path: str) -> bytes | None:
        # `if [ ! -f path ]; then exit ABSENT; fi; cat path`: the test resolves
        # a link and answers "absent" for every kind but a regular file, a
        # directory and a dangling link included.
        self.device.log.append(f'read {path}')
        entry = self.device.files.get(path)
        if entry is None or self._through(entry) not in (ssh.REGULAR_FILE, ssh.REGULAR_EMPTY_FILE):
            return None
        return entry.data

    async def stat(self, path: str) -> ssh.FileStat | None:
        # `if [ ! -e path ]; then exit ABSENT; fi; stat …`: the test resolves a
        # link, so a dangling one reads as nothing there, while `stat` itself
        # does not and reports a link that resolves as a link. The mode is
        # spelled the way `stat -c %a` spells it, with no leading zero (`644`),
        # whatever spelling it was set with: a declaration's `0644` and the
        # device's `644` are the pair a provider has to recognize as one mode.
        self.device.log.append(f'stat {path}')
        entry = self.device.files.get(path)
        if entry is None or self._through(entry) is None:
            return None
        return self._stat(entry)

    async def file(self, path: str, *, beside: str | None = None) -> ssh.HeldFile | None:
        # The kind is asked of the path itself, so a link is neither a file nor
        # a directory here, whatever it resolves to.
        self.device.log.append(f'file {path}')
        entry, directory = self.device.files.get(path), self.device.files.get(beside or '')
        if beside is not None and (directory is None or directory.kind != ssh.DIRECTORY):
            return None
        if entry is None or entry.kind not in (ssh.REGULAR_FILE, ssh.REGULAR_EMPTY_FILE):
            return None
        return ssh.HeldFile(stat=self._stat(entry), data=entry.data)

    @staticmethod
    def _stat(entry: Entry) -> ssh.FileStat:
        return ssh.FileStat(
            owner=entry.owner,
            group=entry.group,
            mode=format(int(entry.mode, 8), 'o'),
            size=len(entry.data),
            identity=entry.identity,
            kind=entry.kind,
        )

    @staticmethod
    def _through(entry: Entry) -> str | None:
        """The kind a shell test that follows a link finds at this entry."""
        return entry.resolves if entry.kind == ssh.SYMBOLIC_LINK else entry.kind

    async def write(self, path: str, data: bytes, *, mode: str, owner: str | None) -> str:
        self._refuse_a_link(path)
        self._refuse_a_wrong_kind(path, 'write')
        user, _, group = (owner or 'root:root').partition(':')
        entry = Entry(data=data, mode=mode, owner=user, group=group or 'root')
        self.device.files[path] = entry
        self.device.log.append(f'write {path}')
        return entry.identity

    async def remove(self, path: str, *, written: str | None = None) -> None:
        self._refuse_a_link(path)
        self._refuse_a_wrong_kind(path, 'remove')
        entry = self.device.files.get(path)
        if written is not None and entry is not None and entry.identity != written:
            raise ssh.RewrittenAtPath(path, written)
        _ = self.device.files.pop(path, None)
        self.device.log.append(f'remove {path}')

    def _refuse_a_link(self, path: str) -> None:
        """What the shipped transport's own scripts do, in the double's terms.

        Both verbs ask both questions before they act, so a provider case about
        a link or a wrong kind reaches the same refusal here that a session
        would raise on the device.
        """
        entry = self.device.files.get(path)
        if entry is not None and entry.kind == ssh.SYMBOLIC_LINK:
            raise RuntimeError(ssh.symlink_refusal(path))

    def _refuse_a_wrong_kind(self, path: str, verb: str) -> None:
        # `[ -e path ] && [ ! -f path ]`: both tests resolve a link, so one to
        # a file or to nothing is not this question's to refuse.
        entry = self.device.files.get(path)
        if entry is not None and self._through(entry) not in (None, ssh.REGULAR_FILE, ssh.REGULAR_EMPTY_FILE):
            raise RuntimeError(ssh.wrong_kind_refusal(path, ssh.REGULAR_FILE, verb))

    async def run(self, command: str) -> ssh.CommandResult:
        self.device.log.append(f'run {command}')
        if any(fragment in command for fragment in self.device.interrupt):
            # The builtin, which is what `asyncssh.TimeoutError` is a subclass
            # of: a command given a timeout that runs past it raises rather
            # than returning a status.
            raise TimeoutError(f'`{command}` never answered')
        if self._rewritten(command):
            return ssh.CommandResult(exit_status=ssh.ReservedStatus.REWRITTEN, stdout=b'', stderr='')
        answered = [status for fragment, status in self.device.statuses.items() if fragment in command]
        refused = any(fragment in command for fragment in self.device.refuse)
        status = answered[0] if answered else (1 if refused else self.device.hook_status)
        return ssh.CommandResult(exit_status=status, stdout=b'', stderr='refused')

    def _rewritten(self, command: str) -> bool:
        """Whether `command` asks `ssh.identity_test` about an entry holding another identity.

        The double answers the one question a script asks about a write by
        reading it back out of the command: the test renders the path, then
        the identity recorded, so a command carrying the question for a path
        but not the entry's own identity is asking about another write.
        """
        for path, entry in self.device.files.items():
            held = ssh.identity_test(path, entry.identity)
            question = held[: held.rindex(shlex.quote(entry.identity))]
            if question in command and held not in command:
                return True
        return False


@pytest.fixture
def device(monkeypatch: pytest.MonkeyPatch) -> Device:
    """A device the provider reaches instead of a real one."""
    fake = Device()
    monkeypatch.setattr(provider, 'open_transport', fake.open)
    return fake


#: The project the configuration keys below are namespaced by, and the one this
#: module's declarations are mocked under. An unqualified key is resolved
#: against the running project, which is how the plugin finds it
#: (framework/pulumi.md §5.3 E2); which project that is has no bearing on
#: anything asserted here.
PROJECT = 'kluster'


def configured[T: provider.DeviceProvider](instance: T, credential: str = PRIVATE_KEY) -> T:
    """A provider as an operation receives one: revived, then handed the config.

    The credential arrives already decrypted, which is what the plugin does with
    a secret configuration value before calling `configure`.
    """
    config = dynamic.Config({f'{PROJECT}:{provider.PRIVATE_KEY_CONFIG}': credential}, PROJECT)
    instance.configure(dynamic.ConfigureRequest(config=config))
    return instance


def file_provider(credential: str = PRIVATE_KEY) -> provider.DeviceFileProvider:
    return configured(provider.DeviceFileProvider(), credential)


def artifact_provider(credential: str = PRIVATE_KEY) -> provider.DeviceArtifactProvider:
    return configured(provider.DeviceArtifactProvider(), credential)


def directory_provider(credential: str = PRIVATE_KEY) -> provider.DeviceDirectoryProvider:
    return configured(provider.DeviceDirectoryProvider(), credential)


def checked(instance: provider.DeviceProvider, props: dict[str, Any]) -> dict[str, Any]:
    """The inputs as the engine stores and compares them: what `check` returned."""
    return instance.check({}, props).inputs


def created(instance: provider.DeviceProvider, props: dict[str, Any]) -> dict[str, Any]:
    """The output bag a create hands the engine, which state then holds."""
    outs = instance.create(props).outs
    assert outs is not None
    return outs


def file_props(**overrides: Any) -> dict[str, Any]:
    return {
        'host': HOST,
        'port': 22,
        'username': 'root',
        'host_key': HOST_KEY,
        'path': CONFIG_PATH,
        'content': CONFIG,
        'mode': '0644',
        'owner': 'root:root',
        'hook': HOOK,
    } | overrides


def artifact_props(**overrides: Any) -> dict[str, Any]:
    """An artifact as a container service declares one: a pin and a tree."""
    return {
        'host': HOST,
        'port': 22,
        'username': 'root',
        'host_key': HOST_KEY,
        'repository': ROOTFS_REPOSITORY,
        'tag': ROOTFS_TAG,
        'digest': ROOTFS_DIGEST,
        'root': ROOTFS_TREE,
        'hook': HOOK_COMMAND,
    } | overrides


def directory_props(**overrides: Any) -> dict[str, Any]:
    """A directory as a layer that fills it declares one: a path and a shape."""
    return {
        'host': HOST,
        'port': 22,
        'username': 'root',
        'host_key': HOST_KEY,
        'path': DIRECTORY_PATH,
        'mode': '0755',
        'owner': 'root:root',
        'hook': DIRECTORY_HOOK,
    } | overrides


def converged(device: Device, props: Mapping[str, Any]) -> None:
    """Put the device in the state the property bag declares."""
    user, _, group = str(props['owner']).partition(':')
    device.files[str(props['path'])] = Entry(
        data=str(props['content']).encode(),
        mode=str(props['mode']),
        owner=user,
        group=group,
    )


def made(device: Device, props: Mapping[str, Any]) -> None:
    """Put the device in the state a directory bag declares."""
    user, _, group = str(props['owner']).partition(':')
    device.files[str(props['path'])] = Entry(
        data=DIRECTORY_ENTRY,
        mode=str(props['mode']),
        owner=user,
        group=group,
        kind=ssh.DIRECTORY,
        resolves=ssh.DIRECTORY,
    )


def linked(device: Device, path: str, data: bytes = b'', resolves: str | None = ssh.REGULAR_FILE) -> None:
    """Put a symbolic link where a declaration names a path.

    `data` is what the link points at, as `read` follows one: a link to a file
    holding exactly the declared bytes is the case where every other comparison
    agrees and only the kind does not. `resolves=None` is a link pointing at
    nothing, which every test that follows one answers "absent" to.
    """
    device.files[path] = Entry(data=data, kind=ssh.SYMBOLIC_LINK, resolves=resolves)


def landed(device: Device, props: Mapping[str, Any], digest: str | None = None) -> None:
    """Put the device in the state an artifact bag declares, marker and all.

    `digest` is what the marker claims, which is the *manifest* digest of the
    image the tree was unpacked from and never a checksum of the tree itself.
    """
    root = str(props['root'])
    claimed = digest if digest is not None else str(props['digest'])
    device.files[root] = Entry(data=TREE_ENTRY, kind=ssh.DIRECTORY, resolves=ssh.DIRECTORY)
    device.files[provider.marker_path(root)] = Entry(data=f'{claimed}\n'.encode())


##
## The file resource
##


def test_a_created_file_lands_before_the_hook_that_makes_it_take_effect(device: Device) -> None:
    """Write, then notify. A hook that ran first would act on the old file."""
    props = file_props()

    _ = file_provider().create(props)

    assert device.files[CONFIG_PATH] == Entry(data=CONFIG.encode(), mode='0644', owner='root', group='root')
    assert device.log == [f'write {CONFIG_PATH}', f'run {HOOK}']


def test_a_resource_is_identified_by_its_path_on_the_device(device: Device) -> None:
    """A provider instance stands for one device, so the path is the whole name.

    Nothing about the session is in it: an identifier carrying the address would
    have to be re-derived the day the dial moves, and the ceremony that moves it
    (physical/gateway.md §2.5) is meant to be an update to these same resources.
    """
    result = file_provider().create(file_props())

    assert result.id == CONFIG_PATH


def test_a_created_file_opens_the_session_with_the_configured_credential(device: Device) -> None:
    """The address and the pin are declared; the key that answers them is not.

    It comes from `configure`, so no property bag carries it and no caller could
    have passed a different one. The key is read off the device rather than
    compared with it: a device's equality leaves the key out, so that a failed
    assertion between two of them cannot print it.
    """
    _ = file_provider().create(file_props())

    assert device.devices == [
        ssh.Device(host=HOST, username='root', private_key=PRIVATE_KEY, host_key=HOST_KEY, port=22)
    ]
    assert all(opened.private_key == PRIVATE_KEY for opened in device.devices), 'not the configured key'
    assert 'private_key' not in file_props()


def test_a_file_edited_on_the_device_is_a_change_without_anyone_asking_for_a_refresh(device: Device) -> None:
    """This is the whole reason `diff` asks the device instead of reading state."""
    props = file_props()
    converged(device, props)
    device.files[CONFIG_PATH].data = b'router bgp 65001\n'

    result = file_provider().diff('id', props, props)

    assert result.changes is True


def test_a_device_that_already_agrees_is_no_change(device: Device) -> None:
    props = file_props()
    converged(device, props)

    result = file_provider().diff('id', props, props)

    assert result.changes is False


def test_a_file_someone_deleted_on_the_device_is_a_change(device: Device) -> None:
    props = file_props()

    result = file_provider().diff('id', props, props)

    assert result.changes is True


def test_the_same_mode_written_two_ways_is_not_drift(device: Device) -> None:
    """`stat` says `644` where the declaration says `0644`; they are one mode."""
    props = file_props()
    converged(device, props)
    device.files[CONFIG_PATH].mode = '644'

    result = file_provider().diff('id', props, props)

    assert result.changes is False


def test_ownership_the_device_does_not_have_is_drift(device: Device) -> None:
    props = file_props()
    converged(device, props)
    device.files[CONFIG_PATH].group = 'staff'

    result = file_provider().diff('id', props, props)

    assert result.changes is True


def test_moving_a_file_replaces_it_and_the_new_path_exists_before_the_old_one_goes(device: Device) -> None:
    olds = file_props()
    news = file_props(path='/data/frr/frr.conf.new')

    result = file_provider().diff('id', olds, news)

    assert result.replaces == ['path']
    assert result.delete_before_replace is False
    assert device.sessions == 0


def test_a_moved_dial_address_rewrites_the_file_and_deletes_nothing(device: Device) -> None:
    """The address is where the device answers, not which device it is.

    A first bring-up dials the gateway over the LAN and every later run dials it
    over the overlay (physical/gateway.md §2.5), and both reach the same box. A
    replacement would therefore write the file at the new address and then delete
    it at the old one — the same file, on the same device — leaving the device
    without it at the end of a run that reported success. It is an ordinary declared
    change instead: the same bytes are written again, through the new address.
    """
    olds = file_props()
    news = file_props(host='gateway.invalid')

    result = file_provider().diff('id', olds, news)

    assert result.replaces == []
    assert result.changes is True
    assert device.sessions == 0

    artifact = artifact_provider().diff('id', artifact_props(), artifact_props(host='gateway.invalid'))
    assert artifact.replaces == []
    assert artifact.changes is True


def test_a_rotated_credential_is_a_change_nobody_declared(device: Device) -> None:
    """The point of the session stamp: a rotation is a diff with no program in it.

    No caller mentions the credential, so the only thing that can carry a
    rotation into a preview is a property the provider adds to the checked
    inputs itself.
    """
    olds = checked(file_provider(), file_props())
    news = checked(file_provider(private_key()), file_props())

    result = file_provider().diff('id', olds, news)

    assert result.changes is True
    assert result.replaces == []
    assert device.sessions == 0


def test_the_session_stamp_names_the_endpoint_and_fingerprints_the_key() -> None:
    """`root@10.144.1.1:22#<12 hex>` — the door, and which key opens it.

    The digest is what a preview shows on a rotation, so it is stored in the
    clear: a truncated digest of a key is not the key, and a redacted one would
    say only that something opaque changed.
    """
    session = checked(file_provider(), file_props())[SESSION]
    endpoint, _, fingerprint = session.partition('#')

    assert endpoint == f'root@{HOST}:22'
    assert len(fingerprint) == FINGERPRINT_LENGTH
    assert set(fingerprint) <= set('0123456789abcdef')
    assert PRIVATE_KEY not in session


def test_two_keys_are_two_fingerprints_and_one_key_is_always_the_same_one() -> None:
    rotated = private_key()

    first = checked(file_provider(), file_props())[SESSION]
    again = checked(file_provider(), file_props())[SESSION]
    after = checked(file_provider(rotated), file_props())[SESSION]

    assert first == again
    assert first != after


def test_a_change_to_this_module_is_a_change_a_reader_can_see(
    device: Device,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A provider is pickled by reference, so editing an operation moves nothing.

    The version constant is what makes such an edit an update instead of a
    silent no-op that leaves every resource's outputs as the old code left them.
    """
    shipped = provider.VERSION
    olds = checked(file_provider(), file_props())
    monkeypatch.setattr(provider, 'VERSION', f'{shipped}-next')
    news = checked(file_provider(), file_props())

    assert olds[PROVIDER_VERSION] == shipped
    assert news[PROVIDER_VERSION] == f'{shipped}-next'
    assert file_provider().diff('id', olds, news).changes is True
    assert device.sessions == 0


def test_a_declared_change_needs_no_look_at_the_device(device: Device) -> None:
    olds = file_props()
    news = file_props(content='router bgp 65001\n')

    result = file_provider().diff('id', olds, news)

    assert result.changes is True
    assert device.sessions == 0


def test_an_input_that_is_still_unknown_is_an_unknown_diff_and_touches_nothing(device: Device) -> None:
    """During a preview a hook may be another resource's unresolved output."""
    olds = file_props()
    news = file_props(hook=rpc.UNKNOWN)

    result = file_provider().diff('id', olds, news)

    assert result.changes is None
    assert device.sessions == 0


def test_an_unknown_path_is_never_read_as_a_replacement(device: Device) -> None:
    """A value nobody knows yet cannot have been shown to differ."""
    olds = file_props()
    news = file_props(path=rpc.UNKNOWN)

    result = file_provider().diff('id', olds, news)

    assert result.replaces in (None, [])
    assert result.changes is None


def test_a_stored_output_bag_wider_than_the_inputs_is_not_a_change(device: Device) -> None:
    """`diff` compares the keys it declares, and only those.

    Its `olds` is the stored output bag and its `news` the checked input bag, so
    a key some earlier operation returned is in `olds` and can never be in
    `news`. A provider comparing the bags wholesale would call that a change and
    report one on every single run.
    """
    props = checked(file_provider(), file_props())
    converged(device, props)
    olds = props | {'a_property_an_older_version_returned': 'and this one no longer does'}

    result = file_provider().diff('id', olds, props)

    assert result.changes is False


def test_a_rotation_restamps_the_resource_and_leaves_the_device_alone(device: Device) -> None:
    """The whole point of the requirement: a new key is not new content.

    Rewriting every file on the gateway because a credential was rotated is what
    this branch exists to prevent. The diff stays visible — the stamp is in the
    outputs the update returns — and the device is not written to, deleted from,
    or created on.
    """
    olds = checked(file_provider(), file_props())
    converged(device, olds)
    device.log.clear()
    rotated = file_provider(private_key())
    news = checked(rotated, file_props())

    result = rotated.update('id', olds, news)

    assert [line for line in device.log if line.startswith(('write', 'remove'))] == []
    assert device.files[CONFIG_PATH].data == CONFIG.encode()
    assert result.outs is not None
    assert result.outs[SESSION] == news[SESSION]
    assert result.outs[SESSION] != olds[SESSION]


def test_an_update_still_writes_when_the_device_is_the_reason_for_it(device: Device) -> None:
    """A rotation and a hand-edited file can arrive in the same run.

    `diff` reports one change either way, so the update asks the device again
    rather than assuming the stamp was the whole story — otherwise a run would
    report the file converged while the device kept the edit.
    """
    olds = checked(file_provider(), file_props())
    converged(device, olds)
    device.files[CONFIG_PATH].data = b'router bgp 65001\n'
    rotated = file_provider(private_key())
    news = checked(rotated, file_props())

    _ = rotated.update('id', olds, news)

    assert device.files[CONFIG_PATH].data == CONFIG.encode()


def test_an_update_that_changes_content_writes_without_consulting_the_device(device: Device) -> None:
    """A declared change is a change; the device has no say in it."""
    olds = checked(file_provider(), file_props())
    converged(device, olds)
    device.log.clear()
    news = checked(file_provider(), file_props(content='router bgp 65001\n'))

    _ = file_provider().update('id', olds, news)

    assert device.log == [f'write {CONFIG_PATH}', f'run {HOOK}']


def test_an_update_returns_the_bag_state_keeps(device: Device) -> None:
    """The outs replace the stored output bag, so the record stays current."""
    olds = checked(file_provider(), file_props())
    converged(device, olds)
    news = checked(file_provider(), file_props(content='router bgp 65001\n'))

    result = file_provider().update('id', olds, news)

    assert result.outs == news | {provider.WRITTEN: device.files[CONFIG_PATH].identity}


def test_a_hook_that_refuses_fails_the_apply(device: Device) -> None:
    device.hook_status = 3

    with pytest.raises(RuntimeError, match=re.escape(HOOK)):
        _ = file_provider().create(file_props())


def test_a_file_with_no_hook_is_written_and_nothing_else_happens(device: Device) -> None:
    _ = file_provider().create(file_props(hook=None))

    assert device.commands == []
    assert CONFIG_PATH in device.files


def test_deleting_a_file_tells_the_device_it_is_gone(device: Device) -> None:
    """The reader of a file has to learn of its removal as it learned of its arrival."""
    props = file_props()
    converged(device, props)
    device.log.clear()

    file_provider().delete('id', props)

    assert CONFIG_PATH not in device.files
    assert device.log == [f'remove {CONFIG_PATH}', f'run {HOOK}']


def warnings(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """What the provider says through `pulumi.log.warn`, kept rather than printed."""
    said: list[str] = []
    monkeypatch.setattr(provider.pulumi.log, 'warn', said.append)
    return said


def test_a_file_a_replacement_wrote_again_is_left_to_it_and_its_reader_is_told_nothing(
    device: Device, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A `--replace` creates before it deletes, and the create writes this very path with these very bytes.

    The original's delete then arrives with the original's outputs. Removing
    the file, and running the hook that tells its reader it is gone, would
    leave the device without the file the replacement just wrote -- for a
    unit's source, the unit stopped and disabled -- in a run that reports
    success. So the delete finds another write there, leaves it, and says so
    rather than failing, which would keep the original in state for every
    later run to fail on.
    """
    said = warnings(monkeypatch)
    props = checked(file_provider(), file_props())
    original = created(file_provider(), props)
    replacement = created(file_provider(), props)
    device.log.clear()

    file_provider().delete('id', original)

    assert device.files[CONFIG_PATH].identity == replacement[provider.WRITTEN]
    assert device.log == [], 'no remove and no hook follow the replacement'
    assert len(said) == 1
    assert CONFIG_PATH in said[0]


def test_a_file_still_holding_its_resources_own_write_is_removed_and_its_reader_told(
    device: Device, monkeypatch: pytest.MonkeyPatch
) -> None:
    said = warnings(monkeypatch)
    own = created(file_provider(), checked(file_provider(), file_props()))
    device.log.clear()

    file_provider().delete('id', own)

    assert CONFIG_PATH not in device.files
    assert device.log == [f'remove {CONFIG_PATH}', f'run {HOOK}']
    assert said == []


def test_a_replacement_that_has_written_again_since_is_still_not_the_originals_to_remove(
    device: Device, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The original's delete can come runs later, after the replacement's own update.

    A delete that failed keeps the original in state, and the next `up` runs the
    replacement's update before it retries the delete. The write that update
    makes is the replacement's too, so the original still has nothing there.
    """
    _ = warnings(monkeypatch)
    props = checked(file_provider(), file_props())
    original = created(file_provider(), props)
    replacement = created(file_provider(), props)
    edited = checked(file_provider(), file_props(content='router bgp 65001\n'))
    _ = file_provider().update('id', replacement, edited)

    file_provider().delete('id', original)

    assert device.files[CONFIG_PATH].data == b'router bgp 65001\n'


def test_a_refresh_carries_the_write_state_recorded_rather_than_the_one_it_finds(device: Device) -> None:
    """A refresh reads the original of a replacement as well as the replacement.

    One that recorded what it found would hand the original the replacement's
    write, and the original's delete would then remove it.
    """
    props = checked(file_provider(), file_props())
    original = created(file_provider(), props)
    _ = file_provider().create(props)

    refreshed = file_provider().read('id', original)

    assert refreshed.outs is not None
    assert refreshed.outs[provider.WRITTEN] == original[provider.WRITTEN]


def test_a_restamp_records_the_write_the_device_holds_where_state_holds_none(device: Device) -> None:
    """The first `up` after the identity arrives re-stamps every resource, and writes nothing to do it."""
    olds = checked(file_provider(), file_props())
    converged(device, olds)
    device.log.clear()
    rotated = file_provider(private_key())

    result = rotated.update('id', olds, checked(rotated, file_props()))

    assert result.outs is not None
    assert result.outs[provider.WRITTEN] == device.files[CONFIG_PATH].identity
    assert [line for line in device.log if line.startswith(('write', 'remove'))] == []


def test_a_restamp_keeps_the_write_state_recorded(device: Device) -> None:
    """What is at the path is the resource's last write only as far as that write's own answer says."""
    olds = created(file_provider(), checked(file_provider(), file_props()))
    rotated = file_provider(private_key())

    result = rotated.update('id', olds, checked(rotated, file_props()))

    assert result.outs is not None
    assert result.outs[provider.WRITTEN] == olds[provider.WRITTEN]


def test_reading_reports_what_the_device_holds_rather_than_what_state_remembers(device: Device) -> None:
    props = file_props()
    converged(device, props)
    device.files[CONFIG_PATH].data = b'router bgp 65001\n'

    result = file_provider().read('id', props)

    assert result.outs is not None
    assert result.outs['content'] == 'router bgp 65001\n'
    assert result.id == 'id'


def test_reading_a_file_reports_the_mode_and_owner_the_device_has(device: Device) -> None:
    """A refresh records what the device holds, not what was declared.

    A preview does not depend on it -- the diff asks the device itself -- but
    state does: handing the declared shape back would record a file somebody
    loosened or handed to another user as converged, and the refresh that
    should have shown it would show nothing.
    """
    props = file_props()
    converged(device, props)
    held = device.files[CONFIG_PATH]
    held.mode, held.owner, held.group = '0666', 'nobody', 'nogroup'

    result = file_provider().read('id', props)

    assert result.outs is not None
    assert int(result.outs['mode'], 8) == 0o666
    assert result.outs['owner'] == 'nobody:nogroup'


def test_reading_a_file_someone_deleted_drops_the_identifier(device: Device) -> None:
    """A dropped identifier is how the next up learns to create the file again."""
    result = file_provider().read('id', file_props())

    assert result.id is None
    # An empty bag, not `None`: the dynamic-provider host writes its own key
    # into whatever it is handed back, and `None` would fail there rather than
    # here.
    assert result.outs == {}


def test_two_reads_of_an_absent_file_do_not_share_one_bag(device: Device) -> None:
    first = file_provider().read('id', file_props())
    assert first.outs is not None
    first.outs['__provider'] = 'whatever the host writes here'

    second = file_provider().read('id', file_props())

    assert second.outs == {}


def test_a_mode_that_is_not_octal_is_refused() -> None:
    result = file_provider().check({}, file_props(mode='rw-r--r--'))

    assert [failure.property for failure in result.failures] == ['mode']


def test_a_path_that_is_not_known_yet_is_not_refused() -> None:
    """A preview placeholder is not a validation failure."""
    result = file_provider().check({}, file_props(path=rpc.UNKNOWN))

    assert result.failures == []


def test_a_link_where_a_file_is_declared_is_drift_whatever_it_points_at(device: Device) -> None:
    """The one case every other comparison would call converged.

    The link's target holds exactly the declared bytes and the link itself
    carries the declared mode and owner, so a diff that asked only what it
    could read would report no change -- and the resource would stand for a
    file at a path nobody declared.
    """
    props = file_props()
    linked(device, CONFIG_PATH, CONFIG.encode())

    assert file_provider().diff('id', props, props).changes is True


def test_a_directory_where_a_file_is_declared_is_drift(device: Device) -> None:
    props = file_props()
    converged(device, props)
    device.files[CONFIG_PATH].kind = ssh.DIRECTORY

    assert file_provider().diff('id', props, props).changes is True


def test_a_file_with_nothing_in_it_is_still_a_regular_file(device: Device) -> None:
    """`stat`'s `%F` says `regular empty file`, which is a kind this program
    writes all the time: reading it as the wrong kind would make every empty
    declared file permanent drift."""
    props = file_props(content='')
    converged(device, props)
    device.files[CONFIG_PATH].kind = ssh.REGULAR_EMPTY_FILE

    assert file_provider().diff('id', props, props).changes is False


def test_a_directory_where_a_file_is_declared_fails_the_apply(device: Device) -> None:
    """Refused by name rather than written into, and the hook is not told."""
    converged(device, file_props())
    device.files[CONFIG_PATH].kind = ssh.DIRECTORY

    with pytest.raises(RuntimeError, match=CONFIG_PATH):
        _ = file_provider().create(file_props())

    assert HOOK not in device.commands


def test_a_directory_where_a_file_is_declared_fails_the_delete(device: Device) -> None:
    """`rm -f` complains about a directory, but not about a named pipe or a
    socket, so the delete asks the same question the write asks."""
    converged(device, file_props())
    device.files[CONFIG_PATH].kind = ssh.DIRECTORY

    with pytest.raises(RuntimeError, match=CONFIG_PATH):
        file_provider().delete('id', file_props())

    assert HOOK not in device.commands
    assert CONFIG_PATH in device.files


def test_a_link_pointing_at_nothing_reads_as_absent_and_is_still_refused(device: Device) -> None:
    """`[ -e ]` follows a link, so a dangling one is nothing there to `stat`.

    The resource is therefore reported as absent and created, and the create
    refuses by name rather than making the file the link points at -- which is
    the one place where "there is nothing here" and "do not touch this" are
    both true.
    """
    linked(device, CONFIG_PATH, resolves=None)

    assert file_provider().read('id', file_props()).id is None
    assert file_provider().diff('id', file_props(), file_props()).changes is True

    with pytest.raises(RuntimeError, match=CONFIG_PATH):
        _ = file_provider().create(file_props())


def test_a_refresh_of_a_file_a_directory_stands_in_for_reports_it_gone(device: Device) -> None:
    converged(device, file_props())
    device.files[CONFIG_PATH].kind = ssh.DIRECTORY

    assert file_provider().read('id', file_props()).id is None


def test_a_refresh_reports_a_file_a_link_stands_in_for_as_gone(device: Device) -> None:
    """Gone from the device is gone, and a link is not the file it points at.

    The next up creates the file again and says by name that it cannot, which
    is the answer that reaches a person -- rather than a refresh recording the
    contents of somewhere else as this resource's own.
    """
    linked(device, CONFIG_PATH, CONFIG.encode())

    result = file_provider().read('id', file_props())

    assert result.id is None


##
## The directory resource
##


def test_a_created_directory_is_made_before_the_hook_that_is_told_about_it(device: Device) -> None:
    """Make, then notify — the order a file's write and hook are in."""
    made_command = provider.make_script(DIRECTORY_PATH, '0755', 'root:root')

    result = directory_provider().create(directory_props())

    assert device.log == [f'run {made_command}', f'run {DIRECTORY_HOOK}']
    assert result.id == DIRECTORY_PATH


def test_a_directory_with_no_declared_owner_keeps_whatever_the_device_gave_it() -> None:
    assert 'chown' not in provider.make_script(DIRECTORY_PATH, '0755', None)


def test_a_directory_someone_removed_on_the_device_is_a_change(device: Device) -> None:
    """A directory taken away by hand, or by a firmware update, is work to do.

    The next preview reports it without anybody asking for a refresh, which is
    what makes the resource a statement about the device rather than a record of
    what was once pushed to it.
    """
    props = directory_props()

    result = directory_provider().diff('id', props, props)

    assert result.changes is True


def test_a_directory_the_device_already_has_is_no_change(device: Device) -> None:
    props = directory_props()
    made(device, props)

    result = directory_provider().diff('id', props, props)

    assert result.changes is False
    assert device.commands == []


def test_a_mode_the_device_does_not_have_is_drift(device: Device) -> None:
    props = directory_props()
    made(device, props)
    device.files[DIRECTORY_PATH].mode = '0700'

    assert directory_provider().diff('id', props, props).changes is True


def test_ownership_a_directory_does_not_have_is_drift(device: Device) -> None:
    props = directory_props()
    made(device, props)
    device.files[DIRECTORY_PATH].group = 'staff'

    assert directory_provider().diff('id', props, props).changes is True


def test_moving_a_directory_replaces_it_and_takes_the_old_one_away_first(device: Device) -> None:
    """The path is the identity; the address it is reached at is not.

    Deleted first, as every replacement of a directory is: a directory that
    holds files refuses the delete before the new one is made, where a delete
    after the create would leave an original no later run can remove.
    """
    result = directory_provider().diff('id', directory_props(), directory_props(path='/data/custom/other'))

    assert result.replaces == ['path']
    assert result.delete_before_replace is True

    moved = directory_provider().diff('id', directory_props(), directory_props(host='gateway.invalid'))
    assert moved.replaces == []
    assert moved.changes is True
    assert device.sessions == 0


def test_a_declared_mode_change_is_converged_in_place(device: Device) -> None:
    """A mode is a value the device converges to, not a reason to make it again."""
    olds = checked(directory_provider(), directory_props())
    made(device, olds)
    news = checked(directory_provider(), directory_props(mode='0700'))
    device.log.clear()

    result = directory_provider().update('id', olds, news)

    assert device.commands == [provider.make_script(DIRECTORY_PATH, '0700', 'root:root'), DIRECTORY_HOOK]
    assert result.outs == news


def test_a_rotation_restamps_a_directory_and_leaves_the_device_alone(device: Device) -> None:
    """A new credential is not a new directory, and nothing is run because of one."""
    olds = checked(directory_provider(), directory_props())
    made(device, olds)
    device.log.clear()
    rotated = directory_provider(private_key())
    news = checked(rotated, directory_props())

    result = rotated.update('id', olds, news)

    assert device.commands == []
    assert result.outs is not None
    assert result.outs[SESSION] == news[SESSION]


def test_a_directory_update_still_runs_when_the_device_is_the_reason_for_it(device: Device) -> None:
    """A rotation and a directory somebody removed can arrive in the same run."""
    olds = checked(directory_provider(), directory_props())
    rotated = directory_provider(private_key())

    _ = rotated.update('id', olds, checked(rotated, directory_props()))

    assert device.commands == [provider.make_script(DIRECTORY_PATH, '0755', 'root:root'), DIRECTORY_HOOK]


def test_deleting_an_empty_directory_takes_it_away_and_says_so(device: Device) -> None:
    made(device, directory_props())
    device.log.clear()

    directory_provider().delete('id', directory_props())

    assert device.commands == [provider.remove_script(DIRECTORY_PATH), DIRECTORY_HOOK]


def test_deleting_a_directory_somebody_filled_is_refused(device: Device) -> None:
    """What is inside was never declared here, so it is not this resource's to delete.

    The removal is the one operation that could destroy state the device or a
    person put there, so a directory with anything in it fails the delete and
    names itself, rather than being emptied.
    """
    made(device, directory_props())
    device.statuses = {'rmdir': ssh.ReservedStatus.NOT_EMPTY}

    with pytest.raises(RuntimeError, match=DIRECTORY_PATH):
        directory_provider().delete('id', directory_props())

    assert DIRECTORY_HOOK not in device.commands


def test_a_removal_the_device_refused_for_its_own_reason_is_not_read_as_content(device: Device) -> None:
    """An unwritable directory and a full one are two answers, and `rmdir` gives one.

    So the script says which it was with a status of its own, and anything else
    is reported as the device's failure with the device's own message.
    """
    made(device, directory_props())
    device.statuses = {'rmdir': 1}

    with pytest.raises(RuntimeError, match=f'{DIRECTORY_PATH}.*refused'):
        directory_provider().delete('id', directory_props())


def test_a_directory_that_could_not_be_made_fails_the_apply(device: Device) -> None:
    device.statuses = {'mkdir': 5}

    with pytest.raises(RuntimeError, match=f'{DIRECTORY_PATH}.*refused'):
        _ = directory_provider().create(directory_props())

    assert DIRECTORY_HOOK not in device.commands


def test_a_symlink_where_a_directory_is_declared_fails_the_apply(device: Device) -> None:
    """A link is refused rather than converged through, so the drift is named.

    The device follows a link in every command that would converge it, so the
    apply that ended in a link's target would report success and leave the same
    drift for the next preview to report again.
    """
    device.statuses = {'-L': ssh.ReservedStatus.SYMBOLIC_LINK}

    with pytest.raises(RuntimeError, match=DIRECTORY_PATH):
        _ = directory_provider().create(directory_props())

    assert DIRECTORY_HOOK not in device.commands, 'nothing was converged, so nothing is told it was'


def test_a_symlink_where_a_directory_is_declared_fails_the_delete(device: Device) -> None:
    """The halves agree: what the create will not make, the delete will not take away."""
    made(device, directory_props())
    device.statuses = {'-L': ssh.ReservedStatus.SYMBOLIC_LINK}

    with pytest.raises(RuntimeError, match=DIRECTORY_PATH):
        directory_provider().delete('id', directory_props())

    assert DIRECTORY_HOOK not in device.commands


def guards(path: str) -> str:
    """The questions a tree's scripts ask before they touch the declared path."""
    return f'{ssh.symlink_test(path)} && {ssh.directory_test(path)}'


def rendered_scripts() -> dict[str, tuple[str, str]]:
    """Every script renderer this module ships, rendered, with the guards it opens with.

    A directory's two scripts ask about a link and nothing else, because
    `mkdir -p` and `rmdir` refuse every other wrong kind in the device's own
    words. A tree's three ask about the kind as well, because `mv` renames one
    aside and `rm -rf` deletes it without a word.
    """
    return {
        'make_script': (provider.make_script(DIRECTORY_PATH, '0755', 'root:root'), ssh.symlink_test(DIRECTORY_PATH)),
        'remove_script': (provider.remove_script(DIRECTORY_PATH), ssh.symlink_test(DIRECTORY_PATH)),
        'pull_script': (provider.pull_script(ROOTFS_REFERENCE, ROOTFS_TREE), guards(ROOTFS_TREE)),
        'unpack_script': (provider.unpack_script(ROOTFS_TREE), guards(ROOTFS_TREE)),
        'purge_script': (provider.purge_script(ROOTFS_TREE), guards(ROOTFS_TREE)),
    }


def test_every_script_that_acts_on_a_declared_path_opens_with_its_guards() -> None:
    """One rule for the three resources, and the questions have to come first.

    Every command after them follows a link, displaces one, deletes one, or
    does the same to something of a kind nobody declared -- so a script that
    reached its work before asking would have acted on a path the declaration
    never named.

    The roll is read off the module rather than written out here, so a sixth
    `*_script` cannot ship without an entry above saying which guards it opens
    with. It is a naming convention and only that: a renderer called something
    else is a renderer nothing here counts. The two verbs the transport renders
    itself are held to the same order where they are asserted.
    """
    rendered = rendered_scripts()
    shipped = {name for name in vars(provider) if name.endswith('_script')}

    assert set(rendered) == shipped, 'a script renderer with no case here is one nobody checks'
    for name, (script, opening) in rendered.items():
        assert script.startswith(opening), name


def test_reading_a_directory_reports_the_shape_the_device_has(device: Device) -> None:
    props = directory_props()
    made(device, props)
    held = device.files[DIRECTORY_PATH]
    held.mode, held.owner, held.group = '0700', 'nobody', 'nogroup'

    result = directory_provider().read('id', props)

    assert result.outs is not None
    assert int(result.outs['mode'], 8) == 0o700
    assert result.outs['owner'] == 'nobody:nogroup'


def test_reading_a_directory_someone_removed_drops_the_identifier(device: Device) -> None:
    """Absence is a deleted resource, which is how the next up makes it again."""
    result = directory_provider().read('id', directory_props())

    assert result.id is None
    assert result.outs == {}


def test_a_file_left_where_the_directory_should_be_is_a_change(device: Device) -> None:
    """Existence is not the question; what is there is.

    The mode and the owner can agree by coincidence -- 0755 owned by root is
    what a script looks like too -- so a comparison that stopped at those would
    report a converged directory for a path holding a file, on every preview,
    for as long as nobody applied.
    """
    props = directory_props()
    made(device, props)
    device.files[DIRECTORY_PATH].kind = 'regular file'

    assert directory_provider().diff('id', props, props).changes is True


def test_reading_a_path_something_else_occupies_drops_the_identifier(device: Device) -> None:
    """A refresh records what the device can offer, and it is not this directory."""
    props = directory_props()
    made(device, props)
    device.files[DIRECTORY_PATH].kind = 'symbolic link'

    assert directory_provider().read('id', props).id is None


def test_a_relative_directory_is_refused_before_anything_is_made() -> None:
    result = directory_provider().check({}, directory_props(path='custom/machines'))

    assert [failure.property for failure in result.failures] == ['path']


def test_a_directory_path_that_is_not_the_one_spelling_of_its_place_is_refused() -> None:
    """A trailing slash means the same place and answers a different question.

    `[ -L /data/x/ ]` is false however plainly `/data/x` is a link, because a
    path ending in a slash is resolved through to a directory -- so a spelling
    `check` let through would carry the declaration past the test that guards
    it. The canonical spelling is the whole rule, and the failure names it.
    """
    trailing = directory_provider().check({}, directory_props(path=f'{DIRECTORY_PATH}/'))

    assert [failure.property for failure in trailing.failures] == ['path']
    assert repr(DIRECTORY_PATH) in trailing.failures[0].reason, 'the failure says how to spell it instead'

    for spelling in (f'{DIRECTORY_PATH}/.', '/data/custom/../custom/machines', '/data//custom/machines'):
        result = directory_provider().check({}, directory_props(path=spelling))
        assert [failure.property for failure in result.failures] == ['path'], spelling


def test_every_declared_path_is_held_to_the_same_spelling() -> None:
    """The rule is the path's, not the directory resource's: a file and a tree
    are addressed by the same tests in the same scripts."""
    file_result = file_provider().check({}, file_props(path=f'{CONFIG_PATH}/'))
    artifact_result = artifact_provider().check({}, artifact_props(root=f'{ROOTFS_TREE}/'))

    assert [failure.property for failure in file_result.failures] == ['path']
    assert [failure.property for failure in artifact_result.failures] == ['root']


def test_a_directory_mode_that_is_not_octal_is_refused() -> None:
    result = directory_provider().check({}, directory_props(mode='rwxr-xr-x'))

    assert [failure.property for failure in result.failures] == ['mode']


def test_an_unknown_input_on_a_directory_is_an_unknown_diff_and_touches_nothing(device: Device) -> None:
    result = directory_provider().diff('id', directory_props(), directory_props(hook=rpc.UNKNOWN))

    assert result.changes is None
    assert device.sessions == 0


def test_every_resource_of_this_module_carries_the_one_version(monkeypatch: pytest.MonkeyPatch) -> None:
    """One constant, because the three kinds share the code a bump would announce.

    The session, the stamping, the hook and the transport are one implementation
    serving all three, so a change to any of them changes every resource's
    behavior -- and a second constant would have to be remembered twice, leaving
    one kind silent about a change the others reported.
    """
    monkeypatch.setattr(provider, 'VERSION', f'{provider.VERSION}-next')
    stamped = {
        checked(directory_provider(), directory_props())[PROVIDER_VERSION],
        checked(file_provider(), file_props())[PROVIDER_VERSION],
        checked(artifact_provider(), artifact_props())[PROVIDER_VERSION],
    }

    assert stamped == {provider.VERSION}


## What a link at the path does to `mkdir -p`, to `chmod`, to `mv -f`, to
## `rm -f` and to `[ -e ]` is the shell's answer rather than this repository's,
## so the tests below ask a shell instead of restating the belief. The scripts
## are the shipped ones and the tree is a temporary one; nothing here needs a
## device. The shell is the host's `/bin/sh`, where the device runs them under
## root's login shell, bash: on CI that is dash, the stricter of the two, and
## on a workstation whose `/bin/sh` is bash it is the device's shell itself
## (the `ssh` module docstring says why that stands in for the device's).


#: Bounds one script run through a real shell, here and through `Shell`. A
#: script is a handful of file operations on a temporary tree, and a case
#: runs a few of them, so their bounds together sit far below the case's own.
SHELL_TIMEOUT = 5.0


def sh(script: str) -> int:
    """Run one of the scripts as `sh -c`, where the device's login shell runs it as `bash -c`, and report the status."""
    completed = process_sessions.run(
        ['/bin/sh', '-c', script],
        check=False,
        timeout=SHELL_TIMEOUT,
    )
    return completed.returncode


def test_the_scripts_make_and_remove_an_ordinary_directory(tmp_path: Path) -> None:
    """The ordinary path through a real shell: made with a mode, taken away, gone twice."""
    path = tmp_path / 'machines'

    assert sh(provider.make_script(str(path), '0750', None)) == 0
    assert path.is_dir()
    assert path.stat().st_mode & 0o777 == 0o750
    assert sh(provider.remove_script(str(path))) == 0
    assert not path.exists()
    assert sh(provider.remove_script(str(path))) == 0, 'nothing to remove is the outcome a delete wanted'


def test_a_shell_refuses_to_remove_a_directory_somebody_filled(tmp_path: Path) -> None:
    """The status the provider reads as a directory with something in it, as a shell produces it."""
    path = tmp_path / 'machines'
    path.mkdir()
    _ = (path / 'kept').write_text('put there by whoever fills the directory\n')

    assert sh(provider.remove_script(str(path))) == ssh.ReservedStatus.NOT_EMPTY
    assert (path / 'kept').exists()


def test_a_shell_refuses_a_file_where_a_directory_is_declared_and_leaves_it(tmp_path: Path) -> None:
    """`ls -A` on a regular file prints that file's own name, which is not contents.

    So a file at the declared path is not called "not empty": the remove
    reaches `rmdir`, which refuses it as the device's own failure, in its own
    words.
    """
    path = tmp_path / 'machines'
    _ = path.write_text('put there by whatever held the path before\n')

    status = sh(provider.remove_script(str(path)))

    assert status not in (0, ssh.ReservedStatus.NOT_EMPTY)
    assert path.read_text() == 'put there by whatever held the path before\n'


def test_a_re_make_converges_what_somebody_changed_and_keeps_what_is_inside(tmp_path: Path) -> None:
    """`mkdir -p` accepts what is already there, so create and update are one script.

    The mode is set rather than compared, which converges a directory somebody
    chmodded on the device without replacing it. The owner is set as well,
    here to the account running the case, spelled by number as `chown` takes
    it.
    """
    path = tmp_path / 'machines'
    owner = f'{os.getuid()}:{os.getgid()}'
    assert sh(provider.make_script(str(path), '0750', owner)) == 0
    path.chmod(0o700)
    _ = (path / 'kept').write_text('put there by whoever fills the directory\n')

    assert sh(provider.make_script(str(path), '0750', owner)) == 0

    held = path.stat()
    assert held.st_mode & 0o777 == 0o750
    assert (held.st_uid, held.st_gid) == (os.getuid(), os.getgid())
    assert (path / 'kept').exists()


def test_a_declared_owner_is_set_on_the_directory_it_names() -> None:
    """The re-make above chowns to an owner the directory already has, so it cannot see a `chown` go missing.

    Held as a step of the script instead: one `chown`, of the declared owner, on
    the declared path -- read as the shell splits it.
    """
    path = '/data/custom/machines'

    steps = [shlex.split(step) for step in provider.make_script(path, '0750', 'root:staff').split(' && ')]

    assert [step for step in steps if step[0] == 'chown'] == [['chown', 'root:staff', path]]


def hostile(directory: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    """A path under `directory` that every unquoted use would split, glob or run, and what running it leaves.

    What it runs is a `touch` of the second path, so a case that finds it
    absent has found every use of the name quoted. The name reaches that path
    through the environment the shell inherits, since a `/` in it would make
    it a path of several names. The case runs in `directory`, so what an
    unquoted use splits off or globs lands there too, where the case looks,
    rather than in the checkout.
    """
    ran = directory / 'ran'
    monkeypatch.setenv('HOSTILE_RAN', str(ran))
    monkeypatch.chdir(directory)
    return directory / 'a name; touch $HOSTILE_RAN $(touch $HOSTILE_RAN) `touch $HOSTILE_RAN` *', ran


def test_a_directory_named_to_break_a_shell_is_made_and_removed_as_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path, ran = hostile(tmp_path, monkeypatch)

    assert sh(provider.make_script(str(path), '0755', f'{os.getuid()}:{os.getgid()}')) == 0
    assert path.is_dir()
    assert sh(provider.remove_script(str(path))) == 0

    assert not ran.exists()
    assert list(tmp_path.iterdir()) == []


def test_a_link_to_a_directory_stops_the_make_before_the_target_is_touched(tmp_path: Path) -> None:
    """`mkdir -p`, `chmod` and `chown` all follow a link and none of them says so.

    The target is a directory nothing here declared, and its mode is the proof
    that no command reached it.
    """
    target = tmp_path / 'elsewhere'
    target.mkdir()
    target.chmod(0o755)
    link = tmp_path / 'machines'
    link.symlink_to(target)

    assert sh(provider.make_script(str(link), '0700', None)) == ssh.ReservedStatus.SYMBOLIC_LINK
    assert target.stat().st_mode & 0o777 == 0o755
    assert link.is_symlink()


def test_a_link_to_a_directory_stops_the_remove_with_the_same_status(tmp_path: Path) -> None:
    """`rmdir` refuses a link of its own accord, but as an error of the device's.

    Refusing it here instead gives the two halves one status, and it is the one
    that names what is wrong with the path.
    """
    target = tmp_path / 'elsewhere'
    target.mkdir()
    link = tmp_path / 'machines'
    link.symlink_to(target)

    assert sh(provider.remove_script(str(link))) == ssh.ReservedStatus.SYMBOLIC_LINK
    assert link.is_symlink()
    assert target.is_dir()


def test_a_link_pointing_at_nothing_is_something_there_to_both_halves(tmp_path: Path) -> None:
    """`[ -e ]` follows a link, so a dangling one reads as an empty path.

    Answered by existence alone the two halves disagree about it -- `mkdir -p`
    will not take the link, while the remove reports the success of having found
    nothing and leaves the link standing. Asked about the link itself they agree,
    and neither takes away an indirection this resource did not put there.
    """
    link = tmp_path / 'machines'
    link.symlink_to(tmp_path / 'never-made')

    assert sh(provider.make_script(str(link), '0755', None)) == ssh.ReservedStatus.SYMBOLIC_LINK
    assert sh(provider.remove_script(str(link))) == ssh.ReservedStatus.SYMBOLIC_LINK
    assert link.is_symlink()


def test_the_directory_guard_lets_a_directory_or_nothing_through(tmp_path: Path) -> None:
    """A tree's scripts make the path when it is not there, so absence passes.

    A guard that refused absence as well would fail the first push of every
    service, whose tree is not there until the pull puts it there; one that let
    a file through would have `mv` rename it aside and `rm -rf` delete it.
    """
    present = tmp_path / 'roots'
    present.mkdir()

    assert sh(ssh.directory_test(str(present))) == 0
    assert sh(ssh.directory_test(str(tmp_path / 'never-made'))) == 0


def test_the_directory_guard_refuses_a_file_and_leaves_it_where_it_is(tmp_path: Path) -> None:
    """The status the provider reads as something of another kind, as a shell produces it."""
    path = tmp_path / 'roots'
    _ = path.write_text('put there by whatever held the path before\n')

    assert sh(ssh.directory_test(str(path))) == ssh.ReservedStatus.WRONG_KIND
    assert path.read_text() == 'put there by whatever held the path before\n'


@final
class Shell:
    """An `ssh.Runner` that runs the transport's own scripts in a real shell.

    The transport renders its write and its remove itself, so those two are
    reached through a runner rather than through a script this module could
    call. What is exercised is the shipped command line, `cat` fed from the
    session's standard input included.
    """

    async def run(
        self,
        command: str,
        *,
        input: bytes,  # noqa: A002 -- asyncssh's parameter name
        encoding: None,
        check: bool,
        timeout: float,
    ) -> asyncssh.SSHCompletedProcess:
        assert encoding is None
        assert check is False
        assert timeout > 0
        completed = process_sessions.run(
            ['/bin/sh', '-c', command],
            input=input,
            check=False,
            timeout=timeout,
        )
        return answer(exit_status=completed.returncode, stdout=completed.stdout, stderr=completed.stderr)


def shell_transport() -> ssh.SshTransport:
    """The shipped transport, with a real shell where the session would be, and its timeout one shell run's."""
    return ssh.SshTransport(Shell(), timeout=SHELL_TIMEOUT)


@final
class SessionShell:
    """A real shell whose standard input stays open unless the input closes it, as a session's does.

    `asyncssh` writes the input and its end of file together, and writes
    neither for an empty input, which `Shell`'s `subprocess` input cannot show:
    an empty one there still closes the pipe.
    """

    async def run(
        self,
        command: str,
        *,
        input: bytes,  # noqa: A002 -- asyncssh's parameter name
        encoding: None,
        check: bool,
        timeout: float,
    ) -> asyncssh.SSHCompletedProcess:
        assert not input
        assert encoding is None
        read_end, write_end = os.pipe()
        try:
            with os.fdopen(read_end, 'rb') as stdin:
                completed = process_sessions.run(['/bin/sh', '-c', command], stdin=stdin, check=check, timeout=timeout)
        finally:
            os.close(write_end)
        return answer(exit_status=completed.returncode, stdout=completed.stdout, stderr=completed.stderr)


def test_an_empty_file_is_written_without_waiting_on_the_session(tmp_path: Path) -> None:
    """An empty file reads nothing, so a session that never sends an end of file cannot hold the write."""
    path = tmp_path / 'networks.d' / 'network.conf'

    asyncio.run(ssh.SshTransport(SessionShell(), timeout=SHELL_TIMEOUT).write(str(path), b'', mode='0644', owner=None))

    assert path.read_bytes() == b''


def test_a_write_through_a_real_shell_lands_the_bytes_with_the_declared_mode(tmp_path: Path) -> None:
    """The ordinary path, guard and all: the parent is made, the bytes land,
    the mode is the declared one and no staging file is left behind."""
    path = tmp_path / 'frr' / 'frr.conf'

    written = asyncio.run(shell_transport().write(str(path), b'router bgp 65000\n', mode='0640', owner=None))

    held = path.stat()
    assert path.read_bytes() == b'router bgp 65000\n'
    assert held.st_mode & 0o777 == 0o640
    assert [entry.name for entry in path.parent.iterdir()] == ['frr.conf']
    # The identity is the file the rename put in place, as the file system
    # itself numbers it and dates its last status change.
    assert written == f'{held.st_ino} {held.st_ctime_ns // 10**9}'


def test_a_file_named_to_break_a_shell_is_written_and_removed_as_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path, ran = hostile(tmp_path, monkeypatch)

    written = asyncio.run(
        shell_transport().write(str(path), b'router bgp 65000\n', mode='0644', owner=f'{os.getuid()}:{os.getgid()}')
    )
    held = asyncio.run(shell_transport().file(str(path), beside=str(tmp_path)))
    assert held is not None
    assert held.data == path.read_bytes() == b'router bgp 65000\n'
    asyncio.run(shell_transport().remove(str(path), written=written))

    assert not ran.exists()
    assert list(tmp_path.iterdir()) == []


def test_a_write_refuses_a_link_to_a_file_rather_than_replacing_the_indirection(tmp_path: Path) -> None:
    """`mv -f staged link` replaces a link that points at a file, which throws
    away an indirection somebody placed deliberately."""
    target = tmp_path / 'elsewhere'
    _ = target.write_text('what the link points at\n')
    link = tmp_path / 'frr.conf'
    link.symlink_to(target)

    with pytest.raises(RuntimeError, match=re.escape(str(link))):
        asyncio.run(shell_transport().write(str(link), b'router bgp 65000\n', mode='0644', owner=None))

    assert link.is_symlink()
    assert target.read_text() == 'what the link points at\n'


def test_a_write_refuses_a_directory_rather_than_landing_the_bytes_inside_it(tmp_path: Path) -> None:
    """The one failure in this family that would report success.

    `mv -f staged path` moves the staged file *into* a directory at the path
    and exits zero, leaving `<path>/<name>.kluster-staged` behind: the apply
    converges nothing, says so to nobody, and every preview after it asks for
    the same write again.
    """
    path = tmp_path / 'frr.conf'
    path.mkdir()

    with pytest.raises(RuntimeError, match=re.escape(str(path))):
        asyncio.run(shell_transport().write(str(path), b'router bgp 65000\n', mode='0644', owner=None))

    assert path.is_dir()
    assert list(path.iterdir()) == []


def test_a_write_replaces_a_file_that_is_already_there(tmp_path: Path) -> None:
    """The kind test refuses what is not a file and nothing else: converging a
    file the device already has is the ordinary case and stays one."""
    path = tmp_path / 'frr.conf'
    _ = path.write_text('what the device holds now\n')

    asyncio.run(shell_transport().write(str(path), b'router bgp 65000\n', mode='0644', owner=None))

    assert path.read_bytes() == b'router bgp 65000\n'
    assert [entry.name for entry in tmp_path.iterdir()] == ['frr.conf']


def test_a_link_pointing_at_nothing_is_absent_to_stat_and_still_refused_by_a_write(tmp_path: Path) -> None:
    """The composition the provider depends on, asked of a real shell.

    `stat`'s `[ -e ]` follows the link and finds nothing, so the resource reads
    as absent and the next apply creates it; the write's `[ -L ]` does not
    follow it, so the create refuses. Without that second question `mv -f`
    would make the file the link points at -- a path nobody declared.
    """
    target = tmp_path / 'never-made'
    link = tmp_path / 'frr.conf'
    link.symlink_to(target)

    assert asyncio.run(shell_transport().stat(str(link))) is None

    with pytest.raises(RuntimeError, match=re.escape(str(link))):
        asyncio.run(shell_transport().write(str(link), b'router bgp 65000\n', mode='0644', owner=None))

    assert link.is_symlink()
    assert not target.exists()


def test_a_file_is_answered_with_what_it_is_and_every_byte_of_it(tmp_path: Path) -> None:
    """One command prints both, so the bytes begin where the line about them ends, whatever they are."""
    path = tmp_path / 'frr.conf'
    data = b'\n\xff first line empty, last one open'
    _ = path.write_bytes(data)
    path.chmod(0o640)

    held = asyncio.run(shell_transport().file(str(path)))

    assert held is not None
    assert held.data == data
    assert held.stat == asyncio.run(shell_transport().stat(str(path)))


def test_what_is_no_regular_file_at_the_path_itself_is_no_file(tmp_path: Path) -> None:
    """A link is refused before what it points at is read, which here would fail."""
    elsewhere = tmp_path / 'elsewhere'
    _ = elsewhere.write_text(CONFIG)
    elsewhere.chmod(0)
    link, dangling, directory = tmp_path / 'link', tmp_path / 'dangling', tmp_path / 'directory'
    link.symlink_to(elsewhere)
    dangling.symlink_to(tmp_path / 'never-made')
    directory.mkdir()

    held = [asyncio.run(shell_transport().file(str(path))) for path in (link, dangling, directory, tmp_path / 'absent')]

    assert held == [None] * 4


def test_a_file_beside_no_directory_is_no_file(tmp_path: Path) -> None:
    """A marker says nothing where its tree is gone, or is a link to a tree somewhere else."""
    marker, tree, link, file = (tmp_path / name for name in ('marker', 'tree', 'link', 'file'))
    _ = marker.write_text(ROOTFS_DIGEST)
    tree.mkdir()
    link.symlink_to(tree)
    _ = file.write_text('')

    def beside(path: Path) -> ssh.HeldFile | None:
        return asyncio.run(shell_transport().file(str(marker), beside=str(path)))

    assert beside(tree) is not None
    assert [beside(path) for path in (link, file, tmp_path / 'absent')] == [None] * 3


#: An identity no write in these cases returned.
FOREIGN_WRITE = '1 1'


def test_a_named_pipe_at_the_path_is_neither_written_nor_removed(tmp_path: Path) -> None:
    """The kind `rm -f` deletes without a word, and `mv -f` would block on.

    A named pipe is nothing this program ever declares, so both verbs stop:
    what is there was put there by somebody else, and neither writing through
    it nor deleting it is this resource's to do.
    """
    path = tmp_path / 'frr.conf'
    os.mkfifo(path)

    with pytest.raises(RuntimeError, match=re.escape(str(path))) as written:
        asyncio.run(shell_transport().write(str(path), b'router bgp 65000\n', mode='0644', owner=None))
    with pytest.raises(RuntimeError, match=re.escape(str(path))) as removed:
        # Handed an identity, as every delete hands one: the kind is asked
        # about first, so a pipe is refused rather than left as another
        # write, which a file's delete takes for done.
        asyncio.run(shell_transport().remove(str(path), written=FOREIGN_WRITE))

    assert not isinstance(removed.value, ssh.RewrittenAtPath)
    assert path.is_fifo()
    # Each says what would have satisfied it, because the person reading it
    # decides between the declaration and the device.
    assert ssh.REGULAR_FILE in str(written.value)
    assert ssh.REGULAR_FILE in str(removed.value)


def test_a_remove_refuses_a_link_rather_than_taking_the_indirection_away(tmp_path: Path) -> None:
    """`rm -f` deletes a link without following it, so the guard is the whole
    difference between refusing one and destroying one."""
    target = tmp_path / 'elsewhere'
    written = asyncio.run(shell_transport().write(str(target), b'what the link points at\n', mode='0644', owner=None))
    link = tmp_path / 'frr.conf'
    link.symlink_to(target)

    with pytest.raises(RuntimeError, match=re.escape(str(link))) as refused:
        # Handed an identity, as every delete hands one: the link is refused
        # before the identity is asked about, which `stat` would answer for
        # the link and not for what it points at. Reported as another write
        # instead, it would be an answer that a file's delete takes for done.
        asyncio.run(shell_transport().remove(str(link), written=written))

    assert not isinstance(refused.value, ssh.RewrittenAtPath)
    assert link.is_symlink()

    asyncio.run(shell_transport().remove(str(target), written=written))
    assert not target.exists(), 'the guard refuses a link and nothing else'


@pytest.fixture
def shell_device(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every session the provider opens is the shipped transport on a real shell."""

    @asynccontextmanager
    async def session(_device: ssh.Device) -> AsyncGenerator[ssh.Transport]:
        yield shell_transport()

    monkeypatch.setattr(provider, 'open_transport', session)


def asked_of(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every command the shipped transport sends to a real shell, as the case goes on."""
    commands: list[str] = []
    run = Shell.run

    async def noting(self: Shell, command: str, **options: Any) -> asyncssh.SSHCompletedProcess:
        commands.append(command)
        return await run(self, command, **options)

    monkeypatch.setattr(Shell, 'run', noting)
    return commands


@pytest.mark.usefixtures('shell_device')
def test_what_the_device_already_holds_costs_a_diff_one_command_for_each_resource(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A preview of a device that agrees is as long as these commands are many."""
    path = tmp_path / 'frr.conf'
    _ = path.write_text(CONFIG)
    path.chmod(0o644)
    tree = tmp_path / 'adguard'
    tree.mkdir(0o755)
    _ = Path(provider.marker_path(str(tree))).write_text(f'{ROOTFS_DIGEST}\n')
    file = file_props(path=str(path), mode='0644', owner=None)
    directory = directory_props(path=str(tree), mode='0755', owner=None)
    artifact = artifact_props(root=str(tree))
    asked = asked_of(monkeypatch)

    diffs = [
        file_provider().diff('id', file, file),
        directory_provider().diff('id', directory, directory),
        artifact_provider().diff('id', artifact, artifact),
    ]

    assert [diff.changes for diff in diffs] == [False] * 3
    assert len(asked) == 3


def owner_of(path: Path) -> str:
    """Who holds a path, as this machine's `stat` names the user and group.

    The shell's own spelling rather than the account database's: a uid or gid
    with no entry, as in an arbitrary-uid container, is spelled the same way on
    both sides of a comparison instead of failing the lookup.
    """
    named = process_sessions.run(['stat', '-c', '%U:%G', str(path)], text=True, check=True, timeout=SHELL_TIMEOUT)
    return named.stdout.strip()


#: An owner no host has, so a read that handed the declaration back could not
#: match the account that actually holds the file.
UNHELD_OWNER = 'kluster-nobody:kluster-nogroup'


@pytest.mark.usefixtures('shell_device')
def test_a_real_shell_read_of_a_file_reports_the_mode_and_owner_it_holds(tmp_path: Path) -> None:
    """The owner and the mode are the shell's answer, checked against the filesystem's own."""
    path = tmp_path / 'frr.conf'
    _ = path.write_text(CONFIG)
    path.chmod(0o600)

    result = file_provider().read('id', file_props(path=str(path), mode='0644', owner=UNHELD_OWNER))

    assert result.outs is not None
    assert int(result.outs['mode'], 8) == 0o600
    assert result.outs['owner'] == owner_of(path)


@pytest.mark.usefixtures('shell_device')
def test_a_real_shell_read_of_a_directory_reports_the_mode_and_owner_it_holds(tmp_path: Path) -> None:
    path = tmp_path / 'machines'
    path.mkdir()
    path.chmod(0o700)

    result = directory_provider().read('id', directory_props(path=str(path), mode='0755', owner=UNHELD_OWNER))

    assert result.outs is not None
    assert int(result.outs['mode'], 8) == 0o700
    assert result.outs['owner'] == owner_of(path)


@pytest.mark.usefixtures('shell_device')
def test_a_refreshed_file_that_matches_its_declaration_is_no_change(tmp_path: Path) -> None:
    """`stat -c %a` spells `0644` as `644`, and a refresh must not turn that into a diff.

    A refresh stores what `read` returns, and the next `diff` compares it with
    the declaration. A spelling difference that reached state would make every
    refreshed file a change, and the `up` behind it would rewrite each one and
    run its hook -- for a machine's files, a restart.
    """
    path = tmp_path / 'frr.conf'
    _ = path.write_text(CONFIG)
    path.chmod(0o644)
    props = checked(file_provider(), file_props(path=str(path), mode='0644', owner=owner_of(path)))
    held = asyncio.run(shell_transport().stat(str(path)))
    assert held is not None
    assert held.mode == '644', 'the device spells the mode differently from the declaration'

    refreshed = file_provider().read('id', props)

    assert refreshed.outs is not None
    assert file_provider().diff('id', refreshed.outs, props).changes is False


@pytest.mark.usefixtures('shell_device')
def test_a_refreshed_directory_that_matches_its_declaration_is_no_change(tmp_path: Path) -> None:
    path = tmp_path / 'machines'
    path.mkdir()
    path.chmod(0o755)
    props = checked(directory_provider(), directory_props(path=str(path), mode='0755', owner=owner_of(path)))
    held = asyncio.run(shell_transport().stat(str(path)))
    assert held is not None
    assert held.mode == '755', 'the device spells the mode differently from the declaration'

    refreshed = directory_provider().read('id', props)

    assert refreshed.outs is not None
    assert directory_provider().diff('id', refreshed.outs, props).changes is False


@pytest.mark.usefixtures('shell_device')
def test_through_a_real_shell_a_file_written_again_with_the_same_bytes_is_left_to_the_replacement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The case no digest answers: both writes hold the same bytes, and only the write tells them apart.

    The rename puts a new file at the path on every write, so the second
    write's file number is not the first's. The replacement's own delete
    removes it, which is the other half of the guard.
    """
    said = warnings(monkeypatch)
    path = tmp_path / 'frr.conf'
    props = checked(file_provider(), file_props(path=str(path), owner=None, hook=None))
    original = created(file_provider(), props)
    replacement = created(file_provider(), props)

    file_provider().delete('id', original)

    assert path.read_text() == CONFIG
    assert len(said) == 1

    file_provider().delete('id', replacement)

    assert not path.exists()


##
## The artifact resource
##


def test_the_device_pulls_the_pin_itself_and_the_marker_precedes_the_hook(device: Device) -> None:
    """The whole apply, in order, and every step of it a command the device ran.

    Nothing here streams a payload: the runner hands over a reference and the
    device does the fetching. The marker is written before the hook because the
    hook is what notices -- the gateway's hook restarts a container when a file
    it reads has changed, and the marker beside the tree is that file.
    """
    result = artifact_provider().create(artifact_props())

    assert device.log == [
        f'run {provider.pull_script(ROOTFS_REFERENCE, ROOTFS_TREE)}',
        f'run {provider.unpack_script(ROOTFS_TREE)}',
        f'write {provider.marker_path(ROOTFS_TREE)}',
        f'run {HOOK_COMMAND}',
    ]
    assert device.files[provider.marker_path(ROOTFS_TREE)].data == f'{ROOTFS_DIGEST}\n'.encode()
    assert result.id == ROOTFS_TREE


def test_one_session_carries_the_whole_push(device: Device) -> None:
    """The pull is a command on the far end, so it rides the session already open."""
    _ = artifact_provider().create(artifact_props())

    assert device.sessions == 1


def test_the_marker_names_the_pin_and_not_the_bytes_lying_beside_it(device: Device) -> None:
    """What the device holds is a tree; what it records is where the tree came from.

    The pin verifies the manifest and the manifest verifies the layers, all of
    it inside the device's own `skopeo`. So the marker is deliberately not a
    checksum of anything on the device -- it is a claim about provenance, and
    nothing on either end computes a digest to write it.
    """
    _ = artifact_provider().create(artifact_props(digest=ROOTFS_DIGEST))

    assert not any('sha256sum' in command or 'cksum' in command for command in device.commands)


def test_a_pull_that_fails_leaves_the_live_tree_untouched(device: Device) -> None:
    """The registry is unreachable, or serves something else, or refuses: the
    container goes on running exactly what it was running."""
    landed(device, artifact_props(), digest=f'sha256:{"a" * 64}')
    device.refuse = (SKOPEO,)

    with pytest.raises(RuntimeError) as raised:
        _ = artifact_provider().create(artifact_props())

    assert ROOTFS_REFERENCE in str(raised.value)
    assert 'refused' in str(raised.value), 'the device said why, and the error carries it'
    assert device.files[ROOTFS_TREE].data == TREE_ENTRY
    assert device.files[provider.marker_path(ROOTFS_TREE)].data == f'sha256:{"a" * 64}\n'.encode()
    assert not any(UMOCI in command or HOOK_COMMAND in command for command in device.commands)


def test_an_unpack_that_fails_leaves_the_live_tree_untouched(device: Device) -> None:
    """The swap is the last thing the unpack does, so a failure before it is invisible
    to the running container, and the marker still names the pin it was unpacked from."""
    landed(device, artifact_props(), digest=f'sha256:{"a" * 64}')
    device.refuse = (UMOCI,)

    with pytest.raises(RuntimeError) as raised:
        _ = artifact_provider().create(artifact_props())

    assert ROOTFS_TREE in str(raised.value)
    assert 'refused' in str(raised.value)
    assert device.files[ROOTFS_TREE].data == TREE_ENTRY
    assert device.files[provider.marker_path(ROOTFS_TREE)].data == f'sha256:{"a" * 64}\n'.encode()
    assert HOOK_COMMAND not in device.commands


def test_a_hook_that_refuses_withdraws_the_marker_it_was_about_to_be_told_about(device: Device) -> None:
    """The marker has to precede the hook and must not survive one that failed.

    It is the claim that this tree came from this pin *and* that the device has
    acted on it. Leaving it behind would leave the next preview with nothing to
    notice, and a container running an old image nobody is told about.
    """
    device.refuse = (HOOK_COMMAND,)

    with pytest.raises(RuntimeError, match=HOOK_COMMAND):
        _ = artifact_provider().create(artifact_props())

    assert provider.marker_path(ROOTFS_TREE) not in device.files
    assert device.log[-2:] == [
        f'run {HOOK_COMMAND}',
        f'remove {provider.marker_path(ROOTFS_TREE)}',
    ]


def test_a_hook_that_never_answers_withdraws_the_marker_as_well(device: Device) -> None:
    """A non-zero exit is not the only way a hook fails to converge.

    A hook that overruns the session's timeout, or a session that goes away
    under it, raises instead of reporting a status. A marker that survived that
    would make the next `diff` report a device that agrees, while the container
    goes on running a tree the marker no longer describes.
    """
    device.interrupt = (HOOK_COMMAND,)

    with pytest.raises(TimeoutError):
        _ = artifact_provider().create(artifact_props())

    assert provider.marker_path(ROOTFS_TREE) not in device.files


def test_a_marker_naming_the_pinned_digest_is_no_change(device: Device) -> None:
    """A preview compares two hashes; it does not pull or unpack anything."""
    props = artifact_props()
    landed(device, props)

    result = artifact_provider().diff('id', props, props)

    assert result.changes is False
    assert device.commands == []


def test_a_marker_naming_other_bytes_is_a_change(device: Device) -> None:
    props = artifact_props()
    landed(device, props)
    device.files[provider.marker_path(ROOTFS_TREE)].data = b'0' * 64 + b'\n'

    assert artifact_provider().diff('id', props, props).changes is True


def test_a_tree_with_no_marker_beside_it_is_a_change(device: Device) -> None:
    """A tree of unknown provenance is treated as a tree that is not there."""
    props = artifact_props()
    landed(device, props)
    del device.files[provider.marker_path(ROOTFS_TREE)]

    assert artifact_provider().diff('id', props, props).changes is True


def test_a_tree_someone_removed_is_a_change(device: Device) -> None:
    """A firmware update takes the tree and leaves the marker; both are asked about."""
    props = artifact_props()
    landed(device, props)
    del device.files[ROOTFS_TREE]

    assert artifact_provider().diff('id', props, props).changes is True


def test_a_new_pin_is_a_change_the_device_is_not_consulted_about(device: Device) -> None:
    olds = artifact_props()
    news = artifact_props(digest=f'sha256:{"b" * 64}')

    result = artifact_provider().diff('id', olds, news)

    assert result.changes is True
    assert device.sessions == 0


def test_a_rotation_restamps_an_artifact_without_pulling_it_again(device: Device) -> None:
    """Nothing is fetched because a credential changed.

    The marker on the device already names the pin, and neither end has a
    reason to go and get the image to find that out.
    """
    olds = checked(artifact_provider(), artifact_props())
    landed(device, olds)
    device.log.clear()
    rotated = artifact_provider(private_key())
    news = checked(rotated, artifact_props())

    result = rotated.update('id', olds, news)

    assert [line for line in device.log if line.startswith(('write', 'remove'))] == []
    assert not any(SKOPEO in command for command in device.commands)
    assert result.outs is not None
    assert result.outs[SESSION] == news[SESSION]


def test_an_artifact_update_still_pushes_when_the_marker_disagrees(device: Device) -> None:
    """A stamp does not excuse a device that no longer holds what it claimed."""
    olds = checked(artifact_provider(), artifact_props())
    landed(device, olds)
    del device.files[provider.marker_path(ROOTFS_TREE)]
    rotated = artifact_provider(private_key())

    _ = rotated.update('id', olds, checked(rotated, artifact_props()))

    assert device.files[provider.marker_path(ROOTFS_TREE)].data == f'{ROOTFS_DIGEST}\n'.encode()


def test_reading_an_artifact_reports_the_digest_the_device_claims(device: Device) -> None:
    props = artifact_props()
    landed(device, props, digest=f'sha256:{"d" * 64}')

    result = artifact_provider().read('id', props)

    assert result.outs is not None
    assert result.outs['digest'] == f'sha256:{"d" * 64}'


def test_reading_an_artifact_with_no_marker_drops_the_identifier(device: Device) -> None:
    props = artifact_props()
    landed(device, props)
    del device.files[provider.marker_path(ROOTFS_TREE)]

    assert artifact_provider().read('id', props).id is None


def test_reading_an_artifact_whose_tree_is_gone_drops_the_identifier(device: Device) -> None:
    """A refresh reports what the device can actually run, which is the tree."""
    props = artifact_props()
    landed(device, props)
    del device.files[ROOTFS_TREE]

    assert artifact_provider().read('id', props).id is None


def test_deleting_an_artifact_takes_the_tree_and_its_staging_with_it(device: Device) -> None:
    """Derived state the push created is state the push removes, leftovers of an
    interrupted pull or unpack included.

    The tree goes before the claim about it, which is the reverse of the push's
    order and has the same reason: a delete that stopped in the middle would
    otherwise leave a running container's root filesystem with no record of
    where it came from.
    """
    props = artifact_props()
    landed(device, props)
    device.log.clear()

    artifact_provider().delete('id', props)

    assert device.log == [
        f'run {provider.purge_script(ROOTFS_TREE)}',
        f'remove {provider.marker_path(ROOTFS_TREE)}',
        f'run {HOOK_COMMAND}',
    ]
    purge = provider.purge_script(ROOTFS_TREE)
    assert ROOTFS_TREE in purge
    assert f'{ROOTFS_TREE}{provider.SUPERSEDED_SUFFIX}' in purge
    assert f'{ROOTFS_TREE}{provider.UNPACKING_SUFFIX}' in purge
    assert f'{ROOTFS_TREE}{provider.LAYOUT_SUFFIX}' in purge


def test_a_tree_a_replacement_pushed_again_is_left_to_it_and_nothing_is_told_it_is_gone(
    device: Device, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A `--replace` lands the same pin again, and the machine runs on the tree it put there.

    The original's purge would take that tree away and the marker with it,
    and its hook would leave the machine running on deleted files until the
    next `up`. The marker is what every push rewrites, so the purge asks about
    it first and stops.
    """
    said = warnings(monkeypatch)
    props = checked(artifact_provider(), artifact_props())
    landed(device, props)
    original = created(artifact_provider(), props)
    replacement = created(artifact_provider(), props)
    device.log.clear()

    artifact_provider().delete('id', original)

    assert device.files[provider.marker_path(ROOTFS_TREE)].identity == replacement[provider.WRITTEN]
    assert device.log == [f'run {provider.purge_script(ROOTFS_TREE, original[provider.WRITTEN])}']
    assert HOOK_COMMAND not in device.commands
    assert len(said) == 1
    assert ROOTFS_TREE in said[0]


def test_a_tree_still_holding_its_resources_own_push_is_purged_and_its_hook_run(
    device: Device, monkeypatch: pytest.MonkeyPatch
) -> None:
    said = warnings(monkeypatch)
    own = created(artifact_provider(), checked(artifact_provider(), artifact_props()))
    device.log.clear()

    artifact_provider().delete('id', own)

    assert device.log == [
        f'run {provider.purge_script(ROOTFS_TREE, own[provider.WRITTEN])}',
        f'remove {provider.marker_path(ROOTFS_TREE)}',
        f'run {HOOK_COMMAND}',
    ]
    assert said == []


def test_a_restamped_artifact_records_its_markers_write_where_state_holds_none(device: Device) -> None:
    olds = checked(artifact_provider(), artifact_props())
    landed(device, olds)
    rotated = artifact_provider(private_key())

    result = rotated.update('id', olds, checked(rotated, artifact_props()))

    assert result.outs is not None
    assert result.outs[provider.WRITTEN] == device.files[provider.marker_path(ROOTFS_TREE)].identity
    assert not any(SKOPEO in command for command in device.commands)


def test_a_refreshed_artifact_carries_the_push_state_recorded(device: Device) -> None:
    props = checked(artifact_provider(), artifact_props())
    landed(device, props)
    original = created(artifact_provider(), props)
    _ = artifact_provider().create(props)

    refreshed = artifact_provider().read('id', original)

    assert refreshed.outs is not None
    assert refreshed.outs[provider.WRITTEN] == original[provider.WRITTEN]


def marked_tree(directory: Path) -> tuple[Path, str]:
    """A tree on `directory` with a superseded sibling and a marker the shipped transport wrote.

    What it returns is the tree and the marker write's identity.
    """
    tree = directory / 'adguard'
    tree.mkdir()
    _ = (tree / 'bin').write_text('a root filesystem\n')
    Path(f'{tree}{provider.SUPERSEDED_SUFFIX}').mkdir()
    marker = provider.marker_path(str(tree))
    written = asyncio.run(shell_transport().write(marker, f'{ROOTFS_DIGEST}\n'.encode(), mode='0644', owner=None))
    return tree, written


def test_a_purge_through_a_real_shell_leaves_a_tree_whose_marker_another_push_wrote(tmp_path: Path) -> None:
    """The same bytes written again are another write, which is what the purge asks about."""
    tree, original = marked_tree(tmp_path)
    marker = Path(provider.marker_path(str(tree)))
    _ = asyncio.run(shell_transport().write(str(marker), marker.read_bytes(), mode='0644', owner=None))

    assert sh(provider.purge_script(str(tree), original)) == ssh.ReservedStatus.REWRITTEN

    assert (tree / 'bin').exists()
    assert Path(f'{tree}{provider.SUPERSEDED_SUFFIX}').exists()
    assert marker.read_text() == f'{ROOTFS_DIGEST}\n'


@pytest.mark.parametrize('marker', ['own', 'withdrawn'])
def test_a_purge_through_a_real_shell_takes_a_tree_whose_marker_is_its_own_or_gone(tmp_path: Path, marker: str) -> None:
    """A marker is withdrawn only by its own resource's failed hook and by the rollback, both over a tree that is its."""
    tree, written = marked_tree(tmp_path)
    if marker == 'withdrawn':
        Path(provider.marker_path(str(tree))).unlink()

    assert sh(provider.purge_script(str(tree), written)) == 0

    assert not tree.exists()
    assert not Path(f'{tree}{provider.SUPERSEDED_SUFFIX}').exists()


@pytest.mark.parametrize(
    'value',
    ['deadbeef', 'e' * 64, f'sha256:{"E" * 64}', f'sha512:{"e" * 64}'],
    ids=['too short', 'unqualified', 'upper case', 'another algorithm'],
)
def test_a_digest_that_is_not_a_registry_digest_is_refused(value: str) -> None:
    """The marker on the device is compared byte for byte, so the spelling is the pin."""
    result = artifact_provider().check({}, artifact_props(digest=value))

    assert [failure.property for failure in result.failures] == ['digest']


def test_a_relative_tree_is_refused_before_anything_is_pushed() -> None:
    result = artifact_provider().check({}, artifact_props(root='services/roots/adguard'))

    assert [failure.property for failure in result.failures] == ['root']


@pytest.mark.parametrize(
    'value',
    ['alpine', 'installation/adguard'],
    ids=['bare name', 'two components, no host'],
)
def test_a_repository_that_does_not_name_its_registry_is_refused(value: str) -> None:
    """The device resolves the reference, so an unqualified one would be
    resolved against whatever default that device is configured with -- which is
    exactly the decision a pin exists to take away from it."""
    result = artifact_provider().check({}, artifact_props(repository=value))

    assert [failure.property for failure in result.failures] == ['repository']


def test_a_repository_on_a_registry_with_a_port_is_accepted() -> None:
    result = artifact_provider().check({}, artifact_props(repository='registry.invalid:5000/installation/adguard'))

    assert result.failures == []


@pytest.mark.parametrize('kind', [ssh.SYMBOLIC_LINK, 'regular file'])
def test_anything_but_a_tree_where_one_is_declared_is_drift(device: Device, kind: str) -> None:
    """The marker beside it says nothing about what a container would boot.

    A marker naming the declared pin is the state a converged artifact is in,
    so a comparison that asked only whether something is at the path would
    report no change while the path held a link or a file.
    """
    props = artifact_props()
    landed(device, props)
    device.files[ROOTFS_TREE].kind = kind

    assert artifact_provider().diff('id', props, props).changes is True


def test_a_link_where_a_tree_is_declared_fails_the_push_before_a_byte_is_fetched(device: Device) -> None:
    """The pull is the first command and the question is its first act, so the
    device neither downloads an image nor displaces the link with `mv`."""
    device.statuses = {'-L': ssh.ReservedStatus.SYMBOLIC_LINK}

    with pytest.raises(RuntimeError) as raised:
        _ = artifact_provider().create(artifact_props())

    assert ROOTFS_TREE in str(raised.value)
    assert device.commands == [provider.pull_script(ROOTFS_REFERENCE, ROOTFS_TREE)]
    assert provider.marker_path(ROOTFS_TREE) not in device.files, 'nothing claims a tree that was never unpacked'


def test_a_purge_the_device_refused_leaves_the_claim_standing(device: Device) -> None:
    """A delete that could not take the tree away is a delete that failed.

    Returning normally would have the engine drop the resource while the device
    still holds the tree, and the marker beside it is what makes that tree
    legible -- so it stays, and nothing is told the artifact is gone.
    """
    landed(device, artifact_props())
    device.refuse = ('rm -rf',)

    with pytest.raises(RuntimeError) as raised:
        artifact_provider().delete('id', artifact_props())

    assert ROOTFS_TREE in str(raised.value)
    assert provider.marker_path(ROOTFS_TREE) in device.files
    assert HOOK_COMMAND not in device.commands


def test_a_wrong_kind_where_a_tree_is_declared_fails_the_push(device: Device) -> None:
    """`mv` renames a regular file aside as readily as the tree it displaces,
    and the next push's first act deletes what it renamed."""
    device.statuses = {'-d': ssh.ReservedStatus.WRONG_KIND}

    with pytest.raises(RuntimeError) as raised:
        _ = artifact_provider().create(artifact_props())

    assert ROOTFS_TREE in str(raised.value)
    assert ssh.DIRECTORY in str(raised.value), 'a tree is declared here, whatever a file resource would have said'
    assert ssh.REGULAR_FILE not in str(raised.value), 'the remedy it points at is the one that would satisfy it'
    assert device.commands == [provider.pull_script(ROOTFS_REFERENCE, ROOTFS_TREE)]


def test_a_wrong_kind_where_a_tree_is_declared_fails_the_delete(device: Device) -> None:
    """`rm -rf` takes away a regular file, a named pipe or a socket as readily
    as the tree, so the purge asks what is there before it removes anything."""
    landed(device, artifact_props())
    device.statuses = {'-d': ssh.ReservedStatus.WRONG_KIND}

    with pytest.raises(RuntimeError) as raised:
        artifact_provider().delete('id', artifact_props())

    assert ROOTFS_TREE in str(raised.value)
    assert ssh.DIRECTORY in str(raised.value)
    assert provider.marker_path(ROOTFS_TREE) in device.files
    assert HOOK_COMMAND not in device.commands


def test_a_link_where_a_tree_is_declared_fails_the_delete(device: Device) -> None:
    """`rm -rf` takes a link away without following it, so the purge asks first.

    And the marker survives it: the tree is taken away before the claim about
    it, so a delete that stops here leaves a running container's root
    filesystem with the record of where it came from still beside it.
    """
    landed(device, artifact_props())
    device.statuses = {'-L': ssh.ReservedStatus.SYMBOLIC_LINK}

    with pytest.raises(RuntimeError) as raised:
        artifact_provider().delete('id', artifact_props())

    assert ROOTFS_TREE in str(raised.value)
    assert HOOK_COMMAND not in device.commands
    assert provider.marker_path(ROOTFS_TREE) in device.files, 'the claim outlives a delete that failed'


def test_a_marker_a_link_stands_in_for_is_no_marker(device: Device) -> None:
    """The provenance record is this provider's own file, and `read` resolves a link.

    A link at the marker's path pointing at the pinned digest would report the
    artifact converged forever, while the record sits somewhere this provider
    never wrote and its own write refuses to touch. The next moved pin would
    then swap the tree and fail at the marker, leaving a live tree the record
    denies.
    """
    props = artifact_props()
    landed(device, props)
    device.files[provider.marker_path(ROOTFS_TREE)].kind = ssh.SYMBOLIC_LINK

    assert artifact_provider().diff('id', props, props).changes is True
    assert artifact_provider().read('id', props).id is None


def test_a_refresh_reports_a_tree_a_link_stands_in_for_as_gone(device: Device) -> None:
    """A tree of unknown provenance and a path holding something else are one
    answer: there is no artifact here."""
    props = artifact_props()
    landed(device, props)
    device.files[ROOTFS_TREE].kind = ssh.SYMBOLIC_LINK

    assert artifact_provider().read('id', props).id is None


##
## The commands the device runs
##


def test_the_pull_clears_the_last_push_before_it_asks_for_room() -> None:
    """Three siblings can be lying there: the tree the last swap displaced, a
    staging tree an interrupted unpack left, and a layout an interrupted pull
    left. Clearing them first is what keeps a bumped pin from needing room for
    every copy at once."""
    script = provider.pull_script(ROOTFS_REFERENCE, ROOTFS_TREE)
    layout = f'{ROOTFS_TREE}{provider.LAYOUT_SUFFIX}'
    staging = f'{ROOTFS_TREE}{provider.UNPACKING_SUFFIX}'
    superseded = f'{ROOTFS_TREE}{provider.SUPERSEDED_SUFFIX}'

    pull = script.index('skopeo copy')
    (cleared,) = (step.split()[2:] for step in script[:pull].split(' && ') if step.startswith('rm -rf '))

    assert set(cleared) == {layout, staging, superseded}
    assert script.index(f'mkdir -p {layout}') < pull, 'which is also how the directory above the tree gets made'
    # What the pull writes is what the unpack reads.
    written = re.search(r' oci:(\S+)', script)
    assert written is not None
    assert f'--image {written.group(1)} ' in provider.unpack_script(ROOTFS_TREE)


def test_the_unpack_is_two_renames_so_a_half_unpacked_root_never_boots() -> None:
    """A container's root is either the previous tree or the new one.

    What the swap displaced is left beside it: at this point the container is
    still running on those files, because the hook that restarts it has not run
    yet. Clearing them is the next push's first act.
    """
    script = provider.unpack_script(ROOTFS_TREE)
    staging = f'{ROOTFS_TREE}{provider.UNPACKING_SUFFIX}'
    superseded = f'{ROOTFS_TREE}{provider.SUPERSEDED_SUFFIX}'

    unpacked = script.index('umoci raw unpack')
    assert script.index(f'mv {ROOTFS_TREE} {superseded}') > unpacked
    assert script.endswith(f'mv {staging} {ROOTFS_TREE}')
    assert f'rm -rf {ROOTFS_TREE} ' not in script, 'the live tree is renamed, never deleted in place'


def test_the_staging_layout_goes_as_soon_as_the_unpack_has_read_it() -> None:
    """The image is on the device in two forms until this runs, and in one after it."""
    script = provider.unpack_script(ROOTFS_TREE)
    layout = f'{ROOTFS_TREE}{provider.LAYOUT_SUFFIX}'
    staging = f'{ROOTFS_TREE}{provider.UNPACKING_SUFFIX}'

    assert script.index(f'rm -rf {layout}') > script.index('umoci raw unpack')
    assert script.index(f'rm -rf {layout}') < script.index(f'mv {staging} {ROOTFS_TREE}')


def test_a_path_a_shell_would_mangle_is_quoted_in_the_pull_and_the_unpack() -> None:
    """Both commands take the tree's path, so both quote it."""
    pull = provider.pull_script(ROOTFS_REFERENCE, '/data/roots/a tree')
    unpack = provider.unpack_script('/data/roots/a tree')

    layout = f'/data/roots/a tree{provider.LAYOUT_SUFFIX}'
    assert f"'{layout}'" in pull
    assert f"'oci:{layout}:{provider.LAYOUT_TAG}'" in pull
    assert f"'{layout}:{provider.LAYOUT_TAG}'" in unpack
    assert "'/data/roots/a tree'" in unpack


##
## What the engine is handed
##


#: Each resource the module fixture declares, by the class it is: the file
#: declared secret, since a file's marked properties are kept out on request.
DECLARED = {
    'frr-secret': provider.DeviceFile,
    'machines': provider.DeviceDirectory,
    'adguard-rootfs': provider.DeviceArtifact,
}


@pytest.mark.parametrize(('name', 'resource'), DECLARED.items(), ids=list(DECLARED))
def test_every_marked_output_is_kept_out_of_plain_state(stack: Recorder, name: str, resource: type) -> None:
    """The provider echoes its inputs back, so a secret one has to be marked, and a marked one is kept out.

    The properties come off the marker, so there is no list to keep: a
    property is held here from the commit that marks it. The credential is not
    a property of any resource, and nothing about the connection is marked: the
    pin is a public key, and a pin a reviewer can read is worth more than a
    redacted one (`conventions.gateway.HOST_KEY`).
    """
    kept_out = set(stack.options_of(name).additionalSecretOutputs)

    assert marked(resource) <= kept_out, f'{name} leaves {sorted(marked(resource) - kept_out)} in plain state'


def test_some_output_is_marked() -> None:
    """The reading found the marker: with nothing marked, the case above would pass by holding nothing."""
    assert any(marked(resource) for resource in DECLARED.values())


def test_a_file_not_declared_secret_keeps_its_content_readable(stack: Recorder) -> None:
    """Secret on request, and not by default: most of what a device holds is configuration one wants to read."""
    assert list(stack.options_of('frr').additionalSecretOutputs) == []


def test_a_connection_hands_every_resource_its_address_and_its_pin() -> None:
    """Where the device answers, as whom, and which key it must present."""
    connection = provider.Connection(host=HOST, host_key=HOST_KEY)

    assert set(connection.props()) == {*provider.ADDRESS, *provider.PIN}


def test_what_lands_in_state_is_a_provider_with_nothing_in_it() -> None:
    """Every resource stores a pickle of its provider; this one is a name.

    Serialized through the engine's own function, so what is asserted is what a
    `__provider` property would actually hold. A class imported from a module is
    pickled by reference and `__getstate__` returns an empty bag, so state
    carries something inert: identical for every resource, identical across a
    rotation, and holding nothing that a rotation would have to reach into.
    """
    one = serialized(file_provider())
    rotated = serialized(file_provider(private_key()))

    assert file_provider().__getstate__() == {}
    assert one == rotated
    assert PRIVATE_KEY not in one
    assert len(one) < 256


def test_a_provider_that_was_never_configured_has_no_credential_to_dial_with() -> None:
    """The attribute exists only after `configure`, and that is the design.

    A default would not make an unconfigured provider safe; it would make one
    that dials with the wrong key. The plugin configures before the first
    operation, so nothing in production sees this state.
    """
    with pytest.raises(AttributeError):
        _ = provider.DeviceFileProvider().private_key


def test_a_missing_credential_refuses_by_name() -> None:
    """A half-filled configuration stops the run rather than the session."""
    with pytest.raises(ValueError, match=provider.PRIVATE_KEY_CONFIG):
        provider.DeviceFileProvider().configure(
            dynamic.ConfigureRequest(config=dynamic.Config({}, PROJECT)),
        )


@pytest_asyncio.fixture(scope='module', loop_scope='module', autouse=True)
async def stack() -> Recorder:
    """One of each resource, declared the way the gateway's services declare them."""
    connection = provider.Connection(host=HOST, host_key=HOST_KEY)

    monitor = await run_with(Recorder(), stack='physical')
    async with declaring():
        _ = provider.DeviceFile('frr', connection=connection, path=CONFIG_PATH, content=CONFIG, hook=HOOK)
        _ = provider.DeviceFile(
            'frr-secret', connection=connection, path=f'{CONFIG_PATH}.secret', content=CONFIG, secret=True
        )
        _ = provider.DeviceDirectory('machines', connection=connection, path=DIRECTORY_PATH)
        _ = provider.DeviceArtifact(
            'adguard-rootfs',
            connection=connection,
            repository=ROOTFS_REPOSITORY,
            tag=ROOTFS_TAG,
            digest=ROOTFS_DIGEST,
            root=ROOTFS_TREE,
        )
    return monitor


def test_a_declared_file_carries_the_connection_and_the_file_into_one_property_bag(stack: Recorder) -> None:
    """Declaring the resource is also what pickles the provider into state; a
    provider that could not be serialized would fail here rather than at the
    first `pulumi up`."""
    declaration = stack.one('frr')
    typ, inputs = declaration.typ, declaration.inputs

    assert typ == DEVICE_FILE
    assert inputs['host'] == HOST
    assert inputs['host_key'] == HOST_KEY
    assert inputs['path'] == CONFIG_PATH
    assert inputs['content'] == CONFIG
    assert inputs['hook'] == HOOK
    # What the caller declares, and no more: the credential is the provider's,
    # and the two stamps are added by `check` in the plugin's process.
    assert 'private_key' not in inputs
    assert SESSION not in inputs
    assert PROVIDER_VERSION not in inputs


def test_a_declared_directory_carries_a_shape_and_nothing_about_its_contents(stack: Recorder) -> None:
    """A resource kind of its own, so a preview shows a directory as a directory.

    The mode a caller leaves out is the one a directory has to have to be entered
    at all, and the contents are the caller's business rather than an input.
    """
    declaration = stack.one('machines')
    typ, inputs = declaration.typ, declaration.inputs

    assert typ == DEVICE_DIRECTORY
    assert inputs['path'] == DIRECTORY_PATH
    assert int(inputs['mode'], 8) & 0o100, 'a mode the directory can be entered with'
    assert 'content' not in inputs


def test_a_declared_artifact_carries_its_pin_and_never_its_bytes(stack: Recorder) -> None:
    declaration = stack.one('adguard-rootfs')
    typ, inputs = declaration.typ, declaration.inputs

    assert typ == DEVICE_ARTIFACT
    assert inputs['repository'] == ROOTFS_REPOSITORY
    assert inputs['tag'] == ROOTFS_TAG
    assert inputs['digest'] == ROOTFS_DIGEST
    assert inputs['root'] == ROOTFS_TREE
    assert 'content' not in inputs


##
## The transport itself
##


@final
class Connection:
    """An `ssh.Runner` that answers from a script and remembers what it was asked."""

    def __init__(self, *answers: asyncssh.SSHCompletedProcess) -> None:
        self.answers: list[asyncssh.SSHCompletedProcess] = list(answers)
        self.commands: list[str] = []
        self.inputs: list[bytes] = []

    async def run(
        self,
        command: str,
        *,
        input: bytes,  # noqa: A002 -- asyncssh's parameter name
        encoding: None,
        check: bool,
        timeout: float,
    ) -> asyncssh.SSHCompletedProcess:
        assert encoding is None, 'the channel has to stay in bytes: a payload is not text'
        assert check is False, 'the transport reads exit statuses itself'
        assert timeout > 0
        self.commands.append(command)
        self.inputs.append(input)
        return self.answers.pop(0)


def answer(*, exit_status: int | None = 0, stdout: bytes = b'', stderr: bytes = b'') -> asyncssh.SSHCompletedProcess:
    return asyncssh.SSHCompletedProcess(exit_status=exit_status, stdout=stdout, stderr=stderr)


def transport(*answers: asyncssh.SSHCompletedProcess) -> tuple[ssh.SshTransport, Connection]:
    connection = Connection(*answers)
    return ssh.SshTransport(connection), connection


def test_the_pin_matches_the_device_at_whatever_address_the_session_dials() -> None:
    """One key, no host name in front of it — so the address may change.

    The pin is a bare `ssh-ed25519 <blob>` line rather than a `known_hosts`
    entry, and a matcher given a parsed key applies it to whatever host it is
    asked about. That is what lets the same configured value serve a session
    dialed at the device's overlay address and one dialed at a LAN address
    during first bring-up (`stacks/physical.py`, `gatewayBootstrapHost`, which
    is a literal address and never a name): the device presents the same key
    either way, and nothing in the pin disagrees.
    """
    lan = '192.0.2.1'

    over_overlay, _, _, _, _, _, _ = match_known_hosts(ssh.pinned_host_keys(HOST_KEY), HOST, HOST, 22)
    over_lan, _, _, _, _, _, _ = match_known_hosts(ssh.pinned_host_keys(HOST_KEY), lan, lan, 22)

    exported = [
        [key.export_public_key('openssh').decode().strip() for key in keys] for keys in (over_overlay, over_lan)
    ]
    assert exported == [[HOST_KEY], [HOST_KEY]]


def test_nothing_may_vouch_for_a_substitute_key() -> None:
    """Empty authority and revocation lists are the point, not an omission."""
    _, authorities, revoked, *certificates = match_known_hosts(ssh.pinned_host_keys(HOST_KEY), HOST, HOST, 22)

    assert list(authorities) == []
    assert list(revoked) == []
    assert [list(entry) for entry in certificates] == [[], [], [], []]


def test_an_absent_pin_refuses_to_open_a_session() -> None:
    with pytest.raises(RuntimeError, match='host key'):
        _ = ssh.pinned_host_keys('   ')


def test_a_pin_that_is_not_a_public_key_refuses_to_open_a_session() -> None:
    with pytest.raises(RuntimeError) as refused:
        _ = ssh.pinned_host_keys('ssh-ed25519 not-really-a-key')

    assert isinstance(refused.value.__cause__, asyncssh.KeyImportError)


def test_a_client_credential_that_is_not_a_key_is_refused_before_the_handshake() -> None:
    with pytest.raises(RuntimeError) as refused:
        _ = ssh.client_credential('-----BEGIN OPENSSH PRIVATE KEY-----\nnope\n')

    assert isinstance(refused.value.__cause__, asyncssh.KeyImportError)


#: What a write's closing `stat` prints, as a session hands it back.
WRITTEN_ANSWER = b'1234 1700000000\n'


def test_a_write_is_staged_and_moved_into_place() -> None:
    """An interrupted write leaves the previous file whole.

    The bytes, the mode and the owner all land on a staged file beside the
    path, and only after the last of them is the staged file moved over it.
    What the write returns is what the `stat` after the move printed.
    """
    device, connection = transport(answer(stdout=WRITTEN_ANSWER))
    path = '/data/frr/frr.conf'
    staged = f'{path}{ssh.STAGING_SUFFIX}'

    written = asyncio.run(device.write(path, b'hello', mode='0640', owner='root:root'))

    (command,) = connection.commands
    steps = command.split(' && ')
    landing = [index for index, step in enumerate(steps) if step.split()[-1] == staged]
    (moved,) = [index for index, step in enumerate(steps) if step.startswith('mv ')]
    assert [steps[index].split()[0] for index in landing] == ['cat', 'chmod', 'chown']
    assert steps[moved].split()[-2:] == [staged, path]
    assert max(landing) < moved
    assert connection.inputs == [b'hello']
    assert written == '1234 1700000000'


def test_a_write_whose_identity_cannot_be_read_is_a_fault() -> None:
    """An identity nobody can compare is no identity: the delete would leave the file for good."""
    device, _ = transport(answer(stdout=b'stat: missing operand\n'))

    with pytest.raises(RuntimeError, match='missing operand'):
        _ = asyncio.run(device.write('/data/x', b'hello', mode='0644', owner=None))


def test_a_remove_whose_write_was_replaced_says_so_rather_than_failing() -> None:
    device, _ = transport(answer(exit_status=ssh.ReservedStatus.REWRITTEN))

    with pytest.raises(ssh.RewrittenAtPath):
        asyncio.run(device.remove('/data/x', written='1234 1700000000'))


def test_a_remove_that_actually_failed_is_a_fault() -> None:
    """No later check refuses it, and a file's delete takes another write for done."""
    device, _ = transport(answer(exit_status=1, stderr=b'Read-only file system'))

    with pytest.raises(RuntimeError, match='Read-only file system') as refused:
        asyncio.run(device.remove('/data/x', written='1234 1700000000'))

    assert not isinstance(refused.value, ssh.RewrittenAtPath)


def test_a_write_with_no_declared_owner_leaves_ownership_alone() -> None:
    device, connection = transport(answer(stdout=WRITTEN_ANSWER))

    asyncio.run(device.write('/data/x', b'hello', mode='0644', owner=None))

    assert 'chown' not in connection.commands[0]


def test_an_absent_file_reads_as_absent_rather_than_as_a_fault() -> None:
    """`cat` exits 1 both for a missing file and an unreadable one; only one of
    those is a resource to create, so the shell distinguishes them itself."""
    device, _ = transport(answer(exit_status=ssh.ReservedStatus.ABSENT))

    assert asyncio.run(device.read('/data/frr/frr.conf')) is None


def test_a_read_that_actually_failed_is_a_fault() -> None:
    device, _ = transport(answer(exit_status=1, stderr=b'Permission denied'))

    with pytest.raises(RuntimeError, match='Permission denied'):
        _ = asyncio.run(device.read('/data/frr/frr.conf'))


def test_a_stat_is_read_as_owner_group_mode_size_identity_and_kind() -> None:
    device, _ = transport(answer(stdout=b'root staff 640 12 1234 1700000000 regular empty file\n'))

    assert asyncio.run(device.stat('/data/x')) == ssh.FileStat(
        owner='root', group='staff', mode='640', size=12, identity='1234 1700000000', kind='regular empty file'
    )


def test_the_kind_takes_the_rest_of_the_line_because_it_is_the_field_with_spaces() -> None:
    """`%F` says `regular empty file`, and a split into fixed fields would lose it."""
    device, _ = transport(answer(stdout=b'root root 755 4096 1234 1700000000 directory\n'))
    stat = asyncio.run(device.stat('/data/custom/dpkg'))

    assert stat is not None
    assert stat.kind == ssh.DIRECTORY
    assert stat.is_directory


def test_an_unreadable_stat_is_a_fault_rather_than_a_guess() -> None:
    device, _ = transport(answer(stdout=b'root\n'))

    with pytest.raises(RuntimeError, match='/data/x'):
        _ = asyncio.run(device.stat('/data/x'))


def test_a_command_killed_by_a_signal_reports_a_failure() -> None:
    """A signaled process has no exit status; reading that as success is the
    one wrong answer available."""
    device, _ = transport(answer(exit_status=None))

    assert asyncio.run(device.run('true')).ok is False


def test_modes_written_two_ways_compare_equal() -> None:
    assert ssh.same_mode('0644', '644')
    assert not ssh.same_mode('0644', '0640')
    assert not ssh.same_mode('rw-', 'rwx')


def test_ownership_is_compared_only_as_far_as_it_was_declared() -> None:
    stat = ssh.FileStat(owner='root', group='staff', mode='0644', size=0, identity='1 1', kind='regular file')

    assert ssh.same_owner(None, stat)
    assert ssh.same_owner('root', stat)
    assert not ssh.same_owner('root:root', stat)
    assert ssh.same_owner('root:staff', stat)


##
## What a declared path is, and the statuses the scripts speak
##


#: Spellings `check` admits, each the device's own single name for one place.
DECLARED_PATHS = ('/data', CONFIG_PATH, DIRECTORY_PATH, ROOTFS_TREE)
#: Spellings it refuses, each rule of the grammar broken by at least one.
REFUSED_PATHS = (
    'data/frr',
    f'{CONFIG_PATH}/',
    '/data//frr/frr.conf',
    '/data/frr/../frr/frr.conf',
    '//data/frr',
    paths.ROOT,
    '//',
    '/.',
    '/..',
)


@pytest.mark.parametrize('path', DECLARED_PATHS)
def test_a_path_the_checker_admits_is_one_the_transport_can_take_apart(path: str) -> None:
    """One grammar, asked by both ends.

    `check` decides what a declared path is and the transport builds its
    `mkdir -p` from the parent of one, so the parent of an admitted path has to
    be absolute and canonical -- the directory a write creates is then the one
    the declared path sits in and no other spelling of it. It need not be a
    path a resource may declare: `/data` sits in the root, and `mkdir -p /` is
    a no-op rather than a declaration.
    """
    assert file_provider().check({}, file_props(path=path)).failures == []
    assert paths.parent(path).startswith(paths.ROOT)
    assert paths.parent(path) == paths.canonical(paths.parent(path))


@pytest.mark.parametrize('path', REFUSED_PATHS)
def test_a_path_the_checker_refuses_has_no_parent_for_the_transport_to_use(path: str) -> None:
    """The two ends refuse the same spellings, because there is one of them.

    A second derivation would answer anyway: `/data/frr/` names `/data/frr` to a
    `rpartition`, so a spelling that stopped being admitted -- or started being
    -- would reach the device as a directory nobody declared, and nothing would
    fail.
    """
    assert [failure.property for failure in file_provider().check({}, file_props(path=path)).failures] == ['path']
    with pytest.raises(RuntimeError, match=re.escape(repr(path))):
        _ = paths.parent(path)


def test_the_device_root_is_a_parent_and_never_a_declaration() -> None:
    """`/` is the one canonical spelling that no resource may name.

    Every operation these resources have would be destructive or meaningless
    there -- `chmod` on the root, a staged file moved over it, a delete of it --
    while a write to `/data` still has to make the root's own `mkdir -p` a
    no-op. So the grammar refuses it as a declaration and answers it as a
    parent.
    """
    for check in (
        file_provider().check({}, file_props(path=paths.ROOT)),
        directory_provider().check({}, directory_props(path=paths.ROOT)),
        artifact_provider().check({}, artifact_props(root=paths.ROOT)),
    ):
        assert len(check.failures) == 1

    # Every spelling of it, refused for being the root rather than told to
    # declare the root instead: the question is asked of the canonical form, so
    # a path that normalizes to `/` never reaches the advice about spelling.
    for spelling in (paths.ROOT, '//', '/.', '/..'):
        refused = paths.refusal(spelling)
        assert refused is not None, spelling
        assert repr(paths.ROOT) not in refused, spelling

    assert paths.parent('/data') == paths.ROOT


def test_a_write_to_a_path_the_checker_would_refuse_reaches_no_device() -> None:
    """The transport asks the grammar rather than carrying a spelling of its own."""
    device, connection = transport(answer())

    with pytest.raises(RuntimeError, match=f'{CONFIG_PATH}/'):
        asyncio.run(device.write(f'{CONFIG_PATH}/', b'hello', mode='0644', owner=None))

    assert connection.commands == []


def test_a_doubled_leading_slash_is_the_single_root_this_device_reads() -> None:
    """POSIX leaves `//` to the implementation; Linux reads it as one slash.

    So the canonical spelling has one, `//data/frr` is refused as a second
    spelling of a place already named, and that is the line to revisit for a
    device that reads `//` as a root of its own.
    """
    assert paths.canonical('//data/frr') == '/data/frr'
    assert paths.refusal('//data/frr') is not None


def test_every_reserved_status_is_drawn_from_the_range_the_class_states() -> None:
    """The range is what keeps a fourth answer from colliding with a real one.

    Below it are the statuses commands exit for their own failures; from 126 up
    is the shell's own band -- a command it could not find, a file it could not
    execute, and the 128 + signal a killed process reports. A member is a
    number no session can produce for a reason of its own.
    """
    available = ssh.ReservedStatus.available()

    assert [status for status in ssh.ReservedStatus if status not in available] == []
    assert len({status.value for status in ssh.ReservedStatus}) == len(list(ssh.ReservedStatus))
    assert [status for status in (0, 1, 2, 126, 127, 128, 137, 255) if status in available] == []


def test_a_status_outside_the_range_cannot_be_declared() -> None:
    """The range is a rule the class keeps, not one a test remembers for it."""
    with pytest.raises(ValueError):
        ssh.ReservedStatus.__init__(ssh.ReservedStatus.ABSENT, 200)


def test_a_reserved_status_renders_as_the_number_a_script_exits() -> None:
    """The scripts are text, and a member has to spell itself as its own value."""
    for member in ssh.ReservedStatus:
        assert f'exit {member}' == f'exit {member.value}'
