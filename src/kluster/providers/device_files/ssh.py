"""The transport the gateway provider writes through: SSH to one pinned device.

The device is a router reached over a management overlay, so its host key is
**pinned**: the trusted-key list is built from the key the caller declared and
from nothing else. `asyncssh` reads `~/.ssh/known_hosts` when `known_hosts` is
left at its default and validates nothing at all when it is `None`; neither is
ever constructed here, because a first contact that accepts whatever answers
would hand an interposer root on the router.

`known_hosts` is not the only trust a client takes from its home directory.
Left at its default, `x509_trusted_certs` accepts an X.509 host certificate
issued by any authority in `~/.ssh/ca-bundle.crt` or `~/.ssh/crt/`, and that
check never consults the pinned keys, so a server holding such a certificate
opens a session whatever the pin says. `x509_trusted_certs=None` switches X.509
host certificates off altogether: the client offers no X.509 host-key format
and neither location is read for trust. A server holding a certificate then
either presents its bare key, which the pin refuses like any other, or shares
no host-key format with the client and fails the key exchange before presenting
anything, which is refused naming the formats.

The same reasoning switches off the `ssh-agent` (`agent_path=None`) and the
OpenSSH client configuration (`config=None`), so the session a
continuous-integration runner opens is the session a workstation opens.

The pin is passed as a *parsed key object*. Handing `known_hosts` a bare
`ssh-ed25519 AAAA…` string does not pin anything: asyncssh treats a string in
that position as the name of a file to read, and the connection fails with a
`FileNotFoundError` naming the key.

The surface is deliberately six verbs -- read a file, stat a path, read a
regular file with its stat, write a file, remove a file, run a command.
Everything the provider does is one of those, so a test double is a dictionary
of files and a list of commands rather than a shell emulator. The verbs are
shell one-liners over an exec channel rather than SFTP: UniFi OS is not
guaranteed to offer the SFTP subsystem, while a shell is the one thing an SSH
server on such a device always has.

**The shell that runs them is the login shell of the session's user.** An SSH
server hands an exec channel's command to that shell as `<shell> -c <command>`,
and every verb is one such command, `run` and a resource's hook included. On
the gateway that shell is root's `/bin/bash`, while the device's `/bin/sh` is
dash (physical/gateway.md §1, "The device's shells"). So a command sent here
runs under bash, and a script it executes runs under the interpreter the
script names: the gateway's `#!/bin/sh` scripts run under dash.

The suite runs these commands as `['/bin/sh', '-c', …]`, under the host's
`/bin/sh`. On CI's Ubuntu runners that is dash, the stricter of the two: it
refuses the bashisms bash accepts, so a command that passes there leans on
nothing only bash has. On a workstation whose `/bin/sh` is bash, as on Arch, it
is the device's shell itself, started as `sh` and so in its POSIX mode.

Writes are staged: the bytes land in a sibling temporary file, take their mode
and ownership there, and are moved into place with `mv`, which is atomic within a
filesystem. A write interrupted halfway therefore leaves the previous file intact
and a stale temporary beside it, which the next write overwrites.

**The two verbs that change the device refuse to act on what they were not
given.** Both ask the same two questions first: a symbolic link at the path is
refused rather than replaced or written through (`symlink_test`), and anything
else that is not a regular file is refused rather than written into or deleted
(`regular_file_test`). Without them a write moves its staged file *inside* a
directory at the path and reports success, and a remove deletes a named pipe or
a socket somebody else put there. `stat` answers about the path itself rather
than through it, which is how a caller learns what is there before it asks for
either.

**A remove takes away only the write it was given.** Every write ends by
reporting what `stat -c '%i %Z'` prints for the path -- the file number and
status-change time of what its rename put there (`IDENTITY_FORMAT`) -- and a
remove handed that identity asks a third question before `rm -f`: whether the
file at the path is still that write (`identity_test`). One that is not is
left where it is (`RewrittenAtPath`). Neither half is derived from the bytes,
so a second write of the same content is a second identity: the staged file is
made while the file it displaces still exists, so the two never share a file
number.
"""

from __future__ import annotations

import shlex
from dataclasses import dataclass, field
from enum import IntEnum, unique
from typing import Annotated, Protocol, cast, final

import asyncssh
from asyncssh.known_hosts import KnownHostsArg

from kluster.lib.secret import Secret
from kluster.providers.device_files import paths

__all__ = (
    'DEFAULT_TIMEOUT',
    'DIRECTORY',
    'IDENTITY_FORMAT',
    'KEEPALIVE_COUNT',
    'KEEPALIVE_INTERVAL',
    'REGULAR_EMPTY_FILE',
    'REGULAR_FILE',
    'SYMBOLIC_LINK',
    'CommandResult',
    'Device',
    'FileStat',
    'HeldFile',
    'ReservedStatus',
    'RewrittenAtPath',
    'Runner',
    'SshTransport',
    'Transport',
    'client_credential',
    'command_failure',
    'connect',
    'directory_test',
    'identity_test',
    'pinned_host_keys',
    'regular_file_test',
    'same_mode',
    'same_owner',
    'symlink_refusal',
    'symlink_test',
    'wrong_kind_refusal',
)

#: How long a single command or the handshake may take. Long enough for the
#: device's own `skopeo copy` to download a root filesystem image and for
#: `umoci` to write it out, each of which is one command; short enough that a
#: command that never ends fails its resource instead of hanging the deployment.
DEFAULT_TIMEOUT = 600.0

#: After how many seconds without a word `asyncssh` asks the device whether it is
#: there, and how many such questions may go unanswered before it closes the
#: connection. The server answers them beside a command that runs, however long
#: that takes.
#:
#: A silence ends in some two minutes, the time that Linux gives a dial that
#: nobody answers (tcp(7), `tcp_syn_retries`), so a device that goes away under
#: an operation is given up as one that was not there to begin with. A cut of the
#: path is outlived for about half of that, since a connection is heard again
#: only at TCP's next retry, and those come ever further apart. The cut that a
#: restart of the machine that carries the overlay makes is one of seconds
#: (physical/gateway.md §1.1).
KEEPALIVE_INTERVAL = 5.0
KEEPALIVE_COUNT = 24

#: The sentence of an operation that lost its connection.
_CONNECTION_LOST = (
    'the connection to the device was lost before the command answered; whether it took effect is not known'
)

#: The words `stat`'s `%F` gives for the kinds a caller here asks about. A
#: resource compares them because existence alone does not say what is at a
#: path. A file with nothing in it is `regular empty file` rather than
#: `regular file`, so both words mean the one kind.
DIRECTORY = 'directory'
SYMBOLIC_LINK = 'symbolic link'
REGULAR_FILE = 'regular file'
REGULAR_EMPTY_FILE = 'regular empty file'

#: The suffix a staged write uses before it is moved into place. Its name is
#: spelled out for the reason `provider.py` gives for its own suffixes: a
#: provider imports no `conventions`, and an input nobody varies is not worth
#: carrying on every resource.
STAGING_SUFFIX = '.kluster-staged'

#: What a write records of what it put at a path, as `stat -c` spells it: the
#: file number and the status-change time, in whole seconds. Every `stat -c`
#: has both. The file number alone is not enough, since a number freed by one
#: write can be handed to a later one; the status-change time is the kernel's
#: to set, and no tool sets it to a value of its choosing, as `touch -d` does a
#: modification time.
IDENTITY_FORMAT = '%i %Z'


@unique
class ReservedStatus(IntEnum):
    """The exit statuses this module speaks, for answers a shell has none for.

    **Membership**: a script here exits one of these when the shell has no
    status that means what happened, and the caller has to tell that answer
    apart from a command's own failure. Anything a command already reports for
    itself stays the command's, message and all.

    **Range**: `available`, and every member is drawn from it. Statuses below it
    are what commands exit for their own failures, and the band from 126 up is
    the shell's own -- `command not found`, a file that cannot be executed, and
    the 128 + signal a killed process reports. A member outside the range would
    collide with an answer the session did not mean, which is why adding a
    member is a change to this class rather than a new name beside it.
    """

    #: There is no such path. `cat` and `stat` both exit 1 for an absent file
    #: *and* for one that cannot be read, and those two are not the same
    #: answer: the first is a resource to create, the second is a fault to
    #: report.
    ABSENT = 42
    #: This directory has something in it, which `rmdir` reports with the same
    #: status as a directory it may not touch, in whatever language the session
    #: speaks.
    NOT_EMPTY = 43
    #: A symbolic link is at this path, which no command reports with a status
    #: of its own: the ones that would converge it follow it, and `rmdir`
    #: refuses it with the status it gives everything else.
    SYMBOLIC_LINK = 44
    #: Something of another kind is at this path -- a directory where a file is
    #: declared, most of all. `mv -f` moves the staged file *into* a directory
    #: and reports success, so this is the one wrong kind no command complains
    #: about.
    WRONG_KIND = 45
    #: The file at this path is not the write the caller recorded: its
    #: `IDENTITY_FORMAT` answer differs. `rm -f` removes whatever is there,
    #: and a replacement that wrote the same path again is the one it would
    #: remove.
    REWRITTEN = 46

    def __init__(self, status: int) -> None:
        if status not in self.available():
            raise ValueError(f'{status} is outside the range this class reserves ({self.available()})')

    @classmethod
    def available(cls) -> range:
        """The statuses a member may be drawn from, and the whole of it."""
        return range(42, 64)


@final
class RewrittenAtPath(RuntimeError):
    """Another write than the one recorded stands at a path, so the remove left it.

    The case it answers is a replacement the engine orders create-first, under
    `--replace` say: the new resource writes the path again and the original's
    delete follows. What stands there is the new resource's, and the original
    has nothing left to remove. `written` is the identity the caller recorded.
    """

    def __init__(self, path: str, written: str) -> None:
        super().__init__(f'leaving {path}: it holds another write than the one recorded ({written})')


@final
@dataclass(frozen=True)
class Device:
    """Everything needed to open a session to one device, and nothing else.

    `host_key` is the device's public key in `authorized_keys` form
    (`ssh-ed25519 AAAA…`, no host name in front of it) and `private_key` is the
    client credential in PEM or OpenSSH form. Both are plain strings because they
    arrive from resource inputs, and neither has a default: an unset credential
    must fail to build a device rather than quietly fall back on whatever the
    runner's home directory holds.

    Only `private_key` is kept out of the repr. A host key is a public key --
    printing it is how a mismatch is diagnosed -- and everything else here is
    an address; the client credential is the one field a `%r` must not spend.
    """

    host: str
    username: str
    private_key: Annotated[str, Secret] = field(repr=False, compare=False)
    host_key: str
    port: int = 22


@final
@dataclass(frozen=True)
class FileStat:
    """What the device says about a path that exists.

    `kind` is `stat`'s own description of it -- `directory`, `regular file`,
    `symbolic link` -- because existence alone does not say what is there, and a
    resource that declares a directory has to be able to tell one from a file
    somebody left at the same path. `stat` is asked about the path itself
    rather than through it, so a link is reported as a link. `identity` is
    what `IDENTITY_FORMAT` prints for it, the form a write returns.
    """

    owner: str
    group: str
    mode: str
    size: int
    identity: str
    kind: str

    @property
    def is_directory(self) -> bool:
        return self.kind == DIRECTORY

    @property
    def is_regular_file(self) -> bool:
        return self.kind in (REGULAR_FILE, REGULAR_EMPTY_FILE)


@final
@dataclass(frozen=True)
class HeldFile:
    """A regular file as the device holds it: what `stat` says of it, and its bytes."""

    stat: FileStat
    data: Annotated[bytes, Secret] = field(repr=False, compare=False)


@final
@dataclass(frozen=True)
class CommandResult:
    """The outcome of one command, whatever its exit status."""

    exit_status: int
    stdout: Annotated[bytes, Secret] = field(repr=False, compare=False)
    stderr: str

    @property
    def ok(self) -> bool:
        return self.exit_status == 0

    @property
    def text(self) -> str:
        return self.stdout.decode(errors='replace')


class Transport(Protocol):
    """The device as the provider sees it.

    A transport is one operation's, and nothing here is stateful across calls:
    what an implementation holds open behind it is its own business.
    """

    async def read(self, path: str) -> bytes | None:
        """The file's bytes, or `None` if there is no such file."""
        ...

    async def stat(self, path: str) -> FileStat | None:
        """What the path is and whose it is, or `None` if there is no such path."""
        ...

    async def file(self, path: str, *, beside: str | None = None) -> HeldFile | None:
        """The regular file at `path` itself, or `None` where there is none.

        A symbolic link is none, whatever it points at, and so is anything else
        that is not a regular file. Given `beside`, a directory that has to
        stand on its own path for the file to mean anything, `None` is the
        answer too where that path holds no directory or a link to one.
        """
        ...

    async def write(self, path: str, data: bytes, *, mode: str, owner: str | None) -> str:
        """Put `data` at `path`, creating parent directories, atomically.

        What it returns is the identity of the file it put there
        (`IDENTITY_FORMAT`), which a later `remove` is handed so as to take
        away this write and no other.

        A symbolic link at `path` is refused (`symlink_refusal`), and so is
        anything else that is not a regular file (`wrong_kind_refusal`);
        nothing is written either way.
        """
        ...

    async def remove(self, path: str, *, written: str | None = None) -> None:
        """Delete `path`. Removing what is not there is not an error.

        A symbolic link at `path` is refused (`symlink_refusal`), and so is
        anything else that is not a regular file (`wrong_kind_refusal`); both
        stay where they are. Given `written`, a regular file whose identity is
        another raises `RewrittenAtPath` and stays too.
        """
        ...

    async def run(self, command: str) -> CommandResult:
        """Run a command through the session user's login shell and report how it went."""
        ...


def pinned_host_keys(host_key: str) -> KnownHostsArg:
    """The trusted-key lists that accept exactly the declared key.

    asyncssh reads this tuple as (trusted host keys, trusted certificate
    authorities, revoked keys) followed by four X.509 sequences. Everything but
    the first list is empty, which is the whole point: no authority may vouch
    for a substitute key, and no certificate stands in for one.
    """
    text = host_key.strip()
    if not text:
        raise RuntimeError('no host key was pinned, and an unpinned session is not opened')
    try:
        key = asyncssh.import_public_key(text)
    except asyncssh.KeyImportError as exc:
        raise RuntimeError(f'the pinned host key is not a public key: {exc}') from exc
    return ([key], [], [], [], [], [], [])


def client_credential(private_key: str) -> asyncssh.SSHKey:
    """The client key the session authenticates with."""
    try:
        return asyncssh.import_private_key(private_key)
    except asyncssh.KeyImportError as exc:
        raise RuntimeError(f'the client private key could not be read: {exc}') from exc


class Runner(Protocol):
    """What the transport uses of an asyncssh connection, named so a test can stand in."""

    def is_closed(self) -> bool: ...

    async def run(
        self,
        command: str,
        *,
        input: bytes,  # noqa: A002 -- asyncssh's parameter name
        encoding: None,
        check: bool,
        timeout: float,
    ) -> asyncssh.SSHCompletedProcess: ...


@final
class SshTransport:
    """`Transport` over one live connection."""

    def __init__(self, connection: Runner, *, timeout: float = DEFAULT_TIMEOUT) -> None:
        self._connection: Runner = connection
        self._timeout: float = timeout

    async def read(self, path: str) -> bytes | None:
        quoted = shlex.quote(path)
        result = await self._sh(f'if [ ! -f {quoted} ]; then exit {ReservedStatus.ABSENT}; fi; cat {quoted}')
        if result.exit_status == ReservedStatus.ABSENT:
            return None
        _check(f'read {path}', result)
        return result.stdout

    async def stat(self, path: str) -> FileStat | None:
        quoted = shlex.quote(path)
        result = await self._sh(f'if [ ! -e {quoted} ]; then exit {ReservedStatus.ABSENT}; fi; {_stat_command(path)}')
        if result.exit_status == ReservedStatus.ABSENT:
            return None
        _check(f'stat {path}', result)
        return _file_stat(path, result.text)

    async def file(self, path: str, *, beside: str | None = None) -> HeldFile | None:
        """`stat` and `read` in one command, so that both answers cost what one does.

        The script asks about links and kinds before it touches the content:
        `cat` follows a link, and would send the bytes of a file nobody
        declared, or fail on one it may not read.
        """
        quoted = shlex.quote(path)
        script = [
            f'if [ -L {quoted} ] || [ ! -f {quoted} ]; then exit {ReservedStatus.ABSENT}; fi',
            f'{_stat_command(path)} && cat {quoted}',
        ]
        if beside is not None:
            directory = shlex.quote(beside)
            script.insert(0, f'if [ -L {directory} ] || [ ! -d {directory} ]; then exit {ReservedStatus.ABSENT}; fi')
        result = await self._sh('; '.join(script))
        if result.exit_status == ReservedStatus.ABSENT:
            return None
        _check(f'read {path}', result)
        # `stat` prints one line, and no field of it can hold a line break.
        line, _, data = result.stdout.partition(b'\n')
        return HeldFile(stat=_file_stat(path, line.decode(errors='replace')), data=data)

    async def write(self, path: str, data: bytes, *, mode: str, owner: str | None) -> str:
        """The staged write, refusing whatever the declaration did not name.

        Both refusals are the script's first acts, in the same shell run as the
        `mv` they guard, because `mv -f` is silent about everything it should
        not do: it moves the staged file *into* a directory or a link that
        points at one, and *over* a link that points at a file. The parent it
        creates is the one `paths` gives, so the directory made is the one the
        declared path sits in and no other spelling of it.

        Its last act is the `stat` whose answer it returns, in the same run, so
        the identity is that of the file the `mv` put in place.
        """
        staged = shlex.quote(f'{path}{STAGING_SUFFIX}')
        script = [
            symlink_test(path),
            regular_file_test(path),
            f'mkdir -p {shlex.quote(paths.parent(path))}',
            # Nothing to read means nothing to wait for: `asyncssh` sends its end
            # of file with the input it writes, so `cat` on an empty input would
            # block for as long as the session stays open.
            f'cat > {staged}' if data else f': > {staged}',
            f'chmod {shlex.quote(mode)} {staged}',
        ]
        if owner:
            script.append(f'chown {shlex.quote(owner)} {staged}')
        script.append(f'mv -f {staged} {shlex.quote(path)}')
        script.append(f"stat -c '{IDENTITY_FORMAT}' {shlex.quote(path)}")
        result = await self._sh(' && '.join(script), stdin=data)
        if result.exit_status == ReservedStatus.SYMBOLIC_LINK:
            raise RuntimeError(symlink_refusal(path))
        if result.exit_status == ReservedStatus.WRONG_KIND:
            raise RuntimeError(wrong_kind_refusal(path, REGULAR_FILE, 'write'))
        _check(f'write {path}', result)
        identity = result.text.strip()
        number, _, changed = identity.partition(' ')
        if not (number.isdigit() and changed.isdigit()):
            raise RuntimeError(f'`write {path}` exited {result.exit_status}: unreadable identity: {result.text!r}')
        return identity

    async def remove(self, path: str, *, written: str | None = None) -> None:
        """The delete, refusing whatever the declaration did not name.

        `rm -f` takes away a link, a named pipe, a socket or a device node
        without a word -- it complains only about a directory. So the delete
        asks the same two questions the write asks, and a resource that
        declared a file never removes something that is not one. Given the
        identity a write returned, it asks a third (`identity_test`), and a
        file that a later write put at the path stays.
        """
        tests = [symlink_test(path), regular_file_test(path)]
        if written is not None:
            tests.append(identity_test(path, written))
        result = await self._sh(' && '.join([*tests, f'rm -f {shlex.quote(path)}']))
        if result.exit_status == ReservedStatus.SYMBOLIC_LINK:
            raise RuntimeError(symlink_refusal(path))
        if result.exit_status == ReservedStatus.WRONG_KIND:
            raise RuntimeError(wrong_kind_refusal(path, REGULAR_FILE, 'remove'))
        if result.exit_status == ReservedStatus.REWRITTEN and written is not None:
            raise RewrittenAtPath(path, written)
        _check(f'remove {path}', result)

    async def run(self, command: str) -> CommandResult:
        return await self._sh(command)

    async def _sh(self, command: str, *, stdin: bytes | None = None) -> CommandResult:
        # `encoding=None` keeps stdout bytes: an artifact marker is text but a
        # payload is not, and one channel serves both.
        try:
            completed = await self._connection.run(
                command,
                input=stdin if stdin is not None else b'',
                encoding=None,
                check=False,
                timeout=self._timeout,
            )
        except asyncssh.TimeoutError as exc:
            # Whose own text is empty.
            raise TimeoutError(
                f'the command did not answer within {self._timeout:g} s; whether it took effect is not known'
            ) from exc
        except asyncssh.Error as exc:
            if self._connection.is_closed():
                raise RuntimeError(_CONNECTION_LOST) from exc
            raise
        if completed.exit_status is None:
            # A command that was under way when the connection closed comes
            # back without a status and without an exception.
            raise RuntimeError(_CONNECTION_LOST)
        stdout = cast('bytes | None', completed.stdout) or b''
        stderr = cast('bytes | None', completed.stderr) or b''
        return CommandResult(exit_status=completed.exit_status, stdout=stdout, stderr=stderr.decode(errors='replace'))


async def connect(device: Device) -> asyncssh.SSHClientConnection:
    """Open one connection to one device, refusing anything but the pinned key.

    The caller closes it.
    """
    known_hosts = pinned_host_keys(device.host_key)
    client_key = client_credential(device.private_key)
    try:
        return await asyncssh.connect(
            device.host,
            port=device.port,
            username=device.username,
            client_keys=[client_key],
            known_hosts=known_hosts,
            x509_trusted_certs=None,
            agent_path=None,
            config=None,
            connect_timeout=DEFAULT_TIMEOUT,
            keepalive_interval=KEEPALIVE_INTERVAL,
            keepalive_count_max=KEEPALIVE_COUNT,
        )
    except asyncssh.HostKeyNotVerifiable as exc:
        raise RuntimeError(
            f'{device.host} presented a host key that is not the pinned one; refusing the session'
        ) from exc
    except (OSError, asyncssh.Error, TimeoutError) as exc:
        raise RuntimeError(f'could not reach {device.username}@{device.host}:{device.port}: {exc}') from exc


def symlink_refusal(path: str) -> str:
    """The sentence that refuses to act on `path`, where a symbolic link stands.

    Why a link is refused rather than followed or replaced is the rule the
    resources above share, stated in `device_files.provider`.
    """
    return (
        f'refusing to act on {path}: it is a symbolic link, and the declaration names that path '
        f'rather than whatever the link points at'
    )


def wrong_kind_refusal(path: str, declared: str, verb: str) -> str:
    """The sentence that refuses to `verb` `path`, where something of another kind stands.

    The same rule as `symlink_refusal` and the same reason: a declaration names
    what it declares, and a path holding something else is a decision for
    whoever put it there.

    It names, in `stat`'s word, the kind that would have satisfied the
    declaration (`declared`), because the answer a person needs is which of the
    two to change -- and a sentence that named the wrong kind would send them
    to undo the wrong end of it.
    """
    return f'refusing to {verb} {path}: the declaration names a {declared} at that path, and something else is there'


def command_failure(what: str, result: CommandResult) -> str:
    """The sentence of a command that failed: what was run (`what`), its status, and its whole standard error."""
    return f'{what} exited {result.exit_status}: {result.stderr.strip() or "(no output)"}'


def symlink_test(path: str) -> str:
    """The test that refuses a symbolic link at a declared path.

    Every script here begins with it, because every command after it follows a
    link, displaces one or deletes one (`symlink_refusal`). It asks `-L`
    rather than about the kind wanted, because a link is what every command is
    silent about: `mkdir -p` refuses a regular file at the path and says so in
    the device's own words, while `mv -f`, `chmod` and `rmdir` each do
    something to a link that nobody asked for.

    An `if` whose condition is false exits zero, so the fragment chains with
    `&&` in front of the commands it guards.
    """
    quoted = shlex.quote(path)
    return f'if [ -L {quoted} ]; then exit {ReservedStatus.SYMBOLIC_LINK}; fi'


def regular_file_test(path: str) -> str:
    """The test that refuses anything but a regular file at a declared path.

    The verbs that write and delete a file need it, because the commands they
    end in are silent about a wrong kind: `mv -f` moves the staged file
    *inside* a directory at the path and exits zero, and `rm -f` deletes a
    named pipe, a socket or a device node without a word (`wrong_kind_refusal`).

    It follows `symlink_test` rather than standing on its own: `[ -e ]` and
    `[ -f ]` both resolve a link, so at a link to a file this test would find a
    regular file and pass.
    """
    quoted = shlex.quote(path)
    return f'if [ -e {quoted} ] && [ ! -f {quoted} ]; then exit {ReservedStatus.WRONG_KIND}; fi'


def directory_test(path: str) -> str:
    """The test that refuses anything but a directory at a declared path.

    The same question as `regular_file_test` asked by the resources whose path
    is a directory, and for the same reason: `mv` renames a file, a named pipe
    or a socket aside as readily as the directory it was told to displace, and
    `rm -rf` deletes any of them.

    A path that is not there passes, because making it is what the caller is
    about to do.
    """
    quoted = shlex.quote(path)
    return f'if [ -e {quoted} ] && [ ! -d {quoted} ]; then exit {ReservedStatus.WRONG_KIND}; fi'


def identity_test(path: str, written: str) -> str:
    """The test that refuses a path holding another write than `written`.

    `written` is what a write returned (`IDENTITY_FORMAT`). Anything at the
    path is asked about, a link included, which `stat` describes rather than
    follows; a path with nothing at it passes, since there is nothing there
    for a later write to have put. Whatever `stat` cannot answer for is
    another identity, so a failure to ask leaves the path alone.

    An `if` whose condition is false exits zero, so the fragment chains with
    `&&` in front of the commands it guards.
    """
    quoted = shlex.quote(path)
    asked = f'"$(stat -c {shlex.quote(IDENTITY_FORMAT)} {quoted})"'
    return (
        f'if [ -e {quoted} ] || [ -L {quoted} ]; then '
        f'[ {asked} = {shlex.quote(written)} ] || exit {ReservedStatus.REWRITTEN}; fi'
    )


def same_mode(left: str, right: str) -> bool:
    """Whether two octal modes mean the same thing (`0644` is `644`)."""
    try:
        return int(left, 8) == int(right, 8)
    except ValueError:
        return left == right


def same_owner(declared: str | None, stat: FileStat) -> bool:
    """Whether the device's ownership matches what was declared.

    A declaration may name a user (`root`) or a user and a group (`root:root`);
    naming neither means the file's ownership is not this resource's business.
    """
    if not declared:
        return True
    user, _, group = declared.partition(':')
    return stat.owner == user and (not group or stat.group == group)


def _check(what: str, result: CommandResult) -> None:
    if not result.ok:
        raise RuntimeError(command_failure(f'`{what}`', result))


def _stat_command(path: str) -> str:
    """The command whose output `_file_stat` reads."""
    return f"stat -c '%U %G %a %s {IDENTITY_FORMAT} %F' {shlex.quote(path)}"


def _file_stat(path: str, text: str) -> FileStat:
    """What `_stat_command` printed for `path`, or a refusal where it printed something else."""
    # The kind is last and is the one field with spaces in it (`regular empty
    # file`), so it takes whatever remains of the line.
    fields = text.split(None, 6)
    if len(fields) != 7 or not (fields[4].isdigit() and fields[5].isdigit()):
        raise RuntimeError(f'`stat {path}` succeeded with unreadable output: {text!r}')
    owner, group, mode, size, number, changed, kind = fields
    return FileStat(
        owner=owner, group=group, mode=mode, size=int(size), identity=f'{number} {changed}', kind=kind.strip()
    )
