// SPDX-License-Identifier: Apache-2.0
`timescale 1ns/1ps
module tb;
  reg clk, rst_n, ena;
  reg [7:0] ui_in, uio_in;
  wire [7:0] uo_out, uio_out, uio_oe;
  tt_um_xioshark_wireforge dut (.*);

  // Let signed timing checks install delayed pins before driving clock or data.
  initial begin
    $sdf_annotate("timing.sdf", dut);
    #1 clk = 0;
    forever begin
      #10.417 clk = 1;
      #10.416 clk = 0;
    end
  end
  integer segment;
  integer measurements;
  initial measurements = $fopen("miso.tsv", "w");
  realtime launch;
  always @(posedge clk) launch = $realtime;
  always @(uo_out[0])
    if (rst_n && (uo_out[0] === 1'b0 || uo_out[0] === 1'b1))
      $fdisplay(measurements, "%0d %b %0t", segment, uo_out[0], $realtime - launch);
  // Read-only timing probes. All stimulus and functional checks use pads.
  integer mem_log, wire_log;
  realtime ram_launch;
  initial begin
    mem_log = $fopen("ram.tsv", "w");
    wire_log = $fopen("clock.tsv", "w");
  end
  always @(posedge dut.clkbuf_regs_0_clk.A)
    if (rst_n && segment == 1) $fdisplay(wire_log, "%0t", $realtime - launch);
  always @(posedge dut.dmem.A_CLK) ram_launch = $realtime;
  always @(dut.dmem.A_DOUT[0])
    if (rst_n && segment != 0 && (dut.dmem.A_DOUT[0] === 1'b0 || dut.dmem.A_DOUT[0] === 1'b1))
      $fdisplay(mem_log, "%b %0t", dut.dmem.A_DOUT[0], $realtime - ram_launch);
endmodule
