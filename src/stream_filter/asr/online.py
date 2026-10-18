import asyncio
import copy
import io
import json
import os
import time
import uuid
import wave
from dataclasses import dataclass, field
from typing import Literal

import httpx
from pydantic import BaseModel, Field, field_validator
from websockets.asyncio.client import connect


@dataclass
class OnlineSentence:
    text: str
    start: float
    end: float | None
    final: bool
    recognition: dict = field(default_factory=dict)


def validate_ws_url(value: str) -> str:
    """自定义实时识别服务地址：远程必须 wss，本机回环允许 ws；不带凭据、查询或片段。"""
    parsed = httpx.URL(value)
    loopback = {"localhost", "127.0.0.1", "::1"}
    if parsed.scheme not in {"ws", "wss"} or not parsed.host:
        raise ValueError("语音识别服务地址必须为 ws 或 wss 地址")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("语音识别服务地址不能包含凭据、查询参数或片段")
    if parsed.scheme == "ws" and parsed.host not in loopback:
        raise ValueError("远程语音服务必须使用wss；本机服务可以使用ws")
    return value.rstrip("/")


class FunAsrSettings(BaseModel):
    # 百炼 run-task WebSocket 协议与 sentence 字段结构按官方服务端事件文档核对；
    # 模型名是受控自由串以支持同协议的自定义服务，qwen-audio-3.1 另支持
    # vad_model/keep_dialect/即时热词
    model: str = Field(default="fun-asr-realtime", pattern=r"^[A-Za-z0-9._-]{1,80}$")
    base_url: str = ""
    region: Literal["cn-beijing", "ap-southeast-1"] = "cn-beijing"
    workspace_id: str = Field(default="", pattern=r"^[A-Za-z0-9-]{0,80}$")
    silence_ms: int = Field(default=800, ge=200, le=6000)
    timeout_s: float = Field(default=30, ge=5, le=120)

    @field_validator("base_url")
    @classmethod
    def check_base_url(cls, value):
        return validate_ws_url(value) if value else ""

    @property
    def endpoint(self):
        if self.base_url:
            return self.base_url
        if not self.workspace_id:
            raise ValueError("请填写工作空间编号，或提供自定义实时识别服务地址")
        return f"wss://{self.workspace_id}.{self.region}.maas.aliyuncs.com/api-ws/v1/inference"


def fun_context(scene):
    text = "；".join(filter(None, (scene.get("focus", ""), "、".join(scene.get("terms", [])))))
    if len(text) > 400:
        raise ValueError("Fun-ASR本次主题和术语合计最多400字，请缩短后应用")
    return [{"role": "user", "content": [{"type": "input_text", "text": text}]}] if text else []


def groq_prompt(scene):
    prompt = "；".join(filter(None, (scene.get("focus", ""), "、".join(scene.get("terms", [])))))
    if len(prompt.encode("utf-8")) > 224:
        raise ValueError("兼容音频识别的本次背景及术语超过224个UTF-8字节，请缩短后应用")
    return prompt


def validate_online_context(provider, scene):
    if provider == "fun-asr":
        fun_context(scene)
    elif provider == "groq":
        groq_prompt(scene)


def audio_base_url(value):
    url = httpx.URL(value or "https://api.groq.com/openai/v1")
    if (
        url.scheme not in {"https", "http"}
        or not url.host
        or url.username
        or url.password
        or url.query
        or url.fragment
    ):
        raise ValueError("音频服务地址必须为HTTP地址，不能包含凭据、查询参数或片段")
    if url.scheme == "http" and url.host not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("远程语音服务必须使用HTTPS；本机服务可以使用HTTP")
    return str(url).rstrip("/")


class FunAsrStream:
    def __init__(self, settings):
        self.settings = FunAsrSettings.model_validate(settings)
        self.task_id = str(uuid.uuid4())
        self.sent_bytes = 0
        self.billed_seconds = 0

    def command(self, action, payload):
        return json.dumps(
            {
                "header": {"action": action, "task_id": self.task_id, "streaming": "duplex"},
                "payload": payload,
            },
            ensure_ascii=False,
        )

    def event(self, message):
        value = json.loads(message)
        header = value["header"]
        if header["task_id"] != self.task_id:
            raise ValueError("在线识别响应属于另一项声音任务")
        if header["event"] == "task-failed":
            raise RuntimeError("Fun-ASR识别失败：" + header.get("error_code", "未知错误"))
        return value

    def run_task_payload(self, scene):
        return {
            "task_group": "audio",
            "task": "asr",
            "function": "recognition",
            "model": self.settings.model,
            "parameters": {
                "format": "pcm",
                "sample_rate": 16000,
                "max_sentence_silence": self.settings.silence_ms,
                "multi_threshold_mode_enabled": True,
                "heartbeat": True,
            },
            "input": {"context": fun_context(scene)},
        }

    async def run(self, chunks, context, on_sentence, on_progress, pace=True):
        credential = os.environ.get("DASHSCOPE_ASR_API_KEY", "")
        if not credential:
            raise ValueError("请在服务设置中配置阿里百炼语音识别密钥")
        scene = context()
        scenes = [{"offset": 0.0, "scene": copy.deepcopy(scene)}]
        async with connect(
            self.settings.endpoint,
            additional_headers={"Authorization": "Bearer " + credential},
            open_timeout=self.settings.timeout_s,
            close_timeout=5,
            max_size=2 * 1024 * 1024,
            proxy=None,  # 百炼为国内服务：绕过系统与终端代理直连（海外出口代理反而不可达）
        ) as socket:
            await socket.send(self.command("run-task", self.run_task_payload(scene)))
            started = self.event(await asyncio.wait_for(socket.recv(), self.settings.timeout_s))
            if started["header"]["event"] != "task-started":
                raise ValueError("在线语音服务未确认开始任务，尚未发送声音")
            finished = asyncio.Event()
            sent = asyncio.Event()
            seen = set()

            async def send():
                nonlocal scene
                clock = time.monotonic()
                async for chunk in chunks:
                    latest = context()
                    if latest != scene:
                        await socket.send(
                            self.command(
                                "continue-task", {"input": {"context": fun_context(latest)}}
                            )
                        )
                        scene = copy.deepcopy(latest)
                        scenes.append({"offset": self.sent_bytes / 32000, "scene": scene})
                    if len(chunk) % 2:
                        raise ValueError("在线识别需要完整的PCM16样本")
                    await socket.send(chunk)
                    self.sent_bytes += len(chunk)
                    await on_progress(self.sent_bytes / 32000)
                    if pace:
                        # pace=False 用于整段已录音频（抽样复核）：按最快速度发送，不模拟实时
                        await asyncio.sleep(
                            max(0, self.sent_bytes / 32000 - (time.monotonic() - clock))
                        )
                await socket.send(self.command("finish-task", {"input": {}}))
                sent.set()

            async def receive():
                async for message in socket:
                    value = self.event(message)
                    event = value["header"]["event"]
                    if event == "task-finished":
                        finished.set()
                        return
                    if event != "result-generated":
                        continue
                    sentence = value["payload"]["output"]["sentence"]
                    if sentence.get("heartbeat") or not sentence["text"]:
                        continue
                    final = sentence["sentence_end"]
                    identity = (self.task_id, sentence["sentence_id"])
                    if final and identity in seen:
                        continue
                    if final:
                        seen.add(identity)
                    usage = value["payload"].get("usage")
                    if usage:
                        self.billed_seconds = usage["duration"]
                    begin = sentence["begin_time"] / 1000
                    requested_scene = next(
                        item["scene"] for item in reversed(scenes) if item["offset"] <= begin
                    )
                    await on_sentence(
                        OnlineSentence(
                            sentence["text"],
                            begin,
                            None if sentence["end_time"] is None else sentence["end_time"] / 1000,
                            final,
                            {
                                **requested_scene,
                                "context_scope": "sent_audio_interval",
                                "context_update_acknowledged": len(scenes) == 1,
                                "engine": self.settings.model,
                                "runtime": "online",
                                "timestamp_precision": "word",
                                "task_id": self.task_id,
                                "sentence_id": sentence["sentence_id"],
                                "words": sentence.get("words", []),
                                "billed_seconds": self.billed_seconds,
                                "needs_review": False,
                            },
                        )
                    )
                raise RuntimeError("在线连接在确认末尾发言前关闭，原录音已保留")

            async def finish_deadline():
                await sent.wait()
                await asyncio.wait_for(finished.wait(), self.settings.timeout_s)

            async with asyncio.TaskGroup() as group:
                group.create_task(send())
                group.create_task(receive())
                group.create_task(finish_deadline())


class GroqTranscriber:
    """OpenAI 兼容 /audio/transcriptions 语音识别；默认 Groq 官方，base_url 可指向兼容网关。"""

    def __init__(self, model="whisper-large-v3-turbo", timeout_s=30, base_url=""):
        if model not in {"whisper-large-v3", "whisper-large-v3-turbo"} and not base_url:
            raise ValueError("请选择已支持的Groq音频模型，或在设置中提供兼容服务地址")
        self.model, self.timeout_s = model, timeout_s
        self.base_url = audio_base_url(base_url)

    async def transcribe(self, pcm, context):
        from stream_filter.server.model_store import assert_public_http_url

        assert_public_http_url(self.base_url + "/audio/transcriptions", allow_loopback=True)
        credential = os.environ.get("GROQ_ASR_API_KEY", "")
        if not credential:
            raise ValueError("请在服务设置中配置Groq语音识别密钥")
        if not pcm or len(pcm) % 2 or len(pcm) > 24 * 1024 * 1024:
            raise ValueError("转写语段必须为完整PCM16，且不超过24MB")
        content = io.BytesIO()
        with wave.open(content, "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(16000)
            audio.writeframes(pcm)
        prompt = groq_prompt(context)
        async with httpx.AsyncClient(timeout=self.timeout_s, follow_redirects=False) as client:
            response = await client.post(
                self.base_url + "/audio/transcriptions",
                headers={"Authorization": "Bearer " + credential},
                files={"file": ("utterance.wav", content.getvalue(), "audio/wav")},
                data={
                    "model": self.model,
                    "response_format": "verbose_json",
                    "timestamp_granularities[]": "segment",
                    "prompt": prompt,
                },
            )
            response.raise_for_status()
            data = response.json()
        segments = data["segments"]
        if data["text"].strip() and not segments:
            raise ValueError("语音服务返回文字但未提供时间，不能猜测原句位置")
        return [
            OnlineSentence(
                row["text"],
                row["start"],
                row["end"],
                True,
                {
                    **context,
                    "engine": self.model,
                    "runtime": "online",
                    "timestamp_precision": "segment",
                    "needs_review": False,
                },
            )
            for row in segments
        ]
