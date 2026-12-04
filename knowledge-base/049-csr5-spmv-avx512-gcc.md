# Speeding up CSR5 SpMV (AVX-512, double) after porting it from ICC/Xeon Phi to g++ on a Xeon

## Problem

Sparse matrix-vector multiplication y = Ax in double precision with the CSR5 format (Liu & Vinter),
AVX-512 code path, originally written for ICC on Xeon Phi (KNL), ported to `g++ -O3 -march=native -fopenmp`
and run on a 16-core Cascade Lake Xeon (6-channel DDR4, 22 MiB L3). Metric: per matrix, preparation
(CSR -> CSR5 conversion) plus 100 chained calls (each input is the previous normalized output, vectors in the
original numbering); geometric mean of time(candidate)/time(baseline) over 33 matrices (FEM, meshes, road
networks, web and social graphs, randomly permuted variants, nonsymmetric variants), 0.6M to 524M nonzeros.
Every row of every call checked against a long double reference.

## What Worked

1. **Check the port for silently ignored compiler pragmas.** g++ ignores ICC's `#pragma unroll(N)` and
   `#pragma simd` (only `-Wunknown-pragmas` reports them). Replacing them with `#pragma GCC unroll N` in the
   per-tile loop made the tile's bit shifts and load/permute alternation compile-time constants: -2 percent
   overall, up to -10 percent on small matrices.
2. **Per-tile instruction count matters even for "bandwidth-bound" SpMV.** The kernel reached only about 50
   percent of read-only STREAM on average; replacing the cross-lane segmented sum (inclusive prefix scan
   followed by a difference) by a 3-step masked segmented suffix sum and raising the tile height sigma from
   12 (tuned for KNL) to 20 (the largest that keeps one descriptor word per lane) each gave 1-3 percent.
3. **Preparation code ported from a KNL/GPU style is full of runtime divisions and per-bit loops.** With
   sigma as a compile-time constant, a fused one-pass in-place transpose of indices and values through an
   L1 buffer (gathers from the buffer) and popcount-based descriptor generation with a forward row walk
   instead of a binary search per row start (verified bit-identical to the original arrays) cut
   preparation by about 70 percent: -3 percent overall.
4. **Load-balance by dynamic chunks, not CSR5's static tile split.** CSR5 gives each thread an equal tile
   count, but tile cost varies a lot (x locality, empty rows); the slowest thread ran 1.6x the mean. Splitting
   the tiles into 8 contiguous chunks per thread, `schedule(dynamic,1)`, with one calibrator slot per chunk
   (the calibrator handles a row split across chunks exactly like one split across threads): -6 percent overall,
   the largest single gain. Threads also walk the matrix together, sharing the x window in L3; finer chunks
   or affinity-preserving work stealing lost that sharing and were not better.
5. **On a latency-bound gather kernel, count uops on the step's critical path, not work.** Tiles containing
   empty rows translate every scatter index with a 16-wide gather from an offset table; scattering into a
   per-thread L1 buffer in compact numbering and expanding once per tile made the matrix with 12 percent
   empty rows 1.9x faster. Issuing each step's x gather and multiply 9 steps ahead of the segmented-sum logic
   (products kept in registers, mul + add instead of fma) gave -3 to -5 percent on social graphs: a CSR5 tile
   (~600 uops) is larger than the 224-entry ROB, so few gathers are in flight. Hoisting all 20 gathers spills
   and loses; a window of about 10 was best and never worse.
6. **Fork/join per call matters for small matrices.** Moving the empty-row zeroing from its own
   `omp parallel for` into the compute region (`omp for nowait`) gave -5 percent on 0.6-3M nonzero matrices.
7. **Use a summation-order tolerance that includes gradual underflow.** Chained power-iteration inputs make
   some x entries tiny or subnormal; a tolerance of 2 (gamma(k) sum|a x| + k 2^-1075) per row avoids false
   alarms while still catching any missing or duplicated term.

Overall (after correctness fixes): 0.835 of the faithful baseline's time after 23 experiments (9 kept), every matrix
family faster (nonsym 0.74, small 0.75, mesh 0.77, social 0.82, fem 0.86, web 0.89, road 0.91, shuffled 0.93).

## What Didn't Work

- **The faithful CSR5 AVX-512 code is incorrect in three ways** that a single-call, pre-zeroed-y benchmark
  hides: the per-thread calibrator is not reset between calls (the AVX2 version resets it), empty rows are never
  written, and nnz = 0 with m > 0 crashes. Its prefix-sum-difference segmented sum also loses tiny row sums next
  to large ones (cancellation, wrong far beyond rounding). Test chained calls with a NaN-filled y.
- **16-bit column-index compression per tile** (per-lane base + uint16 delta when the span fits): traffic -14
  percent on compressible tiles but only -1 percent time; the kernel is latency/concurrency-bound at 16 threads
  (IPC 0.4, sublinear scaling from 8 to 16 threads), and the extra per-tile work cost 2-5 percent on matrices
  with incompressible tiles. Net loss.
- **Software prefetch of x for a later tile**: neutral at best, up to 30 percent slower; for scattered x the
  memory system is already saturated with 64-byte lines.
- **Transparent huge pages (MADV_COLLAPSE)**: dTLB miss rate was 33 percent, but huge pages sped calls up only
  3-5 percent while collapsing cost more than that over 100 calls.
- **Reordering (BFS/Cuthill-McKee) when vectors must stay in the original numbering**: reordered calls were 2-4x
  faster on shuffled and mesh matrices, but the two permutation gathers per call (x in, y out: about n + m
  random line reads) cost as much as they saved unless the average degree is well above 6; serial BFS also
  costs 10-25 calls. Only worthwhile for few matrices.

- **Removing the per-step scatter of CSR5's segmented sum.** It is the remaining per-step overhead (replacing it
  by a plain store bounds the gain at 4-8 percent on short-row matrices), but (a) executing the scatter block
  branch-free costs 8-19 percent (an empty-mask scatter is not free), (b) scattering into L1 and copying
  contiguously to y gains nothing (y must be written anyway), and (c) one vector store per step plus a per-lane
  bit walk at tile end costs 12-21 percent: the data-dependent loop exits mispredict about 8 times per tile, and
  each mispredict also discards the gathers issued ahead.
- **Two accumulators in fast-track tiles** (rows longer than a tile): no effect.
- **Faster preparation once it is a few percent of the total.** A per-thread binary search plus forward walk
  for the tile pointers and parallel zeroing of new arrays cut preparation 25-30 percent (212 to 149 ms on
  nlpkkt200), but the score moved only -0.1 percent: below the noise.
- **More or fixed chunks.** 16 chunks per thread helped the largest irregular matrices about 2 percent and lost
  5-15 percent on the small ones (neutral overall); a static chunk schedule, to keep each core's tiles cache-warm
  across calls on matrices that nearly fit in L3, was slower on every matrix tried (up to +20 percent).
- **Noise on small matrices.** Calls of 0.1-0.5 ms vary about 7 percent between whole runs for identical code;
  a per-family no-regression rule on a 3-matrix family needs repeated runs before it can reject a change.

## Environment

C++17, g++ 13.3, OpenMP, AVX-512 (Xeon Silver 4216, 16 cores, OMP_PLACES=cores, OMP_PROC_BIND=close).
Read-only STREAM 100 GB/s, Triad 71 GB/s. Baseline reached 16-81 percent of read-only STREAM depending on the
matrix family.
