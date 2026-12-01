"""RS256 signing key. Set JWT_PRIVATE_KEY (PEM) so every replica and every restart uses the
same key. Without it a throwaway key is generated, which invalidates all tokens on restart."""
import hashlib
import json
import logging
import os

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

log = logging.getLogger("keys")


def _load():
    pem = os.getenv("JWT_PRIVATE_KEY")
    if pem:
        return serialization.load_pem_private_key(pem.replace("\\n", "\n").encode(), password=None)
    log.warning("JWT_PRIVATE_KEY not set: generated a temporary signing key")
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


PRIVATE_KEY = _load()
PUBLIC_KEY = PRIVATE_KEY.public_key()
KID = hashlib.sha256(
    PUBLIC_KEY.public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
).hexdigest()[:16]


def jwks() -> dict:
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(PUBLIC_KEY))
    jwk.update({"kid": KID, "alg": "RS256", "use": "sig"})
    return {"keys": [jwk]}


def sign(claims: dict) -> str:
    return jwt.encode(claims, PRIVATE_KEY, algorithm="RS256", headers={"kid": KID})


def verify(token: str) -> dict:
    return jwt.decode(token, PUBLIC_KEY, algorithms=["RS256"], options={"require": ["exp", "sub"]})
