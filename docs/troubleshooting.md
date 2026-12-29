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

**No sound**
- With S-Video you still need the red and white audio plugs.
- `sudo camcorder check` should show a sound device. If not, the dongle may
  have no sound input.

**The video stutters or drops frames**
- Set `preset = ultrafast` in `/etc/camcorder.conf`, then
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

**Something else**
Open an issue and paste what **Copy diagnostics** gives you.
