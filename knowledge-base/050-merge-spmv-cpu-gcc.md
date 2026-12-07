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
   run as int32 start + uint8 length (about 0.6 B per nonzero; a 16-bit relative start excluded every row with one
   large jump, which a synthetic scattered-block matrix exposed: absolute starts gained 4-6 percent more on web graphs)
   and computing it with two masked 8-lane FMAs on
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
7. **Stencil-pattern dictionaries.** Structured-grid matrices repeat a few gap sequences row after row (nlpkkt200:
   all rows; channel: 92 percent). A per-chunk dictionary of up to 255 patterns (1-byte id per row, gaps read from an
   L1-resident table, exact memcmp check) cut index bytes from 2.2 to 0.2-0.4 per nonzero: -12 and -9 percent on those
   matrices. It must be built lazily and gated by a nonzero-weighted sample, or its preparation cost on irregular and
   web matrices outweighs the gain.
8. **Binned short rows.** Grouping each chunk's rows by length (fixed-trip unrolled loops per class) removes the
   row-exit mispredicts of short IRREGULAR rows (road networks -8 percent); uniform short rows (no mispredicts) and
   random-x matrices do not gain. Separate out-of-line functions per class, and an empty asm on the row index to keep
   g++ from vectorizing across rows with emulated gathers.
9. **Order the trials by expected payoff and encode lazily.** Fixed per-matrix costs (preparation plus exploration calls
   in slower modes) were 3-5 percent of 100 calls on 1-5 ms matrices; trying runs first where they halve the index
   bytes and encoding each format only when it is about to be tried gave -0.8 percent overall.
10. **Column-sorted row blocks for graphs whose numbering scatters x.** On social graphs x is about the size of the L3
    and CSR order reads it randomly (orkut: 61 percent of nonzeros miss L2, hit L3): latency, not bandwidth, bounds
    them. Cutting the rows into blocks of about nnz / (8 threads) nonzeros (at most 32768 rows, y slice in L2) and
    ordering each block's nonzeros by column bucket (65536 buckets; no sort inside a bucket) turns the x accesses into
    an ascending, prefetchable stream: orkut, orkut.nonsym and a 1.5-nonzero-per-row mesh 0.53-0.77 of the baseline,
    -3.5 percent overall. Gate: L_cur > 0.5 and a sampled line reuse of at least 2 inside a block; try it before other
    formats. Three non-obvious details mattered: build it in place (packed sort words in the value slots, counting
    scatter straight from the CSR arrays: per-thread radix buffers retained in glibc arenas broke the one-copy memory
    budget), balance blocks by nonzeros (power-law rows), and decode the 16-bit column steps with a sign-extending
    load (an unsigned-compare-then-extend form cost 25 percent per call).
11. **Make the per-call permutations of a reordered path cheap, then fuse them.** With x and y kept in the original
    numbering, a reordered matrix needs a gather of x and a scatter of y every call; done directly these are random DRAM
    accesses (16.7M doubles: 18 ms gather + 24 ms scatter of a 62 ms call). A two-pass bucketed permutation (stream the
    source into L2-sized destination blocks, then write each block) halves them; streaming each fully overwritten block
    out with non-temporal stores removes the read for ownership (another 6 percent); letting the SpMV write each row
    straight into the scatter's first-pass buffer (a per-row position array) removes the reordered y round trip
    (another 10 percent). del24.shuf went from 0.56 to 0.46 of the baseline, LiveJournal.shuf from 0.77 to 0.63.
12. **Software prefetch pays on dependent random chains, not on SpMV streams.** Preparation code of a reordering
    (BFS frontier rp[u] -> col -> visited; reordered copy rp[perm[i]] -> col/val -> inverse permutation) is a chain of
    dependent random loads that out-of-order execution cannot overlap; prefetching each stage a few rows ahead cut BFS
    by 38 percent and the permuted build by 22 percent. Huge pages for those random lookup tables (inverse permutation,
    visited flags) cut another 20 percent of the build. (In the SpMV kernels themselves prefetch never helped.)
13. **Read for ownership is a hidden 8 bytes per row in every fully overwritten output.** Accumulating a block's y
    slice in an L2 scratch slice and streaming it out with non-temporal stores helped road networks 5 percent, but hurt
    where the output partly stays in cache; make it a timed trial rather than a gate.
14. **Count uops per nonzero, not bytes, on latency-bound matrices.** An escape-stream gap decode (+4 uops per nonzero)
   cost 20 percent on short rows; a branch-free flat row loop (row-end bitmap, ~13 uops per nonzero) was 1.2-2x slower
   than the branchy loop despite removing 0.5-0.9 mispredicts per row: fewer nonzeros in the ROB means fewer gathers in
   flight.
15. **Pin the hot-loop code layout (JCC erratum).** On Skylake/Cascade Lake with the JCC-erratum microcode, a loop
   branch that crosses or ends on a 32-byte boundary is not served from the uop cache: identical instructions ran 6-10
   percent slower on small matrices after unrelated code changes. Hot loops in out-of-line 64-byte-aligned functions
   with an entry padding chosen by an objdump check keep the layout stable across experiments.
16. **Beware the winner's curse when comparing against the stored best.** The best run's own score was about 0.4
   percent too optimistic (a lucky small matrix); re-measure the best when a candidate is close and check small-matrix
   families head-to-head in one process. Real gains of 0.3-0.5 percent each (below single-run resolution) were made
   measurable by bundling three pre-validated changes on disjoint code paths, declared as a bundle upfront.
17. **Know which side of the comparison drifts.** Between full runs the whole machine drifted by up to 1.5 percent
   (baseline and candidate both slower, the faster candidate less). A same-run ratio then flatters the candidate, a
   pooled baseline penalizes it, and a small-matrix outlier can come from the baseline alone (per-rep times showed the
   candidate stable and the baseline noisy). For changes confined to some code paths, compare only the affected
   matrices and use the untouched ones as a drift control; keep path-specific code out of the shared hot driver
   (separate template instantiations), or every matrix becomes "affected".
18. **Small matrices need their own lean driver; test sizes the training set lacks.** Generated matrices of 10k-200k
   rows (absent from training) were up to 2x slower than the baseline: the chunk-stealing driver's fixed per-call cost
   (atomics, carry slots, fix-up region) dominates calls of a few microseconds. Where (m + nnz) <= threads x 65536, a
   lean path (own chunks only for K <= 2 chunks per thread, otherwise stealing with a load check before the
   fetch_add, serial carry fix-up after the join) brought them to at most 1.11x and made the smallest training matrix
   12 percent faster. For the other cache-resident matrices, alternating the walk direction on odd calls (each thread
   starts where it ended, so its last-touched lines are still in L2) gained 1-3 percent.
19. **A training-score keep rule cannot accept robustness fixes; declare them before the held-out run.** Two
   generated shapes still lost (tall 2M x 20k with x in L2: 1.17; 80 percent empty rows, whose mean row length over
   ALL rows looked short: 1.13). Gating column-sorted blocks on x larger than the L2 and measuring row length over
   non-empty rows fixed both (0.99, 1.00) without changing any training decision; it was merged by the user as a
   declared experiment before the one held-out evaluation, not chosen after it.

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
- **Software prefetch in the SpMV kernels** (x 64 nonzeros ahead: social graphs 2-20 percent slower; page-ahead prefetch of the
  matrix streams: neutral to +5 percent): outstanding misses are already at the fill-buffer limit and the streamers
  cover the streams.
- **Degree-based grouping (DBG) of columns** for social graphs: their crawl orders already carry locality that the
  grouping destroys (1.02-1.13 slower); only a randomly permuted graph gained.
- **Propagation blocking** would suit random-x matrices but needs a CSC copy plus an nnz-sized bin buffer (about 1.7
  matrix copies), beyond a one-extra-copy budget.
- **Length binning up to 16** for medium rows (Delaunay meshes, 3-15 per row): no gain; their cost is not the branch.
- **Two accumulators** in the gap decode (FMA chain not the limit: memory is), **grouping gap rows by format** inside
  chunks (indirection costs every row more than the mixed-row mispredicts), **two-level scatter** for the column-sorted
  build with an absolute coarse digit (local blocks overflow one bucket), **128 or 256 chunks per thread** (neutral).
- **Reordering + column-sorted blocks for randomly permuted social graphs**: -17 percent on that matrix with a trigger
  based on sampled local clustering (community structure 0.2 vs random graphs 0.0; BFS-ball locality cannot tell them
  apart, its floor is about 1/degree), but one matrix of 33 was below what two full runs resolve.
- **Larger column-sorted blocks** (rows up to 65536, half as many blocks): the standalone probe gained 8-9 percent on
  two graphs, integrated it lost elsewhere and flipped a reuse-based gate; **fewer or more column buckets** (2^12-2^18):
  2^16 balances call time against build time; **direct scatter of values** in the block build (no packed words):
  faster on most graphs, slower where each entry touches three random lines; **3-byte block index** (15-bit row,
  9-bit step): 5-13 percent slower per call (extraction work).
- **Streamed y for row-chunk kernels**, **streamed huge-page x copy** (x about the size of the L3 stays partly cached
  otherwise), **bitmap visited set in BFS** (atomic contention), **alternative orderings** (Cuthill-McKee, degree)
  instead of BFS for column-sorted blocks (within a few percent), **8-bit gaps with an escape stream** (decode cost
  cancels the byte savings), **runs tried whenever no larger than gaps** (short runs decode slower than scalar gaps).
- **Software write-combining** (L1 staging + non-temporal full lines) for the bucketed gather's first pass: at most 2
  percent on one matrix, slower for 5M elements. **Exact-length bins with 16-bit gaps**: an offline probe promised 12-15
  percent on structured matrices; implemented as a timed format it gave 1 percent (merge-path chunks already hide the
  row-exit cost on long rows). Bandwidth-bound gap matrices run at 84-89 GB/s vs 89.5 GB/s for a pure stream of the
  same arrays: at the roof of their format.
- **Small-matrix comparisons across builds** move by up to 12 percent with code layout alone (see 11); per-repetition
  ratios of a 55 us-per-call matrix span 0.76-1.08 even in one process.

## Experiment Data

Baseline: faithful port, 56.5 percent of read-only STREAM on large matrices (FEM 90, web 85, social 50, shuffled 24).
After 52 experiments (20 kept): 0.782 of the baseline's time (three runs 0.7816-0.7855; shuffled 0.63, mesh 0.75,
fem 0.78, social 0.78, nonsym 0.79, road 0.80, web 0.84, small 0.89, hyperbolic 0.92); with the declared robustness
fix (19) 0.783. **Held-out evaluation (17 matrices, run once, all codes interleaved in one process): 0.791 of the
baseline (1.26x), no matrix slower (0.54-0.995), every call of every matrix correct.** Same run: textbook row-parallel
CSR 1.28, MKL inspector-executor 1.18, and the CSR5 session's final code (entry 049) 0.99 of the merge-based port;
against the CSR5 port the merge final is 0.646, the CSR5 final 0.809. Starting from the stronger baseline paid more
than tuning the weaker one. Noise of the best against an identical copy in one run:
0.02 percent (families within 0.14 percent); drift between runs up to 1.5 percent. Open opportunity: the reorder gate
is now conservative (a randomly permuted road network would gain 21 percent from reordering, but recalibrating the
gate puts it exactly at the margin). Robustness check on 7 synthetic structures absent from the
training set (uniform, band, scattered 8x8 blocks, long rows, power law, tall, wide) and generated matrices of 1k-2M
rows: remaining slowdowns one nonzero per row 1.04-1.09, a skewed 200k-row matrix 1.08.

## Environment

C++17, g++ 13.3, OpenMP (libgomp), Xeon Silver 4216 (16 cores, OMP_PLACES=cores, OMP_PROC_BIND=close), transparent
huge pages in `madvise` mode, Linux 6.8.
