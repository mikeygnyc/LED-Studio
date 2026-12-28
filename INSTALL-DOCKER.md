# Run in Docker

Install Docker with Docker Compose. Connect the computer to the same network as the lights. Keep the computer on during light playback. On Linux, the container can use the host network.

The image supports AMD64, ARM64, and ARMv7, including Raspberry Pi systems. The build tests use simulated lights. The tests make sure that the pages open and that the effects are in the data folder.

The default image for new and existing installations is `ghcr.io/kloozek09/led-studio:latest`. This tag gives you the current public beta. To use this specific release, replace `:latest` with `:v1.392-BETA8` in `compose.yaml`.

## Install

1. Create a folder for LED Studio. Download the Compose file.

   ```bash
   mkdir led-studio && cd led-studio
   curl -L -o compose.yaml https://raw.githubusercontent.com/Kloozek09/LED-Studio/main/compose.yaml
   ```

2. Open `compose.yaml`. Set `TZ` to your time zone, for example `America/New_York`. LED Studio uses this time zone for timers.
3. Start the container.

   ```bash
   docker compose up -d
   ```

4. In a browser, open `http://<address>:8080/studio/`. Replace `<address>` with the IP address of the computer. Follow the instructions in the Setup Wizard. The wizard shows the steps for the manufacturer app before it starts the device search.

On a phone, open `http://<address>:8080/` to use the Remote. Add this address to the home screen.

LED Studio stores the device configuration, effects, scenes, settings, and logs in `led-studio-data` next to `compose.yaml`. The folder stays on the host when you update the container.

On Linux, you can also run Docker without a Compose file. Replace the example time zone with your time zone.

```bash
docker run -d --name led-studio --network host --restart unless-stopped -e TZ=Europe/London -v "$PWD/led-studio-data:/data" ghcr.io/kloozek09/led-studio:latest
```

## Network configuration

### Host network

On Linux, the supplied Compose file uses `network_mode: host`. This mode gives the container access to the host network for device discovery and communication. It supports Hue and Govee without additional port settings.

### Port mapping

Use port mapping on Docker Desktop. You can also use it on Linux if you use a separate container network.

1. Remove `network_mode: host` from `compose.yaml`.
2. Remove the `#` from the `ports` lines. Keep the port at 8080 on the **Advanced** page in LED Studio.
3. Enter each controller or Hue Bridge address in the Setup Wizard. Select **Add** after each address. The container network prevents broadcast discovery.
4. For Govee, add `- "4002:4002/udp"` under `ports`. The lights send their replies to UDP port 4002. This configuration has no Docker Desktop test results.

To search a private IPv4 network directly, add its prefix under `environment`. For example, add `- LED_STUDIO_FIND_IN=192.168.1.0/24`. The Setup Wizard sends a discovery request to each host address. An earlier test used Apple’s `container` tool. This configuration has no Docker Desktop test results.

If an older configuration uses port mapping, add `- "8443:8443"` beside the 8080 entry. Use 8443 for both sides of the mapping. The Remote sends phones to port 8443 for camera mapping.

## Home Assistant

If Home Assistant runs in Docker, you can run LED Studio on the same computer. Copy the `led-studio` service from `compose.yaml` into your existing Compose file.

Home Assistant OS uses add-on packages for containers. LED Studio has no add-on package. LED Studio uses its own page and does not add the lights to Home Assistant.

## Operation

Run these commands in the folder that contains `compose.yaml`.

| Task | Command |
|---|---|
| Restart LED Studio | `docker compose restart` |
| Stop LED Studio | `docker compose stop` |
| Read the server log | `docker compose logs --tail 50`, or open the files in `led-studio-data/logs`. |
| Clear the PIN | `docker compose exec led-studio python /app/server.py --clear-pin` |
| Reset the ports | Run `docker compose exec led-studio python /app/server.py --reset-ports`. Restart LED Studio. |

## Troubleshooting

Open **Advanced** in LED Studio. Select **Download report**. Include the report when you ask for help. The report contains server activity and errors. It omits PINs and passwords. Remove personal and network data before you post the report in public.

If LED Studio does not open, send the files in `led-studio-data/logs`. Include the output of this command.

```bash
docker compose logs --tail 100
```

## Update

Make a backup of the data folder. Keep your existing `compose.yaml`.

For a separate BETA8 test installation, keep the `./led-studio-beta-data:/data` mount and ports 18080 and 18443. To use the published image, remove the `build: .` line. Set `image: ghcr.io/kloozek09/led-studio:latest`.

```bash
docker compose pull
docker compose up -d
```

The update adds new effects. It keeps your changes to existing effects and does not restore effects that you deleted.

## Remove

Remove the container.

```bash
docker compose down
```

Delete the folder only if you also want to remove its contents. If you delete `led-studio-data`, you will lose your device configuration and effects.
