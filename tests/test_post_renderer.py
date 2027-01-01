"""The Helm post-renderer runs as `helm_chart` names it, and answers Helm by its exit."""

from __future__ import annotations

import sys

import process_sessions

from kluster.lib.definitions import without_prose
from kluster.lib.install_order import ordered

NAMESPACE = 'home'

ACCOUNT = f"""\
---
apiVersion: v1
kind: ServiceAccount
metadata: {{name: runner, namespace: {NAMESPACE}}}
"""

DEFINITION = """\
---
apiVersion: apiextensions.k8s.io/v1
kind: CustomResourceDefinition
metadata: {name: widgets.example.com}
spec:
  group: example.com
  names: {kind: Widget}
  versions:
    - name: v1
      schema: {openAPIV3Schema: {description: What a widget is., type: object}}
"""

WORKLOAD = f"""\
---
apiVersion: v1
kind: Pod
metadata: {{name: runner, namespace: {NAMESPACE}}}
"""

#: An object the workload has to be ordered behind, whose namespace cannot be told.
UNPLACED = """\
---
apiVersion: example.org/v1
kind: Gadget
metadata: {name: unplaced}
"""


def test_the_filter_runs_as_helm_chart_names_it() -> None:
    """`python -I -m`, the render on stdin and the namespace its argument: the render as it is installed on stdout, a refusal on stderr."""
    command = [sys.executable, '-I', '-m', 'kluster.lib.post_renderer', NAMESPACE]
    stream = ACCOUNT + DEFINITION + WORKLOAD

    filtered = process_sessions.run(command, input=stream.encode(), timeout=60, check=True)
    written = filtered.stdout.decode()
    assert written == ordered(without_prose(stream), NAMESPACE)
    assert 'What a widget is.' not in written

    refused = process_sessions.run(command, input=(UNPLACED + WORKLOAD).encode(), timeout=60)
    assert refused.returncode != 0
    assert refused.stdout == b''
    assert b"Gadget 'unplaced'" in refused.stderr
