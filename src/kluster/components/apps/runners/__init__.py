"""The neighboring project's CI runners, a scale set of GitHub's on the worker (rfc-011 §4.5).

The set is GitHub's chart of one (`gha-runner-scale-set`). Its controller, which
`k8s-base` declares (`kluster.components.actions_runners`), registers it at the
project's repository and keeps one listener for it, a pod of the controller's
own namespace that waits at GitHub for jobs. Each job gets a pod of its own,
which takes the one job and ends. None stands while no job waits, and a job
that finds `MAX_RUNNERS` at work waits in GitHub's queue.

**A runner's pod is root in a user namespace of its own**, since a job builds
and runs containers with `podman` inside it. That takes the capabilities of
`RUNNER_CAPABILITIES`, inside that namespace, and an unmasked `/proc`, which
the API server admits to such a pod alone. Its seccomp profile is this
repository's (`components.talos.RUNNER_SECCOMP`). The runtime's default closes
`pivot_root`, as an operation of the node's root, and the key service, since
keys have no namespace of their own. `podman` and a sandbox inside a job need
both, and in a pod with users of its own the one moves the root of the job's
own mounts, and the keys are of users that no other pod has. The namespace is
`privileged` for those capabilities, and a policy refuses there the rest of
what `baseline` refuses (`kluster.components.actions_runners.admission`). A
job is trusted as threat-model.md §2.11 says.

**It runs on the worker, at no priority.** The worker alone admits a pod in a
user namespace. A pod so held takes the held priority elsewhere, and a runner
takes none: with it, a job could evict an application from the worker, and
without it a runner that finds no room waits, and a held application that needs
the room takes a runner's. For CPU it yields to them by its request, which is
a fraction of what a job uses (`_RUNNER`).

**Everything a job writes in bulk is on one volume**, made with the pod and
deleted with it, of the class `local`: the checkout, `podman`'s images, both
temporary directories and root's home, where a job installs its toolchains. It
counts in the worker's pool at `SCRATCH_GIB` whatever a job writes
(`conventions.HOMELAB_POOL_DISK_GIB`).

**A drain of the worker cancels the jobs that run on it.** The kubelet's stop
reaches the runner's script, which has the runner cancel its job, and whatever
is left 30 seconds later is killed (`run.sh` at the pinned release, whose image
sets `RUNNER_MANUALLY_TRAP_SIG`). A person runs the job again. A job that waits
is served once the worker is back. There is no disruption budget: one that kept
a running job would hold the drain of the worker's windows (operations.md §3.2)
until the longest job ended, for work that can be run again.

**The set is replaced whenever its chart moves** (`replace_with_the_chart`),
and it is deleted before its registration's Secret, which the controller
deregisters it with.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Mapping
from typing import Any, cast

import pulumi
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.components.actions_runners.admission import RUNNER_CAPABILITIES, RUNNER_SECCOMP
from kluster.components.monitoring.operator_objects import operator_object
from kluster.components.monitoring.rules import (
    RUNNER_CREATED,
    RUNNER_PHASE_LABEL,
    AlertRule,
    RuleGroup,
    chinese,
    rule_group_spec,
)
from kluster.conventions.alert import Citation, Tier
from kluster.conventions.sealed import RUNNER_REGISTRATION
from kluster.lib.install_order import DEPENDS_ON
from kluster.lib.k8s import (
    ApplicationNamespace,
    Ciphertext,
    Cpu,
    Estimate,
    Legacy,
    LegacyNode,
    LooserLevel,
    Memory,
    PodSecurity,
    Resources,
    application_namespace,
    at_home,
    helm_chart,
    sealed_value,
)
from kluster.lib.monitoring.jobs import KUBE_STATE_METRICS_JOB, bridged
from kluster.lib.monitoring.readings import series
from kluster.lib.versions import ChartPin, ImagePin
from putils import Component

__all__ = (
    'LISTENER_AWAY',
    'MAX_RUNNERS',
    'NAME',
    'NOT_STARTING',
    'REPOSITORY',
    'SCALE_SET',
    'Runners',
    'chart_values',
)

#: The application's name, and its rule group's.
NAME = 'runners'

#: The repository whose jobs the runners take.
REPOSITORY = 'https://github.com/Aetf/teahouse'

#: The set's name, which is the label its repository's workflows name in
#: `runs-on`. GitHub holds one registration for a name there, whichever
#: cluster's controller asks for it: a second controller is given the first
#: one's (`createRunnerScaleSet` in
#: `controllers/actions.github.com/autoscalingrunnerset_controller.go`,
#: 0.15.1), and the first to delete its own set takes it from both.
SCALE_SET = 'kluster-runner-set'

#: The most jobs at once, which is what the worker's pool has room for beside
#: the household: its size counts each claim, each backed claim once more for a
#: backup or a restore, and the scratch of this many runners
#: (`conventions.HOMELAB_POOL_DISK_GIB`, cluster/storage.md §3.4). A third
#: would take the room a backup or a restore waits for until the job ended. At
#: their limits the two are half of the worker's CPUs and 12 of its GiB.
MAX_RUNNERS = 2

#: A runner's scratch, in GiB, which the volume holds a job to, uncompressed.
#: The project's integration job, the largest read, had filled its 20 GiB before
#: its build was done. This is twice that, and no reading of a whole job.
SCRATCH_GIB = 40

#: The longest a job of the deploy chain waits for a set to go: the jobs that
#: run on it end first. Under the two hours the chain gives one `up`
#: (`deploy.yml`), so that it is the resource that fails and not the run.
_DELETION = '90m'

#: The CPU request is a job's weight against the household's pods where the
#: worker is full, and not what a job uses, which is all of its limit: two
#: together weigh about a third of what the household's pods do, so those come
#: first and a job takes what they leave (cluster/nodes.md §4.2). It bounds no
#: job while the worker has CPU idle, and it does not bound how many run, which
#: `MAX_RUNNERS` does.
_RUNNER = Resources(
    Memory(request=2048, limit=6144),
    Cpu(request=500, limit=4000),
    Estimate(
        "but for the CPU request, the runners' figures on the legacy cluster, kept because the project's own time "
        'limits were read under them. Over the seven days to 2026-12-25 07:55Z one runner there peaked at 2.4 GiB of '
        'its own memory, 5.7 GiB with its page cache, and at all of its 4 CPUs, and no reading says how much of its '
        "time was throttled. On the worker one build of the project's image peaked at 5.6 GiB, page cache included"
    ),
)

_LISTENER = Resources(
    Memory(request=20, limit=128),
    Cpu(request=10, limit=200),
    Legacy(
        declared='its container `listener`, of 0.14.2: no requests, no limits',
        working_set=55.0,
        cpu=0.0006,
        throttled=None,
        # It has no memory limit to be killed at.
        kills=0,
        node=LegacyNode.HOMELAB,
        window='the seven days to 2026-12-25 07:55Z, of which 125 hours hold samples',
        source="an archive of the legacy cluster's Prometheus",
    ),
)

#: Where a runner may run. Its priority is left out (the module's docstring).
CONSTRAINTS = at_home('runs in a user namespace of its own, which the worker alone admits (declarative/physical.md §2)')

#: The scratch volume, by the name the chart looks for: it puts an `emptyDir`
#: at the runner's work directory where no volume has it.
_SCRATCH = 'work'

#: Each directory a job writes to in bulk, and the scratch volume's directory
#: there. `podman`'s store does not stack on the container's own root
#: filesystem, and it keeps its build caches in `/var/tmp`.
_MOUNTS = {
    '/home/runner/_work': 'work',
    '/var/lib/containers': 'containers',
    '/var/tmp': 'var-tmp',
    '/tmp': 'tmp',
    '/root': 'home',
}

#: The kubelet makes a volume's directory at 0755. `apt-get` fetches as a user
#: of its own, which writes to `/tmp`, so both are opened as the image's own
#: are. Then the runner's script takes the shell's place, so that the kubelet's
#: stop reaches it.
_START = 'chmod 1777 /tmp /var/tmp && exec /home/runner/run.sh'


def _runner(image: ImagePin) -> dict[str, object]:
    """The runner's container."""
    return {
        'name': 'runner',
        'image': str(image),
        'command': ['/bin/sh', '-c', _START],
        # `cargo` counts the worker's CPUs, and not those of its limit.
        'env': [{'name': 'CARGO_BUILD_JOBS', 'value': str(_RUNNER.cpu.limit // 1000)}],
        'resources': _RUNNER.rendered(),
        'securityContext': {
            'runAsUser': 0,
            'procMount': 'Unmasked',
            'seccompProfile': {'type': 'Localhost', 'localhostProfile': RUNNER_SECCOMP},
            'capabilities': {'add': list(RUNNER_CAPABILITIES)},
        },
        'volumeMounts': [
            {'name': _SCRATCH, 'mountPath': path, 'subPath': directory} for path, directory in _MOUNTS.items()
        ],
    }


def _scratch() -> dict[str, object]:
    return {
        'name': _SCRATCH,
        'ephemeral': {
            'volumeClaimTemplate': {
                'spec': {
                    'accessModes': ['ReadWriteOnce'],
                    'storageClassName': conventions.SC_LOCAL,
                    'resources': {'requests': {'storage': f'{SCRATCH_GIB}Gi'}},
                }
            }
        },
    }


def _listener() -> dict[str, object]:
    """The listener's pod, which the controller starts in its own namespace, at `restricted`, and gives none of this itself."""
    return {
        'spec': {
            'securityContext': {'runAsNonRoot': True, 'seccompProfile': {'type': 'RuntimeDefault'}},
            'containers': [
                {
                    'name': 'listener',
                    'securityContext': {
                        'allowPrivilegeEscalation': False,
                        'capabilities': {'drop': ['ALL']},
                        'readOnlyRootFilesystem': True,
                    },
                    'resources': _LISTENER.rendered(),
                }
            ],
        }
    }


def _behind_its_rights() -> str:
    """The set's order against the rest of its chart: created after the account, the role and the binding, and deleted before them.

    The controller holds its rights in this namespace by that role and that
    binding, and needs them to take a set away: without them the set's
    deletion never ends. The order every chart is installed in
    (`kluster.lib.install_order`) sees no pods in a set, so it orders nothing
    here. A name the chart does not render is refused as it renders.
    """
    prefix = f'{SCALE_SET}-gha-rs'
    in_the_namespace = f'namespaces/{conventions.RUNNERS_NAMESPACE}'
    rbac = f'rbac.authorization.k8s.io/{in_the_namespace}'
    return ','.join(
        (
            f'/{in_the_namespace}/ServiceAccount/{prefix}-no-permission',
            f'{rbac}/Role/{prefix}-manager',
            f'{rbac}/RoleBinding/{prefix}-manager',
        )
    )


def chart_values(image: ImagePin) -> dict[str, object]:
    """The chart's values: the set, its registration's Secret by name, its listener and its runner."""
    placement = CONSTRAINTS.pod_fields_json()
    del placement['priorityClassName']
    return {
        'githubConfigUrl': REPOSITORY,
        'githubConfigSecret': RUNNER_REGISTRATION.name,
        'runnerScaleSetName': SCALE_SET,
        # A runner kept ready for no job would raise `NOT_STARTING`.
        'minRunners': 0,
        'maxRunners': MAX_RUNNERS,
        # Unnamed, the chart looks for the controller in the cluster as it
        # renders.
        'controllerServiceAccount': {
            'name': conventions.RUNNER_CONTROLLER,
            'namespace': conventions.RUNNER_CONTROLLER_NAMESPACE,
        },
        'resourceMeta': {'autoscalingRunnerSet': {'annotations': {DEPENDS_ON: _behind_its_rights()}}},
        'listenerTemplate': _listener(),
        'template': {
            'spec': {
                **placement,
                'hostUsers': False,
                'automountServiceAccountToken': False,
                'containers': [_runner(image)],
                'volumes': [_scratch()],
            }
        },
    }


def replace_with_the_chart(args: pulumi.ResourceTransformArgs) -> pulumi.ResourceTransformResult | None:
    """The transform the chart is installed with: the set is replaced, deleted first, when its labels change.

    The controller deletes a set whose release label is of another minor than
    its own (cluster-infra.md §1, item 15), so by the time `apps` moves the
    label the set may be gone or going. An update of an object that is gone
    fails, and one of an object being deleted is lost with it. A replacement
    comes through both: it waits for a deletion under way, and then creates.
    Its labels are the chart's own, its release's among them, so they change
    with the chart and with nothing else. Every other object the chart renders
    passes through unchanged.
    """
    # Whatever version the chart renders it at.
    if not re.fullmatch(r'kubernetes:actions\.github\.com/\w+:AutoscalingRunnerSet', args.type_):
        return None
    replaced = pulumi.ResourceOptions(
        replace_on_changes=['metadata.labels'],
        delete_before_replace=True,
        custom_timeouts=pulumi.CustomTimeouts(delete=_DELETION),
    )
    return pulumi.ResourceTransformResult(props=args.props, opts=pulumi.ResourceOptions.merge(args.opts, replaced))


#: The finalizer the chart puts on the account, the role and the binding it
#: renders beside the set.
_CLEANUP_PROTECTION = 'actions.github.com/cleanup-protection'


def unguarded(args: pulumi.ResourceTransformArgs) -> pulumi.ResourceTransformResult | None:
    """The other transform the chart is installed with: its account, role and binding are declared without their finalizer.

    The finalizer keeps them while the set stands, for an uninstall by Helm,
    which deletes the set beside them. Here the set is deleted before them
    (`_behind_its_rights`). The controller takes the finalizer off as a set goes
    (`removeFinalizersFromDependentResources`), so after the first replacement
    the three would differ from their declaration, and the drift check would
    report each of them every week (framework/ci.md §3).
    """
    metadata = args.props.get('metadata')
    if not isinstance(metadata, Mapping):
        return None
    held = cast('Mapping[str, Any]', metadata)
    if _CLEANUP_PROTECTION not in (held.get('finalizers') or ()):
        return None
    kept = {key: value for key, value in held.items() if key != 'finalizers'}
    if others := [it for it in held['finalizers'] if it != _CLEANUP_PROTECTION]:
        kept['finalizers'] = others
    return pulumi.ResourceTransformResult(props={**args.props, 'metadata': kept}, opts=args.opts)


#: Over how long the listener's presence is read, and how long it has been away
#: by then before the alert fires: together 15 minutes after it goes.
_LISTENER_WINDOW = dt.timedelta(minutes=10)
_LISTENER_PENDING = dt.timedelta(minutes=10)


def _listener_away() -> str:
    """The share of the window's readings in which no listener ran, where it is over half.

    The controller deletes the listener's pod when it stops one, so its
    absence is no series rather than a 0, and it starts another for one that
    ends, so a listener GitHub refuses runs for a few seconds again and again.
    So what is counted is each reading of the window in which it ran, against
    the readings kube-state-metrics answered. Where that answered none, the
    scrape's own alert says so and this holds nothing.
    """
    over = conventions.duration(_LISTENER_WINDOW)
    ran = series(
        'kube_pod_container_status_running',
        f'namespace="{conventions.RUNNER_CONTROLLER_NAMESPACE}"',
        f'pod=~"{SCALE_SET}-.+"',
        'container="listener"',
        job=KUBE_STATE_METRICS_JOB,
    )
    read = f'sum(sum_over_time({series("up", job=KUBE_STATE_METRICS_JOB)}[{over}]))'
    return f'1 - (sum(sum_over_time({ran}[{over}])) or vector(0)) / ({read} > 0) > 0.5'


#: That no listener runs, so no job is served. Nothing fails to say so: each
#: job waits in GitHub's queue.
LISTENER_AWAY = AlertRule(
    alert='RunnersListenerAway',
    expr=_listener_away(),
    tier=Tier.ROUTINE,
    subject=None,
    title='CI runner 不接任务',
    meaning='邻居项目的 CI 任务都在 GitHub 上排队，没有 runner 会来接。',
    first_step='看 runner 组的状态是不是 Outdated。',
    reading='最近 10 分钟里 {{ $value | humanizePercentage }} 的时间没有监听进程',
    playbook=Citation('docs/operations.md', '13.10'),
    pending=_LISTENER_PENDING,
)


def _none_runs() -> str:
    """Holds while a runner stands and none has a job running.

    A runner is made for a job that waits and leaves with it, but for a
    refused one, which stands until it is deleted or the template changes. The
    phase `Running` is a runner that has its job (`EphemeralRunnerStatus` in
    `apis/actions.github.com/v1alpha1/ephemeralrunner_types.go`, 0.15.1). Every
    runner has a series, one with no phase among them, so there is none only
    where no runner stands, or where kube-state-metrics answers nothing or may
    not list them. A gap in its answers is read across (`bridged`), and past
    one `ScrapeTargetDown` reports that it answers nothing.
    """
    in_the_namespace = f'namespace="{conventions.RUNNERS_NAMESPACE}"'
    stands = series(RUNNER_CREATED, in_the_namespace, job=KUBE_STATE_METRICS_JOB)
    runs = series(RUNNER_CREATED, in_the_namespace, f'{RUNNER_PHASE_LABEL}="Running"', job=KUBE_STATE_METRICS_JOB)
    return f'count({bridged(stands)}) unless count({bridged(runs)})'


#: How long runners have stood with no job running before the alert fires. It
#: has to outlast a healthy start, whose longest is the first after a move of
#: the image, which waits for the worker to pull it.
_START_PENDING = dt.timedelta(minutes=15)

#: That jobs wait and no runner gets to run one, whatever keeps it from that.
#: The controller does not say so of either way a runner fails
#: (`controllers/actions.github.com/ephemeralrunner_controller.go`, 0.15.1). One
#: whose pod the API server refuses is `Failed` at once, is tried no more, and
#: stands as the runner of a waiting job, whatever became of the job, until the
#: template changes or somebody deletes it. One whose container ends with an error is tried six times over some
#: three minutes, deleted and made anew, without end, and is never `Failed`.
#: So the phase that is read is the one a runner has with a job. With every
#: place taken by a job at work, one that waits behind them raises nothing.
NOT_STARTING = AlertRule(
    alert='RunnersNotStarting',
    expr=_none_runs(),
    tier=Tier.ROUTINE,
    subject=None,
    title='CI runner 起不来',
    meaning=f'邻居项目的 CI 任务等不到 runner：{chinese(_START_PENDING)}里没有一个跑起任务来。',
    first_step='看 runner 和它们的 pod 停在哪一步。',
    reading=None,
    playbook=Citation('docs/operations.md', '13.10'),
    pending=_START_PENDING,
)


class Runners(Component, pulumi_type='kluster:apps:Runners'):
    """The runners' namespace, their registration, their scale set and the alerts on it.

    `chart` is the pin of the set's chart, of the minor the controller's is
    (`versions/k8s-base.yaml`), `image` the one the runners run, and
    `registration` the ciphertext of the credential the set is registered
    with. The Kubernetes provider arrives in `opts`.
    """

    namespace: ApplicationNamespace
    chart: k8s.helm.v4.Chart

    def __init__(
        self,
        name: str,
        *,
        chart: ChartPin,
        image: ImagePin,
        registration: Ciphertext,
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        super().__init__(name, opts=opts)

        self.namespace = application_namespace(
            f'{name}-namespace',
            name=conventions.RUNNERS_NAMESPACE,
            looser=LooserLevel(
                level=PodSecurity.PRIVILEGED,
                reason='a job runs `podman`, whose capabilities `baseline` refuses even in a user namespace of the '
                "pod's own; the policy `runner-pods` refuses here the rest of what `baseline` refuses",
            ),
            opts=self.child_opts(),
        )
        secret = sealed_value(
            f'{name}-registration',
            RUNNER_REGISTRATION,
            ciphertext=registration,
            opts=self.child_opts(depends_on=[self.namespace.namespace]),
        )
        self.chart = helm_chart(
            name,
            pin=chart,
            namespace=self.namespace.namespace.metadata.name,
            values=chart_values(image),
            opts=pulumi.ResourceOptions.merge(
                # A set takes jobs as soon as it is registered, so what holds its pods is there first.
                self.child_opts(depends_on=[secret, self.namespace.default_deny, self.namespace.egress_block]),
                pulumi.ResourceOptions(transforms=[replace_with_the_chart, unguarded]),
            ),
        )
        _ = operator_object(
            f'{name}-rules',
            kind='VMRule',
            metadata=k8s.meta.v1.ObjectMetaArgs(name=NAME, namespace=self.namespace.namespace.metadata.name),
            spec={'groups': [rule_group_spec(RuleGroup(NAME, (LISTENER_AWAY, NOT_STARTING)))]},
            opts=self.child_opts(),
        )

        self.register_outputs({})
