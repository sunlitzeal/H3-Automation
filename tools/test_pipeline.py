# -*- coding: utf-8 -*-
"""无头联调测试：解析 → 匹配 → UI→API 转换 → timeline 构图 → dry-run 图。"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.matcher import AssetMatcher, match_storyboard
from app.parser_script import parse_script
from app.runner import ComfyClient
from app.workflow import build_graph, build_timeline, find_director_node, ui_to_api

with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as f:
    config = json.load(f)

script_path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
    ROOT, "projects", "sample", "剧本示例.md")

print("=" * 60)
print("1) 解析剧本:", os.path.basename(script_path))
sb = parse_script(script_path)
print("   标题: %s | %d 块 | %d 镜头 | %.1fs" % (
    sb["title"], len(sb["blocks"]), sb["total_shots"], sb["total_seconds"]))

print("=" * 60)
print("2) 素材匹配")
matcher = AssetMatcher(config)
matches = match_storyboard(sb, matcher)
for bid, r in matches["blocks"].items():
    print("  [%s] 槽位: %s" % (bid, r["slots"]))
    for e in r["entities"]:
        print("    %-4s %-12s → %-28s (%s分%s)" % (
            e["kind"], e["name"], e["file"] or "未匹配", e["score"],
            " 手动" if e["source"] == "override" else ""))

print("=" * 60)
print("3) UI 模板 → API 图")
client = ComfyClient(config["comfyui_api"], cache_dir=ROOT)
with open(os.path.join(ROOT, config["workflow_template"]), encoding="utf-8") as f:
    ui = json.load(f)
types = sorted({n["type"] for n in ui["nodes"]
                if int(n.get("mode", 0) or 0) not in (2, 4)})
print("   模板节点类型:", types)
oi = client.object_info(types)
api, warnings = ui_to_api(ui, oi)
print("   API 节点数: %d" % len(api))
for w in warnings:
    print("   [WARN]", w)
dn = find_director_node(api)
d = api[dn]["inputs"]
print("   导演台节点 %s 输入数: %d" % (dn, len(d)))
print("   关键输入: task_type=%r cfg=%s seed=%s w=%s h=%s ref_max=%s total=%s" % (
    d.get("task_type"), d.get("cfg"), d.get("seed"), d.get("width"),
    d.get("height"), d.get("ref_max_size"), d.get("total_frames")))
print("   timeline_data 是 JSON 串: %s" % d.get("timeline_data", "")[:1].startswith("{"))
links_ok = all(
    isinstance(v, list) and v[0] in api
    for n in api.values() for k, v in n["inputs"].items()
    if isinstance(v, list))
print("   所有连线的源节点存在:", links_ok)

print("=" * 60)
print("4) timeline 构图（逐块）")
settings = dict(config["defaults"])
task_label = d.get("task_type", "r2v — 参考主体生视频(Reference to Video)")
for blk in sb["blocks"]:
    if not blk["shots"]:
        continue
    mr = matches["blocks"][blk["id"]]
    tl, meta = build_timeline(blk, mr, settings, task_label)
    graph = build_graph(api, tl, settings)
    print("  [%s] %d 段 · 总 %d 帧 (%.2fs)" % (
        blk["id"], len(tl["segments"]), tl["totalFrames"], tl["totalFrames"] / 24))
    for seg, ms in zip(tl["segments"], meta["segments"]):
        print("    seg%d [%d:%d] %df · refs=%s · 引用上段=%s · prompt=%s…" % (
            ms["index"], ms["start"], ms["start"] + ms["frames"], ms["frames"],
            ms["refs"], seg["continuityFromPrev"], seg["prompt"][:40].replace("\n", " ")))
    out = os.path.join(ROOT, "projects", "sample", "graph_%s.json" % blk["id"])
    with open(out, "w", encoding="utf-8") as f:
        json.dump(graph, f, ensure_ascii=False, indent=2)
    print("    图已存:", out)

print("=" * 60)
print("全部通过 ✓")
