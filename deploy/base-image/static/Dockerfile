# Shared base image for hosted static-site apps (SPEC §5.2).
# One shared image; apps layer their static/build output on top via COPY in
# the per-app generated Dockerfile.orbital (see orbital.k8s.scripts.DETECT_SH).
#
# BASE_IMAGE (the chart's baseImages.staticFrom, issue #395): any nginx image
# with nginx on PATH, /etc/nginx/mime.types and /usr/share/nginx/html. No RUN
# step, and no shell to start, so it may be a shell-less (distroless) one.
ARG BASE_IMAGE=nginx:1.30-alpine
FROM ${BASE_IMAGE}

COPY nginx.conf /etc/nginx/nginx.conf

# the app pods run as uid 1000 with HOME on an emptyDir (k8s/resources.py);
# nginx needs no passwd entry when it isn't started as root
USER 1000
ENV HOME=/home/appuser
EXPOSE 8501

# /tmp is the only writable path under readOnlyRootFilesystem (SPEC §5.3):
# nginx.conf puts its pid file and temporary directories directly in it, and
# nginx creates those directories itself. No entrypoint script (the official
# image's needs a shell and writes to /etc/nginx).
ENTRYPOINT []
CMD ["nginx", "-g", "daemon off;"]
