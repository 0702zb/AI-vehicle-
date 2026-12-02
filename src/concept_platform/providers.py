"""Provider adapters shared by every model-backed node.

This adapter used to live inside ``layer_agents``. It has nothing to do with the
layer-agent topology: it is OpenAI-compatible HTTP plumbing that the domain
subgraph, the property agent, and the demos all need. Keeping it in its own module
means retiring or replacing a graph node never removes a provider.

Ownership boundary: ``agents`` owns the provider contract (``ProviderAdapter``,
``ProviderRequest``, ``ProviderResponse``). This module only supplies one concrete
transport for it. Nothing here knows about domains, prompts, or graph topology.
"""

from __future__ import annotations

import json
from typing import Any

import httpx

from concept_platform.agents import ProviderAdapter, ProviderRequest, ProviderResponse

DEFAULT_MODEL_ID = "layer-model"
DEFAULT_MODEL_VERSION = "layer-model-v1"


class HttpProviderAdapter(ProviderAdapter):
    """OpenAI-compatible /chat/completions adapter for structured JSON output."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model_id: str = DEFAULT_MODEL_ID,
        model_version: str = DEFAULT_MODEL_VERSION,
    ) -> None:
        self.api_key = api_key.strip().strip('"').strip("'")
        url = base_url.strip().strip('"').strip("'").rstrip("/")
        if not url.endswith("/chat/completions"):
            url = url + "/chat/completions"
        self.base_url = url
        self.model_id = model_id.strip().strip('"').strip("'")
        self.model_version = model_version

    async def complete(self, request: ProviderRequest) -> ProviderResponse:
        """Call an OpenAI-compatible /chat/completions endpoint for structured JSON."""

        payload: dict[str, Any] = {
            "task_input": request.task_input,
            "task_context": request.task_context,
            "output_schema": request.output_schema,
            "tool_allowlist": list(request.tool_allowlist),
            "token_budget": request.token_budget,
        }
        if request.repair_errors:
            payload["repair_errors"] = list(request.repair_errors)
            payload["repair_candidate"] = request.repair_candidate

        messages = [
            {
                "role": "system",
                "content": (
                    request.system_instruction
                    + "\n只输出一个 JSON 对象，且必须符合下面的 JSON Schema：\n"
                    + json.dumps(request.output_schema, ensure_ascii=False)
                ),
            },
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ]
        body: dict[str, Any] = {
            "model": self.model_id,
            "messages": messages,
            "temperature": 0,
            "max_tokens": request.token_budget,
            "response_format": {"type": "json_object"},
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.post(self.base_url, headers=headers, json=body)
            if response.status_code == 400 and "response_format" in body:
                body.pop("response_format")
                response = await client.post(self.base_url, headers=headers, json=body)
            if response.is_error:
                raise RuntimeError(
                    f"LLM HTTP {response.status_code}: {response.text}"
                ) from None
            content = response.json()["choices"][0]["message"]["content"]

        text = content.strip()
        if text.startswith("```"):
            text = text.strip("`")
            if text.lower().startswith("json"):
                text = text[4:].strip()
        return ProviderResponse(
            structured_output=json.loads(text),
            model_version=self.model_version,
        )
