<div align="center">

# CoAgents

**面向 AI Coding Agent 的多模型双盲对抗科研辩论 Skill**

*跨模型家族真实独立上下文 · 严格双盲匿名互评 · 反滑跪成本守恒修订 · 联网核实三轨交付（Markdown + 离线 HTML + Word）*

<p>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-0F4C5C.svg" alt="MIT License"></a>
  <img src="https://img.shields.io/badge/Python-3.9%2B-335C67.svg" alt="Python 3.9+">
  <img src="https://img.shields.io/badge/Skill-Multi--Agent%20Debate-E09F3E.svg" alt="Multi-Agent Skill">
  <img src="https://img.shields.io/badge/Mode-Any%20Judge%20%7C%20Pure%20Judge-1B7A57.svg" alt="Any Judge">
</p>

<p>
  <a href="README.md">English</a> | <strong>简体中文</strong>
</p>

<img src="assets/workflow.png" alt="CoAgents 六阶段双盲对抗架构图" width="100%">

</div>

---

## 为什么需要「异构双盲反滑跪」科研辩论？

单模型直接回答复杂科研选题或技术路线评估时，极易陷入**视角盲区、迎合用户（Sycophancy）与隐瞒代价**；而在同一对话中让一个模型“一人分饰三角”讨论，本质仍是同源先验的回声室。

| 对比维度 | 单模型直答 / 同对话角色扮演 | **CoAgents（跨家族双盲对抗）** |
|---|---|---|
| **上下文与模型独立性** | 共享同一上下文与同源先验偏差 | **真实隔离上下文**，跨 CLI / 跨模型家族异构对抗（`codex` / `codebuddy` / `agy` / L3 文件接力） |
| **评审信噪比** | 客套泛泛而谈或冗长凑数 | **严格双盲盲审**（随机 `job_xxx` 路由），单份强制聚焦 **3–5 条最高价值批评（硬上限 6 条）** |
| **反滑跪与成本守恒** | 来者不拒，把方案缝合成面面俱到的“全能缝合怪” | **成本守恒硬纪律**：新增模块/算力/实验臂必须显式填写 **`删减或弱化：`**；有据坚守或诚实标待验反获加分 |
| **证据与幻觉防线** | 事实、推演与臆测混杂 | 强制区分工具核实凭证 **`[已核实:ID]`**、未实测 **`[待实证]`** 与拟定参数 **`[设定值]`** |
| **最终交付形态** | 零散聊天记录 | **咨询研报级三轨成品**：Markdown + 零 CDN 离线 HTML（Base64 配图 + 折叠档案）+ 专业排版 Word（`.docx`） |

---

## 核心六阶段闭环工作流与通道架构

```mermaid
flowchart LR
    S0["阶段 0：筹备与确认<br/>probe_env + 中立 brief.md"] --> S1["阶段 1：独立提案<br/>跨模型独立上下文成稿"]
    S1 --> S2["阶段 2：匿名交叉盲审<br/>随机路由 · 3–5 条高信噪比批评"]
    S2 --> S3["阶段 3：反滑跪修订<br/>成本守恒 · 强制删减核查"]
    S3 --> S4{"阶段 4：轮次门控<br/>继续 / 达上限 / 需实验裁决"}
    S4 -- "开启下一轮" --> S2
    S4 -- "进入终裁" --> S5["阶段 5：核实终裁三轨交付<br/>凭证核实 + 300 DPI 配图 + MD/HTML/Word"]
```

| 通道层级 | 运行方式 | 适用场景 |
|---|---|---|
| **L2（推荐）** | 只读无头直连 `codex` / `codebuddy` / `agy` 固定模型 slug | 跨模型家族全自动异构对抗，支持 **Pure Judge 纯裁判模式**（0 个宿主原生子代理参战） |
| **L3（本地文件接力）** | 自动生成完整隔离提示词，外部模型回复存盘后说「继续」即可自动续接 | 接入任意网页端/桌面端模型（如 Claude、Gemini、DeepSeek 等）参与双盲辩论 |
| **L1（宿主原生兜底）** | 宿主原生独立 Subagent | 未装外部 CLI 时零配置开箱体验（全席同源时自动加粗提醒） |

---

## 核心特性

- **Any Judge 与 Pure Judge**：最先收到课题的 Agent 担任裁判，负责中立任务书、双盲路由、防泄露校验、证据核实与深度终裁；开启 `--pure-judge` 时保证 **0 个宿主子代理参战**。
- **全员同题与模板严格隔离**：所有席位读取字节一致的中立 `brief.md`；L2/L3 输入包按阶段仅注入对应辩手模板，辩手**永远看不到裁判终裁模板**（`judge-verdict.md`）。
- **成本守恒与反滑跪**：初稿末尾强制锁定可证伪的 `## 核心押注` 与 `## 主动放弃的代价`；阶段 3 回应评审时，只要接受/部分接受并带来任何新增成本，必须写清 `删减或弱化：` 兑现守恒。
- **高清自动配图与三轨专业交付**：`render_charts.py` 直接读取 `state.json` 与 `round_01` 真实档案自动生成《末轮双盲交锋矩阵与立场统计图》及多张专题信息图；`export_report.py` 一键导出洁净 Markdown、单文件离线 HTML（吸顶目录 + Base64 插图 + 折叠原始档案）与深海青专业 Word（`.docx`，宽表自动横页、零反引号透出、附录自动生成无冗余）。
- **零强制依赖 + 优雅降级**：核心调度与离线 HTML 导出仅用 Python 3.9+ 标准库；`python-docx` 与 `matplotlib` 为可选增强（内置 Windows Conda `Library/bin` DLL 动态兼容，免手动 `conda activate`），缺失时优雅降级不阻断主流程。

---

## 案例画廊与高清配图预览（3 个脱敏跨领域实产案例）

以下 3 份深度研报均由 CoAgents **纯裁判模式（3 席跨模型外部辩手，0 宿主子代理参战）** 真实跑出，已完成彻底脱敏并通过新版导出引擎重排：

| 编号 | 案例课题与领域 | 对抗规模与核实证据底座 | 三轨成品直达 |
|---|---|---|---|
| **01** | **具身智能 / 机器人**<br>未来 3 年端到端 VLA 会取代移动操作中的显式 SLAM 吗？ | 3 席跨模型 · 6 份盲审 · **60 条批评**<br>**12 条已核实公开 arXiv 论文**（RT-2、OpenVLA、π0、ORB-SLAM3、FAST-LIO2、LT-mapper、DynaMem 等） | [Markdown](examples/01-vla-vs-explicit-slam/report.md) · [离线 HTML](examples/01-vla-vs-explicit-slam/report.html) · [Word (.docx)](examples/01-vla-vs-explicit-slam/report.docx) |
| **02** | **自主移动机器人 / 商业战略**<br>未来 3–5 年 SLAM 产业最先爆发的方向是什么？ | 3 席跨模型 · 6 份盲审 · **18 条批评**<br>**8 条已核实行业与学术凭证**（IFR、DHL×Locus、LT-mapper、DynaMem、3DGS-SLAM 等） | [Markdown](examples/02-slam-next-breakout/report.md) · [离线 HTML](examples/02-slam-next-breakout/report.html) · [Word (.docx)](examples/02-slam-next-breakout/report.docx) |
| **03** | **AI 编程 / 软件工程就业**<br>AI 编程 Agent 3 年内会不会大规模替代传统前端工程师？ | 3 席跨模型 · 6 份盲审 · **28 条高信噪比批评**<br>**6 条已核实一手实证**（Stanford ADP、METR 2025 RCT、Stack Overflow 2025、美国 BLS） | [Markdown](examples/03-frontend-vs-ai-agent/report.md) · [离线 HTML](examples/03-frontend-vs-ai-agent/report.html) · [Word (.docx)](examples/03-frontend-vs-ai-agent/report.docx) |

### 案例高清配图直览

#### 案例 01 · 具身智能：端到端 VLA vs 显式 SLAM（[`examples/01-vla-vs-explicit-slam/`](examples/01-vla-vs-explicit-slam/)）
| 六大技术路线四象限评估图 | 四层窄接口分层共存闭环架构图 |
| :---: | :---: |
| <img src="examples/01-vla-vs-explicit-slam/figures/fig1_quadrant.png" alt="VLA vs SLAM 四象限图" width="100%"> | <img src="examples/01-vla-vs-explicit-slam/figures/fig2_architecture.png" alt="VLA vs SLAM 架构图" width="100%"> |

| 单机年总账与跨房漂移捕获域双联图 | 自动读取档案生成的 60 条双盲交锋矩阵图 |
| :---: | :---: |
| <img src="examples/01-vla-vs-explicit-slam/figures/fig3_cost_and_drift.png" alt="VLA 成本与漂移双联图" width="100%"> | <img src="examples/01-vla-vs-explicit-slam/figures/fig4_debate_matrix.png" alt="VLA 60条交锋矩阵" width="100%"> |

#### 案例 02 · 机器人商业战略：未来 3–5 年 SLAM 爆发方向（[`examples/02-slam-next-breakout/`](examples/02-slam-next-breakout/)）
| 八大方向商业落地潜力四象限图 | 可回滚长时地图运维四阶段闭环图 |
| :---: | :---: |
| <img src="examples/02-slam-next-breakout/figures/fig1_quadrant.png" alt="SLAM 爆发四象限图" width="100%"> | <img src="examples/02-slam-next-breakout/figures/fig2_architecture.png" alt="长时地图运维闭环图" width="100%"> |

| 5 站小客户 vs 30 站连锁多仓盈亏曲线 | 自动读取档案生成的 18 条双盲交锋矩阵图 |
| :---: | :---: |
| <img src="examples/02-slam-next-breakout/figures/fig3_cost_comparison.png" alt="SLAM 成本对比图" width="100%"> | <img src="examples/02-slam-next-breakout/figures/fig4_debate_matrix.png" alt="SLAM 18条交锋矩阵" width="100%"> |

#### 案例 03 · AI 编程与就业：传统前端 vs AI Agent（[`examples/03-frontend-vs-ai-agent/`](examples/03-frontend-vs-ai-agent/)）
| 前端细分赛道自动化上限与抗替代黏性四象限图 | 四杠杆传导闭环 + 双轨验证决策框架图 |
| :---: | :---: |
| <img src="examples/03-frontend-vs-ai-agent/figures/fig1_quadrant.png" alt="前端赛道四象限图" width="100%"> | <img src="examples/03-frontend-vs-ai-agent/figures/fig2_architecture.png" alt="四杠杆传导闭环图" width="100%"> |

| 2029 净编制情景算账与需求/验收双灵敏度图 | 自动读取档案生成的 28 条双盲交锋矩阵图 |
| :---: | :---: |
| <img src="examples/03-frontend-vs-ai-agent/figures/fig3_headcount_scenarios.png" alt="前端编制情景算账图" width="100%"> | <img src="examples/03-frontend-vs-ai-agent/figures/fig4_debate_matrix.png" alt="前端 28条交锋矩阵" width="100%"> |

---

## 3 步快速开始与 `--doctor` 体检

### 第 1 步：安装到 Agent Skills 目录

```bash
git clone https://github.com/zxinwang/CoAgents.git ~/.agents/skills/CoAgents
```

### 第 2 步：运行 `--doctor` 一键环境体检（零模型请求、严禁读取密钥）

```bash
python ~/.agents/skills/CoAgents/scripts/probe_env.py --doctor
```

`--doctor` 会输出当前 Python 解释器路径（`sys.executable`）、`codex` / `codebuddy` / `agy` 安装与登录状态，以及可选依赖 `python-docx` / `matplotlib` 的就绪状态（自动兼容 Windows Conda DLL 目录）与逐项一行修复命令。

#### 外部多模型 CLI 一键安装与登录指引

| CLI | Windows (PowerShell) 安装 | macOS / Linux 安装 | 登录命令 |
|---|---|---|---|
| **Codex** | `npm install -g @openai/codex` | `npm install -g @openai/codex` | `codex login` |
| **CodeBuddy** | `irm https://copilot.tencent.com/cli/install.ps1 \| iex` | `curl -fsSL https://copilot.tencent.com/cli/install.sh \| bash` | `codebuddy`（启动后按提示或 `/login` 登录） |
| **Antigravity (`agy`)** | `irm https://antigravity.google/cli/install.ps1 \| iex` | `curl -fsSL https://antigravity.google/cli/install.sh \| bash` | `agy`（启动后按提示登录） |

如需启用 **300 DPI 高清配图**与 **Word（`.docx`）导出**，按需安装两个可选依赖：

```bash
python -m pip install python-docx matplotlib
```

### 第 3 步：验证指定外部模型连通（可选，仅 L2 异构模式需要）

```bash
python ~/.agents/skills/CoAgents/scripts/probe_env.py --refresh --smoke codex=<MODEL_SLUG> --smoke codebuddy=<MODEL_SLUG>
```

---

## 一句话零配置启动与 Pre-flight 交互体验

安装完成后，在任意支持 Skills 的 AI Agent 对话框中输入一句话即可启动：

```text
用 CoAgents 辩论：未来 3 年端到端 VLA 会取代移动操作中的显式 SLAM 吗？
```

1. **静默探测与自动组阵**：默认采用「深度科研局（`--preset deep`）」优先混搭跨 CLI、跨模型家族主力模型（至多 3 席），并生成全席共享的中立任务书 `brief.md`。
2. **阶段 0 精简确认单（Pre-flight）**：输出 5 列阵容表、`brief.md` 链接与编号菜单（`1. 直接开跑` / `2. 换模型或切换预设` / `3. 修改轮数或任务书`）；**仅当可用外部 CLI 不足或无法跨家族配阵时**，菜单下方会追加 2 行紧凑提示，告知可直接回复「开跑」用宿主模式启动，或运行 `--doctor` 查看 CLI 一键安装登录指引（完整异构环境不打扰）。
3. **透明播报与自动三轨交付**：回复「`1`」或「`开跑`」后自动跑完 阶段 1–5，最终一站式交付 `final.md`、`final.html` 与 `final.docx`。

---

## 仓库目录结构

```text
CoAgents/
├── README.md                              # 英文主文档（GitHub 默认首页）
├── README_zh.md                           # 简体中文完整文档
├── SKILL.md                               # Skill 主入口规范（阶段 0–5 调度与容错边界）
├── LICENSE                                # MIT 开源协议
├── assets/
│   └── workflow.png                       # 六阶段双盲对抗核心闭环架构图
├── scripts/
│   ├── probe_env.py                       # 环境探测、--doctor 体检、--preset 组阵与 L2 适配器
│   ├── workspace.py                       # 状态机、原子落盘、L2/L3 调度与格式/证据校验
│   ├── anonymize.py                       # 私有身份映射、匿名发布与防自曝扫描
│   ├── render_charts.py                   # 300 DPI 咨询研报配图与交锋矩阵引擎
│   └── export_report.py                   # 单文件离线 HTML 与专业 Word (.docx) 导出引擎
├── templates/                             # 辩手隔离模板与裁判专属终裁模板
├── references/                            # 通道适配契约（adapters.md）与评分规则（rubric.md）
└── examples/                              # 3 个脱敏跨领域案例（MD + HTML + DOCX + 高清配图）
    ├── 01-vla-vs-explicit-slam/
    ├── 02-slam-next-breakout/
    └── 03-frontend-vs-ai-agent/
```

---

## 隐私与只读安全边界

- **严禁读取任何密钥/Token 文件**：所有外部 CLI 仅复用用户本地既有登录状态，脚本绝不读取任何凭证或环境变量密钥。
- **隔离只读执行**：L2 外部辩手运行于隔离临时目录，禁用写盘、内置工具与 MCP，仅通过 UTF-8 stdin/stdout 交换纯文本。
- **只读 Skill 与哈希防篡改**：Skill 本体运行时严格只读；所有历史初稿、盲审、回应与修订均经 SHA-256 校验登记于 `state.json`。
- **零预算估算噪音**：全程不做任何虚构 Token 或费用估算，聚焦真实交付进度、交锋统计与可核验证据。

## License

本项目基于 [MIT License](LICENSE) 开源。
