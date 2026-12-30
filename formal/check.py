"""Build a portable proof bundle on dev172. Recompute the receipt offline."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
from zipfile import ZipFile, ZIP_DEFLATED

from equiv import FREEZE, SNAPSHOT, GDS, LIB, NET, TOP, require
from instrument import HERE, instrument

FROZEN = FREEZE["inputs"]
MUTANT = "c525b213c2bd9a3b2d682755a91b7877ecd4a1fe3a7dd51899424732507123eb"
STATE = "8df6e9102dcd6a8506c486d5086fc1190c8b5bd6f7cdd317f8954a57fae9c44a"
PORTS = "71ee5a509bd38625d7689f0b0ebf22f9580294afab4f4d25b1df0bd74cfa3c72"
MITER = "518db112e4ca51b97d9200fe4a2a8cfce88fb70b26865396b2c469488dc67eff"
CELLS = "73e3c4998e4752032b02bdedd36c4ae3402ad0b37f30f6439f83b49e06b93f70"
YOSYS = "Yosys 0.72+141 (git sha1 af1f8ac0d, Release, Clang /usr/bin/clang++ 21.1.8)"
TOOLS = [YOSYS, "SBY v0.72", "Z3 version 4.15.5 - 64 bit", "0.9.1",
         "Icarus Verilog version 14.0 (devel) (s20260301-1810-g6ec4c4148-dirty)"]
RTL = {f"src/{s}.v" for s in "project sram_bb wf_core wf_crc wf_dmem_cap wf_fifo wf_host_spi".split()}
SRAM = {f"test/sram_model/RM_IHPSG13_1P_{s}_bm_bist.v"
        for s in ("512x16_c2", "512x32_c2", "core_behavioral")}
SOURCES = RTL | {"info.yaml", "scripts/dev172_formal.sh", "scripts/m5_v2.json"} | {
    "formal/" + f for f in """
    contracts.sby safety.sby observe.ys replay.v spi.v top.v link.v age.v host_stream.v collision.v
    capture.vh core.vh fifo.vh host.vh check.py equiv.py instrument.py test_check.py
    """.split()}
# Depth and exact number of lowered assertions or cover points.
PROOFS = {"safety_bmc": (8, 16), "safety_prove": (4, 16), "contracts_bmc": (8, 217),
          "contracts_prove": (5, 217), "safety_spi": (650, 6), "safety_negative": (4, 17)}
COVERS = {"safety_cover": (9, 4), "contracts_age_cover": (4106, 1), "safety_bus": (510, 1), "safety_collision": (1100, 1),
          "contracts_core_cover": (23, 17), "contracts_fifo8_cover": (8, 5),
          "contracts_fifo16_cover": (8, 5), "contracts_cap_cover": (12, 13),
          "contracts_train_cover": (524, 7), "contracts_host_cover": (350, 16)}
JOBS = {**PROOFS, **COVERS}
INPUTS = {"proof.sha256", "frozen.sha256", "versions.log"}
GATE_FILES = {"cells.tsv", "equiv.log", "flipped_step.vcd", "mutation.sha256"}
for prefix in ("gate", "flipped"):
    GATE_FILES.update(prefix + suffix for suffix in ("_state.tsv", "_ports.txt", "_miter.v"))
for command in ("rtl", "gate_extract", "flipped_extract", "gate_proof", "flipped_proof", "direct"):
    GATE_FILES.update(f"{command}.{ext}" for ext in ("log", "ys", "rc"))
COMMON = {"config.sby", "status", "logfile.txt", "model/design.log", "model/design_prep.log",
          "model/design_smt2.log", "model/design_smt2.smt2"}
BUNDLE = HERE / "evidence.zip"


def digest(data):
    return sha256(data).hexdigest()


def manifest(data):
    result = {}
    for line in data.decode().splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  (\S+)", line)
        require(match and match[2] not in result, line)
        result[match[2]] = match[1]
    return result


def engine_names(job):
    return ("_basecase", "_induction") if job.endswith("_prove") else ("",)


def paths(job, log):
    names = COMMON | {f"engine_0/logfile{s}.txt" for s in engine_names(job)}
    for trace in re.findall(r"Writing trace to Yosys witness file: (engine_0/trace\d*)\.yw", log):
        names.update(f"{trace}.{ext}" for ext in ("vcd", "yw", "json", "log"))
    return {f"{job}/{f}" for f in names}


def package():
    require(Path.cwd() == HERE, "record inside isolated formal directory")
    entries = {f: HERE.parent / f for f in INPUTS}
    for name in GATE_FILES | {"elapsed.txt", "replay.log"}:
        entries[name] = Path(name)
    for job in JOBS:
        names = paths(job, Path(job, "logfile.txt").read_text())
        actual = {str(p) for p in Path(job, "engine_0").iterdir()
                  if p.suffix in {".log", ".json", ".vcd", ".yw", ".txt"}}
        require(actual == {p for p in names if "/engine_0/" in p}, (job, "engine files"))
        entries.update({p: Path(p) for p in names})
    originals = []
    with ZipFile(BUNDLE, "x", ZIP_DEFLATED, compresslevel=7) as out:
        for name, path in sorted(entries.items()):
            raw = path.read_bytes()
            portable = raw.replace(bytes(Path.home()), b"$HOME")
            if portable != raw:
                # The unredacted original remains in the isolated run.
                originals.append(f"{digest(raw)}  {name}\n")
            out.writestr(name, portable)
        out.writestr("raw.sha256", "".join(originals))
        out.writestr("run.txt", HERE.parent.name)
    (HERE / "evidence.sha256").write_text(f"{digest(BUNDLE.read_bytes())}  evidence.zip\n")


def unpack():
    seal = (HERE / "evidence.sha256").read_bytes()
    require(manifest(seal) == {"evidence.zip": digest(BUNDLE.read_bytes())}, "bundle SHA-256")
    with ZipFile(BUNDLE) as archive:
        require(len(set(archive.namelist())) == len(archive.namelist()), "duplicate evidence")
        data = {name: archive.read(name) for name in archive.namelist()}
    expected = INPUTS | GATE_FILES | {"elapsed.txt", "replay.log", "raw.sha256", "run.txt"}
    for job in JOBS:
        expected.update(paths(job, data[job + "/logfile.txt"].decode()))
    require(set(data) == expected, ("evidence set", set(data) ^ expected))
    for name, value in data.items():
        require(value and b"/home/" not in value and b"/Users/" not in value, name)
    return data


def inputs(data):
    files = manifest(data["proof.sha256"])
    require(set(files) == SOURCES, ("input set", set(files) ^ SOURCES))
    require(digest(data["frozen.sha256"]) == FROZEN, "frozen inputs")
    frozen = manifest(data["frozen.sha256"])
    for name in RTL | {"info.yaml"}:
        require(files[name] == frozen[name], name)
    for name in SOURCES:
        require(digest((HERE.parent / name).read_bytes()) == files[name], name)
    for name in SRAM:
        path = HERE.parent / name
        if not path.exists() and HERE.parent.name == data["run.txt"].decode():
            path = HERE.parent / "sram" / path.name
        require(digest(path.read_bytes()) == frozen[name], name)
        files[name] = frozen[name]
    base = f"../../m2/{SNAPSHOT}/tt_submission/{TOP}"
    versions = data["versions.log"].decode().splitlines()
    require(versions == [f"{NET}  {base}.v", f"{GDS}  {base}.gds", f"{LIB}  typ.lib", *TOOLS],
            "artifact or tool version")
    return files, versions


def waveform(raw, names):
    # Last known top-level VCD values. Ignore same-named internal ports.
    depth = 0
    keys, result = {}, {}
    for line in raw.decode().splitlines():
        words = line.split()
        if line.startswith("$scope "):
            depth += 1
        elif line.startswith("$upscope"):
            depth -= 1
        elif depth == 1 and line.startswith("$var "):
            key = words[4].lstrip("\\")
            if key in names:
                keys[words[3]] = key
        elif line.startswith("b") and words[-1] in keys:
            result[keys[words[-1]]] = words[0][1:]
        elif line[:1] in ("0", "1") and line[1:] in keys:
            result[keys[line[1:]]] = line[0]
    require(set(result) == set(names), names)
    return result


def witnesses(job, engine, get, statements):
    # Bind each solver hit to the exact trace that Yosys replayed.
    pending, hits, traces = [], {}, {}
    for line in engine.splitlines():
        match = re.search(r"(?:Reached cover statement in step (\d+) at|Assert failed in) "
                          r"(\w+): (\w+\.v:\S+) \((\S+)\)$", line)
        if match:
            step, top, src, ident = match.groups()
            require(statements.get(ident) == src, (job, src))
            pending.append((int(step or 2), top, src, ident))
        trace = re.search(r"Writing trace to Yosys witness file: engine_0/(trace\d*)\.yw$", line)
        if not trace:
            continue
        name = trace[1]
        require(pending and name not in traces, (job, name))
        path = "engine_0/" + name
        summary = json.loads(get(path + ".json"))
        witness = json.loads(get(path + ".yw"))
        vcd = get(path + ".vcd")
        steps = summary["steps"]
        require(summary["generator"] == YOSYS and witness["format"] == "Yosys Witness Trace"
                and len(witness["steps"]) == steps + 1 and vcd.rstrip().endswith(f"#{10*(steps+1)}".encode()),
                (job, name, "trace length"))
        negative = job == "safety_negative"
        events = summary["assertions"]
        require(all(e["type"] == ("$assert" if negative else "$cover") for e in events),
                (job, name, "unexpected assertion"))
        for step, top, src, ident in pending:
            require(steps == step and summary["top"] == top and any(
                e["step"] == step and e["src"] == src
                and ".".join(x.lstrip("\\") for x in e["path"]) == ident for e in events),
                (job, name, src, "replay"))
            if negative:
                require(len(events) == 1 and top == "top_safety" and name == "trace"
                        and src == "top.v:61.7-61.30"
                        and (HERE / "top.v").read_text().splitlines()[60].strip() == "assert (uo_out[1] == 0);",
                        "reset assertion site")
                require(waveform(vcd, {"uo_out"})["uo_out"] == "00000010", "IRQ_N witness")
                label = "broken_reset"
            else:
                filename, loc = src.split(":")
                require(filename in {"top.v", "checked.v", "collision.v", "age.v"}, filename)
                code = instrument() if filename == "checked.v" else (HERE / filename).read_text()
                start = int(loc.split(".")[0]) - 1
                label_match = re.match(r"\s*cover\s*\(.*?\);\s*// (\w+)",
                                       " ".join(code.splitlines()[start:start+2]))
                require(label_match, src)
                label = label_match[1]
            require(label not in hits, (job, label))
            hits[label] = step
        traces[name] = {"steps": steps, "vcd_sha256": digest(vcd),
                        "yw_sha256": digest(get(path + ".yw")), "summary_sha256": digest(get(path + ".json"))}
        pending.clear()
    require(not pending, (job, "missing trace"))
    return hits, traces


def collect(job, data):
    def get(path):
        return data[f"{job}/{path}"]

    depth, count = JOBS[job]
    negative = job == "safety_negative"
    mode = "cover" if job in COVERS else "prove" if job.endswith("_prove") else "bmc"
    config = get("config.sby").decode().splitlines()
    require(f"mode {mode}" in config and f"depth {depth}" in config and "smtbmc bitwuzla" in config, job)
    log = get("logfile.txt").decode()
    state, rc = ("FAIL", 2) if negative else ("PASS", 0)
    require(get("status").decode().split()[0] == state and
            re.findall(r"DONE \((\w+), rc=(\d+)\)", log) == [(state, str(rc))] and
            log.rstrip().endswith(f"[{job}] DONE ({state}, rc={rc})"), job)
    seconds = re.findall(r"Elapsed clock time .*?\((\d+)\)", log)
    require(len(seconds) == 1, job)
    result = dict(status=state, rc=rc, depth=depth, seconds=int(seconds[0]),
                  log_sha256=digest(get("logfile.txt")), engine_sha256={})
    engines = []
    for suffix in engine_names(job):
        raw = get(f"engine_0/logfile{suffix}.txt")
        engine = raw.decode()
        result["engine_sha256"]["engine" + suffix] = digest(raw)
        prefix = "engine_0" + suffix.replace("_", ".") + ": "
        reported = [line.split(prefix, 1)[1] for line in log.splitlines() if prefix + "##" in line]
        require([line for line in engine.splitlines() if line.startswith("##")] == reported,
                (job, "engine mismatch"))
        require(engine.count("Solver: bitwuzla") == 1 and engine.count("Status: ") == 1
                and engine.rstrip().endswith("Status: failed" if negative else "Status: passed"),
                (job, suffix))
        engines.append(engine)
    engine = engines[0]
    model = get("model/design_smt2.smt2").decode()
    kind = "cover" if mode == "cover" else "assert"
    entries = re.findall(rf"^; yosys-smt2-{kind} \d+ (\S+) (\S+)$", model, re.M)
    require(len(entries) == len(dict(entries)) == count, (job, kind, len(entries)))
    if mode != "cover":
        assumptions = re.findall(r"^; yosys-smt2-assume .*", model, re.M)
        require(all("$auto$formalff.cc:" in a for a in assumptions), (job, assumptions))
        result["assertions"] = count
        last = 2 if negative else depth - 1
        checks = re.findall(r"Checking assertions in step (\d+)", engine)
        require(list(map(int, checks)) == list(range(last + 1)), (job, "incomplete BMC"))
        result["last_step"] = last
        if mode == "prove":
            tries = list(map(int, re.findall(r"Trying induction in step (\d+)", engines[1])))
            require(tries and tries == list(range(depth, tries[-1]-1, -1))
                    and "Temporal induction successful." in engines[1]
                    and "successful proof by k-induction." in log
                    and all(f"returned pass for {s}" in log for s in ("basecase", "induction")), job)
            result["induction"] = tries[-1]
    if negative or mode == "cover":
        hits, traces = witnesses(job, engine, get, dict(entries))
        require(len(hits) == (1 if negative else count) and all(0 < x < depth for x in hits.values()), job)
        result["witnesses"] = traces
        if negative:
            require(hits == {"broken_reset": 2} and log.count("Assert failed") == 1, job)
            result["failed"] = "top.v:61.7-61.30"
        else:
            require("Unreached cover" not in log, job)
            result["hits"] = hits
    return result


def equivalent(data):
    def read(name):
        return data[name].decode()

    require(digest(data["cells.tsv"]) == CELLS, "physical cell census")
    cells = {k: int(v) for k, v in (s.split() for s in read("cells.tsv").splitlines())}
    require(len(cells) == FREEZE["masters"] and sum(cells.values()) == FREEZE["stdcells"] and
            cells["sg13cmos5l_dfrbpq_1"] == 1432, "cell inventory")
    require(manifest(data["mutation.sha256"]) == {"flipped.v": MUTANT}, "IRQ inverter")
    for prefix in ("gate", "flipped"):
        for suffix, expected in (("_ports.txt", PORTS), ("_state.tsv", STATE), ("_miter.v", MITER)):
            require(digest(data[prefix + suffix]) == expected, prefix + suffix)
        extract = read(prefix + "_extract.log")
        require(read(prefix + "_extract.rc").strip() == "0" and
                "Imported 82 cell types from liberty file." in extract and
                re.search(r"1432\s+\$_DFF_P_", extract), prefix)
    # The direct proof must reuse the same cut and state pairing without ABC.
    direct = read("gate_proof.ys").replace("abc -g simple\n", "").replace("gate_reset.vcd", "direct_reset.vcd").replace("gate_step.vcd", "direct_step.vcd")
    require(read("direct.ys") == direct and "abc " not in direct and
            "Executing ABC" not in read("direct.log"), "wrong direct proof")
    for prefix in ("gate_proof", "direct", "flipped_proof"):
        mutant = prefix == "flipped_proof"
        log = read(prefix + ".log")
        passed = "SAT proof finished - no model found: SUCCESS!"
        failed = "SAT proof finished - model found: FAIL!"
        require(re.findall(r"^SAT proof finished .*", log, re.M) ==
                [passed, failed if mutant else passed], prefix + " SAT")
        require(re.findall(r"^Import set-constraint: (.*)", log, re.M) ==
                ["\\base = 1'1", "\\rst_n = 1'0"] and
                re.findall(r"^Import proof-constraint: (.*)", log, re.M) ==
                ["\\bad_state = 1'0", "\\bad = 1'0"], prefix + " queries")
        require(read(prefix + ".rc").strip() == ("1" if mutant else "0"), prefix)
    require(read("rtl.rc").strip() == "0" and re.search(r"1420\s+\$_DFF_P_", read("rtl.log")), "RTL")
    rows = [line.split("\t") for line in read("gate_state.tsv").splitlines()]
    require([int(row[0]) for row in rows] == list(range(1432)) and len({r[1] for r in rows}) == 1432,
            "gate state coverage")
    states = Counter(row[2] for row in rows)
    replicas = {f"cores[{c}].core.{f}.head[{i}]" for c in range(2)
                for f in ("tx", "rx", "xrx") for i in range(2)}
    require(len(states) == 1420 and {n for n, k in states.items() if k == 2} == replicas,
            "duplicated flops")
    ports = read("gate_ports.txt").splitlines()
    require(len(set(ports)) == len(ports) == 364 and sum("." in p for p in ports) == 340, "ports")
    log = read("flipped_proof.log")
    require("ERROR: Called with -verify and proof did fail!" in log, "wrong negative failure")
    values = waveform(data["flipped_step.vcd"], {"bad", "bad_state", "reference", "implementation"})
    require(values["bad"] == "1" and values["bad_state"] == "0", "mutant state")
    for name in ("reference", "implementation"):
        bits = re.findall(r"^\s*\\" + name + r"\s+.*?([01]{364})\s*$", log, re.M)
        require(bits == [values[name]], name)
    diff = [p for p, r, g in zip(ports, values["reference"][::-1], values["implementation"][::-1]) if r != g]
    require(diff == ["uo_out[1]"], ("unexpected output difference", diff))
    rtl, gate = int(values["reference"][-2]), int(values["implementation"][-2])
    output = read("equiv.log").splitlines()
    require(len(output) == 6 and output[1] ==
            "PASS reset + step: 364/364 observations, 1432/1432 next states, 0 unresolved"
            and output[4] == f"EXPECTED SAT rc=1: uo_out[1] RTL={rtl} gate={gate}, flipped_step.vcd", output)
    return dict(observations=len(ports), rtl_q=len(states), gate_d=len(rows), replicas=sorted(replicas),
                reset="UNSAT", step="UNSAT", direct_sat=["UNSAT", "UNSAT"], unresolved=0, output=output,
                mutation=dict(sha256=MUTANT, rc=1, diff=diff, rtl=rtl, gate=gate, bad_state=0))


def derive(data):
    run = data["run.txt"].decode()
    require(re.fullmatch(r"m5_v2-[a-zA-Z0-9]{8}", run), "run")
    files, versions = inputs(data)
    replay = " ".join(data["replay.log"].decode().split())
    for branch in (0, 1):
        for event in (f"641 WR_CTRL={branch*4}1",
                      f"641 execute=1 ex_pc= 1 ir=5001 own=00 raised=0001 clear_faults={branch} reset=0",
                      "641 post faults=0001 fault_pc= 1 run=1 IRQ_N=0 oe=00 out=00",
                      "649 done=1 faults=0001 IRQ_N=0"):
            require(replay.count(f"clr={branch} t={event}") == 1, event)
    raw = manifest(data["raw.sha256"])
    require(set(raw) == {name for name, value in data.items() if b"$HOME/" in value},
            "redacted log inventory")
    jobs = {job: collect(job, data) for job in JOBS}
    for job in JOBS:
        jobs[job]["raw_log_sha256"] = raw[f"{job}/logfile.txt"]
    seconds = int(data["elapsed.txt"])
    require(seconds >= max(job["seconds"] for job in jobs.values()), "elapsed time")
    return dict(run=run, snapshot=SNAPSHOT, versions=versions, files=files, seconds=seconds,
                sby=jobs, covers=sum(len(jobs[j]["hits"]) for j in COVERS), equiv=equivalent(data),
                sha256={k: digest(v) for k, v in sorted(data.items())})


def encode(result):
    return json.dumps(result, indent=2, sort_keys=True) + "\n"


def verify(receipt, data):
    result = derive(data)
    require(receipt == encode(result), "receipt differs from re-derived evidence")
    print(result["run"], len(JOBS), "SBY tasks,", result["covers"],
          "covers, 364 observations, 1432 DFFs, ABC-free SAT 2/2 and both negative controls verified")


if __name__ == "__main__":
    path = HERE / "result.json"
    if sys.argv[1:] == ["--record"]:
        package()
        with path.open("x") as out:
            out.write(encode(derive(unpack())))
    elif not sys.argv[1:]:
        verify(path.read_text(), unpack())
    else:
        sys.exit("usage: check.py [--record]")
