"""The sealed values: what `credentials` seals, and where the stack that declares each one reads it.

A sealed value is `kubeseal` ciphertext of a Secret's data, which opens with
the cluster's sealing key alone. It needs no stack encryption, so it is a
**plain** value in the configuration of the stack that declares it, committed
in the clear beside that stack's config secrets (credentials.md §1 rule 6,
rfc-007 §6.2). Two programs agree on each one: the `credentials` command seals
it and writes it there, and the stack program reads it there and hands it to
`sealed_secret`. Two readers is what places the census here. A row lands ahead
of what reads it, with its ciphertext between the two (credentials.md §1 rule
6, "A sealed value is on `main` before what reads it"), and until its reader
lands it says what that reader waits on (`SealedValue.unread`).

Each row names the Secret it becomes, the namespace that Secret lives in, the
keys of its data, the scope it is sealed at and the stack that declares it.
Where its ciphertext lives follows from the row (`SealedValue.path`): one
structured key, `CONFIG_KEY`, keyed by the value's name and then by its data
key, in the project's own namespace like every other key the programs read.
The program reads it back by the same row's path
(`kluster.lib.k8s.sealed_ciphertext`), so the writer and the reader cannot
name two places.

A row sealed namespace-wide opens under any name in its namespace, so its name
says where its ciphertext is kept rather than which Secret it becomes: a
namespace's writer keys, which every Secret there that backs up carries under
its own name (`writer_key`). A ciphertext ported from the legacy cluster as it is
has no row: it is not sealed here, the component that declares it is its one
reader, and that component names it and the namespace it was sealed to
(declarative/workloads.md §5).

Read qualified -- `conventions.sealed.DNS01_TOKEN` -- because the module path
says what a prefix on every name would otherwise have to.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType

from kluster.conventions.backup import (
    BACKED_NAMESPACES,
    ETCD_READER_SCOPE,
    ETCD_SCOPE,
    BackupFamily,
    repo_path,
    writer_scope,
)
from kluster.conventions.cluster import (
    BGP_SECRETS_NAMESPACE,
    CERT_MANAGER_NAMESPACE,
    ETCD_BACKUP_NAMESPACE,
    MONITORING_NAMESPACE,
    RUNNERS_NAMESPACE,
    STATE_UPKEEP_NAMESPACE,
    WRITER_KEY_FIELDS,
)
from kluster.conventions.identity import STACK_NAMES
from kluster.conventions.sso import CONNECTORS, Connector, Redirects

__all__ = (
    'ALERT_WEBHOOK',
    'ARCHIVE_WRITER_KEY',
    'AUTHELIA_STORAGE_KEY',
    'B2_FRESHNESS_DUMPS',
    'BGP_PASSWORD',
    'CONFIG_KEY',
    'CONNECTOR_SECRETS',
    'DKIM_EXIM',
    'DNS01_TOKEN',
    'ETCD_DRILL_IDENTITY',
    'ETCD_READER_KEY',
    'ETCD_WRITER_KEY',
    'GITHUB_ALERTS_KEY',
    'GITHUB_TRIGGER_KEY',
    'GRAFANA_CLIENT',
    'NAMESPACE_WRITER_KEYS',
    'OCI_ADDRESS_READER',
    'OCI_METRICS',
    'QBITTORRENT_API_KEY',
    'QBITTORRENT_API_KEY_ALPHABET',
    'QBITTORRENT_API_KEY_FORM',
    'QBITTORRENT_API_KEY_LENGTH',
    'QBITTORRENT_API_KEY_PREFIX',
    'READER_KEYS_BY_SCOPE',
    'RUNNER_REGISTRATION',
    'STATE_UPKEEP_BUNDLE',
    'VALUES',
    'WRITER_KEYS_BY_SCOPE',
    'WRITER_KEY_STACKS',
    'SealedValue',
    'SealingCommand',
    'SealingScope',
    'WriterKey',
    'config_path',
    'connector_digest_key',
    'connector_redirect_key',
    'writer_key',
)


class SealingScope(StrEnum):
    """How much of a SealedSecret's identity its ciphertext is bound to.

    The scope is sealed *into* the ciphertext by `kubeseal`, so it describes
    how the value was produced rather than being a switch that can be flipped
    afterwards: a manifest whose annotation disagrees with the sealing it was
    given simply fails to decrypt. The values are `kubeseal --scope`'s own.
    """

    STRICT = 'strict'
    """Name and namespace both fixed. `kubeseal`'s own default, and the scope
    of every value `credentials` seals but the writer keys: nothing about one
    will be renamed."""

    NAMESPACE_WIDE = 'namespace-wide'
    """Namespace fixed, any name. What the legacy cluster's secrets carry, so
    it stays the default of `sealed_secret`: the migration restores the legacy
    sealing key and ports the existing manifests unchanged
    (cluster/migration.md §0.5), and a different default would re-seal all of
    them for no gain. The writer keys are sealed at it too, because one
    ciphertext serves every Secret of its namespace that backs up, under that
    Secret's own name (`writer_key`)."""


#: The structured configuration key every sealed value lives under, keyed by
#: the value's name and then by its data key. Bare, and therefore in the
#: project's own namespace, which is the one `pulumi.Config()` resolves
#: against inside the program.
CONFIG_KEY = 'sealedSecrets'


def config_path(name: str, keys: tuple[str, ...], key: str) -> str:
    """Where the ciphertext of `name`'s data key `key` is, as `pulumi config set --path` names it.

    The one spelling of the place for both kinds of sealed ciphertext, a
    census row (`SealedValue`) and one ported from the legacy cluster
    (`kluster.lib.k8s.PortedSecret`), whose `path` each returns this. Each
    segment quoted, because `--path` reads every dot as a level: a data key
    such as `tls.key` would otherwise land one level below the value's name,
    where the program, which reads the name and then the data key, finds
    nothing. Refused for a key outside `keys`, the data keys the value
    carries, which is the one way a writer and a reader of the same value
    could otherwise name two places.
    """
    if key not in keys:
        raise KeyError(f'{name} carries {", ".join(keys)}, not {key}')
    return f'{CONFIG_KEY}["{name}"]["{key}"]'


@dataclass(frozen=True)
class SealingCommand:
    """The `credentials derived` command that seals a census row's value: the register row, and its verb there.

    The register (`kluster.scripts.credentials.slots.ROWS`) is the one place
    that maps a census row to the row that delivers it, and a script is
    nothing a program may import (style/pulumi.md, "Layering"), so the
    command is spelled here, where the program reads it to name what seals an
    absent value (`kluster.lib.k8s.sealed_ciphertext`). It is held to the
    register and to the command tree by a seam test
    (`tests/test_conventions.py`).
    """

    row: str
    """The register row, which is the `credentials derived` subcommand."""
    verb: str
    """The row's verb that seals the value: not one verb for every row, since
    a value a stack or the escrow already holds is sealed from there by a
    verb of its own."""

    def __str__(self) -> str:
        return f'credentials derived {self.row} {self.verb}'


@dataclass(frozen=True)
class SealedValue:
    """One Secret the cluster receives as a SealedSecret, and where its ciphertext is committed."""

    name: str
    """The value's name under `CONFIG_KEY`, and the name `kubeseal` seals it
    for. Strict, it is the Secret's name too, which the SealedSecret carries."""
    namespace: str
    keys: tuple[str, ...]
    """The keys of the Secret's data, each sealed on its own."""
    stack: str
    """The stack that declares the SealedSecret, and whose configuration holds
    the ciphertext."""
    sealed_by: SealingCommand
    """The command that seals the value into `stack`'s configuration, which
    the program names when it finds the value absent."""
    scope: SealingScope = SealingScope.STRICT
    unread: str = ''
    """What stands between the value and a program that reads it; empty once
    `stack`'s program reads it. A value marked here is sealed and committed
    like any other, and its stack's program declares nothing from it, so a
    run that finds it absent goes on rather than stopping at its read."""

    def path(self, key: str) -> str:
        """Where the ciphertext of `key` is (`config_path`); refused for a key the value does not carry."""
        return config_path(self.name, self.keys, key)


#: The Cloudflare token cert-manager's cluster issuer answers DNS-01 challenges
#: with (rfc-007 §5.2), in the namespace a cluster issuer's credentials are
#: read from under the chart's defaults.
DNS01_TOKEN = SealedValue(
    name='cloudflare-dns01',
    namespace=CERT_MANAGER_NAMESPACE,
    keys=('api-token',),
    stack=STACK_NAMES.k8s_base,
    sealed_by=SealingCommand('cloudflare-dns01', 'mint'),
)

#: The worker's end of the BGP session's MD5 password: Cilium's BGPv2
#: `authSecretRef` reads the key `password` from a Secret in its secrets
#: namespace (rfc-007 §4.6).
BGP_PASSWORD = SealedValue(
    name='bgp-password',
    namespace=BGP_SECRETS_NAMESPACE,
    keys=('password',),
    stack=STACK_NAMES.k8s_base,
    sealed_by=SealingCommand('bgp', 'seal'),
)

#: The id of the Home Assistant webhook alertmanager posts to, the one secret
#: part of its URL (rfc-007 §7.3). The rest of the URL is Home Assistant's
#: address, port and path, which the monitoring component composes around the
#: id from `conventions` (`components.monitoring.webhook_url`), so the address
#: is held once, in `HOME_ASSISTANT`, and a moved address needs no new seal.
ALERT_WEBHOOK = SealedValue(
    name='alert-webhook',
    namespace=MONITORING_NAMESPACE,
    keys=('id',),
    stack=STACK_NAMES.k8s_base,
    sealed_by=SealingCommand('alert-webhook', 'record'),
)

#: The alerts App's private key (`conventions.forge.ALERTS_APP`), from which
#: an installation token that writes the ops repository's issues is minted in
#: the cluster, by the issue receiver, which reads it from this Secret
#: (`components.monitoring.issues`, cluster/architecture.md §4.3). Made on the
#: App's page, escrowed
#: as `github/alerts-key`, and sealed here from the escrow by `credentials
#: derived github-alerts-key` (credentials.md §2.2), so a rebuilt cluster takes
#: it again with no visit to that page. Its one data key holds the PEM as the
#: page downloads it.
GITHUB_ALERTS_KEY = SealedValue(
    name='github-alerts-key',
    namespace=MONITORING_NAMESPACE,
    keys=('private-key',),
    stack=STACK_NAMES.k8s_base,
    sealed_by=SealingCommand('github-alerts-key', 'seal'),
)

#: The trigger App's private key (`conventions.forge.TRIGGER_APP`), from which
#: an installation token that starts the weekly drift check is minted
#: (credentials.md §3). Made on the App's page, escrowed as
#: `github/trigger-key`, and sealed here from the escrow by `credentials
#: derived github-trigger-key`, as the alerts App's is. Its one data key holds
#: the PEM as the page downloads it.
GITHUB_TRIGGER_KEY = SealedValue(
    name='github-trigger-key',
    namespace=MONITORING_NAMESPACE,
    keys=('private-key',),
    stack=STACK_NAMES.k8s_base,
    sealed_by=SealingCommand('github-trigger-key', 'seal'),
    unread='the ops repository starts the weekly drift check, with its own secret of the key, until the cluster does',
)

#: Grafana's OpenID Connect client, its identifier and its secret, which
#: Grafana signs in through the portal with (`conventions.sso.CLIENTS`, under
#: `mon`). Carried from the legacy cluster, whose Grafana signs in as the same
#: client, and sealed afresh here, since Grafana moves into the monitoring
#: namespace rather than keeping its legacy one (declarative/workloads.md §5):
#: `credentials derived grafana-client record` takes the legacy Secret's data
#: whole. The data keys are that Secret's, and each value is sealed as it
#: holds it, decoded and stripped of surrounding whitespace.
GRAFANA_CLIENT = SealedValue(
    name='grafana-client',
    namespace=MONITORING_NAMESPACE,
    keys=('oauth_client_id', 'oauth_client_secret'),
    stack=STACK_NAMES.k8s_base,
    sealed_by=SealingCommand('grafana-client', 'record'),
)

#: The OCI API key the pull of OCI's series signs with: its own user's, whose
#: one statement reads the metric namespaces `providers.OCI_PULLED_METRICS` of
#: `physical`'s compartment (credentials.md §3). Its data keys are what the OCI SDK's
#: configuration calls the three parts a key carries -- the user it signs as,
#: the key's fingerprint and the PEM -- so a reader hands them over by name;
#: the tenancy and the region are constants of `conventions`, and travel with
#: no credential.
OCI_METRICS = SealedValue(
    name='oci-metrics',
    namespace=MONITORING_NAMESPACE,
    keys=('fingerprint', 'key_content', 'user'),
    stack=STACK_NAMES.k8s_base,
    sealed_by=SealingCommand('oci-metrics', 'mint'),
)

#: The OCI API key the state backend's address is read with: its own user's,
#: which follows the reserved address to the private IP, the VNIC and the
#: instance it is assigned to in the state backend's compartment, and reads
#: nothing an instance carries (credentials.md §3). Its data keys are those
#: of `OCI_METRICS`, for the reason given there.
OCI_ADDRESS_READER = SealedValue(
    name='oci-address-reader',
    namespace=MONITORING_NAMESPACE,
    keys=('fingerprint', 'key_content', 'user'),
    stack=STACK_NAMES.k8s_base,
    sealed_by=SealingCommand('oci-address-reader', 'mint'),
)

#: The client bundle the state table's daily upkeep reaches the state backend
#: with: a client certificate for the role `upkeep`, its key, the CA's
#: certificate and the connection string (credentials.md §3). Its data keys
#: are the file names of a client bundle directory
#: (`kluster.lib.bundle`), so the pod mounts the Secret as one. `conventions`
#: sits below that module and cannot import it, so the names are spelled
#: here; the seal keys the bundle's parts by that module's names, and refuses
#: a part this row does not carry (`credentials derived state-backend-upkeep
#: seal`).
STATE_UPKEEP_BUNDLE = SealedValue(
    name='state-backend-upkeep',
    namespace=STATE_UPKEEP_NAMESPACE,
    keys=('backend-url', 'ca.crt', 'client.crt', 'client.key'),
    stack=STACK_NAMES.k8s_base,
    sealed_by=SealingCommand('state-backend-upkeep', 'seal'),
)

#: The state backend's dump-freshness key: B2's `listFiles` on the dump prefix
#: of the appliance's bucket and nothing more, names and stamps but never a
#: byte (credentials.md §3). `credentials derived b2-freshness-dumps mint`
#: mints it from the B2 seed and seals it here for the dump-age check in the
#: monitoring namespace. Strict, because one Secret reads it under one name.
#: Its data keys are a mover's fields (`WRITER_KEY_FIELDS`), the key's id and
#: the key, and the dump-age check (`components.monitoring.state_backend`)
#: takes the two into its container's environment by `secretKeyRef`.
B2_FRESHNESS_DUMPS = SealedValue(
    name='b2-freshness-dumps',
    namespace=MONITORING_NAMESPACE,
    keys=tuple(sorted(WRITER_KEY_FIELDS)),
    stack=STACK_NAMES.k8s_base,
    sealed_by=SealingCommand('b2-freshness-dumps', 'mint'),
)

#: The backup bucket's `etcd` writer key, which the hourly etcd snapshot
#: uploads with (`components.backup.etcd`): `physical` mints it with the bucket,
#: as the scope `ETCD_SCOPE` (`components.backup.etcd_scope`), and `credentials
#: derived b2-writer seal` seals it out of that stack's state. Strict, unlike a
#: backed namespace's writer keys: one Secret reads it, under one name, and the
#: namespace-wide scope is for a key that every Secret of its namespace carries
#: under its own. Its data keys are the fields the snapshot reads the key's two
#: halves from, which are a mover's (`WRITER_KEY_FIELDS`).
ETCD_WRITER_KEY = SealedValue(
    name=f'writer-{ETCD_SCOPE}',
    namespace=ETCD_BACKUP_NAMESPACE,
    keys=tuple(sorted(WRITER_KEY_FIELDS)),
    stack=STACK_NAMES.k8s_base,
    sealed_by=SealingCommand('b2-writer', 'seal'),
)

#: The backup bucket's `etcd-reader` key, which the etcd restore-verify lists
#: and downloads the newest snapshot with: `physical` mints it with the bucket,
#: as the scope `ETCD_READER_SCOPE` (`components.backup.etcd_reader_scope`),
#: `listFiles` and `readFiles` on the snapshots' prefix and nothing else, and
#: `credentials derived b2-reader seal` seals it out of that stack's state.
#: A key of its own rather than the uploader's, so that nothing the verify
#: runs can write a snapshot a recovery would take for the newest. Strict, as
#: `ETCD_WRITER_KEY` is: one Secret reads it, under one name. Its data keys are
#: the fields the bucket scripts authorize a key from, which are a mover's
#: (`WRITER_KEY_FIELDS`).
ETCD_READER_KEY = SealedValue(
    name=f'reader-{ETCD_SCOPE}',
    namespace=ETCD_BACKUP_NAMESPACE,
    keys=tuple(sorted(WRITER_KEY_FIELDS)),
    stack=STACK_NAMES.k8s_base,
    sealed_by=SealingCommand('b2-reader', 'seal'),
)

#: The etcd restore-verify's age identity, private half: what the daily
#: verify decrypts the newest etcd snapshot with before it restores it into a
#: scratch member. Its own identity rather than the state-backend drill's,
#: whose contract is the newest state dump alone, and which would open every
#: dump besides (credentials.md §1 rule 4). Drawn by `credentials derived
#: etcd-drill-age-identity generate` and escrowed nowhere, since every
#: snapshot it opens also opens with an escrowed backup generation; the same
#: run writes its public half to `conventions.backup.ETCD_DRILL_RECIPIENT`.
#: Strict, in the etcd backup's namespace, because one Secret reads it under
#: one name. Its one data key holds the identity as an identity file holds it,
#: a line `age -i` reads.
ETCD_DRILL_IDENTITY = SealedValue(
    name='etcd-drill',
    namespace=ETCD_BACKUP_NAMESPACE,
    keys=('age-identity',),
    stack=STACK_NAMES.k8s_base,
    sealed_by=SealingCommand('etcd-drill-age-identity', 'generate'),
)

#: The mail relay's DKIM private key, which exim signs every mail zone's `k8s`
#: selector with and reads as `tls.key`, the key the legacy cluster's
#: cert-manager Secret holds it under. It is carried from the legacy cluster
#: rather than minted, so the public half `dns.DKIM_K8S` publishes stays its
#: own (declarative/workloads.md §5). The namespace is the legacy relay's,
#: which the ported relay keeps: its other SealedSecrets are sealed
#: namespace-wide to it.
DKIM_EXIM = SealedValue(
    name='dkim-exim',
    namespace='mail-system',
    keys=('tls.key',),
    stack=STACK_NAMES.apps,
    sealed_by=SealingCommand('dkim-exim', 'record'),
)

#: Authelia's storage encryption key, which encrypts the second factors and
#: the OIDC data in its database. A value of its own rather than a data key of
#: the ported `authelia` Secret, because it is the one value of that Secret
#: whose loss loses data: it is escrowed, and sealed here from the escrow by
#: `credentials derived authelia-storage-key` (credentials.md §2.2). The data
#: key is the one the ported Secret carried it under, so the server reads it as
#: before; the namespace is the legacy server's, which the ported server keeps.
AUTHELIA_STORAGE_KEY = SealedValue(
    name='authelia-storage-key',
    namespace='serving-system',
    keys=('STORAGE_ENCRYPTION_KEY',),
    stack=STACK_NAMES.apps,
    sealed_by=SealingCommand('authelia-storage-key', 'seal'),
)


def connector_digest_key(connector: Connector) -> str:
    """The data key of `CONNECTOR_SECRETS` that holds the digest of `connector`'s secret."""
    return f'{connector.name}-digest'


def connector_redirect_key(connector: Connector) -> str:
    """The data key of `CONNECTOR_SECRETS` that holds `connector`'s redirect address; refused for one the census spells out."""
    if connector.redirects is not Redirects.SEALED:
        raise ValueError(f"the connector {connector.name!r}'s redirect addresses are in the census, and none is sealed")
    return f'{connector.name}-redirect'


#: What the portal holds of each agent surface's connector
#: (`conventions.sso.CONNECTORS`): the digest of its client secret, and its
#: redirect address where the census says that is sealed. The secret itself is
#: in no value here: its one holder is the surface, and `credentials derived
#: connector-secrets generate` shows it once and seals the digest
#: (credentials.md §1 rule 8). The data keys follow the census, and each is
#: sealed on its own, as its connector is added. Strict, in the portal's
#: namespace, because one Secret reads it under one name.
CONNECTOR_SECRETS = SealedValue(
    name='connector-secrets',
    namespace='serving-system',
    keys=(
        *(connector_digest_key(connector) for connector in CONNECTORS),
        *(connector_redirect_key(connector) for connector in CONNECTORS if connector.redirects is Redirects.SEALED),
    ),
    stack=STACK_NAMES.apps,
    sealed_by=SealingCommand('connector-secrets', 'generate'),
)


#: qBittorrent's API key, which seedwatch sends as `Authorization: Bearer`
#: and the server's interface holds as `WebUI\APIKey`: the one thing that admits a request to the
#: server's API without a sign-in. Drawn here, in the form below,
#: and sealed by `credentials derived qbittorrent-api-key generate`, so no
#: person types or holds it. Strict, in the server's namespace, because one
#: Secret reads it under one name, and both pods read it from that Secret: the
#: server's init container, which writes it into the profile, and seedwatch.
QBITTORRENT_API_KEY = SealedValue(
    name='qbittorrent-api-key',
    namespace='qbittorrent',
    keys=('api-key',),
    stack=STACK_NAMES.apps,
    sealed_by=SealingCommand('qbittorrent-api-key', 'generate'),
)

#: What a qBittorrent API key starts with, and how many characters follow:
#: the server takes a key of exactly that prefix and length, and drops any
#: other without a word, so that every request bearing it is refused
#: (`Utils::APIKey::isValid`, `src/base/utils/apikey.cpp` at the pinned
#: release).
QBITTORRENT_API_KEY_PREFIX = 'qbt_'
QBITTORRENT_API_KEY_LENGTH = 28

#: The characters a key is drawn from after its prefix: the alphabet the
#: server's own generator draws from (`Utils::Password::generate`), none of
#: which its settings store quotes.
QBITTORRENT_API_KEY_ALPHABET = '23456789ABCDEFGHIJKLMNPQRSTUVWXYZabcdefghjkmnpqrstuvwxyz'

#: A key as it is drawn, which the draw produces and the server's settings
#: merge refuses anything but.
QBITTORRENT_API_KEY_FORM = re.compile(
    f'{re.escape(QBITTORRENT_API_KEY_PREFIX)}[{QBITTORRENT_API_KEY_ALPHABET}]{{{QBITTORRENT_API_KEY_LENGTH}}}'
)

#: The token the controller of GitHub's runner scale sets registers the
#: neighboring project's runners with: a personal access token of the operator's
#: account, under the data key the controller reads one by
#: (`apis/actions.github.com/v1alpha1/appconfig`, 0.15.1). `credentials derived
#: runner-registration record` takes and seals it, and it is escrowed nowhere: a
#: lost one is another token made on the account's page (credentials.md §3).
#: Strict, in the runners' namespace, because the set names one Secret there.
RUNNER_REGISTRATION = SealedValue(
    name='runner-registration',
    namespace=RUNNERS_NAMESPACE,
    keys=('github_token',),
    stack=STACK_NAMES.apps,
    sealed_by=SealingCommand('runner-registration', 'record'),
)


#: The archive bucket's writer key: the IAM access key the copy of immich's
#: library is written with, and read back with for a restore, which can delete
#: an object and no version of one (credentials.md §3). `credentials derived
#: aws-archive-writer mint` mints it from the AWS seed and seals it here.
#: Sealed namespace-wide, as a backed namespace's writer keys are: the Secret
#: that carries it is a repository Secret, under its claim's name. Its data
#: keys are the fields a mover reads the key's two halves from
#: (`WRITER_KEY_FIELDS`).
ARCHIVE_WRITER_KEY = SealedValue(
    name='writer-archive',
    namespace='immich',
    keys=tuple(sorted(WRITER_KEY_FIELDS)),
    stack=STACK_NAMES.apps,
    sealed_by=SealingCommand('aws-archive-writer', 'mint'),
    scope=SealingScope.NAMESPACE_WIDE,
    unread="immich's component declares neither the archive bucket nor the claim whose copy the key writes",
)


#: The stack that declares what reads a backed namespace's writer keys, for
#: each namespace where that is not `apps`: a namespace the platform holds,
#: whose consumers `k8s-base` declares beside the rest of that namespace -- the
#: monitoring stack's backups, beside alertmanager's webhook
#: (`ALERT_WEBHOOK`). Every other backed namespace holds an application, which
#: `apps` declares. A key sealed for a stack other than its consumer's would be
#: ciphertext in a configuration nothing reads it from.
WRITER_KEY_STACKS: Mapping[str, str] = MappingProxyType({MONITORING_NAMESPACE: STACK_NAMES.k8s_base})


@dataclass(frozen=True)
class WriterKey(SealedValue):
    """One namespace's writer key of one backup family (`writer_key`): its row, and where on the family's bucket it writes.

    A store that is backed up under the key asks the row for its bucket and
    its path, so the key it is handed and the place it writes to are of one
    namespace and one family.
    """

    family: BackupFamily = field(kw_only=True)

    @property
    def bucket(self) -> str:
        """The bucket the key writes to, the family's."""
        return self.family.bucket

    def repo_path(self, name: str = '') -> str:
        """Where in the bucket the store `name` is, under the one prefix the key writes; with no name, that prefix (`backup.repo_path`)."""
        return repo_path(self.family, self.namespace, name)


def writer_key(namespace: str, family: BackupFamily) -> WriterKey:
    """One namespace's writer key of one family, on the family's bucket, sealed for the stack its consumers are in.

    `physical` mints the key (`conventions.backup.BACKED_NAMESPACES`) and
    `credentials derived b2-writer seal` seals it out of that stack's state,
    into the configuration of the stack that declares what reads it
    (`WRITER_KEY_STACKS`, and `apps` for every namespace it does not name).
    Sealed namespace-wide, so the one ciphertext opens under whatever name a
    consumer in its namespace gives it: each repository Secret a backed claim
    declares carries it under the claim's own name, beside that repository's
    password (declarative/workloads.md §3). Its data keys are the fields a
    mover reads the key's two halves from (`WRITER_KEY_FIELDS`), which
    `vmbackup` and `vmrestore` read as restic does. The name is the key's
    scope on the bucket after `writer-`, which is what keeps it apart from
    every value ported from the legacy cluster under that application's own
    name.
    """
    return WriterKey(
        name=f'writer-{writer_scope(namespace, family)}',
        namespace=namespace,
        keys=tuple(sorted(WRITER_KEY_FIELDS)),
        stack=WRITER_KEY_STACKS.get(namespace, STACK_NAMES.apps),
        sealed_by=SealingCommand('b2-writer', 'seal'),
        scope=SealingScope.NAMESPACE_WIDE,
        family=family,
    )


#: Every writer key the backed namespaces hold, one per namespace and family,
#: each sealed namespace-wide (`writer_key`).
NAMESPACE_WRITER_KEYS: tuple[SealedValue, ...] = tuple(
    writer_key(namespace, family) for namespace, families in BACKED_NAMESPACES.items() for family in sorted(families)
)

#: Every writer key `credentials derived b2-writer seal` seals out of
#: `physical`'s state, by the scope `physical` exports it under: the etcd
#: snapshots' (`ETCD_WRITER_KEY`), sealed strict, then the backed namespaces'
#: (`NAMESPACE_WRITER_KEYS`), in the census's order.
WRITER_KEYS_BY_SCOPE: Mapping[str, SealedValue] = MappingProxyType(
    {
        ETCD_SCOPE: ETCD_WRITER_KEY,
        **{
            writer_scope(namespace, family): writer_key(namespace, family)
            for namespace, families in BACKED_NAMESPACES.items()
            for family in sorted(families)
        },
    }
)

#: Every read-only key on the backup bucket that `credentials derived b2-reader
#: seal` seals out of `physical`'s state, by the scope `physical` exports it
#: under: the etcd snapshots' (`ETCD_READER_KEY`).
READER_KEYS_BY_SCOPE: Mapping[str, SealedValue] = MappingProxyType({ETCD_READER_SCOPE: ETCD_READER_KEY})

#: Every sealed value, by name.
VALUES: Mapping[str, SealedValue] = MappingProxyType(
    {
        value.name: value
        for value in (
            DNS01_TOKEN,
            BGP_PASSWORD,
            ALERT_WEBHOOK,
            GITHUB_ALERTS_KEY,
            GITHUB_TRIGGER_KEY,
            GRAFANA_CLIENT,
            OCI_METRICS,
            OCI_ADDRESS_READER,
            STATE_UPKEEP_BUNDLE,
            B2_FRESHNESS_DUMPS,
            ETCD_WRITER_KEY,
            ETCD_READER_KEY,
            ETCD_DRILL_IDENTITY,
            DKIM_EXIM,
            AUTHELIA_STORAGE_KEY,
            CONNECTOR_SECRETS,
            QBITTORRENT_API_KEY,
            RUNNER_REGISTRATION,
            ARCHIVE_WRITER_KEY,
            *NAMESPACE_WRITER_KEYS,
        )
    }
)
