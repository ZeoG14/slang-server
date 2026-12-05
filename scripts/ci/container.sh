#!/usr/bin/env bash
#
# Builds, tests and reproduces issues inside the Linux container defined by
# scripts/ci/Dockerfile, which matches the clang rows of the CI build matrix.
#
# Usage: scripts/ci/container.sh <command> [args...]
#   image                       Build the container image.
#   build <preset> [targets]    Configure and build a CMake preset.
#   unit <preset> [catch args]  Run server_unittests from that preset.
#   pytest <preset> [args]      Run tests/system against that preset's binary.
#   run <command...>            Run any command in the container.
#   shell                       Open an interactive shell.
#
# Build trees live in a Docker volume mounted at /src/build so builds stay fast
# on hosts where the source is a slow bind mount (Windows, macOS).

set -euo pipefail

readonly IMAGE="slang-server-ci:clang21"
readonly BUILD_VOLUME="slang-server-build"
readonly REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

#######################################
# Prints the repo path in the form the Docker CLI accepts on this host.
# Outputs:
#   The host path of the repository.
#######################################
host_repo_path() {
  cygpath -w "${REPO_ROOT}" 2>/dev/null || echo "${REPO_ROOT}"
}

#######################################
# Runs a command inside the container with the repo and build volume mounted.
# Arguments:
#   Command and its arguments.
#######################################
in_container() {
  local tty=()
  [[ -t 0 && -t 1 ]] && tty=(-it)
  MSYS_NO_PATHCONV=1 docker run --rm "${tty[@]}" \
    --cap-add SYS_PTRACE --security-opt seccomp=unconfined \
    -v "$(host_repo_path):/src" \
    -v "${BUILD_VOLUME}:/src/build" \
    -e ASAN_OPTIONS -e UBSAN_OPTIONS -e LSAN_OPTIONS \
    "${IMAGE}" "$@"
}

#######################################
# Configures and builds a preset.
# Arguments:
#   Preset name, then optional build targets.
#######################################
build_preset() {
  local preset="$1"
  shift
  local targets=()
  [[ $# -gt 0 ]] && targets=(--target "$@")
  in_container bash -c 'cmake --preset "$1" -DSLANG_CLANG_TIDY= -G Ninja \
    && cmake --build "build/$1" -j"$(nproc)" "${@:2}"' _ "${preset}" "${targets[@]}"
}

main() {
  local command="${1:-}"
  shift || true
  case "${command}" in
    image) MSYS_NO_PATHCONV=1 docker build -t "${IMAGE}" "$(host_repo_path)/scripts/ci" ;;
    build) build_preset "$@" ;;
    unit) in_container "build/$1/bin/server_unittests" "${@:2}" ;;
    pytest) in_container bash -c 'uv sync --quiet && uv run pytest tests/system \
      --binary "build/$1/bin/slang-server" "${@:2}"' _ "$@" ;;
    run) in_container "$@" ;;
    shell) in_container bash ;;
    *) sed -n '2,15p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 2 ;;
  esac
}

main "$@"
