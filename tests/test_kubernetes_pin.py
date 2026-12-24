"""The Kubernetes pin stays where the pinned Talos release can take it.

`versions:kubernetes` is the release every node's machine configuration
names, and `versions:talos` the release the fleet runs. The pin is on the
minor of the Kubernetes release the Talos release defaults to, at that
default or after it, or on the minor before, and nowhere else:

- Behind the default within its minor is red: the Talos pull request that
  moves the default moves the pin with it, and one that left the pin behind
  is caught here. Its chain runs `upgrade-k8s` on the release the nodes still
  run, which accepts every patch of its own minor.
- After the default within its minor is where the pin stands once a Talos pin
  goes back alone. The older release accepts the pin for the same reason, and
  the chain refuses to take Kubernetes back with it (operations.md §2.1, §2.9).
- A minor after the default's is red: the Talos release refuses it. That is a
  pin moved ahead of the Talos release that defaults to it, or a Talos pin
  gone back once Kubernetes has moved on. One moved in the same pull request
  as that release passes here, and `upgrade-k8s` refuses it on the release the
  nodes still run (operations.md §2.9).
- The minor before the default's is what a Talos release onto the next
  minor leaves the pin on: the release the nodes still run refuses that
  minor, so the pin moves in a pull request of its own once every node runs
  the new release (operations.md §2.1).
- Two minors back is red: the pin was not moved before the next Talos minor,
  and `upgrade-k8s` goes one minor at a time.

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


def test_the_pin_is_at_or_after_the_talos_default_on_its_minor_or_on_the_minor_before() -> None:
    pins = Versions(read_project(ROOT / 'Pulumi.yaml'))
    pin = Release.parse(pins.kubernetes)
    default = Release.parse(default_images()['kube-apiserver'].tag)
    at_or_after = (pin.major, pin.minor) == (default.major, default.minor) and pin >= default
    a_minor_back = (pin.major, pin.minor + 1) == (default.major, default.minor)
    assert at_or_after or a_minor_back, (
        f'versions:kubernetes is {pin}; Talos {pins.talos} defaults to {default}, so the pin is {default}, '
        f'a later release on v{default.major}.{default.minor}, or a release on v{default.major}.{default.minor - 1}'
    )
