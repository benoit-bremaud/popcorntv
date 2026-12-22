# Disposable cache quota qualification

This operator-run experiment tests a newly created ext4 image; it does not authorize cache activation or modify an existing retrieval installation.

## Current status

The unguarded experiment failed project-tag isolation on 2026-12-07. The owner approved and
ran the guarded disposable experiment locally on 2026-12-13. Its report passed byte/inode
exhaustion, project isolation, open-descriptor accounting and remount recovery, and confirmed
`unmounted: true`. Fixture UUID: `3d583652-1081-4553-837b-3341a013f502`.

This qualifies only that local fixture/host combination. The report retains
`qualification_only: true` and `runtime_authorized: false`; actual Pi/container/image/all-writer
qualification remains pending. Details are preserved in the
[task checkpoint](../architecture/review-local/2026-12-08-feat-313-progressive-playback.md#guarded-disposable-quota-result--2026-12-13).
Further privileged runs still need approval for their exact host and scope. Do not retry the
unguarded command as a qualification candidate.

## Scope and bounds

- Design: [ADR-0048](../architecture/decisions/0048-enforce-cache-allocation-with-project-quota.md).
- Entrypoint: `scripts/cache_quota_qualification.py`; without flags it prints a plan only.
- Fixture: one exclusive `/var/tmp/pctv-quota-*` directory, a fully allocated 256 MiB image,
  and a loop mount visible only in a private mount namespace. No target-volume argument exists.
- Host reserve: at least 2 GiB must remain before reserving the fixture image. Each run retains
  its image and source copies for diagnosis. Repeated runs consume another 256 MiB each.
- Synthetic limits: project 42, 16 MiB hard bytes, 128 hard inodes, no soft limits. These scaled
  limits exercise the kernel; they do not model the application's 2 GiB minimum free reserve.
- Writer: UID/GID 65534, no supplementary groups, no capabilities, `no_new_privs` enabled.
  This is a fixture identity, not proof of the actual backend's container identity or binds.
- Source copies: a read-only, listable `worker/` subdirectory allows Python sibling imports
  while the fixture root remains traversal-only for the worker. A capability-free default-plan
  launch must succeed before allocating the 256 MiB image.
- Connectivity: the operator command creates an empty network namespace. No source, VPN,
  application container, library or staging service is used.
- Cleanup: ordinary unmount is attempted on every mounted exit path. No recursive deletion,
  forced/lazy unmount, filesystem resize, existing-volume retag or persistent mount occurs.

## Required observations

| Experiment | Passing evidence |
|---|---|
| Incremental writes | Positive progress, including valid partial writes, then `EDQUOT`; measured owned blocks plus the initial outside-writer allowance remain within the hard bytes |
| Preallocation | A 1 MiB allocation succeeds, then the oversized request returns `EDQUOT`; partial allocation is measured before cleanup |
| Files and directories | Positive progress, then `EDQUOT`; owned inode count plus the initial outside-writer allowance remains within 128 |
| Project isolation | File retag denied; clearing inheritance is either denied or still leaves descendants charged to project 42 and directory retag denied |
| Writable boundaries | Worker cannot write to the unprojected mount root or the private quarantine |
| Open payload | Rename into the same project's private slot and unlink keep the allocated payload charged while its descriptor remains open |
| Closed payload | Closing the last descriptor releases at least the measured payload blocks |
| Changed limits | A fresh read observes the halved hard byte limit; the original limit is then restored |
| Remount | The image UUID and original hard byte/inode limits persist through unmount/mount |

`ENOSPC`, unsupported operations, permission failures in place of allocation progress,
oversized allocations before a late `EDQUOT`, malformed evidence and failed cleanup are failures.
Successful files are sampled before explicit cleanup. Only names created by the current probe
are removed. Unknown/pre-existing names are preserved and refuse the experiment.

## Operator command — approval required before execution

Run only after the owner has approved this exact disposable experiment on the chosen host.
The host needs Linux x86-64/AArch64, Python compatible with the project's pinned 3.13 toolchain,
ext4 project quota support, loop devices and the system tools `unshare`, `mkfs.ext4`, `mount`,
`umount`, `chattr`, `setquota`, `setpriv` and `blkid`. Missing tools cause refusal; the script
installs nothing. It refuses root execution in the host mount or network namespace and refuses
shared/slave propagation or interfaces other than loopback in the new network namespace.

If `setquota` is missing on the chosen Ubuntu host, prerequisite installation is a separate
operator-approved host change. Do not reinstall it merely to rerun a fixture:

```sh
sudo /usr/bin/apt-get install --no-install-recommends quota
```

The system Python 3.14.4 can load the script and emit its default plan; the synthetic suite
uses pinned Python 3.13.18. Unguarded failures and the successful guarded local operator
experiment are recorded in the checkpoint.

The guarded variant additionally requires the system `libseccomp.so.2`. The local prototype
uses libseccomp 2.6.0 with a verified native-number fallback for `file_setattr`; unknown
required syscall mappings and ABI/architecture mismatches refuse startup. The additive filter
must be loaded inside every writer before writes, preserving any earlier kernel restrictions.
It does not replace Docker's baseline profile. ARM64 and actual transport compatibility remain
unqualified. Blocked io_uring may affect a real backend, so this fixture alone cannot approve it.

From the reviewed worktree root on that host:

```sh
/usr/bin/python3 scripts/cache_quota_qualification.py
sudo /usr/bin/unshare --mount --net --propagation private -- \
  /usr/bin/python3 -E -s scripts/cache_quota_qualification.py --run-disposable --guarded
```

The successful guarded run is a separate operator action, recorded above. The script logs the new
fixture path immediately. Success prints JSON and retains `report.json` there, including
`qualification_only: true`, `runtime_authorized: false`, observations and `unmounted: true`.
The guarded report must also identify `guard: supplemental-seccomp`; the unguarded mode
reports `guard: none`. The root parent sets limits on its new image, while the smoke and probe
children load the additional process filter. Existing threads synchronize, and children/exec
retain the restrictions. Failure to load the guard stops startup before payload allocation.
On failure, retain the categorical error and fixture path; absence of a success report is a
failure, never a partial pass. Namespace teardown withdraws its private mounts after process
exit, but an explicit unmount failure still refuses the result. Inspect retained state before
any later manual cleanup; do not recursively remove a path that is still mounted.

Worker failures include the probe operation and, when available, a known categorical child
refusal. Unknown launcher/interpreter diagnostics remain categorical. Failed-launch stderr
is retained privately in `worker-<phase>.stderr` inside the new fixture: exclusive creation,
mode 0600, at most 64 KiB, no overwrite of old evidence. Raw stderr is not published in the
console or success report. A positive partial write alone is not exhaustion proof: a subsequent `EDQUOT`
is required within the fixed attempt bound. Zero progress and other allocation errors fail.

## Remaining activation prerequisites

Passing this experiment qualifies only this fixture, kernel and system-tool combination.
It does not establish support on another host. Before activation, separately qualify the real
filesystem UUID, project enforcement state, unclamped capacity, fixed outside-project allowance,
all writable binds, actual backend identity/capabilities and quarantine isolation. A safe
authoritative quota-read boundary is still required; no host capability is granted to the app.
The current userspace cache remains inactive and its provisional allowance is not replaced.

## Sources

- [mke2fs project quota initialization](https://man7.org/linux/man-pages/man8/mke2fs.8.html).
- [setquota project selection and KiB limits](https://man7.org/linux/man-pages/man8/setquota.8.html).
- [chattr project hierarchy semantics](https://man7.org/linux/man-pages/man1/chattr.1.html).
- [setpriv identity and capability controls](https://man7.org/linux/man-pages/man1/setpriv.1.html).
- [write partial transfers and subsequent errors](https://man7.org/linux/man-pages/man2/write.2.html).
