; 16-bit I2S. Lock to left WS lead bit, store L,R pairs at DMEM[16...].
.equ WORDS, 4
MOVI R0, 16
DM_ADDR R0
MOVI R3, WORDS
MOVI R2, 0
WAIT_PIN FALLING, 1
BR TO, bad
CALL clock
word:
    MOVI R1, 15
data:
    CALL clock
    SHIN_MSB R0, 2
    PIN_GET R2, 1
    XOR R2, R3
    BITT R2, 0
    BR NZ, bad
    DJNZ R1, data
    CALL clock
    SHIN_MSB R0, 2
    PIN_GET R2, 1
    XOR R2, R3
    BITT R2, 0
    BR Z, bad
    DM_ST_LO R0
    DM_ST_HI R1, 1
    DJNZ R3, word
    HALT
clock:
    WAIT_PIN RISING, 0
    BR TO, bad
    RET
bad:
    IRQ
    HALT
