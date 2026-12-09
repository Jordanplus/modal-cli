#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["modal>=1.7"]
# ///
"""在 Modal 雲端 CPU 容器（Sandbox）裡跑一條 shell 指令，跑完把指定產出抓回本機。

流程：建 image（可加 apt / pip 套件、上傳本機資料夾到 /work）→ 開一個指定核數與記憶體的
Sandbox → 在 /work 執行指令並即時印出輸出 → 把 --fetch 指定的路徑打包下載到 --out
→ 關掉 Sandbox。結束碼 = 遠端指令的結束碼。

用法（在 repo 根目錄）：
    uv run .claude/skills/modal-cpu/scripts/run_cmd.py \
        --cpu 16 --memory 32768 --timeout 7200 \
        --src ./myproj --apt build-essential --pip numpy \
        --fetch build/report.txt --out .work/modal-out \
        -- 'make -j32 && ./run_tests.sh'
"""

from __future__ import annotations

import argparse
import contextlib
import io
import pathlib
import shlex
import sys
import tarfile

import modal
from modal.stream_type import StreamType

DEFAULT_IGNORE = [
    "**/.git",
    "**/.work",
    "**/.venv",
    "**/node_modules",
    "**/__pycache__",
    "**/*.pyc",
    "**/.DS_Store",
]
WORKDIR = "/work"


def log(msg: str) -> None:
    print(f"[modal-cpu] {msg}", file=sys.stderr, flush=True)


def build_image(args: argparse.Namespace) -> modal.Image:
    if args.image:
        image = modal.Image.from_registry(args.image)
    else:
        image = modal.Image.debian_slim(python_version=args.python)
    if args.apt:
        image = image.apt_install(*args.apt)
    if args.pip:
        image = image.uv_pip_install(*args.pip)
    image = image.workdir(WORKDIR)
    if args.src:
        src = pathlib.Path(args.src).expanduser().resolve()
        if not src.is_dir():
            sys.exit(f"--src 不是資料夾：{src}")
        # add_local_dir 預設在容器啟動時才掛上（不進 image 快取），所以必須放在最後一層。
        image = image.add_local_dir(src, WORKDIR, ignore=DEFAULT_IGNORE + args.ignore)
    return image


def fetch_outputs(sb: modal.Sandbox, paths: list[str], out_dir: pathlib.Path) -> bool:
    """把 /work 底下的 paths 打成 tar.gz 傳回本機解開。整包在記憶體裡，適合幾百 MB 以內。"""
    proc = sb.exec("tar", "czf", "-", "--", *paths, workdir=WORKDIR, text=False)
    data = proc.stdout.read()
    err = proc.stderr.read()
    rc = proc.wait()
    if rc != 0:
        log(f"打包產出失敗（tar 結束碼 {rc}）：{err.decode(errors='replace').strip()}")
        return False
    out_dir.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tf:
        tf.extractall(out_dir, filter="data")  # filter="data" 擋掉絕對路徑與 ../ 跳脫
    log(f"已下載 {', '.join(paths)} → {out_dir}（{len(data) / 1e6:.1f} MB 壓縮後）")
    return True


def main() -> int:
    ap = argparse.ArgumentParser(
        description="在 Modal 雲端 CPU 跑一條 shell 指令",
        usage="%(prog)s [選項] -- <指令>",
    )
    ap.add_argument("--cpu", type=float, default=2.0, help="保留的實體核數（1 核 = 2 vCPU），上限 64。預設 2")
    ap.add_argument(
        "--cpu-limit", type=float,
        help="CPU 硬上限（核）。預設 = --cpu，用量與費用可預期；Modal 原生預設是保留量 + 16 核，"
             "超出保留量的部分照實際用量計費",
    )
    ap.add_argument("--memory", type=int, default=4096, help="保留的記憶體 MiB，上限 336 GiB。預設 4096")
    ap.add_argument("--timeout", type=int, default=3600, help="整個 Sandbox 的存活上限（秒），最多 86400。預設 3600")
    ap.add_argument("--src", help="上傳到容器 /work 的本機資料夾")
    ap.add_argument("--ignore", action="append", default=[], help="上傳時額外排除的 glob（可重複）")
    ap.add_argument("--apt", action="append", default=[], help="要裝的 apt 套件（可重複）")
    ap.add_argument("--pip", action="append", default=[], help="要裝的 pip 套件（可重複）")
    ap.add_argument("--image", help="改用 registry image，例如 ubuntu:24.04（需含 bash、tar）")
    ap.add_argument("--python", default="3.12", help="debian_slim 的 Python 版本。預設 3.12")
    ap.add_argument("--fetch", action="append", default=[], help="跑完要抓回來的路徑（相對 /work，可重複）")
    ap.add_argument("--out", default=".work/modal-out", help="抓回來的東西放哪。預設 .work/modal-out")
    ap.add_argument("--app-name", default="modal-cpu-run", help="Modal 上歸屬的 App 名稱")
    ap.add_argument("cmd", nargs=argparse.REMAINDER, help="要在 /work 執行的指令（放在 -- 之後）")
    args = ap.parse_args()

    cmd = args.cmd[1:] if args.cmd[:1] == ["--"] else args.cmd
    if not cmd:
        ap.error("缺少要執行的指令，請放在 -- 之後")
    # 只給一個參數就當成完整 shell 指令列（可含 && | 等）；多個參數則逐一加引號。
    shell_line = cmd[0] if len(cmd) == 1 else shlex.join(cmd)

    image = build_image(args)
    app = modal.App.lookup(args.app_name, create_if_missing=True)

    cpu_limit = args.cpu_limit if args.cpu_limit is not None else args.cpu
    if cpu_limit < args.cpu:
        ap.error("--cpu-limit 不能小於 --cpu")
    log(
        f"建立 Sandbox：cpu={args.cpu} 核（上限 {cpu_limit}）、memory={args.memory} MiB、"
        f"timeout={args.timeout}s"
    )
    # 顯示 image 建置進度（導到 stderr，stdout 只留指令輸出）；建好的 image 會被快取，第二次起很快
    with contextlib.redirect_stdout(sys.stderr), modal.enable_output():
        sb = modal.Sandbox.create(
            app=app,
            image=image,
            cpu=(args.cpu, cpu_limit),
            memory=args.memory,
            timeout=args.timeout,
            workdir=WORKDIR,
        )
    log(f"Sandbox {sb.object_id} 已啟動，執行：{shell_line}")

    rc = 1
    try:
        proc = sb.exec(
            "bash", "-c", shell_line,
            workdir=WORKDIR,
            stdout=StreamType.STDOUT,
            stderr=StreamType.STDOUT,
        )
        rc = proc.wait()
        log(f"指令結束，結束碼 {rc}")
        if args.fetch and not fetch_outputs(sb, args.fetch, pathlib.Path(args.out)):
            rc = rc or 1
    finally:
        sb.terminate()  # Ctrl-C 也會走到這裡；但 kill -9 不會，見 SKILL.md「收尾」
        log(f"Sandbox {sb.object_id} 已關閉")
    return rc


if __name__ == "__main__":
    sys.exit(main())
