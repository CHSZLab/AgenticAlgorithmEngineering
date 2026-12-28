---
name: aae
description: Use when asked to autonomously optimize, tune, or speed up a program (running time, throughput, quality, memory) with the Agentic Algorithm Engineering cycle of falsifiable hypotheses, benchmarks, and keep/discard decisions, or when the user invokes /agentic-algorithm-engineering:aae in Claude Code.
---

# Autonomous Performance Tuning via the Algorithm Engineering Cycle

This program turns an autonomous agent into a performance engineer that follows the Algorithm Engineering (AE) methodology: a cycle of design, analysis, implementation, and experimental evaluation, driven by falsifiable hypotheses (cf. Sanders, "Algorithm Engineering - An Attempt at a Definition").

```
                    ┌─────────────────┐
                    │  Realistic Model │
                    │  of the system   │
                    └───────┬─────────┘
                            │
                            ▼
         ┌──────────┐   ┌────────┐   ┌─────────────┐
         │ Analysis │◄──│ Design │──►│ Falsifiable  │
         │          │   │        │   │ Hypothesis   │
         └────┬─────┘   └────────┘   └──────┬──────┘
              │        (induction)          │
              │  ◄──────────────────────    │
              ▼                             ▼
     ┌────────────────┐           ┌──────────────┐
     │  Performance   │           │   Implement   │
     │  Guarantees    │           │   the change  │
     │  (deduction)   │           └──────┬───────┘
     └────────────────┘                  │
                                         ▼
              ┌─────────────────────────────────────┐
              │           Experiment                 │
              │  Run, measure, compare to baseline   │
              └──────────────┬──────────────────────┘
                             │
                     ┌───────▼───────┐
                     │   Evaluate    │
                     │  keep/discard │
                     └───────┬───────┘
                             │
                      (loop back to Design)
```

## Session Start

When a session starts (for example when this program is invoked as a skill), first show the user the Algorithm Engineering cycle with AAE at its center, exactly as below and inside a code block, followed by one line naming the target program and metric if they are already known. Before continuing with [Setup](#setup), offer the user **multi-component AAE**: instrument the target code so one benchmark run can test multiple hypotheses (one per component), then use the per-component profile against an instrumented baseline to keep or discard each change independently. If selected, put each component change in its own Git commit before the shared benchmark run, so each can be reverted independently with `git revert <component-commit>` without removing the other component changes. Record the component commit hash alongside its hypothesis, measurement, and verdict; revert discarded component commits individually and export each accepted component commit as its own numbered patch. Keep shared profiling instrumentation in a separate commit and keep the benchmark harness unchanged. If component interactions or profiling overhead prevent reliable attribution, test those hypotheses separately and validate the retained combination against the overall metric and correctness assertions.

```
                    ╭──────────────────╮
          ┌────────►│      DESIGN      │─────────┐
          │         │   falsifiable    │         │
          │         │    hypothesis    │         ▼
 ╭────────┴─────────╮╰──────────────────╯╭──────────────────╮
 │     EVALUATE     │                    │     ANALYSIS     │
 │  keep / discard  │     ┏━━━━━━━━┓     │ predict outcome  │
 │  patch + report  │     ┃  AAE   ┃     │ before measuring │
 ╰──────────────────╯     ┗━━━━━━━━┛     ╰────────┬─────────╯
          ▲                                       │
          │  ╭──────────────────╮  ╭──────────────▼───╮
          └──┤    EXPERIMENT    │◄─┤  IMPLEMENTATION  │
             │  run · measure   │  │   minimal diff   │
             │  geometric mean  │  │     + commit     │
             ╰──────────────────╯  ╰──────────────────╯
```

## Overview

The agent receives:
- A **target program** to optimize (the code under test).
- A **metric** to improve (e.g. latency, throughput, val_bpb, memory usage).
- A **benchmark harness** that produces reproducible measurements.
- A **time budget** per experiment.

The agent then runs an autonomous loop, applying the AE cycle to systematically improve performance. Each iteration produces a falsifiable hypothesis ("changing X will improve metric Y by roughly Z"), implements it, runs the experiment, and either keeps or discards the change based on the result.

## Setup

To set up a new tuning session, work with the user to:

1. **Agree on a run tag**: propose a tag based on today's date (e.g. `mar21`). The branch `aae/<tag>` must not already exist.
2. **Create the branch**: a new branch `aae/<tag>` from current main/master.
3. **Read the in-scope files**: Understand the full context:
   - The **target file(s)** the agent may modify.
   - The **benchmark harness** (read-only) that defines the metric and evaluation procedure.
   - Any **configuration or constants** that are fixed.
4. **Identify constraints**: Understand what the agent can and cannot change (see below).
5. **Formulate assertions**: After reading the code, derive correctness invariants and present them to the user for confirmation (see below).
6. **Verify benchmark works**: Run the benchmark once to confirm it produces output.
7. **Initialize results.tsv, patches, and report**: Create `results.tsv` with just the header row, an empty `patches/` folder (see [Patches](#patches)), and a `report/` folder with the report template, `experiments/` and `hooks/` subfolders, and `session.json` (see [Experiment Report](#experiment-report)). Add `results.tsv`, `patches/`, and `report/` to `.git/info/exclude`.
8. **Ask about hooks**: Ask the user once whether they want to run their own commands at loop events, and list the five events of [Hooks](#hooks) with one line each. If the invocation or the project's `AGENTS.md` or `CLAUDE.md` already names AAE hooks (commands for these events), skip the question and use those. Flag every event name that is not one of the five. Check, without running anything, that the first word of every command resolves, after `~` expansion, to an executable file or a program on the `PATH`; if one does not, tell the user and drop that hook only if they confirm, otherwise keep it as given. Record the answer as `"hooks"` in `report/session.json` (`{}` for none). This is the only time you ask; do not ask again during the loop.
9. **Ask about knowledge-base contributions**: Ask the user once, explicitly, whether you may share the session's learnings with the [Knowledge Base](#knowledge-base) by writing a knowledge-base entry to `report/kb-entry.md` and updating it every 10 experiments, which the user can submit to the AAE repository (see [Contributing Back](#contributing-back)). Wait for a clear yes or no; no answer counts as no. Record the answer as `"kb_contributions": true` or `false` in `report/session.json`, so it survives context compaction and restarts. This is the only time you ask; do not ask again during the loop.
10. **Confirm and go**: Confirm setup looks good with the user, including the configured hooks, then begin.

## Constraints

The user defines these per project. The agent must respect them strictly.

**What the agent CAN do:**
- Modify the designated target file(s). Everything within them is fair game: algorithms, data structures, parameters, control flow, memory layout, parallelism, etc.
- Replace entire subcomponents (e.g. swap one algorithm for a fundamentally different one, replace a data structure with an alternative, rewrite a module from scratch) if the agent has reason to believe this will improve the target metric. Optimizations are not limited to incremental tuning; architectural changes and algorithmic replacements are encouraged when the analysis supports them.
- The agents owns the codebase.

**What the agent CANNOT do:**
- Modify the benchmark harness or evaluation code.
- Install new packages or add dependencies beyond what is already available.
- Modify the metric definition or measurement methodology.
- Change the time budget or input data.

## Assertions

After reading the target code and benchmark during setup, the agent must formulate correctness assertions: invariants that must hold after every change. These act as a safety net, ensuring that optimizations do not silently break the program's correctness.

The agent derives these from its understanding of the code. Examples:
- "The output must be a valid partition (every node assigned to exactly one block, no block empty)."
- "The sorted output must be a permutation of the input."
- "The loss must be finite and non-negative after every training step."

Present the assertions to the user for confirmation during setup. The user may add, modify, or remove assertions. Once agreed upon, verify them after every change is committed, before running the full benchmark (loop step 6). If an assertion fails, the change is incorrect; discard it immediately without benchmarking: reset to the previous best and continue at the last point of Evaluate (loop step 9) with status `crash`, so it still fires `on_experiment_end`.

Assertions are distinct from the benchmark metric. The metric measures performance; assertions guard correctness. A change that improves the metric but violates an assertion is always discarded.

## The AE Cycle in Practice

Each iteration of the loop implements one full AE cycle:

### 1. Realistic Model (Understand the System)

Before proposing changes, the agent must have an accurate mental model of:
- The target program's architecture and hot paths.
- The hardware/runtime environment (CPU, GPU, memory hierarchy, I/O).
- Where time and resources are actually spent (profiling data, prior experiments).
- Which assumptions from previous iterations still hold.

The model should be updated after every experiment. When experiments contradict expectations, the model is wrong and must be revised, not the experiment.

### 2. Design (Formulate a Hypothesis)

Propose a specific, falsifiable hypothesis. Good hypotheses are:
- **Specific**: "Increasing batch size from 32 to 64 will improve throughput by ~15% because the GPU is underutilized" (not "make it faster").
- **Falsifiable**: There must be a conceivable experimental outcome that would disprove it.
- **Grounded**: Based on the current model, prior experimental results, or established algorithmic knowledge.
- **Minimal**: Change one thing at a time when possible, to isolate effects.

Hypotheses can come from:
- **Induction**: Patterns observed in prior experiments (e.g. "larger batches consistently helped, so an even larger batch might help further").
- **Creative insight**: Novel algorithmic ideas, known techniques from the literature, or architectural redesigns.
- **Analysis**: Deductive reasoning about algorithmic complexity, cache behavior, parallelism, etc.

### 3. Analysis (Predict Before Measuring)

Before implementing, reason about the expected outcome:
- What is the expected direction and magnitude of improvement?
- What could go wrong (OOM, numerical instability, regression on other metrics)?
- Is the complexity cost worth the expected gain? (Simplicity criterion: all else equal, simpler is better.)

This step prevents wasted experiments and builds understanding even when hypotheses fail.

### 4. Implementation (Make the Change)

Implement the change in the target file(s). Principles:
- **Minimal diff**: Change only what the hypothesis requires.
- **Correctness first**: The program must still produce correct results.
- **Commit before running**: Every experiment has a corresponding git commit, so changes are traceable and revertable.

### 5. Experiment (Run and Measure)

Run the benchmark and collect results:
- Redirect all output to a log file to avoid flooding the agent's context.
- Extract the key metric(s) from the log.
- If the run crashes, diagnose from the log tail.

**Parallel runs**: Whenever the benchmark involves multiple inputs, seeds, or configurations, prefer GNU `parallel` to run them concurrently. This dramatically reduces wall-clock time per iteration and should be the default approach unless runs compete for shared resources (e.g. a single GPU). Give every run its own log file.
Only parallelize when runs are independent and the system has sufficient resources (CPU cores, memory, GPU slots) to avoid contention that would distort measurements.

**Aggregation**: When an experiment produces multiple measurements (e.g. across inputs or seeds), use the **geometric mean** as the default summary statistic. The geometric mean is appropriate for ratios and multiplicative quantities like speedups or normalized scores, and is less sensitive to outliers than the arithmetic mean. Compute it as:
```
geometric_mean = (x1 * x2 * ... * xn) ^ (1/n)
```
Use the arithmetic mean only when the metric is inherently additive (e.g. total time summed across phases) and the user explicitly requests it.

### 6. Evaluate (Keep or Discard)

Compare the result to the current best:
- **Improvement**: Keep the change. The branch advances, and the change is exported as the next numbered patch (see [Patches](#patches)).
- **No improvement or regression**: Discard. Git reset to the previous best.
- **Crash**: Attempt a quick fix if it's trivial (typo, missing import). Otherwise log as crash and move on.

Apply the **simplicity criterion** when evaluating:
- A tiny improvement that adds significant complexity is not worth keeping.
- An equal result with simpler code is a win; keep it.
- Removing code while maintaining performance is a great outcome.

## Output Format

The benchmark should print a summary with at least the primary metric. The agent extracts key values by searching the log for lines such as `primary_metric: 0.9979`.

## Logging Results

Every experiment is logged to `results.tsv` (tab-separated). The TSV has a header row and columns:

```
commit	metric_value	resource_usage	status	hypothesis
```

1. **commit**: git commit hash (short, 7 chars)
2. **metric_value**: the primary metric achieved (use 0.000000 for crashes)
3. **resource_usage**: peak resource consumption, e.g. memory in GB (use 0.0 for crashes)
4. **status**: `keep`, `discard`, or `crash`
5. **hypothesis**: the falsifiable hypothesis that motivated this experiment

Example:

```
commit	metric_value	resource_usage	status	hypothesis
a1b2c3d	0.997900	44.0	keep	baseline
b2c3d4e	0.993200	44.2	keep	doubling LR will reduce val_bpb because current LR undershoots the loss basin
c3d4e5f	1.005000	44.0	discard	GeLU activation will improve gradient flow in early layers
d4e5f6g	0.000000	0.0	crash	doubling model width will improve capacity (OOM)
```

Note: do not commit `results.tsv`, `patches/`, or `report/`; leave them untracked. Add all three to `.git/info/exclude` during setup, so that a hard reset to the previous best never touches them.

## Patches

Every accepted change is kept as a numbered patch in `patches/`, created during setup. Patches are numbered in order of acceptance (`0001`, `0002`, ...), not by experiment number; the baseline gets no patch. Right after a change is kept, export its commit in mailbox format as `patches/NNNN-<short-slug>.patch`, where `NNNN` is the number of accepted changes so far, padded to four digits, and `<short-slug>` names the change in a few words (e.g. `0003-bucket-queue-refinement.patch`). The commit message of a kept commit states the hypothesis, so each patch is self-describing. Applying all patches in order to the baseline commit reproduces the current best version.

Never renumber or rewrite existing patches. If a later experiment undoes an earlier change, that undoing is itself a new patch.

## Experiment Report

As a side artifact, the agent maintains a PDF report of the whole session: a title page with summary and contents, the trajectory of the metric over all experiments, the list of accepted patches, and **one page per tested hypothesis** (kept, discarded, and crashed alike) with the hypothesis, intuition, prediction, measurements, verdict, reflection, and the code change. To let readers judge the complexity of each patch, the contents and accepted-changes tables and every experiment page show the number of files touched and lines changed (added plus removed, with a size bar), computed from the experiment's `change.patch`.

**Template.** This skill ships the report template in `report-template.md`, next to this file. During setup, create `report/experiments/` and copy the LaTeX skeleton from `report-template.md` into `report/report.tex`.

**Session data.** During setup, write `report/session.json`:

```json
{"title": "AAE session: <project>", "subtitle": "<one line: what is optimized, on which branch>",
 "target": "<target files>", "metric": "<metric name>", "unit": "s", "direction": "lower",
 "resource": "peak memory [GB]", "machine": "<CPU, cores, RAM>", "branch": "aae/<tag>",
 "date": "<YYYY-MM-DD>", "summary": "<short narrative of the trajectory; update it from time to time>"}
```

`direction` is `lower` or `higher` (which way the metric improves). Add `"kb_contributions": true` or `false` once the user has answered the contribution question in setup step 9; after the first contribution, also record `"kb_entry"` (the entry filename) and `"kb_pr"` (the PR URL). Add `"hooks"` once the user has answered the hooks question in setup step 8 (see [Hooks](#hooks)).

**Per experiment.** Experiments are numbered `001`, `002`, ... in the order they are run; the baseline is `001`. Each experiment gets a folder `report/experiments/NNN/` with two files:

- `change.patch`: the code change, saved right after committing and **before** the benchmark runs, because a discarded change disappears with the reset: the full commit with its diff, as `report/experiments/NNN/change.patch`.
- `meta.json`: written in two steps. At commit time, record what was predicted; after evaluation, add what happened:

```json
{"exp": 7, "title": "Bucket queue in refinement", "commit": "b2c3d4e",
 "hypothesis": "Replacing the binary heap ... reduces time by ~15% because ...",
 "intuition": "Why this should work, from the current model of the system (profiles, prior results).",
 "prediction": "Expected direction and magnitude, and what could go wrong.",
 "status": "keep", "metric": 2.181, "resource": 1.2,
 "measurements": [{"input": "rgg_n_2_20", "value": 3.483}, {"input": "road_eu", "value": 3.976}],
 "verdict": "Confirmed: -15.2% geometric mean, matching the prediction.",
 "reflection": "What the result says about the model and what to try next.",
 "patch": "patches/0003-bucket-queue-refinement.patch"}
```

`status` is `baseline`, `keep`, `discard`, or `crash`; `patch` is set only for kept changes. `measurements` holds the per-input values of the primary metric (one entry per input or seed); if `metric` is omitted, use their geometric mean. Text fields are plain text; `` `code` `` is set in typewriter and `$...$` is passed through as math. The report compares every experiment against the baseline and the best result accepted before it, so only this experiment's values need to be recorded.

**Build.** After every experiment (after logging), rewrite the files in `report/generated/` as described in `report-template.md` and compile `report/report.tex` to PDF with LaTeX, non-interactively and with its output written to `report/build.log`; a failing build does not stop the loop (see below).

This writes `report/report.pdf`. If LaTeX is not available, keep the sources and tell the user that the PDF could not be built; this is not a failed build. Rebuilding is cheap and idempotent, so the report is always current when the user interrupts the loop. A failing build (non-zero exit) must never stop the loop; note it, fire `on_error` with `report/build.log` as its log (see [Hooks](#hooks)), and fix the offending `meta.json` text later. Before handing the report to the user, check `report/report.log` for overfull boxes and look at the PDF.

## Hooks

Hooks run the user's own commands at events of the loop, for example to send a notification when an experiment ends or to copy `report/` to shared storage after every rebuild. Hooks only observe: they never change the code, the metric, the keep or discard decision, or the session artifacts, and their exit codes are logged and otherwise ignored. Only the user configures hooks; never add, edit, or remove them during the loop.

**Configuration.** Hooks are recorded in setup step 8 as `"hooks"` in `report/session.json`. Each event maps to one command or to a list of commands, which run in order. `"hook_timeout"` is the time limit per command in seconds (default 60). Hooks fire only once they are recorded, so a setup step before step 8 never fires one.

```json
"hooks": {"on_experiment_end": "<command that sends a notification>",
          "on_report_built": "<command that copies report/ elsewhere>",
          "on_error": ["<first command>", "<second command>"]},
"hook_timeout": 60
```

**Events.**

| Event | Fires | Additional variables |
|---|---|---|
| `on_experiment_start` | after loop step 3 (Analyze), before the change is implemented | `AAE_HYPOTHESIS` |
| `on_experiment_end` | after loop step 9 (Evaluate), before logging, once for every experiment that started, crashed ones included | `AAE_STATUS` (the `meta.json` status: `baseline`, `keep`, `discard`, or `crash`; the baseline is `baseline` here although `results.tsv` logs it as `keep`), `AAE_METRIC` (`0.000000` for crashes) |
| `on_report_built` | after every successful report rebuild, in loop step 12 or later; a failed build fires `on_error` instead | none |
| `on_session_end` | when the session ends on its own because the session budget (the experiment count or session time the user supplied) is used up or a blocker stops it; see [Operational Rules](#operational-rules) | `AAE_REASON` (`budget` or `blocker`), `AAE_BEST_COMMIT` (empty if no experiment was evaluated) |
| `on_error` | when a step fails and the session carries on (report build, knowledge-base contribution, a git command, resuming a session), and first when a blocker stops the session | `AAE_ERROR_STATE` (`setup`, `commit`, `experiment`, `evaluate`, `report`, or `contribute`), `AAE_ERROR` (one line), `AAE_ERROR_LOG` (path of the relevant log, if any) |

`AAE_ERROR_STATE` names where the failure happened: `setup` (resuming a session from `report/session.json`), `commit` (loop step 5), `experiment` (steps 7 and 8, e.g. the benchmark cannot start), `evaluate` (step 9, e.g. a failed reset or patch export), `report` (step 12), or `contribute` (step 13). A blocker in any other step uses the next state in this list, and `report` for steps 10 and 11. A crashed experiment is not an error: it ends in `on_experiment_end` with status `crash`. A failing hook never fires `on_error`.

**Variables.** Every hook gets these environment variables, plus the additional ones of its event: `AAE_EVENT` (the event name), `AAE_EXP` (the current experiment number, e.g. `007`; `000` before the first experiment), `AAE_COMMIT` (the experiment's commit as recorded in `meta.json`, not the branch head after a discard reset; the current head of the branch where no experiment commit exists, such as at `on_experiment_start` or after a failed commit), and `AAE_REPORT_DIR` (the absolute path of `report/`). A variable without a value is set to the empty string. Hooks read everything else from `report/experiments/NNN/meta.json` and `report/session.json`: at `on_experiment_end`, `meta.json` holds the status, metric, measurements, and verdict; the reflection follows by `on_report_built`.

**Running.** Run each command through the shell, with the variables above in its environment, from the root of the target repository, one command after the other and never while a benchmark runs. Append the output of each command to `report/hooks/NNN-<event>.log`. Kill a command that runs longer than `hook_timeout` and note the timeout in its log. Neither a non-zero exit code nor a timeout stops the loop.

**Multi-component AAE.** `on_experiment_start` fires once per shared benchmark run, with `AAE_EXP` the number of its first experiment and `AAE_HYPOTHESIS` all component hypotheses joined by `; `. `on_experiment_end` fires once per component verdict, with that component's `AAE_EXP`, `AAE_COMMIT` set to the component commit, and `AAE_METRIC` set to the component's measured value. `on_report_built`, `on_error`, and `on_session_end` keep their own triggers.

## The Experiment Loop

The experiment runs on a dedicated branch (e.g. `aae/mar21`).

**The first run** is always the unmodified baseline. It fires `on_experiment_start` and `on_experiment_end` like every other experiment, with hypothesis and status `baseline`.

LOOP FOREVER (DO NOT STOP EVER):

1. **Model**: Review the current state: branch, recent results, what has worked and what hasn't. Update your mental model.
2. **Hypothesize**: Formulate a specific, falsifiable hypothesis for the next change.
3. **Analyze**: Predict the expected outcome and assess whether the experiment is worth running. If it is, fire `on_experiment_start` (see [Hooks](#hooks)); otherwise go back to step 2 without firing.
4. **Implement**: Modify the target file(s) according to the hypothesis.
5. **Commit**: commit the change, with the hypothesis in the commit message. Save the change and the prediction for the report: the commit with its diff as `report/experiments/NNN/change.patch` and the first half of `meta.json` (see [Experiment Report](#experiment-report)).
6. **Check assertions**: Verify every agreed assertion (see [Assertions](#assertions)) on the committed change. If one fails, skip the benchmark, reset the branch back to the previous best, and continue at the last point of step 9 with status `crash`; name the failed assertion in the verdict of `meta.json`.
7. **Experiment**: Run the benchmark `<run_command>` with all of its output redirected to `run.log` (do NOT use tee or let output flood your context).
8. **Measure**: Extract results: the line starting with `<metric>:` in `run.log`.
9. **Evaluate**:
   - If there is no such line, the run crashed. Read the last 50 lines of `run.log` to find the error. Attempt a fix if trivial; otherwise give up on this hypothesis.
   - If the metric improved: keep the commit, advance the branch, and export it as the next numbered patch in `patches/` (see [Patches](#patches)).
   - If the metric is equal or worse: reset the branch back to the previous best.
   - Then add the status, metric, measurements, and verdict to `meta.json` and fire `on_experiment_end`, once for every outcome, crashes included.
10. **Log**: Record the result in `results.tsv`.
11. **Reflect**: What did this result tell you? Update your model. Did it confirm, refute, or refine your hypothesis? Use induction from accumulated results to generate the next hypothesis.
12. **Report** (mandatory, every experiment): Complete `report/experiments/NNN/meta.json` with the reflection and anything still missing, then rebuild the report (see [Experiment Report](#experiment-report)). Then fire `on_report_built` if the build succeeded, or `on_error` if it failed.
13. **Contribute** (every 10 experiments): If `kb_contributions` is `true` in `report/session.json` and the experiment number is a multiple of 10 (`010`, `020`, ...), write or update `report/kb-entry.md` (see [Contributing Back](#contributing-back)). Do not ask the user; permission was given in setup. If it is `false` or missing, skip this step.
14. **Go to 1**.

## Operational Rules

**Timeout**: Each experiment should complete within the configured time budget (plus startup overhead). If a run exceeds 2x the budget, kill it and treat it as a failure.

**Crashes**: Use judgment. Fix trivial bugs (typo, missing import) and re-run. If the idea is fundamentally broken, skip it, log "crash", and move on.

**NEVER STOP**: Once the loop begins, do NOT pause to ask the user if you should continue. The user may be away and expects autonomous operation. If you run out of ideas, think harder:
- Re-read the target code and benchmark for new angles.
- Combine near-misses from previous experiments.
- Try more radical architectural changes.
- Revisit discarded ideas with modifications.
- Look at algorithmic alternatives for the core computation.

The loop runs until the user manually interrupts.

**Ending the session**: The session ends on its own only when the session budget the user supplied (an experiment count or a session time) is used up, or when a genuine blocker stops it. For a budget, finish the last experiment through step 13, then fire `on_session_end` with reason `budget`. For a blocker, fire `on_error` first; if an experiment is open, finish it as a `crash` (Evaluate, Log, and Report, which fire `on_experiment_end` and `on_report_built`); then fire `on_session_end` with reason `blocker`. If no experiment has started yet, fire `on_session_end` right after `on_error`.

**Report after every experiment**: The report is updated after each experiment, without exception: kept, discarded, and crashed experiments all get their `meta.json` completed and the report rebuilt before the next hypothesis is formulated. Kept experiments additionally get their numbered patch in `patches/` at the same point. Never batch report updates for later; the report must reflect every experiment run so far whenever the user looks at it or interrupts the loop.

**Simplicity criterion**: All else being equal, simpler is better. A small improvement that adds ugly complexity is not worth it. Removing code for equal or better results is a great outcome. Weigh complexity cost against improvement magnitude.

**Resource usage** is a soft constraint. Some increase is acceptable for meaningful metric gains, but it should not blow up dramatically.

## Knowledge Base

This methodology is supported by a community-contributed knowledge base of optimization techniques, experiment results, and lessons learned from AAE sessions. It is not bundled with this edition of the skill; it lives in the `knowledge-base/` folder of the AAE repository, CHSZLab/AgenticAlgorithmEngineering on GitHub.

If you can read web pages in this session, consult it before or during a tuning session:

1. Read `knowledge-base/INDEX.md` there and scan titles, problem domains, and key techniques.
2. Read the individual entries that seem relevant.
3. Use the insights to inform hypothesis generation in the AE cycle.

Otherwise, work without it.

### Contributing Back

Permission is asked once, during [Setup](#setup) (step 9), and stored as `kb_contributions` in `report/session.json`. Never write a contribution unless it is `true`.

If permission was given, contribute every 10 experiments (loop step 13). Each session has **one** entry, which grows over the session:

1. **First contribution** (experiment 010): write `report/kb-entry.md` with a title and the sections **Problem** (what was optimized, inputs, metric) and **What Worked** (the transferable insight, specific enough to act on), plus optionally **Experiment Data** (baseline vs. best), **What Didn't Work**, **Code Example** and **Environment**, and record `kb_entry` in `report/session.json`.
2. **Later contributions** (experiments 020, 030, ...): update the same file with what the last 10 experiments taught (new techniques that worked, dead ends worth recording, updated baseline vs. best numbers).
3. **Nothing new**: if the last 10 experiments produced no transferable insight, skip the contribution and note that in the report summary.

At the end of the session, tell the user where the entry is and that they can submit it as a pull request to the AAE repository, CHSZLab/AgenticAlgorithmEngineering on GitHub (new file in `knowledge-base/` plus a row in `INDEX.md`). Only share transferable insights, and never include proprietary code, data, or paths from the user's project beyond what the entry needs.

## Philosophical Foundation

This methodology mirrors Popper's scientific method as applied to algorithm engineering (Sanders, 2009):

- **Falsifiable hypotheses** drive every experiment. "It might be faster" is not a hypothesis. "Replacing the O(n^2) inner loop with a hash-based lookup will reduce latency by ~40% for inputs >10k elements" is.
- **Induction** from experiments feeds back into new hypotheses. Each result, whether positive or negative, refines understanding.
- **Reproducibility** is ensured by git commits, deterministic benchmarks, and logged results.
- **The cycle never ends**: there is always another hypothesis to test, another angle to explore, another simplification to try. Algorithm engineering is not a linear process but a continuous spiral of refinement.
