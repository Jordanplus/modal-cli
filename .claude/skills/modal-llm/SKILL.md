---
name: modal-llm
description: "挑選並呼叫 Modal 上的開源 LLM（GLM、Kimi、DeepSeek、Qwen、MiniMax、Muse Spark、Inkling 等）：列出目前可選的模型、輸入類型與即時價格（scripts/llm.py models），用選定的模型回答問題（scripts/llm.py ask），以及建立／關閉端點。Use when the user wants to list, compare, choose or call an LLM hosted on Modal, asks about Modal Model APIs / `modal endpoint` / shared or dedicated endpoints, 或說「Modal 有哪些模型可以選」「用 Modal 的 GLM 跑」. 自己寫推論服務或微調改用官方 `modal` skill；一般 CPU 工作用 `modal-cpu` skill。"
---

# Modal 上的 LLM

「端點」是帳號裡的一個模型服務網址，要先建立才能呼叫。分兩種：

| | 共用端點（`--shared`，官方稱 Model API） | 專用端點（不加 `--shared`，預設） |
|---|---|---|
| 計費 | 按 token，閒置不收費 | 按 GPU／CPU 執行時間，沒有請求時縮到零就不收費 |
| 機器 | Modal 管理 | 自己獨佔，第一次呼叫可能要等啟動 |
| 適合 | 絕大多數情況，**預設選這個** | 自己的微調權重、只有專用模式的模型 |

出處：https://modal.com/docs/guide/model-apis 、 https://modal.com/docs/guide/endpoints

## 1. 挑模型

```bash
L=.claude/skills/modal-llm/scripts/llm.py
uv run $L models                  # 按 token 計費的模型，輸出價格由低到高
uv run $L models --input image    # 能讀圖的（text / image / audio / video，可重複）
uv run $L models --all            # 連同只能用專用端點的
uv run $L models --json           # 給程式讀
```

- 清單與價格都是即時抓的，**不要憑記憶回答有哪些模型或多少錢，也不要寫死在文件裡**。
- 使用者沒指定模型時，列出兩三個候選與價格讓使用者選，不要自己決定。

## 2. 建立端點與憑證（會動到帳號，先取得使用者同意）

- **方案附贈的額度不能用在共用端點**（https://modal.com/docs/guide/model-api-pricing ），會實際付費。建立前要告訴使用者。
- 呼叫端點需要 **Proxy Token**（`wk-`／`ws-` 開頭，跟登入用的 `ak-`／`as-` token 不同）。secret 只在建立時顯示一次。
  **agent 不要代為建立**，也不要請使用者用 `!` 執行，兩者都會讓 secret 留在對話裡。請使用者在另一個終端機操作：

```bash
modal workspace proxy-tokens create --name modal-llm
export MODAL_PROXY_TOKEN_ID=wk-...
export MODAL_PROXY_TOKEN_SECRET=ws-...
claude        # 從設好環境變數的終端機啟動，腳本才讀得到
```

使用者同意後，建立選好的模型：

```bash
modal endpoint create --shared --model zai-org/GLM-5.4
modal endpoint list
```

## 3. 呼叫

```bash
uv run $L ask --model zai-org/GLM-5.4 '用一句話解釋 FIFO'
git diff | uv run $L ask --model zai-org/GLM-5.4 --stdin '找出這份 diff 的 bug'
```

- `--model` 可填模型 ID、端點名稱或端點 ID。帳號裡沒有對應端點時，腳本只會印出建立指令，不會自己建立。
- 答案走 stdout，狀態與 token 用量走 stderr。沒有答案、被截斷或中途斷線時結束碼為 1。
- 推理過程不會印出來，但會算進輸出 token；`--max-tokens` 設太小會只剩推理、沒有答案。
- 內容會送到使用者的 Modal 端點。要送公司或私有程式碼前先確認使用者同意。
- 寫程式串接時，端點相容 OpenAI 與 Anthropic API；接 Claude Code、Codex 等工具見 https://modal.com/docs/guide/endpoint-integrations 。

## 4. 收尾

共用端點閒置不收費，可以留著。專用端點不用時請關掉；**關閉是永久的**，要先問使用者：

```bash
modal endpoint stop <端點名稱>
modal billing summary             # 本月花費
```

## 5. 常見錯誤

| 現象 | 原因／處理 |
|---|---|
| `缺少環境變數 MODAL_PROXY_TOKEN_ID` | 還沒設 Proxy Token，或 Claude Code 不是從設好的終端機啟動 |
| HTTP 401／403 | Proxy Token 錯誤；有開權限控管（RBAC）的 workspace 要跑 `modal workspace proxy-tokens allow <token-id> <environment>` |
| HTTP 429 | 超過同時請求數或輸入 token 速率上限，腳本會自動等待重試；上限在 Modal 網站 Settings → Resource limits |
| 價格顯示 `?` | 官方模型頁讀不到或格式改了，改看 https://modal.com/docs/guide/model-api-pricing |
