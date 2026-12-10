import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from kartam_server import app as gateway
from kartam_server.devices import DeviceRegistry, TokenSigner, bearer


@pytest.fixture
def auth(tmp_path, monkeypatch):
    reg = DeviceRegistry(tmp_path / "devices.json")
    key = reg.add("laptop-1", "test laptop")
    monkeypatch.setattr(gateway, "devices", reg)
    monkeypatch.setattr(gateway, "signer", TokenSigner(b"s" * 32, ttl_s=60))
    return reg, key


def token_for(client, device, key):
    return client.post("/v1/token", headers={"Authorization": f"Bearer {key}",
                                             "X-Kartam-Device": device})


def test_device_key_buys_a_session_token(auth):
    _, key = auth
    client = TestClient(gateway.app)
    r = token_for(client, "laptop-1", key)
    assert r.status_code == 200 and r.json()["expires_in"] == 60
    tok = r.json()["token"]
    with client.websocket_connect("/v1/session", headers={"Authorization": f"Bearer {tok}"}) as ws:
        ws.send_json({"type": "hello", "client_version": "test"})
        assert ws.receive_json()["type"] == "status"


def test_wrong_key_revoked_device_and_missing_token_are_refused(auth):
    reg, key = auth
    client = TestClient(gateway.app)
    assert token_for(client, "laptop-1", "kd_wrong").status_code == 401
    assert token_for(client, "nobody", key).status_code == 401
    with pytest.raises(WebSocketDisconnect), client.websocket_connect("/v1/session") as ws:
        ws.receive_json()
    with pytest.raises(WebSocketDisconnect), client.websocket_connect(
            "/v1/session", headers={"Authorization": "Bearer forged.token"}) as ws:
        ws.receive_json()
    reg.revoke("laptop-1")
    assert token_for(client, "laptop-1", key).status_code == 401


def test_tokens_expire_and_cannot_be_altered():
    signer = TokenSigner(b"k" * 32, ttl_s=60)
    tok, _ = signer.issue("laptop-1", now=1000)
    assert signer.verify(tok, now=1030).device == "laptop-1"
    assert signer.verify(tok, now=1061) is None
    body, sig = tok.split(".")
    assert signer.verify(f"{body}x.{sig}", now=1030) is None
    assert TokenSigner(b"other" * 8).verify(tok, now=1030) is None


def test_keys_are_stored_hashed(tmp_path):
    reg = DeviceRegistry(tmp_path / "d.json")
    key = reg.add("pc-2")
    assert key not in (tmp_path / "d.json").read_text()
    with pytest.raises(ValueError):
        reg.add("pc-2")
    with pytest.raises(ValueError):
        reg.add("Bad Id!")


def test_bearer_header():
    assert bearer("Bearer abc") == "abc"
    assert bearer("bearer  abc ") == "abc"
    assert bearer("Basic abc") is None and bearer(None) is None
