# WireForge V2 physical signoff

**Frozen implementation `m5_v2-wngI5hIV` · 48 MHz · IHP SG13CMOS5L · ISA v0.3.**
This report covers the 8×4 digital tile. The timing constraints, PDK
models and solver assumptions below define the scope. Fabrication, board
timing, package drop and analog metastability remain unmeasured.

| Evidence | Run | Result |
| --- | --- | --- |
| LibreLane and OpenSTA | `m5_v2-wngI5hIV` | Three corners pass under the specified input delays |
| [Formal and equivalence](FORMAL.md) | `m5_v2-zSiHUzhZ` | 1,432/1,432 DFFs and 364/364 observations |
| [Functional gates](VERIFICATION.md) | `m5_v2-iOYa8AwR` | 20/20 in each of two modes |
| Timing gates | `m5_v2-EwURoNAU` | 39/39 workloads |
| [Post-freeze functional gates](FLEXIBILITY.md) | `p3-BcHOY5X8` | 16/16 challenges |

## Physical identity

The [snapshot manifest](../scripts/m5_v2.json) pins the TT export. The NL is byte-identical to the final signal NL and the gate test input. The GDS is the final KLayout stream. The original SDFs reside in `runs/m5_v2/final/sdf/<corner>/tt_um_xioshark_wireforge__<corner>.sdf`.

| File | SHA-256 |
|---|---|
| Netlist | `355760909853ec1925964f623b26f5ccb91e42fa69c430ca0c549a14b71bf1ff` |
| GDS | `968b18e75dfc9098e2cba2a609fb464e268798e8814234676f9717a19d5c34f2` |
| LEF | `41210fbc1e1c09b6dcab1caa39e57146a16efb3aee253cbfe91cc1bf192aa1d7` |
| info.yaml | `848b405f0742f3c76706a2890f09c5ef6d01949bba278d3b11af9e197127c599` |
| nom_slow_1p08V_125C.sdf | `be8ce79cd01f3ba72633f45eaedeb6a6115d747b7052feb1ff74f6ca900455bb` |
| nom_typ_1p20V_25C.sdf | `74bfb497c62142b479c835b65e34065d907a34fcfeb857ec1a75b2f263c1c98d` |
| nom_fast_1p32V_m40C.sdf | `56dadec34295a2b3437e61a0f14a53a53a1269f8a86a682aa539b86808cca698` |
| inputs.sha256 | `54f084f48f89621da45284da47b25b1fe68aa47cdc6ce7f56b7e19e7dacd75cb` |
| outputs.sha256 | `0b40fdf471e78c1e714c7d235f6051f31c58874bdffa84785bba69d9322bf78a` |
| audit.sha256 | `acbae88a9e443f41a11162483e4c6949a6cb3c4bce37ff81838faa2cb90de084` |
| measurements.sha256 | `06f99cf82dd2c4aac0abb3542d4622163a75fd5e303f6162413619da6521848d` |
| config_merged.json | `0f55bcbfa9ce9d0f7b0a2b415cc4dd2bda34e2d686ec19eada85eacbe219a5ab` |
| metrics.json | `80767024871465057c883596e3d44f5d4f6014598e88866c28eaad184be2b241` |
| signoff.json | `290daa136c00a1102a0cd7df60d87f56d0ec1707645b41073e5fd11d57710781` |

LibreLane 3.1.0 image `sha256:7ef59cbef9f3285e519f94ae394147614e0cdf10c65f0b9635d98be2860e0830`,
IHP-Open-PDK `e73adb4045731ddec21634146d536380057f6a26` and tt-support-tools `c32fff6af67e5c959a4ffdd608e95bfa8bf3b199`.

The inventories cover 30 inputs, 5 exports and copies, 2 audit sources and
393 measurements. The design has 28,392 standard cells excluding 68,452
fill cells, including 1,432 rising-edge DFFs. Three SRAM macros bring the
total to 96,847 instances.

### Clock-tree fanout and configuration parity

A prior V2 candidate failed in every corner. The clock leaf
`clkbuf_leaf_11_clk_regs/X` drove eight registers plus an antenna diode,
exceeding its eight-load limit. The accepted run set
`CTS_SINK_CLUSTERING_SIZE=6` after TT config generation. This kept the
fanout limit intact. The setting now lives in [src/config.json](../src/config.json)
and the [driver](../scripts/dev172_harden.sh) no longer overrides it.

The original input manifest predates that promotion. Regeneration with the
same TT tools verified semantic equality of the merged configuration.
The [receipt checker](../scripts/check_v2_p2.py) reconstructs the old source
digest by removing exactly the promoted line, pins both driver revisions,
checks the original merged file by SHA-256 and compares all project keys
after removing the seven TT-generated fields. Hosted builds inherit this
setting from the repository. Compare export hashes for each rebuild.

## 48 MHz timing and CDC

Post-route OpenSTA replay used the routed NL, propagated clock, resolved SDC, nominal SPEF and four Liberty libraries per corner. The period was 20.830 ns. All values below are ns. The setup and hold columns show the worst slack across all endpoints. The settling columns show the worst stage 1 Q to stage 2 D setup slack for each bus.

| Corner | Setup | Hold | Cap / fanout / slew violations | UI settling | UIO settling | MISO min / max arrival |
|---|---:|---:|---|---:|---:|---:|
| nom_slow_1p08V_125C | +1.327591 | +0.484570 | 0 / 0 / 0 | +19.305761 | +19.344704 | 3.101384 / 3.615969 |
| nom_typ_1p20V_25C | +8.705813 | +0.212375 | 0 / 0 / 0 | +19.782932 | +19.807779 | 1.957748 / 2.306931 |
| nom_fast_1p32V_m40C | +12.705155 | +0.055690 | 0 / 0 / 0 | +20.039387 | +20.054943 | 1.331437 / 1.551150 |

Setup and hold TNS and violating endpoint counts were zero in every corner. No combinational loops, latches, falling-edge registers, filtered unannotated nets or timing exceptions. The slow limiting setup path starts at `imem1/A_DOUT[7]` and ends at `cores[1].core.age[3]`.

OpenSTA traversed all combinational fanout arcs, including disabled arcs, and required exactly one D endpoint per input and one per first-stage Q. All 16 inputs terminate only at `host.sync1_q[7:0]` and `uio_sync1_q[7:0]`. All 32 stage D pins are distinct. UI bits 1 and 2 use the stage-2 net aliases `capture.host_data[0]` and `host.deselect`. Zero direct paths reach DMEM, IMEM0, IMEM1, either core, capture, CRC or any output. The zero-min rerun reproduced the endpoint inventory and the explicit empty DMEM search.

| Corner | Bus | Nominal pad hold | Zero-min arrival range | Zero-min pad hold | Stage 1 → 2 hold |
|---|---|---:|---:|---:|---:|
| slow | UI | +2.858319 | 0.484548 … 0.763961 | -1.307681 | +0.644935 |
| slow | UIO | +2.946862 | 0.574332 … 0.765229 | -1.219139 | +0.617881 |
| typ | UI | +3.205424 | 0.300157 … 0.470773 | -0.960576 | +0.308505 |
| typ | UIO | +3.260762 | 0.356727 … 0.471841 | -0.905238 | +0.292924 |
| fast | UI | +3.393025 | 0.198250 … 0.310514 | -0.772975 | +0.120941 |
| fast | UIO | +3.429815 | 0.236296 … 0.310429 | -0.736186 | +0.111680 |

With the specified 4.166 ns input delay the worst pad hold is positive. Setting just the minimum input delay to zero produces **negative hold margins at the first stages**. UI and UIO bit 7 are the worst respective pads at each corner. This sensitivity experiment allows a transition near the sampling edge. The structural result confines that exposure to the first stage. Neither the digital sweep nor the settling slack establishes MTBF.

**16/16 unconditional 2-FF inputs.** Rounded slow settling slack is
+19.306 ns for UI and +19.345 ns for UIO. A synchronous sample at k
becomes available to logic at k+2. Neither bus has an input bypass.
[Structural checks](../tools/check_cdc.py) independently verify both
register stages after generic synthesis.

MISO has one registered source and nine route buffers. A DMEM request at
N returns a word at N+1. The earliest synchronized fall at N+3 can launch
the first bit. Allow two to three clocks for recognizing a physical SCLK
fall plus output delay, jitter, board flight and controller setup. Start
at 1 MHz. The ideal digital limit of 8 MHz leaves little physical margin.

## Layout and connectivity

| Gate | Final result |
| --- | --- |
| Global routing overflow, horizontal / vertical / total | 0 / 0 / 0 |
| Detailed routing DRC, antenna nets / pins | 0, 0 / 0 |
| KLayout GDS DRC | 328 rules, 0 markers |
| Netgen | MATCH, `Circuits match uniquely.` |
| NL vs powered NL | 96,847 instances, 75,447 non-power port connections, 0 differences |
| Magic extraction | 49 markers within 35 verified power gaps |
| SRAM terminals | VPWR 6/6, VGND 3/3 |
| Typical static worst IR drop | VPWR 0.204 mV, VGND 0.201 mV |
| Offline TT Precheck | 10/10 PASS |
| Hardening smoke GLS | 9/9 PASS |

**H-03 — DEF-extracted, hierarchical/black-box LVS.** Magic step 68
extracted SPICE from the step 57 DEF. Netgen step 70 compared against
the step 56 powered netlist with `-blackbox`. Both inputs matched their
final counterparts byte for byte. The separate NL/PNL comparison checked
instance names, types, signal connections and supply assignments. Flat
transistor-level LVS extracted from final GDS, Magic DRC and KLayout XOR
were outside this run.

### M-02 and M-03 — following the power nets

1. **Step 21, before extension.** `OpenROAD.GeneratePDN` reported
   `PSM-0069`. The 6,379 VPWR and 6,257 VGND counts sum to **12,636**.
   This historical metric carries forward in later summaries.
2. **Step 22, physical extension.** [Project.ExtendPowerStripes](../librelane_plugin_sram_pdn.py)
   runs [OpenDB stripe placement](../odb_stripes.py) on the 44.96 µm grid.
   Final DEF `SPECIALNETS` contains **58 stripes per net** including
   41 custom (2.81 µm wide) and 17 regular (2.10 µm wide). The two nets
   total **116 Metal4 stripes**. The [floorplan](images/wireforge_floorplan.svg)
   shows 11, 19 and 11 custom pairs across the three banks.
3. **Step 60, final connectivity.** The [IR report step](../scripts/sram_psm.py)
   checks macro power geometry against GDS and OpenDB. For the solver
   alone it removes obstruction gaps verified free of macro Metal4 and
   Via3 in a private database copy. DEF exports before and after match.
   No LEF edits, new power pins or stream-out changes were used to obtain
   connectivity. Final `irdrop.rpt` shows both nets connected, **9/9**
   SRAM terminals. The static tile estimates exclude package, shuttle
   distribution and dynamic drop.

The geometry review located every Magic extraction marker at an overlap
between a full-height supply stripe and a verified empty macro gap. They
remain disclosed separately from the clean KLayout DRC result.

## Three-corner SDF timing GLS

**39/39 workloads passed** on the frozen export in `m5_v2-EwURoNAU`.
Each corner ran one cocotb simulation with 13 checked workloads, 140,865 clocks at 20,833 ps, using the MAX SDF triplet values for that PVT. The local timing receipts include per-case clocks, the reconstructed MISO chain, histograms, warning counts, model and SDF hashes, and control measurements.

### Negative control

Before running transactions, an isolated chain reused the MISO DFF, clock buffer and a real clock-root interconnect delay record, with the wire source reconnected to Q. All three delays were 0 ps without annotation. With annotation each chain produced the delays below and a single deliberate setup violation on a falling D before the next rising clock. Each violation toggled the notifier and drove Q to X.

| Corner | Setup / hold (ps) | D lead (ps) | CLK→Q / wire / buffer (ps) | Violations | Notifier / Q |
|---|---:|---:|---:|---:|---|
| slow | 182 / -52 | 148 | 340 / 200 / 200 | 1 | 1 / X |
| typ | 113 / -35 | 90 | 220 / 140 / 130 | 1 | 1 / X |
| fast | 68 / -22 | 56 | 140 / 120 / 100 | 1 | 1 / X |

### Clock to MISO and SRAM delays

Both management speeds produced 25 rising and 25 falling MISO samples per corner per speed. The bench measured `clk → uo_out[0]` at the digital ports. The slowest raw SDF sum is the sum of the routed late cell and interconnect delays. OpenSTA additionally applies a 5% late derate. The last column is the measured maximum times 1.05 minus the STA maximum. The PDK precision is 10 ps per element. Rounded differences are −4.0 / −28.4 / +2.9 ps for slow / typical / fast.

| Corner | Measured rise / fall at both speeds (ps) | Raw SDF rise / fall (ps) | Clock root wire (ps) | DMEM bit 0 rise / fall (ps) | STA max (ns) | Adjusted delta (ps) |
|---|---:|---:|---:|---:|---:|---:|
| slow | 3440 / 3310 | 3442 / 3320 | 200 | 6480 / 6360 | 3.615969 | -3.969 |
| typ | 2170 / 2070 | 2197 / 2104 | 140 | 3870 / 3800 | 2.306931 | -28.431 |
| fast | 1480 / 1430 | 1476 / 1435 | 120 | 2380 / 2340 | 1.551150 | +2.850 |

### Workload matrix

| Workload | Slow | Typical | Fast |
|---|---|---|---|
| `management_1` | PASS | PASS | PASS |
| `management_4` | PASS | PASS | PASS |
| `uart_tx` | PASS | PASS | PASS |
| `uart_rx` | PASS | PASS | PASS |
| `bridge` | PASS | PASS | PASS |
| `capture` | PASS | PASS | PASS |
| `slave_0` | PASS | PASS | PASS |
| `slave_1` | PASS | PASS | PASS |
| `slave_2` | PASS | PASS | PASS |
| `slave_3` | PASS | PASS | PASS |
| `inline_-1` | PASS | PASS | PASS |
| `inline_0` | PASS | PASS | PASS |
| `inline_1` | PASS | PASS | PASS |

- Both SPI rates returned `WF` and read back `A55A3CC2 1234ABCD` from DMEM. UART TX sent `55A3` and RX decoded `A55A`. The autonomous bridge returned `9600 96A5 96A5 96FF`.
- UART RX, bridge and capture used source phase offsets 0, 5208, 10416 and 15625 ps relative to the rising clock. The model added 2000 ps flight time on UIO0 and another 370 ps on other wires. Each corner exercised 64, 75 and 24 phased changes respectively and captured all 24 expected samples in order.
- Slave modes 0–3 each handled a normal transfer, mid-byte abort, release and recovery. The CRC-8 relay's one-clock pulse at 1445 changed `D335FF50` to `D335EF50`. Pulses at 1444 and 1446 left the sampled frame intact.

### Simulator boundaries

Icarus 14.0 devel `s20260301-1810-g6ec4c4148-dirty` used native `$sdf_annotate` with `-g2012 -gspecify -ginterconnect -Tmax`. `FUNCTIONAL` was absent from the timed build. In `sdf/m5_v2-compat-u57HMBzZ` the unmodified SRAM wrappers caused 36 Icarus elaboration errors (`$setuphold data must be a local scalar logic or bit signal`). Verilator 5.055 `--lint-only --timing -Wwarn-SPECIFYIGN` explicitly ignored both specify blocks and `$sdf_annotate` and reported BLKANDNBLK on the UDP model. The compatibility experiment was separate from the annotated workloads.

The [adapter](../scripts/sdf_timing.py) leaves the routed netlist, PDK files, UDP, standard cells and SRAM core unchanged. It creates simulator-only SRAM views with scalar setup/hold events, delayed pins and per-bit output paths. The SDF view renames the corresponding pins and removes duplicated SRAM COND lookup qualifiers. The Verilog reference-event guards remain. The bit-mask guard uses W_ACCESS in Verilog versus RW_ACCESS in SDF. All numeric triplets and record counts are preserved.

Each file contains 62,816 IOPATHs and 47,390 INTERCONNECTs. All 47,390 interconnect handles were created. The loader matched source lines for 3,356 SETUP, 3,356 HOLD, 1,432 RECOVERY, 1,432 REMOVAL and 4,302 WIDTH records in each corner. There were **0 reported workload timing violations**. Per corner Icarus clamped 311 negative SRAM setup and 1,432 negative removal limits to zero and emitted 328 warnings for zero/zero SRAM checks. BIST was disabled and standard-cell asynchronous reset pins were tied inactive. Delay probes and notifier controls demonstrate active paths. These simulations cannot validate every timing aperture or predict metastability. OpenSTA governs the signoff margins.

## Rechecking the measurements

A public checkout supports `python3 -B formal/check.py` and the
[release audit](../scripts/release_audit.sh). With the original local
P2 receipts and verification archive, run `python3 -B scripts/check_v2_p2.py`.
The checks bind frozen inputs, netlist, GDS, LEF, formal archive, functional
GLS XML and timing files to their recorded digests. They do not rerun PnR.

Inside the retained implementation directory, the [signoff checker](../scripts/check_signoff.py)
uses `python3 -B scripts/check_signoff.py --tag m5_v2` with the matching
tool environment, `runs/m5_v2/final` and `audit` reports. The
[functional](../scripts/dev172_gls.sh) and [SDF](../scripts/dev172_sdf_gls.sh)
runners require the archived implementation and PDK on the configured build
host. Fresh runs produce separate evidence. Preserve the frozen receipts
when comparing results. [Hosted CI](https://github.com/Xio-Shark/wireforge-asic/actions)
is scoped to each pushed revision.
