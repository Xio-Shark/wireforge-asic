; UIO0 upstream NRZ. Tie open-drain UIO1 and UIO2 to a pulled-up downstream.
; Start 0, header, two payload bytes, CRC-8, stop 1. MSB first, 64 clocks/bit.
; Configure CAP_MASK=7, CRC width 8, poly 0x9b, seed 0xa7, no reflection.
.equ TARGET, 0xd3

PIN_SET 1, 2
MOVI R0, 64
DL_SET_P R0
CAP_CTL 1
WAIT_PIN FALLING, 0, 63
DELAY 28                    ; sync at +30, PIN_GET at +32 on the synchronized stream
DL_SYNC
BR TO, no_frame
MOVI R0, 0
CRC_RST
PIN_SET 1, 0                ; +34 from detection, +36 from the pad
MOVI R3, TARGET

CALL octet
CMP R1, R3
BR NZ, passthrough
CALL octet
TRIG 0                      ; last bit of payload[0] + 39 from detection
JMP tail
passthrough:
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
    DELAY 2
    CAP_CTL 2
    BR NC, invalid
    CRC_RD_LO R1
    SUBI R1, 0
    BR NZ, invalid
    MOVI R0, 0
    RX_PUSH R0
    HALT
no_frame:
    CAP_CTL 2
invalid:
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
    CRC_FEED_BIT R1          ; R1[0] still holds the sample after R0 shifts
    DJNZ R2, relay
    RET
