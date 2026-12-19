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

Score = geomean of query time vs baseline. Non-Europe numbers are from 3 rounds; the keeps include Europe and 5 rounds.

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
| 010 | 009 + explicit-stack unpacking, O(1) arc tails | 0.662 (non-Europe) | discard: query RSS +0.16/0.26% on one config, live heap equal or lower everywhere; pending a ruling on allocator-placement RSS |

## What Didn't Work

- **Branch-free relaxation that stores distance and parent separately.** Unconditional stores to two arrays cost more than the mispredicts. Pack them, or don't do it.
- **Force-inlining the walk step into the merge loop.** The larger function spilled registers inside the edge loop (+8%).
- **Micro-changes of a few instructions outside the edge loop** (merge-loop locals, one range check, sentinel-encoded `Option`). The effect was smaller than the noise from where the edge loop ends up relative to 64-byte boundaries, which moves with any code change. Record the hot-loop address mod 64 and size for both binaries before trusting a result below about 1%.
- **Interleaving head and weight into one array of pairs.** The original arrays must remain (public API, customization), so the copy only adds memory.
- **Pruning ideas that change the search-space statistics** (measured with a counting replay of the query, not implemented). Skipping relaxations with d(u)+w >= best meeting distance would skip 8-19% of relaxed edges. Skipping INFINITY-weight arcs would skip 0-3%. Stopping the walk early would skip 1.6-2.8% of walked nodes. In a branch-free loop over unsorted arcs, skipping single arcs saves only the store, so the expected gain is about 1-3%. Pruning before the two walks meet is useless, because the best meeting distance stays infinite until the lowest common ancestor in the elimination tree.

## Pitfalls in Measuring Peak Memory

Peak RSS can grow while the live heap shrinks. In this benchmark the peak RSS was reached at the end of the run (result output), not during the queries. Replacing four arrays (4n, 4n, 8n, 8n bytes) by three (8n each), or by two, changed glibc's placement. One graph then showed +0.2..0.7% peak RSS, consistently across rounds, while an LD_PRELOAD live-heap tracker showed equal or lower live high-water on every instance. Under the tracker, or with a different parent process, the RSS difference even flipped sign. If the rule is "peak RSS must not grow", decide up front how allocator-placement effects are treated, and always report the live heap next to RSS.

## Benchmarking Notes

- **Cheap filter first.** A filter tool that customizes once and repeats a smaller set of queries on three instances predicted the benchmark ratio within a few percent for all large effects. Filter gains below about 0.6% were not worth a multi-hour benchmark.
- **Parallel benchmark mode.** Run the variants of one config concurrently, pinned to cores in different L3 domains, rotate core assignment by round, and take ratios within each concurrent group. This reproduced the sequential best-vs-baseline ratio (0.834 parallel vs 0.835 sequential) at several times the throughput. The noise bar was raised from 0.5% to 0.6%.

## Environment

Rust nightly (2022), AMD EPYC 7702P (Zen 2, 64 cores, 16 L3 domains), queries pinned to one core, customization on 64 threads. Road networks from about 100k to 18M nodes: US states, European countries, and a DIMACS-style Europe graph. Nested-dissection orders were fixed and given.
