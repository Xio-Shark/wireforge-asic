## How it works

WireForge runs two independent 16-bit programs at 48 MHz. A fixed Mode 0 SPI
management port loads the programs, configures pin ownership and reads data.
Firmware implements every emulated wire protocol, including the separate
SPI master and slave on UIO. The management port remains available while
both cores run.

Each core fetches from a private 512 x 16 instruction SRAM. A deadline timer
schedules bit boundaries. One core can enqueue a 16-bit word in one clock
and its peer can consume it on the next. The cores share a programmable CRC
unit and a 512 x 32 data SRAM. Capture logs up to 512 masked input transitions
with a saturating 16-bit count of intervening clocks. Host words take priority
over capture writes. Four queue entries hold pending records.

The frozen V2 implementation `m5_v2-wngI5hIV` contains 1,432 rising-edge
DFFs and implements [ISA v0.3](ISA.md). See the [27-entry catalog of 34
firmware images](FLEXIBILITY.md) and [interactive four-act trace](demo/index.html).

### Pin assignments

The 24 project pins below exclude the common clock, enable and reset.
Direction is relative to the chip. UIO output enables are active high.

| Pin | Signal | Direction | Function |
| --- | --- | --- | --- |
| ui[0] | HOST_SCLK | In | Management clock, idle low |
| ui[1] | HOST_MOSI | In | Command and data, MSB first |
| ui[2] | HOST_CS_N | In | Select low for one frame |
| ui[3] | HOST_RUN_EN | In | External run gate when SYS_CFG bit 8 is set |
| ui[4] | AUX_IN0 | In | Input index 8 |
| ui[5] | AUX_IN1 | In | Input index 9 |
| ui[6] | AUX_IN2 | In | Input index 10 |
| ui[7] | AUX_IN3 | In | Input index 11 |
| uo[0] | HOST_MISO | Out | Registered response, driven low when deselected |
| uo[1] | IRQ_N | Out | Active-low RX, fault or software interrupt |
| uo[2] | AUX_OUT0 | Out | Firmware output 0 |
| uo[3] | AUX_OUT1 | Out | Firmware output 1 |
| uo[4] | AUX_OUT2 | Out | Firmware output 2 |
| uo[5] | AUX_OUT3 | Out | Firmware output 3 |
| uo[6] | AUX_OUT4 | Out | Firmware output 4 |
| uo[7] | AUX_OUT5 | Out | Firmware output 5 |
| uio[0] | PROTO_IO0 | In/out | Index 0, e.g. UART, SDA or D+ |
| uio[1] | PROTO_IO1 | In/out | Index 1, e.g. SCL or D− |
| uio[2] | PROTO_IO2 | In/out | Index 2, e.g. SPI MISO |
| uio[3] | PROTO_IO3 | In/out | Index 3, e.g. SPI CS_N |
| uio[4] | PROTO_IO4 | In/out | Index 4, e.g. bridge MISO |
| uio[5] | PROTO_IO5 | In/out | Index 5, e.g. bridge CS_N |
| uio[6] | PROTO_IO6 | In/out | Index 6, assignable by firmware |
| uio[7] | PROTO_IO7 | In/out | Index 7, assignable by firmware |

## How to test

1. Select the project and supply a continuous 48 MHz clock. Keep CS_N high
   and SCLK low. Hold reset low through at least one rising clock edge, then
   release it. IRQ_N should be high and all UIO pins released. Reset does not clear SRAM. Initialize every word you intend to read.
2. Use a separate RP2350 running MicroPython. Connect a common ground and
   compatible logic levels. Route GP18 to ui[0], GP19 to ui[1], GP17 to ui[2]
   and uo[0] to GP16. Keep ui[3] high and unused inputs at defined levels.
   Disable any other drivers on those lines. Use a dedicated MISO line.
3. Copy `tools/host_rp2350.py` to the controller as `host_rp2350.py`.
   This test checks the ID, writes and reads DMEM word 0, verifies the
   program in IMEM0 and runs HALT. It needs no protocol peripheral.

```python
from machine import Pin, SPI
import host_rp2350 as wf

cs = Pin(17, Pin.OUT, value=1)
spi = SPI(0, baudrate=1_000_000, polarity=0, phase=0,
          sck=Pin(18), mosi=Pin(19), miso=Pin(16))
host = wf.WireForge(spi, cs)
assert host.ping() == 0x5746
host.control(reset=3, clear_faults=True)
host.wr_dmem(0, [0xCAFE0081])
assert host.rd_dmem(0, 1) == [0xCAFE0081]
host.load_imem(0, [0x0100], verify=True)
host.control(run=1)
core = host.status()["cores"][0]
assert core["done"] and not core["run"] and not core["faults"]
print("WireForge OK")
```

If PING fails, check that MOSI sends `01 00 00` under one selection and
MISO returns `57 46` during the last two bytes. For a protocol test, assemble
`programs/uart_tx.asm` with `PERIOD=48`. Reset both cores, assign UIO0 to
core 0 with `host.set_ownership(1, 0)`, load the assembled words, call
`host.push_tx(0, b"U")` and start core 0. Observe 8N1 at 1 Mbaud on UIO0.

## External hardware

- **Management SPI** runs MSB first. Start at **1 MHz**. Keep SCLK high and
  low for at least three chip clocks each and CS_N high for at least six
  between frames. The 8 MHz limit assumes ideal digital simulation. MISO
  updates after a synchronized falling edge. Slow-corner arrival is
  3.615969 ns from the launching chip clock. Measure setup and hold at the
  controller before raising the rate.
- **Inputs** use unconditional 2-FF synchronizers on all 16 UI and UIO
  pins. Logic consumes a pad sample from edge k at k+2. SYS_CFG bits 3:0
  are reserved. Independent chains cannot guarantee coherent sampling of
  a changing bus. Short pulses can be missed. The zero-minimum-delay
  experiment gives negative first-stage hold slack. See [CDC timing](SIGNOFF.md).
- **I²C** uses open-drain UIO0 and UIO1. Start with a 4.7 kΩ pull-up on
  each line to the appropriate I/O rail. Check rise time under bus load.
- **USB low speed** is a packet demonstration. Use a suitable low-speed
  interface, a 1.5 kΩ pull-up on D− for device attachment and 22–68 Ω
  series resistors on the data lines as a starting point. Verify voltage,
  impedance and timing before connecting a bus. Enumeration, electrical
  compliance and board operation have not been demonstrated.
- **Inline relay** requires a pulled-up downstream node shared by two
  open-drain outputs. Never tie push-pull drivers together.
