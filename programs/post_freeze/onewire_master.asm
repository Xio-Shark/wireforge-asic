; DQ = UIO0 with pull-up. Single-drop Skip ROM + Read Scratchpad.
; CRC-8/MAXIM-DOW (8, 0x31, 0, reflected). DMEM[0..8] low bytes.
; RX status 0 valid, 1 no presence, 2 CRC error.
PIN_SET 0, 0
MOVI R0, 6
reset_low:
    DELAY 3997
    DJNZ R0, reset_low
PIN_SET 0, 2
DELAY 3359
PIN_GET R0, 0
BR NZ, absent
MOVI R0, 6
recover:
    DELAY 3499
    DJNZ R0, recover
PIN_GET R0, 0
BR Z, absent
MOVI R0, 0xcc
CALL write
MOVI R0, 0xbe
CALL write

CRC_RST
MOVI R3, 9
read_byte:
    MOVI R1, 8
read_slot:
    PIN_SET 0, 0
    DELAY 190
    PIN_SET 0, 2
    DELAY 430
    SHIN_LSB R2, 0          ; sample near 13 us
    MOV R0, R2
    SHR R0, 7
    CRC_FEED_BIT R0
    DELAY 2728
    DJNZ R1, read_slot
    DM_ST_LO R2
    DM_ST_HI R1, 1
    DJNZ R3, read_byte
CRC_RD_LO R0
SUBI R0, 0
BR NZ, corrupt
RX_PUSH R0
HALT
absent:
    MOVI R0, 1
    JMP fail
corrupt:
    MOVI R0, 2
fail:
    RX_PUSH R0
    IRQ
    HALT

write:
    MOVI R1, 8
write_slot:
    SHR R0, 1
    PIN_SET 0, 0
    BR C, short
    DELAY 2972
    PIN_SET 0, 2
    DELAY 376
    JMP next
short:
    DELAY 283
    PIN_SET 0, 2
    DELAY 3064
next:
    DJNZ R1, write_slot
    RET
