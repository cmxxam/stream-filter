from whisperlivekit import AudioProcessor, TranscriptionEngine

from stream_filter.asr.engine import AsrEvent


class WhisperLiveSession:
    """WhisperLiveKit 的会话封装：PCM 进，AsrEvent 出。

    AlignAtt 流式策略在引擎内部。FrontData 的 lines 是累积快照——
    同一行（按 start 时间标识）的 text 只增不减，因此只把新增后缀
    作为事件吐出，由下游的缓冲重组器负责拼成完整语义单元。
    """

    def __init__(self, config: dict):
        self.config = config
        engine_kwargs = {
            "model_size": config.get("model", "small"),
            "lan": config.get("language", "zh"),
            "backend": config.get("backend", "auto"),
        }
        if config.get("init_prompt"):
            engine_kwargs["init_prompt"] = config["init_prompt"]
        for name in ("encoder_model_path", "decoder_model_path"):
            if config.get(name):
                engine_kwargs[name] = config[name]
        self.engine_kwargs = engine_kwargs
        self._engine = None
        self._seen: dict[tuple, str] = {}
        self._converter = None
        if config.get("simplified", True):
            from opencc import OpenCC

            self._converter = OpenCC("t2s")

    @property
    def engine(self):
        if self._engine is None:
            self._engine = TranscriptionEngine(**self.engine_kwargs)
        return self._engine

    def new_processor(self, language: str | None = None) -> AudioProcessor:
        self._seen.clear()
        return AudioProcessor(
            transcription_engine=self.engine,
            language=language or self.config.get("language", "zh"),
            mode="diff",
            pcm_input=True,
        )

    def events(self, front: object) -> list[AsrEvent]:
        """一次 FrontData 更新里的新事件。front 是 FrontData 实例。"""
        out = []
        for position, line in enumerate(front.lines):
            text = (line.text or "").strip()
            if not text:
                continue
            text = self._convert(text)
            key = (line.start, position)
            previous = self._seen.get(key)
            if previous is None:
                fresh = text
            elif text.startswith(previous):
                fresh = text[len(previous) :]
            else:
                # 文本被回写修正（AlignAtt 偶发），整行重发
                fresh = text
            self._seen[key] = text
            if fresh.strip():
                out.append(
                    AsrEvent(kind="line", text=fresh.strip(), start=line.start, end=line.end)
                )
        buffer = (front.buffer_transcription or "").strip()
        if buffer:
            out.append(AsrEvent(kind="partial", text=self._convert(buffer)))
        return out

    def _convert(self, text: str) -> str:
        if self._converter is None:
            return text
        return self._converter.convert(text)
