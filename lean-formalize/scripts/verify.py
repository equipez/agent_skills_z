"""Generate an audit, check a MyPaper project, or build a scoped supplement."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
from datetime import datetime, timezone

sys.path.insert(0, str(Path(__file__).resolve().parent))
import reconcile
import verification_summary

FIXED = ["lean-toolchain", "lakefile.toml", "lake-manifest.json", "MyPaper.lean",
         "Audit.lean", "declarations.txt"]


def read_list(file, pattern):
    rows = [s.strip() for s in reconcile.read(file).splitlines() if s.strip()]
    if not rows or len(set(rows)) != len(rows) or any(not re.fullmatch(pattern, s) for s in rows):
        sys.exit(f"Expected a nonempty list of unique names matching {pattern} in {file}")
    return rows


def audit(names, labels=None):
    def check_line(n):
        tags = (labels or {}).get(n, [])
        return ("-- [paper] " + ", ".join(tags) + "\n" if tags else "") + "#check " + n
    checks = "\n".join(check_line(n) for n in names)
    prints = "\n".join("#print axioms " + n for n in names)
    targets = ",\n    ".join("``" + n for n in names)
    return f"""import Lean
import Lean.Util.CollectAxioms
import MyPaper

{checks}

{prints}

open Lean in
run_cmd
  let targets := [
    {targets}]
  let allowed := [``propext, ``Classical.choice, ``Quot.sound]
  for target in targets do
    let some (.thmInfo _) := (← getEnv).find? target
      | throwError "Expected a proved theorem: {{target}}"
    for ax in ← Lean.collectAxioms target do
      unless allowed.contains ax do
        throwError "Unexpected axiom {{ax}} in {{target}}"
"""


def reconcile_files(project, build, args, entries):
    sources, inventory, outputs = reconcile.generated(project, build, entries)
    names = list(inventory.proofs)
    labels = reconcile.tags(inventory.paper)
    for file, expected, pattern in (("declarations.txt", names, reconcile.NAME),
                                    ("sources.txt", sources, reconcile.SOURCE)):
        path = project / file
        if path.exists() and not (args.sync and not reconcile.read(path).strip()):
            actual = read_list(path, pattern) if expected or reconcile.read(path).strip() else []
            if not args.sync:
                reconcile.differences(file, expected, actual)
            elif set(actual) - set(expected):
                raise ValueError(f"Review removed or extra entries in {file}: {sorted(set(actual)-set(expected))}")
        elif not args.sync and (file == "declarations.txt" or outputs):
            raise ValueError(f"Missing {file}. Run --sync.")
    target = project / "Audit.lean"
    if args.sync and target.exists():
        old = reconcile.read(target)
        old_names = re.findall(r"^#check (\S+)$", old, re.M)
        plain = re.sub(r"^-- \[paper\] [A-Za-z0-9., -]+\n", "", old, flags=re.M)
        if plain != audit(old_names) or set(old_names) - set(names):
            raise ValueError("Preserve custom or removed Audit.lean checks. Review changes before syncing.")
    if not outputs:
        names = read_list(project / "declarations.txt", reconcile.NAME)
    else:
        outputs["sources.txt"] = "".join(s + "\n" for s in sources)
        outputs["declarations.txt"] = "".join(n + "\n" for n in names)
    outputs["Audit.lean"] = audit(names, labels)
    reconcile.replace_outputs(project, outputs, args.sync)
    if build != project:
        for file in ("Audit.lean", "declarations.txt", "sources.txt"):
            if (build / file).read_bytes() != (project / file).read_bytes():
                raise ValueError(f"{file} changed during the release build")
    return inventory


def check(root, project, args, dest=None):
    snapshot = project / "tex_map.json"
    bindings = project / "mapping.json"
    entries = {}
    if bindings.is_file():
        previous = reconcile.load(snapshot)
        paper = reconcile.paper_data(project, args.tex, args.aux, previous, args.refresh)
        original_bindings = reconcile.read(bindings)
        entries = reconcile.mapping(project, *paper)
    elif (args.strict or args.sync or args.tex or args.aux or (args.package and snapshot.exists())
          or (project / "dependencies.json").is_file()):
        raise ValueError("Create mapping.json from the paper labels and public Lean names first.")
    manifest = json.loads((root / "lake-manifest.json").read_text(encoding="utf-8"))
    lib = next((p for p in manifest["packages"] if p["name"] == "mathlib"), None)
    if not lib or not lib.get("rev"):
        sys.exit("Missing mathlib revision in lake-manifest.json")
    log = []

    def record(line):
        print(line, flush=True)
        log.append(line + "\n")

    def run(*cmd):
        record("$ " + " ".join(cmd))
        proc = subprocess.run(cmd, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, errors="replace")
        record(proc.stdout.rstrip())
        proc.check_returncode()

    record(datetime.now(timezone.utc).isoformat())
    if entries:
        record("Coverage mode: " + ("strict" if args.strict else "partial (unmapped targets allowed)"))
        record(reconcile.coverage(entries, args.strict))
    record("mathlib: " + str(lib.get("inputRev")) + " " + lib["rev"])
    run("lean", "--version")
    run("lake", "--version")
    run("lake", "build")
    inventory = reconcile_files(project, root, args, entries)
    record("Declarations: " + str(len(inventory.proofs)))
    if entries:
        record("Inventory and generated correspondence: PASS")
    run("lake", "env", "lean", "Audit.lean")
    if entries:
        # A long build must not silently accept an edit made after the initial scan.
        if (reconcile.load(snapshot) != previous or reconcile.read(bindings) != original_bindings
                or reconcile.paper_data(project, args.tex, args.aux, paper[0]) != paper):
            raise ValueError("Paper, numbering or mapping changed during verification. Check again.")
        if args.refresh:
            content = json.dumps(paper[0], ensure_ascii=False, indent=2) + "\n"
            reconcile.replace_outputs(project, {"tex_map.json": content}, True)
    record("Build and axiom audit: PASS")
    if args.strict:
        record("Strict coverage: PASS")
    if dest:
        export = dest / "MyPaper.ndjson"
        expected = verification_summary.targets(inventory)
        for name, kind in expected.items():
            if kind != "thm":
                axs = sorted(inventory.other[name]["axioms"])
                record(f"Algorithm declaration: {name} ({kind}), axioms: {', '.join(axs) or 'none'}")
        with export.open("xb") as out:
            subprocess.run(["lake", "env", "leanexport", "MyPaper", "--", *expected],
                           cwd=root, stdout=out, check=True)
        if not export.stat().st_size:
            sys.exit("Empty export")
        verification_summary.check_export(export, expected)
        record(f"Confirmed {len(expected)} target declarations in MyPaper.ndjson")
        run("lake", "check", "--from-export=" + str(export))
        record("Export replay: PASS")
        (dest / "verification-summary.txt").write_text(
            verification_summary.render(inventory), encoding="utf-8")
        (dest / "verification-report.txt").write_text(
            "".join(log).replace(str(root), "<build>").replace(str(dest), "<supplement>"),
            encoding="utf-8")


def digest(path):
    with path.open("rb") as f:
        h = hashlib.sha256()
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
        return h.hexdigest()


def publish(pending, directory):
    """Publish a complete archive without replacing a previous release."""
    index = 1
    while True:
        suffix = "" if index == 1 else f"-{index}"
        target = directory / f"MyPaper-supplement{suffix}.tar.gz"
        try:
            os.link(pending, target)
        except FileExistsError:
            index += 1
            continue
        pending.unlink()
        return target


def package(project, out, args):
    disk = reconcile.sources(project)
    sources = read_list(project / "sources.txt", reconcile.SOURCE) if disk else []
    reconcile.differences("sources.txt", disk, sources)
    files = FIXED + ["sources.txt"] + sources
    for name in files:
        p = project / name
        if not p.is_file() or p.resolve() != p:
            sys.exit("Missing or indirect source: " + name)
    packages = project / ".lake" / "packages"
    if not packages.is_dir():
        sys.exit("Fetch the locked dependencies in the project first.")
    if out != project and (out.exists() or out.is_symlink()):
        sys.exit("Choose a new output directory.")
    with TemporaryDirectory(prefix=".verify-", dir=project) as tmp:
        build = Path(tmp) / "build"
        dest = Path(tmp) / "MyPaper-supplement"
        dest.mkdir()
        for name in files:
            target = dest / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(project / name, target)
        shutil.copytree(dest, build)
        (build / ".lake").mkdir()
        (build / ".lake" / "packages").symlink_to(packages, target_is_directory=True)
        check(build, project, args, dest)
        reconcile.differences("sources.txt after build", sources, reconcile.sources(project))
        for name in files:
            if not (digest(project / name) == digest(dest / name) == digest(build / name)):
                sys.exit("File changed during the build: " + name)
        (dest / "README.txt").write_text("""Lean 4 supplementary material for the targets in declarations.txt
Read verification-summary.txt in a monospaced font and verification-report.txt for the log.
The report records the coverage mode for projects with paper mappings. Strict mode requires
all detected algorithms and claims to have numbers and verified Lean targets.
Partial mode allows unmapped statements. Check coverage against the paper in either mode.
PASS means the Lean theorem passed the build, axiom audit, export check and kernel replay.
CHECKED covers the algorithm declarations, their axioms and replay. It does not prove correctness.
UNVERIFIED means no Lean target was mapped. Lean only marks proofs without a paper claim row.
Axioms are transitive Lean dependencies, combined across the definitions in an algorithm row.
none means no axioms. A dash means unavailable. (?) means the number could not be resolved.
Numbers may be simulated. Check numbering and coverage against the published paper.
Compare the signatures and definitions with the paper separately.
Run each command from this directory, stopping at the first error.

sha256sum -c SHA256SUMS
lake check --from-export=MyPaper.ndjson

Rebuild with the pinned toolchain and dependencies. Keep lake-manifest.json.
env RAYON_NUM_THREADS=4 lake exe cache get
lake build
lake env lean Audit.lean
sha256sum -c SHA256SUMS
""", encoding="utf-8")
        entries = sorted(f for f in dest.rglob("*") if f.is_file())
        (dest / "SHA256SUMS").write_text(
            "".join(f"{digest(f)}  {f.relative_to(dest)}\n" for f in entries), encoding="utf-8")
        subprocess.run(["sha256sum", "-c", "SHA256SUMS"], cwd=dest, check=True)
        if out != project:
            out.mkdir(parents=True, exist_ok=False)
        pending = (Path(tmp) if out == project else out) / "archive.tmp"

        def anonymous(info):
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            return info

        with tarfile.open(pending, "x:gz") as tar:
            tar.add(dest, arcname=dest.name, filter=anonymous)
        archive = publish(pending, out)
        print("Archive:", archive)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("project", type=Path)
    p.add_argument("--tex", type=Path, help="TeX entry, defaults to snapshot main file in parent directory")
    p.add_argument("--aux", type=Path, help="use an existing, current .aux for numbering")
    p.add_argument("--strict", action="store_true",
                   help="require mapped and numbered Lean targets for every detected algorithm and claim")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--sync", action="store_true",
                      help="build, update managed files from mapping.json and compiled proofs, then audit")
    mode.add_argument("--refresh", action="store_true",
                      help="sync after reviewing TeX changes and replace the snapshot after the audit passes")
    mode.add_argument("--show-audit", action="store_true", help="print Audit.lean without writing")
    mode.add_argument("--write-audit", action="store_true", help="create Audit.lean without replacing")
    mode.add_argument("--package", type=Path, nargs="?", const=True, metavar="NEW_DIR",
                      help="rebuild, export and replay, then pack in the project or a new directory")
    args = p.parse_args()
    if args.strict and (args.show_audit or args.write_audit):
        p.error("--strict requires verification, not an audit preview or write-only operation")
    args.sync = args.sync or args.refresh
    root = args.project.expanduser().resolve()
    if args.show_audit or args.write_audit:
        names = read_list(root / "declarations.txt", reconcile.NAME)
        labels = {}
        if (root / "mapping.json").exists():
            paper = reconcile.paper_data(root, args.tex, args.aux, reconcile.load(root / "tex_map.json"))
            labels = reconcile.tags(reconcile.mapping(root, *paper))
        expected = audit(names, labels)
        if args.show_audit:
            print(expected, end="")
        else:
            with (root / "Audit.lean").open("x", encoding="utf-8") as file:
                file.write(expected)
            print("Created:", root / "Audit.lean")
    elif args.package:
        out = root if args.package is True else args.package.expanduser().absolute()
        package(root, out, args)
    else:
        check(root, root, args)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
