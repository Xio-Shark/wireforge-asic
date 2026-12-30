; UIO0..3 = TCK, TMS, TDI, TDO. Four-bit IR.
; FIFO [ID instruction, user instruction, write low, write high].
; Return ID in RX, previous user DR octets in DMEM.
PIN_SET 0, 0
PIN_SET 1, 1
PIN_SET 2, 0
MOVI R1, 6
reset:
    CALL pulse
    DJNZ R1, reset
CALL low
CALL select
MOVI R3, 4
id:
    MOVI R0, 0
    CALL scan_byte
    RX_PUSH R2
    DJNZ R3, id
CALL update
CALL select
MOVI R3, 2
user:
    TX_POP R0
    CALL scan_byte
    DM_ST_LO R2
    DM_ST_HI R1, 1
    DJNZ R3, user
CALL update
HALT

select:
    CALL high
    CALL high
    CALL low
    CALL low
    TX_POP R0
    MOVI R1, 3
instruction:
    SHOUT_LSB R0, 2
    CALL pulse
    DJNZ R1, instruction
    SHOUT_LSB R0, 2
    CALL high
    CALL update
    CALL high
    CALL low
    CALL low
    RET
update:
    CALL high
    CALL low
    RET
scan_byte:
    MOVI R1, 7
data:
    SHOUT_LSB R0, 2
    DELAY 3
    SHIN_LSB R2, 3
    CALL pulse
    DJNZ R1, data
    SHOUT_LSB R0, 2
    SUBI R3, 1
    BR NZ, more
    PIN_SET 1, 1             ; Exit1 on the final shift edge
more:
    ADDI R3, 1
    SHIN_LSB R2, 3
    CALL pulse
    RET
high:
    PIN_SET 1, 1
    JMP pulse
low:
    PIN_SET 1, 0
pulse:
    DELAY 5
    PIN_SET 0, 1
    DELAY 7
    PIN_SET 0, 0
    RET
