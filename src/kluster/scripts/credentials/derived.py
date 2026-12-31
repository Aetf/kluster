"""The derived credentials (docs/credentials.md §3): minted from a seed, pushed to a slot.

One function per register row, each of them open the slot -> account check ->
mint -> push -> verify -> retire inside a single run (`Delivery.deliver`), and
therefore idempotent: rotating a row is re-running it. The account check is
there where `conventions` records that platform's account, which
`docs/credentials.md` §4 states along with the rest of the shape. Nothing here
ever writes to the kit — a derived credential in the offline store would be the
staging area §1 rule 2 forbids.

**No row spells its steps in the right order, because no row orders them.** A
mint returns a `Delivery` (`delivery.py`), which keeps the credential behind
`deliver` — that opens the slot, mints, pushes and only then retires — so
reaching for the value directly is a type error rather than a shortcut. What
that buys, and what a failed push costs instead, is the register's to say.

A row appears here when it has a slot to be delivered into: a mint with no
slot would be exactly the parked secret the register rules out.

**A row that mints into a stack finds that stack's passphrase and backend
first**, and that the backend holds the stack: the environment finds a
passphrase only when a stack asks for it, and a mint that went first would
leave its credential live at the provider when the passphrase is then
refused, or when the fill finds no backend, or no stack, to write to
(`_stack_in_reach`; a seal's declaring stack is held to the same
before it is read).

Which slot a row is pushed into follows from what consumes it. A stack's
credential goes into that stack's committed configuration, where the program
reads it before it can run -- the state-backend appliance's OCI key included,
which the `state-backend` stack builds its OCI provider from. A credential the
cluster consumes is sealed to the cluster instead and its ciphertext written
in the clear into the configuration of the stack that declares it
(`sealing.py`): the DNS-01 token cert-manager answers challenges with, the
OCI key the pull of OCI's volume and VNIC metrics reads with (`oci_metrics`), the
OCI key the state backend's address is read with (`oci_address_reader`),
and the backup buckets' writer keys, which `physical` mints and this side
seals out of that stack's state into `apps`, or into `k8s-base` for a namespace
the platform holds and for the etcd snapshots (`b2_writer_seal`), and the
etcd snapshots' read-only key the same way into `k8s-base`
(`b2_reader_seal`); Authelia's
storage encryption key and the alerts and the trigger App's private keys, each
escrowed and sealed from the escrow (`authelia_storage_key_seal`,
`github_alerts_key_seal`, `github_trigger_key_seal`);
the client bundle the state table's daily
upkeep reaches the state backend with, issued from the escrowed CA
(`state_backend_upkeep`); the state dumps' freshness key
(`b2_freshness_dumps`); the archive bucket's writer key
(`aws_archive_writer`); and the etcd
restore-verify's age identity, drawn here (below).

The drill age identity is drawn here rather than minted anywhere, as the
appliance's SSH host key below is; its consumer is the ops repository's
rebuild drill. It is `generate` in the
command tree because no provider issues it, and it is not an escrow label
because every dump it opens is also encrypted to an escrowed generation
(credentials.md §2.2) — so its private half goes to the ops-repo Environment
through the same GitHub sink every other GitHub secret takes, and its public
half to a committed file the appliance's recipient list appends.

The etcd restore-verify's age identity is drawn here too, and is the drill
identity's counterpart for the cluster: its own key, so that neither drill
opens what the other's contract leaves out (credentials.md §1 rule 4). Its
consumer is in the cluster, so its private half is sealed into `k8s-base`
rather than pushed to a forge, and its public half goes to a committed file
for the etcd snapshots to be encrypted to, by a read of that file which
lands after it (`etcd_drill_age_identity`; credentials.md §1 rule 6). One run
writes both, and reaches `k8s-base` for the write, under its passphrase's
workstation slot, and nothing in the kit.

The drill's other row is one command over two mints: the OCI key that
administers the drill compartment and the B2 key that reads the dump prefix
are minted by the same two shapes the `physical` rows use, and every carrier
lands in that same Environment through the sink. One row, because the census
keys map rows by the command that produces them; two mints, because the two
platforms' seeds are two kit entries and a failure on one must leave the
other's predecessor live.

**The `state-backend` stack's rows fill the configuration its program reads.**
The stack keeps its state committed (framework/pulumi.md §3.3) and its
program is rfc-006 §4's, so its rows are its providers' credentials and the
stable keys that program renders the box from: its own OCI key and B2
management key, minted like `physical`'s under names of their own; the server
key and certificate, issued from the escrowed CA; and the SSH host key, drawn
here, whose public half is committed beside the Butane template. Each refuses before anything is minted while the stack has
no checkpoint, since the stack's first `stack init` goes through the
`operator-stack` driver and nothing here creates it. Beside them, a backup
generation's `generate` writes that generation's public half into the
committed recipients file, which is how the box's recipients stop needing the
kit (`backup_age_recipient`).

**The sealing key's row is the cluster's own key, escrowed.** Its generations
are filed by `import`, for a key a controller already drew, and by
`generate`, which draws one of the same kind; each writes the newest
generation's certificate into the committed file, the public half of the
newest generation (`conventions.SEALING_CERTIFICATE`). `restore` makes a
cluster hold the escrow's generations and its controller serve the newest,
through the API server and by no stack, since a stack would hold the key
where every pull request's preview opens it (`sealing.restore_plan`);
`check` opens every ciphertext the stack files hold with the escrowed
generations, offline, which is the property the row is for.

The freshness key's row is the B2 half of that on its own, narrowed to a
listing, and its one consumer is the cluster's dump-age check, which reads
the dump prefix's age. It takes the key sealed, as every credential the
cluster consumes is, and lands after the ciphertext (credentials.md §1 rule
6). The mint retires the key it replaces only once the ciphertext is written
(`b2_freshness_dumps`). The value's whole power is a listing of names.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import functools
import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pulumi.runtime import rpc

from kluster.lib import bundle, stack_environment
from kluster.lib import workstation as lib_workstation
from kluster.lib.state_backend import committed
from kluster.lib.state_backend import settings as appliance_settings

from ... import conventions
from ..state_backend import config as appliance
from . import age, aws, b2, cloudflare, entries, escrow, github_secrets, kdbx, oci_iam, pki, pulumi_config, sealing
from .delivery import Delivery

log = logging.getLogger(__name__)


#: The stack that manages the installation's DNS records, one of the stacks the
#: slot map's zones row delivers its token into.
ZONES_STACK = conventions.STACK_NAMES.dns

#: The stack that declares the forge itself, and therefore the slot the GitHub
#: admin token is delivered into. Nothing here mints that token -- it is made by
#: hand in the GitHub UI (`devices.py`) -- but the stack it is delivered to is
#: named here beside the others, so every row that delivers into a stack reads
#: it from one module, under the role that stack plays for the row.
GITHUB_STACK = conventions.STACK_NAMES.github

#: The zones the gateway may answer a DNS-01 challenge in, and the whole of the
#: scope its token is minted with.
#:
#: The primary alone, because every name its caddy serves over HTTPS is under
#: it: the controller console and both resolver interfaces. It is deliberately
#: narrower than the zones token's: the gateway issues for itself, and a
#: credential on a device the cluster cannot re-seal carries no reach it does
#: not use.
#:
#: It is what the next mint asks for. The token in the slot keeps the scope it
#: was minted with, and when it is minted again is physical/gateway.md §1.5's.
#:
#: Stated here rather than imported from `kluster.components.gateway`, which would drag
#: the Pulumi SDKs into `credentials --help`; a test holds the two equal
#: instead, so a vhost moved to another zone fails there.
GATEWAY_ACME_ZONES = (conventions.ZONE_PRIMARY,)

#: Where the `physical` stack reads the gateway's ACME token before writing it
#: onto the device beside the nspawn unit it belongs to
#: (`components/gateway/container.py`).
#: Bare, and therefore in this project's namespace, for the reason the zones
#: token's key is (`conventions.CLOUDFLARE_API_TOKEN`): nothing but this
#: repository's own programs read it, and the prefix `pulumi config set`
#: applies is the one `pulumi.Config()` resolves against.
GATEWAY_ACME_KEY = 'gatewayAcmeToken'

#: The zone the gateway's dynamic DNS client may edit, and the whole of its
#: token's scope: the one that holds `host.public_name` for every entry in
#: `conventions.hosts.ddns_entries()` — today `homelab.h.ucw.phd` under
#: `HOSTS_ZONE` and `worker.wan.ucw.phd` under `WAN_ZONE`, both in
#: `ZONE_SHORT`. Cloudflare scopes a token to a whole zone, so what else that
#: zone holds is what the token can reach beyond its records, and that is why
#: those host records live in `ZONE_SHORT` rather than in the primary.
#:
#: Stated here rather than read off the names, so that a name moved to another
#: zone does not take the token's reach along: a test holds the two equal, and
#: such a move fails there.
GATEWAY_DYNDNS_ZONES = (conventions.ZONE_SHORT,)

#: The `physical` stack's key for the gateway's dynamic DNS token. Bare, for
#: the reason `GATEWAY_ACME_KEY` is.
GATEWAY_DYNDNS_KEY = 'gatewayDyndnsToken'

#: The stack that runs on the cloud account and the backup account and that
#: declares the gateway's services, and therefore the slot the OCI, B2 and
#: gateway credentials are delivered into.
#:
#: Not an argument, unlike the zones token's stack. What each of those rows
#: mints is named after the row -- one IAM user, one B2 key name, one
#: Cloudflare token -- and the mint retires every other credential of that
#: name, so a delivery aimed somewhere else would revoke this stack's live
#: credential on its way to filling another stack's slot. Identity is fixed,
#: so delivery is too.
PHYSICAL_STACK = conventions.STACK_NAMES.physical

#: Where the `physical` stack reads the OCI signing configuration. Bare, and
#: therefore in this project's namespace, for the reason the zones token's key
#: is (`conventions.CLOUDFLARE_API_TOKEN`): the provider is built by the stack
#: program from these values rather than configured by an ambient namespace
#: (rfc-002 §8.1), so the keys belong to the program that reads them and to no
#: provider.
#:
#: Neither the region, nor the tenancy, nor the compartment is among them. All
#: three are facts about the account rather than parts of the signing
#: configuration — the region and the tenancy OCID are permanent per account
#: and the compartment is a boundary this program decides — so all three live
#: in `conventions` and the stack reads them there.
OCI_USER_KEY = 'ociUserOcid'
OCI_FINGERPRINT_KEY = 'ociFingerprint'
OCI_PRIVATE_KEY_KEY = 'ociPrivateKey'

#: Where the backup bucket reads its account's key pair, in the same namespace
#: and for the same reason.
B2_KEY_ID_KEY = 'b2ApplicationKeyId'
B2_KEY_KEY = 'b2ApplicationKey'

#: The stack the archive bucket is declared by, and so the slot its management
#: key is delivered into. Fixed, for the reason `PHYSICAL_STACK` is.
ARCHIVE_STACK = conventions.STACK_NAMES.apps

#: The operator stack that declares the state-backend appliance, and therefore
#: the slot its own B2 management key, its server key and certificate and its
#: SSH host key are delivered into. Fixed, for the reason `PHYSICAL_STACK` is.
STATE_BACKEND_STACK = conventions.STACK_NAMES.state_backend

#: Where the `state-backend` stack reads the server's TLS key, its certificate
#: and the CA's certificate, and the box's SSH host key. Bare, in this
#: project's namespace, for the reason the zones token's key is
#: (`conventions.CLOUDFLARE_API_TOKEN`). The key and
#: the host key are secrets; the two certificates are public, and sit in the
#: clear so that a reviewer reads what a reissue changed (rfc-006 §5).
SERVER_KEY_KEY = 'serverKey'
SERVER_CERT_KEY = 'serverCertificate'
CA_CERT_KEY = 'caCertificate'
HOST_KEY_KEY = 'sshHostKey'

#: The files committed beside the Butane template that the rows below write,
#: where the stack reads them (`kluster.lib.state_backend.committed`, which
#: holds their readers). The box's SSH host key, public half: what
#: `state-backend ssh` pins, and what a reader compares a fingerprint against
#: without the passphrase.
HOST_KEY_FILE = committed.HOST_KEY
#: The backup generations' public halves, one line per generation the box
#: encrypts its dumps to: the escrow label, then the recipient.
BACKUP_RECIPIENTS_FILE = committed.BACKUP_RECIPIENTS
#: The etcd restore-verify's age identity, public half, committed for the
#: cluster's etcd snapshots to be encrypted to; its row is
#: `ETCD_DRILL_AGE_IDENTITY_ROW`.
ETCD_DRILL_RECIPIENT_FILE = conventions.ETCD_DRILL_RECIPIENT

#: The names these rows carry on the command line and in the slot map. One
#: string per row, defined here because this is where the mint lives: the map
#: imports them (`slots.py`), so a row cannot be spelled one way in the tree
#: and another way in the register's machine-readable half. Each is the
#: function below it with `-` where the identifier has `_`, which is the whole
#: of the convention.
ZONES_ROW = 'cloudflare-zones'
GATEWAY_ACME_ROW = 'cloudflare-gateway-acme'
GATEWAY_DYNDNS_ROW = 'cloudflare-gateway-dyndns'
DNS01_ROW = 'cloudflare-dns01'
B2_WRITER_ROW = 'b2-writer'
B2_READER_ROW = 'b2-reader'
OCI_PHYSICAL_ROW = 'oci-physical'
OCI_STATE_BACKEND_ROW = f'oci-{conventions.STATE_BACKEND}'
OCI_METRICS_ROW = 'oci-metrics'
OCI_ADDRESS_READER_ROW = 'oci-address-reader'
B2_MANAGEMENT_ROW = 'b2-management'
DRILL_AGE_IDENTITY_ROW = f'{conventions.DRILL}-age-identity'
DRILL_CREDENTIALS_ROW = f'{conventions.DRILL}-credentials'
ETCD_DRILL_AGE_IDENTITY_ROW = f'{conventions.sealed.ETCD_DRILL_IDENTITY.name}-age-identity'
B2_FRESHNESS_DUMPS_ROW = 'b2-freshness-dumps'
AWS_ARCHIVE_MANAGEMENT_ROW = 'aws-archive-management'
AWS_ARCHIVE_WRITER_ROW = 'aws-archive-writer'
B2_STATE_BACKEND_MANAGEMENT_ROW = f'b2-{conventions.STATE_BACKEND}-management'
STATE_BACKEND_SERVER_ROW = f'{conventions.STATE_BACKEND}-server'
STATE_BACKEND_HOST_KEY_ROW = f'{conventions.STATE_BACKEND}-host-key'
STATE_BACKEND_UPKEEP_ROW = f'{conventions.STATE_BACKEND}-upkeep'
#: The escrowed rows whose values are sealed to the cluster, each from the
#: escrow (`authelia_storage_key_seal`, `github_alerts_key_seal`,
#: `github_trigger_key_seal`). Each name is its escrow label's
#: (`escrow.row_name`), as every escrowed row's is.
AUTHELIA_STORAGE_KEY_ROW = escrow.row_name(escrow.AUTHELIA_STORAGE_KEY)
GITHUB_ALERTS_KEY_ROW = escrow.row_name(escrow.ALERTS_KEY)
GITHUB_TRIGGER_KEY_ROW = escrow.row_name(escrow.TRIGGER_KEY)
SEALING_KEY_ROW = escrow.row_name(escrow.SEALING_KEY)

#: The sealing key's certificate, committed (`conventions.SEALING_CERTIFICATE`).
SEALING_CERTIFICATE_FILE = conventions.SEALING_CERTIFICATE


def _drill_slot(name: str) -> github_secrets.Slot:
    """One secret in the ops repository's `drill` Environment, read by the rebuild drill and by nothing else (ci.md §3).

    The name carries the Environment as a prefix. Inside a job an Environment
    secret shadows a repository secret of the same name, and the ops
    repository is to hold both kinds (credentials.md §3), so an ops-repo
    Environment secret is named `<ENVIRONMENT>_<what>`; a test holds every
    such slot in the map to it.
    """
    return github_secrets.Slot(
        repository=conventions.forge.OPS.full_name, name=name, environment=conventions.forge.DRILL.name
    )


#: Where the drill age identity's private half lands. One value, imported by
#: the slot map, so the sink the generator pushes to and the target the
#: register advertises cannot be two addresses; the five below are the same
#: arrangement for the drill's OCI and B2 keys.
DRILL_AGE_IDENTITY_SLOT = _drill_slot('DRILL_AGE_IDENTITY')

#: The drill's OCI signing configuration, the three carriers `_push_api_key`
#: writes for a stack, as Environment secrets: the user OCID the key signs
#: as, the fingerprint computed from the key at push time so the two cannot
#: disagree, and the PEM. The tenancy, the region and the compartment are not
#: among them, for the reason they are not config keys either: all three are
#: `conventions`, and the workflow that assembles a signing configuration out
#: of these reads them from the checkout it pins.
DRILL_OCI_USER_SLOT = _drill_slot('DRILL_OCI_USER_OCID')
DRILL_OCI_FINGERPRINT_SLOT = _drill_slot('DRILL_OCI_FINGERPRINT')
DRILL_OCI_PRIVATE_KEY_SLOT = _drill_slot('DRILL_OCI_PRIVATE_KEY')
DRILL_OCI_SLOTS = (DRILL_OCI_USER_SLOT, DRILL_OCI_FINGERPRINT_SLOT, DRILL_OCI_PRIVATE_KEY_SLOT)

#: The drill's B2 key, both halves: the id names the one key of that name the
#: account holds, and the pair is one credential.
DRILL_B2_KEY_ID_SLOT = _drill_slot('DRILL_B2_KEY_ID')
DRILL_B2_KEY_SLOT = _drill_slot('DRILL_B2_KEY')
DRILL_B2_SLOTS = (DRILL_B2_KEY_ID_SLOT, DRILL_B2_KEY_SLOT)

#: The two halves of the drill's credentials, as `--only` names them: the
#: platform each key is minted at.
DRILL_OCI_HALF = 'oci'
DRILL_B2_HALF = 'b2'
DRILL_HALVES = (DRILL_OCI_HALF, DRILL_B2_HALF)

CLOUDFLARE_SEED_ENTRY = entries.SEEDS['cloudflare'].entry
OCI_SEED_ENTRY = entries.SEEDS['oci'].entry
B2_SEED_ENTRY = entries.SEEDS['b2'].entry
AWS_SEED_ENTRY = entries.SEEDS['aws'].entry


def _stack_in_reach(stack: pulumi_config.Stack) -> None:
    """Find `stack`, and the passphrase and the backend it is opened with, refusing as it would itself, before a mint.

    The environment looks for a stack's passphrase only when that stack is
    first asked for (`lifecycle.environment`), so whatever it refuses for that
    stack is refused there: today, a workstation slot that cannot be read, a
    kit with no recovery key, a label with nothing filed under it, or a
    machine that cannot give the operator passphrase. For a row that mints
    and then writes its stack, that is after the mint, with the new
    credential live at its provider and in no slot. Asked first, every such
    refusal fires before anything is minted, and a successful run finds the
    passphrase once: the environment keeps what it found for the run. The
    backend is held the same way (`pulumi_config.Stack.require_backend`): on
    a machine with no client bundle a stack whose state is in the state
    backend has none, and every `pulumi` run against it is refused, the
    fill's included, which comes after the mint.

    A passphrase found is not yet one that opens the stack: a workstation
    slot written before a rotation filed on another workstation gives the
    earlier generation, which the fill would meet as `incorrect passphrase`.
    So the passphrase is held to the stack file's salt as well
    (`pulumi_config.Stack.require_passphrase`), which first refuses a stack
    the backend does not hold: no mint makes a stack
    (`pulumi_config.Stack.require_held`).
    """
    log.info('finding the passphrase and the backend the %s stack is opened with', stack.name)
    stack.require_backend()
    stack.require_passphrase()


def _deliverable(stack: pulumi_config.Stack) -> None:
    """Refuse a delivery aimed anywhere but a stack of this project that is there to take it.

    The zones row is the one row delivered into more than one stack, and the
    mint retires every other token of the row's name once the new one is in
    all of them: a stack that cannot take it would fail the run part-way. So
    the name has to be one the project declares (`conventions.STACK_NAMES`),
    and the stack has to be there and open (`_stack_in_reach`). Both are asked
    before the seed is read and before anything is minted, so a refusal here
    leaves no token live at the provider.
    """
    if stack.name not in conventions.STACK_NAMES:
        raise pulumi_config.SlotRefused(
            f'{stack.name!r} is no stack of this project, so nothing would read a token delivered there; '
            f'the stacks are {", ".join(sorted(conventions.STACK_NAMES))}'
        )
    _stack_in_reach(stack)


def cloudflare_zones(
    kit: kdbx.KdbxStore, *, stacks: Sequence[pulumi_config.Stack], seed_entry: str = CLOUDFLARE_SEED_ENTRY
) -> None:
    """Mint the zones token from the seed and install it in every stack that reads it.

    The scope is the installation's zones as `conventions` lists them, so adding
    a zone there and re-running is the whole procedure for widening it.

    The token is the whole of the delivery. Which account those zones live in
    is a fact this program already holds (`conventions.CLOUDFLARE_ACCOUNT`),
    and a fact with one home is not copied into a second — so the mint proves
    the account it is about to issue into is that one, and refuses before
    anything exists if it is not (`cloudflare.verify_account`).

    **One token, every stack, one retirement.** `stacks` are the zones row's
    slots (the slot map's `PulumiConfig` targets, which the command builds them
    from), and the one minted token is written into each of them before the
    token it supersedes is retired. Retirement matches on the token's name, so
    a run per stack would revoke the first stack's token while filling the
    second; and a write that fails part-way retires nothing, leaving every
    stack it had not reached on the token that still works. Each stack is held
    to `_deliverable` before anything is minted.
    """
    if not stacks:
        raise pulumi_config.SlotRefused(f'the {ZONES_ROW} row names no stack to deliver its token into')
    zones = conventions.ALL_ZONES

    def every_stack_deliverable() -> None:
        for stack in stacks:
            _deliverable(stack)

    def fill_every_stack(token: cloudflare.ZoneToken) -> None:
        for stack in stacks:
            stack.fill(
                secret={conventions.CLOUDFLARE_API_TOKEN: token.value},
                plain={},
                holds=f'a token scoped to {", ".join(zones)}',
            )

    _ = Delivery.deliver(
        open_slot=every_stack_deliverable,
        mint=lambda: cloudflare.mint_zone_token(
            cloudflare.Session.from_entry(kit, seed_entry), role=cloudflare.ZONES, zones=zones
        ),
        push=fill_every_stack,
    )


def _gateway_token(
    kit: kdbx.KdbxStore,
    *,
    stack: pulumi_config.Stack,
    role: cloudflare.Role,
    zones: Sequence[str],
    key: str,
    seed_entry: str,
) -> str:
    """Mint one token of the gateway's own from the seed into `stack`'s config, under `key`. Returns its id.

    Only the token is delivered: its consumer signs with it and never names an
    account. The account is still proven, because every mint holds the account
    it is about to issue into against `conventions.CLOUDFLARE_ACCOUNT` before
    it creates anything (`cloudflare.verify_account`) — a check that ran per
    row would be one a further row could forget, and forgetting it here would
    put a live token in a foreign account that nothing records and nobody
    revokes.

    Which stack takes it is not a choice, for the reason `PHYSICAL_STACK`
    states: the token is named after its row and the mint retires every other
    token of that name, so a delivery aimed elsewhere would revoke the
    gateway's live credential on its way to filling a different stack's slot.
    The stack's passphrase and backend are found before the seed is read
    (`_stack_in_reach`).
    """
    delivered, _ = Delivery.deliver(
        open_slot=lambda: _stack_in_reach(stack),
        mint=lambda: cloudflare.mint_zone_token(cloudflare.Session.from_entry(kit, seed_entry), role=role, zones=zones),
        push=lambda token: stack.fill(
            secret={key: token.value},
            plain={},
            holds=f'{role.name} ({token.token_id}), scoped to {", ".join(zones)}',
        ),
    )
    return delivered.token_id


def cloudflare_gateway_acme(
    kit: kdbx.KdbxStore, *, stack: pulumi_config.Stack, seed_entry: str = CLOUDFLARE_SEED_ENTRY
) -> str:
    """Mint the gateway's ACME token from the seed into a stack's config. Returns its id.

    The gateway buys the certificates for its own vhosts over a DNS-01
    challenge, with a credential separate from cert-manager's on purpose: two
    issuers that have to survive each other's outage do not share one, and the
    device holding this half is the one machine the cluster cannot re-seal. So
    this is a second token from the same seed, scoped to `GATEWAY_ACME_ZONES`
    and to nothing else.
    """
    return _gateway_token(
        kit,
        stack=stack,
        role=cloudflare.GATEWAY_ACME,
        zones=GATEWAY_ACME_ZONES,
        key=GATEWAY_ACME_KEY,
        seed_entry=seed_entry,
    )


def cloudflare_gateway_dyndns(
    kit: kdbx.KdbxStore, *, stack: pulumi_config.Stack, seed_entry: str = CLOUDFLARE_SEED_ENTRY
) -> str:
    """Mint the gateway's dynamic DNS token from the seed into a stack's config. Returns its id.

    The credential `kluster-ddns` keeps the `A` and `AAAA` records of
    `host.public_name` for each entry in `conventions.hosts.ddns_entries()`
    (today `homelab.h.ucw.phd` under `HOSTS_ZONE` and `worker.wan.ucw.phd`
    under `WAN_ZONE`), scoped to `GATEWAY_DYNDNS_ZONES` (`ZONE_SHORT`). Kept
    apart from the ACME token so it reaches no record of the primary zone.
    """
    return _gateway_token(
        kit,
        stack=stack,
        role=cloudflare.GATEWAY_DYNDNS,
        zones=GATEWAY_DYNDNS_ZONES,
        key=GATEWAY_DYNDNS_KEY,
        seed_entry=seed_entry,
    )


def cloudflare_dns01(kit: kdbx.KdbxStore, *, sealer: sealing.Sealer, seed_entry: str = CLOUDFLARE_SEED_ENTRY) -> str:
    """Mint cert-manager's DNS-01 token from the seed and seal it into the stack that declares it. Returns its id.

    The scope is the zones the cluster serves (`conventions.routes.served_zones`),
    the same derivation `k8s-base` declares one certificate per zone from, so
    a route in a new zone widens the token on the next run of this command and
    the two never disagree about which zones are served. Cloudflare scopes a
    token to zones and not to records within one, so the token carries the
    permissions of the gateway's own (`cloudflare.DNS01`) on those zones.

    The delivery is a seal (`sealing.py`): the token is sealed strict to the
    committed certificate under the name and namespace its row in
    `conventions.sealed` gives it, and the ciphertext written in the clear at
    the path the row derives, in the stack the row names. A third token from
    the same seed, apart from the gateway's on purpose: two issuers that have
    to survive each other's outage do not share a credential.

    **Every refusal the run can know before minting fires before anything is
    minted**: a scope with no zone in it, and a declaring stack that does not
    exist or that this machine has no backend to reach. The account
    is held to `conventions.CLOUDFLARE_ACCOUNT` before the token is created,
    as for every Cloudflare row.
    """
    value = conventions.sealed.DNS01_TOKEN
    zones = conventions.routes.served_zones()
    if not zones:
        raise pulumi_config.SlotRefused(
            f'the cluster serves no zone, so the {DNS01_ROW} token would be scoped to nothing; '
            'the primary zone is served by definition, so the route census or its derivation is broken'
        )
    (key,) = value.keys
    delivered, _ = Delivery.deliver(
        open_slot=lambda: sealer.stack(value),
        mint=lambda: cloudflare.mint_zone_token(
            cloudflare.Session.from_entry(kit, seed_entry), role=cloudflare.DNS01, zones=zones
        ),
        push=lambda token: sealer.deliver(value, {key: token.value}),
    )
    log.info(
        'cert-manager answers DNS-01 challenges in %s as %s from the next apply', ', '.join(zones), delivered.token_id
    )
    return delivered.token_id


#: Which half of a minted B2 key each field of a sealed bucket key carries:
#: the fields are a mover's (`conventions.WRITER_KEY_FIELDS`), the halves are
#: the names `physical` exports each key under. A field the row does not
#: carry is refused by the seal itself, so the two cannot drift apart unseen.
WRITER_KEY_HALVES: dict[str, str] = {'AWS_ACCESS_KEY_ID': 'id', 'AWS_SECRET_ACCESS_KEY': 'secret'}


def bucket_key(keys: object, scope: str, *, physical: str) -> dict[str, str]:
    """One scope's key out of `physical`'s `backup_keys` export, by field; refused where it is not there.

    Refused by its scope and the half that is wrong, never by its content.
    The fields are a mover's (`WRITER_KEY_HALVES`), the halves every scope's
    key is exported under.
    """
    output = conventions.PHYSICAL_OUTPUTS.backup_keys
    held = cast('dict[str, object]', keys).get(scope) if isinstance(keys, dict) else None
    if not isinstance(held, dict):
        raise pulumi_config.SlotRefused(
            f'the `{physical}` stack exports no key for `{scope}` in `{output}`; '
            f"`{physical}`'s apply after the scope is declared mints it"
        )
    halves = cast('dict[str, object]', held)
    fields: dict[str, str] = {}
    for field, half in WRITER_KEY_HALVES.items():
        value = halves.get(half)
        if value == rpc.UNKNOWN:
            raise pulumi_config.SlotRefused(
                f"the `{physical}` stack exports the {half} of `{scope}` as Pulumi's unknown sentinel, which an "
                f'apply restricted by `--target` leaves behind; apply `{physical}` again with no targets'
            )
        if not isinstance(value, str) or not value:
            raise pulumi_config.SlotRefused(f'the `{physical}` stack exports the {half} of `{scope}` as no key half')
        fields[field] = value
    return fields


def _seal_bucket_keys(
    values: Mapping[str, conventions.sealed.SealedValue], *, row: str, sealer: sealing.Sealer, only: str | None
) -> list[str]:
    """Seal the backup keys `values` names, by scope, out of `physical`'s state; returns what was written.

    The one mechanism behind `b2_writer_seal` and `b2_reader_seal`, which
    differ in the rows they seal and nothing else. `only` names one row's
    sealed value, and a name of none refuses before anything is read. Each
    declaring stack is held to exist, then `physical` is opened through
    `sealer` and every key read out of its `backup_keys` export before any is
    sealed, so a key `physical` does not export yet refuses the run before
    anything is written.
    """
    rows = [(scope, value) for scope, value in values.items() if only is None or value.name == only]
    if only is not None and not rows:
        raise pulumi_config.SlotRefused(
            f'{only!r} is no key `{row} seal` seals; it seals {", ".join(value.name for value in values.values())}'
        )
    # Each declaring stack once, before `physical` is read.
    for value in {value.stack: value for _, value in rows}.values():
        _ = sealer.stack(value)
    physical = sealer.open_stack(PHYSICAL_STACK)
    log.info("reading the backup buckets' keys for `%s` out of the %s stack's state", row, physical.name)
    keys = physical.outputs().get(conventions.PHYSICAL_OUTPUTS.backup_keys)
    held = [(value, bucket_key(keys, scope, physical=physical.name)) for scope, value in rows]
    sealed = [(value, sealer.seal(value, fields)) for value, fields in held]
    for value, ciphertext in sealed:
        sealer.write(value, ciphertext)
    for stack in sorted({value.stack for value, _ in sealed}):
        log.info(
            'sealed %d backup keys into the %s stack; commit its file, and the Secrets it declares carry '
            'their key from its next apply',
            sum(1 for value, _ in sealed if value.stack == stack),
            stack,
        )
    return [value.name for value, _ in sealed]


def b2_writer_seal(*, sealer: sealing.Sealer, only: str | None = None) -> list[str]:
    """Seal the backup buckets' writer keys out of `physical`'s state, each into its consumers' stack.

    Returns the names of the sealed values written: every row of
    `conventions.sealed.WRITER_KEYS_BY_SCOPE`, or the one named `only`, which a name of none of them
    refuses before anything is read.

    `physical` mints each key from the B2 management key, one per scope over
    every backup bucket, and exports them under `backup_keys` in its state,
    which opens under its own passphrase (credentials.md §1). A StackReference
    cannot carry them across, and a copy as a configuration secret of the
    stack that reads it would reach every pull request's preview; so each is
    sealed, the shape `derived sync` has for the kubeconfig with a seal in
    place of the copy. Each key is written into the stack its row names,
    which declares what reads it: `apps` for an application's namespace,
    `k8s-base` for the platform's (`conventions.sealed.WRITER_KEY_STACKS`).
    Each is sealed **namespace-wide** (`conventions.sealed.writer_key`): one
    ciphertext, which every Secret of its namespace that carries it carries
    under its own name.

    `physical` is opened through `sealer`, by its name, so it is read under
    its own passphrase.

    The etcd snapshots' writer key is the exception to both: one Secret reads it,
    so it is sealed **strict** to that Secret's name, and its consumer is the
    platform's, so it goes into `k8s-base` (`conventions.sealed.ETCD_WRITER_KEY`).
    `only` seals one key alone, which is how this one is sealed at the
    sitting that seals the cluster's own values (credentials.md §4.1); a run
    without it seals it again with the rest, which changes nothing it reads.

    Every refusal comes before anything is written: a declaring stack that
    does not exist; and a scope whose key `physical` does not export yet,
    which a census row added since `physical`'s last apply is, or exports
    with a half missing or empty.
    Every run seals afresh, so it rewrites every value whatever the file
    held (`sealing.py`).
    """
    return _seal_bucket_keys(conventions.sealed.WRITER_KEYS_BY_SCOPE, row=B2_WRITER_ROW, sealer=sealer, only=only)


def b2_reader_seal(*, sealer: sealing.Sealer, only: str | None = None) -> list[str]:
    """Seal the backup bucket's read-only keys out of `physical`'s state, each strict into `k8s-base`.

    Returns the names of the sealed values written: every row of
    `conventions.sealed.READER_KEYS_BY_SCOPE`, or the one named `only`, which
    a name of none of them refuses before anything is read. Today that is
    the etcd snapshots' reader, `reader-etcd`, which the restore-verify lists
    and downloads the newest snapshot with.

    The mechanism is `b2_writer_seal`'s: `physical` mints each key with the
    bucket and exports it under `backup_keys`, which opens under that stack's
    own passphrase, and nothing here opens the kit. A key that only reads is
    sealed apart from the writer keys because it is not one, and a command or
    a row map named for writers would say otherwise. Each is sealed strict,
    since one Secret reads it under one name, into the stack its row names.

    Every refusal comes before anything is written: a declaring stack that
    does not exist; and a scope whose key `physical` does not export yet,
    which a reader declared since `physical`'s last apply is. Every run
    seals afresh.
    """
    return _seal_bucket_keys(conventions.sealed.READER_KEYS_BY_SCOPE, row=B2_READER_ROW, sealer=sealer, only=only)


def refuse_unasked_generation(
    registry: escrow.Registry, label: str, *, rotate: bool, finish: str | None = None
) -> None:
    """Refuse a `generate` of `label` that would file a second generation unasked, or rotate from none.

    The rule of every row drawn here that rotates by growing a generation
    (credentials.md §4.2): the newest generation is the one every reader of
    the row takes, so a `generate` over one that stands is a rotation, and is
    taken for one only where `rotate` says so. It is read off the registry,
    so the caller asks before the kit is opened.

    A label that holds one value for its lifetime (`escrow.Label.single`)
    never gets here: its `generate` recovers the value that stands
    (`backup_age_recipient`).

    `finish` is the command that finishes a run stopped after its
    generation was filed, for a row whose `generate` writes more than the
    ciphertext; the refusal names it.
    """
    held = registry.generations(label)
    row = f'credentials derived {escrow.row_name(label)}'
    if rotate and not held:
        raise escrow.EscrowError(
            f'--rotate, but the escrow holds no generation of {label} to rotate from; the first is drawn without it'
        )
    if held and not rotate:
        finished = (
            '' if finish is None else f' A run that stopped after filing generation {held[-1]} is finished by {finish}.'
        )
        raise escrow.EscrowError(
            f'the escrow already holds {label}, at generation {held[-1]}, so nothing was drawn: a next generation '
            'would become the newest, which every command that reads the row takes, while what is in service stays on '
            f'the one before it.{finished} `{row} generate --rotate` files the next one, the first step of replacing '
            'it on purpose (credentials.md §4.2)'
        )


def authelia_storage_key_generate(
    open_vault: Callable[[], escrow.Vault], *, registry: escrow.Registry, directory: Path, rotate: bool
) -> int:
    """Draw Authelia's storage key where the installation has none, or its successor where `rotate` asks; returns the generation to go on with.

    A database is never re-keyed here, so a new generation is of use to an
    installation that has one only as a step of a rotation made on purpose
    (credentials.md §2.2, §4.2). Whether there is a database is a fact of the
    cluster, which this does not reach, so without `rotate` it goes by what
    the checkout holds, before the kit is opened:

    - a ciphertext of the key in the stack files of `directory`: refused,
      whatever the escrow holds, since a server may have run on that key;
    - no ciphertext and an escrowed generation: nothing is drawn, and `seal`
      is the next step, as much for an install that stopped after this
      command as for a configuration that lost its ciphertext;
    - neither: the first generation is drawn and escrowed.

    `rotate` files the next generation and is refused where the escrow holds
    none, since a database is re-keyed from the generation it is under. It
    changes nothing the server reads: `seal` takes the new one only when it
    is named (`authelia_storage_key_seal`).
    """
    label, value = escrow.AUTHELIA_STORAGE_KEY, conventions.sealed.AUTHELIA_STORAGE_KEY
    held = registry.generations(label)
    if rotate:
        refuse_unasked_generation(registry, label, rotate=rotate)
        _ = escrow.generate(
            open_vault(),
            label,
            adoption=(
                'the server goes on with the generation it has until this one is sealed, which stops it until the '
                'database is re-keyed; take the steps of credentials.md §4.2'
            ),
        )
        return registry.latest(label)
    seal = f'`credentials derived {AUTHELIA_STORAGE_KEY_ROW} seal`'
    if any(
        (found.stack, found.name) == (value.stack, value.name) for found in sealing.committed_ciphertexts(directory)
    ):
        remedy = (
            f'{seal} seals it again from the escrow, and `credentials derived {AUTHELIA_STORAGE_KEY_ROW} generate '
            '--rotate` is the first step of replacing it on purpose (credentials.md §4.2)'
            if held
            else f'The escrow holds no generation of {label}: where its file was committed, bring '
            f"{registry.path(label, escrow.FIRST)} back from the repository's history; on an installation whose "
            f"Authelia has no database, take the sealed value out of the `{value.stack}` stack's config and run this "
            'again'
        )
        raise escrow.EscrowError(
            f"the `{value.stack}` stack's config holds a sealed {value.name}, so an Authelia may already have a "
            f'database encrypted under that key, and nothing was drawn. {remedy}'
        )
    if held:
        log.info('the escrow already holds %s, so nothing was drawn; %s is the next step', label, seal)
        return held[-1]
    _ = escrow.generate(open_vault(), label, adoption=f'{seal} is the next step')
    return escrow.FIRST


def authelia_storage_key_seal(
    open_vault: Callable[[], escrow.Vault],
    *,
    registry: escrow.Registry,
    sealer: sealing.Sealer,
    generation: int | None = None,
) -> int:
    """Seal one escrowed generation of Authelia's storage key into `apps`; returns that generation.

    Which generation the server is to be given turns on the one its database
    is under, which nothing in a checkout says (credentials.md §2.2). So the
    newest is never taken for it: the escrow's only generation is sealed, and
    where it holds more than one, the one the operator names as `generation`.

    It is the whole of the recovery where `apps`'s config holds no ciphertext
    of the key that the cluster can open, the adoption of the first
    generation on an installation whose Authelia has no database yet, and the
    step of a rotation that stops the server for the re-key (credentials.md
    §4.2).

    Refused by name, with nothing written and before the kit is opened: an
    escrow that holds no generation; one that holds several, with none named;
    a named one it does not hold; and an `apps` stack that does not exist.
    """
    label = escrow.AUTHELIA_STORAGE_KEY
    held = registry.generations(label)
    if not held:
        raise escrow.EscrowError(
            f'nothing escrowed for {label}, so there is nothing to seal: '
            f'`credentials derived {AUTHELIA_STORAGE_KEY_ROW} generate` draws one for an Authelia with no database yet'
        )
    listed = ', '.join(map(str, held))
    if generation is None:
        if len(held) > 1:
            raise escrow.EscrowError(
                f'the escrow holds generations {listed} of {label}, and nothing here can say which one the database '
                'is under, so none was sealed: name the one to seal with --generation (credentials.md §4.2 says how '
                'to tell, and which one the server is given at each step of a rotation)'
            )
        (generation,) = held
    elif generation not in held:
        raise escrow.EscrowError(f'the escrow holds no generation {generation} of {label}; it holds {listed}')
    value = conventions.sealed.AUTHELIA_STORAGE_KEY
    _ = sealer.stack(value)
    return _seal_escrowed(open_vault(), label, generation, value, sealer=sealer)


def github_alerts_key_seal(vault: escrow.Vault, *, sealer: sealing.Sealer, recorded: str | None = None) -> int:
    """Seal one escrowed generation of the alerts App's key into `k8s-base`; returns that generation (`_app_key_seal`)."""
    return _app_key_seal(
        vault, escrow.ALERTS_KEY, conventions.sealed.GITHUB_ALERTS_KEY, sealer=sealer, recorded=recorded
    )


def github_trigger_key_seal(vault: escrow.Vault, *, sealer: sealing.Sealer, recorded: str | None = None) -> int:
    """Seal one escrowed generation of the trigger App's key into `k8s-base`; returns that generation (`_app_key_seal`)."""
    return _app_key_seal(
        vault, escrow.TRIGGER_KEY, conventions.sealed.GITHUB_TRIGGER_KEY, sealer=sealer, recorded=recorded
    )


def _app_key_seal(
    vault: escrow.Vault,
    label: str,
    value: conventions.sealed.SealedValue,
    *,
    sealer: sealing.Sealer,
    recorded: str | None,
) -> int:
    """Seal one escrowed generation of the App key `label` as `value`, into its stack; returns that generation.

    Given `recorded`, a key the App's page made, it is escrowed first
    (`escrow.record`, which files a key the registry already holds no second
    time) and the generation that holds it is the one sealed: the command
    that takes a new key on is also its sealed delivery. A rotation goes on
    to the row's repository secret, `credentials derived sync --only <row>`,
    before the superseded key is deleted. Without
    it, the newest generation is sealed, which is the whole of the recovery
    where the stack's config holds no ciphertext of it that the cluster can
    open; refused by name, with nothing written, while the escrow holds none.

    Every refusal comes before anything is written: a declaring stack that
    does not exist; and a value that is not a PEM private key, or a registry
    the kit in hand does not open, which `escrow.record` refuses before it
    files anything.
    """
    if recorded is None and not vault.registry.generations(label):
        raise escrow.EscrowError(
            f'nothing escrowed for {label}, so there is nothing to seal: '
            f"`{escrow.fill_command(label)}` takes the key the App's page makes"
        )
    _ = sealer.stack(value)
    generation = vault.registry.latest(label) if recorded is None else int(escrow.record(vault, label, recorded).stem)
    return _seal_escrowed(vault, label, generation, value, sealer=sealer)


def _seal_escrowed(
    vault: escrow.Vault,
    label: str,
    generation: int,
    value: conventions.sealed.SealedValue,
    *,
    sealer: sealing.Sealer,
) -> int:
    """Seal `generation` of `label` as the one data key of `value`, and write it into its stack; returns the generation.

    What is sealed is what the registry returns, read back out of the
    ciphertext, so the Secret the cluster reads and the value a recovery
    opens are one value by construction rather than by two writes agreeing.
    """
    log.info('opening generation %d of %s with the kit', generation, label)
    (key,) = value.keys
    sealer.deliver(value, {key: vault.recover(label, generation)})
    return generation


def sealing_keys(vault: escrow.Vault) -> dict[int, sealing.SealingKey]:
    """Every escrowed generation of the sealing key, opened with the kit; refused while nothing is escrowed."""
    return _sealing_keys(vault, _nothing_escrowed(vault.registry))


def _sealing_keys(vault: escrow.Vault, generations: Sequence[int]) -> dict[int, sealing.SealingKey]:
    """The escrowed generations of the sealing key named, each opened with the kit."""
    log.info('opening %d generation(s) of %s with the kit', len(generations), escrow.SEALING_KEY)
    return {number: sealing.SealingKey.parse(vault.recover(escrow.SEALING_KEY, number)) for number in generations}


def _write_certificate(path: Path, key: sealing.SealingKey, generation: int) -> None:
    """Write generation `generation`'s certificate as the committed one."""
    _ = path.write_text(key.certificate)
    log.info(
        '%s holds the certificate of generation %d; commit it with %s/%s/%d%s',
        path,
        generation,
        escrow.DIRECTORY,
        escrow.SEALING_KEY,
        generation,
        escrow.SUFFIX,
    )


def _nothing_escrowed(registry: escrow.Registry) -> list[int]:
    """The sealing key's generations, refused by name while there are none."""
    held = registry.generations(escrow.SEALING_KEY)
    if not held:
        raise escrow.EscrowError(
            f'nothing escrowed for {escrow.SEALING_KEY}: `credentials derived {SEALING_KEY_ROW} import` takes in '
            f"the key a cluster's controller already seals with, and `credentials derived {SEALING_KEY_ROW} "
            'generate` draws one for an installation with no cluster yet'
        )
    return held


def sealing_key_import(open_vault: Callable[[], escrow.Vault], value: str, *, certificate_file: Path) -> int:
    """File a sealing key that already exists as the row's next generation, and commit its certificate; returns its generation.

    `value` is the certificate and the key, as a controller's key Secret holds
    them, and is refused before the kit is opened unless the one certifies
    the other (`sealing.SealingKey`); the kit is opened by `open_vault`,
    after that. A key the escrow already holds is filed
    no second time, so a re-run changes nothing. A new one is refused unless
    its certificate starts later than the newest generation's: the
    controller seals to the key that starts latest, and that has to be the
    newest generation, whose certificate is the committed one `restore`
    holds the controller to. Either way the committed certificate is the
    newest generation's afterwards.
    """
    key = sealing.SealingKey.parse(value)
    label = escrow.SEALING_KEY
    vault = open_vault()
    held = vault.registry.generations(label)
    escrowed = _sealing_keys(vault, held)
    public = sealing.public_key(key.certificate)
    already = next(
        (number for number, found in escrowed.items() if sealing.public_key(found.certificate) == public), None
    )
    if already is not None:
        log.info('%s already holds this key as generation %d; nothing to file', label, already)
        _write_certificate(certificate_file, escrowed[held[-1]], held[-1])
        return already
    if held and key.not_before <= escrowed[held[-1]].not_before:
        raise escrow.EscrowError(
            f"this key's certificate starts at {key.not_before.isoformat()}, no later than generation {held[-1]}'s: "
            'the controller seals to the key whose certificate starts latest, so filed as the next generation it '
            'would never be the one sealed to'
        )
    generation = int(escrow.adopt(vault, label, key.value).stem)
    _write_certificate(certificate_file, key, generation)
    return generation


def sealing_key_generate(vault: escrow.Vault, *, certificate_file: Path) -> int:
    """Draw a new sealing key as the row's next generation, and commit its certificate; returns its generation.

    The key is drawn and escrowed in one act (`escrow.generate`), so no run
    holds a key the escrow lacks, and its certificate starts now, later than
    every generation before it. A cluster takes it on with `restore`. Whether
    a next generation was asked for is the caller's to hold
    (`refuse_unasked_generation`).
    """
    key = sealing.SealingKey.parse(escrow.generate(vault, escrow.SEALING_KEY))
    generation = vault.registry.latest(escrow.SEALING_KEY)
    _write_certificate(certificate_file, key, generation)
    log.warning('no cluster holds it yet: `credentials derived %s restore` writes it there', SEALING_KEY_ROW)
    return generation


def sealing_key_restore(
    open_vault: Callable[[], escrow.Vault],
    *,
    registry: escrow.Registry,
    physical: pulumi_config.Stack,
    certificate_file: Path,
    kubectl: sealing.Kubectl = sealing.run_kubectl,
    kubeseal: sealing.Kubeseal = sealing.run_kubeseal,
) -> sealing.Restore:
    """`restore_opened_sealing_keys`, over the generations the kit opens, once every refusal that needs no kit has come."""
    return restore_opened_sealing_keys(
        lambda generations: _sealing_keys(open_vault(), generations),
        registry=registry,
        physical=physical,
        certificate_file=certificate_file,
        kubectl=kubectl,
        kubeseal=kubeseal,
    )


def restore_opened_sealing_keys(
    open_keys: Callable[[Sequence[int]], Mapping[int, sealing.SealingKey]],
    *,
    registry: escrow.Registry,
    physical: pulumi_config.Stack,
    certificate_file: Path,
    kubectl: sealing.Kubectl = sealing.run_kubectl,
    kubeseal: sealing.Kubeseal = sealing.run_kubeseal,
) -> sealing.Restore:
    """Make the cluster `physical` brought up hold every escrowed generation and seal to the newest; returns what it did.

    Each generation is written where the cluster lacks it, every active key
    that starts later than the newest generation is retired
    (`sealing.restore_plan`), and the controller, which reads its keys at its
    start, is restarted where this run changed anything or where it does not
    serve the committed certificate, so a run that stopped between its writes
    and the restart is finished by the next. Then the certificate it serves
    is held to the committed one. A namespace with no controller yet is
    written and left for the controller's first start to read. On a cluster
    that already holds the generations and serves the newest, a run changes
    nothing.

    `open_keys` gives the generations named, opened. Every refusal that
    needs none of them comes first: nothing escrowed, no
    committed certificate, and no cluster. The committed certificate has to
    be the newest generation's, the one the controller is confirmed to
    serve.
    """
    held = _nothing_escrowed(registry)
    committed = sealing.committed_certificate(certificate_file)
    kubeconfig = sealing.cluster_kubeconfig(physical)
    keys = open_keys(held)
    newest = held[-1]
    if not sealing.same_certificate(committed, keys[newest].certificate):
        raise escrow.EscrowError(
            f'{certificate_file} is not the certificate of generation {newest}, the newest the escrow holds: a '
            f'checkout behind the escrow, or a certificate written by hand; `credentials derived {SEALING_KEY_ROW} '
            "import` with the newest generation's key writes it again"
        )
    with sealing.private_file('kubeconfig', kubeconfig) as path:
        cluster = sealing.Cluster(path, run=kubectl)
        plan = sealing.restore_plan({number: key.certificate for number, key in keys.items()}, cluster.keys())
        for number in plan.write:
            cluster.write(sealing.key_secret_name(number), keys[number])
        for name in plan.retire:
            cluster.retire(name)
        if not plan.changes:
            log.info('the cluster holds every escrowed generation, and no key that starts later')
        if not cluster.controller_runs():
            log.info('no controller runs yet; it reads the keys at its first start')
            return plan
        if plan.changes or not _serves(path, committed, kubeseal):
            cluster.restart_controller()
        served = sealing.served_certificate(path, run=kubeseal)
    if not sealing.same_certificate(served, committed):
        raise pulumi_config.SlotRefused(
            f'the controller serves another certificate than {certificate_file} after its restart: a rollout '
            'the service had not reached yet, or a key that appeared since the keys were listed; running this '
            'again restarts it where it still does, and confirms'
        )
    log.info('the controller serves the certificate of generation %d, the committed one', newest)
    return plan


def _serves(kubeconfig: Path, certificate: str, kubeseal: sealing.Kubeseal) -> bool:
    """Whether the controller serves `certificate` now; a controller that does not answer serves nothing."""
    try:
        served = sealing.served_certificate(kubeconfig, run=kubeseal)
    except sealing.ToolRefused:
        return False
    return sealing.same_certificate(served, certificate)


@dataclass(frozen=True)
class SealingCheck:
    """What `sealing_key_check` found: each ciphertext a census row places, with the generations that open it, and the rest."""

    #: Every ciphertext a row of `conventions.sealed` places in its stack's
    #: file, with the escrowed generations it opens under, in order; none
    #: where it opens under none.
    opened: Mapping[sealing.Ciphertext, tuple[int, ...]]
    #: Every ciphertext no row places, which is one ported from the legacy
    #: cluster: it opens under a legacy key, bound to a namespace only the
    #: component that declares it names, so it is not opened here.
    ported: tuple[sealing.Ciphertext, ...]
    #: Why each ciphertext that opens under no generation did not, one reason
    #: per kind `kubeseal` gave.
    refused: Mapping[sealing.Ciphertext, tuple[str, ...]]

    @property
    def unopened(self) -> tuple[sealing.Ciphertext, ...]:
        return tuple(ciphertext for ciphertext, generations in self.opened.items() if not generations)


def sealing_key_check(
    open_vault: Callable[[], escrow.Vault],
    *,
    registry: escrow.Registry,
    directory: Path,
    run: sealing.Kubeseal = sealing.run_kubeseal,
) -> SealingCheck:
    """Open every ciphertext the stack files in `directory` hold with each escrowed generation, with no cluster.

    The test of the row's property: what `main` holds opens under a key the
    escrow holds. Each ciphertext a census row places is opened as the
    Secret that row names (`sealing.refusal`) under each generation's key,
    written for the run to a file only this user can read; the rest are
    ported ones, listed apart. No plaintext is kept or printed.
    """
    held = _nothing_escrowed(registry)
    ciphertexts = sealing.committed_ciphertexts(directory)
    rows = conventions.sealed.VALUES
    ported = tuple(sealing.ported(ciphertexts))
    placed = [ciphertext for ciphertext in ciphertexts if ciphertext not in ported]
    keys = _sealing_keys(open_vault(), held)
    opened: dict[sealing.Ciphertext, tuple[int, ...]] = {}
    refused: dict[sealing.Ciphertext, tuple[str, ...]] = {}
    with contextlib.ExitStack() as files:
        key_files = {
            number: files.enter_context(sealing.private_file('tls.key', key.key)) for number, key in keys.items()
        }
        log.info('opening %d ciphertext(s) under %d generation(s)', len(placed), len(held))
        for ciphertext in placed:
            answers = {
                number: sealing.refusal(ciphertext, rows[ciphertext.name], key_files[number], run=run)
                for number in held
            }
            opened[ciphertext] = tuple(number for number, reason in answers.items() if reason is None)
            if not opened[ciphertext]:
                refused[ciphertext] = tuple(dict.fromkeys(reason for reason in answers.values() if reason is not None))
    return SealingCheck(opened=opened, ported=ported, refused=refused)


def _push_api_key(stack: pulumi_config.Stack, key: oci_iam.ApiKey, *, holds: str) -> None:
    """Write one OCI signing configuration into a stack's committed config.

    All three are secrets. The key obviously is; the user OCID is the identity
    it signs as, which the kit itself keeps as a protected attribute (§2.1).
    The fingerprint is written here although §2.1 declines to store one,
    because the provider takes it as a separate input rather than deriving
    it — and it is computed from the key at push time, so the two cannot
    disagree.

    What the push does *not* write is which account the key acts in and where
    inside it, and that is three things: the tenancy OCID, the region and the
    compartment are all constants of this installation (`conventions`). A fact
    the program already holds is not something a credential delivery gets to
    restate — the mint proves the key it issues matches it instead
    (`oci_iam.verify_tenancy`).
    """
    stack.fill(
        secret={
            OCI_USER_KEY: key.user,
            OCI_FINGERPRINT_KEY: key.fingerprint,
            # The PEM goes in without its trailing newline: a push proves
            # itself by reading the value back through `pulumi config get`,
            # which is line-oriented, so a value ending in a newline can never
            # compare equal to what was written. The end marker is the end of a
            # PEM to every reader of one, this provider included.
            OCI_PRIVATE_KEY_KEY: key.private_key.strip(),
        },
        plain={},
        holds=holds,
    )


def oci_physical(
    kit: kdbx.KdbxStore,
    *,
    stack: pulumi_config.Stack,
    compartment_id: str | None = None,
    seed_entry: str = OCI_SEED_ENTRY,
    connect: oci_iam.Connect = oci_iam.identity_client,
) -> str:
    """Mint the `physical` stack's OCI user and key into its config. Returns the user OCID.

    The compartment is not delivered with the credential: it is the boundary
    `conventions` gives this consumer, created here if it does not exist yet,
    and the stack reads it from the same place. `compartment_id` overrides that
    for a drill tenancy, where none of those names mean anything.

    Neither is the tenancy. `conventions` names the account this program
    declares into, so the mint proves the seed it opened belongs to that
    account and refuses before it creates anything if it does not
    (`oci_iam.verify_tenancy`) — which is the check that catches a seed swapped
    for another tenancy's, while catching it still costs nothing. A run given
    `compartment_id` is pointed at a drill tenancy and is not held to it, for
    the reason `oci_iam.ensure_compartment` is not.

    The stack's passphrase and backend are found before the seed is read
    (`_stack_in_reach`).
    """
    delivered, _ = Delivery.deliver(
        open_slot=lambda: _stack_in_reach(stack),
        mint=lambda: oci_iam.mint_api_key(
            kit, consumer=PHYSICAL_STACK, compartment_id=compartment_id, seed_entry=seed_entry, connect=connect
        ),
        push=lambda key: _push_api_key(stack, key, holds=f'a key for {oci_iam.Identity.name_for(PHYSICAL_STACK)}'),
    )
    return delivered.user


def oci_state_backend(
    kit: kdbx.KdbxStore,
    *,
    stack: pulumi_config.Stack,
    compartment_id: str | None = None,
    seed_entry: str = OCI_SEED_ENTRY,
    connect: oci_iam.Connect = oci_iam.identity_client,
) -> str:
    """Mint the appliance's own OCI user and key into the `state-backend` stack's config. Returns the user OCID.

    The shape `oci_physical` delivers, confined to the compartment
    `conventions` names for the appliance: the stack program builds its OCI
    provider from these three values (rfc-006 §4.1). Refused before anything
    is minted while the stack has no checkpoint or while this machine cannot
    give its passphrase (`_state_backend_in_reach`).

    The account is held against `conventions.OCI_TENANCY` here as it is for the
    row above: this key builds the appliance the whole installation's state
    lives on, and one minted in the wrong tenancy would build that appliance
    in an account nothing here manages. A run given `compartment_id` is
    pointed at a drill tenancy and is not held to it, exactly as the row above
    is not.
    """
    delivered, _ = Delivery.deliver(
        open_slot=lambda: _state_backend_in_reach(stack),
        mint=lambda: oci_iam.mint_api_key(
            kit,
            consumer=conventions.STATE_BACKEND,
            compartment_id=compartment_id,
            seed_entry=seed_entry,
            connect=connect,
        ),
        push=lambda key: _push_api_key(
            stack, key, holds=f'a key for {oci_iam.Identity.name_for(conventions.STATE_BACKEND)}'
        ),
    )
    return delivered.user


def _reader_data(key: oci_iam.ApiKey) -> dict[str, str]:
    """Which part of a minted key each data key of the sealed reader carries.

    A data key the census row does not name is refused by the seal itself
    (`sealing.Sealer.seal`), so the two cannot drift apart unseen.
    """
    return {'user': key.user, 'fingerprint': key.fingerprint, 'key_content': key.private_key}


def oci_metrics(
    kit: kdbx.KdbxStore,
    *,
    sealer: sealing.Sealer,
    seed_entry: str = OCI_SEED_ENTRY,
    connect: oci_iam.Connect = oci_iam.identity_client,
) -> str:
    """Mint the metrics reader's OCI user and key, and seal them for the pull. Returns the user OCID.

    The key reads the volume and VNIC metrics of `physical`'s compartment and
    nothing else (`oci_iam.mint_metrics_reader`). It is sealed for the Secret
    `conventions.sealed.OCI_METRICS` names (`_sealed_reader`).
    """
    return _sealed_reader(
        conventions.sealed.OCI_METRICS,
        lambda: oci_iam.mint_metrics_reader(kit, seed_entry=seed_entry, connect=connect),
        sealer=sealer,
    )


def oci_address_reader(
    kit: kdbx.KdbxStore,
    *,
    sealer: sealing.Sealer,
    seed_entry: str = OCI_SEED_ENTRY,
    connect: oci_iam.Connect = oci_iam.identity_client,
) -> str:
    """Mint the address reader's OCI user and key, and seal them for the reading. Returns the user OCID.

    The key follows the state backend's reserved address to the instance it
    is assigned to and reads nothing an instance carries
    (`oci_iam.mint_address_reader`). It is sealed for the Secret
    `conventions.sealed.OCI_ADDRESS_READER` names (`_sealed_reader`).
    """
    return _sealed_reader(
        conventions.sealed.OCI_ADDRESS_READER,
        lambda: oci_iam.mint_address_reader(kit, seed_entry=seed_entry, connect=connect),
        sealer=sealer,
    )


def _sealed_reader(
    value: conventions.sealed.SealedValue,
    mint: Callable[[], Delivery[oci_iam.ApiKey]],
    *,
    sealer: sealing.Sealer,
) -> str:
    """Mint an OCI reader's key with `mint` and seal it as `value`. Returns the user OCID.

    A reader's consumer is in the cluster, so the delivery is a seal, as
    `cloudflare_dns01`'s is: the user, the fingerprint and the key sealed
    strict for the Secret `value` names, and the ciphertext written in the
    clear into the configuration of the stack that declares it. The tenancy,
    the region and the compartment are not sealed with it: each is a
    constant `conventions` names.

    **Every refusal the run can know before minting fires before anything is
    minted**: a declaring stack that does not exist or that this machine has
    no backend to reach; then, inside `mint`, a compartment `conventions`
    records no OCID for, and a seed in an account other than the one it
    records. A live key on the reader's user is retired only once the
    ciphertext is written, so a run that fails leaves the working key alone.
    """
    delivered, _ = Delivery.deliver(
        open_slot=lambda: sealer.stack(value),
        mint=mint,
        push=lambda key: sealer.deliver(value, _reader_data(key)),
    )
    log.info('the sealed %s signs as %s from the apply that hands it to its reader', value.name, delivered.user)
    return delivered.user


def b2_management(kit: kdbx.KdbxStore, *, stack: pulumi_config.Stack, seed_entry: str = B2_SEED_ENTRY) -> str:
    """Mint the B2 management key into a stack's config. Returns its key id.

    Bucket, key and lifecycle administration and no file capability at all
    (`b2.py`): the credential that manages the backup buckets cannot read a
    byte out of them. Both halves are secrets — the id is not the key, but it
    names the one key of that name the account holds, and the pair is one
    credential. The stack's passphrase and backend are found before the seed
    is read (`_stack_in_reach`).
    """
    delivered, _ = Delivery.deliver(
        open_slot=lambda: _stack_in_reach(stack),
        mint=lambda: b2.mint_management(kit, seed_entry=seed_entry),
        push=lambda key: stack.fill(
            secret={B2_KEY_ID_KEY: key.key_id, B2_KEY_KEY: key.key},
            plain={},
            holds=f'{b2.MANAGEMENT.name} ({key.key_id})',
        ),
    )
    return delivered.key_id


# --------------------------------------------------------------------------
# The `state-backend` stack's configuration, and the files committed beside
# the Butane template.
# --------------------------------------------------------------------------


def _require_initialized(stack: pulumi_config.Stack) -> None:
    """Refuse a delivery into the `state-backend` stack before its first checkpoint exists.

    The stack keeps its state committed, so its existence is a file of the
    checkout rather than an answer from a backend, and it is created by a
    `stack init` through the driver, which checks the working copy first and
    lands the checkpoint it writes (framework/pulumi.md §3.3). Asked before
    anything is minted, so a refusal leaves nothing live at a provider.
    """
    if stack_environment.checkpoint(stack.directory, stack.name) is None:
        raise pulumi_config.SlotRefused(
            f'the {stack.name} stack has no checkpoint in {stack.directory / stack_environment.CHECKPOINTS}, so '
            f'there is no stack to fill: `operator-stack {stack.name} pulumi --issue N stack init` creates it and '
            'lands its checkpoint'
        )


def _state_backend_in_reach(stack: pulumi_config.Stack) -> None:
    """`_stack_in_reach` for the `state-backend` stack, refused first before its first checkpoint (`_require_initialized`)."""
    _require_initialized(stack)
    _stack_in_reach(stack)


def _fill_state_backend(
    stack: pulumi_config.Stack, *, secret: dict[str, str], plain: dict[str, str], holds: str
) -> None:
    """`Stack.fill` for the `state-backend` stack, refused before its first checkpoint (`_require_initialized`)."""
    _require_initialized(stack)
    stack.fill(secret=secret, plain=plain, holds=holds)


def b2_state_backend_management(
    kit: kdbx.KdbxStore, *, stack: pulumi_config.Stack, seed_entry: str = B2_SEED_ENTRY
) -> str:
    """Mint the `state-backend` stack's own B2 management key into its config. Returns its key id.

    The shape `b2_management` delivers to `physical`, under a role of its own
    (`b2.STATE_BACKEND_MANAGEMENT`): retirement matches a role's name, so one
    name for both would have each mint revoke the other stack's key. The
    stack declares the dump bucket and the dump key with it (rfc-006 §4.1).
    Its checkpoint and its passphrase are asked for before the seed is read,
    as for the appliance's OCI key.
    """
    delivered, _ = Delivery.deliver(
        open_slot=lambda: _state_backend_in_reach(stack),
        mint=lambda: b2.mint_management(kit, seed_entry=seed_entry, role=b2.STATE_BACKEND_MANAGEMENT),
        push=lambda key: _fill_state_backend(
            stack,
            secret={B2_KEY_ID_KEY: key.key_id, B2_KEY_KEY: key.key},
            plain={},
            holds=f'{b2.STATE_BACKEND_MANAGEMENT.name} ({key.key_id})',
        ),
    )
    return delivered.key_id


def state_backend_server(
    vault: escrow.Vault, *, stack: pulumi_config.Stack, now: dt.datetime | None = None
) -> pki.Credential:
    """Issue the appliance's server key and certificate into the `state-backend` stack's config. Returns them.

    For the address the box is reached at (`settings.ADDRESS`), which is the
    certificate's name and its only one (`pki.issue_server`). The key is a
    secret; the certificate and the CA's certificate, which the box hands its
    clients, are public and written in the clear. One issuance, both halves:
    a second call would mint a second key.

    The CA stays in the escrow, which is why issuing needs the kit and nothing
    else does (rfc-006 §5). Nothing is retired: the box authenticates to
    clients by the CA, and the certificate it serves stays valid until the
    replacement that carries this one.
    """
    _require_initialized(stack)
    log.info('recovering the state-backend CA from the escrow')
    authority = pki.Authority.from_pem(vault.recover(escrow.CA))
    server = authority.issue_server(appliance_settings.ADDRESS, now=now)
    ca = authority.certificate(now=now)
    expires = pki.not_valid_after(server.cert_pem)
    _fill_state_backend(
        stack,
        secret={SERVER_KEY_KEY: server.key_pem.decode().strip()},
        plain={SERVER_CERT_KEY: server.cert_pem.decode().strip(), CA_CERT_KEY: ca.cert_pem.decode().strip()},
        holds=f'a server certificate for {appliance_settings.ADDRESS}, valid until {expires.date().isoformat()}',
    )
    log.info('the box serves it from the replacement that carries it')
    return server


def upkeep_bundle(authority: pki.Authority, *, address: str) -> dict[str, str]:
    """A fresh client bundle for the role `upkeep` at `address`, by the file each part is in a bundle directory.

    The parts `appliance.write_client_bundle` writes for a workstation's
    bundle, under `kluster.lib.bundle`'s file names, each as that function
    writes it: the URL with its newline, and each PEM whole. A directory
    holding them is a bundle `bundle.read` and `bundle.ssl_env` read. Every
    call issues a new key (`appliance.client_bundle`).
    """
    issued = appliance.client_bundle(authority, name=appliance_settings.UPKEEP_ROLE, address=address)
    return {
        bundle.URL_FILE: f'{issued.url()}\n',
        bundle.CA_FILE: issued.ca_cert.decode(),
        bundle.CERT_FILE: issued.cert.decode(),
        bundle.KEY_FILE: issued.key.decode(),
    }


def state_backend_upkeep(open_vault: Callable[[], escrow.Vault], *, sealer: sealing.Sealer) -> dt.datetime:
    """Issue a fresh `upkeep` client bundle from the escrowed CA and seal it into `k8s-base`. Returns its leaf's expiry.

    For the address the box is reached at (`settings.ADDRESS`), which the
    bundle's connection string names. Its consumer is the state table's
    daily upkeep in the cluster, so the delivery is a seal, strict, for the
    Secret the census row names (`conventions.sealed.STATE_UPKEEP_BUNDLE`),
    whose data keys are the bundle's file names; the seal refuses a part the
    row does not carry.

    No other slot holds the leaf, so a fresh seal is the rotation. Nothing is
    retired: the box authenticates the CA rather than a leaf, so the leaf
    sealed before stays valid until it expires. The escrow is opened by
    `open_vault`, which reads the kit, only once the declaring stack is held
    to exist, so that refusal costs no kit prompt.
    """
    value = conventions.sealed.STATE_UPKEEP_BUNDLE
    _ = sealer.stack(value)
    log.info('recovering the state-backend CA from the escrow')
    authority = pki.Authority.from_pem(open_vault().recover(escrow.CA))
    parts = upkeep_bundle(authority, address=appliance_settings.ADDRESS)
    sealer.deliver(value, parts)
    expires = pki.not_valid_after(parts[bundle.CERT_FILE].encode())
    log.info(
        "the state table's upkeep reads as `%s` from the apply that hands it the sealed %s; its leaf is valid until %s",
        appliance_settings.UPKEEP_ROLE,
        value.name,
        expires.date().isoformat(),
    )
    return expires


def committed_target(path: Path) -> Path:
    """`path`, refused unless it is in the checkout this package runs from.

    A file a command writes for the operator to commit is written only by a
    package running from the checkout it belongs to: an installed one
    resolves the path inside that installation, where no commit picks the
    file up, while the value it wrote beside the file lands for real.
    """
    root = lib_workstation.repo_root()
    if not path.resolve().is_relative_to(root.resolve()):
        raise lib_workstation.WorkstationError(
            f'{path} is not in the checkout at {root}: it is a file to commit, so it is written only by a '
            'package running from the checkout it belongs to'
        )
    return path


def state_backend_host_key(*, stack: pulumi_config.Stack, public_file: Path) -> str:
    """Draw the box's SSH host key: the private half into the stack's config, the public half into `public_file`.

    Returns the public line. Ed25519, which is the one algorithm the client
    is told to accept (`state-backend ssh`). Drawn here rather than on the box, so
    the key is stable across replacements and the pin is known before a box
    boots with it; no provider issues it and nothing escrows it, since a lost
    one costs a fresh draw and a replacement (rfc-006 §5).

    **Config before file.** The configuration is written and read back
    first, and the public half is derived from what was written: a file that
    named a key the configuration does not hold would pin a box nobody can
    reach, where a configuration whose file was not written yet is repaired
    by running this again. Re-running is the rotation, which the box adopts at
    its next replacement.
    """
    _require_initialized(stack)
    private = (
        Ed25519PrivateKey.generate()
        .private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH, serialization.NoEncryption())
        .decode()
        .strip()
    )
    public = committed.public_host_key(private)
    _fill_state_backend(stack, secret={HOST_KEY_KEY: private}, plain={}, holds='an ed25519 SSH host key')
    _ = public_file.write_text(
        "# The state-backend appliance's SSH host key, public half (docs/credentials.md §3). The\n"
        f'# private half is `{HOST_KEY_KEY}` in Pulumi.{stack.name}.yaml, under the operator passphrase.\n'
        f'# Written by `credentials derived {STATE_BACKEND_HOST_KEY_ROW} generate`; replaced by running it again.\n'
        f'{public}\n'
    )
    log.info(
        'commit %s and Pulumi.%s.yaml together; the box carries the key from its next replacement',
        public_file,
        stack.name,
    )
    return public


def _tool_check(value: str, name: str) -> None:
    """The pinned `age`'s parse of one recipient (`age.check_recipient`), refusing as an `AgeError`."""
    age.check_recipient(value, name=name)


def backup_recipients(path: Path) -> dict[str, str]:
    """The recipients file as label → recipient, each recipient one the pinned `age` parses; empty while no file exists.

    The grammar is the file's reader (`committed.backup_recipients`); what
    this adds is the tool's own parse of every recipient, which a script can
    ask and the stack does not (`age.check_recipient`), and the writer's
    reading of an absent file as nothing on file yet. A refusal is an
    `age.AgeError`, which is what `check` prints, and it names a line by its
    number and never quotes it.
    """
    if not path.is_file():
        return {}
    try:
        return committed.backup_recipients(path, check=_tool_check)
    except committed.Refused as exc:
        raise age.AgeError(str(exc)) from None


def _write_backup_recipients(path: Path, recipients: dict[str, str]) -> None:
    lines = ''.join(
        f'{label} {recipients[label]}\n' for label in sorted(recipients, key=lambda label: int(label.rsplit('/', 1)[1]))
    )
    _ = path.write_text(
        "# The age backup identities' public halves (docs/credentials.md §3): one line per\n"
        '# escrowed generation the appliance encrypts its dumps to, the escrow label and then\n'
        '# the recipient. Written by `credentials derived backup-age-<N> generate`;\n'
        '# `credentials derived check` holds the labels to the escrow.\n'
        f'{lines}'
    )


def backup_age_recipient(vault: escrow.Vault, label: str, *, recipients_file: Path) -> str:
    """Put one backup generation's public half in the recipients file, escrowing the generation first where it is not. Returns the recipient.

    A generation the escrow does not hold yet is drawn and escrowed
    (`escrow.generate`); one it holds is recovered, which is how the file is
    written once for the generations escrowed before it existed: a backup
    label holds one identity for its lifetime (`escrow.Label.single`), so
    there is nothing to draw. Either way the recipient is computed from the
    escrowed identity by the tool, so the file cannot name a key the escrow
    does not hold.

    The file keeps the generations the box encrypts to (`escrow.backup_labels`)
    and no other: a generation the window has left is dropped, and a line
    that disagrees with the escrow is replaced, with a warning, since the
    escrow is what every dump is opened with.
    """
    window = escrow.backup_labels()
    if label not in window:
        raise escrow.EscrowError(
            f'{label} is not a generation the appliance encrypts to; the window is {", ".join(window)}'
        )
    # The file is read before anything is drawn, so a line that refuses
    # stops the run with the escrow as it was.
    on_file = backup_recipients(recipients_file)
    if vault.registry.generations(label):
        log.info('%s is escrowed already; recovering it for its public half', label)
        secret = vault.recover(label)
    else:
        secret = escrow.generate(vault, label)
    public = age.recipient(secret)

    kept = {held: value for held, value in on_file.items() if held in window}
    for dropped in sorted(set(on_file) - set(kept)):
        log.info('%s has left the window; dropping its line from %s', dropped, recipients_file)
    if kept.get(label) == public and kept == on_file:
        log.info('%s already names %s for %s', recipients_file, public, label)
        return public
    if label in kept and kept[label] != public:
        log.warning('%s named another recipient for %s than the escrow holds; replacing it', recipients_file, label)
    kept[label] = public
    _write_backup_recipients(recipients_file, kept)
    log.info('%s names %s for %s; commit it', recipients_file, public, label)
    return public


def host_key_problems(path: Path) -> list[str]:
    """What is wrong with the committed host key's public half. No kit, no key.

    The file holds one `ssh-ed25519` line (`committed.host_key`); an absent
    one is a problem, since the `state-backend` stack refuses to plan without
    it and `state-backend ssh` pins the box to it. Whether it is the public
    half of the key in the stack's configuration is what only the operator
    passphrase can answer; the stack's component holds the two to each other
    before it plans (`refuse_out_of_step`).
    """
    try:
        _ = committed.host_key(path)
    except committed.Refused as exc:
        return [str(exc)]
    return []


def backup_recipients_problems(registry: escrow.Registry, path: Path) -> list[str]:
    """What is wrong with the recipients file, held to the pin and the escrow. No kit, no key.

    The file names the generations of the box's window, each once, each a
    native recipient and each escrowed, and nothing newer than the pin is on
    file or escrowed. Where a rotation stands unfinished, the problems name
    what finishes it (`committed.out_of_step`). Whether each recipient is the
    public half of the identity escrowed under its label is what only the kit
    can answer; `backup_age_recipient` computes it from that identity when it
    writes. An absent file names nothing, so each generation's row is a
    problem.
    """
    try:
        on_file = backup_recipients(path)
    except age.AgeMissing:
        raise
    except age.AgeError as exc:
        return [str(exc)]
    return committed.out_of_step(path, on_file, escrowed=registry.labels())


def _push(forge: github_secrets.Forge, slot: github_secrets.Slot, value: str) -> None:
    """Push one GitHub secret through the sink and prove it landed, as far as the channel can.

    The value is never readable again, so what is checked is what the map's
    sink checks (`slots.py`): the name is in the listing afterwards and its
    timestamp moved. The name separates a push that happened from one that
    was refused, which is the failure guarded against; on a rotation the name
    was there before, and the timestamp is what says this run's push is the
    one listed -- two pushes inside one second share one, which is worth a
    word rather than a failure. A push that does not show there ends the
    run, and what that leaves behind is the caller's to say.
    """
    before = forge.listing(slot).get(slot.name)
    log.info('pushing %s (gh encrypts it on the way out)', slot)
    forge.put(slot, value)
    after = forge.listing(slot).get(slot.name)
    if after is None:
        raise pulumi_config.SlotRefused(f'{slot}: pushed, but the secret listing does not show it')
    if before is not None and after == before:
        log.warning('%s: the listing still reads %s - a re-push inside one second looks like this', slot, after)
    else:
        log.info('%s: updated %s', slot, after)


def drill_age_identity(forge: github_secrets.Forge, *, recipient_file: Path, rotate: bool) -> str:
    """Draw the drill age identity: private half to the ops-repo Environment, public half to a file.

    Returns the recipient written. The identity exists in this process, then
    on `gh`'s standard input, then in the Environment: no file, no kit row,
    no escrow ciphertext ever holds the private half, and `age.Identity`
    keeps it out of every repr. Losing the Environment secret costs a
    `--rotate` and the replacement that follows, never a byte of data, because
    every dump it opens is also encrypted to an escrowed generation.

    **The recipient on file is what refuses a second generation.** The row is
    no escrow label, so nothing counts its generations; the committed public
    half is the one durable trace of a key already in service, and drawing
    over it would leave the appliance encrypting to a key the Environment
    no longer holds until the next replacement. `rotate` says that is the
    intent -- and is refused when there is nothing on file to rotate, since
    an operator who believes a key exists where none does is about to skip
    the replacement that installs it.

    **`rotate` asks only whether the file is there, and never reads it.** A
    recipient on file that `appliance.drill_recipient` refuses -- a hand edit
    or a truncated write, a second line -- is repaired by drawing a
    successor over it, since the public half cannot be recomputed from an
    Environment secret nobody can read back. Without `rotate` the file is
    read, and such a refusal names `--rotate` as the repair.

    **Push before write, because the file is the durable half.** An
    Environment secret with no recipient on file costs a re-run; a committed
    recipient whose private half never landed is a dump encrypted to a key
    nobody holds -- harmless to the data, and a drill failure found a
    quarter later. The push is verified through the listing as every GitHub
    push is (`slots.py`), and a push that does not show there ends the run
    with the file untouched.

    What follows the write is the operator's: commit the file, then
    `operator-stack state-backend up --force --issue N` -- the recipient list is part
    of the box's bill of materials, so the plain run names the replacement
    and stops -- which dumps the box, replaces it and restores into the new
    one. The first object the drill can open is the first dump written after
    that replacement.
    """
    if rotate:
        if not recipient_file.is_file():
            raise pulumi_config.SlotRefused(
                f'--rotate, but {recipient_file} names no drill recipient to rotate; the first generation is '
                'drawn without it'
            )
    else:
        try:
            on_file = appliance.drill_recipient(recipient_file)
        except age.AgeMissing:
            raise
        except age.AgeError as exc:
            # No refusal of `drill_recipient` carries the line, so this one
            # does not either.
            raise pulumi_config.SlotRefused(f'{exc}; `--rotate` draws a successor over it') from exc
        if on_file is not None:
            raise pulumi_config.SlotRefused(
                f'{recipient_file} already names a drill recipient, so a drill key is in service; '
                '`--rotate` draws its successor, and the sequence it starts is: commit the file, '
                '`operator-stack state-backend up --force --issue N`, then a fresh dump for the drill to open'
            )
    slot = DRILL_AGE_IDENTITY_SLOT
    log.info('drawing the drill age identity with %s', age.KEYGEN)
    identity = age.generate()
    # The secret line alone, as `age-keygen` prints it minus its comment
    # lines and with no trailing newline, which `gh` would trim in any case
    # (`github_secrets.Forge.put`): the drill writes the value to a file it
    # hands `state-backend restore --identity-file`, which reads it line by
    # line.
    _push(forge, slot, identity.secret)
    log.info('%s holds the private half; writing the public half to %s', slot, recipient_file)
    _ = recipient_file.write_text(
        '# The drill age identity, public half (docs/credentials.md §3). The private\n'
        f'# half is the {slot}; nothing on disk holds it.\n'
        f'# Written by `credentials derived {DRILL_AGE_IDENTITY_ROW} generate`; replaced by `--rotate`.\n'
        f'{identity.public}\n'
    )
    log.info('commit %s; the appliance encrypts to it from the replacement that carries it:', recipient_file)
    log.info(
        '    operator-stack state-backend up --force --issue N    # dumps the box, replaces it, restores into the new one'
    )
    return identity.public


def etcd_drill_age_identity(*, sealer: sealing.Sealer, recipient_file: Path) -> str:
    """Draw the etcd restore-verify's age identity: private half sealed into `k8s-base`, public half to a file.

    Returns the recipient written. The identity exists in this process, on
    `kubeseal`'s standard input and as ciphertext only the cluster opens: no
    file, no kit row and no escrow ciphertext holds the private half in the
    clear, and `age.Identity` keeps it out of every repr. It is escrowed
    nowhere, because every etcd snapshot it opens also opens with an escrowed
    backup generation; losing it costs a fresh draw, never a snapshot. The
    seal is strict, for the Secret the census row names
    (`conventions.sealed.ETCD_DRILL_IDENTITY`), and its value is the identity
    line as an identity file holds it.

    **Re-running is the rotation**, and it is the seal again for a cluster
    that does not hold the key the committed ciphertext was sealed to:
    the private half cannot be read back out of the cluster, so each run
    draws a fresh identity over both halves. The run writes both, and they
    are committed together, so `main` never holds one half without the
    other.

    **The stack first, then the seal, then the file.** The declaring stack is
    held to exist before anything is drawn, so a refusal costs nothing. The
    file is written only once the ciphertext is written and read back, since a
    recipient on file whose private half was never sealed is, once
    `k8s-base` reads the file, a snapshot encrypted to a key nothing holds --
    harmless to the data, and the next daily restore-verify fails at its
    decryption -- where a seal with no file yet is repaired by running this
    again.
    """
    value = conventions.sealed.ETCD_DRILL_IDENTITY
    _ = sealer.stack(value)
    log.info('drawing the etcd restore-verify age identity with %s', age.KEYGEN)
    identity = age.generate()
    (key,) = value.keys
    sealer.deliver(value, {key: f'{identity.secret}\n'})
    log.info('%s holds the sealed private half; writing the public half to %s', value.stack, recipient_file)
    _ = recipient_file.write_text(
        "# The etcd restore-verify's age identity, public half (docs/credentials.md §3). The\n"
        f'# private half is sealed into Pulumi.{value.stack}.yaml at {value.path(key)}; nothing\n'
        '# on disk holds it in the clear.\n'
        f'# Written by `credentials derived {ETCD_DRILL_AGE_IDENTITY_ROW} generate`; replaced by running it again.\n'
        f'{identity.public}\n'
    )
    log.info('commit %s and Pulumi.%s.yaml together', recipient_file, value.stack)
    return identity.public


def _push_drill_api_key(forge: github_secrets.Forge, key: oci_iam.ApiKey) -> None:
    """Write the drill's OCI signing configuration into its three Environment secrets.

    The same three values `_push_api_key` writes into a stack's config, for
    the same reasons -- the fingerprint computed from the key at push time, the
    PEM without its trailing newline -- landing as three secrets because a
    GitHub secret is one string and a workflow assembles the configuration
    file out of them. Each push is verified through the listing before the
    next one starts, so a run that stops part way leaves a set the drill
    cannot sign with rather than one that signs as the wrong user.
    """
    _push(forge, DRILL_OCI_USER_SLOT, key.user)
    _push(forge, DRILL_OCI_FINGERPRINT_SLOT, key.fingerprint)
    _push(forge, DRILL_OCI_PRIVATE_KEY_SLOT, key.private_key.strip())


def _drill_environment_in_reach(forge: github_secrets.Forge) -> None:
    """Refuse a drill credential the ops repository's `drill` Environment has no way to take, before it is minted.

    The admin token lists the Environment's secrets, which one that is
    revoked, or was not given the repository, does not, and which an
    Environment that is not declared does not answer. Every slot of the row is
    in that one collection, so any of them stands for it. A token that may
    read the secrets and not write them passes here and is met at the push.
    """
    log.info('asking %s what its %s Environment holds', DRILL_OCI_USER_SLOT.repository, DRILL_OCI_USER_SLOT.environment)
    _ = forge.listing(DRILL_OCI_USER_SLOT)


def _dump_bucket(session: b2.Session) -> str:
    """The id of the bucket the appliance dumps into, which is what confines the drill's key.

    Looked up rather than created: the `state-backend` stack declares the
    bucket and its retention, and a drill that finds no bucket has nothing to
    read -- creating one here would mint a reader over an empty prefix and
    report success.
    """
    name = appliance_settings.B2_BUCKET
    found = session.buckets(name)
    if not found:
        raise pulumi_config.SlotRefused(
            f'the B2 account holds no bucket named {name}, so there is nothing for a drill to read; '
            'the state-backend stack declares it'
        )
    return found[0].bucket_id


def drill_credentials(
    kit: kdbx.KdbxStore,
    forge: github_secrets.Forge,
    *,
    only: str | None = None,
    oci_seed_entry: str = OCI_SEED_ENTRY,
    b2_seed_entry: str = B2_SEED_ENTRY,
    connect: oci_iam.Connect = oci_iam.identity_client,
) -> dict[str, str]:
    """Mint the rebuild drill's OCI and B2 keys into the ops repository's `drill` Environment.

    Returns the identifiers delivered, by half: the OCI user OCID and the B2
    key id, which is what an operator matches against a console listing.

    Two mints the `physical` rows already run, aimed at the drill's own
    boundaries. The OCI half is `oci_iam.mint_api_key` for the `drill`
    consumer: its user, group and policy under one name, confined to the
    compartment `conventions` names for it and created there on the first
    run, which prints the OCID to record. **No `--compartment` override on
    this row.** That flag exists for rehearsing a bring-up in a tenancy that
    is not this installation's, where no recorded name applies; the drill
    compartment is a recorded name in the recorded tenancy, and the mint is
    held to it (`oci_iam.verify_tenancy`) -- a drill key confined to a
    compartment named on the command line is a key whose bound no test holds.
    The B2 half is `b2.mint_drill_read_key` over the bucket the appliance
    dumps into: list and read on the dump prefix, verified by listing it as
    the new key.

    Each half goes through `Delivery`: mint, push its carriers, verify each
    through the listing, and only then retire what it supersedes -- so a push
    that fails leaves the predecessor live, and the halves are independent of
    each other's failure. Re-running is the rotation of both; `only` rotates
    one.

    **Every refusal the run can know before minting fires before anything is
    minted.** The Environment the halves are pushed into is listed first of
    all (`_drill_environment_in_reach`). The B2 half's preconditions -- the
    seed opens, the account is the recorded one, the dump bucket exists -- are
    resolved ahead of the OCI half whenever the B2 half runs, so a run against
    an account with no bucket creates nothing on either platform, rather than
    rotating the OCI key and then refusing with nothing said about it.

    Nothing here writes a file: the carriers exist in this process, on `gh`'s
    standard input and in the Environment. Assembling a signing configuration
    and a B2 credential out of them is the workflow's step (state-backend.md
    §7.3), which reads the tenancy, the region and the compartment from the
    checkout it pins rather than from a secret.
    """
    if only is not None and only not in DRILL_HALVES:
        raise pulumi_config.SlotRefused(
            f'{only!r} is no half of the drill credentials; the halves are {", ".join(DRILL_HALVES)}'
        )
    halves = DRILL_HALVES if only is None else (only,)
    delivered: dict[str, str] = {}

    @functools.cache
    def reader_scope() -> tuple[b2.Session, str]:
        session = b2.Session.from_entry(kit, b2_seed_entry)
        b2.verify_account(session.account_id)
        return session, _dump_bucket(session)

    def mint_oci() -> Delivery[oci_iam.ApiKey]:
        if DRILL_B2_HALF in halves:
            _ = reader_scope()
        return oci_iam.mint_api_key(kit, consumer=conventions.DRILL, seed_entry=oci_seed_entry, connect=connect)

    def mint_b2() -> Delivery[b2.AppKey]:
        session, bucket_id = reader_scope()
        return b2.mint_drill_read_key(session, bucket_id=bucket_id)

    if DRILL_OCI_HALF in halves:
        key, _ = Delivery.deliver(
            open_slot=lambda: _drill_environment_in_reach(forge),
            mint=mint_oci,
            push=lambda key: _push_drill_api_key(forge, key),
        )
        log.info('the drill signs as %s (%s) from now on', oci_iam.Identity.name_for(conventions.DRILL), key.user)
        delivered[DRILL_OCI_HALF] = key.user

    if DRILL_B2_HALF in halves:

        def push_read_key(read_key: b2.AppKey) -> None:
            _push(forge, DRILL_B2_KEY_ID_SLOT, read_key.key_id)
            _push(forge, DRILL_B2_KEY_SLOT, read_key.key)

        read_key, _ = Delivery.deliver(
            open_slot=lambda: _drill_environment_in_reach(forge), mint=mint_b2, push=push_read_key
        )
        log.info('the drill reads the dump prefix as %s (%s) from now on', b2.DRILL_READ_NAME, read_key.key_id)
        delivered[DRILL_B2_HALF] = read_key.key_id

    return delivered


def _freshness_data(key: b2.AppKey) -> dict[str, str]:
    """Which half of a minted B2 key each data key of the sealed freshness key carries.

    A data key the census row does not name is refused by the seal itself
    (`sealing.Sealer.seal`), so the two cannot drift apart unseen.
    """
    return {'AWS_ACCESS_KEY_ID': key.key_id, 'AWS_SECRET_ACCESS_KEY': key.key}


def b2_freshness_dumps(kit: kdbx.KdbxStore, *, sealer: sealing.Sealer, seed_entry: str = B2_SEED_ENTRY) -> str:
    """Mint the dump-freshness key and seal it into the stack that declares it. Returns its key id.

    `b2.mint_freshness_dumps_key` over the bucket the appliance dumps into --
    a listing of the dump prefix and nothing else, verified by listing it as
    the new key -- sealed strict for the cluster's dump-age check in the
    monitoring namespace under the name its row in `conventions.sealed`
    gives it (`conventions.sealed.B2_FRESHNESS_DUMPS`), and the ciphertext
    written in the clear into `k8s-base`'s configuration. Re-running is the
    rotation.

    **The predecessor is retired only once the ciphertext is written**,
    because the mint retires every other key of its name: a seal or a write
    that failed would otherwise leave the check holding a retired key. A
    failure at any step leaves the key the check holds live.

    **Every refusal the run can know before minting fires before anything is
    minted**: a declaring stack that does not exist or that this machine has
    no backend to reach; then a seed in an account other than the one
    `conventions` records, and a dump bucket the account does not hold. The
    bucket is looked up rather than converged, for the reason the drill's mint
    looks it up: a check over a bucket that does not exist has nothing to
    measure, and creating one here would mint a key over an empty prefix the
    check then reports as never dumped into.
    """
    value = conventions.sealed.B2_FRESHNESS_DUMPS

    def mint() -> Delivery[b2.AppKey]:
        session = b2.Session.from_entry(kit, seed_entry)
        b2.verify_account(session.account_id)
        return b2.mint_freshness_dumps_key(session, bucket_id=_dump_bucket(session))

    delivered, _ = Delivery.deliver(
        open_slot=lambda: sealer.stack(value),
        mint=mint,
        push=lambda key: sealer.deliver(value, _freshness_data(key)),
    )
    log.info(
        "the cluster's dump-age check lists the dump prefix as %s (%s) from the apply that hands it the sealed %s",
        b2.FRESHNESS_DUMPS_NAME,
        delivered.key_id,
        value.name,
    )
    return delivered.key_id


def aws_archive_management(kit: kdbx.KdbxStore, *, stack: pulumi_config.Stack, seed_entry: str = AWS_SEED_ENTRY) -> str:
    """Mint the archive bucket's management key into a stack's config. Returns its key id.

    The bucket's settings and no object in it (`aws.MANAGEMENT`), as the B2
    management key carries no file capability. Both halves are secrets, for
    the reason `b2_management`'s are, and the stack's passphrase and backend
    are found before the seed is read (`_stack_in_reach`).
    """
    delivered, _ = Delivery.deliver(
        open_slot=lambda: _stack_in_reach(stack),
        mint=lambda: aws.mint_archive_key(kit, seed_entry=seed_entry, role=aws.MANAGEMENT),
        push=lambda key: stack.fill(
            secret={conventions.AWS_ACCESS_KEY_ID: key.key_id, conventions.AWS_SECRET_ACCESS_KEY: key.secret},
            plain={},
            holds=f'{aws.MANAGEMENT.name} ({key.key_id})',
        ),
    )
    return delivered.key_id


def aws_archive_writer(kit: kdbx.KdbxStore, *, sealer: sealing.Sealer, seed_entry: str = AWS_SEED_ENTRY) -> str:
    """Mint the archive bucket's writer key and seal it into the stack that declares it. Returns its key id.

    `aws.WRITER`: it lists, reads and writes the bucket's objects and deletes
    no version of one. Sealed under the row the census gives it
    (`conventions.sealed.ARCHIVE_WRITER_KEY`), whose stack is held to exist
    before the seed is read. The predecessor is retired once the ciphertext
    is written, so a failure before that leaves the key the cluster holds
    live, but for a run that found two keys and made room by deleting that one
    (`aws._make_room`).
    """
    value = conventions.sealed.ARCHIVE_WRITER_KEY
    delivered, _ = Delivery.deliver(
        open_slot=lambda: sealer.stack(value),
        mint=lambda: aws.mint_archive_key(kit, seed_entry=seed_entry, role=aws.WRITER),
        push=lambda key: sealer.deliver(value, {'AWS_ACCESS_KEY_ID': key.key_id, 'AWS_SECRET_ACCESS_KEY': key.secret}),
    )
    log.info(
        'the copy into the archive bucket is written as %s (%s) from the apply that hands it the sealed %s',
        aws.WRITER.name,
        delivered.key_id,
        value.name,
    )
    return delivered.key_id
