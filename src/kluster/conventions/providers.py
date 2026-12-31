"""The accounts this program declares into, as facts rather than credentials.

What identifies an account — its region, the compartments it is carved into,
the mail domain its users are addressed in — is a decision this repository
makes and shares between the stacks and the credentials scripts. What
authenticates to it is stack configuration, read where the provider is built.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from kluster.conventions.identity import CLUSTER_NAME, DRILL, PHYSICAL, STATE_BACKEND


class CompartmentMissing(LookupError):
    """A consumer's compartment is named here but does not exist in the tenancy yet."""


@dataclass(frozen=True)
class Compartment:
    """The OCI compartment one consumer administers, under both of its names.

    A compartment is what a §3 OCI key administers (docs/credentials.md
    §3): each consumer administers its own and is a stranger outside it,
    except for the tenancy-level families a consumer's register row names
    (`physical`'s guardrails). That makes the boundary a decision of this program
    rather than a fact of the tenancy, so it is named here — and named twice,
    because the two halves are established at different moments.

    The **name** is a convention: it is chosen here, it is what the mint
    creates or adopts, and it is the only form OCI's quota statements accept
    (`components/cloud/guardrails.py`). The **OCID** is the site fact that follows
    from creating it — an identifier this file may carry in the clear, for the
    reason the Cloudflare account identifier below may: it names a container
    inside the tenancy rather than a way into it, and everything it admits is
    still behind a key.

    A compartment that has not been created yet therefore has a name and no
    OCID. That is a state rather than a gap: the row's mint creates it, prints
    the OCID, and the edit that records it here is one line to commit. Until
    then `require` refuses by naming that command, which is what keeps a stack
    from failing on a lookup instead.
    """

    #: The consumer whose key is confined to the compartment: the stack,
    #: command or workflow it belongs to, and the name its `credentials
    #: derived` row and IAM principal carry. Once the key is minted, the
    #: tenancy holds that principal's user, group and policy under the name
    #: `oci_iam.Identity.name_for` derives from this, so changing it is a
    #: migration rather than an edit: the three recreated under the new name,
    #: and the ones under the old name deleted.
    consumer: str
    #: What the compartment is called in the tenancy. Once the compartment
    #: exists the tenancy holds this name — the mint finds the compartment by
    #: it, and the quota statements name it — so changing it is a migration
    #: rather than an edit: the compartment renamed in the tenancy in the same
    #: sitting, or the mint refuses the recorded OCID as gone.
    name: str
    #: What OCI calls it, once it exists.
    ocid: str | None = None
    #: The row that mints the key, where it is not `oci-<consumer>`. A stack's
    #: OCI key is a row of its own; the drill's is one half of a composite row
    #: that mints its B2 key beside it, so that row is named here rather than
    #: derived -- a refusal naming `oci-drill mint` would send an operator to a
    #: command that does not exist.
    minted_by: str | None = None

    @property
    def mint(self) -> str:
        """The command that creates the compartment and mints the key confined to it."""
        return self.minted_by or f'credentials derived oci-{self.consumer} mint'

    def require(self) -> str:
        """The OCID, or a refusal naming the command that produces one."""
        if self.ocid is None:
            raise CompartmentMissing(
                f'the {self.name} compartment does not exist yet, so nothing can be declared in it: '
                f'`{self.mint}` creates it and prints the OCID to record as the `{self.consumer}` entry '
                'of `conventions.OCI_TENANCY.compartments`'
            )
        return self.ocid


@dataclass(frozen=True)
class OciTenancy:
    """The cloud account, as everything that declares into it has to know it.

    The account's own identifiers are facts this file carries; the key that
    signs for it is stack configuration, read at the line that builds the
    provider (rfc-002 §8.1, §10.3). The tenancy OCID is on the first side of
    that split: it names the account rather than authenticating to it, so it
    has one home here and `credentials derived oci-physical mint` proves the
    key it issues belongs to that account instead of copying the OCID beside
    it.
    """

    #: Home region — permanent per tenancy, and where the whole free envelope
    #: (A1 OCPU-hours, the 200 GB boot+block allowance) is redeemable.
    region: str
    #: What OCI calls the account itself. Also its root compartment, which is
    #: why the two tenancy-level guardrail resources — the quota policy and the
    #: budget — are declared against it rather than against a compartment.
    tenancy_ocid: str
    #: The mail domain every OCI user this program creates is addressed in. An
    #: identity-domains tenancy converts every legacy-IAM user into a domain
    #: user, and the conversion refuses a user without a primary address; the
    #: address must also be unique within the domain, so each user is named
    #: after itself there rather than sharing one mailbox.
    user_email_domain: str
    #: One compartment per consumer, which is what makes the §3 OCI rows
    #: independent of each other.
    compartments: Mapping[str, Compartment]


@dataclass(frozen=True)
class CloudflareAccount:
    """The account the installation's zones live in.

    One field, and it is the identifier every zone is declared against. It is a
    fact rather than a credential, on the same side of that split as the
    tenancy OCID above: it names the account rather than opening it, so it
    lives here in the clear and the `dns` stack reads it beside the token that
    builds the provider. `credentials derived cloudflare-zones mint` resolves
    the same identifier from the seed on its way to a token and holds the two
    equal, instead of writing a second copy into stack configuration.
    """

    account_id: str


@dataclass(frozen=True)
class B2Account:
    """The backup account, under the facts everything here needs of it.

    The **region** is an account property rather than a setting: it does not
    change while the account exists, and no B2 API returns it in the form its
    S3-compatible endpoint is spelled with (`s3_endpoint`). It is read off the
    bucket's own page in the console (`us-west-004` and the like).

    The **account id** is what every application key is created under, and it
    is a fact rather than a credential, on the same side of that split as the
    tenancy OCID and the Cloudflare account above: it names the account rather
    than opening it, so it lives here in the clear and every B2 mint holds the
    seed it was handed against it before it creates a key
    (`scripts/credentials/b2.py`).

    An installation that has not recorded it yet has a region and no account
    id. That is the state an unrecorded compartment above is in, and it is
    resolved the same way: `b2_authorize_account` answers with the identifier,
    so a mint that runs without one refuses, prints what the seed authorized as,
    and the edit that records it here is one line to commit. Refusing is what
    the absence has to mean — a mint that skipped the check instead would
    create keys in whatever account the kit happens to hold a seed for.
    """

    region: str
    #: `None` until the identifier is recorded, which is a state rather than a
    #: gap: see the class docstring.
    account_id: str | None = None

    @property
    def s3_endpoint(self) -> str:
        """B2's S3-compatible endpoint for the account, the one every S3 client here reaches it by."""
        return f'https://s3.{self.region}.backblazeb2.com'


@dataclass(frozen=True)
class AwsAccount:
    """The account the archive bucket belongs to, by the identifier every key of it is minted under.

    A fact rather than a credential, on the same side of that split as the
    Cloudflare account above: every AWS mint holds the credential it was handed
    against it before it creates anything (`scripts/credentials/aws.py`).
    """

    account_id: str


#: The appliance's compartment is the tenancy's original one: it was made by
#: hand before this program existed, so it carries the installation's own name
#: rather than a per-consumer one, and the mint adopts it exactly as it adopts
#: a user or a group that is already there.
OCI_TENANCY = OciTenancy(
    region='us-phoenix-1',
    tenancy_ocid='ocid1.tenancy.oc1..aaaaaaaaoomhmb7xh4l2xwe3wsnik24hflgpfwxl44m7vsg6repjhufueufq',
    user_email_domain='unlimited-code.works',
    compartments={
        compartment.consumer: compartment
        for compartment in (
            Compartment(
                consumer=STATE_BACKEND,
                name=CLUSTER_NAME,
                ocid='ocid1.compartment.oc1..aaaaaaaaapllt64sf7e4gwnbka7l6d2hrblj6wvca7avtu6mrt6jaouallaq',
            ),
            Compartment(
                consumer=PHYSICAL,
                name=f'{CLUSTER_NAME}-{PHYSICAL}',
                ocid='ocid1.compartment.oc1..aaaaaaaajoaiz6cho6dnufutp6nrqyzhp6dswoi4hssa4o4sks276areztna',
            ),
            # The rebuild drill's scratch box, its network and its image import
            # (physical/state-backend.md §7.3) live here and nothing else does:
            # the compartment boundary is the whole of what the drill's key may
            # touch, and what the compartment holds is the bound. No
            # `Guardrails` -- `physical` declares those per compartment
            # (`components/cloud/guardrails.py`) and declares none here, so
            # until it does the bound on spend is this boundary and the
            # account's own limits.
            Compartment(
                consumer=DRILL,
                name=f'{CLUSTER_NAME}-{DRILL}',
                ocid='ocid1.compartment.oc1..aaaaaaaazvdytl2bnen4rld5q4ijni2hlvfpdr6faj6sqsgqfvvj2tnikj5q',
                minted_by=f'credentials derived {DRILL}-credentials mint',
            ),
        )
    },
)

#: The metric namespace OCI publishes the block and boot volumes' series in
#: (its Block Volume metrics reference).
OCI_BLOCKSTORE_METRICS = 'oci_blockstore'

#: The metric namespace OCI publishes a VNIC's series in (its Networking
#: metrics reference, "VNIC Metrics").
OCI_VCN_METRICS = 'oci_vcn'

#: The metric namespaces the pull of OCI's series reads, and no other: the
#: reader's policy is conditioned on exactly these, a request names one of
#: them, and a series is named under its namespace, which is the prefix the
#: history store keeps it by.
OCI_PULLED_METRICS = (OCI_BLOCKSTORE_METRICS, OCI_VCN_METRICS)

#: The seed user's primary email.
OCI_SEED_USER_EMAIL = f'pulumi@{OCI_TENANCY.user_email_domain}'

#: The Cloudflare account, which is one identifier: the zones are declared
#: against it, and the zones token is minted inside it.
CLOUDFLARE_ACCOUNT = CloudflareAccount(account_id='c452df7ed633d2335c980bd7cc46a550')

B2_ACCOUNT = B2Account(region='us-west-002', account_id='30cafebbaf84')

AWS_ACCOUNT = AwsAccount(account_id='439906525900')

#: Where the `apps` stack's configuration holds the two halves of the archive
#: bucket's management key, which `credentials derived aws-archive-management
#: mint` writes there and that stack's program builds its AWS provider from.
#: Bare, and so in this project's namespace, for the reason
#: `CLOUDFLARE_API_TOKEN` is.
AWS_ACCESS_KEY_ID = 'awsAccessKeyId'
AWS_SECRET_ACCESS_KEY = 'awsSecretAccessKey'
