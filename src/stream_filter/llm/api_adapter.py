import os

import httpx


class ApiAdapter:
    """OpenAI 兼容接口适配。凭据只从环境变量读取，代码与配置里都不落字面量。"""

    def __init__(self, api_config: dict):
        self.model = api_config["model"]
        self.timeout_s = api_config.get("timeout_s", 60)
        base_env = api_config.get("base_url_env", "OPENAI_BASE_URL")
        key_env = api_config.get("api_key_env", "OPENAI_API_KEY")
        self.base_url = os.environ.get(base_env, "https://api.openai.com/v1").rstrip("/")
        self.api_key = os.environ.get(key_env)
        if not self.api_key:
            raise RuntimeError(
                f"未设置 {key_env}，LLM 摘要不可用。设置后重启服务，或在 config 里切换 provider 为 ollama"
            )

    def chat(self, system: str, user: str, schema: dict) -> str:
        response = httpx.post(
            self.base_url + "/chat/completions",
            headers={"Authorization": f"Bearer {self.api_key}"},
            json={
                "model": self.model,
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {"name": "meeting_summary", "strict": True, "schema": schema},
                },
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            },
            timeout=self.timeout_s,
        )
        response.raise_for_status()
        choice = response.json()["choices"][0]
        if choice["finish_reason"] != "stop":
            raise ValueError("LLM 未完整生成纪要")
        message = choice["message"]
        if message.get("refusal"):
            raise ValueError("LLM 拒绝生成纪要")
        content = message["content"]
        if not isinstance(content, str) or not content.strip():
            raise ValueError("LLM 返回了空摘要")
        return content
