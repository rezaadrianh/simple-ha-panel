# Simple HA Panel

<img src="simple_ha_panel/icon.png" width="88" height="88" alt="Simple HA Panel icon">

A touch-friendly dashboard for Home Assistant. Choose which devices to show, resize and reorder tiles, and control supported devices from a browser. The panel includes a clock standby screen and an on-demand camera viewer.

## Install on Home Assistant OS

[![Add the Simple HA Panel repository to Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Frezaadrianh%2Fsimple-ha-panel)

1. Open **Settings → Apps → Install app**. Open **⋮ → Repositories** and add `https://github.com/rezaadrianh/simple-ha-panel`.
2. Find **Simple HA Panel**, select **Install**, then select **Start** and **Open Web UI**.
3. Create a panel username and password in the setup wizard. Use at least 12 characters for the password. Direct LAN access uses this account. Ingress uses your Home Assistant session.
4. Enter your own Home Assistant URL and a long-lived access token from your Home Assistant profile, then select **Connect and list entities**.
5. Choose **All Devices & Entities** or **Scan HA Dashboard**. Select and arrange tiles, then choose **Validate and save dashboard → Finish setup**.

The app builds on Home Assistant OS with Home Assistant Core 2026.12 or newer on amd64 and aarch64. The app installed from this repository has its own data and setup. A local preview can stay installed while you try the repository app through Ingress.

See [the app documentation](simple_ha_panel/DOCS.md) for HTTPS, older-device pairing, protected outlets, and updates. See [the Home Assistant repository guide](https://contributors.home-assistant.io/apps/guides/repository/) for more on adding repositories.

## Screenshots

Earlier dashboard and standby screenshots using simulated devices.

![Dashboard in portrait](docs/dashboard-portrait.png)

![Clock standby in landscape](docs/standby-landscape.png)

## Resize and customize tiles

Open **Settings → Edit Layout**. Select a tile to use the arrows or **Resize** in the toolbar. Drag the small handle over an empty slot to snap the tile to a column and nearby tile edges. An **Insert here** preview means the panel will move tiles down to make room. The corner resize handle snaps the tile's bottom edge to a nearby neighbor. Choose **Resize → Match neighbor** to align it in one tap. **Auto place** returns the tile to its configured section and lets the panel position it automatically. Tiles can span up to three columns. When the display has fewer columns, tiles fit the available width and use the dashboard order. **Done** saves the layout in your browser and **Cancel** discards the changes.

Under **Settings → Tiles and buttons → Customize**, use the arrows to reorder actions within each set of controls. Use **All buttons** to set a tile's button appearance to **Default**, **Custom label**, or **Icon only**. The selector shows **Custom** when the tile uses a mix. Individual button labels and icon choices are remembered when you switch styles.

On a compatible light, tap the color swatch to open the picker. **Apply** sends the selected color. The tile shows the color reported by Home Assistant.

Use the arrow in the lower right of a light or media tile to show its extra controls. Media tiles show supported power, play, and pause actions by default. Under **Settings → Tiles and buttons**, use the tile's settings to adjust the color swatch and icon sizes. Weather tiles show current conditions and temperature. Widen one to at least two columns to also show daily forecasts when your weather provider offers them.

## Try the simulated dashboard

With Python 3.11 or newer, run `python preview_local.py`. Open the loopback URL shown in the terminal and use the simulated Home Assistant address and token printed there. This demo uses local fixtures.

## Other installation options

- **Docker Compose.** Run `docker compose up -d --build` and open `http://127.0.0.1:8099/`. Retrieve the setup credential locally with `docker compose exec panel cat /data/access.json`. Use the generated admin credential to open the wizard, then create a separate panel account.
- **Windows.** Install Python 3.11 or newer with Python Launcher, run `.\start-windows.ps1` in PowerShell, and open `http://127.0.0.1:8099/`. The generated setup credential is in `private/access.json`.
- **LAN HTTPS for self-hosted installs.** Docker can use the `https` profile with a trusted certificate at `private/tls.crt` and key at `private/tls.key`. On Windows, use the included `tls-proxy.py`. Connect on port 8443 using a name or IP covered by the certificate.

## Testing and compatibility

Run `python -B -m unittest discover -s simple_ha_panel`. Run `python -B test_browser.py` and `node --expose-internals check_es5.js` from `simple_ha_panel/` for browser mock and JavaScript syntax checks. Home Assistant Ingress on a current browser is the recommended setup path. Older browsers may require direct LAN HTTPS with a trusted certificate and supported TLS. Physical compatibility varies by device and browser.

## License

[MIT](LICENSE). Third-party dependencies have their own licenses.
