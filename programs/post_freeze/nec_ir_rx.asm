; Sample in units of half a TICK. Expect 16:8 leader, 1:1 or 1:3 cells.
.equ TICK, 27000
MOVI R0, (TICK>>1)&127
MOVI R0, TICK>>8, 1
DL_SET_P R0
wait:
    WAIT_PIN RISING, 0
    BR TO, wait
    DL_SYNC
    WAIT_DL
    MOVI R1, 16
leader:
    CALL mark
    DJNZ R1, leader
    MOVI R1, 8
gap:
    CALL space
    DJNZ R1, gap
CALL pair
MOV R3, R2
CALL pair
CALL mark
PIN_GET R0, 0
BR NZ, bad
RX_PUSH R3
RX_PUSH R2
HALT
pair:
    CALL octet
    MOV R2, R0
    CALL octet
    XOR R0, R2
    MOVI R1, 255
    CMP R0, R1
    BR NZ, bad
    RET
octet:
    MOVI R0, 0
    MOVI R1, 8
bit:
    CALL mark
    CALL space
    SHIN_LSB R0, 0
    BR C, short
    WAIT_DL
    WAIT_DL
    WAIT_PIN LOW, 0, 1
    BR TO, bad
    WAIT_DL
    WAIT_DL
short:
    DJNZ R1, bit
    NOT R0
    SHL R0, 8
    SHR R0, 8
    RET
mark:
    PIN_GET R0, 0
    BR Z, bad
    JMP advance
space:
    PIN_GET R0, 0
    BR NZ, bad
advance:
    WAIT_DL
    WAIT_DL
    RET
bad:
    IRQ
    HALT
