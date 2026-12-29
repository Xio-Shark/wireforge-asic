; UIO2 is a second open-drain tap on the UIO1 relay line.
; With default bounded event waits, a missed header never drives the tap.
; EVT0 at bit 16 + 10. Pull low at bit 20 + 38 (relay + 32).
.equ OFFSET, 280

PIN_SET 2, 2
CLR_EVT 0
WAIT_EVT 0
BR TO, done
DELAY OFFSET
PIN_SET 2, 0
PIN_SET 2, 2
done:
    HALT
