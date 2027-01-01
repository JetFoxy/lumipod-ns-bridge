import base64
import json

import pytest
from Crypto.Cipher import PKCS1_v1_5
from Crypto.PublicKey import RSA

import lumipod2ns.envelope as envelope_module
from lumipod2ns.envelope import EnvelopeError, decrypt_envelope, encrypt_request
from lumipod2ns.keys import RSA_PRIVATE_KEY_B64, RSA_PUBLIC_KEY_B64

CHUNK_MAX = 117


def _load_public_key() -> RSA.RsaKey:
    return RSA.import_key(base64.b64decode(RSA_PUBLIC_KEY_B64))


def _load_private_key() -> RSA.RsaKey:
    return RSA.import_key(base64.b64decode("".join(RSA_PRIVATE_KEY_B64.split())))


def _encrypt_like_vendor(plain: bytes) -> str:
    # The vendor app's embedded PUBLIC_KEY is the request-encryption key and
    # does not form a keypair with its embedded PRIVATE_KEY (see pinned test
    # below). Vendor responses are encrypted by a server-side key whose public
    # half matches the app's PRIVATE_KEY, so the round-trip encrypts with the
    # public half derived from PRIVATE_KEY using the vendor's exact chunking.
    key = _load_private_key().public_key()
    cipher = PKCS1_v1_5.new(key)
    chunk_size = key.size_in_bytes() - 11
    assert chunk_size == CHUNK_MAX
    chunks = [
        cipher.encrypt(plain[i : i + chunk_size])
        for i in range(0, len(plain), chunk_size)
    ]
    return base64.b64encode(b"".join(chunks)).decode()


def test_decrypt_envelope_round_trip_chunked():
    original = {
        "code": 200,
        "data": {
            "records": [
                {"id": i, "value": "lumipod-payload-" + ("x" * 30)}
                for i in range(5)
            ],
            "note": "y" * 200,
        },
    }
    plain = json.dumps(original).encode()
    assert len(plain) > CHUNK_MAX * 2
    body = json.dumps({"encryptData": _encrypt_like_vendor(plain)}).encode()

    assert decrypt_envelope(body, encrypted=True) == original


def test_decrypt_envelope_single_chunk():
    original = {"code": 0, "msg": "ok"}
    plain = json.dumps(original).encode()
    assert len(plain) <= CHUNK_MAX
    body = json.dumps({"encryptData": _encrypt_like_vendor(plain)}).encode()

    assert decrypt_envelope(body, encrypted=True) == original


def test_plain_json_passthrough():
    original = {"code": 0, "data": {"pending": True}}
    body = json.dumps(original).encode()

    assert decrypt_envelope(body, encrypted=False) == original


@pytest.mark.parametrize("encrypted", [False, True])
def test_plain_body_without_encrypt_data_passes_through(encrypted):
    original = {"code": 803, "msg": "session expired"}
    body = json.dumps(original).encode()

    assert decrypt_envelope(body, encrypted=encrypted) == original


def test_encrypted_true_invalid_base64_raises():
    body = b'{"encryptData":"not base64 !!!"}'

    with pytest.raises(EnvelopeError):
        decrypt_envelope(body, encrypted=True)


def test_encrypted_true_bad_ciphertext_raises():
    key = _load_public_key()
    bad = base64.b64encode(b"\x00" * key.size_in_bytes()).decode()
    body = json.dumps({"encryptData": bad}).encode()

    with pytest.raises(EnvelopeError):
        decrypt_envelope(body, encrypted=True)


def test_encrypted_true_truncated_ciphertext_raises():
    body = json.dumps({"encryptData": base64.b64encode(b"short").decode()}).encode()

    with pytest.raises(EnvelopeError):
        decrypt_envelope(body, encrypted=True)


def test_encrypted_true_empty_encrypt_data_raises():
    body = b'{"encryptData":""}'

    with pytest.raises(EnvelopeError):
        decrypt_envelope(body, encrypted=True)


def test_encrypted_true_non_string_encrypt_data_raises():
    body = b'{"encryptData":{"nested":true}}'

    with pytest.raises(EnvelopeError):
        decrypt_envelope(body, encrypted=True)


def test_encrypted_true_decrypted_not_json_raises():
    body = json.dumps({"encryptData": _encrypt_like_vendor(b"not-json")}).encode()

    with pytest.raises(EnvelopeError):
        decrypt_envelope(body, encrypted=True)


def test_encrypted_true_decrypted_json_non_dict_raises():
    body = json.dumps({"encryptData": _encrypt_like_vendor(b"[1,2,3]")}).encode()

    with pytest.raises(EnvelopeError):
        decrypt_envelope(body, encrypted=True)


@pytest.mark.parametrize("body", [b"", b"not json", b"[]", b"123"])
def test_plain_body_malformed_raises(body):
    with pytest.raises(EnvelopeError):
        decrypt_envelope(body, encrypted=False)


def _patch_public_key(monkeypatch):
    monkeypatch.setattr(
        envelope_module, "_public_key", lambda: _load_private_key().public_key()
    )


def test_encrypt_request_round_trips_with_matching_key(monkeypatch):
    _patch_public_key(monkeypatch)
    original = {"username": "lumipod-user", "password": "placeholder-password"}

    envelope = encrypt_request(original)

    assert set(envelope) == {"encryptData"}
    body = json.dumps(envelope).encode()
    assert decrypt_envelope(body, encrypted=True) == original


def test_encrypt_request_uses_vendor_public_key_single_block():
    envelope = encrypt_request({"username": "u", "password": "p"})

    assert set(envelope) == {"encryptData"}
    raw = base64.b64decode(envelope["encryptData"])
    assert len(raw) == 128


def test_encrypt_request_chunks_body_over_117_bytes(monkeypatch):
    _patch_public_key(monkeypatch)
    original = {"note": "x" * 300}

    envelope = encrypt_request(original)

    raw = base64.b64decode(envelope["encryptData"])
    assert len(raw) == 3 * 128
    assert decrypt_envelope(json.dumps(envelope).encode(), encrypted=True) == original


def test_encrypt_request_real_key_chunks_long_body():
    raw = base64.b64decode(encrypt_request({"note": "x" * 300})["encryptData"])

    assert len(raw) == 3 * 128


def test_keys_importable():
    pub = _load_public_key()
    priv = _load_private_key()
    assert pub.size_in_bytes() == 128
    assert priv.size_in_bytes() == 128
    # Vendor embeds two independent 1024-bit keys: PUBLIC_KEY encrypts request
    # bodies, PRIVATE_KEY decrypts response bodies encrypted by the server.
    assert pub.n != priv.n


def test_vendor_public_key_body_is_rejected_by_private_key_decrypt():
    key = _load_public_key()
    cipher = PKCS1_v1_5.new(key)
    plain = json.dumps({"code": 0}).encode()
    token = base64.b64encode(cipher.encrypt(plain)).decode()
    body = json.dumps({"encryptData": token}).encode()

    with pytest.raises(EnvelopeError):
        decrypt_envelope(body, encrypted=True)
