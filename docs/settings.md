# Settings

Most settings are on the phone page. Everything is also in `/etc/camcorder.conf`
on the Pi. To edit it:

```
sudo nano /etc/camcorder.conf
sudo systemctl restart camcorder
```

| Setting | Values | What it does |
|---|---|---|
| `standard` | `PAL` / `NTSC` | European camcorders (model name ending in E) are PAL |
| `input` | `0`, `1`, … | Which socket on the dongle. `sudo camcorder check` lists them |
| `aspect` | `4:3` / `16:9` | 16:9 only if you filmed in wide mode |
| `motion` | `normal` / `smooth` | 25 fps like the camcorder, or 50 fps (smoother, uses twice the processing) |
| `crf` | `18` | Picture quality. Lower is better and bigger |
| `preset` | `superfast` | Change to `ultrafast` if recordings stutter |
| `button_gpio`, `led_gpio` | `17`, `27` | Pins for the button and LED |
| `hotspot` | `auto` / `always` / `off` | When the Pi makes its own Wi-Fi |
| `auto_record` | `off` / `on` | Record whenever the camcorder sends a picture |
| `split` | `off` / `5` / `10` / `15` / `30` | Start a new file every so many minutes, with nothing lost in between |
| `date_stamp` | `off` / `on` | Date and time in the corner of the video and photos |
| `live_view` | `on` / `off` | The live picture on the phone. Set with the button beside the record button. Off: no live picture is made, except for a moment when you take a photo, or for automatic recording |
| `performance` | `auto` / `full` / `light` | Light: the Pi's hardware video encoder (software if it has none) and a smaller live picture at 5 fps (2 fps while recording). `auto` picks light on a Pi 3 or older |
| `auto_threshold` | `6` | How much detail counts as a picture. The dongle's blue or black "no signal" screen scores close to 0. Diagnostics shows the current level |

## The Pi's own Wi-Fi

```
sudo camcorder hotspot           show its name, password and QR code
sudo camcorder hotspot auto      only when no known Wi-Fi is found (default)
sudo camcorder hotspot always    always (the Pi leaves your home Wi-Fi)
sudo camcorder hotspot off       never
sudo camcorder hotspot try       turn it on for 10 minutes, so a phone can join it once
```

The password is created on your Pi when you install, so every Pi has its own.
Anyone on your home Wi-Fi can read it from the Pi.

## Bluetooth remote

Any key on a USB keypad works straight away. A Bluetooth phone-camera shutter
remote needs pairing once. Switch the remote on, then on the Pi:

```
sudo bluetoothctl
scan on          (wait for the remote's name and address, like AA:BB:CC:11:22:33)
pair AA:BB:CC:11:22:33
trust AA:BB:CC:11:22:33
connect AA:BB:CC:11:22:33
exit
```

It reconnects by itself after that. `sudo camcorder check` lists connected remotes.

## Network folder

```
sudo camcorder share     show the address, user name and password
```

The folder is read-only and has its own user, `camcorder`, with a password made on
your Pi when you install. It's stored in `/etc/camcorder-share.conf`.

## Commands

```
sudo camcorder check     what the recorder can see
sudo camcorder toggle    start or stop recording
journalctl -u camcorder -f    live log, to see errors
```
