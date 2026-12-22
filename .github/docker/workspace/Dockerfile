# CI-only workspace container with the repository toolchains preinstalled.
# Project dependencies (pnpm, NuGet, Go modules) are restored from the checked
# out commit during CI and are intentionally not baked into this image.
FROM mcr.microsoft.com/dotnet/sdk:10.0 AS dotnet-sdk
FROM golang:1.27.5 AS go-toolchain

FROM ubuntu:24.04

ARG DEBIAN_FRONTEND=noninteractive
ARG NODE_MAJOR=24
ARG PNPM_VERSION=12.21.0
ARG PYTHON_VERSION=3.11
ARG BICEP_VERSION=0.48.1
ARG FUNCTIONS_VERSION=4.16.1

ENV DOTNET_CLI_TELEMETRY_OPTOUT=1 \
    DOTNET_NOLOGO=1 \
    DOTNET_ROOT=/usr/local/share/dotnet \
    NUGET_XMLDOC_MODE=skip \
    HOME=/home/runner \
    PATH="/usr/local/go/bin:/usr/local/share/dotnet:/usr/local/bin:${PATH}"

ADD https://deb.nodesource.com/gpgkey/nodesource-repo.gpg.key /tmp/nodesource.asc
ADD https://packages.microsoft.com/keys/microsoft.asc /tmp/microsoft.asc
ADD https://cli.github.com/packages/githubcli-archive-keyring.gpg /tmp/githubcli.gpg
ADD --chmod=755 https://github.com/Azure/bicep/releases/download/v0.48.1/bicep-linux-x64 /usr/local/bin/bicep

COPY --from=dotnet-sdk /usr/share/dotnet /usr/local/share/dotnet
COPY --from=go-toolchain /usr/local/go /usr/local/go

# Keep lifecycle scripts disabled for npm install, then run pnpm's pinned
# installer explicitly so the shebang-less placeholder is replaced by the
# native executable that Python subprocesses can exec directly.
# Azure Functions Core Tools is trimmed to .NET isolated assets after the
# func --version check extracts its payload (unused in-process hosts and
# non-.NET language workers are over 1 GB). Chromium OS dependencies are baked
# in so browser-test jobs can install Playwright browsers at runtime.
RUN set -eux \
    && mkdir -p /etc/apt/keyrings /usr/local/bin /workspace \
    && apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates gnupg \
    && gpg --dearmor -o /etc/apt/keyrings/nodesource.gpg /tmp/nodesource.asc \
    && gpg --dearmor -o /etc/apt/keyrings/microsoft.gpg /tmp/microsoft.asc \
    && install -m 0644 /tmp/githubcli.gpg /etc/apt/keyrings/githubcli.gpg \
    && echo "deb [signed-by=/etc/apt/keyrings/nodesource.gpg] https://deb.nodesource.com/node_${NODE_MAJOR}.x nodistro main" > /etc/apt/sources.list.d/nodesource.list \
    && echo "deb [arch=amd64 signed-by=/etc/apt/keyrings/microsoft.gpg] https://packages.microsoft.com/repos/azure-cli/ noble main" > /etc/apt/sources.list.d/azure-cli.list \
    && echo "deb [arch=amd64 signed-by=/etc/apt/keyrings/githubcli.gpg] https://cli.github.com/packages stable main" > /etc/apt/sources.list.d/github-cli.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
        apt-transport-https \
        azure-cli \
        ca-certificates \
        curl \
        fonts-freefont-ttf \
        fonts-ipafont-gothic \
        fonts-liberation \
        fonts-noto-color-emoji \
        fonts-tlwg-loma-otf \
        fonts-unifont \
        fonts-wqy-zenhei \
        gh \
        git \
        gnupg \
        jq \
        libasound2t64 \
        libatk-bridge2.0-0t64 \
        libatk1.0-0t64 \
        libatspi2.0-0t64 \
        libcairo2 \
        libcups2t64 \
        libdbus-1-3 \
        libdrm2 \
        libfontconfig1 \
        libfreetype6 \
        libgbm1 \
        libglib2.0-0t64 \
        libicu74 \
        libnspr4 \
        libnss3 \
        libpango-1.0-0 \
        libx11-6 \
        libxcb1 \
        libxcomposite1 \
        libxdamage1 \
        libxext6 \
        libxfixes3 \
        libxkbcommon0 \
        libxrandr2 \
        lsb-release \
        nodejs \
        python3 \
        python3-pip \
        shellcheck \
        software-properties-common \
        unzip \
        xfonts-cyrillic \
        xfonts-scalable \
        xvfb \
        xz-utils \
        zip \
    && add-apt-repository -y ppa:deadsnakes/ppa \
    && apt-get update \
    && apt-get install -y --no-install-recommends "python${PYTHON_VERSION}" "python${PYTHON_VERSION}-venv" \
    && ln -sf "/usr/bin/python${PYTHON_VERSION}" /usr/local/bin/python3.11 \
    && ln -sf /usr/local/share/dotnet/dotnet /usr/local/bin/dotnet \
    && corepack enable \
    && rm -f /usr/bin/pnpm /usr/bin/pnpx \
    && npm install -g "pnpm@${PNPM_VERSION}" --ignore-scripts \
    && node /usr/lib/node_modules/pnpm/install.js \
    && npm install -g "azure-functions-core-tools@${FUNCTIONS_VERSION}" --ignore-scripts \
    && rm -rf \
        /usr/local/go/api \
        /usr/local/go/doc \
        /usr/local/go/misc \
        /usr/local/go/test \
        /usr/local/share/dotnet/templates \
    && mkdir -p /home/runner \
    && npm cache clean --force \
    && rm -rf /var/lib/apt/lists/* /tmp/* /root/.npm/_cacache \
    && node --version \
    && pnpm --version \
    && corepack --version \
    && dotnet --version \
    && go version \
    && python3.11 --version \
    && func --version \
    && rm -rf \
        /usr/lib/node_modules/azure-functions-core-tools/bin/in-proc6 \
        /usr/lib/node_modules/azure-functions-core-tools/bin/in-proc8 \
        /usr/lib/node_modules/azure-functions-core-tools/bin/workers/java \
        /usr/lib/node_modules/azure-functions-core-tools/bin/workers/node \
        /usr/lib/node_modules/azure-functions-core-tools/bin/workers/powershell \
        /usr/lib/node_modules/azure-functions-core-tools/bin/workers/python \
    && az version \
    && gh --version \
    && shellcheck --version \
    && git --version \
    && curl --version \
    && jq --version \
    && useradd --create-home --uid 1001 --shell /bin/bash runner \
    && chown -R runner:runner /workspace /home/runner

USER runner
WORKDIR /workspace
