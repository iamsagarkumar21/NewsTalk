import base64
import importlib.util
import json
import urllib.parse
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from newtalk.telephony.exotel import ExotelProvider

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "exotel_spike.py"


@pytest.fixture
def spike(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("exotel_spike", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "OUT", tmp_path / "spike.jsonl")
    module.STATE.update({"t_dial": None, "close_after": None})
    return module


def test_connect_form_uses_the_same_fields_as_the_production_client(spike):
    seen = {}

    def handler(request: httpx.Request):
        seen["fields"] = dict(urllib.parse.parse_qsl(request.content.decode()))
        return httpx.Response(200, json={"Call": {"Sid": "CA1"}})

    provider = ExotelProvider(
        "acme",
        "K",
        "T",
        "0801",
        "https://x.example",
        "k",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    provider.place_call(to_e164="+919876543210", token="tok", attempt_id=1)
    form = spike.build_connect_form("+919876543210", "0801", "https://x.example")
    assert set(form) == set(seen["fields"])
    assert form["StreamType"] == "bidirectional" and form["StreamUrl"].startswith(
        "wss://x.example/ws/spike/"
    )


def test_numbers_are_masked_in_every_record(spike, capsys):
    spike.record("x", to="+919876543210", other="9123456789012")
    printed = capsys.readouterr().out + spike.OUT.read_text()
    assert (
        "9876543210" not in printed
        and "9123456789012" not in printed
        and "••210" in printed
    )


def test_server_logs_start_echoes_media_and_marks(spike):
    client = TestClient(spike.make_app())
    payload = base64.b64encode(b"\x01\x00" * 1600).decode()
    with client.websocket_connect("/ws/spike/1?sample-rate=16000&probe=hello") as ws:
        ws.send_text(
            json.dumps(
                {
                    "event": "start",
                    "stream_sid": "MZ1",
                    "start": {
                        "call_sid": "CA1",
                        "media_format": {"sample_rate": "16000"},
                    },
                }
            )
        )
        ws.send_text(
            json.dumps(
                {"event": "media", "stream_sid": "MZ1", "media": {"payload": payload}}
            )
        )
        echoed = json.loads(ws.receive_text())
        assert echoed["event"] == "media" and echoed["media"]["payload"] == payload
        assert json.loads(ws.receive_text())["event"] == "mark"
        ws.send_text(
            json.dumps(
                {"event": "mark", "stream_sid": "MZ1", "mark": {"name": "spike-1"}}
            )
        )
        ws.send_text(json.dumps({"event": "stop", "stream_sid": "MZ1"}))
    kinds = [json.loads(line)["kind"] for line in spike.OUT.read_text().splitlines()]
    assert {"ws_open", "start_event", "first_media", "mark_echo"} <= set(kinds)


def test_status_callback_is_recorded(spike):
    client = TestClient(spike.make_app())
    r = client.post(
        "/status?k=spike",
        json={"CallSid": "CA1", "Status": "completed", "ConversationDuration": 12},
    )
    assert r.status_code == 200
    assert "status_callback" in spike.OUT.read_text()


def test_dry_run_places_no_call_and_requires_credentials(spike, monkeypatch, capsys):
    for name in (
        "EXOTEL_SID",
        "EXOTEL_API_KEY",
        "EXOTEL_API_TOKEN",
        "EXOTEL_CALLER_ID",
        "SPIKE_TO",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(spike, "load_env", lambda: None)
    assert spike.main(["x", "--public", "https://t.example", "--dry-run"]) == 2
    for name, value in (
        ("EXOTEL_SID", "s"),
        ("EXOTEL_API_KEY", "k"),
        ("EXOTEL_API_TOKEN", "t"),
        ("EXOTEL_CALLER_ID", "0801"),
        ("SPIKE_TO", "+919876543210"),
    ):
        monkeypatch.setenv(name, value)
    assert spike.main(["x", "--public", "https://t.example", "--dry-run"]) == 0
    assert "request_form" in capsys.readouterr().out
