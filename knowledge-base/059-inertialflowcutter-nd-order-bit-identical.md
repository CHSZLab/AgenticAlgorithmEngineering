# Faster parallel nested-dissection orders (InertialFlowCutter) with bit-identical output

## Problem

Make the computation of a nested dissection order for customizable contraction hierarchies with
InertialFlowCutter (C++, TBB task parallelism, 8 geometric flow cutters per separator) faster on road
networks with 0.1 to 7 million nodes. The benchmark is the order step of a published CCH survey, run
as it is. The metric is the geometric mean of the 64-thread order time relative to the original
(median of 5 or more alternating runs). Constraints:
- the order must stay byte-identical for every thread count, 1 thread included;
- the 1-thread time must not get slower and peak memory must not grow on any instance;
- settings, CLI, file formats and compiler flags stay as they are.

The machine has 64 physical cores. The runs are pinned with taskset, and the baseline, best and candidate binaries alternate.

## What Worked

1. **Signed to unsigned index arithmetic in the hottest helpers (-7% at 64 threads, -9% at 1 thread).**
   - The bit-packed ID sets (`id / entries_per_word`, `id % entries_per_word`) and the mapping of the
     split-node "expanded graph" back to the original graph (`x / 2`) used signed `int` division by a
     power of two.
   - For signed operands the compiler has to emit a sign fix-up (shift, add, and, sub) around every
     shift. These helpers run once per arc visit in the flow augmentations, so the fix-up mattered.
   - Casting to `unsigned` before dividing turns them into a plain shift or mask. It is result-neutral
     as long as no negative id can reach the helper. Prove that by inspection: sentinels such as
     `invalid_id = -1` must never be passed in. Then check it dynamically with an aborting debug build
     on all instances.
   - The ordering of profile hot spots did not hint at this. A line-level `perf annotate` of the flow
     loop did: the `sar/shr/add` sequences stood out.
2. **Parallelize the sequential top-level phase, not the recursion (-4%).**
   - Before the first separator, one thread runs simplification, biconnected components, degree-2
     chain contraction and several stable counting sorts by ID on the full graph. This phase took
     30-45% of the 64-thread wall time.
   - A parallel stable counting sort helps there: count per chunk, scatter into ≤4096 buckets, then sort
     each bucket in its own task. It gives the unique stable order, so the result is identical.
3. **Nested data parallelism inside a task-parallel recursion raises peak memory.**
   - The same parallel sort, enabled everywhere, was faster still, but it raised peak RSS by 2-3%
     (significant over 20 runs).
   - Cause: while a thread waits in a nested `parallel_for`, it steals and starts other recursion tasks,
     which allocate their own subgraph copies. So more subproblems are alive at once.
   - The fix: a thread-local scope flag that enables the parallel sort only in the sequential top-level
     phase. This kept most of the gain with no memory growth. The same applies to any nested parallel
     primitive (TBB, OpenMP tasks) inside a recursive task tree that allocates per task.
4. **Judge memory with many runs and rank statistics.** Peak RSS varies by several percent between
   identical runs of a task-parallel program. Use pooled medians over ≥14 alternating runs per variant
   with a Mann-Whitney z and a Hodges-Lehmann shift. A 5-run check would have both missed real growth
   and flagged noise.
5. **Find the critical path before micro-optimizing.**
   - Log a per-separator timeline (start, end, size). For the 7M-node graph it showed:
     - about 4 s of sequential top-level phase;
     - a 1.3 s top separator search with only 8 cutters, so ≤8 busy cores;
     - about 4 s of recursion where few separators are active at a time.
   - With that profile, per-arc speedups of the cutters (5% at 1 thread) did not show up on the largest
     graphs at 64 threads.

## What Didn't Work

- **Direct out-arc enumeration** (a lambda visitor instead of iterator objects in the pseudo-DFS and
  BFS). It was 5% faster at 1 thread and 3% on the mid-sized graphs at 64 threads, but did not hold on
  the largest graph (the critical path there is elsewhere).
  - Without `__attribute__((always_inline))` on the visitor, the lambda-based loop was 9% *slower*.
- **Parallel element-wise array operations** in the top-level phase (keep_if, permutations, inverse
  functions): inside the noise, because they are memory-bound and short.
- **Spawning the single big component as a task before the small ones:** 3% slower, worse on the big graphs.
- **Huge pages for large arrays.** At 64 threads the largest graph took 1.9M minor page faults and
  ~16 s of system time; the main thread spent ~45% of the sequential phase in the kernel.
  - mmap with 2 MiB alignment plus `MADV_HUGEPAGE` for every array of at least 2 MiB cut that graph's
    time by 20%. But it slowed small graphs by up to 19%: each mid-sized array that malloc would have
    recycled now costs an mmap/munmap, and munmap of a 64-thread process interrupts all threads.
  - Limiting it to arrays of at least 32 MiB (glibc's maximum mmap threshold) raised peak RSS.
  - Limiting it to the sequential phase still slowed small graphs; likely cause: direct compaction and
    synchronous 2 MiB zeroing at fault time with `defrag=madvise`.
  - Lesson: the fault cost is real, but per-array mapping is the wrong tool. Buffer reuse across the
    top-level steps is the structural fix.

## Experiment Data

After 10 experiments (3 kept), with bit-identical orders on all instances at 1 and 64 threads:

| Measure | Best vs. original |
|---|---|
| 64-thread geomean | 0.89 to 0.92 |
| 1-thread geomean | 0.905 |
| 18M-node validation graph (64 threads) | 147 s → 118 s |
| Peak memory | not significantly changed |

The A/A noise of the 64-thread geomean was about ±2%.

## Environment

AMD EPYC 7702P (64 cores), Linux 6.8, glibc 2.39, GCC, TBB 2020.3, THP in `madvise` mode.
