"""The `apps` program declared against mocks, and the playbook gate every alert is held to, a program's rule or a workflow's alert.

`declared` runs the program as its stack file holds it: every sealed value the
stack declares sealed in, and every Secret ported to it
(`k8s_base_installation.sealed_values`), the pins `k8s_base_installation` hands every
program, and a `physical` that has published. A case that changes what the
program wires patches the program's module before the run, and a pin the
program reads only then is handed in `config`.

`assert_playbooks_resolve` is the playbook rule as a gate
(cluster/architecture.md §4.3, operations.md §5): an alert whose response
procedure is not written down is not shipped. `tests/test_monitoring.py` holds the rules of
`k8s-base` and of `apps` with a database wired beside it to it,
`tests/test_gpu_canary.py` those of `apps` with a component wired whose pods
use the GPU, and `tests/test_conventions.py` every alert a workflow of this
repository raises, each in the shape of a rule, its key in the place of the
rule's name.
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
from section_numbers import sections

from kluster import conventions
from kluster.conventions.alert import Tier
from kluster.lib.k8s import KUBECONFIG_KEY

ROOT = Path(__file__).resolve().parents[1]

#: A playbook as the payload carries it: a document from the repository's root,
#: and a section (`conventions.alert.FIELDS`).
PLAYBOOK = re.compile(r'^(?P<document>\S+\.md) §(?P<section>\d+(?:\.\d+)*)$')

#: Where a numbered section starts, as `section_numbers` reads one: a numbered
#: heading, with its depth, or a `**§N` label, which has none.
_SECTION_START = re.compile(
    r'^(?:(?P<hashes>#{1,6})\s+§?(?P<heading>\d+(?:\.\d+)*)\.?(?:\s|$)|.*?\*\*§(?P<label>\d+(?:\.\d+)*)\b)'
)
_HEADING = re.compile(r'^(#{1,6})\s')

#: An entry's name, the two forms operations.md §5 gives it: a heading, or a
#: bold label opening a paragraph or a list item, which may wrap onto the
#: paragraph's next lines but never past its end.
_ENTRY = re.compile(
    r'^(?:#{1,6}[ \t]+(?P<heading>[^\n]+)|[ \t]*(?:[-*+]|\d+\.)?[ \t]*\*\*(?P<label>(?:(?!\*\*|\n[ \t]*\n).)+)\*\*)',
    re.M | re.S,
)


def section_lines(text: str, number: str) -> str | None:
    """The prose of `§number`: from where it starts to where a section outside it starts.

    A numbered start that is not beneath it ends it, and so does any heading
    at or above its own, where it is a heading.
    """
    lines = text.splitlines()
    start: int | None = None
    depth: int | None = None
    for index, line in enumerate(lines):
        found = _SECTION_START.match(line)
        heading = _HEADING.match(line)
        if start is None:
            if found and (found['heading'] or found['label']) == number:
                start, depth = index, len(found['hashes']) if found['hashes'] else None
            continue
        begun = found['heading'] or found['label'] if found else None
        if begun is not None and begun != number and not begun.startswith(f'{number}.'):
            return '\n'.join(lines[start:index])
        if begun is None and heading and depth is not None and len(heading[1]) <= depth:
            return '\n'.join(lines[start:index])
    return None if start is None else '\n'.join(lines[start:])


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
    index = section_lines(prose((ROOT / 'docs/operations.md').read_text()), '5')

    assert index is not None, 'operations.md has no §5'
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
        section = section_lines(text, playbook['section'])
        assert section is not None, f'{alert}: §{playbook["section"]} of {playbook["document"]} starts nowhere'
        assert any(f'`{alert}`' in name for name in _entries(section)), (
            f'{alert}: {playbook["document"]} §{playbook["section"]} holds no entry named for it'
        )
        where = (
            f'§{playbook["section"]} here'
            if playbook['document'] == 'docs/operations.md'
            else f'{playbook["document"].removeprefix("docs/")} §{playbook["section"]}'
        )
        assert any(f'`{alert}`' in row and where in row for row in index.splitlines() if row.startswith('|')), (
            f'{alert}: no row of the playbook index names it beside {where}'
        )


async def declared(*beside: Callable[[], object], config: Mapping[str, str] | None = None) -> Recorder:
    """The `apps` program, every sealed value and ported Secret its stack holds sealed in, against a `physical` that has published.

    `beside` is declared in the same run after the program, as a land wires a
    component into it. `config` is added to the run's configuration.
    """
    from kluster.stacks import apps as program

    secrets = {
        f'kluster:{KUBECONFIG_KEY}': 'a-fake-kubeconfig-that-reaches-no-cluster',
        f'kluster:{conventions.CLOUDFLARE_API_TOKEN}': 'a-zones-token-that-reaches-no-account',
    }
    plain = {f'kluster:{conventions.sealed.CONFIG_KEY}': json.dumps(sealed_values(conventions.STACK_NAMES.apps))}
    pulumi.runtime.set_all_config(secrets | plain | VERSIONS_CONFIG | dict(config or {}), secret_keys=list(secrets))
    monitor = await run_under_backstop(Physical(), stack=conventions.STACK_NAMES.apps)
    async with declaring():
        await program.main()
        for declare in beside:
            _ = declare()
    return monitor
