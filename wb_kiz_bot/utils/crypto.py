import base64
import os
from typing import Tuple
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


def _get_key() -> bytes:
    key_hex = os.getenv("ENCRYPTION_KEY", "").strip()
    if not key_hex:
        raise RuntimeError("ENCRYPTION_KEY is required for token encryption")
    key: bytes
    try:
        key = bytes.fromhex(key_hex)
    except ValueError:
        # allow base64 encoded keys; fallback to urlsafe if needed
        try:
            key = base64.b64decode(key_hex, validate=True)
        except Exception:
            try:
                key = base64.urlsafe_b64decode(key_hex + "=" * (-len(key_hex) % 4))
            except Exception as exc:
                raise RuntimeError("ENCRYPTION_KEY must be hex or base64 encoded") from exc
    if len(key) not in (16, 24, 32):
        raise RuntimeError("ENCRYPTION_KEY must decode to 16/24/32 bytes (AES-128/192/256)")
    return key


def encrypt_token(plaintext: str) -> str:
    key = _get_key()
    aes = AESGCM(key)
    import os as _os
    nonce = _os.urandom(12)
    ct = aes.encrypt(nonce, plaintext.encode("utf-8"), None)
    return (nonce + ct).hex()


def decrypt_token(cipher_hex: str) -> str:
    key = _get_key()
    raw = bytes.fromhex(cipher_hex)
    nonce, ct = raw[:12], raw[12:]
    aes = AESGCM(key)
    pt = aes.decrypt(nonce, ct, None)
    return pt.decode("utf-8")
