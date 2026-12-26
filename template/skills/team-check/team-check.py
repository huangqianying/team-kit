#!/usr/bin/env python3
"""SA 手动运行的检查命令（不改工作树）。用法见同目录 SKILL.md。

退出码：0 通过 / 1 有问题 / 2 判不了（判不了 ≠ 通过）。
"""
import argparse
import os
import sys
import subprocess

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import checks  # noqa: E402


def _repo(args):
    root = checks.repo_root(args.repo or os.getcwd())
    if not root:
        print("[team-check] 判不了：当前目录不在 git 仓库里")
        sys.exit(2)
    return root


def cmd_scope(args):
    repo = _repo(args)
    if args.lane_head:
        if args.accounted:
            raise ValueError("整线检查不能排除提交")
        paths = checks.lane_paths(repo, args.base, args.lane_head)
    else:
        paths = checks.changed_paths(repo, args.base, args.commits, args.accounted)
    bad = checks.out_of_scope(paths, args.allow, args.deny)
    if bad:
        print(f"[team-check] {len(bad)} 个路径越界（共改动 {len(paths)} 个）：")
        for p, why in bad:
            print(f"  {p}  {why}")
        sys.exit(1)
    print(f"[team-check] 无越界（共改动 {len(paths)} 个路径）")


def cmd_migrations(args):
    repo = _repo(args)
    rel = args.dir or checks.migration_dir(repo)
    if not rel:
        print(f"[team-check] 判不了：没给 --dir，{checks.CONFIG_DOC} 里也没有「数据库迁移」一行")
        sys.exit(2)
    dupes, unknown, found = checks.migration_dupes(repo, rel, args.refs)
    if unknown:
        print("[team-check] 未识别的迁移文件，请用工程迁移工具核对：" + "、".join(unknown))
    if dupes:
        print(f"[team-check] {rel} 有重复的迁移版本号：")
        for v, names in sorted(dupes.items()):
            print(f"  V{v}: {', '.join(names)}")
        sys.exit(1)
    if unknown or not found:
        raise ValueError(f"{rel} 未能完整识别 Flyway 版本，须用工程迁移工具核验")
    print(f"[team-check] {rel} Flyway 迁移版本号无重复")


def cmd_plan(args):
    repo = _repo(args)
    p = args.file if os.path.isabs(args.file) else os.path.join(os.getcwd(), args.file)
    if not os.path.exists(p):
        p = os.path.join(repo, args.file)
    if not os.path.exists(p):
        print(f"[team-check] 判不了：文件不存在 {args.file}")
        sys.exit(2)
    with open(p, encoding="utf-8") as f:
        missing = checks.plan_missing(f.read())
    if missing:
        print(f"[team-check] {args.file} 缺：{'、'.join(missing)}（docs/rules/并行线.md「二」）")
        sys.exit(1)
    print(f"[team-check] {args.file} 并行编排齐全")


def cmd_lanes(args):
    repo = _repo(args)
    led = checks.ledger_dir(repo)
    try:
        extra, missing = checks.lanes(repo, checks.read_events(led))
    except ValueError as e:
        print(f"[team-check] 判不了：{e}")
        sys.exit(2)
    if extra:
        print("[team-check] 多出（有分支或工作树，无仍有效的登记）：")
        for x in extra:
            print(f"  {x}")
    if missing:
        print("[team-check] 缺失或不符（分支、工作树或集成自测提交）：")
        for x in missing:
            print(f"  {x}")
    if extra or missing:
        sys.exit(1)
    print("[team-check] 分支、工作树与开发线登记一致")


def main():
    ap = argparse.ArgumentParser(prog="team-check.py")
    ap.add_argument("--repo", default=None, help="仓库路径（默认当前目录所在仓库）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scope", help="核对提交改动是否越出可写范围")
    s.add_argument("--base", required=True)
    mode = s.add_mutually_exclusive_group(required=True)
    mode.add_argument("--commits", nargs="+", help="派活提交，最后一个为交付头")
    mode.add_argument("--lane-head", help="整线预检，--base 指定集成提交")
    s.add_argument("--accounted", nargs="+", default=[], help="已核属其他派活的提交，仅限 --commits")
    s.add_argument("--allow", nargs="+", required=True)
    s.add_argument("--deny", nargs="*", default=[])
    m = sub.add_parser("migrations", help="Flyway 迁移版本号是否重复")
    m.add_argument("--dir", default=None)
    m.add_argument("--refs", nargs="+", default=None,
                   help="合入前用：把这些分支（如 <集成分支> lane/<短名>）的迁移文件合在一起判重")
    p = sub.add_parser("plan", help="迭代规划是否有并行编排")
    p.add_argument("file")
    sub.add_parser("lanes", help="工作树与账本登记的线是否一致")
    h = sub.add_parser("handoff", help="回放共同交付的 AC 依赖和确认缺口")
    h.add_argument("file")
    r = sub.add_parser("regression", help="按候选核对回归清单、门禁与证据")
    r.add_argument("file", help="工程导出的 JSON 清单")
    r.add_argument("--previous", action="append", default=[], help="同批次中间候选的清单，可重复")
    r.add_argument("--resume", help="同批次前次最终或独立交付尝试的原始清单")
    r.add_argument("--history", help="独立的历史用例基线 JSON 数组")
    r.add_argument("--evidence-root", help="验证原生结果和输入清单的本地证据根目录")
    r.add_argument("--tested", help="发布核对时的原始交付清单")
    args = ap.parse_args()
    try:
        if args.cmd == "handoff":
            import handoff
            sys.exit(handoff.run(args.file))
        if args.cmd == "regression":
            import regression
            sys.exit(regression.run(args.file, args.previous, args.resume, args.history,
                                    args.evidence_root, args.tested))
        {"scope": cmd_scope, "migrations": cmd_migrations, "plan": cmd_plan, "lanes": cmd_lanes}[args.cmd](args)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        print(f"[team-check] 判不了：{error}")
        sys.exit(2)


if __name__ == "__main__":
    main()
