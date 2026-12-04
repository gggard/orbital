# Shared base image for hosted Streamlit apps (SPEC §5.2).
# One image per supported Python version; apps layer their pip deps on top.
ARG PYTHON_VERSION=3.12
FROM python:${PYTHON_VERSION}-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    UV_NO_CACHE=1

# trusted CA certificates (the chart's trustedCA): a BuildKit secret, only
# when configured, and never stored in the image
RUN --mount=type=secret,id=orbital-ca,target=/run/orbital-ca.crt,mode=0444 \
    if [ -s /run/orbital-ca.crt ]; then export PIP_CERT=/run/orbital-ca.crt; fi \
    && pip install --only-binary :all: streamlit==1.60.0 uv==0.11.31 \
    && useradd -m -u 1000 -U appuser

ENV HOME=/home/appuser
