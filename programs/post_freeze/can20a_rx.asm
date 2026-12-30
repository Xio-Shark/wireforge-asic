; UIO0 pulled up. Standard data frames only, aligned sampling at 500 kbit/s.
; DMEM low halves = ID, DLC, data bytes. RX 0 valid, 1 CRC, 2 stuffing, 3 format.
PIN_SET 0, 2
MOVI R1, 96
DL_SET_P R1
CRC_RST
MOVI R2, 4
MOVI R3, 0
WAIT_PIN FALLING, 0
BR TO, format
DELAY 44
DL_SYNC
PIN_GET R0, 0
BR NZ, format
CRC_FEED_BIT R0
MOVI R1, 14
CALL field
MOV R1, R0
ANDI R1, 7
BR NZ, format
SHR R0, 3
DM_ST_LO R0
DM_ST_HI R1, 1
MOVI R0, 0
MOVI R1, 4
CALL field
DM_ST_LO R0
DM_ST_HI R1, 1
MOVI R1, 9
CMP R0, R1
BR C, format
MOV R1, R0
SHL R1, 3
BR Z, checksum
octet:
    MOVI R0, 0
payload:
    CALL receive
    SUBI R1, 1
    BITT R1, 0
    BR NZ, payload
    BITT R1, 1
    BR NZ, payload
    BITT R1, 2
    BR NZ, payload
    DM_ST_LO R0
    DM_ST_HI R1, 1
    SUBI R1, 0
    BR NZ, octet
checksum:
    MOVI R1, 15
    CALL field
    CRC_RD_LO R0
    SUBI R0, 0
    BR NZ, corrupt
    WAIT_DL
    PIN_GET R0, 0
    BR Z, format
    DELAY 42
    PIN_SET 0, 0
    WAIT_DL                  ; ACK centre
    DELAY 44
    PIN_SET 0, 2
    MOVI R1, 8
eof:
    WAIT_DL
    PIN_GET R0, 0
    BR Z, format
    DJNZ R1, eof
    MOVI R0, 0
    RX_PUSH R0
    HALT
format:
    MOVI R0, 3
    JMP fail
corrupt:
    MOVI R0, 1
    JMP fail
stuff:
    MOVI R0, 2
fail:
    RX_PUSH R0
    IRQ
    HALT
field:
    CALL receive
    DJNZ R1, field
    RET
receive:
    WAIT_DL
    SHIN_MSB R0, 0
    CRC_FEED_BIT R0
    BR C, high
    SUBI R3, 0
    BR NZ, change
    DJNZ R2, return
    WAIT_DL
    PIN_GET R3, 0
    BR Z, stuff
    MOVI R2, 4
    RET
high:
    SUBI R3, 0
    BR Z, change
    DJNZ R2, return
    WAIT_DL
    PIN_GET R3, 0
    BR NZ, stuff
    MOVI R2, 4
    RET
change:
    MOV R3, R0
    ANDI R3, 1
    MOVI R2, 4
return:
    RET
