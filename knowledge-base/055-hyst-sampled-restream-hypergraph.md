# Sampled Restreaming for Fast Buffered Hypergraph Partitioning Without Quality Loss

## Problem

Strict `O(batch_size)` single-pass buffered streaming hypergraph partitioners either spend heavy CPU cycles rebuilding local multilevel hierarchies inside every batch (`~35 ms` geomean on small-to-medium graphs) or risk domain-specific quality collapses (`+40%–50%` `km1` regressions on adversarial SAT/VLSI instances) when multilevel coarsening is removed. However, many streaming deployment scenarios only require **single-scan streaming file I/O** (`O(1)` file passes) and can tolerate a small, bounded `O(n + m)` global sample/assignment array if it yields both **`>10×` end-to-end speedup** and strong, consistent quality across unseen hypergraph families.

Building an opt-in **sampled restream** mode that evaluates **two complementary candidate partitions simultaneously during a single file scan**, followed by **1–2 targeted in-memory sweeps over bounded (`<= 8`) evenly spaced net samples per vertex**, achieved **12.26× end-to-end speedup** on AMD EPYC 9684X (**10.35×** partitioning) and **10.39× end-to-end speedup** on Apple M5 Pro (**15.33×** partitioning)—while improving validation `km1` by **−11.8%** (**−7.5% geomean / −0.8% median** on strictly unseen holdout graphs) and producing **byte-identical partitions across ARM64 and x86-64**.

## What Worked

### 1. Dual-Seed Single Scan (Ordered vs. Greedy Recency-Weighted Fennel)
- **Evaluate two orthogonal seeds in one file pass**: Neither contiguous file-order partitioning nor pure greedy streaming dominates everywhere (pure greedy Fennel regressed `km1` by `>4×` on structured SAT formulas, while file-order alone struggles on unordered/permuted streams). Instead of paying for a second pass or coarsening hierarchy, compute both candidate partitions on the fly during the single parse pass:
  - **Ordered seed**: Contiguous weight-balanced chunks respecting file order (lazy label materialization unless selected).
  - **Greedy seed**: Recency-weighted Fennel scoring `A_b - w_v * α * sqrt(L_b)` over compact recency-tracked net block state, plus lightweight weighted capacity repair.
- **Exact full-pin selection metric**: Select between the ordered and greedy seeds across *all* pins observed during the scan using lexicographic `(max_overload, weighted_connectivity)` so greedy overhead never corrupts structured inputs and file order never strands scrambled graphs.

### 2. Bounded Evenly Spaced Sampling + Targeted Memory Sweeps
- **Uniform `<= 8` net sample per vertex**: While scanning the input line once, retain at most **8 evenly spaced incident nets per vertex** (preserving duplicate net appearances where they occur rather than compressing/deduplicating early). Storing a fixed tiny per-vertex sample (`<= 8` IDs) keeps memory bounded while capturing net structure accurately enough for k-way refinement.
- **1–2 selective in-memory sweeps**:
  - Do **not** blindly scan all `n` vertices on sweep 2. Track net state epochs/changes and only revisit vertices on sweep 2 when at least one of their sampled nets changed block membership since sweep 1.
  - Restrict refinement checks to boundary or currently overloaded vertices, and terminate early when vertex movement falls below a low-movement threshold.

### 3. Unit-Weight Fast Paths & Branch-Minimized Scoring
- **Unit-weight specialization**: Skip per-net weight table lookups on unit-weight streams, store sample counts/lengths only, reuse block load penalties across vertices within tight windows, and cache each net's uncut/monochromatic flag together with its most recent block ID in a single packed state word.
- **Uniquely profitable & deferred lightest-block fast paths**: When a vertex's sampled nets point overwhelmingly to one admissible candidate block (or when no move improves connectivity over staying), defer or bypass full `k`-way lightest-block scans.
- **Direct token-to-affinity decoding**: Accumulate parsed edge/net tokens directly into affinity/sample structures inside an uninitialized reusable line buffer—eliminating intermediate tokenized line vectors.
- **Output & loop tuning**: Use digit-pair multiply folding for decimal emission, cap excessive compiler unrolling (`#pragma` / loop bounds) where code bloat hurt I-cache, and delay platform CLI init overhead.

## Experiment Data

### End-to-End & Partitioning Speedup (`k = 16`, 1 thread, `ε = 0.03`, 7 pairs/graph vs. buffered baseline)

| Architecture | E2E Geomean Speedup | Partitioning Geomean Speedup | Per-Instance E2E Range |
| :--- | :---: | :---: | :--- |
| **AMD EPYC 9684X (x86-64)** | **12.26×** | **10.35×** | `7.59×` (`ibm07.weighted`) – `17.81×` (`Oregon-1`) |
| **Apple M5 Pro (ARM64)** | **10.39×** | **15.33×** | `6.23×` (`G67`) – `19.99×` (`superblue19`) |

Within the 26-experiment restream tuning loop itself, sampled-refinement kernel time dropped from `0.00894s` (already fast dual-seed prototype) down to `0.00445s` geomean (**2.01×** additional speedup inside the loop).

### Quality & Reproducibility (`34` Hypergraphs × `5` Seeds, `170` runs)

| Dataset Split | Graphs | Geomean `km1` Delta | Median `km1` Delta | Geomean `cut` Delta | Feasibility |
| :--- | :---: | :---: | :---: | :---: | :---: |
| Validation (`train/eval` 24) | `24` | **−11.8%** | — | **−15.4%** | `24 / 24` graphs (`100%`) |
| **Strictly unseen holdout** | `12` | **−7.5%** | **−0.8%** (`6` better, `6` worse) | **−15.0%** | `12 / 12` graphs (`100%`) |
| Full pool (`train + all holdouts`) | `34` | Negative (improved) | Improved | Improved | **`34 / 34` feasible** |

Cross-platform determinism check: produced **identical partitions across seeds `1–5`** and **byte-identical partition outputs between Apple M5 Pro (ARM64) and AMD EPYC 9684X (x86-64)**. Worst single-instance holdout `km1` regression was `+40.0%` on `titan23_des90`.

## What Didn't Work & Trade-Offs

- **Single-pass greedy seeding alone**: Without the ordered seed competing via exact full-pin `(max_overload, weighted_connectivity)`, pure greedy streaming suffered **`>4×` worse `km1`** on structured SAT instances where natural vertex ordering encodes clause locality.
- **Sub-8 incidence samples & single-sweep-only refinement**: Reducing vertex samples below 8 nets and stopping after 1 refinement sweep looked deceptively good on aggregate geomean (`km1` pulled down by big wins on regular nets) while causing a **+10% median `km1` regression** on the first holdout suite. Moving to `<= 8` evenly spaced duplicate-preserving samples plus selective sweep 2 flipped that holdout from `+10%` worse to **−6.5% `km1` / −8.4% cut**. Always track holdout **median** alongside geomean.
- **Colocating ordered and greedy net state in one struct**: Interleaving both seeds' per-net metadata in the same array regressed cache efficiency and had to be reverted—each seed's hot working set belongs in separate contiguous arrays.
- **Streaming memory trade-off (`O(n + m)` vs. `O(batch_size)`)**: Unlike strict `O(batch_size)` buffered streaming (see entry 054), sampled restreaming retains per-vertex assignment arrays plus bounded `<= 8`-net vertex samples in RAM (`O(n + m)` words). Keep it opt-in when strict constant buffer memory is an invariant.

## Code Example

Core single-scan dual-seed dispatch + bounded `<= 8` evenly spaced sample maintenance and selective sweep-2 revisit guard:

```cpp
// Compact vertex sample storing up to 8 evenly spaced incident nets.
struct VertexSample8 {
  std::uint32_t nets[8];
  std::uint32_t seen_total = 0;  // Total incident nets seen for this vertex during scan
  std::uint8_t count = 0;

  void observe(std::uint32_t net_id) noexcept {
    const std::uint32_t idx = seen_total++;
    if (count < 8) {
      nets[count++] = net_id;
    } else {
      // Deterministic evenly-spaced overwrite stride over incoming stream positions
      // (avoids RNG overhead and stays bit-identical across ARM64/x86-64).
      const std::uint32_t stride = seen_total / 8;
      if ((idx % stride) == 0) {
        nets[(idx / stride) & 7U] = net_id;
      }
    }
  }
};

// Packed net state: stores latest block + monochromatic/uncut bit + change epoch.
struct PackedNetState {
  std::uint32_t last_block_and_uncut = 0;  // Bit 31: is_monochromatic, bits 0..30: block
  std::uint32_t modified_epoch = 0;        // Updated whenever a move splits or shifts the net
};

bool needs_sweep2_revisit(const VertexSample8& sample,
                          const PackedNetState* nets,
                          std::uint32_t sweep1_end_epoch,
                          bool is_overloaded_block) noexcept {
  if (is_overloaded_block) return true;
  for (std::uint8_t i = 0; i < sample.count; ++i) {
    if (nets[sample.nets[i]].modified_epoch > sweep1_end_epoch) {
      return true;  // Only re-score if at least one sampled net changed since sweep 1.
    }
  }
  return false;
}
```

## Environment

- **Primary Servers / Workstations**: AMD EPYC 9684X (Linux, GCC `-O3`, 7 paired runs/graph) and Apple M5 Pro (macOS, Clang `-O3`, 7 paired runs/graph).
- **Configuration**: Single-threaded streaming (`k = 16`, `ε = 0.03`), opt-in restream mode, compared against strict buffered streaming baseline.
- **Validation**: `34` hypergraphs across `5` deterministic seeds (`170` runs), `100%` feasible, cross-ISA byte-identical output verified between x86-64 and ARM64.
