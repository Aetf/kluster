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

Every minting action is open the slot -> account check -> mint -> push to every
slot -> verify -> retire the predecessor, and therefore idempotent: rotation is
a re-run, not a second procedure. Every platform this program mints from records
its account in `conventions`, so no minting row is without its account check;
`generate` keeps the same shape around a value it makes rather than mints, and
the reading verbs have no shape to keep.
"""

from __future__ import annotations

import argparse
import functools
import logging
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from kluster.lib import Refused, acquisition
from kluster.lib import workstation as lib_workstation
from kluster.lib.command_line import CommandParser, read_named_file

from ... import conventions
from ..state_backend import config as appliance_config
from . import (
    aws,
    b2,
    connectors,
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
from .escrow import EscrowError
from .kdbx import PATH_ENV, KdbxError, KdbxStore, ask_password, kit_stands_at, locate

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


@dataclass
class _Context:
    """What a command may reach for, each part opened the first time its handler asks.

    The laziness is the ordering, as it is in `slots.Context`: a command
    opens what its handler asks for and nothing ahead of it. `root`, `derived
    ls` and the calls that spend `oci-physical`'s key reach for none of it,
    and `derived check` for the registry alone, so each runs where there is no
    kit; a row that reads nothing from the kit never unlocks it, because the
    stacks it opens recover a passphrase only when its workstation slot holds
    none (`lifecycle.environment`). Each part is opened at most once per run.
    """

    args: argparse.Namespace

    @functools.cached_property
    def registry(self) -> escrow.Registry:
        """The escrow `--escrow` names, or this checkout's.

        Every part below that reaches an escrow reaches this one, so a run
        pointed at a second tree cannot open the checkout's own for some of
        its steps.
        """
        return escrow.Registry.open(self.args.escrow)

    @functools.cached_property
    def kit_path(self) -> Path:
        """Where the seed kit is: `--kdbx`, else `$KLUSTER_KDBX`, refused where neither names one (`kdbx.locate`).

        The one place a command forms the kit's path, so a kit opened and a
        kit created in one run are always the same file.
        """
        return locate(self.args.kdbx)

    @functools.cached_property
    def kit(self) -> KdbxStore:
        """The seed kit at `kit_path`, found and not yet unlocked; it has to exist already.

        Only `kit bootstrap` starts from none. Anywhere else a kit made on the
        spot, because a path was mistyped, would look like an empty kit rather
        than a missing one.
        """
        return KdbxStore.from_env(self.kit_path)

    @functools.cached_property
    def vault(self) -> escrow.Vault:
        """The registry, opened with the kit's recovery key."""
        return escrow.Vault.open(self.kit, self.registry)

    @functools.cached_property
    def environment(self) -> pulumi_config.BackendEnvironment:
        """What a `pulumi` run needs, found here rather than expected in the environment (`lifecycle.environment`).

        The stack passphrase from its workstation slot, or recovered with the
        kit where the slot holds none and only when a stack under it is
        opened; the operator passphrase through the acquisition chain. One
        command is one credential delivered, not a shell that has to be
        prepared first. Recovered once and shared: each stack picks its own
        passphrase out of it by name (`pulumi_config.Stack`).
        """
        return lifecycle.environment(self.kit, self.args.bundle_dir, self.registry)

    def stack(self, name: str) -> pulumi_config.Stack:
        """The stack a row is delivered into, named by its handler rather than read off the command line.

        No row takes a stack as an argument. A row whose credential is named
        after its consumer can only be delivered to that consumer, and the
        zones row, the one delivered to more than one stack, is delivered to
        the stacks its slot map row names (`_config_stacks`) -- the mint
        retires every other token of its name, so a stack chosen per run would
        revoke the token the others hold.
        """
        return pulumi_config.Stack(name=name, directory=pulumi_config.project_dir(), environment=self.environment)

    @functools.cached_property
    def sealer(self) -> sealing.Sealer:
        """A sealer over the stacks this run opens, refused without a current certificate (`sealing.Sealer`)."""
        return sealing.Sealer(open_stack=self.stack)

    @functools.cached_property
    def forge(self) -> github_secrets.Forge:
        """The forge's secret store, as the GitHub admin token read out of the `github` stack (`_forge`)."""
        return _forge(self.stack)


#: What a leaf runs: the parsed command line, and what the command may reach
#: for. A status to exit with, or None for success.
type Handler = Callable[[argparse.Namespace, _Context], int | None]


class _Verbs(Protocol):
    """A set of subcommands, as `add_subparsers` returns it; the part `_leaf` uses."""

    def add_parser(self, name: str, *, help: str, description: str) -> argparse.ArgumentParser: ...  # noqa: A002 -- argparse's own keyword


def _leaf(verbs: _Verbs, name: str, run: Handler, *, help: str, description: str) -> argparse.ArgumentParser:  # noqa: A002 -- argparse's own keyword
    """A command that runs something: the subcommand `name`, carrying the handler `main` calls.

    The handler is bound where the leaf is built, from the same register row,
    so what a command runs is read beside its help rather than recovered
    from its name.
    """
    leaf = verbs.add_parser(name, help=help, description=description)
    leaf.set_defaults(run=run)
    return leaf


def build_parser() -> argparse.ArgumentParser:
    """The whole command tree, as data, each leaf carrying the handler it runs (`_leaf`).

    Public because the tree is generated rather than written out: tests walk
    it, one to render every `--help` and hold each against the rule that a
    help text explains itself (`tests/test_cli_help.py`), and others to drive
    every leaf through `main`.
    """
    # The tree says what exists; which command to run when, and why in that
    # order, is the register's bring-up section, which the epilog points at.
    parser = CommandParser(
        prog='credentials',
        description=__doc__,
        epilog=_see_also('§4.1'),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _ = parser.add_argument(
        '--kdbx',
        type=Path,
        default=None,
        help=f'the offline kit to open (default: ${PATH_ENV}; a command that opens the kit refuses without either)',
    )
    _ = parser.add_argument(
        '--escrow',
        type=Path,
        default=None,
        help=f'where the escrowed ciphertexts are filed (default: {escrow.DIRECTORY}/ in this checkout)',
    )
    subjects = parser.add_subparsers(required=True, metavar='<subject>')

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
    roots = root_subject.add_subparsers(required=True, metavar='<root>')

    def list_roots(_args: argparse.Namespace, _context: _Context) -> None:
        for account in masters.ROOTS.values():
            print(f'{account.member}: {_layers(masters.stored(account))}')

    _ = _leaf(
        roots,
        'ls',
        list_roots,
        help='which roots this machine holds, and from which layer; prints no values',
        description=(
            'For every account root, name the layer each of its fields would be answered from -- the '
            'secret store, a token file or the environment -- or list the fields no layer holds at all. '
            'This is the answer to "will the next run stop and ask me something"; nothing is printed but '
            'those layer names.'
        ),
    )

    def remember_root(account: masters.Root, _args: argparse.Namespace, _context: _Context) -> None:
        log.info('remembered %s for %s', ', '.join(masters.remember(account, input)), account.member)

    def forget_root(account: masters.Root, _args: argparse.Namespace, _context: _Context) -> None:
        masters.forget(account)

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
        root_verbs = root_cmd.add_subparsers(required=True, metavar='<verb>')
        _ = _leaf(
            root_verbs,
            'remember',
            functools.partial(remember_root, account),
            help='prompt for it and keep it on this machine',
            description=(
                'Print the console steps that create this root, ask for each of its fields, and keep each '
                'one in the desktop secret store -- or, on a machine with no secret store, in a `0600` '
                'token file under the checkout, the layer every lookup tries next. A value is kept because '
                'it was asked for here, never as a side effect of a run that happened to read it.'
            ),
        )
        _ = _leaf(
            root_verbs,
            'forget',
            functools.partial(forget_root, account),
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
    members = seed_subject.add_subparsers(required=True, metavar='<member>')

    # One row at a time, through the same entrypoint `kit bootstrap` walks: a
    # single-row repair and a whole-kit fill must not be able to write a row
    # two different ways.
    def create_seed(seed: entries.Seed, args: argparse.Namespace, context: _Context) -> None:
        lifecycle.create_seed(seed, kit=context.kit, prompt=input, entry=args.entry, registry=context.registry)

    def rotate_oci(args: argparse.Namespace, context: _Context) -> None:
        _ = oci_iam.rotate_seed(context.kit, seed_entry=args.entry)

    def rotate_b2(args: argparse.Namespace, context: _Context) -> None:
        _ = b2.rotate_seed(context.kit, seed_entry=args.entry)

    def rotate_aws(args: argparse.Namespace, context: _Context) -> None:
        _ = aws.rotate_seed(context.kit, seed_entry=args.entry)

    # The one-time repair for a kit written before the OCI row carried its
    # identity domain: reading the tenancy's domains is the account root's
    # call, so this is the only seed command that borrows one.
    def adopt_oci_domain(args: argparse.Namespace, context: _Context) -> None:
        context.kit.open_for_writing()
        _ = oci_iam.adopt_domain(context.kit, seed_entry=args.entry, root=lifecycle.root(masters.OCI, input))

    # By member, because the module that rotates or repairs a seed is the one
    # its platform has; a register row that offers a verb missing here runs
    # `_unwritten`.
    rotations: dict[str, Handler] = {entries.OCI: rotate_oci, entries.B2: rotate_b2, entries.AWS: rotate_aws}
    repairs: dict[str, Handler] = {entries.OCI: adopt_oci_domain}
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
                    if seed.kind == 'recovery'
                    else (
                        'No API of that platform creates this one, so `create` prints the steps that make '
                        'it in a console and takes what they produce.'
                        if seed.kind == 'console'
                        else 'Its platform can mint it, so no console visit is involved.'
                    )
                )
            ),
        )
        _ = member.add_argument(
            '--entry', default=seed.entry, help=f'the kit entry to read or write instead (default: {seed.entry})'
        )
        seed_verbs = member.add_subparsers(required=True, metavar='<verb>')
        _ = _leaf(
            seed_verbs,
            'create',
            functools.partial(create_seed, seed),
            help={
                'recovery': 'generate it here (bring-up, once)',
                'console': 'record the one a console makes (bring-up, or seed loss)',
                'minted': _CREATE_FROM_ROOT,
            }[seed.kind],
            description={'recovery': _CREATE_RECOVERY, 'console': _CREATE_CONSOLE, 'minted': _CREATE_MINTED}[seed.kind],
        )
        if seed.mints_own_successor:
            _ = _leaf(
                seed_verbs,
                'rotate',
                rotations.get(seed.member, functools.partial(_unwritten, seed, 'rotate')),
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
            _ = _leaf(
                seed_verbs,
                seed.repair.verb,
                repairs.get(seed.member, functools.partial(_unwritten, seed, seed.repair.verb)),
                help=seed.repair.summary,
                description=seed.repair.detail,
            )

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
            'reads, so none of those opens it. A `credentials` command looks for it when it acts on the kit '
            'itself, reads or writes a seed, opens the escrow with the recovery key, or delivers a derived '
            'credential into its slot, since the delivery may open a stack whose passphrase only the kit '
            'recovers; it is unlocked ahead of anything made to be stored in it, and otherwise only once '
            'something in it is needed, and a command that does none of these runs on a machine with no kit. '
            'The `state-backend` commands that reach the CA or the backup identities unlock it too. '
            "It is one file in the operator's synced folder, which $KLUSTER_KDBX names; `--kdbx` names "
            'another for one run, and a command that looks for it with neither is refused. The verbs here act '
            'on the whole of it: `bootstrap` fills one, `rotate` writes a successor, `rewrap` re-encrypts '
            'the escrow to the key it holds, and `ls`/`show` read it without disclosing a secret. The '
            'database is unlocked once per run, from the desktop secret store when `password remember` '
            'put it there and from a prompt otherwise.'
        ),
        epilog=_see_also('§2.1', '§4'),
    )
    kit_verbs = kit_subject.add_subparsers(required=True, metavar='<verb>')

    # The one command that may start from no kit: every other that looks for
    # it needs it to exist already (`_Context.kit`).
    def bootstrap(args: argparse.Namespace, context: _Context) -> None:
        path = context.kit_path
        if kit_stands_at(path):
            kit = context.kit
        else:
            log.info('no kit at %s; creating it', path)
            kit = KdbxStore.create(path, ask_password(path.name, what='new master password'))
        created = lifecycle.bootstrap(kit, prompt=input, only=args.only, registry=context.registry)
        log.info('created %s', ', '.join(created) if created else 'nothing; the kit was already complete')
        # The recovery row is the one whose creation leaves something outside
        # the kit: the recipients file, and a registry that now has somewhere
        # to put ciphertexts but none of them yet.
        if entries.RECOVERY in created:
            log.info('the recovery key is in the kit; commit %s', context.registry.recipients_file)
            for label in escrow.missing(context.registry):
                log.warning('nothing escrowed for %s yet: %s', label, escrow.fill_command(label))

    boot = _leaf(
        kit_verbs,
        'bootstrap',
        bootstrap,
        help='fill a kit with every seed; creates the kit if absent',
        description=(
            'Create every seed the kit does not hold yet, and the kit itself if there is none. No kit is made at a '
            'path that is a link leading nowhere, such as one to a stick that is not mounted: that is refused. A '
            'row a platform can mint is minted; the rest stop and print the console steps that create them, so an '
            'interrupted run is resumed by running this again. The probe is of the kit alone: a row the kit holds '
            'is skipped '
            'whatever has become of the credential behind it at its platform, and replacing that one is '
            '`seed <member> create` -- for every row but the recovery key, which `seed recovery create` '
            'refuses and `kit rotate` replaces. Creating the recovery row also writes the public half of the '
            'recovery key to escrow/RECIPIENTS, which is a file to commit.'
        ),
    )
    _ = boot.add_argument(
        '--only',
        default=None,
        metavar='<member>',
        help='create just this seed, if the kit does not hold it; `--only recovery` is how a kit that predates the escrow gets its key',
    )

    def rotate(args: argparse.Namespace, context: _Context) -> None:
        # The successor is opened or made by `rotate`: opened before its
        # pre-flight where the file exists, so that the rows it holds are what
        # is checked, and made after it where not, so that a `--only` naming
        # no row, or a seed in an account `conventions` does not record,
        # leaves no empty database behind. Opening takes the path the same way
        # every other command opens the kit; creating asks for the new file's
        # password. The member check is `rotate`'s own first step and is made
        # here as well, so that the command's refusal of a typo does not
        # depend on the walk's.
        lifecycle.require_member(args.only)
        # `~` expanded as in the kit's own path: `open` expands it (`locate`),
        # and a successor made at the path as typed would not be found again.
        into: Path = args.into.expanduser()
        rotated = lifecycle.rotate(
            context.kit,
            lifecycle.Successor(
                path=into,
                open=KdbxStore.from_env,
                create=lambda path: KdbxStore.create(path, ask_password(path.name)),
            ),
            prompt=input,
            only=args.only,
            registry=context.registry,
        )
        log.info('rotated %s into %s', ', '.join(rotated), into)
        if entries.RECOVERY in rotated:
            log.warning('commit %s: every ciphertext now opens with the successor key alone', context.registry.root)

    rot = _leaf(
        kit_verbs,
        'rotate',
        rotate,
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

    def rewrap(_args: argparse.Namespace, context: _Context) -> None:
        _ = escrow.rewrap(context.registry, identities=[context.kit.get(escrow.RECOVERY_ENTRY)])

    _ = _leaf(
        kit_verbs,
        'rewrap',
        rewrap,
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

    def list_kit(args: argparse.Namespace, context: _Context) -> None:
        for entry in context.kit.entries(args.group):
            print(entry)

    kit_listing = _leaf(
        kit_verbs,
        'ls',
        list_kit,
        help='list the entry paths this kit holds',
        description=(
            'Print the path of every entry in the kit, one per line, which is how a row is addressed '
            'everywhere else in this tree. Opening the database is all this needs; no field of any entry '
            'is read, so nothing secret can be printed.'
        ),
    )
    _ = kit_listing.add_argument(
        'group', nargs='?', default='/', help='list this group alone, e.g. `seeds` (default: the whole kit)'
    )

    def show_entry(args: argparse.Namespace, context: _Context) -> None:
        for name, value in context.kit.describe(args.entry).items():
            print(f'{name}: {value}')

    show = _leaf(
        kit_verbs,
        'show',
        show_entry,
        help="an entry's non-secret fields",
        description=(
            "Print one entry's Title, UserName, URL and Notes -- the fields that are not the secret. It is "
            'the way to check that a row holds the identifier it should (a key id, an OCID, an age '
            'recipient) without disclosing anything. The password, the attachments and the protected '
            'attributes are not printed by any command here.'
        ),
    )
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
    password_verbs = password.add_subparsers(required=True, metavar='<verb>')

    # Proven to open the database before it is stored: a remembered password
    # that does not work is worse than none.
    def remember_password(_args: argparse.Namespace, context: _Context) -> None:
        password = ask_password(context.kit.path.name)
        context.kit.unlock_with(password)
        context.kit.remember(password)

    def forget_password(_args: argparse.Namespace, context: _Context) -> None:
        context.kit.forget()

    _ = _leaf(
        password_verbs,
        'remember',
        remember_password,
        help="store this database's master password in the desktop secret store",
        description=(
            'Ask for the master password, prove it opens this database, and only then store it under the '
            "database's file name in the desktop secret store, where the file finds it from any directory it "
            'sits in. Proving it first is the point: a remembered password that does not work is worse than '
            'none, because every later run tries it before falling back to the prompt.'
        ),
    )
    _ = _leaf(
        password_verbs,
        'forget',
        forget_password,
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
            'so re-running one is how it is rotated. `generate` and `recover` belong to a row nothing '
            'external can mint: it is random, made here, and escrowed -- encrypted to the '
            "recovery key's public half and committed as a ciphertext under escrow/, its successor drawn by "
            '`generate --rotate`, or, for a backup identity, under a new label -- and each such row '
            "also takes `import`, but for Authelia's storage key, whose database opens only with the key it "
            'was encrypted under. `record` belongs to '
            'a row this system does not produce -- made by a person in a console, where no API of that '
            'platform makes one, drawn by hand, where no console does, or carried from the legacy cluster: '
            'it prints the steps and takes what they produce, into the stack that authenticates with the '
            'value, into the escrow where a row whose consumer is not built yet rests, or sealed to the '
            'cluster. A value the cluster consumes is sealed with kubeseal to the committed certificate of the '
            "sealing key, which the sealing-key row's `generate` or `import` writes, so sealing reaches no "
            'cluster; it is written, as ciphertext anyone may read, into the configuration of the stack that '
            'declares it. `seal` writes that copy afresh from what already holds the value: the stack it was '
            'recorded into, or the escrow. `ls`, '
            "`check` and `sync` act on the map rather than on one row. The physical stack's OCI row also has "
            'the verbs that spend its credential: the OCI calls a recovery procedure makes outside the program.'
        ),
        epilog=_see_also('§3'),
    )
    rows = derived_subject.add_subparsers(required=True, metavar='<row>')

    # Three verbs about the whole map rather than about one row of it.
    def list_map(_args: argparse.Namespace, _context: _Context) -> None:
        for line in slots.describe():
            print(line)

    _ = _leaf(
        rows,
        'ls',
        list_map,
        help='the whole slot map; needs no kit, no token and no network',
        description=(
            'Print every row of the map: where its value comes from, every slot it is delivered into, and '
            'what is still missing for the rows whose consumer is not built yet. The map is a checked-in '
            'file, so this reads no credential of any kind -- it works in a fresh clone, with no kit, no '
            'token and no network.'
        ),
    )
    _ = _leaf(
        rows,
        'check',
        _check,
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

    # The slot map's sink: one row at a time or every row whose value lives
    # elsewhere, each resolved, pushed and verified in the same run.
    def sync(args: argparse.Namespace, context: _Context) -> None:
        filled = slots.sync(_sync_context(context), only=args.only)
        log.info('pushed %s', ', '.join(filled) if filled else 'nothing')

    syncing = _leaf(
        rows,
        'sync',
        sync,
        help='copy the rows whose value lives elsewhere into their GitHub secrets and stack configs',
        description=(
            'Fill the GitHub secrets of the rows whose value can be obtained here again and copied in: an '
            'escrowed secret, recovered with the kit; the `ci` client bundle, issued afresh under the '
            'escrowed CA on every run, so the one CI held is replaced and keeps working until it expires; a '
            'value generated inside a stack and read back out of its state; and a constant this repository '
            'records, for a workflow input that can only be a secret. A row read out of a stack whose secrets '
            "another stack cannot open is copied into that other stack's committed configuration as well -- the "
            "kubeconfig, from physical's state into k8s-base's and apps's -- and a stack already holding the value is left "
            'alone, so the file to commit changes only when the value did. The same copy writes the '
            f"workstation's kubeconfig, at {lib_workstation.KUBECONFIG_NAME}, mode 0600, and leaves a file "
            "already holding the value alone; the talosconfig, out of physical's state too, is written the same way "
            f'to {lib_workstation.TALOSCONFIG_NAME}, its one copy. Resolve, push, verify, per row, so a '
            'first fill and a refill after a channel is lost are one command. '
            'A row born into its slot is out of scope: a minted credential is disclosed once, to the call that '
            'creates it, so its own `mint` fills its slot in the same run and asking again would produce a '
            'different credential. Naming one is refused rather than silently doing nothing.'
        ),
    )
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
    appliance_verbs = appliance_key.add_subparsers(required=True, metavar='<verb>')

    def mint_oci_state_backend(args: argparse.Namespace, context: _Context) -> None:
        _ = derived.oci_state_backend(
            context.kit,
            stack=context.stack(derived.STATE_BACKEND_STACK),
            compartment_id=args.compartment,
            seed_entry=args.entry,
        )

    appliance_mint = _leaf(
        appliance_verbs,
        'mint',
        mint_oci_state_backend,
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

    zones_stacks = _config_stacks(derived.ZONES_ROW)
    zones_row = rows.add_parser(
        derived.ZONES_ROW,
        help='the zone-scoped Cloudflare provider token',
        description=(
            f'The token delivered into the config of each of {", ".join(zones_stacks)}, for the Cloudflare '
            'provider each builds to declare its records. It carries record '
            "edit on the installation's zones and nothing else, so widening it means adding a zone to the "
            "installation's list and running the mint again."
        ),
    )
    zones_verbs = zones_row.add_subparsers(required=True, metavar='<verb>')

    def mint_zones(args: argparse.Namespace, context: _Context) -> None:
        derived.cloudflare_zones(
            context.kit,
            stacks=[context.stack(name) for name in zones_stacks],
            seed_entry=args.entry,
        )

    zones_mint = _leaf(
        zones_verbs,
        'mint',
        mint_zones,
        help='mint it from the seed into the config secret of every stack the row names',
        description=(
            'Open the Cloudflare seed in the kit, look up the ids of the zones this installation owns, '
            'mint a token scoped to exactly those, and write it as an encrypted value into the config of '
            f'every stack the slot map names for the row ({", ".join(zones_stacks)}), each of which must '
            'already exist. The account those zones live in is not written beside it: that is a fact this '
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
    gateway_acme_verbs = gateway_acme.add_subparsers(required=True, metavar='<verb>')

    def mint_gateway_acme(args: argparse.Namespace, context: _Context) -> None:
        _ = derived.cloudflare_gateway_acme(
            context.kit, stack=context.stack(derived.PHYSICAL_STACK), seed_entry=args.entry
        )

    gateway_acme_mint = _leaf(
        gateway_acme_verbs,
        'mint',
        mint_gateway_acme,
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

    gateway_dyndns = rows.add_parser(
        derived.GATEWAY_DYNDNS_ROW,
        help="the gateway's dynamic DNS token",
        description=(
            "The token for `kluster-ddns` on the gateway, which keeps the `A` and `AAAA` records of the home's "
            'public names at the addresses the site holds. Its scope is the zone those names are in, and no other. '
            'Cloudflare scopes a token to zones and not to records, so it can edit every record in that zone '
            'although it needs only those few. It is kept apart from the ACME token so it reaches no record of '
            'the primary zone. Which stack takes it is not a choice -- the token is named after this row, and '
            'minting retires every other token of that name.'
        ),
    )
    gateway_dyndns_verbs = gateway_dyndns.add_subparsers(required=True, metavar='<verb>')

    def mint_gateway_dyndns(args: argparse.Namespace, context: _Context) -> None:
        _ = derived.cloudflare_gateway_dyndns(
            context.kit, stack=context.stack(derived.PHYSICAL_STACK), seed_entry=args.entry
        )

    gateway_dyndns_mint = _leaf(
        gateway_dyndns_verbs,
        'mint',
        mint_gateway_dyndns,
        help="mint it from the seed into the physical stack's config secret",
        description=(
            "Open the Cloudflare seed in the kit, look up the id of the zone the home's public names are in, mint "
            'a token scoped to exactly that, and write it into the stack config as an encrypted value. The run '
            'ends at the committed file, and the change has to be committed afterwards. The new token proves it '
            'can see that zone, as itself, and the config takes it, before a live token of the same name is '
            'retired -- so a push that fails costs a re-run rather than the working token. Re-running this is '
            'the rotation.'
        ),
    )
    _ = gateway_dyndns_mint.add_argument(
        '--entry',
        default=derived.CLOUDFLARE_SEED_ENTRY,
        help=f'the kit entry the seed is read from (default: {derived.CLOUDFLARE_SEED_ENTRY})',
    )
    _add_bundle_dir(gateway_dyndns_mint)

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
    dns01_verbs = dns01.add_subparsers(required=True, metavar='<verb>')

    def mint_dns01(args: argparse.Namespace, context: _Context) -> None:
        _ = derived.cloudflare_dns01(context.kit, sealer=context.sealer, seed_entry=args.entry)

    dns01_mint = _leaf(
        dns01_verbs,
        'mint',
        mint_dns01,
        help="mint it from the seed and seal it into the k8s-base stack's config",
        description=(
            'Open the Cloudflare seed in the kit; mint a token scoped to the '
            'zones the cluster serves; seal it with kubeseal for the Secret the issuer reads, bound to that '
            "Secret's name and namespace; and write the ciphertext in the clear into the config of the stack "
            'that declares the issuer, reading it back. A stack that does not exist and a seed in another '
            'account each refuse before the token exists. A live token of the same name is retired only once '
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
        help="the OCI key the cluster reads the volumes' and VNICs' metrics with, sealed to the cluster",
        description=(
            "The OCI credential the cluster's pull of OCI's metrics signs with: its own IAM user, whose one "
            'statement reads the metrics OCI publishes for the block and boot volumes and the VNICs of the '
            "physical stack's compartment, and nothing else -- not the volumes or the VNICs themselves, nothing "
            'in the tenancy, nothing its policy lets it change; like every OCI user, it manages its own API keys. '
            "Its one consumer is in the cluster, so it is sealed to the cluster's certificate rather than "
            'written as a stack secret. Which stack takes it is not a choice -- the user is named after its role, '
            'and minting retires every other key of that name.'
        ),
    )
    metrics_verbs = metrics.add_subparsers(required=True, metavar='<verb>')

    def mint_metrics(args: argparse.Namespace, context: _Context) -> None:
        _ = derived.oci_metrics(context.kit, sealer=context.sealer, seed_entry=args.entry)

    metrics_mint = _leaf(
        metrics_verbs,
        'mint',
        mint_metrics,
        help="mint the user, group, policy and key from the seed and seal them into the k8s-base stack's config",
        description=(
            'Sign as the OCI seed to create the user, its group and the policy that '
            "lets that group read the volume and VNIC metrics of the physical stack's compartment, and a key, which "
            'is used before anything else happens to it; seal the user, the fingerprint and the key with kubeseal '
            "for the Secret the pull reads, bound to that Secret's name and namespace; and write the ciphertext in "
            'the clear into the config of the stack that declares the pull, reading it back. The tenancy, the '
            'region and the compartment do not travel with the credential: each is a constant `conventions` '
            'names. Everything that can refuse -- the stack, a compartment not recorded yet, the account -- '
            'refuses before the key exists, and a live key of the same name is retired only once the '
            'ciphertext is written. The stack file is then committed. Re-running this is the rotation.'
        ),
    )
    _ = metrics_mint.add_argument(
        '--entry',
        default=derived.OCI_SEED_ENTRY,
        help=f'the kit entry the seed is read from (default: {derived.OCI_SEED_ENTRY})',
    )
    _add_bundle_dir(metrics_mint)

    address = rows.add_parser(
        derived.OCI_ADDRESS_READER_ROW,
        help="the OCI key the cluster reads the state backend's address with, sealed to the cluster",
        description=(
            "The OCI credential the cluster reads the state backend's reserved address with: its own IAM user, "
            'whose policy follows the address to the private IP, the VNIC and the instance it is assigned to, in '
            "the state backend's compartment, and reads nothing an instance carries -- never `read instances`, "
            "which returns the instance's metadata and with it the box's Ignition. It holds nothing in the "
            'tenancy and nothing its policy lets it change; like every OCI user, it manages its own API keys. Its '
            "one consumer is in the cluster, so it is sealed to the cluster's certificate rather than written as "
            'a stack secret. Which stack takes it is not a choice -- the user is named after its role, and '
            'minting retires every other key of that name.'
        ),
    )
    address_verbs = address.add_subparsers(required=True, metavar='<verb>')

    def mint_address(args: argparse.Namespace, context: _Context) -> None:
        _ = derived.oci_address_reader(context.kit, sealer=context.sealer, seed_entry=args.entry)

    address_mint = _leaf(
        address_verbs,
        'mint',
        mint_address,
        help="mint the user, group, policy and key from the seed and seal them into the k8s-base stack's config",
        description=(
            'Sign as the OCI seed to create the user, its group and the policy that '
            'lets that group read the public IPs, and inspect the private IPs, the VNIC attachments and the '
            "instances, of the state backend's compartment, and a key, which is used before anything else "
            'happens to it; seal the user, the fingerprint and the key with kubeseal for the Secret the reading '
            "takes it from, bound to that Secret's name and namespace; and write the ciphertext in the clear into the "
            'config of the stack that declares the reading, reading it back. The tenancy, the region and the '
            'compartment do not travel with the credential: each is a constant `conventions` names. Everything '
            'that can refuse -- the stack, a compartment not recorded, the account -- refuses '
            'before the key exists, and a live key of the same name is retired only once the ciphertext is '
            'written. The stack file is then committed. Re-running this is the rotation.'
        ),
    )
    _ = address_mint.add_argument(
        '--entry',
        default=derived.OCI_SEED_ENTRY,
        help=f'the kit entry the seed is read from (default: {derived.OCI_SEED_ENTRY})',
    )
    _add_bundle_dir(address_mint)

    writer = rows.add_parser(
        derived.B2_WRITER_ROW,
        help="the backup buckets' writer keys, sealed to the cluster",
        description=(
            "The keys VolSync, barman and vmbackup write a namespace's backups with: one per family of each "
            "namespace the census of backed namespaces names, each confined to that family's prefix of the "
            "namespace on its family's bucket, with no capability to delete. The physical stack mints them from the "
            'B2 management key and keeps them in its state; their consumers are in the cluster, so they reach it '
            'sealed.'
        ),
    )
    writer_verbs = writer.add_subparsers(required=True, metavar='<verb>')

    # Out of `physical`'s state rather than minted here, for the writer and
    # the reader keys alike: the stack's apply mints the keys.
    def seal_writers(args: argparse.Namespace, context: _Context) -> None:
        _ = derived.b2_writer_seal(sealer=context.sealer, only=args.only)

    writer_seal = _leaf(
        writer_verbs,
        'seal',
        seal_writers,
        help='seal every writer key physical holds into the config of the stack that reads it',
        description=(
            "Read each writer key out of the physical stack's state, under that stack's own passphrase: "
            "the etcd snapshots' key, and each backed namespace's keys; seal each with kubeseal, a "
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
    reader_verbs = reader.add_subparsers(required=True, metavar='<verb>')

    def seal_readers(args: argparse.Namespace, context: _Context) -> None:
        _ = derived.b2_reader_seal(sealer=context.sealer, only=args.only)

    reader_seal = _leaf(
        reader_verbs,
        'seal',
        seal_readers,
        help='seal every read-only key physical holds into the config of the stack that reads it',
        description=(
            "Read each read-only key out of the physical stack's state, under that stack's "
            'own passphrase; seal each with kubeseal, strict, for the one Secret that reads it; and '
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
            'compartment and, in the tenancy, only the quota and budget its guardrails need and the capacity report. '
            'Which stack takes it is not a choice -- the user is '
            'named after this row, and minting retires every other key of that name.'
        ),
    )
    physical_verbs = physical_key.add_subparsers(required=True, metavar='<verb>')

    def mint_oci_physical(args: argparse.Namespace, context: _Context) -> None:
        _ = derived.oci_physical(
            context.kit,
            stack=context.stack(derived.PHYSICAL_STACK),
            compartment_id=args.compartment,
            seed_entry=args.entry,
        )

    physical_mint = _leaf(
        physical_verbs,
        'mint',
        mint_oci_physical,
        help="mint the user, group, policy and key from the seed into that stack's config secrets",
        description=(
            'Sign as the OCI seed to create the compartment this stack acts in, the user, its group and '
            'the policy that confines that group to the compartment and its tenancy families, '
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

    def converge_physical_policy(_args: argparse.Namespace, context: _Context) -> None:
        oci_iam.converge_policy(context.kit, consumer=conventions.PHYSICAL, seed_entry=derived.OCI_SEED_ENTRY)

    _ = _leaf(
        physical_verbs,
        'policy',
        converge_physical_policy,
        help="set the live policy to this checkout's statements, with the key left as it is",
        description=(
            "Sign as the OCI seed and set the policy of this row's group to the statements of this checkout, which "
            'are printed. The user, the group and the key are left alone, so nothing is delivered and no stack file '
            'changes: it is what a change of the statements needs, where `mint` would rotate the key as well.'
        ),
    )

    # The calls a recovery procedure makes by hand, signed as the credential
    # this row delivers. They need no kit: the key is read out of the stack's
    # configuration with its passphrase's workstation slot (`oci_recovery`).
    # Readings are printed as they come. `read` and `detach` take each OCID in
    # turn, and the first refusal stops the run.
    def spend_physical(
        verb: Callable[[oci_recovery.Session, str], list[oci_recovery.Reading]],
        args: argparse.Namespace,
        _context: _Context,
    ) -> None:
        session = oci_recovery.open_session(oci_recovery.physical_stack(args.bundle_dir))
        for ocid in args.ocid:
            for reading in verb(session, ocid):
                print(reading.line(), flush=True)

    spending = (
        "Signs as the physical stack's own OCI user, its user and private key read out of that stack's "
        'configuration with the passphrase in its workstation slot; no kit is opened. The key goes to '
        'the SDK in memory and is never written or printed. Every call is logged before it is made, and a '
        'refusal from OCI is reported with its status, code, message and request id.'
    )

    def terminate_instances(args: argparse.Namespace, _context: _Context) -> None:
        session = oci_recovery.open_session(oci_recovery.physical_stack(args.bundle_dir))
        for reading in oci_recovery.terminate(session, args.ocid):
            print(reading.line(), flush=True)

    physical_terminate = _leaf(
        physical_verbs,
        'terminate',
        terminate_instances,
        help='terminate instances with their boot volumes, waiting for each to be gone',
        description=(
            'Terminate the instances named, all at once, each with its boot volume deleted. Every instance is read '
            'first, and its boot volume found while it is still attached; an instance that cannot be read ends '
            'nothing. Every termination is then asked for, and each is waited on by name: for the work request OCI '
            'answers with to end -- a few minutes -- and then for the instance and the boot volume to read '
            'TERMINATED. A termination that OCI refuses, whose work request ends anywhere but SUCCEEDED, or that is '
            'not read as gone in time leaves the others waited on and printed; the run then fails, naming each '
            'instance that failed, every error OCI recorded, and what is left of it. An instance already TERMINATING '
            'is waited on and not asked again, and one already TERMINATED is read and left. Prints one reading per '
            'instance and per boot volume, `absent` for one OCI no longer holds. ' + spending
        ),
    )
    _ = physical_terminate.add_argument('ocid', nargs='+', help='the OCID of an instance')
    physical_read = _leaf(
        physical_verbs,
        'read',
        functools.partial(spend_physical, oci_recovery.read),
        help='print the state of instances, public IPs, volumes and boot volumes',
        description=(
            "Print one line per OCID: its kind, display name, OCID and lifecycle state, read off the OCID's own "
            'resource type -- an instance (with its shape and size), a public IP (with its address, lifetime '
            'and the entity it is assigned to), a block volume (with the instances it is attached to) or a '
            'boot volume. A resource OCI answers it does not hold reads `absent`. ' + spending
        ),
    )
    _ = physical_read.add_argument('ocid', nargs='+', help='the OCID of an instance, public IP, volume or boot volume')
    physical_detach = _leaf(
        physical_verbs,
        'detach',
        functools.partial(spend_physical, oci_recovery.detach),
        help='detach block volumes from their instances, waiting for each attachment to read DETACHED',
        description=(
            'Detach each block volume named from the instance it is attached to, wait for the work request to '
            "end and the attachment to read DETACHED, and print the volume's reading. A volume attached to no "
            'instance is read and left; one attached to several is refused. ' + spending
        ),
    )
    _ = physical_detach.add_argument('ocid', nargs='+', help='the OCID of a block volume')

    def report_capacity(args: argparse.Namespace, _context: _Context) -> None:
        session = oci_recovery.open_session(oci_recovery.physical_stack(args.bundle_dir))
        for line in oci_recovery.capacity(session):
            print(line, flush=True)

    physical_capacity = _leaf(
        physical_verbs,
        'capacity',
        report_capacity,
        help='print whether each availability domain has room for a control plane',
        description=(
            'Make a compute capacity report in every availability domain of the region, for one instance of the '
            "control planes' shape and declared size, and print a line for each: its name, its "
            '`availability-status` and its `available-count`, `null` where OCI gives none. ' + spending
        ),
    )
    for spender in (physical_terminate, physical_read, physical_detach, physical_capacity):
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
    management_verbs = management_key.add_subparsers(required=True, metavar='<verb>')

    def mint_b2_management(args: argparse.Namespace, context: _Context) -> None:
        _ = derived.b2_management(context.kit, stack=context.stack(derived.PHYSICAL_STACK), seed_entry=args.entry)

    management_mint = _leaf(
        management_verbs,
        'mint',
        mint_b2_management,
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
    appliance_management_verbs = appliance_management.add_subparsers(required=True, metavar='<verb>')

    def mint_b2_state_backend_management(args: argparse.Namespace, context: _Context) -> None:
        _ = derived.b2_state_backend_management(
            context.kit, stack=context.stack(derived.STATE_BACKEND_STACK), seed_entry=args.entry
        )

    appliance_management_mint = _leaf(
        appliance_management_verbs,
        'mint',
        mint_b2_state_backend_management,
        help="mint it from the seed into the state-backend stack's config secret",
        description=(
            'Sign as the B2 seed to create a fresh management key for the state-backend stack, and write both '
            'halves into its config as encrypted values. The key of that name that was live before is retired '
            'once the successor is verified and the config has taken it, so re-running this is the rotation. '
            'Refused before anything is minted while the stack has no checkpoint: `operator-stack '
            'state-backend pulumi --issue N stack init` creates it. Commit the config afterwards.'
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
    appliance_server_verbs = appliance_server.add_subparsers(required=True, metavar='<verb>')

    # Under the CA the escrow holds, which is why this one opens the kit.
    def issue_state_backend_server(_args: argparse.Namespace, context: _Context) -> None:
        _ = derived.state_backend_server(context.vault, stack=context.stack(derived.STATE_BACKEND_STACK))

    appliance_server_issue = _leaf(
        appliance_server_verbs,
        'issue',
        issue_state_backend_server,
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
    appliance_host_key_verbs = appliance_host_key.add_subparsers(required=True, metavar='<verb>')

    # The public half goes to a file to commit, whose target is checked before
    # anything is drawn.
    def generate_host_key(_args: argparse.Namespace, context: _Context) -> None:
        target = derived.committed_target(derived.HOST_KEY_FILE)
        _ = derived.state_backend_host_key(stack=context.stack(derived.STATE_BACKEND_STACK), public_file=target)

    appliance_host_key_generate = _leaf(
        appliance_host_key_verbs,
        'generate',
        generate_host_key,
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
    appliance_upkeep_verbs = appliance_upkeep.add_subparsers(required=True, metavar='<verb>')

    # Sealed rather than filled: the escrow is opened -- the kit's prompt --
    # only once the seal has found `k8s-base`, so a stack that is not there
    # refuses the run before the kit is read.
    def seal_upkeep(_args: argparse.Namespace, context: _Context) -> None:
        _ = derived.state_backend_upkeep(lambda: context.vault, sealer=context.sealer)

    appliance_upkeep_seal = _leaf(
        appliance_upkeep_verbs,
        'seal',
        seal_upkeep,
        help="issue a fresh bundle from the escrowed CA and seal it into the k8s-base stack's config",
        description=(
            'Recover the CA with the kit and issue a fresh upkeep certificate and '
            "key for the appliance's address; seal each part of the bundle with kubeseal for the Secret the "
            "upkeep mounts, bound to that Secret's name and namespace, under the name the part has in a bundle "
            'directory; and write the ciphertext in the clear into the config of the stack that declares the '
            'upkeep, reading it back. A stack that does not exist refuses before the kit is opened. The stack file '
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
    drill_identity_verbs = drill_identity.add_subparsers(required=True, metavar='<verb>')

    # Drawn here, pushed through the GitHub sink as the admin token -- read
    # out of the `github` stack's config, which is why this opens that stack
    # -- and escrowed nowhere. The public half is written to the appliance's
    # definition, for the operator to commit. The target first: the generator
    # pushes before it writes, and a file no commit picks up must stop it
    # before the push.
    def generate_drill_identity(args: argparse.Namespace, context: _Context) -> None:
        target = appliance_config.drill_recipient_target()
        _ = derived.drill_age_identity(context.forge, recipient_file=target, rotate=args.rotate)

    drill_identity_generate = _leaf(
        drill_identity_verbs,
        'generate',
        generate_drill_identity,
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
    etcd_drill_identity_verbs = etcd_drill_identity.add_subparsers(required=True, metavar='<verb>')

    # Drawn here, sealed to the cluster and escrowed nowhere; the public half
    # is written into `conventions` for the operator to commit with the stack
    # file. The stack's passphrase is not recovered with the kit while its
    # workstation slot holds it, so the run asks for none. The target first:
    # a file no commit picks up must stop the run before anything is drawn or
    # sealed.
    def generate_etcd_drill_identity(_args: argparse.Namespace, context: _Context) -> None:
        target = derived.committed_target(derived.ETCD_DRILL_RECIPIENT_FILE)
        _ = derived.etcd_drill_age_identity(sealer=context.sealer, recipient_file=target)

    etcd_drill_identity_generate = _leaf(
        etcd_drill_identity_verbs,
        'generate',
        generate_etcd_drill_identity,
        help="draw it: the private half sealed into the k8s-base stack's config, the public half into a file",
        description=(
            'Hold the k8s-base stack to exist; then draw a fresh age identity, '
            'seal it with kubeseal for the Secret the verify reads, bound to that name and namespace, write the '
            "ciphertext in the clear into the k8s-base stack's config and read it back, and only then write the "
            f'public half to `src/kluster/conventions/{derived.ETCD_DRILL_RECIPIENT_FILE.name}`, a file to commit '
            "with the stack file. The stack is opened under its passphrase's workstation slot, and nothing is "
            'read from the kit. '
            'Re-running this is the rotation: the private half cannot be read back, so each run draws a fresh '
            'identity over both halves.'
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
    drill_credentials_verbs = drill_credentials.add_subparsers(required=True, metavar='<verb>')

    def mint_drill_credentials(args: argparse.Namespace, context: _Context) -> None:
        _ = derived.drill_credentials(
            context.kit,
            context.forge,
            only=args.only,
            oci_seed_entry=args.oci_entry,
            b2_seed_entry=args.b2_entry,
        )

    drill_credentials_mint = _leaf(
        drill_credentials_verbs,
        'mint',
        mint_drill_credentials,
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
    freshness_verbs = freshness_key.add_subparsers(required=True, metavar='<verb>')

    def mint_freshness(args: argparse.Namespace, context: _Context) -> None:
        _ = derived.b2_freshness_dumps(context.kit, sealer=context.sealer, seed_entry=args.entry)

    freshness_mint = _leaf(
        freshness_verbs,
        'mint',
        mint_freshness,
        help="mint it from the seed and seal it into the k8s-base stack's config",
        description=(
            'Hold the k8s-base stack to exist; then sign as the B2 seed to mint a key that lists the dump prefix '
            'of the bucket the appliance dumps into and can do nothing else, and '
            "prove it by listing that prefix as itself. Seal it with kubeseal for the Secret the cluster's "
            "dump-age check reads, bound to that Secret's name and namespace, and write the ciphertext in the "
            "clear into the k8s-base stack's config, reading it back. The key of that name that was live before "
            'is retired only once the ciphertext is written, so a run that fails leaves the working key alone. '
            'A stack that does not exist refuses before the seed is opened. Commit the stack file; re-running this '
            'is the rotation.'
        ),
    )
    _ = freshness_mint.add_argument(
        '--entry',
        default=derived.B2_SEED_ENTRY,
        help=f'the kit entry the seed is read from (default: {derived.B2_SEED_ENTRY})',
    )
    _add_bundle_dir(freshness_mint)

    # The archive bucket's two keys, from the AWS seed: one declares the
    # bucket, one writes and restores what is in it, and neither can do the
    # other's work.
    archive_management = rows.add_parser(
        derived.AWS_ARCHIVE_MANAGEMENT_ROW,
        help='the AWS key the archive bucket is declared with',
        description=(
            f'The AWS access key the {derived.ARCHIVE_STACK} stack declares the archive bucket '
            f'(`{conventions.BUCKET_ARCHIVE}`) and its settings with. It creates the bucket, reads every setting of '
            'it, and writes its versioning, its lifecycle, its public access block, its ownership controls and its '
            'tags. It reads, writes and deletes no object, and deletes no bucket.'
        ),
    )
    archive_management_verbs = archive_management.add_subparsers(required=True, metavar='<verb>')

    def mint_archive_management(args: argparse.Namespace, context: _Context) -> None:
        _ = derived.aws_archive_management(
            context.kit, stack=context.stack(derived.ARCHIVE_STACK), seed_entry=args.entry
        )

    archive_management_mint = _leaf(
        archive_management_verbs,
        'mint',
        mint_archive_management,
        help=f"mint it from the seed into the {derived.ARCHIVE_STACK} stack's config secret",
        description=(
            'Sign as the AWS seed to converge the IAM user, which carries the permissions boundary, and its policy, '
            'and to make an access key of it; use that key until AWS takes it; and write both halves into the stack '
            'config as encrypted values. The key that was live before is retired once the config has taken the new '
            'one. IAM allows a user two keys, so a run that finds two, which one that stopped before its end leaves, '
            'deletes the newer before it makes its own. A run that fails before its delivery leaves the live key '
            'working, but where that newer one was it: then the stack has no working key until a run delivers. '
            'Commit the config afterwards; re-running this is the rotation.'
        ),
    )
    archive_writer = rows.add_parser(
        derived.AWS_ARCHIVE_WRITER_ROW,
        help='the AWS key the archive bucket is written with, sealed to the cluster',
        description=(
            f'The AWS access key the copies in the archive bucket (`{conventions.BUCKET_ARCHIVE}`) are written with, '
            'and read back with for a restore. It lists the bucket and its versions, and reads, writes, restores and '
            'deletes objects. It deletes no version of one, so what it deletes or overwrites can be brought back for '
            "as long as the bucket's lifecycle keeps old versions. It lands sealed to the cluster's certificate in "
            f"the {conventions.sealed.ARCHIVE_WRITER_KEY.stack} stack's config."
        ),
    )
    archive_writer_verbs = archive_writer.add_subparsers(required=True, metavar='<verb>')

    def mint_archive_writer(args: argparse.Namespace, context: _Context) -> None:
        _ = derived.aws_archive_writer(context.kit, sealer=context.sealer, seed_entry=args.entry)

    archive_writer_mint = _leaf(
        archive_writer_verbs,
        'mint',
        mint_archive_writer,
        help=f"mint it from the seed and seal it into the {conventions.sealed.ARCHIVE_WRITER_KEY.stack} stack's config",
        description=(
            'Hold the stack to exist; then sign as the AWS seed to converge the IAM user, which carries the '
            'permissions boundary, and its policy, and to make an access key of it, and use that key until AWS takes '
            'it. '
            f'Seal it with kubeseal for the {conventions.sealed.ARCHIVE_WRITER_KEY.namespace} namespace, under any '
            "name there, and write the ciphertext in the clear into the stack's config, reading it back. The key that "
            'was live before is retired only once the ciphertext is written. IAM allows a user two keys, so a run '
            'that finds two, which one that stopped before its end leaves, deletes the newer before it makes its own. '
            'A run that fails before its delivery leaves the live key working, but where that newer one was it: then '
            'the cluster has no working key until a run delivers. Commit the stack file; re-running this is the '
            'rotation.'
        ),
    )
    for archive_mint in (archive_management_mint, archive_writer_mint):
        _ = archive_mint.add_argument(
            '--entry',
            default=derived.AWS_SEED_ENTRY,
            help=f'the kit entry the seed is read from (default: {derived.AWS_SEED_ENTRY})',
        )
        _add_bundle_dir(archive_mint)

    # The rows whose credential a person makes rather than a seed minting it:
    # in the console that checks it -- an appliance of the installation, or
    # the platform itself -- or, where no console makes one, by drawing it.
    # `record` prints the steps that create it, takes the value without
    # echoing it and pushes it into the stack that reads it (`devices.py`);
    # nothing here mints anything, so the delivery is the whole of the act.
    #
    # Which stack takes it comes from the row rather than from an argument:
    # the credential authenticates against one device, and one stack talks to
    # that device. A row the cluster needs too is sealed in the same run.
    def record_device(device: devices.Device, args: argparse.Namespace, context: _Context) -> None:
        _ = devices.deliver(
            device,
            stack=context.stack(device.stack),
            given={field.name: getattr(args, field.dest) for field in device.fields},
            sealer=None if device.sealed is None else context.sealer,
        )

    def seal_device(device: devices.Device, _args: argparse.Namespace, context: _Context) -> None:
        devices.seal(device, stack=context.stack(device.stack), sealer=context.sealer)

    for device in devices.DEVICES.values():
        device_row = rows.add_parser(
            device.member,
            help=f'{device.title}, made by a person rather than minted',
            description=(
                f'Nothing here mints {device.title}: a person makes it, by the steps `record` prints, and '
                f"this side of the system only delivers it, into the {device.stack} stack's config."
            ),
        )
        device_verbs = device_row.add_subparsers(required=True, metavar='<verb>')
        sealed = (
            ''
            if device.sealed is None
            else (
                ' The cluster needs it too, so the same run seals it with kubeseal '
                f"and writes the ciphertext into the {device.sealed.stack} stack's config."
            )
        )
        record = _leaf(
            device_verbs,
            'record',
            functools.partial(record_device, device),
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
            sealing_verb = _leaf(
                device_verbs,
                'seal',
                functools.partial(seal_device, device),
                help=f"seal what the {device.stack} stack holds into the {device.sealed.stack} stack's config",
                description=(
                    f"Read the value back out of the {device.stack} stack's config, seal it with kubeseal to "
                    "the sealing key's committed certificate, and write the ciphertext in the clear into the "
                    f"{device.sealed.stack} stack's config, reading it back. It seals the value already "
                    'in force again, as to a sealing key drawn since; `record` takes a fresh value and seals it in '
                    'the same run. Every run writes fresh ciphertext. Then commit the config.'
                ),
            )
            _add_bundle_dir(sealing_verb)

    # The rows this system does not produce whose one consumer is in the
    # cluster: no stack holds them as a secret, and `record` seals what it
    # takes.
    def record_and_seal(row: devices.SealedRecord, args: argparse.Namespace, context: _Context) -> None:
        devices.record_sealed(
            row,
            sealer=context.sealer,
            given={field.name: getattr(args, field.dest) for field in row.fields},
        )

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
        sealed_verbs = sealed_row.add_subparsers(required=True, metavar='<verb>')
        sealed_take = _leaf(
            sealed_verbs,
            sealed_record.verb,
            functools.partial(record_and_seal, sealed_record),
            help=f"seal what is {sealed_record.taken} into the {sealed_record.sealed.stack} stack's config",
            description=(
                'Print the steps that produce it, take its value without echoing it, seal the value with '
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

    # The agent surfaces' connectors: a secret with one half at a vendor, which
    # a person pastes, and one in the cluster, which is sealed. The terminal is
    # handed over here, so what a secret is shown on is one argument.
    def generate_connector_secrets(args: argparse.Namespace, context: _Context) -> None:
        _ = connectors.generate(
            sealer=context.sealer, directory=pulumi_config.project_dir(), terminal=sys.stdout, only=args.only
        )

    def record_connector_redirect(args: argparse.Namespace, context: _Context) -> None:
        connectors.record_redirect(args.connector, sealer=context.sealer, given=getattr(args, connectors.REDIRECT.dest))

    connector_names = [connector.name for connector in conventions.sso.CONNECTORS]
    connector_row = rows.add_parser(
        connectors.ROW,
        help="the client secrets the agent surfaces' connectors sign in to the portal with",
        description=(
            f'An agent surface at a vendor ({", ".join(connector_names)}) calls a service here through a connector '
            'a person adds there, and the connector proves itself to the portal with a client secret. A person '
            "pastes the secret into the vendor's settings, which no command here can write to; the portal holds a "
            f'digest of it, sealed into the {conventions.sealed.CONNECTOR_SECRETS.stack} stack.'
        ),
    )
    connector_verbs = connector_row.add_subparsers(required=True, metavar='<verb>')
    connector_generate = _leaf(
        connector_verbs,
        'generate',
        generate_connector_secrets,
        help='draw each secret that is not drawn yet, seal its digest, and show the secret once',
        description=(
            'For each connector whose secret is not drawn yet: draw one, seal its digest with kubeseal, write the '
            f"ciphertext in the clear into the {conventions.sealed.CONNECTOR_SECRETS.stack} stack's config, reading "
            "it back, and show the server's address and the connector's identifier and secret, to paste into the "
            "connector's settings there and then. "
            'The secret is shown this once and kept nowhere here, so standard output has to be a terminal: a pipe '
            'or a file is refused before anything is drawn. A connector whose digest the config holds is left '
            'alone, and a run with none left to draw is refused. Then commit the config.'
        ),
    )
    _ = connector_generate.add_argument(
        '--only',
        choices=connector_names,
        default=None,
        metavar='<connector>',
        help=(
            'draw the secret of this connector alone, a new one where one is drawn already: the surface that holds '
            'the old secret is cut off until the new one is pasted'
        ),
    )
    _add_bundle_dir(connector_generate)
    connector_redirect = _leaf(
        connector_verbs,
        'record-redirect',
        record_connector_redirect,
        help='take a redirect address its vendor makes for one connector, and seal it',
        description=(
            'Some vendors send the browser back to an address made of an identifier of the connector itself. This '
            'takes that address without echoing it, as itself or in the whole address of the request to '
            f'{connectors.AUTHORIZATION} that starts a sign-in at the portal, refuses one that is not a whole https '
            "address outside this installation's zones, seals it with kubeseal beside the connector's digest, and "
            f"writes the ciphertext in the clear into the {conventions.sealed.CONNECTOR_SECRETS.stack} stack's config, reading it "
            'back. Then commit the config. A connector added again has another address, and is recorded again.'
        ),
    )
    redirected = [connector.name for connector in connectors.sealed_redirects()]
    _ = connector_redirect.add_argument(
        'connector',
        choices=redirected,
        metavar='<connector>',
        help=f'whose address it is: {", ".join(redirected)}',
    )
    _ = connector_redirect.add_argument(
        connectors.REDIRECT.flag,
        default=None,
        metavar='<path>',
        help=f'read the address from a file rather than a prompt (`{devices.STDIN}` reads stdin)',
    )
    _add_bundle_dir(connector_redirect)

    # The rows drawn here whose one consumer is in the cluster: nothing outside
    # makes them, and `generate` seals what it draws.
    def draw_and_seal(draw: devices.SealedDraw, _args: argparse.Namespace, context: _Context) -> None:
        devices.generate_sealed(draw, sealer=context.sealer)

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
        drawn_verbs = drawn_row.add_subparsers(required=True, metavar='<verb>')
        drawing = _leaf(
            drawn_verbs,
            sealed_draw.verb,
            functools.partial(draw_and_seal, sealed_draw),
            help=f"draw it and seal it into the {sealed_draw.sealed.stack} stack's config",
            description=(
                f'Hold the {sealed_draw.sealed.stack} stack to exist, draw a fresh value, seal it with kubeseal, and '
                f"write the ciphertext in the clear into the {sealed_draw.sealed.stack} stack's config, reading it back. "
                'Then commit the config. Running it again is the rotation: the value cannot be read back, so each '
                'run draws a fresh one.'
            ),
        )
        _add_bundle_dir(drawing)

    # The escrowed rows: the register's rows whose slot names the escrow, whose
    # ciphertexts are committed and open with the one recovery key the kit holds. Which verbs a
    # row has follows from its origin -- a row drawn here is generated or taken
    # on as it stands, and a row made in a console is recorded -- so a tree
    # built from the register cannot offer a draw for a value nothing here can
    # draw. Escrowing is part of every one of them, so no verb here hands out a
    # secret the registry does not carry. The row's escrow label travels on the
    # namespace rather than as an argument -- the directory keeps its `/`
    # paths, and the tree names the row the way every other row is named
    # (`escrow.row_name`).
    #
    # generate -> escrow -> push: the value reaches the slot the map names for
    # it in the same run, and the push lives here rather than in the registry
    # so that opening an escrow never writes to a checkout. Every writer takes
    # the kit's recovery key along with the registry, because what it writes
    # has to open with it (credentials.md §2.2).
    #
    # A generation that stands is refused before the kit is opened, unless
    # `--rotate` asks for its successor (`derived.refuse_unasked_generation`).
    # `recover` finishes a run that stopped between the ciphertext and the slot.
    def generate_escrowed(args: argparse.Namespace, context: _Context) -> None:
        slot = escrow.slot(args.label)
        derived.refuse_unasked_generation(
            context.registry,
            args.label,
            rotate=args.rotate,
            finish=None if slot is None else f'`credentials derived {escrow.row_name(args.label)} recover`',
        )
        _write_slot(args.label, escrow.generate(context.vault, args.label))

    # A backup generation holds one identity for its lifetime, and its public
    # half is a line of the committed recipients file: `generate` draws the
    # generation where the escrow has none, and recovers it where it has, and
    # writes that line either way.
    def generate_backup_generation(args: argparse.Namespace, context: _Context) -> None:
        target = derived.committed_target(derived.BACKUP_RECIPIENTS_FILE)
        _ = derived.backup_age_recipient(context.vault, args.label, recipients_file=target)

    # Read before the kit is unlocked, so an empty pipe is refused without a
    # password prompt in front of it.
    def import_escrowed(args: argparse.Namespace, context: _Context) -> None:
        value = _imported(args)
        _ = escrow.adopt(context.vault, args.label, value)

    # What it refuses by is in the checkout, so it is handed the vault to open
    # rather than one already opened, and refuses before the kit's password is
    # asked for; `seal_storage_key` below, the same.
    def generate_storage_key(args: argparse.Namespace, context: _Context) -> None:
        _ = derived.authelia_storage_key_generate(
            lambda: context.vault,
            registry=context.registry,
            directory=pulumi_config.project_dir(),
            rotate=args.rotate,
        )

    # The escrowed rows sealed to the cluster, from the escrow. The
    # sealer comes before the vault, so a checkout with no certificate to seal
    # to is refused before the kit's password is asked for.
    def seal_storage_key(args: argparse.Namespace, context: _Context) -> None:
        _ = derived.authelia_storage_key_seal(
            lambda: context.vault, registry=context.registry, sealer=context.sealer, generation=args.generation
        )

    # The console-made rows sealed to the cluster, by label.
    app_key_seals = {
        escrow.ALERTS_KEY: derived.github_alerts_key_seal,
        escrow.TRIGGER_KEY: derived.github_trigger_key_seal,
    }

    def seal_app_key(args: argparse.Namespace, context: _Context) -> None:
        sealer = context.sealer
        _ = app_key_seals[args.label](context.vault, sealer=sealer)

    # Such a row's `record` is also its seal, so the key a console visit makes
    # is sealed for the cluster in the run that escrows it.
    def record_app_key(args: argparse.Namespace, context: _Context) -> None:
        sealer = context.sealer
        _ = app_key_seals[args.label](context.vault, sealer=sealer, recorded=_recorded(args, context))

    # The console-made rows. The registry is opened rather than only written
    # to: whether this value is already filed is answered by comparing against
    # what it holds, which is what makes a re-run file no second copy of one
    # key.
    def record_escrowed(args: argparse.Namespace, context: _Context) -> None:
        _ = escrow.record(context.vault, args.label, _recorded(args, context))

    def recover_escrowed(args: argparse.Namespace, context: _Context) -> int:
        return _recover(args, context.vault)

    # The sealing key's row: each verb that files a generation writes its
    # certificate into the committed file, and two verbs serve the key itself,
    # one making the cluster hold it and one proving what it opens. `import` of
    # the newest generation finishes a `generate` that stopped before the
    # certificate was written.
    def generate_sealing_key(args: argparse.Namespace, context: _Context) -> None:
        row = f'credentials derived {derived.SEALING_KEY_ROW}'
        derived.refuse_unasked_generation(
            context.registry,
            args.label,
            rotate=args.rotate,
            finish=f'piping what `{row} recover` prints into `{row} import`',
        )
        target = derived.committed_target(derived.SEALING_CERTIFICATE_FILE)
        _ = derived.sealing_key_generate(context.vault, certificate_file=target)

    def import_sealing_key(args: argparse.Namespace, context: _Context) -> None:
        target = derived.committed_target(derived.SEALING_CERTIFICATE_FILE)
        _ = derived.sealing_key_import(lambda: context.vault, _piped_in(args.label), certificate_file=target)

    def restore_sealing_key(_args: argparse.Namespace, context: _Context) -> None:
        _ = derived.sealing_key_restore(
            lambda: context.vault,
            registry=context.registry,
            physical=context.stack(derived.PHYSICAL_STACK),
            certificate_file=derived.SEALING_CERTIFICATE_FILE,
        )

    def check_sealing_key(_args: argparse.Namespace, context: _Context) -> int:
        found = derived.sealing_key_check(
            lambda: context.vault, registry=context.registry, directory=pulumi_config.project_dir()
        )
        for ciphertext, generations in found.opened.items():
            if generations:
                log.info('%s opens under generation %s', ciphertext, ', '.join(map(str, generations)))
            else:
                log.error('%s opens under no escrowed generation: %s', ciphertext, '; '.join(found.refused[ciphertext]))
        for ciphertext in found.ported:
            log.info('%s is ported from the legacy cluster and opens under a legacy key; not opened here', ciphertext)
        return 1 if found.unopened else 0

    # `physical`'s row has a verb of its own: the stack is moved off the stack
    # passphrase once, and onto each rotation of its own, from a workstation
    # holding the kit that recovers both.
    def re_encrypt_physical(args: argparse.Namespace, context: _Context) -> None:
        _ = lifecycle.re_encrypt_physical(context.kit, args.bundle_dir, context.registry)

    # The stack passphrase's own rotation: every stack under it, moved onto
    # its newest generation from a workstation holding the kit.
    def re_encrypt_stacks(args: argparse.Namespace, context: _Context) -> None:
        moved = lifecycle.re_encrypt_stacks(context.kit, args.bundle_dir, context.registry)
        log.info('moved %s', ', '.join(moved) if moved else 'nothing')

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
        escrow_verbs = escrowed.add_subparsers(required=True, metavar='<verb>')
        if drawn:
            drawing = _leaf(
                escrow_verbs,
                'generate',
                (
                    generate_sealing_key
                    if label.name == escrow.SEALING_KEY
                    else generate_storage_key
                    if label.name == escrow.AUTHELIA_STORAGE_KEY
                    else generate_backup_generation
                    if label.single
                    else generate_escrowed
                ),
                help=(
                    'draw the key of an Authelia with no database yet and escrow it'
                    if label.name == escrow.AUTHELIA_STORAGE_KEY
                    else "draw this row's one generation, or recover it, and write its public half"
                    if label.single
                    else "draw this row's first generation, or its next with --rotate, and escrow it"
                ),
                description=(
                    "Draw Authelia's storage key where the installation has none, and write its ciphertext under "
                    "escrow/, a file to commit; `seal` is the next step. While the apps stack's config holds a sealed "
                    'copy of the key it is refused, since an Authelia may already have a database encrypted under it. '
                    'While the config holds none and the escrow already holds a generation, nothing is drawn, and '
                    '`seal` seals that one. Both are read in the checkout, before the kit is opened. With --rotate it '
                    'files the next generation instead, the first step of replacing the key on purpose; the server '
                    'goes on with the earlier one until `seal` is given the new one by its number, which stops the '
                    'server until the operator has re-keyed the database.'
                    if label.name == escrow.AUTHELIA_STORAGE_KEY
                    else 'Draw a fresh random secret, check it against the shape this row is supposed to hold, and '
                    'write its ciphertext before handing it to anything -- so no run can leave a generated '
                    'secret the escrow does not carry. The new ciphertext is a file to commit.'
                    + (
                        ' A label holds one identity for its lifetime, so where the escrow already holds it, it is '
                        'recovered and nothing is drawn. Either way its public half is written into the committed '
                        'recipients file.'
                        if label.single
                        else ' Where the escrow already holds a generation it is refused before the kit is opened, '
                        'since the newest generation is the one every command that reads the row takes. With --rotate '
                        'it files the next one, and the previous one is still what production holds until whatever '
                        'consumes this row is re-run against the new one, which is what makes rotating a credential a '
                        'decision rather than a side effect.'
                    )
                    + (
                        ' The sealing key is drawn as the controller draws its own, an RSA key of 4096 bits under a '
                        'self-signed certificate valid for ten years from now, and its certificate is written into '
                        'the committed certificate file, the public half of the newest generation, a file to commit '
                        "with the ciphertext; restore is what puts it in the cluster. A disclosed key's successor is drawn "
                        'with --rotate.'
                        if label.name == escrow.SEALING_KEY
                        else ''
                    )
                ),
            )
            # Not a backup label, which holds one value for its lifetime.
            if not label.single:
                _ = drawing.add_argument(
                    '--rotate',
                    action='store_true',
                    help=(
                        'file the next generation, for a database that is then re-keyed to it'
                        if label.name == escrow.AUTHELIA_STORAGE_KEY
                        else 'file the next generation, which what consumes the row then has to take on'
                    ),
                )
            # Authelia's storage key takes no `import`: `generate` draws every
            # generation of it (docs/credentials.md §2.2).
            if label.name == escrow.SEALING_KEY:
                _ = _leaf(
                    escrow_verbs,
                    'import',
                    import_sealing_key,
                    help='escrow a sealing key a controller already seals with as the next generation',
                    description=(
                        "Take the key a cluster's sealed-secrets controller already seals with -- its certificate "
                        'and then its private key, as the Secret the controller keeps it in holds them -- from '
                        'standard input, and file it as the next generation, so nothing sealed to it has to be '
                        'sealed again. Refused before the kit is opened unless the certificate certifies the key '
                        'beside it, and refused when its certificate starts no later than the newest '
                        "generation's, since the controller seals to the key whose certificate starts latest. A key "
                        "already escrowed is filed no second time. The newest generation's certificate is written "
                        'into the committed certificate file; it and the new ciphertext are files to commit.'
                    ),
                )
            elif label.name != escrow.AUTHELIA_STORAGE_KEY:
                adopt = _leaf(
                    escrow_verbs,
                    'import',
                    import_escrowed,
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
        else:
            sealed_too = label.name in app_key_seals
            recording = _leaf(
                escrow_verbs,
                'record',
                record_app_key if sealed_too else record_escrowed,
                help=(
                    'print the console steps, escrow what they produce and seal it to the cluster'
                    if sealed_too
                    else 'print the console steps and escrow what they produce'
                ),
                description=(
                    'Print the steps that create this credential in the console that holds it, take the '
                    "value from standard input or from the file --from-file names, and file it as this row's "
                    'next generation -- never from an argument another process could read out of the process '
                    'table. Nothing here mints it and nothing here can mint its successor, so re-running this '
                    'with a value created there again is how a rotation starts; it then reaches every GitHub '
                    'secret the row has by `credentials derived sync --only <row>`, before the superseded value '
                    'is revoked in that console. A value the registry already '
                    'holds is recognized and filed no second time, which is what makes a re-run safe. The new '
                    'ciphertext is a file to commit.'
                    + (
                        ' Then seal the generation that holds it with kubeseal, strict, for its Secret in the '
                        "cluster, and write the ciphertext in the clear into the k8s-base stack's "
                        'config, reading it back; a k8s-base stack that does not exist is refused before anything is '
                        'written. Commit the config with the ciphertext.'
                        if sealed_too
                        else ''
                    )
                ),
            )
            source = recording.add_mutually_exclusive_group()
            _ = source.add_argument(
                '--from-kit',
                action='store_true',
                help='read it from the seed entry a kit still carries it in, rather than standard input',
            )
            _ = source.add_argument(
                '--from-file',
                type=Path,
                default=None,
                metavar='<path>',
                help='read it from this file, as a console downloads it, rather than standard input',
            )
            if sealed_too:
                _add_bundle_dir(recording)
        recover = _leaf(
            escrow_verbs,
            'recover',
            recover_escrowed,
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
        if label.name == escrow.SEALING_KEY:
            restore = _leaf(
                escrow_verbs,
                'restore',
                restore_sealing_key,
                help='make the cluster hold every escrowed generation and seal to the newest',
                description=(
                    "Open every generation with the kit and, with the kubeconfig in the physical stack's state, "
                    "write each one the controller's namespace lacks as a Secret of its own, labelled active; label "
                    'retired every active key whose certificate starts later than the newest generation, which a '
                    'controller that started without the escrowed key drew for itself, and leave an earlier one, '
                    "the legacy cluster's, as it is. A Secret named for a generation this checkout's escrow lacks "
                    'refuses the run: the checkout is behind. The controller reads its keys at its start, so it is '
                    'restarted where this run changed anything or where it does not serve the committed '
                    'certificate, and the certificate it then serves is held to the committed one; a run that '
                    'stopped before its restart is finished by the next. Before the controller is installed, the '
                    'keys are written and its first start reads them. It writes through the API server and '
                    'through no stack, and a run on a cluster that already holds the generations and serves the '
                    'newest changes nothing.'
                ),
            )
            _add_bundle_dir(restore)
            _ = _leaf(
                escrow_verbs,
                'check',
                check_sealing_key,
                help='open every sealed ciphertext in the stack files with the escrowed generations',
                description=(
                    "Open every generation with the kit and try each sealed ciphertext the checkout's stack files "
                    'hold against each, offline, with kubeseal --recovery-unseal, as the Secret its census row '
                    'names: it prints which generations open each one, and which open under none, which fails '
                    'the run. A ciphertext no census row names is one ported from the legacy cluster, sealed to a '
                    'legacy key in a namespace only its component names; it is listed apart and not opened. No '
                    'plaintext is kept or printed, and no cluster is reached.'
                ),
            )
        if label.name == escrow.AUTHELIA_STORAGE_KEY:
            storage_seal = _leaf(
                escrow_verbs,
                'seal',
                seal_storage_key,
                help="seal an escrowed generation into the apps stack's config",
                description=(
                    "Open this row's escrowed generation with the kit's recovery key, seal the key with "
                    'kubeseal for the Secret the Authelia server reads, bound to '
                    "its name and namespace, and write the ciphertext in the clear into the apps stack's config, "
                    'reading it back. This is the step after a `generate` on an installation whose Authelia has no '
                    'database yet, and wherever that config holds no ciphertext of it that the cluster can open. '
                    'With more than one generation escrowed, --generation names the one the server is to be given, and '
                    'without it nothing is sealed: the newest is never taken for it. Refused, writing nothing, while '
                    'nothing is escrowed. '
                    'Every run writes fresh ciphertext. Then commit the config.'
                ),
            )
            _ = storage_seal.add_argument(
                '--generation',
                type=int,
                default=None,
                metavar='<n>',
                help='the generation the server is to be given (needed once more than one is escrowed)',
            )
            _add_bundle_dir(storage_seal)
        if label.name in app_key_seals:
            newest_seal = _leaf(
                escrow_verbs,
                'seal',
                seal_app_key,
                help="seal the newest escrowed generation into the k8s-base stack's config",
                description=(
                    "Open the newest generation of this row with the kit's recovery key, seal the key with "
                    'kubeseal strict for its Secret in the '
                    "monitoring namespace, and write the ciphertext in the clear into the k8s-base stack's config, "
                    'reading it back. This is the step wherever that config holds no ciphertext of it that the '
                    'cluster can open; a new key is sealed by `record`. Refused, writing nothing, while nothing is '
                    'escrowed. Every run writes fresh ciphertext. Then commit the config.'
                ),
            )
            _add_bundle_dir(newest_seal)
        if label.name == escrow.PHYSICAL_PASSPHRASE:
            moving = _leaf(
                escrow_verbs,
                're-encrypt',
                re_encrypt_physical,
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
            moving = _leaf(
                escrow_verbs,
                're-encrypt',
                re_encrypt_stacks,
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


def _unwritten(seed: entries.Seed, verb: str, _args: argparse.Namespace, _context: _Context) -> None:
    """A verb the register offers for a seed whose implementation is not written: refused by name."""
    raise KdbxError(f'`seed {seed.member} {verb}` is in the register (§2) but not yet implemented')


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
    read unstarted (`slots.Context`), and every other command through its own
    (`_Context.forge`).
    """
    return github_secrets.Forge(
        token=devices.borrow(devices.DEVICES[devices.GITHUB_ADMIN], stack=open_stack(derived.GITHUB_STACK))
    )


def _sync_context(context: _Context) -> slots.Context:
    """What `derived sync` may reach for, with everything slow left unopened.

    Each is an opener rather than a value: the admin token, read out of the
    `github` stack under the operator passphrase, only for a row with a GitHub
    slot, so copying the kubeconfig into two stacks' configuration needs
    neither; the kit's escrow only for a row recovered from it; and the
    backend only for a row that reads or writes a stack. The kit alone is
    found first, not unlocked, so a run with none is refused once, rather
    than at each row that comes to need it.

    The `github` stack the token is read from is the slot context's own
    (`slots.Context.stack`) and not the command's (`_Context.stack`), so the
    read is one of the runs the slot context answers for: a backend already
    stopped at the runner's bound earlier in the walk refuses it unstarted
    rather than being waited out again.
    """
    _ = context.kit
    walk = slots.Context(
        open_forge=lambda: _forge(walk.stack),
        open_vault=lambda: context.vault,
        open_environment=lambda: context.environment,
    )
    return walk


def _check(_args: argparse.Namespace, context: _Context) -> int:
    """`derived check`, which reads the registry and opens nothing: no kit, no stack.

    Every problem is printed rather than the first one: a registry is checked
    to learn what is wrong with it, and stopping at the first missing label
    would turn one look into several.
    """
    registry = context.registry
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


def _recorded(args: argparse.Namespace, context: _Context) -> str:
    """The value `derived <row> record` is to escrow: a retired kit row, a file, or standard input.

    The console steps are printed in every case, because they are the
    register's answer to "where does this come from" and a run that pipes the
    value in is exactly the run whose operator has not just read them.

    The kit is a source for one reason: a kit that carries this row as a seed
    holds the only copy of its value, and reading that out beats a console
    visit that would rotate a live credential for no reason. A file is one
    because a console hands some values over as one, an App's private key
    among them; its path is no secret, and the value read from it reaches no
    argument list.
    """
    escrow.announce(args.label)
    if args.from_kit:
        return escrow.from_kit(context.kit, args.label)
    source: Path | None = args.from_file
    if source is None:
        return _piped_in(args.label)
    value = read_named_file(source, named_by=f'{args.label}: --from-file').strip()
    if not value:
        raise EscrowError(f'{source} is empty, so there is nothing to escrow as {args.label}')
    return value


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

    run: Handler = args.run
    try:
        code = run(args, _Context(args))
    except (Refused, conventions.CompartmentMissing) as exc:
        log.error('%s', exc)
        return 1
    return 0 if code is None else code


if __name__ == '__main__':
    sys.exit(main())
