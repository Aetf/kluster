"""§3's rows end to end: minted from a seed, delivered into the slot the row names.

Against fakes of the three platforms and a recorded `pulumi`, because what is
under test is the shape of the procedure — mint, prove, push, prove, retire —
and its idempotence. Both are properties of this repository rather than of any
provider.

The order of the last two is a property in its own right, and every provider
here has a case pinning it: a push that fails leaves the predecessor live,
because until the push returns the freshly minted credential exists in this
process alone. The recorded `pulumi` refuses a read-back on demand, which is
one of the ways `stack.fill` fails for real.

The OCI tenancy is the fake in `oci_tenancy`, imported rather than rebuilt:
one fake per platform, in a module of its own that every suite minting against
the platform imports. What it encodes matters here — the identity domain
serves the self-service endpoints to anyone who authenticates and the
administrative ones only to a domain administrator, which the seed is not, so
a mint for somebody else's user is served by the legacy shim.
"""

# The SDK ships no stubs; the same waiver `oci_iam.py` itself carries.
# pyright: reportMissingTypeStubs=false

from __future__ import annotations

import base64
import functools
import hashlib
import io
import ipaddress
import json
import logging
import re
import shlex
import shutil
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import override
from urllib.parse import urlencode

import b2_api
import oci_clock
import pinned_tools
import process_sessions
import pytest
from aws_account import AwsAccount
from cloudflare_api import ACCOUNT_ID, FakeApi, console_seed
from credentials_command_tree import ELSEWHERE_ENTRY, derived_commands_taking, named_commands, named_leaves
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fake_kubeseal import sealed_as_marked
from fake_pulumi import RecordedPulumi
from memory_kit import MemoryKit
from oci_clock import SimulatedClock
from oci_conventions import with_recorded_compartment, with_tenancy_ocid, with_unrecorded_compartment
from oci_tenancy import KEY_LISTINGS, ROOT_USER, TENANCY, Tenancy
from pinned_image import COMMAND_TIMEOUT, CONTAINER_TIMEOUT, pinned, pulled, require_podman
from scratch_projects import cli_directories, made

from kluster import conventions
from kluster.lib import config as lib_config
from kluster.lib import pulumi_cli, stack_environment
from kluster.lib import workstation as lib_workstation
from kluster.lib.state_backend import settings as appliance_settings
from kluster.scripts.credentials import (
    age,
    aws,
    b2,
    cli,
    cloudflare,
    connectors,
    derived,
    entries,
    escrow,
    kdbx,
    lifecycle,
    masters,
    oci_iam,
    pki,
    pulumi_config,
    sealing,
    workstation,
)

# Aliased: `slots` is the name a fixture below gives the workstation's
# `.credentials/` directory, and the map is a different thing entirely.
from kluster.scripts.credentials import slots as slot_map
from kluster.scripts.operator_stack import cli as operator_stack_cli

pytestmark = pytest.mark.images(pinned('authelia'))


@pytest.fixture
def pinned_age() -> None:
    """The pinned `age` and `age-keygen`, refused when either is missing rather than skipped."""
    pinned_tools.require(*pinned_tools.AGE)


needs_age = pytest.mark.usefixtures('pinned_age')

STACK = derived.ZONES_STACK

#: The capabilities B2 documents as acting on files: listing, reading,
#: sharing (a download authorization), writing and deleting them. A key
#: holding none of them cannot read a byte out of a bucket.
B2_FILE_CAPABILITIES = frozenset({'listFiles', 'readFiles', 'shareFiles', 'writeFiles', 'deleteFiles'})
COMPARTMENT = 'ocid1.compartment.oc1..physical'


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> FakeApi:
    fake = FakeApi()
    monkeypatch.setattr(cloudflare.requests, 'get', fake.get)
    monkeypatch.setattr(cloudflare.requests, 'request', fake.request)
    for name in conventions.ALL_ZONES:
        _ = fake.add_zone(name)
    return fake


def _with_cloudflare_account(monkeypatch: pytest.MonkeyPatch, account_id: str) -> None:
    """Make `account_id` the account `conventions` records, for one test.

    The convention is one frozen structure, so it is replaced whole rather than
    reached into -- the same way `oci_conventions` puts the tenancy into
    another state.
    """
    monkeypatch.setattr(conventions, 'CLOUDFLARE_ACCOUNT', conventions.CloudflareAccount(account_id=account_id))


@pytest.fixture(autouse=True)
def unhurried(monkeypatch: pytest.MonkeyPatch) -> SimulatedClock:
    """`oci_iam`'s propagation waits, which every OCI mint here reaches, run on `oci_clock`'s clock."""
    return oci_clock.install(monkeypatch)


def test_the_propagation_waits_run_on_the_simulated_clock() -> None:
    assert oci_clock.one_refusal_outwaited() == [oci_iam.PROPAGATION_INTERVAL]


@pytest.fixture(autouse=True)
def recorded_account(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the fake platform's account the one `conventions` records.

    The zones mint holds the account it minted in against that fact, so every
    row below runs against a `conventions` that agrees with the fake — the one
    test that wants them to disagree undoes this for itself.
    """
    _with_cloudflare_account(monkeypatch, ACCOUNT_ID)


def _cloudflare_kit(api: FakeApi, entry: str) -> kdbx.KdbxStore:
    """A kit holding the Cloudflare seed at `entry`, adopted the way a bring-up adopts it."""
    store = MemoryKit()
    _ = cloudflare.adopt_seed(token=console_seed(api), seeds=store, seed_entry=entry)
    return store


@pytest.fixture
def kit(api: FakeApi) -> kdbx.KdbxStore:
    return _cloudflare_kit(api, derived.CLOUDFLARE_SEED_ENTRY)


@pytest.fixture
def stack() -> tuple[pulumi_config.Stack, RecordedPulumi]:
    runner = RecordedPulumi(stacks=[STACK])
    return pulumi_config.Stack(name=STACK, directory=pulumi_config.project_dir(), run=runner), runner


def _live(api: FakeApi) -> list[str]:
    return [str(token['id']) for token in api.tokens.values() if token['name'] == cloudflare.ZONES.name]


def test_the_token_lands_in_the_stack_config_and_nothing_else_does(
    api: FakeApi, kit: kdbx.KdbxStore, stack: tuple[pulumi_config.Stack, RecordedPulumi]
) -> None:
    slot, runner = stack

    derived.cloudflare_zones(kit, stacks=[slot])

    # One key: the provider's credential. The account whose zones it may touch
    # is discovered on the way, but it is a fact `conventions` already holds,
    # so it is proven rather than delivered.
    (token_id,) = _live(api)
    assert list(runner.config) == [conventions.CLOUDFLARE_API_TOKEN]
    assert runner.config[conventions.CLOUDFLARE_API_TOKEN] in api.values
    assert api.values[runner.config[conventions.CLOUDFLARE_API_TOKEN]] == token_id


def test_a_seed_from_another_account_is_refused_before_anything_is_minted(
    api: FakeApi,
    kit: kdbx.KdbxStore,
    stack: tuple[pulumi_config.Stack, RecordedPulumi],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    slot, runner = stack
    _with_cloudflare_account(monkeypatch, 'some-other-account')

    with pytest.raises(masters.CredentialRejected):
        derived.cloudflare_zones(kit, stacks=[slot])

    # A kit re-seeded from another Cloudflare account, or an identifier written
    # down wrong: either way the token would be for zones the stack does not
    # declare into, and the stack would keep naming the account it does.
    assert conventions.CLOUDFLARE_API_TOKEN not in runner.config
    # Nothing reaches the slot, and nothing is left at the provider either: a
    # token minted into a foreign account by a run that then refused is a live
    # permission this register does not record and nobody knows to revoke.
    assert _live(api) == []


def test_a_stack_no_program_declares_is_refused_naming_the_census(api: FakeApi, kit: kdbx.KdbxStore) -> None:
    runner = RecordedPulumi()
    slot = pulumi_config.Stack(name='dsn', directory=pulumi_config.project_dir(), run=runner)

    with pytest.raises(pulumi_config.SlotRefused, match='dsn') as refusal:
        derived.cloudflare_zones(kit, stacks=[slot])

    # A stack of that name in the backend would otherwise be filled, with the
    # real stack's token retired by name on the way. Refused before the seed
    # is opened: no `pulumi` runs, nothing is minted.
    assert all(name in str(refusal.value) for name in conventions.STACK_NAMES)
    assert runner.invocations == []
    assert _live(api) == []


APPS = conventions.STACK_NAMES.apps


@pytest.fixture
def apps_stack() -> tuple[pulumi_config.Stack, RecordedPulumi]:
    """`apps`, which exists: the operator's `pulumi stack init` brought it up."""
    runner = RecordedPulumi(stacks=[APPS])
    return pulumi_config.Stack(name=APPS, directory=pulumi_config.project_dir(), run=runner), runner


def _retirements(api: FakeApi) -> list[str]:
    """The token ids the run deleted, in order, one entry per delete."""
    return [path.removeprefix('/user/tokens/') for method, path in api.calls if method == 'DELETE']


def test_one_mint_leaves_one_live_token_in_every_stack_and_retires_its_predecessor_once(
    api: FakeApi,
    kit: kdbx.KdbxStore,
    stack: tuple[pulumi_config.Stack, RecordedPulumi],
    apps_stack: tuple[pulumi_config.Stack, RecordedPulumi],
) -> None:
    """`dns` and `apps` hold one token, and the run retires what it supersedes after both hold it.

    Retirement matches on the token's name, so a mint per stack would leave
    the first stack holding a token the second stack's mint had deleted.
    """
    (dns_slot, dns_runner), (apps_slot, apps_runner) = stack, apps_stack
    derived.cloudflare_zones(kit, stacks=[dns_slot, apps_slot])
    (predecessor,) = _live(api)
    before = len(api.calls)

    derived.cloudflare_zones(kit, stacks=[dns_slot, apps_slot])

    held = dns_runner.config[conventions.CLOUDFLARE_API_TOKEN]
    assert apps_runner.config[conventions.CLOUDFLARE_API_TOKEN] == held
    assert _live(api) == [api.values[held]]
    assert [path for method, path in api.calls[before:] if method == 'DELETE'] == [f'/user/tokens/{predecessor}']


def test_a_write_that_fails_in_the_second_stack_retires_nothing(
    api: FakeApi,
    kit: kdbx.KdbxStore,
    stack: tuple[pulumi_config.Stack, RecordedPulumi],
    apps_stack: tuple[pulumi_config.Stack, RecordedPulumi],
) -> None:
    """The stack the run did not reach keeps a token that still works.

    The first stack took the successor; the second refused it. Retiring at
    that point would delete the token `apps` is still reading, so nothing is
    retired, and the next run that gets through both stacks reconciles.
    """
    (dns_slot, _), (apps_slot, apps_runner) = stack, apps_stack
    derived.cloudflare_zones(kit, stacks=[dns_slot, apps_slot])
    (predecessor,) = _live(api)
    apps_runner.corrupts = True

    with pytest.raises(pulumi_config.SlotRefused):
        derived.cloudflare_zones(kit, stacks=[dns_slot, apps_slot])

    assert _retirements(api) == []
    assert predecessor in _live(api)


def test_a_stack_that_does_not_exist_refuses_the_mint_before_anything_is_created(
    api: FakeApi, kit: kdbx.KdbxStore, stack: tuple[pulumi_config.Stack, RecordedPulumi]
) -> None:
    dns_slot, dns_runner = stack
    runner = RecordedPulumi()
    slot = pulumi_config.Stack(name=APPS, directory=pulumi_config.project_dir(), run=runner)

    with pytest.raises(pulumi_config.SlotRefused):
        derived.cloudflare_zones(kit, stacks=[dns_slot, slot])

    # The stack that is there is not filled either: a refusal leaves nothing
    # live at the provider and nothing half-delivered.
    assert _live(api) == []
    assert dns_runner.config == {}


def test_a_mint_with_no_stack_to_deliver_into_is_refused(api: FakeApi, kit: kdbx.KdbxStore) -> None:
    with pytest.raises(pulumi_config.SlotRefused):
        derived.cloudflare_zones(kit, stacks=[])

    assert _live(api) == []


def test_the_minted_token_never_touches_the_kit(
    kit: kdbx.KdbxStore, stack: tuple[pulumi_config.Stack, RecordedPulumi]
) -> None:
    slot, runner = stack

    derived.cloudflare_zones(kit, stacks=[slot])

    # Rule 2: the offline store is not a staging area. The kit holds the seed
    # it held before, and the minted value exists only in the slot.
    assert kit.entries() == [derived.CLOUDFLARE_SEED_ENTRY]
    assert runner.config[conventions.CLOUDFLARE_API_TOKEN] != kit.get(derived.CLOUDFLARE_SEED_ENTRY)


def test_a_re_run_rotates_the_row_and_leaves_one_live_token(
    api: FakeApi, kit: kdbx.KdbxStore, stack: tuple[pulumi_config.Stack, RecordedPulumi]
) -> None:
    slot, runner = stack
    derived.cloudflare_zones(kit, stacks=[slot])
    first = runner.config[conventions.CLOUDFLARE_API_TOKEN]

    derived.cloudflare_zones(kit, stacks=[slot])

    # Rotation is a re-run, not a second procedure: the predecessor is retired
    # once its successor is verified and the slot has taken it, and the slot
    # names the survivor.
    second = runner.config[conventions.CLOUDFLARE_API_TOKEN]
    assert second != first
    assert _live(api) == [api.values[second]]


@pytest.fixture
def live_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[pulumi_config.Stack, str]:
    """A stack in a throwaway project driven by the real CLI, and the project's name.

    The name is deliberately not this repository's: what the test pins is that
    the key lands in whatever namespace the project happens to have, which is
    the namespace `pulumi.Config()` resolves against inside the program.
    """
    if shutil.which('pulumi') is None:
        pytest.skip('the pinned pulumi CLI is not on PATH')
    project = tmp_path / 'project'
    project.mkdir()
    name = 'namespace-probe'
    _ = (project / 'Pulumi.yaml').write_text(f'name: {name}\nruntime: nodejs\ndescription: namespace probe\n')
    state = tmp_path / 'state'
    state.mkdir()
    # A home of its own, in the ambient environment: it is not part of what a
    # `credentials` run knows, and the run lays the stack's own variables over
    # whatever is already there (`pulumi_config.Stack`, for a stack that is no
    # operator stack).
    for variable, directory in cli_directories(tmp_path).items():
        monkeypatch.setenv(variable, directory)
    monkeypatch.setenv('PULUMI_SKIP_UPDATE_CHECK', 'true')
    stack = pulumi_config.Stack(
        name=STACK,
        directory=project,
        # The passphrase and the URL go in a `BackendEnvironment`, so the probe
        # exercises the resolution the real callers use: the stack picks its
        # own passphrase out of it by its own name.
        environment=pulumi_config.BackendEnvironment(passphrase=lambda: 'probe-passphrase', url=state.as_uri()),
    )
    return made(stack), name


#: The bound the real-CLI case below runs under. Each `pulumi` command it
#: starts goes through `pulumi_cli.run_pulumi`, bounded by `pulumi_cli.TIMEOUT`,
#: so the case's own bound sits above that rather than at the suite's, and a
#: stalled command is refused by the runner, naming it and that bound
#: (testing.md §8). On a four-core machine the
#: case took 0.6 s idle and 1.4 s with four times as many busy processes as
#: cores. A stop-loss; nothing asserts on elapsed time.
REAL_CLI_CASE_TIMEOUT = 2 * pulumi_cli.TIMEOUT


@pytest.mark.timeout(REAL_CLI_CASE_TIMEOUT)
def test_the_token_lands_where_the_program_reads_it(
    kit: kdbx.KdbxStore, live_project: tuple[pulumi_config.Stack, str]
) -> None:
    slot, project = live_project

    derived.cloudflare_zones(kit, stacks=[slot])

    # The consumer asks `pulumi.Config().require_secret('cloudflareApiToken')`,
    # which resolves under the project's name. A key this command spelled a
    # namespace into itself would sit next to that one and never be read, so
    # the push hands the CLI a bare key and lets it apply the namespace -- and
    # the namespace it applies is this project's, not the provider package's.
    committed = (slot.directory / f'Pulumi.{STACK}.yaml').read_text()
    assert f'{project}:{conventions.CLOUDFLARE_API_TOKEN}:' in committed
    assert 'cloudflare:' not in committed


def test_a_push_that_fails_leaves_the_token_the_stack_already_holds_live(
    api: FakeApi, kit: kdbx.KdbxStore, stack: tuple[pulumi_config.Stack, RecordedPulumi]
) -> None:
    slot, runner = stack
    derived.cloudflare_zones(kit, stacks=[slot])
    (predecessor,) = _live(api)
    runner.corrupts = True

    with pytest.raises(pulumi_config.SlotRefused):
        derived.cloudflare_zones(kit, stacks=[slot])

    # Cloudflare shows a token's value once, so between the mint and the push
    # the successor exists in this process and nowhere else. Retired first, the
    # run would end with the `dns` stack naming a token the account has deleted
    # and the working one gone with the process; retired last, the failure
    # costs a re-run. Two tokens stand, and the live one is the one the stack
    # is still holding.
    assert predecessor in _live(api)
    assert len(_live(api)) == 2

    # The strays are reconciled by the row itself: retirement matches on the
    # token name rather than on a recorded predecessor, so the next run that
    # gets as far as its push deletes everything the failed ones left.
    runner.corrupts = False
    derived.cloudflare_zones(kit, stacks=[slot])
    assert _live(api) == [api.values[runner.config[conventions.CLOUDFLARE_API_TOKEN]]]


def test_a_push_that_fails_is_healed_by_running_it_again(
    api: FakeApi, kit: kdbx.KdbxStore, stack: tuple[pulumi_config.Stack, RecordedPulumi]
) -> None:
    slot, runner = stack
    runner.corrupts = True

    with pytest.raises(pulumi_config.SlotRefused):
        derived.cloudflare_zones(kit, stacks=[slot])

    # The interrupted run left a live token nobody holds; the re-run mints its
    # successor, retires it, and fills the slot, which is why a failed stage is
    # re-run rather than repaired by hand.
    runner.corrupts = False
    derived.cloudflare_zones(kit, stacks=[slot])
    assert _live(api) == [api.values[runner.config[conventions.CLOUDFLARE_API_TOKEN]]]


# -- the gateway's own ACME token: the second token from the same seed --


def _gateway_live(api: FakeApi) -> list[str]:
    return [str(token['id']) for token in api.tokens.values() if token['name'] == cloudflare.GATEWAY_ACME.name]


def _vhost_zone(name: str) -> str:
    """The zone a vhost name is served under, as `conventions` spells the zones."""
    matches = [zone for zone in conventions.ALL_ZONES if name == zone or name.endswith(f'.{zone}')]
    assert len(matches) == 1, f'{name} is served under {len(matches)} zones this program declares'
    return matches[0]


def test_the_token_scope_is_the_zone_set_the_gateway_vhosts_need() -> None:
    # The mint's scope is stated in `derived.py` rather than imported from the
    # gateway module, which would drag the Pulumi SDKs into
    # `credentials --help`. This is what holds the two equal: a vhost moved to
    # another zone fails here rather than at a renewal on the device months
    # later, and a zone left in the set after its last vhost leaves fails too.
    vhosts = [
        conventions.gateway.VHOST_CONTROLLER,
        *(service.vhost for service in conventions.gateway.RESOLVERS),
        # The names under the retiring LAN zone, which is inside a zone of its
        # own: a row widens the scope, and an empty census leaves it at the
        # primary.
        *(vhost.host for vhost in conventions.gateway.LEGACY_VHOSTS),
    ]
    served = {_vhost_zone(name) for name in vhosts if name is not None}

    assert served == set(derived.GATEWAY_ACME_ZONES)


def test_the_gateway_token_lands_in_the_stack_config_and_sees_only_its_own_zone(
    api: FakeApi, kit: kdbx.KdbxStore, physical_stack: tuple[pulumi_config.Stack, RecordedPulumi]
) -> None:
    slot, runner = physical_stack

    token_id = derived.cloudflare_gateway_acme(kit, stack=slot)

    # The credential the device answers a DNS-01 challenge with, and nothing
    # beside it: caddy signs with the token and never names an account.
    assert _gateway_live(api) == [token_id]
    assert api.values[runner.config[derived.GATEWAY_ACME_KEY]] == token_id
    assert list(runner.config) == [derived.GATEWAY_ACME_KEY]
    delivered = cloudflare.Session.authorize(runner.config[derived.GATEWAY_ACME_KEY])
    scoped = {zone.name for zone in delivered.zones()}
    assert scoped == set(derived.GATEWAY_ACME_ZONES)
    # Narrower than the provider token's on purpose: the device holding this
    # one is the machine the cluster cannot re-seal.
    assert scoped < set(conventions.ALL_ZONES)


def test_the_gateway_row_is_refused_in_another_account_before_anything_is_minted(
    api: FakeApi,
    kit: kdbx.KdbxStore,
    physical_stack: tuple[pulumi_config.Stack, RecordedPulumi],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    slot, runner = physical_stack
    _with_cloudflare_account(monkeypatch, 'some-other-account')

    with pytest.raises(masters.CredentialRejected):
        _ = derived.cloudflare_gateway_acme(kit, stack=slot)

    # This row delivers no account identifier and its consumer names none, but
    # the check belongs to the mint rather than to a row, so it is held to the
    # recorded account exactly as the zones row is -- and leaves nothing live
    # in an account this installation does not own.
    assert runner.config == {}
    assert _gateway_live(api) == []


def test_the_two_cloudflare_rows_are_separate_credentials(
    api: FakeApi,
    kit: kdbx.KdbxStore,
    stack: tuple[pulumi_config.Stack, RecordedPulumi],
    physical_stack: tuple[pulumi_config.Stack, RecordedPulumi],
) -> None:
    zones_slot, zones_runner = stack
    gateway_slot, gateway_runner = physical_stack
    derived.cloudflare_zones(kit, stacks=[zones_slot])

    _ = derived.cloudflare_gateway_acme(kit, stack=gateway_slot)

    # Two issuers that have to survive each other's outage do not share a
    # credential, so minting one must not disturb the other: retirement matches
    # on the token name, and the two rows carry different ones.
    assert zones_runner.config[conventions.CLOUDFLARE_API_TOKEN] != gateway_runner.config[derived.GATEWAY_ACME_KEY]
    assert len(_live(api)) == 1
    assert len(_gateway_live(api)) == 1


def test_a_re_run_rotates_the_gateway_token_and_leaves_one_live(
    api: FakeApi, kit: kdbx.KdbxStore, physical_stack: tuple[pulumi_config.Stack, RecordedPulumi]
) -> None:
    slot, runner = physical_stack
    first = derived.cloudflare_gateway_acme(kit, stack=slot)

    second = derived.cloudflare_gateway_acme(kit, stack=slot)

    # Rotation is a re-run: the predecessor is retired once its successor is
    # verified and the slot has taken it, and the slot names the survivor.
    assert second != first
    assert _gateway_live(api) == [second]
    assert api.values[runner.config[derived.GATEWAY_ACME_KEY]] == second


def test_the_minted_gateway_token_never_touches_the_kit(
    kit: kdbx.KdbxStore, physical_stack: tuple[pulumi_config.Stack, RecordedPulumi]
) -> None:
    slot, runner = physical_stack

    _ = derived.cloudflare_gateway_acme(kit, stack=slot)

    # Rule 2 again: the kit holds the seed it held before, and the minted value
    # exists only in the slot.
    assert kit.entries() == [derived.CLOUDFLARE_SEED_ENTRY]
    assert runner.config[derived.GATEWAY_ACME_KEY] != kit.get(derived.CLOUDFLARE_SEED_ENTRY)


def test_a_gateway_push_that_fails_is_healed_by_running_it_again(
    api: FakeApi, kit: kdbx.KdbxStore, physical_stack: tuple[pulumi_config.Stack, RecordedPulumi]
) -> None:
    slot, runner = physical_stack
    runner.corrupts = True

    with pytest.raises(pulumi_config.SlotRefused):
        _ = derived.cloudflare_gateway_acme(kit, stack=slot)

    # The interrupted run left a live token nobody holds; the re-run mints its
    # successor, retires it, and fills the slot, which is why a failed stage is
    # re-run rather than repaired by hand.
    runner.corrupts = False
    _ = derived.cloudflare_gateway_acme(kit, stack=slot)
    assert _gateway_live(api) == [api.values[runner.config[derived.GATEWAY_ACME_KEY]]]


# -- the gateway's dynamic DNS token --


def test_the_dyndns_token_edits_the_zone_of_the_ddns_hosts_and_no_other(
    api: FakeApi, kit: kdbx.KdbxStore, physical_stack: tuple[pulumi_config.Stack, RecordedPulumi]
) -> None:
    slot, runner = physical_stack

    token_id = derived.cloudflare_gateway_dyndns(kit, stack=slot)

    # Read off the request: what the platform was asked for is the whole of
    # what a holder of this token can do.
    (policy,) = api.posted[-1]['policies']
    host_zones = {_vhost_zone(host.public_name) for host in conventions.hosts.ddns_entries()}
    assert len(host_zones) == 1
    zone = api.zones[next(iter(host_zones))]
    assert policy['resources'] == {f'com.cloudflare.api.account.zone.{zone["id"]}': '*'}
    assert {api.groups[group['id']]['name'] for group in policy['permission_groups']} == {'DNS Write', 'Zone Read'}
    # It lands under the key the slot map promises, with its device-side token
    # file beside it, and nothing else lands in Pulumi config.
    config_targets = [
        target
        for target in slot_map.ROWS[derived.GATEWAY_DYNDNS_ROW].targets
        if isinstance(target, slot_map.PulumiConfig)
    ]
    (promised,) = config_targets
    assert {key: api.values[value] for key, value in runner.config.items()} == {promised.key: token_id}


def test_the_gateway_acme_token_outlives_the_dyndns_mint(
    api: FakeApi, kit: kdbx.KdbxStore, physical_stack: tuple[pulumi_config.Stack, RecordedPulumi]
) -> None:
    slot, runner = physical_stack
    acme = derived.cloudflare_gateway_acme(kit, stack=slot)

    dyndns = derived.cloudflare_gateway_dyndns(kit, stack=slot)

    # Two tokens in one stack: retirement matches on the token's name and the
    # push writes one key, so a name or a key the two rows shared would cost
    # the gateway its certificates the day the other token is minted.
    assert api.values[runner.config[derived.GATEWAY_ACME_KEY]] == acme
    assert api.values[runner.config[derived.GATEWAY_DYNDNS_KEY]] == dyndns
    assert {acme, dyndns} <= api.tokens.keys()


# -- the OCI rows: a user, a group, a policy and the key that signs as them --


#: What a run against `physical` needs on top of the defaults: that stack is
#: encrypted under a passphrase of its own, and is refused where none is given
#: (`pulumi_config.PHYSICAL`).
PHYSICAL_EQUIPPED = pulumi_config.BackendEnvironment(physical=lambda: 'the-physical-passphrase')


@pytest.fixture
def physical_stack() -> tuple[pulumi_config.Stack, RecordedPulumi]:
    runner = RecordedPulumi(stacks=[derived.PHYSICAL_STACK])
    return (
        pulumi_config.Stack(
            name=derived.PHYSICAL_STACK,
            directory=pulumi_config.project_dir(),
            environment=PHYSICAL_EQUIPPED,
            run=runner,
        ),
        runner,
    )


@pytest.fixture
def tenancy(monkeypatch: pytest.MonkeyPatch) -> Tenancy:
    """The fake account, and `conventions` recording it as this program's own.

    The mint holds the account it authenticated against against the one
    `conventions` names, so a suite that drives a fake account has to be that
    account for the ordinary path to be the one under test.
    """
    with_tenancy_ocid(monkeypatch, TENANCY)
    return Tenancy()


def _oci_kit(tenancy: Tenancy, entry: str) -> kdbx.KdbxStore:
    """A kit holding the OCI seed at `entry`, created the way a bring-up creates it."""
    store = MemoryKit()
    private_pem = oci_iam.generate_key().private_pem
    root = masters.Credential(
        root=masters.ROOTS['oci'],
        values={'tenancy': TENANCY, 'user': ROOT_USER, 'private-key': private_pem},
    )
    _ = oci_iam.create_seed(root=root, seeds=store, seed_entry=entry, connect=tenancy)
    return store


@pytest.fixture
def oci_kit(tenancy: Tenancy) -> kdbx.KdbxStore:
    return _oci_kit(tenancy, derived.OCI_SEED_ENTRY)


def _named(tenancy: Tenancy, name: str) -> str:
    """The OCID of the user of that name, which the mint is expected to create."""
    return next(user.id for user in tenancy.identity.users.values() if user.name == name)


def _compartment_grants(tenancy: Tenancy, name: str) -> list[list[str]]:
    """The statements of each policy of that name that grant inside a compartment.

    The `physical` key also holds families in the tenancy itself, for the
    resources its stack declares in the root compartment; which families, and
    that they cover those resources, is `test_physical_reach`'s. What these
    cases hold is which compartment the mint confined the rest to.
    """
    return [
        [statement for statement in policy.statements if ' in compartment ' in statement]
        for policy in tenancy.identity.policies.values()
        if policy.name == name
    ]


def test_the_physical_stack_gets_the_signing_configuration_a_provider_needs(
    oci_kit: kdbx.KdbxStore, tenancy: Tenancy, physical_stack: tuple[pulumi_config.Stack, RecordedPulumi]
) -> None:
    slot, runner = physical_stack

    user = derived.oci_physical(oci_kit, stack=slot, compartment_id=COMPARTMENT, connect=tenancy)

    # A provider cannot sign with two of the three: the fingerprint is
    # computed from the key that was pushed.
    assert runner.config[derived.OCI_USER_KEY] == user
    private = runner.config[derived.OCI_PRIVATE_KEY_KEY]
    assert runner.config[derived.OCI_FINGERPRINT_KEY] == oci_iam.fingerprint(private)
    assert oci_iam.fingerprint(private) in tenancy.identity.keys[user]
    # And nothing else. Which account the key acts in and where inside it are
    # conventions rather than config keys -- the tenancy OCID and the region
    # are permanent per account and the compartment is a boundary this program
    # decides -- so the delivery restates none of them.
    assert 'ociTenancyOcid' not in runner.config
    assert 'compartmentId' not in runner.config
    assert not [key for key in runner.config if 'egion' in key]
    # Nor does any of it land in a provider's own namespace: the stack program
    # builds that provider from these keys (rfc-002 §8.1).
    assert not [key for key in runner.config if ':' in key]


def test_every_part_of_the_signing_configuration_is_a_secret(
    oci_kit: kdbx.KdbxStore, tenancy: Tenancy, physical_stack: tuple[pulumi_config.Stack, RecordedPulumi]
) -> None:
    slot, runner = physical_stack

    _ = derived.oci_physical(oci_kit, stack=slot, compartment_id=COMPARTMENT, connect=tenancy)

    # Which channel each key takes is the assertion, not merely that the value
    # arrived. All three go in encrypted: the key obviously, the fingerprint
    # because it identifies the key, and the user OCID because it is the class
    # of fact the kit itself keeps protected. Nothing about this credential is
    # plain, which is why the plain half is empty rather than merely small.
    assert runner.config
    assert runner.secrets == set(runner.config)


def test_the_compartment_comes_from_conventions_when_no_flag_names_one(
    oci_kit: kdbx.KdbxStore,
    tenancy: Tenancy,
    physical_stack: tuple[pulumi_config.Stack, RecordedPulumi],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    slot, _ = physical_stack
    # The pre-record state: `conventions` names the compartment but holds no
    # OCID yet, which is every consumer's shape before its first mint.
    intended = with_unrecorded_compartment(monkeypatch, conventions.PHYSICAL)

    _ = derived.oci_physical(oci_kit, stack=slot, connect=tenancy)

    # The ordinary bring-up names no compartment: `conventions` does, and the
    # mint creates the one this consumer has no compartment for yet.
    created = next(iter(tenancy.identity.compartments.values()))
    name = oci_iam.Identity.name_for(conventions.PHYSICAL)
    assert created.name == intended.name
    assert _compartment_grants(tenancy, name) == [
        [f'Allow group {name} to manage all-resources in compartment id {created.id}']
    ]


#: An account this program does not declare into, in the form a stale record
#: presents it: everything the seed mints signs for one tenancy while
#: `conventions` names another.
ELSEWHERE = 'ocid1.tenancy.oc1..elsewhere'


#: The OCID the `physical` compartment is recorded against here: the test's
#: own, so no case depends on what the live entry records.
RECORDED_COMPARTMENT = 'ocid1.compartment.oc1..physical-recorded'


@pytest.fixture
def recorded_compartment(tenancy: Tenancy, monkeypatch: pytest.MonkeyPatch) -> conventions.Compartment:
    """The `physical` compartment recorded in `conventions`, and present in the fake.

    The state the installation is in once a consumer has been minted for: the
    OCID is committed, so a mint that names no compartment of its own adopts
    that one. A case about what happens after the compartment is settled does
    not have to say any of this.
    """
    recorded = with_recorded_compartment(monkeypatch, conventions.PHYSICAL, RECORDED_COMPARTMENT)
    tenancy.identity.hold(recorded)
    return recorded


@pytest.mark.usefixtures('recorded_compartment')
def test_the_mint_delivers_a_key_that_signs_for_the_account_conventions_records(
    oci_kit: kdbx.KdbxStore, tenancy: Tenancy, physical_stack: tuple[pulumi_config.Stack, RecordedPulumi]
) -> None:
    slot, runner = physical_stack

    user = derived.oci_physical(oci_kit, stack=slot, connect=tenancy)

    # The tenancy is proved rather than copied: it reaches no config key, and
    # the credential is delivered because the proof held.
    assert runner.config[derived.OCI_USER_KEY] == user


@pytest.mark.usefixtures('recorded_compartment')
def test_a_key_that_signs_for_another_account_is_refused_before_anything_is_created(
    oci_kit: kdbx.KdbxStore,
    tenancy: Tenancy,
    physical_stack: tuple[pulumi_config.Stack, RecordedPulumi],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    slot, runner = physical_stack
    with_tenancy_ocid(monkeypatch, ELSEWHERE)

    # Both accounts are named, because which of the two is stale is the
    # operator's question and neither one alone answers it.
    users, compartments = dict(tenancy.identity.users), dict(tenancy.identity.compartments)

    with pytest.raises(masters.CredentialRejected, match=f'{TENANCY}.*{ELSEWHERE}'):
        _ = derived.oci_physical(oci_kit, stack=slot, connect=tenancy)

    assert runner.config == {}
    # Nothing reaches the slot, and nothing is left in the tenancy either: a
    # user, a group, a policy and a live signing key made in a foreign account
    # by a run that then refused are permissions nobody knows to revoke.
    assert tenancy.identity.users == users
    assert tenancy.identity.compartments == compartments


def test_a_drill_tenancy_is_not_held_against_the_account_conventions_records(
    oci_kit: kdbx.KdbxStore,
    tenancy: Tenancy,
    physical_stack: tuple[pulumi_config.Stack, RecordedPulumi],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    slot, runner = physical_stack
    with_tenancy_ocid(monkeypatch, ELSEWHERE)

    # A run that names its own compartment is pointed at a tenancy none of
    # these names describe, which is the escape `ensure_compartment` already
    # takes as given.
    user = derived.oci_physical(oci_kit, stack=slot, compartment_id=COMPARTMENT, connect=tenancy)

    assert runner.config[derived.OCI_USER_KEY] == user


def test_the_config_keys_the_mint_writes_are_the_ones_the_map_promises(
    oci_kit: kdbx.KdbxStore, tenancy: Tenancy, physical_stack: tuple[pulumi_config.Stack, RecordedPulumi]
) -> None:
    slot, runner = physical_stack

    _ = derived.oci_physical(oci_kit, stack=slot, compartment_id=COMPARTMENT, connect=tenancy)

    # §3's machine-readable half says where this row lands (`slots.py`), and a
    # push that fills a key the map does not name -- or leaves one it does --
    # is a register that has stopped describing the system.
    promised = {
        target.key
        for target in slot_map.ROWS[derived.OCI_PHYSICAL_ROW].targets
        if isinstance(target, slot_map.PulumiConfig)
    }
    assert set(runner.config) == promised


def test_the_recorded_compartment_is_adopted_not_recreated(
    oci_kit: kdbx.KdbxStore,
    tenancy: Tenancy,
    physical_stack: tuple[pulumi_config.Stack, RecordedPulumi],
    recorded_compartment: conventions.Compartment,
) -> None:
    slot, _ = physical_stack

    _ = derived.oci_physical(oci_kit, stack=slot, connect=tenancy)

    # The post-record state: the OCID is written, so the mint must find that
    # compartment and act in it, creating nothing.
    name = oci_iam.Identity.name_for(conventions.PHYSICAL)
    assert list(tenancy.identity.compartments) == [recorded_compartment.ocid]
    assert _compartment_grants(tenancy, name) == [
        [f'Allow group {name} to manage all-resources in compartment id {recorded_compartment.ocid}']
    ]


def test_the_per_stack_identity_administers_the_compartment_it_names(
    oci_kit: kdbx.KdbxStore, tenancy: Tenancy, physical_stack: tuple[pulumi_config.Stack, RecordedPulumi]
) -> None:
    slot, _ = physical_stack

    user = derived.oci_physical(oci_kit, stack=slot, compartment_id=COMPARTMENT, connect=tenancy)

    # One name for the user, its group and its policy, and inside a
    # compartment the policy is that compartment rather than a verb list.
    name = oci_iam.Identity.name_for(conventions.PHYSICAL)
    group = next(candidate for candidate in tenancy.identity.groups.values() if candidate.name == name)
    assert (user, group.id) in tenancy.identity.memberships
    assert _compartment_grants(tenancy, name) == [
        [f'Allow group {name} to manage all-resources in compartment id {COMPARTMENT}']
    ]
    # The seed's own objects are untouched beside them: a per-stack mint adds
    # a principal, it does not widen the one that made it.
    assert sorted(user.name for user in tenancy.identity.users.values()) == [name, oci_iam.SEED_NAME]


def test_the_seed_mints_for_a_user_that_is_not_its_own(
    oci_kit: kdbx.KdbxStore, tenancy: Tenancy, physical_stack: tuple[pulumi_config.Stack, RecordedPulumi]
) -> None:
    slot, _ = physical_stack

    user = derived.oci_physical(oci_kit, stack=slot, compartment_id=COMPARTMENT, connect=tenancy)

    # The domain's administrative half needs domain-admin rights the seed does
    # not hold, so creating somebody else's user falls through to the legacy
    # shim — the bidirectional fallback §2 describes, on the path that needs it
    # most. The sweep afterwards runs as the minted key, whose self-service
    # endpoints authorize on authentication alone.
    assert 'CreateUser' in tenancy.identity.shim_calls
    assert 'list_my_api_keys' in tenancy.policy.served
    # …and the key that verified and swept is the minted one, signing as the
    # user it was minted for rather than as the seed.
    assert tenancy.made(KEY_LISTINGS)[-1].user == user


def test_the_minted_oci_key_never_touches_the_kit(
    oci_kit: kdbx.KdbxStore, tenancy: Tenancy, physical_stack: tuple[pulumi_config.Stack, RecordedPulumi]
) -> None:
    slot, runner = physical_stack

    _ = derived.oci_physical(oci_kit, stack=slot, compartment_id=COMPARTMENT, connect=tenancy)

    # Rule 2 again: the kit holds the seed it held before, and the key the
    # stack runs on exists in the slot and nowhere else.
    assert oci_kit.entries() == [derived.OCI_SEED_ENTRY]
    seed_pem = oci_kit.attachment(derived.OCI_SEED_ENTRY, entries.OCI_KEY_ATTACHMENT).decode()
    assert runner.config[derived.OCI_PRIVATE_KEY_KEY] != seed_pem


def test_a_re_run_rotates_the_key_and_reuses_the_identity(
    oci_kit: kdbx.KdbxStore, tenancy: Tenancy, physical_stack: tuple[pulumi_config.Stack, RecordedPulumi]
) -> None:
    slot, runner = physical_stack
    user = derived.oci_physical(oci_kit, stack=slot, compartment_id=COMPARTMENT, connect=tenancy)
    first = runner.config[derived.OCI_PRIVATE_KEY_KEY]

    again = derived.oci_physical(oci_kit, stack=slot, compartment_id=COMPARTMENT, connect=tenancy)

    # Rotating the row is re-running the command: the same principal, a new
    # key, and the predecessor retired once the successor is verified and the
    # slot has taken it — so a run that gets that far leaves the user holding
    # one key rather than accumulating toward `oci_iam.KEY_QUOTA`.
    assert again == user
    second = runner.config[derived.OCI_PRIVATE_KEY_KEY]
    assert second != first
    assert tenancy.identity.keys[user] == [oci_iam.fingerprint(second)]
    assert len(tenancy.identity.users) == len(tenancy.identity.groups) == len(tenancy.identity.policies) == 2


def test_an_oci_push_that_fails_leaves_the_key_the_stack_already_holds_live(
    oci_kit: kdbx.KdbxStore, tenancy: Tenancy, physical_stack: tuple[pulumi_config.Stack, RecordedPulumi]
) -> None:
    slot, runner = physical_stack
    user = derived.oci_physical(oci_kit, stack=slot, compartment_id=COMPARTMENT, connect=tenancy)
    delivered = oci_iam.fingerprint(runner.config[derived.OCI_PRIVATE_KEY_KEY])
    runner.corrupts = True

    with pytest.raises(pulumi_config.SlotRefused):
        _ = derived.oci_physical(oci_kit, stack=slot, compartment_id=COMPARTMENT, connect=tenancy)

    # The private half of an OCI key is generated here and never returned by
    # the service, so between the mint and the push it exists in this process
    # alone. Swept first, this run would end with the `physical` stack holding
    # a key the tenancy has deleted; swept last, the stack's key is untouched
    # and the stray is what the next run clears.
    assert delivered in tenancy.identity.keys[user]
    assert len(tenancy.identity.keys[user]) == 2

    runner.corrupts = False
    _ = derived.oci_physical(oci_kit, stack=slot, compartment_id=COMPARTMENT, connect=tenancy)

    assert tenancy.identity.keys[user] == [oci_iam.fingerprint(runner.config[derived.OCI_PRIVATE_KEY_KEY])]


def test_pushes_that_keep_failing_are_refused_by_name_rather_than_filling_the_quota(
    oci_kit: kdbx.KdbxStore, tenancy: Tenancy, physical_stack: tuple[pulumi_config.Stack, RecordedPulumi]
) -> None:
    slot, runner = physical_stack
    user = derived.oci_physical(oci_kit, stack=slot, compartment_id=COMPARTMENT, connect=tenancy)
    runner.corrupts = True
    for _ in range(oci_iam.KEY_QUOTA - 1):
        with pytest.raises(pulumi_config.SlotRefused):
            _ = derived.oci_physical(oci_kit, stack=slot, compartment_id=COMPARTMENT, connect=tenancy)

    with pytest.raises(masters.CredentialRejected):
        _ = derived.oci_physical(oci_kit, stack=slot, compartment_id=COMPARTMENT, connect=tenancy)

    # What a deferred retirement costs on the unhappy path is credentials of
    # this name accumulating at the provider, and OCI is where that has an end:
    # a user holds three API keys, so the run that would exceed it stops and
    # lists them instead. The stranded keys are named where an operator can act
    # on them rather than minted past in silence, and the one the stack holds
    # is still among them.
    assert len(tenancy.identity.keys[user]) == oci_iam.KEY_QUOTA
    assert oci_iam.fingerprint(runner.config[derived.OCI_PRIVATE_KEY_KEY]) in tenancy.identity.keys[user]


# -- the appliance's key, into the `state-backend` stack ----------------------


def test_the_appliance_key_lands_in_the_state_backend_stack(
    oci_kit: kdbx.KdbxStore, tenancy: Tenancy, state_backend_stack: tuple[pulumi_config.Stack, RecordedPulumi]
) -> None:
    slot, runner = state_backend_stack

    user = derived.oci_state_backend(oci_kit, stack=slot, compartment_id=COMPARTMENT, connect=tenancy)

    # The three values the stack program builds its OCI provider from, each a
    # secret, the fingerprint the key's own; where the appliance may act is a
    # convention the program reads, so nothing of the account is written.
    assert user == _named(tenancy, oci_iam.Identity.name_for(conventions.STATE_BACKEND))
    assert runner.config[derived.OCI_USER_KEY] == user
    key = runner.config[derived.OCI_PRIVATE_KEY_KEY]
    assert runner.config[derived.OCI_FINGERPRINT_KEY] == oci_iam.fingerprint(key)
    assert tenancy.identity.keys[user] == [oci_iam.fingerprint(key)]
    secret = {args[2] for args in runner.invocations if args[:2] == ['config', 'set'] and '--secret' in args}
    assert secret == set(runner.config)


def test_the_appliance_row_is_refused_in_another_account_before_anything_is_created(
    oci_kit: kdbx.KdbxStore,
    tenancy: Tenancy,
    state_backend_stack: tuple[pulumi_config.Stack, RecordedPulumi],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    slot, runner = state_backend_stack
    with_tenancy_ocid(monkeypatch, ELSEWHERE)
    # The state before the appliance's first mint, where a run that reached
    # the compartment step would create one, so the empty tenancy below tells
    # a refusal from a late one.
    _ = with_unrecorded_compartment(monkeypatch, conventions.STATE_BACKEND)
    users, policies = dict(tenancy.identity.users), dict(tenancy.identity.policies)

    # No compartment is named, so this is the ordinary path rather than the
    # drill: the check fires before the compartment is even looked up.
    with pytest.raises(masters.CredentialRejected, match=f'{TENANCY}.*{ELSEWHERE}'):
        _ = derived.oci_state_backend(oci_kit, stack=slot, connect=tenancy)

    # The row whose key builds the appliance the whole installation's state
    # lives on.
    assert runner.config == {}
    assert tenancy.identity.users == users
    assert tenancy.identity.policies == policies
    assert tenancy.identity.compartments == {}


def test_the_appliance_row_is_its_own_principal(
    oci_kit: kdbx.KdbxStore, tenancy: Tenancy, state_backend_stack: tuple[pulumi_config.Stack, RecordedPulumi]
) -> None:
    slot, _ = state_backend_stack
    _ = derived.oci_state_backend(oci_kit, stack=slot, compartment_id=COMPARTMENT, connect=tenancy)

    # Two §3 OCI rows, two principals: the appliance's stack and the physical
    # stack are separate consumers, so a compromise of either is confined to
    # its own compartment.
    name = oci_iam.Identity.name_for(conventions.STATE_BACKEND)
    assert sorted(user.name for user in tenancy.identity.users.values()) == [oci_iam.SEED_NAME, name]
    assert [policy.statements for policy in tenancy.identity.policies.values() if policy.name == name] == [
        [f'Allow group {name} to manage all-resources in compartment id {COMPARTMENT}']
    ]


# -- the B2 management key --------------------------------------------------


@pytest.fixture
def b2_api_fake(monkeypatch: pytest.MonkeyPatch) -> b2_api.FakeApi:
    fake = b2_api.FakeApi()
    monkeypatch.setattr(b2.requests, 'get', fake.get)
    monkeypatch.setattr(b2.requests, 'post', fake.post)
    # Every B2 mint proves the account before it writes, so the fake platform
    # has to be the account `conventions` records for the ordinary path to be
    # the one under test.
    monkeypatch.setattr(
        conventions,
        'B2_ACCOUNT',
        conventions.B2Account(region=conventions.B2_ACCOUNT.region, account_id=b2_api.ACCOUNT_ID),
    )
    return fake


def _b2_kit(api: b2_api.FakeApi, entry: str) -> kdbx.KdbxStore:
    """A kit holding the B2 seed at `entry`, created from the account's master key the way a bring-up creates it."""
    store = MemoryKit()
    root = masters.Credential(
        root=masters.ROOTS['b2'],
        values={'account-id': api.master.key_id, 'key': api.master.secret},
    )
    _ = b2.create_seed(root=root, seeds=store, seed_entry=entry)
    return store


@pytest.fixture
def b2_kit(b2_api_fake: b2_api.FakeApi) -> kdbx.KdbxStore:
    return _b2_kit(b2_api_fake, derived.B2_SEED_ENTRY)


def test_the_management_key_lands_in_the_stack_config_with_its_id(
    b2_api_fake: b2_api.FakeApi, b2_kit: kdbx.KdbxStore, physical_stack: tuple[pulumi_config.Stack, RecordedPulumi]
) -> None:
    slot, runner = physical_stack

    key_id = derived.b2_management(b2_kit, stack=slot)

    # Both halves, because a B2 credential is a pair: the id names the key and
    # the key is the secret, and neither authenticates on its own.
    assert runner.config[derived.B2_KEY_ID_KEY] == key_id
    assert b2_api_fake.keys[key_id].secret == runner.config[derived.B2_KEY_KEY]
    # Bucket, key and lifecycle administration, and no file capability at all:
    # what manages the backup buckets cannot read a byte out of them.
    assert b2_api_fake.keys[key_id].capabilities
    assert not set(b2_api_fake.keys[key_id].capabilities) & B2_FILE_CAPABILITIES


def test_the_management_key_never_touches_the_kit(
    b2_kit: kdbx.KdbxStore, physical_stack: tuple[pulumi_config.Stack, RecordedPulumi]
) -> None:
    slot, _ = physical_stack

    _ = derived.b2_management(b2_kit, stack=slot)

    assert b2_kit.entries() == [derived.B2_SEED_ENTRY]


def test_a_management_push_that_fails_leaves_the_key_the_stack_already_holds_live(
    b2_api_fake: b2_api.FakeApi, b2_kit: kdbx.KdbxStore, physical_stack: tuple[pulumi_config.Stack, RecordedPulumi]
) -> None:
    slot, runner = physical_stack
    delivered = derived.b2_management(b2_kit, stack=slot)
    runner.corrupts = True

    with pytest.raises(pulumi_config.SlotRefused):
        _ = derived.b2_management(b2_kit, stack=slot)

    # B2 discloses a key's secret once, at creation, so between the mint and
    # the push the successor exists in this process alone. Retired first, this
    # run would end with the `physical` stack naming a key the account has
    # deleted; retired last, the pair the stack holds still authenticates.
    assert delivered in b2_api_fake.named(b2.MANAGEMENT.name)
    assert len(b2_api_fake.named(b2.MANAGEMENT.name)) == 2

    runner.corrupts = False
    healed = derived.b2_management(b2_kit, stack=slot)

    # Retirement matches on the key's name rather than on a recorded
    # predecessor, so one successful run clears every stray a failed one left.
    assert b2_api_fake.named(b2.MANAGEMENT.name) == [healed]


def test_a_re_run_rotates_the_management_key(
    b2_api_fake: b2_api.FakeApi, b2_kit: kdbx.KdbxStore, physical_stack: tuple[pulumi_config.Stack, RecordedPulumi]
) -> None:
    slot, runner = physical_stack
    first = derived.b2_management(b2_kit, stack=slot)

    second = derived.b2_management(b2_kit, stack=slot)

    # One live key of that name afterwards, and the slot names it: the seed
    # signs the retirement and survives it, so the predecessor really goes.
    assert second != first
    assert b2_api_fake.named(b2.MANAGEMENT.name) == [second]
    assert runner.config[derived.B2_KEY_ID_KEY] == second


# -- the `state-backend` stack's configuration -------------------------------


#: An environment holding the operator passphrase, which the `state-backend`
#: stack's configuration is under.
OPERATOR_EQUIPPED = pulumi_config.BackendEnvironment(operator=lambda: 'an-operator-passphrase')


def _state_backend_stack(
    checkout: Path, *, initialized: bool = True, environment: pulumi_config.BackendEnvironment = OPERATOR_EQUIPPED
) -> tuple[pulumi_config.Stack, RecordedPulumi]:
    """The `state-backend` stack over `checkout`, with its first checkpoint laid out unless `initialized` is false."""
    if initialized:
        path = checkout / stack_environment.CHECKPOINTS / '.pulumi' / 'stacks' / 'kluster-py'
        path.mkdir(parents=True)
        _ = (path / f'{derived.STATE_BACKEND_STACK}.json').write_text('{}')
    runner = RecordedPulumi(stacks=[derived.STATE_BACKEND_STACK])
    return pulumi_config.Stack(
        name=derived.STATE_BACKEND_STACK, directory=checkout, environment=environment, run=runner
    ), runner


@pytest.fixture
def state_backend_stack(tmp_path: Path) -> tuple[pulumi_config.Stack, RecordedPulumi]:
    return _state_backend_stack(tmp_path)


def test_the_appliance_management_key_lands_in_its_stack_under_a_role_of_its_own(
    b2_api_fake: b2_api.FakeApi,
    b2_kit: kdbx.KdbxStore,
    physical_stack: tuple[pulumi_config.Stack, RecordedPulumi],
    state_backend_stack: tuple[pulumi_config.Stack, RecordedPulumi],
) -> None:
    physical, _ = physical_stack
    slot, runner = state_backend_stack
    physicals = derived.b2_management(b2_kit, stack=physical)

    key_id = derived.b2_state_backend_management(b2_kit, stack=slot)

    assert runner.config[derived.B2_KEY_ID_KEY] == key_id
    assert b2_api_fake.keys[key_id].secret == runner.config[derived.B2_KEY_KEY]
    assert b2_api_fake.keys[key_id].capabilities
    assert not set(b2_api_fake.keys[key_id].capabilities) & B2_FILE_CAPABILITIES
    # A name of its own, so this mint's retirement leaves the key the
    # `physical` stack holds live, and that stack's re-run leaves this one.
    assert b2_api_fake.named(b2.STATE_BACKEND_MANAGEMENT.name) == [key_id]
    assert b2_api_fake.named(b2.MANAGEMENT.name) == [physicals]
    _ = derived.b2_management(b2_kit, stack=physical)
    assert b2_api_fake.named(b2.STATE_BACKEND_MANAGEMENT.name) == [key_id]


def test_a_re_run_rotates_the_appliance_management_key(
    b2_api_fake: b2_api.FakeApi, b2_kit: kdbx.KdbxStore, state_backend_stack: tuple[pulumi_config.Stack, RecordedPulumi]
) -> None:
    slot, runner = state_backend_stack
    first = derived.b2_state_backend_management(b2_kit, stack=slot)

    second = derived.b2_state_backend_management(b2_kit, stack=slot)

    assert second != first
    assert b2_api_fake.named(b2.STATE_BACKEND_MANAGEMENT.name) == [second]
    assert runner.config[derived.B2_KEY_ID_KEY] == second


@needs_age
def test_the_state_backend_rows_refuse_a_stack_with_no_checkpoint_before_anything_is_minted(
    b2_api_fake: b2_api.FakeApi,
    b2_kit: kdbx.KdbxStore,
    oci_kit: kdbx.KdbxStore,
    tenancy: Tenancy,
    vault_in_hand: escrow.Vault,
    tmp_path: Path,
) -> None:
    # The stack's first `stack init` is the driver's, which checks the working
    # copy and lands the checkpoint it writes; a delivery that created it
    # would skip both.
    slot, runner = _state_backend_stack(tmp_path, initialized=False)
    _ = escrow.generate(vault_in_hand, escrow.CA)
    public_file = tmp_path / 'host-key.txt'
    users = dict(tenancy.identity.users)

    for deliver in (
        lambda: derived.oci_state_backend(oci_kit, stack=slot, compartment_id=COMPARTMENT, connect=tenancy),
        lambda: derived.b2_state_backend_management(b2_kit, stack=slot),
        lambda: derived.state_backend_server(vault_in_hand, stack=slot),
        lambda: derived.state_backend_host_key(stack=slot, public_file=public_file),
    ):
        with pytest.raises(pulumi_config.SlotRefused) as refused:
            deliver()
        # The remedy is a command the operator can run as written once the
        # issue is filled in: one `operator-stack` invocation, creating this
        # stack under that issue.
        (remedy,) = re.findall(r'`operator-stack ([^`]*)`', str(refused.value))
        parsed = operator_stack_cli.build_parser().parse_args(shlex.split(remedy.replace('--issue N', '--issue 7')))
        assert (parsed.stack, parsed.command, parsed.issue, parsed.args[:2]) == (
            slot.name,
            'pulumi',
            7,
            ['stack', 'init'],
        )

    assert b2_api_fake.named(b2.STATE_BACKEND_MANAGEMENT.name) == []
    assert tenancy.identity.users == users
    assert runner.invocations == []
    assert not public_file.exists()


# -- a stack's passphrase, found before the mint ------------------------------
#
# The environment a `credentials` run builds finds each passphrase only when a
# stack first asks for it (`lifecycle.environment`), so a row that minted
# first would meet a passphrase this machine cannot give with its new
# credential already live. Each row that calls `_stack_in_reach` is run
# here on an environment that refuses that stack's passphrase: the fake
# platform holds nothing new afterwards, `pulumi` was never run, and the
# refusal is the one the stack's environment gives on its own, undressed.
# `cloudflare_dns01` finds its declaring stack's passphrase through
# `Sealer.stack`'s existence check, which `test_sealing.py` holds ahead of the
# mint.


def _with_no_recovery_key(kit: kdbx.KdbxStore, tmp_path: Path) -> pulumi_config.BackendEnvironment:
    """The environment a `credentials` run builds over `kit`, which holds its seeds and no recovery key."""
    assert not escrow.holds_recovery(kit)
    return lifecycle.environment(kit, tmp_path / 'no-bundle', escrow.Registry.open(tmp_path / 'escrow'))


def _refused_as_its_stack_is(refused: BaseException, stack: pulumi_config.Stack) -> None:
    """`refused` is the refusal `stack`'s environment gives when that stack is asked for, as itself."""
    with pytest.raises(type(refused)) as own:
        _ = stack.env
    assert str(refused) == str(own.value)


def _refused_as_a_stack_under_the_stack_passphrase_is(
    refused: BaseException, environment: pulumi_config.BackendEnvironment
) -> None:
    """A kit with no recovery key refuses the row the way it refuses a stack under the stack passphrase."""
    assert isinstance(refused, escrow.EscrowError)
    with pytest.raises(escrow.EscrowError) as theirs:
        _ = environment.variables(pulumi_config.ON_STACK_PASSPHRASE[0])
    assert str(refused) == str(theirs.value)


def test_the_zones_row_on_a_kit_with_no_recovery_key_mints_nothing(
    api: FakeApi, kit: kdbx.KdbxStore, tmp_path: Path
) -> None:
    """Delivered into its own stack alone, which no existence check asks for before the mint."""
    environment = _with_no_recovery_key(kit, tmp_path)
    runner = RecordedPulumi()
    slot = pulumi_config.Stack(name=STACK, directory=pulumi_config.project_dir(), environment=environment, run=runner)

    with pytest.raises(escrow.EscrowError) as refused:
        derived.cloudflare_zones(kit, stacks=[slot])

    assert _live(api) == []
    assert runner.invocations == []
    _refused_as_a_stack_under_the_stack_passphrase_is(refused.value, environment)
    _refused_as_its_stack_is(refused.value, slot)


def _physical_on(environment: pulumi_config.BackendEnvironment) -> tuple[pulumi_config.Stack, RecordedPulumi]:
    runner = RecordedPulumi()
    stack = pulumi_config.Stack(
        name=derived.PHYSICAL_STACK, directory=pulumi_config.project_dir(), environment=environment, run=runner
    )
    return stack, runner


def test_the_gateway_row_on_a_kit_with_no_recovery_key_mints_nothing(
    api: FakeApi, kit: kdbx.KdbxStore, tmp_path: Path
) -> None:
    environment = _with_no_recovery_key(kit, tmp_path)
    slot, runner = _physical_on(environment)

    with pytest.raises(escrow.EscrowError) as refused:
        _ = derived.cloudflare_gateway_acme(kit, stack=slot)

    assert _gateway_live(api) == []
    assert runner.invocations == []
    _refused_as_a_stack_under_the_stack_passphrase_is(refused.value, environment)
    _refused_as_its_stack_is(refused.value, slot)


def test_the_physical_oci_row_on_a_kit_with_no_recovery_key_mints_nothing(
    oci_kit: kdbx.KdbxStore, tenancy: Tenancy, tmp_path: Path
) -> None:
    environment = _with_no_recovery_key(oci_kit, tmp_path)
    slot, runner = _physical_on(environment)
    users = dict(tenancy.identity.users)
    keys = {user: list(held) for user, held in tenancy.identity.keys.items()}

    with pytest.raises(escrow.EscrowError) as refused:
        _ = derived.oci_physical(oci_kit, stack=slot, compartment_id=COMPARTMENT, connect=tenancy)

    assert tenancy.identity.users == users
    assert tenancy.identity.keys == keys
    assert runner.invocations == []
    _refused_as_a_stack_under_the_stack_passphrase_is(refused.value, environment)
    _refused_as_its_stack_is(refused.value, slot)


def test_the_physical_b2_row_on_a_kit_with_no_recovery_key_mints_nothing(
    b2_api_fake: b2_api.FakeApi, b2_kit: kdbx.KdbxStore, tmp_path: Path
) -> None:
    environment = _with_no_recovery_key(b2_kit, tmp_path)
    slot, runner = _physical_on(environment)

    with pytest.raises(escrow.EscrowError) as refused:
        _ = derived.b2_management(b2_kit, stack=slot)

    assert b2_api_fake.named(b2.MANAGEMENT.name) == []
    assert runner.invocations == []
    _refused_as_a_stack_under_the_stack_passphrase_is(refused.value, environment)
    _refused_as_its_stack_is(refused.value, slot)


@needs_age
def test_the_physical_b2_row_with_no_physical_passphrase_filed_mints_nothing(
    b2_api_fake: b2_api.FakeApi, b2_kit: kdbx.KdbxStore, tmp_path: Path
) -> None:
    """The escrow holds the stack passphrase and nothing under `physical`'s label, so only `physical`'s own refuses."""
    registry = escrow.Registry.open(tmp_path / 'escrow')
    _ = escrow.init(b2_kit, registry)
    _ = escrow.generate(escrow.Vault.open(b2_kit, registry), escrow.PASSPHRASE)
    slot, runner = _physical_on(lifecycle.environment(b2_kit, tmp_path / 'no-bundle', registry))

    with pytest.raises(pulumi_config.MachineRefused) as refused:
        _ = derived.b2_management(b2_kit, stack=slot)

    assert b2_api_fake.named(b2.MANAGEMENT.name) == []
    assert runner.invocations == []
    _refused_as_its_stack_is(refused.value, slot)


def test_the_physical_b2_row_under_a_slot_its_stack_file_does_not_verify_mints_nothing(
    b2_api_fake: b2_api.FakeApi, b2_kit: kdbx.KdbxStore, tmp_path: Path, credential_files: Path
) -> None:
    """`physical`'s slot holds a generation from before a rotation filed elsewhere: refused before the seed is read.

    The stack file's salt was made under the newest, which this machine's
    slot does not hold, so the fill after a mint would meet `incorrect
    passphrase` with the new key live at B2. The refusal names the slot's
    `recover`, and once the slot holds the newest the same command mints.
    """
    slot = credential_files / workstation.PHYSICAL_PASSPHRASE
    credential_files.mkdir(parents=True)
    _ = slot.write_text('an-earlier-generation\n')
    bundle = tmp_path / 'bundle'
    bundle.mkdir()
    _ = (bundle / 'backend-url').write_text('postgres://operator@192.0.2.10:5432/pulumi_state\n')
    runner = RecordedPulumi(stacks=[derived.PHYSICAL_STACK], salted_under='the-newest-generation')
    stack = pulumi_config.Stack(
        name=derived.PHYSICAL_STACK,
        directory=pulumi_config.project_dir(),
        environment=lifecycle.environment(b2_kit, bundle, escrow.Registry.open(tmp_path / 'escrow')),
        run=runner,
    )

    with pytest.raises(pulumi_config.MachineRefused) as refused:
        _ = derived.b2_management(b2_kit, stack=stack)

    assert b2_api_fake.named(b2.MANAGEMENT.name) == []
    assert runner.config == {}
    assert named_leaves(str(refused.value)) == [('derived', pulumi_config.PHYSICAL_ROW, 'recover')]

    _ = slot.write_text('the-newest-generation\n')
    renewed = pulumi_config.Stack(
        name=derived.PHYSICAL_STACK,
        directory=pulumi_config.project_dir(),
        environment=lifecycle.environment(b2_kit, bundle, escrow.Registry.open(tmp_path / 'escrow')),
        run=runner,
    )
    key_id = derived.b2_management(b2_kit, stack=renewed)

    assert b2_api_fake.named(b2.MANAGEMENT.name) == [key_id]
    assert runner.config[derived.B2_KEY_ID_KEY] == key_id


def test_the_appliance_oci_row_with_no_operator_passphrase_mints_nothing(
    oci_kit: kdbx.KdbxStore, tenancy: Tenancy, tmp_path: Path
) -> None:
    """The `state-backend` stack's passphrase is the operator's, found by the acquisition chain rather than the kit."""
    slot, runner = _state_backend_stack(tmp_path, environment=pulumi_config.BackendEnvironment())
    users = dict(tenancy.identity.users)
    keys = {user: list(held) for user, held in tenancy.identity.keys.items()}

    with pytest.raises(pulumi_config.MachineRefused) as refused:
        _ = derived.oci_state_backend(oci_kit, stack=slot, compartment_id=COMPARTMENT, connect=tenancy)

    assert tenancy.identity.users == users
    assert tenancy.identity.keys == keys
    assert runner.invocations == []
    _refused_as_its_stack_is(refused.value, slot)


def test_the_appliance_b2_row_with_no_operator_passphrase_mints_nothing(
    b2_api_fake: b2_api.FakeApi, b2_kit: kdbx.KdbxStore, tmp_path: Path
) -> None:
    slot, runner = _state_backend_stack(tmp_path, environment=pulumi_config.BackendEnvironment())

    with pytest.raises(pulumi_config.MachineRefused) as refused:
        _ = derived.b2_state_backend_management(b2_kit, stack=slot)

    assert b2_api_fake.named(b2.STATE_BACKEND_MANAGEMENT.name) == []
    assert runner.invocations == []
    _refused_as_its_stack_is(refused.value, slot)


# -- a stack's backend, found before the mint ---------------------------------
#
# A machine with no client bundle has no backend for a stack whose state is in
# the state backend, and a `pulumi` run started with none does not refuse: it
# answers from whatever backend the caller's environment names. So each row
# that mints into such a stack is run here on the environment a `credentials`
# run builds on that machine, with every passphrase recoverable: the fake
# platform holds nothing new afterwards, `pulumi` was never run, and the
# refusal is the one the stack gives when its backend is asked for.


def _with_no_bundle(kit: kdbx.KdbxStore, tmp_path: Path) -> pulumi_config.BackendEnvironment:
    """The environment a `credentials` run builds over `kit` on a machine with no client bundle.

    The escrow holds the stack passphrase and `physical`'s, so a refusal can
    only be the backend's.
    """
    registry = escrow.Registry.open(tmp_path / 'escrow')
    _ = escrow.init(kit, registry)
    vault = escrow.Vault.open(kit, registry)
    for label in (escrow.PASSPHRASE, escrow.PHYSICAL_PASSPHRASE):
        _ = escrow.generate(vault, label)
    return lifecycle.environment(kit, tmp_path / 'no-bundle', registry)


def _refused_for_its_backend(refused: BaseException, stack: pulumi_config.Stack, tmp_path: Path) -> None:
    """`refused` is the refusal `stack` gives when its backend is asked for, naming the bundle looked for."""
    assert isinstance(refused, pulumi_config.MachineRefused)
    assert str(tmp_path / 'no-bundle') in str(refused)
    with pytest.raises(pulumi_config.MachineRefused) as own:
        stack.require_backend()
    assert str(refused) == str(own.value)


@needs_age
def test_the_zones_row_on_a_machine_with_no_bundle_mints_nothing(
    api: FakeApi, kit: kdbx.KdbxStore, tmp_path: Path
) -> None:
    runner = RecordedPulumi()
    slot = pulumi_config.Stack(
        name=STACK, directory=pulumi_config.project_dir(), environment=_with_no_bundle(kit, tmp_path), run=runner
    )

    with pytest.raises(pulumi_config.SlotRefused) as refused:
        derived.cloudflare_zones(kit, stacks=[slot])

    assert _live(api) == []
    assert runner.invocations == []
    _refused_for_its_backend(refused.value, slot, tmp_path)


@needs_age
def test_the_gateway_row_on_a_machine_with_no_bundle_mints_nothing(
    api: FakeApi, kit: kdbx.KdbxStore, tmp_path: Path
) -> None:
    slot, runner = _physical_on(_with_no_bundle(kit, tmp_path))

    with pytest.raises(pulumi_config.SlotRefused) as refused:
        _ = derived.cloudflare_gateway_acme(kit, stack=slot)

    assert _gateway_live(api) == []
    assert runner.invocations == []
    _refused_for_its_backend(refused.value, slot, tmp_path)


@needs_age
def test_the_physical_oci_row_on_a_machine_with_no_bundle_mints_nothing(
    oci_kit: kdbx.KdbxStore, tenancy: Tenancy, tmp_path: Path
) -> None:
    slot, runner = _physical_on(_with_no_bundle(oci_kit, tmp_path))
    users = dict(tenancy.identity.users)
    keys = {user: list(held) for user, held in tenancy.identity.keys.items()}

    with pytest.raises(pulumi_config.SlotRefused) as refused:
        _ = derived.oci_physical(oci_kit, stack=slot, compartment_id=COMPARTMENT, connect=tenancy)

    assert tenancy.identity.users == users
    assert tenancy.identity.keys == keys
    assert runner.invocations == []
    _refused_for_its_backend(refused.value, slot, tmp_path)


@needs_age
def test_the_physical_b2_row_on_a_machine_with_no_bundle_mints_nothing(
    b2_api_fake: b2_api.FakeApi, b2_kit: kdbx.KdbxStore, tmp_path: Path
) -> None:
    slot, runner = _physical_on(_with_no_bundle(b2_kit, tmp_path))

    with pytest.raises(pulumi_config.SlotRefused) as refused:
        _ = derived.b2_management(b2_kit, stack=slot)

    assert b2_api_fake.named(b2.MANAGEMENT.name) == []
    assert runner.invocations == []
    _refused_for_its_backend(refused.value, slot, tmp_path)


def _never_sealed(args: Sequence[str], *, stdin: str | None) -> str:
    raise AssertionError(f'kubeseal was run as {args[0]}, with {"a value" if stdin else "nothing"} on standard input')


def _stacks_on(
    environment: pulumi_config.BackendEnvironment,
) -> tuple[Callable[[str], pulumi_config.Stack], dict[str, RecordedPulumi]]:
    """Opens every stack under `environment`, each one present in its recorded `pulumi`, as a sealer opens them."""
    runners: dict[str, RecordedPulumi] = {}

    def open_stack(name: str) -> pulumi_config.Stack:
        runner = runners.setdefault(name, RecordedPulumi(stacks=[name]))
        return pulumi_config.Stack(
            name=name, directory=pulumi_config.project_dir(), environment=environment, run=runner
        )

    return open_stack, runners


@needs_age
def test_the_dns01_row_on_a_machine_with_no_bundle_mints_nothing(
    api: FakeApi, kit: kdbx.KdbxStore, tmp_path: Path
) -> None:
    """The declaring stack is the first thing a sealed row asks for, ahead of the seed."""
    open_stack, runners = _stacks_on(_with_no_bundle(kit, tmp_path))
    sealer = sealing.Sealer(open_stack=open_stack, run=_never_sealed)

    with pytest.raises(pulumi_config.SlotRefused) as refused:
        _ = derived.cloudflare_dns01(kit, sealer=sealer)

    assert [str(token['id']) for token in api.tokens.values() if token['name'] == cloudflare.DNS01.name] == []
    assert runners, 'the row opened no stack, so nothing held it to its backend'
    assert all(runner.invocations == [] for runner in runners.values())
    _refused_for_its_backend(refused.value, open_stack(conventions.sealed.DNS01_TOKEN.stack), tmp_path)


@needs_age
def test_the_oci_metrics_row_on_a_machine_with_no_bundle_mints_nothing(
    oci_kit: kdbx.KdbxStore, tenancy: Tenancy, tmp_path: Path
) -> None:
    """The dns01 row's case for the OCI row that seals: the declaring stack is asked for before the seed is read."""
    open_stack, runners = _stacks_on(_with_no_bundle(oci_kit, tmp_path))
    sealer = sealing.Sealer(open_stack=open_stack, run=_never_sealed)
    users = dict(tenancy.identity.users)
    keys = {user: list(held) for user, held in tenancy.identity.keys.items()}

    with pytest.raises(pulumi_config.SlotRefused) as refused:
        _ = derived.oci_metrics(oci_kit, sealer=sealer, connect=tenancy)

    assert tenancy.identity.users == users
    assert tenancy.identity.keys == keys
    assert runners, 'the row opened no stack, so nothing held it to its backend'
    assert all(runner.invocations == [] for runner in runners.values())
    _refused_for_its_backend(refused.value, open_stack(conventions.sealed.OCI_METRICS.stack), tmp_path)


@needs_age
def test_the_freshness_row_on_a_machine_with_no_bundle_mints_nothing(
    b2_api_fake: b2_api.FakeApi, b2_kit: kdbx.KdbxStore, tmp_path: Path
) -> None:
    """The dns01 row's case for the B2 row that seals: the declaring stack is asked for before the seed is read."""
    open_stack, runners = _stacks_on(_with_no_bundle(b2_kit, tmp_path))
    sealer = sealing.Sealer(open_stack=open_stack, run=_never_sealed)

    with pytest.raises(pulumi_config.SlotRefused) as refused:
        _ = derived.b2_freshness_dumps(b2_kit, sealer=sealer)

    assert b2_api_fake.named(b2.FRESHNESS_DUMPS_NAME) == []
    assert runners, 'the row opened no stack, so nothing held it to its backend'
    assert all(runner.invocations == [] for runner in runners.values())
    _refused_for_its_backend(refused.value, open_stack(conventions.sealed.B2_FRESHNESS_DUMPS.stack), tmp_path)


@needs_age
def test_the_state_backend_rows_need_no_bundle(
    b2_api_fake: b2_api.FakeApi,
    b2_kit: kdbx.KdbxStore,
    tmp_path: Path,
    credential_files: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The `state-backend` stack keeps its state committed, so a machine with no bundle still fills it.

    Its passphrase is the operator's, found by the acquisition chain, whose
    variable is the layer that answers here.
    """
    assert not credential_files.exists()
    monkeypatch.setenv(stack_environment.OPERATOR_PASSPHRASE_ENV, 'an-operator-passphrase')
    slot, runner = _state_backend_stack(tmp_path, environment=_with_no_bundle(b2_kit, tmp_path))

    key_id = derived.b2_state_backend_management(b2_kit, stack=slot)

    assert b2_api_fake.named(b2.STATE_BACKEND_MANAGEMENT.name) == [key_id]
    assert runner.config[derived.B2_KEY_ID_KEY] == key_id


def test_a_value_in_the_clear_that_opens_with_dashes_reaches_the_config(
    state_backend_stack: tuple[pulumi_config.Stack, RecordedPulumi],
) -> None:
    # A certificate opens with `-----BEGIN`, which the CLI reads as a flag
    # when it is an argument; standard input is the one way it lands.
    slot, runner = state_backend_stack
    certificate = '-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----'

    slot.set(derived.CA_CERT_KEY, certificate)

    assert runner.config[derived.CA_CERT_KEY] == certificate


@needs_age
def test_the_server_certificate_chains_to_the_escrowed_ca_and_names_the_address(
    state_backend_stack: tuple[pulumi_config.Stack, RecordedPulumi], vault_in_hand: escrow.Vault
) -> None:
    slot, runner = state_backend_stack
    authority = pki.Authority.from_pem(escrow.generate(vault_in_hand, escrow.CA))

    issued = derived.state_backend_server(vault_in_hand, stack=slot)

    # The key a secret, the two certificates in the clear, and the three one
    # issuance: the key opens the certificate the config holds.
    secret_keys = {args[2] for args in runner.invocations if args[:2] == ['config', 'set'] and '--secret' in args}
    (secret_key,) = secret_keys
    _ = serialization.load_pem_private_key(runner.config[secret_key].encode(), password=None)
    for plain in set(runner.config) - secret_keys:
        _ = x509.load_pem_x509_certificate(runner.config[plain].encode())
    assert runner.config[derived.SERVER_KEY_KEY] == issued.key_pem.decode().strip()
    certificate = x509.load_pem_x509_certificate(runner.config[derived.SERVER_CERT_KEY].encode())
    ca = x509.load_pem_x509_certificate(runner.config[derived.CA_CERT_KEY].encode())
    key = serialization.load_pem_private_key(runner.config[derived.SERVER_KEY_KEY].encode(), password=None)
    assert key.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    ) == certificate.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    certificate.verify_directly_issued_by(ca)
    assert ca.public_key() == authority.key.public_key()
    names = certificate.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert names.get_values_for_type(x509.IPAddress) == [ipaddress.ip_address(appliance_settings.ADDRESS)]


def test_the_committed_public_half_is_the_configured_host_key(
    state_backend_stack: tuple[pulumi_config.Stack, RecordedPulumi], tmp_path: Path
) -> None:
    slot, runner = state_backend_stack
    public_file = tmp_path / 'host-key.txt'

    public = derived.state_backend_host_key(stack=slot, public_file=public_file)

    configured = serialization.load_ssh_private_key(runner.config[derived.HOST_KEY_KEY].encode(), password=None)
    assert isinstance(configured, Ed25519PrivateKey)
    derived_public = (
        configured.public_key()
        .public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH)
        .decode()
    )
    (on_file,) = lib_config.lines(public_file, 'the host key')
    assert on_file == derived_public == public
    assert public.startswith('ssh-ed25519 ')


def test_a_host_key_the_config_refused_leaves_no_public_half(
    state_backend_stack: tuple[pulumi_config.Stack, RecordedPulumi], tmp_path: Path
) -> None:
    # Config before file: a file naming a key the configuration does not hold
    # would pin a box nobody can reach.
    slot, runner = state_backend_stack
    runner.corrupts = True
    public_file = tmp_path / 'host-key.txt'

    with pytest.raises(pulumi_config.SlotRefused):
        _ = derived.state_backend_host_key(stack=slot, public_file=public_file)

    assert not public_file.exists()


# -- the backup recipients file ---------------------------------------------


@pytest.fixture
def vault_in_hand(tmp_path: Path) -> escrow.Vault:
    kit = MemoryKit()
    registry = escrow.Registry.open(tmp_path / 'escrow')
    _ = escrow.init(kit, registry)
    return escrow.Vault.open(kit, registry)


@needs_age
def test_generate_writes_the_recipient_of_the_escrowed_identity(vault_in_hand: escrow.Vault, tmp_path: Path) -> None:
    (label, *_) = escrow.backup_labels()
    recipients_file = tmp_path / 'backup-recipients.txt'

    drawn = derived.backup_age_recipient(vault_in_hand, label, recipients_file=recipients_file)

    assert vault_in_hand.registry.generations(label) == [1]
    assert drawn == age.recipient(vault_in_hand.recover(label))
    assert derived.backup_recipients(recipients_file) == {label: drawn}
    assert derived.backup_recipients_problems(vault_in_hand.registry, recipients_file) == []


@needs_age
def test_generate_over_an_escrowed_generation_writes_its_recipient_and_draws_nothing(
    vault_in_hand: escrow.Vault, tmp_path: Path
) -> None:
    # The generations escrowed before the file existed: the label holds one
    # identity for its lifetime, so the recipient is recovered, not drawn.
    (label, *_) = escrow.backup_labels()
    escrowed = escrow.generate(vault_in_hand, label)
    recipients_file = tmp_path / 'backup-recipients.txt'

    written = derived.backup_age_recipient(vault_in_hand, label, recipients_file=recipients_file)

    assert vault_in_hand.registry.generations(label) == [1]
    assert written == age.recipient(escrowed)
    assert derived.backup_recipients(recipients_file) == {label: written}


@needs_age
def test_generate_replaces_a_line_that_disagrees_with_the_escrow(vault_in_hand: escrow.Vault, tmp_path: Path) -> None:
    (label, *_) = escrow.backup_labels()
    recipients_file = tmp_path / 'backup-recipients.txt'
    _ = recipients_file.write_text(f'{label} {age.generate().public}\n')

    written = derived.backup_age_recipient(vault_in_hand, label, recipients_file=recipients_file)

    assert derived.backup_recipients(recipients_file) == {label: written}
    assert written == age.recipient(vault_in_hand.recover(label))


#: Recipients files whose writer did not write them, as templates: `{label}`
#: is the window's first generation, which the escrow holds, `{a}` and `{b}`
#: two recipients.
MISWRITTEN = {
    'duplicate': ('{label} {a}\n{label} {b}\n', 'a second time'),
    'no-recipient': ('{label}\n', 'line 1 of'),
    'not-a-recipient': ('{label} age1notarecipient\n', 'is not an age recipient'),
}


@needs_age
@pytest.mark.parametrize(('template', 'named'), MISWRITTEN.values(), ids=MISWRITTEN.keys())
def test_check_refuses_a_recipients_file_its_writer_does_not_write(
    vault_in_hand: escrow.Vault, tmp_path: Path, template: str, named: str
) -> None:
    (label, *_) = escrow.backup_labels()
    _ = escrow.generate(vault_in_hand, label)
    recipients_file = tmp_path / 'backup-recipients.txt'
    _ = recipients_file.write_text(template.format(label=label, a=age.generate().public, b=age.generate().public))

    problems = derived.backup_recipients_problems(vault_in_hand.registry, recipients_file)

    assert problems
    assert any(named in problem for problem in problems), problems


@needs_age
def test_check_never_prints_a_private_key_pasted_into_the_recipients_file(
    vault_in_hand: escrow.Vault, tmp_path: Path
) -> None:
    (label, *_) = escrow.backup_labels()
    secret = age.generate().secret
    recipients_file = tmp_path / 'backup-recipients.txt'
    _ = recipients_file.write_text(f'{label} {secret}\n')

    problems = derived.backup_recipients_problems(vault_in_hand.registry, recipients_file)

    assert problems
    assert all(secret.removeprefix(age.SECRET_PREFIX) not in problem for problem in problems)


#: Where a rotation can be left, from a window of generations 2 and 1: the pin
#: it moves to, 3 for a yearly one and 4 after generation 2 is compromised, and
#: then what is left behind, the pin, the generations on file and those
#: escrowed.
UNFINISHED: dict[str, tuple[int, int, tuple[int, ...], tuple[int, ...]]] = {
    'yearly, the pin bumped': (3, 3, (1, 2), (1, 2)),
    'yearly, the row cut before the file': (3, 3, (1, 2), (1, 2, 3)),
    'yearly, without its ciphertext': (3, 3, (2, 3), (1, 2)),
    'yearly, the older line kept': (3, 3, (1, 2, 3), (1, 2, 3)),
    'yearly, without its pin': (3, 2, (2, 3), (1, 2, 3)),
    'yearly, its ciphertext alone': (3, 2, (1, 2), (1, 2, 3)),
    'compromise, its line deleted by hand': (4, 2, (1,), (1, 2)),
    'compromise, the pin bumped': (4, 4, (1, 2), (1, 2)),
    'compromise, the newest row run': (4, 4, (4,), (1, 2, 4)),
    'compromise, the other row run': (4, 4, (3,), (1, 2, 3)),
    'compromise, the older lines kept': (4, 4, (1, 2, 3, 4), (1, 2, 3, 4)),
    'compromise, without its pin': (4, 2, (3, 4), (1, 2, 3, 4)),
    'compromise, without its pin, the newest row run': (4, 2, (4,), (1, 2, 4)),
    'compromise, without its pin, the other row run': (4, 2, (3,), (1, 2, 3)),
    'compromise, its ciphertexts alone': (4, 2, (1, 2), (1, 2, 3, 4)),
    'compromise, the pin one short': (4, 3, (3, 4), (1, 2, 3, 4)),
    'compromise, the pin one short, the other row run': (4, 3, (3,), (1, 2, 3)),
}


@needs_age
@pytest.mark.parametrize(('target', 'pin', 'filed', 'escrowed'), UNFINISHED.values(), ids=UNFINISHED.keys())
def test_what_check_names_finishes_a_rotation_and_brings_no_dropped_generation_back(
    vault_in_hand: escrow.Vault,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    target: int,
    pin: int,
    filed: tuple[int, ...],
    escrowed: tuple[int, ...],
) -> None:
    """The repairs named are followed until none is: the rows, or the pin where no row is named or a dropped one is."""

    def label(generation: int) -> str:
        return f'{escrow.BACKUP}/{generation}'

    def bump(generation: int) -> None:
        monkeypatch.setattr(appliance_settings, 'AGE_GENERATION', generation)

    drawn = {generation: age.generate().public for generation in filed}
    for generation in escrowed:
        bump(generation)
        drawn[generation] = age.recipient(escrow.generate(vault_in_hand, label(generation)))
    recipients_file = tmp_path / 'backup-recipients.txt'
    _ = recipients_file.write_text(''.join(f'{label(held)} {drawn[held]}\n' for held in filed))
    bump(pin)
    finished = {label(target), label(target - 1)}
    dropped = {label(1), label(2)} - finished

    recipients = set(derived.backup_recipients(recipients_file))
    for _ in range(3):
        for problem in derived.backup_recipients_problems(vault_in_hand.registry, recipients_file):
            rows = {escrow.row_name(name): name for name in escrow.backup_labels()}
            named = [rows[leaf[1]] for leaf in named_leaves(problem)]
            if not named or dropped.intersection(named):
                assert 'settings.AGE_GENERATION' in problem
                bump(target)
                break
            for name in named:
                _ = derived.backup_age_recipient(vault_in_hand, name, recipients_file=recipients_file)
        before, recipients = recipients, set(derived.backup_recipients(recipients_file))
        assert recipients & dropped <= before

    assert derived.backup_recipients_problems(vault_in_hand.registry, recipients_file) == []
    assert recipients == finished
    assert finished <= set(vault_in_hand.registry.labels())


def test_check_refuses_while_no_host_key_file_exists(tmp_path: Path) -> None:
    # The stack renders the box against the committed public half, and `ssh`
    # pins the box to it.
    (problem,) = derived.host_key_problems(tmp_path / 'host-key.txt')

    assert 'host-key.txt' in problem
    assert ('derived', derived.STATE_BACKEND_HOST_KEY_ROW, 'generate') in named_leaves(problem)


def test_check_reads_a_committed_host_key_as_one_ed25519_line(tmp_path: Path) -> None:
    path = tmp_path / 'host-key.txt'
    _ = path.write_text('ssh-rsa AAAAB3NzaC1yc2E= someone\n')
    assert derived.host_key_problems(path) != []

    public = (
        Ed25519PrivateKey.generate()
        .public_key()
        .public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH)
    )
    _ = path.write_text(public.decode() + '\n')
    assert derived.host_key_problems(path) == []


def test_a_value_in_the_clear_that_does_not_read_back_is_refused(tmp_path: Path) -> None:
    # The read-back is the whole proof a plain value landed, as it is for a
    # secret: the file changes either way.
    slot, runner = _state_backend_stack(tmp_path)
    runner.corrupts = True

    with pytest.raises(pulumi_config.SlotRefused):
        slot.set(derived.CA_CERT_KEY, '-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----')


def test_a_file_to_commit_outside_the_checkout_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # An installed package resolves the target inside that installation,
    # where no commit picks the file up.
    monkeypatch.setattr(lib_workstation, 'repo_root', lambda: tmp_path / 'checkout')

    with pytest.raises(lib_workstation.WorkstationError):
        _ = derived.committed_target(tmp_path / 'installed' / 'host-key.txt')

    inside = tmp_path / 'checkout' / 'host-key.txt'
    assert derived.committed_target(inside) == inside


@needs_age
def test_generate_drops_a_generation_outside_the_window(vault_in_hand: escrow.Vault, tmp_path: Path) -> None:
    (label, *_) = escrow.backup_labels()
    outside = f'{escrow.BACKUP}/{appliance_settings.AGE_GENERATION + 1}'
    recipients_file = tmp_path / 'backup-recipients.txt'
    _ = recipients_file.write_text(f'{outside} {age.generate().public}\n')

    written = derived.backup_age_recipient(vault_in_hand, label, recipients_file=recipients_file)

    assert derived.backup_recipients(recipients_file) == {label: written}


@needs_age
def test_a_recipients_file_that_refuses_stops_generate_before_anything_is_drawn(
    vault_in_hand: escrow.Vault, tmp_path: Path
) -> None:
    (label, *_) = escrow.backup_labels()
    recipients_file = tmp_path / 'backup-recipients.txt'
    _ = recipients_file.write_text(f'{label}\n')

    with pytest.raises(age.AgeError, match='line 1 of'):
        _ = derived.backup_age_recipient(vault_in_hand, label, recipients_file=recipients_file)

    assert vault_in_hand.registry.generations(label) == []


# -- `generate` over the escrow: a next generation only where it is asked for ----


#: Every row drawn here that rotates by growing a generation: not a backup
#: identity, whose `generate` recovers the one that stands (above).
GROWN = [
    label.name
    for label in escrow.register().values()
    if isinstance(label.origin, escrow.Generated) and not label.single
]
#: Those whose `generate` also writes a workstation slot.
SLOTTED = [label for label in GROWN if escrow.slot(label) is not None]


@dataclass(frozen=True)
class EscrowCheckout:
    """A checkout, its escrow and a kit, for the escrowed rows' commands run through the command line."""

    registry: escrow.Registry
    kit: kdbx.KdbxStore
    monkeypatch: pytest.MonkeyPatch

    def standing(self, label: str) -> None:
        """One generation of `label`: a file, which is all that `generate` reads of one."""
        path = self.registry.path(label, escrow.FIRST)
        path.parent.mkdir(parents=True)
        _ = path.write_text('a ciphertext')

    def run(self, label: str, *command: str, opens_kit: bool) -> int:
        """The command's exit status; a run that opens the kit where `opens_kit` does not say so fails the case."""

        def from_env(_path: Path | None = None) -> kdbx.KdbxStore:
            assert opens_kit, 'the run opened the kit'
            return self.kit

        self.monkeypatch.setattr(kdbx.KdbxStore, 'from_env', from_env)
        argv = ['--kdbx', str(self.kit.path), '--escrow', str(self.registry.root)]
        return cli.main([*argv, 'derived', escrow.row_name(label), *command])


@pytest.fixture
def escrow_checkout(tmp_path: Path, credential_files: Path, monkeypatch: pytest.MonkeyPatch) -> EscrowCheckout:
    """The checkout is `tmp_path`: its slots, its escrow, the certificate it commits, and no sealed value."""
    assert credential_files.is_relative_to(tmp_path)
    _ = (tmp_path / 'Pulumi.yaml').write_text('name: kluster\n')
    monkeypatch.setattr(pulumi_config, 'project_dir', lambda: tmp_path)
    monkeypatch.setattr(lib_workstation, 'repo_root', lambda: tmp_path)
    monkeypatch.setattr(derived, 'SEALING_CERTIFICATE_FILE', tmp_path / 'sealing-certificate.pem')
    kit = MemoryKit()
    registry = escrow.Registry.open(tmp_path / 'escrow')
    _ = escrow.init(kit, registry)
    return EscrowCheckout(registry=registry, kit=kit, monkeypatch=monkeypatch)


def _slot_file(label: str) -> Path:
    slot = escrow.slot(label)
    assert slot is not None
    return slot.path()


@needs_age
@pytest.mark.parametrize('label', GROWN)
def test_generate_over_a_standing_generation_draws_nothing(escrow_checkout: EscrowCheckout, label: str) -> None:
    """A second generation would be the newest, which every reader of the row takes, while the first is in service."""
    escrow_checkout.standing(label)
    before = {path for path in escrow_checkout.registry.root.parent.rglob('*') if path.is_file()}

    status = escrow_checkout.run(label, 'generate', opens_kit=False)

    # The storage key's `seal` goes on from a generation that stands, so an
    # install that stopped there is no refusal.
    assert status == (0 if label == escrow.AUTHELIA_STORAGE_KEY else 1)
    assert escrow_checkout.registry.generations(label) == [escrow.FIRST]
    assert {path for path in escrow_checkout.registry.root.parent.rglob('*') if path.is_file()} == before


@needs_age
@pytest.mark.parametrize('label', GROWN)
@pytest.mark.parametrize('rotates', [False, True], ids=['first', 'rotate'])
def test_generate_files_the_first_generation_and_the_next_where_it_is_asked_to(
    escrow_checkout: EscrowCheckout, label: str, *, rotates: bool
) -> None:
    """A bring-up from nothing, and a rotation; a slot, where the row has one, holds what was filed."""
    if rotates:
        escrow_checkout.standing(label)
    filed = 2 if rotates else escrow.FIRST

    assert escrow_checkout.run(label, 'generate', *(['--rotate'] if rotates else []), opens_kit=True) == 0

    assert escrow_checkout.registry.generations(label) == list(range(escrow.FIRST, filed + 1))
    if label in SLOTTED:
        opened = escrow.Vault.open(escrow_checkout.kit, escrow_checkout.registry)
        assert _slot_file(label).read_text().strip() == opened.recover(label, filed)


@needs_age
@pytest.mark.parametrize('label', GROWN)
def test_generate_asked_to_rotate_a_row_with_nothing_escrowed_draws_none(
    escrow_checkout: EscrowCheckout, label: str
) -> None:
    assert escrow_checkout.run(label, 'generate', '--rotate', opens_kit=False) == 1

    assert escrow_checkout.registry.generations(label) == []


@needs_age
@pytest.mark.parametrize('label', SLOTTED)
def test_generate_stopped_before_the_slot_is_finished_by_the_command_its_refusal_names(
    escrow_checkout: EscrowCheckout, caplog: pytest.LogCaptureFixture, label: str
) -> None:
    drawn = escrow.generate(escrow.Vault.open(escrow_checkout.kit, escrow_checkout.registry), label)
    row = escrow.row_name(label)

    assert escrow_checkout.run(label, 'generate', opens_kit=False) == 1

    assert named_leaves(caplog.text) == [('derived', row, 'recover'), ('derived', row, 'generate')]
    assert not _slot_file(label).exists()
    assert escrow_checkout.run(label, 'recover', opens_kit=True) == 0
    assert _slot_file(label).read_text().strip() == drawn


@needs_age
def test_sealing_key_generate_stopped_before_its_certificate_is_finished_by_the_pipe_its_refusal_names(
    escrow_checkout: EscrowCheckout,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    label = escrow.SEALING_KEY
    drawn = escrow.generate(escrow.Vault.open(escrow_checkout.kit, escrow_checkout.registry), label)
    row = escrow.row_name(label)

    assert escrow_checkout.run(label, 'generate', opens_kit=False) == 1

    assert named_leaves(caplog.text) == [
        ('derived', row, 'recover'),
        ('derived', row, 'import'),
        ('derived', row, 'generate'),
    ]
    _ = capsys.readouterr()
    assert escrow_checkout.run(label, 'recover', opens_kit=True) == 0
    monkeypatch.setattr('sys.stdin', io.StringIO(capsys.readouterr().out))
    assert escrow_checkout.run(label, 'import', opens_kit=True) == 0
    assert escrow_checkout.registry.generations(label) == [escrow.FIRST]
    assert sealing.same_certificate(
        derived.SEALING_CERTIFICATE_FILE.read_text(), sealing.SealingKey.parse(drawn).certificate
    )


# -- every mint pointed at a seed: it opens the entry it is handed -------------


# The rows are the census `derived_commands_taking('--entry')` returns, which
# the CLI suite holds `--entry`'s forwarding over: the two suites split one claim.
# There, the command hands its function the entry `--entry` names; here, the
# function opens it. The kits below hold their seed at `ELSEWHERE_ENTRY` and
# nowhere else, so a mint that opens its row's default entry instead finds no
# seed at all.


@dataclass(frozen=True)
class SealerWritingNothing(sealing.Sealer):
    """A sealer that seals with the stand-in it runs, and whose write goes no further than its argument.

    The write is the one step left out, so a row reaches it however it
    composes the seal and the write: through `deliver`, or calling both. The
    declaring stack is still asked for, as every sealed row asks before it
    mints; what these cases hold is the seed the value was minted from, and
    how it is sealed and where the ciphertext lands is `test_sealing`'s.
    """

    @override
    def write(self, value: conventions.sealed.SealedValue, sealed: Mapping[str, str]) -> None:
        del value, sealed


def _sealer_writing_nothing() -> SealerWritingNothing:
    """Such a sealer over stacks that all exist, as they do by the time anything is sealed."""
    open_stack, _ = _stacks_on(pulumi_config.BackendEnvironment(passphrase=lambda: 'the-stack-passphrase'))
    return SealerWritingNothing(open_stack=open_stack, run=sealed_as_marked)


# Each mint below takes the fake of its own platform from the row's own
# fixture, asked for only when that row runs: the Cloudflare and B2 fakes
# both stand in for `requests`, so a case holding both would reach one
# platform through the other's fake.


def _zones(request: pytest.FixtureRequest) -> kdbx.KdbxStore:
    kit = _cloudflare_kit(request.getfixturevalue('api'), ELSEWHERE_ENTRY)
    slot, _ = request.getfixturevalue('stack')
    derived.cloudflare_zones(kit, stacks=[slot], seed_entry=ELSEWHERE_ENTRY)
    return kit


def _gateway_acme(request: pytest.FixtureRequest) -> kdbx.KdbxStore:
    kit = _cloudflare_kit(request.getfixturevalue('api'), ELSEWHERE_ENTRY)
    slot, _ = request.getfixturevalue('physical_stack')
    _ = derived.cloudflare_gateway_acme(kit, stack=slot, seed_entry=ELSEWHERE_ENTRY)
    return kit


def _gateway_dyndns(request: pytest.FixtureRequest) -> kdbx.KdbxStore:
    kit = _cloudflare_kit(request.getfixturevalue('api'), ELSEWHERE_ENTRY)
    slot, _ = request.getfixturevalue('physical_stack')
    _ = derived.cloudflare_gateway_dyndns(kit, stack=slot, seed_entry=ELSEWHERE_ENTRY)
    return kit


def _dns01(request: pytest.FixtureRequest) -> kdbx.KdbxStore:
    kit = _cloudflare_kit(request.getfixturevalue('api'), ELSEWHERE_ENTRY)
    _ = derived.cloudflare_dns01(kit, sealer=_sealer_writing_nothing(), seed_entry=ELSEWHERE_ENTRY)
    return kit


def _oci_physical(request: pytest.FixtureRequest) -> kdbx.KdbxStore:
    tenancy: Tenancy = request.getfixturevalue('tenancy')
    kit = _oci_kit(tenancy, ELSEWHERE_ENTRY)
    slot, _ = request.getfixturevalue('physical_stack')
    _ = derived.oci_physical(kit, stack=slot, compartment_id=COMPARTMENT, seed_entry=ELSEWHERE_ENTRY, connect=tenancy)
    return kit


def _oci_state_backend(request: pytest.FixtureRequest) -> kdbx.KdbxStore:
    tenancy: Tenancy = request.getfixturevalue('tenancy')
    kit = _oci_kit(tenancy, ELSEWHERE_ENTRY)
    slot, _ = request.getfixturevalue('state_backend_stack')
    _ = derived.oci_state_backend(
        kit, stack=slot, compartment_id=COMPARTMENT, seed_entry=ELSEWHERE_ENTRY, connect=tenancy
    )
    return kit


def _oci_metrics(request: pytest.FixtureRequest) -> kdbx.KdbxStore:
    tenancy: Tenancy = request.getfixturevalue('tenancy')
    kit = _oci_kit(tenancy, ELSEWHERE_ENTRY)
    # The reader reads `physical`'s compartment, which exists by the time
    # anything is sealed.
    _ = request.getfixturevalue('recorded_compartment')
    _ = derived.oci_metrics(kit, sealer=_sealer_writing_nothing(), seed_entry=ELSEWHERE_ENTRY, connect=tenancy)
    return kit


def _oci_address_reader(request: pytest.FixtureRequest) -> kdbx.KdbxStore:
    tenancy: Tenancy = request.getfixturevalue('tenancy')
    monkeypatch: pytest.MonkeyPatch = request.getfixturevalue('monkeypatch')
    kit = _oci_kit(tenancy, ELSEWHERE_ENTRY)
    # The reader reads the state backend's compartment, which exists by the
    # time anything is sealed.
    tenancy.identity.hold(with_recorded_compartment(monkeypatch, conventions.STATE_BACKEND, RECORDED_COMPARTMENT))
    _ = derived.oci_address_reader(kit, sealer=_sealer_writing_nothing(), seed_entry=ELSEWHERE_ENTRY, connect=tenancy)
    return kit


def _b2_management(request: pytest.FixtureRequest) -> kdbx.KdbxStore:
    kit = _b2_kit(request.getfixturevalue('b2_api_fake'), ELSEWHERE_ENTRY)
    slot, _ = request.getfixturevalue('physical_stack')
    _ = derived.b2_management(kit, stack=slot, seed_entry=ELSEWHERE_ENTRY)
    return kit


def _b2_state_backend_management(request: pytest.FixtureRequest) -> kdbx.KdbxStore:
    kit = _b2_kit(request.getfixturevalue('b2_api_fake'), ELSEWHERE_ENTRY)
    slot, _ = request.getfixturevalue('state_backend_stack')
    _ = derived.b2_state_backend_management(kit, stack=slot, seed_entry=ELSEWHERE_ENTRY)
    return kit


def _b2_freshness_dumps(request: pytest.FixtureRequest) -> kdbx.KdbxStore:
    api: b2_api.FakeApi = request.getfixturevalue('b2_api_fake')
    kit = _b2_kit(api, ELSEWHERE_ENTRY)
    # The bucket the `state-backend` stack declares, which the row looks up
    # rather than creates.
    api.buckets['bucket-dumps'] = {
        'bucketId': 'bucket-dumps',
        'bucketName': appliance_settings.B2_BUCKET,
        'bucketType': 'allPrivate',
        'lifecycleRules': [],
    }
    _ = derived.b2_freshness_dumps(kit, sealer=_sealer_writing_nothing(), seed_entry=ELSEWHERE_ENTRY)
    return kit


def _aws_kit(standing: AwsAccount) -> kdbx.KdbxStore:
    """A kit holding the AWS seed at `ELSEWHERE_ENTRY` alone."""
    store = MemoryKit()
    _ = aws.create_seed(root=standing.root(), seeds=store, seed_entry=ELSEWHERE_ENTRY)
    return store


def _aws_archive_management(request: pytest.FixtureRequest) -> kdbx.KdbxStore:
    kit = _aws_kit(request.getfixturevalue('fake_aws'))
    slot = pulumi_config.Stack(
        name=derived.ARCHIVE_STACK,
        directory=pulumi_config.project_dir(),
        environment=pulumi_config.BackendEnvironment(passphrase=lambda: 'a-passphrase', url='postgres://nowhere'),
        run=RecordedPulumi(stacks=[derived.ARCHIVE_STACK]),
    )
    _ = derived.aws_archive_management(kit, stack=slot, seed_entry=ELSEWHERE_ENTRY)
    return kit


def _aws_archive_writer(request: pytest.FixtureRequest) -> kdbx.KdbxStore:
    kit = _aws_kit(request.getfixturevalue('fake_aws'))
    _ = derived.aws_archive_writer(kit, sealer=_sealer_writing_nothing(), seed_entry=ELSEWHERE_ENTRY)
    return kit


#: How each mint the census reaches is run, from a kit holding its seed at
#: `ELSEWHERE_ENTRY` alone, into the fakes. Keyed by the function, which the
#: census finds by its row; a row the census finds and this does not run
#: fails by name, so the census rather than this table decides what is held.
SEEDED_MINTS: dict[object, Callable[[pytest.FixtureRequest], kdbx.KdbxStore]] = {
    derived.cloudflare_zones: _zones,
    derived.cloudflare_gateway_acme: _gateway_acme,
    derived.cloudflare_gateway_dyndns: _gateway_dyndns,
    derived.cloudflare_dns01: _dns01,
    derived.oci_physical: _oci_physical,
    derived.oci_state_backend: _oci_state_backend,
    derived.oci_metrics: _oci_metrics,
    derived.oci_address_reader: _oci_address_reader,
    derived.b2_management: _b2_management,
    derived.b2_state_backend_management: _b2_state_backend_management,
    derived.b2_freshness_dumps: _b2_freshness_dumps,
    derived.aws_archive_management: _aws_archive_management,
    derived.aws_archive_writer: _aws_archive_writer,
}


@pytest.mark.parametrize('row', [argv[1] for argv in derived_commands_taking('--entry')])
def test_a_mint_opens_the_seed_entry_it_is_handed(row: str, request: pytest.FixtureRequest) -> None:
    function = getattr(derived, row.replace('-', '_'), None)
    assert function is not None, f'`derived {row}` takes `--entry`, and derived.py has no function of that name'
    mint = SEEDED_MINTS.get(function)
    assert mint is not None, f'`derived {row}` takes `--entry`, and nothing here runs it from a seed kept elsewhere'

    kit = mint(request)

    # `--entry` points a mint at a seed kept anywhere but its register row's
    # entry, and the kit holds the seed there and nothing at that default: a
    # function that opened its row's entry rather than the one it was handed
    # would find no seed, where against a real kit it would find the
    # installation's own and mint and retire in that seed's account. The kit
    # comes out as it went in, the minted credential never in it.
    assert kit.entries() == [ELSEWHERE_ENTRY]


# -- the agent surfaces' connectors -------------------------------------------
#
# Run against a checkout of the case's own, whose stack file the stand-in
# `pulumi` writes as the CLI does, since what a second run draws follows from
# what the first one left there.

#: The label the pinned Authelia's container carries, and so the census of
#: what a run has left: `podman ps --all --filter label=kluster-test=test_derived`.
CONNECTOR_LABEL = f'kluster-test={Path(__file__).stem}'

CONNECTOR_NAMES = [connector.name for connector in conventions.sso.CONNECTORS]
SEALED_REDIRECT_NAMES = [connector.name for connector in connectors.sealed_redirects()]
SEALED_REDIRECT = 'https://vendor.example/r/an-identifier-of-the-operators-connector'

#: The portal's own address.
PORTAL = conventions.sso.issuer(conventions.routes.EXPOSURES[conventions.sso.PORTAL_APPLICATION]).url


def _server_of(name: str) -> str:
    """The address of the resource server the connector `name` calls."""
    (resource,) = [it.resource for it in conventions.sso.CONNECTORS if it.name == name]
    return conventions.sso.audience(conventions.routes.EXPOSURES[resource])


def _sign_in(*redirects: str, client: str) -> str:
    """The address of the request that starts a sign-in of `client` at the portal, as a browser sends it."""
    asked = [('response_type', 'code'), ('client_id', client), *(('redirect_uri', it) for it in redirects)]
    return f'{PORTAL}{connectors.AUTHORIZATION}?{urlencode([*asked, ("state", "a-state")])}'


class Terminal(io.StringIO):
    """Standard output as a person at a terminal has it."""

    @override
    def isatty(self) -> bool:
        return True


@dataclass
class ConnectorCheckout:
    """A checkout with an `apps` stack, and every word handed to another program from it."""

    directory: Path
    #: Whether the state backend holds the stack.
    exists: bool = True
    #: Each argument and each standard input `pulumi` and `kubeseal` were given.
    handed: list[str] = field(default_factory=list[str])
    #: What `kubeseal` was given to seal, in order.
    sealed: list[str] = field(default_factory=list[str])

    @property
    def stack_file(self) -> Path:
        return self.directory / f'Pulumi.{conventions.STACK_NAMES.apps}.yaml'

    def pulumi(self, args: Sequence[str], *, cwd: Path, env: Mapping[str, str], stdin: str | None) -> str:
        del cwd, env
        self.handed.extend((*args, stdin or ''))
        held = self.held()
        match list(args):
            case ['stack', 'ls', '--json']:
                return json.dumps([{'name': conventions.STACK_NAMES.apps}] if self.exists else [])
            case ['config', 'set', '--path', '--plaintext', path, '--stack', _]:
                assert stdin is not None
                held[self._key(path)] = stdin
                value = {conventions.sealed.CONNECTOR_SECRETS.name: held}
                config = {f'a-project:{conventions.sealed.CONFIG_KEY}': value}
                _ = self.stack_file.write_text(json.dumps({'config': config}))
                return ''
            case ['config', 'get', '--path', path, '--json', '--stack', _]:
                return json.dumps({'value': held[self._key(path)], 'secret': False})
            case unknown:
                raise AssertionError(f'unexpected pulumi invocation {unknown}')

    @staticmethod
    def _key(path: str) -> str:
        keys = conventions.sealed.CONNECTOR_SECRETS.keys
        (key,) = [key for key in keys if conventions.sealed.CONNECTOR_SECRETS.path(key) == path]
        return key

    def kubeseal(self, args: Sequence[str], *, stdin: str | None) -> str:
        assert stdin is not None
        self.handed.extend((*args, stdin))
        self.sealed.append(stdin)
        return f'AgB-{hashlib.sha256(stdin.encode()).hexdigest()}\n'

    def held(self) -> dict[str, str]:
        """The ciphertext the stack file holds of each data key of the connectors' value."""
        return {found.key: found.value for found in sealing.committed_ciphertexts(self.directory)}

    @property
    def sealer(self) -> sealing.Sealer:
        def open_stack(name: str) -> pulumi_config.Stack:
            environment = pulumi_config.BackendEnvironment(passphrase=lambda: 'the-stack-passphrase')
            return pulumi_config.Stack(name=name, directory=self.directory, environment=environment, run=self.pulumi)

        return sealing.Sealer(open_stack=open_stack, run=self.kubeseal)

    def generate(self, *, only: str | None = None) -> dict[str, str]:
        """`generate` at a terminal; the secret shown there, by the identifier shown beside it."""
        terminal = Terminal()
        drawn = connectors.generate(sealer=self.sealer, directory=self.directory, terminal=terminal, only=only)
        shown = re.findall(
            r'server address +(\S+)\n +client identifier +(\S+)\n +client secret +(\S+)\n', terminal.getvalue()
        )
        assert [(server, name) for server, name, _ in shown] == [(_server_of(name), name) for name in drawn]
        pairs = [(name, secret) for _, name, secret in shown]
        assert [name for name, secret in pairs if terminal.getvalue().count(secret) != 1] == []
        return dict(pairs)


@pytest.fixture
def iterations() -> int:
    """How many iterations a digest is made with: far fewer than `connectors` spends a tenth of a second on, for each."""
    return 1000


@pytest.fixture
def connector_checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, iterations: int) -> ConnectorCheckout:
    monkeypatch.setattr(connectors, 'digest', functools.partial(connectors.digest, iterations=iterations))
    _ = (tmp_path / 'Pulumi.yaml').write_text(json.dumps({'name': 'a-project'}))
    return ConnectorCheckout(tmp_path)


def _digests(secret: str, digest: str) -> bool:
    """Whether `digest` is `secret`'s, by the salt and the iterations it names."""
    _, _, iterations, salt, _ = digest.split('$')
    padded = salt.replace('.', '+') + '=' * (-len(salt) % 4)
    return connectors.digest(secret, salt=base64.b64decode(padded), iterations=int(iterations)) == digest


def test_a_connectors_secret_is_shown_once_at_the_terminal_and_reaches_nothing_else(
    connector_checkout: ConnectorCheckout, caplog: pytest.LogCaptureFixture, capfd: pytest.CaptureFixture[str]
) -> None:
    """What `kubeseal` seals is the digest of the secret beside the same identifier, so the portal checks what was pasted."""
    caplog.set_level(logging.DEBUG)

    shown = connector_checkout.generate()

    assert list(shown) == CONNECTOR_NAMES
    assert len(set(shown.values())) == len(shown)
    assert list(connector_checkout.held()) == [f'{name}-digest' for name in CONNECTOR_NAMES]
    for secret, digest in zip(shown.values(), connector_checkout.sealed, strict=True):
        assert _digests(secret, digest)
    # `generate` above holds each secret to one appearance on the terminal.
    # Everything else a run writes to is read here.
    elsewhere = [
        *connector_checkout.handed,
        caplog.text,
        *capfd.readouterr(),
        *(path.read_text() for path in connector_checkout.directory.rglob('*') if path.is_file()),
    ]
    assert connector_checkout.handed
    assert [secret for secret in shown.values() if any(secret in text for text in elsewhere)] == []


def test_a_connectors_secret_is_not_drawn_where_standard_output_is_no_terminal(
    connector_checkout: ConnectorCheckout,
) -> None:
    """A pipe or a file would keep a copy nothing accounts for, so nothing is drawn, sealed or asked of a stack."""
    piped = io.StringIO()

    with pytest.raises(pulumi_config.SlotRefused, match='no terminal'):
        _ = connectors.generate(
            sealer=connector_checkout.sealer, directory=connector_checkout.directory, terminal=piped
        )

    assert piped.getvalue() == ''
    assert connector_checkout.handed == []


def test_a_second_run_draws_what_is_missing_and_never_replaces_a_drawn_secret(
    connector_checkout: ConnectorCheckout,
) -> None:
    named = CONNECTOR_NAMES[1]
    first = connector_checkout.generate(only=named)
    held = connector_checkout.held()

    rest = connector_checkout.generate()

    assert list(first) == [named]
    assert list(rest) == [name for name in CONNECTOR_NAMES if name != named]
    assert connector_checkout.held()[f'{named}-digest'] == held[f'{named}-digest']

    # With every one drawn, a run is refused before it reaches a stack, and
    # names the one way there is to replace a secret.
    held, handed = connector_checkout.held(), len(connector_checkout.handed)
    with pytest.raises(pulumi_config.SlotRefused) as refused:
        _ = connector_checkout.generate()
    ((leaf, args),) = named_commands(str(refused.value))
    assert leaf == ('derived', connectors.ROW, 'generate')
    assert args['only'] in CONNECTOR_NAMES
    assert (connector_checkout.held(), len(connector_checkout.handed)) == (held, handed)


def test_a_connector_named_is_drawn_again_with_a_warning_and_the_others_are_left(
    connector_checkout: ConnectorCheckout, caplog: pytest.LogCaptureFixture
) -> None:
    """One command draws a first secret and replaces one in service, so the run says when it is the second."""
    named = CONNECTOR_NAMES[0]
    replaces = f'{named} has a secret drawn already'
    before = connector_checkout.generate(only=named)
    assert replaces not in caplog.text
    _ = connector_checkout.generate()
    held = connector_checkout.held()

    again = connector_checkout.generate(only=named)

    assert list(again) == [named]
    assert again[named] != before[named]
    assert {key for key, value in connector_checkout.held().items() if held[key] != value} == {f'{named}-digest'}
    assert replaces in caplog.text


def test_no_secret_is_drawn_for_a_stack_that_does_not_exist(
    connector_checkout: ConnectorCheckout, monkeypatch: pytest.MonkeyPatch
) -> None:
    connector_checkout.exists = False
    terminal = Terminal()

    with pytest.raises(pulumi_config.SlotRefused, match='does not exist'):
        _ = connectors.generate(
            sealer=connector_checkout.sealer, directory=connector_checkout.directory, terminal=terminal
        )
    # The address is not asked for either.
    monkeypatch.setattr('getpass.getpass', _unasked)
    with pytest.raises(pulumi_config.SlotRefused, match='does not exist'):
        connectors.record_redirect(SEALED_REDIRECT_NAMES[0], sealer=connector_checkout.sealer)

    assert terminal.getvalue() == ''
    assert connector_checkout.sealed == []


def _unasked(prompt: str = '') -> str:
    raise AssertionError(f'asked for a value: {prompt}')


def test_a_redirect_address_is_sealed_beside_the_digests_and_a_run_that_lacks_it_names_its_command(
    connector_checkout: ConnectorCheckout, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    _ = connector_checkout.generate()
    named = named_commands(caplog.text)
    assert {leaf for leaf, _ in named} == {('derived', connectors.ROW, 'record-redirect')}
    assert [args['connector'] for _, args in named] == SEALED_REDIRECT_NAMES
    held = connector_checkout.held()
    monkeypatch.setattr('getpass.getpass', lambda _prompt='': f' {SEALED_REDIRECT}\n')

    for name in SEALED_REDIRECT_NAMES:
        connectors.record_redirect(name, sealer=connector_checkout.sealer)
        assert connector_checkout.sealed[-1] == SEALED_REDIRECT
    # The command it prints names this cluster's kubeconfig: a workstation's
    # default may be another cluster's.
    assert f'--kubeconfig {lib_workstation.kubeconfig()} ' in caplog.text

    after = connector_checkout.held()
    assert {key: value for key, value in after.items() if key in held} == held
    assert set(after) - set(held) == {f'{name}-redirect' for name in SEALED_REDIRECT_NAMES}
    assert set(after) == set(conventions.sealed.CONNECTOR_SECRETS.keys)
    caplog.clear()
    _ = connector_checkout.generate(only=SEALED_REDIRECT_NAMES[0])
    assert named_commands(caplog.text) == []


def test_a_redirect_address_is_taken_out_of_the_request_that_starts_the_sign_in(
    connector_checkout: ConnectorCheckout, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What is sealed is what the portal compares the next request's address with, so it is the decoded one, whole."""
    name = SEALED_REDIRECT_NAMES[0]
    redirect = f'{SEALED_REDIRECT}?a=b&c=d%2Fe'
    monkeypatch.setattr('getpass.getpass', lambda _prompt='': _sign_in(redirect, client=name))

    connectors.record_redirect(name, sealer=connector_checkout.sealer)

    assert connector_checkout.sealed == [redirect]


def test_a_redirect_request_as_long_as_a_line_of_the_terminal_is_taken_from_a_file_alone(
    connector_checkout: ConnectorCheckout, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A terminal cuts a longer line, and shows nothing of it; what is left can still end in a whole address."""
    name = SEALED_REDIRECT_NAMES[0]
    short = _sign_in(SEALED_REDIRECT, client=name)
    request = short + 'x' * (connectors.TERMINAL_LINE - len(short))
    monkeypatch.setattr('getpass.getpass', lambda _prompt='': request)
    given = tmp_path / 'request'
    _ = given.write_text(f'{request}\n')

    with pytest.raises(pulumi_config.SlotRefused, match=connectors.REDIRECT.flag):
        connectors.record_redirect(name, sealer=connector_checkout.sealer)
    assert connector_checkout.sealed == []

    connectors.record_redirect(name, sealer=connector_checkout.sealer, given=str(given))
    assert connector_checkout.sealed == [SEALED_REDIRECT]


@pytest.mark.parametrize(
    'address',
    [
        'https%3A%2F%2Fvendor.example%2Fr%2Fan-identifier',
        'https://photos.unlimited-code.works/an-identifier',
        f"{SEALED_REDIRECT}'",
        _sign_in(SEALED_REDIRECT, client=SEALED_REDIRECT_NAMES[0]).replace(PORTAL, 'https://vendor.example'),
        _sign_in(SEALED_REDIRECT, client=SEALED_REDIRECT_NAMES[0]).replace(connectors.AUTHORIZATION, '/consent/x'),
        _sign_in(client=SEALED_REDIRECT_NAMES[0]) + '&hint=an-identifier',
        _sign_in(SEALED_REDIRECT, f'{SEALED_REDIRECT}-2', client=SEALED_REDIRECT_NAMES[0]),
        _sign_in(SEALED_REDIRECT, client='nonesuch'),
        _sign_in('https://photos.unlimited-code.works/an-identifier', client=SEALED_REDIRECT_NAMES[0]),
    ],
    ids=[
        'still-encoded',
        'in-a-zone-of-the-installation',
        'ending-in-a-quotation-mark',
        'a-request-at-another-host',
        'a-request-at-another-path-of-the-portal',
        'a-request-with-none',
        'a-request-with-two',
        'a-request-of-another-connector',
        'a-request-with-one-in-a-zone-of-the-installation',
    ],
)
def test_a_value_that_is_no_redirect_address_is_refused_and_not_quoted(
    connector_checkout: ConnectorCheckout, tmp_path: Path, caplog: pytest.LogCaptureFixture, address: str
) -> None:
    """The address names the operator's connector, and a run's log is pasted where this repository is read."""
    caplog.set_level(logging.DEBUG)
    given = tmp_path / 'address'
    _ = given.write_text(f'{address}\n')

    with pytest.raises(pulumi_config.SlotRefused) as refused:
        connectors.record_redirect(SEALED_REDIRECT_NAMES[0], sealer=connector_checkout.sealer, given=str(given))

    assert 'an-identifier' not in f'{refused.value}{caplog.text}'
    assert connector_checkout.sealed == []


@pytest.mark.parametrize(
    'name', [next(name for name in CONNECTOR_NAMES if name not in SEALED_REDIRECT_NAMES), 'nonesuch']
)
def test_a_connector_with_no_sealed_redirect_takes_none(connector_checkout: ConnectorCheckout, name: str) -> None:
    with pytest.raises(pulumi_config.SlotRefused, match=SEALED_REDIRECT_NAMES[0]):
        connectors.record_redirect(name, sealer=connector_checkout.sealer, given='-')

    assert connector_checkout.handed == []


@pytest.mark.parametrize('iterations', [connectors.ITERATIONS])
def test_the_pinned_authelia_accepts_the_digest_of_the_secret_that_was_shown(
    connector_checkout: ConnectorCheckout,
) -> None:
    """The portal reads the digest out of its configuration, and this is the program that will, at the iterations it will meet."""
    require_podman('the digest is read by the pinned Authelia')
    ((_, secret),) = connector_checkout.generate(only=CONNECTOR_NAMES[0]).items()
    (digest,) = connector_checkout.sealed

    assert _authelia_validates(secret, digest) == 'The password matches the digest.'
    assert _authelia_validates(f'{secret}x', digest) == 'The password does not match the digest.'


def _authelia_validates(secret: str, digest: str) -> str:
    """What the pinned Authelia says of `digest` as `secret`'s, in a container with no network."""
    name = f'kluster-test-connector-digest-{uuid.uuid4().hex[:12]}'
    image = pulled(pinned('authelia'))
    with process_sessions.removing(name, timeout=COMMAND_TIMEOUT):
        done = process_sessions.run(
            [
                'podman',
                'run',
                '--rm',
                f'--timeout={CONTAINER_TIMEOUT}',
                f'--label={CONNECTOR_LABEL}',
                process_sessions.LOG_TO_FILE,
                f'--name={name}',
                '--network=none',
                '--entrypoint=authelia',
                image,
                'crypto',
                'hash',
                'validate',
                f'--password={secret}',
                '--',
                digest,
            ],
            timeout=COMMAND_TIMEOUT * 2,
        )
    assert done.returncode == 0, done.stderr.decode()
    return done.stdout.decode().strip()
