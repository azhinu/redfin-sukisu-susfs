# check=skip=FromPlatformFlagConstDisallowed
FROM --platform=linux/amd64 ubuntu:24.04@sha256:b3cc40b72b93588182b5410f723c7aaf142363311c2aa993d8a453ddcbb3ae15

ENV DEBIAN_FRONTEND=noninteractive
# Kernel compiler and build utilities come from pinned submodules staged under /stock.

RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates=20240203 && \
    rm -rf /var/lib/apt/lists/* && \
    printf 'APT::Snapshot "20260919T000000Z";\n' \
      > /etc/apt/apt.conf.d/50snapshot && \
    sed -i '/^Signed-By:/a Snapshot: yes' /etc/apt/sources.list.d/ubuntu.sources && \
    apt-get update && apt-get install -y --allow-downgrades --no-install-recommends \
    bc bison build-essential ca-certificates cpio flex git kmod \
    libelf-dev libssl-dev libncurses-dev lz4 python3 rsync unzip \
    file openssl=3.0.13-0ubuntu3.15 libssl3t64=3.0.13-0ubuntu3.15 \
    xz-utils zip curl && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /workspace
ENTRYPOINT ["/workspace/scripts/build-redfin-sukisu.sh"]
