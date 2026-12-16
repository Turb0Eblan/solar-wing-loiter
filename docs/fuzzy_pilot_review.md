# Fuzzy pilot of the bachelor coursework: review

Source: «Применение нечеткой логики для создания имитационной модели управляющих действий летчика»
(СРС1, ИСУТП, 2024) and its MATLAB file `PlaneFuzzy.fis`. The file is kept unchanged as
`data/PlaneFuzzy_original.fis`. The corrected system is `data/PlaneFuzzy_corrected.fis`; it opens in the MATLAB
Fuzzy Logic Designer.

The system is Mamdani with min / max / centroid. It has four inputs and two outputs:

| | |
|---|---|
| Inputs | angle of attack α (±30°), path to the horizon γ (±30°), vertical speed (±10 m/s), disturbance (0–10 points) |
| Outputs | pitch correction Δθ (±10°), rate of change (±5 °/s) |

`solarwing/fuzzy.py` reads the file and evaluates it in the same way as the toolbox. Its results against the report:

| Case | Inputs [α, γ, vz, d] | In the report | `.fis` evaluated here |
|---|---|---|---|
| Test 2 | [10, −7, −8, 5] | 6.92 / 1.98 | **6.92 / 1.98** (exact) |
| Test 1 | [−5, 4, 4, 5] | −3.14 / −1.54 | −3.47 / −1.64 |

Test 1 does not reproduce exactly. The reason is error 1 below: at 4 m/s almost no rule fires, so a small change in
one term (the PS width 0.862353722091383 differs from the others) moves the result.

## Errors in the fuzzy system

1. **The vertical-speed terms do not match the text.** Section 2.1 puts NS at −6…−2 m/s and PS at 2…6 m/s. The file
   centres NS and PS at ±2.1 m/s and starts NB and PB at ±5.8 m/s. Speeds of 3–5 m/s therefore belong to no term:
   at 4 m/s, μ_PS = 0.09 and μ_Z = 0.03. In test 1 every rule fires at w ≤ 0.09.
2. **Half the input combinations have no rule.** The file covers 188 of the 5 × 5 × 5 × 3 = 375 combinations.
   Where no rule fires, the toolbox returns the middle of the range (0), so the pilot does nothing.
3. **Stall.** Rules #11–16 (α PS or PB, γ NB, vz NB → Δθ PB) pull the nose up at a high angle of attack when
   the aircraft sinks. This deepens a stall, which is the spin that section 4.2 says the rules must avoid.
   Spot check α 22°, γ −10°, vz −6 m/s: the file gives Δθ = **+6.9°** (pull up).
4. **Missing wind levels.** For (α PS, γ Z, vz Z) and (α PB, γ Z, vz Z) there are rules for weak wind only. With
   α 10°, level flight and wind 8, the remaining rules give **+1.8°**, again pulling up at a high α.
5. **The moderate disturbance term changes nothing.** It always repeats the weak term, so "the stronger the wind, the faster
   the reaction" (section 4.2) holds only for the strong term.
6. **Some rules are not monotonic.** (α Z, γ NS, vz Z) → PB, but (α Z, γ NS, vz NS) → PS: descending faster gives a
   smaller correction.
7. **Duplicate rules:** 7 = 8, and 44–46 = 59–61.
8. **The γ terms are a copy of the α terms,** although section 2.1 gives γ other bounds (Z −5…5°, NB below −15°).
   The α terms do not follow the pilots' survey either: the survey gives Z = 1 over −5…5°, and the Gauss term gives 0.5 at ±5°.
9. **The angle of attack is compared with 0.** Level flight needs a positive trim angle of attack (5.6° for the
   Rainbow, about 3–5° for most aircraft). So the controller reads normal level flight as "α PS" and pushes the
   nose down.
10. **Cosmetic.** The output names are misspelt (`Уол_Тангажа`, `Скороть_изменения`). The γ and vz terms are stored in the order
    NB, NS, PB, Z, PS. This works, because the rules use the same indices, but it is easy to misread.

## Errors in the report text

1. Tables 1 and 2: the column "−15" appears twice; the second should be −10.
2. Section 2.1, angle of attack: «Малый (NS): от −20° до 5°» should read «до −5°».
3. Test 1: the text says the angle of attack is 5°, but figure 12 and the input are −5°. The text also calls a
   disturbance of 5 «небольшое», although 5 is the moderate term (PM).
4. «уменьшения угла эйлеронов», «повернуть элерон»: pitch is controlled by the elevator (руль высоты). Ailerons
   (элероны) control roll.
5. Sensors (section 1.1):
   * The angle of attack is measured by an angle-of-attack vane (датчик угла атаки), not by the vertical gyro (гировертикаль) or the INS.
   * The vertical gyro gives pitch and roll.
   * The path angle γ is computed from the velocity vector (GPS/INS, γ = asin(vz/V)). Gyros only measure angular rates.
6. The fuzzification example speaks of «угол тангажа» as an input, but pitch is not an input of the system.
7. γ and the vertical speed are not independent, because vz = V·sin γ. Many rule combinations are physically
   impossible, for example γ PB with vz NB. Test 2 also needs V ≈ 66 m/s for vz = −8 m/s at γ = −7°.
8. The conclusion mentions Simulink runs, gusts, response time and oscillations, but the work contains only static
   Rule Viewer evaluations. The control target also changes: the title and introduction say pitch angle, the conclusion
   says «углом атаки и горизонтом».
9. Figure numbers skip 2 and 5.
10. The survey answers of expert 2 for NB are not convex: −10° and −5° are marked, −15° is not. They should have been
    checked before averaging.

## What the corrected system changes

`solarwing/stab.py`, `build_corrected` keeps the variables, ranges, the Gauss shapes and the coursework's own
control logic. It changes the following:

* The vertical-speed terms are centred at −8 / −4 / 0 / 4 / 8 m/s, as section 2.1 defines them.
* The rule base is complete: 375 rules, built from one law.
  * The law is s = −(γ_term + vz_term) − 0.5·α_term, rounded toward zero to NB…PB.
  * This reproduces the original's answers where the original is consistent.
* Stall protection:
  * α PB gives at most NS (nose down).
  * α PS gives at most PS.
* The rate output depends on the wind: weak wind gives PS, strong wind gives PB, and moderate wind gives a rate by |Δθ|. The rate takes the sign of Δθ.
* The duplicate rules are removed.
* The aircraft feeds α relative to its trim angle of attack.

## Spot checks (Δθ / rate)

| Inputs [α, γ, vz, d] | as submitted | corrected |
|---|---|---|
| Test 1 [−5, 4, 4, 5] | −3.47 / −1.64 | −3.03 / −1.70 |
| Test 2 [10, −7, −8, 5] | +6.92 / +1.98 | +2.99 / +1.33 (α PS limits the pull-up) |
| Climb 4 m/s, level path, calm [0, 0, 4, 1] | −1.21 / −0.23 | −2.90 / −1.33 |
| Near stall, sinking [22, −10, −6, 5] | **+6.89** / +2.32 | −2.53 / −1.25 |
| α 10°, level, wind 8 [10, 0, 0, 8] | +1.80 / 0.00 | −0.14 / 0.00 |

## In flight

The Stabilisation page flies both systems on the Rainbow wing in the vertical plane, with the motor at cruise
throttle as in the coursework. It also flies ArduPilot FBWA with the stick centred, which holds pitch but not the
path. Each run lasts 30 s, with the turbulence σ set to 0.2 m/s per disturbance point.

* **Both fuzzy pilots stabilise the path.** RMS γ is 3–6° in all scenarios, and α stays below the stall angle.
* **FBWA hands-off drifts.** With pitch held and the throttle fixed, it loses speed in turbulence and spends 7–9 s above the stall angle in 4 of the 5 scenarios.
* **The corrected system is only slightly better in flight.** Altitude drift is 4–10 m against 7–17 m, and RMS γ improves by about 0.3°.
  * The Rainbow wing is statically stable and returns to its trim α within a fraction of a second.
  * So these flights rarely reach the regions where the errors above matter: high α, uncovered combinations, 3–5 m/s.
  * The spot checks show those regions directly.

The rate output is mapped to the small wing with a scale of 4 (an assumption, editable in Parameters). The terms
come from An-2 pilots and are used unchanged on a 0.8 m wing.
