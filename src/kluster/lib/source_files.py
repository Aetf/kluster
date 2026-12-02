"""Files a pin records by sha256: fetched, and refused unless they are those bytes.

`fetch_pinned` is the one fetch a `versions:` pin's file goes through: a
manifest pin's release asset (`kluster.lib.release_assets`), and here a source
pin's files, for an upstream that publishes what is installed only in its
source tree.
The source files are fetched by the stack program that installs them;
`update_crds` fetches none (docs/framework/pulumi.md §4). Like
`kluster.lib.release_assets`, this module imports no generated SDK.
"""

from __future__ import annotations

import hashlib

import requests

from kluster.lib.versions import SourcePin

__all__ = ('PinnedDigestMismatch', 'fetch_pinned', 'fetch_source_files')


class PinnedDigestMismatch(ValueError):
    """A downloaded file is not the bytes its pin records."""


def fetch_pinned(key: str, url: str, sha256: str) -> str:
    """The file at `url`, refused unless its sha256 is `sha256`, the digest the pin under `key` records.

    A file can be uploaded again under the name a pin reaches it by, and the
    sha256 is what holds the name to what was proposed. The whole body is held
    before it is checked, so nothing reads a file whose digest has not matched.
    A mismatch names the pin's key, the URL and both digests, because the one
    thing the caller has to decide is whether the pin is stale or the download
    is not the file it claims to be.
    """
    response = requests.get(url, timeout=60)
    _ = response.raise_for_status()
    digest = hashlib.sha256(response.content).hexdigest()
    if digest != sha256:
        raise PinnedDigestMismatch(f'{key}: {url} has sha256 {digest}, and the pin records {sha256}')
    return response.content.decode()


def fetch_source_files(pin: SourcePin) -> list[str]:
    """Every file a source pin names, at its commit, in the pin's order, refused unless each sha256 is the pin's.

    Fetched by commit rather than by tag, since a tag can be moved and a commit
    cannot. The sha256 is checked all the same: the commit names the bytes only
    as far as whatever resolves the URL honors it, and the digest is checked on
    the bytes that arrived. Every file is held and checked before any is
    returned, so nothing reads one file of a pin whose other file has not
    matched. A bump renovate proposes is the stale case: it moves the tag and
    the commit, and the digests are a person's to record
    (docs/framework/pulumi.md §3.2).
    """
    return [fetch_pinned(pin.key, pin.url(path), expected) for path, expected in pin.files.items()]
