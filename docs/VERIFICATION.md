# Verification record

**Target** — [`m4_final-ngxkviv8`](SIGNOFF.md), IHP SG13CMOS5L, 48 MHz
nominal, 20.83 ns simulation period. [Formal run `m4-gMnyN5az`](FORMAL.md)
and post-route GLS run `m4_final-W6Us2ROP` refer to the same physical pair.

| Frozen output | SHA-256 |
| --- | --- |
| `tt_um_xioshark_wireforge.v` | `d0a851205c19e3bfac814e300b2f7ba17455d9efcda5b74b121c6754dd39efec` |
| `tt_um_xioshark_wireforge.gds` | `0301dfdbe60eb7aaa089e6d3512e7b8267c8fe058cb0f69c73c045c05ea3afe8` |

## What each test can see

| Layer | Outcome | Observation |
| --- | --- | --- |
| Python toolchain | 324 passed | Encoding, model, driver and firmware peers |
| Differential RTL | 2,081,600 clocks, 0 mismatches | Output values and enables every edge, SPI snapshots |
| Clean RTL | 15/15 | Seven lockstep and eight firmware tests |
| SymbiYosys | 7 safety groups, 65/65 covers | Induction plus directed witnesses and a separate 650-step regression |
| Routed equivalence | 1,418/1,418 DFFs, 364/364 observations | Reset and one-step SAT queries at SRAM boundaries |
| Baseline GLS | 7/7, 638,510 clocks | Golden pin comparison |
| Full GLS, each mode | 15/15, 1,307,117 clocks | Baseline plus 668,607 firmware clocks, no SDF |

### Differential campaign

[The fuzzer](../tools/fuzz.py) used seed `0x5746` and 100 program pairs.
The 100,000 random clocks are part of 509,200 active clocks. Reset and
SPI programming bring the full comparison to 2,081,600. The fixture also
checked 200 status and 1,000 CSR snapshots. Each core exercised all 16
opcodes, 18/18 branch outcomes and all four fault bits. These are counts
from the model during lockstep, not RTL structural coverage.

### Mutation testing

[The runner](../tools/mutate.py) compiles isolated, single-fault RTL copies
and requires a clean 15-test control. A targeted assertion failure can
kill a mutant early. Survivors must face the full suite. Compile failures,
timeouts and simulator errors are separate from kills.

| Simulator | Observation mode | Killed | Survived | Errors | Waived |
| --- | --- | ---: | ---: | ---: | ---: |
| Verilator 5.046 | Pins and internal probes | 43/43 | 0 | 0 | 0 |
| Icarus 13.0 | Pins and internal probes | 43/43 | 0 | 0 | 0 |
| Verilator 5.046 | External pins only | 42/43 | 1 | 0 | 0 |
| Icarus 13.0 | External pins only | 42/43 | 1 | 0 | 0 |

**`H04-cs-reset` stays in the denominator.** It changes the reset value of
the second CS_N synchronizer stage from one to zero. Probes detect this
immediately. In the pin tests there is no SCLK edge before stage two
takes the correct idle value. Neither pin-only run detected the change.
Equivalence of this mutant has not been proved.

An earlier pin-only run also missed arithmetic and CRC mutants. Directed
[pin tests](../test/test_protocols.py) now expose subtraction and compare
carry via branch-dependent FIFO bytes and simultaneous CRC writes via
readback. A blocked IMEM overwrite is checked by reading the original word
after core reset. The reported scores use the runner's targeted-first
policy. Forcing every test on a faulty design can encounter an unknown
output in Icarus before a targeted check runs.

## Two ways to run the routed netlist

Both runs used Icarus 14.0, cocotb `2.1.0.dev0+41564633`, seed 22342,
the routed netlist, functional PDK cells and the three matched SRAM
models. Design RTL was excluded. There was no SDF annotation. The
[simulation guide](../test/README.md) gives the build inputs.

- **A — isolated cases.** Eight workers scheduled 15 separate processes,
  with individual builds and XML results. The recorder collected assembly
  parameters, USB line levels and captured SPI words.
- **B — one process.** One compilation and one `vvp` ran the two unfiltered
  test modules. There was no extra SRAM clearing between tests. Matching
  results in this order do not establish independence under all permutations.

Each row below passed in both modes with the same clock count. There
were zero failures, errors and skips. The first seven cases are the
baseline subset. Counts are per run and must not be added across modes.

| Test | Clocks | Check |
| --- | ---: | --- |
| `host_and_memories` | 26,516 | Management frames, CSR, SRAM and load interlocks |
| `dual_core_and_trace` | 18,885 | Two cores, streams and trace readback |
| `step_pause_fifos_and_resume` | 7,823 | Halted loads, pause and resume |
| `arbitration_and_rearm` | 515,927 | B-01 bursts, forwarding, STOP and RE-ARM |
| `alu_pins_waits_and_faults` | 23,627 | Arithmetic, pin operations, fault and IRQ priority |
| `timeouts_events_and_crc` | 23,951 | Bounded waits, events, width and reflection |
| `concurrent_traffic` | 21,781 | Host, both cores and live capture |
| `uart_8n1` | 105,917 | Both rates, RX ±1% |
| `spi_master_modes` | 84,996 | Four modes at 1, 2 and 4 MHz |
| `spi_slave_modes` | 26,988 | Four modes with 6, 12 and 24 clocks per half-period |
| `i2c_repeated_start_and_stretch` | 66,480 | Repeated START, 197-clock stretch and three NACK sites |
| `autonomous_uart_spi_bridge` | 19,613 | Four transactions without host intervention |
| `usb_ls_tx_and_dual_core_loopback` | 124,060 | NRZI, stuffing, CRC5/16 and loopback |
| `usb_ls_rx_skew_and_bad_crc` | 135,896 | Two packet classes, ±1.5% skew, corrupted CRC |
| `inline_crc8_capture_and_glitch` | 104,657 | Relay, injection, ownership handoff and pin readback |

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
distinguish a legal 148-clock replay, the 144-clock proof bound and an
out-of-contract failure at 128 clocks.

### Same-edge clear

A separate gate replay drove the [step-643 stimulus](FORMAL.md) without
model or internal probes. With final control frames `03 01` and `03 41`,
both runs returned `26 04 01 08` from RD_STATUS and fault PC 1. IRQ_N
was low at edges 641, 648 and 649. UIO output and enable remained zero.

### One clock on the wire

The [timing diagram](images/wireforge_mitm_timing.svg) uses the recorded
`cases[].mitm` events. Cycle zero follows `Pins.boot`. Capture arms at
clock 4. Adding `delta + 1` per record gives the sample clocks. UIO0
is upstream. UIO1 and UIO2 share the downstream node.

| Case | Upstream → downstream | Tap low → release | Records | Upstream RX |
| --- | --- | --- | ---: | --- |
| Center | `D335FF50 → D335EF50` | 1415 → 1416 | 38 | 00 |
| One early | `D335FF50 → D335FF50` | 1414 → 1415 | 38 | 00 |
| One late | `D335FF50 → D335FF50` | 1416 → 1417 | 38 | 00 |
| Other header | `D235FF0E → D235FF0E` | None | 32 | 00 |
| Other header, bad CRC | `D235FF0F → D235FF0F` | None | 28 | 01 |

At clocks 1415 and 1416 the center case records `(delta,pins)` of
`(287,1)` and `(0,7)`. The downstream checksum fails while the upstream
check passes. The original checksum byte was forwarded unchanged.

USB-LS TX ends each of four test frames with 64 clocks of SE0 and 32
clocks of J. For IN and DATA0, RX returns `00` at each tested rate offset
and `02` for the nominal-rate CRC corruption. These are packet-level
tests. USB enumeration and electrical compliance remain untested.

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
control shows why the assumptions matter. The 2,081,600-clock comparison
remains useful for divergence, with those shared-error limits.

We tested the tests with 43 mutations, retained the pin-only survivor,
and challenged equivalence with an inverted gate. The routed comparison
covered all 1,418 DFFs. Two 15/15 functional GLS runs then exercised the
same netlist with actual firmware loads. These checks constrain specific
failure modes. They leave timing assumptions, host phase, physical I/O
and untested sequences open. Official GitHub Actions, SDF simulation and
board measurements require independent evidence.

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
