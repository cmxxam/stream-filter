from pathlib import Path
from uuid import uuid4

import srt
from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError

from stream_filter.server.model_store import assert_public_http_url

SUBTITLE_LANGS = ["ai-zh", "zh-Hans", "zh-Hans_orig", "zh", "en"]
MAX_SENTENCE_CHARS = 140
MERGE_GAP_SECONDS = 1.2


class SubtitleError(Exception):
    """字幕导入失败；message 直接作为接口 detail。"""


def fetch_subtitle_file(url: str, workdir: Path, settings: dict) -> Path:
    """用 yt-dlp 拉平台字幕（B 站 ai-zh、YouTube 自动字幕等），统一转成 srt。

    走 Python API：打包环境没有 yt-dlp 命令行可执行文件。
    B 站的 AI 字幕要求对应浏览器已登录；YouTube 在部分网络下需要配置代理。
    """
    assert_public_http_url(url)
    options = {
        "skip_download": True,
        "writesubtitles": True,
        "writeautomaticsub": True,
        "subtitleslangs": SUBTITLE_LANGS,
        "subtitlesformat": "srt/best",
        "outtmpl": str(workdir / "sub.%(ext)s"),
        "quiet": True,
    }
    cookies_file = settings.get("cookies_file", "")
    cookies_browser = settings.get("cookies_browser", "")
    if cookies_file:
        options["cookiefile"] = str(Path(cookies_file).expanduser())
    elif cookies_browser:
        options["cookiesfrombrowser"] = (str(cookies_browser), None, None, None)
    proxy = settings.get("proxy", "")
    if proxy:
        assert_public_http_url(proxy, allow_loopback=True)
        options["proxy"] = proxy
    workdir.mkdir(parents=True, exist_ok=True)
    try:
        with YoutubeDL(options) as downloader:
            downloader.download([url])
    except DownloadError as error:
        message = str(error)
        if "logged in" in message or "Subtitles are only available" in message:
            raise SubtitleError(
                "该平台的字幕需要登录后才能获取：请在所配置的浏览器中登录对应网站"
                "（B 站需登录后才有 AI 字幕），或在配置里提供 cookies 文件"
            ) from error
        raise SubtitleError(f"字幕获取失败：{message[:300]}") from error
    files = sorted(workdir.glob("sub*.srt"))
    if not files:
        hint = "；若为 B 站视频，AI 字幕需要所配置的浏览器已登录该网站" if cookies_browser else ""
        raise SubtitleError(f"该视频没有所选语言的字幕（AI 字幕可能尚未生成）{hint}")
    return files[0]


def parse_sentences(path: Path, min_chars: int = 12) -> list[dict]:
    """解析 srt 并把碎行合并成语义句：平台字幕一行常只有几个字。"""
    raw = path.read_text(encoding="utf-8", errors="replace")
    entries = list(srt.parse(raw))
    sentences = []
    pending_text = ""
    pending_start = None
    pending_end = None

    def flush():
        nonlocal pending_text, pending_start, pending_end
        text = pending_text.strip()
        if text:
            while len(text) > MAX_SENTENCE_CHARS:
                sentences.append(
                    {
                        "text": text[:MAX_SENTENCE_CHARS],
                        "start": pending_start,
                        "end": pending_end,
                    }
                )
                text = text[MAX_SENTENCE_CHARS:]
            sentences.append(
                {
                    "text": text,
                    "start": pending_start,
                    "end": pending_end,
                }
            )
        pending_text = ""
        pending_start = None
        pending_end = None

    for entry in entries:
        content = entry.content.replace("\n", " ").strip()
        if not content:
            continue
        start = entry.start.total_seconds()
        end = entry.end.total_seconds()
        if pending_start is None:
            pending_start = start
        pending_text += content
        pending_end = end
        ends_sentence = (
            any(pending_text.rstrip().endswith(mark) for mark in "。！？；!?;")
            and len(pending_text) >= min_chars
        )
        if ends_sentence or len(pending_text) >= MAX_SENTENCE_CHARS:
            flush()
        elif sentences and start - sentences[-1]["end"] > MERGE_GAP_SECONDS and pending_text:
            flush()
    flush()
    return sentences


def import_subtitles(url: str, workdir: Path, settings: dict) -> dict:
    """拉取并解析平台字幕，返回 {sentences, raw_lines}；raw_lines 保留逐条字幕原样。"""
    workdir.mkdir(parents=True, exist_ok=True)
    file = fetch_subtitle_file(url, workdir / uuid4().hex, settings)
    raw = list(srt.parse(file.read_text(encoding="utf-8", errors="replace")))
    raw_lines = [
        {"at": entry.start.total_seconds(), "text": entry.content.replace("\n", " ").strip()}
        for entry in raw
        if entry.content.strip()
    ]
    return {"sentences": parse_sentences(file), "raw_lines": raw_lines}
