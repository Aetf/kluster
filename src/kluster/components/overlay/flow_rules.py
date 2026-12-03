"""The overlay's rule program: what a member may do once it is admitted.

The design is physical/gateway.md §2.3. Why the program is composed here,
apart from `Overlay`, and holds the whole program text is the opening of
§2. What the program guarantees:

-   **Each continuous-integration identity reaches its own stack's
    destinations and nothing else**: `ci-physical` the gateway's shell and
    controller API and the homelab host's shell, `ci-dns` the two resolvers'
    API. Nothing may open a connection towards either.
-   **A confined member is named by its node address, never by its tag**,
    which a member can withhold.
-   **Every matcher is positive**, the stock base filter aside, because the
    engine inverts a negation over absent information (ZeroTierOne #2200).
-   **Wherever a run is at either end, a member speaks only for the
    addresses assigned to it** (`chr ipauth`), on ARP and on every leg but a
    routed reply, which carries an address assigned to no member.
-   **Traffic with no run at either end is dropped by nothing past the
    base filter**, spoofing included: the reach of a machine on the LAN.

What this module composes is the program less the node addresses of the
members it confines, `FlowRules`; the component that mints those addresses
renders it over them. The whole program text is here, ZeroTier's own parts
included: the tag declaration, the stock base filter, the final `accept`.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from ipaddress import IPv4Address
from typing import final

from kluster import conventions
from kluster.conventions.gateway import SSH_PORT, UNIFI_API_PORT
from kluster.lib import templates

#: The gateway's management ports are `conventions.gateway`'s, and the rules
#: that admit `ci-physical` to them pass them on.
__all__ = ('SSH_PORT', 'UNIFI_API_PORT', 'FlowRules', 'flow_rules', 'roles')

#: The package `importlib.resources` resolves this module's `templates/`
#: directory against (framework/pulumi.md §6).
_TEMPLATE_PACKAGE = 'kluster.components.overlay'


def roles() -> Mapping[str, int]:
    """The role enumeration as the rules language spells it."""
    return {role.name.lower(): role.value for role in conventions.overlay.Role}


@final
@dataclass(frozen=True)
class _Target:
    """One destination a confined member may reach, and why it may."""

    destination: str
    port: int
    why: str
    #: Whether the destination is a member's own overlay address, so that its
    #: reply can be required to come from the member the address is assigned
    #: to. A routed destination is answered through the gateway from an address
    #: assigned to no member, and is not.
    member: bool


@final
@dataclass(frozen=True)
class _Confined:
    """One confined member as the template reads it: its node address, and what it reaches."""

    name: str
    node_id: str
    targets: tuple[_Target, ...]


@final
@dataclass(frozen=True)
class FlowRules:
    """The whole rule program, less the node addresses of the members it confines.

    Every decision is made here: which members are confined, and what each of
    them reaches. What is left open is the node address of each confined
    member, by roster name in `members`, which `render` fills in.
    """

    #: Roster name → what that member reaches, in the order the rules list it.
    grants: Mapping[str, tuple[_Target, ...]]

    @property
    def members(self) -> tuple[str, ...]:
        """The roster names whose node addresses the program is rendered over."""
        return tuple(self.grants)

    def render(self, node_ids: Mapping[str, str]) -> str:
        """The program text, each confined member named by its node address.

        Raises:
            ValueError: `node_ids` does not name exactly the members the
                program confines. A member left out would render as no rule
                at all — a confined identity with the fallthrough's reach — so
                it is refused rather than skipped.
        """
        if set(node_ids) != set(self.grants):
            raise ValueError(
                f'the rules confine {sorted(self.grants)} and were handed node addresses for {sorted(node_ids)}'
            )
        return templates.render(
            _TEMPLATE_PACKAGE,
            'templates/flow-rules.zt.j2',
            cluster=conventions.CLUSTER_NAME,
            tag_role_id=conventions.overlay.TAG_ROLE_ID,
            role_personal=conventions.overlay.Role.PERSONAL,
            roles=roles(),
            confined=tuple(_Confined(name, node_ids[name], targets) for name, targets in self.grants.items()),
        )


def flow_rules(
    *,
    gateway_overlay_address: IPv4Address,
    homelab_overlay_address: IPv4Address,
    resolver_site_addresses: Sequence[IPv4Address],
) -> FlowRules:
    """The network's rules: a base filter, the confinement, and a fallthrough (physical/gateway.md §2.3).

    The gateway and the homelab host are members, so a run reaches each at its
    overlay address. The resolvers are not, so they are named by the site
    addresses their routed packets carry. No leg names a Talos node.
    """
    return FlowRules(
        grants={
            conventions.overlay.MEMBER_CI_PHYSICAL: (
                _Target(
                    f'{gateway_overlay_address}/32',
                    SSH_PORT,
                    'the gateway, for the desired-state push',
                    member=True,
                ),
                _Target(
                    f'{gateway_overlay_address}/32',
                    UNIFI_API_PORT,
                    'the controller API on the gateway, for the firewall resources',
                    member=True,
                ),
                _Target(
                    f'{homelab_overlay_address}/32',
                    SSH_PORT,
                    'the homelab host, for the libvirt session',
                    member=True,
                ),
            ),
            conventions.overlay.MEMBER_CI_DNS: tuple(
                _Target(
                    f'{address}/32',
                    conventions.gateway.ADGUARD_API_PORT,
                    'a resolver, for the split-horizon rewrites',
                    member=False,
                )
                for address in resolver_site_addresses
            ),
        },
    )
