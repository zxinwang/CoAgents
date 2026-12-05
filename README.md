<div align="center">

# CoAgents

**Multi-Agent Double-Blind Research Debate Skill for AI Coding Agents**

*Cross-family isolated contexts · Strict double-blind peer review · Anti-sycophancy cost conservation · Verified 3-track consulting reports (Markdown + Offline HTML + Word)*

<p>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-0F4C5C.svg" alt="MIT License"></a>
  <img src="https://img.shields.io/badge/Python-3.9%2B-335C67.svg" alt="Python 3.9+">
  <img src="https://img.shields.io/badge/Skill-Multi--Agent%20Debate-E09F3E.svg" alt="Multi-Agent Skill">
  <img src="https://img.shields.io/badge/Mode-Any%20Judge%20%7C%20Pure%20Judge-1B7A57.svg" alt="Any Judge">
</p>

<p>
  <strong>English</strong> | <a href="README_zh.md">简体中文</a>
</p>

<img src="assets/workflow.png" alt="CoAgents Six-Stage Double-Blind Debate Architecture" width="100%">

</div>

---

## Why Double-Blind, Anti-Sycophancy Debate?

Asking a single model to evaluate a hard technical or research question often leads to **blind spots, sycophancy, and hidden engineering costs**. Asking one model to "roleplay 3 experts in one chat" merely creates a single-origin echo chamber.

| Dimension | Single Model / Same-Chat Roleplay | **CoAgents (Double-Blind Cross-Family)** |
|---|---|---|
| **Cognitive Independence** | Shared context & same model priors | **True isolated contexts** across distinct model families (`codex` / `codebuddy` / `agy` / L3 handoff) |
| **Critique Signal-to-Noise** | Polite surface suggestions or verbose nitpicks | **Strict double-blind review** (`job_xxx` random routing), capped at **3–5 high-SNR critiques** (hard cap 6) |
| **Anti-Sycophancy Discipline** | Patches every critique into a bloated "do-everything" frankenstein | **Mandatory cost conservation**: adding modules/experiments requires explicit **`Cut or Weakened:`** tradeoffs; defensible refusal earns credit |
| **Evidence Integrity** | Unverified citations & blended assumptions | Tool-verified receipts **`[已核实:ID]`** strictly separated from **`[待实证]`** (unverified) and **`[设定值]`** (assumptions) |
| **Deliverables** | Plain chat text | **3-track publication output**: Markdown + zero-CDN offline HTML (Base64 charts & collapsible archive) + consulting-grade Word (`.docx`) |

---

## Six-Stage Closed-Loop Workflow & Channels

```mermaid
flowchart LR
    S0["Stage 0: Pre-flight<br/>probe_env + neutral brief.md"] --> S1["Stage 1: Isolated Drafts<br/>Cross-family independent proposals"]
    S1 --> S2["Stage 2: Blind Review<br/>Random job_xxx · 3–5 critiques"]
    S2 --> S3["Stage 3: Cost-Conserving Revision<br/>Anti-sycophancy · explicit cuts"]
    S3 --> S4{"Stage 4: Round Gate<br/>Loop / Lock / Experiment"}
    S4 -- "Next Round" --> S2
    S4 -- "Verdict" --> S5["Stage 5: Verified Delivery<br/>Receipts + 300 DPI Charts + MD/HTML/DOCX"]
```

| Channel | Execution Mode | Best For |
|---|---|---|
| **L2 (Recommended)** | Read-only headless CLI adapters (`codex`, `codebuddy`, `agy`) with pinned model slugs | Automated cross-family heterogeneous debates & **Pure Judge** mode (0 host subagents competing) |
| **L3 (File Handoff)** | Auto-generates complete isolated prompt files; save external reply & say "continue" | Bringing any web/desktop model (Claude, Gemini, DeepSeek, etc.) into the blind debate |
| **L1 (Host Fallback)** | Host-native isolated Subagents | Zero-setup out-of-the-box trials when no external CLI is installed (automatically warns on same-origin priors) |

---

## Core Capabilities

- **Any Judge & Pure Judge**: Whichever AI Agent receives your topic acts as Judge—handling neutral briefing, anonymization, format/leak validation, evidence verification, and final synthesis. Enable `--pure-judge` to guarantee **0 host subagents** enter the debate roster.
- **Universal Neutral Brief & Template Isolation**: All seats receive the exact same byte-identical `brief.md`. Runtime packets inject only stage-specific debater templates—debaters **never** see `judge-verdict.md`.
- **Anti-Sycophancy & Cost Conservation**: Every proposal locks a falsifiable core bet (`核心押注`) and explicit sacrificed tradeoffs (`主动放弃的代价`). During Stage 3 revision, any accepted addition must declare what is cut or weakened; reviewers & judges penalize sycophantic scope creep.
- **Automated Visualization & 3-Track Delivery**: `render_charts.py` automatically compiles the cross-review attack matrix directly from `state.json` and `round_01` archives plus 2–3 consulting-grade charts. `export_report.py` generates Markdown, self-contained offline HTML (sticky TOC, Base64 charts, collapsible full transcripts), and styled Word (`.docx`) with automatic landscape wide tables and zero raw backtick leaks.
- **Zero-Dependency Core + Graceful Degradation**: Core workflow (`probe_env.py`, `workspace.py`, `anonymize.py`, HTML export) uses **Python 3.9+ standard library only**. `python-docx` and `matplotlib` are optional enhancements (with automatic Windows Conda DLL discovery) that degrade gracefully when absent.

---

## Showcase Gallery (3 Desensitized Cross-Domain Reports)

All 3 showcase reports below are real outputs produced by CoAgents in **Pure Judge** mode (3 cross-family external models, 0 host subagents competing), desensitized and exported with our latest pipeline:

| # | Case & Domain | Debate Scale & Verified Evidence | Deliverables |
|---|---|---|---|
| **01** | **Embodied AI / Robotics**<br>Will End-to-End VLA Replace Explicit SLAM in Mobile Manipulation Within 3 Years? | 3 models · 6 blind reviews · **60 critiques**<br>**12 verified arXiv papers** (RT-2, OpenVLA, π0, ORB-SLAM3, FAST-LIO2, LT-mapper, DynaMem, etc.) | [Markdown](examples/01-vla-vs-explicit-slam/report.md) · [Offline HTML](examples/01-vla-vs-explicit-slam/report.html) · [Word (.docx)](examples/01-vla-vs-explicit-slam/report.docx) |
| **02** | **Autonomous Robotics / Strategy**<br>Where Will SLAM Break Out Commercially in the Next 3–5 Years? | 3 models · 6 blind reviews · **18 critiques**<br>**8 verified industry & academic receipts** (IFR, DHL×Locus, LT-mapper, DynaMem, 3DGS-SLAM, etc.) | [Markdown](examples/02-slam-next-breakout/report.md) · [Offline HTML](examples/02-slam-next-breakout/report.html) · [Word (.docx)](examples/02-slam-next-breakout/report.docx) |
| **03** | **AI Coding / Labor Economics**<br>Will AI Coding Agents Massively Replace Traditional Frontend Engineers Within 3 Years? | 3 models · 6 blind reviews · **28 high-SNR critiques**<br>**6 verified primary studies** (Stanford ADP, METR 2025 RCT, Stack Overflow 2025, US BLS) | [Markdown](examples/03-frontend-vs-ai-agent/report.md) · [Offline HTML](examples/03-frontend-vs-ai-agent/report.html) · [Word (.docx)](examples/03-frontend-vs-ai-agent/report.docx) |

### Visual Chart Previews

#### Case 01 · Embodied AI: VLA vs. Explicit SLAM ([`examples/01-vla-vs-explicit-slam/`](examples/01-vla-vs-explicit-slam/))
| 4-Quadrant Route Positioning | 4-Layer Narrow-Interface Architecture |
| :---: | :---: |
| <img src="examples/01-vla-vs-explicit-slam/figures/fig1_quadrant.png" alt="VLA vs SLAM Quadrant" width="100%"> | <img src="examples/01-vla-vs-explicit-slam/figures/fig2_architecture.png" alt="VLA vs SLAM Architecture" width="100%"> |

| TCO Breakdown & Drift Capture-Region Gate | Auto-Generated 60-Critique Cross-Review Matrix |
| :---: | :---: |
| <img src="examples/01-vla-vs-explicit-slam/figures/fig3_cost_and_drift.png" alt="VLA Cost and Drift" width="100%"> | <img src="examples/01-vla-vs-explicit-slam/figures/fig4_debate_matrix.png" alt="VLA 60-Critique Matrix" width="100%"> |

#### Case 02 · Robotics Strategy: 3–5 Year SLAM Commercial Breakout ([`examples/02-slam-next-breakout/`](examples/02-slam-next-breakout/))
| 8-Direction Commercial Potential Quadrant | Rollbackable Long-Term MapOps Closed Loop |
| :---: | :---: |
| <img src="examples/02-slam-next-breakout/figures/fig1_quadrant.png" alt="SLAM Breakout Quadrant" width="100%"> | <img src="examples/02-slam-next-breakout/figures/fig2_architecture.png" alt="MapOps Architecture" width="100%"> |

| 5-Site vs. 30-Site Economics Breakeven | Auto-Generated 18-Critique Cross-Review Matrix |
| :---: | :---: |
| <img src="examples/02-slam-next-breakout/figures/fig3_cost_comparison.png" alt="SLAM Cost Comparison" width="100%"> | <img src="examples/02-slam-next-breakout/figures/fig4_debate_matrix.png" alt="SLAM 18-Critique Matrix" width="100%"> |

#### Case 03 · AI Engineering: Frontend Engineers vs. AI Coding Agents ([`examples/03-frontend-vs-ai-agent/`](examples/03-frontend-vs-ai-agent/))
| Frontend Segment Automation vs. Stickiness Quadrant | Four-Lever Headcount Transmission & Dual-Track Validation |
| :---: | :---: |
| <img src="examples/03-frontend-vs-ai-agent/figures/fig1_quadrant.png" alt="Frontend AI Quadrant" width="100%"> | <img src="examples/03-frontend-vs-ai-agent/figures/fig2_architecture.png" alt="Four-Lever Framework" width="100%"> |

| 2029 Headcount Scenarios & Demand/Review Sensitivity | Auto-Generated 28-Critique Cross-Review Matrix |
| :---: | :---: |
| <img src="examples/03-frontend-vs-ai-agent/figures/fig3_headcount_scenarios.png" alt="Frontend Headcount Scenarios" width="100%"> | <img src="examples/03-frontend-vs-ai-agent/figures/fig4_debate_matrix.png" alt="Frontend 28-Critique Matrix" width="100%"> |

---

## Quick Start (3 Steps)

### Step 1 · Install CoAgents into Your Agent Skills Directory

```bash
git clone https://github.com/zxinwang/CoAgents.git ~/.agents/skills/CoAgents
```

### Step 2 · Run `--doctor` Health Check (Zero Model Calls, Zero Credential Reads)

```bash
python ~/.agents/skills/CoAgents/scripts/probe_env.py --doctor
```

`--doctor` prints your active Python interpreter (`sys.executable`), checks `codex` / `codebuddy` / `agy` installation & login status, verifies optional `python-docx` and `matplotlib` availability (including automatic Windows Conda `Library/bin` DLL compatibility), and gives copy-pasteable one-line setup commands.

#### External Multi-Model CLI Setup Reference

| CLI | Windows (PowerShell) Install | macOS / Linux Install | Login Command |
|---|---|---|---|
| **Codex** | `npm install -g @openai/codex` | `npm install -g @openai/codex` | `codex login` |
| **CodeBuddy** | `irm https://copilot.tencent.com/cli/install.ps1 \| iex` | `curl -fsSL https://copilot.tencent.com/cli/install.sh \| bash` | `codebuddy` (follow prompt or `/login`) |
| **Antigravity (`agy`)** | `irm https://antigravity.google/cli/install.ps1 \| iex` | `curl -fsSL https://antigravity.google/cli/install.sh \| bash` | `agy` (follow interactive login) |

Optional packages for **HD charts** & **Word (`.docx`) export**:

```bash
python -m pip install python-docx matplotlib
```

### Step 3 · Smoke-Verify Pinned External Slugs (Optional, for L2 Heterogeneous Mode)

```bash
python ~/.agents/skills/CoAgents/scripts/probe_env.py --refresh --smoke codex=<MODEL_SLUG> --smoke codebuddy=<MODEL_SLUG>
```

---

## One-Sentence Zero-Config Launch & Pre-flight Flow

Simply send one sentence to any Agent that loads CoAgents:

```text
用 CoAgents 辩论：未来 3 年端到端 VLA 会取代移动操作中的显式 SLAM 吗？
```

1. **Silent Environment Probe & Neutral Briefing**: Auto-selects the default `deep` cross-family preset (up to 3 seats) and drafts a neutral `brief.md`.
2. **Stage 0 Pre-flight Confirmation**: Displays a compact 5-column roster table, a link to `brief.md`, and a 3-choice prompt (`1. Start Now` / `2. Change Models or Preset` / `3. Edit Rounds or Brief`). If fewer than 2 cross-family external CLIs are available, a compact 2-line hint appears below pointing to `--doctor` (hidden automatically once your heterogeneous environment is ready).
3. **Autonomous Execution & 3-Track Delivery**: Reply `1` (or `开跑`) to run Proposals → Blind Review → Cost-Conserving Revision → Evidence Verification → HD Charts → `final.md`, `final.html`, and `final.docx`.

---

## Repository Structure

```text
CoAgents/
├── README.md                              # English documentation (main)
├── README_zh.md                           # 简体中文完整文档
├── SKILL.md                               # Skill entrypoint & Stage 0–5 orchestration spec
├── LICENSE                                # MIT License
├── assets/
│   └── workflow.png                       # Six-stage closed-loop architecture diagram
├── scripts/
│   ├── probe_env.py                       # Environment probe, --doctor, --preset & L2 adapters
│   ├── workspace.py                       # State machine, atomic writes, L2/L3 dispatch & validators
│   ├── anonymize.py                       # Private identity map, blind publishing & leak scanner
│   ├── render_charts.py                   # 300 DPI consulting chart & auto debate matrix engine
│   └── export_report.py                   # Self-contained offline HTML & Word (.docx) exporter
├── templates/                             # Isolated debater templates & judge-only verdict spec
├── references/                            # Channel contracts (adapters.md) & rubric (rubric.md)
└── examples/                              # 3 desensitized showcase cases (MD + HTML + DOCX + PNGs)
    ├── 01-vla-vs-explicit-slam/
    ├── 02-slam-next-breakout/
    └── 03-frontend-vs-ai-agent/
```

---

## Security, Privacy & Read-Only Guarantees

- **Zero Secret / Token File Access**: CoAgents never reads API keys, auth tokens, or credential files; external CLIs reuse your existing local login state exclusively.
- **Isolated Read-Only L2 Execution**: External debaters run in isolated temporary directories with file writes, tools, and MCP servers disabled, communicating strictly over UTF-8 stdin/stdout.
- **Immutable Audit Trail**: Every registered brief, draft, blind review, response, and revision is SHA-256 verified against `state.json`. The Skill directory itself remains read-only at runtime.
- **Zero Fake Budget Estimation**: CoAgents never fabricates token or cost estimates—focusing strictly on verified progress, critique telemetry, and evidence receipts.

## License

Released under the [MIT License](LICENSE).
