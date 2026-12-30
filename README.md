# WireForge

**One frozen 8×4 ASIC listens to an unknown wire, hot-loads two programs without reset,
then relays frames, checks CRC-8 and changes one bit with a single-clock pulse.**
On-chip SRAM records exactly what changed. All four acts ran on the same routed
netlist as **16 post-freeze protocol challenges**. The complete catalog has
**34 firmware images across 27 entries**.

[Interactive 4-Act Waveform Explorer](docs/demo/index.html) ·
[Post-Freeze Flexibility Report (16 Unknown Protocols)](docs/FLEXIBILITY.md)

![Four acts on the frozen gate netlist. A one-clock low changes FF to EF only at sample 3813.](docs/images/wireforge_4act_demo.svg)

**Try the counterexample.** Open [the explorer](docs/demo/index.html) locally with
`trace_data.js` beside it, or serve `docs/` as static files. Select Act 3 and move
the tap one clock early or late. All three trials produced a pulse. Only one
changed the sampled frame. In Act 4, select DMEM address 56 to see the upstream
line stay high as the downstream node falls. The 90-second tour uses all 308,297
recorded clocks in a lossless trace, with no network requests.

[Datasheet](docs/info.md) · [Architecture](docs/ARCHITECTURE.md) ·
[ISA v0.3](docs/ISA.md) · [Original firmware](programs/README.md) ·
[Post-freeze sources](programs/post_freeze/) · [Tools](tools/README.md) ·
[Verification](docs/VERIFICATION.md) · [Formal](docs/FORMAL.md) · [Signoff](docs/SIGNOFF.md)

## How the four acts work

1. **Listen.** With both cores halted, capture writes 42 edge records to DMEM.
   The host computes the GCD of the inter-edge gaps and samples eight bits
   after each start. Both headers decode to `0xD3` at 64 clocks/bit. The
   inference assumes clean, idle-high, integer-clock NRZ and repeated framing.
2. **Hot-load.** At 1 MHz, management SPI writes a 53-word relay and an
   8-word tap, assigns pins and configures CRC and capture. Both cores start
   with one control byte. The host stays off the wire through both frames.
3. **Relay.** Frame 1, `D235FF0E`, passes intact. The second header triggers
   the tap. The input CRCs pass, yet the receiver reads `D335EF50` in place
   of `D335FF50` at center alignment. The original CRC byte remains.
4. **Read back.** SPI returns 70 words. Packed inputs change `7 → 1 → 7`
   at active clocks 3813 and 3814. The two offset controls are separate
   gate runs in the same trace. The digital receiver samples once per bit.

## What stays fixed

Jane Street ASIC competition · Tiny Tapeout · IHP SG13CMOS5L · 48 MHz · 4 KiB SRAM

Two 16-bit cores each have a private 512×16 instruction SRAM and a 24-bit
deadline timer. A word enqueued with `XPUT` at N is available to `XGET` at
N+1. Shared resources include four events, programmable CRC and 512×32 DMEM.
Host words get the port first. A four-entry queue preserves capture timestamps
while writes wait. Each emulated protocol runs in firmware. The fixed Mode 0
SPI port manages the chip.

![Dual-core architecture and unconditional input synchronizers](docs/images/wireforge_arch.svg)

The [11 original images](programs/README.md) cover UART, four-mode SPI,
I²C, USB low-speed packets, a UART–SPI bridge and a single-frame injector.
The [23 additional images](docs/FLEXIBILITY.md#catalog-and-peer-checks)
include CAN, HDLC, SWD, JTAG, I²S, Manchester and the two-frame relay.
The largest new program uses 101/512 words. “Unknown” means specified after
freeze. Only the four-act exercise infers timing and a header from a recording.

## Evidence for the frozen design

[Snapshot](scripts/m5_v2.json) `m5_v2-wngI5hIV` · routed netlist SHA-256
`355760909853ec1925964f623b26f5ccb91e42fa69c430ca0c549a14b71bf1ff`

| Check | Measured result |
| --- | --- |
| [Three-corner STA](docs/SIGNOFF.md) | Slow setup **+1.327591 ns**, fast hold **+0.055690 ns**, cap/fanout/slew violations 0/0/0 |
| OpenSTA CDC | 16/16 unconditional 2-FF inputs. Slow UI/UIO settling +19.306 / +19.345 ns. Zero direct pad paths to SRAM, cores, capture, CRC or outputs |
| Implementation | 28,392 standard cells excluding fill, 1,432 rising-edge DFFs, 3 SRAMs |
| Physical | KLayout DRC 0 across 328 rules, Netgen LVS MATCH, NL/PNL 96,847 instances with 0 differences |
| [Power grid](docs/images/wireforge_floorplan.svg) | 9/9 SRAM terminals. Typical static VPWR / VGND drop 0.204 / 0.201 mV |
| Offline TT Precheck | **10/10 PASS** on `m5_v2` |
| [Formal](docs/FORMAL.md) | 233 safety assertions passed BMC and unbounded induction. 70/70 covers |
| [Gate equivalence](formal/result.json) | 1,432/1,432 DFFs, 364/364 observations, 0 unresolved. ABC-free SAT 2/2 UNSAT and both negative controls passed |
| [Toolchain and RTL](docs/VERIFICATION.md) | 529 Python tests, 20/20 core + 16/16 post-freeze on Icarus and Verilator |
| Fuzz and mutation | 2,101,400 clocks, 0 mismatches. Pins only **47/47 (100.00%)** on each simulator |
| Functional GLS | 20/20 core cases in both modes, 1,716,985 clocks each. 16/16 post-freeze, 2,532,455 clocks |
| [Three-corner SDF GLS](docs/SIGNOFF.md#three-corner-sdf-timing-gls) | 39/39 workloads, 47,390 interconnects and 140,865 clocks per corner, 0 reported workload violations |

[GitHub Actions](https://github.com/Xio-Shark/wireforge-asic/actions) automatically
runs `docs`, `test`, `gds`, `precheck` and `gl_test` on every push to `main`.
Check the run and export hashes for the revision being judged.

These are pre-silicon results. The zero-minimum-input-delay experiment exposes
negative first-stage hold margins. Synchronizer settling slack alone cannot
establish MTBF. Start management SPI at 1 MHz and measure board margins.
USB coverage ends at packets. Analog pulse recovery and electrical compliance
remain unmeasured.

## Defects Found & Fixed

| Found by | Failure and correction |
| --- | --- |
| V1 formal, [step 643](formal/ownership.vcd.gz) | Clearing an old fault masked a new ownership fault. New causes now win. |
| V1 red team, [B-01](docs/VERIFICATION.md#b-01--contention-on-single-port-dmem) | Capture could corrupt a host read or lose a write. Host grant is immediate and capture writes queue. |
| V2 idle sweep | At 4,100 idle clocks the bridge could silently write the wrong SPI word. The first-byte wait now rearms across timeouts. |
| V2 early CS | A partial SPI slave transfer could leave MISO driving a shared bus. Firmware discards the byte and releases the pin within 48 clocks in the abort sweep. |
| V2 long wait | Unbounded `WAIT_EVT` could wrap its age. Saturation preserves timeout behavior when bounded mode returns. |
| V2 clock drift | The relay now samples and retimes on a 64-clock grid. Four source periods and three tap positions test centering. |
| V2 CDC review | Direct input paths were removed. All 16 inputs feed dedicated two-flop chains unconditionally. |

## Reproduce locally

With the [test dependencies](test/README.md) and `TT_SUPPORT_TOOLS` set,
run `bash scripts/release_audit.sh`. It checks the public files, reconstructs
the original trace digest, checks formal evidence and runs both pins-only
RTL suites. Fresh gate simulation requires the matching PDK and export.
See the [assembler and RP2350 driver](tools/README.md) to try another image.

## Authorship and licensing

Read the [AI-assisted engineering disclosure](docs/VERIFICATION.md#ai-assisted-engineering-disclosure)
and [third-party credits](docs/VERIFICATION.md#third-party-licenses--attributions).
Design and documentation are released under [Apache-2.0](LICENSE).
