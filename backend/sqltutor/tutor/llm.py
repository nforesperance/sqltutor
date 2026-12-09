"""LLM client. One OpenAI-compatible interface covers OpenAI, Gemini, Anthropic
(compatibility endpoints) and local models served by Ollama or vLLM.

provider "none" disables the LLM: the tutor uses its templates.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from ..config import Settings


@dataclass
class LLMReply:
    text: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0


def _uses_completion_tokens(model: str) -> bool:
    """Newer OpenAI reasoning / GPT-5 models require max_completion_tokens and default temperature."""
    base = (model or "").lower().rsplit("/", 1)[-1]
    return base.startswith(("gpt-5", "o1", "o3", "o4"))


class LLM:
    def __init__(self, settings: Settings):
        self.s = settings
        self.enabled = settings.llm_provider not in ("", "none")
        self._client = None
        if self.enabled:
            import httpx
            from openai import OpenAI
            http_client = httpx.Client(
                timeout=settings.llm_timeout_s,
                limits=httpx.Limits(max_connections=100, max_keepalive_connections=40),
            )
            self._client = OpenAI(api_key=settings.llm_api_key or "none",
                                  base_url=settings.llm_base_url or None,
                                  http_client=http_client,
                                  timeout=settings.llm_timeout_s, max_retries=2)

    def chat(self, system: str, messages: list[dict]) -> LLMReply:
        if not self.enabled:
            raise RuntimeError("LLM disabled")
        t0 = time.perf_counter()
        payload_msgs = [{"role": "system", "content": system}] + messages
        kwargs: dict = {"model": self.s.llm_model, "messages": payload_msgs}
        if _uses_completion_tokens(self.s.llm_model):
            kwargs["max_completion_tokens"] = self.s.llm_max_tokens
        else:
            kwargs["max_tokens"] = self.s.llm_max_tokens
            kwargs["temperature"] = 0.3
        try:
            r = self._client.chat.completions.create(**kwargs)
        except Exception as e:
            msg = str(e).lower()
            if "max_completion_tokens" in msg or "temperature" in msg:
                kwargs.pop("max_tokens", None)
                kwargs.pop("temperature", None)
                kwargs["max_completion_tokens"] = self.s.llm_max_tokens
                r = self._client.chat.completions.create(**kwargs)
            else:
                raise
        u = getattr(r, "usage", None)
        return LLMReply(text=(r.choices[0].message.content or "").strip(), model=self.s.llm_model,
                        input_tokens=getattr(u, "prompt_tokens", 0) or 0,
                        output_tokens=getattr(u, "completion_tokens", 0) or 0,
                        latency_ms=int((time.perf_counter() - t0) * 1000))
