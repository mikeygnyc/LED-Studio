> Make a backup of your LED Studio installation before you update to **v1.392 BETA8**. For a separate installation, [run from source](README.md#run-from-source).

# Install on a Mac

Connect the Mac to the same network as the lights. Keep the Mac on during light playback. Python 3 is necessary for LED Studio. The installer shows a message if Python 3 is missing.

## Install

Open **Terminal** in **Applications > Utilities**. Run these commands.

```bash
cd ~
curl -fL -o LED-Studio-v1.392-BETA8-macOS.tar.gz https://github.com/Kloozek09/LED-Studio/releases/download/v1.392-BETA8/LED-Studio-v1.392-BETA8-macOS.tar.gz
tar -xzf LED-Studio-v1.392-BETA8-macOS.tar.gz
cd led-studio
bash install.sh
```

The installer configures the server to start at login. It shows two addresses.

- If the installer reports that Python 3 is missing, install Python 3 from [python.org](https://www.python.org/downloads/). Run `bash install.sh` again.
- If macOS asks to give Python access to the local network, select **Allow**. If macOS asks for access to incoming connections for Python, select **Allow**. These permissions give the server access to the lights and give phones access to the Remote.
- Keep the `led-studio` folder in your home folder. macOS prevents background programs from reading files in Desktop, Documents, and Downloads.

Open `http://<address>:8080/studio/` on the Mac or on another computer on the same network. Follow the instructions in the Setup Wizard. The wizard shows the steps for the manufacturer app before it starts the device search.

On a phone, open `http://<address>:8080/` to use the Remote. Add this address to the home screen.

The project tests LED Studio on Windows and Ubuntu. If a fault occurs on macOS, send a report. See [Troubleshooting](#troubleshooting).

## Keep the Mac awake

Light playback stops when the Mac goes to sleep. Open **System Settings > Energy**. On a laptop, open **System Settings > Battery > Options**. Set **Prevent automatic sleeping when the display is off** to on.

The server starts at login. For automatic restart after a power failure, set **Start up automatically after a power failure** to on. Enable automatic login in **Users & Groups**.

## Operation

| Task | Command in Terminal |
|---|---|
| Restart LED Studio | `launchctl kickstart -k gui/$(id -u)/com.led-studio.server` |
| Stop LED Studio | `launchctl bootout gui/$(id -u)/com.led-studio.server` |
| Start LED Studio | `bash install.sh` (in the `led-studio` folder) |
| Read the server log | the files in `led-studio/logs` |
| Clear the PIN | `python3 server.py --clear-pin` (in the `led-studio` folder) |
| Reset the ports | `python3 server.py --reset-ports`. Restart LED Studio. |

## Troubleshooting

- **The Setup Wizard cannot find the lights.** Open **System Settings > Privacy & Security > Local Network**. Set **Python** to on. Restart LED Studio.
- **Phones cannot open the Remote.** If the firewall is on, open **System Settings > Network > Firewall**. Allow incoming connections for Python.
- **Problem report.** Open **Advanced** in LED Studio. Select **Download report**. Include the report when you ask for help. The report contains server activity and errors. It omits PINs and passwords.
- **LED Studio does not open.** Send the files in `led-studio/logs`.

## Update

```bash
cd ~
curl -fL -o LED-Studio-v1.392-BETA8-macOS.tar.gz https://github.com/Kloozek09/LED-Studio/releases/download/v1.392-BETA8/LED-Studio-v1.392-BETA8-macOS.tar.gz
tar -xzf LED-Studio-v1.392-BETA8-macOS.tar.gz --exclude='led-studio/studio/my-effects'
tar -xzkf LED-Studio-v1.392-BETA8-macOS.tar.gz
launchctl kickstart -k gui/$(id -u)/com.led-studio.server
```

The first `tar` command updates the program. The second adds new effects and keeps existing effect files. At startup, the server removes effects that you deleted in LED Studio. The update keeps your device configuration, effects, scenes, and settings.

## Remove

```bash
launchctl bootout gui/$(id -u)/com.led-studio.server
rm ~/Library/LaunchAgents/com.led-studio.server.plist
```

Delete the `led-studio` folder.
