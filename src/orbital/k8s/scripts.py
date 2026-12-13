"""Shell scripts run inside build Jobs (mounted via ConfigMap).

fetch.sh  - clones the repo at the requested branch/commit, fetching a
            pinned commit by id if needed (init container
            "fetch", alpine/git), with the app's git credential if it has one
detect.sh - branches on APP_TYPE: for streamlit and python apps, detects
            the Python dependency file and checks packages.txt against the
            admin's allowlist per SPEC §4.3 (a python app runs its own start
            command, issue #361); for static apps, optionally runs an npm
            build. Either way, generates a Dockerfile (init container
            "detect": it never sees the git credential). Its dependency
            rules are restated in orbital/detection.py for repository
            inspection: tests/test_detection.py checks they agree.
build.sh  - builds and pushes the image with rootless BuildKit (daemonless)
"""

FETCH_SH = r"""#!/bin/sh
set -eu
SRC_DIR="${SRC_DIR:-/workspace/src}"
# remote transports only, and `--` so the URL is never read as an option
# (see schemas.py, REPO_URL_RE)
export GIT_ALLOW_PROTOCOL="https:http:ssh" GIT_TERMINAL_PROMPT=0
# A private repository (orbital.gitcred): the build-scoped Secret mounted at
# $ORBITAL_GIT_CREDENTIAL_DIR, in this container only. Handed to git through
# GIT_ASKPASS (an HTTPS token) or GIT_SSH_COMMAND (a deploy key), never in
# the URL or on a command line; private copies live in a temporary directory
# of this container, removed when the script exits.
if [ -n "${ORBITAL_GIT_CREDENTIAL_DIR:-}" ]; then
  # private copies; the clone itself keeps the usual umask (file modes end
  # up in the image)
  SAVED_UMASK=$(umask)
  umask 077
  GIT_CREDENTIAL_TMP=$(mktemp -d)
  trap 'rm -rf "$GIT_CREDENTIAL_TMP"' EXIT
  export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=credential.helper GIT_CONFIG_VALUE_0=
  if [ -f "$ORBITAL_GIT_CREDENTIAL_DIR/ssh-privatekey" ]; then
    cp "$ORBITAL_GIT_CREDENTIAL_DIR/ssh-privatekey" "$GIT_CREDENTIAL_TMP/key"
    cp "$ORBITAL_GIT_CREDENTIAL_DIR/known_hosts" "$GIT_CREDENTIAL_TMP/known_hosts"
    export GIT_SSH_COMMAND="ssh -F /dev/null -i $GIT_CREDENTIAL_TMP/key \
-o IdentitiesOnly=yes -o IdentityAgent=none \
-o UserKnownHostsFile=$GIT_CREDENTIAL_TMP/known_hosts \
-o GlobalKnownHostsFile=/dev/null -o StrictHostKeyChecking=yes \
-o BatchMode=yes -o ConnectTimeout=20"
    echo "[fetch] using the app's SSH deploy key for $ORBITAL_GIT_HOST"
  else
    cp /scripts/git-askpass.sh "$GIT_CREDENTIAL_TMP/askpass"
    chmod 700 "$GIT_CREDENTIAL_TMP/askpass"
    export GIT_ASKPASS="$GIT_CREDENTIAL_TMP/askpass" ORBITAL_GIT_CREDENTIAL_DIR ORBITAL_GIT_HOST
    echo "[fetch] using the app's HTTPS token for $ORBITAL_GIT_HOST"
  fi
  umask "$SAVED_UMASK"
fi
echo "[fetch] cloning $REPO_URL (branch $BRANCH)"
git clone --depth 50 --branch "$BRANCH" -- "$REPO_URL" "$SRC_DIR"
cd "$SRC_DIR"
if [ -n "${COMMIT_SHA:-}" ]; then
  if git -c advice.detachedHead=false checkout -q "$COMMIT_SHA" 2>/dev/null; then
    echo "[fetch] checked out $COMMIT_SHA"
  elif [ -n "${COMMIT_PINNED:-}" ]; then
    # a given commit (a deploy of a commit, a pinned app): by id, wherever
    # it is in the repository. COMMIT_SHA is 40 hex digits (schemas.DeployIn)
    echo "[fetch] $COMMIT_SHA is not among the branch's last 50 commits; fetching it"
    if git fetch -q --depth 1 origin "$COMMIT_SHA" \
      && git -c advice.detachedHead=false checkout -q FETCH_HEAD; then
      echo "[fetch] checked out $COMMIT_SHA"
    else
      echo "[fetch] ERROR: commit $COMMIT_SHA not found in the repository"
      exit 1
    fi
  else
    echo "[fetch] WARNING: commit $COMMIT_SHA not in shallow clone; using branch head"
  fi
fi
echo "[fetch] at commit $(git rev-parse HEAD)"
# The commit's author (the name, never the email) and subject, as this
# container's termination message (issue #399): the control plane records
# them on the build, redacted and cut to one line (reconciler._read_commit).
# Repository content: printed with printf, never echo, and cut well below
# the 4 KiB Kubernetes keeps. Not worth failing the build over.
COMMIT_AUTHOR=$(git log -1 --format=%an 2>/dev/null) || COMMIT_AUTHOR=""
COMMIT_SUBJECT=$(git log -1 --format=%s 2>/dev/null) || COMMIT_SUBJECT=""
printf '%s\n%s\n' "$COMMIT_AUTHOR" "$COMMIT_SUBJECT" | head -c 2048 \
  > "${TERMINATION_LOG:-/dev/termination-log}" 2>/dev/null || true
"""

DETECT_SH = r"""#!/bin/sh
# Detects the app's Python dependency file (and packages.txt) and generates
# Dockerfile.orbital.
# Search order (SPEC 4.3): entrypoint directory first, then repository root.
# Priority: uv.lock (+pyproject.toml) > requirements.txt > pyproject.toml.
set -eu
SRC_DIR="${SRC_DIR:-/workspace/src}"
APP_TYPE="${APP_TYPE:-streamlit}"
cd "$SRC_DIR"

# Trusted CA certificates (issue #386): the RUN steps that download (npm,
# uv, apt) mount the platform's trust bundle - the public roots and the
# admin's CAs - as a BuildKit secret (BUILD_SH), so it never ends up in
# the image.
RUN_DL="RUN"
CA_MOUNT=""
if [ -n "${TRUSTED_CA:-}" ]; then
  CA_MOUNT="--mount=type=secret,id=orbital-ca,target=/run/orbital-ca.crt,mode=0444"
  RUN_DL="RUN $CA_MOUNT export SSL_CERT_FILE=/run/orbital-ca.crt NODE_EXTRA_CA_CERTS=/run/orbital-ca.crt &&"
fi

if [ "$APP_TYPE" = "static" ]; then
  BUILD_COMMAND="${BUILD_COMMAND:-}"
  OUTPUT_DIR="${OUTPUT_DIR:-.}"
  DF="$SRC_DIR/Dockerfile.orbital"

  if [ -n "$BUILD_COMMAND" ]; then
    if [ ! -f package.json ]; then
      echo "[detect] ERROR: build_command is set but no package.json found in repository root; only npm-based builds are supported"
      exit 1
    fi
    if [ -z "${NODE_IMAGE:-}" ]; then
      echo "[detect] ERROR: no Node.js image for the build stage (NODE_IMAGE)"
      exit 1
    fi
    echo "[detect] npm build: $BUILD_COMMAND (output: $OUTPUT_DIR, on $NODE_IMAGE)"
    # carry the manifest into the final image (outside the nginx webroot, so
    # it's never served) purely so the vulnerability scanner can see npm
    # dependency versions - the multi-stage build otherwise discards
    # node_modules/package-lock.json along with the rest of the build stage.
    LOCKFILE=""
    for f in package-lock.json yarn.lock pnpm-lock.yaml; do
      if [ -f "$f" ]; then LOCKFILE="$f"; break; fi
    done
    # BUILD_COMMAND is intentionally unsanitized (it's the app's own build
    # step), so it's written verbatim to a script file rather than spliced
    # into a Dockerfile RUN string, where a '"'/backslash/newline could
    # break out into arbitrary extra Dockerfile instructions.
    BUILD_SCRIPT=".orbital-build-command.sh"
    printf '%s\n' "$BUILD_COMMAND" > "$BUILD_SCRIPT"
    {
      echo "FROM $NODE_IMAGE AS build"
      echo "WORKDIR /src"
      echo "COPY . ."
      echo "$RUN_DL npm ci || npm install"
      echo "$RUN_DL sh $BUILD_SCRIPT"
      echo "FROM $BASE_IMAGE"
      echo "COPY --from=build --chown=1000:1000 /src/$OUTPUT_DIR /usr/share/nginx/html"
      echo "COPY --from=build /src/package.json /opt/app-manifest/package.json"
      if [ -n "$LOCKFILE" ]; then
        echo "COPY --from=build /src/$LOCKFILE /opt/app-manifest/$LOCKFILE"
      fi
    } > "$DF"
  else
    if [ ! -d "$OUTPUT_DIR" ]; then
      echo "[detect] ERROR: output_dir '$OUTPUT_DIR' not found in repository"
      exit 1
    fi
    echo "[detect] serving $OUTPUT_DIR as-is (no build step)"
    {
      echo "FROM $BASE_IMAGE"
      echo "COPY --chown=1000:1000 $OUTPUT_DIR /usr/share/nginx/html"
    } > "$DF"
  fi

  # The build context is the app's repo, so BuildKit would otherwise apply
  # the repo's own .dockerignore - written for the app's Dockerfile, not
  # ours - and could silently drop the very files copied above (issue
  # #296: output_dir "docs" excluded -> '"/docs": not found'). BuildKit's
  # dockerfile frontend prefers <Dockerfile>.dockerignore over the root
  # one, so an Orbital-owned, pattern-free ignore file next to
  # Dockerfile.orbital makes static builds independent of the repo's rules.
  # (Streamlit builds deliberately keep honouring .dockerignore: see
  # docs/USER.md.)
  if [ -f .dockerignore ]; then
    echo "[detect] note: the repository's .dockerignore does not apply to static builds"
  fi
  echo "# generated by Orbital: no exclusions for Dockerfile.orbital (overrides .dockerignore)" \
    > "$DF.dockerignore"

  echo "[detect] generated Dockerfile:"
  cat "$DF"
  exit 0
fi

if [ "$APP_TYPE" = "python" ]; then
  # A Python web app (issue #361): its start command, split and checked by
  # the control plane, arrives as the image's CMD - a JSON array on one line
  # (START_COMMAND_JSON). It runs from the repository root, where the
  # dependency file and packages.txt are looked for.
  START_COMMAND_JSON="${START_COMMAND_JSON:-}"
  case "$START_COMMAND_JSON" in
    "["*"]") ;;
    *) echo "[detect] ERROR: python app without a start command"; exit 1 ;;
  esac
  MAIN_DIR="."
else
  if [ ! -f "$MAIN_FILE" ]; then
    echo "[detect] ERROR: main file '$MAIN_FILE' not found in repository"
    exit 1
  fi
  MAIN_DIR=$(dirname -- "$MAIN_FILE")
fi

DEP_TYPE=""
DEP_DIR=""
for dir in "$MAIN_DIR" "."; do
  if [ -n "$DEP_TYPE" ]; then break; fi
  if [ -f "$dir/uv.lock" ] && [ -f "$dir/pyproject.toml" ]; then
    DEP_TYPE=uvlock DEP_DIR="$dir"
  elif [ -f "$dir/requirements.txt" ]; then
    DEP_TYPE=requirements DEP_DIR="$dir"
  elif [ -f "$dir/pyproject.toml" ]; then
    DEP_TYPE=pyproject DEP_DIR="$dir"
  fi
done

# System packages (SPEC 4.3, FR-3.3, issue #362): packages.txt, searched
# like the dependency file, is honoured when every package it lists is on
# the admin's allowlist (SYSTEM_PACKAGES_ALLOWED: space-separated names the
# control plane has checked). Anything else fails the build: the app would
# not work without it. Each name is checked against Debian's syntax here,
# before it reaches the Dockerfile or a shell.
PKG_FILE=""
for dir in "$MAIN_DIR" "."; do
  if [ -f "$dir/packages.txt" ]; then
    PKG_FILE="$dir/packages.txt"
    break
  fi
done
SYSTEM_PACKAGES=""
if [ -n "$PKG_FILE" ] && [ -z "${SYSTEM_PACKAGES_ALLOWED:-}" ]; then
  echo "[detect] WARNING: $PKG_FILE found - this platform allows no Linux (apt) packages; the file is ignored"
elif [ -n "$PKG_FILE" ]; then
  PKG_SIZE=$(wc -c < "$PKG_FILE")
  if [ $((PKG_SIZE)) -gt 65536 ]; then
    echo "[detect] ERROR: $PKG_FILE is larger than 64 KiB; it should list one Debian package per line"
    exit 1
  fi
  # names are separated by whitespace (normally one per line); '#' starts a
  # comment; Windows line endings are fine. No pathname expansion (set -f):
  # the words come from the repository.
  LOWER=abcdefghijklmnopqrstuvwxyz DIGITS=0123456789
  INVALID="" DENIED=""
  set -f
  for pkg in $(sed -e 's/#.*//' "$PKG_FILE" | tr '\r' ' '); do
    case "$pkg" in
      [$LOWER$DIGITS]?*) ;;
      *) INVALID="$INVALID $pkg"; continue ;;
    esac
    case "$pkg" in
      *[!$LOWER$DIGITS+.-]*) INVALID="$INVALID $pkg"; continue ;;
    esac
    case " $SYSTEM_PACKAGES_ALLOWED " in
      *" $pkg "*) SYSTEM_PACKAGES="$SYSTEM_PACKAGES $pkg" ;;
      *) DENIED="$DENIED $pkg" ;;
    esac
  done
  # sorted, once each: the install step (and its cached layer) depends on
  # the set of packages, not on how the file is written
  SYSTEM_PACKAGES=$(printf '%s\n' $SYSTEM_PACKAGES | LC_ALL=C sort -u | tr '\n' ' ')
  SYSTEM_PACKAGES="${SYSTEM_PACKAGES# }"
  SYSTEM_PACKAGES="${SYSTEM_PACKAGES% }"
  set +f
  if [ -n "$INVALID" ] || [ -n "$DENIED" ]; then
    # printf, not echo: some shells' echo interprets backslashes in the words
    if [ -n "$INVALID" ]; then
      printf '%s\n' "[detect] ERROR: $PKG_FILE: not Debian package names:$INVALID"
    fi
    if [ -n "$DENIED" ]; then
      printf '%s\n' "[detect] ERROR: $PKG_FILE: not allowed on this platform:$DENIED"
    fi
    echo "[detect] Allowed system packages: $SYSTEM_PACKAGES_ALLOWED"
    echo "[detect] Remove the others from $PKG_FILE, or ask your admin to allow them."
    exit 1
  fi
  if [ -z "$SYSTEM_PACKAGES" ]; then
    echo "[detect] $PKG_FILE lists no packages"
  fi
fi
for f in Pipfile environment.yml environment.yaml; do
  for dir in "$MAIN_DIR" "."; do
    if [ -f "$dir/$f" ]; then
      if [ -z "$DEP_TYPE" ]; then
        echo "[detect] ERROR: $dir/$f found but Pipfile/conda environments are not supported. Provide requirements.txt, uv.lock or pyproject.toml."
        exit 1
      fi
      echo "[detect] WARNING: $dir/$f found but ignored ($DEP_DIR dependency file takes precedence)"
    fi
  done
done

DF="$SRC_DIR/Dockerfile.orbital"
if [ -n "$SYSTEM_PACKAGES" ]; then
  # A stage of its own, before the dependency file and the code: its layer
  # depends on the base image and the set of packages only (FR-2.3). apt's
  # package lists and downloads go to cache mounts, never into the image.
  # The packages come from the base image's own Debian release (its apt
  # sources), optionally through the admin's proxy or mirror (validated by
  # the control plane: plain URLs). The image still runs as uid 1000 (USER
  # below).
  echo "[detect] installing system packages from $PKG_FILE: $SYSTEM_PACKAGES"
  APT_GET="apt-get"
  if [ -n "${APT_PROXY:-}" ]; then
    APT_GET="apt-get -o Acquire::http::Proxy=$APT_PROXY -o Acquire::https::Proxy=$APT_PROXY"
  fi
  if [ -n "$CA_MOUNT" ]; then
    APT_GET="$APT_GET -o Acquire::https::CAInfo=/run/orbital-ca.crt"
  fi
  {
    echo "FROM $BASE_IMAGE AS system-packages"
    printf '%s\n' "RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \\"
    printf '%s\n' "    --mount=type=cache,target=/var/lib/apt/lists,sharing=locked \\"
    if [ -n "$CA_MOUNT" ]; then
      printf '%s\n' "    $CA_MOUNT \\"
    fi
    if [ -n "${APT_MIRROR:-}" ]; then
      printf '%s\n' "    find /etc/apt \\( -name '*.list' -o -name '*.sources' \\) -type f \\"
      printf '%s\n' "      -exec sed -i -E 's#https?://deb\\.debian\\.org#$APT_MIRROR#g' {} + && \\"
    fi
    printf '%s\n' "    $APT_GET update && \\"
    printf '%s\n' "    DEBIAN_FRONTEND=noninteractive $APT_GET install -y --no-install-recommends $SYSTEM_PACKAGES"
    echo "FROM system-packages"
  } > "$DF"
else
  echo "FROM $BASE_IMAGE" > "$DF"
fi
echo "WORKDIR /app" >> "$DF"

case "$DEP_TYPE" in
  uvlock)
    echo "[detect] using $DEP_DIR/uv.lock"
    {
      echo "COPY $DEP_DIR/pyproject.toml $DEP_DIR/uv.lock /tmp/deps/"
      echo "$RUN_DL cd /tmp/deps && uv export --frozen --no-dev --no-emit-project -o req.txt && uv pip install --system -r req.txt"
    } >> "$DF"
    ;;
  requirements)
    echo "[detect] using $DEP_DIR/requirements.txt"
    {
      echo "COPY $DEP_DIR/requirements.txt /tmp/deps/requirements.txt"
      echo "$RUN_DL uv pip install --system -r /tmp/deps/requirements.txt"
    } >> "$DF"
    ;;
  pyproject)
    echo "[detect] using $DEP_DIR/pyproject.toml"
    {
      echo "COPY $DEP_DIR/pyproject.toml /tmp/deps/pyproject.toml"
      echo "$RUN_DL cd /tmp/deps && uv pip compile pyproject.toml -o req.txt && uv pip install --system -r req.txt"
    } >> "$DF"
    ;;
  *)
    echo "[detect] WARNING: no dependency file found; deploying with base image packages only"
    ;;
esac

{
  echo "COPY --chown=1000:1000 . /app"
  echo "USER 1000"
  echo "ENV HOME=/home/appuser"
  echo "EXPOSE 8501"
  if [ "$APP_TYPE" = "python" ]; then
    printf '%s\n' "CMD $START_COMMAND_JSON"
  else
    printf 'CMD ["streamlit", "run", "%s", "--server.address=0.0.0.0", "--server.port=8501", "--server.headless=true", "--client.showErrorDetails=false", "--server.enableXsrfProtection=true", "--browser.gatherUsageStats=false"]\n' "$MAIN_FILE"
  fi
} >> "$DF"
if [ "$APP_TYPE" = "python" ]; then
  printf '%s\n' "[detect] start command: $START_COMMAND_JSON"
fi

echo "[detect] generated Dockerfile:"
cat "$DF"
"""

BUILD_SH = r"""#!/bin/sh
set -eu
SRC_DIR="${SRC_DIR:-/workspace/src}"
METADATA="$(dirname "$SRC_DIR")/build-metadata.json"
if [ -n "${REGISTRY_AUTH:-}" ]; then
  # this build's own registry credential (orbital.registry_auth), for buildctl
  export DOCKER_CONFIG="$(dirname "$SRC_DIR")/.docker"
  mkdir -p "$DOCKER_CONFIG"
  printf '{"auths":{"%s":{"auth":"%s"}}}' "${IMAGE%%/*}" "$REGISTRY_AUTH" > "$DOCKER_CONFIG/config.json"
fi
set --
if [ -n "${TRUSTED_CA_FILE:-}" ]; then
  # the trust bundle (trusted CA certificates, issue #386) for the
  # Dockerfile's RUN steps: a secret, mounted while a step runs, never stored
  # in the image or its cache key
  set -- --secret "id=orbital-ca,src=$TRUSTED_CA_FILE"
fi
echo "[build] building and pushing $IMAGE"
buildctl-daemonless.sh build "$@" \
  --frontend dockerfile.v0 \
  --local context="$SRC_DIR" \
  --local dockerfile="$SRC_DIR" \
  --opt filename=Dockerfile.orbital \
  --metadata-file "$METADATA" \
  --output type=image,name="$IMAGE",push=true,registry.insecure=${REGISTRY_INSECURE:-true}
# The digest just pushed, as this container's termination message: the
# control plane deploys the image by digest (k8s/digests.py).
DIGEST=$(grep -o '"containerimage.digest": *"sha256:[0-9a-f]*"' "$METADATA" \
  | grep -o 'sha256:[0-9a-f]*' || true)
if [ -z "$DIGEST" ]; then
  echo "[build] ERROR: BuildKit reported no image digest"
  exit 1
fi
printf '%s' "$DIGEST" > /dev/termination-log
echo "[build] pushed $IMAGE ($DIGEST)"
"""


def buildkitd_toml(registry_host: str, ca_cert_path: str | None = None) -> str:
    """buildkitd config for reaching the in-cluster registry.

    Plain HTTP by default (dev/minikube quick-start, matches
    Settings.registry_tls_enabled=False). When ca_cert_path is given (TLS
    mode - see docs/ADMIN.md#registry-tls), emit a `ca=` cert-file entry
    instead of disabling transport security outright.
    """
    if ca_cert_path:
        return f'[registry."{registry_host}"]\n  ca=["{ca_cert_path}"]\n'
    return f'[registry."{registry_host}"]\n  http = true\n'
