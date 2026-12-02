"""Save a subagent's reports, verbatim, from its JSONL transcript (WORKFLOW_PLAN S1)."""

import json
import sys
from pathlib import Path

SEPARATOR = "\n\n---\n\n"


def reports(transcript: str) -> list[str]:
    """Every SubagentHandback message in the transcript, in order: the review, then each reply."""
    found = []
    for line in transcript.splitlines():
        if not line.strip():
            continue
        entry = json.loads(line)
        if entry.get("type") != "assistant":
            continue
        for part in entry["message"]["content"]:
            if part.get("type") == "tool_use" and part.get("name") == "SubagentHandback":
                found.append(part["input"]["message"])
    return found


def main(argv: list[str]) -> int:
    """Exit 1, writing nothing, if the output exists or the transcript holds no report."""
    transcript, out = (Path(arg) for arg in argv)
    found = reports(transcript.read_text(encoding="utf-8"))
    if not found:
        # The transcript format is undocumented; refuse rather than guess (S1).
        print(f"no SubagentHandback in {transcript}", file=sys.stderr)
        return 1
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        with out.open("x", encoding="utf-8") as file:
            file.write(SEPARATOR.join(found) + "\n")
    except FileExistsError:
        print(f"{out} exists; pick the next free name", file=sys.stderr)
        return 1
    print(f"{out}: {len(found)} report(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
