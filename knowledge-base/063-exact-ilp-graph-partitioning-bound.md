# Proving optimality in exact ILP graph partitioning: attack the bound, not the search

This is a condensed version. The full session log (about 3,600 lines, with superseded claims and
their corrections) is this file at tag `v1.18`.

## Problem

Exact k-way balanced graph partitioning, starting from KaHIP's `ilp_exact`: an assignment ILP solved
by Gurobi, with binary `x_iq` (node i in block q), cut variables `e_uv >= x_uq - x_vq`, one weight
limit U per block, and `sum_q x_iq = 1`.

Metric: shifted geometric mean (shift 1) of the final gap `(obj - bound) / obj` under a time limit,
one thread per solve, plus the number of instances proven optimal. The stock formulation could not
prove a 36-node grid at k = 8 within 300 s.

## Results

| set | before | after |
|---|---|---|
| synthetic, 36 runs, n <= 400, 60 s | gap 64.93 % | 21.73 % (80 experiments) |
| real-world, 42 runs, n <= 4096, 300 s | gap 34.49 % | 17.43 %, 7 proven (170 experiments) |
| broad development set, 433 runs, 60 s | 80 proven, 31.7 % | 93 to 96 proven, about 12 % |
| held out, 339 runs, first evaluation | 46 proven, 38.1 % | 46 proven, 16.5 % |
| held out, second evaluation, three repeats | 38, 38, 37 proven, 16.3 % | 43, 42, 43 proven, 12.6 % |

"Before" in the last row is the solver after the first evaluation; its counts leave out 8 runs
correctly shown to be infeasible, which the two rows above it include.

## What Worked

### 1. Find out which half of the gap is open

Measure incumbent and bound separately. Here the incumbent was optimal within seconds on small grids
and the bound was hopeless: `x_iq = 1/k` satisfies every row with nothing cut, so **the LP relaxation
of the assignment model is worth exactly 0 on every instance**. Cuts, presolve and solver focus had
nothing to work on (`MIPFocus=3` cost 23.8 %). Later the incumbent became the open half, so repeat
the check.

If a pipeline seeds a known bound into the model as a row, measure the relaxation without that row.
The pairwise model showed 251 at the root and was worth 38.25.

### 2. Repair the assignment model

- **Symmetry breaking** with packing-orbitope rows, written with prefix sums (O(nk) nonzeros): -8.0 %.
- **Warm start** from a multilevel heuristic, relabelled into the canonical representative; any other
  labelling is infeasible for the orbitope: -8.1 %.
- **Static branch priority** by node degree: -2.2 %. Strong branching lost 4.0 %.
- Count each undirected edge once. The coefficient 0.5 from counting both directions keeps the solver
  from rounding fractional bounds up.

### 3. Change the variables, not the rows

- **Pairwise model** (`y_uv = 1` if u and v share a block): no block symmetry. It is better on dense
  graphs and at large k. It costs about 0.8 GB per million pairs, so it ends at a few thousand nodes.
- **Dantzig-Wolfe** (a variable is a whole block): by far the strongest relaxation on small graphs,
  but not tight in general. One 112-node instance certifies 238.774 with a best known cut of 247.
- For column generation:
  - Price greedily from every node, use the exact pricer to certify. The pricing problem has to be
    *bounded*, not solved.
  - Covering rows (`>= 1`) instead of equality bound the dual space: -5.5 % overall. They help above
    about 150 nodes and hurt below, so dispatch on size.
  - A bound or certificate must use the true duals of the master. Modified duals may only suggest
    columns.
  - The bound is `z + k * min(0, rc_min)`, so a cheap pricing bound is useless unless it is within
    `z / k` of the optimum. Do this division before building one; five experiments died on it.
  - A certificate holds for the present rows only. Capacity cuts, "the blocks that meet S number at
    least ceil(|S| / U)", lifted one certified master from 276.0 to 287.6 and led to its proof at 291.
    They stay valid with covering rows; subset-row cuts do not.
- **Closing step.** With a certified value z and incumbent UB, a better solution uses only columns of
  reduced cost at most `UB - 1 - z`. First improve UB over an incomplete pool, which shrinks the
  window (from over 100,000 columns to 753 on one instance). Then enumerate the window completely and
  solve over it: infeasible means UB is optimal. Claim this only if the enumeration was complete, and
  reserve time for the second pass.

### 4. Bounds for graphs where no integer program finishes

- **Flow bound, any k and any weights.** Send `y w(u)` from v to every u in a set S. Nodes of weight at
  least `w(S) - U` lie outside the block of v, so the cut carries `y (w(S) - U)`. Pack such trees with
  multiplicative weights. For the gap this did more than any change to the integer programs.
  - Do not divide by the worst overload. Every scale s gives `cut >= sV - sum max(0, s u(e) - c(e))`.
    Mean gap on 48 large runs: 37.0 to 33.8 %.
  - Many threads act like one large step. Reduce the step when (step x largest load) / ln m grows;
    reducing it from the start hurts the largest graphs.
  - On graphs with hubs the first-order method was the weak part, not the relaxation (291 against an
    exact 368). Solve the relaxation exactly on a small case before looking for a stronger one.
- **Contraction with unused capacity.** With flow bound B, loads l and known cut C: if the minimum cut
  between u and v in `c - l` exceeds `C - 1 - B`, they share a block in every better partition. One
  graph went from 100,000 to about 100 nodes. It does nothing for dense graphs and hubs.
- **Unit vectors (semidefinite) with one balance condition per node**, proven by a sparse
  factorisation: 16,000 to 85,000 on a social network with 28,000 nodes (best cut 137,000).
  - Triangle inequalities can be written as changed edge weights, so the proof costs the same. Social
    networks gained 8 to 20 %.
  - Inequalities on pairs that the factorisation fills in anyway are free: 2 to 11 % on random graphs.
  - Ask by ablation on 1,000 nodes which constraints are missing. It differs by graph class.
- **Eigenvalue bound (perturbed Donath-Hoffman).** Useful where the pricing floor is near 0. Compute
  all eigenvalues: single-vector Lanczos cannot see multiplicities and gave invalid bounds.
- **Small cuts: let the effort follow the cut.** Branch and bound after Delling, Goldberg, Razenshteyn
  and Werneck proved a bisection of 16 on a road network with 114,599 nodes in 7 s.
- **Least block boundary phi:** `cut >= k phi / 2`. Proves finan512 (74,752 nodes) at k = 4 and 8.

### 5. Special cases with their own structure

- **Blocks of at most two nodes, unit weights:** `OPT = m - min(nu(G), n - k)` by maximum matching. A
  random graph with 100,000 nodes took 0.061 s.
- **Blocks of 3 to 5 nodes:** a packing of connected pieces plus a few linear rows. At 300 s it proved
  networks of up to 1,589 nodes. Graphs with hubs have too many pieces.
- **Square lattices:** s cells hold at most `2s - ceil(2 sqrt(s))` edges, which gives a bound that does
  not decay with the block size. A grid of 99,856 nodes at k = 4 took 0.03 s.
- **Trees and forests:** cut a depth-first order into blocks, then split pairs of blocks again with a
  dynamic program. Distance to the best known cut: 3.9 to 0.1 %.

The general bounds in this session all decayed as blocks grew. Read such a decay as a map: it shows
where proofs are possible, and the extreme case may be a different, easier problem.

### 6. The primal side

- Where the best of several attempts is kept, different *configurations* helped and more seeds did not.
- Put the consumer's acceptance test inside the producer's comparison. The warm start chose the lowest
  cut and only then found it infeasible for the model; fixing this was worth 7.9 %.
- When one source stalls, add a different one. Solving the master as an integer program over its own
  columns gave 253 where 48 heuristic runs stopped at 259.
- Hand the best solution on between phases. 28 % of the runs started a phase from a worse one.
- Compare cuts with an independent strong heuristic. It was 2.3 % better on average and up to 17 % on
  the largest graphs, which the solver's own runs had not shown.

## What Didn't Work

- **BFS order for the canonical representative (+33.9 %):** BFS layers cut across good blocks.
- **Ball inequalities** (a connected set heavier than U contains a cut edge): valid, but one per node
  halved the node throughput (+5.0 %); a disjoint packing also lost (+1.9 %).
- **`cut >= k - c` as a row:** -0.58 % on small graphs, +2.04 % on large ones.
- **A valid row in a time-limited subproblem** can worsen the result: a degeneracy row in pricing helped
  15 of 42 runs and cost a proof, because it changed which columns were generated.
- **Tuning the pricing loop** (dual boxes, purging columns, larger batches, shuffled seeds, solver focus
  on the bound): every variant lost.
- **Half of a technique:** dual smoothing without misprice detection was clearly worse on three
  instances. With it the floor rose, but the columns assembled into worse partitions.
- **A hand-written exact pricer** agreed with Gurobi on every call it finished and was far slower.
- **Restricting the pairwise model to nearby pairs:** valid, but worth 0 as soon as a block is larger
  than a neighbourhood. Compare the two sizes before implementing.
- **Longer cycle inequalities on meshes:** almost none violated.

## Lessons for Similar Sessions

**Soundness**
- Wrong bounds look like progress. After every sweep, compare every bound with the best cut ever found.
  This found invalid eigenvalue bounds that a gate of 14 known optima had passed.
- Test each new solve path against enumeration on thousands of tiny graphs, with odd shapes and weights.
  One packing model looked plausible and made 36 false claims on 288 graphs.
- A gate says nothing about code it does not reach. Build a variant that forces the new path, print a
  line when it is entered, and count those lines.
- Plant an error and see the test fail. If it stays hidden, find out why.
- A parallel search must prove that it searched everything: count created and finished tasks, and check
  that the leaf weights 2^-depth add up to one.
- Fuzz the binary that you ship, also with more threads than cores.

**Measurement**
- Measure the noise first, per instance, in separate batches. Repetitions started together agree with
  each other and hide it. Here the aggregate moved by about 1 % with no change at all.
- Prefer a count of proofs to an average of gaps. Look at which instances moved, and whether the change
  can reach them at all.
- Use two instance sizes, and hold out whole graph families. The first held-out result had the better
  gap but no more proofs.
- A value from a run that hit its limit is not a measurement: a 0 may be a variable nobody wrote.
- Identical results to the last digit mean that the change did not run.
- Give each process its own core. Load alone cost 3 of 90 proofs.

**Pipelines under a time limit**
- Record which phase produced the reported bound. Improving another phase changes nothing.
- Check from outside that the phases add up to the limit. A phase inserted later overran it by up to
  145 s of 300 s, unnoticed for four experiments.
- Plan backwards from the deadline, with every step in it. A proof that ends 0.2 s late is worth nothing.
- A forecast of one method must not stop a proof in another that is nearly done.
- Re-test old rejections when a component is replaced. `MIPFocus` lost on the first model and won on
  the next.
- Once several independent knobs each give a trade instead of a gain, stop tuning them.

## Environment

C++, Gurobi 12.0.3, 128 cores, 755 GB RAM. Graphs: grids, random geometric, Erdos-Renyi,
Barabasi-Albert, meshes, road, social, web and circuit networks, from 62 to over a million nodes.
