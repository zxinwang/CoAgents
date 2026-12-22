<div align="center">

# CoAgents

**One prompt to launch a double-blind, cross-model debate — delivered as a visual Markdown, offline HTML & Word research report**

<p>
  <img src="https://img.shields.io/badge/Release-v1.0.0-0F4C5C.svg" alt="v1.0.0">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-0F4C5C.svg" alt="MIT License"></a>
  <img src="https://img.shields.io/badge/Python-3.9%2B-335C67.svg" alt="Python 3.9+">
  <img src="https://img.shields.io/badge/Agent%20Skill-Codex%20%7C%20Antigravity%20%7C%20Claude%20Code-E09F3E.svg" alt="Agent Skill">
  <img src="https://img.shields.io/badge/Output-Markdown%20%7C%20HTML%20%7C%20Word-1B7A57.svg" alt="Output">
</p>

<p>
  <strong>English</strong> | <a href="README_zh.md">简体中文</a>
</p>

</div>

---

Most multi-agent discussions share the same flaw: **models flatter each other, accept every suggestion blindly, and stitch together bloated "do-everything" answers — often without running a single line of code**.  
**CoAgents v1.0.0** is a drop-in Agent Skill that flips that dynamic. Send one tough research or engineering question, and it orchestrates **multiple distinct model families** in isolated contexts to write independent proposals — and in **empirical closed-loop mode**, submit runnable code, execute on a **dynamic CPU/RAM/GPU queue**, tear into each other's **anonymized code diff & immutable raw logs** via double-blind review, revise under **strict cost conservation**, and deliver a ready-to-share **Markdown + single-file offline HTML + styled Word (`.docx`)** report.

### What the Output Actually Looks Like

<p align="center">
  <img src="assets/preview-cover.png" alt="CoAgents Report Cover and One-Page Executive Summary" width="96%">
  <br>
  <em>▲ Auto-generated offline HTML report: executive banner, debate telemetry, verified citation badges, sticky TOC, and one-page key takeaways</em>
</p>

<p align="center">
  <img src="assets/preview-critique.png" alt="CoAgents Final-Round Blind Critique Log with Highlighted Flaws" width="96%">
  <br>
  <em>▲ Signature "Final-Round Critique Log": deep-red highlights pinpoint exact flaws hit by peer models, with rationale and revision verification</em>
</p>

---

## Walkthrough: A Real Run from One Sentence to Final Report

Here is an actual desensitized run ([`examples/03-frontend-vs-ai-agent/`](examples/03-frontend-vs-ai-agent/)) showing what happens step by step — zero manual plumbing required.

### Step 1 · Send One Sentence

In any Skill-enabled AI Agent (Codex, Antigravity, Claude Code, etc.), just ask:

```text
用 CoAgents 辩论：大模型时代，传统前端开发工程师 3 年内会不会被 AI 编程 Agent 大规模替代？
```
*(Or in English: `Debate with CoAgents: Will AI coding agents massively replace traditional frontend engineers within 3 years?`)*

---

### Step 2 · Auto-Detect Local Models & Reply `Go` (`开跑`)

CoAgents silently probes your installed external CLIs (`codex` / `codebuddy` / `agy`), drafts a shared neutral `brief.md`, and presents a compact launch card so you can tweak the lineup or launch immediately:

```text
Detected ready external models:
- codex     : gpt-6.2-sol
- codebuddy : deepseek-v4.1-flash, hy4flash

Proposed 3-seat Pure Judge roster (max 1 round, 0 host subagents competing):

  seat-1 | codex     | gpt-6.2-sol
  seat-2 | codebuddy | hy4flash
  seat-3 | codebuddy | deepseek-v4.1-flash
  Rounds: 1 | Mode: Pure Judge
  Evidence Mode: autonomous | Skill: none

[View neutral brief.md]

Reply "开跑" / "Go" to start immediately, or tell me in plain language to swap models, change rounds, or add constraints.
```

> **New in v1.0.0 (Empirical Closed-Loop Execution · Dynamic CPU/RAM/GPU Scheduler · Blind Code & Log Review):**
> - **Dynamic Resource Queue & Watchdog (`scripts/exp_runner.py`, stdlib-only)**: Turn on `实证模式: 闭环实测` (`--empirical-mode empirical`) and CoAgents freezes a read-only `shared_eval/` contract (dataset, optional `repo_dir`, locked `eval.py` & split SHA-256). Each model submits standalone code or a unified patch + `exp_manifest.json`; a single `exp_runner.py run-queue` command handles **multi-GPU exclusive `CUDA_VISIBLE_DEVICES` binding, post-warmup single-GPU co-scheduling, RAM/VRAM queuing, graceful CPU-only fallback**, and a **liveness watchdog** that lets slow heartbeat runs finish while force-killing silent stalled process trees (`status=stalled`, 0 zombies). Outputs a crisp `<=25`-line summary and `--resume` checkpoints.
> - **Anti-Cheat Sandbox & Anonymous Code/Log Blind Review**: Static scanning + Python runtime `sys.addaudithook` hard-block `.coagents` / `identity_map.json` / canary access, `../` path traversal, recursive CoAgents invocations, and locked eval tampering. In Stage 2, `anonymize.py exp-bundle` strips host paths, usernames, git branches, and model names, bundling **proposal + code diff/script + immutable receipt & actual resource usage** so peers audit data leakage, split swaps, weak baselines, fake hardcoded metrics, silent exceptions, and **performance-per-compute ROI** (calling out 6–10× wasted wall time/GPU-hours).
> - **Real Badges & Governance Appendix + Direct Model Names**: HTML & Word reports render `[实证日志:R0X]`, `[代码核验:K0X]`, and `[实验失败:F0X]` as colored pill badges (zero backticks), name every model directly in prose (no `Proposal A/B/C` hunting), open with a compact verdict/metrics overview table, and append an auto-generated **Empirical Run Governance & Compute Audit** table.
> - **Live v1.0.0 Smoke Highlight**: On a locked 420-train / 180-blind-test imbalanced tabular task (`codex: gpt-6-luna`, `codebuddy: deepseek-v4.1-flash`, `codebuddy: hy4std`), blind code review busted a prose-vs-code contradiction ("separate missing branch" vs median imputation), caught deterministic pseudoreplication, exposed a `6.4×` wall-time bloat (`10.34s` vs `1.61s`) for only `+0.0012` F1, and honestly logged `F01`/`F02` schema refusals — grab the desensitized `CoAgents-v1.0-demo-report.html` / `.docx` from the [v1.0.0 Release](https://github.com/zxinwang/CoAgents/releases/tag/v1.0.0).
> - *Fully backward-compatible with v0.6.0 autonomous web research (`--evidence-mode autonomous`), `prefab` (`[预制凭证:PE0X]`), and `closed` modes.*

> No external CLIs installed yet? Only when fewer than 2 cross-family CLIs are available, CoAgents appends a compact 2-line hint letting you reply `Go` to run in host mode right away, or run `python scripts/probe_env.py --doctor` for one-line CLI install & login commands.

---

### Step 3 · Three Models Tear Into Each Other Blindly (Real Clash Highlights)

Once you confirm, CoAgents runs the entire loop automatically and posts a single clean status line per stage:

```text
✅ Stage 1 done: 3/3 independent proposals saved & anonymized via random job routes
✅ Stage 2 done: 6/6 blind peer reviews validated (28 high-SNR critiques: 9 fatal · 19 major)
✅ Stage 3 done: 3/3 point-by-point responses & revisions verified (11 accept · 17 partial · all cost-conserving)
✅ Stage 5 done: 6 primary sources verified, 4 HD charts rendered, MD / HTML / Word exported
```

What actually happened inside those **28 blind critiques**? Three real excerpts from this run:

1. **Catching a fatal math bug — and pushing back**: `hy4flash` caught a fatal flaw in `deepseek-v4.1-flash`'s draft — writing a multiplicative headcount model in prose but subtracting linearly in the numbers, dropping cross-terms. `deepseek-v4.1-flash` accepted and rebuilt the multiplicative model, while **counter-punching that the reviewer's range silently assumed 100% industry adoption (`a=1`)**, introducing a delivery-weighted adoption share `a`.
2. **Refusing to bluff, cutting unfalsifiable claims**: When both blind reviewers pressed `gpt-6.2-sol` on how a 9-month, 36-company study could adjudicate 2029 global employment, it didn't bolt on a fake macro metric to please them — it **voluntarily withdrew its 2029 global quantitative forecast** and sharpened the paper into a rock-solid 9-month randomized delayed-rollout experiment, earning the top methodology score.
3. **Judge final audit + live primary evidence**: After unblinding, the Judge audited every revision line-by-line, **catching two flipped numerator/denominator signs newly introduced in `hy4flash`'s hurried rewrite**, corrected them in the final synthesis, and anchored **6 live-verified primary sources** (Stanford Digital Economy Lab ADP payroll study, METR 2025 RCT, Stack Overflow 2025 AI Survey, and U.S. BLS outlooks).

---

### Step 4 · Receive Ready-to-Share 3-Track Reports

At close, CoAgents bundles charts, parameterized tables, red-highlighted critique logs, and full raw transcripts into three deliverables:

<p align="center">
  <img src="assets/preview-charts.png" alt="CoAgents Embedded Charts and Parameterized Comparison Table" width="96%">
  <br>
  <em>▲ Embedded high-res charts & transparent scenario tables: verified facts, illustrative scenarios, and unverified estimates are explicitly tagged</em>
</p>

- **`final.md`**: Clean Markdown for wikis, note apps, or further editing.
- **`final.html`**: Single-file offline web report (Base64-inlined images, zero external CDNs) with a sticky TOC, one-click PDF print, and collapsible full transcripts of all final revisions, blind reviews, and responses at the bottom.
- **`final.docx`**: Styled Word report with a Deep Sea Teal cover, colored semantic callout cards, auto-landscape wide tables, page numbers, and auto-generated appendices — ready to send straight to your team or advisor.

#### 4 Complete Desensitized Showcase Reports

| Domain | Topic | Debate Scale & Verified Sources | Deliverables |
|---|---|---|---|
| **Agent Architecture / Dogfooding (Featured)** | **CoAgents Debating Itself**: Can debaters autonomously invoke local Skills? Where is the hard wall of Skill-only? Should it become a standalone open-source App? | **2 full rounds** · 3 seats · 12 blind reviews · 60 critiques (36 accept / 21 partial / **3 principled rejects**) · 0 timeouts, 0 leaks · 3 official specs (MCP / Codex CLI / Agent Skills) · 4 charts | [Markdown](examples/04-coagents-skill-vs-app/report.md) · [Offline HTML](examples/04-coagents-skill-vs-app/report.html) · [Word](examples/04-coagents-skill-vs-app/report.docx) |
| **AI Coding / Labor** | Will AI Coding Agents Massively Replace Traditional Frontend Engineers Within 3 Years? | 3 seats · 28 critiques · 6 primary studies (Stanford ADP, METR RCT, SO 2025, BLS) · 4 charts | [Markdown](examples/03-frontend-vs-ai-agent/report.md) · [Offline HTML](examples/03-frontend-vs-ai-agent/report.html) · [Word](examples/03-frontend-vs-ai-agent/report.docx) |
| **Embodied AI / Robotics** | Will End-to-End VLA Replace Explicit SLAM in Mobile Manipulation Within 3 Years? | 3 seats · 60 critiques · 12 arXiv papers (RT-2, OpenVLA, π0, ORB-SLAM3, FAST-LIO2, etc.) · 4 charts | [Markdown](examples/01-vla-vs-explicit-slam/report.md) · [Offline HTML](examples/01-vla-vs-explicit-slam/report.html) · [Word](examples/01-vla-vs-explicit-slam/report.docx) |
| **Robotics Strategy** | Where Will SLAM Break Out Commercially in the Next 3–5 Years? | 3 seats · 18 critiques · 8 industry & paper receipts (IFR, DHL×Locus, LT-mapper, DynaMem, etc.) · 4 charts | [Markdown](examples/02-slam-next-breakout/report.md) · [Offline HTML](examples/02-slam-next-breakout/report.html) · [Word](examples/02-slam-next-breakout/report.docx) |

> **Featured Highlight · Dogfooding CoAgents on Its Own Next-Gen Architecture**: We ran 3 heterogeneous models (`hy4std` · `deepseek-v4.1-flash` · `gpt-6-luna`) through 2 full double-blind rounds to debate CoAgents' own roadmap. For the first time, debaters landed **3 high-signal principled rejections** — defending fixed budgets and isolation boundaries instead of blindly stitching suggestions together. Verdict in one line: **don't rush into a standalone App and throw away zero-config CLI login reuse; start with a prebuilt read-only evidence pack + air-gapped controlled compute gateway to break past the Skill-only wall.** Read the full outputs: [`report.md`](examples/04-coagents-skill-vs-app/report.md) · [`report.html`](examples/04-coagents-skill-vs-app/report.html) · [`report.docx`](examples/04-coagents-skill-vs-app/report.docx).

<p align="center">
  <img src="examples/04-coagents-skill-vs-app/figures/fig1_quadrant.png" alt="CoAgents Next-Gen Architecture Four-Quadrant Evaluation" width="48%">
  <img src="examples/04-coagents-skill-vs-app/figures/fig4_debate_matrix.png" alt="CoAgents Dogfooding Debate Final-Round Matrix and Reject Distribution" width="48%">
  <br>
  <em>▲ Featured dogfooding charts: four-quadrant roadmap positioning (left) and Round 2 blind clash matrix highlighting principled rejections (right)</em>
</p>

---

## Quick Start in 3 Steps

Core orchestration and offline HTML export rely **solely on the Python 3.9+ standard library** (zero mandatory third-party packages).

### 1. Clone into Your Agent Skills Directory

Drop CoAgents into the Skills directory used by Codex, Antigravity, Claude Code, etc. (e.g. `~/.agents/skills/CoAgents`):

```bash
git clone https://github.com/zxinwang/CoAgents.git ~/.agents/skills/CoAgents
```

### 2. Run `--doctor` (Zero Model Calls, Zero Credential Reads)

```bash
python ~/.agents/skills/CoAgents/scripts/probe_env.py --doctor
```

`--doctor` prints your active Python path, installed/logged-in external CLIs, and optional package status. To enable cross-family multi-model debates, install and log in to any of the supported CLIs:

| CLI | Windows (PowerShell) Install | macOS / Linux Install | Login |
|---|---|---|---|
| **Codex** | `npm install -g @openai/codex` | `npm install -g @openai/codex` | `codex login` |
| **CodeBuddy** | `irm https://copilot.tencent.com/cli/install.ps1 \| iex` | `curl -fsSL https://copilot.tencent.com/cli/install.sh \| bash` | Run `codebuddy` and follow prompt / `/login` |
| **Antigravity (`agy`)** | `irm https://antigravity.google/cli/install.ps1 \| iex` | `curl -fsSL https://antigravity.google/cli/install.sh \| bash` | Run `agy` and follow interactive login |

Optional packages for **auto-generated HD charts** and **Word (`.docx`) export** (gracefully degrades to HTML + Markdown when omitted):

```bash
python -m pip install python-docx matplotlib
```

*(Includes automatic Windows Conda `Library/bin` DLL compatibility — no manual `conda activate` needed. For external L2 CLIs, run the one-line `--refresh --smoke CLI=MODEL` command shown by `--doctor` once every 24h.)*

### 3. Start with One Sentence

```text
用 CoAgents 辩论：<your technical, architectural, or research question>
```

---

## Technical Deep Dive (Click to Expand)

<details>
<summary><strong>⚙️ Six-Stage State Machine & L1 / L2 / L3 Channel Dispatch</strong></summary>

1. **Stage 0 (Pre-flight & Confirmation)**: `probe_env.py` checks local capabilities & 24h smoke cache; `workspace.py init/prepare` locks the roster and shared `brief.md`. No debater starts before explicit user confirmation.
2. **Stage 1 (Independent Proposals)**: Every seat drafts in a fresh isolated context with a mandatory ≤300-char executive summary, a falsifiable `Core Bet`, and `Sacrificed Tradeoffs`.
3. **Stage 2 (Double-Blind Peer Review)**: `anonymize.py` creates random `job_...` routes and a private identity map. Reviews are capped at **3–5 high-SNR critiques (hard cap 6)**, forcing overlapping points to be merged.
4. **Stage 3 (Cost-Conserving Revision)**: Debaters respond point-by-point (`Accept` / `Partial` / `Reject` / `Needs Experiment`) and deliver a full standalone revision in separate files.
5. **Stage 4 (Round Gate)**: Judge verifies material changes and format warnings, deciding whether to run another blind review round or proceed to final synthesis.
6. **Stage 5 (Unblinding, Evidence Verification & 3-Track Export)**: Restores identities, registers tool-verified evidence receipts (`workspace.py evidence`), renders 300 DPI charts via `render_charts.py`, and exports MD / HTML / DOCX via `export_report.py`.

| Channel | Mechanism | Best For |
|---|---|---|
| **L2 (Recommended)** | Read-only headless adapters for `codex`, `codebuddy`, `agy` with pinned slugs | Automated cross-family debates & `--pure-judge` mode (0 host subagents competing) |
| **L3 (File Handoff)** | Generates complete isolated prompt files; paste reply from any web/desktop model and say "continue" | Bringing any external model (Claude, Gemini, DeepSeek web, etc.) into the blind debate |
| **L1 (Host Fallback)** | Host-native isolated Subagents | Instant out-of-the-box trials with zero external CLIs (auto-warns on same-origin priors) |

</details>

<details>
<summary><strong>🔒 Blind Isolation, Cost Conservation, SHA-256 Ledger & Security Boundaries</strong></summary>

- **Strict Template Isolation**: Runtime input packets are assembled per stage by `workspace.py`, injecting only debater templates — debaters never see `judge-verdict.md`.
- **Anti-Sycophancy & Cost Conservation**: Any accepted addition of modules, compute, experiment arms, sites, or statistical work must explicitly state what is **cut or weakened**. Splicing every critique into a bloated frankenstein loses points; principled defense earns credit.
- **Anti-Leak & Read-Only Sandboxing**: `anonymize.py` scans for identity leaks; L2 external CLIs execute in isolated temporary directories with tools, file writes, MCP servers, and session persistence disabled, communicating strictly via UTF-8 stdin/stdout.
- **Zero Credential Access**: CoAgents never reads API keys, tokens, or auth files — external CLIs reuse your existing local login state exclusively. All historical artifacts are SHA-256 verified in `state.json`, the Skill directory stays read-only at runtime, and zero fake token/budget estimates are ever printed.

</details>

<details>
<summary><strong>📁 Repository Layout & Scripts</strong></summary>

```text
CoAgents/
├── README.md                              # English homepage
├── README_zh.md                           # Simplified Chinese homepage
├── SKILL.md                               # Skill entrypoint spec loaded by AI hosts
├── LICENSE                                # MIT License
├── assets/                                # Real HTML report screenshots for README
│   ├── preview-cover.png
│   ├── preview-critique.png
│   └── preview-charts.png
├── scripts/
│   ├── probe_env.py                       # Environment probe, --doctor (with CPU/RAM/GPU snapshot) & L2 adapters
│   ├── workspace.py                       # State machine, register-eval, atomic writes & L2/L3 dispatch
│   ├── exp_runner.py                      # Dynamic CPU/RAM/GPU scheduler, liveness watchdog & security guard
│   ├── research_proxy.py                  # Sandboxed web search/fetch & AST-safe offline Python calc proxy
│   ├── anonymize.py                       # Private map, blind code/log exp-bundle & leak scanner
│   ├── render_charts.py                   # 300 DPI consulting charts & auto debate matrix engine
│   └── export_report.py                   # Self-contained offline HTML & Word (.docx) exporter with badges
├── templates/                             # Isolated debater templates & judge-only verdict spec
├── references/                            # Channel contracts (adapters.md) & rubric (rubric.md)
└── examples/                              # 4 desensitized cross-domain showcase cases (MD/HTML/DOCX/PNGs)
    ├── 01-vla-vs-explicit-slam/
    ├── 02-slam-next-breakout/
    ├── 03-frontend-vs-ai-agent/
    └── 04-coagents-skill-vs-app/          # Featured: CoAgents dogfooding 2-round debate
```

</details>

---

## License

Released under the [MIT License](LICENSE).
