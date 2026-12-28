"""The dns program against a `physical` stack that does not hand it a usable address.

The fronts' addresses, and the hosts', are what this stack reads across a
StackReference. A
`physical` stack that exists and has never been applied, as a fresh
installation's is before its first `up`, publishes nothing, and what a
StackReference reads back in place of an address is then not an address --
`None` for an output that is absent, an unknown in a preview of a `physical` a
targeted apply left holding Pulumi's unknown sentinel, `None` for that
sentinel in an update, `{}` for a secret the reader cannot decrypt
(framework/pulumi.md §1.4, §3.1) -- and a record's content is whatever the
program hands on. So each of them is refused by name, in a preview as
in an update, and no record is ever declared with one as its content: neither
an `up` against such a `physical` nor a preview read as the plan publishes
`None` as an address.

The ZeroTier host block and the rest of the census are here for the opposite
reason: they reach across nothing at all, so an unusable `physical` costs them
nothing, and this is where that is held.

Every run is under the parent backstop `kluster.main` installs, so a resource a
component leaves unparented fails it here as it would fail `pulumi preview`.
"""

import ipaddress
from collections import Counter
from typing import Any

import invented_hosts
import pulumi
import pytest
import pytest_asyncio
from mock_monitor import Recorder, declaring, run_under_backstop, the_run_failed_with_each
from pulumi.output import UNKNOWN
from referenced_stack import reading_back

from kluster import conventions
from kluster.components.dns.base import overlay_label
from kluster.lib.stack_addresses import Family, UnusableAddressOutput, usable_address, usable_addresses

RECORD = 'cloudflare:index/dnsRecord:DnsRecord'

#: The address records' types, by the IP version their content must be.
FAMILIES = {'A': 4, 'AAAA': 6}

OUTPUTS = conventions.PHYSICAL_OUTPUTS

#: Every output the fronts' and the hosts' records read, with the family its
#: record needs, and what `physical` could publish under it: an address of that
#: family, or one for each host.
ANCHOR_OUTPUTS: dict[str, tuple[Family, str | dict[str, str]]] = {
    OUTPUTS.cluster_endpoint: (4, '203.0.113.10'),
    OUTPUTS.cluster_endpoint_v6: (6, '2001:db8::10'),
    OUTPUTS.worker_gua: (6, '2001:db8:70::10'),
    OUTPUTS.host_guas: (6, invented_hosts.GUAS),
}

#: The fronts' and the hosts' records, by logical name, each with the output its address is read from.
ANCHOR_RECORDS = {
    f'{conventions.ZONE_PRIMARY}-{conventions.FRONT_CLUSTER.label}-a': OUTPUTS.cluster_endpoint,
    f'{conventions.ZONE_PRIMARY}-{conventions.FRONT_CLUSTER.label}-aaaa': OUTPUTS.cluster_endpoint_v6,
    f'{conventions.FRONT_HOME.zone}-{conventions.FRONT_HOME.label}-aaaa': OUTPUTS.worker_gua,
    **{f'{conventions.ZONE_SHORT}-{host.zone_label}-aaaa': OUTPUTS.host_guas for host in invented_hosts.SSH_HOSTS},
}

#: What a StackReference can read back in place of an IPv4 address: the value,
#: and whether a preview or an update is where it is read back. The string
#: values carry a marker the refusal must not quote.
UNUSABLE: dict[str, tuple[object, bool]] = {
    # An output `physical` has not published, and in an update the sentinel a
    # targeted apply wrote, plain or encrypted.
    'absent': (None, False),
    # Every output of a `physical` holding the sentinel anywhere, previewed.
    'unknown': (UNKNOWN, True),
    # A secret the reader cannot decrypt, elided by the engine.
    'elided-secret': ({}, False),
    'empty': ('', False),
    'hostname': ('marker.example', False),
    'not-a-string': ([], False),
}


#: What `usable_address` and `usable_addresses` refuse with: a mapping's refusal
#: has readers outside a declaration, and a type of its own for them.
REFUSALS = (ValueError, UnusableAddressOutput)


def refusal(output: str, value: object) -> str:
    """What the address read says of `value` read as `output`, for the family its record needs."""
    family, published = ANCHOR_OUTPUTS[output]
    with pytest.raises(REFUSALS) as refused:
        if isinstance(published, dict):
            _ = usable_addresses(output, family, value)
        else:
            _ = usable_address(output, family, value)
    return str(refused.value)


class Physical(Recorder):
    """A `physical` whose stack exists and publishes `published`."""

    def __init__(self, published: dict[str, Any]) -> None:
        super().__init__()
        self.published = published

    def computed(self, args: pulumi.runtime.MockResourceArgs) -> dict[str, Any]:
        if args.typ == 'pulumi:pulumi:StackReference':
            return {'outputs': self.published}
        return {}


class Run:
    """One run of the program: what it registered, and the refusals that stopped it, if any did."""

    def __init__(self, monitor: Physical, refused: Exception | None) -> None:
        self.monitor = monitor
        #: The refusal that surfaced first, which is the one the program raises.
        self.refused = refused
        #: Every other refusal the run met, each failing a record's registration.
        self.also_refused: list[Exception] = []

    def records(self) -> dict[str, dict[str, Any]]:
        return self.monitor.by_name(RECORD)


async def declare(published: dict[str, Any], *, preview: bool) -> Run:
    """The whole program against `published`, the refusal caught and every registration settled.

    The refusal fails one record's registration, and `declaring` raises it
    only once the rest have settled, so a case reading the recorder reads the
    whole run rather than whatever had landed by then.
    """
    from kluster.stacks import dns

    pulumi.runtime.set_all_config({f'kluster:{conventions.CLOUDFLARE_API_TOKEN}': 'a-zones-token'})
    monitor = await run_under_backstop(Physical(published), stack='dns', preview=preview)
    refused = None
    try:
        async with declaring():
            with invented_hosts.standing_in():
                await dns.main()
    except REFUSALS as error:
        refused = error
    return Run(monitor, refused)


async def declare_reading(output: str, value: object, *, preview: bool) -> Run:
    """The program against a `physical` whose `output` reads back as `value`, every other as an address."""
    published = {name: address for name, (_, address) in ANCHOR_OUTPUTS.items()}
    with reading_back({output: value}):
        return await declare(published, preview=preview)


def non_addresses(run: Run) -> dict[str, object]:
    """Every address record the run declared whose content is not an address of its type's family."""
    found: dict[str, object] = {}
    for name, inputs in run.records().items():
        family = FAMILIES.get(inputs['type'])
        if family is None:
            continue
        content: object = inputs.get('content')
        if isinstance(content, str):
            try:
                if ipaddress.ip_address(content).version == family:
                    continue
            except ValueError:
                pass
        found[name] = content
    return found


@pytest_asyncio.fixture(scope='module', loop_scope='module', params=[True, False], ids=['preview', 'update'])
async def unapplied(request: pytest.FixtureRequest) -> Run:
    """The program against a `physical` that has never been applied: its stack publishes nothing.

    Every output reads as absent then, and each is refused on its own:
    `declare` catches the refusal that surfaces first, and the others are
    received here, onto the run.
    """
    preview: bool = request.param
    run = await declare({}, preview=preview)
    run.also_refused = await the_run_failed_with_each(Exception)
    return run


def test_an_unapplied_physical_stops_the_run_at_every_output_by_name(unapplied: Run) -> None:
    """Each output is refused once, as the address read refuses an absent one under its name and family.

    Which refusal surfaces first is the order the reads resolve in, so the
    case asks for every output among all of them rather than for a particular
    one first.
    """
    assert unapplied.refused is not None
    refusals = [str(refused) for refused in (unapplied.refused, *unapplied.also_refused)]
    assert Counter(refusals) == Counter(refusal(output, None) for output in ANCHOR_OUTPUTS)


def test_no_record_is_declared_with_content_that_is_not_an_address(unapplied: Run) -> None:
    """`str(None)` is `"None"`, and that is the record content a stringified absence would carry."""
    assert non_addresses(unapplied) == {}
    assert set(ANCHOR_RECORDS).isdisjoint(unapplied.records())


def test_the_overlay_block_is_the_whole_roster_and_waits_on_no_other_stack(unapplied: Run) -> None:
    """The `*.zt` block and non-ssh host overlay records are decided by code, names and addresses alike.

    The roster and host table cross as modules and carry both halves of every
    entry, so an unapplied `physical` costs them nothing — neither their shape
    nor their contents. A program that read the members out of the stack
    reference instead could declare nothing at all here.
    """
    records = unapplied.records()

    for entry in conventions.overlay.ROSTER:
        name = f'{conventions.ZONE_PRIMARY}-{overlay_label(entry.name)}.{conventions.OVERLAY_LABEL}-a'
        assert records[name]['content'] == str(entry.address), entry.name
    for host in invented_hosts.OVERLAY_ONLY_HOSTS:
        name = f'{conventions.ZONE_SHORT}-{host.zone_label}-a'
        assert records[name]['content'] == str(host.overlay.address), host.label


def test_the_rest_of_the_census_is_declared_too(unapplied: Run) -> None:
    # The base records are literals: nothing about them should have been held
    # up by the one part of the program that reads another stack.
    names = set(unapplied.records())

    assert all(any(name.startswith(f'{zone}-') for name in names) for zone in conventions.ALL_ZONES)


@pytest.mark.parametrize('found', UNUSABLE)
@pytest.mark.asyncio
async def test_an_output_that_is_not_an_address_stops_the_run_by_name(found: str) -> None:
    """Each thing a StackReference can read back in place of an address is refused, and never quoted.

    Every other output reads back as an address, so the refusal is the one
    output's and the records that carry the others are declared.
    """
    value, preview = UNUSABLE[found]
    output = OUTPUTS.cluster_endpoint

    run = await declare_reading(output, value, preview=preview)

    assert run.refused is not None
    assert str(run.refused) == refusal(output, value)
    if isinstance(value, str) and value:
        assert value not in str(run.refused)
    assert non_addresses(run) == {}
    declared = {name for name, read in ANCHOR_RECORDS.items() if read != output}
    assert set(ANCHOR_RECORDS) & set(run.records()) == declared


@pytest.mark.parametrize('output', ANCHOR_OUTPUTS)
@pytest.mark.asyncio
async def test_each_output_takes_only_its_records_family(output: str) -> None:
    """An address of the other family is refused under the output's own name.

    An A record cannot carry an IPv6 address nor an AAAA an IPv4 one, so the
    family is part of what the read checks, per output.
    """
    family, published = ANCHOR_OUTPUTS[output]
    other = '2001:db8::7' if family == 4 else '198.51.100.7'
    value = dict.fromkeys(published, other) if isinstance(published, dict) else other

    run = await declare_reading(output, value, preview=True)

    assert run.refused is not None
    assert str(run.refused) == refusal(output, value)
    assert other not in str(run.refused)
    assert non_addresses(run) == {}


@pytest.mark.asyncio
async def test_a_host_physical_has_published_no_address_for_stops_the_run_by_its_name() -> None:
    """A row of the host table reaches this stack ahead of the `physical` run that publishes its address."""
    host, *others = invented_hosts.SSH_HOSTS

    run = await declare_reading(
        OUTPUTS.host_guas, {other.label: invented_hosts.GUAS[other.label] for other in others}, preview=True
    )

    assert run.refused is not None
    assert repr(host.label) in str(run.refused)
    assert non_addresses(run) == {}
