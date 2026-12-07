# Parallel Multilevel Graph Partitioning Optimization and Knockout Ablation

## Problem

Shared-memory multilevel graph partitioners (such as KaMinPar's `default` configuration: size-constrained label propagation coarsening, recursive multilevel initial partitioning, parallel label propagation refinement, and parallel k-way FM refinement) spend most of their runtime in label-propagation inner loops, subgraph contraction/extraction, and FM boundary/heap maintenance across 4–64+ cores. Optimizing isolated components often stalls because local speedups interact non-linearly across coarsening depth, cache working sets, and load imbalance outliers (`2–10×` regressions on irregular meshes or power-law graphs). Moreover, accumulated optimization stacks frequently carry complexity that only helps in the presence of other patches—or actively hurts cut quality or tail latency on unseen graphs.

Combining an interleaved A/B optimization loop with a post-hoc **systematic commit-level knockout ablation** across a large multi-scale graph suite achieved **1.449×** geomean partitioning speedup (**1.509×** total time) on 18 Apple Silicon threads and **1.537×** geomean partitioning speedup (**−0.32%** edge cut, `536/536` feasible) across 67 graphs (`k ∈ {16, 128}`, 4 & 64 cores) on an AMD EPYC server—while pruning **57 of 89** candidate optimizations and revealing strong non-additive masking effects.

## What Worked

### 1. Fast Paths in Parallel Label Propagation (Refinement & Coarsening)
- **Two-loop CSR interior fast path**: In unweighted or block-homogeneity checks over Compressed Sparse Row (CSR) adjacency lists, partition vertices cleanly into two loops—first check whether all neighbors belong to the current vertex's block using a zero-allocation flat scan. Only boundary vertices ever touch thread-local hash/sparse rating maps (`SparseMap`) or block-weight arrays.
- **Unweighted majority early-stop check**: When scanning neighbors of vertex `u` of degree `d` in block `b`, counting consecutive or total same-block neighbors stops immediately once `internal_count > d / 2` (`floor(d / 2) + 1`), proving `b` already has strict majority without inspecting the remaining edges. This cut finest-level refinement LP time by **8.4%** geomean (**−22.7%** on `delaunay_n24`) without changing move decisions when edge weights are unit.
- **Bypass commit on stay & round-0 active-set elision**: In refinement LP, skip block-weight/active-set bookkeeping when a vertex's best target equals its current block, skip active-set lookups in round 0 (all vertices start active), and use a test-before-write guard (`if (!active[v]) active[v] = 1`) before marking neighbors active to avoid dirtying shared cache lines on already-active hubs.
- **Zero-write round-0 `IN_ORDER` refinement default**: Using sequential-chunk `IN_ORDER` ordering as the refinement LP default eliminated up-front chunk permutation overhead while preserving cut quality.
- **Scoped RAII accumulator for rating maps (`FastAccumulator`)**: Pin a rating map's running entry count `_size` in a local register-allocated RAII guard over the neighbor loop and flush `*_size_ptr = _size` only on scope exit, eliminating repeated memory stores through `this` on every neighbor edge.
- **Coarsening LP leaf/singleton & work caps**:
  - **Degree-1 CSR direct selection**: Match degree-1 vertices directly to their sole neighbor without invoking rating-map machinery.
  - **Lazy favored-cluster lookup & conditional tie materialization**: Only resolve favored-cluster fallbacks if a singleton would remain unmatched, and only materialize reservoir tie-breaking vectors once `>= 2` tied best targets exist.
  - **Hoist eligibility checks & final-round elision**: Pre-filter cluster-size eligibility outside inner rating scans when possible, and skip active-set writes on the final coarsening LP round.
  - **Scale-aware iteration caps**: Cap coarsening LP at 4 rounds for `n >= 100k` and 3 rounds for dense graphs (`n >= 1M && m >= 3n`), reserving aggressive multi-round scans for sparse irregular networks where extra rounds protect edge cut.

### 2. Contraction, Subgraph Extraction, and Initial Partitioning
- **Zero-atomic per-worker prefix sums**: Replace global atomic increments during subgraph extraction and remapping with per-worker prefix-sum offsets, eliminating cross-core cache-line bouncing at 16–64 threads.
- **Flat contraction structures**:
  - Cache remapped coarse node IDs in a flat array (`coarse_node`) rather than chasing indirections.
  - Reserve coarse node and edge index ranges via a lightweight spinlock batch reservation rather than per-edge/per-node synchronization.
  - Inline hot hash slots into `FlatContractionMap` and size hash probe ranges by vertex degree for small clusters, deferring slow Phase-2 storage solely to overflowing clusters.
  - Count internal coarse edges directly on CSR slices.
- **Demand-driven recursive coarsening & lazy subgraph extraction**: Size recursive coarseners dynamically to the *current* subproblem rather than static global bounds, extract subgraphs lazily during asynchronous recursive initial partitioning, and specialize `InitialCoarsener` loops for weighted vs. unweighted graphs.

### 3. K-Way FM & Priority-Queue Mechanics
- **Fuse edge-cut accumulation & initial degree tracking**: Accumulate cut weights and weighted degrees directly inside the initial boundary/queue-seeding pass instead of taking a separate graph pass, specializing weighted vs. unweighted paths.
- **Rebuild subsequent FM queues from boundary candidates**: Maintain incremental boundary candidate sets rather than re-scanning the entire graph between localized FM passes.
- **Random forward/reverse scan order + Floyd bottom-up heap build**: Alternate scan direction randomly instead of building shuffle permutations, and replace `O(n log n)` top-down heap insertions with `O(n)` Floyd bottom-up heapification when initializing FM priority queues.

### 4. Interleaved A/B Benchmarking & Systematic Knockout Ablation
- **Paired interleaved A/B timing**: Always interleave baseline and candidate runs on the same pinned run (e.g., `B, C, C, B` or alternating per instance/seed) inside tight loops. On thermally constrained laptops/workstations, running all baseline trials followed by all candidate trials introduced **+9% to +12.5%** systematic thermal/frequency drift—larger than individual algorithmic gains.
- **Commit decomposition + knockout ablation**: After stacking 17 multi-round patches, decomposing the diff into **91 atomic commits** and running systematic single-commit (`54`) and group (`13`) knockout ablations across a 67-graph suite stripped **57 of 89 optimizations**—simultaneously making the code faster (**1.064×** geomean over the unreduced stack), improving edge cut (**−3.03%** vs. unreduced stack; **−0.32%** vs. upstream `main`), eliminating a `10×` outlier (`Queen_4147`: `3.617s → 0.311s`), and shrinking the final diff to 34 commits across 23 files (`+1,351 / −438` lines).
- **Expect strong non-additive masking**: An optimization can look redundant on an unoptimized branch (`<0.2%` impact for the scoped RAII `FastAccumulator`) yet become critical (**+11.7%** regression if removed) once competing rating-map micro-optimizations are pruned. Similarly, removing the dense-level 3-round cap cost **+3.9%** and removing incremental FM queues cost **+4.8%** after neighboring heuristics were stripped.

## Experiment Data

### Multi-Round AAE Progression (Apple M5 Pro, 18 threads, `-P default -e 0.03`)

Interleaved A/B evaluation across 10 diverse benchmark graphs (up to 18.3M nodes / 430M edges, 3 seeds × `k ∈ {16, 64}`, 120 paired runs) plus a 5-graph held-out suite (40 paired runs):

| Metric | Baseline | Optimized (9 Rounds, 17 kept / 32 runs) | Delta / Speedup |
| :--- | :---: | :---: | :---: |
| Main 10-graph partitioning geomean | `0.4201 s` | `0.2900 s` | **1.449×** (`−30.98%`) |
| Main 10-graph summed total time | `10.343 s` | `6.852 s` | **1.509×** (`−33.75%`) |
| Main 10-graph edge cut geomean | `894,488` | `892,842` | **−0.184%** (`all_feasible = 1`) |
| Held-out 5-graph partitioning geomean | `0.1727 s` | `0.1257 s` | **1.374×** (total **1.286×**) |
| Held-out 5-graph edge cut ratio | `1.000` | `0.874` | **−12.59%** (`all_feasible = 1`) |
| Sequential unit/integration tests | — | `558 / 558` passed | Zero regressions (`1` config skip) |

Per-phase summed time ratios (`candidate / baseline`) on the 10-graph M5 Pro suite:
- `refine_lp`: `0.542×` (`0.482×` simple geomean)
- `coarsen_lp`: `0.585×` (`0.632×` simple geomean)
- `init_part`: `0.731×` (`0.686×` simple geomean)
- `rearrange`: `0.742×` (`0.672×` simple geomean; `hugebubbles-00000` dropped to `0.023×`)
- `contract`: `0.828×`, `other`: `0.827×`, `balancer`: `0.859×`

### Full Knockout Ablation (AMD EPYC 7702, 67 graphs, `k ∈ {16, 128}`, 4 & 64 cores, 536 runs)

An 11-graph screening panel (`65K–67M` nodes; repeated controls varied `1.411×–1.445×`, so 2-seed confirmation was required before keeping any deletion) reduced 89 candidate optimizations to 32 surviving optimizations (+ 2 portability/initialization fixes):

| Comparison | Geomean Speedup | Edge Cut Delta | Notes |
| :--- | :---: | :---: | :--- |
| Final 34-commit stack vs. `main` | **1.537×** (`−35.0%`) | **−0.32%** | `536/536` feasible |
| Final 34-commit stack vs. unreduced split branch | **1.064×** | **−3.03%** | Eliminated `Queen_4147` `k=4` outlier (`3.617s → 0.311s`) |
| Final 34-commit stack vs. raw 9-round AAE head | **1.065×** | **−3.32%** | Cleaner diff (`23` files, `+1351/−438`) |
| Post-ablation: unweighted majority early stop (4 pinned cores, `k=64`) | **−8.4%** finest LP | unchanged | `−22.7%` on `delaunay_n24`, `−0.3%` total |
| Post-ablation: generic `adjacent_nodes()` fallback for compressed graphs | **−16.5%** LP | `+0.8%` | `−2.6%` total vs. slow compressed path |

### Portability Advice Discovered During Cross-Compiler CI
- **Compiler/stdlib portability**: Avoid `std::atomic_flag::test` (C++20) when targeting older libstdc++ toolchains such as `manylinux`, and validate hash/collector dispatch (e.g., `FlatContractionMap::entries()`) under both GCC and Linux Clang before merging.
- **Borrowed-span capacity initialization**: When wrapping preallocated or overcommitted spans (`StaticArray`), explicitly initialize secondary capacity/bounds metadata (`_unrestricted_size(size)`) rather than leaving derived limits uninitialized.

## What Didn't Work

- **Streamed/shuffled refinement chunks & chunk planning**: Eliminating streamed-chunk planning yielded a **1.142×** group speedup during ablation and eradicated a catastrophic `10×` regression on `Queen_4147` (`0.673s → 6.040s`, `5.730s` stuck in fine-level initial partitioning).
- **Full `internal > external` pre-scan across all graphs**: While an unweighted majority stop (`internal > d/2`) helped, scanning both internal and external weight sums up front fired on 39% of boundary visits (`89.8%` on `delaunay_n24`, `54.0%` on `com-lj`, only `15.0%` on `recomp_sources1GB_9`) and forced a double edge scan on misses—improving `com-lj` by `18.3%` while regressing weighted `recomp` by **+18.7%** (`−0.7%` LP / `+0.1%` total geomean). Keep early-exit majority checks unweighted and forward-only.
- **Blunt 3-iteration coarsening LP cap on sparse road networks**: Capping LP to 3 rounds regardless of density degraded `italy.osm` cut quality by **+1.40%**. Gate aggressive caps on both scale and average degree (`n >= 1M && m >= 3n`).
- **Replacing direct CSR loops with generic `adjacent_nodes()` lambda wrappers**: Regressed CSR refinement LP by **+19%** due to dependent pointer loads and missed inlining of `SparseMap::operator[]`. Keep the direct CSR fast path and use generic iteration only as a compressed-graph fallback.
- **Naive compiler/memory micro-tweaks**: Adding manual `__builtin_prefetch` regressed coarsening LP by **+9.4%**; lock-free `tbb::parallel_invoke` with per-split subgraph memory allocations regressed `init_part` by **+2.8%**; incremental `FlatContractionMap` growth regressed `init_part` by **+6.6%**; double-scanning `OverloadBalancer` interior vertices regressed `balancer` by **+25.9%**; removing redundant `__restrict__` pointers in the CSR visitor produced byte-identical GCC x86 code (`+0.17%–0.51%`, pure noise).

## Code Example

Two high-leverage patterns from the surviving optimization set: (1) a register-pinned RAII size guard for thread-local sparse accumulators, and (2) a two-loop unweighted CSR visitor with `floor(d/2) + 1` majority early stop.

```cpp
// Pattern 1: Register-pinned RAII size guard for thread-local sparse rating maps.
// Eliminates repeated loads/stores through `this->_size` inside hot neighbor loops.
struct ScopedMapSize {
  std::size_t* target;
  std::size_t size;

  explicit ScopedMapSize(std::size_t* ptr) noexcept : target(ptr), size(*ptr) {}
  ~ScopedMapSize() noexcept { *target = size; }

  ScopedMapSize(const ScopedMapSize&) = delete;
  ScopedMapSize& operator=(const ScopedMapSize&) = delete;

  template <typename Map>
  void add(Map& map, std::uint32_t key, std::int64_t delta) noexcept {
    // Update flat slot or append new entry incrementing local register `size`.
    map.accumulate_with_size(key, delta, size);
  }
};

// Pattern 2: Two-loop unweighted CSR interior fast path + strict-majority early stop.
template <typename RatingMap>
bool visit_unweighted_csr_and_seed(
    const std::uint32_t* row_ptr, const std::uint32_t* col_idx,
    const std::uint32_t* part, std::uint32_t u, std::uint32_t u_block,
    RatingMap& ratings) {
  const std::uint32_t begin = row_ptr[u];
  const std::uint32_t end = row_ptr[u + 1];
  const std::uint32_t majority_threshold = (end - begin) / 2 + 1;

  std::uint32_t i = begin;
  std::uint32_t internal_deg = 0;

  // Loop 1: Stay out of RatingMap entirely while all edges stay in u_block.
  for (; i < end; ++i) {
    const std::uint32_t nb_block = part[col_idx[i]];
    if (nb_block != u_block) {
      // Seed RatingMap only once a boundary edge is seen, using accumulated internal_deg.
      ratings.clear();
      ratings.insert(u_block, internal_deg);
      ratings.insert(nb_block, 1);
      ++i;
      break;
    }
    ++internal_deg;
  }

  if (i == end && internal_deg == (end - begin)) {
    return false;  // Pure interior vertex: no move possible, zero RatingMap writes.
  }

  // Loop 2: Boundary vertex; short-circuit immediately if strict majority is proven.
  for (; i < end; ++i) {
    const std::uint32_t nb_block = part[col_idx[i]];
    if (nb_block == u_block && ++internal_deg >= majority_threshold) {
      return false;  // u_block has > degree/2 edges -> no external block can beat it.
    }
    ratings.add(nb_block, 1);
  }
  return true;
}
```

## Environment

- **Workstation**: Apple M5 Pro (`18` threads), macOS, Apple Clang / libc++, `k ∈ {16, 64}`, 10-graph main suite + 5-graph held-out suite, 120 + 40 interleaved paired runs.
- **Server / Ablation**: Dual-socket AMD EPYC 7702 (`64` cores total, `4` & `64` core configs and `4` pinned-core follow-ups), Linux, GCC 15.2.0 (`-O3`), 67-graph suite (UFM-32 format, `k ∈ {16, 128}`, 536 runs).
- **Verification**: `558/558` sequential CTest tests passed; cross-compiler CI validated under GCC and Linux Clang.
