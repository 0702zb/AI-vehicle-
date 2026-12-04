"""Probe an Azure OpenAI Responses / chat endpoint with the key stored in .env.

Supports both endpoint styles:
  - Responses API   .../openai/responses?api-version=...
  - Chat completions .../chat/completions

Tries the key under both common header styles and reports which authenticates.
Key values are never printed.

Usage:
    python azure_probe.py [base_url] [deployment_or_model]
Defaults come from DEDICATED_BASE_URL / DEDICATED_MODEL_ID in .env.
The key is read from AccessKey (falls back to KEY1 / KEY2).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from urllib.parse import urlparse

import httpx

ROOT = Path(__file__).resolve().parent


def load_env() -> None:
    env_path = ROOT / ".env"
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def build_request(base: str, model: str) -> tuple[str, dict[str, object], str]:
    base = base.strip().rstrip("/")
    parsed = urlparse(base)
    path = parsed.path
    prompt = 'Reply with JSON: {"status":"ok"}'

    if "/responses" in path:
        body: dict[str, object] = {"input": prompt}
        if model:
            body["model"] = model
        return base, body, "responses"

    if "/chat/completions" in base:
        url = base
    elif (parsed.hostname or "").endswith(".openai.azure.com") and "/deployments/" not in path:
        api_version = os.environ.get("AZURE_API_VERSION", "2024-10-21")
        url = f"{base}/openai/deployments/{model}/chat/completions?api-version={api_version}"
    else:
        url = base + "/chat/completions"
    body = {"messages": [{"role": "user", "content": prompt}]}
    if model:
        body["model"] = model
    return url, body, "chat"


def main() -> int:
    load_env()
    base = (
        sys.argv[1]
        if len(sys.argv) > 1
        else os.environ.get("AZURE_BASE_URL") or os.environ.get("DEDICATED_BASE_URL", "")
    )
    model = (
        sys.argv[2]
        if len(sys.argv) > 2
        else os.environ.get("AZURE_MODEL") or os.environ.get("DEDICATED_MODEL_ID", "")
    )
    keys = [(name, os.environ.get(name, "").strip()) for name in ("AccessKey", "KEY1", "KEY2")]
    keys = [(name, value) for name, value in keys if value]
    if not base or not keys:
        print("缺少 base_url 或 AccessKey。用法: python azure_probe.py <base_url> [model]")
        return 2
    if not model:
        print("(DEDICATED_MODEL_ID 为空, 请求将不带 model 尝试)\n")

    url, body, kind = build_request(base, model)
    print(f"endpoint: {url}")
    print(f"kind    : {kind}")
    print(f"model   : {model or '<omitted>'}")
    print()

    combos: list[tuple[str, dict[str, str]]] = []
    for name, value in keys:
        combos.append((f"{name} api-key", {"api-key": value}))
        combos.append((f"{name} Bearer", {"Authorization": f"Bearer {value}"}))
    if len(keys) == 2:
        (n1, v1), (n2, v2) = keys
        combos.append((f"{n1} api-key + {n2} Bearer", {"api-key": v1, "Authorization": f"Bearer {v2}"}))
        combos.append((f"{n2} api-key + {n1} Bearer", {"api-key": v2, "Authorization": f"Bearer {v1}"}))

    width = max(len(label) for label, _ in combos) + 2
    any_ok = False
    with httpx.Client(timeout=30.0, trust_env=False) as client:
        for label, auth_headers in combos:
            headers = {"Content-Type": "application/json", **auth_headers}
            try:
                response = client.post(url, headers=headers, json=body)
            except httpx.HTTPError as exc:
                print(f"{label:<{width}} -> network error: {type(exc).__name__}")
                continue
            if response.is_success:
                any_ok = True
                print(f"{label:<{width}} -> {response.status_code} OK")
                try:
                    data = response.json()
                    text = data.get("output_text") or ""
                    if not text:
                        for item in data.get("output", []):
                            for part in item.get("content", []):
                                if part.get("type") in ("output_text", "text"):
                                    text += part.get("text", "")
                    if text:
                        print(f"{'':<{width}}    reply: {text.strip()[:120]}")
                except ValueError:
                    print(f"{'':<{width}}    non-JSON body: {response.text[:120]}")
                continue
            if response.status_code in (401, 403):
                print(f"{label:<{width}} -> {response.status_code} auth rejected")
                continue
            print(f"{label:<{width}} -> {response.status_code} reached (auth accepted, request rejected)")
            print(f"{'':<{width}}    {response.text[:200].replace(chr(10), ' ')}")

    print()
    print("结论: 至少一种组合通过。" if any_ok else "结论: 没有组合通过, 需检查 key 或网关要求。")
    return 0 if any_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
