from pathlib import Path

import pytest

from stream_filter.server.meetings import MeetingError, MeetingStore


@pytest.fixture
def store(tmp_path):
    return MeetingStore(tmp_path / "Meetings")


def test_create_and_list_meetings_with_topics(store):
    store.create_topic("烹饪教学")
    meeting = store.create_meeting("烹饪教学", "开水白菜")
    store.save_session(
        meeting["id"],
        {
            "sentences": [
                {
                    "source_id": 1,
                    "start": 0.0,
                    "end": 2.0,
                    "text": "起锅烧油",
                    "revised": None,
                    "decisions": [
                        {
                            "label": "normal",
                            "topic": "关注内容",
                            "density": 5.0,
                            "action_item": False,
                        }
                    ],
                    "annotations": [
                        {
                            "source_id": 1,
                            "original": "烧油",
                            "candidates": ["烧油"],
                            "reason": "上下文一致",
                            "status": "inferred",
                        }
                    ],
                },
            ],
            "duration_s": 2.0,
            "ended_at": "2026-10-12T13:00:00",
            "focus": "开水白菜教学",
        },
    )
    topics = store.topics()
    assert topics[0]["name"] == "烹饪教学"
    assert topics[0]["meetings"][0]["sentence_count"] == 1
    assert topics[0]["meetings"][0]["locked"] is False
    detail = store.get(meeting["id"], None)
    assert detail["sentences"][0]["text"] == "起锅烧油"
    assert detail["sentences"][0]["annotations"][0]["candidates"] == ["烧油"]


def test_transcript_revision_persists(store):
    meeting = store.create_meeting(None, "一场会议")
    store.save_session(
        meeting["id"],
        {
            "sentences": [
                {
                    "source_id": 1,
                    "text": "大排菜",
                    "revised": None,
                    "decisions": [],
                    "annotations": [],
                }
            ],
            "duration_s": 1,
        },
    )
    store.update_transcript(meeting["id"], [{"source_id": 1, "text": "大白菜"}], None)
    assert store.get(meeting["id"], None)["sentences"][0]["revised"] == "大白菜"
    with pytest.raises(MeetingError):
        store.update_transcript(meeting["id"], [{"source_id": 9, "text": "x"}], None)


def test_lock_requires_password_for_view_and_edit(store):
    meeting = store.create_meeting(None, "上锁会议")
    store.save_session(meeting["id"], {"sentences": [], "duration_s": 0})
    store.lock(meeting["id"], "secret-123")
    assert store.topics()[0]["meetings"][0]["locked"] is True
    with pytest.raises(MeetingError, match="密码"):
        store.get(meeting["id"], None)
    with pytest.raises(MeetingError, match="不正确"):
        store.get(meeting["id"], "wrong")
    detail = store.get(meeting["id"], "secret-123")
    assert detail["locked"] is True
    store.unlock(meeting["id"], "secret-123")
    assert store.get(meeting["id"], None)["locked"] is False


def test_move_meeting_between_topics_merges_same_directory(store):
    store.create_topic("主题A")
    meeting = store.create_meeting("主题A", "会议")
    store.save_session(meeting["id"], {"sentences": [], "duration_s": 0})
    moved = store.move(meeting["id"], "主题B", None)
    assert moved["topic"] == "主题B"
    names = [topic["name"] for topic in store.topics()]
    assert "主题B" in names


def test_delete_requires_password_when_locked(store):
    meeting = store.create_meeting(None, "要删除的会议")
    store.save_session(meeting["id"], {"sentences": [], "duration_s": 0})
    store.lock(meeting["id"], "pass-1")
    with pytest.raises(MeetingError):
        store.delete(meeting["id"], None)
    store.delete(meeting["id"], "pass-1")
    assert store.topics()[0]["meetings"] == []


def test_import_pcm_audio_gets_wav_header(store, tmp_path):
    import wave

    meeting = store.create_meeting(None, "带音频")
    pcm = tmp_path / "run1.pcm"
    pcm.write_bytes(b"\x00\x01" * 16000)
    name = store.import_audio(meeting["id"], pcm)
    assert name == "run1.wav"
    target = store._meeting_dir(meeting["id"]) / "audio" / name
    with wave.open(str(target), "rb") as reader:
        assert reader.getframerate() == 16000
        assert reader.getnchannels() == 1
        assert reader.getsampwidth() == 2


def test_meeting_id_with_path_tricks_is_rejected(store):
    with pytest.raises(MeetingError):
        store._meeting_dir("../escape")
    with pytest.raises(MeetingError):
        store._meeting_dir("a/b")


def test_resaving_preserves_revisions_and_previous_segments(store):
    meeting = store.create_meeting(None, "分段会议")
    store.save_session(meeting["id"], {"sentences": [{"source_id": 1, "text": "大排菜"}]})
    store.update_transcript(meeting["id"], [{"source_id": 1, "text": "大白菜"}], None)
    store.save_session(
        meeting["id"],
        {
            "sentences": [
                {"source_id": 1, "text": "大排菜", "revised": None},
                {"source_id": 2, "text": "加入清汤"},
            ]
        },
    )
    store.save_session(meeting["id"], {"sentences": [{"source_id": 3, "text": "蒸十分钟"}]})
    sentences = store.get(meeting["id"], None)["sentences"]
    assert len(sentences) == 3
    assert sentences[0]["text"] == "大排菜"
    assert sentences[0]["revised"] == "大白菜"


def test_topic_lock_denies_nested_content_and_audio(store, tmp_path):
    meeting = store.create_meeting("使用者甲", "会议")
    store.save_session(meeting["id"], {"sentences": []})
    source = tmp_path / "speech.wav"
    source.write_bytes(b"audio")
    store.import_audio(meeting["id"], source)
    store.lock_topic("使用者甲", "topic-password")
    assert store.topics()[0]["locked"] is True
    assert store.topics()[0]["meetings"] == []
    with pytest.raises(MeetingError, match="密码"):
        store.get(meeting["id"], None)
    with pytest.raises(MeetingError, match="密码"):
        store.audio_path(meeting["id"], source.name, None)
    with pytest.raises(MeetingError, match="不正确"):
        store.unlock_topic("使用者甲", "incorrect")
    store.unlock_topic("使用者甲", "topic-password")
    assert store.get(meeting["id"], None)["path"].endswith(meeting["id"])
    assert store.audio_path(meeting["id"], source.name, None).read_bytes() == b"audio"


def test_manual_addition_and_deletion_keep_original(store):
    meeting = store.create_meeting(None, "编辑")
    store.save_session(meeting["id"], {"sentences": [{"source_id": 1, "text": "原文"}]})
    store.update_transcript(
        meeting["id"],
        [
            {"source_id": 1, "text": "原文", "deleted": True},
            {"source_id": 0, "text": "补充内容", "decisions": [{"label": "normal"}]},
        ],
        None,
    )
    detail = store.get(meeting["id"], None)
    assert detail["sentences"][0]["text"] == "原文"
    assert detail["sentences"][0]["deleted"] is True
    assert detail["sentences"][1]["manual"] is True
    assert detail["sentences"][1]["revised"] == "补充内容"
    assert detail["sentences"][1]["decisions"]
    assert detail["meta"]["sentence_count"] == 1


def test_rename_topic_moves_directory_and_preserves_meeting(store):
    meeting = store.create_meeting("教学", "课堂")
    store.save_session(meeting["id"], {"sentences": [{"source_id": 1, "text": "原稿"}]})
    old_path = Path(store.get(meeting["id"], None)["path"])
    store.rename_topic("教学", "烹饪教学")
    detail = store.get(meeting["id"], None)
    assert not old_path.exists()
    assert Path(detail["path"]).is_dir()
    assert Path(detail["path"]).parent.name == "烹饪教学"
    assert detail["meta"]["topic"] == "烹饪教学"
    assert detail["sentences"][0]["text"] == "原稿"
    store.create_topic("已有文件夹")
    with pytest.raises(MeetingError):
        store.rename_topic("烹饪教学", "已有文件夹")
    store.lock_topic("烹饪教学", "password-123")
    with pytest.raises(MeetingError):
        store.rename_topic("烹饪教学", "新名称")


def test_raw_stream_appends_across_resumes(store):
    meeting = store.create_meeting(None, "续录会议")
    store.save_session(
        meeting["id"],
        {
            "sentences": [
                {
                    "source_id": 1,
                    "text": "第一段",
                    "revised": None,
                    "decisions": [],
                    "annotations": [],
                }
            ],
            "raw_stream": [{"at": 2.0, "text": "中间未确认文字"}],
            "duration_s": 2,
        },
    )
    store.save_session(
        meeting["id"],
        {
            "sentences": [
                {
                    "source_id": 2,
                    "text": "第二段",
                    "revised": None,
                    "decisions": [],
                    "annotations": [],
                }
            ],
            "raw_stream": [{"at": 8.0, "text": "恢复后的中间文字"}],
            "duration_s": 8,
        },
    )
    detail = store.get(meeting["id"], None)
    assert [entry["text"] for entry in detail["raw_stream"]] == [
        "中间未确认文字",
        "恢复后的中间文字",
    ]
    assert [s["text"] for s in detail["sentences"]] == ["第一段", "第二段"]


def test_get_returns_raw_stream_field_for_legacy_meeting(store):
    meeting = store.create_meeting(None, "旧格式会议")
    store.save_session(meeting["id"], {"sentences": [], "duration_s": 0})
    detail = store.get(meeting["id"], None)
    assert detail["raw_stream"] == []
