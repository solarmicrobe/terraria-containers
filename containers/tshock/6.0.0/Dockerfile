FROM mcr.microsoft.com/dotnet/runtime:9.0-bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl unzip python3 \
    && rm -rf /var/lib/apt/lists/*
ARG TARGETARCH
RUN test "${TARGETARCH:-amd64}" = amd64
RUN mkdir /tmp/tshock /tshock && cd /tmp/tshock \
    && curl -fLsS --retry 3 'https://github.com/Pryaxis/TShock/releases/download/v6.0.0/TShock-6.0.0-for-Terraria-1.4.5.5-linux-x64-Release.zip' -o server.zip \
    && echo '79a56522c64e06439c8ad9dee8ef2a2bf6ddd0cbcc49a130dabe7a195dc82874  server.zip' | sha256sum -c - \
    && unzip -q server.zip \
    && find . -name '*.tar' -exec tar -xf '{}' \; \
    && server_dir="$(dirname "$(find . -type f -name TShock.Server -print -quit)")" \
    && test -f "$server_dir/TShock.Server" && cp -a --no-preserve=ownership "$server_dir"/. /tshock/ \
    && chmod +x /tshock/TShock.Server && rm -rf /tmp/tshock
COPY run-tshock.sh supervise.sh /tshock/
RUN chmod +x /tshock/run-tshock.sh /tshock/supervise.sh \
    && mkdir -p '/root/My Games/Terraria' /config/worlds \
    && echo '{}' > '/root/My Games/Terraria/favorites.json'
ARG VCS_REF
LABEL org.opencontainers.image.source="https://github.com/solarmicrobe/terraria-containers" \
      org.opencontainers.image.revision=$VCS_REF \
      org.opencontainers.image.version="6.0.0-r2" \
      tshock.version="6.0.0" terraria.version="1.4.5.5"
VOLUME ["/config"]
EXPOSE 7777/tcp
STOPSIGNAL SIGTERM
WORKDIR /tshock
ENTRYPOINT ["./run-tshock.sh"]
