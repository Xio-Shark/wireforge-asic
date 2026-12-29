# Formal verification and routed equivalence

**Run `m4-gMnyN5az` on [`m4_final-ngxkviv8`](SIGNOFF.md).** Seven safety
groups passed bounded checks and unbounded k-induction. All 65 cover
statements were reached in 64 witness traces. The separate 650-step SPI
regression passed. The two intentional negative controls failed in the
specified ways.

## Recheck the receipt offline

```sh
python3 -B formal/check.py
python3 -B formal/test_check.py
```

The [checker](../formal/check.py) checks the [archive](../formal/evidence.zip)
against its [digest](../formal/evidence.sha256), verifies input hashes and
reconstructs [result.json](../formal/result.json) byte for byte. It checks
proof logs, assertions, witnesses, state correspondence, SAT results and
the precise failing bit in the negative control. The second command tests
rejection of altered evidence in memory. Both use the standard library.

This replays the evidence checks. A fresh solver run also requires the
frozen implementation and Liberty inputs for [equivalence](../formal/equiv.py).
The receipt depends on the integrity of the checker and reference digests.
The [physical report](SIGNOFF.md) lists both output hashes.

## The fault that differential testing missed

In the earlier RTL, a host clear could erase a **new** ownership fault on
the same clock. The model agreed. [SymbiYosys](../formal/safety.sby) and
Bitwuzla found the failure at **step 643**. The
[original waveform](../formal/ownership.vcd.gz) records a real pre-silicon
RTL defect. No fabricated chip was involved.

The [SPI harness](../formal/spi.v) starts with six reset clocks, then
uses only management pins. Each bit takes six chip clocks. The last two
traces differ by one control bit.

| Frame | Purpose |
| --- | --- |
| `10 00 00 10 63 50 01 01 00` | Load `DELAY 99`, `PIN_SET 0,1`, `HALT` into IMEM0. Leave UIO0 unowned. |
| `03 01` | Run core 0. |
| `03 01` or `03 41` | Keep running, optionally clearing old faults at the denied drive. |

At chip edge 641 the core executed `0x5001` at PC 1. In the old clear
branch the PC was captured but `FAULT_OWN` read zero, leaving IRQ_N high.
The assertion observed this error at solver step 643. The corrected rule
is **reset first, then new causes, then clear of prior state**. For each
core, `next = raised | (old & ~clear_mask)` outside reset. The same priority
protects the shared software interrupt. Core reset suppresses that core's
new IRQ request while preserving eligibility for its peer.

In the frozen run both choices kept the fault set, the address at 1 and
IRQ_N low. The [independent RTL replay](../formal/replay.v) and
[gate pin readback](VERIFICATION.md#same-edge-clear) exercise the same
distinction. The 650 steps are a bounded regression, separate from the
inductive sticky-state properties.

## What was proved

The [top-level harness](../formal/top.v) observes the original design.
[Module monitors](../formal/instrument.py) add reference expressions and
history to an isolated copy. Both paths use synchronous IHP SRAM models.
Inputs and initial data are free. Checks of reachable state ranges start
after a sampled reset. The common formal clock is the only automatic
assumption in the general proof. Directed cover stimuli are separate.

| Group | Obligation |
| --- | --- |
| Reset | After a sampled reset, `uio_oe = uio_out = 0`, `uo_out = 2`, both RUN, DONE and EX_VALID bits clear. |
| Ownership and sticky status | UIO and AUX effective masks remain disjoint. Unauthorized drives cannot reach the pins. New faults and IRQ requests survive a simultaneous clear. |
| [Bounded execution](../formal/core.vh) | DELAY, WAIT_PIN and bounded WAIT_EVT either progress or complete, with the correct timeout flag. |
| [Load isolation](../formal/host.vh) | A running core cannot lend IMEM to the host. Blocked loads and ownership writes raise LOAD as specified. |
| [FIFO](../formal/fifo.vh) | Both widths preserve storage, pointers and counts in 0–4, including concurrent pushes and pops at empty and full. |
| Return stack | Underflow and overflow preserve the stack, raise STK and continue sequentially. Successful calls and returns update SP and PC. |
| [Host and capture](../formal/capture.vh) | Same-edge host grant, registered bit return, exclusive service, queue capacity, record contents, forwarding, supersession, STOP and RE-ARM. |

The wait proof checks the 13-bit value `age + 1` against the limit on every
active step. DELAY takes its operand plus one clock. A zero timeout means
4,096 active clocks except for the explicit unbounded WAIT_EVT option.
Pausing the core extends wall time. These are local progress guarantees.

| Job | Configured depth | Result |
| --- | ---: | --- |
| `safety_bmc` / `safety_prove` | 8 / 4 | 12 assertions, base and induction pass |
| `contracts_bmc` / `contracts_prove` | 8 / 5 | 201 assertions, base and induction pass |
| `safety_spi` | 650 | 6 assertions pass through step 649 |
| `safety_negative` | 4 | Deliberately wrong IRQ_N reset polarity fails at step 2 |

The three chip-level covers exercise reset, dual-core startup and an
SPI/capture collision. The [contract covers](../formal/contracts.sby)
reach 17 core, 5 byte FIFO, 5 word FIFO, 15 host, 13 capture and 7 long
capture objectives. Module witnesses establish local reachability. They
do not imply every condition was driven through the package pins.

## Why four slots preserve time

**Spacing comes from the pins.** The host monitor tracks compliant prefixes
of the synchronized SPI stream. Effective rises are at least six clocks
apart, with at least three clocks from rise to fall. A new 24-bit header
requires at least 143 intervening non-request clocks. A continuing 32-bit
burst word requires 192 clocks between requests. The [link proof](../formal/link.v)
connects host timing to the capture monitor. Neither spare capacity nor
a grant is assumed. Immediate host service and exclusivity hold independently
of rate. Capacity, timestamp fidelity and first-bit timing require the
digital timing contract.

**The conserved quantity includes idle time.** Let `u = count − drain_addr`
be occupancy, `q` the number of non-request clocks since the previous
request, saturated at 143, and `w = u + (armed ? cap_delta : 0)`.
With a nonempty queue the inductive bounds are

```text
0 <= drain_addr <= count <= 512
u <= 4
w <= 4
drain_addr >= 143 * (w - 1) + q
```

At weight four, a further permitted request would need at least 572
retirements. An epoch ends by 512. A delta of four or more can therefore
enter only an empty queue. Its high 14 bits belong exclusively to the head
and retire or are discarded before a later host request. An arbitrary
`anyconst` address retains an independent full 32-bit reference word.
The monitor checks reconstructed data, forwarded reads and suppression
of superseded writes. Losslessness refers to the ISA's **saturating
16-bit delta**.

| Spacing | Evidence and limit |
| --- | --- |
| 150 clocks | Default [collision driver](../formal/collision.v). At clock 900 the counters are 451/447. Address 449 forwards `0x00000002`. Both counters eventually reach 512. |
| 148 clocks | Legal red-team replay with six deselected clocks and one setup clock. The fourth read forwards `0x000000BC` at address 443. |
| 144 clocks | Conservative lower bound derived for the proof, sufficient for capacity and timestamp fidelity. SPI framing still applies. |
| 128 clocks | Deliberately out of contract. Occupancy reached four but weight reached five. At address 509 a four-clock gap produced `0x000000FE` instead of `0x000400FE`. |

## Equivalence after routing

Yosys 0.72+141 expanded the instantiated standard-cell logic from the
PDK Liberty file. The three SRAM instances are matched at their interfaces,
with 64 arbitrary return bits shared between RTL and gates. All 340 macro
input bits are compared, including inactive and BIST pins, along with
24 bits of `uo_out`, `uio_out` and `uio_oe`.

1. **Establish reset.** Free both sides' present state independently.
   With `rst_n=0`, a mismatch in next state is UNSAT.
2. **Preserve the relation.** Pair current Q values, leave reset, pins and
   SRAM returns free and query all next states and observations jointly.
   The difference is UNSAT for **1,418/1,418 physical DFFs and 364/364
   observations**, zero unresolved. The 1,406 RTL state bits map to the
   physical flops including 12 replicated FIFO head bits.
3. **Inject a wrong gate.** Replacing one output buffer with an inverter
   in a copy preserves reset-state equivalence but produces SAT on the
   step query. The only differing observation is `uo_out[1]`.

The independent reset review also evaluated unknown present state, inputs
and SRAM returns with only reset asserted. Of the physical D inputs, 1,408
resolved low, 10 high and none unknown. All three SRAM enables were low.
The proof covers synchronous digital behavior at matched macro interfaces.
It cannot establish SRAM internals, analog behavior or delay margins.
