from __future__ import annotations

import base64
import binascii
import json
from functools import lru_cache

from Crypto.Cipher import PKCS1_v1_5
from Crypto.PublicKey import RSA

from lumipod2ns.keys import RSA_PRIVATE_KEY_B64, RSA_PUBLIC_KEY_B64


class EnvelopeError(ValueError):
    pass


@lru_cache(maxsize=1)
def _private_key() -> RSA.RsaKey:
    der = base64.b64decode("".join(RSA_PRIVATE_KEY_B64.split()))
    return RSA.import_key(der)


@lru_cache(maxsize=1)
def _public_key() -> RSA.RsaKey:
    return RSA.import_key(base64.b64decode("".join(RSA_PUBLIC_KEY_B64.split())))


def encrypt_request(body: dict) -> dict:
    key = _public_key()
    chunk_size = key.size_in_bytes() - 11
    plain = json.dumps(
        body, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    cipher = PKCS1_v1_5.new(key)
    chunks = [
        cipher.encrypt(plain[offset : offset + chunk_size])
        for offset in range(0, len(plain), chunk_size)
    ]
    token = base64.b64encode(b"".join(chunks)).decode("ascii")
    return {"encryptData": token}


def _decrypt_encrypt_data(token: object) -> str:
    if not isinstance(token, str) or not token:
        raise EnvelopeError("encryptData must be a non-empty base64 string")
    try:
        raw = base64.b64decode("".join(token.split()), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise EnvelopeError("encryptData is not valid base64") from exc

    key = _private_key()
    block_size = key.size_in_bytes()
    if not raw or len(raw) % block_size != 0:
        raise EnvelopeError("encryptData has invalid ciphertext length")

    cipher = PKCS1_v1_5.new(key)
    sentinel = object()
    parts: list[bytes] = []
    for offset in range(0, len(raw), block_size):
        chunk = raw[offset : offset + block_size]
        try:
            plain = cipher.decrypt(chunk, sentinel)
        except (ValueError, TypeError) as exc:
            raise EnvelopeError("encryptData failed PKCS#1 v1.5 decryption") from exc
        if plain is sentinel:
            raise EnvelopeError("encryptData failed PKCS#1 v1.5 decryption")
        parts.append(plain)

    try:
        return b"".join(parts).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise EnvelopeError("decrypted payload is not valid UTF-8") from exc


def decrypt_envelope(body: bytes, encrypted: bool) -> dict:
    try:
        parsed = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError, TypeError) as exc:
        raise EnvelopeError("response body is not valid JSON") from exc
    if not isinstance(parsed, dict):
        raise EnvelopeError("response body must be a JSON object")

    if not encrypted or "encryptData" not in parsed:
        return parsed

    plain = _decrypt_encrypt_data(parsed["encryptData"])
    try:
        payload = json.loads(plain)
    except json.JSONDecodeError as exc:
        raise EnvelopeError("decrypted payload is not valid JSON") from exc
    if not isinstance(payload, dict):
        raise EnvelopeError("decrypted payload must be a JSON object")
    return payload
