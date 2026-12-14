# Faster parallel nested-dissection orders (InertialFlowCutter) with bit-identical output

## Problem

Make the computation of a nested dissection order for customizable contraction hierarchies with
InertialFlowCutter (C++, TBB task parallelism, 8 geometric flow cutters per separator) faster on road
networks with 0.1 to 7 million nodes. The benchmark is the order step of a published CCH survey, run
as it is. The metric is the geometric mean of the 64-thread order time relative to the original
(median of 5 or more alternating runs). Constraints:
- the order must stay byte-identical for every thread count, 1 thread included;
- the 1-thread time must not get slower and peak memory must not grow on any instance (from experiment
  74 on, the 64-thread memory gate is decided on live heap data, not peak RSS; see item 29);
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
9. **Waiting threads that steal unrelated work make the parallel loop return late (-24%).**
   - Each separator runs its 8 cutters in a `parallel_for`. A thread that finishes its cutter early
     waits at the end of that loop and, in TBB's work-stealing scheduler, steals an unrelated recursion
     task. The loop can only return when that stolen subtree is done: on one graph the cutters finished
     after 85 ms but the loop returned after 574 ms. Over the large separators this "late return" was
     31-59% of the enumeration time.
   - Find it by logging, per separator, the time the last cutter finished and the time the loop
     returned, then walking the critical path from the last-finishing leaf up through its parents.
   - Fix: run the separator search inside `tbb::this_task_arena::isolate`. Alone it was 24% faster, but
     raised peak RSS by up to 28 MB: more subproblems run truly in parallel, and glibc's per-thread
     arenas each keep their own high-water mark (with one arena, in a diagnostic run, the growth was
     gone).
   - What made it memory-neutral (and in the end 5-17% lower): release a graph's arrays as soon as its
     components' subgraphs are copied out (instead of at the end of the whole subtree), and call
     `malloc_trim(0)` only at splits that released at least glibc's maximum mmap threshold (32 MiB), so
     it runs 2-4 times per order (10-20 ms each), never in the recursion's inner loops.
10. **Amdahl on the largest graph: a recursion speedup only counts once the sequential phase shrinks.**
   - The isolation change above was 17% faster on the largest tuning graph and 37% on the smallest, and
     did nothing on the 18M-node validation graph. Per-phase timestamps on the largest tuning graph
     showed why: 56% of the time was the sequential top-level phase, and its thread spent ~45% of it in
     the kernel (also ~30% at 1 thread): 3.4 GB of first-touch page faults before the first separator.
   - Microbenchmark: allocating and filling 56 MB costs ~40 ms with 4 KiB pages (2.5 µs per page;
     `MAP_POPULATE` does not help, the cost is per page, not per trap) and 7 ms with `MADV_HUGEPAGE`.
   - glibc serves every request of at least 32 MiB with a fresh mapping, so exactly those arrays fault
     every time. Mapping only them with 2 MiB alignment and `MADV_HUGEPAGE` changes nothing for smaller
     arrays (malloc may recycle those, which is why the all-arrays variant slowed small graphs).
   - Alone it moved only the graphs that have such arrays (largest tuning graph -11%), below the
     geomean noise bar. Stacked with the recursion change it was kept: geomean -25% vs. the previous
     best, every graph faster, peak memory lower everywhere, and the validation graph 126 s -> 102 s.
11. **Bookkeeping in the most-used container is not free.**
   - A per-array "was mapped" flag (16 -> 24 bytes per array object) cost 1.3% at 1 thread on every
     graph. Deriving the storage kind from size and pointer instead (large arrays are mapped iff 2 MiB
     aligned; the heap fallback is placed off that alignment and stores its block start in front) and
     moving the large-array path into `noinline, cold` helpers brought it to +0.3%.
   - Test the fallbacks for real: an LD_PRELOAD shim that makes `mmap`/`madvise` fail, an ASan test of
     moves, copies, swaps and assignments, and a check that `malloc_trim` leaves the own mappings intact.
12. **Pool runs before deciding close calls.** A 5-run score of 0.952 became 0.983 over 14 pooled runs.
   For memory, `MALLOC_ARENA_MAX=1` in a diagnostic run (not the benchmark) separates real allocation
   growth from per-thread malloc arena noise: a +23 MB median shift at 64 threads was 0 MB with one arena.

13. **Closures that capture other closures by reference cost a pointer chain per arc (-2.4% at 64
   threads, -4.7% at 1 thread).**
   - In the hottest search, the callbacks were lambdas that captured other lambdas by reference. After
     every store in the loop, the compiler reloaded a 3-level pointer chain before the saturation test
     and another chain when a node was added. That was about 25% of the search's samples.
   - Capturing the target set, the cutter, the graph and the side directly (and copying the small
     callbacks into the wrappers) removed the chains. The visit order and allocations are unchanged.
   - Instruction-level profiles (`perf annotate`) found this. Cache-level sampling showed 99% L1 hits,
     so prefetching was the wrong lever (+1% at 1 thread).
   - Applying the same flattening to every other search as a blanket rule did *not* help (1.0025): it
     also changed the code of the hot search, and the other searches are a small share.
14. **Stack independent, sub-threshold savings that are declared before measuring.**
   - Two changes that each measured 0.986 with every instance faster (no per-separator RNG seeding;
     back-arc residual capacity derived from the arc itself) gave 0.974 together. The prediction
     0.986 x 0.986 = 0.972 held.
   - Declare the stack before any measurement, take fresh runs only, and make one decision.
15. **Read what the benchmark's timed region covers.**
   - Here only one command is timed: loading, conversion and writing the output are outside it.
   - Inside it, non-ordering work was about 3% of the timed time. The input checks sorted the arcs
     three times and scanned them sequentially with random accesses, and the final node permutation
     was sequential.
   - One sort with parallel passes decides the same outcome with the same error messages. Without
     multi arcs, the arcs are symmetric iff every arc has a reverse; with multi arcs the original check
     decides. With a parallel permutation, and stacked with the hop-distance change below, this gave
     -2.8% at 64 threads.
16. **One-thread peak RSS is almost deterministic, so it exposes heap-layout effects.**
   - A temporary node-indexed array (a few MB) below the dynamic mmap threshold stayed resident on the
     heap: +1 MB peak on one graph, in every run. Removing the array fixed it.
   - Removing two large temporaries changed glibc's dynamic mmap threshold and raised the peak by 1.9 MB
     on another graph, although less memory was allocated in total.
   - 130 KB more binary text (a second template instantiation) showed up as +4-8 KB.
   - Even so, the reference binary itself varies by one MB between runs on one graph. Use at least 3
     runs per variant and count growth only when every candidate run exceeds every reference run.

17. **Overlap independent setup steps of the large separators on the critical chain (-2.4%).**
   - Measure the parallel critical path first. An in-process sampler (CPU ticks and RSS every 20-50
     ms) plus phase markers on the same clock showed it here: after the root separator only about 30 of
     64 threads were busy, and the run waited on a chain of ever smaller separators, each running 8
     sequential cutters.
   - Inside each large separator, 11-29% of the time was setup before the cut enumeration. The
     sequential out-arc/back-arc arrays ran before the geo orders, although the two are independent.
   - Building the geo orders in a task while the calling thread builds the arc arrays cut the root
     setup by 25-45%. All 10 graphs got faster (pooled 0.976), and the validation graph too.
   - Gate the concurrent path on more than one available thread. With one thread there is nothing to
     overlap, and that path should stay exactly as before (items 18 and 19).
   - The 64-thread peak RSS was reached late in the recursion, 50-300 MB above the large separators'
     stage. That is why two arrays being alive together in a large separator did not raise it.
18. **Argument evaluation order is allocation order.**
   - Building two large arrays as the two arguments of one call (`std::make_pair(f(), g())`) let GCC
     evaluate them right to left. The second array was then allocated first, together with its sort
     temporaries.
   - The deterministic one-thread peak grew by 1 MB on two graphs (item 16). Moving the task out of
     the one-thread path did not fix it; computing the arrays in two statements did.
   - When a refactoring must not change memory, keep the sequence of large allocations, not just
     their sizes.
19. **Keep new code out of functions that also hold hot code: cold out-of-line helpers.**
   - The concurrent setup, inlined into the separator function, made one-thread runs 0.8% slower on
     all six graphs. The instruction count was the same (+0.008%) and branch misses were +0.35%: code
     layout, not work.
   - Moving the task start and wait into `__attribute__((noinline, cold))` helpers brought it back to
     +0.26%: instructions +0.001%, branch misses +0.10%, and the change was kept.
   - Allow one such layout retest per change, and check instruction and branch-miss counts before
     declaring. Do not iterate over layout variants (nop padding, alignment).

20. **At 64 threads the peak RSS is mostly freed memory kept by the allocator, not live data.**
   - Counting the live bytes of every category (cutter state, order arrays, queued subgraphs,
     separator inputs) at the moment of the 64-thread RSS maximum gave 20-120 MB of a 240-1450 MB
     peak. The rest is memory that glibc's per-thread heaps keep after free: the dynamic mmap
     threshold moves arrays of up to 32 MiB into the heaps, and each heap keeps free memory at its
     top and in its holes.
   - Consequence: a change that only changes *when* threads allocate (faster separators, more
     concurrency) moves the peak by several percent, up or down, without any new buffer.
   - Returning the pages of freed arrays (`MADV_DONTNEED` on the block interior before free) cut the
     peak by 17-34%, but every reuse then faults and zeroes fresh pages: on every free of an array
     of at least 128 KiB it cost +18% time; only at the destruction of large separators' cutter state
     (16-437 points per run) it still ate a 4% gain.

21. **Making the critical-path separators faster can raise the 64-thread peak by itself.**
   - A parallel traversal for a set-only search of the large cutters (same set, no order effect)
     made all 10 graphs 2-10% faster (pooled 0.962), but two graphs' peaks grew by 17-23 MB (z > 2).
   - The same traversal without any heap allocation (claimed nodes appended to an existing scratch
     array, work shared as index ranges) grew the peaks more (+9-11% on two graphs, z > 3). So the
     growth came from the schedule: when large separators finish sooner, more of the recursion
     overlaps at the peak (item 20), not from the traversal's buffers.
   - Check memory with a memory-only probe (8 alternating pairs) before timing such a change.

22. **Model the recursion's parallelism before tuning task spawning.**
   - A 10 ms CPU sampler plus a counter of separators in flight showed busy threads ≈ 8 × (large
     separators in flight): each separator runs 8 sequential cutters. One large separator in flight
     took 18-39% of the 64-thread run, the machine was saturated only 9-21% of the time, and gaps
     between separators were at most 3% (13% on one unbalanced tree).
   - So the idle time was the shape of the separator tree, not waits or spawn points, and no change
     to the task structure could remove it.

23. **Know which parallel paths are deterministic.**
   - The original code enumerates cuts in parallel only above a size cutoff. A differential test
     that removed the cutoff produced different orders, and different orders between runs, on four
     graphs. The pruning compares each cutter with a best score that other threads set at
     schedule-dependent times, and its bound assumes the smaller side never exceeds half the graph.
   - The original's 64-thread order therefore equals its 1-thread order by observation, not by
     construction. Count order matches across all runs (here more than 15,000 runs at 1 and 64
     threads, no mismatch), and never move work onto that path.

24. **Measure the critical path, not the CPU profile, before picking a 64-thread lever.**
   - A trace of every separator call (start, separator found, filter, preorder, sort, split, end, with
     parent links) gives the chain of largest separators that sets the 64-thread time. The work after
     each separator on that chain was only 3.5-7.1% of the span, and the per-cutter state was 5-8%,
     although both look large in a 1-thread profile.
   - The per-cutter state (geometric orders, construction, distances, fills) is 13-21% of the
     1-thread time but 4-7% of the 64-thread run. Constructing the cutters proper is under 1%: the
     arrays are touched first in the initialisation.
   - So compute an upper bound for the chain before writing code: set the targeted step to zero
     on the chain and divide by the run time.

25. **Put parallel switches in code that only the sequential phase runs, never in shared helpers.**
   - Parallel element-wise loops in the top-level phase gave 0.955-0.964 at 64 threads. In shared
     helpers (permutation chains, inverse permutations, the component dispatch that the recursion
     also calls) the extra branch cost 0.7% at 1 thread on every graph, even though it was never taken.
   - Top-level-only variants in a separate header, called only from the top-level wrappers, kept the
     1-thread time at 0.998.

26. **Exported template instantiations can raise the deterministic 1-thread peak.**
   - The binary exports its symbols dynamically. 139 new instantiations added 34 KB of dynamic
     strings and shifted the text by 40 KB, and one graph's 1-thread peak rose by 4-12 KB in every
     run.
   - The same code in an anonymous namespace (internal linkage) with cold thunks exported nothing.
     It roughly halved the text growth, and the peak returned to the reference.
   - Earlier, a variant that copied code grew the text by 1.7 MB and raised all 1-thread peaks.

27. **Faster sequential phases can raise the 64-thread peak through the schedule.**
   - The same top-level speed-up (identical allocations in identical order) gave one graph's peak z
     values of -0.14, +1.16 and +2.07 in three sessions (+1.1% pooled). A faster phase before the
     recursion changes how the big components' work overlaps later, as in item 21.
   - Under a strict no-growth rule that is a discard. Decide that rule with the user before you
     invest in critical-path speed-ups. Do not re-measure only after a failing result: that is an
     asymmetric retest.

28. **At 64 threads this kind of code is limited by span and clock, not memory.**
   - Single socket, one NUMA node: DRAM traffic at 64 threads was 1-2.4 GB/s, about 1% of the
     socket. The search functions had the same IPC, and the same or lower L3 and DRAM fill rates,
     as at 1 thread. Migrations were about 200 per run.
   - The per-core slowdown at 64 threads was the clock (2.2-2.8 GHz vs 3.3 GHz for one busy core
     under the boost governor).
   - So first-touch placement, smaller working sets and prefetching have no 64-thread-specific
     gain to collect. Measure IPC and fill rates at both thread counts before trying them.

29. **Decide 64-thread memory on an exact live-heap high-water, not on peak RSS.**
   - With glibc and 64 threads, 55-70% of the peak RSS was freed memory kept in per-thread heaps, and
     its size followed the schedule (items 20, 21, 27). Peak RSS is a poor proxy for the data in use.
   - An `LD_PRELOAD` counter measures the data in use without changing the binaries. It wraps the
     malloc family (`operator new` goes through it) by `malloc_usable_size`, plus explicit anonymous
     `mmap`s, and updates the maximum on every allocation, so the high-water is exact, not sampled.
     Also record the live bytes at the RSS peak.
   - Validate it with A/A pairs before use: two copies of the same binary differed by at most 1 MB
     (z < 0.7) while their peak RSS differed by -28 and +12 MB. Use alternating pairs and the same rank
     test as for RSS.
   - Apply it in both directions: growth needs a live-data increase, and a claimed reduction needs a
     live-data decrease, because a schedule shift can lower RSS just as it can raise it.

30. **A strict peak-RSS rule can hide a large share of the available speed.**
   - Three critical-path speed-ups (top-level-only parallel loops, a parallel backward-reachable
     traversal for large cutters, big components ordered with parallel sorts) had passed the time bar
     but were discarded only for schedule-induced RSS growth. Under the live-data gate none of them
     grew the high-water, and together they took the 64-thread geomean from 0.55 to 0.49 of the
     original, about 8-10%.
   - Settle the memory metric with the user early, before investing in critical-path work.

31. **Stack a speedup with a real live-data reduction.**
   - A parallel traversal that had raised peak RSS through the schedule was paired with a change that
     removes live data at the top of the recursion (item 32). The stack was 0.96 at 64 threads and
     lowered the live high-water by 6-15% on every instance, so it would have passed even the strict
     RSS rule. Declare such stacks before measuring and decide them once.

32. **Move arrays into the first dispatch instead of copying them.**
   - The entry function passed its graph arrays (three per arc, one per node) as lvalues to the first
     component dispatch, so the dispatch got copies and the originals stayed alive until the whole
     recursion returned. Passing them with `std::move` removed four copies and 20-25 MB of live data
     on mid-sized graphs, and lowered the 64-thread peak by 2-11%. Look for by-value parameters fed
     from lvalues in frames that outlive their callees.

33. **Per-thread parallel flags are lost in worker tasks, and so is everything gated on them.**
   - The sequential phase enables parallel sorts with a thread-local flag. When a level had several
     big components, they ran as tasks on workers where the flag was off, so their sorts and the
     parallel loops gated on the same flag (item 25) ran sequentially: the step before the main
     recursion took 7-24% of the run on six of ten graphs.
   - Routing every big component through one call site that re-enables the flag and isolates the work
     gave 0.955 at 64 threads (up to 0.87 on single graphs), with identical results.

34. **Snapshot the live high-water with allocation-site backtraces.**
   - A variant of the counter keeps a registry of live blocks of 64 KiB or more with backtraces and
     snapshots it whenever the high-water grows. Symbolized with `addr2line`, it showed what the
     high-water consists of: about 40-44% per-cutter state of the separators running concurrently,
     needed while they run, and a container that outlived its contents.
   - That container was the vector of small-component records. Their arrays were freed as they were
     ordered, but the vector itself stayed until the big component's recursion returned: 6-8% of the
     high-water. Releasing it after its task lowered the high-water by 5-25 MB on seven graphs, at
     no time cost (kept as a memory-only change).
   - Its first build was 1% slower at 1 thread on every graph although the changed code never runs
     there: code layout. Moving the new code into a cold out-of-line helper with internal linkage
     fixed it (item 19).

35. **Select the out arcs of a node with a mask, then add the heads in arc order.**
   - In the augmenting pseudo-DFS (about 55% of the 1-thread time), the per-arc tests "head not yet
     seen" and "arc not saturated" were two data-dependent branches, and 60% of all branch misses fell
     there, about a quarter of the search's cycles.
   - The heads of a node's out arcs are distinct and the follow test reads only the flow, which the
     search does not change. So the tests of all out arcs can be evaluated first into a 64-bit mask
     without branches, and the heads added in arc order from the set bits. The calls and the visit
     order stay the same by construction. Result: 0.963 at 64 threads and 0.955 at 1 thread, with
     identical orders.
   - Earlier rewrites of the same loop that only removed reloads stalled at 0.98. Profile branch
     misses, not just cycles, before giving up on a hot search.

36. **After that, the search is limited by its work, not by mispredicts.**
   - The misses that remain come from the two loops whose trip count varies (out arcs per node, selected
     heads per node). Fixed arc slots with branch-free adds halved the misses but cost 25% more cycles
     (about 250 instructions more per node). Fixed slots only for the selection removed a third of the
     misses for 0.4%.
   - Two compiler pitfalls: GCC compiles a `?:` choice of store address into branches unless the
     condition is hidden behind an empty `asm`, and without `-mpopcnt` `__builtin_popcount` becomes a
     library call.

37. **Failing flow searches are set-only, but they are a small share of the work.**
   - A forward search that does not reach the target leaves predecessors that are never read: a
     later augmenting path is traced only through nodes added by the search that found the target.
     After a pierce whose new extra nodes lie outside the other side's reachable set, the failure can be
     predicted exactly (0 violations in all runs).
   - Still, on graphs where the cutters run in parallel, 92% of the forward-search time is in searches
     that reach the target. Each explores tens of thousands of nodes in an order that fixes the flow.
     The predictable failures are 2-3% of the time, with about 90 nodes per call. The 8 cutters of a
     separator are balanced too (second slowest within 0-13% of the slowest).
   - So there is no order-preserving parallel slack left on the separator chain.

38. **A backtrace snapshot must cover explicit `mmap`s and their trims.**
   - The first snapshot tool registered only malloc-family blocks and saw 128 MB of a 1.1 GB
     high-water. Large arrays allocated by `mmap` directly were missing. Registering them over-counted
     (3.7 GB) until front and tail trims for alignment re-keyed the registry entries.
   - Check that the snapshot sums to the counter's high-water before reading it.

39. **The TBB allocator quantizes the live high-water.**
   - On one graph the 64-thread high-water took one of three levels 4 MB apart in both the best and
     candidate binaries. The levels are 1 MB regions of TBB's scalable allocator (task memory per
     worker): either 4, 8 or 12 are live at the high-water, depending on how many workers have
     allocated tasks by then.
   - A change that allocates nothing failed the live-data gate there (z = 3.05 for +4 MB). A real
     reduction recovered it: in the back-arc permutation, the sort buffer was freed before the
     result was allocated (-54 MB). The stack was then declared and measured once (0.961 at 64 threads).

40. **Convergence check: where the 64-thread span goes at the end.**
   - The sequential top-level phase takes 15-43% of the span: checks, copies, three preorder DFS and
     a biconnected DFS (4-21% together), sorts and splits. Separators on the largest-child chain take
     47-75% (the root separator alone 13-41%). Dispatch between them takes 3.5-17%.
   - On average 9-22 of 64 threads are busy. The rest of the span is order-defining sequential work.
   - The remaining measured sub-bar items (sorted copies taken from the check's own sort, a 4-byte lazy
     next-arc array in the top-level DFS, a copy-free post-separator chain) bound together at about
     0.97, less than one noise width below the bar.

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
  - Limiting it to the sequential phase still slowed small graphs.
  - Limiting it to arrays of at least 32 MiB looked like it raised peak RSS in a 2-run probe; over 14
    pooled runs it did not. That variant is what finally worked (What Worked, item 10).
- **Removing result-free random-generator seedings per separator** (a generator constructed and seeded
  but never drawn from): -6% at 1 thread, but only -1.4% at 64 threads, twice (before and after the
  recursion fix), below the noise bar. At 64 threads the top separators and the sequential phase
  dominate, not the per-separator setup of small subproblems.
- **The top separator's cut enumeration has no set-only slack worth parallelizing.** On a 745k-node
  core (1.49M nodes in the split-node graph) the cutter that finishes last spends 85% of its 2.85 s in
  77 order-relevant augmenting searches, each visiting ~875k nodes (~36 ns per node); the set-only
  searches are 8.5%, path updates 7%. The 8 cutters take 2.35-2.85 s, so the slowest cutter's own
  geometry sets the bound.

- **Hop distances from a search of the original graph instead of the split-node graph.** The distances
  of a node's two halves follow from the original distance and its parity, with half the arcs to
  scan. That was -3% at 1 thread but only -2% at 64 threads alone. It was kept later as part of a
  pre-declared stack.
- **Constant factors of the sequential top-level searches.** Keeping the depth-first search state of
  the biconnected-component step in registers, and halving the random reads per non-tree arc, changed
  nothing (1.0006). These searches are bound by random memory accesses that the rewrite does not
  remove.
- **Back arcs by binary search in existing out-arc ranges** (no extra memory, about 2x faster at the top
  level): rejected because the deterministic one-thread peak grew on two graphs (item 16).

- **More concurrency in the top-level phase.** Some big components there run as tasks on workers.
  Giving those tasks the phase's per-thread settings shortens the critical path, by up to 127 ms
  before the core on one graph. Every variant raised the 64-thread peak:
  - with parallel sorts and small components ordered concurrently: +11-15 MB on four graphs;
  - with parallel sorts only: +15-30 MB median on three graphs;
  - with concurrent small components only: +19 MB median on one graph, 7 of 8 runs above the
    reference's maximum.
  A memory-only probe with 8 alternating pairs was enough to see this before spending time runs.
- **Removing more loads and stores from the augmenting search's per-arc loop.** The changes were:
  - the follow-arc test holds the flow's data pointer, the capacity and the direction by value;
  - the search copies its callbacks into locals;
  - the search hands the arc to the new-node callback instead of storing it on every arc.
  Together these cut 6% of instructions and 2.4% of cycles at one thread, but gave only 1.7% at
  64 threads, below the bar. At 64 threads this loop is a smaller share of the critical path.
- **The rest of the large separators' setup and post-processing.** Each piece is worth well under 1%;
  together, about 1% (pooled 0.989), and one graph's 64-thread peak grew by 36 MB (z = 2.2). The
  pieces were:
  - the source and target distance searches of each cutter in parallel (-25-40% cutter init, nothing
    on the largest separator);
  - a single-pass arc filter after a separator;
  - a per-node relabelling instead of relabel plus global counting sort, which was identical in a
    3000-case randomized test but no faster.
  What remains on the critical chain is the cutters' enumeration (70-90% of each separator) and the
  preorder DFS, whose output fixes the relabelling.

- **Pruning dead nodes in the augmenting search.** A node that cannot reach the target set can be
  skipped without changing the found path. The search visited such nodes for only 0.3-0.8% of its
  visits (exact live set recomputed for sampled searches), so the cost of the search is its fixed
  depth-first order, not dead regions.
- **Preparing several big top-level components one after another on the main thread** with
  parallel sorts and handing only their recursions to tasks: identical orders and lower peaks on two
  graphs, but +53 MB (z = 2.9) on the graph with 122 big components, whose remaining preparation now
  overlapped the largest recursion's peak.
- **Work outside the cutters of small separators.** Per-call fixed costs of separators with at most
  100 nodes were at most 4 of 60 µs; the rest is enumeration and real initialisation.

- **Fusing a failing search with the growth that follows it.** A proof showed that the failing
  forward search and the subsequent assimilated growth visit the same nodes in the same order, so
  one traversal can do both. A check build found 0 mismatches. But each growth adds only about 1.5
  nodes on average, so fusing saved nothing measurable (pooled 0.988 with an in-place post-separator
  filter).
- **Copy-free post-separator chain** (in-place arc filter, sort-free preorder relabelling, only with
  more than one thread): all graphs faster, memory neutral, but pooled 0.989. That chain is only
  3.5-7% of the span.
- **An explicit CSR of the split-node graph** shared by the 8 cutters of a large separator, filled
  from the implicit enumeration (same visit order). At 1 thread the enumeration got 1% faster and
  the build ate the gain. At 64 threads the enumeration got 6% slower. The implicit graph reads 4 bytes
  per arc plus two integer operations; the CSR reads 12. The implicit form is already the compact one.
- **Cheaper per-cutter state.** Construction proper is under 1% of the critical chain (bound 0.992).
  The rest is distance searches and geometric orders that the result depends on, and their bounds
  were 0.973 and 0.984 even if they cost nothing.

- **Fully branch-free pseudo-DFS** (fixed arc slots, stop test on every slot, adds through
  addresses chosen without branches): 56% fewer branch misses, 25% more cycles (item 36).
- **Parallel growth for failing forward searches**: exact prediction, but bound under 0.5% of the
  span (item 37).

## Experiment Data

After 88 experiments (18 kept), with bit-identical orders on all instances at 1 and 64 threads:

| Measure | Best vs. original |
|---|---|
| 64-thread geomean (14 pooled runs) | 0.45 |
| 1-thread geomean | 0.67 |
| 18M-node validation graph (64 threads) | 144 s → 72 s |
| Peak memory | 64 threads: lower on every instance (validation graph 14.6 GB → 8.2 GB); 1 thread: not higher on any instance |

Experiments 81-88: the branch-free selection in the augmenting search, stacked with a live-data
reduction (items 35 and 39), and a memory-only change that moves the graph arrays into the recursion's entry call (as in item 32). The remaining directions were bounded
before any code was written (items 36, 37 and 40).

After 80 experiments (15 kept):

| Measure | Best vs. original |
|---|---|
| 64-thread geomean (14 pooled runs) | 0.49 |
| 1-thread geomean | 0.71 |
| 18M-node validation graph (64 threads) | 144-150 s → 75 s |
| Peak memory | 64 threads: 7-30% lower on every instance (validation graph 14.6 GB → 8.3 GB); 1 thread: lower on every instance |

Experiments 71-80 adopted the live-data memory gate (item 29) and recovered the speed-ups that the
strict peak-RSS rule had blocked (items 30-33), plus two memory reductions (items 32 and 34).

After 70 experiments (10 kept):

| Measure | Best vs. original |
|---|---|
| 64-thread geomean (14 pooled runs) | 0.55 |
| 1-thread geomean | 0.71 |
| 18M-node validation graph (64 threads) | 150 s → 88 s |
| Peak memory | 3-17% lower on every instance (validation graph 14.4 GB → 10.1 GB) |

Experiments 51-70 were measurements and memory-limited attempts (items 20-28); none was kept, so the
numbers are those after 50 experiments. Two top-level and critical-path speed-ups (0.955 and 0.962
pooled) were discarded only for 64-thread peak growth through the schedule (items 21 and 27).

After 40 experiments the 64-thread geomean was 0.56 and the validation graph 89 s. Since then only
item 17 was kept; experiments 41-50 mostly showed which further concurrency costs peak memory.

After 30 experiments the 64-thread geomean was 0.62 and the 1-thread geomean 0.86. Since then the
gains came from the hot search's callbacks (item 13), a stack of two sub-threshold savings (item 14)
and the non-ordering work inside the timed region (item 15).

After 19 experiments the 64-thread geomean was 0.83 and the validation graph 118 s; the rest came
from removing late returns in the recursion (item 9) together with huge pages for the arrays that
glibc always maps fresh (item 10).

The A/A noise of the 64-thread geomean was about ±2%; single instances vary by ±5-10% at 64 threads.

## Environment

AMD EPYC 7702P (64 cores), Linux 6.8, glibc 2.39, GCC, TBB 2020.3, THP in `madvise` mode.
