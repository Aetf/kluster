"""A port of the host for a process that is given its number and binds it itself: `held`.

Why a case holds such a port, and which processes are given one, is
framework/testing.md §1.2.

`held` binds port 0 on every address of the host, IPv4's and IPv6's, and
keeps that socket, with `SO_REUSEADDR` and never listening, while the context
is open. So no other socket has the port when it is handed out, and Linux
hands it to no `connect()` and, with `net.ipv4.ip_autobind_reuse` off as it is
by default, to no bind of port 0, on any address. What is left able to take
the port is a process that names that very number.

**The process has to set `SO_REUSEADDR` on the socket it listens on**, or its
bind is refused beside the holder, on every run rather than on some. With it,
the process binds the port on whichever address it likes and listens,
whichever user it runs as, and connections go to it. Every listener of Go's
`net` sets it, and so does pasta on each TCP port it publishes for a container
(`sock_l4_` in passt's `util.c`).

**The context stays open until the process listens on the port**, which then
keeps it as the holder did. Staying open longer changes nothing for the
process, and holds the port for one that binds it a second time. The kernel
releases the holder when this process ends, however it ends.

A dial of a held port nothing listens on is refused, as a dial of a free one
is, so a case that needs an address nothing answers at holds a port too.
"""

from __future__ import annotations

import socket
from collections.abc import Generator
from contextlib import contextmanager


@contextmanager
def held() -> Generator[int]:
    """A TCP port no socket has on any address of the host, handed to nobody by chance while the context is open.

    A process given the port by number listens on it if it sets
    `SO_REUSEADDR`, and until one does, a dial of it is refused.
    """
    with socket.socket(socket.AF_INET6) as holder:
        # Every address of IPv4 as well as of IPv6.
        holder.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        holder.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        holder.bind(('::', 0))
        yield holder.getsockname()[1]
