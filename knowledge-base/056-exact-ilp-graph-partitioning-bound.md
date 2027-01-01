# Proving optimality in exact ILP graph partitioning: attack the bound, not the search

## Problem

Exact k-way balanced graph partitioning with an assignment ILP solved by Gurobi
(KaHIP's `ilp_exact`). Binary `x_iq` places node `i` in block `q`, binary `e_uv`
marks a cut edge, linked by `e_uv >= x_uq - x_vq` for every block `q`, with a
per-block weight bound for balance and `sum_q x_iq = 1`.

Metric: shifted geometric mean of the final MIP gap in percent (shift 1), over
12 graphs (grid, random geometric, Erdos-Renyi, Barabasi-Albert; n = 100..400)
times k in {4, 8, 16}, at a 60 s limit and **one thread per solve**, all 36 runs
in parallel. Lower is better. The shift is what makes the geometric mean usable:
instances solved to optimality have gap 0, and an unshifted geometric mean
collapses to 0 as soon as one instance closes.

Starting point: the stock formulation cannot prove optimality on a **36-node**
grid at k=8 within 300 s.

## What Worked

**First, decide which half of the gap you are fighting.** The gap is
`(obj - bound) / obj`. Measure both halves before optimizing either. Here the
incumbent half was already solved and the bound half was hopeless, which
invalidated most of the obvious ideas:

- On a 10x10 grid at k=4, the incumbent reaches the optimum (cut 20) in seconds
  while the bound only crawls to 16 in 60 s.
- The LP relaxation is **vacuous, not weak**, and this is provable by hand:
  set `x_iq = 1/k` for every node and block. Assignment rows sum to 1, every
  block carries weight `n/k` and respects both bounds, and
  `e_uv >= x_uq - x_vq = 0` permits `e = 0`. So the root bound is 0 on *every*
  instance, for every graph, at every k. Every unit of bound must be
  manufactured from nothing by cutting planes or branching.

Three changes paid, for a cumulative 17.3% reduction in the metric:

1. **Break the k! block symmetry with packing-orbitope constraints** (-8.0%).
   Every partition appears k! times, once per block labelling, and branch and
   bound re-proves each copy. Restrict to one representative: node `i` is barred
   from every block above `i` (a variable upper bound, free), and block `q` may
   be used by node `i` only if block `q-1` already holds some node `j < i`.
   Write the precedence with running prefix sums, `y[i][q] = sum_{j<=i} x[j][q]`,
   so the matrix grows by O(n*k) nonzeros instead of O(n^2*k).

2. **Warm start from the domain heuristic, relabelled into the canonical
   representative** (-8.1%). Symmetry breaking is restrictive enough that the
   solver's own feasibility heuristics stop finding any partition at all: runs
   with no incumbent went from 0 to 8 of 36. A multilevel partitioner returns a
   near-optimal cut in milliseconds (incumbent 708 -> 120 on a 20x20 grid at
   k=16, which is the optimal 4x4 arrangement of 5x5 blocks). The relabelling is
   essential: an arbitrary labelling is infeasible for the orbitope and is simply
   rejected.

3. **A static structural branch priority** (-2.2%): set each assignment
   variable's branch priority to its node degree. Fixing a degree-10 node settles
   ten edge variables' worth of objective; a degree-2 node settles two.

**The generalizable lesson is about what the binding resource is.** Four
experiments triangulated it. Taking effort away from the tree (`MIPFocus=3`) cost
23.8%. Two separate changes that *increased* node throughput substantially
(disabling heuristics: +11% nodes; dropping the precedence rows: +66% nodes)
bought 0.03% and -1.2% respectively. The degree priority explored 21% *fewer*
nodes and won. So the limiting resource was never the number of nodes processed
but the quality of each branching decision, and a free static structural rule
beat the solver's default. Yet buying that quality dynamically (strong branching)
lost 4.0% by halving throughput. **Decision quality pays only while it is free.**

## Experiment Data

| # | Change | Metric | vs. best | Verdict |
|---|---|---|---|---|
| 001 | Baseline (stock assignment ILP) | 64.93 | - | baseline |
| 002 | Packing-orbitope symmetry breaking | 59.72 | -8.0% | keep |
| 003 | Canonical warm start from the heuristic | 54.87 | -8.1% | keep |
| 004 | `MIPFocus=3` | 67.95 | +23.8% | discard |
| 005 | `Heuristics=0` | 54.85 | -0.03% | discard |
| 006 | Drop precedence rows (orbitope-lite) | 55.51 | +1.2% | discard |
| 007 | BFS node order for the representative | 73.48 | +33.9% | discard |
| 008 | Heuristic-block node order | 56.10 | +2.2% | discard |
| 009 | Degree branch priority | 53.69 | -2.2% | keep |
| 010 | Strong branching (`VarBranch=3`) | 55.82 | +4.0% | discard |
| 011 | Ball inequalities, one per node | 56.37 | +5.0% | discard |
| 012 | Ball inequalities, disjoint packing | 54.73 | +1.9% | discard |
| 013 | Continuous edge variables | 53.69 | 0.0% | discard |
| 014 | Warm start, best of five runs | 53.44 | -0.46% | keep |
| 015 | Integral objective (count each edge once) | 53.35 | -0.17% | keep |
| 016 | `Symmetry=2` | 53.35 | 0.0% | discard |
| 017 | Aggressive cuts (`Cuts=2`) | 53.77 | +0.80% | discard |
| 018 | Aggressive presolve (`Presolve=2`) | 53.46 | +0.20% | discard |
| 019 | Branch on contested nodes | 54.55 | +2.26% | discard |
| 020 | One variable per undirected edge | 53.35 | 0.0% | keep (40% smaller model) |
| 021 | Up branch first (`BranchDir=1`) | 53.85 | +0.93% | discard |
| 022 | Warm start from the strong preset | 54.03 | +1.27% | discard |
| 023 | Precedence rows only for k >= 8 | 53.78 | +0.82% | discard |
| 024 | Valid quotient bound `cut >= k-c` | 53.04 | -0.58% fast, **+2.04% hard** | discard (failed scaling) |

Only 2 of 36 runs closed at baseline and 3 at best, so these are gap reductions
on instances that mostly stay open. On a harder tier (n up to 1024, 300 s) the
same kept changes take the metric from 78.75 to 61.71, a 21.6% reduction, so the
gains grow rather than shrink with instance size.

### The single most important methodological result: use two instance sizes

A valid, one-row lower bound (contract each block; a graph with `c` components
split into `k` non-empty blocks needs at least `k - c` cut edges, so
`cut >= sum of the (k-c) lightest weights`) **gained 0.58% on instances of
100-400 nodes and lost 2.04% on instances of 500-1024 nodes.** A bisection over
the accepted stack located it unambiguously, with every measurement reproducible
to six decimal places.

The mechanism generalises. The bound's strength is about `k`, which is a real
fraction of a single-digit bound on a small instance and negligible on a large
one, while its side effects do not shrink: a redundant row on the objective
still gives presolve something to propagate and still changes the basis the root
LP starts from. **A change whose benefit shrinks with instance size while its
side effects do not is exactly what a single-tier benchmark ships by mistake.**
Run a second, larger tier and let it veto, even when it costs iteration speed.

The same two-tier discipline caught two further cases where a small-instance
gate and the real benchmark disagreed *in sign* (experiments 008 and 023). Time
to prove optimality on instances that close and gap reached on instances that do
not are different objectives; pick one as the metric and demote the other to a
validity check.


### The decisive result: change the variables, not the rows

Everything above tunes a formulation whose LP relaxation is worth **exactly 0**
on every instance, because `x_iq = 1/k` satisfies every row at no cost. Twenty-six
experiments on that model bought 17.8%; replacing the model bought far more.

Two replacements were tried.

**Clique / same-block model.** `y_uv = 1` iff u and v share a block. No block is
ever named, so the `k!` symmetry does not exist, and transitivity plus balance
forbid the all-together point. It proved instances the assignment model never
proved at any point (a 25-node grid at k=8 and k=16: never, versus 0.82 s and
0.009 s). It costs `n(n-1)/2` variables, so it loses on large graphs at low k.
Dispatching on k (clique from k=8) beat **both** models on **both** tiers:

| | small tier | large tier |
|---|---|---|
| always assign | 53.35 | 61.68 |
| always clique | 38.93 | 81.77 |
| **dispatch on k** | **31.28** | **57.53** |

The crossover follows from `k!` against `n^2` and is known before measuring, so
this is not a fitted threshold — contrast an `n/k` threshold fitted to 36 runs,
which regressed and was discarded.

**Dantzig-Wolfe / set partitioning, and this is the one that matters.** A
variable is a whole feasible block; the master picks k of them covering each node
once; blocks are priced on demand by maximising `sum_v (pi_v - deg(v)/2) z_v +
e(B)` under a knapsack constraint. **This relaxation is tight.** On four real
graphs the master LP equalled the incumbent exactly (37, 107, 139, 807), and
where the pricing terminated the optimum was *proved from the bound alone, with
no partitioning search*.

The practical consequence is a different bottleneck. Proving optimality stops
being "search a huge tree" and becomes "solve the pricing problem to a proven
bound", which is a far smaller problem than the one it certifies. Two notes for
anyone building this:

- **Certification needs the pricing problem bounded, not solved.** `ObjBound` is
  an upper bound on the best score, so `-ObjBound - mu` lower-bounds the least
  reduced cost; if that is nonnegative, no improving column exists whatever the
  pricing MIP did about finding one. Requiring `OPTIMAL` status discards most
  certificates.
- **Price greedily, certify exactly.** Growing a block from each seed by best
  marginal supplies most columns for most rounds at a fraction of the cost. Seed
  from *every* node: a block can be profitable when no single node is, because
  the internal-edge term needs two nodes, and requiring a profitable seed finds
  nothing on the first round.

### A caution about reporting "largest instance proven"

A graph with many components is proven trivially: if the components pack into k
balanced blocks the cut is 0, the heuristic finds it and the bound of 0 meets it
in milliseconds with zero search nodes. One instance in this session (n = 1589,
396 components) is "proven" that way and says nothing about solver power, while
the honest nontrivial frontier was n = 62. Always report which kind you have.

### A modelling defect worth checking in your own model

The objective was written as "sum over both edge directions, divided by two".
That puts the coefficient **0.5** on every edge variable, which stops the solver
from proving the objective is integer-valued, which in turn stops it rounding a
fractional lower bound of 7.3 up to 8. Counting each undirected edge once with
its own weight restores integrality with an identical relaxation. Worth 0.17%
here only because the bounds were mostly landing on integers anyway, but it is
free and it costs nothing to get right.

The same double representation also created **two variables per edge** carrying
identical constraint sets. Removing the reverse copy left the metric identical
to six decimals, because presolve had been deleting it all along, but shrank the
model as built by 40% (15362 to 9282 rows). Presolve hides this class of defect
rather than making it acceptable.

## What Didn't Work

- **`MIPFocus=3` (+23.8%).** The nominally correct setting when the bound is what
  is missing, and the worst result of the session: it buys root cut passes by
  giving up tree exploration, and instances proven optimal fell from 3 to 0.
- **BFS ordering of the canonical representative (+33.9%).** The representative
  labels blocks by smallest node index, so the numbering decides which partitions
  are canonical, and aligning it with graph structure looked free. But BFS
  expands in frontier layers, which in a grid are anti-diagonals, while good grid
  partitions are axis-aligned squares. A diagonal sweep enters and leaves every
  block repeatedly. *Locality along BFS layers is the wrong kind of locality*:
  the representative needs each block to appear as one contiguous run.
- **Ordering nodes by their heuristic block (+2.2%)**, which makes the warm start
  exactly canonical. This improved time-to-prove on small instances markedly
  (37.2 s -> 16.8 s on one) and still lost on the gap metric. Starting in the
  right basin helps a search that will finish and hurts one that will be cut off,
  because the canonical labelling becomes tied to one particular grouping.
- **Ball inequalities, one per node (+5.0%)** - valid but unaffordable, see below.
- **Strong branching (+4.0%)** and **`Heuristics=0` (nil)**, as discussed above.
- **Branching on contested nodes (+2.26%)**, i.e. adding the warm start's
  external degree to the degree priority so that nodes on a block boundary are
  branched first. This was worse than the pure degree priority was better, and
  the reason is a useful distinction: boundary nodes are where an *improving
  incumbent* differs, but proving a *bound* means excluding regions, which is
  done by fixing whatever settles the most objective, contested or not. If the
  incumbent is already near optimal, a signal tuned for incumbent improvement
  spends the one working lever on the half of the problem already solved.
- **`Symmetry=2` changed literally nothing** (identical to six decimals), and
  the reason is an interaction between two of my own changes. Solvers detect
  symmetry as automorphisms of the constraint matrix. The orbitope rows tie node
  index to block index, so the graph's automorphisms stop being matrix
  automorphisms. Static symmetry breaking and solver symmetry detection are
  substitutes, not complements; pick the larger group, here k! over 8.
- **Aggressive presolve (+0.20%)** improved the *arithmetic mean* gap while
  worsening the *shifted geometric mean*: it helped hopeless instances and hurt
  near-closing ones. Tuned on mean gap it would have been accepted. The choice
  of aggregate encodes a preference, and for a tool meant to prove optimality
  the geometric mean is the honest one.

## Code Example

A valid inequality family for balanced partitioning, in case it is affordable in
your setting: for a connected vertex set `S` whose weight exceeds the maximum
block weight, `S` cannot lie inside one block, and because `G[S]` is connected
some edge with both ends in `S` must join two blocks:

```
sum_{(u,v) in E(G[S])} e_uv  >=  1
```

Grow one such `S` per node by breadth-first search. This cuts off the `x = 1/k`
point exactly. It is valid by construction (the validity gate re-proved all 14
independently known optima with identical cut values), but as n overlapping rows
of ~65 terms it halved node throughput and lost 5%. Overlapping balls are largely
redundant, so a pairwise disjoint packing is the version worth trying: about k
rows, each still forcing its own cut edge.

A second observation for high k: with n=400 and k=16 the run ends with `nodes=1`
and `bound=0` even with cuts present, because the root LP does not finish inside
the limit, so `ObjBound` never leaves its initial value. Cuts cannot pay where
the relaxation is not even solved.

## Methodology Notes

- **Guard against a cut that removes the optimum.** An invalid valid-inequality
  or an over-aggressive symmetry break improves every performance metric and
  reports a confidently wrong "optimal". Two assertions caught this class: a
  proven lower bound must never exceed the best incumbent ever seen for that
  (instance, k), and a proven optimum must never contradict a previously proven
  one. Accumulate those across *all* versions of the code in a reference file,
  not just within one run.
- **Measure the noise band before judging small effects.** With one thread and a
  fixed seed, repeated sweeps here returned a bit-identical metric to six decimal
  places, because the incumbent and bound plateau well before the limit. Effects
  of a few tenths of a percent were therefore real and measurable, and nothing
  had to be written off as noise.
- **Do not let a secondary gate become the objective.** A tiny-instance
  time-to-optimality gate and the gap benchmark disagreed in sign twice. They
  measure different things; pick one as the metric and keep the other for
  validity only.

## Update: the gap has two ends, and one of them was ignored

Experiments 043 to 057 moved the real-world benchmark from a shifted geometric
mean gap of 34.5% to 26.3% and proved one instance that had never been proved,
at n = 1589. Almost all of that came from the **incumbent**, after some thirty
experiments spent entirely on the bound. The bound work produced understanding;
the incumbent work produced the numbers.

### Diversity is free wherever a procedure keeps the best of several attempts

The warm start ran one preconfiguration of the underlying heuristic at five
seeds. The obvious hypothesis, that a *stronger* preconfiguration gives a better
start, is wrong in both directions: against the default, the stronger setting
won on two instances (139 to 134, 725 to 699) and lost on three (107 to 111,
807 to 840, 10266 to 10340).

Choosing between them was the wrong question. The procedure keeps the *minimum*
over its attempts, and a minimum over a union cannot be worse than a minimum
over either part. Running both and keeping the best found a value below either
alone. Extending to four preconfigurations under a time cap improved both tiers
again.

**The general rule: wherever a component already takes the best of several
attempts, adding alternatives is monotone in quality and costs only time, so the
engineering question is a budget, not a choice.** Note the limit: more *seeds*
of the same configuration gave nothing on five probe instances, so the diversity
that paid was across configurations, not across random restarts.

### A producer that selects on one criterion and a consumer that accepts on another

The warm start selected the lowest cut over all trials and only afterwards
checked whether the partition was usable. Two consequences, both silent:

1. A cheaper partition that left a block empty displaced a usable one, so the
   solve began with no starting solution even though good ones had been found.
2. The heuristic's balance criterion was not identical to the model's capacity
   bound, so a block could come back one unit over and the solver rejected the
   entire start.

The second produced the clearest symptom in the session: an instance whose
heuristic found a perfectly good partition of cut 41 finished reporting **no
feasible solution at all**. Requiring each trial to satisfy the consumer's
acceptance condition before it can win the comparison fixed both, and was worth
7.9% of the real-world metric.

**The general rule: the consumer's acceptance condition belongs inside the
producer's comparison.** A component that optimises one predicate and is
accepted under another will eventually hand over something unusable, and the
failure is invisible because it looks like a hard instance.

### Rounding a tolerance into an integer capacity can delete the tolerance

The capacity bound was `(long)((1 + eps) * ceil(W / k))`. At k = 16 on one
instance this is `(long)(1.03 * 25) = 25`, exactly the perfect block weight, so
the 3% allowance vanished entirely and *no* heuristic partition was feasible.
Repairing an over-capacity partition, moving nodes out of overfull blocks
cheapest-move-first, is what finally drove the count of runs with no incumbent
to zero. That matters for interpretation as much as for score: a run with no
feasible solution reports a 100% gap and is indistinguishable from genuine
difficulty, so every remaining 100% in a table is only meaningful once that
count is zero.

### Read what the solver already tells you

`User MIP start violates constraint R10 by 1.0` had been in the solver's output
for dozens of experiments. Nothing read it. The warm-start health was instead
being inferred from downstream metrics, which is how a broken start survived so
long. Grep the solver log for start rejections, cutoffs and numerical warnings
before theorising.

### Dispatch on the structural feature, not the convenient parameter

Two formulations were selected by a rule on k, fitted on synthetic graphs.
Forcing either one everywhere loses badly: the pairwise formulation costs the
synthetic tier 22.9 to 31.7, all of it at a single k. Measured per instance, the
separating feature is **average degree**, not k: every graph above degree 7.6
favoured the pairwise model by 12 to 51 gap points, every synthetic instance
below degree 6.0 favoured the compact one. Switching the rule to density gained
7.6% on the real tier with the synthetic tier bit-identical.

Two caveats that limit the result and should travel with it: the threshold is
fitted, with no instance in the evidence between 6.0 and 7.6, so any value in
that interval fits every measurement; and the tier that is unaffected by
construction cannot validate it.

### What did not work on the bound, and why it is still worth recording

- **Excluding the empty column from pricing.** With the empty set priced, its
  score of 0 forces `ObjBound >= 0`, so the certification test `ObjBound <= -mu`
  is unreachable whenever the cardinality dual is positive, and on one instance
  that dual was positive in 88 of 98 rounds. Removing the empty column makes
  certification *possible* and still lost, because the harder pricing problem
  returns a looser `ObjBound`, which the Lagrangian bound reads directly. The two
  uses of the pricing model have opposite needs: generation and bounding want an
  easy problem, certification wants the legal column set. Splitting them, with a
  reserved slice for one strict attempt at the end, still lost.
- **A cardinality-aware edge bound** on the pricing problem, `e(B) <= (1/2) sum_v
  min(deg(v), s-1)`, valid and genuinely tighter than a degeneracy bound, paid
  nothing. Three separate attempts to strengthen the pricing relaxation all
  failed, which is the evidence that the pricing relaxation was never the
  binding constraint.
- **The missing capacity row.** Adding the pairwise model's capacity constraint
  to the compact model, `sum_{u in N(v)} w_u (1 - e_uv) <= upper - w_v`, made its
  bound leave zero for the first time, from 0 to 82 and 0 to 193 on two
  instances. It still lost, because the regime where it helps is the regime where
  the other formulation is already dispatched. It does correct the explanation
  though: the compact relaxation is vacuous partly because of a missing row, not
  only because of symmetry. Necessary, not sufficient.

### Process lessons that cost real time

- **A build script that exits 0 is not a build that succeeded.** A LaTeX package
  added to fix a layout warning was not installed; the build failed and produced
  nothing, while the generator still exited 0. Four experiments were reported
  with a page count and a warning count read from a stale artifact and a failed
  log. Verify the artifact and its freshness, not a proxy.
- **Re-run a verification, do not cite it.** A patch series was verified to
  rebuild the shipped file byte-for-byte at ten patches, silently stopped doing
  so when infrastructure commits that improved no metric were committed without
  being exported, and the stale claim was repeated for nine experiments. Export a
  patch for every commit that stays in the lineage, including correctness and
  infrastructure commits a later accepted change depends on.
- **A probe locates a mechanism; only the full benchmark decides.** A change that
  improved no incumbent on five instances improved the full tier by 1.8%, and a
  change that looked neutral on probes regressed the primary tier by 3.8% while
  improving the secondary one. Probe to find out *why*, measure to find out
  *whether*.
- **Chase the diagnostic counter, not the headline.** The regression above was
  worth more than its verdict because of a secondary count, runs finishing with
  no incumbent, which rose from one to two. A better heuristic cannot cause that,
  so the number proved the selection logic was broken rather than the idea.

### Correcting two claims made earlier in this entry's session

Both errors have the same shape: **an incumbent was treated as an optimum.**

- The set-partitioning relaxation was reported tight because its LP equalled the
  incumbent on five instances at k = 4. At k = 16 it appeared to have a 3.7% gap
  against an "optimum" of 100 that was merely the best known solution. A better
  heuristic then found 97, which was proved optimal, and the LP value of 96.33
  rounds up to exactly that. The relaxation is far tighter than the correction
  claimed; where the optimum is genuinely unknown, no statement about tightness
  can be made at all.
- A gap metric computed as `|obj - bound| / obj` only when `obj > 0` records a
  proven cut of zero as a gap of 100, the worst possible value for the best
  possible outcome.

## A finding recorded against a component expires when that component is replaced

This is the most transferable result of the session, and it was sitting unused
for thirty experiments.

Twenty early experiments tuned solver parameters against the first formulation.
One of them rejected an emphasis setting decisively, at 67.95 against 54.87, and
that rejection was then carried forward as though it were a fact about the
problem. It was a fact about **that model**, which was the only model at the
time. The session afterwards replaced its central formulation twice without
revisiting any of those twenty results.

Re-measured on the formulation that now solves most instances, **every** nonzero
value of the rejected parameter beat the default, on both tiers: 22.678 to 22.063
and 22.182 on one, 26.276 to 25.853, 25.626 and 25.736 on the other. The setting
adopted is worth 2.5% of the real-world metric, and nothing about it was hard;
it had simply been ruled out on evidence that no longer applied.

**The general rule: when a component is replaced, every conclusion measured
against the old one becomes unsupported, and the backlog of those conclusions is
worth re-testing before inventing anything new.** A rejection is cheaper to
re-test than a new idea is to invent, so this backlog is the highest-value queue
in a long session. Clearing the remaining three parameters produced no further
reversal that survived both tiers, which is itself the useful bound on the idea:
one reversal in four re-tests, and the one that reversed was worth more than
several experiments of original work.

Two details from that sweep are worth keeping separately:

- **A bit-identical metric is information, not a null result.** Setting cuts to
  aggressive changed nothing to six decimals, because the emphasis setting
  already adopted raises cut generation on its own. The two knobs are not
  independent, so their effects must not be read as separable.
- **A measured property of a model is not a property of the problem.** Turning
  cuts off was once worth only 1.87%, which was reported as a property of this
  problem. On a model whose relaxation is vacuous there is nothing for cuts to
  tighten, so that number described the model. On the current formulation,
  turning cuts off costs 2.9%.
- **The one rejection that held, held for a stated reason.** Symmetry detection
  remains neutral, because the current formulation has no block symmetry by
  construction. A conclusion backed by an argument about the model survives the
  model being replaced; a conclusion backed only by a measurement does not.

## When two benchmark tiers disagree, say which you optimised

Three times in this session a change won one tier and lost the other by under a
percent: an emphasis setting (one tier preferring 1, the other 2), a presolve
setting (winning the synthetic tier at 22.050 against 22.182, losing the
real-world tier at 25.717 against 25.626), and a warm-start change. These are not
noise, since both tiers here repeat bit-identically, and no amount of further
measurement resolves them.

What worked was to treat the choice as a judgement and record it as one: adopt
for the tier that matches the stated objective, state the other tier's
preference and its size, and discard outright when the net is a wash rather than
carry a non-default parameter for nothing. The failure mode to avoid is picking
the tier that happens to favour the change and reporting a clean win.

## A vacuous relaxation tells you how to spend the budget

The strongest single result of the later session came from the solver's own log
rather than from a new idea. On the largest sparse instance the log read

    Root relaxation: time limit, 123218 iterations, 298.97 seconds

The relaxation consumed the entire budget and never finished, at one node. That
relaxation is also vacuous by construction: setting every assignment variable to
1/k satisfies every row with no edge cut, so its value cannot exceed a floor
already in hand. Put together, those two facts answer a budget question *before
any measurement*: a search phase that cannot finish its root relaxation can only
pay through branching it never reaches, so its time is worth more to any method
that yields a bound whenever it is stopped.

Moving a single budget share on that path alone, from 0.3 to 0.6, gave the
largest synthetic-tier gain since the formulation change, 22.182 to 21.785, and
0.66% on the real-world tier, with the three near-regular sparse graphs
improving by 8 to 10 gap points each.

**The general rule: a relaxation you can prove vacuous is not merely weak, it is
information. It tells you in advance which phase of a hybrid can earn its time,
which converts a tuning question into a deduction.**

## Do not fit a discriminator on a handful of instances

Six instances sat on that path and split four to two: three near-regular sparse
graphs wanted the bound phase, one skewed-degree circuit graph wanted the search
phase, two were already proven either way. No feature separates them. The two
decisive cases have 2395 and 2048 nodes at average degree 6.23 and 5.98, nearly
identical, and want opposite treatment.

A threshold drawn from those four points would have produced a better benchmark
number and a worse program. The change shipped is one share value on a path
split that already existed. The same caution applies to a density threshold
adopted earlier in the session: it has no instance in its evidence between
degree 6.0 and 7.6, so any value in that interval fits every measurement equally,
and the tier that is unaffected by construction cannot validate it.

## Measurement errors cost more than wrong hypotheses

Final tally over seventy experiments. The hypotheses were mostly sound; the
instrumentation around them is where the time went.

- **Comparing a short probe with a full-budget run** (three times). Twice the
  wrong number reached a written report before being caught. A probe at a
  sixth of the budget said 86% where the tier said 18.5%, which looked like a
  catastrophic regression and was a unit error.
- **Running a validation gate against a stale binary** after a build failed, and
  reporting its clean result.
- **Comparing against a baseline two experiments old**, which made a correct
  result look impossible.
- **Using a reading taken while other solvers were running** to overturn a
  property established over sixty experiments. Three clean repetitions then
  agreed to six digits: the tier was exactly reproducible and the reading was
  contaminated.
- **Trusting a generator that exits 0** when the build inside it failed, so four
  experiments were reported from a stale artifact.
- **Citing a verification instead of re-running it**, which hid a broken patch
  series for nine experiments.

Three of these are mechanically preventable and now are, by a guard in front of
the frozen harness: it refuses to measure when the binary is older than the
source, waits for the machine to go quiet, and prints the tier's time limit on
every run. Its own first version failed open, reading a process count that could
arrive as two lines, so the comparison errored and the script measured anyway.
**A check that fails open is worse than none, because it is trusted: self-test
it.**

Two are habits rather than checks, and they are the ones worth carrying to any
project:

- **A measurement that contradicts arithmetic is evidence against the
  measurement first.** If a change can only lower a per-instance score and the
  aggregate rises, repeat the run before revising anything. Repeating cost
  eleven minutes; the alternative cost a public retraction of a correct claim.
- **When the knob under test changes nothing, the difference is not coming from
  the knob.** Pool sizes 1, 2 and 5 giving byte-identical output is what exposed
  the third probe-against-tier mismatch. That check is cheaper and more reliable
  than remembering which budget a number came from.

## A consumer that discards what the producer earned

Three defects in this session shared one shape: code understating a result it had
already established.

1. A gap computed only when the objective was positive, so a proven cut of zero,
   the best possible outcome, was recorded as the worst possible value.
2. A proof flag gated on pricing certification, although the Lagrangian bound it
   also computes is valid on its own.
3. A reported bound taken from the solver alone, so on instances whose
   relaxation never finishes it reported zero while a floor proven minutes
   earlier sat unused. Fixing it took two of the hardest instances from a gap of
   100 to 81.1 and 97.0.

**The general rule: where one component consumes another's output, check whether
the consumer is throwing away what the producer earned.** None of the three was
visible from the component that did the work; all three were visible one layer
up, and the third was found only by reading the logs of the worst instances.

## Environment

C++ with Gurobi 12.0.3, single-threaded solves with a hard `MemLimit` plus an
address-space `ulimit` so that 36 instances run in parallel without risking the
machine; peak RSS was only 78 MB per run, so memory never bound. 128 physical
cores, 755 GB RAM. Graphs of 100 to 400 nodes with average degree 3.6 to 6.0 for the fast
tier, plus a real-world tier of 14 graphs from 62 to 4096 nodes and average
degree 3.5 to 43.3.

## A component can matter enormously and still be tuned wrong

The largest single gain of this session, five percent of the real-world
metric, came from a discarded experiment's control rather than from any
hypothesis.

The sequence is worth copying. A set of constraint rows is seeded into the
model before solving, with a budget on how many. Asking whether the budget was
right, the sweep said no: a larger budget was worse, a smaller one no better,
the inherited value already best. That is a discard. But the same sweep
included a control, the budget set to zero, and removing the rows entirely cost
**23.7%** of the metric.

Those two facts together say something neither says alone. The component
carries a quarter of the metric, and its size is already right, so the only
remaining degree of freedom is **how it allocates what it spends**. That
question had not been asked in seventy-six experiments. The loop walked nodes
in index order and stopped when the budget ran out, so on the instances where
the budget actually truncated, the first third of the nodes received every row
belonging to them and the rest received none. Spending the same number of rows
as a per-node quota was worth 5.0%; letting each node keep a fixed share of its
own candidate rows, so the hubs get proportionally more, was worth a further
2.1%.

General form: **when an ablation shows a component matters and a sweep shows
its size is right, examine how it allocates.** An arbitrary allocation inside a
valuable component is the most likely place for a large gain to be hiding, and
nothing in the metric points at it, because the component is already working.

## Where a constraint enters matters more than how many of them there are

The same inequality family is used in two places in this solver: some rows are
seeded into the model before the first relaxation, others are separated by a
callback during the search. Both were measured by ablation in the same session.

- Crippling the callback's separation, to one cut per call over two candidate
  partners, cost **one unit of bound out of 358**.
- Removing the seeded rows cost **23.7% of the whole metric**.

Same mathematics, opposite leverage. A seeded row is present before the first
relaxation is solved and therefore shapes what the root cut loop builds on; a
separated row arrives afterwards and can only trim what that loop has already
produced. If a formulation offers both routes for the same family, the early
route is where the value is, and an experiment that tunes the late route can
look like a test of the family when it is not.

Earliness is necessary and not sufficient: a counting bound seeded just as
early bought nothing at all, because the solver derived it unaided. The
question to ask of a seeded row is whether the solver would have found it.

## A starvation control separates an exhausted mechanism from an unwired knob

Three experiments in a row produced readings identical to six digits, and the
cause was different each time: a constant swept on a code path the bound does
not come from, a new separator placed after a `return` and therefore never
executed, and finally a mechanism genuinely saturated at its default.

Identical readings cannot distinguish these. What distinguishes them costs one
run: **set the knob to a value that must hurt.** If the metric moves, the knob
is wired and the mechanism is saturated; if it does not, the knob is not
reaching the code. Starving the separator moved the bound by one unit, proving
both that the wiring worked and that the mechanism was nearly irrelevant;
restricting the root cut rounds moved it by thirteen, proving that mechanism
real but already saturated.

Corollary, learned the expensive way: **when a change moves nothing at all,
suspect first that it did not run.** Read the control flow of a callback before
extending it. In one of these cases a routine already existed, thirty lines
above the edit, doing exactly what the new code was meant to add.

## A derivation about one element of a set is not a derivation about the set

A clean argument said which rows to prioritise. The constraint is
`y_uw + y_wv - y_uv <= 1`; when the outer pair is non-adjacent, `y_uv` carries
no objective, so the row is satisfied for free by raising it, which is the very
mechanism that makes this relaxation vacuous. Rows on triangles couple three
variables that all carry objective. Prioritise the triangles.

It lost half the bound on the densest instance, 3350 down to 1681.

The argument is correct about one row in isolation and wrong about a set of
them, because the free variable appears in many rows at once: raising it to
satisfy one violates others, so the weakness does not compose and the
open-wedge rows constrain a great deal collectively. The prioritisation also
quietly undid a measured result from two experiments earlier, since on a
clustered graph the triangles sit in the dense neighbourhoods and taking them
first reconcentrates the budget that spreading had just improved.

**When a derivation contradicts a measurement, the measurement is the thing
that was actually observed.** Three failures in this session share this shape:
locally correct analysis, globally wrong conclusion, each overturned by one
cheap ablation.

## Close a subsystem by naming the knobs tried, not the subsystem

After cut aggressiveness, separator reach and root-round count all saturated on
one formulation, the session recorded the subsystem as closed and stated that
its bound was what the formulation yields. Two experiments later the same bound
rose from 358 to 554, with no new cuts and no new formulation, by spending the
same rows in a different place.

What had saturated was the cut machinery proper. The allocation of the seeded
rows was a fourth knob in the same subsystem that the enumeration had missed.
Recording a subsystem as closed is still worth doing, because it prevents
re-entry, but the claim should name the knobs actually tried: the enumeration
is never known to be complete.

## Constants that were picked and never measured have no prompt for revisiting

A finding gets revisited when something it depended on changes. A fitted
constant gets revisited because it was fitted. **A value chosen once and never
measured has neither prompt**, and can survive an entire session.

The share of the time budget given to the warm-start heuristic was set when the
warm start was first added and inherited for seventy-three experiments,
including several that tuned the machinery directly around it. Measured, it was
five times larger than needed. A quarter share read identically to a tenth,
which proved the cap was not binding at the inherited value, so the gain was
the search phase recovering time the heuristic never used.

Two practical notes. Audit such constants by asking which were ever the subject
of an experiment, not which look suspicious. And when cutting a heuristic's
budget, check the safety property explicitly: a run left with no feasible
solution shows up in an aggregate gap as difficulty, not as failure.

## Standing after eighty experiments (superseded below)

| tier | baseline | best | change |
|---|---|---|---|
| synthetic, n <= 400, 60 s limit | 64.93 | 21.73 | **-66.5%** |
| real-world, n <= 4096, 300 s limit | 34.49 | 23.03 | **-33.2%** |

Twenty-three changes kept of ninety tested. Most of the real-world gain came from
four places: a hybrid that spends part of the budget deriving a proven floor
from a Dantzig-Wolfe relaxation before branch and bound starts, a pairwise
formulation used wherever the assignment one is hopeless, a warm start that
offers the solver only partitions its own model accepts, and the allocation of
the seeded constraint rows described above. The proven frontier moved much less
than the gap did, from four instances to five, and the honest summary is that
quality improved far more than reach.

## Measure the measuring instrument before trusting a small margin

Eighty experiments in, a change that added one line of output and two clock
reads moved the primary metric by **0.13%**. The same binary run twice differs
by **0.007%**.

The cause is systematic rather than random. One phase of this solver is
budgeted on wall clock, deliberately, because accumulating only the solver's
own reported runtimes let it overrun the limit it was given. A single flush per
run therefore changes how many pricing rounds fit in the slice, which changes
the column pool, which changes the result. So the tier is reproducible for a
fixed binary and comparable across binaries only above roughly a fifth of a
percent.

Three consequences worth carrying into any session:

- **Differences below the band are inconclusive**, not small improvements. The
  very next experiment produced a 0.006% difference that would otherwise have
  been recorded as a win.
- **"Reproducible to six digits" is a claim about repeated runs, not about
  comparisons.** Both are true here and only one of them is what a verdict
  rests on, and for twenty experiments the distinction was being used wrongly.
- **Measure each tier's own band.** The synthetic tier here reproduces
  *exactly*, twice to six digits, so a 0.34% difference on it is a real effect;
  the real tier, with five times the budget, is the noisier of the two. The
  intuition that a longer benchmark is a steadier one was simply wrong, because
  what makes it noisy is the wall-clock phase, not the length.

A related bookkeeping trap: a metric that is carried forward rather than
re-measured, because an experiment was judged on another tier, is
indistinguishable from one that was measured. Seven entries here cited a
synthetic figure belonging to an earlier commit before an unrelated re-run
exposed it. **Mark a carried number as carried.**

## A wasted resource is not an opportunity until something is waiting for it

Instrumenting the budget split revealed that when the bound-deriving phase
finishes early, the remainder is handed to neither phase: one run certified in
2.4 seconds of a 90 second slice and the search was still given only its fixed
share, so the run used 212 seconds of its 300.

Fixing it changed nothing measurable, and the per-instance check says why: the
runs that finish early are the easy ones, which prove optimality inside the
reduced share anyway. The waste was real and sat precisely where nothing needed
it.

This happened twice in three experiments. **Finding that a resource is wasted
says nothing about whether anything was waiting for it**, and the appealing
next step, fixing the waste and claiming the fix, is wrong both times.

## A component's own output is not the objective

Within the bound-deriving phase, only one part produces a bound, and it runs
only once the cheap part goes dry, which on most instances never happens: 24 of
42 runs spent their entire slice and reported no bound at all. Capping the
cheap part worked exactly as intended. Bounds became more numerous, 18 of 42 to
22, and markedly better, with new values of 640, 367 and 278 where the previous
best below the maximum was 277.

The primary metric got **2.9% worse**, and one instance accounted for most of
it: a stronger bound is a stronger row in the model that consumes it, and there
the constrained search reached exactly the floor it was given where the
unconstrained one had found far more.

I had chosen the component's own output, bound count and bound quality, as the
signal to optimise, because that is what the component produces. Both targets
were hit and the objective lost. Had the experiment stopped at the component's
metric it would have shipped a regression labelled a success.

Related and equally transferable: **a provably valid lower-bound row is not
reliably helpful.** Removing it costs 0.93% across the tier, so it prunes on
most instances; on one instance it has now twice destroyed several hundred units
of bound, once as a counting row and once as a stronger floor. Validity and
strength do not predict which happens.

## Ask for a different source, not more of the same

Two consecutive refutations shared a shape that only became visible from the
experiment that followed them.

Every partition this solver produced came from one heuristic, run 48 times with
different seeds and preconfigurations. On the instance nearest a proof it
plateaued at 259 while 255 was known to exist. Two experiments then asked for
more of it: spread the trials across more preconfigurations, and raise the
solver's own feasibility effort. Interleaving lost 0.34%, and the feasibility
effort was identical at ten times the default, at the default, and switched off
entirely, which a starvation control confirmed rather than a null reading.

The third experiment asked for a *different* source. The column generation pool
already held feasible blocks; its master's rows already defined a partition; so
solving that master over its own columns as an integer program assembles a
partition rather than searching for one. It returned **253** at the first
attempt, beating the 48 trials (259), a full search of the pairwise model (254)
and the hybrid at four times the budget (255), and it cut that instance's gap
from 3.09% to 0.79%. On another instance the assembled partition meets the
bound the same phase proved, so optimality now follows with **zero search
nodes**.

The generalisable form: when a producer plateaus, count how many genuinely
distinct producers the system has. Breadth within one source, and more effort
spent on one source, are the same request. Note also the cost asymmetry: the
principled fix for the underlying weakness, a relaxation degenerate under block
relabelling, is branch and price and amounts to a rewrite, while this reuses a
pool that was already being built and spends ten seconds on a small integer
program.

## Optimise the objective, not the proxy you can move

After twenty experiments of steady progress the gap had fallen by nearly a
third while the number of instances *proved* had not moved at all. Gap is what
the harness measures; proofs are what the work is for.

Stopping to ask what blocked the nearest instances was worth more than another
sweep. Re-running the three closest at four times the budget showed that their
incumbents were not optimal, which relocated the problem from the bound, where
roughly fifteen experiments had been spent, to the incumbent. Tracing the
phases on one of them then relocated it again: the search explored 575 nodes in
210 seconds at about 900 simplex iterations a node, so neither end moved
because a single relaxation is expensive, not because any mechanism was
missing. Three diagnostics in a row each overturned the working model, and the
change that followed them was the largest of the stretch.

**Periodically re-derive what actually blocks the goal.** A proxy that has been
improving for twenty experiments is the most comfortable place to keep working
and not necessarily the place where the goal is lost.

## A regression gate covers the paths its cases exercise, and says nothing about a new one

Fourteen instances of known optimum had passed after every change for ninety
experiments, so the gate had become the thing I trusted before believing a
number. Then a branch-and-price search was added, and three separate defects in
it each produced a lower bound *above* the optimum: a tree that reported 259
against an optimum of 252, a node bound taken from an unconverged restricted
master (an upper bound on that node's relaxation, never a lower one), and an
infeasible master read as an empty subtree when a merge branch had merely
switched off both singletons. The gate passed 14 of 14 through all three,
because its instances are small enough that the new code path is never reached.

What exposed the first defect was checking one instance whose incumbent was
known from an earlier run, by hand, against the bound being claimed.

The lesson is not that the gate was badly chosen. It is that a regression gate
is evidence about the paths its cases exercise, and a new search procedure is by
construction a path none of them exercised. Adding one means adding its own
adversarial check at the same time: force the new path on with a deliberately
wide trigger so the existing cases do reach it, and confirm the known answers
survive. Doing that afterwards, on the next change, is doing it too late. A
bound above a known optimum is the one error class that cannot be caught by
reading the bound logic, because in all three cases the bound logic was right
and its surrounding bookkeeping was wrong.

## Two phases sharing a budget are not two independent consumers of it

A floor phase was given a fixed thirty percent of the time limit, and the figure
looked like an obvious thing to tune. Both directions were tried on the same
instance. Extending the floor while its bound was still climbing cost that
instance 2.78 to 4.44. Stopping the floor once its bound had stalled, handing
the remainder to the search, cost the same instance 2.78 to 5.56.

Both lost because the floor phase's output is an *input* to the search, handed
over as a row. Time moved out of the floor does not arrive at the search as
extra time; it arrives as extra time and a weaker row. On that instance the
floor fell from 157 to 153 and the search, with forty more seconds, returned a
worse bound than it had with four more units of floor. A split between phases
that feed each other is not a split between competing consumers, and a knob that
loses in both directions is at a local optimum and should be left alone.

## A trigger reading "still improving" selects the phase that is losing

The extension above fired when the bound had improved recently, which sounded
like evidence that continuing was worthwhile. It is first of all evidence that
the phase has *not converged*, and on this problem the instances where the floor
phase has not converged are precisely the ones where it is the weaker of the two
ends and the search earns the bound. So the rule spent more time on the losing
phase exactly where the other was winning, and the one instance it helped was
the one whose floor was genuinely productive.

Checking which cases a condition fires on, rather than only that it fires, would
have inverted the prediction before the experiment ran. "Still improving" and
"worth continuing" are different propositions, and on a two-phase method they
can be anti-correlated.

## A change can improve most cases and still be correctly rejected

One experiment improved seven of forty two instances and harmed three, and lost.
The objective is a shifted geometric mean of percentage gaps, which treats a
doubling from 2.78 to 5.56 as a far larger move than a fall from 97.6 to 95.1.
The metric therefore pays most for protecting cases that are nearly solved and
almost nothing for progress on hopeless ones.

For a session whose aim is proofs that weighting is the right one, and the
verdict stands. But it is worth knowing explicitly rather than discovering it
through a surprising rejection, because it tells you which changes can ever win:
on this objective, a change that trades a near-proof for broad improvement
elsewhere is unwinnable however many cases it helps. State what the aggregate
rewards before reading a per-case table, or the table will look like it
contradicts the verdict.

## An objective row propagates nothing when it pins no variable

Asking the decision question instead of the optimisation one, by adding a row
stating the cut is at most one below the incumbent, is a strong technique and
did nothing here: it fired on two of forty two runs and settled neither. The
reason generalises. Propagation pays on a row that pins variables, and this
objective is a sum over hundreds of unit-coefficient edge terms, so bounding it
below a threshold forbids no individual assignment and leaves nothing to deduce.
The technique belongs where the objective is tight over few variables. Sixty
four more explored nodes was the whole of the benefit.

## Instrumentation can freeze without lying

Two readings nearly became results. A reported `runtime` field was assigned
inside the pricing loop, so it froze when that loop ended and a subsequent phase
that consumed 223 seconds appeared to cost zero; only `/usr/bin/time` showed the
301 seconds actually elapsed. Separately, a guard script re-aggregates the
previous run's logs before a new run overwrites them, so grepping a summary
early returns the *last* experiment's number, correctly formatted and entirely
wrong for the question being asked.

Neither was caught by reasoning. Both were caught by an independent measurement
and by waiting for a completion marker. When a number will decide whether a
change is kept, it is worth asking what would have to be true for the instrument
to be reporting a stale or partial value, and checking that cheaply, before the
number enters a table.

## Keep per-case measurements, not only the aggregate

For most of this session a tier run produced one number and overwrote the
per-case logs. A one percent regression then had to be re-run to discover that
it came from two cases out of forty two, one of which the change had plainly
improved. The diff between two per-case tables located the mechanism in one
reading; the aggregate alone could not have, at any length.

Snapshot the per-case results after every benchmark. The cost is a directory
copy, and the alternative is paying for a second full run whenever a result is
surprising, which is exactly when understanding it matters most.

## A bound that cannot see eigenvalue multiplicity is not a bound

The strongest remaining idea was a perturbed eigenvalue bound: for any vector
of node weights summing to zero, half the weighted sum of the smallest
eigenvalues of the perturbed Laplacian is a valid lower bound on the cut. It is
cheap relative to search and it is strong exactly where the label relaxations
give nothing.

The first implementation used single-vector Lanczos with a residual correction,
on the reasoning that correcting a Ritz value by its residual norm certifies an
eigenvalue near it. That is true and it is not what the bound needs. The bound
needs the k *smallest* eigenvalues, and a Krylov space built from one start
vector meets each eigenspace in at most one dimension, so a Lanczos run cannot
see multiplicity at all. On a graph with 396 connected components, and hence
396 zero eigenvalues, it returned 10.8 where the true value is 0.

The consequence is worse than a weak bound. A run records a proof when its
bound reaches its incumbent, so an inflated bound shrinks every gap and
manufactures proofs at the same time, and the headline numbers all improve
together. The 14-case regression gate passed throughout, because its graphs are
connected with simple spectra.

What caught it was a sweep over every run in the tier asking whether any bound
exceeded a known feasible cut. That check now runs after anything that touches
a bound, and it is the only one of the three gates here that can see this class
of error.

The sound version computes every eigenvalue by Householder reduction and a QL
sweep, which returns multiplicities by construction, and subtracts a rounding
margin so the result is a lower bound in floating point as well as in theory.
It scored very slightly better than the invalid one, so the error bought
nothing even before it was caught.

## A better bound can make a solver worse through a path unrelated to its correctness

Having made the eigenvalue bound sound, handing it to the search made two runs
much worse: on one instance the final bound fell from 647 to 191 when the
search was given a correct floor of 191. The obvious explanation, that the
cubic eigenvalue solve had stolen the time, was wrong, and so was the first
gate built on it.

There were two side channels, and both had to be closed before the gain
appeared.

The first was the portfolio's own abandon rule, which asked whether the search's
bound had left the floor it was handed and yielded the budget if not. That rule
was written when the floor could only come from the rival formulation, where it
is good evidence: a search that cannot beat what the other method already
achieved is not earning its time. A floor obtained by an unrelated relaxation
carries no such evidence, but the rule could not tell the two apart, so a
*stronger* bound made a working search look stuck and it quit after 56 nodes.
The tell was in the log all along, as a runtime of 125 seconds against a limit
of 300.

The second was that the floor is also added to the model as a row. It is a
single dense constraint over every edge variable, and with it the root LP spent
four times the simplex iterations and finished sitting at the row's own value.
Removing the row changes no reported bound, because the reporting path already
lifts any bound to the proven floor, so the row buys only pruning, and it was
not buying any.

The two are coupled, which is why neither alone showed a gain: with the rule
fixed and the row still present the run still ended at 191.

The general shape is worth naming. A new bound can be valid, and can still cost
you through any machinery that was written when bounds came from one place and
quietly assumes they still do. No validity check sees this, because nothing is
invalid. Only a per-instance comparison against the version without the change
does, and only if you read what the run *did* rather than the number it
reported.

## Gate on what you are trying to predict, not on a proxy that happened to separate your sample

The eigenvalue phase costs cubic time, so it has to be spent only where it
pays. The first gate asked whether the *pricing* floor was weak. That is the
wrong question: the phase competes with the search, so what matters is whether
the *search* will be weak, and the two differ.

A same-binary control with the phase switched off showed it winning by
hundreds to thousands where the search fails and losing where the search works.
In that sample the separator looked like instance size, since the search won on
the two instances of 198 and 453 nodes and lost on those of 769 and 1133, so a
size gate went in between them and the change turned from a 1.0 percent loss
into a 5.6 percent gain. The benchmark resolves the crossover no more finely
than that interval, which is worth stating rather than quoting a threshold.

Raising the ceiling later showed size up as the proxy it was: the same graph
wants the phase at one value of k and not at another, which no property of the
instance can express. A gate on an instance property cannot answer a question
about a run.

Note also that the control has to be the same binary with the feature off, not
the previous best. The previous best here was measured before an unrelated fix,
and comparing against it would have charged this change for someone else's
difference.

## Three gates, and what each one cannot see

This session converged on three checks, and the instructive part is that each
caught a class the others could not.

- A 14-case regression gate of instances with known optima. It catches an
  answer that is simply wrong. It said nothing about three soundness bugs in a
  branch-and-price implementation, nor about the invalid eigenvalue bound,
  because its cases never reach those paths. It is a regression test, not a
  safety net.
- A validity sweep over every run in the tier, asking whether any bound exceeds
  a known feasible cut. This is the only check that sees an inflated bound, and
  the only one that could have caught the Lanczos error.
- A rebuild of the published patch series from the baseline commit, checked byte
  for byte against the shipped file. This caught two commits that had never been
  exported, one of them behavioural: anyone applying the series would have got a
  program reporting a bound of 0 where the shipped one reports 179. Worth noting
  that a patch cut from a commit written on top of a later-reverted experiment
  does not apply to the series at all and has to be re-cut against it.

Each was added after the class of error it catches had already occurred.

## Standing after one hundred and ten experiments (superseded below)

Baseline geometric mean gap 34.49 on the real-world tier, now 20.77, with the
hundred and tenth experiment measuring. Five of forty two runs proven optimal.

What is settled by measurement rather than left open:

- Both label-based relaxations are vacuous on these graphs. Every node
  fractionally in every block satisfies each row with nothing cut, so the root
  bound is zero on every instance at every k, by hand and not by experiment.
- The Dantzig-Wolfe relaxation is tight. On the instance nearest a proof it
  certifies at 250.76 against an optimum of at most 252, which also proves that
  no further column generation can close that instance.
- Branching in the master, by Ryan and Foster's rule, is therefore the only
  remaining remedy there, and it costs about fifteen seconds a node: 223 seconds
  buys fifteen nodes where a proof needs a tree of another order. Correct, and
  irreconcilable with a 300 second budget.
- The perturbed eigenvalue bound is the only technique found here that gives a
  real bound where both label relaxations give zero, and it is worth two to nine
  times the pricing floor on the instances where that floor is near nothing.
  It is useless where the pricing floor is already close to the incumbent.
- The time split between the two phases is at a local optimum, losing in both
  directions.
- Closed with the knobs named: cut machinery on the pairwise path, Gurobi's
  symmetry detection, cuts, presolve, heuristics, and the LP algorithm, where
  barrier costs one instance fifteen points of gap because the basis every later
  node needs has to be recovered by crossover.

## A phase inserted into a pipeline whose budgets already summed to the limit

The pipeline gave its first phase `frac` of the time limit and its second
`1 - frac`, which sums to the budget by construction. A third phase was later
inserted between them, and its time was pure addition: every run that used it
exceeded the limit it was given, by up to 145 seconds on a 300 second budget,
while the control runs it was compared against had the phase switched off and
kept to the limit. Four experiments were accepted on those comparisons.

Two things kept it hidden. The harness allowed the nominal limit plus 120
seconds, a sensible allowance for process startup that quietly absorbed most of
the overrun. And the program's own result line reported the solver's runtime,
which is true of the final phase and silent about the two before it; that field
was read as the run's duration for four experiments.

Re-measured with both sides held to the same limit, the phase was still worth
seven percent, so the conclusions survived. That is luck rather than process.

Transferable: when adding a phase to a pipeline under a time limit, state where
its time comes from and check that the shares still sum to the budget. Time
runs end to end from outside the program, against the nominal limit, before
reading any comparison off the harness. Do that before measuring the
benchmark's noise: whether the limit is enforced is the more basic property of
the two, and the refinement is worthless if it is not.

## A gate justified by a proof about the wrong quantity

A gate skipped the eigenvalue bound on any graph with at least k connected
components, reasoning that such a graph has k zero Laplacian eigenvalues and so
a bound of zero. The reasoning is correct about the unperturbed Donath-Hoffman
bound. The code computes a perturbed one, and adding a diagonal whose entries
sum to zero is precisely what can lift those zeros. On one instance the gate
returned nothing where the ascent returns a bound of 3571 against an incumbent
of 6103, forty points of gap.

Being provable made it harder to catch rather than easier. A tuning constant
invites a probe; a derivation invites none, so the gate shipped on a proof plus
a single instance where the ascent genuinely cannot help. It also shipped in
the same commit as a change worth 5.6 percent, so the aggregate endorsed a
commit holding both a large gain and a loss, and the loss stood for ten
experiments.

Transferable: when a derivation justifies skipping work, name the quantity it
is about and confirm the code computes that one rather than a variant. Measure
a gate anyway, on an instance where the skipped work could plausibly pay. Never
put a gate and an improvement in one commit, because the metric cannot separate
them.

## Stopping rules need the exit path the instance actually takes

Two stopping rules in this session were keyed on a stall counter that advances
only when the ascent accepts a step. The first also counted rejections, and
stopped a monotone ascent early: more budget, worse bound, which is impossible
for a monotone process and was the signal that found it. The second was aimed
at an instance whose ascent never accepts a step at all, since every trial is
rejected and the step size halves until the loop leaves by that threshold
instead; it made no difference to the second, at any setting.

The rule that worked was keyed on the quantity that decides the outcome rather
than on the loop's bookkeeping. The reported bound is the floor of a continuous
value, so a value below one cannot produce any bound however long the ascent
runs, and giving up there forfeits nothing.

Transferable: before writing a stopping rule, determine which exit path the
target case actually takes, by measurement rather than by reading the loop.
Prefer a condition on the quantity that determines the result over one on a
counter that approximates it.

## An upper limit on what a method can achieve is not a prediction of what it will achieve

A bound family was discarded once against the cheapest version of its inner
subroutine, then reopened by computing an exact ceiling on the family itself.
The bound in question reads a graph's bottleneck: route one unit of flow between
every pair of nodes, and since every separated pair must cross the cut, the cut
is at least the number of separated pairs divided by the largest load any edge
carries. Any routing gives a valid bound, so a routing that spreads load gives a
better one, and the first implementation used plain shortest paths, which on a
mesh concentrate load at the centre.

The ceiling is exact and easy: any routing's total length is at least the sum of
shortest-path distances, so the largest edge load is at least that sum divided by
the number of edges, which caps the bound at separated pairs times edges over the
sum of distances. On four instances the ceiling read 222, 344, 458 and 1304 where
the bounds in hand were 44, 51, 12 and 74. That looks like a large and
unexploited lead, and it is why the family was reopened.

It was closed again by two things, in the right order. First an analysis, written
down before measuring: the ceiling assumes every edge carries the average load,
and a graph with a bottleneck cannot route that way, because a bisection of c
edges must carry about a quarter of all pairs and therefore forces congestion of
at least n squared over four c, which caps the bound near 1.5 c, roughly half the
optimum. Then a probe of proper iterative reweighting, which cut congestion by a
factor of 3.8 and lifted the bound from 2.6 to 9.8 against the 44 already held,
with the curve flattening while another factor of 4.5 was needed.

The probe landed on the analysis, not on the ceiling, and the gap between the two
was the whole question. A valid upper limit on a method constrains it from one
side only; what it will reach is set by the instance's own structure, and that
needs its own argument. Both results were worth having: the ceiling said the
family was not obviously dead, and the structural argument said where it would
actually stop.

Two procedural points generalise. Computing the best possible value of a bound
family is far cheaper than improving its implementation, and it is the second
time in this session that doing so closed a family that would otherwise have
consumed a substantial build. And a discard recorded against a subroutine should
name the subroutine: the first discard here was a verdict on shortest-path
routing, and only re-reading it that way made the reopening worth attempting.

## A relaxation can be valid, cheap, and certainly vacuous

A model restriction was proposed, carried as far as a correctness argument, and
rejected without being implemented. In a pairwise formulation, where a variable
says whether two nodes share a block, dropping a variable for a non-adjacent pair
is a relaxation on every count: it leaves the objective alone, since non-edges
carry coefficient zero, it removes transitivity rows, and it removes a term from
the left side of a balance row. Restricting the model to pairs within a short
distance therefore keeps a valid lower bound, and shrinks it by orders of
magnitude. The motivation was measured rather than assumed: every large run
reported exactly one node explored with thousands of simplex iterations, so the
root relaxation was never finishing, and the build itself was timed at only 3 to 7
seconds, which located the cost in the relaxation rather than in construction.

Validity was never the problem. A block at four thousand nodes and sixteen blocks
holds about 256 nodes, while a distance-two neighbourhood in a mesh of average
degree six holds about 19, so the balance row would read at most 19 against a
limit of 255 and be slack. Every surviving variable could then be set to one,
which satisfies every transitivity row among them, and the bound is zero. On a
dense graph the opposite holds: a distance-two neighbourhood already covers the
graph, so there is nothing to drop. Vacuous where it saves anything, and saving
nothing where it is not.

The cost avoided was not the arithmetic but the refactor. Sparsifying the variable
set touches the index map, the objective, the warm start, the balance rows and the
lazy separation callback at once, which is the same profile as a change earlier in
this session that produced three soundness defects in half an hour, each of them a
lower bound above the optimum, none of them reachable by the regression gate. When
a relaxation's strength depends on a comparison between two sizes, compute both
sizes first: here it is the number of nodes a block holds against the number a
neighbourhood holds, and the comparison takes a minute.

## Keep the knobs that are nearly free, and count the resource rather than the items

Four heuristic configurations seed a solver with starting partitions. A trace of
every trial showed two of them never holding the best cut on any instance
examined, and dropping those two was expected to return about six seconds a run to
the search, which an earlier experiment had priced at roughly a tenth of a percent
of the objective per second. It returned half a second. The two dropped are the
fast presets: half the trials and a twentieth of the time. Two incumbents also got
worse, so they were not even free to remove.

The trace recorded what each configuration achieved and not what each cost, and
cost was the side of the trade the experiment depended on. Both numbers were
available from the same instrumentation, in the same run, for nothing.

When an experiment trades one resource for another, instrument both sides before
running it, and when a change is justified by what it saves, measure the saving
rather than inferring it from a count of items. Items are interchangeable only if
they cost the same, which is worth one line of output to check.

A second point, about bookkeeping rather than measurement. This experiment was
discarded but its instrumentation was deliberately kept, and the patch series
check then failed by nine lines, because patches are exported on a verdict of keep
and this kept code came from a discard. Kept code needs a patch whatever the
verdict on the experiment that produced it.

## A phase that produces nothing can still be the thing holding the bound

A pricing phase took 30 percent of the time budget, and a survey of every run
showed 23 of 42 ending it with a floor of zero, having spent the whole share. That
is the largest single pool of apparently wasted time in the pipeline, and at the
measured exchange rate for search time it looked worth several percent.

Two findings, in tension, and both needed.

A time-based abandon rule works, but only at the right fraction. Checking at half
the share, and abandoning when nothing has been certified, loses no floor on any
of the 42 runs while 14 of them reclaim the remainder. Checking at a third costs
1.87 percent, because floors that arrive between a third and a half are thrown
away. The reason a half is safe is worth stating: a floor that arrives late is
already positive when the check is made, so the rule cannot fire on the instances
it would damage. That is a property of the instance set and not a theorem.

The complementary finding is that the phase cannot simply be traded away on the
instances where it produces nothing quickly. Removing it entirely dropped one
instance's bound from 251 to 25, and giving it a larger share made bounds worse
and non-monotonically so, which says the floor is path-dependent rather than
improving with time. The share was separately confirmed optimal from both
directions.

Before reallocating a phase's budget, separate two questions that look alike: does
this phase produce nothing on this instance, and does this phase produce nothing
on this instance in the time it has. The first licenses removal and the second
licenses only an early exit.

## Instances a few edges short of a proof are short of search, and the search cannot be fed

Four runs ended within two to five edges of a proof, all on graphs of about a
hundred nodes, and the obvious reading is that they need a little more of
something. Running them at six times the budget settled which: two of the four
proved. One moved from both ends, its bound rising and its incumbent falling, so
the partition returned at the shorter budget was not optimal either and the true
optimum lay between the two numbers reported.

The time cannot be found inside the budget. Every phase that runs on those
instances is load-bearing, which was checked by removing each in turn, so the
search has what the pipeline can give it and needs about seven times more. That is
not a tuning gap.

Two things follow for anyone reading a near miss. A run a few edges short is
evidence about the budget rather than about the formulation, and the cheap way to
tell them apart is to re-run it long rather than to reason about the model. And
proofs obtained outside the benchmark budget are results worth recording, but they
are not improvements in a metric defined at that budget, and reporting them as
such would misstate what the session achieved.

## Standing after one hundred and thirty experiments

Shifted geometric mean of the gap on the real-world tier: 34.49 at the baseline,
19.86 now, a reduction of 42.4 percent. Five of 42 runs proven optimal inside the
budget, and two more proven outside it, at 112 nodes with sixteen blocks and 105
nodes with eight, where the published frontier for balanced partitioning at four
or more blocks is nearer fifty nodes. The validity sweep, which checks every run
for a bound above its own incumbent, is clean on all 42.

What the last ten experiments changed is mostly what is known rather than what is
computed. One change was kept, an early exit from a phase that has certified
nothing by the half-way mark. The rest closed routes: a congestion bound family
closed on a measured ceiling, a model restriction rejected on a two-size
comparison before implementation, a warm start portfolio confirmed to be earning
its place, and a near-miss analysis that located the remaining obstacle in search
time rather than in the formulation.

The three bound families now have measured limits rather than suspected ones. The
label-based relaxation is vacuous by construction and cannot be rescued. The
set-partitioning relaxation is tight where its pricing converges and intractable
above a few hundred nodes, and more time spent on it makes it worse rather than
better. The eigenvalue family is at its own optimum, confirmed by running its
ascent far past any stopping rule, so the optimiser that would normally be the
next step would buy nothing. What remains is a semidefinite bound, which is a
large build with no available solver, and that is the honest statement of where
the ceiling is.

## Measure a relaxation by removing the bound you seeded into it

Ten experiments in this stretch were spent on the strength of a relaxation, and
the most useful of them cost four runs and a flag that already existed.

A branch-and-cut pipeline that computes a bound in one phase and hands it to a
solver in the next will usually pass it on as a constraint: the objective is at
least this much. Gurobi's log then prints a root relaxation that is at least that
value, and it is easy to read that number as what the relaxation is worth. It is
not. On a 105-node instance at sixteen blocks the log said 251 and the final
bound was also 251, which looked like a relaxation that was strong but
unimprovable by branching. Removing the seeded row showed the pairwise
relaxation's own value on that instance was 38.25, and on three others it was
exactly zero.

The consequence is larger than the diagnostic. Both label-based formulations in
this project are now known to be vacuous or near-vacuous, the assignment one
provably and the pairwise one measurably, and only the set-partitioning
relaxation is tight. That single fact retrospectively explains four separate
experiments that each came back inert and were each attributed to something
else at the time: cut aggressiveness in two settings, bound-first search effort,
the choice of LP algorithm, and a node count of one on the large runs. There is
nothing for a cut to separate when the relaxation is worth zero and a constraint
already holds the bound above it.

If a pipeline seeds a bound, measure the relaxation with the seed removed before
spending anything on cuts, search strategy, or solver parameters. It is one flag
and it should come before the thirtieth experiment on that model, not after.

## Half of a published technique can be worse than none of it

Dual smoothing for column generation prices on a convex combination of the
current duals and the best dual point so far, which damps the oscillation that
makes early columns useless. Implemented that way and measured, it was better on
three instances and clearly worse on three, with round counts of nineteen
thousand against a control's hundred and twenty.

The missing half was misprice detection, which is not a refinement of the scheme
but the part that makes the rest safe. A column priced on a smoothed point can
have non-negative reduced cost against the true duals, so the master does not
progress, so the loop keeps adding columns that change nothing. Adding the test,
three lines and one reduced-cost evaluation, removed every regression: four
instances better, none worse, rounds back to normal.

Two things generalise. When a technique is described as a pair of mechanisms,
implement both before measuring, and treat a result from one alone as a
measurement of an incomplete implementation rather than of the technique. And
build the fallback into the mechanism: the smoothing weight decays to zero on
repeated misprices, so the worst case degenerates to the previous behaviour by
construction rather than by measurement, which bounds the downside before the
experiment runs.

## A phase can have two outputs, and improving one can spoil the other

With misprice detection in place, the pricing floor rose on exactly the instances
the phase-level probe had named, and the full benchmark got worse by 2.9 percent.
On the instance that carries the most aggregate weight the floor rose from 277 to
281 and the final bound from 282 to 283, while the incumbent fell from 285, which
is that instance's true optimum, to 293.

The column generation phase emits a dual floor and a set of columns that are
assembled into a primal solution. Pricing on a point other than the current duals
is what stabilises the first and what spoils the second, because columns tailored
to a stale dual point assemble badly. Confining the smoothing to the exact pricer
so that the greedy pricer kept the true duals was worse still, at 20.64 against
20.43 and 19.86, so the two effects are not separable that way.

The failure mode is not that the component's output was the wrong thing to
measure. It is that the component had two outputs, one of which had a name and a
number in the log and one of which did not, and only the named one was measured.
Before probing a phase in isolation, enumerate what it hands downstream.

## Relaxing equality to inequality to bound the dual space

A set-partitioning master with equality covering rows has free duals, and in a
long pricing run those duals wander far negative, which is precisely the
instability that makes the Lagrangian bound converge too slowly to produce
anything inside a time limit. On this project's benchmark, 23 of 42 runs ended
that phase with a floor of exactly zero.

Relaxing the covering rows to greater-or-equal makes every dual non-negative. The
validity argument gets easier rather than harder: a partition is also a cover, so
the covering optimum is at most the partitioning optimum, and any dual-feasible
point still gives a lower bound by weak duality. The ceiling necessarily drops,
since a relaxation cannot bound better than what it relaxes. What changes is
whether the bound is reached at all inside the budget.

It paid, and it was the first movement of the frontier in forty experiments: the
aggregate gap improved 5.5 percent, one further instance of 1589 nodes was proved
optimal, and the bound on a 1024-node instance went from 81 to 157 at sixteen
blocks and from 44 to 80 at four. Eleven runs improved, eight got worse, and the
split was almost entirely by size: every substantial regression at 115 nodes or
fewer, every substantial gain at 198 or more, which is the predicted trade
appearing as a clean threshold to dispatch on.

Two notes for anyone trying this. The research literature recommends the
covering reformulation for a different reason, that non-negative duals let a
combinatorial pricer prune; that reason does not apply when pricing runs inside
a MIP solver, and it paid here for the dual-stability reason instead, so a
technique can be worth implementing for a mechanism other than the one it is
usually sold with. And relaxing a constraint to improve a bound is worth checking
twice: the gain cannot come from the relaxation being stronger, because it is
not, so if a bound rises after a relaxation the explanation has to be about what
is reachable in the time available, and a validity sweep across every instance is
cheap insurance against the alternative explanation, which is a bug.

## Reset to the series head, not to a hash you remember

Two bookkeeping near-misses in ten experiments, both caught by a check rather
than by reasoning, both the same shape.

Reverting a discarded experiment, the reset went to a commit hash recalled from
earlier in the session rather than one looked up at the time. The hash was real
and it was one *kept* experiment too far back, so the revert silently removed an
accepted improvement along with the discarded one. The patch-series check caught
it immediately as eight lines of difference between the rebuilt series and the
working tree. Separately, a knowledge-base clone that was one commit behind its
remote would have overwritten the previous contribution had the section been
appended without fetching first.

A session that keeps an append-only patch series gets this check for free: rebuild
the series from the patches and compare it to the tree after every revert, not
only after every keep. It costs seconds and it catches the class of error that no
test covers, because the code is correct in both cases and only the history is
wrong.

## Measure which phase's output the pipeline finally reports

The single most valuable script of this session was fifteen lines and it should
have been written fifty experiments earlier. For each benchmark run it reads
which phase produced the number in the result line. On 42 runs the answer was:
the eigenvalue bound on 14, the column generation floor on 12, the tree search on
the rest, with only seven runs having both a binding floor and a gap left to
close.

Without that map I spent three experiments improving quantities that do not bind.
The clearest was a count of runs ending the pricing phase with a floor of zero,
which looked like an obvious defect at 23 of 42. Sixteen of those seventeen runs
finished with a large positive bound anyway, from the eigenvalue phase. One
mechanism built to fix it worked exactly as designed, producing a floor of 411 on
an instance whose bound was already 978, and made the benchmark 12 percent worse,
because producing that floor cost the phase its grip on the runs where the floor
*is* the bound. A later experiment repaired a genuinely vacuous relaxation, from
exactly zero to between 14 and 22, and the bound did not move, because the floor
seeded into the same model was 157 where the repaired relaxation reached 14.

The lesson is not that a component's output is the wrong thing to measure; it is
that a pipeline of phases reports one number and the phases are not equally
responsible for it. Before improving a phase, ask which runs it is the reporter
for. The cheap form of the question, asked before implementing rather than after
measuring: if this works perfectly, which number in the result line changes?

Two corollaries from the same map. A phase that looks redundant may be covering
the other's blind spot: I was close to deleting the eigenvalue phase for
simplicity, and it fires on 22 runs and wins on 14, which are exactly the runs
where the pricing floor is zero. And a dispatch rule is worth re-probing whenever
the pipeline changes around it, which is where this stretch's one accepted change
came from: the covering master helps above 150 nodes and hurts below, and
dispatching on that beat either uniform setting by 6.8 and 12.0 percent.

## A bound can be sound, verified, and economically backwards

Pricing here maximises a linear term plus the internal edges of a block under a
knapsack. Relax the knapsack and the remainder is a quadratic pseudo-Boolean
maximisation whose pairwise terms are edge weights and therefore non-negative,
which makes it supermodular and solvable exactly as a maximum-weight closure by a
single minimum cut. Every multiplier then yields a valid upper bound on the
pricing optimum with no branch and bound at all, and since both it and the
solver's own bound are valid, their minimum is valid too, so the change could
only tighten.

It was verified 593 times against the pricing problem's proven optimum with zero
violations, and it was looser than the solver's own bound in all 597 rounds
measured, including on the instances where the solver's bound comes from a time
limit rather than a proof. Substituting it would have been strictly worse: on one
instance the looser reduced cost would have cost four times 17.8 of a floor that
is only 80.

The mathematics was right and the economics inverted. Dropping the knapsack is
what makes the inner problem exactly solvable and it is also the only thing
bounding that problem, so the exactness costs more than it buys. The tell was
present in the first validation run and I read it as evidence of correctness,
which it was, rather than as evidence about strength, which it also was: a
relaxation that returns roughly double the proven optimum on an easy instance is
not going to be tight on a hard one.

What is worth keeping is the check rather than the bound. Validating a new bound
against a solver's proven optimum, on instances small enough that the solver
proves one, is a cheap and complete test for the class of error that silently
reports wrong answers, and it is exactly the test that earlier branch-and-price
work lacked when it produced three such errors in half an hour.

## In a tree with a vacuous relaxation, the incumbent is the pruning rule

The search receives an incumbent that a dedicated phase spent a tenth of the
budget finding and that twelve repeated strong runs of the underlying heuristic
cannot match, so switching the solver's own primal heuristics off looked like free
time for the bound. It made the bound worse on three of seven instances and
better on none.

Primal heuristics have two products, and in a tree whose relaxation contributes
nothing the second one is the important one: a better incumbent closes nodes, and
closing nodes is the only thing raising the bound. Effort spent on the primal side
returns on the dual side. This was the fifth parameter of that search to come back
inert or harmful, after cut aggressiveness in two forms, the zero-half family,
search focus, and the depth of lazy separation, and the five together say one
thing: the bound is a seeded floor plus what pruning adds, so knobs acting on the
relaxation act on nothing and the pruning is already fed by the best incumbent
available.

## Quantify the distance to the goal, not just the distance travelled

The most useful number produced in this stretch was not an improvement. Running
the column generation phase alone at six times its usual share showed that it
proves two of the near-miss instances outright, including one where it also finds
the optimal partition the shorter run misses, improving that instance's incumbent
from 180 to 178. At the real budget neither proves under any allocation tried,
and giving the phase more of that budget was measured and lost, because the search
buys the same units more cheaply.

So the frontier is set by budget and the distance is a factor of about two, not
of ten. That is worth more to the person who asked the question than another
percent on the aggregate, and it is only available if a probe is occasionally run
to find out where the wall is rather than to move it.

## Never chain an edit to a long benchmark in one backgrounded command

An edit script asserted on a stale anchor and wrote nothing. The build then
succeeded on the unchanged file, the correctness gate passed, the commit found
nothing to commit, and the benchmark never ran, and because all five steps were
chained into one backgrounded command, the confirmation line the script printed
was buried under twenty minutes of output and never read.

This failure is worth naming because its signature is indistinguishable from a
correct no-op change: a metric identical to the previous run. The cost of missing
it is a false discard, not a visible error. Printing what an edit changed is
necessary and not sufficient; the print has to be read before anything downstream
is trusted. Put the edit, its build and its gate in one command whose output is
read, and the commit and the benchmark in the next.

## Know which instances your aggregate actually weighs

A shifted geometric mean of relative gaps is dominated by the instances that are
already close to a proof. One change here improved seven instances and worsened
four, with the improvements far larger in absolute terms: a bound on a 2048-node
instance rose from 97 to 147. The aggregate still got worse, because the
instance that moved from a 1.05 percent gap to 4.10 is a factor of four while
fifty points of bound against an incumbent of 502 is a factor of 0.88.

That is not a defect in the metric. The goal was proven optimality, 147 against
502 proves nothing, and 285 against 285 proves everything, so the metric and the
goal agree, and they agree on weighting the near-proven instances heavily. The
practical consequence is that the probe set for every later hypothesis should be
the handful of instances within a few percent of a proof, not a cross-section of
the suite. Work this out early: it took 157 experiments here, and several
hypotheses before that were judged on tier runs whose verdicts had been decided
by three or four instances all along.

## Identify the one number a phase exists to produce, then stop trading it

Column generation's pricing subproblem exists to produce one quantity: a bound on
the best reduced cost, because that is what turns the master's value into a valid
floor. Three consecutive experiments tested changes to how that subproblem is
solved, and their outcomes line up exactly with whether they touched it:

- Giving the solver a cutoff at the certification threshold, turning the search
  from "find the maximum" into "show nothing clears this bar": bit-identical on
  five instances. It leaves the bound alone and is neutral.
- Stopping at the first column that clears the bar: certified two instances that
  previously needed twice the budget, and collapsed two others, because
  first-found columns are poor columns and the master then converges more slowly.
  1670 rounds reached a worse bound than 648.
- Setting a ten percent relative gap on each pricing call: five of six
  near-proven instances worse, two of them much worse.

The third was the clearest error and it was in the reasoning, not the code. The
argument was that the bound stays valid however early the call stops, which is
true and irrelevant: a ten percent gap leaves the bound roughly ten percent above
the true maximum, and the floor is computed from that bound directly. The call
was asked to be sloppy about the only number it exists to compute. Before tuning
a subproblem for speed, name the quantity the rest of the algorithm consumes from
it, and check whether the knob degrades that quantity or merely the time.

## Four mechanisms, all real, all on the wrong side of the same boundary

Faster nodes, cheaper rows, more pricing rounds, and a smaller master were each
implemented and each measured as working:

- Removing provably redundant linking constraints: the frontier moved by nothing.
- Pruning non-basic columns with positive reduced cost from the master: 66
  percent more rounds on one instance, 37 on another, columns halved.
- A relative gap per pricing call: calls end sooner.
- Dropping a model whose relaxation is vacuous: nodes get cheaper.

Every one of them accelerates a search that was never going to terminate. The
pruning result states the boundary most sharply: the master is the bottleneck
exactly where thousands of cheap heuristic columns accumulate without the exact
pricer ever being called, which is to say exactly where no certificate is coming;
where the floor does bind there are only a few thousand columns and nothing to
prune. When several independent speedups all fail to move the objective, stop
looking for a faster one and ask what the objective is actually waiting for.

## Two good things that cannot both be true

Relaxing the master's equality rows to covering rows was worth more than a point
of geometric mean, because it bounds the dual space. A covering row in a
minimisation also forces its dual to be non-negative.

A later experiment derived a valid reduction for the pricing subproblem: a node
whose best possible marginal contribution to any block is negative appears in no
optimal column and can be fixed out. That best case is the node's dual, minus
half its degree, plus the smaller of its degree and one less than the maximum
block size. With non-negative duals and a degree below the block size, that
expression is at least half the degree and never negative. The reduction fired on
one variable out of 105.

Neither result is wrong and neither is reversible without giving up the other.
Worth recording as a shape rather than a fact: an earlier accepted change can
close a later line of attack silently, and the only way to notice is to work out
the sign conditions before implementing.

## A pairwise model's memory is a hard scaling wall, not a tuning parameter

A formulation with one variable per node pair costs about 0.8 GB per million
pairs in a commercial solver: 2.78 GB at 2395 nodes, 4.08 at 2851, 6.65 at 4096,
and an out-of-memory exception against a 10 GB cap once lazily separated cuts
accumulate over a longer budget. On the largest instances it explored a single
node and added nothing above the floors it inherited, measured across 11 runs.

Skipping it above three million pair columns left every affected bound
bit-identical and took peak memory from 6.65 GB to 0.23. The decisive argument
was not the memory already measured but the arithmetic ahead: at a hundred
thousand nodes the model needs five billion columns, so no budget could build it
at all. A component that contributes nothing on the largest instances available
and cannot exist at the sizes in the brief is not a parameter to tune. Check that
arithmetic against the target size at setup, not at experiment 153.

## A tight balance constraint makes a covering solution a partition

With a three percent imbalance allowance, k times the per-block capacity is about
1.03 times the number of nodes, so k blocks that cover every node have almost no
room to overlap. Measured directly: across five instances the number of nodes
appearing in two selected columns was zero every time.

This was discovered while repairing what looked like a defect, namely that the
code assembling a partition out of selected columns rejected any solution with a
repeated node. The repair was a no-op, and the claim that it fixed a real failure
had already been written into the report on the strength of reading the code. The
useful residue is the structural fact: a covering relaxation adopted for its
better dual bound gives up nothing on the integral side when balance is tight.

## A mechanism can be real in the code and absent in the data

Three separate times in ten experiments, a mechanism was traced correctly through
the source and then measured as not occurring: the assembly's overlap rejection
fired zero times, the pricing reduction fired once in 105 variables, and a
diagnostic once reported zero pricing rounds because the code prints no per-round
line for the regex to match. In each case a one-line counter settled it in a
single run.

Read the code to form the hypothesis, then count the occurrences before writing
the claim down, especially before writing it into a deliverable. The habit that
caught all three was cheap: print what you believe is happening, run once, and
read the number before building anything on it.

## Verify that launched work actually started

A 42-run measurement was launched with `xargs -P 16 bash -c` over an exported
shell function. The function was exported; the variable holding the output
directory was not, so inside each fresh shell every path became `/name.txt`,
every write was denied, and the script finished in under a second. The completion
watch then reported, correctly and uselessly, that all runs had finished.

After launching long work, wait a few seconds and check three things before
trusting any later notification: that processes are running, that output files
exist, and that the log holds no permission or missing-file errors. One command.
Prefer a plain loop that backgrounds jobs in batches with an explicit wait over
exported functions and `xargs`, because the plain loop keeps every path in the
shell that uses it.

## Standing after one hundred and sixty experiments

Geometric mean gap on the real-world tier 34.49 at the baseline, 17.44 now, with
6 of 42 proven inside the 300-second budget and 8 of 42 at 1800 seconds. The two
instances that the longer budget adds are exactly the ones phase measurements had
predicted, which is the first frontier prediction here confirmed by an
independent run rather than inferred.

The largest instance proved has 1589 nodes and 396 components, so it is proved by
packing components into blocks rather than by search; the largest connected
instance proved has 112 nodes. Both numbers belong in any honest report of a
frontier, and the first should never appear without the second.

## When every direction trades, you are at a local optimum, and that is a finding

Seven consecutive experiments changed something about how the pricing subproblem
is solved, and every one of them moved at least one instance up and at least one
down:

| change | gained | lost |
|---|---|---|
| empty set excluded from pricing | 7 instances | 4 instances, net worse |
| stop at first column clearing the bar | certified 2 | collapsed 2 |
| relative gap per call | 1 | 5 of 6 near-proven |
| degree cap row on the relaxation | 2 at k=4 | 2 at k=16 |
| stronger greedy, drop and regrow | first incumbent under 253 | a proof |
| perturb only the restarted pass | 2 | the same proof |
| solver told to work on the bound | 2 | 4, including the proof |

The two instances that keep changing places are the same pair every time. One
prefers the accepted configuration and the other prefers almost any perturbation
of it. The configuration in place is therefore a local optimum with respect to
every available knob, and what it embodies is a choice: one instance's proof over
four points of another's bound. Under a metric that weighs proofs that is the
right choice, and it is worth stating as a choice rather than as a frontier.

The practical rule: once three or four independent knobs have each produced a
trade rather than a gain, stop proposing knobs. Further ones are not more likely
to work; they are samples from the same distribution, and the cost of each is a
full benchmark run.

## Combining three discarded mechanisms can still be a win

The only new proof in a long stretch came from three ingredients that had each
been measured as a failure on its own:

- Excluding the empty set from the pricing problem: 2.2 percent worse alone.
- Stopping at the first column that clears the certification bar: certified two
  instances and collapsed two others.
- A node-count threshold already in the code to choose between a covering and an
  equality master, kept earlier for an unrelated reason.

Confined to the first half of the pricing phase and to the equality master, the
combination proves an instance at its true optimum inside the budget where phase
measurements had said it needed twice that, improves a second instance, and
leaves every covering instance bit-identical.

A discarded mechanism is not a dead one; it is one whose activation condition has
not been found. The condition here came from two earlier negative results: which
instances the metric weighs, and which quantity the phase exists to produce. Keep
discards in a form precise enough to recombine, meaning the measurement per
instance and the failure mode, not just the verdict.

## Re-measure a discard against the current head, not against its own notes

A row that had been measured as worth eight points of bound on one instance was
reinstated later with an activation condition drawn from those numbers. On the
current head it made the same instance nine points worse. The change accepted in
between does not touch that instance at all, 107 before and 107 after, and yet
the row on top of it behaves oppositely: three mechanisms interact where no pair
of them does.

Numbers recorded when a mechanism was first tried describe a tree that no longer
exists. Re-run the probe against the current head before deciding anything from
them.

## Isolate a change from the search before crediting it with an improvement

Recombining blocks from every discarded warm-start trial produced genuinely
better incumbents, including a partition that nothing else in the session reached
and that 60 independent heuristic runs did not approach. It also cost a proof.

Adding those columns to the master changes the duals, and through them every
pricing round and every bound. Implemented a second way, where the pool is
offered only to the step that assembles a partition and cannot touch a single
bound, every bound was reproduced exactly and not one better incumbent appeared.
The gains had been products of the perturbation, not of recombination.

A change that improves one quantity while also disturbing the search cannot be
credited with the improvement until it has been tried in a form that disturbs
nothing. Had the first form been tuned and kept, the win would have been real and
the explanation entirely wrong.

## A hand-written exact solver for the subproblem loses to the generic one

The pricing subproblem here is a knapsack-constrained densest subgraph, solved
hundreds of times per run, and the obvious last lever was to write a specialised
branch and bound for it. The bound used was valid and easy to derive: for an
extension T of the chosen set S from the free set R,

    val(S+T) - val(S) = sum_{v in T} [a_v + w(v,S)] + e(T)

and e(T) is at most half the weight of edges from T into R, so c_v = a_v +
w(v,S) + w(v,R)/2, summed greedily under the weight cap, bounds the increment.

The implementation agreed exactly with the solver on all 22 calls it finished and
never returned a bound below a proved maximum. It also needed three to five
seconds per call where the solver finished inside its slice, and on harder calls
exhausted its limit and returned a bound an order of magnitude above the truth.
The bound is too weak because it lets every free node keep half of its edges at
once; strengthening it to competitiveness means solving a linear program at each
node, which is what the generic solver already does with decades of presolve and
separation behind it.

Worth 120 lines to establish rather than assume, and the conclusion is sharper
than another trade: on a problem of this shape the generic solver is not the
bottleneck, the formulation is.

## Standing after one hundred and seventy experiments

Geometric mean gap 34.49 at the baseline and 17.43 now, 7 of 42 proven inside the
300-second budget and 8 of 42 at 1800 seconds. Two facts about the instances were
established by experiments that were themselves discarded: partitions better than
the reported incumbent exist on two of the near-proven instances, so two of the
reported gaps are pessimistic. A discarded experiment can still establish
something about the inputs that outlives the change.

## Measure the metric's noise floor per instance, and do it at experiment 2

An early repeatability check gave 0.139 percent on the aggregate metric, and that
number was treated as a standing noise floor for 170 experiments. It was not one.

Running the full forty-two instance tier three times with the identical binary
gave 17.385, 17.215 and 17.409: a spread of **1.11 percent**. That is twenty
times the margin the most recent accepted change had been judged on and six times
the one before it. Per instance, five of six are bit-deterministic across three
repetitions and one swings four points on its own.

The aggregate was stable because 41 of 42 instances are stable. An aggregate noise
floor says nothing about which instances are noisy, and the noisy one happened to
be an instance whose two- and three-point moves had been quoted as evidence for
mechanisms. Those inferences were about noise; the measurements were accurate and
their use as evidence was not.

Three practical consequences:

- Measure repeatability **per instance**, three repetitions, before reading any
  per-instance difference as evidence.
- Apply the rule **retroactively to the accepted changes**, not only to new ones.
  Re-measuring the session's most load-bearing patch at three repetitions per arm
  cost two builds and ten minutes and confirmed it: 282 to 285 on one instance,
  266 to 276 on another, every arm deterministic.
- Under a fixed time limit a **rebuild is not a no-op**. Two binaries with
  identical semantics, differing only by two environment lookups reading their own
  defaults, returned different bounds. Code layout changes how much work fits in
  300 seconds.

## Pick a primary signal that moves when the goal is met

The geometric mean gap is dominated by large instances whose gaps are large and
barely move, so a change that converts a near miss into a proof shifts it by five
hundredths of a percent, far inside the noise, while the thing anyone actually
wants has happened. The count of proven instances was 7 in all three full tiers
with no variation at all.

An integer count of goals met is a better primary signal than a continuous
average of distances, when the goal is binary. Choosing the average because it is
smooth and differentiable-looking is a trap: it is smooth precisely because it is
dominated by cases where nothing can happen.

## Before proposing a new bound family, price the one you have

A semidefinite relaxation was the last untried technique and had been described
to the user for several experiments as the one remaining lever, on the assumption
that the large instances sit near a hundred percent gap because their bound is
worthless. Reading the existing logs took minutes and refuted it: one run in 42
had a near-zero bound, and that run is proven because its optimum is zero.

| instance | n | bound | incumbent | bound as % of incumbent |
|---|---|---|---|---|
| social graph, k=16 | 769 | 7584 | 10154 | 75 |
| mail network, k=16 | 1133 | 1288 | 2108 | 61 |
| circuit graph, k=16 | 2395 | 813 | 2125 | 38 |

The eigenvalue bound the semidefinite family strengthens reaches an eighth of the
optimum on a 62-node graph. The existing bound reaches three quarters of the
incumbent on a graph twelve times larger. A new family would have to beat that to
contribute anything, and the arithmetic is not close.

Measure what the current bound is worth, as a fraction of the incumbent, on
precisely the instances the new family is meant to rescue. Do it before building,
and before describing the family as a lever.

## Subset-row cuts did not reach this master's fractionality

The standard rank-1 strengthening for a set-partitioning master is the subset-row
cut: for three rows S, at most one column may meet two of them, since each row is
covered exactly once and two such columns would cover four. It was implemented
properly, including the pricing side: a variable per cut, forced to one by three
pair constraints exactly when the block meets two of the triple, with the cut's
dual entering the reduced cost through it.

On an instance whose master certifies at 250.76 against an integer optimum of 251
or 252, thirty-one cuts raised the relaxation by **less than 0.24 of the 1.24
needed**, and then the separation ran dry with no violated triple left. Only two
of eight runs contained a violated triple at all.

So the master's fractionality was not of the shape this family addresses. Worth
implementing anyway: it was the one idea aimed at a ceiling that had been
*measured* rather than guessed, and the alternative was to keep asserting the
master could not be tightened without having tried the standard way of tightening
it.

**One soundness note.** The cut's proof needs each row covered exactly once. Under
a covering master, two columns containing the same pair is a legal integer
solution that the cut forbids, so adding it there can push a bound above the true
optimum. Guard such cuts to the equality master. This was caught by re-reading the
derivation, not by a failing test, and it is the second time in this project that
the covering-versus-equality distinction turned out to be a correctness matter
rather than a tuning one.

## A hand-written exact solver for the subproblem lost to the generic one

(See the earlier section for the bound used.) The implementation agreed exactly
with the solver on all 22 calls it finished and never returned a bound below a
proved maximum, and needed three to five seconds per call where the solver
finished inside its slice. On a problem of this shape the generic solver is not
the bottleneck; the formulation is.

## Separate ceiling-limited from time-limited before spending anything else

The single most useful diagnostic of the whole session, and it is cheap: run the
bounding phase alone at three times the budget on each near-miss instance and
compare its ceiling to the incumbent.

- **Ceiling-limited**: the master certifies at 250.76, so 251 is the most column
  generation can ever prove, while the optimum is 251 or 252. No pricing change
  can reach it, and the one cut family that could was measured above and does not.
- **Time-limited**: bounds still climbing at 900 seconds, reaching 189, 236 and
  178 against incumbents of 193, 247 and 178. One of them proves outright at the
  longer budget, which also establishes its true optimum and shows that two
  previously reported incumbents were non-optimal.

These two look identical in a results table and nothing you can do helps both.
Knowing which is which tells you whether to work on the relaxation or on the
clock, and the answer may be that neither is available.

## Eight consecutive trades, including one that only supplies a hint

The count of pricing-path changes that each moved one instance up and another
down is now eight. The last one is the most informative: it changes no
formulation, no dual, no search and no bound definition. It hands the next
pricing call the previous call's block as a starting solution. A starting
solution cannot make a bound worse in principle, and it cost the session's only
new proof.

Three independent mechanisms have now given the same starved instance between ten
and fifteen points of bound, and the same three have cost the same other instance
its proof. That is a property of the pair, not a run of coincidences: one is
starved of pricing time and the other is not, and every transfer toward the first
comes out of the second.

**Under a fixed wall-clock budget there is no neutral change.** Not a hint, not a
quarantined addition that provably cannot reach the bound logic, not a recompile.
Anything that changes how the seconds are spent changes the result.

## Correction: repetitions launched together are one sample, not several

An earlier section of this entry reported that five of six instances were
bit-deterministic across three repetitions. That claim was an artefact of how the
repetitions were run, and it is withdrawn.

All three repetitions were launched in the same batch, so they executed
simultaneously under identical machine conditions. They agreed with each other
because they were effectively one sample measured three times, and the agreement
was then read as evidence that the instance was deterministic. Running two
identical control arms as separate batches produced 174 three times in one and
171 three times in the other, on the same configuration: deterministic within
each batch and three points apart between them.

The honest per-instance figures, from four samples of a single configuration at
the load the benchmark itself uses:

| instance | samples | spread |
|---|---|---|
| mid-size, k=8 | 171, 174, 174, 174 | 3 points |
| mid-size, k=8 | 168, 164, 168, 168 | 4 points |
| mid-size, k=8 | 228, 231, 230, 231 | 3 points |
| mid-size, k=16 | 285 four times | stable |
| larger, k=16 | 921 four times | stable |

Two consequences worth carrying to any session of this shape:

- **A probe resolves large effects only.** A proof gained or lost, a genuinely
  stable instance moving, or a change of roughly ten points or more. Anything
  finer needs the full benchmark at five repetitions per arm, which here resolves
  about 0.7 percent. I had been using probes as though they resolved single
  points, about four times finer than they do.
- **Repetitions must be independent runs, not concurrent copies.** Concurrency
  removes exactly the variation you are trying to measure, and the result looks
  cleaner the more wrong it is.

What survives this correction is anything resting on a binary outcome or a stable
instance. Seven discards in this session turned on one instance losing its proof,
and a proof is immune to a three-point wobble. That those verdicts stand is luck
in how the experiments happened to be decided, not care in how they were measured.

## What actually limits a proof: the value, not the instance

Thirty experiments went into moving budget between the phases of the pipeline,
for gains of tenths of a percent each, while the number of instances proven did
not move at all. The reason was that every one of those experiments was aimed at
the wrong variable, and finding the right one cost about an hour.

Three accounts were written. The first two were wrong, and both were
extrapolations from whichever instances happened to be in view:

- **"The obstacle is instance size."** Refuted by constructing a family with a
  hand-provable optimum. On a path, k contiguous balanced blocks cut exactly k-1
  edges, and contracting the blocks of any partition of a connected graph leaves
  a connected quotient on k nodes needing at least k-1 edges, so the optimum is
  exactly k-1 at every n. Paths prove at n = 20000, and a random attachment tree
  proves nontrivially at n = 1000 with an optimum of 5, above the generic bound.
- **"The obstacle is density."** Refuted by one discriminating pair, built in
  eleven minutes: a ring of cliques at average degree 9.2 proves, a grid at
  average degree 3.9 does not. The denser instance is the one that proves. In
  the tree experiment density and the optimum had moved together, because every
  provable instance there was a tree, which is both sparse and small-cut, and
  the wrong member of that pair was named and reported as a finding.
- **"The obstacle is the magnitude of the optimum."** This one was tested
  forward before being believed. Ordering the unproven runs by optimum and
  giving the three smallest six times the budget predicted which would prove;
  the smallest did, the two larger did not, in the predicted order.

The refined model has two necessary conditions, and real instances fail each one
separately:

1. **The relaxation must certify at or above the optimum.** One instance
   certifies 250.76 against an optimum of 251 and cannot be proven at any
   budget; thirty-one valid subset-row cuts closed under a fifth of that
   shortfall and then ran dry.
2. **The climb from relaxation to optimum must be affordable**, costing roughly
   in proportion to the value certified. The six smallest optima in the
   benchmark are exactly the six that prove. The escape is small blocks: one
   instance proves a cut of 285, far above every unproven one, because its
   balance cap of eight nodes makes the pricing subproblem nearly enumerable.

**Transferable consequence.** A certificate costs in proportion to the value
being certified, not the size of the input. Very large instances are provable
where the optimum is tiny or the blocks are small, and are out of reach where
the optimum is large, whatever the formulation. Before tuning a solver's phases,
test whether the quantity you are bounding is itself the binding constraint: a
retrospective story that fits the instances in front of you is worth nothing
until it predicts one you have not run.

## Correction: no instance here was shown to fail the tightness condition

The two-condition model above cites one instance as the measured example of a
relaxation that cannot reach its optimum: a value of 250.76 against an optimum
of 251, "unprovable at any budget". Both halves of that are wrong, and the first
was a reporting error of mine rather than a measurement.

The 250.76 is the raw LP value. The code already rounds a valid fractional bound
up, because every cut value is an integer, so the bound it actually delivers is
251. I had been quoting an intermediate quantity as if it were the result, for
about a hundred experiments.

With the delivered bound at 251 and the incumbent at 253, the binding side was
then unknown. A run at six times the budget settled nothing: the bound stayed at
251 and the incumbent did not move at all, while an earlier experiment had once
reached 252. So what is measured on that instance is that **both** sides are
stuck, not which one binds, and whether its relaxation is genuinely short
depends on an optimum that is still unresolved between 251 and 252.

Consequently **no instance in this benchmark has been demonstrated to fail the
tightness condition.** The condition remains sound as stated, since a relaxation
certifying below the optimum cannot prove it, but it is now a principle without
a worked example here rather than a measured finding.

What the same work did establish is the opposite side of the ledger, and it is
the more useful half:

- **The primal side was underweighted throughout.** Three results point there: a
  change that lost a proof did so while its bound reached the optimum exactly;
  extra budget bought two edges of incumbent and closed a proof; and a second
  instance's known optimum sits two edges below what the pipeline reports at the
  standard budget. At one k value, closing that two-edge gap is the entire proof.
- **The shortfall is not uniform, and extrapolating it failed.** Predicting from
  two instances that a third would also be two edges short was recorded in
  advance and refuted: that incumbent did not improve at all under six times the
  budget. Writing the prediction down first is the only reason the failure is
  legible.

**Transferable point.** When a pipeline reports a bound and an incumbent, check
which one the code actually delivers before theorising about which is binding.
An intermediate value printed in a log is not the result, and a model built on
one will survive a long time because it explains everything it was built from.

## Correction: the decomposition relaxation is not tight, and here is the proof

Two earlier sections of this entry are wrong in opposite directions and both are
corrected here. The entry says the Dantzig-Wolfe relaxation is tight, and a later
correction says no instance was shown to fail the tightness condition. Neither
holds.

On a 112-node instance at k=8 the master **certifies**: no column of negative
reduced cost exists, so the reported value is the true optimum of the relaxation
over all columns rather than a partial convergence. That value is 238.774, giving
a delivered bound of 239 after rounding, while the integer optimum is at most
247. The integrality gap of the decomposition is therefore at least 8 on that
instance. A second instance certifies 250.76 against an optimum of 251 or 252.

So the condition is real and has a worked example after all, and the earlier
claim of tightness was an over-generalisation: the relaxation is tight on the
small instances where it was first measured, between 62 and 200 nodes, and not
tight on the instances that remain unproven. "Tight where measured" became
"tight" without anything being rechecked, which is the same failure as two other
corrections in this entry.

This changes what the remaining work is. Converging the master faster is not the
goal, because on these instances the master converges and then stops short:

| instance | relaxation | delivered bound | optimum | status |
|---|---|---|---|---|
| mid-size, k=8 | 238.774 certified | 239 | at most 247 | ceiling-limited by 8 or more |
| mid-size, k=16 | 250.76 certified | 251 | 251 or 252 | ceiling-limited by 0 to 1 |

Both are the nearest unproven runs in the benchmark, and neither is limited by
budget: two hours moved neither side of the second instance by a single unit,
while the first climbed to its certified ceiling and stopped. A phase that has
certified cannot be helped by giving it more time, and the only mechanism that
could lift such a bound, the branch and bound that consumes the floor, spent
4700 seconds without leaving it.

**Transferable point.** When a column generation scheme certifies, record the
certified value, because it is a hard fact about the formulation rather than
about the run: it says the relaxation's true value, and therefore whether any
amount of further effort on that relaxation can close the instance. Without it,
a bound that has stopped improving looks the same as one that is merely slow,
and those two situations call for opposite responses.

## Correction: the integrality gap was stated in the wrong direction

The section above reports a certified relaxation of 238.774 against an optimum
of at most 247 and concludes an integrality gap of at least 8. That is backwards,
and it was the headline claim of the section.

A certified relaxation value of L with an optimum known only to be at most U
bounds the gap from **above**, by U - L. It establishes no lower bound on the
gap at all. The gap is only as large as U - L if U happens to be optimal, and on
this project the pipeline's own incumbents were later found two edges above
optimal on two separate runs, so U was not a safe stand-in for the optimum.

The same error inflated a second figure. A gap of 24 was reported on another
instance from an incumbent of 300 found inside the standard budget. An
independent search later produced a verified partition of 291 on that instance,
so the gap is at most 15, and the "eight per cent of the optimum" framing built
on it was inflated by half. The runs that would have caught this were already
running when the claim was published.

**How to avoid it.** Write the inequality out with both bounds named before
drawing any conclusion from a gap: `L <= OPT <= U` gives `OPT - L <= U - L`, and
nothing more. An integrality gap claimed as a lower bound needs a *proven*
optimum, not an incumbent.

## Correction: a certified relaxation is not beyond help

The section above argues that a phase which has certified cannot be helped by
more effort, because the certificate fixes the relaxation's true value, and
concludes that such instances need a different formulation or a search.

Certification is relative to the **column set**, not to the formulation. It says
no improving column exists for the rows currently present. Adding rows changes
what the columns are priced against and moves the certified value.

Measured on the instance whose ceiling was described as fixed at 276.000: a
family of capacity cuts lifts the converged relaxation to 287.604, an increase of
11.6 units, and with them the instance was proven at 291. The cut family is

    for any node set S:   sum over blocks B with B meeting S of x_B  >=  ceil(|S| / U)

where U is the block-size cap. It is a rank-1 Chvatal-Gomory cut on the node
rows of S, it stays valid for a covering master (unlike subset-row cuts), and in
a MIP pricer it costs one binary per cut with an indicator linking it to the
cut's node set. The sets that paid were near-cliques of size U+1 and 2U+1, which
is exactly where the fractional master rotates "clique minus one node" blocks at
weight 1/U.

**Transferable point, and the reason this correction matters more than the
arithmetic one.** "The bound has converged" and "the bound cannot be improved"
are different statements, and conflating them closes off the row side of the
formulation while leaving only the column side visible. The direction ruled out
by that conflation was the one that worked, and the instances it ruled out were
the two closest to a proof.

## The closing step: let the threshold shrink its own pool

This is the first construct in the session that proved an instance the pipeline
could not otherwise touch, and it works by using the primal and dual sides
against each other rather than improving either in isolation.

Once column generation certifies, the master value `z_LP` is the relaxation's
true value over all columns. So any solution beating the incumbent `UB` can only
use columns whose reduced cost is at most `UB - 1 - z_LP`. Enumerate exactly
those columns and solve the restricted integer program over them, constrained to
objective at most `UB - 1`:

- **infeasible** proves `UB` optimal;
- **feasible** returns a better incumbent.

**The iteration is the whole trick.** The pool size is violently sensitive to the
threshold. On the instance that proved: 26154 columns at a threshold of 1.24, and
753 at 0.24. The first pool is far too large to enumerate exhaustively, so it
proves nothing, but it still *contains* a solution one unit better. That better
incumbent tightens the threshold, which collapses the pool by a factor of 35,
which then enumerates completely and comes back infeasible. Neither pass could
have finished alone.

So a pass that fails to prove anything is not a wasted pass, provided its output
is fed back. A single-shot version of this construct would have improved the
incumbent by one and stopped.

**Soundness, which is where this construct is dangerous.** Infeasibility proves
optimality only if the enumeration was *complete*. Gate the proof claim on the
enumeration reporting optimal status AND returning strictly fewer solutions than
its cap: a pool that filled up may have omitted the very column a better solution
needs, and reading such a pool as a proof is how a bound ends up above the
optimum. The asymmetry is worth exploiting rather than fearing:

| pool | primal direction | proof direction |
|---|---|---|
| complete | valid | valid |
| incomplete | **valid** | invalid, claim nothing |

An early version skipped the integer program entirely whenever the pool was
incomplete, discarding tens of thousands of usable columns, because the
completeness requirement was applied to both directions instead of one.

**Cost, and the general lesson about where a construct's cost lands.** The step
fires on 3 runs of 42 and its budget is charged to all 42. Given its own time
limit per solve, across iterations, it could consume more than the entire run's
budget: it proved an instance at a long budget and cost 3.3 per cent at the
default one. Bounding it to a fraction of the phase cut the aggregate cost to 1
per cent but lost a proof outright, because a fixed fraction taken from a run
that was about to prove something is enough to stop it, and that run got nothing
back because the step never fired there.

What fixed it was changing the *gate*, not the budget: the original gate admitted
any instance whose gap was within 4 units, but the quantity that matters is the
pool the gap implies, and a gap of 4 implies a pool orders of magnitude larger
than a gap of 0.24. Selecting on the gap in units admitted instances that were
never going to enumerate anything.

**Transferable.** When a construct helps a small minority of inputs and is paid
for by all of them, tune what lets it run before tuning how long it may run. A
budget cut scales the damage down uniformly, including on the inputs it was
helping; a better gate removes the cost from the inputs it cannot help at all.

## A one-sided test for which instances the bound can never prove

The restricted master's value bounds the true relaxation from above: it is the
relaxation over the columns generated so far, and generating more can only lower
it. Certification therefore delivers at best the ceiling of the true relaxation,
which gives a rigorous test in exactly one direction.

    ceil(restricted master) < incumbent  =>  the relaxation can NEVER reach the
                                             incumbent, because the true value
                                             lies below the printed one.

    ceil(restricted master) >= incumbent =>  nothing follows. The master has
                                             merely not converged below the
                                             incumbent yet, and converging is
                                             what drives it down.

On a 42-run benchmark this split 8 proven, 5 provably beyond the bound's reach
(shortfalls of 1, 4, 6, 23 and 32 edges), and 29 about which nothing can be
concluded. The one instance with a shortfall of one edge is the only one the
closing step has ever proven, and it proved it by exhaustive enumeration rather
than by the bound reaching the incumbent.

That makes the test predictive as well as diagnostic: the threshold the closing
step faces is the shortfall, so an instance with a shortfall near one is in
range and an instance with a shortfall of four is not. Enumeration measured the
same boundary independently, and so did a probe of the primal direction. Three
routes to one boundary is worth more than any of them alone.

The first version of this test labelled the 29 as instances certification would
prove. That is the same error this entry has already recorded twice, in a new
place: an intermediate value read as a final one.

## A number from a run that hit its limit is not a measurement

Twice in one session a time-limited computation reported a quantity shaped by its
truncation and it was read as final.

- A pricing dual bound printed as `0` against a threshold of 990, read as
  "comfortably below what is needed". It was the initialised value of a variable
  the solver never wrote, because that path was never reached.
- A pool of `136` blocks at a given threshold, which carried a structural claim:
  that the cost lies in certifying a pool rather than filling it, since 136
  blocks failed to certify where 753 succeeded. The figure was how many blocks
  the enumeration had collected when its clock stopped. With a larger budget the
  same threshold yields 26828 and still does not finish.

Both numbers were real and both meant something else. In the second case a repair
was designed on the misreading and would have been built had one run not been
spent checking it.

Instrument so the two cannot be confused: print a marker, or count the writes,
so a measured zero is distinguishable from a field nobody wrote. And treat any
count a budget could have truncated as a lower bound on that count.

## Check the premise before measuring the effect

Three hypotheses in one stretch were killed for the price of one script or four
short runs, after earlier decisions of the same kind had each cost two hours of
replications.

- A degree-capacity row for the pricer, valid and cheap, was abandoned after a
  script counted where it binds: on most nodes when blocks hold 7, on none when
  they hold 29. It strengthens the subproblem exactly where that subproblem is
  already easy.
- Raising the number of blocks to keep blocks small, so that a large instance
  would behave like a small one, was refuted by four 300-second runs: blocks of 8
  on 1024 nodes leave a 49 per cent gap.
- A valid lower bound taken from the largest component alone was abandoned after
  counting components: 12 of 14 real-world instances are connected, and the one
  it reduces is already proven.

The common feature is that each rested on a factual claim about the instances
rather than about the algorithm, and such a claim can be measured directly. The
question to ask of any new idea is whether it depends on something about the data
that could simply be counted.

## What governs provability takes two variables, not one

Successive single-variable accounts each explained part of a proven set and none
explained all of it: the gap, the magnitude of the optimum, the size of the
enumerated pool. Two variables together do explain it.

| case | nodes | block cap | proven |
|---|---|---|---|
| few, small blocks | 105 | 7 | yes |
| few, large blocks | 115 | 29 | no |
| many, small blocks | 1024 | 8 | no |
| trivially structured | 1589 | any | yes, structurally |

Instances prove when blocks are small **and** few, or when the structure is
trivial. Large blocks make the pricing subproblem a densest-k-subgraph search
with no useful cardinality bound; many blocks make the master large and the
selection hard. Raising the block count trades one obstacle for the other rather
than escaping between them.

This also explains three earlier failures retroactively. Every attempt in this
session to bound the pricing subproblem by cardinality went slack as soon as
blocks grew, because once blocks are large the quantity is governed by graph
structure rather than by counting.

## Every commit touching the target needs a patch, not every accepted experiment

The published patch series is meant to rebuild the shipped file from the baseline
commit. It was verified byte-identical and then broke, because a commit was made
that was not an accepted experiment: a logging-only change, committed separately
so the measurement it enabled would be traceable, and deliberately given no patch
file since nothing had been accepted.

Two patches later the series no longer applied: the following patch's context
included the new lines. Export a patch for every commit that touches the target
file, whatever its status, since instrumentation, reverts and no-op commits all
shift the context later patches are cut against. Insert a late discovery with a
letter suffix rather than renumbering, so existing patches keep their identity
and lexicographic order still places it correctly.

Two artifacts decayed the same way in one stretch: this series, and the file of
reference optima, which was found missing two instances that had been proven some
time before. Both are consulted only when something breaks, which is exactly when
their decay is least likely to be noticed. Check them on purpose, not on
suspicion.

## A tighter formulation can return a worse bound under a time limit

Adding a valid inequality to a subproblem that is solved to optimality makes its
bound at least as good. Adding one to a subproblem that is solved under a time
limit can make the bound worse, because the bound you receive is not the
subproblem's optimum but whatever the solver proved before the clock ran out, and
an extra row costs time at every node of its own search.

In this session the subproblem was the pricing problem of a Dantzig-Wolfe
decomposition, solved for a fraction of a second to a few seconds per round. A
degeneracy inequality, valid for every graph and tight in exactly the regime where
earlier cardinality arguments went slack, improved the delivered bound on fifteen
of forty-two runs, by up to thirty-eight per cent on mesh instances, and lowered
it on six, including one instance that stopped proving optimality altogether.
Confining the row to a later phase, where certification had already failed, did
not separate the cases: the proof was still lost and the mesh gains disappeared,
which located the benefit in the first phase and the harm in the solve cost
rather than in the tightness.

The lesson generalises past this inequality. When a bound comes out of a
time-limited solve, every row added to that solve is a trade of tightness against
search time, and the trade is bad wherever the solver was already close to
proving what you needed. Before adding the row, ask whether the same quantity can
be bounded outside the solver. A degeneracy bound has a closed form, since a
d-degenerate graph holds at most d times the block size in edges, which makes the
pricing objective at most the sum of the largest node coefficients raised by d
over the block size: a sort rather than a constraint, valid for any graph, and
taken as the smaller of it and the solver's own bound it cannot be worse than
either. A bound computed beside the solver costs the solver nothing.

## One lost proof can decide a verdict that fifteen improvements cannot

With a shifted geometric mean of relative gaps and a shift of one, an instance
proved to optimality contributes the logarithm of one, which is zero, and an
instance at a five per cent gap contributes the logarithm of six. The step from
proved to barely-not-proved is therefore the largest single move available in the
metric, and it is much larger than the move from a ninety-five per cent gap to a
ninety per cent one.

A change that improved fifteen instances of forty-two, and was a two per cent
improvement across the forty-one it did not break, came out two and a half per
cent worse overall because it cost exactly one proof. Decomposing the metric with
that one instance held at its old value is what revealed this; without the
decomposition the result reads as a change that simply does not work, which is
false and would have retired a good idea for the wrong reason.

Two practices follow. Decompose a regression before believing its headline,
because a metric that is deliberately sensitive to the outcome you care about will
be dominated by single instances crossing that threshold. And when reporting such
a result, give both numbers: the change is not a two and a half per cent
regression, it is a two per cent improvement that loses a proof, and those call for
different next steps.

## Five interventions on one loop, five different failures

A column generation loop in this session resisted every attempt to improve it,
and the failures are worth recording together because each looked principled
beforehand and each failed for its own reason:

- Directing the solver at the pricing bound rather than at feasible columns
  halved the column count and dropped one instance's bound from 179 to 123.
- Textbook dual stabilisation, confining the duals to a box, collapsed the pool
  thirty-six fold, from 22153 columns to 604.
- Purging stale columns bought seventy-six per cent more rounds, and the extra
  rounds carried less information: the gap was 1.65 per cent worse.
- Shuffling the pricer's seed order so it did not always start from the same node
  stopped the master descending at all, bound 121 against 162.
- Raising the batch cap on greedy pricing from sixty to a hundred and fifty
  stalled the ascent outright, with exactly one of the first two hundred pricing
  calls returning a column and a final bound of zero.

The common thread is that the loop's behaviour is a balance between how fast
columns arrive and how much each one informs the duals, and every one of these
changes perturbed that balance. A cap that looks arbitrary, sixty columns per
round, turned out to be load-bearing: it is a throttle, not a discard. Before
tuning such a loop, measure whether it is already at a local optimum, because five
experiments spent confirming that is five experiments not spent elsewhere.

## A premise check aimed at the wrong quantity is worse than none

Checking a hypothesis' premise cheaply before building it saved several hours in
this session. It also nearly discarded the session's best-founded idea, because
the check measured the wrong thing.

The question was whether a degeneracy bound could tighten a pricing relaxation.
The check compared the degeneracy bound against the bound already implied for
integral blocks, found it slack on sparse meshes, and wrote the idea off. But a
relaxation's weakness is at its fractional optimum, not at integral points, and
the bound cuts there. The correction was itself wrong: computing the fractional
point as a uniform spread showed the row permitting more than the edge term
reaches, so it should not bind at all, yet it lifted one instance's bound from 37
to 51 reproducibly, because the relaxation's optimum concentrates its weight
rather than spreading it.

A cheap check carries the authority of a measurement, so a cheap check aimed at
the wrong quantity is more dangerous than no check. Before trusting one, state
which quantity decides the hypothesis and confirm the check measures that
quantity. For a relaxation, that quantity is almost never an integral point.

## Correction: that row's harm was the pool it builds, not the solve time it costs

The section above attributes a degeneracy row's harm to its cost inside a
time-limited solve, and says the fix is to compute the bound beside the solver
instead of inside it. The first claim was asserted without a test that could have
distinguished it, and the next experiment refuted it.

In a column generation loop the exact pricer is asked for two different things: a
column, when cheaper pricing comes up empty, and a certificate, when the loop
wants to stop. If the harm were solve cost, dropping the row before the
certification solves would spare the proof it destroyed. It was dropped, and the
instance lost its proof by exactly the same margin as with the row left in, bound
171 where 178 proves, while the mesh instances kept their gains. The harm is not
paid in the certifying solve at all.

What the row actually changes is which columns get generated. Confining it to the
later phase recovered part of the proof, 176 of the 178 needed, and removing it
everywhere recovered all of it, so the damage accumulates with every phase in
which the row shapes pricing. The mesh gains arrive the same way: better columns,
not a better final bound. Benefit and harm act through the same channel, so no
rule about when the row is active can keep one without the other, and three
variants, always active, later phase only, and dropped before certifying, all fail
for that reason.

The general lesson survives in a weaker and more useful form. A valid inequality
added to a pricing problem does not merely tighten a bound; it changes the search
that generates columns, and a decomposition's strength lives in its pool. Before
attributing such a change's effect to solve time, test the attribution directly,
because the experiment that distinguishes a pool effect from a timing effect is
usually one probe, and the wrong attribution sends the next three experiments
after the wrong fix. It sent three after mine.

## Five unrelated techniques, one boundary: blocks small and few

Over this session five bounding and proving techniques with nothing in common
were tried on balanced k-way partitioning, and every one of them degrades with
the same variable, the maximum block size:

- The assignment relaxation is vacuous at every block size: splitting each node
  equally over all blocks satisfies every row at zero cut.
- Column generation certifies, which is what turns its relaxation value into a
  bound and is the gate for every proof, only when blocks are small. Ten of
  forty-two runs certify; of the thirty-two that do not, exactly one is close.
- Provability needs blocks small *and* few: holding blocks at eight and raising
  the instance size produces no proof at any size, so small blocks alone do not
  suffice.
- A degeneracy inequality on the pricing problem, valid for any graph, is tight
  at small block sizes and goes slack as blocks grow, which is also why three
  earlier cardinality arguments failed on exactly the large instances.
- A doubly-nonnegative semidefinite dual, valid at every evaluation, reaches 95
  per cent of the optimum at blocks of four, 81 at sixteen, 15 to 46 at
  twenty-seven, and exactly zero at 131 and 263. Its dual objective pays the
  capacity multiplier at the block size, so once blocks are in the hundreds the
  multiplier is driven to zero and the bound collapses to the unbalanced minimum
  cut.

Five techniques that share no mechanism failing against the same variables is
evidence about the problem rather than about the methods. The boundary is two
variables, not one, and the test that settles it is the semidefinite dual at a
fixed small block size as the instance grows: on a thousand-node mesh in blocks
of eight, the configuration chosen to favour it, it reaches 153 against 657 from
a column generation bound on the same instance. Small blocks do not rescue a
bound whose dual has a multiplier per node, so instance size enters
independently. The practical reading is that
effort spent making any single bound stronger is effort spent against a boundary
that does not move, and that the honest statement of a k-way exact partitioner's
reach is in terms of block size, not instance size: a large instance is tractable
when its blocks are small, and small blocks are not enough on their own.

**Qualified later.** The boundary belongs to these five bounds, not to the problem. None of
them uses what a large block of the given graph can look like. On square lattices that is known
exactly, and the resulting floor is attained at blocks of 24964 nodes; see "A bound that knows
the shape of a block does not decay with its size" at the end of this entry.

## A prototype that returns the same number at every budget is stuck, not converged

A dual bound prototype returned 115.64 at six hundred iterations, 115.64 at three
thousand and 115.64 at twelve thousand, to five significant figures. That reads
as a converged method and a settled answer. It was a stalled iteration with a
fixed step that no longer moved; replacing the step with a normalised diminishing
one took the same instance from 115.64 to 129.65 and the trajectory was still
rising.

Two checks separate the cases and both are cheap. Print the trajectory rather
than the final value, since a converged run approaches its limit visibly while a
stuck one is flat. And validate against an instance whose optimum is known
exactly: an earlier version of the same prototype returned a "bound" of 88.7 on
an instance whose proven optimum is 37, which is impossible for a lower bound and
was caught on the first run for that reason.

### Correction: "the loop trades on column diversity" was the quotable reading, not the supported one

An earlier section of this entry explained a column generation loop's behaviour by
saying it values pool diversity over column quality. That was inferred from four
interventions which each reduced the number of distinct columns and each lost:
dual stabilisation by boxes, a larger per-round batch cap, purging dominated
columns, and polishing the generated blocks by local search.

A later experiment tested the opposite direction and the account did not survive.
Wentges dual smoothing, in a form where the smoothed duals steer only the search
for columns, made one instance generate **ninety times more columns** (79924
against 889) across six times more rounds and return a bound **one unit worse**.
A second instance generated three and a half times more columns and lost twelve
units of bound.

So the column count is neither necessary nor sufficient for a better bound. What
the four original results actually share is narrower than what was published: every
intervention that made the loop generate the same columns more slowly, or fewer
distinct ones, lost. That is consistent with diversity mattering, and equally
consistent with the governing quantity being whether the pool happens to cover the
columns the optimal master basis needs, which neither a count nor a measure of dual
quality captures. The available evidence does not separate those two explanations.

The transferable lesson is about the explanations rather than the loop. Four
measurements pointing the same way supported a weak claim ("interventions that
shrink the pool lose here") and a strong one ("the pool size is what matters"), and
the strong one was the more useful-sounding, so it got written down. It took one
experiment pushing in the untried direction to refute it. When a mechanism is
inferred from failures that all share a direction, test the other direction before
publishing the mechanism, because failures in one direction constrain the
explanation far less than they appear to.

### Correction: a certificate is only valid against the duals it is read from

A Lagrangian bound is valid for any dual vector, which makes it tempting to treat
the duals as a free parameter. A certificate of master optimality is not: the
restricted master is optimal exactly when no column prices out against **its own**
duals. Mixing the two, pricing against modified duals while reading the bound from
the master solved with the true ones, produces a confident wrong answer rather than
a weak one.

In this session that mistake reported two instances' own incumbents back as proven
bounds after two rounds, because the warm start had seeded the master with the
incumbent's columns, so the restricted master value was the incumbent. A second
defect compounded it: the smoothing target was allocated as a zero vector and
written only when the bound improved, so on an instance whose bound never improved
the duals were silently rescaled every round.

The sound separation is simple and worth stating as a rule: **a column is valid
whatever duals suggested it, so heuristic or modified duals may generate columns
freely; a bound and a certificate must be computed from the true duals only.**

The fourteen-instance correctness gate passed at every smoothing level while this
was happening, because its instances certify in the first round, before the faulty
path is reached. That is the second time in one session that this gate was blind to
a soundness defect in a newly added search path. A gate is a regression test over
the paths its instances exercise and carries no information about a path they never
reach: a new search procedure needs an adversarial check aimed at its own code,
written before its numbers are believed.

### Measure the benchmark's noise before trusting any verdict under it

This session ran 247 experiments before measuring how much its own benchmark varies
when nothing changes. Running the identical binary twice, with no edit between the
runs, moved the aggregate metric by **0.95 per cent**; three runs of the same code
spread over the session covered **3.1 per cent**, and the value that had been carried
as the standing result sat at the top of that range.

Branch and bound under a time limit is chaotic, so this should have been expected: a
different node order finds a different incumbent at the cut-off, and parallel runs
share a machine whose load varies. The consequence is blunt. Any verdict decided on a
margin below the floor was not decided by evidence, and in a long session a
substantial number of them are.

Two mitigations are worth more than extra replicates:

- **Prefer a discrete statistic.** Here the count of instances proved optimal was
  stable at eight across every replicate while the aggregate gap moved by one per
  cent. A statistic that only changes when something categorical changes is immune to
  the chaos that moves an average.
- **Check which instances moved, not just the average.** See the next section.

The headline survived: a roughly fifty per cent improvement is far outside a one per
cent floor. It is the fine grain that does not.

### An aggregate improvement from instances the change cannot reach

One experiment dispatched a parameter on instance size and came back with the metric
improved by half a per cent, every proof retained, and a clean correctness gate. By
the protocol's keep rule it was an accept. Per instance it was a regression.

Of the nine runs whose result moved, **five were instances the change does not touch**,
one of them swinging fourteen points of gap on its own with no code path reaching it.
Of the four runs it does touch, three got worse. And the instance whose measurement
motivated the whole hypothesis did not move at all.

The check that caught it costs one query: list the instances whose result changed, and
ask which of them the change could even affect. If the movers are mostly outside the
code path, the aggregate is reporting the machine, not the change. If the instance that
motivated the hypothesis is not among the movers, the hypothesis was not tested.

This is worth building into the loop rather than remembering, because the failure mode
is invisible from the summary line and looks exactly like success.

### When a certified relaxation still will not yield a proof, look at the degenerate face

A set-partitioning relaxation that has been certified optimal can still leave a proof
out of reach, and the reason is sharper than "the gap is not closed".

By duality, an integer solution of cost c satisfies `c = z_LP + sum of reduced costs of
the columns it uses`, and every reduced cost is non-negative at optimality. So a solution
of cost `z_LP` exactly must be built **entirely from columns of reduced cost zero**.
Proving that the incumbent one unit above `z_LP` is optimal therefore means enumerating
the whole reduced-cost-zero set and showing no feasible solution lives inside it.

On one instance here that set passed 45230 columns at four times the budget without
completing, with the incumbent already equal to the true optimum on every seed tried.
The barrier was not the bound, not the incumbent and not the time limit: it was the size
of the degenerate face at the relaxation optimum.

That diagnosis also says where to push, because the face's size is not a property of the
problem. Simplex returns a **vertex** of the dual optimal face, which makes as many
columns tight as it can. The Lagrangian bound is the dual objective and is therefore
**constant across that whole face**, so a dual from the relative interior keeps the bound
and the enumeration window unchanged while minimising the set of tight columns. Barrier
without crossover is the standard way to get one. Note that a general "use barrier"
experiment is a different and usually losing change, because barrier is slower per
iteration; the narrow version solves only the final master whose duals feed the
enumeration, and leaves the pricing loop alone.

## A Lagrangian floor multiplied by k cannot be rescued by a cheap bound

The Lagrangian bound for a set-partitioning decomposition with a cardinality row is

```
LB = z_RMP + k * min(0, rc_min),   rc_min = -(upper bound on the pricing objective) - mu
```

and it is valid whatever the pricing did, which is what makes it attractive: the pricing
problem may time out and the bound still holds. The trap is the multiplier. The floor only
clears zero when `|rc_min| <= z_RMP / k`, so with a master value near 2000 and k = 16 the
pricing bound has to be within about 125 of the true pricing optimum. Any bound looser than
that yields a floor so negative it never improves on the trivial one, and the run reports no
bound at all despite computing a valid one every round.

Five experiments in this session died against that single mechanism before it was stated:
a pricing relaxation strengthened by cardinality, a degree-capped edge count, a
`t(t-1)/2` edge bound, and the exact algebraic bound `pobj(B) <= sum of duals of B`
(which follows because a block's internal edges never exceed half the sum of its degrees,
so the `-deg/2` terms cancel). Every one of them is valid. Every one of them is inert,
because none is within `z_RMP / k` of the pricing optimum on an instance where pricing
cannot be solved.

**Transferable rule.** Before investing in a cheaper valid bound for a Lagrangian floor,
compute how tight the bound must be for the floor to bind, by dividing the master value by
the multiplier on the dual being relaxed. If the required tightness is a small fraction of
the quantity being bounded, no cheap bound will do, and the only remaining lever is making
the subproblem itself tractable. This is a one-line calculation that would have saved five
experiments.

## A proof mechanism: improve the incumbent to shrink the window you must enumerate

Where the relaxation is tight but a proof is still out of reach, the obstacle is often
proving *exhaustiveness* of a candidate set rather than searching it. The working sequence:

1. Certify the relaxation, so the duals are its own and the bound is real.
2. Spend budget improving the incumbent at the wide reduced-cost window. This is cheap and
   is the step that matters, because the window is `incumbent - 1 - z_RMP`.
3. The improvement tightens the window, often by orders of magnitude in the number of
   qualifying columns: on a 105-node instance, 1.24 to 0.24 took the qualifying set from
   over 100000 columns to 753.
4. Enumerate the tightened window completely and solve the exact cover over it. Infeasibility
   over a *provably complete* pool is a proof.

Two measured warnings. Enumerating at the wide window is worse than useless: the complete
set was large enough that the exact cover over it could not even find the improving solution
that a small incomplete pool finds in seconds, so the wide pass must stay incomplete and
cheap. And the pass that proves must have budget reserved for it, because the pass that
improves will otherwise spend the run to its last second and the proof pass never executes
at all: 0 of 5 replicates against 3 of 3 once a share was held back.

## Check that the thing you are testing is switched on

Four times in this session a result was measured for a feature that never executed: a guard
whose threshold was never met, a closing step gated on a condition that never held, a
column cap that was never reached, and a reserve that computed to zero because the budget
it scaled against was a quarter of what was passed in. Each time the measurement looked like
a clean refutation, and each time three or more further experiments were built on it.

**Transferable rule.** Any experiment whose change is conditional must print that the
condition fired, with the values that decided it, and the first run must be read for that
line before its metric is read. The cost is one log line; the alternative is a chain of
confident conclusions about code that did not run. The byte-identical metric across arms of
a sweep is the signature to watch for: identical to the last digit means inert, not neutral.

## When a bound family decays, read it as a map rather than a verdict

Six independent bound families were tried here and all six weakened as the blocks grew: a
semidefinite dual reached 95 per cent of the optimum at blocks of four, 81 at sixteen and
exactly zero at 131; substitute pricing bounds had to land within the master value divided by
k; tree inequalities capped at about k forced edges; a bisection floor measured a cut across
two parts while the objective counted cuts across sixteen; and a densest-subgraph floor went
negative at large blocks. Each was recorded as its own discard, which is six ways of saying
the same thing without hearing it.

Read as a map instead, that list says where the proofs are: small blocks. Following it to the
smallest block a partition can have, where every block must hold a node, turns the problem
into a different one. With blocks of at most two a block is a pair, a pair need not be
adjacent, and the only thing an assignment can change is how many pairs happen to be edges,
so

    OPT = m - min(nu(G), n - k)

by maximum matching. That is polynomial, and it proved optimality on a grid of 99856 nodes in
0.014 s and on a random graph of 100000 nodes in 0.061 s, using 14 and 16 MB, after the same
instances were out of reach of every formulation in the solver. The general lesson is not
about partitioning: a family of bounds that decays along some parameter is telling you which
regime is provable, and the regime at the extreme of that parameter may be a problem with a
different complexity.

## A cap in the model can make the bound free, leaving only the primal

The first version of that matching solve spent 300 s and failed on the hundred thousand node
random graph, finding 43124 of the 50000 pairs. The natural reading, and the one taken, was
that the solver was too slow. It was the wrong reading. The model capped the pairs at n - k
and each pair removes at most one edge from the cut, so m - (n - k) was already a valid lower
bound: there was never a bound to close, and a matching of that size proves optimality by
itself. Replacing the search with greedy matching plus augmenting paths proved both instances
in milliseconds, a speedup of three orders of magnitude on one and a proof where there had
been none on the other.

The signature worth recognising: when a constraint bounds the objective from the direction the
proof needs, a feasible solution attaining that bound is a complete proof, and a search is
being asked to rediscover what a constructive algorithm supplies directly. Check whether the
formulation's own rows already bound the objective before concluding that a timed-out run
needs more time.

## A fall-through can put another model's numbers in your table

Blocks of three were tried after blocks of two, as exact set packing over edges and connected
triples. An earlier version of this entry reported that it failed at scale and concluded that
exact solving ends at the polynomial boundary. That conclusion is withdrawn. The packing path
returned "no proof" and the general model then ran, printing its own result line, and the
script kept the last line. Three of the four published rows belonged to the general model.

The rerun, with the model name and solver status logged, showed the packing model within 0.14
per cent of optimal on a grid of ten thousand nodes and 0.72 per cent on one of a hundred
thousand, at the 300 s limit. It gave no useful bound on random graphs of those sizes.

What to take from it: print the model name and status on every result line, keep every line
rather than the last, and treat a run that ends well short of its time limit as unexplained
until a log explains it. A path that gives up should also hand over the partition and bound it
has, not discard them.

The packing model of that attempt was also wrong, which the comparison above did not reveal;
the next section says how that was found.

## Agreement on a few instances did not reveal an unsound model

The first packing model for blocks of three required more of a partition than the problem does:
it excluded a pair sharing its block with an unrelated node. It returned plausible values on
the instances it was tried on. Against brute force on 288 random graphs of up to a dozen nodes
it claimed 36 false optima, and on real graphs it later proved to be off by 4 edges in 1660 and
by 318 in 5882.

A second path, exact matching for blocks of two, was correct on every benchmark graph and wrong
on a four-node weighted cycle, because it silently assumed unit weights.

Both were found by the same cheap test: thousands of tiny random graphs, odd shapes included,
compared with an enumeration that shares no code with the solver. Do this before the first
large run of any new solve path, and measure the objective from the written solution, not from
the formula the path used to derive it. Guard each path with the assumptions it makes.

## Whether pieces fit into small blocks is linear up to five nodes

Choose disjoint connected pieces, maximise the edges inside them, and require that they can be
completed to k non-empty blocks of at most s nodes. For small s the fitting condition is linear
in the number of pieces of each size, beside the condition that sum(|B| - 1) <= n - k:

    s = 3:  pieces <= k
    s = 4:  2 L + p <= 2 k                    L = pieces of 3 or 4 nodes, p = pairs
    s = 5:  L <= k  and  2 L - t + p <= 2 k   L = pieces of 3 to 5, t = triples

So the model stays a packing problem with a few extra rows. At 300 s and one thread it proved
collaboration, metabolic and e-mail networks of up to 1589 nodes that a general model with
column generation did not, and on triangulated meshes it left gaps of 0.05 to 2 per cent where
the general model left 40 to 80. The limit is the number of connected pieces: graphs with hubs
exceed four million at blocks of four or five.

## A bound that knows the shape of a block does not decay with its size

Every general bound tried here weakened as blocks grew. A bound specific to a graph family need
not. A set of s cells of the square lattice holds at most 2 s - c(s) edges, c(s) = ceil(2 sqrt(s)).
Hence, for a lattice graph with n nodes and m edges cut into blocks of sizes s_i,

    cut >= m - 2 n + sum c(s_i)

and on a full W x H rectangle, where a block can also use the border,

    cut >= 1/2 sum min(c(s_i), W, H, c(n - s_i))

minimised over the admissible sizes. Square tilings attain the second. A grid of 99856 nodes is
proved at four blocks in 0.03 s. The coordinates are recovered from distances to two corners
and verified edge by edge, so a wrong guess loses the bound and never its validity.

The scope is narrow: it needs a graph that embeds in the lattice, no real graph in the benchmark
does, and where k does not tile the rectangle a gap of up to about 10 per cent remains. The
transferable part is the question to ask of a family: what is the most a set of s nodes can hold?

## When the cut is small, let the effort follow the cut and not the graph

A road network of 114599 nodes has a bisection of 16 edges. Every integer program tried paid for
the nodes and returned a bound of zero. Combinatorial branch and bound after Delling, Goldberg,
Razenshteyn and Werneck proves it in 7 s on one thread. Its bound is a flow between the assigned
sides plus edge-disjoint cells that must be cut to balance them. To refute a cut below C, split
the edges into C classes: a solution leaves one class uncut, so contract each class in turn.

Two additions paid off.

- Merge hanging trees and chain pieces of weight at most p, and widen the balance limit by
  (C - 1) p. Each moved piece is charged to a cut edge of its own, so refuting the merged problem
  refutes the original. Choose all merges before doing any: merging along a chain one piece at a
  time collapsed whole chains while the slack paid for one. Brute force found that.
- When a node joins a side, cancel the flow between that side and the node. An inherited flow
  otherwise blocks edges the cells could use. This made the serial proof five times faster.

## A floor for k blocks that needs no bisection

Under a limit U every block has between L = n - (k - 1) U and U nodes. Let phi be the least number
of edges leaving any node set of such a size. The block boundaries add up to twice the cut, so

    cut >= k phi / 2

and the bisection prover computes phi once its two sides have separate limits. The bound is tight
when all blocks can have the least boundary at once: finan512 (74752 nodes, 261120 edges) is
proved at k = 4 and k = 8 with cuts 324 and 648. Elsewhere one cheap block is counted k times; on
the road network the floor is 24 against 46 at k = 4. The smallest block boundary in a heuristic
partition caps the floor before any search, which tells where it is worth computing.

## A parallel search must prove that it searched everything

- Count a task when it is created and when it is finished. One that times out, throws or runs out
  of memory is never finished, and then nothing is claimed.
- Give each closed leaf at depth d the weight 2^-d. Per class the weights must add up to one. A
  build that dropped one subtree on purpose was reported as unproved by this check.
- Inject failures and confirm that no run claims a proof.
- Treat a superlinear gain as a warning. Sixteen threads visited 17 times fewer nodes than one,
  which looked like lost subtrees. It was a weakness of the serial version: a handed over subtree
  started with a fresh flow. Knowing why was worth more than the speedup.
- Print the certificate with the result. Enforcing it silently leaves a log that cannot show it.

A recursive search also needs explicit thread stacks. The default was 2 MB and overflowed at a
depth of about ten thousand.

## A multiplier on the block size makes a priced bound worthless

Prices on nodes avoid counting a cheap block k times: any prices pi give the bound sum(pi) plus k
times the least of boundary(B) / 2 - pi(B) over feasible blocks B. If the size limits enter that
minimum only through multipliers, the bound is zero for all prices, because a mixture of the empty
set and the whole graph meets every condition. The search has to enforce the limits itself.

Inside such a search, bound and size strengthen each other. If every block below a node has
boundary at least v, a violating block must be worth more than v and so must weigh at least what
the best priced nodes need to reach v. One target went from unfinished after 862241 nodes to
proved in 6817. The next section replaces this by a single bound.

## Join flow, size, price and cells through one multiplier

The priced search asks whether a block B exists with boundary(B) < mu + p(B). Let v be the flow
between the assigned sides, and grow disjoint cells of free nodes, each hanging on a side by an
edge the flow leaves room on. A cell that is split from its side costs one more edge. For any real
l, the added weight times l is at most max(l (U - w), l (L - w)), with w the weight already in B.
So a violating block is excluded if, for some l,

    mu + p(assigned) + max(l (U - w), l (L - w)) + sum over loose nodes of (p - l w)+
      + sum over cells of max(0, r - 1) or, for cells on the block's side, max(P - l W, r - 1)

is at most v, where r is the sum of (p - l w)+ over the cell, and P and W are its price and weight.

- Every l is valid, so a poor l never gives a wrong proof. It only gives a weak bound, and nothing
  in the output shows that. The expression is convex in l: bisect on the sign of its slope, and
  include the breakpoints of whole cells near (P + 1) / W in the range.
- The separate cell bounds became useless next to it. Dropping them added 96 nodes to 48493.
- Branch on nodes with a high price. That gave 1.9 to 2.9 times fewer nodes at three targets.
- Use local search to find violating blocks and the exact search to exclude them.

On the road network with 114599 nodes and k = 4 this proves a floor of 38, where the boundary
floor gives 24 and the best known cut is 46.

## Equal node counts are a test for a parallel search

If the work at a node depends on its assignment only, the tree has the same size for any number of
threads. Here it did not: more threads visited fewer nodes, which again looked like lost subtrees.
The cause was a multiplier remembered from the previous node, which hid how roughly it was
computed. With the exact one the tree had 48493 nodes on 4, 12 and 24 threads.

## Test the whole chain, not only the search

The search agreed with enumeration while the complete program still made 26 false claims on small
graphs. The slack that pays for merging had grown until an empty block was allowed. Two habits
found it: ask the program to prove values just above the known optimum, and count how often each
step really ran. A first set of small graphs passed without merging a single node.

## Comparisons under a time limit need the same moment and spare cores

Run both versions at once, repeat the pair, and keep the number of threads below the number of
cores. One change looked two units better in three single runs and two units worse in both repeats.

## Judge a general solver on a broad set, and expect the first held-out result to disappoint

After many experiments on a few graphs, the solver was moved to a set of 433 runs in eleven classes,
with 339 more runs held out, and one thread and 60 seconds per run. Results are proofs, then the
shifted geometric mean gap.

| set | runs | before: proofs, gap | after: proofs, gap |
|---|---|---|---|
| development | 433 | 80, 31.7 % | 93 and 96 (two repeats), about 12 % |
| held out | 339 | 46, 38.1 % | 46, 16.5 % |

The gap improvement carried over. The gain in proofs did not. The proof counts include runs that are
correctly shown to be infeasible (12 and 8), which should be reported separately, because every
version solves them. (An earlier version of this table had 47 in place of the first 46. One of those
proofs was false, see the last section.)

A second evaluation came after about twenty more experiments, judged on fresh graphs from the same
generators in addition to the development set. The comparison was written down before the run, and
both versions ran in one sweep with three repeats:

| held out, 339 runs | proofs with a partition | infeasible | gap |
|---|---|---|---|
| before | 38, 38, 37 | 8 | 16.3 % |
| after | 43, 42, 43 | 8 | 12.6 % |

This time the proofs carried over (7 gained in all repeats, 1 lost). What differed was the way of
selection: several repeats per version on an idle machine, fresh graphs that rotate, and changes
kept only if no class loses.

- A change that acts on few runs cannot be judged by the mean of the whole set. Compare on the runs
  it can reach, with more repeats. One such change had looked two proofs better and turned out neutral.
- Pair the runs. On the development set 15 runs were gained and 1 lost, held out 2 and 2.
- Two runs of the same binary differed by 3 proofs. Smaller differences are not evidence.
- Hold out whole generator types and families of graphs, not only seeds.

## A flow bound for k blocks that works on any graph

Send y w(u) units from a node v to every node u of a set S. The block of v weighs at most U, so nodes
of weight at least w(S) - U lie outside it, and the cut edges carry at least y (w(S) - U). If many
such flows together respect the edge weights, the sum of these values is a lower bound, for every k
and all weights. Multiplicative prices and shortest path trees find the flows. On the
development set this did more for the gap than any change to the integer program.

- Let the phase stop when the bound grows by less than 1 % while its time grows by half.
- The final prices, scaled, are a good fractional cut. They are a good start for a cutting plane
  model with one binary variable per edge, whose rows are the same trees.
- Such a model can lose proofs by running on below a bound that is already known. Stop it then.

## Keep estimates and certificates in separate variables

An eigenvalue estimate was merged into the proven bound, which gave a bound of 1 on three graphs
whose optimum is 0. The final check (no claim if the bound exceeds the cut) refused the result.
A second guard voids every claim of a run in which any bound is infinite or not a number. Test such
guards by injecting faults: before the guard, a finite bound of 1e60 became a false proof.

## Contract with the capacity a bound leaves unused

Tree flows give a lower bound B together with loads l(e) <= c(e). Every feasible partition then cuts at
least B plus the unused capacity c(e) - l(e) of its cut edges. So if the minimum cut between u and v in
the unused capacities exceeds C - 1 - B, for the cut C of a known partition, u and v share a block in
every better partition and become one node.

- The rule needs no assumption about balance: better partitions keep their cut, block weights and number
  of blocks. A merged node heavier than the limit, or fewer than k nodes, proves that C is optimal.
- Scans in the style of Nagamochi and Ibaraki find such pairs in nearly linear time.
- It works when the gap is small and the graph is sparse or clustered. One graph with 100,000 nodes and
  k = 8 went down to about 100 nodes and was then solved. It does nothing for dense graphs and hubs.
- A bound b for the contracted graph proves min(b, C) only. Cap it there.
- Reduce while the flows run, not at the end: this took one instance from 49 to 9 seconds. Read the value
  before the loads if other threads add to both.
- Development set, two fair repeats: 93 and 93 proofs to 95 and 95.

## Chains and hanging trees as single nodes of a flow bound

On road networks a flow tree can treat a chain of equal edges or a hanging tree as one node. The hidden
edges need two corrections, for amounts that are cut off inside a chain and for flows that start there.
On a road network with 1.4 million nodes the bound at k = 4 rose from 60 to 100 (best cut 171).

## Balance conditions per node make a strong bound for graphs with hubs

Unit vectors for the nodes, and for each node the condition that the nodes of its block weigh at most U,
give a semidefinite relaxation that can be proven with a sparse factorisation. On a social network with
28,000 nodes the bound at k = 4 rose from 16,000 to 85,000 (best cut 137,000). A few hundred Lanczos steps
tell whether the factorisation will succeed. Fixed limits on the needed loss each lost some graphs. Choosing by a forecast of
the competing bound was not reliable either, see "A forecast must not decide about a proof that is nearly
done" below.

## Near the time limit, measure on fair ground

A new version seemed to lose 3 of 90 proofs in every sweep. On an idle machine both versions proved the
same runs. The sweeps ran 180 processes on 128 cores, 8 to 10 % slower per process, and proofs that need
50 of 60 seconds fell away.

- Give every process its own physical core, interleave the versions within one sweep, and keep other work
  on other cores. All versions then agreed within one proof.
- A crossed test (each version in front, each as the load behind) separates logic from load.
- Look up which binary a stored run used before arguing from its name.

## Compare every bound with every cut ever found

A check of 46,601 stored runs, bound against the best cut known from any version, found one bound above a
known cut. An old eigenvalue bound took its block limit from the number of nodes on graphs with node
weights. Enumeration then showed 62 wrong values in 2,053 small graphs. The bound was only used from 500
nodes on, so no test on small graphs had reached it.

- Run this check after every sweep. It takes a minute.
- If code has a lower limit on the size, test it with that limit removed.
- Test the test: break the code on purpose and see it fail. One such check passed only because the
  compiler had picked up the unbroken header.

## Let overloaded edges pay their excess instead of scaling everything

A packing of flow trees with total value V and use u(e) is usually divided by the largest ratio u(e)/c(e).
Every scale s gives a bound: cut >= sV - sum over e of max(0, s u(e) - c(e)). The best s is where the use
of the full edges sums to V. A few overloaded edges then cost only what they carry too much.

- 48 large runs, one thread: mean gap 37.0 to 33.8 %. With 16 threads 31.6 to 26.8 %.
- When one edge stands for a chain or a hanging tree, it is enough that it pays once. Any partition can be
  simplified, without a larger cut, until at most one hidden edge of a chain is cut.

## More threads: first more trees only, later a better bound

With 1, 4, 16 and 64 threads the number of trees grew linearly (77 to 4,896 in 40 s), the bound did not
(178, 370, 788, 865). So neither memory nor locks were the limit, but the value of each additional tree.

Measured again after many changes, on five graphs with 40,000 to 1,600,000 nodes and for 25 s, the picture is
another one. With 64 threads each thread still built 47 to 137 % of the trees that one thread builds alone, and the
bounds rose from 6,770 to 8,242, from 32,814 to 55,537 and from 3,002 to 36,166. On large graphs the number of
trees is the limit. A statement about scaling holds for the version it was measured with.

## A forecast must not decide about a proof that is nearly done

A strong bound (vectors, 10 to 20 s) and a steady one (flows) compete for the time. A forecast of the
steady one decided. It was wrong by up to a factor of two in both directions, and a better steady bound
made its forecast larger and thereby lost proofs elsewhere: the gap on a social network rose from 32 to
41 %. A better curve fit for the forecast did not repair this. What did:

- One thread: also run the proof if the steady bound, at half of its forecast, would lose more than the
  proof costs, but only if the proof is nearly certain. Without that condition a proof that was secured to
  46 % used half of the time and failed.
- Several threads: no choice. The proof runs beside the flows, and its result is used if it helps.
- Do not stop a proof under way because the share of its phase is over. One was cut off shortly before
  its end, which cost 93 % of the bound.

## Look for results that are found and then lost

Three leaks between phases, all found by reading logs of single runs and then counted over the whole set:

- 28 % of the runs started later phases from a worse solution than the best one known.
- In 1.4 % of the runs a phase found a better solution and the final answer did not contain it, once by 9 %.
- A covering relaxation returned overlapping blocks, and the whole solution was thrown away. Leaving each
  node in one of its blocks repairs it.

Local search from the best solution, after a rounding step and for at most 4 % of the time, brought the
mean distance to the best known cut from 0.7 to 0.2 %.

## Check that the check reaches the new code

98 instances with known optima passed with the new parallel path, and none of them had entered it. A build
that forces the path entered it 40 times, with 26 finished proofs, and only that was a test. Print a line
when a path is taken, and count those lines before believing a clean result.

## A gain on the graph that inspired a change is not evidence

A rule for choosing the kind of flow tree raised the bound on one web graph by a factor of five and the mean
over 48 development cases by 3 %. On 23 graphs that were in no suite the mean fell by 7 %. Keep a few
graphs outside every suite for such decisions.

## Drop the coupling row, and pricing becomes local

For small blocks (up to about 18 nodes) the relaxation over whole blocks is hardly weaker without the row for
the number of blocks. Then only connected sets matter, and pricing is one small search per node.

- Dual values that are not yet feasible still give a bound: lower the prices of every set with a surplus until
  none is left, and sum them up. This was far better than charging each node its own best surplus.
- Share the step budget between the nodes. Most need few steps, some need very many.
- Look at the hopeless cases first: a cheap test with the prices of the best partition saved 8 to 14 of 60 s.
- Feasible prices can be improved region by region. Regions with disjoint surroundings are independent, so this
  runs in parallel (bounds on two meshes with 45,000 and 65,000 nodes rose by 10 % with 16 threads). With one
  thread the whole program was as good.
- The test against enumeration did not find a missing lock on tiny graphs with three threads. With random
  delays in the threads it did, at once.

## A bound that jumps between two levels is a scheduling fault

Collect the final bound of every run over many builds and list the cases with a spread above 10 %. Of 1115
cases 76 were on that list. Some of them are real improvements or chance, but the logs of a few showed faults
that had passed for noise:

- An iterative dual whose certified loss jumps was used in its last state. Keep the best state.
- A proof was given up since it was worth 0.6 % less than the forecast of the other method, while its relaxation
  was worth twice as much. Go on while the promise is large.
- The forecast of the other method assumed a constant gain for each doubling of the time. On large graphs it
  still grew linearly, and the forecast was too low by a factor of three.
- The speed of a dense factorisation was measured on a matrix that was too small for the number of threads,
  and while other threads were still busy. The rating was a third of the real speed, so large proofs seemed
  out of reach.

## Size limits deserve a second look

Large irregular graphs had bounds close to zero, and a vector relaxation that was worth 40 times more had no
proof because of a limit on the factorisation. Its real cost, after the elimination of nodes with few
neighbours, was 2e10 to 3e13 operations. With 12 threads and 60 s one graph with 100,000 nodes and 300,000
edges went from a bound of 7,900 to 41,440 at a cut of 70,294. Compute the cost before you call a proof impossible.

## Forests need their own search

A multilevel heuristic was up to 47 % above the best cut on trees with 100,000 nodes, and rounding helped only
now and then. Three steps removed the luck: cut a depth first order (heaviest subtree last) into blocks where
few edges cross, split pairs of neighbouring blocks in the best way with a dynamic program over the trees (only
entries below the present cut matter, which keeps the tables sparse), and partition small groups of
neighbouring blocks anew. The mean distance to the best known cut fell from 3.9 to 0.1 %.

## Triangle inequalities as new edge weights

For a relaxation with unit vectors, inequalities on the triangles of the graph need no new machinery. Moving
weight m from the edges ab and bc to ac, and taking the same m from both, never makes the cut of a partition
heavier, since a and c are separated only if one of the other two pairs is. Extra weight l on an edge makes it
heavier by at most l. So a bound for the new weights, less the sum of all l, is a bound for the old ones. The
pattern of the matrix stays the same, and so does the cost of the proof.

- On friendship networks the proven bound rose by 8 to 20 %, on random graphs not at all.
- Round the multipliers to multiples of a power of two. Then all sums are exact and need no error margin.
- Do not judge an iterative relaxation by its value. On meshes it stood at 912 with a cut of 71. The value less the
  estimated loss of a proof told the two kinds of graphs apart: 125 % loss there, below 1 % on the networks.
- A forecast for the competing method was no guide either. It said twice what that method reached.

## A certificate must accept the harmless special case

The proof refused a matrix because one set of conditions had only zero multipliers. The code took this for an
error, although such a set adds nothing. It cost three dense graphs 18 % of their bound, and four proofs in a row
failed with a loss far above the estimate. If a proof fails where the estimate says it cannot, print which test refused it.

## Longer cycles do not help on meshes

Cycle inequalities extend the triangle ones to graphs without triangles. In a prototype the search for violated
cycles, limited to 3000 steps for each edge, found none on three meshes, and on a fourth the value rose by 1 %. The
relaxation stood at 9 with a cut of 123 on one of them, far too low for such small gains to matter. Check the value and
the number of violated inequalities in a small program before building them into the solver.

## Cheaper trees: a rough order, and data that lies together

Any tree gives a valid bound, so the search for it may be sloppy. A priority queue that ignores the 18 lowest bits of
its floating point keys (3 % of the distance) built more trees in the same time until every node had had two turns.

- On large graphs the mean gap fell from 25.2 to 23.8 % with 16 threads. On a few graphs the bound flattens at a lower
  value with rough trees. Going back to the exact order once the gain falls off repaired those and lost more elsewhere.
- Keep the exact order while a forecast is made from the progress. Rough trees start faster or slower than they go on.
- The search spends its time on random access to node records. The two fields that every arc reads (distance, mark) in
  an array of their own, and the next nodes fetched ahead, gave 2 to 36 % more trees, all of them the same as before.
- Compare such variants on the same cores in turn. Without that a prefetch worth 0 to 4 % looked like 25 %.

## A change for speed needs a comparison step by step

One line restored exact distances from rounded keys and also touched entries that were old on purpose. All bounds
stayed valid, so the correctness gate and the fuzz test passed. The trees were different from the second one on, and
forecasts and decisions drifted. Seven builds went by before the first 400 trees were compared with those of the old
code, with the new option off. That comparison took a minute. Do it first.

## Ask what the later phases have ever achieved

On large graphs the phases after the flow bound took 30 to 40 % of the time and had not raised the bound in any of 94
runs. A table over 1,760 runs, by size, block size and remaining gap, showed where they do help: below 2,000 nodes,
near trees, for tiny blocks and for small gaps. Elsewhere the flows now keep the time. The logs held this all along.

## Measure a kernel in the build and under the load in which it runs

The dense Cholesky factorisation behind the vector proof took twice as long in the solver as in its own test program.
The build of the solver passes `-funroll-loops`, and GCC 13 then unrolls the innermost loop of the 6 x 8 kernel as well:
6.9 instead of 13.1 billion multiplications per second. `#pragma GCC unroll 1` on that loop restored the speed, with
the same result to the last digit shown. The kernel had been tested several times before, always without the flag.

- Compile kernel tests with the exact flags of the program, and compare their time with the phase times in its log.
- A second level of blocks (48 and 192 columns) gave 7 % on an idle machine and 18 % with twelve copies at once. Then the
  copies share the path to the memory. Decide on such changes under the load of the real runs.
- A forecast of the time from a matrix with 768 rows was half of the real rate, from 2,304 rows four fifths.
- On 159 graphs that depend on this proof, the mean gap fell from 39.2 to 38.1 %, more than from three attempts to
  repair the scatter of the proof itself.

## Many threads need smaller steps, but not from the beginning

In a multiplicative weights method, trees that are built at the same time do not see each other's prices. If each covers
half of the graph, 64 threads act like one step that is 64 times as large. On some graphs 64 threads then built two to
five times as many trees as 16 and ended with a lower bound (52 instead of 65 with a cut of 71). All bounds were valid,
so no test for correctness shows this. Compare the bound over the number of threads, graph by graph.
Smaller steps from the start repaired these graphs and cost up to a quarter of the bound on the largest ones, where only
few trees are built and large steps bring them forward. What tells the two apart is the progress of the prices: the step
times the largest load over ln(m). It passed 6 within a second on the first kind and stayed at 0.4 for the whole run on
the second. With a reduction that follows this measure, the mean gap with 64 threads fell from 23.5 to 21.8 %. A
reduction from the start gave 22.1 %, one that follows the clock 22.9 %.

**Measure the gap against a cut from outside.** For a long time the gap was taken against the solver's own best cut, and
the cuts were compared among its own runs. An independent heuristic with strong settings was 2.3 % better on average and
up to 17 % on the largest graphs. What showed it was scaling: on one family of meshes the bound divided by the side
length stayed constant with growing size, the cut did not. A strong heuristic in a process of its own, beside the bound,
then lowered the mean gap with 16 threads from 23.4 to 22.5 %. It has to replace a thread and not share its core: loops
that wait for the slowest thread lost up to a fifth of their bound otherwise.

**A search that finds nothing needs a planted case first.** The first test of a new family of inequalities reported no
violated one. It also did so for a point that violated all of them, because the search had not converged.

## Plant an error where the test can see it

A planted error in a new path to the bound went unnoticed on 260 random clustered graphs. The relaxation was at half of
the optimum there, so a value that was a few percent too high stayed below it. On dense graphs with 8 to 18 nodes the
relaxation comes within 10 % of the optimum, and a planted error was found within 120 graphs. Compare every certified
value with the optimum, not only the final answer.

**Enumerate before the first number.** A search over merged groups of nodes looked promising on four graphs. It closed
163 of 200 claims above the optimum once every small case was enumerated, so its first results were void. Run the
enumeration, with a planted error, before the first measurement and not after the first success.

## A rule that gives up early can hide the best bound

Prices p on the nodes with p(S) at most half the boundary of S, for every connected set S that fits into a block, give
the bound sum of p. The phase ended after half a second, because most searches did not finish in 100 steps per node.
Nobody had asked for its limit. Column generation over enumerated sets put it at about 11,470 on a mesh with 1,000 nodes
and blocks of 8, where the solver proved 9,818. Compute the limit of a bound offline before you set its time.

Three things brought it there with 16 threads (11,460 after 60 s). All nodes are searched at the same prices, so the work
splits without coupling. Each node loses only what its own search could not exclude. Nodes leave the search if the
shortest path to them, with max(0, price - gain) as the length, already exceeds what a set may lose.

Steps and prices compete for the time. If the searches lose far more than the prices still gain, more steps pay and new
prices do not: one tree went from 5,502 to 6,183. If the loss is still above 1.5 times the relaxation with four times the
steps, stop. No run beyond that point ever used the phase, and the time was missing elsewhere.

**A rule measured with many threads needs a second measurement with one.** The same stop removed the whole gain with one
thread, because the sequential search charges its losses differently and improves more slowly.

## Compare a new bound with the full solver first

A linear program over blocks around each node beat the flow bound on every small graph. It was reported as progress.
The solver has several bounds, though, and their maximum was better in all cases. The baseline is the whole solver.

## Separate a weak relaxation from a slow method

The flow bound was poor on graphs with hubs, and the relaxation got the blame. An exact linear program over the same
trees, solved offline on graphs with 1,000 nodes, showed a different picture: 368 against 291 on one graph, 246 against
195 on another. The first-order method was the weak part. It loses a condition that the program has, namely that no edge
is longer than 1. Without that condition the limit was 291, just what the flows reached.

A method that keeps each length below 1, with x = 1 / (1 + exp((1 - load/capacity) / tau)) and a falling tau, came to
within one percent of the limit in a minute. **Solve the relaxation exactly on a small case before you look for a
stronger one.**

A short trial decides between the two methods, since meshes and roads gain nothing. Two details of the trial mattered.
Its stop rule must scale with the size of the graph; waiting a full second cost graphs with 100 nodes 20 % of their time
to proof. And it should end once its projected value stays below a bound that is already proven.

## A zero that nobody measured

A phase ended after half its time if its bound was still zero. The bound was computed every 25 steps and cut off at zero.
On graphs with 1,000 nodes the half time could come after 16 to 24 steps: in 81 of 806 runs the zero was the initial
value and nothing had been computed. In 214 more runs the bound had been computed and was negative, but the code kept
only the zero. The value below zero tells at the first look what will happen: graphs that gain were already positive, the
others mostly far below. With a rule on that value the bound rose from 684 to 897 on one graph and from 1,114 to 1,342
on another.

The sign was a bound that jumped between repeats of the same run. Follow such jumps to the log lines that differ.

## Stop rules must use the time of their own phase

A stall check at 1.5 times the time since the start of a stage looks harmless. When a new step delays the phase by three
seconds, every later check moves, and the phase ended 12 seconds later without any gain. Measure from its own start.

## Keep the state before a refinement

Triangle inequalities lifted a relaxation by 0.1 %, but the refined state needed a loss of 54 % to become a certificate,
while the state before needed 5 %. The proof was dropped and the bound fell from 15,600 to 6,200. Keep the last state that
can be certified, and fall back to it.

## Sums in hot loops are not vectorized by default

Compilers keep the order of a floating-point sum, also under -O3. Householder and Lanczos loops in double precision ran
one addition at a time. An explicit dot product with vector types made the whole eigenvalue step 32 % faster at all sizes.
Do not relax the rules for the whole program if some of its code certifies results with an error analysis.

## A spin barrier needs a counter, not a flag

Several threads waited for a flag while the first one rescaled shared prices. On a busy machine the flag could be set
again before a waiting thread had seen it cleared. That thread was then missing in the count, everybody waited for ever,
and only the time limit ended the run. Under overload 40 of 45 runs stood still, without overload almost none, so no
benchmark had shown it. Let the waiting threads wait for a change of a counter. And run the random tests with several
threads on too few cores as well: that is the cheapest way to find such faults.

## Fuzz the binary that you ship

A change was tested on random graphs as version b and shipped as version d, after "only a small edit". Let the commit
script refuse a binary for whose checksum there is no finished test.

## One measured speed does not describe a dense factorization

A proof was planned from the speed of a Cholesky factorization of 6,000 rows. With 16 threads the speed more than doubles
from 6,000 to 30,000 rows, so the forecast was up to twice too high where it mattered. An old, generous plan had hidden
this. When the plan became careful, the solver chose a part of the graph although all of it would have fitted, and the
bound fell from 101,000 to 61,000. Two measurements, at sizes n and 2n, and the model a n^3 + b n^2 stay within about
12 % for the factorization up to five times the smaller size. Then compare the forecast with the whole step, not only
with the kernel: filling the matrix and the load by other runs added another 7 to 18 %.

## Parallel kernels leave serial parts behind

After the factorization ran on 14 threads, 10 of 35 s went into filling the matrix, scattering sparse columns and a low
rank update, all on one thread. Splitting these by rows brought them to 2.4 s. Each entry kept its order of operations, so
the result could be tested bit for bit against the old code, failing cases included, which the usual random tests were
too small to reach.

## Plan backwards from the deadline, with every step in it

A proof that ends 0.2 s too late is worth nothing. Several were cut off like this, because a loop before the proof always
ran for a fixed share of the time and an estimate of 2 s was in no plan. Subtract all steps between the decision and the
proof, and measure their cost where the same step has already run on a smaller scale. A slightly smaller problem that
always finishes raised the worst of six runs from 4,000 to 209,000 on one graph. On others the median fell by up to 11 %.

## Check changes of a time plan with all thread counts

A new plan was accepted after sweeps with one thread. With 16 threads the same plan made large graphs worse, since the
forecast behind it was wrong there. Changes to the time plan need a sample with many threads before they are accepted.

## Look at the partitions before blaming the bound

With many small or tight blocks a multilevel heuristic often returned weak partitions or none that was valid. A local
search with moves, swaps and random kicks, started from groups of nodes along heavy edges, improved 611 of 830 open
results within 5 s. Part of the gap that had been worked on from the side of the bound was on the other side.

## A better start can slow a solver down

With a good start solution an integer programming solver did not turn the symmetric solution of the relaxation into a
basic one, and its simplex ran out of time. Without a start it was optimal in 15 s. Where the solver is called twice, use
the start in the first call and leave it out in the second.

## Pay the reserve of a numerical proof only once

A rounded proof gives away some of its bound so that it does not fail, here 1.5 times what the estimate asks for. If time
is left after it has succeeded, prove the same state again with 1.1 times. A failure costs nothing, since the first bound
is safe. On social graphs with 100,000 nodes this gave about 1 percent.

## Do not stack experiments on an undecided one

Four versions were built on a candidate before its last sweep had run. Two of them fell, and the other two had to be
rebuilt. Finish every measurement that a decision needs before the next experiment gets the machine.

## Test a rule at the moments at which the solver asks it

A forecast was checked offline at 8 to 25 percent of the time and looked safe. The solver asked it once, after 1 to 3
percent, where it was far too low, and the rule never fired in a sweep. Count how often a rule fires before reading a
neutral result as harmless.

## Selected graphs give an upper bound for a repair

A repair was made for the graphs on which a phase fails. Measured on just these, under the conditions of the sweep, it
gained at most 0.2 percent, so no sweep of the whole set was needed to discard it. Earlier single runs with fewer threads
had promised up to 6 percent.

## A proof at the time limit is a coin with a bias

One proof that ended at the limit was lost in both repeats, although none of the changed code ran there. It looked like
scatter. In 116 runs of each version it succeeded 67 and 41 times: a local search that stops by the clock handed another
start to the next phase. Repeat such cases often and with the cores swapped, and repeat all other proofs near the limit
as well. Those showed no loss (129 against 127 of 132).

## Two bounds on a split of the weights: run the full control first

Weights w = a + b give the bound flows(a) + vectors(b), and moving weight to the method with the longer edges improves
the split. On a dense social network this raised the provable value by 9 percent over the better single bound. With
triangle inequalities, which the solver had already, the vectors alone were better than any split. The control must have
everything that the solver has.

## A relaxation that is still falling looks like a gain

Values of a low-rank relaxation after 20 to 60 s were up to 60 percent above the converged ones on a graph with small
dense clusters. A gain of 14 percent there was none. Compare what can be proven, not the current value.

## A method that takes threads must not judge the one it took them from

When one bound got all threads, the other one ran on a single thread, and its progress was then used to forecast where it
would end. The forecast was far too low, the good method was stopped for good, and the bound fell to less than half.
Either measure before the threads move, or let the starved method go on with all threads afterwards.

## Constraints on pairs that the factorization stores anyway are free

A relaxation with unit vectors on a sparse graph can take new inequalities as edge weights, but each new edge may cost
fill in the certificate. Eliminating the middle node of a path links its two ends, and the dense rest at the end of the
elimination is full. So many pairs without an edge already have a place in the factor. Inequalities on only these pairs
left the cost of a proof unchanged. On random graphs with 100000 nodes and 2 to 16 blocks the bound rose by 2 to 11 %,
on most social graphs by 1 to 5 %. One family with 16 blocks lost 2 to 3 %, since its millions of triangles did not settle in
time. Pairs outside the pattern gave more on small prototypes, but the proof took four times
the work. On graphs with 100 nodes, inequalities over paths of two edges had nearly all of what all triples can give,
those over triangles of the graph little: random graphs have hardly any triangles.

Three rules came from failed versions:

- **Bring in new constraints when the old ones have settled.** At the start the steps are large, and the many new
  multipliers threw the solution off; one bound fell below zero.
- **Bring them in only if there is time for them to settle, too.** Added late, they raised the relaxation by 3 % and
  the loss of the certificate from 0.2 to 10 %.
- **Do not cap a list in the order of the nodes.** The cap cut off the old, useful triangles in favour of new pairs.

## Compare certificates, not bounds

A test that compared the certified bound with the optimum missed a planted error in the matrix of the certificate,
because the relaxation is too far below the optimum for a small error to cross it. The same test found it in 194 cases
as soon as it rebuilt the full matrix and checked that it is positive semidefinite. A sparse elimination can also pass
over an entry for which its plan has no place, without a word. Refuse the proof in that case.

## A phase that prints nothing did not run

On four of ten test graphs a new method showed no gain. There was no line of it in the log at all. The test before its
start compared the number of nodes with the weight limit of a block. With unit weights the two agree, and on graphs
with node weights and few blocks the phase had been switched off since it was written, in a tenth of all test runs.
Count for every phase in how many runs of a sweep it was entered, by class and by kind of weights, before judging it.
A rule that looks harmless can close a method almost completely: another start condition let the new inequalities
run on 2 of 76 graphs of middle size, and the sweep simply read "neutral".

## Compare with everything that is proven, not with one method

A new method took nearly all threads when its estimate was well above the bound of the flows. But that bound was read
half a second after their start, and stronger bounds from two other methods, already proven, were not looked at. On
graphs of middle size 10 of 18 such attempts ended without any proof. Repairing the comparison uncovered a second fault:
the choice between two variants of the flows had only been right because the weaker one was starved at that moment. A
wrong decision can hold another one in place, so test a repaired rule on all classes.

## A rule depends on when its input is read

A test compared the relaxation with three times the bound of the flows, read before a serial search of 10 to 20 s.
Then the flows got their threads back during this search, which is right, and they passed the threshold meanwhile. The
rule itself was unchanged, but it now refused the inequalities on a graph where they had been worth 10 percent of the
bound. After a change of the schedule, look up every later rule that reads a value the schedule changes, and decide for
each whether it wants the old or the new value.

## Look at the runs behind an aggregate that got worse

Three times a sweep over 44 large runs came out worse by up to one point, although about 40 runs were level or
better. Two or three runs carried it, each with a cause of its own in the log: a rule that read its input later, a
start condition that was too strict, and a proof that fails by chance in every version. The first was repaired.
The last one was no fault of the change, but it moves the aggregate by half a point in either direction and hides
smaller effects, so it is worth removing: a failed certificate is now tried again at the same point with four times
the loss, which is much cheaper than further rounds. A small set of the runs that lost is good for checking a repair. It
is no basis for a decision, which needs the full sets again.

## Ask which constraints are missing before adding any

More time hardly helped any more: four times the budget raised the bounds by 1 to 4 % at gaps of 15 to 49 %. So the
relaxation was the limit, not the method. An ablation on graphs with 1000 nodes, where the full relaxation can be
solved, showed what was missing, and it differs by class. Social and community graphs need nonnegative products for
pairs that are far apart (637 without them, 2795 with them, 2815 with everything). Random graphs need triangle
inequalities on pairs at distance three. The ablation took less time than one sweep over the test set.

## A few sets can stand for millions of pairs

Nonnegativity of all pairs of vectors is too much to store on large graphs. But if it holds, then for every set S and
node i in S the weight of S that shares a block with i is at most the weight limit. Take S as all nodes with a
positive product with some node a. If many products outside of S are negative, this constraint is violated, and one
set covers all of them at once.

- 16 sets, chosen greedily by violation among random centres, raised the proven bounds of four real social networks by 3 to 12 %,
  in both of two repeats. They add a term of low rank, so the sparse factorization of the certificate stays as cheap as before.
- They do nothing where the vectors have hardly any negative products, and nothing if the solver has no time to settle.
- On three graphs where they help, the first four sets already lifted the relaxation by 6 to 20 %. On two where they do
  not, the first four brought nothing and the later ones were taken back as well.

## A stronger bound can take time from a better one

The better relaxation made one phase run longer, and on some graphs another method would have won with that time: two
bounds fell by 5 and 10 %. The cure was no time limit but a forecast. Before each further proof, extend the progress of the
rival to the end of the budget with all threads, and stop if it passes the most that this phase can reach. In the
first full sweep the rule acted on 3 of 44 graphs, and all three got a better bound than with the longer phase. The two
losses were gone.

## Force the new path in a fuzz build

A new phase for large graphs passed 420 random graphs without an error, and the logs showed why: none of them had entered
it. A second build, in which all conditions for the phase are replaced by true, entered it in 333 of 450 runs. It
crashed at first, because it also skipped a check that the regular build relies on. So a forced build
needs the preconditions of the phase, and only the rules about whether it is worthwhile may go.

## A generalization can slow down the ordinary case

Sets of any shape need a list of set numbers per node instead of a loop from 0. The results without new sets were identical
to the last digit, and the rounds were 5 % slower on every graph. Only the count of rounds per second in
the logs of runs that never used the feature showed it. A separate loop for the ordinary case got back more than half.

## Contract clusters that pay for their contraction

A cluster that is expensive to cut can be contracted for a lower bound, although an optimal partition may cut it. Round
an optimal partition: each cluster takes the block of one of its nodes, chosen at random. If the edges inside cover the
expected new cut edges and a price for the weight that moves, the bound of the contracted graph holds for the original
one, less a term that the price limits. The condition is that a difference of two Laplacians is positive semidefinite, one
Cholesky factorization per cluster. Three details decided about its use:

- Choose the node in proportion to what its edges have to spare. With equal chances 20 of 40 clusters paid, so 38 did.
- The price bounds the multipliers of the weight constraints. Clusters of 12 nodes could pay enough. Clusters of 1,000
  nodes with 86 % of their edges inside paid a third of what a useful bound needs, and peeling off weak nodes did not
  help: they pay as a whole or not at all.
- On graphs of small dense communities the bounds rose by 4 to 33 %. No real graph of the benchmark shrank to half.

## A planted error must be able to show

The check by enumeration did not find an error that was planted in the penalty term. The term never became
active, since a limit elsewhere kept the multipliers small. With that limit switched off, the same error gave wrong
bounds on 23 graphs. If a planted error stays hidden, find out why before trusting the check.

## Two values are not a trend

A graph gave a bound that was 12 % lower in all four runs of a new version and in one of six runs of older ones, so the new
version was blamed. Its code did not act on that graph. The old version gave the low value in five of seven new runs. The
result had two values, chosen by a close race between two methods early in the run. Compare the logs of a good and a bad
run of the same version first; more runs only tell how often each value comes.

## Every rule that judges progress must know who yields

One bound ran beside another and took threads from it, but one of the two rivals ignored that, so both ran on the same
cores and the proof failed. Letting it yield took three attempts. In the first it also yielded during its short trial and lost
that. In the second it looked stalled while it had one thread, and the rule for stalled methods ended the whole phase.
Trials need all threads, and tests for a standstill must not count time in which the method yielded.

## Pin tests to whole cache groups

Twelve threads pinned to twelve free cores gave results that differed by 15 %. Up to eleven runnable threads shared six
cores and the scheduler did not spread them. The cores were one and a half cache groups; whole groups showed no such effect.
Log the processor time of every run and compare it between repeats: it finds this, and runs that were starved by another
test on the same cores.

## Ablate the constraints on a small instance, then ask what the large one uses

On random graphs with 1,000 nodes the relaxation without triangle constraints was worth 449, with all of them 551, and
with only those on paths of two edges 548. So one simple type carried 97 % of the gain with a third of the constraints. The
solver for large graphs had this type, but took only the pairs that fit into the factorization of the plain graph, a
third of the violated ones, and none at all on mid-size graphs because of a rule about the rival.

What came of it: with all violated pairs, and a new elimination order for them, random graphs with 10,000 nodes went from a
gap of 29.6 to 27.8 %, and community graphs with 100,000 nodes from 27.2 to 24.8 %. At 100,000 nodes on plain random graphs
it does not pay: 2.3 % more in the relaxation for a proof that costs 5.6 times as much. So the rule asks for the price of
the proof first.

## Look for the size at which parallel code starts

Two graphs from the same generator had 99,588 and 100,080 arcs. The first one reached its bound, the second one never did,
whatever was tuned. The parallel rounds of the vector method start at 100,000 arcs. In a parallel round all nodes of a chunk
see the old vectors, and two neighbours that depend mainly on each other then swap their vectors for ever. Chunks of
consecutive node numbers make this common, since neighbours often have close numbers. Dealing the nodes to 64 chunks so that
few neighbours share one cured it: of 47 graphs, 13 were more than 2 % off before and 5 after, at the same time per round.
A repair for pairs that dominate each other cured the twin but not the meshes.
When one of two similar inputs fails, compare their sizes with the thresholds in the code first.

## Small instances can flatter a new inequality

Block inequalities (a row of the relaxation summed over any set of nodes is at most the block size times the distance) raised
the semidefinite value of random graphs with 160 to 240 nodes by 5 to 8 % for 16 blocks. Two controls ended that idea. The
full solver was already as good on the same small graphs, and at 10,000 nodes with the same block size the relaxation was
34 to 58 % below the flow bound that the solver has anyway. Before building an inequality into a method, check at real size
that this method is the one that gives the bound there.

## Prices that creep need momentum, not another family of constraints

Triangles at distance three looked worthless at 10,000 nodes, although they gave 6 to 10 % on small graphs. The prices of the
triangles were far from converged: the step had been tuned for large graphs with few rounds. With momentum 0.9 on the prices
the relaxation reached after 10 s what it had not reached after 40 s on random and community graphs. Measure the value
over time before judging a family of constraints by it.

Two corrections from the test inside the solver. First, the value during the price steps is partly transient, since the
vectors lag behind the prices. Freeze the prices, let the vectors settle and compare then: 4,355 became 4,289, and only the
second value can be proven. The gain of momentum survived this (provable 12,370 to 13,120 after 40 s on a random graph with
10,000 nodes). Second, constant momentum multiplies the step by ten from the first round on, and a large graph with few
rounds lost 13 % of its bound. Averaging the violations over the last 1 to 10 rounds, with a weight of 30 / round for the
new one but at least 0.1, keeps the effective step constant. That gave 4 % on 13 mid-size graphs, up to 18 % on matrices, and
no graph lost more than 1 %.

## Plant errors of several sizes

An enumeration check on small graphs passed the new code, and also a version that forgot 30 or 60 % of a price. Only when all
of it was missing did wrong bounds appear. On small graphs the relaxation has so much slack that it hides moderate errors.
Plant several errors of different size and kind, and state what the check can see. Here it backs up a written argument for
each term, and does not replace one.

## Benchmark the thread counts in between

All sweeps ran with 1 and 16 threads. The first ones with 4 and 8 showed bounds up to 29 % lower than with 16 on some graphs,
and partitions with 4 threads that were no better than with one (mean excess over the best known cut 0.89 % with 1 thread,
0.87 % with 4, 0.13 % with 8). The causes were limits that had been tuned at the two ends: a method that was tried only if
one of its rounds fits into 6 % of the time, a search in its own process that starts from 8 threads on, and fixed factors
between two methods whose speeds change with the threads in different ways. To find such limits, tabulate the result of
every instance over 1, 4, 8 and 16 threads and look at two things: jumps far above the ratio of the threads, and any instance
that gets worse with more threads. A fixed set of 28 runs with 4 and 8 threads takes 12 minutes and is now part of every commit.

## A trial has to count what the choice is about

A short trial chose between two ways to grow trees by their price per tree. Both cost the same within half a percent, but one
took 1.7 times as long. The choice was a draw, and the same program gave a bound of 149,000 or 174,000 on one graph. With the
time in the rule all runs gave 174,000 to 175,000. Sixty-four samples instead of four changed nothing: the rule was wrong,
not the sample too small. Log the numbers a trial decided on, otherwise this looks like noise.

## A forecast must not pass a known limit

A linear forecast of a lower bound predicted 405,000 where a solution of 400,286 was known, and the wrong method won. Let
the expected gain g fade towards the limit L: v + g / (1 + g / (L - v)). The replay of 478 logged decisions scored the rule
before any new run. It also exposed a first version that shrank the value already reached, not only the gain.

## Improve a part of the solution

With 16 blocks and more, the strong heuristic on four blocks that share many cut edges improves a partition faster than a
step for all blocks (gap with 9 to 64 blocks 28.7 to 27.9 % on large graphs, two repeats). With 8 blocks the group is half the
graph, takes the time of a full step and made one cut 2.7 % worse. The rule should follow the share of the graph in a group.

## A better input can hide a better start

A new phase handed a better partition (54 instead of 56) to a local search that goes on from the best partition known. The
search got stuck at 48; from its own start it had reached 43. If a search has several possible starts, go on from the best
given one and from its own best one, and split the time. A sweep over many graphs found this, the 20 graphs used during
development did not.

## Warm lengths help one kind of flow and harm the other

Two methods compute a lower bound from flows that are steered by edge lengths. Starting the lengths from the cut of the best
partition is valid in both, since the bound is computed from the loads alone. Where lengths rise and fall with the load, the
gain after 60 s was 5 to 21 % on four real graphs and a loss of 3 to 6 % on two (one or two repeats). Where lengths only grow
(multiplicative weights), a factor of 10 on the cut edges cost 15 to 27 % on all five graphs: a wrong start is never taken
back. After 150 s little of the gain is left, so this is a gain of time, not of the final value.

## Continue a round, do not start it again

An iterative bound was called several times for short trials. Each call shuffled the nodes with the same seed and began at the
first one, so the trials worked through the same nodes again. Keep the order and the position between calls, and log the share
of the round that is done; the value alone looked like slow convergence.

## Two methods side by side need a forecast, not the present value

A second bound beside the first took most of the threads whenever it was 1.5 times ahead. The first one starts slowly and
climbs long, so it was starved exactly where it would have won. On one graph it reached 21,380 of 21,775 alone, and the
combined solver 18,170.

## Test the halves of a change separately

A change with two parts gained on most graphs and lost 4 % on one. The parts alone showed that one of them brought all the
gain and the other could go. The loss was present with either part, so the first guess about its cause was wrong as well.

## Count proofs on free cores

With 20 solves of 16 threads each on 8 cores, a new version proved 85 instead of 88 of 150 small instances. With 16 free cores
per solve both proved all 150, but the new version took 16 % longer, which the overloaded test had not shown. Compare proofs
and the time to the proof on free cores, and use the overloaded runs only to look for wrong answers.

## What one early look at two methods can and cannot predict

Two flow bounds share the threads, and only one should run to the end. In about 90 logged runs of both on 43 graphs, the winner
after 75 s often trailed for a long time, and no single early quantity (value, slope, share of the round done) told the winner reliably. Two
looks did better: at 1.5 s drop the second method only if it is far behind, at 9 s compare forecasts. In a test that leaves out
one graph at a time this gives up 1.3 % of the better value on average, against 1.8 % for always taking the first method and
12 % for always taking the second. So the gain of a good rule over the best fixed choice is small, and a trial that costs a
few percent of the time can eat it up.

Correction: the test program behind these numbers ran the first method with much smaller steps than the solver does, and with
those it is clearly weaker (58 instead of 81 % of the best cut on one graph). The percentages describe the test program. They
do not show that the rule is right for the solver, only sweeps with the solver itself can.

## A test program must call a method as the solver does

Profiles, comparisons and thresholds came from a small program around the same code, with other step sizes in one call. Nobody
noticed for hours, since every number looked plausible. Before using such a program, run it on two or three graphs for which the
log of the solver has the same quantity after the same time, and expect the same value. Limits that are checked on their own,
such as the cost of a feasible fractional cut, stay valid.

## A trial has side effects on everything that runs beside it

- Let the work of the loser count. A trial in turns inside the main run loses less than one before it.
- Skip it where the whole solve is short. With 4 threads, 150 small graphs took 793 s instead of 425 s with the trial.
- Something else may wait for its result. A third method was compared with a value that had grown during the trial, got only a
  quarter of the threads and lost 9 % on one graph. Comparing with the value from the start of the trial brought that back.
- End it at whole rounds. A flat stretch in the middle of a round says nothing about the next round.

## Alternate the versions when two sweeps disagree with two

A change that acts only after the bounds seemed to cost a bound in both of its sweeps, while the old version kept it in both.
Six alternating repeats of that one graph showed the old version losing it three times and the new one never. Two against two
is split like this by chance too often to blame the change, or to clear it.

## Improve from every search, not only from the best one

The best partition of several long searches is not always the one that a last improvement brings furthest. Starting it from the
end of each search lowered the cuts by 0.05 to 0.09 % on large graphs, and no graph got worse by more than 0.2 %. Small, but
free when threads are idle at the end.

## Longer limits are a test of the rules for time

Compare every run with itself at a shorter limit. Bounds that get worse with more time cannot be scatter of the instance set,
and each one points to a rule. Here a relaxation was compared with a competing bound before its strongest constraints had been
added. With a long limit that comparison came earlier in the life of the relaxation, so one bound fell by 23 % between two and
five minutes. Two repairs were enough: add all constraint families once before the first judgement, and give a family that has
just come in the rounds that it needs to settle.

## Forecasts of a competitor were wrong wherever they decided

A rule ended one method because a forecast said that the other would pass it. In 925 logged runs the forecast alone decided nine
times, and was wrong each time. Comparing with what the competitor has already proven is simpler and lost nothing. A second
forecast of the same kind was right in 18 of 55 cases, and still removing it cost 5 % on one graph. So count how often a forecast
decides and how often it is right, and then test the removal of each one alone.

## An estimated loss is no price

A state of a dual method can be proven after paying a loss, which is estimated beforehand. Taking the state with the largest value
after the estimated loss looks better than taking the one with the smallest loss, and was 12 % worse on one family of graphs. The
estimate was often far too low for states that were not settled, so the rule preferred exactly those. If an estimate errs to one
side, prefer the choice that depends on it least.

## Two changes on one path cannot be judged while one of them is wrong

A limit on the number of new constraints looked like a loss, and a new order for the factorization like a gain of 7 %. Both were
measured on top of the wrong choice above. After its repair the limit was a gain of up to 10 %, and the gain of the new order was
gone, since it had only softened the damage. When a base is repaired, repeat the open and the discarded tests that touch the same path.

## Work after the last look is lost

A bound was computed every 50 steps, and the phase ended by the clock. A binary that was 3 % slower for no visible reason missed one
look and lost 3 to 27 % on some graphs, in every repeat, which looked like an effect of an unrelated change. Three remedies: compute
the bound once more at the end if there is time, store each certified value at once instead of at the end of the phase, and let a rule
that compares time with the number of looks decide only right after a look. On the 56 runs that were affected the first two brought
0.4 % on average, at most 7 %, with no loss above 0.2 %.

## Say which mean it is

A helper script printed geometric means under a header that said medians, and the wrong label went into notes and reports. For
runs with two states the two differ in sign: -6.2 % and +0.3 % for the same 16 repeats. Print both, with the sorted values.

## Many small blocks: prices from every small connected set

Where a block holds only a few nodes, a lower bound can be had without a linear program. Give node v a price p(v) so that every
connected set S of weight at most U satisfies p(S) <= c(S), half the weight of the edges that leave S. Each block then costs at least
its prices, so the sum over all nodes bounds the cut. Sets that are not connected are sums of connected ones, and conditions on the
number or least weight of blocks only remove partitions, so neither needs a check.

What made it work on 100,000 nodes with 3 to 8 nodes per block:

- Start from the known partition: half of the cut edges of each node. From zero, the first rounds are the slowest ones.
- Raise the prices with a smoothed step over the sets that are nearly tight, and list those again from time to time. A schedule tied
  to the number of rounds left long runs half way; let the smoothing fall with the time, but by a bounded factor per round.
- The bound comes from a last pass over all sets that does not use the list. Every violated set lowers the prices of its nodes, and
  prices that only fall can be repaired by several threads at once. If the pass does not finish, there is no bound.
- Decline by an estimated count of sets from a random sample. The first nodes of the order are a biased sample.

On 59 runs with 16 threads the mean gap fell from 8.55 to 8.04 %, on the best one the bound rose by 35 %. It brought no new proofs.
On graphs up to 20,000 nodes it is best before the linear program over blocks, not instead of it.

## Before a phase is removed, count its solutions as well as its bounds

One phase had raised the bound in none of 103 runs on large graphs and took 450 s in all, so it was removed there. The next sweep lost
a proof: on a family of trees that phase had been the one that found the optimal partition. The count was right and answered only half
of the question. A phase of an exact solver can close a gap from both sides.

## Test the script of a check with a run that must fail

A sweep of small regression runs ended after a second with its end marker in place. The list had two columns where the script read the
third and fourth, so no run had started. Done markers show that a script ended, not that it measured something: count the results.
The repeated check then found a lost proof that no other sweep had shown.

## Exact pricing by dynamic programming where the width is small

Column generation over whole blocks has a tight relaxation, but its bound needs a certificate that no better block exists. On graphs of
small width that certificate is cheap: eliminate the nodes in order of least degree and keep, for each choice of the neighbours and each
weight, the cheapest partial block. The value is a minimum over all blocks, connected or not, so any node prices give a valid bound.

- Count the structure before building a method for it: 75 of 826 open runs had width at most 10, which was the ceiling to expect.
- A proximal bundle method finds the prices. A general solver for its quadratic master took over a second per round; steps between two
  columns from the last solution took a few milliseconds.
- Several runs had the right bound and no proof, because the partition was missing. Fix the blocks with the largest multipliers, price the
  rest again, and fill up greedily.
- The bound is flat first and rises steeply later. A stop by early progress lost useful runs already at 15 % of the time.
- The work is known after the elimination, so the method enters by estimated work, not by a class of graphs. When it declines it must
  leave no trace in the state of the solver.

One thread, 60 s, 1149 runs: 289 to 301 proofs, shared proofs in about 0.88 of the time.

## Repeats at one setting do not separate an effect from a tipping point

One run lost 6 % of its bound in every repeat of a new version. A copied variable looked like the cause, was repaired, and the loss stayed.
With the time limit shifted by a few percent, the old version lost the same 6 %. A rule that looked once per time slice tipped between two
states, and the new version had only moved the time a little. Shift the limit slightly before naming a cause.

## Count how far the partitions are from the best ones before improving the search

Three searches with five to ten times the time showed that 271 of 492 partitions of open runs were more than 1 % too high. Reading the
same logs at equal time said where to search: new starts needed 100 s to catch up, going on from the best partition paid from the start.

## Search at the best partition, and keep a little time for the last search

Simulated annealing on boundary nodes, for as long as the swap searches before it, lowered the cuts of open runs by 0.47 and 0.24 % on two
sets with one thread, and no proof was lost. Two details mattered.

- 74 of 814 open runs had ended before their last improvement of the partition. Keeping 1 % of the limit for it was enough. With 3 % the
  lower bounds of large graphs lost 0.3 % and the cuts gained nothing.
- One proof became rarer: a bound phase closed that graph only from one particular start. When a proof depends on the partition found first,
  every better search moves it. Repair the bound phase, not the search.

## Watch the machine during the whole sweep

A sweep showed bounds up to 93 % lower on large graphs that never enter the changed code. Other jobs without core limits had used the
hardware threads next to the measured ones. A check at the start would have missed them, because they came and went.

- Log every foreign process above one core, every few seconds, for as long as the sweep runs.
- First look at the runs that cannot be touched by the change. If they moved, the sweep says nothing about the change.
- Some bounds have two levels and the load decides between them. Interleave the versions in one sweep instead of comparing with an old one.

## A planted error that is not found needs a reason

Of eleven planted errors in a branching procedure, enumeration of small graphs missed four at first. Two were harmless by construction, one
appeared on deeper trees. The last one, rules of a finished case left active, cannot show on graphs that need only a few cases. It was
checked as a property instead: before every case no rule may be active. On real graphs this held for the real code and failed at once
for the planted error.

## Prove a large semidefinite bound with random vectors instead of a factorization

A dual bound of a semidefinite relaxation is valid only if a large sparse matrix is positive semidefinite. A Cholesky
factorization proves this, but it fills in on large graphs without small separators. If an error probability is allowed, products
with the matrix are enough:

- Scale the matrix A so that its diagonal is about 1 and take a safe upper bound R of its norm. A Chebyshev polynomial of
  1 - 2A/R stays within [-1, 1] on the eigenvalues in [0, R] and grows exponentially below 0.
- Apply it to a block of 8 independent Gaussian vectors. If A had an eigenvalue below -e, the block would have to grow beyond a
  computable norm, except with the probability that all 8 vectors are almost orthogonal to its eigenvector. For
  an error probability delta the part of the block along the eigenvector can be as short as about delta with one vector, but only
  as short as about the eighth root of delta with 8 (chi-square distribution). So 1e-15 costs only a somewhat higher degree. Shift the dual solution by the proven e and the bound is safe.
- Rounding belongs into the inequality. Bound the error of each step of the recurrence from the measured norms, and carry it to
  the end with the polynomials of the second kind. In our runs with a degree of 400 to 700 this term was 0.01 to 0.03.
- Draw the numbers after the matrix is fixed. Every further matrix that is tested needs new numbers and its own share of the
  probability, also if it is only a repaired version of the first one. Print the number of tests, the total probability and the seed.
- Keep strict and probabilistic bounds apart in the output and in all tables. Otherwise a loss of the strict bound hides behind
  the gain of the other one.

With one thread and 60 s the mean gap fell from 47.3 to 39.8 % on 56 large or dense graphs that had not been used before, and the
better of both bounds was more than 5 % better in 17 of them. With 16 threads there was no gain, the strict methods were as good.

## Entering a second phase was harder than the phase itself

The first forecasts of the new phase cost meshes half of their strict bound. What worked in the end:

- Start it from the vectors of the attempt before, also if that attempt was given up. Throwing them away put one graph on an edge
  between 60,000 and 900.
- Leave after a few rounds if even the value without its error term is below the forecast of the other method.
- At a later look extrapolate both the value and the error term to the end of the phase. The present sum of the two rejects
  runs whose error term still falls quickly.

## A confirmation set is used up by the first hint taken from it

The reason for the last rule was found in logs of the confirmation set. From then on it was no confirmation any more. A new set of
56 runs, with list and checksum written down before the first run, took a few minutes and answered the question.

## Record the state at the start before comparing two builds

One proof succeeded in 19 of 32 repeats with one build and in 2 of 32 with the other, although the changed code was never reached.
A test with a fixed number of steps still gave different results and seemed to exclude the clock. Checksums showed that the
search before it, also limited by time, had handed over different starts. From the same start and with the same number of steps
both builds agreed.

## A bundle method can take itself for converged

A proximal bundle method for the prices of a Dantzig-Wolfe master stopped when the value of its cutting-plane model came within a
small tolerance of the best bound. The prices of the next step are centre + residual / weight, and the inner quadratic program is
solved only approximately. With a tiny weight the small error of the residual moves the prices far, the model value falls below the
bound, and the test holds although nothing has converged.

- An exact model value never lies below the bound. If it does, take shorter steps instead of stopping.
- Stop on the aggregate: the combination of columns behind the step must cost hardly more than the bound and must cover every
  row up to a small residual. Its cost is also the value the bound is heading for, so it shows when the next integer is out of reach.
- Without that last rule the repaired method ran until its time was over, because the bound stalled a few hundredths below an integer.
- The hint was that repeats of one instance ended with different bounds, although the optimum of the prices is unique. The bounds
  were all valid, so no correctness check could find it. Compare numbers that have to be unique across repeats.
- The first test "without the early stop" used the same faulty comparison and looked like a confirmation that all was well.

On graphs with small separators the bound rose for example from 548 to 560 with a best cut of 567.

## When the bound stands, choose the solution from all exact columns

Often the bound rounds up to the optimum and only a solution is missing. Keep every column seen, those of each pricing round and
those of each heuristic solution, and let a small set partitioning program with a cutoff pick the solution. One with 1,157
columns took 0.05 s and found the optimum in 8 of 8 repeats, where random changes of the prices found it in 2 of 8. More time for the random search had
not helped.

An earlier experiment had fed such a pool with more columns of a heuristic pricing and gained nothing. The exact columns
make the difference, or so it seems; the two were not compared side by side.

## Test discarded ideas again after a fault is found below them

Branching in the same method had been discarded because most instances stayed on a plateau. Its nodes used the faulty stop as well.
Note in the ledger which component a verdict depends on, so that a later repair points to the verdicts it calls into question.

## A step weight that only grows brings a search tree to a standstill

Each case of a branching started a bundle method with the step weight that the main loop had ended with, which was large. Every step
without a gain made it larger still, up to 1e9, and the prices stood still although the fractional solution missed its rows by far.
No bound was wrong, since any prices are valid, so no correctness check could find it; the cases just used up their time.

- Tell the two kinds of a step without gain apart. If the value fell by much of what the model had promised, the step was too long.
  If next to nothing changed while the rows are still missed, it was too short, and the weight has to shrink.
- The same rule made the main loop slower. There the weight starts small, and the old rule was right.
- Give a case a limit on steps without a gain, and split it again instead.

## Cases that are left over belong to the next phase

Moving the strongest bound to the front gave more proofs in total, 198 to 230 of 360, but three instances lost proofs in 12 repeats
each. Its branching ended with the early share of the time, and the late phase began again from nothing. Keeping the open cases
with their prices repaired one of the three; the other two needed the repair of the step weight above.

- A total can hide losses that come back on the same instance every time. Repeat each lost instance before believing a sum.
- If cuts are added to such a search, store them with the open cases. The prices of a case belong to the rows they were made for.

## Random numberings are better samples than repeats

With one thread and a fixed seed, repeats of a run follow nearly the same path, so 12 repeats can be one sample. Renumbering the
nodes gives independent runs of the same problem with the same optimum. Two sweeps with 62 proofs each had made a version look
stable; two more gave 69 and 68. Compare versions only within one sweep.

With several threads the repeats do differ, but a run with two states needs many of them. Six repeats per version showed a
difference with p about 0.015 on an instance where both versions ran the same steps. In 28 repeats each it was gone (p = 0.70).
When a difference has no mechanism, more repeats come before an explanation.

## A discard is only as good as the code below it

Cuts on three rows had been discarded as scatter in several sweeps. After the repair of the step weight the same cuts gave
131 to 144 proofs of 240, and one instance went from 1 to 13 proofs of 24. The cases they are used in had been standing still.

## Plant errors in the direction that can do harm

Three errors planted in the code that resumes a case were not found. None of them could be: any rows and any prices of the right
sign give a valid bound, so those errors only made it weaker. Errors that charge a price twice, or raise a stored bound, were
found at once. Decide for each planted error whether it can push the bound too high before counting it as a test.

## Use the number of blocks as a row of its own

For small blocks the partition can be relaxed to a cover of the nodes by connected parts that each fit into a block. This loses the
number of blocks: k non-empty blocks have at least k connected parts, and where k blocks may weigh clearly more than the graph, the
relaxation likes to use fewer and heavier ones. One row "at least k parts" with a price q gives the bound p(V) + k q.

- The price q moves together with the prices of the nodes. A Newton step on q that shifts the prices of the nodes so that the bound
  stays as it is costs almost nothing in a smooth method.
- On 240 renumbered runs the shifted geometric mean of the gap fell from 7.19 to 6.64 %. Without a proof, though: a better
  relaxation alone did not close a single run there.

## Cuts on three nodes, priced inside the enumeration

At most one block holds two or more of any three nodes. In the relaxation over connected parts these cuts closed most of the gap
on some sparse graphs: 1381.4 to 1400.75 with a best cut of 1401, with about 2,700 cuts. Elsewhere they did nothing.

- If the parts are priced by enumeration, a price on a triple is easy to honour: count for each triple how many of its nodes the
  set holds, and charge once when the count becomes two. A set never pays less with more nodes, so the bounds of the search hold.
- After that, list all parts whose reduced cost is at most t minus the bound. Every partition of cost t is made of these. An integer
  program over the list gives the partition or refutes t.
- With more than some 15,000 columns an interior point method without crossover kept the master problem usable. Any dual values are
  good enough, because the pricing step repairs them.
- On the 240 runs, 20 were proven, none before. They come from two graphs, each proven in all ten numberings.

## Know which relaxations the finished one dominates

A relaxation over whole blocks satisfies every condition that holds for each block alone or for each triple of nodes. Once its prices
have settled, flow, matrix and edge models cannot give a better bound at their root. Giving their time to the exact choice of the
parts turned a lost proof (0 of 24 repeats) into a sure one (24 of 24, and 13 of 24 before the change).

- The loss had looked like scatter in one sweep: one run among 694. Repeat each lost run before calling it scatter.
- Check first that the prices have settled, by comparing the proven bound with the value of the master problem.

## Exact pricing by states along a node order did not pay

Tables with one state for the chosen nodes in the frontier, their components and the weight price all connected sets in one pass.
On triangulated meshes with 1,000 nodes and blocks of 8 to 16 no pass ended within three million states, and on a geometric graph a pass took
20 s where the search from each node took 0.7 s. Parts that become connected only later make too many states. On a graph with
a small frontier the same tables took 0.03 s and confirmed the value of the other method independently.

## Plant one error for each check, and add the check that is missing

An enumeration of small graphs found six of seven planted errors. The seventh, a price left out of one search, never changed a final
answer there. Checking the prices directly on every connected set of random graphs found it at once. The usual fuzz graphs never
reached the new step at all, so a build that forces it was compared with the old version as well.
