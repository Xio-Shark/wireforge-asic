; UIO[3:0] = CS_N, MISO, MOSI, SCLK. One TX byte per selection.
; Alternate levels so a transition during a CS check is still recognized.
.equ MODE, 0
.equ CHANGE, (MODE >> 1) ^ (MODE & 1)
.equ SAMPLE, CHANGE ^ 1
idle:
    BR TX_VALID, ready
    JMP idle
ready:
    BR RX_NOT_FULL, prepare
    JMP idle
prepare:
    TX_POP R0
    MOVI R1, 0
    MOVI R2, 8
    MOVI R3, MODE
    SHL R3, 1                ; PIN_GET on CS only overwrites bit 0
    BITT R3, 1
    BR NZ, select1
select0:
    WAIT_PIN LOW, 3
    BR TO, select0
    SHOUT_MSB R0, 2
    JMP wait_sample
select1:
    WAIT_PIN LOW, 3
    BR TO, select1
wait_change:
    WAIT_PIN CHANGE, 0, 2
    BR TO, check_change
    SHOUT_MSB R0, 2          ; two sync clocks + two instructions, two clocks setup at 4 MHz
wait_sample:
    WAIT_PIN SAMPLE, 0, 2
    BR TO, check_sample
    SHIN_MSB R1, 1
    DJNZ R2, wait_change
    BITT R3, 1
    BR NZ, finish
trailing:
    WAIT_PIN CHANGE, 0, 2
    BR TO, check_trailing
finish:
    PIN_SET 2, 2
    RX_PUSH R1
deselect:
    PIN_GET R3, 3
    BR Z, deselect
    JMP idle

; A stopped clock is legal while selected. Never shift on a timeout.
check_change:
    PIN_GET R3, 3
    BR Z, wait_change
    JMP abort
check_sample:
    PIN_GET R3, 3
    BR Z, wait_sample
    JMP abort
check_trailing:
    PIN_GET R3, 3
    BR Z, trailing
abort:
    PIN_SET 2, 2
    IRQ
    JMP idle
