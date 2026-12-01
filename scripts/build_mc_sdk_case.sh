#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 2 || $# -gt 3 ]]; then
    printf 'Usage: %s <installed-sdk-prefix> <case.c> [output-dir]\n' "$0" >&2
    exit 2
fi

repo_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
sdk_prefix="$(realpath -e -- "$1")"
case_source="$(realpath -e -- "$2")"
arm_dir="${MC_ARM_DIR:-/usr/local/bin/arm-gnu-toolchain-13.3.rel1-x86_64-arm-none-eabi}"
builder="${MC_SDK_FVP_IMAGE:-testcase-agent/mc-sdk-fvp:13.3.1}"

if [[ ! -f "$case_source" || "$case_source" != *.c ]]; then
    printf 'Expected a C source file: %s\n' "$case_source" >&2
    exit 2
fi

mkdir -p "$repo_dir/output"
if [[ $# -eq 3 ]]; then
    mkdir -- "$3"
    case_out="$(realpath -e -- "$3")"
else
    case_out="$(mktemp -d "$repo_dir/output/mc-sdk-case.XXXXXX")"
fi
cp -- "$case_source" "$case_out/case.c"
cp -- "$sdk_prefix/share/mc-embedded-runtime-sdk/mc-sdk-build-info.txt" \
    "$case_out/sdk-build-info.txt"
printf 'Output directory: %s\n' "$case_out"

docker run --rm --pull=never --network none \
    --user "$(id -u):$(id -g)" \
    -e HOME=/tmp \
    --mount "type=bind,source=$sdk_prefix,target=/sdk,readonly" \
    --mount "type=bind,source=$arm_dir,target=/opt/arm,readonly" \
    --mount "type=bind,source=$repo_dir/firmware/mc-sdk-fvp,target=/app,readonly" \
    --mount "type=bind,source=$case_out,target=/out" \
    "$builder" bash -euo pipefail -c '
        export PATH="/opt/arm/bin:$PATH"
        cmake -S /app -B /out/build \
            -DCMAKE_TOOLCHAIN_FILE=/sdk/share/mc-embedded-runtime-sdk/cmake/sse320-fvp-gcc.cmake \
            -DCMAKE_PREFIX_PATH=/sdk \
            -DMC_CASE_SOURCE=/out/case.c \
            -DCMAKE_BUILD_TYPE=Release
        cmake --build /out/build --parallel 4
    ' 2>&1 | tee "$case_out/build.log"

test -s "$case_out/build/testcase.axf"
test -s "$case_out/build/testcase.map"
cp -- "$case_out/build/testcase.axf" "$case_out/build/testcase.map" "$case_out/"
(
    cd "$case_out"
    sha256sum testcase.axf > firmware.sha256
)
printf 'AXF ready: %s/testcase.axf\n' "$case_out"