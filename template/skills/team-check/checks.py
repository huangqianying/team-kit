"""team-check 与钩子共用的检查函数。不改分支、索引或工作树，不落账。整线预检会生成 Git 树对象。

口径与 `skills/team-ledger/team-ledger.py` 一致：账本按 git common-dir 定位到主工作树，
每个版本的工作项仅由 SA 主线「完成」收口。这里按同一规则重写，不 import 账本脚本。
"""
import fnmatch
import json
import os
import re
import subprocess

LANE_NAME = r"[A-Za-z0-9][A-Za-z0-9._-]*"
NOTE_PREFIX = r"^[ \t]*(?:[-*•][ \t]+)?"
LANE_OPEN = re.compile(NOTE_PREFIX + fr"并行线登记[：:][ \t]*\x60?lane/({LANE_NAME})\x60?[ \t]+"
                       r"\x60?(/[^\n\x60]+?)\x60?[ \t]*$", re.M)
# 兼容明确写了开线动作的旧 note，只识别紧随动作的分支列表。
LEGACY_OPEN = re.compile(fr"(?:^|[，；。 \t])(?:开线|登记(?:修复线)?)[：: \t]+"
                         fr"(lane/{LANE_NAME}(?:[ \t]*(?:与|、)[ \t]*lane/{LANE_NAME})*)", re.M)
LANE_RETIRED_RE = re.compile(NOTE_PREFIX + fr"并行线退役[：:][ \t]*\x60?lane/({LANE_NAME})\x60?"
                             r"[ \t]*(?:[（(][^\n]*[）)])?[ \t]*$", re.M)
LANE_GENERIC = {"worktree"}                 # 「lane/worktree」这类泛指不算登记
FLYWAY_RE = re.compile(r"^V([0-9]+(?:[._][0-9]+)*)__.+\.sql$")
CONFIG_DOC = "docs/rules/工程配置.md"


def git(repo, *args, timeout=10):
    return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, timeout=timeout)


def repo_root(start):
    r = git(start, "rev-parse", "--show-toplevel")
    return r.stdout.strip() if r.returncode == 0 else None


def ledger_dir(repo):
    """与 team-ledger.py 相同：TEAM_LEDGER_DIR 优先，否则主工作树下的 .team-ledger/。"""
    if os.environ.get("TEAM_LEDGER_DIR"):
        return os.environ["TEAM_LEDGER_DIR"]
    r = git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if r.returncode != 0 or not r.stdout.strip():
        return None
    return os.path.join(os.path.dirname(r.stdout.strip()), ".team-ledger")


def read_events(led):
    p = os.path.join(led, "ledger.jsonl") if led else None
    if not p or not os.path.exists(p):
        return []
    out = []
    with open(p, encoding="utf-8") as f:
        for line in f:
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


# ─────────── scope ───────────

def _git_output(repo, *args):
    result = git(repo, *args)
    if result.returncode:
        raise ValueError(result.stderr.strip() or f"git {args[0]} 失败，请复核提交和冲突")
    return result.stdout


def _commit(repo, ref):
    return _git_output(repo, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}").strip()


def _diff(repo, old, new):
    raw = _git_output(repo, "diff", "--no-renames", "--name-only", "-z", old, new, "--")
    return set(filter(None, raw.split("\0")))


def lane_paths(repo, base, head):
    """核合入前后的树，避免把集成分支本来就有的改动归给本线。"""
    base, head = _commit(repo, base), _commit(repo, head)
    tree = _git_output(repo, "merge-tree", "--write-tree", base, head).splitlines()[0]
    return _diff(repo, base, tree)


def changed_paths(repo, base, commits, accounted):
    """只给本次提交判越界。第一父链上已有归属的其他提交可显式排除。"""
    base = _commit(repo, base)
    own = [_commit(repo, ref) for ref in commits]
    others = {_commit(repo, ref) for ref in accounted}
    if others.intersection(own):
        raise ValueError("本次提交与其他已核提交重叠")
    history = _git_output(repo, "rev-list", "--first-parent", "--parents", f"{base}..{own[-1]}")
    parents = {}
    first_parent = None
    for line in history.splitlines():
        sha, *ps = line.split()
        parents[sha] = ps
        first_parent = ps[0] if ps else None
    if first_parent != base or not (set(own) | others) <= parents.keys():
        raise ValueError("请核实本次派活的基线和第一父链，最后一个提交须为本次交付头")
    gaps = parents.keys() - set(own) - others
    if gaps:
        raise ValueError("以下提交未核归属，请补报或核实后用 --accounted 列明：" + " ".join(sorted(gaps)))
    paths = set()
    for sha in own:
        ps = parents[sha]
        if len(ps) == 1:
            paths.update(_diff(repo, ps[0], sha))
        elif len(ps) == 2:
            # 正常同步第二父的文件不归给解冲突者。另查相对上游的覆盖（含 --ours）。
            bases = _git_output(repo, "merge-base", "--all", *ps).splitlines()
            if len(bases) != 1:
                raise ValueError(f"{sha} 合并基线不唯一")
            upstream = _diff(repo, bases[0], ps[1])
            paths.update(_diff(repo, ps[1], sha) & (upstream | _diff(repo, ps[0], sha)))
        else:
            raise ValueError(f"{sha} 需要人工核对父提交")
    return paths


def _match(path, pattern):
    if not any(c in pattern for c in "*?["):
        return path == pattern.rstrip("/") or path.startswith(pattern.rstrip("/") + "/")
    # 通配符按路径段匹配；递归授权用明确的目录前缀。
    parts, patterns = path.split("/"), pattern.split("/")
    return len(parts) == len(patterns) and all(fnmatch.fnmatchcase(p, pat) for p, pat in zip(parts, patterns))


def out_of_scope(paths, allow, deny):
    bad = []
    for p in sorted(paths):
        if any(_match(p, d) for d in deny or []):
            bad.append((p, "命中禁写范围"))
        elif not any(_match(p, a) for a in allow or []):
            bad.append((p, "不在可写范围"))
    return bad


# ─────────── migrations ───────────

def migration_dir(repo):
    p = os.path.join(repo, CONFIG_DOC)
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        for line in f:
            if line.strip().startswith("| 数据库迁移 |"):
                m = re.search(r"`([^`]+)`", line)
                return m.group(1) if m else None
    return None


def migration_dupes(repo, rel_dir, refs):
    """只对支持的 Flyway 版本文件给出通过结论，跨引用按相对路径去重。"""
    names = set()
    if refs:
        for ref in refs:
            raw = _git_output(repo, "ls-tree", "-r", "-z", "--name-only", _commit(repo, ref),
                              "--", rel_dir.rstrip("/") + "/")
            names.update(filter(None, raw.split("\0")))
    else:
        directory = os.path.join(repo, rel_dir)
        if not os.path.isdir(directory):
            raise ValueError(f"迁移目录不存在 {rel_dir}")
        def fail(error):
            raise error
        for root, _, files in os.walk(directory, onerror=fail):
            names.update(os.path.relpath(os.path.join(root, f), repo) for f in files)

    seen, unknown = {}, []
    for path in sorted(names):
        name = os.path.basename(path)
        if name in (".gitkeep", "README.md") or re.fullmatch(r"R__.+\.sql", name):
            continue
        match = FLYWAY_RE.fullmatch(name)
        if not match:
            unknown.append(path)
            continue
        parts = [int(n) for n in re.split("[._]", match[1])]
        while len(parts) > 1 and parts[-1] == 0:
            parts.pop()
        version = ".".join(map(str, parts))
        seen.setdefault(version, []).append(path)
    return {v: files for v, files in seen.items() if len(files) > 1}, unknown, bool(seen)


# ─────────── plan ───────────

def plan_missing(text):
    if not re.search(r"^#{1,6}\s.*并行编排", text, re.M):
        return ["并行编排"]
    return [k for k in ("线的划分", "合入顺序") if k not in text]


# ─────────── lanes ───────────

def registered_lanes(events):
    """按工作项记录 SA 明确登记的路径。历史路径用于发现退役后仍留在原处的 detached 工作树。"""
    registered, history = {}, {}
    for e in events:
        if not e.get("item") or e.get("role") != "sa":
            continue
        item = (e.get("version") or "_infra", e["item"])
        if not e.get("part") and e.get("status") == "完成":
            registered.pop(item, None)
            continue
        note = e.get("note") or ""
        lines = registered.setdefault(item, {})
        for group in LEGACY_OPEN.findall(note):
            for name in re.findall(fr"lane/({LANE_NAME})", group):
                if name not in LANE_GENERIC:
                    lines.setdefault(name.rstrip("."), None)
        for name, path in LANE_OPEN.findall(note):
            path = os.path.realpath(path.strip())
            lines[name] = path
            history[path] = name
        if e.get("part") and e.get("status") == "完成":
            for name in LANE_RETIRED_RE.findall(note):
                lines.pop(name, None)

    active, issues = {}, []
    for lines in registered.values():
        for name, path in lines.items():
            if name in active:
                issues.append(f"多个工作项重复登记 lane/{name}")
            else:
                active[name] = path
    return active, history, issues


def _integration_head(repo, primary):
    config = os.path.join(repo, CONFIG_DOC)
    if os.path.isfile(config):
        with open(config, encoding="utf-8") as f:
            match = re.search(r"^- \*\*集成分支\*\*[：:]\s*\x60([^\x60\s]+)\x60", f.read(), re.M)
        if match:
            return _commit(repo, "refs/heads/" + match[1])
    return primary["HEAD"]


def lanes(repo, events):
    """分开核对本地分支、工作树及其关联。集成自测允许原路径检出该线的合并提交。"""
    active, history, missing = registered_lanes(events)
    refs = git(repo, "for-each-ref", "--format=%(refname:strip=3) %(objectname)", "refs/heads/lane/")
    trees = git(repo, "worktree", "list", "--porcelain", "-z")
    if refs.returncode or trees.returncode or not trees.stdout:
        raise ValueError("读不了分支或工作树")
    branches = dict(line.split() for line in refs.stdout.splitlines())
    attached, detached = {}, {}
    records = [dict(field.partition(" ")[::2] for field in block.split("\0"))
               for block in trees.stdout.split("\0\0") if block]
    prefix = "refs/heads/lane/"
    for record in records:
        path = os.path.realpath(record["worktree"])
        if "prunable" in record or not os.path.exists(os.path.join(path, ".git")):
            continue
        ref = record.get("branch", "")
        if ref.startswith(prefix):
            attached[ref[len(prefix):]] = path
        elif "detached" in record:
            detached[path] = record["HEAD"]

    have = set(branches) | set(attached) | {history[path] for path in detached if path in history}
    extra = sorted(f"lane/{name}" for name in have - active.keys())
    # 无路径旧登记仅在唯一的候选工作树匹配时推断，不与其他线共用。
    parents = {}
    if detached and active:
        integration = _integration_head(records[0]["worktree"], records[0])
        for path, sha in detached.items():
            parent = git(repo, "rev-parse", "--verify", f"{sha}^2")
            if not parent.returncode and not git(repo, "merge-base", "--is-ancestor", sha, integration).returncode:
                parents[path] = parent.stdout.strip()
    for name, path in sorted(active.items()):
        if name not in branches:
            missing.append(f"lane/{name} 分支")
        if name in attached:
            if path and attached[name] != path:
                missing.append(f"lane/{name} 工作树路径不符，实际为 {attached[name]}")
        elif path in detached:
            if name in branches and parents.get(path) != branches[name]:
                missing.append(f"lane/{name} 工作树未检出本线的集成合并提交")
        elif path is None and name in branches:
            candidates = [p for p, parent in parents.items()
                          if parent == branches[name] and p not in history]
            if len(candidates) != 1 or list(branches.values()).count(branches[name]) != 1:
                missing.append(f"lane/{name} 工作树缺失或无法唯一关联，请补记路径")
        else:
            missing.append(f"lane/{name} 工作树")
    return extra, missing
