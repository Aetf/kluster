"""`kubernetes-upgrade plan|apply|drift`: the Kubernetes release the cluster runs, read against its pin (operations.md §2.9).

    mise x -- uv run kubernetes-upgrade plan --preview step
    mise x -- uv run kubernetes-upgrade apply
    mise x -- uv run kubernetes-upgrade drift

**The reading.** The live release is the image tag of `kube-apiserver`,
`kube-controller-manager` and `kube-scheduler` on each control plane, read off
the static pods in `kube-system` by their `k8s-app` label, which is how
`talosctl upgrade-k8s` detects the cluster's version
(`pkg/cluster/kubernetes/detect.go` in Talos v1.13.9), and each node's kubelet
version, which is what it waits on for each node (`checkNodeKubeletVersion`,
`pkg/cluster/kubernetes/kubelet.go`). Beside it
are the pin, `versions:kubernetes`; the release `physical`'s configurations
name as last applied, its `kubernetes_version` output; the Talos release each
node runs, from its `osImage`; and the Kubernetes release the pinned Talos
release defaults to, which `talosctl images default` names. A `kubectl` that
does not answer is the reading `unread`. `Finding` is the table the reading is
judged by, and each command acts on it as its function says (`chain_verdict`,
`issue_raised`, `drift_passes`, `apply_action`).

**Every line it prints, and every text it writes for an issue, has each
address replaced** (`AddressFilter`): a node's address, in any of the forms an
address takes, by the node's name, and any other address by `<address>`. The
repository's logs are public.

**The credentials** are `physical`'s talosconfig and kubeconfig, read out of
its state with `pulumi stack output --show-secrets` under the passphrase the
environment carries, and written mode 0600 into a directory of their own under
`RUNNER_TEMP` (the system's temporary directory where that is unset), which is
removed when the command ends. Neither is printed.

**What each command writes** for the workflow goes to the file
`GITHUB_OUTPUT` names, as a step output; with none set it is printed.

- `plan` writes `finding`, `verdict` (the preview's verdict `--preview` hands
  it, combined with the finding), `issue` (`true` where the finding raises the
  `kubernetes` issue) and `summary`, the issue's text. A finding the chain
  refuses fails the command with no `verdict`. `plan` changes nothing: the
  summary's change to the bootstrap objects is `kubectl diff --server-side`,
  a dry run on the server, and no `upgrade-k8s` runs.
- `apply` runs `upgrade-k8s` where the finding calls for it, after its
  refusals, and writes `report`, the outcome for the issue, whenever it found
  anything but nothing to do.
- `drift` exits 0 at the pin and 1 on every other finding, naming it. A pin
  that trails the fleet by minors `DEFERRED` names is at the pin, and each
  command says what each of them waits for.

Exit status: 0 done; 1 a finding the command refuses, a refusal, or an
`upgrade-k8s` that failed; 2 a usage error.
"""

from __future__ import annotations

import argparse
import contextlib
import ipaddress
import json
import os
import re
import secrets
import shutil
import subprocess as sp
import sys
import tempfile
from collections.abc import Callable, Generator, Iterator, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import NamedTuple, cast

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from kluster import conventions
from kluster.lib import Refused, pulumi_cli, versions

#: The three control-plane components, by the `k8s-app` label of their static
#: pods and the name of their container, as `upgrade-k8s` detects them.
CONTROL_PLANE = ('kube-apiserver', 'kube-controller-manager', 'kube-scheduler')
#: The component name the kubelet's reading is kept under.
KUBELET = 'kubelet'
#: The label that marks a control plane.
CONTROL_PLANE_LABEL = 'node-role.kubernetes.io/control-plane'
#: The field manager Talos applies its bootstrap manifests as
#: (`constants.KubernetesFieldManagerName` in Talos v1.13.9), which the
#: server-side diff takes, so the diff is the change Talos's own apply makes.
TALOS_FIELD_MANAGER = 'talos'

#: How long one read of either API may take: a stop-loss, not a budget.
READ_TIMEOUT = 60
#: How long `upgrade-k8s` may run before it is stopped, below the step's bound
#: (`deploy.yml`, `up-physical`), so the report says where it stopped.
UPGRADE_TIMEOUT = 55 * 60
#: How many of a failed command's last lines the report carries.
LAST_LINES = 20
#: How much of a text an issue takes: the issue body's limit is 65536
#: characters, and the producer adds its own lines around this text.
ISSUE_TEXT_LIMIT = 60000

#: Each control plane's CPU weight per control group, as the formulas give
#: them with 1000m reserved on a two-core node (cluster/nodes.md §1.1,
#: operations.md §2.1). A reading that differs means a formula moved.
CPU_WEIGHTS: Mapping[str, int] = {
    'init': 79,
    'system': 59,
    'podruntime': 79,
    'podruntime/etcd': 79,
    'podruntime/kubelet': 39,
    'podruntime/runtime': 39,
    'kubepods': 39,
}

#: The Kubernetes minors the pin does not move onto yet, each with what it
#: waits for, as the commands print it (operations.md §2.9). The minors a Cilium
#: line is tested on are its compatibility page's
#: (https://docs.cilium.io/en/v1.20/network/kubernetes/compatibility/). An entry
#: goes in the pull request that moves the pin onto its minor, which
#: `tests/test_kubernetes_pin.py` holds red until it has.
DEFERRED: Mapping[str, str] = {
    'v1.37': 'it waits for Cilium 1.21, the first line tested on it',
    'v1.38': 'it waits for v1.37, and for a Cilium line tested on it',
}

#: What a Talos node reports as its `osImage`.
TALOS_IMAGE = re.compile(r'^Talos \((v\d+\.\d+\.\d+)\)$')
#: A Kubernetes release as an image tag or a kubelet version spells it.
RELEASE = re.compile(r'^v?(\d+)\.(\d+)\.(\d+)$')


class Release(NamedTuple):
    """A Kubernetes release, ordered as releases are."""

    major: int
    minor: int
    patch: int

    @classmethod
    def parse(cls, text: str) -> Release:
        """`v1.36.0` or `1.36.0`, an image's digest after `@` left off; refused for any other form."""
        found = RELEASE.match(text.split('@', 1)[0].strip())
        if found is None:
            raise Refused(f'{text!r} is no Kubernetes release of the form v<major>.<minor>.<patch>')
        return cls(int(found.group(1)), int(found.group(2)), int(found.group(3)))

    def __str__(self) -> str:
        return f'v{self.major}.{self.minor}.{self.patch}'

    @property
    def bare(self) -> str:
        """The release without its `v`, as `upgrade-k8s --to` takes it."""
        return str(self)[1:]


class Finding(StrEnum):
    """What the reading finds (operations.md §2.9 is the table)."""

    #: Every component runs the pin.
    AT_THE_PIN = 'at-the-pin'
    #: Every component runs the pin or an earlier release, and one runs an earlier one.
    BEHIND = 'behind'
    #: A component runs a release after the pin.
    AHEAD = 'ahead'
    #: The API server does not answer.
    UNREAD = 'unread'
    #: Every node runs `versions:talos`, every component the pin, and a minor
    #: after the pin's, up to that release's default, is not deferred.
    TRAILS = 'trails'


class Done(NamedTuple):
    """A command that ran to its end: its exit status and what it printed."""

    returncode: int
    stdout: str
    stderr: str


#: Runs a command with an optional standard input, to its end or its bound.
Run = Callable[[Sequence[str], str | None], Done]
#: Runs a command under a bound, handing each line it prints, both streams
#: merged, to the callback as it comes; returns its exit status.
Stream = Callable[[Sequence[str], Callable[[str], None]], int]


def run(argv: Sequence[str], stdin: str | None) -> Done:
    """`argv` to its end, or stopped at `READ_TIMEOUT` and answered as `timeout` would, 124."""
    try:
        done = sp.run(list(argv), input=stdin, capture_output=True, text=True, timeout=READ_TIMEOUT, check=False)
    except sp.TimeoutExpired:
        return Done(124, '', f'`{argv[0]}` did not finish within {READ_TIMEOUT}s and was stopped')
    return Done(done.returncode, done.stdout, done.stderr)


def stream(argv: Sequence[str], line: Callable[[str], None]) -> int:
    """`argv` under coreutils' `timeout` at `UPGRADE_TIMEOUT`, each line handed on as it is printed."""
    bounded = ['timeout', '--kill-after=30', str(UPGRADE_TIMEOUT), *argv]
    with sp.Popen(bounded, stdout=sp.PIPE, stderr=sp.STDOUT, text=True, bufsize=1) as process:
        assert process.stdout is not None
        for text in process.stdout:
            line(text.rstrip('\n'))
        return process.wait()


@dataclass(frozen=True)
class Node:
    """A node as the API server lists it."""

    name: str
    control_plane: bool
    kubelet: Release
    talos: str | None
    ready: bool
    addresses: tuple[str, ...]
    internal: str


@dataclass(frozen=True)
class Component:
    """One component on one node, and the release it runs."""

    name: str
    node: str
    release: Release


@dataclass(frozen=True)
class Live:
    """What the API server answered: the nodes, and every component's release."""

    nodes: tuple[Node, ...]
    components: tuple[Component, ...]

    def control_planes(self) -> list[Node]:
        return sorted((node for node in self.nodes if node.control_plane), key=lambda node: node.name)


@dataclass(frozen=True)
class Pins:
    """The pin and what it is judged beside."""

    kubernetes: Release
    applied: Release | None
    talos: str
    talos_default: Release

    @property
    def moved(self) -> bool:
        """Whether the pin differs from what `physical`'s configurations name as last applied."""
        return self.applied != self.kubernetes

    @property
    def trail(self) -> list[str]:
        """Each minor after the pin's, up to the Talos default's, as `v<major>.<minor>`."""
        return [
            f'v{self.talos_default.major}.{minor}'
            for minor in range(self.kubernetes.minor + 1, self.talos_default.minor + 1)
        ]

    @property
    def undeferred(self) -> list[str]:
        """The minors of the trail that `DEFERRED` does not name."""
        return [minor for minor in self.trail if minor not in DEFERRED]


def _items(text: str, what: str) -> list[dict[str, object]]:
    try:
        document = json.loads(text)
    except json.JSONDecodeError as error:
        raise Refused(f'{what} printed no JSON: {error}') from error
    if not isinstance(document, dict) or not isinstance(cast('dict[str, object]', document).get('items'), list):
        raise Refused(f'{what} printed no list of items')
    return cast('list[dict[str, object]]', cast('dict[str, object]', document)['items'])


def _at(value: object, *path: str) -> object:
    for key in path:
        if not isinstance(value, dict):
            return None
        value = cast('dict[str, object]', value).get(key)
    return value


def parse_nodes(text: str) -> tuple[Node, ...]:
    """The nodes of a `kubectl get nodes -o json`: role, kubelet, Talos release, readiness and addresses."""
    nodes: list[Node] = []
    for item in _items(text, '`kubectl get nodes`'):
        name = str(_at(item, 'metadata', 'name'))
        labels = cast('dict[str, object]', _at(item, 'metadata', 'labels') or {})
        conditions = cast('list[dict[str, object]]', _at(item, 'status', 'conditions') or [])
        ready = any(c.get('type') == 'Ready' and c.get('status') == 'True' for c in conditions)
        listed = cast('list[dict[str, object]]', _at(item, 'status', 'addresses') or [])
        addresses = tuple(str(a.get('address')) for a in listed if a.get('type') in {'InternalIP', 'ExternalIP'})
        internal = next((str(a.get('address')) for a in listed if a.get('type') == 'InternalIP'), '')
        image = TALOS_IMAGE.match(str(_at(item, 'status', 'nodeInfo', 'osImage') or ''))
        nodes.append(
            Node(
                name=name,
                control_plane=CONTROL_PLANE_LABEL in labels,
                kubelet=Release.parse(str(_at(item, 'status', 'nodeInfo', 'kubeletVersion'))),
                talos=image.group(1) if image else None,
                ready=ready,
                addresses=addresses,
                internal=internal,
            )
        )
    if not nodes:
        raise Refused('the API server listed no node')
    return tuple(nodes)


def parse_static_pods(text: str) -> tuple[Component, ...]:
    """Each control-plane component's release, off a `kubectl get pods -n kube-system -o json`."""
    found: list[Component] = []
    for item in _items(text, '`kubectl get pods`'):
        app = _at(item, 'metadata', 'labels', 'k8s-app')
        if app not in CONTROL_PLANE:
            continue
        containers = cast('list[dict[str, object]]', _at(item, 'spec', 'containers') or [])
        for container in containers:
            if container.get('name') != app:
                continue
            _, colon, tag = str(container.get('image', '')).split('@', 1)[0].rpartition(':')
            if colon:
                found.append(Component(str(app), str(_at(item, 'spec', 'nodeName')), Release.parse(tag)))
    return tuple(found)


def read_live(cluster: Cluster) -> Live | None:
    """The live reading, or `None` where the API server does not answer."""
    nodes = cluster.kubectl('get', 'nodes', '-o', 'json')
    if nodes.returncode != 0:
        print(cluster.filter(f'::warning::the API server did not answer: {_last_line(nodes)}'), flush=True)
        return None
    pods = cluster.kubectl('get', 'pods', '-n', 'kube-system', '-o', 'json')
    if pods.returncode != 0:
        print(cluster.filter(f'::warning::the API server did not list kube-system: {_last_line(pods)}'), flush=True)
        return None
    listed = parse_nodes(nodes.stdout)
    cluster.filter.learn(listed)
    kubelets = tuple(Component(KUBELET, node.name, node.kubelet) for node in listed)
    static = parse_static_pods(pods.stdout)
    if not static:
        raise Refused('the API server answered, and no static pod of the control plane is in kube-system')
    return Live(listed, static + kubelets)


def finding(live: Live | None, pins: Pins) -> Finding:
    """The row of operations.md §2.9's table the reading is."""
    if live is None:
        return Finding.UNREAD
    releases = {component.release for component in live.components}
    if any(release > pins.kubernetes for release in releases):
        return Finding.AHEAD
    if any(release < pins.kubernetes for release in releases):
        return Finding.BEHIND
    on_the_fleets = all(node.talos == pins.talos for node in live.nodes)
    return Finding.TRAILS if on_the_fleets and pins.undeferred else Finding.AT_THE_PIN


#: The verdicts of the chain's plan (framework/ci.md §3).
PREVIEW_VERDICTS = ('nothing', 'step', 'state-only')


def described(found: Finding, pins: Pins) -> str:
    """The finding in whole sentences for an operator, naming the pin and each minor it trails by."""
    pin = pins.kubernetes
    match found:
        case Finding.AT_THE_PIN:
            deferred = [f' {minor} is deferred: {DEFERRED[minor]}.' for minor in pins.trail if minor in DEFERRED]
            return f'Kubernetes is at the pin {pin}: every component runs it.{"".join(deferred)}'
        case Finding.BEHIND:
            return f'Kubernetes is behind the pin {pin}: a component runs an earlier release.'
        case Finding.AHEAD:
            return f'Kubernetes is ahead of the pin {pin}: a component runs a later release.'
        case Finding.UNREAD:
            if not pins.moved:
                moved = ''
            elif pins.applied is None:
                moved = ", and `physical`'s state records no release applied"
            else:
                moved = f', which moved from {pins.applied}'
            return f'The API server did not answer, so Kubernetes was not read against the pin {pin}{moved}.'
        case Finding.TRAILS:
            return (
                f'The pin {pin} trails the fleet: every node runs Talos {pins.talos}, whose default is '
                f'{pins.talos_default}, and nothing defers {", ".join(pins.undeferred)}. So a pull request moves the '
                'pin, a minor at a time, or defers what waits by name.'
            )


def chain_verdict(preview: str, found: Finding, pins: Pins) -> str:
    """The verdict that routes the chain's `up` jobs: the preview's, unless the reading calls for the reviewer.

    `behind` is `step` whatever the preview found, as is `unread` with the pin
    moved, since the `Up` would move Kubernetes. `ahead` is refused: the `Up`
    would write older images with none of `upgrade-k8s`'s checks, and
    `upgrade-k8s` takes no path onto an earlier minor.
    """
    if preview not in PREVIEW_VERDICTS:
        raise Refused(f'{preview!r} is no verdict of the preview: one of {", ".join(PREVIEW_VERDICTS)}')
    if found is Finding.AHEAD:
        raise Refused('a component runs a release after the pin, which the `Up` would write back over')
    if found is Finding.BEHIND or (found is Finding.UNREAD and pins.moved):
        return 'step'
    return preview


def issue_raised(found: Finding, pins: Pins) -> bool:
    """Whether the chain's plan writes the `kubernetes` issue: behind, or unread with the pin moved."""
    return found is Finding.BEHIND or (found is Finding.UNREAD and pins.moved)


def drift_passes(found: Finding) -> bool:
    """The drift check passes at the pin alone."""
    return found is Finding.AT_THE_PIN


class Action(StrEnum):
    """What `up-physical`'s step does before the `Up`."""

    NOTHING = 'nothing'
    REFUSE = 'refuse'
    UPGRADE = 'upgrade'


def apply_action(found: Finding, pins: Pins) -> Action:
    """At the pin, or unread with the pin unmoved, nothing: the `Up` cannot move Kubernetes, so it runs.

    Ahead, or unread with the pin moved, refuses before the `Up`; behind upgrades.
    """
    if found is Finding.BEHIND:
        return Action.UPGRADE
    if found is Finding.AHEAD or (found is Finding.UNREAD and pins.moved):
        return Action.REFUSE
    return Action.NOTHING


def resources(text: str) -> list[dict[str, object]]:
    """The resources a `talosctl get … -o json` prints: one JSON object each, one after another.

    `talosctl`'s JSON output encodes each resource on its own, with the node it
    came from under `node` (`cmd/talosctl/cmd/talos/output/json.go` in Talos
    v1.13.9), so the output is a run of objects rather than one document.
    """
    found: list[dict[str, object]] = []
    decoder = json.JSONDecoder()
    position = 0
    text = text.strip()
    try:
        while position < len(text):
            document, position = decoder.raw_decode(text, position)
            if not isinstance(document, dict):
                raise Refused('`talosctl` printed a JSON value that is no resource')
            found.append(cast('dict[str, object]', document))
            while position < len(text) and text[position].isspace():
                position += 1
    except json.JSONDecodeError as error:
        raise Refused(f'`talosctl` printed no JSON resource: {error.msg}') from error
    return found


def staged(text: str) -> bool | None:
    """Whether a `talosctl get machineconfig -o json` holds a staged configuration.

    One holds where its `persistent` document differs from its active
    `v1alpha1`, compared as parsed YAML. A node with no `persistent` has
    rebooted since its last apply and holds none (operations.md §2.1). `None`
    where the output names no active document, or where a document does not
    parse: the parser's error quotes the lines it stopped at, so it is
    dropped. Nothing of either document is returned or printed: both carry
    the node's secrets.
    """
    specs: dict[str, object] = {}
    for resource in resources(text):
        loader = YAML(typ='safe', pure=True)
        try:
            documents = loader.load_all(str(resource.get('spec', '')))  # pyright: ignore[reportUnknownMemberType] -- ruamel's load_all is untyped
            specs[str(_at(resource, 'metadata', 'id'))] = list(cast('Iterator[object]', documents))
        except (YAMLError, ValueError):
            # The constructor raises `ValueError` for a scalar it cannot
            # build, such as a date that is no date.
            return None
    if 'v1alpha1' not in specs:
        return None
    return 'persistent' in specs and specs['persistent'] != specs['v1alpha1']


def refusals(live: Live, held: Mapping[str, bool | None]) -> list[str]:
    """Why `upgrade-k8s` may not run, a line per node: not `Ready`, holding a staged configuration, or one not read.

    `upgrade-k8s` waits on CoreDNS's rollout, which fails while a node is
    down, and patches each node's active configuration in `NO_REBOOT` mode,
    which discards what was staged for its next reboot. A configuration that
    could not be read, or does not parse, may hold a staged one.
    """
    found = [f'{node.name} is not Ready' for node in live.nodes if not node.ready]
    for name in sorted(held):
        if held[name] is None:
            found.append(f'{name}: its configuration could not be read, so whether it holds a staged one is unknown')
        elif held[name]:
            found.append(f'{name} holds a staged configuration, which upgrade-k8s would discard')
    return found


#: A candidate for an IPv4 address, a port, prefix or quote around it allowed.
_IPV4 = re.compile(r'(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?![\w.]*\d)')
#: A candidate for an IPv6 address in any of its spellings, an embedded IPv4
#: tail included, a colon before it or after it allowed; what does not parse
#: as one, with or without that colon, is left as it is.
_IPV6 = re.compile(
    r'(?<![\w.])(?:[0-9A-Fa-f]{0,4}:){2,7}'
    r'(?:\d{1,3}(?:\.\d{1,3}){3}(?![\w.])|[0-9A-Fa-f]{0,4}(?![\w:]|\.\d))'
)
#: What an address no node holds is printed as.
UNKNOWN_ADDRESS = '<address>'


class AddressFilter:
    """Replaces each address in a line: a node's, in any spelling, by the node's name, and any other by `<address>`.

    An address is matched by its value, so `fd00::1`, `fd00:0:0:0:0:0:0:1` and
    `::ffff:10.0.0.1` for a node at `10.0.0.1` all read as that node; a
    bracket, a port, a prefix length or a quote around an address stays.
    """

    def __init__(self) -> None:
        self.names: dict[ipaddress.IPv4Address | ipaddress.IPv6Address, str] = {}

    def learn(self, nodes: Sequence[Node]) -> None:
        for node in nodes:
            for address in node.addresses:
                with contextlib.suppress(ValueError):
                    self.names[_canonical(ipaddress.ip_address(address))] = node.name

    def _replace(self, match: re.Match[str]) -> str:
        """The candidate replaced where it parses as an address, whole or with the colon at either edge kept as text."""
        text = match.group(0)
        lead = 1 if text.startswith(':') and not text.startswith('::') else 0
        tail = 1 if text.endswith(':') and not text.endswith('::') else 0
        for start, end in ((0, 0), (lead, 0), (0, tail), (lead, tail)):
            core = text[start : len(text) - end]
            try:
                address = _canonical(ipaddress.ip_address(core))
            except ValueError:
                continue
            return f'{text[:start]}{self.names.get(address, UNKNOWN_ADDRESS)}{text[len(text) - end :]}'
        return text

    def __call__(self, text: str) -> str:
        return _IPV4.sub(self._replace, _IPV6.sub(self._replace, text))


def _canonical(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped
    return address


def diff_name(manifest: Mapping[str, object]) -> str:
    """The file name `kubectl diff` gives an object: `[<group>.]<version>.<Kind>.<namespace>.<name>`.

    `InfoObject.Name` in kubectl v1.36's `pkg/cmd/diff/diff.go`; a
    cluster-scoped object's namespace is empty.
    """
    group, _, version = str(manifest.get('apiVersion', '')).rpartition('/')
    namespace = str(_at(manifest, 'metadata', 'namespace') or '')
    name = str(_at(manifest, 'metadata', 'name'))
    return f'{group + "." if group else ""}{version}.{manifest.get("kind")}.{namespace}.{name}'


def subject(manifest: Mapping[str, object]) -> str:
    """An object as the summary names it: its kind, and its namespace and name."""
    namespace = _at(manifest, 'metadata', 'namespace')
    name = _at(manifest, 'metadata', 'name')
    return f'{manifest.get("kind")} {f"{namespace}/" if namespace else ""}{name}'


def parse_manifests(text: str) -> list[dict[str, object]]:
    """Every object of every bootstrap manifest a `talosctl get manifests -o json` prints, Secrets left out.

    Each resource's `spec` is the list of its objects (`ManifestSpec.MarshalYAML`
    in Talos v1.13.9). A Secret is left out of the diff altogether: the
    bootstrap token is one.
    """
    return [
        cast('dict[str, object]', item)
        for resource in resources(text)
        for item in cast('list[object]', resource.get('spec') or [])
        if isinstance(item, dict) and cast('dict[str, object]', item).get('kind') != 'Secret'
    ]


def parse_diff(text: str, objects: Sequence[Mapping[str, object]]) -> list[tuple[str, list[str]]]:
    """Each object a `kubectl diff` changes, by `subject`, with its hunks; the temporary directories' headers dropped.

    The default diff program is `diff -u -N` over a directory per side
    (`DiffProgram.getCommand`), which opens each changed file with its
    command line and the two `---`/`+++` lines.
    """
    names = {diff_name(item): subject(item) for item in objects}
    changes: list[tuple[str, list[str]]] = []
    header = 0
    for line in text.splitlines():
        if line.startswith('diff '):
            file = Path(line.split()[-1]).name
            changes.append((names.get(file, file), []))
            header = 2
        elif header and line.startswith(('--- ', '+++ ')):
            header -= 1
        elif changes:
            header = 0
            changes[-1][1].append(line)
    return changes


@dataclass
class Cluster:
    """Both APIs, through the credentials `physical`'s state holds, and the filter every printed line goes through."""

    run: Run
    stream: Stream
    kubeconfig: Path
    talosconfig: Path
    filter: AddressFilter

    def kubectl(self, *argv: str, stdin: str | None = None) -> Done:
        return self.run(['kubectl', '--kubeconfig', str(self.kubeconfig), '--request-timeout=30s', *argv], stdin)

    def talosctl(self, node: str, *argv: str) -> Done:
        return self.run(['talosctl', '--talosconfig', str(self.talosconfig), '-n', node, *argv], None)


def _last_line(done: Done) -> str:
    lines = (done.stderr or done.stdout).strip().splitlines()
    return lines[-1] if lines else f'exit {done.returncode}'


def bootstrap_change(cluster: Cluster, live: Live) -> str:
    """What applying Talos's bootstrap manifests again changes, as a server-side dry run: a section of the summary."""
    (first, *_) = live.control_planes()
    listed = cluster.talosctl(first.internal, 'get', 'manifests', '-o', 'json')
    if listed.returncode != 0:
        return cluster.filter(f'The bootstrap manifests could not be read: {_last_line(listed)}')
    objects = parse_manifests(listed.stdout)
    request = json.dumps({'apiVersion': 'v1', 'kind': 'List', 'items': objects})
    diffed = cluster.kubectl(
        'diff', '--server-side', '--force-conflicts', f'--field-manager={TALOS_FIELD_MANAGER}', '-f', '-', stdin=request
    )
    if diffed.returncode > 1:
        return cluster.filter(f'The server-side diff of the bootstrap manifests failed: {_last_line(diffed)}')
    changes = parse_diff(diffed.stdout, objects)
    if not changes:
        return f'Applying the {len(objects)} bootstrap objects again changes none of them (Secrets left out).'
    lines = [f'Applying the {len(objects)} bootstrap objects again changes {len(changes)} (Secrets left out):', '']
    for name, hunks in changes:
        lines.extend([f'- {name}', '', '```diff', *hunks, '```', ''])
    return cluster.filter('\n'.join(lines).rstrip())


def moves(live: Live, pins: Pins) -> list[str]:
    """Each component's move to the pin, with the nodes it runs on, a line each."""
    grouped: dict[tuple[str, Release], list[str]] = {}
    for component in live.components:
        if component.release != pins.kubernetes:
            grouped.setdefault((component.name, component.release), []).append(component.node)
    order = [*CONTROL_PLANE, KUBELET]
    return [
        f'- {name}: {release} → {pins.kubernetes} on {", ".join(sorted(nodes))}'
        for (name, release), nodes in sorted(grouped.items(), key=lambda entry: (order.index(entry[0][0]), entry[0][1]))
    ]


def summary(found: Finding, live: Live | None, pins: Pins, bootstrap: str) -> str:
    """The `kubernetes` issue's text: who, what and how much, then what approving does."""
    if found is Finding.UNREAD or live is None:
        return (
            f'{described(found, pins)} Approved, `up-physical` refuses before its `Up`, changing nothing, '
            'until the cluster answers; the next run of the chain reads it again.'
        )
    running = sorted({component.release for component in live.components})
    held = ', '.join(str(release) for release in running)
    return '\n'.join(
        [
            f'Running {held}; the pin is {pins.kubernetes}.',
            '',
            f'Approving `up-physical` in this run runs `talosctl upgrade-k8s --to {pins.kubernetes.bare}`. It restarts '
            'the API server, the controller manager and the scheduler on each control plane in turn, then the kubelet '
            "on each node, and applies Talos's bootstrap manifests again, CoreDNS's among them. etcd is not touched. "
            "The same approval applies every other step in `plan-physical`'s diff.",
            '',
            *moves(live, pins),
            '',
            bootstrap,
        ]
    )


def weights(cluster: Cluster, live: Live) -> list[str]:
    """Each control plane's CPU weights against `CPU_WEIGHTS`, any difference called out, a line each."""
    lines: list[str] = []
    for node in live.control_planes():
        read: list[str] = []
        differ: list[str] = []
        for group, expected in CPU_WEIGHTS.items():
            done = cluster.talosctl(node.internal, 'read', f'/sys/fs/cgroup/{group}/cpu.weight')
            value = done.stdout.strip() if done.returncode == 0 else '?'
            read.append(f'{group} {value}')
            if value != str(expected):
                differ.append(f'{group} reads {value}, the formulas give {expected}')
        verdict = 'as derived' if not differ else 'DIFFERS: ' + '; '.join(differ)
        lines.append(f'- {node.name}: {", ".join(read)} ({verdict})')
    return lines


def _clip(text: str) -> str:
    if len(text) <= ISSUE_TEXT_LIMIT:
        return text
    return text[:ISSUE_TEXT_LIMIT] + "\n\n(cut here; the rest is in the run's log)"


def write_outputs(environ: Mapping[str, str], outputs: Mapping[str, str]) -> None:
    """Each output into the file `GITHUB_OUTPUT` names, a multi-line value under a delimiter of its own."""
    target = environ.get('GITHUB_OUTPUT')
    for name, value in outputs.items():
        delimiter = f'EOF_{secrets.token_hex(16)}'
        entry = f'{name}<<{delimiter}\n{value}\n{delimiter}\n' if '\n' in value else f'{name}={value}\n'
        if target:
            with Path(target).open('a', encoding='utf-8') as file:
                _ = file.write(entry)
        else:
            print(entry, end='')


#: Reads `physical`'s outputs, secrets in the clear.
Outputs = Callable[[], Mapping[str, object]]


def physical_outputs() -> Mapping[str, object]:
    """`physical`'s outputs, through `pulumi stack output --json --show-secrets`; never printed."""
    printed = pulumi_cli.run_pulumi(
        ['stack', 'output', '--json', '--show-secrets', '--stack', conventions.STACK_NAMES.physical],
        cwd=pulumi_cli.project_dir(),
        env=os.environ,
        stdin=None,
    )
    try:
        return cast('dict[str, object]', json.loads(printed))
    except json.JSONDecodeError as error:
        raise Refused(f'`pulumi stack output --json` printed no JSON ({len(printed)} characters)') from error


@dataclass(frozen=True)
class World:
    """Everything outside the process the commands read or run."""

    run: Run = run
    stream: Stream = stream
    outputs: Outputs = physical_outputs
    project: Callable[[], Path] = pulumi_cli.project_dir


def read_pins(world: World, outputs: Mapping[str, object]) -> Pins:
    """The pin, the release `physical` last applied, `versions:talos` and its Kubernetes default."""
    pinned = versions.Versions(versions.read_versions(world.project() / 'versions'))
    applied = outputs.get(conventions.PHYSICAL_OUTPUTS.kubernetes_version)
    images = world.run(['talosctl', 'images', 'default'], None)
    if images.returncode != 0:
        raise Refused(f'`talosctl images default` failed: {_last_line(images)}')
    server = [line for line in images.stdout.splitlines() if '/kube-apiserver:' in line]
    if not server:
        raise Refused('`talosctl images default` names no kube-apiserver image')
    return Pins(
        kubernetes=Release.parse(pinned.kubernetes),
        applied=Release.parse(str(applied)) if isinstance(applied, str) else None,
        talos=pinned.talos,
        talos_default=Release.parse(server[0].rpartition(':')[2]),
    )


@contextlib.contextmanager
def credentials(outputs: Mapping[str, object], environ: Mapping[str, str]) -> Generator[tuple[Path, Path]]:
    """`physical`'s kubeconfig and talosconfig, each written 0600 into a directory removed on the way out."""
    names = conventions.PHYSICAL_OUTPUTS
    root = environ.get('RUNNER_TEMP') or None
    directory = Path(tempfile.mkdtemp(prefix='kubernetes-upgrade-', dir=root))
    try:
        paths: list[Path] = []
        for name in (names.kubeconfig, names.talosconfig):
            value = outputs.get(name)
            if not isinstance(value, str) or not value.strip():
                raise Refused(f'`physical` holds no `{name}` output')
            path = directory / name
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, 'w', encoding='utf-8') as file:
                _ = file.write(value)
            paths.append(path)
        yield paths[0], paths[1]
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def _cluster(world: World, kubeconfig: Path, talosconfig: Path) -> Cluster:
    return Cluster(world.run, world.stream, kubeconfig, talosconfig, AddressFilter())


def plan(world: World, environ: Mapping[str, str], preview: str) -> int:
    print("Reading physical's outputs and the pins…", flush=True)
    outputs = world.outputs()
    pins = read_pins(world, outputs)
    with credentials(outputs, environ) as (kubeconfig, talosconfig):
        cluster = _cluster(world, kubeconfig, talosconfig)
        print('Reading the release every component runs…', flush=True)
        live = read_live(cluster)
        found = finding(live, pins)
        print(described(found, pins), flush=True)
        if found is Finding.AHEAD and live is not None:
            print(cluster.filter('\n'.join(moves(live, pins))), flush=True)
        verdict = chain_verdict(preview, found, pins)
        raised = issue_raised(found, pins)
        text = ''
        if raised:
            bootstrap = ''
            if live is not None:
                print('Diffing the bootstrap manifests on the server, which writes nothing…', flush=True)
                bootstrap = bootstrap_change(cluster, live)
            text = summary(found, live, pins, bootstrap)
            print(text, flush=True)
    write_outputs(
        environ, {'finding': found.value, 'verdict': verdict, 'issue': str(raised).lower(), 'summary': _clip(text)}
    )
    print(f'The verdict is {verdict} (the preview read {preview}).', flush=True)
    return 0


def drift(world: World, environ: Mapping[str, str]) -> int:
    print("Reading physical's outputs and the pins…", flush=True)
    outputs = world.outputs()
    pins = read_pins(world, outputs)
    with credentials(outputs, environ) as (kubeconfig, talosconfig):
        cluster = _cluster(world, kubeconfig, talosconfig)
        live = read_live(cluster)
        found = finding(live, pins)
        if live is not None and (moved := moves(live, pins)):
            print(cluster.filter('\n'.join(moved)), flush=True)
    if drift_passes(found):
        print(described(found, pins), flush=True)
        return 0
    print(f'::error::{described(found, pins)} (operations.md §2.9)', flush=True)
    return 1


def apply(world: World, environ: Mapping[str, str]) -> int:
    print("Reading physical's outputs and the pins…", flush=True)
    outputs = world.outputs()
    pins = read_pins(world, outputs)
    with credentials(outputs, environ) as (kubeconfig, talosconfig):
        cluster = _cluster(world, kubeconfig, talosconfig)
        live = read_live(cluster)
        found = finding(live, pins)
        action = apply_action(found, pins)
        print(f'{described(found, pins)} The step does {action.value}.', flush=True)
        if action is Action.NOTHING:
            return 0
        if action is Action.REFUSE or live is None:
            return _refused(environ, f'{described(found, pins)} The Up does not run, and nothing changed.', [])
        print(
            'Checking that every node is Ready, and that every configuration reads and holds nothing staged…',
            flush=True,
        )
        held = {node.name: _staged(cluster, node) for node in live.nodes}
        if found_refusals := refusals(live, held):
            return _refused(environ, 'upgrade-k8s did not run, and nothing changed.', found_refusals)
        return _upgrade(cluster, live, pins, environ)


def _staged(cluster: Cluster, node: Node) -> bool | None:
    done = cluster.talosctl(node.internal, 'get', 'machineconfig', '-o', 'json')
    if done.returncode != 0:
        return None
    try:
        return staged(done.stdout)
    except Refused:
        return None


def _refused(environ: Mapping[str, str], reason: str, lines: list[str]) -> int:
    for line in lines:
        print(f'::error::{line}', flush=True)
    print(f'::error::{reason}', flush=True)
    write_outputs(environ, {'report': '\n'.join([f'Refused. {reason}', *[f'- {line}' for line in lines]])})
    return 1


def _upgrade(cluster: Cluster, live: Live, pins: Pins, environ: Mapping[str, str]) -> int:
    (first, *_) = live.control_planes()
    argv = [
        'talosctl',
        '--talosconfig',
        str(cluster.talosconfig),
        '-n',
        first.internal,
        'upgrade-k8s',
        f'--to={pins.kubernetes.bare}',
        '--with-docs=false',
        '--with-examples=false',
    ]
    print(
        f'Running upgrade-k8s --to {pins.kubernetes.bare} through {first.name}, bounded at {UPGRADE_TIMEOUT}s…',
        flush=True,
    )
    last: list[str] = []

    def line(text: str) -> None:
        shown = cluster.filter(text)
        print(shown, flush=True)
        last.append(shown)
        del last[:-LAST_LINES]

    status = cluster.stream(argv, line)
    if status != 0:
        stopped = 'stopped at its bound' if status in {124, 137} else f'failed with exit {status}'
        report = [f'`upgrade-k8s --to {pins.kubernetes.bare}` {stopped}. Its last lines:', '', '```', *last, '```']
        print(f'::error::upgrade-k8s {stopped}', flush=True)
        write_outputs(environ, {'report': '\n'.join(report)})
        return 1
    print("Reading every component, and each control plane's CPU weights…", flush=True)
    after = read_live(cluster)
    report = [f'`upgrade-k8s --to {pins.kubernetes.bare}` finished.', '']
    if after is None:
        report.append('The API server did not answer the reading after it.')
    else:
        unmoved = moves(after, pins)
        report.append(f'Every component runs {pins.kubernetes}.' if not unmoved else 'Not at the pin:')
        report.extend(unmoved)
        report.extend(['', 'CPU weights (operations.md §2.1):', *weights(cluster, after)])
    text = cluster.filter('\n'.join(report))
    print(text, flush=True)
    write_outputs(environ, {'report': _clip(text)})
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='kubernetes-upgrade',
        description='Read the Kubernetes release the cluster runs against its pin, and act on it (operations.md §2.9).',
    )
    commands = parser.add_subparsers(dest='command', required=True)
    planned = commands.add_parser('plan', help="the chain's plan: the verdict and the issue's text, changing nothing")
    _ = planned.add_argument('--preview', required=True, choices=PREVIEW_VERDICTS, help="the preview's verdict")
    _ = commands.add_parser('apply', help="up-physical's step: upgrade-k8s where the reading calls for it")
    _ = commands.add_parser('drift', help='the drift check: 0 at the pin, 1 otherwise')
    return parser


def main(argv: Sequence[str] | None = None, environ: Mapping[str, str] = os.environ, world: World | None = None) -> int:
    args = build_parser().parse_args(argv)
    world = World() if world is None else world
    try:
        if args.command == 'plan':
            return plan(world, environ, cast('str', args.preview))
        if args.command == 'apply':
            return apply(world, environ)
        return drift(world, environ)
    except Refused as refused:
        print(f'::error::{refused}', flush=True)
        return 1


if __name__ == '__main__':
    sys.exit(main())
