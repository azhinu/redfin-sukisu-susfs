# compose.yml selects linux/amd64 for the AOSP host prebuilts.
FROM ubuntu:24.04@sha256:562111b88caa79c71391c0c4d3c2114a7d5c35915c20561fd893cb1e07929e6b

ENV DEBIAN_FRONTEND=noninteractive
# Kernel compiler and build utilities come from pinned submodules staged under /stock.

RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates=20240203 && \
    rm -rf /var/lib/apt/lists/* && \
    printf 'APT::Snapshot "20261129T000000Z";\n' \
      > /etc/apt/apt.conf.d/50snapshot && \
    sed -i '/^Signed-By:/a Snapshot: yes' /etc/apt/sources.list.d/ubuntu.sources && \
    apt-get update && apt-get install -y --allow-downgrades --no-install-recommends \
    bc bison build-essential ca-certificates cpio flex git kmod \
    libelf-dev libssl-dev libncurses-dev lz4 python3 rsync unzip \
    file openssl libssl3t64 \
    xz-utils zip curl && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /workspace
ENTRYPOINT ["/workspace/scripts/build-redfin-sukisu.sh"]
