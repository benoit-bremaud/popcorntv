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

## Local execution

| Check | Result |
|---|---|
| Targeted pure policy | 39 tests passed |
| Targeted server/process contracts | 74 tests passed, real FFmpeg enabled; five suites |
| Types and lint | Passed |
| Production build | Passed on `8de9715` |
| Complete L1 | Passed on `8de9715`, exit 0, 2,242 tests; correction head must be rechecked |
| SonarQube | Failed on `8de9715`: two S9382 findings; correction verification pending |
| Exact-head L2 and signature | Pending publication and complete gate; no merge claim |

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
process limits or the rejection contract. The corrected source requires fresh L1, Sonar and
independent verification; the first successful L1 does not qualify these later bytes.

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
existing worktrees, including #310 evidence. Continue in this durable worktree. Finish the complete
L1 and Sonar checks, record their actual results, commit review evidence, then run the required
publication/exact-head gate. The owner must approve opening the pull request separately. No pull
request, merge, real-source trial or deployment is authorized by this checkpoint.

## Must have

None remaining in the implementation review. Execution requirements remain pending above.

## Should have

None.

## Nice to have

None.

## Intentional

An admission snapshot is a local policy boundary; the complete on-demand viewing journey still
requires the later #306 bricks. No complete-file-only playback latch is introduced.
