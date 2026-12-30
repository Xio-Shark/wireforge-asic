# SPDX-License-Identifier: Apache-2.0
"""Select with make -C test PROBES=0 COCOTB_TEST_MODULES=test_post_freeze."""
import json
import os
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge
from tools import test_post_freeze as peers


class Pins(peers.Port):
    def __init__(self, dut):
        self.dut = dut
        dut.ena.value = 1
        cocotb.start_soon(Clock(dut.clk, 20830, unit="ps").start(start_high=False))

    async def edge(self, ui, uio, rst_n):
        d = self.dut
        d.ui_in.value = ui
        d.uio_in.value = uio
        d.rst_n.value = int(rst_n)
        if not self.cycles:
            await RisingEdge(d.clk)
        await FallingEdge(d.clk)
        return int(d.uo_out.value), int(d.uio_out.value), int(d.uio_oe.value)


@cocotb.test()
async def onewire(dut):
    await peers.onewire(Pins(dut))


@cocotb.test()
async def dht(dut):
    await peers.dht(Pins(dut))


@cocotb.test()
async def flagship(dut):
    trace = await peers.flagship(Pins(dut))
    if path := os.getenv("WF_GLS_TRACE"):
        Path(path).write_text(json.dumps(trace, separators=(",", ":")) + "\n")


@cocotb.test()
async def lin(dut):
    await peers.lin(Pins(dut))


@cocotb.test()
async def ps2(dut):
    await peers.ps2(Pins(dut))


@cocotb.test()
async def can20a(dut):
    await peers.can20a(Pins(dut))


@cocotb.test()
async def swd(dut):
    await peers.swd(Pins(dut))


@cocotb.test()
async def hdlc(dut):
    await peers.hdlc(Pins(dut))


@cocotb.test()
async def nec(dut):
    await peers.nec(Pins(dut))


@cocotb.test()
async def mdio(dut):
    await peers.mdio(Pins(dut))


@cocotb.test()
async def manchester(dut):
    await peers.manchester(Pins(dut))


@cocotb.test()
async def dmx512(dut):
    await peers.dmx512(Pins(dut))


@cocotb.test()
async def i2s(dut):
    await peers.i2s(Pins(dut))


@cocotb.test()
async def pulse_width(dut):
    await peers.pulse_width(Pins(dut))


@cocotb.test()
async def ws2812b(dut):
    await peers.ws2812b(Pins(dut))


@cocotb.test()
async def jtag(dut):
    await peers.jtag(Pins(dut))
