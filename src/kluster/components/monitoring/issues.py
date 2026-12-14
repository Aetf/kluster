"""The issue receiver: what turns an alert alertmanager posts into its issue in the ops repository (cluster/architecture.md §4.3).

It is `pfnet-research/alertmanager-to-github`, run as its image publishes it,
a Deployment and a Service in the monitoring namespace, with nothing of this
repository's but the two templates it renders an issue from and its flags. What it does with one
post, read from `pkg/notifier/github.go` at v0.3.2:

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
carries, cluster/architecture.md §4.3 why). `TITLE_TEMPLATE` reads the
alert's name, its summary and its status, none of which moves while the
alert fires. `BODY_TEMPLATE` reads the summary, the reading, the start,
the playbook and every label, and reads the reading only under `with`,
since a rule may declare none. Neither reads a time of writing, nor the
addresses alertmanager and vmalert give an alert, which are the
cluster's own Services and open nowhere a reader is. The receiver
appends the hash under the body inside an HTML comment, which no
rendered page shows, and the hash is of the label set alone
(`ALERT_ID_TEMPLATE`), so no text either template renders can make a
second issue for one alert.

**It authenticates as the alerts App's installation**
(`conventions.forge.ALERTS_APP`), by the App's id and the installation's,
which it is given as flags, and the App's key, which it reads from
`KEY_VARIABLE`, set from the key's sealed Secret
(`conventions.sealed.GITHUB_ALERTS_KEY`). It mints the one-hour installation
token and renews it itself (`ghinstallation`). The key is in no rendered
object: the Deployment names the Secret.

**It counts what it did at GitHub** in `github_api_requests_total`, one series
per API and status. The series of `api="issues"` rises once for each issue it
created, rewrote, reopened or closed, after GitHub answered the write without
an error; on a rewrite it carries the search's status rather than the
write's. vmagent scrapes it under `JOB` (`SCRAPE_ENDPOINT`).

It is a free pod: it reaches alertmanager's posts as a Service and GitHub over
the cluster's egress, from any node. It runs at `restricted`, as the image's
own user, which is no root.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from urllib.parse import urlencode

import pulumi
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.components.monitoring import memory
from kluster.lib.k8s import UNCONSTRAINED, restricted_container, restricted_pod
from kluster.lib.versions import ImagePin

__all__ = (
    'ALERT_ID_TEMPLATE',
    'BODY_FILE',
    'BODY_TEMPLATE',
    'JOB',
    'KEY_VARIABLE',
    'LABELS',
    'NAME',
    'PORT',
    'SCRAPE_ENDPOINT',
    'TEMPLATES_DIR',
    'TITLE_FILE',
    'TITLE_TEMPLATE',
    'args',
    'pod_spec',
    'service_spec',
    'webhook_url',
)

#: The receiver's name: its Deployment's, its Service's and its pods' label.
NAME = 'issue-receiver'
LABELS: Mapping[str, str] = {'app.kubernetes.io/name': NAME}

#: The port it serves alertmanager's posts and its metrics on, the image's default.
PORT = 8080

#: The job its series carry, stated by the scrape's relabeling (`SCRAPE_ENDPOINT`).
JOB = NAME

#: The variable the receiver reads the App's private key from.
KEY_VARIABLE = 'ATG_GITHUB_APP_PRIVATE_KEY'

#: Where its templates are mounted, and the file each is read from.
TEMPLATES_DIR = '/etc/issue-receiver'
TITLE_FILE = 'title.tmpl'
BODY_FILE = 'body.tmpl'

#: The alert's id: its whole label set, which alertmanager posts as the group's
#: labels, each post holding one alert. Go's `json` writes a map's keys in
#: order, so one label set renders one id.
ALERT_ID_TEMPLATE = '{{ json .Payload.GroupLabels }}'

#: The issue's title: `<summary> (<alertname>)`, and `<summary> (<alertname>,
#: resolved)` once the alert resolves (cluster/architecture.md §4.3 says why it
#: opens with the summary).
TITLE_TEMPLATE = (
    '{{ .Payload.CommonAnnotations.summary }} ({{ .Payload.CommonLabels.alertname }}'
    '{{ if eq (print .Payload.Status) "resolved" }}, resolved{{ end }})\n'
)

#: The issue's body: the summary and the reading on its first line, then when
#: the alert started, in UTC, the playbook as a link to its document, and every
#: label. The reading is read only under `with`: a rule without one renders no
#: `reading` annotation, and Go's template prints a missing key as
#: `<no value>`.
BODY_TEMPLATE = """\
{{- $payload := .Payload -}}
{{ $payload.CommonAnnotations.summary }}{{ with $payload.CommonAnnotations.reading }} · {{ . }}{{ end }}
{{ range $payload.Alerts }}
Started at {{ .StartsAt.UTC.Format "2006-01-02 15:04 UTC" }}.
{{ end }}
Playbook: [{{ $payload.CommonAnnotations.playbook }}]({{ $payload.CommonAnnotations.playbook_url }})

Labels:
{{ range $name, $value := $payload.CommonLabels }}
- `{{ $name }}`: `{{ $value }}`
{{- end }}
"""

#: The label every issue it opens carries, the one the ops repository declares for alert issues.
_ISSUE_LABEL = conventions.forge.ALERT.name

#: vmagent's scrape of the receiver's metrics: the pods' port, with the job
#: stated. The operator's default job is the scrape object's namespace and
#: name, which the endpoint's own relabeling runs after (`podscrape.go`
#: L150-153 and L175-177 at operator v0.74.0), so the relabeling writes the job.
SCRAPE_ENDPOINT: Mapping[str, Any] = {
    'port': 'http',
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
        f'--listen=:{PORT}',
        f'--github-app-id={app.app_id}',
        f'--github-app-installation-id={app.installation_id}',
        f'--title-template-file={TEMPLATES_DIR}/{TITLE_FILE}',
        f'--body-template-file={TEMPLATES_DIR}/{BODY_FILE}',
        f'--alert-id-template={ALERT_ID_TEMPLATE}',
        f'--labels={_ISSUE_LABEL}',
        '--auto-close-resolved-issues=false',
    ]


def pod_spec(*, image: ImagePin, templates: pulumi.Input[str]) -> k8s.core.v1.PodSpecArgs:
    """The receiver's pod: one container at `restricted`, its templates from the ConfigMap `templates`, its key from the sealed Secret."""
    key = conventions.sealed.GITHUB_ALERTS_KEY
    (key_field,) = key.keys
    return k8s.core.v1.PodSpecArgs(
        automount_service_account_token=False,
        enable_service_links=False,
        **UNCONSTRAINED.pod_fields(),
        security_context=restricted_pod(),
        containers=[
            k8s.core.v1.ContainerArgs(
                name=memory.ISSUE_RECEIVER.name,
                image=str(image),
                args=args(),
                env=[
                    k8s.core.v1.EnvVarArgs(
                        name=KEY_VARIABLE,
                        value_from=k8s.core.v1.EnvVarSourceArgs(
                            secret_key_ref=k8s.core.v1.SecretKeySelectorArgs(name=key.name, key=key_field)
                        ),
                    )
                ],
                ports=[k8s.core.v1.ContainerPortArgs(name='http', container_port=PORT, protocol='TCP')],
                readiness_probe=k8s.core.v1.ProbeArgs(
                    http_get=k8s.core.v1.HTTPGetActionArgs(path='/metrics', port='http'), period_seconds=10
                ),
                resources=memory.ISSUE_RECEIVER.resources.requirements(),
                security_context=restricted_container(),
                volume_mounts=[k8s.core.v1.VolumeMountArgs(name='templates', mount_path=TEMPLATES_DIR, read_only=True)],
            )
        ],
        volumes=[
            k8s.core.v1.VolumeArgs(name='templates', config_map=k8s.core.v1.ConfigMapVolumeSourceArgs(name=templates))
        ],
    )


def service_spec() -> k8s.core.v1.ServiceSpecArgs:
    """The Service alertmanager posts to (`webhook_url`)."""
    return k8s.core.v1.ServiceSpecArgs(
        selector=dict(LABELS),
        ports=[k8s.core.v1.ServicePortArgs(name='http', port=PORT, target_port='http', protocol='TCP')],
    )
