import argparse
import json
import os
import sys
import tomllib
from pathlib import Path

from .model import Model
from .parser import ParseError, parse
from .rules import LEVELS, RULES, lint

# Cultures and perspectives are left alone: nothing in them matters to the rules.
ROOT_FILES = ("database", "model", "relationships", "expressions", "functions", "datasources")
WORDS = {"error": ("error", "errors"), "warn": ("warning", "warnings"), "info": ("note", "notes")}


class Unreadable(Exception):
    pass


def is_definition(folder):
    return (folder / "model.tmdl").is_file() or (folder / "tables").is_dir()


# The path can be the definition folder, a .SemanticModel folder, a project root, or one .tmdl file.
def find_definition(path):
    path = Path(path)
    if path.is_file():
        return path
    if not path.is_dir():
        raise Unreadable(f"{path}: no such file or folder")
    if is_definition(path):
        return path
    if is_definition(path / "definition"):
        return path / "definition"
    models = [m / "definition" for m in sorted(path.glob("*.SemanticModel")) if is_definition(m / "definition")]
    if len(models) == 1:
        return models[0]
    if models:
        raise Unreadable(f"{path}: more than one model here, pick one: " + ", ".join(m.parent.name for m in models))
    raise Unreadable(f"{path}: no TMDL here (looked for model.tmdl, tables/ and *.SemanticModel/definition)")


def read_model(definition):
    if definition.is_file():
        files, base = [definition], definition.parent
    else:
        base = definition
        named = {f.stem.lower(): f for f in definition.glob("*.tmdl")}
        files = [named[n] for n in ROOT_FILES if n in named]
        files += sorted(definition.glob("tables/*.tmdl")) + sorted(definition.glob("roles/*.tmdl"))
    nodes = []
    for f in files:
        try:
            text = f.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as e:
            raise Unreadable(f"{f}: {e}")
        nodes += parse(text, f.relative_to(base).as_posix())
    return Model(nodes), base


def load_config(explicit, definition):
    if explicit:
        candidates = [Path(explicit)]
    else:
        start = definition.parent if definition.is_file() else definition
        candidates = [d / "tmdl-lint.toml" for d in [start, *start.parents][:4]]
    for c in candidates:
        if c.is_file():
            try:
                config = tomllib.loads(c.read_text(encoding="utf-8"))
            except (OSError, tomllib.TOMLDecodeError) as e:
                raise Unreadable(f"{c}: {e}")
            known = {rule for rule, _, _ in RULES}
            named = set(config.get("disable", [])) | set(config.get("levels", {})) | (set(config.get("ignore", {})) - {"all"})
            if named - known:
                raise Unreadable(f"{c}: no such rule: {', '.join(sorted(named - known))}")
            if set(config.get("levels", {}).values()) - set(LEVELS):
                raise Unreadable(f"{c}: a level is error, warn or info")
            return config
    if explicit:
        raise Unreadable(f"{explicit}: no such file")
    return {}


def summary(findings):
    if not findings:
        return "nothing to report"
    counts = [(sum(f.level == level for f in findings), level) for level in LEVELS]
    parts = [f"{n} {WORDS[level][n != 1]}" for n, level in counts if n]
    return f"{len(findings)} finding{'s' if len(findings) != 1 else ''}: " + ", ".join(parts)


def show(findings, fmt, base, out):
    if fmt == "json":
        rows = [{"rule": f.rule, "level": f.level, "object": f.object, "message": f.message, "file": f.file, "line": f.line} for f in findings]
        json.dump({"findings": rows, "summary": {level: sum(f.level == level for f in findings) for level in LEVELS}}, out, indent=2)
        out.write("\n")
    elif fmt == "github":
        kind = {"error": "error", "warn": "warning", "info": "notice"}
        for f in findings:
            path = Path(os.path.relpath(base / f.file)).as_posix()
            out.write(f"::{kind[f.level]} file={path},line={f.line},title={f.rule}::{f.object} {f.message}\n")
    else:
        for f in findings:
            out.write(f"{f.file}:{f.line}: {f.level}: {f.object} {f.message} [{f.rule}]\n")
        out.write(("\n" if findings else "") + summary(findings) + "\n")


def main(argv=None, out=sys.stdout, err=sys.stderr):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["rules"]:
        for rule, level, why in RULES:
            out.write(f"{rule:<30}{level:<7}{why}\n")
        return 0
    p = argparse.ArgumentParser(prog="tmdl-lint", description="Checks a Power BI semantic model saved as TMDL. `tmdl-lint rules` lists the rules.")
    p.add_argument("path", help="a definition folder, a .SemanticModel folder, a project root or one .tmdl file")
    p.add_argument("--format", choices=("text", "json", "github"), default="text")
    p.add_argument("--disable", default="", metavar="RULES", help="rules to switch off, comma separated")
    p.add_argument("--only", default="", metavar="RULES", help="run only these rules")
    p.add_argument("--severity", choices=("warn", "error"), help="leave out findings below this level")
    p.add_argument("--config", metavar="FILE", help="defaults to tmdl-lint.toml beside or above the model")
    args = p.parse_args(argv)

    known = [rule for rule, _, _ in RULES]
    pick = lambda text: [r.strip().lower() for r in text.split(",") if r.strip()]
    try:
        wrong = [r for r in pick(args.disable) + pick(args.only) if r not in known]
        if wrong:
            raise Unreadable(f"no such rule: {', '.join(wrong)}")
        definition = find_definition(args.path)
        config = load_config(args.config, definition)
        model, base = read_model(definition)
    except (Unreadable, ParseError) as e:
        err.write(f"tmdl-lint: {e}\n")
        return 2
    off = set(config.get("disable", [])) | set(pick(args.disable))
    if args.only:
        off |= set(known) - set(pick(args.only))
    findings = lint(model, {**config, "disable": sorted(off)})
    failed = any(f.level == "error" for f in findings)
    if args.severity:
        findings = [f for f in findings if LEVELS.index(f.level) <= LEVELS.index(args.severity)]
    show(findings, args.format, base, out)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
