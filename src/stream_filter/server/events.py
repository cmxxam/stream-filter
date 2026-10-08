import asyncio
import json

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from stream_filter.pipeline import EventBus
from stream_filter.server.auth import connection_authorized
from stream_filter.server.pairing import PairingManager


def create_event_router(bus: EventBus, pairing: PairingManager | None = None) -> APIRouter:
    router = APIRouter()

    @router.get("/events")
    async def sse_events(request: Request):
        async def stream():
            queue = bus.subscribe(request.headers.get("last-event-id"))
            try:
                while True:
                    if await request.is_disconnected():
                        return
                    if pairing and not connection_authorized(request, pairing):
                        yield 'id: \ndata: {"type":"pairing_required"}\n\n'
                        return
                    try:
                        event = await asyncio.wait_for(queue.get(), timeout=15.0)
                    except TimeoutError:
                        yield ": keepalive\n\n"
                    else:
                        if pairing and not connection_authorized(request, pairing):
                            yield 'id: \ndata: {"type":"pairing_required"}\n\n'
                            return
                        event_id = event.get("event_id", "")
                        yield f"id: {event_id}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
            finally:
                bus.unsubscribe(queue)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return router
