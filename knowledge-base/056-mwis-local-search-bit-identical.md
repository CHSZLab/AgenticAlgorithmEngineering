# Speeding up a parallel MWIS local search with bit-identical output

## Problem

Make CHILS (Concurrent Hybrid Iterated Local Search for maximum weight independent set, C + OpenMP) faster
in its fixed-iteration mode, where the number of rounds and local search iterations is fixed and the
output must stay byte-identical (same weight and same solution file per seed). The work is 16 concurrent
iterated local searches (perturb, greedy repair with a shuffled queue, 2-1 swaps, alternating augmenting
paths), each on the full graph and on a "D-core" subgraph, one search per thread at 16 threads.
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

## What Didn't Work

- Software prefetch of the next queued vertices' records in the greedy loop: slower everywhere (the
  machine was already memory bound at 16 threads, and many queued vertices are skipped cheaply).
- Computing the three LCG steps of the RNG directly from the seed (shorter dependency chain, identical
  values): +2% on dense graphs, -5% on a sparse one (code generation), neutral overall.
- Skipping the modulo of a random gain when the candidate is invalid (the draw still has to happen):
  neutral, most candidates were valid.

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
