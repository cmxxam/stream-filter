export function describeLiveProgress(status = {}) {
  const remaining = Math.max(0, Number(status.lag_seconds) || 0);
  if (status.state === "stopping") {
    if (!status.capture_stopped) return "正在停止采集，已录内容继续保留。";
    const prefix = status.capture_error ? "采集已中断，期间可能缺失声音；" : "采集已停止；";
    if (status.processing_phase === "saving") return prefix + "正在保存本段，请等待完成。";
    if (status.processing_phase === "analysis") return prefix + "正在完成已确认原文的分析与复核。";
    if (status.processing_phase === "finalizing") return prefix + "正在确认末尾发言。";
    return prefix + (remaining ? `剩余约 ${remaining.toFixed(1)} 秒音频待识别。` : "正在确认已保存音频。");
  }
  if (status.state === "listening" && remaining) return `待识别约 ${remaining.toFixed(1)} 秒音频。`;
  if (status.state === "stopped" && status.pause_requested) return "本段已保存，可以继续同一场会议。";
  if (status.state === "error" && status.capture_error) return "采集已中断，期间可能缺失声音。请核对已保存录音和错误提示。";
  return "";
}
