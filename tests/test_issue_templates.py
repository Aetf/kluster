"""The issue receiver's templates, rendered by the pinned receiver over what the declared rules carry.

`TITLE_TEMPLATE` and `BODY_TEMPLATE` (`kluster.components.monitoring.issues`)
are Go templates, which the receiver renders at each post alertmanager makes
it. A template that parses can still fail when it runs, on a field the
payload does not have, and it prints a key its map lacks as `<no value>`.
Nothing renders a template before a post does: the first answers every post
500, and the second writes into the issue. So each case renders both
templates with the receiver's own `test-template` command, over a payload as
alertmanager posts it to the receiver: one alert, the group's labels its
whole label set (`issues` says why), its annotations and labels a declared
rule's.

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

The receiver is the entrypoint of the image its declared container names, by the
pin it is configured with (`image_busybox.pins_of`), copied out of it by its
digest as `image_busybox` has it, and run on the host from there. It
is statically linked, so nothing of the host's is read in the image's place,
and it is handed the image's time zone and nothing of the suite's environment
(`receiver`, `render`). The cases run where podman is on `PATH`, as
`pinned_image` has it: skipped anywhere else, and failed on CI's runner, which
has podman.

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
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import apps_program
import image_busybox
import process_sessions
import pytest
import pytest_asyncio
from k8s_base_installation import VERSIONS_CONFIG, Run, applied
from mock_monitor import Recorder
from pinned_image import COMMAND_TIMEOUT, PULL_TIMEOUT, pinned, pulled, require_podman
from rendered_pods import container_of, pod_of

from kluster.components.monitoring import commenter, issues, memory
from kluster.components.monitoring.operator_objects import type_token

pytestmark = pytest.mark.images(pinned('issue-receiver'))

VM_RULE = type_token('VMRule')

#: Why the cases need podman.
WHY = "the templates are rendered by the binary of the receiver's pinned image"

#: The payload's file in a case's directory.
PAYLOAD_FILE = 'payload.json'

#: What Go's `text/template` prints for a key its map lacks.
NO_VALUE = '<no value>'

#: The start every case's alert carries, and the end a resolved one carries.
STARTS_AT = '2026-12-14T02:50:13Z'
ENDS_AT = '2026-12-14T03:05:13Z'

#: The bound on the module's fixtures, which any case can be the one to set up:
#: the declaration of both programs, a `PULL_TIMEOUT`; the image's pull; the
#: check for a local copy ahead of each use of the image and the reading of its
#: entrypoint; and the creation of the container the binary is copied out of,
#: the copy and its removal.
SETUP_TIMEOUT = 2 * PULL_TIMEOUT + 6 * COMMAND_TIMEOUT

#: The bound on a case that renders both templates: room for four sets of
#: annotation names. A stop-loss, which nothing asserts on.
CASE_TIMEOUT = SETUP_TIMEOUT + 8 * COMMAND_TIMEOUT


def _alert_rules(monitor: Recorder) -> list[dict[str, Any]]:
    """Every alerting rule a run's `VMRule`s declare."""
    return [
        rule
        for declared in monitor.of_type(VM_RULE)
        for group in declared.inputs['spec']['groups']
        for rule in group['rules']
        if 'alert' in rule
    ]


@pytest_asyncio.fixture(scope='module', loop_scope='module', name='applied')
async def applied_fixture() -> Run:
    """The whole `k8s-base` program against a `physical` that has published every output."""
    return await applied()


@pytest_asyncio.fixture(scope='module', loop_scope='module', name='kinds')
async def kinds_fixture(applied: Run) -> list[dict[str, Any]]:
    """One alerting rule for each distinct set of annotation names the two programs' rules carry, the first by its alert's name."""
    rules = [*_alert_rules(applied.monitor), *_alert_rules(await apps_program.declared())]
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


@pytest.fixture(scope='module')
def receiver(applied: Run, request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The receiver's binary, out of the image its declared container names, on the host.

    It is the image's entrypoint, which the pod runs too, since it states
    arguments alone; an entrypoint that carries arguments of its own is
    refused. So is a binary that names an interpreter: it would run on the
    host's libraries, or on none.
    """
    require_podman(WHY)
    container = container_of(pod_of(applied.monitor, issues.NAME), memory.ISSUE_RECEIVER.name)
    image = pinned(image_busybox.pins_of(VERSIONS_CONFIG)[container['image']])
    (entrypoint,) = json.loads(
        process_sessions.run(
            ['podman', 'image', 'inspect', '--format', '{{json .Config.Entrypoint}}', pulled(image)],
            timeout=COMMAND_TIMEOUT,
            check=True,
        ).stdout
    )
    binary = image_busybox.copied(image, entrypoint, image_busybox.cache_directory(request.config, tmp_path_factory))
    assert image_busybox.interpreter(binary.read_bytes()) is None, f'{entrypoint} is dynamically linked'
    return binary


def render(receiver: Path, directory: Path, template: str) -> subprocess.CompletedProcess[str]:
    """The receiver's `test-template` run over the template file `template` and the payload in `directory`.

    Its environment is the time zone alone: UTC, as Go reads it in the image,
    which sets none and carries no `/etc/localtime`.
    """
    return process_sessions.run(
        [
            str(receiver),
            'test-template',
            f'--template-file={directory / template}',
            f'--payload-file={directory / PAYLOAD_FILE}',
            '--no-previous-issue',
        ],
        env={'TZ': 'UTC'},
        timeout=COMMAND_TIMEOUT,
        text=True,
    )


#: The bound on a case that renders one template. A stop-loss, which nothing
#: asserts on.
RENDER_TIMEOUT = SETUP_TIMEOUT + COMMAND_TIMEOUT


def rendered_once(receiver: Path, directory: Path, template: str, post: Mapping[str, Any]) -> str:
    """What the receiver renders of `template` for `post`, without the line `test-template` ends its output with."""
    directory.mkdir()
    for file, text in (('template.tmpl', template), (PAYLOAD_FILE, json.dumps(post))):
        (directory / file).write_text(text)
    done = render(receiver, directory, 'template.tmpl')
    assert done.returncode == 0, done.stderr.strip()
    return done.stdout.removesuffix('\n')


def rendered(receiver: Path, directory: Path, rule: Mapping[str, Any], status: str) -> tuple[str, str]:
    """The title and the body the receiver writes for `rule`'s alert at a post of `status`, each render's failure failing the case."""
    directory.mkdir()
    for file, text in (
        (issues.TITLE_FILE, issues.TITLE_TEMPLATE),
        (issues.BODY_FILE, issues.BODY_TEMPLATE),
        (PAYLOAD_FILE, json.dumps(payload(rule, status))),
    ):
        (directory / file).write_text(text)
    texts: list[str] = []
    for template in (issues.TITLE_FILE, issues.BODY_FILE):
        done = render(receiver, directory, template)
        assert done.returncode == 0, f'{rule["alert"]}, {status}: {template} failed: {done.stderr.strip()}'
        texts.append(done.stdout)
    title, body = texts
    return title.strip(), body


@pytest.mark.timeout(CASE_TIMEOUT)
@pytest.mark.parametrize('status', ['firing', 'resolved'])
def test_the_issue_carries_every_value_its_alert_has_and_its_title_opens_with_the_summary(
    kinds: Sequence[Mapping[str, Any]], receiver: Path, status: str, tmp_path: Path
) -> None:
    """For every set of annotations a rule carries, both templates render, and the issue shows what the alert says.

    The body holds every annotation's value, apart from the subject, which
    the summary opens with, and the playbook's citation, which the link
    names in a form of its own, and every label's; neither holds `<no value>`.
    The title opens with the summary (cluster/architecture.md §4.3 says
    why), and names the alert and, once it resolves, that it has.
    """
    for index, rule in enumerate(kinds):
        title, body = rendered(receiver, tmp_path / str(index), rule, status)
        alert = f'{rule["alert"]}, {status}'

        assert NO_VALUE not in title, f'{alert}: {title}'
        assert NO_VALUE not in body, f'{alert}: {body}'
        for name, value in rule['annotations'].items():
            if name not in ('subject', 'playbook'):
                assert value in body, f'{alert}: the body does not show its {name}, {value!r}: {body}'
        for name, value in payload(rule, status)['commonLabels'].items():
            assert value in body, f'{alert}: the body does not show its label {name}, {value!r}: {body}'
        summary = rule['annotations']['summary']
        assert title.startswith(summary), f'{alert}: {title}'
        named = title.removeprefix(summary)
        assert rule['alert'] in named, f'{alert}: {title}'
        assert ('已恢复' in named) == (status == 'resolved'), f'{alert}: {title}'


@pytest.mark.timeout(RENDER_TIMEOUT)
@pytest.mark.parametrize(
    ('playbook', 'named'),
    [
        ('docs/operations.md §13.1', '§13.1'),
        ('docs/physical/homelab-host.md §7.1', 'docs/physical/homelab-host.md §7.1'),
        ('docs/a.md §1', 'docs/a.md §1'),
    ],
    ids=['operations.md', 'another document', 'a shorter one'],
)
def test_the_link_names_the_playbooks_section_and_its_document_where_that_is_not_operations(
    kinds: Sequence[Mapping[str, Any]], receiver: Path, playbook: str, named: str, tmp_path: Path
) -> None:
    """The link's address is the document's alone, so its text is what says where in it the entry is."""
    post = payload(kinds[0], 'firing')
    post['commonAnnotations']['playbook'] = playbook

    body = rendered_once(receiver, tmp_path / 'body', issues.BODY_TEMPLATE, post)

    assert f' · [处理步骤 {named}]({post["commonAnnotations"]["playbook_url"]})\n' in body


@pytest.mark.timeout(RENDER_TIMEOUT)
def test_the_commenters_hash_of_a_label_set_is_the_one_the_receiver_writes(
    kinds: Sequence[Mapping[str, Any]], receiver: Path, tmp_path: Path
) -> None:
    """The SHA-256 of the alert id the receiver renders, over labels Go's `json` writes escaped, a quote and a non-ASCII letter.

    The commenter finds the issue the receiver wrote by this hash, so one that
    differs finds no issue, and comments nothing.
    """
    post = payload(kinds[0], 'firing')
    post['groupLabels'] = {**post['groupLabels'], 'subject': 'a <b> & "c" \\ für'}

    alert_id = rendered_once(receiver, tmp_path / 'id', issues.ALERT_ID_TEMPLATE, post)

    assert commenter.alert_id(post['groupLabels']) == hashlib.sha256(alert_id.encode()).hexdigest()


@pytest.mark.timeout(RENDER_TIMEOUT)
def test_the_body_holds_the_marker_the_commenter_reads_after_what_a_comment_copies(
    kinds: Sequence[Mapping[str, Any]], receiver: Path, tmp_path: Path
) -> None:
    """The body renders the post's start as the commenter reads it, and the commenter's head of the body ends there.

    alertmanager posts a start to the nanosecond, in any offset; the marker is
    its second in UTC. The head holds what the alert says and the playbook's
    address, and none of the labels after them.
    """
    rule = kinds[0]
    post = payload(rule, 'firing')
    post['alerts'][0]['startsAt'] = '2026-12-14T03:50:13.987654321+01:00'
    read = commenter.Post.read(json.dumps(post).encode())
    assert read is not None

    body = rendered_once(receiver, tmp_path / 'body', issues.BODY_TEMPLATE, post)
    marker = commenter.firing_marker(read.starts_at)
    head = commenter.head(body, marker)

    assert head is not None, body
    for name in ('summary', 'meaning', 'first_step', 'playbook_url'):
        assert rule['annotations'][name] in head, f'{name}: {head}'
    assert '`alertname`' in body
    assert '`alertname`' not in head
