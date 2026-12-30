# WireForge V2 verification record

The [ISA v0.3](ISA.md) design in [`m5_v2-wngI5hIV`](SIGNOFF.md) runs at
48 MHz nominal on IHP SG13CMOS5L. Functional simulations use a 20,830 ps
period. The [timed run](SIGNOFF.md#three-corner-sdf-timing-gls) uses
20,833 ps. Each row below has its own scope and clock count.

| Frozen output | SHA-256 |
| --- | --- |
| `tt_um_xioshark_wireforge.v` | `355760909853ec1925964f623b26f5ccb91e42fa69c430ca0c549a14b71bf1ff` |
| `tt_um_xioshark_wireforge.gds` | `968b18e75dfc9098e2cba2a609fb464e268798e8814234676f9717a19d5c34f2` |

## What each test can see

| Layer | Outcome | Observation |
| --- | --- | --- |
| Python toolchain | 529 passed | Assembler, model, driver, peers and post-freeze programs |
| Differential RTL | 2,101,400 clocks, 0 mismatches | Pin values and enables on every edge, plus SPI snapshots |
| Core RTL | 20/20 each | Icarus and Verilator with probes and pins only |
| [Formal](FORMAL.md) | 233 safety assertions, 70/70 covers | BMC, unbounded induction and separate 650-step SPI regression |
| Routed equivalence | 1,432/1,432 DFFs, 364/364 observations | 0 unresolved, ABC-free SAT 2/2 UNSAT and both negative controls |
| Core GLS | 20/20, 1,716,985 clocks per mode | 645,628 lockstep and 1,071,357 protocol clocks in each run |
| Post-freeze | 16/16 each, 2,532,455 clocks each | Icarus RTL, Verilator RTL and functional GLS |
| SDF GLS | 39/39, 140,865 clocks per corner | 13 workloads × Slow/Typical/Fast, 47,390 interconnects per corner |

### Differential campaign

[The fuzzer](../tools/fuzz.py) used seed `0x5746` and 100 program pairs.
The 100,000 random clocks are part of 509,200 active clocks. Reset and
SPI programming bring the full comparison to 2,101,400. The fixture also
checked 200 status and 1,100 CSR snapshots. Each core exercised all 16
opcodes, 18/18 branch outcomes and all four fault bits. These are counts
from the model during lockstep, not RTL structural coverage.

### Mutation testing

[The runner](../tools/mutate.py) compiles isolated, single-fault RTL copies
and requires a clean 20-test control. A targeted assertion failure can
kill a mutant early. Survivors must face the full suite. Compile failures,
timeouts and simulator errors are separate from kills.

| Simulator | Observation mode | Killed | Survived | Errors | Waived |
| --- | --- | ---: | ---: | ---: | ---: |
| Verilator | Pins and internal probes | 47/47 | 0 | 0 | 0 |
| Icarus | Pins and internal probes | 47/47 | 0 | 0 | 0 |
| Verilator | External pins only | 47/47 | 0 | 0 | 0 |
| Icarus | External pins only | 47/47 | 0 | 0 | 0 |

**Both pins-only runs killed 47/47 (100.00%).** The
[selected-during-reset regression](../test/test.py) holds CS_N low through
reset and checks PING on MISO without a deselect gap. It detects
`H04-cs-reset` through the pins. Both synchronized reset samples are
required to qualify the frame. This score measures the specified fault
catalog, with no claim of exhaustive fault coverage.

An earlier pin-only run also missed arithmetic and CRC mutants. Directed
[pin tests](../test/test_protocols.py) now expose subtraction and compare
carry via branch-dependent FIFO bytes and simultaneous CRC writes via
readback. A blocked IMEM overwrite is checked by reading the original word
after core reset. The reported scores use the runner's targeted-first
policy. Forcing every test on a faulty design can encounter an unknown
output in Icarus before a targeted check runs.

## Two ways to run the routed netlist

Run `m5_v2-iOYa8AwR` used Icarus 14.0, cocotb `2.1.0.dev0+41564633`, seed 22342,
the routed netlist, functional PDK cells and the three matched SRAM
models. Design RTL was excluded. There was no SDF annotation. The
[simulation guide](../test/README.md) gives the build inputs.

- **A — isolated cases.** Eight workers scheduled 20 separate processes,
  with individual builds and XML results. The recorder collected assembly
  parameters, USB line levels and captured SPI words.
- **B — one process.** One compilation and one `vvp` ran the two unfiltered
  test modules. There was no extra SRAM clearing between tests. Matching
  results in this order do not establish independence under all permutations.

Each row below passed in both modes with the same clock count. There
were zero failures, errors and skips. The first nine cases are the
lockstep subset. Counts are per run and must not be added across modes.

| Test | Clocks | Check |
| --- | ---: | --- |
| `host_and_memories` | 26,516 | Management frames, CSR, SRAM and load interlocks |
| `dual_core_and_trace` | 18,501 | Two cores, streams and trace readback |
| `step_pause_fifos_and_resume` | 7,823 | Halted loads, pause and resume |
| `arbitration_and_rearm` | 515,925 | B-01 bursts, forwarding, STOP and RE-ARM |
| `alu_pins_waits_and_faults` | 23,631 | Arithmetic, pin operations, fault and IRQ priority |
| `timeouts_events_and_crc` | 23,951 | Bounded waits, events, width and reflection |
| `concurrent_traffic` | 21,781 | Host, both cores and live capture |
| `selected_during_reset` | 791 | CS_N qualification and PING |
| `unbounded_evt_csr_timeout` | 6,709 | 4,110 active wait clocks and CSR change |
| `uart_8n1` | 105,917 | Both rates, RX ±1% |
| `spi_master_modes` | 84,996 | Four modes at 1, 2 and 4 MHz |
| `spi_slave_modes` | 41,548 | Four modes with 1/2/4 MHz and 100 kHz |
| `i2c_repeated_start_and_stretch` | 66,784 | Repeated START, 197-clock stretch and three NACK sites |
| `autonomous_uart_spi_bridge` | 19,613 | Four transactions without host intervention |
| `usb_ls_tx_and_dual_core_loopback` | 124,060 | NRZI, stuffing, CRC5/16 and loopback |
| `usb_ls_rx_skew_and_bad_crc` | 135,896 | Two packet classes, ±1.5% skew, corrupted CRC |
| `spi_slave_abort` | 29,488 | Early CS, MISO release and recovery |
| `bridge_idle_boundary` | 179,571 | Reads and writes after 4,095–4,106 idle clocks |
| `inline_arbitration` | 9,134 | Concurrent pin-level ALU and CRC checks |
| `inline_crc8_capture_and_glitch` | 274,350 | Relay, injection, ownership handoff and pin readback |

The retained run summary (`artifacts/gls_summary.json`) records
`cases` and `single_process.cases`. Raw simulation outputs are excluded
from the public tree. The [pin assertions](../test/test_protocols.py)
and [lockstep tests](../test/test.py) are included.

### B-01 — contention on single-port DMEM

An independent red-team test made four consecutive transitions coincide
with a host read. The earlier implementation returned `0x4AFE0081`
instead of `0xCAFE0081`. A 192-edge case lost the second write. The
old model reproduced both errors. The fix gives each valid host word
the port immediately, registers MISO and queues capture records.
The model keeps complete words independently of the RTL's compressed
queue. Both GLS modes also checked constants and every expected record.

| Edge train | Independent checks |
| --- | --- |
| 3, 4, 16, 512 | Read three copies of `0xCAFE0081` and check the full trace for each length. |
| 191, 192, 193 | Write and recover `0xA5390817` and `0x913257E0` during capture. |
| 512 with writes | Preserve three newer host words at addresses 0–2, check the remaining 509 records and automatic stop. |

Further cases cover queued and simultaneous writes at addresses 341 and
342, same-address read ordering, a saturated delta and a trigger during
contention. The driver uses 150 clocks between consecutive read headers.
The [rate proof and red-team controls](FORMAL.md#why-four-slots-preserve-time)
give the V2 proof bound of 144 clocks. The earlier V1 controls used a
legal 148-clock replay and an out-of-contract failure at 128 clocks.

### Same-edge clear

A separate gate replay drove the [step-643 stimulus](FORMAL.md) without
model or internal probes. With final control frames `03 01` and `03 41`,
both runs returned `26 04 01 08` from RD_STATUS and fault PC 1. IRQ_N
was low at edges 641, 648 and 649. UIO output and enable remained zero.

### One clock on the wire

The [timing diagram](images/wireforge_mitm_timing.svg) uses the recorded
`cases[].mitm` events. Cycle zero follows `Pins.boot`. Capture arms at
clock 4 using the pad sample at 2. Add 2 to the cumulative sum of
`delta + 1` to recover the original pad clocks. UIO0
is upstream. UIO1 and UIO2 share the downstream node.

| Case | Upstream → downstream | Tap low → release | Records | Upstream RX |
| --- | --- | --- | ---: | --- |
| Center | `D335FF50 → D335EF50` | 1445 → 1446 | 38 | 00 |
| One early | `D335FF50 → D335FF50` | 1444 → 1445 | 38 | 00 |
| One late | `D335FF50 → D335FF50` | 1446 → 1447 | 38 | 00 |
| Other header | `D235FF0E → D235FF0E` | None | 32 | 00 |
| Other header, bad CRC | `D235FF0F → D235FF0F` | None | 28 | 01 |

At clocks 1445 and 1446 the center case records `(delta,pins)` of
`(287,1)` and `(0,7)`. The downstream checksum fails while the upstream
check passes. The original checksum byte was forwarded unchanged.

USB-LS TX ends each of four test frames with 64 clocks of SE0 and 32
clocks of J. For IN and DATA0, RX returns `00` at each tested rate offset
and `02` for the nominal-rate CRC corruption. These are packet-level
tests. USB enumeration and electrical compliance remain untested.

## V1 to V2 audit and post-freeze challenges

| Failure | Regression and correction |
| --- | --- |
| UART–SPI bridge silently issued the wrong write after 4,100 idle clocks | The first-byte wait rearms across 4,096-clock timeouts. Reads and writes pass across the entire 4,095–4,106 boundary sweep. |
| Early CS could leave the SPI slave driving MISO | The slave polls CS during a stalled byte, discards partial data and releases the bus. The 6,080-case phase sweep measured 7–48 clocks to release. Check turnaround before sharing a bus. |
| Unbounded `WAIT_EVT` age could wrap | Age saturates at 4095. The CSR-clear test and [step-4103 witness](FORMAL.md) cover return to bounded waits. |
| Inline sampling drifted from the intended center | The relay retimes to 64 clocks per cell. Four input periods (63.36, 64, 64.125, 64.64) × three offset positions plus two non-target cases pass. |
| Asynchronous paths reached functional logic | All 16 UI/UIO pins now use dedicated 2-FF chains. [OpenSTA](SIGNOFF.md) found zero direct paths to SRAM, cores, capture, CRC or outputs. |

The [post-freeze catalog](FLEXIBILITY.md) adds 23 programs to the original
11, totaling **34 images in 27 entries**. Run `p3-BcHOY5X8` matched both
RTL simulators cycle for cycle. The [four-act trace](demo/index.html)
contains two relayed frames in one capture, so the second target's sample
is at 3813. Record 56 contains `011F0001` and record 57 contains
`00000007`. The tap OE is asserted after absolute clock 139587. The pad
sample is low at 139588 and high at 139589.

## Timing simulation

Run `m5_v2-EwURoNAU` exercised a separate SDF workload matrix with zero
reported workload violations. The negative control gave `notifier=1` and
`Q=X` in all three corners. The four-phase input sweep included 2 ns of
flight time on UIO0. See the [delay and simulator limits](SIGNOFF.md#three-corner-sdf-timing-gls)
for SRAM adaptation and negative-limit clamps. The 16 post-freeze cases
are functional tests. No silicon, pad or board validation is implied.

## AI-Assisted Engineering Disclosure

AI tools participated in architecture exploration, RTL and firmware
implementation, the assembler and reference model, test generation,
proof harnesses, debugging, review and documentation. The independent
red-team pass used separate review and adversarial stimuli. Its claims
were checked against reproducible failures and frozen outputs. Reviewing
generated prose or counting passing tests alone cannot validate an ASIC.

Two failures changed how we evaluated generated work. First, RTL and model
agreed on the wrong clear priority. An independent SymbiYosys assertion
caught the step-643 fault. Second, the red team exposed B-01 in both
implementations. We added direct expected words, pin-level burst tests and
a proof from SPI timing through queue retirement. A 128-clock negative
control shows why the assumptions matter. The 2,101,400-clock comparison
remains useful for divergence, with those shared-error limits.

Pins-only mutation on both simulators and a deliberate gate inversion
test the ability to detect errors. Independent peers, CRC calculations,
timing probes and active-delay negative controls cover different failure
modes. Shared assumptions, untested sequences and physical I/O remain
limits. The [test guide](../test/README.md) separates local replay from
jobs requiring a routed export and PDK.

## Third-Party Licenses & Attributions

WireForge design and documentation are released under
[Apache-2.0](../LICENSE). The following Apache-2.0 sources retain their
original notices. The table identifies the upstream contributions and
the scope of adaptation.

| Source and credit | Files and use |
| --- | --- |
| [Ken Pettit, PRISM](https://github.com/kdp1965/ihp-um-janestreet-prism), © Ken Pettit | [odb_stripes.py](../odb_stripes.py) and [librelane_plugin_sram_pdn.py](../librelane_plugin_sram_pdn.py) derive from the macro stripe extension and PRISM PDN plugin via the Tiny Tapeout example. WireForge integrates an additional geometry-checked IR reporting step. |
| [Tiny Tapeout Verilog template](https://github.com/TinyTapeout/ttihp-verilog-template) | Adapted project scaffold, metadata, CI workflows, testbench and simulation build for the WireForge top and firmware tests. |
| [Tiny Tapeout CMOS5L SRAM example](https://github.com/TinyTapeout/ttihp-cmos5l-sram-example/tree/15ac9bc8560384d1ca7b24e5df0b7b82357d98db), Copyright (c) 2026 Tiny Tapeout B.V. | [src/sram_bb.v](../src/sram_bb.v) adapted to the 512 × 16 and 512 × 32 declarations. [Makefile](../test/Makefile), macro configuration and PDN integration follow the example. |
| [LibreLane](https://github.com/librelane/librelane), Copyright 2025 LibreLane Contributors. Adapted from [OpenLane](https://github.com/The-OpenROAD-Project/OpenLane), Copyright 2020-2022 Efabless Corporation | [src/pdn_cfg.tcl](../src/pdn_cfg.tcl) provides the single-layer grid used with the SRAM extension. |
| [IHP-Open-PDK](https://github.com/IHP-GmbH/IHP-Open-PDK/tree/e73adb4045731ddec21634146d536380057f6a26/ihp-sg13cmos5l/libs.ref/sg13cmos5l_sram/verilog), Copyright 2025 IHP PDK Authors | Unmodified [512 × 16 model](../test/sram_model/RM_IHPSG13_1P_512x16_c2_bm_bist.v). |
| IHP-Open-PDK, Copyright 2023 IHP PDK Authors | Unmodified [512 × 32 model](../test/sram_model/RM_IHPSG13_1P_512x32_c2_bm_bist.v) and [common behavioral core](../test/sram_model/RM_IHPSG13_1P_core_behavioral_bm_bist.v). |

Thanks to the Tiny Tapeout, IHP, Yosys, SymbiYosys, LibreLane, OpenROAD,
KLayout, Netgen, cocotb, Icarus and Verilator communities. External tools
and process libraries retain their upstream licenses.
