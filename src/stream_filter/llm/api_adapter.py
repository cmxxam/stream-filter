import os

import httpx

from stream_filter.server.model_store import assert_public_http_url


class ApiAdapter:
    """OpenAI 兼容接口适配。凭据只从环境变量读取，代码与配置里都不落字面量。

    json_mode=True 适配 DeepSeek 官方 JSON 输出（response_format 仅支持 json_object，
    需在 prompt 中给出 json 字样与目标格式示例）；结构合法性由调用方用 Pydantic 校验。
    """

    def __init__(self, api_config: dict):
        self.model = api_config["model"]
        self.timeout_s = api_config.get("timeout_s", 60)
        self.json_mode = api_config.get("json_mode", False)
        self.max_tokens = api_config.get("max_tokens", 4096)
        self.thinking = api_config.get("thinking", "disabled")
        base_env = api_config.get("base_url_env", "OPENAI_BASE_URL")
        key_env = api_config.get("api_key_env", "OPENAI_API_KEY")
        self.base_url = os.environ.get(base_env, "https://api.deepseek.com").rstrip("/")
        self.api_key = os.environ.get(key_env)
        if not self.api_key:
            raise RuntimeError(
                "未配置在线服务密钥。转写与 Laya 分析可直接使用；"
                "需要在线总结和词义校对时，在识别引擎与模型面板保存 DeepSeek 密钥。"
            )

    def check_connection(self) -> dict:
        # 本机回环放行（Ollama 等本地服务），其余非公网地址仍拒绝
        assert_public_http_url(self.base_url + "/models", allow_loopback=True)
        response = httpx.get(
            self.base_url + "/models",
            headers={"Authorization": f"Bearer {self.api_key}"},
            timeout=self.timeout_s,
        )
        response.raise_for_status()
        available = {model["id"] for model in response.json().get("data", [])}
        if available and self.model not in available:
            return {
                "available": False,
                "model": self.model,
                "detail": f"服务可连接，但模型列表中没有 {self.model}；请求会原样发出并由服务裁定",
                "models": sorted(available)[:20],
            }
        return {"available": True, "model": self.model}

    def chat(self, system: str, user: str, schema: dict) -> str:
        assert_public_http_url(self.base_url + "/chat/completions", allow_loopback=True)
        if self.json_mode:
            response_format = {"type": "json_object"}
        else:
            response_format = {
                "type": "json_schema",
                "json_schema": {"name": "meeting_summary", "strict": True, "schema": schema},
            }
        response = httpx.post(
            self.base_url + "/chat/completions",
            headers={"Authorization": f"Bearer {self.api_key}"},
            json={
                "model": self.model,
                "max_tokens": self.max_tokens,
                **({"thinking": {"type": self.thinking}} if self.model == "deepseek-flash" else {}),
                "response_format": response_format,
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
