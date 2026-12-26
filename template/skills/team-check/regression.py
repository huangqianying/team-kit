"""核对一个批次中一个候选的回归凭据。输入约定见 regression.md。"""
from collections import Counter, defaultdict
import json
import math


TIERS = {"delta": (), "P0": ("P0",), "P0+P1": ("P0", "P1"),
         "P0+P1+P2": ("P0", "P1", "P2")}
STATES = ("pass", "fail", "skip", "blocked", "interrupted")
SPECIALS = ("performance", "stability")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def filled(row, *fields):
    return all(isinstance(row.get(f), str) and row[f].strip() for f in fields)


def rows(doc, field):
    items = doc.get(field, [])
    require(isinstance(items, list) and all(isinstance(r, dict) for r in items),
            f"{field} 应为对象数组")
    return items


def key_of(row, field="key"):
    key = row.get(field)
    require(isinstance(key, list) and len(key) == 4 and key[0] in ("se", "qa")
            and all(isinstance(x, str) and x.strip() for x in key),
            f"{field} 须为 [se 或 qa, 套件, ID, 配置]")
    return tuple(key)


def names(doc, field):
    values = doc.get(field, [])
    require(isinstance(values, list) and all(isinstance(x, str) and x.strip() for x in values),
            f"{field} 应为名称数组")
    return set(values)


def valid_reuse(row, candidate):
    return (filled(row, "candidate", "basis", "evidence") and row.get("target") == candidate
            and row.get("status") == "pass" and row.get("inputs") in ("same", "unaffected"))


def tested_at_release(doc, proof):
    """强制项只认本提交或经整体验证等价的已测候选。调用方另核收据。"""
    if doc["stage"] != "release":
        return False
    return (proof.get("candidate") == doc["candidate"] or
            (filled(doc, "tested_candidate", "comparison") and
             proof.get("candidate") == doc["tested_candidate"] and proof.get("inputs") == "same"))


def timing(doc):
    """每个命令一次记录。实际墙钟时间由调用方提供，不能从分片之和推算。"""
    commands = rows(doc, "commands")
    for c in commands:
        require(filled(c, "command", "scope", "reason") and
                all(type(c.get(f)) in (int, float) and 0 <= c[f] < math.inf
                    for f in ("queue_s", "run_s")), "命令须注明范围、原因、等待和执行秒数")
        require(type(c.get("full_gate", False)) is bool, "full_gate 须为布尔值")
    wall = doc.get("wall_s")
    require(wall is None or (type(wall) in (int, float) and 0 <= wall < math.inf),
            "wall_s 应为非负秒数")
    return {"commands": commands, "command_counts": Counter(c["command"] for c in commands),
            "full_gate_count": sum(c.get("full_gate", False) for c in commands) if "commands" in doc else None,
            "wall_s": wall}


def gates(doc, full, issues):
    candidate, stage = doc["candidate"], doc["stage"]
    carried = names(doc, "carry_in")
    required = {"build", "smoke"} | carried
    triggered = set(SPECIALS).intersection(doc["risks"])
    required.update(triggered)
    if "migration" in doc["risks"]:
        required.update(("migration", "qa-migration"))
    seen, deferred, passed = set(), [], []
    for g in rows(doc, "gates"):
        require(filled(g, "id") and g.get("when") in ("merge", "final", "risk"),
                "门禁须有 id 和 when")
        name = g["id"]
        for flag in ("fresh", "defer"):
            require(type(g.get(flag, False)) is bool, f"门禁 {name} 的 {flag} 须为布尔值")
        require(name not in seen, f"重复门禁 {name}")
        seen.add(name)
        if name in ("build", "smoke"):
            require(g["when"] == "merge", f"{name} 必须每次合入验证")
        if name in SPECIALS:
            require(g["when"] == "risk", "性能与稳定性专项按风险单列")
            if name not in triggered:
                issues.append(f"专项 {name} 未在 risks 声明，须核对实际范围")
        if g["when"] == "risk" and not filled(g, "trigger"):
            issues.append(f"{name} 缺触发依据")
        can_defer = ((g["when"] == "final" and name not in ("build", "smoke", "migration") and not full)
                     or (name in triggered and filled(g, "trigger")))
        if (can_defer and stage == "intermediate" and name not in carried and not g.get("fresh")
                and g.get("defer") is True
                and filled(g, "to", "due", "capability") and g["to"] != candidate
                and "status" not in g):
            deferred.append(g)
            continue
        if g.get("defer"):
            issues.append(f"门禁不可转交或转交记录不完整 {name}")
        if name in SPECIALS and not filled(g, "environment", "load", "metric", "threshold"):
            issues.append(f"{name} 缺环境、负载、实测值或阈值")
        # 门禁时点不能放宽收据来源。普通用例的局部复用规则只在用例核对中适用。
        if "target" in g:
            ok = (not g.get("fresh") and valid_reuse(g, candidate)
                  and g["inputs"] == "same" and tested_at_release(doc, g))
        else:
            ok = (g.get("candidate") == candidate and g.get("status") == "pass"
                  and filled(g, "evidence"))
        if ok:
            passed.append(name)
        else:
            issues.append(f"到期门禁未通过或缺证据 {name}")
    for name in sorted(required - seen):
        issues.append(f"缺门禁 {name}")
    return {"passed": passed, "deferred": deferred,
            "not_required": sorted(set(SPECIALS) - triggered - seen)}


def select(doc, full, auth, issues):
    tiers = doc["tiers"]
    cases, selected, fresh, pending, replacements = {}, set(), set(), set(), {}
    for row in rows(doc, "cases"):
        key = key_of(row)
        require(key not in cases, f"重复清单项 {key}")
        require(key[0] in tiers, f"未声明角色档位 {key}")
        require(isinstance(row.get("level"), str) and row["level"] in ("P0", "P1", "P2", "new"),
                f"无效级别 {key}")
        for flag in ("required", "fresh", "cross"):
            require(type(row.get(flag, False)) is bool, f"{flag} 须为布尔值")
        cases[key] = row
        history = row.get("history", "active")
        require(history in ("active", "pending", "retired", "replaced"), f"历史状态无效 {key}")
        if history in ("retired", "replaced"):
            require(filled(row, "basis") and not any(row.get(k) for k in ("required", "fresh", "cross")),
                    f"退役或替代需依据且不能仍指定必测 {key}")
            if history == "replaced":
                replacements[key] = key_of(row, "by")
            continue
        if history == "pending":
            pending.add(key)
            continue
        role, level = key[0], row["level"]
        force = (row.get("fresh") or row.get("cross") or (full and role == "se")
                 or (auth and role == "qa" and level == "P0"))
        if force or row.get("required") or level == "new" or level in TIERS[tiers[role]]:
            selected.add(key)
        if force:
            fresh.add(key)
    for old, new in replacements.items():
        require(old[0] == new[0] and new in cases and cases[new].get("history", "active") == "active",
                f"替代必须指向同角色有效用例 {old}")
        # 替代关系本身不扩大本轮范围。未经复核的降级不能消除旧项的选档和实跑约束。
        level = cases[old]["level"]
        new_level = cases[new]["level"]
        if (level != "new" and (new_level == "new" or new_level > level)
                and not filled(cases[old], "regrade")):
            issues.append(f"替代降级缺复核依据 {old}")
            if level in TIERS[tiers[old[0]]]:
                selected.add(new)
            if auth and old[0] == "qa" and level == "P0":
                selected.add(new)
                fresh.add(new)
    for role in tiers:
        mandatory = (full and role == "se") or (auth and role == "qa")
        if not any(k[0] == role for k in selected) and (
                mandatory or tiers[role] != "delta" or not filled(doc, "empty_reason")):
            issues.append(f"{role} 无应测项，须说明依据")
    if pending:
        issues.append("历史适用性待核，不能声明整档覆盖")
    return cases, selected, fresh, pending


def reconcile(doc):
    require(isinstance(doc, dict) and filled(doc, "batch", "base", "candidate", "reason"),
            "缺 batch、base、candidate 或 reason")
    stage = doc.get("stage")
    require(stage in ("intermediate", "delivery", "final", "release"), "无效 stage")
    tiers = doc.get("tiers")
    require(isinstance(tiers, dict) and tiers and set(tiers) <= {"se", "qa"} and
            all(isinstance(t, str) and t in TIERS for t in tiers.values()), "无效 tiers")
    require("risks" in doc, "须明确 risks，无则 []")
    risks = names(doc, "risks")
    require(risks <= {"auth", "runtime", "full", "unknown", "migration", *SPECIALS}, "无效 risks")
    auth = bool(risks & {"auth", "runtime"})
    full = auth or bool(risks & {"full", "unknown"})
    issues = []
    if stage in ("final", "release") and tiers.get("se") == "delta" and not full:
        issues.append("最终研发回归须按累计影响选档")
    if full and "se" not in tiers:
        issues.append("整套风险缺研发回归")
    if auth and "qa" not in tiers:
        issues.append("鉴权或运行底座变化缺 QA")
    cases, selected, fresh, pending = select(doc, full, auth, issues)
    candidate = doc["candidate"]
    gate_report = gates(doc, full, issues)
    attempts = defaultdict(list)
    failed, unexpected, passed = set(), set(), set()
    wrong_candidate = []
    for run in rows(doc, "runs"):
        key = key_of(run)
        require(run.get("status") in STATES and filled(run, "candidate", "evidence"),
                f"执行收据缺状态、候选或证据 {key}")
        if run["candidate"] != candidate:
            wrong_candidate.append(run)
            issues.append(f"实跑候选不符 {key}")
            continue
        if key not in selected and not filled(run, "reason"):
            issues.append(f"额外执行缺原因 {key}")
        if attempts[key] and run.get("kind") not in ("retry", "init"):
            unexpected.add(key)
        attempts[key].append(run)
        if run["status"] == "fail":
            failed.add(key)
        if run["status"] == "pass":
            passed.add(key)
        else:
            passed.discard(key)
    if failed:
        issues.append("存在失败，保留首败与复跑，按旧失败规则另核")
    if unexpected:
        issues.append("存在未说明的重复执行")
    reused, rejected = {}, []
    for proof in rows(doc, "reuse"):
        key = key_of(proof)
        if key not in selected:
            reason = "不在当前应测清单"
        elif key in fresh and (cases[key].get("fresh") or not tested_at_release(doc, proof)):
            reason = "须在本候选实跑"
        elif key in attempts or key in reused:
            reason = "已有本次执行或有效复用记录"
        elif not valid_reuse(proof, candidate):
            reason = "结果、输入比对、候选或证据不满足复用条件"
        else:
            reused[key] = proof
            continue
        rejected.append({"proof": proof, "reason": reason})
    missing = selected - passed - reused.keys() - failed
    if missing:
        issues.append("应测项证据不完整")
    # 没有证明的旧结果不能填补差集；若已在本候选补齐则仅提示。
    statuses = Counter(run["status"] for seq in attempts.values() for run in seq)
    unselected = {k for k, c in cases.items() if c.get("history", "active") == "active"} - selected
    details = []
    for key in sorted(cases.keys() | attempts.keys()):
        details.append({"key": key, "plan": cases.get(key), "selected": key in selected,
                        "runs": attempts.get(key, []), "reuse": reused.get(key)})
    groups = dict(selected=selected, unselected=unselected, actual=set(attempts), fresh=fresh,
                  covered=((passed & selected) - failed) | reused.keys(),
                  extra=attempts.keys() - selected, missing=missing, pending=pending, failed=failed,
                  reused=reused, repeated={k for k, v in attempts.items() if len(v) > 1},
                  ungraded={k for k in selected if cases[k]["level"] == "new"})
    by_role = {role: {name: sum(k[0] == role for k in keys) for name, keys in groups.items()}
               for role in tiers}
    plan = {k: doc[k] for k in ("batch", "base", "candidate", "stage", "tiers", "reason", "risks",
                                "tested_candidate", "comparison") if k in doc}
    return {"by_role": by_role, "plan": plan,
            "issues": issues, "gates": gate_report, **timing(doc),
            "gate_records": doc.get("gates", []), "carry_in": doc.get("carry_in", []),
            "counts": {**{k: len(v) for k, v in groups.items()}, "runs": sum(statuses.values())},
            "statuses": statuses, "cases": details, "rejected_reuse": rejected,
            "wrong_candidate": wrong_candidate,
            **{k: sorted(v) for k, v in groups.items()}}


def unique_fields(pairs):
    """拒绝 JSON 重复字段，防止后一个清单或结果覆盖前一个。"""
    obj = {}
    for key, value in pairs:
        require(key not in obj, f"重复 JSON 字段 {key}")
        obj[key] = value
    return obj


def read(path):
    with open(path, encoding="utf-8") as f:
        return reconcile(json.load(f, object_pairs_hook=unique_fields))


def run(path, previous):
    report = read(path)
    plan = report["plan"]
    transferred = set()
    for source in previous:
        prior = read(source)
        require(prior["plan"]["stage"] == "intermediate" and plan["stage"] != "intermediate"
                and prior["plan"]["batch"] == plan["batch"], "只能接回同一批次的中间候选")
        if prior["issues"]:
            report["issues"].append(f"前序候选有未核问题，须核对处置依据 {source}")
        transferred.update(gate["id"] for gate in prior["gates"]["deferred"])
    # 即使提前交付改用原候选，也须同时有承接声明及该候选的有效证据。
    for name in sorted(transferred.difference(report["carry_in"])):
        report["issues"].append(f"未声明承接门禁 {name}")
    for name in sorted(transferred.difference(report["gates"]["passed"])):
        report["issues"].append(f"未接回门禁 {name}")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return int(bool(report["issues"]))
