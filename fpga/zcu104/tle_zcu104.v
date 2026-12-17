/*
 * ZCU104 (Zynq UltraScale+ XCZU7EV) top level for the Timed-Lane Engine FPGA prototype.
 *
 * The ZCU104 has two Pmod headers (16 pins), so it carries ui_in and uo_out; the eight
 * bidirectional uio pins are not brought out (programs that use them, such as I2C, PS/2 and
 * 1-Wire, need the ZedBoard build).
 *
 *   PMOD0 (J55) nets PMOD0_0..7 = ui_in[0..7]   (host SCK = ui_in[5], CS_n = [6], MOSI = [7])
 *   PMOD1 (J87) nets PMOD1_0..7 = uo_out[0..7]  (host MISO = uo_out[7])
 *   GPIO_LED_0..2 = uo_out[0..2], GPIO_LED_3 = heartbeat (~1 Hz)
 *   CPU_RESET = reset (also reruns the self-test)
 *
 * Clock: the 125 MHz CLK_125 through an MMCM: 1200 MHz VCO / CLK_DIV (20 = 60 MHz).
 *
 * SPDX-License-Identifier: Apache-2.0
 */
`default_nettype none

module tle_zcu104 #(
    parameter integer CLK_DIV  = 20,
    parameter         ROM_FILE = "selftest_rom.mem"
) (
    input  wire       CLK_125_P,
    input  wire       CLK_125_N,
    input  wire       CPU_RESET,
    input  wire [7:0] PMOD0,
    output wire [7:0] PMOD1,
    output wire [3:0] LED
);
  wire clk, locked;
`ifdef SYNTHESIS
  wire clk125, fb, clk_mmcm;
  IBUFDS u_ibuf (.I(CLK_125_P), .IB(CLK_125_N), .O(clk125));
  MMCME4_BASE #(
      .CLKIN1_PERIOD   (8.0),
      .DIVCLK_DIVIDE   (5),             // 25 MHz phase detector
      .CLKFBOUT_MULT_F (48.0),          // VCO 1200 MHz
      .CLKOUT0_DIVIDE_F(CLK_DIV)
  ) u_mmcm (
      .CLKIN1(clk125), .CLKFBIN(fb), .CLKFBOUT(fb), .CLKOUT0(clk_mmcm), .LOCKED(locked),
      .RST(1'b0), .PWRDWN(1'b0),
      .CLKFBOUTB(), .CLKOUT0B(), .CLKOUT1(), .CLKOUT1B(), .CLKOUT2(), .CLKOUT2B(),
      .CLKOUT3(), .CLKOUT3B(), .CLKOUT4(), .CLKOUT5(), .CLKOUT6());
  BUFG u_bufg (.I(clk_mmcm), .O(clk));
`else
  assign clk = CLK_125_P;               // simulation: the testbench supplies the chip clock
  assign locked = 1'b1;
`endif

  reg [1:0]  btn_s = 2'b11;     // power-up values (FPGA flops start from their init value)
  reg [16:0] por = 17'd0;
  always @(posedge clk or negedge locked) begin
    if (!locked) begin
      btn_s <= 2'b11; por <= 17'd0;
    end else begin
      btn_s <= {btn_s[0], CPU_RESET};
      if (btn_s[1]) por <= 17'd0;
      else if (!por[16]) por <= por + 17'd1;
    end
  end
  wire rst_n = por[16];

  wire [7:0] uo_out, uio_out, uio_oe;
  wire       busy, hb;
  tle_fpga_core #(.HB_DIV(600_000_000 / CLK_DIV / 2), .ROM_FILE(ROM_FILE)) core (
      .clk(clk), .rst_n(rst_n), .ext_ui(PMOD0), .uo_out(uo_out),
      .uio_in(8'd0), .uio_out(uio_out), .uio_oe(uio_oe),
      .selftest_busy(busy), .heartbeat(hb));

  assign PMOD1 = uo_out;
  assign LED = {hb, uo_out[2:0]};
  wire _unused = &{uio_out, uio_oe, busy, 1'b0};
endmodule
