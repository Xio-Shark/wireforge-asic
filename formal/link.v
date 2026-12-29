// SPDX-License-Identifier: Apache-2.0
`default_nettype none
// Observe both endpoints after flattening. In particular, the Capture
// rate invariant is a conclusion of the chip proof, never an assumption.
module link(input wire clk, rst_n, ena, input wire [7:0] ui_in, uio_in);
  wire live, cap_live, timed, edges_ok, spaced, allowed;
  wire [7:0] host_idle, cap_idle;
  tt_um_xioshark_wireforge dut (
      .clk(clk), .rst_n(rst_n), .ena(ena), .ui_in(ui_in), .uio_in(uio_in),
      .live(live), .cap_live(cap_live), .timed(timed), .edges_ok(edges_ok),
      .spaced(spaced), .allowed(allowed), .host_idle(host_idle), .cap_idle(cap_idle)
  );
  always @(posedge clk) begin
    assert (live == cap_live);
    if (live) begin
      assert (host_idle == cap_idle);
      if (timed) assert (spaced && (!edges_ok || allowed));
    end
  end
endmodule
