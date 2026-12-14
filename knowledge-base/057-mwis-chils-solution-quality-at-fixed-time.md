# Improving solution quality of a concurrent MWIS local search at a fixed time limit

## Problem

The goal was to raise the solution weight that CHILS reaches in 1 hour. CHILS (Concurrent Hybrid Iterated Local Search
for maximum weight independent set, C + OpenMP) runs 16 iterated local searches at once, one per thread. Each round
works in two phases:

1. Every search runs 10 s on the full graph: perturb, greedy repair, 2-1 swaps and alternating augmenting paths (AAP).
2. The "D-core" is built: the subgraph induced by the vertices on which the 16 solutions disagree. Each search then
   runs 5 s on the D-core, and the result is written back if it is better (or forced for half of the searches, for
   diversity).

The inputs are conflict graphs from vehicle routing, with 11k to 881k vertices and up to 342 M edges (as counted by CHILS). Five
training instances (one per family) were run with 3 seeds each; the other 33 instances were held out.

- **Metric:** for each instance, the relative improvement of the mean weight over the seeds against the unmodified
  code on the same machine, averaged over the instances.
- **Constraints:** no data reduction rules, and the command line, file formats and compiler flags unchanged.
- **Noise:** about 0.01% at 1 h, measured with A/A runs. The seed spread per instance was the "clearly worse" threshold.

Result: +0.088% mean (+0.14% and +0.19% on the two largest graphs, +0.005% to +0.09% on the others), no instance worse.
41 experiments were run, 10 of them kept. The relative gain is small because CHILS already finds near-best-known
solutions. Held-out results will be added to this entry.

## What Worked

1. **Make the expensive move cheap, then remove its size gate.** The AAP move was disabled on graphs with more than
   2^19 edges (`g->m`), presumably because it was too slow there. That excluded one dense family (0.6 M edges) and both
   large families (284-342 M). Three exact speedups made it much cheaper:
   - one packed 32-byte record per vertex for all search state (2.5x per fixed iteration on the largest graph);
   - neighbour prefetch 32 ahead;
   - O(1) AAP validity and next-vertex lookup, from a running sum of solution-neighbour ids (`isum`) plus the
     tightness count.

   After that, raising the gate to 2^22 (+0.034% on the dense family) and then to "always" (+0.13% and +0.20% on the
   two largest graphs) gave most of the gain. Re-test every size or degree gate in a local search after a speedup. A gate set when the move was
   slow may now be costing quality.

   The speedups alone, measured as a quality change at 1 h, gave only +0.02%. The value of speed came from turning on
   the stronger move, not from running more iterations of the old mix.
2. **Raise degree caps on secondary moves for the same reason.** The 2-1 swap ran only on vertices with degree < 2^8.
   With a cap of 2^12, the gain on the dense family went from +0.034% to +0.062%.
3. **Choose the starting solution of the subgraph search by subgraph size.** The D-core search started from a greedy
   solution in vertex-id order.
   - On small D-cores (m < 150000 edges), a random-order greedy start gave +0.026% (MR) and +0.025% (MW) over the
     previous best.
   - On large D-cores, a random start (and also a weight-descending start) was clearly worse, by -0.2% to -0.3%.

   The id order of these graphs encodes locality, which a large subgraph search cannot recover in 5 s. A small one can,
   and there the random start adds useful diversity. The threshold was flat between 50k and 500k.
4. **Use exact identity checks for speed-only changes.** With fixed rounds and iterations (`-n`, `-m`) and a fixed seed,
   the output must be byte-identical. This separated pure speedups (kept without 1 h runs) from changes that alter the
   search. Note that `-n` counts outer rounds: 20000 rounds on the largest graph ran for 3.7 days unnoticed. Wrap every
   job in `timeout`.

## What Didn't Work

All of these were screened at 600 or 1200 s against the current version, and the promising ones were re-run at 1 h:

- **Outer-loop knobs:**
  - round length (5 s / 20 s);
  - D-core time share;
  - perturbations per round (x8 / x64);
  - perturbation queue limit (16 / 96);
  - forcing the D-core result on every 4th solution or on all non-best solutions;
  - 2, 4 or 8 restarts inside the D-core.

  All within noise. The original settings sit on a flat optimum.
- **Tie-break noise:** scaling the AAP noise by 1/4, 1/2 or 2, and weight-scaled noise in the 2-1 swap instead of
  effectively uniform noise. Halving the AAP noise looked like +0.019% at 600 s but was noise at 1 h, and a greedier
  2-1 choice was slightly worse on the large graphs. The randomness provides diversity the search needs.
- **Warm-starting the D-core search from the thread's own solution:** clearly worse everywhere (-0.06% to -0.34%).
  The cold start is what makes the D-core phase a recombination step.
- **Restarting stalled solutions:** after 10 rounds without a new best, the odd non-best solutions got fresh random
  greedy solutions. The result was -0.013%: new solutions are too weak after one round to add anything to the D-core.
- **Widening the D-core with "free" vertices** (in no solution, with no neighbour in all solutions): this grew the
  D-core on one instance from ~400 to ~5000 vertices and was clearly worse (-0.13%, -0.36%). The narrow disagreement
  subgraph is the right focus.
- **Shorter screens:** 600 s screens mis-predicted the 1 h outcome twice (+0.016% and +0.019% gains vanished), so
  later screens used 1200 s. On a converging search, short-run gains are often just faster convergence to the same
  plateau.
- **One instance family ignored every setting:** each seed ended on one of three plateau weights within the first
  minutes. No change moved it, and its "clearly worse" flags were artifacts of a zero seed range.

## Experiment Data

1 h, mean over seeds 1-3, best vs. unmodified code:

| instance | vertices | edges (CHILS m) | relative |
|---|---:|---:|---:|
| CR-S-L-2 | 881k | 342 M | +0.137% |
| CW-S-L-1 | 412k | 284 M | +0.185% |
| MR-D-05 | 27.6k | 0.24 M | +0.026% |
| MT-D-200 | 10.9k | 0.51 M | +0.005% |
| MW-D-20 | 20.1k | 0.61 M | +0.087% |
| **mean** | | | **+0.088%** |

Kept, in order:
1. packed record;
2. prefetch;
3. O(1) AAP lookup;
4. AAP gate 2^22;
5. 2-1 cap 2^12;
6. AAP on all graphs;
7. random start on small D-cores;
8. AAP timestamp marks instead of counters (exact, -3% to -18% time);
9. size-gated AAP prefetch (exact; unconditional prefetch cost +11% on small graphs);
10. time-to-best reporting fix.

## Code Example

```c
/* before: AAP only on smaller graphs */
if (ls->tightness[u] == 1 && g->m < (1 << 19)) local_search_aap(g, ls, u, 1);
/* after: affordable everywhere once the move was made O(1) per scanned neighbour */
if (ls->vx[u].tight == 1)                     local_search_aap(g, ls, u, 1);

/* D-core start: random-order greedy only when the D-core is small */
local_search_reset(d_core, LS_core[i]);
if (d_core->m < 150000) local_search_greedy(d_core, LS_core[i]);   /* shuffled queue */
/* else: keep the in-order greedy start inside local_search_explore */
```

## Environment

C11 + OpenMP, gcc 13.3 `-O3 -march=native`, Intel Xeon w5-3435X (16 cores, 125 GB), `-p 16 -c 16`,
OMP_PLACES=cores, OMP_PROC_BIND=spread, one run at a time.
Experiments: 41 (10 kept, 29 discarded, 1 invalid build), about 15 days of machine time, mostly 1 h and 1200 s runs.
