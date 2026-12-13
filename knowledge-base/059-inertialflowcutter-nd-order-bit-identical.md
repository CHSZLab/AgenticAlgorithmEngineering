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

6. **Measure utilisation over the whole run, then remove sequential stretches (-4.5%, up to -19%).**
   - A utilisation timeline from `perf record` samples (busy = program or libc; idle = TBB steal loop or
     kernel, mostly `sched_yield`) showed only ~7 of 64 threads busy on average on a mid-sized graph.
   - A per-call recursion log (parent id, start, setup end, separator end, spawn time, end) gave the
     critical path. Two kinds of idle time:
     - the top separators, whose cut enumeration can use at most one thread per cutter (8);
     - a top-level split into one big and thousands of small components (pieces of the road graph that
       hang off the core), ordered sequentially on the only busy thread before the big component could
       continue: 6-21% of the run time on every instance.
   - Fix: in the sequential top-level phase only, run all small components as one task and keep the big
     component on the current thread (inside `this_task_arena::isolate`, so a nested wait cannot pick up
     the small-component task). The pieces write disjoint ranges of the order, so it is unchanged.
   - The opposite variant, spawning the big component to another thread at every split, was slower: it
     loses locality, the thread-local settings of the main thread, and changes the depth-first execution
     order deep in the recursion where threads are busy anyway.
7. **Order-preserving rewrites of a search need an audit of what the search's output is.**
   - In the flow cutters, not only the set of nodes reached but also the discovery order feeds later
     tie-breaks (which node is pierced next, which endpoint of a cut arc enters the separator). Replacing
     a DFS by a BFS that reaches the same set changed the order.
   - Classify every search as "set-only" (any traversal is fine) or "order-relevant" before rewriting it.
   - Replaying the common prefix of consecutive augmenting searches was not worth it: it covered 0.06% of
     the visits.
8. **One-thread timings have a code-layout lottery of about ±0.5-2%.**
   - Padding the binary with nops (A/A) moved the 1-thread time by -0.3% to +0.5%; one change with
     identical instruction counts was 1.6% slower with 2% more branch mispredictions.
   - Moving a rarely-run fast-path check into a `noinline, cold` helper removed that slowdown. When a
     change fails a "1 thread must not get slower" rule by less than the layout noise, retest it with the
     cold placement before discarding it.
9. **Pool runs before deciding close calls.** A 5-run score of 0.952 became 0.983 over 14 pooled runs.
   For memory, `MALLOC_ARENA_MAX=1` in a diagnostic run (not the benchmark) separates real allocation
   growth from per-thread malloc arena noise: a +23 MB median shift at 64 threads was 0 MB with one arena.

## What Didn't Work

- **Direct out-arc enumeration** (a lambda visitor instead of iterator objects in the pseudo-DFS and
  BFS) on its own: 5% faster at 1 thread and 3% on the mid-sized graphs at 64 threads, but it did not
  hold on the largest graph (the critical path there is elsewhere). Together with the no-op skips of the
  top-level phase it passed and was kept.
  - Without `__attribute__((always_inline))` on the visitor, the lambda-based loop was 9% *slower*.
- **Parallel element-wise array operations** in the top-level phase (keep_if, permutations, inverse
  functions): inside the noise, because they are memory-bound and short.
- **Spawning the single big component as a task before the small ones, at every split:** 3% slower, worse
  on the big graphs (see item 6 for the variant that worked).
- **Shortening the sequential top-level phase further** (parallel union-find connectivity instead of a
  DFS, back arcs by binary search on sorted arcs, skipping provably no-op passes): each saves 0.2-0.4 s on
  the largest graphs, which is inside the ±5-10% per-instance noise of the other graphs, so the geomean
  did not move. Bundling two of them did not help either.
- **Stacking changes that each won on some instances:** gains did not add up, and one stack raised peak
  memory on one graph by 46 MB (an extra `parallel_invoke` inside the recursion lets waiting threads
  steal and start more subproblems). Re-measure every stack as its own experiment, memory included.
- **Buffer reuse across separators:** measured first and not pursued. Page faults and malloc/free were
  at most 1-2% of the CPU time at 64 threads; kernel time was mostly idle workers in `sched_yield`.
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

After 19 experiments (5 kept), with bit-identical orders on all instances at 1 and 64 threads:

| Measure | Best vs. original |
|---|---|
| 64-thread geomean (14 pooled runs) | 0.83 |
| 1-thread geomean | 0.855 |
| 18M-node validation graph (64 threads) | 147 s → 118 s |
| Peak memory | not significantly changed |

The A/A noise of the 64-thread geomean was about ±2%; single instances vary by ±5-10% at 64 threads.

## Environment

AMD EPYC 7702P (64 cores), Linux 6.8, glibc 2.39, GCC, TBB 2020.3, THP in `madvise` mode.
