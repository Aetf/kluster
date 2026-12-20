"""A workstation's rclone over the backup buckets: one scope's key out of `physical`'s state, the environment, and a run.

**The key** is one scope's, read out of the `physical` stack's outputs, where
`physical` exports every key it mints on the backup buckets under
`backup_keys`, by scope (`derived.bucket_key`). A scope `physical` exports
no key for is refused by its name, never by the content of what is there.

**The environment** configures the remote `kluster.lib.bucket` describes,
with the key's two halves in it and never in an argument. A setting of
rclone's own that this process's environment carries is left out, since one
such as `RCLONE_DUMP` would print the signed requests.

**A run** hands back rclone's standard output, or is refused
(`kluster.lib.Refused`) naming what it was for and the last line rclone
wrote. A run that read nothing under `--error-on-no-transfer`, exit 9, is
refused as the bucket not holding what it was for. A run B2 answered with
401 or 403, the statuses its S3-compatible API refuses a key with, is refused
as B2 refusing the scope's key, whichever S3 code came with the status. No
refusal carries a byte of the key.
"""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Mapping, Sequence

from kluster import conventions
from kluster.lib import Refused, bucket
from kluster.scripts.credentials import b2, derived

#: The pinned client (`mise.toml`, the `rclone` pin).
RCLONE = 'rclone'

#: The output `physical` exports the backup buckets' keys under, by scope.
BACKUP_KEYS = conventions.PHYSICAL_OUTPUTS.backup_keys

#: rclone's exit status for a run that read nothing under
#: `--error-on-no-transfer` ("List of exit codes" in rclone's documentation).
NOTHING_READ = 9

#: The HTTP statuses B2's S3-compatible API refuses a key with: 401 for a
#: credential it does not accept, 403 for a call the key may not make, which
#: covers a signature made with another secret. rclone prints each failed
#: request's status (`StatusCode: 403,`) beside the S3 code.
REFUSED_STATUSES = frozenset({401, 403})
STATUS_PRINTED = re.compile(r'StatusCode: (\d{3}),')


def scope_key(outputs: Mapping[str, object], scope: str, *, stack: str) -> b2.AppKey:
    """The key of `scope` out of `physical`'s outputs (`derived.bucket_key`), never refused by its content."""
    fields = derived.bucket_key(outputs.get(BACKUP_KEYS), scope, physical=stack)
    field_of = {half: name for name, half in derived.WRITER_KEY_HALVES.items()}
    return b2.AppKey(key_id=fields[field_of['id']], key=fields[field_of['secret']])


def environment(key: b2.AppKey) -> dict[str, str]:
    """The environment rclone runs in: this process's, with the remote on the account and `key`, and no other rclone setting."""
    inherited = {name: value for name, value in os.environ.items() if not name.startswith('RCLONE_')}
    halves = {bucket.ACCESS_KEY_ID: key.key_id, bucket.SECRET_ACCESS_KEY: key.key}
    return inherited | bucket.remote(conventions.B2_ACCOUNT) | halves


def run(
    arguments: Sequence[str], environment: Mapping[str, str], *, scope: str, what: str, refused: str | None = None
) -> str:
    """One rclone run under the key of `scope`; its standard output, or a refusal naming `what` and rclone's last line.

    A refusal status is refused with `refused` where the caller knows a
    cause beside the key's, and as the key of `scope` refused otherwise.
    """
    try:
        done = subprocess.run([RCLONE, *arguments], env=dict(environment), capture_output=True, text=True, check=False)
    except FileNotFoundError as exc:
        raise Refused(f'{RCLONE} is not on PATH: mise.toml pins it, so run this under `mise x`') from exc
    if done.returncode == 0:
        return done.stdout
    said = [line for line in done.stderr.splitlines() if line.strip()]
    last = said[-1] if said else 'no output'
    if done.returncode == NOTHING_READ:
        raise Refused(f'the bucket no longer holds {what}: {RCLONE} read nothing')
    if {int(status) for status in STATUS_PRINTED.findall(done.stderr)} & REFUSED_STATUSES:
        refused = refused or f"B2 refused the key of `{scope}`, in `physical`'s `{BACKUP_KEYS}`, for {what}"
        raise Refused(f'{refused}: {last}')
    raise Refused(f'{what} failed with exit {done.returncode}: {last}')
