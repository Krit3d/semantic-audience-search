import json
import secrets
import socket

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request

from src.api.dependencies import get_db
from src.api.services.bridgit_inbound import (
    MAX_WEBHOOK_MEDIA,
    _normalize_inbound_payload,
    _save_webhook_media,
    process_inbound_event,
)
from src.db.database import Database

MAX_WEBHOOK_BODY = 1 * 1024 * 1024

router = APIRouter(prefix="/webhooks", tags=["CRM Webhooks"])


@router.post("/bridgit")
@router.post("/inbound")
async def inbound_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    db: Database = Depends(get_db),
) -> dict[str, str]:
    settings = request.app.state.settings
    secret = request.headers.get("x-webhook-secret")
    if not settings.bridgit_api_key or not secret or not secrets.compare_digest(secret, settings.bridgit_api_key):
        raise HTTPException(status_code=401, detail="Invalid webhook secret")
    try:
        declared_length = int(request.headers.get("content-length", "0") or 0)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid Content-Length")
    if declared_length < 0:
        raise HTTPException(status_code=400, detail="Invalid Content-Length")
    if declared_length > MAX_WEBHOOK_BODY:
        raise HTTPException(status_code=413, detail="Webhook body too large")
    body_chunks: list[bytes] = []
    body_size = 0
    async for chunk in request.stream():
        body_size += len(chunk)
        if body_size > MAX_WEBHOOK_BODY:
            raise HTTPException(status_code=413, detail="Webhook body too large")
        body_chunks.append(chunk)
    raw_body = b"".join(body_chunks)
    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(status_code=400, detail="Invalid JSON body")
    if isinstance(payload, dict):
        background_tasks.add_task(process_inbound_event, db, payload, settings)
    return {"status": "ok"}


__all__ = [
    "MAX_WEBHOOK_MEDIA",
    "_normalize_inbound_payload",
    "_save_webhook_media",
    "inbound_webhook",
    "process_inbound_event",
    "router",
]
