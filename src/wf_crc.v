// SPDX-License-Identifier: Apache-2.0
`default_nettype none

module wf_crc (
    input  wire        clk, rst_n,
    input  wire [31:0] poly, seed,
    input  wire [4:0]  width_m1,
    input  wire        reflected,
    input  wire [1:0]  wr, feed, din,
    output reg  [31:0] state
);
  wire [31:0] reversed;
  genvar i;
  generate
    for (i = 0; i < 32; i = i+1) begin : reverse_poly
      assign reversed[i] = poly[31-i];
    end
  endgenerate

  // CSR polynomial is always in normal order. Reverse only the active width.
  wire [31:0] mask = 32'hffff_ffff >> ~width_m1;
  wire [31:0] taps = reflected ? reversed >> ~width_m1 : poly;
  wire [31:0] shifted = reflected ? ((state & mask) >> 1) : (state << 1);
  wire mix = (reflected ? state[0] : state[width_m1]) ^ (wr[0] ? din[0] : din[1]);
  wire [31:0] next_bit = shifted ^ (taps & {32{mix}});

  always @(posedge clk) begin
    if (!rst_n)
      state <= 0;
    else if (|wr)
      state <= ((wr[0] ? feed[0] : feed[1]) ? next_bit : seed) & mask;
  end
endmodule
