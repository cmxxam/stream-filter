export function eventPosition(value) {
  const match = /^(.*):(\d+)$/.exec(value || "");
  return match ? {stream: match[1], seq: Number(match[2])} : null;
}

export function decisionFor(row) {
  return (row.decisions || []).filter(item => {
    const revision = item.source_revisions?.[row.source_id] ?? 0;
    return revision === (row.revision || 0);
  }).sort((a, b) => (a.analysis_revision || 0) - (b.analysis_revision || 0) || (a.seq || 0) - (b.seq || 0)).at(-1);
}

export class CompanionState {
  constructor() { this.rows = new Map(); this.cursor = null; this.meeting = null; this.live = {}; }
  load(snapshot) {
    this.session = snapshot.session_id;
    this.cursor = eventPosition(snapshot.cursor);
    this.meeting = snapshot.meeting;
    this.live = snapshot.live || {};
    this.preview = snapshot.current_preview;
    this.minutes = snapshot.latest_minutes;
    this.saved = snapshot.saved;
    this.capabilities = snapshot.capabilities || {};
    this.rows = new Map((snapshot.sentences || []).map(row => [row.source_id, row]));
    this.confirmedPreviews = new Set((snapshot.sentences || []).map(row => row.preview_id).filter(Boolean));
  }
  apply(event) {
    const position = eventPosition(event.event_id);
    if (position && this.cursor) {
      if (position.stream !== this.cursor.stream) return "snapshot";
      if (position.seq <= this.cursor.seq) return null;
    }
    if (event.type === "mobile_settings_changed") return "snapshot";
    if (event.type === "stream_gap") return "snapshot";
    if (position) this.cursor = position;
    if (event.type === "live_audio") {
      if (event.run_id && event.run_id !== this.live.run_id) {
        // A new capture run may still belong to this meeting (pause/resume).
        // Freeze the existing view until an authoritative snapshot identifies it.
        this.live = {...this.live, ...event};
        return "snapshot";
      }
      const terminalChange = event.state !== this.live.state && ["listening", "stopped", "error"].includes(event.state);
      this.live = {...this.live, ...event};
      if (terminalChange) return "snapshot";
      return "status";
    }
    if (!this.meeting?.readable) return null;
    const meetingId = this.meeting.id;
    if (event.meeting_id && event.meeting_id !== meetingId) return null;
    if (event.session_id && event.session_id !== this.session) return null;
    switch (event.type) {
      case "transcript": {
        if (event.meeting_id !== meetingId) return null;
        const previous = this.rows.get(event.source_id);
        if (!previous || (event.revision || 0) >= (previous.revision || 0)) {
          this.rows.set(event.source_id, {...previous, ...event});
        }
        if (event.preview_id) this.confirmedPreviews.add(event.preview_id);
        this.preview = null;
        return "render";
      }
      case "transcript_revision": {
        const row = this.rows.get(event.source_id);
        if (row && event.revision > (row.revision || 0)) Object.assign(row, {revised: event.revised, revision: event.revision});
        return row ? "render" : null;
      }
      case "decision": {
        let changed = false;
        for (const id of event.source_ids || []) {
          const row = this.rows.get(id);
          if (!row) continue;
          const decisions = row.decisions || [];
          if (!decisions.some(item => item.seq === event.seq && item.session_id === event.session_id && item.analysis_revision === event.analysis_revision)) {
            row.decisions = [...decisions, event]; changed = true;
          }
        }
        return changed ? "render" : null;
      }
      case "partial":
      case "preview_decision":
        if (event.meeting_id !== meetingId || this.confirmedPreviews.has(event.preview_id)) return null;
        if (this.preview?.preview_id === event.preview_id && (event.revision || 0) < (this.preview.revision || 0)) return null;
        this.preview = event;
        return "render";
      case "analysis_backlog": {
        const wasBusy = this.live.analysis_backlog?.pending || this.live.analysis_backlog?.processing;
        this.live.analysis_backlog = event;
        return wasBusy && !event.pending && !event.processing ? "snapshot" : "status";
      }
      case "meeting_checkpoint":
        if (event.id !== meetingId) return null;
        this.saved = {sentences: event.sentences, at: event.saved_at, ended: false};
        return "status";
      case "meeting_checkpoint_error":
        this.saved = {...this.saved, error: event.error};
        return "status";
      case "meeting_saved":
      case "meeting_summary":
      case "meeting_rolling_summary":
      case "meeting_content":
        return event.id === meetingId ? "snapshot" : null;
      default: return null;
    }
  }
  sentences() { return [...this.rows.values()].filter(row => !row.deleted).sort((a, b) => a.source_id - b.source_id); }
}
