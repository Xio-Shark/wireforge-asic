# Physical sign-off at 48 MHz

**Offline result for `m4_final-ngxkviv8` — PASS under the routed constraints.**
The design uses IHP SG13CMOS5L, an 8 × 4 tile outline and a 20.83 ns STA
period. The [formal receipt](../formal/result.json) identifies this pair of
outputs. The full layout and routed reports are separate build products.

| Frozen output | SHA-256 |
| --- | --- |
| `tt_um_xioshark_wireforge.v` | `d0a851205c19e3bfac814e300b2f7ba17455d9efcda5b74b121c6754dd39efec` |
| `tt_um_xioshark_wireforge.gds` | `0301dfdbe60eb7aaa089e6d3512e7b8267c8fe058cb0f69c73c045c05ea3afe8` |

| Build input | Frozen version |
| --- | --- |
| LibreLane | 3.1.0 |
| IHP-Open-PDK | `e73adb4045731ddec21634146d536380057f6a26` |
| tt-support-tools | `c32fff6af67e5c959a4ffdd608e95bfa8bf3b199` |
| Design | [RTL](../src/project.v), [configuration](../src/config.json), [PDN](../src/pdn_cfg.tcl) |

## Timing closure

Independent [OpenSTA replay](../scripts/signoff_sta.tcl) used the final
netlist, propagated clocks, each corner's resolved SDC and nominal SPEF.
Worst slack below is signed, in ns. The audit found zero setup, hold,
capacitance, fanout or slew violations at each corner. Negative slack
totals were zero. There were no timing exceptions, combinational loops
or remaining unannotated nets after filtering.

| Corner | Setup | Hold | Critical setup path |
| --- | ---: | ---: | --- |
| `nom_slow_1p08V_125C` | +2.602642 | +0.514486 | `imem1/A_DOUT[7]` → core 1 fault PC bit 7 |
| `nom_typ_1p20V_25C` | +9.514284 | +0.233499 | `imem1/A_DOUT[7]` → core 1 fault PC bit 7 |
| `nom_fast_1p32V_m40C` | +12.205967 | +0.066515 | `uio_in[7]` → `dmem/A_BM[0]` |

The critical fast hold path runs from `capture.drain_addr[8]` to
`dmem/A_ADDR[8]`. Final metrics report 27,982 standard cells, 315,584 µm²
of standard-cell area and 1,192,060 µm of routing. There are 1,418
positive-edge DFFs, zero negative-edge registers and three synchronous
SRAMs. The all-instance count below includes physical-only cells.

### H-01 — direct input timing

The sign-off SDC applies **4.1660 ns** to both minimum and maximum UIO
arrival. A separate sensitivity run changed only the minimum to zero on
all eight UIO inputs. The table shows worst hold slack in ns.

| Corner | Through capture to DMEM | All UIO → DMEM | UIO → any endpoint |
| --- | ---: | ---: | ---: |
| Slow | +2.223128 | +2.223128 | +0.392414 |
| Typical | +1.230278 | +1.230278 | +0.101663 |
| Fast | +0.653815 | +0.653815 | **−0.073426** |

The limiting endpoint in all three sensitivity runs is
`uio_in[1] → cores[0].core.flags[0]` (`_27351_/D`). DMEM stays positive.
Direct UIO and bypassed AUX require controlled launch phase, propagation,
skew and jitter. STA gives no assurance against metastability for arbitrary
asynchronous traffic. Use the two-flop path on `AUX_IN[3:0]` for asynchronous
levels. See the [input contract](ISA.md) for the per-bit bypass control.

### H-02 — management read timing

Tracing `uo_out[0]` back through nine non-inverting buffers or delay cells
reaches only `_26946_/Q` (`host.miso_q`). There is no combinational SRAM
or input path to the pin. These maximum arrival times include the clock
tree and output data path from the launching chip edge.

| Corner | MISO arrival (ns) | Setup (ns) | Hold (ns) |
| --- | ---: | ---: | ---: |
| Slow | 3.359556 | +13.054443 | +6.802639 |
| Typical | 2.132066 | +14.281933 | +5.733301 |
| Fast | 1.428669 | +14.985331 | +5.144997 |

For a DMEM request at N, the host latches the macro or forwarded word at
N+1. The earliest synchronized SCLK fall at N+3 can launch the first bit.
A physical falling edge takes two to three chip clocks to recognize.
At 8 MHz its 62.5 ns half-period can be consumed by synchronization alone,
before output arrival, board delays, host setup and jitter. **8 MHz is
the ideal digital simulation limit. Start at 1 MHz on a board** and
measure both setup and hold at the host before increasing the rate.

## Layout and connectivity

| Gate | Final result |
| --- | --- |
| Global routing overflow, horizontal / vertical / total | 0 / 0 / 0 |
| Detailed routing DRC, antenna nets / pins | 0, 0 / 0 |
| KLayout GDS DRC | 328 rules, 0 markers |
| Netgen | MATCH, `Circuits match uniquely.` |
| NL vs powered NL | 97,004 instances, 74,723 non-power port connections, 0 differences |
| Magic extraction | 49 markers within 35 verified power gaps |
| SRAM terminals | VPWR 6/6, VGND 3/3 |
| Typical static worst IR drop | VPWR 0.147 mV, VGND 0.123 mV |
| Offline Tiny Tapeout Precheck | 10/10 |
| Baseline functional GLS | 7/7, 638,510 lockstep clocks, 0 mismatches |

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

## Rechecking the measurement

From the root of the retained hardening snapshot with its PDK and tool
environment, `python3 scripts/check_signoff.py --tag m4_final` checks the
saved reports. The four manifests cover 28 inputs, 5 outputs, 2 audit files
and 216 measurements, **251/251** verified. The [checker](../scripts/check_signoff.py)
requires the run directory, including `runs/m4_final/final` and `audit`.
A source checkout alone supports the [offline proof receipt](FORMAL.md)
and [local regression](../test/README.md).

The [full functional GLS](VERIFICATION.md) subsequently ran 15/15 tests
in both modes on this netlist, with no SDF. Official GitHub Actions,
hosted Precheck on the submitted GDS, SDF timing simulation and hardware
measurements are separate acceptance steps. Compare hashes after any
rebuild and repeat the affected verification for changed outputs.
