"""Check export coverage and render the release-only, fixed-column summary."""
import json
import unicodedata

import reconcile

RULE = "==================="
EXPORT_KIND = {"definition": "def", "inductive": "inductive", "opaque": "opaque"}


def targets(inventory):
    expected = {name: "thm" for name in inventory.proofs}
    for entry in inventory.paper.values():
        if entry["kind"] == "Algorithm":
            for name in inventory.algorithm(entry):
                expected[name] = EXPORT_KIND[inventory.other[name]["kind"]]
    return expected


def check_export(path, expected):
    """Require an actual declaration of the right kind, not just a name or reference."""
    pending = dict(expected)
    prefixes = {0: ()}
    components = {tuple(n.split(".")): n for n in expected}
    with path.open("rb") as stream:
        for line in stream:
            # Lean 4.36 emits one JSON record per line. Skip expression and level records.
            if b'"ie":' in line or b'"il":' in line:
                continue
            record = json.loads(line)
            if "in" in record and "str" in record:
                part = record["str"]
                prefix = prefixes.get(part["pre"])
                if prefix is not None and (prefix or part["str"] == "MyPaper"):
                    prefixes[record["in"]] = prefix + (part["str"],)
                continue
            for kind in ("thm", "def", "opaque", "inductive"):
                if kind not in record:
                    continue
                decls = record[kind]["types"] if kind == "inductive" else [record[kind]]
                for decl in decls:
                    name = components.get(prefixes.get(decl["name"]))
                    if name is None:
                        continue
                    if pending.pop(name, None) != kind:
                        raise ValueError(f"Unexpected or duplicate exported declaration: {name} ({kind})")
    if pending:
        raise ValueError("Missing from proof export: " + ", ".join(pending))


def width(text):
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1
               for c in text if not unicodedata.combining(c))


def render(inventory):
    rows = [("Statement", "Lean source", "Lean declaration", "Status", "Axioms")]
    listed = set()

    def add(title, names, records, status):
        files = dict.fromkeys(reconcile.module_path(records[n]["module"]) for n in names)
        axioms = {a for n in names for a in records[n]["axioms"]}
        rows.append((title, ", ".join(files), ", ".join(names), status,
                     ", ".join(sorted(axioms)) or "none"))

    for entry in inventory.paper.values():
        kind = entry["kind"]
        if kind not in reconcile.PAPER_TARGETS:
            continue
        # No TeX labels, source paths or free-form heading text in the supplement.
        title = entry["number"] if reconcile.numbered(entry) else kind + " (?)"
        if not entry["lean"]:
            rows.append((title, "-", "-", "UNVERIFIED", "-"))
        elif kind == "Algorithm":
            add(title, inventory.algorithm(entry), inventory.other, "CHECKED")
        else:
            for name in entry["lean"]:
                if name in inventory.proofs:
                    add(title, [name], inventory.proofs, "PASS")
                    listed.add(name)
    for name in inventory.proofs:
        if name not in listed:
            add("Lean only", [name], inventory.proofs, "PASS")

    widths = [max(map(width, col)) for col in zip(*rows)]
    lines = ["Verification Summary", RULE]
    for row in rows:
        lines.append("".join(s + " " * (w - width(s) + 2)
                             for s, w in zip(row[:-1], widths)) + row[-1])
    return "\n".join([*lines, RULE, ""])
