# Speeding up merge-based CSR SpMV (double, OpenMP) on a 16-core Xeon

## Problem

Sparse matrix-vector multiplication y = Ax in double precision with Merrill and Garland's merge-based CSR kernel
(`OmpMergeCsrmv` from merge-spmv), ported from ICC + MKL to `g++ -O3 -march=native -fopenmp` with the thread count
taken from OpenMP and 64-bit merge-path coordinates. Machine: 16-core Cascade Lake Xeon (22 MiB L3, 16 x 1 MiB L2,
6-channel DDR4; read-only STREAM 100 GB/s). Metric: per matrix, preparation (anything done once) plus 100 chained calls
(each input is the previous normalized output, vectors in the original numbering); geometric mean of
time(candidate)/time(baseline) over 33 matrices (FEM, meshes, road networks, web and social graphs, randomly permuted
and nonsymmetric variants; 0.6M to 524M nonzeros). Every row of every call checked against a long double reference.
Noise (baseline vs a copy of itself, interleaved): 0.3 percent on the score.

## What Worked

1. **Merge-path balances work, not time.** With equal merge items per thread the slowest thread still took up to 1.8x
   the mean (x locality differs along the matrix). Splitting the merge path into 8 chunks per thread with coordinates
   precomputed once, each thread taking its own contiguous chunks first (same chunks every call, so caches stay warm)
   and then stealing from the others, with one carry slot per chunk: -5.3 percent overall, up to -38 percent on a
   Delaunay mesh. The faithful kernel is correct as is (unlike CSR5), so this is a pure speedup.
2. **Lossless 16-bit column compression, but only where the matrix is bandwidth bound, and decided by timing.** Rows
   whose in-row gaps all fit in 16 bits store gaps (first column per row segment in an int32 stream, -1 marks a raw
   row); decoding is one add per nonzero. On matrices at about 90 percent of read STREAM (FEM, web, hyperbolic, random
   geometric graphs) time drops nearly in proportion to bytes (12 -> 10 bytes per nonzero: up to -11 percent). On
   cache-resident matrices and short-row matrices it loses 10-20 percent. Skipping it when the matrix fits in
   L3 + threads x L2 (the Skylake-SP L3 is non-inclusive), estimating from a 1/8 sample per chunk, and timing the
   first calls in both formats (compressed, raw, raw, compressed; then keep the faster) made it safe: -2.0 percent
   overall, no family slower.
3. **Count uops per nonzero, not bytes, on latency-bound matrices.** A first gap encoding with an escape stream
   (escape load + cmov + pointer advance per nonzero) cost 20 percent on short-row matrices because fewer nonzeros fit
   in the ROB, so fewer gathers are in flight; the 1-add decode removed most of that.
4. **Huge pages for the gathered vector.** perf showed page walks active in 70 percent of cycles on randomly permuted
   graphs and 35 percent on social graphs. Copying x each call into a buffer allocated with `MADV_HUGEPAGE` before first
   touch and gathering from it: -7 to -9 percent on high-degree random-x matrices (copy cost 16 bytes per column). It
   loses on low-degree matrices with large x, so it needs the same timed selection; exploring every mode twice was too
   expensive (see below).

## What Didn't Work

- **`#pragma omp simd reduction` on the row loop** (no fast-math needed): short rows 1.2-1.9x slower, long rows
  unchanged. The FMA dependency chain is not the bottleneck even for long rows.
- **AVX-512 8-wide row blocks with a masked tail** to remove row-exit mispredicts (0.5 per row on road networks, about
  19 percent of cycles): `vgatherdpd` is microcoded and very slow under the Gather Data Sampling (Downfall) mitigation
  (g++ itself stops emitting gathers then), and even emulated gathers cost about 25 cycles per short row, more than
  the mispredicts. Check `/sys/devices/system/cpu/vulnerabilities/gather_data_sampling` before vectorizing gathers.
- **Non-temporal y stores** to avoid write-allocate traffic: -2 percent on road networks, +3 to +5 percent on long-row
  matrices (partially filled write-combining buffers).
- **Timing every candidate mode twice** (2 formats x 2 x-placements): the losing modes' timed calls cost 1-2 percent
  on matrices where they lose by 35 percent, cancelling the gains elsewhere. Explore sequentially and stop early.
- **Small-matrix comparisons across builds** (calls of 50-400 us) move by up to 12 percent with code layout alone, even
  for an unchanged code path; interleaved runs within one build are stable (0.4 percent).

## Experiment Data

Baseline: faithful port, 56.5 percent of read-only STREAM on large matrices (FEM 90, web 85, social 50, shuffled 24).
After 10 experiments (2 kept): 0.929 of the baseline's time (fem 0.90, mesh 0.81, small 0.89, social 0.94, road 0.96,
web 0.97, hyperbolic 0.95, nonsym 0.96, shuffled 0.99).

## Environment

C++17, g++ 13.3, OpenMP (libgomp), Xeon Silver 4216 (16 cores, OMP_PLACES=cores, OMP_PROC_BIND=close), transparent
huge pages in `madvise` mode, Linux 6.8.
