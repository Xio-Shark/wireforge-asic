; UIO0 wired AND. 500 kbit/s. DMEM low halves = ID, DLC, bytes (0..8).
; R3 last level, R2 remaining run, R0 left-aligned bits, R1 length.
; CRC-15/CAN normal polynomial 4599, seed 0. RX 1 means missing ACK.
PIN_SET 0, 2
MOVI R0, 96
DL_SET_P R0
MOVI R2, 5
CRC_RST
DM_LD_LO R0, 1
SHL R0, 4                   ; SOF | ID | RTR IDE r0 | unused
MOVI R1, 15
DL_SYNC
CALL field
DM_LD_LO R0
SHL R0, 12
MOVI R1, 4
CALL field
DM_LD_LO R1, 1
SHL R1, 3
BR Z, checksum
octet:
    DM_LD_LO R0, 1
    SHL R0, 8
payload:
    CALL send
    SUBI R1, 1
    BR Z, checksum
    BITT R1, 0
    BR NZ, payload
    BITT R1, 1
    BR NZ, payload
    BITT R1, 2
    BR NZ, payload
    JMP octet
checksum:
    CRC_RD_LO R0
    SHL R0, 1
    MOVI R1, 15
    CALL field
    WAIT_DL
    PIN_SET 0, 2             ; CRC delimiter
    WAIT_DL
    DELAY 48
    PIN_GET R0, 0
    MOVI R1, 9               ; finish ACK, ACK delimiter and 7 EOF
finish:
    WAIT_DL
    DJNZ R1, finish
    ANDI R0, 1
    RX_PUSH R0
    BR Z, done
    IRQ
done:
    HALT

field:
    CALL send
    DJNZ R1, field
    RET
send:
    SHL R0, 1
    BR C, high
    SUBI R3, 0
    BR Z, low_bit
    MOVI R2, 5
    MOVI R3, 0
low_bit:
    CRC_FEED_BIT #0
    WAIT_DL
    PIN_SET 0, 0
    DJNZ R2, return
    MOVI R2, 4
    MOVI R3, 1
    WAIT_DL
    PIN_SET 0, 2
    RET
high:
    SUBI R3, 0
    BR NZ, high_bit
    MOVI R2, 5
    MOVI R3, 1
high_bit:
    CRC_FEED_BIT #1
    WAIT_DL
    PIN_SET 0, 2
    DJNZ R2, return
    MOVI R2, 4
    MOVI R3, 0
    WAIT_DL
    PIN_SET 0, 0
return:
    RET
