# Linux build and reproduction environment matching the clang rows of
# .github/workflows/build.yml (Ubuntu 24.04 with apt.llvm.org clang-21).
# Build and use it through scripts/ci/container.sh.
FROM ubuntu:24.04

ARG LLVM_VERSION=21

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates wget gnupg software-properties-common \
        build-essential g++-14 cmake ninja-build git python3 gdb \
    && wget -qO- https://apt.llvm.org/llvm-snapshot.gpg.key \
        | gpg --dearmor -o /etc/apt/trusted.gpg.d/apt.llvm.org.gpg \
    && add-apt-repository -y \
        "deb http://apt.llvm.org/noble/ llvm-toolchain-noble-${LLVM_VERSION} main" \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
        clang-${LLVM_VERSION} llvm-${LLVM_VERSION} libclang-rt-${LLVM_VERSION}-dev \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /usr/local/bin/

ENV ASAN_SYMBOLIZER_PATH=/usr/bin/llvm-symbolizer-${LLVM_VERSION} \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/src/build/.venv \
    UV_CACHE_DIR=/src/build/.uv-cache \
    UV_PYTHON_INSTALL_DIR=/src/build/.uv-python

WORKDIR /src
