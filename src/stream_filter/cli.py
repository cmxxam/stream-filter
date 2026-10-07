import argparse
import asyncio

from stream_filter.asr.file_source import FileAudioSource
from stream_filter.asr.whisper_live import WhisperLiveSession
from stream_filter.config import load_config, resolve
from stream_filter.decision.laya_engine import LayaEngine
from stream_filter.pipeline import FilterPipeline

LABEL_STYLE = {
    "high_value": "\033[32m",
    "normal": "\033[0m",
    "filtered": "\033[90m",
}


async def run(path: str, realtime: bool) -> None:
    config = load_config()
    engine = LayaEngine.from_config(config)
    engine.load()
    pipeline = FilterPipeline(config, engine, summarizer=None)
    asr = WhisperLiveSession(config["asr"])
    pipeline.start()

    def on_event(event: dict) -> None:
        if event["type"] == "decision":
            style = LABEL_STYLE[event["label"]]
            badge = " [行动项]" if event["action_item"] else ""
            print(
                f"{style}#{event['seq']:<3d} {event['topic']} {event['label']:<6s} "
                f"密度{event['density']:<4.1f} {event['latency_ms']:5.0f}ms{badge} "
                f"{event['text']}\033[0m {'；'.join(event['reasons'])}"
            )
        elif event["type"] == "topic_switch":
            print("\033[36m—— 话题切换：{} -> {} ——\033[0m".format(event["from"], event["to"]))
        elif event["type"] == "pet_state":
            pass

    queue = pipeline.bus.subscribe()

    def drain_queue() -> None:
        while True:
            try:
                on_event(queue.get_nowait())
            except asyncio.QueueEmpty:
                return

    source = FileAudioSource(
        str(resolve(path)), chunk_ms=config["asr"].get("chunk_ms", 100), realtime=realtime
    )
    processor = asr.new_processor()
    results = await processor.create_tasks()

    async def forward():
        async for front in results:
            for event in asr.events(front):
                await pipeline.push_asr_event(event)
            drain_queue()

    pump = asyncio.create_task(forward())
    async for chunk in source.chunks_async():
        await processor.process_audio(chunk)
    await processor.process_audio(None)
    await pump
    await processor.cleanup()
    await pipeline.drain()
    await asyncio.sleep(0.3)
    drain_queue()
    await pipeline.stop()

    stats = pipeline.session.stats()
    reduction = stats["char_reduction"] * 100
    print(
        f"\n共 {stats['segments']} 段，过滤 {stats['filtered']} 段，高价值 {stats['high_value']} 段，"
        f"行动项 {stats['action_items']} 条，输入字符压缩 {reduction:.0f}%"
    )
    engine.unload()


def demo_main() -> None:
    parser = argparse.ArgumentParser(description="对音频文件跑一遍完整过滤链路，在终端输出结果")
    parser.add_argument("path", help="音频文件路径")
    parser.add_argument("--realtime", action="store_true", help="按音频时长节奏回放")
    args = parser.parse_args()
    asyncio.run(run(args.path, args.realtime))


if __name__ == "__main__":
    demo_main()
