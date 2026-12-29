; One low-speed packet. UIO0 = D+, UIO1 = D-. Start on idle J.
; DMEM[0..9] on success matches usb_ls_tx. Scratch uses [10..11,32..127].
; RX byte = 0 success, 1 format, 2 CRC, 3 stuffing, 4 EOP. IRQ on error.
.equ PERIOD, 32
.equ SCRATCH, 32

MOVI R0, SCRATCH
DM_ADDR R0
MOVI R1, 6
MOVI R2, 0
MOVI R3, 97
listen:
    WAIT_PIN HIGH, 0
    BR TO, listen
    DELAY 1

edge:
    MOVI R0, 18
    DL_SET_P R0
    DL_SYNC                  ; edge + 6 + 18 = next WAIT_DL at +24
    MOVI R0, PERIOD
    DL_SET_P R0
    SHIN_DIFF R0, 0
    BR Z, format_error
    SUBI R1, 0
    MOVI R1, 6
    BR Z, select_wire        ; stuffed transition
    SHL R2, 1
    JMP save
steady:
    SHIN_DIFF R0, 0          ; predicted edge + 11
    BR Z, end_signal
    SUBI R1, 1
    BR NC, stuff_error
    SHL R2, 1
    ORI R2, 1
save:
    DJNZ R3, store
    JMP format_error
store:
    ; Save a rolling history per accepted bit. No extra cost at byte boundaries.
    DM_ST_HI R2, 1

; A 16-clock window on the opposite wire spans expected edge -7..+8.
; A transition re-anchors the next window. No transition free-runs at DP=32.
select_wire:
    BITT R0, 7
    BR NZ, from_k
from_j:
    WAIT_DL
    WAIT_PIN HIGH, 0, 1
    BR TO, steady
    JMP edge
from_k:
    WAIT_DL
    WAIT_PIN HIGH, 1, 1
    BR TO, steady
    JMP edge

end_signal:
    BR C, eop_error
    SUBI R1, 0
    BR Z, stuff_error
    WAIT_DL
    DELAY 17
    SHIN_DIFF R0, 0
    BR NZ, eop_error
    BR C, eop_error
    WAIT_DL
    DELAY 17
    SHIN_DIFF R0, 0
    BR Z, eop_error
    BR C, eop_error

    MOVI R2, 97
    SUB R2, R3
    MOV R3, R2
    ANDI R2, 7
    BR NZ, format_error
    SHR R3, 3
    SUBI R3, 4               ; bytes excluding SYNC, PID and 16 trailer bits
    BR NC, format_error
    CALL read_byte
    MOVI R1, 0x80
    CMP R0, R1
    BR NZ, format_error
    MOVI R2, 1
    CALL read_byte
    MOVI R1, 0
    DM_ADDR R1
    DM_ST_LO R0
    DM_ST_HI R1, 1
    DM_ST_LO R3
    DM_ST_HI R1, 1
    MOVI R1, 0xc3
    CMP R0, R1
    BR Z, body
    MOVI R1, 0x4b
    CMP R0, R1
    BR Z, body
    SUBI R3, 0
    BR NZ, format_error
    MOVI R1, 0xe1
    CMP R0, R1
    BR Z, body
    MOVI R1, 0x69
    CMP R0, R1
    BR Z, body
    MOVI R1, 0x2d
    CMP R0, R1
    BR NZ, format_error

body:
    CRC_RST
    ADDI R3, 2
next_byte:
    ADDI R2, 1
    CALL read_byte
    DM_ADDR R2
    DM_ST_LO R0
    MOVI R1, 0
    DM_ST_HI R1
    MOVI R1, 8
feed:
    CRC_FEED_BIT R0
    SHR R0, 1
    DJNZ R1, feed
    DJNZ R3, next_byte

    ; Feed the received checksum too. Compare reflected, uncomplemented residues.
    DM_ADDR R3
    DM_LD_LO R0, 1
    CRC_RD_LO R1
    BITT R0, 1
    BR NZ, data_crc
    SUBI R1, 6
    BR NZ, crc_error
    MOVI R2, 2
    DM_ADDR R2
    DM_LD_LO R0, 1
    DM_LD_LO R1
    ANDI R1, 7
    SHL R1, 8
    OR R0, R1
    MOVI R2, 1
    DM_ADDR R2
    DM_ST_LO R0
    JMP success
data_crc:
    MOVI R0, 1
    MOVI R0, 0x160, 1        ; 0xb001
    CMP R0, R1
    BR NZ, crc_error
success:
    MOVI R0, 0
    RX_PUSH R0
    HALT

; The eighth rolling sample holds a byte in reverse arrival order.
read_byte:
    MOV R0, R2
    SHL R0, 3
    MOVI R1, SCRATCH | 7
    ADD R0, R1
    DM_ADDR R0
    DM_LD_HI R0
    MOVI R1, 255
    AND R0, R1
    BSWAP R0, 1
    RET

format_error:
    MOVI R0, 1
    JMP reject
crc_error:
    MOVI R0, 2
    JMP reject
stuff_error:
    MOVI R0, 3
    JMP reject
eop_error:
    MOVI R0, 4
reject:
    RX_PUSH R0
    IRQ
    HALT
