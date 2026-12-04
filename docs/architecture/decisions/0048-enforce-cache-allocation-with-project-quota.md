# ADR-0048 — Enforce cache allocation with a project quota

This proposal closes the physical-allocation gap in #311 without treating a userspace sample as a kernel-enforced ceiling.

- Status: accepted for construction (owner, 2026-12-04); live storage actions and runtime qualification remain separate.
- Date: 2026-12-04.
- Related: #311, #328, ADR-0044, REQ-53, [cache specification](../specs/on-demand-retrieval.md).

## Verified context

The existing #328 provisioner fully allocates a bounded ext4 backing image and formats it with
`-m 0`. Its outer volume ceiling protects the host from unbounded retrieval growth, but does
not enforce ADR-0044's lower cache ceiling or its 15% inner-volume reserve. The current cache
checks reservations and provisioning headroom, detects overruns and closes admission. It does
not prove that no transient physical overrun occurred.

Linux provides project disk quotas and hard limits through
[quotactl](https://man7.org/linux/man-pages/man2/quotactl.2.html). Project inheritance and
cross-project link/move restrictions are described by
[chattr](https://man7.org/linux/man-pages/man1/chattr.1.html). These are platform capabilities,
not evidence that the owner's current volume/kernel is configured or qualified for them.

Quota-aware `statfs` may report the project's limits rather than the underlying volume. The
[ext4 implementation](https://kernel.googlesource.com/pub/scm/linux/kernel/git/torvalds/linux/+/333a396d71ce4083da31ccbf30772bf2da1509b4/fs/ext4/super.c#6702)
clamps blocks/free blocks when project inheritance and enforcement apply. The sampler must
therefore distinguish actual-volume evidence from project-budget evidence, not apply the
15% formula blindly to an already-clamped quota view.

## Options and weighted decision

- A: one enforced project quota for every writable retrieval-volume subtree, including cache,
  client working state and private quarantine; retain userspace reservations as the coordinator.
- B: a fully preallocated reusable payload pool; adapt cache ownership and transport writes.
- C: retain the inactive module and defer the physical boundary and runtime activation.

Scores below are design judgments, not measurements on the Pi. Safety assumes each option's
stated contract is actually qualified; unknown support fails activation closed.

| Criterion | Weight | A | B | C |
|---|---:|---|---|---|
| Physical safety | 30 | 5: kernel hard limit, subject to qualification | 5: fixed allocated pool, subject to qualification | 5: no runtime writes enabled |
| Existing backend/storage fit | 15 | 4: ext4/XFS capability, new volume setup | 1: ownership and file-layout adaptation | 5: current installation unchanged |
| Delivery of the accepted cache | 35 | 4: extends the present cache boundary | 2: adds a payload allocator and transport adaptation | 1: cache remains inactive |
| Maintenance simplicity | 10 | 3: quota setup and verifier | 1: pool lifecycle and conversion | 5: no new runtime mechanism |
| Qualification effort | 10 | 3: privileged disposable-volume proof needed | 2: pool and transport proofs needed | 5: inactivity already established |

| Weighted points | A | B | C |
|---|---:|---:|---:|
| Physical safety | 150 | 150 | 150 |
| Backend/storage fit | 60 | 15 | 75 |
| Delivery | 140 | 70 | 35 |
| Maintenance | 30 | 10 | 50 |
| Qualification | 30 | 20 | 50 |
| **Total / 500** | **410** | **265** | **360** |

A was selected by the owner at these validated weights, ahead of C by 50 points. Doubling maintenance from 10
to 20 and scaling other weights by 80/90 gives A 397.8, B 246.7, C 375.6. Halving it to 5
and scaling others by 95/90 gives A 416.1, B 274.2, C 352.2. The ordering holds. The runner-up
C remains the fallback if actual quota support or privileged qualification is unavailable:
keep activation disabled, preserving all data and code without inventing a weaker guarantee.

## Accepted construction scope

1. Prepare a fresh disposable-volume prototype, then operator-reviewed preparation for a new
   persistent volume. Do not convert, resize, reformat or retag an existing installation.
2. Keep the actual mount root outside project-clamped accounting and unwritable by runtime
   identities. All runtime-writable retrieval data, including client state and quarantine,
   must share the enforced project. Exclude the library and backend access to quarantine.
   This includes every runtime-writable subtree on the dedicated volume, not just payloads.
3. Bound the project's hard bytes below both owner limit and the actual volume's 15% reserve,
   accounting conservatively for fixed space outside the project. Enforce a finite inode limit.
   Cache and quarantine must share the project so their rename is valid under inheritance.
4. Verify filesystem UUID/device, quota accounting/enforcement flags, inheritance, byte/inode
   hard limits, all writable binds, UID/capability constraints and an unclamped volume sample.
   Missing/stale/mismatched evidence must refuse admission and provisioning.
5. Test rounded allocations, directory growth, preallocation, quota exhaustion, backend-identity
   attempts to escape project tagging, rename/quarantine, restart and changed limits. No real
   source or VPN is needed. Prove refusal before activating the connected coordinator.
6. Only after qualification, replace the current provisional allowance gate with this verified
   boundary and complete #311's integrated acceptance checks.

This proposal authorizes no live mount, quota change, Pi SSH command, deployment or data
migration. Operator actions retain their concrete review/approval boundary. No quota support
or kernel enforcement on the current Pi is claimed by this document.

## Inspection prototype

`scripts/cache_quota_inspection.py` reads project attributes and kernel quota limits through
one held directory descriptor. It walks every path component without following symlinks,
requires the expected nonzero project ID and project inheritance, checks the Linux ABI, and
uses only `FS_IOC_FSGETXATTR` and `Q_GETQUOTA`. It contains no quota setter or mount operation.
Its pure limit checker rejects unbounded/oversized hard limits, ambiguous lower soft limits,
and usage already above the hard limit. The ceiling calculation needs the **unclamped**
volume size and conservative outside-project allowance, preserving the larger of 15% and
2 GiB. Reading alone does not establish that enforcement is enabled.

Example for a future operator inspection of an already qualified disposable project root:

```sh
mise x -- uv run --frozen --group ci python scripts/cache_quota_inspection.py \
  /absolute/disposable-project-root --project-id 42
```

This example has not been run against the Pi or a mounted quota-enabled volume. Project
quota reads can require elevated host privileges; permission failure is categorical and
does not authorize granting `CAP_SYS_ADMIN` to the application or its backend. There is no
privileged bridge or sudoers change. JSON always includes `inspection_only: true` and is
not accepted by any runtime admission path. The app remains disconnected from this helper.

The next qualification harness must create its own disposable filesystem, demonstrate byte
and inode exhaustion under the backend identity, test escape attempts and quarantine rename,
and retain device/UUID/enforcement/bind evidence. Its concrete privileged command and cleanup
must be reviewed before operator execution. No existing storage is a test target.

The constructed [disposable qualification harness](../../testing/cache-quota-qualification.md)
contains the bounded experiments and concrete operator command. Its default mode prints a
plan only; privileged execution remains unrun and requires the owner's separate approval.
