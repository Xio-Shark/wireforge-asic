; UIO0 SWCLK, UIO1 SWDIO pulled up. TX nibble AP | RnW<<1 | A[3:2]<<2.
; DMEM[0..3] low bytes, least significant first. RX ACK | parity_error<<3.
; Single transfer, turnaround=1, no data phase on WAIT/FAULT.
PIN_SET 0, 0
TX_POP R0
MOV R3, R0
MOV R1, R0
MOVI R2, 3
parity:
    SHR R1, 1
    XOR R0, R1
    DJNZ R2, parity
ANDI R0, 1
ORI R0, 4
SHL R0, 4
OR R0, R3
SHL R0, 1
ORI R0, 1
MOVI R1, 8
request:
    SHOUT_LSB R0, 1, 0, 1
    CALL clock
    DJNZ R1, request
PIN_SET 1, 2
CALL clock
MOVI R1, 3
ack:
    CALL receive
    DJNZ R1, ack
SHR R0, 5
MOV R2, R0
SUBI R2, 1
BR NZ, reject
BITT R3, 1
MOVI R3, 4
BR Z, write
read_byte:
    MOVI R0, 0
    MOVI R1, 8
read_bit:
    CALL receive
    BR NC, skip
    ADDI R2, 1
skip:
    DJNZ R1, read_bit
    DM_ST_LO R0
    DM_ST_HI R1, 1
    DJNZ R3, read_byte
CALL receive
SHR R0, 7
XOR R0, R2
ANDI R0, 1
BR NZ, bad
CALL clock
JMP success
write:
    CALL clock
write_byte:
    DM_LD_LO R0, 1
    MOVI R1, 8
write_bit:
    XOR R2, R0
    SHOUT_LSB R0, 1, 0, 1
    CALL clock
    DJNZ R1, write_bit
    DJNZ R3, write_byte
SHOUT_LSB R2, 1, 0, 1
CALL clock
success:
    MOVI R0, 1
    JMP finish
bad:
    MOVI R0, 9
reject:
    CALL clock
    IRQ
finish:
    PIN_SET 1, 0
    CALL clock
    RX_PUSH R0
    HALT
clock:
    DELAY 7
    PIN_SET 0, 1
    DELAY 9
    PIN_SET 0, 0
    RET
receive:
    DELAY 7
    PIN_SET 0, 1
    SHIN_LSB R0, 1
    DELAY 8
    PIN_SET 0, 0
    RET
