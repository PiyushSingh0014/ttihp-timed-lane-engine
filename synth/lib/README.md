Liberty files used by `synth/area.py` (not committed, 3.3 MB). Copy them from the IHP Open PDK
(https://github.com/IHP-GmbH/IHP-Open-PDK, tested at commit e73adb40):

    ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/lib/sg13cmos5l_stdcell_typ_1p20V_25C.lib
    ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/lib/sg13cmos5l_stdcell_slow_1p08V_125C.lib

`area.py` also needs PicoRV32 (https://github.com/YosysHQ/picorv32) for the RV32E estimate;
set `PICORV32=/path/to/picorv32.v`.
