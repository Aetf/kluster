"""The definitions of the custom resources the cluster runs, out of the bundle `update_crds` writes (`packages/crds/crds.yaml`).

The bundle is 8 MB of YAML, most of it schemas, and a suite wants one group's
definitions or one definition of it. So a document is parsed only where its
text names the group asked for, and by libyaml, which takes a tenth of the time
of PyYAML's own parser.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, cast

import yaml

BUNDLE = Path(__file__).resolve().parents[1] / 'packages' / 'crds' / 'crds.yaml'


def definitions(group: str) -> list[dict[str, Any]]:
    """Every definition of `group`, as the cluster installs it."""
    named = re.compile(rf'\bgroup:\s*["\']?{re.escape(group)}\b')
    found = [
        document
        for text in re.split(r'^---$', BUNDLE.read_text(), flags=re.MULTILINE)
        if named.search(text)
        for document in cast('list[dict[str, Any]]', list(yaml.load_all(text, Loader=yaml.CSafeLoader)))
        if document['kind'] == 'CustomResourceDefinition' and document['spec']['group'] == group
    ]
    assert found, f'{BUNDLE} defines nothing of {group}'
    return found


def definition(name: str) -> dict[str, Any]:
    """The definition `name`, which is its plural and its group: `clusters.postgresql.cnpg.io`."""
    (found,) = [it for it in definitions(name.partition('.')[2]) if it['metadata']['name'] == name]
    return found
