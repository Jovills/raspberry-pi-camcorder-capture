# Raspberry Pi camcorder capture

Turn a Raspberry Pi 4 into a small recorder that sits on top of an old camcorder,
like an ImmersionRC PowerPlay. It records the camcorder's live picture and sound
to a USB stick as ordinary MP4 files. No tape needed.

<p align="center">
  <img src="docs/images/case.png" alt="The two-part printed case with the Raspberry Pi inside" width="560">
</p>

You control it from a web page on your phone, a button on the Pi, a USB keypad or a
Bluetooth camera remote, or let it start by itself whenever the camcorder is on.
It works anywhere: when there's no Wi-Fi around, the Pi makes its own. Everything
is free: no app store, no account and no internet needed.

<p align="center">
  <img src="docs/images/how-it-connects.svg" alt="Camcorder to capture dongle to Raspberry Pi 4 to USB stick. A phone connects over Wi-Fi, a power bank powers the Pi, and a button or remote is optional." width="820">
</p>

## What it does

- **Records** the camcorder's AV or S-Video output to MP4 (H.264, 720×576 at 25 fps
  for PAL, 720×480 at 30 fps for NTSC), into a **CAMCORDER** folder on any USB stick.
  Your other files on the stick are left alone.
- **Phone page** at `http://raspberrypi.local`: live picture, a **sound meter**, the
  record button with a **photo button** beside it, your recordings with **thumbnails**
  (play, download, rename, or save straight to Photos on an iPhone), settings, and
  turning the Pi off. Add it to your home screen and it opens like an app.
- **The right date, even outdoors**: the Pi takes the time from your phone when you
  open the page, and names files by date, like `2026-12-29_14-05-09.mp4`.
- **Automatic recording**: records whenever the camcorder sends a picture and saves
  when you switch the camcorder off, just like a camcorder with a tape.
- **Split recordings** (optional): a new file every 5, 10, 15 or 30 minutes, with
  nothing lost in between, so files stay small.
- **Retro date stamp** (optional): the date and time in the corner of the video,
  like an old Handycam.
- **Works outdoors**: if there's no known Wi-Fi, the Pi starts its own network,
  **Camcorder**. Your phone joins it by scanning a QR code once.
- **Network folder**: open the recordings from Windows or a Mac over Wi-Fi, at
  `\\raspberrypi.local\camcorder`, without unplugging the stick.
- **Update button**: get the newest version from GitHub straight from the phone page.
- **Live view on/off** button beside the record button. Off saves the Pi a little work;
  recording and photos still work.
- **Light mode for older Pis**: on a Raspberry Pi 3 it uses the Pi's own video chip and
  a smaller live picture, so it keeps up. Chosen automatically, or set it in Settings.
- **Diagnostics** on the phone page: dongle, picture format, sound, USB stick, clock,
  power, temperature, Wi-Fi and the log, with one button to copy it all.
- **Buttons and remotes**: a push button and LED on the Pi's pins (no soldering),
  any USB keypad, or a Bluetooth phone-camera remote.
- **A printable case**: two parts that press together with no screws, with a foot
  that slides into a camera shoe.

## Status

**Tested on a real setup:** a **Raspberry Pi 4 Model B** with a **Sony DCR-TRV60E**
camcorder and a UVC ("USB video") capture dongle. Recording to the USB stick,
automatic recording, split recordings (tried with 5-minute parts), the sound meter,
the photo button, the date stamp, the clock from the phone, thumbnails and renaming,
the update button, the live picture and controls on the phone page, joining the Pi's
own Wi-Fi with the QR code, downloading videos on an iPhone, and the network folder
on Windows all work.

**Not yet tried on real hardware:** the iPhone Photos button, the push button and
LED, keypads and Bluetooth remotes, and the printed case. They have
been tested with a simulated camcorder. Please
[open an issue](https://github.com/Jovills/raspberry-pi-camcorder-capture/issues)
with what works for you and what doesn't.

## Contents

1. [What you need](#1-what-you-need)
2. [Set up the Pi](#2-set-up-the-pi)
3. [Install the recorder](#3-install-the-recorder)
4. [Connect everything](#4-connect-everything)
5. [Add the Pi's Wi-Fi to your phone](#5-add-the-pis-wi-fi-to-your-phone)
6. [Set up the camcorder](#6-set-up-the-camcorder)
7. [Record](#7-record)
8. [Get the videos](#8-get-the-videos)
9. [Make the case](#9-make-the-case)

Something not working? Open the phone page and tap **Show diagnostics**, or see
[Troubleshooting](docs/troubleshooting.md). All settings: [Settings](docs/settings.md).

---

## 1. What you need

| Part | Notes |
|---|---|
| Raspberry Pi 4 | Any memory size. A Pi 3 works too, in light mode (chosen automatically) |
| microSD card or USB drive, 16 GB or more | For the Pi's system |
| USB AV capture dongle | Either a **UVC** ("USB video") dongle that offers 720×576, which is what was tested, or one with an **STK1160** chip (often sold as EasyCAP). Cheap lookalikes use other chips, and some don't work on Linux |
| Camcorder AV cable | The one that came with the camcorder (yellow, red and white plugs). An S-Video cable gives a sharper picture; you still need the red and white plugs for sound |
| USB stick | Formatted as **exFAT**, so files can be bigger than 4 GB. It can have other files on it |
| Power | At home, the official Raspberry Pi power supply. Outdoors, a USB-C power bank with **5 V / 3 A (15 W)** output and a short, thick cable. 10,000 mAh lasts about 4–5 hours |

Optional:
- A push button and an LED with a 330 Ω resistor, with jumper ("Dupont") wires,
  so no soldering is needed
- A USB number pad, or a Bluetooth phone-camera shutter remote
- A 3D printer for the case (see [step 9](#9-make-the-case))

Made with Sony DCR-TRV22 and DCR-TRV60E camcorders in mind. Any camcorder with an
AV or S-Video output should work.

## 2. Set up the Pi

**If your Pi already runs Raspberry Pi OS** (64-bit, Bookworm or newer, with or
without a desktop), just make sure SSH is on: in the Pi's menu, **Preferences →
Raspberry Pi Configuration → Interfaces → SSH**, or run `sudo raspi-config nonint do_ssh 0`.
Then connect from your computer as in point 5 below.

**Otherwise, start fresh:**

1. On your computer, install **Raspberry Pi Imager** from raspberrypi.com/software.
2. Choose **Raspberry Pi 4**, then **Raspberry Pi OS Lite (64-bit)**, then your card or drive.
3. When it offers to change the settings, say yes:
   - Leave the hostname as `raspberrypi`.
   - Set a username and password.
   - Enter your home Wi-Fi name and password, and your country.
   - Turn on **SSH** with password sign-in.
4. Write it, put it in the Pi and switch the Pi on. Wait two minutes.
5. Connect from your computer so you can paste commands:
   - **Windows:** open **PuTTY** (or PowerShell), connect to `raspberrypi.local`
     and sign in. In PuTTY, right-click pastes.
   - **Mac:** open Terminal and type `ssh yourname@raspberrypi.local`.

   Type `yes` if asked, then your password. Nothing shows while you type a
   password; that's normal. You're now typing commands on the Pi.

## 3. Install the recorder

Paste these one at a time:

```
sudo apt install -y git
git clone https://github.com/Jovills/raspberry-pi-camcorder-capture.git
cd raspberry-pi-camcorder-capture
sudo bash install.sh
```

It takes a few minutes. At the end it shows what the recorder can see (the dongle
and USB stick, if they're plugged in) and the password of the Pi's own Wi-Fi.

**To update later:** on the phone page, under **Updates**, tap **Check**, then
**Update now**. Or from the command line:

```
cd ~/raspberry-pi-camcorder-capture
git pull
sudo bash install.sh
```

## 4. Connect everything

1. Plug the capture dongle and the USB stick into the Pi's USB ports.
2. Connect the camcorder's AV output (or S-Video plus the red and white plugs) to the dongle.
3. Optional: push the button and LED onto the Pi's pins:

   | | Connect to |
   |---|---|
   | Button | pin 11 (GPIO17) and pin 9 (ground) |
   | LED | pin 13 (GPIO27) → 330 Ω resistor → LED long leg; LED short leg → pin 14 (ground) |

   Pin 1 is at the end of the pin header farthest from the USB ports. Search
   "Raspberry Pi 4 pinout" for a picture.

4. Check it: `sudo camcorder check`. It should show the dongle, its sound, the USB
   stick and the picture format, for example `720x576 yuyv422`.

## 5. Add the Pi's Wi-Fi to your phone

Outdoors, your phone connects straight to the Pi through the Pi's own Wi-Fi,
**Camcorder**. Add it to your phone once, at home:

1. On your computer, open **http://raspberrypi.local**.
2. Under **Camcorder Wi-Fi**, click **Show password and QR code**, then
   **Turn on Camcorder Wi-Fi for 10 minutes**. (Your phone can only join the network
   while it's on, and at home the Pi uses your home Wi-Fi.)
3. After about 10 seconds, scan the code on the screen with your phone's camera and
   tap **Join**.

After 10 minutes the Pi goes back to your home Wi-Fi by itself, and the page on your
computer carries on. Your phone remembers the network from now on. The password stays
the same, however often you switch the Pi on and off.

From the command line, `sudo camcorder hotspot try` does the same.

## 6. Set up the camcorder

In the camcorder's menu (names differ a little between models):

- **DEMO MODE → OFF.** Otherwise a demo starts after a few minutes without a tape.
- **A.SHUT OFF → NEVER.** Otherwise it switches off after 5 minutes on battery.
- **DISPLAY → LCD.** Keeps the on-screen text out of the recording.

Put it in **Camera** mode. No tape is needed: the Pi records the live picture.

On the phone page, under Settings, set **Camcorder type**: **PAL** for European
models (the model name ends in E, like DCR-TRV60E), **NTSC** for American and
Japanese ones.

## 7. Record

<p align="center">
  <img src="docs/images/phone-page.png" alt="The phone page: live picture with record button and recordings, the timer while recording, and the diagnostics panel" width="820">
</p>
<p align="center"><sub>Screenshots from a test setup, with a test picture in place of a camcorder.</sub></p>

Use any of these; they all work at the same time.

**Phone:** open **http://raspberrypi.local** in Safari or Chrome, on the same Wi-Fi as
the Pi. Tap Share → **Add to Home Screen** so it opens like an app.

- The **L** and **R** bars under the picture show the sound. If they stay empty, check
  the red and white plugs.
- The **photo button** next to the record button saves the current picture as a photo,
  also while recording.
- Opening the page sets the Pi's clock and time zone from your phone, so files get
  the right date even with no internet.

**Outdoors:** switch the Pi on and wait about a minute. It finds no known Wi-Fi and
starts the **Camcorder** network, and your phone joins it by itself. Open the same
address. If it doesn't load there, use **http://10.42.0.1**.

**Settings worth knowing** (on the phone page, under Settings):

- **Split recordings:** a new file every 5, 10, 15 or 30 minutes, with nothing lost in
  between. Smaller files are easier to save to an iPhone, and a power cut loses less.
- **Date stamp:** puts the date and time in the corner of the video and photos, like an
  old camcorder. It's burned into the picture, so it can't be removed afterwards.

**Automatic, like a camcorder:** on the phone page, under Settings, set
**Start recording** to **Automatically**. It then records whenever the camcorder is
switched on and saves the file when you switch the camcorder off, with no phone or
button needed. If you stop a recording by hand, it waits until the camcorder has been
switched off and on before recording again.

**Button, keypad or remote:** press once to start, again to stop. The LED shows:

| LED | Means |
|---|---|
| Short wink every 2 seconds | Ready |
| On | Recording |
| Fast flicker | Saving. Don't unplug the USB stick |
| Slow blink | Something's wrong. Check Diagnostics on the phone page |

A USB keypad works as soon as it's plugged in. A Bluetooth remote needs pairing once;
see [Settings](docs/settings.md#bluetooth-remote).

## 8. Get the videos

**Network folder (easiest on a computer):** on a computer on the same Wi-Fi, open
File Explorer and type `\\raspberrypi.local\camcorder` into the address bar (on a Mac:
Finder → Go → Connect to Server → `smb://raspberrypi.local/camcorder`). Sign in with
the user name and password from the phone page (**Network folder → Show address and
password**) and tick **Remember my credentials**. The folder is read-only, so nothing
can be deleted from the computer. If the name doesn't work, use the IP address the page
shows, like `\\192.168.1.23\camcorder`.

**USB stick:** wait until the page says **Ready** (or the LED winks), then unplug the
stick and plug it into your computer. The videos are in the **CAMCORDER** folder.
They're named by date and time, like `2026-12-29_14-05-09.mp4`. If the Pi didn't know
the time (no internet and the page wasn't opened), they're numbered instead:
`CAM_0001.mp4`, `CAM_0002.mp4` and so on. Photos are `.jpg` files in the same folder.

**Phone page:** tap a recording or photo to **Play**, **Download** or **Rename** it.

**Straight into Photos on an iPhone:** Safari can only download to the Files app, so
on an iPhone each recording also has a **Photos** button. It uses a small shortcut in
the iPhone's free **Shortcuts** app, which you set up once (the page shows how, under
**Set up the Photos button**). Very long recordings may be too big for it. For those,
plug the stick into the iPhone (USB-C, or Lightning with an adapter), open it in
**Files**, select the videos and tap Share → **Save Videos**.

A recording cut short by a power cut is kept as `.mkv`; VLC plays it.

## 9. Make the case

The case is two printed parts that press together. It needs no screws or other
hardware, and a foot underneath slides into the camcorder's accessory shoe. The
40 GPIO pins stay open through a slot in the top, so the button and LED wires can
go straight in.

<p align="center">
  <img src="docs/images/case-steps.png" alt="1: print the cover and the bottom on the printer bed. 2: push the Pi onto the four pegs of the bottom part. 3: press the cover on. 4: slide the foot underneath into the camera shoe." width="820">
</p>

**Files** are in [`enclosure/`](enclosure):
- `enclosure.3mf`: both parts laid out with their print settings, for Bambu Studio,
  OrcaSlicer or PrusaSlicer
- `bottom.stl` and `cover.stl`: for any other slicer

**Printing:**
- **PETG**, no supports.
- The **cover** prints top-down, as it lies in the 3MF.
- The **bottom** prints standing on its end, so the foot comes out clean. It touches
  the bed with only a small area, so add a **brim**.

**Putting it together:** push the Pi onto the bottom part's four pegs, then press the
cover on until it sits flat. Openings in the cover line up with the USB and Ethernet
ports, USB-C power, both micro-HDMI ports, the audio jack and the microSD card. The cover's posts hold the Pi down,
and small ridges on the bottom keep the cover on.

<p align="center">
  <img src="docs/images/case-inside.png" alt="Left: inside the cover, with posts that press the Pi onto its pegs. Right: a cut through the case, showing the Pi on its pegs and the foot underneath." width="820">
</p>

**Check before printing:**
- **The shoe.** The foot uses standard cold-shoe sizes (18.4 mm wide, 1.9 mm thick).
  Sony's own "Intelligent Accessory Shoe" on these camcorders may differ. Measure
  yours, or print the bottom part on its own first to test the fit. A
  Sony-to-cold-shoe adapter also works.
- **The press fit** hasn't been printed yet. If the cover is too tight or too loose,
  scale only the **cover** by +0.3 % (looser) or −0.3 % (tighter) in X and Y in your
  slicer, or open an issue.

Have someone experienced look the case over before you rely on it on a camcorder you
care about.

## How it works

- `pi/camcorder.py` runs as a service. It uses **ffmpeg** to record the dongle's
  picture and sound, turns the interlaced video into 25 frames per second (30 for
  NTSC) and encodes it as H.264. Recordings are written as MKV and turned into MP4
  when you stop, so a power cut loses only the last few seconds.
- When a recording is split, ffmpeg's segment muxer cuts it into parts at keyframes, so
  nothing is lost between parts. Each finished part becomes MP4 while recording goes on.
- The same ffmpeg also writes the live picture, a full-size frame for the photo button,
  and a low-rate copy of the sound for the meter.
- It serves the phone page (`pi/web/`) on port 80, and handles the button, LED,
  keypads, automatic recording and the Pi's own Wi-Fi (through NetworkManager).
- The USB stick stays mounted **read-only** at `/media/camcorder` while idle, so it's
  safe to pull out and the network folder (Samba) can see it. It's writable only while
  recording, taking a photo or renaming a file.
- Automatic recording measures how much detail the live picture has. The dongle's
  blank "no signal" screen scores close to 0; a camcorder picture scores far higher.

```
install.sh          sets everything up on the Pi
pi/camcorder.py     the recorder, phone page server and command line
pi/web/             the phone page and its icons
enclosure/          the printable case (3MF and STL)
docs/               settings, troubleshooting and pictures
ios-app/            an optional native iPhone app (needs a Mac to build; not needed)
```

## License

Free for personal and other noncommercial use: you can use it, change it and share it,
as long as nobody makes money from it and the license goes with it. **Selling it, or using
it in a product or a paid service, needs my permission.** To ask, open an issue on this
repository.

| Part | License |
|---|---|
| Software (`pi/`, `install.sh`, `ios-app/`) | [PolyForm Noncommercial 1.0.0](LICENSE) |
| 3D-printed case (`enclosure/`), pictures and guides (`docs/`, this README) | [CC BY-NC-SA 4.0](LICENSE-CC-BY-NC-SA-4.0.txt): credit Jovills, noncommercial only, share changes under the same license |

Copies published before 30 December 2026 were under the MIT license.
