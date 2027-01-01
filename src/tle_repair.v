/*
 * Frame repair: when a CRC is wrong, find the few least certain bits that would make it right.
 *
 * While the lane's CRC runs over received bits, the four bits with the smallest doubt value
 * (below `thr`) are kept with their position and their syndrome, which is what the CRC would
 * differ by if that bit were wrong. `go` tries all subsets of the four, one per clock in
 * Gray-code order, until the syndromes cancel the CRC error. With `pair` set a wrong decision
 * spoils the next bit as well (NRZI). CRCs of up to 16 bits, positions up to 126.
 *
 * Mirrors class Repair in model/tle/model.py. Built in lane 0 only.
 *
 * SPDX-License-Identifier: Apache-2.0
 */
`default_nettype none

module tle_repair (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        clr,          // lane restart
    input  wire        run,
    input  wire        init,         // `crc init`
    input  wire        go,           // `crc fix`
    input  wire        bit_v,        // a received bit enters the CRC
    input  wire        stuff_v,      // a stuffed bit was removed
    input  wire [5:0]  doubt,
    input  wire [5:0]  thr,
    input  wire        pair,
    input  wire        wide,         // CRC longer than 16 bits: the unit does nothing
    input  wire [3:0]  msb,          // CRC length - 1
    input  wire [15:0] poly,         // masked to the CRC length
    input  wire [15:0] mask,
    input  wire [15:0] syndrome,     // CRC xor expected residue, masked
    output reg         found,        // the CRC was right, or a repair was found
    output wire [31:0] word          // one byte per candidate: {next bit too, position} or 0xFF
);
  reg [15:0] e    [0:3];             // syndromes
  reg [6:0]  pos  [0:3];
  reg [5:0]  d    [0:3];             // doubts, 63 = free entry
  reg [3:0]  pend, two;
  reg [6:0]  n;
  reg [15:0] x;
  reg [3:0]  gc, sel;
  reg        busy, track;

  // the entry to give up: the first one with the largest doubt
  wire       m1  = d[1] > d[0];
  wire [5:0] d01 = m1 ? d[1] : d[0];
  wire       m3  = d[3] > d[2];
  wire [5:0] d23 = m3 ? d[3] : d[2];
  wire       mh  = d23 > d01;
  wire [1:0] worst = mh ? {1'b1, m3} : {1'b0, m1};
  wire       take  = (doubt < thr) & (doubt < (mh ? d23 : d01)) & (n != 7'd127);

  // Gray-code walk: step k toggles the entry given by the lowest set bit of k
  wire [3:0]  gn = gc + 4'd1;
  wire [1:0]  t  = gn[0] ? 2'd0 : gn[1] ? 2'd1 : gn[2] ? 2'd2 : 2'd3;
  wire [15:0] xn = x ^ e[t];

  integer i;
  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin
      for (i = 0; i < 4; i = i + 1) begin e[i] <= 16'd0; pos[i] <= 7'd0; d[i] <= 6'd63; end
      pend <= 4'd0; two <= 4'd0; n <= 7'd0; x <= 16'd0; gc <= 4'd0; sel <= 4'd0;
      busy <= 1'b0; track <= 1'b0; found <= 1'b0;
    end else if (clr || (run && init && !wide)) begin
      for (i = 0; i < 4; i = i + 1) begin e[i] <= 16'd0; d[i] <= 6'd63; end
      pend <= 4'd0; two <= 4'd0; n <= 7'd0; x <= 16'd0; gc <= 4'd0; sel <= 4'd0;
      busy <= 1'b0; track <= ~clr; found <= 1'b0;
    end else if (run && !wide) begin
      if (busy) begin
        gc <= gn;
        x <= xn;
        sel[t] <= ~sel[t];
        if ((xn & mask) == 16'd0) begin found <= 1'b1; busy <= 1'b0; end
        else if (gn == 4'd15) busy <= 1'b0;
      end else if (go) begin
        x <= syndrome; gc <= 4'd0; sel <= 4'd0; track <= 1'b0;
        found <= (syndrome == 16'd0);
        busy  <= (syndrome != 16'd0);
      end else if (bit_v && track) begin
        for (i = 0; i < 4; i = i + 1)
          if (take && worst == i[1:0]) begin
            e[i] <= poly; d[i] <= doubt; pos[i] <= n; pend[i] <= pair; two[i] <= 1'b0;
          end else begin
            e[i] <= {e[i][14:0], 1'b0} ^ ((e[i][msb] ^ pend[i]) ? poly : 16'd0);
            two[i] <= two[i] | pend[i];
            pend[i] <= 1'b0;
          end
        if (n != 7'd127) n <= n + 7'd1;
      end else if (stuff_v) begin
        pend <= 4'd0;
      end
    end

  genvar g;
  generate
    for (g = 0; g < 4; g = g + 1) begin : g_word
      assign word[8 * g +: 8] = (found & sel[g]) ? {two[g], pos[g]} : 8'hFF;
    end
  endgenerate
endmodule
