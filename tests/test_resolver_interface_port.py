"""The one port every declaration of the resolvers' interface names.

The declarations that reach that interface — the proxy's vhost for each
instance, the overlay flow rule that admits a continuous-integration member to
it, and the address the `dns` stack configures each instance at. Each is
derived from one convention today, and this module is what notices when one
stops being — a site changed on its own leaves the rest pointed at a port
nothing listens on, and the symptom is an interface that answers nobody rather
than a diff that looks wrong.

The port is named through `conventions.gateway.ADGUARD_API_PORT` on both sides
of every assertion. That the value is the appliance's rather than this
program's is a constraint on that declaration, and it is stated there, where
whoever edits it is looking; a copy of it here would redden for nobody but that
editor, and would pass a wrong new value as readily as a right one. What the
constant cannot state, and this module does, is that the sites above each reach
the port on their own and still reach the same one -- every production side
here is a renderer or an accessor, free to move with no new value typed
anywhere. Where an instance listens is declared by the `dns` stack's setup,
and `test_dns_stack` holds that declaration to the address here.
"""

from __future__ import annotations

import re

from gateway_services import caddy, served
from overlay_flow_rules import RESOLVERS, rules

import kluster.components.gateway.container as container
from kluster import conventions


def test_every_declaration_of_the_resolvers_interface_names_the_port_the_appliance_answers_on() -> None:
    """The resolvers' vhosts, the flow rule and the endpoint the `dns` stack dials."""
    port = conventions.gateway.ADGUARD_API_PORT

    vhosts = served(container.caddyfile(caddy()))
    # A resolver's vhost is optional, so the ones read are the ones the census
    # proxies, and a census that proxied none would leave nothing to read.
    proxied = [(resolver.vhost, resolver) for resolver in conventions.gateway.RESOLVERS if resolver.vhost is not None]
    assert proxied, 'no resolver in the census is proxied by a vhost'
    for vhost, resolver in proxied:
        assert vhosts[vhost] == (f'reverse_proxy http://{resolver.address}:{port}',)

    # The rule program is a pure function of the addresses it is handed, so the
    # ones here are that module's literals rather than the census's; what this
    # case is about is the port beside them.
    rendered = rules()
    for site_address in RESOLVERS:
        assert re.search(rf'ipdest {re.escape(str(site_address))}/32 and dport {port}(?=[ ;])', rendered)

    # Where the `dns` stack configures an instance. Assembled here rather than
    # compared against the accessor's own output, which would agree with any
    # definition it was given: the scheme, the address and the port are each a
    # separate way for the endpoint to name something the flow rule does not
    # admit or the appliance does not answer, and none of the three fails
    # anywhere but a live apply.
    for resolver in conventions.gateway.RESOLVERS:
        assert conventions.gateway.resolver_api_url(resolver) == f'http://{resolver.address}:{port}'
