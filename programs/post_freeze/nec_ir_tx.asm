; Active-high demodulated envelope, TICK=562.5 us. FIFO address, command.
.equ TICK, 27000
PIN_SET 0, 0
MOVI R2, TICK&127
MOVI R2, TICK>>7, 1
DL_SET_P R2
DL_SYNC
WAIT_DL
PIN_SET 0, 1
MOVI R1, 15
leader:
    WAIT_DL
    DJNZ R1, leader
WAIT_DL
PIN_SET 0, 0
MOVI R1, 7
space:
    WAIT_DL
    DJNZ R1, space
CALL pair
CALL pair
WAIT_DL
PIN_SET 0, 1
WAIT_DL
PIN_SET 0, 0
HALT
pair:
    TX_POP R0
    MOV R3, R0
    CALL octet
    MOV R0, R3
    NOT R0
octet:
    MOVI R1, 8
bit:
    WAIT_DL
    PIN_SET 0, 1
    SHR R0, 1
    WAIT_DL
    PIN_SET 0, 0
    BR NC, short
    WAIT_DL
    WAIT_DL
short:
    DJNZ R1, bit
    RET
