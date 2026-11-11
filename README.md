# harness-templates-prod

Source of truth for templates in the **production** Harness account. **Humans do not author here.**
Template content arrives only as a PR titled `promote: templates at <sandbox-sha>`, opened by the promotion pipeline
in `harness-templates-sandbox`. Stable moves are a *separate* PR that edits `stable.yaml`.

- Branch protection: no direct pushes, no force pushes, required checks, linear history, CODEOWNERS (platform
  owners + template owners on templates; platform owners on `stable.yaml`).
- On merge, `.harness/pipelines/publish-production.yaml` (production account, publish service account) registers new
  or changed files (`register/`), applies `stable.yaml` (`scripts/set_stable.sh`). No tags: the merge commit SHA identifies a release.
- **Rollback = revert the PR.** The publish pipeline re-applies the previous content / previous stable.
- Production runs from this repo's default branch only.

```
.harness/templates/account/...   promoted content (same layout as sandbox)
stable.yaml                      production stable markers (own PR, never bundled with template changes)
variables/required.yaml          copy of the account variable contract
```
Production CI runs only `lint` and the `stable` check, plus two guard rails: template changes must be a promotion
PR, and a PR may not change templates and `stable.yaml` together.

<!-- harness ci smoke test -->
