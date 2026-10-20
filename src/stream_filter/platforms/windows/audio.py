"""Windows WASAPI output mix, adapted to the shared async capture lifecycle."""

import asyncio
import math
import queue
import sys
import threading

from stream_filter.platforms.base import CaptureError

OUTPUT_RATE = 16000
OUTPUT_CHUNK_BYTES = 3200
CALLBACK_SECONDS = 0.02
_NATIVE_LOCK = threading.RLock()


def _load_audio():
    if sys.platform != "win32":
        raise CaptureError("WASAPI loopback requires Windows")
    try:
        import pyaudiowpatch
    except ImportError as exc:
        raise CaptureError("WASAPI loopback requires optional PyAudioWPatch") from exc
    return pyaudiowpatch


def _outputs(manager, audio) -> list[dict]:
    host = manager.get_host_api_info_by_type(audio.paWASAPI)
    devices = [
        manager.get_device_info_by_index(index) for index in range(manager.get_device_count())
    ]
    loopbacks = [
        item for item in devices if item["hostApi"] == host["index"] and item["isLoopbackDevice"]
    ]
    return [
        {
            "index": item["index"],
            "name": item["name"],
            "is_default": item["index"] == host["defaultOutputDevice"],
            "sample_rate": item["defaultSampleRate"],
            "channels": item["maxOutputChannels"],
            "loopback_indices": [
                loopback["index"] for loopback in loopbacks if item["name"] in loopback["name"]
            ],
        }
        for item in devices
        if item["hostApi"] == host["index"]
        and not item["isLoopbackDevice"]
        and item["maxOutputChannels"] > 0
    ]


def list_output_devices() -> list[dict]:
    """Query current WASAPI outputs without opening streams; indices are temporary."""
    # PortAudio initialize/terminate is process-global and cannot overlap.
    with _NATIVE_LOCK:
        audio = _load_audio()
        manager = audio.PyAudio()
        try:
            return _outputs(manager, audio)
        finally:
            manager.terminate()


class StreamingPcm16Converter:
    """Interleaved little-endian PCM16 -> mono 16k PCM16 in 100 ms blocks."""

    def __init__(self, source_rate: int, channels: int):
        if type(source_rate) is not int or source_rate <= 0:
            raise ValueError("source_rate must be a positive integer")
        if type(channels) is not int or channels <= 0:
            raise ValueError("channels must be a positive integer")
        import numpy as np
        import soxr

        self._np = np
        self.source_rate = source_rate
        self.channels = channels
        self._resampler = soxr.ResampleStream(
            source_rate, OUTPUT_RATE, 1, dtype="float32", quality="HQ"
        )
        self._pending = bytearray()
        self._finished = False
        self.input_frames = 0
        self.output_frames = 0
        self.flushed_frames = 0
        self.clipped_samples = 0
        self.input_power = 0.0
        self.mono_power = 0.0
        self.output_power = 0.0
        self.input_peak = 0.0
        self.output_peak = 0.0

    def push(self, pcm: bytes) -> list[bytes]:
        if self._finished:
            raise RuntimeError("cannot push after finish")
        if not isinstance(pcm, bytes):
            raise TypeError("pcm must be bytes")
        if len(pcm) % (2 * self.channels):
            raise ValueError("PCM bytes must contain complete interleaved frames")
        if not pcm:
            return []
        np = self._np
        samples = np.frombuffer(pcm, dtype="<i2").reshape(-1, self.channels)
        samples = samples.astype(np.float32) / 32768.0
        mono = samples.mean(axis=1, dtype=np.float32)
        self.input_frames += len(mono)
        self.input_power += float(np.sum(samples.astype(np.float64) ** 2))
        self.mono_power += float(np.sum(mono.astype(np.float64) ** 2))
        self.input_peak = max(self.input_peak, float(np.max(np.abs(samples))))
        self._append(self._resampler.resample_chunk(mono))
        return self._take_full_blocks()

    def finish(self) -> list[bytes]:
        if self._finished:
            return []
        self._finished = True
        tail = self._resampler.resample_chunk(self._np.empty(0, dtype="float32"), last=True)
        self.flushed_frames = len(tail)
        self._append(tail)
        blocks = self._take_full_blocks()
        if self._pending:
            blocks.append(bytes(self._pending))
            self._pending.clear()
        return blocks

    def _append(self, samples) -> None:
        if not len(samples):
            return
        np = self._np
        quantized = np.rint(samples * 32768.0)
        self.clipped_samples += int(np.count_nonzero((quantized < -32768) | (quantized > 32767)))
        pcm = np.clip(quantized, -32768, 32767).astype("<i2")
        normalized = pcm.astype(np.float64) / 32768.0
        self.output_frames += len(pcm)
        self.output_power += float(np.sum(normalized**2))
        self.output_peak = max(self.output_peak, float(np.max(np.abs(normalized))))
        self._pending.extend(pcm.tobytes())

    def _take_full_blocks(self) -> list[bytes]:
        end = len(self._pending) // OUTPUT_CHUNK_BYTES * OUTPUT_CHUNK_BYTES
        blocks = [
            bytes(self._pending[start : start + OUTPUT_CHUNK_BYTES])
            for start in range(0, end, OUTPUT_CHUNK_BYTES)
        ]
        del self._pending[:end]
        return blocks


class WindowsLoopbackSource:
    """Single-use source; native open and cleanup run off the event loop."""

    def __init__(
        self,
        device_index: int | None = None,
        *,
        queue_seconds: float = 2.0,
        expected_output_name: str | None = None,
    ):
        if device_index is not None and (type(device_index) is not int or device_index < 0):
            raise ValueError("device_index must be a current nonnegative output index")
        if not math.isfinite(queue_seconds) or queue_seconds <= 0:
            raise ValueError("queue_seconds must be positive and finite")
        self.device_index = device_index
        self.expected_output_name = expected_output_name
        self._queue = queue.Queue(maxsize=math.ceil(queue_seconds / CALLBACK_SECONDS))
        self._stopping = threading.Event()
        self._resource_lock = threading.RLock()
        self._failure_lock = threading.Lock()
        self._failure = None
        self._manager = None
        self._stream = None
        self._converter = None
        self._consumer_started = False
        self._opening = None
        self._audio = None
        self.device_info = None
        self.stats = {
            "callback_count": 0,
            "accepted_frames": 0,
            "processed_frames": 0,
            "output_frames": 0,
            "flushed_frames": 0,
            "queue_overflows": 0,
            "rejected_frames": 0,
            "queue_capacity_blocks": self._queue.maxsize,
            "stream_opened": False,
            "stream_closed": False,
            "terminated": False,
        }

    def _fail(self, exc) -> None:
        with self._failure_lock:
            if self._failure is None:
                self._failure = exc
        self._stopping.set()

    def _callback(self, data, frame_count, time_info, status):
        audio = self._audio
        if self._stopping.is_set():
            return None, audio.paComplete
        self.stats["callback_count"] += 1
        if status:
            self._fail(CaptureError(f"PortAudio callback status flags: {status}"))
            return None, audio.paAbort
        if (
            frame_count <= 0
            or frame_count > self.device_info["block_frames"]
            or data is None
            or len(data) != frame_count * self.device_info["channels"] * 2
        ):
            self._fail(CaptureError("invalid native PCM callback frame count or byte length"))
            return None, audio.paAbort
        try:
            self._queue.put_nowait(data)
            self.stats["accepted_frames"] += frame_count
        except queue.Full:
            self.stats["queue_overflows"] += 1
            self.stats["rejected_frames"] += frame_count
            self._fail(CaptureError("audio queue overflow; consumer cannot keep up"))
            return None, audio.paAbort
        return None, audio.paContinue

    def _open(self) -> None:
        with _NATIVE_LOCK, self._resource_lock:
            if self._stopping.is_set():
                return
            audio = self._audio = _load_audio()
            self._manager = manager = audio.PyAudio()
            outputs = _outputs(manager, audio)
            matches = [
                item
                for item in outputs
                if (
                    item["is_default"]
                    if self.device_index is None
                    else item["index"] == self.device_index
                )
            ]
            if len(matches) != 1:
                raise CaptureError("no matching WASAPI output device")
            output = matches[0]
            if (
                self.expected_output_name is not None
                and output["name"] != self.expected_output_name
            ):
                raise CaptureError("selected output changed since user confirmation")
            if len(output["loopback_indices"]) != 1:
                raise CaptureError("selected output has no unique WASAPI loopback")
            loopback = manager.get_device_info_by_index(output["loopback_indices"][0])
            rate = loopback["defaultSampleRate"]
            channels = loopback["maxInputChannels"]
            if not math.isfinite(rate) or rate <= 0 or int(rate) != rate or channels <= 0:
                raise CaptureError("invalid native loopback format")
            rate = int(rate)
            block_frames = max(1, int(rate * CALLBACK_SECONDS))
            self.device_info = {
                "output_index": output["index"],
                "output_name": output["name"],
                "loopback_index": loopback["index"],
                "rate": rate,
                "channels": channels,
                "block_frames": block_frames,
            }
            self._converter = StreamingPcm16Converter(rate, channels)
            if self._stopping.is_set():
                return
            self._stream = manager.open(
                format=audio.paInt16,
                channels=channels,
                rate=rate,
                input=True,
                input_device_index=loopback["index"],
                frames_per_buffer=block_frames,
                stream_callback=self._callback,
                start=False,
            )
            self.stats["stream_opened"] = True
            if not self._stopping.is_set():
                self._stream.start_stream()

    async def start(self):
        if self._opening is not None or self._stopping.is_set():
            raise CaptureError("采集源只能启动一次")
        self._opening = asyncio.create_task(asyncio.to_thread(self._open))
        try:
            await asyncio.shield(self._opening)
        except BaseException:
            await self.close()
            raise

    def request_stop(self):
        self._stopping.set()

    async def close(self):
        self.request_stop()
        if self._opening is not None:
            try:
                await asyncio.shield(self._opening)
            except Exception:
                pass
        await asyncio.to_thread(self._close_native)

    async def chunks(self):
        if self._consumer_started or self._opening is None:
            raise CaptureError("采集源尚未启动或已被消费")
        self._consumer_started = True
        opening = self._opening
        try:
            await asyncio.shield(opening)
            producer_closed = False
            while True:
                if self._failure is not None and not producer_closed:
                    # Join the producer before draining everything already accepted.
                    await asyncio.to_thread(self._close_native)
                    producer_closed = True
                try:
                    data = self._queue.get_nowait()
                except queue.Empty:
                    if self._stopping.is_set():
                        # stop_stream() waits for any callback already in flight.
                        # Join native cleanup before treating an empty queue as
                        # EOF; that callback may still be accepting its final PCM.
                        if not producer_closed:
                            await asyncio.to_thread(self._close_native)
                            producer_closed = True
                        if not self._queue.empty():
                            continue
                        break
                    stream = self._stream
                    try:
                        active = stream is not None and stream.is_active()
                    except Exception:
                        if self._stopping.is_set():
                            continue
                        raise
                    if not active and not self._stopping.is_set():
                        raise CaptureError("audio stream became inactive unexpectedly") from None
                    await asyncio.sleep(0.005)
                    continue
                for block in self._converter.push(data):
                    self.stats["processed_frames"] = self._converter.input_frames
                    self.stats["output_frames"] += len(block) // 2
                    yield block
            if self._converter is not None:
                for block in self._converter.finish():
                    self.stats["output_frames"] += len(block) // 2
                    yield block
                self.stats["processed_frames"] = self._converter.input_frames
                self.stats["flushed_frames"] = self._converter.flushed_frames
        finally:
            self._stopping.set()
            # A cancelled opening task may still own a native worker. Wait for it
            # before cleanup so it cannot open a stream after the generator exits.
            try:
                await asyncio.shield(opening)
            except Exception:
                pass
            await asyncio.to_thread(self._close_native)
            if self._failure is not None:
                raise self._failure

    def _close_native(self) -> None:
        self._stopping.set()
        with _NATIVE_LOCK, self._resource_lock:
            errors = []
            stream, self._stream = self._stream, None
            manager, self._manager = self._manager, None
            if stream is not None:
                try:
                    if stream.is_active():
                        stream.stop_stream()
                except Exception as exc:
                    errors.append(exc)
                try:
                    stream.close()
                    self.stats["stream_closed"] = True
                except Exception as exc:
                    errors.append(exc)
            if manager is not None:
                try:
                    manager.terminate()
                    self.stats["terminated"] = True
                except Exception as exc:
                    errors.append(exc)
            if errors:
                error = CaptureError(f"native cleanup failed: {errors[0]}")
                self._fail(error)
                raise error from errors[0]
