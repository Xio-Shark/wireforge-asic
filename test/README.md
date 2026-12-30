# Running WireForge tests

Run commands from the repository root. Use Git, Python 3.10+, GNU Make,
Icarus Verilog, Verilator and a Python environment with `cocotb-config` on
PATH. The structural check uses Yosys or YoWASP Yosys.

## Public V2 release audit

Use Python 3.10+ with PyYAML, markdown-it-py and the [test dependencies](requirements.txt).
Use Node.js, Verilator, GNU Make, a C++ compiler, and Yosys or YoWASP Yosys.
Point `TT_SUPPORT_TOOLS` at an external Tiny Tapeout support checkout containing
`project_checks.py`, `project_info.py` and the CMOS5L tile sizes. The signoff
revision was `c32fff6af67e5c959a4ffdd608e95bfa8bf3b199`. If necessary set
`YOSYS` to the synthesis executable.

```sh
bash scripts/release_audit.sh --static
bash scripts/release_audit.sh
```

The auditor accepts a Git working tree or a directory containing only its
public export. It scans compressed evidence as well as source files. Set
`WF_PRIVATE_NAMES` to an optional newline-separated list of additional
personal names to reject. It verifies the original trace hash from the public
data alone. The full run builds in a temporary copy and checks XML results,
including all case names, positive RTL durations and zero skips.

## V2 regression

```sh
verilator --lint-only -Wall -Isrc src/project.v src/wf_core.v src/wf_host_spi.v src/wf_dmem_cap.v src/wf_crc.v src/wf_fifo.v src/sram_bb.v --top-module tt_um_xioshark_wireforge
python3 tools/check_cdc.py
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest tools/ -q
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 make -C test
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 make -C test SIM=verilator
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 make -C test PROBES=0
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 make -C test SIM=verilator PROBES=0
```

Expect 529 Python tests and 20 core cases per RTL configuration. Run the
[post-freeze suite](test_post_freeze.py) explicitly for another 16 cases.

```sh
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 make -C test SIM=verilator PROBES=0 COCOTB_TEST_MODULES=test_post_freeze
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 make -C test SIM=icarus PROBES=0 COCOTB_TEST_MODULES=test_post_freeze
python3 -B formal/check.py
python3 -B scripts/build_demo_data.py --check
```

## What runs

- [test.py](test.py) drives the top through Tiny Tapeout pins. Nine
  cases compare every edge with [GoldenModel](../tools/golden.py).
  RTL builds also expose read-only probes in [tb.v](tb.v). Independent
  expected words and complete traces guard against shared model errors.
- [test_protocols.py](test_protocols.py) assembles [eleven programs](../programs/README.md)
  and loads them through the management interface. Eleven pin-level tests
  use independent peers and decoders. The bench supplies pull-ups and
  resolves loopback. No physical line delay is modeled.

To isolate a suite, append `COCOTB_TEST_MODULES=test` or
`COCOTB_TEST_MODULES=test_protocols` to the make command. The build directory includes
the simulator and probe setting. `PROBES=0` defines `GL_TEST` to remove all
internal probes from the RTL testbench while retaining pin comparisons.

## Further checks

```sh
python3 tools/fuzz.py --seed 0x5746 --cycles 100000
python3 tools/mutate.py --sim verilator
python3 tools/mutate.py --sim icarus
python3 tools/mutate.py --sim verilator --pins-only
python3 tools/mutate.py --sim icarus --pins-only
```

The differential build requires a C++20 compiler. Mutations run on copies
and write local reports under `artifacts`. Each mode requires a passing
20-test control. A targeted assertion failure kills a mutant. A targeted
pass triggers the entire suite. Compilation errors, timeouts and invalid
XML are errors. The catalog contains 47 faults including the original
`H04-cs-reset`. The reset case holds CS_N low across reset and reads a
PING reply through MISO without a deselect gap. The correct two-stage
reset supplies both samples required to arm the host parser.

## Functional gate simulation

Supply the matching V2 routed NL as `test/gate_level_netlist.v` and set `PDK_ROOT` to
the parent of `ihp-sg13cmos5l`. Verify its digest against the corresponding implementation run.
Keep the full checkout, including the assembler and firmware.

```sh
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 make -C test GATES=yes SIM=icarus WAVES=0
python3 -m cocotb_tools.check_results test/results.xml
```

[The build](Makefile) selects PDK cell models and the routed NL in place
of design RTL. Both builds use the [IHP behavioral memories](sram_model/).
Gate builds disable internal probes. The [V2 results](../docs/VERIFICATION.md)
cover both functional GLS modes and the separate post-freeze suite. For the
latter, add `COCOTB_TEST_MODULES=test_post_freeze` to the gate command.

The [core GLS runner](../scripts/dev172_gls.sh), [timing runner](../scripts/dev172_sdf_gls.sh)
and [post-freeze runner](../scripts/dev172_post_freeze_gls.sh) need SSH access
to the configured build host, PDK and frozen export. The [timing matrix](../docs/SIGNOFF.md#three-corner-sdf-timing-gls)
uses a separate Icarus build. The [34 firmware images](../docs/FLEXIBILITY.md)
include 23 under [programs/post_freeze](../programs/post_freeze/).
