# Simple HA Panel setup

## First run

Select **Start → Open Web UI** on the app page. If the app has no saved dashboard, Ingress opens the setup wizard. Save a panel account, connect to Home Assistant with your server URL and long-lived access token, and choose devices. Use **Validate and save dashboard → Finish setup**.

Use **All Devices & Entities** to select individual devices or **Scan HA Dashboard** to start with a dashboard view. The scan lists actions it cannot map. For custom actions, add existing Home Assistant scripts, scenes, or buttons.

## Optional direct LAN access

Ingress works without publishing a network port. For an older device that cannot open Ingress, place a trusted TLS certificate and private key at `/ssl/simple-ha-panel/server.crt` and `/ssl/simple-ha-panel/server.key`. The certificate must cover the hostname or IP you enter.

Enable `lan_https` in **Configuration** and map container port 18443 under **Network** to an available host port. Restart the app. Open `https://HOST:PORT/` on your device and sign in with the panel account created in the wizard. If another installation already uses 18443, use a different host port.

Sign in once after upgrading from 1.1.9 or earlier. A direct LAN session is saved for the browser and survives panel restarts. It renews while you use the dashboard and expires after about 90 days of inactivity. Use **Settings → Sign out** to revoke that browser's session. Changing the panel password revokes all panel sessions. Ingress uses Home Assistant's separate sign-in.

After waking from standby or after a connection interruption, the dashboard checks Home Assistant again before enabling controls. Use **Retry connection** to check immediately. The panel never resends a device command during recovery.

To finish setup on an older browser, reopen the wizard through Ingress after the restart. Wait for **LAN HTTPS is ready**, enter the hostname or IP covered by your certificate, and choose **Generate one-time setup code**. Open the pairing link on the old device and enter the code within five minutes. If setup is already complete, use **Open LAN dashboard** and sign in to the existing panel account. The device needs to trust the certificate. Keep the HTTPS port on your private network.

## Device actions

The dashboard uses the services and capabilities reported by Home Assistant. Keep **Read only** enabled in app configuration if you only want to display states. Map wake and graceful shutdown explicitly. A protected outlet uses a confirmation before cutting power. The computer feedback is shown as a warning if the computer is online or its state is unverified. You can confirm Off in either case, and it sends the mapped outlet action immediately.

## Updates and backup

Back up the app through Home Assistant before updating, then use the update button on the app page. A local preview and a repository install keep separate app data. Use the wizard for a clean setup. Bring across a pending power ledger only through a deliberate migration.
