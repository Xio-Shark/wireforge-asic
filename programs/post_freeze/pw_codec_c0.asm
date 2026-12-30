; Wire A high for 16 or 40 ticks in a 72-clock cell, MSB first.
; R2 = elapsed modulo 65536. Compare with 28 clocks.
octet:
    MOVI R0, 0
    MOVI R3, 8
pulse:
    WAIT_PIN RISING, 0
    BR TO, fail
    TIM_RD R1
    WAIT_PIN FALLING, 0
    BR TO, fail
    TIM_RD R2
    SUB R2, R1
    SUBI R2, 14
    SUBI R2, 14
    SHL R0, 1
    ; SHL changes C, so re-establish the unsigned threshold with bit 15.
    BITT R2, 15
    BR NZ, short
    ORI R0, 1
short:
    DJNZ R3, pulse
    XPUT R0
    BR NC, octet
fail:
    IRQ
    HALT
