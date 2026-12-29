  // Reference priority is expressed in terms of producers, independently
  // of the RTL port mux. A cancelled record still consumes its retire slot.
  wire f_arm = control == 1;
  wire f_sample = armed && control == 0 && |((pins ^ cap_prev) & cap_mask[11:0]);
  wire [31:0] f_record = {cap_delta, 4'b0, pins};
  wire [9:0] f_used = count - drain_addr;
  wire f_busy = drain_addr < count;
  wire f_retire = !host_req && !f_arm && (queued || f_sample);
  wire f_cancel = queued && superseded[drain_addr[1:0]];
  wire f_store = f_retire && !f_cancel;
  wire f_core = |core_grant;
  wire f_wr = core_grant[0] ? core_wr[0] : core_wr[1];
  wire f_hi = core_grant[0] ? core_hi[0] : core_hi[1];
  wire [3:0] f_win = {host_req, drain, core_grant[0], core_grant[1]};
  // There is no ready wire. Observe actual SRAM service, including the
  // mask, address and data on the very edge on which the word is issued.
  wire host_grant = men && !drain && !f_core && addr == host_addr &&
      din == host_data && wen == host_wr && ren != host_wr && bm == {32{host_wr}};
  wire f_hit = host_addr >= drain_addr && host_addr < count;
  wire f_replace = host_req && host_wr && (f_hit || (f_sample && host_addr == count));
  wire f_bypass = !f_arm && host_req && !host_wr && f_hit && !superseded[host_addr[1:0]];
  wire f_enqueue = f_sample && (host_req || f_busy);

  // f_idle counts complete non-request clocks since the previous request.
  // host.vh proves this spacing from synchronized SCLK. Track violations
  // explicitly, so even illegally fast traffic remains in the chip model.
  reg f_live = 0, f_spaced;
  reg [7:0] f_idle;
  wire f_allowed = !host_req || f_idle == 143;
  wire [16:0] f_weight = f_used + (armed ? cap_delta : 16'b0);

  // An arbitrary fixed address stands for every slot of every epoch.
  // Save the entire original word, with no shared high bits or ring index.
  (* anyconst *) reg [8:0] f_watch;
  reg [31:0] f_word;
  reg f_dead;
  wire f_present = drain_addr <= f_watch && f_watch < count;
  wire f_new = f_sample && count == f_watch;
  wire f_override = host_req && host_wr && host_addr == f_watch;
  wire [13:0] f_entry = fifo[f_watch[1:0]];
  wire [13:0] f_upper = drain_addr == f_watch ? head_high : 14'b0;
  wire [31:0] f_decoded = {f_upper, f_entry[13:12], 4'b0, f_entry[11:0]};

  always @(posedge clk) begin
    if (!rst_n) begin
      f_live <= 1;
      f_spaced <= 1;
      f_idle <= 143;
    end else begin
      f_idle <= host_req ? 0 : f_idle < 143 ? f_idle + 1'b1 : 143;
      f_spaced <= f_spaced && f_allowed;
    end
    if (f_new) begin
      f_word <= f_record;
      f_dead <= f_override;
    end else if (f_present && f_override)
      f_dead <= 1;

    assert (cap_write == f_sample);
    assert (trigger == (f_sample && |trig_mask && (trig_mask & (f_record[15:0] ^ trig_value)) == 0));
    assert (f_win == (host_req ? 8 : f_retire ? 4 : core_req[0] ? 2 : core_req[1] ? 1 : 0));
    assert ((f_win & (f_win - 1'b1)) == 0);
    assert (host_grant == (rst_n && host_req));
    assert (men == (rst_n && (host_req || f_store || f_core)));
    assert (wen == (f_store || (host_req && host_wr) || (f_core && f_wr)));
    assert (ren == ((host_req && !host_wr) || (f_core && !f_wr)));
    if (f_retire) begin
      assert (addr == drain_addr[8:0] && bm == {32{!f_cancel}});
      if (!queued) assert (din == f_record);
    end else if (f_core) begin
      assert (addr == (core_grant[0] ? addr0 : addr1));
      assert (din == {2{core_grant[0] ? data0 : data1}});
      assert (bm == (f_wr ? (f_hi ? 32'hffff0000 : 32'h0000ffff) : 0));
    end
    assert (overwrite == f_replace);
    if (f_live) begin
      assert (drain_addr <= count && count <= 512 && (!armed || count < 512));
      assert (queued == f_busy && push == f_enqueue);
      if (!$past(rst_n) || $past(f_arm)) begin
        assert (!count && !drain_addr && !head_high && !superseded && !bypass_valid);
        assert (!fifo[0] && !fifo[1] && !fifo[2] && !fifo[3] && !bypass_entry);
        assert (!cap_delta && armed == $past(rst_n));
        assert (cap_prev == $past(rst_n ? pins : 0));
      end else begin
        assert (count == $past(count + f_sample));
        assert (drain_addr == $past(drain_addr + f_retire));
        assert (armed == $past(armed && !control[1] && !(f_sample && count == 511)));
        assert (cap_prev == $past(armed && !control[1] ? pins : cap_prev));
        assert (cap_delta == $past(f_sample ? 16'b0 :
                armed && !control[1] && cap_delta != 65535 ? cap_delta + 16'd1 : cap_delta));
        if ($past(control[1])) assert (!armed && count == $past(count));
        if ($past(!armed && f_busy && !host_req))
          assert (f_used == $past(f_used) - 1'b1);
        assert (bypass_valid == $past(f_bypass));
        if ($past(f_replace)) assert (superseded[$past(host_addr[1:0])]);
      end
      if (!bypass_valid) assert (host_dout == sram_dout);

      if (f_spaced) begin
        assert (f_idle <= 143 && f_used <= 4);
        assert (count[1:0] == drain_addr[1:0] + f_used[1:0]);
        if (f_busy) begin
          assert (f_weight <= 4);
          // Lower bounds on retired records for each outstanding weight.
          assert (drain_addr >= f_idle);
          if (f_weight >= 2) assert (drain_addr >= 10'd143 + f_idle);
          if (f_weight >= 3) assert (drain_addr >= 10'd286 + f_idle);
          if (f_weight >= 4) assert (drain_addr >= 10'd429 + f_idle);
        end
        if (head_high != 0) assert (f_idle == 0 && f_used == 1);
        if (f_present) begin
          assert (f_decoded == f_word);
          assert (superseded[f_watch[1:0]] == f_dead);
          if (f_retire && drain_addr == f_watch) begin
            assert (din == f_word && wen == !f_dead);
            assert (men == (rst_n && !f_dead));
          end
        end
        if (f_allowed) begin
          if (f_used == 4 && f_sample) assert (drain && push && drain_addr[1:0] == count[1:0]);
          if (f_enqueue && f_busy) assert (cap_delta < 4);
          if (host_req) assert (!head_high);
          if (host_req && !host_wr && host_addr == f_watch)
            assert (f_bypass == (!f_arm && f_present && !f_dead));
        end
        if ($past(rst_n && f_spaced && f_live && f_bypass && host_addr == f_watch))
          assert (bypass_valid && host_dout == $past(f_word));
      end
    end
  end

`ifdef CAP_COVER
  always @(posedge clk) begin
    assume (rst_n == f_live);
    if (f_live) begin
      assume (f_allowed);
      cover (host_grant && f_sample && &core_req);          // host_all
      cover (host_grant && host_wr && &core_req);           // host_cores
      cover (f_retire && !queued && &core_req);             // live_cores
      cover (f_retire && queued && f_sample && &core_req);  // capture_all
      cover (core_grant[0] && &core_req);                   // core0_both
      cover (core_grant[1] && wen);                         // core1_store
      cover (core_grant[1] && ren);                         // core1_load
      cover (host_grant && trigger);                        // host_trigger
      cover (f_present && f_retire && head_high && din == f_word && wen); // long_delta
      cover (f_live && $past(f_live && host_req && !host_wr && f_new && host_addr == f_watch) && !bypass_valid); // read_old
      cover (f_present && f_dead && drain && !men && !wen); // live_overwrite
      cover (f_live && $past(f_live && control == 3 && f_busy && drain) && !armed && !queued); // stop_drain
      cover (f_live && $past(f_live && f_arm && f_busy) && armed && !count && !queued); // rearm_clear
    end
  end
`endif

`ifdef CAP_TRAIN
  // Directed module witnesses use 150 clocks between read headers or
  // 342 between independent stores. The proof above does not use a driver.
  reg [9:0] f_tick = 0;
  (* anyconst *) reg f_writes, f_stop;
  wire [9:0] f_t = f_tick - 2;
  always @(posedge clk) begin
    f_tick <= f_tick + 1'b1;
    assume (rst_n == (f_tick != 0));
    assume (control == (f_tick == 1 ? 1 : f_stop && f_t == 451 ? 2 : 0));
    assume (cap_mask == 1 && pins == {11'b0, f_tick[0]});
    assume (host_req == (f_t == 0 || (f_writes ? f_t == 342 :
                         f_t == 150 || f_t == 300 || f_t == 450)));
    assume (host_wr == f_writes);
    assume (host_addr == (f_writes ? 341 : 449));
    if (f_live && f_spaced && f_allowed) begin
      cover (f_used == 4 && drain && push && wen && count[1:0] == drain_addr[1:0]); // full_replace
      cover (bypass_valid && host_dout == 32'h00000001 && f_used == 4); // read_bypass
      cover (f_hit && host_grant && host_wr && overwrite); // queued_overwrite
      cover (f_retire && f_cancel && addr == 341 && !men && !wen); // skip_writeback
      cover (!armed && count == 451 && drain_addr == 451 && !f_writes); // stop_full
      cover (count == 512 && !armed && f_used == 4); // auto_stop
      cover (count == 512 && !armed && drain_addr == 512 && !queued && !f_writes); // drained_512
    end
  end
`endif
