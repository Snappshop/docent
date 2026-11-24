# Docent's agent image: Hermes Agent with this repo's config baked in. Pinned upstream version: bump deliberately
# (also charts/docent/Chart.yaml appVersion). Override HERMES_IMAGE to build from a mirror.
ARG HERMES_IMAGE=docker.io/nousresearch/hermes-agent:v2026.9.24
FROM ${HERMES_IMAGE}

# Explicit modes, independent of the builder (works with the legacy one: no COPY --chmod) and of the
# checkout umask: root-owned, readable by the hermes user, writable by nobody else.
USER root
COPY agent/config.yaml agent/SOUL.md agent/jobs.sh /etc/hermes/
COPY agent/plugins/ /etc/hermes/plugins/
COPY agent/entrypoint.sh /usr/local/bin/docent-entrypoint
RUN chown -R root:root /etc/hermes /usr/local/bin/docent-entrypoint \
    && find /etc/hermes -type d -exec chmod 0755 {} + \
    && find /etc/hermes -type f -exec chmod 0644 {} + \
    && chmod 0755 /usr/local/bin/docent-entrypoint

# Run the gateway directly as the image's hermes user (no s6 /init, no root); the pod shares its
# process namespace so the pause container reaps orphaned children.
ENV HOME=/opt/data \
    HERMES_GATEWAY_NO_SUPERVISE=1
USER 10000:10000
WORKDIR /opt/data
ENTRYPOINT ["/usr/local/bin/docent-entrypoint"]
CMD []
