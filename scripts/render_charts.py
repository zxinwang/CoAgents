"""Generate 300 DPI consulting-grade charts for CoAgents final reports.

Core debate workflows never depend on matplotlib. When matplotlib is unavailable
or cannot be imported, this script degrades gracefully (exit 0) and prints a
structured notice so HTML/Markdown export proceeds uninterrupted.
"""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import sys
import textwrap
import warnings

sys.dont_write_bytecode = True
from workspace import (RESPONSE_HEADING, REVIEW_HEADING, debate_root, emit,
                       inside, read_json, require)

# Verified modern consulting palette (matching CoAgents research report theme)
PALETTE = {
    "teal": "#0F4C5C",
    "teal_dark": "#0A3743",
    "teal_light": "#E6F2F5",
    "haze": "#335C67",
    "haze_light": "#EFF5F7",
    "amber": "#E09F3E",
    "amber_dark": "#B45309",
    "amber_light": "#FEF8EC",
    "red": "#C62828",
    "red_light": "#FDF2F2",
    "green": "#1B7A57",
    "green_light": "#E8F5EE",
    "slate": "#64748B",
    "slate_light": "#F1F5F9",
    "bg": "#F8FAFC",
    "white": "#FFFFFF",
    "ink": "#1E293B",
    "muted": "#475569",
    "border": "#CBD5E1",
    "grid": "#E2E8F0",
}

STANCES = ("接受", "部分接受", "拒绝", "需实验验证")
STANCE_LABELS = {
    "接受": "完全接受",
    "部分接受": "部分接受",
    "拒绝": "明确拒绝",
    "需实验验证": "待实验验证",
}
STANCE_COLORS = {
    "接受": PALETTE["teal"],
    "部分接受": PALETTE["amber"],
    "拒绝": PALETTE["red"],
    "需实验验证": PALETTE["slate"],
}
STANCE_TINTS = {
    "接受": PALETTE["teal_light"],
    "部分接受": PALETTE["amber_light"],
    "拒绝": PALETTE["red_light"],
    "需实验验证": PALETTE["slate_light"],
}


def resolve_color(name_or_hex, default=PALETTE["teal"]):
    if not name_or_hex:
        return default
    return PALETTE.get(str(name_or_hex).lower(), str(name_or_hex))


_WIN_DLL_HANDLES = []


def _prepare_windows_dll_dirs():
    """Add Conda's Library/bin alongside sys.executable on Windows without hardcoding paths."""
    if os.name == "nt" and hasattr(os, "add_dll_directory"):
        lib_bin = Path(sys.executable).resolve().parent / "Library" / "bin"
        if lib_bin.is_dir():
            try:
                _WIN_DLL_HANDLES.append(os.add_dll_directory(str(lib_bin)))
            except OSError:
                pass


def setup_matplotlib():
    """Import matplotlib lazily with non-interactive Agg backend and CJK fonts."""
    _prepare_windows_dll_dirs()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager

    # Register common system CJK fonts on Windows / Linux / macOS so text never garbles.
    font_files = []
    if os.name == "nt":
        win_fonts = Path(os.getenv("WINDIR", r"C:\Windows")) / "Fonts"
        for fname in ("msyh.ttc", "msyhbd.ttc", "simhei.ttf", "simsun.ttc", "NotoSansSC-Regular.otf"):
            candidate = win_fonts / fname
            if candidate.is_file():
                font_files.append(candidate)
    else:
        for base in (Path("/usr/share/fonts"), Path("/System/Library/Fonts"),
                     Path.home() / ".local/share/fonts", Path.home() / "Library/Fonts"):
            if not base.is_dir():
                continue
            for pattern in ("*NotoSansCJK*", "*SourceHanSans*", "*PingFang*", "*WenQuanYi*", "*SimHei*"):
                font_files.extend(list(base.rglob(pattern))[:2])

    for fpath in font_files:
        try:
            font_manager.fontManager.addfont(str(fpath))
        except Exception:
            continue

    preferred = [
        "Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC", "Noto Sans SC",
        "Source Han Sans SC", "SimHei", "WenQuanYi Micro Hei", "DejaVu Sans",
    ]
    available = {f.name for f in font_manager.fontManager.ttflist}
    chosen = [name for name in preferred if name in available] or ["DejaVu Sans"]

    plt.rcParams.update({
        "font.family": "sans-serif",
        "font.sans-serif": chosen,
        "axes.unicode_minus": False,
        "figure.dpi": 300,
        "savefig.dpi": 300,
        "figure.facecolor": PALETTE["white"],
        "axes.facecolor": PALETTE["bg"],
        "axes.edgecolor": PALETTE["border"],
        "text.color": PALETTE["ink"],
        "axes.labelcolor": PALETTE["ink"],
        "xtick.color": PALETTE["muted"],
        "ytick.color": PALETTE["muted"],
    })
    return plt


def wrap_cjk(text, width=18, max_lines=3):
    """Wrap mixed Chinese/English strings cleanly by visual character width."""
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    if not text:
        return ""
    lines, cur, cur_w = [], [], 0.0
    for ch in text:
        w = 1.0 if ord(ch) > 127 else 0.56
        if cur_w + w > width and cur:
            lines.append("".join(cur).strip())
            cur, cur_w = [ch], w
            if len(lines) >= max_lines:
                break
        else:
            cur.append(ch)
            cur_w += w
    if cur and len(lines) < max_lines:
        lines.append("".join(cur).strip())
    elif cur and len(lines) == max_lines:
        last = lines[-1]
        if len(last) > 2:
            lines[-1] = last[:-1] + "…"
    return "\n".join(lines)


def check_text_overlaps(fig):
    """Basic bounding-box audit for clipped or heavily overlapping text annotations."""
    from matplotlib.text import Text
    warnings = []
    try:
        fig.canvas.draw()
        renderer = fig.canvas.get_renderer()
        fig_box = fig.bbox
        boxes = []
        seen_ids = set()
        for txt in fig.findobj(match=lambda artist: isinstance(artist, Text) and artist.get_visible()):
            if id(txt) in seen_ids:
                continue
            seen_ids.add(id(txt))
            content = str(txt.get_text() or "").strip()
            if not content:
                continue
            bbox = txt.get_window_extent(renderer=renderer)
            if bbox.width <= 1 or bbox.height <= 1:
                continue
            if (bbox.x0 < fig_box.x0 - 4 or bbox.x1 > fig_box.x1 + 4
                    or bbox.y0 < fig_box.y0 - 4 or bbox.y1 > fig_box.y1 + 4):
                warnings.append(f"clipped_text: {content[:24]}")
            boxes.append((content[:24], bbox))
        for i in range(len(boxes)):
            label_a, a = boxes[i]
            area_a = a.width * a.height
            for j in range(i + 1, len(boxes)):
                label_b, b = boxes[j]
                ix = max(0.0, min(a.x1, b.x1) - max(a.x0, b.x0))
                iy = max(0.0, min(a.y1, b.y1) - max(a.y0, b.y0))
                inter = ix * iy
                if inter <= 0:
                    continue
                ratio = inter / max(1.0, min(area_a, b.width * b.height))
                if ratio > 0.22:
                    warnings.append(f"overlap({ratio:.0%}): '{label_a}' vs '{label_b}'")
    except Exception:
        pass
    return warnings[:8]


def clean_model_name(raw_name, cli=None):
    """Strip redundant CLI prefixes (e.g. codebuddy/codex/agy) for clean chart labels."""
    text = re.sub(r"\s+", " ", str(raw_name or "")).strip()
    if not text:
        return ""
    if cli:
        prefix_re = re.compile(r"^" + re.escape(str(cli).strip()) + r"[\s:/_-]+", re.I)
        text = prefix_re.sub("", text).strip()
    text = re.sub(r"^(?:codebuddy|codex|agy|claude|gemini-cli|opencode)[\s:/_-]+", "", text, flags=re.I).strip()
    return text or str(raw_name).strip()


def visual_width(text):
    """Estimate visual width of a mixed CJK/ASCII string in ASCII-half-width units."""
    return sum(1.8 if ord(ch) > 127 else 1.0 for ch in str(text or ""))


def wrap_model_label(text, max_width=15, max_lines=2):
    """Wrap model identifiers on natural token boundaries (-, _, /, space), never mid-word."""
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    if not text:
        return ""
    if visual_width(text) <= max_width or max_lines <= 1:
        return text
    # Split preserving delimiters attached to the preceding chunk so hyphens stay at line end.
    tokens = [tok for tok in re.findall(r"[^\s\-_/]+[\s\-_/]*", text) if tok]
    if len(tokens) <= 1:
        return text
    lines, cur = [], ""
    for tok in tokens:
        cand = cur + tok
        if cur and visual_width(cand.rstrip()) > max_width:
            lines.append(cur.rstrip())
            cur = tok
            if len(lines) == max_lines - 1:
                continue
        else:
            cur = cand
    if cur:
        lines.append(cur.rstrip())
    # If more than max_lines, balance the overflow onto the last allowed line or wrap cleanly.
    if len(lines) > max_lines:
        lines = lines[:max_lines - 1] + ["".join(lines[max_lines - 1:])]
    return "\n".join(ln for ln in lines if ln)


def extract_critique_snippet(section_text, cid):
    """Extract a concise readable one-liner from a blind review section."""
    anchor = re.search(r"(?:\*\*|__)?锚点(?:\*\*|__)?[：:]\s*([^\n]+)", section_text)
    raw = anchor.group(1) if anchor else next((ln.strip() for ln in section_text.splitlines() if ln.strip()), "")
    raw = re.sub(r"[`*#\[\]]+", "", raw)
    raw = re.sub(r"https?://\S+", "", raw).strip(" -·•：:")
    if len(raw) > 26:
        raw = raw[:25] + "…"
    return f"{cid}: {raw}" if raw else cid


def collect_debate_stats(root, state):
    """Read real debate archive data directly from state.json & round_XX files."""
    identity = read_json(inside(root, "private/identity_map.json"))
    proposals_by_seat = {seat: alias for alias, seat in identity["proposals"].items()}
    config = state["config"]
    seats = sorted(config["participants"], key=lambda s: (proposals_by_seat.get(s, "\uffff"), s))

    seat_meta = {}
    cleaned_names = {}
    for seat in seats:
        alias = proposals_by_seat.get(seat, seat)
        binding = config.get("l2", {}).get(seat)
        cli = binding["cli"] if binding else config.get("channels", {}).get(seat, "")
        model = binding["model"] if binding else config.get("model_sources", {}).get(seat, "宿主默认模型")
        ident = identity["participants"].get(seat, {}).get("identity") or model
        cleaned_names[seat] = clean_model_name(model or ident, cli=cli)
    name_counts = Counter(cleaned_names.values())
    for seat in seats:
        alias = proposals_by_seat.get(seat, seat)
        binding = config.get("l2", {}).get(seat)
        cli = binding["cli"] if binding else config.get("channels", {}).get(seat, "")
        model = binding["model"] if binding else config.get("model_sources", {}).get(seat, "宿主默认模型")
        short_name = cleaned_names[seat]
        if name_counts[short_name] > 1:
            suffix = cli or alias.replace("_", " ")
            short_name = f"{short_name} ({suffix})"
        seat_meta[seat] = {
            "seat": seat,
            "alias": alias,
            "alias_label": alias.replace("_", " "),
            "cli": cli,
            "model": model,
            "name": short_name,
        }

    # Parse all reviews (latest round if multiple, or aggregate all rounds).
    rounds = sorted({a["round"] for a in state.get("review_assignments", {}).values()}) or [state.get("round", 1)]
    target_round = rounds[-1]

    matrix = {}
    severity_total = Counter()
    category_total = Counter()
    total_critiques = 0
    total_reviews = 0
    received_by_seat = {seat: 0 for seat in seats}

    for review_id, assign in sorted(state.get("review_assignments", {}).items()):
        if assign["round"] != target_round:
            continue
        reviewer = assign["reviewer"]
        author = assign["author"]
        author_alias = proposals_by_seat[author]
        rel = f"round_{target_round:02d}/reviews_blind/{author_alias}/{review_id}.md"
        path = inside(root, rel)
        body = path.read_text(encoding="utf-8-sig") if path.is_file() else ""
        matches = list(REVIEW_HEADING.finditer(body))
        sev_counts = Counter()
        cat_counts = Counter()
        snippets = []
        for idx, m in enumerate(matches):
            cid, cat, sev = m.group(1), m.group(2), m.group(3)
            end = matches[idx + 1].start() if idx + 1 < len(matches) else len(body)
            sev_counts[sev] += 1
            cat_counts[cat] += 1
            severity_total[sev] += 1
            category_total[cat] += 1
            snippets.append((sev, extract_critique_snippet(body[m.end():end], cid)))
        # Prioritize fatal then major snippets
        order_key = {"致命缺陷": 0, "主要问题": 1, "轻微建议": 2}
        snippets.sort(key=lambda item: order_key.get(item[0], 9))
        count = len(matches)
        total_critiques += count
        total_reviews += 1
        received_by_seat[author] = received_by_seat.get(author, 0) + count
        matrix[(reviewer, author)] = {
            "review_id": review_id,
            "short_id": review_id.replace("Review_", "R"),
            "count": count,
            "severities": dict(sev_counts),
            "categories": dict(cat_counts),
            "fatal": sev_counts.get("致命缺陷", 0) > 0,
            "snippets": [text for _, text in snippets[:3]],
        }

    # Parse responses for target_round
    stance_total = Counter()
    stance_by_seat = {seat: Counter() for seat in seats}
    for task in state.get("tasks", {}).values():
        if task.get("stage") == 3 and task.get("round") == target_round and task.get("status") == "completed":
            seat = task["participant"]
            for label in task.get("paths", []):
                rec = state["paths"].get(label, {})
                if rec.get("kind") == "response":
                    body = inside(root, rec["path"]).read_text(encoding="utf-8-sig")
                    for m in RESPONSE_HEADING.finditer(body):
                        stance = m.group(3)
                        stance_total[stance] += 1
                        stance_by_seat[seat][stance] += 1

    return {
        "round": target_round,
        "seats": seats,
        "seat_meta": seat_meta,
        "matrix": matrix,
        "total_reviews": total_reviews,
        "total_critiques": total_critiques,
        "severity_total": severity_total,
        "category_total": category_total,
        "stance_total": stance_total,
        "stance_by_seat": stance_by_seat,
        "received_by_seat": received_by_seat,
    }


def render_debate_matrix(plt, root, state, out_path, cfg=None):
    """Mandatory auto-generated chart: N×N blind cross-review matrix + stance breakdown."""
    from matplotlib.patches import FancyBboxPatch

    cfg = cfg or {}
    stats = collect_debate_stats(root, state)
    seats = stats["seats"]
    n = len(seats)
    meta = stats["seat_meta"]
    name_overrides = cfg.get("display_names") or {}
    diag_notes = cfg.get("diag_notes") or {}
    cell_notes = cfg.get("cell_notes") or {}
    defense_notes = cfg.get("defense_notes") or {}

    def seat_label(seat):
        alias = meta[seat]["alias"]
        return name_overrides.get(alias) or name_overrides.get(seat) or meta[seat]["name"]

    def fit_font_size(wrapped_text, max_chars_ref, base_size, min_size=6.8):
        longest = max((visual_width(ln) for ln in str(wrapped_text).splitlines()), default=1.0)
        if longest <= max_chars_ref:
            return base_size
        return max(min_size, round(base_size * (max_chars_ref / longest), 1))

    sev = stats["severity_total"]
    st = stats["stance_total"]
    title = cfg.get("title") or f"多模型末轮双盲交锋矩阵与 {stats['total_critiques']} 条批评立场统计（真实档案统计）"
    subtitle = cfg.get("subtitle") or (
        f"统计口径：{stats['total_reviews']} 份双盲评审 · {stats['total_critiques']} 条批评"
        f"（{sev.get('致命缺陷', 0)} 致命缺陷 / {sev.get('主要问题', 0)} 主要问题 / {sev.get('轻微建议', 0)} 轻微建议）"
        f" → 作者回应：{st.get('接受', 0)} 接受 · {st.get('部分接受', 0)} 部分接受 · "
        f"{st.get('拒绝', 0)} 拒绝 · {st.get('需实验验证', 0)} 需实验验证"
    )

    fig = plt.figure(figsize=(15.5, 8.2), dpi=300)
    fig.patch.set_facecolor(PALETTE["white"])
    fig.text(0.03, 0.945, title, fontsize=15.5, fontweight="bold", color=PALETTE["teal_dark"])
    fig.text(0.03, 0.908, subtitle, fontsize=9.8, color=PALETTE["muted"])

    # Left panel: N x N cross-review matrix (right edge at 0.500 to leave generous gap before right panel)
    ax_l_left, ax_l_width = 0.022, 0.478
    ax_l_right = ax_l_left + ax_l_width
    ax_l = fig.add_axes([ax_l_left, 0.05, ax_l_width, 0.81])
    ax_l.set_xlim(-0.018, 1.02)
    ax_l.set_ylim(-0.02, 1.02)
    ax_l.axis("off")
    ax_l.text(0.0, 0.985, "左图｜互评攻击流向与命中焦点（行：评审方 → 列：被评方案）",
              fontsize=11, fontweight="bold", color=PALETTE["teal"])

    row_label_w = 0.21
    gap = 0.016
    col_w = (1.0 - row_label_w - gap * n) / max(1, n)
    header_h = 0.115
    top_y = 0.93
    grid_h = 0.785
    row_h = (grid_h - gap * (n - 1)) / max(1, n)

    # Column headers
    for c_idx, author in enumerate(seats):
        x0 = row_label_w + gap + c_idx * (col_w + gap)
        y0 = top_y - header_h
        box_h = header_h - 0.012
        box = FancyBboxPatch((x0, y0), col_w, box_h,
                             boxstyle="round,pad=0.008,rounding_size=0.015",
                             facecolor=PALETTE["teal_light"], edgecolor=PALETTE["teal"], linewidth=1.2)
        ax_l.add_patch(box)
        col_wrapped = wrap_model_label(seat_label(author), max_width=15, max_lines=2)
        col_fs = fit_font_size(col_wrapped, max_chars_ref=16, base_size=8.7, min_size=7.0)
        ax_l.text(x0 + col_w / 2, y0 + box_h * 0.78, "被评方案",
                  ha="center", va="center", fontsize=7.6, color=PALETTE["haze"])
        ax_l.text(x0 + col_w / 2, y0 + box_h * 0.36, col_wrapped,
                  ha="center", va="center", fontsize=col_fs, fontweight="bold",
                  color=PALETTE["teal_dark"], linespacing=1.18)

    # Rows
    for r_idx, reviewer in enumerate(seats):
        y0 = top_y - header_h - 0.015 - (r_idx + 1) * row_h - r_idx * gap + gap
        # Row header
        rbox = FancyBboxPatch((0.0, y0), row_label_w, row_h,
                              boxstyle="round,pad=0.006,rounding_size=0.015",
                              facecolor=PALETTE["slate_light"], edgecolor=PALETTE["border"], linewidth=0.9)
        ax_l.add_patch(rbox)
        row_wrapped = wrap_model_label(seat_label(reviewer), max_width=14, max_lines=2)
        row_fs = fit_font_size(row_wrapped, max_chars_ref=14, base_size=8.7, min_size=7.0)
        ax_l.text(row_label_w / 2, y0 + row_h * 0.68, "评审方", ha="center", va="center",
                  fontsize=8.0, color=PALETTE["muted"])
        ax_l.text(row_label_w / 2, y0 + row_h * 0.42, row_wrapped,
                  ha="center", va="center", fontsize=row_fs, fontweight="bold",
                  color=PALETTE["ink"], linespacing=1.22)

        for c_idx, author in enumerate(seats):
            x0 = row_label_w + gap + c_idx * (col_w + gap)
            if reviewer == author:
                cbox = FancyBboxPatch((x0, y0), col_w, row_h,
                                      boxstyle="round,pad=0.006,rounding_size=0.015",
                                      facecolor="#F1F5F9", edgecolor="#CBD5E1", linewidth=1.0)
                ax_l.add_patch(cbox)
                ax_l.text(x0 + col_w / 2, y0 + row_h * 0.82, "自省与修订主线",
                          ha="center", va="center", fontsize=8.5, fontweight="bold", color=PALETTE["haze"])
                ax_l.plot([x0 + 0.015, x0 + col_w - 0.015], [y0 + row_h * 0.71, y0 + row_h * 0.71],
                          color=PALETTE["border"], linewidth=0.8)
                alias = meta[author]["alias"]
                st_seat = stats["stance_by_seat"][author]
                default_diag = (
                    f"共收 {stats['received_by_seat'][author]} 条批评\n"
                    f"接受 {st_seat.get('接受', 0)} · 部分 {st_seat.get('部分接受', 0)}\n"
                    f"拒绝 {st_seat.get('拒绝', 0)} · 待验 {st_seat.get('需实验验证', 0)}"
                )
                note = diag_notes.get(alias) or diag_notes.get(author) or default_diag
                ax_l.text(x0 + col_w / 2, y0 + row_h * 0.38, note,
                          ha="center", va="center", fontsize=8.0, color=PALETTE["ink"], linespacing=1.45)
            else:
                cell = stats["matrix"].get((reviewer, author))
                if not cell:
                    cbox = FancyBboxPatch((x0, y0), col_w, row_h,
                                          boxstyle="round,pad=0.006,rounding_size=0.015",
                                          facecolor=PALETTE["white"], edgecolor=PALETTE["grid"], linewidth=0.9)
                    ax_l.add_patch(cbox)
                    ax_l.text(x0 + col_w / 2, y0 + row_h / 2, "未指派",
                              ha="center", va="center", fontsize=8.2, color=PALETTE["muted"])
                    continue
                is_fatal = cell["fatal"]
                fc = PALETTE["red_light"] if is_fatal else PALETTE["amber_light"]
                ec = PALETTE["red"] if is_fatal else PALETTE["amber"]
                lw = 1.9 if is_fatal else 1.2
                cbox = FancyBboxPatch((x0, y0), col_w, row_h,
                                      boxstyle="round,pad=0.006,rounding_size=0.015",
                                      facecolor=fc, edgecolor=ec, linewidth=lw)
                ax_l.add_patch(cbox)
                sevs = cell["severities"]
                parts = []
                if sevs.get("致命缺陷"):
                    parts.append(f"{sevs['致命缺陷']}致命")
                if sevs.get("主要问题"):
                    parts.append(f"{sevs['主要问题']}主要")
                if sevs.get("轻微建议"):
                    parts.append(f"{sevs['轻微建议']}轻微")
                head = f"{cell['short_id']}｜共{cell['count']}条 ({'·'.join(parts)})"
                ax_l.text(x0 + col_w / 2, y0 + row_h * 0.83, head, ha="center", va="center",
                          fontsize=8.0, fontweight="bold",
                          color=PALETTE["red"] if is_fatal else PALETTE["ink"])
                ax_l.plot([x0 + 0.012, x0 + col_w - 0.012], [y0 + row_h * 0.72, y0 + row_h * 0.72],
                          color=ec, alpha=0.45, linewidth=0.8)
                custom_lines = cell_notes.get(cell["review_id"]) or cell_notes.get(cell["short_id"])
                if custom_lines:
                    body_txt = "\n".join(custom_lines[:3])
                else:
                    body_txt = "\n".join(wrap_cjk(s, 14, 1) for s in cell["snippets"][:3])
                ax_l.text(x0 + col_w / 2, y0 + row_h * 0.37, body_txt, ha="center", va="center",
                          fontsize=7.6, color=PALETTE["red"] if is_fatal else PALETTE["ink"],
                          fontweight="bold" if is_fatal else "normal", linespacing=1.45)

    # Right panel top: 4 KPI cards
    ax_kpi = fig.add_axes([0.526, 0.70, 0.452, 0.16])
    ax_kpi.set_xlim(-0.02, 1.02)
    ax_kpi.set_ylim(-0.02, 1.04)
    ax_kpi.axis("off")
    ax_kpi.text(0.0, 0.93, f"右图｜{stats['total_critiques']} 条盲审批评处置结果与各模型防守画像",
                fontsize=11, fontweight="bold", color=PALETTE["teal"])
    card_gap = 0.025
    card_w = (1.0 - 3 * card_gap) / 4.0
    for idx, stance in enumerate(STANCES):
        cx = idx * (card_w + card_gap)
        kbox = FancyBboxPatch((cx, 0.08), card_w, 0.66,
                              boxstyle="round,pad=0.01,rounding_size=0.04",
                              facecolor=STANCE_TINTS[stance], edgecolor=STANCE_COLORS[stance], linewidth=1.3)
        ax_kpi.add_patch(kbox)
        ax_kpi.text(cx + card_w / 2, 0.52, f"{st.get(stance, 0)} 条",
                    ha="center", va="center", fontsize=14, fontweight="bold", color=STANCE_COLORS[stance])
        ax_kpi.text(cx + card_w / 2, 0.22, STANCE_LABELS[stance],
                    ha="center", va="center", fontsize=8.5, color=PALETTE["ink"])

    # Right panel bottom: horizontal stacked bars per model with dynamic left margin
    ytick_labels = [
        f"{wrap_model_label(seat_label(s), max_width=16, max_lines=2)}\n(收 {stats['received_by_seat'][s]} 条)"
        for s in seats
    ]
    max_line_w = max(
        (visual_width(ln) for lbl in ytick_labels for ln in lbl.splitlines()),
        default=10.0,
    )
    # Reserve figure width proportional to longest rendered Y-tick line plus generous clearance past ax_l_right.
    est_label_frac = max(0.095, min(0.165, max_line_w * 0.0058 + 0.026))
    r_left = max(0.620, ax_l_right + 0.024 + est_label_frac)
    r_left = min(r_left, 0.685)
    ax_r = fig.add_axes([r_left, 0.145, 0.974 - r_left, 0.50])
    ax_r.set_facecolor(PALETTE["bg"])
    y_positions = list(range(n - 1, -1, -1))
    max_total = max((sum(stats["stance_by_seat"][s].values()) for s in seats), default=1)
    max_total = max(max_total, max(stats["received_by_seat"].values(), default=1), 1)

    for pos, seat in zip(y_positions, seats):
        left = 0
        counts = stats["stance_by_seat"][seat]
        for stance in STANCES:
            val = counts.get(stance, 0)
            if val <= 0:
                continue
            ax_r.barh(pos, val, left=left, height=0.44, color=STANCE_COLORS[stance],
                      edgecolor=PALETTE["white"], linewidth=1.2)
            if val / max_total >= 0.08:
                ax_r.text(left + val / 2, pos, str(val), ha="center", va="center",
                          fontsize=9.5, fontweight="bold", color=PALETTE["white"])
            left += val
        alias = meta[seat]["alias"]
        note = defense_notes.get(alias) or defense_notes.get(seat)
        if not note:
            note = f"共回应 {left} 条：接受 {counts.get('接受', 0)} · 部分接受 {counts.get('部分接受', 0)} · 拒绝 {counts.get('拒绝', 0)}"
        ax_r.text(0.01 * max_total, pos - 0.34, wrap_cjk(note, 34, 1), ha="left", va="center",
                  fontsize=7.9, color=PALETTE["muted"])

    ax_r.set_yticks(y_positions)
    ax_r.set_yticklabels(ytick_labels, fontsize=8.8, fontweight="bold", color=PALETTE["ink"],
                         linespacing=1.22)
    ax_r.set_xlim(0, max_total * 1.06)
    ax_r.set_ylim(-0.62, n - 0.42)
    ax_r.set_xlabel("收到批评与回应条数", fontsize=9.5, fontweight="bold", color=PALETTE["ink"])
    ax_r.xaxis.grid(True, linestyle="--", alpha=0.5, color=PALETTE["border"])
    ax_r.set_axisbelow(True)
    for spine in ("top", "right"):
        ax_r.spines[spine].set_visible(False)

    # Measure actual rendered Y-tick label extent and nudge ax_r right if needed so it never touches ax_l.
    try:
        fig.canvas.draw()
        renderer = fig.canvas.get_renderer()
        fig_w_px = fig.bbox.width
        min_x0 = min(t.get_window_extent(renderer=renderer).x0 for t in ax_r.get_yticklabels()) / fig_w_px
        safe_x0 = ax_l_right + 0.022
        if min_x0 < safe_x0:
            shift = min(safe_x0 - min_x0, 0.72 - r_left)
            if shift > 0:
                ax_r.set_position([r_left + shift, 0.145, max(0.24, 0.974 - (r_left + shift)), 0.50])
    except Exception:
        pass

    # Legend below right chart
    handles = [
        plt.Rectangle((0, 0), 1, 1, facecolor=STANCE_COLORS[s], label=STANCE_LABELS[s])
        for s in STANCES
    ]
    ax_r.legend(handles=handles, loc="upper center", bbox_to_anchor=(0.48, -0.15),
                ncol=4, frameon=False, fontsize=8.8)

    warnings = check_text_overlaps(fig)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=300, facecolor=PALETTE["white"])
    plt.close(fig)
    return {"file": str(out_path), "type": "debate_matrix", "warnings": warnings}


def render_quadrant(plt, spec, out_path):
    """4-Quadrant Bubble Positioning Chart (consulting style)."""
    from matplotlib.patches import FancyBboxPatch

    fig, ax = plt.subplots(figsize=(14.5, 8.6), dpi=300)
    fig.patch.set_facecolor(PALETTE["white"])
    plt.subplots_adjust(left=0.09, right=0.97, top=0.86, bottom=0.17)

    fig.text(0.06, 0.94, spec.get("title", "多路线四象限评估图"),
             fontsize=16, fontweight="bold", color=PALETTE["teal_dark"])
    if spec.get("subtitle"):
        fig.text(0.06, 0.903, spec["subtitle"], fontsize=9.8, color=PALETTE["muted"])

    ax.set_xlim(0, 100)
    ax.set_ylim(0, 100)
    ax.set_facecolor(PALETTE["white"])

    # Quadrant background tints
    ax.axvspan(0, 50, ymin=0.5, ymax=1.0, color="#FFFBEB", alpha=0.55, zorder=0)
    ax.axvspan(50, 100, ymin=0.5, ymax=1.0, color="#ECF7F9", alpha=0.65, zorder=0)
    ax.axvspan(0, 50, ymin=0.0, ymax=0.5, color="#F8FAFC", alpha=0.75, zorder=0)
    ax.axvspan(50, 100, ymin=0.0, ymax=0.5, color="#F2F7F6", alpha=0.65, zorder=0)

    ax.axvline(50, color=PALETTE["slate"], linestyle="--", linewidth=1.2, alpha=0.75, zorder=1)
    ax.axhline(50, color=PALETTE["slate"], linestyle="--", linewidth=1.2, alpha=0.75, zorder=1)
    ax.grid(True, linestyle=":", color=PALETTE["border"], alpha=0.65, zorder=1)

    # Quadrant corner badges
    q_labels = spec.get("quadrants") or {}
    q_defs = [
        ("top_left", 2.5, 95.5, "left", "top", "#FEF3C7", PALETTE["amber_dark"]),
        ("top_right", 97.5, 95.5, "right", "top", PALETTE["teal_light"], PALETTE["teal_dark"]),
        ("bottom_left", 2.5, 4.5, "left", "bottom", PALETTE["slate_light"], PALETTE["muted"]),
        ("bottom_right", 97.5, 4.5, "right", "bottom", "#E8F3F1", PALETTE["haze"]),
    ]
    for key, qx, qy, ha, va, bg, fg in q_defs:
        text = q_labels.get(key)
        if text:
            ax.text(qx, qy, text, ha=ha, va=va, fontsize=9.2, fontweight="bold", color=fg,
                    bbox=dict(boxstyle="round,pad=0.45", facecolor=bg, edgecolor="none", alpha=0.92), zorder=3)

    # Plot bubbles & callouts
    for item in spec.get("items", []):
        x, y = float(item["x"]), float(item["y"])
        size = float(item.get("size", 850))
        color = resolve_color(item.get("color"), PALETTE["teal"])
        primary = bool(item.get("primary", False))
        if primary:
            ax.scatter([x], [y], s=size * 2.25, color=color, alpha=0.14, edgecolors=color,
                       linewidths=1.4, zorder=4)
        ax.scatter([x], [y], s=size, color=color, alpha=0.92, edgecolors=PALETTE["white"],
                   linewidths=2.0, zorder=5)
        tx = float(item.get("label_x", x + (14 if x < 65 else -16)))
        ty = float(item.get("label_y", y + (10 if y < 80 else -12)))
        box_fc = color if primary else PALETTE["white"]
        box_fg = PALETTE["white"] if primary else PALETTE["ink"]
        box_ec = color
        ax.annotate(
            item["label"],
            xy=(x, y), xytext=(tx, ty),
            ha=item.get("ha", "center"), va="center",
            fontsize=8.8 if not primary else 9.3,
            fontweight="bold" if primary else "normal",
            color=box_fg,
            bbox=dict(boxstyle="round,pad=0.45", facecolor=box_fc, edgecolor=box_ec,
                      linewidth=1.5 if primary else 1.1, alpha=0.96),
            arrowprops=dict(arrowstyle="-", color=color, lw=1.2, shrinkA=6, shrinkB=14, alpha=0.8),
            zorder=6,
        )

    # Axes ticks & labels
    x_ticks = spec.get("x_ticks") or [10, 30, 50, 70, 90]
    x_labels = spec.get("x_tick_labels") or ["极低", "偏低", "临界线", "较高", "极高"]
    y_ticks = spec.get("y_ticks") or [10, 30, 50, 70, 90]
    y_labels = spec.get("y_tick_labels") or ["极低", "偏低", "中等", "较高", "极热"]
    ax.set_xticks(x_ticks)
    ax.set_xticklabels(x_labels, fontsize=9.2, color=PALETTE["ink"])
    ax.set_yticks(y_ticks)
    ax.set_yticklabels(y_labels, fontsize=9.2, color=PALETTE["ink"])
    ax.set_xlabel(spec.get("x_label", "未来 3 年工程可部署性与落地潜力 →"),
                  fontsize=11, fontweight="bold", labelpad=10, color=PALETTE["ink"])
    ax.set_ylabel(spec.get("y_label", "当前学术研究热度与关注度 →"),
                  fontsize=11, fontweight="bold", labelpad=10, color=PALETTE["ink"])
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)

    # Legend
    legend_items = spec.get("legend") or []
    if legend_items:
        handles = [
            plt.Rectangle((0, 0), 1, 1, facecolor=resolve_color(lg.get("color")), label=lg["label"])
            for lg in legend_items
        ]
        ax.legend(handles=handles, loc="upper center", bbox_to_anchor=(0.5, -0.12),
                  ncol=min(3, len(handles)), frameon=False, fontsize=9.2)

    warnings = check_text_overlaps(fig)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=300, facecolor=PALETTE["white"])
    plt.close(fig)
    return {"file": str(out_path), "type": "quadrant", "warnings": warnings}


def render_architecture(plt, spec, out_path):
    """Multi-step / Layered Closed-Loop Architecture Diagram."""
    from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

    fig = plt.figure(figsize=(15.5, 8.6), dpi=300)
    fig.patch.set_facecolor(PALETTE["white"])
    ax = fig.add_axes([0.02, 0.03, 0.96, 0.94])
    ax.set_xlim(0, 100)
    ax.set_ylim(0, 100)
    ax.axis("off")

    ax.text(0.5, 96.5, spec.get("title", "核心分层架构与运行闭环"),
            fontsize=16, fontweight="bold", color=PALETTE["teal_dark"])
    if spec.get("subtitle"):
        ax.text(0.5, 92.0, spec["subtitle"], fontsize=9.8, color=PALETTE["muted"])

    # Outer main loop frame
    main_box = FancyBboxPatch((0.8, 34.0), 98.4, 54.5,
                              boxstyle="round,pad=0.3,rounding_size=1.8",
                              facecolor="#FAFBFD", edgecolor=PALETTE["border"], linewidth=1.2)
    ax.add_patch(main_box)
    ax.text(2.4, 85.2, spec.get("loop_title", "主业务闭环与职责解耦"),
            fontsize=10.5, fontweight="bold", color=PALETTE["teal_dark"])

    steps = spec.get("steps", [])
    k = max(1, len(steps))
    margin_x = 2.6
    gap = 2.4
    card_w = (98.4 - 2 * margin_x - gap * (k - 1)) / k
    card_y = 37.5
    card_h = 44.5
    header_h = 13.5

    default_colors = [PALETTE["teal"], PALETTE["haze"], PALETTE["amber"], PALETTE["green"]]
    for idx, step in enumerate(steps):
        cx = 0.8 + margin_x + idx * (card_w + gap)
        color = resolve_color(step.get("color"), default_colors[idx % len(default_colors)])
        # Card body
        body = FancyBboxPatch((cx, card_y), card_w, card_h,
                              boxstyle="round,pad=0.2,rounding_size=1.6",
                              facecolor=PALETTE["white"], edgecolor=color, linewidth=1.6)
        ax.add_patch(body)
        # Card colored header
        head = FancyBboxPatch((cx, card_y + card_h - header_h), card_w, header_h,
                              boxstyle="round,pad=0.2,rounding_size=1.6",
                              facecolor=color, edgecolor=color, linewidth=1.0)
        ax.add_patch(head)
        # Square bottom corners of header
        ax.add_patch(plt.Rectangle((cx - 0.1, card_y + card_h - header_h - 0.2), card_w + 0.2, 2.2,
                                   facecolor=color, edgecolor="none"))
        kicker = step.get("kicker") or f"STEP 0{idx + 1}"
        ax.text(cx + 1.4, card_y + card_h - 3.3, kicker,
                fontsize=8.3, color="#E2F1F5", fontweight="bold")
        ax.text(cx + 1.4, card_y + card_h - 7.4, step.get("title", ""),
                fontsize=10.2, fontweight="bold", color=PALETTE["white"])
        if step.get("tagline"):
            ax.text(cx + 1.4, card_y + card_h - 11.1, step["tagline"],
                    fontsize=8.4, color="#F1F5F9")

        bullets = step.get("bullets", [])[:5]
        if bullets:
            avail_h = card_h - header_h - 3.0
            dy = avail_h / max(len(bullets), 1)
            for b_idx, bullet in enumerate(bullets):
                by = card_y + card_h - header_h - 2.8 - b_idx * dy
                wrapped = wrap_cjk(f"• {bullet}", int(card_w * 0.85), 2)
                ax.text(cx + 1.4, by, wrapped, ha="left", va="top",
                        fontsize=8.6, color=PALETTE["ink"], linespacing=1.35)

        if idx < k - 1:
            ax.annotate("", xy=(cx + card_w + gap - 0.25, card_y + card_h * 0.48),
                        xytext=(cx + card_w + 0.25, card_y + card_h * 0.48),
                        arrowprops=dict(arrowstyle="-|>,head_length=0.6,head_width=0.4",
                                        color=PALETTE["teal"], lw=2.0))

    # Red safety / fallback banner
    safety = spec.get("safety_banner")
    if safety:
        sbox = FancyBboxPatch((0.8, 15.8), 98.4, 14.0,
                              boxstyle="round,pad=0.3,rounding_size=1.6",
                              facecolor=PALETTE["red_light"], edgecolor=PALETTE["red"],
                              linestyle="--", linewidth=1.6)
        ax.add_patch(sbox)
        ax.text(2.4, 26.8, safety.get("title", "安全红线与异常降级通道"),
                fontsize=10.2, fontweight="bold", color=PALETTE["red"])
        ax.text(2.4, 21.0, safety.get("text", ""),
                fontsize=8.8, color=PALETTE["ink"], va="center", linespacing=1.45)
        # Arrows connecting main loop and safety banner
        ax.annotate("", xy=(85.5, 30.2), xytext=(85.5, 37.0),
                    arrowprops=dict(arrowstyle="-|>,head_length=0.55,head_width=0.38",
                                    color=PALETTE["red"], lw=1.8, linestyle="--"))
        ax.text(86.8, 33.4, safety.get("trigger_label", "异常触发"), fontsize=8.4,
                fontweight="bold", color=PALETTE["red"], va="center")
        ax.annotate("", xy=(14.5, 37.0), xytext=(14.5, 30.2),
                    arrowprops=dict(arrowstyle="-|>,head_length=0.55,head_width=0.38",
                                    color=PALETTE["teal"], lw=1.8))
        ax.text(15.8, 33.4, safety.get("recover_label", "安全降级 / 停车"), fontsize=8.4,
                fontweight="bold", color=PALETTE["teal"], va="center")

    # Bottom boundary footer bar
    footer = spec.get("boundary_banner")
    if footer:
        fbox = FancyBboxPatch((0.8, 1.8), 98.4, 11.2,
                              boxstyle="round,pad=0.3,rounding_size=1.5",
                              facecolor=PALETTE["teal_light"], edgecolor=PALETTE["teal"], linewidth=1.3)
        ax.add_patch(fbox)
        ax.text(2.4, 10.2, footer.get("title", "核心职责切分与硬件/接口硬边界"),
                fontsize=10.0, fontweight="bold", color=PALETTE["teal_dark"])
        ax.text(2.4, 5.2, footer.get("text", ""),
                fontsize=8.8, color=PALETTE["ink"], va="center", linespacing=1.4)

    warnings = check_text_overlaps(fig)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=300, facecolor=PALETTE["white"])
    plt.close(fig)
    return {"file": str(out_path), "type": "architecture", "warnings": warnings}


def render_dual_panel(plt, spec, out_path):
    """Dual-panel analytical chart: Left stacked/grouped bars + Right threshold/breakeven curves."""
    fig = plt.figure(figsize=(15.5, 7.6), dpi=300)
    fig.patch.set_facecolor(PALETTE["white"])
    fig.text(0.035, 0.94, spec.get("title", "量化成本与边界拐点双联分析"),
             fontsize=15.5, fontweight="bold", color=PALETTE["teal_dark"])
    if spec.get("subtitle"):
        fig.text(0.035, 0.902, spec["subtitle"], fontsize=9.6, color=PALETTE["muted"])

    # --- Left Panel: Stacked Bar ---
    left = spec.get("left", {})
    ax1 = fig.add_axes([0.065, 0.21, 0.39, 0.61])
    ax1.set_facecolor(PALETTE["bg"])
    categories = left.get("categories", [])
    series = left.get("series", [])
    x_pos = list(range(len(categories)))
    bottoms = [0.0] * len(categories)
    bar_w = 0.50

    for s in series:
        vals = [float(v) for v in s.get("values", [])]
        color = resolve_color(s.get("color"), PALETTE["teal"])
        ax1.bar(x_pos, vals, bottom=bottoms, width=bar_w, color=color,
                edgecolor=PALETTE["white"], linewidth=1.1, label=s.get("name", ""))
        for idx, val in enumerate(vals):
            if val >= float(left.get("label_min", 0.5)):
                ax1.text(idx, bottoms[idx] + val / 2.0, f"{val:g}",
                         ha="center", va="center", fontsize=8.8, fontweight="bold", color=PALETTE["white"])
            bottoms[idx] += val

    if left.get("baseline") is not None:
        ax1.axhline(float(left["baseline"]), color=PALETTE["slate"], linestyle="--", linewidth=1.2, alpha=0.8)

    y_max = max(bottoms, default=10.0) * 1.28
    ax1.set_ylim(0, float(left.get("y_max", y_max)))
    for idx, badge in enumerate(left.get("badges", [])):
        if not badge:
            continue
        b_color = resolve_color(badge.get("color"), PALETTE["teal"])
        ax1.text(idx, bottoms[idx] + y_max * 0.055, badge.get("text", ""),
                 ha="center", va="bottom", fontsize=8.5, fontweight="bold", color=b_color,
                 bbox=dict(boxstyle="round,pad=0.32", facecolor=PALETTE["white"],
                           edgecolor=b_color, linewidth=1.2))

    ax1.set_xticks(x_pos)
    ax1.set_xticklabels(categories, fontsize=9.0, fontweight="bold", color=PALETTE["ink"])
    ax1.set_ylabel(left.get("y_label", ""), fontsize=10, fontweight="bold", color=PALETTE["ink"])
    ax1.set_title(left.get("title", "左图｜成本结构拆解"), loc="left",
                  fontsize=11, fontweight="bold", color=PALETTE["teal"], pad=12)
    ax1.yaxis.grid(True, linestyle=":", color=PALETTE["border"], alpha=0.8)
    ax1.set_axisbelow(True)
    for spine in ("top", "right"):
        ax1.spines[spine].set_visible(False)
    ax1.legend(loc="upper center", bbox_to_anchor=(0.5, -0.17), ncol=2, frameon=False, fontsize=8.5)

    # --- Right Panel: Threshold / Breakeven Curve ---
    right = spec.get("right", {})
    ax2 = fig.add_axes([0.535, 0.21, 0.43, 0.61])
    ax2.set_facecolor(PALETTE["bg"])

    # Optional shaded zones
    for zone in right.get("zones", []):
        z_color = resolve_color(zone.get("color"), PALETTE["teal_light"])
        if zone.get("axis", "x") == "x":
            ax2.axvspan(float(zone["start"]), float(zone["end"]), color=z_color,
                        alpha=float(zone.get("alpha", 0.28)), zorder=0)
        else:
            ax2.axhspan(float(zone["start"]), float(zone["end"]), color=z_color,
                        alpha=float(zone.get("alpha", 0.28)), zorder=0)
        if zone.get("label"):
            ax2.text(float(zone["label_x"]), float(zone["label_y"]), zone["label"],
                     ha=zone.get("ha", "center"), va="center", fontsize=8.6, fontweight="bold",
                     color=resolve_color(zone.get("label_color"), PALETTE["teal_dark"]), zorder=2)

    for line in right.get("lines", []):
        xs = [float(v) for v in line["x"]]
        ys = [float(v) for v in line["y"]]
        color = resolve_color(line.get("color"), PALETTE["teal"])
        ax2.plot(xs, ys, color=color, linewidth=float(line.get("lw", 2.5)),
                 linestyle=line.get("style", "-"), label=line.get("label", ""), zorder=4)

    for hline in right.get("hlines", []):
        color = resolve_color(hline.get("color"), PALETTE["amber"])
        ax2.axhline(float(hline["y"]), color=color, linestyle=hline.get("style", "--"),
                    linewidth=float(hline.get("lw", 2.0)), label=hline.get("label", ""), zorder=3)

    for vline in right.get("vlines", []):
        color = resolve_color(vline.get("color"), PALETTE["slate"])
        ax2.axvline(float(vline["x"]), color=color, linestyle=vline.get("style", ":"),
                    linewidth=float(vline.get("lw", 1.5)), zorder=3)

    for ann in right.get("annotations", []):
        ax_x, ax_y = float(ann["x"]), float(ann["y"])
        color = resolve_color(ann.get("color"), PALETTE["teal"])
        ax2.scatter([ax_x], [ax_y], s=float(ann.get("size", 80)), color=color,
                    edgecolors=PALETTE["white"], linewidths=1.8, zorder=6)
        ax2.annotate(
            ann["text"], xy=(ax_x, ax_y),
            xytext=(float(ann["tx"]), float(ann["ty"])),
            ha=ann.get("ha", "left"), va="center", fontsize=8.4, fontweight="bold", color=color,
            bbox=dict(boxstyle="round,pad=0.35", facecolor=PALETTE["white"],
                      edgecolor=color, linewidth=1.2, alpha=0.96),
            arrowprops=dict(arrowstyle="->", color=color, lw=1.3,
                            connectionstyle=ann.get("arc", "arc3,rad=0.12")),
            zorder=7,
        )

    if right.get("x_lim"):
        ax2.set_xlim(right["x_lim"][0], right["x_lim"][1])
    if right.get("y_lim"):
        ax2.set_ylim(right["y_lim"][0], right["y_lim"][1])
    ax2.set_xlabel(right.get("x_label", ""), fontsize=10, fontweight="bold", color=PALETTE["ink"])
    ax2.set_ylabel(right.get("y_label", ""), fontsize=10, fontweight="bold", color=PALETTE["ink"])
    ax2.set_title(right.get("title", "右图｜临界阈值与规模拐点曲线"), loc="left",
                  fontsize=11, fontweight="bold", color=PALETTE["teal"], pad=12)
    ax2.grid(True, linestyle=":", color=PALETTE["border"], alpha=0.8)
    ax2.set_axisbelow(True)
    for spine in ("top", "right"):
        ax2.spines[spine].set_visible(False)
    ax2.legend(loc="upper center", bbox_to_anchor=(0.5, -0.17), ncol=2, frameon=False, fontsize=8.5)

    warnings = check_text_overlaps(fig)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=300, facecolor=PALETTE["white"])
    plt.close(fig)
    return {"file": str(out_path), "type": "dual_panel", "warnings": warnings}


def generate_charts(root, state, out_dir, spec_path=None):
    try:
        plt = setup_matplotlib()
    except (ImportError, OSError) as exc:
        return {
            "status": "dependency_missing",
            "generated": [],
            "notice": ("图表生成需要 matplotlib（当前不可用，已优雅跳过配图，不影响 Markdown/HTML/Word 交付）。"
                       f"如需高清配图请安装：python -m pip install matplotlib（原因：{exc}）"),
        }

    spec = {}
    if spec_path:
        spec = read_json(Path(spec_path).expanduser().resolve())

    generated = []
    # 1. Always generate the debate cross-review matrix directly from archive data
    dm_cfg = spec.get("debate_matrix") if isinstance(spec, dict) else None
    dm_name = (dm_cfg or {}).get("filename", "fig_debate_matrix.png")
    dm_out = inside(root, (out_dir / dm_name).relative_to(root).as_posix())
    generated.append(render_debate_matrix(plt, root, state, dm_out, dm_cfg))

    # 2. Optional topic-specific infographics from JSON spec
    for chart in (spec.get("charts") or []):
        ctype = chart.get("type")
        fname = chart.get("filename")
        require(fname and ctype in {"quadrant", "architecture", "dual_panel", "cost_curve"},
                f"invalid chart spec entry: {ctype} / {fname}")
        target = inside(root, (out_dir / fname).relative_to(root).as_posix())
        if ctype == "quadrant":
            generated.append(render_quadrant(plt, chart, target))
        elif ctype == "architecture":
            generated.append(render_architecture(plt, chart, target))
        else:
            generated.append(render_dual_panel(plt, chart, target))

    return {"status": "ok", "generated": generated}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("debate", type=Path, help="CoAgents debate directory")
    parser.add_argument("--spec", type=Path, help="Optional JSON spec for topic-specific charts & annotations")
    parser.add_argument("--out-dir", type=Path, help="Output directory (defaults to <debate>/final/figures)")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    try:
        root = debate_root(args.debate)
        state = read_json(inside(root, "state.json"))
        out_dir = (args.out_dir.expanduser().resolve() if args.out_dir else inside(root, "final/figures"))
        require(root in out_dir.parents, "out-dir must be inside the debate directory")
        result = generate_charts(root, state, out_dir, args.spec)
    except (OSError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    emit(result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
