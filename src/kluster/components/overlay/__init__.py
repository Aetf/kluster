"""The ZeroTier network the gateway routes for: membership, routes, flow rules, managed DNS.

The design is physical/gateway.md §2: the component's boundary in its
opening, the roster and the assignment pools in §2.1, the routes in §2.2,
the flow rules in §2.3, the bring-up in §2.5, the CI identities in §2.6,
the managed DNS in §2.7, and the MTU, which `Overlay` does not declare, in
§2.8.

What `Overlay` guarantees:

-   **The roster is the whole of this program's admission** (§2.1). Each
    entry is one authorized member at the address the entry places, carrying
    its `role` tag, and the component authorizes nothing else. A
    `GeneratedMember`'s identity is minted here, in state (§2.6). The
    assignment pools are every address of the subnet less those the roster
    places and every route's next hop (`conventions.overlay.assignment_pools`).
-   **The route table is declared in full**, `via` where the census has one
    and absent where it has none, so a route the census lacks is one the
    update deletes at Central (§2.2).
-   **The flow rules are the caller's program** (§2.3), rendered over the
    node address of each member it names, with nothing added.
-   **The managed DNS block is the one given** (§2.7).
-   **The network assigns no IPv6 address**, which is what keeps the CI
    identities' confinement complete (§2.2).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Protocol

import pulumi
import pulumi_zerotier as zerotier

from kluster import conventions
from putils import Component, own_provider_opts, with_provider

__all__ = ('API_TOKEN', 'MULTICAST_LIMIT', 'Overlay', 'RuleProgram')

#: The largest number of recipients a multicast or broadcast reaches: at least
#: the roster's size, or local discovery stops finding the last members to
#: answer (physical/gateway.md §2.3). The suite holds the roster to it.
MULTICAST_LIMIT = 32

#: The configuration key of the network-administration token, read at the line
#: that builds the provider and nowhere else (style/pulumi.md, "Layering"). It
#: reaches no component's signature, this one's included.
API_TOKEN = 'zerotierApiToken'


class RuleProgram(Protocol):
    """A rule program whose only open parameter is the node address of each member it names.

    The caller decides everything the program says; the component supplies the
    one fact it alone holds, the node address of each member it declares.
    """

    @property
    def members(self) -> Sequence[str]:
        """The roster names whose node addresses the program is rendered over."""
        ...

    def render(self, node_ids: Mapping[str, str]) -> str:
        """The program text, given the node address of each member it names."""
        ...


class Overlay(Component, pulumi_type='kluster:overlay:Overlay'):
    """The overlay's configuration and its whole membership.

    The network is created by its declaration, and its id is Central's to
    give: `network.network_id`, which each member takes. `flow_rules` is
    the rule program the network carries, rendered over the node address of
    each member it names, which for a generated identity is an output of the
    identity minted here; that substitution is all the component does to it.
    `roster`, `managed_routes` and `dns` are the censuses the component turns
    into resources (physical/gateway.md §2.1, §2.2, §2.7).

    Raises:
        ValueError: `flow_rules` names a member `roster` does not carry, a
            route goes via an address `roster` does not place, or
            `managed_routes` give the network no one subnet to draw the
            assignment pools from. Each is refused before anything is
            declared.
    """

    def __init__(
        self,
        name: str,
        *,
        flow_rules: RuleProgram,
        roster: Sequence[conventions.overlay.RosterEntry],
        managed_routes: Sequence[conventions.overlay.ManagedRoute],
        dns: conventions.overlay.ManagedDns,
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        # A member the program names and the roster does not carry has no node
        # address to render.
        unknown = [member for member in flow_rules.members if member not in {entry.name for entry in roster}]
        if unknown:
            raise ValueError(f'the flow rules name {unknown}, which the overlay roster does not carry')
        # A member installs a route whether anyone holds its `via` or not, so
        # a `via` no entry places is a tunnel into nothing (physical/gateway.md
        # §2.2).
        placed = {entry.address for entry in roster}
        unplaced = [f'{route.target} via {route.via}' for route in managed_routes if route.via not in {None, *placed}]
        if unplaced:
            raise ValueError(f'the routes {unplaced} go via an address the overlay roster does not place')
        # Raises before anything is declared when the routes give the network
        # no one subnet.
        pools = conventions.overlay.assignment_pools(roster, managed_routes)

        # A provider of its own, so the token, which carries the whole ZeroTier
        # account (credentials.md §3), reaches the resources below and nothing
        # else. `require_secret` is what keeps it out of state in the clear.
        # Built before the component registers (framework/pulumi.md §1.3).
        provider = zerotier.Provider(
            f'{name}-zerotier',
            zerotier_central_token=pulumi.Config().require_secret(API_TOKEN),
            opts=own_provider_opts(opts),
        )
        super().__init__(name, opts=with_provider(opts, provider))
        self.provider = provider

        child = self.child_opts()

        # Neither a member nor a rule naming a generated identity can be
        # declared before that identity has a node address.
        self.identities = {
            entry.name: zerotier.Identity(f'{name}-identity-{entry.name}', opts=child)
            for entry in roster
            if isinstance(entry, conventions.overlay.GeneratedMember)
        }

        # The program, rendered over the node address of each member it names.
        node_ids = {entry.name: self._node_id(entry) for entry in roster}
        rules = pulumi.Output.all(**{member: node_ids[member] for member in flow_rules.members}).apply(
            flow_rules.render
        )

        # Declared in full: every field below is what Central holds after a
        # run, and nothing is ignored. Protected, because a replaced network is
        # a new id every member has to re-join. `protect` refuses a replace the
        # provider asks for before the network or a member is written. It
        # refuses a delete at the network's own step, after its members': a
        # `destroy`, this declaration removed, and the network under another
        # resource name each delete every member at Central first, and what
        # stops such a run is its preview, which fails with the same refusal
        # (physical/gateway.md §2.5). The MTU is the one setting this
        # repository decides that is not below: the pinned provider has no
        # argument for it, and Central holds it by hand
        # (`conventions.overlay.MTU`, physical/gateway.md §2.8).
        self.network = zerotier.Network(
            f'{name}-network',
            name=conventions.CLUSTER_NAME,
            description=f'Home overlay for {conventions.CLUSTER_NAME}; managed by the physical stack.',
            private=True,
            enable_broadcast=True,
            multicast_limit=MULTICAST_LIMIT,
            # The pools hold no address the roster places, and are not empty
            # while an address is free (`conventions.overlay.assignment_pools`).
            # Every IPv6 scheme is off (physical/gateway.md §2.2).
            assign_ipv4s=[zerotier.NetworkAssignIpv4Args(zerotier=True)],
            assignment_pools=[
                zerotier.NetworkAssignmentPoolArgs(start=str(pool.start), end=str(pool.end)) for pool in pools
            ],
            assign_ipv6s=[zerotier.NetworkAssignIpv6Args(zerotier=False, rfc4193=False, sixplane=False)],
            # The whole table, as the census states it: `via` where it names
            # a member, and no `via` at all for the overlay's own subnet.
            routes=[
                zerotier.NetworkRouteArgs(target=str(route.target), via=None if route.via is None else str(route.via))
                for route in managed_routes
            ],
            flow_rules=rules,
            # One element: the provider folds every element of this list into
            # the network's single DNS setting, so a second would overwrite the
            # first rather than add a domain.
            dns=[zerotier.NetworkDnArgs(domain=dns.domain, servers=[str(server) for server in dns.servers])],
            opts=pulumi.ResourceOptions.merge(child, pulumi.ResourceOptions(protect=True)),
        )

        self.members = {entry.name: self._declare(name, entry, child) for entry in roster}

        self.register_outputs({})

    def _node_id(self, entry: conventions.overlay.RosterEntry) -> pulumi.Input[str]:
        """The node address a roster entry stands for: minted here, or recorded on the entry."""
        if isinstance(entry, conventions.overlay.GeneratedMember):
            return self.identities[entry.name].identity_id
        return entry.node_id

    def _declare(
        self,
        name: str,
        entry: conventions.overlay.RosterEntry,
        opts: pulumi.ResourceOptions,
    ) -> zerotier.Member:
        node_id = self._node_id(entry)
        return zerotier.Member(
            f'{name}-member-{entry.name}',
            network_id=self.network.network_id,
            member_id=node_id,
            name=entry.name,
            description=entry.note or f'{entry.name}, on the {conventions.CLUSTER_NAME} overlay',
            authorized=True,
            hidden=False,
            # The address is the roster's, not the pool's (physical/gateway.md
            # §2.1).
            no_auto_assign_ips=True,
            ip_assignments=[str(entry.address)],
            tags=[[conventions.overlay.TAG_ROLE_ID, entry.role]],
            # A new node id is a new member, and the old one's record goes
            # first: the provider would update `member_id` in place, leaving
            # the old node's record authorized and out of state, a member no
            # rule confines (physical/gateway.md §2.3).
            opts=pulumi.ResourceOptions.merge(
                opts, pulumi.ResourceOptions(replace_on_changes=['memberId'], delete_before_replace=True)
            ),
        )
