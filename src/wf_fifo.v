// SPDX-License-Identifier: Apache-2.0
`default_nettype none

module wf_fifo #(parameter WIDTH = 8) (
    input  wire             clk,
    input  wire             rst_n,
    input  wire             push,
    input  wire [WIDTH-1:0] din,
    input  wire             pop,
    output wire [WIDTH-1:0] dout,
    output reg  [2:0]       count
);
  reg [WIDTH-1:0] words [0:3];
  reg [1:0] head, tail;
  // Both decisions use old occupancy, including simultaneous push and pop.
  wire take = pop && count != 0;
  wire put = push && count != 4;
  assign dout = words[head];

  integer i;
  always @(posedge clk) begin
    if (!rst_n) begin
      count <= 0;
      head <= 0;
      tail <= 0;
      for (i = 0; i < 4; i = i+1)
        words[i] <= 0;
    end else begin
      if (put) begin
        words[tail] <= din;
        tail <= tail + 1'b1;
      end
      if (take)
        head <= head + 1'b1;
      if (put != take)
        count <= put ? count + 1'b1 : count - 1'b1;
    end
  end
endmodule
