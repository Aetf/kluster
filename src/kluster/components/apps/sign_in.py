"""What an application's server holds fixed of its sign-in, which its client's row has to agree with.

An application that signs its users in through the portal is handed its row
of `conventions.sso.CLIENTS`, and its component renders from the row whatever
the server takes as a setting: the address it answers at, the row's host in
the row's zone, and, where the server holds a setting for them, the scopes it
asks for and how it authenticates at the token endpoint. What a server writes
into its own code instead is a need, which the row meets or the sign-in fails
at the portal: the paths it sends a browser back to, the scopes it asks for,
how it authenticates, whether it sends a PKCE challenge, and the claims it
reads from the ID token. A component states its server's needs as one
`SignIn` and refuses a row that does not meet them with `refuse_sign_in`,
before it declares anything. The address is `Client.served`, which the
component renders and `refuse_sign_in` checks the redirects under, so the two
read one value.

Which route serves that address is the census's pairing of a client with its
application's exposure (`conventions.sso`), so no component checks the
exposure it is handed against its client.
"""

from __future__ import annotations

from dataclasses import dataclass

from kluster.conventions.sso import Claim, Client, Scope, TokenEndpointAuth, redirect_uris

__all__ = ('SignIn', 'refuse_sign_in')


@dataclass(frozen=True)
class SignIn:
    """The needs of one server, each one it holds no setting for."""

    paths: tuple[str, ...]
    """The paths under the client's host it sends a browser back to."""
    native: tuple[str, ...] = ()
    """The redirect addresses its native app is sent back to."""
    scopes: tuple[Scope, ...] = ()
    """The scopes it asks for; none where it asks for the row's."""
    token_endpoint_auth: TokenEndpointAuth | None = None
    """How it authenticates at the token endpoint; `None` where it takes the row's."""
    pkce: bool = True
    """Whether it can send a PKCE challenge; a client that requires one is
    refused a server that cannot."""
    id_token: tuple[Claim, ...] = ()
    """The claims it reads from the ID token and fails a sign-in without."""


def refuse_sign_in(client: Client, needs: SignIn) -> None:
    """Refuse `client` where it does not meet `needs`, naming the first need it fails."""
    what = f'the client {client.name!r}'
    registered = redirect_uris(client)
    if missing := [
        uri for uri in (*(f'{client.served}{path}' for path in needs.paths), *needs.native) if uri not in registered
    ]:
        raise ValueError(f'{what} does not register {", ".join(missing)}, where the server sends a browser back to')
    if missing := [scope.value for scope in needs.scopes if scope not in client.scopes]:
        raise ValueError(f'{what} does not grant {missing}, which the server asks for')
    if needs.token_endpoint_auth is not None and client.token_endpoint_auth is not needs.token_endpoint_auth:
        raise ValueError(
            f'{what} authenticates by {client.token_endpoint_auth.value}, and the server sends '
            f'{needs.token_endpoint_auth.value}'
        )
    if client.pkce and not needs.pkce:
        raise ValueError(f'{what} requires a PKCE challenge, which the server never sends')
    if missing := [claim.value for claim in needs.id_token if claim not in client.id_token]:
        raise ValueError(f"{what}'s ID token does not carry {missing}, which the server reads there")
