# Camera mapping tests

`studio/js/mapper.js` finds LED positions in camera recordings. The controller flashes a short code on the lights. One camera position gives a flat map. More camera positions give a 3D map.

The test tools use simulated lights and a simulated camera with known positions. They operate independently of LED Studio and do not connect to hardware. Use a recent version of Node.js for the recording tests. Use Python 3 and its standard library for the device selection tests.

| Command | Function |
| --- | --- |
| `python tools/mapper/targets.py` | Tests device and scene selection, LED groups, and changes to setup. It checks that a device map save keeps the positions of other devices. |
| `node tools/mapper/bench.mjs all` | Runs all cases and exits with code 1 if a case fails its limit. Use `geometry`, `flat`, or `round` for one group. Use `seeds=5` for five trials per case. Use `only=tree` to select cases by name. |
| `node tools/mapper/stress.mjs` | Increases one test condition at a time until the decoder fails. Conditions include camera motion, noise, distance, glare, reflections, low frame rates, and light response delays. |
| `node tools/mapper/look.mjs curtain 100 rough 2` | Analyzes one recording. It compares frame corrections with simulated camera motion and identifies position errors. |
| `node tools/mapper/walk.mjs dome 80 phone 4 90 1` | Analyzes one series of recordings. It reports the passes, calculated camera positions, and error. |
| `node tools/mapper/lit.mjs scene=tree parts=200 seeds=10 size=2` | Simulates a hand-held camera in a bright room with background objects. The test uses the same recording limits and expected code time as the phone. Set `reader=tools/mapper/saved/...` to compare decoders. |
| `node tools/mapper/steady.mjs map-passes` | Recalculates 3D maps from the first two, three, four, or more passes in each saved session. It reports fit, calculation time, and LED movement between maps. Set `solver=tools/mapper/saved/...` to compare solvers. |
| `node tools/mapper/recording.mjs` | Tests missing recorder events, stalled playback, cleanup, and a second attempt with the same recording and one flash sequence. |

`sim.mjs` simulates these lights.

- Window strip and lights along a roof edge
- Light curtain and patio bulbs
- Light net on a shrub and a string around a bush
- Light string on a tree and an open wire cone tree

The simulated camera adds blur, LED glare, noise, hand motion, exposure changes, and frames during flash transitions. Test scenes can add light response delays, ground reflections, street lamps, televisions, and moving cars. Solid objects can hide LEDs behind them.

The test includes three camera profiles. `EASY` uses a tripod in the dark. `PHONE` simulates a standard hand-held phone. `ROUGH` adds more camera motion, a low frame rate, and background objects.

## Map calculation

1. **Flash code.** Each LED position has a number. For each bit, one step turns on the LEDs with that bit set. The next step turns on the other LEDs. A pixel that is brighter in the first step has that bit set. The bits give the LED number. Each bit step lights about half the LEDs to keep the exposure stable. A 7-bit white code for 100 LEDs has 14 bit steps. With synchronization flashes, it takes approximately 10 seconds. The initial on, off, on, off sequence aligns the recording with the flash steps.
2. **Recording decoder (`readFilm`).** The decoder finds pixels that flash and aligns the recording with the steps. It uses the all-on frame to correct camera motion. A correctly aligned frame places lit pixels within the lit area of the all-on frame. The decoder keeps pixels that follow the synchronization sequence. It reads the LED number at each pixel. It groups bright pixels with the same number to find each LED position.
3. **Flat map (`flatMap`).** One camera view gives the 2D coordinates for the flat map.
4. **3D map (`solve3d`).** Lines of sight from multiple views meet at an LED position. The solver tests possible camera paths because it has no measured camera positions. It adjusts the camera and LED positions for each path and selects the best fit. When passes share sufficient LEDs, it can add one pass at a time. See [3D map from multiple passes](#3d-map-from-multiple-passes). The solver puts an LED from only one view on its line of sight.

## Simulation results from December 2026

The single-pass tests used three recordings per case. Measurements use pixels of an image 480 pixels wide.

| Camera | Visible LEDs found | Typical position error | Large position errors |
| --- | --- | --- | --- |
| Tripod in the dark | 100% | 0.2 px | None |
| Standard hand-held phone | 95 to 100% | 0.2 to 0.6 px (1.1 px for an LED with a smear as long as a curtain drop) | 0 to 4 per 100 LEDs |
| Rough profile with a television, a car, and a reflection | 85 to 100% | 0.2 to 0.9 px | Up to 10 per 100 LEDs |

The 3D tests measure position error as a percentage of the light's size.

| Light | Camera positions | Typical error | LEDs within 5% |
| --- | --- | --- | --- |
| String on a tree (100 LEDs) | 4, at 90-degree intervals | 0.6% | 97% |
| String on a tree | 6 | 0.3% (0.5% with `ROUGH`) | 99 to 100% |
| String around a bush (40 LEDs) | 5 | 0.7% (0.9% with `ROUGH`) | 98 to 100% |
| Net on a shrub (80 LEDs, hidden rear side) | 4 | 1.5% (1.7% with `ROUGH`) | 75% |
| Net on a shrub | 6 | 0.6% | 83% |
| Patio bulbs (15 bulbs) | 3, from one side | 2.0% | 100% |
| Open wire cone tree | 4 | 2.4% | 73% |

`stress.mjs` measures where the decoder starts to fail.

| Test condition | Passes at | Fails at |
| --- | --- | --- |
| Camera motion | Motion of 2.5 px in a 480 px image | 4 to 6 px |
| Image noise | 20 of 255 | 30 for a dense light |
| Small light in the image | Strip covers one third of the image width | Strip at one fifth, dense string at one half |
| Loss of focus | LEDs 4 px wide on a strip | 6 px on a strip, 2.5 px on a dense light |
| LED glare and saturation | Twice the standard glare on a dense light, much more on a strip | Five times the standard glare on a dense light |
| Low brightness | One fifth of the standard brightness on a strip | One tenth on a strip, one fifth on a dense light |
| Camera frame rate | 10 to 60 frames per second | None in these tests |
| Uneven light response delay | 0.3 s | 0.4 s, almost one full step |
| Light fade between steps | 0.3 s | None in these tests |
| Ground reflection, television, moving car | All test conditions | None in these tests |

On an open wire cone, front LEDs can overlap rear LEDs in the image. One recording cannot separate approximately one fifth of its LEDs. Three views of a solid object show most LEDs in only one view. The solver can only estimate their depth. These results use simulations. Later tests with a real camera appear below.

## Camera position

- Frame the full light. Keep the phone as stable as possible for the ten-second pass.
- For a 3D map, record from at least four positions around the light. Use six positions for a solid object such as a shrub. Move in the same direction between passes. Set `way` to give the solver the direction. This prevents a mirror image when the light occupies a small part of the frame.
- If you use only two positions, set `turn` to give the solver their angular separation. You can also record from a third position.

## Camera mapping in the Remote

Open the camera mapping command in the Remote settings. The Remote loads `mapview.js` when you open the mapping page. Use HTTPS to give the browser camera access. The server uses a self-signed certificate from `secure.py`. With the default HTTP port 8080, the HTTPS port is 8443. Use `--secure-port` to select a port. Set it to 0 to disable HTTPS.

A phone can show a certificate warning on its first connection. Before you accept the certificate, make sure that the address is correct for your server.

The scene engine in `engine.py` provides these endpoints.

- `GET /api/map` returns details of the LEDs in the scene.
- `POST /api/map/flash` displays the flash steps from the page for the specified times. Playback pauses and resumes after the pass.
- `POST /api/map/save` saves the new map. The server makes a backup of the previous map.

An earlier test mode used simulated lights on the server and the simulated camera from `sim.mjs` in the browser. The project removed this mode before release.

## Flat map from multiple passes

Use more passes if one view does not show all the LEDs. After each pass, the mapping screen shows the total number of LEDs it found. Select **Do another pass**. Move the phone to a position that shows more LEDs.

`stackViews` uses the first image as the flat map. A later pass adds only LEDs with no position in the current map. The mapper uses shared LEDs to align the new pass with the map. It first fits an affine transform, which gives an exact fit for a flat light. It then adjusts each new position with the remaining errors of nearby shared LEDs. A pass with fewer than four shared LEDs contributes only to the 3D map.

Run `node stack.mjs` to test recordings with a missing part of the light in each pass. The test used three seeds with the phone profile. It compared the positions of omitted LEDs with their positions in the original first pass. The LEDs found by the first pass kept their positions. Added LEDs had typical errors of 0.3 to 2 px in a 480 px image. The 95th-percentile error was 1 to 10 px.

Errors increase if new LEDs are far from a small set of shared LEDs. A roof-edge case with 40% of the LEDs beyond the overlap had a typical error of 2.6 px and a maximum of 13 px. Depth also increases the flat map error for views from different angles. The patio bulb case had an error of 16 px. Use a 3D map for lights at different depths.

The page keeps the camera video element attached from startup. It can hide the element between passes. A phone can stop the video if the page removes the element. This caused the image to stop after the first pass in an early phone test.

## Color flash code

Use `flashPlan(parts, { color: true })` for a color flash sequence. Each step uses eight colors. The red, green, and blue channels each carry one bit of the LED number. For 600 LEDs, the color code uses four steps and their complements. A 10-bit white code uses ten steps and their complements. The color sequence takes approximately 7 s instead of 12.5 s, which limits camera motion.

The decoder reads the red, green, and blue channels independently. Tests found equivalent results for the color and white codes at full brightness and 40% brightness. Run `node bench.mjs flat color=1 level=0.4` to test the lower brightness. The color code also works with real recordings. Set the brightness in the mapping screen.

## Pass data

The phone keeps the recording in memory. It decodes the recording when the flash sequence stops. It then releases the recording. The server receives numeric pass data only and has no endpoint to receive a recording or image.

The phone sends the image position and confidence of each LED to `api/map/pass`. Each pass uses approximately 5 to 60 KB. The server saves these results in `map-passes/` next to the scene files. Run `node passes.mjs [out=<folder>] <pass.json> ...` to calculate the map again. If decoding fails, the phone sends the `trace` data and brightness for each frame.

## Results from real recordings

Early tests used simulations. Later tests used a hand-held phone and a string of several hundred LEDs in a bright room. These tests identified problems that the simulations did not show.

### Recording decoder

- **Pass agreement.** `agreeing` uses samples of eight shared LEDs to find a geometric relation between views. The best relation agrees with the largest number of shared LEDs. An LED that fails this check has an incorrect position in at least one pass. `checkViews` classifies each LED. Red means no pass found it. Yellow means a pass found it but another pass has not confirmed it. Green means two passes agree.
- **Detection limits.** With the agreement check, the decoder can accept lower brightness and confidence. It uses `sureFrom` of 0.05 and `faint` of 0.02. This change finds approximately 50% more LEDs in real recordings. The simulation tests show no decrease in performance.
- **Camera motion.** `follow` searches for each frame near the previous frame's position. The total search can reach one sixth of the image width. If decoding fails or the motion is too large, the decoder tries again without `follow`. It keeps the result with more LEDs.
- **Code acceptance.** The simulation limit was 0.7. A correct pass from a real camera can score 0.57. A pass with a missing part of the code scores 0.1 or less. The current limit is 0.45.
- **End of recording.** The phone stops recording 0.3 s after the last white flash. See `plan.filmed`. The last dark step is `spare`. The phone vibrates and hides the camera image. A pass starts with a countdown of 3, 2, 1 on the camera image.

### LED numbers

Sequential numbers leave their high bits constant along long sections of a string. The LEDs in a section can then flash together. Fully mixed numbers can decode to the number of an unrelated LED when a pixel receives light from adjacent LEDs at different steps.

`walked` assigns numbers that differ by one bit between adjacent LEDs. A pixel between two adjacent LEDs can then decode to one of those LEDs. The changing bit varies along the string. A bit has a constant value for approximately two dozen LEDs at most. The code uses at least twice as many numbers as LEDs. The decoder discards readings with an unused number.

### Video capture

- **Frame rate.** Live frame copies to a canvas and reads on the page thread restricted a warm phone to approximately five frames per second. `recordClip` uses the browser's `MediaRecorder` to capture video. `clipFrames` plays the recording and reads the necessary frames with their timestamps. The browser releases the recording after frame extraction. If playback stops, the phone tries the same recording again. Use live capture if the browser cannot record. You can also select live capture for one pass after a recording or playback failure.
- **Dark interval.** The red, yellow, and green progress display can light the full string before the flash sequence. The decoder uses the frames before the code as its dark reference. The page adds a one-second dark interval before the code. See `lead`. The page ignores earlier frames.
- **Cached code.** The Remote loads the mapping page and decoder again each time you open the page. Pass data includes their build version.

### Flash synchronization

In most failed real passes, the detected start time was 0.3 to 1 s from the correct time. The color steps have approximately equal brightness. The white flashes at the two ends supply the timing reference. In a bright room, camera motion can cause brightness changes at the edges of objects. These changes can affect the search for pixels with the largest changes.

The decoder uses the expected start time and changes in average frame brightness. It applies these checks.

1. The page gives the decoder the expected time in `expect`. Measured delays are 0.02 to 0.27 s, usually 0.18 s. The first search starts 0.15 s before the expected time and ends 0.5 s after it.
2. The decoder first checks average frame brightness after it removes slow changes. It then checks pixels with the largest changes. If necessary, it tries the time 0.18 s after the expected start.
3. The decoder uses the first start time that passes its checks. It checks for many pixels that follow all-on and all-off steps. Correct starts have thousands of such pixels. Incorrect starts have only a few dozen. It also checks the code score and rejects a start at the edge of the search range.
4. The phone records the time when it receives the server reply. A slow connection can make that time late. If the first search fails, the decoder searches from 0.7 s before the expected time to 0.9 s after it. Run `lit.mjs answer=0.7` to simulate this delay.

The `LIT` profile in `sim.mjs` adds sharp edges, bright walls, and hand motion. This profile did not reproduce the original error. The synchronization change uses brightness data from failed real passes.

### 3D map from multiple passes

- **Depth direction.** The mapper counts depth toward the camera. In an LED Studio map, depth increases away from the viewer. A front LED has a smaller z value. `toLayout` reverses depth when it makes the map. The project removed an earlier left-right mirror button because it reversed flat maps and made 3D maps face backward.
- **Calculation time.** Earlier versions of `agree` solved one system for all cameras and points. One iteration took minutes for several hundred LEDs. The current version eliminates each point from the system first. It then solves the smaller system for the cameras. An iteration takes less than one second for the same result.
- **Map stability.** Earlier versions initialized the cameras on a ring and calculated all positions together. An additional pass could move LEDs by 10% of the map size or more. `buildUp` now adds passes in sequence. `standings` selects the two passes that place the most LEDs with good confidence. `resect` finds each new camera position from LEDs with existing positions. The solver adds the new LEDs and adjusts the fit. Between passes, map movement is approximately 0.1% of the map size. The mapper reports passes that it cannot place. If the initial pair places fewer than 40 LEDs, it uses the original path search.
- **Camera position ambiguity.** A small, nearly flat group of LEDs can fit camera positions on opposite sides of the group. A direct calculation from six points fails if the points are coplanar. An initial estimate from another camera can also put the new view on the wrong side. In one simulated tree test, three of six cameras ended up on the wrong side. The fit was 0.6 px, but the LED error was 19% of the tree size. The solver now tests the reflected position for each candidate. It selects the position that agrees with the most LEDs, including those without 3D positions. In the same test, the position error was 0.3%.
- **Lens estimate.** Different phones have different focal lengths. One phone had a focal length of approximately half the longer image side, equivalent to approximately 90 degrees. The original estimate was 0.78. Two passes give little data to estimate the lens. The solver tests values of 0.72, 1.0, and 0.5 and selects the best fit. The phone saves the `lensHint` after four passes agree.
- **LEDs in one view.** Earlier versions accepted a single-view LED only if its line of sight passed near the line between adjacent LEDs with known positions. The line can cross a solid object, so a full section of LEDs on one side can fail the test. The solver now also accepts an LED if its image position is near a neighbor on the wire. It puts the LED on its line of sight at a depth from the adjacent known LEDs on the wire. Depth from nearby image positions gave worse results on real strings with overlapping strands. In a three-view simulation of a dome, placement increased from 57% to 91% of the LEDs.
- **Insufficient separation.** Views from approximately the same position give insufficient information to find depth. The depth can change when you add a pass. If the mapping screen reports this condition, move around the lights before the next pass.

The previous mapper is in `tools/mapper/saved/mapper-2026-12-10-before-improvements.js`. Use it with `lit.mjs` or `steady.mjs` to compare results.

## Camera resolution

The phone requests full HD and uses the largest size that fits in memory. It keeps 13 frames per second. `packFrame` stores one brightness value per pixel and two color values per 2 × 2 pixel block. This uses 1.5 values per pixel. The phone uses a lower resolution if the recording needs more memory.

The decoder uses `hop` units instead of fixed pixels from an image with a longest side of 640 px. It first corrects frame motion in steps of one hop. It then corrects the remaining motion to pixel accuracy.

`node hires.mjs` simulates images of 480 × 270, 1440 × 810, and 1920 × 1080 pixels. It uses 13 frames per second and packed color. It increases the simulated camera motion in proportion to image size. The decoder finds the same LEDs with equal or better accuracy. Errors are 0.1 to 0.6 px at the scale of the small image. Processing takes 1.2 to 2.3 s on a desktop computer. Real recordings at similar resolutions give similar results.
