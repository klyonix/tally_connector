# Contributing to Tally ERPNext Connector

Thank you for helping. Bug reports, feature requests and pull requests are all
welcome, from anyone. Everyone taking part agrees to the
[Code of Conduct](../CODE_OF_CONDUCT.md).

## Before you start

- **New to the connector?** The [website](https://klyonix.com/tally/) explains what it does and
  [the rules Tally enforces](https://klyonix.com/tally/#rules). Much of what looks fussy in the
  code is one of those rules at work, so read them before changing what is sent.
- **A fix or a small improvement:** open the pull request directly.
- **A new feature, or a change to how the connector talks to Tally:** open an
  issue first and say what you have in mind. A maintainer will say whether it
  fits before you spend time on it. Tally's import has no undo, so changes to
  what is sent are reviewed with care.
- Issues labelled `good first issue` are small and well understood, and a good
  place to begin.

## Issues

- Search existing issues before opening a new one.
- One issue per problem, with steps to reproduce and the versions you use.
- This repository is public. Remove real company names, amounts, GSTINs, bank
  details and document numbers from anything you post.
- Security problems go through private reporting, not issues. See
  [SECURITY.md](../SECURITY.md).

## Pull requests

Every change reaches `develop` through a pull request, one feature or fix each.

1. Branch from `develop`, naming the branch after the change:
   `feat/short-name`, `fix/short-name`, `refactor/...`, `docs/...`, `chore/...`.
2. Write commits and the PR title as
   [conventional commits](https://www.conventionalcommits.org/):
   `feat: export cost centres`, `fix: keep bill references on a credit note`.
   The linter checks both, and pull requests are squash-merged, so the title
   becomes the commit on `develop`.
3. Keep the PR to one change. Formatting and refactoring go in their own PR.
4. Add or update tests. A fix should come with a test that fails without it.
5. Use demo data only: the fixtures' `Demo Traders Pvt Ltd`, `Acme Industries`,
   `Widget` and the like. Never a real company's names, figures or documents.
6. CI must pass: the server tests on a fresh site, and the linters.

## How a pull request is reviewed

1. **Open it as a draft while you work.** CI does not run on a draft, so pushes
   while you are still working cost nothing. Mark it *Ready for review* when it is.
2. **Push when it is ready, not after every commit.** Each push to a ready pull
   request runs the whole server suite. Gather your fixes and push once.
3. **Your first pull request waits for a maintainer to approve its CI run.**
   That is GitHub's protection for public repositories, not a judgement on the
   change. A pull request that changes only documentation or templates skips
   the server suite.
4. **A maintainer reviews every pull request** (see [CODEOWNERS](CODEOWNERS))
   and may ask for changes. Please answer review comments by pushing fixes, not
   by closing and reopening. Conversations must be resolved before merging.
5. **The maintainer merges.** Pull requests are squash-merged into `develop`, and
   releases are cut from `develop` with notes written by hand.

A pull request with no activity from its author for 30 days after a review may
be closed. It can always be reopened.

## Moderation

The maintainers listed in [CODEOWNERS](CODEOWNERS) moderate this repository.
They triage new issues (each starts labelled `needs-triage`), review pull
requests, and act on the Code of Conduct.

Moderators may edit or hide a comment, lock a conversation, close an off-topic,
duplicate or spam issue or pull request, or block an account that keeps
breaking the Code of Conduct. Anything posting real company data is edited or
removed straight away, because this repository is public.

To raise a conduct problem privately, use the contact in the
[Code of Conduct](../CODE_OF_CONDUCT.md) rather than an issue.

## Development setup

```bash
bench get-app https://github.com/klyonix/tally_erpnext_connector
bench --site your-site.local install-app tally_erpnext_connector
bench --site your-site.local set-config allow_tests true

cd apps/tally_erpnext_connector
pre-commit install          # ruff, prettier and eslint on each commit
```

Run the tests and the linters before you push:

```bash
bench --site your-site.local run-tests --app tally_erpnext_connector
pre-commit run --all-files
```

The dashboard is a Vue app in `frontend/`, built on
[frappe-ui](https://github.com/frappe/frappe-ui):

```bash
cd frontend && yarn && yarn dev     # or yarn build
```

Code follows Frappe's conventions: Python is formatted by ruff with tabs, every
whitelisted method declares its HTTP methods and types its arguments, and
user-facing text goes through `_()`.

## License

By contributing, you agree that your contributions are licensed under the
[GNU AGPL v3](../LICENSE).
