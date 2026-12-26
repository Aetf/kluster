"""The issue receiver: what turns an alert alertmanager posts into its issue in the ops repository (cluster/architecture.md §4.3).

It is `pfnet-research/alertmanager-to-github`, run as its image publishes it,
a Deployment and a Service in the monitoring namespace, with nothing of this
repository's but the two templates it renders an issue from and its flags.
Beside it in its pod runs the commenter (`commenter`), which alertmanager's
posts reach first, through the Service, on `PORT`. The commenter relays each
post to the receiver, on `RECEIVER_PORT`, and comments once on the issue of
each recurrence of an alert, a firing that starts after its issue was opened,
which the receiver's write alone mails nothing of. What the receiver does
with one post, read from `pkg/notifier/github.go` at v0.3.2:

1.  It renders the alert's id from `ALERT_ID_TEMPLATE`, hashes it, and
    searches the repository for issues whose text holds the hash. It takes
    the newest as the alert's issue.
2.  With none, it creates the issue. With one, it rewrites that issue's title
    and body from the templates, keeping the labels it has. It never
    comments.
3.  A firing alert whose issue is closed reopens it. A resolved one closes
    nothing, since `--auto-close-resolved-issues` is off: a human closes an
    alert's issue as its playbook completes.
4.  It searches again and closes every older issue that holds the hash as a
    duplicate of the newest.
5.  Any failure answers 500, which alertmanager counts as a failed
    notification and sends again.

**The alert's id is its whole label set** (`ALERT_ID_TEMPLATE`), so an
alert's issue is found by what alertmanager itself identifies the alert by,
for good: its timeline is that alert's history. alertmanager groups every
alert it posts here by every label (`components.monitoring.receiver_spec`),
so each post carries one alert and its group's labels are that alert's.

**The issue reads the alert alone** (operations.md §4 says what it
carries, cluster/architecture.md §4.3 why), in Chinese, the language of the
alert's own texts. `TITLE_TEMPLATE` reads the alert's name, its summary and
its status, none of which moves while the alert fires. `BODY_TEMPLATE` reads
the summary, the meaning, the first step, the reading, the start, the
playbook with its address and every label, and reads the reading only under
`with`, since a rule may declare none. After the playbook's link it renders the
firing's marker, the start in UTC to the second inside an HTML comment, which
the commenter keys a firing's comment by and copies the body up to
(`commenter.firing_marker`). Neither reads a time of writing, nor the
address alertmanager gives itself, a Service of the cluster's, which opens
nowhere a reader is. The receiver
appends the hash under the body inside an HTML comment, which no
rendered page shows, and the hash is of the label set alone
(`ALERT_ID_TEMPLATE`), so no text either template renders can make a
second issue for one alert.

**It authenticates as the alerts App's installation**
(`conventions.forge.ALERTS_APP`), by the App's id and the installation's,
which it is given as flags, and the App's key, which it reads from
`KEY_VARIABLE`, set from the key's sealed Secret
(`conventions.sealed.GITHUB_ALERTS_KEY`). It mints the one-hour installation
token and renews it itself (`ghinstallation`). The commenter mints a token of
its own from the same key, handed to its container the same way. The key is
in no rendered object: the Deployment names the Secret.

**It counts what it did at GitHub** in `github_api_requests_total`, one series
per API and status. The series of `api="issues"` rises once for each issue it
created, rewrote, reopened or closed, after GitHub answered the write without
an error; on a rewrite it carries the search's status rather than the
write's. vmagent scrapes it on the receiver's own port under `JOB`
(`SCRAPE_ENDPOINT`).

It is held at the home site (`CONSTRAINTS`), where alertmanager is: its posts
reach the receiver while the home is cut off from the cloud nodes, and since
the receiver reaches GitHub over the home's own uplink, a write that GitHub
answered is the reading that the home has the internet
(`rules.HOME_ONLINE_WINDOW`). It runs at `restricted`: the receiver as
its image's own user, which is no root, and the commenter as
`COMMENTER_USER`, since its image's user is root.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from urllib.parse import urlencode

import pulumi
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.components.monitoring import memory
from kluster.lib import templates
from kluster.lib.k8s import at_home, restricted_container, restricted_pod
from kluster.lib.versions import ImagePin

__all__ = (
    'ALERT_ID_TEMPLATE',
    'BODY_FILE',
    'BODY_TEMPLATE',
    'COMMENTER_PORT_NAME',
    'COMMENTER_USER',
    'CONSTRAINTS',
    'JOB',
    'KEY_VARIABLE',
    'LABELS',
    'NAME',
    'PORT',
    'PROGRAM',
    'PROGRAM_DIR',
    'PROGRAM_FILE',
    'RECEIVER_PORT',
    'RECEIVER_PORT_NAME',
    'SCRAPE_ENDPOINT',
    'TEMPLATES_DIR',
    'TITLE_FILE',
    'TITLE_TEMPLATE',
    'args',
    'commenter_command',
    'pod_spec',
    'service_spec',
    'webhook_url',
)

#: The receiver's name: its Deployment's, its Service's and its pods' label.
NAME = 'issue-receiver'
LABELS: Mapping[str, str] = {'app.kubernetes.io/name': NAME}

#: The port alertmanager's posts arrive on: the Service's, which the
#: commenter listens on.
PORT = 8080
COMMENTER_PORT_NAME = 'http'

#: The port the receiver serves the commenter's relayed posts and its metrics on.
RECEIVER_PORT = 8081
RECEIVER_PORT_NAME = 'receiver'

#: The job its series carry, stated by the scrape's relabeling (`SCRAPE_ENDPOINT`).
JOB = NAME

#: The receiver's constraints: the home site, by either of two requirements.
CONSTRAINTS = at_home(
    'takes the posts of alertmanager, which is held at the home site (`ALERTMANAGER_CONSTRAINTS`), '
    'and has to be reached by it while the home is cut off from the cloud nodes',
) & at_home(
    "reaches GitHub over the home's uplink, so that its writes say whether the home has the internet "
    '(`rules.HOME_ONLINE_WINDOW`)',
)

#: The variable the receiver reads the App's private key from.
KEY_VARIABLE = 'ATG_GITHUB_APP_PRIVATE_KEY'

#: Where its templates are mounted, and the file each is read from.
TEMPLATES_DIR = '/etc/issue-receiver'
TITLE_FILE = 'title.tmpl'
BODY_FILE = 'body.tmpl'

#: The commenter's program, as the ConfigMap carries it, and where its
#: container mounts it.
PROGRAM_FILE = 'commenter.py'
PROGRAM_DIR = '/opt/kluster/commenter'
PROGRAM = templates.load('kluster.components.monitoring', PROGRAM_FILE)

#: The user and group the commenter runs as: `nobody`, which owns nothing in
#: the image. The program's file is readable by every user.
COMMENTER_USER = 65534
_PROGRAM_MODE = 0o444

#: The alert's id: its whole label set, which alertmanager posts as the group's
#: labels, each post holding one alert. Go's `json` writes a map's keys in
#: order, so one label set renders one id.
ALERT_ID_TEMPLATE = '{{ json .Payload.GroupLabels }}'

#: The issue's title: `<summary>（<alertname>）`, and
#: `<summary>（<alertname>，已恢复）` once the alert resolves
#: (cluster/architecture.md §4.3 says why it opens with the summary).
TITLE_TEMPLATE = (
    '{{ .Payload.CommonAnnotations.summary }}（{{ .Payload.CommonLabels.alertname }}'
    '{{ if eq (print .Payload.Status) "resolved" }}，已恢复{{ end }}）\n'
)

#: The issue's body: the summary, what the fault means, and the first step, a
#: paragraph each; then the reading, when the alert started, in UTC, and the
#: link to its playbook, on one line; then the firing's marker, and every
#: label. The reading is read only under `with`: a rule without one renders no
#: `reading` annotation, and Go's template prints a missing key as
#: `<no value>`. The link names the playbook's section, since its address is
#: the document's, and the document as well where that is not operations.md,
#: which holds most of them. The marker is the start in UTC to the second,
#: hidden, in the form `commenter.firing_marker` writes, and everything above
#: it is what the commenter copies into a recurrence's comment.
BODY_TEMPLATE = """\
{{- $payload := .Payload -}}
{{- $operations := "docs/operations.md " -}}
**{{ $payload.CommonAnnotations.summary }}**

{{ $payload.CommonAnnotations.meaning }}

**先做**：{{ $payload.CommonAnnotations.first_step }}
{{ range $payload.Alerts }}
{{ with $payload.CommonAnnotations.reading }}{{ . }} · {{ end -}}
开始于 {{ .StartsAt.UTC.Format "2006-01-02 15:04 UTC" }} · [处理步骤
{{- with $payload.CommonAnnotations.playbook }} {{ if and (ge (len .) (len $operations)) (eq (slice . 0 (len $operations)) $operations) -}}
{{ slice . (len $operations) }}{{ else }}{{ . }}{{ end }}{{ end -}}
]({{ $payload.CommonAnnotations.playbook_url }})

<!-- firing {{ .StartsAt.UTC.Format "2006-01-02T15:04:05Z" }} -->
{{ end }}
标签：
{{ range $name, $value := $payload.CommonLabels }}
- `{{ $name }}`: `{{ $value }}`
{{- end }}
"""

#: The label every issue it opens carries, the one the ops repository declares for alert issues.
_ISSUE_LABEL = conventions.forge.ALERT.name

#: vmagent's scrape of the receiver's metrics: the receiver's port, with the job
#: stated. The operator's default job is the scrape object's namespace and
#: name, which the endpoint's own relabeling runs after (`podscrape.go`
#: L150-153 and L175-177 at operator v0.74.0), so the relabeling writes the job.
SCRAPE_ENDPOINT: Mapping[str, Any] = {
    'port': RECEIVER_PORT_NAME,
    'relabelConfigs': [{'targetLabel': 'job', 'replacement': JOB}],
}


def webhook_url() -> str:
    """Where alertmanager posts to the receiver: its Service, and the repository its issues are written in."""
    repository = conventions.forge.OPS
    query = urlencode({'owner': conventions.forge.ACCOUNT.login, 'repo': repository.name})
    return f'http://{NAME}.{conventions.MONITORING_NAMESPACE}.svc:{PORT}/v1/webhook?{query}'


def args() -> list[str]:
    """The receiver's command line: the App and its installation, the templates, the id, the label, and no closing."""
    app = conventions.forge.ALERTS_APP
    if app.app_id is None or app.installation_id is None:
        raise ValueError(f'{app.slug} records no App id or installation id to mint its token by')
    return [
        'start',
        f'--listen=:{RECEIVER_PORT}',
        f'--github-app-id={app.app_id}',
        f'--github-app-installation-id={app.installation_id}',
        f'--title-template-file={TEMPLATES_DIR}/{TITLE_FILE}',
        f'--body-template-file={TEMPLATES_DIR}/{BODY_FILE}',
        f'--alert-id-template={ALERT_ID_TEMPLATE}',
        f'--labels={_ISSUE_LABEL}',
        '--auto-close-resolved-issues=false',
    ]


def commenter_command(*, excepted: Mapping[str, str]) -> list[str]:
    """The commenter's command line: the program, its port, the receiver's, the App and its installation, and the key's variable.

    A post whose alert carries a label of `excepted` is relayed and never
    commented.
    """
    app = conventions.forge.ALERTS_APP
    if app.app_id is None or app.installation_id is None:
        raise ValueError(f'{app.slug} records no App id or installation id to mint its token by')
    return [
        # Isolated: the interpreter reads no environment variable and no user
        # site, and writes no bytecode to the read-only root.
        'python',
        '-I',
        '-B',
        f'{PROGRAM_DIR}/{PROGRAM_FILE}',
        f'--port={PORT}',
        f'--receiver=http://127.0.0.1:{RECEIVER_PORT}',
        f'--github-app-id={app.app_id}',
        f'--github-app-installation-id={app.installation_id}',
        f'--key-variable={KEY_VARIABLE}',
        *(f'--except-label={name}={value}' for name, value in sorted(excepted.items())),
    ]


def pod_spec(
    *,
    image: ImagePin,
    commenter_image: ImagePin,
    templates: pulumi.Input[str],
    program: pulumi.Input[str],
    excepted: Mapping[str, str],
) -> k8s.core.v1.PodSpecArgs:
    """The receiver's pod, both containers at `restricted`, each reading the key from the sealed Secret.

    The receiver runs `image` and reads its templates from the ConfigMap
    `templates`; the commenter runs `commenter_image` and reads its program
    from the ConfigMap `program`, and never comments a post whose alert
    carries a label of `excepted`.
    """
    key = conventions.sealed.GITHUB_ALERTS_KEY
    (key_field,) = key.keys
    key_variable = k8s.core.v1.EnvVarArgs(
        name=KEY_VARIABLE,
        value_from=k8s.core.v1.EnvVarSourceArgs(
            secret_key_ref=k8s.core.v1.SecretKeySelectorArgs(name=key.name, key=key_field)
        ),
    )
    return k8s.core.v1.PodSpecArgs(
        automount_service_account_token=False,
        enable_service_links=False,
        **CONSTRAINTS.pod_fields(),
        security_context=restricted_pod(),
        containers=[
            k8s.core.v1.ContainerArgs(
                name=memory.ISSUE_RECEIVER.name,
                image=str(image),
                args=args(),
                env=[key_variable],
                ports=[
                    k8s.core.v1.ContainerPortArgs(name=RECEIVER_PORT_NAME, container_port=RECEIVER_PORT, protocol='TCP')
                ],
                readiness_probe=k8s.core.v1.ProbeArgs(
                    http_get=k8s.core.v1.HTTPGetActionArgs(path='/metrics', port=RECEIVER_PORT_NAME),
                    period_seconds=10,
                ),
                resources=memory.ISSUE_RECEIVER.resources.requirements(),
                security_context=restricted_container(),
                volume_mounts=[k8s.core.v1.VolumeMountArgs(name='templates', mount_path=TEMPLATES_DIR, read_only=True)],
            ),
            k8s.core.v1.ContainerArgs(
                name=memory.ISSUE_COMMENTER.name,
                image=str(commenter_image),
                command=commenter_command(excepted=excepted),
                env=[key_variable],
                ports=[k8s.core.v1.ContainerPortArgs(name=COMMENTER_PORT_NAME, container_port=PORT, protocol='TCP')],
                readiness_probe=k8s.core.v1.ProbeArgs(
                    tcp_socket=k8s.core.v1.TCPSocketActionArgs(port=COMMENTER_PORT_NAME), period_seconds=10
                ),
                resources=memory.ISSUE_COMMENTER.resources.requirements(),
                security_context=restricted_container(user=COMMENTER_USER),
                volume_mounts=[k8s.core.v1.VolumeMountArgs(name='program', mount_path=PROGRAM_DIR, read_only=True)],
            ),
        ],
        volumes=[
            k8s.core.v1.VolumeArgs(name='templates', config_map=k8s.core.v1.ConfigMapVolumeSourceArgs(name=templates)),
            k8s.core.v1.VolumeArgs(
                name='program',
                config_map=k8s.core.v1.ConfigMapVolumeSourceArgs(name=program, default_mode=_PROGRAM_MODE),
            ),
        ],
    )


def service_spec() -> k8s.core.v1.ServiceSpecArgs:
    """The Service alertmanager posts to (`webhook_url`), which reaches the commenter."""
    return k8s.core.v1.ServiceSpecArgs(
        selector=dict(LABELS),
        ports=[k8s.core.v1.ServicePortArgs(name='http', port=PORT, target_port=COMMENTER_PORT_NAME, protocol='TCP')],
    )
