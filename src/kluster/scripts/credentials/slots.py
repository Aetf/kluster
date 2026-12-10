"""The slot map: every §3 credential a channel holds, where its value comes from, and every slot it lands in.

`docs/credentials.md` §3 is the register's human-readable half -- a table of
credentials, each naming the channel its consumer reads. This is the same table
in machine-readable form, and the two are held equal by a test that reads the
document: a §3 row with no entry here, unless its Slot is `none` (`NO_CHANNEL`),
or an entry naming a credential §3 does not, fails there rather than in an
operator's head.

**A row is a credential, a source and a set of targets.** The targets are the
closed set of storage channels §1 rule 6 names. A channel a program reads is a
dataclass of its own, and three of that set collapse into one there: a CI
Environment secret, an ops-repository secret and the `kluster` repository
secret are all a `Slot` in `github_secrets.py`, differing in which repository
they sit in and whether they name an Environment. The channels nothing here
reads, only prints, are one dataclass, `Recorded`, under the term §3 names each
by.

**Every value comes from one of five places**, which is the row's source class.
Four of them hold a value that can be obtained again, and `derived sync` copies
those into their slots -- the GitHub secrets, and the Pulumi config secrets of
every such row whose value nobody types in; the remaining one is born into its
slot and is no business of that command:

-   **derived** -- obtainable again from the kit alone, with no provider
    involved. Most such rows are an escrow label (§2.2): the value is
    recovered with the recovery key and pushed, so a first fill and a re-fill
    are the same command and neither rotates anything. The state-backend
    client bundle is the one that is *issued* rather than recovered -- the CA
    is escrowed, the leaf under it is generated at issuance and kept nowhere
    -- so a re-fill there hands CI a certificate it did not have before.
-   **minted** -- created by the run that delivers it: a provider mint by the
    row's own `credentials derived <row> mint`, a key the row's own `generate`
    draws and delivers without escrowing (the drill age identity, the
    appliance's SSH host key), a key the row's own `issue` issues under the
    escrowed CA (the appliance's server key), or a secret a program generates
    for its own resource. The value is disclosed once, to the code that made
    it, so this map cannot re-push one -- obtaining it again means minting
    again, which is a rotation. Such a row names its producer instead of
    pretending it can be filled from here.
-   **state-read** -- generated inside a Pulumi program, and read back out of
    the stack it belongs to. Not derivable and not re-mintable: the value
    exists because a stack ran. What separates this from *minted* is whether
    anything has to read the value again: a credential whose every slot the
    creating run fills is minted, and one that a second consumer needs a copy
    of is read back out of state. The second consumer is a workflow, which
    takes the copy as a GitHub secret, or another stack that cannot read the
    first one's secrets -- the kubeconfig, which `k8s-base` and `apps` take as
    a config secret of their own because `physical` is encrypted under a
    passphrase they do not hold. The kubeconfig has a third, the workstation's
    `kubectl`, which reads a file rather than a stack, and takes its copy as
    the one workstation slot outside `.credentials/`.
-   **manual** -- a value this system does not produce. Some are pasted from a
    console (the Home Assistant webhook, whose slot is its only storage), some
    are made by hand and delivered by a command of their own (`devices.py`) --
    in the console that checks them for the UniFi key, the ZeroTier Central
    token, the GitHub admin token and alertmanager's webhook, and drawn by the
    operator for the AdGuard login and the gateway's BGP session password,
    which no console makes -- one is carried from the legacy cluster, piped
    from the Secret it was generated into (the mail relay's DKIM key), and some
    are installed by another tracker's automation entirely (the UDM and libvirt
    SSH identities, §3).
-   **decided** -- not a credential at all, but a constant this repository
    holds in `conventions` that a continuous-integration job needs beside one.
    There is one: the overlay network's id, which a workflow can only pass as a
    secret (rfc-002 §11).

**A target has to be an address, not an intention.** Where §3 names a channel
that nothing has given a name yet -- an Environment secret no workflow reads, a
sealed value no stack declares -- the row records that in `pending`
rather than inventing a name a future workflow would have to guess right. A
reason is filed **under the channel it is about**, in the same vocabulary §3's
Slot column is written in, so a cell that marks one channel `pending` is held
against the reason for *that* channel rather than against any reason the row
happens to carry. `derived ls` prints each reason; `derived sync` passes over a
row with no slot it fills -- no GitHub secret, no config secret
`Row.config_sinks` names, and no workstation slot `Row.workstation_sinks`
names -- naming what it waits on unless the row is minted -- a
minted row is outside `sync`'s scope and is passed over silently -- and
`derived sync --only <row>` refuses either by name.

**An unbuilt row announces itself, differently per layer.** A seed row with no
implementation is a command that refuses by name. A derived row whose producer
does not exist has no subcommand at all: its source is marked `unbuilt`, which
`derived ls` prints, and `derived sync --only <row>` refuses it by name as it
refuses every minted row.

Pushing is resolve, push, verify, every run, and it retires nothing. One row
issues rather than copies -- the client bundle, whose leaf key exists only in
the run that made it -- and that is still not the *minted* class above: this
PKI revokes nothing, the appliance authenticates the CA rather than a
particular leaf, and so the certificate CI was holding keeps working until it
expires. Nothing is disclosed once and nothing is revoked, and the run after
this one issues another. The verification is what the channel allows -- a
GitHub secret is never readable again once written, so what is checked is that
the name is in the listing and its timestamp moved (`github_secrets.py`).
"""

from __future__ import annotations

import getpass
import logging
import stat
from abc import ABC, abstractmethod
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar, Literal, get_args
from urllib.parse import urlsplit

from pulumi.runtime import rpc

from kluster.lib import workstation as lib_workstation
from kluster.lib.pulumi_cli import Runner
from kluster.lib.state_backend import settings as appliance_settings

from ... import conventions
from ...lib import config, stack_environment
from ..state_backend import config as appliance
from . import derived, devices, escrow, pki, pulumi_config, workstation
from .github_secrets import Forge, Slot
from .pulumi_config import SlotRefused

log = logging.getLogger(__name__)

#: The Environments `physical`'s jobs run in: the ungated plan, beside the `up`
#: of a plan that changes no resource, and the gated apply of a resource
#: change, the only two that take protected branches alone (ci.md §3). They are
#: the cell of the partition a pull request cannot reach, which is why
#: `physical`'s own passphrase goes into these and nowhere else, and the stack
#: passphrase into every Environment but these (rfc-005 §5.1).
PHYSICAL_ENVIRONMENTS = ('physical-plan', 'physical')

#: The Environments whose jobs join ZeroTier, grouped by the stack whose
#: identity they join with (physical/gateway.md §2.1). `k8s-base` and `apps` join nothing: the
#: LAN-touching work is the AdGuard rewrites, which `dns` applies.
ZEROTIER_PHYSICAL = PHYSICAL_ENVIRONMENTS
ZEROTIER_DNS = ('dns',)

#: The secret a job's passphrase is read from, in every Environment: a job
#: names this one secret whichever stack it runs, and which passphrase it
#: holds is decided by the Environment the job names -- `physical`'s own in
#: `PHYSICAL_ENVIRONMENTS`, the stack passphrase in every other. The rows
#: below fill the two halves, and no Environment is in both.
PASSPHRASE_SECRET = 'PULUMI_CONFIG_PASSPHRASE'

#: The four secrets that carry one state-backend client bundle: the connection
#: string, and the three files it authenticates with. They are **file contents
#: rather than variables a job reads** -- `.github/actions/state-backend` writes
#: each of them into the checkout's `.credentials/state-backend/` slot, and
#: `mise.toml` then resolves `PULUMI_BACKEND_URL` and the three `PGSSL*`
#: variables out of those files exactly as it does on a workstation. So the
#: names below are carriers, and no job has an environment of its own.
BACKEND_URL = 'PULUMI_BACKEND_URL'
BACKEND_CA = 'PULUMI_BACKEND_CA'
BACKEND_CERT = 'PULUMI_BACKEND_CERT'
BACKEND_KEY = 'PULUMI_BACKEND_KEY'

PHYSICAL_STACK = derived.PHYSICAL_STACK
DNS_STACK = derived.ZONES_STACK
K8S_BASE_STACK = conventions.STACK_NAMES.k8s_base
APPS_STACK = conventions.STACK_NAMES.apps
STATE_BACKEND_STACK = derived.STATE_BACKEND_STACK

#: The register's one row for every certificate the state-backend CA issues,
#: which two rows of the map implement: the client bundle CI holds, and the
#: `upkeep` bundle sealed to the cluster.
CERTIFICATES = 'State-backend certificates (server, `ci`, `operator`, `upkeep`)'

#: Where the `k8s-base` and `apps` programs read the cluster-admin kubeconfig,
#: and therefore the key `sync` copies it under. Bare, in this project's
#: namespace, for the reason the zones token's key is (`conventions.CLOUDFLARE_API_TOKEN`).
#: Stated here rather than imported from `kluster.lib.k8s`, which would drag the
#: Kubernetes SDK into `credentials --help`; a test holds the two equal, so a
#: key renamed in the programs alone fails there rather than leaving the copy in
#: a slot nothing reads.
KUBECONFIG_KEY = 'kubeconfig'

#: The secret the ops repository's weekly drift trigger reads the trigger App's
#: private key from (ci.md §3) -- a workflow designed and not built
#: (`kluster-ops#57`); the secret is pushed ahead of it. A repository secret of `kluster-ops` rather
#: than an Environment one: the job belongs to no stack, and the key's whole
#: power is to start runs on the deployment repository. The name is a contract
#: with a workflow in another repository, so it is a constant here and is
#: renamed only together with that workflow.
TRIGGER_APP_KEY = 'TRIGGER_APP_PRIVATE_KEY'

#: The secret the dispatch App's private key is read from, and an installation
#: token minted from for the length of one run. `sdk-regenerate.yml` reads it
#: to push a regeneration onto a renovate branch of `kluster` as the App, so
#: that the pushed head's runs start on their own; and the `alert` job every
#: workflow on `main` but `deploy.yml` ends in hands it to the alert producer
#: (`alert.yml`; ci.md §3), which posts alerts to `kluster-ops`. The App
#: is installed on both repositories (`conventions.forge`, `Repository.apps`),
#: and each mint is scoped to the one its run pushes to. A repository secret of
#: `kluster` rather than an Environment one: none of those jobs belongs to a
#: stack.
#: Its exposure is the fence's (cluster/architecture.md §4.3): any same-repo
#: branch can read it, previews included, and what that buys is a token that
#: can write non-workflow files onto `kluster`'s unprotected branches and onto
#: any branch of `kluster-ops` (a private repository has no branch protection
#: on this plan), and post alerts to the latter, and nothing else: no workflow
#: file in either, since the App holds no `workflows` permission. The name is a
#: contract with every workflow that names it, so it is a constant here and is
#: renamed only together with them.
DISPATCH_APP_KEY = 'DISPATCH_APP_PRIVATE_KEY'

#: The secret the ops repository's dispatch handler reads the Home Assistant
#: webhook URL from and posts every alert to (cluster/architecture.md §4.3).
#: A repository secret of `kluster-ops`, no prefix -- the handler names no
#: Environment, and the prefix rule is for Environment secrets -- and the
#: value's whole power is one phone push. A contract with that workflow, so a
#: constant here, renamed only together with it.
HA_WEBHOOK_URL = 'HA_WEBHOOK_URL'


# --------------------------------------------------------------------------
# The channels: §1 rule 6's closed set, a type for each one a program reads and `Recorded` for the rest.
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class PulumiConfig:
    """A key in `Pulumi.<stack>.yaml`, committed -- the provider-credential channel.

    The encrypted half of that file and nothing else. Rule 6's closed set names
    the Pulumi config **secret** and no plain committed key, so a value the file
    may carry in the clear is not a delivery this map records: an identifier
    that names an account rather than authenticating to it is a constant in
    `conventions`.
    """

    stack: str
    key: str

    def __str__(self) -> str:
        return f'Pulumi config secret {self.stack}: {self.key}'


@dataclass(frozen=True)
class SealedSecret:
    """A value sealed to the cluster: `kubeseal` ciphertext in the clear in the declaring stack's configuration.

    The in-cluster channel (§1 rule 6, rfc-007 §6.2). The address is the row
    of `conventions.sealed` the value is, which names the Secret it becomes
    and the stack that declares it, and from which the configuration path
    follows, so the command that seals it and the program that reads it name
    one place. Written by the command that obtains the value, in the same
    run, or by the row's `seal` from where the value is already held: the
    configuration a value recorded before there was a cluster sits in, or the
    escrow (`sealing.py`). Never by `sync`: a seal is fresh ciphertext every
    time, so it is a delivery and not a copy.
    """

    #: The sealed value, by its row of the census; named as every other
    #: channel's description is.
    what: conventions.sealed.SealedValue

    def __str__(self) -> str:
        value = self.what
        return (
            f'SealedSecret: {value.namespace}/{value.name}, sealed {value.scope.value}, '
            f'in {value.stack} at {", ".join(value.path(key) for key in value.keys)}'
        )


#: The channels a row records and no program here reads, each by the term §3's
#: Slot column names it with:
#:
#: -   `Pulumi state` -- a value in a stack's state, the home of what a program
#:     generates rather than what it needs to start (§1 rule 6). Every stack's
#:     state is in the appliance's backend and never in git, but that of a
#:     stack whose state is committed (framework/pulumi.md §3.3):
#:     `state-backend`'s checkpoint is a file of this repository, its secrets
#:     ciphertext under the operator passphrase, which gives them the exposure
#:     committed configuration has (rfc-006 §3.3).
#: -   `escrow` -- a committed age ciphertext under `escrow/<label>/` (§2.2): a
#:     recovery copy rather than a delivery, since nothing reads it at runtime
#:     and opening one needs the recovery key that exists only in the kit.
#: -   `on-box` -- onto the appliance's box, embedded in the Ignition it boots
#:     with.
#: -   `desktop secret store` -- under one key, the channel of a value the
#:     operator hands a run through the acquisition chain
#:     (`kluster.lib.acquisition`, credentials.md §2) rather than one a
#:     `mise.toml` template reads, since a template can open no store. The
#:     workstation slot beside it is the chain's file layer, where the value
#:     goes on a machine with no store.
#: -   `device secret` -- a file on the gateway device, beside its nspawn units
#:     (physical/gateway.md §1): the second channel of every row whose consumer
#:     is the device itself. Such a secret travels in the `physical` stack's
#:     configuration, which the row names first, and the provider that owns the
#:     device writes it from there; a reader of the register asking where the
#:     value sits is owed the file on the device as much as the ciphertext in
#:     git.
#: -   `controller key Secret` -- a sealing key in the sealed-secrets
#:     controller's own namespace, which the controller reads at its start,
#:     written through the API server by the sealing key's `restore` and by
#:     no stack, since a stack would hold the key where every pull request's
#:     preview opens it (`sealing.Cluster`).
#: -   `SealedSecret` -- a SealedSecret a component writes itself, carrying a
#:     value it generates in the template of the Secret it seals beside a
#:     sealed value, rather than one a seal writes from the stack's
#:     configuration (`SealedSecret`, which a seal command fills).
RecordedTerm = Literal[
    'Pulumi state', 'escrow', 'on-box', 'desktop secret store', 'device secret', 'controller key Secret', 'SealedSecret'
]

#: The terms whose place follows straight after them, a stack or a directory,
#: as the listing prints them; the others set it off with a colon.
_SPACE_JOINED: frozenset[RecordedTerm] = frozenset({'Pulumi state', 'escrow'})


@dataclass(frozen=True)
class Recorded:
    """A channel this map records and no command here fills or reads: `derived ls` prints it, and that is all.

    A program reads the other channels -- `sync` fills a GitHub secret, a
    config secret and the kubeconfig's workstation slot, and a seal writes a
    `SealedSecret` -- so each of those is a type a reader can branch on. These
    are written by whatever produces the value, or by nothing at runtime, and
    what the map owes a reader of the register is where the value sits, said
    in §3's own term (`RecordedTerm`).
    """

    term: RecordedTerm
    #: The place within the channel -- a stack and its value, a directory, a
    #: file -- as the listing prints it.
    what: str

    def __str__(self) -> str:
        return f'{self.term} {self.what}' if self.term in _SPACE_JOINED else f'{self.term}: {self.what}'


#: Everything a row may be delivered into. `Slot` is the GitHub one; `sync`
#: fills it, and the `PulumiConfig` targets that `Row.config_sinks` names.
Channel = Slot | PulumiConfig | SealedSecret | escrow.WorkstationSlot | Recorded


#: How §3's "Slot" column names each channel a program reads: the fixed term an
#: entry in that cell begins with, whatever qualifier follows it. A `Recorded`
#: channel carries its term instead. The column is the register's half of this
#: map -- a reader learns from it where a credential lands -- so a vocabulary is
#: what lets a test hold the two equal row by row instead of trusting prose to
#: keep up (`tests/test_slots.py`).
_TERMS: Mapping[type[Channel], str] = {
    PulumiConfig: 'Pulumi config secret',
    SealedSecret: 'SealedSecret',
    escrow.WorkstationSlot: 'workstation slot',
}

#: `Slot` is four terms rather than one, keyed by repository and by whether an
#: Environment is named: rule 6 counts a CI Environment secret, an
#: ops-repository secret and a `kluster` repository secret as separate channels,
#: and this module carries all of them as one dataclass (`github_secrets.py`).
_GITHUB_TERMS: Mapping[tuple[str, bool], str] = {
    (conventions.forge.DEPLOYMENT.full_name, True): 'CI env',
    (conventions.forge.DEPLOYMENT.full_name, False): '`kluster` repository secret',
    (conventions.forge.OPS.full_name, True): 'ops-repo Environment',
    (conventions.forge.OPS.full_name, False): 'ops-repo secret',
}

#: How §3's Slot column says a credential has no channel at all: a value
#: carried by hand into a place that is no slot, and deleted by a later step,
#: which this map has nothing to deliver for. Not a channel, so it is no term
#: of the vocabulary below, and such a credential has no row here; the cell
#: names what holds it in parentheses after the word.
NO_CHANNEL = 'none'

#: The whole vocabulary, which is what a cell may be written in. No term is a
#: prefix of another, so the entry a cell begins with identifies its channel.
REGISTER_COLUMNS: frozenset[str] = (
    frozenset(_TERMS.values()) | frozenset(get_args(RecordedTerm)) | frozenset(_GITHUB_TERMS.values())
)


def register_column(channel: Channel) -> str:
    """The term §3's Slot column names this channel with.

    A channel the column cannot say is refused by name rather than answered
    with something unparseable: adding one to rule 6's closed set is adding a
    way the register can describe a delivery, and the column has to be able to
    say it.

    The two halves fail differently because they can. `Channel` is a closed
    union a test pins against the terms, so a type with no term is caught there
    and cannot reach a caller. A repository is data: a sink may name any string,
    and one the forge census does not declare is a secret pushed nowhere a job
    can see -- caught here, at the row that names it, rather than as a lookup
    whose message is a tuple.
    """
    if isinstance(channel, Slot):
        term = _GITHUB_TERMS.get((channel.repository, channel.environment is not None))
        if term is None:
            declared = sorted({repository for repository, _ in _GITHUB_TERMS})
            raise SlotRefused(
                f'{channel.repository} is no repository of this installation, so §3 has no term for a secret '
                f'in it; the forge census declares {", ".join(declared)}'
            )
        return term
    if isinstance(channel, Recorded):
        return channel.term
    return _TERMS[type(channel)]


# --------------------------------------------------------------------------
# The sources: where a push obtains the value, if it can obtain it at all.
# --------------------------------------------------------------------------


def _no_environment() -> pulumi_config.BackendEnvironment:
    """The default: nothing recovered, for a run that reads no state."""
    return pulumi_config.BackendEnvironment()


@dataclass
class Context:
    """What a push may reach for, each part opened only when a row needs it.

    Everything here is lazy on purpose: pushing the one manual row asks for no
    kit, recovering an escrowed row reads no stack, and copying a row whose
    every slot is a Pulumi config secret reads no admin token.

    **A backend that did not answer within the runner's bound is asked
    nothing more in the same command.** Once a run against it has been
    stopped there (`pulumi_config.BackendTimedOut`), every later run a stack
    opened here would start against it is refused with that refusal and
    never started, so a command that reaches the backend for many rows waits
    out the bound once. A backend is told apart by the URL a run is started
    with.
    """

    #: The forge's secret store, as the GitHub admin token, for a row with a
    #: GitHub slot. Called at most once.
    open_forge: Callable[[], Forge]
    #: The kit's escrow, for a derived row. Called at most once.
    open_vault: Callable[[], escrow.Vault]
    #: The backend URL and the stack passphrase, for a state read.
    open_environment: Callable[[], pulumi_config.BackendEnvironment] = _no_environment
    #: The checkout holding `Pulumi.yaml`; a state read runs `pulumi` there.
    project: Path = field(default_factory=pulumi_config.project_dir)
    #: How that `pulumi` is invoked. A seam, so a state read is testable
    #: without a backend, exactly as the config slot's is.
    runner: Runner = pulumi_config.run_pulumi
    #: How a manual row asks. `getpass`, so a typed value never echoes.
    ask: Callable[[str], str] = getpass.getpass
    _forge: Forge | None = field(default=None, init=False, repr=False, compare=False)
    _vault: escrow.Vault | None = field(default=None, init=False, repr=False, compare=False)
    _environment: pulumi_config.BackendEnvironment | None = field(default=None, init=False, repr=False, compare=False)
    #: The first refusal at the bound of each backend that gave one, keyed by
    #: the URL in the environment its run was started with, which is the
    #: caller's own where the stack names none and keeps the caller's; None
    #: for a run started with none, against the backend the CLI's own login
    #: names.
    _timed_out: dict[str | None, pulumi_config.BackendTimedOut] = field(
        default_factory=dict[str | None, pulumi_config.BackendTimedOut], init=False, repr=False, compare=False
    )

    @property
    def forge(self) -> Forge:
        if self._forge is None:
            self._forge = self.open_forge()
        return self._forge

    @property
    def vault(self) -> escrow.Vault:
        if self._vault is None:
            self._vault = self.open_vault()
        return self._vault

    @property
    def environment(self) -> pulumi_config.BackendEnvironment:
        """What a `pulumi` run needs here, opened at most once.

        Every stack opened here (`stack`) runs `pulumi` with it, whatever it
        was opened for. Today that is a state read, a copy into a stack's
        configuration, and the admin token's read wherever the forge is opened
        through `stack` (`cli._sync_context`). The client bundle takes the appliance's address out of the backend
        URL, because the one place a workstation records which box it talks to
        is the URL beside its own certificates.
        """
        if self._environment is None:
            self._environment = self.open_environment()
        return self._environment

    def stack(self, name: str) -> pulumi_config.Stack:
        # The environment goes in whole and the stack picks its own passphrase
        # out of it by name (`pulumi_config.Stack`), so a row delivered to a
        # stack encrypted apart from the others cannot be run under the wrong
        # one from here.
        return pulumi_config.Stack(name=name, directory=self.project, environment=self.environment, run=self._run)

    def _run(self, args: Sequence[str], *, cwd: Path, env: Mapping[str, str], stdin: str | None) -> str:
        """One `pulumi` run through `runner`, refused unstarted where its backend did not answer an earlier one."""
        backend = env.get(pulumi_config.BACKEND_URL_ENV)
        earlier = self._timed_out.get(backend)
        if earlier is not None:
            log.info(
                'not starting `pulumi %s`: its backend did not answer a run earlier in this command', ' '.join(args)
            )
            raise pulumi_config.BackendTimedOut(str(earlier)) from earlier
        try:
            return self.runner(args, cwd=cwd, env=env, stdin=stdin)
        except pulumi_config.BackendTimedOut as exc:
            self._timed_out[backend] = exc
            raise


class Source(ABC):
    """Where one row's value comes from, and what to call that in a listing.

    A source answers in **parts**, keyed by the name of the secret each part
    fills, because a row is not always one value: the client bundle is a
    certificate, the key that opens it and the string that names them, and all
    three come out of a single issuance (`Issued`). Every other source is one
    value in every slot, which `SingleValue` says once instead of in each class
    -- and saying it there is what keeps the two kinds one type, so a row's
    source is a `Source` rather than a union a caller has to take apart.
    """

    #: One word for `derived ls`: derived, minted, state-read, manual, decided.
    kind: ClassVar[str]

    @abstractmethod
    def describe(self) -> str:
        """The origin in the operator's words, printed beside the row."""

    @abstractmethod
    def parts(self, context: Context, into: Collection[str]) -> Mapping[str, str]:
        """What the named secrets receive, or `SlotRefused` naming what stands in the way.

        A source may answer with more than it was asked for; what it may not do
        is answer with less, which `Row.resolve` refuses by name -- there, where
        the sink that asked is known.
        """


class SingleValue(Source):
    """A source that is one credential, fanned out into every slot that needs a copy.

    All but one of them. Obtaining the value once and copying it is what makes
    a rotation one command rather than one per Environment, and it is why the
    slots a row fills are no business of the source that produces it.
    """

    @abstractmethod
    def value(self, context: Context) -> str:
        """The value itself, or `SlotRefused` naming what stands in the way."""

    def parts(self, context: Context, into: Collection[str]) -> Mapping[str, str]:
        return dict.fromkeys(into, self.value(context))


@dataclass(frozen=True)
class Derived(SingleValue):
    """An escrowed secret (§2.2), recovered with the kit's recovery key.

    Re-running a push is not a rotation: the plaintext is whatever generation
    the registry currently holds, and producing a new one is the row's own
    `generate` or `record`, which this map deliberately cannot do.
    """

    kind: ClassVar[str] = 'derived'

    label: str

    def describe(self) -> str:
        return f'escrow label `{self.label}`, recovered with the kit'

    def value(self, context: Context) -> str:
        return context.vault.recover(self.label)


def _appliance_address(context: Context) -> str:
    """Which state-backend box a certificate is being issued for.

    Read off this workstation's own bundle rather than asked for. The address
    is a fact of the appliance, the URL beside the operator certificates is
    where a workstation already records it, and a typed-in one is a way to hand
    CI a certificate for a box that is not the one anybody is using.
    """
    url = context.environment.url
    if not url:
        raise SlotRefused(
            'this workstation has no client bundle, so which appliance to issue for is unknown; '
            '`state-backend bundle operator --address <ip>` writes one'
        )
    address = urlsplit(url).hostname
    if address is None:
        raise SlotRefused(f"the connection string beside this workstation's bundle names no host: {url!r}")
    return address


@dataclass(frozen=True)
class Issued(Source):
    """A client bundle issued under the escrowed CA: one credential, four secrets.

    Derived, because the CA is: `state-backend/ca` opens with the kit's
    recovery key and nothing else, and everything below follows from it without
    a provider being asked anything. What is *not* derived is the leaf -- its
    key is random at issuance and escrowed nowhere (`pki.py`) -- so this cannot
    re-push the certificate CI is holding. It issues another one.

    **That costs nothing, which is why it is allowed to happen on every run.**
    This PKI has no revocation and the appliance authenticates the CA rather
    than a particular leaf, so the predecessor keeps working until it expires
    and no live consumer is broken by a run that replaces it. What the run does
    buy is convergence: after it, the bundle CI holds names the box this
    workstation talks to, whatever the box's address was when it was last
    filled.

    **The four secrets are one credential, which is why they are one row.** A
    certificate and the key that opens it come from a single issuance
    (`pki.py`), so splitting them across rows would let two runs deliver halves
    of two different bundles. Each sink takes the part its own name asks for.
    """

    kind: ClassVar[str] = 'derived'

    #: The Postgres role the certificate authenticates as, which is also the
    #: bundle's name. The appliance's roles are its own (`state_backend`).
    role: str

    def describe(self) -> str:
        return (
            f'issued with the kit from escrow label `{escrow.CA}`; the server half is issued into the '
            f'`{STATE_BACKEND_STACK}` stack by `credentials derived {derived.STATE_BACKEND_SERVER_ROW} issue` and '
            f'the `operator` half by `state-backend bundle operator`, and a push here issues a fresh `{self.role}` '
            f'key, so re-running it replaces the bundle CI holds'
        )

    def parts(self, context: Context, into: Collection[str]) -> Mapping[str, str]:
        """The bundle, keyed by the secret name each part is pushed under.

        The whole of it, whatever was asked for: the four parts are one
        issuance, and a sink naming something that is not one of them is
        refused where the row knows which sink asked (`Row.resolve`).

        Each PEM goes in without its trailing newline, which `gh` trims from
        what it is piped in any case (`github_secrets.Forge.put`), and the
        composite action writes it out with a `printf` that appends one, so
        the file in a runner's slot is byte-identical to the one
        `state-backend bundle` writes on a workstation.
        """
        _ = into
        address = _appliance_address(context)
        log.info(
            'issuing a fresh `%s` certificate for %s; what CI holds now is replaced, and stays valid until it expires',
            self.role,
            address,
        )
        bundle = appliance.client_bundle(
            pki.Authority.from_pem(context.vault.recover(escrow.CA)), name=self.role, address=address
        )
        return {
            BACKEND_URL: bundle.url(),
            BACKEND_CA: bundle.ca_cert.decode().strip(),
            BACKEND_CERT: bundle.cert.decode().strip(),
            BACKEND_KEY: bundle.key.decode().strip(),
        }


@dataclass(frozen=True)
class Minted(SingleValue):
    """Created by the run that delivers it, and disclosed to nothing afterwards.

    Nothing can push one of these later: a minted secret is returned once, to
    the call that created it, and asking again produces a *different*
    credential. So the slot is filled at mint time (§4) and this map's job for
    such a row is to record where that is.
    """

    kind: ClassVar[str] = 'minted'

    #: What mints and delivers it, named in every refusal: a `credentials`
    #: command, or a program -- a stack, or a helper a stack runs -- where the
    #: mint happens inside one.
    command: str
    #: What stands between the register and that producer existing. Empty when
    #: it is built.
    unbuilt: str = ''

    def describe(self) -> str:
        built = '' if not self.unbuilt else f' (unbuilt: {self.unbuilt})'
        return f'minted and delivered by {self.command}{built}'

    def value(self, context: Context) -> str:
        _ = context
        raise SlotRefused(
            f'a minted credential is disclosed only to the call that creates it, so it cannot be pushed from '
            f'here; `{self.command}` mints it and fills its slot in one run'
        )


@dataclass(frozen=True)
class StateRead(SingleValue):
    """A stack output, read back out of the state the kit's passphrase opens.

    The output name is a contract with the producing program, which has to
    export under it. A row names it from `conventions` -- the structure the
    program exports from -- so the two halves are one field; what is left to
    fail at push time is a program that has not been applied, or an apply that
    skipped the resource the export reads.
    """

    kind: ClassVar[str] = 'state-read'

    stack: str
    output: str

    def describe(self) -> str:
        return f'`{self.stack}` stack state, output `{self.output}`'

    def value(self, context: Context) -> str:
        stack = context.stack(self.stack)
        if not stack.exists():
            raise SlotRefused(f'the `{self.stack}` stack has no state, so `{self.output}` does not exist to be pushed')
        outputs = stack.outputs()
        if self.output not in outputs:
            raise SlotRefused(f'the `{self.stack}` stack exports no `{self.output}`')
        # The boundary between a stack's exported state and a secret this
        # pushes: every row read this way exports a string, and an output that
        # stopped being one must refuse rather than be coerced into the four
        # characters `null` or into its own JSON.
        try:
            value = config.text(outputs[self.output], f'the `{self.stack}` stack output `{self.output}`')
        except TypeError as exc:
            raise SlotRefused(str(exc)) from exc
        # A stack output read after a targeted apply can be present, well-typed
        # and meaningless, so being a string is not enough. An apply restricted
        # by `--target` skips the resources outside the set, but the stack's own
        # resource is never outside one: an export whose value comes from a
        # skipped resource is accepted and written to state as the sentinel
        # below, which every reader gets back as an ordinary string
        # (`docs/framework/pulumi.md` §1.4). Without this the sentinel goes into
        # the slot and the push verifies, because the value did arrive.
        if value == rpc.UNKNOWN:
            raise SlotRefused(
                f"the `{self.stack}` stack exports `{self.output}` as Pulumi's unknown sentinel, which is what an "
                f'apply restricted by `--target` leaves behind for an export whose value comes from a resource it '
                f'skipped -- the output is there and is a string, and it stands for nothing yet. Apply `{self.stack}` '
                f'again with no targets, then run this sync again'
            )
        return value


@dataclass(frozen=True)
class Decided(SingleValue):
    """A constant this repository holds, copied into a slot that can only take a secret.

    Not a credential and not a secret, which is why it is its own class rather
    than a `Manual` an operator would be asked to re-type: the value is in
    `conventions`, a checkout is the whole of what it takes to obtain it, and
    nothing about it rotates. It exists for the one such value CI needs beside
    a credential -- the overlay network's id, which a workflow input can only
    be a secret.
    """

    kind: ClassVar[str] = 'decided'

    #: Where the constant lives, spelled as a reader would import it.
    where: str
    constant: str

    def describe(self) -> str:
        return f'`{self.where}`, a decision of this repository'

    def value(self, context: Context) -> str:
        _ = context
        return self.constant


@dataclass(frozen=True)
class Manual(SingleValue):
    """A value from outside this system; nothing here mints or derives it.

    Asked for when the slot is empty, and asked for again only when the operator
    names the row: a full run must not stop to re-type a value that is already
    in place, and a rotation must not be silently skipped.
    """

    kind: ClassVar[str] = 'manual'

    describes: str
    #: Where the operator gets it, printed at the moment they are asked.
    console: str
    #: What takes it from them and delivers it, where anything does. Empty for
    #: a row whose only delivery is this map's own sink.
    command: str = ''
    #: How that command takes it: typed in, or piped in from where it is held
    #: (`devices.SealedRecord.taken`).
    taken: str = 'typed in'

    def describe(self) -> str:
        by = f', delivered by `{self.command}`' if self.command else ''
        return f'{self.taken}: {self.describes}{by}'

    def value(self, context: Context) -> str:
        log.warning('%s is neither minted nor derived; it comes from here:', self.describes)
        for line in self.console.splitlines():
            log.warning('  %s', line)
        secret = context.ask(f'{self.describes}: ').strip()
        if not secret:
            raise SlotRefused(f'{self.describes} is required')
        return secret


# --------------------------------------------------------------------------
# The map itself.
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Row:
    """One line of the map: a §3 credential, its origin, and its slots."""

    #: The §3 "Credential" cell this row implements, verbatim. More than one
    #: row may name the same cell -- one credential can be several secrets, as
    #: the ZeroTier identities are one per joining stack.
    register: str
    source: Source
    targets: tuple[Channel, ...] = ()
    #: The channels §3 names for this row that have no address yet, each under
    #: the term that column names it by (`register_column`), each with what
    #: stands in the way. Empty when every slot the register promises is
    #: written down above. A real mapping, so a row is frozen without being
    #: hashable -- nothing hashes one, and what a push keys by is the `Slot`.
    pending: Mapping[str, str] = field(default_factory=dict[str, str])

    def __post_init__(self) -> None:
        """Hold the reasons against the vocabulary and against this row's own targets.

        Both mistakes are silent otherwise. A reason filed under something §3's
        Slot column cannot say explains a cell no reader can find; a reason
        filed under a channel this row already addresses says a slot is waiting
        on something while the line above it names where the value lands. The
        register interlock (`tests/test_slots.py`) compares the two sets, and it
        can only do that while every key is a term the column uses.
        """
        unknown = sorted(set(self.pending) - REGISTER_COLUMNS)
        if unknown:
            raise SlotRefused(
                f"{self.register}: {', '.join(unknown)} is no channel of §3's Slot column, so a reason filed "
                f'under it explains nothing; the column says {", ".join(sorted(REGISTER_COLUMNS))}'
            )
        addressed = sorted(set(self.pending) & {register_column(target) for target in self.targets})
        if addressed:
            raise SlotRefused(
                f'{self.register}: {", ".join(addressed)} is a channel this row addresses, so it is not '
                'waiting on anything -- a reason there reads as work left to do on a slot that is filled'
            )

    @property
    def sinks(self) -> tuple[Slot, ...]:
        """The GitHub secrets among the targets, which `sync` fills for every row it walks."""
        return tuple(target for target in self.targets if isinstance(target, Slot))

    @property
    def config_sinks(self) -> tuple[PulumiConfig, ...]:
        """The Pulumi config secrets among the targets that `sync` fills, which is not all of them.

        A typed-in row's config secrets are filled by the command that takes
        the value -- `credentials derived <row> record` (`devices.py`), or the
        paste the row's console steps describe -- and a minted row's by its
        mint, which `sync` passes over whole. Every other source is one this
        module obtains on its own, so its config slots are a copy `sync` makes
        like any GitHub one.
        """
        if isinstance(self.source, Manual | Minted):
            return ()
        return tuple(target for target in self.targets if isinstance(target, PulumiConfig))

    @property
    def workstation_sinks(self) -> tuple[escrow.WorkstationSlot, ...]:
        """The workstation slots `sync` writes: the ones outside `.credentials/`, which no command of their own writes.

        Today the kubeconfig's, a third reader of the same value as the two
        stacks' copies, so the run that copies it into their configuration
        writes it here too. A slot in `.credentials/` is its row's own
        command's: a passphrase's `recover`, the bundle's `state-backend
        bundle`.
        """
        return tuple(
            target
            for target in self.targets
            if isinstance(target, escrow.WorkstationSlot) and target.locate is not None
        )

    def resolve(self, context: Context) -> dict[Slot | PulumiConfig | escrow.WorkstationSlot, str]:
        """What the push writes into each slot `sync` fills for this row.

        Almost every row is one credential fanned out into every slot that needs
        a copy of it, so one resolution answers for all of them. The client
        bundle is the exception, and resolving it once is what keeps its parts a
        set: a certificate and the key that opens it come from a single
        issuance, so asking twice would deliver halves of two bundles. A part
        is named by the GitHub secret's name, or by the config key.
        """
        named: dict[Slot | PulumiConfig | escrow.WorkstationSlot, str] = {slot: slot.name for slot in self.sinks}
        named |= {target: target.key for target in self.config_sinks}
        named |= {target: target.name for target in self.workstation_sinks}
        parts = self.source.parts(context, tuple(named.values()))
        missing = sorted(set(named.values()) - parts.keys())
        if missing:
            # A sink added without the part that fills it, which is the one way
            # a bundle row can be wrong that the register interlock cannot see:
            # §3 names the channel, and the secret's own name is this map's.
            raise SlotRefused(
                f'{self.register}: nothing here produces {", ".join(missing)}, so that slot has no value to '
                f'be pushed; this row delivers {", ".join(sorted(parts))}'
            )
        return {target: parts[part] for target, part in named.items()}


def _workstation_kubeconfig() -> Path:
    """The workstation's kubeconfig, looked up at each call, since the test harness replaces the function."""
    return lib_workstation.kubeconfig()


def _github(name: str, environments: tuple[str, ...]) -> tuple[Slot, ...]:
    repository = conventions.forge.DEPLOYMENT.full_name
    return tuple(Slot(repository=repository, name=name, environment=environment) for environment in environments)


def _every_environment(name: str, *, but: tuple[str, ...] = ()) -> tuple[Slot, ...]:
    """That secret in every Environment the deployment repository declares, less those `but` names.

    The Environments come from the forge census (`conventions.forge`), which is
    where the credential partition ci.md §3 defines is written down and the one
    home this command and the `github` stack share. A row says *every* rather
    than listing them, so an Environment added to the partition is one this map
    fills without being edited.
    """
    return _github(
        name,
        tuple(
            environment.name for environment in conventions.forge.DEPLOYMENT.environments if environment.name not in but
        ),
    )


def _device(member: str, *, onward: tuple[Channel, ...] = (), pending: Mapping[str, str] | None = None) -> Row:
    """A §3 row whose credential is typed in and delivered into a stack's config (`devices.py`).

    Built from that module's table rather than restated here, so the keys this
    map advertises are the keys the command writes -- the same rule the minted
    rows follow by importing their key names.

    `onward` is where the stack carries the value after reading it -- the
    device, for a secret the gateway holds a copy of -- and `pending` is what
    the register promises for the row beyond that and nothing addresses yet.
    Most device rows have neither: the stack reads the credential out of its
    own committed configuration and authenticates with it there, so the keys
    are the whole of the row. A row the cluster needs too names its sealed
    copy from the same table (`Device.sealed`).
    """
    device = devices.DEVICES[member]
    sealed = () if device.sealed is None else (SealedSecret(device.sealed),)
    return Row(
        register=device.register,
        source=Manual(device.title, device.console, command=f'credentials derived {device.member} record'),
        targets=(*(PulumiConfig(device.stack, field.key) for field in device.fields), *onward, *sealed),
        pending=pending if pending is not None else {},
    )


def _sealed_record(member: str) -> Row:
    """A §3 row this system does not produce whose one delivery is a seal (`devices.SEALED_RECORDS`), from that table."""
    record = devices.SEALED_RECORDS[member]
    return Row(
        register=record.register,
        source=Manual(
            record.title,
            record.console,
            command=f'credentials derived {record.member} {record.verb}',
            taken=record.taken,
        ),
        targets=(SealedSecret(record.sealed),),
    )


def _sealed_draw(member: str) -> Row:
    """A §3 row drawn here whose one delivery is a seal (`devices.SEALED_DRAWS`), from that table.

    Minted, for the reason the etcd drill identity is: asking again draws a
    different value, which is the rotation, and nothing holds it to push.
    """
    draw = devices.SEALED_DRAWS[member]
    return Row(
        register=draw.register,
        source=Minted(f'credentials derived {draw.member} {draw.verb}'),
        targets=(SealedSecret(draw.sealed),),
    )


def _escrowed(register: str, label: str, *sinks: Channel, pending: Mapping[str, str] | None = None) -> Row:
    """A §3 row whose value is an escrow label (§2.2), with the addresses the label already gives.

    Built from the escrow register rather than restated here, as a device row
    is built from `devices.py`: the ciphertext's directory, and for a label
    the register gives a workstation slot, the desktop secret store key ahead
    of it and the slot itself, are the label's own facts, so the addresses
    this map lists are the ones `recover` writes to. A label the register does
    not name has none of the second kind: the backup identity's row names its
    labels by pattern, one per generation.

    `sinks` are the deliveries the label does not know of -- a GitHub secret,
    a sealed copy, the box -- and `pending` what the register promises beyond
    them that nothing addresses yet.
    """
    escrowed = escrow.register().get(label)
    slot = escrowed.slot if escrowed is not None else None
    held: tuple[Channel, ...] = ()
    if slot is not None:
        store = () if slot.store is None else (Recorded('desktop secret store', slot.store),)
        held = (*store, slot)
    return Row(
        register=register,
        source=Derived(label),
        targets=(Recorded('escrow', f'ciphertext {escrow.DIRECTORY}/{label}/'), *held, *sinks),
        pending=pending if pending is not None else {},
    )


#: Why an ops-repository row has no address: the ops-repository workflow that
#: would read it is not built, so nothing has given its secret a name yet
#: (ci.md §3). A row leaves this set once its workflow is designed down to the
#: secret it reads, which is where the trigger key's and the webhook's rows
#: stand.
_OPS_UNBUILT = 'the ops-repository workflow that would read it is not built, so no secret there names it'

#: The map, in §3's own order. Keys are the `credentials derived` row names:
#: the same string the command tree gives the row, so a row has one spelling.
ROWS: dict[str, Row] = {
    derived.OCI_PHYSICAL_ROW: Row(
        register='OCI API key (`physical`)',
        source=Minted(f'credentials derived {derived.OCI_PHYSICAL_ROW} mint'),
        targets=(
            PulumiConfig(PHYSICAL_STACK, derived.OCI_USER_KEY),
            PulumiConfig(PHYSICAL_STACK, derived.OCI_FINGERPRINT_KEY),
            PulumiConfig(PHYSICAL_STACK, derived.OCI_PRIVATE_KEY_KEY),
        ),
    ),
    derived.OCI_STATE_BACKEND_ROW: Row(
        register='OCI API key (state backend)',
        source=Minted(f'credentials derived {derived.OCI_STATE_BACKEND_ROW} mint'),
        targets=(
            PulumiConfig(STATE_BACKEND_STACK, derived.OCI_USER_KEY),
            PulumiConfig(STATE_BACKEND_STACK, derived.OCI_FINGERPRINT_KEY),
            PulumiConfig(STATE_BACKEND_STACK, derived.OCI_PRIVATE_KEY_KEY),
        ),
    ),
    derived.OCI_METRICS_ROW: Row(
        register='OCI API key (metrics reader)',
        # Sealed in the run that mints it, into the stack that declares the
        # pull: the one consumer is in the cluster.
        source=Minted(f'credentials derived {derived.OCI_METRICS_ROW} mint'),
        targets=(SealedSecret(conventions.sealed.OCI_METRICS),),
    ),
    derived.OCI_ADDRESS_READER_ROW: Row(
        register='OCI API key (address reader)',
        # Sealed in the run that mints it, into the stack that declares the
        # reading: the one consumer is in the cluster.
        source=Minted(f'credentials derived {derived.OCI_ADDRESS_READER_ROW} mint'),
        targets=(SealedSecret(conventions.sealed.OCI_ADDRESS_READER),),
    ),
    derived.ZONES_ROW: Row(
        register='Cloudflare token (zones)',
        source=Minted(f'credentials derived {derived.ZONES_ROW} mint'),
        # Both stacks that declare records open their own Cloudflare provider
        # with it: `dns` for the records that belong to no application, `apps`
        # for the public records declared beside each application.
        targets=(
            PulumiConfig(DNS_STACK, conventions.CLOUDFLARE_API_TOKEN),
            PulumiConfig(APPS_STACK, conventions.CLOUDFLARE_API_TOKEN),
        ),
    ),
    derived.DNS01_ROW: Row(
        register='Cloudflare token (DNS-01)',
        # Sealed in the run that mints it, into the stack that declares the
        # cluster issuer: the one consumer is in the cluster.
        source=Minted(f'credentials derived {derived.DNS01_ROW} mint'),
        targets=(SealedSecret(conventions.sealed.DNS01_TOKEN),),
    ),
    derived.GATEWAY_ACME_ROW: Row(
        register='Cloudflare token (gateway ACME)',
        source=Minted(f'credentials derived {derived.GATEWAY_ACME_ROW} mint'),
        # One key, and no CI Environment secret beside it: this is not a
        # credential a job authenticates with but a value the `physical`
        # program writes onto the device, and the program reads it out of the
        # committed configuration wherever it runs. The device is therefore the
        # row's second channel (`components/gateway/container.py`).
        targets=(
            PulumiConfig(PHYSICAL_STACK, derived.GATEWAY_ACME_KEY),
            Recorded('device secret', "caddy's token file"),
        ),
    ),
    derived.B2_MANAGEMENT_ROW: Row(
        register='B2 management key',
        source=Minted(f'credentials derived {derived.B2_MANAGEMENT_ROW} mint'),
        targets=(
            PulumiConfig(PHYSICAL_STACK, derived.B2_KEY_ID_KEY),
            PulumiConfig(PHYSICAL_STACK, derived.B2_KEY_KEY),
        ),
    ),
    derived.B2_STATE_BACKEND_MANAGEMENT_ROW: Row(
        register='B2 management key (state backend)',
        source=Minted(f'credentials derived {derived.B2_STATE_BACKEND_MANAGEMENT_ROW} mint'),
        targets=(
            PulumiConfig(STATE_BACKEND_STACK, derived.B2_KEY_ID_KEY),
            PulumiConfig(STATE_BACKEND_STACK, derived.B2_KEY_KEY),
        ),
    ),
    derived.B2_WRITER_ROW: Row(
        register='B2 writer keys',
        source=Minted(
            f'the `physical` stack, from the B2 seed, and sealed into the stack that declares its consumers by '
            f'`credentials derived {derived.B2_WRITER_ROW} seal`'
        ),
        # The appliance's cron is not among the consumers: the key it uploads
        # dumps with is `writeFiles` alone, which is the dump-key row below and
        # not a writer key. The sealed copies are the in-cluster etcd
        # snapshot's (storage.md §5), and VolSync's, CNPG barman's and
        # `vmbackup`'s, one per family of each backed namespace, each in the
        # stack its row names.
        targets=(
            Recorded(
                'Pulumi state', f'{PHYSICAL_STACK}: one key per scope of the backup bucket, exported as `backup_keys`'
            ),
            *(SealedSecret(value) for value in conventions.sealed.WRITER_KEYS_BY_SCOPE.values()),
        ),
    ),
    derived.B2_READER_ROW: Row(
        register='B2 reader key (etcd snapshots)',
        source=Minted(
            f'the `physical` stack, from the B2 seed, and sealed into `k8s-base` by '
            f'`credentials derived {derived.B2_READER_ROW} seal`'
        ),
        # The same state export as the writer keys', under the reader's own
        # scope; the sealed copy is the etcd restore-verify's.
        targets=(
            Recorded('Pulumi state', f"{PHYSICAL_STACK}: the etcd snapshots' read-only key, exported in `backup_keys`"),
            *(SealedSecret(value) for value in conventions.sealed.READER_KEYS_BY_SCOPE.values()),
        ),
    ),
    'b2-dump': Row(
        register='B2 dump key (micro)',
        # Minted through the stack: the program declares the key with the
        # stack's own management key, its secret is kept in the committed
        # checkpoint, and the box carries it in its Ignition (rfc-006 §4.1).
        source=Minted(f'the `{STATE_BACKEND_STACK}` stack'),
        targets=(
            Recorded('Pulumi state', f'{STATE_BACKEND_STACK}: the dump key'),
            Recorded('on-box', "the appliance's Ignition"),
        ),
    ),
    derived.B2_FRESHNESS_DUMPS_ROW: Row(
        register='B2 freshness key (state dumps)',
        # Sealed in the run that mints it, into the stack that declares the
        # dump-age check: the one consumer is in the cluster. The mint
        # retires its predecessor only once the ciphertext is written.
        source=Minted(f'credentials derived {derived.B2_FRESHNESS_DUMPS_ROW} mint'),
        targets=(SealedSecret(conventions.sealed.B2_FRESHNESS_DUMPS),),
    ),
    'github-dispatch-key': _escrowed(
        'GitHub App key (dispatch)',
        escrow.DISPATCH_KEY,
        # The same two channels as the trigger key below, one repository over:
        # the escrow copy is the permanent store, and the repository secret of
        # `kluster` is the delivery, `derived sync --only github-dispatch-key`.
        # The slot is filled ahead of its reader by design -- a workflow lands
        # on a slot that is already there, never on an empty one -- so the
        # push is the operator's step before the producer's, not after it.
        Slot(repository=conventions.forge.DEPLOYMENT.full_name, name=DISPATCH_APP_KEY),
    ),
    'github-trigger-key': _escrowed(
        'GitHub App key (trigger)',
        escrow.TRIGGER_KEY,
        # The escrow copy is the permanent store -- an App key downloads once,
        # and a lost slot is a re-push rather than a console visit -- and the
        # repository secret is the delivery: `derived sync --only
        # github-trigger-key` recovers the key and pushes it. A repository
        # secret rather than one of the `drill` Environment's, because the
        # job that reads it belongs to no stack and names no Environment.
        Slot(repository=conventions.forge.OPS.full_name, name=TRIGGER_APP_KEY),
    ),
    derived.GITHUB_ALERTS_KEY_ROW: _escrowed(
        'GitHub App key (alerts)',
        escrow.ALERTS_KEY,
        # The escrow copy is the permanent store, as the other App keys' is,
        # and the sealed copy is the delivery: its consumer is in the cluster,
        # so the key is sealed rather than pushed to a repository. `record`
        # seals the key it escrows in the same run, and `seal` seals the
        # newest generation again after a rebuild; never `sync`, since a seal
        # is a delivery, not a copy.
        SealedSecret(conventions.sealed.GITHUB_ALERTS_KEY),
    ),
    'zerotier-identity-physical': Row(
        register='overlay CI member identities (`ci-physical`, `ci-dns`)',
        source=StateRead(PHYSICAL_STACK, conventions.PHYSICAL_OUTPUTS.ci_identity['ci-physical']),
        targets=_github('ZEROTIER_IDENTITY', ZEROTIER_PHYSICAL),
    ),
    'zerotier-identity-dns': Row(
        register='overlay CI member identities (`ci-physical`, `ci-dns`)',
        source=StateRead(PHYSICAL_STACK, conventions.PHYSICAL_OUTPUTS.ci_identity['ci-dns']),
        targets=_github('ZEROTIER_IDENTITY', ZEROTIER_DNS),
    ),
    'zerotier-network': Row(
        register='overlay CI member identities (`ci-physical`, `ci-dns`)',
        # Not a credential and not a secret: the workflows pass it beside the
        # identity, and a workflow input that is not a secret has nowhere else
        # to come from.
        source=Decided('conventions.overlay.NETWORK_ID', conventions.overlay.NETWORK_ID),
        targets=_github('ZEROTIER_NETWORK_ID', ZEROTIER_PHYSICAL + ZEROTIER_DNS),
    ),
    'pulumi-passphrase': _escrowed(
        'Pulumi stack passphrase',
        escrow.PASSPHRASE,
        # Every Environment but `physical`'s, because every job runs a `pulumi`
        # command and both Pulumi channels of every other stack CI runs are
        # encrypted under this one value. `physical`'s Environments hold that
        # stack's own passphrase under the same name instead (the row below).
        *_every_environment(PASSPHRASE_SECRET, but=PHYSICAL_ENVIRONMENTS),
    ),
    stack_environment.PHYSICAL_PASSPHRASE_ROW: _escrowed(
        '`physical` passphrase',
        escrow.PHYSICAL_PASSPHRASE,
        # **`physical`'s Environments and no other, and that confinement is
        # the row.** Those two take protected branches only, so no job of a
        # pull request or of a branch push can enter them, while every other
        # Environment takes any branch. `physical`'s provider credentials are
        # config secrets under this passphrase, so a sink in any other
        # Environment hands them to whatever a branch runs there; a test holds
        # the set (rfc-005 §5.1).
        *_github(PASSPHRASE_SECRET, PHYSICAL_ENVIRONMENTS),
    ),
    escrow.row_name(escrow.OPERATOR_PASSPHRASE): _escrowed(
        'Operator passphrase',
        escrow.OPERATOR_PASSPHRASE,
        # **No GitHub secret, and that absence is the row.** Every Environment
        # holds a passphrase under `PULUMI_CONFIG_PASSPHRASE` because every job
        # runs a `pulumi` command -- the stack passphrase, or `physical`'s own
        # in its two; this one exists so that the operator stacks' config -- the
        # `github` stack's admin token that can unguard `main` among it -- is
        # readable by nothing CI can start. A sink added here would undo the
        # whole row, so a test holds it empty (ci.md §3).
    ),
    escrow.row_name(escrow.GATES_KEY): _escrowed(
        'Claude Console API key (model gates)',
        escrow.GATES_KEY,
        # **The workstation alone, and that is the row.** `dispatch gates` runs
        # on the dispatcher's workstation and asks the model gates from there,
        # and no CI job runs a gate (dispatch.md §3), so no GitHub secret holds
        # it: a pull request's run can spend nothing. `record` escrows it and
        # `recover` lands it in the store, or in the slot where there is none.
    ),
    'state-backend-ca': _escrowed(
        'State-backend CA', escrow.CA, Recorded('on-box', 'the certificate every bundle carries')
    ),
    'state-backend-certificates': Row(
        register=CERTIFICATES,
        source=Issued(appliance_settings.CI_ROLE),
        # Every Environment, for the same reason the passphrase reaches every
        # Environment: each one runs a `pulumi` command, and a `pulumi` command
        # that cannot log in to the state backend cannot start.
        targets=(
            Recorded('on-box', "the appliance's server certificate"),
            escrow.WorkstationSlot(
                'state-backend/',
                read_by='mise.toml resolves PULUMI_BACKEND_URL and the PGSSL variables out of it on every pulumi run',
            ),
            *_every_environment(BACKEND_URL),
            *_every_environment(BACKEND_CA),
            *_every_environment(BACKEND_CERT),
            *_every_environment(BACKEND_KEY),
        ),
    ),
    derived.STATE_BACKEND_SERVER_ROW: Row(
        register='State-backend server key (`state-backend` stack)',
        # The key alone: the certificate and the CA's certificate sit beside
        # it in the clear, and a value the file carries in the clear is not a
        # delivery this map records (`PulumiConfig`).
        source=Minted(f'credentials derived {derived.STATE_BACKEND_SERVER_ROW} issue'),
        targets=(PulumiConfig(STATE_BACKEND_STACK, derived.SERVER_KEY_KEY),),
    ),
    derived.STATE_BACKEND_UPKEEP_ROW: Row(
        register=CERTIFICATES,
        # The `upkeep` leaf, issued and sealed in one run into the stack that
        # declares the state table's daily upkeep, its one consumer, in the
        # cluster. No other slot holds it, so a fresh seal is the rotation.
        source=Minted(f'credentials derived {derived.STATE_BACKEND_UPKEEP_ROW} seal'),
        targets=(SealedSecret(conventions.sealed.STATE_UPKEEP_BUNDLE),),
    ),
    derived.STATE_BACKEND_HOST_KEY_ROW: Row(
        register='State-backend SSH host key',
        # Drawn by its own command and escrowed nowhere, like the drill age
        # identity: a lost one costs a fresh draw and a replacement. The
        # public half is committed beside the Butane template, and a public
        # half is no delivery.
        source=Minted(f'credentials derived {derived.STATE_BACKEND_HOST_KEY_ROW} generate'),
        targets=(PulumiConfig(STATE_BACKEND_STACK, derived.HOST_KEY_KEY),),
    ),
    'backup-age-identity': _escrowed(
        'age backup identity',
        f'{escrow.BACKUP}/<generation>',
        Recorded('on-box', 'the public half, a Butane recipient'),
    ),
    derived.DRILL_AGE_IDENTITY_ROW: Row(
        register='Drill age identity',
        # Minted rather than derived, though no provider is involved: the
        # private half is disclosed once, to the run that draws it, and lands
        # in its Environment there -- asking again draws a different key,
        # which is the rotation. The map cannot re-push it, exactly as it
        # cannot re-push a provider mint.
        source=Minted(f'credentials derived {derived.DRILL_AGE_IDENTITY_ROW} generate'),
        # The public half reaches the box through `config.age_recipients`,
        # which appends the committed recipient file to the escrowed
        # generations; the Butane template renders whatever that returns.
        targets=(
            derived.DRILL_AGE_IDENTITY_SLOT,
            Recorded(
                'on-box',
                'the public half, a Butane recipient after the backup generations, read from the committed recipient file',
            ),
        ),
    ),
    derived.ETCD_DRILL_AGE_IDENTITY_ROW: Row(
        register='etcd drill age identity',
        # Drawn by its own command and escrowed nowhere, like the drill age
        # identity, and minted for the same reason: asking again draws a
        # different key, which is the rotation. Its consumer is in the
        # cluster, so the private half is sealed in the same run into the
        # stack that declares it. The public half goes to a committed file,
        # and a public half is no delivery.
        source=Minted(f'credentials derived {derived.ETCD_DRILL_AGE_IDENTITY_ROW} generate'),
        targets=(SealedSecret(conventions.sealed.ETCD_DRILL_IDENTITY),),
    ),
    'restic-passwords': Row(
        register='restic repo passwords',
        source=Minted('the `claim` helper of the application base, one per claim under a retention class'),
        # `claim` is the producer of both channels -- it generates the password
        # into the `apps` stack's state and carries it in the template of the
        # claim's repository SealedSecret, beside the namespace's sealed writer
        # key -- so no `credentials` command addresses either
        # (declarative/workloads.md §3).
        targets=(
            Recorded('Pulumi state', f"{APPS_STACK}: each backed claim's `RandomPassword`, drawn by `claim`"),
            Recorded(
                'SealedSecret',
                "each backed claim's repository Secret, named for the claim in its namespace, written by `claim`",
            ),
        ),
    ),
    'talos': Row(
        register='Talos machine secrets + talosconfig',
        source=StateRead(PHYSICAL_STACK, conventions.PHYSICAL_OUTPUTS.talosconfig),
        # State alone: its readers are workstations, which read it there under
        # `physical`'s passphrase. The etcd snapshot job is no reader of it:
        # it speaks Talos with a certificate Talos issues it inside the
        # cluster (storage.md §5).
        targets=(Recorded('Pulumi state', f'{PHYSICAL_STACK}: the cluster PKI roots'),),
    ),
    'kubeconfig': Row(
        register='kubeconfig',
        source=StateRead(PHYSICAL_STACK, conventions.PHYSICAL_OUTPUTS.kubeconfig),
        # Copied into the configuration of both stacks that open a Kubernetes
        # provider, under the stack passphrase, because neither can read it
        # where it is generated: `physical`'s state is under a passphrase of
        # its own, and a StackReference elides the secrets the reader cannot
        # decrypt (rfc-005 §5.1). The workstation's copy is the file `kubectl`,
        # `perf` and `drill` read, which no Pulumi channel is. `sync --only
        # kubeconfig` is the copy, all three, and re-running it after
        # `physical` changes the output is the refresh.
        targets=(
            Recorded('Pulumi state', f'{PHYSICAL_STACK}: the cluster-admin credential'),
            PulumiConfig(K8S_BASE_STACK, KUBECONFIG_KEY),
            PulumiConfig(APPS_STACK, KUBECONFIG_KEY),
            escrow.WorkstationSlot(
                lib_workstation.KUBECONFIG_NAME,
                read_by='`kubectl`, `perf` and `drill` read it there',
                locate=_workstation_kubeconfig,
            ),
        ),
    ),
    'gateway-libvirt-identities': Row(
        register='UDM SSH key, libvirt SSH identity',
        source=Manual(
            'the gateway and libvirt SSH identities',
            "Neither is minted here: the gateway's `AuthorizedKeys` component keeps the\n"
            '  gateway key installed on the device (physical/gateway.md §1.4), and aconfmgr\n'
            "  provisions the homelab host's service user with its key (physical/\n"
            '  homelab-host.md §4). The act on this side is the paste into the stack.',
        ),
        targets=(
            PulumiConfig(PHYSICAL_STACK, 'gatewayPrivateKey'),
            PulumiConfig(PHYSICAL_STACK, 'libvirtPrivateKey'),
        ),
    ),
    'unifi': _device('unifi'),
    'adguard': _device('adguard'),
    'zerotier': _device('zerotier'),
    devices.GITHUB_ADMIN: _device(devices.GITHUB_ADMIN),
    devices.BGP: _device(
        devices.BGP,
        # The stack reads the password out of its configuration and renders it
        # into the site's BGP configuration, which the gateway's controller
        # holds (`components/gateway/routing.py`); the worker's end of the same
        # session is Cilium's BGPv2 `authSecretRef`, the sealed copy
        # `Device.sealed` names.
        onward=(Recorded('device secret', "the site's BGP configuration on the gateway's controller"),),
    ),
    'alertmanager-read': _escrowed(
        'Alertmanager read token',
        escrow.ALERTMANAGER,
        pending={
            'ops-repo secret': _OPS_UNBUILT,
            'Pulumi config secret': (
                'the HTTPRoute whose method, path and header match this token gates is not built, and the '
                'config secret that match reads is rendered with it'
            ),
        },
    ),
    'haos-webhook': Row(
        register='HA webhook URL/ID',
        source=Manual(
            "the Home Assistant webhook URL the ops repository's dispatch handler posts to",
            'Home Assistant → Settings → Automations → the alert-intake automation\n'
            '  (created by the operator against the contract operations.md §4 gives, before\n'
            '  this command; the one the ops repository posts every alert to; the\n'
            "  deploy-failure automation beside it is the legacy tracker's and keeps its\n"
            '  own id) → its webhook\n'
            '  trigger, which shows the full URL. Nothing mints this and nothing derives\n'
            '  it, so this slot is where it lives: rotating it is a new webhook id there\n'
            '  and one more run of this command.',
        ),
        # The ops repository's secret and no copy in `kluster`: CI holds no Home
        # Assistant credential, because the alert travels as a
        # `repository_dispatch` to the ops repository, whose handler does the
        # delivery (cluster/architecture.md §4.3). The `kluster` repository
        # secret `HAOS_DEPLOY_WEBHOOK_URL` that `deploy.yml`'s `notify-failure`
        # job still reads is no row of this map: it is the legacy channel, left
        # in place untouched -- not re-synced from here -- until that job
        # becomes a caller of the alert producer, and deleted from the
        # repository then.
        # alertmanager is not a consumer: its body is fixed and this
        # automation takes the ops repository's payload, so alertmanager posts
        # to a webhook of its own, the row below (rfc-007 §7.3).
        targets=(Slot(repository=conventions.forge.OPS.full_name, name=HA_WEBHOOK_URL),),
    ),
    derived.AUTHELIA_STORAGE_KEY_ROW: _escrowed(
        'Authelia storage encryption key',
        escrow.AUTHELIA_STORAGE_KEY,
        # The escrow copy is the recovery root, and the sealed copy is the one
        # the server reads, sealed from the escrow by the row's own `seal`
        # rather than by `sync`: a seal is a delivery, not a copy.
        SealedSecret(conventions.sealed.AUTHELIA_STORAGE_KEY),
    ),
    derived.SEALING_KEY_ROW: _escrowed(
        'Sealing key',
        escrow.SEALING_KEY,
        # The escrow copy is the recovery root. The cluster's copies are the
        # Secrets the row's own `restore` writes into the controller's
        # namespace, one per generation, through the API server and never
        # through `sync` or a stack; the certificate is committed, and a public
        # half is no delivery.
        Recorded(
            'controller key Secret',
            f'{conventions.SEALING_NAMESPACE}: one per generation, written by '
            f'`credentials derived {derived.SEALING_KEY_ROW} restore`',
        ),
    ),
    'alert-webhook': _sealed_record('alert-webhook'),
    'dkim-exim': _sealed_record('dkim-exim'),
    'qbittorrent-api-key': _sealed_draw('qbittorrent-api-key'),
    derived.DRILL_CREDENTIALS_ROW: Row(
        register='Drill-environment credentials',
        # One row over five secrets, the way each ZeroTier row is one cell
        # over several: the census keys map rows by the command that produces
        # them, and one command mints both keys and fills every carrier. The
        # slots are the mint's own values, imported, so the addresses the
        # register advertises and the ones the mint pushes to cannot differ.
        source=Minted(f'credentials derived {derived.DRILL_CREDENTIALS_ROW} mint'),
        targets=(*derived.DRILL_OCI_SLOTS, *derived.DRILL_B2_SLOTS),
    ),
}


def describe(rows: Mapping[str, Row] | None = None) -> Iterator[str]:
    """`derived ls`: the whole map, one paragraph per row. No value is touched."""
    for name, row in (rows if rows is not None else ROWS).items():
        yield f'{name} ({row.source.kind}) - {row.register}'
        yield f'    from  {row.source.describe()}'
        for target in row.targets:
            yield f'    into  {target}'
        for channel, why in row.pending.items():
            yield f'    open  {channel}: {why}'


def _waiting_on(row: Row) -> str:
    """What a row is still waiting on, in the terms §3's Slot column names channels by.

    Every reason the row carries, because a row may be waiting on more than one
    channel and not all of them are GitHub ones -- the Alertmanager token waits
    on an ops-repository secret and on a Pulumi config secret rendered with a
    route it does not have yet, and an operator reading a skipped row wants
    both. Naming each channel is what keeps the second from reading as a claim
    about the GitHub slot the line is about. A row waiting on nothing is one the
    register promises no GitHub secret for at all, which is a different
    sentence.
    """
    if not row.pending:
        return 'nothing: the register names no GitHub secret for it'
    return '; '.join(f'{channel}: {why}' for channel, why in row.pending.items())


def _verify(forge: Forge, slot: Slot, before: str | None) -> None:
    """Prove the push landed, as far as a write-only channel can be proven.

    The value cannot be read back, so what is checked is that the name is in the
    listing and its timestamp moved. Two runs inside the same second share a
    timestamp, which is worth a word rather than a failure: the name being there
    is the part that distinguishes a delivered secret from a refused one.
    """
    after = forge.listing(slot).get(slot.name)
    if after is None:
        raise SlotRefused(f'{slot}: pushed, but the secret listing does not show it')
    if before is not None and after == before:
        log.warning('%s: the listing still reads %s - a re-push inside one second looks like this', slot, after)
    else:
        log.info('%s: updated %s', slot, after)


def _existing(context: Context, row: Row) -> list[pulumi_config.Stack]:
    """The stacks `row`'s config slots are in, each refused by name unless the state backend holds it.

    A copy fills a stack that is already there. Creating one is that stack's
    own bring-up -- `pulumi stack init` from the checkout, and a stack file
    committed with its `encryptionsalt` and its disabled default providers
    (rfc-007 §3.2) -- which a stack created as a side effect of a copy would
    not have had.
    """
    stacks = [context.stack(target.stack) for target in row.config_sinks]
    for stack in stacks:
        if not stack.exists():
            raise SlotRefused(
                f'the `{stack.name}` stack does not exist in the state backend, so it has no configuration to '
                f'copy {row.register} into; `pulumi stack init {stack.name} --no-select` creates it, which is '
                'its own bring-up rather than a side effect of a copy'
            )
    return stacks


def _fill_config(name: str, stack: pulumi_config.Stack, key: str, value: str) -> bool:
    """Write `value` under `key` in `stack`'s configuration unless it is there already. Returns whether it wrote.

    Compared first because every `pulumi config set --secret` draws a fresh
    nonce: an unchanged value written again is new ciphertext, a diff in a
    committed file that changes nothing, which a whole-map run would leave in
    every stack it copies into. The value goes in stripped. The channel keeps
    nothing around it -- `pulumi config set` drops a trailing newline from
    standard input and the read-back strips -- so a value that ended in one
    would never read back as written; every value copied this way is a
    document indifferent to the whitespace around it.
    """
    value = value.strip()
    if stack.holds(key, value):
        log.info('%s: the %s stack already holds it under %s; left alone', name, stack.name, key)
        return False
    stack.set_secret(key, value)
    return True


def _fill_workstation(name: str, slot: escrow.WorkstationSlot, value: str) -> bool:
    """Write `value` into the workstation slot `slot` unless it holds it already, privately. Returns whether it wrote.

    Left alone only where the file is a regular file of the owner's alone that
    holds the value, as a stack holding the value as a secret is left alone
    (`_fill_config`). A file holding it with a wider mode, or a symlink, is
    written again: `write` replaces it with a `0600` file and creates a
    missing directory `0700`. The value goes in stripped and
    newline-terminated, as a config copy goes in stripped, so a value read
    back unchanged compares equal.
    """
    assert slot.locate is not None, f'{slot} is written by its own command, not by a sync'
    path = slot.locate()
    text = value.strip() + '\n'
    try:
        found = path.lstat()
        held = stat.S_ISREG(found.st_mode) and not stat.S_IMODE(found.st_mode) & 0o077 and path.read_text() == text
    except FileNotFoundError:
        held = False
    if held:
        log.info('%s: %s already holds it; left alone', name, path)
        return False
    log.info('%s: writing the workstation copy to %s', name, path)
    _ = workstation.write(path, text)
    return True


def sync(context: Context, *, rows: Mapping[str, Row] | None = None, only: str | None = None) -> list[str]:
    """Copy into their slots the rows whose value lives elsewhere. Returns what was pushed.

    Resolve, push, verify -- per row, every run -- so a first fill and a refill
    after a channel is lost are the same command. The slots are the GitHub
    secrets, the Pulumi config secrets of a row whose value nobody types in
    (`Row.config_sinks`), and the workstation slot outside `.credentials/`,
    the kubeconfig's (`Row.workstation_sinks`), written after its row's
    config secrets and left alone where it holds the value. A row with none of
    them is skipped with its reason; asking for one by name is an error
    instead, because a request for a specific row that quietly does nothing is
    worse than a refusal.

    **What this is for is a copy, not a delivery.** The source classes are set
    out in the module docstring; what decides whether a row belongs to this
    walk is whether its value can be obtained again. Four of them can, so all
    four are re-filled here. The *issued* row obtains a fresh certificate under
    the same authority instead, which has the same effect: each run hands CI
    one it did not have before, and the one it replaces keeps working until it
    expires.

    **A minted row is born into its slot and is out of scope.** Such a
    credential is disclosed once, to the call that creates it, so its own
    `credentials derived <row> mint` fills every slot it has in the same run --
    and obtaining it again means minting again, which is a rotation of a live
    credential rather than a synchronization. The walk passes over those rows;
    naming one is refused, so the operator hears which command owns it instead
    of watching a run do nothing.

    **A row that cannot produce its value does not stop the walk.** Most of the
    map is waiting on something -- a stack that has not run, a value nobody has
    typed in -- and a whole-map run is how an operator finds out what is left,
    so each such row is reported and the next one is attempted. The refusals are
    raised together at the end, after everything that could be delivered has
    been, which is what makes the run's exit status mean "the map is filled".
    A run naming one row raises immediately instead: there, the refusal *is* the
    answer.

    **A backend that does not answer within the runner's bound is waited
    out once.** The first run against it stopped at the bound refuses its
    row, and every later row that needs that backend is refused with the same
    refusal, no run started (`Context`), whether it needed the backend to
    obtain its value or to fill a config slot; the rows that do not need it
    are still delivered. Filling a config slot, like obtaining a value, stops
    no walk on a stack this machine cannot open (`pulumi_config.MachineRefused`),
    whose refusal is reported as the row's.
    """
    table = rows if rows is not None else ROWS
    if only is not None and only not in table:
        raise SlotRefused(f'no slot map row named {only!r}; `credentials derived ls` lists them')

    pushed: list[str] = []
    refused: list[str] = []
    for name, row in table.items():
        if only is not None and name != only:
            continue
        if isinstance(row.source, Minted):
            if only is not None:
                raise SlotRefused(
                    f'{name}: born into its slot, {row.source.describe()} -- there is nothing here to copy, '
                    'and obtaining the value again would mint a different credential'
                )
            continue
        if not row.sinks and not row.config_sinks and not row.workstation_sinks:
            reason = _waiting_on(row)
            if only is not None:
                raise SlotRefused(f'{name}: no GitHub secret slot; still waiting on - {reason}')
            log.info('%s: no GitHub secret slot; still waiting on - %s', name, reason)
            continue

        # One listing per collection, read before the value is obtained: it is
        # what decides whether a manual row has to ask, and what the freshness
        # check afterwards is compared against. A row with no GitHub slot reads
        # none, so the forge is never opened for it.
        before: dict[Slot, str | None] = {}
        if row.sinks:
            log.info('%s: reading what the forge already holds', name)
            before = {slot: context.forge.listing(slot).get(slot.name) for slot in row.sinks}
        # Naming a row is what turns a typed-in one from "leave what is there"
        # into "replace it": a full run must not stop to re-type a value that is
        # already in place, and a rotation must not be silently skipped.
        if isinstance(row.source, Manual) and only is None and all(before.values()):
            log.info('%s: already in every slot; `--only %s` replaces it', name, name)
            continue

        log.info('%s: %s', name, row.source.describe())
        try:
            # The stacks first: a copy with nowhere to go is refused before the
            # value is read out of anything.
            stacks = _existing(context, row)
            values = row.resolve(context)
        except SlotRefused as exc:
            if only is not None:
                raise
            log.error('%s: %s', name, exc)
            refused.append(name)
            continue
        for slot in row.sinks:
            log.info('%s: pushing to %s (gh encrypts it on the way out)', name, slot)
            context.forge.put(slot, values[slot])
            _verify(context.forge, slot, before[slot])
            pushed.append(str(slot))
        try:
            for stack, target in zip(stacks, row.config_sinks, strict=True):
                if _fill_config(name, stack, target.key, values[target]):
                    pushed.append(str(target))
                    log.info('%s: commit Pulumi.%s.yaml to publish the slot', name, stack.name)
            # After the stacks: a walk refused at a stack this machine cannot
            # open writes no workstation copy either.
            for slot in row.workstation_sinks:
                if _fill_workstation(name, slot, values[slot]):
                    pushed.append(str(slot))
        except pulumi_config.MachineRefused as exc:
            if only is not None:
                raise
            log.error('%s: %s', name, exc)
            refused.append(name)

    # Deliberately after the walk rather than inside it: what is delivered is
    # delivered either way, and the exit status still says the map is not full.
    if refused:
        raise SlotRefused(f'{len(refused)} row(s) were refused: {", ".join(refused)}; each said why above')
    return pushed


__all__ = (
    'BACKEND_CA',
    'BACKEND_CERT',
    'BACKEND_KEY',
    'BACKEND_URL',
    'DISPATCH_APP_KEY',
    'HA_WEBHOOK_URL',
    'KUBECONFIG_KEY',
    'PASSPHRASE_SECRET',
    'PHYSICAL_ENVIRONMENTS',
    'REGISTER_COLUMNS',
    'ROWS',
    'TRIGGER_APP_KEY',
    'Context',
    'Decided',
    'Derived',
    'Issued',
    'Manual',
    'Minted',
    'Row',
    'SingleValue',
    'Slot',
    'Source',
    'StateRead',
    'describe',
    'register_column',
    'sync',
)
