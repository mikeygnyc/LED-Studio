[![Latest release][release-badge]][release]
[![Container image][image-badge]][image]
[![Trivy scan][scan-badge]][scan]
[![License: MIT with the Commons Clause][license-badge]][license]
[![Reddit: r/LEDstudio][reddit-badge]][reddit]
[![Support on Ko-fi][kofi-badge]][kofi]

For more hardware tests, you can [contribute on Ko-fi][kofi].

Share effects, request features, and report problems on [r/LEDstudio][reddit].

# [Download LED Studio v1.392 BETA8][release]

The default LED Studio release is the current beta. Select **Latest** on GitHub or download the default Docker image. See the [BETA8 release notes](https://github.com/Kloozek09/LED-Studio/releases/tag/v1.392-BETA8) or [earlier releases](https://github.com/Kloozek09/LED-Studio/releases).

- **Paint directly on LEDs.** You can hide a tree to paint a window frame behind it. Show the tree again when you finish.
- **Use 60 new layers.** The Effect Wizard has 30 outline layers and 30 light curtain layers. You can bend a line around an arch or rotate the projection plane across a yard.
- **Set the frame rate for each Twinkly controller.** Start at 20 frames per second (FPS). Studio and the Remote offer rates from 9 to 40 FPS.
- **Search for presets in the Remote.** Tap a device or scene to select it.
- **Exclude LEDs.** Excluded LEDs stay off during playback.

## Compatibility

- Twinkly Gen 2 controllers, with 3D mapping.
- Twinkly Gen 1 controllers, with experimental support. UDP v1 supports a maximum of 255 LEDs.
- Twinkly Pro controllers, with experimental support. For supported configurations, enable compatibility mode in the Twinkly Pro app.
- Philips Hue lights through a Hue Bridge with an entertainment area.
- Govee lights with LAN Control.

The project plans to add support for more types of lights.

# LED Studio and the Remote

Use a computer to make light effects. Use a phone to start playback.

- **LED Studio** uses `http://<server>:8080/studio/` for mapping, 2D and 3D effect design, and playback schedules.
- **Remote** uses `http://<server>:8080/` for playback control on the same Wi-Fi network.
- **Secure Remote** uses `https://<server>:8443/` for camera mapping.

Replace `<server>` with the IP address of the computer. You can change the ports in **Advanced**.

<p><img src="docs/beta8/yard.png" alt="Effect Wizard with a tree and snowman on two window curtains. Each layer has a timeline." width="100%"></p>

<p>
  <img src="docs/beta8/effects.png" alt="Christmas preset preview on a mapped tree" width="49%">
  <img src="docs/beta8/layers.png" alt="Layer selection and favorites for a light curtain" width="49%">
</p>
<p>
  <img src="docs/beta8/paint.png" alt="Rainbow heart on a curtain of 400 LEDs in Draw in 2D" width="49%">
  <img src="docs/beta8/projection.png" alt="Projection plane at an angle across a tree" width="49%">
</p>
<p>
  <img src="docs/beta8/playlists.png" alt="Tree presets in the Winter evenings playlist" width="49%">
  <img src="docs/beta8/devices.png" alt="Device maps and frame rates for simulated Twinkly controllers" width="49%">
</p>

<p>
  <img src="docs/beta8/search.png" alt="Search for Snow on the Remote during Snow Globe playback" width="24%">
  <img src="docs/beta8/adjust.png" alt="Color and time controls for Gift Wrap in the Remote" width="24%">
  <img src="docs/beta8/gear.png" alt="Twinkly frame rate set to 20 FPS" width="24%">
  <img src="docs/beta8/exclude.png" alt="LED exclusion for LEDs 50 through 74" width="24%">
</p>

See the [changelog](CHANGELOG.md) for changes in each version.

## Installation

Install LED Studio on a computer, home server, or Raspberry Pi. Connect the computer to the same network as the lights. Keep the computer on during light playback. **Make a backup before you update.** The Windows installer and the Linux and macOS update commands use your existing installation.

1. Download the [latest beta][release] for your platform.
   - **Windows.** Extract [LED-Studio-v1.392-BETA8-Windows-Setup.zip][windows]. Run the installer. See the [Windows guide](INSTALL-WINDOWS.md).
   - **macOS.** Extract [LED-Studio-v1.392-BETA8-macOS.tar.gz][mac] in your home folder. Run `bash install.sh` in the `led-studio` folder. See the [Mac guide](INSTALL-MAC.md).
   - **Linux.** Extract [LED-Studio-v1.392-BETA8-Linux.tar.gz][linux] in your home folder. Run `bash install.sh` in the `led-studio` folder. See the [Linux guide](INSTALL-LINUX.md).
   - **Docker.** Download [compose.yaml](https://raw.githubusercontent.com/Kloozek09/LED-Studio/main/compose.yaml). Set the time zone. Run `docker compose up -d`. See the [Docker guide](INSTALL-DOCKER.md).
   - **Apple container.** On a Mac with Apple silicon, use `ghcr.io/kloozek09/led-studio:v1.392-BETA8-apple`. See the [Apple container guide](INSTALL-APPLE-CONTAINER.md). Report any faults with the Apple builds.
2. Open LED Studio. Follow the instructions in the Setup Wizard. The wizard shows the steps for the manufacturer app. It finds the controllers and reads their maps if they are available.

To update LED Studio, follow the update procedure in the guide for your platform. Refresh all open Studio and Remote tabs. Studio shows the installed version at the bottom left. The Remote shows the version next to the power button.

### Run from source

For a separate beta installation, extract the [source ZIP][source] into a new folder. Open a terminal in the parent folder of `led-studio`. Use Python 3.11 or newer to install the dependencies and start the server.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r led-studio/requirements.txt
.venv/bin/python led-studio/server.py --port 18080 --secure-port 18443
```

On Windows, create the environment with `py -3 -m venv .venv` and use `.venv\Scripts\python.exe` for the other two commands. Keep the terminal open. Open `http://localhost:18080/studio/` in a browser. Use only one installation at a time to control each light.

#### Debug in VS Code

Open the repository root in VS Code and install the recommended Python extension. Set a breakpoint in `led-studio/server.py` and press **F5** to launch **LED Studio: Python Server**. Before starting, VS Code creates `.venv` if needed and installs the Python dependencies. If VS Code has selected an older interpreter, use **Python: Select Interpreter** to choose Python 3.11 or newer. Open `http://localhost:18080/studio/` in a browser. The debug session uses the checkout's local LED Studio data.

## On a Raspberry Pi

Use a Raspberry Pi 3 or later with Raspberry Pi OS or Ubuntu. Use a network cable if possible. For a new installation, run these commands on the Pi.

```bash
cd ~
wget -O LED-Studio-v1.392-BETA8-Linux.tar.gz https://github.com/Kloozek09/LED-Studio/releases/download/v1.392-BETA8/LED-Studio-v1.392-BETA8-Linux.tar.gz
tar -xzf LED-Studio-v1.392-BETA8-Linux.tar.gz
cd led-studio
bash install.sh
```

Open the Studio address on a computer on the same network. The installer shows this address. After setup, you can operate the Pi without a screen. See the [Linux guide](INSTALL-LINUX.md). Send a problem report if a fault occurs on your Pi.

## Operation

- **Create an effect.** Open the Effect Wizard. Select a starting point. Adjust the layers. Select **Save**. To paint on individual LEDs, use **Draw in 2D**.
- **Play an effect.** Keep Studio open on the computer while it prepares the effects. On the phone, tap the device or scene at the top. Select the device or scene to control. Tap a preset.
- **Add lights.** Open the Setup Wizard again. To put lights in one view, use the Scene Builder. To synchronize playback in separate scenes, use Sync.
- **Change device settings.** In Studio, open **Devices** to change the Twinkly frame rate. Open **Tools** to exclude LEDs. In the Remote, open the device menu. Tap the gear icon next to the device.
- **Map lights with a phone.** Connect the phone to your home Wi-Fi network. Open the secure Remote on port 8443 to give the browser access to the camera. Before you accept the self-signed certificate, make sure that the address is correct for your server. In the Remote, open **Settings → Map lights**.
- **Control access.** To set a Remote PIN, open **Mobile view**. To set a PIN for preset deletion, use **Preset Protection**.

### Bulk import and export

Open **Advanced → Open bulk transfer** in Studio. The **Export** tab starts with every object selected. Use the checkboxes to select whole types or expand a type to choose individual objects. Studio shows when it is creating the ZIP and reports the download size and progress.

On the **Import** tab, choose a Studio ZIP and select an action for each type in it. All archive objects start selected and you can expand a type to change the selection. **Overwrite** is the default and replaces the destination's data for that type with the selected objects. **Merge** keeps destination-only objects and updates matches by identity, such as scene or playlist ID. **Skip** leaves that type alone. Include the owning scenes when moving maps, Remote settings, schedules, or published recordings to another installation. Studio shows upload progress and validates the archive when you select **Queue import**. Then choose **Restart server and apply import** to load the new data. PINs, accepted-device sessions, Hue pairing keys, and browser-local preferences stay on the installation where they were set.

## Troubleshooting

Open **Advanced → Problem report → View live log** to follow the server log in Studio. To read the same stream from a script or terminal, use the Studio address and port.

```sh
curl -N http://localhost:8080/studio/api/logs/stream
```

The endpoint returns newline-delimited JSON (`application/x-ndjson`). It starts with recent lines from the current log, then follows new lines through rotation. Each record contains a `line` string or an idle `heartbeat` set to `true`. If Studio requires a PIN, send the `led_session` cookie from an unlocked Studio session.

Open **Advanced**. Select **Download report**. If Studio does not open, see the location of the `logs` folder in the installation guide. Include the version, controller model, and signs of the fault in the [problem report](https://github.com/Kloozek09/LED-Studio/issues/new). Remove personal and network data before you post a report in public.

<p><img src="docs/beta8/report.png" alt="Download report on the Advanced page in LED Studio" width="45%"></p>

To use a domain name, VPN name, or proxy, add the name under **Advanced → Other names this server is opened by**. You can also use `--hosts that.name` or set `LED_STUDIO_HOSTS`.

If previewing or publishing effects through a reverse proxy returns HTTP 413, raise the request body limit on the Studio route to 72 MiB. Preview uploads can contain up to 64 MiB of frames, and publishing also sends effect metadata. For Kubernetes ingress-nginx, set `nginx.ingress.kubernetes.io/proxy-body-size: "72m"` on the Ingress that serves Studio. [Ingress-NGINX upload limit documentation](https://kubernetes.github.io/ingress-nginx/user-guide/nginx-configuration/annotations/#custom-max-body-size)

## License

LED Studio is free to use, change and share. The license prohibits selling it on its own or as part of a product or service whose value comes mainly from LED Studio. The full terms are in [LICENSE](LICENSE) (the MIT license with the Commons Clause).

<!-- Badge images and link targets. -->
[release]: https://github.com/Kloozek09/LED-Studio/releases/latest
[release-badge]: https://img.shields.io/github/v/release/Kloozek09/LED-Studio?label=latest
[image]: https://github.com/Kloozek09/LED-Studio/actions/workflows/docker.yml
[image-badge]: https://github.com/Kloozek09/LED-Studio/actions/workflows/docker.yml/badge.svg?branch=main
[scan]: https://github.com/Kloozek09/LED-Studio/actions/workflows/scan.yml
[scan-badge]: https://github.com/Kloozek09/LED-Studio/actions/workflows/scan.yml/badge.svg?branch=main
[license]: LICENSE
[license-badge]: https://img.shields.io/badge/license-MIT%20%2B%20Commons%20Clause-blue
[reddit]: https://www.reddit.com/r/LEDstudio/
[reddit-badge]: https://img.shields.io/badge/reddit-r%2FLEDstudio-FF4500?logo=reddit&logoColor=white
[kofi]: https://ko-fi.com/kloozek09
[kofi-badge]: https://img.shields.io/badge/Ko--fi-support-FF5E5B?logo=kofi&logoColor=white
[windows]: https://github.com/Kloozek09/LED-Studio/releases/download/v1.392-BETA8/LED-Studio-v1.392-BETA8-Windows-Setup.zip
[linux]: https://github.com/Kloozek09/LED-Studio/releases/download/v1.392-BETA8/LED-Studio-v1.392-BETA8-Linux.tar.gz
[mac]: https://github.com/Kloozek09/LED-Studio/releases/download/v1.392-BETA8/LED-Studio-v1.392-BETA8-macOS.tar.gz
[source]: https://github.com/Kloozek09/LED-Studio/releases/download/v1.392-BETA8/LED-Studio-v1.392-BETA8-Source.zip
