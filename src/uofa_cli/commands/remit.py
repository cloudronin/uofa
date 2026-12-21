"""uofa remit -- check a Surrogate REMIT, or encode it into a package.

REMIT is what a surrogate's owner and a reviewer declare in steps 1 to 3 of its
uncertainty method, as typed fields steps 4 to 7 read with no hand step, in five
sections: Range, Edges, Missing inputs, Intended use, Tolerance
(``packs/surrogate/remit/remit.schema.json``).

* ``uofa remit check FILE`` lists every error (steps 4 to 7 cannot run on it) and
  every open item (they can run, and report it open). Exit 0 with no error, 1 with any.
* ``uofa remit encode FILE --id IRI --into PACKAGE`` adds REMIT, as a
  ``SurrogateRemit`` node, to a package that has none yet. It refuses REMIT with an
  error or with no ``reviewedBy``. It does not sign: seal the package afterwards with
  ``uofa sign``, as with any other change.

Neither subcommand judges the surrogate. REMIT that passes is complete and
readable, not right.
"""

from __future__ import annotations

import json
from pathlib import Path

from uofa_cli import remit as rm
from uofa_cli.output import error, info, result_line, step_header, warn

HELP = "check a Surrogate REMIT, or encode it into a package"
REMIT_KEY = rm.SURR + "remit"


def add_arguments(parser):
    sub = parser.add_subparsers(dest="remit_command", required=True)
    c = sub.add_parser("check", help="list REMIT's errors and open items")
    c.add_argument("form", type=Path, help="REMIT file (JSON)")
    c.add_argument("--format", choices=["text", "json"], default="text", help="output format (default: text)")
    e = sub.add_parser("encode", help="add a checked REMIT to a package as a SurrogateRemit node")
    e.add_argument("form", type=Path, help="REMIT file (JSON)")
    e.add_argument("--id", required=True, dest="node_id", help="IRI for the REMIT node (no trailing slash)")
    e.add_argument("--into", required=True, type=Path, help="UofA JSON-LD package to add it to")
    e.add_argument("--output", "-o", type=Path, help="output path (default: overwrite --into)")


def _check(args) -> int:
    if not args.form.exists():
        raise FileNotFoundError(f"File not found: {args.form}")
    findings = rm.check(rm.load_form(args.form))
    errs = rm.errors(findings)
    if args.format == "json":
        print(json.dumps({"form": str(args.form), "errors": len(errs),
                          "findings": [f.as_dict() for f in findings]}, indent=2))
        return 1 if errs else 0
    step_header(f"Surrogate REMIT: {args.form}")
    for f in findings:
        (error if f.severity == rm.ERROR else warn)(f"{f.code} {f.path}: {f.message}")
    result_line("Steps 4 to 7 can read this REMIT", not errs,
                f"{len(errs)} error(s), {len(findings) - len(errs)} open")
    return 1 if errs else 0


def _encode(args) -> int:
    for p in (args.form, args.into):
        if not p.exists():
            raise FileNotFoundError(f"File not found: {p}")
    doc = json.loads(args.into.read_text(encoding="utf-8"))
    if REMIT_KEY in doc:
        error(f"{args.into} already carries a REMIT; a package holds one. Nothing was written.")
        return 1
    try:
        node = rm.to_jsonld(rm.load_form(args.form), args.node_id.rstrip("/"))
    except rm.RemitError as exc:
        for f in exc.findings:
            error(f"{f.code} {f.path}: {f.message}")
        error("REMIT was not encoded.")
        return 1
    doc[REMIT_KEY] = node
    out = args.output or args.into
    out.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    result_line("REMIT added", True, str(out))
    info("  The package is changed and unsigned until you sign it again: uofa sign <package> --key <key>")
    return 0


def run(args) -> int:
    if args.remit_command == "check":
        return _check(args)
    return _encode(args)
