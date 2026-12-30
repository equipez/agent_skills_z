"""Inspect a TeX entry point, compare it with a snapshot, or start a fresh Lake project."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import tex_outline as tex

REF = re.compile(r"\\(?:[cC]ref|eqref|ref|pageref|autoref|nameref)\*?\s*\{([^{}]+)\}")


class SourceTree(type(Path())):
    """Prune generated directories in the outliner's recursive file searches."""

    def rglob(self, pattern):
        # The upstream scanner uses simple file patterns (*.tex, *.sty, *.cls).
        # Keep explicit TeX inputs and unrelated folders named "lean" visible.
        for directory, subdirs, files in os.walk(self):
            parent = Path(directory)
            if (parent != self and "lean-toolchain" in files
                    and ("lakefile.toml" in files or "lakefile.lean" in files)):
                subdirs.clear()
                continue
            subdirs[:] = [d for d in subdirs if d != ".lake"]
            for name in files:
                path = parent / name
                if path.match(pattern):
                    yield path


def algorithm_numbers(data, root):
    """Supplement the upstream theorem counters for standard algorithm floats."""
    if not any(i["kind"] == "Algorithm" for i in data["items"]):
        return
    files = {c["file"]: tex.scrub_compiled_lines(tex.read_tex_file(root / c["file"]))[0]
             for c in data["compiled_files"]}
    text = "\n".join("\n".join(lines) for lines in files.values())
    options = [opts.strip() for opts, packages in re.findall(
        r"\\usepackage\s*(?:\[([^]]*)\])?\s*\{([^{}]*)\}", text)
        if "algorithm" in (p.strip() for p in packages.split(","))]
    if options not in ([""], ["section"]) or re.search(
            r"\\(?:thealgorithm\b|(?:setcounter|addtocounter|counterwithin|numberwithin|counterwithout)"
            r"\s*\{(?:algorithm|section)\})", text):
        return
    within_section = options == ["section"]
    section = count = 0
    for item in data["items"]:
        kind = item["kind"]
        if within_section and kind in {"appendix", "appendix-section", "chapter"}:
            return
        if within_section and kind == "section":
            section += 1
            count = 0
        if kind != "Algorithm":
            continue
        body = "\n".join(files[item["file"]][item["start_line"]-1:item["end_line"]])
        if not re.search(r"\\begin\s*\{algorithm\}", body) or len(re.findall(
                r"\\caption\s*(?=\[|\{)", body)) != 1:
            return  # Further numbers may be unreliable. Prefer .aux.
        count += 1
        prefix = f"{section}." if within_section else ""
        item["algorithm_number"] = f"Algorithm {prefix}{count}"


def scan(main):
    if main.suffix.lower() != ".tex" or not main.is_file():
        sys.exit(f"Expected a TeX main file: {main}")
    root = SourceTree(main.parent)
    data = tex.outline_paper(root, main, paper_label=main.stem)
    algorithm_numbers(data, root)
    # Keep machine-specific paths out of the project snapshot.
    data.pop("source_dir", None)
    paths = {c["file"] for c in data["compiled_files"]}
    for ext in ("*.cls", "*.sty"):
        paths.update(p.relative_to(root).as_posix() for p in root.rglob(ext)
                     if p.is_file() and not p.is_symlink())
    data["sha256"] = {p: hashlib.sha256((root / p).read_bytes()).hexdigest()
                      for p in sorted(paths)}
    files = {}
    for item in data["items"]:
        if item["item_type"] != "statement":
            continue
        m = re.fullmatch(r"L(\d+)(?:-(\d+))?", item["proof_span"])
        if not m:
            continue
        file = item["file"]
        if file not in files:
            files[file] = tex.scrub_compiled_lines(tex.read_tex_file(root / file))[0]
        body = "\n".join(files[file][int(m[1])-1:int(m[2] or m[1])])
        item["proof_refs_hint"] = list(dict.fromkeys(
            ref.strip() for group in REF.findall(body) for ref in group.split(",") if ref.strip()))
    return data


def report(data):
    print("TeX:", " -> ".join(c["file"] for c in data["compiled_files"]))
    for i in data["items"]:
        if i["item_type"] == "statement":
            print(f'{i["file"]}:{i["start_line"]}-{i["end_line"]}  {i["kind"]}',
                  ",".join(i["labels"]) or "(unlabelled)", "refs:", i["refs"],
                  "proof:", i["proof_span"] or "-", "refs in proof:", i.get("proof_refs_hint", []))
    for k in ("missing_inputs", "orphan_tex_files"):
        if data[k]:
            print(k, data[k])
    if not data["counts"]:
        print("No statements detected. Inspect macros and the source directly.")


def init(target, main, snapshot):
    if target.is_symlink():
        sys.exit("Choose a new or empty directory, not a symlink.")
    dest = target.resolve()
    if dest == main.parent:
        sys.exit("Choose a separate project directory, for example ./lean.")
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        sys.exit(f"Refusing non-empty project: {dest}")
    templates = HERE.parent / "assets" / "project"
    files = {f: (templates / f).read_bytes() for f in ("lean-toolchain", "lakefile.toml", "verify.fish")}
    files["tex_map.json"] = snapshot.encode("utf-8")
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "MyPaper").mkdir()
    for name, blob in files.items():
        with (dest / name).open("xb") as out:
            out.write(blob)
    print("Initialized:", dest, "(no Lean proofs yet)")


def changes(old, data):
    before, after = old["sha256"], data["sha256"]
    delta = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
    if old["main_tex"] != data["main_tex"]:
        delta.append(f'{old["main_tex"]} -> {data["main_tex"]}')
    return delta


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tex", type=Path, help="path to main .tex file")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--init", type=Path, nargs="?", const=Path("lean"), metavar="PROJECT",
                      help="start in a new or empty directory (default: ./lean)")
    mode.add_argument("--compare", type=Path, nargs="?", const=Path("lean"), metavar="PROJECT",
                      help="compare with PROJECT/tex_map.json (default: ./lean)")
    mode.add_argument("--json", action="store_true", help="print the full snapshot to stdout")
    args = parser.parse_args()
    entry = args.tex.expanduser().resolve()
    data = scan(entry)
    snapshot = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    if args.json:
        print(snapshot, end="")
    else:
        report(data)
    if data["missing_inputs"]:
        sys.exit("Unresolved TeX inputs. Check source structure before initializing or certifying coverage.")
    if args.compare:
        old = json.loads((args.compare.expanduser() / "tex_map.json").read_text(encoding="utf-8"))
        delta = changes(old, data)
        if delta:
            print("Changed, added or removed:", ", ".join(sorted(set(delta))))
            return 1
        print("Source hashes match the snapshot.")
    if args.init:
        init(args.init.expanduser(), entry, snapshot)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError) as exc:
        sys.exit(str(exc))
