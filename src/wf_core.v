// SPDX-License-Identifier: Apache-2.0
`default_nettype none

module wf_core (
    input  wire        clk, rst_n,
    input  wire        ctrl_we, run_req, core_reset, clear_faults, step, gate_en,
    input  wire        load_fault, unbounded_evt,
    output reg         run, done,
    output reg  [3:0]  faults,
    output reg  [8:0]  fault_pc,
    output wire        irq,

    input  wire        im_access, im_write,
    input  wire [8:0]  im_addr,
    input  wire [15:0] im_dout,
    output reg  [8:0]  pc_q,
    output wire [8:0]  debug_pc,
    output wire        im_men, im_ren,
    output reg         im_wen,

    input  wire [11:0] pins, prev_pins,
    input  wire [7:0]  own,
    input  wire [5:0]  aux_own,
    output reg  [7:0]  out_q, oe_q,
    output reg  [5:0]  aux_q,

    input  wire        tx_push, rx_pop,
    input  wire [7:0]  tx_data,
    output wire [7:0]  rx_data,
    output wire [2:0]  rx_count,
    output wire        tx_empty, xrx_empty, xrx_full,
    input  wire        peer_full, peer_push,
    input  wire [15:0] peer_data,
    output wire        xput,
    output wire [15:0] xdata,

    input  wire [3:0]  events,
    output wire [3:0]  event_set, event_clear,
    input  wire [31:0] crc_state,
    output wire        crc_wr, crc_feed, crc_bit,
    input  wire [9:0]  cap_count,
    output wire [1:0]  cap_control,
    output wire        dm_req, dm_wr, dm_hi,
    output reg  [8:0]  dm_ptr,
    output wire [15:0] dm_data,
    input  wire        dm_grant,
    input  wire [31:0] dm_dout
);
  reg [15:0] regs [0:3];
  reg [8:0] stack [0:3];
  reg [2:0] sp;
  (* keep *) reg [3:0] flags;
  wire _unused_negative = flags[0];  // ISA v0.3 has no branch on N.
  reg [23:0] tim, dt;
  reg [15:0] dp;
  reg [11:0] age;
  reg [8:0] ex_pc, saved_pc;
  reg ex_valid, held, host_port;
  reg [15:0] held_ir;

  wire reset_n = rst_n && !core_reset;
  wire active = (run && gate_en) || (step && !run && !done);
  wire execute = active && ex_valid;
  // The synchronous macro output is the EX register on sequential fetches.
  wire [15:0] ir = !ex_valid ? 16'b0 : held ? held_ir : im_dout;
  wire [3:0] op = ir[15:12];
  wire [3:0] sub = ir[11:8];
  wire [1:0] rd = ir[11:10];
  wire [1:0] rs = ir[9:8];
  wire [3:0] fn = ir[7:4];
  wire [3:0] n = ir[3:0];
  wire [15:0] a = regs[rd];
  wire [15:0] b = regs[rs];
  wire [15:0] imm = {12'b0, n};

  wire stream = execute && op == 4'hb;
  wire [7:0] tx_head;
  wire [15:0] xrx_head;
  wire [2:0] tx_count, xrx_count;
  wire rx_full = rx_count == 4;
  assign tx_empty = tx_count == 0;
  assign xrx_empty = xrx_count == 0;
  assign xrx_full = xrx_count == 4;
  assign xput = stream && rs == 3;
  assign xdata = a;
  wf_fifo tx (
      .clk(clk), .rst_n(reset_n), .push(tx_push), .din(tx_data),
      .pop(stream && rs == 0), .dout(tx_head), .count(tx_count)
  );
  wf_fifo rx (
      .clk(clk), .rst_n(reset_n), .push(stream && rs == 1), .din(a[7:0]),
      .pop(rx_pop), .dout(rx_data), .count(rx_count)
  );
  wf_fifo #(.WIDTH(16)) xrx (
      .clk(clk), .rst_n(reset_n), .push(peer_push), .din(peer_data),
      .pop(stream && rs == 2), .dout(xrx_head), .count(xrx_count)
  );

  wire sys = execute && op == 0;
  wire [3:0] ev_mask = 4'b0001 << ir[1:0];
  wire ev_match = events[ir[1:0]];
  assign irq = sys && sub == 2;
  assign event_set = sys && sub == 4 ? ev_mask : 0;
  assign event_clear = sys && (sub == 6 || (sub == 5 && ev_match)) ? ev_mask : 0;
  assign crc_wr = execute && op == 4'hc && !rs[1];
  assign crc_feed = rs[0];
  // Select the single CRC input bit before the shared EX instruction mux.
  // crc_wr qualifies the result, including after a pause or DEBUG_STEP.
  wire crc_live_bit = im_dout[7] ? im_dout[0] : regs[im_dout[11:10]][0];
  wire crc_held_bit = held_ir[7] ? held_ir[0] : regs[held_ir[11:10]][0];
  assign crc_bit = held ? crc_held_bit : crc_live_bit;

  // Grant reserves one completion, even if a host step or run gate pauses EX.
  reg dm_pending, dm_live;
  reg [15:0] dm_saved;
  wire memory = execute && op == 4'hd;
  wire dm_load = fn == 1 || fn == 2;
  assign dm_wr = fn == 3 || fn == 4;
  wire transfer = dm_load || dm_wr;
  assign cap_control = memory && fn == 5 ? ir[1:0] : 0;
  assign dm_req = memory && transfer && !dm_pending;
  assign dm_hi = !fn[0];
  assign dm_data = b;
  wire [15:0] dm_half = dm_hi ? dm_dout[31:16] : dm_dout[15:0];
  wire [15:0] dm_result = dm_live ? dm_half : dm_saved;
  always @(posedge clk) begin
    if (!reset_n) begin
      dm_ptr <= 0;
      dm_pending <= 0;
      dm_live <= 0;
      dm_saved <= 0;
    end else begin
      dm_live <= dm_grant;
      if (dm_grant)
        dm_pending <= 1;
      if (dm_live && !active && !dm_wr)
        dm_saved <= dm_half;
      if (memory && fn == 0)
        dm_ptr <= b[8:0];
      if (memory && dm_pending) begin
        dm_pending <= 0;
        if ((fn == 1 || fn == 4) && n[0])
          dm_ptr <= dm_ptr + 1'b1;
      end
    end
  end

  // Both samples use the same instruction index, even across a stalled EX.
  wire pin_now = held ? pins[held_ir[9:6]] : pins[im_dout[9:6]];
  wire pin_old = held ? prev_pins[held_ir[9:6]] : prev_pins[im_dout[9:6]];
  wire pin_match = rd[1] ? ((pin_now != pin_old) && (pin_old == rd[0]))
                         : (pin_now == rd[0]);
  wire wait_pin = op == 6 && ir[9:6] < 12;
  wire wait_evt = op == 0 && sub == 5;
  wire [5:0] timeout = wait_evt ? ir[7:2] : ir[5:0];
  wire matched = wait_evt ? ev_match : pin_match;
  wire expired = timeout == 0 ? (&age && !(wait_evt && unbounded_evt))
                              : age == ({2'b0, timeout, 4'b0} - 1'b1);
  // Sign of the modular difference. Only the borrow into bit 23 matters.
  wire early = tim[23] ^ dt[23] ^ (tim[22:0] < dt[22:0]);
  wire wait_dl = op == 4'he && rs == 2;
  wire stall = (op == 1 && age != ir[11:0]) ||
               ((wait_pin || wait_evt) && !matched && !expired) ||
               (wait_dl && early) ||
               (op == 4'hd && transfer && !dm_pending);

  reg branch;
  always @* begin
    case (ir[11:9])
      0: branch = flags[1];
      1: branch = !flags[1];
      2: branch = flags[2];
      3: branch = !flags[2];
      4: branch = flags[3];
      5: branch = !tx_empty;
      6: branch = !xrx_empty;
      default: branch = !rx_full;
    endcase
  end

  wire halt = sys && sub == 1;
  wire ret = sys && sub == 3;
  wire call_op = execute && op == 9;
  wire push = call_op && sp != 4;
  wire pop = ret && sp != 0;
  wire stack_fault = (call_op && sp == 4) || (ret && sp == 0);
  wire jump = push || pop || (execute && (op == 7 || (op == 8 && branch) ||
                                           (op == 4'ha && a != 1)));
  wire [1:0] stack_top = sp[1:0] - 1'b1;
  wire [8:0] target = pop ? stack[stack_top] : ir[8:0];
  wire fetch = active && (!ex_valid || (!stall && !jump && !halt));

  // Host temporarily borrows the halted IF address register. The SRAM sees
  // only pc_q, including for burst loads. A stopped EX keeps its own word.
  assign im_men = rst_n && (host_port || run || step);
  assign im_ren = im_men && !im_wen;
  assign debug_pc = host_port ? saved_pc : pc_q;
  integer s;
  always @(posedge clk) begin
    if (!reset_n) begin
      run <= 0;
      done <= 0;
      pc_q <= 0;
      ex_pc <= 0;
      ex_valid <= 0;
      held <= 0;
      held_ir <= 0;
      saved_pc <= 0;
      host_port <= 0;
      im_wen <= 0;
      sp <= 0;
      for (s = 0; s < 4; s = s+1)
        stack[s] <= 0;
    end else begin
      if (halt) begin
        run <= 0;
        done <= 1;
      end
      if (ctrl_we) begin
        run <= run_req;
        if (run_req)
          done <= 0;
      end

      host_port <= im_access;
      im_wen <= im_access && im_write;
      if (im_access) begin
        saved_pc <= pc_q;
        pc_q <= im_addr;
      end else if (host_port)
        pc_q <= saved_pc;
      else if (jump)
        pc_q <= target;
      else if (fetch)
        pc_q <= pc_q + 1'b1;

      if (fetch) begin
        ex_pc <= pc_q;
        ex_valid <= 1;
        held <= 0;
      end else if (halt || jump) begin
        ex_valid <= 0;
        held <= 0;
      end else if (ex_valid && !held) begin
        held <= 1;
        held_ir <= im_dout;
      end

      if (push) begin
        stack[sp[1:0]] <= pc_q;
        sp <= sp + 1'b1;
      end else if (pop)
        sp <= sp - 1'b1;
    end
  end

  always @(posedge clk) begin
    if (!reset_n) begin
      tim <= 0;
      dt <= 0;
      dp <= 1;
      age <= 0;
    end else if (active) begin
      tim <= tim + 1'b1;
      age <= ex_valid && stall ? (&age ? age : age + 1'b1) : 12'd0;
      if (execute && op == 4'he) begin
        if (rs == 0)
          dp <= a;
        if (rs == 1 || (rs == 2 && !early))
          dt <= tim + {8'b0, dp};
      end
    end
  end

  reg [15:0] alu;
  reg carry;
  wire [15:0] rhs = fn[3] ? imm : b;
  wire [7:0] reverse_byte = {a[0],a[1],a[2],a[3],a[4],a[5],a[6],a[7]};
  always @* begin
    carry = flags[2];
    case (fn)
      0: alu = b;
      1, 9: {carry, alu} = {1'b0, a} + {1'b0, rhs};
      2, 6, 10: {carry, alu} = {1'b1, a} - {1'b0, rhs};
      3, 11: alu = a & rhs;
      4, 12: alu = a | rhs;
      5: alu = a ^ b;
      7: {carry, alu} = {flags[2], a} << n;
      8: {alu, carry} = {a, flags[2]} >> n;
      13: alu = ~a;
      14: alu = a;
      default: alu = n[0] ? {a[15:8], reverse_byte} : {a[7:0], a[15:8]};
    endcase
  end

  wire [7:0] one_pin = 8'h01 << fn;
  wire [7:0] pair = 8'h03 << fn;
  wire [7:0] mask6 = {2'b0, ir[7:2]};
  wire shift_out = (n <= 1 && fn < 8) || (n == 4 && fn < 7);
  wire shift_in = ((n == 2 || n == 3) && fn < 12) || (n == 5 && fn < 7);
  wire left = n == 4 ? rs[1] : n[0];
  wire bit_in = pins[fn];
  wire bit_out = left ? a[7] : a[0];
  wire diff_equal = n == 5 && bit_in == pins[fn + 1'b1];
  wire [15:0] shifted_out = left ? {a[14:0], 1'b0} : {1'b0, a[15:1]};
  wire [15:0] shifted_in = n == 3 ? {a[14:0], bit_in} : {a[15:8], bit_in, a[7:1]};

  // OUT-only operations attempt every masked pin. A simultaneous OE write
  // checks only actively driven bits, so releasing a shared line is safe.
  reg [7:0] out_mask, oe_mask, out_value, oe_value;
  always @* begin
    out_mask = 0;
    oe_mask = 0;
    out_value = 0;
    oe_value = 0;
    case (op)
      4: if (shift_out) begin
        if (n == 4) begin
          oe_mask = pair;
          if (rs != 3) begin
            out_mask = pair;
            oe_value = pair;
            if (!rs[0])
              out_value = bit_out ? one_pin : one_pin << 1;
          end
        end else begin
          out_mask = one_pin;
          oe_mask = one_pin;
          out_value = {8{!rs[0] && bit_out}};
          oe_value = {8{!rs[0] || !bit_out}};
        end
      end
      5: if (rs == 0 && fn < 8 && n < 4) begin
        case (n)
          2: oe_mask = one_pin;
          3: begin
            out_mask = one_pin;
            out_value = ~out_q;
          end
          default: begin
            out_mask = one_pin;
            oe_mask = one_pin;
            out_value = {8{n[0]}};
            oe_value = one_pin;
          end
        endcase
      end else if (rs == 2) begin
        out_mask = 8'hff;
        oe_mask = 8'hff;
        out_value = a[7:0];
        oe_value = a[15:8];
      end
      15: begin
        if (rs == 2) out_mask = mask6;
        if (rs == 3) oe_mask = mask6;
        out_value = a[7:0];
        oe_value = a[7:0];
      end
      default: begin end
    endcase
  end
  wire [7:0] attempted = (out_mask & ~oe_mask) | (oe_value & oe_mask);
  wire own_fault = execute && |(attempted & ~own);
  wire [7:0] wr_out = out_mask & own;
  wire [7:0] wr_oe = oe_mask & own;
  wire [5:0] wr_aux = ir[7:2] & aux_own;
  always @(posedge clk) begin
    if (!reset_n) begin
      out_q <= 0;
      oe_q <= 0;
      aux_q <= 0;
    end else if (execute) begin
      out_q <= (out_q & ~wr_out) | (out_value & wr_out);
      oe_q <= (oe_q & ~wr_oe) | (oe_value & wr_oe);
      if (op == 15 && rs == 0)
        aux_q <= (aux_q & ~wr_aux) | ({6{n[0]}} & wr_aux);
      if (op == 15 && rs == 1)
        aux_q <= a[5:0] & aux_own;
    end
  end

  wire dl_fault = execute && wait_dl && !early && tim != dt;
  wire [3:0] raised = {load_fault, dl_fault, stack_fault, own_fault};
  wire clear_all = clear_faults || (sys && sub == 7);
  wire dl_sync = execute && op == 4'he && rs == 1;
  wire [3:0] fault_clear = clear_all ? 4'b1111 : {1'b0, dl_sync, 2'b00};
  always @(posedge clk) begin
    if (!reset_n) begin
      faults <= 0;
      fault_pc <= 0;
    end else begin
      if (|raised)
        fault_pc <= ex_pc;
      faults <= (faults & ~fault_clear) | raised;
    end
  end

  integer r;
  always @(posedge clk) begin
    if (!reset_n) begin
      flags <= 0;
      for (r = 0; r < 4; r = r+1)
        regs[r] <= 0;
    end else if (execute) begin
      if ((wait_evt || wait_pin) && (matched || expired))
        flags[3] <= !matched;
      case (op)
        2: regs[rd] <= ir[9] ? {ir[8:0], a[6:0]} : {7'b0, ir[8:0]};
        3: if (fn == 14) begin
          flags[1] <= !a[n];
        end else begin
          flags[2:0] <= {carry, alu == 0, alu[15]};
          if (fn != 6)
            regs[rd] <= alu;
        end
        4: if (shift_out && !(n == 4 && rs[0])) begin
          regs[rd] <= shifted_out;
          flags[2:0] <= {bit_out, shifted_out[7:0] == 0, 1'b0};
        end else if (shift_in) begin
          if (diff_equal)
            flags[2:0] <= {bit_in, 1'b1, bit_in};
          else begin
            regs[rd] <= shifted_in;
            flags[2:0] <= {bit_in, n != 5 && shifted_in[7:0] == 0, 1'b0};
          end
        end
        5: if (rs == 1 && fn < 12) begin
          regs[rd] <= {a[15:1], bit_in};
          flags[1] <= !bit_in;
        end else if (rs == 3)
          regs[rd] <= {pins[11:8], 4'b0, pins[7:0]};
        10: regs[rd] <= a - 1'b1;
        11: case (rs)
          0: begin
            flags[1] <= tx_empty;
            if (!tx_empty) regs[rd] <= {8'b0, tx_head};
          end
          1: flags[2] <= rx_full;
          2: begin
            flags[1] <= xrx_empty;
            if (!xrx_empty) regs[rd] <= xrx_head;
          end
          3: flags[2] <= peer_full;
        endcase
        12: if (rs[1])
          regs[rd] <= rs[0] ? crc_state[31:16] : crc_state[15:0];
        13: if (dm_pending && dm_load)
          regs[rd] <= dm_result;
        else if (fn == 6)
          regs[rd] <= {6'b0, cap_count};
        14: if (rs == 3)
          regs[rd] <= n[0] ? {8'b0, tim[23:16]} : tim[15:0];
        default: begin end
      endcase
    end
  end
endmodule
