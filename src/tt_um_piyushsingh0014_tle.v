/*
 * Timed-Lane Engine (TLE): a reprogrammable protocol-emulator for Tiny Tapeout (IHP CMOS5L).
 *
 * Top level: 4-pin SPI host port, global registers, input synchronisers and glitch
 * filters, four timed lanes, and the per-pad output fabric.
 *
 * Pins:  ui_in[5] = host SCK, ui_in[6] = host CS_n, ui_in[7] = host MOSI,
 *        uo_out[7] = host MISO. Every other pad is routed by the fabric.
 *
 * The golden model (model/tle/model.py, Engine.step) is the specification.
 *
 * SPDX-License-Identifier: Apache-2.0
 */
`default_nettype none
`include "tle_isa.vh"

// Number of lanes actually built (1-4). The register map always reserves four.
`ifndef TLE_N_LANES
`define TLE_N_LANES 3
`endif

module tt_um_piyushsingh0014_tle (
    input  wire [7:0] ui_in,
    output wire [7:0] uo_out,
    input  wire [7:0] uio_in,
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe,
    input  wire       ena,
    input  wire       clk,
    input  wire       rst_n
);

  // ------------------------------------------------------------------ reset
  // Asynchronous assert, synchronous release. Every flip-flop uses the asynchronous reset pin
  // that all IHP flip-flops have, so no flop needs a tie cell and no reset gate sits in
  // front of D. Internal reset releases two clocks after rst_n rises.
  reg [1:0] rst_sync;
  always @(posedge clk or negedge rst_n)
    if (!rst_n) rst_sync <= 2'b00;
    else        rst_sync <= {rst_sync[0], 1'b1};
  wire rst_ni = rst_sync[1];

  // ------------------------------------------------------------------ input sync + filter
  reg [15:0] sync1, sync2, filt_out;
  reg [1:0]  filt_cnt [0:15];
  reg [15:0] filt_en;
  reg [1:0]  filt_n;
  integer fi;
  always @(posedge clk or negedge rst_ni) begin
    if (!rst_ni) begin
      sync1 <= 16'd0; sync2 <= 16'd0; filt_out <= 16'd0;
      for (fi = 0; fi < 16; fi = fi + 1) filt_cnt[fi] <= 2'd0;
    end else begin
      sync1 <= {uio_in, ui_in};
      sync2 <= sync1;
      for (fi = 0; fi < 16; fi = fi + 1) begin
        if (sync2[fi] != filt_out[fi]) begin
          if (filt_cnt[fi] >= filt_n) begin
            filt_out[fi] <= sync2[fi];
            filt_cnt[fi] <= 2'd0;
          end else begin
            filt_cnt[fi] <= filt_cnt[fi] + 2'd1;
          end
        end else begin
          filt_cnt[fi] <= 2'd0;
        end
      end
    end
  end
  wire [15:0] pads = (filt_en & filt_out) | (~filt_en & sync2);

  // ------------------------------------------------------------------ host port (SPI mode 0)
  localparam HP_CMD = 3'd0, HP_ADDR = 3'd1, HP_WDATA = 3'd2, HP_RDUMMY = 3'd3,
             HP_RDATA = 3'd4, HP_IGNORE = 3'd5;
  reg [2:0]  hp_state;
  reg [5:0]  hp_cnt;
  reg [31:0] hp_sh, hp_shout;
  reg [15:0] hp_addr;
  reg        hp_isread, hp_miso, hp_sck_prev;
  reg        hp_rdpop;        // the word being shifted out came from an RX FIFO: pop it once
                              // its last bit has been clocked out

  wire hp_sck = sync2[5], hp_csn = sync2[6], hp_mosi = sync2[7];
  wire hp_rise = ~hp_csn & hp_sck & ~hp_sck_prev;
  wire hp_fall = ~hp_csn & ~hp_sck & hp_sck_prev;
  wire [31:0] hp_sh_n  = {hp_sh[30:0], hp_mosi};
  wire [5:0]  hp_cnt_n = hp_cnt + 6'd1;

  wire bus_we = hp_rise & (hp_state == HP_WDATA) & (hp_cnt_n == 6'd32);
  // Read data is fetched at the first falling SCK edge of each word, and an RX FIFO entry is
  // popped only after all 32 of its bits have been clocked out, so ending a read early (or
  // reading one word) never loses data.
  wire bus_re   = hp_fall & (hp_state == HP_RDATA) & (hp_cnt == 6'd0);
  wire word_end = hp_rise & (hp_state == HP_RDATA) & (hp_cnt_n == 6'd32);
  wire [3:0] rxf_ne;
  wire [15:0] bus_addr  = hp_addr;
  wire [31:0] bus_wdata = hp_sh_n;
  wire [31:0] bus_rdata;

  // address decode
  wire        in_lanes = (bus_addr[15:8] == 8'd0) & (bus_addr[7:6] == 2'b01 | bus_addr[7:6] == 2'b10);
  wire [1:0]  lane_idx = bus_addr[6:5] ^ 2'b10;           // 0x40->0, 0x60->1, 0x80->2, 0xA0->3
  wire [4:0]  lane_off = bus_addr[4:0];
  wire        in_imem  = (bus_addr[15:7] == 9'b0000_0001_0);
  wire        in_wmem  = (bus_addr[15:7] == 9'b0000_0001_1) & (bus_addr[4:3] == 2'd0);
  wire        is_port  = in_lanes & (lane_off == `TLE_L_TXF | lane_off == `TLE_L_RXF);
  wire [15:0] addr_inc = is_port ? bus_addr : bus_addr + 16'd1;

  always @(posedge clk or negedge rst_ni) begin
    if (!rst_ni) begin
      hp_state <= HP_CMD; hp_cnt <= 6'd0; hp_sh <= 32'd0; hp_addr <= 16'd0;
      hp_isread <= 1'b0; hp_shout <= 32'd0; hp_miso <= 1'b0; hp_sck_prev <= 1'b0;
      hp_rdpop <= 1'b0;
    end else begin
      hp_sck_prev <= hp_sck;
      if (hp_csn) begin
        hp_state <= HP_CMD; hp_cnt <= 6'd0; hp_shout <= 32'd0; hp_miso <= 1'b0;
        hp_rdpop <= 1'b0;
      end else if (hp_rise) begin
        hp_sh <= hp_sh_n;
        hp_cnt <= hp_cnt_n;
        case (hp_state)
          HP_CMD: if (hp_cnt_n == 6'd8) begin
            hp_isread <= (hp_sh_n[7:0] == 8'h03);
            hp_state <= (hp_sh_n[7:0] == 8'h02 || hp_sh_n[7:0] == 8'h03) ? HP_ADDR : HP_IGNORE;
            hp_cnt <= 6'd0;
          end
          HP_ADDR: if (hp_cnt_n == 6'd16) begin
            hp_addr <= hp_sh_n[15:0];
            hp_state <= hp_isread ? HP_RDUMMY : HP_WDATA;
            hp_cnt <= 6'd0;
          end
          HP_WDATA: if (hp_cnt_n == 6'd32) begin
            hp_addr <= addr_inc;
            hp_cnt <= 6'd0;
          end
          HP_RDUMMY: if (hp_cnt_n == 6'd8) begin
            hp_state <= HP_RDATA;
            hp_cnt <= 6'd0;
          end
          HP_RDATA: if (hp_cnt_n == 6'd32) begin
            hp_addr <= addr_inc;
            hp_rdpop <= 1'b0;
            hp_cnt <= 6'd0;
          end
          default: hp_cnt <= 6'd0;
        endcase
      end else if (bus_re) begin
        hp_miso <= bus_rdata[31];
        hp_shout <= {bus_rdata[30:0], 1'b0};
        hp_rdpop <= in_lanes & (lane_off == `TLE_L_RXF) & rxf_ne[lane_idx];
      end else if (hp_fall) begin
        hp_miso <= hp_shout[31];
        hp_shout <= {hp_shout[30:0], 1'b0};
      end
    end
  end

  // ------------------------------------------------------------------ global registers
  reg [3:0]  lane_en, step_q;
  reg [7:0]  evt, irq_mask;
  reg [15:0] hgpio_out, hgpio_oe;
  reg [7:0]  padcfg [0:15];
  reg [23:0] timebase;

  wire g_we = bus_we & (bus_addr[15:6] == 10'd0);
  wire [7:0] lane_evt_set [0:3];
  wire [7:0] lane_evt_clr [0:3];
  wire [7:0] evt_set_all = lane_evt_set[0] | lane_evt_set[1] | lane_evt_set[2] | lane_evt_set[3];
  wire [7:0] evt_clr_all = lane_evt_clr[0] | lane_evt_clr[1] | lane_evt_clr[2] | lane_evt_clr[3];
  wire [3:0] restart = (g_we && bus_addr[5:0] == `TLE_G_CTRL) ? bus_wdata[7:4] : 4'd0;

  integer pi;
  always @(posedge clk or negedge rst_ni) begin
    if (!rst_ni) begin
      lane_en <= 4'd0; step_q <= 4'd0; evt <= 8'd0; irq_mask <= 8'd0;
      filt_en <= 16'd0; filt_n <= 2'd0; hgpio_out <= 16'd0; hgpio_oe <= 16'd0;
      timebase <= 24'd0;
      for (pi = 0; pi < 16; pi = pi + 1) padcfg[pi] <= 8'd0;
    end else begin
      timebase <= timebase + 24'd1;
      evt <= (evt & ~evt_clr_all) | evt_set_all;
      step_q <= 4'd0;
      if (g_we) begin
        case (bus_addr[5:0])
          `TLE_G_CTRL:  lane_en <= bus_wdata[3:0];
          `TLE_G_EVT:   begin evt <= bus_wdata[7:0]; irq_mask <= bus_wdata[15:8]; end
          `TLE_G_FILT:  begin filt_en <= bus_wdata[15:0]; filt_n <= bus_wdata[17:16]; end
          `TLE_G_STEP:  step_q <= bus_wdata[3:0];
          `TLE_G_HGPIO: begin hgpio_out <= bus_wdata[15:0]; hgpio_oe <= bus_wdata[31:16]; end
          6'h08, 6'h09, 6'h0a, 6'h0b: begin
            padcfg[{bus_addr[1:0], 2'd0}]     <= bus_wdata[7:0];
            padcfg[{bus_addr[1:0], 2'd1}]     <= bus_wdata[15:8];
            padcfg[{bus_addr[1:0], 2'd2}]     <= bus_wdata[23:16];
            padcfg[{bus_addr[1:0], 2'd3}]     <= bus_wdata[31:24];
          end
          default: ;
        endcase
      end
    end
  end

  // ------------------------------------------------------------------ lanes
  wire [7:0]  lout [0:3];
  wire [7:0]  loe  [0:3];
  wire [31:0] lane_rdata [0:3];
  wire [31:0] srcv = {evt, lout[3][1:0], lout[2][1:0], lout[1][1:0], lout[0][1:0], pads};

  genvar gl;
  generate
    for (gl = 0; gl < 4; gl = gl + 1) begin : g_lane
     if (gl < `TLE_N_LANES) begin : g_on
      wire sel = in_lanes & (lane_idx == gl);
      tle_lane #(.HAS_REPAIR(gl == 0)) u_lane (
          .clk       (clk),
          .rst_n     (rst_ni),
          .run       (lane_en[gl] | step_q[gl]),
          .restart   (restart[gl]),
          .cfg_we    (bus_we & sel),
          .cfg_addr  (lane_off),
          .cfg_wdata (bus_wdata),
          .rxf_pop   (word_end & hp_rdpop & sel),
          .rxf_ne    (rxf_ne[gl]),
          .rdata     (lane_rdata[gl]),
          .imem_we   (bus_we & in_imem & (bus_addr[6:5] == gl)),
          .wmem_we   (bus_we & in_wmem & (bus_addr[6:5] == gl)),
          .imem_waddr(bus_addr[4:0]),
          .imem_wdata(bus_wdata),
          .srcv      (srcv),
          .evt       (evt),
          .timebase  (timebase),
          .lout      (lout[gl]),
          .loe       (loe[gl]),
          .evt_set   (lane_evt_set[gl]),
          .evt_clr   (lane_evt_clr[gl])
      );
     end else begin : g_off
      // lane not built: reads as zero, drives nothing
      assign rxf_ne[gl] = 1'b0;
      assign lane_rdata[gl] = 32'd0;
      assign lout[gl] = 8'd0;
      assign loe[gl] = 8'd0;
      assign lane_evt_set[gl] = 8'd0;
      assign lane_evt_clr[gl] = 8'd0;
     end
    end
  endgenerate

  // ------------------------------------------------------------------ read mux
  reg [31:0] g_rdata;
  always @(*) begin
    g_rdata = 32'd0;
    case (bus_addr[5:0])
      `TLE_G_ID:    g_rdata = `TLE_ID_VALUE;
      `TLE_G_CTRL:  g_rdata = {28'd0, lane_en};
      `TLE_G_EVT:   g_rdata = {16'd0, irq_mask, evt};
      `TLE_G_FILT:  g_rdata = {14'd0, filt_n, filt_en};
      `TLE_G_TIME:  g_rdata = {8'd0, timebase};
      `TLE_G_HGPIO: g_rdata = {hgpio_oe, hgpio_out};
      6'h08, 6'h09, 6'h0a, 6'h0b:
        g_rdata = {padcfg[{bus_addr[1:0], 2'd3}], padcfg[{bus_addr[1:0], 2'd2}],
                   padcfg[{bus_addr[1:0], 2'd1}], padcfg[{bus_addr[1:0], 2'd0}]};
      default: ;
    endcase
  end
  assign bus_rdata = (bus_addr[15:6] == 10'd0) ? g_rdata :
                     in_lanes ? lane_rdata[lane_idx] : 32'd0;

  // ------------------------------------------------------------------ output fabric
  wire irq = |(evt & irq_mask);
  reg [7:0] uo_q, uio_q, oe_q;
  reg [7:0] uo_n, uio_n, oe_n;
  reg [2:0] p_src, p_bit;
  reg [1:0] p_mode;
  reg       p_v, p_e;
  integer q;
  always @(*) begin
    uo_n = 8'd0; uio_n = 8'd0; oe_n = 8'd0;
    for (q = 0; q < 16; q = q + 1) begin
      p_src = padcfg[q][2:0]; p_bit = padcfg[q][5:3]; p_mode = padcfg[q][7:6];
      case (p_src)
        3'd1: begin p_v = lout[0][p_bit]; p_e = loe[0][p_bit]; end
        3'd2: begin p_v = lout[1][p_bit]; p_e = loe[1][p_bit]; end
        3'd3: begin p_v = lout[2][p_bit]; p_e = loe[2][p_bit]; end
        3'd4: begin p_v = lout[3][p_bit]; p_e = loe[3][p_bit]; end
        3'd5: begin p_v = hgpio_out[q];   p_e = hgpio_oe[q];   end
        3'd6: begin p_v = irq;            p_e = 1'b1;          end
        default: begin p_v = 1'b0;        p_e = 1'b0;          end
      endcase
      if (q < 8) begin
        uo_n[q] = (p_mode == 2'd3) ? ~p_v : p_v;
      end else begin
        case (p_mode)
          2'd1:    begin uio_n[q - 8] = 1'b0;  oe_n[q - 8] = p_e & ~p_v; end
          2'd2:    begin uio_n[q - 8] = 1'b1;  oe_n[q - 8] = p_e & p_v;  end
          2'd3:    begin uio_n[q - 8] = ~p_v;  oe_n[q - 8] = p_e;        end
          default: begin uio_n[q - 8] = p_v;   oe_n[q - 8] = p_e;        end
        endcase
      end
    end
    uo_n[7] = hp_miso;
  end

  always @(posedge clk or negedge rst_ni) begin
    if (!rst_ni) begin
      uo_q <= 8'd0; uio_q <= 8'd0; oe_q <= 8'd0;
    end else begin
      uo_q <= uo_n; uio_q <= uio_n; oe_q <= oe_n;
    end
  end

  assign uo_out  = uo_q;
  assign uio_out = uio_q;
  assign uio_oe  = oe_q;

  wire _unused = &{ena, 1'b0};

`ifdef FORMAL
  // Formal properties (SymbiYosys, formal/top.sby). Not seen by synthesis or simulation.
`include "tle_top_props.vh"
`endif

endmodule
