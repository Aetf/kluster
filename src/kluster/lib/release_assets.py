"""What GitHub serves: fetched through one session that asks again, and a release asset refused unless it is its pin's bytes.

Run by the stack program that applies a release manifest and by `update_crds`,
which renders definitions from one and reads others out of source trees
(docs/style/pulumi.md, "Layering", for why code both run lives in
`kluster.lib`). It imports no generated SDK, unlike `kluster.lib.k8s`:
`update_crds` is what regenerates `sdks/crds`, so it has to start when that SDK
does not import.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping

import requests
from requests.adapters import HTTPAdapter
from urllib3.util import Retry

from kluster.lib import Refused
from kluster.lib.versions import ManifestPin

__all__ = ('fetch', 'fetch_manifest')

#: How many times one request is sent again after a transport error. Few,
#: because a server that never answers costs each attempt its whole timeout.
RETRIES = 3

#: What spaces the retries, in seconds: `urllib3` sends the first at once, the
#: second after twice this and the third after four times this. So the last
#: attempt comes a minute of waits after the first, and a server that answers
#: again by then fails no run.
BACKOFF = 10

#: The longest a server's `Retry-After` is waited out, in seconds. GitHub asks a
#: client it limits to send nothing sooner, and `urllib3` alone waits up to six
#: hours.
RETRY_AFTER_MAX = 60

#: What is sent again: a connection that is not made, one that ends or falls
#: silent before the response's headers, the TLS handshake included, and a 429
#: or a 5xx. `total` alone bounds them, since `urllib3` counts a failed connect,
#: a failed read and a status apart, and a bound on each would add up. The last
#: status is handed back rather than raised, for `raise_for_status` to name.
TRANSPORT_RETRY = Retry(
    total=RETRIES,
    status_forcelist=frozenset({429, *range(500, 600)}),
    backoff_factor=BACKOFF,
    retry_after_max=RETRY_AFTER_MAX,
    raise_on_status=False,
)


def fetch(
    url: str, *, params: Mapping[str, str] | None = None, headers: Mapping[str, str] | None = None
) -> requests.Response:
    """The response at `url`, its body read whole, raised where its status is an error.

    A transport error is retried as `TRANSPORT_RETRY` says, each request of a
    redirect under a bound of its own. A body cut short is not, and raises: the
    adapter has handed the response over by the time it is read.
    """
    with requests.Session() as session:
        # Every prefix the session serves, copied because a mount reorders them.
        for prefix in list(session.adapters):
            session.mount(prefix, HTTPAdapter(max_retries=TRANSPORT_RETRY))
        response = session.get(url, params=params, headers=headers, timeout=60)
    response.raise_for_status()
    return response


def fetch_manifest(pin: ManifestPin) -> str:
    """The release asset a manifest pin names, refused unless its sha256 is the pin's.

    A release asset can be uploaded again under its tag, and the pin's sha256
    is what holds the tag to what was proposed. The whole body is held before
    it is checked, so nothing reads an asset whose digest has not matched. A
    mismatch is a refusal of bytes that arrived whole, so it is not fetched
    again. It names the pin's key, the URL and both digests, because the one
    thing the caller has to decide is whether the pin is stale or the download
    is not the asset it claims to be.
    """
    content = fetch(pin.url).content
    digest = hashlib.sha256(content).hexdigest()
    if digest != pin.sha256:
        raise Refused(f'{pin.key}: {pin.url} has sha256 {digest}, and the pin records {pin.sha256}')
    return content.decode()
