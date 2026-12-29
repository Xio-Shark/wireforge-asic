#!/usr/bin/env bash
set -euo pipefail

exec ssh -o BatchMode=yes -o ConnectTimeout=12 -o ServerAliveInterval=15 \
    -o ServerAliveCountMax=3 dev172 'timeout 120 bash -se' <<'REMOTE'
set -Euo pipefail
trap 'echo "dev172 check failed at line $LINENO: $BASH_COMMAND" >&2' ERR
root="$HOME/work/competitions/wireforge-asic"
cd "$root"
cad="$HOME/opt/oss-cad-suite/bin"
export PATH="$root/venv/bin:$cad:$PATH" XDG_CACHE_HOME="$root/cache"
"$cad/yosys" -V
"$cad/sby" --version
"$cad/z3" --version
printf 'Bitwuzla '
"$cad/bitwuzla" --version
"$cad/iverilog" -V | sed -n '1p'
"$cad/verilator" --version
release=$(cat "$cad/../VERSION")
[[ $release =~ ^[0-9]{8}$ ]]
echo "OSS CAD Suite $release"

test "$(git -C tt branch --show-current)" = main
git -C tt log -1 --format='tt-support-tools main %H'
venv/bin/python tt/tt_tool.py --help >/dev/null
version=$(venv/bin/python -m librelane --bare-version)
test "$version" = 3.1.0
docker version --format 'Docker client {{.Client.Version}}, server {{.Server.Version}}'
image="ghcr.io/librelane/librelane:$version"
docker image inspect "$image" --format 'LibreLane {{.Id}}'
docker run --rm -i --network none --pull=never --user "$(id -u):$(id -g)" \
    --mount "type=bind,src=$root/pdk,dst=/pdk,readonly" \
    "$image" python3 - "$version" <<'PY'
import sys
from pathlib import Path

import ciel
from librelane import __version__
from librelane.common import get_ciel_pdk_hash
from librelane.config import Config

if __version__ != sys.argv[1]:
    sys.exit(f"LibreLane version mismatch: {__version__} vs {sys.argv[1]}")
pdk = "ihp-sg13cmos5l"
revision = get_ciel_pdk_hash(pdk)
root = Path(ciel.Version(revision, ciel.resolve_pdk_family(pdk)).get_dir("/pdk"))
source = (root / pdk / "SOURCES").read_text().strip()
if source != f"IHP-Open-PDK {revision}":
    sys.exit(f"Unexpected {pdk} source: {source} (expected {revision})")
config = Config.interactive("wireforge_probe", pdk, PDK_ROOT=str(root))
print(f"LibreLane {__version__}, {pdk} {source}, {config['STD_CELL_LIBRARY']}")
sram = root / pdk / "libs.ref" / "sg13cmos5l_sram"
for width in (16, 32):
    macro = f"RM_IHPSG13_1P_512x{width}_c2_bm_bist"
    for view in ("lef", "gds"):
        path = sram / view / f"{macro}.{view}"
        if not path.is_file() or not path.stat().st_size:
            sys.exit(f"Missing or empty SRAM view: {path}")
    print(f"{macro} LEF/GDS OK")
PY
echo 'dev172 EDA checks passed'
REMOTE
