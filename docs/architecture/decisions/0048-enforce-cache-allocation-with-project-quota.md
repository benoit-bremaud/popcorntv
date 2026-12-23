# ADR-0048 — Enforce cache allocation with a project quota

This proposal closes the physical-allocation gap in #311 without treating a userspace sample as a kernel-enforced ceiling.

- Status: quota construction accepted 2026-12-04; guard extension construction accepted 2026-12-07 after the unguarded fixture failed. Guarded privileged qualification and runtime activation remain unapproved.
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
3. Bound the project's hard bytes below both owner limit and the actual volume's max(15 %, 2 GiB) reserve,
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
plan only. The owner separately approved and ran the disposable experiment; its current
qualification outcome and proposed revision follow.

## Qualification outcome — 2026-12-07

The operator fixture `/var/tmp/pctv-quota-hzvvom4o` refused with
`qualification_probe_identity_qualification_child_project_escape`. By the harness's ordered
control flow, the write, preallocation, file-inode and directory-inode probes returned before
the identity probe. Their individual measurements were not retained as a success report;
this is not full qualification. The accepted setter operation is sufficient to refuse the
current contract. The old diagnostic does not distinguish the file and directory attempts
or retain a post-setter project-ID readback, so an actual escape allocation is not claimed.

The upstream Linux 7.0 [attribute implementation](https://raw.githubusercontent.com/torvalds/linux/v7.0/fs/file_attr.c)
checks inode ownership and restricts project changes outside the initial user namespace;
ownership inside that initial namespace can authorize the change without a separate
administrative capability. The [ext4 setter](https://raw.githubusercontent.com/torvalds/linux/v7.0/fs/ext4/ioctl.c)
then performs project transfer. This is consistent with the operator result on local kernel
`7.0.0-38-generic`; it is source-level corroboration, not inspection of the distribution's
patched kernel binary. Dropping all capabilities and setting `no_new_privs` alone do not
establish project-tag immutability.

The current retrieval Compose client drops capabilities and sets `no-new-privileges`; its
tracked configuration declares neither a custom seccomp profile nor user namespace mapping.
Effective daemon policy has not been inspected. No deployment configuration was changed.
Fallback C now applies operationally: cache activation remains disabled. Do not retry the
same unguarded experiment expecting different results or weaken its isolation criterion.

## Guard extension proposal

Retain the owner's validated weights from the original decision. Revised options:

- **A:** retain project quotas and prototype an additional syscall guard for every writer.
  Preserve the container's existing baseline restrictions and add denial of project-changing
  attribute operations. Qualify direct/compatibility ioctl paths, modern attribute setters,
  exec/child inheritance, directory inheritance, unchanged read operations and normal I/O.
  No architecture or syscall ABI may be silently left unguarded.
- **B:** retain project quotas and place writers in a non-initial user namespace using an
  isolated runtime design. Qualify identity mappings, writable binds, quota reads and the VPN
  namespace contract without reconfiguring the shared host daemon. Docker's documented
  [user mapping](https://docs.docker.com/engine/security/userns-remap/) affects bind access;
  a daemon-wide change is outside the present scope.
- **C:** defer further boundary implementation and keep runtime activation disabled.
- **D:** replace payload allocation with the fully preallocated pool from the original study.

These are construction estimates. Safety scores describe the required *qualified* end state,
not an existing working guard. Failed coverage of a project-changing path eliminates A;
missing namespace/bind proof eliminates B. Neither estimate authorizes activation.

| Criterion | Weight | A | B | C | D |
|---|---:|---|---|---|---|
| Physical safety | 30 | 5: required kernel limit plus verified tag guard | 5: required kernel namespace restriction plus quota | 5: no runtime writes enabled | 5: required fixed allocation pool |
| Existing backend/storage fit | 15 | 4: retains current mount and process identities | 2: identity/bind/runtime mapping changes | 5: installation unchanged | 1: transport/file-layout adaptation |
| Delivery of the accepted cache | 35 | 4: extends the existing quota prototype | 3: adds runtime mapping construction | 1: cache remains inactive | 2: adds payload allocator and transport changes |
| Maintenance simplicity | 10 | 2: track attribute APIs, ABIs and baseline profiles | 3: maintain namespace mappings and bind ownership | 5: no new runtime mechanism | 1: pool conversion and lifecycle |
| Qualification effort | 10 | 2: negative/positive guard and container contracts | 2: namespace, bind and transport contracts | 5: inactivity already established | 2: pool and transport proofs |

| Weighted points | A | B | C | D |
|---|---:|---:|---:|---:|
| Physical safety | 150 | 150 | 150 | 150 |
| Backend/storage fit | 60 | 30 | 75 | 15 |
| Delivery | 140 | 105 | 35 | 70 |
| Maintenance | 20 | 30 | 50 | 10 |
| Qualification | 20 | 20 | 50 | 20 |
| **Total / 500** | **390** | **335** | **360** | **265** |

A leads C by 30 points at the already-validated weights; A preserves existing identities
where B changes the runtime mapping, and A continues the accepted cache where C stops its
delivery. The margin is sensitive to maintenance: doubling its weight from 10 to 20 and
scaling others by 80/90 gives A 368.9, B 331.1, C 375.6, D 246.7; C wins. Halving it to 5
and scaling others by 95/90 gives A 400.6, B 336.9, C 352.2, D 274.2; A wins. Do not present
this as a robust recommendation independent of the owner's delivery/maintenance priorities.

Proposed next scope: owner-reviewed design and synthetic tests for A, followed by a concrete
disposable guard experiment. The [Docker seccomp documentation](https://docs.docker.com/engine/security/seccomp/)
describes custom profiles as replacing the default, so an allow-all profile with a few denies
is not an acceptable replacement. A must preserve or strengthen baseline restrictions and
cover all relevant setters, including the modern `file_setattr` interface where supported.
Keep C as the immediate operational fallback. No guard code, container/profile change,
namespace mapping, daemon restart or additional privileged experiment is authorized by this
proposal alone. The operator's earlier disposable-run approval is retained for its original scope.

## Accepted supplemental filter prototype

The owner accepted construction of A on 2026-12-07, without deployment or a new privileged
experiment. `scripts/cache_quota_guard.py` adds a process-local libseccomp filter to the
kernel's existing filter chain; it does not install a Docker profile or remove an earlier
restriction. The filter defaults to allowing only what the existing chain already permits,
then adds `EPERM` for the project-changing ioctl requests (including 32-bit request encoding
and masked high argument bits), `file_setattr`, quota setters/read entrypoints and io_uring.
Read attribute requests and ordinary file I/O remain subject to the existing chain.

Native x86-64 and AArch64 ABIs are explicitly checked. Other execution ABIs are excluded
by the library-generated architecture policy; x32 exclusion is exercised locally. The
comparison structure layout is checked before use. `no_new_privs` and synchronization of
existing threads are required; any preparation, rule or load failure refuses startup.
The filter is inherited across child creation and exec. Context resources are released on
both success and failure, while the loaded kernel restriction remains irreversible.

Local libseccomp is 2.6.0 and cannot resolve the `file_setattr` name. Its verified native
number 469 is therefore explicitly denied on both supported ABIs, using the Linux 7.0
[x86-64 table](https://raw.githubusercontent.com/torvalds/linux/v7.0/arch/x86/entry/syscalls/syscall_64.tbl)
and [generic UAPI](https://raw.githubusercontent.com/torvalds/linux/v7.0/include/uapi/asm-generic/unistd.h).
A contradictory mapping or any other unknown required syscall refuses construction.
Context7 served current library docs rather than 2.6.0; the
[2.6.0 header](https://raw.githubusercontent.com/seccomp/libseccomp/v2.6.0/include/seccomp.h.in)
was checked directly for ABI constants and signatures.

The prototype is selected explicitly with `--guarded` in the disposable harness. The root
parent remains responsible for creating the new mount and setting the synthetic limits;
only child smoke/probe processes receive the additive restriction. Each probe verifies its
unprivileged identity before loading the guard and before allocating any payload. Reports
distinguish `guard: supplemental-seccomp` from `guard: none` and retain
`runtime_authorized: false`. The three old unguarded images are not reused or modified.

### Trust boundaries and abuse cases

- The operator trusts reviewed source copies and the system libseccomp ABI. The prototype
  does not accept a library path or syscall policy from source metadata or a backend.
- A writer owns fixture payloads and may attempt retagging or inheritance changes. The
  guard denies those attribute setter paths; the quota remains the allocator's hard bound.
- Decorated ioctl arguments and alternate execution ABIs must not bypass native rules.
  Unknown platforms, ABI layouts or required syscall mappings refuse installation.
- Existing threads must receive the restriction before any writer is allowed to proceed.
  Future children retain it. Every eventual real writer must be covered; a delegated,
  unfiltered process is outside this prototype's proof and blocks activation.
  Amendment 2026-12-23 (#566): the engine's film creation helper is the one exception. Its
  [limits](../../../deploy/local-retrieval/README.md#film-file-creation) include the hard quota.
- This supplemental filter is not a complete sandbox or a replacement for the container
  baseline. io_uring denial and other restrictions may affect the real transport; its
  compatibility and actual container startup integration remain unqualified.
- Native ARM64 behavior, effective container policy, exact kernel/build, all writable binds,
  actual project-tag immutability and real quota enforcement still require qualification.
  No personal data, content source, VPN or credential crosses this test boundary.

The [guarded qualification sequence](../diagrams/on-demand-retrieval/02-sequence-cache-quota-guard.md)
shows the installation point and refusal path. The revised operator command is documented
in the [qualification protocol](../../testing/cache-quota-qualification.md); it is prepared,
not executed or newly authorized by this construction checkpoint.
