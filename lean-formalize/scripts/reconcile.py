"""Compare a compiled MyPaper library to the paper and its generated audit files.

Called by verify.py for sync, check and the isolated release build.
"""
from collections import defaultdict
from pathlib import Path
from typing import NamedTuple
import json
import os
import re
import subprocess
import tempfile

import prepare

HERE = Path(__file__).resolve().parent
IDENT = r"[^\W\d][\w']*"
NAME = rf"MyPaper(?:\.{IDENT})+"
SOURCE = rf"MyPaper/(?:{IDENT}/)*{IDENT}\.lean"
ALLOWED = {"propext", "Classical.choice", "Quot.sound"}
CLAIMS = {"Theorem", "Lemma", "Corollary", "Proposition", "Claim", "Fact", "Observation", "Property"}
PAPER_TARGETS = CLAIMS | {"Algorithm"}
ALGORITHM_KINDS = {"definition", "inductive", "opaque"}
MARK = "lean-formalize:generated"
START, END = f"<!-- {MARK} begin -->", f"<!-- {MARK} end -->"


class Inventory(NamedTuple):
    proofs: dict
    other: dict
    paper: dict

    def algorithm(self, entry):
        return [n for n in entry["lean"] if n in self.other and self.other[n]["kind"] in ALGORITHM_KINDS]


def unique(pairs):
    obj = {}
    for k, v in pairs:
        if k in obj:
            raise ValueError(f"Duplicate JSON key: {k}")
        obj[k] = v
    return obj


def read(path):
    if path.is_symlink() or path.resolve() != path:
        raise ValueError(f"Indirect file: {path}")
    return path.read_text(encoding="utf-8")


def load(path):
    return json.loads(read(path), object_pairs_hook=unique)


def differences(title, expected, actual):
    missing, extra = set(expected) - set(actual), set(actual) - set(expected)
    if missing or extra:
        raise ValueError(f"{title}: missing {sorted(missing)}, extra {sorted(extra)}")


def sources(root):
    paths = []
    if (root / "MyPaper").is_symlink():
        raise ValueError("Indirect MyPaper directory")
    for f in sorted((root / "MyPaper").rglob("*")):
        if f.is_symlink():
            raise ValueError(f"Indirect module path: {f}")
        if f.suffix == ".lean":
            rel = f.relative_to(root).as_posix()
            if not f.is_file() or not re.fullmatch(SOURCE, rel):
                raise ValueError(f"Unsupported module path: {rel}")
            paths.append(rel)
    read(root / "MyPaper.lean")
    return paths


def module_path(m):
    return m.replace(".", "/") + ".lean"


def inspect(build):
    proc = subprocess.run(["lake", "env", "lean", "--stdin"], cwd=build,
                          input=read(HERE / "inspect.lean"), text=True, stdout=subprocess.PIPE)
    if proc.returncode:
        raise ValueError(f"inspect.lean failed\n{proc.stdout}")
    tag = "LEAN_FORMALIZE_JSON "
    data = [json.loads(line[len(tag):]) for line in proc.stdout.splitlines() if line.startswith(tag)]
    if len(data) != 1:
        raise ValueError("Expected one Lean inspection result")
    info = data[0]
    modules = [module_path(m) for m in info["modules"]]
    differences("Modules reachable from MyPaper.lean", sources(build) + ["MyPaper.lean"], modules)
    text = {p: read(build / p).splitlines() for p in modules}
    rows = sorted(info["rows"], key=lambda r: (modules.index(module_path(r["module"])),
                                                r["line"], r["column"], r["name"]))
    explicit, known = {}, {}
    for row in rows:
        name, line = row["name"], row["line"]
        path = module_path(row["module"])
        if row["kind"] == "axiom":
            raise ValueError(f"Local axiom: {name}")
        if row["kind"] != "theorem":
            if line and not row["private"] and row["kind"] != "generated":
                known[name] = row
            continue
        if not line:
            # Compiler-generated proof terms, never standalone audit targets.
            if row["internal"] or re.search(r"\.(inj|injEq|sizeOf_spec|eq_\d+|congr_simp|eq_def)$", name):
                continue
            raise ValueError(f"Unclassified theorem without a source location: {name}")
        if row["private"] or not re.fullmatch(NAME, name):
            raise ValueError(f"Cannot audit {name} by its public name at {path}:{line}")
        prefix = "\n".join(text[path][max(0, line-4):line-1] +
                           [text[path][line-1][:row["column"]]])
        if not re.search(r"\b(?:theorem|lemma)\s*$", prefix):
            raise ValueError(f"Unclassified theorem at {path}:{line}: {name}")
        unexpected = set(row["axioms"]) - ALLOWED
        if unexpected:
            raise ValueError(f"Unexpected axioms in {name}: {sorted(unexpected)}")
        if name in explicit:
            raise ValueError(f"Duplicate theorem: {name}")
        explicit[name] = row
    if not explicit:
        raise ValueError("No hand-written theorems found")
    return [m for m in modules if m != "MyPaper.lean"], explicit, known


def graph(rows):
    # Only literal references between named theorem bodies count as direct edges.
    edges = {n: sorted(set(row["refs"]) & rows.keys()) for n, row in rows.items()}
    reverse = defaultdict(list)
    for n, deps in edges.items():
        for dep in deps:
            reverse[dep].append(n)

    def closure(node, adj):
        seen, stack = set(), list(adj[node])
        while stack:
            item = stack.pop()
            if item not in seen:
                seen.add(item)
                stack.extend(adj[item])
        return sorted(seen - {node})

    result = {}
    for n, row in rows.items():
        result[n] = dict(file=module_path(row["module"]), line=row["line"],
                         signature=row["signature"], axioms=sorted(row["axioms"]),
                         direct=edges[n], transitive=closure(n, edges),
                         used_by=sorted(reverse[n]), affected=closure(n, reverse),
                         type_refs=sorted(row["typeRefs"]))
    return result


def paper_data(root, tex, aux, snapshot, refresh=False):
    main = snapshot["main_tex"]
    if not tex and Path(main).name != main:
        raise ValueError("Specify the paper entry with --tex")
    entry = (tex or root.parent / main).expanduser().resolve()
    if not entry.is_file():
        raise ValueError(f"Could not locate {entry}. Use --tex /path/to/main.tex")
    fresh = prepare.scan(entry)
    if fresh["missing_inputs"]:
        raise ValueError(f'Unresolved TeX inputs: {fresh["missing_inputs"]}')
    delta = prepare.changes(snapshot, fresh)
    if delta:
        print("Changed, added or removed:", ", ".join(delta), flush=True)
        if not refresh:
            raise ValueError("TeX sources differ from tex_map.json. Review the paper and Lean "
                             "declarations before using --refresh.")
    # Read existing auxiliary files as data only. Do not expand TeX commands.
    # Normalize relative paths such as ../main.aux before checking for indirect files.
    path = Path(os.path.abspath(aux.expanduser())) if aux else entry.with_suffix(".aux")
    numbers = {}
    if path.is_file() or aux:
        latest = max((entry.parent / f).stat().st_mtime_ns for f in fresh["sha256"])
        if path.stat().st_mtime_ns < latest:
            if aux:
                raise ValueError(f"Stale auxiliary file: {path}")
            print("Ignoring older .aux. Using simulated counters.")
        else:
            for key, value in re.findall(r"(?m)^\s*\\newlabel\s*\{([^{}]+)\}\s*\{\{([^{}]+)\}", read(path)):
                if not re.fullmatch(r"[0-9A-Za-z]+(?:[.-][0-9A-Za-z]+)*", value):
                    continue
                if key in numbers and numbers[key] != value:
                    raise ValueError(f"Conflicting .aux numbers for {key}")
                numbers[key] = value
    return fresh, numbers


def mapping(root, data, auxnums):
    simulated = data["compiled_counters"]["label_to_number"]
    entries, aliases = {}, {}
    for item in data["items"]:
        if item["item_type"] != "statement":
            continue
        pos = f"{item['file']}:{item['start_line']}"
        labels = item["labels"] or [pos]
        key = labels[0]
        for alias in labels:
            if alias in aliases:
                raise ValueError(f"Duplicate TeX label or position: {alias}")
            aliases[alias] = key
        title = item["kind"]
        origin = "unresolved"
        if key in auxnums:
            title += " " + auxnums[key]
            origin = ".aux"
        elif key in simulated:
            title, origin = simulated[key], "simulated"
        elif "algorithm_number" in item:
            title, origin = item["algorithm_number"], "simulated"
        entries[key] = dict(kind=item["kind"], number=title, source=origin, position=pos,
                            proof_refs=item.get("proof_refs_hint", []), lean=[])
    bindings = load(root / "mapping.json")
    if not isinstance(bindings, dict) or not bindings:
        raise ValueError("mapping.json must be a nonempty label-to-name object")
    for label, value in bindings.items():
        if label not in aliases:
            raise ValueError(f"Unknown TeX label: {label}")
        names = [value] if isinstance(value, str) else value
        if not isinstance(names, list) or not names or any(
                not isinstance(n, str) or not re.fullmatch(NAME, n) for n in names):
            raise ValueError(f"Expected Lean name or name array for {label}")
        e = entries[aliases[label]]
        if e["lean"] or len(set(names)) != len(names):
            raise ValueError(f"Repeated mapping for {label}")
        e["lean"] = names
    for e in entries.values():
        e["proof_refs"] = [aliases.get(k, k) for k in e["proof_refs"]]
    return entries


def numbered(entry):
    """Use the same number policy for the audit, summary and strict checks."""
    return (entry["source"] in {".aux", "simulated"} and
            re.fullmatch(r"[A-Za-z]+ [A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*", entry["number"]) is not None)


def coverage(entries, strict):
    """Check paper coverage before any sync, independently of the Lean proof count."""
    targets = {k: e for k, e in entries.items() if e["kind"] in PAPER_TARGETS}
    missing = {k for k, e in targets.items() if not e["lean"]}
    unresolved = {k for k, e in targets.items() if not numbered(e)}
    if strict:
        if not targets:
            raise ValueError("Strict coverage failed: no algorithms or claims detected. Check the TeX entry.")
        problems = []
        for k, e in targets.items():
            reasons = []
            if k in missing:
                reasons.append("UNVERIFIED (add a mapping)")
            if k in unresolved:
                reasons.append("unresolved number (check the label or supply --aux)")
            if reasons:
                problems.append(f"{e['position']} {e['number']} [{k}]: {', '.join(reasons)}")
        if problems:
            raise ValueError("Strict coverage failed:\n" + "\n".join(problems))
    return (f"Paper targets: {len(targets) - len(missing)}/{len(targets)} mapped, "
            f"{len(missing)} unmapped, {len(unresolved)} unresolved numbers")


def tags(entries):
    result = defaultdict(list)
    for e in entries.values():
        # Keep file names, TeX labels and reviewer notes out of the exported audit.
        if numbered(e):
            for n in e["lean"]:
                result[n].append(e["number"])
    return result


def check_numbers(files, entries):
    """Recognize explicit label/number pairs, never infer the target from bare numbers."""
    kind = r"(?:Algorithm|Theorem|Lemma|Proposition|Corollary|Assumption|Definition|Remark)"
    num = kind + r" [A-Za-z0-9]+(?:\.[A-Za-z0-9]+)*"
    types = {e["number"] for e in entries.values() if e["source"] != "unresolved"}
    errors = []
    for file, content in files.items():
        for i, line in enumerate(content.splitlines(), 1):
            pairs = re.findall(r"`?([^`\s()]+)`?\s+\((" + num + r")\)", line)
            for form in (r"`([^`]+)`", r"\(`?([^`\s()]+)`?\)"):
                pairs.extend((label, printed) for printed, label in
                             re.findall(r"(" + num + r")\s+" + form, line))
            for label, printed in pairs:
                e = entries.get(label)
                if e and e["source"] != "unresolved" and printed != e["number"]:
                    errors.append(f"{file}:{i} {label}: {printed} -> {e['number']}")
            for a, b in re.findall(r"Assumptions (\d+(?:\.\d+)+)\s*(?:–|--?)\s*(\d+(?:\.\d+)+)", line):
                if "Assumption " + a in types and "Assumption " + b not in types:
                    errors.append(f"{file}:{i} Unknown end of assumption range: {b}")
    if errors:
        raise ValueError("Paper number mismatch:\n" + "\n".join(errors))


def crosswalk(inventory, graph):
    entries, known = inventory.paper, inventory.other
    targets = set(graph)
    for key, e in entries.items():
        for name in e["lean"]:
            if name not in known and name not in targets:
                raise ValueError(f"Unknown local declaration {key} -> {name}")
        if e["lean"] and e["kind"] in CLAIMS and not targets.intersection(e["lean"]):
            raise ValueError(f"{key} needs a proved theorem, not just a definition")
        if e["lean"] and e["kind"] == "Algorithm":
            definitions = inventory.algorithm(e)
            if not definitions:
                raise ValueError(f"{key} needs an algorithm definition or structure")
            for name in definitions:
                unexpected = set(known[name]["axioms"]) - ALLOWED
                if unexpected:
                    raise ValueError(f"Unexpected axioms in {name}: {sorted(unexpected)}")
    if not any(targets.intersection(e["lean"]) for e in entries.values()):
        raise ValueError("At least one paper target must map to a proved theorem")
    # Textual citations and Lean direct references can legitimately differ.
    bound = {n for e in entries.values() for n in e["lean"] if n in targets}
    for key, e in entries.items():
        direct = {d for n in e["lean"] if n in graph for d in graph[n]["direct"]}
        cited = {n for ref in e["proof_refs"] if ref in entries for n in entries[ref]["lean"]
                 if n in targets}
        e["direct"] = sorted(direct)
        e["cited_not_direct"] = sorted(cited - direct) if bound.intersection(e["lean"]) else []
        e["direct_not_cited"] = sorted(direct.intersection(bound) - cited)
        if e["cited_not_direct"] or e["direct_not_cited"]:
            print(f"Review {key}: cited but not direct {e['cited_not_direct']}, "
                  f"direct without explicit citation {e['direct_not_cited']}")
    missing = [k for k, e in entries.items() if not e["lean"]]
    if missing:
        print("Unmapped statements (check scope):", ", ".join(missing))
    print("Number sources:", ", ".join(f"{s}={sum(e['source']==s for e in entries.values())}"
                                      for s in (".aux", "simulated", "unresolved")))


def codes(names):
    return ", ".join("`" + n.replace("|", "&#124;").replace("`", "&#96;") + "`" for n in names) or "—"


def reports(entries, table):
    corr = ["## TeX and Lean declarations", "",
            "Unmapped statements require a scope check. Compare mathematical assumptions manually.",
            "", "| Paper | Label | Location | Number source | Lean | Direct theorem references |",
            "| --- | --- | --- | --- | --- | --- |"]
    for key, e in entries.items():
        corr.append(f"| {e['number']} | {codes([key])} | {codes([e['position']])} | "
                    f"{e['source']} | {codes(e['lean']) if e['lean'] else 'Unmapped'} | "
                    f"{codes(e['direct'])} |")
    corr += ["", "### Proof citations to review", "",
             "Different proof routes are allowed. TeX citations are hints from adjacent proofs.",
             "", "| Label | Cited but not direct | Direct mapped theorem without citation |",
             "| --- | --- | --- |"]
    for key, e in entries.items():
        if e["cited_not_direct"] or e["direct_not_cited"]:
            corr.append(f"| {codes([key])} | {codes(e['cited_not_direct'])} | "
                        f"{codes(e['direct_not_cited'])} |")
    if corr[-1].startswith("| ---"):
        corr.append("| — | — | — |")
    graph = ["## Project theorem dependencies", "",
             "Each arrow points from a theorem to a theorem directly referenced in its proof term.",
             "Only named project theorems appear. See `dependencies.json` for the reverse and transitive references.",
             "", "```mermaid", "flowchart TD"]
    ids = {key: f"T{i}" for i, key in enumerate(table)}
    for name, nid in ids.items():
        graph.append(f'  {nid}["{name.removeprefix("MyPaper.")}"]')
    for name, row in table.items():
        graph.extend(f"  {ids[name]} --> {ids[d]}" for d in row["direct"])
    graph += ["```", "", "| Theorem | Direct references | Used directly by |",
              "| --- | --- | --- |"]
    for n, r in table.items():
        graph.append(f"| {codes([n])} | {codes(r['direct'])} | {codes(r['used_by'])} |")
    doc = {"generator": MARK, "theorems": table, "paper": entries}
    return {"Correspondence.md": "\n".join(corr), "DependencyGraph.md": "\n".join(graph),
            "dependencies.json": json.dumps(doc, ensure_ascii=False, indent=2) + "\n"}


def merge(old, block):
    """Manage only a delimited section. Retain authored paragraphs byte-for-byte on LF files."""
    if START not in old and END not in old:
        separator = "" if not old or old.endswith("\n\n") else "\n" if old.endswith("\n") else "\n\n"
        return old + separator + block + "\n"
    if old.count(START) != 1 or old.count(END) != 1 or old.index(START) > old.index(END):
        raise ValueError("Malformed generated Markdown markers")
    return old.split(START)[0] + block + old.split(END)[1]


def generated(root, build, entries):
    modules, rows, known = inspect(build)
    table = graph(rows)
    print(f"Inspected {len(modules)} modules, {len(table)} hand-written theorems, "
          f"{sum(len(r['direct']) for r in table.values())} direct edges.")
    if not entries:
        print("Legacy check only: no mapping.json. Number and citation checks skipped.")
        return modules, Inventory(rows, known, {}), {}
    inventory = Inventory(rows, known, entries)
    crosswalk(inventory, table)
    files = {name: read(build / name) for name in modules + ["MyPaper.lean"]}
    out = reports(entries, table)
    for name in ("Correspondence.md", "DependencyGraph.md"):
        f = root / name
        old = read(f) if f.exists() else ""
        files[name] = merge(old, "")
        out[name] = merge(old, START + "\n" + out[name] + "\n" + END)
    check_numbers(files, entries)
    return modules, inventory, out


def replace_outputs(root, outputs, sync):
    changes = {}
    for name, expected in outputs.items():
        path = root / name
        if path.is_symlink():
            raise ValueError(f"Indirect output: {path}")
        old = read(path) if path.exists() else None
        if old != expected:
            if old and name == "dependencies.json" and (not isinstance(load(path), dict) or load(path).get("generator") != MARK):
                raise ValueError("Preserve the existing custom dependencies.json before syncing")
            changes[path] = expected
    if changes and not sync:
        raise ValueError("Stale or missing files: " + ", ".join(p.name for p in changes) +
                         ". Review changes, then run --sync.")
    if changes:
        with tempfile.TemporaryDirectory(prefix=".sync-", dir=root) as tmp:
            for p, value in changes.items():
                f = Path(tmp) / p.name
                f.write_text(value, encoding="utf-8")
                if p.exists():
                    f.chmod(p.stat().st_mode & 0o777)
            for p in changes:
                os.replace(Path(tmp) / p.name, p)
                print("Updated:", p.name)

