// SPDX-License-Identifier: Apache-2.0
`default_nettype none

module wf_host_spi (
    input  wire        clk, rst_n,
    input  wire [7:0]  ui_in,
    output wire [3:0]  aux_in_eff,
    output wire        miso, irq_n, gate_en, unbounded_evt,
    input  wire [1:0]  run, done, irq, tx_empty, xrx_empty,
    input  wire [3:0]  faults0, faults1, events,
    input  wire [8:0]  pc0, pc1, fault_pc0, fault_pc1,
    output wire        ctrl_we, clear_faults, cap_arm,
    output wire [1:0]  run_req, core_reset, load_fault,
    output reg  [1:0]  step,
    output reg  [7:0]  c0_own, raw_c1_own,
    output reg  [5:0]  c0_aux, raw_c1_aux,
    input  wire [7:0]  c1_own,
    input  wire [5:0]  c1_aux,

    input  wire [2:0]  rx_count0, rx_count1,
    input  wire [7:0]  rx_data0, rx_data1,
    output wire [7:0]  tx_data,
    output wire [1:0]  tx_push, rx_pop,

    output reg  [31:0] crc_poly, crc_seed,
    output reg  [4:0]  crc_width_m1,
    output reg         crc_reflected,
    output reg  [15:0] cap_mask, trig_mask, trig_value,
    input  wire        cap_armed,
    input  wire [9:0]  cap_count,

    output wire [1:0]  im_access,
    output wire        im_write,
    output wire [8:0]  im_addr,
    output reg  [15:0] im_data,
    input  wire [15:0] im_dout0, im_dout1,
    output wire        dm_req, dm_wr,
    output wire [8:0]  dm_addr,
    output wire [31:0] dm_data,
    input  wire [31:0] dm_dout
);
  localparam [7:0] PING = 8'h01, STATUS = 8'h02, CTRL = 8'h03,
      WR_CSR = 8'h04, RD_CSR = 8'h05, WR_DM = 8'h20, RD_DM = 8'h21,
      DEBUG_STEP = 8'h40;
  (* async_reg = "true" *) reg [7:0] sync1_q, sync2_q;
  reg sclk_prev;
  always @(posedge clk) begin
    if (!rst_n) begin
      sync1_q <= 8'h04;
      sync2_q <= 8'h04;
      sclk_prev <= 0;
    end else begin
      sync1_q <= ui_in;
      sync2_q <= sync1_q;
      sclk_prev <= sync2_q[0];
    end
  end

  wire deselect = sync2_q[2];
  // A one-clock CS glitch aborts the old frame but cannot arm a new one.
  // The two idle reset samples also qualify a selection held across reset.
  reg idle_q, frame_ready;
  always @(posedge clk) begin
    if (!rst_n) begin
      idle_q <= 0;
      frame_ready <= 0;
    end else begin
      idle_q <= deselect;
      if (deselect)
        frame_ready <= idle_q;
    end
  end
  wire rising = frame_ready && !deselect && sync2_q[0] && !sclk_prev;
  wire falling = frame_ready && !deselect && !sync2_q[0] && sclk_prev;
  reg [2:0] bits;
  reg [6:0] shift;
  wire [7:0] byte_in = {shift, sync2_q[1]};
  wire byte_end = rising && &bits;
  reg commanded;
  reg [7:0] cmd;
  reg [2:0] pos;  // number of complete payload bytes, saturating
  reg [7:0] remaining, header;
  reg [23:0] payload;
  wire body = byte_end && commanded;
  wire [1:0] selected = cmd[0] ? 2'b10 : 2'b01;
  wire [2:0] rx_len = byte_in[0] ? rx_count1 : rx_count0;
  wire push_cmd = cmd[7:1] == 7'h18;
  wire pop_cmd = cmd[7:1] == 7'h19;
  assign tx_data = byte_in;
  assign tx_push = (body && push_cmd && pos != 0 && remaining != 0) ? selected : 0;
  assign rx_pop = (body && pop_cmd && pos != 0 && remaining != 0) ? selected : 0;
  assign ctrl_we = body && cmd == CTRL && pos == 0;
  assign run_req = byte_in[4] ? 2'b0 : byte_in[1:0];
  assign core_reset = ctrl_we ? byte_in[3:2] : 0;
  assign cap_arm = ctrl_we && byte_in[5];
  assign clear_faults = ctrl_we && byte_in[6];

  reg external_gate, infinite_evt, irq_sw_sticky;
  reg [2:0] irq_enable;
  assign aux_in_eff = sync2_q[7:4];
  assign gate_en = !external_gate || sync2_q[3];
  assign unbounded_evt = infinite_evt;
  wire rx0 = rx_count0 != 0;
  wire rx1 = rx_count1 != 0;
  wire [2:0] irq_sources = {irq_sw_sticky, |{faults1, faults0}, rx1 || rx0};
  assign irq_n = ~|(irq_sources & irq_enable);
  wire [7:0] stat0 = {2'b0, |faults0, !xrx_empty[0], rx0, tx_empty[0], done[0], run[0]};
  wire [7:0] stat1 = {2'b0, |faults1, !xrx_empty[1], rx1, tx_empty[1], done[1], run[1]};
  wire [7:0] sys_stat = {events, !irq_n, irq_sw_sticky, cap_count[9], cap_armed};
  wire [31:0] status = {stat0, stat1, faults1, faults0, sys_stat};

  wire csr_write = body && cmd == WR_CSR && pos == 2;
  wire [15:0] csr_in = {payload[7:0], byte_in};
  wire own_blocked = csr_write && header <= 1 && |run;
  reg [15:0] csr_out;
  always @* begin
    case (byte_in)
      8'h00: csr_out = {c1_own, c0_own};
      8'h01: csr_out = {2'b0, c1_aux, 2'b0, c0_aux};
      8'h02: csr_out = {3'b0, irq_enable, infinite_evt, external_gate, 8'b0};
      8'h03: csr_out = crc_poly[15:0];
      8'h04: csr_out = crc_poly[31:16];
      8'h05: csr_out = crc_seed[15:0];
      8'h06: csr_out = crc_seed[31:16];
      8'h07: csr_out = {7'b0, crc_reflected, 3'b0, crc_width_m1};
      8'h08: csr_out = cap_mask;
      8'h09: csr_out = trig_mask;
      8'h0a: csr_out = trig_value;
      8'h10: csr_out = {7'b0, pc0};
      8'h11: csr_out = {7'b0, pc1};
      8'h12: csr_out = {7'b0, fault_pc0};
      8'h13: csr_out = {7'b0, fault_pc1};
      8'h14: csr_out = {cap_armed, cap_count[9], 4'b0, cap_count};
      8'h15: csr_out = {12'b0, events};
      default: csr_out = 0;
    endcase
  end

  always @(posedge clk) begin
    if (!rst_n) begin
      c0_own <= 0;
      raw_c1_own <= 0;
      c0_aux <= 0;
      raw_c1_aux <= 0;
      infinite_evt <= 0;
      external_gate <= 0;
      irq_enable <= 3'b111;
      irq_sw_sticky <= 0;
      step <= 0;
      crc_poly <= 0;
      crc_seed <= 0;
      crc_width_m1 <= 7;
      crc_reflected <= 0;
      cap_mask <= 0;
      trig_mask <= 0;
      trig_value <= 0;
    end else begin
      step <= (body && cmd == DEBUG_STEP && pos == 0) ? byte_in[1:0] & ~run & ~done : 0;
      irq_sw_sticky <= (irq_sw_sticky && !clear_faults) || |(irq & ~core_reset);
      if (csr_write && !own_blocked) begin
        case (header)
          8'h00: {raw_c1_own, c0_own} <= csr_in;
          8'h01: {raw_c1_aux, c0_aux} <= {csr_in[13:8], csr_in[5:0]};
          8'h02: {irq_enable, infinite_evt, external_gate} <= csr_in[12:8];
          8'h03: crc_poly[15:0] <= csr_in;
          8'h04: crc_poly[31:16] <= csr_in;
          8'h05: crc_seed[15:0] <= csr_in;
          8'h06: crc_seed[31:16] <= csr_in;
          8'h07: {crc_reflected, crc_width_m1} <= {csr_in[8], csr_in[4:0]};
          8'h08: cap_mask <= csr_in;
          8'h09: trig_mask <= csr_in;
          8'h0a: trig_value <= csr_in;
          default: begin end
        endcase
      end
    end
  end

  wire im_cmd = cmd[7:2] == 6'h04;
  wire dm_cmd = cmd == WR_DM || cmd == RD_DM;
  wire reading = (im_cmd && cmd[1]) || cmd == RD_DM;
  reg [1:0] offset;
  reg [9:0] address;
  wire last = dm_cmd ? &offset : offset[0];
  wire word_end = pos >= 2 && last;
  wire new_word = body && (pos == 1 || word_end);
  // Bit 9 is sticky overflow. An arbitrarily long frame cannot wrap to 0.
  wire [9:0] next_addr = pos == 1 ? {|header[7:1], header[0], byte_in} : address;
  wire access_word = body && (word_end || (reading && pos == 1)) && !next_addr[9];
  wire [1:0] im_attempt = (im_cmd && access_word) ? selected : 0;
  assign im_access = im_attempt & ~run;
  assign load_fault = (im_attempt | {2{own_blocked}}) & run;
  assign im_write = !cmd[1];
  assign im_addr = next_addr[8:0];

  // Decode DMEM before the last bit. Only the synchronized bit edge and
  // the last address/data bit are still needed when issuing the request.
  reg dm_slot;
  always @(posedge clk) begin
    if (!rst_n || deselect)
      dm_slot <= 0;
    else if (rising && bits == 6)
      dm_slot <= commanded && dm_cmd && (word_end || (cmd == RD_DM && pos == 1))
                 && !(pos == 1 ? |header[7:1] : address[9]);
  end
  // The host owns this edge. RD_DM returns in time for the next
  // synchronized SCLK fall, including a hit in the capture write queue.
  assign dm_req = byte_end && dm_slot;
  assign dm_wr = !cmd[0];
  assign dm_addr = next_addr[8:0];
  assign dm_data = {payload, byte_in};

  reg [31:0] reply;
  always @(posedge clk) begin
    if (!rst_n || deselect) begin
      bits <= 0;
      shift <= 0;
      commanded <= 0;
      cmd <= 0;
      pos <= 0;
      header <= 0;
      payload <= 0;
      remaining <= 0;
      address <= 0;
      offset <= 0;
      reply <= 0;
    end else if (rising) begin
      bits <= bits + 1'b1;
      shift <= {shift[5:0], sync2_q[1]};
      if (byte_end) begin
        if (!commanded) begin
          commanded <= 1;
          cmd <= byte_in;
          case (byte_in)
            PING: reply <= 32'h5746_0000;
            STATUS: reply <= status;
            8'h32, 8'h33: begin
              reply <= {5'b0, rx_len, 24'b0};
              remaining <= {5'b0, rx_len};
            end
            default: reply <= 0;
          endcase
        end else begin
          if (!(&pos)) pos <= pos + 1'b1;
          if (pos == 0) header <= byte_in;
          payload <= {payload[15:0], byte_in};
          if (cmd == RD_CSR && pos == 0)
            reply <= {csr_out, 16'b0};
          else
            reply <= {reply[23:0], 8'b0};

          if (push_cmd && pos == 0)
            remaining <= byte_in;
          else if ((push_cmd || pop_cmd) && pos != 0 && remaining != 0)
            remaining <= remaining - 1'b1;

          if (im_cmd || dm_cmd) begin
            if (pos >= 2) offset <= last ? 0 : offset + 1'b1;
            if (pos == 1 && !reading)
              address <= next_addr;
            else if (new_word)
              address <= next_addr[9] ? 10'd512 : next_addr + 1'b1;
          end
        end
      end
    end
  end

  reg im_wait, im_return, dm_return;
  reg [31:0] read_q;
  wire [15:0] im_word = cmd[0] ? im_dout1 : im_dout0;
  wire [31:0] read_word = dm_return ? dm_dout :
                          im_return ? {im_word, 16'b0} : read_q;
  always @(posedge clk) begin
    if (!rst_n) begin
      im_data <= 0;
      im_wait <= 0;
      im_return <= 0;
      dm_return <= 0;
      read_q <= 0;
    end else begin
      if (|im_access && im_write)
        im_data <= {payload[7:0], byte_in};
      im_wait <= |im_access && !im_write;
      im_return <= im_wait;
      dm_return <= dm_req && !dm_wr;
      if (deselect || new_word)
        read_q <= 0;
      else if (im_return || dm_return)
        read_q <= read_word;
    end
  end

  reg [7:0] tx_byte;
  always @* begin
    tx_byte = reply[31:24];
    if (reading && pos >= 2) begin
      case (offset)
        0: tx_byte = read_q[31:24];
        1: tx_byte = read_q[23:16];
        2: tx_byte = read_q[15:8];
        3: tx_byte = read_q[7:0];
      endcase
    end else if (pop_cmd && pos != 0 && remaining != 0)
      tx_byte = cmd[0] ? rx_data1 : rx_data0;
  end

  (* keep *) reg miso_q;
  assign miso = miso_q;
  always @(posedge clk) begin
    if (!rst_n || deselect)
      miso_q <= 0;
    else if (falling)
      miso_q <= tx_byte[~bits];
  end
endmodule
