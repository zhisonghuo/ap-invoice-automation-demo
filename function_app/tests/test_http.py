"""HTTP wrapper around the rules engine (POST /api/validate, GET /api/health)."""
import json

import azure.functions as func

import function_app as app_module
from test_engine_cases import REQUESTS

T1 = REQUESTS[0][0]
T7 = REQUESTS[6][0]


def post(body: bytes) -> func.HttpResponse:
    req = func.HttpRequest(method="POST", url="/api/validate", body=body, headers={"Content-Type": "application/json"})
    return app_module.validate(req)


def test_validate_returns_engine_result():
    res = post(json.dumps(T1).encode())
    assert res.status_code == 200
    assert res.mimetype == "application/json"
    out = json.loads(res.get_body())
    assert (out["route"], out["approverLevel"], out["rulesVersion"]) == ("post", 0, "1.0.0")


def test_validate_over_limit_goes_to_level_2():
    out = json.loads(post(json.dumps(T7).encode()).get_body())
    assert (out["route"], out["approverLevel"]) == ("approval", 2)


def test_bad_json_400():
    res = post(b"{not json")
    assert res.status_code == 400
    assert "error" in json.loads(res.get_body())


def test_missing_settings_400():
    body = {k: v for k, v in T1.items() if k != "settings"}
    res = post(json.dumps(body).encode())
    assert res.status_code == 400
    assert "settings" in json.loads(res.get_body())["error"]


def test_missing_invoice_400():
    body = {k: v for k, v in T1.items() if k != "invoice"}
    assert post(json.dumps(body).encode()).status_code == 400


def test_health_is_ok():
    res = app_module.health(func.HttpRequest(method="GET", url="/api/health", body=b""))
    assert res.status_code == 200
    assert json.loads(res.get_body()) == {"status": "ok", "rulesVersion": "1.0.0"}
