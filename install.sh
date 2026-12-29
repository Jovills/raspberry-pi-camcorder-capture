#!/usr/bin/env bash
# Camcorder recorder for Raspberry Pi 4 + USB composite/S-Video dongle.
# Install:  sudo bash install.sh        (run from this folder, needs internet the first time)
# Wiring:   button GPIO17 (pin 11) to GND (pin 9)
#           LED    GPIO27 (pin 13) -> 330 ohm resistor -> LED -> GND (pin 14)
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
[ -f "$DIR/pi/camcorder.py" ] || { echo "Run this from the downloaded project folder"; exit 1; }
[ "$(id -u)" -eq 0 ] || { echo "Please run: sudo bash install.sh"; exit 1; }

apt-get update
apt-get install -y ffmpeg v4l-utils alsa-utils exfatprogs python3-gpiozero python3-lgpio python3-evdev python3-pil bluez qrencode \
    avahi-daemon network-manager dnsmasq-base

if [ ! -f /etc/camcorder.conf ]; then
cat > /etc/camcorder.conf <<'EOF'
[camcorder]
# PAL for European models (names ending in E), NTSC for US/Japanese ones
standard = PAL
# Input number on the dongle. Run "camcorder check" to see the list.
input = 0
# 4:3 normally, 16:9 if the tape was shot in wide mode
aspect = 4:3
# normal = 25 fps (PAL) / 30 fps (NTSC), like the camcorder.
# smooth = 50/60 fps, uses about twice the processing power
motion = normal
# Lower crf = better picture and bigger files
crf = 18
# If recordings stutter, change to ultrafast
preset = superfast
button_gpio = 17
led_gpio = 27
# Port for the phone page
web_port = 80
# auto = own Wi-Fi network when no known Wi-Fi is around
hotspot = auto
# on = record whenever the camcorder sends a picture
auto_record = off
# How much detail counts as a picture (blue/black screens score near 0)
auto_threshold = 6
EOF
fi

install -m 755 "$DIR/pi/camcorder.py" /usr/local/bin/camcorder

install -d /usr/local/share/camcorder
install -m 644 "$DIR"/pi/web/* /usr/local/share/camcorder/
git -c safe.directory="$DIR" -C "$DIR" log -1 --format="%h %cd" --date=short > /usr/local/share/camcorder/version 2>/dev/null \
    || echo "unknown" > /usr/local/share/camcorder/version

cat > /etc/systemd/system/camcorder.service <<'EOF'
[Unit]
Description=One-button camcorder recorder

[Service]
ExecStart=/usr/local/bin/camcorder run
RuntimeDirectory=camcorder
Restart=on-failure
KillMode=mixed
TimeoutStopSec=40

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable camcorder
systemctl restart camcorder
echo
echo "Installed. This is what the recorder can see:"
/usr/local/bin/camcorder check
echo
/usr/local/bin/camcorder hotspot auto || echo "Could not set up the Camcorder network"
