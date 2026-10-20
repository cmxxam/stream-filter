import asyncio
import copy
import json
import os
import sys
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal

import httpx
import psutil
from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, field_validator, model_validator
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

from stream_filter.asr.audio_journal import AudioJournal
from stream_filter.asr.contextual import (
    contextual_model_id,
    recognition_context,
)
from stream_filter.asr.engine import AsrEvent
from stream_filter.asr.file_transcriber import FileTranscriber
from stream_filter.asr.hybrid_verify import AsrHybridVerifier
from stream_filter.asr.online import (
    FunAsrSettings,
    audio_base_url,
    validate_online_context,
    validate_ws_url,
)
from stream_filter.asr.recheck import AudioRechecker, AudioRecheckError
from stream_filter.asr.whisper_live import WhisperLiveSession
from stream_filter.config import (
    REPO_ROOT,
    data_root,
    load_config,
    load_yaml,
    resolve,
    save_user_env_value,
)
from stream_filter.decision.cascade_router import ACTION_INSTRUCTIONS, LEARNING_ACTION_INSTRUCTIONS
from stream_filter.decision.hybrid_engine import HybridCascadeRouter
from stream_filter.decision.jev_engine import JevCascadeRouter, JevEngine
from stream_filter.decision.laya_engine import LayaEngine
from stream_filter.decision.prompt_builder import PromptBudgetError
from stream_filter.decision.types import Question
from stream_filter.filter.buffers import KeptSegment
from stream_filter.llm.audio_context import candidate_context_sources, candidate_context_valid
from stream_filter.llm.meeting_map import MeetingMap
from stream_filter.llm.source_quality import source_quality
from stream_filter.llm.summarizer import Summarizer
from stream_filter.llm.terminology import (
    ConfirmedTerm,
    confirmed_terms,
    effective_recognition_context,
    source_reading,
)
from stream_filter.pipeline import FilterPipeline
from stream_filter.platforms.base import CaptureError
from stream_filter.platforms.factory import (
    audio_applications,
    request_audio_permission,
    system_output,
    validate_audio_source,
)
from stream_filter.platforms.factory import audio_sources as platform_audio_sources
from stream_filter.server.archived_recheck import ArchivedAudioRechecker
from stream_filter.server.auth import PairingMiddleware, connection_authorized
from stream_filter.server.browser_capture import BrowserCapture
from stream_filter.server.content import (
    StructureEdit,
    TranslationRequest,
    TranslationsUpdate,
    render_meeting_export,
    translate_sentences,
)
from stream_filter.server.events import create_event_router
from stream_filter.server.live_audio import LiveAudioSession
from stream_filter.server.meetings import MeetingError, MeetingStore
from stream_filter.server.mobile import create_mobile_router
from stream_filter.server.mobile_history import create_mobile_history_router
from stream_filter.server.model_store import ModelStore
from stream_filter.server.pairing import PairingConnection, PairingManager, create_pairing_router
from stream_filter.server.quality import (
    CandidateReviewError,
    QualityReviewer,
    TranscriptReviewError,
)
from stream_filter.server.recheck_queue import AutomaticRecheckQueue, RecheckDeferred
from stream_filter.server.recording_recovery import recover_recordings
from stream_filter.server.response_policy import (
    apply_response_policy,
    normalize_rolling_interval,
    response_policy,
)
from stream_filter.server.rolling_minutes import RollingMinutes
from stream_filter.server.scenes import SceneCreate, ScenePatch, SceneStore
from stream_filter.server.subtitle_import import SubtitleError, import_subtitles
from stream_filter.state.topic_tracker import TopicTracker

STATIC_DIR = Path(__file__).resolve().parent / "static"


class LiveStart(BaseModel):
    pid: int = Field(default=0, ge=0, strict=True)
    source: Literal["application", "microphone", "system"] = "application"
    device_index: int | None = Field(default=None, ge=0, strict=True)
    topic: str | None = Field(default=None, max_length=60)
    name: str = Field(default="", max_length=60)

    @model_validator(mode="after")
    def validate_device_selection(self):
        if self.source != "system" and self.device_index is not None:
            raise ValueError("device_index 仅用于 system 输出设备采集")
        if self.source == "system" and self.pid != 0:
            raise ValueError("system 使用 device_index，不使用应用 pid")
        return self


class AudioStop(BaseModel):
    meeting_id: str | None = None
    capture_id: str | None = None


class SessionContext(BaseModel):
    focus: str = Field(default="", max_length=1000)
    terminology: str = Field(default="", max_length=1000)
    topics: list[dict] = Field(default_factory=list, max_length=4)


class AsrEngineChoice(BaseModel):
    engine: Literal["zipformer", "qwen3", "sensevoice", "whisper"]


class ModelDownload(BaseModel):
    model: Literal[
        "zipformer",
        "qwen3",
        "qwen3-mlx",
        "qwen3-recheck",
        "qwen3-mlx-recheck",
        "sensevoice",
        "faster-whisper-small",
        "campplus",
        "laya-fp16",
        "laya-int8",
    ]


class QualitySwitch(BaseModel):
    enabled: bool


class ResponsePreference(BaseModel):
    preset: Literal["fast", "balanced", "careful", "custom"]
    max_wait_s: float | None = Field(default=None, ge=2, le=45, allow_inf_nan=False)
    rolling_summary_s: int | None = Field(default=None, ge=0, le=600)

    @field_validator("rolling_summary_s")
    @classmethod
    def valid_interval(cls, value):
        return normalize_rolling_interval(value) if value is not None else None


class OnlineServices(BaseModel):
    model_config = ConfigDict(extra="forbid")
    asr_provider: Literal["local", "fun-asr", "groq", "hybrid"] = "local"
    asr_hybrid_provider: Literal["fun-asr", "groq"] = "fun-asr"
    asr_hybrid_mode: Literal["verify", "share"] = "verify"
    decision_provider: Literal["laya", "jev", "hybrid"] = "laya"
    # 模型名为受控自由串：同协议的自定义服务可填任意模型名，示例名只作占位提示
    fun_asr_model: str = Field(
        default="fun-asr-realtime", max_length=80, pattern=r"^[A-Za-z0-9._-]{1,80}$"
    )
    # 自定义实时识别服务地址：留空按工作空间与地区拼接百炼端点
    fun_asr_base_url: str = Field(default="", max_length=300)
    region: Literal["cn-beijing", "ap-southeast-1"] = "cn-beijing"
    workspace_id: str = Field(default="", max_length=80, pattern=r"^[A-Za-z0-9-]*$")
    fun_asr_key: str = Field(default="", max_length=256)
    groq_key: str = Field(default="", max_length=256)
    jev_key: str = Field(default="", max_length=256)
    groq_model: str = Field(default="whisper-large-v3-turbo", max_length=80)
    # OpenAI 兼容语音接口自定义地址：留空用 Groq 官方，可指向中转站或其他兼容网关；
    # 提供地址后模型名可自由填写以匹配网关
    groq_base_url: str = Field(default="", max_length=300)
    jev_model: Literal["jev-latest", "jev-1.13.0", "jev-1.14.0"] = "jev-latest"
    timeout_s: int = Field(default=30, ge=5, le=120)
    jev_timeout_s: int = Field(default=10, ge=1, le=60)

    @field_validator("fun_asr_base_url")
    @classmethod
    def check_fun_asr_base_url(cls, value):
        return validate_ws_url(value) if value else ""


class ServiceTest(BaseModel):
    provider: Literal["fun-asr", "groq", "jev"]


class ReviewRequest(BaseModel):
    source_ids: list[PositiveInt] = Field(default_factory=list, max_length=200)


class StructureRequest(BaseModel):
    meeting_id: str | None = None
    password: str = ""
    replace_manual: bool = False


class TermsUpdate(BaseModel):
    terms: list[ConfirmedTerm] = Field(min_length=1, max_length=100)
    password: str = ""


class LiveRevision(BaseModel):
    session_id: str
    text: str = Field(min_length=1, max_length=4000)
    expected_revision: int = Field(ge=0)
    term_original: str = Field(default="", max_length=100)
    term_canonical: str = Field(default="", max_length=100)
    audio_recheck_id: str = ""


class AudioRecheckRequest(BaseModel):
    source_id: PositiveInt
    password: str = ""


class AutomaticRecheckSettings(BaseModel):
    enabled: bool


class ReanalysisRequest(BaseModel):
    source_ids: list[PositiveInt] = Field(min_length=1, max_length=200)
    context_version: PositiveInt


class JudgmentRule(BaseModel):
    dimension: Literal["topic", "density", "action"]
    text: str = Field(min_length=1, max_length=300)
    context_version: PositiveInt


class ApiKeyBody(BaseModel):
    api_key: str = Field(default="", max_length=256)
    base_url: str | None = None
    summary_enabled: bool = True
    timeout_s: int = Field(default=60, ge=5, le=120)


class TopicCreate(BaseModel):
    name: str = Field(min_length=1, max_length=60)


class SubtitleImport(BaseModel):
    url: str = Field(min_length=8, max_length=2000)
    topic: str = Field(default="", max_length=60)
    name: str = Field(default="", max_length=60)


class TranscriptRevision(BaseModel):
    source_id: int = Field(ge=0)
    text: str = Field(min_length=0, max_length=4000)
    deleted: bool = False
    audio_recheck_id: str = ""
    expected_revision: int | None = Field(default=None, ge=0)


class TranscriptUpdate(BaseModel):
    password: str = ""
    sentences: list[TranscriptRevision] = Field(min_length=1, max_length=2000)


class SummaryUpdate(BaseModel):
    password: str = ""
    text: str = Field(max_length=20000)
    expected_revision: int | None = Field(default=None, ge=0)


class MeetingPatch(BaseModel):
    password: str = ""
    name: str | None = Field(default=None, min_length=1, max_length=60)
    topic: str | None = Field(default=None, min_length=1, max_length=60)


class MeetingDelete(BaseModel):
    password: str = ""


class RegenerateSummary(MeetingDelete):
    expected_revision: int | None = Field(default=None, ge=0)
    replace_manual: bool = False


class MeetingLock(BaseModel):
    password: str = Field(min_length=1, max_length=128)


def render_summary_markdown(result) -> str:
    document = result.document
    lines = ["# 会议总结", "", "## 要点", ""]
    for item in document.items:
        lines.append(f"- {item.content}（原句 {', '.join(map(str, item.source_seqs))}）")
    lines.extend(["", "## 行动项", ""])
    if not document.actions:
        lines.append("- 无")
    for action in document.actions:
        owner = f"，负责人 {action.owner}" if action.owner else ""
        deadline = f"，期限 {action.deadline}" if action.deadline else ""
        lines.append(
            f"- {action.content}{owner}{deadline}（原句 {', '.join(map(str, action.source_seqs))}）"
        )
    if result.audit:
        uncertain = [entry for entry in result.audit["records"] if entry["status"] == "uncertain"]
        lines.extend(["", "## 语境复核", "", result.audit["note"]])
        if uncertain:
            lines.extend(["", "### 待回听确认", ""])
            for entry in uncertain:
                lines.append(
                    f"- {entry['reason']}（原句 {', '.join(map(str, entry['source_seqs']))}）"
                )
    return "\n".join(lines) + "\n"


def latest_decision(sentence: dict) -> dict:
    decisions = sentence.get("revision_decisions") or sentence.get("decisions") or []
    return decisions[-1] if decisions else {}


def theme_metadata(path: Path) -> tuple[str, str]:
    """主题文件约定：首行注释为「主题名 · 描述」（或用冒号分隔）；缺省时名称用文件名。"""
    with path.open(encoding="utf-8", errors="replace") as reader:
        line = reader.readline().strip()
    if line.startswith("/*") and line.endswith("*/"):
        content = line[2:-2].strip()
        if content:
            for separator in ("·", "：", ":"):
                name, found, description = content.partition(separator)
                if found:
                    return (name.strip() or path.stem, description.strip())
            return content, ""
    return path.stem, ""


def decision_label(sentence: dict) -> str:
    return latest_decision(sentence).get("label", "normal")


def decision_topic(sentence: dict) -> str:
    return latest_decision(sentence).get("topic", "未分类")


def decision_action(sentence: dict) -> bool:
    return bool(latest_decision(sentence).get("action_item"))


def render_local_summary(sentences: list[dict], context: dict | None = None) -> str:
    lines = [
        "# 会议总结",
        "",
        "本地按原句摘录，可人工编辑；未检查和存疑内容单独列出。",
        "",
        "## 要点",
        "",
    ]
    actions = []
    uncertain, unchecked = [], []
    terms = confirmed_terms(sentences)
    for sentence in sentences:
        text = source_reading(sentence, terms)
        if sentence.get("deleted") or not text.strip():
            continue
        entry = f"- {text}（原句 {sentence['source_id']}）"
        quality = source_quality(sentence, sentences=sentences, context=context)
        if quality["verdict"] == "unchecked":
            unchecked.append(entry)
            continue
        if quality["verdict"] in {"suspect", "incomplete"}:
            uncertain.append(entry + "；待核实：" + quality["reason"])
            continue
        if decision_label(sentence) != "filtered":
            lines.append(entry)
        if decision_action(sentence):
            actions.append(entry)
    if lines[-1] == "":
        lines.append("暂无保留要点，请核对原稿与逐句分析。")
    lines.extend(["", "## 行动项", "", *(actions or ["未识别出行动项。请核对原稿。"])])
    if uncertain:
        lines.extend(["", "## 待核实原句", "", *uncertain])
    if unchecked:
        lines.extend(
            ["", "## 未核验摘录", "", "以下仅为原始识别摘录，不作为已确认要点。", "", *unchecked]
        )
    return "\n".join(lines) + "\n"


def hybrid_router_for(local_router, config: dict) -> HybridCascadeRouter:
    """混合路由：Laya 主判，兜底引擎由 config["hybrid"]["rescuer"] 选择。

    deepseek（默认）复用在线总结的 DeepSeek 密钥；jev 走在线 Jev，需要 JEV_API_KEY。
    """
    from stream_filter.decision.deepseek_engine import DeepSeekDecisionEngine

    hybrid_cfg = config.get("hybrid", {})
    if hybrid_cfg.get("rescuer", "deepseek") == "jev":
        rescuer = JevEngine(**config["jev"])
    else:
        rescuer = DeepSeekDecisionEngine(config["llm"]["api"])
    return HybridCascadeRouter(
        local_router.engine,
        {"base": local_router.base, "policy": local_router.policy},
        local_router.action_instructions,
        rescuer,
        rescue_bar=hybrid_cfg.get("rescue_bar", 0.5),
        laya_timeout_ms=hybrid_cfg.get("laya_timeout_ms", 2500),
    )


def user_writable_models_root() -> Path | None:
    """模型统一保存在软件外的用户目录，开发与安装版共用。"""
    return data_root("Models")


def create_app(
    config: dict | None = None,
    *,
    enable_summary: bool = True,
    model_store: ModelStore | None = None,
    pairing_connection: PairingConnection | None = None,
    wait_for_pause: bool = True,
    meeting_map: MeetingMap | None = None,
) -> FastAPI:
    config = config or load_config()
    if os.environ.get("STREAM_FILTER_API_TIMEOUT"):
        try:
            config["llm"]["api"]["timeout_s"] = int(os.environ["STREAM_FILTER_API_TIMEOUT"])
        except ValueError as error:
            raise ValueError(
                "STREAM_FILTER_API_TIMEOUT 必须是整数秒，"
                f"实际为 {os.environ['STREAM_FILTER_API_TIMEOUT']!r}"
            ) from error
    summarizer = None
    summary_error: str | None = None
    if enable_summary and os.environ.get("STREAM_FILTER_SUMMARY_ENABLED", "1") != "0":
        try:
            summarizer = Summarizer(config)
        except RuntimeError as error:
            # 首次使用尚未配置密钥：服务照常启动，摘要不可用，界面引导填写后热启用
            summary_error = str(error)
    download_root = user_writable_models_root()
    models_directory = config.get("models_directory")
    models = (
        model_store
        if model_store is not None
        else ModelStore(
            [download_root, REPO_ROOT],
            download_root,
            models_directory=resolve(str(Path(models_directory).expanduser())).resolve()
            if models_directory
            else None,
        )
    )
    decision_root = models.target_for("laya-" + config["decision"].get("variant", "fp16"))
    for field, name in (
        ("model_path", "model.onnx"),
        ("tokenizer_path", "tokenizer.json"),
        ("config_path", "rl_agent_config.json"),
    ):
        config["decision"][field] = str(decision_root / name)
    config["asr"]["sensevoice_model_dir"] = str(models.target_for("sensevoice"))
    config["asr"]["model_dir"] = str(models.target_for("faster-whisper-small"))
    engine = LayaEngine.from_config(config)
    engine.load()

    scenes = SceneStore(Path(config.get("preferences_directory", data_root("Preferences"))))
    config["session"].setdefault("meeting_topics", dict(config["session"]["topics"]))

    def profile_spec(profile_name, snapshot=None):
        if profile_name == "custom":
            return {snapshot["name"]: snapshot["description"]}, snapshot["mode"]
        if profile_name == "learning":
            return {
                "课程内容": "当前视频中的知识讲解、实际操作步骤、制作方法、原理、示范、例题和学习要求"
            }, "learning"
        return dict(config["session"]["meeting_topics"]), "meeting"

    selected = scenes.selection()
    if selected is not None:
        snapshot = selected["snapshot"]
        topics, mode = profile_spec(selected["profile"], snapshot)
        config["session"].update(
            {
                "profile": selected["profile"],
                "topics": topics,
                "custom_scene_id": snapshot["scene_id"] if snapshot else None,
                "scene_snapshot": snapshot,
                "action_instructions": LEARNING_ACTION_INSTRUCTIONS
                if mode == "learning"
                else ACTION_INSTRUCTIONS,
            }
        )
    pipeline = FilterPipeline(config, engine, summarizer)
    pipeline.router.validate_context(pipeline.tracker.topics, pipeline.capture_context())
    asr = WhisperLiveSession(config["asr"])
    file_asr = FileTranscriber(config["asr"])
    file_tasks: set[asyncio.Task] = set()
    audio_lock = asyncio.Lock()
    speaker_cfg = config.get("speaker", {})
    speaker_model = models.target_for("campplus") / "campplus.onnx"
    speaker_labeler = None
    if speaker_cfg.get("enabled", True) and speaker_model and speaker_model.exists():
        from stream_filter.asr.speaker import SpeakerLabeler

        speaker_labeler = SpeakerLabeler(
            str(speaker_model), threshold=speaker_cfg.get("threshold", 0.6)
        )
    hybrid_asr = config.get("asr_hybrid", {})
    asr_hybrid_mode = hybrid_asr.get("mode", "off")
    if asr_hybrid_mode not in {"off", "verify", "share"}:
        raise ValueError("asr_hybrid.mode 只支持 off、verify 或 share")
    verifier = None
    if asr_hybrid_mode in {"verify", "share"}:
        verifier = AsrHybridVerifier(hybrid_asr, config["asr"])
    live = LiveAudioSession(
        pipeline, asr, audio_lock, speaker_labeler=speaker_labeler, verifier=verifier
    )
    local_router = pipeline.router
    if os.environ.get("STREAM_FILTER_ONLINE_SERVICES"):
        preferences = OnlineServices.model_validate_json(
            os.environ["STREAM_FILTER_ONLINE_SERVICES"]
        )
        config["asr"].update(
            online_provider="local"
            if preferences.asr_provider == "hybrid"
            else preferences.asr_provider,
            fun_asr={
                "model": preferences.fun_asr_model,
                "base_url": preferences.fun_asr_base_url,
                "region": preferences.region,
                "workspace_id": preferences.workspace_id,
                "timeout_s": preferences.timeout_s,
            },
            groq={
                "model": preferences.groq_model,
                "timeout_s": preferences.timeout_s,
                "base_url": preferences.groq_base_url,
            },
        )
        config["decision_provider"] = preferences.decision_provider
        hybrid_asr.update(
            mode=preferences.asr_hybrid_mode if preferences.asr_provider == "hybrid" else "off",
            provider=preferences.asr_hybrid_provider,
        )
        live.verifier = (
            AsrHybridVerifier(hybrid_asr, config["asr"])
            if preferences.asr_provider == "hybrid"
            else None
        )
        config["jev"] = {"model": preferences.jev_model, "timeout_s": preferences.jev_timeout_s}
        if preferences.decision_provider == "jev":
            pipeline.router = JevCascadeRouter(
                JevEngine(**config["jev"]),
                {"base": local_router.base, "policy": local_router.policy},
                local_router.action_instructions,
            )
        if preferences.decision_provider == "hybrid":
            pipeline.router = hybrid_router_for(local_router, config)
    config["asr"]["zipformer_model_dir"] = str(models.target_for("zipformer"))
    model_id = contextual_model_id()
    config["asr"]["qwen3_model_dir"] = str(models.target_for(model_id))
    config["asr"]["qwen3_runtime"] = "mlx" if model_id == "qwen3-mlx" else "onnx"
    quality = QualityReviewer(config)

    def _enhanced_recheck_config():
        if not config.get("quality", {}).get("enhanced_audio_recheck", True):
            return None
        model_id = "qwen3-mlx-recheck" if contextual_model_id() == "qwen3-mlx" else "qwen3-recheck"
        if not models.installed(model_id):
            return None
        return {
            **config["asr"],
            "qwen3_model_dir": str(models.target_for(model_id)),
            "qwen3_model_id": model_id,
            "qwen3_runtime": "mlx" if model_id == "qwen3-mlx-recheck" else "onnx",
        }

    rechecker = AudioRechecker(config["asr"], _enhanced_recheck_config)
    recheck_lock = asyncio.Lock()
    live_rechecks: dict[str, dict] = {}
    meeting_map = meeting_map if meeting_map is not None else MeetingMap(config)
    completion_tasks: set[asyncio.Task] = set()
    structure_busy: set[str] = set()
    meetings_root = Path(config.get("meetings_directory", data_root("Meetings")))
    meetings = MeetingStore(meetings_root)
    config.setdefault("rolling_summary_s", 120)
    rolling = RollingMinutes(
        meetings,
        config,
        pipeline.bus.publish,
        lambda: summarizer.backend if summarizer is not None else None,
    )
    active_meeting: dict | None = None
    browser_capture: BrowserCapture | None = None

    def _input_status():
        if browser_capture is not None and (
            active_meeting is not None
            and active_meeting["id"] == browser_capture.status["meeting_id"]
        ):
            return browser_capture.snapshot()
        if active_meeting is not None:
            native = active_meeting.get("kind") == "live"
            paused = bool(active_meeting.get("paused")) and (
                not native
                or (
                    live.status["state"] == "stopped"
                    and not audio_lock.locked()
                    and (live.task is None or live.task.done())
                )
            )
            return {
                "kind": "live" if native else "file",
                "meeting_id": active_meeting["id"],
                "capture_id": live.status.get("run_id") if native else None,
                "state": "paused" if paused else live.status["state"] if native else "processing",
                "name": live.status.get("name") if native else "已有材料",
                "seconds": live.status.get("seconds", 0) if native else 0,
                "can_pause": native and live.status["state"] == "listening",
                "can_stop": True,
                **(
                    {
                        key: live.status.get(key)
                        for key in (
                            "capture_stopped",
                            "capture_error",
                            "processing_phase",
                            "failure_phase",
                            "processed_seconds",
                            "lag_seconds",
                            "ready",
                            "error",
                        )
                    }
                    if native
                    else {}
                ),
            }
        return None

    media_path: Path | None = None
    media_files: dict[str, Path] = {}
    current_media_id: str | None = None
    source_meetings: dict[int, str] = {}
    rules_meeting_id: str | None = None
    archived_rechecker = ArchivedAudioRechecker(
        meetings,
        rechecker,
        recheck_lock,
        Path(asr.config.get("recording_directory", data_root("Recordings"))),
        quality,
    )

    def _begin_meeting_rules(meeting_id: str) -> None:
        nonlocal rules_meeting_id
        if rules_meeting_id is not None and rules_meeting_id != meeting_id:
            pipeline.rules = []
            config["asr"]["learned_terms"] = []
            pipeline.context_changed()
        rules_meeting_id = meeting_id
        pipeline.current_meeting_id = meeting_id

    def _save_transcript_payload(meeting_id: str, payload: dict):
        result = meetings.save_session(meeting_id, copy.deepcopy(payload))
        for sentence in payload["sentences"]:
            source_meetings[sentence["source_id"]] = meeting_id
        return result

    def _meeting_payload(duration_s: float | None = None, *, all_sources: bool = False) -> dict:
        if active_meeting is not None:
            active_meeting.setdefault("origin_source_id", active_meeting.get("start_source_id", 0))
        annotations: dict[int, list[dict]] = {}
        for note in quality.history:
            row = pipeline.transcript()[note["source_id"] - 1]
            if (
                note.get("source_revision", row["revision"]) != row["revision"]
                or note.get("context_version", pipeline.context_version) != pipeline.context_version
            ):
                continue
            annotations.setdefault(note["source_id"], []).append(note)
        start_source_id = (
            active_meeting.get("origin_source_id", active_meeting.get("start_source_id", 0))
            if active_meeting
            else 0
        )
        sentences = []
        for sentence in pipeline.transcript():
            if not all_sources and sentence["source_id"] <= start_source_id:
                continue
            sentences.append(
                {
                    "source_id": sentence["source_id"],
                    "start": sentence["start"],
                    "end": sentence["end"],
                    "text": sentence["text"],
                    "revised": sentence.get("revised"),
                    "revision": sentence.get("revision", 0),
                    "revision_history": sentence.get("revision_history", []),
                    "context_version": sentence.get("context_version", 1),
                    "confirmed_at": sentence.get("confirmed_at"),
                    "asr_batch_ms": sentence.get("asr_batch_ms"),
                    "recognition": sentence.get("recognition"),
                    "audio_ref": sentence.get("audio_ref"),
                    "audio_recheck_adoptions": sentence.get("audio_recheck_adoptions", []),
                    "semantic_reviews": sentence.get("semantic_reviews", []),
                    "decisions": sentence["decisions"],
                    "annotations": [
                        *annotations.get(sentence["source_id"], []),
                        *sentence.get("annotations", []),
                    ],
                }
            )
        start_partial = active_meeting.get("start_partial_index", 0) if active_meeting else 0
        raw_stream = active_meeting.get("subtitle_raw") if active_meeting else None
        if raw_stream is None:
            raw_stream = pipeline.partial_log[start_partial:]
        return {
            "sentences": sentences,
            "raw_stream": raw_stream,
            "duration_s": (
                active_meeting.get("recorded_seconds", 0) + duration_s
                if active_meeting is not None and duration_s is not None
                else duration_s
            ),
            "ended_at": None,
            "focus": config["session"].get("focus", ""),
            "contexts": _contexts_for(sentences),
            "review_batches": _reviews_for(sentences),
        }

    def _reviews_for(sentences: list[dict]) -> list[dict]:
        ids = {sentence["source_id"] for sentence in sentences}
        return [
            batch
            for batch in quality.semantic_history
            if set(batch["source_revisions"]).issubset(ids)
        ]

    def _contexts_for(sentences: list[dict]) -> list[dict]:
        versions = {sentence.get("context_version", 1) for sentence in sentences}
        versions.update(
            event.get("context_version", 1)
            for sentence in sentences
            for event in sentence["decisions"]
        )
        return [context for context in pipeline.context_history if context["version"] in versions]

    def _save_changed_sources(source_ids: list[int]) -> None:
        targets = set()
        for source_id in source_ids:
            target = source_meetings.get(source_id)
            if target is None and active_meeting is not None:
                target = active_meeting["id"]
            if target is not None:
                targets.add(target)
        for meeting_id in targets:
            payload = _meeting_payload(all_sources=True)
            origin = active_meeting.get("origin_source_id", 0) if active_meeting else 0
            payload["sentences"] = [
                sentence
                for sentence in payload["sentences"]
                if source_meetings.get(sentence["source_id"]) == meeting_id
                or (
                    active_meeting is not None
                    and active_meeting["id"] == meeting_id
                    and sentence["source_id"] > origin
                )
            ]
            payload.pop("duration_s")
            payload["raw_stream"] = []
            payload["contexts"] = _contexts_for(payload["sentences"])
            payload["review_batches"] = _reviews_for(payload["sentences"])
            _save_transcript_payload(meeting_id, payload)
            meetings.mark_summary_stale(meeting_id)

    quality.on_report = _save_changed_sources

    def _recheck_snapshot():
        return {
            **pipeline.capture_context(),
            "meeting_id": pipeline.current_meeting_id,
        }, pipeline.transcript()

    def _recheck_blocked():
        if audio_lock.locked() or file_tasks:
            return "等待录音暂停、结束或文件转写完成，优先处理当前声音"
        if recheck_lock.locked():
            return "等待手动复识别完成"
        return None

    async def _recheck_changed(job, state):
        if job is not None and job.get("meeting_id"):
            try:
                stored = await asyncio.to_thread(
                    meetings.save_recheck_queue_job, job["meeting_id"], copy.deepcopy(job)
                )
                job["archive_fingerprint"] = stored["archive_fingerprint"]
                state = auto_rechecks.state()
            except (MeetingError, OSError) as error:
                job.update(
                    state="error",
                    message="无法保存复查任务：" + str(error),
                    storage_error=str(error),
                )
                state = auto_rechecks.state()
        pipeline.bus.publish({"type": "audio_recheck_queue", **state})

    async def _automatic_compare(job):
        reason = _recheck_blocked()
        if reason:
            raise RecheckDeferred(reason)
        async with audio_lock:
            if job.get("restored"):
                return await archived_rechecker.compare(
                    job["meeting_id"], job["source_ids"], job=job
                )
            return await _compare_live_sources(job["source_ids"], expected=job)

    async def _restore_rechecks():
        restored = await asyncio.to_thread(meetings.recover_recheck_jobs)
        restored["enabled"] = await asyncio.to_thread(
            meetings.recheck_settings, config.get("quality", {}).get("auto_audio_recheck", True)
        )
        return restored

    auto_rechecks = AutomaticRecheckQueue(
        snapshot=_recheck_snapshot,
        blocked=_recheck_blocked,
        compare=_automatic_compare,
        changed=_recheck_changed,
        enabled=config.get("quality", {}).get("auto_audio_recheck", True),
        restore=_restore_rechecks,
        validate=archived_rechecker.valid,
    )
    quality.on_review = auto_rechecks.enqueue

    def _archive_audio(meeting_id, source):
        path = Path(source)
        name = meetings.import_audio(meeting_id, path)
        references = {}
        for sentence in pipeline.transcript():
            ref = sentence.get("audio_ref")
            if not ref:
                continue
            if (ref["kind"] == "pcm" and ref["id"] == path.parent.name) or (
                ref["kind"] == "file" and media_files.get(ref["id"]) == path
            ):
                references[ref["id"]] = {**ref, "name": name}
        return name, list(references.values())

    def _checkpoint_meeting(duration_s: float | None = None):
        """暂停续录的中间落盘：写入本段句子与音频，会议保持进行中状态。"""
        if active_meeting is None:
            return
        payload = _meeting_payload(duration_s)
        new_audio = []
        audio_sources = []
        pending_audio = active_meeting.get("pending_audio", [])
        archived = active_meeting.setdefault("archived_audio", {})
        for source in pending_audio:
            if source not in archived:
                archived[source] = _archive_audio(active_meeting["id"], source)
            name, references = archived[source]
            new_audio.append(name)
            audio_sources.extend(references)
        payload["new_audio"] = new_audio
        payload["audio_sources"] = audio_sources
        payload["recording_checkpoint"] = None
        payload["completed_recording_ids"] = [
            Path(source).parent.name for source in pending_audio if Path(source).suffix == ".pcm"
        ]
        _save_transcript_payload(active_meeting["id"], payload)
        active_meeting["pending_audio"] = []
        active_meeting["recorded_seconds"] = payload["duration_s"] or 0
        active_meeting["start_source_id"] = max(
            (sentence["source_id"] for sentence in pipeline.transcript()), default=0
        )
        active_meeting["start_partial_index"] = len(pipeline.partial_log)

    def _summarize_meeting_async(meeting_id: str, sentences: list[dict], loop):
        """会议总结后台生成：先归档可读，总结完成时广播 meeting_summary。"""

        def emit(event):
            loop.call_soon_threadsafe(pipeline.bus.publish, event)

        if meetings.get(meeting_id, None)["meta"].get("summary_manual"):
            emit({"type": "meeting_summary", "id": meeting_id, "manual": True})
            return

        emit({"type": "meeting_summary_progress", "id": meeting_id, "state": "summarizing"})
        try:
            if summarizer is None:
                local_detail = meetings.get(meeting_id, None)
                meetings.write_summary(
                    meeting_id,
                    render_local_summary(
                        sentences, local_detail["contexts"][-1] if local_detail["contexts"] else {}
                    ),
                    expected_sentences=sentences,
                )
            else:
                detail = meetings.get(meeting_id, None)
                terms = confirmed_terms(sentences)
                result = summarizer.summarize_full(
                    [
                        KeptSegment(
                            text=source_reading(sentence, terms),
                            topic=decision_topic(sentence),
                            label="normal",
                            action_item=decision_action(sentence),
                            seq=sentence["source_id"],
                            density=0.0,
                            quality=source_quality(
                                sentence,
                                sentences=sentences,
                                context=detail["contexts"][-1] if detail["contexts"] else {},
                            ),
                        )
                        for sentence in sentences
                        if not sentence.get("deleted")
                    ],
                    terms,
                    detail["contexts"][-1].get("focus", "")
                    if detail["contexts"]
                    else detail["meta"].get("focus", ""),
                    checkpoint=meetings.summary_checkpoint(meeting_id),
                    progress=lambda phase, completed, total: emit(
                        {
                            "type": "meeting_summary_progress",
                            "id": meeting_id,
                            "phase": phase,
                            "completed": completed,
                            "total": total,
                        }
                    ),
                )
                meetings.write_summary(
                    meeting_id,
                    render_summary_markdown(result),
                    expected_sentences=sentences,
                    audit=result.audit,
                )
        except Exception as error:  # noqa: BLE001 - 总结失败不吞，进事件
            emit({"type": "summary_error", "error": str(error), "id": meeting_id})
            return
        emit({"type": "meeting_summary", "id": meeting_id})

    async def _review_meeting(meeting_id: str, password: str | None = None):
        detail = await asyncio.to_thread(meetings.get, meeting_id, password)
        if not quality.enabled:
            return detail

        def progress(completed, total):
            pipeline.bus.publish(
                {
                    "type": "meeting_quality_progress",
                    "id": meeting_id,
                    "completed": completed,
                    "total": total,
                }
            )

        if pipeline.current_meeting_id == meeting_id:
            ids = [row["source_id"] for row in detail["sentences"] if not row.get("deleted")]
            while await quality.process(pipeline, force=True, source_ids=ids):
                progress(
                    sum(
                        source_quality(row)["verdict"] != "unchecked"
                        for row in pipeline.transcript()
                        if row.get("meeting_id") == meeting_id and not row.get("deleted")
                    ),
                    len(ids),
                )
            detail = await asyncio.to_thread(meetings.get, meeting_id, password)
        else:
            detail = await quality.review_archive(detail, meetings, password, progress)
        pending = [row["source_id"] for row in detail["quality"] if row["verdict"] == "unchecked"]
        if pending:
            raise TranscriptReviewError(
                f"仍有{len(pending)}句未完成核验，原稿已保存，结果未标记完成"
            )
        return detail

    async def _generate_structure(
        meeting_id: str, password: str | None = None, *, replace_manual=False
    ):
        if meeting_id in structure_busy:
            raise HTTPException(status_code=409, detail="此会议的结构图正在生成")
        structure_busy.add(meeting_id)
        loop = asyncio.get_running_loop()

        def progress(done, total, phase):
            loop.call_soon_threadsafe(
                pipeline.bus.publish,
                {
                    "type": "meeting_structure_progress",
                    "id": meeting_id,
                    "state": "generating",
                    "phase": phase,
                    "completed": done,
                    "total": total,
                },
            )

        try:
            detail = await asyncio.to_thread(meetings.get, meeting_id, password)
            if detail["structure"] and detail["structure"].get("manual") and not replace_manual:
                raise HTTPException(status_code=409, detail="人工结构图已保留，重新生成前请确认")
            structure_revision = (
                detail["structure"].get("revision", 0) if detail["structure"] else 0
            )
            detail = await _review_meeting(meeting_id, password)
            contexts = detail["contexts"]
            focus = contexts[-1].get("focus", "") if contexts else detail["meta"].get("focus", "")
            structure = await asyncio.to_thread(
                meeting_map.generate,
                detail["sentences"],
                detail["meta"]["name"],
                focus,
                progress,
                meetings.structure_checkpoint(meeting_id, password),
                detail["summary_audit"] if not detail["meta"].get("summary_stale", False) else None,
                contexts[-1] if contexts else {},
            )
            meetings.write_structure(
                meeting_id,
                structure,
                detail["sentences"],
                password,
                expected_revision=structure_revision,
                replace_manual=replace_manual,
            )
            structure["meeting_id"] = meeting_id
            pipeline.bus.publish(
                {"type": "meeting_structure", "id": meeting_id, "structure": structure}
            )
            return structure
        finally:
            structure_busy.remove(meeting_id)

    async def _complete_meeting(meeting_id: str):
        while await rolling.process(meeting_id, final=True):
            pass
        pipeline.bus.publish(
            {"type": "meeting_summary_progress", "id": meeting_id, "state": "reviewing"}
        )
        try:
            detail = await _review_meeting(meeting_id)
        except Exception as error:  # noqa: BLE001 - 失败保留记录并终止派生内容生成
            quality.state = "error"
            quality.last_error = str(error)
            pipeline.bus.publish({"type": "quality_error", "error": str(error), "id": meeting_id})
            return
        await asyncio.to_thread(
            _summarize_meeting_async, meeting_id, detail["sentences"], asyncio.get_running_loop()
        )
        if config.get("meeting_map", {}).get("enabled", True) and quality.available():
            if meetings.get(meeting_id, None)["structure"] and meetings.get(meeting_id, None)[
                "structure"
            ].get("manual"):
                return
            try:
                await _generate_structure(meeting_id)
            except Exception as error:  # noqa: BLE001 - 后台错误发布到界面
                pipeline.bus.publish(
                    {"type": "meeting_structure_error", "id": meeting_id, "error": str(error)}
                )

    def _schedule_completion(meeting_id: str):
        task = asyncio.create_task(_complete_meeting(meeting_id))
        completion_tasks.add(task)

        def completed(finished):
            completion_tasks.discard(finished)
            if not finished.cancelled() and finished.exception() is not None:
                pipeline.bus.publish(
                    {
                        "type": "meeting_completion_error",
                        "id": meeting_id,
                        "error": str(finished.exception()),
                    }
                )

        task.add_done_callback(completed)

    def _save_active_meeting(duration_s: float | None, loop):
        nonlocal active_meeting
        if active_meeting is None:
            return

        def emit(event):
            loop.call_soon_threadsafe(pipeline.bus.publish, event)

        payload = _meeting_payload(duration_s)
        payload["ended_at"] = datetime.now().isoformat(timespec="seconds")
        saved = meetings.get(active_meeting["id"], None)
        if (
            not payload["sentences"]
            and not active_meeting.get("pending_audio")
            and not saved["sentences"]
            and not saved["meta"].get("audio")
        ):
            meetings.delete(active_meeting["id"], None)
            active_meeting = None
            emit({"type": "meeting_save_progress", "state": "discarded"})
            return
        meeting_id = active_meeting["id"]
        emit({"type": "meeting_save_progress", "state": "saving", "id": meeting_id})
        new_audio = []
        audio_sources = []
        pending_audio = active_meeting.get("pending_audio", [])
        archived = active_meeting.setdefault("archived_audio", {})
        for source in pending_audio:
            if source not in archived:
                archived[source] = _archive_audio(meeting_id, source)
            name, references = archived[source]
            new_audio.append(name)
            audio_sources.extend(references)
        payload["new_audio"] = new_audio
        payload["audio_sources"] = audio_sources
        payload["recording_checkpoint"] = None
        payload["completed_recording_ids"] = [
            Path(source).parent.name for source in pending_audio if Path(source).suffix == ".pcm"
        ]
        _save_transcript_payload(meeting_id, payload)
        active_meeting = None
        emit(
            {"type": "meeting_saved", "id": meeting_id, "sentence_count": len(payload["sentences"])}
        )
        # 归档立即可读；总结在后台生成，完成时单独广播
        loop.call_soon_threadsafe(_schedule_completion, meeting_id)

    async def _live_finished():
        duration = live.journal.written / 32000 if live.journal is not None else None
        if active_meeting is not None and active_meeting.get("kind") == "live":
            run_id = live.status.get("run_id")
            recordings = Path(asr.config.get("recording_directory", data_root("Recordings")))
            pcm = recordings / str(run_id) / "audio.pcm"
            if pcm.is_file():
                active_meeting.setdefault("pending_audio", []).append(str(pcm))
            if active_meeting.get("paused"):
                # 暂停续录：把本段音频与句子先并入会议但不归档，恢复后继续写入同一场
                await asyncio.to_thread(_checkpoint_meeting, duration)
                active_meeting["checkpointed_run_id"] = run_id
                while await rolling.process(active_meeting["id"]):
                    pass
            else:
                await asyncio.to_thread(_save_active_meeting, duration, asyncio.get_running_loop())

    live.on_finished = _live_finished

    owner_started_at = psutil.Process().create_time()

    async def _autosave_meeting():
        while True:
            await asyncio.sleep(3)
            current = active_meeting
            if current is None or current.get("paused"):
                continue
            journal = current.get("journal")
            if (
                current.get("kind") == "live"
                and live.journal is not None
                and live.journal.directory.name == live.status.get("run_id")
            ):
                journal = live.journal
            duration = journal.written / 32000 if journal is not None else None
            payload = copy.deepcopy(_meeting_payload(duration))
            partial_index = len(pipeline.partial_log)
            if duration is None:
                payload.pop("duration_s")
            if journal is not None:
                offset = live.audio_offset if current.get("kind") == "live" else 0
                ends = [
                    row["end"] - offset
                    for row in payload["sentences"]
                    if row.get("end") is not None
                    and (row.get("audio_ref") or {}).get("id") == journal.directory.name
                ]
                payload["recording_checkpoint"] = {
                    "id": journal.directory.name,
                    "offset": offset,
                    "bytes": journal.written,
                    "owner_pid": os.getpid(),
                    "owner_started_at": owner_started_at,
                    "recorded_before_s": current.get("recorded_seconds", 0),
                    "confirmed_seconds": max(ends, default=0),
                }
                await live._worker(journal.sync)
            await live._worker(_save_transcript_payload, current["id"], payload)
            if active_meeting is current:
                current["start_partial_index"] = max(
                    current.get("start_partial_index", 0), partial_index
                )
            pipeline.bus.publish(
                {
                    "type": "meeting_checkpoint",
                    "id": current["id"],
                    "sentences": len(payload["sentences"]),
                    "saved_at": datetime.now().isoformat(timespec="seconds"),
                    "recorded_seconds": duration,
                }
            )

    def _autosave_finished(task):
        if not task.cancelled() and task.exception() is not None:
            pipeline.bus.publish(
                {"type": "meeting_checkpoint_error", "error": str(task.exception())}
            )

    async def _rolling_loop():
        while True:
            await asyncio.sleep(1)
            current = active_meeting
            if current is not None and not current.get("paused"):
                interval = config.get("rolling_summary_s", 120)
                covered = (
                    rolling.status.get("covered_s", 0)
                    if rolling.status.get("meeting_id") == current["id"]
                    else 0
                )
                boundary = (int(covered // interval) + 1) * interval if interval else 0
                confirmed = max(
                    (
                        row.get("end") or 0
                        for row in pipeline.transcript()
                        if row.get("meeting_id") == current["id"]
                    ),
                    default=0,
                )
                blocked = rolling.status.get("meeting_id") == current["id"] and rolling.status.get(
                    "state"
                ) in {"error", "stale", "processing"}
                if interval and confirmed >= boundary and not blocked:
                    await rolling.process(current["id"])
                elif not blocked and (
                    confirmed != rolling.status.get("confirmed_s")
                    or rolling.status.get("meeting_id") != current["id"]
                ):
                    rolling.status = {
                        "state": "waiting" if interval else "disabled",
                        "meeting_id": current["id"],
                        "covered_s": covered,
                        "next_s": boundary,
                        "confirmed_s": confirmed,
                    }
                    pipeline.bus.publish({"type": "rolling_summary_progress", **rolling.status})

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        recording_root = Path(asr.config.get("recording_directory", data_root("Recordings")))
        app.state.recovered_recordings = await asyncio.to_thread(
            recover_recordings, meetings, recording_root
        )
        if (asr.config.get("live_backend") == "sensevoice" and models.installed("sensevoice")) or (
            asr.config.get("live_backend") == "zipformer" and models.installed("zipformer")
        ):
            await live.prepare()
        pipeline.start()
        quality.start(pipeline)
        auto_rechecks.start()
        checkpoint_task = asyncio.create_task(_autosave_meeting())
        checkpoint_task.add_done_callback(_autosave_finished)
        rolling_task = asyncio.create_task(_rolling_loop())
        rolling_task.add_done_callback(_autosave_finished)
        try:
            yield
        finally:
            checkpoint_task.cancel()
            rolling_task.cancel()
            await asyncio.gather(rolling_task, return_exceptions=True)
            checkpoint_results = await asyncio.gather(checkpoint_task, return_exceptions=True)
            checkpoint_error = next(
                (
                    result
                    for result in checkpoint_results
                    if isinstance(result, BaseException)
                    and not isinstance(result, asyncio.CancelledError)
                ),
                None,
            )
            tasks = list(file_tasks)
            for task in tasks:
                task.cancel()
            try:
                try:
                    await quality.stop()
                finally:
                    try:
                        await auto_rechecks.stop()
                    finally:
                        await live.stop()
            finally:
                try:
                    results = await asyncio.gather(*tasks, return_exceptions=True)
                    for result in results:
                        if isinstance(result, BaseException) and not isinstance(
                            result, asyncio.CancelledError
                        ):
                            raise result
                finally:
                    try:
                        await pipeline.stop()
                        await asyncio.gather(*list(completion_tasks))
                    finally:
                        engine.unload()
                        if checkpoint_error is not None:
                            raise checkpoint_error

    app = FastAPI(lifespan=lifespan, title="stream-filter")

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, error):
        return JSONResponse(
            {
                "detail": [
                    {key: value for key, value in item.items() if key in {"loc", "msg", "type"}}
                    for item in error.errors()
                ]
            },
            status_code=422,
        )

    @app.exception_handler(MeetingError)
    async def meeting_error(request, error):
        return JSONResponse({"detail": str(error)}, status_code=409)

    @app.exception_handler(PromptBudgetError)
    async def prompt_budget_error(request, error):
        return JSONResponse({"detail": str(error)}, status_code=422)

    @app.exception_handler(AudioRecheckError)
    async def audio_recheck_error(request, error):
        return JSONResponse({"detail": str(error)}, status_code=422)

    @app.exception_handler(CandidateReviewError)
    async def candidate_review_error(request, error):
        return JSONResponse(
            {"detail": str(error), "local_results": error.local_results}, status_code=502
        )

    @app.exception_handler(TranscriptReviewError)
    async def transcript_review_error(request, error):
        return JSONResponse({"detail": str(error)}, status_code=502)

    @app.exception_handler(CaptureError)
    async def capture_error(request, error):
        return JSONResponse({"detail": str(error)}, status_code=503)

    pairing_config = config.get("pairing", {})
    pairing = PairingManager(
        token_ttl_s=pairing_config.get("token_ttl_s", 300),
        session_ttl_s=pairing_config.get("session_ttl_s", 43200),
    )
    app.state.pairing = pairing
    app.state.pipeline = pipeline
    app.state.live = live
    app.state.auto_rechecks = auto_rechecks
    app.state.quality = quality
    app.add_middleware(PairingMiddleware, manager=pairing)
    app.include_router(create_pairing_router(pairing, STATIC_DIR, pairing_connection))
    app.include_router(create_event_router(pipeline.bus, pairing))

    async def forward_results(results):
        async for front in results:
            for event in asr.events(front):
                await pipeline.push_asr_event(event)

    @app.get("/")
    async def index():
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/api/version")
    async def version():
        return load_yaml(REPO_ROOT / "config/release.yaml")

    @app.get("/api/help/{document}")
    async def help_document(document: str):
        documents = {
            "guide": "docs/user-guide.md",
            "components": "docs/components.md",
            "changes": "docs/user-changes.md",
        }
        if document not in documents:
            raise HTTPException(status_code=404, detail="教程章节不存在")
        relative = documents[document]
        path = (
            REPO_ROOT / "help" / Path(relative).name
            if getattr(sys, "frozen", False)
            else REPO_ROOT / relative
        )
        return FileResponse(path, media_type="text/markdown; charset=utf-8")

    @app.get("/api/settings")
    async def settings_status():
        key_env = config["llm"]["api"].get("api_key_env", "DEEPSEEK_API_KEY")
        key = os.environ.get(key_env, "")
        return {
            "provider": "api",
            "model": config["llm"]["api"]["model"],
            "base_url": os.environ.get(
                config["llm"]["api"].get("base_url_env", "DEEPSEEK_BASE_URL"),
                "https://api.deepseek.com",
            ),
            "key_configured": bool(key),
            "key_hint": ("…" + key[-4:]) if key else "",
            "summary_ready": summarizer is not None,
            "summary_error": summary_error,
            "timeout_s": config["llm"]["api"].get("timeout_s", 60),
        }

    @app.post("/api/settings/key")
    async def set_api_key(body: ApiKeyBody):
        nonlocal summarizer, summary_error
        key_env = config["llm"]["api"].get("api_key_env", "DEEPSEEK_API_KEY")
        if body.base_url:
            from stream_filter.server.model_store import assert_public_http_url

            try:
                assert_public_http_url(body.base_url)
            except ValueError as error:
                raise HTTPException(status_code=422, detail=str(error)) from error
            save_user_env_value(
                config["llm"]["api"].get("base_url_env", "DEEPSEEK_BASE_URL"),
                body.base_url.rstrip("/"),
            )
        if body.api_key:
            if len(body.api_key.strip()) < 8:
                raise HTTPException(status_code=422, detail="密钥长度不正确")
            save_user_env_value(key_env, body.api_key.strip())
        config["llm"]["api"]["timeout_s"] = body.timeout_s
        save_user_env_value("STREAM_FILTER_API_TIMEOUT", str(body.timeout_s))
        save_user_env_value("STREAM_FILTER_SUMMARY_ENABLED", "1" if body.summary_enabled else "0")
        try:
            summarizer = Summarizer(config) if body.summary_enabled else None
        except RuntimeError as error:
            summarizer = None
            summary_error = str(error)
            raise HTTPException(status_code=400, detail=str(error)) from error
        pipeline.summarizer = summarizer
        quality._adapter = None
        summary_error = None
        pipeline.bus.publish(
            {
                "type": "settings",
                "summary_ready": summarizer is not None,
                "quality_available": quality.available(),
            }
        )
        return {"summary_ready": summarizer is not None, "quality_available": quality.available()}

    @app.post("/api/settings/test")
    async def test_service():
        import httpx

        from stream_filter.llm.api_adapter import ApiAdapter

        try:
            adapter = ApiAdapter(config["llm"]["api"])
            result = await asyncio.to_thread(adapter.check_connection)
        except httpx.HTTPStatusError as error:
            raise HTTPException(
                status_code=502,
                detail=f"在线服务返回 HTTP {error.response.status_code}，请检查地址、密钥和账户权限",
            ) from error
        except (httpx.RequestError, RuntimeError, ValueError) as error:
            raise HTTPException(status_code=502, detail=str(error)) from error
        return result

    @app.get("/api/meetings")
    def meeting_topics():
        return {"root": str(meetings.root), "topics": meetings.topics()}

    @app.post("/api/meetings/topics", status_code=201)
    async def meeting_topic_create(body: TopicCreate):
        try:
            return meetings.create_topic(body.name)
        except MeetingError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @app.post("/api/meetings/topics/{name}/lock")
    async def topic_lock(name: str, body: MeetingLock):
        try:
            return meetings.lock_topic(name, body.password)
        except MeetingError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @app.patch("/api/meetings/topics/{name}")
    async def topic_rename(name: str, body: TopicCreate):
        if audio_lock.locked() or file_tasks:
            raise HTTPException(status_code=409, detail="请在本次录制或转写结束后重命名文件夹")
        return meetings.rename_topic(name, body.name)

    @app.post("/api/meetings/topics/{name}/unlock")
    async def topic_unlock(name: str, body: MeetingLock):
        try:
            return meetings.unlock_topic(name, body.password)
        except MeetingError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @app.get("/api/meetings/{meeting_id}/audio/{name}")
    def meeting_audio(meeting_id: str, name: str, password: str = ""):
        try:
            return FileResponse(meetings.audio_path(meeting_id, name, password or None))
        except MeetingError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error

    @app.get("/api/meetings/{meeting_id}")
    def meeting_detail(meeting_id: str, password: str = ""):
        try:
            return meetings.get(meeting_id, password or None)
        except MeetingError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error

    @app.post("/api/meetings/{meeting_id}/audio-recheck")
    async def recheck_meeting_audio(meeting_id: str, body: AudioRecheckRequest):
        return (
            await archived_rechecker.compare(meeting_id, [body.source_id], body.password or None)
        )[0]

    @app.put("/api/meetings/{meeting_id}/transcript")
    async def meeting_transcript_update(meeting_id: str, body: TranscriptUpdate):
        try:
            detail = meetings.get(meeting_id, body.password or None)
            scene = (
                detail["contexts"][-1]
                if detail["contexts"]
                else {"focus": detail["meta"].get("focus", "")}
            )
            topics = scene.get("topics") or _focus_topics(scene.get("focus", ""), {})
            revisions = []
            for revision in body.sentences:
                live_row = next(
                    (
                        row
                        for row in pipeline.transcript()
                        if row.get("meeting_id") == meeting_id
                        and row["source_id"] == revision.source_id
                    ),
                    None,
                )
                if (
                    active_meeting
                    and active_meeting["id"] == meeting_id
                    and revision.source_id == 0
                ):
                    raise HTTPException(
                        status_code=409,
                        detail="录制中的补充内容请写入会议总结，避免与新发言编号冲突",
                    )
                if live_row is not None and pipeline.current_meeting_id == meeting_id:
                    if revision.deleted or revision.audio_recheck_id:
                        raise HTTPException(
                            status_code=409, detail="正在录制的原句请通过实时编辑保存"
                        )
                    expected = (
                        revision.expected_revision
                        if revision.expected_revision is not None
                        else live_row["revision"]
                    )
                    try:
                        await pipeline.revise(revision.source_id, revision.text, expected)
                    except ValueError as error:
                        raise HTTPException(status_code=409, detail=str(error)) from error
                    _save_changed_sources([revision.source_id])
                    continue
                data = revision.model_dump()
                if revision.text.strip() and not revision.deleted:
                    decision = await asyncio.to_thread(
                        pipeline.router.decide,
                        revision.text,
                        topics,
                        scene.get("effective", pipeline.policy.effective()),
                        context=scene,
                    )
                    data["decisions"] = [
                        {
                            "label": decision.label,
                            "topic": decision.topic,
                            "density": decision.density,
                            "action_item": decision.action_item,
                            "reasons": decision.reasons,
                            "details": decision.details,
                        }
                    ]
                revisions.append(data)
            if not revisions:
                return {"updated": len(body.sentences)}
            return meetings.update_transcript(
                meeting_id,
                revisions,
                body.password or None,
            )
        except MeetingError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @app.put("/api/meetings/{meeting_id}/terms")
    async def meeting_terms_update(meeting_id: str, body: TermsUpdate):
        if active_meeting and active_meeting["id"] == meeting_id:
            raise HTTPException(
                status_code=409, detail="当前会议请通过实时校对采纳术语，结束后可统一核验"
            )
        try:
            return meetings.confirm_terms(
                meeting_id,
                [term.model_dump(mode="json") for term in body.terms],
                body.password or None,
            )
        except (MeetingError, ValueError) as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @app.put("/api/meetings/{meeting_id}/summary")
    async def meeting_summary_update(meeting_id: str, body: SummaryUpdate):
        try:
            result = await asyncio.to_thread(
                meetings.update_summary,
                meeting_id,
                body.text,
                body.password or None,
                body.expected_revision,
            )
            pipeline.bus.publish({"type": "meeting_summary", "id": meeting_id, "manual": True})
            return result
        except MeetingError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @app.patch("/api/meetings/{meeting_id}")
    async def meeting_patch(meeting_id: str, body: MeetingPatch):
        try:
            if body.name is not None:
                meetings.rename(meeting_id, body.name, body.password or None)
            if body.topic is not None:
                return meetings.move(meeting_id, body.topic, body.password or None)
            return {"name": body.name}
        except MeetingError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @app.delete("/api/meetings/{meeting_id}")
    async def meeting_delete(meeting_id: str, body: MeetingDelete):
        try:
            return meetings.delete(meeting_id, body.password or None)
        except MeetingError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @app.post("/api/meetings/{meeting_id}/lock")
    async def meeting_lock(meeting_id: str, body: MeetingLock):
        try:
            return meetings.lock(meeting_id, body.password)
        except MeetingError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @app.post("/api/meetings/{meeting_id}/unlock")
    async def meeting_unlock(meeting_id: str, body: MeetingLock):
        try:
            return meetings.unlock(meeting_id, body.password)
        except MeetingError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @app.post("/api/meetings/{meeting_id}/summarize", status_code=202)
    async def meeting_summarize(meeting_id: str, body: RegenerateSummary):
        try:
            detail = meetings.get(meeting_id, body.password or None)
        except MeetingError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error

        summary_revision = detail["meta"].get("summary_revision", 0)
        if body.expected_revision is not None and body.expected_revision != summary_revision:
            raise HTTPException(status_code=409, detail="总结已经更新，请重新核对")
        if detail["meta"].get("summary_manual") and not body.replace_manual:
            raise HTTPException(status_code=409, detail="人工总结已保留，重新生成前请确认")

        if summarizer is not None:
            detail = await _review_meeting(meeting_id, body.password or None)

        loop = asyncio.get_running_loop()

        def summary_progress(phase, completed, total):
            loop.call_soon_threadsafe(
                pipeline.bus.publish,
                {
                    "type": "meeting_summary_progress",
                    "id": meeting_id,
                    "phase": phase,
                    "completed": completed,
                    "total": total,
                },
            )

        def run():
            if summarizer is None:
                meetings.write_summary(
                    meeting_id,
                    render_local_summary(
                        detail["sentences"], detail["contexts"][-1] if detail["contexts"] else {}
                    ),
                    expected_sentences=detail["sentences"],
                    expected_revision=summary_revision,
                    replace_manual=body.replace_manual,
                )
                return
            terms = confirmed_terms(detail["sentences"])
            segments = [
                KeptSegment(
                    text=source_reading(sentence, terms),
                    topic=decision_topic(sentence),
                    label="normal",
                    action_item=decision_action(sentence),
                    seq=sentence["source_id"],
                    density=0.0,
                    quality=source_quality(
                        sentence,
                        sentences=detail["sentences"],
                        context=detail["contexts"][-1] if detail["contexts"] else {},
                    ),
                )
                for sentence in detail["sentences"]
                if not sentence.get("deleted")
                and (
                    sentence["revised"] if sentence.get("revised") is not None else sentence["text"]
                ).strip()
            ]
            context = (
                detail["contexts"][-1].get("focus", "")
                if detail["contexts"]
                else detail["meta"].get("focus", "")
            )
            result = summarizer.summarize_full(
                segments,
                terms,
                context,
                checkpoint=meetings.summary_checkpoint(meeting_id, body.password or None),
                progress=summary_progress,
            )
            markdown = render_summary_markdown(result)
            meetings.write_summary(
                meeting_id,
                markdown,
                expected_sentences=detail["sentences"],
                audit=result.audit,
                expected_revision=summary_revision,
                replace_manual=body.replace_manual,
            )
            pipeline.bus.publish({"type": "meeting_summary", "id": meeting_id})

        await asyncio.to_thread(run)
        return {"saved": True}

    @app.post("/api/meetings/{meeting_id}/review")
    async def review_saved_meeting(meeting_id: str, body: MeetingDelete):
        if not quality.enabled or not quality.available():
            raise HTTPException(
                status_code=409, detail="请先在服务设置开启在线核验；原稿与本地录音功能不受影响"
            )
        detail = await _review_meeting(meeting_id, body.password or None)
        return {"quality": detail["quality"], "review_batches": len(detail["review_batches"])}

    @app.get("/api/models")
    async def model_catalog():
        from stream_filter.server.device_profile import detect, recommend_models

        installed = {entry["id"] for entry in models.catalog() if entry["installed"]}
        profile = detect()
        recommended = recommend_models(profile, installed)
        entries = [
            {**entry, "recommended": recommended.get(entry["id"], False)}
            for entry in models.catalog()
        ]
        return {
            "models": entries,
            "progress": models.progress,
            "device": profile,
            "download_directory": str(models.models_directory),
        }

    @app.get("/api/device-profile")
    async def device_profile():
        from stream_filter.server.device_profile import detect, recommend_models

        installed = {entry["id"] for entry in models.catalog() if entry["installed"]}
        profile = detect()
        return {**profile, "recommendations": recommend_models(profile, installed)}

    @app.get("/api/data-roots")
    async def data_roots():
        """用户数据目录的唯一出口：桌面壳等外部组件从这里取路径做校验，不自行拼接。"""
        return {
            "meetings": str(meetings_root),
            "recordings": str(Path(asr.config.get("recording_directory", data_root("Recordings")))),
            "models": str(models.models_directory)
            if model_store is not None or models_directory
            else str(data_root("Models")),
            "subtitles": str(data_root("Subtitles")),
        }

    @app.get("/api/themes")
    async def themes():
        """用户主题：static/themes/ 下每个 css 文件即一个主题，放入即出现。"""
        directory = Path(__file__).parent / "static" / "themes"
        if not directory.is_dir():
            return []
        entries = []
        for path in sorted(directory.glob("*.css")):
            name, description = theme_metadata(path)
            entries.append({"id": path.stem, "name": name, "description": description})
        return entries

    @app.post("/api/models", status_code=202)
    async def model_download(body: ModelDownload):
        if models.task is not None and not models.task.done():
            raise HTTPException(status_code=409, detail="已有模型正在下载，请等待完成")
        if models.installed(body.model):
            raise HTTPException(status_code=409, detail="该模型已安装")
        try:
            return await models.download(body.model)
        except RuntimeError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @app.get("/api/asr/engine")
    async def asr_engine():
        model_id = "qwen3-mlx-recheck" if contextual_model_id() == "qwen3-mlx" else "qwen3-recheck"
        return {
            "engine": asr.config.get("live_backend") or "whisper",
            "recognition_context": effective_recognition_context(asr.config),
            "learned_terms": asr.config.get("learned_terms", []),
            "enhanced_recheck": {
                "model_id": model_id,
                "installed": models.installed(model_id),
                "enabled": config.get("quality", {}).get("enhanced_audio_recheck", True),
            },
        }

    @app.post("/api/asr/engine")
    async def set_asr_engine(body: AsrEngineChoice):
        if file_tasks or audio_lock.locked():
            raise HTTPException(status_code=409, detail="请先停止音频，再切换识别引擎")
        if body.engine == "zipformer":
            if not models.installed("zipformer"):
                raise HTTPException(status_code=409, detail="请先在模型管理下载中英文实时识别模型")
            asr.config["zipformer_model_dir"] = str(models.target_for("zipformer"))
        if body.engine == "qwen3":
            model_id = contextual_model_id()
            if not models.installed(model_id):
                raise HTTPException(
                    status_code=409, detail="请先在模型管理下载Qwen3-ASR上下文识别模型"
                )
            asr.config["qwen3_model_dir"] = str(models.target_for(model_id))
            asr.config["qwen3_runtime"] = "mlx" if model_id == "qwen3-mlx" else "onnx"
        if body.engine == "sensevoice":
            if not models.installed("sensevoice"):
                raise HTTPException(
                    status_code=409, detail="SenseVoice 模型未安装，请先在模型管理中下载"
                )
            config["asr"]["sensevoice_model_dir"] = str(models.target_for("sensevoice"))
        if body.engine == "whisper":
            if not models.installed("faster-whisper-small"):
                raise HTTPException(
                    status_code=409, detail="Whisper 模型未安装，请先在模型管理中下载 Whisper small"
                )
            asr.config["model_dir"] = str(models.target_for("faster-whisper-small"))
        asr.config["live_backend"] = "" if body.engine == "whisper" else body.engine
        current_policy = config.get("response_policy")
        policy = response_policy(
            current_policy["preset"] if current_policy else "fast",
            current_policy["max_wait_s"] if current_policy else None,
            body.engine,
            config.get("rolling_summary_s", 120),
        )
        live.recognizer = None
        apply_response_policy(policy, config, live, quality, pipeline)
        file_asr.model = None
        return {"engine": asr.config.get("live_backend") or "whisper"}

    @app.get("/api/quality")
    async def quality_status():
        report = quality.last_report
        return {
            "enabled": quality.enabled,
            "available": quality.available(),
            "calls": quality.calls,
            "error": quality.last_error,
            "annotations": quality.active_annotations(pipeline),
            "context_suggestion": report.context_suggestion if report else "",
            "assessments": [item.model_dump() for item in report.assessments] if report else [],
            "sentence_checks": [item.model_dump() for item in report.sentence_checks]
            if report
            else [],
            "state": quality.state,
        }

    @app.get("/api/audio-recheck/queue")
    async def audio_recheck_queue():
        return auto_rechecks.state()

    @app.post("/api/audio-recheck/queue")
    async def audio_recheck_settings(body: AutomaticRecheckSettings):
        await asyncio.to_thread(meetings.save_recheck_settings, body.enabled)
        await auto_rechecks.set_enabled(body.enabled)
        return auto_rechecks.state()

    @app.post("/api/audio-recheck/queue/recover")
    async def audio_recheck_recover():
        if auto_rechecks.recovering:
            raise HTTPException(status_code=409, detail="正在恢复复查记录，请等待完成")
        await auto_rechecks.recover()
        return auto_rechecks.state()

    @app.post("/api/quality/review")
    async def review_recent(body: ReviewRequest):
        if not quality.enabled or not quality.available():
            raise HTTPException(status_code=409, detail="请在服务设置中开启分段语义复核")
        source_ids = body.source_ids or [
            sentence["source_id"] for sentence in pipeline.transcript()[-20:]
        ]
        for source_id in source_ids:
            if source_id in source_meetings:
                meetings.get(source_meetings[source_id], None)
        batch = await quality.process(pipeline, force=True, source_ids=source_ids, retry=True)
        return {
            "reviewed": len(batch["source_revisions"]) if batch else 0,
            "applied": batch["applied"] if batch else 0,
        }

    @app.get("/api/structure")
    async def structure_status():
        result = {
            "enabled": config.get("meeting_map", {}).get("enabled", True),
            "available": quality.available(),
            "generating": sorted(structure_busy),
        }
        if pipeline.current_meeting_id:
            detail = meetings.get(pipeline.current_meeting_id, None)
            result.update(
                meeting_id=pipeline.current_meeting_id,
                structure=detail["structure"],
                stale=detail["meta"].get("structure_stale", False),
            )
        return result

    @app.post("/api/structure/settings")
    async def structure_settings(body: QualitySwitch):
        config.setdefault("meeting_map", {})["enabled"] = body.enabled
        return {"enabled": body.enabled}

    @app.post("/api/structure")
    async def structure_generate(body: StructureRequest):
        meeting_id = body.meeting_id
        if meeting_id is None:
            if active_meeting is None:
                meeting_id = pipeline.current_meeting_id
                if meeting_id is None:
                    raise HTTPException(
                        status_code=409, detail="请开始记录或从会议文件夹打开一场会议"
                    )
            else:
                meeting_id = active_meeting["id"]
                payload = _meeting_payload()
                payload["raw_stream"] = []
                _save_transcript_payload(meeting_id, payload)
        try:
            return await _generate_structure(
                meeting_id, body.password or None, replace_manual=body.replace_manual
            )
        except RuntimeError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=502, detail=str(error)) from error

    @app.post("/api/quality")
    async def quality_switch(body: QualitySwitch):
        if body.enabled and not quality.available():
            raise HTTPException(
                status_code=409,
                detail="请在服务设置中保存DeepSeek密钥，再开启语段复核",
            )
        quality.enabled = body.enabled
        pipeline.bus.publish({"type": "quality_switch", "enabled": body.enabled})
        return {"enabled": quality.enabled}

    @app.post("/api/context/suggest", status_code=202)
    async def context_suggest():
        if not quality.available():
            raise HTTPException(
                status_code=409,
                detail="未配置 DEEPSEEK_API_KEY，无法生成场景建议；填入密钥后重启服务",
            )
        sentences = pipeline.transcript()
        if not sentences:
            raise HTTPException(status_code=409, detail="还没有转写内容，先开始监听或导入录音")
        focus = config["session"].get("focus", "")
        suggestion = await asyncio.to_thread(quality.suggest, sentences, focus)
        pipeline.bus.publish(
            {
                "type": "context_suggestion",
                "focus": suggestion.focus,
                "terminology": suggestion.terminology,
                "topics": suggestion.topics,
            }
        )
        return suggestion

    @app.get("/api/audio/sources")
    async def audio_sources():
        return await platform_audio_sources()

    @app.post("/api/audio/permission")
    async def audio_permission():
        return {"permission": await request_audio_permission()}

    @app.get("/api/audio/live")
    async def live_status():
        return live.status

    @app.get("/api/audio/response-policy")
    async def get_response_policy():
        return config.get("response_policy") or response_policy(
            "custom",
            config["asr"].get("live_max_utterance_s", 30),
            config["asr"].get("live_backend", "whisper"),
            config.get("rolling_summary_s"),
        )

    @app.get("/api/rolling-summaries")
    async def rolling_summaries_status():
        meeting_id = active_meeting["id"] if active_meeting else pipeline.current_meeting_id
        detail = await asyncio.to_thread(meetings.get, meeting_id, None) if meeting_id else None
        entries = detail["rolling_summaries"] if detail else []
        covered = max(
            (entry["end_s"] for entry in entries if entry["state"] in {"complete", "stale"}),
            default=0,
        )
        interval = config.get("rolling_summary_s", 120)
        return {
            **rolling.status,
            "meeting_id": meeting_id,
            "covered_s": covered,
            "next_s": (int(covered // interval) + 1) * interval if interval else 0,
            "confirmed_s": max((row.get("end") or 0 for row in detail["sentences"]), default=0)
            if detail
            else 0,
            "entries": entries,
        }

    @app.post("/api/meetings/{meeting_id}/rolling-summaries/retry")
    async def rolling_summary_retry(meeting_id: str, body: MeetingDelete):
        meetings.get(meeting_id, body.password or None)
        if rolling.lock.locked():
            raise HTTPException(status_code=409, detail="过程小结正在生成，请等待当前请求完成")
        detail = meetings.get(meeting_id, body.password or None)
        final = bool(detail["meta"].get("ended_at"))
        completed = await rolling.process(
            meeting_id, final=final, retry=True, password=body.password or None
        )
        while completed:
            completed = await rolling.process(
                meeting_id, final=final, password=body.password or None
            )
        return await asyncio.to_thread(meetings.get, meeting_id, body.password or None)

    @app.put("/api/meetings/{meeting_id}/rolling-summaries/{entry_id}")
    async def rolling_summary_edit(meeting_id: str, entry_id: str, body: SummaryUpdate):
        if body.expected_revision is None:
            raise HTTPException(status_code=422, detail="请提供当前小结版本")
        entry = await asyncio.to_thread(
            meetings.edit_rolling_summary,
            meeting_id,
            entry_id,
            body.text,
            body.expected_revision,
            body.password or None,
        )
        pipeline.bus.publish({"type": "meeting_rolling_summary", "id": meeting_id, "entry": entry})
        return entry

    @app.get("/api/online-services")
    async def online_services():
        speech = config["asr"]
        hybrid = config.get("asr_hybrid", {})
        return {
            "asr_provider": "hybrid"
            if live.verifier is not None and speech.get("online_provider", "local") == "local"
            else speech.get("online_provider", "local"),
            "asr_hybrid_provider": hybrid.get("provider") or "fun-asr",
            "asr_hybrid_mode": hybrid.get("mode")
            if hybrid.get("mode") in {"verify", "share"}
            else "verify",
            "decision_provider": config.get("decision_provider", "laya"),
            "fun_asr_model": speech.get("fun_asr", {}).get("model", "fun-asr-realtime"),
            "fun_asr_base_url": speech.get("fun_asr", {}).get("base_url", ""),
            "region": speech.get("fun_asr", {}).get("region", "cn-beijing"),
            "workspace_id": speech.get("fun_asr", {}).get("workspace_id", ""),
            "groq_model": speech.get("groq", {}).get("model", "whisper-large-v3-turbo"),
            "groq_base_url": speech.get("groq", {}).get("base_url", ""),
            "jev_model": config.get("jev", {}).get("model", "jev-latest"),
            "timeout_s": speech.get("fun_asr", {}).get("timeout_s", 30),
            "jev_timeout_s": config.get("jev", {}).get("timeout_s", 10),
            "configured": {
                "fun-asr": bool(os.environ.get("DASHSCOPE_ASR_API_KEY")),
                "groq": bool(os.environ.get("GROQ_ASR_API_KEY")),
                "jev": bool(os.environ.get("JEV_API_KEY")),
            },
            "scope": "在线ASR发送所选来源的声音；混合识别仅发送抽样确认句音频；在线分类发送原句、会议目标与前后文。设置只在本机修改，录制前应用。",
        }

    @app.post("/api/online-services")
    async def save_online_services(body: OnlineServices):
        backlog = pipeline.state()["analysis_backlog"]
        if (
            audio_lock.locked()
            or file_tasks
            or backlog["pending"]
            or backlog["processing"]
            or recheck_lock.locked()
        ):
            raise HTTPException(
                status_code=409,
                detail="当前声音或分析仍在处理；完成或暂停并处理完当前内容后可切换服务",
            )
        supplied = {
            "DASHSCOPE_ASR_API_KEY": body.fun_asr_key.strip(),
            "GROQ_ASR_API_KEY": body.groq_key.strip(),
            "JEV_API_KEY": body.jev_key.strip(),
        }
        for value in supplied.values():
            if value and (len(value) < 8 or "\n" in value or "\r" in value):
                raise HTTPException(status_code=422, detail="服务密钥格式无效")
        chosen = []
        cloud_provider = (
            body.asr_hybrid_provider if body.asr_provider == "hybrid" else body.asr_provider
        )
        try:
            validate_online_context(cloud_provider, effective_recognition_context(config["asr"]))
            if cloud_provider == "groq":
                audio_base_url(body.groq_base_url)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        if cloud_provider == "fun-asr":
            if not (body.workspace_id or body.fun_asr_base_url):
                raise HTTPException(
                    status_code=422, detail="请填写工作空间编号，或提供自定义实时识别服务地址"
                )
            chosen.append("DASHSCOPE_ASR_API_KEY")
        if cloud_provider == "groq":
            chosen.append("GROQ_ASR_API_KEY")
        if body.decision_provider == "jev":
            chosen.append("JEV_API_KEY")
        if any(not (supplied[name] or os.environ.get(name)) for name in chosen):
            raise HTTPException(
                status_code=422, detail="请填写所选在线服务的独立密钥；选择本地处理无需密钥"
            )
        current = pipeline.router
        # 混合模式的在线兜底凭据可选，未配置时保留本地判断。
        config["jev"] = {"model": body.jev_model, "timeout_s": body.jev_timeout_s}
        if body.decision_provider == "jev":
            candidate = JevCascadeRouter(
                JevEngine(body.jev_model, body.jev_timeout_s),
                {"base": current.base, "policy": current.policy},
                current.action_instructions,
            )
        elif body.decision_provider == "hybrid":
            candidate = hybrid_router_for(local_router, config)
        else:
            local_router.action_instructions = current.action_instructions
            candidate = local_router
        if models.installed("laya-" + config["decision"].get("variant", "fp16")):
            candidate.validate_context(pipeline.tracker.topics, pipeline.capture_context())
        for name, value in supplied.items():
            if value:
                save_user_env_value(name, value)
        pipeline.router = candidate
        config["decision_provider"] = body.decision_provider
        config["asr"].update(
            online_provider="local" if body.asr_provider == "hybrid" else body.asr_provider,
            fun_asr={
                "model": body.fun_asr_model,
                "base_url": body.fun_asr_base_url,
                "region": body.region,
                "workspace_id": body.workspace_id,
                "timeout_s": body.timeout_s,
            },
            groq={
                "model": body.groq_model,
                "timeout_s": body.timeout_s,
                "base_url": body.groq_base_url,
            },
        )
        hybrid_asr.update(
            mode=body.asr_hybrid_mode if body.asr_provider == "hybrid" else "off",
            provider=body.asr_hybrid_provider,
        )
        live.verifier = (
            AsrHybridVerifier(hybrid_asr, config["asr"]) if body.asr_provider == "hybrid" else None
        )
        save_user_env_value(
            "STREAM_FILTER_ONLINE_SERVICES",
            body.model_dump_json(exclude={"fun_asr_key", "groq_key", "jev_key"}),
        )
        pipeline.context_changed()
        return await online_services()

    @app.post("/api/online-services/test")
    async def test_online_service(body: ServiceTest):
        keys = {
            "fun-asr": "DASHSCOPE_ASR_API_KEY",
            "groq": "GROQ_ASR_API_KEY",
            "jev": "JEV_API_KEY",
        }
        credential = os.environ.get(keys[body.provider], "")
        if not credential:
            raise HTTPException(status_code=409, detail="请先填写并保存所选服务的独立密钥")
        started = time.monotonic()
        try:
            if body.provider == "fun-asr":
                speech = config["asr"].get("fun_asr", {})
                if not (speech.get("workspace_id") or speech.get("base_url")):
                    raise HTTPException(
                        status_code=422, detail="请先保存工作空间编号或自定义服务地址"
                    )
                settings = FunAsrSettings.model_validate(speech)
                async with connect(
                    settings.endpoint,
                    additional_headers={"Authorization": "Bearer " + credential},
                    open_timeout=settings.timeout_s,
                ):
                    pass
                note = "WSS握手通过；未发送声音，语音结果尚未验证。"
            elif body.provider == "groq":
                endpoint = audio_base_url(config["asr"].get("groq", {}).get("base_url", ""))
                from stream_filter.server.model_store import assert_public_http_url

                await asyncio.to_thread(
                    assert_public_http_url, endpoint + "/models", allow_loopback=True
                )
                async with httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
                    response = await client.get(
                        endpoint + "/models", headers={"Authorization": "Bearer " + credential}
                    )
                    response.raise_for_status()
                    available = {model["id"] for model in response.json()["data"]}
                    if (
                        config["asr"].get("groq", {}).get("model", "whisper-large-v3-turbo")
                        not in available
                    ):
                        raise HTTPException(status_code=409, detail="当前账户未提供所选音频模型")
                note = "凭据与模型列表通过；未发送声音，语音结果尚未验证。"
            else:
                client = JevEngine(**config.get("jev", {}))
                result = await asyncio.to_thread(
                    client.predict,
                    {"body": "服务连接检查"},
                    {
                        "connection": Question(
                            "connection",
                            "choice",
                            "这段文字用于什么？",
                            {"check": "服务连接检查", "meeting": "真实会议内容"},
                        )
                    },
                )
                note = (
                    "真实Jev请求返回有效结构；模型 "
                    + result.prompt_usage["model"]
                    + "。本次仅发送连接检查文字，分类质量尚未验证。"
                )
        except httpx.HTTPStatusError as error:
            raise HTTPException(
                status_code=502,
                detail=f"服务返回HTTP {error.response.status_code}，请检查凭据、模型与额度",
            ) from error
        except (httpx.RequestError, InvalidStatus, TimeoutError) as error:
            raise HTTPException(
                status_code=502, detail="服务连接失败：" + type(error).__name__
            ) from error
        return {
            "provider": body.provider,
            "elapsed_ms": round((time.monotonic() - started) * 1000, 1),
            "detail": note,
        }

    @app.post("/api/audio/response-policy")
    async def set_response_policy(body: ResponsePreference):
        if audio_lock.locked() or file_tasks:
            raise HTTPException(
                status_code=409, detail="请先暂停当前录制，再修改响应偏好；当前音频不会清空"
            )
        if body.preset == "custom" and body.max_wait_s is None:
            raise HTTPException(status_code=422, detail="请输入最长语段等待秒数")
        policy = response_policy(
            body.preset,
            body.max_wait_s,
            config["asr"].get("live_backend", "whisper"),
            body.rolling_summary_s,
        )
        apply_response_policy(policy, config, live, quality, pipeline)
        _mobile_changed()
        return policy

    @app.post("/api/audio/live", status_code=202)
    async def start_live(body: LiveStart):
        return await _start_live(body)

    async def _start_live(body: LiveStart, expected=None):
        nonlocal active_meeting
        if active_meeting is not None and active_meeting.get("kind") == "browser":
            raise HTTPException(409, "请先结束并保存浏览器麦克风会议")
        if (
            active_meeting is not None
            and active_meeting.get("kind") == "live"
            and live.status["state"] == "error"
        ):
            raise HTTPException(409, "上次录制尚未成功保存，请先检查错误并结束保存")
        validate_audio_source(body.source)
        if not models.installed("laya-" + config["decision"].get("variant", "fp16")):
            raise HTTPException(status_code=409, detail="请先在模型管理下载 Laya 决策模型")
        try:
            validate_online_context(
                asr.config.get("online_provider", "local"),
                effective_recognition_context(asr.config),
            )
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        await auto_rechecks.wait_current()
        if body.source == "application" and body.pid == 0:
            raise HTTPException(status_code=422, detail="请先选择具体软件或浏览器")
        if file_tasks or audio_lock.locked():
            raise HTTPException(status_code=409, detail="已有音频正在处理，请先停止")
        available = await audio_applications() if body.source == "application" else []
        await auto_rechecks.wait_current()
        name = "麦克风与外界声音" if body.source == "microphone" else "全部系统声音"
        if body.source == "application" and body.pid:
            selected = next((item for item in available if item["pid"] == body.pid), None)
            if selected is None:
                raise HTTPException(status_code=404, detail="所选软件已退出，请刷新软件列表")
            name = selected["name"]
        capture_options = {}
        if body.source == "system":
            try:
                output = await system_output(body.device_index)
            except ValueError as error:
                raise HTTPException(status_code=404, detail=str(error)) from error
            name = output["name"]
            capture_options = {"device_index": output["index"], "device_name": name}
        if file_tasks or audio_lock.locked():
            raise HTTPException(status_code=409, detail="已有音频正在处理，请先停止")
        if expected is not None:
            if live.selection and name != live.selection[1]:
                raise HTTPException(409, "原声音来源已变化，请在电脑核对")
            _mobile_target(expected)
            if not active_meeting.get("paused"):
                raise HTTPException(409, "会议已不处于暂停状态")
        resuming = (
            active_meeting is not None
            and active_meeting.get("kind") == "live"
            and active_meeting.get("paused")
        )
        if resuming and (live.status["state"] != "stopped" or not live.status.get("ready")):
            raise HTTPException(status_code=409, detail="本段尚未成功保存，请先检查错误并结束保存")
        if resuming:
            active_meeting["paused"] = False
            active_meeting["start_source_id"] = max(
                (s["source_id"] for s in pipeline.transcript()), default=0
            )
            active_meeting["start_partial_index"] = len(pipeline.partial_log)
        else:
            active_meeting = meetings.create_meeting(body.topic, body.name or f"{name} 实时录制")
            _begin_meeting_rules(active_meeting["id"])
            active_meeting.update(
                {
                    "kind": "live",
                    "pending_audio": [],
                    "start_source_id": max(
                        (s["source_id"] for s in pipeline.transcript()), default=0
                    ),
                    "start_partial_index": len(pipeline.partial_log),
                }
            )
        try:
            await live.start(
                body.pid,
                name,
                body.source,
                offset=active_meeting.get("recorded_seconds", 0),
                **capture_options,
            )
        except Exception:
            if not resuming:
                meetings.delete(active_meeting["id"], None)
                active_meeting = None
            else:
                active_meeting["paused"] = True
            raise
        _mobile_changed()
        return live.status

    @app.post("/api/audio/pause", status_code=202)
    async def pause_live():
        if live.status["state"] not in {"starting", "listening", "reconnecting", "switching"}:
            raise HTTPException(status_code=409, detail="当前没有正在进行的录制")
        if active_meeting is None or active_meeting.get("kind") != "live":
            raise HTTPException(status_code=409, detail="当前录制没有关联的会议记录")
        active_meeting["paused"] = True
        live.publish(pause_requested=True)
        await live.stop(wait=wait_for_pause)
        _mobile_changed()
        return {
            "paused": True,
            "meeting": active_meeting["id"],
            "sentences": len(pipeline.transcript()),
            "state": live.status["state"],
            "ready": live.status.get("ready", False),
            "processing_phase": live.status.get("processing_phase"),
        }

    @app.post("/api/audio/scope", status_code=202)
    async def switch_scope(body: LiveStart):
        validate_audio_source(body.source)
        if body.source == "application" and body.pid == 0:
            raise HTTPException(status_code=422, detail="请先选择具体软件或浏览器")
        if live.status["state"] not in {"starting", "listening", "reconnecting", "switching"}:
            raise HTTPException(status_code=409, detail="请先开始监听")
        name = "麦克风与外界声音" if body.source == "microphone" else "全部系统声音"
        if body.source == "application" and body.pid:
            listing = await audio_applications()
            selected = next((item for item in listing if item["pid"] == body.pid), None)
            if selected is None:
                raise HTTPException(status_code=404, detail="所选软件已退出，请刷新软件列表")
            name = selected["name"]
        capture_options = {}
        if body.source == "system":
            try:
                output = await system_output(body.device_index)
            except ValueError as error:
                raise HTTPException(status_code=404, detail=str(error)) from error
            name = output["name"]
            capture_options = {"device_index": output["index"], "device_name": name}
        live.switch(body.pid, name, body.source, **capture_options)
        return live.status

    def _focus_topics(focus: str, explicit: list[dict] | None = None) -> dict[str, str]:
        """场景话题表：优先用 DeepSeek 建议的语义话题，否则把场景描述拆成具体话题。

        话题名与描述进入 Laya 的候选标准，完整关注内容另作为场景正文传入。
        """
        if explicit:
            topics: dict[str, str] = {}
            for item in explicit[:4]:
                name = str(item.get("name", "")).strip()[:16]
                description = str(item.get("description", "")).strip() or name
                if name and name not in topics:
                    topics[name] = description
            if topics:
                return topics
        import re as _re

        parts = [p.strip() for p in _re.split(r"[；;。:\n]", focus) if p.strip()]
        topics = {}
        for part in parts:
            name = part[:16]
            if name in topics or len(topics) >= 4:
                continue
            topics[name] = f"{focus}（当前要点：{part}）"
        if not topics:
            topics["关注内容"] = focus
        return topics

    @app.post("/api/context")
    async def session_context(body: SessionContext):
        listening = bool(file_tasks or audio_lock.locked())
        try:
            speech_context = recognition_context(
                body.focus, body.terminology, pipeline.context_version + 1
            )
            effective = effective_recognition_context(
                {**config["asr"], "recognition_context": speech_context}
            )
            validate_online_context(config["asr"].get("online_provider", "local"), effective)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        if body.focus.strip():
            topic_descriptions = _focus_topics(body.focus.strip(), body.topics)
            if body.terminology.strip():
                topic_descriptions = {
                    name: description + "；相关术语：" + body.terminology.strip()
                    for name, description in topic_descriptions.items()
                }
        else:
            topic_descriptions = dict(config["session"]["topics"])
        candidate = {
            **pipeline.capture_context(),
            "focus": body.focus.strip(),
            "topics": topic_descriptions,
        }
        pipeline.router.validate_context(topic_descriptions, candidate)
        config["session"]["focus"] = body.focus.strip()
        config["asr"]["init_prompt"] = body.terminology.strip()
        config["asr"]["recognition_context"] = speech_context
        pipeline.tracker = TopicTracker(topic_descriptions)
        pipeline.bus.publish({"type": "topics", "topics": pipeline.tracker.topics})
        note = ""
        if listening:
            # 术语走 ASR 初始提示，进行中的识别会话已持有引擎状态；场景话题已即时生效
            note = (
                "本次背景与术语从下一次Qwen3-ASR解码立即使用，未确认音频按新场景识别；已确认原稿保留。"
                if asr.config.get("live_backend") == "qwen3"
                else "场景立即用于Laya判断，识别术语在下一次自然停顿后更新。"
                if asr.config.get("live_backend") == "zipformer"
                else "场景与术语已供Laya和在线校对使用。当前SenseVoice不支持识别提示，Whisper的提示在下次录制生效；可切换Qwen3-ASR用于识别阶段的引导。"
            )
        else:
            live.recognizer = None
        pipeline.context_changed()
        state = pipeline.state()
        state["note"] = note
        _mobile_changed()
        return state

    @app.post("/api/context/reanalyze")
    async def reanalyse_context(body: ReanalysisRequest):
        for source_id in body.source_ids:
            if source_id in source_meetings:
                meetings.get(source_meetings[source_id], None)
        try:
            result = await pipeline.reanalyse(list(body.source_ids), body.context_version)
        except KeyError as error:
            raise HTTPException(status_code=404, detail="原句不存在") from error
        except PromptBudgetError:
            raise
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        _save_changed_sources(list(body.source_ids))
        return result

    def _check_rule_version(version: int) -> None:
        if version != pipeline.context_version:
            raise HTTPException(
                status_code=409, detail="判断规则或关注内容已变化，请重新读取当前版本"
            )

    def _rules_changed() -> dict:
        nonlocal rules_meeting_id
        rules_meeting_id = active_meeting["id"] if active_meeting else None
        pipeline.context_changed()
        if active_meeting is not None:
            payload = _meeting_payload()
            payload["contexts"].append(pipeline.capture_context())
            _save_transcript_payload(active_meeting["id"], payload)
        return pipeline.state()

    @app.post("/api/context/rules", status_code=201)
    async def add_rule(body: JudgmentRule):
        _check_rule_version(body.context_version)
        if not body.text.strip():
            raise HTTPException(status_code=422, detail="判断规则不能为空")
        if len(pipeline.rules) >= 6:
            raise HTTPException(status_code=422, detail="每场会议最多6条规则，请编辑已有规则")
        rule = {"id": uuid.uuid4().hex[:12], "dimension": body.dimension, "text": body.text.strip()}
        pipeline.router.validate_context(
            pipeline.tracker.topics,
            {
                **pipeline.capture_context(),
                "rules": [*pipeline.rules, rule],
            },
        )
        pipeline.rules.append(rule)
        return _rules_changed()

    @app.put("/api/context/rules/{rule_id}")
    async def edit_rule(rule_id: str, body: JudgmentRule):
        _check_rule_version(body.context_version)
        if not body.text.strip():
            raise HTTPException(status_code=422, detail="判断规则不能为空")
        rule = next((item for item in pipeline.rules if item["id"] == rule_id), None)
        if rule is None:
            raise HTTPException(status_code=404, detail="判断规则不存在")
        candidate = {**rule, "dimension": body.dimension, "text": body.text.strip()}
        pipeline.router.validate_context(
            pipeline.tracker.topics,
            {
                **pipeline.capture_context(),
                "rules": [
                    candidate if item["id"] == rule_id else dict(item) for item in pipeline.rules
                ],
            },
        )
        rule.update(dimension=body.dimension, text=body.text.strip())
        return _rules_changed()

    @app.delete("/api/context/rules/{rule_id}")
    async def delete_rule(rule_id: str, context_version: PositiveInt):
        _check_rule_version(context_version)
        rule = next((item for item in pipeline.rules if item["id"] == rule_id), None)
        if rule is None:
            raise HTTPException(status_code=404, detail="判断规则不存在")
        pipeline.rules.remove(rule)
        return _rules_changed()

    async def contextual_ws(ws: WebSocket):
        nonlocal active_meeting, browser_capture
        directory = (
            Path(asr.config.get("recording_directory", data_root("Recordings"))) / uuid.uuid4().hex
        )
        journal = AudioJournal(directory)
        active_meeting = meetings.create_meeting(
            ws.query_params.get("topic"), ws.query_params.get("name") or "浏览器麦克风"
        )
        _begin_meeting_rules(active_meeting["id"])
        active_meeting.update(
            {
                "kind": "browser",
                "pending_audio": [str(journal.path)],
                "journal": journal,
                "start_source_id": max(
                    (row["source_id"] for row in pipeline.transcript()), default=0
                ),
                "start_partial_index": len(pipeline.partial_log),
            }
        )
        capture = BrowserCapture(active_meeting["id"], pipeline.bus.publish)
        browser_capture = capture
        contextual = asr.config.get("online_provider", "local") != "local" or asr.config.get(
            "live_backend"
        ) in {"qwen3", "zipformer"}

        async def consume():
            if not contextual:
                processor = asr.new_processor()
                pump = None
                try:
                    results = await processor.create_tasks()
                    pump = asyncio.create_task(forward_results(results))
                    async for chunk in journal.chunks(8192):
                        await processor.process_audio(chunk)
                    await processor.process_audio(None)
                    await pump
                    await pipeline.finish_input()
                finally:
                    if pump is not None and not pump.done():
                        pump.cancel()
                        await asyncio.gather(pump, return_exceptions=True)
                    await processor.cleanup()
                return
            live.journal = journal
            live.processed_seconds = 0
            live.stop_requested = False
            live.status_sink = capture.update
            live.reset_verification()
            await live._consume(journal, 0)

        consumer = asyncio.create_task(consume())
        stopper = asyncio.create_task(capture.stop_requested.wait())
        receiving = None
        failure = None
        try:
            capture.update(state="listening")
            await ws.send_json({"type": "input_status", **capture.snapshot()})
            while True:
                receiving = asyncio.create_task(ws.receive())
                done, _ = await asyncio.wait(
                    {receiving, consumer, stopper}, return_when=asyncio.FIRST_COMPLETED
                )
                if stopper in done:
                    break
                if consumer in done:
                    await consumer
                    raise RuntimeError("识别任务提前结束，已接收的录音保留")
                message = receiving.result()
                if message["type"] == "websocket.disconnect" or message.get("text") == "finish":
                    break
                if not connection_authorized(ws, pairing):
                    await ws.close(code=1008, reason="设备配对已失效")
                    break
                pcm = message.get("bytes")
                if pcm:
                    journal.append(pcm)
                    capture.progress(journal.written)
        except Exception as error:
            failure = str(error) or type(error).__name__
        finally:
            capture.stop()
            if receiving is not None and not receiving.done():
                receiving.cancel()
                await asyncio.gather(receiving, return_exceptions=True)
            stopper.cancel()
            await asyncio.gather(stopper, return_exceptions=True)
            journal.finish()
            capture.update(state="processing", seconds=round(journal.written / 32000, 1))
            try:
                await consumer
            except Exception as error:
                failure = str(error) or type(error).__name__
            finally:
                live.status_sink = None
                journal.close()
                capture.update(state="saving")
                await asyncio.to_thread(
                    _save_active_meeting, journal.written / 32000, asyncio.get_running_loop()
                )
            capture.status.update(error=failure, saved=True)

    @app.websocket("/ws/audio")
    async def ws_audio(ws: WebSocket):
        nonlocal browser_capture
        await ws.accept()
        if not models.installed("laya-" + config["decision"].get("variant", "fp16")):
            await ws.close(code=1008, reason="请先下载 Laya 决策模型")
            return
        await auto_rechecks.wait_current()
        if audio_lock.locked() or file_tasks or active_meeting is not None:
            await ws.close(code=1008, reason="已有音频正在转写")
            return
        await audio_lock.acquire()
        browser_capture = None
        try:
            await contextual_ws(ws)
        except Exception as error:
            if browser_capture is not None:
                browser_capture.status.update(error=str(error) or type(error).__name__)
            else:
                await ws.close(code=1011, reason="无法创建麦克风录音，请检查保存目录和服务日志")
        finally:
            live.status_sink = None
            audio_lock.release()
            if browser_capture is not None:
                capture = browser_capture
                capture.update(
                    state="error" if capture.status["error"] else "completed",
                    can_stop=active_meeting is not None,
                )
                capture.finished.set()
            try:
                await ws.close()
            except (RuntimeError, WebSocketDisconnect):
                pass

    @app.websocket("/ws/events")
    async def ws_events(ws: WebSocket):
        await ws.accept()
        queue = pipeline.bus.subscribe(ws.query_params.get("last_event_id"))

        async def send_events():
            while True:
                event = await queue.get()
                if not connection_authorized(ws, pairing):
                    await ws.close(code=1008, reason="设备配对已失效")
                    return
                await ws.send_text(json.dumps(event, ensure_ascii=False))

        async def wait_disconnect():
            while True:
                if (await ws.receive())["type"] == "websocket.disconnect":
                    return

        sender = asyncio.create_task(send_events())
        receiver = asyncio.create_task(wait_disconnect())
        try:
            done, _ = await asyncio.wait({sender, receiver}, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                await task
        except WebSocketDisconnect:
            pass
        finally:
            sender.cancel()
            receiver.cancel()
            await asyncio.gather(sender, receiver, return_exceptions=True)
            pipeline.bus.unsubscribe(queue)

    @app.post("/api/subtitle/import", status_code=202)
    async def subtitle_import(body: SubtitleImport):
        nonlocal active_meeting
        if active_meeting is not None and active_meeting.get("kind") == "browser":
            raise HTTPException(409, "请先结束并保存浏览器麦克风会议")
        if not models.installed("laya-" + config["decision"].get("variant", "fp16")):
            raise HTTPException(status_code=409, detail="请先在模型管理下载 Laya 决策模型")
        if file_tasks or audio_lock.locked():
            raise HTTPException(status_code=409, detail="正在处理音频，请等待完成或停止当前转写")
        settings = config.get("subtitle", {})
        workdir = Path(config.get("subtitle_workdir", data_root("Subtitles")))
        try:
            data = await asyncio.to_thread(import_subtitles, body.url, workdir, settings)
        except SubtitleError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        if not data["sentences"]:
            raise HTTPException(status_code=422, detail="该视频没有可用字幕")

        async def run():
            nonlocal active_meeting
            active_meeting = meetings.create_meeting(
                body.topic or None, body.name or "视频字幕导入"
            )
            _begin_meeting_rules(active_meeting["id"])
            active_meeting.update(
                {
                    "kind": "subtitle",
                    "pending_audio": [],
                    "start_source_id": max(
                        (s["source_id"] for s in pipeline.transcript()), default=0
                    ),
                    "start_partial_index": 0,
                    "subtitle_raw": data["raw_lines"],
                }
            )
            pipeline.bus.publish(
                {"type": "file_started", "name": body.name or "视频字幕导入", "media_id": None}
            )
            for sentence in data["sentences"]:
                await pipeline.push_asr_event(
                    AsrEvent(
                        kind="line",
                        text=sentence["text"],
                        start=sentence["start"],
                        end=sentence["end"],
                        final_sentence=True,
                        media_id=None,
                    )
                )
            await pipeline.finish_input()
            await asyncio.to_thread(_save_active_meeting, None, asyncio.get_running_loop())
            pipeline.bus.publish(
                {
                    "type": "file_done",
                    "name": body.name or "视频字幕导入",
                    "stats": pipeline.session.stats(),
                }
            )

        task = asyncio.create_task(run())
        file_tasks.add(task)

        def completed(task):
            file_tasks.discard(task)
            if task.cancelled():
                pipeline.bus.publish({"type": "audio_stopped"})
            elif task.exception() is not None:
                pipeline.bus.publish({"type": "audio_error", "error": str(task.exception())})
                task.result()

        task.add_done_callback(completed)
        return {"started": True, "lines": len(data["raw_lines"])}

    @app.post("/api/file")
    async def play_file(body: dict):
        nonlocal media_path, current_media_id, active_meeting
        if active_meeting is not None and active_meeting.get("kind") == "browser":
            raise HTTPException(409, "请先结束并保存浏览器麦克风会议")
        if not models.installed("laya-" + config["decision"].get("variant", "fp16")):
            raise HTTPException(status_code=409, detail="请先在模型管理下载 Laya 决策模型")
        await auto_rechecks.wait_current()
        if file_tasks or audio_lock.locked():
            raise HTTPException(status_code=409, detail="正在处理音频，请等待完成或停止当前转写")
        path = Path(body["path"])
        if not path.is_absolute():
            path = REPO_ROOT / path
        if not path.exists():
            raise HTTPException(status_code=404, detail="音频文件不存在")
        media_path = path
        current_media_id = uuid.uuid4().hex
        media_id = current_media_id
        media_files[media_id] = path
        active_meeting = meetings.create_meeting(body.get("topic"), body.get("name") or path.stem)
        _begin_meeting_rules(active_meeting["id"])
        active_meeting.update(
            {
                "kind": "file",
                "pending_audio": [str(path)],
                "start_source_id": max((s["source_id"] for s in pipeline.transcript()), default=0),
                "start_partial_index": len(pipeline.partial_log),
            }
        )

        async def run():
            pipeline.bus.publish({"type": "file_started", "name": path.name, "media_id": media_id})
            async for segments, offset, processed, duration in file_asr.chunks(str(path)):
                for segment in segments:
                    await pipeline.push_asr_event(
                        AsrEvent(
                            kind=segment.get("kind", "line"),
                            text=segment["text"],
                            start=offset + segment["start"],
                            end=offset + segment["end"],
                            final_sentence=True,
                            media_id=media_id,
                            asr_batch_ms=segment.get("asr_batch_ms"),
                            recognition=segment.get("recognition"),
                            audio_ref={"id": media_id, "offset": 0, "kind": "file"},
                        )
                    )
                await pipeline.finish_input()
                pipeline.bus.publish(
                    {
                        "type": "file_progress",
                        "name": path.name,
                        "processed": processed,
                        "duration": duration,
                        "stats": pipeline.session.stats(),
                    }
                )
            # 转写批次结束后在途/重排的决策可能尚未挂到句子；归档前等待追平，
            # 避免最终快照带着空 decisions 落盘（autosave 已停，没有后续补存）
            for _ in range(100):
                await pipeline.drain()
                if all(row["decisions"] for row in pipeline.transcript()):
                    break
                await asyncio.sleep(0.2)
            await asyncio.to_thread(_save_active_meeting, duration, asyncio.get_running_loop())
            pipeline.bus.publish(
                {"type": "file_done", "name": path.name, "stats": pipeline.session.stats()}
            )

        task = asyncio.create_task(run())
        file_tasks.add(task)

        def completed(task):
            file_tasks.discard(task)
            if task.cancelled():
                pipeline.bus.publish({"type": "audio_stopped"})
            elif task.exception() is not None:
                pipeline.bus.publish({"type": "audio_error", "error": str(task.exception())})
                task.result()
            else:
                return
            if active_meeting is not None:
                asyncio.create_task(
                    asyncio.to_thread(_save_active_meeting, None, asyncio.get_running_loop())
                )

        task.add_done_callback(completed)
        return {"started": True, "path": str(path)}

    @app.post("/api/audio/stop")
    async def stop_audio(body: AudioStop | None = None):
        current = _input_status()
        if body is not None and (
            (body.meeting_id is not None and body.meeting_id != (current or {}).get("meeting_id"))
            or (
                body.capture_id is not None and body.capture_id != (current or {}).get("capture_id")
            )
        ):
            raise HTTPException(409, "当前会议或采集已变化，请刷新状态后操作")
        if current and current["kind"] == "browser_microphone":
            capture = browser_capture
            if capture.finished.is_set():
                # A previous save failed. Retain the meeting and PCM until retry succeeds.
                capture.finished.clear()
                capture.update(state="saving", can_stop=False, error=None)
                try:
                    await asyncio.to_thread(
                        _save_active_meeting, capture.status["seconds"], asyncio.get_running_loop()
                    )
                except Exception as error:
                    capture.update(state="error", can_stop=True, error=str(error))
                    raise HTTPException(500, "保存失败：" + str(error)) from error
                else:
                    capture.update(state="completed", can_stop=False, saved=True, error=None)
                finally:
                    capture.finished.set()
                return {"stopped": True, "state": "stopped", "input": capture.snapshot()}
            capture.stop()
            return {"stopped": False, "state": "stopping", "input": capture.snapshot()}
        if active_meeting is not None and (
            active_meeting.get("paused")
            or (active_meeting.get("kind") == "live" and live.status["state"] == "error")
        ):
            if audio_lock.locked() or (live.task is not None and not live.task.done()):
                raise HTTPException(409, "本段仍在识别或保存，请等待处理完成后结束会议")
            duration = (
                live.journal.written / 32000
                if live.status["state"] == "error"
                and live.journal is not None
                and active_meeting.get("checkpointed_run_id") != live.status.get("run_id")
                else 0
            )
            await asyncio.to_thread(_save_active_meeting, duration, asyncio.get_running_loop())
        await live.stop(wait=False)
        tasks = list(file_tasks)
        for task in tasks:
            task.cancel()
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for result in results:
            if isinstance(result, BaseException) and not isinstance(result, asyncio.CancelledError):
                raise result
        return {
            "stopped": live.status["state"] not in {"starting", "listening", "reconnecting"},
            "state": live.status["state"],
        }

    @app.get("/api/state")
    async def state():
        return pipeline.state()

    @app.get("/api/transcript")
    async def transcript():
        return {
            "session_id": pipeline.session.session_id,
            "sentences": pipeline.transcript(),
            "context_version": pipeline.context_version,
            "raw_stream": pipeline.partial_log,
            "current_preview": pipeline.current_preview,
            "media_id": current_media_id,
            "name": media_path.name if media_path else None,
            "meeting_id": pipeline.current_meeting_id,
        }

    @app.get("/api/meeting-content")
    async def current_meeting_content():
        meeting_id = pipeline.current_meeting_id
        if not meeting_id:
            return {"meeting": None}
        if active_meeting and active_meeting["id"] == meeting_id:
            payload = _meeting_payload()
            payload["raw_stream"] = []
            await asyncio.to_thread(_save_transcript_payload, meeting_id, payload)
        return {"meeting": await asyncio.to_thread(meetings.get, meeting_id, None)}

    @app.put("/api/meetings/{meeting_id}/translations")
    async def translations_update(meeting_id: str, body: TranslationsUpdate):
        entries = await asyncio.to_thread(
            meetings.update_translations,
            meeting_id,
            [entry.model_dump() for entry in body.translations],
            body.password or None,
        )
        pipeline.bus.publish({"type": "meeting_content", "id": meeting_id, "field": "translations"})
        return {"translations": entries}

    @app.post("/api/meetings/{meeting_id}/translate")
    async def translations_generate(meeting_id: str, body: TranslationRequest):
        if not quality.available():
            raise HTTPException(status_code=409, detail="在线翻译尚未开启；可以直接填写和保存译文")
        detail = await asyncio.to_thread(meetings.get, meeting_id, body.password or None)
        sources = {row["source_id"]: row for row in detail["sentences"]}
        previous = {(row["source_id"], row["language"]): row for row in detail["translations"]}
        try:
            results = await asyncio.to_thread(translate_sentences, config, detail, body)
        except (RuntimeError, ValueError, httpx.HTTPError) as error:
            raise HTTPException(status_code=502, detail=str(error)) from error
        updates = [
            {
                **row,
                "language": body.language,
                "source_revision": sources[row["source_id"]].get("revision", 0),
                "expected_revision": previous.get((row["source_id"], body.language), {}).get(
                    "revision", 0
                ),
            }
            for row in results
        ]
        entries = await asyncio.to_thread(
            meetings.update_translations,
            meeting_id,
            updates,
            body.password or None,
            origin="model",
            model=config["llm"]["api"]["model"],
        )
        pipeline.bus.publish({"type": "meeting_content", "id": meeting_id, "field": "translations"})
        return {"translations": entries}

    @app.put("/api/meetings/{meeting_id}/structure")
    async def structure_edit(meeting_id: str, body: StructureEdit):
        structure = await asyncio.to_thread(meetings.edit_structure, meeting_id, body)
        structure["meeting_id"] = meeting_id
        pipeline.bus.publish(
            {"type": "meeting_structure", "id": meeting_id, "structure": structure}
        )
        return structure

    @app.put("/api/transcript/{source_id}")
    async def revise_live_transcript(source_id: int, body: LiveRevision):
        if body.session_id != pipeline.session.session_id:
            raise HTTPException(status_code=409, detail="会议已切换，请重新读取原稿")
        if source_id in source_meetings:
            meetings.get(source_meetings[source_id], None)
        sentence = next(
            (row for row in pipeline.transcript() if row["source_id"] == source_id), None
        )
        if body.audio_recheck_id:
            report = live_rechecks.get(body.audio_recheck_id)
            if (
                report is None
                or report["session_id"] != body.session_id
                or report["source_id"] != source_id
                or report["source_revision"] != body.expected_revision
            ):
                raise HTTPException(
                    status_code=409, detail="复识别候选已经过期，请重新核对当前原句"
                )
            if not candidate_context_valid(report, pipeline.transcript()):
                raise HTTPException(
                    status_code=409, detail="候选依据的前后文已经修改，请重新核对后采纳"
                )
            if body.text not in [
                text
                for candidate in report["candidates"]
                if not candidate["recognition"]["needs_review"]
                for text in candidate["sentences"]
            ]:
                raise HTTPException(status_code=422, detail="采纳内容不在这次实际复识别候选中")
        speech_context = None
        if body.term_original or body.term_canonical:
            if (
                sentence is None
                or len(body.term_original) < 2
                or len(body.term_canonical) < 2
                or body.term_original not in sentence["text"]
                or body.term_canonical not in body.text
            ):
                raise HTTPException(status_code=422, detail="本场术语必须对应ASR原词和已采纳的纠正")
            current = effective_recognition_context(config["asr"])
            for term in confirmed_terms(
                [
                    row
                    for row in pipeline.transcript()
                    if row.get("meeting_id") == sentence.get("meeting_id")
                ]
            ):
                if (
                    term["original"] == body.term_original
                    and term["canonical"] != body.term_canonical
                ):
                    raise HTTPException(
                        status_code=409, detail="本场已确认同一原词的不同写法，请先核实术语"
                    )
            vocabulary = list(dict.fromkeys([*current["terms"], body.term_canonical]))
            if len(current["focus"]) + len(",".join(vocabulary)) > 600:
                raise HTTPException(status_code=422, detail="本场术语预算已满，请先精简背景或术语")
            speech_context = recognition_context(
                current["focus"], ",".join(vocabulary), pipeline.context_version + 1
            )
        try:
            result = await pipeline.revise(source_id, body.text, body.expected_revision)
        except KeyError as error:
            raise HTTPException(status_code=404, detail="原句不存在") from error
        except PromptBudgetError:
            raise
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        if speech_context:
            notes = sentence.setdefault("annotations", [])
            notes[:] = [
                note
                for note in notes
                if not (
                    note.get("status") == "confirmed" and note["original"] == body.term_original
                )
            ]
            notes.append(
                {
                    "source_id": source_id,
                    "original": body.term_original,
                    "canonical": body.term_canonical,
                    "candidates": [body.term_canonical],
                    "reason": "用户在实时校对中采纳并记住本场术语",
                    "status": "confirmed",
                    "confirmed_at": datetime.now().isoformat(),
                }
            )
            config["asr"]["learned_terms"] = list(
                dict.fromkeys([*config["asr"].get("learned_terms", []), body.term_canonical])
            )
            config["asr"].setdefault("recognition_context", recognition_context("", ""))[
                "version"
            ] = pipeline.context_version + 1
            pipeline.context_changed()
        if body.audio_recheck_id:
            sentence.setdefault("audio_recheck_adoptions", []).append(
                {
                    "id": body.audio_recheck_id,
                    "text": body.text,
                    "revision": result["revision"],
                    "adopted_at": datetime.now().isoformat(),
                }
            )
        _save_changed_sources([source_id])
        return result

    async def _compare_live_sources(source_ids: list[int], *, expected=None):
        if recheck_lock.locked():
            raise HTTPException(status_code=409, detail="已有语段正在复识别，请等待完成")
        snapshots = copy.deepcopy(
            [row for row in pipeline.transcript() if row["source_id"] in source_ids]
        )
        context_rows = copy.deepcopy(
            [
                row
                for row in pipeline.transcript()
                if row.get("meeting_id") == pipeline.current_meeting_id
            ]
        )
        if len(snapshots) != len(source_ids) or any(
            row.get("deleted") or row.get("start") is None or row.get("end") is None
            for row in snapshots
        ):
            raise HTTPException(status_code=409, detail="原句没有有效的录音时间范围")
        snapshot = snapshots[0]
        ref = snapshot.get("audio_ref")
        if not ref:
            raise HTTPException(
                status_code=409, detail="此原句没有保存对应录音来源，请在会议归档后核对"
            )
        if any(
            row.get("audio_ref") != ref
            or row["start"] != snapshot["start"]
            or row["end"] != snapshot["end"]
            for row in snapshots
        ):
            raise HTTPException(status_code=409, detail="合并复识别的原句必须对应同一录音范围")
        context_version = pipeline.context_version
        session_id = pipeline.session.session_id
        if expected is not None and not auto_rechecks._valid(expected):
            raise HTTPException(status_code=409, detail="原句或场景已修改，停止旧版本复识别")
        if ref["kind"] == "file":
            path = media_files[ref["id"]]
        else:
            root = Path(asr.config.get("recording_directory", data_root("Recordings")))
            path = root / ref["id"] / "audio.pcm"
        scene = effective_recognition_context(config["asr"])
        if recheck_lock.locked():
            raise HTTPException(status_code=409, detail="已有语段正在复识别，请等待完成")
        async with recheck_lock:
            work = asyncio.create_task(
                asyncio.to_thread(
                    rechecker.compare,
                    path,
                    snapshot["start"] - ref["offset"],
                    snapshot["end"] - ref["offset"],
                    scene,
                    raw_pcm=ref["kind"] == "pcm",
                )
            )
            try:
                comparison = await asyncio.shield(work)
            finally:
                await work
        current = {row["source_id"]: row for row in pipeline.transcript()}
        if (
            session_id != pipeline.session.session_id
            or context_version != pipeline.context_version
            or any(
                row["source_id"] not in current
                or current[row["source_id"]]["revision"] != row["revision"]
                or current[row["source_id"]].get("deleted")
                for row in snapshots
            )
        ):
            raise HTTPException(status_code=409, detail="复识别期间原句或场景已修改，结果未保存")
        results = []
        for row in snapshots:
            result = copy.deepcopy(comparison)
            result.update(
                id=uuid.uuid4().hex[:12],
                comparison_id=comparison["id"],
                source_id=row["source_id"],
                source_revision=row["revision"],
                original=row["text"],
                current=pipeline.display_text(row),
                audio_ref=ref,
                context=scene,
                context_version=context_version,
                session_id=session_id,
                automatic=expected is not None,
                queue_job_id=expected["id"] if expected else None,
                archive_fingerprint=expected["archive_fingerprint"] if expected else None,
                group_source_ids=source_ids,
            )
            result["candidate_review_state"] = "pending"
            result["context_sources"] = candidate_context_sources(snapshots, context_rows)
            meeting_id = source_meetings.get(row["source_id"]) or row.get("meeting_id")
            if meeting_id:
                _save_changed_sources([row["source_id"]])
                await asyncio.to_thread(meetings.save_audio_recheck, meeting_id, result, None)
            live_rechecks[result["id"]] = result
            pipeline.bus.publish({"type": "audio_recheck", "result": result})
            results.append(result)
        try:
            recommendations = await quality.review_audio_candidates(
                comparison, snapshots, context_rows, scene
            )
        except CandidateReviewError as error:
            for result in results:
                result.update(candidate_review_state="error", candidate_review_error=str(error))
                meeting_id = source_meetings.get(result["source_id"]) or current[
                    result["source_id"]
                ].get("meeting_id")
                if meeting_id:
                    await asyncio.to_thread(meetings.save_audio_recheck, meeting_id, result, None)
                pipeline.bus.publish({"type": "audio_recheck", "result": result})
            raise CandidateReviewError(str(error), results) from error
        if (
            session_id != pipeline.session.session_id
            or context_version != pipeline.context_version
            or any(
                current[row["source_id"]]["revision"] != row["revision"]
                or current[row["source_id"]].get("deleted")
                for row in snapshots
            )
        ):
            raise HTTPException(
                status_code=409, detail="在线核对期间原句或场景已修改，本地候选已保留，请重新核对"
            )
        if not candidate_context_valid(results[0], pipeline.transcript()):
            raise HTTPException(
                status_code=409, detail="在线核对期间前后文已经修改，本地候选已保留，请重新核对"
            )
        for result in results:
            result["candidate_review_state"] = "completed" if recommendations else "disabled"
            if result["source_id"] in recommendations:
                result["candidate_review"] = recommendations[result["source_id"]]
            meeting_id = source_meetings.get(result["source_id"]) or current[
                result["source_id"]
            ].get("meeting_id")
            if meeting_id:
                await asyncio.to_thread(meetings.save_audio_recheck, meeting_id, result, None)
            pipeline.bus.publish({"type": "audio_recheck", "result": result})
        return results

    @app.post("/api/transcript/{source_id}/audio-recheck")
    async def recheck_live_audio(source_id: int):
        return (await _compare_live_sources([source_id]))[0]

    @app.get("/api/audio/media")
    async def media(media_id: str | None = None):
        path = media_files.get(media_id or current_media_id)
        if path is None:
            raise HTTPException(status_code=404, detail="尚未导入录音")
        return FileResponse(path)

    @app.get("/api/export")
    async def export():
        if pipeline.current_meeting_id:
            content = await current_meeting_content()
            return Response(
                render_meeting_export(content["meeting"]),
                media_type="text/markdown",
                headers={"Content-Disposition": 'attachment; filename="meeting.md"'},
            )
        lines = ["# 转写与过滤记录", "", "## 保留原文", ""]
        for record in pipeline.session.segments:
            if record.decision.label != "filtered":
                action = " · 任务" if record.decision.action_item else ""
                lines.append(f"- [{record.seq}{action}] {record.text}")
        lines.extend(["", "## 完整转写", ""])
        for sentence in pipeline.transcript():
            start = sentence["start"]
            timestamp = f"{int(start // 60):02}:{start % 60:05.2f}" if start is not None else "直播"
            lines.append(f"- [{sentence['source_id']} · {timestamp}] {sentence['text']}")
        return Response(
            "\n".join(lines),
            media_type="text/markdown",
            headers={"Content-Disposition": 'attachment; filename="stream-filter.md"'},
        )

    @app.post("/api/meetings/{meeting_id}/export")
    async def export_meeting(meeting_id: str, body: MeetingDelete):
        detail = await asyncio.to_thread(meetings.get, meeting_id, body.password or None)
        return Response(
            render_meeting_export(detail),
            media_type="text/markdown",
            headers={"Content-Disposition": 'attachment; filename="meeting.md"'},
        )

    @app.get("/api/scenes")
    async def scenes_list():
        return {"scenes": scenes.all()}

    @app.post("/api/scenes")
    async def scenes_create(body: SceneCreate):
        return scenes.save(body)

    @app.patch("/api/scenes/{scene_id}")
    async def scenes_update(scene_id: str, body: ScenePatch):
        return scenes.save(body, scene_id)

    @app.delete("/api/scenes/{scene_id}")
    async def scenes_delete(scene_id: str):
        scenes.delete(scene_id)
        return {"deleted": scene_id}

    @app.post("/api/profile")
    async def profile(body: dict):
        if file_tasks or audio_lock.locked():
            raise HTTPException(status_code=409, detail="请先停止音频，再修改阅读场景")
        if body.get("profile") not in {"learning", "meeting", "custom"}:
            raise HTTPException(status_code=422, detail="阅读场景无效")
        scene = scenes.get(body.get("scene_id")) if body["profile"] == "custom" else None
        selected_topics, selected_mode = profile_spec(body["profile"], scene)
        instruction = (
            LEARNING_ACTION_INSTRUCTIONS if selected_mode == "learning" else ACTION_INSTRUCTIONS
        )
        pipeline.router.validate_context(
            selected_topics,
            {
                **pipeline.capture_context(),
                "profile": body["profile"],
                "action_instructions": instruction,
            },
        )
        scenes.select(body["profile"], scene)
        config["session"]["profile"] = body["profile"]
        config["session"]["topics"] = dict(selected_topics)
        config["session"]["scene_snapshot"] = copy.deepcopy(scene)
        config["session"]["custom_scene_id"] = (
            body.get("scene_id") if body["profile"] == "custom" else None
        )
        pipeline.tracker = TopicTracker(selected_topics)
        pipeline.router.action_instructions = instruction
        pipeline.context_changed()
        pipeline.bus.publish({"type": "topics", "topics": pipeline.tracker.topics})
        pipeline.bus.publish({"type": "topic_switch", "to": pipeline.tracker.current})
        _mobile_changed()
        return pipeline.state()

    @app.get("/api/sessions/{session_id}/segments")
    async def sources(
        session_id: str,
        seq: Annotated[list[PositiveInt], Query(min_length=1, max_length=100)],
    ):
        records = pipeline.sources(session_id, seq)
        if records is None:
            raise HTTPException(status_code=404, detail="会话或来源编号不存在")
        return {"session_id": session_id, "segments": records}

    @app.post("/api/strength")
    async def set_strength(body: dict):
        event = pipeline.set_strength(int(body["strength"]))
        pipeline.bus.publish(event)
        _mobile_changed()
        return {"strength": event["strength"]}

    @app.post("/api/topics")
    async def add_topic(body: dict):
        event = pipeline.add_topic(body["name"], body.get("description", ""))
        pipeline.bus.publish(event)
        return {"topics": event["topics"]}

    mobile_operation_lock = asyncio.Lock()

    def _mobile_changed():
        pipeline.bus.publish({"type": "mobile_settings_changed"})

    def _mobile_target(body):
        if (
            body.session_id != pipeline.session.session_id
            or active_meeting is None
            or active_meeting.get("kind") != "live"
            or active_meeting["id"] != body.meeting_id
        ):
            raise HTTPException(409, "当前会议已变化，请重新读取")
        meetings.check_access(body.meeting_id)
        if file_tasks:
            raise HTTPException(409, "电脑正在处理其他音频任务")

    def _mobile_capabilities():
        active = active_meeting is not None and active_meeting.get("kind") == "live"
        busy = bool(
            audio_lock.locked()
            or file_tasks
            or (live.task is not None and not live.task.done())
            or pipeline.backlog_state().get("pending")
            or pipeline.backlog_state().get("processing")
            or mobile_operation_lock.locked()
        )
        paused = bool(active and active_meeting.get("paused"))
        readable = active
        if active:
            try:
                meetings.check_access(active_meeting["id"])
            except MeetingError:
                readable = False
        ready = bool(
            readable
            and paused
            and not busy
            and live.status["state"] == "stopped"
            and live.status.get("ready")
        )
        listening = live.status["state"] == "listening"
        return {
            "read": True,
            "local_reading_preferences": True,
            "control": bool(readable),
            "pause": bool(readable and listening and not paused),
            "resume": bool(ready and live.selection),
            "stop": bool(readable and (ready or (listening and not paused))),
            "settings": bool(readable and (ready or (listening and not paused))),
            "restricted_settings": ready,
            "revise": bool(readable),
            "reason": ""
            if ready or (readable and listening and not paused)
            else "正在处理，请等待"
            if active and busy
            else "请先在电脑开始会议"
            if not active
            else "请在电脑检查会议状态或访问限制",
        }

    def _mobile_settings():
        context = effective_recognition_context(config["asr"])
        return {
            "session_id": pipeline.session.session_id,
            "meeting_id": active_meeting["id"] if active_meeting else None,
            "run_id": live.status.get("run_id"),
            "strength": pipeline.state()["strength"],
            "profile": pipeline.state()["profile"],
            "custom_scene_id": pipeline.state()["custom_scene_id"],
            "scene_snapshot": pipeline.state()["scene_snapshot"],
            "focus": context["focus"],
            "terminology": config["asr"].get("init_prompt", ""),
            "response": config.get("response_policy")
            or response_policy(
                "custom",
                config["asr"].get("live_max_utterance_s", 30),
                config["asr"].get("live_backend", "whisper"),
                config.get("rolling_summary_s"),
            ),
            "capabilities": _mobile_capabilities(),
        }

    async def _mobile_operations(action, body, source_id):
        if action == "read":
            result = _mobile_settings()
            if active_meeting and not result["capabilities"]["control"]:
                result["focus"] = ""
                result["terminology"] = ""
            return result
        if mobile_operation_lock.locked():
            raise HTTPException(409, "正在处理上一项操作，请重新读取状态")
        async with mobile_operation_lock:
            _mobile_target(body)
            # The lock protects duplicate phone commands; compute state without counting ourselves.
            paused_ready = bool(
                active_meeting.get("paused")
                and live.status["state"] == "stopped"
                and live.status.get("ready")
                and not audio_lock.locked()
                and not file_tasks
                and (live.task is None or live.task.done())
                and not pipeline.backlog_state().get("pending")
                and not pipeline.backlog_state().get("processing")
            )
            listening = live.status["state"] == "listening" and not active_meeting.get("paused")
            if action == "control":
                if body.run_id != live.status.get("run_id"):
                    raise HTTPException(409, "采集段已变化，请重新读取状态")
                if body.action == "pause" and listening:
                    await pause_live()
                elif body.action == "resume" and paused_ready and live.selection:
                    pid, _, source = live.selection
                    request = LiveStart(
                        pid=pid,
                        source=source,
                        device_index=live.capture_options.get("device_index")
                        if source == "system"
                        else None,
                    )
                    await _start_live(request, expected=body)
                elif body.action == "stop" and (paused_ready or listening):
                    await stop_audio()
                else:
                    raise HTTPException(409, "当前状态不允许此操作，请重新读取")
            elif action == "settings":
                if not (listening or paused_ready):
                    raise HTTPException(409, "请等待当前音频处理完成")
                if body.group in {"profile", "response"} and not paused_ready:
                    raise HTTPException(409, "请先暂停并等待尾句处理完成")
                value = body.value
                try:
                    if body.group == "strength":
                        if (
                            set(value) != {"strength"}
                            or type(value["strength"]) is not int
                            or not 0 <= value["strength"] <= 100
                        ):
                            raise ValueError("过滤强度须为0至100整数")
                        await set_strength(value)
                    elif body.group == "context":
                        if set(value) - {"focus", "terminology"}:
                            raise ValueError("只接受背景与术语")
                        await session_context(SessionContext(**value))
                    elif body.group == "profile":
                        if set(value) != {"profile"}:
                            raise ValueError("只接受阅读场景")
                        await profile(value)
                    else:
                        if set(value) - {"preset", "max_wait_s", "rolling_summary_s"}:
                            raise ValueError("响应参数无效")
                        await set_response_policy(ResponsePreference(**value))
                except ValueError as error:
                    raise HTTPException(422, str(error)) from error
            else:
                row = next(
                    (
                        r
                        for r in pipeline.transcript()
                        if r["source_id"] == source_id and r.get("meeting_id") == body.meeting_id
                    ),
                    None,
                )
                if row is None:
                    raise HTTPException(409, "原句不属于当前会议，请重新选择")
                return await revise_live_transcript(
                    source_id,
                    LiveRevision(
                        session_id=body.session_id,
                        text=body.text,
                        expected_revision=body.expected_revision,
                    ),
                )
        _mobile_changed()
        return _mobile_settings()

    app.include_router(
        create_mobile_router(
            pipeline,
            live,
            meetings,
            lambda: active_meeting,
            STATIC_DIR,
            _mobile_operations,
            get_input=_input_status,
        )
    )

    async def _mobile_history_edit(meeting_id, source_id, text, expected_revision, password):
        result = await meeting_transcript_update(
            meeting_id,
            TranscriptUpdate(
                password=password,
                sentences=[
                    TranscriptRevision(
                        source_id=source_id, text=text, expected_revision=expected_revision
                    )
                ],
            ),
        )
        # The last archived meeting can still use the live revision queue. Persist
        # its completed decisions before the phone reads or exports saved data.
        if pipeline.current_meeting_id == meeting_id:
            await pipeline.drain()
            if pipeline.current_meeting_id == meeting_id:
                _save_changed_sources([source_id])
        return result

    app.include_router(
        create_mobile_history_router(
            pipeline, meetings, pairing, lambda: active_meeting, _mobile_history_edit
        )
    )

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app


def main():
    import uvicorn

    from stream_filter.config import load_user_env

    load_user_env()
    config = load_config()
    uvicorn.run(
        create_app(config),
        host=config["service"]["host"],
        port=config["service"]["port"],
        log_level="info",
        proxy_headers=False,
    )
