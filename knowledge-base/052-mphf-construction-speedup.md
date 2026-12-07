# Faster construction of a bucket-placement MPHF with bit-identical output

## Problem

Single-thread construction time (ns/key, geometric mean over 10^6..10^9 u64 and string keys)
of a PHast-style minimal perfect hash function in Rust: keys are hashed to 64-bit signatures,
grouped into parts, distributed into buckets, and a sweep assigns each bucket the seed of
minimum cost whose slots are all free (a bit set of used slots, rotations of rings of 64 slots,
a fixed-point log-distance cost). Constraints: bits/key may not grow, query times and 64-thread
construction may not regress (per-instance and geomean limits), the hash of the keys may not
change, and the function should stay bit-identical. The build was instruction-bound (IPC 2.35,
~770 instructions/key). Session 3 of a series (space, query, construction).

## What Worked

All kept changes produced a bit-identical function (checked by a digest of the values of all
keys), which made screening cheap and the keep decision purely about time.

1. **Prune candidates by monotonicity, with a carry trick** (-10.4%). Within one layout the cost
   grows with the rotation except where some key wraps around the end of its slice, so only the
   first free rotation after each wrap point can be optimal. With rotations as a 64-bit mask
   `free` and the wrap points as `bounds` (bit 0 set), the candidates are
   `((~(free|bounds) + ((bounds & ~free) << 1)) & free) | (bounds & free)`: one add replaces
   evaluating every free rotation.
2. **Pairwise cost loop with dummy padding** (-3.4%). The trip count of the loop summing
   per-key costs varies with the bucket size (about 4.3 keys), which costs branch misses. Padding
   to an even number of keys with a dummy key that reads zeros appended to the lookup table and
   summing pairs gives fewer, more predictable iterations and more ILP. Integer costs keep the
   result exact.
3. **Local raw-pointer cursors in scatter loops** (-2.7% in grouping, -1.5% in the bucket
   distribution). A scatter that keeps its write positions in a `Vec` (or slices behind a `Vec`)
   makes LLVM reload the vector, the buffer pointer and the bounds from the stack for every
   element, because the stores might alias them. Fixed-size stack arrays of `*mut u64` for next
   and end, whose address does not escape, keep everything in registers.
4. **Locality instead of random access for a filter pass** (-2.9%). Finding the keys of failed
   buckets by walking signatures in key order read many regions at once and a bit vector at
   random; scanning each region sequentially (its buckets share one part, so the bit-vector words
   stay in cache), then turning per-part ranks into key indices with one pass over a byte per
   key, gives the same indices in the same order.

## What Didn't Work

- **Loop fission of hash and scatter** (blocks of 64 signatures into a stack buffer, then
  scatter): -11% on u64 keys (inline AES-based hash whose closure environment was reloaded after
  every store, serializing the next hash), but +2.5..3.3% on string keys (long, outlined hash:
  the extra buffer pass is pure overhead). Discarded on the per-instance limit: an
  improvement for one key type must not cost another; next try is removing the reloads without
  fission (capture by value, local copy of the closure).
- Earlier, several of the kept changes were rejected under a harness whose query binary shared
  code with the construction: code-placement changes plus ASLR made one query metric bimodal.
  Splitting construction and query into separate binaries (byte-identical query `.text`) and taking
  the minimum over 3 query processes removed the false negatives; re-measured, all were kept.

## Experiment Data

| exp | change | build_t1 vs previous best | status |
|---|---|---|---|
| 002 | group scatter: local raw-pointer cursors | -2.7% | keep |
| 006 | candidate pruning with the carry trick | -10.4% | keep |
| 007 | bumped keys by sequential region scans + rank pass | -2.9% | keep |
| 008 | pairwise cost loop with dummy padding | -3.4% | keep |
| 009 | distribute: local raw-pointer cursors | -1.5% | keep |
| 010 | hash/scatter loop fission | u64 -11%, str +3% | discard |

Baseline to best after 10 experiments: build_t1 x0.811 (geomean of 7 instances), 64-thread build
x0.90, queries and bits/key unchanged.

## Environment

Rust (stable), AMD EPYC 7702P (Zen 2), one thread pinned, memory bound to one NUMA node;
3 full runs per candidate with a fixed per-instance/geomean keep rule; an idle guard repeats runs
disturbed by other users.
