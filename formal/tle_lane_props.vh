// Formal properties of one timed lane (SymbiYosys). Included at the end of module tle_lane
// only when FORMAL is defined (read_verilog -formal), so synthesis and simulation never see it.
// Every property holds for ANY program in IMEM and ANY host behaviour: the harness
// (formal/fv_lane.v) drives every lane input from a free variable on every cycle.
//
// Property groups (one SymbiYosys task each, see formal/lane.sby):
//   FV_FIFO   TX and RX FIFOs behave as 4-entry queues: never over- or underflow, never
//             reorder, lose or corrupt a word (checked against a shift-register queue).
//   FV_STUFF  Bit stuffing: after `sync chain`, the TX stream never has a run longer than N,
//             and the RX side drops exactly the bit after every run of N.
//   FV_CRC    The CRC register follows the textbook bit-serial CRC for every width (1-32),
//             polynomial and bit source (TX or RX), and `mov crc` reads the xor-out value.

  reg fv_past = 1'b0;
  reg fv_rst_q, fv_restart_q;
  always @(posedge clk) begin
    fv_past <= 1'b1;
    fv_rst_q <= rst_n;
    fv_restart_q <= restart;
  end
  // the chip reset is asserted in the first cycle; after that the harness may assert it again
  always @(*) if (!fv_past) assume (!rst_n);
  wire fv_live = fv_past & rst_n & fv_rst_q & ~fv_restart_q;   // no reset in this or the last cycle

`ifdef FV_FIFO
  // ---------------------------------------------------------------- FIFOs
  // Reference: a 4-deep shift-register queue (entry 0 = oldest). It accepts a host push when
  // fewer than 4 words remain after this cycle's pop.
  reg [31:0] rt_q [0:3];
  reg [2:0]  rt_n;
  reg [31:0] rr_q [0:3];
  reg [2:0]  rr_n;
  wire       rt_pop  = lane_txf_pop;
  wire [2:0] rt_left = rt_n - {2'b0, rt_pop};
  wire       rt_push = host_txf_push & (rt_left != 3'd4);
  wire       rr_pop  = rxf_pop & (rr_n != 3'd0);
  wire [2:0] rr_left = rr_n - {2'b0, rr_pop};
  wire       rr_push = lane_rxf_push;
  integer fq;
  always @(posedge clk) begin
    if (!rst_n || restart) begin
      rt_n <= 3'd0; rr_n <= 3'd0;
    end else begin
      for (fq = 0; fq < 3; fq = fq + 1) begin
        if (rt_pop) rt_q[fq] <= rt_q[fq + 1];
        if (rr_pop) rr_q[fq] <= rr_q[fq + 1];
      end
      if (rt_push) rt_q[rt_left[1:0]] <= cfg_wdata;
      if (rr_push) rr_q[rr_left[1:0]] <= rxf_push_v;
      rt_n <= rt_left + {2'b0, rt_push};
      rr_n <= rr_left + {2'b0, rr_push};
    end
  end

  always @(*) if (fv_past && rst_n) begin
    // counts stay in range and match the reference queue
    assert (txf_cnt <= 3'd4);
    assert (rxf_cnt <= 3'd4);
    assert (txf_cnt == rt_n);
    assert (rxf_cnt == rr_n);
    // the lane never pops an empty TX FIFO or pushes a full RX FIFO
    assert (!(lane_txf_pop && txf_empty));
    assert (!(lane_rxf_push && rxf_full));
    // FIFO status visible to the host is the real count
    if (cfg_addr == `TLE_L_FSTAT) assert (rdata == {25'd0, rr_n, 1'b0, rt_n});
  end
  // every stored word equals the reference word in the same queue position: the lane reads
  // the oldest host word, and the host reads the oldest lane word
  genvar fe;
  generate for (fe = 0; fe < 4; fe = fe + 1) begin : g_fv_fifo
    wire [1:0] ti = txf_rd + fe;
    wire [1:0] ri = rxf_rd + fe;
    always @(*) if (fv_past && rst_n) begin
      if (fe < rt_n) assert (txf_mem[ti] == rt_q[fe]);
      if (fe < rr_n) assert (rxf_mem[ri] == rr_q[fe]);
    end
  end endgenerate
  always @(*) if (fv_past && rst_n) begin
    if (rt_n != 0) assert (txf_head == rt_q[0]);
    if (cfg_addr == `TLE_L_RXF) assert (rdata == ((rr_n != 0) ? rr_q[0] : 32'd0));
    assert (rxf_ne == (rr_n != 0));
  end
`ifdef FV_COVER
  // reachability (non-vacuity): both FIFOs fill up, and a host push to a full FIFO is dropped
  always @(*) if (fv_live) begin
    cover (rt_n == 3'd4);
    cover (rr_n == 3'd4);
    cover (host_txf_push && !rt_push);
    cover (rr_pop && rr_push && rr_n == 3'd3);       // host and lane use the RX FIFO in one cycle
  end
`endif
`endif

`ifdef FV_STUFF
  // ---------------------------------------------------------------- bit stuffing
  // A monitor counts runs in the emitted TX bit stream (data and stuff bits) and in the
  // received bit stream (before destuffing). It starts counting at a chain reset (`sync
  // chain`, restart or chip reset) and stops when stuffing is switched off, a raw symbol is
  // sent (`set sym`), or the host rewrites the CHAIN register.
  wire fv_chain_cfg = cfg_we & (cfg_addr == `TLE_L_CHAIN);
  wire fv_ident     = f_stuff_identical;
  wire [2:0] fv_n   = f_stuff_n;

  reg       mt_on, mr_on;
  reg [3:0] mt_run, mr_run;     // run length so far, saturating at 15
  reg       mt_last, mr_last;
  wire      mt_cont = fv_ident ? (tx_b == mt_last) : tx_b;
  wire      mr_cont = fv_ident ? (rx_d == mr_last) : rx_d;
  wire [3:0] mt_next = mt_cont ? ((mt_run == 4'd15) ? 4'd15 : mt_run + 4'd1) : (fv_ident ? 4'd1 : 4'd0);
  wire [3:0] mr_next = mr_cont ? ((mr_run == 4'd15) ? 4'd15 : mr_run + 4'd1) : (fv_ident ? 4'd1 : 4'd0);

  always @(posedge clk) begin
    if (!rst_n || restart) begin
      mt_on <= 1'b1; mt_run <= 4'd0; mt_last <= 1'b0;
      mr_on <= 1'b1; mr_run <= 4'd0; mr_last <= 1'b0;
    end else if (run) begin
      if (tx_emit) begin mt_run <= mt_next; mt_last <= tx_b; end
      if (rx_tick) begin mr_run <= mr_next; mr_last <= rx_d; end
      // a wrong stuff bit is a line error (flagged in stuff_err): the frame is lost, so the
      // RX monitor stops there
      if (rx_tick && rx_isstuff && mr_cont) mr_on <= 1'b0;
      if (c && chain_rst_i) begin
        mt_on <= 1'b1; mt_run <= 4'd0; mt_last <= 1'b0;
        mr_on <= 1'b1; mr_run <= 4'd0; mr_last <= 1'b0;
      end else begin
        if (!stuff_on || (enc_w && enc_sym) || (c && nostuff_i)) mt_on <= 1'b0;
        if (!stuff_on || (c && nostuff_i)) mr_on <= 1'b0;
      end
      if (fv_chain_cfg) begin mt_on <= 1'b0; mr_on <= 1'b0; end
    end else if (fv_chain_cfg) begin
      mt_on <= 1'b0; mr_on <= 1'b0;
    end
  end

  always @(*) if (fv_live && fv_n != 3'd0) begin
    // TX: no emitted run is longer than N identical bits (or N ones)
    if (mt_on && stuff_on) assert (mt_run <= {1'b0, fv_n});
    if (run && mt_on && stuff_on && tx_emit) assert (mt_next <= {1'b0, fv_n});
    // ... and a stuff bit is sent exactly when the run has reached N
    if (mt_on && stuff_on && tick_b) assert (stuff_needed == (mt_run == {1'b0, fv_n}));
    // the stuff bit breaks the run
    if (mt_on && stuff_on && tick_b && stuff_needed) assert (!mt_cont);
    // RX: the destuffer drops exactly the bit after a run of N, and flags it when that bit
    // does not break the run
    if (run && mr_on && stuff_on && rx_tick) begin
      assert (rx_isstuff == (mr_run == {1'b0, fv_n}));
      if (rx_isstuff) assert (set_se == mr_cont);
    end
    // inductive helpers: the hardware run counters agree with the monitors
    // received runs (stuff bits included) never exceed N either, unless a stuff error ended
    // the frame
    if (mr_on && stuff_on) assert (mr_run <= {1'b0, fv_n});
    // inductive helpers: the hardware run counters agree with the monitors
    if (mt_on && stuff_on) assert ({1'b0, tx_run} == mt_run && tx_last == mt_last);
    if (mr_on && stuff_on) assert ({1'b0, rx_run} == mr_run && rx_last == mr_last);
  end
`ifdef FV_COVER
  always @(*) if (fv_live && fv_n != 3'd0) begin
    cover (run && mt_on && stuff_on && tick_b && stuff_needed);         // a stuff bit is sent
    cover (run && mr_on && stuff_on && rx_tick && rx_isstuff && !set_se);  // one is dropped
    cover (run && mr_on && stuff_on && rx_tick && set_se);              // a bad one is flagged
  end
`endif
`endif

`ifdef FV_CRC
  // ---------------------------------------------------------------- CRC
  // Textbook bit-serial CRC (MSB-first, "Galois" form) written independently of crc_step:
  // shift in one bit; if (old top bit XOR data bit) is 1, XOR the low W bits with the
  // polynomial. Bits at or above the width are kept at zero.
  function [31:0] fv_crc_ref;
    input [31:0] cr;
    input        b;
    input [5:0]  w;            // 1..32
    input [31:0] poly;
    integer k;
    reg fb;
    begin
      fb = cr[w - 1] ^ b;
      for (k = 0; k < 32; k = k + 1)
        if (k < w) fv_crc_ref[k] = ((k == 0) ? 1'b0 : cr[k - 1]) ^ (fb & poly[k]);
        else       fv_crc_ref[k] = 1'b0;
    end
  endfunction

  wire fv_tx_bit = tx_emit & tx_is_data & crc_run & ~f_crc_src_rx;
  wire fv_rx_bit = rx_deliver & crc_run & f_crc_src_rx;
  reg  fv_step_q, fv_ovr_q, fv_cfg_q, fv_b_q;
  reg  [31:0] fv_crc_q;
  always @(posedge clk) begin
    fv_step_q <= run & (fv_tx_bit | fv_rx_bit);
    fv_ovr_q  <= run & c & crc_we;
    fv_cfg_q  <= cfg_we & (cfg_addr == `TLE_L_CHAIN || cfg_addr == `TLE_L_CRCPOLY);
    fv_b_q    <= fv_tx_bit ? tx_b : rx_d;
    fv_crc_q  <= crc;
  end

  always @(*) if (fv_live) begin
    // one data bit through the chain = one textbook CRC step (config unchanged since then)
    if (fv_step_q && !fv_ovr_q && !fv_cfg_q)
      assert (crc == fv_crc_ref(fv_crc_q, fv_b_q, crc_w, f_crc_poly));
    // no data bit, no instruction write: the register holds
    if (!fv_step_q && !fv_ovr_q) assert (crc == fv_crc_q);
    // `mov crc` reads the register with the optional xor-out, masked to the width
    assert (crc_final == ((crc ^ (f_crc_xor_ones ? lowmask(crc_w) : 32'd0)) & lowmask(crc_w)));
    // the jmp crc_ok condition compares only the low W bits with the residue
    assert (crc_ok == ((crc & lowmask(crc_w)) == (f_crc_res & lowmask(crc_w))));
  end
`ifdef FV_COVER
  always @(*) if (fv_live) begin
    cover (fv_step_q && !fv_ovr_q && !fv_cfg_q && !f_crc_src_rx);       // TX bit into the CRC
    cover (fv_step_q && !fv_ovr_q && !fv_cfg_q && f_crc_src_rx);        // RX bit into the CRC
  end
`endif
`endif
