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

5. **Huge pages for buffers written once** (-6.5% single thread, -22% with 64 threads). The
   user-space profile was flat, but `time` showed a tenth of a build in the kernel: one page
   fault per 4 KiB of large zeroed buffers (signatures, part bytes, seeds, used-slot set), with
   transparent huge pages in `madvise` mode. `madvise(MADV_HUGEPAGE)` on each buffer of at least
   4 MiB right after allocation (via a plain `extern "C"` declaration, no new dependency) cut
   system time per build from 0.66 s to 0.11 s. Parallel faults contend in the kernel, so the
   multi-threaded build gained the most. Peak memory grows only by untouched slack sharing a
   huge page (a few MB).
6. **Capture by value and small register blocks in a hash-and-scatter loop** (-4.8%, then
   -2.5%). Closures that capture the key slice and the seed by reference force a reload of
   them after every scattered store (possible aliasing), which also serializes the next hash.
   Capturing by value and working on local copies of the closure and of the geometry removes the
   reloads; computing the hashes of 4 keys into a register array before scattering them lets
   them overlap. This helps both inline hashes (u64) and long outlined ones (strings), unlike a
   64-entry memory buffer.
7. **SIMD across a small fixed dimension** (-3.5%). The 4 layouts of each key map onto the 4
   lanes of an AVX2 register: offsets, ring positions, the occupancy words, a 128-bit funnel
   shift and a rotation, with variable shifts (counts of 64 give 0, which the scalar code needed
   anyway). Runtime detection with a scalar fallback (verified bit-identical by forcing it), no
   compiler-flag change. On Zen 2, 8 scalar loads assembled into vectors beat 2 gathers by 2x.
8. **Fixed-depth reductions instead of variable scans** (-1.8%, -1.2%). Taking the maximum of
   16 priority-queue heads with a reduction tree (sentinel keys for empty queues; keys are
   unique, so the choice is the same), and accumulating per-layout bit sets in local arrays
   instead of read-modify-write of run-time-length vectors.

9. **Fold index arithmetic into a lookup table** (-4.9%). The innermost cost loop computed, per
   key and candidate rotation j, `table[(d>>32) + (((x+j) & (n-1)) << t)]`. Laying the table out
   as one row per possible first-slot distance (about 23) times 2n columns, column y holding the
   value for y mod n, turns this into `table[key + j]`: load, add, load, add. The table grew from
   8.6 to 12 KB; only the rows in use are touched. Do this where a loop is really issue-bound
   (here IPC about 2.8).
10. **Stop reinitializing per-item buffers** (-1.9%). Clearing and resizing four small `Vec`s
    per bucket was about 10% of the sweep's instructions in generic code; keeping their length
    and writing only what is needed removed it.
11. **Size reserved slack to the number of regions** (peak -3 MB at 10^8 keys, -10 MB at 10^9).
    With huge pages, reserved-but-never-written slack inside buffers becomes resident ("pages
    never written cost nothing" stops being true). Bounding the slack of each of R regions by
    sqrt(2 ln(R/E)) standard deviations (E = 1 expected overflowing region; overflows go to a
    slow path that keeps the order) instead of a fixed 6 sd gave the headroom back without cost.

12. **Stack small, simple wins** (-2.6% for three changes). A table-driven bit transpose (move
    4 bits of a row per lookup in a 16-entry table of spread masks instead of one bit at a
    time), filling buckets backwards from their ends so that the final pass turning ends into
    beginnings disappears, and masking a provably in-range index instead of checking it. Each was
    its own commit with its own hypothesis and screen (-1.5..-2.1%, neutral, -0.9%), measured
    together in one set of full runs. Only changes that do not add complexity qualify.
13. **Fit the cache with margin, and move per-candidate arithmetic out of the per-key loop**
    (-1.1% for two changes). Cache-sized subparts of 2^12 instead of 2^13 keys (about 75 instead
    of 150 KB with their copy and positions, on a 512 KB L2), and taking the cost table from
    column j once per candidate (a slice `&table[j..]`) so that the rotation is folded into the
    base address instead of being added to every key's index (11 to 9 instructions per 2 keys).
14. **Prefetch for ownership in a scatter into many streams** (-1.8%, 64 threads -2.6%). A loop
    that hashes keys and scatters the signatures into 256 regions ran at IPC 1.15; 40-45% of its
    cycles were on the instruction right after each store, and hashing more keys ahead was
    neutral, so the limit was the store buffer: every store that opens a new cache line in one of
    256 streams misses, and the misses fill the buffer. `_mm_prefetch::<_MM_HINT_ET0>` on the next
    line of the region after each store (PREFETCHW, a request for ownership; it never faults, so
    it may point past the end of a region) removed most of the stall: u64 keys -1.8..-3.3%,
    strings -0.5..-1.6% (their loop is bound by string hashing). The same prefetch in a second,
    cache-level scatter (up to 512 subpart regions) helped only where many of its streams miss
    (-1.9% on 10^8 keys, about -0.4% overall) and was not kept.

   **Read vs. write prefetch.** A read prefetch of the *source* data (the key bytes) lost 2.4%:
   the source is one sequential stream, which the hardware prefetcher already follows. The win
   came from a write prefetch of the *destinations*: hundreds of concurrent store streams, which
   no hardware prefetcher tracks, and whose cost shows up as store-buffer stalls (look for the
   cycles on the instruction after the store, not on the store). Software write-combining
   with non-temporal stores for the same scatter had been neutral to +6.8% earlier: it adds a
   buffer pass, while the prefetch adds one instruction and keeps the cache-resident path.

## What Didn't Work

- **Loop fission of hash and scatter** (blocks of 64 signatures into a stack buffer, then
  scatter): -11% on u64 keys (inline AES-based hash whose closure environment was reloaded after
  every store, serializing the next hash), but +2.5..3.3% on string keys (long, outlined hash:
  the extra buffer pass is pure overhead). Discarded on the per-instance limit: an
  improvement for one key type must not cost another; the follow-up (capture by value, then a block of 4
  hashes in registers) got most of the u64 gain and also sped up strings.
- Earlier, several of the kept changes were rejected under a harness whose query binary shared
  code with the construction: code-placement changes plus ASLR made one query metric bimodal.
  Splitting construction and query into separate binaries (byte-identical query `.text`) and taking
  the minimum over 3 query processes removed the false negatives; re-measured, all were kept.

- **Dispatch on bucket size to const-generic copies of the search** (sizes 1-8 or 3-6): 10% fewer
  branch misses and 3.7% fewer instructions, but 3% more cycles; the copies of the inlined hot
  path cost more in the front end than the mispredictions they saved.
- **Closures in a heavily inlined hot path**: wrapping the cost evaluation in a closure made the
  build 32-43% slower, because LLVM left the closure out of line and lost the constants of the
  specialized configuration. Use macros or `#[inline(always)]` methods there.
- **Evaluating candidates two at a time** (with macros): +3-4%; duplicated work for odd counts.
- **Fusing a counting pass into an earlier scatter**: +4% on large inputs, because the counts of
  a whole part no longer fit L2 while the two-level scheme counts inside cache-sized subparts.
- **Software write-combining with non-temporal stores** for a 256-stream scatter: neutral on u64,
  +6.8% on strings; the single-thread phase is not bandwidth-bound.
- Software prefetch was not tried for the sweep: its working set is cache-resident. Prefetching
  string keys in the hash loop was +2.4%: the harness keeps the strings contiguous in key order,
  so the hardware prefetcher already streams them.
- **Removing instructions that overlap with other work**: row-major used-slot words so a ring is
  one 128-bit load (-15 uops/key, under 1%), a tournament tree instead of a 16-leaf reduction
  (+0.5%; the reduction runs off the critical path), caching first slots for the placement step
  (neutral; it moves work into the loop over all layouts). Count instructions only in loops that
  are issue-bound.
- **Vectorizing a small array that scalar code just wrote** (max of 16 i64 with AVX2): +8%,
  256-bit loads of values still in the store buffer fail store-to-load forwarding.
- **A kept speedup lost to a memory limit reached earlier**: peak memory at 10^8 keys sat at
  +2.0% vs base since the huge-pages change, so page-granular noise decided the verdict of a
  later, memory-neutral change. Track the headroom of every limit after each keep.
- **Small wins below the keep threshold**: masking a provably in-range index instead of checking
  it made the code shorter and -0.86% faster, which missed a >1% rule; screens on 5 of 7 instances
  overestimated it (-1.2%).

- **Hashing more keys ahead** (8 instead of 4 per block): neutral; the compiler already overlaps
  the AES rounds of two keys and out-of-order execution covers the rest. Measure the stall
  before assuming the latency of the hash is the limit.
- **More cache-level subparts for the largest inputs** (1024 instead of 512 streams): +0.5%; the
  extra scatter streams cost more than the smaller subparts save.
- **Unchecked indexing and a branch-on-empty-word in a branch-free candidate loop**: +1..+3% and
  +3..+4%. Removing the bounds checks changed the loop's code layout for the worse; the branch
  mispredicts about once per layout per bucket. The write-back of the current word to memory is
  cheaper than either.
- **More SIMD in the ring computation**: the loop is already AVX2 with the 4 layouts in the 4
  64-bit lanes (84 instructions per key, about 24 of them moving the used words between scalar
  and vector registers because gathers are slow on Zen 2); without wider vectors there is no
  simple further step.

## Measurement Pitfalls

- **Screening bias from the build path.** A/B screens built the candidate in the repository and
  the reference in a worktree under /tmp. The same code built in both places differed by
  0.4-0.7%, consistently against the repository build: the source paths end up in the binary
  and shift the code. With two worktrees whose paths have equal length the control reads within
  0.1%. Always run an identical-code control before trusting sub-1% screens.
- **Allocator state in repeated builds.** The harness takes the peak of 3 builds in one
  process. After the first build frees its large buffers, glibc raises its dynamic mmap
  threshold, so 1-22 MB buffers of later builds come from a malloc arena, where `calloc` clears
  them at once and freed memory stays resident: +12.5 MB peak in builds 2-3 only, triggered by an
  unrelated change. Diagnosed with an LD_PRELOAD shim logging large allocations with VmRSS/VmHWM
  and with `MALLOC_MMAP_THRESHOLD_`; not "fixed", since that would tune for repeated rounds.
- **Query processes in fast and slow phases.** On the large instances a query process of an
  unchanged binary and function ran in a fast or a slow mode (e.g. 21.2 or 23.8 ns per query,
  huge pages complete in both) that persisted for tens of seconds. Three back-to-back processes
  per instance could all land in the slow mode: a construction-only change with a byte-identical
  query binary failed the query limit (+2.6% geomean) for this reason alone. The fix in the
  harness: run all constructions first, then 5 query rounds round-robin over the instances, so
  that the processes of an instance are minutes apart, and take the minimum. Re-measured
  unchanged under the new harness, the same change was kept (build -2.6%, queries -0.5%).
- **A harness that gives the baseline what only the candidate asks for.** The separate query
  binary of the harness used from experiment 6 on loaded every function into huge pages, also the
  baseline, which does not ask for them. Against the baseline, this understates the gain of a
  change that adds huge pages (an earlier session had put the seeds into huge pages). On the same
  machine, the final code needs 0.98 of the loop time and 0.97 of the time of dependent queries of
  the baseline under this harness, but 0.94 and 0.87 under a harness where each version gets only
  the huge pages it asks for; on 10^9 keys the dependent query of the baseline drops from 55.1 to
  38.8 ns when the harness adds huge pages. No keep/discard decision depended on it (helping the
  baseline only makes the checks against it stricter; the one experiment with query violations
  against the baseline, 030, also failed against the best version). Give each version only the
  system features it requests itself.

## Experiment Data

| exp | change | build_t1 vs previous best | status |
|---|---|---|---|
| 002 | group scatter: local raw-pointer cursors | -2.7% | keep |
| 006 | candidate pruning with the carry trick | -10.4% | keep |
| 007 | bumped keys by sequential region scans + rank pass | -2.9% | keep |
| 008 | pairwise cost loop with dummy padding | -3.4% | keep |
| 009 | distribute: local raw-pointer cursors | -1.5% | keep |
| 010 | hash/scatter loop fission | u64 -11%, str +3% | discard |
| 011 | closures capture by value, local copies in group | -4.8% | keep |
| 012 | hash 4 keys into registers before scattering | -2.5% | keep |
| 013 | default-ring bit sets in local arrays | -1.2% | keep |
| 014 | MADV_HUGEPAGE on large construction buffers | -6.5% (t64 -22%) | keep |
| 015 | AVX2 ring setup, one lane per layout | -3.5% | keep |
| 016 | dispatch on bucket size | +3% (screen) | discard |
| 017 | fused counting in distribute | +4% on 1e8 (screen) | discard |
| 018 | window pop by reduction tree | -1.8% | keep |
| 019 | candidates two at a time | +3-4% (screen) | discard |
| 020 | software write-combining, NT stores | +7% str (screen) | discard |
| 021 | cost table with a row per first-slot distance | -4.9% | keep |
| 022 | row-major used words, one 128-bit load per ring | -0.3..-1.0% (biased screen) | discard |
| 023 | tournament tree / vectorized max for the window | +0.5% / +8% (screen) | discard |
| 024 | search buffers keep their length | -1.9%, peak limit +65 kB | discard |
| 025 | 024 + region slack bounded by expected overflows | -1.7%, peak -1.7% | keep |
| 026 | placement reuses cached first slots | neutral (screen) | discard |
| 027 | prefetch of key data | +2.4% str (screen) | discard |
| 028 | rank pass in blocks with redo | -0.2% (screen), complexity | discard |
| 029 | mask instead of range check | -0.86% (needs >1%) | discard |
| 030 | stack: table-driven transpose + backward fill + mask | -2.6%, query fail (harness phases) | discard |
| 031 | 030 re-measured under the spread-out query harness | -2.6% | keep |
| 032 | stack: 2^12-key subparts + rotation folded into table base | -1.1% | keep |
| 033 | unchecked / branchy candidate loop | +1..+4% (screen) | discard |
| 034 | prefetch for ownership in the 256-stream scatter | -1.8% (t64 -2.6%) | keep |
| 035 | the same prefetch in the 512-subpart scatter | -0.4% (needs >1%) | discard |

Baseline to best after 10 experiments: build_t1 x0.811 (geomean of 7 instances), 64-thread build
x0.90. After 20 experiments: build_t1 x0.659, 64-thread build x0.659; bits/key unchanged, queries
unchanged against a baseline that the harness also put into huge pages (see Measurement Pitfalls),
peak memory +2% (single thread). After 29 experiments: build_t1 x0.616, 64-thread
build x0.624, peak memory +0.5% (single thread), +4.5% (64 threads). After 35 experiments
(measured with the spread-out query harness): build_t1 x0.582 (87.6 to 51.0 ns/key), 64-thread
build x0.607, bits/key unchanged, queries -1 to -3% against a baseline in huge pages (an
understated gain, see Measurement Pitfalls), peak memory +0.5% (single thread), +4.9% (64 threads).

Final evaluation after all three sessions, with a harness that gives each version only the huge
pages it asks for, medians of 5 alternating runs:
- Same machine (AMD EPYC 7702P): build_t1 x0.579 (87.9 to 50.9 ns/key), query loop x0.939,
  dependent queries x0.870.
- Second machine (Intel Xeon Silver 4216, Cascade Lake, 16 cores): build_t1 x0.727 (101.5 to
  73.8 ns/key), 16-thread build x0.740, queries x0.90 to x0.95, bits/key unchanged, peak memory
  +0.8%. On 6 held-out key sets generated after the sessions: build_t1 x0.730, 16-thread build
  x0.682, queries x0.89 to x0.95. The construction speedup depends on the machine (1.73 against
  1.38); validate on a second machine before quoting a factor. Slower: some query metrics on the
  smallest u64 key sets (10^6, 3*10^6, 10^7) by up to 3%.
- Against other MPHFs on the second machine (10^9 u64 keys, benchmark of the PHastR paper): the
  final code builds in 70.8 ns/key with one thread and 11.0 with eight, PHast+ in 96.6 and 19.8,
  PtrHash (compact) in 261.1 and 46.3, PHast in 879.2 and 126.7; it has the lowest query time
  (19.0 ns).

## Environment

Rust (stable), AMD EPYC 7702P (Zen 2), one thread pinned, memory bound to one NUMA node;
3 full runs per candidate with a fixed per-instance/geomean keep rule; an idle guard repeats runs
disturbed by other users.
