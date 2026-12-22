"""Probe direct Skill manifests and allowlisted CLI capabilities and optional pinned-model smoke tests."""
import argparse
import ctypes
import datetime as dt
import importlib.metadata
import importlib.util
import json
import os
import queue
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import warnings

sys.dont_write_bytecode = True
from workspace import emit, inside, now, publish_json, read_json, require, runtime_path

COMMANDS = ("codex", "claude", "gemini", "agy", "codebuddy")
L2_CLIS = ("codex", "agy", "codebuddy")
PROFILE_SCHEMA = 3
CACHE_TTL = dt.timedelta(hours=24)
SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}\Z")
DEFAULT_SKILLS = Path.home() / ".agents" / "skills"
DEFAULT_CACHE = Path.home() / ".cache" / "coagents"
EXCLUDED_STATIC_SKILLS = frozenset({"coagents", "research-debate"})
STATIC_SKILL_NOTICE = "仅注入只读方法论卡片，辩手不执行其本地脚本"
PREVIEW_STATIC_SKILLS_LIMIT = 6
SCRIPT_SUFFIXES = frozenset({".py", ".js", ".mjs", ".cjs", ".ts", ".sh", ".ps1", ".bat", ".cmd", ".r"})
TOOL_EXEC_BODY_PATTERN = re.compile(
    r"(?:\b(?:python3?|node|bash|sh|powershell|curl|npm|pip|subprocess|run_command|mcp)\b|"
    r"scripts/[A-Za-z0-9_.-]+\.(?:py|js|sh|ps1|r))", re.I)
HIGH_RISK_SKILL_PATTERNS = (
    ("internal_support", re.compile(r"do not invoke.*standalone|internal shared-reference", re.I)),
    ("disk_write_or_modify", re.compile(
        r"写盘|写入本地|删改|删除文件|修改文件|覆盖文件|编辑文件|同步修正|"
        r"\b(?:write|edit|delete|modify)\s+files?\b|\bgit\s+(?:push|worktree)\b|"
        r"\b(?:uninstall|migrate)\b", re.I)),
    ("publish_or_messaging", re.compile(
        r"发消息|发送消息|消息平台|飞书|推送通知|定时任务|发布到|"
        r"\b(?:feishu|telegram|slack|discord|webhook|cron)\b|"
        r"\b(?:send\s+email|scheduled?\s+automation|messaging\s+platform)\b", re.I)),
    ("remote_or_command_exec", re.compile(
        r"执行(?:远端|本地)?命令|远端命令|外部\s*cli|cad\s*自动化|浏览器自动化|"
        r"\b(?:shell\s+command|run\s+commands?|loop_runner|solidworks|playwright|puppeteer|"
        r"vision\.js|zotero|obsidian|institutional\s+browser)\b", re.I)),
    ("binary_or_file_generation", re.compile(
        r"(?:生成|导出|制作).{0,12}(?:pptx|docx|视频)|"
        r"\b(?:pptx|docx|drawio|downloader)\b|"
        r"\bexport\s+manuscript\s+scientific\s+figures\b", re.I)),
)
WB_BIN = Path("resources/app.asar.unpacked/cli/bin")
AUTH = re.compile(r"authentication required|please (?:log|sign) in|please use /login|not logged in|"
                  r"unauthorized|(?:^|\D)401(?:\D|$)|未登录|请先登录", re.I)
NETWORK = re.compile(r"ENOTFOUND|ECONN|EAI_AGAIN|network (?:error|unreachable)|certificate|TLS|网络", re.I)
DENIED = re.compile(r"permission denied|access is denied|EACCES|EPERM|(?:^|\D)403(?:\D|$)", re.I)
VERSION = re.compile(r"(?<!\w)\d+\.\d+(?:\.\d+)?(?:[-+][A-Za-z0-9.-]+)?")
SAFE_ENV = {
    "PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC", "PROGRAMFILES",
    "PROGRAMFILES(X86)", "PROGRAMDATA", "USERPROFILE", "HOME", "HOMEDRIVE", "HOMEPATH",
    "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL", "CODEX_HOME",
}


def metadata(path):
    with path.open(encoding="utf-8-sig") as stream:
        text = stream.read(16384)
    if not text.startswith("---\n"):
        return None
    separator = re.search(r"(?m)^---\s*$", text[4:])
    if separator is None:
        return None
    head = text[4:4 + separator.start()]
    fields = {}
    for match in re.finditer(r"(?m)^(name|description):[ \t]*(.*)$", head):
        key, value = match.groups()
        value = value.strip()
        if value[:1] in {">", "|"}:
            continuation = []
            for line in head[match.end():].splitlines()[1:]:
                if line and not line[0].isspace():
                    break
                continuation.append(line.strip())
            value = " ".join(line for line in continuation if line)
        if len(value) > 1 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        fields[key] = value
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", fields.get("name", "")):
        return None
    if not fields.get("description"):
        return None
    return {"name": fields["name"], "description": fields["description"], "path": str(path)}


def discover_skills(root):
    entries = []
    skipped = 0
    if not root.is_dir():
        return entries, skipped
    for child in sorted(root.iterdir(), key=lambda item: item.name.casefold()):
        manifest = child / "SKILL.md"
        try:
            if manifest.resolve() != manifest or not manifest.is_file():
                continue
            record = metadata(manifest)
            if record:
                entries.append(record)
            else:
                skipped += 1
        except (OSError, ValueError):
            skipped += 1
    names = {}
    for entry in entries:
        name = entry["name"].casefold()
        names[name] = names.get(name, 0) + 1
    for entry in entries:
        entry["discovery_conflict"] = names[entry["name"].casefold()] > 1
    return entries, skipped


def is_tool_heavy_skill(manifest_path):
    """Detect skills that ship multiple executable scripts and rely on external CLI/script execution."""
    try:
        skill_dir = Path(manifest_path).resolve().parent
        script_count = 0
        for item in skill_dir.rglob("*"):
            if item.is_file() and item.suffix.lower() in SCRIPT_SUFFIXES:
                script_count += 1
                if script_count >= 2:
                    break
        if script_count < 2:
            return False
        text = Path(manifest_path).read_text(encoding="utf-8-sig", errors="replace")[:16384]
        return bool(TOOL_EXEC_BODY_PATTERN.search(text))
    except OSError:
        return False


def classify_static_skill(record):
    name = (record.get("name") or "").strip().casefold()
    if name in EXCLUDED_STATIC_SKILLS:
        return False, "self_or_legacy"
    haystack = f"{record.get('name', '')}\n{record.get('description', '')}"
    for category, pattern in HIGH_RISK_SKILL_PATTERNS:
        if pattern.search(haystack):
            return False, f"high_risk_operation:{category}"
    manifest_path = record.get("path")
    if manifest_path and is_tool_heavy_skill(manifest_path):
        return False, "tool_heavy_skill"
    return True, None


def format_static_skills_preview(skills, limit=PREVIEW_STATIC_SKILLS_LIMIT):
    names = [item["name"] if isinstance(item, dict) else str(item) for item in skills]
    if not names:
        return "无"
    if len(names) <= limit:
        return "、".join(names)
    return "、".join(names[:limit]) + f" 等共 {len(names)} 个（运行 probe_env.py --list-skills 查看全量）"


def discover_static_skills(roots):
    unique_roots = []
    seen_roots = set()
    for root in roots:
        resolved = Path(root).expanduser().resolve()
        if resolved not in seen_roots:
            seen_roots.add(resolved)
            unique_roots.append(resolved)
    all_entries = []
    seen_manifests = set()
    total_skipped = 0
    for root in unique_roots:
        entries, skipped = discover_skills(root)
        total_skipped += skipped
        for entry in entries:
            manifest_key = str(Path(entry["path"]).resolve()).casefold()
            if manifest_key in seen_manifests:
                continue
            seen_manifests.add(manifest_key)
            all_entries.append(dict(entry))
    names = {}
    for entry in all_entries:
        key = entry["name"].casefold()
        names[key] = names.get(key, 0) + 1
    eligible = []
    excluded = []
    for entry in all_entries:
        entry["discovery_conflict"] = names[entry["name"].casefold()] > 1
        ok, reason = classify_static_skill(entry)
        entry["static_eligible"] = ok
        entry["exclude_reason"] = reason
        if ok:
            entry["injection_mode"] = "read_only_methodology_card"
            eligible.append({
                "name": entry["name"],
                "description": entry["description"],
                "path": entry["path"],
                "injection_mode": "read_only_methodology_card",
                "discovery_conflict": entry["discovery_conflict"],
            })
        else:
            excluded.append({
                "name": entry["name"],
                "reason": reason,
                "path": entry["path"],
            })
    return all_entries, eligible, excluded, total_skipped, unique_roots


def effective_path():
    segments = [os.getenv("PATH", "")]
    if os.name == "nt":
        import winreg
        registry = ((winreg.HKEY_CURRENT_USER, "Environment"),
                    (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"))
        for hive, location in registry:
            try:
                with winreg.OpenKey(hive, location) as key:
                    value, _ = winreg.QueryValueEx(key, "Path")
                    if isinstance(value, str):
                        segments.append(os.path.expandvars(value))
            except OSError:
                continue
    return os.pathsep.join(dict.fromkeys(
        entry for segment in segments for entry in segment.split(os.pathsep) if entry))


def path_entry(name, workspace, native_only=False):
    for entry in effective_path().split(os.pathsep):
        directory = Path(entry.strip('"')).expanduser()
        if not directory.is_absolute():
            continue
        variants = [directory / name]
        if os.name == "nt":
            suffixes = {".EXE"} if native_only else {".EXE", ".CMD", ".BAT"}
            variants = [directory / (name + suffix.lower())
                        for suffix in os.getenv("PATHEXT", ".EXE;.CMD;.BAT").split(";")
                        if suffix.upper() in suffixes]
        for candidate in variants:
            exe = shutil.which(str(candidate))
            if exe:
                path = Path(exe).resolve()
                if workspace not in path.parents:
                    return path
    return None


def windows_disks():
    mask = ctypes.windll.kernel32.GetLogicalDrives()
    return [Path(f"{chr(ord('A') + index)}:/") for index in range(26) if mask & (1 << index)]


def workbuddy_roots():
    import winreg

    candidates = []
    for variable in ("LOCALAPPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)"):
        value = os.getenv(variable)
        if value:
            path = Path(value)
            candidates.extend((path / "WorkBuddy", path / "Programs" / "WorkBuddy"))
    candidates.extend(drive / "LenovoSoftstore/Install/WorkBuddy" for drive in windows_disks())
    key_path = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(hive, key_path, 0, winreg.KEY_READ | view) as parent:
                    for index in range(winreg.QueryInfoKey(parent)[0]):
                        try:
                            key_name = winreg.EnumKey(parent, index)
                            with winreg.OpenKey(parent, key_name) as entry:
                                name = winreg.QueryValueEx(entry, "DisplayName")[0]
                                if isinstance(name, str) and re.fullmatch(r"WorkBuddy(?:\s+\d[\d.]*)?", name, re.I):
                                    for field in ("InstallLocation", "DisplayIcon"):
                                        try:
                                            value = winreg.QueryValueEx(entry, field)[0]
                                            path = Path(os.path.expandvars(value).split(",")[0].strip().strip('"'))
                                            if path.is_absolute():
                                                candidates.append(path.parent if field == "DisplayIcon" else path)
                                        except (OSError, TypeError):
                                            continue
                        except OSError:
                            continue
            except OSError:
                continue
    return dict.fromkeys(candidates)


def locate(name, workspace):
    path = path_entry(name, workspace, native_only=name in L2_CLIS)
    if path:
        return path, "path", [str(path)]
    if name == "codex" and os.name == "nt":
        shim = path_entry("codex", workspace, native_only=False)
        roots = []
        if shim:
            roots.append(shim.parent / "node_modules/@openai")
        appdata = os.getenv("APPDATA")
        if appdata:
            roots.append(Path(appdata) / "npm/node_modules/@openai")
        for root in dict.fromkeys(roots):
            for rel in (
                "codex/node_modules/@openai/codex-win32-x64/vendor/x86_64-pc-windows-msvc/bin/codex.exe",
                "codex-win32-x64/vendor/x86_64-pc-windows-msvc/bin/codex.exe",
                "codex/node_modules/@openai/codex-win32-arm64/vendor/aarch64-pc-windows-msvc/bin/codex.exe",
                "codex-win32-arm64/vendor/aarch64-pc-windows-msvc/bin/codex.exe",
            ):
                candidate = root / rel
                if candidate.is_file():
                    resolved = candidate.resolve()
                    if workspace not in resolved.parents:
                        return resolved, "npm_native", [str(resolved)]
    if name == "agy":
        home = Path.home()
        candidates = [home / ".local/bin/agy"]
        if os.name == "nt":
            local = Path(os.getenv("LOCALAPPDATA") or home / "AppData/Local")
            programs = Path(os.getenv("PROGRAMFILES") or (os.getenv("SYSTEMDRIVE", "C:") + "/Program Files"))
            candidates = [local / "agy/bin/agy.exe", home / ".local/bin/agy.exe",
                          programs / "Google/antigravity-cli/agy.exe",
                          local / "Microsoft/WinGet/Links/agy.exe",
                          local / "Programs/antigravity/bin/agy.exe",
                          local / "Programs/antigravity/resources/bin/agy.exe"]
        for candidate in candidates:
            if candidate.is_file():
                path = candidate.resolve()
                if workspace not in path.parents:
                    return path, "known_install", [str(path)]
    if name == "codebuddy" and os.name == "nt":
        local = Path(os.getenv("LOCALAPPDATA") or Path.home() / "AppData/Local")
        standalone = local / "codebuddy/bin/codebuddy.exe"
        if standalone.is_file() and workspace not in standalone.resolve().parents:
            path = standalone.resolve()
            return path, "known_install", [str(path)]
        node = path_entry("node", workspace, native_only=True)
        for root in workbuddy_roots():
            bindir = root / WB_BIN
            for leaf in ("codebuddy.exe", "codebuddy"):
                candidate = bindir / leaf
                if not candidate.is_file():
                    continue
                path = candidate.resolve()
                if workspace in path.parents:
                    continue
                argv = [str(path)] if path.suffix.lower() == ".exe" else (
                    [str(node), str(path)] if node else None)
                return path, "workbuddy_bundle", argv
    path = path_entry(name, workspace)
    return (path, "path", [str(path)]) if path else (None, None, None)


def cli_env(origin):
    env = {key: value for key in SAFE_ENV if (value := os.getenv(key)) is not None}
    env["PATH"] = effective_path()
    env.update({"CODEBUDDY_DISABLE_COMPILE_CACHE": "1", "CODEBUDDY_STARTUP_PROFILE": "0",
                "NODE_DISABLE_COMPILE_CACHE": "1", "DISABLE_TELEMETRY": "1", "NO_COLOR": "1"})
    if origin == "workbuddy_bundle":
        env["CODEBUDDY_FORCE_LITE_WB_BUNDLE"] = "1"
    return env


def invoke(entry, args, cwd, timeout, payload=None):
    from research_proxy import run_process_tree

    return run_process_tree(
        [*entry["launch"], *args],
        cwd=cwd,
        env=cli_env(entry["origin"]),
        timeout=timeout,
        payload=payload,
    )


def model_slug(value):
    return isinstance(value, str) and SLUG.fullmatch(value) and value.lower() not in {"auto", "default"}


def model_ids(name, content):
    if name == "codebuddy":
        supported = re.search(r"--model\s+<[^>]+>[^\n]*?Currently supported:\s*\(([^)]+)\)",
                              content, re.I)
        return list(dict.fromkeys(value for part in supported[1].split(",")
                                  if SLUG.fullmatch(value := part.strip()))) if supported else []
    try:
        payload = json.loads(content)
    except ValueError:
        payload = None
    if isinstance(payload, dict):
        payload = payload.get("models")
    if isinstance(payload, list):
        entries = (item.get("slug", item.get("id")) if isinstance(item, dict) else item
                   for item in payload)
        return list(dict.fromkeys(value for value in entries if model_slug(value)))
    matches = []
    for line in content.splitlines():
        cols = [part.strip() for part in line.strip().strip("|│").split("|" if "|" in line else "│")]
        if len(cols) == 1:
            cols = re.split(r"\s{2,}|\t+", line.strip().lstrip("*• "))
        value = cols[0].strip("`* ")
        if model_slug(value) and re.match(r"^[a-z][a-z0-9._:-]*[-.:][a-z0-9._:-]+$", value):
            matches.append(value)
    return list(dict.fromkeys(matches))


def diagnostic(result):
    stderr = result.stderr.decode("utf-8-sig", errors="replace")
    if AUTH.search(stderr):
        return "authentication_required"
    if NETWORK.search(stderr):
        return "network_error"
    if DENIED.search(stderr):
        return "permission_or_service_denied"
    return "nonzero_exit" if result.returncode else None


def codebuddy_acp_catalog(entry, timeout=15):
    """Read only the CLI's public session model metadata; no model turn is sent."""
    with tempfile.TemporaryDirectory(prefix="coagents-codebuddy-catalog-") as cwd:
        argv = [*entry["launch"], "--acp", "--acp-transport", "stdio",
                "--no-session-persistence"]
        child = subprocess.Popen(argv, cwd=cwd, env=cli_env(entry["origin"]),
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL)
        replies = queue.Queue()
        deadline = time.monotonic() + timeout

        def read_replies():
            with child.stdout:
                for line in child.stdout:
                    try:
                        message = json.loads(line.decode("utf-8-sig"))
                    except (ValueError, UnicodeError):
                        continue
                    if isinstance(message, dict) and message.get("id") in (1, 2):
                        replies.put(message)
            replies.put(None)

        def ask(identifier, method, params):
            request = {"jsonrpc": "2.0", "id": identifier, "method": method, "params": params}
            child.stdin.write((json.dumps(request) + "\n").encode("utf-8"))
            child.stdin.flush()
            while True:
                message = replies.get(timeout=max(0, deadline - time.monotonic()))
                require(message is not None, "CodeBuddy ACP exited before responding")
                if message.get("id") != identifier:
                    continue
                require(isinstance(message.get("result"), dict), "CodeBuddy ACP rejected the request")
                return message["result"]

        listener = threading.Thread(target=read_replies, daemon=True)
        listener.start()
        try:
            ask(1, "initialize", {"protocolVersion": 1, "clientCapabilities": {},
                                  "clientInfo": {"name": "CoAgents", "version": "0.2"}})
            session = ask(2, "session/new", {"cwd": cwd, "mcpServers": []})
            models = session.get("models") or {}
            rows = models.get("availableModels") or []
            if not rows:
                options = [option for option in session.get("configOptions", [])
                           if option.get("id") == "model"]
                rows = options[0].get("options", []) if options else []
            result = {}
            for row in rows:
                if not isinstance(row, dict):
                    continue
                slug = row.get("modelId", row.get("value"))
                if not model_slug(slug):
                    continue
                name = row.get("name")
                result[slug] = (name.strip() if isinstance(name, str) and 0 < len(name.strip()) <= 120
                                and all(char.isprintable() for char in name) else slug)
            require(result, "no model IDs in CodeBuddy ACP session")
            return result
        finally:
            child.stdin.close()
            try:
                child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
            listener.join(timeout=1)


def probe_cli(name, workspace):
    path, origin, launch = locate(name, workspace)
    entry = {"command": name, "installed": None, "found": path is not None,
             "started": None, "accepts_tasks": None, "returns_results": None,
             "path": str(path) if path else None, "origin": origin, "launch": launch,
             "version": None, "models": [], "model_list_source": None,
             "model_list_status": "unavailable", "account_models_confirmed": False,
             "model_names": {}, "verified_models": [], "smoke": {}}
    if not path:
        return entry
    if not launch:
        entry["probe"] = "node_runtime_missing"
        return entry
    batch = os.name == "nt" and path.suffix.lower() in {".cmd", ".bat"}
    if batch and re.search(r'[%!^&|<>()"]', str(path)):
        entry["probe"] = "unsupported_windows_shim_path"
        return entry
    try:
        result = invoke(entry, ["--version"], workspace, 8)
    except subprocess.TimeoutExpired:
        entry.update(started=True, probe="version_timeout")
        return entry
    except OSError:
        entry.update(started=False, probe="could_not_start")
        return entry
    entry.update(started=True, exit_code=result.returncode)
    output = (result.stdout + result.stderr).decode("utf-8-sig", errors="replace")
    version = VERSION.search(output[:2048]) if result.returncode == 0 else None
    if not version:
        entry["probe"] = "version_unconfirmed"
        return entry
    entry.update(version=version.group(), installed=True)
    if name not in L2_CLIS or batch:
        return entry
    if name == "codex":
        try:
            login = invoke(entry, ["login", "status"], workspace, 8)
            logged_in = login.returncode == 0 and bool(
                re.search(rb"^\s*logged in\b", login.stdout + login.stderr, re.I | re.M))
        except (OSError, subprocess.TimeoutExpired):
            logged_in = False
        codex_home = Path(os.getenv("CODEX_HOME") or Path.home() / ".codex")
        cache_file = codex_home / "models_cache.json"
        ids = []
        if cache_file.is_file():
            try:
                raw = json.loads(cache_file.read_text(encoding="utf-8-sig", errors="replace"))
                rows = raw.get("models", raw) if isinstance(raw, dict) else raw
                if isinstance(rows, list):
                    ids = list(dict.fromkeys(
                        row["slug"] for row in rows
                        if isinstance(row, dict) and model_slug(row.get("slug"))))
            except (OSError, ValueError, TypeError):
                ids = []
        entry.update(
            models=ids,
            model_list_source="codex_cache" if ids else None,
            model_list_status=("listed" if ids else ("logged_in" if logged_in else "authentication_required")),
            account_models_confirmed=logged_in,
        )
        return entry
    if name == "codebuddy" and origin != "workbuddy_bundle":
        try:
            directory = codebuddy_acp_catalog(entry)
            entry.update(models=list(directory), model_names=directory,
                         model_list_source="acp_session", model_list_status="listed",
                         account_models_confirmed=True)
            return entry
        except (OSError, ValueError, queue.Empty):
            entry["catalog_probe"] = "acp_unavailable"
    option = ["models"] if name == "agy" else ["--help"]
    try:
        result = invoke(entry, option, workspace, 15)
        if diagnostic(result):
            entry["model_list_status"] = diagnostic(result)
            return entry
        ids = model_ids(name, result.stdout.decode("utf-8-sig"))
        entry.update(models=ids, model_list_source="models_command" if name == "agy" else "local_help",
                     model_list_status="listed" if ids else "no_recognizable_slug",
                     account_models_confirmed=name == "agy" and bool(ids))
    except (OSError, subprocess.TimeoutExpired, UnicodeError):
        entry["model_list_status"] = "inventory_failed"
    return entry


CLI_RESEARCH_CAPABILITIES = {
    "codebuddy": {
        "mode": "native_web",
        "sandbox": "tools_allowlist_web_only",
        "label": "受限原生联网",
        "desc": "仅放行 WebSearch/WebFetch，显式禁用 Read/Bash/PowerShell/Edit/Glob/Grep 与 MCP",
    },
    "codex": {
        "mode": "native_web",
        "sandbox": "no_shell_read_only",
        "label": "受限原生联网",
        "desc": "启用 --search，显式禁用 shell_tool/unified_exec/view_image/apps/browser_use/computer_use 与 MCP",
    },
    "agy": {
        "mode": "proxy_request",
        "sandbox": "zero_tool_proxy",
        "label": "代理点菜代跑",
        "desc": "纯文本 0 原生工具，由 CoAgents 中央代理代跑联网检索与离线验算",
    },
}

CODEBUDDY_DISALLOWED_TOOLS = (
    "Agent,Read,Write,Edit,Bash,PowerShell,Glob,Grep,MultiEdit,NotebookEdit,LS,Task"
)
CODEX_DISABLED_FEATURES = (
    "shell_tool", "unified_exec", "view_image", "apps", "browser_use", "computer_use",
)


def cli_research_capability(name):
    return dict(CLI_RESEARCH_CAPABILITIES.get(name, {
        "mode": "proxy_request",
        "sandbox": "zero_tool_proxy",
        "label": "代理点菜代跑",
        "desc": "纯文本 0 原生工具，由 CoAgents 中央代理代跑",
    }))


def command_options(name, model, *, smoke=False, web_mode="off", max_web_turns=6):
    require(name in L2_CLIS and model_slug(model), "explicit codex/agy/codebuddy model slug required")
    require(web_mode in {"off", "native_web"}, f"unsupported web_mode: {web_mode}")
    disable_flags = []
    for feat in CODEX_DISABLED_FEATURES:
        disable_flags.extend(["--disable", feat])
    if name == "codex":
        prefix = ["--search"] if web_mode == "native_web" else []
        extra = ["--json"] if web_mode == "native_web" else ["--color", "never"]
        return [*prefix, "-a", "never", "exec", *disable_flags,
                "--ignore-user-config", "--ignore-rules",
                "-c", "mcp_servers={}", "--skip-git-repo-check", "--ephemeral",
                "--sandbox", "read-only", *extra, "-m", model]
    if name == "codebuddy":
        if web_mode == "native_web":
            turns = str(max(2, min(int(max_web_turns or 6), 10)))
            return ["-p", "--model", model, "--output-format", "stream-json", "--input-format", "text",
                    "--permission-mode", "bypassPermissions", "--tools=WebSearch,WebFetch",
                    "--disallowedTools", CODEBUDDY_DISALLOWED_TOOLS,
                    "--strict-mcp-config", "--mcp-config", "{}",
                    "--no-session-persistence", "--max-turns", turns]
        return ["-p", "--model", model, "--output-format", "text", "--input-format", "text",
                "--permission-mode", "plan", "--tools=", "--strict-mcp-config",
                "--mcp-config", "{}", "--no-session-persistence", "--max-turns", "1"]
    require(web_mode == "off", "agy does not permit native_web; must route through proxy_request")
    common = ["--model", model, "--mode", "plan", "--disable-slash-commands"]
    if smoke:
        return [*common, "--output-format", "text", "-p"]
    return [*common, "--input-format", "stream-json", "--output-format", "stream-json"]


def response_problem(result, output, *, ignore_stderr_on_zero=False):
    explicit = None if (ignore_stderr_on_zero and result.returncode == 0) else diagnostic(result)
    if explicit:
        return explicit
    value = output.strip()
    if not value:
        return "empty_stdout"
    if "\x1b" in value or "\x00" in value:
        return "contaminated_stdout"
    if (AUTH.search(value) and re.match(r"(?i)^(?:error[:：]?\s*)?(?:authentication|unauthorized|"
                                       r"please|not logged in|未登录|请先登录|401\b)", value)):
        return "authentication_required"
    if re.match(r"(?i)^(?:error[:：]\s*|usage:\s*|unknown model\b|invalid model\b|"
                r"model .{1,128} (?:is not available|not found|not supported)\b)", value):
        return "cli_error_stdout"
    if value.startswith("{"):
        try:
            if isinstance(data := json.loads(value), dict) and data.get("error"):
                return "cli_error_stdout"
        except ValueError:
            pass
    return None


def smoke_model(entry, model):
    report = {"requested_model": model, "status": "unavailable", "checked_at": now(),
              "exit_code": None, "nonempty_utf8": False}
    if not runnable(entry):
        return report
    prompt_text = "只回复 OK 两个字母，不要调用任何工具。"
    try:
        with tempfile.TemporaryDirectory(prefix="coagents-cli-smoke-") as cwd:
            if entry["command"] == "codex":
                out_file = Path(cwd) / "last_message.txt"
                result = invoke(
                    entry,
                    [*command_options("codex", model, smoke=True), "-C", cwd, "-o", str(out_file), "-"],
                    cwd, 65, payload=prompt_text.encode("utf-8"),
                )
                output = (out_file.read_text(encoding="utf-8-sig")
                          if out_file.is_file() and out_file.stat().st_size > 0
                          else result.stdout.decode("utf-8-sig"))
            else:
                result = invoke(entry, [*command_options(entry["command"], model, smoke=True),
                                        prompt_text], cwd, 35)
                output = result.stdout.decode("utf-8-sig")
        report.update(exit_code=result.returncode, stdout_bytes=len(output.encode("utf-8")),
                      stderr_bytes=len(result.stderr))
        problem = response_problem(result, output, ignore_stderr_on_zero=(entry["command"] == "codex"))
        if problem is None:
            report.update(status="ok", nonempty_utf8=True)
        else:
            report["status"] = problem
    except subprocess.TimeoutExpired:
        report["status"] = "timeout"
    except UnicodeError:
        report["status"] = "invalid_utf8"
    except OSError:
        report["status"] = "could_not_start"
    return report


def runnable(entry):
    path = entry.get("path")
    return (entry.get("command") in L2_CLIS and entry.get("installed") is True and path
            and entry.get("launch") and not (os.name == "nt" and Path(path).suffix.lower() in {".cmd", ".bat"}))


class SecurityViolationError(ValueError):
    """Raised when an L2 CLI attempts a forbidden local disk/shell/MCP tool call."""


def _parse_codex_native_web_stream(raw_stdout):
    tool_calls = []
    last_message = ""
    for line in raw_stdout.splitlines():
        row = line.strip()
        if not row or not row.startswith("{"):
            continue
        try:
            event = json.loads(row)
        except ValueError:
            continue
        item = event.get("item") if isinstance(event, dict) else None
        if not isinstance(item, dict):
            continue
        itype = item.get("type", "")
        if itype in {"command_execution", "file_change", "mcp_tool_call", "local_shell_call"}:
            raise SecurityViolationError(f"SECURITY_VIOLATION: codex attempted forbidden tool '{itype}'")
        if itype == "web_search" and event.get("type") == "item.completed":
            query = str(item.get("query") or (item.get("action") or {}).get("query") or "").strip()
            domains = []
            for res in (item.get("results") or []):
                if isinstance(res, dict):
                    dom = res.get("url") or res.get("domain") or ""
                    if dom:
                        domains.append(str(dom))
            tool_calls.append({"tool": "web_search", "query": query[:240], "refs": domains[:8]})
        elif itype == "agent_message" and event.get("type") == "item.completed":
            text = item.get("text")
            if isinstance(text, str) and text.strip():
                last_message = text
    return last_message, tool_calls


def _parse_codebuddy_native_web_stream(raw_stdout):
    tool_calls = []
    final_text = ""
    session_id = None
    for line in raw_stdout.splitlines():
        row = line.strip()
        if not row or not row.startswith("{"):
            continue
        try:
            event = json.loads(row)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        if not session_id and isinstance(event.get("session_id"), str):
            session_id = event["session_id"]
        etype = event.get("type")
        if etype == "assistant":
            content = (event.get("message") or {}).get("content") or []
            for block in content:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "tool_use":
                    tname = str(block.get("name") or "")
                    if tname not in {"WebSearch", "WebFetch"}:
                        raise SecurityViolationError(
                            f"SECURITY_VIOLATION: codebuddy attempted forbidden tool '{tname}'"
                        )
                    tinput = block.get("input") if isinstance(block.get("input"), dict) else {}
                    if tname == "WebFetch":
                        url = str(tinput.get("url") or "").strip()
                        if url and not re.match(r"^https?://", url, re.I):
                            raise SecurityViolationError(
                                f"SECURITY_VIOLATION: codebuddy WebFetch non-http(s) URL '{url[:120]}'"
                            )
                        tool_calls.append({"tool": "WebFetch", "url": url[:400]})
                    else:
                        tool_calls.append({"tool": "WebSearch", "query": str(tinput.get("query") or "")[:240]})
        elif etype == "result":
            if event.get("is_error") or event.get("subtype") != "success":
                raise ValueError(f"L2 codebuddy native_web result error: {event.get('subtype')}")
            res_text = event.get("result")
            if isinstance(res_text, str):
                final_text = res_text
    return final_text, session_id, tool_calls


def complete_l2_with_audit(entry, model, packet_name, packet, cwd, timeout, *, web_mode="off", max_web_turns=6):
    name = entry["command"]
    if web_mode == "native_web":
        instruction = (
            f"输入文件：{packet_name}。完整 UTF-8 内容通过标准输入提供。"
            "你可以使用本会话放行的受限联网检索工具查证公开资料（严禁尝试访问本地文件或写盘），"
            "只返回要求的 UTF-8 Markdown 正文，并对自主检索事实标注 [自主检索:S0X] 与精确 URL。"
        )
    else:
        instruction = (
            f"输入文件：{packet_name}。完整 UTF-8 内容通过标准输入提供。"
            "只使用这份输入完成稿件。不要调用工具或写文件，只返回要求的正文。"
        )
    options = command_options(name, model, web_mode=web_mode, max_web_turns=max_web_turns)
    data = packet
    codex_out = None
    if name == "codex":
        codex_out = Path(cwd) / "codex_last_message.txt"
        options.extend(["-C", cwd, "-o", str(codex_out), "-"])
        data = (instruction + "\n\n").encode("utf-8") + packet
    elif name == "agy":
        message = {"event": "user", "message": {"content": instruction + "\n\n" +
                                               packet.decode("utf-8-sig")}}
        data = (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8")
    else:
        options.append(instruction)
    try:
        result = invoke(entry, options, cwd, timeout, data)
    except subprocess.TimeoutExpired as error:
        raise ValueError("L2 timeout") from error
    except OSError as error:
        raise ValueError("L2 could not start in the current host") from error
    if not (name == "codex" and result.returncode == 0):
        problem = diagnostic(result)
        require(not problem, f"L2 {problem}: exit {result.returncode}")
    try:
        raw_stdout = result.stdout.decode("utf-8-sig")
    except UnicodeError as error:
        raise ValueError("L2 stdout is not valid UTF-8") from error

    thread = None
    audit_meta = {"web_mode": web_mode, "cli": name, "tool_calls": []}

    if name == "codex":
        if web_mode == "native_web":
            stream_msg, tool_calls = _parse_codex_native_web_stream(raw_stdout)
            audit_meta["tool_calls"] = tool_calls
            output = (codex_out.read_text(encoding="utf-8-sig")
                      if codex_out and codex_out.is_file() and codex_out.stat().st_size > 0
                      else stream_msg)
        else:
            output = (codex_out.read_text(encoding="utf-8-sig")
                      if codex_out and codex_out.is_file() and codex_out.stat().st_size > 0
                      else raw_stdout)
        problem = response_problem(result, output, ignore_stderr_on_zero=True)
        require(problem is None, f"L2 {problem}")
        m_sid = re.search(r"(?im)^session id:\s*([A-Za-z0-9._-]+)\s*$",
                          result.stderr.decode("utf-8-sig", errors="replace"))
        if m_sid:
            thread = m_sid.group(1)
    elif name == "codebuddy":
        if web_mode == "native_web":
            output, thread, tool_calls = _parse_codebuddy_native_web_stream(raw_stdout)
            audit_meta["tool_calls"] = tool_calls
            problem = response_problem(result, output, ignore_stderr_on_zero=True)
            require(problem is None, f"L2 {problem}")
        else:
            output = raw_stdout
            problem = response_problem(result, output, ignore_stderr_on_zero=False)
            require(problem is None, f"L2 {problem}")
    else:
        output = raw_stdout
        try:
            events = [json.loads(row) for row in output.splitlines() if row.strip()]
            require(all(item.get("step_update", {}).get("step_type") != "tool" for item in events),
                    "L2 Antigravity reported a tool invocation")
            results = [item["result"] for item in events if item.get("event") == "result"]
            require(len(results) == 1 and results[0].get("status") == "SUCCESS", "L2 incomplete result")
            output = results[0]["response"]
            thread = results[0].get("conversation_id")
        except (KeyError, AttributeError, TypeError, json.JSONDecodeError) as error:
            raise ValueError("invalid Antigravity result stream") from error
    require(isinstance(output, str) and output.strip() and "\x1b" not in output and "\x00" not in output,
            "L2 returned empty or contaminated stdout")
    return (output, thread, audit_meta)


def complete_l2(entry, model, packet_name, packet, cwd, timeout):
    output, thread, _ = complete_l2_with_audit(entry, model, packet_name, packet, cwd, timeout, web_mode="off")
    return (output, thread)


def cache_paths(workspace, skills, primary=DEFAULT_CACHE):
    candidates = []
    for base in (primary, workspace / ".coagents"):
        try:
            if base == workspace / ".coagents":
                inside(workspace, ".coagents")
            path = inside(runtime_path(base), "env_profile.json")
            require(path != skills and skills not in path.parents,
                    "cache must be outside the specified Skill directory")
            if path not in candidates:
                candidates.append(path)
        except (OSError, ValueError):
            continue
    return candidates


def fresh_time(value):
    try:
        stamp = dt.datetime.fromisoformat(value)
        age = dt.datetime.now(dt.timezone.utc) - stamp
        return dt.timedelta(0) <= age < CACHE_TTL
    except (TypeError, ValueError):
        return False


def ready_entry(workspace, name, model):
    root = DEFAULT_SKILLS.resolve()
    cached = read_cache(cache_paths(workspace, root), root)
    require(cached, "refresh the CoAgents profile and verify this pinned CLI/model first")
    entry = next((item for item in cached[2]["cli"] if item.get("command") == name), {})
    proof = entry.get("smoke", {}).get(model, {})
    require(runnable(entry) and proof.get("status") == "ok" and proof.get("nonempty_utf8") is True
            and fresh_time(proof.get("checked_at")),
            f"L2 {name}:{model} lacks a fresh successful smoke test ({proof.get('status', 'untested')})")
    path, origin, launch = locate(name, workspace)
    require(path and str(path) == entry["path"] and origin == entry["origin"] and launch == entry["launch"],
            "L2 launcher changed; refresh and reverify")
    require(entry.get("launcher_stamp") == launcher_stamp(launch),
            "L2 installation changed; refresh and reverify")
    return entry


def launcher_stamp(launch):
    if not launch:
        return None
    paths = [Path(item) for item in launch]
    if len(paths) == 2 and paths[1].name == "codebuddy":
        paths.append(paths[1].parents[1] / "dist/codebuddy-lite-wb.mjs")
    try:
        return [[stat.st_size, stat.st_mtime_ns] for p in paths if (stat := p.stat())]
    except OSError:
        return None


def smoke_requests(args):
    requests = {}
    for item in args:
        name, sep, model = item.partition("=")
        require(sep and name in L2_CLIS and model_slug(model),
                "--smoke expects codex=slug, agy=slug or codebuddy=slug, with an explicit model")
        requests.setdefault(name, set()).add(model)
    return requests


def read_cache(paths, skills):
    fresh = []
    for path in paths:
        try:
            cached = read_json(path)
            stamp = dt.datetime.fromisoformat(cached["probed_at"])
            age = dt.datetime.now(dt.timezone.utc) - stamp
            if (dt.timedelta(0) <= age < CACHE_TTL and cached.get("schema") == PROFILE_SCHEMA
                    and cached.get("skills_root") == str(skills)
                    and isinstance(cached.get("skills"), list) and isinstance(cached.get("cli"), list)):
                fresh.append((stamp, path, cached))
        except (OSError, TypeError, AttributeError, ValueError, KeyError):
            continue
    return max(fresh, key=lambda item: item[0]) if fresh else None


def cached_roster(workspace, profile, preset, pure_judge):
    """Select only pinned models with current cached completion receipts."""
    candidates = []
    if profile and preset != "local":
        for entry in profile["cli"]:
            cli = entry.get("command")
            if cli not in L2_CLIS:
                continue
            for slug in sorted(entry.get("smoke", {})):
                try:
                    ready_entry(workspace, cli, slug)
                except (OSError, ValueError):
                    continue
                family = re.split(r"[-.0-9]", slug.lower(), maxsplit=1)[0]
                light = bool(re.search(r"flash|(?:^|[-_.])(?:lite|mini|haiku|fast|nano)(?:$|[-_.])", slug, re.I))
                candidates.append((cli, slug, family, light))
    selected = []
    if preset == "quick" and any(model[3] for model in candidates):
        candidates = [model for model in candidates if model[3]]
    while candidates and len(selected) < 3:
        seen_cli = {model[0] for model in selected}
        seen_family = {model[2] for model in selected}
        best = max(candidates, key=lambda model: (
            (model[0] not in seen_cli) + (model[2] not in seen_family),
            model[2] not in seen_family, model[3] if preset == "quick" else not model[3]))
        candidates.remove(best)
        selected.append(best)
    if pure_judge:
        require(len(selected) >= 2, "Pure Judge needs two verified L2 seats or explicit L3 seats")
    argv = ["--max-rounds", "1"]
    for index in range(max(2 if selected else 3, len(selected))):
        seat = f"seat-{index + 1}"
        argv += ["--participant", seat]
        if index < len(selected):
            cli, slug, _, _ = selected[index]
            argv += ["--channel", f"{seat}=L2", "--l2", f"{seat}={cli}:{slug}",
                     "--display", f"{seat}={cli}"]
        else:
            argv += ["--display", f"{seat}=宿主 Subagent {index + 1}"]
    if pure_judge:
        argv.append("--pure-judge")
    emit({"preset": preset if selected else "local", "argv": argv,
          "external_seats": len(selected), "verified_cli_count": len({row[0] for row in selected}),
          "model_family_count": len({row[2] for row in selected})})


def doctor(workspace, candidates, skills):
    cached = read_cache(candidates, skills)
    cache_cli = {row["command"]: row for row in cached[2]["cli"]} if cached else {}
    names = ("codex", "codebuddy", "agy")
    is_win = os.name == "nt"
    install = (
        {
            "codex": "npm install -g @openai/codex",
            "codebuddy": "irm https://copilot.tencent.com/cli/install.ps1 | iex",
            "agy": "irm https://antigravity.google/cli/install.ps1 | iex",
        }
        if is_win
        else {
            "codex": "npm install -g @openai/codex",
            "codebuddy": "curl -fsSL https://copilot.tencent.com/cli/install.sh | bash",
            "agy": "curl -fsSL https://antigravity.google/cli/install.sh | bash",
        }
    )
    login_hint = {
        "codex": "codex login",
        "codebuddy": "codebuddy",
        "agy": "agy",
    }
    py_cmd = f"& '{sys.executable}'" if is_win else f"'{sys.executable}'"
    script_path = Path(__file__).resolve()

    def fmt_cmd(cmd):
        escaped = cmd.replace("|", r"\|")
        return f"`{escaped}`"

    print(f"**当前 Python 解释器**：`{sys.executable}`（Python {sys.version.split()[0]}）")
    try:
        from exp_runner import format_hardware_summary
        print(f"**本机算力快照**：{format_hardware_summary()}\n")
    except (ImportError, OSError, ValueError):
        print(f"**本机算力快照**：CPU {os.cpu_count() or 1} 核（GPU/内存详细探测暂不可用）\n")
    print("| 组件 | 安装 | 登录 / 连通 | 一行安装 / 登录 / 修复命令 |")
    print("|---|---|---|---|")
    for name in names:
        entry = probe_cli(name, workspace)
        found = entry.get("installed") is True
        installed = f"🟢 {entry['version']}" if found else "🔴 未安装"
        connected = "🔴 未确认"
        cli = ("& '" + entry["path"].replace("'", "''") + "'") if (is_win and entry["path"]) else (
            "'" + entry["path"].replace("'", "'\"'\"'") + "'" if entry["path"] else name
        )
        if not found:
            cell = f"安装：{fmt_cmd(install[name])} ；登录：{fmt_cmd(login_hint[name])}"
        else:
            cell = fmt_cmd(f"{cli} login" if name == "codex" else cli)
        if found and name == "codex":
            slugs = []
            for slug in sorted(cache_cli.get(name, {}).get("smoke", {})):
                try:
                    ready_entry(workspace, name, slug)
                    slugs.append(slug)
                except (OSError, ValueError):
                    continue
            try:
                result = invoke(entry, ["login", "status"], workspace, 8)
                if result.returncode == 0 and re.search(rb"^\s*logged in\b", result.stdout + result.stderr, re.I | re.M):
                    if slugs:
                        connected = f"🟢 CLI 已登录（{len(slugs)} 个可派发 slug）"
                        cell = "—"
                    else:
                        connected = "🟢 CLI 已登录 · 🔴 0 个可派发 slug"
                        model = next(iter(cache_cli.get(name, {}).get("verified_models", []) or entry["models"]), "<MODEL>")
                        cell = fmt_cmd(f"{py_cmd} '{script_path}' --refresh --smoke 'codex={model}'")
                else:
                    connected = "🔴 CLI 未登录"
                    cell = fmt_cmd(f"{cli} login")
            except (OSError, subprocess.TimeoutExpired):
                connected = "🔴 登录状态检查失败"
                cell = fmt_cmd(f"{cli} login")
        elif found:
            slugs = []
            for slug in sorted(cache_cli.get(name, {}).get("smoke", {})):
                try:
                    ready_entry(workspace, name, slug)
                    slugs.append(slug)
                except (OSError, ValueError):
                    continue
            if entry["account_models_confirmed"]:
                connected = "🟢 账户模型目录可用"
                cell = "—"
            elif entry["model_list_status"] == "authentication_required":
                connected = "🔴 CLI 要求登录"
                cell = f"登录：{fmt_cmd(cli)}（启动后按提示完成登录）"
            elif entry["model_list_status"] in {"network_error", "permission_or_service_denied"}:
                connected = "🔴 CLI 目录请求异常"
                cell = f"检查网络或登录：{fmt_cmd(cli)}"
            elif slugs:
                connected = "🟢 近期连通实测缓存"
                cell = "—"
            else:
                cell = f"登录：{fmt_cmd(cli)}（启动后按提示完成登录）"
            if slugs:
                connected += f"（{len(slugs)} 个可派发 slug）"
            elif entry["account_models_confirmed"]:
                connected += " · 🔴 0 个可派发 slug"
                prior = cache_cli.get(name, {})
                if prior.get("launcher_stamp") and prior["launcher_stamp"] != launcher_stamp(entry["launch"]):
                    connected += "（启动器已变更）"
                model = next(iter(prior.get("verified_models", []) or entry["models"]), "<MODEL>")
                cell = fmt_cmd(f"{py_cmd} '{script_path}' --refresh --smoke '{name}={model}'")
        print(f"| {name} | {installed} | {connected} | {cell} |")

    _dll_handles = []

    def prepare_windows_dll_dirs():
        if os.name == "nt" and hasattr(os, "add_dll_directory"):
            lib_bin = Path(sys.executable).resolve().parent / "Library" / "bin"
            if lib_bin.is_dir():
                try:
                    _dll_handles.append(os.add_dll_directory(str(lib_bin)))
                except OSError:
                    pass

    def check_optional_pkg(import_name, dist_name, ready_label, degrade_label):
        spec = importlib.util.find_spec(import_name)
        if spec is None:
            print(f"| {dist_name}（可选） | 🟡 未安装 | 🟡 {degrade_label} | {fmt_cmd(f'{py_cmd} -m pip install {dist_name}')} |")
            return
        try:
            prepare_windows_dll_dirs()
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                mod = __import__(import_name)
            version = getattr(mod, "__version__", None) or importlib.metadata.version(dist_name)
            print(f"| {dist_name}（可选） | 🟢 {version} | 🟢 {ready_label} | — |")
        except (ImportError, OSError) as err:
            try:
                dist_ver = importlib.metadata.version(dist_name)
            except importlib.metadata.PackageNotFoundError:
                dist_ver = "已安装"
            root_err = err.__cause__ or err
            reason = str(root_err).splitlines()[0].strip()
            for line in str(root_err).splitlines():
                if "Original error was:" in line:
                    reason = line.split("Original error was:", 1)[1].strip()
                    break
            if len(reason) > 64:
                reason = reason[:61] + "..."
            is_conda = (Path(sys.executable).parent / "conda-meta").is_dir()
            hint = ("请先在激活的 Conda 终端中运行（`conda activate`），或切换已就绪的 Python 解释器"
                    if is_conda else f"检查依赖/DLL 或重装：{fmt_cmd(f'{py_cmd} -m pip install --force-reinstall {dist_name}')}")
            safe_reason = reason.replace("|", "/")
            print(f"| {dist_name}（可选） | 🟡 {dist_ver}（导入失败） | 🟡 {degrade_label}（{type(err).__name__}: {safe_reason}） | {hint} |")

    check_optional_pkg("docx", "python-docx", "Word 导出就绪", "优雅降级仅导出 HTML")
    check_optional_pkg("matplotlib", "matplotlib", "高清配图就绪", "优雅降级跳过配图")
    print("\n体检只查询当前 Python 解释器、CLI 状态/目录、可选依赖与已有实测缓存，严禁读取任何密钥/Token 文件，未发送模型请求。模型准入仍以有效的指定 slug 实测为准。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skills-dir", type=Path, default=DEFAULT_SKILLS)
    parser.add_argument("--extra-skills-dir", action="append", type=Path, default=[],
                        help="additional read-only Skills directories to scan")
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE)
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--doctor", action="store_true", help="diagnose without sending model prompts")
    parser.add_argument("--list-skills", action="store_true",
                        help="list safe read-only static methodology Skills without model calls")
    parser.add_argument("--preset", choices=("deep", "quick", "local"),
                        help="return stage-0 roster arguments from current cached connectivity")
    parser.add_argument("--pure-judge", action="store_true", help="with --preset, forbid host seats")
    parser.add_argument("--smoke", action="append", default=[], metavar="CLI=MODEL",
                        help="explicitly run one short request per selected CLI and model")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    try:
        workspace = runtime_path(args.workspace)
        require(workspace.is_dir(), "workspace must be an existing directory")
        skills = args.skills_dir.expanduser().resolve()
        candidates = cache_paths(workspace, skills, args.cache_dir)
        require(not args.pure_judge or args.preset, "--pure-judge requires --preset")
        standalone_modes = sum(bool(flag) for flag in (args.doctor, args.preset, args.list_skills))
        if standalone_modes:
            require(standalone_modes == 1 and not args.refresh and not args.smoke,
                    "use --doctor, --preset or --list-skills on its own, without --refresh or --smoke")
        skill_roots = [skills, *(item.expanduser().resolve() for item in args.extra_skills_dir)]
        if args.list_skills:
            _, eligible, excluded, skipped, unique_roots = discover_static_skills(skill_roots)
            emit({
                "skills_roots": [str(item) for item in unique_roots],
                "notice": STATIC_SKILL_NOTICE,
                "preview_limit": PREVIEW_STATIC_SKILLS_LIMIT,
                "preview": format_static_skills_preview(eligible),
                "eligible_count": len(eligible),
                "excluded_count": len(excluded),
                "skipped_manifests": skipped,
                "eligible_skills": eligible,
                "excluded_skills": excluded,
            })
            return 0
        if args.doctor:
            return doctor(workspace, candidates, skills)
        cached = read_cache(candidates, skills)
        if args.preset:
            return cached_roster(workspace, cached[2] if cached else None, args.preset, args.pure_judge)
        requested = smoke_requests(args.smoke)
        if cached and not args.refresh and not requested:
            _, path, profile = cached
            emit({**profile, "cache_hit": True, "cache_path": str(path)})
            return 0
        discovered, eligible_static, excluded_static, skipped, unique_roots = discover_static_skills(skill_roots)
        profile = {
            "schema": PROFILE_SCHEMA, "probed_at": now(), "skills_root": str(skills),
            "skills_roots": [str(item) for item in unique_roots],
            "skills_root_exists": skills.is_dir(), "skills": discovered,
            "static_skills": eligible_static,
            "static_skills_preview": format_static_skills_preview(eligible_static),
            "static_skills_excluded_count": len(excluded_static),
            "static_skills_notice": STATIC_SKILL_NOTICE,
            "skipped_manifests": skipped,
            "cli": [probe_cli(name, workspace) for name in COMMANDS],
        }
        previous = {item["command"]: item for item in cached[2]["cli"]} if cached else {}
        for entry in profile["cli"]:
            name = entry["command"]
            if name not in L2_CLIS:
                continue
            entry["launcher_stamp"] = launcher_stamp(entry["launch"])
            prior = previous.get(name, {})
            if (entry["launcher_stamp"] and entry["launcher_stamp"] == prior.get("launcher_stamp")
                    and entry["launch"] == prior.get("launch") and entry["version"] == prior.get("version")):
                entry["smoke"].update({slug: record for slug, record in prior.get("smoke", {}).items()
                                       if fresh_time(record.get("checked_at"))})
            for model in sorted(requested.get(name, ())):
                entry["smoke"][model] = smoke_model(entry, model)
            if entry["smoke"]:
                entry["verified_models"] = sorted(slug for slug, row in entry["smoke"].items()
                                                  if row.get("status") == "ok" and row.get("nonempty_utf8") is True)
                entry["accepts_tasks"] = entry["returns_results"] = bool(entry["verified_models"])
        for path in candidates:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                publish_json(path, profile, replace=True)
                emit({**profile, "cache_hit": False, "cache_path": str(path)})
                return 0
            except OSError:
                continue
        emit({**profile, "cache_hit": False, "cache_path": None,
              "warning": "both cache destinations are unavailable"})
        return 0
    except (OSError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
