; UIO[3:0] = CS_N, MISO, MOSI, SCLK. One full-duplex byte per CS.
.equ MODE, 0
.equ HALF, 12
MOVI R3, HALF
DL_SET_P R3
PIN_SET 3, 1
PIN_SET 1, 0
MOVI R3, MODE
BITT R3, 1
BR NZ, high
PIN_SET 0, 0
JMP idle
high:
    PIN_SET 0, 1
idle:
    BR TX_VALID, ready
    JMP idle
ready:
    BR RX_NOT_FULL, begin
    JMP idle
begin:
    TX_POP R0
    BSWAP R0, 1
    SHL R0, 1
    MOVI R1, 0
    MOVI R2, 8
    MOVI R3, MODE
    BITT R3, 0
    BR NZ, phase1
    PIN_SET 3, 0
    DL_SYNC
bit0:
    PIN_MASK_OUT R0, 2
    WAIT_DL
    PIN_SET 0, 3
    SHL R1, 1
    PIN_GET R1, 2
    SHR R0, 1
    WAIT_DL
    PIN_SET 0, 3
    DJNZ R2, bit0
    JMP finish
phase1:
    PIN_SET 3, 0
    DL_SYNC
bit1:
    WAIT_DL
    PIN_SET 0, 3
    PIN_MASK_OUT R0, 2
    SHR R0, 1
    WAIT_DL
    PIN_SET 0, 3
    SHL R1, 1                ; sample MISO two clocks after the edge, as in phase 0
    PIN_GET R1, 2
    DJNZ R2, bit1
finish:
    WAIT_DL
    PIN_SET 3, 1
    RX_PUSH R1
    JMP idle
