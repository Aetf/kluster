"""The clients a hand reading of the cluster runs stay on the cluster's lines.

`kubectl` is supported within one minor of the API server it talks to, and
the cluster runs the Kubernetes release `versions:kubernetes` pins. So the
`kubectl` pin's minor is that one: a move of the Kubernetes pin onto another
minor is red here until its pull request moves the `kubectl` pin.

Renovate offers each such client only releases on its pin's line: a rule in
`renovate.json5` names the client and carries an `allowedVersions` that
admits the pinned release and not the next line's first, so a toolchain pull
request never carries a release off the line. `cmctl` holds the line built
against the cert-manager line of the cluster's chart (its comment in
`mise.toml`); no offline source names that line, so only its bound is held
here.

The image whose `kubectl` the restore drills and the release of a claim's
image run is held to what `kubectl` supports, which is wider than a line:
its pins, and what its bound admits, are within one minor of
`versions:kubernetes`.

The bound is read by `allowed_versions` of `renovate_config.py`, as
`test_conda_pins.py` reads gawk's.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path
from typing import Any

import pytest
from renovate_config import allowed_versions, next_line, renovate_config

from kluster.lib.versions import IMAGE, Versions, read_versions

ROOT = Path(__file__).parent.parent

#: The `[tools]` key `mise.toml` pins kubectl under, which is also the name
#: renovate's mise manager gives the dependency.
KUBECTL = 'kubectl'

#: Every pin held to a line, by its `[tools]` key.
CLIENTS = (KUBECTL, 'cmctl')

#: The image that brings `kubectl` to a Job, tagged with its release.
KUBECTL_IMAGE = 'docker.io/alpine/k8s'


def pins() -> dict[str, Any]:
    return tomllib.loads((ROOT / 'mise.toml').read_text())['tools']


def minor(version: str) -> str:
    """The `<major>.<minor>` of a version, with or without its leading `v`."""
    major, minor_, *_ = version.removeprefix('v').split('.')
    return f'{major}.{minor_}'


def bound(key: str) -> re.Pattern[str]:
    """The `allowedVersions` of the one rule naming `key` alone, as a regular expression."""
    named = [
        line
        for rule in renovate_config()['packageRules']
        if rule.get('matchDepNames') == [key] and (line := allowed_versions(rule)) is not None
    ]
    assert len(named) == 1, f'{len(named)} rules bound {key}; renovate needs one'
    return named[0]


def test_kubectl_is_on_the_minor_of_the_pinned_kubernetes_release() -> None:
    release = Versions(read_versions(ROOT / 'versions')).kubernetes
    assert minor(str(pins()[KUBECTL])) == minor(release), f'versions:kubernetes is {release}'


@pytest.mark.parametrize('key', CLIENTS)
def test_a_clients_bound_admits_its_release_and_not_the_next_line(key: str) -> None:
    version = str(pins()[key])
    line = bound(key)
    assert line.search(version), f'{key}: the bound {line.pattern} refuses the pinned {version}'
    assert not line.search(next_line(version)), f'{key}: the bound {line.pattern} admits {next_line(version)}'


def test_the_kubectl_image_and_its_bound_stay_within_one_minor_of_the_pinned_kubernetes_release() -> None:
    """The API server supports a `kubectl` one minor either side of its own (https://kubernetes.io/releases/version-skew-policy/)."""
    files = read_versions(ROOT / 'versions')
    pins = Versions(files)
    major, server = map(int, minor(pins.kubernetes).split('.'))
    supported = {f'{major}.{it}' for it in range(server - 1, server + 2)}

    held = {pin.tag for name in files.names(IMAGE) if (pin := pins.image[name]).repository == KUBECTL_IMAGE}
    assert held
    assert {minor(tag) for tag in held} <= supported, f'versions:kubernetes is {pins.kubernetes}'

    line = bound(KUBECTL_IMAGE)
    admitted = {it for it in (f'{major}.{number}' for number in range(server + 10)) if line.search(f'{it}.0')}
    assert admitted == supported, f'the bound is {line.pattern}, and versions:kubernetes is {pins.kubernetes}'
