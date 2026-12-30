"""Offline tamper tests. Never edit the saved inputs or receipts."""
import json

import check


def reject(action, reason):
    try:
        action()
    except (ValueError, KeyError):
        return
    raise AssertionError(f"accepted: {reason}")


def main():
    data = check.unpack()
    receipt = (check.HERE / "result.json").read_text()
    expected = check.derive(data)
    encoded = check.encode(expected)
    if receipt != encoded:
        raise AssertionError("original receipt does not verify")

    # Run the real semantic checks even if the attacker can rehash an archive.
    def change(name, update, verify):
        changed = {**data, name: update(data[name])}
        if changed == data:
            raise AssertionError(f"ineffective mutation: {name}")
        reject(lambda: verify(changed), name)

    def drop_line(raw):
        return raw.split(b"\n", 1)[1]

    change("proof.sha256", drop_line, check.inputs)
    change("proof.sha256", lambda b: b + b.splitlines(True)[0], check.inputs)
    change("versions.log", lambda b: b.replace(check.NET.encode(), b"0" * 64), check.inputs)
    change("versions.log", lambda b: b.replace(check.GDS.encode(), b"0" * 64), check.inputs)
    change("frozen.sha256", drop_line, check.inputs)
    change("gate_state.tsv", drop_line, check.equivalent)
    change("flipped_state.tsv", lambda b: b.replace(b"host.miso_q", b"host.other"), check.equivalent)
    change("gate_ports.txt", drop_line, check.equivalent)
    change("gate_proof.log", lambda b: b.replace(b"SUCCESS!", b"FAIL!", 1), check.equivalent)
    change("direct.ys", lambda b: b + b"abc -g simple\n", check.equivalent)
    change("direct.log", lambda b: b.replace(b"SUCCESS!", b"FAIL!", 1), check.equivalent)
    change("flipped_step.vcd", lambda b: b.replace(b"0v1\n", b"1v1\n", 1), check.equivalent)
    change("equiv.log", lambda b: b.replace(b"uo_out[1]", b"uo_out[0]"), check.equivalent)

    for job in check.JOBS:
        change(job + "/logfile.txt", lambda b: b.replace(b"DONE", b"VOID"),
               lambda d: check.collect(job, d))
        if job in check.COVERS or job == "safety_negative":
            for trace in expected["sby"][job]["witnesses"]:
                for ext in ("json", "yw", "vcd"):
                    key = f"{job}/engine_0/{trace}.{ext}"
                    reject(lambda: check.collect(job, {k: v for k, v in data.items() if k != key}), key)
    change("contracts_prove/model/design_smt2.smt2",
           lambda b: b + b"\n; yosys-smt2-assume 1 external\n",
           lambda d: check.collect("contracts_prove", d))
    change("safety_spi/engine_0/logfile.txt", lambda b: b.replace(b"step 643", b"step 642"),
           lambda d: check.collect("safety_spi", d))
    for key in ("files", "sby", "equiv", "sha256"):
        altered = json.loads(receipt)
        altered[key].pop(next(iter(altered[key])))
        reject(lambda: check.verify(check.encode(altered), data), key)
    print("PASS: missing inputs, artifacts, all job logs and witnesses, false SAT and receipt fields rejected")


if __name__ == "__main__":
    main()
