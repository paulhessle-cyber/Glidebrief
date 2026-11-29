# Launch logger (runs on the droplet)

FlightBook only records each flight's highest point. This logger measures the
launch itself: it listens to the live OGN feed around Pocklington, and for every
glider take-off it finds the top of the steep climb in the first couple of
minutes, the point that's obvious on a barograph. A thermal climb after
release isn't counted. The day's launches go to `launches.json` (times and
heights only, no aircraft IDs). The Glide Brief relay picks that file up and the
app matches each launch to its FlightBook flight by take-off time.

## Set up (about 5 minutes, over SSH)

```bash
sudo mkdir -p /opt/glidebrief && cd /opt/glidebrief
sudo curl -fsSLO https://raw.githubusercontent.com/paulhessle-cyber/Glidebrief/main/droplet/launchlog.py
sudo curl -fsSLO https://raw.githubusercontent.com/paulhessle-cyber/Glidebrief/main/droplet/glidebrief-launchlog.service
sudo python3 -m venv venv && sudo venv/bin/pip install ogn-client
```

Choose where the file goes. It needs to be somewhere your web server already
serves. The easiest place is next to the thermals map: edit `GB_OUT` in the
service file to that folder, so the file appears at
`https://odds.formintel.co.uk/thermals/launches.json`.

```bash
sudo nano glidebrief-launchlog.service          # set GB_OUT
sudo cp glidebrief-launchlog.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now glidebrief-launchlog
journalctl -u glidebrief-launchlog -f           # each launch shows up as "launch at 10:15:03: top 452 m ..."
```

Then tell the relay where the file is. In the Glidebrief repo on GitHub, go to
**Settings → Secrets and variables → Actions → Variables** and add a repository
variable called `LAUNCHES_URL` with the file's address. The next relay run
picks it up.

## Notes

- Needs Python 3.9 or later. It runs as one small Python process.
- It only follows gliders (FLARM aircraft type 1), and skips anything with
  OGN's no-tracking flag.
- Take-off is logged when a glider reaches 50 km/h within 2.5 km of the airfield.
  Only launches it sees from the ground run onwards are measured.
- Tests: `python3 -m unittest test_launchlog.py` (no network needed).
