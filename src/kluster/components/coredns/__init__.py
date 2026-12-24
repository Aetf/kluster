"""The cluster's DNS: a replica on each site, and the `kube-dns` Service preferring the one at its client's site.

Why the cluster's DNS answers on each site, and how these patches do it, is
declarative/cluster-infra.md §2, "The cluster's DNS answers on each site".
This module holds the contract and the sources each statement there rests
on.

**Two fields are added to Talos' objects.** The objects are those of Talos'
bootstrap manifest (`k8stemplates/coredns.go` at v1.13.9, commit
`3ebd10a7c1bd`): the `coredns` Deployment, L217–389, which pins two
replicas, L232, and places them by a preferred anti-affinity over the
hostname alone, L251–274; and the `kube-dns` Service, L23–87; both in
`kube-system`. The Deployment gains a topology spread over
`conventions.SITE_LABEL` that keeps one replica at each site. The Service
gains `trafficDistribution: PreferSameZone`, so a client resolves at the
replica on its own site while that replica serves, and at any replica while
none at its site does (Cilium's `pkg/loadbalancer/writer/writer.go`
L582–616 at v1.20.4, honored through `loadBalancer.serviceTopology` in
`components.cilium`). The zone is the site: the EndpointSlice controller
reads a node's zone from the label `SITE_LABEL` names.

**It is a layer over Talos' objects, not the manifest taken over.** Each
object is patched by server-side apply (`DeploymentPatch`, `ServicePatch`)
under a field manager of its own, `FIELD_MANAGER`, and the patch names only
fields the manifest does not set, so Talos keeps writing every field it
owns and nothing here restates one. The patch does not force: where a later
manifest sets one of these fields, the next apply fails on the conflict
with `talos`, naming the field, rather than taking it back. The Talos and
Kubernetes behavior this rests on:

- machined applies a bootstrap manifest only while its object is missing
  (`controllers/k8s/manifest_apply.go` L335–347).
- `talosctl upgrade-k8s` applies the manifest again by server-side apply
  as the field manager `talos` (`pkg/cluster/kubernetes/talos_managed.go`
  L163–165 and L511–566; `constants.go` L1134–1135) when every node runs
  Talos 1.13 or later (`compatibility/talos_version.go` L144–147), and a
  server-side apply removes only fields its own manager held and the
  applied object omits
  (https://kubernetes.io/docs/reference/using-api/server-side-apply/).
- That apply forces ownership (`fluxcd/pkg` `ssa/manager_apply.go`
  L370–376 at `ssa/v0.73.0`, the version `go-kubernetes` v0.2.38
  requires), so a field a later manifest sets moves to `talos`.
- machined recreates a deleted object, and `upgrade-k8s` with forced
  manifests deletes and recreates one whose change touches an immutable
  field (`ssa/manager_apply.go` L132 and L210).

The layer is this module and the line in `k8s-base` that declares it.
Deleting the component releases the patched fields, which return to their
defaults, and Talos' objects stand as its manifest writes them.

**CoreDNS's memory figures stay Talos'.** The manifest requests 70 MiB,
limits the container to 170 and gives the Go runtime a soft limit of 161
(`GOMEMLIMIT`; L294–308), and the kubelet's threshold under that limit is 160
(declarative/physical.md §2), so the kernel slows CoreDNS 1 MiB before its
runtime collects harder. The runtime collects each time its heap has doubled,
so the two figures matter only once its live memory is past half of them,
about 80 MiB. Closing that 1 MiB takes a field the manifest sets, the
request, the limit or `GOMEMLIMIT`: a patch of one conflicts with `talos`
unless it forces, and the next `upgrade-k8s` takes a forced one back. Nor has
the machine configuration a setting for them, since its `cluster.coreDNS`
holds `disabled` and `image` alone (`CoreDNS` in
`pkg/machinery/config/types/v1alpha1/v1alpha1_types.go`).

**An apply that rolls CoreDNS out fails while the worker is down.** The
home replica then stays `Pending` rather than moving to the cloud site. The
patch waits for the Deployment's rollout, as a Deployment's apply does, so
a patch applied then fails on that wait rather than reporting a rollout
that has not finished. `talosctl upgrade-k8s` waits for what it changes to
reconcile, failing fast (`talos_managed.go` L574–580), so an upgrade that
changes CoreDNS, run then, fails the same wait.
"""

from __future__ import annotations

from collections.abc import Sequence

import pulumi
import pulumi_kubernetes as k8s

from kluster import conventions
from putils import Component

__all__ = (
    'DEPLOYMENT',
    'FIELD_MANAGER',
    'NAMESPACE',
    'POD_LABELS',
    'SERVICE',
    'CoreDnsPerSite',
)

#: The namespace Talos' manifest puts CoreDNS in.
NAMESPACE = 'kube-system'

#: The Deployment Talos' manifest names CoreDNS, and the Service in front of it.
DEPLOYMENT = 'coredns'
SERVICE = 'kube-dns'

#: The label Talos' manifest puts on CoreDNS's pods (`coredns.go` L246–248):
#: the pods the spread counts.
POD_LABELS = {'k8s-app': 'kube-dns'}

#: The field manager both patches apply as, which is what a reader of an
#: object's `managedFields` sees owning the fields this layer sets.
FIELD_MANAGER = 'kluster-coredns'

#: The annotation the Kubernetes provider reads a patch's field manager from.
_PATCH_FIELD_MANAGER = 'pulumi.com/patchFieldManager'

#: The label the Deployment controller puts on each replica set's pods, a
#: hash of the pod template: the spread counts one replica set at a time.
_POD_TEMPLATE_HASH = 'pod-template-hash'


class CoreDnsPerSite(Component, pulumi_type='kluster:coredns:CoreDnsPerSite'):
    """CoreDNS spread one replica per site, and `kube-dns` preferring the replica at its client's site.

    `after` is what the patches are applied behind: Cilium, without which
    no pod of the Deployment's rollout becomes ready. It is stated on each
    child rather than left to the component's own `depends_on`, which
    Pulumi does not push down to a component's children.
    """

    def __init__(
        self,
        name: str,
        *,
        after: Sequence[pulumi.Resource],
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        super().__init__(name, opts=opts)

        def metadata(object_name: str) -> k8s.meta.v1.ObjectMetaPatchArgs:
            # No `pulumi.com/patchForce`: a conflict with the manager `talos`
            # must fail the apply, not be taken (module docstring).
            return k8s.meta.v1.ObjectMetaPatchArgs(
                name=object_name,
                namespace=NAMESPACE,
                annotations={_PATCH_FIELD_MANAGER: FIELD_MANAGER},
            )

        self.deployment = k8s.apps.v1.DeploymentPatch(
            name,
            metadata=metadata(DEPLOYMENT),
            spec=k8s.apps.v1.DeploymentSpecPatchArgs(
                template=k8s.core.v1.PodTemplateSpecPatchArgs(
                    spec=k8s.core.v1.PodSpecPatchArgs(
                        topology_spread_constraints=[
                            k8s.core.v1.TopologySpreadConstraintPatchArgs(
                                topology_key=conventions.SITE_LABEL,
                                max_skew=1,
                                when_unsatisfiable='DoNotSchedule',
                                label_selector=k8s.meta.v1.LabelSelectorPatchArgs(match_labels=POD_LABELS),
                                # A rollout ends one new pod per site
                                # (declarative/cluster-infra.md §2).
                                match_label_keys=[_POD_TEMPLATE_HASH],
                                # The default, stated: a site whose node cannot
                                # take the pod still counts, so its replica
                                # waits there rather than doubling up at the
                                # other site.
                                node_taints_policy='Ignore',
                            )
                        ],
                    ),
                ),
            ),
            opts=self.child_opts(depends_on=list(after)),
        )

        self.service = k8s.core.v1.ServicePatch(
            name,
            metadata=metadata(SERVICE),
            spec=k8s.core.v1.ServiceSpecPatchArgs(traffic_distribution='PreferSameZone'),
            opts=self.child_opts(depends_on=list(after)),
        )

        self.register_outputs({})
