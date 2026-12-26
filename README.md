# modal-cli

用 [Modal](https://modal.com) 的雲端 CPU 跑本機跑不動或跑太慢的工作，並包裝成 [Claude Code](https://claude.com/claude-code) skill，讓 Claude 在對話中直接把工作丟上雲端執行。另外也能挑選並呼叫 Modal 上的開源 LLM。

- **一條指令丟上雲端**：把本機資料夾上傳到指定核數與記憶體的雲端容器，執行任意 shell 指令，即時看輸出，跑完把產出抓回本機。用法就像「換一台 64 核的機器跑 `make`」。
- **一批工作同時跑**：參數掃描、一批 regression test、批次處理檔案這類彼此獨立的工作，分給很多容器同時跑，結果收回成一個 JSONL 檔。
- **挑 LLM 來用**：列出 Modal 上可選的開源模型與即時價格，選一個直接問。
- **按秒計費、跑完就關**：容器只在執行時存在。腳本預設把 CPU 用量鎖在你指定的核數，費用可以預期。

> 自己寫 GPU 程式不在本專案範圍內，請參考 Modal 官方 skill（見[安裝](#安裝)）。

---

## 目錄

- [運作方式](#運作方式)
- [前置需求](#前置需求)
- [安裝](#安裝)
- [快速開始](#快速開始)
- [用法一：`run_cmd.py` 一條指令丟上雲端](#用法一run_cmdpy-一條指令丟上雲端)
- [用法二：`fanout_template.py` 一批工作同時跑](#用法二fanout_templatepy-一批工作同時跑)
- [用法三：`llm.py` 挑選並呼叫 LLM](#用法三llmpy-挑選並呼叫-llm)
- [在 Claude Code 裡使用](#在-claude-code-裡使用)
- [資源、上限與計費](#資源上限與計費)
- [大檔案：Modal Volume](#大檔案modal-volume)
- [長時間工作](#長時間工作)
- [用完的收尾檢查](#用完的收尾檢查)
- [常見問題](#常見問題)
- [實測紀錄](#實測紀錄)
- [專案結構](#專案結構)

---

## 運作方式

Modal 是無伺服器（serverless）運算平台：不用自己開機器、裝系統。你用 Python 描述「要什麼環境、多少資源、跑什麼」，Modal 在雲端開容器執行，結束後自動回收，只收實際執行的秒數。

本專案提供兩種包裝：

```
用法一  run_cmd.py（適合：一條現成的指令要更多資源）

  本機資料夾 ──上傳──▶ ┌─ Modal Sandbox（N 核 / M MiB）─┐
                        │  /work 底下執行 bash 指令       │ ──即時輸出──▶ 本機終端機
  本機 .work/modal-out ◀─打包下載── │  --fetch 指定的產出   │
                        └─────────── 跑完自動關閉 ────────┘

用法二  fanout_template.py（適合：很多件互不相依的工作）

  本機 main() ──分派 item 0..N──▶ 容器 1、容器 2 … 容器 K（同時跑 work()）
  本機 results.jsonl ◀──收集每件的回傳值或錯誤──
```

- 用法一用的是 Modal **Sandbox**：一個可以下任意指令的雲端容器，不必把程式改寫成 Python。
- 用法二用的是 Modal **Function** 加 `.map()`：同一個 Python 函式套到每個輸入上，由 Modal 自動決定開幾個容器。

## 前置需求

| 項目 | 說明 |
|---|---|
| Modal 帳號 | 到 [modal.com](https://modal.com) 註冊。目前方案與每月免費額度以[官方價目頁](https://modal.com/pricing)為準 |
| [`uv`](https://docs.astral.sh/uv/) | 用來安裝 Modal CLI，以及直接執行 `run_cmd.py`（腳本內已宣告依賴） |
| Python | 由 `uv` 自動準備，不用手動安裝；Modal CLI 建議用 3.12 |
| Claude Code（選用） | 想讓 Claude 自動使用時才需要 |

本專案在 macOS（Apple Silicon）、Modal client 1.7.1 上測試過。

## 安裝

```bash
# 1. 取得專案
git clone https://github.com/Jordanplus/modal-cli.git
cd modal-cli

# 2. 安裝 Modal CLI（裝在 ~/.local/bin/modal）
uv tool install --python 3.12 modal
modal --version            # 應顯示 1.7.1 以上；太舊就 uv tool upgrade modal

# 3. 登入 Modal（會開瀏覽器，按同意即可；token 存在 ~/.modal.toml）
modal setup
modal token info           # 確認登入成功

# 4.（選用，建議）安裝 Modal 官方 skill：完整 API 說明與離線文件
modal skills install --claude -y
```

第 4 步會在 `.claude/skills/modal/` 安裝 Modal 官方維護的 skill，內含約 2 MB 離線文件。這個資料夾**沒有放進 git**，原因有二：

1. 它是 Modal 的文件，不是本專案的內容。
2. 它的版本必須跟本機 `modal --version` 一致，升級 Modal 後要跑 `modal skills update --claude -y` 同步更新。

> ⚠️ `~/.modal.toml` 是你的登入憑證，不要放進任何 repo，也不要貼給別人。

## 快速開始

先確認一切正常，再跑一個 2 核的最小測試：

```bash
uv run .claude/skills/modal-cpu/scripts/run_cmd.py --cpu 2 -- 'nproc && uname -sm'
```

第一次使用某種 image 設定時要先建 image，依安裝的套件多寡會多花幾秒到幾十秒；之後相同設定只要幾秒就能開好容器。輸出會像這樣：

```
[modal-cpu] 建立 Sandbox：cpu=2.0 核（上限 2.0）、memory=4096 MiB、timeout=3600s
[modal-cpu] Sandbox sb-xxxxxxxx 已啟動，執行：nproc && uname -sm
2
Linux x86_64
[modal-cpu] 指令結束，結束碼 0
[modal-cpu] Sandbox sb-xxxxxxxx 已關閉
```

> 預設的 Debian slim image 很精簡，例如沒有 `free` 指令；需要的工具用 `--apt` 安裝。

## 用法一：`run_cmd.py` 一條指令丟上雲端

### 基本範例

```bash
S=.claude/skills/modal-cpu/scripts/run_cmd.py

# 上傳 ./proj，用 16 核 32 GiB 編譯並跑測試，最多 2 小時，跑完抓回報告與 logs 資料夾
uv run $S --cpu 16 --memory 32768 --timeout 7200 \
    --src ./proj \
    --apt build-essential --pip numpy \
    --fetch build/report.txt --fetch logs \
    --out .work/modal-out \
    -- 'make -j32 && ./run_tests.sh'
```

指令放在 `--` 之後：

- **只給一個字串**時，視為完整的 shell 指令列，可以用 `&&`、`|`、`;`、重導向。記得用單引號包起來，避免被本機 shell 先展開。
- **給多個參數**時，會逐一加引號後組成指令，例如 `-- python3 train.py --lr 0.01`。

### 全部參數

| 參數 | 預設 | 說明 |
|---|---|---|
| `--cpu` | `2` | 保留的**實體核**數，1 核 = 2 vCPU。範圍 0.125 ~ 64 |
| `--cpu-limit` | 同 `--cpu` | CPU 硬上限。預設鎖死在 `--cpu`，避免多用多付；想讓工作在有空閒時多用一點，可以設更高，例如 `--cpu 4 --cpu-limit 16` |
| `--memory` | `4096` | 保留的記憶體（MiB）。範圍 128 MiB ~ 336 GiB |
| `--timeout` | `3600` | 容器最長存活秒數，到時間就強制關閉。最多 `86400`（24 小時） |
| `--src` | 無 | 上傳到容器 `/work` 的本機資料夾，指令在 `/work` 執行 |
| `--ignore` | 無 | 上傳時額外排除的 glob，可重複。已預設排除 `.git`、`.work`、`.venv`、`node_modules`、`__pycache__`、`*.pyc`、`.DS_Store` |
| `--apt` | 無 | 要安裝的 apt 套件，可重複 |
| `--pip` | 無 | 要安裝的 pip 套件，可重複（用 `uv pip` 安裝，速度快） |
| `--image` | Debian slim | 改用其他 container image，例如 `ubuntu:24.04`。image 內必須有 `bash` 與 `tar` |
| `--python` | `3.12` | Debian slim image 的 Python 版本 |
| `--fetch` | 無 | 跑完要抓回本機的路徑，相對於 `/work`，可重複；檔案或資料夾都可以 |
| `--out` | `.work/modal-out` | 抓回來的檔案放在哪裡，會保留原本的相對路徑 |
| `--app-name` | `modal-cpu-run` | 在 Modal 後台歸在哪個 App 名下 |

### 輸出與結束碼

- **結束碼** = 遠端指令的結束碼。可以直接放進 CI 或 shell script 判斷成敗。如果 `--fetch` 失敗，而指令本身成功，結束碼為 1。
- **stdout**：遠端指令的 stdout **和** stderr，兩者合併成一條串流。
- **stderr**：`[modal-cpu] …` 狀態訊息與 image 建置進度。
- 所以 `run_cmd.py ... > result.txt` 只會收到指令本身的輸出，不會混入狀態訊息。

### 平行數怎麼設

1 實體核 = 2 vCPU，所以程式的平行數（`make -j`、`pytest -n`、thread 數）可以設成 `--cpu` 的 **2 倍**：

```bash
uv run $S --cpu 8 --src ./proj -- 'make -j16'
```

容器內的 `nproc` 會顯示 `--cpu` 的值（例如 8），**不是** 16。所以 `make -j$(nproc)` 只會用到一半的能力。

另外，容器內 `/proc/meminfo` 的 `MemTotal` 是整台主機的記憶體（實測數百 GiB），不是你用 `--memory` 保留的量。程式不要依它決定要用多少記憶體。

### 換 image：需要特定工具鏈時

```bash
# 用 Ubuntu 24.04 加裝 verilator 跑模擬
uv run $S --image ubuntu:24.04 --apt verilator --apt make --cpu 8 \
    --src ./rtl --fetch sim_out -- 'make sim -j16'
```

image 建好後會被 Modal 快取。`--image`、`--apt`、`--pip` 的組合不變，下次就不必重建。

## 用法二：`fanout_template.py` 一批工作同時跑

### 步驟

```bash
# 1. 複製範本到你的專案（不要直接改範本本身）
cp .claude/skills/modal-cpu/templates/fanout_template.py my_sweep.py

# 2. 修改 my_sweep.py：
#    - image：加上需要的套件，例如 .uv_pip_install("numpy")
#    - @app.function(...)：每件工作的 cpu / memory / timeout
#    - work(item)：單件工作的內容
#    - main()：要分派哪些 item

# 3. 執行（--n、--out 是 main() 的參數，Modal 會自動轉成命令列選項）
modal run my_sweep.py --n 100 --out .work/sweep/results.jsonl
```

### 範本的設計

```python
@app.function(
    image=image,
    cpu=1.0,            # 每件工作保留的核數
    memory=2048,        # 每件工作保留的記憶體（MiB）
    timeout=600,        # 單件上限；Modal 預設只有 300 秒
    retries=1,          # 失敗自動重試一次
    max_containers=50,  # 同時最多 50 個容器，防止一次開太多
)
def work(item: int) -> dict: ...
```

- **單件失敗不拖垮整批**：範本用 `work.map(items, return_exceptions=True)`。失敗的那件會以 `{"item": 3, "error": "ValueError(...)"}` 寫進結果檔，其他照常完成。只要有任何一件失敗，`modal run` 的結束碼就是 1。
- **結果檔**：每件一行 JSON，成功的在前、失敗的在後。每筆都帶有 `container` 欄位（Modal 的 task ID），可以看出哪幾件在同一個容器跑。
- **鎖住 CPU 用量**：範本的 `cpu=1.0` 只是保留量，容器內實際可以用到 17 核（保留量 + 16）。若要費用可預期，改成 `cpu=(1.0, 1.0)`。

### 什麼時候真的會平行

Modal 依工作量自動決定開幾個容器：

- 每件**幾毫秒**就做完：Modal 會用同一個已經開好的容器依序處理。實測 8 件 → 1 個容器。
- 每件**數秒以上**：才會開很多容器同時跑。實測 8 件各 15 秒 → 8 個容器，總耗時 30 秒。

工作太細碎時，先在 `work()` 裡把多件合併成一批處理，例如每件處理 1,000 筆資料，而不是 1 筆。

### 用到本機的檔案或模組

```python
image = (
    modal.Image.debian_slim(python_version="3.12")
    .uv_pip_install("numpy")
    .add_local_dir("./data", "/data")        # 本機資料夾 → 容器 /data
    .add_local_python_source("my_package")   # 本機 Python 套件，讓 work() 能 import
)
```

`add_local_*` 必須放在 image 定義的**最後**，後面不能再接 `apt_install` 或 `pip_install`。

## 用法三：`llm.py` 挑選並呼叫 LLM

```bash
L=.claude/skills/modal-llm/scripts/llm.py
uv run $L models                  # 按 token 計費的模型與價格，輸出價格由低到高
uv run $L models --input image    # 只看能讀圖的
uv run $L models --all            # 連同只能用專用 GPU 端點的模型
```

清單來自 `modal endpoint library`，價格來自 Modal 官網各模型頁，每次執行都即時抓取。

要呼叫模型，先在自己的終端機做一次設定：

```bash
# 1. 建立呼叫用的 Proxy Token（secret 只顯示一次，不要貼進對話或 repo）
modal workspace proxy-tokens create --name modal-llm
export MODAL_PROXY_TOKEN_ID=wk-...
export MODAL_PROXY_TOKEN_SECRET=ws-...

# 2. 建立選好的模型的端點（按 token 計費，閒置不收費）
modal endpoint create --shared --model zai-org/GLM-5.4

# 3. 發問
uv run $L ask --model zai-org/GLM-5.4 '用一句話解釋 FIFO'
git diff | uv run $L ask --model zai-org/GLM-5.4 --stdin '找出這份 diff 的 bug'
```

> ⚠️ Modal 方案附贈的額度[不能用在按 token 計費的模型](https://modal.com/docs/guide/model-api-pricing)，會實際付費。

## 在 Claude Code 裡使用

在本專案目錄啟動 Claude Code，`modal-cpu` 與 `modal-llm` skill 會自動載入。直接用自然語言描述需求即可，例如：

- 「把 `./proj` 丟到雲端用 16 核跑 `make test`，把 `logs/` 抓回來」
- 「這 200 組參數各自跑一次模擬，用 Modal 平行跑」
- 「本機跑這個太慢了，改用雲端 CPU」
- 「Modal 上有哪些能讀圖的模型？列出價格」

skill 裡規定了 Claude 要遵守的事項，包括：

- 先確認 Modal 已登入。沒登入時，請你在提示列輸入 `! modal setup`（登入要人在瀏覽器操作，Claude 無法代做）。
- 長時間工作改在背景執行。
- 用完要確認雲端沒有殘留容器。

**在其他專案也想用？** 把 skill 連結到全域 skill 目錄即可：

```bash
ln -s "$(pwd)/.claude/skills/modal-cpu" ~/.claude/skills/modal-cpu
```

連到全域後，`run_cmd.py` 的路徑要改用 `~/.claude/skills/modal-cpu/scripts/run_cmd.py`。

## 資源、上限與計費

以下取自 Modal 官方文件：[Resources](https://modal.com/docs/guide/resources)、[Timeouts](https://modal.com/docs/guide/timeouts)、[Scale](https://modal.com/docs/guide/scale)。

| 項目 | 數值 |
|---|---|
| CPU 單位 | 實體核，1 核 = 2 vCPU |
| CPU 範圍 | 0.125 ~ 64 核／容器 |
| 記憶體範圍 | 128 MiB ~ 336 GiB／容器 |
| 預設保留量 | 0.125 核、128 MiB |
| CPU 預設上限 | 保留量 + 16 核（`run_cmd.py` 已改為鎖在保留量） |
| 執行逾時 | 預設 300 秒，最多 24 小時；只算執行時間，不含排隊與啟動 |
| 暫存磁碟 | 預設上限 512 GiB，容器結束即消失 |
| 單一 Function 同時容器數 | 硬上限 4,000；帳號方案另有上限 |

**計費規則**：以「保留量」與「實際用量」**較高者**計費。

- 保留 16 核卻只用到 2 核，照 16 核收費。
- 保留 2 核卻爆發用到 10 核，照 10 核收費。

建議先用小規模跑一次看實際用量，再決定開多大。

**價格**：本專案刻意不寫死價格。要查當下價格與用量：

```bash
modal billing rates             # 目前各資源單價
modal billing summary           # 本月已花費
modal billing summary --for "last month"
```

## 大檔案：Modal Volume

`--fetch` 會把產出在記憶體中打包傳回，適合幾百 MB 以內的資料。更大的資料，或要在多次執行之間保留的資料，請用 Volume（Modal 上的持久儲存空間）：

```bash
modal volume create my-data
modal volume put my-data ./big_input /input           # 上傳
modal volume ls  my-data /
modal volume get my-data /results ./.work/results     # 下載
```

> Modal client 1.7.0 的 `volume get` 有 bug：下載資料夾時若本機目的地不存在，檔案會互相覆蓋。請用 1.7.1 以上。

在 Python 程式中掛載：

```python
vol = modal.Volume.from_name("my-data")

@app.function(volumes={"/vol": vol})
def work(item):
    ...
    vol.commit()   # 寫完要 commit，其他容器才保證看得到
```

## 長時間工作

- **逾時**：`run_cmd.py` 用 `--timeout`，範本用 `timeout=`。務必設成比預期執行時間更長，因為 Modal 預設只有 5 分鐘。
- **本機斷線也要繼續跑**：用 `modal run --detach my_sweep.py`。注意 `main()` 本身在本機執行，本機斷線就收不到回傳值；要保留結果，請在 `work()` 裡寫進 Volume。
- **看進度**：

  ```bash
  modal app list                 # 列出 App 與狀態
  modal app logs <app-id>        # 看日誌
  modal container list           # 正在跑的容器
  ```

## 用完的收尾檢查

```bash
modal container list --json    # 應為 []
modal app list --json          # 不應有 state 為 running 的 ephemeral App
```

- `run_cmd.py` 正常結束或按 Ctrl-C 都會自動關閉容器。但如果被 `kill -9`，或電腦當機、斷網，容器會一直跑到 `--timeout` 才停，期間持續計費。發現殘留時：

  ```bash
  modal container stop <container-id>
  modal app stop <app-id>
  ```

- `modal app list` 裡會一直看到 **`modal-cpu-run`**，狀態是 `deployed`、0 個 task。這是 `run_cmd.py` 用來掛容器的空殼 App，**不會計費，不需要關**。

## 常見問題

| 現象 | 原因與處理 |
|---|---|
| `Token missing`、`AuthError` | 還沒登入，執行 `modal setup` |
| `FunctionTimeoutError` | 沒設 `timeout` 或設太小（預設 300 秒） |
| 容器被殺、結束碼 137 | 記憶體用超過上限被系統強制結束（OOM），請加大 `--memory`／`memory=` |
| 遠端 `ModuleNotFoundError` | image 沒裝該套件：`--pip 套件名` 或 `.uv_pip_install(...)`；本機模組用 `.add_local_python_source(...)` |
| 第一次啟動很慢 | 正在建 image，之後會快取。改了 apt／pip 清單才會重建 |
| 上傳很久 | `--src` 資料夾太大，用 `--ignore` 排除不需要的部分，或先放進 Volume |
| 容器內 `nproc` 遠大於設定的核數 | 用的不是 `run_cmd.py`（例如 `modal shell --cpu 4` 會顯示 20），Modal 預設多給 16 核爆發空間，多用的照用量計費 |
| `make -j$(nproc)` 比預期慢 | `nproc` 顯示的是實體核數，平行數可以設到 2 倍，見[平行數怎麼設](#平行數怎麼設) |
| `modal run` 結束時出現 `Task was destroyed but it is pending!` | `.map()` 的結果沒有全部讀完，例如寫成 `zip(items, f.map(...))` 時 `items` 先用完。先 `list(f.map(...))` 再處理 |
| 打包產出失敗（`tar` 結束碼非 0） | `--fetch` 指定的路徑不存在，或 image 裡沒有 `tar` |

## 實測紀錄

2026-12-09，Modal client 1.7.0，macOS（Apple Silicon）：

| 測試 | 結果 |
|---|---|
| 快速開始範例 | ✅ `nproc` = 2 |
| 換 image：`--image ubuntu:24.04 --apt make` | ✅ GNU Make 4.3、Ubuntu 24.04.5，含建 image 共 19 秒 |
| 上傳資料夾 → 執行 → 抓回產出 | ✅ `.git` 正確排除，產出完整抓回 |
| 遠端結束碼傳回本機 | ✅ 遠端 `exit 3` → 本機結束碼 3 |
| stdout 只含指令輸出 | ✅ 狀態訊息與 image 建置進度都走 stderr |
| CPU 上限鎖定 | ✅ `--cpu 2`：8 個忙碌程序實際同時跑約 3.9 個（2 核 = 4 vCPU）；`--cpu 2 --cpu-limit 8`：約 7.8 個 |
| 平行展開 | ✅ 8 件各 15 秒 → 8 個容器，總耗時 30 秒 |
| 單件失敗 | ✅ 7 件成功、1 件錯誤寫入結果檔，結束碼 1 |
| 收尾 | ✅ 測試後 `modal container list` 為空 |

2026-12-26，Modal client 1.7.1：

| 測試 | 結果 |
|---|---|
| `run_cmd.py` 上傳 → 執行 → 抓回、結束碼傳回 | ✅ |
| `fanout_template.py --n 4` | ✅ 4 件成功 |
| `llm.py models` | ✅ 20 個按 token 計費的模型都查到價格，約 2 秒 |
| `llm.py ask` | ⚠️ 只用本機模擬伺服器測過（正常回應、429 重試、截斷、斷線、憑證錯誤），還沒呼叫過真的端點 |

## 專案結構

```
modal-cli/
├── README.md
├── .gitignore                       # 排除 .work/（暫存產出）與 .claude/skills/modal/（官方 skill）
└── .claude/skills/
    ├── modal-cpu/                   # 本專案的 skill
    │   ├── SKILL.md                 # 給 Claude 看的操作規範
    │   ├── scripts/run_cmd.py       # 用法一：一條指令丟上雲端
    │   └── templates/fanout_template.py  # 用法二：平行展開範本
    ├── modal-llm/                   # 本專案的 skill
    │   ├── SKILL.md
    │   └── scripts/llm.py           # 用法三：列出模型與價格、呼叫模型
    └── modal/                       # （不進 git）Modal 官方 skill，用 modal skills install --claude 安裝
```
