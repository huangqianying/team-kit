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

所有带 `target` 的门禁都要求 `inputs:"same"`。发布核对时，无关提交、仅给出 `unaffected` 或缺整体比对的跨提交记录均不计入 `gates.passed`。普通非强制用例仍可按 §3.4 逐项证明差异无关。门禁的 `fresh` 和 `defer` 可省略，提供时只能是 JSON 布尔值 `true` 或 `false`，数字、字符串、`null` 等均退出 2。

## 修复、恢复和历史核对

### 实跑时点和原件

用例和门禁可指定 `must_run:"delivery"`（候选实跑）或 `must_run:"release"`（放行时还要重跑）。受影响项标 `affected:true`，按候选必跑处理。`required` 只扩大选例。旧 `fresh:true` 保留放行重跑语义，不和 `must_run` 并用。旧版清单仍按原核对方式读取。新增证明不足时不开放新的复用路径。

涉及修复处置、恢复或显式交付凭据时传 `--evidence-root <目录>`，原始 `runs`、门禁及对应复用行给出 `criteria`、`evidence` 和 `native_sha256`。指针为证据根目录内的文件，可加 `#原生ID`。核对文件非空、路径边界与 SHA-256，修改判据、阈值、环境或负载不视为等价。工程仍须核实原生 ID、语义和来源真实性。

发布时引用显式交付必跑项或首败复验需传 `--tested <交付清单>`。在发布清单写 `tested_candidate`、`tested_sha256`（原清单文件摘要）、`new_merge:false`、`comparison`（整体比对文件路径）及 `comparison_sha256`。同批次已测来源须核对通过，提交变化仅限全部输入和判据一致的场景。仍须逐份传入 `--previous`。放行时强制项不能走复用。发现实际新合入时重新生成合入计划。

原有命令可继续使用。以下参数按需组合，输入均为工程导出的原件。先在新目录保存重判后的计划和已有收据，核对差集。工程按差集补验后，用新文件再核一次，不覆盖首轮结果。

```bash
python3 skills/team-check/team-check.py regression M2b.json --previous M1.json \
  --resume M2.json --history history.json --evidence-root ./evidence
```

- `--previous` 逐份传中间步骤，检查转交与前序问题。`--resume` 传同批次的一次 `final` 或 `delivery` 原始清单，当前也必须是这两类之一。两种来源分别提供，互不替代。恢复时在当前清单写 `resume_sha256`，值为该原始清单文件字节的 SHA-256 小写十六进制摘要。保留原风险、应测范围、强制项、门禁及其时点。范围需要缩小时重新判定。
- `--history` 传独立冻结的原库数组，每行至少有 `key` 和原 `level`，当前清单用 `history_sha256` 绑定文件摘要。基线与摘要须成对提供。基线中的键在当前 `cases` 中必须逐一出现，适用项写 `basis`，改级另写 `regrade`，退役和替代沿用原规则。历史未决项保留 `pending`。已绑定的基线随批次保持一致。未传基线时只核对已导出内容，恢复时另反查原步骤的待核项。

### 首败复验

在新清单顶层 `resolutions` 逐项记录。下例中 M1 同时出现用例和冒烟失败。即使两者同因，也须分别核对。

```json
[
  {"source":"M1","key":["se","core","submit","default"],"failure":"M1/submit",
   "batch":"B1","source_sha256":"<M1原清单摘要>","failure_type":"assertion","criteria":"AC1",
   "cause":"保存后未刷新","fix":"fix1","target":"M2","retest":"M2/tests#submit",
   "decision":"fixed","review":"SA#1"},
  {"source":"M1","gate":"smoke","failure":"M1/smoke",
   "batch":"B1","source_sha256":"<M1原清单摘要>","failure_type":"smoke","criteria":"AC1",
   "cause":"保存后未刷新","fix":"fix1","target":"M2","retest":"M2/smoke",
   "decision":"fixed","review":"SA#1"}
]
```

`source` 和 `failure` 指向原步骤的候选与首次失败的 `evidence`。`fix` 指向修复提交，`review` 指向 SA 的核证结论。只接受 `fixed`，同一来源和原件按四元键或门禁名唯一登记。`target`、`retest` 须与当前候选同键的实际通过记录一致，门禁时点也须相同。仅发布核对可引用已测候选的等价复验原件。不能用同轮重试覆盖原失败。其他前序问题继续单列。人工豁免按《派活与交付》处理。

摘要按原始文件字节计算，`source_sha256` 绑定对应 `--previous` 或 `--resume` 文件。`criteria` 须与首败和复验收据一致。更名时加 `by`（新四元键）和 `equivalence`（等价判据指针）。旧原件不足时先补原件或人工核对，不自动关闭。

### 独立核对最终门禁

仅恢复时允许按单个最终门禁的输入证明等价。以下为同一门禁在两份 `gates` 中的记录，第一行属于原步骤，第二行属于恢复步骤。摘要仅为示例。

```json
[
  {"id":"coverage","when":"final","candidate":"M2","status":"pass","evidence":"M2/full#coverage",
   "criteria":"LINE,BRANCH >=80%","native_sha256":"<门禁原件摘要>","input_file":"M2/inputs","suites":[["se","java"]],
   "reuse_policy":"config#coverage-v1","input_sha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
  {"id":"coverage","when":"final","candidate":"M2","target":"M2b","status":"pass","evidence":"M2/full#coverage",
   "criteria":"LINE,BRANCH >=80%","native_sha256":"<门禁原件摘要>","input_file":"M2b/inputs","suites":[["se","java"]],
   "reuse_policy":"config#coverage-v1","input_sha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
   "inputs":"same","basis":"M2..M2b#coverage-inputs"}
]
```

工程按 `reuse_policy` 指向的已验证策略分别生成两份输入清单，包含 §3.5 规定的全部依赖和判据。用相同的排序与编码对清单内容计算 `input_sha256`，将完整比对证据登记在 `basis`。候选 SHA 和输出目录另存。原步骤须直接实跑通过，门禁名、时点、策略、摘要和收据必须吻合。每次合入、风险专项、迁移及显式强制门禁不适用。任一候选触发整套或迁移风险时禁用此入口的门禁复用。发布核对不能借此转引其他候选的门禁。

恢复时普通用例仍须逐条填写 `reuse`。只接受恢复来源中同键、同原件的直接通过记录，跳过、混入失败、未经说明的重复、间接引用和强制实跑均不得抵扣。没有可核原始清单时，保留失败日志并走原验证入口。工具校验文件摘要和声明间的一致性，真实输入清单、原件及裁定由工程和 SA 核实。

`suites` 逐一给出该门禁依赖的角色、套件对。前后有效库须一致，每个键在来源有完整且可验证的实跑原件。两个 `input_file` 在证据根目录下分别核摘要。看 `gates.decisions` 的来源、目标、采用与拒绝原因，逐键复用拒绝见 `rejected_reuse`。

## 输出与边界

- `verdict` 分列用例执行 `execution`（`passed/failed/incomplete/no_runs`）、已选覆盖 `selected_covered`、门禁 `gates_complete`、历史 `history_clear`、前序 `prior_clear` 和整体核对 `check_ok`。执行只描述已有用例记录。`sa_authorization` 始终为 false。
- `prior_review` 列出已关闭、尚未关闭、受阻来源及未匹配处置。`history` 给出基线缺项、缺依据、处置数量和待核分级。未提供独立基线时不推定历史库完整。
- `recovery.run` 与 `run_gates` 给出需补验的键和门禁，`by_reason` 区分失败、缺失、跳过、阻塞、中断和前序补验。`reuse` 与 `reused_gates` 汇总可保留项。`declare` 为漏填的承接声明。仅缺裁定或声明时先补记录，不能把空的补跑清单当成核对通过。

`plan` 保留原计划，`gates` 列已满足、转交和未要求的专项，`gate_records` 保留输入。按 `by_role`、`counts` 查看统计，按 `cases` 追溯到各次结果和复用依据。重点看 `missing`、`failed`、`pending`、`extra`、`repeated`、`ungraded`、`rejected_reuse` 和 `wrong_candidate`。有首败的用例不自动计入有效通过。被拒的历史证据若已由实际结果补齐，只作提示。

退出 0 仅表示输入范围内未发现差集或未说明的问题，1 表示需补验或人工复核，2 表示输入无法判定。命令不运行测试，仅核对声明及显式指定的本地原件，不自行分析产品代码或判断输入等价，不能发现未导出的用例、风险和项目门禁。SA 须核对原库、工程配置、实际候选及初始计划，按《测试规范》「五」给出结论。单角色清单、未到期门禁和负责人接受的缺口均不能自动变成整档通过或部署许可。
