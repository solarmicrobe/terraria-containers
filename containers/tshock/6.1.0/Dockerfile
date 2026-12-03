FROM mcr.microsoft.com/dotnet/runtime:9.0-bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl unzip python3 \
    && rm -rf /var/lib/apt/lists/*
ARG TARGETARCH
RUN test "${TARGETARCH:-amd64}" = amd64
RUN mkdir /tmp/tshock /tshock && cd /tmp/tshock \
    && curl -fLsS --retry 3 'https://github.com/Pryaxis/TShock/releases/download/v6.1.0/TShock-6.1.0-for-Terraria-1.4.5.6-linux-x64-Release.zip' -o server.zip \
    && echo 'c4a63624e49422e46967c4cb6a72b698acb96dcc645e5b1daaa0f00e2cb98db9  server.zip' | sha256sum -c - \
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
      org.opencontainers.image.version="6.1.0-r2" \
      tshock.version="6.1.0" terraria.version="1.4.5.6"
VOLUME ["/config"]
EXPOSE 7777/tcp
STOPSIGNAL SIGTERM
WORKDIR /tshock
ENTRYPOINT ["./run-tshock.sh"]
