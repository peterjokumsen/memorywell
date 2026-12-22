# CI-only workspace container with the repository toolchains preinstalled.
# Project dependencies (pnpm, NuGet, Go modules) are restored from the checked
# out commit during CI and are intentionally not baked into this image.
FROM ubuntu:24.04

ARG DEBIAN_FRONTEND=noninteractive
ARG NODE_MAJOR=24
ARG PNPM_VERSION=12.21.0
ARG DOTNET_CHANNEL=10.0
ARG GO_VERSION=1.27.5
ARG PYTHON_VERSION=3.11
ARG BICEP_VERSION=0.48.1
ARG FUNCTIONS_VERSION=4.16.1
ARG PLAYWRIGHT_VERSION=1.66.1

ENV DOTNET_CLI_TELEMETRY_OPTOUT=1 \
    DOTNET_NOLOGO=1 \
    NUGET_XMLDOC_MODE=skip \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    PATH="/usr/local/go/bin:/usr/local/share/dotnet:/usr/local/bin:${PATH}"

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        git \
        jq \
        shellcheck \
        unzip \
        zip \
        xz-utils \
        libicu74 \
        libnss3 \
        libgbm1 \
        libasound2t64 \
        apt-transport-https \
        gnupg \
        lsb-release \
        software-properties-common \
        python3 \
        python3-pip \
    && rm -rf /var/lib/apt/lists/*

# Node 24 and pnpm/corepack.
RUN curl -fsSL "https://deb.nodesource.com/setup_${NODE_MAJOR}.x" | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/* \
    && corepack enable \
    && corepack install --global "pnpm@${PNPM_VERSION}" \
    && pnpm --version \
    && npm cache clean --force

# .NET 10 SDK via the official install script.
RUN curl -fsSL https://dot.net/v1/dotnet-install.sh -o /tmp/dotnet-install.sh \
    && bash /tmp/dotnet-install.sh --channel "${DOTNET_CHANNEL}" --install-dir /usr/local/share/dotnet \
    && ln -sf /usr/local/share/dotnet/dotnet /usr/local/bin/dotnet \
    && rm /tmp/dotnet-install.sh \
    && dotnet --info

# Go version matching tools/memwell-cli/go.mod.
RUN curl -fsSL "https://go.dev/dl/go${GO_VERSION}.linux-amd64.tar.gz" -o /tmp/go.tar.gz \
    && tar -C /usr/local -xzf /tmp/go.tar.gz \
    && rm /tmp/go.tar.gz \
    && go version

# Python 3.11 (Ubuntu 24.04 ships 3.12, so use the deadsnakes PPA for 3.11).
RUN add-apt-repository -y ppa:deadsnakes/ppa \
    && apt-get update \
    && apt-get install -y --no-install-recommends "python${PYTHON_VERSION}" "python${PYTHON_VERSION}-venv" \
    && ln -sf "/usr/bin/python${PYTHON_VERSION}" /usr/local/bin/python3.11 \
    && python3.11 --version \
    && rm -rf /var/lib/apt/lists/*

# Bicep CLI pinned to the version used by the repository workflows.
RUN curl -fsSL "https://github.com/Azure/bicep/releases/download/v${BICEP_VERSION}/bicep-linux-x64" -o /usr/local/bin/bicep \
    && chmod +x /usr/local/bin/bicep \
    && bicep --version

# Azure CLI.
RUN curl -fsSL https://aka.ms/InstallAzureCLIDeb | bash \
    && az version

# GitHub CLI from the official apt repository.
RUN mkdir -p -m 755 /etc/apt/keyrings \
    && curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg \
        -o /etc/apt/keyrings/githubcli-archive-keyring.gpg \
    && chmod go+r /etc/apt/keyrings/githubcli-archive-keyring.gpg \
    && echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" \
        > /etc/apt/sources.list.d/github-cli.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends gh \
    && rm -rf /var/lib/apt/lists/* \
    && gh --version

# Azure Functions Core Tools.
RUN npm install -g "azure-functions-core-tools@${FUNCTIONS_VERSION}" --ignore-scripts \
    && func --version \
    && npm cache clean --force

# Playwright Chromium and OS dependencies.
RUN npx --yes "playwright@${PLAYWRIGHT_VERSION}" install --with-deps chromium \
    && npm cache clean --force \
    && rm -rf /root/.npm/_cacache

WORKDIR /workspace
