import asyncio
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest
from pydantic import ValidationError

from stream_filter.platforms import factory
from stream_filter.platforms.base import CaptureError
from stream_filter.platforms.windows import audio
from stream_filter.server.app import LiveStart


class FakeManager:
    def __init__(self, fail_open=False):
        self.fail_open = fail_open
        self.terminated = 0
        self.closed = 0
        self.active = False
        self.options = None
        self.devices = []
        for index, name in enumerate(
            ["Speaker", "Speaker [Loopback]", "Headset", "Headset [Loopback]"]
        ):
            loopback = index % 2 == 1
            self.devices.append(
                {
                    "index": index,
                    "name": name,
                    "hostApi": 0,
                    "isLoopbackDevice": loopback,
                    "defaultSampleRate": 48000,
                    "maxInputChannels": 2 if loopback else 0,
                    "maxOutputChannels": 0 if loopback else 2,
                }
            )

    def get_host_api_info_by_type(self, api):
        return {"index": 0, "defaultOutputDevice": 0}

    def get_device_count(self):
        return len(self.devices)

    def get_device_info_by_index(self, index):
        return self.devices[index]

    def open(self, **options):
        if self.fail_open:
            raise OSError("test driver open failure")
        self.options = options
        return SimpleNamespace(
            start_stream=self.start,
            is_active=lambda: self.active,
            stop_stream=lambda: setattr(self, "active", False),
            close=self.close,
        )

    def start(self):
        self.active = True
        for position in range(0, 4803, 960):
            frames = min(960, 4803 - position)
            self.options["stream_callback"](b"\x00\x20" * 2 * frames, frames, {}, 0)

    def close(self):
        self.closed += 1

    def terminate(self):
        self.terminated += 1


def install_fake(monkeypatch, manager):
    monkeypatch.setattr(
        audio,
        "_load_audio",
        lambda: SimpleNamespace(
            PyAudio=lambda: manager,
            paWASAPI=13,
            paInt16=8,
            paContinue=0,
            paComplete=1,
            paAbort=2,
        ),
    )


async def test_concurrent_device_queries_do_not_overlap_native_initialization(monkeypatch):
    state = {"active": 0, "maximum": 0}
    lock = threading.Lock()

    def manager_factory():
        manager = FakeManager()
        with lock:
            state["active"] += 1
            state["maximum"] = max(state["maximum"], state["active"])
        time.sleep(0.01)

        def terminate():
            with lock:
                state["active"] -= 1

        manager.terminate = terminate
        return manager

    monkeypatch.setattr(
        audio, "_load_audio", lambda: SimpleNamespace(PyAudio=manager_factory, paWASAPI=13)
    )
    await asyncio.gather(*(asyncio.to_thread(audio.list_output_devices) for _ in range(4)))
    assert state == {"active": 0, "maximum": 1}


@pytest.mark.parametrize("index,loopback", [(None, 1), (2, 3)])
async def test_async_source_selects_output_drains_tail_and_releases(monkeypatch, index, loopback):
    manager = FakeManager()
    install_fake(monkeypatch, manager)
    source = audio.WindowsLoopbackSource(index)
    await source.start()
    source.request_stop()
    blocks = [block async for block in source.chunks()]
    await source.close()
    assert [len(block) for block in blocks] == [3200, 2]
    assert source.stats["accepted_frames"] == source.stats["processed_frames"] == 4803
    assert source.stats["output_frames"] == 1601
    assert manager.options["input_device_index"] == loopback
    assert manager.closed == manager.terminated == 1


async def test_start_failure_releases_native_manager(monkeypatch):
    manager = FakeManager(fail_open=True)
    install_fake(monkeypatch, manager)
    source = audio.WindowsLoopbackSource()
    with pytest.raises(OSError, match="driver open failure"):
        await source.start()
    await source.close()
    assert manager.terminated == 1


async def test_overflow_drains_all_accepted_pcm_and_resampler_tail_before_error(monkeypatch):
    manager = FakeManager()
    install_fake(monkeypatch, manager)
    source = audio.WindowsLoopbackSource(queue_seconds=0.04)
    await source.start()
    blocks = []
    with pytest.raises(CaptureError, match="audio queue overflow"):
        async for block in source.chunks():
            blocks.append(block)
    await source.close()
    expected = audio.StreamingPcm16Converter(48000, 2)
    pcm = b"\x00\x20" * 2 * source.stats["accepted_frames"]
    assert b"".join(blocks) == b"".join(expected.push(pcm) + expected.finish())
    assert source.stats["accepted_frames"] == source.stats["processed_frames"] == 1920
    assert source.stats["rejected_frames"] == 960
    assert source.stats["queue_overflows"] == 1
    assert manager.closed == manager.terminated == 1


@pytest.mark.parametrize("rate", [44100, 48000])
def test_pcm_conversion_is_partition_invariant_and_preserves_duration(rate):
    samples = np.full((rate + 173, 2), 4000, dtype="<i2").tobytes()
    full = audio.StreamingPcm16Converter(rate, 2)
    expected = b"".join(full.push(samples) + full.finish())
    split = audio.StreamingPcm16Converter(rate, 2)
    blocks = []
    for position in range(0, len(samples), 997 * 4):
        blocks.extend(split.push(samples[position : position + 997 * 4]))
    blocks.extend(split.finish())
    assert b"".join(blocks) == expected
    assert abs(len(expected) // 2 - (rate + 173) * 16000 / rate) <= 1


async def test_device_catalog_does_not_capture_and_factory_rejects_wrong_capabilities(monkeypatch):
    manager = FakeManager()
    install_fake(monkeypatch, manager)
    monkeypatch.setattr(factory, "sys", SimpleNamespace(platform="win32"))
    catalog = await factory.audio_sources()
    assert [item["index"] for item in catalog["outputs"]] == [0, 2]
    assert catalog["capabilities"] == {"system": True, "application": False, "microphone": False}
    assert manager.options is None
    with pytest.raises(CaptureError, match="仅支持输出设备"):
        factory.validate_audio_source("microphone")
    assert (await factory.system_output(None))["index"] == 0
    assert (await factory.system_output(2))["name"] == "Headset"
    with pytest.raises(ValueError, match="不可用"):
        await factory.system_output(99)
    monkeypatch.setattr(factory, "sys", SimpleNamespace(platform="darwin"))
    with pytest.raises(CaptureError, match="当前平台不支持"):
        factory.create_audio_source(0, source="system")


@pytest.mark.parametrize(
    "body",
    [
        {"source": "system", "device_index": -1},
        {"source": "system", "device_index": True},
        {"source": "system", "pid": 123},
        {"pid": 123, "device_index": 2},
    ],
)
def test_device_indices_are_not_application_pids(body):
    with pytest.raises(ValidationError):
        LiveStart.model_validate(body)
    assert LiveStart(pid=123).source == "application"
    assert LiveStart(source="microphone").pid == 0
