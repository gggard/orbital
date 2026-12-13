# Troubleshooting

Start with `orbital status APP -o json`: `state`, `error`, and
`current_build_id`. Then follow the state.

## `build_failed`

Read the build's log: `orbital builds logs APP` (the latest build). Lines
are prefixed with the step: `[fetch]` (cloning), `[detect]` (reading the
repository), then the image build.

| In the log | Cause | Fix |
|---|---|---|
| `[detect] ERROR: main file '...' not found in repository` | `main_file` is wrong | set it to the script's path from the repository root |
| `[detect] ERROR: python app without a start command` | a python app needs `start_command` | add it (references/manifest.md) |
| `[detect] ERROR: ... Pipfile/conda environments are not supported` | unsupported dependency file | provide `requirements.txt`, `uv.lock` or `pyproject.toml` |
| `[detect] WARNING: no dependency file found` | no dependency file where the build looks | add one next to the main file or at the root; the app will fail at import otherwise |
| `[detect] ERROR: packages.txt: not allowed on this platform: ...` | a Debian package the admin didn't allow | remove it, or ask the admin; the log lists the allowed ones |
| `[detect] ERROR: build_command is set but no package.json found` | static build without npm | add `package.json`, or drop `build_command` to serve files as they are |
| `[detect] ERROR: output_dir '...' not found in repository` | static `output_dir` wrong, or not built | fix the path; it's relative to the root (after the build) |
| `[fetch] ERROR: commit ... not found in the repository` | `deploy --commit` with a commit not on the branch | use a full 40-character commit of that branch |
| an authentication or `Repository not found` error from git | private repository without a working credential | references/access.md |
| `pip`/`uv` resolution or install errors | a dependency that doesn't exist, conflicts, or needs a system library | fix the dependency file; a missing library goes in `packages.txt` |

Then fix the repository (commit and push, if the person agrees) or the
settings, and `orbital deploy APP --wait`. On a pinned app, ask first: a
plain deploy unpins it.

## `deploy_failed`

The image built but the app didn't come up. The `error` says how:

| `error` starts with | Cause | Next |
|---|---|---|
| `CrashLoopBackOff` | the app starts then exits | `orbital logs APP --tail 200`: a Python traceback, a missing module, a missing secret, a write to a read-only path |
| `ErrImagePull` / `ImagePullBackOff` | the image can't be pulled | redeploy (`orbital deploy APP --wait`); if it persists, it's the platform's: tell the person to contact the admin |

For a python app that never becomes ready (it keeps restarting, or `--wait`
times out while deploying):

- it must listen on `$PORT` and `0.0.0.0`; `127.0.0.1` or a fixed port
  never answers;
- `health_path` must answer 200, quickly: a 404 or a slow first page
  restarts the app (`orbital metrics APP` shows the restart count);
- the server it calls (`gunicorn`, `uvicorn`) must be in the dependencies.

Common runtime errors in `orbital logs`:

- `ModuleNotFoundError`: the package is missing from the dependency file
  (or the file isn't where the build looks: references/manifest.md).
- `Read-only file system`: only `/tmp`, `$HOME` and `$ORBITAL_DATA_DIR`
  (if the app has storage) are writable.
- `KeyError` on a secret: the app expects a secret that isn't set. Ask the
  person to provide it (references/access.md); don't invent one.
- The app restarts with no error in the log, and `orbital metrics APP`
  shows memory near the limit: it ran out of memory. It needs to use less
  (load less data, cache less); the limit is the platform's
  (`orbital platform`).

After a fix: `orbital deploy APP --wait` (code change) or
`orbital reboot APP --wait` (nothing to rebuild).

## Something worked before

`orbital builds list APP` shows the history: which commit each build was,
and which builds `rollback` can redeploy. To restore service first and
investigate after, propose `orbital rollback APP --wait` (the succeeded
build before the current one): it pins the app, so pushes no longer
redeploy it until `orbital deploy` unpins it. Say so.

## Other states

| State | Meaning | Next |
|---|---|---|
| `created`, `building`, `deploying` | in progress | `orbital wait APP` |
| `sleeping` | hibernated after being idle; it wakes on the next visit | `orbital wake APP --wait` |
| `running` but the page is broken | the app's own error | `orbital logs APP --tail 200` |
| `deleting` | being deleted | `orbital wait APP --for deleted` |

## Exit codes in a loop

```bash
orbital deploy sales --wait --timeout 10m
case $? in
  0) orbital status sales ;;                   # live
  5) orbital wait sales ;;                     # a build was already running
  7) orbital status sales ;;                   # still going: check again later
  8) orbital builds logs sales | tail -n 100 ;;   # failed: diagnose
esac
```
