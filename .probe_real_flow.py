import json
import time
import urllib.request

BASE = "http://127.0.0.1:8014"


def post(path: str, body: dict, timeout: float = 900) -> dict:
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


brief = {
    "text": "开发一款中大型纯电轿车概念车，车长5米左右，轴距2900mm，续航600km以上，支持L3级辅助驾驶，目标2028年量产。"
}
t0 = time.time()
print(f"[{time.time()-t0:7.1f}s] POST start ...", flush=True)
data = post("/api/newflow/start", brief)
print(f"[{time.time()-t0:7.1f}s] start done: kind={data.get('kind')} error={data.get('error')}", flush=True)
print(f"           thread_id={data.get('thread_id')}", flush=True)

if data.get("kind") == "description_confirmation":
    print(f"[{time.time()-t0:7.1f}s] POST resume confirm ...", flush=True)
    data = post(
        "/api/newflow/resume",
        {"thread_id": data["thread_id"], "resume": {"action": "confirm"}},
    )
    print(f"[{time.time()-t0:7.1f}s] confirm done: kind={data.get('kind')} error={data.get('error')}", flush=True)

if data.get("kind") == "idea_selection":
    print(f"[{time.time()-t0:7.1f}s] POST resume select ...", flush=True)
    data = post(
        "/api/newflow/resume",
        {"thread_id": data["thread_id"], "resume": {"idea_ref": data["options"][0]["idea_ref"]}},
    )
    print(f"[{time.time()-t0:7.1f}s] select done: kind={data.get('kind')} error={data.get('error')}", flush=True)

conf = data.get("conflict") or {}
print("FINAL kind:", data.get("kind"))
print("FINAL error:", data.get("error"))
print("decision:", conf.get("decision"), "| summary:", conf.get("summary"))
print("ideas:", len(data.get("ideas") or []), "| layer trace domains:", len((data.get("layer_trace") or {}).get("tool_results") or {}))
rows = data.get("key_metrics") or []
print("kpi rows:", len(rows), "| undeclared:", [r["subject"] for r in rows if not r.get("declared")])
print("platform defaults:", data.get("platform_default_claims"))
