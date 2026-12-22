"""Export a closed CoAgents debate to self-contained HTML and optional Word (.docx).

HTML export uses only Python 3 standard library (zero external CDN, Base64-inlined images).
Word export uses optional `python-docx` and degrades gracefully when unavailable.
"""
import argparse
import base64
from collections import Counter
from datetime import datetime
import hashlib
from html import escape
from io import BytesIO
import mimetypes
from pathlib import Path
import posixpath
import re
import sys
from urllib.parse import urlsplit

sys.dont_write_bytecode = True
from workspace import (RESPONSE_HEADING, REVIEW_HEADING, debate_root, emit, inside,
                       publish, read_json, require, verify_final_revision)


STANCE = ("接受", "部分接受", "拒绝", "需实验验证")
LEGEND = "深红加粗高亮片段为末轮双盲交叉评审中被其他模型击中的原观点或核心漏洞。"
STAR_TOKEN = "\uE001"

HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
LIST = re.compile(r"^(\s*)([-+*]|\d+[.)])[ \t]+(.+)$")
FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
IMAGE_LINE = re.compile(r"^!\[([^\]]*)\]\(([^)\n]+)\)[ \t]*$")
CAPTION_LINE = re.compile(r"^(?:\*|_)(?!\s)(.+?)(?<!\s)(?:\*|_)$")
CALLOUT_TAG = re.compile(r"^\[!(KEY|CASE|WARN|CRITIQUE)\][ \t]*$", re.I)

TAG_PATTERN = r"\[(?:已核实[^\]\n]*|预制凭证[^\]\n]*|自主检索[^\]\n]*|工具验算[^\]\n]*|实证日志[^\]\n]*|代码核验[^\]\n]*|实验失败[^\]\n]*|未复核|待实证|设定值|典型情景推演|示意算例)\]"

INLINE = re.compile(
    r"(?P<code>``[^`\n]+``|`[^`\n]+`)"
    r"|(?P<criticized>==!\S(?:[^\r\n]*?\S)?!==)"
    r"|(?P<link>\[([^\]\n]+)\]\(([^)\n]+)\))"
    r"|(?P<strong_b>\*\*(?:[^*\n]|\*(?!\*))+?\*\*|__[^_\n]+?__)"
    r"|(?P<italic>(?<![A-Za-z0-9_*])\*(?![\s*])[^*\n]+?(?<!\s)\*(?![A-Za-z0-9_*]))"
    rf"|(?P<tag>{TAG_PATTERN})"
)

# Common LaTeX symbol translations for clean readable rendering in archive & prose
# Use (?![A-Za-z]) instead of \b so commands followed by _ or digits (e.g. \Delta_j) match cleanly.
LATEX_SYMBOLS = [
    (r"\\varepsilon(?![A-Za-z])", "ε"), (r"\\epsilon(?![A-Za-z])", "ε"), (r"\\alpha(?![A-Za-z])", "α"),
    (r"\\beta(?![A-Za-z])", "β"), (r"\\gamma(?![A-Za-z])", "γ"), (r"\\Gamma(?![A-Za-z])", "Γ"),
    (r"\\delta(?![A-Za-z])", "δ"), (r"\\Delta(?![A-Za-z])", "Δ"), (r"\\eta(?![A-Za-z])", "η"),
    (r"\\vartheta(?![A-Za-z])", "θ"), (r"\\theta(?![A-Za-z])", "θ"), (r"\\Theta(?![A-Za-z])", "Θ"),
    (r"\\lambda(?![A-Za-z])", "λ"), (r"\\Lambda(?![A-Za-z])", "Λ"), (r"\\mu(?![A-Za-z])", "μ"),
    (r"\\nu(?![A-Za-z])", "ν"), (r"\\pi(?![A-Za-z])", "π"), (r"\\Pi(?![A-Za-z])", "Π"),
    (r"\\rho(?![A-Za-z])", "ρ"), (r"\\sigma(?![A-Za-z])", "σ"), (r"\\Sigma(?![A-Za-z])", "Σ"),
    (r"\\tau(?![A-Za-z])", "τ"), (r"\\varphi(?![A-Za-z])", "φ"), (r"\\phi(?![A-Za-z])", "φ"),
    (r"\\Phi(?![A-Za-z])", "Φ"), (r"\\psi(?![A-Za-z])", "ψ"), (r"\\Psi(?![A-Za-z])", "Ψ"),
    (r"\\omega(?![A-Za-z])", "ω"), (r"\\Omega(?![A-Za-z])", "Ω"), (r"\\ell(?![A-Za-z])", "ℓ"),
    (r"\\leq(?![A-Za-z])", "≤"), (r"\\le(?![A-Za-z])", "≤"), (r"\\geq(?![A-Za-z])", "≥"), (r"\\ge(?![A-Za-z])", "≥"),
    (r"\\neq(?![A-Za-z])", "≠"), (r"\\ne(?![A-Za-z])", "≠"), (r"\\approx(?![A-Za-z])", "≈"),
    (r"\\sim(?![A-Za-z])", "~"), (r"\\equiv(?![A-Za-z])", "≡"), (r"\\pm(?![A-Za-z])", "±"),
    (r"\\mp(?![A-Za-z])", "∓"), (r"\\times(?![A-Za-z])", "×"), (r"\\cdot(?![A-Za-z])", "·"),
    (r"\\infty(?![A-Za-z])", "∞"), (r"\\notin(?![A-Za-z])", "∉"), (r"\\in(?![A-Za-z])", "∈"),
    (r"\\subseteq(?![A-Za-z])", "⊆"), (r"\\subset(?![A-Za-z])", "⊂"), (r"\\supseteq(?![A-Za-z])", "⊇"),
    (r"\\cap(?![A-Za-z])", "∩"), (r"\\cup(?![A-Za-z])", "∪"), (r"\\Rightarrow(?![A-Za-z])", "⇒"),
    (r"\\Leftarrow(?![A-Za-z])", "⇐"), (r"\\Leftrightarrow(?![A-Za-z])", "⇔"),
    (r"\\rightarrow(?![A-Za-z])", "→"), (r"\\to(?![A-Za-z])", "→"), (r"\\leftarrow(?![A-Za-z])", "←"),
    (r"\\leftrightarrow(?![A-Za-z])", "↔"), (r"\\forall(?![A-Za-z])", "∀"), (r"\\exists(?![A-Za-z])", "∃"),
    (r"\\sum(?![A-Za-z])", "Σ"), (r"\\prod(?![A-Za-z])", "Π"), (r"\\int(?![A-Za-z])", "∫"),
    (r"\\partial(?![A-Za-z])", "∂"), (r"\\nabla(?![A-Za-z])", "∇"), (r"\\mid(?![A-Za-z])", "|"),
    (r"\\ldots(?![A-Za-z])", "…"), (r"\\cdots(?![A-Za-z])", "⋯"), (r"\\dots(?![A-Za-z])", "…"),
    (r"\\mathbb\{E\}", "E"), (r"\\mathbb\{R\}", "ℝ"), (r"\\mathbb\{P\}", "P"),
    (r"\\%", "%"), (r"\\_", "_"), (r"\\\{", "{"), (r"\\\}", "}"),
]

MATH_BLOCK_RE = re.compile(r"\$\$(.+?)\$\$|\\\[(.+?)\\\]", re.S)
MATH_INLINE_RE = re.compile(
    r"\$\$(.+?)\$\$|\\\[(.+?)\\\]|\\\((.+?)\\\)"
    r"|(?<!\\)(?<!\$)\$(?!\s)(?!\d+(?:[.,]\d+)?(?:\s|$|[，。；：、)）】]))([^\n$]+?)(?<!\s)(?<!\\)\$(?!\$)",
    re.S,
)


def _replace_braced_macro(expr, name, formatter):
    pattern = re.compile(r"\\" + name + r"\s*\{")
    while True:
        match = pattern.search(expr)
        if not match:
            break
        start = match.end()
        depth = 1
        pos = start
        while pos < len(expr) and depth > 0:
            if expr[pos] == "{":
                depth += 1
            elif expr[pos] == "}":
                depth -= 1
            pos += 1
        if depth != 0:
            break
        inner = expr[start:pos - 1]
        expr = expr[:match.start()] + formatter(inner) + expr[pos:]
    return expr


def _replace_frac(expr):
    pattern = re.compile(r"\\(?:d|t)?frac\s*\{")
    while True:
        match = pattern.search(expr)
        if not match:
            break
        pos = match.end()
        depth = 1
        while pos < len(expr) and depth > 0:
            depth += (expr[pos] == "{") - (expr[pos] == "}")
            pos += 1
        if depth != 0:
            break
        num = expr[match.end():pos - 1].strip()
        rest = expr[pos:].lstrip()
        if not rest.startswith("{"):
            break
        offset = len(expr[pos:]) - len(rest)
        dstart = pos + offset + 1
        dpos = dstart
        depth = 1
        while dpos < len(expr) and depth > 0:
            depth += (expr[dpos] == "{") - (expr[dpos] == "}")
            dpos += 1
        if depth != 0:
            break
        den = expr[dstart:dpos - 1].strip()
        num_s = f"({num})" if any(ch in num for ch in "+- ") else num
        den_s = f"({den})" if any(ch in den for ch in "+- ") else den
        expr = expr[:match.start()] + f"{num_s}/{den_s}" + expr[dpos:]
    return expr


def clean_latex_expr(expr, *, html_mode=False):
    """Convert common LaTeX math syntax to clean readable Unicode (and sub/sup in HTML)."""
    text = str(expr or "").strip()
    text = re.sub(r"\\(?:left|right|big|Big|bigg|Bigg)\b", "", text)
    text = re.sub(r"\\(?:quad|qquad|,|;|:|!)", " ", text)
    text = _replace_frac(text)
    for wrapper in ("text", "mathrm", "mathbf", "mathit", "mathcal", "operatorname", "textbf", "textit", "boldsymbol"):
        text = _replace_braced_macro(text, wrapper, lambda inner: inner)
    text = _replace_braced_macro(text, "sqrt", lambda inner: f"√({inner})")
    text = _replace_braced_macro(text, "bar", lambda inner: f"{inner}\u0304")
    text = _replace_braced_macro(text, "hat", lambda inner: f"{inner}\u0302")
    text = _replace_braced_macro(text, "tilde", lambda inner: f"{inner}\u0303")
    for pattern, repl in LATEX_SYMBOLS:
        text = re.sub(pattern, repl, text)
    text = re.sub(r"\\([A-Za-z]+)", r"\1", text)
    text = re.sub(r"\s+", " ", text).strip()

    if html_mode:
        # Escape first, then convert _{...}/_x and ^{...}/^x into clean <sub>/<sup>.
        out = escape(text)
        out = re.sub(r"_\{([^{}]+)\}", r"<sub>\1</sub>", out)
        out = re.sub(r"\^\{([^{}]+)\}", r"<sup>\1</sup>", out)
        out = re.sub(r"_([A-Za-z0-9α-ωΑ-Ω*′']+)", r"<sub>\1</sub>", out)
        out = re.sub(r"\^([A-Za-z0-9α-ωΑ-Ω*′']+)", r"<sup>\1</sup>", out)
        return out
    else:
        text = re.sub(r"_\{([^{}]+)\}", r"_\1", text)
        text = re.sub(r"\^\{([^{}]+)\}", r"^\1", text)
        return text


def preprocess_math_stars(text):
    """Protect math-star identifiers (R*, N*, *N**, *R* = 1 - m/f*) from breaking Markdown italics."""
    # Split by backtick code spans so code spans are untouched.
    segments = re.split(r"(`[^`\n]+`)", str(text))
    result = []
    for seg in segments:
        if seg.startswith("`") and seg.endswith("`"):
            result.append(seg)
            continue
        # 1. Fix wrapped variable-star like *N** or *R** -> *N<STAR>*
        seg = re.sub(
            r"(?<![A-Za-z0-9_*])\*([A-Za-z][A-Za-z0-9_]*)\*\*(?![A-Za-z0-9_*])",
            lambda m: f"*{m.group(1)}{STAR_TOKEN}*",
            seg,
        )
        # 2. Fix italic equation starting with starred variable like *R* = 1 − m/f*
        seg = re.sub(
            r"(?<![A-Za-z0-9_*])\*([A-Za-z][A-Za-z0-9_]*)\*(\s*[=<>≤≥≈~+\-*/][^*\n]+?)\*(?![A-Za-z0-9_*])",
            lambda m: f"*{m.group(1)}{STAR_TOKEN}{m.group(2)}*",
            seg,
        )
        # 3. Fix italic expression containing starred variable before operator, e.g. *f(N*) = ...*
        seg = re.sub(
            r"(?<=[A-Za-z])\*([)\]}])",
            lambda m: f"{STAR_TOKEN}{m.group(1)}",
            seg,
        )
        result.append(seg)
    return "".join(result)


def strip_heading_markup(text):
    """Remove raw backticks and markdown emphasis from headings & TOC titles."""
    cleaned = str(text or "").strip()
    cleaned = re.sub(r"`([^`\n]+)`", r"\1", cleaned)
    cleaned = re.sub(r"==!(.+?)!==", r"\1", cleaned)
    cleaned = re.sub(r"\*\*(.+?)\*\*", r"\1", cleaned)
    cleaned = re.sub(r"__(.+?)__", r"\1", cleaned)
    cleaned = re.sub(r"(?<![A-Za-z0-9_*])\*([^*\n]+?)\*(?![A-Za-z0-9_*])", r"\1", cleaned)
    cleaned = re.sub(r"\[([^\]\n]+)\]\([^)\n]+\)", r"\1", cleaned)
    return cleaned.strip()


def archived_text(root, record):
    path = inside(root, record["path"])
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != record["sha256"]:
        require(record["path"] == "final/final.md" and inside(root, "final/revision_v2.json").is_file(),
                f"registered artifact changed: {record['path']}")
        verify_final_revision(root, record["sha256"], digest)
    return raw.decode("utf-8-sig").strip()


def archive(root, state):
    require(state.get("closed") and state.get("stage") == 5, "export requires a closed debate")
    records = {entry["path"]: entry for entry in state["paths"].values()}

    def read(path):
        require(path in records, f"missing registered artifact: {path}")
        return archived_text(root, records[path])

    final = read("final/final.md")
    first_heading = HEADING.match(final.splitlines()[0]) if final.splitlines() else None
    raw_title = first_heading[2] if first_heading else root.name
    clean_title = strip_heading_markup(raw_title)

    identity = read_json(inside(root, "private/identity_map.json"))
    proposals = {seat: alias for alias, seat in identity["proposals"].items()}
    config = state["config"]
    date = datetime.strptime(root.name[:8], "%Y%m%d").date().isoformat()
    roster, revs, answers, reviews, identity_rows, evolution = [], [], [], [], [], []
    replies = Counter()
    by_proposal = sorted(config["participants"], key=lambda seat: (proposals.get(seat, "\uffff"), seat))
    stats = {seat: Counter() for seat in by_proposal}
    for seat in by_proposal:
        alias = proposals.get(seat, "—")
        binding = config.get("l2", {}).get(seat)
        cli = binding["cli"] if binding else config["channels"][seat]
        model = binding["model"] if binding else config.get("model_sources", {}).get(seat, "宿主默认模型")
        status = "已退出" if seat in state["excluded"] else "有效席位"
        name = identity["participants"].get(seat, {}).get("identity") or config["display"][seat]
        roster.append((seat, alias, cli, model, status))
        identity_rows.append((alias, seat, name, cli, model))
        tasks = sorted((task for task in state["tasks"].values()
                        if task["participant"] == seat and task["stage"] in (1, 3)
                        and task["status"] == "completed"), key=lambda task: task["round"])
        reports = []
        for task in tasks:
            for label in task["paths"]:
                record = state["paths"][label]
                path = record["path"]
                label_text = f"{alias} · 第 {task['round']} 轮" if task["round"] else f"{alias} · 初稿"
                if record["kind"] == "report":
                    reports.append((label_text, path))
                    evolution.append((alias, task["round"], "初稿" if task["stage"] == 1 else "修订稿", path))
                elif record["kind"] == "response":
                    body = read(path)
                    answers.append((label_text, path, body))
                    choices = Counter(match[3] for match in RESPONSE_HEADING.finditer(body))
                    replies.update(choices)
                    stats[seat]["responses"] += sum(choices.values())
                    evolution.append((alias, task["round"], "逐条回应", path))
        if reports:
            label_text, path = reports[-1]
            revs.append((label_text + (" · 最终修订稿" if len(reports) > 1 else " · 最终保留稿"),
                         path, read(path)))
    assignments = []
    critique_count = 0
    for review_id, assignment in sorted(state["review_assignments"].items()):
        round_number = assignment["round"]
        author, reviewer = assignment["author"], assignment["reviewer"]
        alias = proposals[author]
        path = f"round_{round_number:02d}/reviews_blind/{alias}/{review_id}.md"
        body = read(path)
        count = len(list(REVIEW_HEADING.finditer(body)))
        critique_count += count
        stats[reviewer]["reviews"] += 1
        stats[reviewer]["critiques"] += count
        stats[author]["received"] += count
        reviews.append((f"{review_id} · {alias} · 第 {round_number} 轮", path, body))
        assignments.append((review_id, round_number, proposals[reviewer], alias))
    stats_rows = [(proposals.get(seat, seat), row["reviews"], row["critiques"], row["received"], row["responses"])
                  for seat, row in stats.items()]
    indexed = {row[3] for row in evolution}
    referenced = {}
    for kind, value in inline_parts(final):
        if kind != "link":
            continue
        label, target = value
        path = local_reference(target, "final/final.md")
        if path and path not in indexed and (path in records or path in {"state.json", "events.jsonl"}):
            if path in records:
                read(path)
            referenced.setdefault(path, label)
    summary = (f"{len(reviews)} 份盲审 · {critique_count} 条批评 · {sum(replies.values())} 条回应（"
               + "、".join(f"{stance} {replies[stance]}" for stance in STANCE) + "）")
    prefab_count = len((state.get("evidence_pack") or {}).get("ids") or [])
    auto_tasks = len(state.get("research_receipts") or {})
    exp_map = state.get("exp_receipts") or {}
    emp_rows = []
    primary_metric = (state.get("eval_spec") or {}).get("primary_metric") or ""
    id_names = {seat: details.get("identity") or config["display"][seat]
                for seat, details in identity.get("participants", {}).items()}
    for rid, rec in sorted(exp_map.items()):
        if not isinstance(rec, dict) or not rid.startswith(("R", "F")):
            continue
        seat = rec.get("participant", "")
        disp_name = id_names.get(seat) or proposals.get(seat, seat)
        alias_s = proposals.get(seat, "—")
        metrics = rec.get("eval_metrics") or {}
        if primary_metric and primary_metric in metrics:
            val = metrics[primary_metric]
            metric_txt = f"{primary_metric}={val:.4f}" if isinstance(val, float) else f"{primary_metric}={val}"
        elif metrics:
            k0, v0 = next(iter(metrics.items()))
            metric_txt = f"{k0}={v0:.4f}" if isinstance(v0, float) else f"{k0}={v0}"
        else:
            metric_txt = "—"
        if rec.get("reused_from"):
            rid_cell = f"{rid} (复用 {rec['reused_from']})"
        else:
            rid_cell = f"R{rec.get('round', 0)} · {rid}"
        mem_txt = f"{float(rec.get('peak_ram_mb') or 0):.0f} MB / {float(rec.get('peak_vram_mb') or 0):.0f} MB"
        emp_rows.append((
            f"{disp_name} ({alias_s})",
            rid_cell,
            rec.get("status", "unknown"),
            metric_txt,
            f"{float(rec.get('wall_clock_s') or 0):.2f}",
            mem_txt,
            f"{float(rec.get('gpu_hours') or 0):.6f}",
            str(rec.get("receipt_sha256", ""))[:12] or "—",
        ))
    ev_mode = (state.get("config") or {}).get("evidence_mode", "prefab" if prefab_count else "closed")
    ev_mode_zh = {"autonomous": "自主联网", "prefab": "裁判预制", "closed": "纯闭卷"}.get(ev_mode, ev_mode)
    emp_mode_zh = " · 闭环实测" if (state.get("config") or {}).get("empirical_mode") == "empirical" else ""
    extra_ev = []
    if prefab_count:
        extra_ev.append(f"{prefab_count} 条预制凭证")
    if auto_tasks:
        extra_ev.append(f"{auto_tasks} 席次自主取证/验算记录")
    if emp_rows:
        extra_ev.append(f"{len(emp_rows)} 份实证运行回执")
    extra_str = ("、" + "、".join(extra_ev)) if extra_ev else ""
    evidence = (f"取证模式：{ev_mode_zh}{emp_mode_zh}；本场登记 {len(state.get('evidence', {}))} 条核实凭证{extra_str}。"
                " [已核实] 为裁判核实凭证，[实证日志] / [代码核验] / [实验失败] 为闭环实测回执，[自主检索] / [工具验算] 为参辩模型自主检索与离线验算，[预制凭证] 为共享只读证据，[未复核] / [待实证] 尚待实测，[设定值] 为拟定参数或门槛。")
    models_summary = " · ".join(row[3] for row in roster)
    return {
        "root": root,
        "slug": root.name,
        "title": clean_title,
        "raw_title": raw_title,
        "date": date,
        "final": final,
        "mode": "纯裁判（0 个宿主原生 Subagent 参战）" if config.get("pure_judge") else "裁判组织",
        "models_summary": models_summary,
        "roster": roster,
        "stats": stats_rows,
        "summary": summary,
        "evidence": evidence,
        "evidence_count": len(state.get("evidence", {})),
        "revisions": revs,
        "responses": answers,
        "reviews": reviews,
        "identity": identity_rows,
        "assignments": assignments,
        "evolution": evolution,
        "empirical_runs": emp_rows,
        "references": [(label, path) for path, label in referenced.items()],
    }


def table_cells(line):
    return [cell.replace(r"\|", "|").strip()
            for cell in re.split(r"(?<!\\)\|", line.strip().removeprefix("|").removesuffix("|"))]


def extract_cover_meta(text):
    """Extract optional subtitle/meta blockquote right below H1 so hero cover renders cleanly."""
    text_no_fm = re.sub(r"\A---[ \t]*\r?\n.*?\r?\n---[ \t]*\r?\n", "", text, flags=re.S)
    lines = text_no_fm.splitlines()
    idx = 0
    while idx < len(lines) and not lines[idx].strip():
        idx += 1
    if idx < len(lines) and HEADING.match(lines[idx].strip()):
        idx += 1
    while idx < len(lines) and not lines[idx].strip():
        idx += 1
    if idx >= len(lines) or not lines[idx].lstrip().startswith(">"):
        return None, []
    q_lines = []
    start = idx
    while idx < len(lines) and lines[idx].lstrip().startswith(">"):
        q_lines.append(lines[idx].lstrip()[1:].lstrip())
        idx += 1
    joined = "\n".join(q_lines)
    if CALLOUT_TAG.match(q_lines[0].strip() if q_lines else ""):
        return None, []
    if not any(k in joined for k in ("报告副标题", "研究周期", "研究窗口", "参辩席位", "参辩模型", "底层档案", "阅读说明")):
        return None, []
    subtitle = None
    extras = []
    for ln in q_lines:
        clean_ln = ln.strip()
        if not clean_ln:
            continue
        m_sub = re.match(r"^\*\*报告副标题\*\*[：:]\s*(.+)$", clean_ln)
        if m_sub:
            subtitle = m_sub.group(1).strip()
        else:
            extras.append(clean_ln)
    return (subtitle, extras), (start, idx)


def blocks(text, *, skip_cover_quote=False):
    """Parse Markdown blocks used in CoAgents artifacts, including callout cards and images."""
    text = re.sub(r"\A---[ \t]*\r?\n.*?\r?\n---[ \t]*\r?\n", "", text, flags=re.S)
    lines = text.splitlines()

    cover_span = None
    if skip_cover_quote:
        meta_info, span = extract_cover_meta(text)
        if meta_info is not None:
            cover_span = span

    def is_table(index):
        return (index + 1 < len(lines) and "|" in lines[index]
                and all(re.fullmatch(r":?-{3,}:?", cell) for cell in table_cells(lines[index + 1])))

    def read_list(index):
        first = LIST.match(lines[index])
        indent = len(first[1].expandtabs(4))
        ordered = first[2][0].isdigit()
        items = []
        while index < len(lines):
            marker = LIST.match(lines[index])
            if (not marker or len(marker[1].expandtabs(4)) != indent
                    or marker[2][0].isdigit() != ordered):
                break
            index += 1
            item_lines = [marker[3]]
            children = []
            while index < len(lines):
                if not lines[index].strip():
                    following = index
                    while following < len(lines) and not lines[following].strip():
                        following += 1
                    following_marker = LIST.match(lines[following]) if following < len(lines) else None
                    if not following_marker or len(following_marker[1].expandtabs(4)) < indent:
                        break
                    index = following
                next_line = lines[index]
                level = len(next_line.expandtabs(4)) - len(next_line.expandtabs(4).lstrip())
                if level <= indent:
                    break
                if LIST.match(next_line):
                    child, index = read_list(index)
                    children.append(child)
                else:
                    item_lines.append(next_line.strip())
                    index += 1
            items.append((marker[2], "\n".join(item_lines), children))
        return (ordered, items), index

    index = 0
    while index < len(lines):
        if cover_span and cover_span[0] <= index < cover_span[1]:
            index = cover_span[1]
            continue
        line = lines[index]
        stripped = line.strip()
        index += 1
        if not stripped:
            continue
        if fence := FENCE.match(line):
            content = []
            while index < len(lines) and not lines[index].strip().startswith(fence[1]):
                content.append(lines[index])
                index += 1
            index += 1
            yield "code", "\n".join(content)
        elif stripped.startswith("$$") or stripped.startswith(r"\["):
            end_tok = "$$" if stripped.startswith("$$") else r"\]"
            if len(stripped) > 2 and stripped.endswith(end_tok):
                yield "math_block", stripped[2:-2].strip()
            else:
                math_lines = [stripped[2:]]
                while index < len(lines):
                    cur = lines[index]
                    index += 1
                    if cur.strip().endswith(end_tok):
                        math_lines.append(cur.strip()[:-2])
                        break
                    math_lines.append(cur)
                yield "math_block", "\n".join(math_lines).strip()
        elif img := IMAGE_LINE.match(stripped):
            alt_text, img_src = img.group(1).strip(), img.group(2).strip()
            caption = alt_text
            # Consume optional immediately following italic figure caption (*图 X：...*)
            probe = index
            while probe < len(lines) and not lines[probe].strip():
                probe += 1
            if probe < len(lines):
                cap_match = CAPTION_LINE.match(lines[probe].strip())
                if cap_match and re.match(r"^(?:图|Figure|Fig\.?)\s*\d*", cap_match.group(1), re.I):
                    caption = cap_match.group(1).strip()
                    index = probe + 1
            yield "image", (alt_text, img_src, caption)
        elif heading := HEADING.match(stripped):
            yield "heading", (len(heading[1]), heading[2])
        elif is_table(index - 1):
            header = table_cells(line)
            rows = []
            index += 1
            while index < len(lines) and "|" in lines[index] and lines[index].strip():
                rows.append(table_cells(lines[index]))
                index += 1
            yield "table", (header, rows)
        elif line.lstrip().startswith(">"):
            content = [line.lstrip()[1:].lstrip()]
            while index < len(lines) and lines[index].lstrip().startswith(">"):
                content.append(lines[index].lstrip()[1:].lstrip())
                index += 1
            first_line = content[0].strip() if content else ""
            cm = CALLOUT_TAG.match(first_line)
            if cm:
                yield "callout", (cm.group(1).upper(), "\n".join(content[1:]).strip())
            else:
                yield "quote", "\n".join(content).strip()
        elif LIST.match(line):
            listing, index = read_list(index - 1)
            yield "list", listing
        elif re.fullmatch(r"(?:-{3,}|\*{3,}|_{3,})", stripped):
            yield "rule", ""
        else:
            paragraph = [line]
            while index < len(lines):
                following = lines[index].strip()
                if (not following or following.startswith(">") or HEADING.match(following)
                        or IMAGE_LINE.match(following) or LIST.match(lines[index])
                        or FENCE.match(following) or is_table(index)
                        or following.startswith("$$") or following.startswith(r"\[")
                        or re.fullmatch(r"(?:-{3,}|\*{3,}|_{3,})", following)):
                    break
                paragraph.append(lines[index])
                index += 1
            yield "paragraph", "\n".join(paragraph)


def local_reference(value, source):
    if re.search(r"[\x00-\x20\"<>\\\x7f]", value):
        return None
    try:
        parsed = urlsplit(value)
    except ValueError:
        return None
    if parsed.scheme or parsed.netloc or not parsed.path or parsed.path.startswith("/"):
        return None
    return posixpath.normpath(posixpath.join(posixpath.dirname(source), parsed.path))


def link_target(value, source, anchors):
    if re.search(r"[\x00-\x20\"<>\\\x7f]", value):
        return None
    try:
        parsed = urlsplit(value)
    except ValueError:
        return None
    if parsed.scheme in {"https", "http"} and parsed.netloc:
        return value
    if not (parsed.scheme or parsed.netloc) and value.startswith("#"):
        return value
    if not (parsed.scheme or parsed.netloc or value.startswith("/")):
        path = local_reference(value, source)
        if path in anchors:
            return "#" + anchors[path]
    return None


def resolve_image_file(root, img_src):
    """Safely resolve a report image relative to final/ inside the debate directory."""
    rel = local_reference(img_src, "final/final.md")
    if not rel:
        return None
    try:
        path = inside(root, rel)
    except ValueError:
        return None
    return path if path.is_file() else None


def inline_parts(text, *, clean_latex=False):
    """Yield typed inline tokens with math-star protection and optional LaTeX cleaning."""
    raw = preprocess_math_stars(text)
    if clean_latex:
        # Tokenize inline LaTeX first, then parse remaining Markdown tokens cleanly.
        pos = 0
        for m in MATH_INLINE_RE.finditer(raw):
            if m.start() > pos:
                yield from _inline_markdown_parts(raw[pos:m.start()])
            expr = next(g for g in m.groups() if g is not None)
            yield "math", expr
            pos = m.end()
        if pos < len(raw):
            yield from _inline_markdown_parts(raw[pos:])
    else:
        yield from _inline_markdown_parts(raw)


def _inline_markdown_parts(text):
    end = 0
    for match in INLINE.finditer(text):
        if match.start() > end:
            yield "text", text[end:match.start()].replace(STAR_TOKEN, "*")
        kind = match.lastgroup
        value = match[0]
        if kind == "link":
            yield "link", (match[4].replace(STAR_TOKEN, "*"), match[5])
        elif kind == "criticized":
            yield "criticized", value[3:-3]
        elif kind == "strong_b":
            yield "strong", value[2:-2]
        elif kind == "code":
            yield kind, value[2:-2].strip() if value.startswith("``") and value.endswith("``") else value[1:-1]
        elif kind == "italic":
            yield kind, value[1:-1]
        else:
            yield kind, value.replace(STAR_TOKEN, "*")
        end = match.end()
    if end < len(text):
        yield "text", text[end:].replace(STAR_TOKEN, "*")


def html_inline(text, source, anchors, *, clean_latex=False, strip_code_ticks=False):
    parts = []
    # Support explicit <br> tags inside Markdown table cells cleanly
    chunks = re.split(r"<br\s*/?>", str(text), flags=re.I)
    for c_idx, chunk in enumerate(chunks):
        if c_idx > 0:
            parts.append("<br>")
        for kind, value in inline_parts(chunk, clean_latex=clean_latex):
            if kind == "math":
                parts.append(f'<span class="math-inline">{clean_latex_expr(value, html_mode=True)}</span>')
            elif kind == "link":
                label, target = value
                href = link_target(target, source, anchors)
                if href:
                    parts.append(f'<a href="{escape(href, quote=True)}"'
                                 + (' target="_blank" rel="noopener noreferrer"' if href.startswith("http") else "")
                                 + f'>{html_inline(label, source, anchors, clean_latex=clean_latex)}</a>')
                else:
                    # Never print raw relative local hash paths in report prose
                    local = local_reference(target, source)
                    if local:
                        parts.append(f"{html_inline(label, source, anchors, clean_latex=clean_latex)}（见附录修订索引）")
                    else:
                        parts.append(escape(label))
            elif kind == "tag":
                cls = ("badge-verified" if value.startswith("[已核实") else
                       "badge-emp-log" if value.startswith("[实证日志") else
                       "badge-code-check" if value.startswith("[代码核验") else
                       "badge-exp-fail" if value.startswith("[实验失败") else
                       "badge-prefab" if value.startswith("[预制凭证") else
                       "badge-auto-search" if value.startswith("[自主检索") else
                       "badge-tool-calc" if value.startswith("[工具验算") else
                       "badge-scenario" if value in {"[典型情景推演]", "[示意算例]"} else
                       "badge-pending" if value in {"[待实证]", "[未复核]"} else "badge-meta")
                parts.append(f'<span class="badge {cls}">{escape(value)}</span>')
            elif kind == "strong":
                parts.append(f"<strong>{html_inline(value, source, anchors, clean_latex=clean_latex)}</strong>")
            elif kind == "criticized":
                parts.append(f'<span class="crit-hl">{html_inline(value, source, anchors, clean_latex=clean_latex)}</span>')
            elif kind == "italic":
                parts.append(f"<em>{html_inline(value, source, anchors, clean_latex=clean_latex)}</em>")
            elif kind == "code":
                inner = value.replace(STAR_TOKEN, "*")
                if strip_code_ticks:
                    # Render inner tag badges or clean text without raw backtick box in headings
                    if re.fullmatch(TAG_PATTERN, inner):
                        parts.append(html_inline(inner, source, anchors, clean_latex=clean_latex))
                    else:
                        parts.append(escape(inner))
                else:
                    if re.fullmatch(TAG_PATTERN, inner):
                        parts.append(html_inline(inner, source, anchors, clean_latex=clean_latex))
                    else:
                        parts.append(f"<code>{escape(inner)}</code>")
            else:
                parts.append(escape(value).replace("\n", "<br>\n"))
    return "".join(parts)


def html_table(header, rows, inline):
    width = max((len(row) for row in rows), default=len(header))
    width = max(width, len(header))

    def cells(row, tag):
        attr = ' scope="col"' if tag == "th" else ""
        values = list(row) + [""] * (width - len(row))
        first = str(values[0]).strip() if values else ""
        tr_cls = ' class="total-row"' if (tag == "td" and re.search(r"合计|总账|总计", first)) else ""
        return f"<tr{tr_cls}>" + "".join(f"<{tag}{attr}>{inline(x)}</{tag}>" for x in values) + "</tr>"

    return ('<div class="table-wrap"><table><thead>' + cells(header, "th") + "</thead><tbody>"
            + "".join(cells(row, "td") for row in rows) + "</tbody></table></div>")


CALLOUT_META = {
    "KEY": ("card-key", "核心结论"),
    "CASE": ("card-case", "案例与推演"),
    "WARN": ("card-warn", "风险红线"),
    "CRITIQUE": ("card-critique", None),
}


def html_body(text, source, anchors, root=None, *, archive_section=False,
              skip_title=False, toc=None, clean_latex=False):
    def inline(value, *, is_heading=False):
        return html_inline(value, source, anchors, clean_latex=clean_latex, strip_code_ticks=is_heading)

    def list_html(listing, cls="styled-list"):
        ordered, items = listing
        tag = "ol" if ordered else "ul"
        start = f' start="{int(items[0][0][:-1])}"' if ordered else ""
        body = "".join(
            f"<li>{inline(item_text)}{''.join(list_html(child, 'sub-list') for child in children)}</li>"
            for _, item_text, children in items
        )
        return f'<{tag} class="{cls}"{start}>{body}</{tag}>'

    def render_callout_inner(ctype, raw_inner):
        css_cls, badge_label = CALLOUT_META.get(ctype, ("card-quote", None))
        inner_html = []
        if badge_label:
            inner_html.append(f'<div class="card-badge">{badge_label}</div>')
        first_para = True
        for bkind, bval in blocks(raw_inner):
            if bkind == "heading":
                _, htxt = bval
                inner_html.append(f'<div class="card-title">{inline(htxt, is_heading=True)}</div>')
            elif bkind == "list":
                inner_html.append(list_html(bval, "card-list"))
            elif bkind == "table":
                inner_html.append(html_table(*bval, inline))
            elif bkind == "paragraph":
                if ctype == "CRITIQUE" and first_para:
                    inner_html.append(f'<div class="crit-head">{inline(bval)}</div>')
                else:
                    inner_html.append(f"<p>{inline(bval)}</p>")
                first_para = False
            elif bkind == "math_block":
                inner_html.append(f'<div class="math-block">{clean_latex_expr(bval, html_mode=True)}</div>')
            else:
                inner_html.append(f"<p>{inline(str(bval))}</p>")
        return f'<div class="card {css_cls}">' + "".join(inner_html) + "</div>"

    output = []
    for index, (kind, value) in enumerate(blocks(text, skip_cover_quote=(not archive_section))):
        if kind == "heading":
            level, htext = value
            if index == 0 and level == 1 and skip_title:
                continue
            render_level = min(6, level + 2) if archive_section else min(6, max(2, level))
            sec_attr = ""
            if toc is not None and not archive_section and render_level in (2, 3):
                sec_id = f"sec-{len(toc) + 1}"
                toc.append((render_level, sec_id, strip_heading_markup(htext)))
                sec_attr = f' id="{sec_id}"'
            output.append(f"<h{render_level}{sec_attr}>{inline(htext, is_heading=True)}</h{render_level}>")
        elif kind == "image":
            alt_text, img_src, caption = value
            img_file = resolve_image_file(root, img_src) if root else None
            if img_file:
                mime = mimetypes.guess_type(img_file.name)[0] or "image/png"
                b64 = base64.b64encode(img_file.read_bytes()).decode("ascii")
                cap_html = f"<figcaption>{inline(caption)}</figcaption>" if caption else ""
                output.append(f'<figure class="report-fig"><img src="data:{mime};base64,{b64}" '
                              f'alt="{escape(strip_heading_markup(alt_text))}">{cap_html}</figure>')
            else:
                output.append(f'<p class="fig-missing"><em>[配图未找到：{escape(caption or img_src)}]</em></p>')
        elif kind == "table":
            output.append(html_table(*value, inline))
        elif kind == "code":
            output.append(f"<pre><code>{escape(value)}</code></pre>")
        elif kind == "math_block":
            output.append(f'<div class="math-block">{clean_latex_expr(value, html_mode=True)}</div>')
        elif kind == "callout":
            output.append(render_callout_inner(*value))
        elif kind == "quote":
            output.append(f'<div class="card card-quote"><p>{inline(value)}</p></div>')
        elif kind == "list":
            output.append(list_html(value))
        elif kind == "rule":
            output.append("<hr>")
        else:
            output.append(f"<p>{inline(value)}</p>")
    return "\n".join(output)


CSS = """
:root{
  --teal:#0F4C5C;--teal-dark:#0A3743;--teal-bg:#E6F2F5;--haze:#335C67;
  --amber:#E09F3E;--amber-dark:#B45309;--amber-bg:#FEF8EC;
  --red:#C62828;--red-bg:#FDF2F2;--bg:#F8FAFC;--surface:#FFFFFF;
  --text:#1E293B;--muted:#64748B;--border:#E2E8F0;
}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{margin:0;font-family:"Microsoft YaHei","PingFang SC","Noto Sans CJK SC","Noto Sans SC",-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;background:var(--bg);color:var(--text);line-height:1.72;font-size:15.5px}
.layout{display:flex;max-width:1400px;margin:0 auto;gap:26px;padding:24px 26px 64px;align-items:flex-start}
.sidebar{position:sticky;top:20px;width:270px;flex-shrink:0;background:var(--surface);border:1px solid var(--border);border-radius:12px;padding:18px 16px;box-shadow:0 4px 18px rgba(15,76,92,.05);max-height:calc(100vh - 40px);overflow-y:auto}
.sidebar-title{font-size:12px;font-weight:700;letter-spacing:.08em;color:var(--teal);text-transform:uppercase;padding-bottom:10px;margin-bottom:10px;border-bottom:2px solid var(--teal-bg)}
.toc a{display:block;text-decoration:none;color:var(--muted);padding:5px 8px;border-radius:6px;margin-bottom:2px;transition:all .15s ease;line-height:1.4;overflow-wrap:anywhere}
.toc a.toc-h2{font-size:13px;font-weight:600;color:var(--text);margin-top:4px}
.toc a.toc-h3{font-size:12px;padding-left:18px;color:var(--muted)}
.toc a:hover,.toc a.active{background:var(--teal-bg);color:var(--teal)}
.print-btn{display:block;width:100%;margin-top:14px;padding:9px 12px;background:var(--teal);color:#fff;border:none;border-radius:8px;font-size:13px;font-weight:600;cursor:pointer;font-family:inherit;transition:background .15s}
.print-btn:hover{background:var(--teal-dark)}
.main{flex:1;min-width:0;background:var(--surface);border:1px solid var(--border);border-radius:14px;box-shadow:0 8px 30px rgba(15,76,92,.06);overflow:hidden}
.hero{background:linear-gradient(135deg,#0F4C5C 0%,#195D6F 60%,#246D7E 100%);color:#fff;padding:34px 44px 28px;border-bottom:5px solid var(--amber)}
.hero-kicker{font-size:12px;font-weight:700;letter-spacing:.12em;color:#F6D08A;margin-bottom:10px}
.hero h1{margin:0 0 10px;font-size:28px;line-height:1.28;font-weight:700;letter-spacing:-.01em}
.hero-sub{margin:0;font-size:15px;color:#DCEEF2;line-height:1.55}
.meta-bar{display:grid;grid-template-columns:repeat(2,1fr);gap:10px 24px;background:#F4F8FA;border-bottom:1px solid var(--border);padding:16px 44px;font-size:13px;color:var(--text)}
.meta-item strong{color:var(--teal)}
.content{padding:26px 44px 48px;overflow-wrap:anywhere}
h2{font-size:20.5px;color:var(--teal);margin:32px 0 14px;padding:4px 0 8px 14px;border-left:5px solid var(--teal);border-bottom:2px solid var(--teal-bg);line-height:1.35}
h3{font-size:16.8px;color:var(--haze);margin:22px 0 10px;line-height:1.4}
h4{font-size:15px;color:var(--teal-dark);margin:16px 0 8px}
p{margin:0 0 12px}
a{color:var(--teal);text-decoration:underline;text-underline-offset:3px;overflow-wrap:anywhere}
a:hover{color:var(--amber-dark)}
code{background:#F1F5F9;color:var(--haze);padding:1px 6px;border-radius:4px;font-size:.9em;font-family:Consolas,"Microsoft YaHei",monospace}
pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#F1F5F9;border:1px solid var(--border);border-radius:8px;padding:12px 14px;font-size:13px}
.math-inline{font-family:Cambria,"Times New Roman",Consolas,"Microsoft YaHei",serif;background:#F4F7FA;color:#1E3A4C;padding:1px 5px;border-radius:4px;font-size:.94em}
.math-block{font-family:Cambria,"Times New Roman",Consolas,"Microsoft YaHei",serif;background:#F4F7FA;border-left:3px solid var(--haze);padding:10px 14px;margin:12px 0;border-radius:6px;overflow-x:auto;font-size:.95em;color:#1E3A4C}
.crit-hl{color:var(--red);font-weight:700;background:rgba(198,40,40,.08);padding:1px 4px;border-radius:3px}
.badge{display:inline-block;font-size:11.5px;font-weight:600;padding:1px 6px;border-radius:999px;vertical-align:1px;margin:0 2px;white-space:nowrap}
.badge-verified{background:#E6F4EE;color:#166534;border:1px solid #BBF7D0}
.badge-emp-log{background:#ECFDF5;color:#047857;border:1px solid #A7F3D0}
.badge-code-check{background:#E0F2FE;color:#0369A1;border:1px solid #BAE6FD}
.badge-exp-fail{background:#FEF2F2;color:#B91C1C;border:1px solid #FECACA}
.badge-prefab{background:#E6F4F6;color:#0F5F6E;border:1px solid #B6DCE3}
.badge-auto-search{background:#EFF6FF;color:#1D4ED8;border:1px solid #BFDBFE}
.badge-tool-calc{background:#F5F3FF;color:#6D28D9;border:1px solid #DDD6FE}
.badge-scenario{background:#FEF3C7;color:#92400E;border:1px solid #FDE68A}
.badge-pending{background:#FFF4E0;color:#9A5B13;border:1px solid #F7D8A0}
.badge-meta{background:#F1F5F9;color:#475569;border:1px solid #CBD5E1}
.card{border-radius:10px;padding:16px 20px;margin:16px 0 18px;border:1px solid var(--border);border-left-width:5px;break-inside:avoid}
.card p:last-child,.card ul:last-child,.card ol:last-child{margin-bottom:0}
.card-badge{display:inline-block;font-size:12px;font-weight:700;letter-spacing:.04em;margin-bottom:8px;padding:2px 10px;border-radius:999px}
.card-title{font-size:15.5px;font-weight:700;margin-bottom:8px}
.card-key{background:var(--teal-bg);border-color:#C9E2E8;border-left-color:var(--teal)}
.card-key .card-badge{background:var(--teal);color:#fff}
.card-case{background:#F3F7F9;border-color:#D6E4E8;border-left-color:var(--haze)}
.card-case .card-badge{background:var(--haze);color:#fff}
.card-case .card-title{color:var(--teal)}
.card-warn{background:var(--amber-bg);border-color:#F6DFB1;border-left-color:var(--amber-dark)}
.card-warn .card-badge{background:var(--amber-dark);color:#fff}
.card-critique{background:var(--red-bg);border-color:#F3C6C6;border-left-color:var(--red);padding:13px 18px;margin:12px 0}
.card-critique .crit-head{color:var(--red);font-weight:700;font-size:14.5px;margin-bottom:6px}
.card-quote{background:#F8FAFC;border-left-color:var(--muted);font-size:13.8px;color:var(--muted)}
.card-list{margin:4px 0 0;padding-left:18px}
.card-list li{margin-bottom:5px}
.styled-list{margin:8px 0 14px;padding-left:22px}
.styled-list li{margin-bottom:7px}
.sub-list{margin:4px 0 6px;padding-left:20px;color:#334155}
.table-wrap{overflow-x:auto;margin:16px 0 22px;border-radius:10px;border:1px solid var(--border)}
table{width:100%;border-collapse:collapse;font-size:13.5px;line-height:1.55}
thead th{background:var(--teal);color:#fff;font-weight:600;padding:10px 12px;border-bottom:3px solid var(--amber);text-align:left;vertical-align:top}
tbody td{padding:9px 12px;border-bottom:1px solid var(--border);vertical-align:top;overflow-wrap:anywhere}
tbody tr:nth-child(even){background:#F8FAFC}
tbody tr:hover{background:#EFF7F9}
tbody tr.total-row{background:var(--teal-bg)!important;font-weight:700}
.report-fig{margin:20px 0 24px;padding:14px;background:#fff;border:1px solid var(--border);border-radius:12px;text-align:center;break-inside:avoid}
.report-fig img{max-width:100%;height:auto;display:block;margin:0 auto;border-radius:6px}
.report-fig figcaption{margin-top:10px;font-size:12.8px;color:var(--muted);line-height:1.5}
.fig-missing{color:var(--muted);font-size:13px;text-align:center}
hr{border:0;border-top:1px solid var(--border);margin:24px 0}
.archive{margin-top:34px}
.archive-details{border:1px solid var(--border);border-radius:10px;background:#FAFBFD;margin:12px 0;overflow:hidden}
.archive-details>summary{padding:12px 18px;font-size:15px;font-weight:700;color:var(--teal);background:var(--teal-bg);cursor:pointer;user-select:none}
.archive-inner{padding:16px 20px}
.archive-inner details{border:1px solid var(--border);border-radius:8px;background:#fff;margin:8px 0;padding:8px 14px}
.archive-inner details>summary{cursor:pointer;font-weight:600;color:var(--haze);padding:4px 0}
.source{color:var(--muted);font-size:12px;font-family:Consolas,monospace;margin:4px 0 10px}
@media (max-width:1024px){
  .layout{flex-direction:column;padding:14px}
  .sidebar{position:static;width:100%;max-height:none}
  .hero,.meta-bar,.content{padding-left:20px;padding-right:20px}
  .meta-bar{grid-template-columns:1fr}
}
@media print{
  *{-webkit-print-color-adjust:exact!important;print-color-adjust:exact!important}
  body{background:#fff;font-size:12.5px}
  .sidebar{display:none!important}
  .layout{display:block;max-width:100%;padding:0}
  .main{border:none;box-shadow:none;border-radius:0}
  .content{padding:18px 22px}
  h2,h3{break-after:avoid;page-break-after:avoid}
  .card,.report-fig,tr{break-inside:avoid;page-break-inside:avoid}
  thead{display:table-header-group}
  details:not([open]),section.archive:not(:has(details[open])){display:none}
}
"""

ROSTER = ("席位", "提案", "CLI / 通道", "指定模型", "状态")
STATS = ("提案", "发出盲审", "提出批评", "收到批评", "逐条回应")
IDENTITIES = ("提案", "席位", "身份", "CLI / 通道", "指定模型")
ASSIGNMENTS = ("评审", "轮次", "评审者提案", "被评审提案")
EVOLUTION = ("提案", "轮次", "工件", "登记路径")
EMPIRICAL_RUNS = ("模型 / 提案", "轮次与回执", "实跑状态", "关键指标", "墙钟时间(s)", "峰值内存 / 显存", "GPU-hours", "回执哈希")


def render_html(data):
    groups = (("各席最终修订稿", data["revisions"]), ("作者逐条回应", data["responses"]),
              ("匿名交叉评审", data["reviews"]))
    anchors = {path: f"artifact-{index}" for index, path in enumerate(
        (path for _, group in groups for _, path, _ in group), 1)}

    def metadata_table(header, rows):
        return html_table(header, rows, lambda value: escape(str(value)))

    cover_meta, _ = extract_cover_meta(data["final"])
    subtitle = cover_meta[0] if cover_meta and cover_meta[0] else f"{data['date']} · {data['mode']} · 多模型双盲对抗研判报告"

    toc = []
    article_html = html_body(
        data["final"], "final/final.md", anchors, root=data["root"],
        skip_title=True, toc=toc, clean_latex=True,
    )
    toc.append((2, "sec-archive", "辩论原始档案与身份还原"))

    toc_links = "".join(
        f'<a href="#{sec_id}" class="toc-h{lvl}">{escape(label)}</a>'
        for lvl, sec_id, label in toc
    )

    meta_items = [
        f'<div class="meta-item"><strong>成文日期与模式：</strong>{escape(data["date"])} · {escape(data["mode"])}</div>',
        f'<div class="meta-item"><strong>参辩模型：</strong>{escape(data["models_summary"])}</div>',
        f'<div class="meta-item"><strong>交锋统计：</strong>{escape(data["summary"])}</div>',
        f'<div class="meta-item"><strong>证据底座：</strong>{html_inline(data["evidence"], "", anchors)}</div>',
    ]
    if "==!" in data["final"]:
        meta_items.append(
            f'<div class="meta-item" style="grid-column:1 / -1"><strong>批驳图例：</strong>'
            f'<span class="crit-hl">深红加粗片段</span> 为末轮双盲评审击中的原观点或核心漏洞</div>'
        )

    archive_parts = ['<section class="archive" id="sec-archive" aria-label="辩论档案">'
                     '<h2>辩论原始档案与身份还原</h2>']
    for heading, items in groups:
        archive_parts.append(f'<details class="archive-details"><summary>{heading}（{len(items)} 份）</summary>'
                             f'<div class="archive-inner">')
        for label, path, body in items:
            archive_parts.append(
                f'<details id="{anchors[path]}"><summary>{escape(label)}</summary>'
                f'<p class="source">{escape(path)}</p>'
                f'{html_body(body, path, anchors, archive_section=True, clean_latex=True)}</details>'
            )
        archive_parts.append("</div></details>")
    archive_parts.extend((
        '<details class="archive-details"><summary>身份还原、评审分派与工件演进索引</summary><div class="archive-inner">',
        "<h4>席位身份还原</h4>", metadata_table(IDENTITIES, data["identity"]),
        "<h4>盲审分派记录</h4>", metadata_table(ASSIGNMENTS, data["assignments"]),
        "<h4>交锋与回应统计</h4>", metadata_table(STATS, data["stats"]),
        *(("<h4>实证运行治理与算力审计汇总</h4>", metadata_table(EMPIRICAL_RUNS, data["empirical_runs"]))
          if data.get("empirical_runs") else ()),
        "<h4>核心工件登记路径</h4>", metadata_table(EVOLUTION, data["evolution"]),
        "</div></details></section>",
    ))

    script = """<script>
function revealSource(){
  const id = location.hash.slice(1);
  if(!id) return;
  const node = document.getElementById(id);
  if(!node) return;
  for(let item=node; item; item=item.parentElement){
    if(item.tagName==="DETAILS") item.open=true;
  }
  node.scrollIntoView({block:"start"});
}
addEventListener("hashchange", revealSource);
addEventListener("DOMContentLoaded", () => {
  revealSource();
  const links = Array.from(document.querySelectorAll(".toc a"));
  const sections = links.map(a => document.getElementById(a.getAttribute("href").slice(1))).filter(Boolean);
  if(!sections.length) return;
  const obs = new IntersectionObserver(entries => {
    for(const e of entries){
      if(e.isIntersecting){
        links.forEach(a => a.classList.toggle("active", a.getAttribute("href") === "#" + e.target.id));
      }
    }
  }, {rootMargin:"-10% 0px -75% 0px"});
  sections.forEach(s => obs.observe(s));
});
</script>"""

    html_doc = "\n".join([
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        f'<title>{escape(data["title"])}</title>',
        f"<style>{CSS}</style></head><body>",
        '<div class="layout">',
        '<aside class="sidebar"><div class="sidebar-title">报告目录导航</div>',
        f'<nav class="toc">{toc_links}</nav>',
        '<button class="print-btn" onclick="window.print()">打印 / 导出 PDF</button></aside>',
        '<main class="main">',
        '<header class="hero">',
        '<div class="hero-kicker">COAGENTS DEEP RESEARCH REPORT · 多模型双盲对抗深度研报</div>',
        f'<h1>{escape(data["title"])}</h1>',
        f'<p class="hero-sub">{html_inline(subtitle, "final/final.md", anchors, strip_code_ticks=True)}</p>',
        "</header>",
        f'<div class="meta-bar">{"".join(meta_items)}</div>',
        f'<article class="content">{article_html}',
        "\n".join(archive_parts),
        "</article></main></div>",
        script,
        "</body></html>",
    ])
    return html_doc.encode("utf-8")


def render_docx(data):
    from docx import Document
    from docx.enum.section import WD_ORIENT, WD_SECTION
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    from docx.oxml import OxmlElement, parse_xml
    from docx.oxml.ns import nsdecls, qn
    from docx.shared import Mm, Pt, RGBColor
    from docx.text.run import Run

    TEAL = "0F4C5C"
    HAZE = "335C67"
    AMBER = "E09F3E"
    AMBER_DARK = "B45309"
    RED = "C62828"
    INK = "1E293B"
    MUTED = "64748B"

    doc = Document()
    doc.core_properties.title = data["title"]
    doc.core_properties.author = "CoAgents"

    def configure_portrait(sec):
        sec.orientation = WD_ORIENT.PORTRAIT
        sec.page_width, sec.page_height = Mm(210), Mm(297)
        sec.top_margin = sec.bottom_margin = Mm(20)
        sec.left_margin = sec.right_margin = Mm(20)

    def configure_landscape(sec):
        sec.orientation = WD_ORIENT.LANDSCAPE
        sec.page_width, sec.page_height = Mm(297), Mm(210)
        sec.top_margin = sec.bottom_margin = Mm(16)
        sec.left_margin = sec.right_margin = Mm(18)

    def setup_header_footer(sec, first_page_blank=False):
        sec.different_first_page_header_footer = first_page_blank
        hdr = sec.header
        hdr.is_linked_to_previous = False
        hp = hdr.paragraphs[0]
        hp.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        hrun = hp.add_run(data["title"])
        hrun.font.name = "Microsoft YaHei"
        hrun._element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), "微软雅黑")
        hrun.font.size = Pt(8.5)
        hrun.font.color.rgb = RGBColor.from_string(MUTED)

        ftr = sec.footer
        ftr.is_linked_to_previous = False
        fp = ftr.paragraphs[0]
        fp.alignment = WD_ALIGN_PARAGRAPH.CENTER

        def add_field(field_name):
            fld_begin = OxmlElement("w:fldChar")
            fld_begin.set(qn("w:fldCharType"), "begin")
            instr = OxmlElement("w:instrText")
            instr.set(qn("xml:space"), "preserve")
            instr.text = f" {field_name} "
            fld_sep = OxmlElement("w:fldChar")
            fld_sep.set(qn("w:fldCharType"), "separate")
            fld_end = OxmlElement("w:fldChar")
            fld_end.set(qn("w:fldCharType"), "end")
            r = fp.add_run()
            r.font.size = Pt(8.5)
            r.font.color.rgb = RGBColor.from_string(MUTED)
            r._r.append(fld_begin)
            r._r.append(instr)
            r._r.append(fld_sep)
            r._r.append(fld_end)

        for piece in ("CoAgents 深度研报  ｜  第 ", "PAGE", " 页 / 共 ", "NUMPAGES", " 页"):
            if piece in {"PAGE", "NUMPAGES"}:
                add_field(piece)
            else:
                r = fp.add_run(piece)
                r.font.name = "Microsoft YaHei"
                r._element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), "微软雅黑")
                r.font.size = Pt(8.5)
                r.font.color.rgb = RGBColor.from_string(MUTED)

    first_sec = doc.sections[0]
    configure_portrait(first_sec)
    setup_header_footer(first_sec, first_page_blank=True)

    # Typography setup (10.5 pt Microsoft YaHei, 1.35x line spacing)
    for name in ("Normal", "Title", "Subtitle", "Quote", "List Bullet", "List Number",
                 *(f"Heading {idx}" for idx in range(1, 7))):
        style = doc.styles[name]
        style.font.name = "Microsoft YaHei"
        style.element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), "微软雅黑")
    normal = doc.styles["Normal"]
    normal.font.size = Pt(10.5)
    normal.font.color.rgb = RGBColor.from_string(INK)
    normal.paragraph_format.line_spacing = 1.35
    normal.paragraph_format.space_after = Pt(6)

    for level in range(1, 7):
        hstyle = doc.styles[f"Heading {level}"]
        hstyle.font.size = Pt(15 if level == 1 else 12.5 if level == 2 else 11)
        hstyle.font.bold = True
        hstyle.font.color.rgb = RGBColor.from_string(TEAL if level == 1 else HAZE)
        hstyle.paragraph_format.space_before = Pt(14 if level == 1 else 10)
        hstyle.paragraph_format.space_after = Pt(5 if level == 1 else 4)
        hstyle.paragraph_format.keep_with_next = True

    def set_cell_shading(cell, fill_hex):
        shd = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{fill_hex}"/>')
        cell._tc.get_or_add_tcPr().append(shd)

    def set_cell_margins(cell, top=100, bottom=100, left=140, right=140):
        tcPr = cell._tc.get_or_add_tcPr()
        tcMar = OxmlElement("w:tcMar")
        for side, val in (("top", top), ("bottom", bottom), ("left", left), ("right", right)):
            node = OxmlElement(f"w:{side}")
            node.set(qn("w:w"), str(val))
            node.set(qn("w:type"), "dxa")
            tcMar.append(node)
        tcPr.append(tcMar)

    def set_cell_borders(cell, **borders):
        tcPr = cell._tc.get_or_add_tcPr()
        tcBorders = OxmlElement("w:tcBorders")
        for side, spec in borders.items():
            b = OxmlElement(f"w:{side}")
            b.set(qn("w:val"), spec.get("val", "single"))
            if "sz" in spec:
                b.set(qn("w:sz"), str(spec["sz"]))
            if "color" in spec:
                b.set(qn("w:color"), spec["color"])
            tcBorders.append(b)
        tcPr.append(tcBorders)

    def set_table_borders(table, color="CBD5E1", sz="4"):
        tblPr = table._tbl.tblPr
        borders = parse_xml(
            f'<w:tblBorders {nsdecls("w")}>'
            f'<w:top w:val="single" w:sz="{sz}" w:color="{color}"/>'
            f'<w:bottom w:val="single" w:sz="{sz}" w:color="{color}"/>'
            f'<w:insideH w:val="single" w:sz="{sz}" w:color="{color}"/>'
            f'<w:left w:val="none"/><w:right w:val="none"/><w:insideV w:val="single" w:sz="{sz}" w:color="E2E8F0"/>'
            f"</w:tblBorders>"
        )
        tblPr.append(borders)

    indexed = {row[3] for row in data["evolution"]}
    referenced = {row[1] for row in data["references"]}

    def add_inline(paragraph, text, *, default_color=None, default_size=None,
                   force_bold=False, force_italic=False, clean_latex=True, strip_ticks=False):
        chunks = re.split(r"<br\s*/?>", str(text), flags=re.I)
        for c_idx, chunk in enumerate(chunks):
            if c_idx > 0:
                paragraph.add_run().add_break()
            for kind, value in inline_parts(chunk, clean_latex=clean_latex):
                if kind == "math":
                    run = paragraph.add_run(clean_latex_expr(value, html_mode=False))
                    run.font.name = "Cambria"
                    if default_size:
                        run.font.size = default_size
                    if default_color:
                        run.font.color.rgb = default_color
                    if force_bold:
                        run.bold = True
                    if force_italic:
                        run.italic = True
                    continue
                if kind == "strong":
                    add_inline(
                        paragraph, value,
                        default_color=default_color, default_size=default_size,
                        force_bold=True, force_italic=force_italic,
                        clean_latex=clean_latex, strip_ticks=strip_ticks,
                    )
                    continue
                if kind == "criticized":
                    add_inline(
                        paragraph, value,
                        default_color=RGBColor.from_string(RED), default_size=default_size,
                        force_bold=True, force_italic=force_italic,
                        clean_latex=clean_latex, strip_ticks=strip_ticks,
                    )
                    continue
                if kind == "italic":
                    add_inline(
                        paragraph, value,
                        default_color=default_color, default_size=default_size,
                        force_bold=force_bold, force_italic=True,
                        clean_latex=clean_latex, strip_ticks=strip_ticks,
                    )
                    continue
                if kind == "link":
                    label, raw = value
                    clean_label = strip_heading_markup(label)
                    href = link_target(raw, "final/final.md", {})
                    if href and not href.startswith("#"):
                        element = OxmlElement("w:hyperlink")
                        element.set(qn("r:id"), paragraph.part.relate_to(href, RT.HYPERLINK, is_external=True))
                        run = Run(OxmlElement("w:r"), paragraph)
                        run.text = clean_label
                        run.font.name = "Microsoft YaHei"
                        run._element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), "微软雅黑")
                        run.font.color.rgb = RGBColor.from_string(TEAL)
                        run.underline = True
                        if force_bold:
                            run.bold = True
                        if force_italic:
                            run.italic = True
                        if default_size:
                            run.font.size = default_size
                        element.append(run._element)
                        paragraph._p.append(element)
                    else:
                        path = local_reference(raw, "final/final.md")
                        suffix = "（见附录修订索引）" if path in indexed else ("（见附录执行记录）" if path in referenced else "")
                        run = paragraph.add_run(clean_label + suffix)
                        run.font.name = "Microsoft YaHei"
                        run._element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), "微软雅黑")
                        if force_bold:
                            run.bold = True
                        if force_italic:
                            run.italic = True
                        if default_size:
                            run.font.size = default_size
                        if default_color:
                            run.font.color.rgb = default_color
                    continue
                if kind == "code":
                    inner = value.replace(STAR_TOKEN, "*").strip("`")
                    if re.fullmatch(TAG_PATTERN, inner):
                        add_inline(
                            paragraph, inner,
                            default_color=default_color, default_size=default_size,
                            force_bold=force_bold, force_italic=force_italic,
                            clean_latex=clean_latex, strip_ticks=True,
                        )
                        continue
                    run = paragraph.add_run(inner)
                    run.font.name = "Microsoft YaHei" if strip_ticks else "Consolas"
                    run._element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), "微软雅黑")
                    if default_size:
                        run.font.size = default_size
                    if default_color:
                        run.font.color.rgb = default_color
                    elif not strip_ticks:
                        run.font.color.rgb = RGBColor.from_string(HAZE)
                    if force_bold:
                        run.bold = True
                    if force_italic:
                        run.italic = True
                    continue
                display = value.replace(STAR_TOKEN, "*")
                run = paragraph.add_run(display)
                run.font.name = "Microsoft YaHei"
                run._element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), "微软雅黑")
                if default_size:
                    run.font.size = default_size
                if default_color:
                    run.font.color.rgb = default_color
                if force_bold:
                    run.bold = True
                if force_italic:
                    run.italic = True
                if kind == "tag":
                    run.bold = True
                    badge_fill = None
                    if display.startswith("[已核实"):
                        run.font.color.rgb = RGBColor.from_string("166534")
                        badge_fill = "E6F4EE"
                    elif display.startswith("[实证日志"):
                        run.font.color.rgb = RGBColor.from_string("047857")
                        badge_fill = "ECFDF5"
                    elif display.startswith("[代码核验"):
                        run.font.color.rgb = RGBColor.from_string("0369A1")
                        badge_fill = "E0F2FE"
                    elif display.startswith("[实验失败"):
                        run.font.color.rgb = RGBColor.from_string("B91C1C")
                        badge_fill = "FEF2F2"
                    elif display.startswith("[预制凭证"):
                        run.font.color.rgb = RGBColor.from_string("0F5F6E")
                        badge_fill = "E6F4F6"
                    elif display.startswith("[自主检索"):
                        run.font.color.rgb = RGBColor.from_string("1D4ED8")
                        badge_fill = "EFF6FF"
                    elif display.startswith("[工具验算"):
                        run.font.color.rgb = RGBColor.from_string("6D28D9")
                        badge_fill = "F5F3FF"
                    elif display in {"[典型情景推演]", "[示意算例]"}:
                        run.font.color.rgb = RGBColor.from_string(AMBER_DARK)
                        badge_fill = "FEF3C7"
                    else:
                        run.font.color.rgb = RGBColor.from_string(MUTED)
                        badge_fill = "F1F5F9"
                    if badge_fill:
                        rPr = run._element.get_or_add_rPr()
                        rPr.append(parse_xml(f'<w:shd {nsdecls("w")} w:val="clear" w:color="auto" w:fill="{badge_fill}"/>'))
                    if not default_size:
                        run.font.size = Pt(9.2)

    def add_callout_card(ctype, raw_inner):
        styles = {
            "KEY": ("E6F2F5", TEAL, "核心结论"),
            "CASE": ("F3F7F9", HAZE, "案例与推演"),
            "WARN": ("FEF8EC", AMBER_DARK, "风险红线"),
            "CRITIQUE": ("FDF2F2", RED, None),
            "QUOTE": ("F8FAFC", MUTED, None),
        }
        bg, border_hex, badge = styles.get(ctype, styles["QUOTE"])
        tbl = doc.add_table(rows=1, cols=1)
        tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
        tbl.autofit = False
        usable_mm = 170
        tbl.columns[0].width = Mm(usable_mm)
        cell = tbl.cell(0, 0)
        cell.width = Mm(usable_mm)
        row_props = tbl.rows[0]._tr.get_or_add_trPr()
        row_props.append(OxmlElement("w:cantSplit"))
        set_cell_shading(cell, bg)
        set_cell_margins(cell, top=130, bottom=130, left=200, right=180)
        set_cell_borders(
            cell,
            left={"val": "single", "sz": 24, "color": border_hex},
            top={"val": "single", "sz": 4, "color": "DDE6EA"},
            right={"val": "single", "sz": 4, "color": "DDE6EA"},
            bottom={"val": "single", "sz": 4, "color": "DDE6EA"},
        )
        p_idx = 0

        def next_p():
            nonlocal p_idx
            p = cell.paragraphs[0] if p_idx == 0 else cell.add_paragraph()
            p_idx += 1
            p.paragraph_format.line_spacing = 1.32
            p.paragraph_format.space_before = Pt(2)
            p.paragraph_format.space_after = Pt(4)
            return p

        if badge:
            bp = next_p()
            r = bp.add_run(f"【{badge}】")
            r.bold = True
            r.font.size = Pt(9.5)
            r.font.color.rgb = RGBColor.from_string(border_hex)

        def add_card_list(listing, depth=0):
            ordered, items = listing
            for marker, item_text, children in items:
                lp = next_p()
                lp.paragraph_format.left_indent = Mm(4.5 + 4.0 * depth)
                lp.paragraph_format.first_line_indent = Mm(-3.5)
                lp.add_run(f"{marker if ordered else '•'} ").font.size = Pt(9.8)
                add_inline(lp, item_text, default_size=Pt(9.8))
                for child in children:
                    add_card_list(child, depth + 1)

        first_para = True
        for bkind, bval in blocks(raw_inner):
            if bkind == "heading":
                _, htxt = bval
                hp = next_p()
                add_inline(hp, strip_heading_markup(htxt),
                           default_color=RGBColor.from_string(border_hex),
                           default_size=Pt(10.5), force_bold=True, strip_ticks=True)
            elif bkind == "list":
                add_card_list(bval)
            elif bkind == "math_block":
                mp = next_p()
                r = mp.add_run(clean_latex_expr(bval, html_mode=False))
                r.font.name = "Cambria"
                r.font.size = Pt(9.6)
            elif bkind == "paragraph":
                pp = next_p()
                if ctype == "CRITIQUE" and first_para:
                    add_inline(pp, bval, default_color=RGBColor.from_string(RED),
                               default_size=Pt(10), force_bold=True)
                else:
                    add_inline(pp, bval, default_size=Pt(9.8))
                first_para = False
            else:
                pp = next_p()
                add_inline(pp, str(bval), default_size=Pt(9.8))
        spacer = doc.add_paragraph()
        spacer.paragraph_format.space_before = Pt(0)
        spacer.paragraph_format.space_after = Pt(4)

    def add_styled_table(header, rows, column_mm=None, auto_landscape=True):
        width = max((len(row) for row in rows), default=len(header))
        ncols = max(width, len(header))
        use_landscape = bool(auto_landscape and ncols >= 6 and column_mm is None)
        if use_landscape:
            lsec = doc.add_section(WD_SECTION.NEW_PAGE)
            configure_landscape(lsec)
            setup_header_footer(lsec, first_page_blank=False)
            total_mm = 261.0
        else:
            total_mm = 170.0

        # Compute proportional widths if not explicitly provided
        if column_mm is None:
            scores = []
            for col in range(ncols):
                col_texts = [header[col] if col < len(header) else ""]
                col_texts.extend(row[col] if col < len(row) else "" for row in rows[:20])
                avg_len = sum(len(strip_heading_markup(t)) for t in col_texts) / max(1, len(col_texts))
                scores.append(max(8.0, min(60.0, avg_len + 4.0)))
            total_score = sum(scores)
            column_mm = [max(16.0, total_mm * (s / total_score)) for s in scores]
            scale = total_mm / sum(column_mm)
            column_mm = [w * scale for w in column_mm]

        table = doc.add_table(rows=0, cols=ncols)
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        table.autofit = False
        set_table_borders(table)
        for col_obj, size in zip(table.columns, column_mm):
            col_obj.width = Mm(size)

        for r_idx, values in enumerate([header, *rows]):
            row = table.add_row()
            trPr = row._tr.get_or_add_trPr()
            trPr.append(OxmlElement("w:cantSplit"))
            if r_idx == 0:
                trPr.append(OxmlElement("w:tblHeader"))
            padded = list(values) + [""] * (ncols - len(values))
            is_total = r_idx > 0 and bool(re.search(r"合计|总账|总计", str(padded[0])))
            for c_idx, (cell, value) in enumerate(zip(row.cells, padded)):
                cell.width = Mm(column_mm[c_idx])
                set_cell_margins(cell, top=80, bottom=80, left=100, right=100)
                if r_idx == 0:
                    set_cell_shading(cell, TEAL)
                    set_cell_borders(cell, bottom={"val": "single", "sz": 12, "color": AMBER})
                elif is_total:
                    set_cell_shading(cell, "E6F2F5")
                elif r_idx % 2 == 0:
                    set_cell_shading(cell, "F8FAFC")
                p = cell.paragraphs[0]
                p.paragraph_format.space_before = Pt(1)
                p.paragraph_format.space_after = Pt(2)
                p.paragraph_format.line_spacing = 1.22
                add_inline(
                    p, value,
                    default_color=RGBColor(255, 255, 255) if r_idx == 0 else RGBColor.from_string(INK),
                    default_size=Pt(8.8 if ncols >= 6 else 9.2),
                    force_bold=(r_idx == 0 or is_total),
                )
        sp = doc.add_paragraph()
        sp.paragraph_format.space_after = Pt(4)
        if use_landscape:
            psec = doc.add_section(WD_SECTION.NEW_PAGE)
            configure_portrait(psec)
            setup_header_footer(psec, first_page_blank=False)

    def add_list(listing, depth=0):
        ordered, items = listing
        for marker, item_text, children in items:
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Mm(6 + 5 * depth)
            p.paragraph_format.first_line_indent = Mm(-4)
            p.paragraph_format.space_after = Pt(4)
            r = p.add_run(f"{marker if ordered else '•'} ")
            r.bold = True
            r.font.color.rgb = RGBColor.from_string(TEAL)
            add_inline(p, item_text)
            for child in children:
                add_list(child, depth + 1)

    def add_figure(alt_text, img_src, caption):
        img_file = resolve_image_file(data["root"], img_src)
        if not img_file:
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            r = p.add_run(f"[配图未找到：{caption or img_src}]")
            r.italic = True
            r.font.color.rgb = RGBColor.from_string(MUTED)
            return
        ip = doc.add_paragraph()
        ip.alignment = WD_ALIGN_PARAGRAPH.CENTER
        ip.paragraph_format.space_before = Pt(6)
        ip.paragraph_format.space_after = Pt(3)
        ip.paragraph_format.keep_with_next = True
        ip.add_run().add_picture(str(img_file), width=Mm(164))
        if caption:
            cp = doc.add_paragraph()
            cp.alignment = WD_ALIGN_PARAGRAPH.CENTER
            cp.paragraph_format.space_before = Pt(0)
            cp.paragraph_format.space_after = Pt(8)
            add_inline(cp, strip_heading_markup(caption),
                       default_color=RGBColor.from_string(MUTED), default_size=Pt(8.8))

    # --- Deep Sea Teal Cover Banner ---
    cover_meta, _ = extract_cover_meta(data["final"])
    subtitle = cover_meta[0] if cover_meta and cover_meta[0] else f"{data['date']} · {data['mode']}"

    hero_tbl = doc.add_table(rows=1, cols=1)
    hero_tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    hero_tbl.autofit = False
    hero_tbl.columns[0].width = Mm(170)
    hcell = hero_tbl.cell(0, 0)
    hcell.width = Mm(170)
    set_cell_shading(hcell, TEAL)
    set_cell_margins(hcell, top=220, bottom=200, left=240, right=240)
    set_cell_borders(hcell, bottom={"val": "single", "sz": 24, "color": AMBER})

    kp = hcell.paragraphs[0]
    kp.paragraph_format.space_after = Pt(4)
    kr = kp.add_run("COAGENTS DEEP RESEARCH REPORT  ·  多模型双盲对抗深度研报")
    kr.bold = True
    kr.font.size = Pt(8.8)
    kr.font.color.rgb = RGBColor.from_string("F6D08A")

    tp = hcell.add_paragraph()
    tp.paragraph_format.space_after = Pt(6)
    tp.paragraph_format.line_spacing = 1.22
    tr = tp.add_run(data["title"])
    tr.bold = True
    tr.font.size = Pt(20)
    tr.font.color.rgb = RGBColor(255, 255, 255)

    subp = hcell.add_paragraph()
    subp.paragraph_format.space_after = Pt(0)
    add_inline(subp, subtitle, default_color=RGBColor.from_string("DCEEF2"),
               default_size=Pt(10.2), strip_ticks=True)

    # --- Metadata Strip Table ---
    meta_tbl = doc.add_table(rows=2, cols=2)
    meta_tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    meta_tbl.autofit = False
    for col_obj in meta_tbl.columns:
        col_obj.width = Mm(85)
    meta_cells = [
        (0, 0, "成文日期与模式：", f"{data['date']} · {data['mode']}"),
        (0, 1, "参辩模型：", data["models_summary"]),
        (1, 0, "交锋统计：", data["summary"]),
        (1, 1, "证据底座：", data["evidence"]),
    ]
    for r_i, c_i, k_txt, v_txt in meta_cells:
        cell = meta_tbl.cell(r_i, c_i)
        cell.width = Mm(85)
        set_cell_shading(cell, "F4F8FA")
        set_cell_margins(cell, top=80, bottom=80, left=120, right=120)
        set_cell_borders(cell, bottom={"val": "single", "sz": 4, "color": "CBD5E1"})
        mp = cell.paragraphs[0]
        mp.paragraph_format.space_after = Pt(2)
        mp.paragraph_format.line_spacing = 1.25
        kr2 = mp.add_run(k_txt)
        kr2.bold = True
        kr2.font.size = Pt(8.8)
        kr2.font.color.rgb = RGBColor.from_string(TEAL)
        add_inline(mp, v_txt, default_size=Pt(8.8))

    if "==!" in data["final"]:
        lp = doc.add_paragraph()
        lp.paragraph_format.space_before = Pt(6)
        lp.paragraph_format.space_after = Pt(8)
        r_tag = lp.add_run("批驳图例：")
        r_tag.bold = True
        r_tag.font.size = Pt(9.2)
        r_tag.font.color.rgb = RGBColor.from_string(TEAL)
        r_hl = lp.add_run("深红加粗片段")
        r_hl.bold = True
        r_hl.font.size = Pt(9.2)
        r_hl.font.color.rgb = RGBColor.from_string(RED)
        r_rest = lp.add_run(" 为末轮双盲交叉评审中被其他模型击中的原观点或核心漏洞。")
        r_rest.font.size = Pt(9.2)
        r_rest.font.color.rgb = RGBColor.from_string(MUTED)

    # --- Main Body ---
    for index, (kind, value) in enumerate(blocks(data["final"], skip_cover_quote=True)):
        if kind == "heading":
            level, htext = value
            if index == 0 and level == 1:
                continue
            h_para = doc.add_heading(level=max(1, min(4, level - 1)))
            add_inline(h_para, strip_heading_markup(htext), strip_ticks=True)
        elif kind == "image":
            add_figure(*value)
        elif kind == "table":
            add_styled_table(*value)
        elif kind == "list":
            add_list(value)
        elif kind == "callout":
            add_callout_card(*value)
        elif kind == "quote":
            add_callout_card("QUOTE", value)
        elif kind == "math_block":
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Mm(6)
            r = p.add_run(clean_latex_expr(value, html_mode=False))
            r.font.name = "Cambria"
            r.font.size = Pt(10)
        elif kind == "code":
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Mm(4)
            r = p.add_run(value)
            r.font.name = "Consolas"
            r.font.size = Pt(9)
        elif kind != "rule":
            add_inline(doc.add_paragraph(), value)

    # --- Appendix Tables ---
    doc.add_heading("附录　参战阵容、交锋统计与完整归档索引", level=1)
    add_styled_table(ROSTER, data["roster"], auto_landscape=False)
    add_styled_table(STATS, data["stats"], auto_landscape=False)
    if data.get("empirical_runs"):
        doc.add_heading("实证运行治理与算力审计汇总", level=2)
        add_styled_table(EMPIRICAL_RUNS, data["empirical_runs"], auto_landscape=True)
    doc.add_heading("核心修订演进索引（本地登记路径）", level=2)
    add_styled_table(EVOLUTION, data["evolution"], column_mm=(28, 13, 23, 106), auto_landscape=False)
    if data["references"]:
        doc.add_heading("执行记录索引", level=2)
        add_styled_table(("记录", "归档路径"), data["references"], column_mm=(45, 125), auto_landscape=False)

    output = BytesIO()
    doc.save(output)
    return output.getvalue()


def save_output(path, render, *, force=False):
    existed = path.exists()
    if force or not existed:
        try:
            publish(path, render(), replace=force)
            return "overwritten" if (force and existed) else "created"
        except FileExistsError:
            pass
    return "preserved_existing"


def export(root, state, *, force=False):
    data = archive(root, state)
    html_path = inside(root, "final/final.html")
    word_path = inside(root, "final/final.docx")
    results = {
        "html": str(html_path),
        "html_status": save_output(html_path, lambda: render_html(data), force=force),
    }
    try:
        results["docx_status"] = save_output(word_path, lambda: render_docx(data), force=force)
        results["docx"] = str(word_path)
    except ImportError:
        results["docx_status"] = "dependency_missing"
        results["notice"] = "Word 导出需要 python-docx（已优雅降级仅导出 HTML）。安装后可重跑：python -m pip install python-docx"
    except OSError as exc:
        results["docx_status"] = "write_error"
        results["docx"] = str(word_path)
        results["notice"] = f"Word 文件写入失败（可能正被占用）：{exc}"
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("debate", type=Path)
    parser.add_argument("--force", action="store_true",
                        help="overwrite existing final.html/final.docx (use after archive_v1 backup)")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    try:
        root = debate_root(args.debate)
        result = export(root, read_json(inside(root, "state.json")), force=args.force)
    except (OSError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    emit(result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
