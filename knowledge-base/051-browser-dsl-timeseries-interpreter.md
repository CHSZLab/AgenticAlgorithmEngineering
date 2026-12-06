# Speeding up a browser-side time-series DSL interpreter across three JS engines

## Problem

A dashboard evaluates a small Lisp-like DSL over sparse daily time series in the
browser. Each page load fetches a JSON tree of objects (each with per-metric `x`
timestamp and `y` value arrays, plus DSL definitions), merges the tree from
fixed-size date segments, compiles it (prototype-chained scopes, closures), then
evaluates a few thousand (object, metric) subscriptions twice: once aggregated
over the whole range and once per day, as a table plus sparklines would.
Kernels are `+` (bucketed aggregation), `/`, `*`, `-`, `map`, over sorted sparse
arrays.

Metric: median wall time from first subscribe to last callback, per engine
(Chromium, Firefox, WebKit via Playwright) and per workload (3 synthetic
workloads, 200 to 563 objects, ~30 MB of payload), geometric mean of the nine
medians. Correctness: output equals a captured golden fingerprint to 1e-12
relative tolerance, each callback fires exactly once, a flush-and-rerun in the
same page gives identical output, and the existing unit suites pass.

The code was already hand-tuned for engine quirks (shared scratch arrays sized
to engine growth policies, avoiding Map where possible). Baseline 116.3 ms;
best after 10 experiments 69.9 ms (about -40%), all output bit-identical.

## What Worked

1. **Cursor hint for monotone lookups into sorted sparse arrays (-17%).**
   Consumers read `getYatX(x)` for consecutive days, and each call did a binary
   search. Keeping the index of the last hit and checking `cursor` then
   `cursor + 1` before falling back to a binary search on the correct side
   makes sequential reads O(1), and gaps return 0 without searching (if
   `x[cursor] < x < x[cursor + 1]` the point is absent). The hint never
   changes results, so it is safe in any order.

2. **Reference-identity fast paths need reference-stable inputs (-14.5%).**
   The aggregator returned its input unchanged when the input's bucket
   boundary array was `===` the requested one. One module cached boundary
   arrays, but the class that wraps raw server series recomputed a fresh array
   per load, so the identity check never hit for raw daily series: every one
   was copied through the aggregator, and every whole-range load also rebuilt
   a daily boundary array. Memoizing `{boundaries, bucketDayCounts}` per
   period on the *interned, immutable range object* (a writable Map field on
   an otherwise frozen instance) gave every producer the same array. Audit any
   `===` fast path for producers that build equal but distinct objects.

3. **Exact-size output arrays for kernels (-2%) and no counting preflight
   (-4%).** Results too big for the shared scratch chunk get arrays
   preallocated to their maximum size (one point per bucket) and are filled by
   index. A separate pass that counted output points first, just to size the
   output, cost more than the slack it saved.

4. **Concat for in-order, disjoint segment merges (-5%).** Merging a new date
   segment did copy (`slice`) plus insert or push for every metric. When the
   new segment lies wholly after (or before) existing data, a single
   `a.concat(b)` per array is exact-size and does nothing else. Keep the
   general path for overlaps.

5. **Elementwise kernels can share the input's `x` (-1.5%, 4 of 4 A/B rounds
   faster).** `/`, `*`, `-`, `map` keep every input point at the input's x, so
   large results can reference the input's `x` array and allocate only `y`,
   indexed the same way. Use an explicit "shared" flag. An identity test
   (`out.x === in.x`) is wrong when small results and their inputs share one
   scratch chunk.

### Measurement lessons

- Serve the page over `https://` from `page.route` with COOP/COEP headers so
  Chromium and Firefox are cross-origin isolated and `performance.now()` is
  high-resolution. WebKit under Playwright still reports 1 ms steps, which is
  acceptable when medians are 30+ ms.
- On a loaded shared machine, single runs swing ±10%. Interleave baseline and
  candidate runs (B, C, B, C) from two worktrees and compare per-round ratios.
  Keep only if every round agrees, and run more rounds when the mean is near
  the bar.
- Chromium CPU profiles (CDP `Profiler`) show where time goes. CDP
  `HeapProfiler.startSampling` shows which functions allocate, and that
  steered the last kept change. For Firefox, the Gecko profiler can be started
  for a Playwright-launched Firefox with `MOZ_PROFILER_STARTUP=1`,
  `MOZ_PROFILER_STARTUP_FEATURES=js,stackwalk` and
  `MOZ_PROFILER_SHUTDOWN=<file>`. Native frames come back unsymbolicated, so
  attribute each sample to the innermost JS frame.
- Time `JSON.parse` of the payload alone per engine. Here it was 23-35% of
  total time in every engine. The repeated 13-digit millisecond timestamps were
  69% of the bytes, so the next lever is the wire format, not the interpreter.

## What Didn't Work

- **Removing incidental small garbage in the compile pass** (unused path
  arrays, `Object.entries` pairs instead of `Object.keys`, skipping
  unchanged stores): neutral. Short-lived small arrays are nearly free in all
  three engines' nurseries. The compile cost lies in the `Object.create` +
  `Object.assign` copies that prototype inheritance needs.
- **Series-major summation in the bucketed `+`** (walk each input series once
  into a reused per-bucket accumulator instead of bucket-major across all
  series): neutral to slightly worse. Most calls sum one or a few series, where
  the bucket-major loop is already tight, and the accumulator adds a zero-fill
  and a scan per call. The per-bucket addition order was kept, so output stayed
  bit-identical.
- **Memoizing dynamic-key lookups through deep prototype-chained scopes**
  (per evaluated object, by metric name): neutral. The profiler line's self
  time was the call and promise bookkeeping that the memo cannot skip, not the
  chain walk.
- **Hunting `setTimeout` clamping in async chunking:** counting timers per
  iteration (3-5) ruled it out before spending an experiment.

## Code Example

```js
// Cursor hint for sequential lookups in a sorted sparse x array.
getYatX(x) {
  let i = this.cursor;
  if (i < this.end) {
    const at = this.x[i];
    if (at === x) return this.y[i];
    if (at < x) {
      const n = i + 1;
      if (n >= this.end || this.x[n] > x) return 0;      // gap: absent
      if (this.x[n] === x) { this.cursor = n; return this.y[n]; }
      i = lowerBound(this.x, x, n + 1, this.end);
    } else {
      i = lowerBound(this.x, x, this.start, i);
    }
  } else {
    i = lowerBound(this.x, x, this.start, this.end);
  }
  if (i < this.end && this.x[i] === x) { this.cursor = i; return this.y[i]; }
  return 0;
}
```

## Environment

AngularJS-era ES5 interpreter plus TypeScript buffer classes, bundled with bun.
Playwright 1.57 with Chromium headless shell, Firefox and WebKit on macOS
(Apple Silicon) under heavy unrelated load (load average 20+). Payloads are
generated by the real server code against seeded synthetic data.
