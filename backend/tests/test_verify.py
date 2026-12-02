"""Unit tests for local signature verification (task 5, requirements 4.2, 4.3).

Signs a digest with a locally generated EC P-256 key (no KMS) and checks that a
valid signature verifies and a corrupted one returns False without raising.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from provenance.verify import verify_signature  # noqa: E402


def _keypair():
    priv = ec.generate_private_key(ec.SECP256R1())
    return priv, priv.public_key()


def _sign(priv, digest: bytes) -> bytes:
    return priv.sign(digest, ec.ECDSA(utils.Prehashed(hashes.SHA256())))


def test_valid_signature_verifies():
    priv, pub = _keypair()
    digest = hashlib.sha256(b"content").digest()
    assert verify_signature(pub, _sign(priv, digest), digest) is True


def test_corrupted_signature_returns_false():
    priv, pub = _keypair()
    digest = hashlib.sha256(b"content").digest()
    sig = bytearray(_sign(priv, digest))
    sig[-1] ^= 0x01
    assert verify_signature(pub, bytes(sig), digest) is False


def test_wrong_digest_returns_false():
    priv, pub = _keypair()
    digest = hashlib.sha256(b"content").digest()
    other = hashlib.sha256(b"different").digest()
    assert verify_signature(pub, _sign(priv, digest), other) is False


def test_wrong_public_key_returns_false():
    priv, _ = _keypair()
    _, other_pub = _keypair()
    digest = hashlib.sha256(b"content").digest()
    assert verify_signature(other_pub, _sign(priv, digest), digest) is False


def test_garbage_signature_returns_false():
    _, pub = _keypair()
    digest = hashlib.sha256(b"content").digest()
    assert verify_signature(pub, b"not-a-signature", digest) is False
