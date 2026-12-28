# Driving the chip from the RP2350 (MicroPython)

1. On a PC, assemble the programs you need:
   `cd model && python -m tle.asm ../examples/i2c_controller.tla -o i2c.json`
2. Copy `model/tle/hostlib.py` (as `hostlib.py`), `host/micropython/tle_rp2350.py` and the
   `.json` images to the board (for example with `mpremote cp`).
3. With the Tiny Tapeout SDK, select the project and start its clock at 60 MHz.
4. In the REPL:

```python
from tle_rp2350 import SpiPort, demo_i2c_scan
import hostlib
port = SpiPort(sck=22, mosi=24, miso=40, cs_n=23)   # demo board v3: ui_in5, ui_in7, uo_out7, ui_in6
print([hex(a) for a in demo_i2c_scan(port)])
```

`hostlib.py` is the same file the PC tests use against the golden model
(`model/tests/test_hostlib.py`), so every protocol class there (I2c, Jtag, Swd, OneWire,
Ps2Host, SpiTarget, NecTx, UsbLsRx, Can, Uart) works the same on the board. The board port
has not been run on hardware yet: the chip is not back from the fab.
