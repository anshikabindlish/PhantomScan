"""Local signature verification with the cryptography library.

The digest is already computed, so verification uses Prehashed SHA-256 and never
calls KMS (requirements 4.2, 4.3). Returns False on an invalid signature rather
than raising.
"""

from __future__ import annotations

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils
from cryptography.hazmat.primitives.asymmetric.ec import EllipticCurvePublicKey


def verify_signature(
    public_key: EllipticCurvePublicKey, signature: bytes, digest: bytes
) -> bool:
    """Return True if signature verifies over the prehashed digest."""
    try:
        public_key.verify(
            signature,
            digest,
            ec.ECDSA(utils.Prehashed(hashes.SHA256())),
        )
        return True
    except InvalidSignature:
        return False
