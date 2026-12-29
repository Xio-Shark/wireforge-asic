# WireForge formal sign-off

Run `python3 -B formal/check.py` from the repository root to reconstruct
[the M4 receipt](result.json) from the local proof sources, SRAM models and
[evidence bundle](evidence.zip). The checker needs only the Python standard
library. `python3 -B formal/test_check.py` exercises the rejection paths in
memory. The archive is read without extracting files.

Run `scripts/dev172_formal.sh` for a fresh hardware proof on dev172. It
verifies the frozen netlist and GDS before creating a new job under
`~/work/competitions/wireforge-asic/formal/`. All generated files, including
the new receipt and archive, stay in that job's `formal/` directory. The
checked-in receipt always refers to the run named in [FORMAL.md](../docs/FORMAL.md).

- `safety.sby` observes the original design and functional IHP SRAM models.
  The SPI regression and full-FIFO collision witness drive only chip pins.
- `contracts.sby` uses `instrument.py` to add four in-module monitors in the
  isolated job. `link.v` proves that Host timing implies Capture request
  spacing. Unit witness drivers are absent from both chip proofs.
- `equiv.py` expands the PDK cells and emits the two SAT queries, complete
  physical flop correspondence, endpoint list and inverter negative control.
- `m3-result.json` and `ownership.vcd.gz` preserve historical evidence.
  The latter expands to the original step-643 counterexample.
