"""AWS KMS signer implementing the Signer interface.

Signs an already-computed SHA-256 digest with an asymmetric ECC_NIST_P256 key
using SigningAlgorithm ECDSA_SHA_256 and MessageType DIGEST (requirement 2.1).
The signing key id is configured and returned with each signature (requirement
2.2). Public keys are fetched from KMS once per key id and cached as parsed
cryptography keys so the verify path never calls KMS (requirement 4.3).
"""

from __future__ import annotations

from cryptography.hazmat.primitives.asymmetric.ec import EllipticCurvePublicKey
from cryptography.hazmat.primitives.serialization import load_der_public_key

from .signer import Signer

_SIGNING_ALGORITHM = "ECDSA_SHA_256"
_MESSAGE_TYPE = "DIGEST"


class KmsSigner(Signer):
    """Signer backed by AWS KMS asymmetric ECC_NIST_P256 keys."""

    def __init__(self, key_id: str, kms_client) -> None:
        """key_id is the configured signing key; kms_client is a boto3 KMS client."""
        self._key_id = key_id
        self._client = kms_client
        self._public_keys: dict[str, EllipticCurvePublicKey] = {}

    def sign(self, digest: bytes) -> tuple[bytes, str]:
        """Sign the prehashed digest via KMS, returning (DER signature, key_id).

        Any boto3/KMS error propagates so the caller does not persist a ledger
        entry (requirement 2.3).
        """
        response = self._client.sign(
            KeyId=self._key_id,
            Message=digest,
            MessageType=_MESSAGE_TYPE,
            SigningAlgorithm=_SIGNING_ALGORITHM,
        )
        return response["Signature"], self._key_id

    def get_public_key(self, key_id: str) -> EllipticCurvePublicKey:
        """Return the cached P-256 public key for key_id, fetching once per id."""
        cached = self._public_keys.get(key_id)
        if cached is not None:
            return cached

        response = self._client.get_public_key(KeyId=key_id)
        public_key = load_der_public_key(response["PublicKey"])
        if not isinstance(public_key, EllipticCurvePublicKey):
            raise ValueError(f"KMS key {key_id} is not an elliptic-curve key")
        self._public_keys[key_id] = public_key
        return public_key
