from whisperlivekit import AudioProcessor, TranscriptionEngine

from stream_filter.asr.engine import AsrEvent
from stream_filter.segmenter.sentence_boundary import has_sentence_ending


class WhisperLiveSession:
    """WhisperLiveKit 的会话封装：PCM 进，AsrEvent 出。

    AlignAtt 流式策略在引擎内部。FrontData 的 lines 是累积快照——
    同一行（按 start 时间标识）的 text 只增不减，因此只把新增后缀
    作为事件吐出，由下游的缓冲重组器负责拼成完整语义单元。
    """

    def __init__(self, config: dict):
        self.config = config
        # 短于此长度的句读不落句：识别输出的顿号逗号会把一句话切成碎片，
        # 攒够最短成句长度才允许按标点断句，语义单元保持完整
        self.min_sentence_chars = int(config.get("min_sentence_chars", 12))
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
        for name in ("backend_policy", "model_dir", "compute_type"):
            if config.get(name):
                engine_kwargs[name] = config[name]
        self.engine_kwargs = engine_kwargs
        self._engine = None
        self._seen: dict[tuple, str] = {}
        self._tokens_seen: set[tuple] = set()
        self._sentence: AsrEvent | None = None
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
        self.reset_sentences()
        return AudioProcessor(
            transcription_engine=self.engine,
            language=language or self.config.get("language", "zh"),
            mode="diff",
            pcm_input=True,
        )

    def reset_sentences(self):
        self._tokens_seen.clear()
        self._sentence = None

    def events(self, front: object) -> list[AsrEvent]:
        """一次 FrontData 更新里的新事件。front 是 FrontData 实例。"""
        out = []
        for line in front.lines:
            text = (line.text or "").strip()
            if not text:
                continue
            text = self._convert(text)
            key = (line.start,)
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

    def finish_sentence(self) -> list[AsrEvent]:
        if self._sentence is None:
            return []
        event = self._sentence
        self._sentence = None
        return [event]

    def sentence_events(self, front) -> list[AsrEvent]:
        events = []
        present = set()
        for line in front.lines:
            if line.speaker == -2:
                if self._sentence and line.start >= self._sentence.end:
                    events.extend(self.finish_sentence())
                continue
            if line.text and not line.tokens:
                raise RuntimeError("实时识别结果缺少逐词时间，无法关联原句")
            for token in line.tokens or []:
                key = (token.start, token.end, token.text)
                present.add(key)
                if key in self._tokens_seen:
                    continue
                if self._sentence and token.start - self._sentence.end >= 0.45:
                    events.extend(self.finish_sentence())
                if self._sentence is None:
                    self._sentence = AsrEvent(
                        kind="line",
                        text="",
                        start=token.start,
                        end=token.end,
                        final_sentence=True,
                    )
                self._sentence.text += self._convert(token.text)
                self._sentence.end = token.end
                if (
                    has_sentence_ending(self._sentence.text)
                    and len(self._sentence.text) >= self.min_sentence_chars
                ) or len(self._sentence.text) >= 140:
                    events.extend(self.finish_sentence())
        self._tokens_seen = present
        partial = (self._sentence.text if self._sentence else "") + self._convert(
            front.buffer_transcription or ""
        )
        events.append(AsrEvent(kind="partial", text=partial))
        return events
