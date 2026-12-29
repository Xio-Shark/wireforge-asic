; UIO[3:0] = CS_N, MISO, MOSI, SCLK. Preload TX before selecting.
; SAMPLE is RISING for modes 0/3 and FALLING for 1/2.
.equ MODE, 0
.equ SAMPLE, 2 | ((MODE >> 1) ^ (MODE & 1))
.equ CHANGE, SAMPLE ^ 1
idle:
    BR TX_VALID, ready
    JMP idle
ready:
    BR RX_NOT_FULL, prepare
    JMP idle
prepare:
    TX_POP R0
    BSWAP R0, 1
    SHL R0, 2
    MOVI R1, 0
    MOVI R2, 8
    MOVI R3, MODE
    BITT R3, 0
    BR NZ, phase1
    PIN_MASK_OUT R0, 4
select0:
    PIN_GET R3, 3
    BR NZ, select0
    MOVI R3, 4
    PIN_MASK_OE R3, 4
bit0:
    PIN_MASK_OUT R0, 4
    WAIT_PIN SAMPLE, 0, 0
    BR TO, abort
    SHL R1, 1
    PIN_GET R1, 1
    SHR R0, 1
    WAIT_PIN CHANGE, 0, 0
    BR TO, abort
    DJNZ R2, bit0
    JMP finish
phase1:
    PIN_GET R3, 3
    BR NZ, phase1
    PIN_SET 2, 0
bit1:
    WAIT_PIN CHANGE, 0, 0
    BR TO, abort
    PIN_MASK_OUT R0, 4
    SHR R0, 1
    SHL R1, 1
    WAIT_PIN SAMPLE, 0, 0
    BR TO, abort
    PIN_GET R1, 1
    DJNZ R2, bit1
finish:
    RX_PUSH R1
    PIN_SET 2, 2
deselect:
    PIN_GET R3, 3
    BR Z, deselect
    JMP idle
abort:
    PIN_SET 2, 2
    IRQ
    HALT
