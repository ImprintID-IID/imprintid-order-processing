"""Opens customer files in a separate process with limits.

A damaged or hostile file can make a parser hang, use all memory or, at worst, run code. Here that
stops one small process, which has no keys, no database address and no settings.
"""

import base64
import json
import subprocess
import sys
from pathlib import Path

from .native import Unreadable

TIMEOUT_SECONDS, CPU_SECONDS, MEMORY = 60, 45, 1024 * 1024 * 1024
ROOT = Path(__file__).parents[2]
DAMAGED = "This file can’t be read. It may be damaged or password protected. Enter the order details from the document."


def _run(task: str, argument: str, data: bytes):
    try:
        done = subprocess.run(  # noqa: S603
            [sys.executable, "-m", "app.engine.isolation", task, argument],
            input=data, capture_output=True, timeout=TIMEOUT_SECONDS, cwd=ROOT, env={"PYTHONPATH": str(ROOT)},
        )  # fmt: skip
        answer = json.loads(done.stdout)
    except (subprocess.TimeoutExpired, ValueError) as exc:
        raise Unreadable(DAMAGED) from exc
    if "unreadable" in answer:
        raise Unreadable(answer["unreadable"])
    return answer["result"]


def read_native(extension: str, data: bytes) -> dict:
    return _run("read", extension, data)


def split_pdf(data: bytes, size: int) -> list[tuple[bytes, int]]:
    return [(base64.b64decode(part), pages) for part, pages in _run("split", str(size), data)]


def _limit() -> None:
    import resource

    resource.setrlimit(resource.RLIMIT_CPU, (CPU_SECONDS, CPU_SECONDS))
    resource.setrlimit(resource.RLIMIT_AS, (MEMORY, MEMORY))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))  # it may not write files


def main() -> None:
    from . import native

    if sys.platform == "linux":
        _limit()
    task, argument = sys.argv[1:]
    try:
        answer: dict
        data = sys.stdin.buffer.read()
        if task == "read":
            answer = {"result": native.read(argument, data)}
        else:
            parts = native.split_pdf(data, int(argument))
            answer = {"result": [(base64.b64encode(part).decode(), pages) for part, pages in parts]}
    except Unreadable as exc:
        answer = {"unreadable": str(exc)}
    except Exception:  # whatever a parser raises, the file can't be used
        answer = {"unreadable": DAMAGED}
    sys.stdout.write(json.dumps(answer))


if __name__ == "__main__":
    main()
