#!/usr/bin/env bash
# Copy only declared local inputs including uncommitted V2 work.
set -euo pipefail
cd "$(dirname "$0")/.."
tag=m5_v2
if [[ $# == 2 && $1 == --tag && $2 =~ ^[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}$ ]]; then
    tag=$2
elif [[ $# != 0 ]]; then
    echo "Usage: $0 [--tag m5_v2]" >&2
    exit 2
fi
remote() {
    timeout 15000 ssh -o BatchMode=yes -o ConnectTimeout=12 -o ServerAliveInterval=15 \
        -o ServerAliveCountMax=3 dev172 "$@"
}
base=m2
if [[ $tag == m1 ]]; then base=m1; fi
dir=$(remote "cd ~/work/competitions/wireforge-asic && mktemp -d $base/$tag-XXXXXXXX")
[[ $dir =~ ^$base/$tag-[[:alnum:]]{8}$ ]]
echo "dev172:~/work/competitions/wireforge-asic/$dir"
COPYFILE_DISABLE=1 tar --format=ustar -cf - info.yaml librelane_plugin_sram_pdn.py odb_stripes.py \
    src/{*.v,config.json,pdn_cfg.tcl} tools/*.py test/{Makefile,tb.v,test.py,sram_model/*.v} \
    scripts/{check_m1.py,sram_psm.py,dev172_harden.sh,check_signoff.py,signoff_sta.tcl} |
    remote "cd ~/work/competitions/wireforge-asic/$dir && tar --no-same-owner -xf -"
remote "cd ~/work/competitions/wireforge-asic/$dir && timeout 4h bash -se -- $tag" <<'REMOTE'
set -Euo pipefail
tag=$1
trap 'echo "$tag failed at line $LINENO in $PWD" >&2' ERR
root="$HOME/work/competitions/wireforge-asic"
export PATH="$root/venv/bin:$HOME/opt/oss-cad-suite/bin:$PATH"
export PYTHONDONTWRITEBYTECODE=1 XDG_CACHE_HOME="$root/cache"
export PDK=ihp-sg13cmos5l PDK_ROOT="$root/pdk"
rev=e73adb4045731ddec21634146d536380057f6a26
version_dir="$PDK_ROOT/ciel/ihp-sg13/versions/$rev"
image=ghcr.io/librelane/librelane:3.1.0
top=tt_um_xioshark_wireforge
run=$PWD
mkdir -p tt "runs/$tag"
python - <<'PY'
from pathlib import Path
import yaml

files = yaml.safe_load(Path("info.yaml").read_text())["project"]["source_files"]
if not files or sorted(files) != sorted(f.name for f in Path("src").glob("*.v")):
    raise SystemExit("RTL inventory differs from info.yaml")
PY
test "$(cat "$version_dir/$PDK/SOURCES")" = "IHP-Open-PDK $rev"
for model in test/sram_model/*.v; do
    cmp "$model" "$version_dir/$PDK/libs.ref/sg13cmos5l_sram/verilog/${model##*/}"
done
sha256sum src/{*.v,*.tcl,config.json} *.py info.yaml scripts/{check_m1.py,sram_psm.py,dev172_harden.sh} tools/*.py \
    test/{Makefile,tb.v,test.py,sram_model/*.v} > inputs.sha256
sha256sum scripts/{check_signoff.py,signoff_sta.tcl} > audit.sha256
{
    cat "$version_dir/$PDK/SOURCES"
    git -C "$root/tt" log -1 --format='tt-support-tools %H'
    docker image inspect "$image" --format 'LibreLane 3.1.0 {{.Id}}'
    cocotb-config --version
    python -c 'import importlib.metadata as m
for pkg in ("gdstk", "klayout", "yowasp-yosys", "pyyaml"):
    print("TT Python", pkg, m.version(pkg))'
} | tee versions.txt
"$root/venv/bin/python" "$root/tt/tt_tool.py" --create-user-config --pdk "$PDK" 2>&1 | tee config.log
python - "$tag" <<'PY'
import json, sys, yaml
from pathlib import Path
files = yaml.safe_load(Path("info.yaml").read_text())["project"]["source_files"]
merged = Path("src/config_merged.json")
config = json.loads(merged.read_text())
if config["VERILOG_FILES"] != ["dir::" + f for f in files]:
    sys.exit("Merged Verilog list differs from info.yaml")
PY
sha256sum src/config_merged.json >> inputs.sha256
flow_rc=0
docker run --rm --pull=never --network none --user "$(id -u):$(id -g)" \
    -e HOME=/tmp -e PDK_ROOT -e PDK --workdir "$run" \
    --mount "type=bind,src=$run,dst=$run" \
    --mount "type=bind,src=$root/tt,dst=$run/tt,readonly" \
    --mount "type=bind,src=$PDK_ROOT,dst=$PDK_ROOT,readonly" \
    "$image" python3 -m librelane --pdk-root "$PDK_ROOT" --pdk "$PDK" \
    --run-tag "$tag" --force-run-dir "$run/runs/$tag" --hide-progress-bar -j 8 \
    src/config_merged.json 2>&1 | tee harden.log | awk '/Step |Number of violations|ERROR|Flow complete/{print; fflush()}' || flow_rc=$?
echo "$flow_rc" > flow.exit
# Deferred timing errors can still produce a complete routed snapshot.
final="runs/$tag/final"
test -s "$final/metrics.json"

# Use the same unpowered, routed NL as tt-support-tools for CMOS5L.
export PDK_ROOT="$version_dir"
mkdir tt_submission
cp "$final/gds/$top.gds" "$final/lef/$top.lef" info.yaml tt_submission/
cp "$final/nl/$top.nl.v" "tt_submission/$top.v"
cp "tt_submission/$top.v" test/gate_level_netlist.v
sha256sum tt_submission/* test/gate_level_netlist.v > outputs.sha256
gls_rc=0
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 GATES=yes make -C test COCOTB_TEST_MODULES=test 2>&1 | tee gls.log || gls_rc=$?
echo "$gls_rc" > gls.exit

# Keep all reports local to this run. The precheck Python driver uses the TT
# venv and invokes the exact KLayout binary from the offline LibreLane image.
mkdir -p tt/precheck/reports bin
cp -a "$root/tt/precheck"/{*.py,*.tcl,tech-files} tt/precheck/
ln -s "$root/tt/tech" tt/tech
export run image
cat > bin/klayout <<'WRAPPER'
#!/usr/bin/env bash
set -eu
exec docker run --rm --network none --pull=never --user "$(id -u):$(id -g)" \
    -e HOME=/tmp -e PDK_ROOT -e PDK --workdir "$PWD" \
    --mount "type=bind,src=$run,dst=$run" \
    --mount "type=bind,src=$PDK_ROOT,dst=$PDK_ROOT,readonly" \
    "$image" klayout "$@"
WRAPPER
chmod +x bin/klayout
export PATH="$run/bin:$PATH"
precheck_rc=0
(
    cd tt/precheck || exit 1
    python precheck.py --gds "$run/tt_submission/$top.gds" --tech "$PDK"
) 2>&1 | tee precheck.log || precheck_rc=$?
echo "$precheck_rc" > precheck.exit
sha256sum -c inputs.sha256 outputs.sha256 audit.sha256
if [[ $tag == m1 && ! -f src/wf_dmem_cap.v ]]; then
    python scripts/check_m1.py | tee signoff.log
else
    python scripts/check_signoff.py --tag "$tag" --sta | tee signoff.log
    python scripts/check_signoff.py --tag "$tag" | tee recheck.log
fi
(( flow_rc == 0 && gls_rc == 0 && precheck_rc == 0 ))
REMOTE
