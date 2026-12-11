"""Import the H3 Director markdown without feeding editorial notes to the model."""
import re
from decimal import Decimal
from pathlib import Path

HEAD = re.compile(r"(?m)^【分组([一二三四五六七八九十]+)｜([\d.]+)–([\d.]+)秒｜([\d.]+)秒】$")
SHORT = re.compile(r"(?m)^## 08 补拍版｜(.+)$")
DIGITS = "一二三四五六七八九"
GROUP_NAMES = list(DIGITS) + [
    (DIGITS[tens - 1] if tens > 1 else "") + "十" + (DIGITS[ones - 1] if ones else "")
    for tens in range(1, 10)
    for ones in range(10)
]
FIELDS = ("subject_definitions", "summary", "retention_analysis",
          "detailed_description", "overall_soundscape", "non_diegetic_music")
FENCE = re.compile(r"(?ms)^```text\s*\n(.*?)^```\s*$")

def parse_h3(text, path):
    headers = list(HEAD.finditer(text))
    short = SHORT.search(text)
    if not headers and not short:
        return None
    names = dict(re.findall(r"(?m)^\| (\d\d) \| ([^|\n]+?) \|", text))
    groups = []
    previous_end = Decimal(0)
    for i, h in enumerate(headers or [short], start=1):
        end = headers[i].start() if i < len(headers) else len(text)
        body = text[h.end():end]
        blocks = FENCE.findall(body)
        if len(blocks) != 1:
            raise ValueError(f"H3 第 {i} 组需要一个提示词代码块")
        prompt = blocks[0].strip()
        if [line for line in prompt.splitlines() if line in FIELDS] != list(FIELDS):
            raise ValueError(f"H3 第 {i} 组的提示词字段缺失或顺序错误")
        if headers:
            begin, finish, seconds = map(Decimal, h.groups()[1:])
            if begin != previous_end or finish - begin != seconds:
                raise ValueError(f"H3 第 {i} 组时间不连续")
            previous_end = finish
            number = f"{GROUP_NAMES.index(h[1]) + 1:02d}"
            slot_line = re.search(r"\*\*本组挂图\*\*\s+(.+?)。\s*\*\*引用上段\*\*\s*(开|关)", body)
            if not slot_line:
                raise ValueError(f"H3 第 {i} 组缺挂图或衔接字段")
            images = [{"slot": int(slot), "name": name.strip()} for slot, name in
                      re.findall(r"(\d+)=([^、]+)", slot_line[1])]
            guide = slot_line[2] == "开"
            frames = round(seconds * 24)
        else:
            number, guide, frames = "08", False, 124
            images = [{"slot": 1, "name": "大屏显示器"}, {"slot": 2, "name": "值班室"}]
        refs = {int(slot) for slot in re.findall(r"<Picture (\d+)>", prompt)}
        if [img["slot"] for img in images] != list(range(1, len(images)+1)) or refs != {img["slot"] for img in images}:
            raise ValueError(f"H3 第 {number} 组参考图槽与提示词不匹配")
        if not 5 <= frames <= 360 or frames % 17 != 5:
            raise ValueError(f"H3 第 {number} 组帧数不符合 24 fps 的 H3 网格")
        if any(g["id"] == f"组{number}" for g in groups):
            raise ValueError(f"H3 第 {number} 组编号重复")
        groups.append({"id": f"组{number}", "title": names.get(number, short[1] if short else f"分组{number}"),
                       "seconds": frames / 24, "frame_count": frames, "images": images,
                       "continuity": guide, "cont_note": "独立提交时请绑定上一组干净尾帧" if guide else "",
                       "prompt": prompt})
    return {"title": Path(path).stem, "source": Path(path).name, "format": "h3_markdown",
            "total_seconds": sum(g["seconds"] for g in groups),
            "total_groups": len(groups), "groups": groups}
