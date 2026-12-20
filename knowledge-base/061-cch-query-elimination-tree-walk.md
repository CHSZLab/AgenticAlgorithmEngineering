# Faster customizable contraction hierarchy (CCH) queries: elimination-tree walk, branch-free relaxation, and peak-memory pitfalls

## Problem

Point-to-point shortest-path queries with path unpacking on a customizable contraction hierarchy (Rust, rust_road_router), measured with the query experiment of a published CCH benchmark suite: random source/target pairs, average query time, two metrics (travel time, geo distance), with and without perfect customization (which removes arcs that are on no shortest path). Road graphs from about 100k to 18M nodes. The query is two elimination-tree walks (forward and backward), each settling every ancestor of its start node in rank order and relaxing all of that node's upward arcs. There is no priority queue. After that, the shortcuts on the path are unpacked.

Hard constraints: distances, unpacked paths and the search-space statistics (walked nodes, relaxed edges) must stay bit-identical; only the library may change; peak RSS must not grow; customization must not get slower.

Score: geometric mean over instances, metrics and feature sets of the query time relative to the baseline.

## What Worked

1. **Give the relaxation loop `noalias` slices (-12%).** The walk relaxed edges through `&mut self` fields (`Vec`s for distances and parents). LLVM reloaded the `Vec` pointer and length on every edge because a store to `distances[head]` might alias them. Moving the edge loop into a free helper function that takes `&mut [Weight]` and `&mut` parent storage as separate arguments let LLVM hoist the loads out of the loop. This is a general Rust pattern: hot loops over `self` fields often get better code when lifted into functions with explicit `&mut` slice parameters.

2. **One induction variable over pre-truncated slices (-6% on top; up to -24% on the largest graph without perfect customization).** The CSR adjacency iterator zipped `head[range]`, `weight[range]` and an edge-id counter. That gave three induction variables and per-element bounds checks. Using `let head = &head[..range.end]; let weight = &weight[..range.end]; range.map(|e| (head[e], weight[e], e))` lets LLVM prove all accesses in bounds with a single compare at slice creation. The edge id comes for free as the loop index. The walk step went from 133 to 109 instructions.

3. **Branch-free relaxation with distance and parent edge packed in one u64 (-20% query time vs the previous best, all 34 configs faster).** First prove where the misses are. AMD IBS op sampling showed 73% of the remaining branch mispredicts came from the `if new_dist < dist[head]` compare, at a 6.8% mispredict rate per edge. Only about 11% of relaxations improve, at unpredictable positions. Event-based `branch-misses` sampling had too much skid to attribute them. A diagnostic probe with `dist[head] = min(..)` and no parent store cut cycles per walked node by 29%, which gives an upper bound.

   The parent can't simply be dropped, though. An earlier branch-free attempt that selected the distance and the parent separately was **28% slower**. Every edge then wrote the distance unconditionally and did an 8-byte load, select and store into a second (parent) array: two cache lines per relaxation. The version that worked packs `slot = (edge_id << 32) | dist` per node. The update is one 8-byte load, one `cmp` + `cmov`, and one 8-byte store to the line that was already loaded. Resetting a node writes only the distance half, so the parent edge survives until path reconstruction. Parent *nodes* are not stored at all: they are the tail of the parent edge. A CCH already keeps per-arc tail arrays for unpacking, so the lookup is O(1). A binary search on `first_out` also works, but it made unpacking 7-19% slower.

   Counters per walked node: 234 -> 180 cycles, 3.6 -> 0.8 branch misses, 479 -> 639 instructions. More instructions, fewer cycles: the loop was mispredict-bound, not issue-bound.

4. **Explicit-stack path unpacking without an n-sized scratch array (-20% unpacking time, query live memory 24n -> 16n bytes).** The original unpacking rewrote an n-sized parent-pointer array in place, splitting shortcut (u, v) into (u, m), (m, v) until only original arcs were left. Instead, push the hierarchical path as (tail, head, edge) segments on a reused `Vec` and pop/unpack depth-first, emitting nodes straight into the output path. The node order is identical, it needs no recursion (so there is no stack-overflow risk from deep shortcut nesting), and the n-sized `(NodeId, EdgeId)` array is gone.

## Experiment Data

Score = geomean of query time vs baseline unless marked "vs best". Non-Europe numbers are from 3 rounds; the keeps include Europe and 5 rounds. Final result: 0.666 of the baseline query time (Europe included), unpacking 0.79, customization unchanged.

| Exp | Change | Score vs baseline | Status |
|-----|--------|-------------------|--------|
| 002 | branch-free relaxation, separate parent select/store | 1.281 (filter) | discard |
| 003 | relaxation helper with `&mut` slices (noalias) | 0.883 | keep |
| 004 | force-inline walk step into the query loop | 1.081 (filter) | discard (register spills) |
| 005 | single first_out range check per node | 0.997 | discard (noise, layout) |
| 006 | locals for merge-loop counters | 1.050 (filter) | discard (layout) |
| 007 | one induction variable over truncated slices | 0.829 | keep |
| 008 | keep next node as an `Option`-like sentinel | 0.993 (filter) | discard |
| 009 | u64 (dist, parent edge) slot, cmov relaxation | 0.666 (non-Europe) | discard: query RSS +0.7% on one config (live heap equal) |
| 010 | 009 + explicit-stack unpacking, O(1) arc tails | 0.666 (incl. Europe, 5 rounds) | keep, after the ruling that peak-RSS growth from allocator placement or output length is allowed if the live heap high-water does not grow |
| 011 | 010 with the slots in the old buffers (same allocation sizes, order, addresses) | 0.675 | discard: query RSS +0.12% on one config from the longer printed timings |
| 012 | merge loop: walks in an array, branch-free side choice | 1.009 (filter) | discard |
| 013 | prefetch the arc range of the next ancestor | 1.002 (filter) | discard (-3.8% cycles/node at distance 1, +4.1% at distance 2) |
| 014 | cmov relaxation on the separate distance/parent arrays | 1.032 vs best | discard (nodef +10%; the filter, 0.940, missed it) |
| 015 | parent as u32 arc id only, 8n bytes less | 0.997 vs best (filter) | discard: unpacking +16% (one dependent load per path step) |
| 016 | merge loop: disjoint walk parts one after the other, common part in lockstep | 1.025 vs best (filter) | discard |
| 019 | interleaved (head, weight) copies for the walks | 0.997 vs best (filter) | discard |
| 020 | memory-only: u32 offsets in a Vecs container, exact capacities, lazy reversed graph, exact-size perfect rebuild | 0.999 vs best | discard (see below) |

## What Didn't Work

- **Branch-free relaxation that stores distance and parent separately.** Unconditional stores to two arrays cost more than the mispredicts. Pack them, or don't do it.
- **Force-inlining the walk step into the merge loop.** The larger function spilled registers inside the edge loop (+8%).
- **Micro-changes of a few instructions outside the edge loop** (merge-loop locals, one range check, sentinel-encoded `Option`). The effect was smaller than the noise from where the edge loop ends up relative to 64-byte boundaries, which moves with any code change. Record the hot-loop address mod 64 and size for both binaries before trusting a result below about 1%.
- **Interleaving head and weight into one array of pairs.** The original arrays must remain (public API, customization), so the copy only adds memory.
- **Running the two walks in lockstep or merging their memory streams.** Both walks' arc reads are independent, so the out-of-order core already overlaps their cache misses (memory-level parallelism). Running one walk's disjoint part first and then the other (exp 016) cut 8 instructions and 0.19 mispredicts per walked node but cost 10% more cycles on the largest instance. Interleaved (head, weight) copies of the arcs (exp 019) cut L2 misses per walked node by 12% but cycles rose 5.8%: head and weight lines were already fetched in parallel. Before restructuring for locality, count misses *and* cycles per walked node; fewer misses do not help when they were overlapped anyway.
- **Software prefetch of the next ancestor's arcs.** Helps at distance 1 on one instance, hurts at distance 2; overall noise.
- **Pruning ideas that change the search-space statistics** (measured with a counting replay of the query, not implemented). Skipping relaxations with d(u)+w >= best meeting distance would skip 8-19% of relaxed edges. Skipping INFINITY-weight arcs would skip 0-3%. Stopping the walk early would skip 1.6-2.8% of walked nodes. In a branch-free loop over unsorted arcs, skipping single arcs saves only the store, so the expected gain is about 1-3%. Pruning before the two walks meet is useless, because the best meeting distance stays infinite until the lowest common ancestor in the elimination tree.

## Pitfalls in Measuring Peak Memory

Peak RSS can grow while the live heap shrinks. In this benchmark the peak RSS was reached at the end of the run (result output), not during the queries. Replacing four arrays (4n, 4n, 8n, 8n bytes) by three (8n each), or by two, changed glibc's placement. One graph then showed +0.2..0.7% peak RSS, consistently across rounds, while an LD_PRELOAD live-heap tracker showed equal or lower live high-water on every instance. Under the tracker, or with a different parent process, the RSS difference even flipped sign. If the rule is "peak RSS must not grow", decide up front how allocator-placement effects are treated, and always report the live heap next to RSS.

Where the peak sits matters more than array sizes. Traced with an LD_PRELOAD allocator hook that records backtraces (attributed to source lines with addr2line):

- Small graphs (100k nodes, 1M queries): the peak is in the result output (a per-query report tree of about 630 B per query plus the final JSON string), not in the search. Query-side reductions can not show there; "unchanged" is the expected result.
- Mid-size graphs (2-3M nodes): at the end of the query loop. Graph and CCH data dominate, the report tree is nearly half; the query's own arrays are 2.5%.
- Europe without perfect customization: a transient in the separator-tree construction. With perfect customization: the rebuild, where full-size perfect arrays coexist with the basic ones.
- Customization at 64 threads: per-thread n-sized workspaces (about 1.5 KB per node) are 85% of the live high-water; on Europe an estimated 78 of 90 GB. That is a target for customization work, not for queries.

Memory-only changes are risky under a strict "not slower" rule (exp 020). Narrowing a container's offsets from usize to u32 (checked conversion) and allocating exact capacities cut the query-phase peak RSS on the mid-size and large graphs by about 5% with identical query loop machine code. But:

- Building the reversed graph lazily (only changes *when* it is allocated) slowed the no-perfect-customization queries by 1.3% (worst config +3%). Bisection put the whole loss on that item. The query loops were byte-identical, so the cause is the new allocation order and placement of the query-time arrays. Restoring the old order on purpose would be placement steering.
- Allocating the parallel perfect rebuild's arrays at exact size up front, instead of full size and truncate, made customization 2% slower and raised the customization peak RSS by 15%.
- The remaining two items still moved one small-instance config (6 ms per query) by +1.8% in all five rounds, beyond the 1.5% per-config bar.

Bisect memory changes one commit per item, and run the customization gate for every item that touches construction or customization.

## Benchmarking Notes

- **Cheap filter first.** A filter tool that customizes once and repeats a smaller set of queries on three instances predicted the benchmark ratio within a few percent for all large effects. Filter gains below about 0.6% were not worth a multi-hour benchmark.
- **The filter must span the instances' arcs per walked node.** A filter on three graphs with 33-36 relaxed arcs per walked node predicted 0.940 for a change that was 10% slower without perfect customization on denser graphs. Adding a graph with 67 arcs per walked node (and a dense European one at 64) made the filter catch it. Running the filter concurrently (6 jobs on the benchmark's cores, with filler jobs) also matches the benchmark's memory-bandwidth conditions better than a lone run.
- **Parallel benchmark mode.** Run the variants of one config concurrently, pinned to cores in different L3 domains, rotate core assignment by round, and take ratios within each concurrent group. This reproduced the sequential best-vs-baseline ratio (0.834 parallel vs 0.835 sequential) at several times the throughput. The noise bar was raised from 0.5% to 0.6%.

## Environment

Rust nightly (2022), AMD EPYC 7702P (Zen 2, 64 cores, 16 L3 domains), queries pinned to one core, customization on 64 threads. Road networks from about 100k to 18M nodes: US states, European countries, and a DIMACS-style Europe graph. Nested-dissection orders were fixed and given.
