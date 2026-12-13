# Shared base image for hosted Streamlit apps (SPEC §5.2).
# One image per supported Python version; apps layer their pip deps on top.
#
# BASE_IMAGE (the chart's baseImages.pythonFrom, issue #395): an image with
# that Python as `python`, pip, and a POSIX shell; Debian-based (apt-get) for
# the apps' packages.txt (docs/ADMIN.md, "Choosing the upstream images").
ARG PYTHON_VERSION=3.12
ARG BASE_IMAGE=python:${PYTHON_VERSION}-slim-bookworm
FROM ${BASE_IMAGE}

# the app's build installs its dependencies (and packages.txt) as root, then
# switches to uid 1000: some hardened images default to a non-root user
USER 0

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    UV_NO_CACHE=1

# trusted CA certificates (the chart's trustedCA): a BuildKit secret, only
# when configured, and never stored in the image
RUN --mount=type=secret,id=orbital-ca,target=/run/orbital-ca.crt,mode=0444 \
    if [ -s /run/orbital-ca.crt ]; then export PIP_CERT=/run/orbital-ca.crt; fi \
    && python -m pip install --only-binary :all: streamlit==1.60.0 uv==0.11.31 \
    && if ! grep -q '^[^:]*:[^:]*:1000:' /etc/passwd; then \
         if command -v useradd >/dev/null; then useradd -m -u 1000 -U appuser; \
         else adduser -D -u 1000 appuser; fi; \
       fi

ENV HOME=/home/appuser
