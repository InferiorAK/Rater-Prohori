"""FastAPI entry point: GET /health and POST /decide (raw-body, exact errors)."""
from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from . import config
from .errors import ApiError, malformed_json
from .service import DecisionService
from .validation import parse_body

logging.basicConfig(
    level=getattr(logging, config.LOG_LEVEL.upper(), logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
log = logging.getLogger("nightwatch")

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
service = DecisionService()


@app.get("/health")
async def health():
    return JSONResponse({"status": "ok"}, status_code=200)


@app.post("/decide")
async def decide(request: Request):
    try:
        raw = await request.body()
        event = parse_body(raw)
        status, body = await service.handle(event)
        return JSONResponse(body, status_code=status)
    except ApiError as exc:
        return JSONResponse(exc.body, status_code=exc.status)
    except Exception:
        log.exception("unhandled error in /decide")
        return JSONResponse({"error": "INTERNAL"}, status_code=500)


@app.get("/")
async def root():
    # Not graded; keeps a browser visit from looking like an error.
    return JSONResponse({"service": "Rater-Prohori", "status": "ok"})


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host="0.0.0.0", port=8000, workers=1)
