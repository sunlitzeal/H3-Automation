# -*- coding: utf-8 -*-
"""最终版分镜解析器：解析 分镜_最终版.md（@引用式 33 组格式）。

格式（每块）：
  ## 组01A 视频01·镜头1（李振口播）｜8.0 秒
  **挂图**：槽1=值班室、槽2=李振三视图、槽3=值班室道具
  **引用上段**：否（全片第一组）
  提示词正文（可多段，含 overall_soundscape / 负面提示词 段）

输出 storyboard JSON：
{
  "title": ...,
  "format": "final_v3",
  "groups": [{
     "id": "组01A", "title": "视频01·镜头1（李振口播）", "seconds": 8.0,
     "images": [{"slot": 1, "name": "值班室"}],
     "continuity": false, "cont_note": "全片第一组",
     "prompt": "原文透传",
  }]
}
"""
from __future__ import annotations

import os
import re


def parse_final_storyboard(path: str) -> dict:
    text = open(path, encoding="utf-8").read()
    title = os.path.splitext(os.path.basename(path))[0]

    # 按 "## 组XX" 切块
    chunks = re.split(r"^## ", text, flags=re.M)[1:]
    groups = []
    for chunk in chunks:
        m = re.match(
            r"(组[0-9A-Z]+)\s+(.+?)｜([\d.]+)\s*秒\n(.*?)(?=\n---\n|\Z)",
            chunk, flags=re.S)
        if not m:
            continue
        gid, title_part, seconds, body = m.groups()

        # 挂图行：槽1=值班室、槽2=李振三视图、槽3=值班室道具
        images = []
        mi = re.search(r"\*\*挂图\*\*：(.+)", body)
        if mi:
            for part in re.split(r"[、，,]", mi.group(1)):
                pm = re.match(r"槽\s*(\d+)\s*=\s*(.+)", part.strip())
                if pm:
                    images.append({"slot": int(pm.group(1)),
                                   "name": pm.group(2).strip()})

        # 引用上段
        cont = False
        cont_note = ""
        mc = re.search(r"\*\*引用上段\*\*：([^\n（(]*)[（(]?([^）)\n]*)[）)]?", body)
        if mc:
            cont = mc.group(1).strip() == "是"
            cont_note = mc.group(2).strip()

        # 提示词正文 = 挂图行与引用上段行之后的所有内容
        prompt = body
        prompt = re.sub(r"^\*\*挂图\*\*：[^\n]*\n?", "", prompt)
        prompt = re.sub(r"^\*\*引用上段\*\*：[^\n]*\n?", "", prompt)
        prompt = prompt.strip()

        groups.append({
            "id": gid,
            "title": title_part.strip(),
            "seconds": float(seconds),
            "images": images,
            "continuity": cont,
            "cont_note": cont_note,
            "prompt": prompt,
        })

    total = sum(g["seconds"] for g in groups)
    return {
        "title": title,
        "source": os.path.basename(path),
        "format": "final_v3",
        "total_seconds": round(total, 1),
        "total_groups": len(groups),
        "groups": groups,
    }


def parse_script(path: str) -> dict:
    """统一入口：按内容特征自动选择解析器。"""
    text = open(path, encoding="utf-8").read()
    if re.search(r"^## 组[0-9A-Z]+ .*?挂图", text, re.M) and "**挂图**" in text:
        return parse_final_storyboard(path)
    # 回退旧解析器
    from .parser_legacy import parse_script as legacy_parse
    return legacy_parse(path)


if __name__ == "__main__":
    import sys
    sb = parse_final_storyboard(sys.argv[1] if len(sys.argv) > 1 else
                                r"F:\水利水文总剧本素材\剧本一剧情\一\分镜_最终版.md")
    print("格式:", sb["format"])
    print("组数:", sb["total_groups"], "| 总秒:", sb["total_seconds"])
    for g in sb["groups"][:5]:
        print("  %s %.1fs imgs=%s cont=%s prompt[:40]=%s" % (
            g["id"], g["seconds"], [i["name"] for i in g["images"]],
            g["continuity"], g["prompt"][:40].replace("\n", " ")))
