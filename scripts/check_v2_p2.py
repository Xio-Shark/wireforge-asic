"""Cross-check the local m5_v2 receipts. Physical files stay on dev172."""
from hashlib import sha256
from pathlib import Path
import json
import os
import subprocess
import sys
from zipfile import ZipFile

from sdf_timing import CORNERS, TOP, digest, require

OUT = Path("artifacts/v2-p2")


def manifest(name):
    lines = (OUT / name).read_text().splitlines()
    rows = {path: sha for sha, path in (line.split("  ", 1) for line in lines)}
    require(len(rows) == len(lines) > 0, name)
    return rows


def read(name):
    return json.loads(Path(name).read_text())


def check_archive(measurements, remote, gls, sdf):
    with ZipFile(OUT / "verification.zip") as z:
        require(len(z.namelist()) == len(set(z.namelist())), "duplicate report")
        expected = {"physical/" + n: h for n, h in measurements.items() if n.startswith("audit/")}
        for kind, report in (("gls", gls), ("sdf", sdf)):
            root = f"../../{kind}/{report['run']}/"
            for name in ("inputs.sha256", "results.sha256"):
                require(sha256(z.read(kind + "/" + name)).hexdigest() == remote[root + name], name)
            lines = z.read(kind + "/results.sha256").decode().splitlines()
            files = {n: h for h, n in (s.split("  ", 1) for s in lines)}
            require(files["summary.json"] == remote[root + "summary.json"] ==
                    digest(OUT / f"{kind}_summary.json"), kind)
            expected.update({kind + "/" + n: h for n, h in files.items() if n.endswith((".xml", ".log"))})
        require(expected["gls/test/results.xml"] == gls["single_process"]["xml_sha256"], "serial XML")
        for case in gls["cases"]:
            name = case["case"].split(".")[1]
            require(expected[f"gls/test/cases/{name}/result.xml"] == case["xml_sha256"], name)
        for corner, report in sdf["corners"].items():
            for name, h in report["results_sha256"].items():
                expected[f"sdf/{corner}/{name}"] = h
        for name, h in expected.items():
            require(sha256(z.read(name)).hexdigest() == h, name)
        for name in z.namelist():
            if name.startswith("physical/"):
                require(sha256(z.read(name)).hexdigest() == measurements[name[9:]], name)


# The historical freeze also lists the checker itself. Pin that inventory
# independently and distinguish the two reviewed tool revisions from evidence.
DRIVER = "scripts/dev172_harden.sh"
OLD_DRIVER = "dd8fc401debdd303344f18c391c5610cf6f27e272a7f687793ad69935d6ca7c3"
NEW_DRIVER = "da837cb820d52cce7c7d057f8fd3a680a27e78759bbd528b795a0b00373623e5"


def check_input(path, sha):
    if path == DRIVER:
        require(sha == OLD_DRIVER and digest(path) == NEW_DRIVER, "CTS promotion driver")
    elif path == "src/config.json":
        raw = Path(path).read_bytes()
        promotion = b'  "CTS_SINK_CLUSTERING_SIZE": 6,\n'
        require(raw.count(promotion) == 1 and sha256(raw.replace(promotion, b"")).hexdigest() == sha,
                "pre-promotion config")
        merged = read(OUT / "config_merged.json")
        # Remove exactly the TT-generated fields before comparing every key.
        for key in ("DESIGN_NAME", "VERILOG_FILES", "DIE_AREA", "FP_DEF_TEMPLATE",
                    "VDD_PIN", "GND_PIN", "RT_MAX_LAYER"):
            del merged[key]
        require(merged == read(path) and merged["CTS_SINK_CLUSTERING_SIZE"] == 6, "CTS parity")
    else:
        require(digest(path) == sha, str(path))


def verify():
    os.chdir(Path(__file__).resolve().parents[1])
    require(digest(OUT / "freeze.sha256") ==
            "b802a0b12230702fb0a6e6ad2eb9725b440ee1595a326f6951d0f8abe9acd13f", "P2 freeze")
    for name, sha in manifest("freeze.sha256").items():
        if name == "scripts/check_v2_p2.py":
            require(sha == "ca121eaf811ce94731d0565e25c37b0bcb7b76b2488934eb4f2ebf7474b6c7f0",
                    "original checker revision")
        else:
            check_input(name, sha)
    f = read("scripts/m5_v2.json")
    remote = manifest("remote.sha256")
    require(len(remote) == 19 and remote["audit/summary.json"] == digest(OUT / "signoff.json")
            and remote["audit/measurements.sha256"] == digest(OUT / "measurements.sha256"), "remote")
    formal = read("formal/result.json")
    for name in ("result.json", "evidence.zip"):
        require(remote[f"../../formal/{formal['run']}/formal/{name}"] == digest("formal/" + name), name)
    for key in ("inputs", "outputs", "audit"):
        require(remote[key + ".sha256"] == digest(OUT / (key + ".sha256")) == f[key], key)
    for file in ("inputs.sha256", "audit.sha256"):
        for name, sha in manifest(file).items():
            path = OUT / "config_merged.json" if name == "src/config_merged.json" else name
            check_input(path, sha)
    rtl = {str(p) for p in Path("src").glob("*.v")} | {"src/pdn_cfg.tcl"}
    require(len(rtl) == 8 and rtl <= manifest("inputs.sha256").keys(), "RTL inventory")
    print("PASS frozen RTL + PDN 8/8, CTS_SINK_CLUSTERING_SIZE=6 merged config parity")
    outputs = manifest("outputs.sha256")
    for ext, key in (("v", "netlist"), ("gds", "gds"), ("lef", "lef")):
        name = f"tt_submission/{TOP}.{ext}"
        require(remote[name] == outputs[name] == f[key], key)
    require(outputs["test/gate_level_netlist.v"] == f["netlist"], "smoke test netlist")
    measurements = manifest("measurements.sha256")
    for path in ("inputs.sha256", "audit.sha256", "outputs.sha256", "versions.txt"):
        require(measurements[path] == digest(OUT / path), path)
    require(measurements["runs/m5_v2/final/metrics.json"] == digest(OUT / "metrics.json"), "metrics")
    metrics = read(OUT / "metrics.json")
    for key in ("klayout__drc_error__count", "route__drc_errors", "design__lvs_error__count",
                "antenna__violating__nets", "antenna__violating__pins", "design__inferred_latch__count"):
        require(metrics[key] == 0, key)
    require(metrics["design__instance__count__class:sequential_cell"] == 1432 and
            metrics["design__instance__count__macros"] == 3, "DFF / macro count")

    sta = read(OUT / "signoff.json")
    require(sta["status"] == "PASS" and not any(sta["exits"].values()), "signoff")
    require(len(sta["tests"]["precheck"]) == 10 and len(sta["tests"]["gls"]) == 9, "smoke tests")
    require(sta["physical"]["netlists"]["differences"] == 0, "NL/PNL")
    require(sum(len(net["terminals"]) for net in sta["physical"]["rails"].values()) == 9, "power")
    gls = read(OUT / "gls_summary.json")
    sdf = read(OUT / "sdf_summary.json")
    require(gls == read("artifacts/gls_summary.json") and
            gls["fault_own"] == read("artifacts/gls_fault_own.json"), "GLS copies")
    require(gls["snapshot"] == f["snapshot"] and gls["sha256"] == f["netlist"] and
            gls["gds_sha256"] == f["gds"] and sdf["freeze"] == f, "GLS snapshot")
    for job in (gls, sdf):
        for path, sha in job["inputs_sha256"].items():
            if path in ("test/gate_level_netlist.v", "routed.v"):
                require(sha == f["netlist"], path)
            elif path.startswith(("test/", "scripts/", "tools/", "programs/")):
                require(sha == digest(path), path)
    cases = {c["case"]: c["clocks"] for c in gls["cases"]}
    require(len(cases) == 20 and sum(cases.values()) == 1716985, "functional GLS coverage")
    for run, jobs in ((gls, 8), (gls["single_process"], 1)):
        require((run["jobs"], run["passed"], run["failed"], run["skipped"]) == (jobs, 20, 0, 0)
                and {c["case"]: c["clocks"] for c in run["cases"]} == cases, "dual GLS")

    require(sdf["status"] == "PASS" and sdf["period_ps"] == 20833, "timed GLS")
    for corner in CORNERS:
        t = sta["timing"][corner]
        for key in ("setup", "hold"):
            require(abs(t[key]["ws"] - metrics[f"timing__{key}__ws__corner:{corner}"]) < 1e-5,
                    "timing " + corner)
        require(all(t[k]["ws"] > 0 and not t[k]["violations"] for k in ("setup", "hold"))
                and not any(sta["electrical"][corner].values()), corner)
        require(len(t["cdc"]) == 16 and all(x["settle_max"]["slack"] > 18
                for x in t["cdc"].values()), "CDC " + corner)
        c = sdf["corners"][corner]
        name = f"runs/m5_v2/final/sdf/{corner}/{TOP}__{corner}.sdf"
        require(remote[name] == measurements[name] == f["sdf"][corner] == c["sdf_sha256"], "SDF " + corner)
        require(c["status"] == "PASS" and c["timing_violations"] == 0 and
                c["sta_max_ns"] == t["setup"]["miso_q"]["arrival"] and
                c["matched_interconnects"] == c["counts"]["INTERCONNECT"] > 0 and
                len(c["workloads"]) == 13 and all(w["status"] == "PASS"
                for w in c["workloads"].values()), "timing GLS " + corner)
        ctrl = c["negative"]
        require(ctrl["status"] == "PASS" and ctrl["bare_ps"] == [0]*3 and
                min(ctrl["annotated_ps"]) > 0 and ctrl["violations"] == ctrl["notifier"] == 1
                and ctrl["q_after_violation"] == "X", "negative " + corner)
    check_archive(measurements, remote, gls, sdf)
    subprocess.run([sys.executable, "-B", "formal/check.py"], check=True)
    print(f"{f['snapshot']} PASS | physical receipts, CDC 16/16, dual GLS 20/20, SDF 3 x 13")


if __name__ == "__main__":
    verify()
