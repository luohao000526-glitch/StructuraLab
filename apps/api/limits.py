"""Bound streamed request bytes before the multipart parser can spool them."""
from fastapi import HTTPException

LAB_STATE_LIMIT=64*1024
LAB_COMPARE_REQUEST_LIMIT=(8*1024*1024)+LAB_STATE_LIMIT+32768
LAB_JSON_REQUEST_LIMIT=16384

def path_byte_limit(path,default,explicit):
    result=explicit.get(path)
    if result is not None:
        return result
    fields=path.split("/")
    if len(fields)==5 and fields[:3]==["","api","projects"]:
        if fields[-1]=="lab-comparisons":
            return LAB_COMPARE_REQUEST_LIMIT
        if fields[-1] in ("lab-plates","intake-qc"):
            return LAB_JSON_REQUEST_LIMIT
    return default


class RequestSizeLimitMiddleware:
    def __init__(self, app, max_bytes: int, route_limits: dict | None = None):
        self.app = app
        self.max_bytes = max_bytes
        self.route_limits = route_limits or {}

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in {"POST", "PATCH"}:
            return await self.app(scope, receive, send)
        received = 0
        limit = path_byte_limit(scope.get("path", ""),self.max_bytes,self.route_limits)

        async def limited_receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise HTTPException(413, "上传请求超过大小限制。")
            return message

        await self.app(scope, limited_receive, send)
