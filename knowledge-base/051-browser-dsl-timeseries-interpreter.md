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

After experiment 13 the workloads were rebuilt to match responses saved from
production (see "Make synthetic workloads match production shape" below):
five workloads from 47 KB to 2.4 MB, 15 engine x workload medians. On that
benchmark the original code scores 47.2 and the best after 33 experiments
28.2 (-40%, 3 interleaved rounds, all 15 engine x workload medians faster);
the first 13 experiments' changes account for 47.5 -> 37.0.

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
   (-4%), on dense data only.** Results too big for the shared scratch chunk
   get arrays preallocated to their maximum size (one point per bucket) and
   are filled by index. A separate pass that counted output points first, just
   to size the output, cost more than the slack it saved. Replayed on
   production-shaped data, both reversed: presizing cost 1.3% (one workload
   5-10% slower in every engine) and dropping the count cost 2.6%, because most
   sums there cover a handful of points and each one allocated a full-range,
   mostly empty array. Bounding the size by the inputs' point count as well
   (each output point needs an input point in its bucket, and the count is
   free while scanning the inputs) recovered part of it.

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

6. **Early exit for lookups that cannot hit (-7%, 3 of 3 rounds).** With
   bursty, mostly empty series, a sparkline walking 90 days mostly asked for
   days before a series' first point, or asked an empty series. The cursor
   fast path above fell through to a binary search over an empty range for
   every such day. Return "absent" directly when the buffer is empty or the
   cursor sits on the first point and that point is after `x`. Dense
   synthetic data had hidden this entirely.

7. **Don't make per-node objects into prototypes when the node adds nothing
   (-5%, then -2.7% and -1.8%; all rounds agreed).** The tree compiler gave
   every node its own `Object.create(parent)` object for each inherited
   structure (variable bindings, tags, metric definitions, compiled scope),
   and each became the prototype of its children's. On a 15k-node tree where
   only a few hundred nodes declare anything, that is tens of thousands of
   objects promoted to prototypes. A node that does not own a structure now
   keeps an empty chained object for reads at the node, but passes the
   parent's object to its children, so the empty one never becomes a
   prototype. Where nothing reads through the chain at all, a plain object
   literal is cheaper still. This is safe only if (a) nothing later adds
   entries to the skipped object that children must see, or (b) such writes
   always trigger a recompile, as a merge did here, and the recompile relinks
   children through the now-owning node.

   Engines disagree on the details, so test all three:
   - V8 and JavaScriptCore pay for every object first used as a prototype.
   - SpiderMonkey was fine with thousands of objects created on one shared
     prototype, but slowed 4-6% when a property was then added to each of
     them. The first attempt did exactly that and was a 7% V8 win and a
     Firefox loss. Giving those objects a plain literal instead fixed it.
   - Shortening scope chains (the compiled-scope pass-through) helped Firefox
     and WebKit runtime lookups more than V8, whose megamorphic cache already
     absorbs chain depth.

8. **Compact the wire format, but measure on production-shaped payloads.**
   - Daily timestamps as runs `[first_day, length, ...]` instead of 13-digit
     milliseconds: -10% on the dense synthetic set, -2% on production-shaped
     data, with no fixed per-request cost visible on 47 KB responses. Dense
     daily series (e.g. sizes sampled every day) gain most (WebKit -19%).
   - Most of a large tree response was the same two-key marker object
     repeated on every leaf of every object ever created. Sending each node's
     list of marker names once per response, as an index into a table of
     distinct name lists, cut those payloads 69-78%. Load time fell only 2-5%
     on those workloads, because parse was a small share once the tree shape
     was realistic. The client must rebuild a fresh object per marker, since
     later merges write into them.
   - Both are opt-in request parameters, so pages loaded before a deploy keep
     getting the old format.

9. **Single-entry memo for lookups through shared scope chains (-2.6%, 4 of
   4 rounds).** Each evaluated object reads its imports by name through a
   prototype chain of scope objects up to where they were declared, usually
   near the root. V8 paid heavily for that walk (5-7% of self time on one
   line); SpiderMonkey and JSC did not. Three variants separated the causes:
   - Reading from a receiver whose hidden class siblings share, so V8's
     stub cache could hit, but still walking: no change. The walk is the cost.
   - A WeakMap-to-Map cache per scope: V8 5-8% faster, but Firefox and WebKit
     1-3.5% slower from the hash probes. Neutral overall.
   - Storing the last scope and its lookups on the (never-prototype) array of
     names, checked by identity: V8 4-10% faster, WebKit 2-3.5%, Firefox flat.
     Siblings share a scope and load the same names in turn, so the one entry
     hits. A node that declares one of the names itself must still read its
     own (an own-property check), and a unit test should pin that case.

10. **`Object.keys` instead of `Object.entries` in per-node compile loops
    (-1.4%, 6 of 7 rounds).** Neutral on dense synthetic data, but on
    production-shaped trees (15k nodes, most owning small objects) WebKit ran
    3-5% faster on every large workload and Chromium 1.6% on the largest. A
    Chromium heap profile ranked these pair arrays high, yet Chromium gained
    least; allocation counts from one engine understate what another pays.

11. **Skip promise bookkeeping when every dependency is already in hand
    (-3%, 4 of 4 rounds).** Most imports read a metric that needs no imports
    of its own from objects already loaded, so every per-object load called
    back before returning, yet each still built a promise, a callback array, a
    results array and a waiting count. A readiness check over the queried
    objects, then a direct collection loop that ends in the same cache entry
    and callback, cut the largest fan-in workload by 6% (V8) to 21%
    (SpiderMonkey). The gain landed where each object imports from many at
    once, not where the profile's top import frames were.

12. **One frozen shared default for placeholder definitions (-3.5% on the
    largest trees in V8, others flat).** Decoding built about 30,000 identical
    empty definitions per response that the compiler copied straight away.
    Sharing one object is safe only if nothing writes into it: the compiler
    already copied before writing, and the one merge path now copies the shared
    default before merging into it. Freezing it turns a missed write into an
    exception that a unit test catches, instead of corruption on every node.

### Measurement lessons

- **Replay earlier experiments when the workload model changes.** After
  reshaping the benchmark, each earlier commit was rerun against its parent
  (3 interleaved rounds, current harness). The biggest win held (0.78), a
  -17% win shrank to -3%, two kept changes turned into 1-3% regressions, one
  became neutral, and one discarded change looked worth revisiting. That
  revisit was then rejected on the current code, so a replayed result is a
  lead, not a verdict: later changes alter what an old one interacts with.

- **Make synthetic workloads match production shape before optimizing
  further.** Responses saved from production showed the generator was the
  wrong shape: production trees held every object ever created, so about 99%
  of leaves carried no data and series ran in 3-12 day bursts, while the
  synthetic data put dense series on every leaf. Rebuilding the generator to
  match node counts, data-node share and run lengths changed which paths
  mattered: an early-exit that the dense data hid became the best single win,
  and a wire-format change shrank from -10% to -2%. Compare per-depth node
  counts, data-node share, run lengths and byte composition, not just total
  size.
- **Cover small and large responses.** A 47 KB response next to a 2.4 MB one
  shows whether a change adds a fixed per-request cost that only pays off on
  big payloads. With 1 ms timer steps (WebKit under Playwright), time each
  sample as the mean of enough back-to-back iterations to span 40 ms, sized
  from warm-up.
- **Break A/B results down per engine and workload.** The geometric mean hid
  a consistent 4-6% Firefox regression behind a V8 win, and hid a 2-5% gain
  on the two workloads a change targeted behind 13 unaffected cells.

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
  arrays, skipping unchanged stores): neutral, measured twice. Short-lived
  small arrays are nearly free in V8's nursery. The compile cost lay in
  promoting per-node objects to prototypes (What Worked, 7). The
  `Object.entries` part did pay off later, on production-shaped data and
  mostly in WebKit (What Worked, 10).
- **`Object.setPrototypeOf` instead of copying into `Object.create(parent)`**:
  about -1% before the pass-through change (What Worked, 7), then +6.5% in
  Chromium on the largest workload after it. Fewer copies remained to save,
  and V8's penalty for objects with a mutated prototype stayed.
- **Packed `[]` instead of `new Array(n)` for kernel outputs** (to avoid holey
  arrays): neutral. Regrowth cost what the hole checks saved.
- **Replacing a four-slot callback array with object fields**: Chromium 2.5%
  slower on the largest workload in every round; the wider object cost more
  than the short-lived array.
- **Series-major summation in the bucketed `+`** (walk each input series once
  into a reused per-bucket accumulator instead of bucket-major across all
  series): neutral to slightly worse. Most calls sum one or a few series, where
  the bucket-major loop is already tight, and the accumulator adds a zero-fill
  and a scan per call. The per-bucket addition order was kept, so output stayed
  bit-identical.
- **Memoizing dynamic-key lookups through deep prototype-chained scopes per
  evaluated object**: neutral on dense data, where few names repeat within
  one object. Sharing the memo across siblings is what worked (What Worked, 9).
- **A per-reference memo for dynamic name lookups** (the import memo's idea
  applied to every dynamic reference): flat in V8. Each reference misses its
  per-object cache only once per object, so the walks removed were a fraction
  of the import lookups, and the profile line was mostly the cache probe.
- **Trusting one full-suite A/B for a single workload's regression:** a +11%
  in one engine and workload, 3 of 4 rounds, vanished (+1% at most) when that
  workload ran alone in 5 interleaved pairs. It tracked running after the
  heaviest workload, not the change. Recheck an isolated regression in
  isolation before acting on it.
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
generated by the real server code against seeded synthetic data, shaped after
experiment 13 to match production responses.
