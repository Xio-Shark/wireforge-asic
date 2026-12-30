"""WireForge v0.3 MicroPython host. Supply a Mode 0, MSB-first SPI and a CS Pin.

Start at 1 MHz on a board. At nominal clk=48 MHz the digital simulation
limit is 8 MHz with at least three chip clocks per half-period. Check CS,
MISO setup and hold, and board delays before increasing SCLK.
All 16 inputs (SPI, RUN_EN, AUX and UIO) have two synchronization stages.
SYS_CFG resets to 0x1C00. When ALLOW_UNBOUNDED_EVT is cleared after age
saturates, an unmatched WAIT_EVT expires on the next active clock.
"""

START_SCLK_HZ = 1_000_000

PIN_OWN_MASK = 0x00
AUX_OWN_MASK = 0x01
SYS_CFG = 0x02
CRC_POLY_LO = 0x03
CRC_POLY_HI = 0x04
CRC_INIT_LO = 0x05
CRC_INIT_HI = 0x06
CRC_CFG = 0x07
CAP_MASK = 0x08
CAP_TRIG_MASK = 0x09
CAP_TRIG_VAL = 0x0A
DBG_CORE0_PC = 0x10
DBG_CORE1_PC = 0x11
DBG_CORE0_FAULT_PC = 0x12
DBG_CORE1_FAULT_PC = 0x13
DBG_CAP_CNT = 0x14
DBG_EVENTS = 0x15

# All 16 inputs are synchronized. SYS_CFG[3:0] are reserved (read zero).
EXT_RUN_GATE = 0x0100
ALLOW_UNBOUNDED_EVT = 0x0200  # WAIT_EVT age saturates at 4095 even when unbounded.
IRQ_EN_RX = 0x0400
IRQ_EN_FAULT = 0x0800
IRQ_EN_SW = 0x1000


def _core(index):
    if index not in (0, 1):
        raise ValueError("core must be 0 or 1")
    return index


def _address(addr, count):
    if not (0 <= addr < 512 and 1 <= count <= 512 - addr):
        raise ValueError("burst outside SRAM")
    return bytes((addr >> 8, addr & 255))


class WireForge:
    def __init__(self, spi, cs):
        self.spi = spi
        self.cs = cs
        self.cs.value(1)

    def _transfer(self, command, payload=b"", read=0):
        tx = bytes((command,)) + payload + bytes(read)
        rx = bytearray(len(tx))
        self.cs.value(0)
        try:
            self.spi.write_readinto(tx, rx)
        finally:
            self.cs.value(1)
        return bytes(rx[1 + len(payload) :])

    def ping(self):
        return int.from_bytes(self._transfer(0x01, read=2), "big")

    def rd_status(self):
        return self._transfer(0x02, read=4)

    def status(self):
        """Decode one atomic RD_STATUS snapshot. Fault nibbles are LOAD, DL, STK, OWN."""
        raw = self.rd_status()
        cores = []
        for i in (0, 1):
            flags = raw[i]
            cores.append(
                {
                    "run": bool(flags & 1),
                    "done": bool(flags & 2),
                    "tx_empty": bool(flags & 4),
                    "rx_valid": bool(flags & 8),
                    "xrx_valid": bool(flags & 16),
                    "faults": (raw[2] >> (4 * i)) & 15,
                }
            )
        return {
            "cores": cores,
            "cap_armed": bool(raw[3] & 1),
            "cap_full": bool(raw[3] & 2),
            "irq_sw_sticky": bool(raw[3] & 4),
            "irq_active": bool(raw[3] & 8),
            "events": raw[3] >> 4,
        }

    def wr_ctrl(self, ctrl):
        if not 0 <= ctrl <= 255:
            raise ValueError("expected control byte")
        self._transfer(0x03, bytes((ctrl,)))

    def control(self, run=0, reset=0, step_mode=False, cap_arm=False, clear_faults=False):
        """Replace both run bits. run and reset are two-bit core masks."""
        if not (0 <= run <= 3 and 0 <= reset <= 3):
            raise ValueError("expected core masks 0..3")
        self.wr_ctrl(
            run | reset << 2 | bool(step_mode) << 4 | bool(cap_arm) << 5 | bool(clear_faults) << 6
        )

    def wr_csr(self, addr, value):
        self._transfer(0x04, bytes((addr, value >> 8, value & 255)))

    def rd_csr(self, addr):
        return int.from_bytes(self._transfer(0x05, bytes((addr,)), 2), "big")

    def set_ownership(self, pin0, pin1, aux0=0, aux1=0):
        """Call with both cores halted. Core 0 wins overlaps."""
        if not (0 <= pin0 <= 255 and 0 <= pin1 <= 255 and 0 <= aux0 <= 63 and 0 <= aux1 <= 63):
            raise ValueError("ownership mask outside pin range")
        self.wr_csr(PIN_OWN_MASK, pin0 | pin1 << 8)
        self.wr_csr(AUX_OWN_MASK, aux0 | aux1 << 8)

    def configure_crc(self, width, poly, seed=0, reflected=False):
        """Use normal polynomial notation without the leading term. Firmware issues CRC_RST."""
        if not (1 <= width <= 32 and 0 <= poly < 1 << width and 0 <= seed < 1 << width):
            raise ValueError("invalid CRC parameters")
        self.wr_csr(CRC_POLY_LO, poly & 65535)
        self.wr_csr(CRC_POLY_HI, poly >> 16)
        self.wr_csr(CRC_INIT_LO, seed & 65535)
        self.wr_csr(CRC_INIT_HI, seed >> 16)
        self.wr_csr(CRC_CFG, (width - 1) | bool(reflected) << 8)

    def configure_capture(self, mask, trigger_mask=0, trigger_value=0):
        """Program the capture comparators. Arm separately with control(cap_arm=True)."""
        if not (0 <= mask <= 65535 and 0 <= trigger_mask <= 65535 and 0 <= trigger_value <= 65535):
            raise ValueError("expected 16-bit capture settings")
        self.wr_csr(CAP_MASK, mask)
        self.wr_csr(CAP_TRIG_MASK, trigger_mask)
        self.wr_csr(CAP_TRIG_VAL, trigger_value)

    def _write(self, cmd, addr, words, width):
        payload = bytearray(_address(addr, len(words)))
        for word in words:
            if not 0 <= word < 1 << (8 * width):
                raise ValueError("word too wide")
            payload.extend(word.to_bytes(width, "big"))
        self._transfer(cmd, bytes(payload))

    def _read(self, cmd, addr, count, width):
        data = self._transfer(cmd, _address(addr, count), count * width)
        return [int.from_bytes(data[i : i + width], "big") for i in range(0, len(data), width)]

    def load_imem(self, core, words, addr=0, verify=False):
        """Halt the target before loading. Words travel MSB first."""
        self._write(0x10 + _core(core), addr, words, 2)
        if verify and self.rd_imem(core, addr, len(words)) != list(words):
            raise OSError("IMEM readback mismatch")

    def rd_imem(self, core, addr=0, count=1):
        return self._read(0x12 + _core(core), addr, count, 2)

    def wr_dmem(self, addr, words):
        """Commit each complete word. Future capture edges can reuse its address."""
        self._write(0x20, addr, words, 4)

    def rd_dmem(self, addr=0, count=1):
        """Each word includes older queued edges. A burst is not an atomic snapshot."""
        return self._read(0x21, addr, count, 4)

    def push_tx(self, core, data):
        """Caller must ensure there are enough free slots."""
        if not 1 <= len(data) <= 4:
            raise ValueError("expected 1..4 bytes")
        self._transfer(0x30 + _core(core), bytes((len(data),)) + bytes(data))

    def pop_rx(self, core):
        data = self._transfer(0x32 + _core(core), read=5)
        if data[0] > 4:
            raise OSError("invalid RX count")
        return data[1 : 1 + data[0]]

    def debug_step(self, mask):
        if not 1 <= mask <= 3:
            raise ValueError("expected core mask 1..3")
        self._transfer(0x40, bytes((mask,)))
