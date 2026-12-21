"""Surrogate REMIT: check it, resolve it, encode it into a package.

Steps 1 to 3 of the UQAIS method (Identify, Characterize, Screen) are done by a
reviewer, a person or a governed agent. Steps 4 to 7 are code and read what was
declared. REMIT is the form that makes that reading mechanical
(``packs/surrogate/remit/remit.schema.json``). Its five sections:

* **R, Range:** what the surrogate was trained on. The data's columns, the inputs
  bound to them, and where it is claimed to hold.
* **E, Edges:** where regimes change. Groups as formulas, edges as numbers.
* **M, Missing inputs:** what it cannot see. Each hidden variable, whether it is
  known at use, and the condition it was held at with a match rule.
* **I, Intended use:** the owner's declared use and decision, what the user
  states at use, and where use cases come from.
* **T, Tolerance:** the error the use can accept, and the solver's numerical
  error step 7 adds to each bound.

Prose survives only as ``why`` notes nothing reads.

Three things live here:

* :func:`check` -- the JSON Schema plus the rules a schema cannot state, such as
  "every formula reads only declared variables" and "a 'known if' answer cites a
  statement the owner made". An ``error`` means steps 4 to 7 cannot run; an
  ``open`` means they can run but report something open where the result is read
  (for example, a solver error stated unknown). Absence is its own state and is
  never rendered as a pass.
* :func:`resolve` -- REMIT as steps 4 to 7 read it: each known-at-use answer
  settled against the owner's statements, each group's inputs read off its formula.
* :func:`to_jsonld` -- REMIT as a node in the surrogate pack's vocabulary,
  attributed to whoever filled the reviewer's sections, ready to be sealed with
  the rest of a package.

This checks structure and reference, not physics. REMIT that passes is complete
and readable, not right.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

import jsonschema

from uofa_cli import expr

FORM_VERSION = "uofa-surrogate-remit/v0.1"
SURR = "https://uofa.net/vocab/surrogate#"
SHARE_SUM_TOLERANCE = 1e-6

ERROR = "error"
OPEN = "open"


@dataclass(frozen=True)
class Finding:
    code: str
    severity: str
    path: str
    message: str

    def as_dict(self) -> dict:
        return asdict(self)


def schema_path() -> Path:
    from uofa_cli import paths
    return paths.pack_dir("surrogate") / "remit" / "remit.schema.json"


def load_schema() -> dict:
    return json.loads(schema_path().read_text(encoding="utf-8"))


def load_form(path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _pointer(parts) -> str:
    return "/" + "/".join(str(p) for p in parts) if parts else "/"


def _schema_findings(form: dict, schema: dict) -> list[Finding]:
    validator = jsonschema.Draft202012Validator(schema)
    return [Finding("R-SCHEMA", ERROR, _pointer(e.absolute_path), e.message)
            for e in sorted(validator.iter_errors(form), key=lambda e: list(e.absolute_path))]


def check(form: dict, schema: dict | None = None) -> list[Finding]:
    """Every reason steps 4 to 7 could not read ``form`` as it stands, plus what they would report open.

    Cross-field rules run only when the schema passes, because they index fields the
    schema guarantees. A schema failure is reported alone rather than buried under the
    consequences it causes.
    """
    schema = schema if schema is not None else load_schema()
    found = _schema_findings(form, schema)
    if found:
        return found

    out: list[Finding] = []

    def err(code, path, msg):
        out.append(Finding(code, ERROR, path, msg))

    rng, edges, missing, use, tol = form["range"], form["edges"], form["missing"], form["intendedUse"], form["tolerance"]
    columns = set(rng["dataColumns"])
    inputs = list(form["surrogate"]["inputs"])
    statements = {s["id"]: s for s in use["atUseStatements"]}

    # One namespace for inputs, missing variables and groups: each can be a coordinate.
    seen: dict[str, str] = {}
    for where, items in (("/range/inputs", rng["inputs"]), ("/missing/variables", missing["variables"]),
                         ("/edges/groups", edges["groups"])):
        for i, item in enumerate(items):
            n = item["name"]
            if n in seen:
                err("R-NAME-01", f"{where}/{i}/name",
                    f"{n!r} is declared twice (also at {seen[n]}); inputs, missing variables and groups share one set of names")
            else:
                seen[n] = f"{where}/{i}"
    var_names = {v["name"] for v in rng["inputs"]} | {v["name"] for v in missing["variables"]}
    coord_names = var_names | {g["name"] for g in edges["groups"]}

    if len(statements) != len(use["atUseStatements"]):
        err("I-STMT-01", "/intendedUse/atUseStatements", "two at-use statements share an id")

    # R: inputs bound to data columns (gap 2).
    for c in inputs:
        if c not in columns:
            err("R-COL-05", "/surrogate/inputs", f"surrogate input {c!r} is not one of the data columns")
    bound = set()
    for i, v in enumerate(rng["inputs"]):
        p = f"/range/inputs/{i}/column"
        if v["column"] not in columns:
            err("R-COL-01", p, f"input {v['name']!r} names column {v['column']!r}, which is not a data column "
                               f"({', '.join(sorted(columns))})")
        elif v["column"] not in inputs:
            err("R-COL-03", p, f"input {v['name']!r} is bound to column {v['column']!r}, which is not a surrogate input; "
                               f"a variable the surrogate does not take belongs under missing")
        bound.add(v["column"])
    for c in inputs:
        if c not in bound:
            err("R-COL-03", "/range/inputs", f"surrogate input {c!r} has no entry in range.inputs")

    # M: missing variables (gaps 2, 3, 4, 8).
    for i, v in enumerate(missing["variables"]):
        p = f"/missing/variables/{i}"
        col = v["column"]
        if col is not None and col not in columns:
            err("M-COL-01", f"{p}/column",
                f"{v['name']!r} names column {col!r}, which is not a data column ({', '.join(sorted(columns))}); "
                f"name a data column, or set column to null if the data does not carry it")
        if col in inputs:
            err("M-COL-04", f"{p}/column", f"{v['name']!r} is listed as missing but column {col!r} is a surrogate input")

    for where, items in (("/range/inputs", rng["inputs"]), ("/missing/variables", missing["variables"])):
        for i, v in enumerate(items):
            k = v["knownAtUse"]
            if k["status"] == "conditional" and k["ifStatement"] not in statements:
                err("M-KAU-01", f"{where}/{i}/knownAtUse/ifStatement",
                    f"{v['name']!r} is known at use only if statement {k['ifStatement']!r} holds, but intendedUse "
                    f"makes no statement with that id (statements: {', '.join(sorted(statements)) or 'none'})")

    for i, v in enumerate(missing["variables"]):
        p = f"/missing/variables/{i}"
        held = v.get("held")
        if v["variedInTraining"] and held is not None:
            err("M-HELD-03", f"{p}/held", f"{v['name']!r} was varied in training, so it has no held value")
        if not v["variedInTraining"] and v["knownAtUse"]["status"] != "unknown" and held is None:
            err("M-HELD-01", f"{p}/held",
                f"{v['name']!r} was held in training and can be known at use, so a guard needs its held value "
                f"and a match rule; none is declared")
        if held is not None:
            kind = held["match"]["kind"]
            if isinstance(held["value"], str) and kind != "exact":
                err("M-HELD-02", f"{p}/held/match",
                    f"{v['name']!r} has a held value in words ({held['value']!r}), which can only match exactly")
            if not isinstance(held["value"], str) and kind == "relative" and held["value"] == 0:
                err("M-HELD-02", f"{p}/held/match",
                    f"{v['name']!r} is held at 0, where a relative match is undefined; use absolute or exact")

    # E: formulas that parse over declared variables, edges on declared coordinates (gap 1).
    for i, g in enumerate(edges["groups"]):
        p = f"/edges/groups/{i}/expression"
        try:
            tree = expr.parse(g["expression"])
        except expr.ExpressionError as exc:
            err("E-GRP-01", p, f"group {g['name']!r}: {exc}")
            continue
        read = expr.names(tree)
        undeclared = [n for n in read if n not in var_names]
        if undeclared:
            err("E-GRP-02", p, f"group {g['name']!r} reads {', '.join(undeclared)}, which "
                               f"{'is' if len(undeclared) == 1 else 'are'} not an input or a missing variable")
        if not read:
            err("E-GRP-03", p, f"group {g['name']!r} reads no variable")
    for i, e in enumerate(edges["regimeEdges"]):
        if e["coordinate"] not in coord_names:
            err("E-REG-01", f"/edges/regimeEdges/{i}/coordinate",
                f"regime edge on {e['coordinate']!r}, which is not an input, a missing variable or a group")

    # R: validity as numbers on declared coordinates (gap 1).
    vseen = set()
    for i, r in enumerate(rng["validity"]):
        p = f"/range/validity/{i}"
        if r["coordinate"] not in coord_names:
            err("R-VAL-01", f"{p}/coordinate", f"validity on {r['coordinate']!r}, which is not an input, a missing variable or a group")
        if not r["min"] < r["max"]:
            err("R-VAL-02", p, f"validity on {r['coordinate']!r} has min {r['min']} not below max {r['max']}")
        if r["coordinate"] in vseen:
            err("R-VAL-03", f"{p}/coordinate", f"validity on {r['coordinate']!r} is declared twice")
        vseen.add(r["coordinate"])

    # R: every surrogate input says where it is claimed to hold. Steps 5 cut at these edges, and the
    # one-entry baseline step 7 is compared against is the box they make.
    declared_validity = {r["coordinate"] for r in rng["validity"]}
    for v in rng["inputs"]:
        if v["name"] not in declared_validity:
            err("R-VAL-04", "/range/validity", f"input {v['name']!r} has no validity range")

    # I: the population step 6 draws from (gap 7).
    strata = use["useCasePopulation"]["strata"]
    total = sum(s["share"] for s in strata)
    if abs(total - 1.0) > SHARE_SUM_TOLERANCE:
        err("I-POP-01", "/intendedUse/useCasePopulation/strata", f"stratum shares sum to {total:g}, not 1")
    sseen = set()
    for i, s in enumerate(strata):
        p = f"/intendedUse/useCasePopulation/strata/{i}"
        if s["name"] in sseen:
            err("I-POP-04", f"{p}/name", f"stratum {s['name']!r} is declared twice")
        sseen.add(s["name"])
        for coord, d in s["where"].items():
            if coord not in columns:
                err("I-POP-02", f"{p}/where/{coord}", f"stratum {s['name']!r} draws {coord!r}, which is not a data column")
            if "min" in d and not d["min"] <= d["max"]:
                err("I-POP-03", f"{p}/where/{coord}", f"stratum {s['name']!r}: min {d['min']} above max {d['max']}")
            if d.get("scale") == "log" and "min" in d and d["min"] <= 0:
                err("I-POP-03", f"{p}/where/{coord}", f"stratum {s['name']!r}: a log draw needs min above 0")

    # T: unknown solver error is allowed, and reported where the result is read (gap 6).
    if tol["solverNumericalError"].get("unknown"):
        out.append(Finding("T-OPEN-SOLVER", OPEN, "/tolerance/solverNumericalError",
                           "the solver's numerical error is stated unknown; step 7 reports each route's total "
                           "as its bound plus an undeclared solver error"))
    return out


# ---------------------------------------------------------------- the two authors' parts

def _deref(node, defs):
    """The schema with every local $ref replaced by its definition, for consumers that take no $defs
    (a model API's tool schema, for one)."""
    if isinstance(node, dict):
        if "$ref" in node:
            target = defs[node["$ref"].rsplit("/", 1)[-1]]
            rest = {k: v for k, v in node.items() if k != "$ref"}
            return {**_deref(target, defs), **_deref(rest, defs)}
        return {k: _deref(v, defs) for k, v in node.items() if k != "$defs"}
    if isinstance(node, list):
        return [_deref(v, defs) for v in node]
    return node


def reviewer_schema(schema: dict | None = None) -> dict:
    """The JSON Schema for the reviewer's part alone: range.inputs, range.validity, edges, missing, and a
    proposed tolerance. Self-contained (no $ref), so a blind run can be given it as its answer format.

    The reviewer part is merged with the owner's by :func:`merge`; the full form is then checked with
    :func:`check`, which is the only check that counts.
    """
    schema = schema if schema is not None else load_schema()
    defs, props = schema["$defs"], schema["properties"]
    rng = props["range"]["properties"]
    return _deref({
        "type": "object", "additionalProperties": False,
        "required": ["range", "edges", "missing"],
        "properties": {
            "range": {"type": "object", "additionalProperties": False, "required": ["inputs", "validity"],
                      "description": "R. The surrogate's inputs, each bound to a data column the owner listed, and "
                                     "where each input (and any group) is claimed to hold.",
                      "properties": {"inputs": rng["inputs"], "validity": rng["validity"], "why": rng["why"]}},
            "edges": props["edges"],
            "missing": props["missing"],
            "proposedTolerance": props["tolerance"]["properties"]["proposed"],
        },
    }, defs)


OWNER_KEYS = ("surrogate", "intendedUse", "tolerance")


def merge(owner: dict, reviewer: dict, reviewed_by: dict | None = None) -> dict:
    """One form from the owner's part (formVersion, surrogate, range.dataColumns, intendedUse, tolerance
    without proposed) and the reviewer's part (as :func:`reviewer_schema` describes). Neither part may
    write the other's fields: the owner's tolerance governs whatever the reviewer proposes."""
    form = {"formVersion": FORM_VERSION, **{k: json.loads(json.dumps(owner[k])) for k in OWNER_KEYS}}
    form["range"] = {"dataColumns": list(owner["range"]["dataColumns"]),
                     **{k: v for k, v in reviewer.get("range", {}).items() if k != "dataColumns"}}
    for k in ("edges", "missing"):
        if k in reviewer:
            form[k] = reviewer[k]
    form["tolerance"].pop("proposed", None)
    if reviewer.get("proposedTolerance") is not None:
        form["tolerance"]["proposed"] = reviewer["proposedTolerance"]
    if reviewed_by is not None:
        form["reviewedBy"] = reviewed_by
    return form


def errors(findings: list[Finding]) -> list[Finding]:
    return [f for f in findings if f.severity == ERROR]


class RemitError(ValueError):
    def __init__(self, findings: list[Finding]):
        self.findings = findings
        super().__init__("; ".join(f"{f.code} {f.path}: {f.message}" for f in errors(findings)))


def resolve(form: dict, statements: dict[str, bool] | None = None) -> dict:
    """REMIT as steps 4 to 7 read it. Refuses REMIT with any error.

    ``statements`` overrides the owner's ``holds`` answers by id, for a study that runs
    both readings of one statement; it never adds a statement the owner did not make.
    """
    found = check(form)
    if errors(found):
        raise RemitError(found)
    holds = {s["id"]: s["holds"] for s in form["intendedUse"]["atUseStatements"]}
    for k, v in (statements or {}).items():
        if k not in holds:
            raise KeyError(f"intendedUse makes no statement {k!r}")
        holds[k] = bool(v)

    def settle(v):
        k = v["knownAtUse"]
        if k["status"] != "conditional":
            return k["status"] == "known", k["status"]
        h = holds[k["ifStatement"]]
        return h, f"statement {k['ifStatement']} {'holds' if h else 'does not hold'}"

    variables = []
    for v in form["range"]["inputs"]:
        known, basis = settle(v)
        variables.append({**v, "role": "input", "variedInTraining": True,
                          "knownAtUseResolved": known, "knownAtUseBasis": basis})
    for v in form["missing"]["variables"]:
        known, basis = settle(v)
        variables.append({**v, "role": "missing", "knownAtUseResolved": known, "knownAtUseBasis": basis})
    groups = [{**g, "needs": expr.names(expr.parse(g["expression"])), "canonical": expr.canonical(g["expression"])}
              for g in form["edges"]["groups"]]
    tol = form["tolerance"]
    return {
        "surrogate": form["surrogate"],
        "dataColumns": form["range"]["dataColumns"],
        "variables": variables,
        "groups": groups,
        "regimeEdges": form["edges"]["regimeEdges"],
        "validity": form["range"]["validity"],
        "tolerance": {"value": tol["value"], "errorKind": tol["errorKind"]},
        "solverNumericalError": tol["solverNumericalError"].get("value"),
        "useCasePopulation": form["intendedUse"]["useCasePopulation"],
        "statements": holds,
        "open": [f.as_dict() for f in found if f.severity == OPEN],
    }


# ---------------------------------------------------------------- encoding into a package

def _t(local: str) -> str:
    return SURR + local


def _why(node: dict, item: dict) -> dict:
    if item.get("why"):
        node[_t("why")] = item["why"]
    return node


def _attribution(by: dict) -> dict:
    if by["kind"] == "agent":
        node = {"type": "prov:SoftwareAgent", "name": by["name"], "version": by["version"]}
        if by.get("run"):
            node[_t("runId")] = by["run"]
        return node
    node = {"type": "Person", "name": by["name"]}
    if by.get("id"):
        node["id"] = by["id"]
    return node


_VAR_TERMS = (("label", "variableLabel"), ("unit", "variableUnit"), ("uncertaintyType", "uncertaintyType"),
              ("importance", "importance"), ("howWellKnown", "howWellKnown"))


def to_jsonld(form: dict, base: str) -> dict:
    """REMIT as a ``SurrogateRemit`` node under ``base`` (an IRI with no trailing slash).

    Refuses REMIT with any error, and REMIT that does not say who filled the reviewer's
    sections: an unattributed declaration cannot be told apart from one the tool wrote.
    The node carries no signature; it is sealed with the package it goes in.
    """
    found = check(form)
    if errors(found):
        raise RemitError(found)
    by = form.get("reviewedBy")
    if by is None:
        raise RemitError([Finding("R-BY-01", ERROR, "/reviewedBy",
                                  "REMIT does not say who filled the reviewer's sections, so it cannot be encoded")])
    rng, edges, missing, use, tol = form["range"], form["edges"], form["missing"], form["intendedUse"], form["tolerance"]

    def known(n, v):
        n[_t("knownAtUse")] = v["knownAtUse"]["status"]
        if v["knownAtUse"]["status"] == "conditional":
            n[_t("knownAtUseIf")] = {"id": f"{base}/intended-use/statement/{v['knownAtUse']['ifStatement']}"}
        for key, term in _VAR_TERMS:
            if v.get(key) is not None:
                n[_t(term)] = v[key]
        return _why(n, v)

    def input_node(v):
        return known({"id": f"{base}/range/input/{v['name']}", "type": _t("RangeInput"),
                      _t("variableName"): v["name"], _t("dataColumn"): v["column"]}, v)

    def missing_node(v):
        n = {"id": f"{base}/missing/{v['name']}", "type": _t("MissingVariable"),
             _t("variableName"): v["name"], _t("variedInTraining"): v["variedInTraining"]}
        if v["column"] is not None:
            n[_t("dataColumn")] = v["column"]
        if v.get("held"):
            h = v["held"]
            n[_t("heldValue")] = h["value"]
            n[_t("heldMatchKind")] = h["match"]["kind"]
            if "within" in h["match"]:
                n[_t("heldMatchWithin")] = h["match"]["within"]
            if h.get("label"):
                n[_t("heldLabel")] = h["label"]
        return known(n, v)

    def draw_node(sid, coord, d):
        n = {"id": f"{base}/intended-use/population/{sid}/{coord}", "type": _t("StratumCondition"),
             _t("coordinateName"): coord}
        if "min" in d:
            n[_t("minBound")] = d["min"]
            n[_t("maxBound")] = d["max"]
            n[_t("drawScale")] = d.get("scale", "linear")
        else:
            n[_t("conditionValue")] = d["value"] if "value" in d else list(d["values"])
        return n

    range_node = _why({
        "id": f"{base}/range", "type": _t("RemitRange"),
        _t("dataColumn"): list(rng["dataColumns"]),
        _t("rangeInput"): [input_node(v) for v in rng["inputs"]],
        _t("validityRange"): [_why({
            "id": f"{base}/range/validity/{r['coordinate']}", "type": _t("ValidityRange"),
            _t("coordinateName"): r["coordinate"], _t("minBound"): r["min"], _t("maxBound"): r["max"],
            _t("validityStatus"): r["status"]}, r) for r in rng["validity"]],
    }, rng)
    edges_node = _why({
        "id": f"{base}/edges", "type": _t("RemitEdges"),
        _t("declaredGroup"): [_why({
            "id": f"{base}/edges/group/{g['name']}", "type": _t("DeclaredGroup"),
            _t("groupName"): g["name"], _t("groupExpression"): g["expression"],
            _t("groupReads"): expr.names(expr.parse(g["expression"]))}, g) for g in edges["groups"]],
        _t("regimeEdge"): [_why({
            "id": f"{base}/edges/regime/{e['coordinate']}/{i}", "type": _t("RegimeEdge"),
            _t("coordinateName"): e["coordinate"], _t("edgeValue"): e["value"], _t("regimeAbove"): e["regimeAbove"],
            **({_t("regimeBelow"): e["regimeBelow"]} if e.get("regimeBelow") else {})}, e)
            for i, e in enumerate(edges["regimeEdges"])],
    }, edges)
    missing_section = _why({
        "id": f"{base}/missing", "type": _t("RemitMissing"),
        _t("missingVariable"): [missing_node(v) for v in missing["variables"]],
    }, missing)
    use_node = _why({
        "id": f"{base}/intended-use", "type": _t("RemitIntendedUse"),
        "intendedUse": use["statement"],
        **({_t("decisionFed"): use["decisionFed"]} if use.get("decisionFed") else {}),
        _t("atUseStatement"): [_why({
            "id": f"{base}/intended-use/statement/{s['id']}", "type": _t("AtUseStatement"),
            _t("statementId"): s["id"], _t("statementText"): s["text"], _t("statementHolds"): s["holds"]}, s)
            for s in use["atUseStatements"]],
        _t("useCaseStratum"): [_why({
            "id": f"{base}/intended-use/population/{s['name']}", "type": _t("UseCaseStratum"),
            _t("stratumName"): s["name"], _t("stratumShare"): s["share"],
            _t("stratumCondition"): [draw_node(s["name"], c, d) for c, d in s["where"].items()]}, s)
            for s in use["useCasePopulation"]["strata"]],
    }, use)
    solver = tol["solverNumericalError"]
    tol_node = _why({
        "id": f"{base}/tolerance", "type": _t("RemitTolerance"),
        _t("toleranceValue"): tol["value"], _t("toleranceErrorKind"): tol["errorKind"],
        _t("solverNumericalErrorStatus"): "unknown" if solver.get("unknown") else "declared",
        **({} if solver.get("unknown") else {_t("solverNumericalError"): solver["value"]}),
        **({_t("proposedToleranceValue"): tol["proposed"]["value"],
            _t("proposedToleranceErrorKind"): tol["proposed"]["errorKind"]} if tol.get("proposed") else {}),
    }, tol)

    return {
        "id": base,
        "type": _t("SurrogateRemit"),
        "wasAttributedTo": _attribution(by),
        _t("remitFormVersion"): FORM_VERSION,
        **({_t("surrogateId"): form["surrogate"]["id"]} if form["surrogate"].get("id") else {}),
        _t("surrogateInput"): list(form["surrogate"]["inputs"]),
        _t("quantityOfInterest"): form["surrogate"]["quantityOfInterest"],
        _t("remitRange"): range_node,
        _t("remitEdges"): edges_node,
        _t("remitMissing"): missing_section,
        _t("remitIntendedUse"): use_node,
        _t("remitTolerance"): tol_node,
    }
