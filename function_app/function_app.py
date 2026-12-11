"""Azure Functions (Python v2 model) wrapper around the AP rules engine.

  POST /api/validate?code=<function key>   body = rules request (see ap_rules.engine)  -> decision JSON
  GET  /api/health                           anonymous                                 -> {"status": "ok", ...}
"""
import json
import logging

import azure.functions as func

from ap_rules import engine

app = func.FunctionApp()


def _json(body: dict, status: int = 200) -> func.HttpResponse:
    return func.HttpResponse(json.dumps(body), status_code=status, mimetype="application/json")


def validate(req: func.HttpRequest) -> func.HttpResponse:
    try:
        body = req.get_json()
    except ValueError:
        return _json({"error": "body is not valid JSON"}, 400)
    if not isinstance(body, dict):
        return _json({"error": "body must be a JSON object"}, 400)
    missing = [k for k in ("invoice", "settings") if not isinstance(body.get(k), dict)]
    if missing:
        return _json({"error": f"missing or invalid: {', '.join(missing)}"}, 400)
    result = engine.validate(body)
    # Log the decision only: no amounts, ABNs or supplier names.
    logging.info("validate route=%s level=%s codes=%s", result["route"], result["approverLevel"],
                 ",".join(r["code"] for r in result["reasons"]))
    return _json(result)


def health(req: func.HttpRequest) -> func.HttpResponse:
    return _json({"status": "ok", "rulesVersion": engine.RULES_VERSION})


# Register without rebinding the names, so tests can call validate()/health() directly.
app.route(route="validate", methods=["POST"], auth_level=func.AuthLevel.FUNCTION)(validate)
app.route(route="health", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)(health)
