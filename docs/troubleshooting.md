# Troubleshooting

**Easiest:** open the phone page and tap **Show diagnostics**. It shows the dongle,
picture size, sound, USB stick, power, temperature and Wi-Fi, each with a green or
red dot, and the latest log messages. **Copy diagnostics** copies it all, ready to
paste into an issue.

From a computer: `sudo camcorder check`, and the live log with
`journalctl -u camcorder -f`.

**Dongle: NOT FOUND**
- Run `lsusb`. If it shows an ID like `05e1:0408 Syntek`, the dongle is seen.
  If it shows something else, it may use a chip without a Linux driver.
- Try another USB port, or a different cable.

**Black or blue picture, or no picture**
- Switch between PAL and NTSC on the phone page.
- Try the other connection (input) on the phone page: composite vs S-Video.
- Check that the camcorder is in Camera mode and switched on.

**The picture format says 720x480, but your camcorder is European (PAL)**
- Set **Camcorder type** to **PAL** on the phone page. The picture format should then
  say `720x576`.
- To see which sizes your dongle offers: `v4l2-ctl -d /dev/video0 --list-formats-ext`.

**No sound**
- With S-Video you still need the red and white audio plugs.
- `sudo camcorder check` should show a sound device. If not, the dongle may
  have no sound input.

**Power**
- Diagnostics shows **Power**. Or run `vcgencmd get_throttled`: `throttled=0x0` is fine.
- `0x50000` means the power dropped too low at some point since start-up, and the Pi
  slowed itself down. Plugging something in while it runs can cause one dip. If it
  comes back after a recording, use a stronger supply: the official Raspberry Pi power
  supply at home, or a 5 V / 3 A power bank with a short, thick cable.
- `journalctl -k | grep -i voltage` shows when it happened.

**"The dongle's picture arrives incomplete" / Diagnostics: Dongle frames**
- The dongle's frames reach the Pi with pieces missing, so they're left out and the
  video skips. Almost always too little power: Diagnostics shows **Power**. A Pi 3
  needs a 5.1 V / 2.5 A supply with a short, thick micro-USB cable. A powered USB hub
  for the dongle and the USB stick takes load off the Pi.
- On a Pi 3, all USB ports and the Ethernet port share one connection. Use Wi-Fi
  instead of an Ethernet cable, and keep other USB devices unplugged.

**The video stutters or drops frames, or the page lags (Pi 3 and older)**
- Settings → **Performance → Light**. It's chosen automatically on a Pi 3 or older.
  Diagnostics shows **Performance**, and whether the Pi's hardware encoder is used.
- On a Pi 4 you can also set `preset = ultrafast` in `/etc/camcorder.conf`, then
  `sudo systemctl restart camcorder`.
- Run `dmesg | grep -i voltage`. "Undervoltage" means the power bank or cable is
  too weak: use one rated 5 V / 3 A.

**USB stick: NOT FOUND**
- Format it as exFAT on your computer. Use one partition.

**Can't open http://raspberrypi.local**
- Make sure the phone is on the same Wi-Fi as the Pi (or on the Pi's "Camcorder" network).
- On the Pi's network, try http://10.42.0.1.
- If you renamed the Pi, use that name: http://yourname.local

**The Pi doesn't start its own Wi-Fi outdoors**
- Wait at least a minute after switching on.
- Check `sudo camcorder hotspot` says `Mode: auto`.

**Automatic recording doesn't start, or doesn't stop**
- Show diagnostics and look at **picture level** with the camcorder on and off.
- On should be well above `auto_threshold` (6), off close to 0. If not, change
  `auto_threshold` in `/etc/camcorder.conf` to a number between the two, then
  `sudo systemctl restart camcorder`.
- A very dark or covered lens can look like "no picture". Open the lens cover.

**The Photos button on the iPhone doesn't work**
- The shortcut must be called exactly `Camcorder to Photos`.
- Its **Get Contents of URL** action must use **Shortcut Input** as the URL.
- The first time, allow it to connect to the Pi and to add to Photos.
- Very long recordings can be too big for Shortcuts. Copy those from the USB stick.

**My phone can't join the Camcorder Wi-Fi**
- At home the network is off. Turn it on for 10 minutes from the phone page
  (**Camcorder Wi-Fi → Turn on Camcorder Wi-Fi for 10 minutes**), then scan the code.

**Files are numbered (CAM_0001) instead of dated, or the date stamp is wrong**
- The Pi has no clock battery. Without internet it takes the time from your phone when
  you open the phone page. Open the page once after switching the Pi on.
- Diagnostics shows **Clock** and where the time came from.

**The network folder doesn't open on Windows**
- Use the address with the IP from the phone page, like `\\192.168.1.23\camcorder`.
- Sign in with the user name `camcorder` and the password from the phone page, not
  your Pi's own password.
- The computer must be on the same Wi-Fi as the Pi.
- Error **0x80004005** without being asked for a password: you installed before
  29 Dec 2026. Press **Update** on the phone page (or run the installer again) and
  Windows will ask for the user name and password. Or connect from PowerShell:
  `net use \\192.168.1.23\camcorder /user:camcorder *`
- Check Diagnostics: **Network folder** should be green. If not, run
  `sudo systemctl restart smbd`, or run the installer again.

**The update button says it needs git clone, or can't reach GitHub**
- Updating from the page only works if you installed with `git clone` (step 3).
  Otherwise download the new version and run `sudo bash install.sh` again.
- The Pi needs internet, so update at home, not on the Camcorder Wi-Fi.

**The sound meter stays empty**
- Check the red and white plugs, and that the camcorder isn't muted.
- "The dongle has no sound input" means the dongle has no audio device; some cheap
  ones only capture the picture.

**Something else**
Open an issue and paste what **Copy diagnostics** gives you.
