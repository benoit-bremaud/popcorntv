# External writer withdrawal role

The inactive #313 root role consumes one explicit native-start permit or stops one previously provisioned writer generation, without enabling acquisition or cache release.

## Implementation boundary

`scripts/retrieval_lifetime.py` is standalone Python using only the standard library. Its default
command prints a plan and reads no host state. The mutually exclusive operations are
`--consume-admission GENERATION` and `--withdraw GENERATION`; both require real and effective
UID 0 before opening any file. No caller path, process ID,
Docker command, client ID or quota setter is accepted. Its filesystem/clock substitutions are
private unit-test boundaries, not CLI options.

The role is not installed, connected to systemd or invoked by application startup. Never run a
mutable checkout as a privileged service. Installation must first provide an exact, root-owned
immutable bundle/interpreter identity and the external lifetime/admission contract below.
The ordinary empty retrieval controller retains its root-execution refusal.

## Offline service package

`scripts/retrieval_service.py --generation GENERATION` prints a deterministic JSON package; its
no-argument command prints only a plan. The package contains exact bytes, root-relative paths,
read-only installation modes and individual/aggregate SHA-256 identities for the standalone
helper, native-service lifetime drop-in and bound writer slice. It writes no files and neither
installs units nor calls the manager. Do not copy it over an existing deployment.

The native drop-in fixes UID/GID 1000 and `system.slice` placement, disables automatic restart,
uses control-group stopping, and replaces the pre-start/post-stop command lists with exactly the
two fixed isolated-Python root roles. The full-privilege exception applies only to those fixed
commands. The writer slice binds to and is ordered after that exact native service generation.
A separately qualified base unit/entrypoint is still required: the package deliberately supplies
no main `ExecStart` command or automatic installation target.

The regression suite loads these files using `systemd-analyze verify` under a temporary root,
with generators disabled and a synthetic base unit. It checks valid ordering and deliberately
injects a cycle to ensure verification fails. This parser check installs/starts no services and
qualifies neither target systemd/Docker behavior nor the native base program. The local checker
observed for this checkpoint is systemd 259.9; the actual Pi version remains uninspected.

## Native service assembly and process lifecycle

`NativeRuntimeConfiguration` in `scripts/retrieval_native_service.py` supplies the exact
installation/database/socket, inspection binding, immutable guard/network profiles, named expiring
socket credential and physical/rate limits. `compose_native_service` constructs actual writer,
readonly/writable view/network, source-pin, quota, authority, finite-grant, registration,
preparation and authenticated control components. Every reader shares the configured scope.
Per-job network expectations reuse the fixed reviewed policy only within the exact configured
installation/client/storage/namespace. No socket, file, client, credential or approval is created
by composition. Independent enforcement remains a mandatory existing reader, without a fallback.

`run_native_service` owns the concrete authenticated socket on the main thread as UID 1000.
SIGTERM/SIGINT only latch quiescence. New requests are refused, already accepted bounded work
finishes, then the service withdraws its owned writer and closes its exact socket. Old signal
handlers restore on success, failed startup, callback failure and withdrawal uncertainty.
Supervision loss causes withdrawal and a failure exit through the caller; uncertain withdrawal
cannot report a clean stop. A signal received during initial or periodic supervision drains
normally rather than becoming a false health failure. Stale sockets are never adopted or removed.
Accepted application cache ownership remains retained.

Tests exercise actual process signals, authenticated Unix requests, readers/journals and shutdown
in isolated child processes. Only client/kernel/process observations and the independent
enforcement boundary are synthetic. These are execution tests of the native lifecycle, not
qualification of a real download client or root service. Operator configuration loading,
production enforcement, fixed base-unit/entrypoint installation and target acceptance remain
incomplete; no deployment CLI silently replaces them with test callbacks.

## Fixed ownership record

The only record location is `/etc/popcorntv/retrieval-lifetime/GENERATION.json`. Every directory
component must be root-owned and not group/other writable. The file must be regular, root-owned,
not group/other writable, singly linked, no-follow opened and at most 8192 bytes. Its contents are
canonical sorted compact ASCII JSON with one trailing newline and exactly these string fields:

| Field | Contract |
|---|---|
| `kind` | `popcorntv-writer-withdrawal-v1` |
| `generation` | 32 lowercase hexadecimal characters encoding a version-4 UUID |
| `installation_id` | 16 lowercase hexadecimal characters |
| `storage_id`, `boot_id` | Canonical nonzero UUIDs, with the current boot matching |
| `client_id` | 64 lowercase hexadecimal characters identifying the pre-owned client |
| `device`, `inode` | Canonical positive decimal identities of the already provisioned parent |

This record authorizes withdrawal of an exact owned group. It is not a physical-quota, guard,
source, rate or lifetime qualification certificate. A disposable quota report is not this record.
No code in this role creates, updates or repairs records.

## Single-use native admission

`issue_permit` writes `/run/retrieval-native-GENERATION/admit.json` once. The permit names the
generation, installation, storage, client and boot. It does not name the writer group, which can
start only after the engine. Its directories and file meet the same root-ownership and no-alias rules.

The same file is renamed once, so exactly one of these two wins:

- The engine start (`consume_admission`) checks the permit, the kernel mount, the namespaces and the
  boot, renames the file to `spent.json`, synchronizes the directory, then checks everything again.
- The closing (`revoke_admission`) renames it to `revoked.json`, whatever it contains. It answers
  `revoked`, `spent` or `absent`. `absent` is normal after a reboot, but does not prove that the
  engine is stopped: the closing must also check the unit.

An existing `spent.json` or `revoked.json` always refuses, whatever its type. A failure after the
rename leaves the permit spent. There is no rearm or reset, automatic credential renewal, client
start, cgroup mutation or privileged arbitrary-command execution. A successful start answer contains
`admission_consumed: true`, `runtime_authorized: false` and `cache_retirement_authorized: false`.

This permits only initial native-supervisor startup. It does not adopt a live client or prove an
empty writer tree. Those checks remain in the separate qualified client lifecycle after native
startup.

## Kernel withdrawal operation

A token derives the exact systemd hierarchy
`/retrieval.slice/retrieval-writer.slice/retrieval-writer-GENERATION.slice`. The Docker parent is
the final slice name. Existing `pctv-writer-...` anchors remain readable by `WriterLifecycle`;
this new role does not target or migrate them.

The helper requires its mount and cgroup namespaces to match process 1, an unre-rooted cgroup-v2
mount at `/sys/fs/cgroup`, the matching mount device, and a helper process outside the target
subtree. It walks retained directory descriptors without following symlinks, verifies the recorded
parent device/inode and `domain` type, and checks a well-formed `cgroup.events` before mutation.
Each kernel file must be regular, root-owned, singly linked and on the same cgroup device.

It opens `cgroup.kill` without create/truncate and performs one exact write of `1`. It then waits
up to five seconds for `populated 0`, rechecks the path's device/inode and namespace/boot facts,
and returns an observation with `runtime_authorized: false` and
`cache_retirement_authorized: false`. Missing/stale/aliased targets, uncertain writes, malformed
kernel readings and timeouts refuse categorically. There is no retry or absence-based success.

The [kernel contract](https://docs.kernel.org/admin-guide/cgroup-v2.html) covers recursive killing,
including concurrent forks and migration protection during that operation. An empty observation
does not exclude a later new process joining the group. It cannot settle an uncertain daemon
command, release accepted cache content or prove provider retirement.

## Remaining integration and qualification

External service wiring must execute the role outside the writer tree even after native
SIGKILL, prevent a delayed Docker request from restarting the native service, and retain an
implemented root-owned consumed-once admission latch. Start-limit counters alone are
insufficient because systemd garbage collection may clear them. The exact service, daemon,
image, kernel, cgroup permissions, latch and late-command behavior need explicit target
qualification before any production lifetime reader may grant authority.

Synthetic tests cover actual parsing, concurrent admission/retained refusal, descriptor operations
and bounded polling on temporary
ordinary files, with only UID/ownership and kernel/process fixtures substituted. They never write
host cgroups, start clients or install services. No privileged experiment or Pi command is part of
this implementation checkpoint. See the [sequence diagram](../../docs/architecture/diagrams/on-demand-retrieval/02-sequence-external-withdrawal.md)
and [task handoff](../../docs/architecture/review-local/2026-12-08-feat-313-progressive-playback.md).
