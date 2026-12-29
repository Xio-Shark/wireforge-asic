  reg f_live = 0;
  wire [4*WIDTH-1:0] f_words = {words[3], words[2], words[1], words[0]};
  wire f_put = push && count < 4;
  wire f_take = pop && count > 0;
  always @(posedge clk) begin
    if (!rst_n) f_live <= 1;
    if (f_live) begin
      assert (count <= 4 && tail == head + count[1:0]);
      assert (put == f_put && take == f_take);
      if (!$past(rst_n)) begin
        assert (!count && !head && !tail && !f_words);
      end else begin
        assert (count == $past(count + f_put - f_take));
        assert (head == $past(head + f_take) && tail == $past(tail + f_put));
        if (!$past(f_put)) assert (f_words == $past(f_words));
        if ($past(push && count == 4)) assert (f_words == $past(f_words));
        if ($past(pop && count == 0)) assert (head == $past(head) && count <= 1);
      end
`ifdef FIFO_COVER
      if (rst_n) begin
        cover (put && take && count == 2); // concurrent
        cover (push && !pop && count == 4); // full
        cover (push && pop && count == 4);  // full_both
        cover (pop && !push && count == 0); // empty
        cover (pop && push && count == 0);  // empty_both
      end
`endif
    end
  end
