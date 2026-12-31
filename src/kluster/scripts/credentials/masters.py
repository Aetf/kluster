"""The account roots: what they are made of, and where a script finds them.

`docs/credentials.md` §2 puts the account roots deliberately outside the seed
kit — they are a precondition of the system rather than a credential it
manages, and they have no designed rotate-on-compromise path. Those in
`ROOTS` are nonetheless *used* from the workstation: minting the OCI seed and
the AWS seed needs a credential with more reach than either seed has, and
re-seeding B2 after a total loss needs the account master key. Cloudflare, GitHub and ZeroTier are not
among them. A root is here only when a *script* has to authenticate as the
account itself; where the account's console makes a credential the system can
hold instead, that credential is a §3 row delivered to the stack that reads it
(`devices.py`), and the console login behind it stays in the personal estate
where nothing reaches for it.

Handing those over is what this module is. **One acquisition chain serves every
root**, in this order, first hit wins:

1.  the **desktop secret store**, where `credentials root <root> remember`
    puts it;
2.  the root's **token file**, a workstation slot (`workstation.py`) — the
    layer a machine with no desktop secret store falls back to, which is what
    makes `remember` mean something on a headless box;
3.  the root's **environment variable**, which is how CI and a one-off shell
    hand a value in without writing it anywhere;
4.  a **console prompt**, which names the credential and how it is created.

Three properties decide the shape:

-   **The personal estate is never opened.** Each root's fields live in the
    desktop secret store under their own keys, put there once by `credentials root
    <member> remember`, and a run reads exactly the fields it needs — so no
    command here asks for the master password of a personal database holding
    everything the operator owns.
-   **A machine without a secret store still works.** Headless and CI runs
    fall through the file and the variable to a prompt, which names the
    credential and where it is created — a headless run is exactly the case
    where the operator cannot go and look it up.
-   **Per field, not per root.** Every layer is consulted for each field on
    its own, so a half-remembered root asks for the half that is missing and
    nothing else. A field a root may lack (`Field.optional`) goes with the
    others instead: from the one layer that holds them, or asked for where one
    of them is (`_held`).

The chain itself is `kluster.lib.acquisition`, which the operator passphrase
is found through as well (`kluster.lib.stack_environment`), and its store
layer is the same door as `credentials kit password remember`, so there is one
secret-store mechanism rather than two. What is here is the roots' half: which
fields each root has, and the file and variable each field is found in.

The register below is machine-readable for the same reason `entries.py` is: a
root with no fields recorded here is a root the scripts cannot ask for, and a
field with no file and variable names is a layer of the chain that does not
exist for it.
"""

from __future__ import annotations

import dataclasses
import getpass
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Literal

from kluster.lib import Refused, acquisition
from kluster.lib.command_line import read_named_file
from kluster.lib.secret import Secret

from . import kdbx, workstation
from .kdbx import KdbxError

log = logging.getLogger(__name__)

#: Reading a non-secret answer from the operator. Injected so tests need no
#: terminal; secrets go through `getpass` instead and never echo.
Prompt = Callable[[str], str]

#: Secret-store keys are namespaced so an account root can never collide with
#: a remembered database password, whose key is a file name and so never holds
#: the `/` every root's key does.
#:
#: Every name a root is kept under is held outside this program once a root
#: has been remembered: the secret-store key `<prefix>/<member>/<field>`
#: (`_account`), each `Field`'s `file` and its `env`. Changing any of them —
#: this prefix, a member, a field's name, file or variable — is therefore a
#: migration for every machine and job already holding a root under the old
#: one, not an edit: a root kept under the old name is no longer found, and
#: the run asks for it as though it had never been remembered.
ACCOUNT_PREFIX = 'account-root'

#: The chain's layers, as they are reported by `stored` and printed by
#: `credentials root ls`: the chain's own names (`acquisition`).
STORE = acquisition.STORE
FILE = acquisition.FILE
ENVIRONMENT = acquisition.ENVIRONMENT


class CredentialRejected(Refused):
    """A provider refused a credential this code was handed.

    Distinct from a transport error: the call reached the API and the API said
    no, which is nearly always a wrong field rather than a wrong network.
    """


@dataclass(frozen=True)
class Field:
    """One part of an account root, and the four places it can come from.

    A root is rarely one string: an OCI API key is a tenancy, a user and a
    PEM. Each part is looked up on its own — its own secret-store key, its own
    file, its own variable — so a partially remembered root prompts for the
    missing part alone.
    """

    #: Key within the root; also the last component of the secret-store key.
    name: str
    #: What to ask for, in the operator's words.
    describes: str
    #: The file layer: a name under `.credentials/roots/` (`workstation.py`).
    file: str
    #: The environment layer: the variable a shell or a CI job hands it in.
    env: str
    #: `secret` never echoes; `identifier` is an OCID or an account id, which
    #: is not secret and is worth seeing as it is typed; `file` is read from a
    #: path, because a PEM is not something anyone pastes into a prompt. A
    #: closed set, so that a misspelling cannot fall through to the echoing
    #: branch and print a credential on the operator's terminal.
    kind: Literal['secret', 'identifier', 'file'] = 'secret'
    #: Whether a root is whole without it, as a long-lived AWS access key is
    #: without a session token: an empty answer then stands for none.
    optional: bool = False

    def ask(self, prompt: Prompt, title: str) -> str:
        match self.kind:
            case 'file':
                raw = prompt(f'{title} — path to {self.describes}: ').strip()
                if not raw:
                    raise KdbxError(f'{title}: {self.describes} is required')
                return read_named_file(raw, named_by=f'{title}: the prompt for {self.describes}')
            case 'secret':
                value = getpass.getpass(f'{title} — {self.describes}: ').strip()
            case 'identifier':
                value = prompt(f'{title} — {self.describes}: ').strip()
        if not value and not self.optional:
            raise KdbxError(f'{title}: {self.describes} is required')
        return value


@dataclass(frozen=True)
class Root:
    """One account root (credentials.md §2), and what it is made of."""

    #: The `credentials root <member>` name; matches the seed it mints, so
    #: `seed oci create` and `root oci remember` speak of the same account.
    member: str
    #: Human name, used in every prompt and log line.
    title: str
    #: How it is created, printed when a run has to ask for it. An account
    #: root is made in a console once and never minted, so these steps have
    #: nowhere else to live.
    console: str
    fields: tuple[Field, ...]

    def field(self, name: str) -> Field:
        for candidate in self.fields:
            if candidate.name == name:
                return candidate
        raise KdbxError(f'{self.title} has no field {name!r}')


@dataclass(frozen=True)
class Credential:
    """One account root's values, held for the length of one run.

    The values do not print. This is the most powerful credential this program
    ever holds -- the account itself, not something minted under it -- and the
    register beside it names every field, so a repr that says which root this
    is has said everything a reader needs.
    """

    root: Root
    values: Annotated[dict[str, str], Secret] = dataclasses.field(repr=False, compare=False)

    def __getitem__(self, name: str) -> str:
        value = self.values.get(name)
        if not value:
            raise KdbxError(f'{self.root.title}: no {name}')
        return value

    def optional(self, name: str) -> str | None:
        """A field the root may lack (`Field.optional`), or None where it does."""
        return self.values.get(name) or None


#: The members `ROOTS` is keyed by. Named because other modules ask for a
#: root by member, and a spelling that lives in two places is a spelling that
#: can drift into a `KeyError`.
OCI = 'oci'
B2 = 'b2'
AWS = 'aws'

#: The field names other modules read a loaded root by. Same reason: the
#: register below and the code that indexes a `Credential` share one spelling
#: rather than agreeing by hand.
OCI_TENANCY = 'tenancy'
OCI_USER = 'user'
OCI_PRIVATE_KEY = 'private-key'
B2_ACCOUNT_ID = 'account-id'
B2_KEY = 'key'
AWS_ACCESS_KEY_ID = 'access-key-id'
AWS_SECRET_ACCESS_KEY = 'secret-access-key'
AWS_SESSION_TOKEN = 'session-token'

ROOTS: dict[str, Root] = {
    root.member: root
    for root in (
        Root(
            member=OCI,
            title='OCI account root API key',
            console=(
                'cloud.oracle.com → Identity → Users → your own user → API keys → Add.\n'
                '  The user must be in Administrators, or carry policies to manage\n'
                '  users, groups and policies in the tenancy: minting the seed means\n'
                '  creating a user, its group, its policy and its API key, and\n'
                '  reading the tenancy identity domain the seed retires keys through.\n'
                '  Download the private key; the console shows the tenancy and user\n'
                '  OCIDs in the configuration-file preview beside it.'
            ),
            fields=(
                Field(
                    OCI_TENANCY,
                    'the tenancy OCID',
                    kind='identifier',
                    file='oci.tenancy',
                    env='KLUSTER_OCI_TENANCY',
                ),
                Field(
                    OCI_USER,
                    'the OCID of the user the key belongs to',
                    kind='identifier',
                    file='oci.user',
                    env='KLUSTER_OCI_USER',
                ),
                Field(
                    OCI_PRIVATE_KEY,
                    'the API private key (PEM)',
                    kind='file',
                    file='oci.private-key',
                    env='KLUSTER_OCI_PRIVATE_KEY',
                ),
            ),
        ),
        Root(
            member=B2,
            title='B2 account master key',
            console=(
                'backblaze.com → Account → Application Keys → the master\n'
                '  application key at the top of the page. Its key id is the\n'
                '  account id; the key itself is shown once, when it is generated.'
            ),
            fields=(
                Field(
                    B2_ACCOUNT_ID,
                    'the account id (the master key id)',
                    kind='identifier',
                    file='b2.account-id',
                    env='KLUSTER_B2_ACCOUNT_ID',
                ),
                Field(B2_KEY, 'the master application key', file='b2.key', env='KLUSTER_B2_KEY'),
            ),
        ),
        Root(
            member=AWS,
            title='AWS account root access key',
            console=(
                '`aws login`, as the root user of the account or as an identity that\n'
                '  may create IAM users and policies. The command that needs the key\n'
                '  then runs in a subshell that takes one out of that sign-in, an\n'
                '  access key id, a secret access key and a session token:\n'
                '  (key="$(aws configure export-credentials --format env)" && eval "$key" && <command>)\n'
                '  Such a key lapses within minutes, so only a long-lived one, which\n'
                '  has no session token, is worth remembering.'
            ),
            # The variables are the ones the `aws` CLI exports a key under, so
            # its own output fills them.
            fields=(
                Field(
                    AWS_ACCESS_KEY_ID,
                    'the access key id',
                    kind='identifier',
                    file='aws.access-key-id',
                    env='AWS_ACCESS_KEY_ID',
                ),
                Field(
                    AWS_SECRET_ACCESS_KEY,
                    'the secret access key',
                    file='aws.secret-access-key',
                    env='AWS_SECRET_ACCESS_KEY',
                ),
                Field(
                    AWS_SESSION_TOKEN,
                    'the session token (empty for a key that has none)',
                    file='aws.session-token',
                    env='AWS_SESSION_TOKEN',
                    optional=True,
                ),
            ),
        ),
    )
}


def _account(root: Root, field: Field) -> str:
    return f'{ACCOUNT_PREFIX}/{root.member}/{field.name}'


def _clean(field: Field, raw: str) -> str | None:
    """A layer's raw text as a value, or None when there is nothing in it.

    Surrounding whitespace is a copy-paste artifact everywhere except a PEM,
    where the text *is* the value and the line structure is part of it. An
    empty layer is treated as absent rather than as an empty credential: a
    file someone truncated should cost a prompt, not a provider refusal.
    """
    value = raw if field.kind == 'file' else raw.strip()
    return value if value.strip() else None


def _find(root: Root, field: Field) -> tuple[str, str] | None:
    """One field's value and the layer it came from, or None if no layer has it.

    The order is the chain (module docstring): store, file, variable. The
    prompt is not here because it is not a lookup — `load` asks, `stored`
    reports, and only one of them may talk to the operator. The store is read
    through `kdbx.remembered`, the name the kit's own password is read by, so
    one stand-in for the store covers the kit and the roots alike.
    """
    return acquisition.find(
        _account(root, field),
        workstation.root_path(field.file),
        field.env,
        lambda raw: _clean(field, raw),
        recall=kdbx.remembered,
    )


def _held(root: Root) -> dict[str, tuple[str, str]]:
    """The fields of the root that the layers hold, by name: each one's value and the layer it came from.

    A field the root may lack belongs to the values it was issued with, so it
    is taken from the one layer that holds all the others and from no other:
    the session token of a sign-in beside a long-lived key kept elsewhere is
    a credential nobody issued.
    """
    held = {field.name: found for field in root.fields if (found := _find(root, field)) is not None}
    needed = {held.get(field.name, ('', None))[1] for field in root.fields if not field.optional}
    return {name: found for name, found in held.items() if not root.field(name).optional or needed == {found[1]}}


def stored(root: Root) -> dict[str, str | None]:
    """Which layer holds each of the root's fields, and None where none does.

    Answers "will this run ask me anything" without disclosing a value, and
    reports every field as absent on a machine with no store, no files and no
    variables at all. A field the root may lack is left out where the root is
    taken without it, since no run asks for it then.
    """
    held = _held(root)
    return {
        field.name: held[field.name][1] if field.name in held else None
        for field in root.fields
        if field.name in held or not field.optional
    }


def load(root: Root, prompt: Prompt) -> Credential:
    """The root's values: from the first layer that has each, else asked.

    The fallback prints the console steps first. A run that reaches here on a
    headless machine is one where the operator cannot open the app and look,
    so the prompt has to carry what the app would have shown. A field the root
    may lack comes with the others (`_held`): it is asked for where one of
    them is, and is otherwise taken from their layer or as absent.
    """
    held = _held(root)
    values: dict[str, str] = {}
    announced = False
    for field in root.fields:
        if field.name in held:
            values[field.name] = held[field.name][0]
            continue
        if field.optional and not announced:
            continue
        if not announced:
            log.warning('%s is not on this machine; it is created like this:', root.title)
            for line in root.console.splitlines():
                log.warning('  %s', line)
            log.warning('`credentials root %s remember` keeps it, so this is asked once.', root.member)
            announced = True
        values[field.name] = field.ask(prompt, root.title)
    return Credential(root=root, values=values)


def _keep(root: Root, field: Field, value: str) -> None:
    """Put one field where its readers can reach it — one layer, not two.

    The secret store is that layer: it is the one a script can use and a backup
    cannot copy. The file beside it is a fallback rather than a second home,
    for a machine that has no store at all, so `remember` means something on a
    headless box too.
    """
    try:
        acquisition.store(_account(root, field), value)
    except Exception as exc:  # noqa: BLE001 -- any backend failure is "no store here"
        log.warning('no desktop secret store (%s); keeping %s in its token file instead', exc, field.name)
        _ = workstation.write(workstation.root_path(field.file), value)


def _drop(root: Root, field: Field) -> int:
    """Remove one field from both writable layers; how many held it."""
    removed = 1 if acquisition.unstore(_account(root, field)) else 0
    path = workstation.root_path(field.file)
    if path.is_file():
        path.unlink()
        log.info('removed %s', path)
        removed += 1
    return removed


def remember(root: Root, prompt: Prompt) -> list[str]:
    """Ask for every field and keep it. Returns the names of those kept.

    A field answered with nothing, which only one the root may lack can be, is
    removed from where an earlier run kept it: the value belonged to the root
    this one replaces.

    Explicit, like every other write: a value is where it is because someone
    asked for it to be, never as a side effect of a run that happened to read
    it.
    """
    log.info('%s is created like this:', root.title)
    for line in root.console.splitlines():
        log.info('  %s', line)
    names: list[str] = []
    for field in root.fields:
        value = field.ask(prompt, root.title)
        if not value:
            _ = _drop(root, field)
            continue
        _keep(root, field, value)
        names.append(field.name)
    return names


def forget(root: Root) -> None:
    """Remove every field of one root, from the secret store and from its files.

    Both writable layers, because `remember` may have used either: forgetting
    a root has to leave nothing behind on the machine. The environment layer is
    the caller's shell and not this command's to unset.
    """
    if not sum(_drop(root, field) for field in root.fields):
        raise KdbxError(f'{root.title} is not in the secret store, and has no token file')
