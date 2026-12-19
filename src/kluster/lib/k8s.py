"""Kubernetes helpers for the `k8s-base` and `apps` stacks.

What both stacks need: checking the kubeconfig their Kubernetes provider is
opened with and reading when its client certificate expires, installing a pinned upstream chart with its objects created in
the order they need (`kluster.lib.install_order`), reaching into what one
rendered, creating a namespace at its Pod Security level, declaring the
ConfigMap a running container reads at its start (`immutable_config_map`),
declaring a SealedSecret in the shape
[declarative/cluster-infra.md](../../docs/declarative/cluster-infra.md) §1.1
fixes -- for a row of the sealed census, from the row -- labeling a
Service into a Cilium load-balancer pool, and stating the constraints on the
nodes a pod may run on, typed or as JSON (`Constraints`), which every
component that runs a pod states, the platform's as well as the applications',
with the home site's node selector (`HOME_NODE_SELECTOR`) for a volume that
only the home site reaches, and building a container's memory and CPU on the
evidence they rest on (`Resources`). Anything specific to one component
belongs with that component, not here. A pinned release manifest is fetched
by `kluster.lib.release_assets`, which imports no bindings, so `update_crds`
can run it while it regenerates them.

These are functions returning provider resources rather than subclasses of
them. A subclass buys nothing over a call — the resource is the resource — and
it costs the caller's ability to see, in one place, exactly which arguments
were passed to the provider.
"""

from __future__ import annotations

import base64
import datetime as dt
import fnmatch
import json
import string
import sys
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from ipaddress import IPv4Address, IPv4Network, IPv6Address, IPv6Network, ip_network
from typing import Annotated, Any, Literal, TypedDict, cast

import pulumi
import pulumi_crds as crds
import pulumi_kubernetes as k8s
from cryptography import x509
from pulumi.runtime.rpc import UNKNOWN as UNKNOWN_SENTINEL
from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from kluster import conventions
from kluster.conventions.sealed import SealedValue, SealingScope
from kluster.lib import install_order
from kluster.lib.config import ShapeRefused, text
from kluster.lib.secret import Secret
from kluster.lib.versions import ChartPin

__all__ = (
    'HOME_NODE_SELECTOR',
    'HOME_NODE_SELECTOR_JSON',
    'INGRESS_ENTITY',
    'KUBECONFIG_KEY',
    'NODE_ENTITIES',
    'NON_NODE_CLUSTER_RANGES',
    'POD_SECURITY_ENFORCE_LABEL',
    'PRIVATE_SPACE',
    'REMOTE_NODE_ENTITY',
    'SHARED_DISK_CLASSES',
    'UNCONSTRAINED',
    'ApiClients',
    'ApplicationNamespace',
    'Architecture',
    'BackedVolumeBesideNodeVolume',
    'Basis',
    'Ciphertext',
    'Constraint',
    'Constraints',
    'Cpu',
    'Estimate',
    'HomeSite',
    'Keeper',
    'Kept',
    'Legacy',
    'LegacyNode',
    'LooserLevel',
    'Measured',
    'Memory',
    'MovingVolumeBesideVolume',
    'NodeClass',
    'NodeRequirement',
    'PodFields',
    'PodSecurity',
    'PortedSecret',
    'Reach',
    'Resources',
    'SealingScope',
    'SecretTemplate',
    'Start',
    'TwoBackedVolumes',
    'Unprobed',
    'application_namespace',
    'at_home',
    'await_admission_path',
    'client_certificate_expiry',
    'find_rendered',
    'helm_chart',
    'immutable_config_map',
    'in_denied_space',
    'kept',
    'kubeconfig_from',
    'lb_pool_labels',
    'namespace',
    'on_architecture',
    'pick_resource',
    'rendered_template',
    'restricted_container',
    'restricted_pod',
    'sealed_ciphertext',
    'sealed_secret',
    'sealed_value',
    'writer_annotations',
)


#: Where the `k8s-base` and `apps` programs read the cluster-admin kubeconfig:
#: a config secret of each stack's own, in this project's namespace, as every
#: credential a program opens a provider with is (rfc-002 §8.1). It is
#: generated in the `physical` stack's state, and a StackReference cannot carry
#: it here: `physical` is encrypted under a passphrase of its own (rfc-005
#: §5.1), and a StackReference elides every secret output the reading stack
#: cannot decrypt. So `credentials derived sync --only kubeconfig` copies it out
#: of that state into both stacks' configuration (credentials.md §3), under this
#: key, which the slot map names as its target.
KUBECONFIG_KEY = 'kubeconfig'

#: What fills `KUBECONFIG_KEY`, named in every refusal below.
_FILLED_BY = f'`credentials derived sync --only {KUBECONFIG_KEY}`'


@dataclass(frozen=True)
class PortedSecret:
    """A legacy SealedSecret whose ciphertext is copied as it is: its name, the namespace it is sealed to, its data keys.

    The `kubeseal` ciphertext of a legacy Secret an application keeps,
    sealed namespace-wide against the legacy key (declarative/workloads.md
    §5). It is held where a census row's is, under `CONFIG_KEY` by its name
    and then by each data key, but it has no row: nothing here seals it, and
    the component that declares it is its one reader, so that component
    holds the instance, naming the Secret and the namespace it was sealed to
    (`conventions.sealed`).
    """

    name: str
    """The legacy Secret's name, which its ciphertext is held under."""
    namespace: str
    """The namespace the legacy key sealed it to, the only one it opens in."""
    keys: tuple[str, ...]
    """The keys of the Secret's data, each sealed on its own."""
    scope: SealingScope = SealingScope.NAMESPACE_WIDE
    """What every legacy Secret is sealed at."""

    def path(self, key: str) -> str:
        """Where the ciphertext of `key` is held (`conventions.sealed.config_path`); refused for a key it does not carry."""
        return conventions.sealed.config_path(self.name, self.keys, key)


def kubeconfig_from(configured: pulumi.Output[str] | None) -> pulumi.Output[str]:
    """The kubeconfig a stack's configuration holds, refused unless it is one a provider can open.

    `configured` is what the program read under `KUBECONFIG_KEY` with
    `get_secret`, at the line that builds its Kubernetes provider; this reads
    no configuration itself. Absent, it is refused here and now, naming the
    command that fills it -- `require_secret` would refuse too, but by telling
    the operator to `pulumi config set` a value by hand, which is the copy the
    command exists to make. Present, it can still be no kubeconfig:

    -   an empty or blank string;
    -   Pulumi's unknown sentinel, which a targeted apply of `physical` exports
        as an ordinary string (framework/pulumi.md §1.4), should a copy ever
        carry it here -- the command refuses to.

    The provider reads a kubeconfig it cannot load as an unreachable cluster,
    so a preview of plain resources would go green over nothing; one that is
    handed no kubeconfig at all falls back to `$KUBECONFIG` and then
    `~/.kube/config`, so an `up` from a shell holding another cluster's would
    act on that cluster. So the value is checked where it is read, and the run
    stops naming what it found and never the value.
    """
    if configured is None:
        raise ValueError(
            f"this stack's configuration holds no {KUBECONFIG_KEY!r}, so no Kubernetes provider is opened; "
            f"{_FILLED_BY} copies it in from the physical stack's state once physical has been applied"
        )
    return configured.apply(_usable_kubeconfig)


def _usable_kubeconfig(value: object) -> str:
    """`value` if it is a kubeconfig, else a refusal saying what it is -- never the value itself."""
    if isinstance(value, str) and value.strip() and value != UNKNOWN_SENTINEL:
        return value
    if value == UNKNOWN_SENTINEL:
        found = (
            "Pulumi's unknown sentinel, which a targeted apply of `physical` exports for a value it did not "
            'produce (framework/pulumi.md §1.4)'
        )
        remedy = f'apply physical in full, then {_FILLED_BY} copies it in again'
    else:
        found = 'a blank string' if isinstance(value, str) else f'a {type(value).__name__}'
        remedy = f"{_FILLED_BY} replaces it with physical's"
    raise ValueError(
        f"this stack's configured {KUBECONFIG_KEY!r} is {found}; no Kubernetes provider is opened with it. "
        f'{remedy[0].upper()}{remedy[1:]}'
    )


def client_certificate_expiry(kubeconfig: str) -> dt.datetime:
    """When the client certificate a kubeconfig opens the cluster with expires, refused unless it opens it with one.

    The user read is the current context's, the one a client authenticates
    as, and its certificate is read from `client-certificate-data`: the form
    the Talos provider issues the cluster-admin kubeconfig in, the certificate
    embedded as base64 of its PEM. A user that authenticates any other way --
    a token, an exec plugin, a certificate by file path -- is refused, since
    the expiry is what `KubeconfigCopyExpiring` watches the copy by
    (`components.monitoring.rules.kubeconfig_copy`), and a copy that carries
    none would leave the rule watching nothing. A certificate's `NotAfter` is
    in its public half; every refusal names what it found -- the names of the
    context and the user, and the fields the user holds -- and never a
    credential, since the rest of the kubeconfig is the cluster-admin one,
    and it names the command that replaces the copy.
    """
    try:
        document: object = YAML(typ='safe', pure=True).load(kubeconfig)  # pyright: ignore[reportUnknownMemberType] -- ruamel's `load` is untyped
    except YAMLError:
        # The parser's message quotes the text around the fault, so it is
        # neither the refusal's message nor its context.
        raise _no_expiry('is no YAML document') from None
    fields = _fields(document)
    current = fields.get('current-context')
    context = _fields(_named(fields.get('contexts'), current).get('context'))
    if not context:
        named = 'no current context' if current is None else f'no context {current!r} as its current one'
        raise _no_expiry(f'names {named}')
    name = context.get('user')
    user = _fields(_named(fields.get('users'), name).get('user'))
    data = user.get('client-certificate-data')
    if not isinstance(data, str):
        raise _no_expiry(
            f"authenticates its current context's user {name!r} with {sorted(user) or 'nothing'} "
            'rather than a client certificate embedded as `client-certificate-data`'
        )
    try:
        certificate = x509.load_pem_x509_certificate(base64.b64decode(data, validate=True))
    except ValueError:
        raise _no_expiry(
            f"holds no base64 of a PEM certificate in the user {name!r}'s `client-certificate-data`"
        ) from None
    return certificate.not_valid_after_utc


def _no_expiry(found: str) -> ValueError:
    """The refusal of a kubeconfig whose client certificate's expiry cannot be read, saying what it `found` and the remedy."""
    return ValueError(
        f"this stack's configured {KUBECONFIG_KEY!r} {found}, so the expiry of its client certificate cannot be "
        f"read. {_FILLED_BY} replaces it with physical's"
    )


def _named(entries: object, name: object) -> Mapping[str, Any]:
    """The entry of a kubeconfig's list of named entries -- `contexts`, `users` -- whose `name` is `name`, if one is."""
    listed: Sequence[object] = cast('Sequence[object]', entries) if isinstance(entries, list) else ()
    none: Mapping[str, Any] = {}
    return next((_fields(entry) for entry in listed if _fields(entry).get('name') == name), none)


def helm_chart(
    name: str,
    *,
    pin: ChartPin,
    namespace: pulumi.Input[str],
    values: Mapping[str, Any] | None = None,
    skip_crds: bool = False,
    opts: pulumi.ResourceOptions | None = None,
) -> k8s.helm.v4.Chart:
    """An upstream chart, installed from the pin its caller resolved.

    The pin is configuration, and this helper reads none: the stack program
    installing the chart reads it with `versions.chart[<name>]`
    (`lib/versions.py`) and passes the result down, as it does every other pin
    (docs/style/pulumi.md, "Layering"). Where the pin lives is the
    `versions:chart-<name>` key in `Pulumi.yaml`'s project-level `config:`
    block, which renovate moves (docs/framework/pulumi.md §3.2).

    A chart from an OCI registry is located by its digest-pinned reference,
    `oci://<registry path>/<name>@sha256:<digest>`, with the version beside it.
    Helm pulls the manifest the digest names and refuses the pull when the
    version's tag resolves to any other (`pkg/registry/client.go` at the
    v3.20.2 the pinned `pulumi-kubernetes` embeds); an OCI reference carries
    its registry itself, so no repository options go with it. A chart from an
    HTTP repository is located by its name in that repository.

    :param pin: The parsed pin: where the chart is served, its version, and
        for an OCI chart its digest.
    :param values: The values the chart is installed with. The pin's
        `render_values` are `update_crds`'s, not these.
    :param skip_crds: Leave the chart's bundled CRDs uninstalled. Helm never
        upgrades a CRD it installed that way, so a component whose CRDs are
        declared separately sets this and keeps them upgradable.

    Every chart is installed with `kluster.lib.install_order` as its Helm
    post-renderer, so the objects it renders are created in three classes --
    prerequisites, then what runs pods and routes API calls to them, then
    objects of the kinds the chart defines and Services selecting pods it
    does not run (cluster-infra.md §1.2). The post-renderer is run as
    `sys.executable -I -m`, the interpreter this program runs under, so the
    provider reaches it wherever the program runs (style/pulumi.md,
    "Layering"); the chart records no inputs in the state, so the
    interpreter's path is never a diff between checkouts.

    Every chart is installed with `await_admission_path` as a transform, so
    the chart is ready only once each admission webhook it renders can be
    verified by the API server (cluster-infra.md §1.2).
    """
    return k8s.helm.v4.Chart(
        name,
        chart=pin.reference,
        version=pin.version,
        namespace=namespace,
        repository_opts=None if pin.oci else k8s.helm.v4.RepositoryOptsArgs(repo=pin.repository),
        values=dict(values) if values is not None else None,
        skip_crds=skip_crds,
        post_renderer=k8s.helm.v4.PostRendererArgs(
            command=sys.executable, args=['-I', '-m', install_order.__name__, namespace]
        ),
        opts=pulumi.ResourceOptions.merge(pulumi.ResourceOptions(transforms=[await_admission_path]), opts),
    )


#: The kinds whose entries the API server calls on admission, by the group
#: they are served in.
_WEBHOOK_CONFIGURATIONS = frozenset({'ValidatingWebhookConfiguration', 'MutatingWebhookConfiguration'})
_ADMISSION_GROUP = 'admissionregistration.k8s.io/'

#: `pulumi-kubernetes`' await annotations. `waitFor` holds a resource's create
#: and update until each JSONPath expression in it selects a value, and
#: `skipAwait` waives the wait entirely; an object carrying either one already
#: says how it is awaited, and this module does not overrule it.
_WAIT_FOR = 'pulumi.com/waitFor'
_SKIP_AWAIT = 'pulumi.com/skipAwait'


def await_admission_path(args: pulumi.ResourceTransformArgs) -> pulumi.ResourceTransformResult | None:
    """The transform `helm_chart` installs every chart with: each webhook configuration awaits its CA bundles.

    A webhook entry that names a Service and is rendered without a CA bundle
    is one the API server cannot verify until something writes the bundle,
    and until then it refuses every object the entry gates. `pulumi-kubernetes`
    retries no refused create. So on such a configuration this sets
    `pulumi.com/waitFor`, and the provider holds the configuration, and with
    it the chart, until each such entry carries its bundle; whatever is
    declared behind the chart is declared against a webhook the API server
    can verify. The rule is stated by what an object is, so it names no chart.
    `_admission_wait` decides what the object becomes; everything the chart
    renders that it leaves alone passes through unchanged.
    """
    awaited = _admission_wait(args.props)
    if awaited is None:
        return None
    return pulumi.ResourceTransformResult(props=awaited, opts=args.opts)


def _admission_wait(rendered: Mapping[str, Any]) -> dict[str, Any] | None:
    """`rendered` awaiting the CA bundle of each Service-backed webhook entry that lacks one, or `None` to leave it be.

    `rendered` is an object as a chart renders it. It is left be -- `None` --
    unless it is a validating or mutating webhook configuration with at
    least one entry whose `clientConfig` names a Service and carries no
    `caBundle`, and unless it already carries an await annotation of its own.
    An entry that names a URL is left out: its server's certificate is
    verified against the API server's own trust, not a bundle written here.

    The annotation is a JSON array of one expression per such entry, each
    indexing its entry: the provider evaluates only the first value a path
    selects, so a single `[*]` expression would hold once any one entry had
    a bundle. A path that selects nothing does not hold, and `caBundle` is
    absent until it is written.
    """
    if rendered.get('kind') not in _WEBHOOK_CONFIGURATIONS:
        return None
    api_version = rendered.get('apiVersion')
    if not isinstance(api_version, str) or not api_version.startswith(_ADMISSION_GROUP):
        return None
    metadata = _fields(rendered.get('metadata'))
    annotations = _fields(metadata.get('annotations'))
    if _WAIT_FOR in annotations or _SKIP_AWAIT in annotations:
        return None

    webhooks = rendered.get('webhooks')
    entries = cast('Sequence[Any]', webhooks) if isinstance(webhooks, Sequence) else ()
    expressions = [
        f'jsonpath={{.webhooks[{index}].clientConfig.caBundle}}'
        for index, entry in enumerate(entries)
        if _awaits_its_bundle(entry)
    ]
    if not expressions:
        return None
    return {
        **rendered,
        'metadata': {**metadata, 'annotations': {**annotations, _WAIT_FOR: json.dumps(expressions)}},
    }


def _awaits_its_bundle(entry: object) -> bool:
    """Whether a webhook entry names a Service and carries no CA bundle."""
    client_config = _fields(_fields(entry).get('clientConfig'))
    return client_config.get('service') is not None and not client_config.get('caBundle')


def _fields(value: object) -> Mapping[str, Any]:
    """`value` read as an object's fields, none where a rendered object holds no mapping."""
    no_fields: Mapping[str, Any] = {}
    return cast('Mapping[str, Any]', value) if isinstance(value, Mapping) else no_fields


def find_rendered[R: pulumi.Resource](
    rendered: pulumi.Input[Sequence[Any]],
    kind: type[R],
    name_pattern: str = '*',
) -> pulumi.Output[R]:
    """The one resource of `kind` a chart rendered whose name matches.

    Takes the chart's `resources` rather than the chart, so the search can be
    handed any set of resources — including, in a test, one that no chart
    produced. `pick_resource` says what the search will and will not do.
    """

    def search(rendered: Sequence[Any]) -> pulumi.Output[R]:
        candidates = [resource for resource in rendered if isinstance(resource, pulumi.Resource)]
        urns = pulumi.Output.all(*[candidate.urn for candidate in candidates])
        return urns.apply(
            lambda urns: pick_resource(
                list(zip(candidates, cast('Sequence[str]', urns), strict=True)), kind, name_pattern
            )
        )

    return pulumi.Output.from_input(rendered).apply(search)


def pick_resource[R: pulumi.Resource](
    named: Sequence[tuple[pulumi.Resource, str]],
    kind: type[R],
    name_pattern: str = '*',
) -> R:
    """The single resource of `kind` whose name matches, out of `(resource, urn)` pairs.

    Deliberately strict: no match and more than one match are both errors,
    because either one means the caller's picture of the chart is wrong, and a
    silently chosen resource would then be wired somewhere by its address.

    The pattern is matched with shell globbing against the last segment of the
    URN — the Pulumi name, which Helm renders as ``<namespace>/<object name>``.
    """

    def resource_name(urn: str) -> str:
        return urn.rsplit('::', 1)[-1]

    matched = [
        resource
        for resource, urn in named
        if isinstance(resource, kind) and fnmatch.fnmatch(resource_name(urn), name_pattern)
    ]
    if len(matched) == 1:
        return matched[0]
    rendered = ', '.join(sorted(resource_name(urn) for _, urn in named)) or 'nothing'
    raise LookupError(f'{len(matched)} resources match {kind.__name__} {name_pattern!r}; the chart rendered {rendered}')


class PodSecurity(StrEnum):
    """A Pod Security Standards level, as the admission controller spells it.

    The values are Kubernetes' own: the admission controller reads them off a
    namespace's labels, and an unknown one is refused when the label is set.
    """

    PRIVILEGED = 'privileged'
    """No restriction: what a namespace needs when its pods use the host --
    its network, its PID namespace, its paths or its devices."""

    BASELINE = 'baseline'
    """Refuses the host's namespaces and paths, privileged containers and
    added capabilities beyond a default set."""

    RESTRICTED = 'restricted'
    """`baseline`, plus: volumes only of the configMap, csi, downwardAPI,
    emptyDir, ephemeral, persistentVolumeClaim, projected and secret types;
    no privilege escalation; a non-root user; a `RuntimeDefault` or
    `Localhost` seccomp profile; and every capability dropped,
    `NET_BIND_SERVICE` alone allowed back."""


def restricted_pod(
    user: int | None = None,
    *,
    group: int | None = None,
    fs_group: int | None = None,
) -> k8s.core.v1.PodSecurityContextArgs:
    """A pod's security context at `PodSecurity.RESTRICTED`: a non-root user, under the `RuntimeDefault` seccomp profile.

    `user` is the user the pod's containers run as, and their group unless
    `group` names another. Without it the image's user runs, and the kubelet
    refuses to start a container whose image runs as root; a container may
    name its own (`restricted_container`). The level's container half is
    `restricted_container`.

    `fs_group` is the group the kubelet gives the pod's volumes to, and every
    process of the pod runs in it. A claim's root opens to that group alone,
    so a pod that mounts a claim states it (cluster/storage.md §2). The
    kubelet walks a volume to give it only while the volume's root is not yet
    the group's (`OnRootMismatch`), since nothing needs the walk: a claim's
    root is root's and stays as the first mount left it, and a file made
    inside it takes the group from its directory.
    """
    return k8s.core.v1.PodSecurityContextArgs(
        run_as_non_root=True,
        run_as_user=user,
        run_as_group=user if group is None else group,
        fs_group=fs_group,
        fs_group_change_policy=None if fs_group is None else 'OnRootMismatch',
        seccomp_profile=k8s.core.v1.SeccompProfileArgs(type='RuntimeDefault'),
    )


def restricted_container(*, user: int | None = None, read_only: bool = True) -> k8s.core.v1.SecurityContextArgs:
    """A container's security context at `PodSecurity.RESTRICTED`, no privilege escalation and every capability dropped, under a read-only root filesystem, which the level does not require.

    `read_only=False` leaves that field unset, so the root filesystem is
    writable, for an image that writes into its own tree. `user` runs the
    container as that user and group, for a pod whose containers run as
    different users (`restricted_pod` names none then). The level's pod half is
    `restricted_pod`.
    """
    return k8s.core.v1.SecurityContextArgs(
        run_as_user=user,
        run_as_group=user,
        allow_privilege_escalation=False,
        read_only_root_filesystem=True if read_only else None,
        capabilities=k8s.core.v1.CapabilitiesArgs(drop=['ALL']),
    )


#: The label the Pod Security admission controller enforces a namespace's
#: level from. A pod that violates the level is refused at admission.
POD_SECURITY_ENFORCE_LABEL = 'pod-security.kubernetes.io/enforce'


@dataclass(frozen=True, kw_only=True)
class LooserLevel:
    """A namespace's exception to `restricted`: the level its pods are admitted under instead, and why.

    `restricted` is what `namespace` gives a namespace that names none of
    these, so a namespace held to less is one whose declaration says so, with
    its reason on the same lines, and a loosening is a line in the diff rather
    than one level traded for another. The level is typed to the two looser
    ones: an exception that named `restricted` would be no exception, and the
    type refuses it where it is written.
    """

    level: Literal[PodSecurity.BASELINE, PodSecurity.PRIVILEGED]
    #: What the namespace's pods need that `restricted` refuses: the host's
    #: namespaces or paths, a device, or a security context the chart does not
    #: expose.
    reason: str


def namespace(
    resource_name: str,
    *,
    name: str,
    looser: LooserLevel | None = None,
    labels: Mapping[str, str] | None = None,
    opts: pulumi.ResourceOptions | None = None,
) -> k8s.core.v1.Namespace:
    """A namespace, its pods admitted under `restricted` unless `looser` names a lower level and why.

    The level is stated on every namespace, never left off, because a
    namespace that states none is held to the cluster-wide default, whatever
    that is, and the pods in it fail admission only once they are created
    (declarative/cluster-infra.md §0). `restricted` is the level a caller gets
    by naming nothing, so what a declaration has to spell out is the
    exception, and the exception carries its reason (`LooserLevel`).

    :param resource_name: The logical name, which carries the declaring
        component's name.
    :param name: The namespace's own name. It is fixed rather than autonamed:
        what installs into the namespace names it.
    :param looser: The level the namespace is held to instead of `restricted`,
        and why.
    :param labels: Further labels the namespace carries. The level is not one
        of them: a mapping naming `POD_SECURITY_ENFORCE_LABEL` is refused,
        since `looser` is the one way to state a level other than
        `restricted`, and the one that carries a reason.
    """
    if labels is not None and POD_SECURITY_ENFORCE_LABEL in labels:
        raise ValueError(
            f'namespace {name!r} is handed {POD_SECURITY_ENFORCE_LABEL!r} as a label; '
            'its level is `restricted` unless `looser` names another, with the reason'
        )
    level = PodSecurity.RESTRICTED if looser is None else looser.level
    return k8s.core.v1.Namespace(
        resource_name,
        metadata=k8s.meta.v1.ObjectMetaArgs(
            name=name,
            labels={**(labels or {}), POD_SECURITY_ENFORCE_LABEL: level.value},
        ),
        opts=opts,
    )


#: The identity Cilium gives what its Gateways' Envoy forwards to a backend
#: ([`ingress-reference.rst` L28-56](https://github.com/cilium/cilium/blob/v1.20.1/Documentation/network/servicemesh/ingress-reference.rst#L28-L56)),
#: so a pod's policy sees a routed request arrive from it rather than from
#: the client.
INGRESS_ENTITY = 'ingress'


#: Private space, as the address plan of the internet sets it aside: every
#: private-use IPv4 range (RFC 1918) and the unique-local IPv6 range (RFC
#: 4193). These are facts of that plan and not decisions of this
#: installation. The home, the overlay and the cloud's private network are
#: numbered in it, the nodes among them, and so are the cluster's pods,
#: Services and `lan` pool (`NON_NODE_CLUSTER_RANGES`).
PRIVATE_SPACE: tuple[IPv4Network | IPv6Network, ...] = (
    IPv4Network('10.0.0.0/8'),
    IPv4Network('172.16.0.0/12'),
    IPv4Network('192.168.0.0/16'),
    IPv6Network('fc00::/7'),
)

#: The ranges the cluster numbers its pods, its Services and the `lan` pool
#: from, in both families. The node networks are not among them: the cloud
#: network and the cluster VLAN are private space the egress block denies,
#: and a node is held by identity instead (`NODE_ENTITIES`). The node
#: firewall's cluster ranges, `kluster.components.talos.CLUSTER_RANGES`, are
#: the other set, which holds the node networks and admits them.
NON_NODE_CLUSTER_RANGES: tuple[IPv4Network | IPv6Network, ...] = (
    conventions.POD_CIDR_V4,
    conventions.POD_CIDR_V6,
    conventions.SERVICE_CIDR_V4,
    conventions.SERVICE_CIDR_V6,
    conventions.LAN_POOL.v4,
    conventions.LAN_POOL.v6,
)

#: The identity Cilium gives every node but the one a pod runs on, as a
#: policy names it, the kube-apiserver's identity included
#: ([`numericidentity.go` L430-433](https://github.com/cilium/cilium/blob/v1.20.4/pkg/identity/numericidentity.go#L430-L433)).
REMOTE_NODE_ENTITY = 'remote-node'

#: The identities Cilium gives a node, as a policy names them: `host` is the
#: node a pod runs on, `REMOTE_NODE_ENTITY` every other.
NODE_ENTITIES = ('host', REMOTE_NODE_ENTITY)

#: The protocols a port rule names ports of; a rule that names ports matches
#: no other protocol, ICMP among them
#: ([`l4.go`](https://github.com/cilium/cilium/blob/v1.20.4/pkg/policy/api/l4.go)).
_PORTED_PROTOCOLS = ('TCP', 'UDP', 'SCTP')
_FIRST_PORT = 1
_LAST_PORT = 65535
#: The most ports one `toPorts` entry of a deny rule may carry. The agent
#: refuses an entry of more, and with it the whole policy
#: ([`rule_validation.go` L582-585](https://github.com/cilium/cilium/blob/v1.20.4/pkg/policy/api/rule_validation.go#L582-L585)),
#: while the API server's schema bounds the allow form alone and applies it.
_MAX_PORTS = 40


#: The nodes' addresses a declaration fixes; the cloud nodes' are stack
#: outputs, which the cloud hands out.
_DECLARED_NODE_ADDRESSES: frozenset[IPv4Address | IPv6Address] = frozenset({conventions.HOMELAB_NODE_IPV4})


def in_denied_space(address: IPv4Address | IPv6Address) -> bool:
    """Whether `address` is private space outside the cluster.

    That is an address in `PRIVATE_SPACE` and in no range of
    `NON_NODE_CLUSTER_RANGES`, so a node's own address is one.
    """
    return any(address in space for space in PRIVATE_SPACE) and not any(
        address in cluster for cluster in NON_NODE_CLUSTER_RANGES
    )


@dataclass(frozen=True, kw_only=True)
class Reach:
    """An address in private space outside the cluster that a namespace's pods call, on one port, and why.

    The application base denies that space to every application pod
    (`application_namespace`), so a call into it is an exception, declared
    where the workload is (physical/gateway.md §4.2 rule 3) and carrying its
    reason, the form `LooserLevel` has. What opens is the address on the
    port and its transports: the address's other ports stay denied, and so
    does every address beside it. ICMP to the address passes, since a port
    rule does not cover it.

    The address is refused where it is written unless it is private space
    outside the cluster (`in_denied_space`): an address anywhere else is
    open already or the cluster's own, and a reach naming it would be no
    exception. So is a port no socket listens on, which would open nothing.
    So is a node's address the installation declares
    (`_DECLARED_NODE_ADDRESSES`): a node is not reached this way, since the
    rule for a node's listeners holds it by identity whatever is carved out
    of private space, and a reach naming one would open nothing. A node's
    address a stack output carries is not known here and fails closed the
    same way.
    """

    address: IPv4Address | IPv6Address
    port: int
    transports: conventions.Transports
    #: What the namespace's pods call there, and for what.
    reason: str

    def __post_init__(self) -> None:
        if not _FIRST_PORT <= self.port <= _LAST_PORT:
            raise ValueError(f'the reach to {self.address} is on port {self.port}, which no socket listens on')
        if self.address in _DECLARED_NODE_ADDRESSES:
            raise ValueError(
                f'{self.address} is a node, which a reach does not open: the egress block holds a node by '
                "identity, and its listeners are no application's to call"
            )
        if not in_denied_space(self.address):
            raise ValueError(
                f'{self.address} is no address the application base denies: a reach names private space '
                "outside the ranges of the cluster's pods, Services and `lan` pool"
            )


@dataclass(frozen=True, kw_only=True)
class ApiClients:
    """A namespace's exception to the deny of the API's port on a node: some of its pods call the API, and why.

    The application base denies every application pod the API's port at a
    node's identity (`application_namespace`), which is where a call to
    `kubernetes.default` arrives. In a namespace that declares this, a pod
    carrying `conventions.API_CLIENT_LABEL` is let through to that port on
    a node and to no other port there; every other pod in the namespace is
    denied it still. A namespace that nothing declares this for opens nothing
    to the label.

    The deny holds the API's path inside the cluster, not the API: the
    balancer publishes the same port at its public IPv4, which is neither
    a node's identity nor private space, and a pod reaches it there as the
    internet does (architecture.md §3.2). What a pod gains at either is
    what the roles bound to its account grant, and a pod whose account
    holds no role reads none of the cluster's objects; that the balancer's port stays
    open to a pod is accepted (threat-model.md §4).
    """

    #: Which of the namespace's pods call the API, and for what.
    reason: str


#: The clients of the API every namespace of the VolSync family has: the
#: release Jobs of `kluster.components.apps.storage`, whose layer this is part
#: of.
_CLAIM_RELEASES = ApiClients(reason="a restored claim's release Job deletes the image the claim was filled from")


@dataclass(frozen=True)
class ApplicationNamespace:
    """An application's namespace, the policy that holds every pod in it to default-deny on ingress, and its egress block."""

    namespace: k8s.core.v1.Namespace
    default_deny: crds.cilium.v2.CiliumNetworkPolicy
    egress_block: crds.cilium.v2.CiliumNetworkPolicy
    reaches: tuple[Reach, ...]
    """The namespace's exceptions to the egress block, as it was declared with them."""


def application_namespace(
    resource_name: str,
    *,
    name: str,
    looser: LooserLevel | None = None,
    reaches: Sequence[Reach] = (),
    api_clients: ApiClients | None = None,
    opts: pulumi.ResourceOptions | None = None,
) -> ApplicationNamespace:
    """The namespace an application's component installs into, admitting from outside it the Gateways alone.

    Four things, each of which an application would otherwise have to
    remember (declarative/workloads.md §1):

    -   **The level**, `restricted` unless `looser` names another and why, as
        `namespace` gives every namespace.
    -   **The route label** (`conventions.routes.ROUTE_LABEL`), which the
        Gateways' `allowedRoutes` select on, so an `HTTPRoute` declared in
        the namespace attaches to them. A namespace with no route still
        carries it: what it admits is a route the component declares, and
        the policy below is what decides who reaches the pods.
    -   **A default-deny policy on ingress**, selecting every pod in the
        namespace and admitting two peers: the namespace's own pods, and
        `INGRESS_ENTITY`, the identity a request a Gateway forwards arrives
        with. An endpoint selector that names no namespace selects in the
        policy's own
        ([`kubernetes.rst` L216-219](https://github.com/cilium/cilium/blob/v1.20.1/Documentation/security/policy/kubernetes.rst#L216-L219)),
        which is how the first peer reads. Any other peer -- a pod in
        another namespace, a client at a raw port, the check a Gateway's
        Envoy asks an external-auth server from another node, which carries
        that node's identity rather than `INGRESS_ENTITY` -- is refused
        until the component declares an allow for it, as a policy of its
        own beside this one, since Cilium admits what any policy selecting
        a pod allows. The one peer no policy decides is the pod's own node, which
        the agent admits whatever the policies say: `allow-localhost` is
        `auto`, which is `always` under Kubernetes
        ([`config.go` L69-70](https://github.com/cilium/cilium/blob/v1.20.1/pkg/option/config.go#L69-L70)),
        and the cilium component sets no other. That is how the kubelet's
        probes arrive, and how a host-network pod on that node does.
    -   **An egress block** (`_egress_block`), which leaves a pod's egress
        open except toward private space outside the cluster
        (`in_denied_space`) and toward a node's own listeners, which are
        the management plane, the API's port among them. `reaches` and
        `api_clients` are the namespace's exceptions to it, each with its
        reason. The balancer's public address stands outside it, the API's
        port there included (`ApiClients`).

    **A namespace `conventions.BACKED_NAMESPACES` gives the VolSync family
    admits API clients for its claims' release Jobs, beside whatever its
    component declares** (`_CLAIM_RELEASES`, declarative/workloads.md §1): a
    Job that could not reach the API would release nothing and say nothing,
    so the admission follows from the census rather than from each component.

    Default-deny on ingress is stated rather than left to follow from the
    ingress rules being there, because imposing it is what that policy is
    for: the cluster-wide baseline leaves it off (rfc-007 §4.5), and a policy
    that leaves it off is ignored when Cilium decides an endpoint's mode
    ([`intro.rst` L56-58](https://github.com/cilium/cilium/blob/v1.20.1/Documentation/security/policy/intro.rst#L56-L58)),
    so this one decides it. Neither policy imposes default-deny on egress:
    the pods reach out wherever no deny rule stops them. Restricting egress
    to an allow-list is the component's, and a component's first egress
    rule switches default-deny on for egress on every pod it selects, since
    one policy requesting it is enough
    ([`rule.go` L118-136](https://github.com/cilium/cilium/blob/v1.20.1/pkg/policy/api/rule.go#L118-L136)):
    the policy that carries that rule carries the allow to the cluster's DNS
    as well, or those pods resolve no name. The block still applies to such
    a pod, since a deny outranks every allow.

    :param resource_name: The logical name, which carries the declaring
        component's name; the policies' are this with `-default-deny` and
        `-egress-block`.
    :param name: The namespace's own name, which the component's other
        resources and its routes are declared in.
    :param looser: The level the namespace is held to instead of
        `restricted`, and why.
    :param reaches: The addresses in private space outside the cluster that
        the namespace's pods call, each on its port and with its reason.
    :param api_clients: That some of the namespace's pods call the
        kube-apiserver, and why; those pods carry
        `conventions.API_CLIENT_LABEL`.
    """
    clients = () if api_clients is None else (api_clients,)
    # The statement that admits the release Jobs, and goes with their layer.
    if conventions.BackupFamily.VOLSYNC in conventions.BACKED_NAMESPACES.get(name, ()):
        clients = (*clients, _CLAIM_RELEASES)
    ns = namespace(resource_name, name=name, looser=looser, labels=conventions.routes.ROUTE_LABEL, opts=opts)
    default_deny = crds.cilium.v2.CiliumNetworkPolicy(
        f'{resource_name}-default-deny',
        metadata=k8s.meta.v1.ObjectMetaArgs(name='default-deny', namespace=ns.metadata.name),
        spec=crds.cilium.v2.CiliumNetworkPolicySpecArgs(
            description=(
                "Admit to every pod in the namespace the namespace's own pods and what a Gateway forwards, "
                'and nothing else.'
            ),
            endpoint_selector=crds.cilium.v2.CiliumNetworkPolicySpecEndpointSelectorArgs(),
            ingress=[
                crds.cilium.v2.CiliumNetworkPolicySpecIngressArgs(
                    from_endpoints=[crds.cilium.v2.CiliumNetworkPolicySpecIngressFromEndpointsArgs()]
                ),
                crds.cilium.v2.CiliumNetworkPolicySpecIngressArgs(from_entities=[INGRESS_ENTITY]),
            ],
            enable_default_deny=crds.cilium.v2.CiliumNetworkPolicySpecEnableDefaultDenyArgs(ingress=True, egress=False),
        ),
        opts=opts,
    )
    egress_block = _egress_block(
        f'{resource_name}-egress-block', namespace=ns.metadata.name, reaches=reaches, api_clients=clients, opts=opts
    )
    return ApplicationNamespace(
        namespace=ns, default_deny=default_deny, egress_block=egress_block, reaches=tuple(reaches)
    )


def _egress_block(
    resource_name: str,
    *,
    namespace: pulumi.Input[str],
    reaches: Sequence[Reach],
    api_clients: Sequence[ApiClients],
    opts: pulumi.ResourceOptions | None,
) -> crds.cilium.v2.CiliumNetworkPolicy:
    """The policy denying an application's pods private space outside the cluster and a node's listeners, the API's too.

    Deny rules alone, because a deny outranks every allow, whichever policy
    states it
    ([`deny.rst`](https://github.com/cilium/cilium/blob/v1.20.4/Documentation/security/policy/deny.rst)):
    it subtracts from what a pod's other policies grant, an open pod and an
    allow-listed one alike, where an allow here would widen every narrower
    allow-list in the namespace. For the same reason an exception is never
    an allow. It is carved out of the deny, an `except` entry of the rule
    that holds the address, which is also why the block is the namespace's
    and not the cluster-wide baseline's: nothing a namespace declares could
    reopen a deny the baseline states.

    Two rules, each selecting pods of the namespace:

    -   **Every pod**: private space outside the cluster on every protocol;
        each reach's address on every port but the ones its reaches name; and
        a node, by identity (`NODE_ENTITIES`), on every port but the API's.
        A node is named by identity because a CIDR rule does not match an
        address Cilium holds as a node's
        ([`layer3.rst`](https://github.com/cilium/cilium/blob/v1.20.4/Documentation/security/policy/layer3.rst)).
        Whichever identity Cilium gives the address KubeSpan gives a node,
        one rule holds it: the entity rule where it is the node's, and
        `fc00::/7` where it is not. Each range of
        `PRIVATE_SPACE` excepts every range of `NON_NODE_CLUSTER_RANGES`
        inside it, for the address Cilium has no identity for yet: a pod
        that started a moment ago on another node.
    -   **Every pod but the API's clients**: a node on the API's port,
        `MANAGEMENT_PORTS.kubernetes`, where a call to `kubernetes.default`
        arrives once the Service is translated. With `api_clients`, a pod
        carrying `conventions.API_CLIENT_LABEL` is left out of it; without,
        the rule selects every pod and the label opens nothing.

    A deny rule alone switches its direction to default-deny on every pod it
    selects ([`rule.go` L119-136](https://github.com/cilium/cilium/blob/v1.20.4/pkg/policy/api/rule.go#L119-L136)),
    which would deny those pods everything outbound, so both rules turn it
    off in both directions, as the baseline does.
    """
    opened: dict[IPv4Address | IPv6Address, set[tuple[str, int]]] = {}
    for reach in reaches:
        opened.setdefault(reach.address, set()).update(
            (protocol.upper(), reach.port) for protocol in reach.transports.protocols
        )
    carved = [ip_network(address) for address in opened]

    def excepted(space: IPv4Network | IPv6Network) -> list[str] | None:
        inside = [
            str(held)
            for held in (*NON_NODE_CLUSTER_RANGES, *carved)
            if held.version == space.version and held.network_address in space and held.broadcast_address in space
        ]
        return inside or None

    every_pod_denies = [
        crds.cilium.v2.CiliumNetworkPolicySpecsEgressDenyArgs(
            to_cidr_set=[
                crds.cilium.v2.CiliumNetworkPolicySpecsEgressDenyToCIDRSetArgs(cidr=str(space), except_=excepted(space))
                for space in PRIVATE_SPACE
            ]
        ),
        *(
            crds.cilium.v2.CiliumNetworkPolicySpecsEgressDenyArgs(
                to_cidr=[str(ip_network(address))], to_ports=_ports_but(ports)
            )
            for address, ports in opened.items()
        ),
        crds.cilium.v2.CiliumNetworkPolicySpecsEgressDenyArgs(
            to_entities=list(NODE_ENTITIES),
            to_ports=_ports_but({('TCP', conventions.MANAGEMENT_PORTS.kubernetes)}),
        ),
    ]
    (client_key,) = conventions.API_CLIENT_LABEL
    api_denied = (
        crds.cilium.v2.CiliumNetworkPolicySpecsEndpointSelectorArgs()
        if not api_clients
        else crds.cilium.v2.CiliumNetworkPolicySpecsEndpointSelectorArgs(
            match_expressions=[
                crds.cilium.v2.CiliumNetworkPolicySpecsEndpointSelectorMatchExpressionsArgs(
                    # The key names its label's source, `k8s`. Cilium's operator
                    # sends a policy back with its status, and a key that names
                    # no source goes back with one added. The API server then
                    # records the operator as the owner of `specs`, and the
                    # next change to the policy conflicts with it.
                    key=f'k8s:{client_key}',
                    operator='DoesNotExist',
                )
            ]
        )
    )
    no_default_deny = crds.cilium.v2.CiliumNetworkPolicySpecsEnableDefaultDenyArgs(ingress=False, egress=False)
    reasons = ''.join(
        f' Reached: {reach.address} on {reach.port}/{reach.transports.value}, {reach.reason}.' for reach in reaches
    )
    called = '; '.join(it.reason for it in api_clients)
    return crds.cilium.v2.CiliumNetworkPolicy(
        resource_name,
        metadata=k8s.meta.v1.ObjectMetaArgs(name='egress-block', namespace=namespace),
        specs=[
            crds.cilium.v2.CiliumNetworkPolicySpecsArgs(
                description=(
                    'Deny every pod in the namespace private space outside the pod, Service and lan pool ranges, '
                    f"listeners but the API's, except the namespace's declared reaches.{reasons}"
                ),
                endpoint_selector=crds.cilium.v2.CiliumNetworkPolicySpecsEndpointSelectorArgs(),
                egress_deny=every_pod_denies,
                enable_default_deny=no_default_deny,
            ),
            crds.cilium.v2.CiliumNetworkPolicySpecsArgs(
                description=(
                    "Deny the API's port on a node to every pod in the namespace"
                    + (f' but the ones labelled as its clients: {called}.' if called else '.')
                ),
                endpoint_selector=api_denied,
                egress_deny=[
                    crds.cilium.v2.CiliumNetworkPolicySpecsEgressDenyArgs(
                        to_entities=list(NODE_ENTITIES),
                        to_ports=[
                            crds.cilium.v2.CiliumNetworkPolicySpecsEgressDenyToPortsArgs(
                                ports=[
                                    crds.cilium.v2.CiliumNetworkPolicySpecsEgressDenyToPortsPortsArgs(
                                        port=str(conventions.MANAGEMENT_PORTS.kubernetes), protocol='TCP'
                                    )
                                ]
                            )
                        ],
                    )
                ],
                enable_default_deny=no_default_deny,
            ),
        ],
        opts=opts,
    )


def _ports_but(
    opened: Collection[tuple[str, int]],
) -> list[crds.cilium.v2.CiliumNetworkPolicySpecsEgressDenyToPortsArgs]:
    """Every port of every ported protocol but the `(protocol, port)` pairs in `opened`, as port ranges.

    The ranges are split into entries of at most `_MAX_PORTS`; the entries
    of one rule are a union, so the deny is the same however many there are.
    """
    ranges: list[crds.cilium.v2.CiliumNetworkPolicySpecsEgressDenyToPortsPortsArgs] = []
    for protocol in _PORTED_PROTOCOLS:
        start = _FIRST_PORT
        for port in sorted(port for named, port in opened if named == protocol):
            if port > start:
                ranges.append(_port_range(protocol, start, port - 1))
            start = port + 1
        if start <= _LAST_PORT:
            ranges.append(_port_range(protocol, start, _LAST_PORT))
    return [
        crds.cilium.v2.CiliumNetworkPolicySpecsEgressDenyToPortsArgs(ports=ranges[first : first + _MAX_PORTS])
        for first in range(0, len(ranges), _MAX_PORTS)
    ]


def _port_range(
    protocol: str, first: int, last: int
) -> crds.cilium.v2.CiliumNetworkPolicySpecsEgressDenyToPortsPortsArgs:
    return crds.cilium.v2.CiliumNetworkPolicySpecsEgressDenyToPortsPortsArgs(
        port=str(first), end_port=last if last > first else None, protocol=protocol
    )


def immutable_config_map(
    resource_name: str,
    *,
    namespace: pulumi.Input[str],
    data: Mapping[str, pulumi.Input[str]],
    opts: pulumi.ResourceOptions | None = None,
) -> k8s.core.v1.ConfigMap:
    """A ConfigMap whose content never changes, under a name the provider generates.

    For a container that reads its configuration at its start and keeps
    running on what it read. The pod names the object by this resource's
    `metadata.name`, the one name it has, so a change of `data` reaches the
    pod through its template:

    -   The provider replaces an immutable ConfigMap whose data changes,
        whatever `enableConfigMapMutable` says, so the object never changes
        under its name, and the API server refuses an edit by hand.
    -   With no stated name, the replacement is created under a new
        generated name before the old object is deleted. The pod template
        that names it changes with it, so the workload rolls onto the new
        content inside the run, which waits for the rollout, and the old
        object stays until the pods that read it are gone.

    Under a stated name the provider deletes the object and creates it
    again, nothing in the pod template changes, and the pods keep what
    they read at their start: a controller that rolls a workload on an
    update of what it reads, as Reloader does, sees no update either.

    :param resource_name: The logical name, which carries the declaring
        component's name. It is also the prefix of the generated name.
    :param namespace: Where the object lands.
    :param data: Key to content.
    """
    return k8s.core.v1.ConfigMap(
        resource_name,
        metadata=k8s.meta.v1.ObjectMetaArgs(namespace=namespace),
        immutable=True,
        data=dict(data),
        opts=opts,
    )


@dataclass(frozen=True, kw_only=True)
class SecretTemplate:
    """The produced Secret, minus the fields that had to be encrypted.

    This is the `template.data` pattern (cluster-infra.md §1.1) as a type:
    `data` holds the whole configuration file or connection string in
    plaintext, with a Go template expression where a decrypted field belongs
    (`{{ index . "password" }}`). What stays in the repository is therefore
    reviewable configuration with credential-shaped holes in it.

    `data` does not print. It is the produced Secret's own data, and a value in
    it arrives as an `Output` — whose repr discloses nothing — only where the
    caller made it one: the type promises nothing, and a test hands over the
    literal. The field is hidden for what it holds rather than for how one of
    its types prints.
    """

    data: Annotated[Mapping[str, pulumi.Input[str]] | None, Secret] = field(default=None, repr=False, compare=False)
    type: str | None = None
    immutable: bool | None = None
    labels: Mapping[str, str] | None = None
    annotations: Mapping[str, str] | None = None


def sealed_secret(
    resource_name: str,
    *,
    name: str,
    namespace: pulumi.Input[str],
    encrypted_data: Mapping[str, pulumi.Input[str]],
    template: SecretTemplate | None = None,
    scope: SealingScope = SealingScope.NAMESPACE_WIDE,
    opts: pulumi.ResourceOptions | None = None,
) -> crds.bitnami.v1alpha1.SealedSecret:
    """A Secret whose sensitive fields are the only encrypted part of it.

    The first choice for anything the cluster itself consumes
    (cluster-infra.md §1.1). Sensitive values arrive as `encrypted_data` —
    `kubeseal` ciphertext, safe in a public repository — while `template`
    carries the rest of the Secret in the clear.

    The name is fixed rather than autonamed, because the workload that mounts
    the resulting Secret names it, and because a value sealed `strict` is
    sealed against it. A replacement therefore deletes first:
    two objects of one name cannot coexist.

    :param resource_name: The logical name, which carries the declaring
        component's name.
    :param name: The name of the object and of the Secret it becomes.
    :param namespace: The namespace the ciphertext was sealed for, which is
        more than where the object lands.
    :param encrypted_data: Field name to `kubeseal` ciphertext.
    """
    template = template if template is not None else SecretTemplate()
    scope_annotations = {f'sealedsecrets.bitnami.com/{scope.value}': 'true'}

    # The controller reads the scope off the template's metadata and only falls
    # back to the resource's own, so both carry it — the shape `kubeseal`
    # writes, which keeps a manifest round-trippable through it.
    template_metadata: dict[str, Any] = {
        'name': name,
        'annotations': {**(template.annotations or {}), **scope_annotations},
    }
    if template.labels is not None:
        template_metadata['labels'] = dict(template.labels)

    return crds.bitnami.v1alpha1.SealedSecret(
        resource_name,
        metadata=k8s.meta.v1.ObjectMetaArgs(
            name=name,
            namespace=namespace,
            annotations=scope_annotations,
            labels=dict(template.labels) if template.labels is not None else None,
        ),
        spec=crds.bitnami.v1alpha1.SealedSecretSpecArgs(
            encrypted_data=dict(encrypted_data),
            template=crds.bitnami.v1alpha1.SealedSecretSpecTemplateArgs(
                metadata=template_metadata,
                data=dict(template.data) if template.data is not None else None,
                type=template.type,
                immutable=template.immutable,
            ),
        ),
        opts=pulumi.ResourceOptions.merge(pulumi.ResourceOptions(delete_before_replace=True), opts),
    )


@dataclass(frozen=True)
class Ciphertext:
    """The ciphertext the declaring stack holds for one census row or ported Secret: the value it was read for, and each key's.

    `sealed_ciphertext` makes one, holding each of `value.keys` and no other
    key. `of` is the only read of the ciphertext, and it names the value it
    declares, so the ciphertext of one value cannot reach another's Secret:
    sealed to the first's name or namespace, it would not open under the
    second's, and the controller would say so only once the object is in the
    cluster. The ciphertext is private and does not print: a read that skips
    `of` is a private use the type check refuses, and ciphertext does not
    belong in a run log.
    """

    value: SealedValue | PortedSecret
    _data: Mapping[str, str] = field(repr=False)

    def of(self, value: SealedValue | PortedSecret) -> Mapping[str, str]:
        """The ciphertext, refused as a `ValueError` naming both values unless it was read for `value`."""
        if self.value != value:
            raise ValueError(
                f'{value.name!r} ({value.namespace}) is declared from the ciphertext read for '
                f'{self.value.name!r} ({self.value.namespace})'
            )
        return self._data


def sealed_ciphertext(value: SealedValue | PortedSecret, configured: object) -> Ciphertext:
    """The ciphertext of each key of a census row or a ported Secret, out of what the declaring stack holds under its sealed key.

    `configured` is that whole object as the program read it, `None` when the
    stack holds no sealed value at all. The read is the inverse of
    `SealedValue.path` -- the value's name, then each data key -- so what the
    sealing command wrote is what is found.

    **Absent, it stops the run**, as an unusable kubeconfig does: a stack
    that holds nothing under the value's name, or no sealed value at all, is
    refused as a `ValueError` naming the value, its namespace and what
    brings it: the command that seals a row (`SealedValue.sealed_by`),
    or the copy from the legacy cluster for a `PortedSecret`. A value lands ahead of
    what reads it (credentials.md §1 rule 6), so a reader merged ahead of its
    ciphertext stops at its own preview rather than declaring a consumer of a
    Secret that is not there. Anything else that is not a non-empty string
    per key is a write gone wrong, and is refused as a `ShapeRefused` naming
    its path and its type, never its content (`kluster.lib.config`):
    ciphertext does not belong in a run log either.
    """
    if configured is None:
        raise _absent(value)
    if not isinstance(configured, Mapping):
        raise _not_a_mapping(conventions.sealed.CONFIG_KEY, configured, 'one entry per value')
    held = cast('Mapping[str, object]', configured).get(value.name)
    if held is None:
        raise _absent(value)
    if not isinstance(held, Mapping):
        raise _not_a_mapping(f'{conventions.sealed.CONFIG_KEY}["{value.name}"]', held, 'its data keys')
    data = cast('Mapping[str, object]', held)
    return Ciphertext(value, {key: text(data.get(key), value.path(key)) for key in value.keys})


def _absent(value: SealedValue | PortedSecret) -> ValueError:
    """The refusal of a value the declaring stack holds no ciphertext for, naming it and the remedy of its kind."""
    if isinstance(value, PortedSecret):
        return ValueError(
            f"ported Secret {value.name!r} ({value.namespace}) is absent from the stack's "
            f'{conventions.sealed.CONFIG_KEY}; its ciphertext is copied as it is from the legacy cluster '
            '(declarative/workloads.md §5)'
        )
    return ValueError(
        f"sealed value {value.name!r} ({value.namespace}) is absent from {value.stack}'s "
        f'{conventions.sealed.CONFIG_KEY}; `{value.sealed_by}` seals it, from main, ahead of the merge of '
        'what reads it (credentials.md §1 rule 6)'
    )


def _not_a_mapping(what: str, found: object, expected: str) -> ShapeRefused:
    return ShapeRefused(f'{what} must hold {expected}, and is {type(found).__name__}')


def sealed_value(
    resource_name: str,
    value: SealedValue | PortedSecret,
    *,
    ciphertext: Ciphertext,
    rendered: Mapping[str, str] | None = None,
    opts: pulumi.ResourceOptions | None = None,
) -> crds.bitnami.v1alpha1.SealedSecret:
    """The SealedSecret of a census row or a ported Secret, named, placed and scoped as the value says.

    A row's ciphertext is sealed to the row's name and namespace at the row's
    scope (`conventions.sealed`), and a ported Secret's to its namespace,
    namespace-wide, so the object is declared from the value rather than from
    arguments a caller could get wrong. `ciphertext` is what the program read
    for the value with `sealed_ciphertext`, refused unless it was read for
    this one (`Ciphertext.of`). The row names the
    object and not the resource: `resource_name`, the logical name, is the
    caller's, and carries the declaring component's name as every child's
    does (style/pulumi.md), whichever row the component declares.

    **`rendered` composes further keys of the Secret around the sealed ones**,
    each a `str.format` string whose fields are the row's data keys: the
    controller renders it into the Secret with each decrypted value in its
    field's place (`rendered_template`). So the part of a value that is not
    secret is the program's, held where it is declared, and only the secret
    part is sealed; what is rendered changes with the program, under the same
    ciphertext.
    """
    return sealed_secret(
        resource_name,
        name=value.name,
        namespace=value.namespace,
        encrypted_data=ciphertext.of(value),
        template=SecretTemplate(data=rendered_template(value, rendered)) if rendered else None,
        scope=value.scope,
        opts=opts,
    )


def rendered_template(value: SealedValue | PortedSecret, rendered: Mapping[str, str]) -> dict[str, str]:
    """`rendered` as the controller's `spec.template.data`: each field of a sealed key, its decrypted value.

    The controller renders every `template.data` entry as a Go template, and
    `index . "<key>"` is a decrypted key's value (`Unseal` in
    `sealedsecret_expansion.go` of sealed-secrets, which renders templates
    from v0.16.0). From v0.37.0 the context it renders over also holds the
    raw, unrendered text of every `template.data` key that is not a sealed
    one (#1940), so a field that is not exactly a sealed key could read
    another rendered key's template text: the field check below is what
    keeps it to the decrypted values.

    A form is read with `string.Formatter().parse`. A field is exactly one of
    the row's data keys, with no format spec and no conversion; anything else
    is refused by name -- an index, an attribute, a positional `{}`, `!r`,
    `:>30` -- since none of them means anything to the controller. So is a
    field naming a key the row does not seal, which `index` would render as
    an empty string, silently, and a rendered key that is also a sealed one,
    where the controller would keep the decrypted value. A literal chunk
    that holds a `{` is emitted as a Go string constant, the chunk quoted as
    JSON, whose escapes Go reads: unquoted, a brace beside a field's action
    would be parsed as part of it, and the controller would refuse the whole
    SealedSecret.
    """
    clashing = sorted(set(rendered) & set(value.keys))
    if clashing:
        raise ValueError(f'{value.name} seals {", ".join(clashing)}, so it cannot render it too')
    template: dict[str, str] = {}
    for key, form in rendered.items():
        try:
            parsed = list(string.Formatter().parse(form))
        except ValueError as malformed:
            raise ValueError(f'{value.name} renders {key} from a malformed form: {malformed}') from None
        chunks: list[str] = []
        for literal, field_name, spec, conversion in parsed:
            if literal:
                chunks.append(f'{{{{ {json.dumps(literal, ensure_ascii=False)} }}}}' if '{' in literal else literal)
            if field_name is None:
                continue
            if field_name not in value.keys:
                raise ValueError(
                    f'{value.name} renders {key} from {{{field_name}}}, which is not one of the keys it seals: '
                    f'{", ".join(value.keys)}'
                )
            if spec or conversion:
                raise ValueError(
                    f'{value.name} renders {key} with a format spec or a conversion on {field_name}, '
                    'which the controller does not apply'
                )
            chunks.append(f'{{{{ index . "{field_name}" }}}}')
        template[key] = ''.join(chunks)
    return template


def lb_pool_labels(pool: str) -> dict[str, str]:
    """The labels that put a Service in a Cilium load-balancer pool.

    Pool membership is a property of the *Service* here, matched by the pool's
    `serviceSelector` (cluster-infra.md §2). The legacy cluster decided it on
    the *node* instead, with k3s `svccontroller` labels — a shape with no
    successor, because Cilium allocates an address from a pool rather than
    lending out whichever node happens to be announcing.
    """
    if pool not in (conventions.POOL_INTERNET, conventions.LAN_POOL.name, conventions.POOL_WORKER):
        raise ValueError(f'no such load-balancer pool: {pool}')
    return {conventions.LB_POOL_LABEL: pool}


# -- The home site ------------------------------------------------------------


def _home_selector() -> tuple[k8s.core.v1.NodeSelectorArgs, Mapping[str, Any]]:
    """The required node selector of the home site, by `conventions.SITE_LABEL`, typed and as JSON.

    Both forms are written here, from the one requirement, so the typed and
    JSON selectors cannot part.
    """
    typed = k8s.core.v1.NodeSelectorArgs(
        node_selector_terms=[
            k8s.core.v1.NodeSelectorTermArgs(
                match_expressions=[
                    k8s.core.v1.NodeSelectorRequirementArgs(
                        key=conventions.SITE_LABEL, operator='In', values=[conventions.Site.HOME]
                    )
                ]
            )
        ]
    )
    as_json = {
        'nodeSelectorTerms': [
            {'matchExpressions': [{'key': conventions.SITE_LABEL, 'operator': 'In', 'values': [conventions.Site.HOME]}]}
        ]
    }
    return typed, as_json


#: The home site's nodes, as a node selector, typed and as JSON: the nodes
#: whose `conventions.SITE_LABEL` says home. A volume that only the home site
#: reaches, such as the NAS's, states it as its node affinity.
HOME_NODE_SELECTOR, HOME_NODE_SELECTOR_JSON = _home_selector()


# -- Node constraints ----------------------------------------------------------

#: The label Kubernetes' kubelet puts on every node with the node's
#: architecture, as Go names it.
_ARCHITECTURE_LABEL = 'kubernetes.io/arch'

#: The taint the node lifecycle controller puts on a node it has lost touch
#: with, with the `NoExecute` effect, which evicts every pod that does not
#: tolerate it.
_UNREACHABLE_TAINT = 'node.kubernetes.io/unreachable'

#: An architecture a node runs, as `_ARCHITECTURE_LABEL` carries it: the
#: worker's, and the cloud nodes'.
type Architecture = Literal['amd64', 'arm64']


@dataclass(frozen=True)
class Constraint[T]:
    """One constraint on the nodes a pod may run on, of one kind, and every declaration it was derived from."""

    value: T
    declarations: tuple[str, ...]
    """What implies the constraint, each in a sentence: the fact about nodes, or the requirement the component declares."""

    def __post_init__(self) -> None:
        if not self.declarations or not all(it.strip() for it in self.declarations):
            raise ValueError(f'a constraint to {self.value} says what implies it: it takes a declaration')

    def __and__(self, other: Constraint[T]) -> Constraint[T]:
        """Both constraints at once: the one value, implied by the declarations of both."""
        if self.value != other.value:
            raise ValueError(
                f'{"; ".join(self.declarations)} holds the pod to {self.value}, and '
                f'{"; ".join(other.declarations)} to {other.value}: no node is both'
            )
        return Constraint(self.value, tuple(dict.fromkeys((*self.declarations, *other.declarations))))


class Keeper(StrEnum):
    """What keeps a pod to one node through what it mounts or requests, which the scheduler reads from the pod itself."""

    VOLUME = 'volume'
    """A volume that binds on the node the pod is first placed on, and keeps it there."""
    BACKED_VOLUME = 'backed volume'
    """A volume its own backup's mover mounts, which binds on the node the pod, or the mover, is first placed on.

    Which of the two is placed first decides the node, so a pod that mounts
    two such volumes could find them bound on two nodes. The mover, the
    volume's binder, is held to the nodes its hold names
    (`Kept.binder_held_to`). A backed volume whose mover mounts a copy of it
    has no binder but the pod, and is a `VOLUME`.
    """
    MOVING_VOLUME = 'moving volume'
    """A volume being copied to the nodes a move names, which binds on the node the copy's destination is placed on.

    The destination, the volume's binder, is held to the nodes its hold
    names (`Kept.binder_held_to`), and the pod, which waits for the copy,
    runs there after it. A second volume of the pod stays bound where it
    is, and a second volume under a move is bound by a destination placed
    apart from the first's, so the pod could find the two on two nodes.
    """
    NODE_VOLUME = 'node volume'
    """A volume that is on one node before any pod is placed, which the volume's own class decides."""
    DEVICE = 'device'
    """A device that a node offers, which the pod requests: the nodes that offer it carry a label (`Kept.offered_on`)."""

    @property
    def has_binder(self) -> bool:
        """Whether another pod may bind the volume in the pod's stead: a backed volume's restic mover, a moving volume's destination."""
        return self in (Keeper.BACKED_VOLUME, Keeper.MOVING_VOLUME)


class TwoBackedVolumes(ValueError):
    """Two backed volumes on one pod: each may be bound by another pod first, so they could bind on two nodes, and the pod run on neither."""


class BackedVolumeBesideNodeVolume(ValueError):
    """A backed volume beside a node volume on one pod: another pod may bind the first off the node the second is on, and the pod run on neither."""


class MovingVolumeBesideVolume(ValueError):
    """A moving volume beside a second volume on one pod: the move's destination binds the first apart from the second, and the pod run on neither."""


@dataclass(frozen=True)
class NodeRequirement:
    """One requirement of a pod's required node affinity: the node's label `key` holds `value`."""

    key: str
    value: str


@dataclass(frozen=True)
class Kept:
    """One hold of a pod to one node by what it mounts or requests, and what implies it."""

    keeper: Keeper
    declaration: str
    """What keeps the pod there, in a sentence: the volume or the device."""
    offered_on: NodeRequirement | None = None
    """For a device, and for a device alone, the label of the nodes that offer it."""
    binder_held_to: tuple[NodeRequirement, ...] = ()
    """For a volume with a binder (`Keeper.has_binder`), and for it alone, the node requirements of the pod that may bind it in the pod's stead."""

    def __post_init__(self) -> None:
        if not self.declaration.strip():
            raise ValueError(f'a pod kept by a {self.keeper} says what keeps it: it takes a declaration')
        if (self.keeper is Keeper.DEVICE) != (self.offered_on is not None):
            raise ValueError(
                f'{self.declaration}: a device, and nothing else, names the label of the nodes that offer it'
            )
        if self.binder_held_to and not self.keeper.has_binder:
            raise ValueError(f'{self.declaration}: a {self.keeper} has no binder for its hold to name')


#: The one site a pod is held to: home. A pod that a fact about nodes or its
#: component's requirement holds to a site is held at home (declarative/
#: workloads.md §1); nothing holds a pod to the cloud.
type HomeSite = Literal[conventions.Site.HOME]


class PodFields(TypedDict):
    """What `Constraints` sets on a pod, typed, as the keyword arguments of `k8s.core.v1.PodSpecArgs`."""

    affinity: k8s.core.v1.AffinityArgs | None
    tolerations: Sequence[k8s.core.v1.TolerationArgs] | None
    priority_class_name: str | None


@dataclass(frozen=True, kw_only=True)
class Constraints:
    """The constraints on the nodes a pod may run on, each built from the declaration that implies it (declarative/workloads.md §1).

    A pod states a node constraint only for a fact about nodes the scheduler
    cannot read from its requests or from what it mounts, or for a
    requirement its component declares; where it runs within them is the
    scheduler's. Three kinds are written here: the home site (`at_home`,
    against `conventions.SITE_LABEL`); an architecture, where an image
    lacks one or a database's data directory was written on the other
    (`on_architecture`); and a pod **kept** to one node by what it
    mounts or requests (`kept`): a volume bound on a node, a device a node
    offers. The scheduler reads that from the pod itself, the
    volume's node affinity or the device request, so it renders no affinity,
    but it holds the pod all the same: without the held priority, free pods
    that reach the node first can leave it pending, since it can run nowhere
    else.

    **A pod that binds a volume on this pod's behalf** — a backed volume's
    restic mover, a moving volume's copy destination — requests no device
    the pod requests, so the scheduler reads nothing of it off the binder.
    `binder_requirements` is what the binder states instead: the pod's own
    `requirements`, and the label of the nodes that offer each device the
    pod requests (`Kept.offered_on`).

    **It renders what a pod carries** (`pod_fields`, typed, and
    `pod_fields_json`, for a spec handed over as JSON): its required node
    affinity, in both forms (`affinity`, `affinity_json`); where it holds the
    pod at home, the toleration of `_UNREACHABLE_TAINT` with no time limit,
    so an outage of the uplink, which the control plane cannot tell from the
    worker's, evicts nothing; and where it holds the pod at all, the held
    `PriorityClass` (`conventions.HELD_PRIORITY_CLASS`), so a free pod
    yields the node to it. A free pod, held and kept by none, carries none
    of the three and is `UNCONSTRAINED`, stated where the pod is declared, so that a
    free pod reads as a decision.

    **Constraints compose** with `&`: a pod under two takes both, with every
    declaration behind each. Two of one kind that disagree are refused,
    since no node would admit the pod. So is a backed volume
    (`Keeper.BACKED_VOLUME`) beside a second backed volume
    (`TwoBackedVolumes`) or beside a node volume
    (`BackedVolumeBesideNodeVolume`): another pod may bind the backed one
    first, off the node the other is or will be bound on, and the pod, which
    needs both, would run on neither. A moving volume
    (`Keeper.MOVING_VOLUME`) is refused beside any second volume, of any
    kind, a second moving volume included (`MovingVolumeBesideVolume`): its
    destination binds it on the target, while the second stays bound where
    it is, or is bound by a destination of its own, placed apart from the
    first's. The hold of a volume with a binder (`Keeper.has_binder`)
    records the requirements the binder was given (`Kept.binder_held_to`),
    and such a volume beside any constraint whose requirement they leave
    out, of `binder_requirements` — a site, an architecture, or the nodes
    that offer a device (`Keeper.DEVICE`) — is refused as a `ValueError`:
    the binder could bind the volume on a node that constraint refuses. So every constraint is composed into those the
    binder is derived from, before the volume's hold, and not onto the
    pod's after it. A contradiction across kinds, such as
    the home site and an architecture no home node runs, is not refused,
    since which architectures a site's nodes run is a fact about the nodes
    rather than about the constraints.
    """

    site: Constraint[HomeSite] | None = None
    architecture: Constraint[Architecture] | None = None
    kept: tuple[Kept, ...] = ()
    """Each hold of the pod to one node by what it mounts or requests (`kept`)."""

    def __post_init__(self) -> None:
        backed = [it.declaration for it in self.kept if it.keeper is Keeper.BACKED_VOLUME]
        on_a_node = [it.declaration for it in self.kept if it.keeper is Keeper.NODE_VOLUME]
        moving = [it.declaration for it in self.kept if it.keeper is Keeper.MOVING_VOLUME]
        volumes = [it.declaration for it in self.kept if it.keeper is not Keeper.DEVICE]
        for volume in (it for it in self.kept if it.keeper.has_binder):
            off = [it for it in self.binder_requirements if it not in volume.binder_held_to]
            if off:
                missing = ', '.join(f'{it.key}={it.value}' for it in off)
                raise ValueError(
                    f'{volume.declaration}; {"; ".join(self._implying(off))}: one pod mounts a {volume.keeper} beside '
                    f'constraints its binder was not given ({missing}), so the binder may bind it on a node they refuse'
                )
        if moving and len(volumes) > 1:
            raise MovingVolumeBesideVolume(
                f'{"; ".join(volumes)}: one pod mounts a moving volume beside a second volume, '
                "and the move's destination binds the first apart from where the second is bound"
            )
        if len(backed) > 1:
            raise TwoBackedVolumes(
                f'{"; ".join(backed)}: one pod mounts more than one backed volume, which another pod may bind first, '
                'so they could bind on different nodes'
            )
        if backed and on_a_node:
            raise BackedVolumeBesideNodeVolume(
                f'{"; ".join(backed)}; {"; ".join(on_a_node)}: one pod mounts a backed volume beside a node volume, '
                'and another pod may bind the first off the node the second is on'
            )

    def __and__(self, other: Constraints) -> Constraints:
        return Constraints(
            site=_both(self.site, other.site),
            architecture=_both(self.architecture, other.architecture),
            kept=tuple(dict.fromkeys((*self.kept, *other.kept))),
        )

    @property
    def holds(self) -> bool:
        """Whether these constraints hold the pod to some nodes or keep it to one, which gives it the held priority."""
        return self.site is not None or self.architecture is not None or bool(self.kept)

    @property
    def requirements(self) -> tuple[NodeRequirement, ...]:
        """The node label each constraint requires, with the one value it admits; none for a pod they leave free or only keep."""
        return tuple(
            NodeRequirement(key, str(constraint.value))
            for key, constraint in ((conventions.SITE_LABEL, self.site), (_ARCHITECTURE_LABEL, self.architecture))
            if constraint is not None
        )

    def _implying(self, requirements: list[NodeRequirement]) -> list[str]:
        """The declarations behind `requirements`, each once: the site's or the architecture's, or the device's hold."""
        found: list[str] = []
        for key, constraint in ((conventions.SITE_LABEL, self.site), (_ARCHITECTURE_LABEL, self.architecture)):
            if constraint is not None and any(it.key == key for it in requirements):
                found.extend(constraint.declarations)
        found.extend(it.declaration for it in self.kept if it.offered_on is not None and it.offered_on in requirements)
        return list(dict.fromkeys(found))

    @property
    def binder_requirements(self) -> tuple[NodeRequirement, ...]:
        """The node label each constraint requires of a pod that binds a volume in this pod's stead, with the one value it admits.

        `requirements`, and the label of the nodes that offer each device the
        pod requests (`Kept.offered_on`): the binder requests none of them,
        so its own requests leave the scheduler free to place it on a node
        without the device.
        """
        offered = (it.offered_on for it in self.kept if it.offered_on is not None)
        return tuple(dict.fromkeys((*self.requirements, *offered)))

    @property
    def affinity(self) -> k8s.core.v1.AffinityArgs | None:
        """The pod's required node affinity: one term, every constraint a requirement in it; none for a free pod."""
        requirements = self.requirements
        if not requirements:
            return None
        return k8s.core.v1.AffinityArgs(
            node_affinity=k8s.core.v1.NodeAffinityArgs(
                required_during_scheduling_ignored_during_execution=k8s.core.v1.NodeSelectorArgs(
                    node_selector_terms=[
                        k8s.core.v1.NodeSelectorTermArgs(
                            match_expressions=[
                                k8s.core.v1.NodeSelectorRequirementArgs(key=it.key, operator='In', values=[it.value])
                                for it in requirements
                            ]
                        )
                    ]
                )
            )
        )

    @property
    def affinity_json(self) -> Mapping[str, Any] | None:
        """`affinity` as Kubernetes' `Affinity` in JSON, for a pod whose spec is handed over as JSON."""
        requirements = self.requirements
        if not requirements:
            return None
        terms = [{'matchExpressions': [{'key': it.key, 'operator': 'In', 'values': [it.value]} for it in requirements]}]
        return {'nodeAffinity': {'requiredDuringSchedulingIgnoredDuringExecution': {'nodeSelectorTerms': terms}}}

    def _tolerations_json(self) -> list[dict[str, str]] | None:
        if self.site is None:
            return None
        return [{'key': _UNREACHABLE_TAINT, 'operator': 'Exists', 'effect': 'NoExecute'}]

    @property
    def tolerations(self) -> list[k8s.core.v1.TolerationArgs] | None:
        """For a pod held at home, the unreachable taint tolerated with no time limit; none otherwise.

        From the control plane, an unreachable home node and a down uplink
        look the same, and the taint's default toleration deletes the pod
        after 300 s while it runs. Its replacement can only be placed at
        home, so it would wait, and the kubelet would kill the running
        original for it once the uplink returned. This holds while the home
        site has one node.
        """
        tolerations = self._tolerations_json()
        if tolerations is None:
            return None
        return [
            k8s.core.v1.TolerationArgs(key=it['key'], operator=it['operator'], effect=it['effect'])
            for it in tolerations
        ]

    @property
    def priority_class_name(self) -> str | None:
        """The held `PriorityClass` for a pod these constraints hold; none for a free pod, which names no class."""
        return conventions.HELD_PRIORITY_CLASS if self.holds else None

    def pod_fields(self) -> PodFields:
        """What the pod carries, as the keyword arguments of `k8s.core.v1.PodSpecArgs`: each one `None` where it carries none."""
        return PodFields(
            affinity=self.affinity, tolerations=self.tolerations, priority_class_name=self.priority_class_name
        )

    def pod_fields_json(self) -> dict[str, Any]:
        """What the pod carries, as the fields of a pod spec in JSON: only those it carries, so a free pod's is empty."""
        fields = {
            'affinity': self.affinity_json,
            'tolerations': self._tolerations_json(),
            'priorityClassName': self.priority_class_name,
        }
        return {key: value for key, value in fields.items() if value is not None}


def _both[T](one: Constraint[T] | None, other: Constraint[T] | None) -> Constraint[T] | None:
    if one is None:
        return other
    if other is None:
        return one
    return one & other


def at_home(declaration: str) -> Constraints:
    """The pod held at the home site, for `declaration`: the fact about nodes, or the requirement the component declares, that implies it."""
    home: HomeSite = conventions.Site.HOME
    return Constraints(site=Constraint(home, (declaration,)))


def kept(
    keeper: Keeper,
    declaration: str,
    *,
    offered_on: NodeRequirement | None = None,
    binder_held_to: tuple[NodeRequirement, ...] = (),
) -> Constraints:
    """The pod kept to one node by `keeper`, for `declaration`: held, at the held priority, with no affinity of its own.

    :param offered_on: For a device, the label of the nodes that offer it,
        which a pod that binds a volume in this pod's stead is held to
        (`Constraints.binder_requirements`).
    :param binder_held_to: For a volume with a binder (`Keeper.has_binder`),
        the node requirements its binder was given; a constraint whose
        requirement they leave out is refused beside it.
    """
    return Constraints(kept=(Kept(keeper, declaration, offered_on=offered_on, binder_held_to=binder_held_to),))


#: The classes of a workload's claim on a node's shared disk: the claim binds
#: on the node its first consumer is placed on, and its volume is on the disk
#: the node's other writers use. A `local-clone` claim is on that disk too and
#: is none of these: a backup's mover mounts it, no workload does, and it
#: binds before any consumer (cluster/storage.md §3.4).
SHARED_DISK_CLASSES = (conventions.SC_LOCAL, conventions.SC_LOCAL_PATH)


def writer_annotations(storage_class: str) -> Mapping[str, str]:
    """What a pod that writes to a claim of `storage_class` carries in its metadata: its blockio class, or nothing.

    A claim of `SHARED_DISK_CLASSES` is on the disk the node's other writers
    share, etcd's among them on a control plane, so its pod writes in
    `conventions.ETCD_DISK_WRITER` (cluster/nodes.md §1.2). A pod that mounts
    a claim of any other class takes none: a node volume and the NAS are
    disks of their own.
    """
    if storage_class in SHARED_DISK_CLASSES:
        return conventions.ETCD_DISK_WRITER.pod_annotation
    return {}


def on_architecture(architecture: Architecture, declaration: str) -> Constraints:
    """The pod held to nodes of `architecture`, for `declaration`, such as an image pinned for that architecture alone."""
    return Constraints(architecture=Constraint(architecture, (declaration,)))


#: A free pod: its constraints hold it to no nodes, so it carries no
#: affinity, no toleration and no priority class, and the scheduler places
#: it on any node it fits. It is stated where the pod is declared, so that a
#: free pod reads as a decision.
UNCONSTRAINED = Constraints()


# -- A container's resources ---------------------------------------------------


class NodeClass(StrEnum):
    """A class of this cluster's nodes, whose cores do the same work (cluster/nodes.md §4.4).

    A CPU figure is the work of one core of the node it was read on, so a
    reading holds a CPU limit on the classes it covers alone.
    """

    CONTROL_PLANE = 'control plane'
    """The control planes (cluster/nodes.md §4.4)."""
    WORKER = 'worker'
    """The worker (cluster/nodes.md §4.4)."""


class LegacyNode(StrEnum):
    """A node of the legacy cluster, which a legacy CPU peak names: its cores are neither of this cluster's classes (cluster/nodes.md §4.4)."""

    HOMELAB = 'aetf-arch-homelab'
    VPS = 'aetf-arch-vps'


def _reason(what: str, reason: str | None) -> None:
    if reason is not None and not reason.strip():
        raise ValueError(f'{what} is given a blank reason: a reason says why')


@dataclass(frozen=True)
class Memory:
    """A container's memory in MiB: what the scheduler reserves for it, and where the kernel stops it.

    `reason` is why the limit stands where its `Measured` basis's running
    reading does not hold it: `Resources` refuses such a limit without one,
    and refuses one on any other limit. No reason lets a limit stand that its
    basis's start does not fit under (`Start`).
    """

    request: int
    limit: int
    reason: str | None = None

    def __post_init__(self) -> None:
        if self.request > self.limit:
            raise ValueError(f'a memory request of {self.request} MiB is above its limit of {self.limit} MiB')
        _reason(f'a memory limit of {self.limit} MiB', self.reason)


@dataclass(frozen=True)
class Cpu:
    """A container's CPU in millicores: what the scheduler reserves for it, and where the kernel throttles it.

    `reason` is why the limit stands where its `Measured` basis's running
    reading does not hold it: `Resources` refuses such a limit without one,
    and refuses one on any other limit. No reason lets a limit stand that its
    basis's start does not fit under (`Start`).
    """

    request: int
    limit: int
    reason: str | None = None

    def __post_init__(self) -> None:
        if self.request > self.limit:
            raise ValueError(f'a CPU request of {self.request}m is above its limit of {self.limit}m')
        _reason(f'a CPU limit of {self.limit}m', self.reason)


@dataclass(frozen=True, kw_only=True)
class Legacy:
    """The legacy cluster's declaration and peaks of the same container, cited for the shape of its need.

    It holds no figure and refuses none: the legacy nodes are another CPU
    architecture and the workload is not the same one, so its numbers are not
    carried over (cluster/migration.md §0 rule 7). The peaks are read as a
    `Measured` basis reads them, over `window` in `source`.
    """

    declared: str
    """The legacy requests and limits, as `kubectl get` reads them."""
    working_set: float
    """The working set's peak, in MiB."""
    cpu: float
    """The five-minute CPU rate's peak, in cores of `node`."""
    throttled: float | None
    """The percentage of its CFS periods the kernel throttled; `None` where it has no CPU limit, and so no periods."""
    kills: int
    """Its kills for memory over the window."""
    node: LegacyNode
    window: str
    source: str


#: A peak at or above this share of the limit it was read under is within
#: 5 % of it, and ran into it (cluster/nodes.md §4.4).
_NEAR_LIMIT = 0.95

#: The percentage of its CFS periods throttled at or above which a reading ran
#: into its CPU limit (cluster/nodes.md §4.4).
_THROTTLED_AT_LIMIT = 5.0


#: The share of a memory limit a start's peak may not reach. One start's peak
#: says only so much of the next one's: the starts of one image, its binary's
#: pages charged to each, spread by about 5 % of their peak from run to run,
#: so a limit one start came this close to is one the next may run into.
_START_MARGIN = 0.95


@dataclass(frozen=True, kw_only=True)
class Start:
    """A start of the container, from its process starting to its first healthy answer, and the time its probes allow it.

    A start faults in the pages of the container's binary, which the kernel
    charges to the container wherever no other cgroup already holds them.
    Under a memory limit that binary and the heap of its start do not fit
    in, the start reads its own binary back from disk as fast as the kernel
    reclaims it, and spends on that the CPU its CPU limit throttles. A
    container that runs within its limits can therefore fail every start
    under them, and loop once it restarts (declarative/workloads.md §1).

    It holds a memory limit its `memory` stays under 95 % of, and a CPU limit
    at or above the one it was read under, where it answered within the
    `window` its probes allow. Its time is a CPU reading, the work of the
    cores it ran on, so it holds on the classes in `nodes` alone, as any CPU
    reading does (cluster/nodes.md §4.4).
    """

    memory: float
    """The start's peak, in MiB, with the whole of its binary charged to it: read on a start whose binary's pages the page cache did not hold, under no memory limit or under one it did not reach, or bounded by the binary's size and the heap of a start (`bounded`)."""
    cpu_limit: int | None
    """The CPU limit, in millicores, it was read under; `None` where it ran under none."""
    seconds: float
    """The seconds from its process starting to its first healthy answer, or to its pod's `Ready` condition, which comes no sooner."""
    nodes: tuple[NodeClass, ...]
    """The node classes the start was read on, a host's being the class whose cores are that host's."""
    window: int
    """The seconds its probes allow a start: until a liveness or startup probe kills it, or, under a readiness probe alone, which kills nothing, until its Deployment's progress deadline."""
    source: str
    note: str = ''
    """What the start is read beside that no other field states."""

    def __post_init__(self) -> None:
        if not self.nodes:
            raise ValueError(f'a start read from {self.source} names no node class it was read on')

    @classmethod
    def bounded(
        cls,
        *,
        binary: float,
        heap: float,
        cpu_limit: int | None,
        seconds: float,
        nodes: tuple[NodeClass, ...],
        window: int,
        source: str,
        note: str = '',
    ) -> Start:
        """A start read on the cluster it runs on, its memory bounded rather than read.

        The start is its pod's, under its limits, and `seconds` runs to the
        pod's `Ready` condition. `heap` is the peak, in MiB, of its anonymous
        memory over the start's first two minutes, as the cluster's metrics
        read it, and `binary` the size, in MiB, of the files its process
        maps, read in its pinned image. Together they bound from above what
        its binary and its heap charge a start; kernel memory, and the pages
        of files other than the binary's, are not in them. `source` names the
        start, by its node and its time, and what `binary` counts where it is
        more than the one executable.
        """
        return cls(
            memory=round(binary + heap, 1),
            cpu_limit=cpu_limit,
            seconds=seconds,
            nodes=nodes,
            window=window,
            source=source,
            note='; '.join(
                part
                for part in (
                    f'its memory is the {binary} MiB of its binary beside the {heap} MiB peak of its heap',
                    note,
                )
                if part
            ),
        )

    def unfit_memory(self, limit: int) -> str | None:
        """How the start does not fit a memory limit of `limit` MiB, or `None` where it fits."""
        if self.memory >= _START_MARGIN * limit:
            return f'its start peaks at {self.memory} MiB, 95 % of it or above'
        return None

    def unfit_cpu(self, limit: int) -> str | None:
        """How the start does not fit a CPU limit of `limit` millicores, or `None` where it fits."""
        if self.cpu_limit is None:
            return 'its start was read under no CPU limit, which says nothing of a start under one'
        if limit < self.cpu_limit:
            return f'its start was read under a {self.cpu_limit}m limit, which says nothing of a start under less'
        if self.seconds > self.window:
            return f'its start answered in {self.seconds} s, past the {self.window} s its probes allow'
        return None


@dataclass(frozen=True)
class Unprobed:
    """A container whose start no probe bounds: nothing kills it or holds it out of service while it starts, so its limits answer to its running reading alone.

    `reason` says why no probe watches it.
    """

    reason: str

    def __post_init__(self) -> None:
        if not self.reason.strip():
            raise ValueError('a container with no probe says why it has none')


@dataclass(frozen=True, kw_only=True)
class Measured:
    """The container's own peaks on this cluster, over a window, the limits they were read under, and the node classes the reading covers.

    The one basis that holds a limit, and it holds only the limit it was read
    under, and only where it did not run into it (cluster/nodes.md §4.4): a
    working set within 5 % of the memory limit, or a kill for memory, ran into
    that limit; a five-minute rate within 5 % of the CPU limit, or 5 % or more
    of the CFS periods throttled, ran into that one. The CPU peak and
    `throttled` hold on the classes in `nodes` alone; a class it leaves out is
    one no reading covers. The peaks are a running container's, which say
    nothing of its start, so the reading carries its `start` beside them.
    """

    working_set: float
    """The peak of `container_memory_working_set_bytes`, in MiB."""
    memory_limit: int
    """The memory limit, in MiB, in force across the whole window, as `kube_pod_container_resource_limits` reads it."""
    cpu: float
    """The peak of the five-minute rate of `container_cpu_usage_seconds_total`, in cores."""
    cpu_limit: int
    """The CPU limit, in millicores, in force across the whole window, read the same way."""
    throttled: float
    """The percentage of its CFS periods the kernel throttled over the window."""
    kills: int
    """Its kills for memory over the window."""
    nodes: tuple[NodeClass, ...]
    window: str
    source: str
    start: Start | Unprobed
    """The container's start, which its limits fit beside its peaks, or why no probe bounds it."""
    note: str = ''
    """What the peaks are read beside that no other field states, such as a reading under an earlier limit."""

    def __post_init__(self) -> None:
        if not self.nodes:
            raise ValueError(f'a reading over {self.window} names no node class it covers')

    def ran_into_memory_limit(self) -> str | None:
        """How the reading ran into its memory limit, or `None` where it did not."""
        if self.kills > 0:
            return f'it was killed for memory over {self.window} under its {self.memory_limit} MiB limit, kills: {self.kills}'
        if self.working_set >= _NEAR_LIMIT * self.memory_limit:
            return (
                f'its {self.working_set} MiB working set read over {self.window} '
                f'was within 5 % of its {self.memory_limit} MiB limit'
            )
        return None

    def ran_into_cpu_limit(self) -> str | None:
        """How the reading ran into its CPU limit, or `None` where it did not."""
        if self.cpu * 1000 >= _NEAR_LIMIT * self.cpu_limit:
            return f'its {self.cpu} cores read over {self.window} were within 5 % of its {self.cpu_limit}m limit'
        if self.throttled >= _THROTTLED_AT_LIMIT:
            return (
                f'{self.throttled} % of its CFS periods over {self.window} were throttled '
                f'at its {self.cpu_limit}m limit'
            )
        return None


@dataclass(frozen=True)
class Estimate:
    """Figures no reading on this cluster covers, and why; a reading replaces it (cluster/migration.md §0 rule 7)."""

    reason: str

    def __post_init__(self) -> None:
        if not self.reason.strip():
            raise ValueError('an estimate says why it is one')


#: The evidence a container's figures rest on.
type Basis = Legacy | Measured | Estimate


def _cores(millicores: int) -> str:
    """A CPU quantity in the canonical form the API server keeps: whole cores bare, any other figure in millicores."""
    return str(millicores // 1000) if millicores % 1000 == 0 else f'{millicores}m'


@dataclass(frozen=True)
class Resources:
    """A container's memory and CPU, on the basis they rest on (declarative/workloads.md §1).

    Only a reading on this cluster holds a limit, and a `Measured` basis holds
    a limit it was read under and did not run into, and no other. Every other
    limit, one moved from where it was read, one under its peak, or one its
    reading ran into, is refused unless the value gives the reason it stands
    (`reason`), and a reason on a limit the reading holds is refused, so that
    one a later reading has made unnecessary cannot stand. A limit its
    basis's start does not fit under (`Start`) is refused whatever reason it
    gives. A `Legacy` or `Estimate` basis is no reading
    of this container here: it holds no limit, refuses none, and refuses
    every reason.

    It renders as a pod spec's `resources` (`requirements`) and as the map a
    chart's values or an operator object take (`rendered`).
    """

    memory: Memory
    cpu: Cpu
    basis: Basis

    def __post_init__(self) -> None:
        memory = f'a memory limit of {self.memory.limit} MiB'
        cpu = f'a CPU limit of {self.cpu.limit}m'
        basis = self.basis
        if not isinstance(basis, Measured):
            for what, reason in ((memory, self.memory.reason), (cpu, self.cpu.reason)):
                if reason is not None:
                    raise ValueError(f'{what} rests on no reading here, so its reason argues nothing: {reason}')
            return
        for what, limit, read_under, unit, ran_into, reason in (
            (memory, self.memory.limit, basis.memory_limit, ' MiB', basis.ran_into_memory_limit(), self.memory.reason),
            (cpu, self.cpu.limit, basis.cpu_limit, 'm', basis.ran_into_cpu_limit(), self.cpu.reason),
        ):
            unheld = (
                f'it is not the {read_under}{unit} its reading over {basis.window} was taken under'
                if limit != read_under
                else ran_into
            )
            if unheld is not None and reason is None:
                raise ValueError(f'{what} is not held by its reading: {unheld}, and it gives no reason')
            if unheld is None and reason is not None:
                raise ValueError(
                    f'{what} is held by its reading over {basis.window}, so its reason argues nothing: {reason}'
                )
        start = basis.start
        if isinstance(start, Start):
            for what, unfit in (
                (memory, start.unfit_memory(self.memory.limit)),
                (cpu, start.unfit_cpu(self.cpu.limit)),
            ):
                if unfit is not None:
                    raise ValueError(f'{what} does not fit its start: {unfit}')

    def rendered(self) -> dict[str, dict[str, str]]:
        """The `resources` map a chart's values, an operator object or a container as JSON take: each request and each limit."""
        return {
            'requests': {'cpu': _cores(self.cpu.request), 'memory': f'{self.memory.request}Mi'},
            'limits': {'cpu': _cores(self.cpu.limit), 'memory': f'{self.memory.limit}Mi'},
        }

    def requirements(self) -> k8s.core.v1.ResourceRequirementsArgs:
        """The `resources` of a container in a typed pod spec."""
        rendered = self.rendered()
        return k8s.core.v1.ResourceRequirementsArgs(requests=rendered['requests'], limits=rendered['limits'])
