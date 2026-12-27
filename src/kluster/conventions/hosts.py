"""The home's hosts, by the name a person dials them at (declarative/dns.md §2).

A row says which machine a label is, and what of it the site gateway opens to
the internet. Every device with a hostname has a name from its lease; a row is
for what a lease cannot give.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from kluster.conventions.dns import ZONE_SHORT
from kluster.conventions.homelab import HOMELAB_HOST
from kluster.conventions.site import SiteHost

#: The label the hosts' names are under, in `ZONE_SHORT`: `<host>.h.ucw.phd`.
HOST_LABEL = 'h'


@dataclass(frozen=True)
class Host:
    """A machine at home under a short label of its own."""

    label: str
    at: SiteHost
    internet_ssh: int | None = None
    """The port the internet reaches its ssh at, the same number at the home's
    addresses as on the host, which declares the gateway's openings and the
    name it keeps with it (physical/gateway.md §4.2 rule 10); `None` for a
    host that is reached from home and over the overlay alone. What answers
    the port, and whom it admits, is the host's own configuration
    (physical/homelab-host.md §8)."""

    @property
    def name(self) -> str:
        return f'{self.label}.{HOST_LABEL}.{ZONE_SHORT}'


HOSTS: tuple[Host, ...] = (
    # 59901 is the host's main sshd, which the internet does not reach.
    Host('homelab', at=HOMELAB_HOST, internet_ssh=59902),
)


def ssh_entries(hosts: Iterable[Host] | None = None) -> tuple[tuple[Host, int], ...]:
    """Each host the internet reaches by ssh, of `hosts` or else of `HOSTS`, with the port; two on one port are refused.

    IPv4 gives the whole home one address, so the port is what tells one host
    from another there. `HOSTS` is read at the call, so whatever table stands
    there then is the one read.
    """
    table = HOSTS if hosts is None else hosts
    entries = tuple((host, host.internet_ssh) for host in table if host.internet_ssh is not None)
    taken: dict[int, str] = {}
    for host, port in entries:
        if port in taken:
            raise ValueError(f"{taken[port]} and {host.label} both take port {port} of the home's one IPv4 address")
        taken[port] = host.label
    return entries
