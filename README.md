# dagent — a DAG-based agent (and proof the architecture is intact)

> A **Planner** emits a typed graph of skill invocations. An **Executor** runs
> that graph — topologically, fanning out independent nodes **concurrently**. A
> **Critic** sits between a flagged producer and its successor and gates the
> result; when it fails, a unit-tested **recovery classifier** decides what to
> do and the Planner splices in a corrective subgraph. **Skills are data** — one
> YAML entry plus a prompt file — so adding one never touches the engine.
>
> No agent frameworks. Every cross-layer boundary is a Pydantic v2 contract.
> Every model step routes through one Gateway; a deterministic **mock gateway**
> lets the whole system run — and produce the real logs below — **with no API
> key**. The mock stands in for the *model only*: the Executor's concurrency,
> the SandboxExecutor's Python, and the Critic's recomputation all run for real,
> and every log line is tagged `source: "mock"`.

This is a **standalone, self-contained repo** (its own package, prompts, config,
tests, logs). It shares no code with the `travel-buddy` RAG agent — a separate,
earlier assignment; everything here stands on its own.

**Problem of choice:** a travel-planning assistant — compare destinations,
budget a multi-stop trip, compute flight distance/time, translate phrases. The
domain naturally exercises parallel fan-out (independent destinations), exact
computation (the Coder), and a checkable property (a budget that must add up and
fit).

---

## 0. Quickstart (no API key needed)

```bash
# from the repo root. Option A — plain pip (no uv needed):
pip install -r requirements.txt
python scripts/run_tests.py      # 13 unit tests
python scripts/run_suite.py       # all 10 queries, writes logs/

# Option B — uv (syncs pydantic + pyyaml from pyproject.toml automatically):
uv run python scripts/run_tests.py
uv run python scripts/run_suite.py

# one query at a time:
python -m dagent --file queries/parallel.txt
python -m dagent "Compare Tokyo, Lisbon and Reykjavik for a trip — give me a one-line take on each."
```

Mock is on by default. `DAGENT_MOCK=0` selects the live gateway (a documented
stub in this checkout — there is no working key; see `dagent/gateway.py`).

---

## 1. Architecture

```
                         agent_config.yaml  (skills = data: name + kind + description + prompt)
                                  │ load_catalogue
                                  ▼
   query ─► Planner ──Graph──► Executor ──per-node──► skill mechanism (by KIND, never by name)
            (gateway.plan)      │  topo waves; a wave    ├─ llm    → gateway.run_llm
                                │  runs CONCURRENTLY     ├─ coder  → gateway.run_code → SandboxExecutor (subprocess)
                                │                        └─ (terminal formatter → answer)
                                │
                                ├─ flagged producer? ─► Critic (recompute via SandboxExecutor) ─► verdict
                                │                          pass → successors proceed
                                │                          fail → recovery classifier → REPLAN/RETRY/ABORT
                                └─ REPLAN ─► Planner.recover ─► splice corrective subgraph, rewire, re-verify
```

| Layer | File | Contract it speaks |
| --- | --- | --- |
| Contracts | `dagent/schemas.py` | `Graph`, `GraphNode`, `NodeResult`, `CriticVerdict`, `RecoveryDecision` |
| Catalogue | `dagent/skills.py` | loads `agent_config.yaml`; `KNOWN_KINDS` = the closed set of mechanisms |
| Gateway | `dagent/gateway.py` + `dagent/mock_gateway.py` | one model substrate; mock is offline + honest |
| Planner | `dagent/planner.py` | query → `Graph`; failure → corrective subgraph; enforces DAG + caps |
| Executor | `dagent/executor.py` | topo waves, concurrency, critic-splice, recovery-splice |
| SandboxExecutor | `dagent/sandbox.py` | runs Coder Python in an isolated subprocess |
| Critic | `dagent/critic.py` | verifies a property by **recomputation** (no model self-grading) |
| Recovery | `dagent/recovery.py` | pure verdict → action classifier (unit-tested) |
| Orchestrator | `dagent/agent.py` | wiring + JSONL trace + human transcript |

Run `uv run python scripts/run_suite.py`; the table below is from a
representative run (wall-clock varies with machine load — bounds carry headroom).

```
query         iters/max     wall_ms/max       status  result
hello             1/1        252.01/1500          ok    PASS
A                 2/2        812.26/1500          ok    PASS
I                 3/3         842.4/2500          ok    PASS
J                 3/3        661.08/2000          ok    PASS
K                 4/4        857.96/2500          ok    PASS
parallel          4/4        921.41/2500          ok    PASS
critic_pass       6/6       1250.61/3500          ok    PASS
critic_fail       8/10      1479.76/4500          ok    PASS
coder             2/2        541.96/2500          ok    PASS
translate         2/2        510.51/2000          ok    PASS
BASE QUERIES (hello, A, I, J, K): PASS ✓
OVERALL: PASS ✓  (10/10)
```

Committed copy: [`logs/SUMMARY.txt`](logs/SUMMARY.txt).

---

## Part 1 — the five base queries (hello, A, I, J, K) pass within bounds

Each escalates the slice of architecture it exercises, and each is checked
against the iteration **and** wall-clock bound named alongside it in
[`queries/suite.json`](queries/suite.json).

| Q | Query file | What it exercises | Graph | iters ≤ | wall ≤ |
| --- | --- | --- | --- | --- | --- |
| hello | `queries/hello.txt` | smallest path | `formatter` | 1 | 1500ms |
| A | `queries/A.txt` | lookup + `${ref}` resolution | `facts → formatter` | 2 | 1500ms |
| I | `queries/I.txt` | exact compute in a chain | `facts → coder → formatter` | 3 | 2500ms |
| J | `queries/J.txt` | 2-way concurrency + join | `facts ∥ facts → formatter` | 3 | 2000ms |
| K | `queries/K.txt` | Critic on the happy path | `facts → coder [critic] → formatter` | 4 | 2500ms |

**Evidence:** `uv run python scripts/run_suite.py hello A I J K` →
transcripts `logs/transcript_{hello,A,I,J,K}.txt`, traces
`logs/trace_*.jsonl`. The suite asserts the bounds and exits non-zero on any
breach; `BASE QUERIES … PASS ✓` is printed only when all five pass verbatim.

---

## Part 2 — parallel fan-out (≥ 3 independent sub-tasks; wall-clock = max, not sum)

Query (`queries/parallel.txt`): *"Compare Tokyo, Lisbon and Reykjavik for a trip
— give me a one-line take on each."*

The Planner emits **three independent `facts` nodes** (no edges between them) and
one `formatter` that depends on all three. The Executor places the three in a
single wave and runs them concurrently. The three carry distinct simulated
latencies (0.2 / 0.4 / 0.6 s) so the proof is unambiguous — from
[`logs/transcript_parallel.txt`](logs/transcript_parallel.txt):

```
  topological layers: {fl, fr, ft}  ->  {reply}
  wave 0  [parallel x3]  wall=633.71ms   (max branch=601.17ms, sum=1204.12ms)  max<sum ✓
       - ft           wall=201.1ms
       - fl           wall=401.85ms
       - fr           wall=601.17ms
```

Layer wall-clock **634 ms ≈ the max branch (601 ms)** plus a little thread-pool
overhead — well under the **1204 ms sum** the three branches would take in
series. The suite check `assert_parallel` enforces `wall < 0.7·sum` **and**
`wall ≤ 1.3·max`. Unit test: `test_parallel_layer_walltime_is_max_not_sum` in
`tests/test_executor.py`.

---

## Part 3 — a Critic verdict: pass **and** fail across two runs, fail splices recovery

**Property:** `budget_fit` — a checkable property the Critic verifies *with the
tool available to it* (the same SandboxExecutor the Coder uses). It (1)
recomputes `sum(line_items)` in an independent sandboxed program, (2) checks the
recomputed sum equals the producer's claimed `total` (consistency), and (3)
checks `total ≤ budget` (constraint). See `dagent/critic.py`.

Same query, two budgets (`queries/critic_pass.txt` = \$2000, `critic_fail.txt`
= \$1200; the trip totals \$1530):

**Run 1 — PASS** ([`logs/transcript_critic_pass.txt`](logs/transcript_critic_pass.txt)):
```
CRITIC … budget   property=budget_fit  PASS ✓
       total 1530.0 within budget 2000.0; sum consistent
RECOVERY: none
```

**Run 2 — FAIL → recovery → corrected answer**
([`logs/transcript_critic_fail.txt`](logs/transcript_critic_fail.txt)):
```
CRITIC … budget        property=budget_fit  FAIL ✗ (budget_exceeded)
              total 1530.0 exceeds budget 1200.0 by 330.0
RECOVERY: budget (budget_exceeded) -> REPLAN: … -> spliced ['recovery_trim']; new producer 'recovery_trim'
CRITIC … recovery_trim property=budget_fit  PASS ✓
              total 1050.0 within budget 1200.0; sum consistent
FINAL ANSWER:
After trimming to fit your budget (dropped: Reykjavik (3n)):
• Tokyo (4n): $720
• Lisbon (3n): $330
Total $1050 vs budget $1200 — fits ✓.
```

The fail triggers the recovery classifier (`budget_exceeded → REPLAN`), the
Planner returns a corrective subgraph (`recovery_trim`, a Coder node that drops
the least-essential stops until it fits), the Executor splices it in, rewires the
formatter onto it, and the **re-spliced Critic passes** — a corrected, in-budget
answer. The suite asserts `expect_critic` (pass vs fail) and `expect_recovery`
(false vs true) for the two runs.

---

## Part 4 — the Coder skill (filled in), running real Python in the SandboxExecutor

`prompts/coder.md` is a complete prompt (not a stub): it specifies the
SandboxExecutor contract — stdlib only, read `INPUTS`, print one JSON object,
be deterministic. The `coder` mechanism in the Executor calls `gateway.run_code`
to get Python and runs it in `dagent/sandbox.py` (isolated subprocess: `python
-I`, scrubbed env, temp cwd, timeout, inputs handed in as base64 JSON on argv).

Query (`queries/coder.txt`) — a computation the Formatter cannot reliably produce
from text: *great-circle distance JFK→LHR + flight time.* From
[`logs/transcript_coder.txt`](logs/transcript_coder.txt) the emitted Python uses
the haversine formula (`math.radians/asin/sqrt`) and the sandbox returns:

```
stdout: {"origin": "JFK", "dest": "LHR", "distance_km": 5540.0, … "flight_time_hm": "6h 39m"}
FINAL ANSWER:
JFK→LHR is about 5540.0 km (great-circle). At 900 km/h cruise plus 30 min taxi/climb,
the flight runs roughly 6h 39m (399 min).
```

A text-only Formatter would approximate or hallucinate that number; the Coder
makes it exact and auditable (the program is printed in the transcript).
Query I also uses the Coder inside a chain (`facts → coder → formatter`).

---

## Part 5 — a new skill the catalogue didn't cover (no orchestrator change)

Added `translator` (`prompts/translator.md` + one entry in
[`agent_config.yaml`](agent_config.yaml)). It is `kind: llm` — the same generic
mechanism `facts`/`formatter` use — so the **Executor, Planner and orchestrator
were not modified**: the entire change is a YAML edit and a prompt file.

Query (`queries/translate.txt`) → [`logs/transcript_translate.txt`](logs/transcript_translate.txt):
```
FINAL ANSWER:
Here are your phrases in French:
• Where is the train station? → Où est la gare ?
• Thank you → Merci
• One coffee, please → Un café, s'il vous plaît
```

**Reportable nuance (per the rules):** the orchestrator needed **no** change.
The *deterministic mock gateway* — which stands in for the model — does carry a
scripted output for `translator` (a live model would derive it from the prompt,
needing no code). The engine-level genericity is proven independently by
`test_new_skill_runs_without_executor_change` (`tests/test_executor.py`): a
brand-new skill `haiku` runs through the real Executor with a stub gateway and
**zero** Executor edits, because dispatch is purely by `kind`
(`test_executor_dispatches_only_by_known_kinds`).

---

## Part 6 — YouTube demo

I cannot record or upload video. The demo is a manual screen-recording of the
commands below, which surface all five parts on screen. Suggested ~3-minute run
of show (each command's output is the on-screen evidence):

1. **Parts 1–5 at once:** `uv run python scripts/run_suite.py` → the
   PASS table (Part 1 bounds, Part 2/3/4/5 rows).
2. **Part 2:** `… -m dagent --file queries/parallel.txt` → the
   `wave 0 [parallel x3] … max<sum ✓` line.
3. **Part 3:** run `critic_pass.txt` then `critic_fail.txt` back to back → the
   `PASS ✓` verdict, then the `FAIL ✗ → REPLAN → recovery_trim → PASS ✓` and the
   corrected answer.
4. **Part 4:** run `coder.txt` → the printed haversine program + exact 5540 km / 6h 39m.
5. **Part 5:** run `translate.txt` → the French translations.
6. **Architecture:** `uv run python scripts/run_tests.py` → 13/13,
   including the recovery classifier and "new skill needs no Executor change".

> **▶️ Paste the unlisted YouTube link here once recorded.**

---

## Part 7 — README with results via logs

This file. Every claim above links to a committed artifact under
[`logs/`](logs/): a human-readable `transcript_<q>.txt` and a machine-readable
`trace_<q>.jsonl` for each query, plus `SUMMARY.txt`. Regenerate them all with
`uv run python scripts/run_suite.py`.

---

## Architectural rules — how each is honored

- **Skills are YAML entries plus prompts.** `agent_config.yaml` + `prompts/*.md`;
  loaded by `dagent/skills.py`. The Planner sees only `name + description`.
- **Planner emits the graph; Executor runs it; Critic sits between a flagged
  producer and its successor.** `planner.plan` → `Graph`; `Executor.run` schedules
  it; a producer with `critic: <property>` is verified by `_critic_and_recovery`
  *before* any successor consumes it.
- **Recovery classifier keeps passing its unit tests.** `dagent/recovery.py` is a
  pure function; `tests/test_recovery.py` (7 tests) covers every verdict kind,
  including fail-closed for unmapped kinds. Run after any change.
- **Adding a skill is a YAML edit + a prompt file; touching the Executor for
  anything but a new generic *mechanism* is a bug.** The Executor dispatches by
  `kind` over the closed `KNOWN_KINDS` set and never names a skill. `translator`
  (Part 5) needed no Executor change. A genuinely new *kind* (a new mechanism) is
  the one reportable reason to edit the Executor — and `SkillSpec` rejects unknown
  kinds with a message saying exactly that.

---

## Honest status

- ✅ **Architecture** — typed contracts, Planner→Executor→Critic, recovery
  classifier + 13 unit tests, skills-as-data, one Gateway, no regex on model
  output. All green offline.
- ✅ **Parts 1–5** — 10/10 queries pass within named bounds; parallel layer
  proven max-not-sum; Critic proven pass+fail+recovery; Coder runs real
  sandboxed Python; new skill added with no engine change. Logs committed.
- ✅ **Part 7** — this README, backed by `logs/`.
- ⏳ **Part 6 (YouTube)** — manual recording step; commands listed, link to be
  pasted after recording.
- ℹ️ **Live LLM** — no working LLM key is wired in this checkout, so the model
  layer runs through the honest deterministic mock (every log line tagged
  `source: "mock"`).
  `dagent/gateway.py` shows the live wiring point; drop in a key and set
  `DAGENT_MOCK=0` to route the same prompts to a real provider.
```
