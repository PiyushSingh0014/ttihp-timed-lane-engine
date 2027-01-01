// Stand-in for tle_lane in formal/top.sby: every output is a free variable on every cycle,
// so the top-level properties are proved for every possible lane behaviour.
`default_nettype none
module tle_lane #(parameter HAS_REPAIR = 1) (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        run,
    input  wire        restart,
    input  wire        cfg_we,
    input  wire [4:0]  cfg_addr,
    input  wire [31:0] cfg_wdata,
    input  wire        rxf_pop,
    output wire        rxf_ne,
    output wire [31:0] rdata,
    input  wire        imem_we,
    input  wire        wmem_we,
    input  wire [4:0]  imem_waddr,
    input  wire [31:0] imem_wdata,
    input  wire [31:0] srcv,
    input  wire [7:0]  evt,
    input  wire [23:0] timebase,
    output wire [7:0]  lout,
    output wire [7:0]  loe,
    output wire [7:0]  evt_set,
    output wire [7:0]  evt_clr
);
  (* anyseq *) reg        a_rxf_ne;
  (* anyseq *) reg [31:0] a_rdata;
  (* anyseq *) reg [7:0]  a_lout, a_loe, a_evt_set, a_evt_clr;
  assign rxf_ne = a_rxf_ne;
  assign rdata = a_rdata;
  assign lout = a_lout;
  assign loe = a_loe;
  assign evt_set = a_evt_set;
  assign evt_clr = a_evt_clr;
endmodule
