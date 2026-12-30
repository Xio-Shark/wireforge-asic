# Protocol Firmware Programs (`programs/`)

Compile with `tools/asm.py` and load the images over host SPI after reset.
The [MVP](#mvp-at-48-mhz) covers UART, SPI and I²C. The
[stretch images](#stretch-images-at-48-mhz) implement USB low-speed packets,
a standalone UART-to-SPI bridge and an inline capture and fault-injection demo.

## MVP at 48 MHz

Assemble one source per core using the [toolchain](../tools/README.md).
Set ownership while the cores are halted. Give a receiver access to the
physical inputs by wiring them externally. The masks below only cover pins
the program drives. Start with empty RX FIFOs and at most four TX bytes.
All input reads include the same two synchronization clocks, including
feedback from the chip's outputs. Firmware IRQ requests are sticky. Clear
them with `WR_CTRL[6]` and include the run mask in that same control byte.

| Image | UIO pins | Ownership | Host data |
| --- | --- | --- | --- |
| `uart_tx.asm` | TX 0 | `0x01` | TX bytes, LSB first, 8N1 |
| `uart_rx.asm` | RX 0 | `0x00` | RX bytes, IRQ on invalid stop bit or full RX FIFO |
| `spi_master.asm` | SCLK 0, MOSI 1, MISO 2, CS_N 3 | `0x0B` | One TX byte and one RX byte per assertion of CS_N |
| `spi_slave.asm` | Same bus | `0x04` | Preload a response before selection, read the received byte from RX |
| `i2c_master.asm` | SDA 0, SCL 1 with external pull-ups | `0x03` | Preload three bytes for a combined register read |

### UART

Use `-D PERIOD=48` for 1 Mbaud or `-D PERIOD=417` for nominal 115200 baud.
The receiver checks the start bit near its center, samples eight data bits
and verifies the stop level. The transmitter holds the stop level for at
least one full bit before beginning another frame.

### SPI

Use `-D MODE=0` through `-D MODE=3`. The master accepts `-D HALF=24`,
`12` or `6` for 1, 2 or 4 MHz. The slave follows external edges.
Both shift MSB first. Use one byte per selection and deassert CS_N between
bytes. The slave tests allow 24 idle clocks for preparation, 12 chip clocks
of select setup, and at least 10 chip clocks after the final edge. The slave
waits for alternating SCLK levels and checks CS_N after 32 clocks without
progress. A slow master may pause while selected. An early deselect with
SCLK stopped releases MISO within 48 chip clocks, discards the partial RX
byte, consumes the preloaded TX byte and raises the software IRQ. Leave
time for release before selecting another device on the bus.

### I²C

Preload `[address7 << 1, register, count]` with `count` in 1..4. Example
`[0xA0, 0x42, 2]` writes register index 0x42 at address 0x50, issues
Repeated START, sends 0xA1, reads two bytes, ACKs the first, NACKs the
last and sends STOP. The master then halts. Reset before a new transaction.
Device NACK on either address or the register causes STOP, IRQ and HALT.
A stuck-low timeout releases both lines and signals IRQ before HALT.

The master only pulls low or releases SDA and SCL. Every SCL release waits
for actual high before starting the high hold. The wait is bounded at 4096
clocks. `HOLD=236` is the default and `HOLD=60` selects shorter delays.
These are delay operands. Instruction overhead and stretching also contribute
to the measured clock period.

## Stretch images at 48 MHz

Run the [pin-level GoldenModel tests](../tools/test_stretch_firmware.py) from
the repository root with `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest tools/test_stretch_firmware.py -v`.
Each image fits one 512-word IMEM. The table lists assembled 16-bit words.

| Image | Words | UIO pins | Core ownership mask |
| --- | ---: | --- | --- |
| `usb_ls_tx.asm` | 91 | D+ 0, D− 1 | `0x03` |
| `usb_ls_rx.asm` | 147 | D+ 0, D− 1 | `0x00` |
| `bridge_uart_spi_c0.asm` | 54 | RX 0, TX 1 | `0x02` |
| `bridge_uart_spi_c1.asm` | 30 | SCLK 2, MOSI 3, MISO 4, CS_N 5 | `0x2C` |
| `mitm_relay_c0.asm` | 52 | Upstream 0, downstream 1 | `0x02` |
| `mitm_glitch_c1.asm` | 8 | Downstream tap 2 | `0x04` |

Use the [host driver](../tools/README.md#rp2350-host) with
`host.control(reset=3, clear_faults=True)`, then set both ownership masks,
load IMEM and configure CSRs. Start a pair with `host.control(run=3)`.
For a single image on core 0, leave core 1 halted and use `run=1`.
Reset before repeating a one-shot demo. RUN alone resumes after HALT.

### USB low-speed packet TX and RX

Use a low-speed line interface with idle J on D−. In UIO[1:0] order, J is
`10`, K is `01`, SE0 is `00` and SE1 is `11`. The ISA's SHIN_DIFF carry
reports D+ on differential samples, so carry **set** means low-speed K.
TX drives 32 clocks per symbol. It starts with SYNC `0x80`, sends fields
LSB first and inserts a transition after every six ones, including at the
end of a CRC. EOP drives SE0 for 64 clocks and J for 32, then releases both pins.

Select one CRC profile before RUN. Each DMEM entry below is a 32-bit word.
Use its low half for the value and zero the upper half.

| Class | `host.configure_crc(width, poly, seed, reflected)` | DMEM starting at word 0 |
| --- | --- | --- |
| OUT `0xE1`, IN `0x69`, SETUP `0x2D` | `(5, 0x05, 0x1F, True)` | `[pid, addr7 \| (endpoint4 << 7)]` |
| DATA0 `0xC3`, DATA1 `0x4B` | `(16, 0x8005, 0xFFFF, True)` | `[pid, length, byte0, ...]`, length 0–8 |

For TX, preload the descriptor with `host.wr_dmem(0, words)`. An invalid PID,
token field or length raises the software IRQ before either line is driven.
For RX, start on idle J. An edge on the opposite wire rephases the deadline
inside a 16-clock window. Without an edge the sampler advances by 32 clocks. The
tests apply ±1.5% transmitter rate error and check the reference codec against
[USB-IF CRC examples](https://usb.org/sites/default/files/crcdes.pdf).

RX stores a rolling history of decoded, unstuffed bits in words 32–127.
Keep capture off and the DMEM port free while receiving. After EOP the
receiver feeds the body and received checksum into the hardware CRC unit.
It checks the reflected residue (`0x06` or `0xB001`) and returns one RX FIFO
byte. Code 0 makes the descriptor valid for `host.rd_dmem`. Codes 1–4 mean
format, CRC, stuffing or EOP error respectively and set the software IRQ.
Reserve words 0–11 for the descriptor and trailer.

The images handle one packet per reset. In the nominal 8-byte all-ones DATA0
test, RX halts 603 clocks after EOP. Enumeration, handshake responses and
continuous transactions are outside this demo. To loop back, put TX on core 0
and RX on core 1, resolve the driven pins back into UIO inputs and supply J
when released. RX uses the shared CRC only after TX has finished.

### Standalone UART-to-SPI bridge

Start both cores with masks `(0x02, 0x2C)` and UART RX idle high. Send two
consecutive 1 Mbaud 8N1 bytes. Core 0 packs them high byte first in one XPUT.
Core 1 clocks all 16 bits MSB first under one CS_N assertion in SPI Mode 0
at 2 MHz. Its return XPUT supplies both UART reply bytes in the same order.
Wait for the reply before the next request. No host traffic is needed after RUN.
The first start-bit wait stays armed across every 4096-clock timeout.
A framing error or a missing second byte drops the request and sets the
software IRQ. The second start bit must arrive within 1008 clocks of its wait.

The test peripheral uses command bit 7 for write and bits 6–0 for the
register address. It replies with `[0x96, old_value]`. Sending `92 A5` then
`12 00` to a fresh peripheral returns `96 00` then `96 A5`. The bridge forwards
all commands without interpreting this peripheral's register map.

### Inline relay, single-clock pulse and capture

Connect upstream to UIO0. Tie the two **open-drain** outputs UIO1 and UIO2
to one pulled-up downstream node and feed the resolved level back to both
inputs. Core 0 relays the frame on UIO1. Core 1 can only pull the node low
or release it. Use masks `(0x02, 0x04)`, `host.configure_capture(7)` and
`host.configure_crc(8, 0x9B, 0xA7)`. Keep bounded event waits enabled
(`SYS_CFG[9]=0`). Core 0 arms capture itself.

The custom link idles high. After both cores start, wait 96 chip clocks in
the fixture, then send start 0, header, two payload bytes, CRC-8 and stop 1.
Use 64 clocks per bit, MSB first. The CRC covers the header and both payload
bytes with no reflection or final XOR. The start wait times out after 1008
clocks. Core 0 reports 0 in RX for a valid upstream frame or 1 plus software
IRQ on timeout, bad stop or bad CRC.

For header `0xD3`, core 0 sets EVT0 after the first payload byte. Core 1
consumes it on the next edge and uses `OFFSET=279` to pull low for exactly
one clock at the center of payload byte 2, bit 4. A high bit flips low,
so `D3 35 FF` becomes `D3 35 EF` downstream with the original CRC. A low bit
stays low. A different header produces no pulse. This is a live trigger,
so the CRC verdict follows the pulse.

Count from the upstream falling edge. Core 0 samples the synchronized
stream at the center of each nominal bit (+32 clocks). It retimes the
output to 64 clocks per bit for upstream periods of 63.36–64.64 clocks.
The relay updates at +36 including synchronization. The feedback fixture
sees the new level at +37 and capture records it at +39. The downstream
sample is at `37 + 20 * 64 + 32 = 1349`. For the example the node returns
high at 1350. The trace records both edges two clocks later.
Moving the pulse one clock earlier or later leaves the sampled byte intact
while both pulse edges remain visible in the trace.
After both cores halt, read `DBG_CAP_CNT` and issue an SPI `RD_DMEM` burst.
Each delta counts the clocks **between** edges, so adjacent edges encode zero.

```python
count = host.rd_csr(wf.DBG_CAP_CNT)
assert 0 < count < 512
elapsed = 0
for word in host.rd_dmem(0, count):
    elapsed += (word >> 16) + 1
    print(elapsed, word & 7)  # clocks from arm, UIO[2:0]
```

The regression compares every returned edge against the predicted waveform.
It assumes ideal digital feedback. Board pull-up rise time and the downstream
sampling aperture determine whether a physical 20.83 ns pulse is observable.
