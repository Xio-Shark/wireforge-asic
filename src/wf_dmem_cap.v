// SPDX-License-Identifier: Apache-2.0
`default_nettype none

module wf_dmem_cap (
    input  wire        clk, rst_n,
    input  wire [11:0] pins,
    input  wire [15:0] cap_mask, trig_mask, trig_value,
    input  wire [1:0]  control,
    output reg         armed,
    output reg  [9:0]  count,
    output wire        trigger,

    input  wire        host_req, host_wr,
    input  wire [8:0]  host_addr,
    input  wire [31:0] host_data,
    input  wire [31:0] sram_dout,
    output wire [31:0] host_dout,
    input  wire [1:0]  core_req, core_wr, core_hi,
    input  wire [8:0]  addr0, addr1,
    input  wire [15:0] data0, data1,
    output wire [1:0]  core_grant,

    output wire        men, wen, ren,
    output wire [8:0]  addr,
    output wire [31:0] din, bm
);
  reg [11:0] cap_prev;
  reg [15:0] cap_delta;
  wire [15:0] packed_pins = {4'b0, pins};
  wire edge_hit = |((pins ^ cap_prev) & cap_mask[11:0]);
  wire cap_write = armed && !(|control) && edge_hit;
  wire _unused_mask = &{1'b0, cap_mask[15:12]};
  assign trigger = cap_write && (|trig_mask) && ~|((packed_pins ^ trig_value) & trig_mask);

  always @(posedge clk) begin
    if (!rst_n) begin
      armed <= 0;
      count <= 0;
      cap_prev <= 0;
      cap_delta <= 0;
    end else if (control[1]) begin
      armed <= 0;
    end else if (control[0]) begin
      armed <= 1;
      count <= 0;
      cap_prev <= pins;
      cap_delta <= 0;
    end else if (armed) begin
      cap_prev <= pins;
      if (cap_write) begin
        count <= count + 1'b1;
        cap_delta <= 0;
        if (&count[8:0])
          armed <= 0;
      end else if (!(&cap_delta)) begin
        cap_delta <= cap_delta + 1'b1;
      end
    end
  end

  // Queued addresses form [drain_addr, count). The low two bits select
  // a slot, including a full simultaneous pop/push of the same slot.
  reg [9:0] drain_addr;
  // While nonempty, occupancy plus the current gap never exceeds four:
  // a free idle clock retires one entry, and only a host clock can grow
  // this sum. Thus a delta >= 4 can enter only an empty queue on a host
  // clock. Its high bits belong to the head until the next free clock.
  reg [13:0] fifo [0:3];
  reg [13:0] head_high;
  reg [3:0] superseded;
  wire rearm = control == 2'b01;
  wire queued = drain_addr != count;
  wire drain = !host_req && !rearm && (queued || cap_write);
  wire push = cap_write && (host_req || queued);
  wire [31:0] sample = {cap_delta, packed_pins};
  wire [9:0] target = {1'b0, host_addr};
  wire hit = target >= drain_addr && target < count;
  // Host reads and drains are mutually exclusive. A newer host store
  // is already in SRAM, so suppress both bypass and writeback for its slot.
  wire [1:0] slot = host_req ? host_addr[1:0] : drain_addr[1:0];
  wire [13:0] entry = fifo[slot];
  wire [31:0] oldest = {head_high, entry[13:12], 4'b0, entry[11:0]};
  wire replaced = superseded[slot];
  wire capture_store = drain && !(queued && replaced);
  wire overwrite = host_req && host_wr && (hit || (cap_write && target == count));

  reg bypass_valid;
  // A nonzero head_high retires on the clock following a host request.
  // A subsequent request (>=144 clocks later) can only see short deltas.
  reg [13:0] bypass_entry;
  assign host_dout = bypass_valid ? {14'b0, bypass_entry[13:12], 4'b0,
                                    bypass_entry[11:0]} : sram_dout;
  integer i;
  always @(posedge clk) begin
    if (!rst_n || rearm) begin
      drain_addr <= 0;
      superseded <= 0;
      head_high <= 0;
      bypass_valid <= 0;
      bypass_entry <= 0;
      for (i = 0; i < 4; i = i+1)
        fifo[i] <= 0;
    end else begin
      bypass_valid <= host_req && !host_wr && hit && !replaced;
      bypass_entry <= entry;
      if (drain) begin
        drain_addr <= drain_addr + 1'b1;
        head_high <= 0;
      end else if (push && !queued)
        head_high <= cap_delta[15:2];
      for (i = 0; i < 4; i = i+1) begin
        if (push && count[1:0] == i[1:0])
          fifo[i] <= {cap_delta[1:0], pins};
        if (overwrite && host_addr[1:0] == i[1:0])
          superseded[i] <= 1;
        else if (push && count[1:0] == i[1:0])
          superseded[i] <= 0;
      end
    end
  end

  // Host > queued or live capture > core 0 > core 1. An empty queue
  // writes through on a free port. STOP blocks sampling but not draining.
  wire core_slot = !host_req && !drain;
  assign core_grant = {core_req[1] && !core_req[0], core_req[0]} & {2{core_slot}};
  wire [1:0] store = core_grant & core_wr;
  wire full = capture_store || (host_req && host_wr);
  wire high = full || |(store & core_hi);
  wire low = full || |(store & ~core_hi);
  assign addr = host_req ? host_addr : drain ? drain_addr[8:0] : core_req[0] ? addr0 : addr1;
  assign din = host_req ? host_data : drain ? (queued ? oldest : sample) :
               {2{core_req[0] ? data0 : data1}};
  assign bm = {{16{high}}, {16{low}}};
  assign men = rst_n && (host_req || capture_store || |core_grant);
  assign wen = full || |store;
  assign ren = (host_req && !host_wr) || |(core_grant & ~core_wr);
endmodule
