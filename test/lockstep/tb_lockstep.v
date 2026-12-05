// Replays a per-cycle pad stimulus into the RTL and records the pad outputs every cycle,
// for cycle-by-cycle comparison with the golden model (model/tests/test_lockstep.py).
`default_nettype none
`timescale 1ns / 1ps
module tb_lockstep;
  reg clk = 1'b0;
  reg rst_n = 1'b0;
  reg [7:0] ui_in = 8'd0, uio_in = 8'd0;
  wire [7:0] uo_out, uio_out, uio_oe;
  always #5 clk = ~clk;

  tt_um_piyushsingh0014_tle dut (
      .ui_in(ui_in), .uo_out(uo_out), .uio_in(uio_in), .uio_out(uio_out), .uio_oe(uio_oe),
      .ena(1'b1), .clk(clk), .rst_n(rst_n));

  reg [15:0] stim [0:1999999];
  integer n, k, fo;
  reg [1023:0] stim_file, out_file;
  initial begin
    if (!$value$plusargs("STIM=%s", stim_file)) $fatal(1, "no +STIM");
    if (!$value$plusargs("OUT=%s", out_file)) $fatal(1, "no +OUT");
    if (!$value$plusargs("N=%d", n)) $fatal(1, "no +N");
    $readmemh(stim_file, stim, 0, n - 1);
    fo = $fopen(out_file, "w");
    repeat (3) @(posedge clk);
    #1 rst_n = 1'b1;
    repeat (2) @(posedge clk);      // internal reset releases 2 clocks later (synchroniser)
    #1;
    for (k = 0; k < n; k = k + 1) begin
      ui_in  = stim[k][7:0];
      uio_in = stim[k][15:8];
      #1;
      $fwrite(fo, "%02x%02x%02x\n", uo_out, uio_out, uio_oe);
      @(posedge clk);
      #1;
    end
    $fclose(fo);
    $finish;
  end
endmodule
