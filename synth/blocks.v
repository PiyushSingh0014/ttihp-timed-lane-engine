// Stand-alone copies of lane sub-blocks, synthesised separately for the area breakdown.
`default_nettype none
module blk_imem_flop (input wire clk, input wire rst_n, input wire we, input wire [4:0] waddr,
                      input wire [23:0] wdata, input wire [4:0] raddr, output wire [23:0] rdata);
  reg [23:0] m [0:31];
  integer i;
  always @(posedge clk)
    if (!rst_n) for (i = 0; i < 32; i = i + 1) m[i] <= 24'd0;
    else if (we) m[waddr] <= wdata;
  assign rdata = m[raddr];
endmodule

module blk_imem_latch (input wire clk, input wire we, input wire [4:0] waddr,
                       input wire [23:0] wdata, input wire [4:0] raddr, output wire [23:0] rdata);
  reg [23:0] wd_q;
  reg [31:0] row_q;
  always @(posedge clk) begin wd_q <= wdata; row_q <= we ? (32'd1 << waddr) : 32'd0; end
  wire [23:0] q [0:31];
  genvar g;
  generate for (g = 0; g < 32; g = g + 1) begin : r
    reg [23:0] l;
    always @(*) if (row_q[g] & ~clk) l = wd_q;
    assign q[g] = l;
  end endgenerate
  assign rdata = q[raddr];
endmodule

module blk_fifo4x32 (input wire clk, input wire rst_n, input wire push, input wire pop,
                     input wire [31:0] din, output wire [31:0] dout, output wire [2:0] cnt_o);
  reg [31:0] m [0:3];
  reg [1:0] rd;
  reg [2:0] cnt;
  wire pop_ok = pop & (cnt != 0);
  wire push_ok = push & ((cnt - pop_ok) < 3'd4);
  always @(posedge clk)
    if (!rst_n) begin rd <= 0; cnt <= 0; end
    else begin
      if (pop_ok) rd <= rd + 2'd1;
      if (push_ok) m[rd + cnt[1:0]] <= din;
      cnt <= cnt - pop_ok + push_ok;
    end
  assign dout = m[rd];
  assign cnt_o = cnt;
endmodule
