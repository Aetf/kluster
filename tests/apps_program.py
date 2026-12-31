"""The `apps` program declared against mocks, and the playbook gate every alert is held to, a program's rule or a workflow's alert.

`declared` runs the program as its stack file holds it: every sealed value the
stack declares sealed in, and every Secret ported to it
(`k8s_base_installation.sealed_values`), the pins `k8s_base_installation` hands every
program, and a `physical` that has published.

`assert_playbooks_resolve` is the playbook rule as a gate
(cluster/architecture.md §4.3, operations.md §5): an alert whose response
procedure is not written down is not shipped. `tests/test_monitoring.py` holds the rules of
`k8s-base` and of `apps`, with a database wired beside it, to it, and
`tests/test_conventions.py` every alert a workflow of this repository raises,
each in the shape of a rule, its key in the place of the rule's name.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

import pulumi
from fences import prose
from k8s_base_installation import VERSIONS_CONFIG, Physical, sealed_values
from mock_monitor import Recorder, declaring, run_under_backstop

from kluster import conventions
from kluster.conventions.alert import Tier
from kluster.lib.k8s import KUBECONFIG_KEY
from kluster.scripts.dispatch.paths import section_lines, sections

ROOT = Path(__file__).resolve().parents[1]

#: A playbook as the payload carries it: a document from the repository's root,
#: and a section (`conventions.alert.FIELDS`).
PLAYBOOK = re.compile(r'^(?P<document>\S+\.md) §(?P<section>\d+(?:\.\d+)*)$')

#: An entry's name, the two forms operations.md §5 gives it: a heading, or a
#: bold label opening a paragraph or a list item, which may wrap onto the
#: paragraph's next lines but never past its end.
_ENTRY = re.compile(
    r'^(?:#{1,6}[ \t]+(?P<heading>[^\n]+)|[ \t]*(?:[-*+]|\d+\.)?[ \t]*\*\*(?P<label>(?:(?!\*\*|\n[ \t]*\n).)+)\*\*)',
    re.M | re.S,
)


def _entries(section: str) -> list[str]:
    """The name of every entry in a section's prose: each heading's text and each bold label's, its lines joined."""
    return [' '.join((found['heading'] or found['label']).split()) for found in _ENTRY.finditer(section)]


def assert_playbooks_resolve(rules: Iterable[Mapping[str, Any]]) -> None:
    """Each alerting rule carries a census tier, a one-line summary and a playbook that resolves.

    Its tier is one `conventions.alert.Tier` defines, its summary is a line,
    and its playbook names a document of this repository and a section that
    document has. The section of a rule of either delivered tier, every tier
    but `heartbeat`, holds an entry named for it, a heading or a bold label
    holding the alert's name in a code span, and a row of the index names it
    beside that section (architecture.md §4.3, operations.md §5).
    """
    tiers = {tier.value for tier in Tier}
    ops = prose((ROOT / 'docs/operations.md').read_text())
    index_lines = section_lines(ops, '§5')
    assert not isinstance(index_lines, str), f'operations.md §5: {index_lines}'
    index = ops.splitlines()[index_lines[0] - 1 : index_lines[1]]
    for rule in rules:
        alert = rule['alert']
        assert rule['labels'].get('tier') in tiers, alert
        summary = rule['annotations'].get('summary', '')
        assert summary.strip() and '\n' not in summary, alert
        playbook = PLAYBOOK.match(rule['annotations'].get('playbook', ''))
        assert playbook, f'{alert}: {rule["annotations"].get("playbook")!r} names no document and section'
        document = ROOT / playbook['document']
        assert document.is_file(), f'{alert}: no {playbook["document"]}'
        text = prose(document.read_text())
        assert playbook['section'] in sections(text), f'{alert}: {playbook["document"]} has no §{playbook["section"]}'
        if rule['labels']['tier'] == Tier.HEARTBEAT:
            continue
        found = section_lines(text, f'§{playbook["section"]}')
        assert not isinstance(found, str), f'{alert}: {playbook["document"]} §{playbook["section"]}: {found}'
        section = '\n'.join(text.splitlines()[found[0] - 1 : found[1]])
        assert any(f'`{alert}`' in name for name in _entries(section)), (
            f'{alert}: {playbook["document"]} §{playbook["section"]} holds no entry named for it'
        )
        where = (
            f'§{playbook["section"]} here'
            if playbook['document'] == 'docs/operations.md'
            else f'{playbook["document"].removeprefix("docs/")} §{playbook["section"]}'
        )
        assert any(f'`{alert}`' in row and where in row for row in index if row.startswith('|')), (
            f'{alert}: no row of the playbook index names it beside {where}'
        )


async def declared(*beside: Callable[[], object]) -> Recorder:
    """The `apps` program, every sealed value and ported Secret its stack holds sealed in, against a `physical` that has published.

    `beside` is declared in the same run after the program, as a land wires a
    component into it.
    """
    from kluster.lib.versions import set_pins
    from kluster.stacks import apps as program

    secrets = {
        f'kluster:{KUBECONFIG_KEY}': 'a-fake-kubeconfig-that-reaches-no-cluster',
        f'kluster:{conventions.CLOUDFLARE_API_TOKEN}': 'a-zones-token-that-reaches-no-account',
        f'kluster:{conventions.AWS_ACCESS_KEY_ID}': 'a-key-id-that-reaches-no-account',
        f'kluster:{conventions.AWS_SECRET_ACCESS_KEY}': 'a-key-that-reaches-no-account',
    }
    plain = {f'kluster:{conventions.sealed.CONFIG_KEY}': json.dumps(sealed_values(conventions.STACK_NAMES.apps))}
    pulumi.runtime.set_all_config(secrets | plain, secret_keys=list(secrets))
    set_pins(VERSIONS_CONFIG)
    monitor = await run_under_backstop(Physical(), stack=conventions.STACK_NAMES.apps)
    async with declaring():
        await program.main()
        for declare in beside:
            _ = declare()
    return monitor
