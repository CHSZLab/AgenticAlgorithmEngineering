# Speeding up a parallel MWIS local search with bit-identical output

## Problem

Make CHILS (Concurrent Hybrid Iterated Local Search for maximum weight independent set, C + OpenMP) faster
in its fixed-iteration mode, where the number of rounds and local search iterations is fixed and the
output must stay byte-identical (same weight and same solution file per seed). The work is 16 concurrent
iterated local searches (perturb, greedy repair with a shuffled queue, 2-1 swaps, alternating augmenting
paths), each on the full graph and on a "D-core" subgraph, one search per thread at 16 threads.
Result after 30 experiments: 2.15x geometric mean (dense inputs 3.2-3.3x, sparse 1.5-1.8x), identical output.
Inputs: conflict graphs from vehicle routing, 10k to 164k vertices, average degree 20 to 525
(up to 86 M directed edges). Metric: geometric mean speedup of the search time over 5 instances,
3 seeds each, plus a check at 4 threads.

## What Worked

1. **Pack all per-vertex search state into one record.** The search kept `tabu`, `independent_set`,
   `adjacent_weight`, `tightness`, `in_queue` and an aap `mask` in separate arrays, and greedy repair
   touched five of them for every random queued vertex (each a cache miss: neighbor id gaps were
   mostly 16 to 4096). One 16-byte record per vertex made every vertex check one miss: 2.4-2.5x on the
   dense graphs, 1.1-1.2x on the sparse ones. Storing `adjacent_weight - W[u]` ("slack", free if < 0)
   instead of `adjacent_weight` also removes the load of `W[u]` from the hot check.
2. **Halve the record when it provably fits, with a fallback.** An 8-byte record (int32 slack, uint16
   tightness, uint8 tabu, flag bits) is exact if `|W[u]| + sum |W[N(u)]| <= INT_MAX` and `deg(u) <= 65535`
   for all u; that is checked once in O(m), and the bound also holds for every subgraph searched later.
   Both layouts share one implementation file included twice with a different record type, and the
   public functions dispatch on a flag. +4.6% on top of the 16-byte record (16 searches x 2.6 MB no
   longer fit the 22 MB L3). Test the fallback separately (e.g. scale the weights x1000) against the
   previous version.
3. **Replace a branchy sorted-list merge by marking plus a branch-free scan.** The 2-1 swap merged the list
   of tight neighbors (avg 13.5) with each candidate's adjacency (avg 98) to find non-adjacent pairs:
   branch mispredictions at every switch. What the merge decides is only "w1 != v, w1 not in N(v), and
   w1 < max N(v)" (the last condition reproduces where the merge loop stopped). A one-byte index per
   candidate (kept zero outside the call) and a scan of N(v) that ORs `1 << index[w]` into a bit set gives
   the same pairs, order and random draws. Keep the bit set in a register when there are < 64 candidates:
   the stack-array version made every non-candidate OR into word 0, a store-forwarding chain of ~5 cycles
   per element (27% of the samples on one instruction). Together 1.5x on the sparse instance where the
   2-1 swap dominated.
4. **Cheaper exact modulo on the random path.** `rand % (2*W[v])` with a 64-bit divisor compiled to a 64-bit
   `idiv`; the random value is < 2^31, so a 32-bit unsigned modulo (or the value itself if the divisor
   is >= 2^32) is exact: +2%.
5. **Transparent huge pages via madvise** for the edge array and per-search arrays (THP was in madvise
   mode): +1.4%, larger on the big graphs.
6. **Watch for Intel's JCC erratum when a sparse instance regresses after an unrelated change.** On
   Cascade Lake, a jump (or macro-fused cmp+jcc) that crosses or ends on a 32-byte boundary disables the
   decoded-uop cache for that block. Three "MT-only" regressions in this session (-5 to -7%) were the
   same unchanged inner loop shifted by a few bytes into such a position by edits elsewhere in the big
   function it was inlined into. Without touching the build flags: move the hot loop into a small
   `noinline, aligned(64)` function (keep the cheap prefilter inline, outline only the expensive part,
   or the call overhead eats the gain), then check with a 30-line objdump script that no hot jump crosses
   a 32-byte boundary. Cross-referencing that list with perf samples found another crossing jump in the
   hottest loop of the program.
7. **Branch-free where the branch is unpredictable, not everywhere.** Appending neighbors to the queue
   unconditionally (`queue[qc] = v; qc += push;` with one spare slot) gained 3.9%, because "already
   queued" is close to random. The same transformation of a filter that is almost never true was
   neutral. For a neighborhood scan with an early exit, a fully branch-free scan won 9% on sparse inputs
   but lost 7% on dense ones; scanning branch-free in chunks of 8 with an exit test after each chunk kept
   both (+3.3% overall). `perf record -e branch-misses` showed which function caused 62-67% of misses.
8. **Test the loop-invariant operand of a side-effect-free condition first.** `tightness == 1 && m <
   LIMIT` mispredicted on every graph where the second operand is constant false; swapping the operands
   (hoisted invariant) gave +4.6% overall and +11.5% on one instance.
9. **Exact multiply-based modulo for Fisher-Yates.** `rand % (n - i)` per element: Lemire's fastmod
   (`((M * a mod 2^64) * d) >> 64`, `M = floor((2^64-1)/d) + 1`, exact for all 32-bit a and d) with M from a
   table built once per graph and shared read-only by all threads (read sequentially as d decreases):
   +6-10% on the dense instances. Shortening the RNG's dependency chain (three LCG steps computed directly
   from the seed with precomputed a^k and c_k, same values) gained another 1.2%, but only after another
   bottleneck was fixed; the same change was neutral (and discarded) 3 experiments earlier.
10. **Pack two counters into one word and update both with one add.** Storing the int32 slack biased by
   2^31 (never wraps because of the same bound as in 2.) lets one 64-bit add of `w + 2^32` update slack
   and tightness; the remove loop becomes one load, compute, store per neighbor. +4% on the memory-bound
   instances (fewer uops per miss, more misses in flight), nothing on cache-resident ones.
11. **Dispatch on list length between branch-free and branchy code.** Making a neighbor loop branch-free
   (collect "neighbor is in the solution" bits in a 64-bit register mask, then handle the set bits in
   order) gained 3% on the sparse input but lost 3% on dense ones, where the long lists predict the
   branch well. `if (deg <= 64) branch-free else branchy` (both exact) kept the gains everywhere. A
   variant that appended the IDs to an array with `buf[k] = v; k += bit;` lost 5% on a memory-bound
   input: the store address depends on the previous iteration's cache-missing load.
12. **Measure what the visits do before optimizing the visit loop.** Counters showed that 85-99% of
   queue visits per iteration do nothing. Still, neither a prefetch of the record 16 visits ahead nor a
   one-branch "idle" test cut from the 8-byte record helped (+3% and +3-4% slower): the out-of-order core
   already overlaps those loads, and the costs are in the rarer working visits.
13. **Use precise branch-miss sampling** (`perf record -e br_misp_retired.all_branches:pp`) rather than
   `branch-misses`: the imprecise event skids to the next instruction and made a 32-bit `div` look hot.
   Replacing that `div` with per-vertex reciprocals made every instance 1-5% slower.

## What Didn't Work

- Software prefetch of the next queued vertices' records in the greedy loop: slower everywhere (the
  machine was already memory bound at 16 threads, and many queued vertices are skipped cheaply).
- Computing the three LCG steps of the RNG directly from the seed (shorter dependency chain, identical
  values): +2% on dense graphs, -5% on a sparse one (code generation), neutral overall.
- Skipping the modulo of a random gain when the candidate is invalid (the draw still has to happen):
  neutral, most candidates were valid.
- Incremental "number of path neighbors" counters instead of neighborhood scans in the augmenting-path
  step: measured first (3 steps per call, 3-6 candidates, 6-12 neighbors each), the bookkeeping would
  cost as much as the scans, so it was not built.
- Removing the barrier between the subgraph phase and the next full-graph phase (estimated from
  per-thread phase times before implementing): at most 2%, because the same searches are slow in both
  phases.
- Outlining (noinline) a function that the hot loop calls on ~4% of iterations to stabilize the
  caller's code layout: -2% where it runs; the inlined version keeps constants and pointers in registers.
- A local copy of the RNG seed in the shuffle (the int stores to the list may alias the unsigned seed):
  neutral; the forwarded store/reload was not the shuffle's limit.
- Relabeling vertices in BFS order for locality (estimated with a relabeled copy of the input): 0.96 ->
  0.67 cache lines per neighbor, but only 6.6% faster, not worth a second copy of the graph and an ID
  mapping on every external access.

## Notes on bit-identical output in parallel heuristics

- Check the baseline itself first: CHILS breaks ties between equal-weight solutions by the wall-clock
  time they were found, so the baseline already differs between 4 and 16 threads on two instances. A
  debug build printing every search's (weight, time) showed two searches 0.14 s apart. Compare each
  thread count against the baseline at that thread count, and treat file-only differences as possible
  tie flips that need checking, not automatic failures.
- Record other processes' CPU use during each timed run (/proc/stat busy jiffies minus the run's own
  user+sys time); one 22% outlier came from outside load and disappeared on rerun.
- Speedups from memory-layout changes are larger at 16 threads (2.5x) than at 4 threads (1.9x) on the
  memory-bound inputs; report both when the program is used for scalability experiments.

## Environment

C17, gcc 13.3 -O3 -march=native, OpenMP, Intel Xeon Silver 4216 (16 cores, 22 MB L3), 92 GB RAM.
