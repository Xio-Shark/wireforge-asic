; 2 MHz Mode 0. UIO2 SCLK, 3 MOSI, 4 MISO, 5 CS_N.
; One 16-bit full-duplex transfer per XGET, MSB first, continuous clock.
.equ HALF, 12
PIN_SET 5, 1
PIN_SET 2, 0
PIN_SET 3, 0
MOVI R2, HALF
DL_SET_P R2
idle:
    XGET R0
    BR Z, idle
    MOV R3, R0
    BSWAP R0
    MOVI R1, 0
    MOVI R2, 8
    PIN_SET 5, 0
    DL_SYNC
    CALL octet
    MOV R0, R3
    MOVI R2, 8
    CALL octet
    WAIT_DL
    PIN_SET 5, 1
reply:
    XPUT R1
    BR C, reply
    JMP idle

octet:
    SHOUT_MSB R0, 3
    WAIT_DL
    PIN_SET 2, 1
    SHIN_MSB R1, 4
    WAIT_DL
    PIN_SET 2, 0
    DJNZ R2, octet
    RET
