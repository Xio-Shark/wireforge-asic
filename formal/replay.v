// SPDX-License-Identifier: Apache-2.0
`timescale 1ns/1ps
`default_nettype none

// Independent Icarus replay on the original, uninstrumented top and IHP SRAM.
module replay;
  reg clk = 0;
  always #10.415 clk = !clk;
  integer cycle;
  initial begin
    for (cycle = 0; cycle < 650; cycle = cycle + 1)
      @(negedge clk);
    $finish;
  end

  genvar i;
  generate for (i = 0; i < 2; i = i + 1) begin : trial
    wire rst_n;
    wire [7:0] ui_in, uo_out, uio_out, uio_oe;
    spi_stream host(clk, i == 1, rst_n, ui_in);
    tt_um_xioshark_wireforge dut(
        .clk(clk), .rst_n(rst_n), .ui_in(ui_in), .uio_in(8'b0), .ena(1'b1),
        .uo_out(uo_out), .uio_out(uio_out), .uio_oe(uio_oe)
    );
    always @(posedge clk) begin
      if (dut.im_men[0] && dut.im_wen[0])
        $display("clr=%b t=%0d IMEM0[%0d] <= %h", i == 1, cycle, dut.pc[0], dut.im_data);
      if (dut.ctrl_we)
        $display("clr=%b t=%0d WR_CTRL=%h", i == 1, cycle, dut.host.byte_in);
      if (dut.cores[0].core.own_fault) begin
        $display("clr=%b t=%0d execute=%b ex_pc=%d ir=%h own=%h raised=%b clear_faults=%b reset=%b",
            i == 1, cycle, dut.cores[0].core.execute, dut.cores[0].core.ex_pc,
            dut.cores[0].core.ir, dut.c0_own, dut.cores[0].core.raised,
            dut.clear_faults, dut.core_reset[0]);
        #1;
        $display("clr=%b t=%0d post faults=%b fault_pc=%d run=%b IRQ_N=%b oe=%h out=%h",
            i == 1, cycle, dut.faults[0], dut.fault_pc[0], dut.run[0],
            uo_out[1], uio_oe, uio_out);
      end
      if (cycle == 649)
        $display("clr=%b t=%0d done=%b faults=%b IRQ_N=%b",
            i == 1, cycle, dut.done[0], dut.faults[0], uo_out[1]);
    end
  end endgenerate
endmodule
