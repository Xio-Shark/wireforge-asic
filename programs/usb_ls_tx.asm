; One low-speed packet. UIO0 = D+, UIO1 = D-. Idle J has D+ low.
; DMEM[0] = PID, [1] = ADDR | ENDP << 7 or byte count, [2..9] = data.
; Set the shared reflected CRC CSRs for the packet class before RUN.
.equ PERIOD, 32

MOVI R0, PERIOD
DL_SET_P R0
MOVI R1, 0
MOVI R2, 6
DM_ADDR R1
DM_LD_LO R0, 1
MOVI R3, 0xc3
CMP R0, R3
BR Z, data
MOVI R3, 0x4b
CMP R0, R3
BR Z, data
MOVI R3, 0xe1
CMP R0, R3
BR Z, token
MOVI R3, 0x69
CMP R0, R3
BR Z, token
MOVI R3, 0x2d
CMP R0, R3
BR NZ, invalid

token:
    DM_LD_LO R3, 1
    SHR R3, 11
    BR NZ, invalid
    CALL header
    DM_LD_LO R0, 1
    MOVI R3, 11
token_bits:
    CALL feed
    DJNZ R3, token_bits
    MOVI R3, 5
    JMP checksum

data:
    DM_LD_LO R3, 1
    SUBI R3, 9
    BR C, invalid
    CALL header
    DM_LD_LO R3, 1
    SUBI R3, 0
    BR Z, data_crc
octet:
    DM_LD_LO R0, 1
    CALL feed
    CALL feed
    CALL feed
    CALL feed
    CALL feed
    CALL feed
    CALL feed
    CALL feed
    DJNZ R3, octet
data_crc:
    MOVI R3, 16
checksum:
    CRC_RD_LO R0
    NOT R0
crc_bits:
    CALL emit
    DJNZ R3, crc_bits
    WAIT_DL
    SHOUT_DIFF R1, 0, 0, 1
    WAIT_DL
    MOVI R1, 0
    WAIT_DL
    SHOUT_DIFF R1, 0
    WAIT_DL
    SHOUT_DIFF R1, 0, 1, 1
    HALT
invalid:
    IRQ
    HALT

header:
    MOVI R3, 1
    DM_ADDR R3
    SHL R0, 8
    MOVI R3, 0x80
    OR R0, R3
    MOVI R3, 16
    CRC_RST
    DL_SYNC
prefix:
    CALL emit
    DJNZ R3, prefix
    RET

; R1 holds D+ in bit 0. SHOUT_DIFF shifts it out into C.
; R2 counts down across field boundaries, including the final SYNC one.
feed:
    CRC_FEED_BIT R0
emit:
    SHR R0, 1
    BR NC, transition
    WAIT_DL
    SHOUT_DIFF R1, 0
    BR NC, count_one
    MOVI R1, 1
count_one:
    DJNZ R2, sent
    ; A stuffed zero consumes a wire slot but no source or CRC bit.
transition:
    NOT R1
    WAIT_DL
    SHOUT_DIFF R1, 0
    MOVI R1, 0
    BR NC, reset_run
    MOVI R1, 1
reset_run:
    MOVI R2, 6
sent:
    RET
