#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
export COPYFILE_DISABLE=1
sources=(./)
if [[ ${1:-} == --track-a ]]; then
    shift
    # GLS imports the assembler and golden model even for the pin-only bench.
    sources=(--exclude-from=.gitignore --relative ./src ./info.yaml ./librelane_plugin_sram_pdn.py
             ./odb_stripes.py ./test ./scripts ./tools/asm.py ./tools/golden.py)
fi
if [[ $# -gt 1 || ( $# == 1 && $1 != --dry-run ) ]]; then
    echo "Usage: $0 [--track-a] [--dry-run]" >&2
    exit 2
fi

# Keep the remote TT checkout, run directories and locally generated files separate.
exec rsync -ac --fsync --safe-links --itemize-changes --timeout=120 \
    -e 'ssh -o BatchMode=yes -o ConnectTimeout=12 -o ServerAliveInterval=15 -o ServerAliveCountMax=3' \
    --exclude=.git --exclude=.rail --exclude=private --exclude=artifacts \
    --exclude=/tt --exclude='.env*' --exclude='._*' --exclude=.DS_Store \
    --exclude=.pytest_cache --exclude=.venv --exclude=__pycache__ \
    --filter=':- .gitignore' "$@" \
    "${sources[@]}" dev172:work/competitions/wireforge-asic/repo/
