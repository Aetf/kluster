"""The credentials this system does not produce (docs/credentials.md §3): made by a person, or carried, and delivered.

Some of §3's rows are neither minted from a seed nor generated and escrowed.
The credential is made by a person — in the console that checks it, the
appliance's own or the provider's, or by drawing it where no console does —
and this side of the system only delivers it:

-   the **UniFi API key**, which the controller mints for a dedicated local
    admin and shows once;
-   the **AdGuard admin login**, which *is* the API credential — AdGuard Home
    has no scoped API at all (the security audit's M6), so the account both
    instances carry is what every configuration call authenticates as. No
    console makes it either: the operator draws it, and each instance receives
    it from the first-run setup the `dns` stack runs on it;
-   the **ZeroTier Central API token**, made in Central's web console and
    scoped to the whole account, as every Central token is;
-   the **GitHub admin token**, a personal access token created in the GitHub
    UI, which is what the `github` stack declares the forge with and what
    every `credentials` command that pushes a GitHub secret authenticates as;
-   the **BGP session password**, the other row here no console makes: it is a
    shared secret both ends of the gateway's routing session are configured
    with, either end accepts any string, and the operator draws it. The
    `physical` stack writes it into the site's BGP configuration on the
    gateway's controller (`components/gateway/routing.py`), and the cluster's half is the
    same value sealed to the cluster (`sealing.py`), which `k8s-base`
    declares (declarative/cluster-infra.md §2).

None of them is a seed: a seed is a credential that mints narrower ones
(`entries.py`), and each of these mints nothing, or, for the Central token,
only tokens as broad as itself, which it can mint as well. Losing one costs a
console visit — or, for the two the operator draws, a fresh draw — and a
re-run of its `record` command. A rotation is the same, and a superseded one
made in a console is then deleted there, in the order of credentials.md §4, "A
superseded credential". The AdGuard login's is another: an instance holds the
account its first-run setup made, so rotating that login takes a reset of each
instance.

**A row here is a provider credential like any other**, and lives where every
other provider credential of this installation lives: the committed
configuration of the stack that reads it (credentials.md §1 rule 6). What
separates these from the minted rows is only how the value is obtained — a
person creates it, so a rotation is a console visit and a re-run rather than
one command — and that difference is in the source, not in the slot.

A row here is therefore a console instruction plus a push, and the command's
shape follows: print the steps that create the credential, take the value
without echoing it, and deliver it into the committed configuration of the
stack that reads it, proven by reading it back like every other config secret
(`pulumi_config.Stack.fill`). The console steps live beside the row for the
reason §2's do (`entries.py`): a runbook is a second place for them to be
wrong.

**A value may be handed in rather than typed**, which is what makes a scripted
run possible. A secret is supplied as a *path* and never as an argument — an
argument would put the credential in the process table of a shared machine —
where `-` reads standard input. A plain field is supplied as the value itself,
being an address rather than a credential.

**A row whose value the cluster needs too is sealed in the same run**
(`Device.sealed`): `record` seals it and writes the ciphertext where the
stack that declares it reads it. `seal` writes that copy again for the value
already in force, read back out of the stack that holds it rather than asked
for.

**A row whose only consumers are in the cluster is sealed and nothing
else**, so the seal is the whole of its delivery. One made outside this
system is recorded (`SEALED_RECORDS`): `record` prints where it comes from,
takes it, checks it and seals it. Of those, alertmanager's webhook id is
taken alone, and refused outside the alphabet Home Assistant draws ids from
(`WEBHOOK_ID`), a whole URL among them, since the cluster composes the URL
around the id; and the mail relay's DKIM key is not made here at all but
carried from the legacy cluster, and refused where its public half is not
the one the `dns` stack publishes. Grafana's client is carried too, its
identifier and its secret piped in together as the legacy Secret's whole
data (`secret_data`). One that nothing outside makes is drawn
(`SEALED_DRAWS`): `generate` draws it in the form its consumer takes and
seals it, and shows it to nobody, and running it again is the rotation.
qBittorrent's API key is one, which its callers outside the cluster are given
off the Secret (operations.md §10.7).

**Which stack takes a row is not an argument.** The credential authenticates
against one thing, and the stack that talks to that thing is the only consumer
there is: `physical` drives the UDM's Network API and the overlay's Central
account and writes the site's BGP configuration through that API, `dns`
configures the AdGuard pair (declarative/dns.md §3), and `github` declares the
forge.

§3's other pasted row — the UDM SSH key and the libvirt identity — has no
member here, because there are no console steps to print for it: nobody
creates either in a console. The installation's other automation installs them
(§3), and the act on this side is a paste with nothing to guide.
"""

from __future__ import annotations

import base64
import getpass
import hashlib
import json
import logging
import re
import secrets
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import ClassVar, cast

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization

from kluster.lib.command_line import read_named_file

from ... import conventions
from . import derived, kdbx, pulumi_config, sealing

log = logging.getLogger(__name__)

#: Reading a non-secret answer from the operator. Injected for the reason
#: `masters.Prompt` is: a test needs no terminal, while secrets go through
#: `getpass` and never echo.
Prompt = Callable[[str], str]

#: The path that means standard input, so a value can be piped in from another
#: tool. A name rather than `/dev/stdin`, which is not a file everywhere.
STDIN = '-'


#: The stacks that read these credentials, named from the module that already
#: names them so a device and a mint cannot disagree about where `physical`
#: and `dns` are spelled.
PHYSICAL_STACK = derived.PHYSICAL_STACK
DNS_STACK = derived.ZONES_STACK
GITHUB_STACK = derived.GITHUB_STACK

#: The legacy cluster's `kubectl`, as a printed command pipes a value out of it.
#: Its kubeconfig is named, not left to the default: `KUBECONFIG` under
#: `mise x` names this cluster's (credentials.md §4.4).
LEGACY_KUBECTL = 'kubectl --kubeconfig "${XDG_CONFIG_HOME:-$HOME/.config}/kube/config" --context <legacy>'

#: The row whose value is read back as well as delivered (`borrow`). Named
#: because a caller indexes `DEVICES` by it, and a member spelled in two places
#: is a member that can drift into a `KeyError`.
GITHUB_ADMIN = 'github-admin'

#: The repository permissions the GitHub admin token is made with, and the
#: access each needs. credentials.md §3 defines the set -- every permission a
#: call made as the token needs, by the `github` stack or by a command that
#: pushes a GitHub secret -- and says what needs each member; this is the one
#: copy of the members, which the console steps render and a test holds to
#: that section's list. `Metadata`, read, is not here: GitHub grants it to
#: every fine-grained token.
GITHUB_ADMIN_PERMISSIONS: tuple[tuple[str, str], ...] = (
    ('Administration', 'read and write'),
    ('Contents', 'read and write'),
    ('Issues', 'read and write'),
    ('Variables', 'read and write'),
    ('Actions', 'read'),
    ('Secrets', 'read and write'),
    ('Environments', 'read and write'),
)

#: The row whose slot map entry is more than its config key (`slots.py`): the
#: stack carries the value on to the device, so the map names that channel
#: beside the key this table delivers into.
BGP = 'bgp'


@dataclass(frozen=True)
class Field:
    """One value of a device credential, and every way the command may get it."""

    #: The option stem, and the key this field is addressed by in `given`.
    name: str
    #: The key it is delivered under: for a device row, the Pulumi config key,
    #: which the slot map imports so the map and the push cannot name
    #: different keys; for a sealed row, the data key of its sealed value, or
    #: the key its record's `unpack` reads it by.
    key: str
    #: What to ask for, in the operator's words.
    describes: str
    #: A secret is encrypted into the committed file and never echoed; a plain
    #: field is an address that file may carry in the clear (§4).
    secret: bool = True
    #: A value of several lines, such as a PEM key, which a prompt would cut
    #: at the first: with no file named, it is read whole from standard input,
    #: which has to be a pipe, since a terminal would echo it.
    multiline: bool = False

    @property
    def flag(self) -> str:
        """The option that supplies this field instead of a prompt.

        A secret names a *file*, because that is the only way to hand one in
        without putting it in the process table of a shared machine.
        """
        return f'--{self.name}-file' if self.secret else f'--{self.name}'

    @property
    def dest(self) -> str:
        """Where `argparse` puts that option, derived rather than declared twice."""
        return self.flag.removeprefix('--').replace('-', '_')

    def read(self, prompt: Prompt, title: str) -> str:
        """Ask the operator for it, never echoing a secret."""
        if self.multiline:
            if sys.stdin.isatty():
                raise kdbx.KdbxError(
                    f'{title}: {self.describes} is several lines, so it is piped in or named with {self.flag}, '
                    'never typed at a terminal that would echo it'
                )
            value = sys.stdin.read().strip()
        elif self.secret:
            value = getpass.getpass(f'{title} — {self.describes}: ').strip()
        else:
            value = prompt(f'{title} — {self.describes}: ').strip()
        if not value:
            raise kdbx.KdbxError(f'{title}: {self.describes} is required')
        return value

    def resolve(self, given: str | None, *, prompt: Prompt, title: str) -> str:
        """This field's value: what the command line handed in, or what is typed.

        An empty answer is refused here, where the source is still known, so
        the error can name it: a file whose producer failed is empty rather
        than absent, and a credential delivered as an empty string fails much
        later, in a stack nobody is watching.
        """
        # A multiline value named `-` is standard input all the same, so it
        # goes through the one reader that refuses a terminal.
        if given is None or (self.multiline and given == STDIN):
            return self.read(prompt, title)
        if not self.secret:
            value = given.strip()
        elif given == STDIN:
            value = sys.stdin.read().strip()
        else:
            value = read_named_file(given, named_by=f'{title}: {self.flag}').strip()
        if not value:
            raise kdbx.KdbxError(f'{title}: {self.describes} came through empty, so there is nothing to deliver')
        return value


@dataclass(frozen=True)
class Device:
    """One §3 row whose credential is made by hand: in the console that checks it, or drawn by the operator."""

    #: The `credentials derived <member> record` row name, which is also the
    #: name this row carries in the slot map.
    member: str
    #: The §3 "Credential" cell, verbatim. The slot map quotes it and a test
    #: holds the two against the document.
    register: str
    #: What the value is, in the operator's words — the phrase every prompt and
    #: every log line names it by.
    title: str
    #: The stack whose committed configuration reads it.
    stack: str
    #: What that stack holds afterwards, for the line the push ends on.
    holds: str
    #: How the credential is created, printed at the moment it is asked for.
    console: str
    fields: tuple[Field, ...]
    #: The sealed value the cluster's copy becomes, where the cluster needs
    #: the value too; each field is sealed under the data key of the same
    #: name as its own `name`.
    sealed: conventions.sealed.SealedValue | None = None


DEVICES: dict[str, Device] = {
    device.member: device
    for device in (
        Device(
            member='unifi',
            register='UniFi API key',
            title='the UniFi API key',
            stack=PHYSICAL_STACK,
            holds='the Network API key',
            console=(
                'The UniFi console → Settings → Admins & Users → Add Admin, as a\n'
                '  *local* admin rather than a Ubiquiti SSO account: a key inherits\n'
                '  the reach of the account it belongs to, so the account exists for\n'
                '  this credential and nothing else.\n'
                '  The controller offers API-key creation to a Super Admin alone, so\n'
                '  the confinement is cut at the application layer rather than at the\n'
                '  role: give that admin Full Management on the Network application\n'
                '  and no access to any other application. The key carries exactly\n'
                '  that, and no smaller key exists to ask for.\n'
                '  Then open that account → Create API Key. The key is shown once.\n'
                '  To rotate, re-run this command with a fresh one, and delete the\n'
                '  superseded key on the same page only once the stack file has\n'
                '  landed, its deploy has run and a refresh has passed\n'
                '  (credentials.md §4, "A superseded credential").\n'
                f'  The controller answers over ZeroTier at https://{conventions.overlay.UDM},\n'
                '  which the stack derives from that same constant — the address is\n'
                '  not recorded here, so there is no second copy of it to disagree\n'
                '  (physical/gateway.md §2.3).'
            ),
            fields=(Field('api-key', 'unifiApiKey', 'the API key the console showed once'),),
        ),
        Device(
            member='adguard',
            register='AdGuard API credentials',
            title='the AdGuard admin login',
            stack=DNS_STACK,
            holds='the admin login both AdGuard instances answer to',
            console=(
                'No console makes this one: AdGuard Home has no scoped API, so its\n'
                '  admin account is the API credential, and no endpoint of it makes\n'
                '  or changes an account. Draw the login -- a username with no colon\n'
                '  in it, and a password of at least 8 characters, `openssl rand\n'
                '  -base64 24` -- and hand it in. Both instances carry the same one,\n'
                '  because the `dns` stack configures alice and bob directly\n'
                '  (declarative/dns.md §3), and each receives it from its first-run\n'
                '  setup, which that stack runs on an instance started with no\n'
                '  configuration file. An instance already set up keeps the account\n'
                '  it was set up with, so rotating this login is this command, then\n'
                '  a reset of each instance in turn, in the passes physical/gateway.md\n'
                '  §3 gives. Keep the changed stack file off `main` until the last of\n'
                "  them: no `up`, CI's included, may record the new login before then."
            ),
            fields=(
                Field('username', 'adguardUsername', 'the admin username'),
                Field('password', 'adguardPassword', 'the admin password'),
            ),
        ),
        Device(
            member='zerotier',
            register='ZeroTier Central API token',
            title='the ZeroTier Central API token',
            stack=PHYSICAL_STACK,
            holds='the Central API token',
            console=(
                'my.zerotier.com → Account → API Access Tokens → New Token, named\n'
                '  for this overlay. To rotate, re-run this command with a new token\n'
                '  made there. Only once the stack file has landed, its deploy has\n'
                '  run and a refresh has passed (credentials.md §4, "A superseded\n'
                '  credential"), delete on the same page the superseded token and\n'
                '  every other token there that nothing is meant to hold.\n'
                "  Every Central token, made in that console or through Central's\n"
                '  token API, carries the whole account — the network, its members,\n'
                '  its flow rules, and the minting of more tokens — so it is\n'
                '  delivered straight into the one stack that uses it.\n'
                "  Which of the account's networks is this site's overlay is not\n"
                '  asked for: the `physical` stack makes that network and exports\n'
                '  its id as `overlay_network_id`.'
            ),
            fields=(Field('api-token', 'zerotierApiToken', 'the token the console showed once'),),
        ),
        Device(
            member=GITHUB_ADMIN,
            register='GitHub admin token',
            title='the GitHub admin token',
            stack=GITHUB_STACK,
            holds='the admin token the forge is declared with',
            console=(
                'github.com → Settings → Developer settings → Personal access\n'
                '  tokens → Fine-grained tokens → Generate new token.\n'
                f'  Resource owner: {conventions.forge.ACCOUNT.login}.\n'
                '  Repository access: Only select repositories —\n'
                + ''.join(f'    {repository.full_name}\n' for repository in conventions.forge.REPOSITORIES)
                + '  Repository permissions — the set credentials.md §3 defines, every\n'
                '  permission a call by the `github` stack or a secret push needs:\n'
                + ''.join(f'    {name}: {access}\n' for name, access in GITHUB_ADMIN_PERMISSIONS)
                + '  A gap in what the token was given shows as a `403 Resource not\n'
                '  accessible by personal access token`, as a GraphQL error on the\n'
                '  branch protection, as a 404 from a private repository left out\n'
                '  of the selection, or, for Contents, as a diff on the merge\n'
                '  settings that never clears.\n'
                '  GitHub publishes no API that creates a personal access token, so\n'
                '  this page is the only thing that can make one and nothing here\n'
                '  can mint a successor. A rotation is a token made there and given\n'
                "  to this command, then the step that writes it into the stack's\n"
                '  state, under which every `plan` and `up` first reads the forge:\n'
                "    operator-stack github pulumi up --target '**pulumi:providers:*::*'\n"
                '  and only then the superseded token deleted on the same page\n'
                '  (credentials.md §4).\n'
                '  It administers those repositories — settings, contents, branch\n'
                '  protection, Environments — and so can unguard `main`, which is\n'
                '  why no workflow names the `github` stack at all\n'
                '  (framework/github.md §1).\n'
                '  Which account it belongs to is not asked for: that is\n'
                '  `conventions.forge.ACCOUNT`, and the stack declares against it.'
            ),
            fields=(Field('token', 'githubAdminToken', 'the personal access token'),),
        ),
        Device(
            member=BGP,
            register='BGP session password',
            title='the BGP session password',
            stack=PHYSICAL_STACK,
            holds="the routing session's password",
            console=(
                'No console makes this one. An MD5 session password is a shared\n'
                '  secret both ends of the gateway↔worker BGP session are configured\n'
                '  with, and either end accepts any string: draw one -- `openssl rand\n'
                "  -base64 24` -- and hand it in. The stack writes it into the site's BGP\n"
                "  configuration on the gateway's controller (physical/gateway.md §1.3);\n"
                "  the worker's half is Cilium's BGPv2 `authSecretRef`, this same\n"
                '  value sealed to the cluster into `k8s-base` by this command\n'
                '  (declarative/cluster-infra.md §2). Rotating it is a fresh draw\n'
                '  and this command again, then both ends re-applied: the session is\n'
                '  down from the first apply to the second.'
            ),
            fields=(Field('password', 'gatewayBgpPassword', 'the session password'),),
            sealed=conventions.sealed.BGP_PASSWORD,
        ),
    )
}


def announce(device: Device) -> None:
    """Print the steps that create the credential, before any of its values is asked for.

    Always, rather than only when a prompt follows: the steps are the
    register's answer to "where does this come from", and a run that supplies
    the value from a file is exactly the run whose operator has not just read
    them.
    """
    log.warning('%s is neither minted nor derived; it comes from here:', device.title)
    for line in device.console.splitlines():
        log.warning('  %s', line)


def _collect(
    title: str, fields: tuple[Field, ...], given: Mapping[str, str | None] | None, prompt: Prompt
) -> dict[Field, str]:
    """Every field's value, from `given` or typed in, before anything is pushed.

    So an answer left blank at the second prompt costs a re-run rather than a
    half-filled slot. `given` is keyed by field name, which is what the command
    line can build from the same table (`cli`). A key naming no field is
    refused rather than dropped: dropping it turns a scripted run into an
    interactive one at the prompt it was meant to answer.
    """
    handed = given or {}
    unknown = sorted(set(handed) - {field.name for field in fields})
    if unknown:
        raise kdbx.KdbxError(f'{title} has no field named {", ".join(unknown)}')
    return {field: field.resolve(handed.get(field.name), prompt=prompt, title=title) for field in fields}


def deliver(
    device: Device,
    *,
    stack: pulumi_config.Stack,
    given: Mapping[str, str | None] | None = None,
    prompt: Prompt = input,
    sealer: sealing.Sealer | None = None,
) -> tuple[str, ...]:
    """Find how `stack` is opened, print the console steps, collect the values, push them. Returns the keys written.

    The backend `stack` is opened with is found first
    (`pulumi_config.Stack.require_backend`), and that the backend holds it
    under the passphrase this machine gives
    (`pulumi_config.Stack.require_passphrase`), before the console steps are
    printed or any of the row's values is asked for; finding them may itself
    ask, for the kit's master password or the operator passphrase, which open
    the stack and make nothing. Where the console shows the credential once
    -- UniFi's API key, ZeroTier Central's token, GitHub's personal access
    token -- a machine that cannot open the stack, with no client bundle, no
    passphrase for it or an earlier generation of it, or a backend that holds
    no such stack, refused only at the fill after the steps, would leave the
    credential made at its console and in no slot.

    For a row the cluster needs too (`Device.sealed`), `sealer` seals the
    values in the same run. The stack that declares the sealed copy is held to
    the same before the console steps (`sealing.Sealer.stack`).
    The values are sealed before the configuration is written, so a seal
    that is refused leaves both slots as they were, and the ciphertext
    is written after it. Such a row is refused without a `sealer`, since the
    configuration alone would leave the two ends of the credential apart.
    """
    if device.sealed is not None and sealer is None:
        raise kdbx.KdbxError(
            f'{device.title} has a copy in the cluster, so it is delivered with a sealer or not at all'
        )
    log.info('finding the passphrase and the backend the %s stack is opened with', stack.name)
    stack.require_backend()
    if device.sealed is not None and sealer is not None:
        _ = sealer.stack(device.sealed)
    stack.require_passphrase()
    announce(device)
    values = _collect(device.title, device.fields, given, prompt)
    sealed: tuple[sealing.Sealer, conventions.sealed.SealedValue, dict[str, str]] | None = None
    if device.sealed is not None and sealer is not None:
        ciphertexts = sealer.seal(device.sealed, {field.name: value for field, value in values.items()})
        sealed = (sealer, device.sealed, ciphertexts)

    stack.fill(
        secret={field.key: value for field, value in values.items() if field.secret},
        plain={field.key: value for field, value in values.items() if not field.secret},
        holds=device.holds,
    )
    if sealed is not None:
        writer, value, ciphertexts = sealed
        writer.write(value, ciphertexts)
    return tuple(field.key for field in values)


def seal(device: Device, *, stack: pulumi_config.Stack, sealer: sealing.Sealer) -> None:
    """Seal what `stack` already holds for a row the cluster needs too, and write it where its declaring stack reads it.

    The value is read back out of the configuration that holds it rather than
    typed in again, so the two ends of the credential are one value. Every run
    writes fresh ciphertext (`sealing.py`).
    """
    if device.sealed is None:
        raise kdbx.KdbxError(f'{device.title} has no copy in the cluster, so there is nothing to seal')
    values = {field.name: _read_back(device, field.key, stack=stack) for field in device.fields}
    sealer.deliver(device.sealed, values)


@dataclass(frozen=True)
class SealedRecord:
    """One §3 row this system does not produce, whose only delivery is a value sealed to the cluster.

    A person makes it in a console, or it is carried from the legacy cluster;
    `made` and `taken` say which. No stack's configuration
    holds it as a secret: its one consumer is in the cluster, so the seal is
    the whole of the delivery, written where the stack its sealed value names
    reads it.
    """

    #: The verb that takes and seals it: `credentials derived <member> record`.
    verb: ClassVar[str] = 'record'

    #: The `credentials derived <member> record` row name, which is also the
    #: name this row carries in the slot map.
    member: str
    #: The §3 "Credential" cell, verbatim.
    register: str
    title: str
    console: str
    #: Each field is sealed under its `key`, a data key of `sealed`, unless
    #: `unpack` says otherwise.
    fields: tuple[Field, ...]
    sealed: conventions.sealed.SealedValue
    #: How the value comes to exist, for the command's help.
    made: str = 'made by a person'
    #: How `record` takes it, for its help and the slot map's description.
    taken: str = 'typed in'
    #: How the value is replaced, for the command's description.
    rotation: str = 'Rotating it is the same sequence with a fresh value.'
    #: Checks the values, by data key, before anything is sealed, refusing
    #: what the row must not carry; a refusal leaves the stack as it was.
    verify: Callable[[Mapping[str, str]], None] | None = None
    #: Turns what the fields took, by field key, into the sealed value's data,
    #: by data key, refusing what does not unpack: for a row whose values
    #: arrive together as one field. None seals each field under its own key.
    unpack: Callable[[Mapping[str, str]], Mapping[str, str]] | None = None


#: The ids this command takes: the URL-safe alphabet Home Assistant draws a
#: webhook id from -- the automation editor's default, the automation's slug,
#: a hyphen and 24 characters of URL-safe base64, and the hex of core's
#: `async_generate_id` -- which needs no escaping as the last segment of the
#: URL the cluster composes. Home Assistant itself accepts any id without a
#: `/`; one outside this set is drawn again in the trigger.
WEBHOOK_ID = re.compile(r'[A-Za-z0-9_-]+')


def is_a_webhook_id(key: str) -> Callable[[Mapping[str, str]], None]:
    """A `SealedRecord.verify` refusing the value at `key` unless it is drawn from `WEBHOOK_ID`'s alphabet.

    A whole URL pasted where the id belongs is the likely mistake, since Home
    Assistant shows the id beside a button that copies the URL: the refusal
    says so, and says which part is the id. It never prints the value.
    """

    def verify(values: Mapping[str, str]) -> None:
        if WEBHOOK_ID.fullmatch(values[key]):
            return
        url = '/' in values[key]
        raise pulumi_config.SlotRefused(
            f'{key} holds a URL or a path; record takes the webhook id alone, the part after '
            f'{conventions.HOME_ASSISTANT_WEBHOOK_PATH}, so it was not sealed'
            if url
            else f'{key} holds characters outside A-Z, a-z, 0-9, "_" and "-", the alphabet Home Assistant draws a '
            'webhook id from and the one the cluster composes into its URL unescaped; draw a new id in the trigger, '
            'so it was not sealed'
        )

    return verify


#: A fine-grained personal access token, by its prefix (docs.github.com, "About
#: authentication to GitHub", "GitHub's token formats").
FINE_GRAINED_TOKEN = re.compile(r'github_pat_[A-Za-z0-9_]+')

#: What a classic personal access token begins with, by the same page.
CLASSIC_TOKEN_PREFIX = 'ghp_'


def is_a_fine_grained_token(key: str) -> Callable[[Mapping[str, str]], None]:
    """A `SealedRecord.verify` refusing the value at `key` unless it has the form of a fine-grained personal access token.

    A classic one is told apart, for the refusal to say what is made in its
    place: a reader of the row's value takes both, and the classic one reaches
    every repository of the account (credentials.md §3). Nothing here asks
    GitHub, so a fine-grained token that has ended, or that reaches more than
    it should, passes. A refusal never prints the value.
    """

    def verify(values: Mapping[str, str]) -> None:
        if values[key].startswith(CLASSIC_TOKEN_PREFIX):
            raise pulumi_config.SlotRefused(
                f'{key} is a classic token, which reaches every repository of the account; make a fine-grained one, '
                'as the steps above say. Nothing was sealed'
            )
        if not FINE_GRAINED_TOKEN.fullmatch(values[key]):
            raise pulumi_config.SlotRefused(
                f'{key} has not the form of a fine-grained personal access token of GitHub, `github_pat_…`, '
                'so nothing was sealed'
            )

    return verify


def matches_published_dkim(published: str, *, key: str) -> Callable[[Mapping[str, str]], None]:
    """A `SealedRecord.verify` refusing a private key at `key` unless its public half is the one `published` carries.

    `published` is a DKIM TXT record, `v=DKIM1; ...; p=<base64 DER>`, the form
    `conventions.dns` holds it in. Both halves are compared as the SHA-256 of
    the DER SubjectPublicKeyInfo, the digest sources-of-truth.md §X takes of
    the legacy Secret, each zone's TXT and the constant, so a refusal prints
    two digests of public keys and nothing of the private one.
    """
    expected = _spki_digest(_published_key(published))

    def verify(values: Mapping[str, str]) -> None:
        try:
            private = serialization.load_pem_private_key(values[key].encode(), password=None)
        except ValueError, TypeError, UnsupportedAlgorithm:
            # `from None`: what the parser says about the input is the
            # input's business, and the input is the private key.
            raise pulumi_config.SlotRefused(
                f'{key} is not an unencrypted PEM private key, so it was not sealed'
            ) from None
        der = private.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        actual = _spki_digest(der)
        if actual != expected:
            raise pulumi_config.SlotRefused(
                f"{key}'s public key has the digest {actual}, and the one the mail zones publish has {expected}: "
                'it is not the key they publish, so it was not sealed'
            )

    return verify


def _published_key(published: str) -> bytes:
    """The DER public key a DKIM TXT record carries in its `p=` tag."""
    tags = {name.strip(): value.strip() for name, _, value in (tag.partition('=') for tag in published.split(';'))}
    return base64.b64decode(tags['p'], validate=True)


def _spki_digest(der: bytes) -> str:
    return hashlib.sha256(der).hexdigest()


def secret_data(field: str) -> Callable[[Mapping[str, str]], dict[str, str]]:
    """A `SealedRecord.unpack` reading the value at `field` as a Secret's data, as `kubectl` prints it.

    That is what `kubectl get secret -o jsonpath='{.data}'` writes: a JSON
    object of each data key to its value in base64. Each value is decoded
    and stripped of surrounding whitespace, and the data keys are kept as
    the Secret holds them, which the seal then
    holds to the row's own (`sealing.Sealer.seal`). Anything that is not such
    an object, a value that is not base64 of text, and a value that decodes
    to nothing are refused before anything is sealed. A refusal names a data
    key at most, and never a value.
    """

    def unpack(values: Mapping[str, str]) -> dict[str, str]:
        try:
            parsed = json.loads(values[field])
        except json.JSONDecodeError:
            parsed = None
        if not isinstance(parsed, dict):
            raise pulumi_config.SlotRefused(
                f"{field} is not a Secret's data as kubectl prints it, a JSON object, so nothing was sealed"
            )
        data: dict[str, str] = {}
        for key, encoded in cast('dict[str, object]', parsed).items():
            try:
                if not isinstance(encoded, str):
                    raise ValueError(key)
                # A value outside the alphabet, and bytes that are not
                # UTF-8, are both `ValueError`s.
                value = base64.b64decode(encoded, validate=True).decode().strip()
            except ValueError:
                raise pulumi_config.SlotRefused(f'{key} is not base64 of text, so nothing was sealed') from None
            if not value:
                raise pulumi_config.SlotRefused(f'{key} is empty, so nothing was sealed')
            data[key] = value
        return data

    return unpack


#: The rows whose delivery is a seal alone, by member.
SEALED_RECORDS: dict[str, SealedRecord] = {
    record.member: record
    for record in (
        SealedRecord(
            member='alert-webhook',
            register='Alertmanager webhook ID',
            title="alertmanager's Home Assistant webhook id",
            console=(
                'Home Assistant → Settings → Automations → the alertmanager intake\n'
                '  automation, created by the operator against the contract\n'
                '  operations.md §4 gives: it reads the tier, the summary and the\n'
                "  playbook off each alert's labels and annotations, and it is sent the\n"
                "  cluster's urgent alerts and its check-in alone: an urgent alert\n"
                "  pushes, and a heartbeat restarts the cluster's check-in timer → its\n"
                "  webhook trigger's Webhook ID: the id alone, not the URL beside it. The\n"
                "  cluster composes the URL around it, at Home Assistant's own address.\n"
                "  An automation of its own, whose body is alertmanager's fixed one.\n"
                '  Nothing mints this and nothing derives it: rotating it is a new\n'
                '  webhook id there and one more run of this command.'
            ),
            fields=(Field('webhook-id', 'id', 'the webhook id'),),
            sealed=conventions.sealed.ALERT_WEBHOOK,
            verify=is_a_webhook_id('id'),
        ),
        SealedRecord(
            member='dkim-exim',
            register='DKIM private key (exim)',
            title="the mail relay's DKIM private key",
            console=(
                'The legacy cluster holds it: the Secret cert-dkim-exim in mail-system,\n'
                '  minted there by cert-manager and pinned with rotationPolicy: Never.\n'
                '  Piped straight from it, so it touches no file and no terminal:\n'
                f'    {LEGACY_KUBECTL} \\\n'
                '      -n mail-system get secret cert-dkim-exim \\\n'
                "      -o jsonpath='{.data.tls\\.key}' | base64 -d \\\n"
                '      | credentials derived dkim-exim record\n'
                '  Once, before exim moves to the new cluster. A key whose public half\n'
                '  is not the one the mail zones publish is refused before anything is\n'
                '  sealed.'
            ),
            fields=(Field('key', 'tls.key', 'the PEM private key', multiline=True),),
            sealed=conventions.sealed.DKIM_EXIM,
            made='carried from the legacy cluster, whose cert-manager generated it',
            taken='piped in',
            rotation=(
                'It is never rotated in place: a new key is minted in the cluster under a new selector, '
                'published beside `k8s` before any mail is signed with it.'
            ),
            verify=matches_published_dkim(conventions.DKIM_K8S, key='tls.key'),
        ),
        SealedRecord(
            member='grafana-client',
            register='Grafana OIDC client',
            title="Grafana's client identifier and secret",
            console=(
                'The legacy cluster holds them: the Secret prometheus-grafana-oauth in\n'
                '  mon, which the legacy Grafana signs in through the portal with. Both\n'
                '  piped straight from it as its data, so neither touches a file or a\n'
                '  terminal:\n'
                f'    {LEGACY_KUBECTL} \\\n'
                '      -n mon get secret prometheus-grafana-oauth \\\n'
                "      -o jsonpath='{.data}' | credentials derived grafana-client record\n"
                "  Once, from main, before the merge that configures Grafana's sign-in.\n"
                '  Data that is not both keys, or a key that decodes to nothing, is\n'
                '  refused before anything is sealed.'
            ),
            fields=(Field('data', 'data', "the Secret's data in the JSON kubectl prints", multiline=True),),
            sealed=conventions.sealed.GRAFANA_CLIENT,
            made='carried from the legacy cluster, where the legacy Grafana signs in as the same client',
            taken='piped in',
            rotation=(
                "Rotating it is a new secret in the portal's registration of the client, and this command again "
                'with --data-file naming a file of the same JSON the pipe carries: each data key to its new value '
                'in base64.'
            ),
            unpack=secret_data('data'),
        ),
        SealedRecord(
            member='runner-registration',
            register='GitHub token (runners)',
            title="the runners' registration token",
            console=(
                'A fine-grained personal access token, by which GitHub registers the\n'
                "  neighboring project's runners. github.com → Settings → Developer\n"
                '  settings → Personal access tokens → Fine-grained tokens → Generate new\n'
                '  token.\n'
                f'  Resource owner: {conventions.forge.ACCOUNT.login}.\n'
                '  Expiration: No expiration.\n'
                "  Repository access: Only select repositories, the neighboring project's\n"
                '  alone.\n'
                '  Repository permissions: Administration, read and write, and no other\n'
                '  beside the Metadata that GitHub adds.\n'
                '  The token is shown once. It is piped in, or put in a file outside the\n'
                '  checkout that --token-file names and that is deleted afterward; it is\n'
                '  never typed at a terminal, which would echo it.\n'
                '  A classic token is refused, since it reaches every repository of the\n'
                '  account (credentials.md §3).\n'
                '  The first token and each replacement are made so, and recorded from\n'
                '  main. Once the ciphertext of a replacement is deployed, the pod of the\n'
                '  listener is deleted, which starts it on the new token, and then the\n'
                '  superseded token is deleted on the page it was made on.'
            ),
            fields=(Field('token', 'github_token', 'the personal access token', multiline=True),),
            sealed=conventions.sealed.RUNNER_REGISTRATION,
            made="made on the account's page",
            taken='piped in',
            rotation=(
                "Rotating it is a new token on the account's page and this command again. Once the new ciphertext is "
                "deployed and the listener's pod has been deleted, which starts it on the new token, the superseded "
                'one is deleted on that page.'
            ),
            verify=is_a_fine_grained_token('github_token'),
        ),
    )
}


@dataclass(frozen=True)
class SealedDraw:
    """One §3 row this system draws, whose only delivery is a value sealed to the cluster.

    Nothing outside makes it and nobody types it: `generate` draws it in the
    form its consumer takes and seals it, written where the stack its sealed
    value names reads it. It is never read back; a lost one costs a fresh
    draw, which is also how it is rotated. Where the consumer keeps it once
    the Secret has handed it over is the row's `kept`.
    """

    #: The verb that draws and seals it: `credentials derived <member> generate`.
    verb: ClassVar[str] = 'generate'

    #: The row name, which is also the name this row carries in the slot map.
    member: str
    #: The §3 "Credential" cell, verbatim.
    register: str
    title: str
    #: How the value is drawn, for the command's help.
    drawn: str
    sealed: conventions.sealed.SealedValue
    #: Draws a fresh value, by data key of `sealed`.
    draw: Callable[[], Mapping[str, str]]
    #: Where the consumer keeps the value beyond the Secret, for the
    #: command's help: what a leak has to be judged against.
    kept: str


def qbittorrent_api_key() -> dict[str, str]:
    """A fresh qBittorrent API key, by the data key it is sealed under, in the form the server takes."""
    (key,) = conventions.sealed.QBITTORRENT_API_KEY.keys
    alphabet = conventions.sealed.QBITTORRENT_API_KEY_ALPHABET
    drawn = ''.join(secrets.choice(alphabet) for _ in range(conventions.sealed.QBITTORRENT_API_KEY_LENGTH))
    return {key: f'{conventions.sealed.QBITTORRENT_API_KEY_PREFIX}{drawn}'}


#: The rows drawn here whose delivery is a seal alone, by member.
SEALED_DRAWS: dict[str, SealedDraw] = {
    draw.member: draw
    for draw in (
        SealedDraw(
            member='qbittorrent-api-key',
            register='qbittorrent API key',
            title="qBittorrent's API key",
            drawn=(
                f'drawn with `secrets`: {conventions.sealed.QBITTORRENT_API_KEY_PREFIX} and '
                f'{conventions.sealed.QBITTORRENT_API_KEY_LENGTH} characters of the alphabet the server draws its own '
                'keys from'
            ),
            sealed=conventions.sealed.QBITTORRENT_API_KEY,
            draw=qbittorrent_api_key,
            kept="The server holds it in the clear in its profile, and so in the profile's backups.",
        ),
    )
}


def generate_sealed(draw: SealedDraw, *, sealer: sealing.Sealer) -> None:
    """Find the stack that declares the row, then draw the value and seal it into it.

    The declaring stack is found first (`sealing.Sealer.stack`), so a machine
    that could not write the ciphertext refuses before anything is drawn. The
    run holds the value in this process, on `kubeseal`'s standard input and
    as ciphertext the cluster alone opens. Its consumer may keep it further,
    as the row's `kept` says: qBittorrent's server holds its key in the clear
    in its profile, and so in the profile's backups.
    """
    _ = sealer.stack(draw.sealed)
    log.info('drawing %s', draw.title)
    sealer.deliver(draw.sealed, draw.draw())


def record_sealed(
    record: SealedRecord,
    *,
    sealer: sealing.Sealer,
    given: Mapping[str, str | None] | None = None,
    prompt: Prompt = input,
) -> None:
    """Find the stack that declares the row, print the console steps, collect the values, check them, seal them into it.

    The declaring stack is found first (`sealing.Sealer.stack`) -- opened
    under its own passphrase in the backend it keeps its state in, and held
    to exist -- before the steps are printed or any value is asked for, so a
    machine that could not write the ciphertext refuses before the operator
    makes or pipes in the value.
    """
    _ = sealer.stack(record.sealed)
    log.warning('%s is neither minted nor derived; it comes from here:', record.title)
    for line in record.console.splitlines():
        log.warning('  %s', line)
    values = _collect(record.title, record.fields, given, prompt)
    data = {field.key: value for field, value in values.items()}
    if record.unpack is not None:
        data = record.unpack(data)
    if record.verify is not None:
        record.verify(data)
    sealer.deliver(record.sealed, data)


def borrow(device: Device, *, stack: pulumi_config.Stack) -> str:
    """One row's single secret, read back out of the stack that holds it.

    The other direction of `deliver`, for the one thing a row here is used for
    besides being read by its stack: every `credentials` command that pushes a
    GitHub secret — `derived sync`, `derived drill-age-identity generate`, and
    the mints that push their own carriers — authenticates to the forge as the
    GitHub admin token before it pushes anything (`github_secrets.py`), and the
    token's home is this stack's committed configuration like any other
    provider credential.

    Restricted to a single-secret row, because a caller that authenticates with
    one wants *the* credential and not a bag: a row with two would have to say
    which, and none of the rows that has two is read back at all.

    A stack that has no such key is the mid-crossing state — a checkout whose
    stack file predates the row — so the refusal names the command that fills
    it rather than passing `pulumi`'s own message on, which says to set the key
    by hand. That refusal is only for a stack that answers that the key is
    absent; every other refusal of the read travels unchanged (`_read_back`).
    """
    secrets = [field for field in device.fields if field.secret]
    if len(secrets) != 1:
        raise kdbx.KdbxError(
            f'{device.title} is {len(secrets)} secrets, so there is no single value to authenticate with'
        )
    return _read_back(device, secrets[0].key, stack=stack)


def _read_back(device: Device, key: str, *, stack: pulumi_config.Stack) -> str:
    """One field of a row read back out of the stack that holds it, as `borrow` and `seal` read theirs.

    Refused as missing only where the stack answers that the value is
    not there: a key it does not hold -- or a stack neither the backend nor the
    checkout holds a configuration for -- or a key that decrypts to nothing. A
    backend that holds no such stack while the checkout holds its committed
    file has said nothing about that file, and is not that answer. A machine
    that cannot open the stack *at all* -- no passphrase for it, no backend to
    reach it in, a backend that opens no connection within the connect timeout
    or gives no answer within the runner's bound -- is a different state with a
    different answer, and its refusal travels unchanged, with nothing asked
    after it.

    Every other refusal of the read that is not the stack's answer that the
    key is absent travels unchanged too, after one more question: a state
    backend whose name resolves nowhere or that refuses the connection, a
    passphrase that does not decrypt what is there. Each says in its own
    words what is wrong, and dressed up as a missing record it would send the
    operator to re-record a value that is in fact present. So a refused read
    is asked about once more, of the stack itself (`Stack.has`), which
    decrypts nothing. Where the backend cannot be reached, that question is
    refused as well, and it is still the read's refusal that travels,
    unchanged, since it is the one that names the command the caller made.
    """
    try:
        value = stack.get(key).strip()
    except pulumi_config.MachineRefused:
        # Not this row's problem and not this row's answer: the machine cannot
        # open that stack at all, and the refusal already says what to run.
        raise
    except pulumi_config.SlotRefused as exc:
        log.info(
            'reading %s from the %s stack was refused; asking the state backend whether the stack holds it',
            key,
            device.stack,
        )
        if not _answered_absent(stack, key):
            raise
        raise pulumi_config.SlotRefused(
            f"{device.title} is not in the {device.stack} stack's configuration: "
            f'`credentials derived {device.member} record` is what puts it there ({exc})'
        ) from exc
    if not value:
        raise pulumi_config.SlotRefused(
            f'{device.title} decrypts to an empty value in the {device.stack} stack; '
            f're-run `credentials derived {device.member} record`'
        )
    return value


def _answered_absent(stack: pulumi_config.Stack, key: str) -> bool:
    """Whether `stack` answers that it holds no `key`: False where it holds one, and where it does not answer."""
    try:
        return not stack.has(key)
    except pulumi_config.SlotRefused:
        return False


__all__ = (
    'BGP',
    'CLASSIC_TOKEN_PREFIX',
    'DEVICES',
    'FINE_GRAINED_TOKEN',
    'GITHUB_ADMIN',
    'SEALED_DRAWS',
    'SEALED_RECORDS',
    'STDIN',
    'WEBHOOK_ID',
    'Device',
    'Field',
    'SealedDraw',
    'SealedRecord',
    'announce',
    'borrow',
    'deliver',
    'generate_sealed',
    'is_a_fine_grained_token',
    'is_a_webhook_id',
    'matches_published_dkim',
    'qbittorrent_api_key',
    'record_sealed',
    'seal',
    'secret_data',
)
