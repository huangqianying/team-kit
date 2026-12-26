#!/usr/bin/env python3
"""team-check 的判据。跑法：python3 skills/team-check/test_team_check.py

全程在临时目录里建 git 仓库与账本，绝不碰真实工程。
走子进程，因为被测对象包含退出码（0 通过 / 1 有问题 / 2 判不了）。
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CHECK = os.path.join(HERE, "team-check.py")
HOOK = os.path.join(HERE, "hook.py")

_fails = []


def check(name, cond, detail=""):
    print(f"  {'✓' if cond else '✗'} {name}" + (f"  [{detail}]" if not cond and detail else ""))
    if not cond:
        _fails.append(name)


def git(d, *a):
    return subprocess.run(["git", "-C", d, *a], capture_output=True, text=True, check=True).stdout.strip()


def new_repo(tmp, name="repo"):
    d = os.path.join(tmp, name)
    os.makedirs(d)
    git(d, "init", "-q")
    git(d, "config", "user.email", "t@example.invalid")
    git(d, "config", "user.name", "t")
    write(d, "README.md", "x")
    git(d, "add", ".")
    git(d, "commit", "-qm", "init")
    return d


def write(d, rel, text):
    p = os.path.join(d, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)


def commit(d, msg="c"):
    git(d, "add", "-A")
    git(d, "commit", "-qm", msg)
    return git(d, "rev-parse", "HEAD")


def ledger(tmp, events):
    led = os.path.join(tmp, "led")
    os.makedirs(led, exist_ok=True)
    with open(os.path.join(led, "ledger.jsonl"), "w", encoding="utf-8") as f:
        for e in events:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
    return led


def run(args, cwd, env_extra=None):
    env = dict(os.environ, **(env_extra or {}))
    return subprocess.run([sys.executable, CHECK, *args], cwd=cwd, env=env,
                          capture_output=True, text=True)


def out(r):
    return r.stdout + r.stderr


# ───────────────────────── team-check.py ─────────────────────────

def t_scope(tmp):
    d = new_repo(tmp)
    base = git(d, "rev-parse", "HEAD")
    write(d, "src/a.py", "a")
    write(d, "docs/b.md", "b")
    c = commit(d)
    r = run(["scope", "--base", base, "--commits", c, "--allow", "src/"], d)
    check("scope 越界 → 1 并点名", r.returncode == 1 and "docs/b.md" in out(r), out(r))
    r = run(["scope", "--base", base, "--commits", c, "--allow", "src/", "docs/"], d)
    check("scope 全在可写范围 → 0", r.returncode == 0, out(r))
    r = run(["scope", "--base", base, "--commits", c, "--allow", "src/", "docs/", "--deny", "docs/"], d)
    check("scope 命中禁写 → 1", r.returncode == 1 and "docs/b.md" in out(r), out(r))
    r = run(["scope", "--base", base, "--commits", "deadbeef", "--allow", "src/"], d)
    check("scope 提交不存在 → 2", r.returncode == 2, out(r))


def t_scope_parallel(tmp):
    d = new_repo(tmp)
    base = git(d, "rev-parse", "HEAD")
    write(d, "shared/other", "a")
    other = commit(d)
    write(d, "src/deep/用例.txt", "x")
    own = commit(d)
    args = ["scope", "--base", base, "--commits", own, "--allow", "src"]
    r = run(args, d)
    check("漏报中间提交须核实归属", r.returncode == 2 and other in out(r), out(r))
    r = run(args + ["--accounted", other], d)
    check("已核他人提交不算当前实例越界", r.returncode == 0, out(r))
    r = run(args[:-1] + ["src/*", "--accounted", other], d)
    check("星号不跨目录", r.returncode == 1 and "用例.txt" in out(r), out(r))
    r = run(["scope", "--base", base, "--lane-head", own, "--allow", "src"], d)
    check("整线核净变化不排除他人提交", r.returncode == 1 and "shared/other" in out(r), out(r))


def t_scope_merge(tmp):
    d = new_repo(tmp)
    write(d, "shared/x", "base")
    base = commit(d)
    git(d, "branch", "lane/a")
    write(d, "shared/x", "upstream")
    write(d, "unrelated", "upstream")
    up = commit(d)
    git(d, "checkout", "-q", "lane/a")
    write(d, "shared/x", "ours")
    own = commit(d)
    git(d, "merge", "--no-edit", "-X", "ours", up)
    r = run(["scope", "--base", own, "--commits", "HEAD", "--allow", "src/"], d)
    check("合并覆盖算越界，正常同步的文件不算", r.returncode == 1 and
          "shared/x" in out(r) and "unrelated" not in out(r), out(r))
    r = run(["scope", "--base", up, "--lane-head", "HEAD", "--allow", "src/"], d)
    check("合入预检核对相对集成分支的覆盖", r.returncode == 1 and "shared/x" in out(r), out(r))
    r = run(["scope", "--base", up, "--commits", own, "--allow", "shared/"], d)
    check("非第一父链的起点不可判通过", r.returncode == 2, out(r))


def t_migration_formats(tmp):
    d = new_repo(tmp)
    write(d, "db/0002_unknown.py", "x")
    args = ["migrations", "--dir", "db"]
    r = run(args, d)
    check("非 Flyway 迁移判不了", r.returncode == 2, out(r))
    write(d, "db/V1.02__a.sql", "a")
    r = run(args, d)
    check("混合格式不静默通过", r.returncode == 2, out(r))
    a = commit(d)
    os.remove(os.path.join(d, "db/V1.02__a.sql"))
    write(d, "db/V1_2__b.sql", "b")
    b = commit(d)
    r = run(args + ["--refs", a, b], d)
    check("跨提交多段版本归一判重", r.returncode == 1 and "V1.2" in out(r), out(r))


def t_migrations(tmp):
    d = new_repo(tmp)
    write(d, "db/mig/V3__a.sql", "")
    write(d, "db/mig/V3__b.sql", "")
    write(d, "db/mig/V4__c.sql", "")
    r = run(["migrations", "--dir", "db/mig"], d)
    check("migrations 重号 → 1 并点名 V3", r.returncode == 1 and "V3" in out(r), out(r))
    os.remove(os.path.join(d, "db/mig/V3__b.sql"))
    r = run(["migrations", "--dir", "db/mig"], d)
    check("migrations 无重号 → 0", r.returncode == 0, out(r))
    r = run(["migrations", "--dir", "nope"], d)
    check("migrations 目录不存在 → 2", r.returncode == 2, out(r))


def t_migration_dir_from_config(tmp):
    d = new_repo(tmp)
    write(d, "docs/rules/工程配置.md", "| 用途 | 位置 |\n|---|---|\n| 数据库迁移 | `db/mig/`（Flyway） |\n")
    write(d, "db/mig/V1__a.sql", "")
    write(d, "db/mig/V1__b.sql", "")
    r = run(["migrations"], d)
    check("migrations 从工程配置读目录", r.returncode == 1 and "db/mig" in out(r), out(r))
    e = new_repo(tmp, "noconf")
    r = run(["migrations"], e)
    check("migrations 读不到目录 → 2", r.returncode == 2, out(r))


def t_plan(tmp):
    d = new_repo(tmp)
    write(d, "p1.md", "# 规划\n## 并行编排\n1. 依赖图\n2. **线的划分**：a\n")
    r = run(["plan", "p1.md"], d)
    check("plan 缺「合入顺序」→ 1", r.returncode == 1 and "合入顺序" in out(r), out(r))
    write(d, "p2.md", "# 规划\n### 10.1 并行编排\n线的划分：a\n合入顺序：a→b\n")
    r = run(["plan", "p2.md"], d)
    check("plan 齐全 → 0", r.returncode == 0, out(r))
    write(d, "p3.md", "# 规划\n无\n")
    r = run(["plan", "p3.md"], d)
    check("plan 没有并行编排一节 → 1", r.returncode == 1 and "并行编排" in out(r), out(r))
    r = run(["plan", "nope.md"], d)
    check("plan 文件不存在 → 2", r.returncode == 2, out(r))


def t_lanes(tmp):
    d = new_repo(tmp)
    git(d, "branch", "lane/x")                      # 有分支、没登记 ⇒ 多出
    git(d, "worktree", "add", "-q", "-b", "lane/y2", os.path.join(tmp, "y2"))
    led = ledger(tmp, [
        {"ts": "2026-11-23 10:00", "role": "sa", "item": "w1", "status": "交接", "to": "se",
         "note": "开线 lane/y 与 lane/y2，工作树 ../repo.lanes/y；泛指 lane/worktree 不算"},
        {"ts": "2026-11-23 10:00", "role": "sa", "item": "w2", "status": "交接", "to": "se",
         "note": "lane/z 已合入"},
        {"ts": "2026-11-23 11:00", "role": "sa", "item": "w2", "status": "完成", "note": "收口"},
    ])
    r = run(["lanes"], d, {"TEAM_LEDGER_DIR": led})
    o = out(r)
    check("lanes 不一致 → 1", r.returncode == 1, o)
    check("多出含 lane/x", "lane/x" in o.split("缺失")[0], o)
    check("缺失含 lane/y", "lane/y" in o.split("缺失")[-1] if "缺失" in o else False, o)
    check("已登记且存在的 lane/y2 不报", "lane/y2" not in o, o)
    check("已收口工作项的 lane/z 不报", "lane/z" not in o, o)
    check("lane/worktree 泛指不报", "lane/worktree" not in o, o)


def t_lanes_retirement(tmp):
    d = new_repo(tmp)
    wt = os.path.join(tmp, "fix")
    git(d, "worktree", "add", "-q", "-b", "lane/alpha-fix1", wt)
    events = [
        {"role": "sa", "item": "w1", "status": "进行中", "note": f"并行线登记：lane/alpha {tmp}/alpha"},
        {"role": "sa", "item": "w1", "part": "拆线-alpha", "status": "完成",
         "note": "并行线退役：lane/alpha\n集成自测通过，候选可待验收"},
        {"role": "sa", "item": "w1", "status": "阻塞", "blocker_role": "owner",
         "note": f"含 lane/alpha 的候选待验收\n并行线登记：lane/alpha-fix1 {wt}"},
        {"role": "sa", "item": "测试服验收", "status": "进行中", "note": "部署候选，包含 lane/alpha"},
        {"role": "sa", "item": "依赖方", "status": "进行中", "note": "引用 lane/alpha 和 lane/old"},
        {"role": "qa", "item": "测试", "status": "进行中", "note": f"并行线登记：lane/other {wt}"},
    ]
    env = {"TEAM_LEDGER_DIR": ledger(tmp, events)}
    r = run(["lanes"], d, env)
    check("已退役的线在工作项仍待验收时不报缺失", r.returncode == 0, out(r))

    git(d, "branch", "lane/alpha")
    r = run(["lanes"], d, env)
    check("退役后遗留的同名分支报多出", r.returncode == 1 and "多出" in out(r)
          and "  lane/alpha" in out(r).splitlines() and "缺失" not in out(r), out(r))

    git(d, "branch", "-d", "lane/alpha")
    events.append({"role": "sa", "item": "w2", "status": "进行中", "note": "登记 lane/alpha"})
    events.append({"role": "qa", "item": "w2", "part": "qa", "status": "完成",
                   "note": "并行线退役：lane/alpha"})
    r = run(["lanes"], d, {"TEAM_LEDGER_DIR": ledger(tmp, events)})
    check("退役限于 SA 登记的原工作项", r.returncode == 1 and "缺失" in out(r)
          and "lane/alpha" in out(r) and "alpha-fix1" not in out(r), out(r))


def t_lanes_worktrees(tmp):
    d = new_repo(tmp)
    wt = os.path.join(tmp, "开发 线")
    git(d, "branch", "lane/a")
    env = {"TEAM_LEDGER_DIR": ledger(tmp, [
        {"role": "sa", "item": "A", "status": "进行中", "note": f"并行线登记：lane/a {wt}\n起点已确认"}])}
    r = run(["lanes"], d, env)
    check("只有分支时报工作树缺失", r.returncode == 1 and "lane/a 工作树" in out(r), out(r))
    other = os.path.join(tmp, "elsewhere")
    git(d, "worktree", "add", "-q", other, "lane/a")
    r = run(["lanes"], d, env)
    check("登记路径和实际路径不符", r.returncode == 1 and "路径不符" in out(r), out(r))
    git(d, "worktree", "move", other, wt)
    r = run(["lanes"], wt, env)
    check("路径含空格及中文，在线内检查", r.returncode == 0, out(r))
    write(wt, "a.txt", "a")
    commit(wt)
    git(d, "merge", "-q", "--no-ff", "--no-edit", "lane/a")
    sha = git(d, "rev-parse", "HEAD")
    git(wt, "checkout", "-q", "--detach", "HEAD")
    r = run(["lanes"], d, env)
    check("任意 detached 提交不算集成自测", r.returncode == 1 and "集成合并提交" in out(r), out(r))
    git(wt, "checkout", "-q", "--detach", sha)
    write(d, "b.txt", "b")
    commit(d)
    r = run(["lanes"], d, env)
    check("集成头前进后原线仍可在合并提交自测", r.returncode == 0, out(r))
    branch = git(d, "branch", "--show-current")
    write(d, "docs/rules/工程配置.md", f"- **集成分支**：`{branch}`\n")
    git(d, "checkout", "-q", "--detach", sha + "^1")
    r = run(["lanes"], d, env)
    check("主工作树临时切换后按配置核集成历史", r.returncode == 0, out(r))
    git(d, "checkout", "-q", branch)
    old = {"TEAM_LEDGER_DIR": ledger(tmp, [{"role": "sa", "item": "A", "note": "开线 lane/a"}])}
    r = run(["lanes"], d, old)
    check("旧登记可唯一关联 detached 自测工作树", r.returncode == 0, out(r))
    ledger(tmp, [{"role": "sa", "item": "A", "note": f"并行线登记：lane/a {wt}"}])
    git(d, "branch", "-d", "lane/a")
    r = run(["lanes"], d, env)
    check("只剩 detached 工作树时报分支缺失", r.returncode == 1 and "lane/a 分支" in out(r), out(r))
    git(d, "branch", "lane/a", sha + "^2")
    shutil.rmtree(wt)
    r = run(["lanes"], d, env)
    check("Git 残留工作树记录不能代替实际目录", r.returncode == 1 and "lane/a 工作树" in out(r), out(r))


# ───────────────────────── hook.py ─────────────────────────

LEDGER_SRC = os.path.join(os.path.dirname(HERE), "team-ledger", "team-ledger.py")


def kit_project(tmp, ledger_events=None):
    """装了 kit 的临时工程：.team-kit.json 记 AGENTS.md 为内核文件；账本在临时目录。"""
    d = new_repo(tmp, "proj")
    write(d, "AGENTS.md", "kernel")
    write(d, ".team-kit.json", json.dumps({"kit_version": "v0", "files": {"AGENTS.md": "x"}}))
    os.makedirs(os.path.join(d, "skills", "team-ledger"))
    shutil.copy(LEDGER_SRC, os.path.join(d, "skills", "team-ledger", "team-ledger.py"))
    led = ledger(tmp, ledger_events or [])
    return d, led


def hook(event, payload, env_extra=None, cwd=None):
    env = dict(os.environ, **(env_extra or {}))
    data = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    return subprocess.run([sys.executable, HOOK, event], input=data, cwd=cwd, env=env,
                          capture_output=True, text=True, timeout=60)


def ctx(r):
    """提醒文本：additionalContext（会话开始、写文件后）或 reason（子代理结束，decision=block）。"""
    try:
        o = json.loads(r.stdout)
    except ValueError:
        return ""
    if isinstance(o, dict) and o.get("decision") == "block":
        return o.get("reason", "")
    try:
        return o["hookSpecificOutput"]["additionalContext"]
    except (KeyError, TypeError):
        return ""


def hook_files(led):
    root = os.path.join(led, "hooks")
    return [os.path.join(a, f) for a, _, fs in os.walk(root) for f in fs] if os.path.isdir(root) else []


def t_hook_bad_input_is_silent(tmp):
    d, led = kit_project(tmp)
    env = {"TEAM_LEDGER_DIR": led}
    for ev in ("SessionStart", "PostToolUse", "SubagentStart", "SubagentStop"):
        for bad in ("", "{", json.dumps({"cwd": d})):
            r = hook(ev, bad, env, cwd=d)
            check(f"{ev} 输入「{bad[:8]}」→ 退出 0", r.returncode == 0, r.stderr)
            check(f"{ev} 输入「{bad[:8]}」→ 不输出", r.stdout.strip() == "", r.stdout)
    check("坏输入不留状态文件", hook_files(led) == [], str(hook_files(led)))


def t_session_start_injects_ledger(tmp):
    evs = [{"ts": "2026-11-23 10:00", "role": "se", "item": "条目甲", "status": "进行中", "phase": "dev"}]
    evs += [{"ts": "2026-11-23 10:00", "role": "se", "item": f"填充{i}", "status": "进行中"} for i in range(40)]
    d, led = kit_project(tmp, evs)
    r = hook("SessionStart", {"cwd": d, "session_id": "s1", "hook_event_name": "SessionStart", "source": "startup"},
             {"TEAM_LEDGER_DIR": led}, cwd=d)
    c = ctx(r)
    check("SessionStart 注入非终态项", "条目甲" in c or "填充" in c, r.stdout + r.stderr)
    check("SessionStart 注入 ≤ 2000 字符", 0 < len(c) <= 2000, str(len(c)))


def t_session_start_outside_kit_project(tmp):
    d = new_repo(tmp)
    led = ledger(tmp, [{"ts": "2026-11-23 10:00", "role": "se", "item": "x", "status": "进行中"}])
    r = hook("SessionStart", {"cwd": d, "session_id": "s1", "source": "startup"}, {"TEAM_LEDGER_DIR": led}, cwd=d)
    check("没装 kit 的仓库不注入", r.returncode == 0 and r.stdout.strip() == "", r.stdout)


def t_kernel_edit_warns_once_per_session(tmp):
    d, led = kit_project(tmp)
    env = {"TEAM_LEDGER_DIR": led}
    p = {"cwd": d, "session_id": "s9", "hook_event_name": "PostToolUse", "tool_name": "Edit",
         "tool_input": {"file_path": os.path.join(d, "AGENTS.md")}}
    r1 = hook("PostToolUse", p, env, cwd=d)
    check("改内核文件 → 提醒", "内核文件" in ctx(r1) and "AGENTS.md" in ctx(r1), r1.stdout + r1.stderr)
    r2 = hook("PostToolUse", p, env, cwd=d)
    check("同一会话同一文件只提醒一次", r2.stdout.strip() == "", r2.stdout)
    q = dict(p, tool_input={"file_path": os.path.join(d, "README.md")})
    r3 = hook("PostToolUse", q, env, cwd=d)
    check("改普通文件不提醒", r3.stdout.strip() == "", r3.stdout)


def t_codex_apply_patch_paths(tmp):
    d, led = kit_project(tmp)
    patch = (f"*** Begin Patch\n*** Update File: {d}/AGENTS.md\n@@\n-kernel\n+k2\n"
             f"*** Add File: {d}/docs/new.md\n+new\n*** End Patch")
    p = {"cwd": d, "session_id": "c1", "hook_event_name": "PostToolUse", "tool_name": "apply_patch",
         "tool_input": {"command": patch}}
    r = hook("PostToolUse", p, {"TEAM_LEDGER_DIR": led}, cwd=d)
    check("Codex apply_patch 解析出内核文件并提醒", "AGENTS.md" in ctx(r) and "docs/new.md" not in ctx(r),
          r.stdout + r.stderr)


def t_check_after_edit(tmp):
    import time
    d, led = kit_project(tmp)
    env = {"TEAM_LEDGER_DIR": led}
    p = {"cwd": d, "session_id": "k1", "hook_event_name": "PostToolUse", "tool_name": "Write",
         "tool_input": {"file_path": os.path.join(d, "README.md")}}
    write(d, ".githooks/project.conf", "HOOK_CRED_HINT='x'\nCHECK_AFTER_EDIT='sh -c \"echo bad; exit 1\"'\n")
    r = hook("PostToolUse", p, env, cwd=d)
    check("工程检查失败 → 提醒含输出", "bad" in ctx(r), r.stdout + r.stderr)
    write(d, ".githooks/project.conf", "CHECK_AFTER_EDIT='sh -c \"echo fine; exit 0\"'\n")
    r = hook("PostToolUse", p, env, cwd=d)
    check("工程检查通过 → 不提醒", r.stdout.strip() == "", r.stdout)
    write(d, ".githooks/project.conf", "CHECK_AFTER_EDIT='sh -c \"sleep 20\"'\n")
    t0 = time.time()
    r = hook("PostToolUse", p, env, cwd=d)
    check("工程检查超时 8 秒左右返回、退出 0", r.returncode == 0 and time.time() - t0 < 15, f"{time.time() - t0:.1f}s")


def t_subagent_stop_reminds_once(tmp):
    d, led = kit_project(tmp)
    env = {"TEAM_LEDGER_DIR": led}
    base = {"cwd": d, "session_id": "s1"}
    hook("SubagentStart", dict(base, hook_event_name="SubagentStart", agent_id="a1", agent_type="se"), env, cwd=d)
    stop = dict(base, hook_event_name="SubagentStop", agent_id="a1", agent_type="se", stop_hook_active=False)
    r = hook("SubagentStop", stop, env, cwd=d)
    check("SE 没落账就结束 → 提醒", "还没有落账" in ctx(r), r.stdout + r.stderr)
    r = hook("SubagentStop", dict(stop, stop_hook_active=True), env, cwd=d)
    check("stop_hook_active 时不再提醒", r.stdout.strip() == "", r.stdout)
    hook("SubagentStart", dict(base, hook_event_name="SubagentStart", agent_id="a2", agent_type="se"), env, cwd=d)
    subprocess.run([sys.executable, os.path.join(d, "skills/team-ledger/team-ledger.py"), "append",
                    "--role", "se", "--item", "w", "--status", "进行中"], cwd=d,
                   env=dict(os.environ, TEAM_LEDGER_DIR=led, TEAM_LEDGER_GIT_DIR=d), capture_output=True)
    r = hook("SubagentStop", dict(stop, agent_id="a2"), env, cwd=d)
    check("SE 落过账 → 不提醒", r.stdout.strip() == "", r.stdout)
    hook("SubagentStart", dict(base, agent_id="again", agent_type="se"), env, cwd=d)
    r = hook("SubagentStop", dict(stop, agent_id="again"), env, cwd=d)
    check("同分钟上一棒的事件不能替本棒落账", "还没有落账" in ctx(r), out(r))
    hook("SubagentStart", dict(base, hook_event_name="SubagentStart", agent_id="a3", agent_type="Explore"), env, cwd=d)
    r = hook("SubagentStop", dict(stop, agent_id="a3", agent_type="Explore"), env, cwd=d)
    check("非团队角色不提醒", r.stdout.strip() == "", r.stdout)
    check("结束后不留开始时间文件", [f for f in hook_files(led) if "/agents/" in f] == [], str(hook_files(led)))


def t_session_start_lanes_first(tmp):
    evs = [{"ts": "2026-11-23 10:00", "role": "pm", "item": f"等裁决很长的工作项名字{i}", "status": "阻塞",
            "blocker_role": "owner", "blocker": "等负责人裁定一段相当长的说明文字" * 12} for i in range(30)]
    evs.append({"role": "sa", "item": "w", "status": "交接", "note": "开线 lane/missing-x"})
    d, led = kit_project(tmp, evs)
    git(d, "branch", "lane/unregistered-x")
    r = hook("SessionStart", {"cwd": d, "session_id": "s", "source": "startup"}, {"TEAM_LEDGER_DIR": led}, cwd=d)
    c = ctx(r)
    check("会话开始提示已登记的缺失项", "lane/missing-x" in c, c[:300])
    check("长账本下「未登记的线」仍在注入里", "lane/unregistered-x" in c, c[-300:])
    check("注入仍 ≤ 2000 字符", len(c) <= 2000, str(len(c)))


def t_lanes_hook(tmp):
    d, led = kit_project(tmp)
    wt = os.path.join(tmp, "w")
    git(d, "worktree", "add", "-q", "-b", "lane/x", wt)
    git(d, "branch", "lane/other")
    record = {"role": "sa", "item": "w1", "version": "v1", "status": "交接",
              "note": f"- 并行线登记：\x60lane/x\x60 \x60{wt}\x60"}
    evs = [record, dict(record, version="v2"), dict(record, role="qa", status="完成")]
    env = {"TEAM_LEDGER_DIR": ledger(tmp, evs)}
    r = run(["lanes"], d, env)
    check("重复登记和未登记同时报", r.returncode == 1 and "重复登记" in out(r)
          and "lane/other" in out(r), out(r))
    r = hook("SessionStart", {"cwd": d, "session_id": "s"}, env, cwd=d)
    check("重复登记不吞会话告警", "重复登记" in ctx(r) and "lane/other" in ctx(r), ctx(r))
    git(d, "branch", "-d", "lane/other")
    evs.append(dict(record, version="v2", status="完成", note="收口"))
    ledger(tmp, evs)
    r = run(["lanes"], d, env)
    check("同名跨版本收口及 QA 完成不误收活线", r.returncode == 0, out(r))
    git(d, "worktree", "remove", wt)
    git(d, "branch", "-d", "lane/x")
    evs.append(dict(record, part="retire", status="完成", note="并行线退役：\x60lane/x\x60（已合入）"))
    ledger(tmp, evs)
    r = run(["lanes"], d, env)
    check("容许退役标记的反引号及括号", r.returncode == 0, out(r))


def t_lane_worktree_edit(tmp):
    d, led = kit_project(tmp)
    commit(d, "kit")
    wt = os.path.join(tmp, "proj.lanes", "a")
    git(d, "worktree", "add", "-q", "-b", "lane/a", wt)
    p = {"cwd": d, "session_id": "lw", "hook_event_name": "PostToolUse", "tool_name": "Edit",
         "tool_input": {"file_path": os.path.join(wt, "AGENTS.md")}, "agent_type": "se", "agent_id": "x"}
    r = hook("PostToolUse", p, {"TEAM_LEDGER_DIR": led}, cwd=d)
    check("线工作树里改内核文件也提醒", "AGENTS.md" in ctx(r), r.stdout + r.stderr)


def t_subagent_stop_continues_via_block(tmp):
    d, led = kit_project(tmp)
    env = {"TEAM_LEDGER_DIR": led}
    hook("SubagentStart", {"cwd": d, "agent_id": "b1", "agent_type": "qa"}, env, cwd=d)
    r = hook("SubagentStop", {"cwd": d, "agent_id": "b1", "agent_type": "qa", "stop_hook_active": False}, env, cwd=d)
    try:
        o = json.loads(r.stdout)
    except ValueError:
        o = {}
    check("子代理结束提醒用 decision=block + reason（两个宿主都支持）",
          o.get("decision") == "block" and "还没有落账" in o.get("reason", ""), r.stdout)


def t_migrations_refs(tmp):
    d = new_repo(tmp)
    write(d, "db/mig/V1__a.sql", "")
    commit(d, "v1")
    git(d, "checkout", "-q", "-b", "lane/a")
    write(d, "db/mig/V2__lane.sql", "")
    commit(d, "lane")
    git(d, "checkout", "-q", "-")
    write(d, "db/mig/V2__main.sql", "")
    commit(d, "main")
    main = git(d, "rev-parse", "--abbrev-ref", "HEAD")
    r = run(["migrations", "--dir", "db/mig"], d)
    check("单看集成分支查不出跨分支撞号（说明为何需要 --refs）", r.returncode == 0, out(r))
    r = run(["migrations", "--dir", "db/mig", "--refs", main, "lane/a"], d)
    check("--refs 对照两边查出 V2 撞号", r.returncode == 1 and "V2" in out(r), out(r))


def t_migrations_refs_missing_dir(tmp):
    """目录在所有分支上都不存在 ⇒ 判不了（退 2），不能报「无重复」。只在一边存在照常判。"""
    d = new_repo(tmp)
    write(d, "db/mig/V1__a.sql", "")
    commit(d, "v1")
    git(d, "branch", "lane/a")
    main = git(d, "rev-parse", "--abbrev-ref", "HEAD")
    r = run(["migrations", "--dir", "db/nope", "--refs", main, "lane/a"], d)
    check("--refs 目录都不存在 → 判不了退 2", r.returncode == 2 and "判不了" in out(r), out(r))
    git(d, "checkout", "-q", "--orphan", "lane/empty")
    git(d, "rm", "-rq", "--cached", ".")
    write(d, "x.txt", "")
    git(d, "add", "x.txt")
    commit(d, "empty")
    git(d, "checkout", "-q", "-f", main)
    r = run(["migrations", "--dir", "db/mig", "--refs", main, "lane/empty"], d)
    check("--refs 只在一边存在 → 照常判、无重复退 0", r.returncode == 0, out(r))


def t_session_start_owner_via_to(tmp):
    evs = [{"ts": "2026-11-23 10:00", "role": "sa", "item": "请负责人验收", "status": "待评审", "to": "owner"},
           {"ts": "2026-11-23 10:00", "role": "sa", "item": "等他裁", "status": "阻塞", "blocker_role": "owner",
            "blocker": "x"}]
    d, led = kit_project(tmp, evs)
    r = hook("SessionStart", {"cwd": d, "session_id": "s1", "hook_event_name": "SessionStart", "source": "startup"},
             {"TEAM_LEDGER_DIR": led}, cwd=d)
    c = ctx(r)
    check("待评审 --to owner 出现在会话注入里", "请负责人验收" in c, c)
    check("阻塞 → owner 只出现一次", c.count("等他裁") == 1, c)


def t_session_start_owner_newest_first(tmp):
    """待裁决多时，注入只放得下前几行：每项一行、最新的在前，新交给负责人的不能被老项挤掉。"""
    evs = [{"ts": f"2026-11-0{i} 10:00", "role": "sa", "item": f"老项{i}", "status": "阻塞",
            "blocker_role": "owner", "blocker": "很长的卡点" * 5} for i in range(1, 10)]
    evs.append({"ts": "2026-11-21 12:40", "role": "sa", "item": "最新交给负责人", "status": "待评审", "to": "owner"})
    d, led = kit_project(tmp, evs)
    r = hook("SessionStart", {"cwd": d, "session_id": "s1", "hook_event_name": "SessionStart", "source": "startup"},
             {"TEAM_LEDGER_DIR": led}, cwd=d)
    c = ctx(r)
    check("最新交给负责人的项在注入里", "最新交给负责人" in c, c[:600])
    check("注入里的待裁决每项一行（不带卡点行）", "卡点：" not in c, c[:600])
    check("注入里最新的排在最前", c.find("最新交给负责人") < c.find("老项9") < c.find("老项8") if "老项8" in c else False, c[:600])


def t_seen_file_corrupt_still_warns(tmp):
    d, led = kit_project(tmp)
    os.makedirs(os.path.join(led, "hooks"), exist_ok=True)
    open(os.path.join(led, "hooks", "seen-cz.json"), "w").write("[\"AGE")
    p = {"cwd": d, "session_id": "cz", "tool_name": "Edit", "tool_input": {"file_path": os.path.join(d, "AGENTS.md")}}
    r = hook("PostToolUse", p, {"TEAM_LEDGER_DIR": led}, cwd=d)
    check("状态文件写坏仍提醒", "AGENTS.md" in ctx(r), r.stdout + r.stderr)


def t_check_after_edit_trailing_comment(tmp):
    d, led = kit_project(tmp)
    write(d, ".githooks/project.conf", "CHECK_AFTER_EDIT='sh -c \"echo bad2; exit 1\"'  # 工程检查\n")
    p = {"cwd": d, "session_id": "tc", "tool_name": "Write", "tool_input": {"file_path": os.path.join(d, "README.md")}}
    r = hook("PostToolUse", p, {"TEAM_LEDGER_DIR": led}, cwd=d)
    check("CHECK_AFTER_EDIT 行尾带注释也能执行", "bad2" in ctx(r), r.stdout + r.stderr)


def t_notebook_path(tmp):
    d, led = kit_project(tmp)
    p = {"cwd": d, "session_id": "nb", "tool_name": "NotebookEdit",
         "tool_input": {"notebook_path": os.path.join(d, "AGENTS.md")}}
    r = hook("PostToolUse", p, {"TEAM_LEDGER_DIR": led}, cwd=d)
    check("NotebookEdit 的 notebook_path 也能识别", "AGENTS.md" in ctx(r), r.stdout + r.stderr)


def t_handoff(tmp):
    with open(os.path.join(HERE, "handoff-example.json"), encoding="utf-8") as f:
        doc = json.load(f)

    def inspect(data, rc):
        with open(os.path.join(tmp, "sample.json"), "w", encoding="utf-8") as f:
            json.dump(data, f)
        result = run(["handoff", "sample.json"], tmp)
        check("共同交付回放", result.returncode == rc, out(result)[:100])
        return json.loads(result.stdout)
    check("引用齐备仍不签发授权", inspect(doc, 0)["authorization"] is False)
    impact = inspect(dict(doc, changed=["B"]), 1)
    check("只重核第二轮与交叉项", impact["recheck"] == ["B", "X"] and impact["references"] == ["A"])
    check("线内缺评审时交叉项也未齐备",
          inspect(dict(doc, acs=dict(doc["acs"], B=dict(doc["acs"]["B"], sa_review=""))), 1)
          ["recheck"] == ["B", "X"])
    for key in ("scope", "shape", "deployment", "version", "acceptance", "main"):
        check("缺确认或交付不越过 " + key, inspect({k:v for k,v in doc.items() if k != key}, 1)["waiting"] == key)
    doc["rounds"]["two"]["candidate"] = "M1"
    check("两轮核同一部署", inspect(doc, 1)["gaps"] == ["round.two"])


def t_regression(tmp):
    """以公开 CLI 回放同批次的门禁、覆盖与历史判据。"""
    from copy import deepcopy

    with open(os.path.join(HERE, "regression-example.json"), encoding="utf-8") as f:
        final = json.load(f)

    def sha(data):
        return hashlib.sha256(json.dumps(data).encode()).hexdigest()

    def native(row, criteria="AC1"):
        path = os.path.join(tmp, row["evidence"].split("#")[0])
        os.makedirs(os.path.dirname(path), exist_ok=True)
        data = row["evidence"].split("#")[0].encode()
        with open(path, "wb") as f:
            f.write(data)
        row.update(criteria=criteria, native_sha256=hashlib.sha256(data).hexdigest())

    for entry in final["runs"] + final["gates"]:
        native(entry)

    def replay(doc, rc, previous=None, *, resume=None, history=None, tested=None):
        def save(name, data):
            with open(os.path.join(tmp, name), "w", encoding="utf-8") as f:
                json.dump(data, f)
            return name
        doc = deepcopy(doc)
        extra = ["--evidence-root", tmp]
        for flag, data in (("resume", resume), ("history", history), ("tested", tested)):
            if data is not None:
                name = save(flag + ".json", data)
                with open(os.path.join(tmp, name), "rb") as f:
                    doc.setdefault(flag + "_sha256", hashlib.sha256(f.read()).hexdigest())
                extra += ["--" + flag, name]
        args = ["regression", save("check.json", doc)] + extra
        if previous:
            for index, prior in enumerate(previous if isinstance(previous, list) else [previous]):
                args += ["--previous", save(f"prior-{index}.json", prior)]
        r = run(args, tmp)
        check(f"regression {doc['stage']} 返回 {rc}", r.returncode == rc, out(r)[:300])
        return json.loads(r.stdout) if rc != 2 else {}

    first = deepcopy(final)
    first.update(stage="intermediate", base="M0", candidate="M1", tiers={"se": "delta"},
                 carry_in=[], cases=[dict(first["cases"][0], required=True)],
                 runs=[dict(first["runs"][0], candidate="M1", evidence="M1/submit")],
                 reuse=[], commands=first["commands"][:-1], wall_s=12, reason="两轮共同交付，范围明确")
    for gate in first["gates"][:2]:
        gate.update(candidate="M1", evidence="M1/" + gate["id"])
    first["gates"][2] = dict(id="coverage", when="final", defer=True, to="M2", due="部署前",
                             capability="split-report#1")
    a, b = replay(first, 0), replay(final, 0, first)
    broken = deepcopy(first)
    broken["runs"][0]["status"] = broken["gates"][1]["status"] = "fail"
    native(broken["runs"][0])
    native(broken["gates"][1])
    resolved = deepcopy(final)
    review = dict(source="M1", target="M2", cause="折行", fix="fix1", review="SA#1", decision="fixed",
                  batch="B1", source_sha256=sha(broken), failure_type="assertion", criteria="AC1")
    resolved["resolutions"] = [
        dict(review, key=first["runs"][0]["key"], failure="M1/submit", retest="M2/tests#submit"),
        dict(review, gate="smoke", failure="M1/smoke", retest="M2/smoke")]
    closed = replay(resolved, 0, broken)
    check("R1 用例与冒烟分别关闭", len(closed["prior_review"]["closed"]) == 2
          and closed["verdict"]["prior_clear"] and not closed["verdict"]["sa_authorization"])
    # 两个前序分别绑定来源清单。第二条通过不能关闭第一条。
    ac12 = deepcopy(first)
    ac12.update(candidate="M1b", cases=[dict(final["cases"][2], required=True)])
    for g in ac12["gates"][:2]:
        g.update(candidate="M1b", evidence="M1b/" + g["id"])
    failed = dict(final["runs"][1], candidate="M1b", status="fail", evidence="M1b/AC12")
    native(failed)
    ac12["runs"] = [failed]
    both_done = deepcopy(resolved)
    both_done["resolutions"].append(dict(review, source="M1b", source_sha256=sha(ac12),
        key=failed["key"], failure="M1b/AC12", cause="AC12 旧定位", fix="fix2", retest="M2/tests#export"))
    replay(both_done, 0, [broken, ac12])
    replay(dict(both_done, resolutions=both_done["resolutions"][2:]), 1, [broken, ac12])
    replay(dict(both_done, carry_in=[]), 1, [broken, ac12])
    wrong = deepcopy(both_done)
    wrong["runs"][1]["threshold"] = "relaxed"
    replay(wrong, 1, [broken, ac12])
    wrong = deepcopy(both_done)
    wrong["runs"][1]["native_sha256"] = "f"*64
    replay(wrong, 1, [broken, ac12])
    os.remove(os.path.join(tmp, "M1b/AC12"))
    replay(both_done, 1, [broken, ac12])
    native(failed)
    renamed = deepcopy(resolved)
    renamed["cases"][0]["key"][2] = renamed["runs"][0]["key"][2] = "renamed"
    renamed["resolutions"][0].update(by=renamed["cases"][0]["key"], equivalence="AC1#mapping")
    replay(renamed, 0, broken)
    del renamed["resolutions"][0]["equivalence"]
    replay(renamed, 2, broken)
    latency = deepcopy(final)
    latency["runs"][0].update(status="fail", metric="753 ms", threshold="750 ms")
    latency["runs"].append(dict(latency["runs"][0], kind="retry", status="pass", metric="725 ms"))
    check("保留超限首败和同候选重试", replay(latency, 1)["counts"]["failed"] == 1)
    for field in ("failure", "source", "target", "retest", "batch", "source_sha256", "criteria"):
        invalid = deepcopy(resolved)
        invalid["resolutions"][0][field] = "wrong"
        replay(invalid, 1, broken)
    replay(resolved, 1)
    replay(dict(resolved, resolutions=resolved["resolutions"][:1]), 1, broken)
    replay(dict(resolved, resolutions=resolved["resolutions"] * 2), 2, broken)
    replay(dict(resolved, resolutions=[dict(resolved["resolutions"][0], decision="waive")]), 2, broken)
    invalid = deepcopy(resolved)
    invalid["resolutions"][0]["key"][-1] = "other"
    replay(invalid, 1, broken)
    invalid = deepcopy(resolved)
    invalid["reuse"].append(dict(invalid["runs"].pop(0), target="M2", inputs="same", basis="old"))
    replay(invalid, 1, broken)
    invalid = deepcopy(broken)
    invalid["gates"].pop(0)
    replay(resolved, 1, invalid)
    pending = dict(key=["qa", "archive", "old", "default"], level="P0", history="pending")
    historic = dict(resolved, cases=resolved["cases"] + [pending])
    status = replay(historic, 1, broken, history=[pending])
    check("R2 执行和门禁通过仍可有待核，恢复无需重跑", status["verdict"] == dict(
          execution="passed", selected_covered=True, gates_complete=True, history_clear=False,
          prior_clear=True, check_ok=False, sa_authorization=False) and not status["recovery"]["run"])
    check("R3 历史键不能消失", replay(final, 1, history=[pending])["history"]["absent"] == [pending["key"]])
    retired = dict(pending, history="retired", basis="AC#retired")
    replay(dict(final, cases=final["cases"] + [retired]), 0, history=[pending])
    prior_pending = dict(first, tiers={"se":"delta","qa":"delta"}, empty_reason="无 QA 增量",
                         cases=first["cases"] + [pending])
    replay(final, 1, prior_pending)
    replay(dict(final, cases=final["cases"] + [retired]), 0, prior_pending)
    replay(dict(final, cases=final["cases"] + [dict(retired, level="P2")]), 1, history=[pending])
    replay(dict(final, history_sha256="wrong"), 2, history=[pending])
    replay(final, 2, history=[pending, pending])
    replay(final, 1, history=[final["cases"][0]])
    registered = deepcopy(final)
    registered["cases"][0]["basis"] = "AC#1"
    replay(registered, 0, history=[final["cases"][0]])

    # 旧步骤的覆盖率已过，Web 有失败，另有一个未启动的用例。
    source = deepcopy(final)
    source["reuse"] = []
    source["runs"][0]["status"] = "fail"
    source["cases"][2]["key"][1] = source["runs"][1]["key"][1] = "java"
    with open(os.path.join(tmp, "inputs"), "wb") as f:
        f.write(b"java-v1")
    source["gates"][2].update(input_sha256=hashlib.sha256(b"java-v1").hexdigest(),
                              input_file="inputs", suites=[["se","java"]], reuse_policy="config#Java")
    restart = deepcopy(final)
    restart["cases"][2]["key"][1] = "java"
    restart.update(candidate="M2b", reuse=[], resolutions=[
        dict(review, source="M2", source_sha256=sha(source), target="M2b", key=source["runs"][0]["key"],
             failure="M2/tests#submit", retest="M2b/submit")])
    for r in restart["runs"] + restart["gates"][:2]:
        r.update(candidate="M2b", evidence="M2b/" + (r["id"] if "id" in r else r["key"][2]))
        native(r)
    restart["runs"].append(dict(key=final["cases"][1]["key"], candidate="M2b", status="pass",
                                 evidence="M2b/retry"))
    restart["runs"].pop(1)
    link = dict(target="M2b", inputs="same", basis="M2..M2b#inputs")
    restart["gates"][2] = dict(source["gates"][2], **link)
    restart["reuse"] = [dict(source["runs"][1], **link)]
    resumed = replay(restart, 0, first, resume=source)
    check("R4 仅复用原始最终门禁，R5 按键恢复", resumed["recovery"]["reused_gates"] == ["coverage"]
          and resumed["counts"]["covered"] == 4 and resumed["counts"]["reused"] == 1)
    replay(restart, 1, first)
    for state in ("skip", "fail", "interrupted"):
        bad_source = deepcopy(source)
        bad_source["runs"][1]["status"] = state
        decision = replay(restart, 1, resume=bad_source)["gates"]["decisions"][0]
        check("独立套件缺有效实跑，拒绝复用 " + state, not decision["accepted"] and decision["reason"])
    for field in ("input_file", "native_sha256", "suites"):
        invalid = deepcopy(restart)
        del invalid["gates"][2][field]
        replay(invalid, 1, resume=source)
    tampered = deepcopy(restart)
    tampered["gates"][2]["input_file"] = "M1/submit"
    replay(tampered, 1, resume=source)
    changed = deepcopy(restart)
    changed["cases"][2]["affected"] = True
    check("受影响 Java 任务使原套件证明失效",
          not replay(changed, 1, resume=source)["gates"]["decisions"][0]["accepted"])
    replay(dict(restart, resume_sha256="bad"), 2, resume=source)
    replay(restart, 2, resume=dict(source, batch="other"))
    replay(restart, 2, resume=first)
    for change in (dict(input_sha256="b"*64), dict(input_sha256=""), dict(reuse_policy="other"),
                   dict(candidate="wrong"), dict(evidence="wrong"), dict(inputs="unaffected"),
                   dict(fresh=True), dict(target="wrong"), dict(threshold="new")):
        invalid = deepcopy(restart)
        invalid["gates"][2].update(change)
        check("R4 失效时列出需要重跑的门禁",
              "coverage" in replay(invalid, 1, resume=source)["recovery"]["run_gates"])
    for change in (dict(status="fail"), dict(fresh=True), dict(target="M2")):
        old = deepcopy(source)
        old["gates"][2].update(change)
        replay(restart, 1, resume=old)
    for risk in ("auth", "runtime", "full", "unknown", "migration"):
        deny = replay(dict(restart, risks=[risk]), 1, resume=source)
        check("R4 升档不复用覆盖率", "coverage" not in deny["gates"]["passed"])
    invalid = deepcopy(restart)
    invalid["gates"][0] = dict(source["gates"][0], **link)
    replay(invalid, 1, resume=source)
    invalid = deepcopy(restart)
    invalid["reuse"][0]["evidence"] = "other"
    check("R5 原件不匹配回到实跑", replay(invalid, 1, resume=source)["recovery"]["run"]
          == [source["runs"][1]["key"]])
    invalid = deepcopy(restart)
    invalid["runs"].pop()
    check("R5 未启动项单独恢复", replay(invalid, 1, resume=source)["recovery"]["run"]
          == [final["cases"][1]["key"]])
    invalid = deepcopy(restart)
    invalid["reuse"].append(dict(source["runs"][0], status="pass", **link))
    invalid["runs"].pop(0)
    replay(invalid, 1, resume=source)
    replay(dict(restart, resolutions=[]), 1, resume=source)
    replay(dict(restart, history_sha256="missing"), 2, resume=source)
    replay(dict(restart, cases=restart["cases"][:-1]), 2, resume=source)
    invalid = deepcopy(restart)
    invalid["cases"][3]["cross"] = False
    replay(invalid, 2, resume=source)
    check("R5 已实跑、未启动和失败分列",
          replay(source, 1)["recovery"]["by_reason"] ==
          {"fail": [source["runs"][0]["key"]], "missing": [final["cases"][1]["key"]]})
    release = deepcopy(final)
    release.update(stage="release", commands=[], wall_s=0)
    release["reuse"] += [dict(r, target="M2", inputs="same", basis="tree#1") for r in release["runs"]]
    release["runs"] = []
    c = replay(release, 0)
    check("AC1 两轮各自构建冒烟，覆盖率集中执行一次，发布复用", a["gates"]["passed"] == ["build", "smoke"]
          and a["gates"]["deferred"][0]["id"] == "coverage" and "coverage" in b["gates"]["passed"]
          and b["command_counts"]["check-coverage"] == 1 and not c["commands"]
          and [r["full_gate_count"] for r in (a, b, c)] == [0, 1, 0]
          and c["counts"]["reused"] == 4 and c["counts"]["runs"] == 0)
    docs = deepcopy(release)
    docs.update(candidate="M3", tested_candidate="M2", comparison="M2..M3#docs-only")
    for proof in docs["gates"] + docs["reuse"]:
        proof.update(target="M3", inputs="same", basis="M2..M3#inputs")
    check("AC1 纯文档提交保留交叉用例证据", replay(docs, 0)["counts"]["reused"] == 4)
    replay(docs, 0, first)
    replay(dict(docs, resolutions=resolved["resolutions"]), 1, broken)
    with open(os.path.join(tmp, "comparison"), "wb") as f:
        f.write(b"docs only")
    attested = dict(deepcopy(docs), comparison="comparison", new_merge=False,
                    comparison_sha256=hashlib.sha256(b"docs only").hexdigest())
    replay(dict(attested, resolutions=resolved["resolutions"]), 0, broken, tested=resolved)
    actual = deepcopy(final)
    for sample in (actual, attested):
        sample["cases"][0]["must_run"] = "delivery"
        sample["gates"][2]["must_run"] = "delivery"
    replay(attested, 0, tested=actual)
    replay(attested, 1)
    replay(dict(attested, new_merge=True), 2, tested=actual)
    replay(dict(attested, tested_sha256="bad"), 2, tested=actual)
    replay(dict(attested, comparison_sha256="bad"), 2, tested=actual)
    for row, index in (("cases",0), ("gates",2)):
        rerun = deepcopy(attested)
        rerun[row][index]["must_run"] = "release"
        replay(rerun, 1, tested=actual)
        rerun[row][index]["fresh"] = False
        replay(rerun, 2, tested=actual)
    invalid = deepcopy(docs)
    invalid["reuse"][1]["candidate"] = "unrelated"
    replay(dict(invalid, resolutions=resolved["resolutions"]), 1, broken)
    for change in (dict(candidate="unrelated"), dict(candidate="unrelated", inputs="unaffected"),
                   dict(candidate="unrelated", when="merge"), dict(candidate="unrelated", fresh=True),
                   dict(candidate="unrelated", when="risk", trigger="AC"),
                   dict(inputs="unaffected"), dict(target="other"), dict(fresh=True)):
        invalid = deepcopy(docs)
        invalid["gates"][2].update(change)
        check(f"K1 错误收据不得计入已接回门禁 {change}",
              "coverage" not in replay(invalid, 1, first)["gates"]["passed"])
    standalone = deepcopy(docs)
    standalone["carry_in"] = []
    standalone["gates"][2]["candidate"] = "unrelated"
    check("K1 无前序文件也要核对最终门禁来源",
          "coverage" not in replay(standalone, 1)["gates"]["passed"])
    no_comparison = dict(docs, comparison="")
    check("K1 强制门禁跨提交复用需要整体比对",
          "coverage" not in replay(no_comparison, 1)["gates"]["passed"])
    ordinary = deepcopy(docs)
    ordinary["reuse"][0]["inputs"] = "unaffected"
    check("K1 非强制用例保留局部复用", replay(ordinary, 0)["counts"]["reused"] == 4)
    for flag in ("fresh", "defer"):
        for value in (0, 1, "", None):
            malformed = deepcopy(docs)
            malformed["gates"][2][flag] = value
            replay(malformed, 2)
    valid_flags = deepcopy(docs)
    valid_flags["gates"][2].update(fresh=False, defer=False)
    replay(valid_flags, 0, first)
    malformed_prior = deepcopy(first)
    malformed_prior["gates"][2]["defer"] = 1
    replay(final, 2, malformed_prior)
    docs["risks"] = ["full"]
    check("AC1 整套不能混入更早的普通收据", replay(docs, 1)["counts"]["missing"] == 1)
    docs["reuse"][0].update(candidate="M2", evidence="M2/full#retry")
    checked = replay(docs, 0)
    check("AC1 已测候选与发布树等价，无新增启动", checked["full_gate_count"] == 0
          and len(checked["gates"]["passed"]) == 3 and checked["counts"]["covered"] == 4)
    replay(dict(docs, comparison=""), 1)
    replay(dict(docs, stage="final"), 1)
    docs["cases"][0]["fresh"] = True
    docs["gates"][0]["fresh"] = True
    explicit = replay(docs, 1)
    check("显式要求发布时实跑不能由历史证据抵扣", explicit["counts"]["missing"] == 1
          and "build" not in explicit["gates"]["passed"])
    original = deepcopy(first)
    original["gates"][2] = dict(id="coverage", when="merge", candidate="M1",
                                 status="pass", evidence="M1/full")
    original.update(wall_s=32, commands=original["commands"] + [dict(command="check-coverage", scope="global",
                                             reason="旧入口", queue_s=2, run_s=20, full_gate=True)])
    old = replay(original, 0)
    new = replay(first, 0)
    check("AC9 固定样例对照命令、计时和最终覆盖；不推算并行墙钟",
          old["full_gate_count"] + b["full_gate_count"] == 2
          and new["full_gate_count"] + b["full_gate_count"] == 1
          and old["wall_s"] == 32 and new["wall_s"] == 12 and b["wall_s"] == 30
          and old["covered"] == new["covered"] and b["counts"]["covered"] == 4
          and b["commands"][-1]["queue_s"] == 2 and b["commands"][-1]["run_s"] == 20)
    for stage in ("delivery", "final"):
        changed = deepcopy(first)
        changed.update(stage=stage, tiers={"se": "P0"})
        check("AC2 独立交付或取消后续轮，不能继续转交", replay(changed, 1)["issues"])
        changed["gates"][2] = dict(id="coverage", when="final", candidate="M1",
                                   status="pass", evidence="M1/full")
        changed["carry_in"] = ["coverage"]
        replay(changed, 0, first)
    undeclared = dict(final, carry_in=[])
    check("K2 实跑通过仍需显式登记承接，区别于未执行",
          replay(undeclared, 1, first)["issues"] == ["未声明承接门禁 coverage"])
    second = deepcopy(first)
    second["candidate"] = "M1b"
    for proof in second["gates"][:2] + second["runs"]:
        proof["candidate"] = "M1b"
    second["gates"].append(dict(first["gates"][2], id="audit"))
    both = deepcopy(final)
    both["gates"].append(dict(final["gates"][2], id="audit"))
    check("K2 汇总多份前序转交并去重",
          replay(dict(both, carry_in=[]), 1, [first, second])["issues"]
          == ["未声明承接门禁 audit", "未声明承接门禁 coverage"])
    both["carry_in"].append("audit")
    replay(both, 0, [first, second])
    missing_result = deepcopy(final)
    missing_result["gates"].pop()
    issues = replay(missing_result, 1, first)["issues"]
    check("K2 已声明但未接回", "未接回门禁 coverage" in issues
          and not any("未声明" in issue for issue in issues))
    absent = deepcopy(final)
    absent["gates"].pop()
    absent["carry_in"] = []
    check("AC2 遗漏整个承接行也能查出", "未接回" in str(replay(absent, 1, first)["issues"]))
    for field in ("capability", "to", "due"):
        bad = deepcopy(first)
        del bad["gates"][2][field]
        replay(bad, 1)
    for risk in ("auth", "unknown", "runtime"):
        high = deepcopy(first)
        high.update(risks=[risk], tiers={"se": "delta", "qa": "delta"})
        high["cases"] += [dict(key=["se","core","edge","default"], level="P2"),
                          dict(key=["qa","flows","login","default"], level="P0"), final["cases"][-1]]
        report = replay(high, 1)
        check("AC3 整套 SE 及受影响 QA 必须实跑，门禁不可转交", not report["gates"]["deferred"]
              and report["by_role"]["se"]["fresh"] == 2
              and report["by_role"]["qa"]["fresh"] == (1 if risk == "unknown" else 2))
    more = deepcopy(final)
    extra = ["se","core","other","default"]
    more["cases"].append(dict(key=extra, level="P2"))
    more["runs"].append(dict(key=extra, candidate="M2", status="pass", evidence="M2/full#other",
                             reason="架构门禁无法单跑"))
    more["commands"] = [dict(command="verify", scope="full", reason="架构门禁无法单跑",
                             queue_s=5, run_s=30)]
    enlarged = replay(more, 0)
    check("AC4 保留原档、额外执行及整套耗时", enlarged["extra"] == [extra]
          and enlarged["plan"]["tiers"]["se"] == "P0+P1" and enlarged["commands"] == more["commands"])
    del more["runs"][-1]["reason"]
    replay(more, 1)

    browser = deepcopy(final)
    browser.update(tiers={"se":"P0+P1"}, cases=[], runs=[], reuse=[])
    for i, level in enumerate(["P0"]*94 + ["P1"]*140 + ["P2"]*86 + ["new"]*3):
        key = ["se","browser",str(i),"desktop"]
        browser["cases"].append(dict(key=key, level=level, required=234 <= i < 246))
        if i < 246 or i >= 320:
            browser["runs"].append(dict(key=key, candidate="M2", status="pass", evidence=f"log#{i}"))
    browser["runs"].append(dict(browser["runs"][0], kind="init", evidence="shard2#0"))
    counts = replay(browser, 0)["counts"]
    check("AC5 独立覆盖 249，实跑 250，未选 74，待分级 3",
          [counts[k] for k in ("selected","covered","runs","unselected","ungraded","repeated")]
          == [249,249,250,74,3,1], counts)

    bad = deepcopy(final)
    bad["runs"].insert(0, dict(bad["runs"][0], status="fail", evidence="first"))
    bad["runs"][1]["kind"] = "retry"
    bad["runs"][2]["status"] = "skip"
    bad["reuse"][0]["inputs"] = "changed"
    gaps = replay(bad, 1)
    check("AC6 首败不被复跑覆盖，跳过和夹具变化仍有缺口", gaps["counts"]["failed"] == 1
          and gaps["counts"]["missing"] == 2 and len(gaps["rejected_reuse"]) == 1
          and gaps["statuses"] == {"pass":2, "fail":1, "skip":1})
    history = deepcopy(final)
    old = ["qa","flows","old","owner"]
    history["cases"].append(dict(key=old, level="P1", history="pending"))
    history["reuse"].append(dict(key=old, candidate="M0", status="pass", evidence="archive"))
    check("AC7 仅有历史通过，适用性待核", replay(history, 1)["pending"] == [old])
    history["cases"][-1].update(history="replaced", by=history["cases"][3]["key"], basis="same AC")
    replay(history, 0)
    history["runs"].pop()
    check("AC7 替代缺新结果不可通过", replay(history, 1)["by_role"]["qa"]["missing"] == 1)
    history["cases"][-1]["by"] = history["cases"][0]["key"]
    replay(history, 2)
    for source in (first, final):
        replaced = deepcopy(source)
        active = ["se", "core", "new-edge", "default"]
        replaced["cases"] += [dict(key=["se","core","old-edge","default"], level="P2",
                                   history="replaced", by=active, basis="mapping#result"),
                              dict(key=active, level="P2")]
        check("AC7 未命中档位的替代项不扩大范围", active in replay(replaced, 0)["unselected"])
        replaced["cases"][-1]["required"] = True
        check("替代项自身命中增量仍须验证", active in replay(replaced, 1)["missing"])
    for risk in ("auth", "runtime"):
        downgraded = deepcopy(final)
        downgraded["risks"] = [risk]
        downgraded["runs"].append(dict(key=final["cases"][1]["key"], candidate="M2",
                                       evidence="M2/full#retry", status="pass"))
        key = ["qa", "flows", "new-login", "owner"]
        downgraded["cases"] += [dict(key=old, level="P0", history="replaced", by=key,
                                     basis="same AC"), dict(key=key, level="P1")]
        downgraded["reuse"] = [dict(final["reuse"][0], key=key)]
        check("AC3 未经复核的 P0 降级不能绕过强制实跑", key in replay(downgraded, 1)["missing"])
        downgraded["cases"][-2]["regrade"] = "review#updated-risk"
        replay(downgraded, 0)
        downgraded["cases"][-1]["level"] = "P0"
        check("AC3 新项自身 P0 仍需实跑", key in replay(downgraded, 1)["missing"])
    for index, value in ((0,"qa"), (1,"other"), (3,"other")):
        other = deepcopy(final)
        other["reuse"][0]["key"][index] = value
        check("角色、套件与配置不可串用", replay(other, 1)["counts"]["missing"] == 1)
    wrong = deepcopy(final)
    wrong["runs"][0]["candidate"] = "M0"
    replay(wrong, 1)
    dup = deepcopy(final)
    dup["runs"].append(dup["runs"][0])
    replay(dup, 1)
    dup["cases"].append(dup["cases"][0])
    replay(dup, 2)
    perf = deepcopy(final)
    perf["risks"] = ["performance"]
    check("AC8 触发但漏报专项不能算本次不要求", "performance" in str(replay(perf, 1)["issues"]))
    perf["gates"].append(dict(id="performance", when="risk", trigger="NFR-query",
                              candidate="M2", status="pass", evidence="M2/query",
                              environment="bench", load="20 clients", metric="P95 15ms", threshold="20ms"))
    check("AC8 普通发布无专项，查询 NFR 只触发性能", len(b["gates"]["not_required"]) == 2
          and replay(perf, 0)["gates"]["not_required"] == ["stability"])
    del perf["gates"][-1]["threshold"]
    replay(perf, 1)
    for state in ("blocked", "interrupted"):
        stopped = deepcopy(final)
        stopped["runs"][0]["status"] = state
        check(f"{state} 不能抵扣", replay(stopped, 1)["counts"]["missing"] == 1)
    forced = deepcopy(final)
    forced["cases"][1]["fresh"] = True
    check("当前强制项不能复用历史证据", replay(forced, 1)["counts"]["missing"] == 1)
    mismatch = deepcopy(final)
    mismatch["reuse"][0]["target"] = "different"
    replay(mismatch, 1)
    mismatch = deepcopy(final)
    mismatch["gates"][0].update(candidate="M1", target="M2", basis="same", inputs="same")
    check("合入时不能复用旧构建", "build" in str(replay(mismatch, 1)["issues"]))
    mismatch = deepcopy(first)
    mismatch["risks"] = ["migration"]
    faults = str(replay(mismatch, 1)["issues"])
    check("迁移与独立验证必须登记", "缺门禁 migration" in faults and "缺门禁 qa-migration" in faults)
    for risk, name in (("migration", "qa-migration"), ("performance", "performance"),
                       ("stability", "stability")):
        prior, current = deepcopy(first), deepcopy(final)
        prior["risks"] = current["risks"] = [risk]
        gate = dict(id=name, when="final" if risk == "migration" else "risk", trigger="AC#1")
        if risk == "migration":
            for plan in (prior, current):
                plan["gates"].append(dict(id="migration", when="merge", candidate=plan["candidate"],
                                          status="pass", evidence="db#upgrade"))
        prior["gates"].append(dict(prior["gates"][2], **gate))
        check(f"{name} 到期前明确转交", len(replay(prior, 0)["gates"]["deferred"]) == 2)
        check(f"不得漏接 {name}", "未接回" in str(replay(final, 1, prior)["issues"]))
        current["carry_in"].append(name)
        result = dict(gate, candidate="M2", status="pass", evidence="M2#result")
        current["gates"].append(result)
        if risk != "migration":
            replay(current, 1, prior)
            result.update(environment="bench", load="10 clients", metric="10ms", threshold="20ms")
        else:
            bad = deepcopy(prior)
            bad["gates"][-2] = dict(bad["gates"][2], id="migration")
            replay(bad, 1)
        replay(current, 0, prior)
        replay(dict(prior, stage="delivery"), 1)
    incomplete = deepcopy(final)
    incomplete["cases"] = incomplete["runs"] = incomplete["reuse"] = []
    incomplete.update(empty_reason="无记录")
    replay(incomplete, 1)
    other_batch = dict(first, batch="other")
    replay(final, 2, other_batch)
    replay(dict(final, risks=["???"]), 2)
    with open(os.path.join(tmp, "duplicate.json"), "w", encoding="utf-8") as f:
        f.write('{"runs":[],"runs":[]}')
    duplicate = run(["regression", "duplicate.json"], tmp)
    check("重复 JSON 字段须拒绝，不能覆盖原结果",
          duplicate.returncode == 2 and "重复 JSON 字段" in out(duplicate))


ALL = [t_handoff, t_regression, t_scope_parallel, t_scope_merge, t_migration_formats, t_lanes_hook, t_scope, t_migrations, t_migration_dir_from_config, t_plan, t_lanes, t_lanes_retirement, t_lanes_worktrees,
       t_hook_bad_input_is_silent, t_session_start_injects_ledger, t_session_start_outside_kit_project,
       t_kernel_edit_warns_once_per_session, t_codex_apply_patch_paths, t_check_after_edit,
       t_subagent_stop_reminds_once, t_session_start_lanes_first, t_lane_worktree_edit,
       t_subagent_stop_continues_via_block, t_migrations_refs, t_seen_file_corrupt_still_warns,
       t_check_after_edit_trailing_comment, t_notebook_path, t_migrations_refs_missing_dir,
       t_session_start_owner_via_to, t_session_start_owner_newest_first]


def main():
    names = sys.argv[1:]
    for fn in ALL:
        if names and fn.__name__ not in names:
            continue
        print(f"\n{fn.__name__}")
        tmp = tempfile.mkdtemp(prefix="team-check-test-")
        try:
            fn(tmp)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    print()
    if _fails:
        print(f"✗ {len(_fails)} 条判据不通过：")
        for name in _fails:
            print(f"    {name}")
        sys.exit(1)
    print("✓ 全部通过")


if __name__ == "__main__":
    main()
