# 适配与命令

| 通道 | 运行方式 |
|---|---|
| L1 | 宿主原生 Subagent。用随机 `job_…` 作为派发名，阶段之间使用新上下文，发送最少路径。可核验的线程和模型标识登记，未知留空。 |
| L2 | 固定 `codex`、`agy` 或 `codebuddy` 及明确模型 slug。以同一启动入口、安装指纹和模型的有效单句实测作为就绪条件。Judge 捕获回件并落盘。 |
| L3 | 文件接力。L3 席位登记任务时自动进入 `manual_pending`，并生成 `handoff/round_XX_*_job_…_aN_prompt.md`。指明提示词与回复的绝对路径给用户。用户复制整份提示词给外部模型，将原回复存到指定 `_reply.md` 后回复“继续”。Judge 调用 `workspace.py handoff D TASK`。 |

Any Judge 指首次收任务的 Agent 担任 Judge，实际可选通道取决于该宿主实测能力。Pure Judge 用 `--pure-judge` 启用，所有席位均为 L2 或 L3，0 个宿主原生 Subagent 参战。L2 使用 `--channel SEAT=L2 --l2 SEAT=CLI:MODEL`，同一场允许多个不同绑定。L3 可在 `--model-source SEAT=LABEL` 注明用户指定的外部模型。隔离优先选 `fork_turns="none"` 或同等设置。上下文独立不保证模型不同，模型不同也不保证模型家族不同。流程匿名限制获派文件、路径和会话内容；共享文件系统没有强安全隔离。Judge 复查正文、文件名和附件中的身份线索，映射表与状态只供 Judge 读取。

### L2 的文件、进程与安全隔离契约（V1.0.0）

Judge 在 `round_XX/l2_inputs/` 为当前尝试独占保存已登记的输入包，经 UTF-8 stdin 投递（完整稿件不进入 Windows 命令行参数）。所有子进程均通过 `research_proxy.run_process_tree` 调度：Windows 超时自动调用 `taskkill /PID <pid> /T /F` 强杀整棵子进程树，POSIX 使用 `killpg`，严禁残留僵尸进程。

按本机实测安全边界，三家外部 CLI 在 `自主联网`（`--evidence-mode autonomous`）模式下自动分流：
- **Codex（受限原生联网）**：阶段 1/3 使用 `--search -a never exec --disable shell_tool --disable unified_exec --disable view_image --disable apps --disable browser_use --disable computer_use --ignore-user-config --ignore-rules -c mcp_servers={} --skip-git-repo-check --ephemeral --sandbox read-only --json -m SLUG -C <隔离空目录> -o <末条输出> -`。JSONL 流由脚本逐行审计，若出现任何 `command_execution`/`file_change`/`mcp_tool_call` 事件立即触发 `SecurityViolationError` 硬拒收；阶段 2 盲审与闭卷模式移除 `--search`。
- **CodeBuddy（受限原生联网）**：阶段 1/3 使用 `-p --model SLUG --output-format stream-json --input-format text --permission-mode bypassPermissions --tools=WebSearch,WebFetch --disallowedTools Agent,Read,Write,Edit,Bash,PowerShell,Glob,Grep,MultiEdit,NotebookEdit,LS,Task --strict-mcp-config --mcp-config {} --no-session-persistence --max-turns N`。脚本逐行审计 `tool_use`，拒绝任何非 `WebSearch`/`WebFetch` 工具调用及 `file://` 等非 `http(s)://` URL；阶段 2 与闭卷模式退回 `--tools=` 零工具纯文本。
- **Antigravity（代理点菜代跑）**：因无独立工具白名单参数，全程保持 `--mode plan --disable-slash-commands --input-format stream-json --output-format stream-json` 零工具纯文本（任何工具事件即硬拒收）。在自主模式下通过 `<!-- COAGENTS:TOOL_REQUEST -->` 输出结构化请求，由 `scripts/research_proxy.py` 统一代跑公开网页检索/抓取（带 SSRF 内网/本地 IP 与 `file://` 防火墙）、断网 Python AST 沙箱验算（仅放行数学/统计标准库，`python -I -S` 空目录隔离）及安全只读 Skill 蒸馏，硬裁剪后私密回填本席。

原生联网出现网络/瞬时异常（非安全违规）时，自动降级为纯文本续跑并写入 `research_degraded` 事件日志。所有私有取证回执保存在 `private/research/`，阶段 5 由 `workspace.py verify-citations D` 统一核验。

CLI 在独立临时目录运行。L2 默认超时 600 秒，`init` 或 `configure` 可用 `--l2-timeout SEAT=SECONDS` 按席位覆盖，`run-l2 --timeout` 可覆盖单次尝试。Judge 严格解码 stdout，分开处理 stderr，拒收登录提示、非零退出、无正文或无效封装。回件验证后由 Judge 写入该尝试的原子输出；旧结果和失败原因保留。脚本只记录请求 slug，只有宿主暴露的运行元数据才可作为实际模型或线程证据。CLI 可自行使用既有登录状态，CoAgents 不读取凭证文件。L2 不可用时，保留筹备状态并等待用户决定认证、改选模型或切到 L3。

### 日常入口

使用已验证的 Python 3.9 或以上，脚本用绝对路径，`D` 为 `init` 返回的辩论目录。

- `probe_env.py --workspace W [--skills-dir S] [--refresh]`：默认零额外模型调用。白名单探测 CLI 版本，补查 Windows 当前用户 PATH、agy 常见安装路径和 WorkBuddy 内置入口。独立版 CodeBuddy 优先。agy 用 `models`，CodeBuddy 优先从登录后 ACP 会话读取模型目录，失败时才把本机帮助里的候选作为参考。目录、帮助候选及已验证模型分别标记。经用户授权后，使用 `--refresh --smoke CLI=MODEL` 发送指定模型的单句测试并保存结果，有效期 24 小时。用户指定的 slug 只要通过单句测试并返回非空、有效 UTF-8 正文即可准入，无需出现在帮助或目录中。登录失败、CLI 错误、空回复或启动器变更均保持禁用。缓存优先 `~/.cache/coagents/env_profile.json`，回退 `W/.coagents/env_profile.json`。
- `probe_env.py --workspace W --doctor` 检查安装、登录或账户模型目录、可选依赖 `python-docx` / `matplotlib` 及本机算力快照（CPU 核数、总/可用内存与 `nvidia-smi` GPU 摘要）。
- **闭环实测模式（V1.0.0，`scripts/exp_runner.py`，纯标准库）**：
  - `workspace.py register-eval D --eval-script EVAL.py [--dataset-dir DIR] [--repo-dir DIR] [--split-manifest CSV] [--python-exe PY] [--lock-file F] [--primary-metric KEY] [--metric-direction max|min]`：确认后、阶段 1 前冻结只读 `shared_eval/` 与全部锁定文件 SHA-256。
  - `workspace.py run-l2 D TASK --phase code|write`：闭环实测模式下阶段 1/3 先产出 `exp_manifest.json` 与代码/补丁（阶段 3 支持 `reuse_previous`），队列跑完后再私密回填 ≤4,500 字回执摘要写稿。
  - `exp_runner.py run-queue D --round R [--resume] [--max-parallel N] [--warmup-seconds S]`：动态感知 CPU / 内存 / GPU（`nvidia-smi`），支持多卡独占 `CUDA_VISIBLE_DEVICES` 绑定、单卡预热冷却期后混跑、显存/内存不足排队、无 GPU 优雅降级纯 CPU、活跃度看门狗强杀假死进程树（0 僵尸）与静态 + 运行时 `sys.addaudithook` 防作弊拦截；stdout 摘要硬控 ≤25 行。
  - `anonymize.py exp-bundle D PARTICIPANT --round R`：自动剥离宿主机路径、用户名、分支名、路由与模型名，将匿名代码与不可篡改原始回执打包供阶段 2 双盲互审。`probe_env.py --workspace W --list-skills [--skills-dir S] [--extra-skills-dir E]` 零模型调用动态扫描本地 Skills 目录的 `SKILL.md` frontmatter，自动排除 `CoAgents`、`research-debate` 与高危操作类 Skill，仅返回可作为只读方法论卡片的候选清单。`--preset deep|quick|local` 从有效缓存输出阵容参数，纯裁判加 `--pure-judge`。Windows 安装修复命令见 [Antigravity CLI 官方文档](https://antigravity.google/docs/getting-started?tab=cli)和 [CodeBuddy Code 官方文档](https://www.codebuddy.ai/docs/cli/quickstart)。
- `workspace.py init --workspace W --slug TOPIC --participant P --participant Q [--channel Q=L3] [--display Q=Gemini] [--model-source Q=SOURCE] [--pure-judge] [--l2 P=CLI:MODEL] [--l2-timeout P=SECONDS] [--max-rounds 1] [--review-mode targeted] [--skill-policy auto] [--skill ABSOLUTE_SKILL_MD] [--audit]`。可重复指定席位、授权 Skill、通道、显示名和来源。写 `brief.md` 后运行 `prepare D`，直接呈现确认单。需要修改时 `configure D` 传完整阵容和参数；若用户开启证据包或静态 Skill，在阶段 1 派发首个任务前（支持阶段 0 或确认后）分别运行 `workspace.py register-evidence-pack D [--pack FILE] [--source FILE ...]`（冻结 `shared_evidence/evidence_pack.md` 与 `manifest.json` 并在 `state.json` 登记 `evidence_pack_sha256`，阶段 1/2/3 字节一致注入）与 `workspace.py register-static-skills D [--skill-source SKILL_MD ...] [--skill-card NAME=FILE ...] [--max-chars 1800]`（蒸馏紧凑只读卡片至 `shared_skills/` 并登记 `static_skills_sha256`，阶段 1/3 字节一致注入）；用户确认后 `advance D --confirm`。
- `workspace.py task D INTERNAL_ID pending --participant P [--target AUTHOR]`：内部 ID 仅 Judge 使用。阶段 2 目标必须为另一位作者且其匿名稿已登记。阶段 3 必须先登记对应全部匿名评审。L1 用 `task ... running` 取 `route`、`attempt`、`output_paths`。L2 用 `workspace.py run-l2 D INTERNAL_ID [--timeout SECONDS]` 直接派发并验收，L3 用下述文件接力。参与者只用返回的随机路由和当前尝试路径，独占写入并回报路径。
- `workspace.py task D INTERNAL_ID completed --attempt N --artifact LABEL=RELATIVE_PATH`：每件输出传一项 `--artifact`。阶段 3 同时登记回应和修订；核心结构缺失才要求新尝试；兼容的排版差异留告警。过期结果不可登记。失败用 `task ... failed --attempt N`。一次自动重试后须由用户决定，`--decision retry` 继续自动尝试，`manual_pending --decision handoff` 改人工，或 `exclude D P --reason ...` 并至少保留两个有效席位。
- `workspace.py handoff D INTERNAL_ID`：没有回复则返回待接力路径，可从已登记输入复原丢失的提示词。已保存回复时校验、保留原回复并登记正式稿。阶段 3 单份外部回复含两个分隔标记，最终保存两份正式文件。回复不合格时保留原件，重新分配尝试路径。续作时 Judge 用 `status D` 查找未完成的 L3，并收取已存的回复。
- `anonymize.py init-map D [--identity P=NAME]`：创建随机提案号和 Judge 映射。已知别名可用 `--role-label P=TEXT` 加入防自曝词表，此项仅为隐私处理。用 `proposal D AUTHOR SOURCE` 发布提案。阶段 2 结束时自动对完成的作业随机排序并分配唯一评审号，用 `review D REVIEWER SOURCE --target AUTHOR` 直接生成逐件盲评。两类发布后使用 `validate D PATH --record LABEL` 登记。发现泄露时返回码 2，另存并登记脱敏候选稿后用 `--sanitized-source` 重检。阶段 5 用 `restore D` 得到提案及逐件评审的映射。
- `render_charts.py D [--spec CONFIG.json] [--out-dir DIR]`：在阶段 5 自动从 `state.json` 与盲审/回应档案统计生成 300 DPI《多模型末轮双盲交锋矩阵与立场统计图》，并可按结构化 JSON 配置生成四象限评估图、分层闭环架构图与成本/阈值双联图（输出至 `final/figures/`）。`matplotlib` 缺失时返回 `dependency_missing` 并正常退出，不阻断主流程。
- `workspace.py advance D --gate continue|max-rounds|no-material-change|experiment --reason TEXT`：阶段 4 的事件和状态使用相同 `gate` 对象。终裁写完后用 `advance D` 关档并自动导出 HTML 与可选 Word。`export_report.py D [--force]` 可为已关闭的辩论补齐或（在 `archive_v1` 备份后）重出交付文件；默认保留已存在文件。HTML 包含身份映射与 LaTeX 可读化清理后的原始档案，仅在终裁后向用户交付。
- `workspace.py evidence D ID --source EXACT_VALUE --receipt TOOL_RECEIPT --mode lookup|measured`：仅登记本次实际核对的证据。与文中 `[已核实:ID]` 同行的 URL、论文编号或测量值必须与登记值匹配。`validate D [PATH] [--record LABEL]` 提示未标注外链、文献号和数值，并复核登记文件的哈希。告警基于格式扫描，Judge 仍须核对事实与来源。
- 审计默认关闭。 `init --audit` 为该辩论每次提交留详细状态快照，`status D --audit` 只为该次查询输出快照。极简 `events.jsonl` 始终存在。同一场只有一个 Judge 写正式状态，失败后先看状态和尝试号。
