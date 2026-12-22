"""Prepare Judge-mediated blind artifacts and restore identities at stage 5."""
import argparse
import getpass
import hashlib
import json
import os
import random
import re
import sys

# Imported helpers must not create __pycache__ in the installed Skill.
sys.dont_write_bytecode = True
from workspace import (debate_root, emit, inside, inspect_artifact, judge_lock,
                       publish, publish_json, read_json, require)


def letters(number):
    result = ""
    while number:
        number, digit = divmod(number - 1, 26)
        result = chr(ord("A") + digit) + result
    return result


def create_map(root, state, args):
    require(state["stage"] in {1, 2} and not state["closed"],
            "create the map after confirmation and before first review")
    participants = state["config"]["participants"]
    entries = {}
    for participant in participants:
        require(not re.fullmatch(r"(?:Proposal_[A-Z]+|Review_\d+)", participant, re.I),
                "participant identifier cannot be a reserved alias")
        entries[participant] = {"identity": participant, "role_labels": []}
    seen = set()
    for value in args.identity:
        participant, sep, name = value.partition("=")
        require(sep and participant in entries and name.strip() and participant not in seen,
                "expected one PARTICIPANT=REAL AGENT NAME per participant")
        entries[participant]["identity"] = name.strip()
        seen.add(participant)
    for value in args.role_label:
        participant, sep, label = value.partition("=")
        require(sep and participant in entries and label.strip(),
                "expected PARTICIPANT=ROLE LABEL")
        entries[participant]["role_labels"].append(label.strip())
    order = list(participants)
    random.SystemRandom().shuffle(order)
    proposals = {f"Proposal_{letters(index)}": participant
                 for index, participant in enumerate(order, 1)}
    private = inside(root, "private")
    private.mkdir(exist_ok=True)
    publish_json(inside(root, "private/identity_map.json"), {
        "schema": 2, "participants": entries, "proposals": proposals,
    })
    emit({"created": True, "participants": len(participants)})


def strip_metadata(text):
    rows = text.lstrip("\ufeff\r\n").splitlines(keepends=True)
    if rows and rows[0].strip() == "---":
        for index, row in enumerate(rows[1:], 1):
            if row.strip() in {"---", "..."}:
                rows = rows[index + 1:]
                break
        else:
            raise ValueError("unclosed top metadata block")
    cleaned = "".join(rows).strip()
    require(bool(cleaned), "blind artifact would be empty")
    return cleaned + "\n"


def find_leaks(body, mapping):
    reserved = {alias.casefold() for alias in mapping["proposals"]}
    terms = {}
    for participant, details in mapping["participants"].items():
        for label in (participant, details["identity"], *details["role_labels"]):
            folded = label.casefold()
            require(folded not in reserved and not re.fullmatch(r"(?:proposal_[a-z]+|review_\d+)", folded),
                    "private identities or labels conflict with aliases")
            terms[folded] = label
    leaks = []
    for folded, original in sorted(terms.items()):
        token = re.escape(folded)
        if folded[0].isascii() and folded[0].isalnum():
            token = r"(?<![a-z0-9_])" + token
        if folded[-1].isascii() and folded[-1].isalnum():
            token += r"(?![a-z0-9_])"
        lines = [index
                 for index, line in enumerate(body.splitlines(), 1)
                 if re.search(token, line.casefold())]
        if lines:
            leaks.append({"term": original, "body_lines": lines})
    return leaks


def alias_for(mapping, kind, participant):
    for alias, key in mapping[kind].items():
        if participant == key:
            return alias
    raise ValueError("unknown participant")


def transform(root, state, args, mapping):
    stage = 2 if args.command == "proposal" else 3
    require(state["stage"] == stage and not state["closed"],
            f"{args.command} is only available at stage {stage}")
    require(args.participant not in state["excluded"], "participant was excluded")
    round_dir = f"round_{state['round']:02d}"
    source = inside(root, args.source)
    kind = "report" if stage == 2 else "review"
    record = inspect_artifact(root, state, args.source, kind)
    labels = {label for label, entry in state["paths"].items()
              if entry["path"] == record["path"] and entry["sha256"] == record["sha256"]}
    expected_stage = (1 if state["round"] == 1 else 3) if stage == 2 else 2
    expected_round = state["round"] - 1 if stage == 2 else state["round"]
    require(any(task["participant"] == args.participant and task["status"] == "completed"
                and (task["stage"], task["round"]) == (expected_stage, expected_round)
                and (stage == 2 or task.get("target") == args.target)
                and labels.intersection(task["paths"]) for task in state["tasks"].values()),
            "source must be a recorded artifact of the matching completed task")
    if stage == 2:
        require(source.is_relative_to(root / ("round_00/raw_reports" if state["round"] == 1
                                             else f"round_{expected_round:02d}/revisions")),
                "expected a source report or latest completed revision")
        alias = alias_for(mapping, "proposals", args.participant)
        output = inside(root, f"{round_dir}/proposals/{alias}.md")
    else:
        require(args.target != args.participant and args.target not in state["excluded"],
                "self-review or excluded target")
        author = alias_for(mapping, "proposals", args.target)
        alias = next((key for key, entry in state["review_assignments"].items()
                      if entry["round"] == state["round"] and entry["reviewer"] == args.participant
                      and entry["author"] == args.target), None)
        require(alias, "no assignment alias for this completed review")
        output = inside(root, f"{round_dir}/reviews_blind/{author}/{alias}.md")
    data = source.read_bytes()
    require(hashlib.sha256(data).hexdigest() == record["sha256"],
            "original changed while preparing blind artifact")
    if args.sanitized_source:
        correction = inspect_artifact(root, state, args.sanitized_source, "generic")
        corrected = inside(root, correction["path"])
        require(corrected.is_relative_to(root / round_dir / "redaction_inputs")
                and any(item["path"] == correction["path"]
                        and item["sha256"] == correction["sha256"] for item in state["paths"].values()),
                "register a new Judge-edited artifact under this round's redaction_inputs")
        data = corrected.read_bytes()
        require(hashlib.sha256(data).hexdigest() == correction["sha256"],
                "correction changed while preparing blind artifact")
    body = strip_metadata(data.decode("utf-8-sig"))
    leaks = find_leaks(body, mapping)
    if leaks:
        emit({"published": False, "warnings": leaks})
        return 2
    output.parent.mkdir(parents=True, exist_ok=True)
    publish(output, body.encode("utf-8"))
    emit({"published": True, "alias": alias, "path": output.relative_to(root).as_posix()})


def sanitize_empirical_text(text, mapping=None, *, root=None, extra_terms=None):
    """Strip host paths, usernames, git branch/author headers, routes, and model/seat names."""
    out = str(text or "")
    # Strip Windows drive paths & UNC paths (keep bare filename hints where safe)
    out = re.sub(r"[A-Za-z]:\\(?:[^\s\"'`<>|()\[\]{},;]+)", "<ANON_PATH>", out)
    out = re.sub(r"[A-Za-z]:/(?:[^\s\"'`<>|()\[\]{},;]+)", "<ANON_PATH>", out)
    # Strip POSIX home / tmp sandbox paths
    out = re.sub(r"/(?:Users|home)/[^\s\"'`<>|()\[\]{},;]+", "<ANON_PATH>", out)
    out = re.sub(r"/tmp/coagents-exp-[A-Za-z0-9_-]+(?:/[^\s\"'`<>|()\[\]{},;]*)?", "<SANDBOX>", out)
    out = re.sub(r"coagents-exp-[A-Za-z0-9_-]+", "<SANDBOX>", out)
    # Strip internal route IDs and debate dir slug
    out = re.sub(r"\bjob_[0-9a-f]{8,}\b", "<ANON_JOB>", out, flags=re.I)
    out = re.sub(r"round_\d{2}/(?:exp_submissions|exp_runs|raw_reports|l2_[a-z_]+)/[^\s\"'`<>|()\[\]{},;]+", "<ANON_ARTIFACT>", out)
    if root is not None:
        out = out.replace(str(root), "<DEBATE_ROOT>")
        out = out.replace(root.name, "<DEBATE_SLUG>")
    # Strip git branch / author metadata lines
    out = re.sub(r"(?im)^((?:author|committer|signed-off-by)\s*:\s*).*$", r"\1<ANON_USER>", out)
    out = re.sub(r"(?im)^(on branch\s+)\S+", r"\1<ANON_BRANCH>", out)
    out = re.sub(r"(?i)(--branch[= ]|refs/heads/)[A-Za-z0-9._/-]+", r"\1<ANON_BRANCH>", out)
    # Strip OS username tokens
    usernames = {getpass.getuser(), os.getenv("USERNAME") or "", os.getenv("USER") or ""}
    for uname in sorted((u for u in usernames if len(u) >= 3), key=len, reverse=True):
        out = re.sub(r"(?<![A-Za-z0-9_])" + re.escape(uname) + r"(?![A-Za-z0-9_])", "<USER>", out, flags=re.I)
    # Strip private identities / participant IDs / role labels from identity_map
    terms = set(extra_terms or ())
    if mapping:
        for participant, details in (mapping.get("participants") or {}).items():
            terms.add(participant)
            if details.get("identity"):
                terms.add(details["identity"])
            terms.update(details.get("role_labels") or [])
    for term in sorted((t for t in terms if t and len(t) >= 2), key=len, reverse=True):
        if re.fullmatch(r"(?:proposal_[a-z]+|review_\d+)", term, re.I):
            continue
        pat = re.escape(term)
        if term[0].isascii() and term[0].isalnum():
            pat = r"(?<![A-Za-z0-9_])" + pat
        if term[-1].isascii() and term[-1].isalnum():
            pat += r"(?![A-Za-z0-9_])"
        out = re.sub(pat, "<ANON_MODEL>", out, flags=re.I)
    return out


def build_exp_blind_bundle(root, state, author_participant, *, round_num, stage2_round=None, mapping=None):
    """Package anonymized code/diff + immutable raw receipt & resource usage for Stage 2 blind review."""
    map_path = inside(root, "private/identity_map.json")
    if mapping is None:
        if not map_path.is_file():
            return ""
        mapping = read_json(map_path)
    alias = alias_for(mapping, "proposals", author_participant)
    recs = [
        r for r in (state.get("exp_receipts") or {}).values()
        if r.get("participant") == author_participant
        and r.get("round") == round_num
        and r.get("receipt_id", "").startswith(("R", "F"))
    ]
    if not recs:
        return ""
    recs.sort(key=lambda r: r.get("finished_at", ""))
    rec = recs[-1]
    src_rec = rec
    if rec.get("status") == "reused" and rec.get("reused_from"):
        src_rec = (state.get("exp_receipts") or {}).get(rec["reused_from"], rec)

    # Locate submitted code/patch
    code_text = ""
    code_mode = src_rec.get("mode", "script")
    job_key = src_rec.get("job_key", "")
    sub_dir = root / f"round_{src_rec.get('round', round_num):02d}/exp_submissions/{job_key}"
    if sub_dir.is_dir():
        for cand in sorted(sub_dir.iterdir()):
            if cand.is_file() and cand.name != "exp_manifest.json":
                code_text = cand.read_text(encoding="utf-8-sig", errors="replace")
                break
    # Collect CLI/model names from state config so none leak in code/logs
    extra_terms = []
    for seat, bind in (state.get("config", {}).get("l2") or {}).items():
        extra_terms.extend([bind.get("cli", ""), bind.get("model", "")])
    for disp in (state.get("config", {}).get("display") or {}).values():
        extra_terms.append(disp)

    blind_receipt = {
        "proposal": alias,
        "receipt_id": rec.get("receipt_id"),
        "status": rec.get("status"),
        "reused_from": rec.get("reused_from"),
        "mode": code_mode,
        "exit_code": rec.get("exit_code"),
        "eval_status": rec.get("eval_status"),
        "eval_metrics": rec.get("eval_metrics") or {},
        "locked_hash_ok": bool(rec.get("locked_hash_ok")),
        "wall_clock_s": rec.get("wall_clock_s"),
        "peak_ram_mb": rec.get("peak_ram_mb"),
        "peak_vram_mb": rec.get("peak_vram_mb"),
        "gpu_count": len(rec.get("assigned_gpus") or []),
        "gpu_degraded_to_cpu": bool(rec.get("gpu_degraded_to_cpu")),
        "gpu_hours": rec.get("gpu_hours"),
        "code_sha256": src_rec.get("code_sha256", ""),
        "receipt_sha256": rec.get("receipt_sha256", ""),
        "error_summary": sanitize_empirical_text(rec.get("error_summary", ""), mapping, root=root, extra_terms=extra_terms),
    }

    stdout_excerpt = ""
    if src_rec.get("stdout_log"):
        p = root / src_rec["stdout_log"]
        if p.is_file():
            raw = p.read_text(encoding="utf-8-sig", errors="replace")
            stdout_excerpt = sanitize_empirical_text(raw[-2000:], mapping, root=root, extra_terms=extra_terms)
    stderr_excerpt = ""
    if src_rec.get("stderr_log") and rec.get("status") not in {"completed", "reused"}:
        p = root / src_rec["stderr_log"]
        if p.is_file():
            raw = p.read_text(encoding="utf-8-sig", errors="replace")
            stderr_excerpt = sanitize_empirical_text(raw[-1500:], mapping, root=root, extra_terms=extra_terms)

    clean_code = sanitize_empirical_text(code_text, mapping, root=root, extra_terms=extra_terms)
    fence = "diff" if code_mode == "patch" else "python"
    lines = [
        f"### 匿名实证审计包（{alias} · 回执 `{blind_receipt['receipt_id']}`）",
        f"- **运行状态**：`{blind_receipt['status']}` ｜ 退出码：`{blind_receipt['exit_code']}` ｜ 锁定评测哈希：`{'通过' if blind_receipt['locked_hash_ok'] else '异常'}`",
        f"- **资源消耗**：墙钟 `{blind_receipt['wall_clock_s']}s` ｜ 峰值内存 `{blind_receipt['peak_ram_mb']} MB` ｜ 峰值显存 `{blind_receipt['peak_vram_mb']} MB` ｜ GPU 数 `{blind_receipt['gpu_count']}` ｜ `GPU-hours` `{blind_receipt['gpu_hours']}`",
        f"- **不可篡改官方指标**：`{json.dumps(blind_receipt['eval_metrics'], ensure_ascii=False)}`",
        f"- **SHA-256 哈希**：代码 `{str(blind_receipt['code_sha256'])[:16]}` ｜ 回执 `{str(blind_receipt['receipt_sha256'])[:16]}`",
    ]
    if blind_receipt["error_summary"]:
        lines.append(f"- **错误/终止摘要**：{blind_receipt['error_summary']}")
    if clean_code.strip():
        lines.append(f"\n#### 匿名提交代码（{'统一补丁' if code_mode == 'patch' else '独立脚本'}）\n```{fence}\n{clean_code.strip()[:18000]}\n```")
    if stdout_excerpt.strip():
        lines.append(f"\n#### 原始标准输出摘要（已脱敏）\n```text\n{stdout_excerpt.strip()}\n```")
    if stderr_excerpt.strip():
        lines.append(f"\n#### 原始标准错误摘要（已脱敏）\n```text\n{stderr_excerpt.strip()}\n```")
    bundle_md = "\n".join(lines).strip() + "\n"
    leaks = find_leaks(bundle_md, mapping)
    require(not leaks, f"anonymous exp bundle contains identity leak: {leaks}")

    out_round = stage2_round if stage2_round is not None else max(1, round_num + 1)
    out_dir = inside(root, f"round_{out_round:02d}/exp_blind/{alias}")
    out_dir.mkdir(parents=True, exist_ok=True)
    publish(out_dir / "bundle.md", bundle_md.encode("utf-8"), replace=True)
    publish_json(out_dir / "receipt_blind.json", blind_receipt, replace=True)
    return bundle_md


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("init-map", "proposal", "review", "restore", "exp-bundle"):
        commands.add_parser(name).add_argument("debate")
    commands.choices["init-map"].add_argument("--identity", action="append", default=[])
    commands.choices["init-map"].add_argument("--role-label", action="append", default=[])
    for name in ("proposal", "review"):
        commands.choices[name].add_argument("participant")
        commands.choices[name].add_argument("source")
        commands.choices[name].add_argument("--sanitized-source")
    commands.choices["review"].add_argument("--target", required=True)
    commands.choices["exp-bundle"].add_argument("participant")
    commands.choices["exp-bundle"].add_argument("--round", type=int, default=0, dest="exp_round")
    commands.choices["exp-bundle"].add_argument("--stage2-round", type=int, default=None)
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    try:
        root = debate_root(args.debate)
        with judge_lock(root):
            state = read_json(inside(root, "state.json"))
            if args.command == "init-map":
                return create_map(root, state, args)
            mapping = read_json(inside(root, "private/identity_map.json"))
            if args.command == "restore":
                require(state["stage"] == 5 and not state["closed"],
                        "restore is only available before closing stage 5")
                emit({**mapping, "reviews": state["review_assignments"]})
                return 0
            if args.command == "exp-bundle":
                md = build_exp_blind_bundle(
                    root, state, args.participant,
                    round_num=args.exp_round, stage2_round=args.stage2_round, mapping=mapping,
                )
                emit({"published": bool(md), "participant": args.participant, "chars": len(md)})
                return 0 if md else 2
            return transform(root, state, args, mapping)
    except (OSError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

