FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl unzip python3 \
    && rm -rf /var/lib/apt/lists/*
ARG TARGETARCH
RUN test "${TARGETARCH:-amd64}" = amd64
RUN mkdir /tmp/terraria && cd /tmp/terraria \
    && curl -fLsS --retry 3 'https://www.terraria.org/api/download/pc-dedicated-server/terraria-server-146.zip' -o server.zip \
    && echo '465e475cf1c6410276f77fa0427898dbdf1063c37557c14a881712b16163f01c  server.zip' | sha256sum -c - \
    && unzip -q server.zip && mv */Linux /vanilla \
    && cp */Windows/serverconfig.txt /vanilla/serverconfig-default.txt \
    && chmod +x /vanilla/TerrariaServer* && rm -rf /tmp/terraria
RUN mkdir /tmp/native-libraries && cd /tmp/native-libraries \
    && curl -fLsS --retry 3 https://www.terraria.org/api/download/pc-dedicated-server/terraria-server-1461.zip -o libraries.zip \
    && echo '0fb586dfbf2bcee448612c90768648d89532eed6ab345aadbbb0829f9d447476  libraries.zip' | sha256sum -c - \
    && unzip -j libraries.zip 1461/Linux/lib64/libssl.so.1.1 1461/Linux/lib64/libcrypto.so.1.1 -d /vanilla/lib64 \
    && rm -rf /tmp/native-libraries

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
      org.opencontainers.image.version="1.4.6-r2" \
      terraria.version="1.4.6"
VOLUME ["/config"]
EXPOSE 7777/tcp
STOPSIGNAL SIGTERM
WORKDIR /vanilla
ENTRYPOINT ["./run-vanilla.sh"]
