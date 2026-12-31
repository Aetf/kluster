"""Node Feature Discovery and the Intel GPU device plugin: a node's GPU offered to pods as a resource.

Both are installed from the start, and the plugin is inert until the homelab
worker's GPU is bound to it, so binding it needs no `k8s-base` change
(declarative/cluster-infra.md §1, item 7). What keeps it inert is a node label.
The plugin's `GpuDevicePlugin` selects the nodes labeled `GPU_NODE_LABEL`, and
the one rule that sets the label is the plugin chart's own `NodeFeatureRule`,
which NFD evaluates on every node: an Intel display-class PCI device whose
kernel has `i915` or `xe` loaded or enabled. No node has one before the GPU is
bound, so the DaemonSet the operator creates for the plugin schedules nowhere.

NFD runs on every node regardless; it is the node-labeling half, and the GPU
plugin is its one consumer today.

**A pod states the GPU through `gpu_request` alone** (declarative/workloads.md
§1, "GPU"): one request per namespace, whose `pod_fields` the pod spec takes
and whose `resources` each container that uses the GPU takes. It is shaped for
a claim, the pod naming its claims and each container the claim it consumes,
and under the plugin it declares nothing and renders `GPU_RESOURCE` on the
container. So no component names the resource, and what the GPU is requested
as changes in this module alone.

**The plugin hands one GPU to several containers at once**, up to its share
cap (`gpu_values`), a removable layer of one value described where it is
written.

The operator runs the GPU's controller alone (`operator_values`), which also
keeps it out of every pod's creation: its chart registers a webhook on pods
only for an operator that runs SGX's (`templates/operator.yaml` at 0.37.3).

Its chart's serving certificate names no subject, and takes none as a value,
so a transform names one as the chart is installed (`named_certificate`).
The operator and the plugin's chart are given one image, at the operator's
release (`operator_values`, `gpu_values`), and the `GpuDevicePlugin` is
replaced when it changes (`made_anew`).

Both namespaces are `privileged` (cluster-infra.md §0), each with its reason
at its declaration: NFD's worker reads the host through host paths, and the
plugin mounts the host's `/dev`. The plugin's DaemonSet runs in the
operator's namespace, which is where the operator creates it.

**Both per-node agents run at `conventions.NODE_AGENT_PRIORITY_CLASS`**, so no
pod the scheduler places on their node, a held one preempting included, can
take their room. NFD's worker is given it through its chart. The plugin's
DaemonSet is the operator's, built from a manifest it embeds, and neither that
manifest nor `GpuDevicePlugin` names a class, so a mutating admission policy
sets it on that DaemonSet as the operator writes it (`plugin_priority`).
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, TypedDict, cast

import pulumi
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.lib.k8s import (
    Cpu,
    Estimate,
    LooserLevel,
    Measured,
    Memory,
    NodeClass,
    NodeRequirement,
    PodSecurity,
    Resources,
    Start,
    helm_chart,
    namespace,
)
from kluster.lib.versions import ChartPin
from putils import Component

__all__ = (
    'GPU_NODE',
    'GPU_NODE_LABEL',
    'GPU_PLUGIN',
    'GPU_RESOURCE',
    'OPERATOR_READ',
    'PLUGIN_PRIORITY_POLICY',
    'GpuPodFields',
    'GpuRequest',
    'IntelGpuPlugin',
    'NodeFeatureDiscovery',
    'PluginPriority',
    'gpu_request',
    'gpu_values',
    'made_anew',
    'named_certificate',
    'nfd_values',
    'operator_values',
    'plugin_daemonset',
    'plugin_priority',
)

#: The label the plugin chart's `NodeFeatureRule` sets on a node with an Intel
#: GPU, and that the plugin selects its nodes by.
GPU_NODE_LABEL = 'intel.feature.node.kubernetes.io/gpu'

#: The label and the value the plugin chart's `NodeFeatureRule` sets on a node
#: with an Intel GPU (`templates/gpu.yaml` of the pinned chart): the nodes the
#: plugin selects, and so the nodes that may offer `GPU_RESOURCE`.
GPU_NODE = NodeRequirement(GPU_NODE_LABEL, 'true')

#: The resource the plugin offers a GPU bound to `i915` as, which `GpuRequest`
#: renders on each container that uses the GPU. `i915` is the driver the
#: worker's image carries (`kluster.components.talos.image.HOMELAB_EXTENSIONS`);
#: a GPU bound to `xe` is offered as `gpu.intel.com/xe` instead.
GPU_RESOURCE = 'gpu.intel.com/i915'

#: The name of the `GpuDevicePlugin` the plugin's chart declares (`gpu_values`),
#: which the operator names the plugin's DaemonSet after.
GPU_PLUGIN = 'gpu'


class GpuPodFields(TypedDict):
    """What `GpuRequest` sets on a pod, typed, as the keyword arguments of `k8s.core.v1.PodSpecArgs`."""

    resource_claims: Sequence[k8s.core.v1.PodResourceClaimArgs] | None


@dataclass(frozen=True)
class GpuRequest:
    """The GPU as the pods of one namespace request it: what such a pod carries, and what each of its containers that uses the GPU does.

    The pod takes `pod_fields`, the claims it names, and each container that
    uses the GPU takes `resources`, its own `Resources` with the claim it
    consumes added. Under the device plugin there is no claim: the pod carries
    nothing for the GPU, and the container requests one `GPU_RESOURCE`, as its
    request and as its limit, which Kubernetes holds equal for a resource a
    device plugin offers.
    """

    def pod_fields(self) -> GpuPodFields:
        """What the pod carries for the GPU: no claim, under the device plugin."""
        return GpuPodFields(resource_claims=None)

    def resources(self, container: Resources) -> k8s.core.v1.ResourceRequirementsArgs:
        """The `resources` of a container that uses the GPU: its memory and CPU, as `container` states them, and the GPU."""
        rendered = container.rendered()
        return k8s.core.v1.ResourceRequirementsArgs(
            requests={**rendered['requests'], GPU_RESOURCE: '1'}, limits={**rendered['limits'], GPU_RESOURCE: '1'}
        )


def gpu_request(
    resource_name: str, *, namespace: pulumi.Input[str], opts: pulumi.ResourceOptions | None = None
) -> GpuRequest:
    """The request of the GPU that the pods in `namespace` use, one per namespace.

    It takes what an object of its own in the namespace is declared with, its
    resource name, the namespace and the options that order it, so that a
    request which declares one, a claim's, is a change to this module and to
    no caller. Under the device plugin it declares nothing.
    """
    return GpuRequest()


#: The day the two controllers below were read over (cluster/nodes.md §4.4).
_READ_OVER = '2026-12-24 14:10Z to 2026-12-25 14:10Z'

#: NFD's master, which labels each node with the features its worker found.
_NFD_MASTER_RESOURCES = Resources(
    Memory(request=16, limit=128),
    Cpu(request=10, limit=100),
    Estimate(
        "a reading on this cluster holds the requests and not the limits, since it was taken under the chart's 4Gi and "
        f'under no CPU limit. Over {_READ_OVER}, on a control plane, its own memory had a median of 12.5 MiB and a '
        'peak of 18.1 MiB, its working set peaked at 38.5 MiB, and its CPU rate had a 99th percentile of 0.0005 cores '
        'and a peak of 0.0007. The memory limit holds its 58.9 MiB binary beside that peak, with over a third to '
        "spare; its start's heap is unread. Its CPU is bounded and not read: its start on cp3 at 2026-12-20 23:52Z was "
        'ready in 9 s, which on two cores is 18 CPU-seconds at most, or 180 s at the 100m limit, and its startup '
        'probe allows 300'
    ),
)

#: The Intel operator's manager.
_OPERATOR_RESOURCES = Resources(
    Memory(request=24, limit=120),
    Cpu(request=10, limit=100),
    Measured(
        working_set=80.6,
        memory_limit=120,
        cpu=0.0034,
        cpu_limit=100,
        throttled=2.13,
        kills=0,
        nodes=(NodeClass.WORKER,),
        window=_READ_OVER,
        source="this cluster's metrics store, `vmsingle-monitoring-victoria-metrics-k8s-stack`",
        start=Start.bounded(
            binary=56.2,
            heap=19.0,
            cpu_limit=100,
            seconds=10,
            nodes=(NodeClass.WORKER,),
            window=55,
            source='the start on the worker at 2026-12-25 09:17Z',
        ),
        note=(
            'its own memory had a median of 21.6 MiB, and its CPU rate a 99th percentile of 0.0032 cores, each the '
            'highest of its pods, which the requests are, rounded up. Its chart selects amd64 nodes, so it runs on '
            'the worker alone'
        ),
    ),
)


def nfd_values() -> dict[str, object]:
    """NFD's values: its post-delete cleanup, a hook, off, its worker's priority class and its master's resources.

    The cleanup is a Helm hook, which `helm.v4.Chart` drops, so it is switched
    off rather than left to vanish (cluster-infra.md §1.2). It would remove
    the labels NFD set from the nodes once the chart is uninstalled; without
    it, a destroy leaves them on the nodes, where nothing selects them once
    the plugin is gone too.

    The worker is a per-node agent its DaemonSet keeps on its node, which the
    chart leaves at no class, and so at 0, where a pod held to that node
    could preempt it.

    Its garbage collector keeps the chart's figures, which hold no CPU limit.
    The chart renders one set at `gc.resources.limits.cpu`, a path
    `packages/crds/chart-values.json` does not hold until `TEMPLATE_READ`
    (`kluster.scripts.update_crds.values`) declares it.
    """
    return {
        'postDeleteCleanup': False,
        'master': {'resources': _NFD_MASTER_RESOURCES.rendered()},
        'worker': {'priorityClassName': conventions.NODE_AGENT_PRIORITY_CLASS},
    }


#: Where the plugin's images are published, as its chart's `image.hub` takes it.
_PLUGIN_HUB = 'intel'


def operator_values(release: str) -> dict[str, object]:
    """The operator's values: of the device kinds it can run, the GPU's controller alone; the plugin's image at `release`, its own; and its manager's resources.

    An operator raises a `GpuDevicePlugin` whose image is older than the oldest
    it supports, so that a plugin whose object nobody moves is not left behind,
    and writes the image into the object. The variable names the image it takes
    instead (`INTEL_GPU_PLUGIN_SHA`, "Upgrade" in its
    `cmd/operator/README.md`), ahead of any the object states, so it is the one
    the plugin's chart is given (`gpu_values`). Without it, v0.37.3 raises to
    0.37.1, which finds no GPU under the mounts v0.37.3 gives it
    (intel/intel-device-plugins-for-kubernetes#2430), and the chart's own write
    is refused as a conflict.
    """
    return {
        'manager': {
            'devices': {'gpu': True},
            'extraEnv': [{'name': 'INTEL_GPU_PLUGIN_SHA', 'value': f'{_PLUGIN_HUB}/intel-gpu-plugin:{release}'}],
        },
        'resources': _OPERATOR_RESOURCES.rendered(),
    }


def gpu_values(release: str) -> dict[str, object]:
    """The plugin's values: its image at `release`, the operator's; its nodes selected by the label its own `NodeFeatureRule` sets; and its share cap."""
    return {
        'name': GPU_PLUGIN,
        'image': {'hub': _PLUGIN_HUB, 'tag': release},
        'nodeFeatureRule': True,
        'nodeSelector': {GPU_NODE.key: GPU_NODE.value},
        'sharedDevNum': _SHARE_CAP,
    }


# -- The share cap: a layer over the plugin standing in for a resource driver --
#
# The plugin offers each GPU as `sharedDevNum` units of `GPU_RESOURCE`, one for
# each container it may hand the GPU to at once, and the chart's default is 1:
# a second container that requests the GPU waits Pending while the first
# holds it. The cap is a layer because the plugin stands in for Intel's GPU
# resource driver, whose releases through gpu-v0.12.1 allocate a GPU to one
# claim at a time (intel/intel-resource-drivers-for-kubernetes#79). It is
# removed with the plugin, once a release publishes a GPU that more than one
# claim may be allocated and that driver allocates the A380 instead;
# `GpuRequest` is then a claim, and no caller changes. That release is a third
# party's, which nothing here observes, so this condition is the whole guard.
# Removing the layer deletes `_SHARE_CAP`, its entry in `gpu_values` with the
# docstring's "and its share cap", the module docstring's paragraph on the
# cap, and the sentences on the cap in declarative/cluster-infra.md §1, item 7.

#: How many containers the plugin hands one GPU to at once. It is a cap and
#: not a budget: the plugin divides nothing of the card among them, so the
#: value bounds only how many containers may hold the GPU concurrently. It is
#: set above the standing GPU consumers — rollouts whose successor starts
#: beside its predecessor included — with headroom for additional consumers
#: and ad-hoc runs without moving the cap.
_SHARE_CAP = 8


# -- The plugin's class: a layer over an upstream gap --------------------------
#
# The layer `plugin_priority` describes. Removing it deletes:
#
# -   this section, from here to `named_certificate`'s;
# -   its four names in `__all__` (`PLUGIN_PRIORITY_POLICY`, `PluginPriority`,
#     `plugin_daemonset`, `plugin_priority`), and the imports only it uses:
#     `json`, `dataclass` and `pulumi_kubernetes`;
# -   in `IntelGpuPlugin`, the call that sets `self.priority`, the
#     `*self.priority.resources` in the plugin chart's `depends_on`, and the
#     docstring's sentence on the policy;
# -   the module docstring's sentence on the plugin's DaemonSet;
# -   the sentences on the policy in declarative/cluster-infra.md §1, item 7;
# -   the section on the plugin's class in `tests/test_operators.py`, its
#     tripwire included;
# -   the operator chart's renovate note on the DaemonSet's name.

#: The name of the DaemonSet in the manifest the operator embeds and builds
#: each plugin's from (`deployments/gpu_plugin/base/intel-gpu-plugin.yaml` at
#: v0.37.3).
_PLUGIN_DAEMONSET_BASE = 'intel-gpu-plugin'

#: The label the API server sets on every namespace, holding its name.
_NAMESPACE_NAME_LABEL = 'kubernetes.io/metadata.name'

#: The mutating admission policy that sets the plugin's class, and its binding.
PLUGIN_PRIORITY_POLICY = 'intel-gpu-plugin-priority'


def plugin_daemonset(plugin: str) -> str:
    """The name of the DaemonSet the operator creates for the `GpuDevicePlugin` named `plugin`.

    `NewDaemonSet` in the operator's `pkg/controllers/gpu/controller.go` at
    v0.37.3 names it `SuffixedName(<the embedded manifest's name>, <the
    plugin's name>)`, and `SuffixedName` (`pkg/controllers/reconciler.go`)
    joins the two with a `-`.
    """
    return f'{_PLUGIN_DAEMONSET_BASE}-{plugin}'


@dataclass(frozen=True)
class PluginPriority:
    """What `plugin_priority` emitted: the policy that sets the plugin's class, and its one binding."""

    policy: k8s.admissionregistration.v1.MutatingAdmissionPolicy
    binding: k8s.admissionregistration.v1.MutatingAdmissionPolicyBinding

    @property
    def resources(self) -> list[pulumi.Resource]:
        """Both, for what has to be installed behind them."""
        return [self.policy, self.binding]


def plugin_priority(resource_name: str, *, plugin: str, opts: pulumi.ResourceOptions | None = None) -> PluginPriority:
    """The policy that puts the DaemonSet the operator creates for `plugin` at the class per-node agents run at, and its binding.

    **A layer over an upstream gap, removed whole.** The operator builds the
    plugin's DaemonSet from a manifest it embeds, which names no class, and
    `GpuDevicePlugin` has no field to give it one (`NewDaemonSet` in its
    `pkg/controllers/gpu/controller.go`, from v0.36.0 through v0.37.3). It is
    removed once `GpuDevicePlugin` gains a priority class field, which
    `gpu_values` then sets; the list above the layer is what the removal
    deletes. The operator's definition is bundled with the
    program, and a test reads it and goes red once it takes such a field.
    The detour leans on two things of the operator's that no test of ours
    can observe, the DaemonSet's name and its namespace, so an operator bump
    re-reads `NewDaemonSet`, as the chart's renovate note says.

    The policy matches the creates and updates of one DaemonSet, the one the
    operator derives from `plugin`'s name, in the operator's namespace, and
    applies the class onto its pod template, on every write the API server
    admits once it has taken the policy in. That is the boundary of the
    guarantee. The program installs the plugin's chart behind the policy and
    its binding, which orders the writes to the API, while the API server
    takes the policy in through its informers, after its write. And the
    operator writes the DaemonSet only when it creates it and when one of
    the fields it compares differs: the image, the volumes and their mounts,
    the init container, the node selector, the arguments, the tolerations
    (`UpdateDaemonSet`) or the service account (`Reconcile`). So a
    DaemonSet written before the policy took effect, or before this layer
    existed, keeps no class until its next write, and
    `kubectl rollout restart` is such a write: a patch, which the policy
    matches as an update (declarative/cluster-infra.md §1, item 7). A
    failure to apply refuses the write (`failurePolicy: Fail`), which
    leaves the plugin unscheduled, its `GpuDevicePlugin` naming no
    DaemonSet and the operator logging the refusal, rather than scheduled
    at 0.
    """
    a = k8s.admissionregistration.v1
    priority_class = json.dumps(conventions.NODE_AGENT_PRIORITY_CLASS)
    configuration = (
        'Object{spec: Object.spec{template: Object.spec.template{spec: Object.spec.template.spec{'
        f'priorityClassName: {priority_class}'
        '}}}}'
    )
    policy = a.MutatingAdmissionPolicy(
        resource_name,
        metadata=k8s.meta.v1.ObjectMetaArgs(name=PLUGIN_PRIORITY_POLICY),
        spec=a.MutatingAdmissionPolicySpecArgs(
            failure_policy='Fail',
            match_constraints=a.MatchResourcesArgs(
                namespace_selector=k8s.meta.v1.LabelSelectorArgs(
                    match_labels={_NAMESPACE_NAME_LABEL: conventions.INTEL_DEVICE_PLUGINS_NAMESPACE}
                ),
                resource_rules=[
                    a.NamedRuleWithOperationsArgs(
                        api_groups=['apps'],
                        api_versions=['v1'],
                        operations=['CREATE', 'UPDATE'],
                        resources=['daemonsets'],
                        resource_names=[plugin_daemonset(plugin)],
                    )
                ],
            ),
            mutations=[
                a.MutationArgs(
                    patch_type='ApplyConfiguration',
                    apply_configuration=a.ApplyConfigurationArgs(expression=configuration),
                )
            ],
            reinvocation_policy='Never',
        ),
        opts=opts,
    )
    binding = a.MutatingAdmissionPolicyBinding(
        resource_name,
        metadata=k8s.meta.v1.ObjectMetaArgs(name=PLUGIN_PRIORITY_POLICY),
        spec=a.MutatingAdmissionPolicyBindingSpecArgs(policy_name=PLUGIN_PRIORITY_POLICY),
        opts=pulumi.ResourceOptions.merge(opts, pulumi.ResourceOptions(depends_on=[policy])),
    )
    return PluginPriority(policy=policy, binding=binding)


# -- The serving certificate's subject: a layer over an upstream gap -----------
#
# The layer `named_certificate` describes. Removing it deletes:
#
# -   this section, from here to `made_anew`'s;
# -   its name in `__all__`, and the imports only it uses: `Mapping`, `Any`
#     and `cast`;
# -   in `IntelGpuPlugin`, the `transforms` the operator's chart is installed
#     with;
# -   the module docstring's paragraph on the serving certificate;
# -   the section on it in `tests/test_operators.py`, but for `transformed`,
#     and its clause in the module docstring.
#
# Of this layer and the next, the one removed last takes with it what both
# use in the tests: `transformed`, with the imports `Awaitable` and `pulumi`.

#: The fields of a `Certificate`'s spec that name its subject.
_SUBJECT_FIELDS = frozenset({'commonName', 'subject', 'literalSubject'})


def named_certificate(args: pulumi.ResourceTransformArgs) -> pulumi.ResourceTransformResult | None:
    """The transform the operator's chart is installed with: its `Certificate` is named, by its own object's name.

    **A layer over an upstream gap, removed whole.** The chart's `Certificate`
    for the operator's webhook, whose issuer is self-signed, names no subject,
    and no value of the chart reaches it (`templates/operator.yaml`, from
    0.36.0 through 0.37.3). A self-signed certificate's issuer is its subject,
    so this one has an empty issuer DN, which RFC 5280 forbids
    (§4.1.2.4) and cert-manager reports as `BadConfig` (`Sign` in
    `pkg/controller/certificaterequests/selfsigned/selfsigned.go` at
    v1.21.1). The common name set here fills both. No client reads it: the
    API server verifies the webhook's address against the DNS names, which
    stay the chart's.

    It is removed once the chart's `Certificate` names its subject itself.
    The layer is its own tripwire: it refuses such a `Certificate`, so the
    preview of the chart's bump fails, naming the layer.

    A changed name has cert-manager issue the certificate again under a new
    key, as a renewal does, and the webhook overlaps as it does then
    (credentials.md §5.5).
    """
    props = cast('Mapping[str, Any]', args.props)
    if props.get('kind') != 'Certificate':
        return None
    spec = cast('Mapping[str, Any]', props['spec'])
    name = cast('Mapping[str, Any]', props['metadata'])['name']
    if named := sorted(_SUBJECT_FIELDS & spec.keys()):
        raise ValueError(
            f'the operator chart names the subject of its certificate {name!r} itself ({", ".join(named)}): '
            'remove `named_certificate` and the rest of its layer in `components.gpu`'
        )
    return pulumi.ResourceTransformResult(props={**props, 'spec': {**spec, 'commonName': name}}, opts=args.opts)


# -- The plugin made anew: a layer over an upstream gap ------------------------
#
# The layer `made_anew` describes. Removing it deletes:
#
# -   this section, from here to `NodeFeatureDiscovery`;
# -   its two names in `__all__`, and the import only it uses, `re`;
# -   in `IntelGpuPlugin`, the `transforms` the plugin's chart is installed
#     with;
# -   the module docstring's clause on the replacement;
# -   the sentences on it in declarative/cluster-infra.md §1, item 7;
# -   the section on it in `tests/test_operators.py`, with the imports only it
#     uses, `gpu`, `Versions` and `read_versions`, and its clause in the module
#     docstring.

#: The releases of the operator whose source `made_anew` was read at, which
#: `tests/test_operators.py` holds the chart's pin to.
OPERATOR_READ = ('0.36.0', '0.37.3')


def made_anew(args: pulumi.ResourceTransformArgs) -> pulumi.ResourceTransformResult | None:
    """The transform the plugin's chart is installed with: the `GpuDevicePlugin` is replaced, deleted first, when its image changes.

    **A layer over an upstream gap, removed whole.** The operator makes the
    plugin's DaemonSet whole from a manifest it embeds, and changes in one that
    stands a few of its fields alone (`UpdateDaemonSet` in its
    `pkg/controllers/gpu/controller.go`). What a release changes beside them,
    v0.37.0 the memory limit and v0.37.1 the mount of an API token, reaches no
    DaemonSet that stands, and no setting of the operator has it rewrite one.
    The operators before v0.37.3 leave the volumes and their mounts as they
    stand too, which the way back to one of them turns on. The DaemonSet goes
    with the object that owns it, so a new object brings a whole one.

    Until the new plugin has registered, the node offers no GPU. A pod that
    has it keeps it, and one that starts meanwhile waits.

    It is removed once the operator writes the resources and the token's mount
    of a DaemonSet that stands. A release that nobody has read for that is red
    (`OPERATOR_READ`).
    """
    # Whatever version the chart renders it at.
    if not re.fullmatch(r'kubernetes:deviceplugin\.intel\.com/\w+:GpuDevicePlugin', args.type_):
        return None
    replaced = pulumi.ResourceOptions(replace_on_changes=['spec.image'], delete_before_replace=True)
    return pulumi.ResourceTransformResult(props=args.props, opts=pulumi.ResourceOptions.merge(args.opts, replaced))


class NodeFeatureDiscovery(Component, pulumi_type='kluster:gpu:NodeFeatureDiscovery'):
    """NFD and its definitions, from the chart's pin, in a namespace of their own.

    `after` is what NFD is installed behind. It is stated on the children
    rather than left to the component's own `depends_on`, which Pulumi does
    not push down to a component's children.
    """

    def __init__(
        self,
        name: str,
        *,
        chart: ChartPin,
        after: Sequence[pulumi.Resource],
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        super().__init__(name, opts=opts)
        behind = self.child_opts(depends_on=list(after))

        self.namespace = namespace(
            f'{name}-namespace',
            name=conventions.NFD_NAMESPACE,
            looser=LooserLevel(
                level=PodSecurity.PRIVILEGED,
                reason="the worker reads the host's `/boot`, `/sys`, `/proc/swaps`, libraries, OS release and "
                'local feature files through host paths, which `baseline` refuses',
            ),
            opts=behind,
        )
        self.chart = helm_chart(
            name, pin=chart, namespace=self.namespace.metadata.name, values=nfd_values(), opts=behind
        )

        self.register_outputs({})


class IntelGpuPlugin(Component, pulumi_type='kluster:gpu:IntelGpuPlugin'):
    """The Intel device-plugin operator and the `GpuDevicePlugin` it runs, each from its pin.

    `after` is what both are installed behind, and it has to hold cert-manager
    and NFD: the operator's chart declares a cert-manager `Issuer` and
    `Certificate` for its webhook, and the plugin's chart declares NFD's
    `NodeFeatureRule`s. The plugin's chart is behind the operator's too, which
    defines the `GpuDevicePlugin` and admits it through its webhook, and
    behind the policy that sets its DaemonSet's class (`plugin_priority`),
    so the operator's writes carry the class once the API server has taken
    the policy in; `plugin_priority` says what that leaves out. Each is
    stated on the children rather than left to the component's own
    `depends_on`, which Pulumi does not push down to a component's children.

    The operator's image is published for amd64 alone and its chart selects
    amd64 nodes, so it runs only on the homelab worker: an `up` that changes
    either chart needs the worker Ready, since the operator's Deployment and
    the webhook that admits the `GpuDevicePlugin` are both on it.
    """

    def __init__(
        self,
        name: str,
        *,
        operator_chart: ChartPin,
        gpu_chart: ChartPin,
        after: Sequence[pulumi.Resource],
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        super().__init__(name, opts=opts)
        behind = self.child_opts(depends_on=list(after))

        self.namespace = namespace(
            f'{name}-namespace',
            name=conventions.INTEL_DEVICE_PLUGINS_NAMESPACE,
            looser=LooserLevel(
                level=PodSecurity.PRIVILEGED,
                reason="the plugin's DaemonSet, which the operator creates in this namespace, mounts the host's `/dev`, "
                'which `baseline` refuses',
            ),
            opts=behind,
        )
        self.operator = helm_chart(
            f'{name}-operator',
            pin=operator_chart,
            namespace=self.namespace.metadata.name,
            values=operator_values(operator_chart.version),
            opts=pulumi.ResourceOptions.merge(behind, pulumi.ResourceOptions(transforms=[named_certificate])),
        )
        self.priority = plugin_priority(f'{name}-priority', plugin=GPU_PLUGIN, opts=behind)
        self.gpu = helm_chart(
            f'{name}-gpu',
            pin=gpu_chart,
            namespace=self.namespace.metadata.name,
            values=gpu_values(operator_chart.version),
            opts=self.child_opts(depends_on=[*after, self.operator, *self.priority.resources], transforms=[made_anew]),
        )

        self.register_outputs({})
