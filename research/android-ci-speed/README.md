# Android CI speed and cost

## Question

Android release builds on GitHub Actions feel painfully slow, and Actions usage is near the account limit
(Daniel, 2026-12-04). What makes the `android` workflow slow, and what are the options to speed it up or move it?

## Status

answered (2026-12-04): recommendation below, not yet implemented.

## Findings

**Measured** (confirmed, `gh api .../actions/runs/<id>/jobs`, run for `android-v1.040`, 2026-11-29):

| Job | Time | Of which |
| --- | --- | --- |
| `apk` | 7 min | `Build` (assembleFdroidRelease, native CMake for sherpa-onnx and the other `third_party` submodules) 5 min 45 s; Play bundle 37 s |
| `repro` (`needs: apk`) | 6 min | `Unsigned build` 5 min 6 s, a full rebuild with `--no-build-cache` |
| `cdn` | 20 s | |
| **Total** | **~13 min** | Runs on `ubuntu-latest`; no ccache, no native-output cache |

- Most of the time is the native C++ compile, done twice in sequence.
- Hebrish-ASR/Hebrish-App is public: standard GitHub-hosted runners are free for public repos, so these builds
  should not count towards the account's included minutes (GitHub billing docs, read 2026-12-04; per-repo usage not
  checked: the gh token lacks the `user` scope). Usage near the limit is likely from private repos.

**Runner providers** (pricing pages read 2026-12-04, Linux x64, USD per minute):

| Provider | 4 vCPU | 8 vCPU | Free allowance | Drop-in |
| --- | --- | --- | --- | --- |
| GitHub standard | free (public) | – | Private: $12 (Free) / $18 (Pro) credit a month | – |
| GitHub larger runners | 0.012 | 0.022 | none; billed on public repos too | runner group label |
| Blacksmith | 0.004 (sizes unverified) | – | 3,000 min a month | `runs-on` label |
| Ubicloud | 0.0025 / 0.004 premium | 0.005 / 0.008 | 1,250 min a month | label |
| Namespace | 0.004–0.006 | 0.008–0.012 | 2,000 min on the $20 plan | label |
| WarpBuild | 0.008 | 0.016 | not listed | label |
| Depot | 2 vCPU 0.006 | – | 2,000 min on the $20 plan | label |
| RunsOn (own AWS) | ~0.0013 spot | – | free for non-commercial with a link back | CloudFormation install, then label |
| BuildJet | – | – | – | shut down |

Sources: docs.github.com (about-billing-for-github-actions, actions-runner-pricing), blacksmith.sh/pricing,
ubicloud.com/use-cases/github-actions, namespace.so/pricing, warpbuild.com/pricing, depot.dev/pricing,
runs-on.com/pricing, buildjet.com. Whether Blacksmith's and Ubicloud's free minutes apply to public repos was not
confirmed.

**Acceleration without changing runner:**

- ccache via `hendrikmuhs/ccache-action`, passed to CMake with `-DCMAKE_C_COMPILER_LAUNCHER=ccache
  -DCMAKE_CXX_COMPILER_LAUNCHER=ccache` in `externalNativeBuild { cmake { arguments } }` (action README; NDK use is
  inferred, not tested here).
- Or cache the built `.so` files with `actions/cache`, keyed on the submodule SHAs, NDK version and CMake flags
  (inferred).
- `repro` must stay a clean, uncached build (it mirrors f-droid.org), but it doesn't need to wait for `apk`: start
  it in parallel and only download the release APK at the compare step. Wall time drops from ~13 to ~7 min (inferred).
- Self-hosted runner on an own machine: free and fast, but on a public repo fork PRs could run code on it; use
  ephemeral runners and require approval for outside contributors (general knowledge, not fetched).

## Recommendation

1. Run `repro` in parallel with `apk` (`needs` only on the compare step's artifact): about −6 min wall time, no cost.
2. Add ccache (or a `.so` cache) to `apk` only: should cut most of its ~6 min native compile on repeat builds.
3. Only if still too slow: Blacksmith or Ubicloud via a `runs-on` label change (cheap, faster CPUs), or a self-hosted
   runner on the home server with ephemeral, approval-gated jobs.
4. For the minutes limit: check per-repo usage at github.com/settings/billing (or grant `gh` the `user` scope); the
   culprit is probably a private repo, not this one.
