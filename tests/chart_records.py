"""The record `update_crds` keeps of the value paths each pinned chart has, and the paths a component's values set.

What the suites hold the one to the other with: `test_chart_values.py` for each
chart `k8s-base` installs, and the suite of an application that installs one.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any, cast

from kluster.scripts.update_crds import record, sources

ROOT = Path(__file__).parent.parent


def chart_values_written() -> dict[str, dict[str, object]]:
    """`packages/crds/chart-values.json` as `update_crds` last wrote it."""
    path = sources.bundle_path(ROOT / 'Pulumi.yaml').parent / record.CHART_VALUES_FILE_NAME
    return cast('dict[str, dict[str, object]]', json.loads(path.read_text()))


def set_paths(values: Mapping[str, Any], prefix: tuple[str, ...] = ()) -> Iterator[tuple[str, ...]]:
    """Each path a component's values set: a non-empty map is walked into, anything else is a value at its path."""
    for key, value in values.items():
        path = (*prefix, key)
        if isinstance(value, Mapping) and value:
            yield from set_paths(cast('Mapping[str, Any]', value), path)
        else:
            yield path
