  // Reconstruct the commit edge from synchronized pins and byte counters.
  wire f_commit = frame_ready && !sync2_q[2] && sync2_q[0] && !sclk_prev && bits == 7 && commanded;
  wire f_control = f_commit && cmd == 3 && pos == 0;
  wire f_clear = f_control && shift[5];
  wire [1:0] f_reset = f_control ? shift[2:1] : 0;
  wire f_owner = f_commit && cmd == 4 && pos == 2 && header < 2;
  wire f_legal = pos == 1 ? header < 2 : !address[9];
  wire f_read = cmd == 8'h12 || cmd == 8'h13;
  wire f_write = cmd == 8'h10 || cmd == 8'h11;
  wire f_word = (pos >= 2 && offset[0]) || (f_read && pos == 1);
  wire f_access = f_commit && f_legal && (f_read || f_write) && f_word;
  wire [1:0] f_target = f_access ? (cmd[0] ? 2'b10 : 2'b01) : 0;
  wire [1:0] f_load = run & (f_target | {2{f_owner}});
  wire f_sw_set = |(irq & ~f_reset);
  wire [27:0] f_masks = {c0_own, raw_c1_own, c0_aux, raw_c1_aux};
  // The final synchronized MOSI bit completes a DMEM address or data word.
  wire f_dm = cmd == 8'h20 || cmd == 8'h21;
  wire f_header = pos == 1 && cmd == 8'h21;
  wire f_last = pos >= 2 && offset == 3;
  wire f_slot = commanded && f_dm && (f_header || f_last) && f_legal;
  wire f_issue = f_commit && f_slot;
  wire [7:0] f_byte = {shift, sync2_q[1]};
  wire [8:0] f_addr = pos == 1 ? {header[0], f_byte} : address[8:0];
  wire f_serial = commanded && cmd == 8'h21 && pos >= 2;
  wire f_fall = frame_ready && !sync2_q[2] && !sync2_q[0] && sclk_prev;
  wire f_rise = frame_ready && !sync2_q[2] && sync2_q[0] && !sclk_prev;
  reg f_past = 0, f_live = 0;
  // Count intervening clocks, saturating at 5 and 143. Check a superset
  // of Mode 0 traffic. No restrictions on MOSI, CS or the initial state.
  reg [2:0] f_age;
  reg [7:0] f_idle;
  reg f_timed;
  wire f_edges_ok = (!f_rise || f_age == 5) && (!f_fall || f_age >= 2);
  wire [4:0] f_progress = !commanded ? {2'b00, bits} :
      !f_dm ? 0 : pos < 2 ? {1'b0, 1'b1, bits} + (pos == 1 ? 5'd8 : 5'd0)
                          : {offset, bits};
  wire [7:0] f_credit = 6 * f_progress + f_age;
  reg [31:0] f_response;
  always @(posedge clk) begin
    f_past <= 1;
    if (!rst_n) begin
      f_live <= 1;
      f_age <= 5;
      f_idle <= 143;
      f_timed <= 1;
    end else begin
      f_age <= f_rise ? 0 : f_age < 5 ? f_age + 1'b1 : 5;
      f_idle <= dm_req ? 0 : f_idle < 143 ? f_idle + 1'b1 : 143;
      f_timed <= f_timed && f_edges_ok;
    end
    if (!rst_n || sync2_q[2] || (f_commit && (f_header || (f_serial && f_last))))
      f_response <= 0;
    else if (dm_return)
      f_response <= dm_dout;

    assert (clear_faults == f_clear && core_reset == f_reset && ctrl_we == f_control);
    assert (im_access == (f_target & ~run) && load_fault == f_load);
    assert (miso == miso_q);
    if (byte_in == 8'h02) assert (csr_out[7:0] == 0);
    if (f_commit && cmd == 5 && pos == 0 && byte_in == 2)
      assert (csr_out[3:0] == 0);
    if (f_past) begin
      assert (idle_q == $past(rst_n && deselect));
      assert (frame_ready == $past(rst_n && (deselect ? idle_q : frame_ready)));
      if ($past(f_past) && $past(rst_n) && $past(deselect)) begin
        assert (frame_ready == $past(rst_n && deselect, 2));
        if (!$past(deselect, 2)) assert (!rising && !falling && !body);
      end
      if ($past(rst_n && !deselect && !frame_ready))
        assert (!frame_ready && !body && !rising && !falling);
      if ($past(rst_n && f_commit && cmd == 5 && pos == 0 && byte_in == 2))
        assert (reply[19:16] == 0);
    end
    if (f_past) begin
      if (!$past(rst_n)) assert (!irq_sw_sticky && !dm_return && !read_q);
      else begin
        assert (irq_sw_sticky == $past(f_sw_set || (!f_clear && irq_sw_sticky)));
        if ($past(|run)) assert (f_masks == $past(f_masks));
        assert (dm_return == $past(dm_req && !dm_wr));
        if ($past(dm_return && !deselect && !new_word))
          assert (read_q == $past(dm_dout));
      end
      if (!$past(rst_n) || $past(sync2_q[2])) assert (!miso);
      else if ($past(f_fall)) begin
        assert (miso == $past(tx_byte[7-bits]));
        if ($past(f_serial)) assert (miso == $past(read_q[31-{offset,bits}]));
      end else assert (miso == $past(miso));
    end
    if (f_live) begin
      assert (commanded || (pos == 0 && offset == 0));
      if (pos < 2) assert (!offset);
      if (bits == 7) assert (dm_slot == f_slot);
      assert (dm_req == f_issue);
      if (f_issue) begin
        assert (dm_addr == f_addr && dm_wr == (cmd == 8'h20));
        if (dm_wr) assert (dm_data == {payload, f_byte});
      end
      if ($past(f_live)) begin
        if (!$past(rst_n) || $past(sync2_q[2]))
          assert (!commanded && !bits && !pos && !offset && !address && !shift && !payload);
        else begin
          assert (bits == $past(bits + f_rise));
          assert (shift == $past(f_rise ? f_byte[6:0] : shift));
          assert (commanded == $past(commanded || (f_rise && bits == 7)));
          assert (cmd == $past(!commanded && f_rise && bits == 7 ? f_byte : cmd));
          assert (pos == $past(f_commit && pos != 7 ? pos + 3'd1 : pos));
          if (!$past(f_commit))
            assert ({offset, address, payload, header} == $past({offset, address, payload, header}));
        end
      end
      if ($past(rst_n && f_live && f_commit && f_dm)) begin
        assert (payload == $past({payload[15:0], f_byte}));
        if ($past(pos == 0)) assert (header == $past(f_byte));
        if ($past(pos >= 2)) assert (offset == $past(offset + 2'd1));
        if ($past(pos == 1 && cmd == 8'h20))
          assert (address == $past({!f_legal, f_addr}));
        else if ($past(f_header || f_last))
          assert (address == $past(!f_legal ? 10'd512 : {1'b0, f_addr} + 10'd1));
        else assert (address == $past(address));
      end
      if (dm_return) assert (f_serial && !offset && !bits);
      if (f_serial) begin
        assert (!im_return && !im_wait);
        assert (read_q == f_response);
      end
      if (f_timed) begin
        assert (f_age <= 5 && f_idle <= 143);
        assert (f_idle == 143 || f_idle >= f_credit);
        if (dm_return) assert (f_age == 0);
        if (f_edges_ok) begin
          if (dm_req) assert (f_idle == 143);
          if (f_serial && f_fall) assert (!dm_return && tx_byte[~bits] == f_response[31-{offset,bits}]);
        end
      end
    end
`ifdef HOST_COVER
    if (f_live && rst_n) begin
      cover (f_commit && cmd == 5 && pos == 0 && byte_in == 2 && !csr_out[3:0]); // cfg_zero
      cover (f_clear && f_sw_set && !irq_sw_sticky); // irq_clear
      cover (f_clear && f_sw_set && |(irq & f_reset)); // irq_peer
      cover (f_clear && |irq && !f_sw_set);           // irq_reset
      cover (f_owner && header == 0 && |f_load);      // pin_block
      cover (f_owner && header == 1 && |f_load);      // aux_block
      cover (f_write && f_load[0]);                   // write0
      cover (f_write && f_load[1]);                   // write1
      cover (f_read && f_load[0]);                    // read0
      cover (f_read && f_load[1]);                    // read1
      cover (f_timed && dm_req && !dm_wr && f_header); // dm_header
      cover (f_timed && dm_req && !dm_wr && f_last);   // dm_burst
      cover (f_timed && dm_req && dm_wr);              // dm_store
      cover (f_timed && f_serial && f_fall && !bits && !offset && read_q[31]); // msb_high
      cover (f_timed && f_serial && f_fall && &bits && &offset && !read_q[0]); // lsb_low
      cover (f_timed && deselect && miso && f_serial); // miso_cs
    end
`endif
  end
