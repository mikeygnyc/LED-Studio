> Make a backup of your LED Studio installation before you update to **v1.392 BETA8**. For a separate installation, [run from source](README.md#run-from-source).

# Install on Windows

Use a PC with Windows 10 or 11. Connect the PC to the same network as the lights. Keep the PC on during light playback.

## Install

1. Download `LED-Studio-v1.392-BETA8-Windows-Setup.zip` from the [downloads page](https://github.com/Kloozek09/LED-Studio/releases/tag/v1.392-BETA8).
2. Extract the ZIP file. Run `LED-Studio-v1.392-BETA8-Windows-Setup.exe`. Follow the instructions in the installer. If the PC needs Python 3.11 or newer, the installer gives you the option to install it.
3. When Windows asks for permission, select **Yes**. This permission lets the installer configure automatic startup and phone access.

The installer does not have a signature from a registered publisher. If Windows shows "Windows protected your PC", select **More info**. Select **Run anyway**.

After installation, LED Studio opens in the browser. Use the Setup Wizard to find the lights. The last screen shows the address of the Remote for use on a phone.

LED Studio runs as a Windows service in the background. It starts at system startup, before a user signs in. Windows restarts the service if it stops.

## Operation

| Task | Instructions |
|---|---|
| Open LED Studio | Start menu > LED Studio |
| Stop LED Studio | Start menu > Stop LED Studio |
| Update LED Studio | Download the new `LED-Studio-v1.392-BETA8-Windows-Setup.zip`. Run the installer from the ZIP file. The update keeps your data. |
| Open the logs | Start menu > LED Studio logs |
| Remove LED Studio | Start menu > Uninstall LED Studio, or Settings > Apps |

## Troubleshooting

- **Phones cannot open the Remote.** Windows can set the network to **Public network**. In **Settings > Network & internet**, open the connection. Select **Private network**.
- **Unknown PIN or incorrect port.** Open `%LOCALAPPDATA%\LED Studio` in a terminal. To clear the PIN, run `python server.py --clear-pin`. To reset the ports, run `python server.py --reset-ports`. In the Start menu, select **Stop LED Studio**. To start the server again, select **LED Studio**.
- **Problem report.** Open **Advanced** in LED Studio. Select **Download report**. Include the report when you ask for help. The report contains server activity and errors. It omits PINs and passwords.
- **LED Studio does not open.** In the Start menu, select **LED Studio logs**. Send the files from `%LOCALAPPDATA%\LED Studio\logs`. The installer writes `setup.log`. The server writes `led-studio.log`. If the installer stops before installation starts, send `LED-Studio-setup.log` from `%TEMP%`.
