"""Judge-only state, validation, and runtime paths for CoAgents."""
import argparse
import contextlib
import datetime as dt
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
import uuid

sys.dont_write_bytecode = True

SKILL = Path(__file__).resolve().parents[1]
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")
DEBATE_NAME = re.compile(r"\d{8}-\d{4}-[a-z0-9][a-z0-9-]{0,60}(?:-\d{2,})?\Z")
STATES = ("pending", "running", "completed", "failed", "manual_pending")
KINDS = ("report", "review", "response", "final", "generic")
CHANNELS = ("L1", "L2", "L3")
DEFAULT_SOURCE = "宿主默认模型"
DEFAULT_L2_TIMEOUT = 600
EVIDENCE_MODES = ("autonomous", "prefab", "closed")
EVIDENCE_MODE_LABELS = {
    "autonomous": "自主联网",
    "prefab": "裁判预制",
    "closed": "纯闭卷",
}
EMPIRICAL_MODES = ("off", "empirical")
EMPIRICAL_MODE_LABELS = {
    "off": "关闭",
    "empirical": "闭环实测",
}
DEFAULT_MAX_TOOL_CALLS = 4
DEFAULT_TOOL_TIMEOUT = 20
MAX_CRITIQUES_PER_REVIEW = 6
RECOMMENDED_MIN_CRITIQUES = 3
STAGE_TEMPLATES = {
    1: "templates/debater-proposal.md",
    2: "templates/debater-review.md",
    3: "templates/debater-response.md",
}
CITATION = re.compile(
    r"""https?://[^\s<>"')\]，。；：！？、）】」』]+|www\.[^\s<>"')\]，。；：！？、）】」』]+|(?<![\w.])10\.\d{4,9}/[\w./:;()\-]+"""
    r"""|\b(?:arxiv|pmid|pmcid|ieee(?:\s+xplore)?)\s*[:：#]?\s*(?:PMC)?\d[\d./-]*(?:v\d+)?"""
    r"""|\b\d{4}\.\d{4,5}(?:v\d+)?\b""", re.I)
MEASURE = re.compile(
    r"(?<![A-Za-z0-9_.])\d+(?:[.,]\d+)?\s*(?:个百分点|%|％|ms(?![A-Za-z])|Hz(?![A-Za-z])|GiB(?![A-Za-z])|MiB(?![A-Za-z])|GB(?![A-Za-z])|MB(?![A-Za-z])"
    r"|fps(?![A-Za-z])|mm(?![A-Za-z])|cm(?![A-Za-z])|m/s(?![A-Za-z])|[kM]?Wh(?![A-Za-z])|W(?![A-Za-z])|毫秒|秒|厘米|毫米|米|分贝|倍|次/小时)"
    r"|(?:准确率|召回率|成功率|误报率|耗时|延迟|ATE|RMSE|P99|p95)\s*[=:：<>≥≤]+\s*\d+(?:\.\d+)?",
    re.I)
RECEIPT = re.compile(r"\[已核实:([A-Za-z0-9_-]+)\]")
PREFAB_RECEIPT = re.compile(r"\[预制凭证:(PE\d{2,})\]")
AUTO_SEARCH_RECEIPT = re.compile(r"\[自主检索:(S\d{2,})\]")
TOOL_CALC_RECEIPT = re.compile(r"\[工具验算:(T\d{2,})\]")
EMP_LOG_RECEIPT = re.compile(r"\[实证日志:(R\d{2,})\]")
CODE_CHECK_RECEIPT = re.compile(r"\[代码核验:(K\d{2,})\]")
EXP_FAIL_RECEIPT = re.compile(r"\[实验失败:(F\d{2,})\]")
STATIC_SKILL_AUDIT_LINE = re.compile(
    r"^[ \t]*(?:>[ \t]*)?(?:[-*][ \t]+)?(?:\*\*|__)?本轮采纳静态[ \t]*Skill(?:\*\*|__)?[ \t]*[：:][^\n]*",
    re.I | re.M)
STATIC_CARD_DEFAULT_MAX_CHARS = 1800
STATIC_CARD_HARD_MAX_CHARS = 2000
STATIC_CARD_MIN_CHARS = 300
STATIC_CARD_NOTICE = "本卡片为只读方法论规范，辩手无工具或脚本执行权限，严禁执行脚本或声称已运行本地脚本。"
SCRIPT_FENCE = re.compile(
    r"(?is)^```[ \t]*(?:python|py|bash|sh|zsh|shell|powershell|ps1|cmd|bat|js|javascript|ts|typescript|r)\b[^\n]*\n.*?^```[ \t]*$",
    re.M)
FORBIDDEN_CARD_SUFFIXES = frozenset({".py", ".js", ".mjs", ".cjs", ".ts", ".sh", ".ps1", ".bat", ".cmd", ".exe", ".dll"})
REVIEW_HEADING = re.compile(
    r"^[ \t]*#{2,6}[ \t]*(?:\*\*)?(C\d{2,})[ \t]*[|｜][ \t]*(硬伤纠错|权衡分歧)[ \t]*[|｜][ \t]*(致命缺陷|主要问题|轻微建议)[ \t]*(?:\*\*)?[ \t]*#*[ \t]*$",
    re.M)
RESPONSE_HEADING = re.compile(
    r"^[ \t]*#{2,6}[ \t]*(?:\*\*)?(Review_\d{2,})[ \t]*[/／][ \t]*(C\d{2,})[ \t]*[|｜][ \t]*(接受|部分接受|拒绝|需实验验证)[ \t]*(?:\*\*)?[ \t]*#*[ \t]*$",
    re.M)


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="microseconds")


def emit(value):
    print(json.dumps(value, ensure_ascii=False, indent=2))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_json(path):
    with path.open(encoding="utf-8-sig") as stream:
        return json.load(stream)


def runtime_path(path):
    path = Path(path).expanduser().resolve()
    for protected in (SKILL.parent, Path.home() / ".agents" / "skills",
                      Path.home() / ".codex" / "skills",
                      Path.home() / ".workbuddy" / "skills"):
        protected = protected.resolve()
        require(path != protected and protected not in path.parents,
                "runtime data must be outside Skill directories")
    return path


def inside(root, relative):
    relative = Path(relative)
    require(not relative.is_absolute() and not relative.anchor
            and ".." not in relative.parts and relative.parts
            and all(not re.search(r'[:*?"<>|\x00-\x1f]', part)
                    and not part.endswith((".", " ")) for part in relative.parts),
            "expected a safe relative path")
    path = root / relative
    resolved = path.resolve()
    require(root in resolved.parents and resolved == path,
            "path escapes the debate or uses a link")
    return path


def publish(path, data, replace=False):
    """Use a same-directory temp; hard link creation reserves new paths atomically."""
    fd, temp_name = tempfile.mkstemp(prefix=".debate-", dir=path.parent)
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if replace:
            os.replace(temp, path)
        else:
            os.link(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def publish_json(path, value, replace=False):
    publish(path, (json.dumps(value, ensure_ascii=False, indent=2) + "\n")
            .encode("utf-8"), replace)


def debate_root(value):
    path = runtime_path(value)
    require(path.parent.name == "debates" and path.parent.parent.name == ".coagents"
            and DEBATE_NAME.fullmatch(path.name) and inside(path, "state.json").is_file(),
            "expected an initialized debate directory")
    return path


@contextlib.contextmanager
def judge_lock(root, *, wait=0):
    """OS lock released on process exit, including after interruption."""
    with inside(root, ".state.lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt
            acquire = lambda: msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            acquire = lambda: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        deadline = time.monotonic() + wait
        while True:
            lock.seek(0)
            try:
                acquire()
                break
            except OSError as error:
                if (error.errno not in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}
                        or time.monotonic() >= deadline):
                    raise
                time.sleep(0.05)
        yield


def append_event(root, event):
    with inside(root, "events.jsonl").open("a+b") as stream:
        if stream.seek(0, os.SEEK_END):
            stream.seek(-1, os.SEEK_END)
            if stream.read(1) != b"\n":
                stream.write(b"\n")
        stream.write((json.dumps(event, ensure_ascii=False, separators=(",", ":"))
                      + "\n").encode("utf-8"))
        stream.flush()
        os.fsync(stream.fileno())


def audit_snapshot(root, state, action, *, requested=False):
    if not (requested or state["config"]["audit"]):
        return None
    entry = inside(root, f"audit/{state['revision']:06d}-{action}-{uuid.uuid4().hex[:8]}.json")
    entry.parent.mkdir(exist_ok=True)
    publish_json(entry, {"event": action, "state": state})
    return entry.relative_to(root).as_posix()


def commit(root, state, action, **details):
    state["revision"] += 1
    state["updated_at"] = now()
    publish_json(inside(root, "state.json"), state, replace=True)
    try:
        append_event(root, {"revision": state["revision"], "at": state["updated_at"],
                            "event": action, "stage": state["stage"],
                            "round": state["round"], **details})
    except (OSError, ValueError):
        print("WARNING: state committed; event logging failed; use status before retrying",
              file=sys.stderr)
    try:
        audit_snapshot(root, state, action)
    except (OSError, ValueError):
        print("WARNING: state committed; optional audit write failed", file=sys.stderr)


def identifiers(values):
    require(all(NAME.fullmatch(value) for value in values), "invalid identifier")
    require(len({value.casefold() for value in values}) == len(values),
            "identifiers must be unique (case-insensitive)")
    return values


def options(values, participants, flag, *, max_length=100):
    result = {}
    for item in values:
        key, sep, value = item.partition("=")
        require(sep and key in participants and key not in result and value.strip()
                and "\n" not in value and "\r" not in value and len(value.strip()) <= max_length,
                f"{flag} requires a unique PARTICIPANT=VALUE")
        result[key] = value.strip()
    return result


def roster_config(args):
    participants = identifiers(args.participant)
    require(len(participants) >= 2, "at least two participants are required")
    require(args.max_rounds in range(1, 7), "max rounds must be 1–6")
    channels = options(args.channel, participants, "--channel")
    require(set(channels.values()) <= set(CHANNELS), "channels must be L1, L2 or L3")
    displays = options(args.display, participants, "--display")
    sources = options(args.model_source, participants, "--model-source")
    bindings = options(args.l2, participants, "--l2", max_length=160)
    l2 = {}
    if bindings:
        from probe_env import L2_CLIS, model_slug
        for key, value in bindings.items():
            cli, sep, model = value.partition(":")
            require(sep and cli in L2_CLIS and model_slug(model),
                    "--l2 expects SEAT=codex:MODEL, SEAT=agy:MODEL or SEAT=codebuddy:MODEL")
            l2[key] = {"cli": cli, "model": model}
    require(set(l2) == {key for key in participants if channels.get(key) == "L2"},
            "each L2 seat needs one pinned CLI/model and only L2 seats accept --l2")
    for key, value in options(args.l2_timeout, participants, "--l2-timeout").items():
        require(key in l2 and value.isascii() and value.isdecimal() and 1 <= int(value) <= 900,
                "--l2-timeout expects an L2 SEAT=SECONDS (1–900)")
        l2[key]["timeout"] = int(value)
    require(not args.pure_judge or all(channels.get(key) in {"L2", "L3"} for key in participants),
            "Pure Judge admits only L2/L3 seats")
    skill_paths = [str(Path(item).expanduser().resolve()) for item in args.skill]
    require(all(Path(item).is_file() and Path(item).name == "SKILL.md" for item in skill_paths),
            "each authorized Skill must point to an existing SKILL.md")
    require(not (args.skill_policy == "off" and skill_paths), "off policy accepts no Skill paths")
    require(args.skill_policy != "required" or skill_paths, "required policy needs a Skill path")
    evidence_mode = getattr(args, "evidence_mode", "autonomous")
    require(evidence_mode in EVIDENCE_MODES, "evidence-mode must be autonomous, prefab, or closed")
    empirical_mode = getattr(args, "empirical_mode", "off")
    require(empirical_mode in EMPIRICAL_MODES, "empirical-mode must be off or empirical")
    max_tool_calls = getattr(args, "max_tool_calls", DEFAULT_MAX_TOOL_CALLS)
    require(1 <= max_tool_calls <= 8, "max-tool-calls must be 1–8")
    tool_timeout = getattr(args, "tool_timeout", DEFAULT_TOOL_TIMEOUT)
    require(5 <= tool_timeout <= 60, "tool-timeout must be 5–60 seconds")
    return {
        "participants": participants, "max_rounds": args.max_rounds, "review_mode": args.review_mode,
        "skill_policy": args.skill_policy, "skills": skill_paths, "audit": args.audit,
        "channels": {key: channels.get(key, "L1") for key in participants},
        "display": {key: displays.get(key, key) for key in participants},
        "model_sources": sources, "pure_judge": args.pure_judge, "l2": l2,
        "evidence_mode": evidence_mode, "empirical_mode": empirical_mode,
        "max_tool_calls": max_tool_calls, "tool_timeout": tool_timeout,
    }


def init(args):
    workspace = runtime_path(args.workspace)
    require(workspace.is_dir(), "workspace must be an existing directory")
    config = roster_config(args)
    require(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,60}", args.slug),
            "slug must use lowercase ASCII letters, digits and hyphens")
    base = inside(workspace, ".coagents/debates")
    base.mkdir(parents=True, exist_ok=True)
    prefix = f"{dt.datetime.now():%Y%m%d-%H%M}-{args.slug}"
    for counter in range(1, 1001):
        root = inside(base, prefix if counter == 1 else f"{prefix}-{counter:02d}")
        try:
            root.mkdir()
            break
        except FileExistsError:
            continue
    else:
        raise ValueError("no free debate directory for this slug")
    created = now()
    state = {
        "schema": 2, "stage": 0, "round": 0, "revision": 0, "created_at": created,
        "updated_at": created, "confirmed": False, "closed": False, "config": config,
        "excluded": [], "exclusion_reasons": {}, "tasks": {}, "paths": {}, "gates": [],
        "review_assignments": {}, "evidence": {},
        "evidence_pack": None, "evidence_pack_sha256": None,
        "static_skills": None, "static_skills_sha256": None,
        "eval_spec": None, "eval_spec_sha256": None,
        "exp_receipts": {},
        "research_receipts": {},
    }
    publish_json(root / "state.json", state)
    append_event(root, {"revision": 0, "at": created, "event": "init", "stage": 0, "round": 0})
    audit_snapshot(root, state, "init")
    emit({"debate": str(root), "stage": 0})


def configure(root, state, args):
    require(state["stage"] == 0 and not state["confirmed"], "only unconfirmed debates can be configured")
    state["config"] = roster_config(args)
    commit(root, state, "configure")
    emit({"stage": 0, "config": state["config"]})


def l2_entry(root, binding):
    from probe_env import ready_entry

    require(binding, "missing pinned CLI and model")
    return ready_entry(root.parents[2], binding["cli"], binding["model"])


def prepare(root, state, _args):
    require(state["stage"] == 0 and not state["confirmed"], "confirmation sheet is only for stage 0")
    inspect_artifact(root, state, "brief.md", "generic")
    config = state["config"]
    keys = config["participants"]
    def cell(value):
        return value.replace("|", "／").replace("<", "＜").replace(">", "＞")
    skills = "、".join(f"`{path}`" for path in config["skills"]) or "无"
    mode = "纯裁判（0 个宿主原生 Subagent 参战），" if config.get("pure_judge") else ""
    print(f"{mode}拟安排 {len(keys)} 位辩手，最多 {config['max_rounds']} 轮，已授权 Skill：{skills}。")
    print("\n| 席位 | 参与 Agent | CLI / 通道 | 精确模型 slug / 来源 | 连通状态 |"
          "\n|---|---|---|---|---|")
    ready_l2_families = set()
    ready_l2_count = 0
    for index, key in enumerate(keys, 1):
        channel = config["channels"][key]
        if channel == "L2":
            binding = config["l2"][key]
            cli, specified = binding["cli"], binding["model"]
            try:
                l2_entry(root, binding)
                connected = "已通过连通实测"
                ready_l2_count += 1
                ready_l2_families.add(re.split(r"[-.0-9]", specified.lower(), maxsplit=1)[0])
            except (OSError, ValueError):
                connected = "未通过有效连通实测"
        else:
            cli = "宿主 Subagent / L1" if channel == "L1" else "文件接力 / L3"
            specified = config["model_sources"].get(
                key, DEFAULT_SOURCE if channel == "L1" else "用户在外部宿主选择")
            connected = "宿主原生" if channel == "L1" else "待接力"
        print(f"| {index} | {cell(config['display'][key])} | {cell(cli)} | "
              f"{cell(specified)} | {cell(connected)} |")
    if all(config["channels"][key] == "L1"
           and config["model_sources"].get(key, DEFAULT_SOURCE) == DEFAULT_SOURCE for key in keys):
        print("\n**同源模型提醒：** 全席采用同一宿主默认模型，独立上下文之间仍可能有相似偏差。")
    if len(keys) == 2:
        print("\n两席阵容每篇仅有一名非作者评审。")
    brief = inside(root, "brief.md").as_posix()
    print(f"\n[查看中立任务书 brief.md](<{brief}>)")
    pack_info = state.get("evidence_pack")
    ev_mode = config.get("evidence_mode", "prefab" if pack_info else "closed")
    ev_label = EVIDENCE_MODE_LABELS.get(ev_mode, "自主联网")
    if ev_mode == "prefab" and pack_info:
        ev_label = f"裁判预制（已冻结 {len(pack_info.get('ids', []))} 条）"
    static_info = state.get("static_skills")
    if static_info and static_info.get("cards"):
        names = [card["name"] for card in static_info["cards"]]
        skill_label = (", ".join(names[:6]) + f" 等共 {len(names)} 个" if len(names) > 6 else ", ".join(names))
    elif config["skills"]:
        names = [Path(item).parent.name for item in config["skills"]]
        skill_label = (", ".join(names[:6]) + f" 等共 {len(names)} 个" if len(names) > 6 else ", ".join(names))
    else:
        skill_label = "none"
    mode_label = "纯裁判" if config.get("pure_judge") else "常规"
    print("\n```text")
    for index, key in enumerate(keys, 1):
        channel = config["channels"][key]
        if channel == "L2":
            binding = config["l2"][key]
            print(f"{index}. {binding['cli']}: {binding['model']}")
        elif channel == "L1":
            source = config["model_sources"].get(key, DEFAULT_SOURCE)
            print(f"{index}. L1: {source}")
        else:
            source = config["model_sources"].get(key, "外部宿主")
            print(f"{index}. L3: {source}")
    print(f"轮数: {config['max_rounds']} | 模式: {mode_label}")
    emp_mode = config.get("empirical_mode", "off")
    emp_label = EMPIRICAL_MODE_LABELS.get(emp_mode, "关闭")
    if emp_mode == "empirical":
        emp_label = "闭环实测（已冻结 shared_eval）" if state.get("eval_spec_sha256") else "闭环实测（确认后冻结 shared_eval）"
    print(f"取证模式: {ev_label} | 实证模式: {emp_label} | Skill: {skill_label}")
    print("```")
    if emp_mode == "empirical":
        print("> 实证闭环说明：阶段 1 前须经 `workspace.py register-eval D` 冻结只读 `shared_eval/`；"
              "各席先提交代码与 `exp_manifest.json`，再由 `exp_runner.py run-queue` 动态调度实跑并回填真实日志回执。")
    print("\n> 取证模式可选：`自主联网`（默认：阶段 1/3 辩手独立检索与离线验算、阶段 2 盲审禁外网）/ `裁判预制` / `纯闭卷`。")
    if ev_mode == "autonomous":
        from probe_env import cli_research_capability
        route_notes = []
        for index, key in enumerate(keys, 1):
            if config["channels"][key] == "L2":
                cli_name = config["l2"][key]["cli"]
                cap = cli_research_capability(cli_name)
                route_notes.append(f"席位 {index}({cli_name})→{cap['label']}")
            else:
                route_notes.append(f"席位 {index}({config['channels'][key]})→代理点菜代跑")
        if route_notes:
            print(f"> 安全路由：{' ｜ '.join(route_notes)}（0 扫盘隔离，单席上限 {config.get('max_tool_calls', DEFAULT_MAX_TOOL_CALLS)} 次调用）。")
    if skill_label == "none":
        try:
            from probe_env import DEFAULT_SKILLS, cache_paths, format_static_skills_preview, read_cache
            cached = read_cache(cache_paths(root.parents[2], DEFAULT_SKILLS.resolve()), DEFAULT_SKILLS.resolve())
            candidates = (cached[2].get("static_skills") or []) if cached else []
            if candidates:
                print(f"\n可选静态 Skill（仅注入只读方法论卡片，不执行脚本）：{format_static_skills_preview(candidates, limit=6)}")
        except (OSError, ValueError):
            pass
    print("\n**请选择下一步（直接回复数字或用自然语言说明）：**\n"
          "1. **直接开跑**：按上述阵容与任务书启动辩论\n"
          "2. **换模型或切换预设**：更换席位模型、切换快速局（`quick`）或开启纯裁判（`Pure Judge`）\n"
          "3. **修改轮数或任务书**：调整最大辩论轮数、补充约束或修改 `brief.md`（也可开启证据包或授权静态 Skill）\n\n"
          "当前仅完成筹备，正式研究尚未启动。")
    if ready_l2_count == 0 or len(ready_l2_families) < 2:
        print("\n> 提示：当前可用外部 CLI 不足或暂未形成跨模型家族配阵，可直接回复「开跑」以当前/宿主模式运行；\n"
              "> 如需接入多模型异构辩论，请执行 `python scripts/probe_env.py --doctor` 查看 `codex` / `codebuddy` / `agy` 的一键安装与登录指引。")


def record_evidence(root, state, args):
    require(not state["closed"] and NAME.fullmatch(args.id), "invalid evidence ID or closed debate")
    require(args.id not in state["evidence"], "evidence ID already registered")
    require(args.receipt.strip() and args.source.strip(), "source and tool receipt are required")
    state["evidence"][args.id] = {"source": args.source.strip(), "receipt": args.receipt.strip(),
                                 "mode": args.mode}
    commit(root, state, "evidence", id=args.id)
    emit(state["evidence"][args.id])


def _collect_research_receipt_summary(state):
    search_ids = set()
    calc_ids = set()
    native_web_calls = 0
    for rec in (state.get("research_receipts") or {}).values():
        if not isinstance(rec, dict):
            continue
        search_ids.update(rec.get("search_ids") or [])
        calc_ids.update(rec.get("calc_ids") or [])
        native_web_calls += int(rec.get("native_web_calls") or 0)
    emp_log_ids = set()
    code_check_ids = set()
    exp_fail_ids = set()
    for rid, rec in (state.get("exp_receipts") or {}).items():
        if not isinstance(rec, dict):
            continue
        status = rec.get("status", "")
        if rid.startswith("R") and status in {"completed", "reused"}:
            emp_log_ids.add(rid)
        elif rid.startswith("K") and status == "code_verified":
            code_check_ids.add(rid)
        elif rid.startswith("F"):
            exp_fail_ids.add(rid)
    return {
        "search_ids": search_ids, "calc_ids": calc_ids, "native_web_calls": native_web_calls,
        "emp_log_ids": emp_log_ids, "code_check_ids": code_check_ids, "exp_fail_ids": exp_fail_ids,
    }


def evidence_warnings(body, evidence, evidence_pack=None, research_receipts=None):
    warnings = []
    prefab_ids = set((evidence_pack or {}).get("ids") or [])
    res = research_receipts or {}
    valid_search_ids = set(res.get("search_ids") or [])
    valid_calc_ids = set(res.get("calc_ids") or [])
    valid_emp_ids = set(res.get("emp_log_ids") or [])
    valid_code_ids = set(res.get("code_check_ids") or [])
    valid_fail_ids = set(res.get("exp_fail_ids") or [])
    native_web_calls = int(res.get("native_web_calls") or 0)
    for line_no, line in enumerate(body.splitlines(), 1):
        cited_prefab = PREFAB_RECEIPT.findall(line)
        valid_prefab = False
        for pe_id in cited_prefab:
            if pe_id in prefab_ids:
                valid_prefab = True
            else:
                warnings.append(f"line {line_no}: unknown pre-built evidence ID: {pe_id}")
        cited_auto = AUTO_SEARCH_RECEIPT.findall(line)
        valid_auto = False
        for s_id in cited_auto:
            if s_id in valid_search_ids or native_web_calls > 0:
                valid_auto = True
            else:
                warnings.append(f"line {line_no}: unverified or fabricated autonomous search receipt: {s_id}")
        cited_calc = TOOL_CALC_RECEIPT.findall(line)
        valid_calc = False
        for t_id in cited_calc:
            if t_id in valid_calc_ids:
                valid_calc = True
            else:
                warnings.append(f"line {line_no}: unverified or fabricated tool calc receipt: {t_id}")
        valid_emp = False
        for r_id in EMP_LOG_RECEIPT.findall(line):
            if r_id in valid_emp_ids:
                valid_emp = True
            else:
                warnings.append(f"line {line_no}: unverified or fabricated empirical log receipt: {r_id}")
        for k_id in CODE_CHECK_RECEIPT.findall(line):
            if k_id in valid_code_ids:
                valid_emp = True
            else:
                warnings.append(f"line {line_no}: unverified or fabricated code check receipt: {k_id}")
        for f_id in EXP_FAIL_RECEIPT.findall(line):
            if f_id in valid_fail_ids:
                valid_emp = True
            else:
                warnings.append(f"line {line_no}: unverified or fabricated experiment failure receipt: {f_id}")
        if "[待实证]" in line or "[未复核]" in line or valid_prefab or valid_auto or valid_calc or valid_emp:
            continue
        proofs = [evidence[key] for key in RECEIPT.findall(line) if key in evidence]
        for citation in CITATION.findall(line):
            value = citation.rstrip(".,;:!?，。；：！？）】")
            if not any(value.casefold() == proof["source"].casefold() for proof in proofs):
                warnings.append(f"line {line_no}: link or publication ID requires [待实证] or matching evidence: {value}")
        if "[设定值]" not in line:
            # Publication identifiers contain digits with no measurement meaning.
            for metric in dict.fromkeys(MEASURE.findall(CITATION.sub("", line))):
                normalized = re.sub(r"\s+", "", metric).casefold()
                if not any(proof["mode"] == "measured" and
                           normalized == re.sub(r"\s+", "", proof["source"]).casefold()
                           for proof in proofs):
                    warnings.append(f"line {line_no}: metric requires [待实证], [设定值] or a measured receipt: {metric}")
    return warnings


def verify_final_revision(root, original_sha256, current_sha256):
    """Keep the closed state's registration anchored to its original report."""
    revision = read_json(inside(root, "final/revision_v2.json"))
    require(isinstance(revision, dict) and revision.get("schema") == 1
            and revision.get("original_sha256") == original_sha256
            and revision.get("sha256") == current_sha256,
            "current final.md does not match its revision manifest")
    original = inside(root, "final/archive_v1/final.md").read_bytes()
    require(hashlib.sha256(original).hexdigest() == original_sha256,
            "archived original final.md does not match the closed state")


def inspect_artifact(root, state, relative, kind):
    path = inside(root, relative)
    relative = path.relative_to(root).as_posix()
    require(relative in {"brief.md", "final/final.md",
                         "shared_evidence/evidence_pack.md", "shared_evidence/manifest.json",
                         "shared_eval/eval_spec.json", "shared_eval/manifest.json"} or
            (re.fullmatch(r"(?:round_0[0-6]|handoff|shared_skills|shared_eval)/.+", relative)
             and path.suffix.lower() in {".md", ".json", ".txt"}),
            "artifact must be a debate document")
    with path.open("rb") as stream:
        data = stream.read()
    body = data.decode("utf-8-sig")
    require(bool(body.strip()), f"empty artifact: {relative}")
    digest = hashlib.sha256(data).hexdigest()
    prior = next((entry for entry in state["paths"].values()
                  if entry["path"].casefold() == relative.casefold()), None)
    if prior:
        if (relative == "final/final.md" and state.get("closed")
                and inside(root, "final/revision_v2.json").is_file()):
            verify_final_revision(root, prior["sha256"], digest)
        else:
            require(prior["sha256"] == digest, f"historical artifact changed: {relative}")
    chinese = len(re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
                            r"\U00020000-\U000323af]", body))
    ascii_words = len(re.findall(r"[A-Za-z]+(?:[-'][A-Za-z]+)*", body))
    units = chinese + ascii_words
    if kind == "generic":
        parts = Path(relative).parts
        kind = ("final" if relative == "final/final.md" else
                "report" if len(parts) > 2 and parts[1] in {"raw_reports", "revisions", "proposals"} else
                "review" if len(parts) > 2 and parts[1] in {"raw_reviews", "reviews_blind"} else
                "response" if len(parts) > 2 and parts[1] == "responses" else kind)
    warnings = (evidence_warnings(body, state["evidence"], state.get("evidence_pack"),
                                  _collect_research_receipt_summary(state))
                if kind in {"report", "review", "final"} else [])
    return {"path": relative, "sha256": digest, "bytes": len(data), "units": units,
            "kind": kind, "warnings": warnings + (prior.get("format_warnings", []) if prior else [])}


def register(state, label, record):
    require(NAME.fullmatch(label), "invalid artifact label")
    for old_label, old in state["paths"].items():
        require(old_label.casefold() != label.casefold(), "artifact label already registered")
        require(old["path"].casefold() != record["path"].casefold(),
                "artifact path already registered; use a new version path")
    state["paths"][label] = record


def verify_history(root, state):
    problems = []
    for label, entry in state["paths"].items():
        try:
            inspect_artifact(root, state, entry["path"], entry["kind"])
        except (OSError, ValueError) as error:
            problems.append({"label": label, "error": str(error)})
    return problems


def validate(root, state, args):
    if args.path is None:
        require(args.record is None, "--record requires an artifact path")
        problems = verify_history(root, state)
        warnings = {}
        for label, entry in state["paths"].items():
            if not any(problem["label"] == label for problem in problems):
                found = inspect_artifact(root, state, entry["path"], entry["kind"])["warnings"]
                if found:
                    warnings[label] = found
        emit({"ok": not problems, "checked": len(state["paths"]),
              "problems": problems, "warnings": warnings})
        return int(bool(problems))
    record = inspect_artifact(root, state, args.path, args.kind)
    if not any(item["path"].casefold() == record["path"].casefold() for item in state["paths"].values()):
        body = inside(root, record["path"]).read_text(encoding="utf-8-sig")
        record["format_warnings"] = validate_deliverable(root, state, None, record["kind"], body)
        record["warnings"].extend(record["format_warnings"])
    if args.record:
        require(not state["closed"], "debate is closed")
        register(state, args.record, record)
        commit(root, state, "artifact", label=args.record)
    emit({"ok": True, **record})
    return 0


def status(root, state, args):
    problems = verify_history(root, state)
    latest = None
    logged_gates = []
    log_issues = []
    try:
        with inside(root, "events.jsonl").open(encoding="utf-8") as stream:
            for line_no, line in enumerate(stream, 1):
                try:
                    event = json.loads(line)
                    revision = event["revision"]
                    if event.get("previous_stage") == 4:
                        logged_gates.append(event.get("gate"))
                    require(isinstance(revision, int), "invalid event revision")
                    if latest is not None and revision != latest + 1:
                        log_issues.append(f"revision gap at line {line_no}")
                    latest = revision
                except (TypeError, ValueError, KeyError):
                    log_issues.append(f"invalid event at line {line_no}")
    except (OSError, UnicodeError) as error:
        log_issues.append(str(error))
    if latest != state["revision"]:
        log_issues.append("latest event does not match state revision")
    if logged_gates != state["gates"]:
        log_issues.append("gate events do not match state")
    audit_path = audit_snapshot(root, state, "status", requested=True) if args.audit else None
    emit({"debate": str(root), "state": state, "history_ok": not problems,
          "history_problems": problems, "log_warnings": log_issues, "audit_path": audit_path})
    return int(bool(problems))


def make_dir(root, state, args):
    require(not state["closed"], "debate is closed")
    require(re.fullmatch(r"(?:round_0[0-6]|handoff|final|private|shared_evidence|shared_skills|shared_eval)"
                         r"(?:/[A-Za-z0-9][A-Za-z0-9_.-]*)*", args.path),
            "use a permitted runtime directory")
    target = inside(root, args.path)
    target.mkdir(parents=True, exist_ok=True)
    emit({"directory": str(target)})


def active_tasks(state):
    return [task for task in state["tasks"].values()
            if (task["stage"], task["round"]) == (state["stage"], state["round"])
            and task["status"] != "completed" and not task.get("skipped")]


def effective(state):
    return set(state["config"]["participants"]) - set(state["excluded"])


def current_tasks(state):
    return [task for task in state["tasks"].values()
            if (task["stage"], task["round"]) == (state["stage"], state["round"])
            and task["participant"] in effective(state)]


def slots(stage):
    return {1: {"raw_reports": "report"}, 2: {"raw_reviews": "review"},
            3: {"responses": "response", "revisions": "report"}}[stage]


def output_paths(task):
    stem = f"{task['route']}-a{task['attempt']}"
    return {slot: f"round_{task['round']:02d}/{slot}/{stem}.md"
            for slot in slots(task["stage"])}


def published_text(root, state, relative):
    entry = next((item for item in state["paths"].values() if item["path"] == relative), None)
    require(entry, f"register this input first: {relative}")
    raw = inside(root, relative).read_bytes()
    require(hashlib.sha256(raw).hexdigest() == entry["sha256"], f"historical artifact changed: {relative}")
    return raw.decode("utf-8-sig")


def proposal_for(root, participant):
    proposals = read_json(inside(root, "private/identity_map.json"))["proposals"]
    alias = next((alias for alias, who in proposals.items() if who == participant), None)
    require(alias, "no proposal alias for participant")
    return alias


def reviews_for(state, participant):
    return sorted(alias for alias, entry in state["review_assignments"].items()
                  if entry["round"] == state["round"] and entry["author"] == participant)


def split_sections(body, pattern):
    matches = list(pattern.finditer(body))
    for i, match in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(body)
        yield match, body[match.end():end]


FIELD_LABEL = re.compile(
    r"(?:\*\*|__)?(?P<name>锚点|理由|成本变化|删减或弱化|替代代价)"
    r"(?:\*\*|__)?[ \t]*[：:](?:\*\*|__)?[ \t]*")
NO_COST = re.compile(r"^无(?:$|[\s（(，,。；;：:、—–-])")


def fields(body, warnings, context):
    matches = list(FIELD_LABEL.finditer(body))
    result = {}
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(body)
        name = match["name"]
        prefix = body[body.rfind("\n", 0, match.start()) + 1:match.start()].strip()
        if prefix:
            warnings.append(f"{context}: parsed inline or decorated field {name}")
        result.setdefault(name, body[match.end():end].strip())
    return result


def report_sections(body):
    headings = list(re.finditer(r"(?m)^[ \t]*#{1,6}[ \t]+(.+?)[ \t]*#*[ \t]*$", body))
    sections = []
    for index, match in enumerate(headings):
        end = headings[index + 1].start() if index + 1 < len(headings) else len(body)
        title = re.sub(r"^(?:\d+[.、]|[一二三四五六七八九十]+、)[ \t]*", "", match[1].strip("*_ "))
        title = re.split(r"[：:（(]", title, maxsplit=1)[0].strip()
        sections.append((title, body[match.end():end].strip()))
    return sections


def validate_final(final):
    headers = list(re.finditer(r"^(#{1,6})[ \t]+([^\r\n]+?)[ \t]*$", final, re.MULTILINE))
    populated = []
    for index, header in enumerate(headers):
        end = next((following.start() for following in headers[index + 1:]
                    if len(following[1]) <= len(header[1])), len(final))
        section = final[header.end():end]
        if any(line.strip() and not line.lstrip().startswith("#") for line in section.splitlines()):
            populated.append(header[2].strip())
    populated_set = set(populated)
    classic_required = {"最推荐方案", "备选方案", "不推荐方案及原因", "适用条件",
                        "未解争议", "下一步验证实验"}
    if classic_required <= populated_set:
        return
    # Deep research report format: verify all core semantic pillars are populated.
    normalized = [
        re.sub(r"^(?:[一二三四五六七八九十]+、|\d+(?:\.\d+)*[.、\s]+)", "", title).strip("`*_ ")
        for title in populated
    ]
    joined = "\n".join(normalized)
    pillars = {
        "核心结论或首选方案": r"核心结论|一页看懂|最推荐|首选",
        "备选与横向对比": r"备选|对比|全景|路线",
        "边界与不推荐或争议": r"不推荐|踩坑|红线|适用条件|边界|未解争议|局限",
        "实证与验证实验": r"验证|实证|实验",
    }
    missing = [label for label, pattern in pillars.items() if not re.search(pattern, joined)]
    require(not missing and len(populated) >= 4,
            "final.md is missing required sections or content"
            + (f" ({', '.join(missing)})" if missing else ""))


def validate_deliverable(root, state, task, kind, body):
    body = body.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").strip()
    require(body, f"empty {kind} body")
    warnings = []
    if kind == "report":
        sections = report_sections(body)
        for flag in ("核心押注", "主动放弃的代价"):
            require(any(title == flag and content for title, content in sections),
                    f"report needs a populated section: {flag}")
        top = re.sub(r"(?s)^---[ \t]*\n.*?\n---[ \t]*\n", "", body, count=1).lstrip()
        top = re.sub(r"^(?:[ \t]*(?:>[ \t]*)?(?:[-*][ \t]+)?(?:\*\*|__)?本轮采纳(?:的)?静态[ \t]*Skill(?:\*\*|__)?[ \t]*[：:][^\n]*\n)+", "", top, count=1, flags=re.I).lstrip()
        top = re.sub(r"^#[ \t]+[^\n]*\n", "", top, count=1).lstrip()
        top = re.sub(r"^(?:[ \t]*(?:>[ \t]*)?(?:[-*][ \t]+)?(?:\*\*|__)?本轮采纳(?:的)?静态[ \t]*Skill(?:\*\*|__)?[ \t]*[：:][^\n]*\n)+", "", top, count=1, flags=re.I).lstrip()
        summary = re.match(
            r"^(?:#{1,6}[ \t]+)?(?:\*\*|__)?(?:结构化核心摘要|核心摘要|摘要)"
            r"(?:\*\*|__)?[ \t]*(?:[：:](?:\*\*|__)?[ \t]*|\n)", top)
        require(summary, "report needs a core summary at the top")
        content = re.split(r"(?m)^[ \t]*#{1,6}[ \t]+", top[summary.end():], maxsplit=1)[0]
        require(content.strip(), "report core summary is empty")
        if len(re.sub(r"\s+", "", content)) > 300:
            warnings.append("core summary exceeds 300 characters; keep the opening summary concise")
        static_info = state.get("static_skills")
        if static_info and static_info.get("cards") and not STATIC_SKILL_AUDIT_LINE.search(body):
            warnings.append("report is missing the lightweight static skill audit line (本轮采纳静态 Skill：... / 未使用)")
    elif kind == "review":
        items = list(split_sections(body, REVIEW_HEADING))
        require(items and len({m[1] for m, _ in items}) == len(items),
                "review needs unique structured criticism headings")
        declared = re.findall(r"(?m)^[ \t]*#{2,6}[ \t]*(?:\*\*)?(C\d{2,})\b", body)
        require(declared == [m[1] for m, _ in items], "review criticism heading lacks category or severity")
        require(len(items) <= MAX_CRITIQUES_PER_REVIEW,
                f"review has {len(items)} critiques, exceeding the hard limit of {MAX_CRITIQUES_PER_REVIEW}; "
                "merge overlapping issues and focus on the top 3-5")
        if len(items) < RECOMMENDED_MIN_CRITIQUES:
            warnings.append(f"review has only {len(items)} critiques (recommended 3-5); Judge should check depth")
        for match, section in items:
            require(FIELD_LABEL.sub("", section).strip(" *\t\n-"), f"{match[1]} has no criticism body")
            values = fields(section, warnings, match[1])
            if not values.get("锚点"):
                warnings.append(f"{match[1]}: Judge should check the cited passage")
            if match[2] == "权衡分歧" and values.get("替代代价", "") in {"", "无", "不适用", "略", "待定"}:
                warnings.append(f"{match[1]}: Judge should check the concrete cost of the alternative")
    elif kind == "final":
        validate_final(body)
    elif kind == "response":
        items = list(split_sections(body, RESPONSE_HEADING))
        require(items, "response needs structured sections and stance labels")
        declared = re.findall(r"(?m)^[ \t]*#{2,6}[ \t]*(?:\*\*)?(Review_\d{2,})\b", body)
        require(declared == [m[1] for m, _ in items], "response heading lacks a valid stance label")
        actual = set()
        for match, section in items:
            review_id, issue, choice = match.groups()
            context = f"{review_id}/{issue}"
            require(FIELD_LABEL.sub("", section).strip(" *\t\n-"), f"{context} has no response body")
            require((review_id, issue) not in actual, f"{context} appears more than once")
            actual.add((review_id, issue))
            values = fields(section, warnings, context)
            if not values.get("理由"):
                warnings.append(f"{context}: Judge should check the rationale")
            cost = values.get("成本变化", "")
            if not cost:
                warnings.append(f"{context}: Judge should check the reported cost change")
            elif NO_COST.match(cost):
                if cost != "无":
                    warnings.append(f"{context}: parsed 无 with explanation; Judge should check for validation costs")
            elif choice in {"接受", "部分接受"} and values.get("删减或弱化", "") in {"", "无", "不适用", "略", "待定"}:
                warnings.append(f"{context}: Judge should check what capability is cut or weakened")
        if task is not None:
            alias = proposal_for(root, task["participant"])
            expected = set()
            for review_id in reviews_for(state, task["participant"]):
                path = f"round_{task['round']:02d}/reviews_blind/{alias}/{review_id}.md"
                review = published_text(root, state, path)
                expected.update((review_id, match[1]) for match in REVIEW_HEADING.finditer(review))
            require(expected and actual == expected, "response must cover each anonymous critique exactly once")
    return warnings


def record_task_outputs(root, state, task, entries):
    planned = output_paths(task)
    by_path = {path: slot for slot, path in planned.items()}
    require(len(entries) == len(planned), "stage artifacts are incomplete")
    for entry in entries:
        label, sep, relative = entry.partition("=")
        relative = Path(relative).as_posix()
        slot = by_path.pop(relative, None)
        require(sep and slot, "use the attempt-specific output paths assigned to this job")
        kind = slots(task["stage"])[slot]
        record = inspect_artifact(root, state, relative, kind)
        raw = inside(root, relative).read_bytes()
        require(hashlib.sha256(raw).hexdigest() == record["sha256"], "output changed before registration")
        record["format_warnings"] = validate_deliverable(root, state, task, kind, raw.decode("utf-8-sig"))
        record["warnings"].extend(record["format_warnings"])
        register(state, label, record)
        task["paths"].append(label)


def ensure_safe_readonly_source(root, path):
    resolved = Path(path).expanduser().resolve()
    require(resolved.is_file(), f"read-only source does not exist: {path}")
    if root in resolved.parents:
        rel = resolved.relative_to(root)
        top_part = rel.parts[0] if rel.parts else ""
        require(not (top_part in {"private", "handoff", "final"} or re.fullmatch(r"round_0[0-6]", top_part)),
                f"forbidden source inside debate runtime/private directory: {rel.as_posix()}")
    return resolved


def before_stage1_dispatch(state):
    return (not state["closed"] and (
        state["stage"] == 0 or
        (state["stage"] == 1 and not any(task["stage"] == 1 for task in state["tasks"].values()))
    ))


def register_evidence_pack(root, state, args):
    require(before_stage1_dispatch(state),
            "evidence pack must be frozen before stage 1 tasks are dispatched")
    require(not state.get("evidence_pack_sha256"), "evidence pack is already frozen and read-only")
    pack_rel = "shared_evidence/evidence_pack.md"
    manifest_rel = "shared_evidence/manifest.json"
    pack_path = inside(root, pack_rel)
    if args.pack:
        src_pack = ensure_safe_readonly_source(root, args.pack)
        raw = src_pack.read_bytes()
        body = raw.decode("utf-8-sig")
        require(bool(body.strip()), "evidence pack is empty")
        publish_once(pack_path, raw)
    else:
        require(pack_path.is_file(), "shared_evidence/evidence_pack.md not found; create it or pass --pack")
        raw = pack_path.read_bytes()
        body = raw.decode("utf-8-sig")
        require(bool(body.strip()), "evidence pack is empty")
    require("identity_map.json" not in body, "evidence pack must not reference identity_map.json")
    frozen_at = now()
    pack_sha256 = hashlib.sha256(raw).hexdigest()
    pe_ids = sorted(set(PREFAB_RECEIPT.findall(body)))
    sources = []
    seen_sources = set()
    for item in args.source:
        resolved = ensure_safe_readonly_source(root, item)
        key = str(resolved).casefold()
        if key in seen_sources:
            continue
        seen_sources.add(key)
        sraw = resolved.read_bytes()
        sources.append({
            "path": str(resolved),
            "sha256": hashlib.sha256(sraw).hexdigest(),
            "bytes": len(sraw),
            "frozen_at": frozen_at,
        })
    manifest = {
        "schema": 1,
        "frozen_at": frozen_at,
        "evidence_pack": {
            "path": pack_rel,
            "sha256": pack_sha256,
            "bytes": len(raw),
            "ids": pe_ids,
        },
        "sources": sources,
    }
    manifest_path = inside(root, manifest_rel)
    manifest_bytes = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    publish_once(manifest_path, manifest_bytes)
    register(state, "evidence_pack", inspect_artifact(root, state, pack_rel, "generic"))
    register(state, "evidence_pack_manifest", inspect_artifact(root, state, manifest_rel, "generic"))
    state["evidence_pack_sha256"] = pack_sha256
    state["evidence_pack"] = {
        "path": pack_rel,
        "manifest": manifest_rel,
        "sha256": pack_sha256,
        "frozen_at": frozen_at,
        "ids": pe_ids,
        "sources": sources,
    }
    commit(root, state, "evidence_pack", sha256=pack_sha256, ids=pe_ids)
    emit(state["evidence_pack"])


def distill_skill_card(skill_md_path, max_chars):
    from probe_env import classify_static_skill, metadata

    resolved = Path(skill_md_path).expanduser().resolve()
    require(resolved.is_file() and resolved.name == "SKILL.md",
            f"static skill source must point to an existing SKILL.md: {skill_md_path}")
    record = metadata(resolved)
    require(record is not None, f"invalid SKILL.md frontmatter: {skill_md_path}")
    ok, reason = classify_static_skill(record)
    require(ok or reason == "tool_heavy_skill",
            f"skill {record['name']} is not eligible for read-only static card injection ({reason})")
    raw_text = resolved.read_text(encoding="utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    body = raw_text
    if body.startswith("---\n"):
        sep = re.search(r"(?m)^---\s*$", body[4:])
        if sep is not None:
            body = body[4 + sep.end():].lstrip("\n")
    body = SCRIPT_FENCE.sub("（脚本代码已省略：辩手仅参考只读方法论，不执行任何本地脚本）", body)
    body = re.sub(r"\n{3,}", "\n\n", body).strip()
    header = (f"# 静态方法论卡片：{record['name']}\n"
              f"> 定位：{record['description']}\n"
              f"> 声明：{STATIC_CARD_NOTICE}\n\n")
    full = header + body
    truncated = False
    if len(full) > max_chars:
        suffix = "\n\n> [已按只读方法论卡片上限截断，完整内容未展开]"
        budget = max_chars - len(suffix)
        require(budget > len(header), "max-chars is too small for skill card header")
        cut = full[:budget]
        nl = cut.rfind("\n")
        if nl > len(header) + 80:
            cut = cut[:nl]
        full = cut.rstrip() + suffix
        truncated = True
    return record["name"], record["description"], full.strip() + "\n", truncated


def register_static_skills(root, state, args):
    from probe_env import EXCLUDED_STATIC_SKILLS

    require(before_stage1_dispatch(state),
            "static skill cards must be frozen before stage 1 tasks are dispatched")
    require(not state.get("static_skills_sha256"), "static skill cards are already frozen and read-only")
    require(args.skill_source or args.skill_card,
            "provide at least one --skill-source or --skill-card")
    require(STATIC_CARD_MIN_CHARS <= args.max_chars <= STATIC_CARD_HARD_MAX_CHARS,
            f"--max-chars must be between {STATIC_CARD_MIN_CHARS} and {STATIC_CARD_HARD_MAX_CHARS}")
    frozen_at = now()
    cards = []
    seen_names = set()
    for source in args.skill_source:
        resolved = ensure_safe_readonly_source(root, source)
        name, description, card_text, truncated = distill_skill_card(resolved, args.max_chars)
        require(name.casefold() not in seen_names, f"duplicate static skill name: {name}")
        seen_names.add(name.casefold())
        card_rel = f"shared_skills/{name}.md"
        card_bytes = card_text.encode("utf-8")
        publish_once(inside(root, card_rel), card_bytes)
        register(state, f"static_skill_{name}", inspect_artifact(root, state, card_rel, "generic"))
        cards.append({
            "name": name,
            "description": description,
            "card_path": card_rel,
            "source_path": str(resolved),
            "chars": len(card_text),
            "sha256": hashlib.sha256(card_bytes).hexdigest(),
            "truncated": truncated,
            "frozen_at": frozen_at,
        })
    for entry in args.skill_card:
        name, sep, path_str = entry.partition("=")
        name = name.strip()
        require(sep and NAME.fullmatch(name) and name.casefold() not in EXCLUDED_STATIC_SKILLS,
                f"invalid static skill card binding (expected NAME=PATH): {entry}")
        require(name.casefold() not in seen_names, f"duplicate static skill name: {name}")
        seen_names.add(name.casefold())
        resolved = ensure_safe_readonly_source(root, path_str.strip())
        require(resolved.suffix.lower() not in FORBIDDEN_CARD_SUFFIXES
                and resolved.suffix.lower() in {".md", ".txt"},
                f"static skill card must be a read-only .md/.txt file, not script source: {resolved.name}")
        text = resolved.read_text(encoding="utf-8-sig").replace("\r\n", "\n").replace("\r", "\n").strip()
        require(bool(text), f"static skill card is empty: {resolved}")
        require(len(text) <= STATIC_CARD_HARD_MAX_CHARS,
                f"static skill card {name} exceeds hard cap of {STATIC_CARD_HARD_MAX_CHARS} chars ({len(text)})")
        card_text = text + "\n"
        card_rel = f"shared_skills/{name}.md"
        card_bytes = card_text.encode("utf-8")
        publish_once(inside(root, card_rel), card_bytes)
        register(state, f"static_skill_{name}", inspect_artifact(root, state, card_rel, "generic"))
        first_line = next((line.lstrip("#> ").strip() for line in text.splitlines() if line.strip()), name)
        cards.append({
            "name": name,
            "description": first_line[:160],
            "card_path": card_rel,
            "source_path": str(resolved),
            "chars": len(card_text),
            "sha256": hashlib.sha256(card_bytes).hexdigest(),
            "truncated": False,
            "frozen_at": frozen_at,
        })
    manifest = {
        "schema": 1,
        "frozen_at": frozen_at,
        "notice": STATIC_CARD_NOTICE,
        "max_chars": args.max_chars,
        "cards": cards,
    }
    manifest_rel = "shared_skills/manifest.json"
    manifest_bytes = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    publish_once(inside(root, manifest_rel), manifest_bytes)
    register(state, "static_skills_manifest", inspect_artifact(root, state, manifest_rel, "generic"))
    manifest_sha256 = hashlib.sha256(manifest_bytes).hexdigest()
    state["static_skills_sha256"] = manifest_sha256
    state["static_skills"] = {
        "manifest": manifest_rel,
        "sha256": manifest_sha256,
        "frozen_at": frozen_at,
        "cards": cards,
    }
    commit(root, state, "static_skills", sha256=manifest_sha256, count=len(cards))
    emit(state["static_skills"])


def register_eval(root, state, args):
    """Freeze read-only empirical evaluation specification and SHA-256 locks into shared_eval/."""
    require(before_stage1_dispatch(state),
            "eval spec must be frozen before stage 1 tasks are dispatched")
    require(not state.get("eval_spec_sha256"), "eval spec is already frozen and read-only")
    frozen_at = now()
    eval_dir = inside(root, "shared_eval")
    eval_dir.mkdir(parents=True, exist_ok=True)
    locked_files = {}

    def _lock_one(label, src_path, snap_name):
        resolved = ensure_safe_readonly_source(root, src_path)
        raw = resolved.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        snap_rel = f"shared_eval/{snap_name}"
        publish_once(inside(root, snap_rel), raw)
        locked_files[label] = {
            "original_path": str(resolved),
            "snapshot_rel": snap_rel,
            "sha256": digest,
            "bytes": len(raw),
            "frozen_at": frozen_at,
        }
        return resolved, snap_rel, digest

    eval_script_abs = ""
    eval_snapshot_abs = ""
    if args.eval_script:
        resolved, snap_rel, _ = _lock_one("eval_script", args.eval_script, "eval_script_locked.py")
        eval_script_abs = str(resolved)
        eval_snapshot_abs = str(inside(root, snap_rel))

    split_abs = ""
    split_snapshot_abs = ""
    if args.split_manifest:
        ext = Path(args.split_manifest).suffix or ".csv"
        resolved, snap_rel, _ = _lock_one("split_manifest", args.split_manifest, f"split_manifest_locked{ext}")
        split_abs = str(resolved)
        split_snapshot_abs = str(inside(root, snap_rel))

    for idx, extra_file in enumerate(args.lock_file, 1):
        safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", Path(extra_file).name) or f"lock_{idx}"
        _lock_one(f"lock_{idx}_{safe_name}", extra_file, f"locked_{idx}_{safe_name}")

    dataset_dir = ""
    if args.dataset_dir:
        ds_resolved = Path(args.dataset_dir).expanduser().resolve()
        require(ds_resolved.is_dir(), f"dataset_dir does not exist: {args.dataset_dir}")
        dataset_dir = str(ds_resolved)

    repo_dir = ""
    if args.repo_dir:
        rp_resolved = Path(args.repo_dir).expanduser().resolve()
        require(rp_resolved.is_dir(), f"repo_dir does not exist: {args.repo_dir}")
        repo_dir = str(rp_resolved)

    python_exe = str(Path(args.python_exe).expanduser().resolve()) if args.python_exe else sys.executable
    require(Path(python_exe).is_file(), f"python_exe does not exist: {python_exe}")

    eval_spec = {
        "schema": 1,
        "frozen_at": frozen_at,
        "dataset_dir": dataset_dir,
        "repo_dir": repo_dir,
        "python_exe": python_exe,
        "eval_script": eval_script_abs,
        "eval_snapshot_abs": eval_snapshot_abs,
        "eval_args": list(args.eval_arg or []),
        "split_manifest": split_abs,
        "split_manifest_snapshot_abs": split_snapshot_abs,
        "primary_metric": (args.primary_metric or "").strip(),
        "metric_direction": args.metric_direction,
        "default_wall_timeout": int(args.max_wall_seconds),
        "default_idle_timeout": int(args.idle_timeout_seconds),
        "warmup_seconds": float(args.warmup_seconds),
        "min_free_ram_mb": int(args.min_free_ram_mb),
        "min_free_vram_mb": int(args.min_free_vram_mb),
        "locked_files": locked_files,
        "notes": (args.notes or "").strip()[:800],
    }
    spec_rel = "shared_eval/eval_spec.json"
    spec_bytes = (json.dumps(eval_spec, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    publish_once(inside(root, spec_rel), spec_bytes)
    spec_sha = hashlib.sha256(spec_bytes).hexdigest()

    manifest = {
        "schema": 1,
        "frozen_at": frozen_at,
        "eval_spec_sha256": spec_sha,
        "locked_files": locked_files,
    }
    manifest_rel = "shared_eval/manifest.json"
    manifest_bytes = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    publish_once(inside(root, manifest_rel), manifest_bytes)

    register(state, "eval_spec", inspect_artifact(root, state, spec_rel, "generic"))
    register(state, "eval_manifest", inspect_artifact(root, state, manifest_rel, "generic"))
    state["config"]["empirical_mode"] = "empirical"
    state["eval_spec_sha256"] = spec_sha
    state["eval_spec"] = {
        "path": spec_rel,
        "manifest": manifest_rel,
        "sha256": spec_sha,
        "frozen_at": frozen_at,
        "primary_metric": eval_spec["primary_metric"],
        "metric_direction": eval_spec["metric_direction"],
        "has_repo_dir": bool(repo_dir),
        "has_dataset_dir": bool(dataset_dir),
        "locked_count": len(locked_files),
    }
    commit(root, state, "eval_spec", sha256=spec_sha, locked_count=len(locked_files))
    emit(state["eval_spec"])


def frozen_evidence_pack_sections(root, state):
    expected = state.get("evidence_pack_sha256")
    if not expected:
        return []
    rel = "shared_evidence/evidence_pack.md"
    raw = inside(root, rel).read_bytes()
    require(hashlib.sha256(raw).hexdigest() == expected,
            "frozen evidence pack sha256 mismatch")
    body = published_text(root, state, rel)
    return [("裁判预制只读证据包（全席共享、只读冻结；引用须统一标注 [预制凭证:PE0X]，严禁编造编号）", body)]


def frozen_static_skills_sections(root, state):
    info = state.get("static_skills")
    expected = state.get("static_skills_sha256")
    if not (info and expected and info.get("cards")):
        return []
    manifest_rel = info.get("manifest", "shared_skills/manifest.json")
    manifest_raw = inside(root, manifest_rel).read_bytes()
    require(hashlib.sha256(manifest_raw).hexdigest() == expected,
            "frozen static skills manifest sha256 mismatch")
    published_text(root, state, manifest_rel)
    catalog_lines = [
        "以下静态 Skill 方法论卡片为**可选项**，由你自主决定是否采纳及采纳哪几张；切勿为了迎合而强行套用无关框架。",
        f"**严禁伪造执行声明**：{STATIC_CARD_NOTICE}严禁声称“已运行某 Skill 脚本”或“已联网查询”。",
        "**文首轻量审计行**：请在文首（标题附近）增加一行：`本轮采纳静态 Skill：<名称清单，附一句话理由> / 未使用`。",
        "",
        "### 本场授权静态 Skill 目录",
    ]
    for card in info["cards"]:
        catalog_lines.append(f"- `{card['name']}`：{card['description']}")
    sections = [("授权静态 Skill 卡片目录（可选参考，自主决定是否采纳）", "\n".join(catalog_lines))]
    for card in info["cards"]:
        body = published_text(root, state, card["card_path"])
        sections.append((f"静态 Skill 只读卡片：{card['name']}（可选参考，不执行脚本）", body))
    return sections


def packet_paths(task):
    stage = {1: "agent", 2: "review", 3: "revise"}[task["stage"]]
    base = f"handoff/round_{task['round']:02d}_{stage}_{task['route']}_a{task['attempt']}"
    return {"prompt": base + "_prompt.md", "reply": base + "_reply.md"}


def _autonomous_research_section(state, stage, *, seat_web_mode="off", allow_proxy_request=False):
    ev_mode = state["config"].get("evidence_mode", "closed")
    if ev_mode != "autonomous":
        return []
    max_calls = state["config"].get("max_tool_calls", DEFAULT_MAX_TOOL_CALLS)
    if stage == 2:
        if not allow_proxy_request:
            return []
        body = (
            "本场处于**阶段 2 双盲评审**：为防止对手匿名稿内容泄露至外部搜索引擎，**严禁发起对外联网检索**。\n"
            f"若你需要对提案中的公式、量纲或统计口径做离线 Python 验算（或核对提案中已给出的公开 URL），可在首次回复中输出一个 `<!-- COAGENTS:TOOL_REQUEST -->` JSON 块（最多 {max_calls} 项，`type` 仅限 `python_calc` 或已出现在提案中的 `web_fetch`），等待 CoAgents 代跑后私密回填；如无需工具，请直接输出正式评审稿。\n"
            "引用离线验算结果须在同一行标注 `[工具验算:T0X]` 并写明计算摘要；严禁编造未执行的验算编号。"
        )
        return [("阶段 2 盲审安全边界（禁外网检索，仅限可选离线验算）", body)]
    if seat_web_mode == "native_web":
        body = (
            f"本席已启用**受限原生联网模式**（0 本地文件/Shell 权限，单轮上限约 {max_calls} 次检索）。\n"
            "1. 你可以自主检索公开文献、标准与行业一手资料；通过自主检索获得的事实/数据，**必须在同一行标注 `[自主检索:S01]`（顺序递增）并附精确 URL 与简要摘录**。\n"
            "2. 若你还需执行**断网 Python 数值验算**或查阅安全只读 Skill 卡片，可在首次回复中仅输出一个 `<!-- COAGENTS:TOOL_REQUEST -->` JSON 块（`{\"requests\": [{\"type\": \"python_calc\", \"purpose\": \"...\", \"code\": \"...\"}]}`），CoAgents 将在隔离环境代跑并私密回填；否则请直接输出完整正式稿件。\n"
            "3. 严禁编造未查证的 URL、文献编号或 `[自主检索:S0X]` / `[工具验算:T0X]` 徽章，所有关键出处将在阶段 5 由裁判复核。"
        )
        return [("自主联网取证与可核查引用规范（受限原生联网）", body)]
    if allow_proxy_request:
        body = (
            f"本席采用**代理点菜代跑模式**（纯文本 0 本地工具，物理隔离 0 扫盘）。如需自主检索公开资料、抓取公开网页、跑断网 Python 验算或调用安全只读 Skill，请在本次回复中**仅输出如下结构化请求块**（最多 {max_calls} 项），CoAgents 将统一代跑并只向你本席私密回填结果，随后进入正式成稿：\n\n"
            "```markdown\n"
            "<!-- COAGENTS:TOOL_REQUEST -->\n"
            "```json\n"
            "{\n"
            '  "requests": [\n'
            '    {"type": "web_search", "query": "检索关键词", "max_results": 3},\n'
            '    {"type": "web_fetch", "url": "https://example.org/doc"},\n'
            '    {"type": "python_calc", "purpose": "验算目的", "code": "import math\\nprint(round(math.log2(1000), 4))"},\n'
            '    {"type": "skill_lookup", "skill": "安全只读Skill名"}\n'
            "  ]\n"
            "}\n"
            "```\n"
            "<!-- /COAGENTS:TOOL_REQUEST -->\n"
            "```\n\n"
            "如无需额外检索或验算，请直接输出完整正式稿件。凡引用代跑结果，须在同一行标注 `[自主检索:S0X]`（附精确 URL）或 `[工具验算:T0X]`（附计算摘要），严禁伪造未查证编号。"
        )
        return [("自主联网取证与工具点菜规范（代理点菜代跑）", body)]
    return []


def packet_text(root, state, task, *, l2=False, extra_sections=None,
                seat_web_mode="off", allow_proxy_request=False):
    destination = None if l2 else task["handoff"]["reply"]
    stage = task["stage"]
    participant = task["participant"]
    template_rel = STAGE_TEMPLATES[stage]
    rules = (SKILL / template_rel).read_text(encoding="utf-8-sig")
    rubric = (SKILL / "references/rubric.md").read_text(encoding="utf-8-sig")
    if stage == 1:
        instruction = "独立完成中立任务书。独立形成判断。稿末填写两项自主承诺。"
        if state.get("evidence_pack_sha256"):
            instruction += " 如引用裁判预制只读证据包，须统一标注 [预制凭证:PE0X]。"
        if state.get("static_skills_sha256"):
            instruction += " 静态 Skill 卡片为可选项，请自主决定是否采纳并在文首写明“本轮采纳静态 Skill：... / 未使用”。"
        inputs = [("共同任务书", published_text(root, state, "brief.md"))]
        inputs.extend(frozen_evidence_pack_sections(root, state))
        inputs.extend(frozen_static_skills_sections(root, state))
        for skill in state["config"]["skills"]:
            policy = "按授权必用" if state["config"]["skill_policy"] == "required" else "由你判断是否适用"
            inputs.append((f"授权 Skill，{policy}，路径 {skill}", Path(skill).read_text(encoding="utf-8-sig")))
    elif stage == 2:
        alias = proposal_for(root, task["target"])
        relative = f"round_{task['round']:02d}/proposals/{alias}.md"
        instruction = (f"仅评审下列匿名提案。聚焦最高价值的 3–5 条批评（硬上限 {MAX_CRITIQUES_PER_REVIEW} 条，"
                       "同类问题强制合并，优先致命缺陷与核心权衡分歧）。每条批评给出锚点、分类和严重等级。禁止推断或自报身份。")
        if state.get("evidence_pack_sha256"):
            instruction += " 如提案引用 [预制凭证:PE0X]，请对照预制证据包核查是否准确引用或曲解。"
        inputs = [("匿名提案", published_text(root, state, relative))]
        inputs.extend(frozen_evidence_pack_sections(root, state))
        if state["config"].get("empirical_mode") == "empirical" and state.get("exp_receipts"):
            from anonymize import build_exp_blind_bundle
            exp_round = max(0, task["round"] - 1)
            bundle_md = build_exp_blind_bundle(root, state, task["target"], round_num=exp_round, stage2_round=task["round"])
            if bundle_md:
                instruction += " 请同步审计下列匿名代码与不可篡改原始实验日志（重点核查数据泄露、偷换划分、弱基线、硬编码假指标、代码 Bug、静默异常及性能—算力投入产出比）。"
                inputs.append(("匿名代码与不可篡改实验回执（双盲审计材料）", bundle_md))
    else:
        original_stage = 1 if task["round"] == 1 else 3
        previous = next(entry for entry in state["tasks"].values()
                        if entry["stage"] == original_stage and entry["round"] == task["round"] - 1
                        and entry["participant"] == participant and entry["status"] == "completed")
        old_report = next(state["paths"][label]["path"] for label in previous["paths"]
                          if state["paths"][label]["kind"] == "report")
        alias = proposal_for(root, participant)
        instruction = ("逐项回应并交付一份完整新稿。保留可辩护的核心权衡，只要接受或部分接受并新增模块、算力、实验臂、场景、日期簇或统计工作，"
                       "必须填写“删减或弱化：”兑现成本守恒。有证据地坚持原方案可加分，禁止为凑数拒绝，也禁止为取悦评审拼接方案。"
                       "\n修订稿只包含你自己的完整新方案，不要仿写或包含任何裁判终裁章节。"
                       "\n依序输出两个精确分隔行：<!-- COAGENTS:RESPONSE --> 和 <!-- COAGENTS:REVISION -->。"
                       "每个分隔行后放对应全文。分隔行前不加文字。")
        inputs = [("你自己的上一版全文", published_text(root, state, old_report))]
        expected_ids = []
        for review_id in reviews_for(state, participant):
            path = f"round_{task['round']:02d}/reviews_blind/{alias}/{review_id}.md"
            rtext = published_text(root, state, path)
            inputs.append((review_id, rtext))
            expected_ids.extend(f"{review_id} / {m[1]}" for m in REVIEW_HEADING.finditer(rtext))
        require(len(inputs) > 1, "publish all anonymous feedback before creating the revision packet")
        if expected_ids:
            instruction += (f"\n本轮必须且仅能覆盖以下 {len(expected_ids)} 个精确编号（严禁多写或漏写）："
                            + "、".join(expected_ids) + "。")
        inputs.extend(frozen_evidence_pack_sections(root, state))
        inputs.extend(frozen_static_skills_sections(root, state))
    if not extra_sections:
        inputs.extend(_autonomous_research_section(
            state, stage, seat_web_mode=seat_web_mode, allow_proxy_request=allow_proxy_request
        ))
    else:
        inputs.extend(extra_sections)
    text = [
        "# CoAgents 独立任务",
        instruction,
        "请只返回指定的 UTF-8 Markdown 全文。正文和文件不得包含可识别的身份、模型或宿主名称。",
    ]
    if l2:
        if seat_web_mode == "native_web":
            text.append("完整输入由 Judge 通过标准输入提供。仅可使用本会话放行的受限联网检索，严禁读/写本地文件，仅通过标准输出返回。")
        else:
            text.append("完整输入由 Judge 通过标准输入提供。请勿调用本地工具或写盘，仅通过标准输出返回。")
    else:
        text.extend(("把外部模型回复原样存到下列路径后，回原对话回复“继续”。", destination))
    text.append("## 稿件格式\n\n" + rules)
    if stage != 1:
        text.append("## 评分规范\n\n" + rubric)
    text.extend(f"## 输入：{heading}\n\n{content}" for heading, content in inputs)
    return ("\n\n".join(text).rstrip() + "\n").encode("utf-8")


def publish_once(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        publish(path, data)
    except FileExistsError:
        require(path.read_bytes() == data, f"refusing to replace an earlier file: {path.name}")


def manual_pending(root, state, task):
    task["handoff"] = packet_paths(task)
    data = packet_text(root, state, task)
    task["handoff"]["prompt_sha256"] = hashlib.sha256(data).hexdigest()
    return data


def receive_outputs(root, state, task, original):
    paths = output_paths(task)
    body = original.decode("utf-8-sig")
    if task["stage"] == 3:
        normalized = body.strip()
        wrapper = re.fullmatch(r"(?is)(`{3,}|~{3,})(?:markdown|md)?[ \t]*\r?\n(.*?)\r?\n\1", normalized)
        if wrapper:
            normalized = wrapper[2]
        marker = re.compile(r"(?im)^[ \t]*<!--[ \t]*COAGENTS[ \t]*:[ \t]*(RESPONSE|REVISION)"
                            r"[ \t]*-->[ \t]*\r?$")
        sections = list(split_sections(normalized, marker))
        require([match[1].upper() for match, _ in sections] == ["RESPONSE", "REVISION"],
                "revision reply needs the two requested section markers")
        parts = {slot: (value.strip() + "\n").encode("utf-8")
                 for slot, (_, value) in zip(paths, sections)}
    else:
        parts = {next(iter(paths)): original}
    entries = []
    for slot, content in parts.items():
        validate_deliverable(root, state, task, slots(task["stage"])[slot], content.decode("utf-8-sig"))
    for slot, content in parts.items():
        relative = paths[slot]
        publish_once(inside(root, relative), content)
        entries.append(f"{task['route']}-{slot}={relative}")
    return entries


def consume_handoff(root, state, args):
    task = state["tasks"].get(args.id)
    require(task and task["status"] == "manual_pending" and not task.get("skipped")
            and (task["stage"], task["round"]) == (state["stage"], state["round"]),
            "expected an active manual_pending task")
    packet = task["handoff"]
    prompt = inside(root, packet["prompt"])
    if not prompt.exists():
        data = packet_text(root, state, task)
        require(hashlib.sha256(data).hexdigest() == packet["prompt_sha256"],
                "packet inputs changed; recover original inputs or open a new attempt")
        publish_once(prompt, data)
    require(hashlib.sha256(prompt.read_bytes()).hexdigest() == packet["prompt_sha256"],
            "handoff prompt changed")
    reply = inside(root, packet["reply"])
    if not reply.exists():
        emit({"task": args.id, "status": "manual_pending", **packet})
        return
    original = reply.read_bytes()
    require(bool(original.strip()), "empty handoff reply")
    entries = receive_outputs(root, state, task, original)
    receipt = inspect_artifact(root, state, packet["reply"], "generic")
    require(receipt["sha256"] == hashlib.sha256(original).hexdigest(), "handoff reply changed while being read")
    register(state, f"{task['route']}-reply", receipt)
    args = argparse.Namespace(id=args.id, participant=None, target=None, status="completed",
                              attempt=task["attempt"], decision=None, model=None, thread_id=None,
                              artifact=entries, from_handoff=True)
    return change_task(root, state, args)


def change_task(root, state, args):
    require(not state["closed"] and state["stage"] in {1, 2, 3},
            "tasks are allowed only in execution stages")
    require(NAME.fullmatch(args.id), "invalid task identifier")
    tasks = state["tasks"]
    task_id = next((key for key in tasks if key.casefold() == args.id.casefold()), args.id)
    task = tasks.get(task_id)
    prompt_data = None
    if task is None:
        require(args.status == "pending", "register a task as pending first")
        require(args.participant in effective(state), "inactive or unknown participant")
        if state["stage"] == 2:
            require(args.target in effective(state) - {args.participant},
                    "review needs an active target other than the reviewer")
            alias = proposal_for(root, args.target)
            published_text(root, state, f"round_{state['round']:02d}/proposals/{alias}.md")
            existing = sum(task["target"] == args.target for task in current_tasks(state)
                           if not task.get("skipped"))
            if state["config"]["review_mode"] == "targeted":
                require(existing < min(2, len(effective(state)) - 1), "target already has its review assignments")
        else:
            require(args.target is None, "target is only for reviews")
            if state["stage"] == 3:
                alias = proposal_for(root, args.participant)
                assigned = reviews_for(state, args.participant)
                require(assigned, "no anonymous reviews for this author")
                for review_id in assigned:
                    published_text(root, state,
                                   f"round_{state['round']:02d}/reviews_blind/{alias}/{review_id}.md")
        require(not any(entry["participant"] == args.participant
                        and entry.get("target") == args.target for entry in current_tasks(state)),
                "task already exists for this participant and target")
        require(args.attempt is None and not (args.decision or args.artifact
                or args.thread_id or args.model), "record runtime fields after registration")
        task = tasks[task_id] = {
            "participant": args.participant, "target": args.target,
            "stage": state["stage"], "round": state["round"],
            "status": "pending", "attempt": 0, "auto_attempts": 0,
            "route": "job_" + uuid.uuid4().hex[:24],
            "channel": state["config"]["channels"][args.participant], "handoff": None,
            "thread_id": None, "model": None, "paths": [], "attempt_history": [],
        }
        if task["channel"] == "L3":
            task["status"], task["attempt"] = "manual_pending", 1
            prompt_data = manual_pending(root, state, task)
    else:
        require((not args.participant or args.participant == task["participant"])
                and (not args.target or args.target == task["target"]),
                "task participant and target cannot change")
        require((task["stage"], task["round"]) == (state["stage"], state["round"])
                and not task.get("skipped") and task["participant"] not in state["excluded"],
                "task is outside the active stage or was excluded")
        before = task["status"]
        after = args.status
        if after in {"running", "manual_pending"}:
            require(before in {"pending", "failed"}, "only pending or failed tasks can be dispatched")
            require(args.attempt is None and not args.artifact,
                    "attempt is allocated at dispatch")
            if after == "running":
                require(task["channel"] != "L3", "L3 roster seats must use file handoff")
                require(task["channel"] != "L2" or getattr(args, "from_l2", False),
                        "use run-l2 for a pinned L2 seat")
                require(args.decision in {None, "retry"}, "invalid retry decision")
                last = task["attempt_history"][-1] if task["attempt_history"] else None
                automatic = task["auto_attempts"] < 2 and (not last or last["dispatch"] != "manual_pending")
                require(automatic or args.decision == "retry",
                        "automatic retry unavailable; Judge must obtain user decision")
                task["auto_attempts"] += 1
            else:
                require(args.decision in {None, "handoff"}
                        and (before == "pending" or args.decision == "handoff"),
                        "failed tasks need a user handoff decision")
            task["attempt"] += 1
            task["thread_id"] = args.thread_id
            task["model"] = args.model
            task["handoff"] = None
            if after == "manual_pending":
                prompt_data = manual_pending(root, state, task)
        else:
            require(after in {"completed", "failed"} and before in {"running", "manual_pending"},
                    "invalid task transition")
            require(args.attempt == task["attempt"], "missing or stale attempt number")
            require(args.decision is None and bool(args.artifact) == (after == "completed"),
                    "completion requires artifacts; failures cannot register them")
            if args.thread_id:
                task["thread_id"] = args.thread_id
            if args.model:
                task["model"] = args.model
            if after == "completed":
                require(before != "manual_pending" or getattr(args, "from_handoff", False),
                        "receive and preserve the external reply with the handoff command")
                record_task_outputs(root, state, task, args.artifact)
            task["attempt_history"].append({
                "attempt": task["attempt"], "dispatch": before, "status": after,
                "thread_id": task["thread_id"], "model": task["model"],
            })
        task["status"] = after
    commit(root, state, "task", task=task_id, status=task["status"], attempt=task["attempt"])
    if prompt_data is not None:
        publish_once(inside(root, task["handoff"]["prompt"]), prompt_data)
    if not getattr(args, "quiet", False):
        emit({"task": task_id, **task, "output_paths": output_paths(task) if task["attempt"] else {},
              "artifacts": [state["paths"][label] for label in task["paths"]]})


def exclude(root, state, args):
    require(not state["closed"], "debate is closed")
    require(bool(args.reason.strip()), "exclusion requires a reason")
    remaining = effective(state)
    require(args.participant in remaining and len(remaining) > 2,
            "degraded continuation needs at least two effective participants")
    current = [task for task in active_tasks(state) if task["participant"] == args.participant]
    require(any(task["status"] == "failed" for task in current)
            and not any(task["status"] == "running" for task in current),
            "mark the failed attempt and stop running work before exclusion")
    state["excluded"].append(args.participant)
    state["exclusion_reasons"][args.participant] = args.reason.strip()
    for task in active_tasks(state):
        if task.get("target") == args.participant and task["status"] == "running":
            raise ValueError("stop running reviews of the excluded proposal first")
    for task in active_tasks(state):
        if task in current or task.get("target") == args.participant:
            task["skipped"] = True
    commit(root, state, "exclude", participant=args.participant)
    emit({"excluded": args.participant, "effective_count": len(remaining) - 1})


def advance(root, state, args):
    require(not state["closed"], "debate is closed")
    stage = state["stage"]
    gate = None
    require(not args.confirm or stage == 0, "confirmation is for stage 0")
    require(args.gate is None or stage == 4, "round decision is for stage 4")
    require(not active_tasks(state), "resolve current stage tasks before advancing")
    problems = verify_history(root, state)
    require(not problems, f"historical artifact validation failed: {problems}")
    if stage == 0:
        require(args.confirm, "explicit user confirmation is required")
        for binding in state["config"].get("l2", {}).values():
            l2_entry(root, binding)
        if inside(root, "shared_evidence/evidence_pack.md").is_file():
            require(bool(state.get("evidence_pack_sha256")),
                    "shared_evidence/evidence_pack.md exists but is not frozen; run register-evidence-pack first")
        if inside(root, "shared_skills/manifest.json").is_file():
            require(bool(state.get("static_skills_sha256")),
                    "shared_skills/manifest.json exists but is not frozen; run register-static-skills first")
        if inside(root, "shared_eval/eval_spec.json").is_file():
            require(bool(state.get("eval_spec_sha256")),
                    "shared_eval/eval_spec.json exists but is not frozen; run register-eval first")
        record = inspect_artifact(root, state, "brief.md", "generic")
        register(state, "brief", record)
        state["confirmed"] = True
    elif stage in {1, 3}:
        completed = {task["participant"] for task in current_tasks(state)
                     if task["status"] == "completed"}
        require(effective(state) == completed,
                "all effective participants need a completed task")
        if stage == 1:
            state["round"] = 1
    elif stage == 2:
        participants = effective(state)
        reviewers_needed = len(participants) - 1
        if state["config"]["review_mode"] == "targeted":
            reviewers_needed = min(reviewers_needed, 2)
        for author in participants:
            reviewers = {task["participant"] for task in current_tasks(state)
                         if task["status"] == "completed" and task["target"] == author}
            require(len(reviewers) >= reviewers_needed,
                    f"insufficient completed reviews for {author}")
        eligible = [(key, task) for key, task in state["tasks"].items()
                    if (task["stage"], task["round"], task["status"]) == (2, state["round"], "completed")
                    and task["participant"] in participants and task["target"] in participants]
        for key, task in sorted(eligible, key=lambda item: item[1]["route"]):
            index = len(state["review_assignments"]) + 1
            state["review_assignments"][f"Review_{index:02d}"] = {
                "round": state["round"], "assignment": task["route"], "task": key,
                "reviewer": task["participant"], "author": task["target"],
            }
    elif stage == 4:
        require(args.gate and args.reason.strip(), "record a round decision and its evidence")
        has_room = state["round"] < state["config"]["max_rounds"]
        require(args.gate != "continue" or has_room, "maximum rounds reached")
        require(args.gate != "max-rounds" or not has_room, "maximum rounds not yet reached")
        gate = {"round": state["round"], "decision": args.gate, "rationale": args.reason.strip()}
        state["gates"].append(gate)
        if args.gate == "continue":
            state["round"] += 1
            state["stage"] = 2
    elif stage == 5:
        record = inspect_artifact(root, state, "final/final.md", "final")
        final = inside(root, record["path"]).read_text(encoding="utf-8-sig")
        validate_final(final)
        register(state, "final", record)
        state["closed"] = True
    if stage < 5 and not (stage == 4 and args.gate == "continue"):
        state["stage"] += 1
    details = {"previous_stage": stage}
    if gate:
        details["gate"] = gate
    commit(root, state, "advance" if stage < 5 else "close", **details)
    result = {"stage": state["stage"], "round": state["round"], "closed": state["closed"]}
    if stage == 5:
        from export_report import export
        result["warnings"] = record["warnings"]
        try:
            result["exports"] = export(root, state)
        except (OSError, ValueError) as error:
            result["export_error"] = str(error)
            result["export_retry"] = "export_report.py DEBATE"
    emit(result)


def l2_task_args(key, status, *, attempt=None, decision=None, entries=None, thread=None, quiet=False):
    return argparse.Namespace(id=key, status=status, participant=None, target=None,
                              attempt=attempt, decision=decision, thread_id=thread, model=None,
                              artifact=entries or [], from_l2=True, quiet=quiet)


def _proposal_urls_for_stage2(root, state, task):
    if task["stage"] != 2:
        return []
    alias = proposal_for(root, task["target"])
    rel = f"round_{task['round']:02d}/proposals/{alias}.md"
    body = published_text(root, state, rel)
    return [m.rstrip(".,;:!?，。；：！？）】") for m in re.findall(r"https?://[^\s<>\"')\]，。；：！？、）】」』]+", body)]


def _empirical_code_packet(root, state, task):
    """Build Stage 1a / 3a headless code & exp_manifest.json submission prompt."""
    spec = read_json(inside(root, "shared_eval/eval_spec.json"))
    brief = published_text(root, state, "brief.md")
    schema_desc = {
        "mode": "script (或 patch 若提供 repo_dir；阶段 3 可填 reuse_previous 跳过无必要重跑)",
        "entrypoint": "experiment.py",
        "args": [],
        "requires_gpu": False,
        "gpu_count": 0,
        "exclusive_gpu": False,
        "estimated_vram_mb": 0,
        "estimated_ram_mb": 256,
        "cpu_threads": 2,
        "max_wall_seconds": min(300, int(spec.get("default_wall_timeout", 1800))),
        "idle_timeout_seconds": min(120, int(spec.get("default_idle_timeout", 180))),
        "description": "一句话说明本最小验证实验的方法与对照",
        "expected_metrics": [spec["primary_metric"]] if spec.get("primary_metric") else ["score"],
    }
    env_doc = (
        "运行期环境变量（由 exp_runner.py 自动注入，严禁访问 .coagents / private / identity_map.json / ../ 越界路径或递归调用 CoAgents）：\n"
        f"- `COAGENTS_DATASET_DIR`: 只读数据目录（{'已配置' if spec.get('dataset_dir') else '无'}）\n"
        f"- `COAGENTS_SPLIT_MANIFEST`: 只读锁定划分文件（{'已配置' if spec.get('split_manifest') else '无'}）\n"
        "- `COAGENTS_OUTPUT_DIR`: 本作业独占输出目录（请将预测结果写入 `COAGENTS_PRED_PATH` 即 `predictions.csv` 或 `metrics.json`）\n"
        f"- 锁定评测主指标：`{spec.get('primary_metric') or '由 eval.py 输出'}`（方向：`{spec.get('metric_direction', 'max')}`）\n"
        f"- `repo_dir` 可用（支持统一补丁 `patch` 模式）：{'是' if spec.get('repo_dir') else '否（请用独立脚本 script 模式）'}\n"
    )
    if spec.get("notes"):
        env_doc += f"- 实验补充契约：{spec['notes']}\n"
    if spec.get("eval_snapshot_abs"):
        try:
            eval_src = Path(spec["eval_snapshot_abs"]).read_text(encoding="utf-8-sig", errors="replace")[:2500]
            eval_src = re.sub(r"[A-Za-z]:\\+[^\s'\"`<>|()]+", "<LOCKED_PATH>", eval_src)
            eval_src = re.sub(r"[A-Za-z]:/+[^\s'\"`<>|()]+", "<LOCKED_PATH>", eval_src)
            env_doc += "\n### 锁定评测脚本接口参考（只读，跑完后由调度器自动调用）\n```python\n" + eval_src + "\n```\n"
        except OSError:
            pass
    parts = [
        "# CoAgents 实证代码与资源申报任务（无头隔离模式）",
        ("请根据任务书与锁定评测契约，设计并输出你本席的最小验证实验方案。\n"
         "本轮**不要**写完整长篇报告，**仅**依序输出两个精确标记块（不要调用任何本地工具）：\n"
         "1. `<!-- COAGENTS:EXP_MANIFEST -->` 内含一个 JSON 代码块；\n"
         "2. `<!-- COAGENTS:EXP_CODE -->`（或 `<!-- COAGENTS:EXP_PATCH -->`）内含可直接在隔离沙箱运行的 Python 脚本或统一补丁（若阶段 3 选 `reuse_previous` 可省略代码）。\n"
         "严格要求：必须打印简要关键日志；严禁硬编码假指标、严禁泄露或偷换划分、严禁吞错（except: pass）、严禁读写任何私有目录。"),
        f"## `exp_manifest.json` 模板\n```json\n{json.dumps(schema_desc, ensure_ascii=False, indent=2)}\n```",
        f"## 锁定评测契约\n\n{env_doc}",
        f"## 共同任务书\n\n{brief}",
    ]
    if task["stage"] == 3:
        prev_stage = 1 if task["round"] == 1 else 3
        previous = next((e for e in state["tasks"].values()
                         if e["stage"] == prev_stage and e["round"] == task["round"] - 1
                         and e["participant"] == task["participant"] and e["status"] == "completed"), None)
        if previous:
            old_report = next(state["paths"][lbl]["path"] for lbl in previous["paths"]
                              if state["paths"][lbl]["kind"] == "report")
            parts.append("## 你自己的上一版全文\n\n" + published_text(root, state, old_report))
        alias = proposal_for(root, task["participant"])
        for review_id in reviews_for(state, task["participant"]):
            rpath = f"round_{task['round']:02d}/reviews_blind/{alias}/{review_id}.md"
            parts.append(f"## 匿名评审 {review_id}\n\n" + published_text(root, state, rpath))
        prev_recs = [r for r in (state.get("exp_receipts") or {}).values()
                     if r.get("participant") == task["participant"] and r.get("receipt_id", "").startswith(("R", "F"))]
        if prev_recs:
            from exp_runner import format_seat_exp_dossier
            prev_recs.sort(key=lambda r: (r.get("round", 0), r.get("finished_at", "")))
            parts.append("## 你上一轮的真实实验回执\n\n" + format_seat_exp_dossier(root, [prev_recs[-1]]))
        parts.append("提示：若盲审未指出影响实验结论的代码缺陷且无需重跑，可将 `mode` 设为 `\"reuse_previous\"` 节约算力；若需修复 Bug、消融或改进方案，请提交修订后的完整脚本/补丁。")
    return ("\n\n".join(parts).rstrip() + "\n").encode("utf-8")


def run_l2(root, args):
    from probe_env import SecurityViolationError, cli_research_capability, complete_l2_with_audit
    from research_proxy import execute_tool_requests, format_private_dossier, parse_tool_request

    state_path = inside(root, "state.json")
    phase = getattr(args, "phase", "auto")
    with judge_lock(root, wait=5):
        state = read_json(state_path)
        task = state["tasks"].get(args.id)
        require(state["confirmed"] and not state["closed"] and task and task["channel"] == "L2"
                and task["status"] in {"pending", "failed"} and not task.get("skipped")
                and (task["stage"], task["round"]) == (state["stage"], state["round"]),
                "expected an active pending/failed L2 task in a confirmed debate")
        require(task["auto_attempts"] < 2 or args.decision == "retry" or phase in {"code", "write"},
                "automatic retry exhausted; obtain user decision first")
        binding = state["config"].get("l2", {}).get(task["participant"])
        entry = l2_entry(root, binding)
        timeout = args.timeout if args.timeout is not None else binding.get("timeout", DEFAULT_L2_TIMEOUT)
        require(1 <= timeout <= 900, "timeout must be 1–900 seconds")
        emp_mode = state["config"].get("empirical_mode", "off")
        is_emp_stage = (emp_mode == "empirical" and task["stage"] in {1, 3})
        if is_emp_stage:
            require(bool(state.get("eval_spec_sha256")),
                    "empirical mode requires `workspace.py register-eval D` before dispatching stage 1/3 tasks")
        exp_round = 0 if task["stage"] == 1 else task["round"]
        seat_exp_recs = [
            r for r in (state.get("exp_receipts") or {}).values()
            if r.get("participant") == task["participant"]
            and r.get("round") == exp_round
            and r.get("receipt_id", "").startswith(("R", "F"))
            and r.get("status") in {"completed", "reused", "failed", "stalled", "timeout", "security_blocked", "tampered", "resource_exceeded", "no_gpu"}
        ]
        if is_emp_stage and phase == "auto":
            phase = "write" if seat_exp_recs else "code"
        if is_emp_stage and phase == "write":
            require(bool(seat_exp_recs),
                    f"no sealed experiment receipt for {task['participant']} in round {exp_round}; "
                    f"run `--phase code` and `exp_runner.py run-queue D --round {exp_round}` first")

        if is_emp_stage and phase == "code":
            code_attempt = int((task.get("exp") or {}).get("code_attempt", 0)) + 1
            code_packet = _empirical_code_packet(root, state, task)
            sub_base = f"round_{exp_round:02d}/l2_code_inputs/{task['route']}-c{code_attempt}.md"
            publish_once(inside(root, sub_base), code_packet)
            task_participant = task["participant"]
            task_route = task["route"]
        else:
            code_attempt = 0
            task_participant = task["participant"]
            task_route = task["route"]

    if is_emp_stage and phase == "code":
        from exp_runner import enqueue_submission, parse_exp_submission
        with tempfile.TemporaryDirectory(prefix="coagents-l2-code-") as isolated:
            response, thread, _ = complete_l2_with_audit(
                entry, binding["model"], sub_base, code_packet, isolated, timeout, web_mode="off",
            )
        raw_out_rel = f"round_{exp_round:02d}/l2_code_results/{task_route}-c{code_attempt}.md"
        publish_once(inside(root, raw_out_rel), response.encode("utf-8"))
        manifest, code_kind, code_text = parse_exp_submission(response)
        if manifest.get("reuse_previous") is not True and manifest.get("mode") != "reuse_previous":
            manifest["mode"] = code_kind
        item, violations = enqueue_submission(
            root, exp_round,
            job_key=f"{task_route}",
            participant=task_participant,
            route=task_route,
            manifest=manifest,
            code_text=code_text,
        )
        with judge_lock(root, wait=5):
            state = read_json(state_path)
            t = state["tasks"][args.id]
            t["exp"] = {
                "phase": "queued" if not violations else "security_blocked",
                "code_attempt": code_attempt,
                "exp_round": exp_round,
                "job_key": item["job_key"],
                "submission_dir": item["submission_dir"],
                "code_receipt_id": item.get("code_receipt_id"),
                "violations": violations,
                "thread_id": thread,
            }
            commit(root, state, "exp_code_submitted", task=args.id, round=exp_round, blocked=bool(violations))
        emit({"task": args.id, "phase": t["exp"]["phase"], **t["exp"], "code_sha256": item.get("code_sha256", "")})
        return 0

    with judge_lock(root, wait=5):
        state = read_json(state_path)
        task = state["tasks"].get(args.id)
        ev_mode = state["config"].get("evidence_mode", "closed")
        max_tool_calls = state["config"].get("max_tool_calls", DEFAULT_MAX_TOOL_CALLS)
        tool_timeout = state["config"].get("tool_timeout", DEFAULT_TOOL_TIMEOUT)
        cap = cli_research_capability(binding["cli"])
        if ev_mode == "autonomous" and task["stage"] in {1, 3}:
            seat_web_mode = "native_web" if cap["mode"] == "native_web" else "off"
            proxy_allowed = True
        elif ev_mode == "autonomous" and task["stage"] == 2:
            seat_web_mode = "off"
            proxy_allowed = True
        else:
            seat_web_mode = "off"
            proxy_allowed = False
        stage2_urls = _proposal_urls_for_stage2(root, state, task) if task["stage"] == 2 else []
        attempt = task["attempt"] + 1
        base = f"round_{task['round']:02d}"
        stem = f"{task['route']}-a{attempt}"
        source = f"{base}/l2_inputs/{stem}.md"
        result_path = f"{base}/l2_results/{stem}.md"
        extra_sections = None
        if is_emp_stage and phase == "write":
            from exp_runner import format_seat_exp_dossier
            code_rid = (task.get("exp") or {}).get("code_receipt_id")
            seat_exp_recs.sort(key=lambda r: r.get("finished_at", ""))
            dossier = format_seat_exp_dossier(root, [seat_exp_recs[-1]], code_receipt_id=code_rid)
            extra_sections = [("本席真实实验回执与压缩日志摘要（强制据实引用 [实证日志:R0X] / [代码核验:K0X] / [实验失败:F0X]）", dossier)]
        packet = packet_text(root, state, task, l2=True, extra_sections=extra_sections,
                             seat_web_mode=seat_web_mode, allow_proxy_request=proxy_allowed)
        publish_once(inside(root, source), packet)
        register(state, stem + "-input", inspect_artifact(root, state, source, "generic"))
        task["l2"] = {"requested_cli": binding["cli"], "requested_model": binding["model"],
                      "attempt": attempt, "input": source, "timeout": timeout,
                      "input_sha256": hashlib.sha256(packet).hexdigest(),
                      "research_mode": seat_web_mode if seat_web_mode == "native_web" else (
                          "proxy_request" if proxy_allowed else "off")}
        task_stage = task["stage"]
        task_round = task["round"]
        change_task(root, state, l2_task_args(args.id, "running", decision=args.decision, quiet=True))

    failure = None
    response = None
    thread = None
    research_audit = {
        "task_id": args.id,
        "stage": task_stage,
        "round": task_round,
        "cli": binding["cli"],
        "model": binding["model"],
        "mode": seat_web_mode if seat_web_mode == "native_web" else ("proxy_request" if proxy_allowed else "off"),
        "native_tool_calls": [],
        "proxy_receipts": [],
        "degraded": False,
        "degrade_reasons": [],
    }
    try:
        with tempfile.TemporaryDirectory(prefix="coagents-l2-job-") as isolated:
            try:
                response, thread, audit_meta = complete_l2_with_audit(
                    entry, binding["model"], source, packet, isolated, timeout,
                    web_mode=seat_web_mode, max_web_turns=max_tool_calls + 2,
                )
                research_audit["native_tool_calls"] = audit_meta.get("tool_calls", [])
            except SecurityViolationError:
                raise
            except (OSError, ValueError) as first_err:
                if seat_web_mode == "native_web":
                    research_audit["degraded"] = True
                    research_audit["degrade_reasons"].append(f"native_web failed ({first_err}); degraded to pure-text")
                    response, thread, _ = complete_l2_with_audit(
                        entry, binding["model"], source, packet, isolated, timeout, web_mode="off",
                    )
                else:
                    raise

            # Optional two-pass proxy execution if debater emitted a structured TOOL_REQUEST block.
            if proxy_allowed and response:
                reqs = parse_tool_request(response)
                if reqs:
                    proxy_receipts, degraded_cnt = execute_tool_requests(
                        reqs,
                        stage=task_stage,
                        max_calls=max_tool_calls,
                        tool_timeout=tool_timeout,
                        allowed_stage2_urls=stage2_urls,
                    )
                    research_audit["proxy_receipts"] = proxy_receipts
                    if degraded_cnt:
                        research_audit["degraded"] = True
                        research_audit["degrade_reasons"].append(f"{degraded_cnt} proxy tool call(s) degraded/blocked")
                    dossier = format_private_dossier(proxy_receipts)
                    with judge_lock(root, wait=5):
                        cur_state = read_json(state_path)
                        cur_task = cur_state["tasks"][args.id]
                        pass2_packet = packet_text(
                            root, cur_state, cur_task, l2=True,
                            extra_sections=[("本席私密自主取证与验算结果（请直接输出完整正式稿件，勿再输出 TOOL_REQUEST）", dossier)],
                            seat_web_mode="off", allow_proxy_request=False,
                        )
                    response, thread, _ = complete_l2_with_audit(
                        entry, binding["model"], source + ".pass2", pass2_packet, isolated, timeout, web_mode="off",
                    )
    except (OSError, ValueError) as error:
        failure = str(error)

    with judge_lock(root, wait=5):
        state = read_json(state_path)
        task = state["tasks"][args.id]
        require(task["attempt"] == attempt and task["status"] == "running"
                and not task.get("skipped") and task["participant"] in effective(state)
                and (task["stage"], task["round"]) == (state["stage"], state["round"]),
                "stale L2 result; current attempt has changed")
        receipt = task["l2"]
        # Persist private research audit log whenever autonomous mode ran or degraded.
        if (research_audit["native_tool_calls"] or research_audit["proxy_receipts"]
                or research_audit["degraded"]):
            audit_rel = f"private/research/round_{task_round:02d}_{stem}.json"
            audit_path = inside(root, audit_rel)
            audit_path.parent.mkdir(parents=True, exist_ok=True)
            publish_json(audit_path, research_audit, replace=True)
            search_ids = [r["id"] for r in research_audit["proxy_receipts"]
                          if r.get("status") == "ok" and r.get("type") in {"web_search", "web_fetch"}]
            calc_ids = [r["id"] for r in research_audit["proxy_receipts"]
                        if r.get("status") == "ok" and r.get("type") == "python_calc"]
            urls = []
            for r in research_audit["proxy_receipts"]:
                if r.get("status") == "ok":
                    if r.get("url"):
                        urls.append(r["url"])
                    urls.extend(r.get("urls") or [])
            for tc in research_audit["native_tool_calls"]:
                if tc.get("url"):
                    urls.append(tc["url"])
                urls.extend(tc.get("refs") or [])
            summary = {
                "audit_path": audit_rel,
                "mode": research_audit["mode"],
                "native_web_calls": len(research_audit["native_tool_calls"]),
                "proxy_calls": len(research_audit["proxy_receipts"]),
                "search_ids": search_ids,
                "calc_ids": calc_ids,
                "urls": list(dict.fromkeys(urls))[:24],
                "degraded": research_audit["degraded"],
                "degrade_reasons": research_audit["degrade_reasons"],
            }
            state.setdefault("research_receipts", {})[args.id] = summary
            receipt["research"] = summary
            if research_audit["degraded"]:
                append_event(root, {
                    "revision": state["revision"], "at": now(),
                    "event": "research_degraded", "stage": state["stage"],
                    "round": state["round"], "task": args.id,
                    "reasons": research_audit["degrade_reasons"],
                })
        try:
            if failure is not None:
                raise ValueError(failure)
            data = response.encode("utf-8")
            publish_once(inside(root, result_path), data)
            receipt.update(stdout=result_path, stdout_sha256=hashlib.sha256(data).hexdigest())
            entries = receive_outputs(root, state, task, data)
            index = inspect_artifact(root, state, result_path, "generic")
            register(state, stem + "-stdout", index)
            return change_task(root, state, l2_task_args(args.id, "completed", attempt=attempt,
                                                        entries=entries, thread=thread))
        except (OSError, ValueError) as error:
            state = read_json(state_path)
            task = state["tasks"][args.id]
            if task["status"] != "running":
                raise
            task["l2"] = {**receipt, "error": str(error)}
            change_task(root, state, l2_task_args(args.id, "failed", attempt=attempt, quiet=True))
            raise ValueError(str(error)) from error


def verify_citations(root, state, _args):
    """Stage 5 Judge helper: cross-check all [自主检索:S0X] / [工具验算:T0X] badges against private research receipts."""
    receipt_summary = _collect_research_receipt_summary(state)
    verified_sources = {ev["source"].casefold(): eid for eid, ev in state.get("evidence", {}).items()}
    cited_items = []
    unbacked = []
    for label, entry in sorted(state.get("paths", {}).items()):
        if entry.get("kind") not in {"report", "review"}:
            continue
        body = inside(root, entry["path"]).read_text(encoding="utf-8-sig")
        for line_no, line in enumerate(body.splitlines(), 1):
            for sid in AUTO_SEARCH_RECEIPT.findall(line):
                backed = (sid in receipt_summary["search_ids"]) or (receipt_summary["native_web_calls"] > 0)
                urls = [u.rstrip(".,;:!?，。；：！？）】") for u in re.findall(r"https?://[^\s<>\"')\]，。；：！？、）】」』]+", line)]
                judge_ids = [verified_sources[u.casefold()] for u in urls if u.casefold() in verified_sources]
                item = {
                    "artifact": entry["path"], "line": line_no, "badge": f"[自主检索:{sid}]",
                    "backed_by_receipt": backed, "urls": urls, "judge_verified_ids": judge_ids,
                    "snippet": line.strip()[:180],
                }
                (cited_items if backed else unbacked).append(item)
            for tid in TOOL_CALC_RECEIPT.findall(line):
                backed = tid in receipt_summary["calc_ids"]
                item = {
                    "artifact": entry["path"], "line": line_no, "badge": f"[工具验算:{tid}]",
                    "backed_by_receipt": backed, "snippet": line.strip()[:180],
                }
                (cited_items if backed else unbacked).append(item)
            for rid in EMP_LOG_RECEIPT.findall(line):
                backed = rid in receipt_summary["emp_log_ids"]
                item = {
                    "artifact": entry["path"], "line": line_no, "badge": f"[实证日志:{rid}]",
                    "backed_by_receipt": backed, "snippet": line.strip()[:180],
                }
                (cited_items if backed else unbacked).append(item)
            for kid in CODE_CHECK_RECEIPT.findall(line):
                backed = kid in receipt_summary["code_check_ids"]
                item = {
                    "artifact": entry["path"], "line": line_no, "badge": f"[代码核验:{kid}]",
                    "backed_by_receipt": backed, "snippet": line.strip()[:180],
                }
                (cited_items if backed else unbacked).append(item)
            for fid in EXP_FAIL_RECEIPT.findall(line):
                backed = fid in receipt_summary["exp_fail_ids"]
                item = {
                    "artifact": entry["path"], "line": line_no, "badge": f"[实验失败:{fid}]",
                    "backed_by_receipt": backed, "snippet": line.strip()[:180],
                }
                (cited_items if backed else unbacked).append(item)
    emit({
        "evidence_mode": state["config"].get("evidence_mode", "closed"),
        "empirical_mode": state["config"].get("empirical_mode", "off"),
        "recorded_tasks": len(state.get("research_receipts") or {}),
        "exp_receipts_count": len(state.get("exp_receipts") or {}),
        "native_web_calls_total": receipt_summary["native_web_calls"],
        "proxy_search_ids": sorted(receipt_summary["search_ids"]),
        "proxy_calc_ids": sorted(receipt_summary["calc_ids"]),
        "emp_log_ids": sorted(receipt_summary["emp_log_ids"]),
        "code_check_ids": sorted(receipt_summary["code_check_ids"]),
        "exp_fail_ids": sorted(receipt_summary["exp_fail_ids"]),
        "backed_citations": cited_items,
        "unbacked_or_fabricated": unbacked,
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("init")
    setup.add_argument("--workspace", type=Path, default=Path.cwd())
    setup.add_argument("--slug", required=True)
    for command in ("configure", "prepare", "status", "validate", "mkdir", "task", "handoff",
                    "exclude", "advance", "evidence", "run-l2",
                    "register-evidence-pack", "register-static-skills", "register-eval",
                    "verify-citations"):
        commands.add_parser(command).add_argument("debate", type=Path)
    for roster in (setup, commands.choices["configure"]):
        roster.add_argument("--participant", action="append", required=True)
        roster.add_argument("--channel", action="append", default=[])
        roster.add_argument("--display", action="append", default=[])
        roster.add_argument("--model-source", action="append", default=[])
        roster.add_argument("--l2", action="append", default=[], metavar="SEAT=CLI:MODEL")
        roster.add_argument("--pure-judge", action="store_true")
        roster.add_argument("--l2-timeout", action="append", default=[], metavar="SEAT=SECONDS",
                            help=f"override the {DEFAULT_L2_TIMEOUT}s L2 default for a seat")
        roster.add_argument("--max-rounds", type=int, default=1)
        roster.add_argument("--review-mode", choices=("targeted", "all"), default="targeted")
        roster.add_argument("--skill-policy", choices=("required", "auto", "off"), default="auto")
        roster.add_argument("--skill", action="append", default=[])
        roster.add_argument("--evidence-mode", choices=EVIDENCE_MODES, default="autonomous",
                            help="autonomous (自主联网), prefab (裁判预制), or closed (纯闭卷)")
        roster.add_argument("--empirical-mode", choices=EMPIRICAL_MODES, default="off",
                            help="off or empirical (闭环实测)")
        roster.add_argument("--max-tool-calls", type=int, default=DEFAULT_MAX_TOOL_CALLS,
                            help="per-seat per-round autonomous research/tool cap (1–8)")
        roster.add_argument("--tool-timeout", type=int, default=DEFAULT_TOOL_TIMEOUT,
                            help="per-tool hard timeout in seconds (5–60)")
        roster.add_argument("--audit", action="store_true")
    commands.choices["status"].add_argument("--audit", action="store_true")
    commands.choices["handoff"].add_argument("id")
    run = commands.choices["run-l2"]
    run.add_argument("id")
    run.add_argument("--timeout", type=int, help="override this attempt’s configured timeout")
    run.add_argument("--decision", choices=("retry",))
    run.add_argument("--phase", choices=("auto", "code", "write"), default="auto",
                     help="for empirical mode stage 1/3: code submission (1a/3a) or report writing (1b/3b)")
    evidence = commands.choices["evidence"]
    evidence.add_argument("id")
    evidence.add_argument("--source", required=True)
    evidence.add_argument("--receipt", required=True)
    evidence.add_argument("--mode", choices=("lookup", "measured"), required=True)
    ev_pack = commands.choices["register-evidence-pack"]
    ev_pack.add_argument("--pack", type=Path, help="optional source markdown file to freeze into shared_evidence/evidence_pack.md")
    ev_pack.add_argument("--source", action="append", default=[], type=Path,
                         help="read-only reference file paths to hash and record in shared_evidence/manifest.json")
    st_skills = commands.choices["register-static-skills"]
    st_skills.add_argument("--skill-source", action="append", default=[], type=Path,
                           help="SKILL.md path to distill into a compact read-only card under shared_skills/")
    st_skills.add_argument("--skill-card", action="append", default=[], metavar="NAME=PATH",
                           help="pre-distilled read-only markdown card (<=2000 chars) to freeze under shared_skills/")
    st_skills.add_argument("--max-chars", type=int, default=STATIC_CARD_DEFAULT_MAX_CHARS,
                           help=f"hard character cap per distilled card ({STATIC_CARD_MIN_CHARS}-{STATIC_CARD_HARD_MAX_CHARS})")
    reg_eval = commands.choices["register-eval"]
    reg_eval.add_argument("--dataset-dir", type=Path, help="read-only dataset directory")
    reg_eval.add_argument("--repo-dir", type=Path, help="optional read-only repo directory for patch mode")
    reg_eval.add_argument("--python-exe", type=Path, help="Python interpreter used to run experiments & eval")
    reg_eval.add_argument("--eval-script", type=Path, help="locked evaluation script (eval.py) to snapshot and SHA-256 lock")
    reg_eval.add_argument("--eval-arg", action="append", default=[], help="optional extra argument for eval script")
    reg_eval.add_argument("--split-manifest", type=Path, help="locked split CSV/JSON manifest to snapshot and SHA-256 lock")
    reg_eval.add_argument("--lock-file", action="append", default=[], type=Path, help="additional read-only files to lock")
    reg_eval.add_argument("--primary-metric", default="", help="primary metric key emitted by eval script")
    reg_eval.add_argument("--metric-direction", choices=("max", "min"), default="max")
    reg_eval.add_argument("--max-wall-seconds", type=int, default=1800)
    reg_eval.add_argument("--idle-timeout-seconds", type=int, default=180)
    reg_eval.add_argument("--warmup-seconds", type=float, default=8.0)
    reg_eval.add_argument("--min-free-ram-mb", type=int, default=512)
    reg_eval.add_argument("--min-free-vram-mb", type=int, default=512)
    reg_eval.add_argument("--notes", default="", help="extra read-only schema/contract notes for debaters")
    check = commands.choices["validate"]
    check.add_argument("path", nargs="?")
    check.add_argument("--kind", choices=KINDS, default="generic")
    check.add_argument("--record")
    commands.choices["mkdir"].add_argument("path")
    task = commands.choices["task"]
    task.add_argument("id")
    task.add_argument("status", choices=STATES)
    task.add_argument("--participant")
    task.add_argument("--target")
    task.add_argument("--attempt", type=int)
    task.add_argument("--decision", choices=("retry", "handoff"))
    task.add_argument("--thread-id")
    task.add_argument("--model")
    task.add_argument("--artifact", action="append", default=[])
    commands.choices["exclude"].add_argument("participant")
    commands.choices["exclude"].add_argument("--reason", required=True)
    step = commands.choices["advance"]
    step.add_argument("--confirm", action="store_true")
    step.add_argument("--gate", choices=("continue", "max-rounds", "no-material-change", "experiment"))
    step.add_argument("--reason", default="")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    try:
        if args.command == "init":
            return init(args)
        root = debate_root(args.debate)
        if args.command == "run-l2":
            return run_l2(root, args)
        handlers = {"configure": configure, "prepare": prepare, "status": status,
                    "validate": validate, "mkdir": make_dir, "task": change_task,
                    "handoff": consume_handoff, "exclude": exclude, "advance": advance,
                    "evidence": record_evidence,
                    "register-evidence-pack": register_evidence_pack,
                    "register-static-skills": register_static_skills,
                    "register-eval": register_eval,
                    "verify-citations": verify_citations}
        if (args.command in {"prepare", "verify-citations"} or (args.command == "status" and not args.audit)
                or (args.command == "validate" and not args.record)):
            return handlers[args.command](root, read_json(inside(root, "state.json")), args)
        with judge_lock(root):
            return handlers[args.command](root, read_json(inside(root, "state.json")), args)
    except (OSError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
