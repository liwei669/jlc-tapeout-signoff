# Usage: from zero to your own sign-off report

For a first-time user. Chinese version: [usage.md](usage.md). About 30 minutes end to end, most of it waiting for installs and exports.
All commands run from the repository root.

## 0. What you need

| Item | Requirement | Notes |
| --- | --- | --- |
| OS | Windows 10/11 | Export must run LCEDA Pro locally |
| LCEDA | Pro edition (free) | Default path `C:\Program Files\lceda-pro\`; set `LCEDA_CLI` if installed elsewhere |
| Python | 3.10 or newer | Only the standard library plus numpy / pillow / mcp |
| Project | One `.eprj3` project | Start with the bundled sample, then your own board |

## 1. Install (about 5 minutes)

```powershell
git clone https://github.com/liwei669/jlc-tapeout-signoff.git
cd jlc-tapeout-signoff
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m signoff --version
```

The last line should print `tapeout-signoff 0.14.0`. If dependency downloads stall, use a mirror:
`pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple`.

## 2. Offline first run, no EDA needed (about 2 minutes)

The repository ships a frozen fabrication package of a real board; every offline command uses it:

```powershell
python -m signoff selftest      # clean board should PASS with 0 findings
python -m signoff check signoff/fixtures/ch224k
python -m signoff benchmark     # 40 injected defects, expect 40/40 detected
```

`check` writes a `report/` directory next to the package: `report.json`, `report.md`, `index.html`,
`board.png` and `signoff.pdf`. Open `index.html` first for the verdict and findings, then `board.png`
for the board-level map (green ring = pad with copper, grey cross = missing copper, red ring = finding).

If this step works, your environment is fine; everything else is just pointing it at your own project.

## 3. Run it on your own project (about 10 minutes including exports)

### 3.1 Make sure the project opens in LCEDA first

Open the `.eprj3` in LCEDA Pro, confirm both schematic and PCB are present, save, then close the editor
(avoids single-instance lock conflicts).

### 3.2 Export the fabrication package

```powershell
python -m signoff collect "D:\boards\my-board\my-board.eprj3" --out out\signoff
```

What it does: copies the project, exports each artifact through the official extension API, and takes a
SHA256 snapshot before and after. **The original project is never modified**; a successful export prints
`"original_unchanged": "True"`.

The package lands in `out\signoff\<project>-<timestamp>\package\`: Gerber, drill, IPC-356, CPL, BOM,
stackup, pads and the schematic netlist, plus `manifest.json` with per-file SHA256 and step timings.

The first export takes about 35–50 seconds; that is normal. The tool cleans up the EDA processes it
spawns, so back-to-back exports work.

### 3.3 Sign off

```powershell
python -m signoff check "out\signoff\<project>-<timestamp>\package"
```

Output looks like:

```text
工程：my-board
结论：PASS_WITH_WARNINGS  warn=3
  [warn   ] CPL_POSITION_MISMATCH  U4   @(22.10,15.30) U4 贴片坐标与 PCB 位姿相差 2.350mm（超出 1mm，需确认封装原点）
json: ...\report\report.json
md: ...\report\report.md
html: ...\report\index.html
png: ...\report\board.png
pdf: ...\report\signoff.pdf
crops: ...\report\crops
```

Exit codes: `0` pass, `2` board fails, `3` verdict unknown, `1` tool error.
Add `--strict` to treat warnings as failures (exit 2), and `--bundle` to also build an offline evidence zip.
To look up a finding code offline: `python -m signoff explain ARTWORK_SHORT` (or omit the code to list all).

### 3.4 Sign off many boards at once

```powershell
python -m signoff batch "out\signoff" --out out\batch
```

It discovers every package under the directory (any directory containing `gerber.zip` and `ipc356a.txt`),
judges each one, and writes `batch-summary.md` / `batch-summary.json` plus per-board reports.

## 4. Reading the report

### 4.1 Verdict first

| Verdict | Meaning | What to do |
| --- | --- | --- |
| `PASS` | No findings | Ship it |
| `PASS_WITH_WARNINGS` | Warnings only, no error/blocker | Review each warning; most are footprint-origin or naming conventions |
| `FAIL` | At least one error or blocker | Fix before tape-out, or explicitly accept the risk |
| `UNKNOWN` | The sign-off flow itself failed (e.g. package missing a file) | Read `SIGNOFF_CRASH` and fix the input |

### 4.2 Common finding codes

| Code | Severity | Typical cause | Action |
| --- | --- | --- | --- |
| `ARTWORK_SHORT` | blocker | Two different nets joined by copper | Check Gerber for bridges / pour hitting the wrong net |
| `ARTWORK_OPEN` | error | One net broken in artwork | Check track width, via annular ring, missing pad flash |
| `ARTWORK_PAD_POSITION` | error | Flash position differs from IPC coordinate by more than 0.05 mm | Usually a layer shift or export offset; re-export and re-check |
| `ARTWORK_PAD_INCOMPLETE` | error | Pad has no flash of its own (coverage below 25%) | Check pad/solder-mask layer export |
| `CPL_ROTATION_MISMATCH` | error | Placement rotation differs from PCB pose | Parts would be rotated at assembly; fix the CPL |
| `CPL_POSITION_MISMATCH` | warn | Footprint-origin convention difference | Confirm manually; large packages differ by millimetres |
| `S1_S2_TOPOLOGY_MISMATCH` | warn/error | Schematic and PCB endpoint connectivity differ | Compare by reference designator |
| `IPC_COVERAGE_PARTIAL` | warn | IPC-356 does not cover every pin (plane nets often have no test point) | Only the intersection is reconciled; the rest relies on artwork |
| `STACKUP_MULTILAYER_ASSUMPTION` | warn | Multilayer board modelled as through-holes connecting all layers; blind/buried vias not modelled | Review cross-layer verdicts by hand if the board has blind/buried vias |
| `MULTI_BOARD_PARTIAL` | warn | Multi-board project: only one PCB was exported | Project-wide netlist comparison is skipped; export each board separately for a full check |
| `RASTER_RES_COARSENED` | info | Board too large: raster resolution was coarsened automatically | Fine-neck detection degrades; check large boards region by region if needed |

### 4.3 Locate a finding back in the EDA

Every error/blocker carries a coordinate in millimetres plus reference designator and pin. Two ways to use it:

1. Open `report/crops/crop-XX.png`: a 3 mm window at 4x zoom centred on the finding, with copper coloured
   by layer, pad markers coloured by same/different net, and both refdes.pin and net names labelled;
2. Jump to the same coordinate in the LCEDA PCB editor and compare with the real layout.

`board.png` shows the whole board; `crops/` shows the detail. Same data, two scales.

### 4.4 One-page sign-off sheet

`signoff.pdf` is a single A4 page: verdict badge and counts, scale statistics, board image, up to 14 findings,
locator images and the SHA256 of every input file. Print it, sign it, file it — it is rendered from the same
`report.json`, so it cannot disagree with the detailed report.

### 4.5 Offline evidence bundle

```powershell
python -m signoff check "out\signoff\<project>-<timestamp>\package" --bundle
```

Creates `signoff-bundle-<project>-<timestamp>.zip` (about 326 KB for the sample) containing the report
artifacts, locator images, the PDF, the original fabrication package and a `manifest.json` with SHA256 for
every file. A reviewer needs neither Python nor the EDA to read the verdict, and can re-run `check` on the
extracted `package/` to verify it.

### 4.6 See it without installing anything

Live sample report: <https://liwei669.github.io/jlc-tapeout-signoff/>

It is the actual FAIL report produced after injecting a bridge into the bundled package: verdict, findings,
locator images and input hashes, on a static page.

## 5. Integrate with an AI host (optional, about 5 minutes)

The server is standard stdio MCP; ready-to-edit configs are in [`integrations/`](../integrations/README.md).
For Claude Desktop: replace the placeholder paths and merge the config into
`claude_desktop_config.json`, then restart the host.

Things you can then ask:

- "Sign off `out\signoff\xxx\package` and tell me how many blockers there are"
- "Explain what `ARTWORK_PAD_POSITION` means and what usually causes it"
- "Run the defect-injection benchmark on the bundled sample and report recall"

Read access is limited to `--allowed-root`; write access to `--out-root`.

## 6. FAQ

| Symptom | Cause | Fix |
| --- | --- | --- |
| `REQUEST_TIMEOUT` during export | A leftover headless `lceda-pro` process holds the single-instance lock | Close the processes as the error message suggests, then retry; the tool already cleans up the ones it spawns |
| `工程不存在` / exit code 1 | Wrong path, or the project is on another machine | Use an absolute path and quote it (Chinese characters and spaces are fine) |
| `IPC_COVERAGE_PARTIAL` | IPC-356 is a test-point file; plane nets often have no test point | Expected; only the intersection is reconciled |
| Rotation is not checked | The package has no `components.json` | Do not skip component pose during export |
| Verdict is `ARTWORK_MODEL_LOW_CONFIDENCE` | Pour style defeats the connectivity model on this board | Confirm manually; do not treat it as a pass |
| Re-export overwrites nothing | Each export writes a new timestamped directory | Old packages stay; `check` is read-only |

## 7. Repository layout

```text
signoff/            verdict logic (export, parsers, raster, topology, reports)
signoff/js/         LCEDA extension scripts, one per artifact
signoff_mcp.py      stdio MCP server
test_signoff_*.py   217 offline unit tests
tools/              repository self-audit (links, numbers, version, sanitisation)
demo/               demo and recording-rehearsal scripts
docs/               design, acceptance table, demo script, cue card, submission copy, evidence
integrations/       MCP configs for Claude Desktop / Cursor / VS Code
```

## 8. Self-check before you record a demo

- [ ] `python -m signoff selftest` prints `PASS  无问题`
- [ ] You can explain what `collect` and `check` do and where the artifacts live
- [ ] You can open `index.html` and locate a finding through its `crops/` image in the EDA
- [ ] You know the difference between `PASS_WITH_WARNINGS` and `FAIL`, and what the exit codes mean
- [ ] You can explain "an IPC-D-356 file only proves the exporter believes it is right"
- [ ] (Optional) a host can call `signoff_check_package` successfully
