import os
from dataclasses import dataclass
from ollama import Client


@dataclass
class ChatResult:
    content: str
    thinking: str
    done_reason: str
    eval_count: int


def _resolve_ollama_host() -> str:
    base_url = os.getenv("LLM_BASE_URL", "http://localhost:11434/v1").rstrip("/")
    host = base_url[:-3] if base_url.endswith("/v1") else base_url
    host = host.replace("://localhost", "://host.docker.internal")
    host = host.replace("://127.0.0.1", "://host.docker.internal")
    return host


def chat(prompt: str, system: str = "") -> ChatResult:
    client = Client(host=_resolve_ollama_host(), timeout=300.0)
    model = os.getenv("LLM_MODEL", "gemma4:12b")
    num_ctx = int(os.getenv("LLM_NUM_CTX", "16384"))
    num_predict = int(os.getenv("LLM_NUM_PREDICT", "8192"))
    temperature = float(os.getenv("LLM_TEMPERATURE", "0.1"))

    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    res = client.chat(
        model=model,
        messages=messages,
        think=True,
        options={
            "num_ctx": num_ctx,
            "num_predict": num_predict,
            "temperature": temperature,
        },
    )
    return ChatResult(
        content=res.message.content or "",
        thinking=getattr(res.message, "thinking", "") or "",
        done_reason=getattr(res, "done_reason", "") or "",
        eval_count=getattr(res, "eval_count", 0) or 0,
    )