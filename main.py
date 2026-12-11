# -*- coding: utf-8 -*-
"""剧本流水线 CLI。

用法：
    python main.py                      # 启动 Web 控制台（默认 127.0.0.1:8787）
    python main.py --port 8800          # 指定端口
    python main.py parse 剧本.md       # 调试：解析剧本并打印 JSON
    python main.py projects             # 列出项目
    python main.py run <pid> --dry-run  # 无头试运行（只构图不提交）
    python main.py run <pid>            # 无头完整运行
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def cmd_serve(args):
    from app.server import serve
    serve(args.host, args.port)


def cmd_parse(args):
    from app.parser_script import parse_script
    print(json.dumps(parse_script(args.file), ensure_ascii=False, indent=2))


def cmd_projects(_args):
    from app.project import ProjectStore
    root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "projects")
    for p in ProjectStore(root).list_projects():
        print("%s  %-20s  %6.1fs  %2d 镜头  [%s]" % (
            p["id"], p["title"][:20], p.get("total_seconds") or 0,
            p.get("total_shots") or 0, p.get("status")))


def cmd_run(args):
    from app.pipeline import Pipeline
    from app.project import ProjectStore
    root = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(root, "config.json"), encoding="utf-8") as f:
        config = json.load(f)
    store = ProjectStore(os.path.join(root, "projects"))
    pipe = Pipeline(root, store, config)
    ok = pipe.start(args.pid, only_blocks=args.blocks.split(",") if args.blocks else None,
                    force=args.force, dry_run=args.dry_run)
    if not ok:
        print("启动失败（可能已在运行）")
        return 1
    import time
    try:
        while pipe.is_running(args.pid):
            time.sleep(2)
    except KeyboardInterrupt:
        pipe.stop(args.pid)
        return 1
    st = store.get_state(args.pid)
    print("结束: %s" % st.get("status"))
    for line in st.get("log", [])[-40:]:
        print(line)
    return 0


def main():
    ap = argparse.ArgumentParser(description="剧本分镜 → ComfyUI 导演台自动流水线")
    ap.add_argument("--host", help="指定单个监听地址，默认按局域网设置启动")
    ap.add_argument("--port", type=int, default=8787)
    sub = ap.add_subparsers(dest="cmd")
    p_serve = sub.add_parser("serve")
    p_parse = sub.add_parser("parse")
    p_parse.add_argument("file")
    p_list = sub.add_parser("projects")
    p_run = sub.add_parser("run")
    p_run.add_argument("pid")
    p_run.add_argument("--dry-run", action="store_true")
    p_run.add_argument("--force", action="store_true")
    p_run.add_argument("--blocks", default="")
    args = ap.parse_args()

    if args.cmd == "parse":
        return cmd_parse(args)
    if args.cmd == "projects":
        return cmd_projects(args)
    if args.cmd == "run":
        return cmd_run(args)
    return cmd_serve(args)


if __name__ == "__main__":
    sys.exit(main() or 0)
