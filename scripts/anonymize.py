"""Prepare Judge-mediated blind artifacts and restore identities at stage 5."""
import argparse
import hashlib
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("init-map", "proposal", "review", "restore"):
        commands.add_parser(name).add_argument("debate")
    commands.choices["init-map"].add_argument("--identity", action="append", default=[])
    commands.choices["init-map"].add_argument("--role-label", action="append", default=[])
    for name in ("proposal", "review"):
        commands.choices[name].add_argument("participant")
        commands.choices[name].add_argument("source")
        commands.choices[name].add_argument("--sanitized-source")
    commands.choices["review"].add_argument("--target", required=True)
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
            return transform(root, state, args, mapping)
    except (OSError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

