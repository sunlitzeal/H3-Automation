"""Run the platform in a console and restart it after unexpected exits."""
import subprocess
import sys
import time
from pathlib import Path


def main():
    root = Path(__file__).resolve().parent
    quick_failures = 0
    try:
        while True:
            started = time.monotonic()
            child = subprocess.Popen(
                [sys.executable, str(root / "main.py"), *sys.argv[1:]], cwd=root
            )
            code = child.wait()
            if code in (0, 130, -2, -1073741510, 3221225786):
                return 0
            quick_failures = quick_failures + 1 if time.monotonic() - started < 15 else 0
            if quick_failures >= 3:
                print("平台连续启动失败，请查看上方错误。", flush=True)
                return code
            print(f"平台异常退出（{code}），5 秒后重新启动并恢复任务。", flush=True)
            time.sleep(5)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
