; CLK=0 DATA=1, both open drain. Empty FIFO selects receive.
; RX byte on valid input, IRQ on parity, framing, timeout or missing ACK.
PIN_SET 0, 2
PIN_SET 1, 2
MOVI R2, 1
MOVI R1, 8
BR TX_VALID, transmit
CALL fall
PIN_GET R0, 1
BR NZ, fail
read:
    CALL fall
    SHIN_LSB R0, 1
    BR NC, next
    ADDI R2, 1
next:
    DJNZ R1, read
CALL fall
PIN_GET R1, 1
XOR R2, R1
ANDI R2, 1
BR NZ, fail
CALL fall
PIN_GET R1, 1
BR Z, fail
RX_PUSH R0
HALT

transmit:
    TX_POP R0
    PIN_SET 0, 0
    DELAY 2639
    DELAY 2639
    PIN_SET 1, 0
    DELAY 478
    PIN_SET 0, 2
    MOVI R3, 180
ready:
    WAIT_PIN FALLING, 0
    BR TO, retry
send:
    XOR R2, R0
    SHOUT_LSB R0, 1, 0, 1
    CALL fall
    DJNZ R1, send
    SHOUT_LSB R2, 1, 0, 1
    CALL fall
    PIN_SET 1, 2
    CALL fall
    PIN_GET R0, 1
    BR NZ, fail
    WAIT_PIN HIGH, 0
    BR TO, fail
    WAIT_PIN HIGH, 1
    BR TO, fail
    HALT
retry:
    DJNZ R3, ready
fail:
    PIN_SET 1, 2
    IRQ
    HALT
fall:
    WAIT_PIN FALLING, 0
    BR TO, fail
    RET
