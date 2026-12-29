; UIO0 = SDA, UIO1 = SCL. External pull-ups. One combined register read.
; Preload TX with address << 1, register, read count (1..4).
.equ SDA, 0
.equ SCL, 1
.equ HOLD, 236
PIN_SET SDA, 2
PIN_SET SCL, 2
WAIT_PIN HIGH, SCL, 0
BR TO, timeout
WAIT_PIN HIGH, SDA, 0
BR TO, timeout
DELAY HOLD
PIN_SET SDA, 0
DELAY HOLD
PIN_SET SCL, 0
TX_POP R2
MOV R0, R2
CALL write
BR NZ, nack
TX_POP R0
CALL write
BR NZ, nack

; Repeated START with both wires released before SDA falls.
PIN_SET SDA, 2
CALL high
PIN_SET SDA, 0
DELAY HOLD
PIN_SET SCL, 0
MOV R0, R2
ORI R0, 1
CALL write
BR NZ, nack
TX_POP R2
read:
    MOVI R0, 0
    MOVI R1, 8
    PIN_SET SDA, 2
read_bit:
    SHL R0, 1
    CALL high
    PIN_GET R0, SDA
    PIN_SET SCL, 0
    DJNZ R1, read_bit
    RX_PUSH R0
    DJNZ R2, ack
    PIN_SET SDA, 2
    CALL high
    PIN_SET SCL, 0
    CALL stop
    HALT
ack:
    PIN_SET SDA, 0
    CALL high
    PIN_SET SCL, 0
    JMP read
nack:
    CALL stop
    IRQ
    HALT
write:
    MOVI R1, 8
write_bit:
    BITT R0, 7
    BR NZ, one
    PIN_SET SDA, 0
    JMP clock
one:
    PIN_SET SDA, 2
clock:
    CALL high
    PIN_SET SCL, 0
    SHL R0, 1
    DJNZ R1, write_bit
    PIN_SET SDA, 2
    CALL high
    PIN_GET R3, SDA
    PIN_SET SCL, 0
    RET
high:
    DELAY HOLD
    PIN_SET SCL, 2
    WAIT_PIN HIGH, SCL, 0
    BR TO, timeout
    DELAY HOLD
    RET
stop:
    PIN_SET SDA, 0
    CALL high
    PIN_SET SDA, 2
    RET
timeout:
    PIN_SET SDA, 2
    PIN_SET SCL, 2
    IRQ
    HALT
