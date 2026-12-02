FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl unzip python3 \
    && rm -rf /var/lib/apt/lists/*
ARG TARGETARCH
RUN test "${TARGETARCH:-amd64}" = amd64
RUN mkdir /tmp/terraria && cd /tmp/terraria \
    && curl -fLsS --retry 3 'https://www.terraria.org/api/download/pc-dedicated-server/terraria-server-1456.zip' -o server.zip \
    && echo 'd75c455ac217fd3434448c8f8251c1347f0875a85c438589dc71b557777e9155  server.zip' | sha256sum -c - \
    && unzip -q server.zip && mv */Linux /vanilla \
    && cp */Windows/serverconfig.txt /vanilla/serverconfig-default.txt \
    && chmod +x /vanilla/TerrariaServer* && rm -rf /tmp/terraria

# Fail the build if a bundled networking library cannot load its dependencies.
RUN if [ -f /vanilla/lib64/libGNS_Wrapper.so ]; then \
      ldd /vanilla/lib64/libGNS_Wrapper.so > /tmp/native-dependencies \
      && cat /tmp/native-dependencies \
      && ! grep -q 'not found' /tmp/native-dependencies; \
    fi
COPY run-vanilla.sh supervise.sh /vanilla/
RUN chmod +x /vanilla/run-vanilla.sh /vanilla/supervise.sh \
    && mkdir -p '/root/My Games/Terraria' /config/worlds \
    && echo '{}' > '/root/My Games/Terraria/favorites.json'
ARG VCS_REF
LABEL org.opencontainers.image.source="https://github.com/solarmicrobe/terraria-containers" \
      org.opencontainers.image.revision=$VCS_REF \
      org.opencontainers.image.version="1.4.5.6-r2" \
      terraria.version="1.4.5.6"
VOLUME ["/config"]
EXPOSE 7777/tcp
STOPSIGNAL SIGTERM
WORKDIR /vanilla
ENTRYPOINT ["./run-vanilla.sh"]
