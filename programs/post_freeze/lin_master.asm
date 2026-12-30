; UIO0 LIN transceiver TXD. 19.2 kbaud. FIFO [six-bit ID, 1..3 data].
; Generate P0 in R1 and P1 in R2 by accumulating ID bits modulo two.
PIN_SET 0, 1
TX_POP R0
MOV R3, R0
MOV R1, R0
SHR R0, 1
MOV R2, R0
XOR R1, R0
SHR R0, 1
XOR R1, R0
SHR R0, 1
XOR R2, R0
SHR R0, 1
XOR R1, R0
XOR R2, R0
SHR R0, 1
XOR R2, R0
NOT R2
ANDI R1, 1
ANDI R2, 1
SHL R1, 6
SHL R2, 7
OR R3, R1
OR R3, R2
MOVI R0, 2500&127
MOVI R0, 2500>>7, 1
DL_SET_P R0
DL_SYNC
WAIT_DL
PIN_SET 0, 0
MOVI R1, 13
break:
    WAIT_DL
    DJNZ R1, break
WAIT_DL
PIN_SET 0, 1
MOVI R0, 0x55
CALL serial
MOV R0, R3
CALL serial
payload:
    TX_POP R0
    BR Z, checksum
    ADD R3, R0
    BITT R3, 8
    BR Z, send
    ADDI R3, 1
    SHL R3, 8
    SHR R3, 8
send:
    CALL serial
    JMP payload
checksum:
    MOV R0, R3
    NOT R0
    CALL serial
    WAIT_DL
    HALT
serial:
    WAIT_DL
    PIN_SET 0, 0
    MOVI R1, 8
bit:
    WAIT_DL
    SHOUT_LSB R0, 0
    DJNZ R1, bit
    WAIT_DL
    PIN_SET 0, 1
    RET
