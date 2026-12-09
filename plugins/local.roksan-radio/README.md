# Roksan Radio for Omarchy

Native Omarchy bar plugin for **Roksan - Woonkamer**. It loads the player's
TuneIn radio favourites and BluOS radio presets, removes duplicates, and plays
the selected station directly on the amplifier.

Click **♫ Roksan** in the bar to choose a station and use **Play**, **Pause**,
**Stop**, **− Volume**, and **+ Volume**. Volume changes in 2 dB steps.
Middle-click the bar button to play/pause, right-click to stop, or scroll to
change volume. Tab between controls; Enter/Space activates them; Escape closes
the panel. Closing the panel leaves the amplifier playing.

Favourites reload when the panel opens, once a minute while open, and when
you click **Refresh favourites**. Playback state refreshes every two seconds
while open and every five seconds while closed. New stations should be saved
as TuneIn favourites or BluOS radio presets. TuneIn podcasts are excluded.
Live radio resumes at the current broadcast after a pause.

The plugin uses the existing Python 3 installation and Omarchy's UI components.
It tries `Roksan-Woonkamer.local:11000`, then `192.168.1.113:11000`, and verifies
MAC address `90:56:82:02:2D:81` before issuing any command. It does not start
playback or change volume when loaded. Explicit Play or station selection also
unmutes the player at its remembered volume. The last station is saved in
`~/.local/state/omarchy/roksan-radio.json`, so Play can restart it after Stop
even after the desktop reloads (BluOS itself clears the stream on Stop).

## Install locally

Copy `manifest.json`, `BarWidget.qml`, and `roksan_radio.py` to
`~/.config/omarchy/plugins/local.roksan-radio/`, then run:

```sh
omarchy plugin validate ~/.config/omarchy/plugins/local.roksan-radio
omarchy-shell shell rescanPlugins
omarchy plugin enable local.roksan-radio --after local.anp-journaal
```

Disable with `omarchy plugin disable local.roksan-radio`. This removes its bar
entry without stopping audio. Plugin files are user-owned and survive Omarchy
updates. No changes are needed under `/usr/share/omarchy/`.

## Diagnostics

```sh
python3 ~/.config/omarchy/plugins/local.roksan-radio/roksan_radio.py status
python3 ~/.config/omarchy/plugins/local.roksan-radio/roksan_radio.py favourites
python3 ~/.config/omarchy/plugins/local.roksan-radio/roksan_radio.py pause
python3 -m unittest discover -s tests -v
```

The backend emits JSON, uses bounded HTTP requests without an HTTP proxy, and
reports an offline device or unavailable favourites in the panel. If TuneIn is
temporarily unavailable, saved BluOS radio presets remain available.

Protocol reference: [BluOS Custom Integration API v1.7](https://content-bluesound-com.s3.amazonaws.com/uploads/BluOS-Custom-Integration-API_v1.7.pdf).
