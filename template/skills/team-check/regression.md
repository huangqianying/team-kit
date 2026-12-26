# 多轮合入与回归清单核对

按《测试规范》「三」「五」使用。SA 先固定批次、候选用途、原计划、应测库及门禁，再由工程将各自的计划、原始收据和历史判断合为一份 UTF-8 JSON。一次检查一个候选。下列命令从接入工程根目录运行，在 team-kit 仓库中给路径加 `template/` 前缀。

```bash
python3 skills/team-check/team-check.py regression skills/team-check/regression-example.json
python3 skills/team-check/test_team_check.py t_regression
```

[固定样例](regression-example.json)使用虚构提交和证据指针。SE 计划 P0+P1，另选一条受影响 P2，实跑两条、复用一条。QA 在同一组合候选独立实跑一条跨线用例。合计覆盖四项，接回一次全局覆盖率门禁。测试命令还会回放漏项、重复、历史替换、升档、提前交付与整套兜底。

## 工程配置迁移

保留原有命令，在工程配置「命令」节增补下表。下列名称、阈值和指针仅演示格式，须用本工程实际入口、原门槛和执行记录替换。未验证可拆前使用能取得所需证据的原入口。

### 验证门禁与选跑能力

| 门禁 | 生效时点 | 执行入口 | 选跑能力 | 通过判据 | 证据位置 | 无法单跑时 | 拆分核证 |
|---|---|---|---|---|---|---|---|
| build | 每次合入 | 构建 | 独立 | 退出 0 且产物对应候选 | build.log | verify | 对照记录 A |
| smoke | 每次合入 | 集成冒烟 | 独立 | 启动、关键入口读写成功 | smoke.json | verify | 对照记录 A |
| contracts | 每次合入 | check-contracts | 按 ID 和配置 | 契约全部符合 | contract.json | verify 整套 | 对照记录 A |
| coverage | 最终候选 | check-coverage | 全局 | 合并后覆盖率 ≥ 80% | coverage.json | verify 整套 | 对照记录 B |
| migration | 风险触发，有迁移 | 迁移验证 | 完整序列 | 启动、读写、升级通过 | migration.log | 原生升级演练 | 未核 |

先对同一候选回放原入口和拟拆分入口，检查命令退出码、覆盖数据、门禁判定和故障发现时点。确认拆分后才允许转交。示例中的 `contracts` 仅适用于设有该门禁的工程，固定 JSON 使用更小的门禁集。若 `verify` 是取得当次契约结果的唯一方式，中间合入也要运行它，在 `commands` 写明原因、耗时和实际范围，保留原选档，在 `runs` 中标注多跑的项。现有配置缺表或字段时 `bin/kit check` 仅提醒，不能凭表格齐全认定已验证能力。

## JSON 输入

- `batch`、`base`、`candidate`、`reason` 为批次、对照基线、被测提交和选档理由。实际工程使用可定位的提交。合入对照第一父，最终候选另记录上次放行基线，放行核对记录拟合入树对比依据。
- `stage` 取 `intermediate` 普通中间合入、`delivery` 独立交付、`final` 最终组合候选、`release` 发布前证据核对。仅在没有新合入动作时使用最后一种。用途改变时重新生成计划，保留原记录。
- `tiers` 给出本次纳入核对的角色及各自档位，角色为 `se`、`qa`，档位为 `delta`、`P0`、`P0+P1` 或 `P0+P1+P2`。SA 在最终核对时检查所需角色是否齐备。仅在增量范围无应测用例时以 `empty_reason` 说明依据。SE 在最终或发布核对时不能只做增量。
- `risks` 必填，无风险写 `[]`。`auth` 全局鉴权、`runtime` 共享运行底座、`full` 其他整套条件、`unknown` 影响无法界定，均强制本次 SE 整套。前两者另要求 QA 实跑 P0 和受影响的跨模块项。`migration` 要求迁移与独立 QA 证据，可与整套条件并列。触发性能或稳定性专项时将 `performance` 或 `stability` 加入 `risks`，缺少对应门禁也会报错。
- `cases` 导入完整的适用库及有待裁定的历史项，不能从实跑反推。四元组 `key` 按角色、套件、稳定 ID、配置排列，无独立判据的配置统一填 `default`。`level` 为 P0、P1、P2 或 `new`（新增待分级，必选）。`required:true` 追加增量必测，`fresh:true` 指定必须实跑，`cross:true` 标明必须实跑的交叉路径。库内键必须唯一。
- `history` 默认 `active`。适用性未核填 `pending`，退役填 `retired` 并给 `basis`。替代填 `replaced`、同角色新键 `by`，用 `basis` 指向等价判据与替代时的新结果。后续按新项独立选测，将本轮必测、交叉和强制实跑标记写在新项。降级或转待分级时在旧项的 `regrade` 引用复核依据，缺失时报告问题并保留原级别约束。
- `runs` 每次执行一行，按时间排列，含 `key`、`candidate`、`evidence` 指针和 `status`（`pass/fail/skip/blocked/interrupted`）。重复项以 `kind:init` 或 `kind:retry` 标明初始化或复跑，额外执行填 `reason`。首败保留给 SA 按旧失败规则复核。
- `reuse` 每条原结果给出原 `key`、原 `candidate`、`status:pass`、`evidence`、本次 `target`、`inputs` 和比对依据 `basis`。仅接受 `same`（一致）或 `unaffected`（差异无关）。夹具等变化影响用例时标 `changed` 并补跑。组内可共用比对文件，导入时展开到每个键。
- 仅 `release` 可引用同一提交已实跑的强制项。若只补交报告导致提交变化，可在顶层写 `"tested_candidate":"M2","candidate":"M3","comparison":"M2..M3#inputs"`，用 `comparison` 指向按《测试规范》§3.4 核实全部输入与判据一致的证据。整套、交叉和门禁的跨提交收据须来自 M2，指向 M3，且 `inputs:"same"`。明确要求放行时重跑的用例和门禁标 `fresh:true`，不能复用。
- `gates` 列出每个到期或拟转交门禁，含唯一 `id` 和 `when`（`merge/final/risk`）。必有 `build`、`smoke`。实际结果给出 `candidate/status/evidence`，仅 `pass` 有效。发布前引用旧门禁时补 `target/inputs/basis`，要求实跑的门禁标 `fresh:true`。风险门禁写明 `trigger`。迁移使用 `migration` 和 `qa-migration`。触发的性能或稳定性专项分别以 `performance`、`stability` 登记，并给出 `environment/load/metric/threshold`（带单位的文字），原始结果指向独立报告。未触发的专项不放入门禁列表，派活与报告中仍须记录理由。
- `commands` 每次启动记录 `command/scope/reason/queue_s/run_s`，按原始收据保留命令、实际范围、原因、排队和执行秒数。一次完整门禁由多条命令组成时仅在启动行置 `full_gate:true`。完整套件与完整门禁分别统计。无启动填空数组，未提供时完整门禁次数为 null。`wall_s` 为实测墙钟秒数，未提供则未知。并行命令耗时不能直接相加。

## 跨轮转交

例如，第一轮 M1 在本批次已完成构建和冒烟，可将最终门禁登记为：

```json
{"id":"coverage","when":"final","defer":true,"to":"M2","due":"部署前","capability":"split-report#1"}
```

有迁移时，当次完成 SE 的 `migration`，普通中间合入可按上例登记 `qa-migration`。性能与稳定性专项在触发时即声明风险，若约定后续执行，使用 `when:"risk"`，填 `trigger`、`defer:true`、`to`、`due`、`capability`，到期再提交环境、负载、实测值和阈值。转交行不填 `status`。已承接或本次强制实跑的门禁不能再转交。

组合候选在 `carry_in` 列出接回的门禁 ID，例如 `"carry_in":["coverage"]`，并补入实际收据。提前交付或取消第二轮时，在实际交付候选重新登记并核对。存在转交时用 `--previous` 逐份传入同一批次的原始中间清单。工具汇总前序转交 ID，分别检查承接声明与有效结果，缺任一项退出 1。有同名通过结果但漏填声明时，只提示未声明承接，无需因此重跑。未提供前序清单时无法发现整项遗漏。保留前序失败的独立处置依据。

```bash
python3 skills/team-check/team-check.py regression final.json --previous round1.json
```

发布核对中，若 M2 已完成转交的覆盖率验证，且顶层已给出 M2 与 M3 的整体比对证据，可引用下列门禁记录。

```json
{"id":"coverage","when":"final","candidate":"M2","target":"M3","inputs":"same","basis":"M2..M3#inputs","status":"pass","evidence":"M2/coverage.log"}
```

门禁的 `when` 只决定验证时点。所有带 `target` 的门禁都要求 `inputs:"same"`，包括承接的最终门禁和风险专项。改成无关提交、仅给出 `unaffected` 或缺整体比对的跨提交记录均不计入 `gates.passed`。普通非强制用例仍可按 §3.4 逐项证明差异无关。门禁的 `fresh` 和 `defer` 可省略，提供时只能是 JSON 布尔值 `true` 或 `false`，数字、字符串、`null` 等均退出 2。

## 输出与边界

`plan` 保留原计划，`gates` 列已满足、转交和未要求的专项，`gate_records` 保留输入。按 `by_role`、`counts` 查看统计，按 `cases` 追溯到各次结果和复用依据。重点看 `missing`、`failed`、`pending`、`extra`、`repeated`、`ungraded`、`rejected_reuse` 和 `wrong_candidate`。有首败的用例不自动计入有效通过。被拒的历史证据若已由实际结果补齐，只作提示。

退出 0 仅表示输入范围内未发现差集或未说明的问题，1 表示需补验或人工复核，2 表示输入无法判定。命令不运行测试、不读取证据链接、不自行分析产品代码或判断输入等价，不能发现未导出的用例、风险和项目门禁。SA 须核对原库、工程配置、实际候选及初始计划，按《测试规范》「五」给出结论。单角色清单、未到期门禁和负责人接受的缺口均不能自动变成整档通过或部署许可。
