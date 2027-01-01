/*
 * Timed-Lane Engine: one timed lane.
 *
 * A PIO-like single-cycle state machine with an NCO/DPLL tick generator and a
 * coding chain (CRC/LFSR, bit stuffer/destuffer, NRZ/NRZI/Manchester/differential
 * encoder, NRZ/NRZI decoder, readback comparator), a trained decoder (tle_neural.v) and, in
 * lane 0, frame repair (tle_repair.v).
 *
 * This RTL mirrors model/tle/model.py (Lane.cycle) register for register; the
 * golden model is the specification. Keep the two in step.
 *
 * SPDX-License-Identifier: Apache-2.0
 */
`default_nettype none
`include "tle_isa.vh"

module tle_lane #(
    parameter HAS_REPAIR = 1         // build the frame repair unit in this lane
) (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        run,          // lane executes this cycle (enabled or single-stepped)
    input  wire        restart,      // reset all dynamic lane state (not config or IMEM)

    // host register bus (offsets within this lane's block)
    input  wire        cfg_we,
    input  wire [4:0]  cfg_addr,
    input  wire [31:0] cfg_wdata,
    input  wire        rxf_pop,      // host finished reading the RX FIFO head: pop it
    output wire        rxf_ne,       // RX FIFO not empty
    output reg  [31:0] rdata,
    input  wire        imem_we,
    input  wire        wmem_we,      // trained decoder weights (rows 0-7)
    input  wire [4:0]  imem_waddr,
    input  wire [31:0] imem_wdata,

    // fabric
    input  wire [31:0] srcv,         // source vector: pads, lane pins, event flags
    input  wire [7:0]  evt,
    input  wire [23:0] timebase,
    output reg  [7:0]  lout,
    output reg  [7:0]  loe,
    output reg  [7:0]  evt_set,
    output reg  [7:0]  evt_clr
);

  // ------------------------------------------------------------------ config
  reg [31:0] c_shiftctl, c_pinctl, c_taps0, c_taps1, c_nco0, c_nco1, c_ncosp, c_dpll;
  reg [31:0] c_chain, c_crcpoly, c_crcres, c_match0, c_match1;
`include "tle_lane_fields.vh"

  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      c_shiftctl <= 0; c_pinctl <= 0; c_taps0 <= 0; c_taps1 <= 0; c_nco0 <= 0; c_nco1 <= 0;
      c_ncosp <= 0; c_dpll <= 0; c_chain <= 0; c_crcpoly <= 0; c_crcres <= 0;
      c_match0 <= 0; c_match1 <= 0;
    end else if (cfg_we) begin
      case (cfg_addr)
        `TLE_L_SHIFTCTL: c_shiftctl <= cfg_wdata & `TLE_MASK_SHIFTCTL;
        `TLE_L_PINCTL:   c_pinctl   <= cfg_wdata & `TLE_MASK_PINCTL;
        `TLE_L_TAPS0:    c_taps0    <= cfg_wdata & `TLE_MASK_TAPS0;
        `TLE_L_TAPS1:    c_taps1    <= cfg_wdata & `TLE_MASK_TAPS1;
        `TLE_L_NCO0:     c_nco0     <= cfg_wdata & `TLE_MASK_NCO0;
`ifndef TLE_EXP_NO_BANK1
        `TLE_L_NCO1:     c_nco1     <= cfg_wdata & `TLE_MASK_NCO1;
`endif
`ifdef TLE_EXP_NO_BANK1
        `TLE_L_NCOSP:    c_ncosp    <= cfg_wdata & `TLE_MASK_NCOSP & 32'hFFFF00FF;
`else
        `TLE_L_NCOSP:    c_ncosp    <= cfg_wdata & `TLE_MASK_NCOSP;
`endif
        `TLE_L_DPLL:     c_dpll     <= cfg_wdata & `TLE_MASK_DPLL;
        `TLE_L_CHAIN:    c_chain    <= cfg_wdata & `TLE_MASK_CHAIN;
        `TLE_L_CRCPOLY:  c_crcpoly  <= cfg_wdata & `TLE_MASK_CRCPOLY;
        `TLE_L_CRCRES:   c_crcres   <= cfg_wdata & `TLE_MASK_CRCRES;
        `TLE_L_MATCH0:   c_match0   <= cfg_wdata & `TLE_MASK_MATCH0;
`ifndef TLE_EXP_ONE_MATCH
        `TLE_L_MATCH1:   c_match1   <= cfg_wdata & `TLE_MASK_MATCH1;
`endif
        default: ;
      endcase
    end
  end

  // ------------------------------------------------------------------ IMEM
  wire [23:0] instr;
`ifndef TLE_FLOP_IMEM
  // Latch array (default): about 40% smaller per bit than flip-flops, and no hold buffers.
  // A write registers the data (held until the next write) and a one-cycle one-hot row
  // enable. Each row has an integrated clock gate (tle_clkgate), so the row's latches are
  // transparent only during the high phase of the cycle after the write. Every path through
  // the latches is then a full-cycle path for timing, and the data is stable while they are
  // open. A write becomes visible to the lane two cycles after imem_we.
  // Latches have no reset: IMEM contents are undefined until the host loads a program.
  // Define TLE_FLOP_IMEM for the flip-flop version.
  reg [31:0] imem_wd_q;             // shared with the weights of the trained decoder
  reg [31:0] imem_row_q;
  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      imem_wd_q  <= 32'd0;
      imem_row_q <= 32'd0;
    end else begin
      if (imem_we | wmem_we) imem_wd_q <= imem_wdata;
      imem_row_q <= imem_we ? (32'd1 << imem_waddr) : 32'd0;
    end
  end
  wire [23:0] imem_q [0:31];
  genvar gi;
  generate
    for (gi = 0; gi < 32; gi = gi + 1) begin : g_imem
      wire gclk;
      tle_clkgate u_cg (.clk(clk), .en(imem_row_q[gi]), .gclk(gclk));
      reg [23:0] q;
      /* verilator lint_off LATCH */
      always @(*) if (gclk) q = imem_wd_q[23:0];
      /* verilator lint_on LATCH */
      assign imem_q[gi] = q;
    end
  endgenerate
  assign instr = imem_q[pc];
`else
  reg [31:0] imem_wd_q;
  always @(posedge clk or negedge rst_n)
    if (!rst_n) imem_wd_q <= 32'd0;
    else if (wmem_we) imem_wd_q <= imem_wdata;
  reg [23:0] imem [0:31];
  integer ii;
  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      for (ii = 0; ii < 32; ii = ii + 1) imem[ii] <= 24'd0;
    end else if (imem_we) begin
      imem[imem_waddr] <= imem_wdata[23:0];
    end
  end
  assign instr = imem[pc];
`endif

  // ------------------------------------------------------------------ state
  reg [4:0]  pc, delay;
  reg        armed;
  reg [15:0] x, y;
  reg [31:0] isr, osr;
  reg [5:0]  isr_cnt, osr_cnt;
  reg [7:0]  tap_prev;
  reg [23:0] phase;
  reg        tick_b, tick_s, tick_m, sub_tick;
  reg        hs_armed, soft_en;
  reg        mismatch, stuff_err, edge_f, match_f;
  reg [31:0] crc;
  reg        crc_run, bank;
  reg [23:0] tstamp;
  reg        stuff_on;
  reg [2:0]  tx_run, rx_run;
  reg        tx_last, tx_level, man_pending;
  reg        rx_bit, rx_v, rx_last, rx_prev;

  // FIFOs: 4 x 32, circular
  reg [31:0] txf_mem [0:3];
  reg [31:0] rxf_mem [0:3];
  reg [1:0]  txf_rd, rxf_rd;
  reg [2:0]  txf_cnt, rxf_cnt;
  wire       txf_empty = (txf_cnt == 3'd0);
  wire       rxf_full  = (rxf_cnt == 3'd4);
  wire [31:0] txf_head = txf_mem[txf_rd];
  wire [31:0] rxf_head = rxf_mem[rxf_rd];
  assign rxf_ne = (rxf_cnt != 3'd0);

  // ------------------------------------------------------------------ taps and edges
  wire [4:0] tap_sel [0:7];
  assign tap_sel[0] = f_tap0; assign tap_sel[1] = f_tap1; assign tap_sel[2] = f_tap2;
  assign tap_sel[3] = f_tap3; assign tap_sel[4] = f_tap4; assign tap_sel[5] = f_tap5;
  assign tap_sel[6] = f_tap6; assign tap_sel[7] = f_tap7;
  reg [7:0] tapv;
  integer ti;
  always @(*) for (ti = 0; ti < 8; ti = ti + 1) tapv[ti] = srcv[tap_sel[ti]];

  wire sync_v = tapv[f_sync_tap];
  wire sync_p = tap_prev[f_sync_tap];
  wire qual   = (sync_v & ~sync_p & f_sync_edge[0]) | (~sync_v & sync_p & f_sync_edge[1]);

  // ------------------------------------------------------------------ helpers
  wire [5:0]  pull_thr = (f_pull_thresh == 5'd0) ? 6'd32 : {1'b0, f_pull_thresh};
  wire [5:0]  push_thr = (f_push_thresh == 5'd0) ? 6'd32 : {1'b0, f_push_thresh};
  wire [5:0]  crc_w    = (f_crc_width == 5'd0) ? 6'd32 : {1'b0, f_crc_width};
  wire [31:0] cmask    = (f_crc_width == 5'd0) ? 32'hFFFFFFFF : lowmask({1'b0, f_crc_width});
  wire [31:0] cpoly    = f_crc_poly & cmask;
  wire        crc_ok   = ((crc ^ f_crc_res) & cmask) == 32'd0;
  wire [31:0] crc_final = (crc ^ (f_crc_xor_ones ? cmask : 32'd0)) & cmask;

  wire [4:0]  crc_msb  = crc_w[4:0] - 5'd1;   // crc_w is 1..32; 32 wraps to bit 31

  function [31:0] crc_step;
    input [31:0] c;
    input        b;
    reg          fb;
    begin
      fb = c[crc_msb] ^ b;
      crc_step = ((c << 1) & cmask) ^ (fb ? cpoly : 32'd0);
    end
  endfunction

  function [31:0] bitrev;
    input [31:0] v;
    integer k;
    begin
      for (k = 0; k < 32; k = k + 1) bitrev[k] = v[31 - k];
    end
  endfunction

  // ones in the lowest n bits (n = 0 to 32)
  function [31:0] lowmask;
    input [5:0] n;
    reg [1:0]  m1;
    reg [3:0]  m2;
    reg [7:0]  m3;
    reg [15:0] m4;
    begin
      m1 = {1'b0, n[0]};
      m2 = n[1] ? {m1, 2'b11}       : {2'b0, m1};
      m3 = n[2] ? {m2, 4'hF}        : {4'd0, m2};
      m4 = n[3] ? {m3, 8'hFF}       : {8'd0, m3};
      lowmask = (n[4] ? {m4, 16'hFFFF} : {16'd0, m4}) | {32{n[5]}};
    end
  endfunction

  // rotate left. Written as five rows of multiplexers, so that synthesis cannot merge it with
  // other shifters: a merged one waits for the decision which instruction may use it.
  function [31:0] rotl;
    input [31:0] a;
    input [4:0]  n;
    reg [31:0] b;
    begin
      b = a;
      b = n[4] ? {b[15:0], b[31:16]} : b;
      b = n[3] ? {b[23:0], b[31:24]} : b;
      b = n[2] ? {b[27:0], b[31:28]} : b;
      b = n[1] ? {b[29:0], b[31:30]} : b;
      rotl = n[0] ? {b[30:0], b[31]} : b;
    end
  endfunction

  // ------------------------------------------------------------------ fetch / issue
  wire [3:0]  op    = instr[23:20];
  wire [1:0]  itick = instr[19:18];
  wire [4:0]  sd    = instr[17:13];
  wire [12:0] arg   = instr[12:0];

  wire tick_ok = armed | (itick == 2'd0) | (itick == 2'd1 & tick_b) |
                 (itick == 2'd2 & tick_s) | (itick == 2'd3 & tick_m);
  wire issue   = (delay == 5'd0) & tick_ok;

  wire stuff_needed = (f_stuff_n != 3'd0) & stuff_on & (tx_run == f_stuff_n);
  wire chain_ready  = tick_b & ~stuff_needed;

  // side-set / delay split
  wire [2:0] sc = (f_side_count > 3'd5) ? 3'd5 : f_side_count;
  reg        side_en;
  reg [2:0]  side_nb;
  reg [4:0]  side_val, dly;
  always @(*) begin
    side_en = 1'b0; side_nb = 3'd0; side_val = 5'd0; dly = sd;
    if (sc != 3'd0) begin
      dly = sd & ((5'd1 << (3'd5 - sc)) - 5'd1);
      if (f_side_opt) begin
        side_nb  = sc - 3'd1;
        side_en  = sd[4];
        side_val = (sd >> (3'd4 - side_nb)) & ((5'd1 << side_nb) - 5'd1);
      end else begin
        side_nb  = sc;
        side_en  = 1'b1;
        side_val = sd >> (3'd5 - sc);
      end
    end
  end

  // ------------------------------------------------------------------ execute (intent)
  reg        done;
  reg        jump_en;
  reg [4:0]  jump_to;
  reg        x_we, y_we;
  reg [15:0] x_wv, y_wv;
  reg        isr_we, osr_we;
  reg [31:0] isr_wv, osr_wv;
  reg [5:0]  isr_cnt_wv, osr_cnt_wv;
  reg        txf_pop_i, rxf_push_i;
  reg [31:0] rxf_push_v;
  reg        ipw_en, ipw_dir;
  reg [2:0]  ipw_base;
  reg [5:0]  ipw_cnt;
  reg [31:0] ipw_val;
  reg        out_enc_i, sym_i, in_dec_i;
  reg        enc_bit;
  reg [7:0]  sym_v;
  reg        hard_i, arm_i, soft_on_i, soft_off_i, nostuff_i, stuff_i, chain_rst_i;
  reg        clr_mis, clr_se, clr_edge;
  reg        crc_we;
  reg [31:0] crc_wv;
  reg        crc_run_we, crc_run_wv;
  reg        match_we, match_wv;
  reg        bank_we, bank_wv;
  reg [7:0]  ev_set_i, ev_clr_i;
  reg        fix_go_i;
  wire       fix_found;
  wire [31:0] fix_word;

  // scratch
  reg        cond;
  reg [5:0]  cnt;
  reg [31:0] v;
  reg [15:0] win;
  reg        refill;
  reg [2:0]  dst;

  // One 32-bit rotator does all `in` and `out` shifts. A shift by n is a rotation by n with n bits
  // replaced (`in`) or cleared (`out`); to the right it is a rotation to the left by 32 - n.
  wire        sh_in    = (op == `TLE_OP_IN);
  wire        sh_right = sh_in ? f_in_right : f_out_right;
  wire        sh_one   = sh_in ? (arg[7:5] == `TLE_IN_DEC) : (arg[7:5] == `TLE_OUT_ENC);
  wire [5:0]  sh_cnt   = sh_one ? 6'd1 : {arg[4:0] == 5'd0, arg[4:0]};
  wire [4:0]  sh_rot   = sh_right ? -sh_cnt[4:0] : sh_cnt[4:0];
  wire [31:0] sh_mask  = lowmask(sh_cnt);
  wire        osr_refill = f_autopull & (osr_cnt >= pull_thr);
  wire [31:0] sh_osr   = osr_refill ? txf_head : osr;
  reg  [31:0] in_v;
  always @(*)
    case (arg[7:5])
      3'd0: in_v = {24'd0, tapv};
      3'd1: in_v = {16'd0, x};
      3'd2: in_v = {16'd0, y};
      3'd3: in_v = 32'd0;
      3'd4: in_v = {31'd0, rx_bit};
      3'd5: in_v = {8'd0, tstamp};
      3'd6: in_v = isr;
      default: in_v = osr;
    endcase
  // `in`: isr_cnt + n >= threshold and isr_cnt + n > 32, with the register part worked out first
  wire [6:0]  isr_need = (push_thr > isr_cnt) ? {1'b0, push_thr} - {1'b0, isr_cnt} : 7'd0;
  wire        isr_fills = ({1'b0, sh_cnt} >= isr_need);
  wire        isr_over  = isr_cnt[5] | (sh_cnt > 6'd32 - isr_cnt);
  wire [31:0] sh_src   = sh_in ? (f_in_right ? ((isr & ~sh_mask) | (in_v & sh_mask)) : isr) : sh_osr;
  wire [31:0] sh_res   = rotl(sh_src, sh_rot);
  wire [31:0] in_isr   = f_in_right ? sh_res : ((sh_res & ~sh_mask) | (in_v & sh_mask));
  wire [31:0] out_v    = (f_out_right ? sh_osr : sh_res) & sh_mask;
  wire [31:0] out_osr  = sh_res & ~(f_out_right ? bitrev(sh_mask) : sh_mask);

  always @(*) begin
    done = 1'b1; jump_en = 1'b0; jump_to = 5'd0;
    x_we = 1'b0; y_we = 1'b0; x_wv = x; y_wv = y;
    isr_we = 1'b0; osr_we = 1'b0; isr_wv = isr; osr_wv = osr; isr_cnt_wv = isr_cnt; osr_cnt_wv = osr_cnt;
    txf_pop_i = 1'b0; rxf_push_i = 1'b0; rxf_push_v = isr;
    ipw_en = 1'b0; ipw_dir = 1'b0; ipw_base = 3'd0; ipw_cnt = 6'd0; ipw_val = 32'd0;
    out_enc_i = 1'b0; sym_i = 1'b0; in_dec_i = 1'b0; enc_bit = 1'b0; sym_v = arg[7:0];
    hard_i = 1'b0; arm_i = 1'b0; soft_on_i = 1'b0; soft_off_i = 1'b0;
    nostuff_i = 1'b0; stuff_i = 1'b0; chain_rst_i = 1'b0;
    clr_mis = 1'b0; clr_se = 1'b0; clr_edge = 1'b0;
    crc_we = 1'b0; crc_wv = crc; crc_run_we = 1'b0; crc_run_wv = crc_run;
    match_we = 1'b0; match_wv = match_f; bank_we = 1'b0; bank_wv = bank;
    ev_set_i = 8'd0; ev_clr_i = 8'd0; fix_go_i = 1'b0;
    cond = 1'b0; cnt = 6'd0; v = 32'd0; win = 16'd0; refill = 1'b0; dst = 3'd0;

    case (op)
      `TLE_OP_JMP: begin
        case (arg[8:5])
          4'd0:  cond = 1'b1;
          4'd1:  cond = (x == 16'd0);
          4'd2:  cond = (x != 16'd0);
          4'd3:  cond = (y == 16'd0);
          4'd4:  cond = (y != 16'd0);
          4'd5:  cond = (x != y);
          4'd6:  cond = tapv[f_jmp_tap];
          4'd7:  cond = (osr_cnt < pull_thr);
          4'd8:  cond = match_f;
          4'd9:  cond = mismatch;
          4'd10: cond = crc_ok;
          4'd11: cond = stuff_err;
          4'd12: cond = edge_f;
          4'd13: cond = ~txf_empty;
          4'd14: cond = ~tapv[f_jmp_tap];
          default: cond = fix_found;
        endcase
        if (arg[8:5] == 4'd2) begin x_we = 1'b1; x_wv = x - 16'd1; end
        if (arg[8:5] == 4'd4) begin y_we = 1'b1; y_wv = y - 16'd1; end
        clr_mis  = (arg[8:5] == 4'd9);
        clr_se   = (arg[8:5] == 4'd11);
        clr_edge = (arg[8:5] == 4'd12);
        jump_en = cond; jump_to = arg[4:0];
      end

      `TLE_OP_WAIT: begin
        case (arg[6:5])
          2'd0: done = (tapv[arg[2:0]] == arg[7]);
          2'd1: done = (srcv[arg[4:0]] == arg[7]);
          2'd2: done = (evt[arg[2:0]] == arg[7]);
          default: done = (tapv[arg[2:0]] == arg[7]) & (tap_prev[arg[2:0]] != arg[7]);
        endcase
      end

      `TLE_OP_IN: begin
        cnt = sh_cnt;
        if (arg[7:5] == `TLE_IN_DEC && !rx_v) begin
          done = 1'b0;
        end else if (f_autopush && isr_fills && rxf_full) begin
          done = 1'b0;
        end else begin
          isr_wv = in_isr;
          isr_cnt_wv = isr_over ? 6'd32 : isr_cnt + cnt;
          isr_we = 1'b1;
          if (f_autopush && isr_fills) begin
            rxf_push_i = 1'b1; rxf_push_v = isr_wv;
            isr_wv = 32'd0; isr_cnt_wv = 6'd0;
          end
          in_dec_i = (arg[7:5] == `TLE_IN_DEC);
        end
      end

      `TLE_OP_OUT: begin
        dst = arg[7:5];
        cnt = sh_cnt;
        refill = osr_refill;
        if (refill && txf_empty) begin
          done = 1'b0;
        end else if (dst == `TLE_OUT_ENC && !chain_ready) begin
          done = 1'b0;
        end else begin
          txf_pop_i = refill;
          v = out_v;
          osr_wv = out_osr;
          osr_cnt_wv = ({1'b0, (refill ? 6'd0 : osr_cnt)} + {1'b0, cnt} > 7'd32) ? 6'd32
                       : (refill ? 6'd0 : osr_cnt) + cnt;
          osr_we = 1'b1;
          case (dst)
            3'd0: begin ipw_en = 1'b1; ipw_dir = 1'b0; ipw_base = f_out_base;
                        ipw_cnt = (cnt < {2'b0, f_out_count}) ? cnt : {2'b0, f_out_count}; ipw_val = v; end
            3'd1: begin ipw_en = 1'b1; ipw_dir = 1'b1; ipw_base = f_out_base;
                        ipw_cnt = (cnt < {2'b0, f_out_count}) ? cnt : {2'b0, f_out_count}; ipw_val = v; end
            3'd2: begin x_we = 1'b1; x_wv = v[15:0]; end
            3'd3: begin y_we = 1'b1; y_wv = v[15:0]; end
            3'd5: begin out_enc_i = 1'b1; enc_bit = f_out_right ? sh_osr[0] : sh_osr[31]; end
            3'd6: begin jump_en = 1'b1; jump_to = v[4:0]; end
            3'd7: begin isr_we = 1'b1; isr_wv = v; isr_cnt_wv = cnt; end
            default: ;
          endcase
        end
      end

      `TLE_OP_PUSHPULL: begin
        if (!arg[7]) begin                       // push
          if (arg[6] && isr_cnt < push_thr) begin
            // iffull and not full: no-op
          end else if (rxf_full) begin
            if (arg[5]) done = 1'b0;
            else begin isr_we = 1'b1; isr_wv = 32'd0; isr_cnt_wv = 6'd0; end
          end else begin
            rxf_push_i = 1'b1; rxf_push_v = isr;
            isr_we = 1'b1; isr_wv = 32'd0; isr_cnt_wv = 6'd0;
          end
        end else begin                           // pull
          if (arg[6] && osr_cnt < pull_thr) begin
            // ifempty and not empty: no-op
          end else if (txf_empty) begin
            if (arg[5]) done = 1'b0;
            else begin osr_we = 1'b1; osr_wv = {16'd0, x}; osr_cnt_wv = 6'd0; end
          end else begin
            txf_pop_i = 1'b1;
            osr_we = 1'b1; osr_wv = txf_head; osr_cnt_wv = 6'd0;
          end
        end
      end

      `TLE_OP_MOV: begin
        case (arg[2:0])
          3'd0: v = {24'd0, tapv};
          3'd1: v = {16'd0, x};
          3'd2: v = {16'd0, y};
          3'd3: v = 32'd0;
          3'd4: v = {8'd0, tstamp};
          3'd5: v = crc_final;
          3'd6: v = isr;
          default: v = osr;
        endcase
        if (arg[4:3] == 2'd1) v = ~v;
        else if (arg[4:3] == 2'd2) v = bitrev(v);
        else if (arg[4:3] == 2'd3) v = fix_word;
        case (arg[7:5])
          3'd0: begin ipw_en = 1'b1; ipw_dir = 1'b0; ipw_base = f_out_base; ipw_cnt = {2'b0, f_out_count}; ipw_val = v; end
          3'd1: begin ipw_en = 1'b1; ipw_dir = 1'b1; ipw_base = f_out_base; ipw_cnt = {2'b0, f_out_count}; ipw_val = v; end
          3'd2: begin x_we = 1'b1; x_wv = v[15:0]; end
          3'd3: begin y_we = 1'b1; y_wv = v[15:0]; end
          3'd4: begin osr_we = 1'b1; osr_wv = v; osr_cnt_wv = 6'd0; end
          3'd5: begin isr_we = 1'b1; isr_wv = v; isr_cnt_wv = 6'd0; end
          3'd6: begin jump_en = 1'b1; jump_to = v[4:0]; end
          default: begin crc_we = 1'b1; crc_wv = v & cmask; end
        endcase
      end

      `TLE_OP_SET: begin
        case (arg[10:8])
          3'd0: begin ipw_en = 1'b1; ipw_dir = 1'b0; ipw_base = f_set_base; ipw_cnt = {2'b0, f_set_count}; ipw_val = {24'd0, arg[7:0]}; end
          3'd1: begin ipw_en = 1'b1; ipw_dir = 1'b1; ipw_base = f_set_base; ipw_cnt = {2'b0, f_set_count}; ipw_val = {24'd0, arg[7:0]}; end
          3'd2: begin x_we = 1'b1; x_wv = {8'd0, arg[7:0]}; end
          3'd3: begin y_we = 1'b1; y_wv = {8'd0, arg[7:0]}; end
          3'd4: begin if (chain_ready) sym_i = 1'b1; else done = 1'b0; end
          default: ;
        endcase
      end

      `TLE_OP_EVT: begin
        case (arg[4:3])
          2'd0: ev_set_i[arg[2:0]] = 1'b1;
          2'd1: ev_clr_i[arg[2:0]] = 1'b1;
          2'd2: begin if (evt[arg[2:0]]) ev_clr_i[arg[2:0]] = 1'b1; else done = 1'b0; end
          default: done = ~evt[arg[2:0]];
        endcase
      end

      `TLE_OP_SYNC: begin
        case (arg[2:0])
          3'd0: hard_i = 1'b1;
          3'd1: arm_i = 1'b1;
          3'd2: soft_on_i = 1'b1;
          3'd3: soft_off_i = 1'b1;
          3'd4: begin clr_mis = 1'b1; clr_se = 1'b1; clr_edge = 1'b1; end
          3'd5: chain_rst_i = 1'b1;
          3'd6: nostuff_i = 1'b1;
          default: stuff_i = 1'b1;
        endcase
      end

      `TLE_OP_CRC: begin
        case (arg[1:0])
          2'd0: begin crc_we = 1'b1; crc_wv = f_crc_init_ones ? cmask : 32'd0; crc_run_we = 1'b1; crc_run_wv = 1'b1; end
          2'd1: begin crc_run_we = 1'b1; crc_run_wv = 1'b0; end
          2'd2: begin crc_run_we = 1'b1; crc_run_wv = 1'b1; end
          default: fix_go_i = 1'b1;
        endcase
      end

      `TLE_OP_CMP: begin
        win = f_in_right ? isr[31:16] : isr[15:0];
        match_we = 1'b1;
        match_wv = arg[0] ? (((win ^ f_match1) & f_mask1) == 16'd0)
                          : (((win ^ f_match0) & f_mask0) == 16'd0);
      end

      `TLE_OP_ADD: begin
        if (arg[8]) begin y_we = 1'b1; y_wv = y + {{8{arg[7]}}, arg[7:0]}; end
        else        begin x_we = 1'b1; x_wv = x + {{8{arg[7]}}, arg[7:0]}; end
      end

      `TLE_OP_CFG: begin bank_we = 1'b1; bank_wv = arg[0]; end

      default: ;  // reserved opcodes execute as NOP
    endcase
  end

  wire commit = run & issue & done;   // instruction completes this cycle
  wire c      = commit;
  wire ci     = run & issue;          // enough for instructions that never wait: `done` comes late

  // ------------------------------------------------------------------ TX chain
  reg        enc_w;         // encoder drives the line this cycle
  reg        enc_sym;       // ... with a raw symbol
  reg        enc_lvl;       // logical level (before invert)
  reg        tx_emit;       // a data/stuff bit is emitted
  reg        tx_b;          // the emitted bit
  reg        tx_is_data;
  always @(*) begin
    enc_w = 1'b0; enc_sym = 1'b0; enc_lvl = tx_level; tx_emit = 1'b0; tx_b = 1'b0; tx_is_data = 1'b0;
    if (tick_b) begin
      if (stuff_needed) begin
        tx_emit = 1'b1; tx_b = f_stuff_identical ? ~tx_last : 1'b0;
      end else if (c && out_enc_i) begin
        tx_emit = 1'b1; tx_b = enc_bit; tx_is_data = 1'b1;
      end else if (c && sym_i) begin
        enc_w = 1'b1; enc_sym = 1'b1;
      end
    end else if (tick_m && man_pending) begin
      enc_w = 1'b1; enc_lvl = ~tx_level;
    end
    if (tx_emit) begin
      enc_w = 1'b1;
      case (f_tx_code)
        2'd1:    enc_lvl = tx_level ^ (f_nrzi_one_toggles ? tx_b : ~tx_b);
        2'd2:    enc_lvl = tx_b ^ f_man_pol;
        default: enc_lvl = tx_b;
      endcase
    end
  end

  // ------------------------------------------------------------------ RX chain
  wire rx_tick   = tick_s & f_rx_en;
  wire rx_r      = sync_v;
  wire rx_rl     = rx_r ^ f_invert;
  wire nn_v, nn_bit;
  wire [5:0] nn_doubt;
  wire rx_go     = (f_nn_en ? nn_v : tick_s) & f_rx_en;   // a decoded bit arrives
  wire rx_d      = f_nn_en ? nn_bit :
                   f_rx_nrzi ? (f_nrzi_one_toggles ? (rx_rl != rx_prev) : (rx_rl == rx_prev)) : rx_rl;
  wire rx_isstuff = (f_stuff_n != 3'd0) & stuff_on & (rx_run == f_stuff_n);
  wire rx_deliver = rx_go & ~rx_isstuff;
  wire set_mis   = rx_tick & f_rbk_en & (rx_r != lout[f_enc_pin]);
  wire set_se    = rx_go & rx_isstuff & (rx_d != (f_stuff_identical ? ~rx_last : 1'b0));

  // ------------------------------------------------------------------ NCO / DPLL
  wire [23:0] inc   = bank ? f_inc1 : f_inc0;
  wire [23:0] sp24  = {(bank ? f_sp1 : f_sp0), 16'd0};
  wire        hard  = (ci & hard_i) | (qual & hs_armed);
  wire signed [8:0] e9   = {phase[23], phase[23:16]};
  wire        [8:0] abs_e = e9[8] ? -e9 : e9;
  wire signed [9:0] sjw10 = {2'b00, f_sjw};
  wire signed [9:0] e10   = {e9[8], e9};
  wire signed [9:0] cl    = (e10 > sjw10) ? sjw10 : ((e10 < -sjw10) ? -sjw10 : e10);
  wire        do_soft = qual & soft_en & (abs_e <= {1'b0, f_window});
  wire signed [25:0] adj = do_soft ? -({{16{cl[9]}}, cl} <<< 16) : 26'sd0;
  wire        [25:0] total = {2'b00, phase} + {2'b00, inc} + adj;
  wire        carry = |total[25:24];
  wire [23:0] pnew  = total[23:0];
  wire xs = carry ? ((phase < sp24) | (pnew >= sp24)) : ((phase < sp24) & (pnew >= sp24));
  wire xm = carry ? ((phase < 24'h800000) | (pnew >= 24'h800000)) : ((phase < 24'h800000) & (pnew >= 24'h800000));

  // ------------------------------------------------------------------ trained decoder, repair
  tle_neural u_nn (
      .clk(clk), .rst_n(rst_n), .clr(restart), .run(run), .en(f_nn_en),
      .wd_q(imem_wd_q), .we(wmem_we), .waddr(imem_waddr[2:0]),
      .level(sync_v), .slot(phase[23:20]), .tick_b(tick_b), .sub_tick(sub_tick), .hard(hard),
      .valid(nn_v), .bit_o(nn_bit), .doubt(nn_doubt));

  generate
    if (HAS_REPAIR) begin : g_fix
      tle_repair u_fix (
          .clk(clk), .rst_n(rst_n), .clr(restart), .run(run),
          .init(ci & (op == `TLE_OP_CRC) & (arg[1:0] == `TLE_CR_INIT)), .go(ci & fix_go_i),
          .bit_v(rx_deliver & crc_run & f_crc_src_rx), .stuff_v(rx_go & rx_isstuff),
          .doubt(nn_doubt), .thr(f_fix_thr), .pair(f_fix_pair),
          .wide(crc_w > 6'd16), .msb(crc_msb[3:0]), .poly(cpoly[15:0]), .mask(cmask[15:0]),
          .syndrome((crc[15:0] ^ f_crc_res[15:0]) & cmask[15:0]),
          .found(fix_found), .word(fix_word));
    end else begin : g_nofix
      assign fix_found = 1'b0;
      assign fix_word  = 32'hFFFFFFFF;
    end
  endgenerate

  // ------------------------------------------------------------------ pins
  reg [7:0] lout_n, loe_n;
  integer p;
  always @(*) begin
    lout_n = lout; loe_n = loe;
    if (enc_w) begin
      if (enc_sym) begin
        lout_n[f_enc_pin] = sym_v[0];
        if (f_diff && f_enc_pin != 3'd7) lout_n[f_enc_pin + 3'd1] = sym_v[1];
      end else begin
        lout_n[f_enc_pin] = enc_lvl ^ f_invert;
        if (f_diff && f_enc_pin != 3'd7) lout_n[f_enc_pin + 3'd1] = ~(enc_lvl ^ f_invert);
      end
    end
    if (c && ipw_en) begin
      for (p = 0; p < 8; p = p + 1)
        if (p >= {29'd0, ipw_base} && (p - {29'd0, ipw_base}) < ipw_cnt) begin
          if (ipw_dir) loe_n[p] = ipw_val[p - {29'd0, ipw_base}];
          else         lout_n[p] = ipw_val[p - {29'd0, ipw_base}];
        end
    end
    if (run && issue && side_en && side_nb != 3'd0) begin
      for (p = 0; p < 8; p = p + 1)
        if (p >= {29'd0, f_side_base} && (p - {29'd0, f_side_base}) < side_nb)
          lout_n[p] = side_val[p - {29'd0, f_side_base}];
    end
  end

  // ------------------------------------------------------------------ host-side FIFO ops
  wire host_txf_push = cfg_we && (cfg_addr == `TLE_L_TXF);
  wire host_rxf_pop  = rxf_pop && (rxf_cnt != 3'd0);
  wire lane_txf_pop  = c & txf_pop_i;
  wire lane_rxf_push = c & rxf_push_i;
  wire [2:0] txf_after_pop = txf_cnt - {2'b0, lane_txf_pop};
  wire txf_push_ok = host_txf_push && (txf_after_pop < 3'd4);

  // ------------------------------------------------------------------ sequential
  // Dynamic lane state: cleared by the (asynchronous) chip reset and by a host restart.
`define TLE_LANE_DYN_RESET \
      pc <= 0; delay <= 0; armed <= 0; x <= 0; y <= 0; isr <= 0; isr_cnt <= 0; \
      osr <= 0; osr_cnt <= 6'd32; lout <= 0; loe <= 0; tap_prev <= 0; phase <= 0; \
      tick_b <= 0; tick_s <= 0; tick_m <= 0; sub_tick <= 0; hs_armed <= 0; soft_en <= 0; \
      mismatch <= 0; stuff_err <= 0; edge_f <= 0; match_f <= 0; crc <= 0; crc_run <= 0; \
      bank <= 0; tstamp <= 0; stuff_on <= 1'b1; tx_run <= 0; tx_last <= 0; tx_level <= 0; \
      man_pending <= 0; rx_bit <= 0; rx_v <= 0; rx_run <= 0; rx_last <= 0; rx_prev <= 0; \
      txf_rd <= 0; txf_cnt <= 0; rxf_rd <= 0; rxf_cnt <= 0;

  integer fk;
  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      `TLE_LANE_DYN_RESET
      for (fk = 0; fk < 4; fk = fk + 1) begin
        txf_mem[fk] <= 32'd0;
        rxf_mem[fk] <= 32'd0;
      end
    end else if (restart) begin
      `TLE_LANE_DYN_RESET
    end else begin
      // ---- FIFOs (host side works even when the lane is stopped) ----
      if (lane_txf_pop) txf_rd <= txf_rd + 2'd1;
      if (txf_push_ok) txf_mem[txf_rd + txf_cnt[1:0]] <= cfg_wdata;
      txf_cnt <= txf_cnt - {2'b0, lane_txf_pop} + {2'b0, txf_push_ok};
      if (host_rxf_pop) rxf_rd <= rxf_rd + 2'd1;
      if (lane_rxf_push) rxf_mem[rxf_rd + rxf_cnt[1:0]] <= rxf_push_v;
      rxf_cnt <= rxf_cnt - {2'b0, host_rxf_pop} + {2'b0, lane_rxf_push};

      if (run) begin
        tap_prev <= tapv;
        if (qual) tstamp <= timebase;

        // ---- program counter, delay, armed ----
        if (delay != 5'd0) begin
          delay <= delay - 5'd1;
        end else if (tick_ok) begin
          if (done) begin
            armed <= 1'b0;
            delay <= dly;
            if (jump_en) pc <= jump_to;
            else if (pc == f_wrap_top) pc <= f_wrap_bottom;
            else pc <= pc + 5'd1;
          end else begin
            armed <= 1'b1;
          end
        end

        // ---- datapath registers ----
        if (c && x_we) x <= x_wv;
        if (c && y_we) y <= y_wv;
        if (c && isr_we) begin isr <= isr_wv; isr_cnt <= isr_cnt_wv; end
        if (c && osr_we) begin osr <= osr_wv; osr_cnt <= osr_cnt_wv; end
        if (ci && match_we) match_f <= match_wv;
        if (ci && bank_we) bank <= bank_wv;
        if (ci && soft_on_i) soft_en <= 1'b1;
        if (ci && soft_off_i) soft_en <= 1'b0;
        if (qual && hs_armed) hs_armed <= 1'b0;
        else if (ci && arm_i) hs_armed <= 1'b1;
        else if (ci && soft_off_i) hs_armed <= 1'b0;
        if (ci && nostuff_i) stuff_on <= 1'b0;
        if (ci && (stuff_i || chain_rst_i)) stuff_on <= 1'b1;

        // ---- TX chain state ----
        if (tx_emit) begin
          if (f_tx_code == 2'd2) man_pending <= 1'b1;
          tx_level <= enc_lvl;
          if (!tx_is_data) begin
            tx_run <= f_stuff_identical ? 3'd1 : 3'd0;
            tx_last <= tx_b;
          end else begin
            if (f_stuff_identical) tx_run <= (tx_b == tx_last) ? ((tx_run == 3'd7) ? 3'd7 : tx_run + 3'd1) : 3'd1;
            else                   tx_run <= tx_b ? ((tx_run == 3'd7) ? 3'd7 : tx_run + 3'd1) : 3'd0;
            tx_last <= tx_b;
          end
        end else if (enc_w && enc_sym) begin
          tx_level <= sym_v[0] ^ f_invert;
          tx_run <= 3'd0; tx_last <= 1'b0; man_pending <= 1'b0;
        end else if (enc_w) begin               // Manchester second half
          tx_level <= enc_lvl;
          man_pending <= 1'b0;
        end

        // ---- RX chain state ----
        if (rx_tick) rx_prev <= rx_rl;
        if (rx_go) begin
          if (rx_isstuff) begin
            rx_run <= f_stuff_identical ? 3'd1 : 3'd0;
            rx_last <= rx_d;
          end else begin
            if (f_stuff_identical) rx_run <= (rx_d == rx_last) ? ((rx_run == 3'd7) ? 3'd7 : rx_run + 3'd1) : 3'd1;
            else                   rx_run <= rx_d ? ((rx_run == 3'd7) ? 3'd7 : rx_run + 3'd1) : 3'd0;
            rx_last <= rx_d;
            rx_bit <= rx_d;
          end
        end
        rx_v <= rx_deliver ? 1'b1 : ((c && in_dec_i) ? 1'b0 : rx_v);

        // ---- CRC: chain update, then instruction override ----
        if (ci && crc_we) crc <= crc_wv;
        else if (tx_emit && tx_is_data && crc_run && !f_crc_src_rx) crc <= crc_step(crc, tx_b);
        else if (rx_deliver && crc_run && f_crc_src_rx) crc <= crc_step(crc, rx_d);
        if (ci && crc_run_we) crc_run <= crc_run_wv;

        // ---- `sync chain` overrides the chain state ----
        if (ci && chain_rst_i) begin
          rx_v <= 1'b0; tx_run <= 3'd0; rx_run <= 3'd0; tx_last <= 1'b0; rx_last <= 1'b0;
          man_pending <= 1'b0;
        end

        // ---- sticky flags: set wins over clear ----
        mismatch  <= set_mis | (mismatch & ~(ci & clr_mis));
        stuff_err <= set_se  | (stuff_err & ~(ci & clr_se));
        edge_f    <= qual    | (edge_f & ~(ci & clr_edge));

        // ---- NCO ----
        if (hard) begin
          phase <= {f_hs_preset, 16'd0};
          tick_b <= 1'b0; tick_s <= 1'b0; tick_m <= 1'b0;
          sub_tick <= 1'b1;
        end else begin
          phase <= pnew;
          tick_b <= carry; tick_s <= xs; tick_m <= xm;
          sub_tick <= (pnew[23:18] != phase[23:18]);
        end

        lout <= lout_n;
        loe  <= loe_n;
      end
    end
  end

  // ------------------------------------------------------------------ outputs
  always @(*) begin
    evt_set = (run & c) ? ev_set_i : 8'd0;
    evt_clr = (run & c) ? ev_clr_i : 8'd0;
  end

  always @(*) begin
    case (cfg_addr)
`ifndef TLE_EXP_NO_CFG_READBACK
      `TLE_L_SHIFTCTL: rdata = c_shiftctl;
      `TLE_L_PINCTL:   rdata = c_pinctl;
      `TLE_L_TAPS0:    rdata = c_taps0;
      `TLE_L_TAPS1:    rdata = c_taps1;
      `TLE_L_NCO0:     rdata = c_nco0;
      `TLE_L_NCO1:     rdata = c_nco1;
      `TLE_L_NCOSP:    rdata = c_ncosp;
      `TLE_L_DPLL:     rdata = c_dpll;
      `TLE_L_CHAIN:    rdata = c_chain;
      `TLE_L_CRCPOLY:  rdata = c_crcpoly;
      `TLE_L_CRCRES:   rdata = c_crcres;
      `TLE_L_MATCH0:   rdata = c_match0;
      `TLE_L_MATCH1:   rdata = c_match1;
`endif
      `TLE_L_RXF:      rdata = (rxf_cnt != 3'd0) ? rxf_head : 32'd0;
      `TLE_L_FSTAT:    rdata = {25'd0, rxf_cnt, 1'b0, txf_cnt};
      `TLE_L_PCFLAGS:  rdata = {13'd0, fix_found, hs_armed, soft_en, crc_run, bank, armed, crc_ok,
                                match_f, edge_f, stuff_err, mismatch, 3'd0, pc};
      `TLE_L_XY:       rdata = {y, x};
      `TLE_L_ISR:      rdata = isr;
      `TLE_L_OSR:      rdata = osr;
      `TLE_L_CRC:      rdata = crc;
      `TLE_L_TSTAMP:   rdata = {8'd0, tstamp};
      default:         rdata = 32'd0;
    endcase
  end

`ifdef FORMAL
  // Formal properties (SymbiYosys, formal/lane.sby). Not seen by synthesis or simulation.
`include "tle_lane_props.vh"
`endif

endmodule

// Integrated clock gate: gclk = clk & (en sampled while clk is low).
// Synthesis uses the IHP cell; simulation uses an equivalent model.
module tle_clkgate (
    input  wire clk,
    input  wire en,
    output wire gclk
);
`ifdef SYNTHESIS
  sg13cmos5l_lgcp_1 u_icg (.GCLK(gclk), .CLK(clk), .GATE(en));
`else
  reg en_l;
  /* verilator lint_off LATCH */
  always @(*) if (!clk) en_l = en;
  /* verilator lint_on LATCH */
  assign gclk = clk & en_l;
`endif
endmodule
