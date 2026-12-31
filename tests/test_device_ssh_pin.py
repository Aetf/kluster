"""The gateway's host-key pin, at the call that opens a session, and the sharing of what it opened.

`tests/test_device_files.py` checks the value `ssh.pinned_host_keys` builds.
This module checks what `ssh.connect` does with it: every case here dials an
asyncssh server running in this process on a loopback port, through the
provider's own `connect`, so the arguments that call hands `asyncssh.connect`
are what is under test rather than a value they were built from.

The pin is one of the ambient inputs the call refuses (`ssh`'s module
docstring); the others are the host trust a client takes from its home
directory, an OpenSSH client configuration, and an `ssh-agent`. Each case runs
with those planted. `$HOME` is a scratch directory holding the configuration
and the `known_hosts`, and `SSH_AUTH_SOCK` names a socket beside it that
records every connection made to it; the X.509 cases add a certificate
authority to `$HOME` as well. A client that consults any of them leaves a trace
a case reads, and the control cases at the end show that a client left at
asyncssh's defaults does leave one -- which is what makes an absent trace mean
something.

The section on sharing holds `sessions` to that pin for as long as a session
lives, and to what becomes of one that is lost: which operations meet on a
connection, and which are given another. Its server counts the connections made
to it and the commands sent to it, and does with a command what its text says
(`Counted`).
"""

from __future__ import annotations

import asyncio
import shlex
import sys
from collections import Counter
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, final

import asyncssh
import process_sessions
import pytest
import pytest_asyncio
from asyncssh.public_key import SSHX509Certificate

from kluster.providers.device_files import sessions, ssh

#: The one address every server here listens on and every client dials.
HOST = '127.0.0.1'

#: What the in-process server answers every command with, so a case can tell
#: a session that ran a command from one that merely opened.
ANSWER = 'ran on the pinned server'


def _answer(process: asyncssh.SSHServerProcess[Any]) -> None:
    process.stdout.write(ANSWER)
    process.exit(0)


def _ed25519() -> asyncssh.SSHKey:
    # asyncssh leaves the algorithm-specific `**kwargs` of its key generator
    # unannotated; an ed25519 key takes none of them.
    return asyncssh.generate_private_key('ssh-ed25519')  # pyright: ignore[reportUnknownMemberType]


@final
@dataclass
class Keys:
    """The key material one case needs, all of it generated for the case."""

    pinned: asyncssh.SSHKey = field(default_factory=_ed25519)
    interposer: asyncssh.SSHKey = field(default_factory=_ed25519)
    client: asyncssh.SSHKey = field(default_factory=_ed25519)

    def device(self, port: int) -> ssh.Device:
        """The device as the provider is handed it: the pinned key, the client credential."""
        return ssh.Device(
            host=HOST,
            port=port,
            username='root',
            private_key=self.client.export_private_key().decode(),
            host_key=self.pinned.export_public_key().decode(),
        )


@final
@dataclass
class AmbientInputs:
    """What an operator's machine offers a client that did not refuse it.

    `home` is the `$HOME` the case runs under. `proxied` is the file the
    configuration's `ProxyCommand` creates, so it exists once anything has
    read the configuration and tried to connect through it. `agent_contacts`
    counts connections to the agent socket.
    """

    home: Path
    proxied: Path
    agent_contacts: int = 0


@pytest.fixture
def keys() -> Keys:
    return Keys()


@pytest_asyncio.fixture(autouse=True)
async def ambient(tmp_path: Path, keys: Keys, monkeypatch: pytest.MonkeyPatch) -> AsyncGenerator[AmbientInputs]:
    """A `$HOME` and an agent that would each change the session if consulted.

    The configuration sends every host through a `ProxyCommand` that leaves a
    file behind, which is how a bastion in an operator's `~/.ssh/config`
    redirects a connection. A directive `connect` also passes as an argument
    -- the port, the user, the keys, the trust -- would prove nothing, because
    the argument wins whether or not the file was read; a `ProxyCommand` still
    takes effect, and its trace stays on this machine, where a `Hostname`
    redirect is seen only by what answers at another address. The `known_hosts`
    trusts the interposer's key for every host, so a client that fell back on
    it would accept the one server the pin exists to refuse. The agent socket
    records the connection, takes the request, and hangs up without an answer
    -- an agent asyncssh carries on without, so the record is the only trace
    it leaves.
    """
    home = tmp_path / 'home'
    dot_ssh = home / '.ssh'
    dot_ssh.mkdir(parents=True)
    proxied = tmp_path / 'proxied'
    (dot_ssh / 'config').write_text(f'Host *\n  ProxyCommand touch {shlex.quote(str(proxied))}\n')
    (dot_ssh / 'known_hosts').write_bytes(b'* ' + keys.interposer.export_public_key())
    monkeypatch.setenv('HOME', str(home))

    found = AmbientInputs(home=home, proxied=proxied)

    async def record(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        found.agent_contacts += 1
        # The request is read before the hang-up so the client meets an end
        # of stream, which it takes as an agent with nothing to offer. Closing
        # over an unread request resets the connection instead, and asyncssh
        # fails the whole session on that.
        length = int.from_bytes(await reader.readexactly(4), 'big')
        _ = await reader.readexactly(length)
        writer.close()

    # The socket's path goes into a `sockaddr_un`, which stops at 108 bytes,
    # and a temporary directory is as long as its root makes it. So the path
    # is relative, and the case runs in the directory holding it: both the
    # bind here and the client's connect resolve it there.
    monkeypatch.chdir(tmp_path)
    socket = 'agent.sock'
    agent = await asyncio.start_unix_server(record, path=socket)
    monkeypatch.setenv('SSH_AUTH_SOCK', socket)
    try:
        yield found
    finally:
        agent.close()
        await agent.wait_closed()


async def _serve(
    host_key: asyncssh.SSHKey, client: asyncssh.SSHKey, certificate: SSHX509Certificate | None = None
) -> asyncssh.SSHAcceptor:
    """A server on a loopback port, presenting `host_key` and admitting `client`.

    With a `certificate`, the server presents that X.509 certificate for its
    key as well as the bare key. Listening has begun when this returns, so the
    port it reports is one a client can dial at once.
    """
    return await asyncssh.create_server(
        asyncssh.SSHServer,
        HOST,
        0,
        server_host_keys=[host_key if certificate is None else (host_key, certificate)],
        authorized_client_keys=asyncssh.import_authorized_keys(client.export_public_key().decode()),
        process_factory=_answer,
    )


def _port(server: asyncssh.SSHAcceptor) -> int:
    return int(server.sockets[0].getsockname()[1])


@pytest_asyncio.fixture
async def pinned(keys: Keys) -> AsyncGenerator[asyncssh.SSHAcceptor]:
    """The server the device is: it presents the pinned key."""
    server = await _serve(keys.pinned, keys.client)
    try:
        yield server
    finally:
        server.close()
        await server.wait_closed()


@pytest_asyncio.fixture
async def interposer(keys: Keys) -> AsyncGenerator[asyncssh.SSHAcceptor]:
    """An interposer: everything the device is, but its key is not the pinned one."""
    server = await _serve(keys.interposer, keys.client)
    try:
        yield server
    finally:
        server.close()
        await server.wait_closed()


#: Where asyncssh's defaults take X.509 host trust from: a bundle of
#: authorities, and a directory of them that OpenSSL looks an issuer up in.
TRUST_LOCATIONS = ('ca-bundle.crt', 'crt')


def _name_in_directory(authority: SSHX509Certificate) -> str:
    """The file name OpenSSL finds an authority by in a directory of them.

    It is OpenSSL's hash of the authority's subject, in eight hexadecimal
    digits, and a sequence number. asyncssh hands OpenSSL the directory and
    computes no hash itself.
    """
    return f'{authority.x509_cert.openssl_cert.subject_name_hash():08x}.0'


@pytest.fixture(params=TRUST_LOCATIONS)
def certificate(request: pytest.FixtureRequest, keys: Keys, ambient: AmbientInputs) -> SSHX509Certificate:
    """An X.509 host certificate for the interposer's key, from an authority `$HOME` trusts.

    The certificate names the address the session dials, which is the check
    asyncssh makes of it beside the chain. The authority goes where the
    parameter says: into the bundle, or into the directory under the name it
    is looked up by there (`_name_in_directory`).
    """
    location = str(request.param)
    authority = _ed25519()
    subject = 'CN=interposer authority'
    authority_certificate = authority.generate_x509_ca_certificate(authority, subject)
    certificate = authority.generate_x509_host_certificate(
        keys.interposer, 'CN=gateway', issuer=subject, principals=[HOST]
    )
    pem = authority_certificate.export_certificate('pem')
    dot_ssh = ambient.home / '.ssh'
    if location == 'ca-bundle.crt':
        (dot_ssh / location).write_bytes(pem)
    else:
        (dot_ssh / location).mkdir()
        (dot_ssh / location / _name_in_directory(authority_certificate)).write_bytes(pem)
    return certificate


@pytest_asyncio.fixture
async def certified_interposer(keys: Keys, certificate: SSHX509Certificate) -> AsyncGenerator[asyncssh.SSHAcceptor]:
    """The interposer, presenting a certificate an authority in `$HOME` issued."""
    server = await _serve(keys.interposer, keys.client, certificate)
    try:
        yield server
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_a_server_presenting_another_key_is_refused(keys: Keys, interposer: asyncssh.SSHAcceptor) -> None:
    """The interposer admits the client credential, so the pin is all that stands
    between the provider and a session on it; and the `known_hosts` in `$HOME`
    vouches for the interposer, so a call that fell back on the user's own trust
    would open that session too."""
    with pytest.raises(RuntimeError) as refused:
        async with await ssh.connect(keys.device(_port(interposer))):
            pass

    assert isinstance(refused.value.__cause__, asyncssh.HostKeyNotVerifiable)


@pytest.mark.asyncio
async def test_a_certificate_from_an_authority_in_home_does_not_stand_in_for_the_pin(
    keys: Keys, certified_interposer: asyncssh.SSHAcceptor
) -> None:
    """asyncssh validates an X.509 host certificate against its authorities
    alone, never against the pinned keys. With X.509 switched off the
    interposer is left with its bare key, which is refused like any other
    unpinned key -- so what fails the session is the key it presented."""
    with pytest.raises(RuntimeError) as refused:
        async with await ssh.connect(keys.device(_port(certified_interposer))):
            pass

    assert isinstance(refused.value.__cause__, asyncssh.HostKeyNotVerifiable)


@pytest.mark.asyncio
async def test_the_pinned_key_opens_a_session(keys: Keys, pinned: asyncssh.SSHAcceptor) -> None:
    async with await ssh.connect(keys.device(_port(pinned))) as connection:
        result = await ssh.SshTransport(connection).run('true')
        assert (result.exit_status, result.text) == (0, ANSWER)


@pytest.mark.asyncio
async def test_the_session_reads_no_client_configuration(
    keys: Keys, pinned: asyncssh.SSHAcceptor, ambient: AmbientInputs
) -> None:
    # A call that read the configuration fails to connect at all, because the
    # `ProxyCommand` carries nothing; checking the trace on the way out names
    # that cause rather than the connection error it produces.
    try:
        async with await ssh.connect(keys.device(_port(pinned))) as connection:
            result = await ssh.SshTransport(connection).run('true')
            assert result.text == ANSWER
    finally:
        assert not ambient.proxied.exists(), 'the session went through the ProxyCommand in $HOME/.ssh/config'


@pytest.mark.asyncio
async def test_the_session_asks_no_agent(keys: Keys, pinned: asyncssh.SSHAcceptor, ambient: AmbientInputs) -> None:
    async with await ssh.connect(keys.device(_port(pinned))) as connection:
        result = await ssh.SshTransport(connection).run('true')
        assert result.text == ANSWER

    assert ambient.agent_contacts == 0, 'the session connected to the agent SSH_AUTH_SOCK names'


##
## Sharing: which operations meet on a connection, and what a lost one costs.
##

#: What a command says to have the server hang up on it.
DROP = 'drop'

#: What a command says to have the server hold its answer back.
HOLD = 'hold'


@final
class _Admitting(asyncssh.SSHServer):
    """A server's side of one connection, noted once the client is admitted."""

    def __init__(self, admitted: list[asyncssh.SSHServerConnection]) -> None:
        self.admitted: list[asyncssh.SSHServerConnection] = admitted
        self.connection: asyncssh.SSHServerConnection | None = None

    def connection_made(self, conn: asyncssh.SSHServerConnection) -> None:
        self.connection = conn

    def auth_completed(self) -> None:
        assert self.connection is not None
        self.admitted.append(self.connection)


@final
@dataclass
class Counted:
    """The device, counting what reaches it.

    `device` is made once, since a private key exports to another text each
    time (OpenSSH's format has a random check in it), and what an operation is
    given in production is one text.

    `connections` is every one it admitted, and `commands` how often each
    command was sent. A command that says `HOLD`, or is in `holds`, is answered
    once the event that `held` hands the case for it is set.
    """

    device: ssh.Device
    connections: list[asyncssh.SSHServerConnection] = field(default_factory=list[asyncssh.SSHServerConnection])
    commands: Counter[str] = field(default_factory=Counter[str])
    holds: set[str] = field(default_factory=set[str])
    held: asyncio.Queue[asyncio.Event] = field(default_factory=asyncio.Queue[asyncio.Event])

    @property
    def made(self) -> int:
        return len(self.connections)

    def server(self) -> asyncssh.SSHServer:
        return _Admitting(self.connections)

    async def answer(self, process: asyncssh.SSHServerProcess[Any]) -> None:
        command = process.command or ''
        self.commands[command] += 1
        if DROP in command:
            process.channel.get_connection().abort()
            return
        if HOLD in command or command in self.holds:
            release = asyncio.Event()
            self.held.put_nowait(release)
            _ = await release.wait()
        _answer(process)

    def fall_silent(self) -> None:
        """Read nothing more of the connections there are, as a device that lost its power does not."""
        for connection in self.connections:
            # No public call of asyncssh leaves a connection open and unread.
            transport = connection._transport  # pyright: ignore[reportPrivateUsage]
            assert isinstance(transport, asyncio.Transport)
            transport.pause_reading()


#: A second client key that the counting server admits.
OTHER_CLIENT = _ed25519()


@pytest_asyncio.fixture
async def counted(keys: Keys) -> AsyncGenerator[Counted]:
    found = Counted(keys.device(0))
    admitted = b''.join(key.export_public_key() for key in (keys.client, OTHER_CLIENT))
    server = await asyncssh.create_server(
        found.server,
        HOST,
        0,
        server_host_keys=[keys.pinned],
        authorized_client_keys=asyncssh.import_authorized_keys(admitted.decode()),
        process_factory=found.answer,
    )
    found.device = replace(found.device, port=_port(server))
    try:
        yield found
    finally:
        # Sessions are held open, and a server is closed once its connections are.
        for connection in found.connections:
            connection.abort()
        server.close()
        await server.wait_closed()


@final
class Clock:
    """The time `Sessions` reads, which moves only when a case moves it."""

    def __init__(self) -> None:
        self.time: float = 0

    def __call__(self) -> float:
        return self.time


async def _asked(held: sessions.Sessions, device: ssh.Device, command: str = 'true') -> str:
    """What one operation that runs one command is told."""
    async with held.operation(device) as transport:
        return (await transport.run(command)).text


@pytest.mark.asyncio
async def test_operations_meet_on_one_connection(counted: Counted) -> None:
    """Those that begin at the same moment, before there is any, as well as one that comes after."""
    held = sessions.Sessions()

    together = await asyncio.gather(*(_asked(held, counted.device) for _ in range(4)))
    after = await _asked(held, counted.device)

    assert [*together, after] == [ANSWER] * 5
    assert counted.made == 1


@pytest.mark.asyncio
async def test_an_operation_with_another_client_key_opens_its_own_connection(counted: Counted) -> None:
    """The class leaves its key out of its equality, so the two devices here are equal."""
    rotated = replace(counted.device, private_key=OTHER_CLIENT.export_private_key().decode())
    held = sessions.Sessions()

    _ = await _asked(held, counted.device)
    _ = await _asked(held, rotated)

    assert rotated == counted.device
    assert counted.made == 2


@pytest.mark.asyncio
async def test_an_operation_pinning_another_key_is_refused_beside_an_open_session(keys: Keys, counted: Counted) -> None:
    held = sessions.Sessions()
    _ = await _asked(held, counted.device)

    with pytest.raises(RuntimeError) as refused:
        _ = await _asked(held, replace(counted.device, host_key=keys.interposer.export_public_key().decode()))

    assert isinstance(refused.value.__cause__, asyncssh.HostKeyNotVerifiable)


@pytest.mark.asyncio
async def test_a_write_whose_session_is_lost_fails_and_the_next_operation_is_on_a_new_one(counted: Counted) -> None:
    """Nobody knows whether the write landed, so it is not sent again."""
    held = sessions.Sessions()

    with pytest.raises(RuntimeError, match=DROP):
        async with held.operation(counted.device) as transport:
            _ = await transport.write(f'/data/{DROP}', b'bytes', mode='0644', owner=None)

    assert list(counted.commands.values()) == [1]
    assert await _asked(held, counted.device) == ANSWER
    assert counted.made == 2


@pytest.mark.asyncio
async def test_a_session_gone_quiet_that_still_answers_goes_on_being_shared(counted: Counted) -> None:
    clock = Clock()
    held = sessions.Sessions(now=clock)
    _ = await _asked(held, counted.device)
    clock.time += sessions.QUIET + 1

    assert await _asked(held, counted.device) == ANSWER
    assert counted.made == 1


@pytest.mark.asyncio
async def test_a_device_gone_silent_is_dialed_again_before_anything_is_asked_of_it(
    counted: Counted, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its connection still looks open. A command sent on it would wait for the bound of a command."""
    clock = Clock()
    held = sessions.Sessions(now=clock)
    _ = await _asked(held, counted.device)
    clock.time += sessions.QUIET + 1
    counted.fall_silent()
    monkeypatch.setattr(sessions, 'ANSWER_TIMEOUT', 0)

    assert await _asked(held, counted.device, 'second') == ANSWER
    assert counted.commands['second'] == 1
    assert counted.made == 2


@pytest.mark.asyncio
async def test_an_operation_does_not_begin_on_a_session_retired_while_it_asked(counted: Counted) -> None:
    """The device answers the question, and by then another operation's command has ended without an answer."""
    clock = Clock()
    held = sessions.Sessions(now=clock)
    counted.holds.add('true')
    long = asyncio.create_task(_asked(held, counted.device, HOLD))
    _ = await counted.held.get()
    clock.time += sessions.QUIET + 1
    asking = asyncio.create_task(_asked(held, counted.device, 'second'))
    answered = await counted.held.get()

    _ = long.cancel()
    with pytest.raises(asyncio.CancelledError):
        _ = await long
    answered.set()

    assert await asking == ANSWER
    assert counted.made == 2


@pytest.mark.asyncio
async def test_a_command_cancelled_midway_leaves_its_neighbor_alone_and_its_session_to_nobody_new(
    counted: Counted,
) -> None:
    held = sessions.Sessions()
    async with held.operation(counted.device) as neighbor:
        long = asyncio.create_task(_asked(held, counted.device, HOLD))
        _ = await counted.held.get()
        _ = long.cancel()
        with pytest.raises(asyncio.CancelledError):
            _ = await long

        assert await _asked(held, counted.device) == ANSWER
        assert counted.made == 2
        assert (await neighbor.run('neighbor')).text == ANSWER


@pytest.mark.asyncio
async def test_operations_waiting_on_one_dial_share_its_failure_and_outlive_each_other(keys: Keys) -> None:
    """A gateway that is not there costs those waiting for it one dial, and one that gives up takes none along."""
    dials: list[asyncio.StreamWriter] = []
    dialed, gone = asyncio.Event(), asyncio.Event()

    async def listening(_reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        dials.append(writer)
        dialed.set()
        _ = await gone.wait()
        writer.close()

    held = sessions.Sessions()
    async with await asyncio.start_server(listening, HOST, 0) as server:
        device = keys.device(int(server.sockets[0].getsockname()[1]))
        first, *others = [asyncio.create_task(_asked(held, device)) for _ in range(3)]
        _ = await dialed.wait()
        _ = first.cancel()
        with pytest.raises(asyncio.CancelledError):
            _ = await first
        gone.set()
        failures = await asyncio.gather(*others, return_exceptions=True)

    assert [type(failure) for failure in failures] == [RuntimeError] * 2
    assert len(dials) == 1


#: How long the process of the case below may take: a stop-loss, which only one
#: that never ends reaches.
PROCESS_TIMEOUT = 60

#: A provider process in small: operations on two threads, as its host serves
#: them, and then the end of its main thread, on the interrupt that the host
#: ends on.
PROCESS = """\
import concurrent.futures, signal, sys
from kluster.providers.device_files import sessions, ssh

device = ssh.Device(host=sys.argv[1], port=int(sys.argv[2]), username='root', private_key=sys.argv[3], host_key=sys.argv[4])

async def operation():
    async with sessions.shared(device) as transport:
        return (await transport.run('true')).text

with concurrent.futures.ThreadPoolExecutor(2) as pool:
    for served in [pool.submit(sessions.run_sync, operation()) for _ in range(4)]:
        print(served.result())
try:
    signal.raise_signal(signal.SIGINT)
except KeyboardInterrupt:
    pass
"""


@pytest.mark.asyncio
async def test_a_process_shares_a_session_between_its_threads_and_ends_with_it_open(counted: Counted) -> None:
    device = counted.device

    ended = await asyncio.to_thread(
        process_sessions.run,
        [sys.executable, '-c', PROCESS, HOST, str(device.port), device.private_key, device.host_key],
        text=True,
        timeout=PROCESS_TIMEOUT,
    )

    assert (ended.returncode, ended.stderr) == (0, '')
    assert ended.stdout.splitlines() == [ANSWER] * 4
    assert counted.made == 1


##
## Controls: the planted inputs are what a client at asyncssh's defaults
## consults. Each leaves the one input under test at its default and switches
## the others off, so the trace it finds is that input's alone. Without them
## a trace the cases above find absent could be absent because asyncssh stopped
## looking where this module plants it.
##


@pytest.mark.asyncio
async def test_control_a_default_client_trusts_the_planted_known_hosts(
    keys: Keys, interposer: asyncssh.SSHAcceptor
) -> None:
    async with asyncssh.connect(
        HOST,
        port=_port(interposer),
        username='root',
        client_keys=[keys.client],
        x509_trusted_certs=None,
        agent_path=None,
        config=None,
    ) as connection:
        completed = await connection.run('true', check=True)

    assert completed.stdout == ANSWER


@pytest.mark.asyncio
async def test_control_a_default_client_trusts_the_planted_authority_over_the_pin(
    keys: Keys, certified_interposer: asyncssh.SSHAcceptor
) -> None:
    """The pin is handed over exactly as `connect` hands it, and the session
    opens on the interposer anyway: the certificate is the whole of it."""
    async with asyncssh.connect(
        HOST,
        port=_port(certified_interposer),
        username='root',
        client_keys=[keys.client],
        known_hosts=ssh.pinned_host_keys(keys.pinned.export_public_key().decode()),
        agent_path=None,
        config=None,
    ) as connection:
        completed = await connection.run('true', check=True)

    assert completed.stdout == ANSWER


@pytest.mark.asyncio
async def test_control_a_default_client_reads_the_planted_configuration(
    keys: Keys, pinned: asyncssh.SSHAcceptor, ambient: AmbientInputs
) -> None:
    # The `ProxyCommand` exits as soon as it has left its file, so the
    # connection it carried fails; the file is the trace.
    with pytest.raises((OSError, asyncssh.Error)):
        async with asyncssh.connect(
            HOST,
            port=_port(pinned),
            username='root',
            client_keys=[keys.client],
            known_hosts=ssh.pinned_host_keys(keys.pinned.export_public_key().decode()),
            x509_trusted_certs=None,
            agent_path=None,
        ):
            pass

    assert ambient.proxied.exists()


@pytest.mark.asyncio
async def test_control_a_default_client_asks_the_planted_agent(
    keys: Keys, pinned: asyncssh.SSHAcceptor, ambient: AmbientInputs
) -> None:
    async with asyncssh.connect(
        HOST,
        port=_port(pinned),
        username='root',
        client_keys=[keys.client],
        known_hosts=ssh.pinned_host_keys(keys.pinned.export_public_key().decode()),
        x509_trusted_certs=None,
        config=None,
    ) as connection:
        completed = await connection.run('true', check=True)

    assert completed.stdout == ANSWER
    assert ambient.agent_contacts > 0
