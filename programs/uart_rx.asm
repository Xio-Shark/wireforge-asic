; UIO0, 8N1. Resynchronize on each start bit. IRQ on framing error.
.equ PERIOD, 48
MOVI R2, PERIOD
idle:
    PIN_GET R0, 0
    BR Z, idle
    MOV R0, R2
    SHR R0, 1
    DL_SET_P R0
listen:
    WAIT_PIN LOW, 0, 0
    DL_SYNC
    PIN_GET R0, 0
    BR NZ, listen
    DL_SET_P R2
    WAIT_DL
    PIN_GET R0, 0
    BR NZ, idle
    MOVI R1, 8
    MOVI R0, 0
data:
    MOVI R3, 0
    WAIT_DL
    PIN_GET R3, 0
    SHR R0, 1
    SHL R3, 7
    OR R0, R3
    DJNZ R1, data
    WAIT_DL
    PIN_GET R3, 0
    BR Z, error
    BR RX_NOT_FULL, store
error:
    IRQ
    JMP idle
store:
    RX_PUSH R0
    JMP idle
