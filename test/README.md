# Pin-level tests

[cocotb](https://docs.cocotb.org/en/stable/) tests that drive the chip only through its pins, as the demo board does.
They load programs from [`examples/`](../examples) over the SPI host port and check the protocol pins:

| Test | Checks |
|---|---|
| `test_id_register` | all `uio` pads are inputs after reset, and the ID register reads "TLE1" |
| `test_uart_tx` | lane 0 sends four bytes that decode correctly on `uo_out[0]` |
| `test_uart_loopback` | lane 1 receives what lane 0 sends, and the host reads it back |

The cycle-by-cycle comparison with the golden model and the tests of every other protocol are in
[`model/tests`](../model/tests); [`docs/verification.md`](../docs/verification.md) gives the overview.

## Running

```sh
pip install -r requirements.txt      # and Icarus Verilog
make -B                              # RTL
```

The gate-level version runs in the `gl_test` job of the `gds` workflow. To run it locally, copy the netlist of a finished
build to `gate_level_netlist.v`, set `PDK_ROOT`, and run:

```sh
make -B GATES=yes
```

Both write waveforms to `tb.fst`, which GTKWave (`gtkwave tb.fst tb.gtkw`) and Surfer can open.
