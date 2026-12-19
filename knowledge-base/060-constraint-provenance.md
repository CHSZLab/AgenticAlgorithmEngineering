# Keep repeated observations out of conflict proofs

## Problem

A constraint checker can spend more time finding equivalent variables and copying explanations than solving the constraints. Two synthetic cases expose different failure modes.

* Give 2,000 distinct objects the same field name. Interning variables by scanning all previous variables with that field name performs nearly two million unsuccessful identity comparisons.
* Give one field 2,000 observations, alternating between “must exist” and “must be absent”. The contradiction needs only two observations. Copying a list of all 2,000 identifiers into each answer stores four million identifiers.

## What Worked

First, choose a cheap partition key made only of fields that **must match** for two variables to be identical. For example, use a canonical object family, member path and field name together. Within each bucket, check the actual identity evidence before reusing an identifier. Uncertain matches remain separate. This preserves correctness when the key collides. It also explains the worst case. A single large bucket can still require quadratic work.

Second, separate normalized constraints from their owners. Within one conjunction, group identical constraints and retain a list of observation IDs per group. Reduce the conflicting set over groups. Emit one representative ID per participating group in the proof, then associate the proof with each owner. Keeping all owners lets the caller navigate to every occurrence without repeating the whole source list in every proof.

With N observations and K groups in a conflict, copying a representative proof costs O(NK) identifiers. A shared proof handle can reduce this to O(N + K). For the second workload, K stays at two as N grows. This optimization relies on idempotent conjunction. Keep independent scopes, different evidence levels and weighted constraints separate.

## Experiment data

The following numbers compare a baseline with one change set containing both techniques. They measure isolated Rust solver calls on generated inputs on Apple silicon. Each time is the median of seven batches of three calls, divided by three. Fixture construction was outside the timer. Peak resident memory covers the entire seven-workload process.

| Measurement | Baseline | With both changes |
|---|---:|---:|
| 2,000 independent objects sharing a field name | 14.94 ms | 2.74 ms |
| 2,000 repeated conflicting observations | 1.58 ms | 0.40 ms |
| Geometric mean across seven workloads | 0.673 ms | 0.403 ms |
| Peak resident memory | 43.73 MiB | 12.36 MiB |

The other workloads covered a wide disjunction, prior evidence, a chain of related variables, shared origins and conditional evidence. The experiment does not isolate the contribution of each change.

## Checks

Verify that every input still receives its own result, duplicating an observation cannot change satisfiability, and the reported representative subset is itself contradictory. For small domains, compare against direct enumeration that does not call the production interner or constraint compiler. Include the case where two variables have the same cheap key but lack sufficient evidence to share an identity.
