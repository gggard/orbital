# Notes for coding agents

Orbital is a self-hosted platform that builds and runs Streamlit apps and
static sites on Kubernetes. Humans start with README.md, CONTRIBUTING.md and
docs/DEVELOPMENT.md; this file is the short version, plus what earlier agents
learned the hard way. Keep it current when you change how things work.

## Where things are

| Path | What |
|---|---|
| `src/orbital/` | control plane: FastAPI API (`api/`), reconciler and Kubernetes objects (`k8s/`), models, migrations (`db.py`), backup/restore (`backup.py`), leader lock (`leader.py`) |
| `cli/` | the `orbital` CLI (`orbital-client` on PyPI), its own package and lockfile |
| `cli/src/orbital_cli/skills/orbital-platform/` | the agent skill for *using* Orbital, shipped in the CLI's wheel (`orbital skill install`; docs/AI-AGENTS.md) |
| `ui/` | the console (Next.js); its API types are generated from `ui/openapi.json` |
| `deploy/chart/orbital/` | the Helm chart |
| `e2e/` | end-to-end tests: local tier (real CLI, simulated cluster: `local_platform.py`) and cluster tier (minikube in CI) |
| `ui/e2e/` | browser tests of the console (Playwright), on the same simulated local platform |
| `ui/screenshots/` | the documentation screenshots (`make docs-screenshots`), on the local platform's demo mode (`e2e/demo_app.py`); the monitoring ones with Prometheus and Grafana (`e2e/monitoring_demo.py`); the landing page's demo film (`make docs-film`: `film.spec.ts` on `e2e/film_platform.py`, encoded by `film.sh`) |
| `tests/` | control-plane tests, including chart, upgrade, model-based and fuzz tests |
| `SPEC.md`, `docs/` | spec, admin/install/user/API/CLI docs, development guide |

## Running the checks

```bash
make install && make test          # control plane (pytest); make lint, make typecheck
make cli-install && make cli-test  # CLI; make cli-lint, make cli-typecheck
make e2e-local                     # real CLI binary vs. a real control plane
make ui-e2e                        # console in a browser (Playwright) vs. a real control plane
cd ui && npm run lint && npm test  # console lint and unit tests
```

- **PostgreSQL tests** run when `ORBITAL_TEST_POSTGRES_URL` points at a
  server (a fresh database per test); otherwise they're skipped. CI requires
  them. See docs/DEVELOPMENT.md, "PostgreSQL tests".
- **Chart tests** need `helm` and `kubeconform` on `PATH`; skipped without.
- **Cluster e2e** (minikube, both databases, plus an upgrade from the latest
  release) runs in CI on PRs with the `e2e` label: add it for changes to the
  reconciler, builds, the chart, the database or the API's write paths.
- After `uv sync`, re-run `make cli-install`: the sync removes the CLI from
  the shared virtualenv and `make e2e-local` then fails oddly.

## Conventions that tests enforce

Several documents are authoritative and checked by tests, so change them
together with the code:

- **SPEC.md §6 state diagram** is parsed by `tests/test_reconciler_model.py`:
  a new state transition must be added there.
- **API permission tables in docs/ADMIN.md** are generated from
  `src/orbital/access.py` (`make access-doc`).
- **`ui/openapi.json` and `ui/src/lib/api-schema.ts`** follow the API
  (`make api-types`).
- **Pod Security exceptions** for generated manifests and the chart are
  listed in `tests/test_manifest_policy.py` / `tests/test_chart.py` and the
  table in docs/ADMIN.md.
- **The `orbital-platform` agent skill** follows the CLI:
  `cli/tests/test_skill.py` checks that every `orbital ...` line in it
  names a real command and real options, and that its exit codes, app
  states and `orbital.toml` keys are the code's. `references/commands.md`
  is generated (`make skill-doc`). A change to a command, an exit code, an
  app state or `TYPE_KEYS` updates the skill in the same PR.
- **The MCP server's tools** (`orbital mcp`, `cli/src/orbital_cli/mcpserver.py`)
  are a contract like the exit codes: their names, descriptions, hints and
  arguments are snapshotted in `cli/tests/snapshots/mcp_tools.json`
  (regenerate with `ORBITAL_UPDATE_SNAPSHOTS=1` and review the diff), and
  the skill must name every tool (`test_skill.py`).
- **Release version strings** must all agree (`tests/test_versions.py`).
- **Snapshots** of the reconciler's lifecycle and the Kubernetes objects
  (`tests/snapshots/`): a change to what the reconciler writes or to a
  manifest fails them; regenerate with `ORBITAL_UPDATE_SNAPSHOTS=1` and
  review the diff.

And by habit:

- **App types** (`streamlit`, `python`, `static`): the fields that apply to
  some types only are listed once, in `schemas.TYPE_FIELDS` (the API) and
  `TYPE_KEYS` in `cli/src/orbital_cli/manifest.py` (`orbital.toml`); a new
  type-specific field goes in both. A python app's `start_command` becomes
  the image's CMD as a JSON array (`schemas.start_command_cmd`), never a
  shell string.
- **Schema changes need a migration** in `src/orbital/db.py`.
  A new enum value too: PostgreSQL stores enums as types
  (`_migrate_enum_values`).
  `tests/test_db_upgrade.py` restores a real backup of every past release on
  SQLite and PostgreSQL and compares the schema with a fresh install, so a
  forgotten migration fails there.
- **Routes take the database session as `db: DbSession`** (`orbital.db`),
  which commits before the response is sent. Don't use `Depends(get_db)`
  with FastAPI's default scope: the commit would run after the response, and
  a client's next request could miss its own write.
- **The reconciler is single-active.** With several control-plane replicas
  (PostgreSQL only), one holds a PostgreSQL advisory lock (`leader.py`).
  Keep side effects inside `Reconciler.tick()`/`step()`, where each app's
  step runs in its own savepoint.
- **Sessions that write say so.** Outside a route, use
  `session_scope(write=True)` for a transaction that writes: on SQLite it
  takes the write lock up front. Reads stay deferred so they never wait
  behind a reconciler step (docs/DEVELOPMENT.md, "Concurrency tests").
- **Pinned apps** (`App.pinned_commit`, set by a rollback or a deploy of a
  given commit): every path that would redeploy on its own (webhooks, the
  git poll, `orbital apply`) must leave a pinned app alone, and every build
  of it builds the pinned commit. Only a deploy without a commit, or a
  branch or repository change, unpins it.
- **An app's repository can change** (`repo_url` in PATCH, issue #384):
  each build records the URL it fetched (`Build.repo_url`), and only builds
  of the app's current repository are redeployable (`redeployable_builds`).
  Anything new that reads `App.repo_url` reads it live; don't copy it
  elsewhere without handling a change.
- **Deleting rows:** SQLite doesn't enforce foreign keys, but PostgreSQL
  does. Test delete paths on PostgreSQL too.
- **Git credentials never reach a URL, a command line or a log**
  (`gitcred.py`, issue #356): git gets them from files, through
  `GIT_ASKPASS` / `GIT_SSH_COMMAND`; anything that stores or shows git
  output (errors, build logs) goes through `gitcred.redact`; a build's
  credential Secret is mounted into the `fetch` init container only (the
  build pod has `fetch`, then `detect`, then BuildKit). Check a credential's
  host (`gitcred.check_repo`) before every use.
- **Repository inspection follows the build** (`POST /repos/inspect`,
  issue #400): `detection.py` restates the `detect` step's dependency rules
  (`k8s/scripts.py`) for the New app dialog, and
  `tests/test_detection.py` runs the real script to check they agree:
  change both together. It reads repositories with
  `gitutil.inspect_remote` (no checkout, no ambient git configuration);
  tests and the local platform fake git hosts (`tests/git_server.py`,
  `e2e/simulated_git.py`), never the network.
- **Outbound TLS trusts the admin's CAs** (`tls.py`, issue #386): an
  HTTPS call from the control plane passes
  `verify=tls.httpx_verify(settings.trusted_ca)`, a git command gets
  `tls.git_env(...)`, and a pod that downloads gets the bundle from the
  ConfigMap the reconciler writes into its namespace; build `RUN` steps take
  it as a BuildKit secret, never a file in the image.
- **PR labels:** give every PR exactly one of `bug`, `enhancement` or
  `documentation`, which sort it in the release notes (`.github/release.yml`).
  `e2e` is separate: it opts the PR into the cluster tests.

## Pitfalls seen before

- Hypothesis state machines must draw the same way on replay: pick by index
  in creation order, not from collections keyed by random ids.
- The build scripts (`k8s/scripts.py`) run under dash in CI and busybox in
  build pods. Print repository content with `printf '%s\n'`, not `echo`
  (dash's `echo` interprets backslashes), and `set -f` before splitting it
  into words. When a test compares their output, split it with
  `split("\n")`: `str.splitlines()` also splits on `\x1c`-`\x1e`, `\x85`...
- Workflow steps run under `bash -e`. A function or `&&` chain whose last
  command fails ends the step silently; use `if`, or add `|| true` where a
  failure is expected.
- **Leave no new SonarCloud issue open**, maintainability ones included:
  the quality gate passes with code smells, but the maintainer wants none.
  Before handing a PR over, list them (public API, no login:
  `curl -s "https://sonarcloud.io/api/issues/search?componentKeys=gggard_orbital&pullRequest=<n>&issueStatuses=OPEN,CONFIRMED&ps=100"`)
  and fix each one. Write new code to pass from the start: cognitive
  complexity at most 15 per function (split helpers and sub-components),
  no nested ternaries or nested template literals, `.at(-1)`, `startsWith`,
  optional chaining, no array index as a React key, a constant for a
  literal repeated 3 times.
- SonarCloud treats CLI arguments as untrusted ("agentic workflows" rules)
  and can lag behind new library parameters. Fix real findings; explain the
  others on the PR and let the maintainer decide. Don't silence them
  wholesale. A single, commented `# NOSONAR` is acceptable when you've shown
  it's a false positive. CodeQL has no such comment: document the case
  where the code is (docs and a comment) and have the maintainer dismiss the
  alert. Registry credentials (`registry_auth.sign`, HMAC-SHA256) are one:
  docs/ADMIN.md, "Registry access".
- Mutation testing (`mutmut`, weekly, docs/DEVELOPMENT.md) covers the
  security-critical modules, the app routes, the reconciler and the
  Kubernetes objects; all mutants are killed today. A surviving mutant needs a test that kills it,
  or `# pragma: no mutate` with a comment showing the change can't alter
  behaviour; don't silence survivors to raise the score.
- Cluster e2e failures can be slow and quiet. The PostgreSQL job stops at the
  first failure (`-x`); read the failing test's output and the "Diagnostics"
  step before re-running anything.

## Releasing

Follow docs/DEVELOPMENT.md, "Releasing". In short: one release PR with
every version string bumped, its `docs/CHANGELOG.md` entry (with an
**Upgrading** section when an upgrade needs more than `helm upgrade`) and
that release's upgrade fixtures on both databases, merged with the `e2e`
label green. Then run the Release workflow with the version (e.g. `0.5.0`,
no `v`: the workflow adds it), verify, and open a follow-up PR that sets
`UPGRADE_FROM` in `.github/workflows/e2e.yml` to the new release.
