; One shot per pair of frames. UIO2 open-drain tap tied to UIO1.
; Default offset from EVT0 to the sampling centre of data cell 20.
.equ OFFSET, 279
PIN_SET 2, 2
CLR_EVT 0
WAIT_EVT 0
BR TO, done
DELAY OFFSET
PIN_SET 2, 0
PIN_SET 2, 2
done:
    HALT
