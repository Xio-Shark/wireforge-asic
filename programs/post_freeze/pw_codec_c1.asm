; Wire B. Invert every byte, LSB first, 12/28 high, 48-clock period.
PIN_SET 1, 0
MOVI R1, 48
DL_SET_P R1
poll:
    XGET R0
    BR Z, poll
    NOT R0
    MOVI R2, 8
    DL_SYNC
pulse:
    SHR R0, 1
    WAIT_DL
    PIN_SET 1, 1
    BR C, long
    DELAY 9
    PIN_SET 1, 0
    JMP next
long:
    DELAY 24
    PIN_SET 1, 0
next:
    DJNZ R2, pulse
    JMP poll
