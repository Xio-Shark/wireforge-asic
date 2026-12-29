# WireForge ISA v0.2 toolchain

[The P7A contract](../docs/ISA.md) defines the wire formats, instruction
semantics and timing. Track B provides the assembler (`asm.py`), cycle model
(`golden.py`), MicroPython driver (`host_rp2350.py`) and [regressions](test_toolchain.py).

## Track B quick start

Use Python 3.10+ on the development machine. Run from the repository root.

```sh
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest tools/ -v
python3 tools/asm.py programs/uart_tx.asm --core1 programs/uart_rx.asm -D PERIOD=417 -f all -o tools/uart
python3 tools/asm.py -d tools/uart.imem1.bin
```

The prefix produces `.imem0` and optionally `.imem1` with extensions
`.hex` (one word per line), `.bin` (MSB first) and `.py` (a Python list literal).
Images contain only the assembled words, starting at PC 0. The 512-word limit
applies to each core separately. Each source must declare every `-D` override.

```python
from pathlib import Path
from tools.asm import assemble, disassemble
from tools.golden import GoldenModel

image = assemble(Path("programs/uart_tx.asm").read_text(), {"PERIOD": 48})
assert assemble(disassemble(image)) == image
chip = GoldenModel()
chip.set_ownership(0x01, 0x00)
chip.imem[0][:len(image)] = image
chip.cores[0].tx.append(0x55)
chip.control(1)
for _ in range(520):
    uo_out, uio_out, uio_oe = chip.step(0x0C, 0)
```

### Assembly syntax

Mnemonics and symbols are case insensitive. Use comma-separated operands,
`R0` through `R3`, decimal, hex or binary literals with optional `#`, labels
such as `again:`, and comments starting with `;` or `//`. A leading `#` on
its own line also starts a comment. Use `.equ NAME, value` for constants.
Forward references and integer `& | ^ >>` expressions are supported.
Branch conditions and wait modes take the symbolic names in [ISA §4](../docs/ISA.md).

| Syntax | Meaning |
| --- | --- |
| `MOVI Rd, imm9[, hi]` | `hi=1` replaces bits 15..7, preserving bits 6..0 |
| `SHOUT_LSB Rd, pin[, dir[, od]]` | All six SHIFT_PIN forms accept the same trailing fields, each defaulting to 0 |
| `BSWAP Rd[, reverse]` | 0 swaps bytes, 1 reverses the low byte |
| `CRC_FEED_BIT R2` or `CRC_FEED_BIT #1` | Register bit 0 or an immediate bit |
| `DM_LD_LO Rd[, inc]`, `DM_ST_HI Rs[, inc]`, `TIM_RD Rd[, high]` | Optional bit defaults to zero |
| `WAIT_EVT id[, to]`, `WAIT_PIN mode, pin[, to]` | Timeout in 16-clock units. Zero defaults to 4096 clocks. `SYS_CFG[9]` lets only zero-timeout event waits run indefinitely |
| `.word 0xNNNN` | Preserve all bits of a noncanonical or unassigned encoding |

The disassembler retains padding and ignored fields across all 65,536 words.
Only trailing zero defaults are omitted. In `SHOUT_LSB R0, 2, 0, 1` the
explicit zero keeps the open-drain bit in position. Single-ended shifts ignore
`dir`. `SHOUT_DIFF` uses `pin` for D+ and `pin+1` for D−.

```asm
SHOUT_DIFF R0, 2        ; shift right, send bit 0
SHOUT_DIFF R0, 2, 1     ; shift left, send bit 7
SHOUT_DIFF R0, 2, 0, 1  ; SE0
SHOUT_DIFF R0, 2, 1, 1  ; Hi-Z
SHIN_DIFF R1, 2         ; shift raw D+ (USB-LS J=0, K=1) or flag SE0/SE1
```

### Lockstep interface

Call `chip.step(ui_in, uio_in, rst_n=True)` once per rising chip clock.
Resolve loopback and external pull-ups before calling. Compare the returned
`(uo_out, uio_out, uio_oe)` and registered state after that edge. Drive
`ui_in=0x0C` for idle SPI with external run high. `rst_n=False` or
`chip.reset()` resets logic and preserves all SRAM arrays. The Python
fixture starts with zero-filled arrays. Initialize every SRAM location read
by both sides of a hardware comparison.

| Observation | Interpretation |
| --- | --- |
| `chip.cores[i].pc`, `.ex_pc`, `.ex` | IF address, executing address and executing word. `ex is None` represents an invalid EX stage |
| `core.tim`, `.dt`, `.dp`, `.ptr` | Active clocks including stalls, deadline, period and DMEM word pointer |
| `core.flags`, `.faults`, `.fault_pc` | Flags in TO/C/Z/N order, set of fault names, last fault PC. `chip.status_bytes()[2]` gives both packed fault nibbles |
| `chip.pins`, `.bus` | Capture vector with AUX in bits 11..8 and PIN_RD_BUS with AUX in bits 15..12 |
| `chip.events`, `.event_pulse` | Event latch after set-over-clear arbitration and this edge's set mask |
| `chip.port`, `chip.spi.request` | DMEM grant (`"host"`, `"capture"`, `0`, `1` or `None`) and this edge’s host word request `(address, data)` or `None`. Read data in a request is `None` |
| `chip.capture.drain_addr`, `.count`, `.fifo` | First unretired address, logical trace length and ordered queue (`None` marks a superseded word). `chip.capture.read(chip.dmem, addr)` includes queued data. `chip.dmem` alone is the physical array |

For a pin-level comparison, use the Mode 0 SPI interface. For direct fixtures,
`write_csr(addr, value)`, `read_csr(addr)`, `status_bytes()` and
`control(byte)` use [ISA §6](../docs/ISA.md). Configure ownership with
both cores halted. Core 0 wins UIO and AUX overlaps. A host core reset
preserves the ownership CSRs. Read the current `chip.cores[i]` after reset.

#### Edge ordering for RTL integration

- The two synchronizer registers reset to `0x04`. Logic consumes pre-edge
  `sync2`. A change sampled into `sync1` at edge k reaches `sync2` at k+1
  and is consumed at k+2. UIO and bypassed AUX bits use current inputs.
- SPI takes the status snapshot at the last command bit. The model treats
  `DEBUG_STEP` as a registered pulse for the following edge. Core reset wins
  over a simultaneous run request. Re-enabling a completed core fetches
  the word after HALT.
- FIFO reads, branches and full checks use pre-edge occupancy. A simultaneous
  pop leaves a slot available on the next clock. Both cores can consume a
  latched event together. CRC reads see the old state and core 0 wins paired
  writes. Use the normal polynomial without its leading term, even in
  reflected mode. `CRC_RST` loads the seed masked to the configured width.
- DMEM grants each valid host word immediately, then serves Capture, core 0
  and core 1 in priority order. Core accesses complete on the next active
  edge after grant. With a busy port, Capture queues up to four writes.
  A free clock retires the oldest word and can accept a new edge at once.
  For the full-rate 512-edge bound see [ISA §5](../docs/ISA.md).
- Capture stop wins over arm and drains existing records. Re-arming clears
  the queue, samples a fresh baseline and starts at word 0. A matching edge
  sets EVT3 on its sample clock if the trigger mask is nonzero. Each trace
  word holds a saturated count of intervening non-edge clocks in the upper
  half and the packed pins below. Adjacent transitions have delta zero.
- A host read snapshots one pre-edge word. A write updates SRAM and
  invalidates any queued or simultaneous sample at that address. Subsequent samples
  can still overwrite host data. Reserve non-overlapping addresses or
  manage the capture window when preserving payloads.

### RTL firmware and differential tests

Run from the repository root. The cocotb tests use [test/requirements.txt](../test/requirements.txt)
and Icarus by default. The standalone fuzzer uses Python, Verilator (tested
with 5.046), Make and a C++20 compiler.

```sh
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 make -C test
python3 tools/fuzz.py --cycles 100000
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest tools/ -q
```

The first command runs the original chip tests and the eight
[firmware tests](../test/test_protocols.py). Add `SIM=verilator` for Verilator
RTL simulation or `COCOTB_TEST_MODULES=test_protocols` for just the firmware.
For functional gate simulation, put the matching routed netlist at
`test/gate_level_netlist.v`, set `PDK_ROOT` and run
`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 make -C test GATES=yes` from a full checkout.
Keep `programs/*.asm`, both test modules and the Python toolchain in the
simulation workspace. An explicit `COCOTB_TEST_MODULES=test` runs only the
original chip tests. Gate-level waveform dumping is off by default. Define
the Verilog macro `WAVES` explicitly for a diagnostic gate trace.

The firmware suite assembles all [11 images](../programs/README.md), loads
them over SPI and uses only TT pins. HOST_RUN_EN aligns cycle zero after the
two synchronizer stages. Independent peers check UART at both rates, SPI
modes 0–3 at 1/2/4 MHz, I²C repeated START, stretching and NACKs, and USB
low-speed symbols, stuffing, CRCs, ±1.5% rate error and dual-core loopback.
Ordinary SPI frames carry one byte per selection. Demo A keeps CS low across
both bytes and uses no host transactions during the UART round trips.
Demo B reads every captured word via RD_DMEM and checks both edges of the
single-clock pulse at the sampling point and one clock to either side.
These tests assume ideal digital feedback. Pad delays and board pull-ups
require separate timing measurements.

[fuzz.py](fuzz.py) builds the RTL top and the same functional IHP SRAM
models in a temporary directory. It assembles 100 seeded pairs of looping
programs and initializes code, shared data and CSRs via Mode 0 SPI.
`--cycles` counts random clocks outside SPI frames across all pairs.
`active_clocks` also includes host traffic during execution. Every rising
edge, including reset and loading, contributes to `compared` and checks
`(uo_out, uio_out, uio_oe)` against `GoldenModel.step`.
Twice per pair the host decodes RD_STATUS and five RD_CSR responses
(both PCs, both fault PCs and CAP_CNT) against the model snapshot at the
synchronized command or address byte boundary.

Coverage counts completed instructions in the model during lockstep.
Each core must reach all 16 opcodes and both outcomes of all eight BR
conditions and DJNZ. The full run also requires all four fault bits per
core, dual DMEM requests, grants to all clients, EVT3 and inter-core
transfers. The Python-only invariant test in pytest is separate.
The first discrepancy stops the run and prints a replay command. Keep
the original clock budget and seed when replaying one zero-based case.

```sh
python3 tools/fuzz.py --cycles 100000 --seed 0x5746 --case 17
```

### RP2350 host

Copy `host_rp2350.py` to MicroPython. Supply an MSB-first Mode 0 SPI
object and an active-low CS output pin. Start with `baudrate=wf.START_SCLK_HZ`
(1 MHz). The ideal digital limit is `SCLK ≤ clk/6` (8 MHz at nominal 48 MHz).
Allow at least three chip clocks per half-period and six deselected clocks
between frames. MISO is a rising-edge registered output updated on detection
of synchronized SCLK falls. Verify MISO setup/hold and CS timing on the board
before increasing the rate. The driver uses the supplied SPI configuration.

```python
import host_rp2350 as wf

host = wf.WireForge(spi, cs)
assert host.ping() == 0x5746
host.control(reset=3, clear_faults=True)
host.set_ownership(0x01, 0x00)
host.configure_crc(16, 0x1021, 0xFFFF)
host.configure_capture(0x01, trigger_mask=1, trigger_value=1)
host.load_imem(0, [0x0100], verify=True)  # HALT
host.control(run=1, cap_arm=True)
print(host.status(), host.rd_csr(wf.DBG_CORE0_PC))
```

`control(run=0, reset=0, step_mode=False, cap_arm=False, clear_faults=False)`
replaces both run bits. Pass the desired run mask when arming or clearing
faults. `step_mode=True` forces both low. `debug_step(mask)` skips running
and completed cores. A software IRQ stays asserted until cleared by
`WR_CTRL[6]` or chip reset. `SYS_CFG[12:10]` independently gates software,
fault and RX interrupt sources.

All CSR names from ISA §6 are module constants. The low-level methods
`wr_ctrl`, `wr_csr`, `rd_csr` and `rd_status` remain available.
`rd_status()` returns four raw bytes. `status()` decodes one snapshot.
Memory methods take word addresses and reject bursts beyond word 511.
`push_tx(core, data)` accepts 1–4 bytes. Check available space first
because hardware drops excess bytes. `pop_rx(core)` returns the received
bytes or `b""` for an empty FIFO.
