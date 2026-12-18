"""The Kubernetes pin stays where the pinned Talos release can take it.

`versions:kubernetes` is the release every node's machine configuration
names, and `versions:talos` the release the fleet runs. The pin is either
the Kubernetes release the Talos release defaults to, or a release on the
minor before that default's, and nothing else:

- Within a minor the pin is the default, so the Talos pull request that
  moves the default moves the pin with it, and its chain runs `upgrade-k8s`
  on the release the nodes still run, which accepts every patch of its own
  minor. A pin behind the default within that minor is red here.
- The minor before the default's is what a Talos release onto the next
  minor leaves the pin on: the release the nodes still run refuses that
  minor, so the pin moves in a pull request of its own once every node runs
  the new release (operations.md §2.1). Two minors back is red.

The default is read off the pinned release itself, as the `kube-apiserver`
tag `talosctl images default` lists, with the `talosctl` `mise.toml` pins;
`tests/test_talos_validate.py` holds that `talosctl` equal to
`versions:talos`.
"""

from __future__ import annotations

from pathlib import Path

from talos_images import default_images

from kluster.lib.versions import Versions, read_project
from kluster.scripts.kubernetes_upgrade import Release

ROOT = Path(__file__).parent.parent


def test_the_pin_is_the_pinned_talos_releases_default_or_on_the_minor_before_it() -> None:
    pins = Versions(read_project(ROOT / 'Pulumi.yaml'))
    pin = Release.parse(pins.kubernetes)
    default = Release.parse(default_images()['kube-apiserver'].tag)
    a_minor_back = (pin.major, pin.minor + 1) == (default.major, default.minor)
    assert pin == default or a_minor_back, (
        f'versions:kubernetes is {pin}; Talos {pins.talos} defaults to {default}, '
        f'so the pin is {default} or a release on v{default.major}.{default.minor - 1}'
    )
