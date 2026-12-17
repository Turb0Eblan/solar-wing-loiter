# solar-wing-loiter

A small flying wing circles its take-off point in ArduPilot **LOITER**. Solar panels on the wing charge the battery
through a buck MPPT. The MPPT is driven by the **hybrid Beluga Whale Optimisation (HBWO)** algorithm, and the
autopilot is ArduPilot's PID with an added **model-free adaptive control (MFAC)** term.
The app answers four questions:

1. **How long does the aircraft stay up** in this mode, with and without solar charging?
2. **How well does each MPPT algorithm track the panels** when the wing banks and the pod throws a shadow?
3. **How well does the autopilot hold the circle** in wind, gusts, a payload change, a cloud or damaged elevons?
4. **Which solar panels are worth buying, how many, and what do they cost?**

The visual style is a black-and-white technical cutaway, with the live formula on top and synchronised instruments.

![animation](docs/animation.png)

## Run

```bash
pip install -r requirements.txt      # numpy, matplotlib
python main.py
```

The interface is in **English or Russian**: the selector is in the top right corner (bottom right in the browser
version), and the choice is remembered. Both versions use one dictionary, `solarwing/lang_ru.json`.

On macOS you can double-click `Start Solar Wing.command` instead. The first start creates its own Python environment.

`web/index.html` is a stand-alone browser version of the animation that needs no Python. It contains the default run.
To rebuild it with your own parameters (saved from the app with Parameters → Save):

```bash
python tools/export_web.py my_params.json
```

## Pages

| Page | What it shows |
|---|---|
| Animation | Shows the loiter from above (with the other autopilot as a ghost), the wing cutaway with energy flow, the panel P(V) curve with the HBWO population ("belugas"), the MFAC terms, five gauges, flight time, and a timeline of the detailed window. |
| Stabilisation | The fuzzy pilot of my bachelor coursework (СРС1 ИСУТП, `PlaneFuzzy.fis`) flies the wing in the vertical plane. The page shows a side view with γ, α and θ, the live Mamdani chain (fuzzification of the four inputs, the rules that fire, aggregation and the centroid) and instruments. It compares the file as submitted, a corrected version and ArduPilot FBWA hands-off over five scenarios. A review of the coursework is in [docs/fuzzy_pilot_review.md](docs/fuzzy_pilot_review.md). |
| Results | Shows battery state over the whole flight, flight time for every case, the loiter track, altitude and airspeed (PID vs MFAC), and harvested power per tracker. The "Flight time vs take-off hour" button runs a sweep. |
| Panels | Finds the best model and number of panels. Every model of a catalogue (`solarwing/panels.py`) is laid out on the real wing outline, wired in every way the MPPT board accepts and flown. Shows flight time, gain, price and price per extra minute. You can choose the MPPT board type and set a budget. |
| Parameters | Lists every input with its unit and source. Estimates are marked. You can save and load parameters as JSON. Also shows the mass budget from the purchase list. |
| Compare | Compares all cases (★ best, red worst), the autopilot cost terms next to the MR2 reference numbers, and the MPPT tracking efficiency. |
| Report | A plain-text calculation log with every formula and value. Can be exported as TXT, and the window time series as CSV. |

## The aircraft (from the purchase list)

| Part | Model | Mass |
|---|---|---|
| Airframe | DW Hobby E05 Rainbow V2 flying wing, 0.81 m span, two elevons, no rudder | |
| Pod | 3D-printed pod, 124 × 280 × 98 mm | |
| Motor / prop / ESC | MM1404 2900 KV, 5030, 10 A ESC | |
| Flight controller | Pixhawk 2.4.8 + M8N GPS, HotRC F-10A receiver | |
| Battery | LiPo 3S 11.1 V 2200 mAh | |
| Solar | 4 × 70 × 70 mm 0.55 W panels + 4 A buck MPPT | 54 g |
| **Total** | | **586 g** (532 g without solar parts) |

Masses, wing area (0.156 m², measured on the STL planform) and prices are listed with their sources on the Parameters page.

## Models

* **Sun:** NOAA solar position and Meinel clear-sky irradiance for Almaty (43.24° N, 850 m). The panels are tilted with the aircraft's attitude, and the pod casts a shadow on the panels.
* **PV:** a single-diode model per panel, connected in series with bypass diodes, with cell temperature. The P(V) curve gets several peaks when the panels are lit unevenly.
* **MPPT** (MR1, Kothapalli & Sundar Rajan 2025):
  * BWO exploration (eq. 20), Lévy-flight exploitation (eq. 21–23) and whale fall (eq. 24–26).
  * HBWO adds an opposition / logistic-chaos hybrid start (eq. 27–31, α = 0.5, β = 0.8, μ = 4).
  * PSO and P&O are run on the same light for comparison.
  * The swarm trackers search first, then hold with fine P&O, and search again only after a sudden change in power.
  * The search window starts at V_bat + headroom, because a buck converter cannot charge the 3S pack below that voltage.
* **Aircraft:** 6-DOF-lite flight dynamics with a lift/drag polar, elevon effectiveness, and a motor/propeller torque balance on the 3S pack.
* **Autopilot:** ported from ArduPlane 4.6.
  * Loiter guidance from `AP_L1_Control::update_loiter` (NAVL1_PERIOD 17, WP_LOITER_RAD 60 m).
  * TECS at 10 Hz with underspeed protection.
  * Roll and pitch rate loops (FF + P + I).
* **MFAC** (MR2, Baldi et al.):
  * Partial-form dynamic linearisation (L_y = 2, L_u = 1), estimation eq. 27, reset eq. 28, control eq. 29.
  * Added as u = u_PID + σ·u_MFAC on roll, pitch, TECS-throttle and TECS-pitch. There is no side-slip loop because the wing has no rudder.
  * ρ and λ per loop were tuned with `tools/tune_mfac.py`.
* **Disturbances:** mean wind with a slowly turning direction, Dryden turbulence, a 1 − cos gust, a payload change, a cloud, and optional elevon damage.

A detailed window of 240 s is flown at 100 Hz. Endurance is then integrated over the whole flight down to the reserve.
The load for the endurance is the mean of six windows: three turbulence records, each flown as it is and mirrored. A single
window is not enough, because its slow updraughts and downdraughts shift the mean power by about ±4 W. The average of a
mirrored pair repeats within about ±0.5 W.

## Results with the default parameters

Default conditions: 21 June, take-off at 11:00, Almaty, wind 4 m/s, reserve 20 %.

| Case | Mass | Flight time |
|---|---|---|
| No solar parts | 532 g | 38.7 min (PID), 38.6 min (PID + MFAC) |
| Panels fitted, MPPT off | 586 g | 35.3 min |
| Purchased panels + any MPPT | 586 g | 36.9–37.2 min (≈ 0.95 Wh from the sun) |
| To buy: 8 strips of SunPower C60 + step-up MPPT | 579 g | 43.5 min (HBWO), 44.2 min (P&O) |

What the numbers say:

* **The four purchased panels do not pay for their own mass.** The extra 54 g costs about 2.9 W of cruise power, while the panels give about 1.5 W on average. The wing flies about 1.7 min shorter than with no solar parts at all.
* **Only the SunPower C60 cells pay off** (Panels page, 12 entries in the catalogue). The best set is 8 strips, each a third of a cell (125 × 42 mm), in series: +4.8 min for about 11 000 KZT with a step-up MPPT board. Ten strips fit on the wing but are worse, because the pod shades the two next to it.
* **With the purchased step-down board no set in the catalogue pays off.** The nearest is 6 PowerFilm MPT6-75 films, 0.3 min short of the flight without panels.
* **More panels is not better.** With ordinary small panels every extra pair shortens the flight.
* **The gain depends on the season and the hour.** The C60 set helps for take-offs from 9:00 to 15:00 in June, gives about 0.6 min at the equinoxes and loses 2 min in December.
* **What is estimated in the panel choice:** the mass of a laminated C60 strip, the mass of the TZT, SM531K and MPT6-150 panels, and the step-up board (20 g, 85 %, 7 000 KZT). With strips 1.5 times heavier, a 40 g board and 75 % efficiency together the gain falls to 0.8 min. Prices are for single pieces without delivery at 460 KZT/USD; the C60 cells are sold in packs of ten, so the real purchase is about 21 000 KZT.
* **MPPT at noon:** with the sun high, the P(V) curve has one peak and all trackers reach 90–92 % of the available power. P&O is as good as the swarm methods here.
* **MPPT with low sun:** the shadow and the bank angle give a curve with several peaks, and the swarm methods pull ahead. At an 08:00 take-off, HBWO tracks 78 %, PSO 81 % and P&O 70 %. At 18:00, HBWO tracks 81 %, PSO 72 % and P&O 53 %.
* **MFAC vs plain PID** over the detailed window:
  * The tracking cost is about 45–50 % lower.
  * Altitude RMS goes from 1.75 m to 1.2 m.
  * Control effort is the same.
  * Power is 0.1–0.3 W higher.
  * In calm air with no disturbances MFAC brings nothing.
* **ESC check:** at full throttle on a full 3S pack the 5030 prop draws about 15 A, but the ESC is rated 10 A. Set `THR_MAX` to about 76 % or less, or use a smaller prop.

These results come from a simulation. The airframe polar, propeller, panel and battery values that are estimated rather than measured are marked as such on the Parameters page. They should be checked against flight logs.

## Fuzzy pilot (bachelor coursework)

The Mamdani system has 4 inputs: angle of attack, path angle to the horizon, vertical speed, and disturbance in points. It has 2 outputs: pitch correction and rate. `solarwing/fuzzy.py` reads the original MATLAB `.fis` and reproduces the report's test 2 exactly (6.92 / 1.98).

The review lists ten errors in the `.fis` and ten in the text. The main ones:
* The vertical-speed terms leave 3–5 m/s uncovered.
* Only 188 of the 375 input combinations have a rule.
* Rules pull the nose up at a high angle of attack while sinking (+6.9° at α 22°).

`data/PlaneFuzzy_corrected.fis` fixes these and opens in MATLAB.

In flight on the Rainbow model, both versions hold the path (RMS γ 3–6°), while FBWA hands-off with a fixed throttle stalls in turbulence. The corrected version drifts less in altitude: 4–10 m against 7–17 m.

## Repository

```
main.py                    start the app
solarwing/params.py        all inputs, with sources; mass budget
solarwing/layout.py        wing outline and packing of panels on it
solarwing/panels.py        panel catalogue and the choice of model, number and wiring
solarwing/sun.py           sun position, clear sky, panel light and shadow
solarwing/pv.py            single-diode panel and string
solarwing/mppt.py          P&O, PSO, BWO, HBWO
solarwing/aircraft.py      airframe, propeller, battery
solarwing/wind.py          wind, Dryden turbulence, gust
solarwing/autopilot.py     L1 loiter, TECS, rate loops, MFAC hook
solarwing/mfac.py          MFAC (MR2)
solarwing/sim.py           flight simulation, endurance, all cases
solarwing/fuzzy.py         Mamdani inference that reads MATLAB .fis files
solarwing/stab.py          fuzzy pilot: corrected rule base, vertical-plane flights
data/PlaneFuzzy_*.fis      the coursework file as submitted and the corrected one
solarwing/ui_*.py, view.py the Tk interface
solarwing/i18n.py, lang_ru.json  interface language (English / Russian)
tools/tune_mfac.py         grid tuning of MFAC ρ, λ
tools/pack_panels.py       recomputes data/panel_layouts.json for the catalogue
tools/export_web.py        builds web/index.html
```

## Sources

* MR1: HBWO MPPT. Kothapalli & Sundar Rajan, hybrid beluga whale optimisation for PV MPPT, 2025.
* MR2: adaptive ArduPilot autopilot with MFAC. Baldi et al., IEEE two-column paper.
* ArduPilot ArduPlane 4.6 source: `AP_L1_Control`, `AP_TECS`, `AP_RollController`, `AP_PitchController`, parameter defaults.
* DW Hobby E05 Rainbow V2 specifications (seller listing). Component data sheets are linked from the purchase list.
* Panel data and prices (December 2026): voltaicsystems.com, powerfilmsolar.com, digikey.com (ANYSOLAR SM531K10TFS), tindie.com (SunPower C60 cells).
* NOAA solar position algorithm; Meinel clear-sky model.
