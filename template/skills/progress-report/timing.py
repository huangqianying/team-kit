#!/usr/bin/env python3
"""从既有账本行、命令收据和交付事件生成只读进度快照。"""
import argparse
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
import sys


def require(ok, message):
    if not ok:
        raise ValueError(message)


def minutes(value):
    if value is None:
        return None
    require(type(value) in (float, int) and math.isfinite(value) and value >= 0, "分钟数无效")
    return value * 60


def union(intervals):
    total, last = 0, None
    for start, end in sorted(intervals):
        left = max(start, last) if last else start
        total += max(0, (end - left).total_seconds())
        last = max(left, end)
    return total


def span(start, end):
    if start is None or end is None:
        return None
    require(end >= start, "结束早于起点")
    return (end - start).total_seconds()


def stamp(value):
    return value.isoformat() if value is not None else None


def forecast(tasks):
    """依赖含资源串行约束。未给剩余估算的路径不按零计算。"""
    pending, paths = set(tasks), {}
    while pending:
        ready = {k for k in pending if all(p in paths for p in tasks[k]["after"])}
        require(ready, "任务依赖未知或成环")
        for k in sorted(ready):
            task = tasks[k]
            parents = [paths[p] for p in task["after"]]
            require(not task["done"] or all(tasks[p]["done"] for p in task["after"]),
                    "前置任务未完成却已登记后续完成")
            if task["done"]:
                paths[k] = (0, [])
            elif task["remaining_s"] is None or any(v is None for v in parents):
                paths[k] = None
            else:
                cost, chain = max(parents, default=(0, []))
                paths[k] = cost + task["remaining_s"], chain + [k]
        pending -= ready
    if not paths or any(p is None for p in paths.values()):
        return None, None
    return max(paths.values())


def snapshot(plan, ledger=(), receipts=(), report=None):
    offset = float(os.environ.get("TEAM_LEDGER_UTC_OFFSET", "8"))
    require(-12 <= offset <= 14, "账本时区无效")
    zone = timezone(timedelta(hours=offset))
    for field in ("batch", "candidate", "version"):
        require(isinstance(plan.get(field), str) and plan[field].strip(), "缺 " + field)

    def at(value):
        if value is None:
            return None
        if isinstance(value, dict):
            index = value["line"]
            require(type(index) is int and 1 <= index <= len(ledger), "账本行号无效")
            row = ledger[index - 1]
            require(row["version"] == plan["version"] and row["item"] == value["item"]
                    and all(row.get(k) == v for k, v in value.items() if k != "line"),
                    "账本行与事件引用不符")
            dt = datetime.strptime(row["ts"], "%Y-%m-%d %H:%M").replace(tzinfo=zone)
        else:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            require(dt.tzinfo, "非账本时间须带时区")
        return dt.astimezone(timezone.utc)

    request, work = at(plan.get("request")), at(plan.get("first_work"))
    deployed, ready = at(plan.get("deployed")), at(plan.get("ready"))
    production, now = at(plan.get("production")), at(plan.get("as_of"))
    budget = minutes(plan.get("budget_min"))
    intervals, tasks, unknown, used = defaultdict(list), {}, set(), set()
    starts = [x for x in (request, work) if x]
    for row in plan.get("tasks", []):
        name, role, kind = row["id"], row["role"], row["kind"]
        require(all(isinstance(s, str) and s.strip() for s in (name, role, kind))
                and name not in tasks, "任务重复或缺任务字段")
        if "command" in row:
            i = row["command"]
            require(type(i) is int and 1 <= i <= len(receipts) and i not in used,
                    "命令不存在或重复引用")
            used.add(i)
            cmd = receipts[i - 1]
            require(cmd.get("batch", plan["batch"]) == plan["batch"], "命令跨批次")
            start, end = at(cmd.get("start")), at(cmd.get("end"))
        else:
            start, end = at(row.get("start")), at(row.get("end"))
        if start:
            starts.append(start)
        if start and end:
            span(start, end)
            intervals[kind].append((start, end))
        else:
            unknown.add(kind)
        after = row.get("after", [])
        require(isinstance(after, list) and all(isinstance(k, str) for k in after), "依赖应为任务列表")
        tasks[name] = dict(role=role, kind=kind, start=stamp(start), end=stamp(end),
                           exit=cmd.get("exit") if "command" in row else None,
                           done=bool(start and end), after=after, blocker=row.get("blocker"),
                           remaining_s=minutes(row.get("remaining_min")))
    start = min(starts) if request else None
    if deployed:
        span(start, deployed)
    if deployed and ready:
        span(deployed, ready)
    if ready:
        require(all(end <= ready for group in intervals.values() for _, end in group),
                "测试服交付时点早于必需任务结束")
    if production and ready:
        span(ready, production)
    if now:
        require(all(t <= now for t in starts + [d for d in (deployed, ready, production) if d])
                and all(end <= now for group in intervals.values() for _, end in group),
                "快照含未来实测事件")
    elapsed, wall = span(start, ready or now), span(start, ready)
    remaining = budget - elapsed if budget is not None and elapsed is not None else None
    estimate, path = forecast(tasks)
    next_tasks = [k for k, t in tasks.items() if not t["done"] and all(tasks[p]["done"] for p in t["after"])]
    eta = now + timedelta(seconds=estimate) if now and path else None
    evidence = "unknown"
    if report is not None:
        source = report["plan"]
        require(source["batch"] == plan["batch"] and source["candidate"] == plan["candidate"],
                "发布核对不属于本批次候选")
        verdict = report.get("verdict", {})
        if report.get("issues") or verdict.get("check_ok") is False:
            evidence = "rejected"
        elif (source["stage"] == "release" and report.get("issues") == []
              and all(verdict.get(k) is True for k in
                      ("check_ok", "gates_complete", "history_clear", "prior_clear", "selected_covered"))):
            evidence = "checked"
    outcome = "unknown"
    if wall is not None and budget is not None:
        if wall > budget or evidence == "rejected":
            outcome = "missed"
        elif deployed and evidence == "checked" and not unknown and tasks:
            outcome = "within_budget"
    return dict(batch=plan["batch"], candidate=plan["candidate"], start=stamp(start),
                deployed=stamp(deployed), ready=stamp(ready), release_evidence=evidence,
                budget_s=budget, elapsed_s=elapsed, remaining_s=remaining, delivery_s=wall,
                production_s=span(start, production), outcome=outcome,
                overrun_risk=None if remaining is None else remaining < 0 or
                (estimate > remaining if estimate is not None else None),
                tasks=tasks, critical_path=path, next_tasks=next_tasks, eta=stamp(eta),
                by_kind_s={k: None if k in unknown else union(intervals[k])
                           for k in sorted(intervals.keys() | unknown)},
                observed_union_s=union(i for group in intervals.values() for i in group) if intervals else None,
                authorization=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    for opt in ("ledger", "commands", "report"):
        parser.add_argument("--" + opt, type=Path)
    args = parser.parse_args()
    try:
        plan = json.loads(args.plan.read_text(encoding="utf-8"))
        ledger = [json.loads(line) for line in args.ledger.read_text(encoding="utf-8").splitlines()] if args.ledger else []
        receipts = json.loads(args.commands.read_text(encoding="utf-8")) if args.commands else []
        report = json.loads(args.report.read_text(encoding="utf-8")) if args.report else None
        if isinstance(receipts, dict):
            receipts = receipts["commands"]
        print(json.dumps(snapshot(plan, ledger, receipts, report), ensure_ascii=False, indent=2))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
        print("无法核对计时", exc, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
