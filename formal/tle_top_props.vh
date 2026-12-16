// Formal properties of the chip top level (SymbiYosys). Included at the end of module
// tt_um_piyushsingh0014_tle only when FORMAL is defined.
// formal/top.sby replaces every lane with formal/tle_lane_stub.v, whose outputs are free
// variables, so these properties hold whatever the lane programs do, for any pad inputs and
// any host SPI traffic.
//
//   - While rst_n is low, no pad is driven (all uio_oe low, all outputs low).
//   - A pad whose PADCFG entry is 0 (the reset value) is never driven: after reset nothing
//     drives a pin until the host routes it.
//   - A bidirectional pad in open-drain mode never drives high, and in open-source mode
//     never drives low, whatever the lane does: a program bug cannot short an I2C, 1-Wire
//     or CAN-transceiver line against another device.
//   - uo_out[7] is always the host-port MISO: no lane or PADCFG setting can take over the
//     host link.

  reg fv_past = 1'b0;
  reg fv_rst_q, fv_miso_q;
  always @(posedge clk) begin
    fv_past <= 1'b1;
    fv_rst_q <= rst_ni;          // internal reset, one cycle ago
    fv_miso_q <= hp_miso;
  end
  always @(*) if (!fv_past) assume (!rst_n);

  always @(*) if (!rst_n) begin
    assert (uio_oe == 8'd0);
    assert (uio_out == 8'd0);
    assert (uo_out == 8'd0);
  end

  genvar fp;
  generate for (fp = 0; fp < 16; fp = fp + 1) begin : g_fv_pad
    wire [7:0] cfg = padcfg[fp];
    reg  [7:0] cfg_q;            // PADCFG entry one cycle ago (the pads are registered)
    always @(posedge clk) cfg_q <= cfg;
    if (fp < 8) begin : g_uo
      if (fp != 7) begin : g_lane_pad
        always @(*) if (fv_past && fv_rst_q && cfg_q == 8'd0) assert (!uo_out[fp]);
      end
    end else begin : g_uio
      always @(*) if (fv_past && fv_rst_q) begin
        if (cfg_q == 8'd0) assert (!uio_oe[fp - 8] && !uio_out[fp - 8]);
        if (cfg_q[7:6] == 2'd1) assert (!(uio_oe[fp - 8] && uio_out[fp - 8]));   // open-drain
        if (cfg_q[7:6] == 2'd2) assert (!(uio_oe[fp - 8] && !uio_out[fp - 8]));  // open-source
      end
    end
  end endgenerate

  always @(*) if (fv_past && rst_n) assert (uo_out[7] == fv_miso_q);
