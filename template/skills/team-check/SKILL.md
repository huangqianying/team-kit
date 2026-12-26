---
name: team-check
description: Use when SA reconciles regression evidence, test coverage and gates, or checks a returned report for out-of-scope edits, duplicate Flyway migration versions before merging a lane, whether an iteration plan has its 并行编排 section, or whether worktrees match the lanes registered in the ledger. Also documents the advisory runtime hooks (session start, file edits, subagent stop) that run on Claude Code and Codex.
---

# team-check：检查命令与运行时钩子

**检查与提醒**。不改分支、索引或工作树，不落账。整线预检用 Git 的 `merge-tree --write-tree` 生成临时树对象。运行时钩子出错放行，子代理忘记落账时最多提醒一次。

## 一、手动检查命令（SA 用）

```bash
python3 skills/team-check/team-check.py scope --base <本次派活前提交> --commits <本次提交…> [--accounted <其他已核提交…>] --allow <可写…> [--deny <禁写…>]
python3 skills/team-check/team-check.py scope --base <集成提交> --lane-head <预检线头> --allow <本线可写…> [--deny <禁写…>]
python3 skills/team-check/team-check.py migrations [--dir <迁移目录>] [--refs <集成分支> lane/<短名>]
python3 skills/team-check/team-check.py plan <迭代规划文件>
python3 skills/team-check/team-check.py lanes
python3 skills/team-check/team-check.py regression <清单.json>
```

| 命令 | 什么时候用 | 看什么 |
|---|---|---|
| `scope` | 收回报、合入预检 | 派活按指定提交核对，整线按模拟合并结果相对集成提交的净变化核对。禁写优先。普通路径匹配文件或整个子树，通配符只匹配单个路径段，递归授权用目录路径。 |
| `migrations` | 定号后、合入前 | 检查 Flyway 版本 SQL，支持 `V1__x.sql`、`V1.2__x.sql`、`V1_2__x.sql`，按数字段归一判重。给 `--refs <集成提交> <线头>` 跨分支查，缺省检查工作目录。目录默认读工程配置「目录」表的「数据库迁移」一行。 |
| `plan` | 开线工程评迭代规划或巡检 | 检查「并行编排」标题及「线的划分」「合入顺序」关键字。开工和合入条件由 SA 按《并行线》「二」「五」核对。 |
| `regression` | 合入、交付或发布核证 | 按角色、套件、用例、配置核对门禁与覆盖差集。读取清单和显式指定的本地原件，不执行工程命令，退出 0 仅说明给定清单对账一致。见[输入约定与样例](regression.md)。 |
| `handoff` | 共同交付或 AC 变更 | `python3 skills/team-check/team-check.py handoff skills/team-check/handoff-example.json`。按 [样例](handoff-example.json) 填提交、轮次与人工决定指针，`changed` 列变化 AC。按依赖展开重核项，输出首个缺口和其余引用。仅核引用，不验证决定真实性或触发阶段切换。 |
| `lanes` | 巡检、恢复会话 | 按《并行线》「三」的 SA 登记和退役记录，分别核对本地分支、工作树和登记路径。原工作树临时检出合并提交时按「五」核验。列出多出、缺失或不符项。 |

旧式 SA 登记 `开线 lane/x`、`登记 lane/x` 仍可按分支关联。原工作树 detached 时须能按合并提交第二父和集成历史唯一匹配，否则补记路径。优先读主工作树工程配置「分支与发布」的集成分支，未配置则核对主工作树 HEAD。重复登记和其他异常同时报告。普通引用不登记。允许列表、反引号及退役行末括号说明，纠错时 SA 可在原工作项重新明确登记同一条线。

派活检查的最后一个提交是交付头。SA 先核实实际交付头和派活前的 SHA。按第一父链逐个核对中间提交，遗漏或无关提交返回 2。经 SA 用其他任务回报核实归属后才能放入 `--accounted`。合并时查解冲突改动和覆盖上游的路径，正常同步不计入本次分工。整线不允许排除提交，冲突未解时返回 2。

迁移检查按相对路径去重，忽略可重复迁移 `R__*.sql`、README.md 和 .gitkeep。已确认撞号返回 1。无可识别版本、混合未知文件或读取失败时不能报通过，须用工程原生工具核对完整迁移链。

**退出码**：0 通过；1 有问题；**2 判不了——判不了 ≠ 通过**，要看输出里的原因。

## 二、运行时钩子（两个宿主自动运行）

入口只有一个：`skills/team-check/hook.py <事件>`。Claude Code 配在 `.claude/settings.json`，Codex 配在 `.codex/hooks.json`；两份配置都只写这个入口，逻辑全在脚本里（改逻辑不改配置，Codex 就不用重新信任）。

| 事件 | 做什么 |
|---|---|
| 会话开始（含恢复、清空、压缩后） | 有非终态项、待负责人裁决的事或开发线巡检发现差异时，把它们注入上下文（≤ 2,000 字符，待裁决每项一行、最新在前），都没有就不注入 |
| 写文件后 | 按**被改文件自己所在的仓库**判断（并行线工作树在工程目录之外也覆盖）：改到该仓库 `.team-kit.json` 记录的内核文件时提醒一次（同一会话同一文件只一次）；该仓库 `.githooks/project.conf` 有 `CHECK_AFTER_EDIT` 时执行它，非 0 退出才把输出注入为提醒 |
| 子代理开始 / 结束 | 只对 pm / ui / se / qa：开始时记时间；结束时若这个角色从开始以来没落过账，让它带着提醒再走一轮——落账并按「二、回报」回报后再结束（输出 `decision: block` + `reason`，两个宿主都认；只提醒一次，第二次结束直接放行） |

**覆盖范围的边界（如实说）**：
- 通过 shell 命令写文件（`sed`、重定向、`printf >`）不触发写文件后的钩子。Codex 常这样写文件。内核文件的改动在提交时还有 `.githooks/pre-commit` 兜底提醒。
- 子代理开始时记账本事件数，结束时只检查新增事件里本角色是否落账，同时开了两个同角色实例时，一个落了账，另一个也会被放过。

**Codex 第一次在本工程使用前**，要在 Codex 里执行 `/hooks` 审阅并信任本工程的钩子；`.codex/hooks.json` 内容不变就不用再信任。Claude Code 在接受工作区信任后即运行。

**工程检查挂载点**：在 `.githooks/project.conf` 加一行，例如

```bash
CHECK_AFTER_EDIT='python3 scripts/check_invariants.py'
```

被改文件的路径（相对工程根）会追加在命令后面；8 秒超时；退出 0 不提醒。只解析这一行，不 source 整个文件；行尾可以带 `#` 注释。**值必须整体加引号**：`.githooks/pre-commit` 会 source 这个文件，不加引号时等号后的命令会在每次提交时被执行。

钩子的状态文件在账本目录下的 `hooks/`（`.team-ledger/hooks/`，不入库）。
