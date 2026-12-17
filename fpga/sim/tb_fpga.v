// Simulation of the ZedBoard top level (tle_zedboard) without the MMCM: the clock goes
// straight in. Records the LEDs whenever they change, so model/tests/test_fpga.py can check
// that the self-test loader programmed the chip and the light runs.
`default_nettype none
`timescale 1ns / 1ps
module tb_fpga #(
    parameter ROM_FILE = "selftest_rom.mem",
    parameter integer CYCLES = 200000
);
  reg clk = 1'b0;
  always #5 clk = ~clk;
  reg btnc = 1'b0;
  wire [7:0] jb, ld;
  wire [7:0] jc;
  tle_zedboard #(.ROM_FILE(ROM_FILE)) dut (
      .GCLK(clk), .BTNC(btnc), .JA(8'h40), .JB(jb), .JC(jc), .LD(ld));
  integer k;
  reg [7:0] last = 8'hxx;
  initial begin
    for (k = 0; k < CYCLES; k = k + 1) begin
      @(posedge clk);
      if (ld[6:0] !== last[6:0]) begin
        $display("LED %0d %02x %0d", k, ld[6:0], dut.core.selftest_busy);
        last = ld;
      end
    end
    $display("DONE busy=%0d jb=%02x", dut.core.selftest_busy, jb);
    $finish;
  end
endmodule
