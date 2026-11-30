# Contributing to Orbital

Thanks for your interest in improving Orbital. This document covers
the mechanics of contributing; for local environment setup (minikube, the
console, the demo auth stack) see [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md).

## Before you start

For anything beyond a small fix, please open an issue first to discuss the
approach — it avoids wasted work on a PR that doesn't fit the project's
direction. Check [SPEC.md](SPEC.md) for the current functional spec and the
README's Status section for what's already in progress.

## Making changes

1. Fork the repo and create a branch off `main`.
2. Follow the setup in [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) to run the
   control plane and console locally.
3. Keep changes focused — one logical change per PR makes review faster and
   keeps `git bisect` useful.
4. Add or update tests under `tests/` for control-plane changes. There's no
   fixed style guide; match the conventions already used in the file you're
   editing.

## Before opening a PR

Run what CI runs:

```bash
make test        # control plane (pytest)
make lint         # control plane (ruff)
make typecheck    # control plane (mypy)
make cli-install cli-test cli-lint cli-typecheck   # CLI, if you touched cli/ or the API
make e2e-local     # end-to-end: real CLI binary vs. a real control plane
make access-doc    # if you added/changed an endpoint's access in src/orbital/access.py
make api-types     # if you changed the API: regenerate the console's types
cd ui && npm run build   # console (Next.js build)
cd ui && npm run lint    # console (eslint)
make ui-e2e              # console in a browser (Playwright), if you touched ui/
```

The `test-python`, `test-cli` and `build-ui` jobs in
[.github/workflows/ci.yml](.github/workflows/ci.yml) must pass on your PR.
For changes to the reconciler, builds or the chart, add the `e2e` label to
run the cluster end-to-end suite on minikube ([e2e/README.md](e2e/README.md)).

### pre-commit (optional but recommended)

[pre-commit](https://pre-commit.com/) runs ruff, mypy, eslint, and basic
hygiene checks (trailing whitespace, YAML/TOML syntax) before each commit:

```bash
uv pip install -p .venv/bin/python pre-commit
.venv/bin/pre-commit install
```

Run it on the whole tree at any time with `.venv/bin/pre-commit run --all-files`.

## Commit messages and PRs

- Write commit messages that explain *why*, not just *what* — see recent
  history (`git log`) for the expected tone.
- Reference the issue your PR addresses with `Fixes #123` or `Closes #123`
  in the PR description so it's linked and closed automatically on merge.
- Keep the PR description scoped to what a reviewer needs: what changed and
  why, plus how you tested it.
- Before merging, apply exactly one type label — `bug`, `enhancement`, or
  `documentation` — to the PR. Dependabot PRs are labeled `dependencies`
  automatically. Each release's changelog is generated from these labels
  (see [.github/release.yml](.github/release.yml)); an unlabeled PR still
  ships, it just lands under the release's catch-all "Other Changes"
  section instead of its own category.

## Releases

Maintainers cut releases with the checklist in
[docs/DEVELOPMENT.md](docs/DEVELOPMENT.md#releasing): a release PR that bumps
every version string and adds the release's upgrade-test fixtures, then the
Release workflow. Coding agents: see [AGENTS.md](AGENTS.md).

## Reporting bugs

Open a GitHub issue with steps to reproduce, what you expected, and what
happened instead. Include relevant logs (`kubectl logs`, browser console,
control-plane output) where applicable.

## License

By contributing, you agree that your contributions will be licensed under
the project's [GPL-3.0 license](LICENSE).
