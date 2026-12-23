"""The application base's start order: a pod names what its start needs, and waits for it.

`starts_after` turns each need into an init container that ends once the need
takes a connection at the address the server dials (declarative/workloads.md
§1, Start). It takes the need as the object that declares it, a `Database` or
the `Service` of a store, so no call writes an address down.

**The need's own readiness decides.** A Service has an endpoint for a ready
pod alone, so its address takes a connection once a pod behind it passes its
readiness probe, and the wait adds no judgment of its own. A database's
read-write Service has none until its primary is up, and so none during a
recovery.

**A wait has no deadline.** It ends when its need is ready, or with its pod.
Each attempt that fails logs why, so the log of a held pod's running wait
says whether the name did not resolve, the port refused or nothing answered.

It runs at every start of a pod: an update's, a rebuild's, and the one after
its node restarts. A container the kubelet restarts inside a pod that lives on
waits for nothing, since init containers do not run again there.

The image is its own pin, `versions:image-start-wait`, whichever pod waits,
since an application's image need not hold a shell.
"""

from __future__ import annotations

import pulumi
import pulumi_kubernetes as k8s

from kluster.components.apps.database import Database
from kluster.lib.k8s import Cpu, Estimate, Memory, Resources, restricted_container
from kluster.lib.versions import versions

__all__ = ('Need', 'service_port', 'starts_after')

#: What a pod's start can need: a database, or a store in the application's
#: namespace by its Service.
type Need = Database | k8s.core.v1.Service

#: The wait, over the attempt it is given as its arguments. The shell is the
#: container's process 1, which a TERM it has no handler for does not end, so
#: without the `trap` a held pod's deletion would last its whole grace period.
_WAIT = """trap 'exit 143' TERM; until "$@"; do sleep 1; done"""

#: One attempt: a connection, given two seconds and closed at once. BusyBox's
#: `nc` prints a refused connection only at the second `-v`.
_CONNECT = ('nc', '-z', '-vv', '-w', '2')

#: What each wait asks for and is held to. The memory limit stops nothing the
#: wait does, and leaves the container runtime room to start it; the CPU limit
#: stops a loop that spins.
_RESOURCES = Resources(
    Memory(request=16, limit=64),
    Cpu(request=10, limit=100),
    Estimate('no wait has run on this cluster. The figures bound one BusyBox shell and one connection a second'),
)


def service_port(service: k8s.core.v1.Service) -> pulumi.Output[str]:
    """The one port `service` serves, as text; a Service that serves any other number is refused."""

    def only(spec: k8s.core.v1.outputs.ServiceSpec) -> str:
        ports = list(spec.ports or ())
        if len(ports) != 1:
            raise ValueError(
                f'a wait dials one port, and the Service {service.pulumi_resource_name} serves {len(ports)}'
            )
        return str(ports[0].port)

    return service.spec.apply(only)


def starts_after(*needs: Need) -> list[k8s.core.v1.ContainerArgs]:
    """The init containers that hold a pod until each of `needs` takes a connection.

    They go ahead of any init container of the pod's own. Each runs as the
    pod's user, which the pod therefore states as a number, and each is named
    `wait-` and the Service it waits for.
    """
    return [_wait(need) for need in needs]


def _wait(need: Need) -> k8s.core.v1.ContainerArgs:
    host: pulumi.Input[str]
    port: pulumi.Input[str]
    match need:
        case Database():
            host, port = need.host, str(need.port)
        case k8s.core.v1.Service():
            host, port = need.metadata.name, service_port(need)
    return k8s.core.v1.ContainerArgs(
        name=pulumi.Output.concat('wait-', host),
        image=str(versions.image['start-wait']),
        command=['/bin/sh', '-c', _WAIT, 'wait', *_CONNECT, host, port],
        resources=_RESOURCES.requirements(),
        security_context=restricted_container(),
    )
