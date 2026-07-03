"""Ok Agent 微信扫码 onboarding API 状态机测试（mock iLink，非上游）。"""
import asyncio

import pytest
from starlette.testclient import TestClient

from hermes_cli import web_server
import gateway.platforms.weixin as weixin_mod


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(web_server, "_weixin_onboarding_sessions", {})
    return TestClient(web_server.app)


def _auth():
    return {"X-Hermes-Session-Token": web_server._SESSION_TOKEN}


def _start(client, monkeypatch, qr=("qrval-1", "https://ilink/qr-1")):
    async def fake_fetch():
        return qr

    monkeypatch.setattr(web_server, "_weixin_fetch_qr", fake_fetch)
    resp = client.post("/api/messaging/weixin/onboarding/start", headers=_auth())
    assert resp.status_code == 200
    return resp.json()


def _mock_status(monkeypatch, payload):
    async def fake_api_get(session, *, base_url, endpoint, timeout_ms):
        return payload

    monkeypatch.setattr(weixin_mod, "_api_get", fake_api_get)


def test_start_returns_qr(client, monkeypatch):
    body = _start(client, monkeypatch)
    assert body["qr_url"] == "https://ilink/qr-1"
    assert body["onboarding_id"]


def test_status_wait_and_scanned(client, monkeypatch):
    oid = _start(client, monkeypatch)["onboarding_id"]

    _mock_status(monkeypatch, {"status": "wait"})
    assert client.get(f"/api/messaging/weixin/onboarding/{oid}", headers=_auth()).json()["status"] == "wait"

    _mock_status(monkeypatch, {"status": "scaned"})
    assert client.get(f"/api/messaging/weixin/onboarding/{oid}", headers=_auth()).json()["status"] == "scanned"


def test_expired_refreshes_then_gives_up(client, monkeypatch):
    oid = _start(client, monkeypatch)["onboarding_id"]
    _mock_status(monkeypatch, {"status": "expired"})

    for i in range(web_server._WEIXIN_QR_MAX_REFRESH):
        async def fake_fetch(i=i):
            return (f"qrval-{i + 2}", f"https://ilink/qr-{i + 2}")

        monkeypatch.setattr(web_server, "_weixin_fetch_qr", fake_fetch)
        resp = client.get(f"/api/messaging/weixin/onboarding/{oid}", headers=_auth())
        assert resp.json()["status"] == "refreshed"
        assert resp.json()["qr_url"] == f"https://ilink/qr-{i + 2}"

    resp = client.get(f"/api/messaging/weixin/onboarding/{oid}", headers=_auth())
    assert resp.status_code == 410  # 超过刷新上限，要求重新开始


def test_confirmed_saves_credentials_and_restarts(client, monkeypatch):
    oid = _start(client, monkeypatch)["onboarding_id"]
    saved = {}
    monkeypatch.setattr(web_server, "_weixin_save_credentials", saved.update)
    monkeypatch.setattr(
        web_server,
        "_restart_gateway_after_weixin_onboarding",
        lambda: {"restart_started": True, "restart_pid": 1},
    )
    _mock_status(monkeypatch, {
        "status": "confirmed",
        "ilink_bot_id": "bot-1",
        "bot_token": "tok-1",
        "baseurl": "https://ilink-x",
        "ilink_user_id": "user-1",
    })

    body = client.get(f"/api/messaging/weixin/onboarding/{oid}", headers=_auth()).json()
    assert body["status"] == "confirmed"
    assert body["account_id"] == "bot-1"
    assert saved == {
        "account_id": "bot-1",
        "token": "tok-1",
        "base_url": "https://ilink-x",
        "user_id": "user-1",
    }

    # 幂等：再查直接返回 confirmed，不再触发 iLink 轮询
    _mock_status(monkeypatch, {"status": "wait"})
    again = client.get(f"/api/messaging/weixin/onboarding/{oid}", headers=_auth()).json()
    assert again["status"] == "confirmed"


def test_confirmed_with_incomplete_creds_is_502(client, monkeypatch):
    oid = _start(client, monkeypatch)["onboarding_id"]
    _mock_status(monkeypatch, {"status": "confirmed", "ilink_bot_id": "", "bot_token": ""})
    resp = client.get(f"/api/messaging/weixin/onboarding/{oid}", headers=_auth())
    assert resp.status_code == 502


def test_unknown_session_404(client):
    resp = client.get("/api/messaging/weixin/onboarding/nope", headers=_auth())
    assert resp.status_code == 404
