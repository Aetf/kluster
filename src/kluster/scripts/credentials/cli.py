"""`credentials` — the executable form of the credential register.

The command tree is the register's own tiers, not the accounts behind them,
and every command reads `credentials <subject> [<row>] <verb>`. There are four
subjects: `root` for the account roots a workstation borrows, `seed` for the
credentials the offline kit holds, `kit` for that kit and what is done to the
whole of it, and `derived` for the credentials minted or generated for one
consumer. A row carries one name across the tree, the slot map and the
register's tables.

Reading `credentials --help` beside the register should show the same shapes;
a command with no row, or a row with no command, is the bug that discipline is
meant to surface. Every help text below stands on its own, though: it says
what its command does and how, for a reader with no document open, and a
pointer to the register is a trailing `See also` line rather than the
explanation itself.

Every minting action is account check -> mint -> push to every slot -> verify
-> retire the predecessor, and therefore idempotent: rotation is a re-run, not
a second procedure. Every platform this program mints from records its account
in `conventions`, so no minting row is without the first step; `generate` keeps
the same shape around a value it makes rather than mints, and the reading verbs
have no shape to keep.
"""

from __future__ import annotations

import argparse
import getpass
import logging
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from kluster.lib import acquisition
from kluster.lib import workstation as lib_workstation

from ... import conventions
from ..state_backend import config as appliance_config
from . import (
    b2,
    derived,
    devices,
    entries,
    escrow,
    github_secrets,
    lifecycle,
    masters,
    oci_iam,
    oci_recovery,
    pulumi_config,
    sealing,
    slots,
    workstation,
)
from .age import AgeError
from .escrow import EscrowError
from .kdbx import PATH_ENV, KdbxError, KdbxStore, default_path
from .masters import CredentialRejected
from .pulumi_config import SlotRefused
from .workstation import WorkstationError

log = logging.getLogger(__name__)

#: The register this tree is the executable form of, for the one line of a help
#: text that may point at it.
REGISTER = 'docs/credentials.md'


def _see_also(*sections: str) -> str:
    """The pointer a help text is allowed to spend on the register.

    Nothing but the pointer, so that deleting it deletes no explanation, and
    always in an `epilog`: argparse prints an epilog after everything else,
    which is what makes "trailing" a property a test can check rather than an
    intention (`tests/test_cli_help.py`). One per subject, because a reader who
    wants the surrounding argument wants it for the subject and not for each of
    its verbs.
    """
    return f'See also: {REGISTER} {", ".join(sections)}'


#: Which command runs when. The tree says what exists; this says what to do
#: with it, because "one subcommand per register row" answers neither "where
#: do I start" nor "is this the one that destroys something".
_ORDER = """when to run what:

  bring-up, from nothing
    0. credentials root <root> remember
         Keeps an account root -- the credential an account is administered
         with -- on this machine, once, so the mints below ask for nothing.
         Every root is looked up the same way: desktop secret store, then
         its token file, then its environment variable, then a prompt -- so
         skipping this costs a prompt rather than a failure, which is how a
         headless run works.
    1. credentials kit bootstrap
         Fills a kit with every seed, creating the kit if it is absent.
         The recovery key is one of them, and creating it also writes
         escrow/RECIPIENTS. Stops at each credential no API can create and
         prints the console steps. Re-run it to resume.
    2. credentials derived operator-passphrase generate
         The operator passphrase, which encrypts the operator stacks (github
         and state-backend), before anything reads or writes their config. Stage 5's
         command on a second row, and separate from it for the one reason the
         row exists: this value goes to no CI Environment, so the stack
         holding the forge's admin token is unreadable by anything CI can
         start. It is kept in the desktop secret store, or in its slot on a
         machine with no store. A machine without it does not fall back to
         the stack passphrase -- every command that would touch those stacks
         refuses by name.
    3. operator-stack state-backend pulumi stack init
       credentials derived oci-state-backend mint
       credentials derived b2-state-backend-management mint
       credentials derived state-backend-ca generate
       credentials derived state-backend-server issue
       credentials derived state-backend-host-key generate
       credentials derived backup-age-1 generate
         The state-backend stack's configuration, which every key the box
         is rendered from lives in. The stack's state is committed, so its
         first checkpoint, and the stack file holding its encryptionsalt,
         come from the driver and are landed like any change; each command
         after it refuses until they are. Then the appliance's own OCI key,
         confined to the compartment conventions names for it and created
         by that command if it does not exist; its own B2 management key;
         the CA, escrowed; the server key and certificate issued from it;
         the SSH host key, whose public half is a file to commit; and the
         first backup generation, escrowed, its public half written into
         the committed recipients file. The config and both files are then
         committed.
    4. state-backend bundle operator --address <the reserved address>
       operator-stack state-backend up --force
         The Pulumi state backend, which every stack needs before it can
         act. The bundle comes first because the run's hooks connect with
         it. The first launch is a create, which waits for --force like
         any other; the run ends at exit 3 on a backend that holds no
         stack yet, naming the first stack init of a new site. Its
         checkpoint is landed like any change.
    5. credentials derived pulumi-passphrase generate
       credentials derived physical-passphrase generate
         The escrowed rows no other command mints. The first is the stack
         passphrase, whose workstation slot mise.toml reads, so it is in
         the environment of every pulumi run from here on. The second is
         the physical stack's own, which reaches only physical's two
         Environments, so that no run of a pull request can open the
         credentials that root the gateway. Every credentials command
         that writes physical's config, from stage 6 on, opens it under
         this one.
    6. credentials derived cloudflare-zones mint
       credentials derived cloudflare-gateway-acme mint
         The Cloudflare seed's delivered tokens: the zone-scoped provider
         token into the dns and apps stacks' config -- apps created first,
         with mise x -- pulumi stack init apps --no-select -- and the
         gateway's own ACME token -- scoped to the zones it issues its
         vhosts under -- into the physical stack's. Each file is then
         committed. One derived row per command; re-running one rotates it.
    7. credentials derived oci-physical mint
       credentials derived b2-management mint
         The physical stack's minted provider credentials, its OCI key and
         its B2 management key, into its config, which is then committed
         like the one above. The first also
         creates that stack's compartment where it does not exist yet, and
         prints the OCID to record in conventions and commit.
    8. credentials derived unifi record
       credentials derived adguard record
       credentials derived zerotier record
       credentials derived bgp record
       credentials derived github-admin record
         The credentials no API here mints: each is made in the
         console that checks it -- or drawn by hand, for the AdGuard login
         and the BGP session password, which no console makes -- so the
         command prints the steps that create it, takes the value
         without echoing it, and writes
         it into the stack config that reads it -- physical for the UniFi
         key, the ZeroTier Central token and the BGP session password,
         dns for the AdGuard login, github for the admin token the forge
         is declared with. Those files are then committed. The GitHub one
         is last of these because stage 10 authenticates as it, and it
         needs stage 2. The BGP password's copy for the cluster waits for
         stage 11: there is no cluster to seal it to yet.
    9. credentials derived github-dispatch-key record
       credentials derived github-trigger-key record
       credentials derived anthropic-gates-key record
       credentials derived anthropic-gates-key recover
         The keys made by hand in a console and escrowed. Each is shown
         once where it is made and created by no API, so the command prints
         the steps and escrows what they produce; the escrow copy is the
         permanent store. The two GitHub App private keys are made on their
         App pages, and their delivery is the repository secret each key's
         workflow reads, which stage 10 pushes: the ops repository's
         TRIGGER_APP_PRIVATE_KEY for the trigger key, the deployment
         repository's DISPATCH_APP_PRIVATE_KEY for the dispatch key. The
         model gates' key is made in the Claude Console, and its delivery
         is recover, which puts it in this workstation's secret store, or
         its slot where there is none, for dispatch gates to read.
   10. credentials derived sync --only <row>
         The GitHub secrets CI reads, for the rows whose value lives
         somewhere else and is copied into a slot, one row per run. Run it
         again whenever one of those values moves; a row it cannot fill yet
         says which slot is waiting on what. It authenticates as the admin
         token stage 8 recorded, read back out of the github stack's config
         -- which needs stage 2's passphrase. It pushes the stack passphrase
         into every Environment a pull request can reach, the physical
         passphrase into physical-plan and physical alone, and the operator
         passphrase into none. Bring-up names every row but kubeconfig: the
         bare form fills every row it can obtain, which once physical has
         been applied includes physical's kubeconfig, copied into the
         k8s-base and apps stacks' config, and committing those two files
         is the first up of both. `--only kubeconfig` is that copy alone,
         which reads no admin token; it is run at k8s-base's own bring-up,
         the second milestone's first step, and again whenever physical's
         kubeconfig changes. Commit both stack files when it writes them.
         The same run writes the workstation's kubeconfig, at
         $XDG_CONFIG_HOME/kube/kluster, which kubectl, perf and drill read.
   11. credentials derived cloudflare-dns01 mint
       credentials derived oci-metrics mint
       credentials derived bgp seal
       credentials derived alert-webhook record
       credentials derived b2-writer seal --only writer-etcd
       credentials derived b2-writer seal --only writer-vm-monitoring
       credentials derived b2-reader seal
       credentials derived state-backend-upkeep seal
       credentials derived b2-freshness-dumps mint
       credentials derived etcd-drill-age-identity generate
         Every value a stack program reads before the first wave, which is
         every value k8s-base reads, once physical has brought the cluster up
         and k8s-base runs the sealed-secrets controller. Each is sealed with
         kubeseal to the cluster's certificate, fetched with the kubeconfig
         in physical's state, and its ciphertext -- which anyone may read and
         only the cluster can open -- written into the k8s-base stack's
         config: cert-manager's DNS-01 token, scoped to the zones the cluster
         serves; the OCI key that reads the block volumes' metrics in
         physical's compartment, minted from the OCI seed; the BGP session
         password stage 8 recorded, read back out of physical's config;
         alertmanager's own Home Assistant webhook, made by the operator in
         Home Assistant; the backup bucket's keys whose readers k8s-base
         declares, the one the hourly etcd snapshot uploads with and the
         monitoring namespace's, which both the metrics stores' backups and
         their restores use, and the read-only key the etcd restore-verify
         lists and downloads the newest snapshot with, each
         minted by physical's apply and read out of physical's state; the
         client bundle the state table's daily upkeep reaches the state
         backend with, as the role upkeep, issued from the escrowed CA; the
         list-only B2 key the dump-age check lists the state backend's dump
         prefix with, minted from the B2 seed; and the age identity the etcd
         restore-verify decrypts the newest snapshot with, drawn here, whose
         public half the same run writes to
         src/kluster/conventions/etcd-drill-recipient.txt. Commit the stack
         file, and that file with it; the next k8s-base apply hands each to
         what reads it. A value k8s-base gains after this stage has run is
         sealed by its own command ahead of its reader's merge. Re-running a
         mint rotates what it minted; a `bgp record` from here on seals in
         the same run.
   12. credentials derived b2-writer seal
         The backup bucket's writer keys, at the hand-over to the first wave:
         after the legacy sealing key is carried into the cluster and the
         certificate its controller serves is confirmed as the cluster's own.
         physical's apply mints one key per family of each namespace
         conventions.backup names; this reads them out of physical's state
         and seals each namespace-wide into the config of the stack that
         declares what reads it -- apps for an application's namespace,
         k8s-base for monitoring's -- for every namespace at once,
         monitoring's key again among them, and the etcd snapshots' key of
         stage 11 beside them. Commit Pulumi.apps.yaml and
         Pulumi.k8s-base.yaml. Re-run it after an apply of physical that
         mints a key for a newly backed namespace.
       kubectl --context <legacy> -n serving-system get secret authelia \\
           -o jsonpath='{.data.STORAGE_ENCRYPTION_KEY}' | base64 -d \\
           | credentials derived authelia-storage-key import
         At the same sitting: Authelia's storage encryption key, carried
         from the legacy cluster before Wave A1's head. Escrows it as the
         next generation of authelia/storage-key, refusing a key shorter
         than Authelia accepts, then seals what the escrow holds into the
         apps stack's config. Commit the escrow file and Pulumi.apps.yaml.
         A seal that fails after the escrow is finished by `seal`, not by
         a second import, which would file the same key again.

  carrying the mail relay's DKIM key from the legacy cluster
    kubectl --context <legacy> -n mail-system get secret cert-dkim-exim \\
        -o jsonpath='{.data.tls\\.key}' | base64 -d \\
        | credentials derived dkim-exim record
         Once, after k8s-base runs the sealed-secrets controller and before
         exim moves to the new cluster. Takes the key whole on standard
         input, refuses it unless its public half is the one the mail
         zones publish, seals it to the cluster, and writes the ciphertext
         into the apps stack's config; commit Pulumi.apps.yaml. Once the
         legacy cluster is gone it is held nowhere else; losing it costs a
         new key under a new selector, and no data.

  drawing qBittorrent's API key
    credentials derived qbittorrent-api-key generate
         Once, after k8s-base runs the sealed-secrets controller and ahead
         of the merge that wires qBittorrent into apps, and again after the
         cluster is rebuilt. Draws the key in the form the server takes,
         seals it to the cluster, and writes the ciphertext into the apps
         stack's config; commit Pulumi.apps.yaml. It is never read back,
         so running it again is the rotation: the next apps apply changes
         the Secret, and Reloader rolls the server and seedwatch, which
         read the key at their start alone. The server also holds it in
         the clear in its profile, and so in the profile's backups.

  after the cluster is rebuilt
    credentials derived authelia-storage-key seal
         Authelia's storage encryption key is escrowed, so its Secret is
         sealed again from the escrow to the new cluster's certificate;
         without it the backups of Authelia's database do not open.
         Commit Pulumi.apps.yaml.

  on a workstation that develops without the kit
    Copy the .credentials directory from a machine that has one: the
    passphrase slot and the client bundle come with it. On a machine that
    does hold the kit, `credentials derived pulumi-passphrase recover`
    writes that slot once, and mise.toml reads it on every pulumi run. The
    operator passphrase comes with the copy only where it was kept in its
    slot; elsewhere operator-stack asks for it at a terminal, and
    `credentials derived operator-passphrase recover` keeps it on a machine
    that holds the kit.

  day to day
    Nothing. No runtime credential is in the kit: a pulumi run, a CI job
    and the running cluster read what they need from where it was
    delivered, and none of them opens it. Every credentials command but
    `root`, `derived ls` and `derived check` looks for it, and one that
    mints from a seed or recovers an escrowed value unlocks it; so do the
    state-backend commands that reach the CA or the backup identities.
    It is unlocked on the first read and not before, so a command that
    reads nothing from it, such as `derived state-backend-host-key
    generate`, never asks for its master password.

  when one seed is lost
    credentials kit bootstrap --only <member>
         The row is gone from the kit. Creates it alone; the rest of the
         kit is untouched. A row the kit still holds is skipped, whatever
         has become of the credential behind it -- the walk probes the
         kit, not the platform. Not the recovery key: every ciphertext
         under escrow/ opens with that one and nothing else, so losing it
         is losing them.
    credentials seed <member> create
         The row is still in the kit, but the credential behind it is
         dead at its platform -- a key deleted in a console, say. Mints
         or records a fresh one and overwrites the row without probing.
         Not the recovery key either: it refuses to be overwritten, and
         replacing it deliberately is `kit rotate`.

  rotating the stack passphrase
    credentials derived pulumi-passphrase generate
    credentials derived pulumi-passphrase re-encrypt
    credentials derived sync --only pulumi-passphrase
         The second moves every stack under the stack passphrase -- each
         one that is neither an operator stack nor physical -- onto the
         generation the first filed, configuration and state, from a
         workstation whose kit recovers the earlier ones. Commit the
         Pulumi.<stack>.yaml files and the generation's escrow file in
         one pull request, run the third, and merge it. From the second
         until the merge, nothing else merges and neither deploy nor
         drift is dispatched: the states have moved while main and the
         Environments hold the earlier generation, so a run meets
         incorrect passphrase or, on a stack whose state holds no secret
         yet, writes that state back under the earlier generation. Such
         a stack is recovered by restoring the Pulumi.<stack>.yaml main
         held before the rotation and running the second again. A
         refusal stops the second at that stack; a re-run finishes it.

  moving physical onto its own passphrase, or onto a rotation of it
    credentials derived physical-passphrase generate
    credentials derived physical-passphrase re-encrypt
    credentials derived sync --only physical-passphrase
         For a physical stack made under the stack passphrase, and for
         each new generation of its own. The second re-encrypts its
         configuration and its state, from a workstation whose kit
         recovers what it is under now; commit Pulumi.physical.yaml in a
         pull request. The first move comes before physical's first up.
         Run the third immediately before merging that pull request, with
         nothing else merged and no drift dispatched in between: the merge
         starts deploy, whose plan-physical reads the passphrase when it
         starts. A physical job that runs between the two meets incorrect
         passphrase and fails: plan-physical fails by name and asks for no
         approval, and an up-physical already waiting for one fails if
         approved, so reject that one. Dispatch deploy again once both
         have landed.

  one-time repair
    credentials seed oci domain
         Records the tenancy's identity domain on an OCI row written before
         that attribute existed. Without it a rotation mints a successor and
         cannot retire what it supersedes, because the legacy delete call is
         refused. Borrows the account root, once.

  rotating one credential
    credentials derived <row> generate
         A new generation for that escrowed row alone, adopted by re-running
         what consumes it. Nothing else moves.
    credentials derived drill-age-identity generate --rotate
         The drill key: a fresh identity into the ops repo's drill
         Environment, its recipient over the one on file. Escrowed nowhere,
         so nothing counts its generations -- the file is what refuses a
         run without --rotate. Then commit, operator-stack state-backend
         up --force, and one fresh dump for the drill to open.
    credentials derived etcd-drill-age-identity generate
         The etcd restore-verify's key: a fresh identity sealed into the
         k8s-base stack's config, its recipient over the one on file, both
         in one run and committed together. Needs no kit.
    credentials derived drill-credentials mint [--only oci|b2]
         The drill's OCI and B2 keys, both into that same Environment: a
         re-run is the rotation of both, --only rotates one.
    credentials derived b2-freshness-dumps mint
         The list-only B2 key the cluster's dump-age check lists the dump
         prefix with, sealed into the k8s-base stack's config: a re-run is
         the rotation.
    credentials derived <row> record
         The same for an escrowed row nothing here can draw: make another one
         in the console the command prints the steps for, and hand it in. A
         value the registry already holds is recognized rather than filed a
         second time, so a re-run costs nothing.

  rotating the kit
    credentials kit rotate --into <new kit>
         Writes a *new* database, and re-wraps every escrow ciphertext to
         the successor recovery key. No production secret changes value, so
         the retired file is destroyable once the run is verified. An
         interrupted run is resumed by running it again with the same
         --into: the rows the successor holds are finished, not minted twice.

  looking without changing
    credentials derived check     every expected escrow row present, every
                                  ciphertext an age file, generations dense
    credentials derived ls        every derived credential, where its value
                                  comes from, and every slot it lands in
    credentials kit ls | show <entry>
    credentials root ls           which account roots this machine holds, and
                                  which layer of the chain each comes from
    credentials kit password remember
                                  stores the kit's master password in the
                                  desktop secret store, so a long run is not
                                  guarded by a password typed into it

See also: docs/credentials.md -- §2 the seeds, §3 the derived rows, §4 this order.
"""


def _k8s_base_writer_keys() -> list[str]:
    """The writer keys whose readers `k8s-base` declares, by name.

    The sitting that seals the cluster's own values seals each with `--only`,
    one run apiece. Read off the census rather than spelled, so a writer key
    that comes to be declared in `k8s-base` is named in the help without
    anyone editing it.
    """
    return [
        value.name
        for value in conventions.sealed.WRITER_KEYS_BY_SCOPE.values()
        if value.stack == conventions.STACK_NAMES.k8s_base
    ]


def _add_bundle_dir(command: argparse.ArgumentParser) -> None:
    """Say where the state backend's client bundle is.

    Every command that reaches a stack whose state is in the state backend
    needs it: a config command selects its stack in the backend, so writing
    a stack's configuration, reading it back, or reading its state means
    reaching the backend, which is this bundle plus the stack's passphrase:
    the stack passphrase or `physical`'s, each read from its workstation slot
    or, where the slot holds none, recovered with the kit, or, for an
    operator stack, the operator passphrase the acquisition chain finds. A
    stack whose state is committed, as the `state-backend` stack's
    is, needs no bundle, and a run without one refuses only the stacks in the
    backend (`pulumi_config.Stack.require_backend`).
    """
    _ = command.add_argument(
        '--bundle-dir',
        type=Path,
        default=workstation.bundle_dir(),
        help='the client certificates `state-backend` wrote, which reach the stacks whose state is in the backend',
    )


def _add_oci_mint_options(command: argparse.ArgumentParser, consumer: str) -> None:
    """The two arguments every OCI row that mints a stack's own compartment administrator takes.

    The seed the mint reads and the compartment it confines the result to are
    the same question for each consumer; where the rows differ is where the
    answer is delivered, which is what makes them separate subcommands.
    """
    _ = command.add_argument(
        '--entry',
        default=derived.OCI_SEED_ENTRY,
        help=f'the kit entry the seed is read from (default: {derived.OCI_SEED_ENTRY})',
    )
    # Optional because this repository does know it: `conventions` names one
    # compartment per consumer, and the mint creates the one that is not there
    # yet. The flag is for a tenancy that is not this installation's -- a
    # drill -- where those names mean nothing, which is why it also drops the
    # check holding the seed's tenancy against the recorded one.
    _ = command.add_argument(
        '--compartment',
        default=None,
        metavar='<ocid>',
        help=(
            'mint against this compartment instead of the one `conventions` names for '
            f'{consumer} ({conventions.OCI_TENANCY.compartments[consumer].name}), for a drill tenancy — '
            'which also drops the check that the seed belongs to the account `conventions` records'
        ),
    )


#: What `seed <member> create` does, in the three shapes a seed comes in: minted
#: with an account root, made in a console, or the recovery key generated here.
#: Written out because the tree is generated from the register's table, so the
#: text has to be chosen from the row rather than typed beside it.
_CREATE_FROM_ROOT = 'mint it from the account root (bring-up, or seed loss)'
_CREATE_MINTED = (
    'Mint this seed with the account root and write it into the kit. The root is looked up on this '
    "machine and prompted for when it is not here. Where `conventions` records that platform's account, "
    'the root is held against it before anything is created, so a root naming another account is refused '
    'rather than leaving principals and a live key behind in it. The entry is written whether or not the '
    'kit already holds one, which is what makes this the repair for a single lost seed; the walk that '
    'skips what is already there is `kit bootstrap`.'
)
_CREATE_CONSOLE = (
    'Print the steps that create this seed in a console -- its platform has no API that can -- and write '
    'what they produce into the kit: the secret itself, the public identifier that goes with it, and the '
    'file the platform hands over once, where there is one. What the console made is proven before the kit '
    "records it -- the permissions this seed needs, and, where `conventions` records that platform's "
    'account, that the seed can see it -- while the operator is still on the page that fixes either. The '
    'entry is written whether or not the kit already holds one; the walk that skips what is already there '
    'is `kit bootstrap`.'
)
_CREATE_RECOVERY = (
    'Generate the recovery keypair: the private half into the kit, the public recipient into '
    'escrow/RECIPIENTS, which is a file to commit. Every escrowed ciphertext is encrypted to that '
    'recipient and opens with nothing else, so both halves are refused if either already exists -- '
    'writing a second key here would lose every secret filed under the first. Replacing it deliberately '
    'is `kit rotate`, which re-encrypts the ciphertexts on its way.'
)


def build_parser() -> argparse.ArgumentParser:
    """The whole command tree, as data.

    Public because the tree is generated rather than written out: a test walks
    it and drives every leaf through `main`, so a register row that `main`
    cannot dispatch fails there rather than on an operator's first run. A
    second test walks it to render every `--help`, holding each against the
    rule that a help text explains itself (`tests/test_cli_help.py`).
    """
    parser = argparse.ArgumentParser(
        prog='credentials',
        description=__doc__,
        epilog=_ORDER,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _ = parser.add_argument(
        '--kdbx',
        type=Path,
        default=None,
        help=f'the offline kit to open (default: ${PATH_ENV}, else {workstation.kit_path()})',
    )
    _ = parser.add_argument(
        '--escrow',
        type=Path,
        default=None,
        help=f'where the escrowed ciphertexts are filed (default: {escrow.DIRECTORY}/ in this checkout)',
    )
    subjects = parser.add_subparsers(dest='subject', required=True, metavar='<subject>')

    # The account roots are not in the kit and not in any database this
    # repository opens: each is looked up through one chain -- desktop secret
    # store, token file, environment variable, prompt (`masters.py`). This
    # subject is how they get onto a machine, and the only thing that writes
    # them. Only the accounts a *script* authenticates as are here: a console
    # credential the system can hold instead is a §3 row delivered to its
    # stack (`devices.py`), not a root.
    root_subject = subjects.add_parser(
        'root',
        help='the credentials the provider accounts themselves are administered with',
        description=(
            'An account root is the credential an account is administered with. Nothing here mints one: '
            'each is made once in a provider console, and it exists so that a seed can be minted without '
            'it afterwards. Roots stay out of the kit, and every one of them is found the same way, first '
            'hit wins -- the desktop secret store, then a token file under the checkout, then an '
            'environment variable, then a prompt. `remember` puts each field in one of the two layers this '
            'machine can write -- the secret store, or the token file where there is no store -- so a mint '
            'that needs a root asks for nothing; a root nobody remembered costs a prompt rather than a '
            'failure, which is what makes a headless run possible.'
        ),
        epilog=_see_also('§2'),
    )
    roots = root_subject.add_subparsers(dest='member', required=True, metavar='<root>')
    root_listing = roots.add_parser(
        'ls',
        help='which roots this machine holds, and from which layer; prints no values',
        description=(
            'For every account root, name the layer each of its fields would be answered from -- the '
            'secret store, a token file or the environment -- or list the fields no layer holds at all. '
            'This is the answer to "will the next run stop and ask me something"; nothing is printed but '
            'those layer names.'
        ),
    )
    root_listing.set_defaults(action='ls')
    for account in masters.ROOTS.values():
        described = [field.describes for field in account.fields]
        # "a, b and c": the last item joined with `and`, everything before it
        # with commas. One `join` per separator rather than one expression
        # doing both.
        made_of = ' and '.join(filter(None, (', '.join(described[:-1]), described[-1])))
        root_cmd = roots.add_parser(
            account.member,
            help=account.title,
            description=(
                f'{account.title}, which is made of {made_of}. It is created in the account console and '
                'minted by nothing here, so these two verbs decide only whether this machine keeps a copy '
                'of it.'
            ),
        )
        root_verbs = root_cmd.add_subparsers(dest='action', required=True, metavar='<verb>')
        _ = root_verbs.add_parser(
            'remember',
            help='prompt for it and keep it on this machine',
            description=(
                'Print the console steps that create this root, ask for each of its fields, and keep each '
                'one in the desktop secret store -- or, on a machine with no secret store, in a `0600` '
                'token file under the checkout, the layer every lookup tries next. A value is kept because '
                'it was asked for here, never as a side effect of a run that happened to read it.'
            ),
        )
        _ = root_verbs.add_parser(
            'forget',
            help='remove it from the secret store and from its token file',
            description=(
                'Remove every field of this root from both layers this machine can write, since '
                '`remember` may have used either. An environment variable belongs to the shell that set '
                'it and is left alone. Finding nothing to remove is an error rather than a quiet success, '
                'so a mistyped root name says so.'
            ),
        )

    # The tree is generated from the register's table rather than written out,
    # so a seed that exists in the register and nowhere in the code shows up as
    # a subcommand that refuses to run -- not as a subcommand that is missing.
    seed_subject = subjects.add_parser(
        'seed',
        help='the long-lived credentials the offline kit holds, one member per row',
        description=(
            'A seed is a credential kept in the offline kit so that everything a stack runs on can be '
            'minted from it without reaching for an account root: one for each provider whose credentials '
            'are minted rather than made by hand, plus the recovery key the escrowed secrets are encrypted '
            'to. Each member below is one entry of the kit. `create` writes it, whether or not the kit '
            'already holds one -- minting it where the platform has an '
            'API for that, printing the console steps where it has none -- except the recovery key, '
            'which refuses a present row because every escrowed secret opens with that one key; and a '
            'seed that can mint its own successor also has `rotate`. A member listed here whose mint is '
            'not written refuses by name, so the register and the tree can be read against each other.'
        ),
        epilog=_see_also('§2'),
    )
    members = seed_subject.add_subparsers(dest='member', required=True, metavar='<member>')
    for seed in entries.SEEDS.values():
        member = members.add_parser(
            seed.member,
            help=f'mints {seed.mints}',
            description=(
                f'The kit entry `{seed.entry}`: its UserName holds {seed.identifier}, and '
                + (
                    f'the secret itself is a file, its attachment `{seed.attachment}`, with the Password left empty'
                    if seed.attachment
                    else 'its Password holds the secret itself'
                )
                + f'. It mints {seed.mints}. '
                + (
                    'It is generated here rather than obtained from anywhere, and its private half never '
                    'leaves the kit.'
                    if seed.member == 'recovery'
                    else (
                        'No API of that platform creates this one, so `create` prints the steps that make '
                        'it in a console and takes what they produce.'
                        if seed.manual
                        else 'Its platform can mint it, so no console visit is involved.'
                    )
                )
            ),
        )
        _ = member.add_argument(
            '--entry', default=seed.entry, help=f'the kit entry to read or write instead (default: {seed.entry})'
        )
        seed_verbs = member.add_subparsers(dest='action', required=True, metavar='<verb>')
        _ = seed_verbs.add_parser(
            'create',
            help='generate it here (bring-up, once)'
            if seed.member == 'recovery'
            else ('record the one a console makes (bring-up, or seed loss)' if seed.manual else _CREATE_FROM_ROOT),
            description=_CREATE_RECOVERY
            if seed.member == 'recovery'
            else (_CREATE_CONSOLE if seed.manual else _CREATE_MINTED),
        )
        if seed.mints_own_successor:
            _ = seed_verbs.add_parser(
                'rotate',
                help='have the seed mint and install its successor',
                description=(
                    'Sign as the seed itself to mint its replacement, write the replacement into the kit, '
                    'and retire the predecessor. The account root is not involved: a seed that can create '
                    'its own kind is exactly a seed that can rotate without one. Credentials already '
                    'minted from the predecessor keep working -- each is replaced by re-running its own '
                    'command.'
                ),
            )
        if seed.repair is not None:
            _ = seed_verbs.add_parser(seed.repair.verb, help=seed.repair.summary, description=seed.repair.detail)

    # The offline store itself, and the things done to the whole of it. Both
    # walks take the seed table in order, and both are resumed by re-running
    # them rather than by remembering where they stopped: `bootstrap` skips
    # what the kit already holds, and `rotate` opens the successor it was
    # writing and finishes each row already in it (`lifecycle.rotate`).
    kit_subject = subjects.add_parser(
        'kit',
        help='the offline store, and what is done to the whole of it',
        description=(
            'The kit is one KeePassXC database, kept offline, holding every seed and the recovery key the '
            'escrowed secrets are encrypted to -- and nothing a running cluster, a `pulumi` run or a CI job '
            'reads, so none of those opens it. Every `credentials` command but `root`, `derived ls` and '
            '`derived check` looks for it, and one that mints from a seed or recovers an escrowed value '
            'unlocks it; so do the `state-backend` commands that reach the CA or the backup identities. '
            '`--kdbx` or '
            '$KLUSTER_KDBX says where it is. The verbs here act '
            'on the whole of it: `bootstrap` fills one, `rotate` writes a successor, `rewrap` re-encrypts '
            'the escrow to the key it holds, and `ls`/`show` read it without disclosing a secret. The '
            'database is unlocked once per run, from the desktop secret store when `password remember` '
            'put it there and from a prompt otherwise.'
        ),
        epilog=_see_also('§2.1', '§4'),
    )
    kit_verbs = kit_subject.add_subparsers(dest='member', required=True, metavar='<verb>')

    boot = kit_verbs.add_parser(
        'bootstrap',
        help='fill a kit with every seed; creates the kit if absent',
        description=(
            'Create every seed the kit does not hold yet, and the kit itself if there is none. A row a platform '
            'can mint is minted; the rest stop and print the console steps that create them, so an interrupted '
            'run is resumed by running this again. The probe is of the kit alone: a row the kit holds is skipped '
            'whatever has become of the credential behind it at its platform, and replacing that one is '
            '`seed <member> create` -- for every row but the recovery key, which `seed recovery create` '
            'refuses and `kit rotate` replaces. Creating the recovery row also writes the public half of the '
            'recovery key to escrow/RECIPIENTS, which is a file to commit.'
        ),
    )
    boot.set_defaults(action='bootstrap')
    _ = boot.add_argument(
        '--only',
        default=None,
        metavar='<member>',
        help='create just this seed, if the kit does not hold it; `--only recovery` is how a kit that predates the escrow gets its key',
    )

    rot = kit_verbs.add_parser(
        'rotate',
        help='write a new kit in which every seed is replaced',
        description=(
            'Write a second database in which every seed has been replaced, leaving the one in hand '
            'untouched: a seed whose platform can mint its successor does so, and the rest print their '
            'console steps exactly as at bootstrap. Rotating the recovery key re-encrypts every escrowed '
            'ciphertext to the successor, so no production secret changes value and nothing has to be '
            're-deployed -- but the retired database opens the escrow no longer, which is what makes it '
            'destroyable once this run has been verified. A run that stopped part way is resumed by running '
            'the same command again: the successor it was writing is opened rather than created, each row '
            'already in it is finished (its predecessor retired, nothing minted or pasted twice), and the rest '
            'are rotated as before.'
        ),
    )
    rot.set_defaults(action='rotate')
    _ = rot.add_argument(
        '--into',
        type=Path,
        required=True,
        help=(
            "the successor kit: created when absent; an existing file must be this kit's own successor, "
            'which is how an interrupted rotation is resumed -- re-run the same command'
        ),
    )
    _ = rot.add_argument('--only', default=None, metavar='<member>', help='rotate just this seed into the successor')

    rewrap = kit_verbs.add_parser(
        'rewrap',
        help='re-encrypt every escrowed ciphertext to the recipients now on file',
        description=(
            'Open every ciphertext under escrow/ with the recovery key this kit holds, and write each back '
            'encrypted to whatever escrow/RECIPIENTS already names. No plaintext changes, so no consumer is '
            "touched. Its job is a recipients file edited by hand -- a custodian's recipient added beside "
            'the one in hand -- while every ciphertext is still under the key this kit holds. It opens with '
            'that one key, so it does not finish a rotation that stopped part way through: that is `kit '
            'rotate --into` the same file, run again. A run that would leave the registry with nothing in '
            'hand able to open it is refused.'
        ),
    )
    rewrap.set_defaults(action='rewrap')

    kit_listing = kit_verbs.add_parser(
        'ls',
        help='list the entry paths this kit holds',
        description=(
            'Print the path of every entry in the kit, one per line, which is how a row is addressed '
            'everywhere else in this tree. Opening the database is all this needs; no field of any entry '
            'is read, so nothing secret can be printed.'
        ),
    )
    kit_listing.set_defaults(action='ls')
    _ = kit_listing.add_argument(
        'group', nargs='?', default='/', help='list this group alone, e.g. `seeds` (default: the whole kit)'
    )
    show = kit_verbs.add_parser(
        'show',
        help="an entry's non-secret fields",
        description=(
            "Print one entry's Title, UserName, URL and Notes -- the fields that are not the secret. It is "
            'the way to check that a row holds the identifier it should (a key id, an OCID, an age '
            'recipient) without disclosing anything. The password, the attachments and the protected '
            'attributes are not printed by any command here.'
        ),
    )
    show.set_defaults(action='show')
    _ = show.add_argument('entry', help='the entry path, as `kit ls` prints it')

    # The kit is the one database a run opens, and a bring-up holds it open
    # for minutes; guarding that with a password typed into an unwatched
    # process is what this avoids.
    password = kit_verbs.add_parser(
        'password',
        help="this database's master password, as this machine holds it",
        description=(
            "The kit's own master password, which every command here has to have before it can read a "
            'row. It is asked for once per run; remembering it in the desktop secret store means a long '
            'bring-up is not guarded by a password typed into an unwatched terminal. This is about this '
            'machine alone -- neither verb changes the password the database is encrypted with.'
        ),
    )
    password_verbs = password.add_subparsers(dest='action', required=True, metavar='<verb>')
    _ = password_verbs.add_parser(
        'remember',
        help="store this database's master password in the desktop secret store",
        description=(
            'Ask for the master password, prove it opens this database, and only then store it under the '
            "database's file name in the desktop secret store, where the file finds it from any directory it "
            'sits in. Proving it first is the point: a remembered password that does not work is worse than '
            'none, because every later run tries it before falling back to the prompt.'
        ),
    )
    _ = password_verbs.add_parser(
        'forget',
        help='remove it from the secret store',
        description=(
            "Drop this machine's stored copy of the master password. The database is untouched and still "
            'opens with the same password; the next run asks for it again.'
        ),
    )

    # The other half of the register: the per-consumer rows. Each is named here
    # exactly as the slot map names it (`slots.py`), so a row has one spelling
    # across the tree, the map and the register's tables. What differs between
    # rows is the verb, because what differs between them is how the value
    # comes into being: `mint` for a row a seed mints, `generate`/`import`/
    # `recover` for a row drawn here and escrowed, and `record` for a row a
    # person makes -- delivered into the stack that authenticates with it, or
    # escrowed where nothing reads it yet.
    #
    # A row joins the tree when it has a slot to be delivered into -- a mint
    # with nowhere to deliver would park a secret, which is the one thing the
    # register forbids outright.
    derived_subject = subjects.add_parser(
        'derived',
        help='the credentials each consumer runs on, one row each, and the map of them',
        description=(
            'One row per credential a consumer actually runs on, named here as the slot map names it. The '
            'verb a row has says how its value comes into being. `mint` asks a platform for a fresh '
            "credential, signing as the seed, and writes it into the consumer's slot in the same run -- "
            'so re-running one is how it is rotated. `generate`, `import` and `recover` belong to a row '
            'nothing external can mint: it is random, made here, and escrowed -- encrypted to the '
            "recovery key's public half and committed as a ciphertext under escrow/. `record` belongs to "
            'a row this system does not produce -- made by a person in a console, where no API of that '
            'platform makes one, drawn by hand, where no console does, or carried from the legacy cluster: '
            'it prints the steps and takes what they produce, into the stack that authenticates with the '
            'value, into the escrow where a row whose consumer is not built yet rests, or sealed to the '
            'cluster. A value the cluster consumes is sealed to the '
            "cluster's certificate with kubeseal and written, as ciphertext anyone may read, into the "
            'configuration of the stack that declares it; `seal` writes that copy for a row recorded before '
            'the cluster existed, and for an escrowed row the cluster consumes, from the escrow. `ls`, '
            "`check` and `sync` act on the map rather than on one row. The physical stack's OCI row also has "
            'the verbs that spend its credential: the OCI calls a recovery procedure makes outside the program.'
        ),
        epilog=_see_also('§3'),
    )
    rows = derived_subject.add_subparsers(dest='member', required=True, metavar='<row>')

    # Three verbs about the whole map rather than about one row of it.
    derived_listing = rows.add_parser(
        'ls',
        help='the whole slot map; needs no kit, no token and no network',
        description=(
            'Print every row of the map: where its value comes from, every slot it is delivered into, and '
            'what is still missing for the rows whose consumer is not built yet. The map is a checked-in '
            'file, so this reads no credential of any kind -- it works in a fresh clone, with no kit, no '
            'token and no network.'
        ),
    )
    derived_listing.set_defaults(action='ls')
    checking = rows.add_parser(
        'check',
        help='what the escrow is missing or holds malformed; needs no kit',
        description=(
            'Hold the escrow/ directory against the rows that are expected to be in it: a ciphertext for '
            'every escrowed row, each one really an age file, generations numbered densely from the '
            'first, every line of escrow/RECIPIENTS one the pinned `age` accepts as a recipient, and the '
            "appliance's backup recipients file, where there is one, naming exactly the escrowed generations "
            'its dumps are encrypted to. Every '
            'problem is reported rather than the first, because a registry is checked to learn what is '
            'wrong with it. Nothing is decrypted, so this needs no kit -- it is the one command a stranger '
            'to the system can run, with `age` on PATH.'
        ),
    )
    checking.set_defaults(action='check')
    syncing = rows.add_parser(
        'sync',
        help='copy the rows whose value lives elsewhere into their GitHub secrets and stack configs',
        description=(
            'Fill the GitHub secrets of the rows whose value can be obtained here again and copied in: an '
            'escrowed secret, recovered with the kit; the `ci` client bundle, issued afresh under the '
            'escrowed CA on every run, so the one CI held is replaced and keeps working until it expires; a '
            'value generated inside a stack and read back out of its state; a constant this repository '
            'records, for a workflow input that can only be a secret; and a value that is typed in because '
            'this slot is the only place it is stored. A row read out of a stack whose secrets another stack '
            "cannot open is copied into that other stack's committed configuration as well -- the kubeconfig, "
            "from physical's state into k8s-base's and apps's -- and a stack already holding the value is left "
            'alone, so the file to commit changes only when the value did. The same copy writes the '
            f"workstation's kubeconfig, at {lib_workstation.KUBECONFIG_NAME}, mode 0600, and leaves a file "
            'already holding the value alone. Resolve, push, verify, per row, so a '
            'first fill and a refill after a channel is lost are one command. '
            'A row born into its slot is out of scope: a minted credential is disclosed once, to the call that '
            'creates it, so its own `mint` fills its slot in the same run and asking again would produce a '
            'different credential. Naming one is refused rather than silently doing nothing.'
        ),
    )
    syncing.set_defaults(action='sync')
    _ = syncing.add_argument(
        '--only', default=None, metavar='<row>', help='one row of the map; `derived ls` names them'
    )
    _add_bundle_dir(syncing)

    # In bring-up order, which is the order an operator meets them in.
    #
    # No row takes a `--stack`. What each mints is named after the row and the
    # mint retires everything else of that name, so a delivery aimed elsewhere
    # would revoke the real stack's live credential on its way to filling
    # another stack's slot (`derived.py`). The zones row fills every stack its
    # slot map row names in one delivery, for the same reason.
    appliance_key = rows.add_parser(
        derived.OCI_STATE_BACKEND_ROW,
        help="the state-backend appliance's own OCI key",
        description=(
            'The OCI credential the state-backend stack builds its OCI provider with, delivered into that '
            "stack's committed configuration like every other stack's."
        ),
    )
    appliance_verbs = appliance_key.add_subparsers(dest='action', required=True, metavar='<verb>')
    appliance_mint = appliance_verbs.add_parser(
        'mint',
        help="mint the user, group, policy and key from the seed into the state-backend stack's config",
        description=(
            'Sign as the OCI seed to create a user, its group, its policy and its API key, confined to '
            "the appliance's own compartment, and write the signing configuration into the state-backend "
            "stack's config as three encrypted values. The compartment comes from `conventions` and is created "
            'if it is not there yet, so nothing has to be prepared in a console first. Refused before anything '
            'is minted while the stack has no checkpoint. A previous key of the same name is retired once the '
            'new one answers *and* the config holds it, so a run that fails to write the config leaves the '
            'working key alone; re-running this is the rotation.'
        ),
    )
    _add_oci_mint_options(appliance_mint, conventions.STATE_BACKEND)
    _add_bundle_dir(appliance_mint)

    zones_row = rows.add_parser(
        derived.ZONES_ROW,
        help='the zone-scoped Cloudflare provider token',
        description=(
            'The token the Cloudflare providers of the dns and apps stacks sign with. It carries record '
            "edit on the installation's zones and nothing else, so widening it means adding a zone to the "
            "installation's list and running the mint again."
        ),
    )
    zones_verbs = zones_row.add_subparsers(dest='action', required=True, metavar='<verb>')
    zones_mint = zones_verbs.add_parser(
        'mint',
        help='mint it from the seed into the config secret of every stack that reads it',
        description=(
            'Open the Cloudflare seed in the kit, look up the ids of the zones this installation owns, '
            'mint a token scoped to exactly those, and write it as an encrypted value into the config of '
            'every stack the slot map names for the row (dns and apps); any of them but dns must already '
            'exist. The account those zones live in is not written beside it: that is a fact this '
            'program holds in `conventions`, and the mint holds the account it minted in against it and '
            'refuses on a mismatch. The push is read back before the run succeeds, and the committed '
            'files are the delivery, so the change has to be committed afterwards. A live token of the '
            'same name is retired once its successor is verified and every config has taken it, so a push '
            'that fails leaves the working token alone.'
        ),
    )
    _ = zones_mint.add_argument(
        '--entry',
        default=derived.CLOUDFLARE_SEED_ENTRY,
        help=f'the kit entry the seed is read from (default: {derived.CLOUDFLARE_SEED_ENTRY})',
    )
    _add_bundle_dir(zones_mint)

    gateway_acme = rows.add_parser(
        derived.GATEWAY_ACME_ROW,
        help="the gateway's own ACME token",
        description=(
            'The token the gateway answers DNS-01 challenges with, for the certificates it issues for its '
            'own vhosts. A second token from the same Cloudflare seed, kept apart from the cluster '
            "issuer's on purpose: two issuers that have to survive each other's outage do not share a "
            'credential, and the device holding this one is the machine the cluster cannot re-seal. Its '
            'scope is the zones those vhosts are served under, and no others. Which stack takes it is '
            'not a choice -- the token is named after this row, and minting retires every other token of '
            'that name.'
        ),
    )
    gateway_acme_verbs = gateway_acme.add_subparsers(dest='action', required=True, metavar='<verb>')
    gateway_acme_mint = gateway_acme_verbs.add_parser(
        'mint',
        help="mint it from the seed into the physical stack's config secret",
        description=(
            'Open the Cloudflare seed in the kit, look up the ids of the zones the gateway issues in, mint '
            'a token scoped to exactly those, and write it into the stack config as an encrypted value. '
            'The stack writes it onto the device beside the container units that read it, so the run ends '
            'at the committed file and the change has to be committed afterwards. The new token proves it '
            'can see those zones, as itself, and the config takes it, before a live token of the same name '
            'is retired -- so a push that fails costs a re-run rather than the working token. Re-running '
            'this is the rotation.'
        ),
    )
    _ = gateway_acme_mint.add_argument(
        '--entry',
        default=derived.CLOUDFLARE_SEED_ENTRY,
        help=f'the kit entry the seed is read from (default: {derived.CLOUDFLARE_SEED_ENTRY})',
    )
    _add_bundle_dir(gateway_acme_mint)

    dns01 = rows.add_parser(
        derived.DNS01_ROW,
        help="cert-manager's DNS-01 token, sealed to the cluster",
        description=(
            "The token the cluster's certificate issuer answers DNS-01 challenges with. A third token from the "
            "Cloudflare seed, apart from the gateway's: two issuers that have to survive each other's outage "
            'do not share a credential. Its scope is the zones the cluster serves -- the primary zone, and every '
            'zone a route publishes in -- the same set the cluster issues a certificate for each of. Cloudflare '
            'scopes a token to zones and not to records, so it can edit every record in those zones although '
            'it needs only the challenge records. Its one consumer is in the cluster, so it is sealed to the '
            "cluster's certificate rather than written as a stack secret."
        ),
    )
    dns01_verbs = dns01.add_subparsers(dest='action', required=True, metavar='<verb>')
    dns01_mint = dns01_verbs.add_parser(
        'mint',
        help="mint it from the seed and seal it into the k8s-base stack's config",
        description=(
            "Fetch the sealing certificate from the cluster's sealed-secrets controller, with the kubeconfig "
            "in the physical stack's state; open the Cloudflare seed in the kit; mint a token scoped to the "
            'zones the cluster serves; seal it with kubeseal for the Secret the issuer reads, bound to that '
            "Secret's name and namespace; and write the ciphertext in the clear into the config of the stack "
            'that declares the issuer, reading it back. Everything that can refuse -- the cluster, the stack, '
            'the account -- refuses before the token exists. A live token of the same name is retired only once '
            'the ciphertext is written, so a run that fails leaves the working token alone. The stack file is '
            'then committed, and the next apply hands the issuer the new token. Re-running this is the rotation.'
        ),
    )
    _ = dns01_mint.add_argument(
        '--entry',
        default=derived.CLOUDFLARE_SEED_ENTRY,
        help=f'the kit entry the seed is read from (default: {derived.CLOUDFLARE_SEED_ENTRY})',
    )
    _add_bundle_dir(dns01_mint)

    metrics = rows.add_parser(
        derived.OCI_METRICS_ROW,
        help="the OCI key the cluster reads the block volumes' metrics with, sealed to the cluster",
        description=(
            "The OCI credential the cluster's block-volume metrics pull signs with: its own IAM user, whose one "
            "statement reads the metrics OCI publishes for the block and boot volumes of the physical stack's "
            'compartment, and nothing else -- not the volumes themselves, nothing in the tenancy, nothing its '
            'policy lets it change; like every OCI user, it manages its own API keys. Its one consumer is in the '
            "cluster, so it is sealed to the cluster's certificate rather than "
            'written as a stack secret. Which stack takes it is not a choice -- the user is named after its role, '
            'and minting retires every other key of that name.'
        ),
    )
    metrics_verbs = metrics.add_subparsers(dest='action', required=True, metavar='<verb>')
    metrics_mint = metrics_verbs.add_parser(
        'mint',
        help="mint the user, group, policy and key from the seed and seal them into the k8s-base stack's config",
        description=(
            "Fetch the sealing certificate from the cluster's sealed-secrets controller, with the kubeconfig in "
            "the physical stack's state; sign as the OCI seed to create the user, its group and the policy that "
            "lets that group read the block-volume metrics of the physical stack's compartment, and a key, which "
            'is used before anything else happens to it; seal the user, the fingerprint and the key with kubeseal '
            "for the Secret the pull reads, bound to that Secret's name and namespace; and write the ciphertext in "
            'the clear into the config of the stack that declares the pull, reading it back. The tenancy, the '
            'region and the compartment do not travel with the credential: each is a constant `conventions` '
            'names. Everything that can refuse -- the cluster, the stack, a compartment not recorded yet, the '
            'account -- refuses before the key exists, and a live key of the same name is retired only once the '
            'ciphertext is written. The stack file is then committed. Re-running this is the rotation.'
        ),
    )
    _ = metrics_mint.add_argument(
        '--entry',
        default=derived.OCI_SEED_ENTRY,
        help=f'the kit entry the seed is read from (default: {derived.OCI_SEED_ENTRY})',
    )
    _add_bundle_dir(metrics_mint)

    writer = rows.add_parser(
        derived.B2_WRITER_ROW,
        help="the backup bucket's writer keys, sealed to the cluster",
        description=(
            "The keys VolSync, barman and vmbackup write a namespace's backups with: one per family of each "
            "namespace the census of backed namespaces names, each confined to that family's prefix of the "
            'namespace on the backup bucket, with no capability to delete. The physical stack mints them from the '
            'B2 management key and keeps them in its state; their consumers are in the cluster, so they reach it '
            'sealed.'
        ),
    )
    writer_verbs = writer.add_subparsers(dest='action', required=True, metavar='<verb>')
    writer_seal = writer_verbs.add_parser(
        'seal',
        help='seal every writer key physical holds into the config of the stack that reads it',
        description=(
            "Fetch the sealing certificate from the cluster's sealed-secrets controller, with the kubeconfig in "
            "the physical stack's state; read each writer key out of that state, under the physical stack's own "
            "passphrase: the etcd snapshots' key, and each backed namespace's keys; seal each with kubeseal, a "
            "backed namespace's namespace-wide, so that every Secret of its namespace that carries it opens it "
            "under its own name, and the etcd snapshots' strict; and write the ciphertext in the clear into the "
            'config of the stack that declares what reads it, apps or k8s-base, reading it back. A key physical '
            'does not hold yet refuses the run before anything is written. Then commit the config. Every run '
            'writes fresh ciphertext.'
        ),
    )
    _ = writer_seal.add_argument(
        '--only',
        choices=[value.name for value in conventions.sealed.WRITER_KEYS_BY_SCOPE.values()],
        default=None,
        metavar='<value>',
        help=(
            "seal this writer key alone; the sitting that seals the cluster's own values seals each key whose "
            f'readers k8s-base declares this way: {", ".join(_k8s_base_writer_keys())}'
        ),
    )
    _add_bundle_dir(writer_seal)

    reader = rows.add_parser(
        derived.B2_READER_ROW,
        help="the backup bucket's read-only keys, sealed to the cluster",
        description=(
            "The keys that read a prefix of the backup bucket back and write nothing: the etcd snapshots' reader, "
            'which lists the snapshots and downloads one, and which the etcd restore-verify reads the newest '
            "snapshot with. It is a key apart from the uploader's, so that nothing that reads the snapshots can "
            'write one. The physical stack mints it from the B2 management key and keeps it in its state; its '
            'consumer is in the cluster, so it reaches it sealed.'
        ),
    )
    reader_verbs = reader.add_subparsers(dest='action', required=True, metavar='<verb>')
    reader_seal = reader_verbs.add_parser(
        'seal',
        help='seal every read-only key physical holds into the config of the stack that reads it',
        description=(
            "Fetch the sealing certificate from the cluster's sealed-secrets controller, with the kubeconfig in "
            "the physical stack's state; read each read-only key out of that state, under the physical stack's "
            'own passphrase, with no kit; seal each with kubeseal, strict, for the one Secret that reads it; and '
            'write the ciphertext in the clear into the config of the stack that declares that Secret, k8s-base, '
            'reading it back. A key physical does not hold yet refuses the run before anything is written. Then '
            'commit the config. Every run writes fresh ciphertext.'
        ),
    )
    _ = reader_seal.add_argument(
        '--only',
        choices=[value.name for value in conventions.sealed.READER_KEYS_BY_SCOPE.values()],
        default=None,
        metavar='<value>',
        help='seal this read-only key alone',
    )
    _add_bundle_dir(reader_seal)

    physical_key = rows.add_parser(
        derived.OCI_PHYSICAL_ROW,
        help="the physical stack's OCI user and API key",
        description=(
            'The OCI credential the physical stack acts with: its own IAM user, administering one '
            'compartment and, in the tenancy, only the quota and budget its guardrails need. Which stack takes it is not a choice -- the user is '
            'named after this row, and minting retires every other key of that name.'
        ),
    )
    physical_verbs = physical_key.add_subparsers(dest='action', required=True, metavar='<verb>')
    physical_mint = physical_verbs.add_parser(
        'mint',
        help="mint the user, group, policy and key from the seed into that stack's config secrets",
        description=(
            'Sign as the OCI seed to create the compartment this stack acts in, the user, its group and '
            "the policy that confines that group to the compartment and the guardrails' tenancy families, "
            'then write the signing configuration '
            "into the stack's committed config: the user, the fingerprint and the private key, all "
            'encrypted. The tenancy, the region and the compartment do not travel with the credential -- '
            'each is a constant `conventions` names, and the stack reads it there; a compartment created '
            'here for the first time is printed, to be recorded in that file and committed. '
            'Commit the config afterwards; re-running this is the rotation.'
        ),
    )
    _add_oci_mint_options(physical_mint, conventions.PHYSICAL)
    _add_bundle_dir(physical_mint)
    # The calls a recovery procedure makes by hand, signed as the credential
    # this row delivers. They need no kit: the key is read out of the stack's
    # configuration with its passphrase's workstation slot (`oci_recovery`).
    spending = (
        "Signs as the physical stack's own OCI user, its user and private key read out of that stack's "
        'configuration with the passphrase in its workstation slot; no kit is opened. The key goes to '
        'the SDK in memory and is never written or printed. Every call is logged before it is made, and a '
        'refusal from OCI is reported with its status, code, message and request id.'
    )
    physical_terminate = physical_verbs.add_parser(
        'terminate',
        help='terminate instances with their boot volumes, waiting for each to be gone',
        description=(
            'Terminate each instance named, in order, with its boot volume deleted: find the boot volume while '
            'it is still attached, terminate, wait for the work request OCI answers with to end -- a few '
            'minutes -- and then for the instance and the boot volume to read TERMINATED. A work request that '
            'ends anywhere but SUCCEEDED stops the run, naming its status and every error OCI recorded on it, '
            'and no later instance is touched. An instance already TERMINATED is read and left. Prints one '
            'reading per instance and per boot volume. ' + spending
        ),
    )
    _ = physical_terminate.add_argument('ocid', nargs='+', help='the OCID of an instance')
    physical_read = physical_verbs.add_parser(
        'read',
        help='print the state of instances, public IPs, volumes and boot volumes',
        description=(
            "Print one line per OCID: its kind, display name, OCID and lifecycle state, read off the OCID's own "
            'resource type -- an instance (with its shape and size), a public IP (with its address, lifetime '
            'and the entity it is assigned to), a block volume (with the instances it is attached to) or a '
            'boot volume. A resource OCI answers it does not hold reads `absent`. ' + spending
        ),
    )
    _ = physical_read.add_argument('ocid', nargs='+', help='the OCID of an instance, public IP, volume or boot volume')
    physical_detach = physical_verbs.add_parser(
        'detach',
        help='detach block volumes from their instances, waiting for each attachment to read DETACHED',
        description=(
            'Detach each block volume named from the instance it is attached to, wait for the work request to '
            "end and the attachment to read DETACHED, and print the volume's reading. A volume attached to no "
            'instance is read and left; one attached to several is refused. ' + spending
        ),
    )
    _ = physical_detach.add_argument('ocid', nargs='+', help='the OCID of a block volume')
    for spender in (physical_terminate, physical_read, physical_detach):
        _add_bundle_dir(spender)

    management_key = rows.add_parser(
        derived.B2_MANAGEMENT_ROW,
        help='the B2 bucket and lifecycle admin key',
        description=(
            'The B2 key the physical stack administers buckets and their lifecycle rules with. It carries '
            'no file capability at all: the credential that manages the backup buckets cannot read a byte '
            'out of them.'
        ),
    )
    management_verbs = management_key.add_subparsers(dest='action', required=True, metavar='<verb>')
    management_mint = management_verbs.add_parser(
        'mint',
        help="mint it from the seed into the physical stack's config secret",
        description=(
            'Sign as the B2 seed to create a fresh management key, and write both halves into the stack '
            'config as encrypted values -- the id names the one key of that name the account holds, and '
            'the pair is one credential. The key of that name that was live before is retired once the '
            'successor is verified and the config has taken it, so a push that fails leaves the working '
            'key alone and re-running this is the rotation. Commit the config afterwards.'
        ),
    )
    _ = management_mint.add_argument(
        '--entry',
        default=derived.B2_SEED_ENTRY,
        help=f'the kit entry the seed is read from (default: {derived.B2_SEED_ENTRY})',
    )
    _add_bundle_dir(management_mint)

    # The `state-backend` stack's rows: the stable keys its program renders
    # the box from, each into that stack's committed configuration, which
    # the operator passphrase encrypts. None creates the stack: its first
    # `stack init` is the driver's, and each refuses until the checkpoint
    # it writes is there (`derived.py`).
    appliance_management = rows.add_parser(
        derived.B2_STATE_BACKEND_MANAGEMENT_ROW,
        help="the state-backend stack's own B2 bucket and key admin key",
        description=(
            'The B2 key the state-backend stack declares the dump bucket and the dump key with. The same '
            "capabilities as the physical stack's management key, and no file capability at all, under a "
            'name of its own: a mint retires every other key of its name, so one name for both would have '
            "each stack's mint revoke the other's key."
        ),
    )
    appliance_management_verbs = appliance_management.add_subparsers(dest='action', required=True, metavar='<verb>')
    appliance_management_mint = appliance_management_verbs.add_parser(
        'mint',
        help="mint it from the seed into the state-backend stack's config secret",
        description=(
            'Sign as the B2 seed to create a fresh management key for the state-backend stack, and write both '
            'halves into its config as encrypted values. The key of that name that was live before is retired '
            'once the successor is verified and the config has taken it, so re-running this is the rotation. '
            'Refused before anything is minted while the stack has no checkpoint: `operator-stack '
            'state-backend pulumi stack init` creates it. Commit the config afterwards.'
        ),
    )
    _ = appliance_management_mint.add_argument(
        '--entry',
        default=derived.B2_SEED_ENTRY,
        help=f'the kit entry the seed is read from (default: {derived.B2_SEED_ENTRY})',
    )
    _add_bundle_dir(appliance_management_mint)

    appliance_server = rows.add_parser(
        derived.STATE_BACKEND_SERVER_ROW,
        help="the state-backend appliance's TLS server key and certificate",
        description=(
            "The key and certificate the appliance's pooler serves TLS with, issued from the escrowed "
            'state-backend CA for the address clients dial, and the CA certificate beside them.'
        ),
    )
    appliance_server_verbs = appliance_server.add_subparsers(dest='action', required=True, metavar='<verb>')
    appliance_server_issue = appliance_server_verbs.add_parser(
        'issue',
        help="issue them from the escrowed CA into the state-backend stack's config",
        description=(
            "Recover the CA with the kit, issue a server key and certificate for the appliance's address, "
            "and write the key into the state-backend stack's config as an encrypted value and the "
            'certificate and the CA certificate beside it in the clear. The box serves them from the '
            'replacement that carries them, and the one it serves now stays valid until then; re-running this '
            'is the reissue. Refused while the stack has no checkpoint. Commit the config afterwards.'
        ),
    )
    _add_bundle_dir(appliance_server_issue)

    appliance_host_key = rows.add_parser(
        derived.STATE_BACKEND_HOST_KEY_ROW,
        help="the state-backend appliance's SSH host key",
        description=(
            "The ed25519 key the appliance's sshd identifies itself with. Drawn here rather than on the box, "
            'so it is the same across replacements and its pin is known before a box boots with it.'
        ),
    )
    appliance_host_key_verbs = appliance_host_key.add_subparsers(dest='action', required=True, metavar='<verb>')
    appliance_host_key_generate = appliance_host_key_verbs.add_parser(
        'generate',
        help="draw it: the private half into the stack's config, the public half into a committed file",
        description=(
            "Draw a fresh ed25519 key, write its private half into the state-backend stack's config as an "
            'encrypted value and read it back, and then write its public half to '
            f'`src/kluster/lib/state_backend/machine/{derived.HOST_KEY_FILE.name}`, a file to commit with the '
            'config. The box carries it from its next replacement; re-running this is the rotation. Refused '
            'while the stack has no checkpoint.'
        ),
    )
    _add_bundle_dir(appliance_host_key_generate)

    # The state table's daily upkeep runs in the cluster, so its client
    # bundle is sealed to the cluster rather than written into a slot of its
    # own; it is issued from the escrowed CA as the server's certificate is.
    appliance_upkeep = rows.add_parser(
        derived.STATE_BACKEND_UPKEEP_ROW,
        help="the client bundle the state table's daily upkeep reaches the state backend with, sealed to the cluster",
        description=(
            "A client certificate for the role upkeep, its key, the CA's certificate and the connection string "
            "for the appliance's address: what the cluster's daily upkeep of the state table connects with. The "
            'role reads and deletes rows of the state table and can do nothing more to it. Its one consumer is in the '
            "cluster, so it is sealed to the cluster's certificate rather than written into a slot."
        ),
    )
    appliance_upkeep_verbs = appliance_upkeep.add_subparsers(dest='action', required=True, metavar='<verb>')
    appliance_upkeep_seal = appliance_upkeep_verbs.add_parser(
        'seal',
        help="issue a fresh bundle from the escrowed CA and seal it into the k8s-base stack's config",
        description=(
            "Fetch the sealing certificate from the cluster's sealed-secrets controller, with the kubeconfig in "
            "the physical stack's state; recover the CA with the kit and issue a fresh upkeep certificate and "
            "key for the appliance's address; seal each part of the bundle with kubeseal for the Secret the "
            "upkeep mounts, bound to that Secret's name and namespace, under the name the part has in a bundle "
            'directory; and write the ciphertext in the clear into the config of the stack that declares the '
            'upkeep, reading it back. The cluster and the stack refuse before the kit is opened. The stack file '
            'is then committed. Re-running this is the rotation; the leaf sealed before stays valid until it '
            'expires.'
        ),
    )
    _add_bundle_dir(appliance_upkeep_seal)

    # The drill's age key, drawn here and escrowed nowhere, as the host key
    # above is: its private half lands in the ops repository's Environment
    # through the GitHub sink, its public half in a committed file the
    # appliance's recipient list appends (`derived.py`).
    drill_identity = rows.add_parser(
        derived.DRILL_AGE_IDENTITY_ROW,
        help='the age key the unattended rebuild drill opens the newest dump with',
        description=(
            'The age identity the ops repository holds for the state-backend rebuild drill. Its public half is '
            'a recipient every dump is encrypted to, after the escrowed backup generations; its private '
            'half is an Environment secret in the ops repository and nothing else -- not a kit row and not an '
            'escrow ciphertext, because every dump it opens also opens with an escrowed generation, so losing '
            'it costs a fresh key and a replacement of the box rather than a byte of data.'
        ),
    )
    drill_identity_verbs = drill_identity.add_subparsers(dest='action', required=True, metavar='<verb>')
    drill_identity_generate = drill_identity_verbs.add_parser(
        'generate',
        help='draw it: the private half into the ops-repo Environment, the public half into the recipient file',
        description=(
            "Draw a fresh age identity, push its private half into the ops repository's `drill` Environment as "
            f'`{derived.DRILL_AGE_IDENTITY_SLOT.name}` -- authenticating as the GitHub admin token, read back out '
            "of the github stack's config -- and, once the listing shows the push landed, write the public half "
            f'to `src/kluster/lib/state_backend/machine/{appliance_config.DRILL_RECIPIENT}`, which is a '
            'file to commit. The private half exists in this process, on `gh` standard input and in the '
            'Environment; nothing on disk ever holds it. A recipient already on file refuses a second run: the '
            'file is the one durable trace of a key in service, and `--rotate` is how its successor is drawn. '
            'Either way the appliance encrypts to the new recipient only after `operator-stack state-backend '
            "up --force` -- the recipient list is part of the box's bill of materials, so the plain run names "
            'the replacement and stops -- which dumps the box, replaces it and restores into the new one.'
        ),
    )
    _ = drill_identity_generate.add_argument(
        '--rotate',
        action='store_true',
        help='replace the key in service: overwrite the Environment secret and the recipient on file',
    )
    _add_bundle_dir(drill_identity_generate)

    # The etcd restore-verify's age key, drawn here and escrowed nowhere, as
    # the drill's is; its consumer is in the cluster, so its private half is
    # sealed to the cluster and its public half lands in a committed file
    # for the etcd snapshots to be encrypted to (`derived.py`).
    etcd_drill_identity = rows.add_parser(
        derived.ETCD_DRILL_AGE_IDENTITY_ROW,
        help='the age key the daily etcd restore-verify opens the newest snapshot with',
        description=(
            "The age identity the cluster's etcd restore-verify holds. Its public half is committed for the etcd "
            'snapshots to be encrypted to, beside the escrowed backup generations; its private half is sealed to '
            "the cluster for the verify's Secret and is in no kit row and no escrow ciphertext, because every "
            'snapshot it opens also opens with an escrowed generation, so losing it costs a fresh key rather '
            "than a snapshot. It is a key of its own rather than the state-backend drill's, which would open "
            'every state dump besides.'
        ),
    )
    etcd_drill_identity_verbs = etcd_drill_identity.add_subparsers(dest='action', required=True, metavar='<verb>')
    etcd_drill_identity_generate = etcd_drill_identity_verbs.add_parser(
        'generate',
        help="draw it: the private half sealed into the k8s-base stack's config, the public half into a file",
        description=(
            "Fetch the sealing certificate from the cluster's sealed-secrets controller, with the kubeconfig in "
            "the physical stack's state, and hold the k8s-base stack to exist; then draw a fresh age identity, "
            'seal it with kubeseal for the Secret the verify reads, bound to that name and namespace, write the '
            "ciphertext in the clear into the k8s-base stack's config and read it back, and only then write the "
            f'public half to `src/kluster/conventions/{derived.ETCD_DRILL_RECIPIENT_FILE.name}`, a file to commit '
            "with the stack file. Both stacks are opened under their passphrases' workstation slots, and nothing is "
            'read from the kit. '
            'Re-running this is the rotation, and is the seal again after a rebuild of the cluster: the '
            'private half cannot be read back, so each run draws a fresh identity over both halves.'
        ),
    )
    _add_bundle_dir(etcd_drill_identity_generate)

    # The drill's other row: two mints the rows above already run, aimed at
    # the drill's own boundaries, every carrier into the same Environment
    # through the sink. No `--compartment`: the drill compartment is a
    # recorded name in the recorded tenancy, and the mint is held to it.
    drill_credentials = rows.add_parser(
        derived.DRILL_CREDENTIALS_ROW,
        help="the rebuild drill's OCI key over its own compartment and B2 key over the dump prefix",
        description=(
            'The provider credentials the state-backend rebuild drill runs on, beside the age identity above: '
            'an OCI user administering the drill compartment and a stranger outside it, and a B2 key that lists '
            "and reads the dump prefix and can write nothing. Both land in the ops repository's `drill` "
            'Environment and nowhere else. Rotating either is re-running this; the compartment is the one '
            '`conventions` names for the drill, created on the first run, and no flag points it elsewhere.'
        ),
    )
    drill_credentials_verbs = drill_credentials.add_subparsers(dest='action', required=True, metavar='<verb>')
    drill_credentials_mint = drill_credentials_verbs.add_parser(
        'mint',
        help='mint both keys from their seeds into the drill Environment',
        description=(
            'Sign as the OCI seed to converge the drill compartment, the user, its group and the policy that '
            "confines that group to the compartment, mint the user's API key and push the signing "
            f'configuration -- `{derived.DRILL_OCI_USER_SLOT.name}`, `{derived.DRILL_OCI_FINGERPRINT_SLOT.name}`, '
            f"`{derived.DRILL_OCI_PRIVATE_KEY_SLOT.name}` -- into the ops repository's `drill` Environment as "
            "the GitHub admin token, read back out of the github stack's config. Then sign as the B2 seed to mint "
            'a key that lists and reads the dump prefix of the bucket the appliance dumps into, prove it by '
            f'listing that prefix as itself, and push `{derived.DRILL_B2_KEY_ID_SLOT.name}` and '
            f"`{derived.DRILL_B2_KEY_SLOT.name}` beside them. Each key's predecessor is retired only once its "
            'carriers are in the listing, so a push that fails leaves the working key alone; a compartment '
            'created here for the first time is printed, to be recorded in `conventions` and committed. '
            'Re-running this is the rotation of both keys.'
        ),
    )
    _ = drill_credentials_mint.add_argument(
        '--only',
        choices=derived.DRILL_HALVES,
        default=None,
        help='mint one half alone: the OCI key or the B2 key',
    )
    _ = drill_credentials_mint.add_argument(
        '--oci-entry',
        default=derived.OCI_SEED_ENTRY,
        help=f'the kit entry the OCI seed is read from (default: {derived.OCI_SEED_ENTRY})',
    )
    _ = drill_credentials_mint.add_argument(
        '--b2-entry',
        default=derived.B2_SEED_ENTRY,
        help=f'the kit entry the B2 seed is read from (default: {derived.B2_SEED_ENTRY})',
    )
    _add_bundle_dir(drill_credentials_mint)

    # The freshness key: the drill's B2 half narrowed to a listing, sealed to
    # the cluster for its dump-age check.
    freshness_key = rows.add_parser(
        derived.B2_FRESHNESS_DUMPS_ROW,
        help="the list-only B2 key the cluster's dump-age check lists the dump prefix with",
        description=(
            "The B2 key the cluster's dump-age check lists the dump prefix with to tell how old the newest dump "
            'is. `listFiles` alone, confined to the dump prefix of the bucket the appliance dumps into: names, '
            "never a byte. It lands sealed to the cluster's certificate in the k8s-base stack's config. Rotating "
            'it is re-running this.'
        ),
    )
    freshness_verbs = freshness_key.add_subparsers(dest='action', required=True, metavar='<verb>')
    freshness_mint = freshness_verbs.add_parser(
        'mint',
        help="mint it from the seed and seal it into the k8s-base stack's config",
        description=(
            "Fetch the sealing certificate from the cluster's sealed-secrets controller, with the kubeconfig in "
            "the physical stack's state, and hold the k8s-base stack to exist; then sign as the B2 seed to mint "
            'a key that lists the dump prefix of the bucket the appliance dumps into and can do nothing else, and '
            "prove it by listing that prefix as itself. Seal it with kubeseal for the Secret the cluster's "
            "dump-age check reads, bound to that Secret's name and namespace, and write the ciphertext in the "
            "clear into the k8s-base stack's config, reading it back. The key of that name that was live before "
            'is retired only once the ciphertext is written, so a run that fails leaves the working key alone. '
            'The cluster and the stack refuse before the seed is opened. Commit the stack file; re-running this '
            'is the rotation.'
        ),
    )
    _ = freshness_mint.add_argument(
        '--entry',
        default=derived.B2_SEED_ENTRY,
        help=f'the kit entry the seed is read from (default: {derived.B2_SEED_ENTRY})',
    )
    _add_bundle_dir(freshness_mint)

    # The rows whose credential a person makes rather than a seed minting it:
    # in the console that checks it -- an appliance of the installation, or
    # the platform itself -- or, where no console makes one, by drawing it.
    # `record` prints the steps that create it, takes the value without
    # echoing it and pushes it into the stack that reads it (`devices.py`);
    # nothing here mints anything, so the delivery is the whole of the act.
    for device in devices.DEVICES.values():
        device_row = rows.add_parser(
            device.member,
            help=f'{device.title}, made by a person rather than minted',
            description=(
                f'Nothing here mints {device.title}: a person makes it, by the steps `record` prints, and '
                f"this side of the system only delivers it, into the {device.stack} stack's config."
            ),
        )
        device_verbs = device_row.add_subparsers(dest='action', required=True, metavar='<verb>')
        sealed = (
            ''
            if device.sealed is None
            else (
                f' The cluster needs it too, so once the cluster exists the same run seals it with kubeseal '
                f"and writes the ciphertext into the {device.sealed.stack} stack's config; before that, it "
                'says so, and `seal` writes that copy later.'
            )
        )
        record = device_verbs.add_parser(
            'record',
            help=f"take it by hand into the {device.stack} stack's config",
            description=(
                'Print the steps that create this credential, take each of its values without echoing a '
                f"secret, and write them into the {device.stack} stack's committed config, reading them "
                f'back to prove the push landed.{sealed} Then commit the config. Rotating it is the same '
                'sequence with a fresh value, then whatever the printed steps say to do with the superseded '
                'one, which nothing here can do for you.'
            ),
        )
        for field in device.fields:
            _ = record.add_argument(
                field.flag,
                default=None,
                metavar='<path>' if field.secret else '<value>',
                help=(
                    f'read {field.describes} from a file rather than a prompt (`{devices.STDIN}` reads stdin)'
                    if field.secret
                    else f'{field.describes}, rather than a prompt'
                ),
            )
        _add_bundle_dir(record)
        if device.sealed is not None:
            sealing_verb = device_verbs.add_parser(
                'seal',
                help=f"seal what the {device.stack} stack holds into the {device.sealed.stack} stack's config",
                description=(
                    f"Read the value back out of the {device.stack} stack's config, seal it with kubeseal to "
                    "the cluster's certificate -- fetched from the sealed-secrets controller with the kubeconfig "
                    f"in the physical stack's state -- and write the ciphertext in the clear into the "
                    f"{device.sealed.stack} stack's config, reading it back. The step for a value recorded "
                    'before the cluster existed; a `record` once it exists seals in the same run. Every run '
                    'writes fresh ciphertext. Then commit the config.'
                ),
            )
            _add_bundle_dir(sealing_verb)

    # The rows this system does not produce whose one consumer is in the
    # cluster: no stack holds them as a secret, and `record` seals what it
    # takes.
    for sealed_record in devices.SEALED_RECORDS.values():
        sealed_row = rows.add_parser(
            sealed_record.member,
            help=f'{sealed_record.title}, {sealed_record.made}, sealed to the cluster',
            description=(
                f'Nothing here mints {sealed_record.title}: it is {sealed_record.made}, by the steps `record` '
                'prints. Its one consumer is in the cluster, so this side seals it and writes the ciphertext where the '
                f'{sealed_record.sealed.stack} stack reads it.'
            ),
        )
        sealed_verbs = sealed_row.add_subparsers(dest='action', required=True, metavar='<verb>')
        sealed_take = sealed_verbs.add_parser(
            sealed_record.verb,
            help=f"seal what is {sealed_record.taken} into the {sealed_record.sealed.stack} stack's config",
            description=(
                "Print the steps that produce it, take its value without echoing it, fetch the cluster's "
                "sealing certificate with the kubeconfig in the physical stack's state, seal the value with "
                f"kubeseal, and write the ciphertext in the clear into the {sealed_record.sealed.stack} stack's "
                f'config, reading it back. Then commit the config. {sealed_record.rotation}'
            ),
        )
        for field in sealed_record.fields:
            _ = sealed_take.add_argument(
                field.flag,
                default=None,
                metavar='<path>' if field.secret else '<value>',
                help=(
                    f'read {field.describes} from a file rather than standard input'
                    if field.multiline
                    else f'read {field.describes} from a file rather than a prompt (`{devices.STDIN}` reads stdin)'
                    if field.secret
                    else f'{field.describes}, rather than a prompt'
                ),
            )
        _add_bundle_dir(sealed_take)

    # The rows drawn here whose one consumer is in the cluster: nothing outside
    # makes them, and `generate` seals what it draws.
    for sealed_draw in devices.SEALED_DRAWS.values():
        drawn_row = rows.add_parser(
            sealed_draw.member,
            help=f'{sealed_draw.title}, drawn here and sealed to the cluster',
            description=(
                f'{sealed_draw.title} is {sealed_draw.drawn}. Its one consumer is in the cluster, so this side '
                f'seals it and writes the ciphertext where the {sealed_draw.sealed.stack} stack reads it. '
                f'{sealed_draw.kept}'
            ),
        )
        drawn_verbs = drawn_row.add_subparsers(dest='action', required=True, metavar='<verb>')
        drawing = drawn_verbs.add_parser(
            sealed_draw.verb,
            help=f"draw it and seal it into the {sealed_draw.sealed.stack} stack's config",
            description=(
                f"Hold the {sealed_draw.sealed.stack} stack to exist, fetch the cluster's sealing certificate with "
                "the kubeconfig in the physical stack's state, draw a fresh value, seal it with kubeseal, and write "
                f"the ciphertext in the clear into the {sealed_draw.sealed.stack} stack's config, reading it back. "
                'Then commit the config. Running it again is the rotation, and is the seal again after a rebuild of '
                'the cluster: the value cannot be read back, so each run draws a fresh one.'
            ),
        )
        _add_bundle_dir(drawing)

    # The escrowed rows: the secrets no provider mints, whose ciphertexts are
    # committed and open with the one recovery key the kit holds. Which verbs a
    # row has follows from its origin -- a row drawn here is generated or taken
    # on as it stands, and a row made in a console is recorded -- so a tree
    # built from the register cannot offer a draw for a value nothing here can
    # draw. Escrowing is part of every one of them, so no verb here hands out a
    # secret the registry does not carry. The row's escrow label travels on the
    # namespace rather than as an argument -- the directory keeps its `/`
    # paths, and the tree names the row the way every other row is named
    # (`escrow.row_name`).
    for name, label in escrow.rows().items():
        drawn = isinstance(label.origin, escrow.Generated)
        escrowed = rows.add_parser(
            name,
            help=f'{label.what} (escrowed)',
            description=(
                f'This row holds {label.what}. '
                + (
                    'No provider mints it: it is random, made here, and escrowed in the same act'
                    if drawn
                    else (
                        'No API of the platform that holds it makes one, so it is created in a console and '
                        'escrowed as it stands'
                    )
                )
                + ' -- encrypted to the recovery key on file and committed as a ciphertext under escrow/, '
                'so a value this command hands back always has a copy someone with the kit can open. '
                'Filed by generation, newest last, and nothing adopts a new generation on its own.'
            ),
        )
        escrowed.set_defaults(label=label.name)
        escrow_verbs = escrowed.add_subparsers(dest='action', required=True, metavar='<verb>')
        if drawn:
            _ = escrow_verbs.add_parser(
                'generate',
                help="draw this row's next generation and escrow it",
                description=(
                    'Draw a fresh random secret, check it against the shape this row is supposed to hold, and '
                    'write its ciphertext before handing it to anything -- so no run can leave a generated '
                    'secret the escrow does not carry. It becomes the next generation; the previous one is '
                    'still what production holds until whatever consumes this row is re-run against the new '
                    'one, which is what makes rotating a credential a decision rather than a side effect. '
                    'The new ciphertext is a file to commit.'
                ),
            )
            adopt = escrow_verbs.add_parser(
                'import',
                help="escrow a value that already exists as this row's next generation",
                description=(
                    "Take a secret that already exists and file it as this row's next generation, checked "
                    'against the shape the row holds before anything is written. This is how a credential '
                    'that predates the escrow is taken on without rotating it, and the next generation rather '
                    'than a fixed first one so an import can never overwrite what is already filed. The value '
                    'is read from standard input, never from an argument another process could read out of '
                    'the process table. The ciphertext is a file to commit.'
                ),
            )
            _ = adopt.add_argument(
                '--from-slot',
                action='store_true',
                help='read it from its workstation slot instead of standard input',
            )
            if label.name == escrow.AUTHELIA_STORAGE_KEY:
                adopt.description = (
                    f'{adopt.description} The cluster consumes this row, so the same run then seals what the '
                    'registry holds -- the newest generation, read back out of its ciphertext -- with kubeseal and '
                    "writes the ciphertext into the apps stack's config; the stack is held to exist before anything "
                    'is escrowed, and a seal that fails after the escrow is repaired with `seal`, not with a second '
                    'import. The value is the one the legacy cluster holds, piped from its Secret by the command '
                    'this prints, and is refused under the length Authelia accepts.'
                )
                _add_bundle_dir(adopt)
        else:
            recording = escrow_verbs.add_parser(
                'record',
                help='print the console steps and escrow what they produce',
                description=(
                    'Print the steps that create this credential in the console that holds it, take the '
                    "value from standard input, and file it as this row's next generation -- never from "
                    'an argument another process could read out of the process table. Nothing here mints '
                    'it and nothing here can mint its successor, so re-running this with a value created '
                    'there again is the whole of a rotation. A value the registry already holds is '
                    'recognized and filed no second time, which is what makes a re-run safe. The new '
                    'ciphertext is a file to commit.'
                ),
            )
            _ = recording.add_argument(
                '--from-kit',
                action='store_true',
                help='read it from the seed entry a kit still carries it in, rather than standard input',
            )
        recover = escrow_verbs.add_parser(
            'recover',
            help='open the escrowed secret with the kit',
            description=(
                "Decrypt one generation of this row with the kit's recovery key. A row that has a "
                'workstation slot is written straight into it -- the desktop secret store first for a '
                'row read through the acquisition chain, else a `0600` file this command owns -- rather '
                'than whatever a shell redirect would have created. Anything else is printed -- and '
                'printing is refused when the terminal is the destination, because a secret in the '
                'scrollback is a secret in the next screen share.'
            ),
        )
        _ = recover.add_argument(
            '--generation', type=int, default=None, metavar='<n>', help='which generation to open (default: the newest)'
        )
        _ = recover.add_argument('--stdout', action='store_true', help='print it instead of writing the slot it has')
        if label.name == escrow.AUTHELIA_STORAGE_KEY:
            storage_seal = escrow_verbs.add_parser(
                'seal',
                help="seal the newest escrowed generation into the apps stack's config",
                description=(
                    "Open the newest generation of this row with the kit's recovery key, fetch the sealing "
                    "certificate from the cluster's sealed-secrets controller with the kubeconfig in the physical "
                    "stack's state, seal the key with kubeseal for the Secret the Authelia server reads, bound to "
                    "its name and namespace, and write the ciphertext in the clear into the apps stack's config, "
                    'reading it back. `import` seals in the same run; this is the step after a rebuild, after an '
                    'import whose seal failed -- a second import would file the same key again -- and after a '
                    '`generate` on an installation whose Authelia has no database yet. Refused, writing nothing, '
                    'while nothing is escrowed. Every run writes fresh ciphertext. Then commit the config.'
                ),
            )
            _add_bundle_dir(storage_seal)
        if label.name == escrow.PHYSICAL_PASSPHRASE:
            moving = escrow_verbs.add_parser(
                're-encrypt',
                help="move the physical stack's configuration and state onto this passphrase",
                description=(
                    "Re-encrypt the physical stack's configuration and its state in the backend onto this row's "
                    'newest generation, from whichever of the stack passphrase and the earlier generations opens '
                    'it, every one recovered with the kit: once for a stack made before it had a passphrase of its '
                    "own, and once per rotation of its own. The stack file's salt and every ciphertext in it "
                    'change, so it is a file to commit. A stack already under this generation is left alone, so a '
                    're-run costs nothing; a stack a run interrupted between the stack file and the state is '
                    'refused, naming the recovery. `credentials derived sync --only physical-passphrase` pushes the '
                    "passphrase into physical's Environments immediately before the commit merges, since the "
                    "merge's deploy reads it as soon as it starts."
                ),
            )
            _add_bundle_dir(moving)
        if label.name == escrow.PASSPHRASE:
            moving = escrow_verbs.add_parser(
                're-encrypt',
                help='move every stack under the stack passphrase onto its newest generation',
                description=(
                    'Re-encrypt the configuration and the state in the backend of every stack under the stack '
                    "passphrase -- each stack that is neither an operator stack nor physical -- onto this row's "
                    'newest generation, from whichever earlier generation opens it, every one recovered with the '
                    "kit. Each stack file's salt and every ciphertext in it change, so they are files to commit, "
                    "with the generation's escrow file, in one pull request. A stack already under the newest "
                    'generation is left alone, so a re-run costs nothing; a refusal stops the run at that stack, '
                    'the ones before it staying moved and the ones after it not reached, and a re-run finishes '
                    'them. A stack a run interrupted between its stack file and its state is refused, naming the '
                    'recovery. From this run until the merge, nothing else merges and neither deploy nor drift is '
                    'dispatched: the states have moved while main and the Environments hold the earlier '
                    'generation, so a run meets incorrect passphrase or, on a stack whose state holds no secret '
                    'yet, writes that state back under the earlier generation, which restoring the stack file main '
                    'held before the rotation and running this again recovers. `credentials derived sync --only '
                    'pulumi-passphrase` pushes the new generation into the Environments immediately before the '
                    "merge, since the merge's runs read it as soon as they start."
                ),
            )
            _add_bundle_dir(moving)

    return parser


def _layers(held: dict[str, str | None]) -> str:
    """One root's line in `root ls`: where its fields are, never what they are.

    A root whose fields all come from the same layer is one phrase, because
    that is the ordinary case and a field-by-field listing would bury it. The
    mixed case is worth spelling out — a field answered by the environment
    while its siblings sit in the store is usually a shell that will not be
    there next time.
    """
    missing = [name for name, layer in held.items() if layer is None]
    if missing:
        return 'missing: ' + ', '.join(missing)
    layers = {layer for layer in held.values() if layer is not None}
    if len(layers) == 1:
        return f'in {layers.pop()}'
    return ', '.join(f'{name} in {layer}' for name, layer in held.items() if layer is not None)


def _root(args: argparse.Namespace) -> int:
    """The account-root commands, which need no kit and open no database."""
    if args.action == 'ls':
        for account in masters.ROOTS.values():
            print(f'{account.member}: {_layers(masters.stored(account))}')
        return 0
    account = masters.ROOTS[args.member]
    if args.action == 'remember':
        log.info('remembered %s for %s', ', '.join(masters.remember(account, input)), account.member)
    else:
        masters.forget(account)
    return 0


def _oci_physical(args: argparse.Namespace) -> int:
    """`derived oci-physical terminate|read|detach`: each OCID in turn, its readings printed as they come.

    The first refusal stops the run, so a termination that failed leaves every
    later instance as it was.
    """
    verb = {'terminate': oci_recovery.terminate, 'read': oci_recovery.read, 'detach': oci_recovery.detach}[args.action]
    session = oci_recovery.open_session(oci_recovery.physical_stack(args.bundle_dir))
    for ocid in args.ocid:
        for reading in verb(session, ocid):
            print(reading.line(), flush=True)
    return 0


def _kit(args: argparse.Namespace) -> KdbxStore:
    """The seed kit, created on the spot if `kit bootstrap` is starting from none.

    Every other command needs it to exist already: creating one by accident,
    because a path was mistyped, would look like an empty kit rather than a
    missing one.
    """
    path = args.kdbx or default_path()
    if (args.subject, args.member) == ('kit', 'bootstrap') and not path.exists():
        log.info('no kit at %s; creating it', path)
        return KdbxStore.create(path, getpass.getpass(f'new master password for {path.name}: '))
    return KdbxStore.from_env(args.kdbx)


def _stack(args: argparse.Namespace, store: KdbxStore, name: str, registry: escrow.Registry) -> pulumi_config.Stack:
    """The config slot a derived row is pushed into.

    Opened with the same two variables a `pulumi` run needs, found here rather
    than expected in the environment (`lifecycle.environment`): the stack
    passphrase from its workstation slot, or recovered with the kit where the
    slot holds none and only when a stack under it is opened; the operator
    passphrase through the acquisition chain. One
    command is one credential delivered, not a shell that has to be prepared
    first.

    The stack is named by the caller rather than read off `args`: no row takes
    a stack on its command line. A row whose credential is named after its
    consumer can only be delivered to that consumer, and the zones row, the one
    delivered to more than one stack, is delivered to the stacks its slot map
    row names (`_config_stacks`) -- the mint retires every other token of its
    name, so a stack chosen per run would revoke the token the others hold.

    `registry` reaches the escrow the passphrase is recovered from, and is
    required rather than defaulted: every caller already holds the one
    `--escrow` named, and a signature that let one be left out would open the
    checkout's own `escrow/` instead of the directory the run was pointed at,
    silently and only for the commands that forgot.
    """
    (stack,) = _stacks(args, store, (name,), registry)
    return stack


def _stacks(
    args: argparse.Namespace, store: KdbxStore, names: Sequence[str], registry: escrow.Registry
) -> list[pulumi_config.Stack]:
    """The config slots one delivery fills, opened as `_stack` opens one.

    The environment is recovered once and shared: each stack still picks its
    own passphrase out of it by name (`pulumi_config.Stack`).
    """
    environment = lifecycle.environment(store, args.bundle_dir, registry)
    return [
        pulumi_config.Stack(name=name, directory=pulumi_config.project_dir(), environment=environment) for name in names
    ]


def _opener(
    args: argparse.Namespace, store: KdbxStore, registry: escrow.Registry
) -> Callable[[str], pulumi_config.Stack]:
    """Opens any stack by name under one environment, recovered once, for a caller that names the stacks it reaches."""
    environment = lifecycle.environment(store, args.bundle_dir, registry)
    directory = pulumi_config.project_dir()
    return lambda name: pulumi_config.Stack(name=name, directory=directory, environment=environment)


def _sealer(open_stack: Callable[[str], pulumi_config.Stack]) -> sealing.Sealer:
    """A sealer for the cluster `physical` brought up, its certificate fetched now (`sealing.cluster_sealer`)."""
    return sealing.cluster_sealer(open_stack(derived.PHYSICAL_STACK), open_stack=open_stack)


def _config_stacks(row: str) -> tuple[str, ...]:
    """The stacks whose committed configuration the slot map's `row` delivers into, in its order."""
    return tuple(target.stack for target in slots.ROWS[row].targets if isinstance(target, slots.PulumiConfig))


def _forge(open_stack: Callable[[str], pulumi_config.Stack]) -> github_secrets.Forge:
    """The forge's secret store, as the GitHub admin token, read out of the `github` stack `open_stack` opens.

    The token comes out of the `github` stack's committed configuration, where
    it lives for the stack that declares the forge (`devices.py`) — one home,
    read by both. Reading it opens the state backend, which is why every
    command that pushes a GitHub secret needs the passphrase and the bundle.

    The stack is the caller's to open, because the read is a `pulumi` run like
    any other the command makes, and belongs under whatever the command holds
    its other runs under: `derived sync` opens it through its context, so a
    backend that context has seen stopped at the runner's bound refuses the
    read unstarted (`slots.Context`).
    """
    return github_secrets.Forge(
        token=devices.borrow(devices.DEVICES[devices.GITHUB_ADMIN], stack=open_stack(derived.GITHUB_STACK))
    )


def _sync_context(args: argparse.Namespace, store: KdbxStore, registry: escrow.Registry) -> slots.Context:
    """What `derived sync` may reach for, with everything slow left unopened.

    Each is an opener rather than a value: the admin token, read out of the
    `github` stack under the operator passphrase, only for a row with a GitHub
    slot, so copying the kubeconfig into two stacks' configuration needs
    neither; the kit's escrow only for a row recovered from it; and the
    backend only for a row that reads or writes a stack.

    The `github` stack the token is read from is the context's own
    (`Context.stack`), under the one environment every other run of the walk
    is started with, so the read is one of the runs the context answers for: a
    backend already stopped at the runner's bound earlier in the walk refuses
    it unstarted rather than being waited out again.
    """
    context = slots.Context(
        open_forge=lambda: _forge(context.stack),
        open_vault=lambda: escrow.Vault.open(store, registry),
        open_environment=lambda: lifecycle.environment(store, args.bundle_dir, registry),
    )
    return context


def _check(registry: escrow.Registry) -> int:
    """`derived check`, which is the one command that opens nothing.

    Every problem is printed rather than the first one: a registry is checked
    to learn what is wrong with it, and stopping at the first missing label
    would turn one look into several.
    """
    problems = [
        *escrow.check(registry),
        *derived.backup_recipients_problems(registry, derived.BACKUP_RECIPIENTS_FILE),
        *derived.host_key_problems(derived.HOST_KEY_FILE),
    ]
    for problem in problems:
        log.error('%s', problem)
    if not problems:
        log.info('escrow: %d label(s) present, every ciphertext an age file', len(escrow.register()))
    return 1 if problems else 0


def _piped_in(label: str) -> str:
    """A value handed to an escrow row on standard input.

    Standard input rather than an argument so the value is never in an argv
    another process can read. Empty is refused here, where the source is still
    known, so the error can name it: a command substitution or a pipe whose
    producer failed hands this an empty string, and the traceback that says why
    has already scrolled past by the time the write logs what it escrowed.
    """
    if sys.stdin.isatty():
        log.info('reading the value for %s from standard input; end it with ctrl-d', label)
    value = sys.stdin.read().strip()
    if not value:
        raise EscrowError(
            f'standard input was empty, so there is nothing to escrow as {label}; '
            'a producer that failed writes no output, so run it on its own and check what it prints '
            'before piping it in again'
        )
    return value


def _imported(args: argparse.Namespace) -> str:
    """The value `derived <row> import` is to escrow: a slot, or standard input.

    The slot is there because the passphrase is already sitting in one on the
    workstation that is doing the migration.
    """
    if not args.from_slot:
        return _piped_in(args.label)
    slot = escrow.slot(args.label)
    if slot is None:
        raise EscrowError(f'{args.label} has no workstation slot; pipe the value in instead')
    path = slot.path()
    value = path.read_text().strip()
    if not value:
        raise EscrowError(f'{path} is empty, so there is nothing to escrow as {args.label}')
    return value


def _recorded(args: argparse.Namespace, store: KdbxStore) -> str:
    """The value `derived <row> record` is to escrow: a retired kit row, or standard input.

    The console steps are printed either way, because they are the register's
    answer to "where does this come from" and a run that pipes the value in is
    exactly the run whose operator has not just read them.

    The kit is the second source for one reason: a kit that carries this row as
    a seed holds the only copy of its value, and reading that out beats a
    console visit that would rotate a live credential for no reason.
    """
    escrow.announce(args.label)
    return escrow.from_kit(store, args.label) if args.from_kit else _piped_in(args.label)


def _keep(slot: escrow.WorkstationSlot, value: str) -> None:
    """Put a secret where its row's reader finds it: the secret store where the row has a key there, else the file.

    One place, not two. A row read through the acquisition chain goes to the
    store, the layer the chain reads first, and to the file only on a machine
    that has no store, which is what the file layer is for; a row read by a
    `mise.toml` template goes to the file, the one place a template can read.
    """
    if slot.store is not None:
        try:
            acquisition.store(slot.store, value)
        except Exception as exc:  # noqa: BLE001 -- any backend failure is "no store here"
            log.warning('no desktop secret store (%s); keeping it in %s instead', exc, slot.path())
        else:
            return
    _ = workstation.write(slot.path(), value)


def _write_slot(label: str, value: str) -> None:
    """Put a freshly generated secret where its row's slot says (`_keep`).

    A label with no slot is not an error — it is the ordinary case, since
    most rows reach their consumers through a stack's run or a seal.
    """
    slot = escrow.slot(label)
    if slot is not None:
        _keep(slot, value)


def _recover(args: argparse.Namespace, vault: escrow.Vault) -> int:
    """Put one recovered secret where the operator asked for it.

    A label with a workstation slot goes where that slot says (`_keep`), so
    the ordinary path writes the secret store or a `0600` file the command
    owns rather than something a shell redirect created with whatever umask
    was in force. Everything else is printed, and
    printing is refused when stdout is the terminal: a secret in the
    scrollback is a secret in the next screen-share.
    """
    value = vault.recover(args.label, args.generation)
    slot = escrow.slot(args.label)
    if slot is not None and not args.stdout:
        _keep(slot, value)
        log.info('%s', slot.read_by)
        return 0
    if sys.stdout.isatty():
        log.error('this prints a secret; pipe it somewhere')
        return 1
    print(value)
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
    args = build_parser().parse_args(argv)

    try:
        if args.subject == 'root':
            return _root(args)
        # Ordered before the registry and the kit, like `derived check` below:
        # the map is a checked-in file, so reading it is something a clone can
        # do with no credential of any kind on the machine.
        if (args.subject, args.member) == ('derived', 'ls'):
            for line in slots.describe():
                print(line)
            return 0
        # Ordered before the kit too: these sign with a key read out of a
        # stack's configuration, opened with its passphrase's workstation slot.
        if (args.subject, args.member) == ('derived', derived.OCI_PHYSICAL_ROW) and args.action in oci_recovery.VERBS:
            return _oci_physical(args)
        registry = escrow.Registry.open(args.escrow)
        # Ordered before the kit deliberately: the point of `check` is that a
        # clone with no offline database can still say whether the registry is
        # whole.
        if (args.subject, args.member) == ('derived', 'check'):
            return _check(registry)
        store = _kit(args)

        match (args.subject, args.member, args.action):
            case ('kit', 'ls', _):
                for entry in store.entries(args.group):
                    print(entry)
            case ('kit', 'show', _):
                for name, value in store.describe(args.entry).items():
                    print(f'{name}: {value}')
            case ('kit', 'password', 'remember'):
                # Prove it opens the database before storing it: a remembered
                # password that does not work is worse than none.
                password = getpass.getpass(f'master password for {store.path.name}: ')
                store.unlock_with(password)
                store.remember(password)
            case ('kit', 'password', 'forget'):
                store.forget()
            case ('kit', 'bootstrap', _):
                created = lifecycle.bootstrap(store, prompt=input, only=args.only, registry=registry)
                log.info('created %s', ', '.join(created) if created else 'nothing; the kit was already complete')
                # The recovery row is the one whose creation leaves something
                # outside the kit: the recipients file, and a registry that now
                # has somewhere to put ciphertexts but none of them yet.
                if 'recovery' in created:
                    log.info('the recovery key is in the kit; commit %s', registry.recipients_file)
                    for label in escrow.missing(registry):
                        log.warning('nothing escrowed for %s yet: %s', label, escrow.fill_command(label))
            case ('kit', 'rotate', _):
                # The successor is opened or made by `rotate`: opened before
                # its pre-flight where the file exists, so that the rows it
                # holds are what is checked, and made after it where not, so
                # that a `--only` naming no row, or a seed in an account
                # `conventions` does not record, leaves no empty database
                # behind. Opening takes the path the same way every other
                # command opens the kit; creating asks for the new file's
                # password. The member check is `rotate`'s own first step and
                # is made here as well, so that the command's refusal of a
                # typo does not depend on the walk's.
                lifecycle.require_member(args.only)
                rotated = lifecycle.rotate(
                    store,
                    lifecycle.Successor(
                        path=args.into,
                        open=KdbxStore.from_env,
                        create=lambda path: KdbxStore.create(
                            path, getpass.getpass(f'master password for {path.name}: ')
                        ),
                    ),
                    prompt=input,
                    only=args.only,
                    registry=registry,
                )
                log.info('rotated %s into %s', ', '.join(rotated), args.into)
                if 'recovery' in rotated:
                    log.warning('commit %s: every ciphertext now opens with the successor key alone', registry.root)
            case ('kit', 'rewrap', _):
                _ = escrow.rewrap(registry, identities=[store.get(escrow.RECOVERY_ENTRY)])
            # One row at a time, through the same dispatch `kit bootstrap`
            # walks: a single-row repair and a whole-kit fill must not be able
            # to write a row two different ways.
            case ('seed', member, 'create') if member in entries.SEEDS:
                lifecycle.create_seed(
                    entries.SEEDS[member], kit=store, prompt=input, entry=args.entry, registry=registry
                )
            case ('seed', 'oci', 'rotate'):
                _ = oci_iam.rotate_seed(store, seed_entry=args.entry)
            # The one-time repair for a kit written before the OCI row
            # carried its identity domain: reading the tenancy's domains is
            # the account root's call, so this is the only seed command that
            # borrows one.
            case ('seed', 'oci', 'domain'):
                _ = oci_iam.adopt_domain(store, seed_entry=args.entry, root=lifecycle.root(masters.OCI, input))
            case ('seed', 'b2', 'rotate'):
                _ = b2.rotate_seed(store, seed_entry=args.entry)
            # The minted rows, one command per row (`_stack` is the slot most
            # of them are pushed into).
            case ('derived', derived.ZONES_ROW, 'mint'):
                derived.cloudflare_zones(
                    store,
                    stacks=_stacks(args, store, _config_stacks(derived.ZONES_ROW), registry),
                    seed_entry=args.entry,
                )
            case ('derived', derived.GATEWAY_ACME_ROW, 'mint'):
                _ = derived.cloudflare_gateway_acme(
                    store, stack=_stack(args, store, derived.PHYSICAL_STACK, registry), seed_entry=args.entry
                )
            # Sealed rather than pushed: the certificate is fetched before the
            # seed is opened, so a cluster that cannot be reached refuses the
            # run with no token minted.
            case ('derived', derived.DNS01_ROW, 'mint'):
                _ = derived.cloudflare_dns01(
                    store, sealer=_sealer(_opener(args, store, registry)), seed_entry=args.entry
                )
            case ('derived', derived.OCI_METRICS_ROW, 'mint'):
                _ = derived.oci_metrics(store, sealer=_sealer(_opener(args, store, registry)), seed_entry=args.entry)
            # Out of `physical`'s state rather than minted here: the stack's
            # apply mints the keys, and the certificate is fetched first, so a
            # cluster that cannot be reached refuses the run before the state
            # is read.
            case ('derived', derived.B2_WRITER_ROW, 'seal'):
                _ = derived.b2_writer_seal(sealer=_sealer(_opener(args, store, registry)), only=args.only)
            case ('derived', derived.B2_READER_ROW, 'seal'):
                _ = derived.b2_reader_seal(sealer=_sealer(_opener(args, store, registry)), only=args.only)
            case ('derived', derived.OCI_PHYSICAL_ROW, 'mint'):
                _ = derived.oci_physical(
                    store,
                    stack=_stack(args, store, derived.PHYSICAL_STACK, registry),
                    compartment_id=args.compartment,
                    seed_entry=args.entry,
                )
            case ('derived', derived.OCI_STATE_BACKEND_ROW, 'mint'):
                _ = derived.oci_state_backend(
                    store,
                    stack=_stack(args, store, derived.STATE_BACKEND_STACK, registry),
                    compartment_id=args.compartment,
                    seed_entry=args.entry,
                )
            case ('derived', derived.B2_MANAGEMENT_ROW, 'mint'):
                _ = derived.b2_management(
                    store, stack=_stack(args, store, derived.PHYSICAL_STACK, registry), seed_entry=args.entry
                )
            # The `state-backend` stack's rows, into its committed
            # configuration. The server's issuance recovers the CA with the
            # kit; the host key's public half goes to a file to commit, whose
            # target is checked before anything is drawn.
            case ('derived', derived.B2_STATE_BACKEND_MANAGEMENT_ROW, 'mint'):
                _ = derived.b2_state_backend_management(
                    store, stack=_stack(args, store, derived.STATE_BACKEND_STACK, registry), seed_entry=args.entry
                )
            case ('derived', derived.STATE_BACKEND_SERVER_ROW, 'issue'):
                _ = derived.state_backend_server(
                    escrow.Vault.open(store, registry),
                    stack=_stack(args, store, derived.STATE_BACKEND_STACK, registry),
                )
            # Sealed rather than filled: the certificate is fetched first, and
            # the escrow is opened -- the kit's prompt -- only once the seal
            # has found `k8s-base`, so a cluster that cannot be reached or a
            # stack that is not there refuses the run before the kit is read.
            case ('derived', derived.STATE_BACKEND_UPKEEP_ROW, 'seal'):
                _ = derived.state_backend_upkeep(
                    lambda: escrow.Vault.open(store, registry), sealer=_sealer(_opener(args, store, registry))
                )
            case ('derived', derived.STATE_BACKEND_HOST_KEY_ROW, 'generate'):
                target = derived.committed_target(derived.HOST_KEY_FILE)
                _ = derived.state_backend_host_key(
                    stack=_stack(args, store, derived.STATE_BACKEND_STACK, registry), public_file=target
                )
            # The drill age identity: drawn here, pushed through the GitHub
            # sink as the admin token -- read out of the `github` stack's
            # config, which is why this opens that stack -- and escrowed
            # nowhere. The public half is written to the appliance's
            # definition, for the operator to commit.
            case ('derived', derived.DRILL_AGE_IDENTITY_ROW, 'generate'):
                # The target first: the generator pushes before it writes,
                # and a file no commit picks up must stop it before the push.
                target = appliance_config.drill_recipient_target()
                _ = derived.drill_age_identity(
                    _forge(_opener(args, store, registry)), recipient_file=target, rotate=args.rotate
                )
            # The etcd restore-verify's age identity: drawn here, sealed to
            # the cluster and escrowed nowhere. The public half is written into
            # `conventions` for the operator to commit with the stack file.
            # Neither stack's passphrase is recovered with the kit while its
            # workstation slot holds it, so the run asks for none.
            case ('derived', derived.ETCD_DRILL_AGE_IDENTITY_ROW, 'generate'):
                # The target first: a file no commit picks up must stop the
                # run before anything is drawn or sealed.
                target = derived.committed_target(derived.ETCD_DRILL_RECIPIENT_FILE)
                _ = derived.etcd_drill_age_identity(
                    sealer=_sealer(_opener(args, store, registry)), recipient_file=target
                )
            # The drill's provider keys: two seeds out of the kit, every
            # carrier through the same sink as the admin token. The
            # compartment is not an argument -- the mint is held to the one
            # `conventions` records for the drill.
            case ('derived', derived.DRILL_CREDENTIALS_ROW, 'mint'):
                _ = derived.drill_credentials(
                    store,
                    _forge(_opener(args, store, registry)),
                    only=args.only,
                    oci_seed_entry=args.oci_entry,
                    b2_seed_entry=args.b2_entry,
                )
            # The freshness key: one seed out of the kit, and the seal. The
            # certificate is fetched before the seed is opened, so a cluster
            # that cannot be reached refuses the run with no key minted.
            case ('derived', derived.B2_FRESHNESS_DUMPS_ROW, 'mint'):
                _ = derived.b2_freshness_dumps(
                    store, sealer=_sealer(_opener(args, store, registry)), seed_entry=args.entry
                )
            # The device rows: no mint, so the command is the console steps
            # plus the push. Which stack takes it comes from the row rather
            # than from an argument -- the credential authenticates against
            # one device, and one stack talks to that device.
            #
            # A row the cluster needs too is sealed in the same run once there
            # is a cluster to seal to; before `physical` has brought one up
            # there is none, and the delivery goes ahead without the copy.
            case ('derived', member, 'record') if member in devices.DEVICES:
                device = devices.DEVICES[member]
                open_stack = _opener(args, store, registry)
                sealer: sealing.Sealer | None = None
                if device.sealed is not None:
                    try:
                        sealer = _sealer(open_stack)
                    except sealing.NoCluster as exc:
                        log.info('%s', exc)
                _ = devices.deliver(
                    device,
                    stack=open_stack(device.stack),
                    given={field.name: getattr(args, field.dest) for field in device.fields},
                    sealer=sealer,
                )
            case ('derived', member, 'seal') if member in devices.DEVICES:
                device = devices.DEVICES[member]
                open_stack = _opener(args, store, registry)
                devices.seal(device, stack=open_stack(device.stack), sealer=_sealer(open_stack))
            case ('derived', member, verb) if member in devices.SEALED_RECORDS and (
                verb == devices.SEALED_RECORDS[member].verb
            ):
                sealed_record = devices.SEALED_RECORDS[member]
                devices.record_sealed(
                    sealed_record,
                    sealer=_sealer(_opener(args, store, registry)),
                    given={field.name: getattr(args, field.dest) for field in sealed_record.fields},
                )
            case ('derived', member, verb) if member in devices.SEALED_DRAWS and (
                verb == devices.SEALED_DRAWS[member].verb
            ):
                devices.generate_sealed(devices.SEALED_DRAWS[member], sealer=_sealer(_opener(args, store, registry)))
            # The escrowed rows. generate -> escrow -> push: the value reaches
            # the slot the map names for it in the same run, and the push lives
            # here rather than in the registry so that opening an escrow never
            # writes to a checkout. Both writers take the kit's recovery key
            # along with the registry, because what they write has to open with
            # it (credentials.md §2.2).
            # Guarded like the arms above: `args.label` exists because the
            # escrowed row's parser put it there, so an arm reached by a row
            # that has no label would fail on an attribute rather than by name.
            # A backup generation holds one identity for its lifetime, and
            # its public half is a line of the committed recipients file:
            # `generate` draws the generation where the escrow has none, and
            # recovers it where it has, and writes that line either way.
            case ('derived', row, 'generate') if row in escrow.rows() and escrow.rows()[row].single:
                target = derived.committed_target(derived.BACKUP_RECIPIENTS_FILE)
                _ = derived.backup_age_recipient(escrow.Vault.open(store, registry), args.label, recipients_file=target)
            case ('derived', row, 'generate') if row in escrow.rows():
                _write_slot(args.label, escrow.generate(escrow.Vault.open(store, registry), args.label))
            # The escrowed row the cluster consumes: escrowed, then sealed
            # from the escrow, with the cluster's certificate fetched before
            # anything is filed.
            case ('derived', derived.AUTHELIA_STORAGE_KEY_ROW, 'import'):
                # The pipe first, then the read, both ahead of the kit: a run
                # started bare to learn the pipe is answered before it waits.
                derived.authelia_storage_key_announce()
                value = _imported(args)
                open_stack = _opener(args, store, registry)
                _ = derived.authelia_storage_key_import(
                    escrow.Vault.open(store, registry), value, sealer=_sealer(open_stack)
                )
            case ('derived', derived.AUTHELIA_STORAGE_KEY_ROW, 'seal'):
                _ = derived.authelia_storage_key_seal(
                    escrow.Vault.open(store, registry), sealer=_sealer(_opener(args, store, registry))
                )
            case ('derived', row, 'import') if row in escrow.rows():
                # Read before the kit is unlocked, so an empty pipe is refused
                # without a password prompt in front of it.
                value = _imported(args)
                _ = escrow.adopt(escrow.Vault.open(store, registry), args.label, value)
            # The console-made escrowed rows. The registry is opened rather
            # than only written to: whether this value is already filed is
            # answered by comparing against what it holds, which is what makes
            # a re-run file no second copy of one key.
            case ('derived', row, 'record') if row in escrow.rows():
                _ = escrow.record(escrow.Vault.open(store, registry), args.label, _recorded(args, store))
            case ('derived', row, 'recover') if row in escrow.rows():
                return _recover(args, escrow.Vault.open(store, registry))
            # `physical`'s row has a verb of its own: the stack is moved
            # off the stack passphrase once, and onto each rotation of its own,
            # from a workstation holding the kit that recovers both.
            case ('derived', row, 're-encrypt') if row == escrow.row_name(escrow.PHYSICAL_PASSPHRASE):
                _ = lifecycle.re_encrypt_physical(store, args.bundle_dir, registry)
            # The stack passphrase's own rotation: every stack under it, moved
            # onto its newest generation from a workstation holding the kit.
            case ('derived', row, 're-encrypt') if row == escrow.row_name(escrow.PASSPHRASE):
                moved = lifecycle.re_encrypt_stacks(store, args.bundle_dir, registry)
                log.info('moved %s', ', '.join(moved) if moved else 'nothing')
            # The slot map's sink: one row at a time or every row whose value
            # lives elsewhere, each resolved, pushed and verified in the same
            # run.
            case ('derived', _, 'sync'):
                filled = slots.sync(_sync_context(args, store, registry), only=args.only)
                log.info('pushed %s', ', '.join(filled) if filled else 'nothing')
            case ('seed', member, action) if member in entries.SEEDS:
                raise KdbxError(f'`seed {member} {action}` is in the register (§2) but not yet implemented')
            case _:  # pragma: no cover - argparse rejects everything else
                raise ValueError(f'unhandled command {args.subject}')
    except (
        KdbxError,
        CredentialRejected,
        SlotRefused,
        EscrowError,
        AgeError,
        WorkstationError,
        oci_recovery.OciRefused,
    ) as exc:
        log.error('%s', exc)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
