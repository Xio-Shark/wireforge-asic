"""WireForge ISA v0.3. One GoldenModel.step() models one rising chip clock."""

from collections import deque
from functools import partial

TO, C, Z, N = 8, 4, 2, 1
TIME_MASK = 0xFFFFFF
FAULT_OWN = "FAULT_OWN"
FAULT_STK = "FAULT_STK"
FAULT_DL = "FAULT_DL"
FAULT_LOAD = "FAULT_LOAD"


class CRC:
    """CSR values keep all 32 bits. The LFSR uses the selected width."""

    def __init__(self, width=8, poly=0, seed=0, reflected=False):
        if not (1 <= width <= 32 and 0 <= poly < 1 << width and 0 <= seed < 1 << width):
            raise ValueError("invalid CRC parameters")
        self.width = width
        self.poly = poly
        self.seed = seed
        self.reflected = reflected
        self.state = 0

    @property
    def mask(self):
        return (1 << self.width) - 1

    def feed(self, bit):
        state = self.state & self.mask
        poly = self.poly & self.mask
        if self.reflected:
            mix = (state & 1) ^ bit
            state >>= 1
            poly = int(f"{poly:0{self.width}b}"[::-1], 2)
        else:
            mix = (state >> (self.width - 1)) ^ bit
            state = (state << 1) & self.mask
        self.state = state ^ poly if mix else state


class Capture:
    def __init__(self, mask=0, trigger_mask=0, trigger_value=0):
        self.mask = mask
        self.trigger_mask = trigger_mask
        self.trigger_value = trigger_value
        self.armed = False
        self.count = self.delta = self.previous = 0
        self.fifo = deque()

    @property
    def drain_addr(self):
        return self.count - len(self.fifo)

    def read(self, dmem, addr):
        if self.drain_addr <= addr < self.count:
            queued = self.fifo[addr - self.drain_addr]
            if queued is not None:
                return queued
        return dmem[addr]

    def store(self, dmem, addr, value):
        dmem[addr] = value
        if self.drain_addr <= addr < self.count:
            self.fifo[addr - self.drain_addr] = None  # already superseded in SRAM

    def arm(self, pins):
        self.previous = pins
        self.fifo.clear()
        self.count = self.delta = 0
        self.armed = True

    def clock(self, chip, control):
        """Record the event now. Arbitration retires the oldest word separately."""
        pins = chip.pins
        if control & 2:
            self.armed = False
        elif control & 1:
            self.arm(pins)
        elif self.armed:
            changed = (pins ^ self.previous) & self.mask
            self.previous = pins
            if not changed:
                self.delta = min(0xFFFF, self.delta + 1)
                return
            self.fifo.append(self.delta << 16 | pins)
            self.count += 1
            self.delta = 0
            if self.trigger_mask and not (pins ^ self.trigger_value) & self.trigger_mask:
                chip.trigger(3)
            if self.count == 512:
                self.armed = False


class Core:
    def __init__(self, index):
        self.index = index
        self.run = self.done = False
        self.pc = self.ex_pc = self.age = 0
        self.ex = None
        self.regs = [0] * 4
        self.flags = 0
        self.tim = self.dt = 0
        self.dp = 1
        self.stack = []
        self.tx, self.rx, self.xrx = deque(), deque(), deque()
        self.out = self.oe = self.aux = 0
        self.own = self.aux_own = 0
        self.ptr = 0
        self.memory_result = None
        self.faults = set()
        self.fault_pc = 0
        self.raised = None
        self.irq = False

    def flag(self, mask):
        return bool(self.flags & mask)

    def _flag(self, bit, value):
        self.flags = (self.flags & ~bit) | (bit if value else 0)

    def fault(self, cause):
        # Direct calls outside step() commit immediately. During an edge,
        # keep new causes separate even when the same bit was already set.
        target = self.faults if self.raised is None else self.raised
        target.add(cause)
        self.fault_pc = self.ex_pc

    def _pins(self, mask, out=None, oe=None):
        if mask & ~self.own & (mask if oe is None else oe):
            self.fault(FAULT_OWN)
        mask &= self.own
        if out is not None:
            self.out = (self.out & ~mask) | (out & mask)
        if oe is not None:
            self.oe = (self.oe & ~mask) | (oe & mask)

    def _jump(self, target):
        self.pc = target
        self.ex = None

    def clock(self, chip):
        if self.ex is None:
            self._fetch(chip)
        elif self._execute(chip):
            self.age = 0
            if self.ex is not None and not self.done:
                self._fetch(chip)
        else:
            self.age = min(self.age + 1, 4095)
        self.tim = (self.tim + 1) & TIME_MASK

    def _fetch(self, chip):
        self.ex_pc = self.pc
        self.ex = chip.imem[self.index][self.pc]
        self.pc = (self.pc + 1) & 511

    def _wait(self, match, timeout):
        if match:
            self._flag(TO, False)
            return True
        if self.age + 1 < timeout:
            return False
        self._flag(TO, True)
        return True

    def _sys(self, chip, sub, imm):
        event = imm & 3
        if sub == 1:
            self.done, self.run, self.ex = True, False, None
        elif sub == 2:
            self.irq = True
        elif sub == 3:
            if self.stack:
                self._jump(self.stack.pop())
            else:
                self.fault(FAULT_STK)
        elif sub == 4:
            chip.trigger(event)
        elif sub == 5:
            match = chip.events & (1 << event)
            timeout = (imm >> 2) * 16
            if match:
                chip.clear_event(event)
            elif timeout == 0 and chip.allow_unbounded_evt:
                return False
            return self._wait(match, timeout or 4096)
        elif sub == 6:
            chip.clear_event(event)
        elif sub == 7:
            self.faults.clear()
        return True

    def _alu(self, rd, rs, fn, n):
        a, b = self.regs[rd], self.regs[rs]
        if fn == 14:
            self._flag(Z, not (a >> n & 1))
            return
        if fn in (1, 9):
            result = a + (b if fn == 1 else n)
            self._flag(C, result > 0xFFFF)
        elif fn in (2, 6, 10):
            result = a - (n if fn == 10 else b)
            self._flag(C, result >= 0)
        elif fn in (7, 8):
            result = a << n if fn == 7 else a >> n
            if n:
                self._flag(C, (a >> (16 - n if fn == 7 else n - 1)) & 1)
        elif fn == 15:
            if n & 1:
                result = (a & 0xFF00) | int(f"{a & 255:08b}"[::-1], 2)
            else:
                result = (a >> 8) | ((a & 255) << 8)
        elif fn == 0:
            result = b
        elif fn in (3, 11):
            result = a & (b if fn == 3 else n)
        elif fn in (4, 12):
            result = a | (b if fn == 4 else n)
        elif fn == 5:
            result = a ^ b
        else:  # NOT
            result = ~a
        result &= 0xFFFF
        self._flag(Z, result == 0)
        self._flag(N, result & 0x8000)
        if fn != 6:
            self.regs[rd] = result

    def shift_pin(self, fn, rd, pin, od, pins, direction=0):
        if fn > 5 or pin > (7, 7, 11, 11, 6, 6)[fn]:
            return
        a = self.regs[rd]
        if fn == 4 and od:
            pair = 3 << pin
            if direction:
                self._pins(pair, oe=0)
            else:
                self._pins(pair, 0, pair)
            return
        if fn in (0, 1, 4):
            left = direction if fn == 4 else fn
            bit = (a >> (7 if left else 0)) & 1
            if fn == 4:
                self._pins(3 << pin, (1 if bit else 2) << pin, 3 << pin)
            else:
                self._pins(1 << pin, 0 if od else bit << pin, (not (od and bit)) << pin)
            result = (a << 1) & 0xFFFF if left else a >> 1
        else:
            bit = pins >> pin & 1
            if fn == 5 and bit == (pins >> (pin + 1) & 1):
                self.flags = (self.flags & TO) | Z | (C | N if bit else 0)
                return
            if fn == 3:
                result = (a << 1 | bit) & 0xFFFF
            else:
                result = (a & 0xFF00) | (a >> 1 & 0x7F) | bit << 7
        self.regs[rd] = result
        self._flag(C, bit)
        self._flag(Z, fn != 5 and (result & 255) == 0)
        self._flag(N, False)

    def _condition(self, cond):
        if cond < 4:
            return self.flag(Z if cond < 2 else C) != bool(cond & 1)
        if cond == 4:
            return self.flag(TO)
        return (bool(self.tx), bool(self.xrx), len(self.rx) < 4)[cond - 5]

    def _stream(self, chip, rd, fn):
        if fn in (0, 2):
            fifo = self.tx if fn == 0 else self.xrx
            self._flag(Z, not fifo)
            if fifo:
                self.regs[rd] = fifo.popleft()
        elif fn == 1:
            full = len(self.rx) == 4
            self._flag(C, full)
            if not full:
                self.rx.append(self.regs[rd] & 255)
        else:
            peer = 1 - self.index
            self._flag(C, chip.xrx_full[peer])
            if not chip.xrx_full[peer]:
                chip.xputs.append((peer, self.regs[rd]))

    def _memory(self, chip, rd, rs, fn, n):
        if fn == 0:
            self.ptr = self.regs[rs] & 511
        elif 1 <= fn <= 4:
            if self.memory_result is None:
                if chip.core_request is None:
                    chip.core_request = self, fn, self.regs[rs]
                return False
            if fn in (1, 2):
                self.regs[rd] = self.memory_result
            self.memory_result = None
            if fn in (1, 4) and n & 1:
                self.ptr = (self.ptr + 1) & 511
        elif fn == 5:
            chip.cap_control |= n & 3
        elif fn == 6:
            self.regs[rd] = chip.capture.count
        return True

    def _deadline(self, rd, fn, imm):
        if fn == 0:
            self.dp = self.regs[rd]
        elif fn == 1:
            self.dt = (self.tim + self.dp) & TIME_MASK
            self.faults.discard(FAULT_DL)
        elif fn == 2:
            late = (self.tim - self.dt) & TIME_MASK
            if late & 0x800000:
                return False
            if late:
                self.fault(FAULT_DL)
            self.dt = (self.tim + self.dp) & TIME_MASK
        else:
            self.regs[rd] = self.tim >> 16 if imm & 1 else self.tim & 65535
        return True

    def _execute(self, chip):
        w = self.ex
        op, rd, rs = w >> 12, w >> 10 & 3, w >> 8 & 3
        fn, n = w >> 4 & 15, w & 15
        imm, addr = w & 255, w & 511
        a = self.regs[rd]
        if op == 0:
            return self._sys(chip, w >> 8, imm)
        if op == 1:
            return self.age == w & 4095
        if op == 2:
            self.regs[rd] = (a & 127) | addr << 7 if w & 512 else addr
        elif op == 3:
            self._alu(rd, rs, fn, n)
        elif op == 4:
            self.shift_pin(n, rd, fn, rs & 1, chip.pins, rs >> 1)
        elif op == 5:
            if rs == 0:
                if fn > 7 or n > 3:
                    return True
                mask = 1 << fn
                if n == 2:
                    self._pins(mask, oe=0)
                elif n == 3:
                    self._pins(mask, self.out ^ mask)
                else:
                    self._pins(mask, n << fn, mask)
            elif rs == 1:
                if fn > 11:
                    return True
                bit = chip.pins >> fn & 1
                self._flag(Z, not bit)
                self.regs[rd] = a & ~1 | bit
            elif rs == 2:
                self._pins(255, a & 255, a >> 8)
            else:
                self.regs[rd] = chip.bus
        elif op == 6:
            pin = w >> 6 & 15
            if pin > 11:
                return True
            bit = chip.pins >> pin & 1
            prev = chip.previous >> pin & 1
            match = (not bit, bit, bit and not prev, prev and not bit)[rd]
            return self._wait(match, (w & 63) * 16 or 4096)
        elif op == 7 or (op == 8 and self._condition(w >> 9 & 7)):
            self._jump(addr)
        elif op == 9:
            if len(self.stack) == 4:
                self.fault(FAULT_STK)
                return True
            self.stack.append(self.pc)
            self._jump(addr)
        elif op == 10:
            self.regs[rd] = (a - 1) & 65535
            if self.regs[rd]:
                self._jump(addr)
        elif op == 11:
            self._stream(chip, rd, rs)
        elif op == 12:
            chip.crc_op(self, rd, rs, imm)
        elif op == 13:
            return self._memory(chip, rd, rs, fn, n)
        elif op == 14:
            return self._deadline(rd, rs, imm)
        elif op == 15:
            mask = imm >> 2
            if rs == 0:
                mask &= self.aux_own
                self.aux = (self.aux & ~mask) | (mask if n & 1 else 0)
            elif rs == 1:
                self.aux = a & self.aux_own
            elif rs == 2:
                self._pins(mask, out=a)
            else:
                self._pins(mask, oe=a)
        return True


class HostSPI:
    """Mode 0 framing. Sample commands before EX and commit writes at the edge."""

    def __init__(self):
        self.prev = 4
        self.idle_samples = 0
        self.miso = self.bits = self.rx = self.tx = 0
        self.command = self.request = self.commit = self.response = None

    def clock(self, chip, ui):
        rising = ui & 1 and not self.prev & 1
        falling = self.prev & 1 and not ui & 1
        was_idle = self.prev & 4
        self.prev = ui
        self.commit = self.request = None
        if self.response is not None:
            self.data = self.response
            self.tx = self.data >> 24
            self.response = None
        if ui & 4:
            self.idle_samples = min(self.idle_samples + 1, 2) if was_idle else 1
            self.miso = self.bits = self.rx = self.tx = 0
            self.command = None
        elif self.idle_samples < 2:
            return
        elif rising:
            self.rx = self.rx << 1 | ((ui >> 1) & 1)
            self.bits += 1
            if self.bits == 8:
                self.tx = self.byte(chip, self.rx)
                self.bits = self.rx = 0
        elif falling:
            self.miso = self.tx >> (7 - self.bits) & 1

    def byte(self, chip, value):
        if self.command is None:
            self.command = value
            self.pos = self.addr = self.data = self.count = 0
            if value == 0x01:
                return 0x57
            if value in (0x32, 0x33):
                self.count = len(chip.cores[value & 1].rx)
                return self.count
            if value == 0x02:
                self.status = chip.status_bytes()
                return self.status[0]
            return 0

        cmd = self.command
        self.pos += 1
        core = chip.cores[cmd & 1]
        if cmd == 0x01:
            return 0x46 if self.pos == 1 else 0
        if cmd == 0x02 and self.pos < 4:
            return self.status[self.pos]
        if cmd == 0x03 and self.pos == 1:
            chip.cap_control |= value >> 5 & 1
            self.commit = partial(chip.control, value & ~0x20)
        elif cmd == 0x04:
            if self.pos == 1:
                self.addr = value
            elif self.pos == 2:
                self.data = value << 8
            elif self.pos == 3:
                if self.addr in (0, 1):
                    # The interlock tests RUN before a concurrent HALT.
                    chip.write_csr(self.addr, self.data | value)
                else:
                    self.commit = partial(chip.write_csr, self.addr, self.data | value)
        elif cmd == 0x05:
            if self.pos == 1:
                self.data = chip.read_csr(value)
                return self.data >> 8
            if self.pos == 2:
                return self.data & 255
        elif cmd == 0x40 and self.pos == 1:
            self.commit = partial(chip.debug_step, value)
        elif cmd in (0x10, 0x11, 0x12, 0x13, 0x20, 0x21):
            return self.memory(chip, core, value)
        elif cmd in (0x30, 0x31):
            if self.pos == 1:
                self.count = value
            elif self.pos <= self.count + 1 and len(core.tx) < 4:
                self.commit = partial(core.tx.append, value)
        elif cmd in (0x32, 0x33):
            # Pop only after all eight output bits were clocked by the host.
            pop = 2 <= self.pos <= self.count + 1
            if pop:
                self.commit = core.rx.popleft
            if self.pos <= self.count:
                return core.rx[int(pop)]
        return 0

    def memory(self, chip, core, byte):
        shared = self.command in (0x20, 0x21)
        width = 4 if shared else 2
        if self.pos <= 2:
            self.addr = self.addr << 8 | byte
            if self.pos == 1:
                return 0
        offset = (self.pos - 2) % width
        if self.command in (0x12, 0x13, 0x21):
            if not offset:
                self.data = 0
                if self.addr < 512:
                    if shared:
                        self.request = self.addr, None
                    elif core.run:
                        core.fault(FAULT_LOAD)
                    else:
                        self.data = chip.imem[core.index][self.addr]
                self.addr += 1
            return self.data >> (8 * (width - 1 - offset)) & 255

        if self.pos > 2:
            self.data = (self.data << 8) | byte
            if not offset:
                if self.addr < 512:
                    if shared:
                        self.request = self.addr, self.data
                    elif core.run:
                        core.fault(FAULT_LOAD)
                    else:
                        chip.imem[core.index][self.addr] = self.data
                self.addr += 1
                self.data = 0
        return 0


class GoldenModel:
    """SRAM starts zero-filled for tests. Neither logic reset nor core reset erases it."""

    def __init__(self):
        self.imem = [[0] * 512 for _ in range(2)]
        self.dmem = [0] * 512
        self.reset()

    def reset(self):
        self.cycle = 0
        self.cores = [Core(0), Core(1)]
        self.spi = HostSPI()
        self.pins = self.previous = self.bus = 0
        self.sync1 = self.sync2 = 4
        self.uio_sync1 = self.uio_sync2 = 0
        self.sys_cfg = 0x1C00
        self.events = self.step_mask = 0
        self.capture = Capture()
        self.crc = CRC()
        self.irq_sw_sticky = self.step_mode = False
        self.port = None
        self._begin_edge()

    def _begin_edge(self):
        self.crc_write = self.core_request = None
        self.event_pulse = self.clearing = self.cap_control = 0
        self.xputs = []
        self.xrx_full = (len(self.cores[0].xrx) == 4, len(self.cores[1].xrx) == 4)

    @property
    def sys_cfg(self):
        return self.external_gate << 8 | self.allow_unbounded_evt << 9 | self.irq_enable

    @sys_cfg.setter
    def sys_cfg(self, value):
        self.external_gate = bool(value & 0x100)
        self.allow_unbounded_evt = bool(value & 0x200)
        self.irq_enable = value & 0x1C00

    def set_ownership(self, pin0, pin1, aux0=0, aux1=0):
        """Configure both halted cores. Core 0 wins overlaps for UIO and AUX."""
        if any(c.run for c in self.cores):
            raise ValueError("halt both cores before changing ownership")
        if not (0 <= pin0 <= 255 and 0 <= pin1 <= 255 and 0 <= aux0 <= 63 and 0 <= aux1 <= 63):
            raise ValueError("ownership mask outside pin range")
        self.write_csr(0, pin0 | pin1 << 8)
        self.write_csr(1, aux0 | aux1 << 8)

    @property
    def irq_n(self):
        a, b = self.cores
        requests = (
            self.irq_sw_sticky << 12 | bool(a.faults or b.faults) << 11 | bool(a.rx or b.rx) << 10
        )
        return int((requests & self.irq_enable) == 0)

    def status_bytes(self):
        status = bytearray()
        faults = 0
        for c in self.cores:
            status.append(
                c.run
                | c.done << 1
                | (not c.tx) << 2
                | bool(c.rx) << 3
                | bool(c.xrx) << 4
                | bool(c.faults) << 5
            )
            for i, name in enumerate((FAULT_OWN, FAULT_STK, FAULT_DL, FAULT_LOAD)):
                if name in c.faults:
                    faults |= 1 << (4 * c.index + i)
        status.append(faults)
        status.append(
            self.capture.armed
            | (self.capture.count == 512) << 1
            | self.irq_sw_sticky << 2
            | (1 - self.irq_n) << 3
            | self.events << 4
        )
        return bytes(status)

    def write_csr(self, addr, value):
        value &= 0xFFFF
        a, b = self.cores
        if addr in (0, 1):
            if a.run or b.run:
                for c in self.cores:
                    if c.run:
                        c.fault(FAULT_LOAD)
            elif addr == 0:
                a.own = value & 255
                b.own = value >> 8 & ~a.own
            else:
                a.aux_own = value & 63
                b.aux_own = value >> 8 & 63 & ~a.aux_own
        elif addr == 2:
            self.sys_cfg = value
        elif 3 <= addr <= 6:
            field = "poly" if addr <= 4 else "seed"
            shift = 0 if addr & 1 else 16
            old = getattr(self.crc, field)
            setattr(self.crc, field, old & ~(0xFFFF << shift) | value << shift)
        elif addr == 7:
            self.crc.width = (value & 31) + 1
            self.crc.reflected = bool(value & 0x100)
        elif addr == 8:
            self.capture.mask = value
        elif addr == 9:
            self.capture.trigger_mask = value
        elif addr == 10:
            self.capture.trigger_value = value

    def read_csr(self, addr):
        a, b = self.cores
        if addr == 0:
            return a.own | b.own << 8
        if addr == 1:
            return a.aux_own | b.aux_own << 8
        if addr == 2:
            return self.sys_cfg
        if 3 <= addr <= 6:
            word = self.crc.poly if addr <= 4 else self.crc.seed
            return (word if addr & 1 else word >> 16) & 65535
        if addr == 7:
            return (self.crc.width - 1) | self.crc.reflected << 8
        if addr == 8:
            return self.capture.mask
        if addr == 9:
            return self.capture.trigger_mask
        if addr == 10:
            return self.capture.trigger_value
        if addr in (0x10, 0x11):
            return self.cores[addr & 1].pc
        if addr in (0x12, 0x13):
            return self.cores[addr & 1].fault_pc
        if addr == 0x14:
            cap = self.capture
            return cap.count | (cap.count == 512) << 14 | cap.armed << 15
        if addr == 0x15:
            return self.events
        return 0

    def control(self, ctrl):
        self.step_mode = bool(ctrl & 0x10)
        if ctrl & 0x40:
            self.irq_sw_sticky = False
        for i, core in enumerate(self.cores):
            if ctrl & (4 << i):
                self.step_mask &= ~(1 << i)
                reset = Core(i)
                reset.own, reset.aux_own = core.own, core.aux_own
                self.cores[i] = reset
                continue
            if ctrl & 0x40:
                core.faults.clear()
            core.run = not self.step_mode and bool(ctrl & (1 << i))
            if core.run:
                core.done = False
        if ctrl & 0x20:
            self.arm()

    def debug_step(self, mask):
        self.step_mask = sum(
            1 << c.index for c in self.cores if mask & (1 << c.index) and not c.run and not c.done
        )

    def trigger(self, event):
        self.event_pulse |= 1 << event

    def clear_event(self, event):
        self.clearing |= 1 << event

    def arm(self):
        self.capture.arm(self.pins)

    def _arbitrate_dmem(self):
        cap = self.capture
        request = self.spi.request
        if request is not None:
            addr, data = request
            if data is None:
                # A concurrent re-arm invalidates the old trace.
                self.spi.response = (self.dmem[addr] if self.cap_control == 1
                                     else cap.read(self.dmem, addr))
        cap.clock(self, self.cap_control)
        if request is not None:
            self.port = "host"
            if data is not None:
                cap.store(self.dmem, addr, data)
        elif cap.fifo:
            self.port = "capture"
            addr = cap.drain_addr
            word = cap.fifo.popleft()
            if word is not None:
                self.dmem[addr] = word
        elif self.core_request is not None:
            core, fn, value = self.core_request
            self.port = core.index
            word = self.dmem[core.ptr]
            shift = 16 if fn in (2, 4) else 0
            core.memory_result = (word >> shift) & 65535
            if fn in (3, 4):
                self.dmem[core.ptr] = word & ~(65535 << shift) | value << shift
        else:
            self.port = None

    def crc_op(self, core, rd, fn, imm):
        if fn >= 2:
            core.regs[rd] = self.crc.state >> (16 if fn == 3 else 0) & 65535
        elif self.crc_write is None:
            self.crc_write = fn, (imm if imm & 128 else core.regs[rd]) & 1

    def outputs(self):
        out = oe = aux = 0
        for core in self.cores:
            out |= core.out & core.own
            oe |= core.oe & core.own
            aux |= core.aux & core.aux_own
        return aux << 2 | self.irq_n << 1 | self.spi.miso, out, oe

    def step(self, ui_in, uio_in, rst_n=True):
        """Sample pre-edge inputs and return post-edge (uo_out, uio_out, uio_oe)."""
        if not 0 <= ui_in <= 255 or not 0 <= uio_in <= 255:
            raise ValueError("expected 8-bit inputs")
        if not rst_n:
            self.reset()
            return self.outputs()
        self.cycle += 1
        synced = self.sync2
        self.sync2, self.sync1 = self.sync1, ui_in
        aux, uio = synced >> 4, self.uio_sync2
        self.uio_sync2, self.uio_sync1 = self.uio_sync1, uio_in
        self.bus = aux << 12 | uio
        self.previous, self.pins = self.pins, aux << 8 | uio

        self._begin_edge()
        for core in self.cores:
            core.raised = set()
        self.spi.clock(self, synced)
        # First writer wins for CRC and core DMEM. Reads see pre-edge shared state.
        for core in self.cores:
            enabled = core.run and (not self.external_gate or synced & 8)
            stepping = self.step_mask & (1 << core.index) and not core.run and not core.done
            if enabled or stepping:
                core.clock(self)
        self.step_mask = 0

        self._arbitrate_dmem()
        # Keep full timestamps in the reference deque. Independently check
        # the bound used to share the upper timestamp bits in the RTL.
        queued = len(self.capture.fifo)
        gap = self.capture.delta if self.capture.armed and queued else 0
        assert queued + gap <= 4, "capture queue bound exceeded: check SCLK timing"
        if self.crc_write is not None:
            fn, bit = self.crc_write
            if fn == 0:
                self.crc.state = self.crc.seed & self.crc.mask
            else:
                self.crc.feed(bit)
        for target, value in self.xputs:
            self.cores[target].xrx.append(value)
        self.events = (self.events & ~self.clearing) | self.event_pulse
        if self.spi.commit is not None:
            self.spi.commit()
        # Clears have affected only old state. A core reset replaced its
        # Core object, dropping that core's requests but not its peer's.
        for core in self.cores:
            if core.raised:
                core.faults.update(core.raised)
            core.raised = None
            self.irq_sw_sticky |= core.irq
            core.irq = False
        return self.outputs()
