"""Unit tests for the KMS signer (task 4, requirements 2.1, 2.2, 2.3, 4.3).

The boto3 KMS client is stubbed with botocore's Stubber so no real AWS call is
made. A local EC P-256 key stands in for the KMS key: it produces a real DER
ECDSA signature and a DER SubjectPublicKeyInfo public key, so the signer's
output can be verified locally.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import boto3
import pytest
from botocore.exceptions import ClientError
from botocore.stub import Stubber
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from provenance.kms import KmsSigner  # noqa: E402
from provenance.verify import verify_signature  # noqa: E402

KEY_ID = "arn:aws:kms:us-east-1:111122223333:key/abcd-efgh"


@pytest.fixture
def local_key():
    priv = ec.generate_private_key(ec.SECP256R1())
    return priv, priv.public_key()


@pytest.fixture
def kms_client():
    # region/creds are dummy; the Stubber intercepts every call.
    return boto3.client(
        "kms",
        region_name="us-east-1",
        aws_access_key_id="testing",
        aws_secret_access_key="testing",
    )


def _der_public_key(public_key) -> bytes:
    return public_key.public_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )


# Requirement 2.1 / 2.2: sign uses the right algorithm/message type and returns key_id.
def test_sign_uses_ecdsa_sha256_digest_and_returns_key_id(local_key, kms_client):
    priv, _ = local_key
    digest = hashlib.sha256(b"slice-content").digest()
    der_sig = priv.sign(digest, ec.ECDSA(utils.Prehashed(hashes.SHA256())))

    stubber = Stubber(kms_client)
    stubber.add_response(
        "sign",
        {"KeyId": KEY_ID, "Signature": der_sig, "SigningAlgorithm": "ECDSA_SHA_256"},
        expected_params={
            "KeyId": KEY_ID,
            "Message": digest,
            "MessageType": "DIGEST",
            "SigningAlgorithm": "ECDSA_SHA_256",
        },
    )
    with stubber:
        signer = KmsSigner(KEY_ID, kms_client)
        signature, key_id = signer.sign(digest)
    stubber.assert_no_pending_responses()

    assert key_id == KEY_ID
    assert signature == der_sig


# Round trip: the signature from sign() verifies against the key from get_public_key().
def test_sign_output_verifies_with_fetched_public_key(local_key, kms_client):
    priv, pub = local_key
    digest = hashlib.sha256(b"slice-content").digest()
    der_sig = priv.sign(digest, ec.ECDSA(utils.Prehashed(hashes.SHA256())))

    stubber = Stubber(kms_client)
    stubber.add_response(
        "sign",
        {"KeyId": KEY_ID, "Signature": der_sig},
        expected_params={
            "KeyId": KEY_ID,
            "Message": digest,
            "MessageType": "DIGEST",
            "SigningAlgorithm": "ECDSA_SHA_256",
        },
    )
    stubber.add_response(
        "get_public_key",
        {"KeyId": KEY_ID, "PublicKey": _der_public_key(pub)},
        expected_params={"KeyId": KEY_ID},
    )
    with stubber:
        signer = KmsSigner(KEY_ID, kms_client)
        signature, key_id = signer.sign(digest)
        fetched = signer.get_public_key(key_id)
    assert verify_signature(fetched, signature, digest) is True


# Requirement 4.3: public key fetched once per key id, then cached.
def test_public_key_fetched_once_and_cached(local_key, kms_client):
    _, pub = local_key
    stubber = Stubber(kms_client)
    # Only one get_public_key response queued; a second KMS call would raise.
    stubber.add_response(
        "get_public_key",
        {"KeyId": KEY_ID, "PublicKey": _der_public_key(pub)},
        expected_params={"KeyId": KEY_ID},
    )
    with stubber:
        signer = KmsSigner(KEY_ID, kms_client)
        first = signer.get_public_key(KEY_ID)
        second = signer.get_public_key(KEY_ID)
    stubber.assert_no_pending_responses()
    assert first is second


# Requirement 2.3: a KMS sign failure propagates (caller then skips persistence).
def test_sign_failure_raises(kms_client):
    digest = hashlib.sha256(b"slice-content").digest()
    stubber = Stubber(kms_client)
    stubber.add_client_error(
        "sign",
        service_error_code="KMSInternalException",
        service_message="boom",
        http_status_code=500,
    )
    with stubber:
        signer = KmsSigner(KEY_ID, kms_client)
        with pytest.raises(ClientError):
            signer.sign(digest)


def test_non_ec_public_key_rejected(kms_client):
    from cryptography.hazmat.primitives.asymmetric import rsa

    rsa_pub = rsa.generate_private_key(public_exponent=65537, key_size=2048).public_key()
    der = rsa_pub.public_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    stubber = Stubber(kms_client)
    stubber.add_response(
        "get_public_key",
        {"KeyId": KEY_ID, "PublicKey": der},
        expected_params={"KeyId": KEY_ID},
    )
    with stubber:
        signer = KmsSigner(KEY_ID, kms_client)
        with pytest.raises(ValueError):
            signer.get_public_key(KEY_ID)
