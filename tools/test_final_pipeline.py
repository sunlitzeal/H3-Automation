# -*- coding: utf-8 -*-
"""端到端 dry-run：最终版分镜 → 解析 → 精确配图 → 构图。"""
import json
import os
import sys

ROOT = r"F:\ProductScript\liucheng"
sys.path.insert(0, ROOT)

from app.matcher import AssetMatcher, match_storyboard
from app.parser_script import parse_script
from app.runner import ComfyClient
from app.workflow import build_graph, find_director_node, ui_to_api
from app.workflow_final import build_timeline_final as build_timeline

config = json.load(open(os.path.join(ROOT, "config.json"), encoding="utf-8"))

SCRIPT = r"F:\水利水文总剧本素材\剧本一剧情\一\分镜_最终版.md"

print("=" * 62)
print("1) 解析最终版分镜")
sb = parse_script(SCRIPT)
print("   格式:", sb.get("format"), "| 组数:", sb["total_groups"],
      "| 总秒:", sb["total_seconds"])
assert sb.get("format") == "final_v3", "没有走最终版解析器！"

print("=" * 62)
print("2) 精确配图（按挂图清单查素材库，映射表兜底）")
matcher = AssetMatcher(config)
matches = match_storyboard(sb, matcher)
# 适配 final_v3 结构：groups 而非 blocks
groups_matches = matches.get("groups") or matches.get("blocks") or {}
ok_count = 0
for gid, r in list(groups_matches.items()):
    g = next(x for x in sb["groups"] if x["id"] == gid)
    slots = r.get("slots") or {}
    print("  [%s] 挂图清单=%s → 匹配=%s" % (
        gid, [i["name"] for i in g["images"]], slots))
    if len(slots) == len(g["images"]):
        ok_count += 1
print("  配图成功率: %d/%d" % (ok_count, len(sb["groups"])))

print("=" * 62)
print("3) UI 模板 → API 图（用升级模板）")
client = ComfyClient(config["comfyui_api"], cache_dir=ROOT)
tpl = os.path.join(ROOT, config["workflow_template"])
ui = json.load(open(tpl, encoding="utf-8"))
types = sorted({n["type"] for n in ui["nodes"]
                if int(n.get("mode", 0) or 0) not in (2, 4)})
oi = client.object_info(types)
api, warnings = ui_to_api(ui, oi)
dn = find_director_node(api)
print("   API 节点数: %d | 导演台: %s" % (len(api), dn))
for w in warnings[:3]:
    print("   [WARN]", w)

print("=" * 62)
print("4) 逐组构建 timeline（提示词原文透传）")
settings = dict(config["defaults"])
task_label = api[dn]["inputs"].get(
    "task_type", "r2v — 参考主体生视频(Reference to Video)")
for g in sb["groups"][:3]:  # 前 3 组做构图验证
    gid = g["id"]
    mr = groups_matches.get(gid)
    if not mr:
        print("  [%s] 无匹配，跳过" % gid)
        continue
    try:
        tl, meta = build_timeline_final(g, mr, settings, task_label)
        graph = build_graph(api, tl, settings)
        print("  [%s] %d 段 %d 帧 (%.1fs) refs=%s ✓" % (
            gid, len(tl["segments"]), tl["totalFrames"],
            tl["totalFrames"] / 24,
            [r.get("imageFile") for r in tl["segments"][0]["refs"]]))
    except Exception as e:
        print("  [%s] 构图失败: %s" % (gid, e))

print("=" * 62)
print("dry-run 完成")
