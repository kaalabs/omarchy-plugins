# Brown Noise voor Omarchy

Een native Omarchy 4-balkplugin voor **Roksan · Woonkamer**.

- Klik op **▶ Ruis** om Brown Noise af te spelen. Klik op **Ⅱ Ruis** om te pauzeren.
- Rechtsklik voor het paneel met aparte knoppen **Afspelen** en **Pauzeren**.
- De status volgt de echte speler, ook wanneer je via de BluOS-app een andere bron kiest.
- Automatisch herstel geldt alleen voor een door jou gestarte Ruis-sessie. Het volume en de bestaande afspeellijst blijven behouden.
- Afspelen vervangt de huidige audiobron. Pauzeren werkt alleen als deze Brown Noise-stream actief is.

## Werking

[BrownNoise.com](https://brownnoise.com/) herhaalt in de browser een opname van ongeveer
15 seconden. De plugin downloadt [dezelfde opname](https://brownnoise.com/sites/brownnoise/brown_noise_loop.m4a?v=a0bc663)
eenmalig en decodeert die naar PCM. Een lokale Python-dienst laat FFmpeg deze audio
continu herhalen en streamt die als 256 kbit/s MP3 naar de Roksan. Decoderen vóór
het herhalen voorkomt extra AAC-startvertraging bij elke herhaling. Er is geen
browser nodig en er worden geen synthetisch gegenereerde vervangende geluiden gebruikt.

**Deze computer moet aan blijven en verbonden zijn met het thuisnetwerk.** Een
vergrendeld scherm mag; bij slaapstand of afsluiten valt de stream weg. Na hervatten
uit slaapstand kan de actieve sessie automatisch herstellen; na een volledige computerherstart
klik je opnieuw op Afspelen. Na het downloaden is geen internet nodig om af
te spelen. De opname staat alleen in je lokale cache en is niet meegeleverd in dit project.

De bediening gebruikt de officiële [BluOS Custom Integration API](https://bluos.io/wp-content/uploads/2025/06/BluOS-Custom-Integration-API_v1.7.pdf).
Voor iedere opdracht wordt het apparaat herkend aan MAC-adres `90:56:82:02:2D:81`.
Er is precies één geconfigureerde hostnaam: `Roksan-Woonkamer.local`. Die wordt
eenmalig omgezet; daarna blijven alle opdrachten aan dat ene adres gebonden.
De stream-URL gebruikt automatisch het computeradres waarmee de Roksan bereikbaar is.
Gegroepeerde spelers moeten eerst in BluOS worden losgemaakt om uitsluitend de woonkamer te bedienen.
Een pauze bij een live stream kan door BluOS als gestopt worden weergegeven; opnieuw
afspelen start dezelfde doorlopende geluidslus.

## Automatisch herstel

Vanaf versie 1.1 bewaakt de achtergrondservice zowel de spelerstatus als het werkelijk
versturen van audio. Dit werkt onafhankelijk van de balk en het beeldscherm.

- Na netwerkverlies, een vastgelopen stream of een encoderfout wordt de Ruis-stream
  opnieuw aangeboden zodra de speler bereikbaar is. Ook een onterecht achtergebleven
  BluOS-status `stream` wordt herkend als er geen audio meer wordt verstuurd.
- De service controleert normaal elke 30 seconden. Bij fouten lopen de wachttijden
  op van 30 naar maximaal 60 seconden; pogingen blijven doorgaan zolang herstel aanstaat.
  Een nieuwe verbinding krijgt 30 seconden om op gang te komen. Iedere nieuwe poging
  controleert de apparaatidentiteit en bepaalt opnieuw het juiste lokale IP-adres.
- **Pauzeren in Ruis stopt ook het automatische herstel**, zelfs zonder verbinding.
  De pauze wordt dan bewaard en uitgevoerd zodra de speler weer bereikbaar is,
  uitsluitend als hij nog deze Ruis-stream gebruikt.
- Een andere audiobron, een gegroepeerde speler of een expliciete `pause`-status
  schakelt herstel uit. Een `stop` zonder waargenomen verbindings- of encoderfout
  wordt ook als bewuste stop behandeld. BluOS maakt niet elke stopreden zichtbaar:
  tijdens een netwerkstoring is de pauzeknop in Ruis de betrouwbare manier om herstel
  te annuleren.
- De afspeelkeuze wordt atomair bewaard in `~/.cache/omarchy/brownnoise/playback.json`.
  Een serviceherstart behoudt de actieve sessie. Een volledige computerherstart,
  ontbrekend of beschadigd statusbestand start nooit vanzelf muziek.

Tijdens herstel toont het paneel **Verbinding herstellen…**; Pauzeren blijft bruikbaar.
De balk leest de door de service bijgehouden status, zodat extra UI-verversingen geen
extra verzoeken naar de speler veroorzaken. De gewone CLI-opdracht `status` vraagt
de speler direct; `status --cached` leest dezelfde status als de balk.

Het journaal vermeldt herstelpogingen, geslaagd herstel en de reden van een gesloten
audioverbinding (bijvoorbeeld timeout, verbroken verbinding of gestopte encoder),
met tijdsduur, aantal bytes en betrokken IP-adressen. Het geheime streampad wordt niet gelogd.

## Installeren op deze machine

Vereist: Omarchy 4 / Quickshell, Python 3 en FFmpeg (allemaal al aanwezig).

```bash
python3 install.py
```

Het script maakt een back-up van de balkconfiguratie, installeert de plugin in
`~/.config/omarchy/plugins/local.brownnoise/`, downloadt de opname en schakelt de
gebruikersdienst `omarchy-brownnoise.service` in. De knop verschijnt naast Roksan Radio.
De plugin zelf vereist geen rootrechten of herstart. Bestaande configuratie blijft bij herinstallatie behouden.
Herinstalleren herstart de streamdienst. Vanaf versie 1.1 wordt een actieve Ruis-sessie
vervolgens hersteld. Bij de eerste upgrade vanaf 1.0 start je Ruis daarna één keer opnieuw.

Deze machine gebruikt UFW. Voor ontvangst door de Roksan is eenmalig deze gerichte
firewallregel nodig (het systeem kan om je wachtwoord vragen):

```bash
sudo ufw allow from 192.168.1.123 to any port 18764 proto tcp comment 'Brown Noise Roksan woonkamer'
```

De regel laat alleen deze speler toe. Als zijn IP-adres ooit wijzigt, pas dan ook
de regel aan; een DHCP-reservering voor de Roksan voorkomt dat.

Configuratie: `~/.config/omarchy/brownnoise.json` (hostnaam, apparaatidentiteit,
poort en een lokaal gegenereerde geheime streampadcode). Cache:
`~/.cache/omarchy/brownnoise/`. De dienst luistert op TCP-poort **18764** en biedt
alleen de audio aan via het geheime pad. Hij biedt geen netwerkbediening van de
speler of toegang tot andere bestanden. Er is geen portforwarding nodig.

Privacy: geen analytics, accounts of cloudbediening. Alleen de eerste audio-download
gaat naar brownnoise.com; daarna blijven audio en bedieningsverkeer in je thuisnetwerk.
De opname blijft eigendom van de oorspronkelijke rechthebbende; de MIT-licentie
hieronder geldt alleen voor de plugincode.

## Controleren

```bash
python3 -m unittest -v
python3 ~/.config/omarchy/plugins/local.brownnoise/brownnoise.py status
systemctl --user status omarchy-brownnoise.service
journalctl --user -u omarchy-brownnoise.service -n 30
```

De opdracht `status` leest alleen. `play`, `pause` en `toggle` bedienen de speler.
Verbindingsfouten verschijnen in het paneel. De lokale dienst herstelt na een crash
en hervat uitsluitend een nog actieve Ruis-sessie volgens de regels hierboven.

De tests dekken netwerkuitval en herstel, vastgelopen status, encoderfouten, wijzigingen
van netwerkroute, serviceherstart, bewust pauzeren, pauzeren tijdens netwerkuitval,
andere bronnen, groeperen en ongeldige sessiestatus. Een integratietest gebruikt een
lokale BluOS-simulator, echte HTTP-verbindingen en FFmpeg; de echte Roksan wordt niet bediend.

## Uitschakelen

```bash
python3 ~/.config/omarchy/plugins/local.brownnoise/brownnoise.py pause
omarchy plugin disable local.brownnoise
systemctl --user disable --now omarchy-brownnoise.service
```

Verwijder desgewenst ook de bijbehorende firewallregel:

```bash
sudo ufw delete allow from 192.168.1.123 to any port 18764 proto tcp
```

De projectbestanden blijven in `/home/rrk/Work/brownnoise` staan.
