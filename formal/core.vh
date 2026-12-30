  // Sampled inside each wf_core. Decode causes from the instruction, not
  // from the fault request under test. Releasing an OE is not a drive.
  wire f_ex = ((run && gate_en) || (step && !run && !done)) && ex_valid;
  wire [3:0] f_pin = ir[7:4];
  wire [7:0] f_sel = 8'b1 << f_pin;
  wire [15:0] f_data = regs[ir[11:10]];
  reg [7:0] f_drive;
  always @* begin
    f_drive = 0;
    case (ir[15:12])
      4: if (ir[3:0] < 2 && f_pin < 8) begin
        if (!ir[8] || !(ir[0] ? f_data[7] : f_data[0]))
          f_drive = f_sel;
      end else if (ir[3:0] == 4 && f_pin < 7 && ir[9:8] != 3)
        f_drive = f_sel | (f_sel << 1);
      5: if (ir[9:8] == 2)
        f_drive = f_data[15:8];
      else if (ir[9:8] == 0 && f_pin < 8 && !ir[3:2] && ir[1:0] != 2)
        f_drive = f_sel;
      15: if (ir[9:8] == 2)
        f_drive = {2'b0, ir[7:2]};
      else if (ir[9:8] == 3)
        f_drive = {2'b0, ir[7:2] & f_data[5:0]};
    endcase
  end
  wire f_denied = f_ex && |(f_drive & ~own);
  wire f_call = f_ex && ir[15:12] == 9;
  wire f_ret = f_ex && ir[15:8] == 8'h03;
  wire f_over = f_call && sp == 4;
  wire f_under = f_ret && sp == 0;
  wire [23:0] f_late = tim - dt;
  wire f_dl = f_ex && ir[15:12] == 14 && ir[9:8] == 2 && !f_late[23] && |f_late;
  wire f_clr = f_ex && ir[15:8] == 8'h07;
  wire f_sync = f_ex && ir[15:12] == 14 && ir[9:8] == 1;
  wire [3:0] f_new = {load_fault, f_dl, f_over || f_under, f_denied};
  wire [3:0] f_keep = (clear_faults || f_clr) ? 0 : f_sync ? 4'b1011 : 4'b1111;
  wire [35:0] f_stack = {stack[3], stack[2], stack[1], stack[0]};
  wire f_reset = !rst_n || core_reset;

  // A 13-bit cycle number represents cycle 4096 without wraparound.
  wire f_delay = ir[15:12] == 1;
  wire f_wp = ir[15:12] == 6 && ir[9:6] < 12;
  wire f_we = ir[15:8] == 8'h05;
  wire [5:0] f_to = f_we ? ir[7:2] : ir[5:0];
  wire f_bounded = f_delay || f_wp || (f_we && (f_to != 0 || !unbounded_evt));
  wire [12:0] f_limit = f_delay ? {1'b0, ir[11:0]} + 13'd1 :
                       f_to == 0 ? 13'd4096 : {3'b0, f_to, 4'b0};
  wire [12:0] f_cycle = {1'b0, age} + 13'd1;
  wire f_high = pins[ir[9:6]];
  wire f_prev = prev_pins[ir[9:6]];
  wire f_hit = f_we ? events[ir[1:0]] : f_wp &&
      (ir[11:10] == 0 ? !f_high : ir[11:10] == 1 ? f_high :
       ir[11:10] == 2 ? f_high && !f_prev : !f_high && f_prev);
  wire f_finish = f_hit || f_cycle == f_limit;
  reg f_past = 0, f_live = 0;
  always @(posedge clk) begin
    f_past <= 1;
    if (f_reset) f_live <= 1;
    assert (execute == f_ex);
    assert (irq == (f_ex && ir[15:8] == 8'h02));
    assert (raised == f_new);
    if (f_past) begin
      if ($past(f_reset)) begin
        assert (!faults && !fault_pc && !run && !done && !ex_valid);
        assert (!sp && !f_stack && !age && !im_wen);
      end else begin
        assert (faults == $past(f_new | (faults & f_keep)));
        assert (fault_pc == $past((|f_new) ? ex_pc : fault_pc));
        assert (((oe_q ^ $past(oe_q)) & ~$past(own)) == 0);
        assert (((out_q ^ $past(out_q)) & ~$past(own)) == 0);
        if ($past(f_denied)) assert (faults[0]);
        if ($past(load_fault)) assert (faults[3]);
        if ($past(f_under || f_over)) begin
          assert (sp == $past(sp) && f_stack == $past(f_stack) && faults[1]);
          assert (ex_valid && ex_pc == $past(pc_q) && !held);
        end
        if ($past(f_call && sp < 4)) begin
          assert (sp == $past(sp) + 1'b1);
          assert (stack[$past(sp[1:0])] == $past(pc_q));
        end
        if ($past(f_ret && sp != 0)) assert (sp == $past(sp) - 1'b1);
        if (f_live && $past(f_ex && f_bounded)) begin
          if ($past(f_finish)) begin
            assert (!age && ex_valid && !held && ex_pc == $past(pc_q));
            if (!$past(f_delay)) assert (flags[3] == !$past(f_hit));
          end else begin
            assert (age == $past(age) + 1'b1 && age > $past(age));
            assert (ex_valid && held && ir == $past(ir) && ex_pc == $past(ex_pc));
          end
        end
        // An unbounded event wait may saturate for arbitrarily many
        // enabled clocks. Clearing the CSR makes the next active miss expire.
        if ($past(f_ex && f_we && !f_to && !f_hit && unbounded_evt)) begin
          assert (held && ex_valid && ir == $past(ir));
          assert (age == ($past(&age) ? 12'hfff : $past(age) + 12'd1));
        end
        if ($past(f_ex && f_we && !f_to && !f_hit && !unbounded_evt && &age))
          assert (!age && !held && flags[3] && ex_valid && ex_pc == $past(pc_q));
        if (!$past(active)) begin
          assert (age == $past(age));
          if ($past(ex_valid)) assert (held && ex_valid && ir == $past(ir));
        end
      end
    end
    if (f_ex && f_we && !f_to && !f_hit && &age)
      assert (stall == unbounded_evt && expired == !unbounded_evt);
    if (f_live) begin
      assert (sp <= 4);
      assert (held || !age);
      if (ex_valid && f_bounded) assert (f_cycle <= f_limit);
      if (f_ex && f_bounded) assert (stall == !f_finish);
      if (f_under || f_over) assert (fetch && !jump && !push && !pop);
`ifdef CHIP
      // Host port loans preserve the architectural next PC even when paused.
      assert (!ex_valid || debug_pc == ex_pc + 9'd1);
      assert (!host_port || (!run && !step && !im_access));
      assert (!im_access || !active);
      if (f_under || f_over) assert (pc_q == ex_pc + 9'd1);
      if (f_past && $past((f_under || f_over) && !f_reset))
        assert (pc_q == ex_pc + 9'd1);
`endif
    end
`ifdef CORE_COVER
    assume (!im_access && !step);
    assume (!load_fault || (run && !ctrl_we));
    assume (!(clear_faults || core_reset) || ctrl_we);
    if (f_live && !f_reset && f_ex) begin
      cover (f_denied && clear_faults);                    // own_clear
      cover (f_denied && clear_faults && faults[0]);       // own_repeat
      cover (f_denied && ir[15:12] == 4);                 // shift_denied
      cover (f_denied && ir[15:12] == 15);                // mask_denied
      cover (f_call && sp == 3 && push);                  // push_last
      cover (f_ret && sp == 1 && pop);                    // pop_last
      cover (f_under && clear_faults);                     // ret_clear
      cover (f_over && clear_faults);                      // call_clear
      cover (f_dl && clear_faults);                        // dl_clear
      cover (load_fault && f_clr);                         // load_local_clear
      cover (load_fault && f_sync && faults[2]);           // load_sync
      cover (f_wp && !stall && !f_hit && age == 15);       // pin_timeout
      cover (f_wp && f_hit && age > 0);                    // pin_match
      cover (f_delay && age == 3 && !stall);              // delay_done
      cover (f_we && !unbounded_evt && !f_hit && age == 15 && !stall); // event_timeout
      cover (f_we && !unbounded_evt && f_hit && age > 0);  // event_match
    end
    cover (f_live && f_reset && f_denied && clear_faults); // reset_over_own
`endif
  end
