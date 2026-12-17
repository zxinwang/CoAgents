"""Sandboxed research proxy, offline Python calc, safe web search/fetch, and process-tree killer for CoAgents v0.6.0."""
import ast
from html.parser import HTMLParser
import ipaddress
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

sys.dont_write_bytecode = True

DEFAULT_MAX_TOOL_CALLS = 4
HARD_MAX_TOOL_CALLS = 8
DEFAULT_TOOL_TIMEOUT = 20
HARD_MAX_TOOL_TIMEOUT = 60
TOTAL_PROXY_BUDGET_SECONDS = 90
MAX_ITEM_CHARS = 1200
MAX_DOSSIER_CHARS = 4500
MAX_FETCH_BYTES = 262144
USER_AGENT = "CoAgents-ResearchProxy/0.6 (ReadOnly; +https://github.com/zxinwang/CoAgents)"

TOOL_REQUEST_BLOCK = re.compile(
    r"<!--\s*COAGENTS:TOOL_REQUEST\s*-->(.*?)<!--\s*/COAGENTS:TOOL_REQUEST\s*-->",
    re.S | re.I,
)
TOOL_REQUEST_OPEN_ONLY = re.compile(r"<!--\s*COAGENTS:TOOL_REQUEST\s*-->(.*)", re.S | re.I)

ALLOWED_CALC_IMPORTS = frozenset({
    "bisect", "cmath", "collections", "datetime", "decimal", "fractions",
    "functools", "heapq", "itertools", "json", "math", "random", "re",
    "statistics", "time",
})
FORBIDDEN_CALC_NAMES = frozenset({
    "__import__", "breakpoint", "compile", "delattr", "dir", "eval", "exec",
    "getattr", "globals", "help", "input", "locals", "memoryview", "open",
    "setattr", "vars",
})


def kill_process_tree(pid):
    """Force-terminate a process and all its descendants across Windows and POSIX."""
    if not pid:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
    else:
        try:
            os.killpg(os.getpgid(pid), signal.SIGKILL)
        except (OSError, ProcessLookupError):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass


def run_process_tree(cmd, *, cwd=None, env=None, timeout=60, payload=None):
    """Run a subprocess with strict process-tree cleanup on timeout or error."""
    kwargs = {
        "cwd": cwd,
        "env": env,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "stdin": subprocess.PIPE if payload is not None else subprocess.DEVNULL,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
    else:
        kwargs["start_new_session"] = True
    proc = subprocess.Popen(cmd, **kwargs)
    try:
        stdout, stderr = proc.communicate(input=payload, timeout=timeout)
        return subprocess.CompletedProcess(cmd, proc.returncode, stdout or b"", stderr or b"")
    except subprocess.TimeoutExpired:
        kill_process_tree(proc.pid)
        try:
            proc.kill()
        except OSError:
            pass
        try:
            proc.communicate(timeout=3)
        except (OSError, subprocess.TimeoutExpired):
            pass
        raise
    except BaseException:
        kill_process_tree(proc.pid)
        try:
            proc.kill()
        except OSError:
            pass
        raise


def truncate_text(text, limit):
    text = re.sub(r"\r\n?|\u2028|\u2029", "\n", str(text or ""))
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) <= limit:
        return text, False
    suffix = "\n...[已按上下文硬上限截断]"
    budget = max(40, limit - len(suffix))
    cut = text[:budget]
    nl = cut.rfind("\n")
    if nl > budget // 2:
        cut = cut[:nl]
    return cut.rstrip() + suffix, True


def is_safe_public_url(url):
    """Allow only public http/https URLs; block file://, localhost, private/link-local/metadata IPs."""
    if not isinstance(url, str) or not url.strip():
        return False, "empty URL"
    raw = url.strip()
    if len(raw) > 2048 or any(ch in raw for ch in "\r\n\t\x00 "):
        return False, "malformed URL"
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme.lower() not in {"http", "https"}:
        return False, f"disallowed URL scheme: {parsed.scheme or 'none'}"
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return False, "missing hostname"
    if host in {"localhost", "localhost.localdomain"} or host.endswith((".local", ".internal", ".localhost")):
        return False, f"disallowed local hostname: {host}"
    try:
        ipaddress.ip_address(host)
        host_is_ip = True
    except ValueError:
        host_is_ip = False
    tun_fake_ip_net = ipaddress.ip_network("198.18.0.0/15")
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme.lower() == "https" else 80),
                                   type=socket.SOCK_STREAM)
    except OSError as error:
        return False, f"DNS resolution failed: {error}"
    if not infos:
        return False, "DNS returned no addresses"
    for info in infos:
        addr = info[4][0]
        try:
            ip = ipaddress.ip_address(addr.split("%")[0])
        except ValueError:
            return False, f"invalid resolved IP: {addr}"
        # Allow RFC 2544 TUN fake-IP (198.18.0.0/15) ONLY for public domain hostnames (not literal IPs).
        if not host_is_ip and ip.version == 4 and ip in tun_fake_ip_net:
            continue
        if (ip.is_private or ip.is_loopback or ip.is_link_local
                or ip.is_multicast or ip.is_reserved or ip.is_unspecified):
            return False, f"blocked non-public IP: {ip}"
    return True, "ok"


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, newurl)
        ok, reason = is_safe_public_url(target)
        if not ok:
            raise urllib.error.URLError(f"blocked redirect target: {reason}")
        return super().redirect_request(req, fp, code, msg, headers, target)


class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._skip = 0
        self._in_title = False
        self.title_parts = []
        self.text_parts = []

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t in {"script", "style", "noscript", "svg", "iframe"}:
            self._skip += 1
        elif t == "title":
            self._in_title = True
        elif t in {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "section", "article"}:
            self.text_parts.append("\n")

    def handle_endtag(self, tag):
        t = tag.lower()
        if t in {"script", "style", "noscript", "svg", "iframe"} and self._skip > 0:
            self._skip -= 1
        elif t == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._skip > 0:
            return
        cleaned = re.sub(r"\s+", " ", data)
        if self._in_title:
            self.title_parts.append(cleaned)
        if cleaned.strip():
            self.text_parts.append(cleaned)

    def result(self):
        title = re.sub(r"\s+", " ", "".join(self.title_parts)).strip()
        body = "".join(self.text_parts)
        body = re.sub(r"[ \t]+", " ", body)
        body = re.sub(r"\n{3,}", "\n\n", body).strip()
        return title, body


class _DDGResultParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.items = []
        self._in_link = False
        self._in_snippet = False
        self._cur_href = ""
        self._cur_title = []
        self._cur_snippet = []

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        cls = attr.get("class", "")
        if tag == "a" and "result__a" in cls:
            self._in_link = True
            self._cur_href = attr.get("href", "")
            self._cur_title = []
        elif "result__snippet" in cls:
            self._in_snippet = True
            self._cur_snippet = []

    def handle_endtag(self, tag):
        if tag == "a" and self._in_link:
            self._in_link = False
            url = self._normalize_ddg_url(self._cur_href)
            title = re.sub(r"\s+", " ", "".join(self._cur_title)).strip()
            if url and title:
                self.items.append({"title": title, "url": url, "snippet": ""})
        elif self._in_snippet and tag in {"a", "div", "span"}:
            self._in_snippet = False
            snippet = re.sub(r"\s+", " ", "".join(self._cur_snippet)).strip()
            if self.items and snippet and not self.items[-1]["snippet"]:
                self.items[-1]["snippet"] = snippet

    def handle_data(self, data):
        if self._in_link:
            self._cur_title.append(data)
        elif self._in_snippet:
            self._cur_snippet.append(data)

    @staticmethod
    def _normalize_ddg_url(href):
        if not href:
            return ""
        if href.startswith("//"):
            href = "https:" + href
        parsed = urllib.parse.urlparse(href)
        if "duckduckgo.com" in (parsed.hostname or "") and parsed.path.startswith("/l/"):
            qs = urllib.parse.parse_qs(parsed.query)
            if qs.get("uddg"):
                return qs["uddg"][0]
        return href if parsed.scheme in {"http", "https"} else ""


def _http_get(url, timeout=15, max_bytes=MAX_FETCH_BYTES):
    ok, reason = is_safe_public_url(url)
    if not ok:
        raise ValueError(f"blocked URL: {reason}")
    opener = urllib.request.build_opener(_SafeRedirectHandler)
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml,application/json,text/plain;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    })
    with opener.open(req, timeout=timeout) as resp:
        final_url = resp.geturl()
        ok_final, reason_final = is_safe_public_url(final_url)
        if not ok_final:
            raise ValueError(f"blocked final URL: {reason_final}")
        content_type = resp.headers.get("Content-Type", "")
        raw = resp.read(max_bytes + 1)
        truncated_bytes = len(raw) > max_bytes
        if truncated_bytes:
            raw = raw[:max_bytes]
        charset = "utf-8"
        m = re.search(r"charset=([A-Za-z0-9._-]+)", content_type, re.I)
        if m:
            charset = m.group(1)
        text = raw.decode(charset, errors="replace")
        return final_url, content_type, text


def proxy_web_fetch(url, *, timeout=DEFAULT_TOOL_TIMEOUT, max_chars=MAX_ITEM_CHARS):
    try:
        final_url, content_type, text = _http_get(url, timeout=timeout)
        if "html" in content_type.lower() or "<html" in text[:400].lower():
            parser = _TextExtractor()
            parser.feed(text)
            title, body = parser.result()
        else:
            title, body = "", text
        summary, was_trunc = truncate_text(body, max_chars)
        return {
            "status": "ok",
            "url": final_url,
            "title": title[:160],
            "summary": summary,
            "truncated": was_trunc,
        }
    except (OSError, ValueError, urllib.error.URLError) as error:
        return {"status": "degraded", "url": url, "error": str(error)[:240]}


def _search_arxiv(query, max_results, timeout):
    q = urllib.parse.quote_plus(query)
    url = f"https://export.arxiv.org/api/query?search_query=all:{q}&start=0&max_results={max_results}"
    _, _, xml_text = _http_get(url, timeout=timeout)
    root = ET.fromstring(xml_text)
    ns = {"a": "http://www.w3.org/2005/Atom"}
    items = []
    for entry in root.findall("a:entry", ns)[:max_results]:
        title = re.sub(r"\s+", " ", (entry.findtext("a:title", "", ns) or "")).strip()
        link = (entry.findtext("a:id", "", ns) or "").strip()
        summary = re.sub(r"\s+", " ", (entry.findtext("a:summary", "", ns) or "")).strip()
        if title and link:
            items.append({"title": title[:160], "url": link, "snippet": summary[:260]})
    return items


def _search_wikipedia(query, max_results, timeout):
    lang = "zh" if re.search(r"[\u4e00-\u9fff]", query) else "en"
    q = urllib.parse.quote_plus(query)
    url = f"https://{lang}.wikipedia.org/w/api.php?action=opensearch&search={q}&limit={max_results}&format=json"
    _, _, body = _http_get(url, timeout=timeout)
    data = json.loads(body)
    titles, descs, links = data[1], data[2], data[3]
    return [
        {"title": str(t)[:160], "url": str(u), "snippet": str(d)[:260]}
        for t, d, u in zip(titles, descs, links) if u
    ][:max_results]


def proxy_web_search(query, *, max_results=3, timeout=DEFAULT_TOOL_TIMEOUT, max_chars=MAX_ITEM_CHARS):
    query = str(query or "").strip()[:240]
    if not query:
        return {"status": "degraded", "query": "", "error": "empty query"}
    max_results = max(1, min(int(max_results or 3), 5))
    items = []
    errors = []
    if re.search(r"\b(?:arxiv|paper|preprint|benchmark|theorem)\b|论文|预印本", query, re.I):
        try:
            items.extend(_search_arxiv(query, max_results, min(timeout, 12)))
        except (OSError, ValueError, ET.ParseError, urllib.error.URLError) as error:
            errors.append(f"arxiv: {error}")
    if len(items) < max_results:
        try:
            ddg_url = f"https://html.duckduckgo.com/html/?q={urllib.parse.quote_plus(query)}"
            _, _, html_text = _http_get(ddg_url, timeout=min(timeout, 12))
            parser = _DDGResultParser()
            parser.feed(html_text)
            for item in parser.items:
                if len(items) >= max_results:
                    break
                if not any(existing["url"] == item["url"] for existing in items):
                    items.append(item)
        except (OSError, ValueError, urllib.error.URLError) as error:
            errors.append(f"ddg: {error}")
    if not items:
        try:
            items.extend(_search_wikipedia(query, max_results, min(timeout, 10)))
        except (OSError, ValueError, json.JSONDecodeError, urllib.error.URLError) as error:
            errors.append(f"wiki: {error}")
    if not items:
        return {"status": "degraded", "query": query, "error": "; ".join(errors)[:260] or "no results"}
    lines = []
    for idx, item in enumerate(items[:max_results], 1):
        snippet = item.get("snippet", "")[:240]
        lines.append(f"{idx}. {item['title']} | URL: {item['url']}" + (f"\n   摘要：{snippet}" if snippet else ""))
    summary, was_trunc = truncate_text("\n".join(lines), max_chars)
    return {
        "status": "ok",
        "query": query,
        "urls": [item["url"] for item in items[:max_results]],
        "summary": summary,
        "truncated": was_trunc,
    }


def validate_calc_ast(code):
    """Static AST firewall for offline Python calculations: math/data stdlib only, zero IO/exec/dunder."""
    if not isinstance(code, str) or not code.strip():
        return False, "empty calculation code"
    if len(code) > 4000:
        return False, "calculation code exceeds 4000 chars"
    try:
        tree = ast.parse(code, mode="exec")
    except SyntaxError as error:
        return False, f"syntax error: {error}"
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root_mod = alias.name.split(".")[0]
                if root_mod not in ALLOWED_CALC_IMPORTS:
                    return False, f"forbidden import: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            root_mod = (node.module or "").split(".")[0]
            if node.level or root_mod not in ALLOWED_CALC_IMPORTS:
                return False, f"forbidden import-from: {node.module}"
        elif isinstance(node, ast.Name):
            if node.id in FORBIDDEN_CALC_NAMES or node.id.startswith("__"):
                return False, f"forbidden identifier: {node.id}"
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__"):
                return False, f"forbidden dunder attribute: {node.attr}"
    return True, "ok"


def proxy_python_calc(code, *, purpose="", timeout=10, max_chars=MAX_ITEM_CHARS):
    ok, reason = validate_calc_ast(code)
    if not ok:
        return {"status": "blocked", "purpose": str(purpose or "")[:120], "error": reason}
    safe_timeout = max(2, min(int(timeout or 10), 20))
    runner = (
        "import builtins\n"
        f"_ALLOWED = {sorted(ALLOWED_CALC_IMPORTS)!r}\n"
        "_REAL_IMPORT = builtins.__import__\n"
        "def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):\n"
        "    if level != 0 or name.split('.')[0] not in _ALLOWED:\n"
        "        raise ImportError(f'blocked module: {name}')\n"
        "    return _REAL_IMPORT(name, globals, locals, fromlist, level)\n"
        "_SAFE_BUILTINS = {k: getattr(builtins, k) for k in ("
        "'abs','all','any','bin','bool','dict','divmod','enumerate','filter','float','format',"
        "'frozenset','hex','int','isinstance','len','list','map','max','min','oct','ord','pow',"
        "'print','range','repr','reversed','round','set','slice','sorted','str','sum','tuple','zip',"
        "'Exception','ValueError','ZeroDivisionError','TypeError','ArithmeticError')}\n"
        "_SAFE_BUILTINS['__import__'] = _safe_import\n"
        f"exec(compile({code!r}, '<coagents_calc>', 'exec'), {{'__builtins__': _SAFE_BUILTINS}})\n"
    )
    env = {
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
    }
    if os.name == "nt" and os.getenv("SYSTEMROOT"):
        env["SYSTEMROOT"] = os.getenv("SYSTEMROOT")
    try:
        with tempfile.TemporaryDirectory(prefix="coagents-calc-") as empty_cwd:
            res = run_process_tree(
                [sys.executable, "-I", "-S", "-c", runner],
                cwd=empty_cwd,
                env=env,
                timeout=safe_timeout,
            )
    except subprocess.TimeoutExpired:
        return {"status": "degraded", "purpose": str(purpose or "")[:120],
                "error": f"python_calc timed out after {safe_timeout}s (process tree killed)"}
    except OSError as error:
        return {"status": "degraded", "purpose": str(purpose or "")[:120], "error": str(error)[:200]}
    stdout = res.stdout.decode("utf-8-sig", errors="replace").strip()
    stderr = res.stderr.decode("utf-8-sig", errors="replace").strip()
    if res.returncode != 0:
        return {
            "status": "degraded",
            "purpose": str(purpose or "")[:120],
            "error": (stderr or f"exit code {res.returncode}")[:260],
        }
    summary, was_trunc = truncate_text(stdout or "(无标准输出)", max_chars)
    return {
        "status": "ok",
        "purpose": str(purpose or "")[:120],
        "summary": summary,
        "truncated": was_trunc,
    }


def proxy_skill_lookup(skill_name, *, skills_root=None, max_chars=MAX_ITEM_CHARS):
    from probe_env import DEFAULT_SKILLS, discover_static_skills
    from workspace import distill_skill_card

    target = str(skill_name or "").strip().casefold()
    if not target:
        return {"status": "degraded", "skill": "", "error": "empty skill name"}
    root = Path(skills_root) if skills_root else DEFAULT_SKILLS
    _, candidates, _, _, _ = discover_static_skills([root])
    match = next((item for item in candidates if item["name"].casefold() == target), None)
    if not match:
        return {"status": "blocked", "skill": skill_name,
                "error": f"skill '{skill_name}' is not in the safe read-only methodology allowlist"}
    try:
        name, desc, card_text, truncated = distill_skill_card(match["path"], min(max_chars, 1800))
        summary, was_trunc = truncate_text(card_text, max_chars)
        return {
            "status": "ok",
            "skill": name,
            "description": desc,
            "summary": summary,
            "truncated": truncated or was_trunc,
        }
    except (OSError, ValueError) as error:
        return {"status": "degraded", "skill": skill_name, "error": str(error)[:220]}


def parse_tool_request(text):
    """Extract structured JSON tool requests from a debater reply, or return None."""
    if not isinstance(text, str) or "COAGENTS:TOOL_REQUEST" not in text.upper():
        return None
    match = TOOL_REQUEST_BLOCK.search(text) or TOOL_REQUEST_OPEN_ONLY.search(text)
    if not match:
        return None
    block = match.group(1).strip()
    fenced = re.search(r"```(?:json)?\s*\n(.*?)```", block, re.S | re.I)
    payload_str = fenced.group(1).strip() if fenced else block
    try:
        data = json.loads(payload_str)
    except ValueError:
        return None
    if isinstance(data, list):
        requests = data
    elif isinstance(data, dict) and isinstance(data.get("requests"), list):
        requests = data["requests"]
    else:
        return None
    return [item for item in requests if isinstance(item, dict)]


def execute_tool_requests(
    requests,
    *,
    stage,
    max_calls=DEFAULT_MAX_TOOL_CALLS,
    tool_timeout=DEFAULT_TOOL_TIMEOUT,
    allowed_stage2_urls=None,
    skills_root=None,
):
    """Execute debater-requested tools centrally with stage policy, hard caps, and truncation."""
    max_calls = max(1, min(int(max_calls or DEFAULT_MAX_TOOL_CALLS), HARD_MAX_TOOL_CALLS))
    tool_timeout = max(5, min(int(tool_timeout or DEFAULT_TOOL_TIMEOUT), HARD_MAX_TOOL_TIMEOUT))
    allowed_stage2_urls = {u.casefold() for u in (allowed_stage2_urls or [])}
    deadline = time.monotonic() + TOTAL_PROXY_BUDGET_SECONDS

    receipts = []
    search_idx = 0
    calc_idx = 0
    skill_idx = 0
    degraded_count = 0

    for raw in requests[:max_calls]:
        if time.monotonic() >= deadline:
            degraded_count += 1
            receipts.append({
                "id": f"E{len(receipts)+1:02d}",
                "type": str(raw.get("type", "unknown")),
                "status": "degraded",
                "error": "total proxy research time budget exceeded",
            })
            break
        kind = str(raw.get("type", "")).strip().lower()
        if kind == "web_search":
            search_idx += 1
            rid = f"S{search_idx:02d}"
            if stage == 2:
                degraded_count += 1
                receipts.append({
                    "id": rid, "type": kind, "status": "blocked",
                    "error": "stage 2 blind review disables outbound web_search to prevent opponent draft leakage",
                })
                continue
            res = proxy_web_search(
                raw.get("query", ""),
                max_results=raw.get("max_results", 3),
                timeout=tool_timeout,
            )
            if res["status"] != "ok":
                degraded_count += 1
            receipts.append({"id": rid, "type": kind, **res})
        elif kind == "web_fetch":
            search_idx += 1
            rid = f"S{search_idx:02d}"
            url = str(raw.get("url", "")).strip()
            if stage == 2 and url.casefold() not in allowed_stage2_urls:
                degraded_count += 1
                receipts.append({
                    "id": rid, "type": kind, "status": "blocked", "url": url,
                    "error": "stage 2 blind review only allows fetching public URLs already cited in the proposal",
                })
                continue
            res = proxy_web_fetch(url, timeout=tool_timeout)
            if res["status"] != "ok":
                degraded_count += 1
            receipts.append({"id": rid, "type": kind, **res})
        elif kind == "python_calc":
            calc_idx += 1
            rid = f"T{calc_idx:02d}"
            res = proxy_python_calc(
                raw.get("code", ""),
                purpose=raw.get("purpose", ""),
                timeout=min(tool_timeout, 15),
            )
            if res["status"] != "ok":
                degraded_count += 1
            receipts.append({"id": rid, "type": kind, **res})
        elif kind == "skill_lookup":
            skill_idx += 1
            rid = f"K{skill_idx:02d}"
            if stage == 2:
                degraded_count += 1
                receipts.append({
                    "id": rid, "type": kind, "status": "blocked",
                    "error": "stage 2 blind review does not inject skill cards",
                })
                continue
            res = proxy_skill_lookup(raw.get("skill", ""), skills_root=skills_root)
            if res["status"] != "ok":
                degraded_count += 1
            receipts.append({"id": rid, "type": kind, **res})
        else:
            degraded_count += 1
            receipts.append({
                "id": f"E{len(receipts)+1:02d}",
                "type": kind or "unknown",
                "status": "blocked",
                "error": f"unsupported tool request type: {kind}",
            })

    if len(requests) > max_calls:
        receipts.append({
            "id": "CAP",
            "type": "notice",
            "status": "truncated",
            "error": f"exceeded max_tool_calls ({max_calls}); remaining {len(requests) - max_calls} request(s) ignored",
        })
    return receipts, degraded_count


def format_private_dossier(receipts, *, max_total_chars=MAX_DOSSIER_CHARS):
    """Format seat-private tool results into a compact, hard-capped Markdown dossier."""
    lines = [
        "以下为你本席私密自主取证/验算结果（仅你本席可见，已做硬长度裁剪）。",
        "引用自主联网结果须在同一行标注 `[自主检索:S0X]` 并附精确 URL；引用离线验算结果须在同一行标注 `[工具验算:T0X]` 并附简要数值摘要。",
        "严禁编造下列清单中不存在的编号或未查证 URL。",
        "",
    ]
    for item in receipts:
        rid = item["id"]
        kind = item["type"]
        status = item["status"]
        if status == "ok":
            if kind in {"web_search", "web_fetch"}:
                badge = f"[自主检索:{rid}]"
                header = f"### {badge} ({kind})"
                if item.get("query"):
                    header += f" 检索词：{item['query']}"
                elif item.get("url"):
                    header += f" URL：{item['url']}"
                lines.append(header)
                if item.get("title"):
                    lines.append(f"标题：{item['title']}")
                lines.append(item.get("summary", ""))
            elif kind == "python_calc":
                badge = f"[工具验算:{rid}]"
                lines.append(f"### {badge} 离线 Python 验算" + (f"（{item['purpose']}）" if item.get("purpose") else ""))
                lines.append(f"```text\n{item.get('summary', '')}\n```")
            elif kind == "skill_lookup":
                lines.append(f"### [{rid}] 安全只读 Skill 卡片：{item.get('skill', '')}")
                lines.append(item.get("summary", ""))
        else:
            lines.append(f"### [{rid}] ({kind}) 状态：{status} — {item.get('error', 'failed')}")
        lines.append("")
    dossier, _ = truncate_text("\n".join(lines), max_total_chars)
    return dossier
