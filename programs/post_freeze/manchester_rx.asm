; Reacquire phase at every mandatory mid-bit transition. Look for it
; between the quarter and three-quarter points, away from boundary edges.
WAIT_PIN RISING, 0
BR TO, bad
DELAY 12
CALL octet
MOVI R2, 0x55
CMP R0, R2
BR NZ, bad
CALL octet
MOVI R2, 0xd5
CMP R0, R2
BR NZ, bad
CALL octet
RX_PUSH R0
CALL octet
RX_PUSH R0
HALT
octet:
    MOVI R0, 0
    MOVI R1, 8
sample:
    PIN_GET R2, 0
    BR NZ, falling
    WAIT_PIN RISING, 0, 2
    JMP found
falling:
    WAIT_PIN FALLING, 0, 2
found:
    BR TO, bad
    SHIN_MSB R0, 0
    DELAY 37
    DJNZ R1, sample
    RET
bad:
    IRQ
    HALT
