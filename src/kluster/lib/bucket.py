"""The client a program here reads or writes an object of a B2 bucket with: rclone, configured from its environment.

rclone builds a remote from `RCLONE_CONFIG_<NAME>_*` variables with no
configuration file, and `RCLONE_CONFIG=/dev/null` keeps its configuration in
memory only ("Config file" in rclone's documentation). There is one remote,
named `REMOTE`: `remote` describes it, and `uploader` describes it for a
machine that lists nothing and is replaced when its configuration changes.
An object is addressed as
`<REMOTE>:<bucket>/<key>`. It speaks B2's S3-compatible API, at the account's
endpoint (`conventions.B2Account.s3_endpoint`).

**No credential is an argument.** Both return the variables that are no
secret; the key's two halves go into the same environment under
`ACCESS_KEY_ID` and `SECRET_ACCESS_KEY`, where only the process's own user
reads them. A pod takes them by `secretKeyRef` from the Secret it mounts
(`kluster.components.backup.bucket_environment`). No call runs `--dump
headers` or `-vv`, which would print the signed requests.

**No key may create a bucket**, so the remote never asks whether its bucket
exists (`NO_CHECK_BUCKET`): that call is one no key here needs.

Two rules every call follows, each stated again where a script makes one:

-   **A prefix is addressed with its trailing `/`.** Given a root without
    one, rclone first sends a HEAD for the root as an object (`NewFs` in
    `backend/s3/s3.go` at v1.76.0), and B2 answers a HEAD of a name it does
    not hold with 403 rather than 404 to a key without `listBuckets`
    (`components.backup.STORE_WRITER_CAPABILITIES`), so that HEAD fails a
    key that may only list or read. With the slash, rclone makes no call
    before the listing.
-   **Every read carries `--error-on-no-transfer`.** rclone takes a name the
    bucket does not hold for a directory, or for a filtered file in its
    parent, and reads nothing from it with exit 0; with the flag, a read of
    nothing exits 9 ("List of exit codes" in rclone's documentation). To a
    key without `listBuckets`, B2 answers the HEAD of a current name it does
    not hold with 403, and the read then fails on that 403 instead: the
    status a refused key gets too, so a read of a name just listed cannot
    tell the two apart by it. A version name is looked up in a listing and
    never sent a HEAD, so one the bucket no longer holds exits 9.

**The bound.** rclone tries a request again itself where it fails on the
network or on a 429, 500 or 503, backing off between tries; a 401, 403 or
404 is final at once. At v1.76.0:

-   A request is at most `LOW_LEVEL_RETRIES` attempts of the AWS SDK
    (`awsConfig.RetryMaxAttempts`), and rclone's S3 pacer makes it at most
    twice (`pc.SetRetries(2)` in `NewFs`, `backend/s3/s3.go`).
-   A download is also tried whole up to `LOW_LEVEL_RETRIES` times
    (`maxTries` in `fs/operations/copy.go`).
-   `RETRIES` runs the whole command once.

Each attempt ends `TIMEOUT` after the server stops answering, or
`CONTIMEOUT` after a connection does not open, and the SDK waits under 2 s,
then under 4 s, between its attempts, so a request ends within about
132 s. Against a server that accepts a connection and never answers, the
pinned binary's listing made 6 attempts and ended after 127 s. Its download
made 18, with no GET sent: a HEAD of the name, a listing of it as a prefix,
and a HEAD again, six each. It ended after 381 s. Against a server that
answers the HEADs and never the GET, the download makes 18 GETs, its three
whole tries of two pacer tries of three attempts. So a listing that keeps
failing ends within three minutes and a download within seven: the etcd
restore-verify's listing and download together fit inside its 20 minutes.
"""

from __future__ import annotations

from kluster import conventions

__all__ = (
    'ACCESS_KEY_ID',
    'CONTIMEOUT',
    'LIST_CHUNK',
    'LOW_LEVEL_RETRIES',
    'REMOTE',
    'RETRIES',
    'SECRET_ACCESS_KEY',
    'TIMEOUT',
    'remote',
    'uploader',
)

#: The remote's name, which a script addresses an object under.
REMOTE = 'bucket'

#: The variables the key's two halves go under: its id and its secret. Each
#: of the remote's variables is named `RCLONE_CONFIG_<REMOTE>_<option>`.
ACCESS_KEY_ID = 'RCLONE_CONFIG_BUCKET_ACCESS_KEY_ID'
SECRET_ACCESS_KEY = 'RCLONE_CONFIG_BUCKET_SECRET_ACCESS_KEY'

#: How long a connection may take to open, and how long an open one may go
#: without a byte from the server, before the attempt fails.
CONTIMEOUT = '10s'
TIMEOUT = '20s'
#: How many attempts the AWS SDK makes of each request, and how many times
#: rclone tries a download whole.
LOW_LEVEL_RETRIES = 3
#: How many times the whole command runs: once, since the requests in it are
#: tried again already.
RETRIES = 1

#: How many names a listing asks for at a time. B2 fills a page by reading on
#: past the prefix, hidden versions included, so a listing of few names waits
#: for what sorts after them, and under rclone's default of 1,000 that wait
#: takes a good part of `TIMEOUT` (cluster/storage.md §4, "which bucket a
#: family belongs in"). A short page fills sooner. A prefix of thousands of
#: names takes ten times the requests for it.
LIST_CHUNK = 100


def remote(account: conventions.B2Account) -> dict[str, str]:
    """The environment that configures `REMOTE` on `account`, every variable but the key's two halves."""
    return {**uploader(account), 'RCLONE_CONFIG_BUCKET_LIST_CHUNK': str(LIST_CHUNK)}


def uploader(account: conventions.B2Account) -> dict[str, str]:
    """`remote` without `LIST_CHUNK`, for a machine that lists nothing and is replaced when its configuration changes."""
    return {
        'RCLONE_CONFIG': '/dev/null',
        'RCLONE_CONFIG_BUCKET_TYPE': 's3',
        'RCLONE_CONFIG_BUCKET_PROVIDER': 'Other',
        'RCLONE_CONFIG_BUCKET_ENDPOINT': account.s3_endpoint,
        'RCLONE_CONFIG_BUCKET_REGION': account.region,
        'RCLONE_CONFIG_BUCKET_NO_CHECK_BUCKET': 'true',
        'RCLONE_CONTIMEOUT': CONTIMEOUT,
        'RCLONE_TIMEOUT': TIMEOUT,
        'RCLONE_LOW_LEVEL_RETRIES': str(LOW_LEVEL_RETRIES),
        'RCLONE_RETRIES': str(RETRIES),
    }
