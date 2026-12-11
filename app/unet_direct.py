# -*- coding: utf-8 -*-
"""修复 build_graph：Director.model 直连 UNETLoader（复刻手动点击的拓扑）。

根因（实测 diff 手动静音图 vs 自动人声图）：
  手动: Director.model = [UNETLoader, 0]                    ← 裸 UNET
  自动: Director.model = [Sage补丁, 0] ← [Sage,0] ← [LoRA,0] ← [UNETLoader,0]
LoRA(fl2v_turbo_8step) + SageAttention 补丁链污染一采 AV 联合分支 → 人声。
二采链两边一致（都带 LoRA+Sage），无需改。
"""


def force_direct_unet(graph: dict, director_nid: str) -> tuple[bool, str]:
    """把 Director.model 改成直连一采 UNETLoader。返回 (是否修改, 说明)。"""
    d = graph.get(director_nid)
    if not d:
        return False, "找不到导演台节点"

    cur = d.get("inputs", {}).get("model")
    if not isinstance(cur, list) or not cur:
        return False, "Director.model 不是连线"

    # 沿链向上找到 UNETLoader
    chain = []
    node_id = str(cur[0])
    for _ in range(12):
        n = graph.get(node_id)
        if not n:
            break
        ct = n.get("class_type")
        chain.append("%s:%s" % (node_id, ct))
        if ct == "UNETLoader":
            if node_id == str(cur[0]):
                return False, "已经是直连 UNETLoader，无需修改"
            d["inputs"]["model"] = [node_id, 0]
            return True, "链 %s → 改为直连 %s(UNETLoader)" % (" → ".join(chain), node_id)
        nxt = n.get("inputs", {}).get("model")
        if isinstance(nxt, list) and nxt:
            node_id = str(nxt[0])
        else:
            break
    return False, "链上没找到 UNETLoader: %s" % " → ".join(chain)


if __name__ == "__main__":
    # 用演示图自测
    demo = {
        "12": {"class_type": "MiniMaxH3Director", "inputs": {"model": ["15", 0]}},
        "15": {"class_type": "MiniMaxH3MemoryEfficientSageAttentionPatch", "inputs": {"model": ["14", 0]}},
        "14": {"class_type": "PathchSageAttentionKJ", "inputs": {"model": ["16", 0]}},
        "16": {"class_type": "LoraLoaderModelOnly", "inputs": {"model": ["1", 0]}},
        "1": {"class_type": "UNETLoader", "inputs": {}},
    }
    changed, msg = force_direct_unet(demo, "12")
    print("修改:", changed)
    print("说明:", msg)
    print("修改后 Director.model:", demo["12"]["inputs"]["model"])
