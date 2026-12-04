"""Release assets a pin records by sha256: fetched, and refused unless they are those bytes.

Run by the stack program that applies a release manifest and by `update_crds`,
which renders definitions from one (docs/style/pulumi.md, "Layering", for why
code both run lives in `kluster.lib`). It imports no generated SDK, unlike
`kluster.lib.k8s`: `update_crds` is what regenerates `sdks/crds`, so it has to
start when that SDK does not import.
"""

from __future__ import annotations

from kluster.lib.source_files import fetch_pinned
from kluster.lib.versions import ManifestPin

__all__ = ('fetch_manifest',)


def fetch_manifest(pin: ManifestPin) -> str:
    """The release asset a manifest pin names, refused unless its sha256 is the pin's.

    Both readers read the same bytes and refuse the same substitution: a
    release asset can be uploaded again under its tag, and the pin's sha256 is
    what holds the tag to what was proposed. The fetch and the check are
    `kluster.lib.source_files.fetch_pinned`'s, the one every `versions:` pin's
    file goes through, which refuses a mismatch as `kluster.lib.Refused`.
    """
    return fetch_pinned(pin.key, pin.url, pin.sha256)
