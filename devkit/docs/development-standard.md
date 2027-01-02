# 开发流程规范 — 串行交接链

> **核心判据：一道流程的正当性 = 它抓到过的真实缺陷 ÷ 它消耗的成本。**
> 答不出"它上次抓到什么"的流程，删掉，不管它看起来多标准。
> 这与 [unit_test_spec.md](unit_test_spec.md) 的四问是同一把尺子——那把量测试，这把量流程。
>
> 质量是前提，不是目标函数。在质量底线之上，求推进速度与 token 节约。
> 流程不是越多越好；最终对账的是交付质量。

## 0. 加一道流程前，先回答四问

| 问题 | 不合格的回答 |
|---|---|
| **它上次抓到的真实缺陷是什么？** | "更严谨" / "业界标准" / "应该有" |
| **没有它，那个缺陷会漏到哪一层？** | 答不出具体位置 |
| **它和哪个必然发生的动作重合？** | 完全独立 → 成本要单独算，不能白拿 |
| **删掉它，交付质量掉多少？** | 说不出 → 删 |

任意一问答不上来，不加这道流程。已存在的流程同样按这四问定期复审。

## 1. 形态：串行交接链

任务预先拆成有序的段，一段一个 subagent，串行接力。

**主 agent 只做两件事：启动链首、处理异常**（超时 / agent 死亡 / 申诉不收敛）。
不指挥、不中转、不读代码。下一段的输入是 **spec + 交接文档 + 代码 + 蒸馏原则列表**（`devkit/docs/principles.md`，§11.7），不是主 agent 的指令；
拉起下一段时只给坐标（派发简报只含：工作树路径、spec 路径、交接物路径、原则列表路径），不给任务说明。

为什么串行而不是并行加专职评审者——**成本理由，不是严谨理由**：

- 下一段本来就**必须**读上一段的代码才能在其上继续工作。审查合并进这次必然发生的读取，
  边际成本接近零。
- 并行 + 专职评审者是两次独立冷启动读取，评审者读完即弃，那份读取成本完全不复用。
- 主 agent 退出读代码与中转，省的是整条链里最大的一块上下文开销。

## 2. 一个 agent 的四阶段生命周期

阶段属于**一个 agent 的生命周期**，不是流水线的工位。每个 agent 对上一段是接收方，
对下一段是交接方——同一个主体的两副身份。

| 阶段 | 做什么 | 退出条件 |
|---|---|---|
| **接** | 读交接物 + spec + 代码 + 蒸馏原则列表（`devkit/docs/principles.md`） → 审查 → 不合格就**申诉**，与上一段循环直到合格 → 签验收 | 签了验收 |
| **做** | 只开发自己这一段，到本段能独立验证为止 | 本段验证通过 |
| **交** | 写 / 完善交接文档 → 拉起下一段（只给坐标） | 下一段已启动 |
| **守** | 留在场应答下一段的申诉，改自己那段 | **下一段签了验收** |

- 申诉与应答是「接」和「守」里**同一个循环的两端**，分属两个 agent，不是两个顺序步骤。
- 「接」未完成，上一段不得退出；「守」未完成，本段不得退出。
- **链首**没有「接」。
- **接手停滞工作时，它自带的记录一律重验，不采信。** 没有活的前任可申诉，那些记录就是唯一线索，
  而它们恰恰最容易过时或失真：说"这棵树是干净的"（其实又积了增量）、把待办先勾成已完成（先勾后审=谎报）、
  红绿计数停留在旧版本。重验成本是一次定向跑测，采信错记录的代价是整条链建在假前提上。
- **链末必须是收口段**：不开发，只做审查 + 验收档验证 + 提 PR + 处理 PR（CI 红也归它）。
  理由：链式 maker-checker 里，最后一个开发段没有后继接收方，会缺一次同行审查。
  收口段补上这一环。

「守」为什么值得付成本：申诉的应答需要**原始决策上下文**（为什么这么写、试过什么）。
换一个 agent 读代码能改，但改不出原意图。进程被回收时按磁盘交接物重建，
并在交接物里补记"上下文已重建"——责任仍归原段，只是载体换了。

## 3. 段的判据

### 下界（防碎）

一段 = **可独立验证 ∧ 可独立归责**的变更单元。

- 可独立验证：能自己从红到绿，一个验证循环不得跨段。
- 可独立归责：只覆盖一个根因或一条 spec 场景。混两个根因，申诉时判不出是谁的问题。

凑不满这个原子的候选段，并入同根因的相邻段。

### 上界（防一个人干完整片）

三条容量，任一触顶就拆：

| 容量 | 判据 | 为什么是它 |
|---|---|---|
| 审查容量 | 下一段能一次读完 diff + 相关 spec 并作出判断 | 交接是强制审查，审不动等于没审 |
| 上下文容量 | 实现者一个上下文装得下 spec + 交接物 + 被改代码 | 装不下就退化成瞎猜或反复勘察 |
| 验证容量 | 本段验证能在可接受时间内跑完 | 至少跑两遍：实现者一遍、审查者一遍 |

### 段数不是越细越好

每段冷启动要重读 spec + 交接物 + 相关代码，这个成本**随段数线性增长，质量收益不线性增长**。
段要大到能摊薄冷启动读取，小到能被一次审懂。碎段是真金白银的浪费。

### 定线方法（落地时才填数）

取项目自己声明的产物预算；没有声明，就取近期**通过审查**的样本带宽上沿。
机械段（零行为变更的移动 / 删除 / 改名）按原子性豁免数量线——拆开反而破坏可验证性——
但不得混入任何行为改动。

### 拆分顺序

先按接缝三分：**机械 / 行为 / 收尾登记**。仍超容量再按模块拆。
收尾登记（索引、清单、基线一类派生产物）永远单独成段，因为它必须最后跑且顺序固定。

### 段 = 交接单元 = 提交单元 = 评审单元

三者对齐是机制要求，不是偏好：评审证据绑定的是**一次暂存内容的摘要**，
天生就是"一次暂存一次评审"。对齐后，接收方的验收**天然就是**独立评审证据，
不需要另派评审者，也不需要主 agent 中转。不对齐就要额外造一层映射。

RED 证据放**交接物**（红测输出 + 转绿输出），不靠 commit 顺序证明。
有输出比只有顺序更强，也避免把一个验证循环切成多个提交。

## 4. 风险分档：成本按风险分配，不均摊

| 档 | 什么样的段 | 审查深度 | 验证范围 |
|---|---|---|---|
| **机械** | 零行为变更的移动 / 删除 / 改名 | 轻：一条扫描或收集命令能证明即可 | 收集 + 扫描 |
| **量具** | 测试、遥测、文档、评估代码；默认值不变的开关 | 中：看它是否真的量到了目标 | 定向 |
| **行为·核心** | 改判定、改数据、改唤醒、碰核心模块 | 全额：逐条对照 spec 与不变量 | 定向 + 相关回归 |

一视同仁是浪费：删一个已死模块和改信用结算逻辑，不该付同样的审查成本。
**质量投入应当集中在高风险档，而不是摊平。**

体量超标的处置是**要求拆分或额外审查**，不是扣分——变更体量用于风险识别，不用于评分。

## 5. 交接物（固定字段）

```
段 ID / 分支 / 工作树绝对路径 / 段起点 sha / 段末暂存摘要
本段做了什么：spec 条目 ↔ 代码位置(file:line) ↔ 测试名
原则遵循：与本段相关的 devkit/docs/principles.md 条目 / 新增或消费的原则（无则 none）
验证证据：跑过的命令 + 输出摘要（含 RED → GREEN）
未跑的强制检查与原因（如 detect_changes 无索引 → 记录的替代路径；禁止静默跳过）
未完成 / 已知缺陷 / 悬置决策（各带落点）
决策披露：'## Decisions beyond the spec' 节 — each entry names the discretionary choice
(ordering / threshold / priority / policy constant) and its sanction (owner ruling /
issue clause), or 'none — <reason>'; checked by devkit/decision_disclosure.py at acceptance
下一段的 spec 引用与边界
历次申诉与裁决
```

交接物是**省 token 的产物**，前提是它比代码短且准：下一段本来就要知道上一段做了什么，
文档把"重新勘察代码"换成"读一份摘要"。写得比代码还长，就是失败。

## 6. 申诉协议

- 接收方发现问题，**不动上一段的代码**，写申诉。自己扛下来改，责任就糊了。
- 交接方改自己那段，回写裁决；接收方复审。
- 循环期间双方在场（见 §2「守」）。
- **轮次有上限**；超限才升级到主 agent。主 agent 只在这种异常里出现。
- **等待有超时**。任一方死亡后，协议状态在磁盘上，重开一个 agent 读状态即可续，不丢工作。

协议状态必须落磁盘，不能只活在 agent 上下文里。半成品与未裁决的申诉要能被外部看见——
这是"停在半路"能被发现的唯一途径。

### 链状态的最小形状

**过程产物一律放仓库外，不是靠 .gitignore 挡。** 链状态、交接物、申诉与裁决、验证回执、
跑测记录、证据 dump 是**同一类**：它们记录"我们怎么干的"，既不是产品也不是规格。
放进被跟踪的目录树里，一条 `git add <dir>/` 就把它们扫进提交——ignore 规则挡不住
被显式 add 的文件，也挡不住树里新开的子目录。物理上不在仓库里，才是真的进不去。

链首在**仓库外**的过程目录建 `<chain-id>/chain.json`（具体路径由项目声明，见 §10），
每段推进时更新自己那一行：

```json
{
  "schema": "dev-chain/2",
  "chain": "<切片或任务 id>",
  "branch": "<分支>",
  "segments": [
    {"id": "s1", "kind": "develop",  "owner": "<agent id>",
     "status": "working", "updated_at": "<ISO8601 Z>"},
    {"id": "s2", "kind": "develop",  "owner": null,
     "status": "pending", "updated_at": null},
    {"id": "end", "kind": "closeout", "owner": null,
     "status": "pending", "updated_at": null}
  ]
}
```

- `status` ∈ `pending` / `working` / `handed_off` / `accepted`。**它是唯一的权威状态字段**：
  收口段完成（PR 已合并，或明确放弃）就置 `accepted`，**不要只把结果写进自定义的辅助字段**——
  扫描器读 `status`，辅助字段写着"完成"而 `status` 停在 `working`，一条已合并的链会被误读成停滞，
  正好是载体要防的反面。（第一条链就这么错过一次。）
- `kind` 只有 `develop` 与 `closeout`；**最后一项必须是 `closeout`**（§2）。
- 段清单在链首一次写全（任务提前拆好），不是边做边加。
- **机械化形状（`dev-chain/2` 起）**：`kind=closeout` 的段 `status=accepted` 必须带
  `merge_sha`（PR 合并提交；读侧会核实它是 `origin/dev` 的祖先）或显式 `abandoned` 理由，
  两者皆无或二者皆有 = 非法记录。`dev-chain/1` **仅限 N0/S1/S2/S13/S17 五条历史链**
  （读侧按其时规则放行）；新记录必须 `dev-chain/2`——白名单外的链声称 v1 = 非法记录。
  界必须有形：v2 起一切机械化，不会有新的合法 v1 记录；下一条链抄上一条的 record 当模板，
  若 v1 容差无界，一次正常抄写就让 closeout 证据规则整体失效且无迹象（正是 #1079 要防的
  失败类）。
- **`owner` 与 `status` 不得互相矛盾**：`pending` 的行 `owner` 必须为 `null`
  （有 owner 却 pending = 记录落后于事实）；`working` / `handed_off` 的行必须有
  `owner` 与 `updated_at`。
- **停滞可被看见**：读侧报出「仍 `working` 但 `updated_at` 超过阈值」的行——那是停滞信号，
  正是载体存在的理由。阈值由调用方声明（`--stale-hours`，默认 12 小时）。
- **触发点（不新增常驻机制）**：主 agent 启动下一条链时读链状态、每段「接」时读链状态——
  这两处本来就在读。不做空闲轮询、不挂常驻钩子。这是它与先前被撤回的『过程门』的区别：
  那次撤回的理由是 pre-commit 在停工时根本不运行（无提交即无钩子），检查没有触发点；
  本形状只在记录**本来就被读写的时刻**校验。
- 交接物与申诉记录放同目录：`<chain-id>/<段 id>/{handoff,review,appeal-N,resolution-N}.md`。
- **不属于这一类的，照常入仓**：规格产物（proposal / design / tasks / spec）、schema 契约、
  产品测试夹具、设计裁决文档。分类判据不是文件名，是**它描述产品应该是什么样，
  还是描述我们干过什么**。`validation.md` 这种名字既可能是规格也可能是回执，看内容。
- **量具与 spike 要分开**：可复用的量具（反复用来复现某个数字的工具）是开发脚手架，
  放项目声明的开发工具目录，入仓；**一次性 spike 脚本连同它的跑测记录**是过程产物，出仓。
  判据是"下次还会用它吗"，不是"它是不是实验"。把量具一起赶出去，等于每次重造尺子。
- 例外：路径被工具写死的门证据（如评审回执、mint 令牌）留在工具要求的位置，
  但必须整目录忽略、永不入仓。

先用普通 JSON 读写，不预先建校验器：形状被第一条链真实用过之后，再决定要不要机械化。
**2026-11-25 条件已满足**：形状已被五条链（N0/S1/S2/S13/S17）真实使用，出现两次失真
（#1079：S2 两段 accepted 而 PR #1076 未合并——记录超前于事实；S13 收口段已工作约两小时
而自己那行仍 pending——记录落后于事实）。现在机械化：读侧校验器 `devkit/chain_acceptance.py`
（跨平台 Python；`dev-chain/2` 起生效，`dev-chain/1` 仅限 N0/S1/S2/S13/S17 五条历史链）。
它的运行时刻就是上面的触发点两处——不做空闲轮询、不挂常驻钩子；过程记录仍在仓库外，本片改的是形状与读侧，不是位置。

## 7. 质量底线：四条，一条都不能省

1. **行为改动必须被另一双眼睛看过。** 这是被反复证明能抓到真实缺陷的机制。
2. **改动必须走生产路径被验证。** 绕过生产调用点的测试，会让死线藏很久；
   一条走生产路径的测试，胜过大量绕过它的单测。
3. **段必须小到能被审懂。** 一次送审的体量超过审查容量，审查就退化成盖章。
4. **半成品必须会被发现。** 所有检查都只看产物当下是否自洽时，停在半路的工作是绿的。

## 8. 成本纪律

- 主 agent 不读代码、不中转。这是最大的一笔节约。
- **全量验证在链末一次**，段内只跑定向验证。全量跑很多遍换不来质量——
  逃逸的缺陷通常是接线与路径类的，单元测试结构上抓不到。
- 段数取最优，不取最细（§3）。
- 质量投入优先**路径覆盖**，而不是测试数量。测试数量增长但交付质量不动时，停止扩张。

## 9. 度量：先两个数

从同一份交接记录里数出来，几十行的事：

| 数 | 定义 | 看什么 |
|---|---|---|
| **首次验收通过率** | 接收方第一次审查即 PASS 的段 / 总段数 | 上游交付质量；可按段类型定位薄弱处 |
| **申诉轮次** | 每段申诉次数 | 返工量；也是缺陷被段边界捕获的记录 |

有了这两个数，才谈得上"缺陷逃逸"的正确分母：**段边界捕获 / (段边界 + 链末 + CI + 发布后)**。
用 issue 创建时间当分子分母是失真的——开发期缺陷通常不开 issue，直接改掉了。

不要一上来就接一整套 KPI。先两个数，够用很久。

## 10. 落地接口

落到具体项目时只需要填三个数和一个路径：**产物预算、审查带宽、验证时长上限**，
以及**仓库外的过程目录根**（§6；必须在仓库树之外，不是仓库内一个被忽略的子目录）。

与 devkit 的接口：

- **两档已经存在，只需要命名，不需要改机制**：提交时跑的是"除全量回归外的全部"
  （pre-commit 模板的集合，由 `tests/test_doc_sync.py` 从 GATES 注册表推导钉住）；
  链末跑默认全集（含全量回归）。前者叫**不变量档**，后者叫**验收档**。
  CI 的 `--quick` 是第三个概念——冒烟子集，与前两者无关，不要混称。
- **过程检查**（唯一需要新增的机制，2026-11-25 落地）：`devkit/chain_acceptance.py` ——
  读磁盘上的链状态，校验 §6 机械化形状（closeout 收口证据 = `merge_sha` 是 `origin/dev`
  祖先或显式 `abandoned`、`owner`↔`status` 一致、`working` 行 `updated_at` 停滞信号、
  链末必须收口段）。它是**唯一在没有暂存改动时也必须运行**的检查：现有检查要么由暂存内容
  触发（无改动即 N/A 通过），要么只看产物当下是否自洽，半成品只要自洽就是绿的。
  但它不是 pre-commit 门——触发点只有两处：主 agent 启动下一条链、每段「接」（§6）。
  调用：`python devkit/chain_acceptance.py check <record>`；
  退出码 0 = 干净 / 1 = REFUSE（记录非法）/ 2 = 不可验证（检查没跑成，不作数）/
  3 = STAGNANT（有 working 行越过停滞阈值）。
- **身份判定**：现行是名字子串黑名单。链跑起来、交接物带上作者字段之后，
  再改成"验收人 ≠ 本段作者"的精确比对；在此之前不动——没有误伤记录就没有改动理由。
- **流水线层检查**（2027-01-02 落地，§11）：`devkit/pipeline_scheduler.py` ——
  读写仓库外的流水线注册表 `dev-pipelines/1`，报告并发槽位、依赖就绪、
  重复 worktree/branch、干净环境（base 祖先关系与落后距离、worktree 干净、
  陈旧锁）。与 `chain_acceptance.py` 同族同退出码，同样只在记录本来就被
  读写的时刻运行（`add` / `set-status` / `slots` / `check`）。
- **mise 快照与开发事件**（2027-01-02 落地，§11.5–§11.6）：`devkit/mise.py` ——
  只读、确定性的"调度器所见"快照（backlog / pipelines / worktrees /
  recent_events / recent_history / warnings）。`devkit/dev_events.py` —— 仓库外
  追加式事件日志 `~/.claude/kunglao-chains/events.ndjson`（schema
  `dev-event/1`，保留上限 200 行；事件是上下文不是命令）。
- **学习回路**（2027-01-02 落地，§11.7）：`devkit/lessons.py` —— 仓库外追加式
  经验账本 `~/.claude/kunglao-chains/lessons.ndjson`（schema `dev-lesson/1`，
  `--ledger` / `KUNGLAO_LESSONS_LEDGER` 覆盖；`add` / `list`；空 `text`
  拒写、词表外值拒收、原子追加）。`devkit/lessons_distill.py` —— 罕见蒸馏
  pass 的确定性助手（`status` / `candidates` / `pass`）：阈值门、陈旧剪枝、
  重复类聚类与 norm/gate/principle 提议；策展产物 `devkit/docs/principles.md`
  （仅由 distill pass 更新）。

## 11. 任务流水线层：多任务并行与调度

§1–§6 描述的是一条流水线**内部**的串行交接链。流水线层是它外面的调度层：
多个独立任务作为各自的流水线并行推进，每条流水线内部原样跑 §1–§6。

### 11.1 流水线 = 任务

一条流水线 = 一个任务 = 1 issue = 1 branch = 1 worktree = 1 PR。
流水线之间**并行、零干扰**：各自独占 worktree / branch / PR，不共享工作树，
不互读未交付的暂存改动；一条流水线内部就是 §1–§6 的串行交接链（含收口段）。
§6 的过程产物规则同样适用于流水线：流水线注册表落在**仓库外**（§11.4）。

### 11.2 调度规则

- **并发上限**：同时处于 `active` 的流水线 ≤3 条（注册表 `slots` 字段，默认 3）；
  每条流水线同一时刻只有一个阶段 agent（§1 的串行链不变）。
- **依赖规则**：流水线在**依赖代码已存在于某个分支头**时即可开始——
  用该父分支头切 stacked worktree，**不等父 PR 合并**。
  依赖记为 `depends_on`（父流水线 id 列表）；满足判据 = 父分支头
  （`refs/heads/<branch>` 或 `refs/remotes/origin/<branch>`）可解析。
  父流水线是 active 还是 merged 不改变判据：合并本身不满足依赖，分支头才满足。
- **共享文件冲突纪律**：跨流水线改同一文件时，可并集列表取**排序并集**；
  派生产物（快照、清单、基线、索引）一律走项目认可的重生成 CLI 重生，不手改；
  汇总清单（如 `deploy-manifest.yaml`）**最后**重生成——它快照其它派生产物的 sha。
  合并冲突按「恢复 origin 分支 → 并入当前 dev → 生成器重生 → 评审重铸 → 提交」收尾。
- **阶段交接验收**：沿用 §1–§6（接/做/交/守、交接物固定字段、申诉与裁决）。
- **死 agent 恢复**：不新开 agent 重做；用**同一个 agent**（原上下文）对着**同一个
  worktree** 续跑。必须换载体时按 §2 在交接物里补记「上下文已重建」，责任仍归原段。
  接手停滞工作时，其自带记录一律重验（§2）。

### 11.3 干净环境硬规则

切工作树之前必须先 `git fetch origin`，**只**基于远端跟踪引用
`origin/<branch>`（如 `origin/dev`；stacked 用父分支头）切出，**绝不用本地分支**——
本地 `dev` 可能停在数月前的旧 sha，从它切会让整条流水线静默地建在过期代码上。
新工作树必须**干净**（`git status --porcelain` 为空）。
若残留的 `.git/index.lock`（典型为 0 字节）经 `lsof` 确认无持有者（陈旧锁），删除后再重试。
`base` sha（切树时点）记入注册表，供 `check` 报告落后距离。

### 11.4 流水线注册表（仓库外）

与 §6 同一条规则：**过程记录一律放仓库外**。注册表在
`~/.claude/kunglao-chains/pipelines.json`（路径可由项目声明/覆盖），
schema `dev-pipelines/1`：

```json
{
  "schema": "dev-pipelines/1",
  "slots": 3,
  "mode": "supervised",
  "pipelines": [
    {
      "id": "P1322",
      "issue": 1322,
      "branch": "feat/...",
      "worktree": "/abs/path/.worktrees/...",
      "base": "<切树时点的 40 位 sha>",
      "depends_on": [],
      "status": "active",
      "stage": "s2",
      "agent": "<agent id>",
      "updated_at": "<ISO8601 Z>",
      "stage_started_at": "<ISO8601 Z>",
      "completed_at": null
    }
  ]
}
```

- `status` ∈ `queued` / `active` / `blocked` / `merged` / `abandoned`，**它是唯一的
  权威状态字段**（同 §6：结果不许只写在辅助字段里）。
- **兼容扩展（2027-01-02）**：schema 仍为 `dev-pipelines/1`，新增可选字段——
  顶层 `mode`（§11.5，缺省 `supervised`）；行级 `stage_started_at`（当前 stage 起点：
  进入 `active` 或 stage 变更时写入；同 stage 更新保留；`queued` 清空）与
  `completed_at`（进入终态 `merged` / `abandoned` 时写入；终态之间保持首次完成时间；
  回到非终态清空）。无这些字段的旧记录照常可读。`active` 行的停滞判定以
  `stage_started_at` 为准（缺省回退 `updated_at`）——stage 久未推进即使 `updated_at`
  新鲜也会报 `STAGNANT`。
- 矛盾规则（读侧 REFUSE）：`id` 唯一；`queued` 的 `agent` 必须为 `null`；
  `active` 必须有 `agent` 与带时区的合法 `updated_at`；`depends_on` 只能引用已登记的
  流水线 id，不得自依赖或成环；`active` 数 ≤ `slots`；存活流水线
  （`queued` / `active` / `blocked`）之间不得有重复的 `worktree` 或 `branch`；
  `stage_started_at` / `completed_at` 若有必须是带时区的 ISO8601；`queued` 不得带
  `stage_started_at`；非终态不得带 `completed_at`；`mode` 只能取三者之一。
- **触发点（不新增常驻机制）**：读侧校验器 `devkit/pipeline_scheduler.py`（注册表
  读写 `devkit/pipeline_registry.py` 的 `PipelineRegistry`）只在记录本来就被读写的
  时刻运行——`add`（登记）、`set-status`（状态推进）、`slots`（调度决策）、
  `check`（核验）。不做空闲轮询、不挂常驻钩子。
- 调用：`uv run python devkit/pipeline_scheduler.py --registry <path> check --repo <path>`
  （默认注册表路径 `~/.claude/kunglao-chains/pipelines.json`，环境变量
  `KUNGLAO_PIPELINES_REGISTRY` 可覆盖）。退出码与 `chain_acceptance.py` 同族：
  0 = 干净 / 1 = REFUSE（记录非法）/ 2 = 不可验证（检查没跑成，不作数）/
  3 = STAGNANT（`active` 行越过 `--stale-hours` 阈值）。
- `check` 的干净度检查（存活流水线）：`base` 是当前 `origin/<base-branch>`（默认
  `dev`；stacked 为父分支头）的祖先，并报告落后多少提交；worktree 路径存在且干净
  （`active` 带 `agent` 时允许未提交改动）；无陈旧 `index.lock`；`queued` 且依赖
  已满足的行报 `READY`。

### 11.5 信任档位（mode）

注册表顶层 `mode` ∈ `auto` / `supervised` / `manual`，缺省 `supervised`：
`auto` = 流水线 PR 合入 `dev` 可自主进行；`supervised` = 合入 `dev` 需 owner 批准；
`manual` = 全部人工。**release / tag 永远 manual**（沿用既有 owner 发布门，不随
`mode` 放宽）。读写：`uv run python devkit/pipeline_scheduler.py mode
[auto|supervised|manual]`（省略值 = 打印当前档位）；`devkit/mise.py` 快照原样展示。

### 11.6 调度器所见：mise 快照与 dev-events

- `devkit/mise.py` —— 只读、确定性的快照（`--json` 或人读文本）：`backlog`
  （`gh issue list` 的未决 issue；离线/失败显式降级为 `available: false` 标记）、
  `pipelines`（注册表投影：`slots` / `mode` / `active` / `queued` / `ready_now` /
  `rows`）、`worktrees`（`git worktree list --porcelain` + 每树 `branch`/`base`/
  `dirty`）、`recent_events`（事件日志尾部 50 条）、`recent_history`（按事件类型计数）、
  `warnings`（脏 worktree、0 字节 `index.lock`——只按 0 字节判定，不再查持有者、
  `STAGNANT`/超槽/重复登记行、最近 CI 事件为 `ci.red`）。快照不写任何记录；同一输入
  与同一时钟字节一致，输出不含生成时刻——时间戳只来自记录。退出码同族：0 已出快照
  （warnings 是数据）/ 1 REFUSE（注册表记录非法）/ 2 不可验证（`--repo` 非 git 等）。
- `devkit/dev_events.py` —— 仓库外追加式 ndjson 日志
  `~/.claude/kunglao-chains/events.ndjson`（`KUNGLAO_DEV_EVENTS_LOG` 或 `--log`
  覆盖），schema `dev-event/1`：`{schema, ts, type, payload}`。
  `emit <type> [--payload JSON]` / `list [--limit N] [--json]`（别名 `read`）；
  保留上限 200 行，emit 时原子裁剪最旧行。事件是上下文，不是命令：任何 devkit
  工具都不执行日志行。

### 11.7 开发学习回路：lessons → principles → use

让 devkit 随时间变聪明的回路：**捕获（capture）→ 蒸馏（distill）→
反思挖掘（ruminate）→ 使用（use）**。规律来自真实经验账本，不是更大的模型；
代价控制在收口时几行 + 每 N 条经验一次有界运行——没有每会话 reflect agent，
没有每周期 LLM 调度。

- **捕获 capture（便宜，每次流水线收口）**：收口段 / 主 agent 在流水线收口时
  向仓库外经验账本 `~/.claude/kunglao-chains/lessons.ndjson` 追加 1–3 行
  （`uv run python devkit/lessons.py add --pipeline <id> --issue <n>
  --kind <K> --source <S> --text "<一句话>"`；路径可由 `--ledger` 或
  `KUNGLAO_LESSONS_LEDGER` 覆盖）。schema `dev-lesson/1`：
  `{schema, ts, pipeline, issue, kind, text, source}`；`kind` ∈
  `defect-caught` / `process-gap` / `idea`；`source` ∈
  `review` / `gate` / `ci` / `stall` / `manual`。**schema 钉死**：词表外的值拒收
  （退出 1）；空 `text` 拒收且不写行——**没有经验就什么都不写**（不留占位行）；
  追加是原子的（临时文件 + `os.replace`）；不另派 agent。来源现成：评审发现
  （`.subagent-review/*.json`）、门 / CI 红、停滞事件（dev-events 日志
  `events.ndjson`、注册表 `STAGNANT`）、交接物申诉记录。
- **蒸馏 distill（罕见 "meditate" pass）**：经验条数达到阈值（默认 12 条）时做
  **一次有界 agent 运行**。先看 `uv run python devkit/lessons_distill.py status`
  （退出 3 = DUE），再用 `candidates`（只读确定性 JSON 摘要）与
  `pass --threshold N --principles devkit/docs/principles.md` 执行机械部分：
  1. **剪枝**：早于 `--stale-days`（默认 7 天）的陈旧条目从账本移除（默认值按本仓
     合并节奏校准——2026-12-15→2027-01-02 实测 48 PR / 18 天 ≈ 2.7 个/天，冲刺日
     可达 10/天；一个 campaign phase 4–9 天：7 天 ≈ 19 次合并 = 一整周，12 条 ≈
     一个 phase 的下限捕获量（每次收口 1–3 条）；见 `lessons_distill.py` 常数注释）；
  2. **聚类**：共享规范化词（长度 ≥4，去停用词）的重复类 + 无词文本的精确重复；
     `--min-count`（默认 2）以下的单例不构成类；
  3. **每类提议**（按主导 source / kind 判定）：
     (a) 机械类（主导 source ∈ `gate` / `ci`）→ **gate/pin card**；
     (b) `idea` 类 → **named principle**；
     (c) 其余 → 给本规范的 **norm line**。
  输出：仓库内策展文档 `devkit/docs/principles.md`（短编号列表，**只由 distill
  pass 更新**）与提议文本（stdout 或 `--proposals <path>`）。一次有界 agent
  运行 = 读 `candidates` 摘要与账本 → 运行 `pass`（剪枝 + 更新 principles.md +
  提议）→ 逐条处置提议（norm line 写进本规范、gate card 落成门 / pin 测试、
  named principle 在 principles.md 写 `consumed-by:` 锚点；未消费的保持
  `pending` 并在下次被丢弃）。principles.md 的规则写在文件头：**没人消费的原则
  在下一次 distill 时丢弃**——每条须带 `consumed-by: <anchor>`（指向仓库内真实
  存在的门 / pin / 测试 / 规范路径）；anchor 解析不到或仍为 `pending` 的条目在
  下一次 pass 被剪掉。一次阈值一次有界运行，不是每会话 / 每周期。
- **反思挖掘 ruminate（按需 ad hoc）**：从历史里挖**从未被捕获**的经验——
  dev-events 日志（`uv run python devkit/dev_events.py list --limit 50 --json`
  看 `ci.red` 等）、mise 快照（`uv run python devkit/mise.py --repo . --json`
  的 `recent_history` / `warnings`）、评审回执（`.subagent-review/*.json`）、
  链记录与停滞日志（`chain_acceptance.py check` / `pipeline_scheduler.py check`
  报出的 `STAGNANT`、交接物申诉）、CI 红记录。发现重复类就用 `lessons.py add`
  补记（`--source manual` 或对应来源），喂给下一次 distill。**不做调度器、
  不做常驻**：只在主 agent 怀疑有重复类时手动跑。
- **使用 use（回路只在这里闭合）**：派发简报（§1 的坐标：工作树 / spec /
  交接物 / **原则列表**）与交接 **接** 阶段（§2）都包含
  `devkit/docs/principles.md`；机械原则落地为门 / pin（gate card）；没人消费的
  原则在下一次 distill 被丢弃（见 principles.md 头部规则）。钉住：
  `tests/test_devkit_lessons_distill_1323.py`。
- 边界：经验账本是仓库外过程产物（§6）；`principles.md` 是按设计入仓的策展
  文档（描述 devkit 学到了什么规则，不是过程叙事）。

## 见

- [unit_test_spec.md](unit_test_spec.md) — 测试的四问，本规范把同一把尺子用在流程上
- [quality_gates.md](quality_gates.md) — 门的框架与 KPI 优先级
- [subagent-review.md](subagent-review.md) — 交接验收产出的评审证据形状
