"""Where each seed lives in the kit, and the rule that puts it there.

This is §2's table in machine-readable form. It exists because `bootstrap`
has to *write* every row into a database it just created (§4): a naming rule
spread across each credential's own module cannot be enumerated, and what
cannot be enumerated cannot be built from nothing or checked against the
register.

The rule, in full:

-   **Path** is `seeds/<name>`, one group deep. The kit holds nothing but §2,
    so a deeper hierarchy would only encode distinctions the register does not
    make.
-   **UserName** is the credential's public identifier -- the half that
    appears in logs and consoles and is not a secret: a B2 key id, an AWS
    access key id, an OCI user's OCID, a Cloudflare token's id, the recovery
    key's age recipient.
    A credential with no such half records what it is instead, so the field
    is never empty and never a secret.
-   **Password** is the secret itself where the secret is a string, and
    nothing else is. A row whose secret is a file leaves it empty.
-   **Attachments** carry key material that is a file rather than a string:
    the OCI API key, written by the minter that issues it. A row whose
    secret is one names it (`Seed.attachment`).
-   **Protected custom attributes** carry what is left over when a credential
    is more than an identifier and a secret: the OCI row's tenancy OCID, which
    cannot go in UserName because the user OCID is there, and the identity
    domain its keys are retired through, which is a property of the tenancy
    rather than of the key. Protected rather than plain because both are
    account identifiers, and the entry has no reason to hand one out in a
    listing.

**What belongs in this table** is what the rest of the register grows out of:
a credential that mints others narrower than itself, or the recovery key that
opens what §2.2 escrows. A ZeroTier Central token mints only tokens as
broad as itself, so it is no seed (credentials.md §2). A credential something
*authenticates with* is a §3 row even when a console is the only thing that
can make one -- it is created there and delivered by
`credentials derived <row> record`, into the stack config that reads it
(`devices.py`) or into the escrow where nothing reads it yet (`escrow.py`).
Putting such a row here as well would give one credential two homes and hand
the kit a rotation it cannot perform: the kit's own rotation would then owe every consumer a redelivery.

**Each row declares its kind**, and the kind carries the membership rule,
so a new member says which part of it the member answers to in the line
that declares it:

-   `minted` -- one its platform's API makes, from the account root on
    `create` and, where it can, from itself on `rotate`. It has no console
    steps.
-   `console` -- one no API can make. It carries the console steps that
    make it, and cannot mint its own successor: those steps are its
    rotation as well.
-   `recovery` -- the key that opens what §2.2 escrows, the one kind that
    mints nothing.

A row whose fields contradict its kind -- console steps on a seed that is
not console-made, none on one that is, or a successor minted by a seed that
is not minted -- is refused where it is declared (`Seed.__post_init__`).

Adding a seed means adding a row here and a row in §2, in the same change.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

GROUP = 'seeds'

#: The OCI row's parts that are not fields. Named here, with the row, and used
#: by the minter that writes them.
OCI_KEY_ATTACHMENT = 'api-key.pem'
OCI_TENANCY_ATTRIBUTE = 'Tenancy OCID'
#: Where the identity-domains API for this tenancy answers. Retiring an API
#: key goes through it (`oci_iam.py`), and its endpoint is a property of the
#: tenancy rather than of the region, so it cannot be recovered from a
#: constant the way the region is.
OCI_DOMAIN_ATTRIBUTE = 'Identity domain URL'


@dataclass(frozen=True)
class Repair:
    """An action one seed needs beyond `create` and `rotate`.

    A row that grew an attribute after kits were already in the field needs an
    explicit way to fill it in on an old one -- explicit because the repair
    borrows an account root, and routine rotation must not quietly start
    needing one.

    Both texts live here rather than in the tree that shows them: the
    subcommand is generated from this table, so the sentence that explains it
    has to be a property of the row. `summary` is the one line the sibling
    listing has room for; `detail` is what the verb's own `--help` shows, and
    it stands on its own.
    """

    #: The `credentials seed <member> <verb>` name.
    verb: str
    summary: str
    detail: str


#: Which part of the membership rule a seed answers to (the module's docstring).
type Kind = Literal['minted', 'console', 'recovery']


@dataclass(frozen=True)
class Seed:
    """One row of the seed layer, in the shape every command reads."""

    #: The `credentials seed <member>` name.
    member: str
    #: Title within the group; the entry path is `seeds/<title>`.
    title: str
    #: What the entry's UserName holds.
    identifier: str
    #: Minted by its platform, made in a console, or the recovery key.
    kind: Kind
    #: What this seed mints, in the register's words.
    mints: str
    #: Whether it can mint its own successor; only a minted seed can. Stated
    #: by every row rather than defaulted, because it decides whether the row
    #: has a `rotate`.
    mints_own_successor: bool

    #: What a human has to do in a console, for a console-made seed and no
    #: other. Stated here rather than in a runbook so that `bootstrap` can
    #: read it out at the moment it stops.
    console: str = ''

    #: The attachment that holds the secret, where the secret is a file; the
    #: Password is then empty. Empty where the Password holds it.
    attachment: str = ''

    #: Protected custom attributes the row carries beyond UserName and
    #: Password. Enumerated so a kit can be checked against the register
    #: rather than against someone's memory of it.
    attributes: tuple[str, ...] = ()

    #: An action this row needs beyond `create` and `rotate`, or None.
    repair: Repair | None = None

    def __post_init__(self) -> None:
        if (self.kind == 'console') != bool(self.console):
            raise ValueError(
                f'seed {self.member}: console steps are what a console-made seed carries, and no other kind'
            )
        if self.mints_own_successor and self.kind != 'minted':
            raise ValueError(f'seed {self.member}: only a seed its platform mints can mint its own successor')

    @property
    def entry(self) -> str:
        return f'{GROUP}/{self.title}'


#: The member names `SEEDS` is keyed by that other modules ask for. The
#: recovery row is the one every command has to treat apart -- it is the key
#: the escrow opens with rather than a provider credential -- so its name is
#: written once here instead of as a literal at each of those places.
RECOVERY = 'recovery'
OCI = 'oci'
CLOUDFLARE = 'cloudflare'
B2 = 'b2'
AWS = 'aws'

SEEDS: dict[str, Seed] = {
    seed.member: seed
    for seed in (
        Seed(
            member=RECOVERY,
            title='Recovery key',
            identifier='the age recipient (its public half)',
            kind='recovery',
            mints='nothing; it is what opens the escrowed secrets generated here',
            mints_own_successor=False,
        ),
        Seed(
            member=OCI,
            title='OCI seed API key',
            identifier='the user OCID',
            kind='minted',
            mints='the per-stack OCI users and their API keys',
            mints_own_successor=True,
            attachment=OCI_KEY_ATTACHMENT,
            attributes=(OCI_TENANCY_ATTRIBUTE, OCI_DOMAIN_ATTRIBUTE),
            repair=Repair(
                verb='domain',
                summary='record the tenancy identity domain on a row that predates it',
                detail=(
                    "Read the tenancy's identity domain from OCI and record it on the seed row. Retiring "
                    'an API key goes through that domain, and rows written before the attribute existed '
                    'hold no such URL: a rotation on one of them mints a successor and then cannot retire '
                    'what it supersedes, because the older endpoint refuses the call. Reading the '
                    "tenancy's domains is the account root's privilege, so this is the one seed command "
                    'that borrows a root -- once, on a kit that needs the repair.'
                ),
            ),
        ),
        Seed(
            member=CLOUDFLARE,
            title='Cloudflare seed token',
            identifier='the token id',
            kind='console',
            mints='every zone-scoped Cloudflare token',
            mints_own_successor=False,
            console=(
                'dash.cloudflare.com → My Profile → API Tokens → Create Token\n'
                '  → "Create Additional Tokens" template, named "kluster-seed".\n'
                '  Two permission rows, both of them: User → API Tokens → Edit,\n'
                '  which the template fills in, and Zone → Zone → Read, added by\n'
                '  hand, with Zone Resources left at all zones. The second is not\n'
                '  optional: a zone-scoped token names its zones by id, and the\n'
                '  ids are looked up through this seed, so a seed that cannot list\n'
                '  zones mints nothing.\n'
                '  Cloudflare refuses to let a token mint a token carrying token\n'
                '  permissions, so this one cannot be minted and cannot mint its\n'
                '  successor -- rotation is this same visit again, and the\n'
                '  superseded token is deleted on the same page.\n'
                '  Editing a token on that page extends the value already in\n'
                '  hand, so a seed with a row missing is fixed in place: add the\n'
                '  row to it there and paste the same value again. A new token\n'
                '  with both rows, recorded here with the old one deleted, is\n'
                '  the other way. An account-root token held elsewhere is the\n'
                '  seed once it carries both.'
            ),
        ),
        Seed(
            member=B2,
            title='B2 seed key',
            identifier='the application key id',
            kind='minted',
            mints='the management keys and every prefix-scoped writer key',
            mints_own_successor=True,
        ),
        Seed(
            member=AWS,
            title='AWS seed access key',
            identifier='the access key id',
            kind='minted',
            mints='the management key and the writer key of the archive bucket',
            mints_own_successor=True,
        ),
    )
}
