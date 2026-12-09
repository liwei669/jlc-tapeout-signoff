[中文](README.md) | English

# Tapeout Sign-off for LCEDA Pro

[![tests](https://github.com/liwei669/jlc-tapeout-signoff/actions/workflows/tests.yml/badge.svg)](https://github.com/liwei669/jlc-tapeout-signoff/actions/workflows/tests.yml)
[![demo](https://img.shields.io/badge/demo-online-2ea44f)](https://liwei669.github.io/jlc-tapeout-signoff/)
[![license](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

> **An IPC-D-356 test-point file only proves that the exporter believes it is right. Proving that the board the fab builds is right requires reconstructing physical copper connectivity from the Gerber and drill data — an artwork netlist.**

One command exports an LCEDA Pro project into a fabrication package, reconciles Gerber, drill, CPL, BOM and IPC-356 against the design-side netlists, and writes a sign-off report with coordinates for every finding.

CLI entry point: `python -m signoff`. Python package: `signoff`. MIT licensed.

**Live sample report** (nothing to install): https://liwei669.github.io/jlc-tapeout-signoff/ — the actual FAIL report produced after injecting a bridge into the bundled real fabrication package.

## Let an AI install it, wire it up and run it for you

Paste the whole block below into your AI agent (Claude Code / Cursor / Codex / DeepSeek or any host that can
run a terminal or connect MCP). It will clone the repo, install the environment, register the MCP server,
then sign off the package you point it at:

```text
Please install and wire up the LCEDA "Tapeout Sign-off" tool for me:
1) clone https://github.com/liwei669/jlc-tapeout-signoff, create a .venv and install requirements.txt;
2) run python -m signoff selftest and python -m signoff check signoff/fixtures/ch224k to verify the setup;
3) register <repo>/signoff_mcp.py as a local stdio MCP server: command = the .venv python,
   args = <repo>/signoff_mcp.py --allowed-root <my project directory> --out-root <repo>/out/mcp;
4) call signoff_check_package on this package/project of mine: <path>;
   report the verdict, coordinates and code meanings, ordered by risk (error/blocker first).
```

Replace `<my project directory>` and `<path>` with your real paths. No MCP host? Just ask the agent to run
`python -m signoff check "<package dir>"` — same report, no MCP needed.

One-command human setup (Windows uses `.venv\Scripts\python`, macOS/Linux uses `.venv/bin/python`):

```bash
git clone https://github.com/liwei669/jlc-tapeout-signoff && cd jlc-tapeout-signoff
python -m venv .venv && .venv/Scripts/python -m pip install -r requirements.txt
.venv/Scripts/python -m signoff selftest
```

MCP config (works with Claude Desktop / Cursor / VS Code; use your real paths):

```json
{
  "mcpServers": {
    "tapeout-signoff": {
      "command": "<repo>/.venv/Scripts/python.exe",
      "args": ["<repo>/signoff_mcp.py", "--allowed-root", "<your project or package dir>", "--out-root", "<repo>/out/mcp"]
    }
  }
}
```

Safety: files outside `--allowed-root` are never read; sign-off (`signoff_check_package`) does not need EDA
installed. Only `signoff_collect` requires LCEDA Pro on the same machine.

## Understand it in 30 seconds

| | |
| --- | --- |
| **The question it answers** | Does the board built from this fabrication package have the connectivity the design intends |
| **Why not DRC / IPC-356** | Both live inside the EDA and are produced by the same exporter; this tool reconstructs physical copper connectivity from Gerber and drill data, so it can catch exporter mistakes independently |
| **Numbers** | 40/40 defect mutants detected, 0 false positives on a clean board, 205 offline tests, 1.45–1.85 s for a full set of artifacts per board |
| **One command** | `python -m signoff selftest` (offline; no EDA, no network) |
| **Artifacts** | Coordinate-level JSON / Markdown / HTML report, board evidence image, a 4x locator image per finding, a one-page A4 PDF sign-off sheet, and an archivable offline evidence bundle |
| **Interfaces** | Six CLI subcommands (collect / check / selftest / benchmark / batch / explain) plus a stdio MCP server with 5 tools (Claude Desktop / Cursor / VS Code) |
| **Latest** | v0.4.1: pour-direct-connect detection (ARTWORK_POUR_CONNECTED) and a CPL pose-origin fix (CPL_POSE_ORIGIN_MISMATCH); an external real board moved from FAIL to PASS_WITH_WARNINGS — see [real-board-pour-cpl](docs/evidence/real-board-pour-cpl.md) |

- **Read-only.** The project is copied before export and hashed with SHA256 before and after; the original project is never modified.
- **Offline.** `check`, `selftest` and `benchmark` read only the fabrication package. No EDA instance and no network access are required.
- **Falsifiable.** 40 defect-injection mutants, 40/40 detected, 0 false positives on a clean board.

## 1. Why this is not another DRC

The question before tape-out is not “is the design compliant”, but “does the board the fab builds from this package have the same electrical connectivity as the drawings”. These two questions fail in different ways:

| | DRC/ERC | IPC-D-356A | This tool |
| --- | --- | --- | --- |
| What it checks | Design rules (trace width, spacing, annular ring, solder mask, ...) | Net membership of each pad | Consistency between design intent and fabrication data |
| Input | The EDA design database | Files produced by the exporter itself | Design sources (S1/S2) plus fabrication files (Gerber, drill, CPL, BOM, IPC-356) |
| Criterion | Rule thresholds | Internal consistency of the files | Endpoint topology equivalence plus physical copper connectivity |
| Net names | Used as-is | Named by the exporter | Not a criterion: renaming or auto-generated names cannot change the verdict |

- DRC/ERC runs against the same design database, so it cannot know whether the exporter flipped a layer, shifted a drill, dropped a pad flash, or rotated the CPL by 90 degrees.
- IPC-356 is generated by the same exporter. When the exporter is wrong the file is wrong in exactly the same way — it is self-referential evidence.
- The Gerber and drill data is what actually reaches the fab. It is pure geometry and declares no nets, so connectivity must be reconstructed from geometry before it can be compared against design intent.

## 2. Quick start (30 seconds)

```bash
python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
# source .venv/bin/activate

pip install -r requirements.txt

# 1) Offline clean board: run against the bundled real fabrication package, no EDA needed
python -m signoff selftest

# 2) Offline sign-off: run directly against a fabrication package; writes json / md / html / png
python -m signoff check signoff/fixtures/ch224k

# 3) Defect-injection benchmark: 40 mutants, reports recall, false positives and timing
python -m signoff benchmark
```

A real project takes two steps — step 2 needs the package path printed by step 1, so the two cannot be merged into one command:

**Step 1: export** (LCEDA Pro must be installed; the tool copies the project first, so the original is untouched)

```bash
python -m signoff collect "<path to project.eprj3>" --out out/signoff
```

It prints the package path, for example:

```text
制造包：out/signoff/<project>-<timestamp>/package
清单：out/signoff/<project>-<timestamp>/manifest.json
```

**Step 2: sign off** (paste the `package` path printed above; the timestamp is generated per run)

```bash
python -m signoff check "out/signoff/<project>-<timestamp>/package"
```

One command runs every offline example (no EDA needed; includes error handling and exit codes):

```powershell
powershell -ExecutionPolicy Bypass -File demo\run_demo.ps1 -Offline
```

What `check` prints (verbatim; the CLI reports in Chinese):

```text
工程：ch224k
结论：PASS  无问题
json: ...\report.json
md: ...\report.md
html: ...\index.html
png: ...\board.png
```

Exit codes: `0` pass (`PASS` or `PASS_WITH_WARNINGS`); `2` fail (any error or blocker, or a benchmark regression); `3` unknown (the sign-off pipeline itself raised). Tool-level errors such as a missing project or a missing EDA CLI return `1`.

If this is your first time, start with the [usage guide](docs/usage.en.md) (English; full flow from install to reading a report).

## 3. Three-source isomorphism

![Layered architecture](docs/assets/architecture.png)

Layout: inputs and parsing on the left, the three netlist sources in the middle, judgement and
artifacts on the right. The judgement layer calls no external model; AI hosts call that same logic via MCP.

```text
S1 schematic netlist ─┐
                      ├─ endpoint topology equivalence ─┐
S2 PCB pads ──────────┘                                 │
                                                        ├─ verdict (PASS / PASS_WITH_WARNINGS / FAIL / UNKNOWN)
S3 artwork netlist ─────────────────────────────────────┘
   ↑ copper connectivity reconstructed from Gerber / drill on a 0.05 mm grid
S2.5 IPC-356 exporter cross-check (full comparison at 100% coverage, intersection only otherwise)
S4 CPL / BOM / stackup against PCB component poses
```

Equivalence is decided on **component endpoints (topological equivalence); net names never participate**.

- Each source is reduced to a set of endpoint groups, one per net. Two-terminal parts (resistors, capacitors, inductors) become a single edge with endpoints written as `C1.*`. On a real board the schematic symbol pins 1/2 and the footprint pads 1/2 are frequently mirrored, so comparing pin numbers literally produces dozens of spurious opens and shorts at once. Multi-pin parts (ICs, connectors) are still compared pin by pin.
- Two sources are equivalent if and only if “any two endpoints are on the same net” agrees everywhere. Net names may differ completely — S1 may say `VDD`, S2 `+3V3`, IPC-356 `$1N1175` — as long as they enclose the same endpoints.
- Single-pin nets do not participate in equivalence. Empty names and `N/C`, `NC`, `no_connect` are treated as “no connection declared”.
- A net that exists on only one side reports `S1_S2_NET_ONLY_IN_ONE_SOURCE` (warn), which is usually a reference-designator naming difference (schematic `IN` versus PCB `VIN`).
- Via test points are sampling points, not pins, and never take part in netlist comparison.

How S3 is reconstructed:

![Artwork reconstruction pipeline](docs/assets/artwork-pipeline.png)


1. Each copper layer (top/bottom/innerN) is rasterized onto a 0.05 mm binary grid: Gerber flashes, draw commands and polygon fills become circles, thick lines and polygons respectively.
2. Connected components are labelled per layer with row runs plus union-find (no SciPy dependency).
3. Plated holes merge components across layers; non-plated holes do not. This is what catches a shifted or missing drill.
4. Copper pours are not rasterized. Their clearance rings and thermal spokes vary with export settings, and filling the polygon solid would create false shorts. Instead each pour is assigned to the net that owns the majority of the pads it covers and becomes a virtual node; same-net pads overlapping that pour merge into the same node, and a plated hole joins several pour pieces only when they share one net. Draw order therefore does not matter.
5. Every pad is sampled on its own layer to obtain its artwork net. Coverage and offset are measured against the **nearest pad flash**, only flashes (D03), never a trace that happens to cross the pad; the search radius is `max(0.3 mm, 0.6 x short pad side)`.

Why not exact boolean geometry: arcs, region fills and polarity layering in Gerber are easy to get wrong at the boundaries with boolean operations, while all we need is “connected or not”. A 0.05 mm grid plus connected components is fast enough and stable enough for two-layer boards.

## 4. Check codes

Severity: `blocker` means the board demonstrably comes out wrong and the line must stop; `error` means the static evidence is conclusive; `warn` needs human confirmation or is a process deviation; `info` is a scope note that does not change the verdict.

| Code | Severity | Meaning | Sources needed |
| --- | --- | --- | --- |
| `S1_S2_TOPOLOGY_MISMATCH` | error / warn | The endpoint sets of a same-named net disagree between the two sources; downgraded to warn when the difference is board-wide missing or extra reference designators | S1+S2 |
| `S1_S2_NET_ONLY_IN_ONE_SOURCE` | warn | The net appears on only one source (usually a refdes naming difference) | S1+S2 |
| `S1_S2_PIN_MISSING` | warn (max 10 listed by default) | Pin-level difference: the pin exists in S1 but not in S2 | S1+S2 |
| `S1_S2_PIN_EXTRA` | warn (same cap) | Pin-level difference: the pin exists in S2 but not in S1 | S1+S2 |
| `S1_S2_PIN_NOTE` | info | Summary note when more than 10 pin-level differences exist | S1+S2 |
| `IPC_COVERAGE_PARTIAL` | info (coverage ≥90%) / warn (<90%) | IPC-356 covers fewer than 100% of pins; only pins present in both sources are reconciled, the rest are not judged | S2+IPC356 |
| `PAD_COORD_MISMATCH` | error | IPC-356 and PCB pad coordinates differ by more than 0.05 mm | S2+IPC356 |
| `ARTWORK_OPEN` | error | The pads of one component land on several copper islands, or one S1 net spans several islands | S3 |
| `ARTWORK_OPEN_SKIPPED` | info | Some pins of a net never entered artwork sampling (not covered by IPC), so no open verdict is issued for that net | S3 |
| `ARTWORK_SHORT` | blocker | One copper island contains two or more different nets | S3 |
| `ARTWORK_PAD_NO_COPPER` | error | No copper sampled for the pad on its layer (missing flash, or the whole layer shifted away) | S3 |
| `ARTWORK_PAD_INCOMPLETE` | error | No flash of its own within `max(0.3 mm, 0.6 x short pad side)`, or coverage below 25% | S3 |
| `ARTWORK_PAD_SMALL` | warn | Flash area is 25% to 75% of the IPC pad area, usually a solder-mask expansion artifact | S3 |
| `ARTWORK_PAD_OFFSET` | warn / error | Copper centroid offset beyond 0.15 mm is a warn, beyond 0.3 mm escalates to error | S3 |
| `ARTWORK_PAD_POSITION` | error | Gerber pad flash position differs from IPC coordinates by more than 0.05 mm | S2.5+S3 |
| `ARTWORK_MODEL_LOW_CONFIDENCE` | warn | Low modelling confidence: this round's artwork conclusions are downgraded | S3 |
| `RASTER_RES_COARSENED` | info | Board too large: raster resolution was coarsened automatically | S3 |
| `MULTI_BOARD_PARTIAL` | warn | Multi-board project: only one PCB is exported, project-wide netlist comparison skipped | S1/S2 |
| `CPL_COMPONENT_MISSING` | error | The PCB has a component but the pick-and-place data does not (would be left unplaced) | S4 |
| `CPL_COMPONENT_EXTRA` | warn | The pick-and-place data has a component but the PCB poses do not | S4 |
| `CPL_POSITION_MISMATCH` | warn | Pick-and-place position differs from the PCB pose by more than 0.1 mm (footprint origin convention) | S4 |
| `CPL_ROTATION_MISMATCH` | error | Pick-and-place rotation differs from the PCB pose by more than 1.0 degree | S4 |
| `CPL_SIDE_MISMATCH` | error | The side marked in the pick-and-place file disagrees with the PCB component side | S4 |
| `BOM_COMPONENT_MISSING` | error | The PCB has a component but the BOM does not (would be left unpopulated) | S4 |
| `BOM_COMPONENT_EXTRA` | warn | The BOM has a component but the PCB poses do not | S4 |
| `STACKUP_COPPER_LAYER_MISMATCH` | warn | The stackup copper layer count disagrees with the Gerber copper layer count | S4+Gerber |
| `STACKUP_THICKNESS_SUSPECT` | warn | Total stackup thickness falls outside 0.4 mm to 6.0 mm | S4 |
| `STACKUP_MULTILAYER_ASSUMPTION` | warn | More than two copper layers: modelled as through-holes connecting all layers; blind/buried vias are not modelled | S4 + S3 |
| `CPL_REFDES_MISSING` / `CPL_REFDES_EXTRA` | warn | Degraded mode when no component-pose source exists: compare reference designators only | S2+CPL |
| `BOM_REFDES_MISSING` | error | Degraded mode: the BOM is missing a refdes | S2+BOM |
| `BOM_REFDES_EXTRA` | warn | Degraded mode: the BOM has an extra refdes | S2+BOM |
| `SIGNOFF_CRASH` | blocker | The sign-off pipeline itself raised; the report keeps the traceback and the verdict is UNKNOWN | all |

Responsibility for “wired wrong” rests on topology equivalence and artwork connectivity. Pin-level differences (`S1_S2_PIN_*`) are advisory and capped, because LCEDA Pro schematic netlists and PCB pads legitimately differ on multi-unit symbols, power symbols and refdes naming; these need human confirmation.

`ARTWORK_MODEL_LOW_CONFIDENCE` is the tool knowing when it must not conclude. Pours and non-rectangular copper make connectivity reconstruction systematically unreliable on some boards; rather than flooding the report with fake blockers, the tool downgrades artwork errors/blockers to warn and states why. The gate requires “at least 3 conflicting nets and a conflict ratio above 5%”, because conflicts on only one or two nets are more likely real defects — an injected bridge conflicts on a single net.

## 5. Measurements

### 5.1 Sample and scale

Sample: CH224K sink module (public reference design), a real LCEDA Pro project frozen in the repository as `signoff/fixtures/ch224k`.

| Item | Value |
| --- | --- |
| Nets | 13 |
| Pins | 51 |
| IPC-356 records | 102 (53 pad pins + 49 via test points) |
| Pads | 53 |
| Components | 14 |
| BOM lines | 10 |
| Gerber files | 10 (top, bottom, top_mask, bottom_mask, top_silk, bottom_silk, top_paste, outline, drill_drawing, document) |
| Drills | 112 (PTH 61, Via 49, NPTH 2) |
| Grid | 821 x 321 at 0.05 mm; 15 artwork copper islands |
| Sample points | 102 (both pads and via test points participate in artwork sampling) |

### 5.2 Clean-board baseline

| Metric | Result |
| --- | --- |
| Verdict | PASS |
| error / blocker / warn | 0 / 0 / 0 |
| Two-source consistency | 0 endpoint-topology differences between S1 and S2; 100% (51/51) IPC-356 coverage of S2, with 0 netlist reconciliation differences and 0 coordinate discrepancies |
| Core sign-off time | about 100–160 ms on repeat runs after indexing pad flashes and batching pour-point tests (previously 205–245 ms; varies with machine load) |
| Full CLI time | 1.45–1.85 s (includes `board.png`, locator images and the one-page PDF sign-off sheet; depends on machine load) |

The per-stage breakdown is written into `report.json` under `stats` (`artwork_ms`, `topology_s1_s2_ms`, `pad_positions_ms`, ...). Absolute timings depend on machine load; verdicts and recall do not change across runs.

### 5.3 Defect-injection benchmark (40 real mutants)

Method: a single-point “surgical” edit on in-memory objects of the real sample. Each mutant changes exactly one thing and is reverted immediately; nothing is written back to the project or the source files. A hit means “a finding code allowed for that defect type appeared”, not merely “something was reported”.

| Defect type | Mutants | Detected | Recall |
| --- | --- | --- | --- |
| Layer shift (`layer_shift`) | 8 | 8 | 100% |
| Drill shift (`drill_shift`) | 4 | 4 | 100% |
| Deleted plated hole (`drill_delete`) | 1 | 1 | 100% |
| Bridged short (`short_bridge`) | 4 | 4 | 100% |
| Deleted pad flash (`pad_missing`) | 4 | 4 | 100% |
| CPL rotation error | 8 | 8 | 100% |
| CPL flipped side | 2 | 2 | 100% |
| CPL position offset | 2 | 2 | 100% |
| BOM missing part | 1 | 1 | 100% |
| CPL missing part | 1 | 1 | 100% |
| Schematic missing pin | 1 | 1 | 100% |
| Stackup copper layer missing (`stackup_mismatch`) | 1 | 1 | 100% |
| IPC-356 coverage drop (`ipc_coverage`) | 1 | 1 | 100% |
| Pad coordinate shift (`pad_coord_shift`) | 1 | 1 | 100% |
| Multi-board project (`multi_board`) | 1 | 1 | 100% |
| Total | 40 | 40 | 100% |

The clean board yields 0 false positives; the average per-board time across mutants is about 100 ms, and recall is 100% within every defect type (15 kinds).

### 5.4 Results on three real projects

The same pipeline was run on three real projects (all reading fabrication packages only, no EDA launched):

| Project | Scale | Verdict | Findings |
| --- | --- | --- | --- |
| CH224K sink module (public reference design) | 13 nets, 51 pins, 53 pads, 14 components | PASS | 0 |
| Buck converter board (MP4573 / MP20051) | 19 nets, 102 pins, 109 pads, 48 components | PASS_WITH_WARNINGS | warn 75, info 2 |
| Multi-layer control board | 43 nets, 175 pins, 158 pads, 37 components | PASS_WITH_WARNINGS | warn 4, info 1 |

To be explicit: all three boards export and receive a verdict, but only CH224K is clean. The other two are conditional passes:

- MP4573: artwork conflicts with the design side on 24 nets (conflict ratio 1.26), which trips the confidence gate. All 13 `ARTWORK_SHORT` and 11 `ARTWORK_OPEN` findings are downgraded to warn and one `ARTWORK_MODEL_LOW_CONFIDENCE` is added; the rest are 30 `CPL_POSITION_MISMATCH`, 5 `S1_S2_PIN_EXTRA`, 5 `S1_S2_PIN_MISSING`, 5 `S1_S2_NET_ONLY_IN_ONE_SOURCE`, 4 `S1_S2_TOPOLOGY_MISMATCH`, 1 `ARTWORK_PAD_OFFSET` and 2 info. The pour style on this board defeats the connectivity model, and the tool says so instead of forcing a verdict.
- Multi-layer control board: IPC-356 covers only 76.9% of the pins (113/175), which raises `IPC_COVERAGE_PARTIAL` (warn) and limits reconciliation to the intersection; there are 3 `CPL_POSITION_MISMATCH` findings (LCD1 off by 16.5 mm, U4 by 26.1 mm, U5 by 1.2 mm, all footprint-origin conventions) and 1 `ARTWORK_OPEN_SKIPPED` (info).

### 5.5 Real output examples

Injecting the bridge `bridge_U3.A7__U3.A6` (two pads on different nets joined by a 0.25 mm line) produces exactly one finding:

```text
结论：FAIL   blocker=1
  [blocker] ARTWORK_SHORT              U2.4           @(5.35,3.00) artwork 上 2 个不同网络连成了同一块铜（短路）：DM + DP
```

For this blocker the report generates a 4x zoom locator image (3 mm window centred on the finding; copper is recoloured by net: green = same net as the finding, magenta = copper that is only joined because of the short, red/blue = other nets on top/bottom; the crosshair and red ring mark the spot, and pad centres are coloured by net: green = same net, orange = different net, grey = unknown, with nearby pads labelled refdes.pin plus the net name) and embeds it in `index.html`:

![Locator image after injecting the bridge](docs/assets/crop-bridge-U2.4.png)

Shifting the whole top copper layer by 0.20 mm simulates an exporter layer offset: position problems are errors, while a 0.2 mm footprint-convention offset is a warn:

```text
结论：FAIL   error=53 warn=102
  [error  ] ARTWORK_PAD_POSITION       C1.2           @(8.35,4.78) 焊盘 C1.2 的 Gerber 闪光位置与 IPC 坐标相差 0.201mm（层偏/坐标导错）
  [error  ] ARTWORK_PAD_POSITION       C1.1           @(9.75,4.78) 焊盘 C1.1 的 Gerber 闪光位置与 IPC 坐标相差 0.205mm（层偏/坐标导错）
```

### 5.6 Evidence image

`board.png` is the locating map for hardware engineers: top copper in red, bottom copper in blue, both layers in purple; pads with copper get a green circle, pads without copper a grey cross, and findings a red ring. Below is the sign-off result for the real CH224K project (PASS, 0 findings):

![CH224K board evidence image](docs/assets/board-ch224k.png)

### 5.7 Two real exporter pitfalls

| Pitfall | Symptom | How the tool handles it |
| --- | --- | --- |
| Pin aliases | IPC-356 names two pads of U3 `U3.T1`/`U3.T2`, while `pads.json` names them `U3.B1A12`/`U3.A1B12` — the same physical pads | Aligned within 0.02 mm by coordinate; the alias mapping goes into a package-level warning instead of an error |
| Side marker | Every S field of the 327 records in IPC-356 says `S2` (bottom), yet `pads.json` has `layer=1` (top) and the CPL also says `T` | The exporter S field is treated as unreliable; board side always comes from `pads.json` `layer`, with a package-level warning |

### 5.8 Four-layer measurements

Measured on user-provided LCEDA 4/6/8-layer sample projects (projects and packages are not committed; see [multilayer evidence](docs/evidence/multilayer-boards.md)):

| Board | Scale (nets/pins/pads) | Verdict | Time | Key finding |
| --- | --- | --- | --- | --- |
| 4-layer coil test | export mostly empty | PASS_WITH_WARNINGS warn=1 | 1.9 s | the tool reports the empty scale instead of pretending to pass |
| 4-layer H616 dev board | 180 / 731 / 797 | PASS_WITH_WARNINGS info=1 warn=6 | 9.8 s | one short touching 119 nets was gated as a plane-model failure |
| 4-layer supercap welder | 13 / 46 / 154 | FAIL error=1 warn=172 | 8.8 s | one source-side topology difference; 46% artwork conflicts triggered the gate |
| 6-layer FPGA core board | 752 pins | PASS_WITH_WARNINGS warn=15 | 8.7 s | multi-board project checked as a single-PCB subset; mega-short gate fired |
| 8-layer ZU15EG core board | 3813 pads / 752 nets | PASS_WITH_WARNINGS info=1 warn=101 | 35 s | one short touching 652 nets gated as a model failure; time scales with layers/area |
| 8-layer RK3588 project (4 boards) | 490 pads / 979 vias | PASS_WITH_WARNINGS warn=9 | 3.9 s | multi-board project checked as a single-PCB subset; reports `MULTI_BOARD_PARTIAL` and skips project-wide netlist comparison |
| 4-layer RK3588 / H616 dev / H3 dev | — | all PASS_WITH_WARNINGS (warn 61 / 6 / 13) | 7.4 / 7.1 / 6.3 s | mega-shorts gated; other checks unaffected |
| 6-layer ZYNQ core board | — | PASS_WITH_WARNINGS warn=14 | 17.8 s | mega-short (326 nets) gated |

All ten sample boards (6 × 4-layer, 2 × 6-layer, 2 × 8-layer) were exported and judged: 9 PASS_WITH_WARNINGS, 1 FAIL (supercap board: one source-side topology difference).

Inner layers do participate: `stats.artwork.layers` on the H616 board is `{top: 492, inner1: 332, inner2: 237, bottom: 268}`.

![H616 4-layer board](docs/assets/4l-h616-board.png)

![Supercap 4-layer board](docs/assets/4l-supercap-board.png)

Four fixes came out of this: grid index for pad flashes (45 s → 10 s), bounding-box cache for pour point tests,
through-hole pad coverage taken as the outer-layer maximum, and mega-shorts (≥8 nets in one short) classified as model failure instead of a blocker.

## 6. Acceptance targets

The full acceptance table, including criteria and where the evidence lives, is in [docs/acceptance.md](docs/acceptance.md) (Chinese).

| Target | Criterion | Current measurement | Status |
| --- | --- | --- | --- |
| One-command export of a real EDA project, original untouched | A single command produces every fabrication file; the original project hashes identically before and after | All three real boards show empty `warnings` and `original_unchanged` true in `manifest.json` | Met |
| Three-source netlist equivalence is decidable, clean board has no false positives | 0 endpoint-topology differences between S1/S2; 0 netlist differences between S2/IPC-356 at 100% coverage; 0 error / 0 warn on a clean board | CH224K prints `结论：PASS  无问题` with 0 findings | Met |
| Physical connectivity reconstructed from fabrication data, detecting opens and shorts | Injected bridges, drill shifts and deleted holes are all detected | `short_bridge` 4/4, `drill_shift` 4/4, `drill_delete` 1/1, `pad_missing` 4/4 | Met |
| Defect-injection recall of at least 90% | Detected mutants divided by total mutants | 40/40, recall 100%, 100% within each of the 15 types | Met |
| Single-board check under 2 seconds | Full CLI wall time including artwork reconstruction and image rendering | 1.45–1.85 s; core sign-off about 100–160 ms (varies with machine load) | Met |
| At least 3 runnable test cases | Runs offline, no local EDA required, real sample data | 205 unit tests green; plus 3 offline commands and the `demo/` scripts | Met |
| No private build dependency | Uses only public LCEDA Pro extension APIs | Only `pcb_ManufactureData`, `sch_ManufactureData`, `pcb_PrimitivePad`, `pcb_PrimitiveComponent`, `pcb_Layer`, `sys_FileSystem`; no dependency on PCB_Dfm | Met |
| Generalization across boards | A second real board also exports and receives a verdict | Three real 2-layer boards (1 PASS, 2 PASS_WITH_WARNINGS) plus ten multilayer sample boards (4/6/8 layers; 9 PASS_WITH_WARNINGS, 1 source-side difference) were exported and judged | Met |
| Multi-vendor model access (bonus) | Models from at least two vendors each decide to call the sign-off tool and reach the same verdict on the same package | One real record each for DeepSeek `deepseek-flash` and Doubao `doubao-seed-2-1-lite-260915`; both picked the tool themselves and reported PASS / 0 findings; see `docs/evidence/` | Met |
| Demo video | Screen recording showing real I/O, error handling and limitations | Real I/O, error handling and limitations can all be reproduced offline with the `demo/` scripts; the video is recorded by the author (recording materials are not part of this repository) | Not met |

## 7. Known limitations

1. Copper-layer connectivity only: top/bottom copper plus plated holes. No impedance, trace width, spacing, annular ring, solder mask or silkscreen rule checks, and no replacement for the official LCEDA DRC/ERC.
2. CPL rotation checking depends on a PCB component-pose source (`components.json`). When an older fabrication package lacks the file, the tool degrades to comparing reference designators only and does not check rotation or position.
3. IPC dimensions of through-hole pads and PCB pad sizes do not use exactly the same convention. This version only commits to coordinates and nets, and does not arbitrate size differences.
4. Grid resolution is 0.05 mm; thin necks and residual copper below that scale can sit on the decision boundary. Nearest-flash coverage compensates, but it is not equivalent to exact geometry.
5. Pour and non-rectangular copper modelling is inapplicable on some boards (measured conflict ratio 1.26 on MP4573). When `ARTWORK_MODEL_LOW_CONFIDENCE` appears, artwork findings are advisory only and tape-out still needs a human follow-up; it must not be read as “passed”.
6. IPC-356 is a test-point file and pins on plane nets frequently have no test point (the multi-layer control board covers only 76.9%). Below 100% coverage only the intersection is reconciled; opens on uncovered pins cannot be proven from the IPC side and rely on artwork.
7. So far three real 2-layer projects (1 PASS, 2 PASS_WITH_WARNINGS) and ten multilayer sample projects (6 × 4-layer, 2 × 6-layer, 2 × 8-layer; 9 PASS_WITH_WARNINGS, 1 source-side difference) have been tried. The sample is still small, so generalization is limited.
8. Multilayer boards use the assumption “through-holes connect all copper layers”: inner copper is modelled, but blind vias, buried vias and back drilling are not. Boards with more than two copper layers raise `STACKUP_MULTILAYER_ASSUMPTION` (warn); if the board actually has blind/buried vias, the cross-layer verdict needs manual review.
9. Via test points are recognised by the `VIA` reference-designator prefix, which relies on exporter naming habits. A different naming scheme can cause them to be compared as ordinary pins.

## 8. CLI arguments and exit codes

```bash
python -m signoff --help
```

| Subcommand | Purpose | Needs the EDA CLI |
| --- | --- | --- |
| `collect` | Copy the project, drive the LCEDA Pro CLI once per artifact, write the manifest | Yes |
| `check` | Run sign-off against a fabrication package; given a project path it collects first | No, when the target is a package |
| `selftest` | Offline run against the bundled real sample | No |
| `benchmark` | Defect-injection benchmark reporting recall, false positives and timing | No |
| `batch` | Batch sign-off: find every package under a directory, judge each and write a summary table | No |
| `explain` | Look up what a finding code means, for one code or all of them | No |

| Subcommand | Argument | Description |
| --- | --- | --- |
| `collect` | `project` | Project path (a `.eprj3` file, or a directory containing it) |
| | `--out` | Output root, default `out/signoff` |
| | `--cli` | LCEDA Pro CLI path; defaults to the `LCEDA_CLI` environment variable and `C:\Program Files\lceda-pro\lceda-pro.exe` |
| | `--no-copy` | Do not copy the project; open the original read-only |
| | `--keep-work` | Keep the temporary `_work` directory (kept by default) |
| `check` | `target` | Project path, or an already exported `package` directory |
| | `--out` | Output directory; defaults to `report/` inside the export directory |
| | `--no-artwork` | Skip Gerber connectivity reconstruction and do source-side reconciliation only |
| | `--resolution` | Artwork raster resolution in mm (default 0.05); use 0.025 to re-check a suspected short on dense boards |

`batch` and MCP `signoff_check_package` accept the same `resolution` / `resolution_mm` argument.
| | `--limit` | Maximum findings printed to the terminal, default 30 |
| | `--json` | Also print JSON details |
| `--strict` | Strict mode: warnings also exit with code 2, for zero-warning pipeline gates |
| `--bundle` | Also build an offline evidence bundle zip: report artifacts + locator images + one-page PDF + original fabrication package + a SHA256 manifest |
| `selftest` | `--out` | Report output directory; defaults to a directory next to the sample |
| `benchmark` | `target` | Fabrication package directory; defaults to the bundled sample |
| `batch` | `root` | Directory containing several packages (a single package also works) |
| | `--out` | Output root for the summary and per-board reports, default `out/batch` |
| | `--strict` | Strict mode: any warning makes the whole batch fail |
| `explain` | `code` | Finding code such as `ARTWORK_SHORT`; omit to list all |
| | `--json` | Print JSON |
| | `--out` | Output directory for `benchmark.json` and `benchmark.md` |
| | `--kinds` | Run only the specified mutant kinds |

| Exit code | Meaning |
| --- | --- |
| 0 | Pass: verdict is `PASS` or `PASS_WITH_WARNINGS`; successful `selftest` and `collect` also return 0 |
| 2 | Fail: an error or blocker exists and the verdict is `FAIL`; `benchmark` also returns 2 when recall drops below 80% or the clean board has an error |
| 3 | Unknown: the verdict is `UNKNOWN`, normally because the sign-off pipeline raised; the report carries `SIGNOFF_CRASH` and the traceback |
| 1 | Tool-level error: missing project, missing CLI, export timeout and similar; currently surfaces as a Python traceback |

## 9. Fabrication package and report artifacts

The `package/` directory produced by `collect`:

| File | Content | Purpose | Required |
| --- | --- | --- | --- |
| `gerber.zip` | All Gerber layers plus Excellon drill data | S3 physical reconstruction | Required |
| `ipc356a.txt` | IPC-D-356A per-pad records | S2.5 cross-check, sampling anchors | Required |
| `pads.json` | PCB pads (coordinates, layer, net, size, drill size) | S2 | Required |
| `sch_netlist.asc` | Schematic netlist (PADS format) | S1 | Required |
| `cpl.csv` | Pick-and-place coordinates (UTF-16LE with BOM) | S4 | Required |
| `bom.csv` | Bill of materials (UTF-16LE with BOM) | S4 | Required |
| `stackup.json` | Layer stackup (unit: mil) | S4 process check | Required |
| `components.json` | PCB component poses (position, rotation, side, footprint) | S4 pick-and-place reconciliation | Optional; absence triggers degraded mode |
| `sch_netlist.json` | Raw schematic netlist JSON | Archive, manual review | Optional |
| `pcb_info.json` | PCB document info (board name, UUID, open/ready state) | Archive, troubleshooting | Optional |

The same output directory also holds `manifest.json` (path, size, SHA256, per-step export timing and warnings for every artifact) and `project/` (the project copy).

Report artifacts written by `check`:

| File | Content |
| --- | --- |
| `report.json` | Verdict, scale statistics, every finding (code, severity, refdes, pin, coordinates, message, evidence), input file hashes, per-stage timing |
| `report.md` | The same content, human-readable |
| `index.html` | Single-file report: verdict badge, scale, findings, locator images, input hash table |
| `signoff.pdf` | One-page A4 sign-off sheet: verdict badge, scale, board image, findings, locator images and input SHA256, ready to print and file |
| `board.png` | Board evidence image: top red, bottom blue, both purple; pads with copper green, without copper grey, findings red rings |
| `crops/` | Zoomed locator image per blocker/error: 3 mm window centred on the finding, 4x the native grid; copper recoloured by net (green = same net, magenta = shorted copper), pad centres coloured by same/different net and labelled with refdes.pin plus the net name; embedded in `index.html` |

An `index.html` report (FAIL after injecting a bridge) looks like this — findings table followed by one locator image per finding:

![HTML report: findings table and locator images](docs/assets/report-crops.png)

## 10. MCP server

`signoff_mcp.py` exposes a local stdio MCP server named `tapeout-signoff`, so MCP-capable hosts (Claude Code, Cursor, ...) can call tape-out sign-off directly.

```powershell
.venv\Scripts\python.exe signoff_mcp.py --allowed-root "<approved project root>" --out-root "out\mcp"
```

`--allowed-root` can be repeated; the `EDA_MCP_ALLOWED_ROOTS` environment variable (a JSON string array) works as well. `--cli` points at the LCEDA Pro CLI.

| Tool | Purpose | Writes |
| --- | --- | --- |
| `signoff_check_package` | Offline sign-off against an exported package; artwork reconstruction can be disabled | Reports only, under `--out-root` |
| `signoff_collect` | Drive the LCEDA Pro CLI to export a package | Package under `--out-root`; never back into the project |
| `signoff_benchmark` | Run the defect-injection benchmark, optionally filtered by mutant kind | Reports only, under `--out-root` |
| `signoff_batch` | Recursively judge every package under a directory and write `batch-summary.json/markdown` | Report only, writes inside `--out-root` |
| `signoff_explain_codes` | Look up the meaning of a finding code | Nothing |

Boundaries: reads are limited to real paths under `--allowed-root`, writes to `--out-root`; any path segment that is a symlink or directory junction is rejected; failures return `{"ok": false, "error": "<actionable message>"}` instead of throwing at the host. Verdict logic is reused from the CLI; the MCP layer does not duplicate rules.

```json
{
  "mcpServers": {
    "tapeout-signoff": {
      "command": "C:\\path\\to\\repo\\.venv\\Scripts\\python.exe",
      "args": ["C:\\path\\to\\repo\\signoff_mcp.py", "--allowed-root", "C:\\path\\to\\approved-boards"]
    }
  }
}
```

### 10.1 Protocol-level call and host integration

`demo/mcp_client_demo.py` uses a standard MCP client (the `mcp` package, stdio + JSON-RPC) to start the server, list tools and run one real sign-off. The demo depends on no model vendor and shows that the tool side only relies on the MCP protocol.

`integrations/` ships ready-to-edit configs for Claude Desktop, Cursor and VS Code, plus the shared conventions: see [host integration](integrations/README.md).

### 10.2 Multi-vendor model integration

`demo/multivendor_demo.py` lets a model decide which tool to call and with what arguments, then report based on what the tool returns. The adapters cover four API shapes:

| `--provider` | API shape | Credentials |
| --- | --- | --- |
| `deepseek` | OpenAI-compatible `/chat/completions` | `OPENAI_API_KEY`, `OPENAI_BASE_URL` |
| `openai` | OpenAI official or any compatible gateway | Same as above |
| `doubao` / `kimi` / `glm` / `qwen` | Volcengine Ark OpenAI-compatible `/chat/completions` | `ARK_API_KEY` |
| `anthropic` | Messages API `/v1/messages` (different tool-call protocol, adapted separately) | `ANTHROPIC_API_KEY` |

```powershell
python demo\mcp_client_demo.py
python demo\multivendor_demo.py --provider deepseek --model deepseek-flash
python demo\multivendor_demo.py --provider doubao --model doubao-seed-2-1-lite-260915
```

The script writes the whole conversation to `out/demo/multivendor/<provider>-<timestamp>.md` — model name, tool names, arguments, tool-return summaries and the model's conclusion — as the raw record of a real call. Desensitized copies are committed under `docs/evidence/multivendor/`:

| Record | Vendor and model | What the model did on its own |
| --- | --- | --- |
| [deepseek-20261207-231908.md](docs/evidence/multivendor/deepseek-20261207-231908.md) | DeepSeek `deepseek-flash` | Called `signoff_check_package`, then called `signoff_explain_codes` to verify the meaning of finding codes, and noted that PASS is not proof the electrical design is correct |
| [doubao-20261207-232105.md](docs/evidence/multivendor/doubao-20261207-232105.md) | Doubao `doubao-seed-2-1-lite-260915` | Picked `signoff_check_package` itself, passed `with_artwork=true`, and reported the 0-finding result from the returned `counts` |

Neither model was told the tool name or the argument schema; each picked from the tool list. The verdict logic in `signoff/` and the MCP server are untouched. The protocol-level call record, independent of any model vendor, is in [docs/evidence/mcp-client.txt](docs/evidence/mcp-client.txt).

## 11. Integration with LCEDA Pro

### 11.1 Public export APIs only

The export scripts under `signoff/js/` call only public extension APIs of LCEDA Pro: `pcb_ManufactureData.getGerberFile`, `getPickAndPlaceFile`, `getBomFile`, `getIpcD356AFile`, `sch_ManufactureData.getNetlistFile`, `pcb_PrimitivePad`, `pcb_PrimitiveComponent`, `pcb_Layer.getStackup`, `sys_FileSystem.saveFileToFileSystem`. All of these are local client capabilities — no private build service and no cloud service — so the pipeline reproduces on any Windows machine with LCEDA Pro installed.

### 11.2 Pitfalls found in practice

| Pitfall | Symptom | Correct approach |
| --- | --- | --- |
| One artifact per invoke | Batch export hits `REQUEST_TIMEOUT` and loses all results | Invoke once per artifact and retry only that step on failure |
| `pcb_*` requires the PCB document to be active | Hangs until timeout when the current document is a schematic | Call `openDocument(pcbUuid)`, then `waitForDocumentReady` |
| Extension permission | Without `--ext-uuid eda`, `saveFileToFileSystem` is blocked by external-interaction permissions | Always pass `--ext-uuid eda` |
| Export APIs return a File object | Assuming a path and writing to disk silently produces nothing | Call `eda.sys_FileSystem.saveFileToFileSystem(absolutePath, file)` |
| Schematic netlist | `sch_Netlist.getNetlist()` returns empty nets | Use `sch_ManufactureData.getNetlistFile(name, 'PADS')` to export a PADS netlist |
| Stackup units | Stackup values look like millimetres but are mils | Read the `unit` field and convert mils by 0.0254 |
| `--timeout` expiry | A timeout does not interrupt the running JS | Probe the session before deciding whether to reopen or continue |
| Leftover headless `lceda-pro` processes hold the single-instance lock | The next `open`/`invoke` spins until `REQUEST_TIMEOUT`, which looks like "the project is too big" | The export pipeline terminates the processes it spawned (PID diff); if it still fails, the error names the leftover count and the command to close them |

## 12. Competition checklist

| Requirement | How this repository meets it |
| --- | --- |
| Standalone public repository | The repository contains only the tape-out sign-off tool (`signoff/`, `signoff_mcp.py`, tests, docs, `demo/`), with no other product code |
| Commit history | Committed in milestones: export pipeline, artwork reconstruction, topology comparison, defect-injection benchmark, docs and demo scripts; every step is reproducible with a command |
| At least 3 runnable cases | 205 unit tests; plus the `selftest`, `check` and `benchmark` offline commands and the `demo/run_demo.ps1` script |
| Real I/O | Three real LCEDA Pro projects exported and judged (results in section 5); the real CH224K fabrication package is bundled for offline reproduction |
| Error handling | Missing fabrication file → `SIGNOFF_CRASH` (blocker) with exit code 2, report still written; missing project path → exit code 1, distinct from “board is bad” |
| Known limitations | Section 7 lists them: copper-connectivity scope, gated downgrade, IPC coverage shortfall, blind/buried vias unmodelled |
| Hashtags | `#嘉立创EDA AI生态热身赛` `#嘉立创EDA CLI API AI硬件开发工具生态热身赛` |

Related documents: [evaluation summary](docs/evaluation.md), [CI notes](docs/ci.md), [review-period rerun log](docs/results.md), [usage guide](docs/usage.en.md), [usage manual (Chinese)](docs/usage.md), [design and implementation](docs/tapeout-signoff.md), [acceptance table](docs/acceptance.md), [benchmark details](docs/benchmark.md), [multi-vendor evidence](docs/evidence/README.md), [changelog](CHANGELOG.md) — the README and usage guide have English versions; the deep design docs are in Chinese.

## 13. License

[MIT License](LICENSE). Third-party materials, user manuals and drawings are not automatically covered by this project's license.
