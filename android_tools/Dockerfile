ARG BUILD_FROM
FROM ${BUILD_FROM}

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
    adb \
    fastboot \
    openssh-server \
    sudo \
    curl \
    wget \
    unzip \
    usbutils \
    ca-certificates \
    python3 \
    python3-aiohttp \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /var/run/sshd /opt/webui/vendor \
    && curl -fsSL "https://cdn.jsdelivr.net/npm/@xterm/xterm@5.5.0/css/xterm.css" -o /opt/webui/vendor/xterm.css \
    && curl -fsSL "https://cdn.jsdelivr.net/npm/@xterm/xterm@5.5.0/lib/xterm.js" -o /opt/webui/vendor/xterm.js \
    && curl -fsSL "https://cdn.jsdelivr.net/npm/@xterm/addon-fit@0.10.0/lib/addon-fit.js" -o /opt/webui/vendor/xterm-addon-fit.js

COPY rootfs/ /

RUN chmod a+x /run.sh /usr/local/bin/adb /usr/local/bin/fastboot

EXPOSE 2222 8099

CMD ["/run.sh"]
