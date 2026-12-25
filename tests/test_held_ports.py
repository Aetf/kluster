"""`held_ports.held`: what it holds is handed to nobody while the context is open."""

from __future__ import annotations

import errno
import os
import socket
import struct

import held_ports
import pytest

ADDRESS = '127.0.0.1'

#: The socket option that narrows the ports one socket is handed to a range,
#: its low port in the low half and its high port in the high one
#: (`linux/in.h`), which `socket` has no name for. Linux has it from 6.3, and
#: an older kernel refuses it with `ENOPROTOOPT`.
IP_LOCAL_PORT_RANGE = 51


def _handed(port: int) -> socket.socket:
    """A socket the kernel can hand no port but `port`, by a bind of port 0 or a `connect()`.

    Fails the calling case, naming the kernel, where it has no such option.
    """
    narrowed = socket.socket()
    narrowed.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        narrowed.setsockopt(socket.IPPROTO_IP, IP_LOCAL_PORT_RANGE, struct.pack('=I', port << 16 | port))
    except OSError as refused:
        narrowed.close()
        if refused.errno != errno.ENOPROTOOPT:
            raise
        pytest.fail(
            f'Linux {os.uname().release} has no IP_LOCAL_PORT_RANGE, which this case needs and which came in 6.3'
        )
    return narrowed


def test_a_held_port_is_handed_to_no_bind_of_port_0_and_to_no_connection() -> None:
    """So no other worker's server or client can take a port between the pick and the bind of the process it is for."""
    with held_ports.held() as port, socket.create_server((ADDRESS, 0)) as listening:
        with _handed(port) as server, pytest.raises(OSError) as bound:
            # Not the address a server is usually given, since the hold is on every one.
            server.bind(('127.0.0.2', 0))
        with _handed(port) as client, pytest.raises(OSError) as connected:
            client.connect(listening.getsockname())
    assert (bound.value.errno, connected.value.errno) == (errno.EADDRINUSE, errno.EADDRNOTAVAIL)
