"""Regenerate the CRD bundle in `packages/crds` and the SDK in `sdks/crds` from the pinned chart set.

The chart set lives under `versions/`, read through `kluster.lib.versions`;
`pins` holds what only this script reads. `sources` turns the pins into CRD YAML
without touching a cluster, the selection into the bundle, and the definitions
that programs declare objects of into the SDK's manifest. `cli` writes the
manifest where `Pulumi.yaml`'s `packages:` block names it, with the bundle
beside it, and regenerates the SDK from that block with `pulumi install`, and
`record` writes beside them the pins the bundle was rendered from and the
Kubernetes minor it was rendered for. `cli` writes one file more, which nothing
is generated from: the volume snapshot definitions `k8s-base` installs
(`kluster.lib.snapshot_definitions`).
"""

from kluster.scripts.update_crds.cli import main  # noqa: ICN003 -- the package's interface: the console script's `main`

__all__ = ('main',)
