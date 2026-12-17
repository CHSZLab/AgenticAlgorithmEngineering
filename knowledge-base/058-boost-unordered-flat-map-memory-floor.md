# Tuning boost::unordered_flat_map (Boost 1.92) on its own benchmarks: finding the memory floor before changing code

## Problem

Make `boost::unordered_flat_map` (the open-addressing "FOA" core in `boost/unordered/detail/foa/`) faster on the six programs in `libs/unordered/benchmark` (uint64, uint32, string, string_view, uuid, word_count over enwik9). Only `boost/unordered/` may change. Key sets, `boost::hash`, maximum load factor 0.875, memory per element, iterator and exception guarantees and the complexity guarantees stay fixed. The score is the geometric mean of total time (candidate/baseline) over the six programs, with the median of at least 5 alternating runs per program on one pinned core. Phase 1 used `-O3` with no `-march`; phase 2 added `-march=native` (Zen 2), with ISA-specific code allowed only behind compile-time checks.

The layout: groups of 15 one-byte reduced hashes plus an overflow byte (16 B, SSE2 match), a separate element array, quadratic probing over groups, mulx mixing for non-avalanching hashes, insertion into the lowest free slot of a group, and a software prefetch of the first cache line of the group's elements as soon as the metadata shows a match.

## What Worked

One change was accepted: huge pages for large table buffers (item 11). It scored 0.887 on the machine of the session (EPYC 7702P, speedup 1.127). In a final evaluation on a second machine (Xeon Silver 4216), it gave a speedup of 1.140 on the six programs and 1.049 on held-out workloads, see below. **The gain comes from huge pages, not from the table code.** Nothing in the probing code beat the noise (±1.6% on the score).

> *Decision changed on 2026-12-17 by the user.* During the session, huge pages were allowed only as an opt-in macro that does not count, and this entry said "no change accepted". They are now counted as a valid contribution, without the macro. No experiment was repeated. All of them, also those after 030, were compared with the baseline without huge pages.

What also worked was the method: it showed cheaply why, and it rejected most hypotheses within minutes instead of 75-minute benchmark runs.

1. **Profile the phase breakdown first.** Lookups take 85-90% of the time in five of the programs. Per lookup, a hit costs about 27-31 ns and a miss about 8-10 ns on a 126 MB element array. A synthetic floor (two dependent random accesses: metadata in L3, then the element in DRAM) is about 30 ns, so hits already sit at the floor of this layout.
2. **Build a small analysis tool per hypothesis** that reproduces one phase (hit lookups on the benchmark's map size, inserts with and without `reserve`, the word-count access paths). Compile it against a scratch copy of the library with the change. Most hypotheses died there:
   - Instruction cuts on the hit path (AVX `vbroadcastss` instead of `vmovd`+`vpshufd`, a fused mask test): neutral or worse.
   - A write prefetch (`prefetchw`) of the insertion slot: no change, because Zen 2 already starts the RFO when the store executes.
   - `operator[]`/`try_emplace` vs `find` on hits: identical cost.
3. **Put the measured loop in a `noinline` function, as the benchmark does.** With the loop inlined into `main`, adding nops cost 0.4-0.5 ns each, which suggested an out-of-order window bottleneck. In a `noinline` function, as in the real benchmark, 4 nops cost about 1-2% (0.3-0.6 ns). The steep slope was a codegen artefact (spills, reloads of the map fields), not hardware behaviour.
4. **Value the existing prefetch before replacing it.** Removing the line-0 element prefetch makes hits 30% slower (29 -> 38 ns): it starts in parallel with the metadata miss, and it also warms the TLB for the element page. Moving it to the first full line (more slots per line on paper) was 4% slower. Prefetching half the group or a hash-derived "preferred slot" was worse in the full benchmark. Packing elements into the lowest slots plus the line-0 prefetch (with the L2 adjacent-line prefetcher fetching 128 B pairs) already covers most hits.
5. **Attribute the remaining cost to its owner.** For uuid keys, the user hash (two `hash_combine` rounds) costs about 20 of 51 ns per hit; a cheap avalanching hash gives 36-39 ns. word_count runs at about one branch miss per operation from variable-length hashing and libc `memcmp`. Transparent huge pages (`GLIBC_TUNABLES=glibc.malloc.hugetlb=1`, THP in `madvise` mode) give -7% to -20% on unchanged binaries. All of these lie outside the table code.
6. **Check whether a prefetch is control- or data-dependent.** The line-0 prefetch sits behind `if(mask)`, so its address depends only on the hash: the branch predictor issues it speculatively before the metadata arrives. Prefetching the *matched* slot's line instead (data-dependent) is as slow as no prefetch at all (string hits 102 -> 122 ns, uint64 28 -> 40 ns). An unconditional F14-style prefetch before the tag compare adds nothing for hits and doubles miss cost (10 -> 19-21 ns), because it also fires on misses, which the predicted branch skips.
7. **Explain phase differences with the table's own statistics before blaming the hash.** Reversed-key lookups were 24% slower than consecutive ones. `BOOST_UNORDERED_ENABLE_STATS` showed it is insertion order, not mixing: keys inserted first occupy the low slots (inside the prefetched line, compared first, never overflowed); keys inserted last see 5.7% overflow and high slots.
8. **Price a rule before asking to relax it.** The user allowed stored hash bits per element as a side study. Three layouts for an extra hash byte per slot all lost: a separate array (+1 cache line per hit: hits +33-89%), 32-byte groups (metadata no longer fits in L3: misses +45-50%), and a header in each group's element block (full run 1.071, all six programs slower; the prefetched line became a demand load). False positives (3-5% of misses with 8-bit tags) are not worth more memory on this machine.
9. **Check what a memory-model fence costs before counting a store trick.** Non-temporal element stores made reserved inserts 42% faster, but only without a fence. With the `sfence` that publishing the element to other threads requires, they were 2.6-5.9x slower; in rehash with a single fence at the end, growth was 9% slower.
10. **Test a cache hint on reuse, not only on streaming.** `prefetchnta` for the line-0 prefetch made large uint64 hit loops 10-13% faster (less L2/L3 pollution), but word_count was 29% slower and a 32K-element hot map went from 4 to 18 ns per hit: the line is gone before it is reused. A benchmark of only cold lookups would have accepted it.
11. **Look for the effect outside the probing code: address translation.** `madvise(MADV_HUGEPAGE)` on the 2 MB-aligned interior of the table buffer (Linux, THP in `madvise` mode, right after the allocation and before the first touch) gave a 5-round score of 0.887 on the EPYC with all six programs faster: inserts -25 to -47%, lookups -5 to -16%, identical results and allocated bytes. It was the largest effect of the session and is its one accepted change. Compile such a change with several compilers and language modes: it used `std::uintptr_t` without `<cstdint>`, which GCC 12 hid and GCC 13 in C++11 mode rejects.
13. **Measure which resource limits overlap, not just instruction count.** On Zen 2 the hit loop's dispatch is stalled 89% of cycles because the integer physical register file is full (the ROB only 2%). Padding the loop with integer-register-writing uops costs about 1 ns per uop per hit (+3.5%), nops half that. So the number of lookups in flight is set by integer register writes per lookup, not by the instruction count or the ROB.
14. **A resource model predicts the direction, not the gain of a code change.** Removing integer uops from the library side did not pay: the loop is register-starved, so GCC rematerializes the mulx constant even when written with an explicit operand (and spills instead), and moving the `& 0x7FFF` of the match into the vector domain removed the `and` but changed hits by only -1%. Short-lived uops off the critical path matter less than long-lived ones such as the padding in the model test.
15. **Split a gain by data structure before proposing it as a default.** Huge pages on the element array alone give about 0.89 on uint64/string; on the metadata alone (4 of 64 huge pages) 0.95-0.98, within noise on all six programs (0.989). A hash table touches all pages early anyway (a 10%-full table is fully resident), so the usual THP objection of sparse-RSS blow-up hardly applies.
16. **Check whether a phase is bimodal before trusting a 5-run median.** One lookup phase took 1.40 or 1.86 s per run, also in A/A runs of the same binary (5 of 30 slow), and the hot loop sat at the same address. Medians over 3-5 runs flipped by chance and could move that program's total by 5%.

## Experiment Data

| exp | hypothesis | outcome |
|-----|------------|---------|
| 001 | baseline | 1.000 |
| 002 | prefetch the first half of the group's elements (ARM rule) on x86 | 1.020, word_count +5.8% (discard) |
| 003 | insert at a hash-derived preferred slot and prefetch that line | 1.039, uint64 +13.8%, even lookups +11-20% (discard) |
| 004 | software-pipelined rehash | tool: 370 vs 370 ms (refuted) |
| 005 | fewer hit-path instructions (AVX broadcast, fused mask test) | tool: neutral (refuted) |
| 006 | prefetch the first full element line | tool: +1.3 ns per hit (refuted) |
| 007 | try_emplace overhead in word count | tool: same cost as find (refuted) |
| 008 | prefetchw of the insertion slot | tool: no change (refuted) |
| 009 | half-group prefetch for 24-byte elements | tool: uuid -2.3%, uint64 +0.4% (too small) |
| 010 | instruction cuts on uuid keys | tool: neutral/worse (refuted) |
| 011 | rehash cost of string keys | tool: growth is 1.5% of the program (refuted) |
| 012 | F14-style element prefetch before the tag compare | tool: hits unchanged, misses x2 (refuted) |
| 013 | prefetch the matched slot's line | tool: hits +20-32% (refuted) |
| 014 | rehash cost in word_count (scattered keys) | tool: growing map 5% faster than reserved (refuted) |
| 015 | reversed vs consecutive lookups due to mixing | stats: insertion order, not mixing (refuted) |
| 016 | side study: extra hash byte per slot, separate array | tool: misses -4%, hits +33-89% |
| 017 | side study: extra hash byte in 32-byte groups | tool: misses +45-50% |
| 018 | side study: extra hash byte as element-block header | full run 1.071, all programs slower |
| 019 | prefault table memory (MADV_POPULATE_WRITE) | tool: inserts +3% (zeroing dominates, refuted) |
| 020 | inline string compare instead of libc memcmp | tool: no difference (refuted) |
| 021 | non-temporal element stores on insert | unfenced -42%, with required sfence 2.6-5.9x slower (refuted) |
| 022 | non-temporal stores in rehash, one sfence | growth +9% (refuted) |
| 023 | side study: 64-byte aligned element blocks (+6.7% memory) | uint64 0.999, uint32 1.108 (discard) |
| 024 | opt-in huge pages (madvise), 3 rounds | 0.893 (discard, prototype of 030) |
| 025 | prefetchnta / prefetcht1 for line 0 | 1.026: uint64 0.900, word_count 1.292 (discard) |
| 026 | arithmetic tag/overflow instead of lookup tables | tool: neutral (refuted) |
| 027 | metadata placed before elements | tool: neutral (refuted) |
| 028 | peeled first probe in find | real programs: neutral |
| 029 | lookup-phase swing caused by code layout | bimodal per run, not layout (refuted) |
| 030 | huge pages, 5 rounds, all test suites | **0.887, all programs faster (keep since 2026-12-17; originally: opt-in only, not counted)** |
| 031 | address translation share of a lookup | 1.6 page walks per hit, 0.2 per miss; mostly overlapped (analysis) |
| 032 | insert with one probe pass (remember free group in find) | tool: inserts +1.5% (refuted) |
| 033 | likely-hint on the tag-match branch | uint64 0.990, word_count 1.016 (refuted) |
| 034 | huge pages: elements only / metadata only | 0.89 / 0.95-0.98 on uint64, string (discard, parts of 030) |
| 035 | resident-memory cost of huge pages | +1 MB on a reserved 6M map; filled maps equal |
| 036 | metadata-only huge pages, six programs | 0.989, within noise (discard, part of 030) |
| 037 | what limits lookups in flight | integer register file full 89% of hit cycles (analysis) |
| 038 | mulx with an explicit multiplier operand (BMI2) | constant still rematerialized; neutral (refuted) |
| 039 | clear the overflow lane with pand instead of and | hits -1%, real programs mixed (refuted) |
| 040 | end-of-session A/A noise check | 0.997; single programs 0.94-1.03 over 3 rounds |

**Final evaluation** (2026-12-17, Intel Xeon Silver 4216, GCC 13.3, `-O3 -march=native`, THP in `madvise` mode). Run once, on a machine that the session never used, so these factors must not be combined with the table above. Medians relative to unmodified Boost 1.92.0, geometric mean per group. No map was given huge pages that it does not ask for.

| group | A/A noise | accepted change | absl::flat_hash_map 20260817.0 | ankerl::unordered_dense 6d8ee70 | std::unordered_map |
|---|---|---|---|---|---|
| six Boost programs (1.4M-6M elements) | 1.001 | 0.877 | 1.074 | 1.248 | 3.642 |
| held-out: 15 scored workloads of ankerl::unordered_dense | 1.000 | 0.953 | 1.360 | 0.716 | 3.004 |
| held-out: 4 lookup workloads (50k-87k elements) | 1.002 | 1.016 | 1.536 | 1.290 | 4.152 |

- Many held-out tables are smaller than 2 MB and get no huge pages. The gain there comes mainly from building large tables (64-byte values: 0.658). Some small-table workloads got slower: misses on integer keys 1.080, mixed finds 1.025. The cause was not examined.
- To compare maps when one of them uses `madvise`, run one map per process. If freed memory stays in the heap, the next map inherits the huge pages.

Other numbers:
- `-march=native` alone made the unchanged baseline 3-14% faster (uint64 -14%). The phase-1 hit loop had a stack spill feeding `tzcnt` (a store-forwarding round trip) on the metadata-to-element chain; the native build has none.
- A/A noise on a shared 64-core machine: ±1.6% on the score. Bursts of outside contention slowed 3 of 5 runs of one variant by 6% at the same clock speed (more cycles), so a single suspicious program is re-run before deciding.

## What Didn't Work

- More or different software prefetching on x86 (half group, first full line, a hash-derived slot): it uses memory-level parallelism the core already exploits across independent lookups.
- Cutting single instructions from a memory-bound hit loop, when measured in the real (`noinline`) context.
- Pipelining the growth rehash: its cost is first-touch page faults and the kernel zeroing new arrays, not destination misses.
- Techniques from other tables that the rules allow: interleaving tags and items (F14) would move the metadata out of L3, where misses live; Robin Hood with a dense value array (ankerl, emhash) moves elements on erase; wider AVX2 groups save no probes at probe length 1.00-1.03.
- Prefaulting new tables: growth costs page zeroing, which any first touch pays.
- Replacing the libc `memcmp` call for string keys: the samples there are the wait for the key's heap data.
- Non-temporal stores for inserts or rehash once the required fence is paid.
- Instruction-level trimming of the hit loop aimed at the integer register file (explicit-operand mulx, vector-domain lane mask, peeled first probe): the compiler's register allocation undoes or hides it.
- A single-probe insert that remembers the first free group during find: the second probe hits L1 and is cheaper than the extra test in the find loop.
- Non-temporal prefetch hints: they help streaming lookups and hurt any reuse.
- Aligning element blocks to cache lines (costs memory, mixed results), arithmetic instead of table lookups for tags, metadata-first buffer order, a peeled first probe.
- Treating a steep nop-slope measurement as evidence before checking that the test loop compiles like the real one.

## Environment

AMD EPYC 7702P (Zen 2), L1d 32 KiB, L2 512 KiB, L3 16 MiB per CCX, GCC 12.2, Linux 6.8 with THP in `madvise` mode, one pinned core (SMT sibling idle), schedutil governor (no root). Boost 1.92.0. Final evaluation: Intel Xeon Silver 4216 (Cascade Lake), L2 1 MiB, L3 22 MiB, GCC 13.3, otherwise the same settings. Maps of 1.4M-6M elements (49-323 MB).
