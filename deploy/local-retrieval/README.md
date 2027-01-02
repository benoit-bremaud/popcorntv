# Empty local retrieval behind NordVPN

Operate a private bounded qBittorrent client in Gluetun's WireGuard namespace without enabling acquisition or exposing a host port.

## Scope and tested artifacts

Issue #328, ADR-0035. This is a local empty installation, separate from discovery #327,
the #310 source search, the #311 cache and the browser/player. It is the retrieval egress
of [on-demand retrieval](../../docs/architecture/specs/on-demand-retrieval.md) (REQ-56,
NFR-18). No indexer, media, downloader submission, library mount or automatic startup is
configured. Every command that touches the real VPN file or the real tunnel is run by the
owner, never by an agent (NFR-17).

- qBittorrent: release `5.3.0_v2.1.2-ls487`, manifest
  `sha256:3d4c4545d51a690a0df15a2ff99038823a88a9822df8e794526447b9afbd7384`.
  The Compose pins are selected per architecture by the controller, so Dependabot does not
  watch them: refresh this pin by hand, with a new scan. Since 2026-12-24 the scan finds HIGH vulnerabilities
  in this stock image, so `retrieval-start` refuses it. A session does not use it: it runs the guarded client below.
- Gluetun: stable source commit `3d1e20c5551e9cae1f9d938dc7b7214a6987f27e`,
  version `v3.41.3-popcorntv.4` (image tag `popcorntv-gluetun:v3.41.3-pctv.4`). Its checked-in Go manifests patch the vulnerable
  dependencies; Go 1.27.5 and supported Alpine 3.24 are pinned in the Dockerfile.
- Local Gluetun Docker image ID (build tests, Trivy scans and contract only; connected start pending, see the QA record):
  `sha256:74b3c7b5dd16d4e995d97db8818db91a2eb4107a92ebe3e2c8ab71c3a571090b`.
  Compose uses this immutable local ID, not a floating build tag. A cold rebuild can
  produce another image identity; inspect and scan it, then review an explicit pin
  update before adoption. The build includes pinned `wg` for read-only F02 peer observation. Do not silently substitute an image or publish a private registry.

### Keep and restore the gateway image

Once the build cache is gone, a rebuild gives another image ID: Alpine updates its packages, and the build
writes dates. Every start then refuses. So keep a copy outside Docker.

Run these three commands from the root of the main checkout, never from a worktree: `data/` is not in Git, and it
disappears with the worktree.

1. **Check**. The ID must be the one above. Otherwise do not use the image, and do not save it.

   ```bash
   docker image inspect --format '{{.Id}}' popcorntv-gluetun:v3.41.3-pctv.4
   ```

2. **Restore**, when the image is missing or has another ID. Then check again.

   ```bash
   docker load -i data/build-artifacts/local-retrieval/gluetun-amd64.tar
   ```

3. **Save**, only after a correct check. This replaces the previous copy.

   ```bash
   mkdir -p data/build-artifacts/local-retrieval && docker save -o data/build-artifacts/local-retrieval/gluetun-amd64.tar popcorntv-gluetun:v3.41.3-pctv.4
   ```

**No copy left, or a new version**: only then build. `retrieval-build` moves the tag away from the pinned
image, and a Docker cleanup can then delete that image. Build, scan and run the contract from the worktree
that holds the change.

```sh
mise x -- just retrieval-build
make scan-docker-image TRIVY_EXIT=1 IMAGE=popcorntv-gluetun:v3.41.3-pctv.4
```

Pin the new ID here and in `compose.json`, run `mise x -- just retrieval-contract` (it also needs the client
image), then save the copy.

The ARM64 image has its own pin and copy: see [ARM64 gateway image](#arm64-gateway-image).

The original stable Gluetun image had 41 HIGH matches/37 distinct CVEs. A first rebuilt
runtime still had three HIGH Alpine matches and was refused. The final complete runtime
passed the blocking startup scans. OpenVPN 2.7.10 is retained only because stable Gluetun
unconditionally probes its version under the compatibility name `openvpn2.6`; the alias
reports the actual version. Only kernel WireGuard is configured or qualified.

The image has no embedded VPN secret. Keep private files outside git/build context;
the dedicated Dockerfile ignore list includes only the fixed module manifests.

## Tracked controller boundary

The newer registration controller is under construction in #313. Once an installation
contains private `dispatch` history, this empty-only controller refuses `start` and `status`
before preflight or automatic cleanup. Explicit `stop` remains available for emergency
withdrawal; it supplies no tracked-writer exit proof.

The inactive `WriterLifecycle` records a never-started incarnation, a dedicated persistent
cgroup v2 parent and write-ahead launch/stop intents. Its start API requires a separate trusted
local start permit, exact initial settings, an empty saved queue and fresh network/view evidence.
It starts an immutable client ID once. A lost start reply remains uncertain after withdrawal;
stopped/empty observations alone cannot exclude a late daemon start.
Retirement requires positive recursive kernel exit evidence and preserves pending registration
history. Parent provisioning, start-policy/lifetime qualification and existing-history migration
remain prerequisites. The [external withdrawal role](external-writer-withdrawal.md)
implements a fixed kernel stop primitive; external service wiring and late-admission exclusion
remain unqualified and inactive.

The inactive `retire_object` API now records exact-ID removal intent and requires genuine
foreground completion or a matching positive destroy event, plus fresh empty-parent evidence.
It retains mounted files and pending registration history. Its separate removal permit must
qualify the actual daemon/version and start-exclusion semantics; no default permit is supplied.
The inactive `RegistrationRetirement.reconcile` composes this receipt with preservation of the
original private config directory. It records archive intent, performs a no-overwrite rename,
synchronizes the parent and atomically retires the sole unresolved operator dispatch. Its separate
archive permit must qualify exclusive provisioning, no aliases/writers and no accepted application/
cache owners. Payload files are retained. The permanent rotation barrier blocks all new tracked
writer preparation; the old client cannot dispatch again. No configuration is recreated.
Qualified configuration rotation, the application transport, physical writeback/cache release
and connected operation remain separate work.
Keep tracked history intact and use the qualified controller lifecycle when it becomes available.

## Prepare tooling and image

```sh
mise install --locked
mise x -- uv sync --frozen --group ci
mise x -- just retrieval-check
mise x -- just retrieval-client-build
mise x -- just retrieval-prowlarr-build
mise x -- just retrieval-contract
```

Before `retrieval-contract`, [restore the pinned gateway image](#keep-and-restore-the-gateway-image). Do not
rebuild it here.

The gateway build runs the upstream firewall/settings/WireGuard test packages. It does not use the VPN
file. The Gluetun appliance needs root, NET_ADMIN and DAC_OVERRIDE to read the owner's
0600 bind files; the client is non-root, drops all capabilities and sets no-new-privileges.
All services have read-only roots, bounded tmpfs/CPU/memory/PIDs and rotated logs.
Run initialization and Compose rendering as the ordinary operator, not UID 0;
otherwise the client UID substitution would silently violate its non-root contract.
Root execution is refused before initialization or rendering. The gateway exception
does not extend to the client.
Gluetun's dedicated private resolver file is writable; the client mounts it read-only.
The configured local encrypted DNS forwarder has no Docker/host resolver fallback.

Status verifies the exact bind set and rejects extra volumes, changed tmpfs budgets or
flags, log-policy changes, entrypoint/command overrides and automatic restart. Equivalent
tmpfs size units and option order do not count as drift. Entrypoints are explicit in
Compose and image commands are cleared. `retrieval-contract` creates, inspects and removes
one never-started container per pinned image, with `--network=none`, no pull and only
private disposable dummy inputs. It also starts one disposable guarded client container, without
network and with a probe in place of `/init`, to check the seccomp profile. It starts a disposable
root gateway and a uid 1000 client without network, to check what uid 1000 may read of the
gateway (#583). It starts the real gateway without network and with a throwaway key, to check that only
the version route of its administration service answers (#613). It then runs the real
quota and view helpers in one disposable privileged container, without network, on a loop-mounted
ext4 image file. Last, it limits a second disposable volume, writes past the limit and mounts it again
(#596). It does not prove connected operation or tunnel failure.


## Prepare bounded storage

Use a new operator-selected absolute directory on a persistent local filesystem. The
provisioner exclusively creates a 100 GiB ext4 image (the default cache ceiling of
ADR-0044), or a smaller one with `--size-gib N` (3 to 100), and refuses any existing
destination. It reserves actual host blocks before and after formatting, disables mkfs
discard and checks the measured allocation. The host needs the image size plus 2 GiB free
at creation. The directory must not share a tree with `MEDIA_ROOT`; the provisioner checks it
before creating anything (see below).
It never mounts a filesystem, modifies fstab, replaces a disk or prunes another resource.

```sh
python3 scripts/create_retrieval_storage.py /absolute/path/to/new-storage
# or a smaller image: … /absolute/path/to/new-storage --size-gib 20
sudo mount -o loop,prjquota,nodev,nosuid,noexec /absolute/path/to/new-storage/retrieval.ext4 /absolute/path/to/new-storage/mount
sudo chown "$(id -u):$(id -g)" /absolute/path/to/new-storage/mount
chmod 700 /absolute/path/to/new-storage/mount
```

The image can count and limit a project (ADR-0048). `prjquota` turns the limits on: without it, the
kernel ignores them. An image made before #596 cannot do this. Do not convert it: make a new one in a
new directory. The old one is not changed.

Mounting requires the operator's interactive sudo authentication. Do not put that password
in chat or a script. The original WireGuard file is read only, validated and copied into
private installation state. The initializer never resets a foreign or partial installation.

```sh
mise x -- just retrieval-init /absolute/path/to/new-storage/mount /absolute/path/to/private-wireguard.conf MAXIMUM_RATE
```

For the native engine, set the [storage limits](#set-the-storage-limits-596) now, before anything starts.

`retrieval-start` is refused since 2026-12-24 (`retrieval_image_scan_client`): the pinned stock client has HIGH
findings (#601).

```sh
mise x -- just retrieval-start /absolute/path/to/new-storage/mount
mise x -- just retrieval-status /absolute/path/to/new-storage/mount
mise x -- just retrieval-stop /absolute/path/to/new-storage/mount
```

`MAXIMUM_RATE` is the global download ceiling in bytes/s, from 1024 to 2147483647. Use the same
value as `maximum_rate` in the engine configuration. The initializer writes it as both the normal
and the alternative limit, rounded down to a whole KiB/s. An installation created without these
limits, or with another ceiling, cannot be launched by the engine: initialize a new installation on
new storage instead of editing the settings file.

The gateway has an administration service on the loopback address that the client and Prowlarr
share. The initializer writes `gateway-roles.toml`, mounted read-only in the gateway: only
`GET /v1/version` answers, every other route refuses (#613). Without this file
(`gateway_roles_missing`), or with another content (`gateway_roles_changed`), start and status refuse
and stop the owned services. An installation created before 2026-12-24 has no such file: initialize a
new installation on new storage.

Export `MEDIA_ROOT` (absolute host path of the library) in the shell that runs the provisioner
and these commands: provisioning, initialization, start and status refuse a mount equal to,
containing or inside it (`storage_inside_media_root`). The check fails closed: an unset,
empty or relative value is refused (`media_root_undeclared`), and so is a path that is not an
existing directory (`media_root_not_a_directory`). A refused start or status also stops the
owned services. On a host without a library, export `MEDIA_ROOT=none`. Stop never needs the
variable.

Only the `retrieval` directory below that exact mount is writable to the client. File
and directory ownership, mount identity/capacity/options, the 2 GiB free reserve and
source configuration fingerprint are checked. Writable config/download directories must
be real private directories on that filesystem; nested mounts are refused. Effective
gateway environment allows only the reviewed policy and pinned Alpine PATH. Stop bypasses the free-space/runtime-file
checks so damage to a password or client configuration does not prevent an owned stop.

No port is published. Status authenticates through Docker-exec loopback HTTP, verifies
the empty queue, actual namespace identity, DNS, IPv6, resources and non-host egress.
Credentials/cookies stay in private files or process stdin and are not printed.
New installations record the operator credential name and a timezone-aware 90-day expiry
in private `credential.json`. Missing, malformed or expired metadata refuses start/status
and attempts an owned ordered stop. There is no automatic renewal or in-place password replacement yet (#453): after expiry,
initialize a new installation on new storage. Both services use `restart: "no"` on purpose:
only the controller starts them, after its proofs, so a reboot never brings the client up unverified.
An installation without this metadata, or with another manifest version, is refused:
there is no migration command; initialize a new installation on new storage.
Stop remains available without the credential file. A failed status proof also stops the
owned client before its gateway; an unconfirmed stop remains a failure.
qBittorrent 5.3's `QBT_SID_8080` and legacy `SID` cookie formats are supported.

An existing saved transfer is refused before startup; a nonempty live queue fails verification
and startup stops the owned stack. Admission, payload-size policy and transfer reconciliation
arrive with #311 and #437 before any real acquisition is enabled.

## Set the storage limits (#596)

The native engine refuses every film until the kernel limits the space of the installation. Do this once,
after the initialization and before the first start. The volume must be mounted with `prjquota`.

1. Put the installation under the limit. The command changes no file content and starts nothing.

   ```bash
   sudo python3 -I -B scripts/limit_retrieval_storage.py /absolute/path/to/new-storage/mount
   ```

   It gives project `42` to the `retrieval` folder and to everything in it. New files get the project too.
   The size limit leaves the larger of 15 % and 2 GiB of the volume free, and 256 MiB more as a margin
   for a download that runs during a check. Keep `MAXIMUM_RATE` at 50000000 (50 MB/s) or less, so that this
   margin is enough. The limit on the number of files leaves 15 % free. Keep the JSON line that it prints:
   it holds the values that the engine configuration (`project_id`, `hard_bytes`, `hard_inodes`) and the
   [qualification record](#operator-provisioning-owner-run-as-root) need. `usedBytes` is not part of them.
   This line is a reading, not the qualification itself.
2. Close the top of the volume, so that nothing can be written outside the limit.

   ```bash
   sudo chown root:root /absolute/path/to/new-storage/mount
   ```

   ```bash
   sudo chmod 755 /absolute/path/to/new-storage/mount
   ```

3. Mount the volume at each start of the machine: add this line to `/etc/fstab`. With `nofail`, the machine
   still starts when the image is missing. Nothing else starts by itself.

   ```text
   /absolute/path/to/new-storage/retrieval.ext4 /absolute/path/to/new-storage/mount ext4 loop,prjquota,nodev,nosuid,noexec,nofail 0 0
   ```

4. After the next restart of the machine, run the command of step 1 again, before any session. It must
   print the same limits. It never changes limits that are already set. Compare `device` and `kernelRelease`
   too: `device` can change when several images are mounted. If one of them differs from the qualification
   record, the engine refuses every film until you write a new record.

| Refusal | Meaning |
|---|---|
| `storage_project_quota_not_enforced` | The volume is not mounted with `prjquota`, or the image is too old. |
| `storage_quota_foreign_project` | A file already has another project. Nothing was limited. |
| `storage_quota_unexpected_entry` | The installation holds a link, a pipe or another mount. |
| `storage_quota_no_room` | The volume is too full or too small. No limit was set: free some space, then run it again. |
| `installation_missing` | The volume has no `retrieval` folder: initialize the installation first. |
| `quota_already_exceeded` | The installation already uses more than its limit. |
| `storage_quota_io` | The system refused a read or a write. Nothing is known about the limits: run it again. |
| `storage_quota_installation_busy` | Files appeared during the command. Stop the services, then run it again. |
| `quota_limits_unbounded_or_oversized` | Limits set by hand are missing or too large. They are left as they are. |

## Recovery and rollback

Start stops client before gateway, removes only the owned pair and recreates them together;
the client never retains an old gateway namespace. A failed post-start check attempts an
ordered stop and keeps private data. Another lifecycle command cannot overlap the file lock.
API/path/subnet/permission/scan failures are categorical; never print raw daemon/app logs.

Stop leaves the mounted filesystem and all data intact. There is no auto-start after reboot, and no
auto-mount without the `/etc/fstab` line of the [storage limits](#set-the-storage-limits-596). Remount the
existing image with the same options if needed, then run status/start. Do not rerun the provisioner
against that directory. Unmount only after stopping the owned client/gateway.

The [QA record](../../docs/architecture/qa/2026-11-26-issue-328-local-retrieval.md)
separates the November 2026 connected/restart/fault evidence from the pending owner-run
checks (tunnel-only failure, transfer recovery, staging, ARM64 runtime). An image scan is not proof of those
failure modes. No Pi, staging, host routing or Tailscale change belongs to this installation.

## ARM64 gateway image

Built and scanned natively on the Pi (#483), without emulation; never pushed to a registry.
The controller selects the `ARM64_RETRIEVAL_IMAGES` pins on an ARM64 host and refuses an image of another platform.

- **Pinned image**: `popcorntv-gluetun:v3.41.3-pctv.4-arm64`,
  `sha256:a3dd35f92d3245222916d2b8a65b0456d2741ad3126251ab29cdabbcbcf505eb`, built on 2026-12-24 from `3f18ec2`,
  with the Bake output set to `type=docker` on the command line.
- **Scan** of that exact ID on the Pi: no HIGH or CRITICAL finding.
- **Copy on the Pi**: `/mnt/appdata/popcorntv-build/data/build-artifacts/local-retrieval/gluetun-arm64.tar`, SHA-256
  `f83f38ad0b82884560a4695609b9915ddab715a96d8bf84cebbeb911322397f7`, made with `docker save`.
- **Image missing**: check the digest of the copy, `docker load -i` that file, then check the ID with the command
  below. It must print the pinned ID and `arm64`. Do not rebuild: a rebuild gives another ID. The pinned ID is the
  one of Docker's containerd image store, used on the Pi; another store shows a different ID.

  ```sh
  docker image inspect --format '{{.Id}} {{.Architecture}}' popcorntv-gluetun:v3.41.3-pctv.4-arm64
  ```

- **Not proved yet**: that this image runs correctly on the Pi (#509).

**For a new version only**, on the Pi. The build moves the tag away from the pinned image, and a Docker cleanup can
then delete that image: keep its copy. Build, scan and save under a new file name, then change the pin and this section.

```sh
docker buildx bake -f deploy/local-retrieval/docker-bake.hcl gluetun-arm64
make scan-docker-image TRIVY_EXIT=1 IMAGE="$(docker image inspect --format '{{.Id}}' popcorntv-gluetun:v3.41.3-pctv.4-arm64)"
mkdir -p data/build-artifacts/local-retrieval
docker save -o data/build-artifacts/local-retrieval/gluetun-arm64-new.tar popcorntv-gluetun:v3.41.3-pctv.4-arm64
sha256sum data/build-artifacts/local-retrieval/gluetun-arm64-new.tar
```

## Inactive native-client quota guard

The separate `client` / `client-arm64` Bake targets build a derivative of the existing pinned
client, adding a static fixed-init guard. It stacks a supplemental seccomp filter on all
threads before exec of `/init`; root, extra arguments, unsupported architectures, missing
no-new-privileges or existing seccomp and any installation failure refuse startup. Project-tag
mutation, quota control and io_uring calls are denied. Existing container filters remain in force.
`open_tree` and `mount_setattr` are denied too: see [Client seccomp profile](#client-seccomp-profile).
This does not set or qualify a project quota, enable a writable mount or start a transfer.

`mise x -- just retrieval-client-check` uses the pinned Go builder for formatting, vet and pure
instruction/startup tests with an 80% coverage floor. Those tests replace only OS effects and
never install a process filter. The remaining thin live syscall/main paths need operator runtime
qualification. `retrieval-client-build` loads only the separately named AMD64 artifact;
`retrieval-client-build-arm64`, run on the Pi, loads a separate ARM64 image.
These commands have not been executed for this checkpoint; consolidated validation is pending.

Neither target changes Compose, controller image pins or entrypoint expectations. The current
Compose explicitly overrides the client entrypoint with `/init`, so changing only the image
would bypass the guard and must be refused. Activation requires an exact immutable built/scanned
image, guard entrypoint and empty command, qualified actual init/client compatibility and
inheritance, and the independent physical project-quota and writer-lifetime checks. A later
Docker exec process is outside guard inheritance and receives no writer authority from it.

The inactive `5.3.0-guard.4` artifact also contains `/usr/local/bin/client-view-promote`.
This separate non-setuid helper accepts only a bounded canonical stdin grant, no arguments,
and a five-second validity window. It holds the fixed `/data` descriptor, checks namespace,
mount, directory ownership and inherited project identity, and clears only the mount's
read-only flag with `mount_setattr(AT_EMPTY_PATH)`. It rechecks identity, complete topology
and grant expiry before issuing its receipt. A receipt is not independent writable-view or
quota qualification. Unsupported kernels, denied capabilities and uncertain effects fail closed.

The inactive `MountPromotionController` composes the helper with a durable promotion intent,
foreground-exit confirmation and independently observed writable view. Activation still needs
actual qualified authority/private IPC, guarded writer integration and operator approval.
Every payload-capable process must be guarded; guarding client startup alone is insufficient. The one
exception is the short [film creation](#film-file-creation) helper, with the limits listed there.
See the [transition sequence](../../docs/architecture/diagrams/on-demand-retrieval/02-sequence-writable-mount-primitive.md).

## Client seccomp profile

`docker exec --privileged` keeps the seccomp filter chosen when the container was created. Docker's
default filter therefore refused the calls of the fixed view and quota helpers (#570,
[ADR-0054](../../docs/architecture/decisions/0054-open-three-calls-to-the-fixed-helpers.md)).

- `client-seccomp.json` is Docker's default profile (`moby/profiles/seccomp` v0.2.4, Docker 29.9.1,
  Apache-2.0) plus one rule that allows `open_tree`, `mount_setattr` and `quotactl_fd`.
- The client still cannot use them: it has no capability, and the image guard denies the three
  calls. This needs guard version 2, candidate `5.3.0-guard.6` or later. An older guard label is refused.
  Promotion needs `5.3.0-guard.7`: the labels do not tell it apart, and guard.6 fails closed at the
  quota read (#571).
- Creation passes this file. Every later check requires exactly this profile and
  `no-new-privileges`.
- When Docker changes its default profile, compare it and update the file and its test digest.
- `mise x -- just retrieval-client-build`, then `mise x -- just retrieval-contract`, checks it on a
  real AMD64 container. A probe makes the same calls on a scratch folder, then the same recipe runs the real
  quota and view helpers on AMD64 (#571). ARM64 and the Pi are checked in #509.

## Inactive server and private-exec guards

The same filter now has fixed build-time roles for client/server startup, both healthchecks,
private HTTP, metainfo fetching and stopped registration upload. No environment variable or
runtime argument selects an executable or role. Only the upload role accepts an argument:
one canonical attempt UUID, passed to the image-owned read-only script. Native credentials,
metainfo, destination and rate remain in bounded stdin frames; HTTP authority and source
admission remain separate from process filtering. The private Python wire requires these
guarded binaries and has no unguarded fallback to the current reviewed client image.

The explicit `application` / `application-arm64` Bake targets select the main Dockerfile's
`retrieval-runtime` stage. Its fixed entrypoint guards tini, Node and media descendants;
its independently launched healthcheck installs the same filter. The final default `runtime`
stage retains the existing image behavior. No staging recipe selects the candidate target.
Future qualification must build with the exact candidate `APP_VERSION`, retain image IDs and
scan evidence, verify immutable entrypoint/empty command and require the inherited Docker
sandbox for every fresh exec. No builds, tests or runtime qualification have been executed.
These targets supply packaging, not executable retrieval composition or quota qualification.

`RegistrationViewInspector` retains its strict readonly result. With an independently supplied
`GuardedClientProfile`, it can observe the candidate's initial readonly phase;
`WritableViewInspector` requires that profile and separately reads the actual writable kernel
phase. Its sibling `WritableViewObservation` cannot satisfy the existing readonly network gate.
Both bracket the actual host proc/storage and Docker metadata observations. The candidate must
be referenced by its exact image ID, keep its guarded entrypoint/empty command, run no periodic healthcheck,
and retain inherited no-new-privileges, no capabilities and at least two seccomp filters.
The qualification digest identifies trusted operator evidence; a label, digest string or filter
count alone does not qualify its contents. No observer invokes the mount helper or grants
physical quota, source, network, rate, pin or writer-lifetime authority.

`WritableNetworkInspector` compares the same independently reviewed exported gateway policy
around two actual writable views. It retains the oldest evidence timestamp, handshake freshness,
guard-profile identity and existing five-second budget. Its `WritableNetworkObservation` is a
sibling of the readonly network result; neither phase can satisfy the other inspector. No policy
capture automatically approves itself, and no writable network result authorizes client launch.

`WriterLifecycle` can require the same trusted `GuardedClientProfile` before preparation and
retain its exact immutable image in the writer anchor. Startup/healthcheck metadata are validated
on tracked observations; guarded running-authority reads refuse unsettled client execs. Launch
continues to require readonly network evidence. Quiescent-exec availability must be qualified on
the actual daemon, and the caller must independently verify the supplied qualification record.
Current Compose/container creation still uses the reviewed legacy profile; this support does
not substitute an image, create a candidate container or activate native authority/private IPC.

## Inactive guarded stopped creation

`GuardedClientCreator` provides a separate operator-only creation boundary, without a CLI or
current runtime caller. It requires the independently qualified immutable image profile, exact
installation/storage IDs and gateway, fresh private files, empty native journal/cache, a safe
canonical bind path and the first candidate's UID/GID 1000 profile. It creates only one stopped
client under the fixed installation name, with pull disabled, readonly payload, no restart,
fixed guarded startup, no periodic healthcheck and bounded resources. The current legacy Compose is unchanged.

The image keeps its `HEALTHCHECK`, but this client is created with `--no-healthcheck` (#564). Docker
runs each check as an extra process inside the client, every five seconds. The engine accepts one
process and no exec there, so it would soon stop the client for good. The engine already checks the
client every second.

Only a genuine foreground CID followed by fresh exact never-started metadata, storage/permission
and gateway process/namespace readback returns a creation receipt. No name lookup is adopted;
uncertainty retains the stopped object without automatic retry, removal, replacement or start.
The creator latches an issued attempt, and fresh invocations refuse an occupied fixed name.
There is no second durable journal: a delayed create cannot start a process, and the separate
existing exact-CID writer anchor/one-way launch remains mandatory. Creation grants no source,
VPN, quota, writer or playback authority. See the [creation sequence](../../docs/architecture/diagrams/on-demand-retrieval/02-sequence-guarded-client-creation.md).

## Inactive journaled mount promotion

`scripts/retrieval_promotion.py` requires the original completed source dispatch and stopped
relocation, strict stopped-zero inventory, a fresh readonly process/mount identity, the exact
recorded running writer and independent source/pin/quota/guard/network policy. It commits one
intent per client incarnation before its sole fixed privileged helper exec. Only an exact
canonical receipt, successful foreground completion, matching fresh writable readback and fresh
authority complete that intent. Completed lookup reobserves without replay; started intents
never adopt matching telemetry or retry. New dispatch, relocation, control writes and writer
birth refuse while any promotion remains pending. Qualified read-only control diagnosis remains
available and never clears that fence.

New installations create the bounded promotions table in the existing 10 MiB private SQLite
journal. Old/incomplete journals are preserved and refused without implicit migration; history
is retained and capped at 1024 client records, subject to the existing database budget. No
promotion CLI or listener is installed, and no current runtime calls this controller. Actual
operator qualification and approval must precede any privileged execution. Component tests use
real local source/journal/wire/observer logic with synthetic process and policy boundaries;
execution remains deferred to final validation.

## Cleanup ownership proof

Stop/removal use inspected immutable container IDs, not Compose service selection. Both
the installation nonce and any Compose project/service labels are checked against exact
names. A foreign project-labelled member refuses mutation; missing Compose labels do not
prevent stopping a proven nonce-owned ID. Stop confirms actual `Running=false` for each ID,
tries gateway after client failure and reports unconfirmed cleanup as failure. Removal
requires stopped state and uses neither force nor volume deletion. The Docker contract
suite exercises missing/foreign labels on network-disabled, never-started fixtures.

## Owner-run fault experiments

`mise x -- just retrieval-fault-plan` prints only the bounded R328-F01 plan (abrupt owned
gateway exit); `mise x -- just retrieval-fault-f02-plan` prints the R328-F02 plan
(interruption of the owned VPN endpoint). The active recipes `retrieval-fault-f01` and
`retrieval-fault-f02` are for the owner only. Each requires clean committed source, a private owner-confirmed exact-card scope (`data/local-retrieval/fault-scope.json`, git-ignored) and a separate
go for that run; the command does not grant permission or create the scope. Default planning
and unit tests perform no live fault. The 300-second budget includes a 60-second emergency
stop reserve, and failed/uncertain recovery remains red. No retry, transfer, host-route or
Pi action is included; F02 installs and removes one exact packet rule for the owned
endpoint only.


## Inactive native control socket

The application-side `createNativeControlTransport` and operator-side `NativeControlServer`
connect the existing transfer coordinator to the actual native journal/controller. The private
Unix socket accepts only read/start/stop/set-rate selectors: no host paths, Docker commands or
caller-supplied policy proofs. Its separately named 32-byte credential expires within 90 days;
credentials belong in independently provisioned private memory/files, never argv or environment.
The parent directory is owner UID 1000 mode 0700, and `control.sock` mode 0600, with Linux peer
UID/GID verification. One bounded authenticated frame is exchanged per connection.

The native service independently resolves completed source/generation history, revalidates native
authority and attempts exact owned-client withdrawal on control failure or withdrawn policy.
Unconfirmed withdrawal remains uncertain and cannot authorize deletion. Public cancellation does
not release the cache operation pin while private control IO is draining. Framing deadlines and
an absolute application timeout bound the exchange; timeout never proves remote completion.

There is no CLI, automatic listener startup or stale-socket replacement. Independently qualified
native authority, external process lifetime qualification, source/registration/promotion transport and
application runtime composition are still required. This implementation changes no active
installation. See the [control sequence](../../docs/architecture/diagrams/on-demand-retrieval/02-sequence-native-transfer-control.md)
and [implementation checkpoint](../../docs/architecture/review-local/2026-12-08-feat-313-progressive-playback.md#native-control-ipc-checkpoint--2026-12-12).


## Native source and pin inspection

The inactive socket composition now requires a concrete `SourcePinInspector` on its native
controller. Its application database path is supplied by operator composition, never by a socket
request. The existing database and parent directory must be owned by UID 1000 with modes
0600/0700; this component neither changes their modes nor migrates the application schema.
Live SQLite WAL state must remain readable. Read-only SQLite connections may use the existing
WAL shared-memory machinery; this is not an immutable/offline database snapshot.

Every native authority refresh checks the original accepted registration, matching generation,
full linear reservation, current reconciled cache epoch and a retained UUID writer barrier,
with no pending eviction. Fresh snapshots bracket actual readonly generation/payload descriptors;
device, inode and nanosecond birth times must match the existing application ledger. Unsupported
Linux birth timestamps refuse; ctime is not substituted. Directory/file replacement, hard links,
writer-barrier/epoch drift or oversized metadata refuse without a native transfer command.

This observation is instantaneous. It does not establish physical quota, VPN policy, scheduler
rate or a continuously retained writer lease. The application still retains each operation pin
through private drain. A separate durable writer barrier now survives those operations until
exact terminal eviction proof releases it. Ordinary reader-pin churn does not revoke a stable
writer barrier. No running installation was changed.


## Inactive periodic supervision and withdrawal

The generated application migration `0016_retrieval-writer-barrier` adds a per-generation writer
barrier alongside reader pins. The engine retains it before private generation work. Pause,
ordinary unpin, caller cancellation, coordinator recovery and local stop never clear it. Reader
pins still block eviction selection; a writer barrier permits an otherwise idle generation to
enter the existing retirement protocol. Only matching terminal transfer-removal and descriptor-
closure proof clears it during successful eviction.

`NativeControlServer` qualifies the recorded native writer before opening its socket and checks
again between bounded serialized requests, scheduled at one-second intervals while its server
loop runs. Native journal identity, completed promotion, no unresolved mutation, accepted source,
writer barrier, credentials, policy and current rate grant must remain qualified. Failure latches
the channel unavailable and attempts exact owned-client fencing. Later ticks retry withdrawal
only; restored policy cannot automatically re-enable the channel or replay a transfer command.

After a server restart, a grant of the previous epoch only bounds what already runs, until its own
expiry. It allows reading and stopping the exact transfer, never a start or a new rate. The server must
take the generation back in the same transaction as its new epoch: a check that starts between the two
withdraws the client. When a check only finds that the ledger changed while it was reading, it runs once
more in full, and withdraws the client if that fails too. A changed ledger refuses a read request
without a withdrawal. The engine waits at most 0.25 s for a locked application database.

Graceful socket close requires local drain and attempts owned-writer fencing. Operator runtime
composition must check `withdrawal_confirmed is True`; false remains unconfirmed and the cache
barrier stays retained. Positive writer fencing is still not transfer/provider retirement proof.
This process-local loop neither preempts an in-progress bounded command nor survives its process
being killed. External lifetime coupling, actual authority construction, physical quota/VPN/image
qualification and runtime activation remain required. No supervisor or client was launched.


## Inactive writable runtime measurement composition

`WritableRuntimeInspector` composes the existing concrete writer, writable view, network, source
and project-quota readers under the native lifecycle lock. `NativeTransferController` accepts it
explicitly alongside the identical source-inspector instance. Existing low-level compositions
still use their independently qualified policy callback; no default runtime authority or main
application startup is added.

The comparison binds settled PID/start ticks, immutable guarded image/profile, exact completed
mount-promotion policy/origin, retained generation and the actual writable payload root. Source
and quota reads bracket exported network comparison; final writer/source/promotion checks must
remain unchanged. Finite quota limits are checked against the configured owner ceiling, sampled
volume reserve, minimum inode limit and retained physical reservation. Returned observations
remain `inspection_only`; they do not establish all-writer isolation or physical enforcement.

The runtime now uses a fixed readonly client helper for quota GET operations; no host quota
capability is added to the controller. The standalone host inspection command still refuses
unavailable kernel access. The helper artifact/privileged exec boundary needs independent
operator qualification before activation. Physical/all-writer qualification, expiring reconciled grants, external process
lifetime coupling and application runtime activation remain required. No real quota, mount,
client, tunnel or deployment was changed while implementing this composition.


## Inactive readonly quota helper

Candidate `5.3.0-guard.4` adds `/usr/local/bin/client-quota-read`, a separately compiled fixed
readonly role sharing the existing promotion helper's bounded mount/descriptor identity parser.
The readonly role accepts no argv/path/command. It opens `/data` readonly, requires the exact
writable mount, namespaces, owner, inherited project and descriptor identity, performs only
one fixed quota GET through `quotactl_fd` (`Q_XGETQUOTA` since guard.7), rechecks identity/expiry and returns inspection-only values.
It exposes no quota/project setter or mount transition. The promotion and quota request shapes
are distinct; neither role accepts the other's request.

`ClientQuotaReader` invokes that fixed helper on the immutable owned client with the existing
finite `docker exec --privileged --user 0:0` exception. It brackets execution with actual settled
writer and guarded writable-view observations. A fresh request UUID, canonical bounded response,
exact request echo, identity and expiry are mandatory. Failures are not retried or adopted;
unknown helper lifetime remains unqualified and the existing supervision can withdraw the client.
The application/controller process receives no persistent quota capability, helper path option,
shell command or browser-facing privileged endpoint.

The runtime inspector now uses this adapter by default; the ordinary standalone host inspection
remains unchanged. The candidate includes a new quota-reader label; active runtime image pins,
entrypoints and deployments are unchanged. The helpers run on AMD64 in `retrieval-contract` only.
The immutable artifact, privileged role, physical/all-writer enforcement and external lifetime still
require independent qualification before activation. GET results remain inspection-only.


## Inactive readonly startup supervision

`ReadonlyRuntimeInspector` observes the settled tracked writer around the actual guarded readonly
view and reviewed exported network-policy comparison. Its fixed operator inspection binding is
only a process selector; it never becomes a registered source, cache reservation or download grant.
No accepted source or writable mount is needed to open the native socket in this phase.

`NativeControlService` derives phase from private history under the existing lifecycle lock. A
running writer without promotion requires this concrete observer. Pending dispatch, relocation
or promotion refuses readonly supervision. A completed promotion uses the existing writable
controller and its source/barrier/grant checks; it cannot fall back to readonly evidence. Failed
supervision retains the existing unavailable latch and exact-client withdrawal path. Graceful
close still requires confirmed withdrawal separately from provider/cache retirement.

This completes the local readonly supervision path, not its operator authority construction or
activation. Independent image/policy qualification, process-death coupling and application startup
remain required. No runtime, image or deployment is changed by this addition.


## Inactive pre-promotion quota measurement

Candidate `5.3.0-guard.5` adds `/usr/local/bin/client-quota-readonly`, a fixed GET-only role that
requires the actual readonly payload topology. The existing `client-quota-read` still requires
writable topology. Neither request accepts a phase, path or quota command; the binary build role
selects the phase. Both retain bounded canonical nonce-bound requests, identity/expiry bracketing
and inspection-only receipts. The default runtime pins remain unchanged.

Since candidate `5.3.0-guard.7`, both roles use `Q_XGETQUOTA`: the kernel refuses `Q_GETQUOTA` on a
readonly view (#571). Used bytes are rounded up to 512. `retrieval-contract` runs the real quota and
view helpers on a disposable ext4 image with project quotas, in a privileged container without network.
XFS and ARM64 are not measured.

`ClientQuotaReader(readonly=True)` requires the actual typed readonly view and matching immutable
guard profile. `ReadonlyPreparationInspector` composes it with the tracked readonly runtime and
actual accepted source/pin/epoch inspection. Two quota reads must retain limits/device/project;
reservations and sampled volume reserve must fit. Source/writer/network identity must remain
unchanged. No observation grants physical enforcement or all-writer authority by itself.

The local guarded disposable quota experiment passed on 2026-12-13; see the
[qualification record](../../docs/testing/cache-quota-qualification.md). It does not qualify
this new image, privileged helper role or the actual Pi installation. Startup authority
construction, external process lifetime and application activation remain pending.


## Film file creation

Candidate `5.3.0-guard.9` keeps qBittorrent 5.3.0. It upgrades the Alpine packages and builds the helpers with Go 1.27.5 (#600).

Candidate `5.3.0-guard.8` adds `/usr/local/bin/client-film-create` (#566). The engine runs it once per
`create_payload` request (protocol version 8 on `control.sock`), while the client view is still
read-only. It creates the folder of one generation and its empty `payload` file as uid 1000, through a
private writable clone that disappears with the helper. The request holds a generation, never a path.
`retrieval_film.py` commits one generation per attempt in the native journal, then reads the file back
through the host view. A repeated request returns the same empty file or refuses.
[Sequence](../../docs/architecture/diagrams/on-demand-retrieval/02-sequence-film-file-creation.md).

The journal has a new `films` table. A journal made by an older engine lacks it, and creation is refused. The journal
is never extended in place, so prepare a new installation.

The helper is the only process that writes in the payload tree without the guard (#566). Its limits: a
fixed binary, started by the engine under the lifecycle lock, for at most five seconds. It writes one
empty file through a clone that no other process can reach. It drops `CAP_SYS_RESOURCE` first, so the
hard quota also applies to it.

`retrieval-contract` runs the helper on a disposable AMD64 ext4 image, full quota included. It is outside
the gate: run it before each push that changes `client-guard`, and give the result in the pull request. ARM64 and the Pi are not
measured. Only the close command deletes a film ([retrieval session](#retrieval-session-564)).


## Inactive native authority and service composition

`NativeAuthorityProvider` composes actual readonly/preparation/writable process, view, network,
source and quota readers. It reads fixed private credentials and derives other jobs from complete
native dispatch/relocation history plus actual accepted application generations. Unknown,
unallocated or uncertain other jobs refuse; they never become an assumed empty inventory.

Independent physical enforcement, all guarded writers, external process lifetime and source/rate
policy remain a mandatory trusted reader (`NativeEnforcementObservation`). The provider binds
its fresh output to the actual tracked writer, immutable guard profile, payload root and project.
The production reader is `retrieval_enforcement.py` (below). It has no record auto-approval and no
boolean fallback. The local disposable quota report cannot approve the real image or installation.

`create_native_control_service` assembles the actual controllers, registration/preparation bridges,
shared source inspector, finite grant reader and strict readonly/writable supervision. It opens no
socket and starts no process. The entrypoint below opens the sockets. Application startup wiring
remains required.

Preparation-only observations keep measuring during an owned journaled transition. Strict
supervision still refuses pending history, and ordinary writable transfer reads require completed
promotion. Only the original controller can settle its genuine foreground operation; observing a
pending writable state cannot adopt/replay an uncertain promotion after restart.

## Native engine entrypoint and enforcement reader

ADR-0049 amendment (D1 to D3): `observe_source` and protocol version 6 are retired; version 6 is
refused on `control.sock`. The engine serves `control.sock` and `search.sock` (version 7) in the
same private runtime directory, each with its own frame credential.

- **Entrypoint**: `scripts/retrieval_native_main.py`, run by the generated unit
  `retrieval-native-<generation>.service` as
  `python3 -I /opt/popcorntv/scripts/retrieval_native_main.py --generation <generation>`. Any other
  invocation exits 2. It serves `search.sock` on a non-daemon thread and `control.sock` on the
  main thread. On SIGTERM or SIGINT the in-flight search is answered, `search.sock` is closed and
  removed, and only then is the control withdrawal confirmed. Exit 0 means a confirmed
  withdrawal; any refusal exits 1. No key, query or path is logged.
- **Enforcement reader**: `scripts/retrieval_enforcement.py` measures each authority fact afresh.
  A fact it cannot measure reads False:
  - physical quota: the qualification record below must match the live kernel quota reading;
  - all writers: every writable mount exposing the downloads tree requires a guarded process;
  - lifetime: the measured unit package digest must equal the configured one;
  - source: the fixed guard binary must be in the exact client image, inside the configured
    network profile, from a fresh observation;
  - rate: both client download limits must be set and at most the configured maximum.
- **Gating**: registration, film creation, promotion and control all require every fact, so an unqualified
  host refuses them all.

### Operator provisioning (owner-run, as root)

Agents never install, enable or start the unit, and never write these files. All files live in
`/etc/popcorntv/retrieval-native/`, owned by `root:1000`, mode `0440`, not links:

| File | Content |
|---|---|
| `<generation>.json` | Configuration `popcorntv-native-config-v4`. It includes a second frame credential, `search_credential`, with a different name and key from `credential`, and `prowlarr_port`. |
| `<generation>.prowlarr.json` | Canonical JSON (sorted keys, no spaces, one final newline): `{"expiresAtMs":<int>,"key":"<16-128 alphanumerics>","name":"<lowercase name>"}`. At most 4 KiB; expiry 90 days away at most. Rotate before it expires: an expired key refuses the start and every search. |
| `<generation>.qualification.json` | Canonical JSON, at most 4 KiB: `device`, `filesystemUuid` (the storage UUID), `generation`, `hardBytes`, `hardInodes`, `kernelRelease`, `kind` (`popcorntv-native-qualification-v1`), `projectId`. It is written from the owner's own quota qualification on that kernel. A kernel upgrade, a new storage or a changed `device` needs a new record. |

The engine goes under `/opt/popcorntv` with the repository layout (`scripts/`,
`deploy/local-retrieval/compose.json` and `probes.json`), owned by root, files `0444`. `-I`
keeps the working directory and `PYTHONPATH` off the import path; the entrypoint adds only its
own directory. Every installed file is in the lifetime package (`ENGINE_FILES`, ADR-0053): a
changed or missing file changes the measured digest, so lifetime reads False.

### Engine installation (owner-run, as root)

Build the archive from the reviewed commit, note its digest, then install it on the Pi:

```bash
git archive --format=tar -o /tmp/popcorntv-engine.tar <commit>
```

```bash
sha256sum /tmp/popcorntv-engine.tar
```

```bash
sudo python3 -I scripts/install_retrieval_engine.py --archive /tmp/popcorntv-engine.tar --sha256 <hex> --generation <32 hex>
```

The installer reads only `ENGINE_FILES` from the archive, writes `/opt/popcorntv` through one
atomic rename, and prints the lifetime digest the engine measures. It enables and starts nothing.
It refuses to replace another engine (`install_engine_differs`): use the next section.

### Engine replacement (owner-run, as root)

It is tested on a computer only, not on the Pi (#509). Close the retrieval session first: the command refuses while
one is open. Build and copy the archive as above, and run the command from a checkout of the **same commit**:

```bash
sudo python3 -I -B scripts/replace_retrieval_engine.py replace --archive /tmp/popcorntv-engine.tar --sha256 <hex>
```

The answer gives `engine`, the digest of the installed engine, and `previous_engine`, the digest of the one kept in
`/opt/popcorntv-previous`. Then plan a new generation and install its units with the installer above. A session planned
before the replacement never starts: `session_package_mismatch`.

To put the previous engine back, close the session again. Without `--engine`, the command gives the digest and changes
nothing. With it, it deletes the engine installed now:

```bash
sudo python3 -I -B scripts/replace_retrieval_engine.py restore --engine <previous_engine>
```

| Answer | What to do |
|---|---|
| `engine_missing: true` | The command was cut between two renames, and nothing can start. Run it again, or run `restore`. |
| `replace_session_open` | Close the session first. |
| `session_busy` | Another session command runs. Wait for its end. |
| `install_archive_member_invalid`, `replace_engine_incomplete` | The checkout and the archive are not of the same commit. Nothing changed. |
| `replace_confirmation_required` | `restore` needs the digest given in `previous_engine`. |
| `replace_previous_unusable` | No whole previous engine is kept. Use `replace` with its archive. |
| `replace_helper_unsafe` | `/usr/local/libexec/popcorntv/retrieval-lifetime.py` is not a file of root. Find out why before anything else. |
| `replace_engine_damaged` | The installed engine could not be checked. Nothing changed. Run it again. If it comes back, add `--delete-damaged`: this engine is then deleted, not kept as previous. |
| Any other reason | Run it again. If it comes back, stop there and report it. |

### Facts not measured honestly yet

These stay False on a real host until an owner decision or qualification. The engine then
refuses registration and control.

- **All writers**: the client must be present and guarded even during its read-only phase.
  A read-only server bind does not by itself grant write access to downloads. A writable mount of the entire volume, any parent of
  downloads or any subtree still requires a guarded process. An unreadable snapshot refuses
  qualification. A writable host volume root blocks admission. Mount visibility
  alone does not establish the absence of inherited writable file descriptors.
- **Project quota**: the engine uses the observed client mount to select
  `client-quota-readonly` before promotion or `client-quota-read` on a writable view.
  The client reader checks the view again before and after the read. A changed mount,
  refused helper or expired observation leaves the project unverified. The engine needs
  no host quota capability. The operator record must still match both live hard limits.
  Measure the full five-second authority budget on the Pi before enabling retrieval.
- **Rate unit**: qBittorrent 5.3.0 stores the global limits in KiB/s and reports `dl_limit` and
  `alt_dl_limit` in bytes/s (measured on the pinned AMD64 image, #563). The reader requires
  `1 ≤ limit ≤ maximum_rate` for both, in bytes/s. Zero, unlimited or unset reads False.

## Native runtime mounts

Option A (#509, accepted 2026-12-22) separates installation from runtime. The owner
uses the session command, which installs the containers and the journal before it changes the layout. During runtime
the dedicated volume remains writable at the filesystem level but its host mount is
read-only. A filesystem-wide read-only remount would also disable the journal.

The native reader checks the complete findmnt tree before and after each observation.
Exactly four writable self-binds are permitted under `<storage>/retrieval`:

| Relative path | Purpose |
| --- | --- |
| `dispatch` | SQLite journal and recovery |
| `config` | Client state |
| `prowlarr` | Indexer state |
| `resolv.conf` | Gateway resolver file |

Each bind must retain its original filesystem root, device, UUID, type and
`nosuid,nodev,noexec` flags. No additional children or nested mounts are allowed.
The host sees `transfer/downloads` through the read-only parent. Only the guarded
client may promote its private view to writable. The application receives a read-only
writer bind. Never grant a process an exception just because it shares the host namespace.

With the installation's existing `MEDIA_ROOT` setting, run the following as its owner
in the host mount namespace. The check reads the layout and manifest without starting any
service. It requires the four self-binds above and rejects writable aliases of downloads.
A pass covers this namespace only. It does not qualify the quota or other processes.

```sh
MEDIA_ROOT=<library path or none> python3 -B scripts/local_retrieval.py check-layout --storage /mnt/appdata/popcorntv-retrieval-staging
```

No mount is created by the reader. Qualify on disposable
storage first, including journal recovery, film creation, guard promotion, quota
inspection and withdrawal. A failed observation blocks admission. Do not change the
Pi layout while a service holds the previous mount or writable file descriptors.

## Pi tracked lifecycle (ADR-0053)

The Pi runs the gateway, the guarded client and the acquisition Prowlarr under one project,
`pctv-retrieval-<id>`. Containers are created once per session, then reused by exact id until it is
closed (ADR-0053, amended on 2026-12-23). Use the [session command](#retrieval-session-564): it runs
the steps below in order. The [lifecycle sequence](../../docs/architecture/diagrams/on-demand-retrieval/02-sequence-pi-staging-lifecycle.md)
fixes the order.

- **Images**: build Prowlarr and the guarded client natively on the Pi, which has no `just`:
  `docker buildx bake -f deploy/local-retrieval/docker-bake.hcl prowlarr-arm64`, then the same command with
  `client-arm64`. Scan each image with
  `make scan-docker-image IMAGE=<id>`, then record its immutable id (`docker image inspect --format '{{.Id}}' <tag>`).
  The gateway is already pinned: see [ARM64 gateway image](#arm64-gateway-image).
- **Prowlarr state**: create `<storage>/retrieval/prowlarr` as uid 1000, mode `0700`, before the
  installation. Prowlarr has no host port; the engine reaches it through the client on
  `127.0.0.1` (ADR-0049).
- **Prowlarr login** (#514): before the first session, write `<storage>/retrieval/prowlarr/config.xml` as uid 1000,
  mode `0600`, with the lines below. Replace the key with 32 random hexadecimal characters, for example from
  `openssl rand -hex 16`: it must be the same `key` as in `<generation>.prowlarr.json`, otherwise the engine's
  searches are refused. Prowlarr keeps these lines and adds its other settings.

  ```xml
  <Config>
    <ApiKey>your-32-hexadecimal-characters</ApiKey>
    <BindAddress>127.0.0.1</BindAddress>
    <Port>9696</Port>
    <AuthenticationMethod>Forms</AuthenticationMethod>
    <AuthenticationRequired>Enabled</AuthenticationRequired>
    <AnalyticsEnabled>False</AnalyticsEnabled>
  </Config>
  ```

  The session reads this file before it is spent, and again before Prowlarr starts. It refuses with
  `prowlarr_settings_missing`, `_unreadable` (owner, mode, link or size), `_invalid` (XML) or `_unsafe` (another
  login setting or address). Correct the file while Prowlarr is stopped.

  No account exists yet, so the login page lets nobody in. The engine does not need one: it uses the API key. The page
  is reachable only inside the network of the gateway: the owner creates the account and the source with
  the [set-up command](#prowlarr-source-636).
- **Download folder**: create `<storage>/retrieval/transfer` and `<storage>/retrieval/transfer/downloads`
  as uid 1000, mode `0700`, before the first session.
- **Install and start**: only the session command does it. Containers made outside a session cannot be
  closed by it. The gateway starts alone; client and Prowlarr are created stopped on
  `container:<gateway id>`; the three ids go to `tracked.json` (`0600`). Prowlarr then starts, and the
  network namespace of every running dependent is compared with the gateway's. The gateway's is read from
  inside it, because Linux hides that link of a root process. The engine alone starts the client.
- **Emergency stop**: `python3 scripts/retrieval_tracked.py stop --storage <storage>` (no `just` on the Pi) stops Prowlarr, the client, then
  the gateway. The session must still be closed.
- **Refusals**: `gateway_replaced_rebuild_required` when the gateway id or namespace differs;
  `dependent_running_without_gateway` when a dependent runs on a stopped gateway, since a
  restarted gateway would leave it without network. Any failure after a mutation stops all three.
- **Rebuild**: close the session, then start a new one. The guarded creator refuses once the journal
  has history.

## Retrieval session (#564)

One owner command starts and closes everything. It is not qualified on the Pi (#509).

Before the first session, check that `/usr/bin/python3 --version` gives 3.12 or later, then prepare the
folders of the [tracked lifecycle](#pi-tracked-lifecycle-adr-0053) and
`/etc/popcorntv/retrieval-native` (owner `root`, mode `0755`).

1. **Plan.** Prints a new generation. It also creates two folders when they are missing:
   `/var/lib/popcorntv/retrieval-sessions`, the history of every session, and
   `/etc/popcorntv/retrieval-lifetime`, where the engine finds its session. The very first time, the command is not
   installed yet: make a generation with `python3 -c 'import uuid; print(uuid.uuid4().hex)'`, do
   step 2 with it, then run `plan` once for the folders and ignore the generation it prints.

   ```bash
   sudo python3 -I -B /opt/popcorntv/scripts/retrieval_session.py plan
   ```

2. **Install the units** of this generation with the installer above, then reload systemd.
3. **Write two records** in `/etc/popcorntv/retrieval-native/`, owner `root`, group `1000`, mode
   `0440`: `<generation>.prowlarr.json` and `<generation>.session.json`. The session record holds
   `kind` (`popcorntv-session-v1`), `prowlarrImageId`, `engine` (the engine configuration) and
   `server` (the server configuration). Leave out the ids of the client and of the gateway, the
   network namespace and `closedContainers`: the command adds them.
4. **Start.** The staging server must be stopped. The first time, start with no film and do the
   [source set-up](#prowlarr-source-636) before starting the server.

   ```bash
   sudo python3 -I -B /opt/popcorntv/scripts/retrieval_session.py start --generation <hex> --storage <path> --media-root <library path or none>
   ```

5. **Decide about the film, while the server still runs.** A session holds one film at most, and closing
   deletes it. Note its title, and ask the people who use PopCornTV whether someone wants to keep it. If
   so, do not close: a film cannot be carried over to the next session yet.
6. **Close**, after the server is stopped. If it is interrupted, run the same command again.

   ```bash
   sudo python3 -I -B /opt/popcorntv/scripts/retrieval_session.py close --generation <hex> --storage <path>
   ```

- **Answer**: one JSON line. `refused` gives the reason. `close_required: true` means that the session
  is spent: close it, then plan a new one. With `false`, nothing changed.
- **Film** (`session_film_confirmation_required`): the session holds a film, and nothing has changed. The
  answer gives its `generation` and its size in bytes, not its title: PopCornTV does not show this
  identifier. If you did not decide in step 5, for example after a reboot, ask the same people now.
  As long as you are not sure, stop here: the film stays, and no new session can start.
  Otherwise repeat the command with `--delete-film <film generation>`, also after an interruption. The film is
  deleted for good. `availableBytes` gives the space left.
  The size is that of the file. A film that is only partly downloaded can use less space.
- **Unknown file** (`session_holds_files`): nothing is deleted. Look at `retrieval/transfer/downloads` and
  `retrieval/downloads`, and move away what is not the film. Then run the same command again.
- **Film not recognised** (`session_film_unknown`, `session_film_changed`): this run did not delete the
  film, but the engine and the containers are already gone. No new session can start until this one is
  closed. Do not delete a folder that you cannot identify. Move the whole folder
  `retrieval/transfer/downloads/<film generation>` off this storage and keep it, then run the same command
  again.
- **Result not known** (`session_film_unconfirmed`): the film may be deleted or not. Change nothing by hand.
  Compare the folder above with `retrieval/archive/<session generation>/film.json`, which names the film
  before it is deleted. Without this file, nothing was deleted. Run the same command again if the file is
  missing, if both name the same film, or if the folder is gone. Otherwise stop, and keep everything.
  If the answer is the same again and the folder is still there, the journal may be damaged: move the whole
  folder off this storage, keep it, and run the command again.
- **Update order**: update the server image before the first start with this version. An older server
  refuses a configuration that holds `closedContainers`.
- **Doubtful containers**: when closing cannot prove what happened to one, for example after
  `docker container prune`, it lists the exact ids of the session. Check them, then repeat the command
  with one `--confirm-container ROLE=ID` for **every** id in the list. Closing keeps the
  confirmation once the engine is stopped. If it was refused before that, give the ids again.
- **`session_partial_invalid`**: an interrupted installation has lost its gateway. Remove the
  containers of this installation yourself, by exact id, then close again.
- **Ctrl-C or a lost connection**: the current step stops its own containers first, which can take a minute. The answer then
  says whether the session must be closed.
- **Image scan**: before it changes anything, the start scans the three images it runs with the pinned Trivy:
  gateway, guarded client and Prowlarr, by exact ID. A HIGH or CRITICAL finding outside the root `.trivyignore.yaml`
  refuses the start, and so does an image for another platform (`retrieval_image_platform`).
  `retrieval_image_scan_gluetun`, `_client` or `_prowlarr` names the image that has
  a finding or could not be scanned. The reports (`retrieval-<image>-<id>.json`) stay in
  `~/.cache/popcorntv-trivy` of uid 1000, the database in `~/.cache/trivy`. No new report means that the scan itself did not run.

## Prowlarr source (#636)

One owner command creates the Prowlarr account and adds Internet Archive. It opens no page and no port. It was tested
offline on the AMD64 image only, not on the Pi, through the VPN or with the real source.

1. Check that the installed engine contains this command. If it is older, [replace it](#engine-replacement-owner-run-as-root)
   first.
2. Start a session with no film. Leave the staging server stopped.
3. In a terminal, as uid 1000 and without `sudo`:

   ```bash
   python3 -I -B /opt/popcorntv/scripts/retrieval_indexer.py --generation <hex> --storage <path>
   ```

4. Choose a password of 12 characters or more and keep it in your password manager. The command asks for it twice the
   first time, then once. The user name is `owner`.
5. Note the number in `{"indexerId": 1}`. It goes in the server configuration of the **next** session record.

An existing account or source is never replaced. After Ctrl-C, wait one minute, then run the same command again.

| Refusal | What to do |
|---|---|
| `indexer_session_mismatch`, `indexer_engine_stopped`, `indexer_container_stopped`, `gateway_replaced_rebuild_required` | Check the generation and the storage path. If they are right, close the session and start a new one. |
| `session_server_running`, `indexer_session_has_film` | Stop the server. With a film, do the set-up in the next session. |
| `indexer_port_published` | Stop everything: the gateway must publish no port. |
| `native_configuration_unavailable`, `native_prowlarr_key_unavailable` | Check the generation, the two records and the expiry of the key. |
| `indexer_request_running`, `indexer_prowlarr_not_ready`, `indexer_definition_missing`, `indexer_no_answer`, `indexer_account_unconfirmed`, `indexer_interrupted` | Wait one minute, then run it again. |
| `non_root_operator_required`, `indexer_terminal_required` | Run it in a terminal, as uid 1000, without `sudo`. |
| `indexer_password_too_weak`, `indexer_passwords_differ` | Run it again with 12 printable characters or more, typed twice. |
| `indexer_test_failed`, `indexer_test_unconfirmed`, `indexer_creation_unconfirmed` | The source did not answer clearly. Run it again later. The account is kept. If it still fails the next day, Prowlarr may refuse the settings: report it. |
| `indexer_password_refused` | Wrong password. If it is lost, follow the recovery below. |
| `indexer_key_refused` | The key of `<generation>.prowlarr.json` is not the one of `config.xml`. |
| `indexer_other_account`, `indexer_other_source`, `indexer_other_application` | Prowlarr holds something that this command did not create, and it was not replaced. Follow the recovery below. |
| `indexer_setup_changed` | Something changed during the run. Check that nobody else uses this Prowlarr, then run it again. |
| `indexer_definition_changed` | Internet Archive has new settings. The command needs a code change. |
| Any other reason | Run it again. If it comes back, close the session. |

**Recovery**, for a lost password or a foreign account or source. Films do not need the password: the engine uses the
key.

1. Close the session.
2. Move `<storage>/retrieval/prowlarr` away. Create it again (`0700`) with a new `config.xml` (`0600`), as in
   [Prowlarr login](#pi-tracked-lifecycle-adr-0053).
3. Plan a new generation, install its units and write its records, with the same key as `config.xml` and without the
   old source number.
4. Start the session, run the command and note the new number.
5. Delete the old folder: it holds the old key and the password hash.
