// SPDX-License-Identifier: Apache-2.0
// Reach 4095 from reset with a real held WAIT_EVT 0,0. No state forcing.
module age_witness(input wire clk);
  reg [12:0] tick = 0;
  wire [11:0] age;
  wire [3:0] flags;
  wire held;
  wf_core core (
    .clk(clk), .rst_n(tick != 0), .core_reset(1'b0), .ctrl_we(tick == 1),
    .run_req(1'b1), .step(1'b0), .gate_en(1'b1), .im_access(1'b0),
    .im_dout(16'h0500), .events(4'b0), .unbounded_evt(tick < 4101),
    .im_addr(9'b0), .im_write(1'b0), .pins(12'b0), .prev_pins(12'b0),
    .clear_faults(1'b0), .load_fault(1'b0), .own(8'b0), .aux_own(6'b0),
    .tx_push(1'b0), .rx_pop(1'b0), .tx_data(8'b0), .peer_full(1'b0),
    .peer_push(1'b0), .peer_data(16'b0), .crc_state(32'b0), .cap_count(10'b0),
    .dm_grant(1'b0), .dm_dout(32'b0),
    .seen_age(age), .seen_flags(flags), .seen_held(held)
  );
  always @(posedge clk) begin
    tick <= tick + 1'b1;
    cover (tick == 4102 && $past(&age && held) && $past(&age && held, 3) &&
           !held && !age && flags[3]); // saturated_then_expired
  end
endmodule
