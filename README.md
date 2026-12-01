# harness-templates-prod

Source of truth for templates in the **production** Harness account. **Humans do not author here.**
Template content arrives only as a PR titled `promote: templates at <team-repo-sha>`, opened from branch
`promote/<team>` by the promotion pipeline in that team's repo (`harness-templates-sandbox` is the reference team repo). Stable moves are a *separate* PR that edits `stable.yaml`.

- Branch protection: no direct pushes, no force pushes, required checks, linear history, CODEOWNERS (platform
  owners own everything here: they are the account-level release gate).
- **Teams.** `teams.yaml` lists each team, its org and its identifier prefix. Account template ids share one namespace,
  so a team may only promote ids starting with its prefix (the account admins' own entry has an empty prefix and may not
  use another team's). `check_templates.py promotion` enforces this from the `promote/<team>` branch name on every PR
  that touches templates, and refuses any other changed file in it. Revert branches (`revert-<n>-promote/<team>`) pass the same rule.
- On merge, `.harness/pipelines/publish-production.yaml` (production account, publish service account) applies `stable.yaml` (`scripts/set_stable.sh`). No tags: the merge commit SHA identifies a release.
- **Rollback = revert the PR.** The publish pipeline re-applies the previous content / previous stable.
- Production runs from this repo's default branch only.

```
.harness/orgs/InternalOps/templates/<id>/...   promoted content, registered by Harness GitX
teams.yaml                       who may promote, and the identifier prefix each team owns
stable.yaml                      production stable markers (own PR, never bundled with template changes)
variables/required.yaml          copy of the account variable contract
```
Production CI runs only `lint` and the `stable` check, plus two guard rails: template changes must be a promotion
PR, and a PR may not change templates and `stable.yaml` together.
