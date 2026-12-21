"""Surrogate REMIT: formula grammar, cross-field check, resolve, encode, SHACL.

Each rule the checker states is made to fire on purpose here (AGENTS.md §13: a check
that cannot fail is not a check), on a copy of the shipped example with one field
broken. The encoded node is validated on the production path (shacl.run_structured),
and each SHACL constraint the encoder relies on is broken once and must fail.
"""

from __future__ import annotations

import argparse
import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest

from uofa_cli import expr
from uofa_cli import remit as sd
from uofa_cli.commands import shacl as shacl_mod
from uofa_cli.interrogate.forbidden import FORBIDDEN_TOKENS

REPO_ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = REPO_ROOT / "packs" / "surrogate" / "remit" / "examples" / "sphere.remit.json"
HOST = REPO_ROOT / "packs" / "surrogate" / "examples" / "physmap" / "lewis-35a-gravity-on" / \
    "uofa-surrogate-lewis-35a-gravity-on.jsonld"
S = sd.SURR
BASE = "https://uofa.net/example/sphere/remit"


@pytest.fixture
def form():
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


def codes(findings):
    return sorted({f.code for f in findings})


def var(form, name):
    return next(v for v in form["range"]["inputs"] + form["missing"]["variables"] if v["name"] == name)


# ── the formula grammar ──────────────────────────────────────────────────────

def test_expr_evaluates_reynolds():
    assert expr.evaluate("U * D / nu", {"U": 2.0, "D": 0.05, "nu": 1e-5}) == pytest.approx(1e4)


def test_expr_names_in_first_use_order_without_repeats():
    assert expr.names(expr.parse("rho * U * D / mu + U")) == ["rho", "U", "D", "mu"]


def test_expr_power_is_right_associative_and_binds_tighter_than_minus():
    assert expr.evaluate("2 ^ 3 ^ 2", {}) == 512
    assert expr.evaluate("-2 ^ 2", {}) == -4
    assert expr.evaluate("2 ** 3", {}) == 8


def test_expr_functions():
    assert expr.evaluate("log10(Re)", {"Re": 1000}) == pytest.approx(3)
    assert expr.evaluate("sqrt(x) * exp(0)", {"x": 9}) == pytest.approx(3)


@pytest.mark.parametrize("text", [
    "", "   ", "U.D", "U * D; nu", "__import__('os')", "eval(U)", "U * (D", "U D", "U @ D", "1e", "U *",
    "x" * 501,
])
def test_expr_refuses_text_outside_the_grammar(text):
    with pytest.raises(expr.ExpressionError):
        expr.parse(text)


def test_expr_missing_value_is_an_error_not_zero():
    with pytest.raises(expr.ExpressionError, match="no value given for 'nu'"):
        expr.evaluate("U * D / nu", {"U": 1.0, "D": 1.0})


def test_expr_division_by_zero_is_an_expression_error():
    with pytest.raises(expr.ExpressionError):
        expr.evaluate("U / nu", {"U": 1.0, "nu": 0.0})


def test_expr_canonical_spelling_ignores_spacing_and_redundant_parentheses():
    assert expr.canonical("U*D/nu") == expr.canonical("((U * D) / nu)")
    assert expr.canonical("U*D/nu") != expr.canonical("U*(D/nu)")


# ── the form check ───────────────────────────────────────────────────────────

def test_shipped_example_has_no_findings(form):
    assert sd.check(form) == []


def _break(form, how):
    f = copy.deepcopy(form)
    how(f)
    return f


BREAKS = {
    # gap 2 (R and M): names that do not match data columns
    "R-COL-01": lambda f: var(f, "D").update(column="diameter"),
    "R-COL-03": lambda f: f["range"]["inputs"].pop(),
    "R-COL-05": lambda f: f["surrogate"]["inputs"].append("speed"),
    "M-COL-01": lambda f: var(f, "nu").update(column="fluid_kinematic_viscosity"),
    "M-COL-04": lambda f: var(f, "nu").update(column="D"),
    "R-NAME-01": lambda f: f["edges"]["groups"].append({"name": "nu", "expression": "U"}),
    # gap 3 and 8 (M cites I): a conditional answer must cite an owner statement
    "M-KAU-01": lambda f: var(f, "nu")["knownAtUse"].update(ifStatement="S9"),
    # gap 4 (M): held conditions and how close counts
    "M-HELD-01": lambda f: var(f, "nu").pop("held"),
    "M-HELD-02": lambda f: var(f, "nu")["held"].update(value="air"),
    "M-HELD-03": lambda f: var(f, "nu").update(variedInTraining=True),
    # gap 1 (E and R): formulas, regime edges and validity as typed values
    "E-GRP-01": lambda f: f["edges"]["groups"][0].update(expression="U * D /"),
    "E-GRP-02": lambda f: f["edges"]["groups"][0].update(expression="rho * U * D / mu"),
    "E-GRP-03": lambda f: f["edges"]["groups"][0].update(expression="2 * 3"),
    "E-REG-01": lambda f: f["edges"]["regimeEdges"][0].update(coordinate="Ma"),
    "R-VAL-01": lambda f: f["range"]["validity"][0].update(coordinate="Ma"),
    "R-VAL-02": lambda f: f["range"]["validity"][0].update(min=1.0, max=0.5),
    "R-VAL-03": lambda f: f["range"]["validity"].append(dict(f["range"]["validity"][0])),
    "R-VAL-04": lambda f: f["range"].update(validity=[r for r in f["range"]["validity"] if r["coordinate"] != "U"]),
    # gap 7 (I): the population step 6 draws from
    "I-POP-01": lambda f: f["intendedUse"]["useCasePopulation"]["strata"][0].update(share=0.5),
    "I-POP-02": lambda f: f["intendedUse"]["useCasePopulation"]["strata"][0]["where"].update(Re={"value": 1e4}),
    "I-POP-03": lambda f: f["intendedUse"]["useCasePopulation"]["strata"][0]["where"].update(
        D={"min": 0.0, "max": 1.0, "scale": "log"}),
    "I-POP-04": lambda f: f["intendedUse"]["useCasePopulation"]["strata"][1].update(name="air_in_box"),
    "I-STMT-01": lambda f: f["intendedUse"]["atUseStatements"].append({"id": "S1", "text": "another", "holds": False}),
}


@pytest.mark.parametrize("code", sorted(BREAKS))
def test_each_cross_field_rule_fires_on_purpose(form, code):
    found = sd.check(_break(form, BREAKS[code]))
    assert code in codes(found), [f"{x.code} {x.message}" for x in found]
    assert all(f.severity == sd.ERROR for f in found if f.code == code)


@pytest.mark.parametrize("how", [
    lambda f: f["edges"]["regimeEdges"][0].update(value="about 2e5"),           # gap 1: prose edge
    lambda f: f.pop("tolerance"),                                               # gap 5: no tolerance
    lambda f: f["tolerance"].pop("solverNumericalError"),                       # gap 6: silent solver error
    lambda f: f["intendedUse"].pop("useCasePopulation"),                        # gap 7: no population
    lambda f: var(f, "nu").update(knownAtUse={"status": "known if the user states the fluid"}),  # gap 3: prose
    lambda f: var(f, "nu")["held"].pop("match"),                                # gap 4: no match rule
    lambda f: var(f, "nu").update(name="fluid kinematic viscosity"),           # gap 2: not an identifier
    lambda f: var(f, "D").update(column=None),                                  # gap 2: input with no column
    lambda f: f["tolerance"].update(value=0),
    lambda f: f.update(verdict="accepted"),
], ids=["prose-edge", "no-tolerance", "no-solver-error", "no-population", "prose-known-at-use",
        "no-match-rule", "name-not-identifier", "input-without-column", "zero-tolerance", "extra-field"])
def test_schema_refuses_the_prose_and_omissions_from_the_worked_examples(form, how):
    found = sd.check(_break(form, how))
    assert codes(found) == ["R-SCHEMA"], found


def test_solver_error_unknown_is_open_not_an_error_and_not_zero(form):
    form["tolerance"]["solverNumericalError"] = {"unknown": True}
    found = sd.check(form)
    assert codes(found) == ["T-OPEN-SOLVER"] and sd.errors(found) == []
    r = sd.resolve(form)
    assert r["solverNumericalError"] is None
    assert [o["code"] for o in r["open"]] == ["T-OPEN-SOLVER"]


def test_reviewer_proposed_tolerance_never_governs(form):
    form["tolerance"]["proposed"] = {"value": 0.01, "errorKind": "absolute"}
    assert sd.resolve(form)["tolerance"] == {"value": form["tolerance"]["value"], "errorKind": "relative"}


def test_no_schema_property_is_a_forbidden_verdict_name():
    """The form is measurement-side input; none of its field names may carry a verdict (AGENTS.md §12)."""
    names = set()

    def walk(node):
        if isinstance(node, dict):
            for k, v in node.get("properties", {}).items():
                names.add(k)
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(sd.load_schema())
    assert names and not names & set(FORBIDDEN_TOKENS)


# ── resolve ─────────────────────────────────────────────────────────────────

def test_resolve_settles_the_conditional_answer_from_the_owner(form):
    nu = next(v for v in sd.resolve(form)["variables"] if v["name"] == "nu")
    assert nu["knownAtUseResolved"] is True and nu["knownAtUseBasis"] == "statement S1 holds"
    nu = next(v for v in sd.resolve(form, {"S1": False})["variables"] if v["name"] == "nu")
    assert nu["knownAtUseResolved"] is False


def test_resolve_reads_group_inputs_off_the_formula(form):
    assert sd.resolve(form)["groups"][0]["needs"] == ["U", "D", "nu"]


def test_resolve_refuses_a_statement_the_owner_did_not_make(form):
    with pytest.raises(KeyError):
        sd.resolve(form, {"S2": True})


def test_resolve_refuses_a_form_with_an_error(form):
    var(form, "nu")["column"] = "viscosity"
    with pytest.raises(sd.RemitError, match="M-COL-01"):
        sd.resolve(form)


# ── encode, then SHACL on the production path ───────────────────────────────

def _package(tmp_path, node, name="pkg.jsonld"):
    doc = json.loads(HOST.read_text(encoding="utf-8"))
    doc[S + "remit"] = node
    out = tmp_path / name
    out.write_text(json.dumps(doc), encoding="utf-8")
    return out


def _shacl(path):
    return shacl_mod.run_structured(argparse.Namespace(file=path, raw=False, active_packs=["surrogate", "disposition"]))


def test_encode_refuses_an_unattributed_form(form):
    form.pop("reviewedBy")
    with pytest.raises(sd.RemitError, match="R-BY-01"):
        sd.to_jsonld(form, BASE)


def test_host_package_conforms_without_a_remit(tmp_path):
    out = tmp_path / "host.jsonld"
    out.write_text(HOST.read_text(encoding="utf-8"), encoding="utf-8")
    assert _shacl(out).conforms


def test_encoded_remit_conforms(tmp_path, form):
    result = _shacl(_package(tmp_path, sd.to_jsonld(form, BASE)))
    assert result.conforms, [v.message for v in result.violations]


def test_encoded_unknown_solver_error_conforms(tmp_path, form):
    form["tolerance"]["solverNumericalError"] = {"unknown": True}
    assert _shacl(_package(tmp_path, sd.to_jsonld(form, BASE))).conforms


def _sec(n, name):
    return n[S + name]


TAMPERS = {
    "negative-tolerance": lambda n: _sec(n, "remitTolerance").update({S + "toleranceValue": -1}),
    "bad-error-kind": lambda n: _sec(n, "remitTolerance").update({S + "toleranceErrorKind": "percent"}),
    "solver-status-declared-no-number": lambda n: _sec(n, "remitTolerance").pop(S + "solverNumericalError"),
    "solver-unknown-with-number": lambda n: _sec(n, "remitTolerance").update({S + "solverNumericalErrorStatus": "unknown"}),
    "no-data-columns": lambda n: _sec(n, "remitRange").pop(S + "dataColumn"),
    "input-without-column": lambda n: _sec(n, "remitRange")[S + "rangeInput"][0].pop(S + "dataColumn"),
    "no-strata": lambda n: _sec(n, "remitIntendedUse").pop(S + "useCaseStratum"),
    "prose-edge": lambda n: _sec(n, "remitEdges")[S + "regimeEdge"][0].update({S + "edgeValue": "about 1e3"}),
    "formula-with-semicolon": lambda n: _sec(n, "remitEdges")[S + "declaredGroup"][0].update(
        {S + "groupExpression": "U*D/nu; x"}),
    "conditional-without-statement": lambda n: _sec(n, "remitMissing")[S + "missingVariable"][0].pop(S + "knownAtUseIf"),
    "name-not-identifier": lambda n: _sec(n, "remitRange")[S + "rangeInput"][0].update(
        {S + "variableName": "free stream speed"}),
    "agent-without-version": lambda n: n.update(wasAttributedTo={"type": "prov:SoftwareAgent", "name": "x"}),
    "unattributed": lambda n: n.pop("wasAttributedTo"),
    "validity-status-word": lambda n: _sec(n, "remitRange")[S + "validityRange"][0].update({S + "validityStatus": "about right"}),
    "no-missing-section": lambda n: n.pop(S + "remitMissing"),
    "no-intended-use": lambda n: _sec(n, "remitIntendedUse").pop("intendedUse"),
}


@pytest.mark.parametrize("name", sorted(TAMPERS))
def test_each_shape_fails_on_purpose(tmp_path, form, name):
    node = sd.to_jsonld(form, BASE)
    TAMPERS[name](node)
    assert not _shacl(_package(tmp_path, node)).conforms


def test_person_attribution_conforms(tmp_path, form):
    form["reviewedBy"] = {"kind": "person", "name": "A. Reviewer"}
    assert _shacl(_package(tmp_path, sd.to_jsonld(form, BASE))).conforms


# ── the CLI ─────────────────────────────────────────────────────────────────

def _cli(*args):
    return subprocess.run([sys.executable, "-m", "uofa_cli", "remit", *map(str, args)],
                          capture_output=True, text=True, cwd=str(REPO_ROOT), encoding="utf-8")


def test_cli_check_exit_codes(tmp_path, form):
    assert _cli("check", EXAMPLE).returncode == 0
    var(form, "nu")["column"] = "viscosity"
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(form), encoding="utf-8")
    proc = _cli("check", bad, "--format", "json")
    assert proc.returncode == 1
    assert [f["code"] for f in json.loads(proc.stdout)["findings"]] == ["M-COL-01"]


def test_cli_encode_adds_once_and_refuses_a_second(tmp_path):
    pkg = tmp_path / "pkg.jsonld"
    pkg.write_text(HOST.read_text(encoding="utf-8"), encoding="utf-8")
    assert _cli("encode", EXAMPLE, "--id", BASE, "--into", pkg).returncode == 0
    assert S + "remit" in json.loads(pkg.read_text(encoding="utf-8"))
    before = pkg.read_text(encoding="utf-8")
    proc = _cli("encode", EXAMPLE, "--id", BASE, "--into", pkg)
    assert proc.returncode == 1 and pkg.read_text(encoding="utf-8") == before


def _uofa(*args):
    return subprocess.run([sys.executable, "-m", "uofa_cli", *map(str, args)],
                          capture_output=True, text=True, cwd=str(REPO_ROOT), encoding="utf-8")


def test_issuer_seal_covers_remit(tmp_path):
    """REMIT is measurement-side content: the issuer seal covers it, so a changed tolerance fails verify."""
    key = tmp_path / "issuer.pem"
    assert _uofa("keygen", key).returncode == 0
    pkg = tmp_path / "pkg.jsonld"
    pkg.write_text(HOST.read_text(encoding="utf-8"), encoding="utf-8")
    assert _cli("encode", EXAMPLE, "--id", BASE, "--into", pkg).returncode == 0
    assert _uofa("sign", pkg, "--key", key, "--as", "issuer").returncode == 0
    pub = key.with_suffix(".pub")
    assert _uofa("verify", pkg, "--pubkey", pub).returncode == 0

    doc = json.loads(pkg.read_text(encoding="utf-8"))
    doc[S + "remit"][S + "remitTolerance"][S + "toleranceValue"] = 0.5
    tampered = tmp_path / "tampered.jsonld"
    tampered.write_text(json.dumps(doc), encoding="utf-8")
    proc = _uofa("verify", tampered, "--pubkey", pub)
    assert proc.returncode != 0 and "Measurement hash match" in proc.stdout


# ── the two authors' parts ──────────────────────────────────────────────────

def _split(form):
    owner = {k: form[k] for k in ("formVersion", "surrogate", "intendedUse", "tolerance")}
    owner["range"] = {"dataColumns": form["range"]["dataColumns"]}
    reviewer = {"range": {k: form["range"][k] for k in ("inputs", "validity")},
                "edges": form["edges"], "missing": form["missing"],
                "proposedTolerance": form["tolerance"].get("proposed")}
    return owner, reviewer


def test_merge_of_the_two_parts_is_the_form(form):
    owner, reviewer = _split(form)
    merged = sd.merge(owner, reviewer, form["reviewedBy"])
    assert merged == form and sd.check(merged) == []


def test_the_reviewer_cannot_write_the_owners_fields(form):
    owner, reviewer = _split(form)
    reviewer["range"]["dataColumns"] = ["anything"]
    reviewer["tolerance"] = {"value": 99, "errorKind": "absolute"}
    merged = sd.merge(owner, reviewer)
    assert merged["range"]["dataColumns"] == form["range"]["dataColumns"]
    assert merged["tolerance"]["value"] == form["tolerance"]["value"]


def test_reviewer_schema_is_self_contained_and_accepts_the_reviewer_part(form):
    import jsonschema
    schema = sd.reviewer_schema()
    assert "$ref" not in json.dumps(schema) and "$defs" not in schema
    _, reviewer = _split(form)
    jsonschema.Draft202012Validator(schema).validate(reviewer)
    bad = copy.deepcopy(reviewer)
    bad["edges"]["regimeEdges"][0]["value"] = "about 2e5"
    assert list(jsonschema.Draft202012Validator(schema).iter_errors(bad))
    assert "dataColumns" not in schema["properties"]["range"]["properties"]
