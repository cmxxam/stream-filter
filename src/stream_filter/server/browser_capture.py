"""State shared by the browser audio socket and local meeting controls."""

import asyncio
import time
import uuid


class BrowserCapture:
    def __init__(self, meeting_id, publish):
        self.stop_requested = asyncio.Event()
        self.finished = asyncio.Event()
        self.publish_event = publish
        self.last_progress = 0
        self.status = {
            "kind": "browser_microphone",
            "meeting_id": meeting_id,
            "capture_id": uuid.uuid4().hex,
            "name": "浏览器麦克风",
            "state": "starting",
            "seconds": 0,
            "revision": 0,
            "error": None,
            "can_pause": False,
            "can_stop": True,
        }

    def snapshot(self):
        return dict(self.status)

    def update(self, **fields):
        self.status.update(fields)
        self.status["revision"] += 1
        self.publish_event({"type": "input_status", **self.snapshot()})

    def progress(self, written):
        self.status["seconds"] = round(written / 32000, 1)
        now = time.monotonic()
        if now - self.last_progress >= 1:
            self.last_progress = now
            self.update()

    def stop(self):
        if self.status["state"] in {"starting", "listening"}:
            self.stop_requested.set()
            self.update(state="stopping", can_stop=False)
