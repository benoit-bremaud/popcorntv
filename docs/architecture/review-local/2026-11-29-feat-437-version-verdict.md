# Local review — version conformity and source admission

Issue #437 adds the pure version policy and a confined local-file admission boundary for epic #306.

- Date: 2026-11-29.
- Branch: `feat/437-version-verdict`, based on `429d14a` (`origin/main`).
- Worktree: `.claude/worktrees/437-version-verdict` under the repository root.
- Scope: version verdict/ranking, whole-source local admission, kind-specific subtitle probes,
  fixture tests, specification and traceability. No transport or playback integration.
- Implementation review: Must 0, Should 0, Nice 0 after verification. Push gate: open for the
  implementation; execution qualification is recorded separately below.

## Behaviour and limits

- `versionVerdict`: primary video height at least profile quality (720 default/minimum), original
  audio, French audio and French subtitles; each missing property has its own reason.
- Language aliases and regional tags are canonicalized. Unknown, uncoded and unnamed runtime
  languages cannot prove the original audio. French original audio satisfies both audio roles.
- `rankVersions`: measured bytes/s, then peers; missing/invalid observations follow measured zero;
  full ties preserve input order. Automatic selection is null without a conforming version.
- `createSourceAdmission`: complete transport manifest matched against the entire immutable local
  snapshot. Only supported videos and SRT/WebVTT files are accepted; every accepted file passes a
  real confined probe. Evidence and subtitle association remain separate for each video.
- Linux held descriptors, lossless filename decoding, bounded traversal and post-probe identity
  checks protect local inspection. The future caller owns snapshot immutability, operation quotas
  and generation revalidation. This result cannot authorize future reads or imply playback readiness.
- Search #310 remains provisional. Real retrieval, VPN use and deployment were not performed.
  Subtitle fetching (#186), cache/scheduler/playback wiring and explicit-choice UI remain separate.

## Independent review and verification

- First correctness/security review: two Must findings and one Should; push gate closed.
  Lossy UTF-8 names could alias one inode and hide an unprobed file; matching unknown-language tags
  could incorrectly satisfy original audio; directory depth refused level eight.
- Regression evidence before fixes: four unknown-language tests and two filesystem/depth tests
  failed. After fixes, those regressions pass. Directory bytes are preserved and validated before
  opening, inventory sets must match exactly, locale names exclude indeterminate metadata, and
  directory depth accepts eight and rejects nine.
- First test-quality review: one Must and two Should. Strengthened distinct descriptor-content
  assertions and per-video audio isolation; added real subtitle concat controls that succeed with
  protocol restriction alone and fail specifically on the format restriction; covered non-French
  embedded subtitle languages.
- Second correctness/security review: all original findings fixed, no new blocking regression;
  implementation push gate open. Second test-quality review: all three findings fixed, no new
  findings. Architecture, scope, documentation and test boundaries were reviewed with the diff.
- No optional hosted review was requested. There are no hosted pull-request workflows.
- Verification of the sequential traversal correction on `0eba70d`: no new findings;
  implementation push gate open. Final execution results below cover the same source revision.

## Local execution

| Check | Result |
|---|---|
| Targeted pure policy | 39 tests passed |
| Targeted server/process contracts | 74 tests passed, real FFmpeg enabled; five suites |
| Types and lint | Passed |
| Production build | Passed on `0eba70d` |
| Complete L1 | Passed on `0eba70d`, exit 0, 2,242 tests, clean tree |
| SonarQube | PASSED on `0eba70d`, exit 0, zero open issues |
| Exact-head L2 and signature | Required on the final clean published head before merge; signed note/status are the authoritative evidence |

The initial L1 attempt was diagnostic: sandbox restrictions denied cache writes, Docker access
and native child-process fixtures. Retained separately at `/tmp/popcorntv-437-check-diagnostic.log`.
The authorized rerun uses `/tmp/popcorntv-437-check.log`. Neither a partial pass nor an isolated
fixture pass substitutes for the full recipe. No scanner rule, hook or test limit was weakened.

The first complete authorized L1 passed 96 shared, 1,062 server, 513 web, 74 local-runner,
350 retrieval-Python, 136 discovery-Python and 11 dependency-controller tests. Semgrep inspected
254 targets with 225 rules and zero findings. New policy coverage was 100% in all metrics;
admission was 100% lines/functions and 96.84% branches. Overall line coverage was shared 100%,
server 98.77% and web 99%; retrieval-Python 93.19%, discovery-Python 94.34%.

Sonar's first analysis on `8de9715` passed new coverage (93.8%) and duplication (0.0%) but
rejected the two sequential `await` loops in root opening and post-probe snapshot verification
(S9382). Both were replaced by sequential async recursion without changing file validation,
process limits or the rejection contract. The corrected source passed fresh L1, Sonar and
independent verification; the earlier successful L1 is separate evidence.

Final qualification on `0eba70dc55928bbdc1c3dfc22a5ff7a7789eadd7`:

- Complete L1: 2,242 tests passed with the same suite distribution above; types, lint,
  formatting, hooks, dependency checks, secrets and Semgrep passed. No silent skips.
- New policy: 32/32 lines, 14/14 functions and 40/40 branches. Admission: 105/105 lines,
  22/22 functions and 97/100 branches. Remaining branches are the on-disk invalid-name guard,
  a cross-device mount refusal and the conservative null subtitle-language fallback; manifest
  path validation and pure unknown-language policy have their own negative tests.
- SonarQube: PASSED, zero open issues, new coverage 93.8%, duplication 0.0%, zero new violations.
  The existing unresolved-LCOV declaration-file warning for `src/whatwg-url.d.ts` remains.
- Production build: passed. The existing HLS chunk-size warning remains.
- Final logs: `/tmp/popcorntv-437-check.log`, `/tmp/popcorntv-437-sonar.log`. Earlier passing L1
  and failed Sonar evidence is preserved with the `-8de9715` suffix. This tracked record carries
  the conclusions; temporary logs supplement it.
- At local qualification, publication, L2 and deployment had not run. `30cc550` changed only
  this report relative to qualified source `0eba70d`; the publication follow-up also adds the
  project journal entry and updates requirement status without changing runtime or test bytes.

## Publication and pre-merge qualification

- The owner approved opening the pull request. [PR #468](https://github.com/benoit-bremaud/popcorntv/pull/468)
  targets `main` and closes #437; assignee, enhancement label and project follow its issue.
- Initial published head: `30cc55040defebf6ff3eb0797cb26b2bffad4d16`, verified against origin.
  The intact pre-push hook passed all 2,242 tests and scans in 188.53 seconds.
- This journal/evidence follow-up retains its own pre-push checks and complete published-head
  L2. Merge is permitted only after `scripts/attest.sh verify gate HEAD` validates that exact
  head and every actual review comment has been addressed. No earlier signature qualifies a
  later commit. Gate evidence is retained in the worktree's Git `local-ci-runs` directory;
  the signed `refs/notes/gate` and the commit's `gate` status bind the final result to its SHA.
- No hosted reviewer or hosted CI is requested. No real retrieval, VPN use or deployment runs.

## Documentation presence

- Fresh TypeScript compiler-API count: 619/650 declarations (95.23%) in 130 source/tooling files.
- Python AST count: 165/172 public declarations (95.93%) in nine production/operational scripts.
- Combined: 784/822 (95.38%); no new undocumented export identified.
- Scope: exported functions/classes/constants/types/interfaces and public class methods; Python
  module declarations and public class methods. Excludes tests, fixture directories, generated,
  declaration/configuration files, private/protected members, nested Python helpers, bare reexports
  and indexed-access companion type aliases. Presence is distinct from documentation quality.
- This is a fresh count with an explicit scope, not a numerical before/after comparison to #310.

## Resumption and publication

Preserve the root checkout's restored `CLAUDE.md`, four untracked QA PNGs, stash `7d3e4a0`, and all
existing worktrees, including #310 evidence. Continue in this durable worktree. PR #468 is open
with the owner's approval. Publish this evidence/log follow-up, run the complete signed L2 on
its exact clean published head, verify the signature and fetch all actual PR reviews before
merge through `mise x -- just merge 468`. A fully green attested gate permits merge under the
standing owner rule; any failed check must be corrected and requalified. A staging deployment
retains its separate concrete replacement review and explicit authorization.

## Must have

None remaining in the implementation review. Local pre-publication verification passed;
publication and exact-head pre-merge requirements remain as recorded above.

## Should have

None.

## Nice to have

None.

## Intentional

An admission snapshot is a local policy boundary; the complete on-demand viewing journey still
requires the later #306 bricks. No complete-file-only playback latch is introduced.
