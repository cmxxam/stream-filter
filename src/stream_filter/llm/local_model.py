import httpx


class OllamaAdapter:
    """本地 Ollama 适配，无需任何凭据。需要本机已运行 ollama serve 并拉取对应模型。"""

    def __init__(self, ollama_config: dict):
        self.host = ollama_config.get("host", "http://127.0.0.1:11434").rstrip("/")
        self.model = ollama_config["model"]
        self.timeout_s = ollama_config.get("timeout_s", 120)

    def chat(self, system: str, user: str, schema: dict) -> str:
        response = httpx.post(
            self.host + "/api/chat",
            json={
                "model": self.model,
                "stream": False,
                "format": schema,
                "options": {"temperature": 0},
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            },
            timeout=self.timeout_s,
        )
        response.raise_for_status()
        payload = response.json()
        if payload["done"] is not True or payload.get("done_reason") == "length":
            raise ValueError("Ollama 未完整生成纪要")
        content = payload["message"]["content"]
        if not isinstance(content, str) or not content.strip():
            raise ValueError("Ollama 返回了空摘要")
        return content
