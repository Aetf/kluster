"""A local S3 server, moto's, that the bucket scripts' cases run the real rclone against.

`serving` has moto's `ThreadedMotoServer` run in the test process, on an
ephemeral port of the host's loopback, and hands back where it listens and a
key it holds. The server speaks S3 on the wire, so a script reaches it as it
reaches B2, and only the endpoint and the key differ from what the pod
declares.

**Authentication is on.** moto checks each request's signature against the
keys its IAM holds, so a request signed with any other key, or sent with
none, gets S3's own refusal (`SignatureDoesNotMatch`, `InvalidAccessKeyId`).
The key `serving` mints may do anything in the server: what a B2 key may do
is B2's, and no case here holds it.

**A bucket is versioned**, as a B2 bucket is: a write keeps the version it
replaces.

moto keeps its state in module-level backends, and its authentication switch
is one setting of the process, so a process has one server, which starts with the
first block that asks for it and runs until the process ends, and `serving`
clears the state as its block starts and as it ends: a case sees
what it put and nothing another put. Each pytest-xdist worker is a process of
its own.
"""

from __future__ import annotations

import functools
import json
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass

from moto.core.authorization import enable_iam_authentication
from moto.core.base_backend import BackendDict
from moto.core.models import DEFAULT_ACCOUNT_ID
from moto.iam.models import iam_backends
from moto.s3.models import s3_backends
from moto.server import ThreadedMotoServer

#: Where the server listens: the host's loopback, on a port the kernel picks.
HOST = '127.0.0.1'

#: The region a bucket is created in. A request signed for another region is
#: served all the same; the scripts sign for the account's.
REGION = 'us-east-1'

#: What a case about a bucket that does not answer sets over the environment
#: the pod declares: the SDK's attempts at each request, at one instead of the
#: pod's (`bucket.LOW_LEVEL_RETRIES`). The script reads that the call failed
#: and not after how many tries, and the SDK waits seconds between two.
NO_BACKOFF = {'RCLONE_LOW_LEVEL_RETRIES': '1'}

#: The user the server's key belongs to, and what it may do.
_USER = 'kluster-test'
_POLICY = json.dumps({'Version': '2012-10-17', 'Statement': [{'Effect': 'Allow', 'Action': 's3:*', 'Resource': '*'}]})


@dataclass(frozen=True)
class Key:
    """A key's two halves."""

    id: str
    secret: str


@dataclass(frozen=True)
class S3Server:
    """A running server: its endpoint, the key it holds, and the buckets a case fills."""

    endpoint: str
    key: Key

    def bucket(self, name: str) -> None:
        """A versioned bucket named `name`."""
        backend = s3_backends[DEFAULT_ACCOUNT_ID]['aws']
        _ = backend.create_bucket(name, REGION)
        backend.put_bucket_versioning(name, 'Enabled')

    def put(self, bucket: str, name: str, body: bytes) -> None:
        """`body` as the object `name` of `bucket`, a new version of it where it is there."""
        _ = s3_backends[DEFAULT_ACCOUNT_ID]['aws'].put_object(bucket, name, body)


@functools.cache
def _endpoint() -> str:
    """Where the process's server listens, which the first call starts."""
    server = ThreadedMotoServer(HOST, 0, verbose=False)
    server.start()
    host, port = server.get_host_and_port()
    return f'http://{host}:{port}'


@contextmanager
def serving() -> Generator[S3Server]:
    """The process's server with authentication on and one key it holds, cleared as the block starts and as it ends."""
    BackendDict.reset()
    iam = iam_backends[DEFAULT_ACCOUNT_ID]['global']
    _ = iam.create_user(REGION, _USER)
    iam.put_user_policy(_USER, 'everything', _POLICY)
    minted = iam.create_access_key(_USER)
    try:
        with enable_iam_authentication():
            yield S3Server(_endpoint(), Key(minted.access_key_id, minted.secret_access_key))
    finally:
        BackendDict.reset()
