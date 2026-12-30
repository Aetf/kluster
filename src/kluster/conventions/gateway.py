"""The gateway device: where its files live, what it runs, and under which names.

The device is the home site's router, and the one machine this program
configures through three doors at once (physical/gateway.md). What is here is
the half that is a decision of this repository: the paths the desired state
occupies, the account it is delivered as, the services the device runs and the
names they answer to.

Read qualified — `conventions.gateway.DATA_ROOT` — because the names in here
are short enough to be ambiguous on their own, and the module is what says
which machine they belong to (rfc-002 §3.1).
"""

from __future__ import annotations

from dataclasses import dataclass
from ipaddress import IPv4Address
from typing import ClassVar

from kluster.conventions.dns import ZONE_PRIMARY, ZONE_SHORT
from kluster.conventions.homelab import HOMELAB_HOST
from kluster.conventions.identity import CLUSTER_NAME
from kluster.conventions.site import CONTAINER_VLAN

#: The account the gateway is configured as. It has no other.
SSH_USER = 'root'

#: The key the device must present, pinned. Code rather than configuration for
#: the reasons the homelab host's pin already carries
#: (`conventions.HOMELAB_HOST_KEY`): a public key is not a secret, and a pin
#: typed in beside the client credential could be replaced by whoever could
#: already replace the credential. Being code is also what puts it in a
#: preview, which is where a reviewer checks the pin a session will be held to
#: — a secret-typed configuration value is redacted there (rfc-002 §11).
#: Stored in `authorized_keys` form — the bare `ssh-ed25519 AAAA…` blob, with
#: no host name in front of it — so it matches the device at whichever address
#: the session dials.
HOST_KEY = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAINrKKu2hnEHPUrWm4TEN40YFQVI3JEPfQQDUebNj0R4k'

#: The other half of the same handshake: the public key of the credential this
#: program opens the session with, which the device must hold for any of the
#: rest to be deliverable. Here for the same reasons `HOST_KEY` is — a public
#: key is not a secret, and code is what a preview shows — and the private half
#: is the provider's own configuration, read in its `configure` and nowhere
#: else (framework/pulumi.md §5.2).
#:
#: Stored as the whole `authorized_keys` line, comment included, because that
#: is what lands on the device and what the converger compares against: a line
#: differing only in its comment is a second key as far as the file is
#: concerned.
CLIENT_KEY = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIHbSmpDYOHlgjIfrVs9WZ7BAl7kgwpFqquLcqtJuK9iy kluster-physical@gw'

#: The gateway's desired-state root. `/data` is the one directory that survives
#: a firmware update, which is why everything this program puts on the device
#: lives under it (architecture.md §5.2); `on_boot.d` holds the scripts that
#: re-establish the services after one, with no expectation that Pulumi is
#: reachable at boot, and its path is fixed by the vendored `udm-boot.service`
#: rather than chosen here.
#:
#: `custom` is the single root everything else occupies: the executables, the
#: unit sources, the offline package cache, and whatever directory a layer of
#: the gateway asks for. Two roots rather than one because they answer to two
#: different owners — the boot chain's directory is upstream's, and everything
#: below `custom` is this program's.
#:
#: A changed `CUSTOM_ROOT` fails its `up`: each directory declared below it is
#: replaced delete-first, and the delete refuses one that is not empty, which
#: these are. The new root is declared beside the old one instead, and the old
#: one is retired once it is empty.
DATA_ROOT = '/data'
ON_BOOT_D = f'{DATA_ROOT}/on_boot.d'
CUSTOM_ROOT = f'{DATA_ROOT}/custom'

#: The port a resolver's interface and API answer on. Every declaration naming
#: that interface meets here: the caddy vhost that proxies each instance's
#: interface, the first-run setup the `dns` stack configures an instance with,
#: the overlay flow rule that admits a continuous-integration member to exactly
#: that port, and `resolver_api_url`, which is the address the `dns` stack
#: configures each instance at through that rule. It is a convention rather
#: than a constant each of them keeps, because they are free to disagree and
#: the failure is a resolver that answers nothing anyone asked it.
#:
#: **The value is the appliance's, and the declaration follows it.** Both
#: instances bind their interface to 80. The cutover carries each instance's
#: live configuration into its machine directory whole, and the listen address
#: the `dns` stack's setup declares is applied only in first run, to an instance
#: that has no configuration — so an instance that already has one never reads
#: it, and a value here other than the one the instances bind describes a
#: listener that does not exist.
#:
#: A resolver machine serves two ports, this one and DNS on 53, and nothing
#: else inside it may claim 80.
ADGUARD_API_PORT = 80

#: The gateway's own management ports, as reached over the overlay: the shell
#: the desired-state push writes through, and the controller API the firewall
#: resources call. Both terminate on the gateway itself. The overlay flow rules
#: admit `ci-physical` to exactly these ports, and the shell a `physical` join
#: waits for, which the workflows spell as text, has to be one the rules admit
#: (`test_workflow_shape`).
SSH_PORT = 22
UNIFI_API_PORT = 443


@dataclass(frozen=True)
class PlainUpstream:
    """A proxied vhost's upstream, reached over plain HTTP.

    There is nothing to configure beyond where it is: no transport, no
    certificate to trust, and no header to correct — which is why the two kinds
    of upstream are two types rather than one type with flags that only apply
    to half the rows.
    """

    host: str
    port: int

    #: What the render branches on: this kind has no transport to configure.
    self_signed: ClassVar[bool] = False

    @property
    def dial(self) -> str:
        """What `reverse_proxy` is given, with the scheme and port explicit."""
        return f'http://{self.host}:{self.port}'


@dataclass(frozen=True)
class SelfSignedUpstream:
    """A proxied vhost's upstream, reached over HTTPS on a certificate of its own.

    That certificate is not verified: the upstream is an appliance whose
    certificate is its own to choose and not this program's to replace, and
    what the client asked for is terminated at the proxy.
    """

    host: str
    #: Whether the upstream receives the client's `Host`. To an HTTPS upstream
    #: Caddy sends the upstream's own host unless the client's is named, where
    #: to a plain one it forwards the client's. The controller console requires
    #: the client's: it answers a WebSocket upgrade whose `Origin` does not
    #: match the request's `Host` with a 500, which blanks its own interface.
    pass_host_header: bool = False

    #: What the render branches on: this kind configures a transport.
    self_signed: ClassVar[bool] = True

    @property
    def dial(self) -> str:
        """What `reverse_proxy` is given. The scheme carries the port."""
        return f'https://{self.host}'


#: The controller console, served by the gateway's own reverse proxy rather
#: than by any service of the census below: what answers behind the name is the
#: device's own web server, on the self-signed certificate it presents there.
#:
#: It is dialed at the device's leg on the container VLAN, spelled from the
#: network rather than written out: that is the address the proxy's own default
#: route and `resolv.conf` already name, so the console, the route and the
#: resolver cannot disagree about where the device is. Not a loopback address,
#: which from the proxy's network namespace is the proxy itself, and not a LAN
#: name, which resolves to an address that moves with the delegated prefix.
VHOST_CONTROLLER = f'unifi.{ZONE_PRIMARY}'
#: The gateway's bare name. Over plain HTTP the proxy redirects it to the
#: console's vhost (physical/gateway.md §1). No certificate can cover it, so
#: the proxy serves it on no other scheme.
CONTROLLER_BARE_NAME = 'gw'
CONTROLLER_UPSTREAM = SelfSignedUpstream(host=str(CONTAINER_VLAN.require_gateway()), pass_host_header=True)

#: The controller site the UniFi resources are declared in. `default` is the
#: internal name whatever the site is labeled in the interface.
UNIFI_SITE = 'default'

#: The cluster VLAN as controller-side objects: the network the gateway serves
#: it as, and the firewall zone that network is alone in. The contrast with the
#: `lan` pool is the whole point — the VLAN is a network object *so that* it
#: can be named, and the pool is not one so that it cannot fight the host
#: routes.
#:
#: The controller already holds both objects under these names. The stack's
#: state holds each by its id, so a changed name renames the live object in
#: place (`filipowm/unifi` v1.1.0), and nothing is adopted or replaced for it.
UNIFI_NETWORK_CLUSTER = CLUSTER_NAME
UNIFI_ZONE_CLUSTER = CLUSTER_NAME

#: The controller's own objects the census names by id, as the controller
#: gave each (physical/gateway.md §4.2 rule 8). An adoption names its object
#: by id, as a plain value when it is declared, and a lookup by id fails the
#: preview by name where the site holds no such object, so the id is recorded
#: here: it is what the object is, and another id is another object. A lookup by
#: name would hold only where the name is stock, and no object here has such a
#: name: a network's is the console's to edit, and the gateway settings have
#: none.
#:
#: Each id is the `id` column of the object's row in the controller's own
#: database, `unifi-network`, which PostgreSQL serves on the device's port
#: 5434; a network's row also holds an `external_id`, the integration API's,
#: which names nothing here. The site's gateway settings, which the census
#: adopts, are the row of `config.setting` whose key is `usg`. The server LAN's
#: network object, the untagged network every site starts with, which a
#: reservation on the server LAN is keyed on, is the row of
#: `config.network_conf` named `Default`, and the IoT VLAN's, which its
#: policies are sourced from, the row whose VLAN is `IOT_VLAN`'s. The first
#: two read 2026-12-17, the third 2026-12-25. A Network release that gives the
#: controller's objects new ids moves every one, with the stack's state
#: (operations.md §2.8), and a network deleted in the console and made again
#: has a new id too.
UNIFI_SETTING_USG_ID = '015193af-4e6e-4604-82bc-1711f1b30c72'
UNIFI_NETWORK_SERVER_LAN_ID = '4cc635fa-d02c-4e36-8bf5-bb1e53396d6c'
UNIFI_NETWORK_IOT_ID = '9b822cac-ae2f-44f6-8a43-b5ba545a6895'


@dataclass(frozen=True)
class BridgedService:
    """A service on the container VLAN: it has an address, and may serve a name."""

    name: str
    #: Its static address on the container VLAN. Nothing outside this program
    #: assigns it: every bridged service takes it from the environment its own
    #: unit injects, and where the LAN needs to reach one, its leases already
    #: name it.
    address: IPv4Address
    #: The build the service runs, named as its registry repository names it
    #: (`image_repository`). Distinct from the service's own name because two
    #: services may be two instances of one build: the resolvers are.
    artifact: str
    #: The public name the gateway serves the service under, where it serves
    #: one. It is a name in a public zone that public resolvers do not answer
    #: for — the split-horizon rewrite steers LAN clients to it and no
    #: Cloudflare record is published (dns.md §4).
    vhost: str | None = None


@dataclass(frozen=True)
class HostNetworkService:
    """A service in the host's own network namespace: no address of its own.

    Its interface has to land in the main network namespace for the gateway to
    route through it (architecture.md §5.3), which also means there is nothing
    for the gateway to proxy a name to.
    """

    name: str
    #: The build the service runs, named as its registry repository names it
    #: (`image_repository`).
    artifact: str


ContainerService = BridgedService | HostNetworkService

#: The reverse proxy: the one service that answers for the device's own names.
CADDY = BridgedService(name='caddy', address=IPv4Address('10.0.5.180'), artifact='caddy')

#: The list of Sony's names to block for the PS4 alone, which the proxy makes
#: out of a list kept online, each line naming the PS4's addresses
#: (`conventions.PS4`, physical/gateway.md §1.7). Plain HTTP at the proxy's own
#: address, so that fetching it takes neither a name nor a certificate.
SONY_LIST_PATH = '/sony.txt'
SONY_LIST_URL = f'http://{CADDY.address}{SONY_LIST_PATH}'

#: The LAN's name service. Two instances because every lease on the LAN names
#: both, and a resolver each is what makes one of them replaceable. One build
#: behind both, and a pin each: what the two keys buy is proving a new resolver
#: build on one instance before the other (rfc-002 §11.1).
#:
#: Named individually as well as listed, so that a declaration that means one
#: instance names it rather than taking the first of a tuple.
ADGUARD_ALICE = BridgedService(
    name='adguard-alice',
    address=IPv4Address('10.0.5.3'),
    artifact='adguard',
    vhost=f'alice.{ZONE_PRIMARY}',
)
ADGUARD_BOB = BridgedService(
    name='adguard-bob',
    address=IPv4Address('10.0.5.4'),
    artifact='adguard',
    vhost=f'bob.{ZONE_PRIMARY}',
)

#: The pair in the order the design lists it.
RESOLVERS: tuple[BridgedService, ...] = (ADGUARD_ALICE, ADGUARD_BOB)


def resolver_api_url(resolver: BridgedService) -> str:
    """Where a program writes to one resolver's administration API.

    The one spelling of that address, so no resource configuring an instance
    can be aimed somewhere the port above does not describe. It is derived from the census entry
    rather than configured, which is what leaves the `dns` stack no endpoint
    key to set and nothing for a stale one to disagree with.

    Plain HTTP to the instance's address on the container VLAN, because that is
    exactly what the overlay flow rule admits a `dns` run to. The alternative --
    the instance's own `vhost` on the proxy -- would have the runner resolve a
    name that only a split-horizon rewrite answers, which is the thing the run
    is declaring.
    """
    return f'http://{resolver.address}:{ADGUARD_API_PORT}'


#: The port an instance in first run serves its setup wizard on, and nothing
#: else: it answers no DNS and its API port is closed until the setup has run.
#: The value is the appliance's own default web address, which the image's
#: arguments do not move and no environment variable does either, so a value
#: here other than 3000 names a port nothing listens on.
ADGUARD_SETUP_PORT = 3000


def resolver_setup_url(resolver: BridgedService) -> str:
    """Where a program reaches one resolver's setup wizard, which answers only while the instance is in first run.

    The `dns` stack asks it only when the instance's API port does not
    answer, and configures the instance through it only when it answers.
    """
    return f'http://{resolver.address}:{ADGUARD_SETUP_PORT}'


#: The overlay daemon: the one service in the host's own network namespace,
#: because the interface it creates has to be visible to the router that uses
#: it. It keeps the daemon's own name — the software is ZeroTier, and the
#: device's unit and image are named after it.
OVERLAY = HostNetworkService(name='zerotier', artifact='zerotier')

#: What the device runs. Each entry is named above as well, because a
#: declaration binds to the entry itself rather than looking one up by name
#: (rfc-002 §5.3); this tuple is for the readers that want the whole set —
#: the roster of unit names, the configuration completeness check.
SERVICES: tuple[ContainerService, ...] = (CADDY, *RESOLVERS, OVERLAY)

#: The contact the proxy's ACME account carries, and the key it is loaded by.
#: The value is not free: certmagic finds a stored account by its contact, so
#: this address finds the account the device already holds and any other address
#: misses, registers a fresh one, and abandons the account the cutover carries
#: across (gateway-cutover.md §1) — a role address instead of this personal one
#: would discard it silently. Declared rather than left out, because an absent
#: contact makes the proxy take the newest account directory in storage instead
#: of naming the one it means. Either way the block has one issuer: a `dns`
#: challenge names its own issuer configuration, so Caddy's second-issuer
#: fallback does not apply here.
ACME_CONTACT = 'aetf@unlimited-code.works'

#: The retiring LAN zone (dns.md §4.3), and the second wildcard the proxy holds
#: a certificate for. It is a name inside `ZONE_SHORT` rather than a zone of
#: its own at the registrar, so the DNS-01 challenge for it is written into
#: that zone: the token the device answers challenges with has to be scoped to
#: `ZONE_SHORT` for as long as the census below has a row in it, which is what
#: `derived.GATEWAY_ACME_ZONES` says and `test_derived` holds it to.
ZONE_LEGACY = f'lan.{ZONE_SHORT}'

#: The host the census below proxies to a port on: the homelab host, at the
#: address its reservation holds (`HOMELAB_HOST`), so the proxy resolves no
#: name to reach it. It is spelled once so that no two rows can disagree
#: about it.
LEGACY_UPSTREAM_HOST = str(HOMELAB_HOST.v4)


@dataclass(frozen=True)
class LegacyVhost:
    """One name under the retiring LAN zone that the proxy answers for meanwhile.

    A row is here because what answers behind the name has not moved yet. Under
    the retiring zone the proxy serves the names this census holds and refuses
    every other, so a name missing from it stops answering at the next apply.

    A row is deleted at the cut of the wave that migrates its application, in
    a change of its own once the application answers at its name under the
    primary zone, and the census is empty from Wave D's cut on — the same
    statement as the zone retiring (dns.md §4.3, migration.md §2).
    """

    #: The one label under `ZONE_LEGACY`; a wildcard certificate covers one.
    label: str
    upstream: PlainUpstream | SelfSignedUpstream
    #: Whether the proxy also answers the bare label and redirects it here.
    #: Carried by the names that are typed rather than followed from a link.
    bare_name: bool = False

    @property
    def host(self) -> str:
        """The name clients ask for."""
        return f'{self.label}.{ZONE_LEGACY}'


#: What the proxy still answers for under the retiring zone. Wave D's cut
#: deletes every row (migration.md §2).
LEGACY_VHOSTS: tuple[LegacyVhost, ...] = (
    # qBittorrent's interface, host-native and onboarded with seedwatch.
    LegacyVhost(
        label='bt',
        upstream=PlainUpstream(host=LEGACY_UPSTREAM_HOST, port=9876),
        bare_name=True,
    ),
    # seedwatch, onboarded with the qBittorrent it reconciles.
    LegacyVhost(label='seedwatch', upstream=PlainUpstream(host=LEGACY_UPSTREAM_HOST, port=8490)),
)

#: Where the container root filesystems are published: one registry repository
#: per build, under a namespace of this installation's own. A pin carries its
#: whole reference (`versions:image-gateway-…`), and this is what that
#: reference is *checked against* rather than what it is assembled from —
#: which is what keeps two services that must run one build from pointing at
#: two repositories (physical/gateway.md §1). Moving publication elsewhere is then an
#: edit here and to the pins, reviewed together.
#:
#: The device is the site's UDM and there is one of it, and each repository
#: holds that one architecture, so a pin names no platform.
IMAGE_NAMESPACE = 'ghcr.io/aetf/homelab-containers'


def image_repository(artifact: str) -> str:
    """The registry repository one service's build is published to."""
    return f'{IMAGE_NAMESPACE}/{artifact}'


def image_pin(service: ContainerService) -> str:
    """The name one service's root filesystem is pinned under, in the `image` kind.

    One key per service and not one per build: the resolvers run the same
    image, and separate keys are what let one of them move first
    (`versions.image`, rfc-002 §11.1). The device is in the name because the
    `versions:` namespace is the whole repository's.
    """
    return f'gateway-{service.name}'
