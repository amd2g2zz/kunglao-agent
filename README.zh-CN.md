# kunglao-agent

**一套自主逆向工程代理：无人值守连跑数小时，每条结论独立验证，只有当每个答案都扛过机械 oracle 判决后才收敛交卷。**

[![release](https://img.shields.io/github/v/release/amd2g2zz/kunglao-agent?sort=semver)](https://github.com/amd2g2zz/kunglao-agent/releases)
[![release-check](https://github.com/amd2g2zz/kunglao-agent/actions/workflows/release-check.yml/badge.svg)](https://github.com/amd2g2zz/kunglao-agent/actions/workflows/release-check.yml)
[![python](https://img.shields.io/badge/python-3.10%2B-blue)](https://www.python.org)
[![runtime](https://img.shields.io/badge/runtime-Claude%20Code%20plugin-7aa2f7)](https://claude.com/claude-code)
[![license](https://img.shields.io/badge/license-AGPL--3.0-blue)](LICENSE)

**🧠 自主规划路径** · **🔬 每条 claim 机器校验** · **⚖️ 全程盲验证** · **📈 循环自己度量自己**

[📖 它是什么](#-它是什么) · [🖥️ 运行实况](#️-运行实况) · [✨ 核心技术](#-核心技术) · [🧠 kunglao × Claude Code](#-kunglao--claude-code) · [🎛️ 在线 RL：循环边干活边变强](#️-在线-rl循环边干活边变强) · [📋 环境要求](#-环境要求) · [🚀 快速开始](#-快速开始) · [命令](#命令) · [一次运行长什么样](#一次运行长什么样) · [📖 怎么写任务描述](#-怎么写任务描述) · [🧰 你看的运行面](#-你看的运行面) · [📚 实战案例](#-实战案例) · [🧪 评估与实测结果](#-评估与实测结果) · [🏗️ 架构](#️-架构) · [自带分析环境](#自带分析环境) · [MCP 服务器](#mcp-服务器) · [🗓️ 路线图](#️-路线图) · [❓ 常见问题与处理方法](#-常见问题与处理方法) · [🔐 安全](#-安全) · [🧪 开发](#-开发) · [📝 许可证](#-许可证)

[English](README.md) · **简体中文**

> [!WARNING]
> **v0.1.6 是最后一条 Claude Code 原生版本线。** 下一个里程碑（v0.2）
> 将运行时整体迁移到 PI Agent 基座——同一个循环、同一套账本、新的引擎
> 底座。见路线图。

> **术语约定**：`kunglao-agent`、`PROVEN`、`oracle`、`RLVR`、`DTS`、`fact`、`claim`、`MCP`、`task_spec.yaml`、`claim-register.yaml`、`evidence/_index.json` 等术语保留英文原文。

---

## 📖 它是什么

你给 kunglao-agent 一个目标和待解问题；它自己规划路径、派遣
worker、独立验证每条结论，只有当每个答案都被机械检查落定（而不是
模型自说自话）时才停下。

目标光谱完整：Windows/Linux 原生二进制、Android APK（含 native
`.so` 层）、Web/JS、协议还原、固件 —— 静态优先设计，驱动你环境里
已有的执行通道（VMware、ssh、docker、adb；纯静态任务一个都不需要）。

它以 [Claude Code](https://claude.com/claude-code) 插件形式分发：
Claude Code 是对话界面；产品本体是这套循环和它产出的 fact 库。

> [!NOTE]
> 循环上报的每个数字 —— 胜率、后验、预算 —— 都能追溯到一条 append-only
> 账本行。没有任何数字是自声明的。

---

## 🖥️ 运行实况

**编排者工作现场** —— 一次收敛判决、一次带预算的 worker 派遣（facts
实时落盘）、一次盲红队判决把 claim 推进到 `PROVEN`；状态栏 HUD 让整
个交战过程一目了然：

![kunglao-agent 编排会话：收敛检查、worker 派遣、盲红队验证、状态栏 HUD](docs/assets/showcase-orchestrator.svg)

**循环度量自己** —— 由 settlement 合成的回合策略、带删失结局仲裁的
折扣 Thompson 后验库、发现层准入一个真正的新方法臂（并拒绝改名重
试）、以及胜率曲线：

![kunglao-agent 学习面：回合策略、后验库、扩展回执、胜率曲线](docs/assets/showcase-learning.svg)

---

## ✨ 核心技术

kunglao-agent 是**包在 Claude Code 外面的 act 级 RL 控制器**：Claude
Code 在 act 内推理，kunglao 决定下一个 act、验证它、给它定价、从中
学习。深度设计见 [`docs/design/`](docs/design/)。

- **机械 oracle。** 完成判据从任务陈述推导为可运行检查（byte-exact
  回放、留出探针）。**奖励以 oracle 判决计价**——谎报进度一无所获。
- **盲验证。** 独立验证者在不看 maker 推理的前提下重推每条 claim；
  worker 自签最多 `STAMP`，永不 `PROVEN`。facts 引用原始产物
  （sha256）并携带 `reproduce:` 命令。
- **模型冻结，循环学习。** 每个 act 落 append-only 账本；Thompson
  采样策略按「特征键控状态上实测的成本调整成功率」重排方法族。
- **无人值守，可恢复。** 数小时连跑、死 worker 替换、全状态在盘，
  每个上报数字都能追溯到一条账本行。

---

## 🧠 kunglao × Claude Code

Claude Code 是发动机，kunglao 是变速箱 + 仪表盘 + 行车电脑——下一个
act、验证、预算、经验去向。

| | 裸 Claude Code | + kunglao |
|---|---|---|
| 下一步 | 会话内即兴 | act 级学习策略，后验跨任务存续 |
| 验证 | 自报 | 机械 oracle + 盲红队 |
| 时程 | 单会话，人盯着 | 数小时无人值守，断点恢复 |
| 经验 | 会话结束即蒸发 | 账本 → 后验 → 更准的开局 |

![控制器选每个 act，Claude Code 执行，账本记住](docs/assets/rl-drive.gif)

诚实边界：单会话简单任务裸 Claude Code 更划算（评估表就这么写）。
kunglao 的回报在长时程、验证纪律、跨任务复利。

---

## 🎛️ 在线 RL：循环边干活边变强

同类任务的第一次都付全价：循环试一个方法、看着它失败、再试下一个。
但每次尝试都被记下来——同类任务的第二次就从笔记开局，而不是从零开始。

![第一个任务付全价；循环记住；第二个更便宜](docs/assets/rl-loop.gif)

这就是在线强化学习在这里的全部含义：**循环在 act 之间自我更新，边干边学**
——没有训练数据集、没有模型重训、没有离线阶段。每个任务的经验在下一次
决策之前就已入账。

### 循环到底在学什么

**1. 每类目标的正确开局。** 普通脚本和加固应用不该用同一套开法。循环
按目标种类分开记笔记——目标长什么样，决定用哪本打法手册。

![两类目标路由到两本不同的打法](docs/assets/rl-features.gif)

**2. 哪些方法是死路。** 反复失败的方法被雪藏——不再烧预算（但永不删除；
目标变了可以回来）。当*所有方法*都没用时，规划者的 discovery 面会提出
新路：它对累积的障碍证据和已坍缩的臂做推理，准入真正新的候选臂——
按 token 新颖性对照失败集查新，换个名字的老路被拒收。能不能上桌由
采样决定。

![死路被雪藏；真正的新想法获得准入](docs/assets/rl-death-discovery.gif)

**3. 哪里要多查一遍。** 验证者频繁被驳斥的状态，会学会在那里排更密的
验证——连击转诚实后自动放松。
**4. 工具怎么路由也是学的。** 工具与 provider 的选择同样进入学习：出过错的工具会被降权一段时间，一旦恢复立即复位——路由跟随记录在案的结果，而不是注册表顺序。

### 学习是怎么发生的

```mermaid
flowchart LR
    A["目标状态<br>（长什么样）"] --> B["选一个方法<br>（从笔记里采样）"]
    B --> C["执行<br>（worker 去干）"]
    C --> D["检查器判决<br>（有证明 / 没证明）"]
    D --> E["记一行账<br>（发生了什么、花了多少）"]
    E --> F["更新这类目标的笔记"]
    F --> B
```

笔记是每条臂上的 Beta 计数，键是场景签名——开局长什么样（probe 面、
活跃障碍、证据桶）——开局相似的目标共享同一份笔记。候选集是开放词表：
注册家族、已观测过的臂、以及 rollout 声明的任何新 token。选路从臂的
后验里抽样，而不是取最大值：证据少的臂分布宽，照样有机会被试到，
探索随分布收窄恰好衰减。每个结算步骤都按步计价——回报高不论成本
拿满额信用，回报低成本高就亏钱；每个数字都能追溯到一条 append-only
账本行。

### 这买到什么——以及刻意不买什么

- **熟悉的工作成本下降。** 同类第二个任务比第一个便宜；笔记在部署内
  跨任务存续。
- **预算不再流血。** 死方法在拖垮时钟前被雪藏；发现层长出没人写过的
  新打法。
- **模型是冻结的。** 变强的不是能力，是调度：对的方法、对的顺序、对的
  时机。
- **诚实不是学出来的，是强制的。** 检查器只为能复验的结果付账；worker
  自己的话永远不算证明。RL 在这份诚实通货之上优化效率——永远不能用
  虚构铸币。

![一张图两个度量：左轴胜率上升，右轴结算步数下降](docs/assets/rl-curves.gif)

一张图两个度量——左轴是胜率，右轴是每 claim 的结算步数。两条线都取自同一份
append-only 账本，所以这个改善是可审计的，不是自述的。

![检查器只为可复验的结果付账](docs/assets/rl-pricing.gif)

### 与常见做法的原理差异

知识路由（LLM 对着手册即兴）、有界流水线（固定阶段固定轮次）、单点
判定——决策逻辑全是写死的：上一个任务的经验永远不改变下一个任务的
计划。这个循环的控制律从自己测得的历史里学出来：

![并排对比：三个系统第二个任务原价重复；kunglao 第二个任务更便宜](docs/assets/rl-comparison.gif)

## 📋 环境要求

| 组件 | 要求 | 说明 |
|---|---|---|
| Claude Code | 当前版本 | 运行时 —— 以插件安装 |
| Python | 3.10+ | 插件通过 `uv` 携带锁定环境 |
| `uv` | 任意较新版本 | [astral.sh/uv](https://astral.sh/uv) — `curl -LsSf https://astral.sh/uv/install.sh \| sh`（禁止 `pip install uv`） |
| Ghidra 或 IDA | 二选一 | 原生目标的反编译 |
| MCP 服务器 | 必装 2 个 | `ghidra` + `sequential-thinking` —— 见[工具链](#按目标分工具链) |

> [!WARNING]
> 分析动作会运行真实工具，可能执行目标派生的输入。动态工作使用隔离
> VM/设备；只分析你有授权的目标。

---

## 🚀 快速开始

### 1. 安装插件

```
/plugin marketplace add amd2g2zz/kunglao-agent
/plugin install kunglao-agent@kunglao-agent
```

### 2. 初始化工作区

```
/kunglao-agent:init ~/cases/synth-dropper --type windows
```

`kunglao-init` 搭建工作区、按 `--type` 探测工具链；缺必需工具时
HARD 拒绝并给出修复指引。

### 3. 陈述任务并开始

```
/kunglao-agent:analysis ~/cases/synth-dropper
> 目标：确认这个 dropper 的持久化机制和网络端点；每条结论必须可从
>   原始证据复现。
> 验证：关键结论只有在独立验证者盲推得到相同答案时才算数。
> 约束：静态优先；绝不在宿主机上执行样本。
```

把任务写得让独立评审者能判断结果：分析目标、验证逻辑、约束。一切
记入 `task_spec.yaml`；之后循环自动驱动 —— 可以走开，死掉的 worker
会被替换、问题重新入队，`/kunglao-agent:resume` 在任何中断后从盘上
状态重建现场。

### 4. 读交付物

```
claim-register.yaml   # 每条 claim 终态，带验证者签核
facts/F<NNN>.md       # byte 锚定、可复现、frontmatter 契约
evidence/_index.json  # 每条 fact → 原始产物（sha256 + 路径）
runs/                 # 会话审计轨迹
```

## 命令

| 命令 | 何时用 |
|---|---|
| `/kunglao-agent:init <ws> [--type …] [--lane …]` | 开始一次交战 |
| `/kunglao-agent:analysis <ws>` | 陈述任务并运行循环 |
| `/kunglao-agent:resume <ws>` | 任何中断之后 —— 只读断点简报 |
| `/kunglao-agent:upgrade <ws> [--dry-run]` | 插件升级后（用户数据永不触碰） |

`uv sync` 把路由器注册为 `kunglao` 控制台脚本 —— `kunglao --help`
列出全部子命令（`decide`、`verify`、`record`、`health`、`resume`、
`check-stale`、`upgrade`、`analysis`、`seal`）。专用入口：
`kunglao-init`、`kunglao-verify`、`kunglao-upgrade`、
`convergence-check`。事件循环面是 uv-run 模块：
`uv run python scripts/event_loop.py <workspace> listen|emit|status`。

---

## 一次运行长什么样

一个合成示例（示意，不是真实测量过的交战）：一个小型 Windows dropper 落在
`~/cases/synth-dropper`：

```bash
/kunglao-agent:init ~/cases/synth-dropper --type windows   # 探测 Ghidra 与 VM 可达性
/kunglao-agent:analysis ~/cases/synth-dropper
> 「这个二进制做什么，往哪里回连？」
```

之后循环自己跑 —— 路线随样本的真实情况变化。可以走开；死掉的 worker 会被
替换、问题重新入队，`/kunglao-agent:resume` 在任何中断后从盘上状态重建现场。

---

## 📖 怎么写任务描述

循环从你陈述的最终状态机械推导 oracle。四种说法覆盖大部分偏差：

| 你说 | 通常意味着 | oracle 锚定在 |
|---|---|---|
| 「我要纯算」 | 离线复现签名/加密例程 | 每对捕获样本（含留出对）byte-exact 回放 |
| 「我要解密」 | 解一段密文，还是要可复用能力？ | 明文校验通过 / 金丝雀往返 byte 一致 |
| 「帮我分析这个协议」 | 线格式还原 + 可运行编解码器 | 编解码器对每帧 byte-exact 往返 |
| 「这个 sign 在哪算的？」 | 一个带证明的定位 | 具名函数 + 该点 hook 复现捕获值 |

点名样本和行为（不是类别）；让成功标准是数据（捕获对 —— 留出对保
证诚实）；约束前置说清（纯静态？有设备？走哪个通道？）。

---

## 🧰 你看的运行面

两个实时面让运行可观察：

**状态栏** —— 运行中的一行 HUD：语义状态字形（`◈ analyzing` /
`✖ DOWN`）、claim 进度 `C 6/8`、当前胜率、采样器榜首臂及其年龄、健
康度圆点、活动任务片、价值火花线。过期但在策略内如实渲染 idle；超
策略渲染 DOWN。

**胜率曲线** —— settlement 流上的滚动通过率：

```bash
uv run python scripts/winrate_curve.py <workspace> [--window 5] [--html curve.html]
```

健康运行的曲线随循环学会「哪些方法有效」而上升；贴零的平线说明排序
器把预算花在了永不结算的臂上 —— 先查障碍注册表再加预算。

---

## 📚 实战案例

从真实且完全收敛的运行工件重写的证据优先案例（EN + 简体中文）—— 转录、
死路、两个具名验证方法、机械判决：

- [kvm8-isa：从参考解释器解码私有 VM](docs/cases/kvm8-isa.md) —— 还原 KVM-8 ISA（容器、十操作码半字节映射、guard 字节、`mix()` 摘要机）；44/44 指令字解码，四个摘要与参考解释器的 rustc 构建逐字节一致；诱饵 `fold8` 对照被坐实对四个载荷输出同一个错误常量。
- [web-token-v1：签名 SDK 还原成一行 HMAC](docs/cases/web-token-v1.md) —— 密钥由乱序 base64 表部件重组、填充位置用证伪裁决，`client.py` 为 4/4 新鲜会话铸出令牌；被截获的令牌跨服务器实例重放即死。
- [apk-webview-attest-v2：两层证明绑定](docs/cases/apk-webview-attest-v2.md) —— JS PoW/mix 挑战把种子送进原生 `sha256(seed‖nonce)[:8] ^ NATIVE_MASK` 检查；8 字节掩码从原始 ELF 字节重推，4/4 会话穿越两层，阴性对照被 403 拒绝。

每篇案例在中英双语版本并存于 `docs/cases/`。

---

## 🧪 评估与实测结果

构造目标带机械 oracle 和构造已知的 ground truth；checker 铸造候选从
未见过的留出探针。12 单元 L1 矩阵（跨 JS / x86/ARM64 ELF / Windows PE 的
静态 RE 目标；只认 byte 锚定交付物、无部分分、pass@1、按会话限额）。语料
是操作者本地的——目标不随仓库分发，所以下面是实测数字，不是你能直接重跑
的测试集：

| 运行时 | pass@1 | 会话成本 |
|---|---|---|
| kunglao v0.1.5.post2 | 5/12 | ~$135 总计（13 会话） |
| kunglao v0.1.6 | **11/12** | ~$120 总计（4 轮治理迭代） |
| 裸 Claude Code | 12/12 | ~$11.4 总计 |

诚实解读：这 12 个单元是单会话可解的，前沿模型 + 默认工具最便宜地
刷满 —— kunglao 的差异化在**长时程多层工作、验证纪律（每条 claim 都
有 oracle + 盲红队）、动态通道**，不在单会话速度。长时程矩阵与七条臂
的阶梯——裸 CC、CC+热上下文、CC+同价多重采样、kunglao 冷、调度器压平成
均匀的 kunglao、kunglao 热、热但去掉召回——随本发布列车落定。三个读法
把归因分开：学习值（热 − 均匀）、架构值（均匀 − 裸 CC）、采样反驳（热
对比同价多重采样）。

对照臂 A/B 与回放标尺（离线排序器质量测量）以命令随附：
`scripts/eval_control_arm.py --ab`、`scripts/replay_ruler.py <ws>`。

---

## 🏗️ 架构

```mermaid
flowchart LR
    Task[task_spec.yaml — 你陈述目标] --> Oracle[机械 oracle — 量化契约]
    Oracle --> Loop{收敛循环}
    Loop -->|run_chain| Workers[workers — byte 锚定 facts]
    Loop -->|验证| Verifier[盲验证者 / 红队]
    Workers --> Facts[(facts + 证据索引)]
    Verifier --> Gates[机械门 — settlements]
    Gates --> Ledger[(append-only 账本)]
    Ledger --> Policy[唯一策略：场景键 Beta 后验 + 开放臂]
    Policy --> Loop
    Ledger --> Report[claim 登记簿 — 每条 claim 终态]
```

### 循环 —— 单一策略、单一环境、单一奖励

RL 循环是一个闭环：策略采样下一条链、环境同步执行、每步计价、观测
写回下一次采样所读的同一份后验。

- **一份后验。** 每个结算步骤落一行观测（`runs/experience.jsonl`，
  `q-cell-obs/1`），键是场景签名——开局长什么样（probe 面、活跃障碍、
  证据桶）——加上它所骑的方法臂。一个场景的失败从不压制另一个场景
  的臂；读取时的近因加权承担非平稳性，以前有效后来失效的方法会自然
  淡出。这份存储是循环的共享学习面：每条链、每一步、同一个 Beta
  后验库。
- **开放候选臂。** 候选集是开放词表：注册家族、循环已观测过的臂、
  以及 rollout 声明的任何新 token。策略抽样的动作空间是
  `run_chain / wait`（`scripts/event_loop.py`）—— 派遣是链内部的
  第一步，不是策略动作。
- **一个环境。** 循环的执行单元是 **rollout 链**，不是裸派遣。
  `run_chain` 同步跑完整条链 —— rollout → 盲验证 → 结算都在一次
  调用内完成 —— 链的相位状态落盘以支持崩溃恢复。`kunglao-worker`
  是唯一的链执行者：它按链声明的方法族选打法（`references/methods/`），
  执行并落 facts。
- **一个奖励、一个结算者。** 每步由同一个奖励公式计价（成本四象限
  门控：回报高不论成本拿满额信用，回报低成本高记负），链返回其各步
  奖励的均值。结算同步、每链一个知情结算者——它对每步对照机械
  oracle 裁决，maker 的自述永远不入后验质量。
- **一次更新。** 结算的逐步行是唯一的学习写入：它们喂养的后验就是
  下一次 sample 的读取对象；每个决策持久化自己的抽样回执（被抽臂
  抽样时刻的后验状态），账本上的任何数字都可重推。

### 环境更新门与纠偏路由

结算增量只有在 looper 的环境更新门放行时才翻转 claim 的判决
（claim 在登记簿中存在、来判决定性明确）；每次放行的翻转发一条
`verdict.delivered` 事件。纠偏是事件驱动的：轮询面在真实上升沿
（0→stalled 或 0→failing 的转换各发一次，从不逐拍发）发射
`monitor.stale` 与 `monitor.step-failure`，路由到规划者的 replan
面。监控拓扑只有事件唤醒：一个常驻循环进程，没有 tick 调度器、
没有 cron；没有东西唤醒循环时，循环就在休息——这是设计使然。

### 工作区 skills —— 暂存、cue 门、证据晋升

学到的 skill 有两个家：候选先住在 `.claude/skill-staging/<name>/`
（对 loader 不可见），晋升到 `.claude/skills/<name>/` 才可调用。晋升只
认证据：skill 的可执行 cue 必须通过，外加至少两条来自不同工作区的
独立已验证产出。`PreToolUse` 的 cue 门（`hooks/skill_cue_gate.py`）
在每次调用时运行该 cue（fail-closed：无法评估、失败、超时的 cue 一律
拒绝）；失败或被驳的产出把 skill 降回暂存，并在
`runs/skill-tombstones.jsonl` 落一条墓碑行。该层默认关闭 —— held-out
A/B（开 skills 对比关 skills）结果在噪声以内，已按阴性结果记录。

### 账本 —— 单一合并族

每个上报数字读自同一个合并账本族
（`scripts/rlvr/consolidated_ledger.py`）：`runs/experience.jsonl`
（发生了什么）、`runs/settlement.jsonl`（如何收口）、
`runs/telemetry.jsonl`（观测到什么）、
`runs/posterior/` knowledge store（已知什么）。兼容窗口已退役
—— `read()` 只返回单一合并文件的行；仅存的 legacy 面是 retire CLI
（`scripts/consolidate_ledgers.py --retire-legacy`）：把历史行追加进
家族文件、核对行数与原生戳、然后删除 legacy rel 及其锁 —— 永不归档。
撤销-迁移窗口由墓碑对账封死：revoke 在改写前先于 knowledge 族锁内写一条
`revocation/1` 墓碑，retire 端把命中的源行 DROP 而非追加回去 —— 迁移前
的撤销不会再经 retire 复活成活数据（`scripts/rlvr/crystallize.py`、
`scripts/rlvr/consolidated_ledger.py`）。

每次交战一个工作区（init 搭建；钩子在工作区级接线 —— 你的全局
`~/.claude/settings.json` 永不被写）：

<details>
<summary><strong>工作区布局</strong></summary>

```
<workspace>/
├── bins/<sha256>        # 样本（gitignored）
├── task_spec.yaml       # 目标 / 验证逻辑 / 约束
├── claim-register.yaml  # claims C-NN 与状态
├── facts/               # byte 锚定 facts F-NNN.md + _INDEX.md
├── evidence/            # 原始产物 + _index.json（路径 + sha256）
├── runs/                # 账本、worker 状态、事件循环监听注册表
├── blockers/            # 失败归因记录
└── CLAUDE.md            # 工作区规则（生成）
```

</details>

<details>
<summary><strong>按目标分工具链</strong> —— init 时的 `--type` 锁定 HARD 档</summary>

### 按目标分工具链

**所有类型必装两个 HARD MCP 服务器**（`ghidra` + `sequential-thinking`
—— 注册命令见下方 MCP 章节）。展开你的目标：

<details>
<summary><strong>windows（PE32+ x86-64）</strong> —— 原生 Windows 二进制</summary>

| 档位 | 工具 | 安装 |
|---|---|---|
| HARD | `pefile`（Python） | `uv pip install pefile` |
| HARD | `die`（Detect It Easy） | `KUNGLAO_DIE` 环境变量或 PATH —— [ntinfo.com](https://ntinfo.com) |
| HARD | `floss`（FLARE FLOSS） | 见 [flare-floss 文档](https://github.com/mandiant/flare-floss) |
| HARD | Ghidra 或 IDA | 二选一；见下方 MCP 章节 |
| HARD（T2/T3） | VMware + vmr-shell，或 ssh/docker 通道 | 见[自带分析环境](#自带分析环境) |
| HARD（T2/T3） | `frida-server`（改名、自定义端口） | 设备/VM 侧二进制，默认端口 1337 |

Windows T3 动态还会用到 `x64dbg` MCP；`volatility`（内存取证）与
IDA-Pro MCP 可选 —— 见下方 MCP 清单。

</details>

<details>
<summary><strong>linux（ELF）</strong> —— 原生 Linux 二进制 / 固件 / 内存镜像</summary>

| 档位 | 工具 | 安装 |
|---|---|---|
| HARD | `file`、`readelf`、`objdump` | `binutils` 包 |
| HARD | Ghidra 或 IDA | 二选一 |
| HARD（T2/T3） | VMware + vmr-shell，或 ssh/docker 控制面 | 见[自带分析环境](#自带分析环境) |
| HARD（T2/T3） | `frida-server`（改名、自定义端口） | 设备侧二进制，端口 1337 |
| WARN | `gdbserver`（宿主 PATH）、`strace`、`ltrace` | 可选 |

`ssh-mcp` 为远程/云/docker 宿主启用 ssh 控制面。

</details>

<details>
<summary><strong>android（APK / DEX / native .so）</strong> —— 最难的目标类型，HARD 项最多</summary>

| 档位 | 工具 | 安装 |
|---|---|---|
| HARD | `aapt` 或 `aapt2`（或 `unzip` 兜底） | Android SDK build-tools |
| HARD | `jadx`（DEX → Java 反编译） | [skylot/jadx](https://github.com/skylot/jadx) |
| HARD | `apktool`（APK 资源解码/重建） | [iBotPeaches/Apktool](https://github.com/iBotPeaches/Apktool) |
| HARD | `gitnexus`（反编译后图谱） | `npm i -g gitnexus` |
| HARD | Ghidra 或 IDA | 仅当 APK 含 native `.so` |
| HARD | `adb` + **root 设备**（`ro.debuggable=1`） | platform-tools + 设备侧定制 frida |
| HARD | `frida-server`（改名、端口 1337） | 设备侧二进制 |
| HARD | `android_server`（IDA 远程调试） | 设备侧二进制，端口 23946 |
| WARN | `apkid` | `uv pip install apkid` |
| WARN | `baksmali` | [smali releases](https://github.com/baksmali/smali/releases) |

</details>

<details>
<summary><strong>web &amp; macos</strong> —— 设计上轻量工具链</summary>

| 档位 | 工具 | 安装 |
|---|---|---|
| HARD | `camoufox-reverse` MCP（web） | 反检测 Firefox：hook / trace / 网络捕获（web 必装） |
| WARN | `docker`（web 默认通道） | Docker Desktop，或显式 `KUNGLAO_CHANNEL=ssh` |
| WARN | `lipo`、`otool`、`nm`、`codesign`、`xattr`（macOS） | Xcode Command Line Tools |
| WARN | `ghidra` MCP（macOS） | 推荐 —— 见下方清单 |

</details>

动态工作需要一个执行通道（`KUNGLAO_CHANNEL`）：`vmr`（VMware —— 任意
客户机系统，快照/回滚价值无可替代）、`ssh`（任意 ssh 可达主机）、
`docker`、`adb` —— 或 `local`（**纯静态**；红线：绝不在宿主机执行样
本；动态任务在 `local` 上 HARD 拒绝）。

</details>

---

## 自带分析环境

动态调试需要一个代理可驱动的执行控制面。`KUNGLAO_CHANNEL` 五选一 ——
用你环境已有的；没有谁是降级模式：

| 通道 | 驱动什么 | 前置 |
|---|---|---|
| `vmr`（默认） | VMware VM，**任意客户机系统** —— 快照/回滚工作流 | vmr-shell 技能；`KUNGLAO_VM_HOST` + 端口 9876/1337 |
| `ssh` | 任意 ssh 可达主机：裸机、云 VM、Mac、远程 docker 宿主 | 密钥认证 —— 探测跑真实 BatchMode `ssh ... true` |
| `docker` | 本地或远程 docker 守护进程 | `docker version` 绿；可选 `KUNGLAO_DOCKER_CONTAINER` |
| `adb` | Android 模拟器或真机 | `adb devices` 可见；frida 需 `adb forward tcp:1337 tcp:1337` |
| `local` | **宿主机上的纯静态分析** | 无 —— 见下方红线 |

> **`local` 红线**：local 只做**静态**工作 —— 绝不在宿主机上执行、
> 调试或注入样本。任何动态需求切换到 `vmr`/`ssh`/`docker`/`adb`；
> 动态任务在 `local` 上 init 直接 HARD 拒绝。

通道探测仅对动态任务运行；ssh 通道执行走 **ssh-mcp** 控制面
（`npm i -g ssh-mcp`），纯 CLI ssh 兜底。

---

## MCP 服务器

单一事实来源：`scripts/mcp_probe.py`；`kunglao-init` 缺失时生成工作区
`.mcp.json`（`--no-mcp` 跳过；已存在的文件永不覆盖）。随时探测：

```bash
uv run python scripts/mcp_probe.py <ws> --type <windows|linux|android|web|macos>
```

（退出码 1 = HARD 缺失，2 = 仅 WARN 缺失。）完整清单：

| MCP 服务器 | 档位 | 范围 | 用途 | 注册 |
|------------|------|------|------|------|
| `ghidra` | HARD | 全类型必装 | 反编译 / 静态分析 | `claude mcp add ghidra -- <path>/bridge-mcp-ghidra.exe` |
| `sequential-thinking` | HARD | 全类型必装 | 结构化推理 | `claude mcp add sequential-thinking -- npx -y @modelcontextprotocol/server-sequential-thinking` |
| `x64dbg` | HARD | Windows T3 动态 | 动态调试（VM 远程） | `claude mcp add x64dbg -- x64dbg-automate-mcp` |
| `volatility` | WARN | Windows T3 | 内存取证 | `claude mcp add volatility -- python <path>/volatility_mcp_server.py` |
| `ida-pro-mcp` | WARN | 选 IDA 时 | 远程 IDA 分析 | `claude mcp add --transport http ida-pro-mcp <ida-mcp-url>` |
| `gitnexus` | HARD | Android 图谱构建 | 反编译后知识图谱 | `claude mcp add gitnexus -- gitnexus mcp` |
| `ssh-mcp` | WARN | 通道 | ssh 执行控制面 | `claude mcp add ssh-mcp -- ssh-mcp` |
| `virustotal` | WARN | CTI | 威胁情报（家族归因假设） | `claude mcp add virustotal -- npx -y @burtthecoder/mcp-virustotal` |
| `camoufox-reverse` | HARD | web | 浏览器 JS 逆向（hook / trace / 网络捕获）—— web 必装 | 随插件分发（`.claude-plugin/plugin.json mcpServers`）—— 启用插件；依赖自装自已钉源 `git+https://github.com/WhiteNightShadow/camoufox-reverse-mcp.git@v1.1.1`（#767） |

工作区 `.mcp.json` 由 `kunglao-init` 缺失时生成；上表用户级注册命令
供按 kunglao 文档部署的机器使用。

---

## 🗓️ 路线图

- 留出语料上的七臂能力矩阵（裸 CC、CC+热上下文、CC+同价多重采样、kunglao 冷/均匀/热/去召回）
- 跨工作区记忆：什么方法在哪类状态有效，特征键控
- blocked-path 测量语料 —— 量化「超越历史的发现」

---

## ❓ 常见问题与处理方法

**什么时候停？**
`CONVERGED`（退出码 0）：`task_spec.yaml` 里每个主问题都有 `PROVEN`
fact 背书的答案、零全局矛盾、完成事务重算干净。预算与墙钟上限兜
底；耗尽计为失败，绝不静默算成功。

**claim 状态是什么意思？**
`OPEN`（未结算）、`PARTIALLY-VERIFIED`（有 facts、还没有盲签核）、
`PROVEN`（独立验证者盲推 + 门全过）、`STAMP`（自声明 —— 永不作为
证据信任）。worker 自己的签核最多产生 `STAMP`。

**oracle 判决是什么？**
对一个量化验证契约的机器检查 —— 具名产物、无需 LLM 即可运行的机
械判据、阈值。系统里唯一可信的通货；结算验证器拒绝覆盖它。

**FAIL 结算怎么读？**
FAIL 会在结算行旁产生结构化 gap-note（命中的诱饵墙、证据缺口、成
本超支 —— 仅机器信号）。同单元重试会读前人的笔记，所以第 N 次尝试
攻击具名缺口而不是重复第一次。

**PARK 是什么？**
option-death 估计器按（障碍类型、方法族）学习一条投入弧是否已死。
死掉的选项被 PARK —— 采样降权 —— 永不删除；状态变化时可复活。

**循环报 BLOCKED —— 卡死了吗？**
`BLOCKED`（退出码 4）= 每条开放 claim 都被阻塞。循环对 blocker 跑
自恢复；SUSPECT/过期前提自动作废并重推。持续 blocker 落 `blockers/`
带失败归因 —— **加预算前先读这些记录**：修工具缺口（注册缺失的服
务器 / 装缺失的二进制）或换死方法（采样器已降权）都比加墙钟便宜。

**init 因缺工具 HARD 拒绝 —— 怎么办？**
错误块逐项列出缺失工具和安装行。装好后重跑同一条 init（幂等 —— 重
探测、只在 PASS 时搭建）。MCP 服务器注册命令见上表；重跑前用
`mcp_probe.py` 验证。

**worker 反复超时（账本上 TIMEOUT 行多）。**
先读该 act 的产物：带 facts 的 TIMEOUT 是进展（credit 带着它们）——
通常只是该拆小：把子目标陈述到一个 claim ≈ 一次有界尝试。同族反复
零产物超时说明障碍注册表该有原因 —— 修环境（VM 可达性、frida 端口、
MCP 服务）而不是重试。

**怎么看循环学到了什么？**
`uv run python scripts/winrate_curve.py <ws>` 看趋势；
`runs/posterior/` knowledge store 看原始后验行；
`runs/experience.jsonl` 看学习流（逐步的派遣与结算行）。重复失手
基准（`scripts/bench_repeat_miss.py`）重放一个脚本化任务类并打印
逐臂学习曲线。

**崩溃后怎么恢复？**
`/kunglao-agent:resume <workspace>`（或 `kunglao resume <workspace>`）：
只读断点简报 —— 健康度、开放 claims、在飞 worker、崩溃时间线 ——
加状态机的下一步。全部状态在盘上；不需要会话上下文。

**需要 VM 或 MCP 服务器吗？**
纯静态任务完全不需要执行面（`KUNGLAO_CHANNEL=local`）。动态任务需
要 vmr/ssh/docker/adb 之一。MCP 方面全类型必装 `ghidra` +
`sequential-thinking`；web 追加 `camoufox-reverse`（随插件分发）。
探测：`uv run python scripts/mcp_probe.py <ws> --type <type>`。

**工作区早于插件更新。**
`/kunglao-agent:upgrade <workspace>` 前迁脚手架（钩子、模板、事件词
表）；用户数据永不触碰，字节漂移以 RC=4 拒绝。版本不匹配在升级前
拒绝运行分析。

**facts 和证据放哪 —— 能信吗？**
`facts/F<NNN>.md`（byte 锚定、frontmatter 契约）由
`claim-register.yaml` 映射到 claim；每条 fact 经 `evidence/_index.json`
（路径 + sha256）引用原始产物并携带 `reproduce:` 命令。fact 上的
`verifier_sign_off` 记录独立检查者。

---

## 🔐 安全

仅限授权分析。你负责定义和执行允许范围；沙箱边界降低风险但永远替代
不了宿主隔离；软件按「现状」提供。

---

## 🧪 开发

```bash
uv sync                 # 锁定环境
uv run pytest -n 4      # 测试套件（CI 跑全矩阵）
uv run ruff check .     # lint
```

CI 门禁每个 PR：卫生账本（注释 / 静默异常 / 正式代码标记）、部署清单
一致性、单元 + 集成两档。

Devkit 维护面默认 report-only：`devkit/gc/` —— 七个 gc leg（code、
spec、test、doc、对账、语义、工作树）+ GitNexus 索引新鲜度门（过期索
引只降级标注，不据其下活性判定）；`devkit/structure_audit.py` —— 按
仓库自设上限量文件/函数与 AST 归一化重复组，对账跟踪棘轮
（`devkit/structure-baseline.json`：只对新增或增大的违例失败，收缩永
不失败；公理钉住的重复组可带理由豁免）。

---

## 📝 许可证

双重许可：个人、学术与内部使用 **AGPL-3.0**（见 [LICENSE](LICENSE)）；
闭源分发需商业许可 —— 联系维护者。
