> Make a backup of your LED Studio installation before you update to **v1.392 BETA8**. For a separate installation, [run from source](README.md#run-from-source).

# Install on Linux (Ubuntu, Debian, Raspberry Pi)

Install LED Studio on a PC, a home server, or a Raspberry Pi. Connect the computer to the same network as the lights. Keep the computer on during light playback. LED Studio needs Python 3.11 or newer with virtual environment support. On Debian, Ubuntu, and Raspberry Pi OS, install `python3-venv` if the installer reports that virtual environment support is missing.

## Install

Run these commands in a terminal on the computer.

```bash
cd ~
wget -O LED-Studio-v1.392-BETA8-Linux.tar.gz https://github.com/Kloozek09/LED-Studio/releases/download/v1.392-BETA8/LED-Studio-v1.392-BETA8-Linux.tar.gz
tar -xzf LED-Studio-v1.392-BETA8-Linux.tar.gz
cd led-studio
bash install.sh
```

The installer asks for your password one time. It configures the server to start automatically. It shows two addresses.

Open the Studio address on a computer on the same network. Use `http://<address>:8080/studio/`. Follow the instructions in the Setup Wizard. The wizard shows the steps for the manufacturer app before it starts the device search.

On a phone, open `http://<address>:8080/` to use the Remote. Add this address to the home screen.

If the firewall is on, allow TCP connections to ports 8080 and 8443.

```bash
sudo ufw allow 8080/tcp
sudo ufw allow 8443/tcp
```

The secure Remote uses port 8443. Use the secure Remote for camera mapping.

You can also use a browser for the download. Get `LED-Studio-v1.392-BETA8-Linux.tar.gz` from the [downloads page](https://github.com/Kloozek09/LED-Studio/releases/tag/v1.392-BETA8). Save the file in your home folder. Omit the `wget` command.

## On a Raspberry Pi

Use the Linux installation procedure.

- **A Raspberry Pi 3 or later.** A Pi Zero 2 W can also operate the server. The first Pi Zero and the Pi 1 are too slow for a large light installation.
- **Raspberry Pi OS**, Raspberry Pi OS Lite, or Ubuntu.
- **A network cable**, if the Pi has an Ethernet port. Wi-Fi also works. A cable gives a more stable connection.
- **The official power supply**, or a power supply with the same rating. An insufficient power supply can cause faults that look like software faults.

After installation, use Studio and the Remote to operate the Pi without a screen or keyboard. To install without a screen, enable SSH in Raspberry Pi Imager before you write the SD card. Connect from another computer with `ssh <user>@<address>`.

The project tests LED Studio on Windows and Ubuntu. The project has yet to verify operation on Raspberry Pi hardware. If a fault occurs, send a report. See [Troubleshooting](#troubleshooting).

## Operation

| Task | Command |
|---|---|
| Restart LED Studio | `sudo systemctl restart led-studio` |
| Stop LED Studio | `sudo systemctl stop led-studio` |
| Read the server log | `journalctl -u led-studio -n 50`, or the files in `led-studio/logs` |
| Clear the PIN | `python3 server.py --clear-pin` (in the `led-studio` folder) |
| Reset the ports | `python3 server.py --reset-ports`. Restart LED Studio. |

## Troubleshooting

Open **Advanced** in LED Studio. Select **Download report**. Include the report when you ask for help. The report contains server activity and errors. It omits PINs and passwords.

If LED Studio does not open, send the files in `led-studio/logs`. Include the output of this command.

```bash
journalctl -u led-studio -n 100 --no-pager
```

## Update

```bash
cd ~
wget -O LED-Studio-v1.392-BETA8-Linux.tar.gz https://github.com/Kloozek09/LED-Studio/releases/download/v1.392-BETA8/LED-Studio-v1.392-BETA8-Linux.tar.gz
tar -xzf LED-Studio-v1.392-BETA8-Linux.tar.gz --exclude='led-studio/studio/my-effects'
tar -xzf LED-Studio-v1.392-BETA8-Linux.tar.gz --skip-old-files
sudo systemctl restart led-studio
```

If you installed `led-studio` outside your home folder, change the first command to open its parent folder. The first `tar` command updates the program. The second adds new effects and keeps existing effect files. At startup, the server removes effects that you deleted in LED Studio. The update keeps your device configuration, effects, scenes, and settings.

## Remove

```bash
sudo systemctl disable --now led-studio
sudo rm /etc/systemd/system/led-studio.service
```

Delete the `led-studio` folder.
