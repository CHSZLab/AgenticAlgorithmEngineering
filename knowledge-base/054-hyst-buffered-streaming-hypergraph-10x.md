# Buffered Streaming Hypergraph Partitioning: 3× Bit-Identical and 10× Quality-Preserving Speedups

## Problem

Single-pass buffered streaming hypergraph partitioners (`O(batch_size)` buffer memory, strict batch-by-batch vertex commitment) spend a disproportionate share of end-to-end runtime outside algorithmic core kernels when graphs are small-to-medium (`35 ms` geomean processing time at `k = 16`, batch size `2,048`, 1 thread, `ε = 0.03`). Startup library initialization, dense-vector graph representations, ASCII decimal parsing/formatting, redundant coarsening sweeps, and poor cache layout dominate total runtime—while naive algorithmic shortcuts to push past `3×` easily destroy connectivity (`km1`) or violate balance on weighted instances or unseen graph families.

Splitting optimization into two disciplined stages—**(1) a byte-identical engineering pass (`3.03×–3.40×` end-to-end)** followed by **(2) a quality-preserving algorithmic redesign (`10.17×` ARM64 / `11.13×` x86-64 end-to-end)** validated across **70 hypergraphs × 5 seeds (`350/350` feasible)**—achieved an order-of-magnitude speedup while actually improving geomean `km1` (**−3.1%**) and cut (**−9.1%**).

## What Worked

### Stage 1: Byte-Identical Speedups (`3.03×` ARM64 / `3.40×` x86-64)
1. **Lazy heavyweight backend loading (`2.302×` E2E wall / `1.975×` proc)**: Linking shared-memory backend libraries (e.g., `Mt-KaHyPar` + PIC Abseil) eagerly runs heavy static constructors and symbol binding on every invocation even when executing the streaming path. Loading optional backends lazily (`dlopen`/deferred factory) cut end-to-end wall time by more than half with bit-identical output.
2. **Audit release build flags (`1.267×` proc / `1.179×` wall)**: Misconfigured assertion levels left debug checks active in release builds; aligning release assertion macros plus enabling LTO/IPO (`1.043×` proc / `1.032×` wall) removed hidden overhead immediately.
3. **Contiguous streaming storage & interning (`0.0230s → 0.0189s` proc)**:
   - Replace per-vertex/per-net heap vectors with compact contiguous storage, string/ID interning, and movable net pin buffers (`0.0183s → 0.0165s`).
   - Collapse singleton net-block histories into flat inline block IDs rather than allocating small auxiliary lists for single-entry nets.
   - Defer platform framework initialization (e.g., macOS `CoreFoundation` startup cost in CLI utilities) until needed.
4. **Zero-allocation incidence parsing & digit-pair output folding (`0.0172s → 0.0160s` proc)**:
   - Parse ASCII hypergraph lines directly into reusable incidence spans instead of splitting strings into temporary `std::vector<std::string>` tokens.
   - Buffer ASCII partition output and fold two decimal digits at a time via word-sized arithmetic / lookup pairs (`100`-entry pair tables).
5. **Exact math caching**: Cache repeated Fennel penalty powers (`L_b^γ`) using exact `std::pow` values from the target libm so fast-path lookups remain bit-for-bit identical to uncached evaluation.

### Stage 2: Quality-Preserving Buffered Redesign (`10.17×`–`11.13×` End-to-End)
1. **Bounded SIMD unit-weight prescan (`0.287 ms` geomean)**: Before committing to general weighted paths, scan the first fixed `262 KB` I/O window with SIMD/SWAR primitives to detect unit vertex/net weights and measure rough stream regularity cleanly.
2. **One-sweep unit coarsening + medium-net sampling (`4.16×` ARM64 / `4.42×` x86-64, `−2.3%` km1, `−4.1%` cut)**: Inside each buffer, run a single-sweep unit-weight affinity coarsening pass combined with bounded sampling of medium-sized nets, and skip permanently infeasible heavy vertices early so inner Fennel loops never re-evaluate impossible target blocks (`1.022×`).
3. **Heavy-vertex capacity reserve (`2.18×` on weighted VLSI instances)**: Reserve headroom in target block capacities proportional to pending heavy vertices in the active buffer. This fixed baseline balance violations on skewed weighted benchmarks (`IBM07`) while improving weighted `km1` by **−4.8%**.
4. **Two-level bounded affinity forests + direct buffer solver (`8.13×` ARM64 / `9.33×` x86-64)**: When block capacity is comparable to buffer size, skip multilevel overhead entirely via a direct buffer solver using contiguous occupancy tracking and integer score lanes (`uint32`/`int32` instead of floating-point penalty arithmetic inside hot loops). Otherwise, build a bounded two-level affinity forest in place.
5. **First-buffer rectangular-stream routing (`9.84×` ARM64, `14.08×` proc)**: Detect evenly recurring nonsaturating nets within the first buffer and route qualifying regular streams through a lightweight shared direct file-order solver, avoiding repeated graph reconstruction across homogeneous batches.
6. **Grouped pin slots & single-pass completed-seed scoring (`10.17×` ARM64 / `11.13×` x86-64 E2E)**: Co-locate pin slots by net/vertex group and score completed seed pins once per active net rather than revisiting pins redundantly across candidate blocks.

## Experiment Data

### End-to-End Progression Across Machines (`k = 16`, batch `2,048`, 1 thread, `ε = 0.03`)

| Milestone | Key Change | Apple M5 Pro E2E (Proc) | AMD EPYC E2E (Proc) | Quality Status |
| :--- | :--- | :---: | :---: | :--- |
| Baseline (buffered) | Initial `35.05 ms` proc geomean | `1.00×` (`1.00×`) | `1.00×` (`1.00×`) | Baseline (`1` weighted infeasibility) |
| Stage 1 Round 1 | Lazy alloc + fast parsing basics | `1.14×` (`1.23×`) | `1.10×` (`1.20×`) | `240/240` byte-identical |
| Stage 1 Round 2 | Lazy backend + release asserts + flat storage + digit folding | **`3.03×`** (`2.69×`) | **`3.40×`** (`2.14×`) | **100% byte-identical** |
| Stage 2 (`+1-sweep`) | 1-sweep unit coarsen + medium-net sampling | `4.16×` | `4.42×` | `−2.3%` km1, `−4.1%` cut |
| Stage 2 (`+forests`) | 2-level bounded forests + integer lanes + direct solver | `8.13×` | `9.33×` | Preserved across primary/holdout |
| Stage 2 (`+rect-stream`) | First-buffer rectangular stream direct file-order solver | `9.84×` (`14.08×`) | — | Preserved |
| **Final Stage 2** | Grouped pin slots + single-pass active-net seed scoring | **`10.17×`** (`14.90×`) | **`11.13×`** (`11.68×`) | **`350/350` feasible** |

Final per-instance E2E speedup ranged from **`6.69×`** (`G67`) to **`16.56×`** (`sat14_6s130`) on Apple M5 Pro (14 paired runs/graph), and **`11.13×`** geomean (`11.68×` proc) on AMD EPYC 7702 (7 paired runs/graph).

### 70-Hypergraph × 5-Seed Quality Validation (Final Stage 2 vs. Baseline)

| Suite | Graphs | Feasible Runs | `km1` Geomean Ratio | `cut` Geomean Ratio |
| :--- | :---: | :---: | :---: | :---: |
| Primary suite | `10` | `50 / 50` | `0.939` (`−6.1%`) | `0.910` (`−9.0%`) |
| Holdout 1 | `12` | `60 / 60` | `0.863` (`−13.7%`) | `0.816` (`−18.4%`) |
| Holdout 2 | `12` | `60 / 60` | `1.042` (`+4.2%`) | `0.933` (`−6.7%`) |
| Holdout 3 | `12` | `60 / 60` | `0.944` (`−5.6%`) | `0.918` (`−8.2%`) |
| Holdout 4 | `12` | `60 / 60` | `1.023` (`+2.3%`) | `1.022` (`+2.2%`) |
| Holdout 5 | `12` | `60 / 60` | `1.009` (`+0.9%`) | `0.868` (`−13.2%`) |
| **All 70 Hypergraphs** | **`70`** | **`350 / 350`** | **`0.9689` (`−3.1%`)** | **`0.9090` (`−9.1%`)** |

Aggregate medians across all 70 hypergraphs: `km1_median = 0.9977`, `cut_median = 0.9617`. (`km1` increased on `33/70` instances, worst single-instance outlier `+47.9%`; zero balance violations vs. baseline failure on weighted `IBM07`).

## What Didn't Work

- **Overfitting buffered heuristics to small benchmark sets**: An aggressive shortcut reached `9.78×` (M5 Pro) and `11.22×` (EPYC) and passed both the primary 10 graphs and initial 12 holdouts cleanly—yet **blew up by `+51.6%` `km1` and `+29.1%` cut** when evaluated on 12 additional unseen holdout graphs (`holdout2`). Streaming optimizations must be checked against multiple independent held-out domain suites (`SAT`, `VLSI`, `social/web`, `sparse matrices`) before keeping.
- **Naive direct solver without structural checks**: Routing buffers unconditionally through a simplified direct solver degraded `km1` by **+4.6%**. Guard direct routing behind explicit stream-regularity (`rectangular`) and block-capacity criteria.
- **Precomputing net contributions per coarsening level**: Materializing per-level net contribution tables up front added more allocation and memory traffic than lazy inline evaluation saved.
- **Bitset block enumeration on large nets**: Replacing compact slot scans with wide bitsets regressed cache locality when nets spanned many blocks or grew large.

## Code Example

Two reusable patterns from Stage 1 and Stage 2: (1) integer score lanes + heavy-vertex feasibility pruning during buffered placement, and (2) branchless two-digit ASCII formatting for fast partition output.

```cpp
// Pattern 1: Integer Fennel score lanes with early heavy-vertex capacity pruning.
// Avoids floating-point pow() and skips overloaded target blocks before net loops.
struct BlockState {
  std::uint64_t load = 0;
  std::uint64_t capacity = 0;
  std::uint32_t penalty = 0;   // Pre-scaled integer Fennel penalty f(load)
  std::uint32_t last_epoch = 0;
  std::uint32_t gain = 0;
};

std::uint32_t select_block_integer_lane(
    const std::uint64_t vertex_weight,
    const std::uint32_t epoch,
    const std::uint32_t* incident_nets_begin,
    const std::uint32_t* incident_nets_end,
    const std::uint32_t* net_rep_blocks,  // Compact rep block(s) per active net
    BlockState* blocks,
    std::uint32_t k) noexcept {
  // 1. Accumulate connectivity gain into epoch-stamped integer lanes.
  for (const std::uint32_t* it = incident_nets_begin; it != incident_nets_end; ++it) {
    const std::uint32_t b = net_rep_blocks[*it];
    if (b < k) {
      if (blocks[b].last_epoch != epoch) {
        blocks[b].last_epoch = epoch;
        blocks[b].gain = 0;
      }
      blocks[b].gain += 1;
    }
  }

  // 2. Pick best feasible block; skip blocks violating vertex_weight headroom.
  std::uint32_t best_b = k;
  std::int64_t best_score = std::numeric_limits<std::int64_t>::min();
  for (std::uint32_t b = 0; b < k; ++b) {
    if (blocks[b].load + vertex_weight > blocks[b].capacity) continue;
    const std::uint32_t g = (blocks[b].last_epoch == epoch) ? blocks[b].gain : 0;
    const std::int64_t score =
        static_cast<std::int64_t>(g) - static_cast<std::int64_t>(vertex_weight) * blocks[b].penalty;
    if (score > best_score) {
      best_score = score;
      best_b = b;
    }
  }
  return best_b;
}

// Pattern 2: Word-sized digit-pair ASCII table for partition file emission.
inline char* write_u32_pair_folded(char* out, std::uint32_t value) noexcept {
  static constexpr char kDigits[201] =
      "0001020304050607080910111213141516171819"
      "2021222324252627282930313233343536373839"
      "4041424344454647484950515253545556575859"
      "6061626364656667686970717273747576777879"
      "8081828384858687888990919293949596979899";
  char buf[16];
  int pos = 16;
  while (value >= 100) {
    const std::uint32_t q = value / 100;
    const std::uint32_t r = value - q * 100;
    value = q;
    pos -= 2;
    buf[pos] = kDigits[2 * r];
    buf[pos + 1] = kDigits[2 * r + 1];
  }
  if (value >= 10) {
    pos -= 2;
    buf[pos] = kDigits[2 * value];
    buf[pos + 1] = kDigits[2 * value + 1];
  } else {
    buf[--pos] = static_cast<char>('0' + value);
  }
  const int len = 16 - pos;
  std::memcpy(out, buf + pos, static_cast<std::size_t>(len));
  return out + len;
}
```

## Environment

- **Primary Development Workstation**: Apple M5 Pro, macOS, C++20 (`-O3`, LTO/IPO enabled), single-threaded streaming (`k = 16`, `batch_size = 2,048`, `ε = 0.03`).
- **x86-64 Validation Servers**: Dual-socket AMD EPYC 9684X and AMD EPYC 7702, Linux, GCC (`-O3`), 7 paired timing runs/graph on EPYC 7702, 5–7 paired runs/graph on EPYC 9684X.
- **Validation Scope**: `240/240` byte-identical checks for Stage 1; `70` hypergraphs × `5` seeds (`350/350` feasible) spanning primary (`10`) + 5 independent holdout suites (`60`) for Stage 2.
