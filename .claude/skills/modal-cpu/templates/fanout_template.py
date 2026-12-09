"""Modal 平行展開範本：把 N 個彼此獨立的工作分給 N 個雲端 CPU 容器同時跑，結果收回本機。

適用：參數掃描、一批 regression test、一批檔案各自處理……每一件工作互不相依。
複製這個檔案到你的專案再改 `work()` 與 `main()`；不要直接改範本本身。

執行（任何位置）：
    modal run fanout_template.py                    # 預設 8 件
    modal run fanout_template.py --n 100 --out .work/fanout/results.jsonl
長工作（本機斷線也繼續跑）：
    modal run --detach fanout_template.py --n 1000
    # 注意：--detach 時 main() 仍在本機執行，本機一斷就收不到結果；
    #       結果要留在雲端的話，在 work() 裡寫到 modal.Volume。
"""

import json
import pathlib

import modal

app = modal.App("modal-cpu-fanout")

# 容器 image：需要的套件在這裡加，例如 .uv_pip_install("numpy", "pandas") 或 .apt_install("verilator")
image = modal.Image.debian_slim(python_version="3.12")


@app.function(
    image=image,
    cpu=1.0,          # 每件工作保留的實體核數（1 核 = 2 vCPU）；計費以「保留量」與「實際用量」較高者算
    memory=2048,      # 每件工作保留的記憶體（MiB）；超過上限會被 OOM kill
    timeout=600,      # 單件工作上限（秒）；預設只有 300，最多 86400
    retries=1,        # 失敗自動重試次數
    max_containers=50,  # 同時最多幾個容器，防止一次開太多
)
def work(item: int) -> dict:
    """單件工作。這裡放實際計算；回傳值要能被 pickle。"""
    import os

    # 範例：CPU 密集的小計算
    total = sum(i * i for i in range(item * 100_000))
    return {
        "item": item,
        "result": total,
        "container": os.environ.get("MODAL_TASK_ID", "?"),  # 每個容器一個 task ID
        "cpu_count": os.cpu_count(),
    }


@app.local_entrypoint()
def main(n: int = 8, out: str = ".work/fanout/results.jsonl"):
    """在本機執行：把工作分派出去、收結果、寫成 JSONL。"""
    items = list(range(n))
    ok, failed = [], []
    # return_exceptions=True：某件失敗不會讓整批中斷，失敗的那件會以例外物件回傳。
    # 先用 list() 把結果串流讀完再配對；直接 zip(items, work.map(...)) 會讓串流沒讀完就被丟掉。
    results = list(work.map(items, return_exceptions=True))
    for item, res in zip(items, results):
        if isinstance(res, BaseException):
            failed.append({"item": item, "error": repr(res)})
        else:
            ok.append(res)

    out_path = pathlib.Path(out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w") as f:
        for row in ok + failed:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    containers = {r["container"] for r in ok}
    print(f"完成 {len(ok)}/{n} 件，失敗 {len(failed)} 件，用了 {len(containers)} 個容器 → {out_path}")
    if failed:
        raise SystemExit(1)
