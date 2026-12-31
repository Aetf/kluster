"""`kubernetes-upgrade` over recorded `kubectl` and `talosctl` output: its table, its refusals, its summary and its filter.

No recording here was taken against a cluster. Each is built to the output
its command prints at the release named here, from that release's source or
its own run:

- `kubectl get nodes -o json` and `kubectl get pods -n kube-system -o json`:
  a `List` of `Node` and of `Pod` objects as the API serves them at
  Kubernetes v1.36 (`k8s.io/api/core/v1`). The static pods carry the
  `k8s-app` label and the container name Talos gives them, which is what
  `upgrade-k8s` detects the cluster's version from
  (`pkg/cluster/kubernetes/detect.go` in Talos v1.13.14), and a node's
  `osImage` is the `Talos (<release>)` Talos reports.
- `talosctl images default`: printed by `talosctl` 1.13.14,
  which reads its release's constants and no cluster.
- `talosctl get machineconfig -o json` and `talosctl get manifests -o json`:
  one indented JSON object per resource, its `node` beside the resource's
  `metadata` and `spec` (`cmd/talosctl/cmd/talos/output/json.go` in Talos
  v1.13.14). A machine configuration's `spec` is its YAML as one string
  (`MachineConfig`'s `MarshalYAML`), a manifest's the list of its objects
  (`ManifestSpec.MarshalYAML`).
- `kubectl diff --server-side`: the default diff program, `diff -u -N`, run
  over a `LIVE-` and a `MERGED-` directory holding a file per object, named
  as kubectl v1.36 names them (`pkg/cmd/diff/diff.go`); the text is GNU
  diffutils 3.12's own output over two such directories.
- The `upgrade-k8s` run the filter is held to: the lines Talos v1.13.14's
  `pkg/cluster/kubernetes` and its `go-kubernetes` v0.2.38 log, each format
  string filled with an address in a form the run can print it in.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from kluster import conventions
from kluster.scripts import kubernetes_upgrade

#: A Talos release, and the Kubernetes release it defaults to.
TALOS = 'v1.13.14'
PIN = 'v1.36.3'
EARLIER = 'v1.36.0'
LATER = 'v1.36.4'

#: `talosctl images default`, printed by `talosctl` 1.13.14.
IMAGES_DEFAULT = """\
ghcr.io/siderolabs/flannel:0.28.8
registry.k8s.io/coredns/coredns:v1.14.7
registry.k8s.io/etcd:v3.6.14
registry.k8s.io/pause:3.10.1
registry.k8s.io/kube-apiserver:v1.36.3
registry.k8s.io/kube-controller-manager:v1.36.3
registry.k8s.io/kube-scheduler:v1.36.3
registry.k8s.io/kube-proxy:v1.36.3
ghcr.io/siderolabs/kubelet:v1.36.3
registry.k8s.io/networking/kube-network-policies:v1.1.0
"""
#: The same listing for a Talos release that defaults to the next minor, and
#: for one that defaults to the minor after it.
IMAGES_DEFAULT_NEXT_MINOR = IMAGES_DEFAULT.replace('v1.36.3', 'v1.37.1')
IMAGES_DEFAULT_TWO_MINORS_ON = IMAGES_DEFAULT.replace('v1.36.3', 'v1.38.0')
#: The deferral the cases judge a trail by: the next minor, and not the one after.
DEFERRED = {'v1.37': 'it waits for a network driver tested on it'}

#: The nodes, each with its addresses as the API lists them.
ADDRESSES: Mapping[str, tuple[str, ...]] = {
    'cp-1': ('10.0.0.11', 'fd00::11'),
    'cp-2': ('10.0.0.12', 'fd00::12'),
    'cp-3': ('10.0.0.13', 'fd00::13'),
    'worker-1': ('10.0.0.21',),
}
CONTROL_PLANES = ('cp-1', 'cp-2', 'cp-3')


def node_list(
    kubelets: Mapping[str, str], *, not_ready: Sequence[str] = (), talos: Mapping[str, str] | None = None
) -> str:
    """`kubectl get nodes -o json`: the nodes, each kubelet at its release, each on `TALOS` but where `talos` names another."""
    items: list[dict[str, object]] = []
    for name, addresses in ADDRESSES.items():
        labels = {'kubernetes.io/hostname': name, 'kubernetes.io/os': 'linux'}
        if name in CONTROL_PLANES:
            labels[kubernetes_upgrade.CONTROL_PLANE_LABEL] = ''
        listed = [{'address': address, 'type': 'InternalIP'} for address in addresses]
        items.append(
            {
                'apiVersion': 'v1',
                'kind': 'Node',
                'metadata': {'name': name, 'labels': labels},
                'spec': {'podCIDR': '10.244.0.0/24'},
                'status': {
                    'addresses': [*listed, {'address': name, 'type': 'Hostname'}],
                    'conditions': [
                        {'type': 'MemoryPressure', 'status': 'False', 'reason': 'KubeletHasSufficientMemory'},
                        {
                            'type': 'Ready',
                            'status': 'False' if name in not_ready else 'True',
                            'reason': 'KubeletNotReady' if name in not_ready else 'KubeletReady',
                        },
                    ],
                    'nodeInfo': {
                        'architecture': 'amd64',
                        'containerRuntimeVersion': 'containerd://2.2.10',
                        'kernelVersion': '6.18.68-talos',
                        'kubeletVersion': kubelets[name],
                        'operatingSystem': 'linux',
                        'osImage': f'Talos ({(talos or {}).get(name, TALOS)})',
                    },
                },
            }
        )
    return json.dumps(
        {'apiVersion': 'v1', 'items': items, 'kind': 'List', 'metadata': {'resourceVersion': ''}}, indent=4
    )


def static_pods(releases: Mapping[tuple[str, str], str]) -> str:
    """`kubectl get pods -n kube-system -o json`: each control plane's three static pods at their releases, and CoreDNS."""
    items: list[dict[str, object]] = []
    for (app, node), release in releases.items():
        items.append(
            {
                'apiVersion': 'v1',
                'kind': 'Pod',
                'metadata': {
                    'name': f'{app}-{node}',
                    'namespace': 'kube-system',
                    'labels': {'k8s-app': app, 'tier': 'control-plane'},
                    'annotations': {'talos.dev/config-version': '2'},
                },
                'spec': {
                    'nodeName': node,
                    'containers': [
                        {'name': app, 'image': f'registry.k8s.io/{app}:{release}', 'command': ['/go-runner']}
                    ],
                },
                'status': {'phase': 'Running', 'hostIP': ADDRESSES[node][0]},
            }
        )
    items.append(
        {
            'apiVersion': 'v1',
            'kind': 'Pod',
            'metadata': {
                'name': 'coredns-6d4b75cb6d-x2x7k',
                'namespace': 'kube-system',
                'labels': {'k8s-app': 'kube-dns'},
            },
            'spec': {
                'nodeName': 'worker-1',
                'containers': [{'name': 'coredns', 'image': 'registry.k8s.io/coredns/coredns:v1.14.7'}],
            },
            'status': {'phase': 'Running'},
        }
    )
    return json.dumps(
        {'apiVersion': 'v1', 'items': items, 'kind': 'List', 'metadata': {'resourceVersion': ''}}, indent=4
    )


def machineconfig(node: str, active: str, persistent: str | None) -> str:
    """`talosctl get machineconfig -o json` on a node: its active document, and its persistent one where it has one."""
    printed: list[str] = []
    for identity, spec in (('v1alpha1', active), ('persistent', persistent)):
        if spec is None:
            continue
        resource = {
            'metadata': {
                'namespace': 'config',
                'type': 'MachineConfigs.config.talos.dev',
                'id': identity,
                'version': 4,
                'owner': None,
                'phase': 'running',
                'created': '2026-12-01T10:00:00Z',
                'updated': '2026-12-15T10:00:00Z',
                'annotations': {'talos.dev/yaml-spec': '1'},
            },
            'spec': spec,
            'node': node,
        }
        printed.append(json.dumps(resource, indent=4))
    return '\n'.join(printed) + '\n'


#: A node's configuration as the provider renders it, and the same with a
#: change staged for the next reboot.
APPLIED = 'version: v1alpha1\nmachine:\n  type: controlplane\n  install:\n    image: factory.talos.dev/installer/abc:v1.13.14\n'
STAGED = APPLIED.replace('v1.13.14', 'v1.13.15')
#: The same document as `APPLIED`, re-encoded with its keys in another order.
APPLIED_REORDERED = 'machine:\n  install:\n    image: factory.talos.dev/installer/abc:v1.13.14\n  type: controlplane\nversion: v1alpha1\n'

COREDNS_DEPLOYMENT: dict[str, object] = {
    'apiVersion': 'apps/v1',
    'kind': 'Deployment',
    'metadata': {'name': 'coredns', 'namespace': 'kube-system', 'labels': {'k8s-app': 'kube-dns'}},
    'spec': {
        'template': {'spec': {'containers': [{'name': 'coredns', 'image': 'registry.k8s.io/coredns/coredns:v1.14.7'}]}}
    },
}
COREDNS_ROLE: dict[str, object] = {
    'apiVersion': 'rbac.authorization.k8s.io/v1',
    'kind': 'ClusterRole',
    'metadata': {'name': 'system:coredns'},
    'rules': [{'apiGroups': ['discovery.k8s.io'], 'resources': ['endpointslices'], 'verbs': ['list', 'watch']}],
}
COREDNS_SERVICE: dict[str, object] = {
    'apiVersion': 'v1',
    'kind': 'Service',
    'metadata': {'name': 'kube-dns', 'namespace': 'kube-system'},
    'spec': {'clusterIP': '10.96.0.10', 'ports': [{'name': 'dns', 'port': 53, 'protocol': 'UDP'}]},
}
BOOTSTRAP_TOKEN: dict[str, object] = {
    'apiVersion': 'v1',
    'kind': 'Secret',
    'metadata': {'name': 'bootstrap-token-abcdef', 'namespace': 'kube-system'},
    'type': 'bootstrap.kubernetes.io/token',
    'stringData': {'token-id': 'abcdef', 'token-secret': 'not-a-real-secret-0000'},
}


def manifests(node: str) -> str:
    """`talosctl get manifests -o json` on a control plane: the token's manifest and CoreDNS's."""
    printed: list[str] = []
    for identity, objects in (
        ('00-kubelet-bootstrapping-token', [BOOTSTRAP_TOKEN]),
        ('11-core-dns', [COREDNS_ROLE, COREDNS_DEPLOYMENT, COREDNS_SERVICE]),
    ):
        resource = {
            'metadata': {
                'namespace': 'controlplane',
                'type': 'Manifests.kubernetes.talos.dev',
                'id': identity,
                'version': 2,
                'owner': 'k8s.ManifestController',
                'phase': 'running',
                'created': '2026-12-01T10:00:00Z',
                'updated': '2026-12-15T10:00:00Z',
            },
            'spec': objects,
            'node': node,
        }
        printed.append(json.dumps(resource, indent=4))
    return '\n'.join(printed) + '\n'


#: `kubectl diff --server-side` of the manifests above: the Deployment
#: configured, the ClusterRole created, the Service unchanged.
DIFF = """\
diff -u -N /tmp/LIVE-2771364133/apps.v1.Deployment.kube-system.coredns /tmp/MERGED-3164578911/apps.v1.Deployment.kube-system.coredns
--- /tmp/LIVE-2771364133/apps.v1.Deployment.kube-system.coredns\t2026-12-17 20:45:23.496821499 -0800
+++ /tmp/MERGED-3164578911/apps.v1.Deployment.kube-system.coredns\t2026-12-17 20:45:23.498673961 -0800
@@ -1,7 +1,7 @@
 apiVersion: apps/v1
 kind: Deployment
 metadata:
-  generation: 3
+  generation: 4
   labels:
     k8s-app: kube-dns
   name: coredns
@@ -10,5 +10,5 @@
   template:
     spec:
       containers:
-      - image: registry.k8s.io/coredns/coredns:v1.14.6
+      - image: registry.k8s.io/coredns/coredns:v1.14.7
         name: coredns
diff -u -N /tmp/LIVE-2771364133/rbac.authorization.k8s.io.v1.ClusterRole..system:coredns /tmp/MERGED-3164578911/rbac.authorization.k8s.io.v1.ClusterRole..system:coredns
--- /tmp/LIVE-2771364133/rbac.authorization.k8s.io.v1.ClusterRole..system:coredns\t1969-12-31 16:00:00.000000000 -0800
+++ /tmp/MERGED-3164578911/rbac.authorization.k8s.io.v1.ClusterRole..system:coredns\t2026-12-17 20:45:23.500185473 -0800
@@ -0,0 +1,12 @@
+apiVersion: rbac.authorization.k8s.io/v1
+kind: ClusterRole
+metadata:
+  name: system:coredns
+rules:
+- apiGroups:
+  - discovery.k8s.io
+  resources:
+  - endpointslices
+  verbs:
+  - list
+  - watch
"""

#: Lines an `upgrade-k8s` run prints, each with an address in one of the forms
#: the run can print it in, and what each reads as once filtered.
UPGRADE_RUN: Sequence[tuple[str, str]] = [
    (
        'discovered controlplane nodes ["10.0.0.11" "10.0.0.12" "10.0.0.13"]',
        'discovered controlplane nodes ["cp-1" "cp-2" "cp-3"]',
    ),
    ('discovered worker nodes ["10.0.0.21"]', 'discovered worker nodes ["worker-1"]'),
    (
        '> "10.0.0.11": Talos version 1.13.14 is compatible with Kubernetes version 1.36.3',
        '> "cp-1": Talos version 1.13.14 is compatible with Kubernetes version 1.36.3',
    ),
    (
        ' > "fd00::12": pre-pulling registry.k8s.io/kube-apiserver:v1.36.3',
        ' > "cp-2": pre-pulling registry.k8s.io/kube-apiserver:v1.36.3',
    ),
    (' > "fd00:0:0:0:0:0:0:13": starting update', ' > "cp-3": starting update'),
    (' > "FD00::0011": machine configuration patched', ' > "cp-1": machine configuration patched'),
    (
        ' > "::ffff:10.0.0.12": waiting for kube-apiserver pod update',
        ' > "cp-2": waiting for kube-apiserver pod update',
    ),
    (
        'kubernetes endpoint watch error: Get "https://[fd00::13]:6443/api/v1/namespaces/kube-system/pods": '
        'dial tcp [fd00::13]:6443: connect: connection refused',
        'kubernetes endpoint watch error: Get "https://[cp-3]:6443/api/v1/namespaces/kube-system/pods": '
        'dial tcp [cp-3]:6443: connect: connection refused',
    ),
    (
        'error updating node "10.0.0.21": rpc error: code = Unavailable desc = connection error: '
        'desc = "transport: Error while dialing: dial tcp 10.0.0.21:50000: i/o timeout"',
        'error updating node "worker-1": rpc error: code = Unavailable desc = connection error: '
        'desc = "transport: Error while dialing: dial tcp worker-1:50000: i/o timeout"',
    ),
    (
        'proxying through 203.0.113.7:50000 and 2001:db8::7 for 10.0.0.0/24',
        'proxying through <address>:50000 and <address> for <address>/24',
    ),
    (
        ' > "10.0.0.11": kube-apiserver: waiting, config version mismatch: got "1", expected "2" at 20:45:23.4968',
        ' > "cp-1": kube-apiserver: waiting, config version mismatch: got "1", expected "2" at 20:45:23.4968',
    ),
    (
        ' > update kubelet: 1.36.0 -> 1.36.3 (registry.k8s.io/kube-apiserver:v1.36.3@sha256:0a1b2c3d)',
        ' > update kubelet: 1.36.0 -> 1.36.3 (registry.k8s.io/kube-apiserver:v1.36.3@sha256:0a1b2c3d)',
    ),
    # `error pre-pulling %s on %s: %w` and `error fetching kubelet spec on
    # node %s: %w` (`prePullImages` in `talos_managed.go`): a colon follows
    # the node.
    (
        'error pre-pulling registry.k8s.io/kube-apiserver:v1.36.3 on fd00::12: rpc error: code = Unavailable',
        'error pre-pulling registry.k8s.io/kube-apiserver:v1.36.3 on cp-2: rpc error: code = Unavailable',
    ),
    (
        'error fetching kubelet spec on node fd00::11: context deadline exceeded',
        'error fetching kubelet spec on node cp-1: context deadline exceeded',
    ),
    ('error fetching kubelet spec on node 2001:db8::7: EOF', 'error fetching kubelet spec on node <address>: EOF'),
    # An IPv4-mapped address before a colon, as the same format strings print it.
    ('error fetching kubelet spec on node ::ffff:10.0.0.12: EOF', 'error fetching kubelet spec on node cp-2: EOF'),
    # A colon before the address, after a word character and after any other.
    ('node:fd00::13 unreachable', 'node:cp-3 unreachable'),
    ('peers=:fd00::12 lost', 'peers=:cp-2 lost'),
]

#: Each control plane's CPU weights as `talosctl read` prints them.
WEIGHTS_READ = {group: f'{weight}\n' for group, weight in kubernetes_upgrade.CPU_WEIGHTS.items()}


@dataclass
class Recorded:
    """Both CLIs as the command calls them, each call answered with its recording and kept."""

    kubelets: dict[str, str]
    pods: dict[tuple[str, str], str]
    answers: bool = True
    not_ready: Sequence[str] = ()
    configurations: dict[str, str | None] = field(default_factory=dict[str, 'str | None'])
    unreadable: Sequence[str] = ()
    talos: dict[str, str] = field(default_factory=dict[str, str])
    images: str = IMAGES_DEFAULT
    upgrade: tuple[int, Sequence[str]] = (0, ())
    calls: list[list[str]] = field(default_factory=list[list[str]])
    stdins: list[str] = field(default_factory=list[str])
    streamed: list[list[str]] = field(default_factory=list[list[str]])

    def run(self, argv: Sequence[str], stdin: str | None) -> kubernetes_upgrade.Done:
        self.calls.append(list(argv))
        if stdin is not None:
            self.stdins.append(stdin)
        tool = argv[0]
        if tool == 'talosctl' and 'images' in argv:
            return kubernetes_upgrade.Done(0, self.images, '')
        if tool == 'kubectl':
            if not self.answers:
                return kubernetes_upgrade.Done(
                    1, '', 'Unable to connect to the server: dial tcp 10.0.0.11:6443: i/o timeout'
                )
            if 'nodes' in argv:
                return kubernetes_upgrade.Done(
                    0, node_list(self.kubelets, not_ready=self.not_ready, talos=self.talos), ''
                )
            if 'pods' in argv:
                return kubernetes_upgrade.Done(0, static_pods(self.pods), '')
            if 'diff' in argv:
                return kubernetes_upgrade.Done(1, DIFF, '')
        if tool == 'talosctl':
            node = argv[argv.index('-n') + 1]
            name = next(name for name, addresses in ADDRESSES.items() if node in addresses)
            if 'machineconfig' in argv:
                if name in self.unreadable:
                    return kubernetes_upgrade.Done(1, '', 'rpc error: code = Unavailable desc = connection refused')
                return kubernetes_upgrade.Done(
                    0, machineconfig(node, APPLIED, self.configurations.get(name, APPLIED)), ''
                )
            if 'manifests' in argv:
                return kubernetes_upgrade.Done(0, manifests(node), '')
            if 'read' in argv:
                return kubernetes_upgrade.Done(
                    0, WEIGHTS_READ[argv[-1].removeprefix('/sys/fs/cgroup/').removesuffix('/cpu.weight')], ''
                )
        raise AssertionError(f'no recording answers {argv}')

    def stream(self, argv: Sequence[str], line: Callable[[str], None]) -> int:
        self.streamed.append(list(argv))
        status, lines = self.upgrade
        for text in lines:
            line(text)
        if status == 0:
            # The upgrade moved every component to the pin.
            self.kubelets = dict.fromkeys(self.kubelets, PIN)
            self.pods = dict.fromkeys(self.pods, PIN)
        return status


def cluster(
    default: str = PIN,
    *,
    moved: Mapping[str, str] | None = None,
    answers: bool = True,
    not_ready: Sequence[str] = (),
    configurations: Mapping[str, str | None] | None = None,
    unreadable: Sequence[str] = (),
    talos: Mapping[str, str] | None = None,
    upgrade: tuple[int, Sequence[str]] = (0, ()),
) -> Recorded:
    """A recorded cluster, every component at `default` but those `moved` names as `<app>@<node>`."""
    moved = moved or {}
    kubelets = {node: moved.get(f'kubelet@{node}', default) for node in ADDRESSES}
    pods = {
        (app, node): moved.get(f'{app}@{node}', default)
        for app in kubernetes_upgrade.CONTROL_PLANE
        for node in CONTROL_PLANES
    }
    return Recorded(
        kubelets,
        pods,
        answers=answers,
        not_ready=not_ready,
        configurations=dict(configurations or {}),
        unreadable=unreadable,
        talos=dict(talos or {}),
        upgrade=upgrade,
    )


def world(tmp_path: Path, recorded: Recorded, *, applied: str | None = PIN) -> kubernetes_upgrade.World:
    """The command's world: `recorded` for both CLIs, `physical`'s outputs, and a project pinning `PIN` on `TALOS`.

    `applied` is the release `physical` last applied, `None` for a state that holds none.
    """
    project = tmp_path / 'project'
    versions_dir = project / 'versions'
    versions_dir.mkdir(parents=True, exist_ok=True)
    _ = (project / 'Pulumi.yaml').write_text('name: kluster\n')
    _ = (versions_dir / 'physical.yaml').write_text(f'versions:talos: {TALOS}\nversions:kubernetes: {PIN}\n')
    names = conventions.PHYSICAL_OUTPUTS
    outputs: dict[str, object] = {
        names.kubeconfig: 'apiVersion: v1\nkind: Config\n',
        names.talosconfig: 'context: kluster\n',
    }
    if applied is not None:
        outputs[names.kubernetes_version] = applied
    return kubernetes_upgrade.World(
        run=recorded.run, stream=recorded.stream, outputs=lambda: outputs, project=lambda: project
    )


def written(path: Path) -> dict[str, str]:
    """The step outputs a command wrote to `GITHUB_OUTPUT`, multi-line ones under their delimiters."""
    found: dict[str, str] = {}
    lines = path.read_text().splitlines() if path.exists() else []
    index = 0
    while index < len(lines):
        line = lines[index]
        if '<<' in line and '=' not in line.split('<<', 1)[0]:
            name, delimiter = line.split('<<', 1)
            end = lines.index(delimiter, index + 1)
            found[name] = '\n'.join(lines[index + 1 : end])
            index = end + 1
        else:
            name, _, value = line.partition('=')
            found[name] = value
            index += 1
    return found


def environ(tmp_path: Path) -> dict[str, str]:
    runner = tmp_path / 'runner'
    runner.mkdir(parents=True, exist_ok=True)
    return {'GITHUB_OUTPUT': str(tmp_path / 'outputs'), 'RUNNER_TEMP': str(runner)}


def run_command(
    tmp_path: Path, recorded: Recorded, *argv: str, applied: str | None = PIN
) -> tuple[int, dict[str, str]]:
    env = environ(tmp_path)
    status = kubernetes_upgrade.main(list(argv), env, world(tmp_path, recorded, applied=applied))
    return status, written(Path(env['GITHUB_OUTPUT']))


# operations.md §2.9's table: each row's finding, the chain's verdict on each preview,
# whether the plan raises the issue, the drift check, and up-physical's step.
# `ahead` has no verdict: the plan fails.
ROWS = [
    pytest.param(
        cluster(PIN),
        PIN,
        IMAGES_DEFAULT,
        kubernetes_upgrade.Finding.AT_THE_PIN,
        None,
        False,
        True,
        'nothing',
        id='at the pin',
    ),
    pytest.param(
        cluster(PIN, moved={'kube-scheduler@cp-2': EARLIER, 'kubelet@worker-1': EARLIER}),
        PIN,
        IMAGES_DEFAULT,
        kubernetes_upgrade.Finding.BEHIND,
        'step',
        True,
        False,
        'upgrade',
        id='behind',
    ),
    pytest.param(
        cluster(PIN, moved={'kubelet@cp-1': LATER}),
        PIN,
        IMAGES_DEFAULT,
        kubernetes_upgrade.Finding.AHEAD,
        'fails',
        False,
        False,
        'refuse',
        id='ahead',
    ),
    pytest.param(
        cluster(PIN, answers=False),
        PIN,
        IMAGES_DEFAULT,
        kubernetes_upgrade.Finding.UNREAD,
        None,
        False,
        False,
        'nothing',
        id='unread, the pin unmoved',
    ),
    pytest.param(
        cluster(PIN, answers=False),
        EARLIER,
        IMAGES_DEFAULT,
        kubernetes_upgrade.Finding.UNREAD,
        'step',
        True,
        False,
        'refuse',
        id='unread, the pin moved',
    ),
    pytest.param(
        cluster(PIN),
        PIN,
        IMAGES_DEFAULT_TWO_MINORS_ON,
        kubernetes_upgrade.Finding.TRAILS,
        None,
        False,
        False,
        'nothing',
        id='the pin trails the fleet by a minor nothing defers',
    ),
    pytest.param(
        cluster(PIN, moved={'kubelet@cp-1': LATER, 'kube-scheduler@cp-2': EARLIER}),
        PIN,
        IMAGES_DEFAULT,
        kubernetes_upgrade.Finding.AHEAD,
        'fails',
        False,
        False,
        'refuse',
        id='one component ahead and one behind',
    ),
    pytest.param(
        cluster(PIN, talos={'worker-1': 'v1.13.8'}),
        PIN,
        IMAGES_DEFAULT_TWO_MINORS_ON,
        kubernetes_upgrade.Finding.AT_THE_PIN,
        None,
        False,
        True,
        'nothing',
        id='the default on a minor nothing defers, a node on an earlier Talos',
    ),
    pytest.param(
        cluster(PIN),
        PIN,
        IMAGES_DEFAULT_NEXT_MINOR,
        kubernetes_upgrade.Finding.AT_THE_PIN,
        None,
        False,
        True,
        'nothing',
        id='the pin trails the fleet by a deferred minor alone',
    ),
]


@pytest.mark.parametrize('preview', kubernetes_upgrade.PREVIEW_VERDICTS)
@pytest.mark.parametrize(('recorded', 'applied', 'images', 'expected', 'verdict', 'issue', 'drift', 'action'), ROWS)
def test_each_row_of_the_table_gives_its_verdict(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    recorded: Recorded,
    applied: str,
    images: str,
    expected: kubernetes_upgrade.Finding,
    verdict: str | None,
    issue: bool,
    drift: bool,
    action: str,
    preview: str,
) -> None:
    """The reading is judged by operations.md §2.9's table, and each consumer acts on its row.

    The plan's verdict is the preview's where the reading leaves it (`None`
    here), `step` where it calls for the reviewer, and no verdict at all,
    with the job failed, for `ahead`.
    """
    monkeypatch.setattr(kubernetes_upgrade, 'DEFERRED', DEFERRED)
    recorded.images = images
    w = world(tmp_path, recorded, applied=applied)
    outputs = w.outputs()
    pins = kubernetes_upgrade.read_pins(w, outputs)
    cl = kubernetes_upgrade.Cluster(
        recorded.run, recorded.stream, tmp_path, tmp_path, kubernetes_upgrade.AddressFilter()
    )

    found = kubernetes_upgrade.finding(kubernetes_upgrade.read_live(cl), pins)

    assert found is expected
    status, plan = run_command(tmp_path / 'plan', recorded, 'plan', '--preview', preview, applied=applied)
    if verdict == 'fails':
        assert (status, 'verdict' in plan) == (1, False)
    else:
        assert status == 0
        assert plan['finding'] == expected.value
        assert plan['verdict'] == (preview if verdict is None else verdict)
        assert plan['issue'] == str(issue).lower()
    assert kubernetes_upgrade.drift_passes(found) is drift
    assert kubernetes_upgrade.apply_action(found, pins).value == action


def test_unread_with_the_pin_unmoved_lets_the_up_run(tmp_path: Path) -> None:
    """A cluster that does not answer cannot be moved by an `Up` whose pin did not move, so the step passes.

    `physical` is the layer a down cluster may need applied.
    """
    recorded = cluster(PIN, answers=False)

    status, outputs = run_command(tmp_path, recorded, 'apply')

    assert status == 0
    assert outputs == {}
    assert recorded.streamed == []


def test_unread_with_the_pin_moved_refuses_the_up(tmp_path: Path) -> None:
    """The `Up` would move Kubernetes on a cluster nothing read, so the step fails before it, and reports why."""
    recorded = cluster(PIN, answers=False)

    status, outputs = run_command(tmp_path, recorded, 'apply', applied=EARLIER)

    assert status == 1
    assert outputs['report'].startswith('Refused.')
    assert 'did not answer' in outputs['report']
    assert recorded.streamed == []


def test_unread_with_no_release_applied_in_state_refuses_the_up(tmp_path: Path) -> None:
    """A state that records no applied release cannot show the pin unmoved, so a silent cluster refuses the `Up`."""
    recorded = cluster(PIN, answers=False)

    status, outputs = run_command(tmp_path, recorded, 'apply', applied=None)

    assert status == 1
    assert outputs['report'].startswith('Refused.')
    assert 'records no release applied' in outputs['report']
    assert recorded.streamed == []


@pytest.mark.parametrize(
    ('recorded', 'applied', 'named'),
    [
        pytest.param(cluster(PIN), PIN, 'nothing defers v1.38.', id='the pin trails the fleet'),
        pytest.param(cluster(PIN, answers=False), PIN, f'not read against the pin {PIN}', id='unread'),
    ],
)
def test_a_drift_check_that_fails_names_its_finding_and_what_follows(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    recorded: Recorded,
    applied: str,
    named: str,
) -> None:
    """The drift alert's run says which row it read and, for a pin that trails, the minors nothing defers."""
    monkeypatch.setattr(kubernetes_upgrade, 'DEFERRED', DEFERRED)
    recorded.images = IMAGES_DEFAULT_TWO_MINORS_ON

    status, _ = run_command(tmp_path, recorded, 'drift', applied=applied)

    printed = capsys.readouterr().out
    (error,) = [line for line in printed.splitlines() if line.startswith('::error::')]
    assert status == 1
    assert named in error
    assert '' not in printed.splitlines()


def test_a_drift_check_that_passes_a_deferred_minor_says_what_it_waits_for(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(kubernetes_upgrade, 'DEFERRED', DEFERRED)
    recorded = cluster(PIN)
    recorded.images = IMAGES_DEFAULT_NEXT_MINOR

    status, _ = run_command(tmp_path, recorded, 'drift')

    assert status == 0
    assert DEFERRED['v1.37'] in capsys.readouterr().out


@pytest.mark.parametrize(
    ('recorded', 'refusal'),
    [
        pytest.param(
            cluster(EARLIER, configurations={'cp-2': STAGED}), 'cp-2 holds a staged configuration', id='staged'
        ),
        pytest.param(cluster(EARLIER, not_ready=('worker-1',)), 'worker-1 is not Ready', id='not Ready'),
        pytest.param(
            cluster(EARLIER, unreadable=('cp-3',)), 'cp-3: its configuration could not be read', id='not read'
        ),
        pytest.param(
            cluster(EARLIER, configurations={'cp-1': 'machine:\n  token: [unclosed-secret-value\n'}),
            'cp-1: its configuration could not be read',
            id='not parsed',
        ),
        pytest.param(
            cluster(EARLIER, configurations={'cp-2': 'machine:\n  notBefore: 2026-02-30\n'}),
            'cp-2: its configuration could not be read',
            id='a scalar the parser cannot build',
        ),
    ],
)
def test_a_staged_configuration_a_node_not_ready_or_a_configuration_not_read_refuses_the_upgrade(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], recorded: Recorded, refusal: str
) -> None:
    """`upgrade-k8s` discards a staged configuration and waits on CoreDNS across every node, so each refuses it.

    A configuration that could not be read, or does not parse, might hold a
    staged one, and refuses the same way; nothing of it reaches the log.
    Nothing runs: the report names the node, and the step fails before the
    `Up`.
    """
    status, outputs = run_command(tmp_path, recorded, 'apply', applied=EARLIER)

    assert status == 1
    assert recorded.streamed == []
    assert refusal in outputs['report']
    assert 'unclosed-secret-value' not in capsys.readouterr().out + outputs['report']


@pytest.mark.parametrize(
    'persistent',
    [
        pytest.param(None, id='no persistent document'),
        pytest.param(APPLIED_REORDERED, id='the same document re-encoded'),
    ],
)
def test_a_node_that_holds_nothing_staged_is_upgraded(tmp_path: Path, persistent: str | None) -> None:
    """A node rebooted since its last apply has no `persistent` document, and one re-encoded holds the same configuration.

    Neither holds anything staged, so the upgrade runs through one control
    plane, without Talos's comments, and reports every component at the pin
    and each control plane's CPU weights.
    """
    recorded = cluster(EARLIER, configurations=dict.fromkeys(ADDRESSES, persistent))

    status, outputs = run_command(tmp_path, recorded, 'apply', applied=EARLIER)

    assert status == 0
    (argv,) = recorded.streamed
    assert argv[argv.index('-n') + 1] == ADDRESSES['cp-1'][0]
    assert {f'--to={kubernetes_upgrade.Release.parse(PIN).bare}', '--with-docs=false', '--with-examples=false'} <= set(
        argv
    )
    assert f'Every component runs {PIN}.' in outputs['report']
    assert outputs['report'].count('(as derived)') == len(CONTROL_PLANES)


def test_an_upgrade_that_fails_reports_its_last_lines_filtered(tmp_path: Path) -> None:
    """A failed `upgrade-k8s` fails the step before the `Up`, and its report carries where it stopped, by node name."""
    recorded = cluster(EARLIER, upgrade=(1, [line for line, _ in UPGRADE_RUN]))

    status, outputs = run_command(tmp_path, recorded, 'apply', applied=EARLIER)

    assert status == 1
    assert 'failed with exit 1' in outputs['report']
    assert UPGRADE_RUN[-1][1] in outputs['report']
    assert '10.0.0.' not in outputs['report']


def test_the_summary_is_built_from_the_recorded_manifests_and_server_side_diff(tmp_path: Path) -> None:
    """Behind, the plan's issue text names each component's move by node and each bootstrap object the diff changes.

    The objects reach `kubectl diff --server-side` as Talos's field manager,
    Secrets left out; the diff's temporary paths are replaced by each
    object's kind and name, and its hunks are kept.
    """
    recorded = cluster(PIN, moved={'kube-apiserver@cp-1': EARLIER, 'kubelet@cp-1': EARLIER})

    status, outputs = run_command(tmp_path, recorded, 'plan', '--preview', 'state-only', applied=EARLIER)

    assert status == 0
    text = outputs['summary']
    assert f'- kube-apiserver: {EARLIER} → {PIN} on cp-1' in text
    assert f'- kubelet: {EARLIER} → {PIN} on cp-1' in text
    assert '- Deployment kube-system/coredns' in text
    assert '- ClusterRole system:coredns' in text
    assert '+      - image: registry.k8s.io/coredns/coredns:v1.14.7' in text
    assert 'Service kube-system/kube-dns' not in text
    assert '/tmp/LIVE-' not in text
    (diff,) = [argv for argv in recorded.calls if 'diff' in argv]
    assert {'--server-side', f'--field-manager={kubernetes_upgrade.TALOS_FIELD_MANAGER}'} <= set(diff)
    (request,) = recorded.stdins
    kinds = [item['kind'] for item in json.loads(request)['items']]
    assert sorted(kinds) == ['ClusterRole', 'Deployment', 'Service']


def test_the_address_filter_replaces_every_form_of_address_in_a_recorded_run() -> None:
    """A node's address, however it is spelled, reads as the node's name, and any other address as `<address>`.

    Quoted, bracketed, with a port or a prefix length, IPv6 compressed,
    expanded or upper-cased, IPv4 mapped into IPv6: each is the node's. A
    version, a time of day and a digest are no address and stay.
    """
    filtered = kubernetes_upgrade.AddressFilter()
    filtered.learn(kubernetes_upgrade.parse_nodes(node_list(dict.fromkeys(ADDRESSES, PIN))))

    assert [filtered(line) for line, _ in UPGRADE_RUN] == [expected for _, expected in UPGRADE_RUN]
