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
from requests.adapters import HTTPAdapter
from urllib3.util import Retry

from kluster.lib import Refused
from kluster.lib.versions import SourcePin

__all__ = ('fetch_pinned', 'fetch_source_files')

#: How many times one request is sent again after a transport error. The
#: errors worth outwaiting, a connection dropped on the way or one server of
#: many failing, are gone within seconds, and these spread over about six. An
#: outage that lasts longer fails the run that met it, which is run again. Few,
#: because a server that never answers costs each attempt its whole timeout.
RETRIES = 3

#: The longest a server's `Retry-After` is waited out, in seconds: the minute a
#: rate limit is commonly metered over. Without it `urllib3` waits as long as
#: the server names, up to six hours.
RETRY_AFTER_MAX = 60

#: What is sent again: a connection that is not made, one that ends or falls
#: silent before the response's headers, the TLS handshake included, and a 429
#: or a 5xx. `total` alone bounds them, since `urllib3` counts a failed connect,
#: a failed read and a status apart, and a bound on each would add up. The last
#: status is handed back rather than raised, for `raise_for_status` to name.
TRANSPORT_RETRY = Retry(
    total=RETRIES,
    status_forcelist=frozenset({429, *range(500, 600)}),
    backoff_factor=1,
    retry_after_max=RETRY_AFTER_MAX,
    raise_on_status=False,
)


def fetch_pinned(key: str, url: str, sha256: str) -> str:
    """The file at `url`, refused unless its sha256 is `sha256`, the digest the pin under `key` records.

    A file can be uploaded again under the name a pin reaches it by, and the
    sha256 is what holds the name to what was proposed. The whole body is held
    before it is checked, so nothing reads a file whose digest has not matched.
    A mismatch names the pin's key, the URL and both digests, because the one
    thing the caller has to decide is whether the pin is stale or the download
    is not the file it claims to be.

    A transport error is retried as `TRANSPORT_RETRY` says, each request of a
    redirect under a bound of its own. Two failures are not: a mismatch, which
    is a refusal of bytes that arrived whole, and a body cut short, which
    raises: the adapter has handed the response over by the time it is read.
    """
    with requests.Session() as session:
        # Every prefix the session serves, copied because a mount reorders them.
        for prefix in list(session.adapters):
            session.mount(prefix, HTTPAdapter(max_retries=TRANSPORT_RETRY))
        response = session.get(url, timeout=60)
    _ = response.raise_for_status()
    digest = hashlib.sha256(response.content).hexdigest()
    if digest != sha256:
        raise Refused(f'{key}: {url} has sha256 {digest}, and the pin records {sha256}')
    return response.content.decode()


def fetch_source_files(pin: SourcePin) -> list[str]:
    """Every file a source pin names, at its commit, in the pin's order, refused unless each sha256 is the pin's.

    Fetched by commit rather than by tag, since a tag can be moved and a commit
    cannot. The sha256 is checked all the same: the commit names the bytes only
    as far as whatever resolves the URL honors it, and the digest is checked on
    the bytes that arrived. Every file is held and checked before any is
    returned, so nothing reads one file of a pin whose other file has not
    matched. A bump renovate proposes moves the tag and the commit and leaves
    the digests as they were: it is refused where a file changed between the
    two tags, until a person records the new digest, and runs as it arrived
    where none did (docs/framework/pulumi.md §3.2).
    """
    return [fetch_pinned(pin.key, pin.url(path), expected) for path, expected in pin.files.items()]
