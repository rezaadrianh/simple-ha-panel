# Simple HA Panel

A touch-friendly web dashboard for Home Assistant. Configure device tiles, view current states, adjust supported lights, and open a camera on demand. The panel also offers a clock standby screen and asks for confirmation before sending power commands to a computer or protected outlet.

## Screenshots

The screenshots show simulated devices in desktop Chrome at phone-sized viewports.

![Dashboard in portrait with simulated lighting controls](docs/dashboard-portrait.png)

![Clock standby in landscape](docs/standby-landscape.png)

## Try the demo

With Python 3.11 or later, run this command from the project directory.

```sh
python simple_ha_panel/server.py
```

Open http://127.0.0.1:8086/ on the same computer. The demo uses simulated states and actions.

## Install

### Docker Compose

```sh
docker compose up -d --build
docker compose exec panel cat /data/access.json
```

Open http://127.0.0.1:8099/ on the host. Sign in as `admin` for setup and as `panel` for device controls. Use the generated passwords in `access.json`. The `panel-data` volume keeps the configuration across updates.

### Windows

Install Python 3.11 or later with Python Launcher. Run the following from PowerShell in the project directory.

```powershell
.\start-windows.ps1
```

Open http://127.0.0.1:8099/. The generated passwords are in `private/access.json`. Keep the PowerShell session open while using the panel.

### Home Assistant OS

[![Add Simple HA Panel to Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Frezaadrianh%2Fsimple-ha-panel)

The app targets Home Assistant 2026.12 or later on amd64 and aarch64. In Home Assistant, open **Settings → Apps → Install app → ⋮ → Repositories** and add `https://github.com/rezaadrianh/simple-ha-panel`. Find **Simple HA Panel** and select **Install**. Set two distinct ASCII passwords of at least 16 characters under **Configuration**, then start the app and open its web UI. The dashboard uses the Home Assistant Ingress session. Setup asks for the app's admin password. Install later updates from the app's page in Home Assistant.

For direct access from older Safari, place a trusted certificate and its private key in `/ssl/simple-ha-panel/server.crt` and `/ssl/simple-ha-panel/server.key`. Enable `lan_https` in the app configuration, map TCP port 18443 under **Network**, and restart the app. Open the HTTPS URL using the address or hostname covered by the certificate. Sign in as `panel` with the configured panel password. Keep the port on your private network.

An app installed from a local folder has a separate app identity from the repository app. Back up the local app data before moving deployments. Import its mappings and migrate the power ledger before enabling actions.

For the local folder and install workflow, see the [Home Assistant local app guide](https://contributors.home-assistant.io/apps/first-app/). For the repository-based installation workflow, see the [repository guide](https://contributors.home-assistant.io/apps/guides/repository/).

### Access from another device

For Docker, place your trusted server certificate and private key in `private/tls.crt` and `private/tls.key`. Start the HTTPS profile.

```sh
docker compose --profile https up -d --build
```

On Windows, keep the panel running and start the HTTPS proxy in another PowerShell session.

```powershell
.\.venv\Scripts\python.exe tls-proxy.py --cert private/tls.crt --key private/tls.key
```

Open the panel on port 8443 using the hostname covered by the certificate. Restrict access to your private network. For a private CA, install and trust its public certificate on the client device. Keep the CA private key separate. Use direct HTTPS when the device cannot load the Home Assistant frontend for Ingress.

## Configure devices

1. Enter the Home Assistant URL and a long-lived access token for a dedicated account. Use HTTPS if available. Enter the token again if you change the server address.
2. Select **Connect and list entities**. Choose entities and add tiles, then edit their names and order in the preview. The setup page can import and export tile mappings without the token.
3. For computer controls, select the existing Wake or Shutdown actions. For a protected outlet, select the independent binary sensor that reports whether the connected computer is online. Verify the mappings before use. The panel blocks outlet shutdown when the computer is online or its state cannot be verified.
4. Optionally select a camera, then choose **Validate and save**. Open the dashboard.

## Updates and testing

Back up the private data directory or the Docker `panel-data` volume before updating. Keep the backup out of the repository. For Docker HTTPS updates, rebuild the panel and restart the HTTPS proxy if you updated its configuration.

```sh
docker compose --profile https up -d --build
docker compose --profile https restart https
```

To run the automated tests, use this command from the project directory.

```sh
python -B -m unittest discover -s simple_ha_panel -p "test_*.py"
```

The tests use a simulated Home Assistant server. This preview has automated test coverage and a Windows launcher smoke test. Docker HTTPS upgrades, Home Assistant OS Ingress, and physical iPhone 6 Safari testing are pending.


## License

Simple HA Panel is licensed under the [MIT License](LICENSE). Third-party dependencies follow their own licenses. [Waitress 3.0.2](https://pypi.org/project/waitress/3.0.2/) is installed separately under the Zope Public License 2.1. The container build refers to Python and Nginx images supplied by their respective publishers.
