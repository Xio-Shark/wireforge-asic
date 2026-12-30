; UIO0 open drain. 14 x 4000 clocks for DHT22, use START=222 for DHT11.
; DMEM[0..4] low bytes. RX 0 good, 1 timeout/response, 2 bad sum.
.equ START, 14
PIN_SET 0, 0
MOVI R0, START
start_low:
    DELAY 3997
    DJNZ R0, start_low
PIN_SET 0, 2
WAIT_PIN FALLING, 0
BR TO, timeout
DELAY 3100
PIN_GET R0, 0
BR NZ, timeout
WAIT_PIN RISING, 0
BR TO, timeout
DELAY 3100
PIN_GET R0, 0
BR Z, timeout
WAIT_PIN FALLING, 0
BR TO, timeout
MOVI R3, 4
next:
    CALL octet
    ADD R2, R0
    DJNZ R3, next
CALL octet
SUB R2, R0
SHL R2, 8
BR NZ, corrupt
MOVI R0, 0
RX_PUSH R0
HALT
timeout:
    MOVI R0, 1
    JMP fail
corrupt:
    MOVI R0, 2
fail:
    RX_PUSH R0
    IRQ
    HALT
octet:
    MOVI R0, 0
    MOVI R1, 8
sample:
    WAIT_PIN RISING, 0
    BR TO, timeout
    DELAY 2302              ; 48 us between short and long high pulses
    SHIN_MSB R0, 0
    WAIT_PIN LOW, 0
    BR TO, timeout
    DJNZ R1, sample
    DM_ST_LO R0
    DM_ST_HI R1, 1
    RET
