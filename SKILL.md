---
name: coagents
description: "CoAgents 多智能体科研辩论。用于用户要求独立提案、匿名交叉评审、讨论方案代价并验证修订，或希望通过本地文件接力引入外部模型。"
---

# CoAgents V1.0.0

最先收到课题的 Agent 担任 Judge（Any Judge）。用户选择 Pure Judge 时，Judge 只负责组织、匿名、验收、核实凭证与裁决，**0 个宿主原生 Subagent 参战**，全部席位走 L2 或 L3。参与者只与 Judge 交接，正文走本地目录（Judge-only Communication）。各席使用真实独立上下文，按[适配规则](references/adapters.md)区分上下文、模型与模型家族独立性。

## 一句话零配置启动与新手引导

当用户仅输入一句 `用 CoAgents 辩论：<课题>`（未指定任何模型、通道或参数）时，任意宿主裁判按以下四步主动丝滑引导：

1. **静默探测环境与缓存**：在工作区运行 `probe_env.py --workspace W --preset deep`；若尚无有效缓存，先静默执行一次零模型调用的轻量探测 `probe_env.py --workspace W`。若可用外部 L2 席位不足且用户需要排查，可用 `probe_env.py --workspace W --doctor` 一次性体检 CLI 安装、登录、可选依赖（`python-docx` / `matplotlib`）及修复命令，全程不发送模型请求。
2. **自动组阵与中立任务书**：默认按“深度科研局（`--preset deep`）”优先混搭跨 CLI、跨家族主力模型（3 席，默认 1 轮），调用 `workspace.py init --workspace W --slug TOPIC`（传入 `--preset` 返回的 `argv`），并按[任务书模板](templates/brief-and-setup.md)撰写所有席位共享的中立 `brief.md`。
3. **阶段 0 暂停并输出引导确认单**：直接展示 `workspace.py prepare D` 输出的引导确认单（五列阵容表 + `brief.md` 链接 + 可复制启动配置块 + 编号菜单：`1. 直接开跑` / `2. 换模型或切换预设` / `3. 修改轮数或任务书`，支持用户回复数字或自然语言）。未收到明确放行且 L2 实测未全部就绪前，绝不启动辩手。
   - **极简可复制启动配置块（默认兼顾安全与自由度，零配置负担）**：
     ```text
     1. <cli>: <model>
     2. <cli>: <model>
     3. <cli>: <model>
     轮数: <N> | 模式: <纯裁判 / 常规>
     取证模式: 自主联网 / 裁判预制 / 纯闭卷 | 实证模式: 关闭 / 闭环实测 | Skill: <名称或 none>
     ```
     - **`实证模式`（默认 `关闭`；可切换 `闭环实测` / `--empirical-mode empirical`）**：开启后升级为「写代码 → 动态排队实跑 → 凭日志写初稿 → 匿名代码/日志双盲互评 → 修代码重跑（或 `reuse_previous`）→ 成本守恒终裁」全闭环，由 `exp_runner.py` 调度 CPU/RAM/GPU（含 `nvidia-smi` 动态显存/内存排队、预热冷却期混跑、活跃度看门狗与进程树强杀），无 GPU 自动降级纯 CPU。
     - **`取证模式`（默认 `自主联网`）**：
       - `自主联网`（`--evidence-mode autonomous`）：**阶段 1（初稿）与阶段 3（修订）**支持辩手独立自主检索与安全 Skill/离线 Python 验算；**阶段 2（双盲评审）**默认关闭对外联网（防止把对手匿名稿内容拼入外部搜索导致泄露），仅允许离线 Python 验算或核对提案中已给出的公开出处。系统按本机 CLI 实测能力自动分流：`codex`（`--search` + 禁用 `shell_tool`/`unified_exec`/`view_image`）与 `codebuddy`（`--tools=WebSearch,WebFetch` + 显式禁用本地文件/Shell 工具）走**受限原生联网**；`agy` 等无法剥离本地读盘工具的 CLI 严格保持 0 工具，走**「辩手自主点菜，CoAgents 统一代跑」**（私密回填本席结果，物理 0 扫盘）。
       - `裁判预制`（`--evidence-mode prefab`）：沿用 v0.5.0 裁判预制只读证据包（`shared_evidence/evidence_pack.md` + `[预制凭证:PE0X]`），辩手全程断网。
       - `纯闭卷`（`--evidence-mode closed`）：全程断网零工具纯文本对抗。
     - **`Skill`（默认 `none`）**：可填 `probe_env.py --list-skills` 探测出的候选只读方法论 Skill 名称（仅注入 ≤1,800 字只读方法论卡片，辩手不执行其本地脚本）。Pre-flight 确认单最多展示 **5–6 个**高匹配纯只读方法论候选，其余折叠为 `等共 N 个（运行 probe_env.py --list-skills 查看全量）`，严禁刷屏。
   - **条件触发提示（仅外部 CLI 不足时显示）**：仅当探测到可用外部 CLI 数量不足（0 个或无法组成跨模型家族配阵）时，在启动确认单下方追加 2 行紧凑提示，告知用户可直接回复「开跑」用当前/宿主模式运行，或执行 `python scripts/probe_env.py --doctor` 查看 `codex` / `codebuddy` / `agy` CLI 的一键安装与登录指引；已有完整异构外部 CLI 环境的用户不显示此提示。
4. **全程透明播报与自动三轨交付**：放行后，阶段 1–4 每完成一步输出一行简短进度播报；阶段 5 自动完成联网核实凭证、撰写深度研报风 `final/final.md`、调用 `render_charts.py` 生成 300 DPI 配图，并经 `workspace.py advance D` 闭档导出离线 `final/final.html` 与可选 `final/final.docx`。

预设档位说明：
- **深度科研局（默认）**：`--preset deep`，优先混搭不同 CLI 与模型家族主力模型（至多 3 席，默认 1 轮，可改为最多 2 轮）。
- **快速局**：`--preset quick`，优先已验证的 Flash / Lite 等轻量模型，完成 1 轮。
- **本机兜底局**：`--preset local`，无可用外部 L2 时切至宿主原生 Subagent 并加粗显示同源提醒；若宿主不支持独立 Subagent 则提供 L3 文件接力。
- **Pure Judge 优先于预设**：用户要求纯裁判时加 `--pure-judge`；可验证 L2 不足两席时与用户确认 L3 补位或等待恢复。

## 阶段 0–5 执行流程

0. **筹备与确认。** 拟定阵容、写 `brief.md`、运行 `workspace.py prepare D` 呈现引导确认单。阶段 0 默认不强制联网耗时（`证据包: 关闭 | 静态 Skill: none`）。用户需调整阵容、通道、模型或轮数时，用 `workspace.py configure D` 重设并重新出表；收到明确放行且全部 L2 均具 24 小时有效实测后：
   - **若用户开启证据包**：在**阶段 1 任务派发前**（支持阶段 0 确认前，或收到用户确认后、派发首个阶段 1 任务前），裁判用宿主联网/只读能力搜集 3–6 条中立核心事实或读取用户指定的本地只读材料，整理为带 `[预制凭证:PE01]` 与精确出处/日期的 `shared_evidence/evidence_pack.md`，运行 `workspace.py register-evidence-pack D [--source ...]` 冻结写入 `manifest.json` 并在 `state.json` 记录 `evidence_pack_sha256`。阶段 1 启动后只读不可改、不可重复覆盖；严禁将任何对手稿件或映射表写入 `shared_evidence/`。
   - **若用户授权静态 Skill**：先通过 `probe_env.py --workspace W --list-skills` 获取经安全过滤的只读方法论候选清单（自动排除 `CoAgents`、`research-debate` 与高危操作类 Skill，并将重度依赖脚本执行的工具型 Skill 默认降级不推荐），在**阶段 1 任务派发前**用 `workspace.py register-static-skills D --skill-source ...`（或 `--skill-card NAME=PATH`）蒸馏为紧凑只读卡片（单卡硬上限 1,500–2,000 字符，严禁塞入脚本源码），冻结落盘至 `shared_skills/` 并登记 SHA-256。
   - **若用户开启实证模式（`实证模式: 闭环实测`）**：在确认后、阶段 1 首个任务派发前，裁判登记并冻结只读实验声明（`dataset_dir`、可选 `repo_dir`、`python_exe`、锁定评测脚本与划分清单 SHA-256），运行 `workspace.py register-eval D --dataset-dir ... --eval-script ... [--repo-dir ...] [--split-manifest ...] [--python-exe ...] [--primary-metric ...]` 冻结写入 `shared_eval/` 并记录 `eval_spec_sha256`。阶段 1 启动后锁定文件与评测脚本只读不可篡改。
   - 调用 `workspace.py advance D --confirm` 进入阶段 1。
1. **独立提案（闭环实测拆为 1a → 队列实跑 → 1b）。** 各席位读取同一份已登记 `brief.md`；若已冻结 `shared_evidence/evidence_pack.md` 或 `shared_skills/`，脚本以**字节完全一致**方式同步附入输入包。
   - *常规模式*：辩手按[辩手初稿模板](templates/debater-proposal.md)直接成稿（文首 `## 核心摘要` ≤300 字，文末 `## 核心押注` 与 `## 主动放弃的代价`）。
   - *闭环实测模式*：`1a` 通过 `workspace.py run-l2 D TASK --phase code` 让各模型输出最小验证代码（统一补丁或独立脚本）与 `exp_manifest.json`（含资源申报）；裁判核查合理性后执行**一条阻塞命令** `exp_runner.py run-queue D --round 0` 调度全部实验与锁定评测，汇总 ≤25 行极简回执；`1b` 通过 `workspace.py run-l2 D TASK --phase write` 将各席**自己的**真实回执与压缩日志摘要（硬裁剪 ≤4,500 字符）私密回填给对应模型撰写初稿（强制标注 `[实证日志:R0X]` / `[代码核验:K0X]`，失败必须标 `[实验失败:F0X]` 并如实分析原因）。
2. **匿名交叉评审。** Judge 用 `anonymize.py init-map` 建立私有映射并发布匿名提案。默认每篇两位非作者评审（两席时一位）。每个评审上下文**仅注入**[辩手盲审模板](templates/debater-review.md)、[评分规则](references/rubric.md)以及已冻结的 `shared_evidence/evidence_pack.md`（不注入 `shared_skills/` 卡片，绝不暴露裁判终裁模板）。**闭环实测模式下**，自动通过 `anonymize.py` 剥离路径、分支名、用户名与模型名，将**匿名提案 + 匿名代码 diff/脚本 + 不可篡改原始回执与实际资源消耗**一并打包送审，重点审计数据泄露、偷换划分、弱基线、硬编码假指标、代码 Bug、静默异常与性能—算力投入产出比。**单份盲审硬控聚焦 3–5 条最高价值批评（硬上限 6 条，同类项强制合并）**。
3. **匿名回应与修订（闭环实测支持修代码重跑或 `reuse_previous`）。** Judge 用 `anonymize.py review` 发布逐件盲评并登记。闭环实测模式下先经 `run-l2 D TASK --phase code` 提交回应后的修订代码与清单（无必要重跑可显式标注 `reuse_previous`），裁判单命令 `exp_runner.py run-queue D --round <r>` 重跑，再经 `run-l2 D TASK --phase write` 私密回填新回执并生成逐项回应与完整修订稿。常规模式直接派发。新上下文仅注入[辩手回应与修订模板](templates/debater-response.md)、[评分规则](references/rubric.md)、作者上一版全文、全部盲评及共享只读证据/卡片。附核心纪律：**保留可辩护的核心押注；新增模块、算力、复杂度、实验臂、场景或统计工作必须填写 `删减或弱化：` 兑现成本守恒；无意支付代价时应有据拒绝或诚实标“需实验验证”。**
4. **轮次门控。** Judge 核查实质改动、结构告警与剩余争议，记录决定与理由。达到轮数上限、无实质修订、或分歧只能靠实机实验裁决时结束并进入阶段 5；否则回到阶段 2。
5. **终裁与深度研报交付。** 用 `anonymize.py restore` 还原身份映射，运行 `workspace.py verify-citations D` 汇总全席 `[自主检索:S0X]` / `[工具验算:T0X]` / `[实证日志:R0X]` / `[代码核验:K0X]` / `[实验失败:F0X]` 徽章与私有回执，核查全部初稿、修订稿、盲审与逐条回应，并通过工具复核关键外部文献/案例与实验结果（复核通过登记为 `[已核实:ID]`）。严格按[裁判终裁深度研报模板](templates/judge-verdict.md)撰写 `final/final.md`：
   - **去公式研报风**：告别论文公式墙，用直白机制闭环 + 一句话逻辑口诀 + 具象算例 `[示意算例]` 讲透机理（保留关键工程门槛数值）；
   - **一页纸核心结论**：开篇放置 `> [!KEY]` 高亮卡片，4 条加粗短句讲清首选方向、为什么是它（直接点名模型，不写“三席”“原主张方”）、何时翻转、第一步怎么验；
   - **各模型观点与淘汰/采纳速览**：紧接核心结论卡片后、进入第一章前，必须放置紧凑总览表（**模型名称**｜**最初主张与末轮演变**｜**终裁处置**｜**被淘汰/未选作首选核心原因或裁判补丁**；闭环实测模式同步列出**关键实测指标与算力消耗**），直呼清晰易读的模型真名；
   - **终裁正文禁用抽象代称**：阶段 1–4 匿名机制不变，但阶段 5 已揭盲终裁正文（含核心结论、趋势分歧、推荐方案、对比表、末轮交锋卡片与图注）**彻底禁用**“辩手”“选手”“参辩席位”“某席”“三席”“Proposal A / B / C”“原主张方”等抽象代称，一律直呼模型真名（仅同模型跨通道冲突时括号附注通道名；`Proposal_A/B/C` 仅保留在文末自动生成的附录映射表与原始归档路径中供溯源）；
   - **打破文字墙**：单自然段 120–150 字、结论先行加粗，善用 `> [!KEY]`、`> [!CASE]`、`> [!WARN]` 语义卡片；
   - **真实案例与推演**：已核实文献/案例禁止只甩链接，须用 `> [!CASE]` 拆清“痛点 → 做法 → 支撑与局限”，并补 1 个 `[典型情景推演]` 对照表与 1 个 `[示意算例]`；
   - **高清配图（可选依赖优雅降级）**：运行 `render_charts.py D [--spec charts_spec.json]`，自动从真实档案统计生成《末轮双盲交锋矩阵与立场统计图》（默认显示去通道前缀的干净模型名，动态留白与按词换行，杜绝截断或撞框），并按需生成 2–3 张 300 DPI 专题信息图（四象限评估图、分层闭环架构图、成本/阈值双联图）；环境无 `matplotlib` 时自动跳过不报错；
   - **末轮交锋与批驳实录**：置于附录前，先给《全轮交锋一页总览表》，再按各参辩模型以紧凑红边 `> [!CRITIQUE]` 卡片呈现（标题直呼模型真名，不写 `Proposal A / B / C`），受批驳原观点用 `==!...!==` 深红加粗标出，注明评审模型、编号、理由、立场与修订核对；
   - **洁净引用与三轨导出**：正文禁止残留 `../round_01/.../job_xxx.md` 等本地相对哈希路径（统一收口至附录索引表），保留全部已核实外部可点击链接。用 `workspace.py advance D` 闭档并自动经 `export_report.py` 导出单文件离线 `final/final.html`（Base64 内联图片 + Sticky TOC + 一键打印 + 折叠原始档案）与专业 `final/final.docx`（深海青封面与表头、彩色卡片、宽表自动横页、自适应插图与页码；无 `python-docx` 时优雅降级）。重编已闭档终裁时，先逐字节备份旧三轨至 `final/archive_v1/` 并生成 `final/revision_v2.json`。

## 调度、容错与边界

- **阶段进度播报**：每完成阶段 1–4 之一，在当前对话汇报一行已验收进度（如“阶段 2 完成：6/6 份双盲评审已校验（共 24 条高信噪比批评），进入阶段 3 匿名回应与修订”）。
- **模板严格隔离**：L2/L3 输入包由 `workspace.py` 按阶段自动拼装，仅注入对应辩手模板（`debater-proposal.md` / `debater-review.md` / `debater-response.md`），辩手永远看不到 `judge-verdict.md`。
- **L2 / L3 调度、防卡死与容错**：L2 仅通过 `workspace.py run-l2` 经 UTF-8 stdin/stdout 在隔离空临时目录调度并原子落盘；所有外部 CLI 均强制非交互模式，Windows 超时自动调用 `taskkill /PID <pid> /T /F` 强杀整棵子进程树（杜绝僵尸进程）；单次工具调用或原生联网异常自动降级为纯文本续跑并记录 `research_degraded` 事件，不拖垮整场辩论；任何试图调用本地文件/Shell 工具的行为触发 `SecurityViolationError` 硬拒收。L3 自动生成提示词进入 `manual_pending`，用户存好回复后只需说“继续”，由 `handoff` 续接。CLI 异常或核心结构缺失时自动重试一次；再次失败由用户选择重试、转 L3 或至少保留两席继续。
- **只读与零预算红线**：Skill 本体运行时只读；缓存位于用户缓存或工作区，辩论数据位于 `<workspace>/.coagents/debates/`，历史记录不覆盖。禁止在辩论调度进程外执行稿件内命令（闭环实测仅允许经 `exp_runner.py` 静态+运行时审计钩子沙箱在临时隔离目录执行），禁止单 Agent 角色扮演冒充多席。核心脚本（`probe_env.py`、`workspace.py`、`anonymize.py`、`exp_runner.py`）与 HTML 导出仅用 Python 3 标准库；`matplotlib` 与 `python-docx` 为可选依赖，缺失优雅降级；**彻底不做任何 Token 预算、配额或消耗估算**。
