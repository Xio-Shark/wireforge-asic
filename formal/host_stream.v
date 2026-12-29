// SPDX-License-Identifier: Apache-2.0
`default_nettype none
// One arbitrary 56-bit frame. Optionally deselect after the first dummy bit.
// Clock and data are driven only in the witness run.
module host_stream(input wire clk, input wire [1:0] run, irq,
                   input wire [31:0] dm_dout);
  (* anyconst *) reg [55:0] frame;
  (* anyconst *) reg stop_early;
  reg [2:0] phase = 0;
  reg [5:0] slot = 0;
  always @(posedge clk) begin
    if (phase == 5) begin
      phase <= 0;
      slot <= slot + 1'b1;
    end else phase <= phase + 1'b1;
  end
  wire cs_n = !slot || slot > 56 || (stop_early && slot > 25);
  wire [7:0] ui_in = {5'b0, cs_n, cs_n ? 1'b0 : frame[56-slot], !cs_n && phase >= 3};
  wf_host_spi host (
      .clk(clk), .rst_n(slot != 0), .ui_in(ui_in), .run(run), .irq(irq),
      .dm_dout(dm_dout), .done(2'b0), .tx_empty(2'b0), .xrx_empty(2'b0),
      .faults0(4'b0), .faults1(4'b0), .events(4'b0), .pc0(9'b0), .pc1(9'b0),
      .fault_pc0(9'b0), .fault_pc1(9'b0), .c1_own(8'b0), .c1_aux(6'b0),
      .rx_count0(3'b0), .rx_count1(3'b0), .rx_data0(8'b0), .rx_data1(8'b0),
      .cap_armed(1'b0), .cap_count(10'b0), .im_dout0(16'b0), .im_dout1(16'b0)
  );
endmodule
