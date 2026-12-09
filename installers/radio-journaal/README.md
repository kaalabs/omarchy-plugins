# Radio Journaal for Omarchy

A user-installable Omarchy plugin for the latest Dutch radio news. Choose between
**ANP Journaal · 538** and **NPO Radio 1 - Laatste Journaal**. It plays the selected
bulletin from the beginning. The existing `anp-journaal` command and plugin ID
remain compatible with your installation.

## Install

Extract the archive, open a terminal in its directory, and run:

```sh
./install.sh
```

Run as your normal desktop user, **not** with `sudo`. The installer asks `pacman`
for missing `python`, `mpv`, and `libnotify` packages. Only this dependency step
uses `sudo`; all plugin files stay in your home directory. No AUR package, pip
package, API key, remote script execution, account, or subscription is needed.
Python 3.10 or newer is required.

When Omarchy's native Quattro plugin commands are available, the installer
validates the manifest, installs `local.anp-journaal`, rescans plugins, and
attempts to enable the bar widget. Without the native API, it installs the same
player as an app-launcher entry and CLI. An optional Waybar module is provided.
It does not upgrade Omarchy or edit its core files, keyboard shortcuts, or your
existing Waybar configuration.

After installation:

```sh
~/.local/bin/anp-journaal doctor
~/.local/bin/anp-journaal play
```

The installer does not start audio or enable recurring autoplay. Re-running it
updates the program without replacing existing preferences.

## Use

**Native bar:** left-click the `ANP` or `NPO 1` label to open one panel with the
news sources, audio outputs, and **Afspelen** (Play) and **Stoppen** (Stop) buttons.
Choose a news source and
an audio output under **Afspelen op**: **Computer** or **Roksan - Woonkamer**.
Computer uses your default audio output and remains the initial default.
The menu remembers both choices and shows new-bulletin availability.
The bar label is `ANP` or `NPO 1`, depending on your selection. Left-clicking
again closes the panel; closing it leaves playback running. Right-click,
middle-click and scrolling on the bar label have no action. Use the panel's
buttons to play or stop; the panel stays open and shows playback/loading status.

Choosing another audio output stops this plugin's current bulletin and saves
the selection without starting audio. The tooltip shows the selected output.
CLI equivalents are `anp-journaal output computer` and `anp-journaal output roksan`.

Roksan playback uses BluOS on port 11000 and verifies the living-room player's
MAC address before sending controls. The downloaded MP3 is temporarily served
from this computer on TCP port **18765**, with a private URL accessible
only to that player; no folders or other files are shared. Both devices must be
on the same network and the computer must stay awake during playback. The server
closes when playback ends or you stop it. This also handles NPO's expiring URLs
and required download headers. The amplifier keeps its own volume; explicit
playback unmutes it if necessary. Stop only affects this plugin's recording,
so a radio station selected from another controller is left playing.
An unavailable streamer produces an error without falling back to computer audio.

On computers using UFW, allow the streamer to reach that port (replace the IP
if its DHCP address changes):

```sh
sudo ufw allow from 192.168.1.123 to any port 18765 proto tcp comment 'Radio Journaal Roksan woonkamer'
```

Protocol reference: [BluOS Custom Integration API v1.7](https://content-bluesound-com.s3.amazonaws.com/uploads/BluOS-Custom-Integration-API_v1.7.pdf).

### Daily alarm clock

Enable **Wekker** in the same panel, enter a local 24-hour time as **HH:MM**, and
choose **Tijd opslaan** (or press Enter). The alarm repeats daily and remembers
its setting. It is off by default. The panel and tooltip show the saved time.
At that time a bundled, gentle harp passage
plays for **30 seconds**, including a **7-second fade-in** and **2-second fade-out**,
then a Dutch voice greets **Caroline en Remco**, followed by the latest bulletin
from the selected source on the selected output. The alarm itself never marks a bulletin heard.
Ordinary **Afspelen** continues to play news directly without an alarm.

The greeting uses the actual local time when the alarm starts: **Goedemorgen**
before 12:00, **Goedemiddag** from 12:00 until 18:00, and **Goedenavond** from
18:00 until midnight. This choice stays fixed if the harp crosses a boundary.
Microsoft's `nl-NL-FennaNeural` voice speaks at a gentle pace. All three complete
greetings are bundled locally, so daily playback requires no TTS service or API
key. Each recording is four seconds including its natural pause at the end.

**Stoppen**, switching source/output, or disabling the alarm during ringing
cancels the current sequence, including the greeting and following news. Stop leaves the
daily schedule enabled for tomorrow; the Wekker switch disables that schedule.
The amplifier and computer keep their existing volume settings.

A systemd user timer runs independently of whether the panel is open or the
shell is reloading. The user must be logged in and the computer awake; the
timer does not wake or power on devices. Missed alarms are not replayed at the
next login. Only one alarm is triggered for a given local date/time, including
a repeated hour at the end of daylight saving time. News is fetched after the
alarm, so a slow publisher can cause a short pause before the bulletin.

CLI: `anp-journaal alarm on`, `anp-journaal alarm 07:30`,
`anp-journaal alarm off`; `anp-journaal alarm` shows the saved setting.
Units: `anp-journaal-alarm.timer` and `anp-journaal-alarm.service`.
The sound can be reproduced with `python3 generate_alarm.py` in the source
package (FFmpeg required only to regenerate it). First regeneration downloads
checksum-verified CC0 harp samples from a pinned revision of
[VSCO 2 Community Edition](https://github.com/sgossner/VSCO-2-CE) into `.harp-samples`.
Later regeneration and normal alarm playback work offline.
The original arrangement uses overlapping plucked strings and light room ambience,
inspired by the gentle harp character of the user's
[Hot Springs Harp reference](https://www.youtube.com/watch?v=HWfHsmyeJrU).
Harp samples: Versilian Studios / Sam Gossner and Ivy Audio / Simon Dalzell,
released under CC0. See `LICENSE` for sample credits.

To regenerate the greetings, use `generate_greetings.py` with FFmpeg and
`edge-tts==7.2.8` in a Python virtual environment. Generation sends only the
three greeting phrases to Microsoft's Edge speech service. The source package's
`.greeting-sources` folder retains voice settings, word timing metadata and the
original synthesized recordings. None of these tools is needed for playback.

Choosing another source stops this plugin's current playback and remembers the
new selection. It does not start audio. Listening history and cached metadata
are stored separately for each source, preserving your existing ANP history.

The widget checks both sources on startup and every minute. A highlighted dot
(`● ANP` or `● NPO 1`) means the selected source's latest bulletin is unplayed.
The dot clears once audio starts; listening history survives shell restarts and
logins. Older or stale bulletins are not advertised as new. The tooltip includes
the bulletin's title and publication time. A problem with one source does not
prevent the other source from being checked or played.

The label shows `… ANP` while loading, `■ ANP` while playing, and `! ANP` on
an error. The new-bulletin dot can accompany these labels, including when a newer
bulletin arrives during playback. Background checks only fetch feed metadata;
they do not play audio or send notifications. A failed check keeps the last known
availability until that bulletin exceeds the configured age limit. Each monitor
uses the same playback state.

**App launcher:** press your app-launcher shortcut (normally Super+Space), search
for **ANP Journaal**, and launch. Opening it again toggles playback off.

**Terminal:** add `~/.local/bin` to your PATH if it is not already present, or use
the full path as shown above.

```sh
anp-journaal play                 # Fetch and play the newest published bulletin
anp-journaal toggle               # Play, or stop when already loading/playing
anp-journaal stop                 # Stop only this player's process group
anp-journaal latest               # Fresh title, Amsterdam time, and audio URL
anp-journaal latest --json        # Machine-readable metadata
anp-journaal check                # Refresh availability without audio/notifications
anp-journaal check --all          # Refresh both sources independently
anp-journaal source              # Show the selected source
anp-journaal source npo-radio1    # Select NPO Radio 1 without starting audio
anp-journaal source anp           # Select the existing 538-ANP source
anp-journaal status               # Local status, without a network request
anp-journaal play --foreground    # Wait for completion and print failures
anp-journaal doctor               # Check mpv, preferences, and the live feed
```

Launching Play twice cannot overlap two bulletins. Playback uses the default
system audio output and its own volume, without changing your master volume or
stopping other media players. Other audio is not automatically paused/ducked.
A desktop notification identifies the bulletin once playback begins.

## Optional automatic playback of new bulletins

```sh
anp-journaal autoplay on
anp-journaal autoplay status
anp-journaal autoplay off
```

This enables a **systemd user timer** for the selected source, which checks about once a minute when not
already playing. Enabling it plays the current bulletin if it has not previously
been heard, then plays subsequent publications once as they become available.
It is tied to your user session; no system-wide service or root cron job is used.
Autoplay can still sound while your desktop is locked. Use `autoplay off` to stop
future checks and `stop` to stop a bulletin already in progress.

A publication is recorded as heard when playback starts (or a short clip finishes
successfully). Deliberately stopping it will not cause the timer to replay it.
An older publication, including a feed rollback, is never automatically replayed.
Manual `play` intentionally permits replaying the latest bulletin.

The timer is not synchronized to the top of the hour: this deliberately tolerates
publisher upload delays. It cannot play a bulletin before the publisher releases
it into the feed. Timer enablement persists across logins; no user lingering is
configured by this plugin.

## How "newest" is determined

1. For ANP, fetch the public RSS feed on every Play, autoplay check, or native bar feed check, asking intermediaries
   to revalidate rather than relying on a cached RSS copy.
2. Parse actual publication timestamps, normalize their timezones, and select the
   newest valid MP3 enclosure. Feed order and titles such as "21 uur" are not used
   as clocks. Future timestamps more than two minutes ahead are ignored.
3. By default refuse a newest bulletin older than **120 minutes**. A feed failure
   never silently plays a locally cached recording or switches to another source.
4. Download that selected recording, verify an MP3 header, and play it from the
   beginning. The temporary recording is removed after ordinary completion or Stop.

The ANP source is the public **538-branded ANP bulletin**, not an ANP customer-only
unbranded feed. "Newest" means the newest valid publication in that public feed,
not a claim to have access to every ANP broadcast edition. Provider jingles or
advertisements, if included in the publisher's audio, are not stripped.

The ANP backup URL is the canonical hosting URL for the **same** 538 feed,
not another news outlet. It can help with a redirect failure but cannot fix an
outage of the publisher's hosting service.

For **NPO Radio 1 - Laatste Journaal**, the plugin uses the same public
`/api/latestNews` route and progressive MP3 as the site's “Laatste journaal”
button. Its signed audio link expires after a few minutes, so each check/play
obtains a fresh one using the player request headers and byte-range requests.
The MP3's actual `Last-Modified` timestamp identifies the bulletin and enforces
the same age limit. A changed signature alone does not count as new news.
The plugin checks the timestamp again during download, avoiding incorrect
listening history if the hourly MP3 is replaced while loading.

To deliberately override the stale-news check once:

```sh
anp-journaal play --allow-stale
```

## Configuration

Edit `~/.config/anp-journaal/config.json` (or the corresponding `XDG_CONFIG_HOME`):

```json
{
  "source": "anp",
  "feed_url": "https://omny.fm/shows/538-anp/playlists/podcast.rss",
  "npo_latest_url": "https://www.nporadio1.nl/api/latestNews",
  "max_age_minutes": 120,
  "volume": 80,
  "notifications": true,
  "network_timeout": 15
}
```

Volume is 0–100. `source` is `anp` or `npo-radio1` and is saved by the source menu.
`feed_url` is the ANP RSS URL; `npo_latest_url` is the NPO player metadata API.
A replacement ANP feed must be a public
HTTPS RSS feed with dated HTTPS MP3 enclosures. Pointing it to a different provider
naturally changes which news you hear. Do not put passwords or tokens in a feed URL.

## Optional keyboard shortcut

Add a non-conflicting binding to your own `~/.config/hypr/bindings.conf`:

```ini
bindd = SUPER ALT, N, ANP Journaal play or stop, exec, $HOME/.local/bin/anp-journaal toggle
```

The installer does not add or override any binding. Choose another key if that
combination is already used, then reload Hyprland's configuration as usual.

## Optional Waybar module (older Omarchy)

Installation writes a module definition to:

```text
~/.local/share/omarchy-anp-journaal/waybar.jsonc
```

Merge that object's `custom/anp-journaal` member into your existing Waybar JSONC
configuration and add `"custom/anp-journaal"` to your chosen `modules-right`,
`modules-center`, or `modules-left` array. Reload Waybar. The module has the same
left-click/right-click controls as the native widget. It inherits your theme;
no stylesheet change is required. Do not replace your complete Waybar config
with the fragment.

## Native plugin management

Native widget ID: `local.anp-journaal`.

```sh
omarchy plugin validate ~/.config/omarchy/plugins/local.anp-journaal
omarchy plugin enable local.anp-journaal
omarchy bar move local.anp-journaal --section right
omarchy plugin disable local.anp-journaal
```

Disabling the bar widget hides it but leaves CLI playback and optional autoplay
available. It does not stop a bulletin already playing.

This archive also has a repository-ready root `manifest.json`, QML entry point,
and self-contained backend. A git checkout installed by `omarchy plugin add`
can run the widget directly with `python3` and `mpv` already installed. Omarchy's
native plugin loader does not run install hooks: use `./install.sh` for the
additional CLI, launcher, configuration file, and timer integration. No repository
has been created or published on your behalf.

## Uninstall

```sh
anp-journaal uninstall
# Or, from the original extracted package:
./uninstall.sh
```

This stops the player, disables the optional timer, removes generated user-local
files and the native widget, and leaves your preferences, heard-publication
history, and logs intact. System packages are not removed. Any optional Waybar
fragment or keyboard shortcut you added manually must be removed manually.

## File locations and privileges

With default XDG directories:

- Program: `~/.local/share/omarchy-anp-journaal/`
- Command: `~/.local/bin/anp-journaal`
- Native widget: `~/.config/omarchy/plugins/local.anp-journaal/`
- Preferences: `~/.config/anp-journaal/config.json`
- Launcher: `~/.local/share/applications/anp-journaal.desktop`
- Optional timer/service: `~/.config/systemd/user/anp-journaal-autoplay.*`
- History and log: `~/.local/state/anp-journaal/` (separate last-played file per source)
- Metadata/temporary audio: `~/.cache/anp-journaal/`
- Control state: `$XDG_RUNTIME_DIR/anp-journaal-runtime/`, with a private cache fallback.

All processes run with your ordinary user permissions. Network requests go to
the configured publisher and its HTTPS redirects/audio CDN. The publisher sees
ordinary feed/audio requests. No telemetry, credentials, microphone, background
recording, or AI service is involved. Feed URLs are never passed to a shell.
Downloaded audio is bounded at 25 MiB and explicitly decoded as MP3. Abrupt
SIGKILL/power loss can leave temporary files in the cache or `/tmp`.

## Tests and verification limits

Run the included offline tests:

```sh
python3 -m unittest discover -s tests -v
```

Tests cover selection, timezone handling, malformed and stale feeds, unsafe URL
rejection, deduplication, installer idempotency, ownership checks, and process
control. End-to-end tests use a local HTTPS fixture and an MPV protocol test double;
they are not a claim that your real desktop speakers or Quattro runtime were tested.
See `TEST-REPORT.md` for the build-time results.

This package was built in an isolated Debian execution environment, not inside
the target Omarchy desktop. Direct outbound network access and the real mpv/QML
runtime were unavailable there. The public 538-ANP page and its RSS link were
verified through the web browser, but a live RSS/audio playback round trip from
the package could not be performed in that environment. Run `anp-journaal doctor`
and `anp-journaal play --foreground` on your machine to verify that final step.

## References checked on 7 September 2026

- Publisher identification and current bulletin listing:
  https://omny.fm/shows/538-anp
- Publisher playlist and RSS subscription link:
  https://omny.fm/shows/538-anp/playlists/podcast
- Omarchy native plugin runtime contract and manual installation:
  https://github.com/omacom/omarchy/blob/quattro/shell/README.md
- Native widget base and button API:
  https://github.com/omacom/omarchy/blob/quattro/shell/Ui/BarWidget.qml
  https://github.com/omacom/omarchy/blob/quattro/shell/Ui/WidgetButton.qml
- Quickshell process interface:
  https://quickshell.org/docs/v0.3.1/types/Quickshell.Io/Process/
- NPO Radio 1 “Laatste journaal” player and metadata (verified 8 September 2026):
  https://www.nporadio1.nl/gemist
  https://www.nporadio1.nl/api/latestNews
- mpv command line and JSON IPC:
  https://mpv.io/manual/stable/

MIT-licensed plugin code. ANP/538 audio remains the publisher's content. This
project is not affiliated with ANP, Radio 538, or Omarchy.
