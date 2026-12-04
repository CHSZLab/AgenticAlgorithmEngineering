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

1. **Merge-path balances work, not time; use many chunks.** With equal merge items per thread the slowest thread still
   took up to 1.8x the mean (x locality differs along the matrix). Splitting the merge path into chunks with
   coordinates precomputed once, each thread taking its own contiguous chunks first (same chunks every call, caches
   stay warm) and then stealing, one carry slot per chunk: 8 chunks per thread gave -5.3 percent overall; 64 per thread
   with a floor of 4096 merge items per chunk (so tiny matrices keep few chunks) another -2.2 percent, every family
   faster. The faithful kernel is correct as is (unlike CSR5), so these are pure speedups.
2. **Lossless column compression only where the matrix is bandwidth bound, decided by timing.** Rows whose in-row gaps
   all fit in 16 bits store gaps (first column per row segment in an int32 stream); decoding is one add per nonzero. On
   matrices at about 90 percent of read STREAM time drops nearly in proportion to bytes (up to -11 percent). It loses on
   cache-resident and short-row matrices, so: skip it when the matrix fits in L3 + threads x L2 (non-inclusive L3),
   estimate from a 1/8 sample per chunk, time the first calls (compressed, raw, raw, compressed), keep the faster.
3. **Runs of consecutive columns with masked AVX-512.** Blocky FEM rows are runs of 6-8 consecutive columns. Storing a
   run as uint16 gap + uint8 length (about 0.5 B per nonzero) and computing it with two masked 8-lane FMAs on
   contiguous val and x (bzhi masks; no gather, no data-dependent branch for runs of up to 16) gave another -11 to -15
   percent on those matrices and -5 to -10 percent on web graphs (runs of 4-5). A scalar run loop lost (per-run
   remainder dispatch and mispredicts). Masked loads are not affected by the GDS mitigation, gathers are.
4. **Exploration design matters as much as the kernels.** Building every encoding at preparation and timing every
   mode twice cost up to 6 percent on matrices where a mode loses. Sequential, lazy exploration made each feature
   loss-free: decide gaps vs raw, then encode runs and time ONE call (only where runs at least halve the index bytes),
   then try a huge-page copy of x with ONE call; free whatever loses.
5. **Huge pages for the gathered vector.** Page walks were active in 70 percent of cycles on randomly permuted graphs.
   Copying x each call into a buffer allocated with `MADV_HUGEPAGE` (parallel first touch) and gathering from it: -7 to
   -9 percent on high-degree random-x matrices; needs the timed trial (loses on low-degree matrices with large x).
6. **Reordering only where a sampled predictor says it pays.** BFS (Cuthill-McKee) reordering with vectors kept in the
   original numbering costs a random gather of x and a random scatter of y every call (about one random line per
   element each), so it wins only on matrices whose numbering scatters x while the graph itself is local, with enough
   nonzeros per row. A cheap (~1 ms) predictor finds them: L_cur = distinct x lines per nonzero over windows of
   consecutive rows, L_ball = fraction of a 256-vertex BFS ball's edges staying inside it (numbering-independent: high
   for meshes, low for social graphs), and the model nnz(1 - L_ball) + n + m < 0.5 nnz L_cur, plus a timed safety net
   (original vs reordered call). Two randomly permuted meshes became 0.59 and 0.73 of their time (-2.4 percent overall);
   nothing else triggered. A first predictor version cost 2-10 ms per matrix and lost 25 percent on a tiny matrix.
7. **Count uops per nonzero, not bytes, on latency-bound matrices.** An escape-stream gap decode (+4 uops per nonzero)
   cost 20 percent on short rows; a branch-free flat row loop (row-end bitmap, ~13 uops per nonzero) was 1.2-2x slower
   than the branchy loop despite removing 0.5-0.9 mispredicts per row: fewer nonzeros in the ROB means fewer gathers in
   flight.
8. **Pin the hot-loop code layout (JCC erratum).** On Skylake/Cascade Lake with the JCC-erratum microcode, a loop
   branch that crosses or ends on a 32-byte boundary is not served from the uop cache: identical instructions ran 6-10
   percent slower on small matrices after unrelated code changes. Hot loops in out-of-line 64-byte-aligned functions
   with an entry padding chosen by an objdump check keep the layout stable across experiments.
9. **Beware the winner's curse when comparing against the stored best.** The best run's own score was about 0.4
   percent too optimistic (a lucky small matrix); re-measure the best when a candidate is close and check small-matrix
   families head-to-head in one process.

## What Didn't Work

- **`#pragma omp simd reduction` on the row loop**: short rows 1.2-1.9x slower, long rows unchanged.
- **AVX-512 8-wide row blocks with gathers** to remove row-exit mispredicts: `vgatherdpd` is microcoded and very slow
  under the Gather Data Sampling mitigation (check `/sys/devices/system/cpu/vulnerabilities/gather_data_sampling`);
  emulated gathers cost more per short row than the mispredicts.
- **Branch-free flat row loop** (see 7) and **`#pragma GCC unroll 4`** (no gain on long rows, which are limited by the
  10-12 L1 fill buffers, not the ROB; slower short rows through the remainder dispatch).
- **Non-temporal y stores**: -2 percent on road networks, +3 to +5 percent on long rows.
- **8-bit gaps** (only one matrix would gain), **2D cache blocking for x in L2** (enough reuse per tile only on the
  densest social graphs), **huge-page staging or fusing of the reordered path's per-call permutations** (random-line
  bound, not TLB bound), **THP allocation of compression arrays during preparation** (synchronous 2 MB zeroing made
  preparation 2x slower), **parallel carry fix-up** (-0.4 percent, below noise).
- **Small-matrix comparisons across builds** move by up to 12 percent with code layout alone (see 8).

## Experiment Data

Baseline: faithful port, 56.5 percent of read-only STREAM on large matrices (FEM 90, web 85, social 50, shuffled 24).
After 20 experiments (6 kept): 0.868 of the baseline's time (fem 0.84, mesh 0.78, shuffled 0.79, social 0.89, web 0.91,
nonsym 0.92, hyperbolic 0.92, road 0.94, small 0.95).

## Environment

C++17, g++ 13.3, OpenMP (libgomp), Xeon Silver 4216 (16 cores, OMP_PLACES=cores, OMP_PROC_BIND=close), transparent
huge pages in `madvise` mode, Linux 6.8.
