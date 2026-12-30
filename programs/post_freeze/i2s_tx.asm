; BCLK=0, WS=1, SD=2. 1 MHz BCLK. DMEM low halves, L,R,L,R...
; WS changes during LSB, one BCLK before the next word's MSB.
.equ WORDS, 4
PIN_SET 0, 0
PIN_SET 1, 1
PIN_SET 2, 0
MOVI R0, 24
DL_SET_P R0
MOVI R2, WORDS
DL_SYNC
WAIT_DL
PIN_SET 1, 0
CALL rise
word:
    DM_LD_LO R3, 1
    MOV R0, R3
    SHR R0, 8
    MOVI R1, 8
    CALL send
    MOV R0, R3
    MOVI R1, 7
    CALL send
    WAIT_DL
    PIN_SET 0, 0
    PIN_SET 1, 3
    SHOUT_MSB R0, 2
    CALL rise
    DJNZ R2, word
WAIT_DL
PIN_SET 0, 0
HALT
send:
    WAIT_DL
    PIN_SET 0, 0
    SHOUT_MSB R0, 2
    CALL rise
    DJNZ R1, send
    RET
rise:
    WAIT_DL
    PIN_SET 0, 1
    RET
