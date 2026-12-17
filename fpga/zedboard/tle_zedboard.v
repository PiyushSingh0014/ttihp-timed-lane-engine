/*
 * ZedBoard (Zynq-7020, xc7z020clg484-1) top level for the Timed-Lane Engine FPGA prototype.
 *
 *   Pmod JA (pins 1-4, 7-10) = ui_in[0..3], ui_in[4..7]   (host SCK = ui_in[5], CS_n = [6], MOSI = [7])
 *   Pmod JB                   = uo_out[0..7]                (host MISO = uo_out[7])
 *   Pmod JC                   = uio[0..7]                   (bidirectional, weak pull-ups)
 *   LD0-LD6 = uo_out[0..6], LD7 = heartbeat (~1 Hz)
 *   BTNC = reset (also reruns the self-test)
 *
 * Clock: the 100 MHz GCLK through an MMCM: 1200 MHz VCO / CLK_DIV (20 = 60 MHz, the chip's
 * clock on the Tiny Tapeout demo board).
 *
 * SPDX-License-Identifier: Apache-2.0
 */
`default_nettype none

module tle_zedboard #(
    parameter integer CLK_DIV  = 20,
    parameter         ROM_FILE = "selftest_rom.mem"
) (
    input  wire       GCLK,
    input  wire       BTNC,
    input  wire [7:0] JA,
    output wire [7:0] JB,
    inout  wire [7:0] JC,
    output wire [7:0] LD
);
  // ---------------------------------------------------------------- clock
  wire clk, locked;
`ifdef SYNTHESIS
  wire fb, clk_mmcm;
  MMCME2_BASE #(
      .CLKIN1_PERIOD   (10.0),
      .DIVCLK_DIVIDE   (1),
      .CLKFBOUT_MULT_F (12.0),          // VCO 1200 MHz
      .CLKOUT0_DIVIDE_F(CLK_DIV)
  ) u_mmcm (
      .CLKIN1(GCLK), .CLKFBIN(fb), .CLKFBOUT(fb), .CLKOUT0(clk_mmcm), .LOCKED(locked),
      .RST(1'b0), .PWRDWN(1'b0),
      .CLKFBOUTB(), .CLKOUT0B(), .CLKOUT1(), .CLKOUT1B(), .CLKOUT2(), .CLKOUT2B(),
      .CLKOUT3(), .CLKOUT3B(), .CLKOUT4(), .CLKOUT5(), .CLKOUT6());
  BUFG u_bufg (.I(clk_mmcm), .O(clk));
`else
  assign clk = GCLK;                    // simulation: the testbench supplies the chip clock
  assign locked = 1'b1;
`endif

  // ---------------------------------------------------------------- reset
  // Held for 2^16 cycles after the MMCM locks, and while BTNC is pressed.
  reg [1:0]  btn_s = 2'b11;     // power-up values (FPGA flops start from their init value)
  reg [16:0] por = 17'd0;
  always @(posedge clk or negedge locked) begin
    if (!locked) begin
      btn_s <= 2'b11; por <= 17'd0;
    end else begin
      btn_s <= {btn_s[0], BTNC};
      if (btn_s[1]) por <= 17'd0;
      else if (!por[16]) por <= por + 17'd1;
    end
  end
  wire rst_n = por[16];

  // ---------------------------------------------------------------- the chip
  wire [7:0] uo_out, uio_in, uio_out, uio_oe;
  wire       busy, hb;
  tle_fpga_core #(.HB_DIV(600_000_000 / CLK_DIV / 2), .ROM_FILE(ROM_FILE)) core (
      .clk(clk), .rst_n(rst_n), .ext_ui(JA), .uo_out(uo_out),
      .uio_in(uio_in), .uio_out(uio_out), .uio_oe(uio_oe),
      .selftest_busy(busy), .heartbeat(hb));

  assign JB = uo_out;
  genvar i;
  generate
    for (i = 0; i < 8; i = i + 1) begin : g_uio
      assign JC[i] = uio_oe[i] ? uio_out[i] : 1'bz;
      assign uio_in[i] = JC[i];
    end
  endgenerate
  assign LD = {hb, uo_out[6:0]};
endmodule
