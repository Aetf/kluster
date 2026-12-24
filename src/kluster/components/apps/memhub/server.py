"""The memory service: an MCP server over HTTP whose tools read, search and write the notes of one directory.

    python -m <package>.server --directory /memory --rules rules/rules.md --issuer https://auth.example --audience https://memory.example/mcp --port 8080 --keep-alive 75

The tools are `bootstrap`, `search`, `read` and `write`, over `store.Store`,
which holds what a note is and how one is replaced. The server keeps no
session and no state, so a restart loses a caller nothing.

**It is a resource server and nothing more.** A caller presents an access
token that the issuer signed, and the server checks its signature by the
issuer's published keys, who issued it, that it is for this server, and that
it has not expired (`Tokens`). A call with no such token is answered `401`
with a challenge that names the metadata document, which names the issuer.
`--audience` is one value in three places: where the server answers, what the
metadata document says the resource is, and what a token has to be for.

**`bootstrap` hands over the rules first**: the rules' file, with the files it
imports in place, and then the index of every other note. The answer is
bounded (`MAX_ANSWER`), and the index gives way before anything of the rules:
its descriptions first, cut to the one length that fits, and only then the
last notes by path.

**A note says which connector wrote it.** `write` hands the store the client
the token was issued to, whatever the note it was sent says. A file with no
front matter has nowhere to say it, and is replaced without.

**Without a token** a caller learns the issuer, this server's address and the
scopes to ask for, from the challenge and the metadata document, and from
`HEALTH_PATH` whether the memory directory answers: `200` where it does,
`503` where it does not.
"""

from __future__ import annotations

import argparse
import dataclasses
import logging
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

import uvicorn
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.auth import AccessToken, RemoteAuthProvider
from fastmcp.server.auth.providers.jwt import JWTVerifier
from fastmcp.server.dependencies import get_access_token
from fastmcp.utilities.auth import decode_jwt_header
from pydantic import AnyHttpUrl, ConfigDict, Field, TypeAdapter
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response

from .store import (
    DEADLINE,
    MAX_DESCRIPTION,
    MAX_NAME,
    Document,
    Found,
    Left,
    Listed,
    Refused,
    Store,
    Unavailable,
    cut,
    has_front_matter,
    note_segments,
    weight,
)

__all__ = ('HEALTH_PATH', 'Bootstrap', 'Tokens', 'Written', 'application', 'main')

log = logging.getLogger('memhub')

#: Where the health answer is.
HEALTH_PATH = '/healthz'

#: The scopes the challenge and the metadata document ask a caller to request.
#: `offline_access` is a departure from the MCP specification, whose revision
#: 2026-07-28 says a server SHOULD NOT name it in either and leaves a client
#: to add it by itself. A client that does not is given no refresh token, and
#: signs in again each time its access token expires; every client follows the
#: scope a challenge names. The departure goes once the clients in use all ask
#: for the scope unprompted.
SCOPES = ['openid', 'offline_access']

#: The most characters `bootstrap` answers with, as the JSON a client is sent.
#: Claude takes a tool's result up to about 150,000 of them
#: (claude.com/docs/connectors/building, "Design within the size and timeout
#: limits"), and Claude Code puts one past 50,000 in a file unless the tool
#: declares a longer one, which `bootstrap` does (code.claude.com/docs/en/mcp,
#: "MCP output limits and warnings").
MAX_ANSWER = 140_000

#: How long a server told to stop waits for the calls in hand, in seconds:
#: `bootstrap` makes two calls of the store, each with its deadline, and the
#: rest is for its answer.
GRACE = 2 * DEADLINE + 5

#: What a surface is told about the server as it connects.
INSTRUCTIONS = (
    "The operator's memory: markdown notes shared by every agent surface. "
    'Call `bootstrap` before anything else in a conversation: it returns the rules the operator sets and the index of the notes.'
)

#: An address as it is written, with no `/` added to one that has no path: an
#: issuer is compared as a string.
_AS_WRITTEN = TypeAdapter(AnyHttpUrl, config=ConfigDict(url_preserve_empty_path=True))


@dataclass(frozen=True)
class Bootstrap:
    """The rules the operator sets, every other note by its front matter, and the conflict copies there are.

    `files` are the files the rules are made of, in order, for `read` and
    `write`. `left` are the imports among them that could not be put in place.

    A conflict copy is a version of a note that lost to another written at
    the same time. It is read like a note, and is in no index and no search.

    Where the index has no room for whole descriptions, each is cut to the one
    length that fits, and marked (`CUT`). With room for none, every note is
    listed without one, and only then are the last by path left out. `read`
    and `search` still reach all of it. `omitted` is how many entries of the
    four lists were left out.
    """

    rules: str
    files: list[str]
    left: list[Left]
    conflicts: list[str]
    notes: list[Listed]
    omitted: int


@dataclass(frozen=True)
class Written:
    """A note as it was written: its hash, for the next write of it, and the `source` its front matter now carries, none where it has no front matter."""

    path: str
    hash: str
    source: str | None


class Tokens(JWTVerifier):
    """The access tokens `issuer` signs for `audience`, each naming the client it was issued to and when it expires.

    A token that leaves either out is refused, where `JWTVerifier` takes one
    with no expiry, and names the client of one that names none by its
    subject, which is a person and not a connector. So is a token whose type is
    not an access token's (RFC 9068 §4), such as an ID token, which the issuer
    signs with the same key.
    """

    def __init__(self, *, issuer: str, audience: str) -> None:
        # Where Authelia publishes its keys.
        super().__init__(jwks_uri=f'{issuer}/jwks.json', issuer=issuer, audience=audience, algorithm='RS256')

    async def verify_token(self, token: str) -> AccessToken | None:
        access = await super().verify_token(token)
        if access is None or access.expires_at is None:
            return None
        if str(decode_jwt_header(token).get('typ')).lower() not in ('at+jwt', 'application/at+jwt'):
            return None
        client = access.claims.get('client_id')
        return access if isinstance(client, str) and client else None


@contextmanager
def _told() -> Generator[None]:
    """What the store refuses, or cannot answer, told to the caller. Any other failure is told as a failure and no more."""
    try:
        yield
    except (Refused, Unavailable) as error:
        raise ToolError(str(error)) from error


def _connector() -> str:
    """The connector the call's token was issued to."""
    access = get_access_token()
    if access is None:
        raise ToolError('the call carries no token')
    return access.client_id


def _bootstrap(store: Store, path: str) -> Bootstrap:
    """The rules at `path` and the index beside them, in at most `MAX_ANSWER` characters."""
    index = store.index()
    room = MAX_ANSWER - weight(Bootstrap('', [], [], [], [], 10**9))
    rules = store.rules(path, room)
    room -= weight(rules.text)
    omitted = 0

    def fitting[T](entries: list[T]) -> list[T]:
        nonlocal room, omitted
        for count, entry in enumerate(entries):
            room -= weight(entry) + len(', ')
            if room < 0:
                omitted += len(entries) - count
                return entries[:count]
        return entries

    files, left, conflicts = fitting(rules.files), fitting(rules.left), fitting(index.conflicts)
    notes = [note for note in index.notes if note.path not in rules.files]

    def described(longest: int) -> list[Listed]:
        """`notes`, each description cut to `longest` characters, and left out where that is none."""
        return [
            dataclasses.replace(note, description=cut(note.description, longest) if longest else None) for note in notes
        ]

    # The longest every description may keep for all of them to fit: each note keeps the start of its own.
    low, high = 0, MAX_DESCRIPTION
    while low < high:
        middle = (low + high + 1) // 2
        if sum(weight(note) + len(', ') for note in described(middle)) <= room:
            low = middle
        else:
            high = middle - 1
    notes = fitting(described(low))
    return Bootstrap(rules.text, files, left, conflicts, notes, omitted)


def application(store: Store, *, rules: str, issuer: str, audience: str) -> Starlette:
    """The server over `store`, answering at `audience` and at `HEALTH_PATH`.

    `rules` is the path of the rules' file (`Store.rules`). `issuer` is the
    issuer as its tokens name it. `ValueError` where `audience` is not an
    address a token can be compared with: `scheme://host/path`, written the
    way it is normalized.
    """
    address = urlsplit(audience)
    if not address.path.strip('/') or str(AnyHttpUrl(audience)) != audience or audience.endswith('/'):
        raise ValueError(f'{audience!r} is not an address with a path, in lower case and with no slash at its end')

    mcp = FastMCP(
        'memory',
        instructions=INSTRUCTIONS,
        auth=RemoteAuthProvider(
            token_verifier=Tokens(issuer=issuer, audience=audience),
            authorization_servers=[_AS_WRITTEN.validate_python(issuer)],
            base_url=audience.removesuffix(address.path),
            scopes_supported=SCOPES,
            challenge_scopes=SCOPES,
        ),
        mask_error_details=True,
    )

    @mcp.tool(
        annotations={'readOnlyHint': True, 'openWorldHint': False},
        meta={'anthropic/maxResultSizeChars': MAX_ANSWER},
    )
    def bootstrap() -> Bootstrap:
        """Load the memory: the rules the operator sets, and the path, name and description of every other note. Where the index has no room for whole descriptions, each is cut to the one length that fits, and marked; with room for none, every note is listed without one, and only then are the last by path left out. Call this first in every conversation."""
        with _told():
            return _bootstrap(store, rules)

    @mcp.tool(annotations={'readOnlyHint': True, 'openWorldHint': False})
    def search(
        query: Annotated[
            str, Field(description='Words, separated by spaces. A note is found where it holds every one.')
        ],
    ) -> Found:
        """Find the notes that hold every word of a query in their name, description or body, best first, each with a line of its body."""
        with _told():
            return store.search(query)

    @mcp.tool(annotations={'readOnlyHint': True, 'openWorldHint': False})
    def read(
        path: Annotated[str, Field(description='The path of a note, as `bootstrap` or `search` gives it.')],
    ) -> Document:
        """Read one note whole, with the hash that `write` asks for to replace it."""
        with _told():
            return store.read(path)

    @mcp.tool(annotations={'readOnlyHint': False, 'destructiveHint': True, 'openWorldHint': False})
    def write(
        path: Annotated[
            str, Field(description='The path of the note: relative, ending in .md, in a directory that exists.')
        ],
        content: Annotated[
            str,
            Field(
                description=(
                    f'The whole note: YAML front matter between two lines of ---, with a `name` of at most {MAX_NAME} '
                    f'characters and a `description` of at most {MAX_DESCRIPTION}, each on one line, then markdown. '
                    'The server sets `source` in the front matter itself. '
                    'A file that has no front matter may be replaced without any.'
                )
            ),
        ],
        expected_hash: Annotated[
            str | None,
            Field(
                description='The hash `read` or `write` gave for the note this replaces. Leave it out to create a note.'
            ),
        ] = None,
    ) -> Written:
        """Create a note, or replace one. A replacement is refused where the note has changed since it was read: read it again, and merge."""
        source = _connector()
        with _told():
            written = store.write(path, content, source=source, expected_hash=expected_hash)
        log.info('%s wrote %s: %s', source, path, written)
        return Written(path, written, source if has_front_matter(content) else None)

    @mcp.custom_route(HEALTH_PATH, methods=['GET'])
    async def health(_request: Request) -> Response:
        try:
            await run_in_threadpool(store.check)
        except Unavailable:
            return PlainTextResponse('down\n', status_code=503)
        return PlainTextResponse('up\n')

    return mcp.http_app(path=address.path, stateless_http=True)


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description='The memory service.')
    parser.add_argument('--directory', type=Path, required=True, help='the directory of the notes')
    parser.add_argument(
        '--rules',
        required=True,
        help="the path, under the directory, of the rules' file, which bootstrap returns with its imports in place",
    )
    parser.add_argument('--issuer', required=True, help='the issuer, as its tokens name it')
    parser.add_argument('--audience', required=True, help="the server's own address, which a token has to be for")
    parser.add_argument('--port', type=int, required=True, help='the port to answer on, on every address')
    parser.add_argument(
        '--keep-alive',
        type=int,
        required=True,
        help='how long an idle connection is kept, in whole seconds: longer than whatever stands in front keeps one, '
        'which would otherwise send a call on a connection this server is closing',
    )
    arguments = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s: %(message)s')
    try:
        note_segments(arguments.rules)
        app = application(
            Store(arguments.directory), rules=arguments.rules, issuer=arguments.issuer, audience=arguments.audience
        )
    except (Refused, ValueError) as error:
        parser.error(str(error))
    uvicorn.run(
        app,
        host='',
        port=arguments.port,
        timeout_keep_alive=arguments.keep_alive,
        timeout_graceful_shutdown=GRACE,
    )


if __name__ == '__main__':
    main()
