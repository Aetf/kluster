"""The cluster's DNS in the `k8s-base` program: one replica on each site, and the Service preferring the one at its client's.

The program runs whole under mocks (`k8s_base_installation`), and the cases
read the two patches it declares over Talos' CoreDNS objects. The
independent source is Talos' manifest itself, transcribed below at v1.13.9:
the patches name its objects and only fields it leaves unset, and the
spread's selector matches the pods of its template. The literals written here
are Kubernetes' contracts: the label the EndpointSlice controller reads a
node's zone from, and the distributions that prefer a client's own zone.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any, cast

import pytest_asyncio
from k8s_base_installation import CHART, Run, applied
from node_selection import matches

from kluster import conventions

DEPLOYMENT_PATCH = 'kubernetes:apps/v1:DeploymentPatch'
SERVICE_PATCH = 'kubernetes:core/v1:ServicePatch'

#: The label the EndpointSlice controller reads a node's zone from, which a
#: Service's `trafficDistribution` hints are written in (Kubernetes'
#: `v1.LabelTopologyZone`).
ZONE_LABEL = 'topology.kubernetes.io/zone'

#: The distributions that send a client to an endpoint in its own zone where
#: there is one: `PreferSameZone`, and `PreferClose`, its older name.
SAME_ZONE = ('PreferSameZone', 'PreferClose')

#: Fields of a patch that say which object it patches rather than what it sets.
IDENTITY = {('apiVersion',), ('kind',), ('metadata', 'name'), ('metadata', 'namespace')}

#: Talos' CoreDNS Deployment as its manifest writes it: every field it sets,
#: transcribed from `CoreDNSDeployment` in
#: `internal/app/machined/pkg/controllers/k8s/internal/k8stemplates/coredns.go`
#: at v1.13.9 (commit `3ebd10a7c1bd`), L217–389. The image is the
#: configuration's, so it stands as a placeholder.
TALOS_DEPLOYMENT: dict[str, Any] = {
    'apiVersion': 'apps/v1',
    'kind': 'Deployment',
    'metadata': {
        'name': 'coredns',
        'namespace': 'kube-system',
        'labels': {'k8s-app': 'kube-dns', 'kubernetes.io/name': 'CoreDNS'},
    },
    'spec': {
        'replicas': 2,
        'strategy': {'type': 'RollingUpdate', 'rollingUpdate': {'maxUnavailable': 1}},
        'selector': {'matchLabels': {'k8s-app': 'kube-dns'}},
        'template': {
            'metadata': {'labels': {'k8s-app': 'kube-dns'}},
            'spec': {
                'nodeSelector': {'kubernetes.io/os': 'linux'},
                'affinity': {
                    'podAntiAffinity': {
                        'preferredDuringSchedulingIgnoredDuringExecution': [
                            {
                                'weight': 100,
                                'podAffinityTerm': {
                                    'labelSelector': {
                                        'matchExpressions': [
                                            {'key': 'k8s-app', 'operator': 'In', 'values': ['kube-dns']}
                                        ]
                                    },
                                    'topologyKey': 'kubernetes.io/hostname',
                                },
                            }
                        ]
                    }
                },
                'serviceAccountName': 'coredns',
                'priorityClassName': 'system-cluster-critical',
                'tolerations': [
                    {'key': 'node-role.kubernetes.io/control-plane', 'operator': 'Exists', 'effect': 'NoSchedule'},
                    {
                        'key': 'node.cloudprovider.kubernetes.io/uninitialized',
                        'operator': 'Exists',
                        'effect': 'NoSchedule',
                    },
                ],
                'containers': [
                    {
                        'name': 'coredns',
                        'image': 'the image the configuration names',
                        'imagePullPolicy': 'IfNotPresent',
                        'resources': {'limits': {'memory': '170Mi'}, 'requests': {'cpu': '100m', 'memory': '70Mi'}},
                        'env': [{'name': 'GOMEMLIMIT', 'value': '161MiB'}],
                        'args': ['-conf', '/etc/coredns/Corefile'],
                        'volumeMounts': [{'name': 'config-volume', 'mountPath': '/etc/coredns', 'readOnly': True}],
                        'ports': [
                            {'name': 'dns', 'protocol': 'UDP', 'containerPort': 53},
                            {'name': 'dns-tcp', 'protocol': 'TCP', 'containerPort': 53},
                            {'name': 'metrics', 'protocol': 'TCP', 'containerPort': 9153},
                        ],
                        'livenessProbe': {
                            'httpGet': {'path': '/health', 'port': 8080, 'scheme': 'HTTP'},
                            'initialDelaySeconds': 60,
                            'timeoutSeconds': 5,
                            'successThreshold': 1,
                            'failureThreshold': 5,
                        },
                        'readinessProbe': {'httpGet': {'path': '/ready', 'port': 8181, 'scheme': 'HTTP'}},
                        'securityContext': {
                            'allowPrivilegeEscalation': False,
                            'capabilities': {'add': ['NET_BIND_SERVICE'], 'drop': ['ALL']},
                            'readOnlyRootFilesystem': True,
                        },
                    }
                ],
                'dnsPolicy': 'Default',
                'volumes': [
                    {
                        'name': 'config-volume',
                        'configMap': {'name': 'coredns', 'items': [{'key': 'Corefile', 'path': 'Corefile'}]},
                    }
                ],
            },
        },
    },
}

#: Talos' `kube-dns` Service as its manifest writes it, from `CoreDNSService`
#: in the same file, L23–87, for a cluster with both families: the addresses
#: are the configuration's, so they stand as placeholders.
TALOS_SERVICE: dict[str, Any] = {
    'apiVersion': 'v1',
    'kind': 'Service',
    'metadata': {
        'name': 'kube-dns',
        'namespace': 'kube-system',
        'annotations': {'prometheus.io/scrape': 'true', 'prometheus.io/port': '9153'},
        'labels': {'k8s-app': 'kube-dns', 'kubernetes.io/cluster-service': 'true', 'kubernetes.io/name': 'CoreDNS'},
    },
    'spec': {
        'selector': {'k8s-app': 'kube-dns'},
        'clusterIP': 'the configuration DNS address',
        'ports': [
            {'name': 'dns', 'port': 53, 'protocol': 'UDP', 'targetPort': 53},
            {'name': 'dns-tcp', 'port': 53, 'protocol': 'TCP', 'targetPort': 53},
            {'name': 'metrics', 'port': 9153, 'protocol': 'TCP', 'targetPort': 9153},
        ],
        'clusterIPs': ['the configuration DNS address', 'its IPv6 DNS address'],
        'ipFamilies': ['IPv4', 'IPv6'],
        'ipFamilyPolicy': 'RequireDualStack',
    },
}


@pytest_asyncio.fixture(scope='module', loop_scope='module', name='applied')
async def applied_fixture() -> Run:
    """The stack as its file holds it: every sealed value it declares, sealed in."""
    return await applied()


def _one(run: Run, kind: str) -> dict[str, Any]:
    (declared,) = [it.inputs for it in run.monitor.of_type(kind)]
    return declared


def _spread(run: Run) -> dict[str, Any]:
    (spread,) = _one(run, DEPLOYMENT_PATCH)['spec']['template']['spec']['topologySpreadConstraints']
    return cast('dict[str, Any]', spread)


# -- The spread ----------------------------------------------------------------


def test_the_spread_counts_the_pods_of_talos_template(applied: Run) -> None:
    """A selector that matched no CoreDNS pod would count none, and the spread would place every replica anywhere."""
    labels = TALOS_DEPLOYMENT['spec']['template']['metadata']['labels']

    assert matches(_spread(applied)['labelSelector'], labels)


# -- The Service -----------------------------------------------------------------


def test_the_service_prefers_the_replica_at_its_clients_site(applied: Run) -> None:
    """Its traffic goes to an endpoint in the client's zone, and a node's zone is its site."""
    service = _one(applied, SERVICE_PATCH)

    assert service['spec']['trafficDistribution'] in SAME_ZONE
    assert conventions.SITE_LABEL == ZONE_LABEL


# -- The layer over Talos' objects -------------------------------------------------


def _paths(value: object, prefix: tuple[str, ...] = ()) -> Iterator[tuple[str, ...]]:
    """Every field a manifest sets, as the keys leading to it, the items of a list under one `[]`."""
    if prefix:
        yield prefix
    if isinstance(value, Mapping):
        for key, it in cast('Mapping[str, object]', value).items():
            yield from _paths(it, (*prefix, key))
    elif isinstance(value, list):
        for it in cast('list[object]', value):
            yield from _paths(it, (*prefix, '[]'))


def _leaves(value: object, prefix: tuple[str, ...] = ()) -> Iterator[tuple[str, ...]]:
    """Every value a manifest sets, as the keys leading to it."""
    if isinstance(value, Mapping):
        for key, it in cast('Mapping[str, object]', value).items():
            yield from _leaves(it, (*prefix, key))
    elif isinstance(value, list):
        for it in cast('list[object]', value):
            yield from _leaves(it, (*prefix, '[]'))
    else:
        yield prefix


def test_each_patch_names_the_object_talos_manifest_declares(applied: Run) -> None:
    """A patch of an object that does not exist fails; one of another object patches the wrong thing."""
    for kind, manifest in ((DEPLOYMENT_PATCH, TALOS_DEPLOYMENT), (SERVICE_PATCH, TALOS_SERVICE)):
        patch = _one(applied, kind)
        for path in IDENTITY:
            assert _at(patch, path) == _at(manifest, path), (kind, path)


def test_the_patches_set_only_fields_talos_manifest_leaves_unset(applied: Run) -> None:
    """Talos' apply of its manifest then never names a field the patches own, and so never takes one.

    A field the manifest sets, a list it writes or a map key it writes, is
    one Talos' forced apply would take back on its next sync.
    """
    for kind, manifest in ((DEPLOYMENT_PATCH, TALOS_DEPLOYMENT), (SERVICE_PATCH, TALOS_SERVICE)):
        set_by_talos = set(_paths(manifest))
        patched = set(_leaves(_one(applied, kind))) - IDENTITY

        assert patched, kind
        assert sorted(patched & set_by_talos) == [], kind


def test_the_patches_wait_for_the_cni(applied: Run) -> None:
    """No pod of the rollout the Deployment's patch waits for becomes ready before Cilium is installed."""
    cilium = applied.urn(CHART, 'cilium')
    for kind in (DEPLOYMENT_PATCH, SERVICE_PATCH):
        (patch,) = applied.monitor.of_type(kind)

        assert cilium in _behind(applied, applied.urn(kind, patch.name)), kind


def _at(value: object, path: tuple[str, ...]) -> object:
    for key in path:
        value = cast('dict[str, object]', value).get(key) if isinstance(value, dict) else None
    return value


def _behind(run: Run, urn: str) -> set[str]:
    """Every registration `urn` waits for, through the children of each component it waits for and their dependencies."""
    registrations = run.monitor.registrations
    reached: set[str] = set()
    frontier = list(registrations[urn].dependencies)
    while frontier:
        dependency = frontier.pop()
        if dependency in reached:
            continue
        reached.add(dependency)
        frontier.extend(registrations[dependency].dependencies if dependency in registrations else [])
        frontier.extend(other for other, request in registrations.items() if request.parent == dependency)
    return reached
