"""只读回放共同交付引用与缺口。人工确认须由 SA 核对原始记录。"""
import json

from regression import filled, load, names, require


def review(doc):
    require(isinstance(doc, dict) and filled(doc, "batch", "candidate"), "缺批次或候选")
    acs, rounds = doc.get("acs"), doc.get("rounds", {})
    require(isinstance(acs, dict) and acs and isinstance(rounds, dict), "缺 AC 或轮次")
    changed = names(doc, "changed")
    require(changed <= acs.keys(), "变更 AC 未登记")
    dependencies, expected = {}, set()
    for key, item in acs.items():
        require(key.strip() and isinstance(item, dict), "AC 无效")
        dependencies[key] = names(item, "depends")
        require(dependencies[key] <= acs.keys(), "引用未知 AC")
        if "round" in item:
            require(filled(item, "round"), "轮次无效")
            expected.add(item["round"])
            if not filled(item, "spec", "sa_review", "se", "pm", "qa_plan", "qa_review"):
                changed.add(key)
        else:
            require(dependencies[key], "交叉 AC 须列依赖")
        if not filled(item, "proof"):
            changed.add(key)
    require(expected and rounds.keys() <= expected, "轮次和 AC 不符")
    pending = set(acs)
    while pending:
        ready = {k for k in pending if not pending.intersection(dependencies[k])}
        require(ready, "AC 依赖成环")
        changed.update(k for k in ready if dependencies[k] & changed)
        pending -= ready
    gaps = [key for key in ("scope", "prd", "prototype", "prototype_review", "shape", "design")
            if not filled(doc, key)]
    reviews = doc.get("reviews", {})
    require(isinstance(reviews, dict), "合评记录无效")
    for role in ("pm", "se"):
        if not filled(doc, "design") or reviews.get(role) != doc["design"].split(":")[0]:
            gaps.append("review." + role)
    gaps.extend("ac." + k for k in sorted(changed))
    deployment = doc.get("deployment", {})
    require(isinstance(deployment, dict), "同一组合候选引用一份部署回执")
    if deployment.get("candidate") != doc["candidate"] or not filled(deployment, "receipt"):
        gaps.append("deployment")
    for name in sorted(expected):
        row = rounds.get(name, {})
        require(isinstance(row, dict), "验收记录无效")
        if row.get("candidate") != doc["candidate"] or not filled(row, "pm", "owner"):
            gaps.append("round." + name)
    gaps.extend(k for k in ("version", "acceptance", "main") if not filled(doc, k))
    return dict(recheck=sorted(changed), references=sorted(acs.keys() - changed),
                gaps=gaps, waiting=gaps[0] if gaps else None, authorization=False)


def run(path):
    report = review(load(path)[0])
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return int(bool(report["gaps"]))
