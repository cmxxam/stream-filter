from stream_filter.config import load_user_env


def test_load_user_env_reads_pairs_without_overriding(tmp_path, monkeypatch):
    env_file = tmp_path / "stream-filter.env"
    env_file.write_text(
        "# 注释行\n"
        "DEEPSEEK_API_KEY=sk-test\n"
        '  DEEPSEEK_BASE_URL = "https://api.deepseek.com"  \n'
        "MALFORMED_LINE\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "https://existing.example")
    load_user_env(env_file)
    import os

    assert os.environ["DEEPSEEK_API_KEY"] == "sk-test"
    assert os.environ["DEEPSEEK_BASE_URL"] == "https://existing.example"


def test_load_user_env_missing_file_is_silent(tmp_path):
    load_user_env(tmp_path / "absent.env")
