; UIO0. Pre-fill FIFO and refill before underrun, GRB order, MSB first.
; 60 clocks per cell. Depleted FIFO ends the strip and latches the LEDs.
PIN_SET 0, 0
MOVI R2, 60
DL_SET_P R2
DL_SYNC
octet:
    TX_POP R0
    BR Z, latch
    MOVI R1, 8
cell:
    BITT R0, 7
    WAIT_DL
    PIN_SET 0, 1
    BR NZ, long
    DELAY 16
    PIN_SET 0, 0
    JMP advance
long:
    DELAY 34
    PIN_SET 0, 0
advance:
    SHL R0, 1
    DJNZ R1, cell
    JMP octet
latch:
    DELAY 2879
    HALT
