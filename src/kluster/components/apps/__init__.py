"""The application base: where an application's pods may run, how they reach the portal's issuer, and what of its exposure every component imports.

An application's component declares how it is reached with one call,
`expose(exposure)`, which emits everything its `Exposure` row derives
(`kluster.components.apps.exposure`). The base re-exports what every
component reaches for there -- `expose`, the Service its routes forward to
(`Backend`) and what the program read of other stacks for it (`Fronts`) -- so
a component imports them from here; anything else an exposure derives is
imported from that module.

**Where an application's pods may run is the scheduler's**, within the
constraints a fact about nodes or the component's own declaration forces
(declarative/workloads.md §1, `kluster.lib.k8s.Constraints`). A component
derives them here, from what it declares and never by naming a site
(`declared_constraints`), and every pod it renders states them, its
database's and its claims' movers' included. The home site is derived from:

-   **the requirement that it keeps working while the uplink is down**
    (`UPLINK_DOWN`), which a component declares of itself (cluster/
    architecture.md §1.1): with the uplink down the worker reaches no cloud
    node, so its pods run at home;
-   **the device its exposure's relay forwards to**
    (`conventions.routes.Device`), and **a reach of its namespace to a home
    address** (`kluster.lib.k8s.Reach` to an address on one of
    `conventions.SITE_NETWORKS`): KubeSpan carries the members' addresses
    alone, so no cloud node has a route to either;
-   **a raw port that answers on the worker's own address** (a `Port` whose
    `internet` side is `SiteForward`): the site's forward and pinhole end at
    that address, so a pod elsewhere receives none of the port's traffic;
-   **bulk egress** (`BulkEgress`): every path out of a cloud node leaves
    through that node's metered egress, the tunnel to the worker included
    (architecture.md §3.5).

The function takes the exposure the component hands `expose` and the
namespace it installs into, whose reaches the namespace records, so the
derivation reads the declarations themselves rather than a second copy of
them.

An exposure's home side derives nothing: while the uplink is up, a `lan`
VIP's connection reaches a backend on any node. Beside these, a pod that
requests the GPU is kept to a node offering it (`GPU_HOLD`), and a claim
keeps its pod to the claim's node (`components.apps.storage`); neither states
an affinity, since the scheduler reads both from the pod, and both hold the
pod at the held priority. A move's destination, which binds the claim in the
workload's stead, requests no GPU, so a workload that does hands each of its
claims on a node's shared disk (`kluster.lib.k8s.SHARED_DISK_CLASSES`)
`GPU_HOLD`, which names the label of the nodes the GPU plugin serves
(`kluster.components.gpu.GPU_NODE`), and the destination is held to them.
Those nodes offer `GPU_RESOURCE` while their GPU is bound to `i915`.

**A client of the portal reaches the issuer at its home address.** The
pod that serves an OpenID Connect client calls the issuer by its public name
to finish a sign-in, and carries a host alias of that name at the address the
`dns` stack's rewrite answers it with at home (`issuer_aliases`,
`conventions.sso.issuer`), so the call goes to the `lan` Gateway rather than
out to the public front.
"""

from __future__ import annotations

from dataclasses import dataclass
from ipaddress import IPv4Address, IPv6Address

import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.components.apps.exposure import Backend, Fronts, expose
from kluster.components.gpu import GPU_NODE, GPU_RESOURCE
from kluster.conventions.routes import Exposure, SiteForward
from kluster.lib.k8s import UNCONSTRAINED, ApplicationNamespace, Constraints, Keeper, at_home, kept

__all__ = (
    'GPU_HOLD',
    'UPLINK_DOWN',
    'Backend',
    'BulkEgress',
    'Fronts',
    'declared_constraints',
    'expose',
    'issuer_aliases',
)

#: The requirement a component declares of itself when it answers a client at
#: home at its home Gateway or VIP without the home uplink, while the worker
#: stays up (cluster/architecture.md §1.1). The declaration covers every pod
#: the component renders, and every component it calls while it answers
#: declares it in turn.
UPLINK_DOWN = 'keeps working while the uplink is down, which its component declares (cluster/architecture.md §1.1)'

#: What a pod that requests the GPU states: kept to a node that offers it,
#: which the scheduler reads from the request, so no affinity, and the held
#: priority. The nodes that offer it carry the label the GPU plugin's node
#: rule sets (`kluster.components.gpu.GPU_NODE`), which a move's destination,
#: the pod that binds a claim in the workload's stead, is held to, so the
#: workload hands each of its claims on a node's shared disk this hold too.
GPU_HOLD = kept(
    Keeper.DEVICE,
    f'requests the GPU ({GPU_RESOURCE}), which the nodes the GPU plugin serves offer',
    offered_on=GPU_NODE,
)


def issuer_aliases(issuer: conventions.sso.Issuer) -> list[k8s.core.v1.HostAliasArgs] | None:
    """The host aliases of a pod that signs in at the portal: the issuer's name at each of its addresses, or none where it has none.

    A client's server calls the issuer by its public name, which no resolver
    the pod asks answers with an address inside the cluster: the cluster's DNS
    passes a public name on to the public resolvers, Talos' defaults on the
    worker, which a pod at home reaches only through the uplink, as it does
    the proxy's edge their answer names, since the portal's row is proxied.
    The alias answers the name
    with the issuer's addresses in the pod's own `/etc/hosts`
    (`conventions.sso.issuer`). Every pod that serves a client of the portal
    carries it, through this function: a pod a component declares takes the
    list as it is, and a pod a chart renders takes its entries as the chart's
    value.
    """
    if not issuer.addresses:
        return None
    return [k8s.core.v1.HostAliasArgs(ip=str(address), hostnames=[issuer.host]) for address in issuer.addresses]


@dataclass(frozen=True)
class BulkEgress:
    """That a component's pods send bulk traffic out of the cluster, and what: they run at home, whose uplink is not metered."""

    reason: str

    def __post_init__(self) -> None:
        if not self.reason.strip():
            raise ValueError('bulk egress says what leaves: it takes a reason')


def _at_home_address(address: IPv4Address | IPv6Address) -> bool:
    """Whether `address` is on one of the networks the home gateway serves, which no cloud node has a route to."""
    return any(address in (network.v4 if address.version == 4 else network.v6) for network in conventions.SITE_NETWORKS)


def declared_constraints(
    exposure: Exposure | None,
    namespace: ApplicationNamespace,
    *,
    uplink_down: bool = False,
    bulk_egress: BulkEgress | None = None,
) -> Constraints:
    """The constraints a component's declarations derive, which every pod it renders states: the home site, or none.

    :param exposure: The exposure the component hands `expose`, whose device
        its relay forwards to, at a home address, and whose raw ports answer
        on the worker's own address where their `internet` side is
        `SiteForward`; `None` for a component that exposes nothing. Its rows'
        home sides derive nothing.
    :param namespace: The namespace the component installs into
        (`kluster.lib.k8s.application_namespace`), whose reaches it
        declared: one to an address on a network the home gateway serves
        holds it at home, and one elsewhere states nothing.
    :param uplink_down: That the component keeps working while the uplink is
        down (`UPLINK_DOWN`).
    :param bulk_egress: That its pods send bulk traffic out.
    """
    constraints = UNCONSTRAINED
    if uplink_down:
        constraints &= at_home(UPLINK_DOWN)
    device = exposure.device if exposure is not None else None
    if device is not None:
        constraints &= at_home(f'relays to the device at {device.address}, a home address no cloud node reaches')
    for port in exposure.ports if exposure is not None else ():
        if isinstance(port.internet, SiteForward):
            constraints &= at_home(
                f"answers {port.name!r} on the worker's own address, where the site's forward and pinhole end"
            )
    for reach in namespace.reaches:
        if _at_home_address(reach.address):
            constraints &= at_home(f'reaches {reach.address}, a home address no cloud node reaches: {reach.reason}')
    if bulk_egress is not None:
        constraints &= at_home(
            f'sends bulk traffic out, which leaves a cloud node through its metered egress: {bulk_egress.reason}'
        )
    return constraints
