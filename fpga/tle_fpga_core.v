/*
 * Board-independent FPGA wrapper for the Timed-Lane Engine (Phase E4).
 *
 * Holds the unchanged chip top level (tt_um_piyushsingh0014_tle) plus two FPGA-only helpers:
 *  - a self-test loader: right after reset it replays fpga/selftest_rom.mem into the chip's
 *    SPI host port (ui_in[7:5]), exactly as an external host would, then hands ui_in back to
 *    the board pins. The ROM loads fpga/selftest.tla, a light running over uo_out[6:0].
 *  - a ~1 Hz heartbeat to show the clock is running.
 * Build with TLE_FLOP_IMEM defined: FPGAs have no use for the chip's latch-array IMEM.
 *
 * SPDX-License-Identifier: Apache-2.0
 */
`default_nettype none

module tle_fpga_core #(
    parameter integer HP        = 8,          // clock cycles per SPI half-period of the loader
    parameter integer ROM_DEPTH = 4096,
    parameter         ROM_FILE  = "selftest_rom.mem",
    parameter integer HB_DIV    = 30000000    // heartbeat toggles every HB_DIV cycles
) (
    input  wire       clk,
    input  wire       rst_n,
    input  wire [7:0] ext_ui,       // board pins for ui_in
    output wire [7:0] uo_out,
    input  wire [7:0] uio_in,
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe,
    output reg        selftest_busy,
    output reg        heartbeat
);
  // ---------------------------------------------------------------- self-test loader
  reg [3:0] rom [0:ROM_DEPTH-1];
  initial $readmemh(ROM_FILE, rom);

  reg [11:0] addr;
  reg [15:0] cnt;
  reg [3:0]  ent;
  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      addr <= 12'd0; cnt <= 16'd0; ent <= 4'b0010; selftest_busy <= 1'b1;
    end else if (selftest_busy) begin
      ent <= rom[addr];
      if (rom[addr][3]) begin
        selftest_busy <= 1'b0;
      end else if (cnt == HP - 1) begin
        cnt <= 16'd0;
        addr <= addr + 12'd1;
      end else begin
        cnt <= cnt + 16'd1;
      end
    end
  end
  // ui_in[5] = SCK, [6] = CS_n, [7] = MOSI
  wire [7:0] ui_in = selftest_busy ? {ent[2], ent[1], ent[0], ext_ui[4:0]} : ext_ui;

  // ---------------------------------------------------------------- the chip
  tt_um_piyushsingh0014_tle chip (
      .ui_in  (ui_in),
      .uo_out (uo_out),
      .uio_in (uio_in),
      .uio_out(uio_out),
      .uio_oe (uio_oe),
      .ena    (1'b1),
      .clk    (clk),
      .rst_n  (rst_n)
  );

  // ---------------------------------------------------------------- heartbeat
  reg [31:0] hb;
  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      hb <= 32'd0; heartbeat <= 1'b0;
    end else if (hb == HB_DIV - 1) begin
      hb <= 32'd0; heartbeat <= ~heartbeat;
    end else begin
      hb <= hb + 32'd1;
    end
  end
endmodule
