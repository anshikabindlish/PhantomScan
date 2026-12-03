"""Free local signer: an ECDSA P-256 key in a PEM file instead of AWS KMS.

Same algorithm as the KMS signer (ECDSA over an already-computed SHA-256
digest, DER signature), so the ledger format and verification are identical.
The key is created on first use with file mode 0600 and must never be
committed; it lives in ``backend/data/`` (gitignored) next to the ledger.

The key id is ``local:<first 16 hex chars of SHA-256(public key DER)>``, so a
seal made with one key can never be checked against a different key.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import Prehashed

from .signer import Signer


def _key_id(public_key: ec.EllipticCurvePublicKey) -> str:
    der = public_key.public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return "local:" + hashlib.sha256(der).hexdigest()[:16]


def load_or_create_key(path: Path) -> ec.EllipticCurvePrivateKey:
    """Load the P-256 private key at ``path``, creating it (0600) if absent."""
    path = Path(path)
    if path.exists():
        key = serialization.load_pem_private_key(path.read_bytes(), password=None)
        if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(
            key.curve, ec.SECP256R1
        ):
            raise ValueError(f"{path} is not an ECDSA P-256 private key")
        return key

    path.parent.mkdir(parents=True, exist_ok=True)
    key = ec.generate_private_key(ec.SECP256R1())
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    # O_EXCL: if another process created it a moment ago, use theirs instead.
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return load_or_create_key(path)
    with os.fdopen(fd, "wb") as fh:
        fh.write(pem)
    return key


class LocalSigner(Signer):
    """Signs digests with a local P-256 key; verifies only its own key id."""

    def __init__(self, key_path: Path) -> None:
        self._key = load_or_create_key(Path(key_path))
        self._public_key = self._key.public_key()
        self._key_id = _key_id(self._public_key)

    @property
    def key_id(self) -> str:
        return self._key_id

    def sign(self, digest: bytes) -> tuple[bytes, str]:
        if len(digest) != 32:
            raise ValueError("expected a 32-byte SHA-256 digest")
        signature = self._key.sign(digest, ec.ECDSA(Prehashed(hashes.SHA256())))
        return signature, self._key_id

    def get_public_key(self, key_id: str) -> ec.EllipticCurvePublicKey:
        if key_id != self._key_id:
            raise KeyError(f"seal was made with key {key_id}, not this key ({self._key_id})")
        return self._public_key
