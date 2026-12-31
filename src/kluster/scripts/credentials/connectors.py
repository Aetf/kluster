"""The agent surfaces' connectors (docs/credentials.md §1 rule 8, §3): a client secret drawn, shown once, and held as a digest.

Each row of `conventions.sso.CONNECTORS` is a connector a person adds at a
vendor, which proves itself to the portal with a client secret. The secret has
two halves. The surface holds the secret itself, in a settings page or a file
of the vendor's that no command here can write to, so a person pastes it
there. The portal holds a digest, which is sealed to the cluster like any
other value it consumes.

So `generate` draws a secret, seals its digest, and writes the secret once, to
the terminal it runs at (`generate`). That is the one command here that shows
a secret to a terminal, and the opposite of `recover`, which refuses one: what
`recover` prints is for another command to read, and this is for a person to
paste. A connector whose secret is drawn already is left alone unless
`--only` names it, because drawing again cuts the surface off until the new
secret is pasted.

A redirect address the census marks as sealed (`conventions.sso.Redirects`)
is made by the vendor when the connector is added. The vendor may show it
there, and the surface sends it to the portal when a sign-in starts, so
`record_redirect` takes it as itself or out of the address of that request,
and seals it beside the digest.
"""

from __future__ import annotations

import base64
import dataclasses
import hashlib
import logging
import secrets
import shlex
import string
from collections.abc import Collection
from pathlib import Path
from typing import TextIO
from urllib.parse import parse_qs

from kluster.lib import workstation as lib_workstation

from ... import conventions
from . import devices, pulumi_config, sealing

log = logging.getLogger(__name__)

#: The register row, and the `credentials derived` subcommand.
ROW = conventions.sealed.CONNECTOR_SECRETS.sealed_by.row

#: What a secret is drawn from, and how many: letters and digits, since the
#: `Authorization` header carries the secret form-encoded (RFC 6749 §2.3.1)
#: and these are the characters that encode to themselves.
SECRET_ALPHABET = string.ascii_letters + string.digits
SECRET_LENGTH = 64

#: The digest's cost and sizes, which are the defaults of `authelia crypto
#: hash generate pbkdf2` for its SHA-512 variant.
ITERATIONS = 310_000
SALT_BYTES = 16
DIGEST_BYTES = 64

#: How `record-redirect` takes the address: typed and not echoed, or read from
#: the file its option names.
REDIRECT = devices.Field(
    'redirect', 'redirect', 'the redirect address, or the whole address of the request that carries it'
)

#: Where a surface's sign-in starts at the portal: Authelia's authorization
#: endpoint.
AUTHORIZATION = '/api/oidc/authorization'

#: The length at which a value typed at a prompt may have been cut: a terminal
#: in canonical mode drops what is past its line, which is 1024 characters with
#: the newline on macOS (`MAX_CANON`) and 4096 on Linux, and nothing is echoed
#: to show it.
TERMINAL_LINE = 1023


def digest(secret: str, *, salt: bytes, iterations: int = ITERATIONS) -> str:
    """`secret` as the portal holds it: PBKDF2 over SHA-512, in the crypt form Authelia reads a client secret's digest in.

    Its base64 is the crypt one: no padding, and `.` where the common alphabet
    has `+`.
    """
    key = hashlib.pbkdf2_hmac('sha512', secret.encode(), salt, iterations, DIGEST_BYTES)
    spelled = (base64.b64encode(part).decode().rstrip('=').replace('+', '.') for part in (salt, key))
    return '$'.join(('', 'pbkdf2-sha512', str(iterations), *spelled))


def sealed_redirects() -> list[conventions.sso.Connector]:
    """The connectors whose redirect address the census says is sealed."""
    return [it for it in conventions.sso.CONNECTORS if it.redirects is conventions.sso.Redirects.SEALED]


def _held(directory: Path) -> set[str]:
    """The data keys of the connectors' value that the stack file in `directory` holds a ciphertext of."""
    value = conventions.sealed.CONNECTOR_SECRETS
    return {
        found.key
        for found in sealing.committed_ciphertexts(directory)
        if (found.stack, found.name) == (value.stack, value.name)
    }


def _seal(sealer: sealing.Sealer, key: str, data: str) -> None:
    """Seal one data key of the connectors' value, leaving the others as the stack holds them.

    A strict ciphertext is bound to the Secret's name and namespace and to no
    data key, so the row cut to the one key is sealed for the same Secret, at
    the path the whole row gives that key.
    """
    sealer.deliver(dataclasses.replace(conventions.sealed.CONNECTOR_SECRETS, keys=(key,)), {key: data})


def _undrawn(held: Collection[str]) -> list[conventions.sso.Connector]:
    """The connectors `held` has no digest of; refused where there is none, since a second secret is asked for by name."""
    drawn = [it.name for it in conventions.sso.CONNECTORS if conventions.sealed.connector_digest_key(it) in held]
    if len(drawn) == len(conventions.sso.CONNECTORS):
        raise pulumi_config.SlotRefused(
            f'a secret is drawn for every connector ({", ".join(drawn)}), so nothing was drawn: `credentials derived '
            f'{ROW} generate --only {drawn[0]}` draws one of them again, which cuts that surface off until the new '
            'secret is pasted there'
        )
    if drawn:
        log.info('left alone, each with a secret drawn already: %s', ', '.join(drawn))
    return [it for it in conventions.sso.CONNECTORS if it.name not in drawn]


def generate(
    *,
    sealer: sealing.Sealer,
    directory: Path,
    terminal: TextIO,
    only: str | None = None,
) -> list[str]:
    """Draw a client secret for each connector that has none, or for `only`; seal its digest and show the secret once. Returns the names drawn.

    `terminal` has to be one: anything else that takes the secret is a copy
    nothing accounts for, so it is refused before a stack is asked for or a
    secret drawn. The secret is on two paths in this process, into its digest
    and onto that terminal; what `kubeseal` and the stack file are given is
    the digest. It is shown after the digest is written, so a secret a person
    pastes is one the portal is to be given.
    """
    if not terminal.isatty():
        raise pulumi_config.SlotRefused(
            'this shows each secret once, for a person to paste, and standard output is no terminal: run it at one, '
            'with nothing piped or redirected. Nothing was drawn'
        )
    held = _held(directory)
    drawing = _undrawn(held) if only is None else [it for it in conventions.sso.CONNECTORS if it.name == only]
    if not drawing:
        names = ', '.join(it.name for it in conventions.sso.CONNECTORS)
        raise pulumi_config.SlotRefused(f'{only} is no connector of the census, which holds {names}')
    value = conventions.sealed.CONNECTOR_SECRETS
    _ = sealer.stack(value)
    for connector in drawing:
        if conventions.sealed.connector_digest_key(connector) in held:
            log.warning(
                '%s has a secret drawn already, and this replaces it: the surface is cut off from the next %s apply '
                'until the new one is pasted everywhere the old one is; restoring Pulumi.%s.yaml before it is '
                'committed keeps the old one',
                connector.name,
                value.stack,
                value.stack,
            )
        log.info('drawing the client secret of %s', connector.name)
        secret = ''.join(secrets.choice(SECRET_ALPHABET) for _ in range(SECRET_LENGTH))
        _seal(
            sealer,
            conventions.sealed.connector_digest_key(connector),
            digest(secret, salt=secrets.token_bytes(SALT_BYTES)),
        )
        print(
            f"\n{connector.name}: paste these into the connector's settings now. The secret is not shown again.\n"
            f'  server address     {conventions.sso.audience(conventions.routes.EXPOSURES[connector.resource])}\n'
            f'  client identifier  {connector.name}\n'
            f'  client secret      {secret}\n',
            file=terminal,
            flush=True,
        )
    log.info('once every secret above is pasted, clear this terminal and its scrollback')
    for connector in sealed_redirects():
        if conventions.sealed.connector_redirect_key(connector) not in held:
            log.warning(
                "%s's redirect address is not sealed yet: `credentials derived %s record-redirect %s` takes it",
                connector.name,
                ROW,
                connector.name,
            )
    return [connector.name for connector in drawing]


def _portal() -> str:
    """The portal's own address, which every request of a sign-in begins with."""
    return conventions.sso.issuer(conventions.routes.EXPOSURES[conventions.sso.PORTAL_APPLICATION]).url


def _redirect_in(name: str, given: str) -> str:
    """The redirect address in `given`: the one the request that starts a sign-in carries, decoded, or `given` itself.

    A request is taken only where it is one to the portal's `AUTHORIZATION`,
    and the connector `name`'s own: the vendor's own request ahead of it
    carries a `redirect_uri` too, and each surface signs in at the same portal.
    A refusal says what is wrong with the request and never quotes it.
    """
    if given.endswith(("'", '"')):
        raise pulumi_config.SlotRefused(
            'this ends in a quotation mark, which is no part of an address: nothing was sealed'
        )
    endpoint = f'{_portal()}{AUTHORIZATION}'
    address, _, rest = given.partition('?')
    asked = parse_qs(rest.partition('#')[0], keep_blank_values=True)
    if address != endpoint:
        if given.startswith(f'{_portal()}/') or asked.keys() & {'redirect_uri', 'client_id'}:
            raise pulumi_config.SlotRefused(
                f'this is the address of a request, and not of one to {endpoint}: nothing was sealed'
            )
        return given
    match asked.get('redirect_uri', []):
        case [redirect]:
            pass
        case several:
            raise pulumi_config.SlotRefused(
                f'this request carries {len(several) or "no"} `redirect_uri`, where one that starts a sign-in carries '
                'one: nothing was sealed'
            )
    if asked.get('client_id') != [name]:
        raise pulumi_config.SlotRefused(
            f'the `client_id` of this request is not {name}: either the identifier entered at the vendor is not '
            f"{name}, or this is another connector's sign-in. Nothing was sealed"
        )
    return redirect


def _where_the_redirect_is(name: str) -> str:
    """Where a person finds the redirect address of the connector `name`, and how it is given here."""
    portal = conventions.sso.PORTAL_APPLICATION
    namespace = conventions.sealed.CONNECTOR_SECRETS.namespace
    kubectl = f'{sealing.KUBECTL} --kubeconfig {shlex.quote(str(lib_workstation.kubeconfig()))}'
    return f"""\
{name}'s redirect address is made by its vendor when the connector is added.
  Copy it where the vendor shows it: Gemini's dialog that adds a custom app has a button for that.
  Where the vendor shows none, open the browser's network tools with Preserve log on (Persist Logs
  in Firefox), and start the sign-in at the vendor. If the sign-in opens a window of its own, its
  tools have to be open from its first page: in Chrome, turn on Auto-open DevTools for popups in
  the DevTools settings first.
  The portal refuses the sign-in and moves on to a page of its own, so the address bar does not
  show the request. Give the whole address of the request to
    {_portal()}{AUTHORIZATION}
  One longer than a line of the terminal goes in a file under the checkout's .claude/, named with
  {REDIRECT.flag}; delete the file afterwards.
  Where the portal has {name} registered already, its log quotes the address it refused, which can
  be given instead, without its quotation marks:
    mise x -- {kubectl} -n {namespace} logs deploy/{portal} -c {portal} --since=10m | grep "did not match 'redirect_uri' value\""""


def record_redirect(name: str, *, sealer: sealing.Sealer, given: str | None = None) -> None:
    """Take the redirect address of the connector `name`, check it as the census checks its own, and seal it.

    It is given as itself, or in the address of the request that starts a
    sign-in (`_redirect_in`).

    The declaring stack is found before the address is asked for, as a
    recorded row's is (`devices.record_sealed`). An address the terminal may
    have cut is refused, since what is left of it can still read as a whole
    one. A refusal says what is wrong with the address and never quotes it.
    """
    taking = {connector.name: connector for connector in sealed_redirects()}
    if name not in taking:
        raise pulumi_config.SlotRefused(
            f'{name} has no sealed redirect address; the connectors that have one: {", ".join(taking)}'
        )
    _ = sealer.stack(conventions.sealed.CONNECTOR_SECRETS)
    log.warning('%s', _where_the_redirect_is(name))
    typed = REDIRECT.resolve(given, prompt=input, title=name)
    if given is None and len(typed) >= TERMINAL_LINE:
        raise pulumi_config.SlotRefused(
            f'this is as long as a line a terminal takes, which may have cut it: nothing was sealed. Put it in a file '
            f'and name that with {REDIRECT.flag}'
        )
    address = _redirect_in(name, typed)
    if fault := conventions.sso.vendor_redirect_fault(address):
        raise pulumi_config.SlotRefused(f"this is no redirect address of {name}'s, and nothing was sealed: {fault}")
    _seal(sealer, conventions.sealed.connector_redirect_key(taking[name]), address)


__all__ = (
    'DIGEST_BYTES',
    'ITERATIONS',
    'REDIRECT',
    'ROW',
    'SALT_BYTES',
    'SECRET_ALPHABET',
    'SECRET_LENGTH',
    'digest',
    'generate',
    'record_redirect',
    'sealed_redirects',
)
