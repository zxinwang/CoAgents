"""Dynamic CPU/RAM/GPU empirical experiment scheduler, security guard, and receipt sealer for CoAgents v1.0.0.

Uses Python 3 standard library only. Handles:
- Cross-platform hardware probing (CPU cores, RAM via OS APIs, GPUs via nvidia-smi with CPU fallback)
- Fair resource-aware scheduling (multi-GPU exclusive binding, VRAM warmup cooldown co-scheduling,
  RAM/VRAM queuing, graceful CPU-only degradation)
- Liveness watchdog (distinguishes active slow jobs with output/CPU/GPU activity from silent stalled hangs;
  force-kills process trees with zero zombies)
- Static + runtime anti-cheat & security guardrails (blocks canary/identity_map/.coagents access,
  ../ path traversal, recursive CoAgents invocations, and locked evaluation hash tampering)
- Atomic checkpointing & --resume, immutable SHA-256 receipts, <=25-line stdout summaries,
  and <=4,500-char compressed per-seat log dossiers.
"""
import argparse
import ctypes
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import queue as thread_queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid

sys.dont_write_bytecode = True

from research_proxy import kill_process_tree, truncate_text
from workspace import (
    debate_root,
    emit,
    inside,
    judge_lock,
    now,
    publish_json,
    read_json,
    require,
)

SKILL_DIR = Path(__file__).resolve().parents[1]
SAFE_ENV_KEYS = (
    "PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC",
    "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMDATA", "TEMP", "TMP", "TMPDIR",
    "LANG", "LC_ALL", "CUDA_PATH", "CUDA_HOME", "CONDA_PREFIX", "VIRTUAL_ENV",
)
ALLOWED_USER_ENV_KEYS = frozenset({
    "SEED", "PYTHONHASHSEED", "CUBLAS_WORKSPACE_CONFIG", "TOKENIZERS_PARALLELISM",
})
ALLOWED_MANIFEST_MODES = frozenset({"script", "patch", "reuse_previous"})
SECURITY_BLOCK_MARKER = "[COAGENTS_SECURITY_BLOCK]"
MAX_DOSSIER_CHARS = 4500
MAX_SUMMARY_LINES = 25
MAX_LOG_BYTES_READ = 2_000_000
DEFAULT_WALL_SECONDS = 1800
DEFAULT_IDLE_SECONDS = 180
DEFAULT_WARMUP_SECONDS = 8.0
DEFAULT_MIN_FREE_RAM_MB = 512
DEFAULT_MIN_FREE_VRAM_MB = 512
DEFAULT_QUEUE_WAIT_SECONDS = 3600.0
DEFAULT_POLL_INTERVAL = 0.4

FORBIDDEN_SUBSTRINGS = (
    "_canary_secret",
    "identity_map.json",
    "private/identity_map",
    "private\\identity_map",
    ".coagents/debates",
    ".coagents\\debates",
    "reviews_blind",
)
FORBIDDEN_COAGENTS_CALL = re.compile(
    r"(?i)(?:\b(?:workspace|exp_runner|anonymize|probe_env|research_proxy|export_report|render_charts)\.py\b|"
    r"\b(?:import|from)\s+coagents\b|"
    r"(?:subprocess|os\.system|os\.popen|os\.exec|run_process_tree)[^\n]{0,120}\bcoagents\b)"
)
FORBIDDEN_COAGENTS_ARG = re.compile(
    r"(?i)(?:\bcoagents\b|\b(?:workspace|exp_runner|anonymize|probe_env|research_proxy|export_report|render_charts)\.py\b)"
)
FORBIDDEN_PATH_TRAVERSAL = re.compile(r"(?:\.\.[/\\]|[/\\]\.\.(?:[/\\]|$))")
FORBIDDEN_STATE_ACCESS = re.compile(
    r"(?i)(?:_canary_secret|identity_map\.json|private[/\\]+identity_map|"
    r"\.coagents[/\\]+debates|reviews_blind|events\.jsonl|shared_eval[/\\]+manifest\.json)"
)
MANIFEST_BLOCK_RE = re.compile(
    r"<!--\s*COAGENTS:EXP_MANIFEST\s*-->(.*?)(?:<!--\s*/COAGENTS:EXP_MANIFEST\s*-->|(?=<!--\s*COAGENTS:EXP_(?:CODE|PATCH)\s*-->)|$)",
    re.S | re.I,
)
CODE_BLOCK_RE = re.compile(
    r"<!--\s*COAGENTS:EXP_(CODE|PATCH)\s*-->(.*?)(?:<!--\s*/COAGENTS:EXP_(?:CODE|PATCH)\s*-->|$)",
    re.S | re.I,
)


# ---------------------------------------------------------------------------
# Hardware Probing (stdlib-only)
# ---------------------------------------------------------------------------

def _probe_ram_mb():
    """Return (total_ram_mb, free_ram_mb) using stdlib OS APIs."""
    if os.name == "nt":
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]
        stat = MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            return (
                int(stat.ullTotalPhys // (1024 * 1024)),
                int(stat.ullAvailPhys // (1024 * 1024)),
            )
    elif sys.platform.startswith("linux"):
        try:
            info = {}
            for line in Path("/proc/meminfo").read_text(encoding="utf-8", errors="replace").splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[0].endswith(":"):
                    info[parts[0][:-1]] = int(parts[1])
            total_kb = info.get("MemTotal", 0)
            avail_kb = info.get("MemAvailable", info.get("MemFree", 0))
            if total_kb > 0:
                return total_kb // 1024, avail_kb // 1024
        except (OSError, ValueError):
            pass
    elif sys.platform == "darwin":
        try:
            out = subprocess.check_output(["sysctl", "-n", "hw.memsize"], timeout=3, text=True).strip()
            total_mb = int(out) // (1024 * 1024)
            vm = subprocess.check_output(["vm_stat"], timeout=3, text=True)
            page_m = re.search(r"page size of (\d+) bytes", vm)
            page_sz = int(page_m.group(1)) if page_m else 4096
            free_pages = 0
            for key in ("Pages free", "Pages inactive", "Pages speculative"):
                m = re.search(rf"{key}:\s+(\d+)", vm)
                if m:
                    free_pages += int(m.group(1))
            return total_mb, min(total_mb, int((free_pages * page_sz) // (1024 * 1024)))
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    return 8192, 4096


def parse_nvidia_smi_gpus(csv_text):
    """Parse `nvidia-smi --query-gpu=index,name,memory.total,memory.free,memory.used,utilization.gpu --format=csv,noheader,nounits`."""
    gpus = []
    for raw in (csv_text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 6:
            continue
        try:
            def _num(val):
                cleaned = re.sub(r"[^\d.]", "", val)
                return int(round(float(cleaned))) if cleaned else 0
            gpus.append({
                "index": int(parts[0]),
                "name": parts[1],
                "total_vram_mb": _num(parts[2]),
                "free_vram_mb": _num(parts[3]),
                "used_vram_mb": _num(parts[4]),
                "utilization_pct": _num(parts[5]),
            })
        except ValueError:
            continue
    return gpus


def query_nvidia_smi(timeout=5):
    """Query local GPUs via nvidia-smi. Returns [] gracefully when unavailable."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return []
    try:
        proc = subprocess.run(
            [
                exe,
                "--query-gpu=index,name,memory.total,memory.free,memory.used,utilization.gpu",
                "--format=csv,noheader,nounits",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
        )
        if proc.returncode != 0:
            return []
        return parse_nvidia_smi_gpus(proc.stdout.decode("utf-8", errors="replace"))
    except (OSError, subprocess.TimeoutExpired):
        return []


def query_nvidia_smi_apps(timeout=4):
    """Return {pid: used_vram_mb} from nvidia-smi compute apps, best-effort."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return {}
    try:
        proc = subprocess.run(
            [exe, "--query-compute-apps=pid,used_gpu_memory", "--format=csv,noheader,nounits"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
        )
        if proc.returncode != 0:
            return {}
        result = {}
        for line in proc.stdout.decode("utf-8", errors="replace").splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 2 and parts[0].isdigit():
                cleaned = re.sub(r"[^\d.]", "", parts[1])
                result[int(parts[0])] = int(round(float(cleaned))) if cleaned else 0
        return result
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return {}


def probe_hardware(gpu_query_fn=None, ram_query_fn=None):
    """Probe CPU cores, total/free RAM, and available NVIDIA GPUs."""
    cpu_cores = os.cpu_count() or 1
    total_ram_mb, free_ram_mb = (ram_query_fn or _probe_ram_mb)()
    gpus = (gpu_query_fn or query_nvidia_smi)()
    return {
        "cpu_cores": int(cpu_cores),
        "total_ram_mb": int(total_ram_mb),
        "free_ram_mb": int(free_ram_mb),
        "gpu_available": bool(gpus),
        "gpus": gpus,
    }


def format_hardware_summary(hw=None):
    """Return a concise one-line human-readable hardware summary."""
    info = hw if hw is not None else probe_hardware()
    tot_g = info["total_ram_mb"] / 1024.0
    free_g = info["free_ram_mb"] / 1024.0
    parts = [f"CPU {info['cpu_cores']} 核", f"内存可用 {free_g:.1f}/{tot_g:.1f} GiB"]
    gpus = info.get("gpus") or []
    if gpus:
        gpu_strs = [
            f"GPU{g['index']} {g['name']}（空闲 {g['free_vram_mb']}/{g['total_vram_mb']} MiB）"
            for g in gpus[:4]
        ]
        if len(gpus) > 4:
            gpu_strs.append(f"等共 {len(gpus)} 卡")
        parts.append(" · ".join(gpu_strs))
    else:
        parts.append("无 NVIDIA GPU（实证队列自动降级纯 CPU）")
    return " ｜ ".join(parts)


# ---------------------------------------------------------------------------
# Cross-platform Process Tree Metrics (stdlib-only)
# ---------------------------------------------------------------------------

def _win_process_tree_stats(root_pid):
    """Return (pids_set, total_cpu_seconds, total_rss_mb) for root_pid + descendants on Windows."""
    TH32CS_SNAPPROCESS = 0x00000002
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", ctypes.c_ulong),
            ("cntUsage", ctypes.c_ulong),
            ("th32ProcessID", ctypes.c_ulong),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", ctypes.c_ulong),
            ("cntThreads", ctypes.c_ulong),
            ("th32ParentProcessID", ctypes.c_ulong),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", ctypes.c_ulong),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    class FILETIME(ctypes.Structure):
        _fields_ = [("dwLowDateTime", ctypes.c_ulong), ("dwHighDateTime", ctypes.c_ulong)]

    class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("cb", ctypes.c_ulong),
            ("PageFaultCount", ctypes.c_ulong),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    kernel32 = ctypes.windll.kernel32
    psapi = ctypes.windll.psapi
    children = {}
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == INVALID_HANDLE_VALUE:
        return {root_pid}, 0.0, 0.0
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = kernel32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            children.setdefault(int(entry.th32ParentProcessID), []).append(int(entry.th32ProcessID))
            ok = kernel32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snap)

    tree = set()
    stack = [int(root_pid)]
    while stack:
        pid = stack.pop()
        if pid in tree:
            continue
        tree.add(pid)
        stack.extend(children.get(pid, ()))

    total_cpu = 0.0
    total_rss = 0.0
    ct, et, kt, ut = FILETIME(), FILETIME(), FILETIME(), FILETIME()
    mem = PROCESS_MEMORY_COUNTERS()
    mem.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
    for pid in tree:
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            continue
        try:
            if kernel32.GetProcessTimes(handle, ctypes.byref(ct), ctypes.byref(et),
                                        ctypes.byref(kt), ctypes.byref(ut)):
                k100 = (kt.dwHighDateTime << 32) | kt.dwLowDateTime
                u100 = (ut.dwHighDateTime << 32) | ut.dwLowDateTime
                total_cpu += (k100 + u100) / 1e7
            if psapi.GetProcessMemoryInfo(handle, ctypes.byref(mem), mem.cb):
                total_rss += mem.WorkingSetSize / (1024.0 * 1024.0)
        finally:
            kernel32.CloseHandle(handle)
    return tree, total_cpu, total_rss


def _posix_process_tree_stats(root_pid):
    """Return (pids_set, total_cpu_seconds, total_rss_mb) for root_pid + descendants on Linux/POSIX."""
    children = {}
    proc_root = Path("/proc")
    if not proc_root.is_dir():
        return {root_pid}, 0.0, 0.0
    for item in proc_root.iterdir():
        if not item.name.isdigit():
            continue
        try:
            stat_txt = (item / "stat").read_text(encoding="ascii", errors="replace")
            rparen = stat_txt.rfind(")")
            fields = stat_txt[rparen + 2:].split()
            ppid = int(fields[1])
            children.setdefault(ppid, []).append(int(item.name))
        except (OSError, ValueError, IndexError):
            continue
    tree = set()
    stack = [int(root_pid)]
    while stack:
        pid = stack.pop()
        if pid in tree:
            continue
        tree.add(pid)
        stack.extend(children.get(pid, ()))
    clk = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100
    total_cpu = 0.0
    total_rss = 0.0
    for pid in tree:
        try:
            stat_txt = (proc_root / str(pid) / "stat").read_text(encoding="ascii", errors="replace")
            rparen = stat_txt.rfind(")")
            fields = stat_txt[rparen + 2:].split()
            total_cpu += (int(fields[11]) + int(fields[12])) / float(clk)
            status_txt = (proc_root / str(pid) / "status").read_text(encoding="ascii", errors="replace")
            m = re.search(r"(?m)^VmRSS:\s+(\d+)\s+kB", status_txt)
            if m:
                total_rss += int(m.group(1)) / 1024.0
        except (OSError, ValueError, IndexError):
            continue
    return tree, total_cpu, total_rss


def sample_process_tree(root_pid):
    try:
        if os.name == "nt":
            return _win_process_tree_stats(root_pid)
        return _posix_process_tree_stats(root_pid)
    except Exception:
        return {root_pid}, 0.0, 0.0


# ---------------------------------------------------------------------------
# Hashing, Locked Eval Verification & Security Guardrails
# ---------------------------------------------------------------------------

def sha256_file(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def canonical_sha256(obj):
    data = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def load_eval_spec(root):
    spec_path = inside(root, "shared_eval/eval_spec.json")
    require(spec_path.is_file(), "shared_eval/eval_spec.json not found; register eval spec first")
    return read_json(spec_path)


def verify_locked_hashes(root, eval_spec=None):
    """Verify SHA-256 of shared_eval spec, snapshots, and original locked files."""
    mismatches = []
    try:
        spec = eval_spec if eval_spec is not None else load_eval_spec(root)
    except (OSError, ValueError) as exc:
        return False, [f"eval_spec unreadable: {exc}"]

    state_path = root / "state.json"
    if state_path.is_file():
        try:
            state = read_json(state_path)
            expected_spec_sha = state.get("eval_spec_sha256")
            if expected_spec_sha:
                actual = sha256_file(inside(root, "shared_eval/eval_spec.json"))
                if actual != expected_spec_sha:
                    mismatches.append("shared_eval/eval_spec.json sha256 mismatch")
        except (OSError, ValueError) as exc:
            mismatches.append(f"state eval_spec check failed: {exc}")

    for label, entry in (spec.get("locked_files") or {}).items():
        expected = entry.get("sha256")
        if not expected:
            mismatches.append(f"locked file {label}: missing expected sha256")
            continue
        snap_rel = entry.get("snapshot_rel")
        if snap_rel:
            try:
                snap_path = inside(root, snap_rel)
                if not snap_path.is_file():
                    mismatches.append(f"locked snapshot missing: {snap_rel}")
                elif sha256_file(snap_path) != expected:
                    mismatches.append(f"locked snapshot tampered: {snap_rel}")
            except (OSError, ValueError) as exc:
                mismatches.append(f"locked snapshot error ({snap_rel}): {exc}")
        orig = entry.get("original_path")
        if orig:
            orig_path = Path(orig)
            if not orig_path.is_file():
                mismatches.append(f"original locked file missing: {label}")
            elif sha256_file(orig_path) != expected:
                mismatches.append(f"original locked file tampered: {label}")

    return (not mismatches), mismatches


def _check_safe_rel_path(value, label):
    if not isinstance(value, str) or not value.strip():
        return f"{label} must be a non-empty relative path"
    val = value.strip()
    if val.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", val):
        return f"{label} must not be an absolute path: {val}"
    parts = re.split(r"[/\\]+", val)
    if ".." in parts:
        return f"{label} contains forbidden parent traversal (..): {val}"
    if any(p in {"", "."} for p in parts if p != "."):
        return f"{label} has malformed path segments: {val}"
    low = val.casefold()
    for token in FORBIDDEN_SUBSTRINGS:
        if token in low:
            return f"{label} references forbidden path ({token}): {val}"
    if FORBIDDEN_COAGENTS_CALL.search(val):
        return f"{label} references forbidden CoAgents internal script: {val}"
    return None


def scan_patch_security(patch_text, locked_names=()):
    violations = []
    if FORBIDDEN_STATE_ACCESS.search(patch_text):
        violations.append("patch references forbidden debate/private/canary path")
    if FORBIDDEN_COAGENTS_CALL.search(patch_text):
        violations.append("patch references forbidden CoAgents script")
    locked_low = {name.casefold() for name in locked_names if name}
    for line in patch_text.splitlines():
        if line.startswith(("--- ", "+++ ")):
            target = line[4:].split("\t", 1)[0].strip()
            if target == "/dev/null":
                continue
            target = re.sub(r"^[ab]/", "", target)
            err = _check_safe_rel_path(target, "patch target")
            if err:
                violations.append(err)
            if Path(target).name.casefold() in locked_low or "shared_eval" in target.casefold():
                violations.append(f"patch attempts to modify locked evaluation file: {target}")
    return violations


def scan_submission_security(manifest, code_text="", *, locked_files=None):
    """Static pre-flight anti-cheat & security scanner. Returns list of violation messages."""
    violations = []
    if not isinstance(manifest, dict):
        return ["exp_manifest.json must be a JSON object"]
    mode = str(manifest.get("mode", "script")).strip().lower()
    if manifest.get("reuse_previous") is True:
        mode = "reuse_previous"
    if mode not in ALLOWED_MANIFEST_MODES:
        violations.append(f"unsupported manifest mode: {mode}")
        return violations
    if mode == "reuse_previous":
        return []

    entrypoint = manifest.get("entrypoint", "")
    err = _check_safe_rel_path(entrypoint, "entrypoint")
    if err:
        violations.append(err)

    args = manifest.get("args", [])
    if not isinstance(args, list) or not all(isinstance(a, (str, int, float)) for a in args):
        violations.append("manifest args must be a list of strings/numbers")
    else:
        for arg in args:
            s_arg = str(arg)
            if FORBIDDEN_PATH_TRAVERSAL.search(s_arg):
                violations.append(f"arg contains forbidden path traversal (..): {s_arg}")
            if FORBIDDEN_STATE_ACCESS.search(s_arg):
                violations.append(f"arg references forbidden debate/private/canary path: {s_arg}")
            if FORBIDDEN_COAGENTS_ARG.search(s_arg):
                violations.append(f"arg attempts recursive CoAgents invocation: {s_arg}")

    user_env = manifest.get("env", {})
    if not isinstance(user_env, dict):
        violations.append("manifest env must be an object")
    else:
        for key, val in user_env.items():
            if key not in ALLOWED_USER_ENV_KEYS:
                violations.append(f"disallowed env override in manifest: {key}")
            if FORBIDDEN_STATE_ACCESS.search(str(val)) or FORBIDDEN_COAGENTS_CALL.search(str(val)):
                violations.append(f"forbidden value in manifest env {key}")

    locked_names = []
    for entry in (locked_files or {}).values():
        if entry.get("original_path"):
            locked_names.append(Path(entry["original_path"]).name)
        if entry.get("snapshot_rel"):
            locked_names.append(Path(entry["snapshot_rel"]).name)

    if code_text:
        if mode == "patch":
            violations.extend(scan_patch_security(code_text, locked_names=locked_names))
        if FORBIDDEN_STATE_ACCESS.search(code_text):
            violations.append("code references forbidden path (_canary_secret / identity_map / .coagents/debates / reviews_blind)")
        # Strip Python comments when checking bare keyword patterns so benign comments like "# CoAgents experiment" pass.
        code_no_comments = "\n".join(ln.split("#", 1)[0] for ln in code_text.splitlines()) if mode == "script" else code_text
        if FORBIDDEN_COAGENTS_CALL.search(code_no_comments):
            violations.append("code attempts recursive CoAgents script invocation")
        # Catch literal parent traversal in string literals or path joins targeting files
        if re.search(r"""['"][^'"]*(?:\.\.[/\\]|[/\\]\.\.(?:[/\\]|['"]))[^'"]*['"]""", code_no_comments):
            violations.append("code contains forbidden parent directory traversal literal (../)")
        if re.search(r"""(?i)open\s*\([^)]*(?:eval_script|split_manifest|shared_eval)[^)]*['"][wax+]""", code_no_comments):
            violations.append("code attempts to write to locked evaluation file")
        # Catch simple obfuscated joins like "_canary" + "_secret" or "identity_" + "map"
        collapsed = re.sub(r"""['"]\s*\+\s*['"]""", "", code_no_comments)
        if collapsed != code_no_comments and FORBIDDEN_STATE_ACCESS.search(collapsed):
            violations.append("code contains obfuscated reference to forbidden debate/secret path")
        if collapsed != code_no_comments and FORBIDDEN_COAGENTS_CALL.search(collapsed):
            violations.append("code contains obfuscated recursive CoAgents call")
    return list(dict.fromkeys(violations))


def normalize_manifest(raw_manifest, eval_spec=None):
    spec = eval_spec or {}
    mode = "reuse_previous" if raw_manifest.get("reuse_previous") is True else str(raw_manifest.get("mode", "script")).strip().lower()
    if mode == "reuse_previous":
        return {"schema": 1, "mode": "reuse_previous", "description": str(raw_manifest.get("description", ""))[:300]}
    return {
        "schema": 1,
        "mode": mode,
        "entrypoint": str(raw_manifest.get("entrypoint", "experiment.py")).strip(),
        "args": [str(a) for a in (raw_manifest.get("args") or [])],
        "env": {str(k): str(v) for k, v in (raw_manifest.get("env") or {}).items()},
        "requires_gpu": bool(raw_manifest.get("requires_gpu", False)),
        "gpu_count": max(0, int(raw_manifest.get("gpu_count", 1 if raw_manifest.get("requires_gpu") else 0))),
        "exclusive_gpu": bool(raw_manifest.get("exclusive_gpu", False)),
        "allow_cpu_fallback": bool(raw_manifest.get("allow_cpu_fallback", True)),
        "estimated_vram_mb": max(0, int(raw_manifest.get("estimated_vram_mb", 0))),
        "estimated_ram_mb": max(64, int(raw_manifest.get("estimated_ram_mb", 256))),
        "cpu_threads": max(1, int(raw_manifest.get("cpu_threads", 2))),
        "max_wall_seconds": max(5, min(int(raw_manifest.get("max_wall_seconds", spec.get("default_wall_timeout", DEFAULT_WALL_SECONDS))), 14400)),
        "idle_timeout_seconds": max(3, min(int(raw_manifest.get("idle_timeout_seconds", spec.get("default_idle_timeout", DEFAULT_IDLE_SECONDS))), 1800)),
        "description": str(raw_manifest.get("description", ""))[:400],
        "expected_metrics": [str(m)[:60] for m in (raw_manifest.get("expected_metrics") or [])[:12]],
    }


def parse_exp_submission(text):
    """Extract (manifest_dict, code_kind, code_text) from a Stage 1a / 3a debater response."""
    if not isinstance(text, str):
        raise ValueError("empty code submission")
    m_match = MANIFEST_BLOCK_RE.search(text)
    require(m_match, "submission missing <!-- COAGENTS:EXP_MANIFEST --> block")
    raw_block = m_match.group(1).strip()
    fenced = re.search(r"```(?:json)?\s*\n(.*?)```", raw_block, re.S | re.I)
    json_str = fenced.group(1).strip() if fenced else raw_block
    try:
        manifest = json.loads(json_str)
    except ValueError as exc:
        raise ValueError(f"invalid exp_manifest.json: {exc}") from exc
    require(isinstance(manifest, dict), "exp_manifest.json must be a JSON object")
    mode = "reuse_previous" if manifest.get("reuse_previous") is True else str(manifest.get("mode", "script")).strip().lower()
    if mode == "reuse_previous":
        return manifest, "reuse_previous", ""
    c_match = CODE_BLOCK_RE.search(text)
    require(c_match, "submission missing <!-- COAGENTS:EXP_CODE --> or <!-- COAGENTS:EXP_PATCH --> block")
    code_kind = "patch" if c_match.group(1).upper() == "PATCH" else "script"
    raw_code = c_match.group(2).strip()
    cfenced = re.search(r"```(?:[A-Za-z0-9_+-]+)?\s*\n(.*?)```", raw_code, re.S)
    code_text = cfenced.group(1) if cfenced else raw_code
    require(bool(code_text.strip()), "submitted code/patch is empty")
    return manifest, code_kind, code_text.rstrip() + "\n"


def apply_unified_diff(repo_dir, patch_text):
    """Apply a standard unified diff inside repo_dir using pure Python stdlib."""
    repo_root = Path(repo_dir).resolve()
    lines = patch_text.replace("\r\n", "\n").splitlines()
    idx = 0
    applied = 0
    while idx < len(lines):
        if not lines[idx].startswith("--- "):
            idx += 1
            continue
        old_raw = lines[idx][4:].split("\t", 1)[0].strip()
        idx += 1
        require(idx < len(lines) and lines[idx].startswith("+++ "), "malformed unified diff header")
        new_raw = lines[idx][4:].split("\t", 1)[0].strip()
        idx += 1
        rel = re.sub(r"^[ab]/", "", new_raw if new_raw != "/dev/null" else old_raw)
        err = _check_safe_rel_path(rel, "patch file")
        require(err is None, err or "unsafe patch file")
        target = (repo_root / rel).resolve()
        require(repo_root in target.parents, f"patch escapes repo_dir: {rel}")

        hunks = []
        while idx < len(lines) and lines[idx].startswith("@@ "):
            hm = re.match(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", lines[idx])
            require(hm is not None, f"invalid hunk header: {lines[idx]}")
            old_start = int(hm.group(1))
            idx += 1
            body = []
            while idx < len(lines) and not lines[idx].startswith(("@@ ", "--- ", "diff --git ")):
                if lines[idx].startswith("\\ "):
                    idx += 1
                    continue
                body.append(lines[idx])
                idx += 1
            hunks.append((old_start, body))

        if new_raw == "/dev/null":
            if target.is_file():
                target.unlink()
            applied += 1
            continue
        orig_lines = [] if old_raw == "/dev/null" else target.read_text(encoding="utf-8-sig").replace("\r\n", "\n").splitlines()
        out_lines = list(orig_lines)
        offset = 0
        for old_start, body in hunks:
            pos = max(0, old_start - 1) + offset if old_raw != "/dev/null" else len(out_lines)
            expected_old = [ln[1:] for ln in body if ln.startswith((" ", "-"))]
            replacement = [ln[1:] for ln in body if ln.startswith((" ", "+"))]
            if old_raw != "/dev/null":
                slice_actual = out_lines[pos:pos + len(expected_old)]
                require(slice_actual == expected_old, f"patch hunk mismatch in {rel} at line {old_start}")
                out_lines[pos:pos + len(expected_old)] = replacement
                offset += len(replacement) - len(expected_old)
            else:
                out_lines.extend(replacement)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("\n".join(out_lines) + ("\n" if out_lines else ""), encoding="utf-8")
        applied += 1
    require(applied > 0, "unified diff contained no applicable file hunks")
    return applied


_SANDBOX_BOOT_TEMPLATE = r'''
import os, runpy, sys

_CONFIG = {config!r}
_BLOCKED_DIRS = [os.path.normcase(os.path.realpath(p)) for p in _CONFIG["blocked_dirs"] if p]
_WRITE_DIRS = [os.path.normcase(os.path.realpath(p)) for p in _CONFIG["write_dirs"] if p]
_BLOCKED_TOKENS = tuple(t.lower() for t in _CONFIG["blocked_tokens"])
_SCRIPT_TOKENS = tuple(t.lower() for t in _CONFIG["script_tokens"])
_BLOCKED_EXACT = set(os.path.normcase(os.path.realpath(p)) for p in _CONFIG["blocked_exact"] if p)
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
_MARK = "[COAGENTS_SECURITY_BLOCK]"
_STDERR = sys.__stderr__

def _block(reason):
    try:
        _STDERR.write(f"\n{{_MARK}} {{reason}}\n")
        _STDERR.flush()
    except Exception:
        pass
    raise PermissionError(f"{{_MARK}} {{reason}}")

def _norm(val):
    if isinstance(val, int) or val is None:
        return None
    try:
        s = os.fsdecode(val)
    except Exception:
        return None
    if not s:
        return None
    try:
        return os.path.normcase(os.path.realpath(s))
    except Exception:
        return os.path.normcase(s)

def _is_under(path, root):
    return path == root or path.startswith(root.rstrip("\\/") + os.sep)

def _check_path(raw, *, write=False):
    norm = _norm(raw)
    if norm is None:
        return
    raw_low = str(raw).lower().replace("/", "\\")
    for tok in _BLOCKED_TOKENS:
        if tok.replace("/", "\\") in raw_low or tok.replace("/", "\\") in norm:
            _block(f"forbidden path token: {{tok}}")
    if norm in _BLOCKED_EXACT:
        _block(f"forbidden file access: {{raw}}")
    for bdir in _BLOCKED_DIRS:
        if _is_under(norm, bdir):
            _block(f"forbidden directory access: {{raw}}")
    if write:
        if not any(_is_under(norm, wdir) for wdir in _WRITE_DIRS):
            _block(f"write outside sandbox blocked: {{raw}}")

def _audit(event, args):
    if event == "open":
        path, mode, flags = (args + (None, None, None))[:3]
        is_write = False
        if isinstance(mode, str) and any(ch in mode for ch in "wax+"):
            is_write = True
        if isinstance(flags, int) and (flags & _WRITE_FLAGS):
            is_write = True
        _check_path(path, write=is_write)
    elif event in ("os.listdir", "os.scandir"):
        if args:
            _check_path(args[0], write=False)
    elif event in ("os.remove", "os.rmdir", "os.mkdir", "os.chmod", "os.utime", "shutil.rmtree"):
        if args:
            _check_path(args[0], write=True)
    elif event in ("os.rename", "os.link", "os.symlink"):
        for a in args[:2]:
            _check_path(a, write=True)
    elif event in ("subprocess.Popen", "os.system", "os.exec", "os.spawn", "os.posix_spawn"):
        joined = " ".join(str(a) for a in args).lower()
        for tok in _SCRIPT_TOKENS:
            if tok in joined:
                _block(f"recursive CoAgents subprocess blocked: {{tok}}")
        for tok in _BLOCKED_TOKENS:
            if tok in joined:
                _block(f"subprocess referencing forbidden path blocked: {{tok}}")

target = sys.argv[1]
sys.argv = [target] + sys.argv[2:]
sys.path.insert(0, os.path.dirname(os.path.abspath(target)))
sys.addaudithook(_audit)
runpy.run_path(target, run_name="__main__")
'''


def _write_sandbox_bootstrap(run_dir, debate_dir, eval_spec):
    blocked_dirs = [str(SKILL_DIR)]
    # Block debate root private / state / other seats
    for sub in ("private", "handoff", "final"):
        blocked_dirs.append(str(Path(debate_dir) / sub))
    for item in Path(debate_dir).glob("round_*"):
        blocked_dirs.append(str(item))
    blocked_dirs.append(str(Path(debate_dir).parent))  # .coagents/debates itself (run_dir is in temp!)
    # Explicitly ensure temp run_dir is NOT accidentally inside blocked_dirs
    run_norm = os.path.normcase(os.path.realpath(run_dir))
    blocked_dirs = [
        d for d in blocked_dirs
        if not (run_norm == os.path.normcase(os.path.realpath(d))
                or run_norm.startswith(os.path.normcase(os.path.realpath(d)).rstrip("\\/") + os.sep))
    ]
    blocked_exact = [
        str(Path(debate_dir) / "state.json"),
        str(Path(debate_dir) / "events.jsonl"),
    ]
    # Also allow writing in run_dir and system temp
    write_dirs = [str(run_dir), tempfile.gettempdir()]
    cfg = {
        "blocked_dirs": blocked_dirs,
        "blocked_exact": blocked_exact,
        "write_dirs": write_dirs,
        "blocked_tokens": list(FORBIDDEN_SUBSTRINGS) + ["events.jsonl"],
        "script_tokens": [
            "coagents", "workspace.py", "exp_runner.py", "anonymize.py",
            "probe_env.py", "research_proxy.py", "export_report.py", "render_charts.py",
        ],
    }
    boot_path = Path(run_dir) / "_coagents_sandbox_boot.py"
    boot_path.write_text(_SANDBOX_BOOT_TEMPLATE.format(config=cfg), encoding="utf-8")
    return boot_path


def _build_job_env(manifest, eval_spec, outputs_dir, *, assigned_gpus, gpu_degraded, cpu_cap):
    env = {k: os.environ[k] for k in SAFE_ENV_KEYS if k in os.environ}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    threads = str(max(1, min(int(manifest.get("cpu_threads", 2)), int(cpu_cap))))
    for tk in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
        env[tk] = threads
    if assigned_gpus:
        env["CUDA_VISIBLE_DEVICES"] = ",".join(str(g) for g in assigned_gpus)
    else:
        env["CUDA_VISIBLE_DEVICES"] = ""
    if gpu_degraded:
        env["COAGENTS_DEVICE"] = "cpu"
    elif assigned_gpus:
        env["COAGENTS_DEVICE"] = "cuda"
    else:
        env["COAGENTS_DEVICE"] = "cpu"
    for k, v in (manifest.get("env") or {}).items():
        if k in ALLOWED_USER_ENV_KEYS:
            env[k] = str(v)
    if eval_spec.get("dataset_dir"):
        env["COAGENTS_DATASET_DIR"] = str(eval_spec["dataset_dir"])
    if eval_spec.get("split_manifest"):
        env["COAGENTS_SPLIT_MANIFEST"] = str(eval_spec["split_manifest"])
    env["COAGENTS_OUTPUT_DIR"] = str(outputs_dir)
    env["COAGENTS_PRED_PATH"] = str(Path(outputs_dir) / "predictions.csv")
    env["COAGENTS_METRICS_PATH"] = str(Path(outputs_dir) / "metrics.json")
    return env


def _run_locked_eval(eval_spec, outputs_dir, job_run_dir, assigned_gpus):
    eval_script = eval_spec.get("eval_snapshot_abs") or eval_spec.get("eval_script")
    if not eval_script or not Path(eval_script).is_file():
        return "skipped", {}, ""
    py_exe = eval_spec.get("python_exe") or sys.executable
    eval_out_file = Path(outputs_dir) / "_official_eval_metrics.json"
    env = {k: os.environ[k] for k in SAFE_ENV_KEYS if k in os.environ}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["CUDA_VISIBLE_DEVICES"] = ",".join(str(g) for g in assigned_gpus) if assigned_gpus else ""
    if eval_spec.get("dataset_dir"):
        env["COAGENTS_DATASET_DIR"] = str(eval_spec["dataset_dir"])
    if eval_spec.get("split_manifest_snapshot_abs"):
        env["COAGENTS_SPLIT_MANIFEST"] = str(eval_spec["split_manifest_snapshot_abs"])
    elif eval_spec.get("split_manifest"):
        env["COAGENTS_SPLIT_MANIFEST"] = str(eval_spec["split_manifest"])
    env["COAGENTS_OUTPUT_DIR"] = str(outputs_dir)
    env["COAGENTS_PRED_PATH"] = str(Path(outputs_dir) / "predictions.csv")
    env["COAGENTS_METRICS_PATH"] = str(Path(outputs_dir) / "metrics.json")
    env["COAGENTS_EVAL_OUT"] = str(eval_out_file)
    eval_args = [str(a) for a in (eval_spec.get("eval_args") or [])]
    out_log = Path(job_run_dir) / "eval_stdout.log"
    err_log = Path(job_run_dir) / "eval_stderr.log"
    kwargs = {
        "cwd": str(outputs_dir),
        "env": env,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
    else:
        kwargs["start_new_session"] = True
    proc = subprocess.Popen([py_exe, "-u", str(eval_script), *eval_args], **kwargs)
    try:
        stdout, stderr = proc.communicate(timeout=int(eval_spec.get("eval_timeout_seconds", 120)))
    except subprocess.TimeoutExpired:
        kill_process_tree(proc.pid)
        proc.communicate(timeout=3)
        return "eval_timeout", {}, "locked eval script timed out"
    out_log.write_bytes(stdout or b"")
    err_log.write_bytes(stderr or b"")
    out_text = (stdout or b"").decode("utf-8-sig", errors="replace").strip()
    err_text = (stderr or b"").decode("utf-8-sig", errors="replace").strip()
    if proc.returncode != 0:
        return "eval_failed", {}, (err_text or out_text or f"eval exit {proc.returncode}")[:600]
    metrics = {}
    if eval_out_file.is_file():
        try:
            loaded = json.loads(eval_out_file.read_text(encoding="utf-8-sig"))
            if isinstance(loaded, dict):
                metrics = loaded
        except ValueError:
            return "eval_bad_json", {}, "eval_metrics file is not valid JSON"
    else:
        for line in reversed(out_text.splitlines()):
            s = line.strip()
            if s.startswith("{") and s.endswith("}"):
                try:
                    loaded = json.loads(s)
                    if isinstance(loaded, dict):
                        metrics = loaded
                        break
                except ValueError:
                    continue
    if not metrics:
        return "eval_no_metrics", {}, "locked eval produced no JSON metrics"
    return "ok", metrics, ""


# ---------------------------------------------------------------------------
# Queue Scheduler & Liveness Watchdog
# ---------------------------------------------------------------------------

@dataclass
class ActiveJob:
    item: dict
    proc: subprocess.Popen
    stdout_thread: threading.Thread
    stderr_thread: threading.Thread
    stdout_path: Path
    stderr_path: Path
    sandbox_dir: Path
    run_archive_dir: Path
    outputs_dir: Path
    assigned_gpus: list
    exclusive_gpu: bool
    gpu_degraded: bool
    est_ram_mb: int
    est_vram_mb: int
    cpu_threads: int
    max_wall_seconds: float
    idle_timeout_seconds: float
    started_at: float
    last_activity_at: float
    last_output_bytes: int = 0
    last_cpu_s: float = 0.0
    last_rss_mb: float = 0.0
    peak_ram_mb: float = 0.0
    peak_vram_mb: float = 0.0
    last_gpu_sample_at: float = 0.0
    last_gpu_mem_mb: float = 0.0
    log_lock: threading.Lock = field(default_factory=threading.Lock)
    bytes_written: int = 0
    last_byte_at: float = 0.0


def _stream_pipe_to_file(pipe, target_path, active_job):
    """Continuously drain a child stdout/stderr pipe to disk to prevent deadlocks & track real-time output."""
    try:
        with target_path.open("wb") as out:
            reader = getattr(pipe, "read1", pipe.read)
            while True:
                chunk = reader(4096)
                if not chunk:
                    break
                out.write(chunk)
                out.flush()
                with active_job.log_lock:
                    active_job.bytes_written += len(chunk)
                    active_job.last_byte_at = time.monotonic()
    except OSError:
        pass
    finally:
        try:
            pipe.close()
        except OSError:
            pass


def can_schedule_job(manifest, hw, active_jobs, *,
                     gpu_last_launch, now_ts, warmup_seconds=DEFAULT_WARMUP_SECONDS,
                     min_free_ram_mb=DEFAULT_MIN_FREE_RAM_MB, min_free_vram_mb=DEFAULT_MIN_FREE_VRAM_MB):
    """Pure scheduling decision helper (unit-testable with mock hardware!).

    Returns (decision, assigned_gpus, gpu_degraded, reason):
      decision in {"launch", "wait", "degrade_cpu_launch", "resource_exceeded", "no_gpu"}
    """
    est_ram = max(64, int(manifest.get("estimated_ram_mb", 256)))
    est_vram = max(0, int(manifest.get("estimated_vram_mb", 0)))
    req_gpu = bool(manifest.get("requires_gpu", False)) or int(manifest.get("gpu_count", 0)) > 0
    gpu_count = max(1, int(manifest.get("gpu_count", 1))) if req_gpu else 0
    exclusive = bool(manifest.get("exclusive_gpu", False))
    allow_cpu_fb = bool(manifest.get("allow_cpu_fallback", True))
    cpu_threads = max(1, int(manifest.get("cpu_threads", 2)))

    total_ram = int(hw.get("total_ram_mb", 8192))
    free_ram = int(hw.get("free_ram_mb", total_ram))
    cpu_cores = max(1, int(hw.get("cpu_cores", 1)))

    # Impossible RAM request?
    if not active_jobs and est_ram > max(64, total_ram - min(min_free_ram_mb, total_ram // 4)):
        return "resource_exceeded", [], False, f"requested RAM {est_ram}MB exceeds total usable RAM ({total_ram}MB)"

    unmat_ram = sum(max(0.0, j.est_ram_mb - j.last_rss_mb) for j in active_jobs)
    effective_free_ram = free_ram - unmat_ram
    # Note: if an active job is already running and hardware reports plenty of RAM, still respect min_free_ram_mb.
    if effective_free_ram < est_ram + min_free_ram_mb:
        return "wait", [], False, f"insufficient RAM (effective_free={effective_free_ram:.0f}MB < need {est_ram + min_free_ram_mb}MB)"

    # CPU thread budget: don't wildly oversubscribe cores when other jobs already run
    used_threads = sum(j.cpu_threads for j in active_jobs)
    if active_jobs and (used_threads + cpu_threads > max(cpu_cores, 1)):
        return "wait", [], False, f"CPU threads busy ({used_threads}+{cpu_threads}>{cpu_cores})"

    if not req_gpu:
        return "launch", [], False, "cpu_ok"

    gpus = hw.get("gpus") or []
    if not gpus:
        if allow_cpu_fb:
            return "degrade_cpu_launch", [], True, "no NVIDIA GPU detected; degraded to CPU"
        return "no_gpu", [], False, "no NVIDIA GPU detected and allow_cpu_fallback=false"

    # Build per-GPU reservation snapshot
    gpu_jobs = {int(g["index"]): [] for g in gpus}
    for j in active_jobs:
        for gi in j.assigned_gpus:
            gpu_jobs.setdefault(int(gi), []).append(j)

    # Check if request is physically impossible across GPUs
    if gpu_count > len(gpus):
        return "resource_exceeded", [], False, f"requested {gpu_count} GPUs but only {len(gpus)} present"
    max_usable_vram = max((int(g["total_vram_mb"]) for g in gpus), default=0)
    if not active_jobs and est_vram > max_usable_vram:
        return "resource_exceeded", [], False, f"requested VRAM {est_vram}MB exceeds GPU total {max_usable_vram}MB"

    candidates = []
    cooldown_blocked = False
    for g in gpus:
        gi = int(g["index"])
        occupants = gpu_jobs.get(gi, [])
        if any(j.exclusive_gpu for j in occupants):
            continue
        if exclusive and occupants:
            continue
        if occupants:
            last_t = gpu_last_launch.get(gi, -1e9)
            if (now_ts - last_t) < warmup_seconds:
                cooldown_blocked = True
                continue
        # Account for unmaterialized VRAM reserved by active jobs on this GPU
        unmat_vram = 0.0
        for occ in occupants:
            share = occ.est_vram_mb / max(1, len(occ.assigned_gpus))
            unmat_vram += max(0.0, share - (occ.last_gpu_mem_mb / max(1, len(occ.assigned_gpus))))
        eff_free_vram = int(g["free_vram_mb"]) - unmat_vram
        if eff_free_vram < est_vram + min_free_vram_mb:
            continue
        # Prefer empty GPUs first, then highest effective free VRAM
        candidates.append((0 if not occupants else 1, -eff_free_vram, gi))

    candidates.sort()
    if len(candidates) >= gpu_count:
        chosen = [c[2] for c in candidates[:gpu_count]]
        return "launch", chosen, False, "gpu_ok"
    if cooldown_blocked:
        return "wait", [], False, f"GPU warmup cooldown active ({warmup_seconds:.1f}s)"
    return "wait", [], False, "insufficient free GPU VRAM or GPUs exclusively occupied"


def _tail_key_lines(path, max_chars=1200):
    if not path or not Path(path).is_file():
        return ""
    try:
        raw = Path(path).read_bytes()
        if len(raw) > MAX_LOG_BYTES_READ:
            raw = raw[-MAX_LOG_BYTES_READ:]
        text = raw.decode("utf-8-sig", errors="replace").strip()
    except OSError:
        return ""
    if not text:
        return ""
    lines = text.splitlines()
    # Keep first few lines + error/metric lines + tail lines if long
    if len(text) <= max_chars:
        return text
    key = [ln for ln in lines if re.search(r"(?i)(error|exception|traceback|metric|acc|f1|loss|rmse|mae|auc|score|epoch|done|completed)", ln)]
    picked = lines[:5] + ["..."] + key[-10:] + ["..."] + lines[-15:]
    dedup = []
    for ln in picked:
        if not dedup or dedup[-1] != ln:
            dedup.append(ln)
    clipped, _ = truncate_text("\n".join(dedup), max_chars)
    return clipped


def _seal_receipt(run_archive_dir, receipt):
    payload = {k: v for k, v in receipt.items() if k != "receipt_sha256"}
    receipt["receipt_sha256"] = canonical_sha256(payload)
    publish_json(Path(run_archive_dir) / "receipt.json", receipt, replace=True)
    return receipt


def _next_receipt_id(state, prefix):
    existing = state.get("exp_receipts") or {}
    max_num = 0
    for rid in existing:
        m = re.fullmatch(rf"{prefix}(\d+)", str(rid))
        if m:
            max_num = max(max_num, int(m.group(1)))
    return f"{prefix}{max_num + 1:02d}"


def _format_metric_brief(metrics, primary_metric=None):
    if not isinstance(metrics, dict) or not metrics:
        return "—"
    if primary_metric and primary_metric in metrics:
        v = metrics[primary_metric]
        val_s = f"{v:.4f}" if isinstance(v, float) else str(v)
        return f"{primary_metric}={val_s}"
    for k, v in metrics.items():
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            val_s = f"{v:.4f}" if isinstance(v, float) else str(v)
            return f"{k}={val_s}"
    k, v = next(iter(metrics.items()))
    return f"{k}={str(v)[:18]}"


def _save_queue(root, round_num, qdata):
    qpath = inside(root, f"round_{round_num:02d}/exp_queue.json")
    qpath.parent.mkdir(parents=True, exist_ok=True)
    publish_json(qpath, qdata, replace=True)
    return qpath


def run_queue(
    root,
    round_num,
    *,
    resume=False,
    max_parallel=None,
    poll_interval=DEFAULT_POLL_INTERVAL,
    warmup_seconds=None,
    min_free_ram_mb=None,
    min_free_vram_mb=None,
    queue_wait_timeout=DEFAULT_QUEUE_WAIT_SECONDS,
    hw_probe_fn=None,
    gpu_apps_fn=None,
):
    """Execute all queued experiments for round_num with dynamic scheduling, watchdog & sealed receipts."""
    root = Path(root).resolve()
    qpath = inside(root, f"round_{round_num:02d}/exp_queue.json")
    require(qpath.is_file(), f"queue file not found: {qpath}")
    eval_spec = load_eval_spec(root)
    qdata = read_json(qpath)
    items = qdata.get("items") or []

    warmup = float(warmup_seconds if warmup_seconds is not None else eval_spec.get("warmup_seconds", DEFAULT_WARMUP_SECONDS))
    min_ram = int(min_free_ram_mb if min_free_ram_mb is not None else eval_spec.get("min_free_ram_mb", DEFAULT_MIN_FREE_RAM_MB))
    min_vram = int(min_free_vram_mb if min_free_vram_mb is not None else eval_spec.get("min_free_vram_mb", DEFAULT_MIN_FREE_VRAM_MB))
    probe_fn = hw_probe_fn or probe_hardware
    apps_fn = gpu_apps_fn or query_nvidia_smi_apps
    primary_metric = eval_spec.get("primary_metric")
    py_exe = eval_spec.get("python_exe") or sys.executable
    queue_t0 = time.monotonic()

    # Check locked hashes before doing ANY work
    hash_ok, hash_mismatches = verify_locked_hashes(root, eval_spec)
    pending_items = []
    results = []

    with judge_lock(root, wait=5):
        state = read_json(inside(root, "state.json"))
        exp_receipts = state.setdefault("exp_receipts", {})
        for item in items:
            run_dir_rel = f"round_{round_num:02d}/exp_runs/{item['job_key']}"
            run_dir = inside(root, run_dir_rel)
            receipt_file = run_dir / "receipt.json"
            if resume and receipt_file.is_file():
                try:
                    existing = read_json(receipt_file)
                    saved_sha = existing.get("receipt_sha256")
                    calc_sha = canonical_sha256({k: v for k, v in existing.items() if k != "receipt_sha256"})
                    if saved_sha == calc_sha and existing.get("status") in {"completed", "reused", "failed", "stalled", "timeout", "security_blocked", "tampered"}:
                        item["status"] = existing["status"]
                        item["receipt_id"] = existing["receipt_id"]
                        results.append(existing)
                        continue
                except (OSError, ValueError):
                    pass
            if item.get("status") in {"completed", "reused"} and resume:
                continue
            item["status"] = "queued"
            pending_items.append(item)
        _save_queue(root, round_num, qdata)

    if not hash_ok:
        # Hard-block every pending item immediately on tamper detection!
        with judge_lock(root, wait=5):
            state = read_json(inside(root, "state.json"))
            exp_receipts = state.setdefault("exp_receipts", {})
            for item in pending_items:
                run_dir_rel = f"round_{round_num:02d}/exp_runs/{item['job_key']}"
                run_dir = inside(root, run_dir_rel)
                run_dir.mkdir(parents=True, exist_ok=True)
                rid = _next_receipt_id(state, "F")
                rec = _seal_receipt(run_dir, {
                    "receipt_id": rid,
                    "job_key": item["job_key"],
                    "round": round_num,
                    "participant": item.get("participant", ""),
                    "route": item.get("route", ""),
                    "mode": item.get("mode", "script"),
                    "status": "tampered",
                    "exit_code": None,
                    "started_at": now(),
                    "finished_at": now(),
                    "wall_clock_s": 0.0,
                    "assigned_gpus": [],
                    "cuda_visible_devices": "",
                    "gpu_degraded_to_cpu": False,
                    "peak_ram_mb": 0.0,
                    "peak_vram_mb": 0.0,
                    "gpu_hours": 0.0,
                    "eval_status": "blocked_tampered",
                    "eval_metrics": {},
                    "locked_hash_ok": False,
                    "error_summary": "locked eval tampered: " + "; ".join(hash_mismatches),
                    "code_sha256": item.get("code_sha256", ""),
                    "receipt_path": f"{run_dir_rel}/receipt.json",
                })
                exp_receipts[rid] = rec
                item["status"] = "tampered"
                item["receipt_id"] = rid
                results.append(rec)
            state["revision"] += 1
            state["updated_at"] = now()
            publish_json(inside(root, "state.json"), state, replace=True)
        _save_queue(root, round_num, qdata)
        summary = format_queue_summary(round_num, results, time.monotonic() - queue_t0, False, primary_metric)
        print(summary)
        return results, False

    def finalize_item(item, rec):
        with judge_lock(root, wait=5):
            state = read_json(inside(root, "state.json"))
            exp_receipts = state.setdefault("exp_receipts", {})
            prefix = "R" if rec["status"] in {"completed", "reused"} else "F"
            rid = _next_receipt_id(state, prefix)
            rec["receipt_id"] = rid
            run_dir = inside(root, f"round_{round_num:02d}/exp_runs/{item['job_key']}")
            rec = _seal_receipt(run_dir, rec)
            exp_receipts[rid] = rec
            state["revision"] += 1
            state["updated_at"] = now()
            publish_json(inside(root, "state.json"), state, replace=True)
        item["status"] = rec["status"]
        item["receipt_id"] = rid
        _save_queue(root, round_num, qdata)
        results.append(rec)
        return rec

    active = []
    gpu_last_launch = {}
    waiting = list(pending_items)

    def handle_reuse_or_security(item):
        run_dir_rel = f"round_{round_num:02d}/exp_runs/{item['job_key']}"
        run_dir = inside(root, run_dir_rel)
        run_dir.mkdir(parents=True, exist_ok=True)
        sub_dir = inside(root, item["submission_dir"])
        manifest = read_json(sub_dir / "exp_manifest.json")
        mode = manifest.get("mode", "script")
        if mode == "reuse_previous":
            with judge_lock(root, wait=5):
                state = read_json(inside(root, "state.json"))
                prev_recs = [
                    r for r in (state.get("exp_receipts") or {}).values()
                    if r.get("participant") == item.get("participant")
                    and r.get("status") in {"completed", "reused"}
                    and r.get("round", -1) < round_num
                ]
            prev_recs.sort(key=lambda r: (r.get("round", 0), r.get("finished_at", "")))
            if not prev_recs:
                finalize_item(item, {
                    "job_key": item["job_key"], "round": round_num,
                    "participant": item.get("participant", ""), "route": item.get("route", ""),
                    "mode": "reuse_previous", "status": "failed", "exit_code": None,
                    "started_at": now(), "finished_at": now(), "wall_clock_s": 0.0,
                    "assigned_gpus": [], "cuda_visible_devices": "", "gpu_degraded_to_cpu": False,
                    "peak_ram_mb": 0.0, "peak_vram_mb": 0.0, "gpu_hours": 0.0,
                    "eval_status": "skipped", "eval_metrics": {}, "locked_hash_ok": True,
                    "error_summary": "reuse_previous requested but no prior completed receipt found",
                    "code_sha256": "", "receipt_path": f"{run_dir_rel}/receipt.json",
                })
                return True
            prev = prev_recs[-1]
            finalize_item(item, {
                "job_key": item["job_key"], "round": round_num,
                "participant": item.get("participant", ""), "route": item.get("route", ""),
                "mode": "reuse_previous", "status": "reused",
                "reused_from": prev.get("reused_from") or prev["receipt_id"],
                "exit_code": 0, "started_at": now(), "finished_at": now(),
                "wall_clock_s": 0.0, "assigned_gpus": [], "cuda_visible_devices": "",
                "gpu_degraded_to_cpu": False, "peak_ram_mb": 0.0, "peak_vram_mb": 0.0,
                "gpu_hours": 0.0, "eval_status": prev.get("eval_status", "ok"),
                "eval_metrics": prev.get("eval_metrics", {}), "locked_hash_ok": True,
                "error_summary": "", "code_sha256": prev.get("code_sha256", ""),
                "stdout_log": prev.get("stdout_log", ""), "stderr_log": prev.get("stderr_log", ""),
                "receipt_path": f"{run_dir_rel}/receipt.json",
            })
            return True

        code_path = sub_dir / item["code_file"]
        code_text = code_path.read_text(encoding="utf-8-sig") if code_path.is_file() else ""
        violations = scan_submission_security(manifest, code_text, locked_files=eval_spec.get("locked_files"))
        if violations:
            (run_dir / "stderr.log").write_text("\n".join(violations) + "\n", encoding="utf-8")
            (run_dir / "stdout.log").write_text("", encoding="utf-8")
            finalize_item(item, {
                "job_key": item["job_key"], "round": round_num,
                "participant": item.get("participant", ""), "route": item.get("route", ""),
                "mode": mode, "status": "security_blocked", "exit_code": None,
                "started_at": now(), "finished_at": now(), "wall_clock_s": 0.0,
                "assigned_gpus": [], "cuda_visible_devices": "", "gpu_degraded_to_cpu": False,
                "peak_ram_mb": 0.0, "peak_vram_mb": 0.0, "gpu_hours": 0.0,
                "eval_status": "blocked_security", "eval_metrics": {}, "locked_hash_ok": True,
                "error_summary": "; ".join(violations)[:500],
                "code_sha256": sha256_file(code_path) if code_path.is_file() else "",
                "stdout_log": f"{run_dir_rel}/stdout.log", "stderr_log": f"{run_dir_rel}/stderr.log",
                "receipt_path": f"{run_dir_rel}/receipt.json",
            })
            return True
        return False

    try:
        while waiting or active:
            hw = probe_fn()
            now_ts = time.monotonic()

            # 1. Poll active jobs for completion, idle stall, or wall timeout
            still_active = []
            gpu_apps_map = None
            for job in active:
                tree_pids, cpu_s, rss_mb = sample_process_tree(job.proc.pid)
                if rss_mb > job.peak_ram_mb:
                    job.peak_ram_mb = rss_mb
                job.last_rss_mb = rss_mb
                if (cpu_s - job.last_cpu_s) >= 0.03:
                    job.last_activity_at = now_ts
                job.last_cpu_s = cpu_s
                with job.log_lock:
                    cur_bytes = job.bytes_written
                    last_b = job.last_byte_at
                if cur_bytes > job.last_output_bytes:
                    job.last_output_bytes = cur_bytes
                    job.last_activity_at = max(job.last_activity_at, last_b or now_ts)

                if job.assigned_gpus and (now_ts - job.last_gpu_sample_at) >= 2.0:
                    job.last_gpu_sample_at = now_ts
                    if gpu_apps_map is None:
                        gpu_apps_map = apps_fn()
                    vram_sum = sum(gpu_apps_map.get(pid, 0) for pid in tree_pids)
                    if vram_sum > job.peak_vram_mb:
                        job.peak_vram_mb = float(vram_sum)
                    if abs(vram_sum - job.last_gpu_mem_mb) >= 16:
                        job.last_activity_at = now_ts
                    job.last_gpu_mem_mb = float(vram_sum)
                    for g in hw.get("gpus") or []:
                        if int(g["index"]) in job.assigned_gpus and int(g.get("utilization_pct", 0)) >= 5:
                            job.last_activity_at = now_ts

                rc = job.proc.poll()
                killed_status = None
                kill_reason = ""
                if rc is None:
                    elapsed = now_ts - job.started_at
                    idle_s = now_ts - job.last_activity_at
                    if elapsed >= job.max_wall_seconds:
                        killed_status = "timeout"
                        kill_reason = f"exceeded max_wall_seconds ({job.max_wall_seconds:.0f}s)"
                    elif idle_s >= job.idle_timeout_seconds:
                        killed_status = "stalled"
                        kill_reason = f"no output/CPU/GPU activity for {idle_s:.1f}s (idle_timeout={job.idle_timeout_seconds:.0f}s)"
                    if killed_status:
                        kill_process_tree(job.proc.pid)
                        try:
                            job.proc.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            try:
                                job.proc.kill()
                            except OSError:
                                pass
                            job.proc.wait(timeout=3)
                        rc = job.proc.returncode

                if rc is None:
                    still_active.append(job)
                    continue

                # Reap reader threads cleanly (0 zombies)
                job.stdout_thread.join(timeout=3)
                job.stderr_thread.join(timeout=3)
                wall_s = max(0.01, time.monotonic() - job.started_at)
                gpu_h = (wall_s / 3600.0) * len(job.assigned_gpus)

                # Copy outputs from sandbox into archive
                arch_outputs = job.run_archive_dir / "outputs"
                if job.outputs_dir.is_dir():
                    shutil.copytree(job.outputs_dir, arch_outputs, dirs_exist_ok=True)
                shutil.copy2(job.stdout_path, job.run_archive_dir / "stdout.log")
                shutil.copy2(job.stderr_path, job.run_archive_dir / "stderr.log")
                err_raw = (job.run_archive_dir / "stderr.log").read_text(encoding="utf-8-sig", errors="replace")
                out_raw = (job.run_archive_dir / "stdout.log").read_text(encoding="utf-8-sig", errors="replace")

                # Re-verify locked hashes AFTER every job!
                post_ok, post_mismatches = verify_locked_hashes(root, eval_spec)
                run_dir_rel = f"round_{round_num:02d}/exp_runs/{job.item['job_key']}"

                if not post_ok:
                    status = "tampered"
                    err_sum = "locked eval tampered after run: " + "; ".join(post_mismatches)
                    eval_status, eval_metrics = "blocked_tampered", {}
                elif SECURITY_BLOCK_MARKER in err_raw or SECURITY_BLOCK_MARKER in out_raw:
                    status = "security_blocked"
                    hit = next((ln for ln in (err_raw + "\n" + out_raw).splitlines() if SECURITY_BLOCK_MARKER in ln), "runtime security block")
                    err_sum = hit.strip()[:500]
                    eval_status, eval_metrics = "blocked_security", {}
                elif killed_status:
                    status = killed_status
                    err_sum = kill_reason
                    eval_status, eval_metrics = "skipped", {}
                elif rc != 0:
                    status = "failed"
                    err_sum = _tail_key_lines(job.run_archive_dir / "stderr.log", 500) or f"exit code {rc}"
                    eval_status, eval_metrics = "skipped", {}
                else:
                    eval_status, eval_metrics, eval_err = _run_locked_eval(
                        eval_spec, arch_outputs, job.run_archive_dir, job.assigned_gpus
                    )
                    if eval_status == "ok":
                        status = "completed"
                        err_sum = ""
                    elif eval_status == "skipped":
                        # If no locked eval script configured, read metrics.json produced by job
                        mpath = arch_outputs / "metrics.json"
                        if mpath.is_file():
                            try:
                                eval_metrics = json.loads(mpath.read_text(encoding="utf-8-sig"))
                            except ValueError:
                                pass
                        status = "completed"
                        err_sum = ""
                    else:
                        status = "failed"
                        err_sum = eval_err or f"eval failed: {eval_status}"

                # Clean up isolated temp sandbox directory
                shutil.rmtree(job.sandbox_dir, ignore_errors=True)

                finalize_item(job.item, {
                    "job_key": job.item["job_key"],
                    "round": round_num,
                    "participant": job.item.get("participant", ""),
                    "route": job.item.get("route", ""),
                    "mode": job.item.get("mode", "script"),
                    "status": status,
                    "exit_code": rc,
                    "started_at": job.item.get("started_at", now()),
                    "finished_at": now(),
                    "wall_clock_s": round(wall_s, 3),
                    "assigned_gpus": job.assigned_gpus,
                    "cuda_visible_devices": ",".join(str(g) for g in job.assigned_gpus),
                    "gpu_degraded_to_cpu": job.gpu_degraded,
                    "peak_ram_mb": round(job.peak_ram_mb, 1),
                    "peak_vram_mb": round(job.peak_vram_mb, 1),
                    "gpu_hours": round(gpu_h, 6),
                    "eval_status": eval_status,
                    "eval_metrics": eval_metrics,
                    "locked_hash_ok": post_ok,
                    "error_summary": err_sum,
                    "code_sha256": job.item.get("code_sha256", ""),
                    "stdout_log": f"{run_dir_rel}/stdout.log",
                    "stderr_log": f"{run_dir_rel}/stderr.log",
                    "stdout_sha256": sha256_file(job.run_archive_dir / "stdout.log"),
                    "stderr_sha256": sha256_file(job.run_archive_dir / "stderr.log"),
                    "receipt_path": f"{run_dir_rel}/receipt.json",
                })
                if not post_ok:
                    hash_ok = False
            active = still_active

            # 2. Try to launch waiting jobs
            still_waiting = []
            for item in waiting:
                if handle_reuse_or_security(item):
                    continue
                if max_parallel is not None and len(active) >= max_parallel:
                    still_waiting.append(item)
                    continue
                sub_dir = inside(root, item["submission_dir"])
                manifest = normalize_manifest(read_json(sub_dir / "exp_manifest.json"), eval_spec)
                decision, chosen_gpus, gpu_degraded, reason = can_schedule_job(
                    manifest, hw, active,
                    gpu_last_launch=gpu_last_launch,
                    now_ts=time.monotonic(),
                    warmup_seconds=warmup,
                    min_free_ram_mb=min_ram,
                    min_free_vram_mb=min_vram,
                )
                if decision in {"resource_exceeded", "no_gpu"}:
                    finalize_item(item, {
                        "job_key": item["job_key"], "round": round_num,
                        "participant": item.get("participant", ""), "route": item.get("route", ""),
                        "mode": manifest["mode"], "status": decision, "exit_code": None,
                        "started_at": now(), "finished_at": now(), "wall_clock_s": 0.0,
                        "assigned_gpus": [], "cuda_visible_devices": "", "gpu_degraded_to_cpu": False,
                        "peak_ram_mb": 0.0, "peak_vram_mb": 0.0, "gpu_hours": 0.0,
                        "eval_status": "skipped", "eval_metrics": {}, "locked_hash_ok": True,
                        "error_summary": reason, "code_sha256": item.get("code_sha256", ""),
                        "receipt_path": f"round_{round_num:02d}/exp_runs/{item['job_key']}/receipt.json",
                    })
                    continue
                if decision == "wait":
                    if (time.monotonic() - queue_t0) >= queue_wait_timeout and not active:
                        finalize_item(item, {
                            "job_key": item["job_key"], "round": round_num,
                            "participant": item.get("participant", ""), "route": item.get("route", ""),
                            "mode": manifest["mode"], "status": "timeout", "exit_code": None,
                            "started_at": now(), "finished_at": now(), "wall_clock_s": 0.0,
                            "assigned_gpus": [], "cuda_visible_devices": "", "gpu_degraded_to_cpu": False,
                            "peak_ram_mb": 0.0, "peak_vram_mb": 0.0, "gpu_hours": 0.0,
                            "eval_status": "skipped", "eval_metrics": {}, "locked_hash_ok": True,
                            "error_summary": f"queue wait timeout: {reason}",
                            "code_sha256": item.get("code_sha256", ""),
                            "receipt_path": f"round_{round_num:02d}/exp_runs/{item['job_key']}/receipt.json",
                        })
                    else:
                        still_waiting.append(item)
                    continue

                # Launch inside isolated temp directory OUTSIDE .coagents/debates/
                run_archive_dir = inside(root, f"round_{round_num:02d}/exp_runs/{item['job_key']}")
                run_archive_dir.mkdir(parents=True, exist_ok=True)
                sandbox_dir = Path(tempfile.mkdtemp(prefix=f"coagents-exp-{item['job_key'][:12]}-"))
                outputs_dir = sandbox_dir / "outputs"
                outputs_dir.mkdir(parents=True, exist_ok=True)
                code_src = sub_dir / item["code_file"]
                item["code_sha256"] = sha256_file(code_src) if code_src.is_file() else ""

                try:
                    if manifest["mode"] == "patch":
                        repo_dir = eval_spec.get("repo_dir")
                        require(repo_dir and Path(repo_dir).is_dir(), "patch mode requires a registered repo_dir")
                        work_dir = sandbox_dir / "repo"
                        shutil.copytree(
                            repo_dir, work_dir,
                            ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc", ".coagents"),
                        )
                        apply_unified_diff(work_dir, code_src.read_text(encoding="utf-8-sig"))
                        entry_abs = (work_dir / manifest["entrypoint"]).resolve()
                        require(work_dir.resolve() in entry_abs.parents and entry_abs.is_file(),
                                f"patch entrypoint not found: {manifest['entrypoint']}")
                    else:
                        work_dir = sandbox_dir / "work"
                        work_dir.mkdir(parents=True, exist_ok=True)
                        entry_abs = (work_dir / manifest["entrypoint"]).resolve()
                        require(work_dir.resolve() in entry_abs.parents,
                                f"script entrypoint escapes sandbox: {manifest['entrypoint']}")
                        entry_abs.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(code_src, entry_abs)
                except (OSError, ValueError) as exc:
                    shutil.rmtree(sandbox_dir, ignore_errors=True)
                    finalize_item(item, {
                        "job_key": item["job_key"], "round": round_num,
                        "participant": item.get("participant", ""), "route": item.get("route", ""),
                        "mode": manifest["mode"], "status": "failed", "exit_code": None,
                        "started_at": now(), "finished_at": now(), "wall_clock_s": 0.0,
                        "assigned_gpus": [], "cuda_visible_devices": "", "gpu_degraded_to_cpu": False,
                        "peak_ram_mb": 0.0, "peak_vram_mb": 0.0, "gpu_hours": 0.0,
                        "eval_status": "skipped", "eval_metrics": {}, "locked_hash_ok": True,
                        "error_summary": f"sandbox setup failed: {exc}"[:500],
                        "code_sha256": item.get("code_sha256", ""),
                        "receipt_path": f"round_{round_num:02d}/exp_runs/{item['job_key']}/receipt.json",
                    })
                    continue

                boot_path = _write_sandbox_bootstrap(sandbox_dir, root, eval_spec)
                env = _build_job_env(
                    manifest, eval_spec, outputs_dir,
                    assigned_gpus=chosen_gpus, gpu_degraded=gpu_degraded,
                    cpu_cap=hw.get("cpu_cores", 1),
                )
                stdout_path = sandbox_dir / "stdout.log"
                stderr_path = sandbox_dir / "stderr.log"
                cmd = [py_exe, "-u", str(boot_path), str(entry_abs), *manifest["args"]]
                popen_kwargs = {
                    "cwd": str(work_dir),
                    "env": env,
                    "stdin": subprocess.DEVNULL,
                    "stdout": subprocess.PIPE,
                    "stderr": subprocess.PIPE,
                }
                if os.name == "nt":
                    popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
                else:
                    popen_kwargs["start_new_session"] = True
                proc = subprocess.Popen(cmd, **popen_kwargs)
                launch_ts = time.monotonic()
                item["status"] = "running"
                item["started_at"] = now()
                _save_queue(root, round_num, qdata)
                for gi in chosen_gpus:
                    gpu_last_launch[gi] = launch_ts
                aj = ActiveJob(
                    item=item, proc=proc,
                    stdout_thread=None, stderr_thread=None,
                    stdout_path=stdout_path, stderr_path=stderr_path,
                    sandbox_dir=sandbox_dir, run_archive_dir=run_archive_dir,
                    outputs_dir=outputs_dir, assigned_gpus=chosen_gpus,
                    exclusive_gpu=manifest["exclusive_gpu"], gpu_degraded=gpu_degraded,
                    est_ram_mb=manifest["estimated_ram_mb"], est_vram_mb=manifest["estimated_vram_mb"],
                    cpu_threads=manifest["cpu_threads"],
                    max_wall_seconds=float(manifest["max_wall_seconds"]),
                    idle_timeout_seconds=float(manifest["idle_timeout_seconds"]),
                    started_at=launch_ts, last_activity_at=launch_ts,
                )
                aj.stdout_thread = threading.Thread(target=_stream_pipe_to_file, args=(proc.stdout, stdout_path, aj), daemon=True)
                aj.stderr_thread = threading.Thread(target=_stream_pipe_to_file, args=(proc.stderr, stderr_path, aj), daemon=True)
                aj.stdout_thread.start()
                aj.stderr_thread.start()
                active.append(aj)
                # Refresh hw view slightly inside the loop by marking reserved resources via active list
            waiting = still_waiting
            if waiting or active:
                time.sleep(poll_interval)
    except BaseException:
        for job in active:
            kill_process_tree(job.proc.pid)
            try:
                job.proc.wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired):
                pass
            shutil.rmtree(job.sandbox_dir, ignore_errors=True)
        raise

    total_wall = time.monotonic() - queue_t0
    summary = format_queue_summary(round_num, results, total_wall, hash_ok, primary_metric)
    print(summary)
    return results, hash_ok


def format_queue_summary(round_num, results, total_wall_s, hash_ok, primary_metric=None):
    """Format strictly <=25-line concise stdout summary for run-queue."""
    counts = {}
    total_gpu_h = 0.0
    for r in results:
        st = r.get("status", "unknown")
        counts[st] = counts.get(st, 0) + 1
        total_gpu_h += float(r.get("gpu_hours") or 0.0)
    lines = [
        (f"[CoAgents exp_runner] round={round_num} jobs={len(results)} "
         f"ok={counts.get('completed', 0)} reused={counts.get('reused', 0)} "
         f"failed={counts.get('failed', 0)} stalled={counts.get('stalled', 0)} "
         f"blocked={counts.get('security_blocked', 0) + counts.get('tampered', 0)} "
         f"wall={total_wall_s:.1f}s gpu_h={total_gpu_h:.4f} hash_ok={hash_ok}"),
        "| Receipt | Job | Status | Key Metric | Wall(s) | RAM(MB) | VRAM(MB) | GPU-h |",
    ]
    max_rows = MAX_SUMMARY_LINES - 4
    for r in results[:max_rows]:
        metric_s = _format_metric_brief(r.get("eval_metrics"), primary_metric)
        jname = str(r.get("job_key", ""))[:18]
        lines.append(
            f"| {r.get('receipt_id', '-')} | {jname} | {r.get('status', '-')} | "
            f"{metric_s} | {float(r.get('wall_clock_s') or 0):.1f} | "
            f"{float(r.get('peak_ram_mb') or 0):.0f} | {float(r.get('peak_vram_mb') or 0):.0f} | "
            f"{float(r.get('gpu_hours') or 0):.4f} |"
        )
    if len(results) > max_rows:
        lines.append(f"... +{len(results) - max_rows} more job(s) recorded in round_{round_num:02d}/exp_queue.json")
    lines.append(f"Queue archive: round_{round_num:02d}/exp_queue.json (full logs & SHA-256 receipts saved)")
    return "\n".join(lines[:MAX_SUMMARY_LINES])


def format_seat_exp_dossier(root, receipts, *, code_receipt_id=None, max_chars=MAX_DOSSIER_CHARS):
    """Build a seat-private empirical receipt & compressed log summary (hard-capped <=4,500 chars)."""
    root = Path(root).resolve()
    lines = [
        "以下为你本席**自己**的真实实验回执与压缩日志摘要（仅你本席可见，已硬裁剪 ≤4,500 字符）。",
        "引用实跑结果必须在同一行标注 `[实证日志:R0X]`；引用代码核验回执须标注 `[代码核验:K0X]`；",
        "若实验失败、超时、假死或被安全拦截，**必须**标注 `[实验失败:F0X]` 并如实分析原因，严禁虚构未跑出的指标。",
        "",
    ]
    if code_receipt_id:
        lines.append(f"- 代码核验回执：`[代码核验:{code_receipt_id}]`")
    for rec in receipts:
        rid = rec.get("receipt_id", "?")
        status = rec.get("status", "unknown")
        is_ok = status in {"completed", "reused"}
        badge = f"[实证日志:{rid}]" if is_ok else f"[实验失败:{rid}]"
        lines.append(f"### {badge} 状态：{status}（模式：{rec.get('mode', '-')}，退出码：{rec.get('exit_code')}）")
        if rec.get("reused_from"):
            lines.append(f"- 复用此前实证回执：`[实证日志:{rec['reused_from']}]`")
        lines.append(
            f"- 资源实耗：墙钟 `{float(rec.get('wall_clock_s') or 0):.2f}s` ｜ "
            f"峰值内存 `{float(rec.get('peak_ram_mb') or 0):.1f} MB` ｜ "
            f"峰值显存 `{float(rec.get('peak_vram_mb') or 0):.1f} MB` ｜ "
            f"GPU-hours `{float(rec.get('gpu_hours') or 0):.6f}` ｜ "
            f"锁定评测哈希核验 `{'通过' if rec.get('locked_hash_ok') else '异常'}`"
        )
        if rec.get("gpu_degraded_to_cpu"):
            lines.append("- 调度说明：本机无可用 NVIDIA GPU，已优雅降级至纯 CPU 运行。")
        metrics = rec.get("eval_metrics") or {}
        if metrics:
            lines.append("- 锁定评测脚本官方指标：" + json.dumps(metrics, ensure_ascii=False))
        if rec.get("error_summary"):
            lines.append(f"- 错误/终止摘要：{rec['error_summary']}")
        lines.append(f"- 回执哈希（SHA-256 前 16 位）：`{str(rec.get('receipt_sha256', ''))[:16]}`")
        if rec.get("stdout_log"):
            try:
                tail = _tail_key_lines(inside(root, rec["stdout_log"]), max_chars=1200)
                if tail:
                    lines.append("#### 标准输出关键摘录\n```text\n" + tail + "\n```")
            except (OSError, ValueError):
                pass
        if rec.get("stderr_log") and (not is_ok or rec.get("error_summary")):
            try:
                etail = _tail_key_lines(inside(root, rec["stderr_log"]), max_chars=900)
                if etail:
                    lines.append("#### 标准错误关键摘录\n```text\n" + etail + "\n```")
            except (OSError, ValueError):
                pass
        lines.append("")
    dossier, _ = truncate_text("\n".join(lines), max_chars)
    return dossier


def enqueue_submission(root, round_num, *, job_key, participant, route, manifest, code_text, code_file=None):
    """Persist a submission under round_XX/exp_submissions/<job_key>/ and append/update exp_queue.json."""
    root = Path(root).resolve()
    eval_spec = load_eval_spec(root)
    norm_manifest = normalize_manifest(manifest, eval_spec)
    sub_rel = f"round_{round_num:02d}/exp_submissions/{job_key}"
    sub_dir = inside(root, sub_rel)
    sub_dir.mkdir(parents=True, exist_ok=True)
    publish_json(sub_dir / "exp_manifest.json", norm_manifest, replace=True)

    if norm_manifest["mode"] == "reuse_previous":
        cfile = ""
        code_sha = ""
    else:
        if not code_file:
            cfile = "patch.diff" if norm_manifest["mode"] == "patch" else Path(norm_manifest["entrypoint"]).name
            if not cfile or cfile in {".", ".."}:
                cfile = "experiment.py"
        else:
            cfile = Path(code_file).name
        code_path = sub_dir / cfile
        code_path.write_text(code_text, encoding="utf-8")
        code_sha = sha256_file(code_path)

    violations = scan_submission_security(norm_manifest, code_text, locked_files=eval_spec.get("locked_files"))
    with judge_lock(root, wait=5):
        state = read_json(inside(root, "state.json"))
        exp_receipts = state.setdefault("exp_receipts", {})
        if violations:
            rec_id = _next_receipt_id(state, "F")
            exp_receipts[rec_id] = {
                "receipt_id": rec_id, "job_key": job_key, "round": round_num,
                "participant": participant, "route": route, "mode": norm_manifest["mode"],
                "status": "security_blocked", "exit_code": None,
                "started_at": now(), "finished_at": now(), "wall_clock_s": 0.0,
                "assigned_gpus": [], "cuda_visible_devices": "", "gpu_degraded_to_cpu": False,
                "peak_ram_mb": 0.0, "peak_vram_mb": 0.0, "gpu_hours": 0.0,
                "eval_status": "blocked_security", "eval_metrics": {}, "locked_hash_ok": True,
                "error_summary": "; ".join(violations)[:500], "code_sha256": code_sha,
            }
            exp_receipts[rec_id]["receipt_sha256"] = canonical_sha256(
                {k: v for k, v in exp_receipts[rec_id].items() if k != "receipt_sha256"}
            )
            check_ok = False
        else:
            rec_id = _next_receipt_id(state, "K")
            exp_receipts[rec_id] = {
                "receipt_id": rec_id, "job_key": job_key, "round": round_num,
                "participant": participant, "route": route, "mode": norm_manifest["mode"],
                "status": "code_verified", "code_sha256": code_sha,
                "submission_dir": sub_rel, "checked_at": now(),
                "wall_clock_s": 0.0, "peak_ram_mb": 0.0, "peak_vram_mb": 0.0, "gpu_hours": 0.0,
                "locked_hash_ok": True, "eval_metrics": {},
            }
            exp_receipts[rec_id]["receipt_sha256"] = canonical_sha256(
                {k: v for k, v in exp_receipts[rec_id].items() if k != "receipt_sha256"}
            )
            check_ok = True
        state["revision"] += 1
        state["updated_at"] = now()
        publish_json(inside(root, "state.json"), state, replace=True)

    qpath = inside(root, f"round_{round_num:02d}/exp_queue.json")
    qdata = read_json(qpath) if qpath.is_file() else {"schema": 1, "round": round_num, "items": []}
    items = [it for it in (qdata.get("items") or []) if it.get("job_key") != job_key]
    item = {
        "job_key": job_key,
        "participant": participant,
        "route": route,
        "round": round_num,
        "mode": norm_manifest["mode"],
        "submission_dir": sub_rel,
        "code_file": cfile,
        "code_sha256": code_sha,
        "status": "queued" if check_ok else "security_blocked",
        "code_receipt_id": rec_id if check_ok else None,
        "receipt_id": None if check_ok else rec_id,
    }
    items.append(item)
    qdata["items"] = items
    _save_queue(root, round_num, qdata)
    return item, violations


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    hw_p = sub.add_parser("hardware", help="probe local CPU/RAM/GPU summary")
    hw_p.add_argument("--json", action="store_true")

    rq_p = sub.add_parser("run-queue", help="run queued experiments for a round")
    rq_p.add_argument("debate", type=Path)
    rq_p.add_argument("--round", type=int, required=True, dest="round_num")
    rq_p.add_argument("--resume", action="store_true")
    rq_p.add_argument("--max-parallel", type=int, default=None)
    rq_p.add_argument("--poll-interval", type=float, default=DEFAULT_POLL_INTERVAL)
    rq_p.add_argument("--warmup-seconds", type=float, default=None)
    rq_p.add_argument("--min-free-ram-mb", type=int, default=None)
    rq_p.add_argument("--min-free-vram-mb", type=int, default=None)
    rq_p.add_argument("--queue-wait-timeout", type=float, default=DEFAULT_QUEUE_WAIT_SECONDS)

    enq_p = sub.add_parser("enqueue", help="enqueue a prepared submission directory")
    enq_p.add_argument("debate", type=Path)
    enq_p.add_argument("--round", type=int, required=True, dest="round_num")
    enq_p.add_argument("--job-key", required=True)
    enq_p.add_argument("--participant", required=True)
    enq_p.add_argument("--route", default="")
    enq_p.add_argument("--manifest", type=Path, required=True)
    enq_p.add_argument("--code", type=Path, default=None)

    chk_p = sub.add_parser("verify-hashes", help="verify locked evaluation files SHA-256")
    chk_p.add_argument("debate", type=Path)

    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")

    try:
        if args.command == "hardware":
            hw = probe_hardware()
            if args.json:
                emit(hw)
            else:
                print(format_hardware_summary(hw))
            return 0
        root = debate_root(args.debate)
        if args.command == "verify-hashes":
            ok, mismatches = verify_locked_hashes(root)
            emit({"ok": ok, "mismatches": mismatches})
            return 0 if ok else 2
        if args.command == "enqueue":
            manifest = read_json(args.manifest)
            code_text = args.code.read_text(encoding="utf-8-sig") if args.code else ""
            item, violations = enqueue_submission(
                root, args.round_num,
                job_key=args.job_key,
                participant=args.participant,
                route=args.route or f"job_{uuid.uuid4().hex[:16]}",
                manifest=manifest,
                code_text=code_text,
                code_file=args.code.name if args.code else None,
            )
            emit({"enqueued": not violations, "item": item, "violations": violations})
            return 0 if not violations else 2
        if args.command == "run-queue":
            _, hash_ok = run_queue(
                root, args.round_num,
                resume=args.resume,
                max_parallel=args.max_parallel,
                poll_interval=args.poll_interval,
                warmup_seconds=args.warmup_seconds,
                min_free_ram_mb=args.min_free_ram_mb,
                min_free_vram_mb=args.min_free_vram_mb,
                queue_wait_timeout=args.queue_wait_timeout,
            )
            return 0 if hash_ok else 2
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
