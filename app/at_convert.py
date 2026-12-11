# -*- coding: utf-8 -*-
"""workflow_final 补丁：@图片N → <Picture N> 转换。

根因：@ 引用是导演台浏览器 UI 功能（minimax_prompt_mentions.js），
UI 在用户交互时把 @ 渲染成 <Picture N>；但程序 API 提交时
timeline_data 里的 prompt 是原始文本，@ 符号原样进入 Qwen 编码器：
  1. "@图片1" 是无意义 token，语句破碎
  2. 图槽引用关系丢失（模型不知道描述对应哪张参考图）
  3. 整体语义混乱导致否定指令（"没有任何人说话"）遵循度崩坏 → 出人声

修复：提交前把 @图片N 按挂图槽位映射转换为 <Picture N>（H3 官方标签语法）。
"""


def convert_at_mentions(prompt: str, images: list) -> str:
    """把 @图片N 转换为 <Picture N>。images = [{slot: 1, name: ...}]。

    槽位号直接对应 Picture 编号（槽1 = <Picture 1>）。
    """
    def repl(m):
        n = int(m.group(1))
        return "<Picture %d>" % n
    return re.sub(r"@\s*图片\s*(\d+)", repl, prompt)


import re


def apply_to_timeline(tl: dict, groups_by_id: dict) -> int:
    """对 timeline 的每段按其组挂图清单转换 @ 引用。返回转换数。"""
    n = 0
    for seg in tl.get("segments", []):
        gid = seg.get("id", "")
        g = groups_by_id.get(gid) or {}
        imgs = g.get("images", [])
        p = seg.get("prompt", "")
        if "@图片" in p:
            seg["prompt"] = convert_at_mentions(p, imgs)
            n += 1
    return n


# ── 自测 ──
if __name__ == "__main__":
    p = "画面主体是 @图片1 的水情监测大屏纯屏幕特写镜头，镜头处于 @图片2 的县水利局值班室。"
    imgs = [{"slot": 1, "name": "大屏"}, {"slot": 2, "name": "值班室"}]
    out = convert_at_mentions(p, imgs)
    print(out)
    assert "<Picture 1>" in out and "<Picture 2>" in out and "@" not in out
    print("自测通过")
