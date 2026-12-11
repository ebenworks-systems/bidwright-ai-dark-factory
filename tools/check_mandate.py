#!/usr/bin/env python3
"""Check that seat mandates stay generic.

A mandate is the standing instruction for one seat. It must still make sense for a team
building something completely different, so it holds no task detail. This checker reads each
file and reports:

  - a missing required section (the four headings below, written exactly)
  - an endpoint path, such as a route with a version segment or a placeholder in braces
  - an HTTP status code, or a number next to the word error
  - a field name written as code (text between backticks)
  - a superlative: a word that compares something against everything else

It uses only the standard library and calls no model. Exit code 0 means no findings, 1 means
at least one finding, 2 means a file could not be read.

Usage: python3 tools/check_mandate.py mandates/planner.md mandates/builder.md ...
"""
import re
import sys

REQUIRED = ["## Owns", "## Picks up work", "## Passes work on", "## Says no when"]

PATH = re.compile(r"(?<![\w.])/[A-Za-z0-9_{}\-.:]+(?:/[A-Za-z0-9_{}\-.:]+)+")
STATUS = re.compile(r"\bHTTP\s?[45]\d\d\b|\b[45]\d\d\s+error\b|\berror\s+[45]\d\d\b|\bstatus\s+(?:code\s+)?[1-5]\d\d\b", re.I)
CODE = re.compile(r"`[^`\n]+`")
SUPERLATIVES = (
    "best", "worst", "fastest", "slowest", "most", "least", "perfect", "ultimate", "flawless",
    "always", "never", "only", "every", "everything", "everyone", "unbeatable", "greatest",
    "biggest", "smallest", "cheapest", "simplest", "strongest", "unmatched", "optimal",
)
SUPER = re.compile(r"\b(" + "|".join(SUPERLATIVES) + r")\b", re.I)


def check(path):
    findings = []
    try:
        text = open(path, encoding="utf-8").read()
    except OSError as err:
        print(f"{path}: cannot read ({err})")
        return None
    lines = text.splitlines()
    headings = {line.strip() for line in lines}
    for needed in REQUIRED:
        if needed not in headings:
            findings.append((path, 0, "missing section", needed))
    for number, line in enumerate(lines, start=1):
        for match in PATH.finditer(line):
            findings.append((path, number, "endpoint path", match.group(0)))
        for match in STATUS.finditer(line):
            findings.append((path, number, "status code", match.group(0)))
        for match in CODE.finditer(line):
            findings.append((path, number, "field name in code", match.group(0)))
        for match in SUPER.finditer(line):
            findings.append((path, number, "superlative", match.group(0)))
    return findings


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    total = 0
    unreadable = False
    for path in argv:
        found = check(path)
        if found is None:
            unreadable = True
            continue
        for file, number, kind, text in found:
            print(f"{file}:{number}: {kind}: {text}")
        total += len(found)
    print(f"checked {len(argv)} files, {total} findings")
    if unreadable:
        return 2
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
