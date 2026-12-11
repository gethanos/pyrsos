<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# Radios verified on real hardware

Pyrsos reaches every radio the same way, through Hamlib and a radio profile (decision 0084). A
profile's values are conservative defaults until someone checks the radio itself. This folder
keeps what was checked.

## What `verified_by` means

A callsign in a profile's `verified_by` (decision 0091) says that the radio-side procedure in
[TESTING.md](../../TESTING.md#verifying-your-radio) was run on that radio model, and that its
results are recorded here, in a file named after the profile (`xiegu-g90.md` for the profile
`xiegu-g90`). It says what was measured, not that every way of using the radio is safe: the
record shows what each PTT method and the tuner did, as the radio did it.

It does not cover the profile's `turnaround_ms` and `duty_fraction`, which need a modem to
measure; they stay conservative defaults until then.

## Adding a radio

Run the procedure and send the results with the **Radio verification** issue form. Once the
results are accepted, they are added here as the radio's record, and the callsign goes into the
profile's `verified_by`. A second verification of the same model, with another interface, PTT
method, firmware or Hamlib version, is added to the same record.

## Records

- [Xiegu G90](xiegu-g90.md)
