"""The `k8s-base` program's stand-ins and its whole run: what `physical` has published, the pins, the fetched manifest.

Every suite that runs `k8s_base.main` whole needs the same three things the
program reads besides its kubeconfig, so they are here rather than in any one
of those suites (framework/testing.md §2): `test_stack_programs.py` runs it for
its providers, `test_cilium.py` for what Cilium declares, and every suite that
takes an `applied` fixture for what the other components install. `applied`
is that run, and `Run` reads what it registered. Its configuration holds what
the committed stack file holds: every sealed value the stack declares, sealed
in (`SEALED`). `sealed_values` builds those values for any stack, with the
Secrets ported to it as they are (`PORTED`), and `test_stack_programs.py`
seals in each of its programs' values through it.

`sealed_without` is that configuration less the values it names: a stack
file missing a value its program reads, which stops the run at that read.

Every value is invented. The addresses are documentation and private ranges
of the families each output carries, and each output holds addresses no other
output holds, so a pool built from the wrong output reads differently.
"""

from __future__ import annotations

import json
from collections.abc import Generator
from contextlib import contextmanager
from types import ModuleType
from typing import Any

import mock_monitor
import pulumi
import pytest
from client_kubeconfig import KUBECONFIG
from mock_monitor import AUTONAME_SUFFIX as AUTONAME_SUFFIX
from mock_monitor import Recorder, declaring, run_under_backstop

from kluster import conventions
from kluster.components.apps import authelia, emailproxy, exim, hath, immich, matrix, splitpro
from kluster.lib.k8s import KUBECONFIG_KEY, PortedSecret
from kluster.lib.stack_addresses import UnusableAddressOutput
from kluster.lib.versions import ManifestPin

OUTPUTS = conventions.PHYSICAL_OUTPUTS

#: What a fully applied `physical` publishes under each output this program
#: could read, the ones it must not included: the reserved public address is
#: a public IPv4 that is no pool member, and the kubeconfig is a secret that
#: never crosses a StackReference.
PUBLISHED: dict[str, object] = {
    OUTPUTS.cluster_endpoint: '203.0.113.10',
    OUTPUTS.cluster_endpoint_v6: '2001:db8::10',
    OUTPUTS.vip1: '203.0.113.20',
    OUTPUTS.node_private_ips: {node: f'10.0.1.{11 + index}' for index, node in enumerate(conventions.CLOUD_NODES)},
    OUTPUTS.node_guas: {node: f'2001:db8:1::{11 + index}' for index, node in enumerate(conventions.CLOUD_NODES)},
    OUTPUTS.volume_ids: {
        node: {
            conventions.BOOT_VOLUME: f'ocid1.bootvolume.oc1.phx.{node}',
            **{
                name: f'ocid1.volume.oc1.phx.{name}'
                for name, entry in conventions.NODE_VOLUMES.items()
                if entry.attached_node == node
            },
        }
        for node in conventions.CLOUD_NODES
    },
    OUTPUTS.vnic_ids: {node: f'ocid1.vnic.oc1.phx.{node}' for node in conventions.CLOUD_NODES},
    OUTPUTS.kubeconfig: {},
}

DIGEST = f'sha256:{"d" * 64}'

#: The pins the program reads, in the direct YAML shape `versions/` holds:
#: a chart or manifest as a mapping, a scalar as itself
#: (framework/pulumi.md §3.2). Each chart and image added beside Cilium's is
#: at a version and a digest no real pin names, and one chart is served from
#: an HTTP repository, so one installed from anything but its pin reads
#: differently.
VERSIONS_CONFIG: dict[str, object] = {
    'versions:chart-cilium': {
        'repository': 'oci://registry.example.invalid/charts',
        'version': '1.20.1',
        'digest': DIGEST,
        'definitions': False,
    },
    'versions:chart-sealed-secrets': {
        'repository': 'oci://registry.example.invalid/charts',
        'version': '9.1.0',
        'digest': f'sha256:{"1" * 64}',
        'definitions': True,
    },
    'versions:chart-cert-manager': {
        'repository': 'oci://registry.example.invalid/charts',
        'version': 'v9.2.0',
        'digest': f'sha256:{"2" * 64}',
        'definitions': True,
        'render-values': {'crds.enabled': 'true'},
    },
    'versions:chart-reloader': {
        'repository': 'https://charts.example.invalid/',
        'version': '9.3.0',
        'definitions': False,
    },
    'versions:chart-gha-runner-scale-set-controller': {
        'repository': 'oci://registry.example.invalid/charts',
        'version': '9.41.0',
        'digest': f'sha256:{"a" * 64}',
        'definitions': False,
    },
    'versions:chart-gha-runner-scale-set': {
        'repository': 'oci://registry.example.invalid/charts',
        'version': '9.41.0',
        'digest': f'sha256:{"a" * 32}{"b" * 32}',
        'definitions': False,
    },
    'versions:chart-cloudnative-pg': {
        'repository': 'oci://registry.example.invalid/charts',
        'version': '9.6.0',
        'digest': f'sha256:{"5" * 64}',
        'definitions': True,
        'floor': {'operator': '1.26', 'document': 'a stand-in floor'},
    },
    'versions:chart-plugin-barman-cloud': {
        'repository': 'oci://registry.example.invalid/charts',
        'version': '9.7.0',
        'digest': f'sha256:{"6" * 64}',
        'definitions': True,
    },
    'versions:chart-volsync': {
        'repository': 'oci://registry.example.invalid/charts',
        'version': '9.8.0',
        'digest': f'sha256:{"7" * 64}',
        'definitions': True,
    },
    'versions:chart-node-feature-discovery': {
        'repository': 'oci://registry.example.invalid/charts',
        'version': '9.9.0',
        'digest': f'sha256:{"8" * 64}',
        'definitions': True,
    },
    'versions:chart-intel-device-plugins-operator': {
        'repository': 'oci://registry.example.invalid/charts',
        'version': '9.10.0',
        'digest': f'sha256:{"9" * 64}',
        'definitions': True,
    },
    'versions:chart-intel-device-plugins-gpu': {
        'repository': 'oci://registry.example.invalid/charts',
        'version': '9.11.0',
        'digest': f'sha256:{"a" * 64}',
        'definitions': False,
    },
    'versions:chart-victoria-metrics-k8s-stack': {
        'repository': 'oci://registry.example.invalid/charts',
        'version': '9.12.0',
        'digest': f'sha256:{"b" * 64}',
        'definitions': True,
    },
    'versions:chart-metrics-server': {
        'repository': 'https://charts.example.invalid/',
        'version': '9.13.0',
        'definitions': False,
    },
    'versions:chart-topolvm': {
        'repository': 'https://charts.example.invalid/',
        'version': '9.39.0',
        'definitions': True,
    },
    'versions:image-metrics-history': f'registry.example.invalid/victoria-metrics:v9.15.0@sha256:{"0" * 64}',
    'versions:image-metrics-backup': f'registry.example.invalid/vmbackup:v9.15.0@sha256:{"1" * 64}',
    'versions:image-metrics-restore': f'registry.example.invalid/vmrestore:v9.15.0@sha256:{"2" * 64}',
    'versions:image-metrics-bucket': f'registry.example.invalid/rclone:9.16.0@sha256:{"3" * 64}',
    'versions:image-metrics-snapshot': f'registry.example.invalid/curl:9.28.0@sha256:{"3" * 32}{"0" * 32}',
    'versions:image-logs-store': f'registry.example.invalid/victoria-logs:v9.55.0@sha256:{"5" * 32}{"6" * 32}',
    'versions:image-logs-agent': f'registry.example.invalid/vlagent:v9.55.0@sha256:{"6" * 32}{"5" * 32}',
    'versions:image-logs-datasource': f'registry.example.invalid/victorialogs-datasource:9.36.0@sha256:{"6" * 32}{"7" * 32}',
    'versions:image-grafana': f'registry.example.invalid/grafana/grafana:9.13.0@sha256:{"8" * 32}{"6" * 32}',
    'versions:image-oci-sdk': f'registry.example.invalid/oci-sdk:9.17.0@sha256:{"4" * 64}',
    'versions:image-github-sdk': f'registry.example.invalid/github-sdk:9.11.0@sha256:{"f" * 32}{"5" * 32}',
    'versions:image-backup-sizes': f'registry.example.invalid/oci-sdk:9.17.0@sha256:{"4" * 32}{"5" * 32}',
    'versions:image-worker-gua-sync': f'registry.example.invalid/oci-sdk:9.17.0@sha256:{"4" * 32}{"6" * 32}',
    'versions:image-etcd-backup': f'registry.example.invalid/talos-backup:v9.18.0@sha256:{"5" * 64}',
    'versions:image-etcd-verify': f'registry.example.invalid/etcd-age:v9.19.0@sha256:{"7" * 64}',
    'versions:image-etcd-verify-bucket': f'registry.example.invalid/rclone:9.21.0@sha256:{"9" * 64}',
    'versions:image-state-backend-dumps': f'registry.example.invalid/rclone:9.27.0@sha256:{"9" * 32}{"0" * 32}',
    'versions:image-volsync-mover': f'registry.example.invalid/volsync:9.20.0@sha256:{"8" * 64}',
    'versions:image-snapshot-controller': f'registry.example.invalid/snapshot-controller:v9.14.0@sha256:{"f" * 32}{"6" * 32}',
    'versions:image-topolvm': f'registry.example.invalid/topolvm:9.40.0@sha256:{"b" * 32}{"7" * 32}',
    'versions:image-postgres-client': f'registry.example.invalid/postgres-client:99@sha256:{"6" * 64}',
    'versions:image-node-check': f'registry.example.invalid/nginx-unprivileged:9.37.0@sha256:{"c" * 32}{"3" * 32}',
    'versions:image-issue-receiver': f'registry.example.invalid/alertmanager-to-github:v9.38.0@sha256:{"e" * 32}{"4" * 32}',
    'versions:image-exim': f'registry.example.invalid/exim-relay:9.22.0@sha256:{"b" * 64}',
    'versions:image-exim-exporter': f'registry.example.invalid/exim_exporter:v9.52.0@sha256:{"a" * 32}{"9" * 32}',
    'versions:image-authelia': f'registry.example.invalid/authelia:v9.23.0@sha256:{"c" * 64}',
    'versions:image-authelia-redis': f'registry.example.invalid/redis:9.24.0@sha256:{"d" * 64}',
    'versions:image-auth-canary': f'registry.example.invalid/curl:9.25.0@sha256:{"e" * 64}',
    'versions:image-auth-canary-target': f'registry.example.invalid/nginx-unprivileged:9.26.0@sha256:{"f" * 64}',
    'versions:image-splitpro': f'registry.example.invalid/splitpro:v9.29.0@sha256:{"a" * 32}{"1" * 32}',
    'versions:image-splitpro-database': f'registry.example.invalid/pgcron-cnpg:99.1@sha256:{"b" * 32}{"1" * 32}',
    'versions:image-database-restore-drill': f'registry.example.invalid/k8s:9.30.0@sha256:{"c" * 32}{"1" * 32}',
    'versions:image-claim-release': f'registry.example.invalid/k8s:9.50.0@sha256:{"c" * 32}{"9" * 32}',
    'versions:image-start-wait': f'registry.example.invalid/curl:9.51.0@sha256:{"b" * 32}{"9" * 32}',
    'versions:image-matrix': f'registry.example.invalid/continuwuity:v9.31.0@sha256:{"d" * 32}{"1" * 32}',
    'versions:image-static-site': f'registry.example.invalid/nginx-unprivileged:9.32.0@sha256:{"e" * 32}{"1" * 32}',
    'versions:image-static-site-git-sync': f'registry.example.invalid/git-sync:v9.37.0@sha256:{"d" * 32}{"2" * 32}',
    'versions:image-syncthing': f'registry.example.invalid/syncthing:9.33.0@sha256:{"f" * 32}{"1" * 32}',
    'versions:image-syncthing-config': f'registry.example.invalid/yq:9.34.0@sha256:{"a" * 32}{"2" * 32}',
    'versions:image-webdav': f'registry.example.invalid/dufs:v9.35.0@sha256:{"b" * 32}{"2" * 32}',
    'versions:image-stdiscosrv': f'registry.example.invalid/discosrv:9.36.0@sha256:{"c" * 32}{"2" * 32}',
    'versions:image-hath': f'registry.example.invalid/hath:9.39.0@sha256:{"f" * 32}{"4" * 32}',
    'versions:image-hath-exporter': f'registry.example.invalid/fluent-bit:9.43.0@sha256:{"e" * 32}{"5" * 32}',
    'versions:image-device-relay': f'registry.example.invalid/socat:9.40.0@sha256:{"a" * 32}{"5" * 32}',
    'versions:image-golinks': f'registry.example.invalid/golinks:99@sha256:{"b" * 32}{"5" * 32}',
    'versions:image-emailproxy': f'registry.example.invalid/emailproxy:9.41.0@sha256:{"c" * 32}{"5" * 32}',
    'versions:image-spoolman': f'registry.example.invalid/spoolman:9.42.0@sha256:{"d" * 32}{"5" * 32}',
    'versions:image-memhub': f'registry.example.invalid/mcp-sdk:9.44.0@sha256:{"e" * 32}{"6" * 32}',
    'versions:image-immich-server': f'registry.example.invalid/immich-server:v9.44.0@sha256:{"e" * 32}{"6" * 32}',
    'versions:image-immich-machine-learning': f'registry.example.invalid/immich-ml:v9.44.0-openvino@sha256:{"f" * 32}{"7" * 32}',
    'versions:image-immich-redis': f'registry.example.invalid/redis:9.45.0@sha256:{"a" * 32}{"6" * 32}',
    'versions:image-immich-redis-exporter': f'registry.example.invalid/redis-exporter:v9.46.0@sha256:{"b" * 32}{"6" * 32}',
    'versions:image-immich-database': f'registry.example.invalid/postgresql:19.99-standard-bookworm@sha256:{"c" * 32}{"6" * 32}',
    'versions:image-immich-vchord': f'registry.example.invalid/vchord:1.9.9-19@sha256:{"d" * 32}{"6" * 32}',
    'versions:image-jellyfin': f'registry.example.invalid/jellyfin:9.47.0@sha256:{"e" * 32}{"7" * 32}',
    'versions:image-iptv': f'registry.example.invalid/iptv-api:9.49.0@sha256:{"a" * 32}{"9" * 32}',
    'versions:image-shoko': f'registry.example.invalid/shoko:v9.48.0@sha256:{"f" * 32}{"8" * 32}',
    'versions:image-qbittorrent': f'registry.example.invalid/qbittorrent-nox:9.53.0-1@sha256:{"b" * 32}{"8" * 32}',
    'versions:image-qui': f'registry.example.invalid/qui:v9.55.0@sha256:{"e" * 32}{"8" * 32}',
    'versions:image-seedwatch': f'registry.example.invalid/seedwatch:99@sha256:{"c" * 32}{"8" * 32}',
    'versions:image-actions-runner': f'registry.example.invalid/actions-runner:9.54.0@sha256:{"d" * 32}{"8" * 32}',
    'versions:manifest-gateway-api': {
        'repository': 'example/gateway-api',
        'release': 'v1.6.1',
        'asset': 'experimental-install.yaml',
        'sha256': 'e' * 64,
    },
}

from kluster.lib.versions import VersionFiles, Versions  # noqa: E402 -- parsed view of VERSIONS_CONFIG above

#: Parsed view of `VERSIONS_CONFIG` for assertions against `applied` runs.
VERSIONS = Versions(VersionFiles(VERSIONS_CONFIG))

#: The release asset's bytes, as a fetch that matched the pin returns them: a
#: definition, with the prose that the declaration leaves out.
GATEWAY_API_DEFINITIONS = """\
# the Gateway API definitions the pin names
apiVersion: apiextensions.k8s.io/v1
kind: CustomResourceDefinition
metadata: {name: gateways.gateway.networking.k8s.io}
spec:
  versions:
    - name: v1
      schema: {openAPIV3Schema: {description: What a Gateway is., type: object}}
"""


class Physical(Recorder):
    """A `physical` whose StackReference hands out `published`."""

    def __init__(self, published: dict[str, object] | None = None) -> None:
        super().__init__()
        self.published = PUBLISHED if published is None else published

    def computed(self, args: pulumi.runtime.MockResourceArgs) -> dict[str, Any]:
        if args.typ == 'pulumi:pulumi:StackReference':
            return {'outputs': self.published}
        return {}


@contextmanager
def release_assets() -> Generator[list[ManifestPin]]:
    """The program's fetches answered here, and every release-asset pin it was asked for recorded.

    The program fetches the release asset before it declares anything, so a run
    that reaches the network is one the suite does not control.
    """
    from kluster.stacks import k8s_base

    fetched: list[ManifestPin] = []

    def fetch(pin: ManifestPin) -> str:
        fetched.append(pin)
        return GATEWAY_API_DEFINITIONS

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(k8s_base, 'fetch_manifest', fetch)
        yield fetched


#: The type the provider registers a chart under.
CHART = 'kubernetes:helm.sh/v4:Chart'


class Autonaming(mock_monitor.Autonaming, Physical):
    """A `physical` whose Kubernetes objects are named the way the provider names one given none."""


class Run:
    """One run of the program: what it registered, the pins it fetched, and the refusal that stopped it, if one did."""

    def __init__(
        self,
        monitor: Recorder,
        fetched: list[ManifestPin],
        refused: UnusableAddressOutput | ValueError | None = None,
    ) -> None:
        self.monitor = monitor
        self.fetched = fetched
        self.refused = refused

    def inputs(self, typ: str, name: str) -> dict[str, Any]:
        return self.monitor.inputs_of(name, typ)

    def values(self, chart: str) -> dict[str, Any]:
        return self.inputs(CHART, chart)['values']

    def urn(self, typ: str, name: str) -> str:
        """The URN of the one registration of this type under this name.

        More than one is refused rather than resolved to whichever registered
        first: independent registrations are recorded in the order they reach the
        monitor on the SDK's executor threads, so a first-found answer is a
        different resource on a different run (`Recorder.one` refuses the same
        way).
        """
        found = [
            urn for urn, request in self.monitor.registrations.items() if (request.type, request.name) == (typ, name)
        ]
        assert len(found) == 1, f'{len(found)} registrations of {typ} answer to {name}: {found}'
        return found[0]

    def dependencies(self, typ: str, name: str) -> list[str]:
        return list(self.monitor.registrations[self.urn(typ, name)].dependencies)

    def children(self, component: str) -> list[tuple[str, str, list[str]]]:
        """Each resource registered under the one component of type `component`: its type, name and dependencies."""
        (parent,) = [urn for urn, request in self.monitor.registrations.items() if request.type == component]
        return [
            (request.type, request.name, list(request.dependencies))
            for request in self.monitor.registrations.values()
            if request.parent == parent
        ]


#: Each Secret ported from the legacy cluster as it is that a stack's program
#: reads, by stack: its ciphertext is copied into the stack's configuration
#: beside the census's values (declarative/workloads.md §5).
PORTED: dict[str, tuple[PortedSecret, ...]] = {
    conventions.STACK_NAMES.apps: (
        exim.SMTP,
        authelia.SECRETS,
        authelia.CONFIG_SECRETS,
        splitpro.AUTH,
        matrix.OIDC,
        hath.PORTED,
        emailproxy.PORTED,
        immich.REDIS,
        immich.CONFIG,
    ),
}


def sealed_values(stack: str) -> dict[str, object]:
    """A ciphertext for every key of every sealed value the census has `stack` declare, and of every Secret `PORTED` to it.

    That is what the stack's configuration holds once each is sealed in or
    copied. The census's part is built from the census, so a row added to it
    is sealed in here too.
    """
    census = [value for value in conventions.sealed.VALUES.values() if value.stack == stack]
    return {
        value.name: {key: f'AgB-sealed-{value.name}-{key}' for key in value.keys}
        for value in (*census, *PORTED.get(stack, ()))
    }


#: Every sealed value `k8s-base` declares, sealed in (`sealed_values`): what
#: the committed stack file holds.
SEALED: dict[str, object] = sealed_values(conventions.STACK_NAMES.k8s_base)


def sealed_without(*values: conventions.sealed.SealedValue) -> dict[str, object]:
    """`SEALED` with no ciphertext for any of `values`."""
    names = {value.name for value in values}
    return {name: held for name, held in SEALED.items() if name not in names}


class _Reached(Exception):
    """The program came to the component its run was to end at."""


@contextmanager
def ending_at(program: ModuleType, component: str | None) -> Generator[None]:
    """End a run of the program in `program` where it comes to declare `component`, a name its module imports.

    What a run is refused for before then is raised as it is by a whole run,
    for a fraction of its cost. The program has to come that far or be
    refused: one that ends without either fails the case. With no component,
    the run is a whole one.
    """
    if component is None:
        yield
        return

    def reached(*_: object, **_arguments: object) -> None:
        raise _Reached

    with pytest.MonkeyPatch.context() as patch, pytest.raises(_Reached):
        patch.setattr(program, component, reached)
        yield


async def declare(
    physical: Physical, *, preview: bool = False, sealed: dict[str, object] = SEALED, until: str | None = None
) -> Run:
    """The whole program against `physical`, a refusal caught and every registration settled.

    `sealed` is what the stack holds under its sealed key: what the committed
    stack file holds unless given. `until` is where the run ends instead
    (`ending_at`).
    """
    from kluster.lib.versions import set_pins
    from kluster.stacks import k8s_base

    config = {
        f'kluster:{KUBECONFIG_KEY}': KUBECONFIG,
        f'kluster:{conventions.sealed.CONFIG_KEY}': json.dumps(sealed),
        f'kluster:{conventions.CLOUDFLARE_API_TOKEN}': 'a-zones-token',
    }
    pulumi.runtime.set_all_config(config, secret_keys=[f'kluster:{KUBECONFIG_KEY}'])
    set_pins(VERSIONS_CONFIG)
    monitor = await run_under_backstop(physical, stack=conventions.STACK_NAMES.k8s_base, preview=preview)
    refused = None
    with release_assets() as fetched:
        try:
            async with declaring():
                with ending_at(k8s_base, until):
                    await k8s_base.main()
        except (UnusableAddressOutput, ValueError) as error:
            refused = error
    return Run(monitor, fetched, refused)


async def applied(*, sealed: dict[str, object] = SEALED) -> Run:
    """The whole program against a `physical` that has published every output; a refusal that stops it is raised.

    A suite's `applied` fixture is this, once per module. The fixture itself
    stays in the suite: one imported by name would be shadowed by every case
    that takes it as an argument, which the linter reports as a redefinition.
    """
    run = await declare(Autonaming(), sealed=sealed)
    if run.refused is not None:
        raise run.refused
    return run
