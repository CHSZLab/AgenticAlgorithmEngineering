# Per-frame game code under Unity editor Mono: engine calls in inner loops, not arithmetic, set the cost

## Problem

A tower-defense game runs several pieces of C# every frame or every physics step for up
to 200 live enemies. A read-only survey picked six of them, and one session tested all six:

- **Most-neighbors targeting.** Pick the candidate with the most other candidates within
  a radius. O(k^2) pairs, and the inner loop read each other candidate's world position
  through an engine property.
- **Agent step.** Per enemy per physics step: about 8 world-to-grid conversions, each reading
  the grid's `transform.rotation` and `transform.position` and inverting a quaternion, plus
  about 6 reads of the agent's own `transform.position`.
- **Collider to owner.** Map a hit `Collider` to its owning entity with
  `GetComponentInParent`, once per hit.
- **Walk/run animation blend.** Per enemy per frame: three `Animation["clip"]` string lookups
  and three unconditional `AnimationState.speed` writes.
- **Distance targeting.** `TryGetComponent<Agent>()` on every candidate on every pick.
- **Eligibility.** `List<T>.Contains` over the candidate list, once per held target per step.

Metric: the geometric mean of six per-component times from one harness run (Unity editor,
batch mode, Mono), each component on synthetic inputs (k = 50/100/200 candidates, 200
agents on flat and rotated 64x64 grids). Correctness: each component writes an order-
sensitive hash of its outputs, which had to match the baseline bit for bit. The one
exception allowed most-neighbors to break equal-count ties differently. No tie changed.

## What Worked

Primary metric 0.740 to 0.277 (2.7x) over the first 7 experiments, measured in the final full
run. Five of the six changes were kept. Experiments 008-011 went back to the agent step and
kept one more change (6 below).

1. **Most-neighbors: read k positions once, then test each pair once (22.8x component,
   27.6x at k = 200: 12.7 ms to 0.46 ms per pick).** Copy every candidate's position into a
   scratch `Vector3[]` first. The pair loop is then plain float math, and each unordered pair
   is tested once, adding to both counts. The engine property on the inner loop (a native
   object liveness check, a transform fetch and a `TransformPoint`) was the whole cost; the
   O(k^2) arithmetic is small. Keep the comparison the same (`<=` stayed `<=`) and the
   counts are exact.
2. **Walk/run blend: cache the `AnimationState` references and write speed only when it
   changes (3.8x).** The string lookup and the native property write both cost far more than
   the comparison. Two traps came up in review. The cached "last written" value must make
   the first write after a lookup unconditional (a NaN sentinel does this, since NaN never
   equals anything). The cached states must be dropped on re-enable, because the engine
   can rebuild them. Mutation tests showed each trap needs its own test: a first frame at
   speed 0, an override to exactly 0, and re-enable at an unchanged speed.
3. **Eligibility: replace `List<T>.Contains` with a reference-equality scan (-63%).**
   `Contains` goes through `EqualityComparer<T>.Default`, which on a Unity object calls the
   overloaded `Equals`, and each call reaches into native code. A `ReferenceEquals` loop
   gives the same answer here: for a `MonoBehaviour`, the managed object *is* the script
   instance, so each native component has exactly one. That does not hold for every engine
   object type, so state the reason in a comment.
4. **Agent step: read the agent position once and convert once per step (-24%), then use a
   cached `Transform` instead of `Component.transform` (-5%).** `Component.transform` is
   itself an engine call. Caching it in `Awake` paid even after the bigger change.
5. **Distance targeting: cache the per-candidate agent reference (-17%), then use the cached
   `Transform` in the distance read (-12%).** A later experiment replaced the lazy cache with
   an inspector-wired field, for the codebase's wiring rules. The time didn't change.
6. **Separation neighbor buckets: an open-addressing table instead of
   `Dictionary<long, int>` (-5.5% of the whole agent step).** Each agent's separation query
   looks up the 3x3 window of spatial buckets around it, so 9 lookups per agent per step.
   Under editor Mono, a `Dictionary` lookup with a `long` key pays a comparer call for the
   hash and another for each equality test. A power-of-two table kept at most half full,
   with an inline integer hash and linear probing, makes each lookup a few array reads.
   Bucket membership and visit order don't change, so the output stayed bit-identical. A
   new test that rebuilds one table in place over a different layout was needed: the
   existing tests all passed with the per-rebuild clear removed.

Method notes that saved time:
- **Several components in one run, each judged on its own number and hash.** Each change
  went into its own commit, so a discard reverted one commit and left the rest. Runs took
  about 45 s, so after the first multi-component run, one change per run was affordable.
- **Same-load control for small gains.** The machine was shared, with load averages from about 20 to
  170 on 10 cores. For changes under about 10%, rerun the previous best at the same load and
  compare against that, not against an earlier reading.
- **Interleave A/B pairs when the load moves.** Later in the session the load average swung
  between 20 and 65 within minutes, and one control run per experiment drifted by +-5%, as
  large as the effects. Alternating parent and candidate for three pairs gave -4.6%, -7.4%
  and -4.4%: every pair agreed on the sign, which one-off controls had not shown.
- **Keep the harness out of the normal test run.** It was a test marked `[Explicit]`, so the
  regular suite reports it as skipped, and it needs no production seams.

## Experiment Data

Times are per call or per frame for the whole population, editor Mono.

| component | baseline | best | change |
|---|---|---|---|
| most-neighbors (geomean of k = 50/100/200), ms | 2.990 | 0.138 | 21.6x |
| agent step (200 agents), ms | 2.785 | 2.046 | -27% |
| collider to owner, us per hit | 0.551 | 0.580 | unchanged code (change discarded) |
| walk/run blend (200 agents), ms | 0.216 | 0.059 | 3.7x |
| distance targeting, ms per pick | 0.268 | 0.202 | -25% |
| eligibility, ms | 0.621 | 0.230 | -63% |
| **geometric mean** | **0.740** | **0.277** | **2.7x** |

"Best" is the final full run, taken at a load average near 170, which is why the unchanged
collider component reads 5% high. Run-to-run noise at normal load was 1-6% per component.

## What Didn't Work

- **Collider-to-owner cache keyed by instance id (-20%, predicted 3-5x; discarded).** The
  collider and the owning component sit on the same GameObject, so `GetComponentInParent`
  finds it on the first step, and a dictionary lookup is not much cheaper. Before caching a
  hierarchy walk, check how deep the walk actually goes in the real prefabs.
- **Reordering a radius clamp so a box-distance test runs before the obstacle queries (+18%
  to +22%; discarded).** Written with `Vector2` and `Mathf.Clamp`, the test cost more than the
  two obstacle queries it skipped. Each of those helpers is a call the editor JIT does not
  inline. Rewritten as plain scalar floats it was neutral (-1.5%, inside noise), so the
  simpler original stayed. On an open grid nothing was blocked, so the original rarely ran
  the expensive branch in the first place.
- **Summing the separation push inside the neighbor query (-2%, predicted -8..-12%;
  discarded).** Dropping two `List.Add` calls per neighbor and a second pass that read the
  lists back through `IReadOnlyList<T>` barely moved the step. Adding to a reused, presized
  `List<T>` is cheap even here. The cost sat in the bucket lookups (6 above), and the fused
  pass duplicated the whole query loop for 2%.
- **Batching the per-step snapshot's world-to-grid conversions (no gain; discarded).** Reading
  the grid's transform once per step instead of once per agent, plus a cached `Transform`,
  measured 1.86 and 1.88 ms against a same-load control of 1.85 ms. An isolated probe had put
  conversions at about 0.7 us per agent. Probe numbers taken one piece at a time overstated
  what removing that piece saves inside the full step.
- My predictions undershot the engine-call wins (most-neighbors, blend) and overshot the
  win from caching a short hierarchy walk. In this runtime, count native-boundary crossings
  per inner-loop iteration first. Arithmetic barely shows.

## Code Example

```text
// Most-neighbors, after: k engine reads, then k(k-1)/2 float tests.
for i in 0..k-1: pos[i] = candidates[i].WorldPosition    // the only engine reads
for i in 0..k-1: count[i] = 0
for i in 0..k-1:
    p = pos[i]
    for j in i+1..k-1:
        if (pos[j] - p).sqrMagnitude <= r2: count[i]++; count[j]++
pick = first i with the largest count[i]                 // same tie rule as before
```

## Environment

C# in the Unity 6 editor (Mono JIT, batch mode), Apple M1 Max, on a shared machine. The shipped
build is IL2CPP to WebAssembly, where an optimizing compiler shrinks the managed call
costs (the `Vector2`/`Mathf` result above could flip), but the native-boundary crossings
stay, so the engine-call wins (1-5) should carry over. That is an expectation, not a
measurement: none of these numbers come from a WebAssembly build.
See also entries 046 and 047, from the same codebase and runtime.
