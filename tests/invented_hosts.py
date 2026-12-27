"""A table of the home's hosts that stands in for the declared one.

A case about the hosts the internet reaches by ssh holds no real host's name,
address or port: it stands this table in with `standing_in` and reads what it
expects off `HOSTS`, `SSH_HOSTS` and `GUAS`. Two hosts open to the internet,
so that a case that holds for one host and not for each is caught, and a third
that is not, so that a declaration reaching past `ssh_entries()` is caught,
all on the server LAN, the network whose controller object's id the gateway
records.
"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager

import pytest

from kluster import conventions

HOSTS = (
    conventions.hosts.Host(
        'alpha',
        at=conventions.SiteHost(
            network=conventions.SERVER_LAN, v4=conventions.SERVER_LAN.v4[201], mac='02:00:5e:00:00:a1'
        ),
        internet_ssh=40022,
    ),
    conventions.hosts.Host(
        'beta',
        at=conventions.SiteHost(
            network=conventions.SERVER_LAN, v4=conventions.SERVER_LAN.v4[202], mac='02:00:5e:00:00:b2'
        ),
        internet_ssh=40023,
    ),
    conventions.hosts.Host(
        'gamma',
        at=conventions.SiteHost(
            network=conventions.SERVER_LAN, v4=conventions.SERVER_LAN.v4[203], mac='02:00:5e:00:00:c3'
        ),
    ),
)

#: The subset of `HOSTS` the internet reaches by ssh.
SSH_HOSTS = tuple(host for host in HOSTS if host.internet_ssh is not None)

#: What `physical` publishes as `host_guas` for the table: a global address for
#: each host the internet reaches by ssh, by its label.
GUAS = {host.label: f'2001:db8:71::{index + 10}' for index, host in enumerate(SSH_HOSTS)}

#: The same addresses as the `dns` stack hands its census, by host.
ADDRESSES = {host: GUAS[host.label] for host in SSH_HOSTS}


@contextmanager
def standing_in() -> Generator[None]:
    """The table above in place of the declared one, for as long as the block runs."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(conventions.hosts, 'HOSTS', HOSTS)
        yield
