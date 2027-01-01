# Changelog

## 1.1.11

- Choose from 66 icons for tiles and buttons, including a joystick, game controller, standby display, LED strip, and robot vacuum.
- Browse icons by category and preview your selection. Existing icon selections carry over.

## 1.1.10

- Persist direct LAN sign-in across browser closures and app restarts.
- Recover dashboard state after a stalled request, network interruption, or standby.

## 1.1.9

- Snap the bottom edge of a tile to a neighboring tile when resizing.
- Match a neighboring tile's height from the Resize menu.

## 1.1.8

- Reflow tiles in their dashboard order when the number of columns changes, keeping leading wide tiles visible at the top.
- Insert tiles into occupied rows in Edit Layout and make room for the displaced tiles.

## 1.1.7

- Snap dragged tiles to dashboard columns and nearby tile edges, including empty slots between tiles.
- Reduce the size of the buttons that show and hide extra tile controls.

## 1.1.6

- Edit Layout keeps dashboard tile sizes and spacing. Compact handles and a shared toolbar provide move and resize controls.
- Dropping a tile into empty space keeps neighboring tiles in their existing slots and shows when the tile cannot fit.

## 1.1.5

- Drop tiles into empty dashboard space and save their positions, with an option to return a tile to automatic placement.
- Reorder buttons within a tile and set their presentation together, with a Custom indicator for mixed styles.

## 1.1.4

- Added a font-independent standard power icon and a preview in icon settings.

## 1.1.3

- Replaced the PC online lock on protected outlet Off with an explicit force-off confirmation.

## 1.1.2

- Improved optional LAN HTTPS setup and pairing links, including a clear restart prompt after port changes.

## 1.1.1

- Added a compact weather tile with up to five daily forecasts when widened.
- Added more icons, separate power on and off glyphs, and adjustable icon and swatch sizes.
- Folded extra light and media controls to keep the dashboard compact.

## 1.1.0

- Added an Ingress-first setup wizard with dashboard scanning, entity selection, a panel account, and optional pairing for LAN browsers.
- Added dashboard Edit Layout, per-tile resizing, and browser-local layout preferences.
- Added a color swatch and picker for supported lights.
- Improved brightness synchronization, state refresh after standby, dashboard scan warnings, and protected power handling.
- Added a new app store icon and updated installation documentation.

## 1.0.5 preview

- Refresh the power ledger at activation during a migration.
- Block migration activation if the latest ledger contains an unresolved power action.
- Added a one-click link to add the app repository to Home Assistant.

## 1.0.4 preview

- Added startup import of private configuration and a consistent SQLite ledger snapshot for migration.

## 1.0.3 preview

- Documented installation and updates from the Home Assistant app repository.
- Added optional authenticated LAN HTTPS for Home Assistant OS.
- Added a read-only controls setting to support migration checks.

## 1.0.2 preview

- Added guided mappings for computer power, protected outlets, and paired scenes.
- Bound actions and confirmations to the dashboard configuration shown in the browser.
- Added configurable computer and server status indicators.
- Updated the Docker HTTPS proxy to resolve the backend again after its address changes.
- Added English installation instructions and demo screenshots.
