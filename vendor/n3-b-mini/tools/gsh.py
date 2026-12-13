"""gsh.py — 通过 RNDIS 上的 4444 root shell 执行一条命令并取回输出。

用途
    ``run_rce.py --shell --send --yes`` 在 ``192.168.60.2:4444`` 起一个
    ``nc -e sh`` root shell；本脚本连上去跑一条命令，带总超时与唯一结束标记，
    把 stdout / 是否截断 / 命令返回码结构化返回。

文档
    ``09-核实与修改计划.md`` B-2；``06-速查命令.md``；``03-root-通道.md`` §1。
    典型：``python gsh.py --timeout 30 "id"``。

依赖
    仅标准库（socket / sys / time / uuid / argparse / re）。

行为约定
    * ``run(cmd, timeout=30.0) -> {"stdout": str, "truncated": bool, "rc": int}``
    * 结束标记用随机串 ``__EOC_<uuid4 hex>__``，不会与命令输出冲突；
      标记行同时带回 ``$?``（``rc``）。
    * CLI 只打印 stdout；超时截断时向 stderr 打一行 warn 并以退出码 2 结束。
    * 连不上 4444：打印可读错误（提示先跑 run_rce.py --shell），退出码 3。
    * 参数缺失：打印用法，退出码 64。
"""

from __future__ import annotations

import argparse
import os
import re
import socket
import sys
import time
import uuid

# 默认值与其它脚本共用一套环境变量（N3_HOST / N3_SHELL_PORT），换机器只改环境变量。
HOST = os.environ.get("N3_HOST", "192.168.60.2")
PORT = int(os.environ.get("N3_SHELL_PORT", "4444"))
CONNECT_TIMEOUT_MAX = 5.0


class ShellUnavailable(ConnectionError):
    """4444 root shell 没有监听 / 无法连接。"""


def run(cmd: str, timeout: float = 30.0) -> dict:
    """在 4444 shell 上执行 ``cmd``，返回结构化结果。

    Raises:
        ShellUnavailable: 连不上 4444（shell 未起、RNDIS 路由不通）。
        ValueError: timeout <= 0。
    """
    if timeout <= 0:
        raise ValueError("timeout must be > 0")

    token = "__EOC_%s__" % uuid.uuid4().hex
    marker = token.encode("ascii")
    # 标记行 = "<token> <rc>\n"。用整行正则而不是裸 marker，这样即使远端是
    # tty 把输入的命令行原样回显（回显行里是 "$?" 不是数字），也不会误判。
    marker_re = re.compile(re.escape(marker) + rb" (-?\d+)\r?\n")

    try:
        sock = socket.create_connection(
            (HOST, PORT), timeout=min(timeout, CONNECT_TIMEOUT_MAX)
        )
    except OSError as exc:
        raise ShellUnavailable(
            "%d shell 未监听，先跑 run_rce.py --shell（%s:%d 连接失败: %s）"
            % (PORT, HOST, PORT, exc)
        ) from exc

    buf = b""
    truncated = False
    try:
        # 先跑命令，再 echo 唯一标记与 $?：rc 是命令自身的退出码。
        payload = "%s\necho %s $?\n" % (cmd, token)
        sock.sendall(payload.encode("utf-8", "replace"))

        deadline = time.monotonic() + timeout
        while True:
            remain = deadline - time.monotonic()
            if remain <= 0:
                truncated = True
                break
            sock.settimeout(remain)
            try:
                chunk = sock.recv(65536)
            except socket.timeout:
                truncated = True
                break
            except OSError:
                # 连接被对端关闭/重置：输出到此为止，按截断处理
                truncated = True
                break
            if not chunk:
                # shell 断开且标记未出现 => 截断
                truncated = True
                break
            buf += chunk
            if marker_re.search(buf):
                break
    finally:
        try:
            sock.close()
        except OSError:  # noqa: BLE001 - best effort：关闭失败不影响已有结果
            pass

    rc = -1
    stdout_raw = buf
    found = marker_re.search(buf)
    if found:
        # 标记与其后 <rc>\n 都完整到达
        stdout_raw = buf[:found.start()]
        rc = int(found.group(1))
        truncated = False
    elif marker in buf:
        # 标记出现但 rc 行没读全（如刚好超时）：命令已执行完，不按截断处理
        stdout_raw = buf[:buf.find(marker)]
        rc = -1
        truncated = False

    # 行尾的 CRLF 归一化，避免 Windows 侧出现 \r
    stdout = stdout_raw.replace(b"\r\n", b"\n").decode("utf-8", "replace")
    return {"stdout": stdout, "truncated": truncated, "rc": rc}


def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="gsh.py",
        description=(
            "在 DJI Goggles N3 的 4444 root shell 上执行一条命令 "
            "(需先 python run_rce.py --shell --send --yes)。"
        ),
        epilog='示例: python gsh.py --timeout 30 "id"',
    )
    ap.add_argument(
        "--timeout", type=float, default=30.0,
        help="总超时秒数，支持小数（默认 30）",
    )
    ap.add_argument(
        "--quiet", action="store_true",
        help="不打印 stdout（退出码与 stderr 警告不变）",
    )
    ap.add_argument("cmd", nargs="?", help="要执行的 shell 命令")
    return ap


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):  # 非 TextIO（如被重定向到 BytesIO）
            pass

    ap = _build_parser()
    args = ap.parse_args(argv)

    if not args.cmd:
        ap.print_usage(sys.stderr)
        print("error: 缺少命令参数", file=sys.stderr)
        return 64
    if args.timeout <= 0:
        ap.print_usage(sys.stderr)
        print("error: --timeout 必须 > 0", file=sys.stderr)
        return 64

    try:
        res = run(args.cmd, timeout=args.timeout)
    except ShellUnavailable as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 3
    except ValueError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 64

    if not args.quiet:
        sys.stdout.write(res["stdout"])
        if res["stdout"] and not res["stdout"].endswith("\n"):
            sys.stdout.write("\n")
        sys.stdout.flush()

    if res["truncated"]:
        print(
            "[warn] timeout after %gs, output truncated" % args.timeout,
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
