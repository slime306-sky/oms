"""Limits on how much data one request may carry."""

import json
from typing import Annotated, Any

from fastapi import HTTPException, status
from pydantic import AfterValidator, Field
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

# Free-text fields stored in unbounded TEXT columns.
LongText = Annotated[str, Field(max_length=5000)]

MAX_FORM_DEPTH = 6
MAX_FORM_CHARS = 20_000

_TOO_LARGE = "Request body is too large."


def _validate_form(value: dict[str, Any]) -> dict[str, Any]:
    # Depth first: serializing a hostile, very deeply nested value is itself expensive.
    level: list[Any] = [value]
    depth = 0
    while level:
        depth += 1
        if depth > MAX_FORM_DEPTH:
            raise ValueError(f"must not be nested more than {MAX_FORM_DEPTH} levels deep")
        level = [
            child
            for item in level
            for child in (item.values() if isinstance(item, dict) else item)
            if isinstance(child, (dict, list))
        ]
    if len(json.dumps(value, default=str)) > MAX_FORM_CHARS:
        raise ValueError(f"must not exceed {MAX_FORM_CHARS} characters of JSON")
    return value


BoundedForm = Annotated[dict[str, Any], AfterValidator(_validate_form)]


class BodySizeLimitMiddleware:
    """Stop reading a request once its body passes the limit for its content type.

    This runs before multipart parsing, so an oversized upload never fills the disk with
    temporary files.
    """

    def __init__(self, app: ASGIApp, *, max_body_bytes: int, max_upload_bytes: int) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes
        self.max_upload_bytes = max_upload_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = dict(scope["headers"])
        is_upload = headers.get(b"content-type", b"").lower().startswith(b"multipart/form-data")
        limit = self.max_upload_bytes if is_upload else self.max_body_bytes
        declared = headers.get(b"content-length", b"")
        if declared.isdigit() and int(declared) > limit:
            response = JSONResponse(
                {"detail": _TOO_LARGE}, status_code=status.HTTP_413_CONTENT_TOO_LARGE
            )
            await response(scope, receive, send)
            return

        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise HTTPException(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail=_TOO_LARGE
                    )
            return message

        await self.app(scope, limited_receive, send)
