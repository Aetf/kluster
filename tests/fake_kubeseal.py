"""A `kubeseal` that seals nothing, for the cases about where a ciphertext lands and what it was sealed from.

`sealing.Sealer` runs `kubeseal` through the `Kubeseal` it is handed, once
for each key, with the key's plaintext on standard input. This stand-in
answers each run with a ciphertext that names that plaintext,
`AgB-sealed-<plaintext>`, so a case that reads back what was written can
tell which value reached which place. What `kubeseal` itself makes of its
arguments is held against the real binary in `tests/test_sealing.py`.

The other half is `--recovery-unseal`, which `sealing.refusal` asks whether a
ciphertext opens under a private key. A real ciphertext is bound to the key
it was sealed to and to the label its scope makes of a name and a namespace;
`sealed_to` makes a stand-in that names both, and `recovery_unseal` opens it
only under that key and as a SealedSecret whose metadata makes that label,
refusing as the real tool does, with a non-zero exit (`sealing.ToolRefused`).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.types import PublicKeyTypes

from kluster import conventions
from kluster.scripts.credentials import sealing


def sealed_as_marked(args: Sequence[str], *, stdin: str | None) -> str:
    """Seals nothing: a ciphertext stand-in that names what it was given, so a seal reaches the write it feeds."""
    del args
    return f'AgB-sealed-{stdin}\n'


def _fingerprint(key: PublicKeyTypes) -> str:
    der = key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return hashlib.sha256(der).hexdigest()


def _label(namespace: str, name: str, scope: str) -> str:
    """The label a ciphertext is bound to, as the controller makes it of the scope (`EncryptionLabel`)."""
    return namespace if scope == conventions.sealed.SealingScope.NAMESPACE_WIDE.value else f'{namespace}/{name}'


def sealed_to(certificate: str, value: conventions.sealed.SealedValue) -> str:
    """A ciphertext stand-in for `value`, bound to the key `certificate` certifies and to the label of its scope."""
    key = x509.load_pem_x509_certificate(certificate.encode()).public_key()
    return f'AgB-for-{_fingerprint(key)}:{_label(value.namespace, value.name, value.scope.value)}'


def recovery_unseal(args: Sequence[str], *, stdin: str | None) -> str:
    """`kubeseal --recovery-unseal`: opens a `sealed_to` stand-in under its key and its label, and refuses anything else."""
    assert '--recovery-unseal' in args, f'not a recovery: {list(args)}'
    assert stdin is not None, 'a SealedSecret comes on standard input'
    key_file = Path(args[list(args).index('--recovery-private-key') + 1])
    private = serialization.load_pem_private_key(key_file.read_bytes(), password=None)
    manifest = cast('dict[str, object]', json.loads(stdin))
    metadata = cast('dict[str, object]', manifest['metadata'])
    annotations = cast('Mapping[str, str]', metadata.get('annotations') or {})
    scope = next(
        (
            scope.value
            for scope in conventions.sealed.SealingScope
            if annotations.get(f'sealedsecrets.bitnami.com/{scope.value}') == 'true'
        ),
        conventions.sealed.SealingScope.STRICT.value,
    )
    label = _label(str(metadata['namespace']), str(metadata['name']), scope)
    encrypted = cast('dict[str, str]', cast('dict[str, object]', manifest['spec'])['encryptedData'])
    wanted = f'AgB-for-{_fingerprint(private.public_key())}:{label}'
    if any(ciphertext != wanted for ciphertext in encrypted.values()):
        raise sealing.ToolRefused('kubeseal refused: no key could decrypt secret')
    return json.dumps({'kind': 'Secret', 'data': dict.fromkeys(encrypted, 'opened')})
