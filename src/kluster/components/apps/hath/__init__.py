"""hath, the Hentai@Home client (rfc-008 §5.4).

The client serves a slice of the H@H network's archive from its cache, and
takes commands from the network over the same port. **It is reached and
leaves at one address**: the network takes the address the client's calls
arrive from as the client's identity and tests the client's port there, so the
port is the census's one raw port on TCP at the `Dedicated` front, which is
the dedicated node's own address. How the client leaves is the node's:
rfc-008 §5.4 puts the reserved address on that node's primary private address,
so every pod on the node leaves through it by the node's own masquerading, and
nothing here declares egress.

**Its cache holds it to that node.** The cache and the client's state beside it
are the dataset of the node volume `CACHE_VOLUME`, which a static
PersistentVolume is over (`kluster.components.apps.storage.node_volume_claim`).
That volume's node affinity is the label of the node carrying the node volume,
so the scheduler places the client there and the pod selects no node. The
volume's row follows the dedicated VIP (`conventions.FOLLOWS_DEDICATED_VIP`),
so the node that holds the cache is the node that holds the address; a row that
does not follow it is refused, since the client would be reached at one node
and run on another. The client's port is answered on its own node, and the
proxy replacement translates a connection to a local backend without rewriting
its source (Cilium's `kubeproxy-free.rst`, "Direct Server Return (DSR)"), so
the client sees each caller's address and keeps the network's origin check on
its commands.

**The cache is preserved, and nothing backs it up**: a slice of a distributed
archive whose redundancy is the network it came from. The claim and its volume
hold none of it, so deleting either leaves the data as it is, and what is
protected is the OCI volume (cluster/storage.md §3.3, §6). Where the disk is
new, the client waits until a person has prepared it (operations.md §10.4). The
claim is mounted a directory at a time at each directory the client's start
script names, `DIRECTORIES`, which are the image's volumes too: a volume of the
image that no mount covers would hide what the claim holds there.

**Its login is the ported Secret's**, `PORTED`: the legacy ciphertext, sealed
namespace-wide to the legacy client's namespace, which is why the namespace is
that one (declarative/workloads.md §5). It is mounted as the one file
`LOGIN`, which the start script writes only where it is absent and the client
reads at its start, so Reloader rolls the pod when the Secret changes.

**One client at a time.** The network refuses two clients online under one
login, so a rollout stops the old pod before it starts the new one. The start
script `exec`s the client, so the kubelet's stop reaches its shutdown hook,
which signs off at the network and lets the requests in flight finish, about
30 seconds by the client's own account; five minutes bounds it.

**It has no readiness and no startup probe.** The network tests the port as
soon as the client tells it the client is up, and an endpoint a readiness
probe held back for its period would fail that test. A startup probe holds the
container's readiness back the same way until it succeeds, and the network's
test comes from inside the start.

**Its liveness probe restarts a client whose start failed the network's test
of its port, and nothing else.** A start that fails that test leaves the
process up with no session at the network, closing every connection but the
network's, and nothing in the client retries it. The client logs the refusal
once, as the warning `Startup Failure: <code>`, in `log_err`: the file of
warnings and errors that it opens anew at each start. So the line with
`FAIL_CONNECT_TEST`, the probe's signature, is in that file from the refusal
until the client starts the file anew: at its next start, or after 10,000 more
lines of this run, which in a failed start is one warning for each connection
it closes. The pattern is anchored past the timestamp and the level the
client writes ahead of every line, so no text a requester chose matches it,
and the probe fails on a match alone: a missing file, or `grep`'s own error,
passes. `sh` and `grep` are the image's BusyBox. A read before a new run has
opened its `log_err` reads the last run's file, once at most, short of the
failures a restart takes.

The probe never acts in a state where a restart is wrong: a live session,
whatever its contact with the network or its traffic, since a restart ends the
session the network counts and the client rides out the network's silence by
itself; a start in progress, whose cache scan a restart would repeat; a start
refused with another code, which nothing shows a retry cures; and a client
that exited, which the kubelet's restart policy restarts. **Its rate is the
kubelet's**: five failures a minute apart are the kubelet's ceiling on its
back-off between restarts (`MaxContainerBackOff`, five minutes), so the first
restart comes within five minutes of the failure. Against a path that stays down,
the back-off, which resets only after ten minutes of running, spaces the
starts after it to about one in ten minutes. A read that times out counts as a
failure, which is the one way the probe can restart a client holding a
session, so the timeout is long: five on end are a container that ran no
process for five minutes.

**A closed binary serves the public here, beside etcd**, so it runs under the
namespace's `restricted` level, with a CPU limit and a read-only root
filesystem (cluster/architecture.md, workload-origin risk). The image is
`frosty5689/hath`, pinned as `versions:image-hath`. Its image config names no
user, so the pod states one, `USER`, which owns what the client writes in its
claim and which any mover of the claim runs as.

**The readings are the client's own account of its session, counted off its
log file** by `EXPORTER`, fluent-bit's log-to-metrics filter behind its
Prometheus exporter (`templates/fluent-bit.yaml.j2`), under the job
`HATH_JOB`. The file is `log_out`, the claim's, since only it holds the debug
line of a still-alive call the network answered: the container's own output
carries info and above, and the kubelet's copy of it is a host path the
namespace's level lets no pod mount. The client writes the file through a
buffer of 8 KiB, so a running client's lines arrive in blocks some minutes
apart. Four counters, each with no series until its first line:

-   `hath_server_contacts_total`: the network's `OK` to a start notification
    or to a still-alive call, the client's regular call to the network every
    110 seconds or so;
-   `hath_still_alive_failures_total`, by `kind`: a call the network left
    unanswered, `no_response`, or `refused` with a failure code;
-   `hath_start_failures_total`: a start notification the network refused;
-   `hath_requests_total`, by `kind` and `code`: a request the client
    answered, a `file`, a peer's `test` of the port or a network's
    `servercmd`, by the status the client wrote.

**A series taken from a log reads text the application wrote, and nothing a
requester chose** (declarative/workloads.md §1, Monitoring). A request's line
carries the requester's words from its method on, on a port open to the world,
and none of them can open a line: the client ends a request line it reads at a
CR or an LF, and its logger writes its timestamp and level ahead of each piece,
split at LF, of what it is handed. So every pattern is anchored at that
timestamp and level, `kind` is a literal of the configuration, and `code` the
status the client wrote ahead of the method. A requester can neither write a
contact or a failure into the readings nor mint a series. A line longer than
the reader's buffer is skipped, where otherwise the reader stops reading the
file. A requester makes no such line, since the client reads at most 1,000
characters of a request line: the setting keeps the reading going whatever line
the client itself writes.

**The exporter is a Deployment of its own, not a container of the client's
pod.** A pod is ready only while each of its containers is, so a container
that failed would take the client's endpoint, and the network's test of it,
away; and each move of its pin would roll the client's pod, which ends the
client's session at the network. The claim is `ReadWriteOnce`, which a second
pod on its node mounts, and the volume's node affinity places the exporter
there: it mounts the claim's log directory alone, read-only, under the
client's user, and its pods carry labels of their own, `EXPORTER_LABELS`, so
the raw port's Service and its allow select none of them. It reads the file of
the current run alone, from the end where it finds one at its start, so a
restart counts no line twice, and from the first line where one appears
later: the client's next `log_out`, which it opens at each start and after
100,000 lines, moving the last to `log_out.old`. One exporter runs at a time,
so a line is counted once.

**Four alerts read the counters, each through `scraped` beside the job's
`ScrapeTargetDown`** (`METRICS`), and each is answered in operations.md §10.4.
Over `CONTACT_WINDOW`, ten minutes, which holds a block of the file with a
contact in it through a missed call or two, *C* is the contacts and *U* the
calls the network left unanswered:

-   `HathOffline`, `urgent` by the operator's ruling: *C* and *U* both 0, held
    `OFFLINE_HOLD`. The client holds no session and is not on its way to one.
    The hold outlasts the liveness probe's restart and the start after it, so
    a failed start the first restart cures pushes nothing.
-   `HathStartFailed`: a start refused within `START_WINDOW`, the notice of
    each failure, the one the probe acts on and every other.
-   `HathServerUnreachable`: *C* 0 and *U* above 0, held `UNREACHABLE_HOLD`.
    The client keeps calling and resumes by itself, so nothing restarts it.
-   `HathNoTraffic`: *C* above 0, and no request answered `200` within
    `TRAFFIC_WINDOW`, above the longest gap the clients' logs hold between two
    such requests. It holds only where the job reported through the window
    but for `TARGET_DOWN_PENDING` of it, counted in scrapes of the job: an
    absence that long is a restart of the exporter, which `ScrapeTargetDown`
    leaves unreported, and a longer one is what that alert reports. So a
    restart within an outage leaves it firing, an exporter's first window
    and the one after a longer absence hold it back, and a window it finds
    idle is one the exporter read but for a restart.

A counter with no series reads as 0 in each while the exporter reports, and
gives the alert no value while it does not, which `ScrapeTargetDown` reports.

**A counter that stands across a gap in the scrapes counts 0** (`_counted`). An
outage of the home uplink is such a gap, since vmagent runs at the home site
and the exporter on a control plane. Without it an old refused start would be
reported again after each gap, and an old unanswered call would hold
`HathOffline` back. One that moved across the gap is counted whole, so a start
refused inside it is still reported, with the older ones in the reading.
"""

from __future__ import annotations

import datetime as dt
import shlex
from collections.abc import Mapping

import pulumi
import pulumi_crds as crds
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.components.apps import Fronts, declared_constraints, expose
from kluster.components.apps.metrics import Metrics, scraped
from kluster.components.apps.storage import NodeVolumeClaim, claim, node_volume_claim, off
from kluster.components.monitoring.rules import TARGET_DOWN_PENDING, AlertRule
from kluster.components.monitoring.stores import RECENT_RETENTION
from kluster.conventions.alert import Citation, Tier
from kluster.conventions.routes import Dedicated, Exposure, Port
from kluster.lib import templates
from kluster.lib.k8s import (
    ApplicationNamespace,
    Ciphertext,
    Constraints,
    Cpu,
    Estimate,
    Legacy,
    LegacyNode,
    Memory,
    PortedSecret,
    Resources,
    application_namespace,
    immutable_config_map,
    restricted_container,
    restricted_pod,
    sealed_value,
)
from kluster.lib.monitoring import readings
from kluster.lib.monitoring.jobs import HATH_JOB, SCRAPE_INTERVAL
from kluster.lib.versions import ImagePin
from putils import Component

__all__ = (
    'CACHE_VOLUME',
    'CONTACT_WINDOW',
    'DIRECTORIES',
    'EXPORTER',
    'EXPORTER_LABELS',
    'LABELS',
    'LOGIN',
    'LOG_OUT',
    'METRICS',
    'NAME',
    'NAMESPACE',
    'OFFLINE_HOLD',
    'PORTED',
    'ROOT',
    'START_WINDOW',
    'TRAFFIC_WINDOW',
    'UNREACHABLE_HOLD',
    'USER',
    'Hath',
)

#: The application's name: its Deployment.
NAME = 'hath'

#: The legacy client's namespace, which the ported login is sealed to.
NAMESPACE = 'hath'

#: The labels its pods carry, which its raw port's Services and allow select.
LABELS: Mapping[str, str] = {'app.kubernetes.io/name': NAME}

#: The row of `conventions.NODE_VOLUMES` the cache is on.
CACHE_VOLUME = 'hath-cache'

#: The legacy Secret whose ciphertext is ported as it is: the client's ID and
#: key, as the one line the client reads. The program reads it with
#: `kluster.lib.k8s.sealed_ciphertext`.
PORTED = PortedSecret(name='hath', namespace=NAMESPACE, keys=('client_login',))

#: The directory the image's start script names every directory of the client
#: under.
ROOT = '/hath'

#: The directories the start script hands the client, each a volume of the
#: image, and each a directory of the claim: the cache, the client's state, its
#: downloads, its log and its scratch.
DIRECTORIES = ('cache', 'data', 'download', 'log', 'tmp')

#: The login file the client reads, in its state directory.
LOGIN = f'{ROOT}/data/client_login'

#: The user and group the client runs as, which owns the claim's files.
USER = 1000

#: The file of warnings and errors of the client's current run, which it opens
#: anew at each start, in its log directory.
_LOG_ERR = f'{ROOT}/log/log_err'

#: The client's line saying its start failed the network's test of its port, as
#: a basic regular expression: its timestamp, a word without a space, then its
#: level, then the statement.
_START_FAILED = r'^[^ ]* \[WARN\] Startup Failure: FAIL_CONNECT_TEST'

#: The liveness probe's period, and the failures on end that restart the
#: client: together the kubelet's ceiling on its back-off between restarts.
_PROBE_PERIOD_SECONDS = 60
_PROBE_FAILURES = 5

#: A read of `log_err`, which the client starts anew after 10,000 lines of a
#: run, held long: a read that times out counts as a failure.
_PROBE_TIMEOUT_SECONDS = 30

#: How long the client is given to stop: it signs off at the network, which
#: otherwise counts it as gone uncleanly, in about 30 seconds by its own
#: account, and this bounds it.
_GRACE_SECONDS = 300

#: The exporter's name: its Deployment, and the scrape's job's pods.
EXPORTER = 'hath-exporter'

#: The labels the exporter's pods carry, which no selector of the client's
#: raw port matches.
EXPORTER_LABELS: Mapping[str, str] = {'app.kubernetes.io/name': EXPORTER}

#: The client's log directory, the one directory of the claim the exporter
#: mounts, and the file of every line of the current run, which the exporter
#: reads.
_LOG = 'log'
LOG_OUT = f'{ROOT}/{_LOG}/log_out'

#: Where the exporter's configuration is mounted, and its file there; the
#: suffix is what fluent-bit reads the file's format by.
_EXPORTER_CONFIG_DIRECTORY = '/config'
_EXPORTER_CONFIG = 'fluent-bit.yaml'

#: The port the exporter serves the counters on, fluent-bit's Prometheus
#: exporter's own default; the client does not serve it.
_EXPORTER_PORT = 2021

_EXPORTER_RESOURCES = Resources(
    Memory(request=32, limit=128),
    Cpu(request=10, limit=100),
    Estimate(
        "the exporter has run on neither cluster. A run of the pinned image over a day of the cluster client's "
        '`log_out`, read at once, settled at about 15 MB; a running client adds a line every few seconds. The '
        "dedicated node's requests leave tens of millicores unrequested, and the soak's end reads the exporter "
        'there (cluster/migration.md §0 rule 7)'
    ),
)

#: The window a contact, and a call the network left unanswered, is looked
#: for in: the call's turn is about 110 seconds, a missed call or two
#: stretches a gap to 330, and the file's blocks arrive some minutes apart.
CONTACT_WINDOW = dt.timedelta(minutes=10)

#: How long `HathOffline` holds: longer than one repair that holds, the
#: liveness probe's five minutes, the stop, and a start, which after an
#: unclean stop scans the whole cache.
OFFLINE_HOLD = dt.timedelta(minutes=15)

#: How long `HathServerUnreachable` holds: past a missed call and a pair of
#: them, and short of a spell of the network's silence.
UNREACHABLE_HOLD = dt.timedelta(minutes=10)

#: The window a refused start is reported over.
START_WINDOW = dt.timedelta(minutes=15)

#: The window a request answered `200` is looked for in: above the longest gap
#: between two such requests in the clients' logs, about 7 minutes on the
#: cluster client's first day and 84 seconds on the legacy client's last 38
#: hours, and above the 30 minutes between a peer's tests of the port.
TRAFFIC_WINDOW = dt.timedelta(minutes=40)

_PLAYBOOK = Citation('docs/operations.md', '10.4')

#: Who hath's alerts are about.
_HATH = 'hath'


def _counted(metric: str, *matchers: str, window: dt.timedelta) -> str:
    """The lines a counter of the job counted within `window`, those of a gap in its scrapes that ends in the window among them; no value where it has no series, or came out of such a gap as it went in.

    `increase` reads a counter's first sample in a window that holds no
    sample before it as growth from 0, one under 10 at VictoriaMetrics
    v1.150.0, so a counter read again after a gap would count every line from
    before the gap as one of the window. So where the exporter was not read at
    the window's start, a counter whose newest value is its last one from
    before the window, looked for as far back as the store keeps one, is left
    out. The two values alone would not tell: a restart of the exporter's
    container starts a counter anew under the same labels, and its first line
    after one brings it back to a value it had.

    A counter that moved across the gap stays, since nothing else may report
    the line that moved it, and its count then holds the lines from before
    the gap too. What the count gives up is a line inside the gap in two
    cases: a counter at 10 or more that moves no further within the window,
    which `increase` reads as no growth, and one a restart inside the gap
    brought back to the value it had.
    """
    counter = readings.series(metric, *matchers, job=HATH_JOB)
    over = conventions.duration(window)
    newest = f'last_over_time({counter}[{over}])'
    last_read = f'last_over_time({counter}[{conventions.duration(RECENT_RETENTION)}] offset {over})'
    stands = f'({newest} == {last_read} unless on() {readings.answered(HATH_JOB, window)})'
    return f'sum(increase({counter}[{over}]) unless {stands})'


_CONTACTS = _counted('hath_server_contacts_total', window=CONTACT_WINDOW)
_UNANSWERED = _counted('hath_still_alive_failures_total', 'kind="no_response"', window=CONTACT_WINDOW)
_ANSWERED = _counted('hath_requests_total', 'code="200"', window=TRAFFIC_WINDOW)

#: The exporter reports: a counter with no series then counts 0 by `unless`,
#: where otherwise the alert has no value.
_REPORTS = readings.answered(HATH_JOB)

#: The exporter reported through `TRAFFIC_WINDOW` but for an absence that
#: `ScrapeTargetDown` leaves unreported: the scrapes that answered within the
#: window, at least those the window holds less that absence's.
_READ_TRAFFIC_WINDOW = (
    f'sum(sum_over_time(up{{job="{HATH_JOB}"}}[{conventions.duration(TRAFFIC_WINDOW)}]))'
    f' >= {(TRAFFIC_WINDOW - TARGET_DOWN_PENDING) // SCRAPE_INTERVAL}'
)

#: The exporter's counters, the scrape of them and the alerts that read them
#: (the module's docstring, under the alerts).
METRICS = Metrics(
    job=HATH_JOB,
    pods=EXPORTER_LABELS,
    port=_EXPORTER_PORT,
    alerts=(
        AlertRule(
            alert='HathOffline',
            expr=f'({_REPORTS}) unless on() ({_CONTACTS} > 0) unless on() ({_UNANSWERED} > 0)',
            tier=Tier.URGENT,
            subject=_HATH,
            state='holds no session at the H@H network and is not calling it',
            reading=None,
            playbook=_PLAYBOOK,
            pending=OFFLINE_HOLD,
        ),
        AlertRule(
            alert='HathStartFailed',
            expr=f'{_counted("hath_start_failures_total", window=START_WINDOW)} > 0',
            tier=Tier.ROUTINE,
            subject=_HATH,
            state='the H@H network refused a start',
            reading=f'refused starts in {conventions.duration(START_WINDOW)}: {{{{ $value | humanize }}}}',
            playbook=_PLAYBOOK,
        ),
        AlertRule(
            alert='HathServerUnreachable',
            expr=f'({_UNANSWERED} > 0) unless on() ({_CONTACTS} > 0)',
            tier=Tier.ROUTINE,
            subject=_HATH,
            state='the H@H network answers none of the calls it keeps making',
            reading=f'unanswered calls in {conventions.duration(CONTACT_WINDOW)}: {{{{ $value | humanize }}}}',
            playbook=_PLAYBOOK,
            pending=UNREACHABLE_HOLD,
        ),
        AlertRule(
            alert='HathNoTraffic',
            expr=f'(({_CONTACTS} > 0) unless on() ({_ANSWERED} > 0)) and on() ({_READ_TRAFFIC_WINDOW})',
            tier=Tier.ROUTINE,
            subject=_HATH,
            state='holds a session at the H@H network and answers no request',
            reading=None,
            playbook=_PLAYBOOK,
        ),
    ),
)


def _port(exposure: Exposure) -> Port:
    """The exposure's one row: a raw port on TCP at the `Dedicated` front, refused otherwise."""
    if exposure.routes or len(exposure.ports) != 1:
        raise ValueError(
            f'hath is reached at one raw port alone, and its exposure holds {len(exposure.ports)} raw ports '
            f'and {len(exposure.routes)} route rows'
        )
    (row,) = exposure.ports
    if row.transports is not conventions.Transports.TCP:
        raise ValueError(f'hath serves over TCP alone, and its port {row.name!r} is on {row.transports.value}')
    if not isinstance(row.internet, Dedicated):
        raise ValueError(
            f"the network tests hath's port at the address its calls leave from, which is the dedicated node's own, "
            f'and the port {row.name!r} is at {type(row.internet).__name__} on `internet`'
        )
    return row


def _refuse_volume_off_the_dedicated_node() -> None:
    """Refuse a cache volume that is not on the node that holds the dedicated address."""
    entry = conventions.NODE_VOLUMES.get(CACHE_VOLUME)
    if entry is not None and entry.node is not conventions.FOLLOWS_DEDICATED_VIP:
        raise ValueError(
            f'the node volume {CACHE_VOLUME!r} is attached to {entry.node!r}, and the client it holds there is '
            "reached at the dedicated node's address: the volume must follow the dedicated VIP (`FOLLOWS_DEDICATED_VIP`)"
        )


class Hath(Component, pulumi_type='kluster:apps:Hath'):
    """The client's namespace, its login, its cache's claim, its Deployment, its raw port, and its exporter with its scrape.

    `exposure` is its row of the census, one raw port at the `Dedicated`
    front; `image` is the pin it runs; `exporter` the pin its exporter runs;
    `login` the ciphertext of each key of
    `PORTED`, as the program read it with
    `kluster.lib.k8s.sealed_ciphertext`; and `fronts` what the program read
    for `expose`. The providers arrive in `opts`: the Kubernetes provider for
    the cluster's objects and the Cloudflare one for its records.
    """

    namespace: ApplicationNamespace
    login: crds.bitnami.v1alpha1.SealedSecret
    cache: NodeVolumeClaim
    deployment: k8s.apps.v1.Deployment
    exporter_config: k8s.core.v1.ConfigMap
    exporter: k8s.apps.v1.Deployment

    def __init__(
        self,
        name: str,
        *,
        exposure: Exposure,
        image: ImagePin,
        exporter: ImagePin,
        login: Ciphertext,
        fronts: Fronts,
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        # Refused before anything is registered.
        row = _port(exposure)
        _refuse_volume_off_the_dedicated_node()
        super().__init__(name, opts=opts)

        self.namespace = application_namespace(f'{name}-namespace', name=NAMESPACE, opts=self.child_opts())
        self.constraints = declared_constraints(exposure, self.namespace)
        # Read off the namespace, so each object in it waits for it; the claim
        # and the sealed login take the plain name, and wait for the namespace
        # through opts.
        namespace = self.namespace.namespace.metadata.name
        in_namespace = self.child_opts(depends_on=[self.namespace.namespace])

        self.login = sealed_value(f'{name}-login', PORTED, ciphertext=login, opts=in_namespace)
        self.cache = node_volume_claim(f'{name}-cache', 'cache', CACHE_VOLUME, namespace=NAMESPACE, opts=in_namespace)
        held = self.constraints & self.cache.constraints
        # A claim of the node volume's `local-path` class, bound, or bound at its
        # first mount, to a volume over the same data. No pod mounts it: while
        # it is declared, the pods can be put on it instead of `self.cache`,
        # with no data to copy.
        _ = claim(
            f'{name}-cache',
            'cache',
            50,
            off("a slice of the H@H network's archive, whose redundancy is the network it came from"),
            namespace=NAMESPACE,
            uid=USER,
            constraints=self.constraints,
            storage_class=conventions.node_volume_class(CACHE_VOLUME),
            opts=in_namespace,
        )
        self.deployment = k8s.apps.v1.Deployment(
            name,
            metadata=k8s.meta.v1.ObjectMetaArgs(
                name=NAME,
                namespace=namespace,
                # Reloader rolls the pod when the login changes: the client
                # reads it at its start alone.
                annotations={'reloader.stakater.com/auto': 'true'},
            ),
            spec=k8s.apps.v1.DeploymentSpecArgs(
                replicas=1,
                # Two clients online under one login are refused by the network.
                strategy=k8s.apps.v1.DeploymentStrategyArgs(type='Recreate'),
                selector=k8s.meta.v1.LabelSelectorArgs(match_labels=dict(LABELS)),
                template=k8s.core.v1.PodTemplateSpecArgs(
                    metadata=k8s.meta.v1.ObjectMetaArgs(labels=dict(LABELS)),
                    spec=self._pod(row, held, image=image),
                ),
            ),
            opts=self.child_opts(),
        )
        expose(
            name,
            exposure,
            namespace=namespace,
            backend=None,
            selector=LABELS,
            fronts=fronts,
            opts=self.child_opts(),
        )

        self.exporter_config = immutable_config_map(
            f'{name}-exporter',
            namespace=namespace,
            data={
                _EXPORTER_CONFIG: templates.render(
                    __name__, 'templates/fluent-bit.yaml.j2', log=LOG_OUT, port=METRICS.port
                )
            },
            opts=self.child_opts(),
        )
        self.exporter = k8s.apps.v1.Deployment(
            f'{name}-exporter',
            metadata=k8s.meta.v1.ObjectMetaArgs(name=EXPORTER, namespace=namespace),
            spec=k8s.apps.v1.DeploymentSpecArgs(
                replicas=1,
                # One reader of the file at a time, so a line is counted once.
                strategy=k8s.apps.v1.DeploymentStrategyArgs(type='Recreate'),
                selector=k8s.meta.v1.LabelSelectorArgs(match_labels=dict(EXPORTER_LABELS)),
                template=k8s.core.v1.PodTemplateSpecArgs(
                    metadata=k8s.meta.v1.ObjectMetaArgs(labels=dict(EXPORTER_LABELS)),
                    spec=self._exporter_pod(held, image=exporter),
                ),
            ),
            opts=self.child_opts(),
        )
        scraped(f'{name}-metrics', METRICS, namespace=namespace, opts=self.child_opts())

        self.register_outputs({})

    def _exporter_pod(self, held: Constraints, *, image: ImagePin) -> k8s.core.v1.PodSpecArgs:
        return k8s.core.v1.PodSpecArgs(
            automount_service_account_token=False,
            **held.pod_fields(),
            # The client's user and group, which own the log it reads.
            security_context=restricted_pod(USER, fs_group=USER),
            containers=[
                k8s.core.v1.ContainerArgs(
                    name='exporter',
                    image=str(image),
                    args=['--config', f'{_EXPORTER_CONFIG_DIRECTORY}/{_EXPORTER_CONFIG}'],
                    ports=[METRICS.container_port()],
                    resources=_EXPORTER_RESOURCES.requirements(),
                    security_context=restricted_container(),
                    volume_mounts=[
                        k8s.core.v1.VolumeMountArgs(
                            name='log', mount_path=f'{ROOT}/{_LOG}', sub_path=_LOG, read_only=True
                        ),
                        k8s.core.v1.VolumeMountArgs(
                            name='config', mount_path=_EXPORTER_CONFIG_DIRECTORY, read_only=True
                        ),
                    ],
                )
            ],
            volumes=[
                k8s.core.v1.VolumeArgs(
                    name='log',
                    persistent_volume_claim=k8s.core.v1.PersistentVolumeClaimVolumeSourceArgs(
                        claim_name=self.cache.claim.metadata.name, read_only=True
                    ),
                ),
                k8s.core.v1.VolumeArgs(
                    name='config',
                    config_map=k8s.core.v1.ConfigMapVolumeSourceArgs(name=self.exporter_config.metadata.name),
                ),
            ],
        )

    def _pod(self, row: Port, held: Constraints, *, image: ImagePin) -> k8s.core.v1.PodSpecArgs:
        return k8s.core.v1.PodSpecArgs(
            # It speaks to the network and its clients alone, and never to
            # Kubernetes.
            automount_service_account_token=False,
            **held.pod_fields(),
            termination_grace_period_seconds=_GRACE_SECONDS,
            # The login's file is the group's to read alone, and the claim's
            # root opens to the group alone.
            security_context=restricted_pod(USER, fs_group=USER),
            containers=[
                k8s.core.v1.ContainerArgs(
                    name=NAME,
                    image=str(image),
                    # The image's start script hands the client every directory
                    # and appends this to its arguments: the port it listens on,
                    # which its Services forward to unchanged.
                    env=[k8s.core.v1.EnvVarArgs(name='EXTRA_ARGS', value=f'--port={row.port}')],
                    ports=[k8s.core.v1.ContainerPortArgs(name=row.name, container_port=row.port, protocol='TCP')],
                    # An estimate, which the soak's end replaces with a
                    # reading on a control plane (cluster/migration.md §0 rule
                    # 7): the client's cache holds it to the node of the
                    # dedicated address, a control plane, two A1 cores
                    # (cluster/nodes.md §1.1). The legacy client ran into both
                    # of its limits: its CPU came in bursts the limit cut,
                    # throttled in every week of the window, and its working
                    # set rose to its memory limit. So its peaks show where
                    # those limits stood, not what it needs
                    # (declarative/workloads.md §1), and both limits go above
                    # them. The CPU limit holds a closed binary that serves
                    # the public beside etcd to one core's time of the node's
                    # two while the node has CPU to spare. Under contention
                    # what etcd and the API server keep is the control
                    # plane's reservation, by weight, whatever this limit is,
                    # and the client's share there follows its request
                    # (cluster/nodes.md §1.1). The requests are what the
                    # legacy client ran at (cluster/nodes.md §1.1), sized as
                    # §4.4 sizes a request: its 99th-percentile CPU, in cores
                    # of the homelab's i9, which are no cores of A1, and its
                    # mean working set.
                    resources=Resources(
                        Memory(request=320, limit=768),
                        Cpu(request=65, limit=1000),
                        Legacy(
                            declared='`hath/hath`: requests cpu 20m, memory 196Mi; limits cpu 200m, memory 512Mi',
                            working_set=512.0,
                            cpu=0.1997,
                            throttled=49.0,
                            # At least one: kube-state-metrics reads
                            # `OOMKilled` as one pod's last terminated reason,
                            # and the OOM events cAdvisor counts read 0.
                            kills=1,
                            node=LegacyNode.HOMELAB,
                            window='the 55 days to 2026-12-11, the retention of its store',
                            source="the legacy cluster's Prometheus, `mon/prometheus-prometheus`",
                        ),
                    ).requirements(),
                    # Fails on the signature alone; `!` turns a missing
                    # file's error into a pass.
                    liveness_probe=k8s.core.v1.ProbeArgs(
                        exec_=k8s.core.v1.ExecActionArgs(
                            command=['sh', '-c', f'! grep -q {shlex.quote(_START_FAILED)} {_LOG_ERR}']
                        ),
                        period_seconds=_PROBE_PERIOD_SECONDS,
                        timeout_seconds=_PROBE_TIMEOUT_SECONDS,
                        failure_threshold=_PROBE_FAILURES,
                    ),
                    security_context=restricted_container(),
                    volume_mounts=[
                        *(
                            k8s.core.v1.VolumeMountArgs(name='cache', mount_path=f'{ROOT}/{it}', sub_path=it)
                            for it in DIRECTORIES
                        ),
                        k8s.core.v1.VolumeMountArgs(
                            name='login', mount_path=LOGIN, sub_path=PORTED.keys[0], read_only=True
                        ),
                    ],
                )
            ],
            volumes=[
                k8s.core.v1.VolumeArgs(
                    name='cache',
                    persistent_volume_claim=k8s.core.v1.PersistentVolumeClaimVolumeSourceArgs(
                        claim_name=self.cache.claim.metadata.name
                    ),
                ),
                k8s.core.v1.VolumeArgs(
                    name='login',
                    secret=k8s.core.v1.SecretVolumeSourceArgs(secret_name=PORTED.name, default_mode=0o440),
                ),
            ],
        )
