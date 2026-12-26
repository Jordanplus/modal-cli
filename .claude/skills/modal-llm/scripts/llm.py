#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""挑選並呼叫 Modal 上的開源 LLM。

    uv run llm.py models                         # 列出按 token 計費的模型與即時價格
    uv run llm.py models --input image           # 只看能讀圖的
    uv run llm.py models --all                   # 連同只能用專用 GPU 端點的模型
    uv run llm.py ask --model zai-org/GLM-5.4 '用一句話解釋 FIFO'
    git diff | uv run llm.py ask --model zai-org/GLM-5.4 '幫我 review' --stdin

模型清單來自 `modal endpoint library`，價格來自 modal.com/library 各模型頁，都是即時抓取。
`ask` 只呼叫帳號裡已經存在的端點，不會自己建立（建立端點請見 SKILL.md）。
"""

from __future__ import annotations

import argparse
import concurrent.futures
import http.client
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

SITE = "https://modal.com"
MAX_TRIES = 4


def log(msg: str) -> None:
    print(f"[modal-llm] {msg}", file=sys.stderr, flush=True)


def modal_json(*args: str):
    try:
        res = subprocess.run(["modal", *args, "--json"], capture_output=True, text=True)
    except FileNotFoundError:
        sys.exit("找不到 modal 指令，請先安裝：uv tool install --python 3.12 modal")
    if res.returncode != 0:
        sys.exit(f"`modal {' '.join(args)}` 失敗：\n{res.stderr.strip() or res.stdout.strip()}")
    return json.loads(res.stdout)


# ---------- 模型清單與價格 ----------

def get_text(path: str) -> str:
    req = urllib.request.Request(SITE + path, headers={"User-Agent": "modal-llm-script"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return resp.read().decode()


def parse_model_page(text: str) -> tuple[str, dict] | None:
    """從模型頁取出（模型 ID, 每百萬 token 價格）；沒有按 token 計費的模型回傳 None。"""
    model = re.search(r"modal endpoint create --shared --model (\S+)", text)
    prices = {
        key: re.search(rf"^- {label}: \$([\d.]+)", text, re.M)
        for key, label in (("input", "Prompt"), ("cached", "Cached prompt"), ("output", "Completion"))
    }
    if not model or not prices["input"] or not prices["output"]:
        return None
    return model[1], {k: float(m[1]) if m else None for k, m in prices.items()}


def fetch_prices() -> dict[str, dict]:
    def one(path: str):
        try:
            return parse_model_page(get_text(path + ".md"))
        except OSError as exc:
            log(f"讀不到 {SITE}{path}（{exc}），該模型價格會顯示 ?")
            return None

    try:
        paths = sorted(set(re.findall(r"/library/[a-z0-9-]+/[a-z0-9.-]+", get_text("/library"))))
    except OSError as exc:
        log(f"讀不到 {SITE}/library（{exc}），價格會顯示 ?")
        return {}
    with concurrent.futures.ThreadPoolExecutor(12) as pool:
        return dict(filter(None, pool.map(one, paths)))


def cmd_models(args: argparse.Namespace) -> int:
    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        prices_job = pool.submit(fetch_prices)
        library = modal_json("endpoint", "library")
        prices = prices_job.result()
    rows = [
        {
            "model": m["base_model_repo_id"],
            "input": m["input_modalities"],
            "shared": m["shared"],
            "dedicated": m["dedicated"],
            "price_usd_per_mtok": prices.get(m["base_model_repo_id"]) if m["shared"] else None,
        }
        for m in library
        if (m["shared"] or args.all) and set(args.input) <= set(m["input_modalities"])
    ]

    def order(row):
        price = row["price_usd_per_mtok"]
        return (not row["shared"], price is None, price["output"] if price else 0, row["model"])

    rows.sort(key=order)
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0

    def money(row, key):
        if not row["shared"]:
            return "-"
        price = row["price_usd_per_mtok"]
        return "?" if not price or price[key] is None else f"{price[key]:g}"

    width = max((len(r["model"]) for r in rows), default=5)
    print(f"{'MODEL':<{width}}  {'IN':>6} {'CACHED':>7} {'OUT':>6}  {'MODE':<16} INPUT")
    for r in rows:
        mode = "+".join(k for k in ("shared", "dedicated") if r[k])
        print(
            f"{r['model']:<{width}}  {money(r, 'input'):>6} {money(r, 'cached'):>7} {money(r, 'output'):>6}"
            f"  {mode:<16} {','.join(r['input'])}"
        )
    log(f"共 {len(rows)} 個。價格為每百萬 token 美元；- 表示只能用專用端點（按 GPU 時間計費），? 表示查不到價格")
    return 0


# ---------- 呼叫 ----------

def find_endpoint(wanted: str) -> dict:
    """用模型 ID、端點名稱或端點 ID 找到帳號裡的端點。"""
    infos = [
        modal_json("endpoint", "info", row["Endpoint ID"]) for row in modal_json("endpoint", "list")
    ]
    hits = [i for i in infos if wanted in (i["repo_id"], i["name"], i["endpoint_id"])]
    if not hits:
        have = "\n".join(f"  {i['repo_id']}（{i['name']}，{i['serving_mode']}）" for i in infos) or "  （沒有）"
        sys.exit(
            f"帳號裡沒有 {wanted} 的端點。目前有：\n{have}\n"
            f"要用這個模型，先建立按 token 計費的端點：\n  modal endpoint create --shared --model {wanted}"
        )
    if len(hits) > 1:
        names = "、".join(i["name"] for i in hits)
        sys.exit(f"{wanted} 有多個端點，請改用端點名稱指定：{names}")
    hit = hits[0]
    if hit["status"] != "live" or not hit["service_url"]:
        sys.exit(f"端點 {hit['name']} 目前狀態是 {hit['status']}，還不能呼叫")
    if not hit["service_url"].startswith("https://"):
        sys.exit(f"端點網址不是 https，不送出憑證：{hit['service_url']}")
    return hit


def request(url: str, token: str, body: dict | None = None, timeout: int = 600):
    """送出請求；429（超過同時請求數或 token 速率上限）與 503 會等待後重試。"""
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    data = json.dumps(body).encode() if body is not None else None
    for attempt in range(1, MAX_TRIES + 1):
        try:
            return urllib.request.urlopen(urllib.request.Request(url, data, headers), timeout=timeout)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode(errors="replace")[:500]
            if exc.code not in (429, 503) or attempt == MAX_TRIES:
                hint = "（請檢查 Proxy Token 是否正確、是否有這個 Environment 的權限）" if exc.code in (401, 403) else ""
                sys.exit(f"HTTP {exc.code}{hint}：{detail}")
            retry_after = exc.headers.get("Retry-After", "")
            wait = int(retry_after) if retry_after.isdigit() else 2**attempt
            log(f"HTTP {exc.code}，{wait} 秒後重試（{attempt}/{MAX_TRIES - 1}）")
            time.sleep(wait)
        except urllib.error.URLError as exc:
            sys.exit(f"連不上 {url}：{exc.reason}")


def served_model_name(endpoint: dict, token: str) -> str:
    """請求裡的 model 要填什麼，以端點自己的 /v1/models 回答為準。"""
    with request(endpoint["service_url"].rstrip("/") + "/v1/models", token, timeout=60) as resp:
        ids = [m["id"] for m in json.load(resp)["data"]]
    if len(ids) == 1:
        return ids[0]
    host = endpoint["service_url"].removeprefix("https://").rstrip("/")
    for candidate in (host, endpoint["name"], endpoint["repo_id"]):
        if candidate in ids:
            return candidate
    sys.exit(f"無法判斷端點 {endpoint['name']} 的模型名稱，/v1/models 回傳：{ids}")


def cmd_ask(args: argparse.Namespace) -> int:
    token_id, secret = os.environ.get("MODAL_PROXY_TOKEN_ID"), os.environ.get("MODAL_PROXY_TOKEN_SECRET")
    if not token_id or not secret:
        sys.exit("缺少環境變數 MODAL_PROXY_TOKEN_ID / MODAL_PROXY_TOKEN_SECRET，設定方式見 SKILL.md")
    token = f"{token_id}.{secret}"
    prompt = args.prompt
    if args.stdin:
        prompt += "\n\n" + sys.stdin.read()

    endpoint = find_endpoint(args.model)
    body = {
        "model": served_model_name(endpoint, token),
        "messages": [{"role": "user", "content": prompt}],
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if args.system:
        body["messages"].insert(0, {"role": "system", "content": args.system})
    if args.max_tokens:
        body["max_tokens"] = args.max_tokens

    log(f"使用 {endpoint['repo_id']}（端點 {endpoint['name']}，{endpoint['serving_mode']}）")
    got_text, finish, usage = False, None, None
    try:
        with request(endpoint["service_url"].rstrip("/") + "/v1/chat/completions", token, body) as resp:
            for raw in resp:
                line = raw.decode().strip()
                if not line.startswith("data:") or line == "data: [DONE]":
                    continue
                chunk = json.loads(line[5:])
                if "error" in chunk:
                    sys.exit(f"\n伺服器回傳錯誤：{chunk['error']}")
                usage = chunk.get("usage") or usage
                for choice in chunk.get("choices", []):
                    finish = choice.get("finish_reason") or finish
                    text = (choice.get("delta") or {}).get("content")
                    if text:
                        got_text = True
                        print(text, end="", flush=True)
    except (http.client.HTTPException, OSError) as exc:
        finish = None
        log(f"連線中斷：{exc!r}")
    if got_text:
        print()
    if usage:
        log(f"token 用量：輸入 {usage['prompt_tokens']}、輸出 {usage['completion_tokens']}")
    if finish == "length":
        log("輸出達到 token 上限被截斷（推理過程也算輸出 token），請調高或拿掉 --max-tokens")
    elif finish is None:
        log("回應沒有正常結束，內容可能不完整")
    return 0 if got_text and finish not in ("length", None) else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="挑選並呼叫 Modal 上的開源 LLM")
    sub = ap.add_subparsers(dest="command", required=True)

    p = sub.add_parser("models", help="列出可選的模型與價格（依輸出價格由低到高）")
    p.add_argument("--input", action="append", default=[], choices=["text", "image", "audio", "video"],
                   help="只列出能接受這種輸入的模型（可重複，需全部符合）")
    p.add_argument("--all", action="store_true", help="連同只能用專用 GPU 端點的模型")
    p.add_argument("--json", action="store_true", help="輸出 JSON")
    p.set_defaults(func=cmd_models)

    p = sub.add_parser("ask", help="問一個問題，答案印到 stdout")
    p.add_argument("--model", required=True, help="模型 ID（例如 zai-org/GLM-5.4）、端點名稱或端點 ID")
    p.add_argument("--system", help="system prompt")
    p.add_argument("--max-tokens", type=int, help="輸出 token 上限（含推理過程）")
    p.add_argument("--stdin", action="store_true", help="把 stdin 的內容接在問題後面")
    p.add_argument("prompt")
    p.set_defaults(func=cmd_ask)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
