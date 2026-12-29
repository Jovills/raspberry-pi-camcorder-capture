#!/usr/bin/env bash
# Camcorder recorder for Raspberry Pi 4 + USB composite/S-Video dongle.
# Install:  sudo bash install.sh        (run from this folder, needs internet the first time)
# Wiring:   button GPIO17 (pin 11) to GND (pin 9)
#           LED    GPIO27 (pin 13) -> 330 ohm resistor -> LED -> GND (pin 14)
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
[ -f "$DIR/pi/camcorder.py" ] || { echo "Run this from the downloaded project folder"; exit 1; }
[ "$(id -u)" -eq 0 ] || { echo "Please run: sudo bash install.sh"; exit 1; }
export DEBIAN_FRONTEND=noninteractive   # the update button runs this with nobody to answer questions

apt-get update
apt-get install -y ffmpeg v4l-utils alsa-utils exfatprogs python3-gpiozero python3-lgpio python3-evdev python3-pil bluez qrencode \
    avahi-daemon network-manager dnsmasq-base fonts-dejavu-core
# Only the file-sharing part of Samba. Without this, apt also pulls in a whole
# Windows domain controller (samba-ad-dc, winbind and friends) that is never used
apt-get install -y --no-install-recommends samba samba-common-bin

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
# off, or start a new file every 5, 10, 15 or 30 minutes
split = off
# on = date and time in the corner of the video, like an old camcorder
date_stamp = off
# auto, full or light. Light (automatic on a Pi 3 or older) uses the Pi's video chip
# and a smaller live picture, so an older Pi keeps up
performance = auto
EOF
fi

install -m 755 "$DIR/pi/camcorder.py" /usr/local/bin/camcorder

install -d /usr/local/share/camcorder /media/camcorder /var/cache/camcorder/thumbs
install -m 644 "$DIR"/pi/web/* /usr/local/share/camcorder/
git -c safe.directory="$DIR" -C "$DIR" log -1 --format="%h %cd" --date=short > /usr/local/share/camcorder/version 2>/dev/null \
    || echo "unknown" > /usr/local/share/camcorder/version
echo "$DIR" > /usr/local/share/camcorder/source   # where the update button pulls from

# Network folder: \\raspberrypi.local\camcorder, read-only, with its own user and password
id camcorder >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin camcorder
if [ ! -f /etc/camcorder-share.conf ]; then
    pw=$(python3 -c "import secrets; print(''.join(secrets.choice('abcdefghjkmnpqrstuvwxyz23456789') for _ in range(10)))")
    printf 'user = camcorder\npassword = %s\n' "$pw" > /etc/camcorder-share.conf
    chmod 600 /etc/camcorder-share.conf
fi
pw=$(sed -n 's/^password = //p' /etc/camcorder-share.conf)
printf '%s\n%s\n' "$pw" "$pw" | smbpasswd -s -a camcorder >/dev/null
cat > /etc/samba/camcorder.conf <<'EOF'
[camcorder]
   comment = Camcorder recordings
   path = /media/camcorder
   read only = yes
   browseable = yes
   valid users = camcorder
EOF
grep -q '^include = /etc/samba/camcorder.conf' /etc/samba/smb.conf \
    || echo 'include = /etc/samba/camcorder.conf' >> /etc/samba/smb.conf
# Windows first tries your own Windows login. With Debian's "map to guest = bad user"
# Samba lets that in as a guest and then refuses the folder, so Windows shows
# error 0x80004005 instead of asking for the user name and password
if grep -qiE '^[[:space:]]*map to guest[[:space:]]*=' /etc/samba/smb.conf; then
    sed -i -E 's/^([[:space:]]*)map to guest[[:space:]]*=.*/\1map to guest = never/I' /etc/samba/smb.conf
else
    sed -i '/^\[global\]/a \   map to guest = never' /etc/samba/smb.conf
fi
systemctl enable smbd >/dev/null 2>&1 || true
systemctl restart smbd || echo "Could not start the network folder (smbd)"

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
echo
echo "Network folder (open it from a computer on the same Wi-Fi):"
/usr/local/bin/camcorder share || true
