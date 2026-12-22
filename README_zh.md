<div align="center">

# CoAgents

**发一句话，拉起多个不同模型双盲互撕，直接交付带高清图表与红字批驳实录的深度研报**

<p>
  <img src="https://img.shields.io/badge/Release-v1.0.0-0F4C5C.svg" alt="v1.0.0">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-0F4C5C.svg" alt="MIT License"></a>
  <img src="https://img.shields.io/badge/Python-3.9%2B-335C67.svg" alt="Python 3.9+">
  <img src="https://img.shields.io/badge/Agent%20Skill-Codex%20%7C%20Antigravity%20%7C%20Claude%20Code-E09F3E.svg" alt="Agent Skill">
  <img src="https://img.shields.io/badge/Output-Markdown%20%7C%20HTML%20%7C%20Word-1B7A57.svg" alt="Output">
</p>

<p>
  <a href="README.md">English</a> | <strong>简体中文</strong>
</p>

</div>

---

普通多 Agent 讨论往往有个毛病：**互相吹捧、全盘接受，最后把方案缝合成一堆“既要又要”的正确废话，甚至一行代码都没真跑过**。  
**CoAgents v1.0.0** 是一个开箱即用的 Agent Skill：你只需要像平时一样提一个棘手的技术选型或调研问题，它就会自动拉起本机多个**不同模型家族**在独立上下文里写提案——开启**「闭环实测」**后更能直接**写代码 → 动态排队实跑（CPU/RAM/GPU）→ 匿名代码 diff + 原始日志双盲互审 → 修代码重跑与成本守恒终裁**，直接交给你一份 **Markdown + 单文件离线 HTML + 排版级 Word（`.docx`）** 深度研报。

### 成品长什么样？（真实产出直截）

<p align="center">
  <img src="assets/preview-cover.png" alt="CoAgents 研报封面与一页纸核心结论截图" width="96%">
  <br>
  <em>▲ 自动生成的离线 HTML 研报首页：深海青封面、交锋统计、联网凭证徽章、吸顶目录与《核心结论一页看懂》卡片</em>
</p>

<p align="center">
  <img src="assets/preview-critique.png" alt="CoAgents 末轮双盲交锋与红字批驳实录截图" width="96%">
  <br>
  <em>▲ CoAgents 最具辨识度的《末轮交锋与批驳实录》：深红加粗直接标出被对手击穿的原观点漏洞、批驳理由与修订核对</em>
</p>

---

## 一步步看懂真实运行全流程

下面直接用一场**真实跑完的脱敏辩论**（[`examples/03-frontend-vs-ai-agent/`](examples/03-frontend-vs-ai-agent/)）带你走一遍完整体验——从发一句话到拿到三轨研报，你几乎不用操心任何中间操作。

### Step 1｜你只需要发一句话

在你的 AI Agent（Codex / Antigravity / Claude Code 等）对话窗口直接输入：

```text
用 CoAgents 辩论：大模型时代，传统前端开发工程师 3 年内会不会被 AI 编程 Agent 大规模替代？
```

---

### Step 2｜自动探测本机模型，直接回「开跑」即可

CoAgents 会静默探测你本机已装好的外部 CLI（`codex` / `codebuddy` / `agy`），自动挑选跨模型家族阵容、写好全员共享的中立任务书 `brief.md`，然后弹出一段极简确认单并暂停等你放行：

```text
已探测到本机可用外部模型：
- codex     : gpt-6.2-sol
- codebuddy : deepseek-v4.1-flash, hy4flash

拟定 3 席纯裁判阵容（最多 1 轮，0 宿主子代理参战），可直接复制微调或直接回复「开跑」：

  seat-1 | codex     | gpt-6.2-sol
  seat-2 | codebuddy | hy4flash
  seat-3 | codebuddy | deepseek-v4.1-flash
  轮数: 1 | 模式: 纯裁判
  取证模式: 自主联网 | Skill: none

[查看中立任务书 brief.md]

回复「开跑」立即启动；或直接用自然语言告诉我换模型 / 改轮数 / 补充约束。
```

> **v1.0.0 核心升级（动态资源排队实测 + 匿名代码/日志互审 + 成本守恒终裁）：**
> - **纯标准库动态调度器与看门狗（`scripts/exp_runner.py`）**：开启 `实证模式: 闭环实测`（`--empirical-mode empirical`）后，阶段 1 前经 `workspace.py register-eval` 冻结只读 `shared_eval/`（数据、可选 `repo_dir`、锁定 `eval.py` 与划分 SHA-256）。各模型提交独立脚本或统一补丁 + `exp_manifest.json`，单条命令 `exp_runner.py run-queue` 自动完成**多卡独占 `CUDA_VISIBLE_DEVICES` 绑卡、单卡预热冷却期后混跑、显存/内存不足自动排队、无 GPU 优雅降级纯 CPU**，并通过**活跃度看门狗**区分心跳慢任务（不误杀）与静默假死脚本（强杀整棵进程树，0 僵尸），支持 `--resume` 断点接续与 ≤25 行极简摘要。
> - **双层防作弊沙箱与代码/日志双盲互审**：静态扫描 + Python 运行时 `sys.addaudithook` 硬拦截 `.coagents` / `identity_map.json` / 金丝雀读写、`../` 越界、递归调用 `CoAgents` 及锁定评测篡改。阶段 2 由 `anonymize.py exp-bundle` 自动剥离路径、用户名、分支名与模型名，将**匿名提案 + 匿名代码 + 不可篡改原始回执与实际资源消耗**打包送审，专查数据泄露、偷换划分、弱基线、硬编码假指标、静默异常与**性能—算力投入产出比**（严打多花数倍时间却无实质增益的堆料方案）。
> - **真名直呼 + 实证彩色徽章 + 治理附录**：正文彻底禁用“某席 / Proposal A/B/C”等抽象代称，开篇速览表直列实测关键指标与算力消耗；HTML 与 Word 为 `[实证日志:R0X]`、`[代码核验:K0X]`、`[实验失败:F0X]` 渲染彩色徽章（0 反引号残留），文末自动汇总墙钟时间、峰值内存/显存、`GPU-hours` 与回执哈希。
> - **v1.0.0 真实冒烟切片**：在 420 训练 / 180 盲测不平衡表格任务上，3 席异构模型（`codex: gpt-6-luna`、`codebuddy: deepseek-v4.1-flash`、`codebuddy: hy4std`）完整跑通 1 轮闭环——双盲代码审计当场抓出“宣称缺失独立分支实为中位数填补”的代码-声明矛盾与确定性伪重复，揭穿 **6.4 倍耗时（`10.34s` vs `1.61s`）仅换 `+0.0012` F1** 的边际坍塌，并诚实记录 `[实验失败:F01]`/`[实验失败:F02]`。脱敏演示报告附件见 [v1.0.0 Release 页面](https://github.com/zxinwang/CoAgents/releases/tag/v1.0.0)。
> - *100% 向下兼容 V0.6.0 `自主联网`（`--evidence-mode autonomous`）、`裁判预制`（`[预制凭证:PE0X]`）与 `纯闭卷` 模式。*

> 没装外部 CLI 也没关系：检测到外部 CLI 不足时，确认单下方会自动追加 2 行提示——你可以直接回复「开跑」先用宿主模式体验，或跑一行 `python scripts/probe_env.py --doctor` 查看各家 CLI 的一键安装与登录命令。

---

### Step 3｜三模型双盲互撕（真实交锋切片）

你回复一句 `开跑` 后，CoAgents 全自动跑完提案、匿名互评与反滑跪修订，对话里每步只给你一行清爽进度播报：

```text
✅ 阶段 1 完成：3/3 份独立提案已落盘（随机路由匿名发布）
✅ 阶段 2 完成：6/6 份双盲评审已验收（共 28 条高信噪比批评：9 条致命缺陷 · 19 条主要问题）
✅ 阶段 3 完成：3/3 份逐条回应与修订稿已核验（11 接受 · 17 部分接受 · 全部兑现成本守恒）
✅ 阶段 5 完成：已核实 6 条一手文献凭证，生成 4 张高清配图并导出 MD / HTML / Word
```

这 28 条双盲互撕里到底发生了什么？看 3 个**真实交锋切片**：

1. **抓出算术硬伤 + 反向纠偏**：`hy4flash` 在盲审中一针见血抓出 `deepseek-v4.1-flash` 初稿的致命漏洞——正文明明写的是乘法结构，算净缩减时却用加法直接相减，漏掉交叉项导致结果系统性偏低。`deepseek-v4.1-flash` 全盘承认并重写乘法模型，同时**反杀指出评审给出的区间偷偷假设了“全行业 100% 采纳”**，顺势补入交付量加权采纳份额 `a`。
2. **拒绝空洞缝合，主动断腕收缩**：面对两份盲审追问“9 个月 36 家企业样本凭什么裁决 2029 年全球总就业”，`gpt-6.2-sol` 没有硬凑一个花哨的宏观指标来讨好评审，而是**果断撤回 2029 全球/中国定量裁决**，把全文打磨成一份可直接落地的 9 个月随机延迟开放工时实验方案，拿下全场最高方法论分。
3. **裁判终审抓笔误 + 联网补实证**：还原身份后，裁判逐行核验修订稿，**当场抓出 `hy4flash` 仓促重构公式时两次把分子分母作用方向写反的笔误**并予以纠偏；同时联网核查并锚定了 **6 条权威一手证据**（斯坦福数字经济实验室 ADP 全美薪酬数据、METR 2025 随机对照试验、Stack Overflow 2025 调查、美国劳工统计局 BLS 预测），彻底杜绝“模型瞎编数据”。

---

### Step 4｜一键拿到三轨深度研报

流程结束时，CoAgents 自动把图表、量化对比表、红字批驳实录和原始辩论档案一次性打包成 3 份成品：

<p align="center">
  <img src="assets/preview-charts.png" alt="CoAgents 研报内嵌高清配图与参数化量化对比表" width="96%">
  <br>
  <em>▲ 研报内嵌高清分析图与参数化对比表：所有实证、情景推演与假设门槛均用彩色标签清晰隔离</em>
</p>

- **`final.md`**：结构干净的 Markdown 正文，方便放进笔记库、Wiki 或二次编辑；
- **`final.html`**：单文件离线交互网页（图片全 Base64 内联、零外链依赖），带左侧吸顶目录、一键打印 PDF，页面最底部还折叠收纳了全部 3 份最终修订稿、6 份盲审与逐条回应原文，随时可查证；
- **`final.docx`**：深海青封面、彩色语义卡片、宽表自动切横页、自动生成页码与文末附录表的排版级 Word，可直接发给老板、团队或导师。

#### 4 份完整脱敏实产案例（点击直达查看）

| 领域 | 辩论课题 | 实产规模与核实证据 | 在线 / 下载查看 |
|---|---|---|---|
| **Agent 架构 / Dogfooding（压轴）** | **用 CoAgents 自己辩论自己**：辩手能否自主调用本机 Skill？纯 Skill 硬边界在哪？要不要做成独立开源 App？ | **2 轮对抗** · 3 席 · 12 份盲审 · 60 条批评（36 接受 / 21 部分 / **3 有据拒绝**）· 0 超时 0 泄露 · 3 条官方规范（MCP / Codex CLI / Agent Skills）· 4 张配图 | [Markdown](examples/04-coagents-skill-vs-app/report.md) · [离线 HTML](examples/04-coagents-skill-vs-app/report.html) · [Word](examples/04-coagents-skill-vs-app/report.docx) |
| **AI 编程 / 就业** | AI 编程 Agent 3 年内会不会大规模替代传统前端？ | 3 席 · 28 条批评 · 6 条一手实证（Stanford ADP / METR RCT / SO 2025 / BLS）· 4 张配图 | [Markdown](examples/03-frontend-vs-ai-agent/report.md) · [离线 HTML](examples/03-frontend-vs-ai-agent/report.html) · [Word](examples/03-frontend-vs-ai-agent/report.docx) |
| **具身智能 / 机器人** | 未来 3 年端到端 VLA 会取代移动操作中的显式 SLAM 吗？ | 3 席 · 60 条批评 · 12 篇 arXiv 论文（RT-2 / OpenVLA / π0 / ORB-SLAM3 / FAST-LIO2 等）· 4 张配图 | [Markdown](examples/01-vla-vs-explicit-slam/report.md) · [离线 HTML](examples/01-vla-vs-explicit-slam/report.html) · [Word](examples/01-vla-vs-explicit-slam/report.docx) |
| **机器人商业战略** | 未来 3–5 年 SLAM 产业最先爆发的方向是什么？ | 3 席 · 18 条批评 · 8 条行业与论文凭证（IFR / DHL×Locus / LT-mapper / DynaMem 等）· 4 张配图 | [Markdown](examples/02-slam-next-breakout/report.md) · [离线 HTML](examples/02-slam-next-breakout/report.html) · [Word](examples/02-slam-next-breakout/report.docx) |

> **压轴亮点｜吃自己的狗粮（Dogfooding）**：我们直接让 CoAgents 拉起 3 个异构模型（`hy4std` · `deepseek-v4.1-flash` · `gpt-6-luna`）用 2 轮完整双盲对抗辩论自己的下一代架构。全场首次跑出 **3 条高含金量“有据拒绝”**（守住固定预算与安全隔离红线、拒绝盲目缝合），并给出清晰裁决：**不急着重构独立开源 App 丢掉 CLI 免配登录红利，先以「预制只读证据包 + 断网受控计算网关」切开纯 Skill 硬边界**。直达完整报告：[`report.md`](examples/04-coagents-skill-vs-app/report.md) · [`report.html`](examples/04-coagents-skill-vs-app/report.html) · [`report.docx`](examples/04-coagents-skill-vs-app/report.docx)。

<p align="center">
  <img src="examples/04-coagents-skill-vs-app/figures/fig1_quadrant.png" alt="CoAgents 下一代演进路线四象限评估图" width="48%">
  <img src="examples/04-coagents-skill-vs-app/figures/fig4_debate_matrix.png" alt="CoAgents 自我演进辩论末轮双盲交锋矩阵与拒绝分布" width="48%">
  <br>
  <em>▲ 压轴案例实产配图：左为五条演进路线四象限评估，右为第 2 轮双盲交锋矩阵与“有据拒绝”立场分布</em>
</p>

---

## 3 步快速安装与上手

核心流程与离线 HTML 导出**仅依赖 Python 3.9+ 标准库**，零强制第三方依赖。

### 1. 克隆到你的 Agent Skills 目录

放入 Codex / Antigravity / Claude Code 等宿主读取的 Skills 目录（通用路径示例 `~/.agents/skills/CoAgents`）：

```bash
git clone https://github.com/zxinwang/CoAgents.git ~/.agents/skills/CoAgents
```

### 2. 运行 `--doctor` 一键体检（零模型消耗，不读任何密钥）

```bash
python ~/.agents/skills/CoAgents/scripts/probe_env.py --doctor
```

它会一眼告诉你当前 Python 解释器、各外部 CLI 是否装好登录，以及可选依赖状态。若想接入跨家族多模型，按需安装并登录以下 CLI 即可：

| CLI | Windows (PowerShell) 安装 | macOS / Linux 安装 | 登录方式 |
|---|---|---|---|
| **Codex** | `npm install -g @openai/codex` | `npm install -g @openai/codex` | `codex login` |
| **CodeBuddy** | `irm https://copilot.tencent.com/cli/install.ps1 \| iex` | `curl -fsSL https://copilot.tencent.com/cli/install.sh \| bash` | 运行 `codebuddy` 按提示或 `/login` |
| **Antigravity (`agy`)** | `irm https://antigravity.google/cli/install.ps1 \| iex` | `curl -fsSL https://antigravity.google/cli/install.sh \| bash` | 运行 `agy` 按提示登录 |

如需开启 **高清自动配图** 与 **Word (`.docx`) 导出**（缺失时自动优雅降级仅导出 HTML + MD）：

```bash
python -m pip install python-docx matplotlib
```

*(已内置 Windows Conda `Library/bin` DLL 动态兼容，无需手动 `conda activate`。若使用外部 L2 CLI，首次派发前按 `--doctor` 提示跑一行 `--refresh --smoke CLI=MODEL` 即可完成 24 小时有效连通验证。)*

### 3. 发一句话直接开跑

```text
用 CoAgents 辩论：<你的技术选型、科研方向或战略评估课题>
```

---

## 进阶技术细节（点击展开）

<details>
<summary><strong>⚙️ 六阶段状态机与 L1 / L2 / L3 多通道调度机制</strong></summary>

1. **阶段 0（筹备与确认）**：`probe_env.py` 探测本机环境与 24h 连通缓存，`workspace.py init/prepare` 锁定阵容与字节一致的中立 `brief.md`，未获用户明确确认绝不启动辩手。
2. **阶段 1（独立提案）**：所有席位在完全独立上下文中成稿，文首必填 ≤300 字 `## 核心摘要`，文末必填 `## 核心押注` 与 `## 主动放弃的代价`。
3. **阶段 2（匿名交叉评审）**：`anonymize.py` 生成随机 `job_...` 路由与私有映射表；每份盲审硬控聚焦 **3–5 条最高价值批评（硬上限 6 条）**，同类问题强制合并。
4. **阶段 3（匿名回应与修订）**：按「接受 / 部分接受 / 拒绝 / 需实验验证」逐条回应，回应与完整修订稿分离落盘；校验成本守恒并允许有据坚守。
5. **阶段 4（轮次门控）**：裁判核查实质改动与剩余争议，决定继续下一轮盲审还是锁盘进入终裁。
6. **阶段 5（还原、核实与三轨交付）**：还原身份映射，通过工具检索登记外部凭证（`workspace.py evidence`），调用 `render_charts.py` 统计真实档案生成配图，经 `export_report.py` 闭档输出 MD / HTML / Word。

| 通道 | 运行方式 | 适用场景 |
|---|---|---|
| **L2（推荐）** | 只读无头直连 `codex` / `codebuddy` / `agy` 固定模型 slug | 跨模型家族全自动异构对抗，支持 `--pure-judge` 纯裁判模式（0 宿主子代理参战） |
| **L3（文件接力）** | 自动生成完整提示词文件，粘贴给任意网页/桌面模型并存回回复后说「继续」 | 接入 Claude / Gemini / DeepSeek 网页端等任意外部模型 |
| **L1（宿主兜底）** | 宿主原生独立 Subagent | 无外部 CLI 时零配置体验（全席同源时自动提示） |

</details>

<details>
<summary><strong>🔒 双盲隔离、成本守恒红线、SHA-256 留痕与隐私边界</strong></summary>

- **模板严格隔离**：运行时输入包由 `workspace.py` 按阶段拼装，仅注入辩手专用模板，辩手永远看不到 `judge-verdict.md`。
- **反滑跪与成本守恒**：只要接受或部分接受并新增模块、算力、实验臂、场景或统计工作，必须显式填写 `删减或弱化：` 兑现代价守恒；把方案缝合成“全能缝合怪”会扣分。
- **防自曝与只读隔离**：`anonymize.py` 自动扫描身份泄露词表；L2 外部 CLI 在隔离临时目录以只读、禁工具、禁 MCP、禁会话持久化模式运行，仅经 UTF-8 stdin/stdout 传输文本。
- **严禁读取任何密钥/Token 文件**：所有外部 CLI 仅复用用户本地既有登录状态，脚本绝不读取任何凭证文件或环境变量密钥；所有历史产物按 SHA-256 登记于 `state.json` 防静默篡改；Skill 本体运行时只读，且不做任何虚构 Token 或预算估算。

</details>

<details>
<summary><strong>📁 仓库目录结构与核心脚本说明</strong></summary>

```text
CoAgents/
├── README.md                              # 英文主页
├── README_zh.md                           # 简体中文主页
├── SKILL.md                               # Skill 主入口规范（供 Agent 宿主加载）
├── LICENSE                                # MIT 开源协议
├── assets/                                # README 真实交付件页面截图
│   ├── preview-cover.png
│   ├── preview-critique.png
│   └── preview-charts.png
├── scripts/
│   ├── probe_env.py                       # 环境探测、--doctor（含 CPU/RAM/GPU 快照）与 L2 适配器
│   ├── workspace.py                       # 状态机、register-eval、原子落盘与 L2/L3 调度校验
│   ├── exp_runner.py                      # 动态 CPU/RAM/GPU 调度器、活跃度看门狗与安全拦截
│   ├── research_proxy.py                  # 受控联网检索/抓取与 AST 沙箱离线 Python 验算代理
│   ├── anonymize.py                       # 私有映射、匿名代码/日志打包（exp-bundle）与防泄露扫描
│   ├── render_charts.py                   # 300 DPI 配图与自动档案交锋矩阵引擎
│   └── export_report.py                   # 单文件离线 HTML 与 Word (.docx) 导出（含实证彩色徽章）
├── templates/                             # 辩手隔离模板与裁判终裁模板
├── references/                            # 通道适配契约（adapters.md）与评分规则（rubric.md）
└── examples/                              # 4 个完整脱敏跨领域案例（MD + HTML + DOCX + 配图）
    ├── 01-vla-vs-explicit-slam/
    ├── 02-slam-next-breakout/
    ├── 03-frontend-vs-ai-agent/
    └── 04-coagents-skill-vs-app/          # 压轴：CoAgents 自我演进 2 轮异构辩论（Dogfooding）
```

</details>

---

## License

基于 [MIT License](LICENSE) 开源。
