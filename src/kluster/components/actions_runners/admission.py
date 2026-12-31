"""What a pod of the runners' namespace may be: what `baseline` admits, and beside it what the runner needs.

The runner's pod adds capabilities that `baseline` refuses, so its namespace
is `privileged` (`components.apps.runners`), a level that refuses nothing. The
runner needs of that level its capabilities alone, inside a user namespace of
its own, and `runner_pods` refuses there the rest of what `baseline` refuses,
and every volume but the runner's kind. So a holder of the controller's token, which creates pods in that
namespace, gets from it what a job has, and no node (threat-model.md §2.5).

It is declared beside the controller because a policy is cluster-scoped
(declarative/workloads.md §1).
"""

from __future__ import annotations

import json

import pulumi
import pulumi_kubernetes as k8s

from kluster import conventions

__all__ = ('POLICY', 'RUNNER_CAPABILITIES', 'RUNNER_SECCOMP', 'runner_pods')

#: The name of the policy and of its one binding, which a refusal carries.
POLICY = 'runner-pods'

#: The capabilities the runner's container adds. Each is held in the pod's own
#: user namespace, so it reaches what that namespace owns and nothing of the
#: node's. `SYS_ADMIN` is for the mounts and namespaces `podman` makes for each
#: container, and with `MKNOD` and `SYS_CHROOT` for the container's root;
#: `NET_ADMIN` and `NET_RAW` are for the networks it makes; `SYS_PTRACE` is for
#: `podman exec`, `podman cp` and a health check in a container whose first
#: process is another user's (`docker/actions-runner.Containerfile`).
RUNNER_CAPABILITIES = ('SYS_ADMIN', 'NET_ADMIN', 'NET_RAW', 'MKNOD', 'SYS_CHROOT', 'SYS_PTRACE')

#: The seccomp profile the runner's container names, by its path under the
#: kubelet's `seccomp` directory. Talos puts the ones it writes in `profiles`
#: there. `components.talos.RUNNER_SECCOMP` is what it holds.
RUNNER_SECCOMP = f'profiles/{conventions.RUNNER_SECCOMP_PROFILE}'

#: What a pod's containers are read from: each list of them, the ephemeral ones
#: `kubectl debug` adds included.
_CONTAINERS = ' + '.join(
    ('object.spec.containers', *(f'object.spec.?{it}.orValue([])' for it in ('initContainers', 'ephemeralContainers')))
)


def _each(condition: str) -> str:
    return f'variables.containers.all(c, {condition})'


def _known_seccomp(holder: str) -> str:
    profile = f'{holder}.?securityContext.?seccompProfile'
    return (
        f"({profile}.?type.orValue('RuntimeDefault') == 'RuntimeDefault' || "
        f"{profile}.?localhostProfile.orValue('') == '{RUNNER_SECCOMP}')"
    )


def _no_profile_of_its_own(holder: str) -> str:
    fields = ('seLinuxOptions', 'appArmorProfile')
    return ' && '.join(f'!{holder}.?securityContext.?{it}.hasValue()' for it in fields)


#: That a probe or a hook, `it`, asks the pod itself.
_NAMES_NO_HOST = ' && '.join(f"it.?{way}.?host.orValue('') == ''" for way in ('httpGet', 'tcpSocket'))

#: What every pod there holds to, each with what a refusal says. An
#: expression reads a field that is absent as its default in the API.
_VALIDATIONS: tuple[tuple[str, str], ...] = (
    ('object.spec.?hostUsers.orValue(true) == false', 'the pod has a user namespace of its own (`hostUsers: false`)'),
    # The API server refuses such a pod the host's processes and shared memory
    # by itself. The host's network it refuses until Kubernetes turns the gate
    # `UserNamespacesHostNetworkSupport` on, off at v1.36.3.
    ('!object.spec.?hostNetwork.orValue(false)', "the pod is not in the host's network"),
    (_each('!c.?securityContext.?privileged.orValue(false)'), 'no container is privileged'),
    (
        _each(f'c.?securityContext.?capabilities.?add.orValue([]).all(it, it in {json.dumps(RUNNER_CAPABILITIES)})'),
        f'a container adds none but the capabilities {", ".join(RUNNER_CAPABILITIES)}',
    ),
    (
        f'{_known_seccomp("object.spec")} && {_each(_known_seccomp("c"))}',
        "every container runs under the runtime's default seccomp profile or the runners' own",
    ),
    (_each('c.?ports.orValue([]).all(it, it.?hostPort.orValue(0) == 0)'), 'no container takes a port of the host'),
    # The kubelet makes a probe's and a hook's request from the node's own
    # network, which no policy on the pod's egress holds.
    (
        _each(
            f'[{", ".join(f"c.?{it}" for it in ("livenessProbe", "readinessProbe", "startupProbe"))}]'
            f'.all(it, {_NAMES_NO_HOST}) && '
            f'[{", ".join(f"c.?lifecycle.?{it}" for it in ("postStart", "preStop"))}].all(it, {_NAMES_NO_HOST})'
        ),
        'no probe and no lifecycle hook names a host',
    ),
    ('object.spec.?securityContext.?sysctls.orValue([]).size() == 0', 'the pod sets no sysctl'),
    (
        f'{_no_profile_of_its_own("object.spec")} && {_each(_no_profile_of_its_own("c"))}',
        'nothing names an SELinux label or an AppArmor profile',
    ),
    # A volume has one source, so one with this source has no other: no path of
    # the host, no NFS export, no claim or Secret of another use.
    (
        'object.spec.?volumes.orValue([]).all(it, has(it.ephemeral) && '
        f"it.ephemeral.volumeClaimTemplate.spec.?storageClassName.orValue('') == '{conventions.SC_LOCAL}')",
        f'every volume is an ephemeral one of the class `{conventions.SC_LOCAL}`',
    ),
)


def runner_pods(resource_name: str, *, opts: pulumi.ResourceOptions | None = None) -> None:
    """The policy on every pod of the runners' namespace, whoever creates or changes it, and its binding.

    It judges a pod's creation, its update, and the ephemeral containers added
    to it. **It fails closed**: an expression that cannot be evaluated refuses
    the pod. The refusal reaches the runners alone, since the policy matches
    no other namespace, and jobs then wait in GitHub's queue.
    """
    a = k8s.admissionregistration.v1
    policy = a.ValidatingAdmissionPolicy(
        resource_name,
        metadata=k8s.meta.v1.ObjectMetaArgs(name=POLICY),
        spec=a.ValidatingAdmissionPolicySpecArgs(
            failure_policy='Fail',
            match_constraints=a.MatchResourcesArgs(
                # The API server writes this label on every namespace and
                # refuses another value of it.
                namespace_selector=k8s.meta.v1.LabelSelectorArgs(
                    match_labels={'kubernetes.io/metadata.name': conventions.RUNNERS_NAMESPACE}
                ),
                resource_rules=[
                    a.NamedRuleWithOperationsArgs(
                        api_groups=[''],
                        api_versions=['v1'],
                        operations=['CREATE', 'UPDATE'],
                        resources=['pods', 'pods/ephemeralcontainers'],
                    )
                ],
            ),
            variables=[a.VariableArgs(name='containers', expression=_CONTAINERS)],
            validations=[
                a.ValidationArgs(
                    expression=expression, message=f'in `{conventions.RUNNERS_NAMESPACE}`, {held}', reason='Forbidden'
                )
                for expression, held in _VALIDATIONS
            ],
        ),
        opts=opts,
    )
    _ = a.ValidatingAdmissionPolicyBinding(
        resource_name,
        metadata=k8s.meta.v1.ObjectMetaArgs(name=POLICY),
        spec=a.ValidatingAdmissionPolicyBindingSpecArgs(policy_name=POLICY, validation_actions=['Deny']),
        opts=pulumi.ResourceOptions.merge(opts, pulumi.ResourceOptions(depends_on=[policy])),
    )
