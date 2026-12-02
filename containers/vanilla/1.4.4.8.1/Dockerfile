FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl unzip python3 \
    && rm -rf /var/lib/apt/lists/*
ARG TARGETARCH
RUN test "${TARGETARCH:-amd64}" = amd64
RUN mkdir /tmp/terraria && cd /tmp/terraria \
    && curl -fLsS --retry 3 'https://www.terraria.org/api/download/pc-dedicated-server/terraria-server-14481.zip' -o server.zip \
    && echo 'e2633dfa21361c99f3a16e26bdeb77b32d269e043ad9dc61c5ad5e0c9c41181a  server.zip' | sha256sum -c - \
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
      org.opencontainers.image.version="1.4.4.8.1-r2" \
      terraria.version="1.4.4.8.1"
VOLUME ["/config"]
EXPOSE 7777/tcp
STOPSIGNAL SIGTERM
WORKDIR /vanilla
ENTRYPOINT ["./run-vanilla.sh"]
