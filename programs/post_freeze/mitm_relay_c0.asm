; Two consecutive framed records per arm. No host work between records.
; UIO0 input, UIO1 open drain. Configure CAP_MASK=7 and CRC8 9b/a7.
; PERIOD=64 gives a 32-clock sample phase and 37-clock pad-to-pad relay.
.equ TARGET, 0xd3
.equ PERIOD, 64
.equ PHASE_DELAY, 28

PIN_SET 1, 2
MOVI R0, PERIOD
DL_SET_P R0
CAP_CTL 1
CALL record
CALL record
CAP_CTL 2
HALT

record:
    WAIT_PIN FALLING, 0, 63
    DELAY PHASE_DELAY
    DL_SYNC
    BR TO, invalid
    MOVI R0, 0
    CRC_RST
    PIN_SET 1, 0
    MOVI R3, TARGET
    CALL octet
    CMP R1, R3
    BR NZ, pass
    CALL octet
    TRIG 0
    JMP tail
pass:
    CALL octet
tail:
    CALL octet
    CALL octet
    WAIT_DL
    NOP
    PIN_GET R0, 0
    NOP
    SHOUT_LSB R0, 1, 0, 1
    WAIT_DL
    PIN_SET 1, 2
    BR NC, invalid
    CRC_RD_LO R1
    SUBI R1, 0
    BR NZ, invalid
    RX_PUSH R1
    RET
invalid:
    CAP_CTL 2
    MOVI R0, 1
    RX_PUSH R0
    IRQ
    HALT

octet:
    MOVI R1, 0
    MOVI R2, 8
relay:
    WAIT_DL
    SHL R1, 1
    PIN_GET R0, 0
    OR R1, R0
    SHOUT_LSB R0, 1, 0, 1
    CRC_FEED_BIT R1
    DJNZ R2, relay
    RET
