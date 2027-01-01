/*
 * Trained decoder of one lane: three neurons and a 64-entry table turn the wire into bits.
 *
 * A neuron is a 10-bit sum. Once in each 1/64 of a bit (on every clock if a bit has fewer than
 * 64) it adds its 4-bit weight for this 1/16 of the bit, or subtracts it if the line is low.
 * There is no multiplier. At the end of the bit the signs of the three sums, with those of the
 * bit before, address the table, and the table holds the decoded bit. |sum 0| is the
 * certainty of the bit: frame repair (tle_repair.v) uses it as the `doubt`.
 *
 * The weights and the table are found and proven on a computer (model/tle/train.py). Like the
 * program they are latches, undefined until the host loads them.
 *
 * Mirrors Lane.cycle in model/tle/model.py.
 *
 * SPDX-License-Identifier: Apache-2.0
 */
`default_nettype none

module tle_neural (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        clr,          // lane restart
    input  wire        run,
    input  wire        en,
    input  wire [31:0] wd_q,         // weight write data, held by the lane until the next write
    input  wire        we,           // one cycle before the row opens
    input  wire [2:0]  waddr,
    input  wire        level,
    input  wire [3:0]  slot,         // which 1/16 of the bit
    input  wire        tick_b,       // first clock of a bit
    input  wire        sub_tick,     // first clock of a 1/64 of a bit
    input  wire        hard,         // the bit clock restarts: drop this bit
    output reg         valid,        // `bit_o` and `doubt` belong to the bit that just ended
    output wire        bit_o,
    output reg  [5:0]  doubt
);
  // ------------------------------------------------------------------ weights (latches)
  reg  [7:0]  row_q;
  wire [31:0] w [0:7];
  always @(posedge clk or negedge rst_n)
    if (!rst_n) row_q <= 8'd0;
    else        row_q <= we ? (8'd1 << waddr) : 8'd0;
  genvar g;
  generate
    for (g = 0; g < 8; g = g + 1) begin : g_w
`ifndef TLE_FLOP_IMEM
      wire gclk;
      tle_clkgate u_cg (.clk(clk), .en(row_q[g]), .gclk(gclk));
      reg [31:0] q;
      /* verilator lint_off LATCH */
      always @(*) if (gclk) q = wd_q;
      /* verilator lint_on LATCH */
`else
      reg [31:0] q;
      always @(posedge clk or negedge rst_n)
        if (!rst_n) q <= 32'd0;
        else if (row_q[g]) q <= wd_q;
`endif
      assign w[g] = q;
    end
  endgenerate
  wire [63:0] lut = {w[7], w[6]};

  // ------------------------------------------------------------------ neurons
  wire [2:0] sign;
  wire [8:0] mag0;
  generate
    for (g = 0; g < 3; g = g + 1) begin : g_n
      reg  signed [9:0] acc;
      wire [63:0] wn = {w[2 * g + 1], w[2 * g]};
      wire [3:0]  wt = wn[{slot, 2'b00} +: 4];
      wire signed [4:0]  step = level ? {wt[3], wt} : -{wt[3], wt};
      wire signed [10:0] sum  = {acc[9], acc} + {{6{step[4]}}, step};
      wire signed [9:0]  sat  = (sum > 11'sd511) ? 10'sd511 : (sum < -11'sd511) ? -10'sd511 : sum[9:0];
      assign sign[g] = ~acc[9];
      always @(posedge clk or negedge rst_n)
        if (!rst_n) acc <= 10'sd0;
        else if (clr) acc <= 10'sd0;
        else if (run) begin
          if (!en || hard)   acc <= 10'sd0;
          else if (tick_b)   acc <= {{5{step[4]}}, step};
          else if (sub_tick) acc <= sat;
        end
    end
  endgenerate
  wire [9:0] neg0 = -g_n[0].acc;
  assign mag0 = g_n[0].acc[9] ? neg0[8:0] : g_n[0].acc[8:0];

  // ------------------------------------------------------------------ decision
  reg [2:0] h, hp;                   // signs of the bit that just ended, and of the one before
  assign bit_o = lut[{hp, h}];
  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin
      h <= 3'd0; hp <= 3'd0; doubt <= 6'd0; valid <= 1'b0;
    end else if (clr || (run && !en)) begin
      h <= 3'd0; hp <= 3'd0; doubt <= 6'd0; valid <= 1'b0;
    end else if (run) begin
      valid <= tick_b & ~hard;
      if (tick_b) begin
        hp <= h;
        h <= sign;
        doubt <= mag0[8:3];
      end
    end
endmodule
