// SPDX-License-Identifier: Apache-2.0
`default_nettype none
// Pin-only witness: configure the mask, arm, then issue four 24-bit read
// headers spaced by 150 clocks. Read the last queued sample MSB first.
module collision(input wire clk);
  reg [2:0] phase = 0;
  reg [7:0] slot = 0;
  always @(posedge clk) begin
    if (phase == 5) begin
      phase <= 0;
      slot <= slot + 1'b1;
    end else phase <= phase + 1'b1;
  end
  wire [149:0] stream = {1'b0, 32'h04080001, 1'b0, 16'h0320,
                         {4{1'b0, 24'h2101c1}}};
  wire cs_n = !slot || slot == 33 || slot == 50 || slot == 75 || slot == 100 ||
              slot == 125 || slot > 181;
  wire [7:0] ui_in = {5'b0, cs_n, slot > 149 ? 1'b0 : stream[149-slot], !cs_n && phase >= 3};
  // Advance the pin waveform by the two new synchronizer clocks.
  wire toggle = slot > 74 || (slot == 74 && phase >= 3);
  wire [7:0] uio_in = {6'b0, toggle, toggle && phase[0]};
  wire [7:0] uo_out;
  wire [9:0] samples, retired;
  wire [31:0] response;
  wire bypass, issued;
  tt_um_xioshark_wireforge dut (
      .clk(clk), .rst_n(slot != 0), .ui_in(ui_in), .uio_in(uio_in), .ena(1'b1),
      .uo_out(uo_out), .samples(samples), .retired(retired),
      .response(response), .issued(issued), .bypass(bypass)
  );
  reg [3:0] requests = 0;
  reg saw_full = 0;
  reg [31:0] serial = 0;
  always @(posedge clk) begin
    if (slot && issued) requests <= requests + 1'b1;
    if (slot == 150 && phase == 0)
      saw_full <= requests == 4 && samples == 451 && retired == 447 && bypass && response == 2;
    if (slot >= 150 && phase == 3)
      serial <= {serial[30:0], uo_out[0]};
    cover (slot == 181 && phase == 4 && saw_full && samples == 512 &&
           retired == 512 && serial == 2); // pin_bypass
  end
endmodule
