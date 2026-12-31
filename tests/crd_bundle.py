"""The definitions of the custom resources the cluster runs, out of the bundle `update_crds` writes (`packages/crds/crds.yaml`).

The bundle is 8 MB of YAML, so it is parsed by libyaml, which takes a tenth of
the time of PyYAML's own parser, and once for the process.
"""

from __future__ import annotations

from functools import cache
from pathlib import Path
from typing import Any

import yaml

BUNDLE = Path(__file__).resolve().parents[1] / 'packages' / 'crds' / 'crds.yaml'


@cache
def _bundled() -> list[dict[str, Any]]:
    return list(yaml.load_all(BUNDLE.read_text(), Loader=yaml.CSafeLoader))


def definitions(group: str) -> list[dict[str, Any]]:
    """Every definition of `group`, as the cluster installs it."""
    found = [it for it in _bundled() if it['spec']['group'] == group]
    assert found, f'{BUNDLE} defines nothing of {group}'
    return found


def definition(name: str) -> dict[str, Any]:
    """The definition `name`, which is its plural and its group: `clusters.postgresql.cnpg.io`."""
    (found,) = [it for it in definitions(name.partition('.')[2]) if it['metadata']['name'] == name]
    return found
