"""The volume snapshot definitions: the file `update_crds` writes and `k8s-base` installs.

It is external-snapshotter's own text at the release of the snapshot
controller's image (docs/framework/pulumi.md §3.2).
"""

from __future__ import annotations

from kluster.lib import workstation

__all__ = ('FILE_NAME', 'snapshot_definitions')

#: Beside the CRD bundle, in `packages/crds`.
FILE_NAME = 'snapshot-definitions.yaml'


def snapshot_definitions() -> str:
    """The committed definitions, as upstream wrote them."""
    return (workstation.repo_root() / 'packages' / 'crds' / FILE_NAME).read_text(encoding='utf-8')
