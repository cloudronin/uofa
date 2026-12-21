# Surrogate REMIT

REMIT is what steps 1 to 3 of a surrogate's uncertainty method declare (Identify, Characterize, Screen), as
typed fields that steps 4 to 7 (Estimate, Route, Bound, Total) read with no hand step. Prose is kept only as
`why` notes, and no code reads them.

| Section | What it holds | Filled by |
|---|---|---|
| **R, Range** | What the surrogate was trained on: the data's columns, the inputs bound to them, and where it is claimed to hold | Owner: `dataColumns`. Reviewer: `inputs`, `validity` |
| **E, Edges** | Where regimes change: the groups the edges sit on, as formulas, and each edge as a number | Reviewer |
| **M, Missing inputs** | What it cannot see: each hidden variable, whether it is known at use, the condition it was held at, and how close counts | Reviewer |
| **I, Intended use** | The owner's use and decision, what the user states at use, and where use cases come from | Owner |
| **T, Tolerance** | The error the use can accept, and the solver's numerical error step 7 adds to each bound | Owner. Reviewer: `proposed`, which nothing reads |

The reviewer is a person or a governed agent. `reviewedBy` says which; for an agent, the harness writes it,
not the agent.

Files:

| Path | What it is |
|---|---|
| `remit.schema.json` | The form, as JSON Schema (draft 2020-12). A blind run can fill it as a tool's input |
| `examples/sphere.remit.json` | The sphere worked example, transcribed from blind rounds R3 and SN1 |
| `../shapes/surrogate_shapes.ttl` §C | The encoded form's vocabulary and SHACL shapes |
| `src/uofa_cli/remit.py` | `check`, `resolve`, `to_jsonld`; `reviewer_schema` (the reviewer's part alone, self-contained, for a blind run's answer format) and `merge` (owner's part plus reviewer's part, neither writing the other's fields) |
| `src/uofa_cli/expr.py` | The formula grammar for groups |

```bash
uofa remit check packs/surrogate/remit/examples/sphere.remit.json
uofa remit encode sphere.remit.json --id https://example.org/sphere/remit --into package.jsonld
uofa sign package.jsonld --key <key>      # encode changes the package; sign it again
```

`check` exits 1 on any error. An error means steps 4 to 7 cannot run on the form. An open item means they
can run and must report it where the result is read. Today there is one open item: a solver error stated
unknown. It is never read as zero.

## The eight gaps from the worked examples

Steps 4 to 7 ran on the sphere, airfoil and pipe on December 20, 2026, but eight things had to come from
outside the declarations (uqais, `studies/rq1-throwaway/steps4to7/README.md`). Each now has a typed field and
a rule that fails when it is missing or wrong.

| Gap | Section and field | Type | Rule (code) |
|---|---|---|---|
| 1. Edges, validity, held values and formulas were prose | E `groups[].expression`, `regimeEdges[].value`; R `validity[].min/max`; M `held.value` | Formula in a small grammar; numbers | Formula parses and reads only declared variables (E-GRP-01 to 03); edge and validity sit on a declared variable or group (E-REG-01, R-VAL-01); every input has a validity range (R-VAL-04); a sentence where a number goes fails the schema |
| 2. Names did not match data columns | R `dataColumns`, `inputs[].column`; M `variables[].column` | Identifier, or null for a missing input the data does not carry | Every column named is a data column (R-COL-01, M-COL-01); every surrogate input is bound (R-COL-03); a missing variable is not an input (M-COL-04) |
| 3. "Known at use" was conditional | M `knownAtUse`, citing I `atUseStatements[].id` | `known`, `unknown`, or `conditional` with a statement id | The cited statement exists (M-KAU-01). The owner's `holds` settles it |
| 4. How close counts as "at the held condition" | M `held.match` | `exact`, or `relative`/`absolute` with `within` | A held value in words matches exactly (M-HELD-02); a held, knowable variable has one (M-HELD-01) |
| 5. Which tolerance governs | T `value`, `errorKind`; T `proposed` | Number above 0, `relative` or `absolute` | The owner's governs; `proposed` is recorded and never read |
| 6. Solver error had no number | T `solverNumericalError` | Number at least 0, or `{"unknown": true}` | Unknown is allowed and reported open (T-OPEN-SOLVER); silence fails the schema |
| 7. Where use cases come from | I `useCasePopulation.strata` | Strata with shares and per-column ranges or values | Shares sum to 1 (I-POP-01); every column drawn is a data column (I-POP-02) |
| 8. Pipe: is the wall condition known at use | M `knownAtUse` = `conditional` on I statement P1 | As gap 3 | As gap 3 |

Four fields do not belong to one letter on their own, so each sits in the nearest section:

- **Solver error** sits in T: step 7 adds it to each route's bound, so it is part of the error the use accepts.
- **Case population** sits in I: where use cases come from is part of the declared use.
- **Held-condition match rule** sits in M: it says when a missing input counts as at its training value.
- **Variable-to-column binding** sits in R for inputs and in M for missing variables. The owner's list of data
  columns sits in R.

## What UofA already had, and what is new

Already there, and used: `uofa:intendedUse` (the intended-use statement); the surrogate pack's `minBound`,
`maxBound` and `coordinateName` (validity ranges and stratum draws); `prov:wasAttributedTo` a
`prov:SoftwareAgent` with a name and a version, and the `SoftwareAgentShape` that checks it (the reviewer's
attribution, as PhysMAP's external annotations already do).

Already there, and not enough on its own: the context of use carries `intendedUse` as one string, and a
package carries `modelRiskLevel` as one integer from 1 to 5. The V&V 40 examples also carry
`modelInfluence` and `decisionConsequence`, as words (Low, Medium, High). None of these is a tolerance
number, and nothing derives one from them. T's tolerance is new.

New, all in the surrogate pack: R's inputs bound to columns, E's groups and edges, M's missing variables,
I's at-use statements and population strata, T's tolerance and solver error, the formula grammar, and the
cross-field checks.

## Who signs

REMIT is attributed, not signed, when it is encoded. A package that carries one is sealed with
`uofa sign --as issuer` like any other measurement-side content. The owner's current call (Dec 21, 2026) is
option 1 below: the agent is named on REMIT, the issuer seal covers it, and his signed decision at the end is
the only human signature. That is his call for now, not a settled rule. In UofA's terms the choices are:

1. **Agent only.** REMIT stays attributed to the agent and is covered by the issuer seal, as PhysMAP's
   external annotations are. The engineer's signed decision at the end is the only human signature.
2. **Agent, then a person adopts it.** A person records a decision that names the REMIT and signs it with
   `uofa sign --as reviewer`. UofA's signing roles are closed at issuer and reviewer, and its rule is that a
   new relation is a new record type, never a new role, so adoption would be a record a reviewer signs.

Today the owner's sections (I, T and `dataColumns`) carry no attribution of their own; the package's own
attribution covers them.
