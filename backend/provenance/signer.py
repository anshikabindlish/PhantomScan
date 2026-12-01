"""Signer interface used by the sealer.

The sealer depends only on this interface, so production code can use AWS KMS
while tests inject a local ECDSA key. Both sign an already-computed digest
(Prehashed SHA-256) and expose the public key for local verification.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from cryptography.hazmat.primitives.asymmetric.ec import EllipticCurvePublicKey


class Signer(ABC):
    """Signs a 32-byte digest and provides public keys for verification."""

    @abstractmethod
    def sign(self, digest: bytes) -> tuple[bytes, str]:
        """Return (DER ECDSA signature, key_id) for the given digest."""

    @abstractmethod
    def get_public_key(self, key_id: str) -> EllipticCurvePublicKey:
        """Return the P-256 public key for key_id (cached by the implementation)."""
