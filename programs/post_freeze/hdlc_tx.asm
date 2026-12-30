; LSB first, 1 Mbit/s. CRC-16/X-25 reflected, seed ffff, poly 1021.
; Preload 1..4 data octets. Stuff continuously through the complemented FCS.
PIN_SET 0, 1
MOVI R1, 48
DL_SET_P R1
MOVI R2, 5
CRC_RST
DL_SYNC
CALL flag
octet:
    TX_POP R0
    BR Z, fcs
    MOVI R1, 8
    CALL field
    JMP octet
fcs:
    CRC_RD_LO R0
    NOT R0
    MOVI R1, 16
    CALL field
    CALL flag
    WAIT_DL
    PIN_SET 0, 1
    HALT
field:
    CRC_FEED_BIT R0
    WAIT_DL
    SHOUT_LSB R0, 0
    BR NC, reset
    DJNZ R2, next
    WAIT_DL
    PIN_SET 0, 0
reset:
    MOVI R2, 5
next:
    DJNZ R1, field
    RET
flag:
    MOVI R0, 126
    MOVI R1, 8
raw:
    WAIT_DL
    SHOUT_LSB R0, 0
    DJNZ R1, raw
    RET
