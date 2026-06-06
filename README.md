# dagent — a DAG-based agent

**dagent answers a question by first *planning* a small workflow, then *running*
it, *checking* the result, and *fixing* it if the check fails.**

The workflow is a **graph** (a DAG — directed acyclic graph): each box is one
step, arrows are "this step needs that step's output first." Steps that don't
depend on each other run **at the same time**. A built-in **Critic** can inspect
a step's output and reject it; when that happens the agent automatically
**re-plans** to repair the answer.

It runs **offline with no API key** (see [Is the AI real?](#3-is-the-ai-real--whats-real-vs-simulated)),
and every claim in this README is backed by a committed log file under
[`logs/`](logs/) that you can regenerate in one command.

> This is a **standalone repo**. It shares no code with the `travel-buddy` RAG
> agent (a separate, earlier project) — everything needed is here.

---

## Contents

1. [What is this?](#1-what-is-this)
2. [See it in action](#2-see-it-in-action) — one question, start to finish
3. [Is the AI real?](#3-is-the-ai-real--whats-real-vs-simulated)
4. [Quickstart](#4-quickstart)
5. [Repository map](#5-repository-map)
6. [Core concepts (glossary)](#6-core-concepts-glossary)
7. [Architecture](#7-architecture)
8. [The assignment, part by part (1–7)](#8-the-assignment-part-by-part)
9. [Architectural rules — how each is honored](#9-architectural-rules--how-each-is-honored)
10. [Status & FAQ](#10-status--faq)

---

## 1. What is this?

Most "AI agents" are a single loop: think → act → think → act. **dagent is
different** — it separates *deciding what to do* from *doing it*:

- a **Planner** reads your question and writes a **plan** (a graph of steps);
- an **Executor** runs that graph — independent steps run **in parallel**;
- a **Critic** can be placed on any step to **verify** its output is correct;
- if the Critic rejects a step, a **recovery** routine asks the Planner for a
  **fix** and splices it into the running graph.

The capabilities the Planner can use are called **skills**, and skills are just
**data**: one entry in [`agent_config.yaml`](agent_config.yaml) plus a prompt
file in [`prompts/`](prompts/). Adding a new skill never requires touching the
engine.

**The example problem** is a travel assistant — compare destinations, budget a
multi-stop trip, compute a flight's distance/time, translate phrases — but the
engine itself knows nothing about travel. Swap the skills and it does something
else.

---

## 2. See it in action

You ask (this is [`queries/critic_fail.txt`](queries/critic_fail.txt), verbatim):

> *"Plan a 3-stop trip: 4 nights in Tokyo, 3 nights in Lisbon, 3 nights in
> Reykjavik. My total budget is **$1200**. Give me the cost breakdown and confirm
> it fits."*

Here is everything that happens — the five stages are dagent's whole lifecycle:

```
① PLAN  — the Planner writes this graph (an arrow means "needs this first"):

            facts: Tokyo      ╮
            facts: Lisbon     ┝──►  coder  ──►  [ Critic: ≤ $1200? ]  ──►  formatter  ──►  answer
            facts: Reykjavik  ╯    (sum costs)
            └ the 3 lookups have no dependencies, so they run at the same time ┘

② RUN   — the 3 lookups run concurrently; the coder sums them →  $1530
③ CHECK — the Critic re-computes the sum itself and compares to the budget:
              $1530 > $1200   →  FAIL (over budget by $330)
④ FIX   — recovery kicks in: the Planner returns a repair step ("drop the last
          stop"), the Executor splices it in → Reykjavik removed → $1050.
          The Critic re-checks:  $1050 ≤ $1200  →  PASS
⑤ ANSWER:
          After trimming to fit your budget (dropped: Reykjavik (3n)):
          • Tokyo (4n): $720
          • Lisbon (3n): $330
          Total $1050 vs budget $1200 — fits ✓.
```

If you instead give a budget of **$2000** ([`queries/critic_pass.txt`](queries/critic_pass.txt)),
the Critic passes on the first try and no recovery happens. **Same query, two
budgets — one passes, one fails and self-corrects.** Full logs:
[`logs/transcript_critic_fail.txt`](logs/transcript_critic_fail.txt),
[`logs/transcript_critic_pass.txt`](logs/transcript_critic_pass.txt).

---

## 3. Is the AI real? — what's real vs. simulated

Fair question, and the answer is precise. There is **no working LLM key** in this
checkout, so the *model's decisions* are produced by a **deterministic mock**
that stands in for the model. **Everything the model does not do runs for real.**

| Part of the system | In this repo | With a real model |
| --- | --- | --- |
| The model's *decisions* (the plan, the Python source text, the translations) | **scripted** by a deterministic mock | a real LLM, via the Gateway |
| Parallel scheduling & timing | **real** | real |
| The Coder's Python actually executing (SandboxExecutor) | **real** subprocess | real |
| The Critic's verification (it re-computes the numbers) | **real** | real |
| The logs | **real**, every line tagged `source: "mock"` | tagged `source: "live"` |

So the *architecture* — the thing this project is about — is exercised
end-to-end for real. The mock only removes the network dependency so anyone can
reproduce the results. To use a real model, implement the live Gateway in
[`dagent/gateway.py`](dagent/gateway.py) (the wiring point is documented there)
and set `DAGENT_MOCK=0`. **The prompts in [`prompts/`](prompts/) are written for
a real model** — they are not throwaway stubs.

---

## 4. Quickstart

No API key needed. From the repo root:

```bash
# Option A — plain pip (works anywhere):
python -m venv .venv && source .venv/bin/activate     # optional but recommended
pip install -r requirements.txt
python scripts/run_tests.py      # 13 unit tests
python scripts/run_suite.py       # runs all 10 queries, writes logs/, checks bounds

# Option B — uv (installs pydantic + pyyaml automatically from pyproject.toml):
uv run python scripts/run_tests.py
uv run python scripts/run_suite.py

# run a single query yourself:
python -m dagent --file queries/parallel.txt
python -m dagent "Compare Tokyo, Lisbon and Reykjavik for a trip — give me a one-line take on each."
```

`run_suite.py` prints a PASS/FAIL table and exits non-zero if anything is off, so
it doubles as the project's test of record. Expected output (a representative
run — exact milliseconds vary by machine):

```
query         iters/max     wall_ms/max       status  result
hello             1/1        261.74/1500          ok    PASS
A                 2/2         811.7/1500          ok    PASS
I                 3/3        704.64/2500          ok    PASS
J                 3/3        658.63/2000          ok    PASS
K                 4/4         779.1/2500          ok    PASS
parallel          4/4        854.65/2500          ok    PASS
critic_pass       6/6       1199.58/3500          ok    PASS
critic_fail       8/10      1704.19/4500          ok    PASS
coder             2/2        551.56/2500          ok    PASS
translate         2/2        505.13/2000          ok    PASS
BASE QUERIES (hello, A, I, J, K): PASS ✓
OVERALL: PASS ✓  (10/10)
```

> **Reading the table:** `iters` = how many graph steps actually ran (including
> Critic and recovery steps); `wall_ms` = real elapsed milliseconds. Each `/max`
> is the budget for that query (defined in [`queries/suite.json`](queries/suite.json)).
> A query passes only if it stays under **both** budgets and ends `ok`.

Committed copy of the table: [`logs/SUMMARY.txt`](logs/SUMMARY.txt).

---

## 5. Repository map

```
dag-agent/
├── README.md                ← you are here
├── agent_config.yaml        ← the SKILL CATALOGUE (skills = data: name + kind + description + prompt)
├── pyproject.toml           ← dependencies for `uv`
├── requirements.txt         ← dependencies for `pip`
│
├── dagent/                  ← the agent — one file per responsibility
│   ├── schemas.py           ← typed contracts every layer speaks (Graph, GraphNode, CriticVerdict, …)
│   ├── skills.py            ← loads agent_config.yaml; defines the closed set of mechanism KINDS
│   ├── gateway.py           ← the single place model calls go (with a live-model stub)
│   ├── mock_gateway.py      ← deterministic, offline stand-in for the model
│   ├── planner.py           ← question → graph; Critic failure → corrective subgraph
│   ├── executor.py          ← runs the graph: parallel waves, Critic-splice, recovery-splice
│   ├── sandbox.py           ← runs Coder-emitted Python in an isolated subprocess
│   ├── critic.py            ← verifies a property by RE-COMPUTING it (never asks the model)
│   ├── recovery.py          ← pure "verdict → action" classifier (the unit-tested one)
│   ├── agent.py             ← orchestrator + logging (writes the trace + transcript)
│   └── __main__.py          ← CLI:  python -m dagent "..."
│
├── prompts/                 ← one prompt file per skill (planner, facts, coder, critic, formatter, translator)
├── queries/                 ← the example queries + their bounds
│   ├── hello.txt A.txt I.txt J.txt K.txt          ← the five base queries
│   ├── parallel.txt critic_pass.txt critic_fail.txt coder.txt translate.txt
│   └── suite.json           ← per-query iteration + wall-clock budgets
├── scripts/
│   ├── run_suite.py         ← run every query, write logs/, check all bounds & assertions
│   └── run_tests.py         ← run the 13 unit tests (no pytest required)
├── tests/
│   ├── test_recovery.py     ← the recovery-classifier unit tests (7)
│   └── test_executor.py     ← parallelism / ordering / genericity invariants (6)
└── logs/                    ← COMMITTED PROOF: transcript_*.txt (human) + trace_*.jsonl (machine) + SUMMARY.txt
```

---

## 6. Core concepts (glossary)

Everything in this README is built from these terms:

- **Skill** — a capability the agent can use (look up facts, run code, translate,
  write the final answer). Defined as *data*: one YAML entry + one prompt file.
- **Kind** — *how* a skill runs, chosen from a fixed set of four mechanisms:
  `llm` (a model call returning JSON), `coder` (a model call returning Python
  that the sandbox runs), `critic` (a verifier), `meta` (the Planner itself). The
  Executor decides what to do **by kind, never by skill name** — that's why new
  skills need no engine change.
- **Graph / node / edge** — the plan. A **node** is one skill call; an **edge**
  (`depends_on`) means "run that node first." Because it's a DAG, there are no
  cycles.
- **Planner** — turns your question into the graph (and, during recovery, a
  patch to the graph).
- **Executor** — runs the graph. It repeatedly finds every node whose
  dependencies are done and runs them together.
- **Wave / fan-out** — a set of nodes with no dependencies between them, run
  **concurrently**. A wave's wall-clock is the *slowest* node, not the sum.
- **Critic** — an automatic checker the Planner can attach to a node. It sits
  **between that node and whatever uses its output**, verifies one property, and
  returns pass/fail. It verifies by **re-computation**, so it never just asks a
  model to grade itself.
- **Recovery classifier** — a small pure function: given a Critic failure, it
  decides the action (`REPLAN` / `RETRY` / `ABORT` / `ACCEPT`).
- **Splice** — inserting nodes into the *already-running* graph. Both the Critic
  and a recovery fix are spliced in by the Executor.
- **Gateway** — the one module all model calls pass through. The **mock gateway**
  makes those calls deterministic and offline.
- **iterations / wall-clock** — the two budgets each query is held to:
  *iterations* = number of nodes executed (Critic and recovery nodes included);
  *wall-clock* = real elapsed time.

---

## 7. Architecture

```
                    agent_config.yaml   (skills = data: name + kind + description + prompt)
                            │  load_catalogue()
                            ▼
   question ─► Planner ──Graph──► Executor ──per node──► run the node BY ITS KIND (never by name):
              (gateway.plan)        │   runs each wave        ├─ llm    → gateway.run_llm  → JSON
                                    │   of independent        ├─ coder  → gateway.run_code → SandboxExecutor (subprocess)
                                    │   nodes CONCURRENTLY     └─ (the terminal formatter node → the answer)
                                    │
                                    ├─ node flagged for a Critic?
                                    │     └─► Critic re-computes & verifies ─► verdict
                                    │             pass → the node's successors may run
                                    │             fail → recovery classifier → REPLAN / RETRY / ABORT
                                    └─ REPLAN → Planner.recover() → splice a corrective subgraph, rewire, re-verify
```

Each layer is one small file with one job:

| Layer | File | What it does |
| --- | --- | --- |
| Contracts | `dagent/schemas.py` | the typed objects passed between layers: `Graph`, `GraphNode`, `NodeResult`, `CriticVerdict`, `RecoveryDecision` |
| Catalogue | `dagent/skills.py` | loads `agent_config.yaml`; `KNOWN_KINDS` is the closed set of mechanisms |
| Gateway | `dagent/gateway.py` + `dagent/mock_gateway.py` | the single model substrate; the mock is offline + honest |
| Planner | `dagent/planner.py` | question → `Graph`; failure → corrective subgraph; enforces "is a DAG" + size caps |
| Executor | `dagent/executor.py` | topological waves, concurrency, Critic-splice, recovery-splice |
| Sandbox | `dagent/sandbox.py` | runs the Coder's Python in an isolated subprocess (`python -I`, scrubbed env, temp dir, timeout) |
| Critic | `dagent/critic.py` | verifies a property by re-computation (no model self-grading) |
| Recovery | `dagent/recovery.py` | pure `verdict → action` classifier (unit-tested) |
| Orchestrator | `dagent/agent.py` | wires it together; writes the JSONL trace + human transcript |

**Why a graph instead of a loop?** Because a graph makes independent work
explicit (so it runs in parallel), makes the plan inspectable *before* it runs,
and lets the Critic sit on one specific edge — none of which a single
think-act loop gives you cleanly.

---

## 8. The assignment, part by part

This project was built to a 7-part assignment. Each part below names the
requirement, then points at the exact command and committed log that proves it.

### Part 1 — five base queries (`hello, A, I, J, K`) pass within named bounds

These are the regression suite; each one exercises a bit more of the engine, and
each must finish within the iteration **and** wall-clock budget named beside it
in [`queries/suite.json`](queries/suite.json).

| Query | What it exercises | The graph it plans | iters ≤ | wall ≤ |
| --- | --- | --- | --- | --- |
| `hello` | the smallest path | `formatter` | 1 | 1500ms |
| `A` | one lookup + reference resolution | `facts → formatter` | 2 | 1500ms |
| `I` | exact computation inside a chain | `facts → coder → formatter` | 3 | 2500ms |
| `J` | two steps running concurrently, then a join | `facts ∥ facts → formatter` | 3 | 2000ms |
| `K` | a Critic on the *happy path* (it passes) | `facts → coder [critic] → formatter` | 4 | 2500ms |

**Prove it:** `python scripts/run_suite.py hello A I J K` →
`logs/transcript_{hello,A,I,J,K}.txt`. The line `BASE QUERIES … PASS ✓` prints
only when all five pass within bounds.

### Part 2 — parallel fan-out (≥ 3 independent steps; wall-clock = max, not sum)

Query [`queries/parallel.txt`](queries/parallel.txt): *"Compare Tokyo, Lisbon and
Reykjavik … one-line take on each."* The Planner emits **three independent
`facts` nodes** plus one `formatter` that depends on all three. The Executor runs
the three in a single concurrent wave. They carry deliberately different
latencies (0.2 / 0.4 / 0.6 s) so the result is unmistakable — from
[`logs/transcript_parallel.txt`](logs/transcript_parallel.txt):

```
  topological layers: {fl, fr, ft}  ->  {reply}
  wave 0  [parallel x3]  wall=601.86ms   (max branch=601.05ms, sum=1207.6ms)  max<sum ✓
       - ft           wall=201.48ms
       - fl           wall=405.07ms
       - fr           wall=601.05ms
```

The whole wave took **~602 ms — the slowest branch — not the ~1208 ms** the three
would take one after another. The suite enforces `wall < 0.7 × sum` **and**
`wall ≤ 1.3 × max`; the unit test is `test_parallel_layer_walltime_is_max_not_sum`.

### Part 3 — a Critic verdict: pass **and** fail across two runs; fail triggers recovery

**The property checked, `budget_fit`:** the Critic (1) re-computes
`sum(line_items)` by running its *own* small program in the SandboxExecutor,
(2) checks that sum equals the producer's claimed `total` (consistency), and
(3) checks `total ≤ budget` (the constraint). See [`dagent/critic.py`](dagent/critic.py).
It is a property the Critic can *actually verify with the tool it has* (the
sandbox), not a vibe check.

Same query, two budgets (the trip totals **$1530**):

- **$2000 → PASS**, no recovery ([`logs/transcript_critic_pass.txt`](logs/transcript_critic_pass.txt)):
  `budget property=budget_fit PASS ✓ — total 1530.0 within budget 2000.0`
- **$1200 → FAIL → recovery → corrected answer** ([`logs/transcript_critic_fail.txt`](logs/transcript_critic_fail.txt)):

```
CRITIC  budget        budget_fit  FAIL ✗ (budget_exceeded)  — total 1530.0 exceeds budget 1200.0 by 330.0
RECOVERY  budget (budget_exceeded) -> REPLAN -> spliced ['recovery_trim']; new producer 'recovery_trim'
CRITIC  recovery_trim budget_fit  PASS ✓  — total 1050.0 within budget 1200.0
FINAL ANSWER:  After trimming to fit your budget (dropped: Reykjavik (3n)): Tokyo $720, Lisbon $330. Total $1050 — fits ✓.
```

The failure is classified `budget_exceeded → REPLAN`; the Planner returns a
repair step (`recovery_trim`, which drops the least-essential stops until it
fits); the Executor splices it in, rewires the formatter onto it, and the
**re-spliced Critic passes**. That is the Critic sitting *between a flagged
producer and its successor*, and a recovery being *spliced* into the live graph.

### Part 4 — the Coder skill, running real Python in the SandboxExecutor

[`prompts/coder.md`](prompts/coder.md) is a full prompt (not a stub): stdlib
only, read inputs from an injected `INPUTS` dict, print one JSON object, be
deterministic. The Executor's `coder` mechanism gets that Python from the Gateway
and runs it in [`dagent/sandbox.py`](dagent/sandbox.py) — an isolated subprocess.

Query [`queries/coder.txt`](queries/coder.txt) needs a number the Formatter could
only guess at — the **great-circle distance JFK→LHR and the flight time**. From
[`logs/transcript_coder.txt`](logs/transcript_coder.txt), the emitted program uses
the haversine formula and the sandbox returns:

```
stdout: {"origin": "JFK", "dest": "LHR", "distance_km": 5540.0, … "flight_time_hm": "6h 39m"}
FINAL ANSWER:
JFK→LHR is about 5540.0 km (great-circle). At 900 km/h cruise plus 30 min taxi/climb,
the flight runs roughly 6h 39m (399 min).
```

A text-only model would approximate or hallucinate that figure; the Coder makes
it **exact and auditable** — the actual program is printed in the transcript.

### Part 5 — a brand-new skill, added with **no engine change**

`translator` was added to the catalogue: one entry in
[`agent_config.yaml`](agent_config.yaml) + [`prompts/translator.md`](prompts/translator.md).
It is `kind: llm` — the same mechanism `facts` and `formatter` use — so the
**Planner, Executor and orchestrator were not modified at all**.

Query [`queries/translate.txt`](queries/translate.txt) →
[`logs/transcript_translate.txt`](logs/transcript_translate.txt):

```
FINAL ANSWER:
Here are your phrases in French:
• Where is the train station? → Où est la gare ?
• Thank you → Merci
• One coffee, please → Un café, s'il vous plaît
```

**Honest footnote (the assignment asks for any caveat to be reported):** the
orchestrator needed no change, but the *mock gateway* carries a scripted output
for `translator` because it stands in for the model (a real model would derive
it from the prompt). The engine-level genericity is proven independently by
`test_new_skill_runs_without_executor_change`: a never-before-seen skill runs
through the **real** Executor with zero engine edits, because dispatch is purely
by `kind`.

### Part 6 — YouTube demo

A video can't be recorded from here. The demo is a screen recording of the
commands below; each command's terminal output **is** the on-screen evidence:

1. **All parts at once:** `python scripts/run_suite.py` → the green PASS table.
2. **Part 2:** `python -m dagent --file queries/parallel.txt` → the
   `wave 0 [parallel x3] … max<sum ✓` line.
3. **Part 3:** run `critic_pass.txt`, then `critic_fail.txt` → a `PASS ✓`, then a
   `FAIL ✗ → REPLAN → recovery_trim → PASS ✓` with the corrected answer.
4. **Part 4:** `python -m dagent --file queries/coder.txt` → the haversine
   program + the exact 5540 km / 6h 39m.
5. **Part 5:** `python -m dagent --file queries/translate.txt` → the translations.
6. **Architecture:** `python scripts/run_tests.py` → 13/13 unit tests.

> **▶️ Paste the unlisted YouTube link here once recorded.**

### Part 7 — this README, backed by logs

Every claim above links to a committed artifact in [`logs/`](logs/): a readable
`transcript_<query>.txt` and a machine-readable `trace_<query>.jsonl` per query,
plus `SUMMARY.txt`. Regenerate them all with `python scripts/run_suite.py`.

---

## 9. Architectural rules — how each is honored

The assignment imposes four structural rules. Each is enforced, not just claimed:

- **Skills are YAML entries plus prompts.** Defined in `agent_config.yaml` +
  `prompts/*.md`, loaded by `dagent/skills.py`. The Planner is shown only each
  skill's `name + description` — nothing about its internals.
- **Planner emits the graph; Executor runs it; the Critic sits between a flagged
  producer and its successor.** `planner.plan()` returns a `Graph`;
  `Executor.run()` schedules it; a node carrying `critic: <property>` is verified
  by the Executor *before* any successor may consume its output.
- **The recovery classifier keeps passing its unit tests.** `dagent/recovery.py`
  is a pure function; `tests/test_recovery.py` (7 tests) covers every verdict
  kind, including failing *closed* (→ ABORT) for any unmapped kind so it can never
  loop. Re-run it after any change.
- **Adding a skill is a YAML edit + a prompt file; editing the Executor for
  anything but a new generic *mechanism* is a bug.** The Executor dispatches over
  the closed `KNOWN_KINDS` set and never names a skill. Part 5's `translator`
  needed no Executor change. The *only* legitimate reason to edit the Executor is
  introducing a brand-new **kind** (mechanism) — and `skills.py` rejects an
  unknown kind with an error that says exactly that.

---

## 10. Status & FAQ

**Status**

- ✅ **Architecture** — typed contracts, Planner → Executor → Critic, a
  unit-tested recovery classifier, skills-as-data, one Gateway, no regex on model
  output (the engine has zero `re` usage). 13/13 unit tests pass, offline.
- ✅ **Parts 1–5** — 10/10 queries pass within their named bounds: parallel layer
  proven max-not-sum, Critic proven pass + fail + recovery, Coder runs real
  sandboxed Python, new skill added with no engine change. Logs committed.
- ✅ **Part 7** — this README, every claim backed by `logs/`.
- ⏳ **Part 6 (YouTube)** — manual recording step; commands listed above, link to
  be pasted after recording.

**FAQ**

- **Is the LLM faked?** The model's *decisions* are scripted by a deterministic
  mock so the project runs offline; everything else (scheduling, the sandboxed
  Python, the Critic's re-computation, all timing) runs for real, and every log
  line says `source: "mock"`. See [§3](#3-is-the-ai-real--whats-real-vs-simulated).
- **How do I use a real model?** Implement the live Gateway in
  `dagent/gateway.py` (the wiring point is documented) and set `DAGENT_MOCK=0`.
  The prompts are already written for a real model.
- **Does it need internet or an API key?** No.
- **How do I add a capability?** Add one entry to `agent_config.yaml` and a prompt
  file — no engine code. (That's exactly Part 5.)
- **Why "DAG-based" rather than a normal agent loop?** A graph runs independent
  steps in parallel, can be inspected before it runs, and lets the Critic gate a
  single specific step — see the end of [§7](#7-architecture).
```
