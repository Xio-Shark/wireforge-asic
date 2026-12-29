// SPDX-License-Identifier: Apache-2.0
`default_nettype none

// Mode 0, six core clocks per bit and one bit of deselection between frames.
// Only WR_CTRL[6] in the last frame varies. No forced core state or SRAM data.
module spi_stream(input wire clk, clr, output wire rst_n, output wire [7:0] ui_in);
  reg [2:0] phase = 0;
  reg [6:0] slot = 0;
  always @(posedge clk) begin
    if (phase == 5) begin
      phase <= 0;
      slot <= slot + 1'b1;
    end else
      phase <= phase + 1'b1;
  end

  // From the first RUN edge to PIN_SET: refill + DELAY 99 + execute = 102 clocks.
  wire [106:0] stream = {
      1'b0, 24'h100000, 16'h1063, 16'h5001, 16'h0100,
      1'b0, 16'h0301,
      1'b0, 8'h03, 1'b0, clr, 6'b000001
  };
  wire cs_n = slot == 0 || slot == 73 || slot == 90 || slot > 106;
  wire sclk = !cs_n && phase >= 3;
  wire mosi = cs_n ? 1'b0 : stream[106 - slot];
  assign rst_n = slot != 0;
  assign ui_in = {5'b0, cs_n, mosi, sclk};
endmodule

`ifdef FORMAL
module spi_fault(input wire clk);
  (* anyconst *) reg clr;
  wire rst_n;
  wire [7:0] ui_in, uio_oe, uio_out, uo_out, own;
  wire [1:0] resets, runs;
  wire [8:0] ex_pc, fault_pc;
  wire [15:0] ir;
  wire [3:0] faults;
  wire execute, clearing, own_fault;
  spi_stream host(clk, clr, rst_n, ui_in);
  tt_um_xioshark_wireforge dut (
      .clk(clk), .rst_n(rst_n), .ena(1'b1), .ui_in(ui_in), .uio_in(8'h00),
      .uio_oe(uio_oe), .uio_out(uio_out), .uo_out(uo_out),
      .resets(resets), .runs(runs), .clearing(clearing),
      .own0(own), .exec0(execute), .ir0(ir), .ex_pc0(ex_pc),
      .fault_pc0(fault_pc), .faults0(faults), .own_fault0(own_fault)
  );

  // Independent ISA decode of PIN_SET 0,1. Clearing is deliberately unrestricted.
  wire denied = rst_n && !resets[0] && execute && ir == 16'h5001 && !own[0];
  reg check_fault = 0;
  reg [9:0] cycle = 0;
  always @(posedge clk) begin
    cycle <= cycle + 1'b1;
    check_fault <= denied;
    if (cycle == 641) assert (denied && ex_pc == 1 && clearing == clr);
    if (denied)
      assert (own_fault);
    if (check_fault) begin
      assert (fault_pc == $past(ex_pc));
      assert (uio_oe[0] == 0 && uio_out[0] == 0);
      assert (faults[0]);
      assert (!uo_out[1]);
    end
  end
endmodule
`endif
