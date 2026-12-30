`default_nettype none
`timescale 1ns / 1ps

module tb ();

  // Full-chip gate traces are opt-in.
`ifndef GL_TEST
  `define WF_DUMP
`elsif WAVES
  `define WF_DUMP
`endif
`ifdef WF_DUMP
  initial begin
    $dumpfile("tb.fst");
    $dumpvars(0, tb);
    #1;
  end

  `undef WF_DUMP
`endif

  // Wire up the inputs and outputs:
  reg clk;
  reg rst_n;
  reg ena;
  reg [7:0] ui_in;
  reg [7:0] uio_in;
  wire [7:0] uo_out;
  wire [7:0] uio_out;
  wire [7:0] uio_oe;

  // Top module under test (kept in sync with info.yaml):
  tt_um_xioshark_wireforge user_project (
      .ui_in  (ui_in),    // Dedicated inputs
      .uo_out (uo_out),   // Dedicated outputs
      .uio_in (uio_in),   // IOs: Input path
      .uio_out(uio_out),  // IOs: Output path
      .uio_oe (uio_oe),   // IOs: Enable path (active high: 0=input, 1=output)
      .ena    (ena),      // enable - goes high when design is selected
      .clk    (clk),      // clock
      .rst_n  (rst_n)     // not reset
  );

`ifndef GL_TEST
  // Read-only probes. Stimulus, including every SRAM write, uses the TT pins.
  wire [160:0] shared_state = {
    user_project.uio_sync1_q, user_project.uio_sync2_q,
    user_project.capture.drain_addr, user_project.capture.cap_prev,
    user_project.host.sync1_q, user_project.host.sync2_q, user_project.prev_pins,
    user_project.host.status, user_project.crc_state, user_project.cap_count,
    user_project.capture.cap_delta,
    user_project.cap_armed, user_project.events
  };
  wire [73:0] cap_queue = {
    user_project.capture.superseded, user_project.capture.head_high,
    user_project.capture.fifo[3], user_project.capture.fifo[2],
    user_project.capture.fifo[1], user_project.capture.fifo[0]
  };
  genvar k;
  generate
    for (k = 0; k < 2; k = k+1) begin : monitor
      wire [235:0] state = {
        user_project.cores[k].core.age,
        user_project.cores[k].core.regs[3], user_project.cores[k].core.regs[2],
        user_project.cores[k].core.regs[1], user_project.cores[k].core.regs[0],
        user_project.cores[k].core.tim, user_project.cores[k].core.dt,
        user_project.cores[k].core.dp, user_project.debug_pc[k],
        user_project.cores[k].core.ex_pc, user_project.cores[k].core.ex_valid,
        user_project.cores[k].core.ir,
        user_project.cores[k].core.flags, user_project.dm_ptr[k],
        user_project.cores[k].core.sp, user_project.fault_pc[k], user_project.faults[k],
        user_project.cores[k].core.tx_count, user_project.rx_count[k],
        user_project.cores[k].core.xrx_count, user_project.outs[k],
        user_project.enables[k], user_project.aux[k], user_project.cores[k].core.dm_pending
      };
    end
  endgenerate
`endif
endmodule
