# ADR-0054 — Open three calls to the fixed helpers, not to the client

The client container gets Docker's default seccomp profile plus `open_tree`, `mount_setattr` and
`quotactl_fd`, and the image guard denies the three calls to the client itself.

- Status: option A accepted by the owner 2026-12-23 for `open_tree` and `mount_setattr`. `quotactl_fd`
  was added after the review and awaits the owner's approval. Not qualified on the Pi (#509).
- Date: 2026-12-23.
- Related: #570, #566, ADR-0048,
  [transition sequence](../diagrams/on-demand-retrieval/02-sequence-writable-mount-primitive.md).

## Context

- The fixed view helper runs through `docker exec --privileged` and calls `mount_setattr`.
- Such an exec keeps the seccomp filter of the container. With Docker's default filter the call was
  refused (measured on the PC, Docker 29.9.1), so no film could have been written.
- The film file helper of #566 also needs `open_tree`.
- The quota helpers run the same way and call `quotactl_fd`, which the default filter refuses too. The
  review found it after the decision; it is the same cause and gets the same treatment.

## Options (MCDA, scores 0–5, totals /500)

| Criterion (weight) | A extended profile | B separate helper container | C no filter | D host service |
|---|---|---|---|---|
| Client isolation (30) | 4 | 5 | 0 | 5 |
| Limited helper power (20) | 3 | 2 | 3 | 1 |
| Effort (20) | 4 | 2 | 5 | 1 |
| Upkeep (15) | 3 | 4 | 5 | 3 |
| Reliability (15) | 4 | 3 | 5 | 3 |
| **Total** | **365** | 335 | 310, eliminated | 280 |

The scores are estimates. A and B were tried with a fake file on the PC. D was not tried. A leads
more clearly if effort weighs double (374 vs 301). If client isolation weighs more than about 45,
B leads.

## Decision

Option A. Fallback: B, which needs new helper calls and new container checks.

## Consequences

- The client has three barriers: no capability, no user namespace, and the guard.
- The project maintains a copy of Docker's profile. A test pins its content.
- Clients created earlier are refused and must be created again.
- Allowing the call does not authorize a promotion: the grant, journal and view checks are unchanged.
