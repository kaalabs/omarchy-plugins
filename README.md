# Omarchy Custom Plugins

Personal collection of Omarchy shell plugins, configs, and a one-command fresh-machine setup script.

## Included Plugins

| Plugin ID | Name | Version | Description |
| --- | --- | --- | --- |
| `local.anp-journaal` | Radio Journaal | 1.7.0 | ANP / NPO Radio 1 news bulletin player supporting **Computer**, **Roksan - Woonkamer** (BluOS), and **De soundbar** (Sony HT-ZF9 / Google Cast), with a daily alarm clock (12s chime + personal Dutch greeting + latest news) and unplayed-news indicator. |
| `local.roksan-radio` | Roksan Radio | 1.0.0 | Play BluOS radio favourites on Roksan - Woonkamer with transport and volume controls. |
| `local.brownnoise` | Brown Noise | 1.1.0 | Stream brownnoise.com audio to Roksan - Woonkamer via a local user service. |
| `miguel.cliamp-nowplaying` | Cliamp Now Playing | 1.0.0 | Now-playing bar widget and controls for `cliamp` (MIT, by Miguel). |
| `omamail` | Omamail | 0.6.0+local | Native Omarchy email client (MIT, by Jason Lee) with local IMAP/quarantine improvements. |

> **No secrets are stored in this repository.** Mail accounts, OAuth clients, keyrings, caches, and the Brown Noise stream token are excluded.

## Fresh Machine Setup

Run inside an Omarchy desktop session as your normal user (**not** `sudo`).

### 1. Clone the repository

```bash
git clone https://github.com/kaalabs/omarchy-plugins.git
cd omarchy-plugins
```

### 2. Dry-run check (validates manifests, dependencies, and target paths)

```bash
python3 setup.py
```

If any Arch/Omarchy packages are missing, `setup.py` prints the exact `omarchy pkg add ...` command. Typical packages:

```bash
omarchy pkg add mpv libnotify ffmpeg cliamp socat libsecret openssl curl xdg-utils
```

### 3. Install

Install all 5 plugins (recommended):

```bash
python3 setup.py --apply
```

Or install only the 3 custom `local.*` plugins:

```bash
python3 setup.py --apply --only-local
```

Or pick specific plugins:

```bash
python3 setup.py --apply --plugins local.anp-journaal local.roksan-radio
```

`setup.py`:
- Validates every plugin manifest with `omarchy plugin validate` before changing anything.
- Refuses to overwrite existing plugin directories or follow symlinks.
- Backs up your current `~/.config/omarchy/shell.json` under `~/.config/omarchy/backups/plugin-setup-*/` and merges only the selected bar widgets while keeping all other machine settings intact.
- Generates a fresh random secret token for Brown Noise and leaves the daily alarm and autoplay timers disabled until you turn them on.

## Post-Install Steps

### Firewall rules (UFW) for local LAN streaming

If `ufw` is enabled, allow your local audio devices to fetch streamed MP3s from this PC (verify the current IPs on your router/devices):

```bash
# Roksan - Woonkamer (Brown Noise on 18764, Radio Journaal on 18765)
sudo ufw allow from 192.168.1.123 to any port 18764 proto tcp comment "Brown Noise Roksan"
sudo ufw allow from 192.168.1.123 to any port 18765 proto tcp comment "Radio Journaal Roksan"

# De soundbar / Sony HT-ZF9 (Radio Journaal via Google Cast on 8765)
sudo ufw allow from 192.168.1.185 to any port 8765 proto tcp comment "Soundbar Cast"
```

### Brown Noise service

The systemd user service is installed but left off by default. Enable and start it when ready:

```bash
systemctl --user enable --now omarchy-brownnoise.service
```

### Radio Journaal alarm & autoplay

Enable the daily alarm from the Radio Journaal bar panel, or via CLI:

```bash
anp-journaal alarm on
anp-journaal alarm 07:30
anp-journaal output soundbar   # or roksan / computer
anp-journaal doctor
```

### Cliamp & Omamail

- **Cliamp:** install `cliamp`; the widget automatically installs its `next-track.lua` helper on first load (restart `cliamp` once afterward).
- **Omamail:** click the envelope icon in the bar to sign in to your mail accounts again (OAuth/IMAP credentials are stored in your local keyring, never in this repo).

## Updating This Repository From an Active Machine

After modifying plugins on your active machine, sync changes back into this repo, run the tests, and push:

```bash
python3 sync_from_system.py
python3 -m unittest discover -s tests -v
git status
```
