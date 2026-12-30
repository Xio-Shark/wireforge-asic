# WireForge ISA and hardware contract v0.3

> **Chip**: `WireForge` (`tt_um_xioshark_wireforge`)  
> **Target**: IHP 130nm `SG13CMOS5L` · Tiny Tapeout `8×4` (`1724.16 × 710.64 µm`) · **48 MHz nominal** (20.833… ns nominal period, `CLOCK_PERIOD = 20.83 ns` for STA)  
> **HDL**: Pure synthesizable **Verilog-2005** (`default_nettype none`), natively supported by `iverilog`, `verilator`, `yosys`, `sby`, and `LibreLane`.

WireForge V2 implements ISA v0.3. All 16 inputs use two synchronizer
stages, the low SYS_CFG nibble is reserved, and stall age saturates.
The [architecture](ARCHITECTURE.md), [formal results](FORMAL.md) and
[routed timing](SIGNOFF.md) describe the same frozen `m5_v2-wngI5hIV` tile.

---

## 1. System overview

**WireForge** is a dual-core, cycle-exact protocol emulator ASIC with **4 KiB of IHP SRAM** across three single-port macros:
- **`imem0`** (`RM_IHPSG13_1P_512x16_c2_bm_bist`, 1 KiB): Dedicated 512 × 16-bit instruction memory for **Core 0** (zero fetch contention).
- **`imem1`** (`RM_IHPSG13_1P_512x16_c2_bm_bist`, 1 KiB): Dedicated 512 × 16-bit instruction memory for **Core 1** (zero fetch contention).
- **`dmem`** (`RM_IHPSG13_1P_512x32_c2_bm_bist`, 2 KiB): Shared 512 × 32-bit payload and timestamped edge-capture memory.

### Protocol-Neutral Hardware Primitives
The fixed SPI Mode 0 management slave loads code, configures the chip and transfers data. Firmware implements all emulated protocols, including the independent SPI master and slave, UART, I²C and USB-LS. Both cores share the following protocol-neutral primitives.
1. **Dual 16-bit Cycle-Exact Cores** with hardware **24-bit Deadline Timers (`WAIT_DL`)** for periodic scheduling while deadlines are met and **bounded `WAIT_PIN` timeouts** that complete within 4,096 active clocks.
2. **Inter-core streams (`XPUT`/`XGET`, 4×16-bit FIFO per direction, single-cycle enqueue, consumable on the next clock) and four hardware events (`EVT[3:0]`)** enabling zero-host inline protocol bridging and deterministic MITM fault injection.
3. **Shared Programmable CRC/LFSR Unit** (configurable width `1..32`, arbitrary polynomial, seed, bit-reflection) for single-cycle bit-fed CRC5/CRC8/CRC15/CRC16/CRC32.
4. **Autonomous Hardware Edge-Capture Engine** backed by `dmem` (`{delta_ts[15:0], packed_pins[15:0]}` per transition, up to 512 edges) with armed trigger → `EVT[3]` wake-up.

---

## 2. Top-Level 24-Pin Allocation & Input Synchronization

| Tiny Tapeout Pin | Direction | Role | Notes |
|---|---|---|---|
| `ui_in[0]` | Input | `HOST_SCLK` | Host SPI clock (Mode 0, 2-FF synced into `clk` domain; simulation limit `clk/6`, 8 MHz at nominal clock) |
| `ui_in[1]` | Input | `HOST_MOSI` | Host SPI data in (2-FF synced) |
| `ui_in[2]` | Input | `HOST_CS_N` | Host SPI chip select, active low (2-FF synced; sync registers reset to `1` so idle is deselected) |
| `ui_in[3]` | Input | `HOST_RUN_EN` | Optional external run gate (2-FF synced; active only when `SYS_CFG[8]=1`) |
| `ui_in[7:4]` | Input | `AUX_IN[3:0]` | Dedicated protocol inputs and external triggers, always 2-FF synchronized |
| `uo_out[0]` | Output | `HOST_MISO` | Host SPI data out, driven only by rising-edge register `host.miso_q` |
| `uo_out[1]` | Output | `IRQ_N` | Active-low interrupt output to host (reset = `1`) |
| `uo_out[7:2]` | Output | `AUX_OUT[5:0]` | Dedicated fast push-pull protocol outputs / debug strobes (reset = `6'b000000`) |
| `uio[7:0]` | Bidir | `PROTO_IO[7:0]` | Eight protocol pins with 2-FF input synchronization. Output and OE reset to `8'h00` |

### Input Vector Packing & Synchronizer Exact Semantics

All 16 inputs use dedicated rising-edge flip-flop pairs marked `async_reg`.
Each pad feeds only stage one. A level sampled at edge k reaches stage two
at k+1. Host SPI, run gating, both cores and capture consume the pre-edge
stage-two values at k+2. The previous vector for edge detection comes from
the same stream. Pulse widths and multibit setup still matter. Independent
synchronizers cannot guarantee coherent sampling of an asynchronous bus.

- `ui_in[7:0]` feeds `host.sync1_q` then `host.sync2_q`. Both reset to `8'h04` (CS_N high).
- `uio_in[7:0]` feeds `uio_sync1_q` then `uio_sync2_q`. Both reset to `8'h00`.
- `aux_in_eff = host.sync2_q[7:4]`. `SYS_CFG[3:0]` reads zero and ignores writes.
- `pins[11:0] = {aux_in_eff, uio_sync2_q}`. Pin indices 0–7 select UIO and 8–11 select AUX.
- `PIN_RD_BUS` returns `{aux_in_eff, 4'b0000, uio_sync2_q}`.
- Capture uses `packed_pins[15:0] = {4'b0000, pins}`. An arm on edge k takes its baseline from the pad sample at k−2.

### Pin Ownership & Non-Contention Safety Invariant
- Configured via CSR `0x00` (`PIN_OWN_MASK`) and `0x01` (`AUX_OWN_MASK`) while both cores are halted.
- **Effective masks**: `core1_own = raw_c1_own & ~c0_own`, `core1_aux_own = raw_c1_aux & ~c0_aux_own`. Thus `core0_own & core1_own == 8'h00` and `core0_aux_own & core1_aux_own == 6'h00` **always hold by construction**.
- Top-level outputs: `uio_out = (c0_out & c0_own) | (c1_out & c1_own)`, `uio_oe = (c0_oe & c0_own) | (c1_oe & c1_own)`, `uo_out[7:2] = (c0_aux & c0_aux_own) | (c1_aux & c1_aux_own)`.
- **Synchronous reset** takes effect on the first rising `clk` edge sampling `rst_n == 0`. Before that edge outputs are unspecified. After it, `uio_oe = 8'h00`, `uio_out = 8'h00`, `uo_out = 8'b0000_0010` (`IRQ_N = 1`, `MISO = 0`).
- **Violation Detection**: When a core executes a pin-drive instruction attempting to set any output-enable bit (`oe=1`) or drive/toggle a pin outside `PIN_OWN_MASK`, the unauthorized bit is masked off AND sticky `FAULT_OWN` is set with `fault_pc <= ex_pc`.

---

## 3. Core Microarchitecture & Cycle-Exact Execution Model

### Per-Core Programmer's Model
| State | Width | Reset (`rst_n=0` / `core_rst=1`) | Semantics |
|---|---|---|---|
| `PC` | 9-bit | `9'h000` | Registered IF address into own `imem` (`0..511`) |
| `EX_VALID` / `EX_IR` / `EX_PC` | 1 + 16 + 9 bit | `0 / 0 / 0` | Execute-stage instruction validity, word, and PC |
| `R0..R3` | 4 × 16-bit | `16'h0000` | General-purpose / shift / loop-counter registers |
| `FLAGS` | 4-bit | `4'b0000` | `{TO, C, Z, N}` — Timeout, Carry/No-Borrow, Zero, Negative (all 4 bits always defined) |
| `TIM` | 24-bit | `24'h000000` | Free-running core cycle counter (increments every active core clock, including stalls) |
| `age` | 12-bit | `0` | Counts active EX stalls up to 4095. Holds while paused and clears on completion |
| `DT` | 24-bit | `24'h000000` | Deadline target register |
| `DP` | 16-bit | `16'h0001` | Deadline auto-advance period |
| `DM_PTR` | 9-bit | `9'h000` | Core's DMEM word address pointer (`0..511`, always valid) |
| `RSTACK` / `SP` | 4 × 9-bit + 3-bit | `0` | Return stack for `CALL`/`RET` (`SP ∈ 0..4`) |
| `TX_FIFO` / `RX_FIFO` | 4 × 8-bit each | empty | Host ↔ Core payload FIFOs |
| `XRX_FIFO` | 4 × 16-bit | empty | Peer → Self. XGET uses pre-edge occupancy, so a new XPUT is first visible on the following clock |
| `OUT_REG` / `OE_REG` / `AUX_REG` | 8 / 8 / 6 bit | `0` | Core's desired pin outputs/enables |
| `FAULTS` / `FAULT_PC` | 4-bit + 9-bit | `0 / 0` | Sticky `{LOAD, DL, STK, OWN}` + last fault PC |
| `RUN` / `DONE` | 1 + 1 bit | `0 / 0` | Execution enable and HALT-completed flag |

### 2-Stage Pipeline & Exact Cycle Timing
- **Fetch (`IF`)**: `imem.A_ADDR = pc_q`. The synchronous SRAM output supplies EX on the next cycle. A host access borrows the halted core's address register and restores the saved fetch PC. A stalled or paused EX holds its word.
- **Execute (`EX`)**: executes the fetched word while `IF` reads the next sequential word at `pc_q`. First cycle after start or any taken branch/jump/call/ret has `EX_VALID == 0` (1-cycle fetch refill bubble).
- **Exact Latencies**:
  - Sequential ALU / MOVI / PIN / SHIFT / FIFO / CRC / TRIG / NOP / SYS: **1 cycle** for non-waiting operations without a control transfer.
  - `DELAY #N`: **`N + 1` cycles** total (`DELAY #0` = 1 cycle; `DELAY #31` = 32 cycles). Release adds **0 extra cycles**.
  - `WAIT_DL`: let `late = (TIM - DT) & 24'hFFFFFF`.
    - `late[23] == 1` (early in signed modular order): stall (`EX` holds).
    - `late == 0` (`TIM == DT`): advance `DT <= (DT + {8'd0, DP}) & 24'hFFFFFF`, complete this cycle.
    - `late != 0 && !late[23]` (missed deadline): set sticky `FAULT_DL`, latch `FAULT_PC <= ex_pc`, **auto-resync `DT <= (TIM + {8'd0, DP}) & 24'hFFFFFF`**, and complete this cycle.
  - `WAIT_PIN`: samples pre-edge `pins` vs `prev_pins`. On match: clears **`FLAGS.TO <= 0`** and completes this cycle. If not matched and `age + 1 < timeout`: stall (`age <= age + 1`). On timeout (`age + 1 == timeout`): sets **`FLAGS.TO <= 1`** and completes.
  - `WAIT_EVT`: if `events[ev] == 1`: clears `FLAGS.TO <= 0`, requests `clr_mask[ev] = 1`, completes this cycle. Otherwise timeout = `(to6 == 0) ? (SYS_CFG[9] ? infinite : 4096) : to6 * 16`. On timeout sets `FLAGS.TO <= 1` and completes.
  - Stall age saturates at `12'hFFF`, including during an unbounded `WAIT_EVT`. A host write clearing `SYS_CFG[9]` commits after EX on edge k. A saturated wait expires on the next active edge unless a matching event wins. The bounded waits and `DELAY` retain their original lengths.
  - `JMP` / `CALL` / `RET` / **taken** `BR` / **taken** `DJNZ`: **2 cycles** (1-cycle refill bubble). **Untaken** `BR` / `DJNZ`: **1 cycle**.
  - `DM_LD_LO` / `DM_LD_HI` / `DM_ST_LO` / `DM_ST_HI`: **2 cycles** when DMEM arbitration is won immediately (1st cycle issues SRAM read/write; 2nd cycle completes/captures `A_DOUT` and optionally auto-increments `DM_PTR`); +1 stall cycle per cycle lost to higher-priority arbiter.
- **Fault Continuation & HALT Resume**:
  - `CALL` when `SP == 4`: sets `FAULT_STK`, latches `FAULT_PC <= ex_pc`, does NOT push or jump (continues to next sequential PC).
  - `RET` when `SP == 0`: sets `FAULT_STK`, latches `FAULT_PC <= ex_pc`, does NOT pop or jump (continues to next sequential PC).
  - `HALT`: sets `DONE <= 1`, `RUN <= 0`, `EX_VALID <= 0` (`PC` points to `ex_pc + 1`). Re-enabling `RUN=1` via `WR_CTRL` clears `DONE <= 0` and resumes fetching from current `PC`. While `DONE == 1` and `RUN == 0`, `DEBUG_STEP` is a no-op until `core_rst=1` or `WR_CTRL` re-enables `RUN`.
  - Any reserved opcode/sub-function (`SYS sub > 7`, `SHIFT_PIN fn > 5`, `PIN_SET pin > 7 || imm > 3`, `SHOUT_LSB/SHOUT_MSB pin > 7`, `SHIN_LSB/SHIN_MSB/PIN_GET/WAIT_PIN pin > 11`, `DMEM fn > 6`, `SHOUT_DIFF/SHIN_DIFF pin > 6`): executes as a clean 1-cycle **NOP**.

---

## 4. 16-Bit Instruction Set Encoding (`instr[15:0]`)

`op = instr[15:12]`, `rd = instr[11:10]`, `rs = instr[9:8]`, `fn4 = instr[7:4]`, `imm4 = instr[3:0]`.

| `op` | Group | Bit Layout `[15:0]` | Exact Semantics & Flags |
|---|---|---|---|
| `0x0` | `SYS` | `0000_sub4_imm8` | `0`: `NOP`; `1`: `HALT`; `2`: `IRQ` (sets sticky `irq_sw_sticky <= 1`); `3`: `RET`; `4`: `TRIG imm[1:0]`; `5`: `WAIT_EVT imm[1:0], to=imm[7:2]`; `6`: `CLR_EVT imm[1:0]`; `7`: `CLR_FAULT` (clears this core's four pre-edge faults); `8..15`: NOP. |
| `0x1` | `DELAY` | `0001_imm12` | Stall `imm12` cycles (`imm12 + 1` cycles total). Flags unchanged. |
| `0x2` | `MOVI` | `0010_rd2_hi1_imm9` | `hi=0`: `Rd <= {7'd0, imm9}`; `hi=1`: `Rd[15:7] <= imm9` (preserves `Rd[6:0]`). Flags unchanged. |
| `0x3` | `ALU` | `0011_rd2_rs2_fn4_imm4` | `TO` unchanged by all ALU ops. All ALU ops except `BITT` update `Z = (res==0)` and `N = res[15]`:<br>`0`: `MOV Rd,Rs` (`C` unch); `1`: `ADD` (`C=carry`); `2`: `SUB` (`C = a>=b`, no-borrow); `3`: `AND`; `4`: `OR`; `5`: `XOR`; `6`: `CMP` (`a-b`, `C = a>=b`, `Rd` unch); `7`: `SHL Rd,imm4` (`n>0 ? C=a[16-n] : C unch`); `8`: `SHR Rd,imm4` (`n>0 ? C=a[n-1] : C unch`); `9`: `ADDI Rd,imm4` (`C=carry`); `A`: `SUBI Rd,imm4` (`C = a>=imm4`); `B`: `ANDI`; `C`: `ORI`; `D`: `NOT Rd`; `E`: `BITT Rd,imm4` (`Z = ~a[imm4]`, `N/C` unch); `F`: `BSWAP Rd,imm4[0]` (`0`: swap bytes `{a[7:0],a[15:8]}`, `1`: bit-reverse `a[7:0]` keeping `a[15:8]`). |
| `0x4` | `SHIFT_PIN` | `0100_rd2_dir1_od1_pin4_fn4` | Single-cycle bit-banging accelerator (`TO` unchanged):<br>`fn=0` **`SHOUT_LSB`** (`pin 0..7`, `dir` ignored): `b=Rd[0]`; drives `pin` (`od=0`: `out=b, oe=1`; `od=1`: `out=0, oe=~b`); `Rd <= {1'b0, Rd[15:1]}`; `C<=b, Z<=(Rd_next[7:0]==0), N<=0`.<br>`fn=1` **`SHOUT_MSB`** (`pin 0..7`, `dir` ignored): `b=Rd[7]`; drives `pin` (same `od` rule); `Rd <= {Rd[14:0], 1'b0}`; `C<=b, Z<=(Rd_next[7:0]==0), N<=0`.<br>`fn=2` **`SHIN_LSB`** (`pin 0..11`, `dir/od` ignored): `b=pins[pin]`; `Rd[7:0] <= {b, Rd[7:1]}` (`Rd[15:8]` preserved); `C<=b, Z<=(Rd_next[7:0]==0), N<=0`.<br>`fn=3` **`SHIN_MSB`** (`pin 0..11`, `dir/od` ignored): `b=pins[pin]`; `Rd <= {Rd[14:0], b}`; `C<=b, Z<=(Rd_next[7:0]==0), N<=0`.<br>`fn=4` **`SHOUT_DIFF`** (`pin 0..6`, pair `{D+=pin, D-=pin+1}`):<br>• `od=0`: `b = dir ? Rd[7] : Rd[0]`; drives `uio[pin]=b, uio[pin+1]=~b, oe[pin+1:pin]=2'b11`; shifts `Rd` left 1 if `dir=1` else right 1; `C<=b, Z<=(Rd_next[7:0]==0), N<=0`.<br>• `od=1, dir=0`: drives **SE0** (`out[pin+1:pin]=2'b00, oe[pin+1:pin]=2'b11`, `Rd`/flags unchanged).<br>• `od=1, dir=1`: drives **Hi-Z** (`oe[pin+1:pin]=2'b00`, `Rd`/flags unchanged).<br>`fn=5` **`SHIN_DIFF`** (`pin 0..6`, `dir/od` ignored): samples `{dp, dm} = {pins[pin], pins[pin+1]}`:<br>• `2'b00` (SE0): `Z<=1, C<=0, N<=0`, `Rd` unchanged.<br>• `2'b10` (raw D+ = 1, USB-LS **K**): `Z<=0, C<=1, N<=0`, `Rd[7:0] <= {1'b1, Rd[7:1]}`.<br>• `2'b01` (raw D+ = 0, USB-LS **J**): `Z<=0, C<=0, N<=0`, `Rd[7:0] <= {1'b0, Rd[7:1]}`.<br>• `2'b11` (SE1): `Z<=1, C<=1, N<=1`, `Rd` unchanged. |
| `0x5` | `PIN_CTL` | `0101_rd2_fn2_pin4_imm4` | `fn=0`: `PIN_SET pin(0..7), imm[1:0]` (`0`=drive 0 `oe=1`, `1`=drive 1 `oe=1`, `2`=Hi-Z `oe=0`, `3`=toggle `out` keeping `oe` unchanged; `imm[3:2]!=0` is NOP);<br>`fn=1`: `PIN_GET Rd, pin(0..11)` (`Rd[0]<=pins[pin]`, `Rd[15:1]` preserved, `Z<=~pins[pin]`);<br>`fn=2`: `PIN_WR_BUS Rd` (on owned pins only, `OUT_REG<=Rd[7:0]`, `OE_REG<=Rd[15:8]`);<br>`fn=3`: `PIN_RD_BUS Rd` (`Rd<={aux_in_eff[3:0], 4'b0, uio_sync2_q[7:0]}`). |
| `0x6` | `WAIT_PIN` | `0110_mode2_pin4_to6` | `mode`: `0`=LOW, `1`=HIGH, `2`=RISING, `3`=FALLING on `pin(0..11)`. Timeout = `(to6==0) ? 4096 : to6*16` cycles. Clears `TO` on match; sets `TO` on timeout. |
| `0x7` | `JMP` | `0111_000_addr9` | `PC <= addr9` (2 cycles). |
| `0x8` | `BR` | `1000_cond3_addr9` | Branch if `cond3`: `0`=Z, `1`=NZ, `2`=C, `3`=NC, `4`=TO, `5`=TX_VALID (`!tx_empty`), `6`=XRX_VALID (`!xrx_empty`), `7`=RX_NOT_FULL (`rx_count < 4`). |
| `0x9` | `CALL` | `1001_000_addr9` | Push `PC` (next sequential PC) to `RSTACK`, jump `addr9` (2 cycles; overflow → `FAULT_STK` + no jump). |
| `0xA` | `DJNZ` | `1010_rd2_0_addr9` | `Rd <= Rd - 1`; if `Rd_next != 0` jump `addr9` (2 cycles taken, 1 cycle untaken). Flags unchanged. |
| `0xB` | `STREAM` | `1011_rd2_fn2_0000_imm4` | `fn=0`: `TX_POP Rd` (empty → `Z<=1`, `Rd` unch; non-empty → `Z<=0`, `Rd<={8'h00, byte}`);<br>`fn=1`: `RX_PUSH Rd` (full → `C<=1`, drop; else → `C<=0`, push `Rd[7:0]`);<br>`fn=2`: `XGET Rd` (empty → `Z<=1`, `Rd` unch; non-empty → `Z<=0`, `Rd<=word`);<br>`fn=3`: `XPUT Rd` (peer `xrx_count==4` → `C<=1`, drop; else → `C<=0`, push `Rd[15:0]`). |
| `0xC` | `CRC` | `1100_rd2_fn2_imm8` | `fn=0`: `CRC_RST` (`crc_state <= seed & width_mask`);<br>`fn=1`: `CRC_FEED_BIT` (`bit = imm8[7] ? imm8[0] : Rd[0]`);<br>`fn=2`: `CRC_RD_LO Rd` (`Rd <= crc_state[15:0]`);<br>`fn=3`: `CRC_RD_HI Rd` (`Rd <= crc_state[31:16]`). |
| `0xD` | `DMEM` | `1101_rd2_rs2_fn4_imm4` | `fn=0`: `DM_ADDR Rs` (`DM_PTR <= Rs[8:0]`);<br>`fn=1`: `DM_LD_LO Rd, imm4[0]` (`Rd <= dmem[DM_PTR][15:0]`, auto-inc if `imm4[0]`);<br>`fn=2`: `DM_LD_HI Rd` (`Rd <= dmem[DM_PTR][31:16]`);<br>`fn=3`: `DM_ST_LO Rs` (write low 16b via `A_BM=32'h0000_FFFF`);<br>`fn=4`: `DM_ST_HI Rs, imm4[0]` (write high 16b via `A_BM=32'hFFFF_0000`, auto-inc if `imm4[0]`);<br>`fn=5`: `CAP_CTL imm4` (`imm4[1]`=stop wins over `imm4[0]`=arm);<br>`fn=6`: `CAP_CNT Rd` (`Rd <= {6'b0, cap_count[9:0]}`). |
| `0xE` | `DEADLINE` | `1110_rd2_fn2_imm8` | `fn=0`: `DL_SET_P Rd` (`DP <= Rd`);<br>`fn=1`: `DL_SYNC` (`DT <= (TIM + {8'd0, DP}) & 24'hFFFFFF`, clears only pre-edge `FAULT_DL`);<br>`fn=2`: `WAIT_DL`;<br>`fn=3`: `TIM_RD Rd, imm8[0]` (`0`: `TIM[15:0]`, `1`: `{8'h00, TIM[23:16]}`). |
| `0xF` | `AUX_PIN` | `1111_rd2_fn2_mask6_val2` | `fn=0`: `AUX_SET mask6, val2[0]` (masked set/clear on `AUX_REG`);<br>`fn=1`: `AUX_WR Rd` (`AUX_REG <= Rd[5:0]`);<br>`fn=2`: `PIN_MASK_OUT Rd, mask6` (masked atomic update of `OUT_REG[5:0]`);<br>`fn=3`: `PIN_MASK_OE Rd, mask6` (masked atomic update of `OE_REG[5:0]`). |

---

## 5. Shared Resource Arbitration & Hardware Edge-Capture Spec

### Static Priority Rules
1. **Single-port `dmem` priority** is **Host SPI > Capture (4-entry FIFO) > Core 0 > Core 1**.
   - A valid host word gets the port on its synchronized issue edge. A read issues at the final address bit and again at each complete 32-bit dummy word boundary (including speculative reads). A write issues only on the last bit of a complete word. No ready signal or retry is needed.
   - When the host is idle, retire the oldest queued word, or write a live edge directly if the FIFO is empty. If an edge arrives while the host owns the port or older entries exist, enqueue it. A full queue can retire and replace the same slot in one cycle. A losing core stalls until granted.
   - The FIFO represents consecutive addresses `[drain_addr, cap_count)`. Both bounds are 10 bits and reach 512 without wrapping. The low two address bits select a slot. The pre-edge word for a host read comes from the registered queue bypass on a hit or synchronous SRAM otherwise. A simultaneous new sample is visible from the next request. A host write updates SRAM and marks any queued or simultaneously arriving word at that address superseded. Such a slot retires in order without a physical write. Reads of that slot use SRAM. A later sample at a future address can overwrite earlier host data. Burst words are individually ordered, with no frame-wide snapshot.
   - **Request spacing (M-R2-01).** In a burst, a 32-bit word takes at least 192 chip clocks. For consecutive 24-bit read headers the test driver normally uses **150 clocks**. The framing rules also allow **148 clocks** with CS_N high for six clocks and one low setup clock before the first rise after reselecting. A gate-logic replay issued reads at 0, 148, 296 and 444, hit queued address 443 on the fourth read and preserved all 512 records.
   - **Proved bound.** The [formal proof](FORMAL.md) uses **144 clocks** between requests as a conservative lower bound for both capacity and timestamp fidelity. This does not authorize shorter CS_N gaps or faster SCLK. A fifth request in one continuously backlogged interval would require at least 572 retirements, more than the 512 samples available. An out-of-contract 128-clock replay lost timestamp bits at address 509 even though occupancy peaked at four.
   - **Lossless timestamp storage.** While armed with a nonempty FIFO, occupancy plus `cap_delta` is at most four. Each idle non-host clock reduces occupancy as the gap grows. Each non-host edge replaces the oldest record and resets the gap. Only host clocks can increase the sum, by at most one each. A delta of four or more therefore enters the FIFO only as its first word. Each slot stores 12 pins and two low delta bits. A shared 14-bit register supplies the head's high bits until retirement. Nonzero high bits can only occur immediately after a host request. The next clock retires or discards this word before another request can arrive. A registered FIFO read hit therefore reconstructs the upper 14 bits as zero. SRAM retains the full 16-bit saturating timestamp.
2. **Shared `CRC` Unit**:
   - `crc_state` resets to `32'h0000_0000` on `rst_n=0`.
   - `CRC_RD_LO`/`CRC_RD_HI` observe pre-edge `crc_state`.
   - If both cores execute `CRC_RST`/`CRC_FEED_BIT` on the exact same cycle: **Core 0 wins, Core 1's write is ignored**.
3. **Shared `EVT[3:0]`**:
   - Pre-edge `events[3:0]` is visible to both cores. Multiple cores waiting on the same set bit all wake up on that cycle.
   - Edge update: `events_next = (events & ~clr_mask) | set_mask` (**Set/TRIG wins over Clear**).

### Autonomous Hardware Edge-Capture Engine (`dmem`)
- **Arm (`CAP_CTL 1` or `WR_CTRL[5]=1`)**: sets `cap_armed <= 1`, `cap_count <= 10'd0`, `cap_delta <= 16'd0`, `cap_prev <= packed_pins` and clears the FIFO and `drain_addr` on that edge. No old record retires or bypasses on re-arm. SRAM itself is retained. Only the new count describes valid trace data.
- **Stop (`CAP_CTL 2`)**: wins over arm, inhibits new edges immediately and preserves the count. Older records drain on every available port clock, including STOP itself. Automatic stop at 512 also permits draining. Global reset discards queued records and inhibits the SRAM port.
- **Active Sampling (`cap_armed == 1`)**:
  - Every `clk` cycle computes `edge_hit = (((packed_pins ^ cap_prev) & CAP_MASK) != 16'h0000)`.
  - If `edge_hit` and neither control bit is set, the engine records `{cap_delta, packed_pins}` for address `cap_count[8:0]`, increments `cap_count <= cap_count + 1`, resets `cap_delta <= 16'd0`. If `(CAP_TRIG_MASK != 16'h0000) && (((packed_pins ^ CAP_TRIG_VAL) & CAP_TRIG_MASK) == 16'h0000)`, asserts `set_mask[3] = 1` (`EVT[3]`). If `cap_count + 1 == 512`, clears `cap_armed <= 0`.
  - If `!edge_hit`: saturates `cap_delta <= (cap_delta == 16'hFFFF) ? 16'hFFFF : cap_delta + 16'd1`.
  - Updates `cap_prev` every active sampling cycle. Count, delta, history and trigger change on the sample edge regardless of port ownership. A matching sample sets EVT3 on that edge and a waiting core can consume it on the next edge. Draining never replays the trigger.

---

## 6. Host SPI Control, CSR Map & Status Register Specification

The management port uses SPI Mode 0 (`CPOL=0, CPHA=0`, MSB first). SCLK, MOSI and CS_N are inputs synchronized by two flip-flops. The slave consumes their pre-edge second-stage values. Deselecting aborts any partial trailing byte or word and preserves completed writes. Allow at least six chip clocks with CS_N high between frames and keep SCLK low at selection.

The parser arms after two consecutive synchronized CS_N high samples.
A single high sample aborts a partial frame and leaves the parser disarmed.
Both CS_N stages reset high, so the first frame can start with CS_N held low
through reset. Keep SCLK low until that frame starts.

**MISO is an output.** The rising `clk` edge detecting a synchronized SCLK fall updates `miso_q`. Synchronous deselection or reset clears it. For a DMEM request on edge N the SRAM or queued word is latched into `read_q` on N+1, ahead of the first synchronized fall at N+3. No SRAM data or bit selector drives the pin combinationally.

**Digital simulation boundary** is `SCLK ≤ clk/6` (8 MHz at nominal 48 MHz) with at least three chip clocks high and three low. The tests use ideal pin timing. Synchronization phase, board delays, jitter, host setup/hold and duty cycle determine the usable board rate. Start at 1 MHz and measure at the host pins before increasing it. See [routed timing and sensitivity](SIGNOFF.md).

### Host Command Table (`CMD[7:0]`)
| `CMD` | Name | Frame (MOSI → MISO) | Exact Behavior |
|---|---|---|---|
| `0x01` | `PING` | `0x00, 0x00` → `0x57, 0x46` | Chip ID `"WF"` (`0x5746`) |
| `0x02` | `RD_STATUS` | 4 dummy → `{status0, status1, faults, sys_stat}` | Snapshot taken when `CMD 0x02` finishes shifting in (see bit layout below) |
| `0x03` | `WR_CTRL` | `{ctrl_byte}` | Bit 0: `c0_run`; Bit 1: `c1_run`; Bit 2: `c0_rst`; Bit 3: `c1_rst`; Bit 4: `step_mode` (forces `c0_run=c1_run=0`); Bit 5: `cap_arm`; Bit 6: `clr_faults` (clears both cores' pre-edge faults and pre-edge `irq_sw_sticky`); Bit 7: ignored |
| `0x04` | `WR_CSR` | `{csr_addr, data_hi, data_lo}` | Write 16-bit CSR (invalid addr ignored; `0x00`/`0x01` ignored + `FAULT_LOAD` on running core(s) if either core running) |
| `0x05` | `RD_CSR` | `{csr_addr, 0x00, 0x00}` → `{dummy, data_hi, data_lo}` | Read 16-bit CSR (invalid addr returns `16'h0000`) |
| `0x10` / `0x11` | `LOAD_IMEM0/1` | `{addr_hi, addr_lo, w0_hi, w0_lo, ...}` | Burst write 16b words; if `coreX_run == 1`: write blocked & sets `FAULT_LOAD`; if `addr >= 512`: ignored (no wrap) |
| `0x12` / `0x13` | `RD_IMEM0/1` | `{addr_hi, addr_lo, dummy...}` → readback | Burst read 16b words; if `coreX_run == 1`: returns `0x0000` & sets `FAULT_LOAD`; if `addr >= 512`: returns `0x0000` |
| `0x20` / `0x21` | `WR_DMEM` / `RD_DMEM` | `{addr_hi, addr_lo, 32b words...}` | Burst write/read 32b words in `dmem`; `addr >= 512` ignored/returns `0` |
| `0x30` / `0x31` | `PUSH_TX0/1` | `{len, b0, ...}` | Push bytes into Core 0/1 TX FIFO; extra bytes when full (4 bytes) dropped safely |
| `0x32` / `0x33` | `POP_RX0/1` | `{dummy...}` → `{count, b0, ...}` | First returned byte = snapshot `count (0..4)`, followed by `count` popped bytes; extra clocks return `0x00` |
| `0x40` | `DEBUG_STEP` | `{core_mask}` | Single-cycle step halted non-`done` cores selected by `core_mask[1:0]` (running or `done` bits ignored) |

### Exact `RD_STATUS` 4-Byte Layout
- **Byte 0 (`status0`)**: `[0]=c0_run`, `[1]=c0_done`, `[2]=c0_tx_empty`, `[3]=!c0_rx_empty`, `[4]=!c0_xrx_empty`, `[5]=|c0_faults`, `[7:6]=2'b00`
- **Byte 1 (`status1`)**: `[0]=c1_run`, `[1]=c1_done`, `[2]=c1_tx_empty`, `[3]=!c1_rx_empty`, `[4]=!c1_xrx_empty`, `[5]=|c1_faults`, `[7:6]=2'b00`
- **Byte 2 (`faults`)**: `[0]=c0_OWN`, `[1]=c0_STK`, `[2]=c0_DL`, `[3]=c0_LOAD`, `[4]=c1_OWN`, `[5]=c1_STK`, `[6]=c1_DL`, `[7]=c1_LOAD`
- **Byte 3 (`sys_stat`)**: `[0]=cap_armed`, `[1]=(cap_count==512)`, `[2]=irq_sw_sticky`, `[3]=!IRQ_N`, `[7:4]=events[3:0]`

### Exact 16-Bit CSR Address Map
| `csr_addr` | Name | Access | Reset | Fields (`[15:0]`) |
|---|---|---|---|---|
| `0x00` | `PIN_OWN_MASK` | RW (halted) | `16'h0000` | `[7:0]=c0_own`, `[15:8]=c1_own` (effective `c1_own = data[15:8] & ~data[7:0]`) |
| `0x01` | `AUX_OWN_MASK` | RW (halted) | `16'h0000` | `[5:0]=c0_aux_own`, `[13:8]=c1_aux_own` (effective `c1_aux_own = data[13:8] & ~data[5:0]`) |
| `0x02` | `SYS_CFG` | RW | `16'h1C00` | `[3:0] reserved (reads zero, ignores writes)`, `[8]=EXT_RUN_GATE`, `[9]=ALLOW_UNBOUNDED_EVT`, `[10]=IRQ_EN_RX`, `[11]=IRQ_EN_FAULT`, `[12]=IRQ_EN_SW` (others `0`) |
| `0x03` | `CRC_POLY_LO` | RW | `16'h0000` | `crc_poly[15:0]` |
| `0x04` | `CRC_POLY_HI` | RW | `16'h0000` | `crc_poly[31:16]` |
| `0x05` | `CRC_INIT_LO` | RW | `16'h0000` | `crc_seed[15:0]` |
| `0x06` | `CRC_INIT_HI` | RW | `16'h0000` | `crc_seed[31:16]` |
| `0x07` | `CRC_CFG` | RW | `16'h0007` | `[4:0]=width_minus_1` (`0..31` → width `1..32`), `[8]=reflected` |
| `0x08` | `CAP_MASK` | RW | `16'h0000` | Edge-detect mask over `packed_pins[15:0]` |
| `0x09` | `CAP_TRIG_MASK` | RW | `16'h0000` | Trigger compare mask (`0` disables trigger) |
| `0x0A` | `CAP_TRIG_VAL` | RW | `16'h0000` | Trigger target value |
| `0x10` | `DBG_CORE0_PC` | RO | `16'h0000` | `{7'b0, c0_pc[8:0]}` |
| `0x11` | `DBG_CORE1_PC` | RO | `16'h0000` | `{7'b0, c1_pc[8:0]}` |
| `0x12` | `DBG_CORE0_FAULT_PC` | RO | `16'h0000` | `{7'b0, c0_fault_pc[8:0]}` |
| `0x13` | `DBG_CORE1_FAULT_PC` | RO | `16'h0000` | `{7'b0, c1_fault_pc[8:0]}` |
| `0x14` | `DBG_CAP_CNT` | RO | `16'h0000` | `[9:0]=cap_count`, `[14]=(cap_count==512)`, `[15]=cap_armed` |
| `0x15` | `DBG_EVENTS` | RO | `16'h0000` | `{12'b0, events[3:0]}` |

### Sticky status on a rising edge

**Reset has highest priority. Otherwise a new set wins over clear**, as for `EVT[3:0]`. A clear affects only bits held before the edge, even when the same cause recurs.

- Per core, `faults_next = (faults & ~clear_mask) | raised` in `{LOAD, DL, STK, OWN}` order. The mask is `1111` for `WR_CTRL[6]` or local `CLR_FAULT`, otherwise `0100` for local `DL_SYNC`, otherwise `0000`. A blocked host access on the clearing edge still sets `FAULT_LOAD`.
- Any new cause captures the pre-edge `EX_PC` in `FAULT_PC`, including a host interlock or a repeated fault. Clearing alone leaves the last fault address intact.
- The shared software interrupt follows `irq_sw_next = (irq_sw_sticky & ~clr_faults) | (|(irq & ~core_rst))`. Each bit of `irq` denotes a core executing `SYS IRQ`. Neither `CLR_FAULT` nor `DL_SYNC` clears the software interrupt.
- `rst_n=0` resets both cores and shared sticky state. `core_rst[i]=1` resets core `i` (including `FAULTS=0` and `FAULT_PC=0`) even with RUN asserted, and suppresses that core's new IRQ request. It leaves the peer's request eligible. Only global reset or `WR_CTRL[6]` clears a previously latched shared software interrupt.

### `IRQ_N` Output Qualification
`irq_active = (irq_sw_sticky & SYS_CFG[12]) | ((|c0_faults | |c1_faults) & SYS_CFG[11]) | ((!c0_rx_empty | !c1_rx_empty) & SYS_CFG[10])`  
`uo_out[1] (IRQ_N) = ~irq_active`

---

## 7. Firmware timing at 48 MHz

| Firmware | Clock budget | Digital test condition |
|---|---|---|
| UART 8N1 | 417 or 48 clocks per bit | Nominal 115,200 baud or 1 Mbaud, RX tested with ±1% skew |
| SPI master and slave | 24, 12 or 6 clocks per half-period | Modes 0–3 at 1, 2 and 4 MHz. The slave also runs at 100 kHz with 240 clocks per half-period. |
| I²C master | `HOLD=60` in the routed regression | Repeated START, 197-clock stretch and NACK handling |
| USB low-speed packets | 32 clocks per bit | 1.5 Mbit/s nominal, RX tested with ±1.5% skew |
| UART to SPI bridge | 48 clocks per UART bit, 24 per SPI bit | One pair of bytes per 16-bit transaction |
| Inline relay | 64 clocks per bit | EVT0 schedules the tap. Capture can separately signal EVT3. |

The [I²C model fixture](../tools/test_toolchain.py) writes `A0 42`, sends a
repeated START and `A1`, then receives `A6 39`. Without stretching, SCL rises
are 487–497 clocks apart for `HOLD=236` and 135–145 for `HOLD=60`, excluding
the repeated-START gaps of 731 and 203 clocks. Both periods include instruction
overhead and the two-clock input synchronization delay. See [firmware](../programs/README.md) for wiring and
[verification](VERIFICATION.md) for the routed test cases.
