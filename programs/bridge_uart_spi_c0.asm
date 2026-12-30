; UIO0 RX, UIO1 TX. Two 8N1 bytes in, two out, high byte of XPUT first.
.equ PERIOD, 48
PIN_SET 1, 1
idle:
    WAIT_PIN HIGH, 0
    BR TO, idle
listen:
    WAIT_PIN LOW, 0
    BR TO, listen            ; stay armed even if start arrives during refill
    CALL receive
    BR Z, framing
    MOV R3, R0
    SHL R3, 8
    WAIT_PIN LOW, 0, 63
    BR TO, framing
    CALL receive
    BR Z, framing
    OR R3, R0
request:
    XPUT R3
    BR C, request
response:
    XGET R0
    BR Z, response
    MOV R3, R0
    SHR R0, 8
    CALL transmit
    WAIT_DL
    MOV R0, R3
    CALL transmit
    JMP idle                 ; re-arm RX during the final stop bit
framing:
    IRQ
    JMP idle

; DL_SYNC executes six clocks after start detection. Return Z on error.
receive:
    MOVI R2, 18
    DL_SET_P R2
    DL_SYNC
    MOVI R2, PERIOD
    DL_SET_P R2
    WAIT_DL
    PIN_GET R1, 0
    BR NZ, false_start
    MOVI R0, 0
    MOVI R2, 8
rx_bit:
    WAIT_DL
    SHIN_LSB R0, 0
    DJNZ R2, rx_bit
    WAIT_DL
    PIN_GET R1, 0
    RET
false_start:
    ANDI R1, 0
    RET

transmit:
    MOVI R2, 8
    DL_SYNC
    PIN_SET 1, 0
tx_bit:
    WAIT_DL
    SHOUT_LSB R0, 1
    DJNZ R2, tx_bit
    WAIT_DL
    PIN_SET 1, 1
    RET
