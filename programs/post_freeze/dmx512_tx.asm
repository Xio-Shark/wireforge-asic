; UIO0 drives an external RS-485 transceiver. 100 us break, 16 us MAB.
; Start code 0 then one 8N2 slot per FIFO byte. 192 ticks per bit.
PIN_SET 0, 1
MOVI R1, 192
DL_SET_P R1
DELAY 399
DL_SYNC
WAIT_DL
PIN_SET 0, 0
MOVI R1, 24
break:
    WAIT_DL
    DJNZ R1, break
WAIT_DL
PIN_SET 0, 1
WAIT_DL
WAIT_DL
WAIT_DL
MOVI R0, 0
slot:
    WAIT_DL
    PIN_SET 0, 0
    MOVI R1, 8
bit:
    WAIT_DL
    SHOUT_LSB R0, 0
    DJNZ R1, bit
    WAIT_DL
    PIN_SET 0, 1
    WAIT_DL
    TX_POP R0
    BR NZ, slot
WAIT_DL
HALT
