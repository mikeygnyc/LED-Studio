# Run in an Apple container

Use a Mac with Apple silicon. Install Apple’s [`container`](https://github.com/apple/container) tool. Connect the Mac to the same network as the lights. Keep the Mac awake during light playback.

An earlier test used `container` 1.7.1 on macOS 27.2 with one Twinkly string of 400 lights.

## Install

1. Start the container service. Download the BETA8 image for Apple silicon.

   ```bash
   container system start
   container image pull ghcr.io/kloozek09/led-studio:v1.392-BETA8-apple
   ```

   To build from source, run `container build --pull -f Containerfile -t led-studio:local .` in a copy of the repository. Use the `led-studio:local` image in steps 2 and 3.

2. Create a data volume. Set the owner of the volume to the user ID and group ID of the server.

   ```bash
   container volume create led-studio-data
   container run --rm -u 0 -v led-studio-data:/data --entrypoint chown ghcr.io/kloozek09/led-studio:v1.392-BETA8-apple 10001:10001 /data
   ```

3. Replace the example time zone and network with your values. If the Mac uses address `192.168.1.20` on a `/24` network, use `192.168.1.0/24`. Start the container.

   ```bash
   container run -d --name led-studio \
     --cap-drop ALL --read-only --tmpfs /tmp -m 512m \
     -e TZ=Europe/London \
     -e LED_STUDIO_FIND_IN=192.168.1.0/24 \
     -p 0.0.0.0:8080:8080 \
     -p 0.0.0.0:8443:8443 \
     -v led-studio-data:/data \
     ghcr.io/kloozek09/led-studio:v1.392-BETA8-apple
   ```

4. On the Mac, open `http://127.0.0.1:8080/studio/`. Follow the instructions in the Setup Wizard. To open the Remote on a phone, use `http://<address>:8080/`. Replace `<address>` with the IP address of the Mac.

Users on your Wi-Fi network can open the Remote until you set a PIN. To limit access to the Mac, use `-p 127.0.0.1:8080:8080` and `-p 127.0.0.1:8443:8443`.

## Device discovery

The container uses a separate network. UDP broadcasts stay on that network. If you set `LED_STUDIO_FIND_IN`, the Setup Wizard also sends a discovery request to each host address. The variable accepts up to four private IPv4 networks. Use a comma between networks. Use a prefix from `/20` through `/32` for each network.

For example, `192.168.0.0/22` covers addresses from `192.168.0.0` through `192.168.3.255`. A larger network can increase the search time.

Without this variable, enter each controller address in the Setup Wizard. Select **Add** after each address.

## Operation

| Task | Command |
|---|---|
| Start LED Studio after the Mac restarts | Run `container system start`. Run `container start led-studio`. |
| Stop LED Studio | `container stop led-studio` |
| Read the server log | `container logs led-studio` |
| Clear the PIN | `container exec led-studio python /app/server.py --clear-pin` |

Keep the port at 8080 on the **Advanced** page in LED Studio.

## Update

1. Make a backup of the data volume.
2. Download the new image. For a local image, build it again as shown in step 1 of [Install](#install).
3. Stop and remove the old container.

   ```bash
   container stop led-studio
   container rm led-studio
   ```

4. Start the container with the new image. See step 3 of [Install](#install).

For a separate BETA8 test installation, use the container name `led-studio-beta`. Use the original run command with the new image. Keep the volume `led-studio-beta-data` and ports 18080 and 18443.

The data volume keeps your configuration and effects when you remove the container.

## Remove

Stop and remove the container.

```bash
container stop led-studio
container rm led-studio
```

Delete the data volume only if you want to delete your configuration and effects.

```bash
container volume delete led-studio-data
```
