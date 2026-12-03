# Shrinking a bucket-placement minimal perfect hash function under strict query and construction limits

## Problem

Reduce the space (bits per key, geometric mean over 7 key sets: random 64-bit
integers 10^6..10^9 and random strings 10^6..10^8) of PHastR, a PHast-style
minimal perfect hash function (8-bit seed per bucket, expected bucket size 4.25,
four layouts, slices of 1024 slots, bumped buckets go to smaller levels whose
outputs are remapped to the free slots of the first level through an
Elias-Fano sequence). Hard constraints: no construction slowdown (+0.5% geomean
with 1 thread), no query slowdown (loop/batch/pass/latency, 1.5-3% geomean),
no space growth on any instance. Baseline: 1.946 bits/key.

## What Worked

- **Measure the space breakdown first.** 97% of the space was the first-level
  seeds (8 bits / 4.25 keys = 1.882 bits/key); remap and following levels
  together were only 0.06 bits/key. This bounds every non-seed idea at a few
  tenths of a percent and tells you where to look.
- **Look for edge effects with a histogram of free slots.** Outputs of bumped
  keys are exactly the free slots of the first level, so their histogram is
  free to compute. Slots within one slice length of the ends of the output
  range were free 9x more often than in the bulk (low demand: fewer slices
  reach them). On small following levels (a few thousand keys with 1024-slot
  slices) this is a third of all slots: capping the slice length of following
  levels at an eighth of their output range saved 0.1% on 10^6 keys at zero
  query cost (kept).
- **Map the Pareto front with a cheap space tool before committing.** One
  binary that builds the function with given parameters and prints bits/key,
  bump share and build time made it possible to scan seed width (6-9 bits),
  slice length, layouts, bucket size, cost-function origin, window size and
  priority weights in minutes. Result: the defaults sat on the constrained
  front; 9-bit seeds would save 3.7% but cost 45% construction.
- **Screen the query cost of a format change separately from the change.**
  Adding only the decode (or a never-taken wrap) to the query path and running
  the benchmark on a subset answers "can this ever pass?" in two minutes.

## What Didn't Work

- **Larger bucket size** (4.3, 4.35, 4.4): seeds shrink, but each extra bumped
  key costs ~80-100 ns in the query (branch misprediction + second hash +
  second-level seed + Elias-Fano select), so batch/pass limits fail.
- **PDEP-free select** in the Elias-Fano remap: PDEP is microcoded on AMD Zen 1/2
  (~250 cycles) and was 62% of the slow path; a broadword select saved ~20 ns
  per bumped key, not enough. It also moved the binary layout (see below).
- **Packed 9-bit seeds** (generic bit-field vector, 7 seeds per aligned u64,
  9 bytes per 8 seeds): loop queries +40..100% in cache. The first-level query
  is a pure latency chain hash -> seed load -> position; any instruction between
  seed load and position (even one compare-and-subtract for wrap-around slices:
  +19% loop) is paid in full. Only byte seeds pass.
- **Fewer bumps at a larger bucket size** via construction effort: retuned
  priority weights (-0.8% bumps), a 512-bucket window (0%; the window saturates
  at one slice span of buckets, ~240; smaller windows are much worse), power-law
  costs instead of log-distance (worse), one-step eviction of a smaller
  obstructing bucket (-6.5% bumps for +25% construction). Re-placing bumped
  buckets after the sweep can never succeed (occupancy only grows).
- **Last-level tuning** (range slack, bucket size, threshold): +-0.0001 bits/key.

## Pitfall: code layout

A change that added a 2 KB lookup table to .rodata shifted all of .text by
0x870 bytes; an unchanged, byte-identical string batch-query loop then ran
16% slower (12.8 vs 14.9 ns), reproducibly across 5 binaries, keyed only on its
address. When a per-instance regression is far too large for the change, compare
function addresses (`nm -S`) between binaries before blaming the algorithm; do
not "fix" it with alignment hacks aimed at the benchmark loop.

## Experiment Data

| exp | change | bits/key (geomean) | verdict |
|---|---|---|---|
| 001 | baseline | 1.94639 | - |
| 002 | bucket size 4.3 | -0.62% | discard (batch +3.1%) |
| 003 | broadword select + bucket size 4.35 | -1.13% | discard (batch/pass, layout) |
| 004 | one-step eviction | -0.2% | discard (build +25%) |
| 005 | slices <= m/8 on small following levels | -0.03% (-0.1% on 10^6) | keep |
| 006 | wrap-around slices (query screen) | (-0.47% on 10^6 possible) | discard (loop +19%) |
| 007 | last-level parameters | +-0.005% | discard |
| 008 | 9-bit packed seeds | -2..-3.8% | discard (loop +40..100%) |
| 009 | drop duplicate remap entries | <= -0.07% | not pursued |
| 010 | fewer bumps at bucket size 4.4 | needs -40% bumps, best -0.8% | discard |

## Environment

Rust, AMD EPYC 7702 (Zen 2), 1-64 threads, keys 10^6-10^9.
