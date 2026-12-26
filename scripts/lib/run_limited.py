#!/usr/bin/env python3
"""执行单个光栅化步骤；超时后终止其子进程，有限重试，失败记录供本轮跳过。"""
import argparse
import os
from pathlib import Path
import signal
import subprocess
import sys
import time


def fail(message, destination=None):
    if destination is not None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(message + "\n", encoding="utf-8")
    print(message, file=sys.stderr)
    raise SystemExit(1)


def check(value, minimum, maximum, label):
    if not minimum <= value <= maximum:
        raise ValueError(f"{label} 必须在 {minimum}..{maximum} 之间")


def kill_group(process):
    # 独立进程组会一并停止 rsvg 派生的子进程；超时返回本图失败结果并由调用端继续下一项。
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--timeout", type=int, required=True)
    p.add_argument("--attempts", type=int, required=True)
    p.add_argument("--label", required=True)
    p.add_argument("--stderr", type=Path)
    p.add_argument("arguments", nargs=argparse.REMAINDER)
    a = p.parse_args()
    command = a.arguments[1:] if a.arguments[:1] == ["--"] else a.arguments
    if not command:
        fail("缺少要执行的命令", a.stderr)
    try:
        check(a.timeout, 1, 3600, "超时")
        check(a.attempts, 1, 10, "重试次数")
    except ValueError as exc:
        fail(str(exc), a.stderr)
    messages = []
    for attempt in range(1, a.attempts + 1):
        try:
            if a.stderr is not None:
                a.stderr.parent.mkdir(parents=True, exist_ok=True)
            with open(a.stderr if a.stderr else os.devnull, "wb") as log:
                start = time.monotonic()
                process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stderr=log, start_new_session=True)
                try:
                    rc = process.wait(timeout=a.timeout)
                except subprocess.TimeoutExpired:
                    kill_group(process)
                    msg = f'{a.label}：在 {a.timeout} 秒内未完成，已终止该进程（第 {attempt}/{a.attempts} 次）'
                    print(msg, file=sys.stderr, flush=True)
                    messages.append(msg)
                    continue
                except BaseException:
                    kill_group(process)
                    raise
            if rc == 0:
                if messages:
                    print(f'{a.label}：重试后成功。', flush=True)
                return
            msg = f'{a.label}：渲染器退出状态 {rc}（第 {attempt}/{a.attempts} 次）'
            print(msg, file=sys.stderr, flush=True)
            messages.append(msg)
        except OSError as exc:
            messages.append(f'{a.label}：无法启动 {command[0]}：{exc}')
            print(messages[-1], file=sys.stderr, flush=True)
    fail('\n'.join(messages), a.stderr)


if __name__ == '__main__':
    main()
