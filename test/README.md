# Running WireForge tests

Run commands from the repository root. Use Git, Python 3.10+, GNU Make,
Icarus Verilog, Verilator and a Python environment with `cocotb-config` on
PATH. The release audit uses PyYAML and markdown-it-py for structured
metadata and link checks. Install the Python dependencies in your project
environment.

```sh
python3 -m pip install -r test/requirements.txt PyYAML markdown-it-py
bash scripts/release_audit.sh
```

For individual stages:

```sh
verilator --lint-only -Wall -Isrc -Wno-DECLFILENAME src/project.v src/wf_*.v src/sram_bb.v
python3 -B formal/check.py
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest tools/ -q
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 make -C test
```

Expect 324 Python tests and 15 cocotb cases, with no skips. The offline
[receipt check](../docs/FORMAL.md) reconstructs saved results without
running solvers. Set `TT_SUPPORT_TOOLS` to a trusted checkout of
[tt-support-tools](https://github.com/TinyTapeout/tt-support-tools/tree/c32fff6af67e5c959a4ffdd608e95bfa8bf3b199)
to run its own project checks alongside the local datasheet rules.

## What runs

- [test.py](test.py) drives the top through Tiny Tapeout pins. Seven
  cases compare every edge with [GoldenModel](../tools/golden.py).
  RTL builds also expose read-only probes in [tb.v](tb.v). Independent
  expected words and complete traces guard against shared model errors.
- [test_protocols.py](test_protocols.py) assembles [eleven programs](../programs/README.md)
  and loads them through the management interface. Eight pin-level tests
  use independent peers and decoders. The bench supplies pull-ups and
  resolves loopback. No physical line delay is modeled.

To isolate a suite, append `COCOTB_TEST_MODULES=test` or
`COCOTB_TEST_MODULES=test_protocols` to the make command. Use a separate
`SIM_BUILD` when switching simulators. The clean regression at 20,830 ps
per clock covers 638,510 lockstep clocks and 668,607 firmware clocks.

## Further checks

```sh
python3 -B formal/test_check.py
python3 tools/fuzz.py --seed 0x5746 --cycles 100000
python3 tools/mutate.py --sim verilator
python3 tools/mutate.py --sim icarus
```

The differential build requires a C++20 compiler. Mutations run on copies
and write local reports under `artifacts`. Add `--pins-only` for external
observation. For this snapshot that mode exits 1 with one survivor,
`H04-cs-reset`. Inspect the report for 42 kills and zero errors. A nonzero
exit alone cannot establish this result.

## Functional gate simulation

Supply the routed NL as `test/gate_level_netlist.v` and set `PDK_ROOT` to
the parent of `ihp-sg13cmos5l`. Verify the NL against the
[sign-off digest](../docs/SIGNOFF.md) before comparing results.
Keep the full checkout, including the assembler and firmware.

```sh
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 make -C test GATES=yes SIM=icarus WAVES=0
python3 -m cocotb_tools.check_results test/results.xml
```

[The build](Makefile) selects PDK cell models and the routed NL in place
of design RTL. Both builds use the [IHP behavioral memories](sram_model/).
Gate builds disable internal probes. The [recorded runs](../docs/VERIFICATION.md)
passed the same 15 tests both in isolated processes and in one process.
The baseline seven are included. No SDF was used. STA, hosted CI and
board tests have separate acceptance criteria.
