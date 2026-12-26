"""核对一个批次中一个候选的回归凭据。输入约定见 regression.md。"""
from collections import Counter, defaultdict
import hashlib
import json
import math
import proofs


TIERS = {"delta": (), "P0": ("P0",), "P0+P1": ("P0", "P1"),
         "P0+P1+P2": ("P0", "P1", "P2")}
STATES = ("pass", "fail", "skip", "blocked", "interrupted")
SPECIALS = ("performance", "stability")
FINAL = ("final", "delivery")
FULL_RISKS = {"auth", "runtime", "unknown", "full"}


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


def obligation(row):
    require(type(row.get("affected", False)) is bool, "affected 须为布尔值")
    if "must_run" in row:
        require(row["must_run"] in ("delivery", "release") and "fresh" not in row,
                "must_run 取 delivery 或 release，不能同时提供 fresh")
        return row["must_run"]
    return "release" if row.get("fresh") else "delivery" if row.get("affected") else None


def tested_at_release(doc, proof):
    """强制项只认本提交或经整体验证等价的已测候选。调用方另核收据。"""
    if doc["stage"] != "release" or doc.get("new_merge"):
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


def resume_gate(doc, gate, source, evidence):
    """只承认已核实拆分能力的同批次原始最终门禁。禁止经第三份清单转引。"""
    if not source or doc["stage"] not in FINAL or gate["when"] != "final":
        return "缺同批次恢复来源或不是最终门禁"
    if (gate["id"] in ("build", "smoke", "migration", "qa-migration", *SPECIALS)
            or (set(doc["risks"]) | set(source["plan"]["risks"])) & (FULL_RISKS | {"migration"})
            or gate.get("candidate") != source["plan"]["candidate"]
            or obligation(gate) or not filled(gate, "reuse_policy", "input_sha256", "criteria")):
        return "风险、来源、强制实跑或拆分策略不满足恢复条件"
    for old in source["gate_records"]:
        if (old["id"] == gate["id"] and old["id"] in source["gates"]["passed"]
                and "target" not in old and not obligation(old) and not old.get("defer")
                and old.get("reuse_policy") == gate["reuse_policy"]
                and old.get("input_sha256") == gate["input_sha256"]):
            return proofs.independent(gate, old, source, doc, evidence)
    return "来源未直接通过、策略或输入摘要变化"


def gates(doc, full, issues, source, evidence, tested):
    candidate, stage = doc["candidate"], doc["stage"]
    carried = names(doc, "carry_in")
    required = {"build", "smoke"} | carried
    triggered = set(SPECIALS).intersection(doc["risks"])
    required.update(triggered)
    if "migration" in doc["risks"]:
        required.update(("migration", "qa-migration"))
    seen, deferred, passed, failed, resumed = set(), [], [], [], []
    before, decisions = len(issues), []
    for g in rows(doc, "gates"):
        require(filled(g, "id") and g.get("when") in ("merge", "final", "risk"),
                "门禁须有 id 和 when")
        name = g["id"]
        for flag in ("fresh", "defer"):
            require(type(g.get(flag, False)) is bool, f"门禁 {name} 的 {flag} 须为布尔值")
        force = obligation(g)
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
        if (can_defer and stage == "intermediate" and name not in carried and not force
                and g.get("defer") is True
                and filled(g, "to", "due", "capability") and g["to"] != candidate
                and "status" not in g):
            deferred.append(g)
            continue
        if g.get("defer"):
            issues.append(f"门禁不可转交或转交记录不完整 {name}")
        if name in SPECIALS and not filled(g, "environment", "load", "metric", "threshold"):
            issues.append(f"{name} 缺环境、负载、实测值或阈值")
        if "target" in g:
            if force == "release":
                reason = "放行时须重跑，旧 fresh=true 不能推定仅交付时实跑"
            elif g.get("defer") or not valid_reuse(g, candidate) or g["inputs"] != "same":
                reason = "收据不完整、目标不符或输入不一致"
            elif stage == "release":
                reason = None if tested_at_release(doc, g) else "缺已测候选或整体等价依据"
                if tested or force:
                    old = tested and next((r for r in tested["gate_records"] if r["id"] == name), None)
                    if (not old or name not in tested["gates"]["passed"] or "target" in old
                            or obligation(old) == "release" or not proofs.original(old, g, evidence)):
                        reason = "缺 --tested 原始通过门禁、摘要或判据不符，或须放行时重跑"
            else:
                reason = resume_gate(doc, g, source, evidence)
            ok = reason is None
            decisions.append(dict(id=name, source=g.get("candidate"), target=candidate,
                                  accepted=ok, reason=reason or "已核对来源与输入"))
            if ok and stage in FINAL:
                resumed.append(name)
        else:
            ok = (g.get("candidate") == candidate and g.get("status") == "pass"
                  and filled(g, "evidence"))
            if (g.get("candidate") == candidate and g.get("status") == "fail"
                    and filled(g, "evidence")):
                failed.append(name)
        if ok:
            passed.append(name)
        elif name not in failed:
            issues.append(f"到期门禁未通过或缺证据 {name}")
    for name in sorted(required - seen):
        issues.append(f"缺门禁 {name}")
    return {"passed": passed, "deferred": deferred, "failed": failed, "resumed": resumed,
            "decisions": decisions,
            "complete": not failed and len(issues) == before,
            "outstanding": sorted((required | seen) - set(passed) - {g["id"] for g in deferred}),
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
        force = (obligation(row) or row.get("cross") or (full and role == "se")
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
    return cases, selected, fresh, pending


def reconcile(doc, source=None, prior_failures=(), evidence=None, tested=None):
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
    full = bool(risks & FULL_RISKS)
    issues = []
    require(type(doc.get("new_merge", False)) is bool, "new_merge 须为布尔值")
    if stage == "release" and doc.get("new_merge"):
        issues.append("发生新合入，须重判当次门禁")
    if stage in (*FINAL, "release") and tiers.get("se") == "delta" and not full:
        issues.append("最终研发回归须按累计影响选档")
    if full and "se" not in tiers:
        issues.append("整套风险缺研发回归")
    if auth and "qa" not in tiers:
        issues.append("鉴权或运行底座变化缺 QA")
    cases, selected, fresh, pending = select(doc, full, auth, issues)
    candidate = doc["candidate"]
    gate_report = gates(doc, full, issues, source, evidence, tested)
    source_cases = {tuple(c["key"]): c for c in source["cases"]} if source else {}
    tested_cases = {tuple(c["key"]): c for c in tested["cases"]} if tested else {}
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
    if unexpected:
        issues.append("存在未说明的重复执行")
    reused, rejected = {}, []
    for proof in rows(doc, "reuse"):
        key = key_of(proof)
        if key not in selected:
            reason = "不在当前应测清单"
        elif key in prior_failures and not (tested_at_release(doc, proof) and proof.get("inputs") == "same"):
            reason = "前序首败须复验"
        elif key in fresh and obligation(cases[key]) == "release":
            reason = "放行时须重跑，旧 fresh=true 不能推定仅交付时实跑"
        elif key in fresh and (not tested_at_release(doc, proof) or proof.get("inputs") != "same"):
            reason = "交付候选须实跑，发布核对须证实整体等价"
        elif stage == "release" and (obligation(cases[key]) or key in prior_failures
                                     or tested and (key in fresh or proof.get("candidate") == doc["tested_candidate"])) and (
                not tested or not original_pass(tested_cases.get(key), proof, tested, evidence)
                or obligation(tested_cases[key]["plan"]) == "release"):
            reason = "缺 --tested 原始通过收据、判据变化或要求放行时重跑"
        elif key in attempts or key in reused:
            reason = "已有本次执行或有效复用记录"
        elif source and not original_pass(source_cases.get(key), proof, source, evidence):
            reason = "恢复任务缺同键原始通过收据或有首败"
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
    # 只允许明确的首败经后续复验关闭。其他前序问题不能被复验记录一并吞掉。
    has_other_issues = bool(issues)
    if pending:
        issues.append("历史适用性待核，不能声明整档覆盖")
    for name in gate_report["failed"]:
        issues.append(f"到期门禁未通过或缺证据 {name}")
    if failed:
        issues.append("存在失败，保留首败与复跑，按旧失败规则另核")
    return {"by_role": by_role, "plan": plan, "has_other_issues": has_other_issues,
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


def load(path):
    with open(path, "rb") as stream:
        data = stream.read()
    return json.loads(data.decode("utf-8"), object_pairs_hook=unique_fields), hashlib.sha256(data).hexdigest()


def original_pass(case, proof, source, evidence):
    return (case and case["selected"] and case["runs"]
            and proof.get("candidate") == source["plan"]["candidate"]
            and all(r["status"] == "pass" for r in case["runs"])
            and all(r.get("kind") in ("init", "retry") for r in case["runs"][1:])
            and proofs.original(case["runs"][-1], proof, evidence))


def check_history(report, baseline):
    current = {tuple(c["key"]): c["plan"] for c in report["cases"] if c["plan"]}
    seen, absent, unreviewed = set(), [], []
    for row in rows({"history": baseline}, "history"):
        k = key_of(row)
        require(k not in seen and row.get("level") in ("P0", "P1", "P2", "new"),
                f"重复或无效历史基线 {k}")
        seen.add(k)
        case = current.get(k)
        if not case:
            absent.append(k)
        elif (case.get("history", "active") == "active" and not filled(case, "basis")
              or case["level"] != row["level"] and not filled(case, "regrade")):
            unreviewed.append(k)
    if absent or unreviewed:
        report["issues"].append("历史基线缺项或缺少适用及改级依据")
    report["history"] = {"baseline": len(seen), "absent": absent, "unreviewed": unreviewed,
                         "states": Counter(current[k].get("history", "active") for k in seen & current.keys()),
                         "pending_by_level": Counter(current[tuple(k)]["level"] for k in report["pending"])}


def check_resume(report, source, doc):
    """恢复只能补齐或扩大范围。缩小范围应另行重判，不能走恢复捷径。"""
    current = {tuple(k) for k in report["selected"]}
    renamed = {key_of(r): key_of(r, "by") for r in rows(doc, "resolutions") if "by" in r}
    old = {renamed.get(tuple(k), tuple(k)) for k in source["selected"]}
    prior_gates = {g["id"]: g for g in source["gate_records"]}
    gates = {g["id"]: g for g in report["gate_records"]}
    require(old <= current and set(source["plan"]["risks"]) <= set(report["plan"]["risks"]),
            "恢复不能缩小应测或风险范围，请重新判定")
    require(all(k in gates and g["when"] == gates[k]["when"] for k, g in prior_gates.items()),
            "恢复不能删除或改变原门禁时点")
    require({renamed.get(tuple(k), tuple(k)) for k in source["fresh"]} <= set(map(tuple, report["fresh"])),
            "恢复不能撤销原强制实跑要求")
    require(not source["wrong_candidate"], "恢复来源混入其他候选，请重判")


def failures(report):
    """以角色四元键或门禁名区分首败，不接受缺收据、错候选等问题的豁免。"""
    for case in report["cases"]:
        for run in case["runs"]:
            if run["status"] == "fail":
                yield tuple(case["key"]), run
                break
    for gate in report["gate_records"]:
        if gate["id"] in report["gates"]["failed"]:
            yield gate["id"], gate


def retests(doc, report):
    """只索引本次实跑通过的证据。发布核对可引用已测候选的等价原件。"""
    result = {}
    for c in report["cases"]:
        if not c["selected"]:
            continue
        if c["runs"] and all(r["status"] == "pass" for r in c["runs"]):
            result[tuple(c["key"])] = c["runs"][-1]
        elif c["reuse"] and tested_at_release(doc, c["reuse"]) and c["reuse"]["inputs"] == "same":
            result[tuple(c["key"])] = c["reuse"]
    for g in report["gate_records"]:
        if g["id"] in report["gates"]["passed"] and g["id"] not in report["gates"]["resumed"]:
            result[g["id"]] = g
    return result


def prior_review(doc, report, sources, evidence):
    decisions = {}
    for row in rows(doc, "resolutions"):
        require(row.get("decision") == "fixed" and ("key" in row) != ("gate" in row)
                and ("key" in row or filled(row, "gate"))
                and filled(row, "source", "failure", "cause", "fix", "target", "retest", "review"),
                "处置须有用例键或门禁名、来源、首败、原因、修复、复验候选与原件及 SA 裁定")
        item = key_of(row) if "key" in row else row["gate"]
        require(filled(row, "batch", "source_sha256", "failure_type", "criteria"),
                "处置缺批次、来源清单摘要、失败类型或判据")
        if "by" in row:
            require("key" in row and key_of(row, "by")[0] == item[0] and filled(row, "equivalence"),
                    "更名须提供同角色新键和等价依据")
        ident = (row["source"], row["source_sha256"], item, row["failure"])
        require(ident not in decisions, "重复首败处置")
        decisions[ident] = row
    passed = retests(doc, report)
    open_items, closed, blocked = [], [], []
    for path, prior, recovering in sources:
        original = prior["plan"]["candidate"]
        unresolved = False
        for item, failed in failures(prior):
            decision = decisions.pop((original, prior["sha256"], item, failed["evidence"]), None)
            replacement = key_of(decision, "by") if decision and "by" in decision else item
            proof = passed.get(replacement)
            error = proofs.resolution_error(decision, failed, proof, prior, doc["batch"], evidence)
            if error is None:
                closed.append(dict(decision, failure_sha256=failed["native_sha256"],
                                   retest_sha256=proof["native_sha256"]))
            else:
                unresolved = True
                open_items.append({"source": original, "source_sha256": prior["sha256"],
                                   "item": replacement, "original_item": item,
                                   "failure": failed["evidence"], "reason": error,
                                   "needs_retest": not proof or proof["evidence"] == failed["evidence"]
                                   or not proofs.same_criteria(failed, proof)
                                   or bool(decision and not evidence.matches(proof))})
        if unresolved or (not recovering and prior["has_other_issues"]):
            blocked.append(original)
            report["issues"].append(f"前序候选有未核问题，须核对处置依据 {path}")
    if decisions:
        report["issues"].append("处置未匹配前序原始失败")
    report["prior_review"] = {"closed": closed, "open": open_items, "blocked": blocked,
                              "unmatched": list(decisions.values())}


def summarize(report, transferred):
    gates = report["gates"]
    undeclared = transferred.difference(report["carry_in"])
    outstanding = transferred.difference(gates["passed"])
    for name in sorted(undeclared):
        report["issues"].append(f"未声明承接门禁 {name}")
    for name in sorted(outstanding):
        report["issues"].append(f"未接回门禁 {name}")
    gates["outstanding"] = sorted(outstanding.union(gates["outstanding"]))
    gates["complete"] = gates["complete"] and not (undeclared or outstanding)
    history, prior = report["history"], report["prior_review"]
    if report["failed"]:
        execution = "failed"
    elif report["wrong_candidate"] or any(c["runs"] and c["runs"][-1]["status"] != "pass"
                                          for c in report["cases"]):
        execution = "incomplete"
    else:
        execution = "passed" if report["actual"] else "no_runs"
    report["verdict"] = {
        "execution": execution, "selected_covered": report["counts"]["covered"] == len(report["selected"]),
        "gates_complete": gates["complete"],
        "history_clear": not (report["pending"] or history["absent"] or history["unreviewed"]),
        "prior_clear": not (prior["blocked"] or prior["unmatched"]),
        "check_ok": not report["issues"], "sa_authorization": False,
    }
    reasons = defaultdict(list)
    for c in report["cases"]:
        if any(r["status"] == "fail" for r in c["runs"]):
            reasons["fail"].append(c["key"])
        elif c["selected"] and not c["reuse"]:
            status = c["runs"][-1]["status"] if c["runs"] else "missing"
            if status != "pass":
                reasons[status].append(c["key"])
    required = {row["item"] for row in prior["open"] if row["needs_retest"]}
    cases = {key for key in required if isinstance(key, tuple)}
    extra = cases - set(report["missing"]) - set(report["failed"])
    if extra:
        reasons["prior_failure"] = sorted(extra)
    report["recovery"] = {
        "run": sorted(set(report["missing"]) | set(report["failed"]) | cases),
        "by_reason": reasons,
        "reuse": report["reused"], "run_gates": sorted(set(gates["outstanding"]) | (required - cases)),
        "reused_gates": gates["resumed"], "declare": sorted(undeclared),
    }


def run(path, previous, resume=None, history=None, evidence_root=None, tested_path=None):
    doc, _ = load(path)
    require(isinstance(doc, dict), "清单须为对象")
    source, sources, transferred = None, [], set()
    evidence, tested = proofs.Evidence(evidence_root), None
    for flag, field in ((resume, "resume_sha256"), (history, "history_sha256"),
                        (tested_path, "tested_sha256")):
        require(bool(flag) == (field in doc), f"须同时提供 {field} 与对应原件")
    if tested_path:
        delivery, digest = load(tested_path)
        require(doc["tested_sha256"] == digest and doc.get("stage") == "release"
                and doc.get("new_merge") is False and filled(doc, "tested_candidate", "comparison")
                and evidence.matches(doc, "comparison", "comparison_sha256"),
                "发布核对缺原清单摘要、明确无新合入或整体比较")
        tested = reconcile(delivery, evidence=evidence)
        require(tested["plan"]["stage"] in FINAL and tested["plan"]["batch"] == doc.get("batch")
                and tested["plan"]["candidate"] == doc["tested_candidate"]
                and not tested["issues"], "已测来源不合格或非本批次交付候选")
        transferred.update(tested["carry_in"])
    if resume:
        original, digest = load(resume)
        require(doc["resume_sha256"] == digest, "恢复来源摘要不符")
        source = reconcile(original, evidence=evidence)
        source["sha256"] = digest
        require(source["plan"]["stage"] in FINAL and doc.get("stage") in FINAL
                and source["plan"]["batch"] == doc.get("batch"), "只能恢复同批次最终或独立交付步骤")
        sources.append((resume, source, True))
        transferred.update(source["carry_in"])
    baseline = []
    if history:
        baseline, digest = load(history)
        require(doc["history_sha256"] == digest and baseline, "历史基线为空或摘要不符")
    if source:
        require(original.get("history_sha256") == doc.get("history_sha256"),
                "恢复时历史基线必须一致")
    for path in previous:
        prior_doc, digest = load(path)
        prior = reconcile(prior_doc, evidence=evidence)
        prior["sha256"] = digest
        if "history_sha256" in prior_doc:
            require(prior_doc["history_sha256"] == doc.get("history_sha256"), "前序历史基线不一致")
            check_history(prior, baseline)
            if prior["history"]["absent"] or prior["history"]["unreviewed"]:
                prior["has_other_issues"] = True
        require(prior["plan"]["stage"] == "intermediate" and doc.get("stage") != "intermediate"
                and prior["plan"]["batch"] == doc.get("batch"), "只能接回同一批次的中间候选")
        sources.append((path, prior, False))
        transferred.update(gate["id"] for gate in prior["gates"]["deferred"])
    failed = {item for _, prior, _ in sources for item, _ in failures(prior)}
    report = reconcile(doc, source, failed, evidence, tested)
    if doc["stage"] == "release" and doc.get("resolutions") and not tested:
        report["issues"].append("发布时引用修复复验须提供 --tested 与整体等价证明")
    if tested:
        require(set(map(tuple, tested["selected"])) <= set(map(tuple, report["selected"]))
                and set(tested["plan"]["risks"]) == set(doc["risks"])
                and {g["id"] for g in tested["gate_records"]} <= {g["id"] for g in report["gate_records"]},
                "发布时应测范围、风险或门禁改变，须重新判定")
        require(set(map(tuple, tested["fresh"])) <= (set(map(tuple, report["fresh"])) |
                                                    set(map(tuple, report["actual"]))),
                "发布核对不能删除交付强制项")
    if source:
        check_resume(report, source, doc)
    # 即使未提供外部历史库，已出现的待核项也须在后续清单逐键给出去向。
    known = {key_of(c) for c in rows({"baseline": baseline}, "baseline")}
    for _, prior, _ in sources:
        for c in prior["cases"]:
            if c["plan"] and c["plan"].get("history") == "pending" and tuple(c["key"]) not in known:
                known.add(tuple(c["key"]))
                baseline.append(c["plan"])
    check_history(report, baseline)
    prior_review(doc, report, sources, evidence)
    summarize(report, transferred)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return int(bool(report["issues"]))
