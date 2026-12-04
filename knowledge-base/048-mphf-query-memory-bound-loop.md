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

- **Count the instructions per query, not the latency of the chain.** On instances far larger than
  the L3 the loop is memory bound but limited by how many queries fit in flight:
  time ~ DRAM latency x (instructions per query) / (reorder-buffer size), and the uops that wait for
  the seed load fill the schedulers. In a ~27-instruction loop, removing 2 seed-dependent uops (a
  timing-only experiment) gave 9-12%. Removing a register `mov` gave nothing (eliminated at rename),
  so count real uops that depend on the long-latency load.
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
- **Profile in the benchmark's configuration.** A profiling tool that built the structure with 64
  threads got twice the slow-path keys (1.09% vs 0.56%) of the benchmark's 1-thread build, which
  overstated the gain of slow-path optimizations by 2x.
- **Upper bounds first.** Making the slow path return at once (wrong results, timing only) bounded
  all slow-path work to -4% geomean before writing any of it.

## Experiment Data

Loop query time, geometric mean over 7 instances, 3 runs each: baseline 12.79 ns; start of the
session 12.89 ns; best kept 12.07 ns (-5.6% vs baseline). 10 experiments: 1 kept, 6 discarded
after measurement or screening, 1 rejected by analysis, 2 measurement-only (start version, clean re-measurement).

## Environment

Rust (stable, thin LTO, target-cpu=native), AMD EPYC 7702P (Zen 2), Linux 6.8, THP in madvise mode,
one NUMA node, query thread pinned to one core.
