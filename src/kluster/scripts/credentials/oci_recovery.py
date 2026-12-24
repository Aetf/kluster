"""The OCI calls a recovery procedure makes outside the program, signed as `physical`'s own user.

A runbook that takes a step the program must not take -- the termination of
operations.md §3.5 step 3, which a `destroy` cannot make without reaching the
reserved IP -- or that reads what the cloud holds against what state says
makes these calls through `credentials derived oci-physical <verb>`, each over
OCIDs but the last:

-   `terminate` instances with their boot volumes: ask for every termination,
    then for each instance wait for the work request OCI answered with to end,
    and read the instance and its boot volume until both are `TERMINATED`;
-   `read` the state of an instance (with its shape), a public IP, a block
    volume or a boot volume, the kind told by the OCID's own resource type;
-   `detach` a block volume from the instance it is attached to, and wait for
    the attachment to read `DETACHED`;
-   `capacity`, what each availability domain of the region answers for an
    instance of the size the program declares (operations.md §3.4).

**The credential is `physical`'s.** The user and the private key are read out
of that stack's configuration, where `credentials derived oci-physical mint`
writes them, with `physical`'s own passphrase from its workstation slot
(credentials.md §4.4), the one a run of `pulumi` by hand names. So the calls
can reach what the stack declares and nothing else: the key administers one
compartment, and in the tenancy, whose root is a capacity report's compartment,
it holds the families `oci_iam.TENANCY_POLICIES` names. The key goes to the SDK in memory (`oci_iam.signing_config`),
reaches no file, and is in no line this module logs or prints, nor in the
repr of what holds it.

Every call is announced before it is made, and every wait says what it waits
for and how long it may take. A failure is never passed over: a service error
is refused with its status, code, message and request id, and a work request
that ends anywhere but `SUCCEEDED` is refused with its status and every error
OCI recorded on it.
"""

# The OCI SDK is generated and ships no type information; this module is a
# second piece of its untyped surface beside `oci_iam`, and everything it
# exports is annotated.
# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false
# pyright: reportUnknownVariableType=false, reportUnknownArgumentType=false
# pyright: reportUnknownLambdaType=false

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any

import oci

from kluster.lib import Refused, stack_environment
from kluster.lib.secret import Secret

from ... import conventions
from . import derived, lifecycle, oci_iam, pulumi_config, workstation
from .masters import CredentialRejected

log = logging.getLogger(__name__)

#: The shape of every control plane, which a capacity report asks about.
SHAPE = 'VM.Standard.A1.Flex'

#: Appended to the SDK's own `User-Agent`, which names the SDK and its version:
#: a fixed string, so a request from here is told apart in an audit log by
#: what sent it and by nothing about who ran it.
USER_AGENT = 'kluster-credentials'

#: How long a termination's work request may take before the wait gives up.
#: OCI's own terminations of an A1 instance take a few minutes; the bound is a
#: stop rather than an expectation, and the CLI's own default.
TERMINATE_SECONDS = 1200
#: How long a detach's work request, or a resource's state after a work
#: request, may take before the wait gives up.
SETTLE_SECONDS = 600
#: The longest pause between two polls. The SDK's waiter starts at a second and
#: doubles up to this, so a short operation is seen ending promptly and a long
#: one is not polled every second.
POLL_SECONDS = 15

TERMINATING = 'TERMINATING'
TERMINATED = 'TERMINATED'
DETACHED = 'DETACHED'
SUCCEEDED = 'SUCCEEDED'
#: The statuses a work request ends in.
WORK_REQUEST_ENDED = (SUCCEEDED, 'FAILED', 'CANCELED')
#: The attachment states in which a volume is on an instance, or going onto one.
ATTACHING_OR_ATTACHED = frozenset({'ATTACHING', 'ATTACHED'})


class OciRefused(Refused):
    """A call OCI refused, a work request that did not succeed, or a state other than the one a step ends in."""


@dataclass(frozen=True)
class Reading:
    """One resource as OCI reports it: the line a runbook's reading is taken from."""

    kind: str
    ocid: str
    #: The display name, or `-` for a resource OCI no longer answers for.
    name: str
    #: The lifecycle state, or `absent` where OCI answers that it holds no such resource.
    state: str
    #: What else the reading carries, as `key=value` words.
    details: tuple[str, ...] = ()

    def line(self) -> str:
        return ' '.join((self.kind, self.name, self.ocid, self.state, *self.details))


@dataclass(frozen=True)
class Session:
    """The SDK clients every verb uses, signing as one API key."""

    compute: Annotated[Any, Secret] = field(repr=False, compare=False)
    blockstorage: Annotated[Any, Secret] = field(repr=False, compare=False)
    network: Annotated[Any, Secret] = field(repr=False, compare=False)
    work_requests: Annotated[Any, Secret] = field(repr=False, compare=False)
    identity: Annotated[Any, Secret] = field(repr=False, compare=False)

    @classmethod
    def open(cls, key: oci_iam.ApiKey, *, endpoint: str | None = None) -> Session:
        """Clients for `key`, in this installation's region.

        `endpoint` addresses every service at one URL in place of the region's,
        which is how a test serves them; the services share a version prefix,
        so one server answers them all.
        """
        config = oci_iam.signing_config(key.tenancy, key.user, key.private_key)
        config['additional_user_agent'] = USER_AGENT
        kwargs: dict[str, Any] = {'retry_strategy': oci.retry.DEFAULT_RETRY_STRATEGY}
        if endpoint is not None:
            kwargs['service_endpoint'] = endpoint
        return cls(
            compute=oci.core.ComputeClient(config, **kwargs),
            blockstorage=oci.core.BlockstorageClient(config, **kwargs),
            network=oci.core.VirtualNetworkClient(config, **kwargs),
            work_requests=oci.work_requests.WorkRequestClient(config, **kwargs),
            identity=oci.identity.IdentityClient(config, **kwargs),
        )


def physical_stack(bundle_dir: Path) -> pulumi_config.Stack:
    """`physical`'s configuration, opened with its passphrase from the workstation slot and no kit.

    The backend is the one the client bundle in `bundle_dir` names
    (`lifecycle.backend`); without one the read is refused before `pulumi`
    starts (`pulumi_config.Stack.require_backend`).
    """
    url, no_backend = lifecycle.backend(bundle_dir)
    return pulumi_config.Stack(
        name=pulumi_config.PHYSICAL,
        directory=pulumi_config.project_dir(),
        environment=pulumi_config.BackendEnvironment(
            url=url, no_backend=no_backend, bundle_dir=bundle_dir, physical=slot_passphrase
        ),
    )


def slot_passphrase() -> str:
    """`physical`'s passphrase from its workstation slot, refused with the command that fills a slot holding none."""
    found = workstation.physical_passphrase()
    if found is None:
        raise stack_environment.EnvironmentRefused(
            f'{workstation.physical_passphrase_path()} holds no passphrase: '
            f'`credentials derived {stack_environment.PHYSICAL_PASSPHRASE_ROW} recover` writes it, '
            'on a machine that holds the kit'
        )
    return found


def physical_key(stack: pulumi_config.Stack) -> oci_iam.ApiKey:
    """`physical`'s user and private key, read out of the stack's configuration.

    The tenancy is `conventions`', which every mint holds its seed to, and the
    fingerprint is the key's own (`oci_iam.ApiKey`), so the stored copy of it
    is not read. A value the stack does not hold is `pulumi`'s refusal
    (`pulumi_config.SlotRefused`); a value that is no key is refused here,
    naming the key and the command that writes it, and not the value.
    """
    log.info('reading the OCI user and API key from the %s stack configuration', stack.name)
    user = stack.get(derived.OCI_USER_KEY)
    private_key = stack.get(derived.OCI_PRIVATE_KEY_KEY)
    remedy = f'`credentials derived {derived.OCI_PHYSICAL_ROW} mint` writes both'
    if not user or not private_key:
        raise OciRefused(
            f'the {stack.name} stack configuration holds no {derived.OCI_USER_KEY} or no '
            f'{derived.OCI_PRIVATE_KEY_KEY}: {remedy}'
        )
    key = oci_iam.ApiKey(tenancy=conventions.OCI_TENANCY.tenancy_ocid, user=user, private_key=private_key)
    try:
        fingerprint = key.fingerprint
    except ValueError as exc:
        raise OciRefused(
            f'the {derived.OCI_PRIVATE_KEY_KEY} in the {stack.name} stack configuration is not a PEM private key: '
            f'{remedy}'
        ) from exc
    log.info('signing as %s, key %s', key.user, fingerprint)
    return key


def open_session(stack: pulumi_config.Stack) -> Session:
    """The clients for `physical`'s key, read out of `stack`."""
    try:
        return Session.open(physical_key(stack))
    except CredentialRejected as exc:
        raise OciRefused(str(exc)) from exc


def _call[T](what: str, call: Callable[[], T]) -> T:
    """Make one SDK call, refusing whatever it raises with what it was for.

    A service error keeps everything OCI said; a network failure (`OSError`,
    which the SDK's transport errors are) and a wait that ran out keep their
    own text. `what` is the phrase the refusal opens with.
    """
    try:
        return call()
    except oci.exceptions.ServiceError as exc:
        raise OciRefused(f'{what}: {_why(exc)}') from exc
    except oci.exceptions.MaximumWaitTimeExceeded as exc:
        raise OciRefused(f'{what}: the wait ran out ({exc})') from exc
    except OSError as exc:
        raise OciRefused(f'{what}: {exc}') from exc


def _why(exc: oci.exceptions.ServiceError) -> str:
    return f'HTTP {exc.status} {exc.code or "-"}: {exc.message} (opc-request-id {exc.request_id or "-"})'


def _absent(exc: oci.exceptions.ServiceError) -> bool:
    """Whether OCI answered that it holds no such resource, which is a reading rather than a failure."""
    return exc.status == 404


def _progress(what: str) -> Callable[[int, Any], None]:
    """The waiter's callback, logging each poll that found the wait not over."""

    def report(checks: int, response: Any) -> None:
        data = response.data
        status = getattr(data, 'status', None) or getattr(data, 'lifecycle_state', None)
        done = getattr(data, 'percent_complete', None)
        log.info('%s: still %s%s (poll %d)', what, status, f', {done:g}% complete' if done is not None else '', checks)

    return report


def _settle(what: str, client: Any, response: Any, state: str, *, seconds: int) -> Any:
    """Wait for the resource `response` read to reach `state`, or to be gone; the last response, or None if gone."""
    log.info('waiting for %s to read %s (at most %ds)', what, state, seconds)
    found = _call(
        f'waiting for {what} to read {state}',
        lambda: oci.wait_until(
            client,
            response,
            'lifecycle_state',
            state,
            max_interval_seconds=POLL_SECONDS,
            max_wait_seconds=seconds,
            succeed_on_not_found=True,
            wait_callback=_progress(what),
        ),
    )
    return None if found is oci.waiter.WAIT_RESOURCE_NOT_FOUND else found


def _work_request(session: Session, what: str, accepted: Any, *, usually: str, seconds: int) -> None:
    """Wait for the work request OCI answered a call with to end, and refuse it unless it `SUCCEEDED`.

    The refusal carries every error OCI recorded on the work request.
    `accepted` is the call's response. Where OCI answered with no work
    request, the resource's state is the only thing to wait on, and this
    returns at once.
    """
    ocid = accepted.headers.get('opc-work-request-id')
    if ocid is None:
        log.warning('%s: OCI answered with no work request; its state is what is waited on', what)
        return
    log.info(
        '%s: waiting for work request %s to end, which usually takes %s (at most %ds)', what, ocid, usually, seconds
    )
    response: Any = _call(
        f'{what}: waiting for work request {ocid} to end',
        lambda: oci.wait_until(
            session.work_requests,
            session.work_requests.get_work_request(ocid),
            'status',
            WORK_REQUEST_ENDED,
            max_interval_seconds=POLL_SECONDS,
            max_wait_seconds=seconds,
            wait_callback=_progress(f'{what}: work request'),
        ),
    )
    ended = response.data
    if ended.status == SUCCEEDED:
        log.info('%s: work request %s %s', what, ocid, ended.status)
        return
    log.info('reading the errors work request %s recorded', ocid)
    errors = _call(
        f'{what}: work request {ocid} ended {ended.status}, and reading its errors',
        lambda: oci.pagination.list_call_get_all_results(session.work_requests.list_work_request_errors, ocid).data,
    )
    recorded = '; '.join(f'{error.code}: {error.message}' for error in errors) or 'no error recorded on it'
    raise OciRefused(f'{what}: work request {ocid} ended {ended.status}: {recorded}')


def _kind(ocid: str) -> str:
    """The resource type an OCID names: its second dotted field (`ocid1.<type>.<realm>...`)."""
    parts = ocid.split('.')
    return parts[1] if len(parts) > 3 and parts[0].startswith('ocid') else ''


def read(session: Session, ocid: str) -> list[Reading]:
    """The state of the instance, public IP, block volume or boot volume `ocid` names."""
    match _kind(ocid):
        case 'instance':
            return [_read_instance(session, ocid)]
        case 'publicip':
            return [_read_public_ip(session, ocid)]
        case 'volume':
            return [_read_volume(session, ocid)]
        case 'bootvolume':
            return [_read_boot_volume(session, ocid)]
        case kind:
            raise OciRefused(
                f'{ocid} names a {kind or "malformed"} resource; `read` takes an instance, a public IP, '
                'a volume or a boot volume'
            )


def _get(kind: str, ocid: str, call: Callable[[], Any]) -> Any:
    """One `get`, logged first; None where OCI holds no such resource."""
    log.info('reading %s %s', kind, ocid)
    try:
        return _call(f'reading {kind} {ocid}', call)
    except OciRefused as exc:
        if isinstance(exc.__cause__, oci.exceptions.ServiceError) and _absent(exc.__cause__):
            return None
        raise


def _read_instance(session: Session, ocid: str) -> Reading:
    found = _get('instance', ocid, lambda: session.compute.get_instance(ocid).data)
    if found is None:
        return Reading('instance', ocid, '-', 'absent')
    size = found.shape_config
    shape = (f'shape={found.shape}',)
    if size is not None:
        shape = (*shape, f'ocpus={size.ocpus:g}', f'memory-gb={size.memory_in_gbs:g}')
    return Reading('instance', ocid, found.display_name, found.lifecycle_state, shape)


def _read_public_ip(session: Session, ocid: str) -> Reading:
    found = _get('public IP', ocid, lambda: session.network.get_public_ip(ocid).data)
    if found is None:
        return Reading('public-ip', ocid, '-', 'absent')
    return Reading(
        'public-ip',
        ocid,
        found.display_name,
        found.lifecycle_state,
        (f'address={found.ip_address}', f'lifetime={found.lifetime}', f'assigned={found.assigned_entity_id or "-"}'),
    )


def _attachments(session: Session, volume: Any) -> list[Any]:
    """The attachments of `volume` that hold it on an instance, or are putting it on one."""
    log.info('listing the attachments of volume %s', volume.id)
    listed = _call(
        f'listing the attachments of volume {volume.id}',
        lambda: (
            oci.pagination.list_call_get_all_results(
                session.compute.list_volume_attachments, volume.compartment_id, volume_id=volume.id
            ).data
        ),
    )
    return [attachment for attachment in listed if attachment.lifecycle_state in ATTACHING_OR_ATTACHED]


def _read_volume(session: Session, ocid: str) -> Reading:
    found = _get('volume', ocid, lambda: session.blockstorage.get_volume(ocid).data)
    if found is None:
        return Reading('volume', ocid, '-', 'absent')
    on = ','.join(attachment.instance_id for attachment in _attachments(session, found)) or '-'
    return Reading('volume', ocid, found.display_name, found.lifecycle_state, (f'attached-to={on}',))


def _read_boot_volume(session: Session, ocid: str) -> Reading:
    found = _get('boot volume', ocid, lambda: session.blockstorage.get_boot_volume(ocid).data)
    if found is None:
        return Reading('boot-volume', ocid, '-', 'absent')
    return Reading('boot-volume', ocid, found.display_name, found.lifecycle_state)


@dataclass(frozen=True)
class _Found:
    """An instance as it read ahead of any termination, with the boot volumes attached to it then."""

    ocid: str
    name: str
    state: str
    boot_volumes: tuple[str, ...] = ()


def terminate(session: Session, ocids: Sequence[str]) -> Iterator[Reading]:
    """Terminate the instances `ocids` name with their boot volumes, and read each once it is gone.

    Every instance is read ahead of the first termination, and its boot volume
    found while it is still attached; an instance that cannot be read ends
    nothing. Every termination is then asked for before any is waited on, so
    the run takes the time of the slowest. An instance already `TERMINATING`
    is waited on and not asked again. One already `TERMINATED` is read and
    left; its boot volume is no longer attached to it, so no boot volume is
    read beside it. A boot volume that is found and that OCI holds no more
    reads `absent`.

    A termination that OCI refuses, whose work request ends anywhere but
    `SUCCEEDED`, or that is not read as gone in time leaves the others asked
    for and waited on. Once they are, it is refused, naming each instance that
    failed, why, and what is left of it.
    """
    found = [_find(session, ocid) for ocid in dict.fromkeys(ocids)]
    for each in found:
        if each.state == TERMINATED:
            log.info('%s is already %s; nothing to terminate', each.name, TERMINATED)
            yield Reading('instance', each.ocid, each.name, each.state)
    ending: list[tuple[_Found, Any]] = []
    failed: list[tuple[_Found, OciRefused]] = []
    for each in found:
        if each.state == TERMINATING:
            log.info('%s is already %s; it is waited on and not asked again', each.name, TERMINATING)
            ending.append((each, None))
        elif each.state != TERMINATED:
            try:
                ending.append((each, _ask_to_terminate(session, each)))
            except OciRefused as exc:
                log.error('%s', exc)
                failed.append((each, exc))
    standing = [each.name for each in found if each.state != TERMINATED]
    for each, accepted in ending:
        log.info('not read as gone yet: %s', ', '.join(standing))
        try:
            readings = _gone(session, each, accepted)
        except OciRefused as exc:
            log.error('%s', exc)
            failed.append((each, exc))
        else:
            standing.remove(each.name)
            yield from readings
    if failed:
        raise OciRefused('; '.join(f'{exc}; {_left(session, each)}' for each, exc in failed))


def _find(session: Session, ocid: str) -> _Found:
    if _kind(ocid) != 'instance':
        raise OciRefused(f'{ocid} names no instance; `terminate` takes an instance')
    log.info('reading instance %s', ocid)
    instance = _call(f'reading instance {ocid}', lambda: session.compute.get_instance(ocid).data)
    name = instance.display_name
    if instance.lifecycle_state == TERMINATED:
        return _Found(ocid, name, TERMINATED)
    log.info('finding the boot volume of %s', name)
    attached = _call(
        f'listing the boot volume attachments of {name}',
        lambda: (
            oci.pagination.list_call_get_all_results(
                session.compute.list_boot_volume_attachments,
                instance.availability_domain,
                instance.compartment_id,
                instance_id=ocid,
            ).data
        ),
    )
    boot_volumes = tuple(each.boot_volume_id for each in attached if each.lifecycle_state != DETACHED)
    return _Found(ocid, name, instance.lifecycle_state, boot_volumes)


def _ask_to_terminate(session: Session, found: _Found) -> Any:
    """Ask for the termination of `found` with its boot volume, and return OCI's answer without waiting on it."""
    log.info(
        'terminating %s (%s, %s) with its boot volume %s',
        found.name,
        found.ocid,
        found.state,
        ', '.join(found.boot_volumes) or '(none attached)',
    )
    return _call(
        f'terminating {found.name}',
        lambda: session.compute.terminate_instance(found.ocid, preserve_boot_volume=False),
    )


def _gone(session: Session, found: _Found, accepted: Any) -> list[Reading]:
    """Wait for the termination of `found` to end, and read the instance and its boot volumes as gone.

    `accepted` is OCI's answer to the call that asked for it, whose work
    request is waited on first, or None for an instance that was ending
    already, whose state is all there is to wait on.
    """
    if accepted is not None:
        _work_request(
            session, f'terminating {found.name}', accepted, usually='a few minutes', seconds=TERMINATE_SECONDS
        )
    gone = _settle(
        found.name,
        session.compute,
        _call(f'reading {found.name}', lambda: session.compute.get_instance(found.ocid)),
        TERMINATED,
        seconds=SETTLE_SECONDS,
    )
    state = 'absent' if gone is None else gone.data.lifecycle_state
    boot_volumes = [_terminated_boot_volume(session, boot_volume) for boot_volume in found.boot_volumes]
    return [Reading('instance', found.ocid, found.name, state), *boot_volumes]


def _left(session: Session, found: _Found) -> str:
    """What stands of an instance whose termination failed: it and its boot volumes, as they read now."""
    try:
        readings = [
            _read_instance(session, found.ocid),
            *(_read_boot_volume(session, boot_volume) for boot_volume in found.boot_volumes),
        ]
    except OciRefused as exc:
        return f'what is left of {found.name} was not read: {exc}'
    return f'left of {found.name}: {", ".join(reading.line() for reading in readings)}'


def _terminated_boot_volume(session: Session, ocid: str) -> Reading:
    """The boot volume a termination deleted, read once it is `TERMINATED` or gone."""
    response = _get('boot volume', ocid, lambda: session.blockstorage.get_boot_volume(ocid))
    settled = (
        None
        if response is None
        else _settle(f'boot volume {ocid}', session.blockstorage, response, TERMINATED, seconds=SETTLE_SECONDS)
    )
    if settled is None:
        return Reading('boot-volume', ocid, '-', 'absent')
    return Reading('boot-volume', ocid, settled.data.display_name, settled.data.lifecycle_state)


def detach(session: Session, ocid: str) -> list[Reading]:
    """Detach the block volume `ocid` names from its instance, and read it once the attachment is `DETACHED`.

    A volume on no instance is read and left. A volume attached to more than
    one is refused: which attachment a runbook means is the runbook's to say.
    """
    if _kind(ocid) != 'volume':
        raise OciRefused(f'{ocid} names no block volume; `detach` takes a volume')
    log.info('reading volume %s', ocid)
    volume = _call(f'reading volume {ocid}', lambda: session.blockstorage.get_volume(ocid).data)
    attachments = _attachments(session, volume)
    if not attachments:
        log.info('%s is attached to no instance; nothing to detach', volume.display_name)
        return [Reading('volume', ocid, volume.display_name, volume.lifecycle_state, ('attached-to=-',))]
    if len(attachments) > 1:
        on = ', '.join(f'{attachment.id} on {attachment.instance_id}' for attachment in attachments)
        raise OciRefused(
            f'{volume.display_name} is attached to more than one instance ({on}); detach one in the console'
        )
    (attachment,) = attachments
    what = f'detaching {volume.display_name}'
    log.info(
        'detaching %s (%s) from instance %s, attachment %s',
        volume.display_name,
        ocid,
        attachment.instance_id,
        attachment.id,
    )
    accepted = _call(what, lambda: session.compute.detach_volume(attachment.id))
    _work_request(session, what, accepted, usually='under a minute', seconds=SETTLE_SECONDS)
    response = _call(
        f'reading attachment {attachment.id}', lambda: session.compute.get_volume_attachment(attachment.id)
    )
    _ = _settle(f'attachment {attachment.id}', session.compute, response, DETACHED, seconds=SETTLE_SECONDS)
    return [_read_volume(session, ocid)]


def capacity(session: Session) -> Iterator[str]:
    """Each availability domain of the region, its `availability-status` and its `available-count`, as OCI answers.

    Asked for one instance of `SHAPE` at the size `conventions` declares a
    control plane at. The count is `null` where the report gives none. The
    domains are listed under `physical`'s compartment, as the program lists
    them, and each report is made under the tenancy's root, which is the one
    compartment OCI takes for it.
    """
    log.info('listing the availability domains of the region')
    listed = _call(
        'listing the availability domains',
        lambda: (
            session.identity.list_availability_domains(
                conventions.OCI_TENANCY.compartments[conventions.PHYSICAL].require()
            ).data
        ),
    )
    models = oci.core.models
    for domain in listed:
        log.info('reporting the capacity of %s', domain.name)
        details = models.CreateComputeCapacityReportDetails(
            compartment_id=conventions.OCI_TENANCY.tenancy_ocid,
            availability_domain=domain.name,
            shape_availabilities=[
                models.CreateCapacityReportShapeAvailabilityDetails(
                    instance_shape=SHAPE,
                    instance_shape_config=models.CapacityReportInstanceShapeConfig(
                        ocpus=float(conventions.NODE_OCPUS), memory_in_gbs=float(conventions.NODE_MEMORY_GB)
                    ),
                )
            ],
        )
        report = _call(
            f'reporting the capacity of {domain.name}',
            lambda details=details: session.compute.create_compute_capacity_report(details).data,
        )
        for each in report.shape_availabilities:
            count = 'null' if each.available_count is None else each.available_count
            yield f'{domain.name} {each.availability_status} {count}'
