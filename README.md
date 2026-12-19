# LinkECU Assistance

An in-drive fuel table tuning assistant for a **Link G4X FuryX** running **modelled fuel mode** with a
**Link CAN Lambda** wideband, used alongside **PCLink** on Windows.

It reads a CAN data stream from the ECU, keeps only steady-state, warm-engine, valid-sensor data,
compensates for exhaust transport delay, averages measured lambda vs target per fuel (VE) table cell
(including closed-loop trim), and proposes small, safety-clamped corrections. Spoken prompts tell the
driver when to hold an operating point and when a cell is done, so no second person has to sit in the
car adjusting the map.

## Safety - read before use

- **Road tuning is dangerous.** Do it only on closed roads or a dyno/track where that is legal. You are
  responsible for the car, the engine and everyone around you.
- **The driver never touches or looks at the laptop.** Prompts are spoken. Mount the laptop securely.
  Use the pause hotkey (a USB button that sends a keystroke works) only when it is safe to do so.
- **Edits are RAM-only.** The assistant never stores to the ECU. After the drive, **review every change
  in PCLink (and the session's `summary.json` / `edits.jsonl`) and only then press F4** to store.
- The safety governor fails closed: knock, CAN Lambda fault, high ECT/IAT, lean under load, CAN data
  timeout or a failed write freezes all further writes for the session. Per-write and per-session step
  limits, per-cell cooldown and an enrich-only zone at high load are applied to every change.
- Defaults in `linkecu_assist/config.py` are conservative starting points, not Link values. Check them
  against your engine, and measure your own transport delay (`delay` section) by step test.

## Status

- Dry run (`--dry-run`, in-memory table) works with CSV replay and with live CAN input.
- **PCLink writer (`--writer pclink --confirm-live-writes`)**, tested offline only so far. It reads and
  writes Fuel Table 1 through PCLink's right-click Import/Export > Export/Import to Clipboard (whole
  table, XML). Each write is: export, check nothing changed outside the app, change one cell, import,
  export again, check that only that cell changed. Any mismatch freezes the session. It sends no
  keystrokes to PCLink (so it can never press F2/F3/F4/Ctrl+S) and never presses Alt.
  - Menu positions come from a calibration (defaults fit the 2714x1560 PCLink window on the tuning PC,
    Tuning layout). The app refuses to write if PCLink is not in front or the window size differs.
  - Not yet verified: that an import while ONLINE behaves like a typed live edit (ECU RAM, not stored).
    Bench-test with the engine off before any drive. Press F4 yourself, only after reviewing.
- `tools/pclink_probe.py` (UI Automation dump) showed PCLink 7.8.2 is custom-drawn, so cells can't be
  read through accessibility; the clipboard route above is used instead.

## Setup

1. Python 3.10+ on the Windows laptop. Core needs no packages; optional ones are in `requirements.txt`:
   `pip install -r requirements.txt` (python-can for live CAN, pyttsx3 for speech, keyboard for the
   pause hotkey). Install your CAN adapter's driver (e.g. PEAK PCAN-Basic).
2. **FuryX CAN stream.** In PCLink: ECU Controls > CAN Setup, use **CAN 2** at **1 Mbit/s**, create a
   user-defined transmit stream that mirrors `config/can_stream_furyx.json` exactly (frame IDs, byte
   positions, 16-bit values, multipliers/offsets; the JSON `scale` is 1/multiplier). The last frame
   (`trigger_id`) completes one sample. **Verify every channel name exists in your firmware's stream
   channel list**, and that the load channel is the same one your fuel table's Y axis uses. Edit the JSON
   if you change anything.
3. Export the fuel table to CSV: first row = blank cell + RPM axis; first column = load axis, ascending
   top to bottom; body = VE values.

## Usage

Replay a log (CSV header uses `Sample` field names; all are required, because a missing safety channel
would otherwise fall back to a permissive default: `t, rpm, load, lambda1, lambda_target, ect_c, iat_c,
tps, cll_trim_pct, accel_enrich, inj_pw_ms, lambda_status, knock_count`):

    python -m linkecu_assist --table base.csv --config cfg.json --replay log.csv --dry-run

Live CAN, no ECU writes (shadow mode):

    python -m linkecu_assist --table base.csv --can pcan:PCAN_USBBUS1 --dry-run

Options: `--stream` (CAN layout JSON), `--bitrate`, `--realtime` (pace replay), `--pause-key`,
`--no-voice`, `--no-tts`, `--out DIR`. Each session writes `corrected_table.csv`, `summary.json` and
`edits.jsonl` (old/new for every change, so a session can be undone) to `sessions/<timestamp>/` by default.
