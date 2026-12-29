# Raspberry Pi camcorder capture

Turn a Raspberry Pi 4 into a small recorder that clips onto an old camcorder,
like an ImmersionRC PowerPlay. It records the camcorder's live picture and
sound to a USB stick as ordinary MP4 files. No tape needed.

You control it with a button on the Pi, a USB keypad or Bluetooth camera
remote, or a web page on your phone. It works anywhere: when there's no Wi-Fi
around, the Pi makes its own. Nothing costs anything beyond the hardware.

```
Camcorder AV/S-Video out ──> USB capture dongle ──> Raspberry Pi 4 ──> USB stick
                                                          │
                                              phone, button or remote
```

> **Status:** the software has been tested on a computer with a simulated
> camcorder signal, but not yet on a real Pi with a real dongle. Please report
> what works and what doesn't.

## Contents

1. [What you need](#1-what-you-need)
2. [Set up the Pi](#2-set-up-the-pi)
3. [Install the recorder](#3-install-the-recorder)
4. [Connect everything](#4-connect-everything)
5. [Set up the camcorder](#5-set-up-the-camcorder)
6. [Record](#6-record)
7. [Get the videos onto your computer](#7-get-the-videos-onto-your-computer)
8. [Print the case](#8-print-the-case)

Having trouble? Open the phone page and tap **Show diagnostics**.

More: [Settings](docs/settings.md) · [Troubleshooting](docs/troubleshooting.md) ·
[Optional iPhone app](ios-app/README.md)

---

## 1. What you need

| Part | Notes |
|---|---|
| Raspberry Pi 4 | Any memory size |
| microSD card, 16 GB or more | For the Pi's system |
| USB capture dongle with an **STK1160** chip | Often sold as "EasyCAP". Check the chip name: lookalikes use other chips, and some don't work on Linux |
| Camcorder AV cable | The cable that came with the camcorder (yellow, red, white plugs). An S-Video cable gives a sharper picture; you still need the red and white audio plugs |
| USB stick | Formatted as **exFAT**, so files can be bigger than 4 GB |
| USB-C power bank | 5 V / 3 A (15 W) output, 10,000 mAh or more for about 4–5 hours |

Optional:
- A push button and an LED with a 330 Ω resistor, with jumper ("Dupont") wires, so no soldering is needed
- A USB number pad, or a Bluetooth phone-camera shutter remote
- A 3D printer for the case (see [step 8](#8-print-the-case))

Tested camcorder models in mind: Sony DCR-TRV22 and DCR-TRV60E. Any camcorder
with an AV or S-Video output should work.

## 2. Set up the Pi

1. On your computer, install **Raspberry Pi Imager** from raspberrypi.com/software.
2. Choose **Raspberry Pi 4**, then **Raspberry Pi OS Lite (64-bit)**, then your microSD card.
3. When it asks about settings, click **Edit settings**:
   - Set a username and password.
   - Enter your home Wi-Fi name and password.
   - Under **Services**, turn on **SSH**.
4. Write the card, put it in the Pi and switch the Pi on. Wait two minutes.
5. On your computer, open a terminal (Terminal on Mac, PowerShell on Windows) and type,
   with your own username:
   ```
   ssh yourname@raspberrypi.local
   ```
   Type `yes` if asked, then your password. You're now typing commands on the Pi.

## 3. Install the recorder

Still connected to the Pi, type these one at a time:

```
sudo apt install -y git
git clone https://github.com/Jovills/raspberry-pi-camcorder-capture.git
cd raspberry-pi-camcorder-capture
sudo bash install.sh
```

It takes a few minutes. At the end it shows:
- what the recorder can see (the dongle and USB stick, if they're plugged in)
- the name and password of the Pi's own Wi-Fi.

**Put that Wi-Fi on your phone now**, so it can connect outdoors later:

1. On your computer, open **http://raspberrypi.local**.
2. Under **Camcorder Wi-Fi**, click **Show password and QR code**, then
   **Turn on Camcorder Wi-Fi for 10 minutes**. (Your phone can only join the
   network while it's on, and at home the Pi normally uses your home Wi-Fi.)
3. Scan the code on the screen with your phone's camera and tap **Join**.

After 10 minutes the Pi goes back to your home Wi-Fi by itself. The page on your
computer pauses meanwhile and carries on when the Pi is back. Your phone
remembers the network from now on.

To update later: `cd raspberry-pi-camcorder-capture`, `git pull`, `sudo bash install.sh`.

## 4. Connect everything

1. Plug the capture dongle and the USB stick into the Pi's USB ports.
2. Connect the camcorder's AV (or S-Video plus audio) output to the dongle.
3. Optional: the button and LED push onto the Pi's pins:

   | | Pi pin | |
   |---|---|---|
   | Button | pin 11 (GPIO17) | and pin 9 (ground) |
   | LED | pin 13 (GPIO27) → 330 Ω resistor → LED long leg; LED short leg → pin 14 (ground) | |

   Pin 1 is at the end of the pin header farthest from the USB ports;
   search "Raspberry Pi 4 pinout" for a picture.

4. Check it: `sudo camcorder check`. It should list the dongle, its sound and the USB stick.

## 5. Set up the camcorder

In the camcorder's menu (names differ a little between models):

- **DEMO MODE → OFF.** Otherwise a demo starts after a few minutes without a tape.
- **A.SHUT OFF → NEVER.** Otherwise it switches off after 5 minutes on battery.
- **DISPLAY → LCD.** Keeps the on-screen text out of the recording.

Put it in **Camera** mode. No tape is needed: the Pi records the live picture.

## 6. Record

Use any of these; they all work at the same time.

**Phone:** join the same Wi-Fi as the Pi and open **http://raspberrypi.local**
in Safari or Chrome. You get the live picture, a record button, your recordings and
settings. Tap Share → **Add to Home Screen** so it opens like an app.

**Outdoors:** switch the Pi on and wait about a minute. It finds no known Wi-Fi and
starts its own network called **Camcorder**. Your phone joins it by itself if you
scanned the QR code in step 3. Then open the same address. If that address doesn't open there, use
**http://10.42.0.1**.

**Button, keypad or remote:** press once to start, again to stop. The LED shows:

| LED | Means |
|---|---|
| Short wink every 2 seconds | Ready |
| On | Recording |
| Fast flicker | Saving. Don't unplug the USB stick |
| Slow blink | Something's wrong (check the phone page or `sudo camcorder check`) |

A Bluetooth remote needs pairing once; see [Settings](docs/settings.md#bluetooth-remote).

**Automatic, like a camcorder:** on the phone page, under Settings, set
**Start recording** to **Automatically**. From then on it records whenever the
camcorder is switched on and sends a picture, and saves the file when you switch
the camcorder off. No phone or button needed. You can still stop a recording by
hand; it then waits until the camcorder is switched off and on again.

## 7. Get the videos onto your computer

Wait until the LED winks (or the page says **Ready**), then unplug the USB stick
and plug it into your computer. The videos are in the **CAMCORDER** folder, named
`CAM_0001.mp4`, `CAM_0002.mp4` and so on.

You can also play or download them from the phone page.

**Straight into Photos on an iPhone:** Safari can only download to the Files app,
so each recording on the page also has a **Photos** button, which uses a small
shortcut in the iPhone's free **Shortcuts** app. The page shows how to set it up
once (**Set up the Photos button**, under Recordings); it takes about a minute.
Very long recordings may be too big for it. For those, plug the USB stick into
the iPhone (USB-C, or Lightning with an adapter), open it in **Files**, select the
videos and tap Share → **Save Videos**.

A recording cut short by a power loss is kept as `.mkv`. VLC plays it.

## 8. Print the case

The case is two press-fit parts, with no screws, and a foot that slides into a
camera shoe. Files are in [`enclosure/`](enclosure):

- `enclosure.3mf`: both parts laid out with print settings (Bambu Studio, OrcaSlicer, PrusaSlicer)
- `bottom.stl`, `cover.stl`: for any other slicer

Print in **PETG** without supports. The bottom stands on its end, so use a **brim**.
Push the Pi onto the bottom's pegs, then press the cover on.

**Check before printing:** the foot uses standard cold-shoe sizes (18.4 mm wide,
1.9 mm thick). Sony's own accessory shoe may differ. Measure yours, or print the
bottom part on its own first to test the fit. A Sony-to-cold-shoe adapter also works.
The press fit is untested; if it's too tight or loose, adjust it in your slicer
(scale X/Y by ±0.5%) or open an issue.

## How it works

- `pi/camcorder.py` runs as a service. It uses **ffmpeg** to record the dongle's
  picture and sound, converts the interlaced video to 25 frames per second
  (30 for NTSC) and encodes it as H.264 MP4.
- It also serves the phone page (`pi/web/`) on port 80, and handles the button,
  LED, keypads and the Pi's own Wi-Fi.
- Recordings are written as MKV and turned into MP4 when you stop, so a power
  cut loses at most a few seconds.

## License

MIT. See [LICENSE](LICENSE).
