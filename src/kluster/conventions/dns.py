"""The zones this installation publishes in, the fronts app records point at, and the mail relay's DKIM key."""

from __future__ import annotations

from dataclasses import dataclass

ZONE_PRIMARY = 'unlimited-code.works'
#: The shortest zone, which holds the hosts' zone (`HOSTS_ZONE`), the public
#: site-uplink zone (`WAN_ZONE`), the overlay host block (`OVERLAY_ZONE`), and
#: the retiring LAN names (`conventions.gateway.ZONE_LEGACY`). It has a name of
#: its own because the declarations under it, the wildcard the gateway's proxy
#: holds under it, and the scopes of the tokens that write to it have to agree
#: on it.
ZONE_SHORT = 'ucw.phd'

#: The label the hosts' names sit under, in `ZONE_SHORT`: `<host>.h.ucw.phd`.
HOST_LABEL = 'h'

#: The hosts' zone (`h.ucw.phd`), where every home device's split-horizon
#: hostname lives: from the site gateway's leases by default, and from
#: `conventions.hosts` for the declared hosts. Never targeted by a non-split
#: public `CNAME` (declarative/dns.md §2).
HOSTS_ZONE = f'{HOST_LABEL}.{ZONE_SHORT}'

#: The label non-split public site uplinks sit under, in `ZONE_SHORT`:
#: `<host>.wan.ucw.phd`.
WAN_LABEL = 'wan'

#: The public site-uplink zone (`wan.ucw.phd`), where `kluster-ddns` maintains
#: non-split `A` and `AAAA` records for `UplinkHost` entries
#: (`conventions.hosts`), never rewritten by AdGuard Home
#: (declarative/dns.md §2, §3).
WAN_ZONE = f'{WAN_LABEL}.{ZONE_SHORT}'

#: The primary alone: every route's default, the cluster's and home site's
#: fronts, and the legacy VPS's anchor. A public record is published in a zone
#: only where a listener and a certificate answer for the name
#: (declarative/dns.md §2), and the primary is the only zone where both are
#: true of an application.
PRIMARY_ONLY = (ZONE_PRIMARY,)

#: The zones whose apex and `www` this installation serves: the primary and the
#: website co-host. This is the served scope and not every zone that carries an
#: apex record — the apex-and-`www` records reach `PARKED_ZONES` too, where the
#: legacy VPS answers instead. Beside that website the co-host serves names of
#: its own, which no other zone carries, and no name of an application the
#: primary serves; it could not carry one, because every such application holds
#: one SSO cookie domain and one portal URL, and registers its redirect URIs
#: against its own host names.
WEB_ZONES = (ZONE_PRIMARY, 'unlimitedcodeworks.xyz')

#: The two zones whose apex and `www` this installation holds and does not
#: serve. Those are copies addressed at the legacy VPS, answered by that
#: machine's catch-all rather than by anything of this installation's, and they
#: retire with the machine; what each zone's apex then carries is the CAA set
#: and nothing else (declarative/dns.md §2). No application is published in
#: either. `ZONE_SHORT` also holds the hosts' zone (`HOSTS_ZONE`,
#: `hosts.HOSTS`), the public site-uplink zone (`WAN_ZONE`), the overlay host
#: block (`OVERLAY_ZONE`), and the retiring `*.lan.ucw.phd` names the gateway's
#: proxy serves.
PARKED_ZONES = ('peifeng.phd', ZONE_SHORT)

#: The zone whose names something outside this installation serves: its mail,
#: which the registrar forwards. It carries no CAA, because nothing here
#: decides which authorities issue for it: that is decided where its names
#: are served, and the operator keeps it unpinned (`kluster-ops#703`). Who is
#: known to issue for it, and why it carries no pin of the edge's set either,
#: is declarative/dns.md §1.1. The name is the registrar's and the Cloudflare
#: zone's, both held outside this repository, so it is not this repository's
#: to rename.
ZONE_EXTERNALLY_ISSUED = 'jiahui.id'

#: Family zones — taxonomy only, so that `ALL_ZONES` reads. Nothing is
#: declared against this set.
ZONE_FAMILY = (ZONE_EXTERNALLY_ISSUED, 'jiahui.love')

#: Every zone the `dns` stack declares, which is what the program loops over.
ALL_ZONES = (*WEB_ZONES, *PARKED_ZONES, *ZONE_FAMILY)

#: An anchor is a name that exists to hold a public address, with a low TTL.
#: Apps are CNAMEs to one, so an address that moves touches no application's
#: record. The word says nothing of the label: a front's name (`FrontName`) is
#: an anchor too.
ANCHOR_TTL = 300


@dataclass(frozen=True)
class FrontName:
    """The anchor of a front several public names share.

    Only a CNAME points to it (declarative/dns.md §2). Carrying the zone on
    the value keeps every target fully qualified without each caller pasting a
    zone onto the label.
    """

    place: str
    """What the front leads into."""
    zone: str

    @property
    def label(self) -> str:
        """The name relative to its zone's apex."""
        return f'{self.place}.front'

    @property
    def name(self) -> str:
        return f'{self.label}.{self.zone}'


#: `kluster.front.unlimited-code.works`: the cluster's balancer.
FRONT_CLUSTER = FrontName('kluster', ZONE_PRIMARY)
#: `home.front.unlimited-code.works`: the home site's front on the internet,
#: declared in `dns` as a direct `CNAME` to `conventions.hosts.WORKER.public_name`
#: (`worker.wan.ucw.phd`), whose `A` and `AAAA` records `kluster-ddns` maintains
#: (declarative/dns.md §2).
FRONT_HOME = FrontName('home', ZONE_PRIMARY)

#: The overlay host block — private addresses in public DNS, an existing
#: deliberate practice. Its contents are the overlay roster, one record per
#: member, published under `OVERLAY_ZONE` in `ZONE_SHORT`. The label stays
#: `zt`: it is a published DNS name, and ZeroTier is the target system's own
#: word.
OVERLAY_LABEL = 'zt'

#: The overlay host zone (`zt.ucw.phd`), where every rostered overlay member's
#: `<label>.zt.ucw.phd` record and AdGuard rewrite live (declarative/dns.md §2, §3).
OVERLAY_ZONE = f'{OVERLAY_LABEL}.{ZONE_SHORT}'

#: The public half of the in-cluster mail relay's DKIM key, published as
#: `k8s._domainkey` in every mail zone. The private half is exim's, carried
#: from the legacy cluster as the sealed value `sealed.DKIM_EXIM` and never
#: minted here, so the key stays the one this record publishes. Two programs
#: agree on it: the `dns` stack publishes it, and `credentials derived
#: dkim-exim record` refuses to seal a private key whose public half is not
#: this one. A new key goes under a new selector, published beside this one
#: before any mail is signed with it (declarative/workloads.md §5).
DKIM_K8S = (
    'v=DKIM1; p='
    'MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAuj8B2gp8kvvHRtA2KTdu'
    '0YPxiEd494Sf3JFo8nC25bqR8ceNTXMimfRY/f3+1+hjm34hD2I1WsUy8wjLgyge'
    'CjpmZ/UJX9xRF6kW/FyHRml12e4eCq3qiN96++YN8LFh0Xi9Pkm/ION8vhLtCHdv'
    'MFUgp51Dyz8hwVl54Y/5zvGwxim3VvMy/zNmZelbablRB/kDfaR7EPe4r8z5TW2S'
    'F35VwhRP8ZR6I3tN7C7ivMhedSdj3GlpL3r0FQym0sNxeIsyeWeO4t/oEya0MP7i'
    'frXXN1+G5a2BnljcgvCdLP+wp6S//9XfrxPFqfXOxcFb483AW+T8zudxxJMjO+NH'
    'cQIDAQAB'
)
