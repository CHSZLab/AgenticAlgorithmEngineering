# Faster queries of a bucket-placement minimal perfect hash function, and measuring them on a shared many-core machine

## Problem

Query time of a bucket-placement minimal perfect hash function (Rust; PHast-style: hash the key,
multiply to get a bucket, read an 8-bit seed, compute the slot from the seed and bits of the
signature; keys whose bucket has seed 0 go to further levels and a remapping Elias-Fano sequence).
Metric: nanoseconds per query in a loop of independent queries on consecutive keys, one thread,
geometric mean over 7 instances (64-bit keys and random byte strings of 10-49 bytes, 10^6..10^9
keys). Hard limits: no growth of space (bits/key), construction time, construction memory, other
query metrics; the hash function of the keys was fixed; a kept change had to gain more than 3% of
the geometric mean, decided on exactly 3 full runs against 3 runs of the best version.
Machine: AMD EPYC Zen 2 (64 cores, 224-entry reorder buffer), shared with other users.

## What Worked

- **Count the integer register writes and the macro-ops per query, not the latency of the chain.**
  On instances far larger than the L3 the loop is memory bound but limited by how many queries fit
  in flight: time ~ DRAM latency / (queries in flight). Dispatch-stall counters (Zen 2:
  `de_dis_dispatch_token_stalls1.int_phy_reg_file_token_stall` vs
  `de_dis_dispatch_token_stalls0.retire_token_stall`) showed what bounds the window: the integer
  physical register file stalled dispatch in 82% of cycles, the ROB was never full. Every
  instruction in flight that writes a GPR holds a physical register until a later write of the same
  register retires, independently of whether it depends on the load. In the 26-instruction loop
  (~16 GPR writes + 3 flag-only writes, ~23 macro-ops) both bounds give ~9 queries in flight.
  Hence: removing 2 instructions that each write a register (a timing-only experiment) gave 9-12%;
  replacing `mov`+`shl` with `shlx` gave nothing, because the eliminated `mov` frees a ROB slot (not
  binding) but no physical register (binding).
- **Constants instead of loaded parameters in the slot computation** (shift amount, scale and
  slice mask as compile-time constants when the structure uses the default parameters, with a
  flag tested once per loop): fewer instructions and fewer live registers; kept, -5% together with
  huge pages for the seed array.
- **Transparent huge pages for the randomly accessed array** (`madvise(MADV_HUGEPAGE)` then
  `MADV_COLLAPSE` on the 2 MiB-aligned interior, best effort, no copy): the seed array of 10^9 keys
  needs ~120 TLB entries instead of ~60,000; -9% on the largest instance; latency of dependent
  queries -10%. Check `AnonHugePages` of the mapping in `/proc/self/smaps` to verify it happened.
- **Inline the out-of-line key hash into the query loop** (`#[inline(always)]` on the slice-hashing
  trait impl, attribute only; signatures verified bit-identical on every key and edge cases by a
  separate tool): the call, argument moves and stack reloads of the structure's constants after
  the call disappear; string queries -6..-9%. (Fell just short of the 3% geomean rule alone.)

## What Didn't Work

- **Avoiding microcoded PDEP (Zen 1/2) in select-in-word** for the rare keys that go through the
  Elias-Fano remap: 4-12% faster on instances that fit in cache, but consistently +7% on the
  10^9-key instance (+300 ns per remapped key), with a table-free broadword variant too. A
  *faster* cold path made the memory-bound loop slower; measure the largest instance in every
  candidate, even for cold-path changes.
- **More or fewer layouts / other slice lengths** to make the slot computation cheaper: every
  alternative encoding of the seed cost space (bits/key +0.25%..+6%) and construction time.
- **Translation instead of rotation within the slice**: same number of dependent uops (an LEA
  cannot add three registers); check the generated code before running anything.
- **Huge pages for the small secondary arrays**: no measurable effect.
- **Buying a shorter slot computation with space slack elsewhere** (a larger expected bucket size
  saves bits/key and was spent only on space so far). Only two encodings remove a seed-dependent
  uop, and both lose (one 10^7-key instance, 1 thread; current: 4 rotated layouts, 5 uops after
  the seed load, 1.9453 bits/key, 0.53% keys to further levels, 84 ns/key construction):

  | encoding (uops after the seed load) | bucket size | bits/key | keys to further levels | construction ns/key |
  |---|---|---|---|---|
  | 4 rotated layouts (5) | 4.25 | 1.9453 | 0.53% | 84 |
  | 1 layout, rotation only (3) | 4.25 / 4.5 / 5.0 / 5.5 | 2.061 / 2.000 / 1.954 / 1.976 | 1.8 / 2.3 / 4.1 / 6.6% | 103 / 95 / 88 / 86 |
  | 64 overlapping layouts, shift by seed mod 64 (4) | 4.25 / 4.4 / 4.5 | 1.958 / 1.944 / 1.945 | 0.65 / 1.2 / 1.7% | 408 / 384 / 379 |

  Every shorter chain multiplies the slow-path keys (each 0.5% of them costs ~13% on the smallest
  instance) or the construction time (the search tests 64 rotations per word with 4 layouts, only
  4 with 64). 2/8/16 layouts keep 5 uops. Count uops from the asm and measure space before
  writing code: all of this was decided without a single benchmark run.
- **Fewer slow-path keys at equal space**: at a fixed bucket size, space = seeds of the first level
  (fixed) + a cost per slow-path key, so space is monotone in the slow-path keys, and weights
  tuned for space already minimize them. Smaller buckets give fewer slow-path keys but more
  bits/key (4.2: 0.46% keys, +0.8% bits/key). Evicting a small recently placed bucket to place a
  bumped one cut them by only 0.8% at +4% construction time.
- **Resolving slow-path keys with one access** (direct positions, or placing the next level's keys
  straight into the holes of the first): the Elias-Fano remap costs 9.85 bits per remapped key,
  close to the entropy of the hole positions (log2(e*m/holes) ~ 9.4 bits); direct positions need
  >= 14.5 bits even with per-block bases, and a hole placement with 8-bit seeds sees on average
  1.36 candidate holes per key (26% none) but needs > 72% of the keys placed to break even.
  When a structure is already near its entropy, faster access needs space.
- **Query paths of other MPHFs**: PtrHash/PTHash pilot hashing (h xor pilot*C, fast reduce) has
  the same 5 seed-dependent uops (imul, xor, a 2-uop mulx, compare) and needs an average bucket
  size >= 4.11 just to pay for 8-bit pilots at 1.945 bits/key, which pilot search without slices
  does not reach; PHOBIC's interleaved coding and Consensus trade query work for space. The
  bucket and slice-start products cannot be merged either (deriving the slice from the bucket
  needs 2-3 uops vs one 2-uop mulx, or a power-of-two ratio that costs +4.7% space).
- **Offloading the slot arithmetic to vector registers** to relieve the integer register file
  (inline asm; with intrinsics LLVM scalarized most of it back): integer writes per query 10 -> 6
  in the structure's part, and the register-file stall vanished, but the ROB became full in 76% of
  cycles (the domain moves are extra instructions): no gain on the large instance, +15-24% on the
  small ones (crossing latency, which would also break a latency limit). When two window resources
  are balanced, only instructions removed *together with* their register write help.
- **Repairing the first level after the sweep** (prototype on 10^7 keys: move a blocking bucket into
  a hole, depth 1 or 2, or bump smaller blockers instead): at most -0.32% slow-path keys at +11-33%
  construction time. Only 60 of 1354 single-key blockers could move into a hole: the holes left by
  a greedy sweep are not random free slots but the hardest-to-reach ones (every key that could
  reach them had no compatible seed), and every seed of a bumped bucket was blocked by at least as
  many keys as it had. A 30-minute simulation on the built structure settled this before any
  library change.
- **Field layout / inlining of the dispatch for string keys**: in the string loop all reloads were
  L1 hits on the loop's own stack frame; a static shape fixed by type parameters was blocked by
  the public API and by the serialized types that the tests spell out. Check what the reloads
  actually read before reorganizing data.

## Measurement Lessons (transferable)

- **Idle-machine guard.** On a shared many-core machine, wait until other users' processes use
  < 0.3 cores for 30 s, sample during the run (once per second, pinned to a far-away core), and
  declare the run invalid (repeat it) if foreign use exceeds 1 core at any point. The decision
  must depend on load only, never on the result. Log vmstat events and the CPU clock as well.
- **Measure current CPU use, not `ps %CPU`.** `ps` reports the lifetime average: a stopped job
  that once ran hot still shows a high %CPU. Use deltas of `/proc/<pid>/stat` utime+stime
  (or `top -b -n 2`), and count only other users' processes.
- **Per-process speed levels.** Memory-bound loops ran at discrete levels (e.g. 21.3 vs 23.8 ns,
  16.8/17.8/18.6/20.1 ns) that persist for a process or switch between rounds, independent of code
  placement (shifting the loop by 1-60 bytes changed nothing), clock, huge-page coverage and
  foreign load. One slow-level process among 3 runs moves a 7-instance geomean by ~1%, so
  decisions near a fixed threshold are noisy: fix the number of runs in advance, never add runs
  depending on the outcome, and compare per-run rounds to see level switches.
  Interval hardware counters (perf stat -I over the query phase only) located the cause: the
  levels correlate only with the L2 hardware prefetcher request rate (0.40 per query in the fast
  level, 0.44-0.49 at +2 ns, 0.53 at +5 ns) while demand DRAM refills stay equal (1.02 per query);
  NUMA balancing off and full huge-page coverage did not prevent it. A code change can shift how
  often a process falls into a slow level (a faster cold path did), so a gain in the fast level
  alone is not a gain.
- **Profile in the benchmark's configuration.** A profiling tool that built the structure with 64
  threads got twice the slow-path keys (1.09% vs 0.56%) of the benchmark's 1-thread build, which
  overstated the gain of slow-path optimizations by 2x.
- **Upper bounds first.** Making the slow path return at once (wrong results, timing only) bounded
  all slow-path work to -4% geomean before writing any of it.

## Experiment Data

Loop query time, geometric mean over 7 instances, 3 runs each: baseline 12.79 ns; start of the
session 12.89 ns; best kept 12.07 ns (-5.6% vs baseline). 23 experiments: 1 kept, 9 discarded
after measurement, screening or prototype, 9 rejected by analysis (uop counts, space measurements,
entropy bounds, instruction audit), 4 measurement or profiling only. After the first kept change, no idea that respected the
space and construction limits shortened the per-query work; the remaining cost is the fixed key
hash, two 64x64 products, the seed load and five dependent uops.

## Environment

Rust (stable, thin LTO, target-cpu=native), AMD EPYC 7702P (Zen 2), Linux 6.8, THP in madvise mode,
one NUMA node, query thread pinned to one core.
