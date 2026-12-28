# Wiring notes

How to connect real parts to each protocol program. The pins below are the ones the programs in
[`examples/`](../examples) use. They can be changed: edit the `.pad` and `.tap` lines of a program and assemble it again.
What the host sends and receives is described in [`protocols.md`](protocols.md).

These notes follow the protocol standards and the simulated tests. None of the circuits has been tried on hardware yet.

## Electrical rules

- **All pins are 3.3 V logic and not 5 V tolerant.** Never connect a 5 V signal or a pull-up to 5 V to a pin.
- Join the grounds of both sides first.
- Treat an output as a logic signal, good for a few milliamps. Drive LEDs, relays and long cables through a transistor or a buffer.
- **After reset the `uo` pins are low and the `uio` pins are inputs.** They stay that way until a program is loaded, and a push-pull output
  stays low until the program first writes it. If low means something on your bus, as it does in UART and CAN, keep the other side disabled until
  the lanes run, or use a `uio` pin with a pull-up.
- Open-drain programs need an external pull-up. The chip only pulls low.
- On the demo board the RP2350 is also connected to every pin. Set its GPIO to an input for each `ui_in` or `uio` pin that an external device drives,
  and check that the board's input switches do not drive it.

## Host port

| Signal | Chip pin | Direction | Demo board v3 GPIO | ZedBoard prototype |
|---|---|---|---|---|
| SCK | `ui_in[5]` | host to chip | 22 | JA8 |
| CS_n | `ui_in[6]` | host to chip | 23 | JA9 |
| MOSI | `ui_in[7]` | host to chip | 24 | JA10 |
| MISO | `uo_out[7]` | chip to host | 40 | JB10 |

On the demo board no wires are needed, because the RP2350 is already connected to these pins. The GPIO numbers are from the
[Tiny Tapeout MicroPython SDK](https://github.com/TinyTapeout/tt-micropython-firmware/blob/main/src/ttboard/pins/gpio_map_dbv3.py);
older boards use other numbers. SPI mode 0, SCK at most 4 MHz for reads at a 60 MHz chip clock.

The other demo board GPIOs, for scripts that drive or read pins themselves: `ui_in[0..7]` are GPIO 17 to 24, `uio[0..7]` are GPIO 25 to 32 and
`uo_out[0..7]` are GPIO 33 to 40.

## Programs

### UART (`uart_tx`, `uart_rx`)

| Chip | Connect to |
|---|---|
| `uo_out[0]` TX | RX of a 3.3 V USB-UART adapter |
| `ui_in[0]` RX | TX of the adapter |

Both programs are set to 3 Mbaud. Change `.tick` for other rates.

### SPI controller (`spi_master`)

| Chip | Connect to |
|---|---|
| `uo_out[1]` SCK, `uo_out[2]` MOSI | SCK and data in of the device |
| `ui_in[1]` MISO | data out of the device |

SCK is 7.5 MHz, so keep the wires short. The program does not drive a chip select. Use a host GPIO for it, for example on `uo_out[3]`:
route pad 3 to the host GPIO (source 5 in PADCFG) and set or clear bit 3 of the HGPIO register at address `0x06`.

### SPI target (`spi_target`)

| Chip | Connect to |
|---|---|
| `ui_in[2]` SCK, `ui_in[3]` CS_n, `ui_in[4]` MOSI | the external controller |
| `uo_out[5]` MISO | the controller's MISO |

SCK up to 3.75 MHz. CS_n must be high when the lane starts, so give it a 10k pull-up. MISO is always driven, so do not
share it with other targets.

### I2C controller (`i2c_controller`)

| Chip | Connect to |
|---|---|
| `uio[0]` SDA, `uio[1]` SCL | the devices, each line with a pull-up to 3.3 V |

Use 2.2k to 4.7k pull-ups at the program's 360 kHz. Many breakout boards already have them. The pins are open drain and the lane waits for targets that stretch the clock.

### CAN (`can_tx`, `can_rx`)

| Chip | Connect to |
|---|---|
| `ui_in[0]` RX | RXD of a 3.3 V CAN transceiver |
| `uo_out[0]` TX (`can_tx`) | TXD of the transceiver |
| `uo_out[1]` TX (`can_rx`, sends the acknowledge) | TXD of the transceiver |

- A transceiver is required, and the bus needs a 120 ohm resistor at each end.
- To use both programs with one transceiver, combine `uo_out[0]` and `uo_out[1]` with an AND gate into TXD, because a low level is dominant.
- Hold the transceiver in standby until the lanes run. The outputs are low after reset, which would block the bus.
- CAN needs at least two nodes. A transmitter alone gets no acknowledge and raises event flag 3.

### USB low speed (`usb_ls_tx`, `usb_ls_rx`)

| Chip | Connect to |
|---|---|
| `uio[0]` | D- |
| `uio[1]` | D+ |

- As the device side: a 1.5k pull-up from D- to 3.3 V.
- As the host side: a 15k pull-down on each line, and 5 V for the device from a separate supply.
- Put a small resistor (22 to 33 ohm) in series with each line and keep the cable short. The pins are ordinary logic outputs, not certified USB transceivers.
- The programs send and receive packets. Addressing, replies and enumeration are up to the host software and are not implemented.

### JTAG and SWD probes (`jtag`, `swd`)

| Program | Chip | Target |
|---|---|---|
| `jtag` | `uo_out[0]`, `uo_out[1]`, `uo_out[2]`, `ui_in[0]` | TCK, TDI, TMS, TDO |
| `swd` | `uo_out[3]`, `uio[2]` | SWCLK, SWDIO |

The target must use 3.3 V I/O. TCK runs at 1 MHz and SWCLK at 2 MHz.

### 1-Wire (`onewire`)

`uio[4]` to the data line, with a 4.7k pull-up to 3.3 V. Power the device from 3.3 V as well. Parasite power is not supported.

### PS/2 (`ps2_rx`, `ps2_host_tx`)

`uio[2]` is CLK and `uio[3]` is DATA. Keyboards and mice use 5 V, so put a bidirectional MOSFET level shifter in both lines, with pull-ups on each side,
to 3.3 V on the chip side and to 5 V on the device side.

### WS2812 LEDs (`ws2812`)

`uo_out[3]` to DIN of the first LED. LEDs supplied with 5 V expect a high level of about 3.5 V, so use a 5 V logic buffer that
accepts 3.3 V inputs, such as a 74AHCT125. Supply the LEDs separately.

### Infrared (`nec_ir_tx`)

`uo_out[6]` drives the base of an NPN transistor through about 1k; the transistor switches the IR LED and its series resistor. The lane makes the 38 kHz carrier itself.

### Joybus (`joybus`)

`uio[0]` to the data line, with a pull-up to 3.3 V of about 1k. The program only sends.

### Manchester (`manchester_tx`)

`uo_out[4]` carries a 10 Mbit/s Manchester stream at logic level. It is not an Ethernet port: that needs a transformer, a line driver and framing.

### DShot600, SENT and Wiegand (`examples/blind/`)

| Program | Chip | Connect to |
|---|---|---|
| `dshot600` | `uo_out[0]` | signal input of the motor controller. Remove the propeller before testing |
| `sent_tx` | `uo_out[4]` | a non-inverting open-drain driver with a pull-up to 5 V; the SENT line is 5 V |
| `wiegand_rx` | `uio[5]` DATA0, `uio[6]` DATA1 | the reader. If its outputs are open collector, use pull-ups to 3.3 V. If it drives 5 V, use a level shifter |

## Running several programs at once

Each program is written for one lane, and three can run together if they use different lanes and pins. The host library merges their
pad routes ([assembler guide](assembler.md#2-running-the-assembler)). Some pairs do not fit as they are. For example, `uart_tx` and `can_tx` both use
lane 0 and `uo_out[0]`. To move a program, change the lane number in `.lane` and the pads in `.pad` and `.tap`.
