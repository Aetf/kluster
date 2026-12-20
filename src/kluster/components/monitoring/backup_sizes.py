"""How many files each backed claim's last copy read: the reader that serves it, what it reaches, and its scrape.

**A layer of its own** (style/README.md, "A workaround for an upstream defect
is a layer of its own"): VolSync publishes nothing of what a copy read, as a
metric or as a status field, so a reader turns the text its status does hold
into series (`backup_size_reader`).

-   **Interface**: the series the rules would read if VolSync published the
    files a copy read, `backup_size_reader.FILES`, and its `UNREAD`, under
    `EXPORTS`. The rules read nothing else of the layer (`rules`).
-   **Boundary**: what removing the layer removes:
    -   this module and `backup_size_reader`;
    -   the reader's image pin, `versions:image-backup-sizes`, the
        `backup_sizes_image` argument `Monitoring` takes, and the line of
        `stacks/k8s_base.py` that passes it;
    -   where `Monitoring` declares the reader, `Monitoring._backup_sizes`
        and its scrape, `backup_sizes_scrape`;
    -   its row of `memory.CONTAINERS`, `memory.BACKUP_SIZES`, and its
        `ScrapeJob` row in `scrape_jobs`;
    -   the live half of its tripwire, `rules.BACKUP_FILES_UNREAD` over
        `rules.CLAIM_UNREAD`, with its entry in operations.md §12.1 and
        its name in the rows of operations.md §5;
    -   its tests: `tests/test_backup_sizes.py`, the cases of the reader's
        declaration in `tests/test_monitoring.py`, and the unread cases in
        `tests/test_alert_evaluation.py`.

    `rules.BACKUP_EMPTY` stays, over what VolSync publishes, and so does the
    annotation it passes over, `conventions.MAY_BE_EMPTY`.
-   **Removal condition**: a VolSync release publishes the files of a
    source's last copy in a status field or a metric. The name the rule
    reads then changes, and this layer goes whole.
-   **Tripwire**: `tests/test_backup_sizes.py` runs the pinned mover image's
    own script, `/mover-restic/entry.sh backup`, into a local repository,
    over an empty directory and over a directory of known files, and holds
    the reader's reading of that output to the directory. It goes red when
    the script or restic moves the lines the reader reads. VolSync's filter
    of the mover's log into the status is the one part no test runs, and
    `BackupFilesUnread` reads it live.

**The reader is a Deployment in the monitoring namespace**, one free pod,
running the program from an immutable ConfigMap (`PROGRAM`) in the `oci-sdk`
image under a pin of its own, with the interpreter alone: the image carries
the interpreter line `.python-version` names, and the program needs nothing
else of it. It runs as `READER_USER` on a read-only root, with no capability.

**What it reaches** is the least that serves it:

-   Its service account's one grant, a `ClusterRole` that lists
    `replicationsources.volsync.backube`, the objects kube-state-metrics
    already reads, in every namespace, and no Secret (`role_rules`).
-   A policy of its own (`policy_spec`): out, the API server alone, at its
    port; in, the scraper alone, at the reader's port.

**Its scrape** keeps the labels it serves over the target's, since its
`namespace` is the source's and not the monitoring namespace, and states its
job (`SCRAPE_ENDPOINT`), so `ScrapeTargetDown` watches it like any job an
alert reads.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pulumi
import pulumi_crds as crds
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.components.monitoring import backup_size_reader, memory
from kluster.lib import templates
from kluster.lib.k8s import UNCONSTRAINED, restricted_container, restricted_pod
from kluster.lib.versions import ImagePin

__all__ = (
    'EXPORTS',
    'JOB',
    'LABELS',
    'NAME',
    'PORT',
    'PROGRAM',
    'PROGRAM_DIR',
    'PROGRAM_FILE',
    'READER_USER',
    'SCRAPE_ENDPOINT',
    'args',
    'pod_spec',
    'policy_spec',
    'role_rules',
)

#: The reader's name: its Deployment's, its service account's, its role's, its
#: policy's and its pods' label.
NAME = 'backup-sizes'
LABELS: Mapping[str, str] = {'app.kubernetes.io/name': NAME}

#: The port it serves its series on.
PORT = 8080

#: The job its series carry, stated by the scrape's relabeling (`SCRAPE_ENDPOINT`).
JOB = NAME

#: The names its series carry, which the rules read by name alone.
EXPORTS = '|'.join((backup_size_reader.FILES, backup_size_reader.UNREAD))

#: Where its program is mounted, and the file it is read from.
PROGRAM_DIR = '/opt/kluster/backup-sizes'
PROGRAM_FILE = 'backup_size_reader.py'

#: The program, as the ConfigMap carries it.
PROGRAM = templates.load('kluster.components.monitoring', PROGRAM_FILE)

#: The user and group the reader runs as: `nobody`, which owns nothing in the image.
READER_USER = 65534
_PROGRAM_MODE = 0o444


#: vmagent's scrape of the reader: the pods' port, with the job stated. The
#: operator's default job is the scrape object's namespace and name, which the
#: endpoint's own relabeling runs after (`podscrape.go` L150-153 and L175-177
#: at operator v0.74.0), so the relabeling writes the job. `honorLabels` keeps
#: the `namespace` the reader serves, the source's, over the target's.
SCRAPE_ENDPOINT: Mapping[str, Any] = {
    'port': 'http',
    'honorLabels': True,
    'relabelConfigs': [{'targetLabel': 'job', 'replacement': JOB}],
}


def args() -> list[str]:
    """The reader's command line: isolated, writing no bytecode, on its port, under the retention label, passing over a claim that may be empty."""
    return [
        'python',
        '-I',
        '-B',
        f'{PROGRAM_DIR}/{PROGRAM_FILE}',
        f'--port={PORT}',
        f'--label={conventions.RETENTION_LABEL}',
        f'--may-be-empty={conventions.MAY_BE_EMPTY}',
    ]


def pod_spec(*, image: ImagePin, program: pulumi.Input[str]) -> k8s.core.v1.PodSpecArgs:
    """The reader's pod: one container at `restricted`, as its service account, its program from the ConfigMap `program`."""
    return k8s.core.v1.PodSpecArgs(
        service_account_name=NAME,
        enable_service_links=False,
        **UNCONSTRAINED.pod_fields(),
        security_context=restricted_pod(READER_USER),
        containers=[
            k8s.core.v1.ContainerArgs(
                name=memory.BACKUP_SIZES.name,
                image=str(image),
                command=args(),
                ports=[k8s.core.v1.ContainerPortArgs(name='http', container_port=PORT, protocol='TCP')],
                resources=memory.BACKUP_SIZES.resources.requirements(),
                security_context=restricted_container(),
                volume_mounts=[k8s.core.v1.VolumeMountArgs(name='program', mount_path=PROGRAM_DIR, read_only=True)],
            )
        ],
        volumes=[
            k8s.core.v1.VolumeArgs(
                name='program',
                config_map=k8s.core.v1.ConfigMapVolumeSourceArgs(name=program, default_mode=_PROGRAM_MODE),
            )
        ],
    )


def role_rules() -> list[k8s.rbac.v1.PolicyRuleArgs]:
    """Its role's one rule: list the VolSync sources, and nothing else."""
    return [
        k8s.rbac.v1.PolicyRuleArgs(api_groups=['volsync.backube'], resources=['replicationsources'], verbs=['list'])
    ]


def policy_spec() -> crds.cilium.v2.CiliumNetworkPolicySpecArgs:
    """The policy on the reader's pods: in, the scraper at the reader's port; out, the API server at its port.

    The API server is the `kube-apiserver` entity, the identity Cilium gives
    the addresses that back the `default/kubernetes` Service, which is where
    a call to the Service's address arrives once it is translated; its port
    there is `conventions.MANAGEMENT_PORTS.kubernetes`. The reader reaches
    that address from its environment, so it resolves no name and the policy
    opens no DNS. Default-deny is stated both ways, since imposing it is what
    the policy is for.
    """
    c = crds.cilium.v2
    scraper = conventions.SCRAPER
    return c.CiliumNetworkPolicySpecArgs(
        description="Admit the scraper to the backup-sizes reader at its port, and let it out to the API server's alone.",
        endpoint_selector=c.CiliumNetworkPolicySpecEndpointSelectorArgs(match_labels=dict(LABELS)),
        ingress=[
            c.CiliumNetworkPolicySpecIngressArgs(
                from_endpoints=[
                    c.CiliumNetworkPolicySpecIngressFromEndpointsArgs(
                        match_labels={**scraper.labels, 'k8s:io.kubernetes.pod.namespace': scraper.namespace}
                    )
                ],
                to_ports=[
                    c.CiliumNetworkPolicySpecIngressToPortsArgs(
                        ports=[c.CiliumNetworkPolicySpecIngressToPortsPortsArgs(port=str(PORT), protocol='TCP')]
                    )
                ],
            )
        ],
        egress=[
            c.CiliumNetworkPolicySpecEgressArgs(
                to_entities=['kube-apiserver'],
                to_ports=[
                    c.CiliumNetworkPolicySpecEgressToPortsArgs(
                        ports=[
                            c.CiliumNetworkPolicySpecEgressToPortsPortsArgs(
                                port=str(conventions.MANAGEMENT_PORTS.kubernetes), protocol='TCP'
                            )
                        ]
                    )
                ],
            )
        ],
        enable_default_deny=c.CiliumNetworkPolicySpecEnableDefaultDenyArgs(ingress=True, egress=True),
    )
