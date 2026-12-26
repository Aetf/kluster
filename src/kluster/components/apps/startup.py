"""The application base's start order: a pod names what its start needs, and waits for it.

`starts_after` turns each need into an init container that ends once the need
answers at the address the server dials (declarative/workloads.md §1, Start).
It takes the need as the object that declares it, a `Database`, a `Store` or
the `SignInPortal`, so no call writes an address down.

**The need's own readiness decides.** A Service has an endpoint for a ready
pod alone, so its address takes a connection once a pod behind it passes its
readiness probe, and the wait adds no judgment of its own. A database's
read-write Service has none until its primary is up, and so none during a
recovery.

**The portal is ready when it serves its discovery document**, the first thing
a client reads of it. A connection would show nothing: a pod reaches the
issuer through a Gateway, whose proxy accepts one whether or not a portal is
behind it, and answers for an absent one with an error. The wait asks at the
issuer's own URL, so the pod's `issuer_aliases` lead it where they lead the
server, and it checks the certificate as the server does.

**An apply that rolls a need rolls it ahead of the pod that waits for it.** A
wait asks what answers now, which an apply about to replace it does not
change. So a `Store` and the `SignInPortal` carry the workload behind what the
server dials, and the wait is named after that workload. The name is read off
the resource, so whatever the pod is declared in depends on it, with nothing
more written (style/pulumi.md, "What one apply rolls, the program orders as
well"). The order is worth what the provider waits for: it ends the step of a
Deployment once the new pods are ready and no old one is counted
(pulumi-kubernetes' `checkReplicaSetStatus`,
`provider/pkg/await/deployment.go`, at v4.35.2). A `Database` names no
workload, and orders nothing in an apply, since the provider does not wait for
a `Cluster`.

**A wait has no deadline.** It ends when its need is ready, or with its pod.
Each attempt that fails logs why, so the log of a held pod's running wait
says whether the name did not resolve, the port refused, nothing answered or
the portal's answer was an error.

It runs at every start of a pod: an update's, a rebuild's, and the one after
its node restarts. A container the kubelet restarts inside a pod that lives on
waits for nothing, since init containers do not run again there.

The image is its own pin, `versions:image-start-wait`, whichever pod waits,
since an application's image need not hold a shell.
"""

from __future__ import annotations

from dataclasses import dataclass

import pulumi
import pulumi_kubernetes as k8s

from kluster.components.apps.database import Database
from kluster.conventions.sso import Issuer
from kluster.lib.k8s import Cpu, Estimate, Memory, Resources, restricted_container
from kluster.lib.versions import versions

__all__ = ('Need', 'SignInPortal', 'Store', 'starts_after')


@dataclass(frozen=True, kw_only=True)
class Store:
    """Another server in the application's namespace, its store above all: where its clients dial it, and what answers there."""

    service: k8s.core.v1.Service
    workload: k8s.apps.v1.Deployment
    """The Deployment whose pods `service` selects."""

    @property
    def host(self) -> pulumi.Output[str]:
        """The name a client dials, which its Service carries."""
        return self.service.metadata.name

    @property
    def port(self) -> pulumi.Output[str]:
        """The one port its Service serves, as text; a Service that serves any other number is refused."""

        def only(spec: k8s.core.v1.outputs.ServiceSpec) -> str:
            ports = list(spec.ports or ())
            if len(ports) != 1:
                raise ValueError(
                    f'a client dials one port, and the Service {self.service.pulumi_resource_name} serves {len(ports)}'
                )
            return str(ports[0].port)

        return self.service.spec.apply(only)


@dataclass(frozen=True, kw_only=True)
class SignInPortal:
    """The portal as a server that needs it at its start is handed it: the issuer it signs in at, and what answers there."""

    issuer: Issuer
    workload: k8s.apps.v1.Deployment
    """The portal's own Deployment."""


#: What a pod's start can need.
type Need = Database | Store | SignInPortal

#: The wait, over the attempt it is given as its arguments. The shell is the
#: container's process 1, which a TERM it has no handler for does not end, so
#: without the `trap` a held pod's deletion would last its whole grace period.
_WAIT = """trap 'exit 143' TERM; until "$@"; do sleep 1; done"""

#: One attempt: a connection, given two seconds and closed at once. BusyBox's
#: `nc` prints a refused connection only at the second `-v`.
_CONNECT = ('nc', '-z', '-vv', '-w', '2')

#: One attempt at a document, given five seconds: an answer of 400 or above
#: fails it, and the error alone is printed. `-q`, which `curl` reads only as
#: its first argument, keeps it from any configuration file.
_FETCH = ('curl', '-q', '--fail', '--silent', '--show-error', '--output', '/dev/null', '--max-time', '5')

#: Where an issuer serves its discovery document, under its URL (OpenID
#: Connect Discovery 1.0 §4).
_DISCOVERY = '/.well-known/openid-configuration'

#: What each wait asks for and is held to. The memory limit stops nothing the
#: wait does, and leaves the container runtime room to start it; the CPU limit
#: stops a loop that spins.
_RESOURCES = Resources(
    Memory(request=16, limit=64),
    Cpu(request=10, limit=100),
    Estimate(
        'no wait has run on this cluster. The figures bound one BusyBox shell and one connection or fetch a second'
    ),
)


def starts_after(*needs: Need) -> list[k8s.core.v1.ContainerArgs]:
    """The init containers that hold a pod until each of `needs` is ready.

    They go ahead of any init container of the pod's own. Each runs as the
    pod's user, which the pod therefore states as a number, and each is named
    `wait-` and the workload it waits for, or a `Database`'s Service. A pod
    that waits for the `SignInPortal` carries its issuer's `issuer_aliases`.
    """
    return [_wait(need) for need in needs]


def _wait(need: Need) -> k8s.core.v1.ContainerArgs:
    behind: pulumi.Input[str]
    attempt: list[pulumi.Input[str]]
    match need:
        case Database():
            behind = need.host
            attempt = [*_CONNECT, need.host, str(need.port)]
        case Store():
            behind = need.workload.metadata.name
            attempt = [*_CONNECT, need.host, need.port]
        case SignInPortal():
            behind = need.workload.metadata.name
            attempt = [*_FETCH, f'{need.issuer.url.rstrip("/")}{_DISCOVERY}']
    return k8s.core.v1.ContainerArgs(
        # Read off the need's workload, the name makes what the pod is declared in depend on that workload.
        name=pulumi.Output.concat('wait-', behind),
        image=str(versions.image['start-wait']),
        command=['/bin/sh', '-c', _WAIT, 'wait', *attempt],
        resources=_RESOURCES.requirements(),
        security_context=restricted_container(),
    )
