"""The memory service: an MCP server over HTTP whose tools read, search, write, edit and delete the notes of one directory.

    python -m <package>.server --directory /memory --rules rules/rules.md --issuer https://auth.example --audience https://memory.example/mcp --port 8080 --keep-alive 75

Each tool is a call of `store.Store`, which holds what a note is, what may be
done to one, and what the index leads to. The server keeps no session and no
state, so a restart loses a caller nothing.

**It is a resource server and nothing more.** A caller presents an access
token that the issuer signed, and the server checks its signature by the
issuer's published keys, who issued it, that it is for this server, and that
it has not expired (`Tokens`). A call with no such token is answered `401`
with a challenge that names the metadata document, which names the issuer.
`--audience` is one value in three places: where the server answers, what the
metadata document says the resource is, and what a token has to be for.

**`bootstrap` hands over the rules first**: the rules' file, with the files it
imports in place. Then come the index, the conflict copies, and the notes the
index does not lead to. The answer is bounded (`MAX_ANSWER`), and room is given
in that order: the notes give way first, the last by path before the others,
then the copies in the same way, then the end of the index, and only then
anything of the rules.

**A note says which connector wrote it.** `write` and `edit` hand the store
the client the token was issued to, whatever the text they were sent says. A
file with no front matter has nowhere to say it, and is written without. The
log names the connector, the path and the hash of every change, a deletion
among them.

**Without a token** a caller learns the issuer, this server's address and the
scopes to ask for, from the challenge and the metadata document, and from
`HEALTH_PATH` whether the memory directory answers: `200` where it does,
`503` where it does not.
"""

from __future__ import annotations

import argparse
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
from mcp_types import ToolAnnotations
from pydantic import AnyHttpUrl, ConfigDict, Field, TypeAdapter
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response

from . import store as memhub_store

__all__ = ('HEALTH_PATH', 'Bootstrap', 'Edited', 'Tokens', 'application', 'main')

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
GRACE = 2 * memhub_store.DEADLINE + 5

#: What a surface is told about the server as it connects.
INSTRUCTIONS = (
    "The operator's memory: markdown notes shared by every agent surface. "
    'Call `bootstrap` before anything else in a conversation: it returns the rules the operator sets and the index of the notes.'
)

#: What a tool that only reads says of itself. MCP takes a `destructiveHint`
#: left out for `true`, and gives it a meaning only beside a `readOnlyHint` of
#: `false`; a client that goes by it alone would take a read that leaves it
#: out for a destructive call.
_READS = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)

#: What a tool that changes a note says of itself.
_CHANGES = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=False)

#: An address as it is written, with no `/` added to one that has no path: an
#: issuer is compared as a string.
_AS_WRITTEN = TypeAdapter(AnyHttpUrl, config=ConfigDict(url_preserve_empty_path=True))


@dataclass(frozen=True)
class Bootstrap:
    """The rules the operator sets, the index of the notes, the notes it does not lead to, and the conflict copies there are.

    `files` are the files the rules are made of, in order, for `read` and the
    tools that change a note. `left` are the imports among them that could not
    be put in place.

    `index` is the text of memory/MEMORY.md, empty where there is none. One
    there is no room for is cut, and ends in ` […]`.

    A conflict copy is a version of a note that lost to another change of it
    made at the same time, which may have been its deletion. It is read like a
    note, and is found by no search.

    `omitted` is how many entries of `files`, `left`, `conflicts` and `notes`
    there was no room for.
    """

    rules: str
    files: list[str]
    left: list[memhub_store.Left]
    index: str
    conflicts: list[str]
    notes: list[memhub_store.Listed]
    omitted: int


@dataclass(frozen=True)
class Edited:
    """A note as an `edit` left it: the `source` its front matter now carries, none where it has no front matter, and what the edit leaves to do, if anything.

    It gives no hash. The rest of the note may have changed since it was
    read, so `read` it again before a `write` or a `delete` of it.
    """

    path: str
    source: str | None
    todo: str | None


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
    except (memhub_store.Refused, memhub_store.Unavailable) as error:
        raise ToolError(str(error)) from error


def _connector() -> str:
    """The connector the call's token was issued to."""
    access = get_access_token()
    if access is None:
        raise ToolError('the call carries no token')
    return access.client_id


def _bootstrap(store: memhub_store.Store) -> Bootstrap:
    """The rules, the index and the notes it does not lead to, in at most `MAX_ANSWER` characters."""
    room = MAX_ANSWER - memhub_store.weight(Bootstrap('', [], [], '', [], [], 10**9))
    omitted = 0

    def fitting[T](entries: list[T]) -> list[T]:
        nonlocal room, omitted
        for count, entry in enumerate(entries):
            room -= memhub_store.weight(entry) + len(', ')
            if room < 0:
                omitted += len(entries) - count
                return entries[:count]
        return entries

    rules = store.rules(room)
    room -= memhub_store.weight(rules.text)
    files, left = fitting(rules.files), fitting(rules.left)
    index = store.index(room)
    room -= memhub_store.weight(index.text)
    conflicts = fitting(index.conflicts)
    notes = fitting([note for note in index.notes if note.path not in rules.files])
    return Bootstrap(rules.text, files, left, index.text, conflicts, notes, omitted)


def application(store: memhub_store.Store, *, issuer: str, audience: str) -> Starlette:
    """The server over `store`, answering at `audience` and at `HEALTH_PATH`.

    `issuer` is the issuer as its tokens name it. `ValueError` where
    `audience` is not an address a token can be compared with:
    `scheme://host/path`, written the way it is normalized.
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
        annotations=_READS,
        meta={'anthropic/maxResultSizeChars': MAX_ANSWER},
    )
    def bootstrap() -> Bootstrap:
        """Load the memory: the rules the operator sets, then the index of the notes. Call this first in every conversation. `index` is the text of memory/MEMORY.md. Its links are relative to memory/, while `read` takes a path from the top: a link to `a.md` there is memory/a.md, and one to `../b.md` is b.md. `notes` lists the notes the index does not lead to. `conflicts` lists the versions of notes that lost to another change made at the same time. Read each: it may be the only text left. Put what is worth keeping into its note, or into a new note of that name where the note is gone, and only then delete the copy. What there is no room for is left out: the last of `notes` first, then the last of `conflicts`, and then the end of `index`, which then ends in ` […]`. `omitted` counts the entries left out of the lists: `search` finds the notes among them, and none of the conflict copies."""
        with _told():
            return _bootstrap(store)

    @mcp.tool(annotations=_READS)
    def search(
        query: Annotated[
            str, Field(description='Words, separated by spaces. A note is found where it holds every one.')
        ],
    ) -> memhub_store.Found:
        """Find the notes that hold every word of a query in their name, description or body, best first, each with a line of its body."""
        with _told():
            return store.search(query)

    @mcp.tool(annotations=_READS)
    def read(
        path: Annotated[str, Field(description='The path of a note from the top, as `search` gives it.')],
    ) -> memhub_store.Document:
        """Read one note whole, with the hash that `write` asks for to replace it, and `delete` to take it away."""
        with _told():
            return store.read(path)

    @mcp.tool(annotations=_CHANGES)
    def write(
        path: Annotated[
            str, Field(description='The path of the note: relative, ending in .md, in a directory that exists.')
        ],
        content: Annotated[
            str,
            Field(
                description=(
                    f'The whole note: YAML front matter between two lines of ---, with a `name` of at most {memhub_store.MAX_NAME} '
                    f'characters and a `description` of at most {memhub_store.MAX_DESCRIPTION}, each on one line, then markdown. '
                    'The server sets `source` in the front matter itself. '
                    'A file that has no front matter may be replaced without any.'
                )
            ),
        ],
        expected_hash: Annotated[
            str | None,
            Field(
                description=(
                    'The hash the last `read` or `write` of the note gave, to replace it. An `edit` gives none: '
                    'read the note again after one. Leave it out to create a note.'
                )
            ),
        ] = None,
    ) -> memhub_store.Written:
        """Create a note, or replace one whole. To change a passage of a note, use `edit`. A replacement is refused where the note has changed since it was read: read it again, and merge. Where the answer has a `todo`, do it."""
        source = _connector()
        with _told():
            written = store.write(path, content, source=source, expected_hash=expected_hash)
        log.info('%s wrote %s: %s', source, path, written.hash)
        return written

    @mcp.tool(annotations=_CHANGES)
    def edit(
        path: Annotated[str, Field(description='The path of the note, which exists.')],
        old_text: Annotated[
            str,
            Field(
                description=(
                    'The passage to replace, exactly as `read` gives it, line breaks and spaces included. '
                    'It has to be in the note once: take in as much of the text around it as that needs.'
                )
            ),
        ],
        new_text: Annotated[str, Field(description='What stands there instead. Empty to take the passage out.')],
    ) -> Edited:
        """Replace one passage of a note, and leave the rest as it is. Refused where the passage is not in the note, as when it has changed since it was read: read the note again. Refused where the passage is there more than once: give more of the text around it. The front matter stays valid, as `write` asks. Where the answer has a `todo`, do it."""
        source = _connector()
        with _told():
            written = store.edit(path, old_text, new_text, source=source)
        log.info('%s edited %s: %s', source, path, written.hash)
        return Edited(written.path, written.source, written.todo)

    @mcp.tool(annotations=_CHANGES)
    def delete(
        path: Annotated[str, Field(description='The path of the note, or of a conflict copy.')],
        expected_hash: Annotated[
            str,
            Field(
                description=(
                    'The hash the last `read` or `write` of the note gave. '
                    'An `edit` gives none: read the note again after one.'
                )
            ),
        ],
    ) -> memhub_store.Deleted:
        """Delete a note for good: nothing keeps a copy. Refused where the note has changed since it was read: read it again, and see that it should still go. Refused for the index, and for the first of the `files` of the rules: edit those instead. Read a conflict copy first: it may be the only text left. `linked_from` in the answer names the files that still link to the note: edit each, but leave a wiki link that another note of the same name answers."""
        source = _connector()
        with _told():
            deleted = store.delete(path, expected_hash)
        log.info('%s deleted %s: %s', source, path, expected_hash)
        return deleted

    @mcp.custom_route(HEALTH_PATH, methods=['GET'])
    async def health(_request: Request) -> Response:
        try:
            await run_in_threadpool(store.check)
        except memhub_store.Unavailable:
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
        memhub_store.note_segments(arguments.rules)
        app = application(
            memhub_store.Store(arguments.directory, rules=arguments.rules),
            issuer=arguments.issuer,
            audience=arguments.audience,
        )
    except (memhub_store.Refused, ValueError) as error:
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
