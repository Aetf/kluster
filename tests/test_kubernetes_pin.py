"""The Kubernetes pin stays where the pinned Talos release can take it, and short of every minor that is deferred.

`versions:kubernetes` is the release every node's machine configuration
names, and `versions:talos` the release the fleet runs. The pin is on the
minor of the Kubernetes release the Talos release defaults to, at that
default or after it, or on an earlier minor the release supports, and
nowhere else:

- Behind the default within its minor is red: the Talos pull request that
  moves the default moves the pin with it, and one that left the pin behind
  is caught here. Its chain runs `upgrade-k8s` on the release the nodes still
  run, which accepts every patch of its own minor.
- After the default within its minor is where the pin stands once it has
  taken a patch by itself, or a Talos pin has gone back alone. The Talos
  release accepts every patch of the minor, and the chain refuses to take
  Kubernetes back with a Talos pin (operations.md §2.1, §2.9).
- A minor after the default's is red: the Talos release refuses it. That is a
  pin moved ahead of the Talos release that defaults to it, or a Talos pin
  gone back once Kubernetes has moved on. One moved in the same pull request
  as that release passes here, and `upgrade-k8s` refuses it on the release the
  nodes still run (operations.md §2.9).
- The minor before the default's is what a Talos release onto the next
  minor leaves the pin on: the release the nodes still run refuses that
  minor, so the pin moves in a pull request of its own once every node runs
  the new release (operations.md §2.1).
- Further back is red unless every minor between the two is deferred by name
  (`kubernetes_upgrade.DEFERRED` in `kluster.scripts.kubernetes_upgrade`): any other was to be
  taken before the next Talos minor, since `upgrade-k8s` goes one minor at a
  time.

The default is read off the pinned release itself, as the `kube-apiserver`
tag `talosctl images default` lists, with the `talosctl` `mise.toml` pins;
`tests/test_talos_validate.py` holds that `talosctl` equal to
`versions:talos`. How far back a release goes is a constant here, since
`talosctl` prints it nowhere and `talosctl validate` does not judge it: a
node does, against the release it runs.
"""

from __future__ import annotations

from pathlib import Path

from talos_images import default_images

from kluster.lib.versions import Versions, read_versions
from kluster.scripts import kubernetes_upgrade

ROOT = Path(__file__).parent.parent

#: How many Kubernetes minors a Talos release supports, its default's among
#: them (`SupportedKubernetesVersions` in `pkg/machinery/constants/constants.go`,
#: the same in Talos v1.13.14, v1.14.9 and v1.15.0).
SUPPORTED_MINORS = 6


def test_the_pin_is_a_release_the_pinned_talos_release_takes() -> None:
    pins = Versions(read_versions(ROOT / 'versions'))
    pin = kubernetes_upgrade.Release.parse(pins.kubernetes)
    default = kubernetes_upgrade.Release.parse(default_images()['kube-apiserver'].tag)
    back = default.minor - pin.minor
    assert pin.major == default.major
    assert pin >= default if back == 0 else 0 < back < SUPPORTED_MINORS, (
        f'versions:kubernetes is {pin}; Talos {pins.talos} defaults to {default}, so the pin is {default}, '
        f'a later release on v{default.major}.{default.minor}, or a release on one of the '
        f'{SUPPORTED_MINORS - 1} minors before it'
    )
    between = [f'v{pin.major}.{minor}' for minor in range(pin.minor + 1, default.minor)]
    assert set(between) <= set(kubernetes_upgrade.DEFERRED), (
        f'versions:kubernetes is {pin}, and Talos {pins.talos} defaults to {default}: each minor between them is '
        'taken before that Talos release, or deferred by name in kluster.scripts.kubernetes_upgrade'
    )


def test_the_pin_is_short_of_every_deferred_minor() -> None:
    """A pin on a deferred minor moved ahead of what the minor waits for, or left the entry behind."""
    pin = kubernetes_upgrade.Release.parse(Versions(read_versions(ROOT / 'versions')).kubernetes)
    reached = [
        minor for minor in kubernetes_upgrade.DEFERRED if kubernetes_upgrade.Release.parse(f'{minor}.0')[:2] <= pin[:2]
    ]
    assert reached == [], f'versions:kubernetes is {pin}, and DEFERRED still names {", ".join(reached)}'
