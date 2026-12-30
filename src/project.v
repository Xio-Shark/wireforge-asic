/*
 * Copyright (c) 2026 Xio-Shark
 * SPDX-License-Identifier: Apache-2.0
 */

`default_nettype none

// Tiny Tapeout fixes the top and source names. The PDK black boxes share a file.
`ifdef VERILATOR
`verilator_config
lint_off -rule DECLFILENAME -file "*sram_bb.v"
`verilog
`endif
/* verilator lint_off DECLFILENAME */
module tt_um_xioshark_wireforge (
    input  wire [7:0] ui_in,
    output wire [7:0] uo_out,
    input  wire [7:0] uio_in,
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe,
    input  wire       ena,
    input  wire       clk,
    input  wire       rst_n
);
  /* verilator lint_on DECLFILENAME */
  wire _unused = ena;
  wire [3:0] aux_in_eff;
  (* async_reg = "true" *) reg [7:0] uio_sync1_q, uio_sync2_q;
  always @(posedge clk) begin
    if (!rst_n) begin
      uio_sync1_q <= 8'h00;
      uio_sync2_q <= 8'h00;
    end else begin
      uio_sync1_q <= uio_in;
      uio_sync2_q <= uio_sync1_q;
    end
  end
  wire [11:0] pins = {aux_in_eff, uio_sync2_q};
  reg [11:0] prev_pins;
  wire [7:0] c0_own, raw_c1_own;
  wire [5:0] c0_aux, raw_c1_aux;
  wire [7:0] c1_own = raw_c1_own & ~c0_own;
  wire [5:0] c1_aux = raw_c1_aux & ~c0_aux;
  wire [7:0] outs [0:1];
  wire [7:0] enables [0:1];
  wire [5:0] aux [0:1];
  wire miso, irq_n, gate_en, unbounded_evt;
  wire ctrl_we, clear_faults, cap_arm;
  wire [1:0] run_req, core_reset, step, load_fault;
  wire [1:0] run, done, irq, tx_empty, xrx_empty, xrx_full;
  wire [3:0] faults [0:1];
  wire [8:0] debug_pc [0:1];
  wire [8:0] fault_pc [0:1];

  wire [7:0] tx_data;
  wire [1:0] tx_push, rx_pop, xput;
  wire [7:0] rx_data [0:1];
  wire [2:0] rx_count [0:1];
  wire [15:0] xdata [0:1];
  wire [31:0] crc_poly, crc_seed, crc_state;
  wire [4:0] crc_width_m1;
  wire crc_reflected;
  wire [1:0] crc_wr, crc_feed, crc_bit;

  wire [1:0] im_access, im_men, im_wen, im_ren;
  wire im_write;
  wire [8:0] im_addr;
  wire [15:0] im_data;
  wire [15:0] im_dout [0:1];
  wire [8:0] pc [0:1];
  wire [1:0] dm_req, dm_wr, dm_hi, dm_grant;
  wire [8:0] dm_ptr [0:1];
  wire [15:0] dm_data [0:1];
  wire host_req, host_wr;
  wire [8:0] host_addr;
  wire [31:0] host_data, host_dout;
  wire dm_men, dm_wen, dm_ren;
  wire [8:0] dm_addr;
  wire [31:0] dm_din, dm_dout, dm_bm;
  wire [15:0] cap_mask, trig_mask, trig_value;
  wire [1:0] cap_control [0:1];
  wire cap_armed, trigger;
  wire [9:0] cap_count;
  reg [3:0] events;
  wire [3:0] event_set [0:1];
  wire [3:0] event_clear [0:1];

  always @(posedge clk) begin
    if (!rst_n) begin
      prev_pins <= 0;
      events <= 0;
    end else begin
      prev_pins <= pins;
      events <= (events & ~(event_clear[0] | event_clear[1])) |
                event_set[0] | event_set[1] | {trigger, 3'b0};
    end
  end

  wf_host_spi host (
      .clk(clk), .rst_n(rst_n), .ui_in(ui_in), .aux_in_eff(aux_in_eff),
      .miso(miso), .irq_n(irq_n), .gate_en(gate_en), .unbounded_evt(unbounded_evt),
      .run(run), .done(done), .irq(irq), .tx_empty(tx_empty), .xrx_empty(xrx_empty),
      .faults0(faults[0]), .faults1(faults[1]), .events(events),
      .pc0(debug_pc[0]), .pc1(debug_pc[1]), .fault_pc0(fault_pc[0]), .fault_pc1(fault_pc[1]),
      .ctrl_we(ctrl_we), .run_req(run_req), .core_reset(core_reset), .step(step),
      .clear_faults(clear_faults), .cap_arm(cap_arm), .load_fault(load_fault),
      .c0_own(c0_own), .raw_c1_own(raw_c1_own), .c1_own(c1_own),
      .c0_aux(c0_aux), .raw_c1_aux(raw_c1_aux), .c1_aux(c1_aux),
      .rx_count0(rx_count[0]), .rx_count1(rx_count[1]),
      .rx_data0(rx_data[0]), .rx_data1(rx_data[1]),
      .tx_data(tx_data), .tx_push(tx_push), .rx_pop(rx_pop),
      .crc_poly(crc_poly), .crc_seed(crc_seed), .crc_width_m1(crc_width_m1),
      .crc_reflected(crc_reflected), .cap_mask(cap_mask), .trig_mask(trig_mask),
      .trig_value(trig_value), .cap_armed(cap_armed), .cap_count(cap_count),
      .im_access(im_access), .im_write(im_write), .im_addr(im_addr), .im_data(im_data),
      .im_dout0(im_dout[0]), .im_dout1(im_dout[1]),
      .dm_req(host_req), .dm_wr(host_wr), .dm_addr(host_addr), .dm_data(host_data),
      .dm_dout(host_dout)
  );

  genvar i;
  generate
    for (i = 0; i < 2; i = i+1) begin : cores
      wf_core core (
          .clk(clk), .rst_n(rst_n), .ctrl_we(ctrl_we), .run_req(run_req[i]),
          .core_reset(core_reset[i]), .clear_faults(clear_faults), .step(step[i]),
          .gate_en(gate_en), .load_fault(load_fault[i]), .unbounded_evt(unbounded_evt),
          .run(run[i]), .done(done[i]), .faults(faults[i]), .fault_pc(fault_pc[i]),
          .irq(irq[i]), .im_access(im_access[i]), .im_write(im_write), .im_addr(im_addr),
          .im_dout(im_dout[i]), .pc_q(pc[i]), .debug_pc(debug_pc[i]),
          .im_men(im_men[i]), .im_ren(im_ren[i]), .im_wen(im_wen[i]),
          .pins(pins), .prev_pins(prev_pins), .own(i == 0 ? c0_own : c1_own),
          .aux_own(i == 0 ? c0_aux : c1_aux), .out_q(outs[i]), .oe_q(enables[i]),
          .aux_q(aux[i]), .tx_push(tx_push[i]), .rx_pop(rx_pop[i]), .tx_data(tx_data),
          .rx_data(rx_data[i]), .rx_count(rx_count[i]), .tx_empty(tx_empty[i]),
          .xrx_empty(xrx_empty[i]), .xrx_full(xrx_full[i]), .peer_full(xrx_full[1-i]),
          .peer_push(xput[1-i]), .peer_data(xdata[1-i]), .xput(xput[i]), .xdata(xdata[i]),
          .events(events), .event_set(event_set[i]), .event_clear(event_clear[i]),
          .crc_state(crc_state), .crc_wr(crc_wr[i]), .crc_feed(crc_feed[i]), .crc_bit(crc_bit[i]),
          .cap_count(cap_count), .cap_control(cap_control[i]), .dm_req(dm_req[i]),
          .dm_wr(dm_wr[i]), .dm_hi(dm_hi[i]), .dm_ptr(dm_ptr[i]), .dm_data(dm_data[i]),
          .dm_grant(dm_grant[i]), .dm_dout(dm_dout)
      );
    end
  endgenerate

  wf_crc crc (
      .clk(clk), .rst_n(rst_n), .poly(crc_poly), .seed(crc_seed),
      .width_m1(crc_width_m1), .reflected(crc_reflected),
      .wr(crc_wr), .feed(crc_feed), .din(crc_bit), .state(crc_state)
  );

  wf_dmem_cap capture (
      .clk(clk), .rst_n(rst_n), .pins(pins), .cap_mask(cap_mask),
      .trig_mask(trig_mask), .trig_value(trig_value),
      .control(cap_control[0] | cap_control[1] | {1'b0, cap_arm}),
      .armed(cap_armed), .count(cap_count), .trigger(trigger),
      .host_req(host_req), .host_wr(host_wr), .host_addr(host_addr),
      .host_data(host_data), .sram_dout(dm_dout), .host_dout(host_dout),
      .core_req(dm_req), .core_wr(dm_wr), .core_hi(dm_hi), .core_grant(dm_grant),
      .addr0(dm_ptr[0]), .addr1(dm_ptr[1]), .data0(dm_data[0]), .data1(dm_data[1]),
      .men(dm_men), .wen(dm_wen), .ren(dm_ren), .addr(dm_addr), .din(dm_din), .bm(dm_bm)
  );

  RM_IHPSG13_1P_512x16_c2_bm_bist imem0 (
      .A_CLK(clk), .A_MEN(im_men[0]), .A_WEN(im_wen[0]), .A_REN(im_ren[0]),
      .A_ADDR(pc[0]), .A_DIN(im_data), .A_DOUT(im_dout[0]),
      .A_BM({16{im_wen[0]}}), .A_DLY(1'b1),
      .A_BIST_CLK(1'b0), .A_BIST_EN(1'b0), .A_BIST_MEN(1'b0),
      .A_BIST_WEN(1'b0), .A_BIST_REN(1'b0), .A_BIST_ADDR(9'b0),
      .A_BIST_DIN(16'b0), .A_BIST_BM(16'b0)
  );

  RM_IHPSG13_1P_512x16_c2_bm_bist imem1 (
      .A_CLK(clk), .A_MEN(im_men[1]), .A_WEN(im_wen[1]), .A_REN(im_ren[1]),
      .A_ADDR(pc[1]), .A_DIN(im_data), .A_DOUT(im_dout[1]),
      .A_BM({16{im_wen[1]}}), .A_DLY(1'b1),
      .A_BIST_CLK(1'b0), .A_BIST_EN(1'b0), .A_BIST_MEN(1'b0),
      .A_BIST_WEN(1'b0), .A_BIST_REN(1'b0), .A_BIST_ADDR(9'b0),
      .A_BIST_DIN(16'b0), .A_BIST_BM(16'b0)
  );

  RM_IHPSG13_1P_512x32_c2_bm_bist dmem (
      .A_CLK(clk), .A_MEN(dm_men), .A_WEN(dm_wen), .A_REN(dm_ren),
      .A_ADDR(dm_addr), .A_DIN(dm_din), .A_DOUT(dm_dout),
      .A_BM(dm_bm), .A_DLY(1'b1),
      .A_BIST_CLK(1'b0), .A_BIST_EN(1'b0), .A_BIST_MEN(1'b0),
      .A_BIST_WEN(1'b0), .A_BIST_REN(1'b0), .A_BIST_ADDR(9'b0),
      .A_BIST_DIN(32'b0), .A_BIST_BM(32'b0)
  );

  assign uio_out = (outs[0] & c0_own) | (outs[1] & c1_own);
  assign uio_oe = (enables[0] & c0_own) | (enables[1] & c1_own);
  assign uo_out = {(aux[0] & c0_aux) | (aux[1] & c1_aux), irq_n, miso};
endmodule
