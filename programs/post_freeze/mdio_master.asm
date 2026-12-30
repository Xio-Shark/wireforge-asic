; UIO0 MDC and UIO1 MDIO. FIFO [OP, PHYAD, REGAD], DMEM[0] write value.
; Read result in RX, high byte first. IRQ if PHY leaves TA high.
PIN_SET 0, 0
PIN_SET 1, 1
MOVI R1, 32
preamble:
    CALL pulse
    DJNZ R1, preamble
TX_POP R3
MOV R0, R3
ORI R0, 4
SHL R0, 4
MOVI R1, 4
CALL send
CALL address
CALL address
BITT R3, 1
BR NZ, read
PIN_SET 1, 1
CALL pulse
PIN_SET 1, 0
CALL pulse
DM_LD_LO R2
MOV R0, R2
SHR R0, 8
MOVI R1, 8
CALL send
MOV R0, R2
MOVI R1, 8
CALL send
JMP done
read:
    PIN_SET 1, 2
    CALL pulse
    CALL receive
    BR C, missing
    MOVI R1, 16
input:
    CALL receive
    DJNZ R1, input
    MOV R1, R0
    SHR R1, 8
    RX_PUSH R1
    RX_PUSH R0
done:
    PIN_SET 1, 2
    HALT
missing:
    IRQ
    HALT
address:
    TX_POP R0
    SHL R0, 3
    MOVI R1, 5
send:
    SHOUT_MSB R0, 1
    CALL pulse
    DJNZ R1, send
    RET
pulse:
    DELAY 10
    PIN_SET 0, 1
    DELAY 11
    PIN_SET 0, 0
    RET
receive:
    DELAY 10
    PIN_SET 0, 1
    SHIN_MSB R0, 1
    DELAY 10
    PIN_SET 0, 0
    RET
