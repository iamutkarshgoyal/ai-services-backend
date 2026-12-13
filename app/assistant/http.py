"""Bound request bodies before JSON parsing and log timings without customer content."""
import logging
import time
import uuid

from starlette.responses import JSONResponse


class RequestLimits:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        request_id = str(uuid.uuid4())
        start = time.monotonic()

        async def measured(event):
            if event["type"] == "http.response.start":
                event["headers"] = list(event.get("headers", [])) + [
                    (b"x-request-id", request_id.encode()), (b"x-content-type-options", b"nosniff"),
                    (b"cache-control", b"no-store")]
                route = scope.get("route")
                logging.getLogger("uvicorn.error").info("request=%s route=%s status=%s duration_ms=%d",
                    request_id, getattr(route, "path", "unmatched"), event["status"], (time.monotonic()-start)*1000)
            await send(event)

        if scope["method"] != "POST":
            return await self.app(scope, receive, measured)
        body = bytearray()
        while True:
            event = await receive()
            if event["type"] == "http.disconnect":
                return
            body.extend(event.get("body", b""))
            if len(body) > 16384:
                return await JSONResponse({"detail":"Request too large."},status_code=413)(scope,receive,measured)
            if not event.get("more_body"):
                break
        delivered = False

        async def read():
            nonlocal delivered
            if delivered:
                return await receive()
            delivered = True
            return {"type":"http.request","body":bytes(body),"more_body":False}

        await self.app(scope, read, measured)
