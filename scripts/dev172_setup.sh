#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"
ssh -o BatchMode=yes -o ConnectTimeout=12 -o ServerAliveInterval=15 \
    -o ServerAliveCountMax=3 dev172 'timeout 5400 bash -se' <<'REMOTE'
set -uo pipefail
root="$HOME/work/competitions/wireforge-asic"
mkdir -p "$root"/{repo,cache,smoke,pdk} "$HOME/opt"
cd "$root"
export XDG_CACHE_HOME="$root/cache" UV_CACHE_DIR="$root/cache/uv"
export PATH="$HOME/.local/bin:$PATH"
export UV_CONCURRENT_DOWNLOADS=2 UV_HTTP_TIMEOUT=90

if [[ ! -d tt ]]; then
    git clone --depth 1 --branch main https://github.com/TinyTapeout/tt-support-tools.git tt
fi
test "$(git -C tt branch --show-current)" = main
if [[ ! -L repo/tt ]]; then
    ln -sT ../tt repo/tt
fi
test repo/tt -ef tt
if [[ ! -x venv/bin/python ]]; then
    uv venv --no-python-downloads --python 3.11 venv
fi
version=3.1.0
uv pip install --python venv/bin/python -r tt/requirements.txt "librelane==$version"
uv pip check --python venv/bin/python

archive=oss-cad-suite-linux-x64-20261228.tgz
digest=a53bd7a7a214228a779a950a3f898351da4f3382627d38e610020d1ec5f5b4e1
if [[ ! -e "$HOME/opt/oss-cad-suite" ]]; then
    if [[ ! -f cache/$archive ]]; then
        part="cache/$archive.part"
        if [[ ! -f $part ]] || (( $(stat -c %s "$part") < 682768506 )); then
            curl -fLsS --retry 2 --connect-timeout 15 --max-time 1200 -C - \
                -o "$part" \
                "https://github.com/YosysHQ/oss-cad-suite-build/releases/download/2026-12-28/$archive"
        fi
        if ! echo "$digest  $part" | sha256sum -c -; then
            mv "$part" "$part.rejected.$(date +%s)"
            exit 1
        fi
        mv "$part" "cache/$archive"
    fi
    echo "$digest  cache/$archive" | sha256sum -c -
    stage=$(mktemp -d "$HOME/opt/.wireforge-stage.XXXXXXXX")
    tar -xzf "cache/$archive" -C "$stage"
    mv -T "$stage/oss-cad-suite" "$HOME/opt/oss-cad-suite"
    rmdir "$stage"
fi

# Match LibreLane's Ciel resolver, staging the whole PDK before publishing it.
TMPDIR="$root/cache" venv/bin/python - <<'PY'
from tempfile import mkdtemp

import ciel
from ciel.source import StaticWebDataSource
from librelane.common import get_ciel_pdk_hash

pdk = "ihp-sg13cmos5l"
revision = get_ciel_pdk_hash(pdk)
target = ciel.Version(revision, ciel.resolve_pdk_family(pdk)).get_dir("pdk")
if not target.exists():
    stage = mkdtemp(prefix="ciel-")
    release = ciel.fetch(stage, pdk, revision, include_libraries=["default"],
                         data_source=StaticWebDataSource("https://fossi-foundation.github.io/ciel-releases"))
    source = release.get_dir(stage)
    if (source / pdk / "SOURCES").read_text().strip() != f"IHP-Open-PDK {revision}":
        raise SystemExit("IHP release mismatch")
    target.parent.mkdir(parents=True, exist_ok=True)
    source.rename(target)
print(pdk, revision)
PY
docker pull --platform linux/amd64 "ghcr.io/librelane/librelane:$version"
REMOTE
exec ./dev172_check.sh
