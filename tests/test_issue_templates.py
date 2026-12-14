"""The issue receiver's templates, rendered by the receiver's own image over what the declared rules carry.

`TITLE_TEMPLATE` and `BODY_TEMPLATE` (`kluster.components.monitoring.issues`)
are Go templates, which the receiver renders at each post alertmanager makes
it. A template that parses can still fail when it runs, on a field the
payload does not have, and it prints a key its map lacks as `<no value>`.
Nothing renders a template before a post does: the first answers every post
500, and the second writes into the issue. So each case renders both
templates with the image's own `test-template` command, at the pin
`Pulumi.yaml` deploys, over a payload as alertmanager posts it to the
receiver: one alert, the group's labels its whole label set (`issues` says
why), its annotations and labels a declared rule's.

The rules are the alerting rules the two programs that open the cluster
declare, `k8s-base` and `apps`, and a case renders the templates once for
each distinct set of annotation names among them, so a rule that carries
fewer annotations than another is rendered as it is. An annotation's value
is the rule's text as declared, which the payload carries as it is: what is
held is where each value lands, not what the rule engine expands it to.

Two cases hold the commenter (`kluster.components.monitoring.commenter`) to
what the receiver writes, each a relation between the receiver's Go and the
commenter's Python: the commenter's hash of a label set is the hash the
receiver writes, the SHA-256 of `ALERT_ID_TEMPLATE`'s rendering, over labels
Go's `json` escapes and a non-ASCII letter; and the body holds the firing's
marker the commenter reads for the post's start, after everything a
recurrence's comment copies.

The cases run as `pinned_image` has it: skipped where podman is not on
`PATH`, failed on CI's runner, which has podman, the image pulled by its
digest, and every container carrying `--rm`, a `--timeout` and the module's
label, with no network (framework/testing.md §1).

Literals written here are upstream contracts: the fields of alertmanager's
webhook body, which the receiver decodes (`pkg/types/payload.go` at
alertmanager-to-github v0.3.2), its `test-template` command and its flags
(`pkg/cli/cli.go`), and Go's `<no value>`, which `text/template` prints for a
key its map lacks.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import apps_program
import process_sessions
import pytest
import pytest_asyncio
from k8s_base_installation import applied
from mock_monitor import Recorder
from pinned_image import COMMAND_TIMEOUT, CONTAINER_TIMEOUT, PULL_TIMEOUT, pinned, pulled, require_podman

from kluster.components.monitoring import commenter, issues
from kluster.components.monitoring.operator_objects import type_token

VM_RULE = type_token('VMRule')

#: The label every container a case starts carries (framework/testing.md §1).
LABEL = f'kluster-test={Path(__file__).stem}'

#: Why the cases need podman.
WHY = "the templates are rendered by the receiver's pinned image"

#: Where a case's directory is mounted in the container, and the payload's file in it.
MOUNT = '/rendered'
PAYLOAD_FILE = 'payload.json'

#: What Go's `text/template` prints for a key its map lacks.
NO_VALUE = '<no value>'

#: The start every case's alert carries, and the end a resolved one carries.
STARTS_AT = '2026-12-14T02:50:13Z'
ENDS_AT = '2026-12-14T03:05:13Z'

#: The bound on a case: the declaration of both programs, which the first case
#: sets up, and the image's pull, a `PULL_TIMEOUT` each; the check for a local
#: copy; and two podman commands for each render, its run and its removal, room
#: for both templates over four sets of annotation names. A stop-loss, which
#: nothing asserts on.
CASE_TIMEOUT = 2 * PULL_TIMEOUT + (1 + 16) * COMMAND_TIMEOUT


def _alert_rules(monitor: Recorder) -> list[dict[str, Any]]:
    """Every alerting rule a run's `VMRule`s declare."""
    return [
        rule
        for declared in monitor.of_type(VM_RULE)
        for group in declared.inputs['spec']['groups']
        for rule in group['rules']
        if 'alert' in rule
    ]


@pytest_asyncio.fixture(scope='module', loop_scope='module', name='kinds')
async def kinds_fixture() -> list[dict[str, Any]]:
    """One alerting rule for each distinct set of annotation names the two programs' rules carry, the first by its alert's name."""
    rules = [*_alert_rules((await applied()).monitor), *_alert_rules(await apps_program.declared())]
    kinds: dict[frozenset[str], dict[str, Any]] = {}
    for rule in sorted(rules, key=lambda rule: rule['alert']):
        _ = kinds.setdefault(frozenset(rule['annotations']), rule)
    return list(kinds.values())


def payload(rule: Mapping[str, Any], status: str) -> dict[str, Any]:
    """alertmanager's post of `rule`'s one alert to the receiver, `firing` or `resolved`: the group's labels are the alert's."""
    labels = {'alertname': rule['alert'], **rule.get('labels', {})}
    annotations = dict(rule['annotations'])
    return {
        'version': '4',
        'groupKey': 'a-group-key',
        'truncatedAlerts': 0,
        'status': status,
        'receiver': 'a-receiver',
        'groupLabels': labels,
        'commonLabels': labels,
        'commonAnnotations': annotations,
        'externalURL': 'http://an-alertmanager',
        'alerts': [
            {
                'status': status,
                'labels': labels,
                'annotations': annotations,
                'startsAt': STARTS_AT,
                'endsAt': ENDS_AT if status == 'resolved' else '0001-01-01T00:00:00Z',
                'generatorURL': 'http://a-vmalert',
                'fingerprint': 'a-fingerprint',
            }
        ],
    }


def render(reference: str, directory: Path, template: str) -> subprocess.CompletedProcess[str]:
    """The image's `test-template` run over the template file `template` and the payload in `directory`, mounted read-only."""
    name = f'kluster-test-issue-templates-{uuid.uuid4().hex[:12]}'
    with process_sessions.removing(name, timeout=COMMAND_TIMEOUT):
        return process_sessions.run(
            [
                'podman',
                'run',
                '--rm',
                f'--timeout={CONTAINER_TIMEOUT}',
                f'--label={LABEL}',
                process_sessions.LOG_TO_FILE,
                f'--name={name}',
                '--network=none',
                '--read-only',
                '--cap-drop=all',
                '--security-opt=no-new-privileges',
                f'--volume={directory}:{MOUNT}:ro',
                reference,
                'test-template',
                f'--template-file={MOUNT}/{template}',
                f'--payload-file={MOUNT}/{PAYLOAD_FILE}',
                '--no-previous-issue',
            ],
            timeout=COMMAND_TIMEOUT,
            text=True,
        )


#: The bound on a case that renders one template: the image's pull, the check
#: for a local copy, and the render's run and removal. A stop-loss, which
#: nothing asserts on.
RENDER_TIMEOUT = PULL_TIMEOUT + 3 * COMMAND_TIMEOUT


def rendered_once(reference: str, directory: Path, template: str, post: Mapping[str, Any]) -> str:
    """What the image renders of `template` for `post`, without the line `test-template` ends its output with."""
    directory.mkdir()
    for file, text in (('template.tmpl', template), (PAYLOAD_FILE, json.dumps(post))):
        (directory / file).write_text(text)
        (directory / file).chmod(0o644)
    directory.chmod(0o755)
    done = render(reference, directory, 'template.tmpl')
    assert done.returncode == 0, done.stderr.strip()
    return done.stdout.removesuffix('\n')


def rendered(reference: str, directory: Path, rule: Mapping[str, Any], status: str) -> tuple[str, str]:
    """The title and the body the receiver writes for `rule`'s alert at a post of `status`, each render's failure failing the case."""
    directory.mkdir()
    for file, text in (
        (issues.TITLE_FILE, issues.TITLE_TEMPLATE),
        (issues.BODY_FILE, issues.BODY_TEMPLATE),
        (PAYLOAD_FILE, json.dumps(payload(rule, status))),
    ):
        (directory / file).write_text(text)
        (directory / file).chmod(0o644)
    # The image runs as a user of its own, which reads the mount as any other user.
    directory.chmod(0o755)
    texts: list[str] = []
    for template in (issues.TITLE_FILE, issues.BODY_FILE):
        done = render(reference, directory, template)
        assert done.returncode == 0, f'{rule["alert"]}, {status}: {template} failed: {done.stderr.strip()}'
        texts.append(done.stdout)
    title, body = texts
    return title.strip(), body


@pytest.mark.timeout(CASE_TIMEOUT)
@pytest.mark.parametrize('status', ['firing', 'resolved'])
def test_the_issue_carries_every_value_its_alert_has_and_its_title_opens_with_the_summary(
    kinds: Sequence[Mapping[str, Any]], status: str, tmp_path: Path
) -> None:
    """For every set of annotations a rule carries, both templates render, and the issue shows what the alert says.

    The body holds every annotation's value, apart from the subject, which
    the summary opens with, and every label's; neither holds `<no value>`.
    The title opens with the summary (cluster/architecture.md §4.3 says
    why), and names the alert and, once it resolves, that it has.
    """
    require_podman(WHY)
    reference = pulled(pinned(issues.NAME))
    for index, rule in enumerate(kinds):
        title, body = rendered(reference, tmp_path / str(index), rule, status)
        alert = f'{rule["alert"]}, {status}'

        assert NO_VALUE not in title, f'{alert}: {title}'
        assert NO_VALUE not in body, f'{alert}: {body}'
        for name, value in rule['annotations'].items():
            if name != 'subject':
                assert value in body, f'{alert}: the body does not show its {name}, {value!r}: {body}'
        for name, value in payload(rule, status)['commonLabels'].items():
            assert value in body, f'{alert}: the body does not show its label {name}, {value!r}: {body}'
        summary = rule['annotations']['summary']
        assert title.startswith(summary), f'{alert}: {title}'
        named = title.removeprefix(summary)
        assert rule['alert'] in named, f'{alert}: {title}'
        assert ('resolved' in named) == (status == 'resolved'), f'{alert}: {title}'


@pytest.mark.timeout(RENDER_TIMEOUT)
def test_the_commenters_hash_of_a_label_set_is_the_one_the_receiver_writes(
    kinds: Sequence[Mapping[str, Any]], tmp_path: Path
) -> None:
    """The SHA-256 of the alert id the image renders, over labels Go's `json` writes escaped, a quote and a non-ASCII letter.

    The commenter finds the issue the receiver wrote by this hash, so one that
    differs finds no issue, and comments nothing.
    """
    require_podman(WHY)
    reference = pulled(pinned(issues.NAME))
    post = payload(kinds[0], 'firing')
    post['groupLabels'] = {**post['groupLabels'], 'subject': 'a <b> & "c" \\ für'}

    alert_id = rendered_once(reference, tmp_path / 'id', issues.ALERT_ID_TEMPLATE, post)

    assert commenter.alert_id(post['groupLabels']) == hashlib.sha256(alert_id.encode()).hexdigest()


@pytest.mark.timeout(RENDER_TIMEOUT)
def test_the_body_holds_the_marker_the_commenter_reads_after_what_a_comment_copies(
    kinds: Sequence[Mapping[str, Any]], tmp_path: Path
) -> None:
    """The body renders the post's start as the commenter reads it, and the commenter's head of the body ends there.

    alertmanager posts a start to the nanosecond, in any offset; the marker is
    its second in UTC. The head holds the summary and the playbook, and none of
    the labels after them.
    """
    require_podman(WHY)
    reference = pulled(pinned(issues.NAME))
    rule = kinds[0]
    post = payload(rule, 'firing')
    post['alerts'][0]['startsAt'] = '2026-12-14T03:50:13.987654321+01:00'
    read = commenter.Post.read(json.dumps(post).encode())
    assert read is not None

    body = rendered_once(reference, tmp_path / 'body', issues.BODY_TEMPLATE, post)
    marker = commenter.firing_marker(read.starts_at)
    head = commenter.head(body, marker)

    assert head is not None, body
    assert head.startswith(rule['annotations']['summary'])
    assert rule['annotations']['playbook'] in head
    assert 'Labels:' not in head
