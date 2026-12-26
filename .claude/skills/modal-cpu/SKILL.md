---
name: modal-cpu
description: "用 Modal 雲端 CPU 跑本機跑不動或太慢的工作：把一條 shell 指令連同本機資料夾送到 N 核的雲端容器執行並抓回產出（scripts/run_cmd.py），或把一批互不相依的工作（參數掃描、一批 regression test、批次處理檔案）用 .map() 平行分給很多容器（templates/fanout_template.py）。Use when the task needs cloud CPU, many cores, lots of RAM, a long batch job, or parallel fan-out, or mentions Modal / `modal run` / 雲端 CPU / 雲端跑 / 本機跑不動. GPU 工作改用官方 `modal` skill 或 `colab` skill。"
---

# Modal 雲端 CPU

Modal 是按秒計費的無伺服器運算平台：程式碼寫成 Python，`modal run` 時才在雲端開容器，跑完自動回收。
本 skill 只處理 **CPU** 工作；API 細節與最新文件看官方 skill `.claude/skills/modal/`。它不進 git，不存在時在 repo 根目錄跑 `modal skills install --claude -y` 安裝。

## 1. 先確認環境（每個 session 第一次用時）

```bash
modal --version          # 應 ≥ 1.7.1；太舊：uv tool upgrade modal；沒有：uv tool install --python 3.12 modal
modal token info         # 確認已登入；失敗代表還沒認證
```

- **認證要人在瀏覽器點同意**，agent 不能代做：請使用者在提示列輸入 `! modal setup`（或 `! modal token new`）。
  token 存在 `~/.modal.toml`，**不要讀它、不要印出來**。
- 不要用互動式 TTY 跑 `modal` 指令；`modal shell`（不加 `-c`）是給人用的互動 shell，agent 不要開。

## 2. 選哪條路

| 情境 | 用什麼 |
|---|---|
| 一條現成指令（`make`、模擬、`python train.py`、跑測試）要更多核／記憶體 | `scripts/run_cmd.py` |
| 很多件獨立工作要同時跑（掃 100 組參數、500 支 test 各自跑） | 複製 `templates/fanout_template.py` 改 |
| 只想在雲端容器裡跑一行看看環境 | `modal shell --cpu 4 --memory 8192 -c 'nproc'`（此時 `nproc` 會顯示 20 = 4 + 預設多給的 16） |
| 需要 GPU | 不是這個 skill：官方 `modal` skill 或 `colab` skill |
| 幾秒到一兩分鐘就跑完的小事 | 直接本機跑，容器啟動與上傳的成本不划算 |

### 2a. `run_cmd.py`：一條指令丟上雲端

腳本用 PEP 723 標頭宣告依賴，`uv run` 會自動處理，不用另外建 venv：

```bash
S=.claude/skills/modal-cpu/scripts/run_cmd.py
uv run $S --cpu 2 -- 'nproc && uname -sm'                       # 最小測試（debian_slim 沒有 free）
uv run $S --cpu 16 --memory 32768 --timeout 7200 \
    --src ./proj --apt build-essential --pip numpy \
    --fetch build/report.txt --fetch logs --out .work/modal-out \
    -- 'make -j32 && ./run_tests.sh'
```

- `--src` 上傳到容器 `/work`，指令就在 `/work` 執行。預設排除 `.git`、`.work`、`.venv`、`node_modules`、`__pycache__`；其他大東西用 `--ignore 'data/raw/**'` 排除。
- `--fetch` 的路徑相對於 `/work`，打包成 tar.gz 回傳並解到 `--out`（預設 `.work/modal-out`）。整包在記憶體裡，**幾百 MB 以上改用 Volume**（見第 4 節）。
- 結束碼就是遠端指令的結束碼。`[modal-cpu] ...` 狀態訊息與 image 建置進度走 stderr；遠端指令的 stdout **和 stderr 都合併**到本機 stdout。
- **CPU 上限預設鎖在 `--cpu`**（Modal 原生預設是保留量 + 16 核，多用的照用量計費，`make -j$(nproc)` 會不知不覺吃滿）。要允許爆發用 `--cpu-limit 8`。
- 平行數抓 **`--cpu` 的 2 倍**：1 實體核 = 2 vCPU，實測 `--cpu 2` 時 `nproc` 顯示 2，但 8 個忙碌程序實際同時跑約 3.9 個（2026-12-09 實測）。例：`--cpu 8 -- 'make -j16'`。
- 需要特定工具鏈時用 `--image` 換底（例 `--image ubuntu:24.04 --apt verilator`），image 裡要有 `bash` 和 `tar`。
- 容器內 `/proc/meminfo` 的 `MemTotal` 是整台主機的記憶體（實測數百 GiB），不是 `--memory` 保留量。
- image 建好會被 Modal 快取，同樣的 `--apt/--pip/--image` 組合第二次起幾秒就開好。

### 2b. `fanout_template.py`：平行展開

```bash
cp .claude/skills/modal-cpu/templates/fanout_template.py <專案>/my_sweep.py
# 改 work()（單件工作）與 main()（要分派哪些工作）
modal run <專案>/my_sweep.py --n 100 --out .work/sweep/results.jsonl
```

- `@app.function(...)` 上的 `cpu/memory/timeout` 是**每一件**工作的資源。範本寫 `cpu=1.0` 時容器內 `os.cpu_count()` 會是 17（保留量 + 16 的預設上限）；要鎖住用量就寫 `cpu=(1.0, 1.0)`。
- 每件只要幾毫秒的工作，Modal 會重複使用同一個暖好的容器依序處理（實測 8 件 → 1 個容器）；每件需要數秒以上才會真的展開（實測 8 件各睡 15 秒 → 8 個容器、總耗時 30 秒）。太細碎的工作先在 `work()` 裡批次合併。
- `work.map(items, return_exceptions=True)`：單件失敗不會讓整批中斷；範本會把失敗的件數列出並讓結束碼為 1。
- `max_containers` 限制同時開幾個容器，避免一次燒太多錢；Modal 單一 Function 的硬上限是 4,000 個同時容器，帳號方案另有上限（https://modal.com/docs/guide/scale）。
- 需要讀本機檔案：`image.add_local_dir(本機路徑, "/data")`；需要本機的 Python 模組：`image.add_local_python_source("模組名")`。

## 3. 資源怎麼開（出處：https://modal.com/docs/guide/resources 、 https://modal.com/docs/guide/timeouts ）

- `cpu` 的單位是**實體核**，1 核 = 2 vCPU。最少 0.125 核、最多 64 核；`memory` 單位 MiB，最少 128 MiB、最多 336 GiB。超過上限會直接報 `InvalidError`。
- **計費以「保留量」與「實際用量」較高者算**：開太大就算沒用也照付。先用小規模跑一次，看實際用量再調。
- CPU 預設可以超出保留量用到「保留量 + 16 核」；要硬上限就寫 `cpu=(保留, 上限)`。記憶體同理 `memory=(保留, 上限)`，超過上限會被 OOM kill。
- `timeout` 預設只有 **300 秒**，超過就丟 `FunctionTimeoutError`，最多可設 24 小時。**跑超過 5 分鐘的工作一定要設**。`timeout` 只算執行時間，不含排隊與啟動。
- 暫存磁碟預設上限 512 GiB；容器結束就消失，要留的東西抓回本機或寫進 Volume。
- 價格**不要背也不要寫死**，要用時查：`modal billing rates`；本月已花：`modal billing summary`。

## 4. 大檔案與跨次保存：Volume

```bash
modal volume create my-data
modal volume put my-data ./big_input /input        # 上傳
modal volume get my-data /results ./.work/results  # 下載（1.7.0 有檔案互相覆蓋的 bug，要 ≥ 1.7.1）
modal volume ls my-data /
```

程式內掛載：`@app.function(volumes={"/vol": modal.Volume.from_name("my-data")})`；寫完要 `vol.commit()` 才保證其他容器看得到（細節查官方 skill 的 Volume 文件）。

## 5. 長工作

- 用 Claude Code 的 Bash `run_in_background` 跑 `run_cmd.py` 或 `modal run`，不要前景卡住對話。
- `modal run --detach`：本機斷線 App 也不會停。但 `local_entrypoint`（`main()`）本身在本機跑，本機斷了就收不到回傳值；要結果的話讓 `work()` 寫到 Volume。
- 看進度與日誌：`modal app list`、`modal app logs <app-id>`、`modal container list`。

## 6. 收尾（每次用完都要做）

```bash
modal container list --json   # 應該是空的 []；有東西就是殘留
modal app list --json         # 不該有 state 為 running 的 ephemeral app
```

- `modal-cpu-run` 這個 App 會一直顯示 `deployed`、0 個 task：那是 `run_cmd.py` 用 `App.lookup(create_if_missing=True)` 建的空殼，用來掛 Sandbox，不計費，**不要去 stop 它**。

- `run_cmd.py` 正常結束或 Ctrl-C 都會關掉 Sandbox；但若被 `kill -9` 或機器當掉，Sandbox 會一路跑到 `--timeout` 才停並持續計費。發現殘留：`modal container stop <container-id>`。
- 要停整個 App：`modal app stop <app-id>`。

## 7. 常見錯誤

| 現象 | 原因／處理 |
|---|---|
| `modal run` 結束時噴 `Task was destroyed but it is pending!` | `.map()` 的結果串流沒讀完就被丟掉（例如 `zip(items, f.map(...))`，`items` 先耗盡）。先 `list(f.map(...))` 再處理 |
| `Token missing` / `AuthError` | 還沒認證，請使用者跑 `! modal setup` |
| `FunctionTimeoutError` | 沒設或設太小的 `timeout`（預設 300 秒） |
| 容器被殺、exit 137 | 記憶體超過上限（OOM），加大 `memory` |
| `ModuleNotFoundError`（遠端） | image 沒裝該套件：`.uv_pip_install(...)`；本機模組用 `.add_local_python_source(...)` |
| 第一次啟動很慢 | 在建 image，之後會快取；改了 apt/pip 清單才會重建 |
| `add_local_dir` 上傳很久 | 資料夾太大，用 `ignore=`／`--ignore` 排除，或預先放進 Volume |
| image 層順序錯誤的報錯 | `add_local_dir`／`add_local_python_source` 必須是 image 的最後幾步，之後不能再 `apt_install`／`pip_install` |
