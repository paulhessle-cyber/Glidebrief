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

# Keeping the relay running

The relay (`.github/workflows/metar.yml`) is meant to run every 10 minutes. GitHub's
scheduler only manages about one run a day for this repo, though, so the NOTAMs, launch
heights and backup copies it publishes can be many hours old. A cron job can start it
every 15 minutes instead, through GitHub's API. Either way takes about 5 minutes.

**1. Make a token that can only start this repo's workflows.** On GitHub:
**Settings → Developer settings → Personal access tokens → Fine-grained tokens →
Generate new token**.
- Repository access: **Only select repositories → Glidebrief**.
- Permissions: **Actions → Read and write**. Nothing else.
- Expiry: up to a year. Set yourself a reminder to renew it.

Copy the token.

**2a. Run it from the droplet** (over SSH):

```sh
umask 077; nano ~/.glidebrief-token    # paste the token on one line, then save
crontab -e                            # and add this line:
*/15 * * * * curl -fsS -X POST -H "Authorization: Bearer $(cat $HOME/.glidebrief-token)" -H "Accept: application/vnd.github+json" https://api.github.com/repos/paulhessle-cyber/Glidebrief/actions/workflows/metar.yml/dispatches -d '{"ref":"main"}'
```

**2b. Or use [cron-job.org](https://cron-job.org)** (free, no SSH). Create a cron job:
- URL: `https://api.github.com/repos/paulhessle-cyber/Glidebrief/actions/workflows/metar.yml/dispatches`
- Schedule: every 15 minutes.
- Under Advanced:
  - Request method: **POST**.
  - Headers: `Authorization: Bearer <your token>` and `Accept: application/vnd.github+json`.
  - Request body: `{"ref":"main"}`.

The relay's runs then show up under the repo's **Actions** tab every 15 minutes. It still
fetches NOTAMs from NATS no more than every 25 minutes, since NATS regenerates them hourly.
