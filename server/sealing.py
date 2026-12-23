"""
The few pieces of cryptography HedgeDoc needs, on top of the cryptography package.
Data is encrypted with AES-256-GCM. A key can be handed to a person through their public key (X25519),
which is how a document is shared with someone who is not signed in at that moment.
"""

import hashlib
import os
from typing import Optional

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

NONCE = 12


def new_key() -> bytes:
    return os.urandom(32)


def derive(secret: bytes, purpose: str, salt: Optional[bytes] = None) -> bytes:
    """A key for one purpose out of a secret that nobody can guess. Not for passwords."""
    return HKDF(SHA256(), 32, salt, purpose.encode()).derive(secret)


def seal(key: bytes, data: bytes, about: str) -> bytes:
    """`about` says what the data is: it opens only under the same words, so it cannot be put elsewhere."""
    nonce = os.urandom(NONCE)
    return nonce + AESGCM(key).encrypt(nonce, data, about.encode())


def unseal(key: bytes, sealed: bytes, about: str) -> Optional[bytes]:
    """None if the key is wrong or the data was changed."""
    try:
        return AESGCM(key).decrypt(sealed[:NONCE], sealed[NONCE:], about.encode())
    except (InvalidTag, ValueError):
        return None


def public_of(private: bytes) -> bytes:
    return X25519PrivateKey.from_private_bytes(private).public_key().public_bytes_raw()


def seal_for(public: bytes, data: bytes, about: str) -> bytes:
    """Only the holder of the private key can open it, not even the one who sealed it."""
    once = X25519PrivateKey.generate()
    mine = once.public_key().public_bytes_raw()
    shared = once.exchange(X25519PublicKey.from_public_bytes(public))
    return mine + seal(derive(shared, "handover", mine + public), data, about)


def unseal_with(private: bytes, sealed: bytes, about: str) -> Optional[bytes]:
    theirs = sealed[:32]
    try:
        shared = X25519PrivateKey.from_private_bytes(private).exchange(X25519PublicKey.from_public_bytes(theirs))
    except ValueError:
        return None
    return unseal(derive(shared, "handover", theirs + public_of(private)), sealed[32:], about)


def key_from_password(password: str, salt: bytes, cost: dict) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, dklen=32, **cost)
