# Changelog

## LED Studio v1.392 BETA8

### Performance and playback

- The default Twinkly frame rate increases from 12 to 20 frames per second (FPS). Start at 20 FPS, especially for large scenes.
- For each Twinkly controller, select 9, 12, 15, 20, 25, 30, or 40 FPS. Test a higher frame rate on one controller at a time.
- LED Studio checks frame timing. If it finds a fault and a lower rate is available, it gives a warning. The warning reads “Frame timing issues detected. Try lowering FPS for this device.”
- This release improves frame scheduling on Windows. It improves synchronization between controllers and playback with different frame rates or RGB and RGBW lights.
- Playback speed changes have smoother transitions. A change to the frame rate keeps the effect duration the same.
- Diagnostic messages identify failed frame transmissions more clearly.

### Effect Wizard

- Use **Draw in 2D** to paint directly on LEDs. You can hide devices, rotate the scene, snap to an angle, and change the brush size.
- Adjust the projection plane in the main preview. Rotate or tilt the plane to change the direction of a layer. The wizard shows **No plane support** for layers without projection support.
- Add layers to Favorites. Layer categories start closed. This release simplifies the menus for layer selection and editing.

### New effects

- This release adds 30 outline layers for windows, doors, and borders. Change the border thickness to fit your lights.
- This release adds 30 light curtain layers. Change the size and skew of the patterns to fit your lights.
- Use **Shapeable line** to draw arches, rectangles, curves, and closed shapes.

Open **Effect Wizard → Blank → Add layer**. Select **2D Outline effects** or **2D Light curtains**. Change the size or skew of the layer in the preview.

### Mobile view

- Search for presets next to the category buttons. You can filter results in a category, in Favorites, or in the playlist view.
- Scrolling past the brightness and speed controls is less likely to change a setting. A tap outside the device menu only closes the menu.
- Tap the gear icon next to a Twinkly device to set its frame rate. Playback warnings also appear there.
- The header shows the build version.

### Studio interface

- The bottom of the sidebar shows the build version.
- Open **Devices** to set the frame rate and see playback warnings for each Twinkly controller.
- This release improves map identification, status messages, effect previews, and editing controls.

### Devices and mapping

- This release improves Twinkly group detection, validation, controller map imports, and recovery.
- Device additions and updates keep existing camera maps. LED Studio can recover older Govee and Hue maps if they are compatible.
- This release improves camera startup, cancellation, and recording recovery. An older mapping session cannot overwrite a newer map.
- LED Studio checks the controller order of a recording before playback. It can recover verified Twinkly controllers that exchange IP addresses.
- This release improves reconnection and authentication. LED Studio sends playback frames only to controllers that accept live mode.
- This release improves the transfer of Hue and Govee control to manufacturer apps and recovery after a power change.
- Device additions keep existing device names.

### General fixes

- Delayed imports keep newer drafts. Rapid changes in selection open the correct effect.
- This release improves playlist editing, schedules, and synchronization. The changes include sleep timers and saves to a sync group.
- Backup and restore operations are more reliable. LED Studio uses verified controller identities to keep device edits and LED exclusions when addresses change.
- This release improves installation, updates, removal, and diagnostic reports on Windows.
- This release corrects faults in interrupted saves, scene changes, and recovery after a restart.

## LED Studio v1.392 BETA5

- This release adds experimental support for Twinkly Gen 1 from [DhKDc's pull request #5](https://github.com/Kloozek09/LED-Studio/pull/5). Select UDP v1, v2, or v3 for each device. LED Studio keeps this selection after a restart.
- LED Studio increases the interval between requests to Gen 1 controllers. It omits requests that the controllers do not support during setup or playback.
- If a Gen 1 controller reports no stored map at first setup after sign-in, the wizard offers a temporary cone. If a map update fails, LED Studio keeps the existing map.
- LED Studio rejects UDP v1 frames that exceed the size limit before playback. Discovery keeps the current streaming protocol.

## LED Studio v1.392 beta4

- One tap in the Remote menu changes the device or scene. Each row has a gear icon for the strand tools.
- Use Studio Tools or the Remote to exclude individual LEDs or ranges. You can preview, save, and restore the selection.
- If camera playback stops, the Remote tries the same recording again. It keeps the normal recording quality. You can also select frame-by-frame capture for a manual retry.
- LED Studio uses HTTPS directly to identify and pair Hue bridges. This keeps the pairing request intact.
- The Setup Wizard shows the step that failed during Twinkly sign-in. It tries a different verification format on compatible TWPRO500WRLP controllers. Twinkly Pro support is experimental.
- Mapping stops if a selected device is offline or absent from the camera passes. The mapper omits excluded LEDs from the count. It estimates gaps separately for each device.
- The server ends stalled flash requests. Each phone has a separate mapping session. The server rejects redraw requests from an older map.
- LED numbers in Studio agree with the exclusion editor. Backups include exclusions. Remote playback of a movie on the controller obeys the exclusions.
- Devices with the same name have separate connection indicators. LED Studio can start on Python installations without SSL.

## LED Studio 1.392

- **Save & Apply** in the Remote applies changes to a preset on all devices in the sync group.

## LED Studio 1.391

- You can change the sliders of an Effect Wizard preset in the Remote.

## LED Studio 1.39

### Planned changes

- Add Effect Wizard support for 2D scenes, including curtains and ropes. This release supports 2D maps. It does not support drawing on individual LEDs or effects that use only the 2D geometry.
- Add language packs for the user interface.
- Send requests for the next release to the project.

### New features

- Use a phone camera to map lights from the Remote. Camera mapping is experimental. Tests used Twinkly lights in different conditions. The project had yet to test Govee camera mapping at this release. Report the results of your tests.
- The phone processes camera footage locally. It removes the temporary browser data after it makes the map. The server receives map data. Set the light brightness for the pass if the camera does not get a clear image.
- This release adds the new user interface.
- Each scene or device can store the manufacturer map and an LED Studio map. Select the active map on the **Devices** page. Select **Refresh map from controller** to update the manufacturer map.
- **Mobile view** and the last page of the Setup Wizard show QR codes for the Remote. **Standard Address** and **Mapping Address** are separate. Camera mapping requires the HTTPS address.
- You can remove all scenes and start again without a new installation.
- For RGBW lights, the **W** button on a layer color sets the white LED from 2000 K to 6500 K.

### Effects and the Effect Wizard

- **Water Drops** has sliders for the water level, the number of drops, and the splash strength.
- The **Wishing Well** preset uses Water Drops to show gold coins in teal water.
- The Effect Wizard can open and edit all 56 original presets. Their original appearance is the same. You can also add them as layers in your presets.
- The categories in **Add a layer** can open and close.
- The 3D views show LEDs at a size 50% larger than before.

### Setup and devices

- At first launch, LED Studio shows its function and system requirements.

### Networking and reliability

- The server accepts requests for its own address and names on the local network. This limits access from other web pages. Add other permitted names on the **Advanced** page.
- The startup message identifies a running LED Studio instance or a port in use by another program.
- The browser keeps a copy of the effect engine for use with other effects. This decreases network traffic.

### Fixes

- The first render no longer uses the browser resolution or aspect ratio to set the scale of a light map.
- A map update from the controller keeps the scene height.
- The playlist menu shows text that it previously cut off.
- The Setup Wizard stays open until a save completes. The page shows the saved settings.
- You can use Favorites as a playlist source.
- LED Studio renders designs again in the background after a map update. A page refresh does not stop the render.
- An example tree lets you use LED Studio before you add lights.
- This release simplifies interface text and reduces the length of pages such as the Effect Wizard.
- The scene control keeps its normal width when the configuration has no lights.
- This release includes other minor code fixes.
