"""A zone and everything declared in it, and the one conversion of a record into Cloudflare's.

This module is the only place that knows Cloudflare's resource shapes:
everywhere else a record is a `record.Record`, which `dns_record` declares as
a `cloudflare.DnsRecord` in a zone, so adding a record is a data change and a
provider upgrade is one file's problem.

Two per-zone hygiene resources come with every zone rather than being
opted into: DNSSEC, and the CAA records the census carries. Both are cheap,
both are invisible until they are needed, and a zone that quietly lacks
them is exactly the zone nobody notices.
"""

from __future__ import annotations

from collections.abc import Iterable

import pulumi
import pulumi_cloudflare as cloudflare

from kluster import conventions
from kluster.components.dns.record import Record
from putils import Component

__all__ = ('ManagedZone', 'dns_record')


class ManagedZone(Component, pulumi_type='kluster:dns:ManagedZone'):
    """One Cloudflare zone, its DNSSEC state, and its records.

    The identifier that the zone's resource has is held to its row's, which is
    what every other stack declares a record against: where the two differ, the
    run stops, and nothing is declared in the zone (`_held_to`). A run that
    refreshes is what sees a zone made again outside the program.
    """

    def __init__(
        self,
        name: str,
        *,
        zone: conventions.Zone,
        account_id: pulumi.Input[str],
        records: Iterable[Record],
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        super().__init__(name, opts=opts)
        self.zone_name = zone.name

        self.zone = cloudflare.Zone(
            name,
            account=cloudflare.ZoneAccountArgs(id=account_id),
            name=zone.name,
            type='full',
            opts=self.child_opts(
                # The zone is the registrar-facing object: destroying it
                # would take the delegation with it, and every record below.
                protect=True,
                # An account holds one zone per name and Cloudflare refuses a
                # second, so a replacement created before the delete would
                # fail.
                delete_before_replace=True,
            ),
        )

        zone_id = self.zone.id.apply(lambda given: _held_to(zone, given))

        self.dnssec = cloudflare.ZoneDnssec(
            f'{name}-dnssec',
            zone_id=zone_id,
            status='active',
            # One DNSSEC state per zone, which a create enables where it stands
            # and a delete disables: created before the delete, a replacement
            # would end with DNSSEC off under a state that records it active.
            # Deleted first, it is still off from the delete to the create,
            # which a DS at the parent makes the outage declarative/dns.md
            # §1.3 describes, so a replacement of this resource starts with
            # that section's DS removal.
            opts=self.child_opts(delete_before_replace=True),
        )

        self.records: dict[str, cloudflare.DnsRecord] = {}
        for record in records:
            key = record.resource_key
            if key in self.records:
                raise ValueError(f'{zone.name}: two records share the state key {key!r}; give one an explicit key')
            self.records[key] = dns_record(
                f'{name}-{key}', record, zone=zone.name, zone_id=zone_id, opts=self.child_opts()
            )

        self.register_outputs({'zone_id': zone_id})


def _held_to(zone: conventions.Zone, given: str) -> str:
    """`given`, the identifier Cloudflare gave `zone`; refused where the zone's row has another, and printed where it has none."""
    if zone.identifier is None:
        pulumi.log.warn(f'record the identifier of {zone.name} in its row of `conventions.ZONES`: {given}')
    elif zone.identifier != given:
        raise ValueError(
            f'Cloudflare identifies {zone.name} as {given}, and its row of `conventions.ZONES` has '
            f'{zone.identifier}, against which other stacks declare their records: record there the one Cloudflare gave'
        )
    return given


def dns_record(
    resource_name: str,
    record: Record,
    *,
    zone: str,
    zone_id: pulumi.Input[str],
    opts: pulumi.ResourceOptions | None = None,
) -> cloudflare.DnsRecord:
    """`record` in `zone`, whose Cloudflare identifier is `zone_id`, as Cloudflare's resource.

    The record's DNS fields and its comment go across, an empty comment as
    none, and `unproxied` only as the `proxied` it derives; `key` names
    nothing here, since the resource's name is the caller's. The record is
    deleted before its replacement is created: Cloudflare refuses a record
    identical to one the zone holds, so a replacement that keeps the
    record's content, created first, would fail.
    """
    return cloudflare.DnsRecord(
        resource_name,
        zone_id=zone_id,
        name=record.fqdn(zone),
        type=record.type,
        content=record.content,
        data=_data(record),
        ttl=record.ttl,
        proxied=record.proxied,
        priority=record.priority,
        comment=record.comment or None,
        opts=pulumi.ResourceOptions.merge(opts, pulumi.ResourceOptions(delete_before_replace=True)),
    )


def _data(record: Record) -> cloudflare.DnsRecordDataArgs | None:
    """The structured payload, for the record type that needs one."""
    if record.data is None:
        return None
    fields = record.data
    match record.type:
        case 'CAA':
            return cloudflare.DnsRecordDataArgs(
                flags=int(fields['flags']),
                tag=str(fields['tag']),
                value=str(fields['value']),
            )
        case _:
            raise ValueError(f'{record.type} records carry content, not data')
