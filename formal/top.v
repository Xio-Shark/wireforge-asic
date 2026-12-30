// SPDX-License-Identifier: Apache-2.0
`default_nettype none

`ifdef BUS_WITNESS
// Two CSR writes followed by RUN both, six chip clocks per SPI bit.
// Initial IMEM words are symbolic. The proof still uses synchronous IHP RAM.
module top_safety(input wire clk);
  reg [2:0] phase = 0;
  reg [6:0] slot = 0;
  always @(posedge clk) begin
    if (phase == 5) begin
      phase <= 0;
      slot <= slot + 1'b1;
    end else phase <= phase + 1'b1;
  end
  wire [82:0] stream = {1'b0, 32'h04000201, 1'b0, 32'h04010201, 1'b0, 16'h0303};
  wire cs_n = !slot || slot == 33 || slot == 66 || slot > 82;
  wire [7:0] ui_in = {5'b0, cs_n, cs_n ? 1'b0 : stream[82-slot], !cs_n && phase >= 3};
  wire rst_n = slot != 0;
  wire ena = 1'b1;
  wire [7:0] uio_in = 0;
`else
module top_safety(input wire clk, rst_n, ena, input wire [7:0] ui_in, uio_in);
`endif
  wire [7:0] uio_oe, uio_out, uo_out;
  wire [7:0] ui_first, ui_second, uio_first, uio_second;
  wire [11:0] observed_pins;
  wire qualified;
  wire registered_miso, issued, requested;
  wire [1:0] runs, dones, writes, accesses;
  wire [1:0] loads, resets;
  wire [3:0] faults0, faults1;
  wire [7:0] own0, own1, oe0, oe1, out0, out1;
  wire [5:0] aux_mask0, aux_mask1, aux0, aux1;

  tt_um_xioshark_wireforge dut (
      .clk(clk), .rst_n(rst_n), .ena(ena), .ui_in(ui_in), .uio_in(uio_in),
      .uio_oe(uio_oe), .uio_out(uio_out), .uo_out(uo_out),
      .observed_pins(observed_pins), .qualified(qualified),
      .ui_first(ui_first), .ui_second(ui_second), .uio_first(uio_first), .uio_second(uio_second),
      .registered_miso(registered_miso), .issued(issued), .requested(requested),
      .runs(runs), .dones(dones), .writes(writes), .accesses(accesses),
      .load_requests(loads), .resets(resets), .faults0(faults0), .faults1(faults1),
      .own0(own0), .own1(own1), .oe0(oe0), .oe1(oe1), .out0(out0), .out1(out1),
      .aux_mask0(aux_mask0), .aux_mask1(aux_mask1), .aux0(aux0), .aux1(aux1)
  );

  wire [7:0] c0_oe_eff = oe0 & own0;
  wire [7:0] c1_oe_eff = oe1 & own1;
  wire [5:0] c0_aux_eff = aux0 & aux_mask0;
  wire [5:0] c1_aux_eff = aux1 & aux_mask1;

  // No power-up state assumptions. Reset can also be reasserted mid-run.
  reg sampled = 0, reset_seen = 0;
  always @(posedge clk) begin
    sampled <= 1;
    if (sampled && !$past(rst_n)) begin
      assert (uio_oe == 0 && uio_out == 0);
      assert (uo_out == 8'h02 && runs == 0 && dones == 0);
`ifdef BROKEN_RESET
      assert (uo_out[1] == 0);
`endif
`ifndef BUS_WITNESS
      cover (rst_n && uo_out == 8'h02 && runs == 0 && uio_oe == 0 && uio_out == 0); // reset
`endif
    end
    if (!rst_n) reset_seen <= 1;
    // No input stability or initial reset assumption. Check both sampled
    // stages, including the reset bubble on either of the previous edges.
    assert (observed_pins == {ui_second[7:4], uio_second});
    if (sampled) begin
      assert ({ui_first,uio_first} == $past(rst_n ? {ui_in,uio_in} : 16'h0400));
      assert ({ui_second,uio_second} == $past(rst_n ? {ui_first,uio_first} : 16'h0400));
      if ($past(sampled) && $past(rst_n) && $past(rst_n,2)) begin
        assert (observed_pins == $past({ui_in[7:4],uio_in},2));
`ifndef BUS_WITNESS
        cover (reset_seen && &observed_pins && !ui_in && !uio_in); // cdc_toggle
`endif
      end
    end
`ifndef BUS_WITNESS
    if (sampled && $past(sampled) && $past(rst_n) && $past(rst_n,2)) begin
      cover (reset_seen && !ui_second[2] && qualified && $past(ui_second[2]) && $past(ui_second[2],2)); // cs_ready
      cover (reset_seen && !ui_second[2] && !qualified && $past(ui_second[2]) && !$past(ui_second[2],2)); // cs_glitch
    end
`endif
    assert (uo_out[0] == registered_miso && issued == requested);
    assert ((own0 & own1) == 0 && (aux_mask0 & aux_mask1) == 0);
    assert ((c0_oe_eff & c1_oe_eff) == 0 && (c0_aux_eff & c1_aux_eff) == 0);
    assert (uio_oe == (c0_oe_eff | c1_oe_eff));
    assert (uio_out == ((out0 & own0) | (out1 & own1)));
    assert (uo_out[7:2] == (c0_aux_eff | c1_aux_eff));
    assert ((runs & accesses) == 0);
    if (sampled) begin
      assert ((runs & writes) == 0);
      if ($past(rst_n && loads[0] && !resets[0])) assert (faults0[3]);
      if ($past(rst_n && loads[1] && !resets[1])) assert (faults1[3]);
    end
`ifdef BUS_WITNESS
    cover (slot > 82 && runs == 3 && c0_oe_eff == 1 && c1_oe_eff == 2 &&
           c0_aux_eff == 1 && c1_aux_eff == 2 && uio_out == 3); // dual_drive
`endif
  end
endmodule
