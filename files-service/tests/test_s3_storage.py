from __future__ import annotations

import hashlib

import pytest

from src.repositories.s3_storage import EMPTY_PAYLOAD_HASH, S3Storage, S3StorageError

FIXED_TIME = ("20260805T120000Z", "20260805")


def make_storage(monkeypatch, **overrides) -> S3Storage:
    monkeypatch.setattr(S3Storage, "_timestamp_parts", staticmethod(lambda: FIXED_TIME))
    params = {
        "endpoint_url": "https://s3.example.com",
        "access_key": "AKIAEXAMPLE",
        "secret_key": "secret",
        "bucket": "priem",
        "region": "ru-1",
    }
    params.update(overrides)
    return S3Storage(**params)


def parse_authorization(request) -> dict[str, str]:
    _, _, params = request.headers["Authorization"].partition(" ")
    return dict(part.strip().split("=", 1) for part in params.split(","))


def test_unconfigured_storage_refuses_to_sign(monkeypatch):
    storage = make_storage(monkeypatch, secret_key="")
    assert storage.configured is False
    with pytest.raises(S3StorageError):
        storage._build_request("GET", "any/key")


def test_put_signs_payload_hash_and_content_type(monkeypatch):
    storage = make_storage(monkeypatch)
    body = b"file bytes"
    request = storage._build_request(
        "PUT",
        "avatar/abc.png",
        content=body,
        payload_hash=hashlib.sha256(body).hexdigest(),
        content_type="image/png",
    )

    assert str(request.url) == "https://s3.example.com/priem/avatar/abc.png"
    assert request.headers["x-amz-content-sha256"] == hashlib.sha256(body).hexdigest()
    assert request.headers["x-amz-date"] == FIXED_TIME[0]
    parts = parse_authorization(request)
    assert parts["Credential"] == f"AKIAEXAMPLE/{FIXED_TIME[1]}/ru-1/s3/aws4_request"

    assert parts["SignedHeaders"] == "content-type;host;x-amz-content-sha256;x-amz-date"


def test_get_signs_the_empty_payload_hash(monkeypatch):
    storage = make_storage(monkeypatch)
    request = storage._build_request("GET", "avatar/abc.png")
    assert request.headers["x-amz-content-sha256"] == EMPTY_PAYLOAD_HASH
    assert (
        parse_authorization(request)["SignedHeaders"]
        == "host;x-amz-content-sha256;x-amz-date"
    )


def test_copy_signs_the_copy_source_header(monkeypatch):
    storage = make_storage(monkeypatch)
    request = storage._build_request(
        "PUT",
        "broadcast/new.png",
        payload_hash=EMPTY_PAYLOAD_HASH,
        extra_headers={"x-amz-copy-source": "/priem/broadcast/old.png"},
    )
    assert request.headers["x-amz-copy-source"] == "/priem/broadcast/old.png"

    assert "x-amz-copy-source" in parse_authorization(request)["SignedHeaders"]


def test_signature_depends_on_the_secret(monkeypatch):
    first = make_storage(monkeypatch)._build_request("GET", "k")
    second = make_storage(monkeypatch, secret_key="other")._build_request("GET", "k")
    assert (
        parse_authorization(first)["Signature"]
        != parse_authorization(second)["Signature"]
    )


def test_signature_is_stable_for_the_same_request(monkeypatch):
    storage = make_storage(monkeypatch)
    first = storage._build_request("GET", "k")
    second = storage._build_request("GET", "k")
    assert (
        parse_authorization(first)["Signature"]
        == parse_authorization(second)["Signature"]
    )


def test_object_keys_are_unique_and_prefixed(monkeypatch):
    first = S3Storage.make_object_key("avatar", "фото.PNG")
    second = S3Storage.make_object_key("avatar", "фото.PNG")
    assert first.startswith("avatar/") and first.endswith(".PNG")
    assert first != second
    assert S3Storage.make_object_key(
        "broadcast", "a.pdf", prefix="broadcasts/42"
    ).startswith("broadcasts/42/")


def test_special_characters_in_keys_are_percent_encoded(monkeypatch):
    storage = make_storage(monkeypatch)
    request = storage._build_request("GET", "general/отчёт за 2026.pdf")
    assert " " not in str(request.url)
    assert "%D0" in str(request.url)
