; 48 clocks per bit. Keep the pre-octet residue in R2 so the flag
; candidate can be fed speculatively. Store complete bytes including FCS.
; RX 0 good, 1 bad FCS, 2 abort, 3 bad flag or unaligned frame.
MOVI R1, 48
DL_SET_P R1
CRC_RST
WAIT_PIN FALLING, 0
BR TO, format
DELAY 20
DL_SYNC
SHIN_LSB R0, 0
MOVI R1, 7
opening:
    WAIT_DL
    SHIN_LSB R0, 0
    DJNZ R1, opening
MOVI R1, 126
CMP R0, R1
BR NZ, format
MOVI R1, 5
octet:
    CRC_RD_LO R2
    MOVI R0, 0
    MOVI R3, 8
bit:
    WAIT_DL
    SHIN_LSB R0, 0
    BR NC, zero
    CRC_FEED_BIT #1
    DJNZ R1, next
    WAIT_DL
    PIN_GET R1, 0
    BR NZ, six
    MOVI R1, 5
    JMP next
zero:
    CRC_FEED_BIT #0
    MOVI R1, 5
next:
    DJNZ R3, bit
    DM_ST_LO R0
    DM_ST_HI R3, 1
    JMP octet
six:
    WAIT_DL
    PIN_GET R1, 0
    BR NZ, abort
    SUBI R3, 3              ; 0 and five ones already shifted
    BR NZ, format
    MOVI R1, 0xf8
    CMP R0, R1
    BR NZ, format
    MOVI R1, 0xf0b8&127
    MOVI R1, 0xf0b8>>7, 1
    CMP R1, R2
    BR NZ, corrupt
    MOVI R0, 0
    RX_PUSH R0
    HALT
abort:
    MOVI R0, 2
    JMP fail
format:
    MOVI R0, 3
    JMP fail
corrupt:
    MOVI R0, 1
fail:
    RX_PUSH R0
    IRQ
    HALT
