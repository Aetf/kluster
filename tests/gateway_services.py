"""The gateway's proxy as a suite declares it, and a Caddyfile read back as the vhosts it serves.

The pins are placeholders: nothing here pulls an image, so a digest of the
right shape is all a declaration needs. `served` reads the rendered Caddyfile
as the directives each vhost's block holds.
"""

from __future__ import annotations

import re

import kluster.components.gateway.container as container
from kluster import conventions
from kluster.lib.versions import ImagePin

ACME_TOKEN = 'a-zone-scoped-token'

DIGEST = f'sha256:{"f" * 64}'
TAG = '7'


def pin(service: str) -> ImagePin:
    return ImagePin(repository=f'registry.invalid/installation/{service}', tag=TAG, digest=DIGEST)


def caddy(
    legacy: tuple[conventions.gateway.LegacyVhost, ...] = conventions.gateway.LEGACY_VHOSTS,
) -> container.CaddyService:
    """The proxy as the stack declares it, with the census a case is about."""
    return container.CaddyService(
        service=conventions.gateway.CADDY,
        pin=pin('caddy'),
        acme_token=ACME_TOKEN,
        vhosts=conventions.gateway.RESOLVERS,
        legacy=legacy,
    )


#: One `@name host <host>` matcher and the `handle` block it guards, which is
#: how the render spells a vhost. The body ends at the first closing brace back
#: at the block's own indentation.
VHOST_BLOCK = re.compile(
    r'^\t@(?P<matcher>\S+) host (?P<host>\S+)\n\thandle @(?P=matcher) \{\n(?P<body>.*?)\n\t\}$',
    re.MULTILINE | re.DOTALL,
)


def served(caddyfile: str) -> dict[str, tuple[str, ...]]:
    """Each vhost in the rendered Caddyfile, as the directives its block holds.

    Keyed by the name clients ask for. A directive is one line of the block
    with its indentation folded away, so a case reads what the block tells
    Caddy rather than how the template indents it.
    """
    return {
        match['host']: tuple(' '.join(line.split()) for line in match['body'].splitlines())
        for match in VHOST_BLOCK.finditer(caddyfile)
    }
