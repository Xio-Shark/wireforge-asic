; IEEE convention. 1 rises at centre, 0 falls. 64 clocks per bit.
PIN_SET 0, 0
MOVI R2, 32
DL_SET_P R2
DL_SYNC
MOVI R0, 0x55
CALL octet
MOVI R0, 0xd5
CALL octet
TX_POP R0
CALL octet
TX_POP R0
CALL octet
WAIT_DL
PIN_SET 0, 0
HALT
octet:
    MOVI R1, 8
    NOT R0
bit:
    WAIT_DL
    SHOUT_MSB R0, 0
    WAIT_DL
    PIN_SET 0, 3
    DJNZ R1, bit
    RET
