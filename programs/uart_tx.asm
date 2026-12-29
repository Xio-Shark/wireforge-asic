; UIO0, 8N1. PERIOD = 48 (1 Mbaud) or 417 (115200 baud).
.equ PERIOD, 48
MOVI R2, PERIOD
DL_SET_P R2
PIN_SET 0, 1
idle:
    BR TX_VALID, start
    JMP idle
start:
    TX_POP R0
    MOVI R1, 8
    DL_SYNC
    PIN_SET 0, 0
data:
    WAIT_DL
    PIN_MASK_OUT R0, 1
    SHR R0, 1
    DJNZ R1, data
    WAIT_DL
    PIN_SET 0, 1
    WAIT_DL
    JMP idle
