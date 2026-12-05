// Map Yosys generic latches onto IHP CMOS5L latch cells (Yosys 0.33 dfflibmap maps flops only).
module \$_DLATCH_P_ (input E, input D, output Q);
  sg13cmos5l_dlhq_1 _TECHMAP_REPLACE_ (.D(D), .GATE(E), .Q(Q));
endmodule
module \$_DLATCH_N_ (input E, input D, output Q);
  wire en;
  sg13cmos5l_inv_1 inv (.A(E), .Y(en));
  sg13cmos5l_dlhq_1 _TECHMAP_REPLACE_ (.D(D), .GATE(en), .Q(Q));
endmodule
