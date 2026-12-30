#!/usr/bin/env python3
"""Camcorder recorder with button and phone control.
Commands: run | check | toggle | share | hotspot [auto|always|off|try]"""
import collections, configparser, contextlib, hashlib, json, math, os, pwd, queue, re
import secrets, shlex, shutil, signal, socket, subprocess, sys, threading, time
import urllib.parse, urllib.request
from array import array
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

CONF = "/etc/camcorder.conf"
SHARE_CONF = Path("/etc/camcorder-share.conf")   # user and password of the network folder
MOUNT = Path("/media/camcorder")      # the USB stick lives here: read-only while idle
FOLDER = "CAMCORDER"                  # recordings and photos go in this folder on the stick
PAGE = Path("/usr/local/share/camcorder/index.html")
RUN = Path(os.environ.get("RUNTIME_DIRECTORY", "/tmp"))
PREVIEW = RUN / "preview.jpg"         # small live picture for the phone
STILL = RUN / "still.jpg"             # full-size picture for the photo button
STAMP = RUN / "stamp.txt"             # text of the date stamp, rewritten twice a second
SEGLIST = RUN / "segments.csv"        # parts of a recording that ffmpeg has finished
THUMBS = Path("/var/cache/camcorder/thumbs")
UPDATE_LOG = Path("/var/log/camcorder-update.log")
UPDATE_UNIT = "camcorder-update"
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"
MIN_FREE = 300 * 1024 * 1024
MEDIA = (".mp4", ".mkv", ".jpg")
SPLITS = ("off", "5", "10", "15", "30")
MONTHS = "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split()
# Linux drivers used by analog capture dongles
DRIVERS = {"stk1160", "usbtv", "em28xx", "cx231xx", "uvcvideo"}


def load_conf():
    c = configparser.ConfigParser()
    c.read_dict({"camcorder": {
        "standard": "PAL", "input": "0", "aspect": "4:3", "crf": "18",
        "preset": "superfast", "motion": "normal", "button_gpio": "17", "led_gpio": "27",
        "web_port": "80", "auto_record": "off", "auto_threshold": "6",
        "split": "off", "date_stamp": "off", "performance": "auto",
                         "live_view": "on"}})
    c.read(CONF)
    return c["camcorder"]


CONF_LOCK = threading.Lock()


def save_conf(cfg, changes):
    """Change values in the config file but keep its comments."""
    with CONF_LOCK:   # two settings changes at once must not trip over each other
        _save_conf(cfg, changes)


def _save_conf(cfg, changes):
    text = Path(CONF).read_text() if Path(CONF).exists() else "[camcorder]\n"
    for k, v in changes.items():
        cfg[k] = v
        text, n = re.subn(rf"(?m)^{k}\s*=.*$", f"{k} = {v}", text)
        if not n:
            text = text.rstrip("\n") + f"\n{k} = {v}\n"
    tmp = Path(f"{CONF}.{os.getpid()}.{threading.get_ident()}.new")
    tmp.write_text(text)
    tmp.replace(CONF)


def version():
    try:
        return (PAGE.parent / "version").read_text().strip()
    except OSError:
        return "unknown"


LOG = collections.deque(maxlen=80)   # recent messages, for the diagnostics panel


def log(*a):
    msg = " ".join(str(x) for x in a)
    print(msg, flush=True)
    if not LOG or not LOG[-1].endswith(" " + msg):   # skip repeats
        LOG.append(time.strftime("%H:%M:%S ") + msg)


DAMAGED = collections.deque(maxlen=20000)   # times of frames the dongle sent incomplete
DAMAGED_LOCK = threading.Lock()
BAD_FRAME = re.compile(r"contains corrupted data|bytes, but \d+ were expected")


def damaged(seconds=60):
    """How many incomplete frames the dongle sent in the last minute. ffmpeg drops
    them, so the video skips. It usually means too little power, or a busy USB bus."""
    since = time.monotonic() - seconds
    with DAMAGED_LOCK:
        return sum(1 for t in DAMAGED if t >= since)


def log_output(proc, prefix):
    """Copy a program's error messages into the log. Damaged frames are counted
    instead, and a message that keeps repeating is written once every 30 s."""
    def run():
        last_bad, said, told = False, {}, 0.0
        for raw in proc.stderr:
            line = raw.decode("utf-8", "replace").strip()
            if not line or "deprecated pixel format" in line:
                continue
            now = time.monotonic()
            m = re.search(r"Last message repeated (\d+) tim", line)
            if BAD_FRAME.search(line) or (m and last_bad):
                with DAMAGED_LOCK:
                    DAMAGED.extend([now] * (int(m[1]) if m else 1))
                last_bad = True
                if not told:
                    told = now
                    log("the dongle is sending incomplete frames, which are left out of the "
                        "video. Check the power supply")
                elif now - told > 30:
                    told = now
                    log(f"{damaged(30)} incomplete frames from the dongle in the last 30 s")
                continue
            last_bad = False
            if m:
                continue
            key = re.sub(r"0x[0-9a-f]+|\d+", "#", line)
            if now - said.get(key, -99) < 30:
                continue
            said[key] = now
            log(prefix, line)
    threading.Thread(target=run, daemon=True).start()


def picture_level():
    """How much detail the live picture has, or None if there is no fresh picture.
    A camcorder picture scores well above 10. A blue or black "no signal"
    screen from the dongle scores close to 0."""
    try:
        if time.time() - PREVIEW.stat().st_mtime > 2:
            return None
        from PIL import Image, ImageStat
        with Image.open(PREVIEW) as im:
            im.draft("L", (80, 60))
            small = im.convert("L").resize((80, 60))
        return round(ImageStat.Stat(small).stddev[0], 1)
    except Exception:
        return None


# ---------------------------------------------------------------- capture dongle

def usb_parent(path):
    """Climb sysfs to the USB device, so picture and sound can be paired."""
    p = Path(path).resolve()
    while p != p.parent:
        if (p / "idVendor").exists():
            return p
        p = p.parent
    return None


def find_video():
    """Return (device node, driver, usb path) of the first capture dongle."""
    nodes = Path("/sys/class/video4linux").glob("video*")
    for n in sorted(nodes, key=lambda p: int(p.name[5:])):
        usb = usb_parent(n / "device")
        if not usb:
            continue
        info = subprocess.run(["v4l2-ctl", "-d", f"/dev/{n.name}", "--info"],
                              capture_output=True, text=True).stdout
        m = re.search(r"Driver name\s*:\s*(\S+)", info)
        if m and m[1] in DRIVERS:
            return f"/dev/{n.name}", m[1], usb
    return None


def find_audio(usb):
    for c in Path("/sys/class/sound").glob("card*"):
        if usb_parent(c / "device") == usb:
            return f"plughw:{c.name[4:]},0"
    return None


def uvc_format(dev, pal):
    """Pick a format and size that a UVC dongle offers. Returns (ffmpeg format, WxH)."""
    out = subprocess.run(["v4l2-ctl", "-d", dev, "--list-formats-ext"],
                         capture_output=True, text=True).stdout
    sizes, fmt = {}, None
    for line in out.splitlines():
        m = re.search(r"\[\d+\]: '(\w+)'", line)
        if m:
            fmt = m[1]
            continue
        m = re.search(r"Size: Discrete (\d+)x(\d+)", line)
        if m and fmt:
            sizes.setdefault(fmt, []).append((int(m[1]), int(m[2])))
    names = {"YUYV": "yuyv422", "MJPG": "mjpeg"}
    want = (720, 576) if pal else (720, 480)
    for f in names:
        if want in sizes.get(f, []):
            return names[f], "%dx%d" % want
    for f in names:   # otherwise the largest standard-definition size
        sd = [x for x in sizes.get(f, []) if x[0] <= 720]
        if sd:
            return names[f], "%dx%d" % max(sd, key=lambda x: x[0] * x[1])
    return None, "%dx%d" % want


def capture_args(cfg):
    """ffmpeg input options. Returns (args, has_audio)."""
    v = find_video()
    if not v:
        raise RuntimeError("no capture dongle found")
    dev, driver, usb = v
    pal = cfg["standard"].upper() == "PAL"
    args = ["-thread_queue_size", "1024", "-f", "v4l2"]
    if driver == "uvcvideo":
        fmt, size = uvc_format(dev, pal)
        if fmt:
            args += ["-input_format", fmt]
        args += ["-video_size", size, "-i", dev]
    else:
        args += ["-channel", cfg["input"], "-standard", "PAL" if pal else "NTSC",
                 "-video_size", "720x576" if pal else "720x480", "-i", dev]
    audio = find_audio(usb)
    if audio:
        args += ["-thread_queue_size", "4096", "-f", "alsa",
                 "-ac", "2", "-ar", "48000", "-i", audio]
    return args, bool(audio)


def list_inputs():
    v = find_video()
    if not v:
        return []
    out = subprocess.run(["v4l2-ctl", "-d", v[0], "--list-inputs"],
                         capture_output=True, text=True).stdout
    return re.findall(r"Input\s*:\s*(\d+)\s*\n\s*Name\s*:\s*(.+)", out)


# ---------------------------------------------------------------- clock

CLOCK = {"source": None, "checked": 0.0, "internet": False}


def internet_time():
    """Has the Pi got its time from the internet? Checked at most every 10 seconds."""
    if time.monotonic() - CLOCK["checked"] > 10:
        try:
            out = subprocess.run(["timedatectl", "show", "-p", "NTPSynchronized", "--value"],
                                 capture_output=True, text=True, timeout=3).stdout.strip()
            CLOCK["internet"] = out == "yes"
        except (OSError, subprocess.SubprocessError):
            CLOCK["internet"] = False
        CLOCK["checked"] = time.monotonic()
    return CLOCK["internet"]


def clock_source():
    """Where the right time came from: "internet", "phone", or None if it may be wrong."""
    return "internet" if internet_time() else CLOCK["source"]


def set_clock(epoch, tz, busy):
    """The Pi 4 has no clock battery, so away from the internet it takes the time
    (and time zone) from the phone whenever the phone page is opened."""
    if busy:   # never change the time in the middle of a recording
        return clock_source()
    if (isinstance(tz, str) and re.fullmatch(r"[A-Za-z_]+(/[A-Za-z0-9_+-]+){0,2}", tz)
            and Path("/usr/share/zoneinfo", tz).is_file()):
        try:
            now = subprocess.run(["timedatectl", "show", "-p", "Timezone", "--value"],
                                 capture_output=True, text=True, timeout=3).stdout.strip()
            if now != tz:
                subprocess.run(["timedatectl", "set-timezone", tz], check=True,
                               capture_output=True, timeout=10)
                time.tzset()
                log("time zone set to", tz)
        except (OSError, subprocess.SubprocessError) as e:
            log("could not set the time zone:", e)
    if internet_time():
        return "internet"
    if not isinstance(epoch, (int, float)) or not 1.7e9 < epoch < 4.1e9:
        raise ValueError("Invalid time")
    if abs(epoch - time.time()) > 2:
        subprocess.run(["date", "-u", "-s", f"@{epoch:.3f}"], check=True,
                       capture_output=True, timeout=5)
        log("clock set from the phone:", time.strftime("%d %b %Y %H:%M"))
    CLOCK["source"] = "phone"
    return "phone"


def numbered(folder, prefix):
    used = [int(m[1]) for f in folder.iterdir()
            if (m := re.match(prefix + r"_(\d+)\.", f.name))]
    return max(used, default=0) + 1


def dated(folder, ext):
    base = time.strftime("%Y-%m-%d_%H-%M-%S")
    name, n = base + ext, 2
    while (folder / name).exists():
        name, n = f"{base}_{n}{ext}", n + 1
    return name


# ---------------------------------------------------------------- date stamp

def stamp_text(t=None):
    """Time over date, right-aligned, like an old camcorder: 14:05:09 / 29 DEC 2026."""
    t = time.localtime(t)
    date = f"{t.tm_mday:02d} {MONTHS[t.tm_mon - 1]} {t.tm_year}"
    return time.strftime("%H:%M:%S", t).rjust(len(date)) + "\n" + date


def write_stamp():
    tmp = STAMP.with_suffix(".tmp")
    tmp.write_text(stamp_text())
    os.replace(tmp, STAMP)   # ffmpeg rereads the file every frame, so swap it in whole


def stamp_loop(cfg):
    while True:
        if cfg.get("date_stamp", "off") == "on":
            try:
                write_stamp()
            except OSError:
                pass
        time.sleep(0.5)


def stamp_filter():
    return (f"drawtext=fontfile={FONT}:textfile={STAMP}:reload=1:fontcolor=white:"
            "fontsize=h/17:line_spacing=4:borderw=2:bordercolor=black@0.85:"
            "shadowx=1:shadowy=1:shadowcolor=black@0.5:x=w-tw-w/16:y=h-th-h/14")


# ---------------------------------------------------------------- ffmpeg commands

LIVE_FPS = 12   # live picture on the phone; small frames keep it smooth over Wi-Fi


# ---------------------------------------------------------------- light mode for older Pis

def pi_model():
    try:
        return Path("/proc/device-tree/model").read_text().strip("\x00\n ")
    except OSError:
        return ""


def light_mode(cfg):
    """Light mode saves work for a Raspberry Pi 3 or older: the Pi's hardware video
    encoder where it has one, and a smaller, slower live picture."""
    mode = cfg.get("performance", "auto")
    if mode in ("light", "full"):
        return mode == "light"
    m = pi_model()
    return bool(m) and not re.search(r"Raspberry Pi (4|5|400|500|Compute Module [45])", m)


HW = {"ok": None}
HW_LOCK = threading.Lock()


def hw_encoder():
    """True if the Pi's hardware H.264 encoder works (Pi 4 and older have one; the
    Pi 5 does not). Tried once with a second of test picture, then remembered."""
    with HW_LOCK:
        if HW["ok"] is None:
            try:
                r = subprocess.run(
                    ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                     "-i", "testsrc=s=720x576:r=25", "-t", "1", "-pix_fmt", "yuv420p",
                     "-c:v", "h264_v4l2m2m", "-b:v", "4M", "-f", "null", "-"],
                    capture_output=True, timeout=30)
                HW["ok"] = r.returncode == 0
            except (OSError, subprocess.SubprocessError):
                HW["ok"] = False
            log("hardware video encoder", "works" if HW["ok"] else "not available, using software")
        return HW["ok"]


def live_on(cfg):
    """The live picture on the phone. Off saves the Pi a little work: then the
    picture is only made when a photo or automatic recording needs it."""
    return cfg.get("live_view", "on") != "off"


def live_fps(cfg, recording=False):
    if not live_on(cfg):
        return 2   # only for automatic recording to see whether there's a picture
    if light_mode(cfg):
        return 2 if recording else 5
    return LIVE_FPS


def picture_sizes(cfg):
    """(live picture size, photo size), with square pixels."""
    wide = cfg["aspect"] == "16:9"
    if light_mode(cfg):
        return ("320:180", "1024:576") if wide else ("240:180", "768:576")
    return ("512:288", "1024:576") if wide else ("384:288", "768:576")


def image_out(label, path, quality):
    return ["-map", label, "-q:v", str(quality), "-f", "image2", "-update", "1",
            "-atomic_writing", "1", "-y", str(path)]


def meter_out():
    # 8 kHz stereo is plenty for a level meter, and costs almost nothing to read
    return ["-map", "1:a", "-ac", "2", "-ar", "8000", "-f", "s16le", "pipe:1"]


def picture_fresh():
    try:
        return time.time() - PREVIEW.stat().st_mtime < 3
    except OSError:
        return False


def preview_cmd(cfg, args, has_audio, stamp):
    small, big = picture_sizes(cfg)
    st = "," + stamp_filter() if stamp else ""
    light = light_mode(cfg)
    fc = (f"[0:v]split=2[a][b];[a]fps={live_fps(cfg)},scale={small},format=yuvj420p{st}[pv];"
          f"[b]fps={1 if light else 2},bwdif=mode=send_frame,scale={big},setsar=1,format=yuvj420p{st}[st]")
    cmd = ["ffmpeg", "-loglevel", "warning", "-nostdin", *args, "-filter_complex", fc,
           *image_out("[pv]", PREVIEW, 7), *image_out("[st]", STILL, 3)]
    return cmd + (meter_out() if has_audio else [])


def record_cmd(cfg, args, has_audio, pattern, seconds, start_number, stamp, hw=False,
               live=True):
    """One ffmpeg makes the recording, the live picture, the photo frame and the
    sound level. The recording is cut into parts with no gap between them.
    hw uses the Pi's hardware encoder, for light mode. live=False leaves out the
    live picture."""
    small, big = picture_sizes(cfg)
    light = light_mode(cfg)
    # 25/30 fps keeps the camcorder look. "smooth" gives 50/60 fps, which light mode skips.
    # bwdif also suits light mode: on a Pi it runs on the processor's NEON unit
    mode = "send_field" if cfg["motion"] == "smooth" and not light else "send_frame"
    deint = f"bwdif=mode={mode}"
    st = "," + stamp_filter() if stamp else ""
    dar = cfg["aspect"].replace(":", "/")
    fc = (f"[0:v]{deint},format=yuv420p{st},setdar={dar},split={3 if live else 2}[rec][b]"
          + (f"[a];[a]fps={live_fps(cfg, recording=True)},scale={small},format=yuvj420p[pv]"
             if live else "") +
          f";[b]fps={1 if light else 2},scale={big},setsar=1,format=yuvj420p[st]")
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "warning", "-nostdin", *args,
           "-filter_complex", fc, "-map", "[rec]"]
    if has_audio:
        cmd += ["-map", "1:a", "-af", "aresample=async=1000", "-c:a", "aac", "-b:a", "192k"]
    if hw:
        # the Pi's own video chip does the work; 8 Mbit/s keeps tape-quality detail
        cmd += ["-c:v", "h264_v4l2m2m", "-b:v", "8M", "-g", "50", "-bsf:v", "dump_extra"]
    elif light:
        cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-crf", str(int(cfg["crf"]) + 2), "-g", "50"]
    else:
        cmd += ["-c:v", "libx264", "-preset", cfg["preset"], "-crf", cfg["crf"], "-g", "50"]
    if seconds:
        cmd += ["-force_key_frames", f"expr:gte(t,n_forced*{seconds})"]
    # MKV parts survive a power cut; each finished part is turned into MP4
    cmd += ["-f", "segment", "-segment_time", str(seconds or 86400 * 365),
            "-reset_timestamps", "1", "-segment_format", "matroska",
            "-segment_list", str(SEGLIST), "-segment_list_type", "csv"]
    cmd += ["-strftime", "1"] if start_number is None else \
        ["-segment_start_number", str(start_number)]
    cmd += [pattern, *(image_out("[pv]", PREVIEW, 7) if live else []),
            *image_out("[st]", STILL, 3)]
    return cmd + (meter_out() if has_audio else [])


# ---------------------------------------------------------------- sound meter

def dbfs(samples):
    peak = max(map(abs, samples), default=0)
    return round(max(-60.0, 20 * math.log10(peak / 32768)), 1) if peak else -60.0


class Meter:
    """Sound level (left, right in dB) from the ffmpeg running at the moment."""
    def __init__(self):
        self.levels, self.t = None, 0.0

    def watch(self, proc):
        def run():
            try:
                while True:
                    # Keep reading no matter what: if ffmpeg can't write here, it stops
                    chunk = proc.stdout.read(3200)   # 0.1 s
                    if not chunk:
                        return
                    try:
                        a = array("h")
                        a.frombytes(chunk[:len(chunk) // 4 * 4])
                        self.levels, self.t = (dbfs(a[0::2]), dbfs(a[1::2])), time.monotonic()
                    except Exception:
                        pass
            except Exception:
                pass
        threading.Thread(target=run, daemon=True).start()

    def now(self):
        return self.levels if time.monotonic() - self.t < 1 else None


# ---------------------------------------------------------------- USB stick

FILESYSTEMS = ("exfat", "vfat", "ntfs", "ntfs3", "ext4")


def find_stick():
    """Return (partition, current mountpoint or None), never the system disk."""
    # -l gives a flat list on every lsblk version; PKNAME links a partition to its disk
    out = subprocess.run(["lsblk", "-J", "-l", "-o",
                          "NAME,PKNAME,PATH,TRAN,HOTPLUG,FSTYPE,MOUNTPOINT,TYPE"],
                         capture_output=True, text=True, check=True).stdout
    devices = json.loads(out)["blockdevices"]
    for disk in devices:
        if disk.get("type") != "disk":
            continue
        parts = [d for d in devices if d.get("pkname") == disk.get("name")] or [disk]
        mounts = [p.get("mountpoint") or "" for p in parts]
        # The disk the Pi starts from can be USB too: never use it
        if any(m == "/" or m.startswith("/boot") or m == "[SWAP]" for m in mounts):
            continue
        removable = (disk.get("tran") == "usb" or disk.get("hotplug") in (True, 1, "1")
                     or any(m.startswith("/media/") for m in mounts))
        if not removable:
            continue
        for p in parts:
            if (p.get("fstype") or "").lower() in FILESYSTEMS:
                return p["path"], p.get("mountpoint")
    return None


class Stick:
    """The USB stick, always mounted in one place so the network folder can see it.
    Read-only while idle, so it's safe to pull out; writable only while recording
    or while a file is being saved, renamed or a photo taken."""
    def __init__(self):
        self.lock = threading.RLock()
        self.last, self.last_error = 0.0, ""

    @staticmethod
    def mounted():
        """(device, writable) of what's mounted at MOUNT, or None."""
        try:
            for line in Path("/proc/mounts").read_text().splitlines():
                dev, mnt, _fs, opts = line.split()[:4]
                if mnt == str(MOUNT):
                    return dev, "ro" not in opts.split(",")
        except OSError:
            pass
        return None

    def ensure(self, mode="read"):
        """Mount the stick. mode: "read" (as it is), "ro" or "rw". Returns the mount point."""
        with self.lock:
            s = find_stick()
            cur = self.mounted()
            if not s:
                if cur:
                    subprocess.run(["umount", "-l", str(MOUNT)], capture_output=True)
                raise RuntimeError("No USB stick found. Use one formatted as exFAT")
            part, where = s
            if cur and cur[0] != part:   # a different stick than before
                subprocess.run(["umount", "-l", str(MOUNT)], capture_output=True)
                cur = None
            if where and where != str(MOUNT):   # mounted by the desktop: take it over
                subprocess.run(["sync"])
                if subprocess.run(["umount", where], capture_output=True).returncode:
                    subprocess.run(["umount", "-l", where], capture_output=True)
                cur = self.mounted()
            if not cur:
                MOUNT.mkdir(parents=True, exist_ok=True)
                opt = "rw" if mode == "rw" else "ro"
                subprocess.run(["mount", "-o", opt + ",noatime", part, str(MOUNT)],
                               check=True, capture_output=True)
            elif mode != "read" and cur[1] != (mode == "rw"):
                if mode == "ro":
                    subprocess.run(["sync"])
                subprocess.run(["mount", "-o", "remount," + mode, str(MOUNT)],
                               check=True, capture_output=True)
            return MOUNT

    @contextlib.contextmanager
    def writable(self):
        """Folder on the stick that can be written for a moment."""
        with self.lock:
            cur = self.mounted()
            was_rw = bool(cur and cur[1])
            folder = self.ensure("rw") / FOLDER
            folder.mkdir(exist_ok=True)
            try:
                yield folder
            finally:
                subprocess.run(["sync"])
                if not was_rw:
                    try:
                        self.ensure("ro")
                    except Exception as e:
                        log("warning:", e)

    def tick(self, rec):
        """Every few seconds while idle: keep the stick mounted read-only, take it
        over from the desktop, and notice when it's unplugged."""
        if time.monotonic() - self.last < 3:
            return
        self.last = time.monotonic()
        with self.lock:
            if rec.state not in ("ready", "error"):
                return
            try:
                self.ensure("ro")
                self.last_error = ""
            except RuntimeError:
                self.last_error = ""   # no stick: nothing to do
            except Exception as e:
                if str(e) != self.last_error:
                    self.last_error = str(e)
                    log("USB stick:", e)


STICK = Stick()


def valid_name(name):
    return (bool(re.fullmatch(r"[^/\\\x00-\x1f]+\.(mp4|mkv|jpg)", name, re.I))
            and not name.startswith("."))


SAFE_NAME = re.compile(r"[^\\/:*?\"<>|\x00-\x1f]{1,80}")


def list_media(folder):
    items = []
    if folder.is_dir():
        for f in folder.iterdir():
            if f.suffix.lower() in MEDIA and valid_name(f.name) and f.is_file():
                st = f.stat()
                items.append({"name": f.name, "size": st.st_size, "time": int(st.st_mtime),
                              "photo": f.suffix.lower() == ".jpg",
                              "finished": f.suffix.lower() != ".mkv"})
    items.sort(key=lambda x: (x["time"], x["name"]), reverse=True)
    return items


THUMB_LOCK = threading.Lock()


def thumbnail(folder, name):
    """A small picture of a recording or photo, kept on the Pi so the stick stays read-only."""
    src = folder / name
    st = src.stat()
    key = hashlib.sha1(f"{name}|{st.st_size}|{int(st.st_mtime)}".encode()).hexdigest()[:20]
    out = THUMBS / f"{key}.jpg"
    if out.exists():
        return out.read_bytes()
    with THUMB_LOCK:
        if not out.exists():
            THUMBS.mkdir(parents=True, exist_ok=True)
            tmp = THUMBS / f"{key}.tmp.jpg"
            vf = "scale=iw*sar:ih,scale=160:-2,setsar=1"   # square pixels, then small
            seeks = [[]] if name.lower().endswith(".jpg") else [["-ss", "1"], []]
            for seek in seeks:
                tmp.unlink(missing_ok=True)
                subprocess.run(["ffmpeg", "-loglevel", "error", "-nostdin", "-y", *seek,
                                "-i", str(src), "-frames:v", "1", "-vf", vf, "-q:v", "5",
                                str(tmp)], capture_output=True, timeout=30)
                if tmp.exists() and tmp.stat().st_size:
                    break
            else:
                tmp.unlink(missing_ok=True)
                raise RuntimeError("No picture in this file")
            tmp.replace(out)
            cached = sorted(THUMBS.glob("*.jpg"), key=lambda p: p.stat().st_mtime)
            for old in cached[:-3000]:   # keep the cache small
                old.unlink(missing_ok=True)
    return out.read_bytes()


def to_mp4(mkv):
    """Turn a finished MKV part into MP4, which plays everywhere."""
    try:
        size = mkv.stat().st_size
    except FileNotFoundError:
        return
    if size == 0:
        mkv.unlink(missing_ok=True)
        return
    if shutil.disk_usage(mkv.parent).free < size * 1.05:
        log("not enough space to make an MP4, keeping", mkv.name)
        return
    tmp = mkv.with_suffix(".part")
    r = subprocess.run(["ffmpeg", "-loglevel", "error", "-nostdin", "-y",
                        "-i", str(mkv), "-c", "copy", "-f", "mp4", str(tmp)],
                       capture_output=True)
    if r.returncode == 0:
        tmp.rename(mkv.with_suffix(".mp4"))
        mkv.unlink()
    else:
        tmp.unlink(missing_ok=True)
        log("MP4 conversion failed, keeping", mkv.name)


class Finisher:
    """Turns finished parts into MP4 while the recording goes on."""
    def __init__(self, folder):
        self.folder, self.done = folder, set()
        self.lock, self.stopping = threading.Lock(), threading.Event()
        threading.Thread(target=self.run, daemon=True).start()

    def finished(self):
        try:
            lines = SEGLIST.read_text().splitlines()
        except OSError:
            return []
        return [Path(line.split(",")[0]).name for line in lines if line.strip()]

    def convert_ready(self):
        with self.lock:
            for name in self.finished():
                if name not in self.done:
                    self.done.add(name)
                    to_mp4(self.folder / name)

    def run(self):
        while not self.stopping.wait(3):
            try:
                self.convert_ready()
            except Exception as e:
                log("warning:", e)

    def close(self, convert=True):
        """After ffmpeg has stopped: convert the last part too."""
        self.stopping.set()
        if convert:
            self.convert_ready()


# ---------------------------------------------------------------- recorder

class Preview:
    """Live picture, photo frame and sound level while not recording.
    Only runs while a phone is watching, or automatic recording is on."""
    def __init__(self, rec):
        self.rec, self.lock = rec, threading.Lock()
        self.proc, self.wanted, self.retry = None, 0, 0
        self.photo_until = 0   # a photo needs a picture, even with live view off

    def tick(self):
        with self.lock:
            idle = self.rec.state in ("ready", "error")
            now = time.monotonic()
            watching = ((live_on(self.rec.cfg) and now - self.wanted < 6)
                        or self.rec.auto_on() or now < self.photo_until)
            if self.proc and (self.proc.poll() is not None or not watching or not idle):
                self._stop()
                self.retry = time.monotonic() + 3
            elif not self.proc and watching and idle and time.monotonic() > self.retry:
                try:
                    args, has_audio = capture_args(self.rec.cfg)
                except RuntimeError:
                    self.retry = time.monotonic() + 3
                    return
                self.rec.has_audio = has_audio
                stamp = self.rec.stamp_on()
                if stamp:
                    write_stamp()
                self.proc = subprocess.Popen(
                    preview_cmd(self.rec.cfg, args, has_audio, stamp), start_new_session=True,
                    stdout=subprocess.PIPE if has_audio else subprocess.DEVNULL,
                    stderr=subprocess.PIPE)
                log_output(self.proc, "preview:")
                if has_audio:
                    self.rec.meter.watch(self.proc)

    def _stop(self):
        if self.proc:
            self.proc.terminate()
            try:
                self.proc.wait(3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
            self.proc = None
            PREVIEW.unlink(missing_ok=True)
            STILL.unlink(missing_ok=True)

    def stop(self):
        with self.lock:
            self._stop()
            self.retry = 0


class Recorder:
    def __init__(self, cfg):
        self.cfg = cfg
        self.proc = None
        self.state = "ready"
        self.commands = queue.Queue()   # "start", "stop" or "toggle"
        self.message = ""
        self.started = 0
        self.folder = None
        self.free_at_start = 0
        self.finisher = None
        self.part = (0.0, "")   # (when looked up, name of the part being written)
        self.quit = False
        self.has_audio = None
        self.meter = Meter()
        self.preview = Preview(self)
        self.font_warned = False
        # automatic recording
        self.level = None
        self.seen_since = self.lost_since = None
        self.auto_blocked = False   # set when you stop by hand, until the picture goes
        self.auto_retry_at = 0

    def idle(self):
        return self.state in ("ready", "error")

    def stamp_on(self):
        if self.cfg.get("date_stamp", "off") != "on":
            return False
        if not Path(FONT).exists():
            if not self.font_warned:
                log("date stamp is off: font missing. Run the installer again")
                self.font_warned = True
            return False
        return True

    def auto_on(self):
        return self.cfg.get("auto_record", "off") == "on"

    def auto_tick(self):
        """Returns "start" or "stop" when automatic recording wants that."""
        if not self.auto_on():
            self.auto_blocked = False
            self.level = None
            return None
        self.preview.wanted = time.monotonic()   # keep the live picture coming
        self.level = picture_level()
        now = time.monotonic()
        seen = self.level is not None and self.level >= self.cfg.getfloat("auto_threshold", 6)
        if seen:
            self.seen_since = self.seen_since or now
            self.lost_since = None
        else:
            self.lost_since = self.lost_since or now
            self.seen_since = None
            if now - self.lost_since > 2:
                self.auto_blocked = False
        if (self.state == "ready" and seen and not self.auto_blocked
                and now - self.seen_since >= 2 and now > self.auto_retry_at):
            return "start"
        if (self.state == "recording" and self.lost_since and now - self.lost_since >= 4
                and now - self.started > 6):
            return "stop"
        return None

    def send(self, command):
        self.commands.put(command)

    def current_part(self):
        """Name of the part being written: the newest MKV. Looked up every 2 seconds."""
        if time.monotonic() - self.part[0] > 2 and self.folder:
            try:
                mkvs = [f for f in self.folder.iterdir() if f.suffix == ".mkv"]
                newest = max(mkvs, key=lambda f: f.stat().st_mtime, default=None)
                self.part = (time.monotonic(), newest.stem if newest else "")
            except OSError:
                pass
        return self.part[1]

    def status(self):
        s = {"state": self.state, "message": self.message, "auto": self.auto_on(),
             "level": self.level, "wifi": wifi_state(), "clock": clock_source(),
             "audio": self.has_audio, "version": version(),
             "live_view": live_on(self.cfg)}
        lost = damaged(20)
        if lost:
            s["damaged"] = min(100, round(lost * 100 / (20 * self.fps())))
        if self.state == "recording":
            s["seconds"] = int(time.monotonic() - self.started)
            s["file"] = self.current_part()
            try:
                free = shutil.disk_usage(self.folder).free
                s["free"] = free
                if s["seconds"] > 20:
                    # a still or dark picture compresses to almost nothing, so assume
                    # at least 300 KB/s (typical for camcorder video) to stay realistic
                    rate = max((self.free_at_start - free) / s["seconds"], 300_000)
                    s["minutes_left"] = max(0, int((free - MIN_FREE) / rate / 60))
            except OSError:
                pass
        return s

    def fps(self):
        return 25 if self.cfg["standard"].upper() == "PAL" else 30

    def start(self):
        self.message = ""
        self.state = "starting"
        self.preview.stop()
        args, has_audio = capture_args(self.cfg)
        self.has_audio = has_audio
        folder = STICK.ensure("rw") / FOLDER
        try:
            folder.mkdir(exist_ok=True)
            if shutil.disk_usage(folder).free < MIN_FREE * 2:
                raise RuntimeError("USB stick is full")
            split = self.cfg.get("split", "off")
            seconds = round(float(split) * 60) if split not in ("off", "", "0") else 0
            if clock_source():   # the right time is known: name files by date
                pattern, start_no = str(folder / "%Y-%m-%d_%H-%M-%S.mkv"), None
            else:                # otherwise number them, so the order stays right
                pattern, start_no = str(folder / "CAM_%04d.mkv"), numbered(folder, "CAM")
            stamp = self.stamp_on()
            if stamp:
                write_stamp()
            SEGLIST.unlink(missing_ok=True)
            if not has_audio:
                log("warning: dongle has no sound device, recording picture only")
            hw = light_mode(self.cfg) and hw_encoder()
            # automatic recording watches the live picture to stop, so it keeps it
            live = live_on(self.cfg) or self.auto_on()
            began = time.time()
            self.proc = self.launch(record_cmd(self.cfg, args, has_audio, pattern, seconds,
                                               start_no, stamp, hw, live), has_audio)
            if hw:
                # if the hardware encoder fails on this picture, carry on in software
                for _ in range(30):
                    if self.proc.poll() is not None:
                        break
                    time.sleep(0.1)
                if self.proc.poll() is not None:
                    log("hardware encoder stopped, recording in software instead")
                    HW["ok"] = False
                    for f in folder.glob("*.mkv"):   # only the empty start it just made
                        if f.stat().st_mtime >= began - 1 and f.stat().st_size < 1_000_000:
                            f.unlink(missing_ok=True)
                    SEGLIST.unlink(missing_ok=True)
                    self.proc = self.launch(record_cmd(self.cfg, args, has_audio, pattern,
                                                       seconds, start_no, stamp, live=live),
                                            has_audio)
            if has_audio:
                self.meter.watch(self.proc)
            self.folder, self.part = folder, (0.0, "")
            self.free_at_start = shutil.disk_usage(folder).free
            self.finisher = Finisher(folder)
        except Exception:
            try:
                STICK.ensure("ro")
            except Exception:
                pass
            raise
        self.started = time.monotonic()
        self.seen_since = self.lost_since = None
        self.state = "recording"
        log("recording" + (f", a new file every {split} min" if seconds else ""))

    @staticmethod
    def launch(cmd, has_audio):
        proc = subprocess.Popen(cmd, start_new_session=True, stderr=subprocess.PIPE,
                                stdout=subprocess.PIPE if has_audio else subprocess.DEVNULL)
        log_output(proc, "ffmpeg:")
        return proc

    def stop(self, convert=True):
        self.state = "saving"
        ok = True
        if self.proc.poll() is None:
            self.proc.send_signal(signal.SIGINT)
            try:
                self.proc.wait(20)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        else:
            ok = False
            log("ffmpeg stopped by itself, code", self.proc.returncode)
        self.proc = None
        PREVIEW.unlink(missing_ok=True)
        STILL.unlink(missing_ok=True)
        if self.finisher:
            try:
                self.finisher.close(convert)
            except OSError as e:
                ok = False
                log("could not finish file:", e)
            self.finisher = None
        try:
            STICK.ensure("ro")
            log("saved, USB stick can be removed")
        except Exception as e:
            log("saved, but the USB stick is still busy:", e)
        self.state = "ready"
        return ok

    def snapshot(self):
        """Save the current picture as a photo on the stick."""
        if self.state in ("starting", "saving"):
            raise RuntimeError("Busy, try again in a moment")
        def fresh(since=0):
            try:
                t = STILL.stat().st_mtime
                return t > since and time.time() - t < 3
            except OSError:
                return False
        if not fresh() and self.idle():
            # live view is off, so nothing is making pictures: start for a moment
            asked = time.time()
            until = time.monotonic() + 7
            self.preview.photo_until = time.monotonic() + 8
            while time.monotonic() < until and not fresh(asked):
                self.preview.tick()
                time.sleep(0.2)
        try:
            if not fresh():
                raise FileNotFoundError
            data = STILL.read_bytes()
        except FileNotFoundError:
            raise RuntimeError("No picture yet. Check that the camcorder is on")
        with STICK.writable() as folder:
            if clock_source():
                name = dated(folder, ".jpg")
            else:
                name = f"IMG_{numbered(folder, 'IMG'):04d}.jpg"
            tmp = folder / (name + ".part")
            tmp.write_bytes(data)
            tmp.rename(folder / name)
        log("photo saved", name)
        return name

    def rename(self, old, new_base):
        if not self.idle():
            raise RuntimeError("Stop the recording first")
        if not isinstance(old, str) or not valid_name(old):
            raise ValueError("Unknown file")
        new_base = str(new_base).strip().rstrip(".")   # Windows dislikes a dot at the end
        if not SAFE_NAME.fullmatch(new_base) or new_base.startswith("."):
            raise ValueError('A name can\'t be empty or contain \\ / : * ? " < > |')
        new = new_base + Path(old).suffix.lower()
        with STICK.writable() as folder:
            if not (folder / old).is_file():
                raise RuntimeError("That file isn't there any more")
            if new.lower() != old.lower() and (folder / new).exists():
                raise RuntimeError("A file with that name already exists")
            (folder / old).rename(folder / new)
        log("renamed", old, "to", new)
        return new

    def fail(self, e):
        log("ERROR:", e)
        self.message = str(e)
        self.state = "error"
        self.error_until = time.monotonic() + 5

    def loop(self):
        while not self.quit:
            try:
                cmd = self.commands.get(timeout=0.5)
            except queue.Empty:
                cmd = None
            if self.quit:
                break
            try:
                auto = self.auto_tick()
                if self.state == "recording":
                    full = False
                    try:
                        full = shutil.disk_usage(self.folder).free < MIN_FREE
                    except OSError:
                        pass
                    by_hand = cmd in ("stop", "toggle")
                    if by_hand or full or auto == "stop" or self.proc.poll() is not None:
                        if auto == "stop" and not by_hand:
                            log("picture gone, stopping")
                        self.auto_blocked = by_hand   # don't restart while the picture is still there
                        if not self.stop():
                            self.fail("The recording ended early. Check the cables and USB stick.")
                        elif full:
                            self.message = "Stopped because the USB stick is full"
                        while not self.commands.empty():  # ignore presses made while saving
                            self.commands.get()
                elif cmd in ("start", "toggle"):
                    self.start()
                elif auto == "start":
                    log("picture detected, recording automatically")
                    try:
                        self.start()
                    except Exception:
                        self.auto_retry_at = time.monotonic() + 30   # wait before trying again
                        raise
                elif self.state == "error" and time.monotonic() > self.error_until:
                    self.state = "ready"
            except Exception as e:
                self.fail(e)
        self.preview.stop()
        if self.proc:
            self.stop(convert=False)  # shutting down: keep the MKV, be quick


def led_loop(rec, led):
    # (seconds on, seconds off)
    pattern = {"ready": (0.05, 1.95), "recording": (0.5, 0),
               "starting": (0.1, 0.1), "saving": (0.1, 0.1), "error": (0.5, 0.5)}
    while True:
        on, off = pattern[rec.state]
        led.on()
        time.sleep(on)
        if off:
            led.off()
            time.sleep(off)


# ---------------------------------------------------------------- network folder

def share_info():
    """User, password and address of the network folder, or None if not set up."""
    try:
        fields = dict(re.findall(r"(?m)^(\w+)\s*=\s*(.*?)\s*$", SHARE_CONF.read_text()))
    except OSError:
        return None
    if not fields.get("password"):
        return None
    try:
        ips = subprocess.run(["hostname", "-I"], capture_output=True, text=True,
                             timeout=3).stdout.split()
        on = subprocess.run(["systemctl", "is-active", "--quiet", "smbd"],
                            capture_output=True, timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError):
        ips, on = [], False
    return {"user": fields.get("user", "camcorder"), "password": fields["password"],
            "share": "camcorder", "host": socket.gethostname(),
            "ips": [i for i in ips if ":" not in i and not i.startswith("172.17.")], "on": on}


# ---------------------------------------------------------------- updates

UPDATER = {"proc": None}


def source_dir():
    """The folder the project was installed from, if it's a git clone."""
    try:
        d = Path((PAGE.parent / "source").read_text().strip())
    except OSError:
        return None
    return d if (d / ".git").exists() else None


def git(d, *args, timeout=60):
    """Run git as the folder's owner, so the files stay theirs."""
    st = d.stat()
    pw = pwd.getpwuid(st.st_uid)
    env = {"HOME": pw.pw_dir, "PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "GIT_TERMINAL_PROMPT": "0"}
    pre = [] if os.geteuid() == st.st_uid else ["runuser", "-u", pw.pw_name, "--"]
    return subprocess.run([*pre, "git", "-C", str(d), *args], capture_output=True,
                          text=True, env=env, timeout=timeout)


def check_update():
    d = source_dir()
    if not d:
        return {"current": version(),
                "error": "Updating from here needs the project installed with git clone."}
    try:
        if git(d, "fetch", "--quiet", timeout=40).returncode:
            raise OSError
    except (OSError, subprocess.SubprocessError):
        return {"current": version(),
                "error": "Couldn't reach GitHub. Is the Pi connected to the internet?"}
    behind = git(d, "rev-list", "--count", "HEAD..@{u}").stdout.strip()
    latest = git(d, "log", "-1", "--format=%h %cd", "--date=short", "@{u}").stdout.strip()
    return {"current": version(), "behind": int(behind or 0), "latest": latest}


def update_running():
    p = UPDATER["proc"]
    if p is not None:
        return p.poll() is None
    try:
        return subprocess.run(["systemctl", "is-active", "--quiet", UPDATE_UNIT],
                              capture_output=True, timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def start_update():
    d = source_dir()
    if not d:
        raise RuntimeError("Updating from here needs the project installed with git clone.")
    if update_running():
        raise RuntimeError("An update is already running")
    pw = pwd.getpwuid(d.stat().st_uid)
    q = shlex.quote
    # git runs as the folder's owner, in a clean environment, so the files stay theirs
    pull = (f"env -i HOME={q(pw.pw_dir)} PATH=/usr/sbin:/usr/bin:/sbin:/bin GIT_TERMINAL_PROMPT=0 "
            f"git -C {q(str(d))} pull --ff-only")
    if os.geteuid() != d.stat().st_uid:
        pull = f"runuser -u {q(pw.pw_name)} -- {pull}"
    # The installer restarts this program, so the update runs on its own, outside it
    script = (f"{{ echo \"Updating $(date)\"; {pull} && bash {q(str(d / 'install.sh'))}; "
              f"echo \"result $?\"; }} > {q(str(UPDATE_LOG))} 2>&1")
    UPDATE_LOG.write_text("Starting the update\n")
    try:
        subprocess.run(["systemd-run", "--unit", UPDATE_UNIT, "--collect", "--quiet",
                        "/bin/bash", "-c", script], check=True, capture_output=True, timeout=20)
        UPDATER["proc"] = None
    except (FileNotFoundError, subprocess.CalledProcessError):
        # no systemd-run: run it in the background. The restart at the end may cut
        # the installer short, but by then the new version is in place
        UPDATER["proc"] = subprocess.Popen(["/bin/bash", "-c", script], start_new_session=True)
    log("update started")


def update_progress():
    try:
        lines = UPDATE_LOG.read_text(errors="replace").splitlines()
    except OSError:
        lines = []
    result = None
    for line in reversed(lines):
        if m := re.fullmatch(r"result (\d+)", line.strip()):
            result = int(m[1])
            break
    return {"running": update_running(), "result": result, "log": lines[-6:],
            "version": version()}


# ---------------------------------------------------------------- diagnostics

def diagnostics(rec):
    """Everything worth checking when something doesn't work."""
    items = []

    def add(label, value, ok=None):
        items.append({"label": label, "value": value, "ok": ok})

    v = find_video()
    if v:
        add("Capture dongle", f"{v[0]} ({v[1]})", True)
        if v[1] == "uvcvideo":
            fmt, size = uvc_format(v[0], rec.cfg["standard"].upper() == "PAL")
            add("Picture format", f"{size} {fmt or '(format not listed)'}", bool(fmt))
        else:
            add("Picture format", f"{rec.cfg['standard']}, input {rec.cfg['input']}")
        audio = find_audio(v[2])
        add("Sound", audio or "not found, recording without sound", bool(audio))
    else:
        add("Capture dongle", "not found. Check its USB plug", False)
    lost = damaged(60)
    if lost:
        add("Dongle frames", f"{lost} incomplete in the last minute, left out of the video. "
            "Usually too little power, or a busy USB bus", False)
    else:
        add("Dongle frames", "none lost in the last minute", True)
    light = light_mode(rec.cfg)
    enc = "software encoder"
    if light and HW["ok"]:
        enc = "hardware encoder"
    add("Performance", f"{'Light' if light else 'Full quality'}, {enc} ({pi_model() or 'unknown model'})")
    s = find_stick()
    if s:
        free = ""
        if STICK.mounted():
            try:
                free = f", {shutil.disk_usage(MOUNT).free / 1e9:.1f} GB free"
            except OSError:
                pass
        add("USB stick", s[0] + free, True)
    else:
        add("USB stick", "not found. Use one formatted as exFAT", False)
    src = clock_source()
    add("Clock", time.strftime("%d %b %Y %H:%M ") +
        {"internet": "(from the internet)", "phone": "(from your phone)"}.get(
            src, "(may be wrong: open this page on your phone to set it)"), src is not None)
    if rec.auto_on():
        lvl = rec.level
        add("Automatic recording", "waiting for a picture" if lvl is None else
            f"picture level {lvl}, records above {rec.cfg['auto_threshold']}")
    try:
        t = subprocess.run(["vcgencmd", "get_throttled"], capture_output=True,
                           text=True, timeout=3).stdout
        n = int(t.split("=")[1], 16)
        if n & 0x1:
            add("Power", "too low right now. Use a stronger power supply or cable", False)
        elif n & 0x10000:
            add("Power", "dropped too low since start-up. Video may stutter", False)
        else:
            add("Power", "OK", True)
        if n & 0x4:
            add("Speed", "slowed down right now (heat or power)", False)
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        pass
    try:
        c = int(Path("/sys/class/thermal/thermal_zone0/temp").read_text()) / 1000
        add("Temperature", f"{c:.0f} °C", c < 75)
    except (OSError, ValueError):
        pass
    try:
        out = subprocess.run(["nmcli", "-t", "-f", "NAME,TYPE", "connection", "show", "--active"],
                             capture_output=True, text=True, timeout=3).stdout
        wifi = [l.rsplit(":", 1)[0] for l in out.splitlines() if l.endswith("wireless")]
        if HOTSPOT in wifi:
            add("Wi-Fi", "the Pi's own network (Camcorder)")
        else:
            add("Wi-Fi", wifi[0] if wifi else "not connected")
        add("Own network", f"mode {rec.cfg.get('hotspot', 'off')}")
    except (OSError, subprocess.SubprocessError):
        pass
    sh = share_info()
    if sh:
        add("Network folder", f"\\\\{sh['host']}.local\\{sh['share']}" if sh["on"]
            else "off (the file sharing service isn't running)", sh["on"])
    else:
        add("Network folder", "not set up. Run the installer again", False)
    add("Version", version())
    return {"items": items, "log": list(LOG)[-40:]}


# ---------------------------------------------------------------- web page

class Web(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 5   # a paused video must not keep the USB stick busy
    rec = None

    def log_message(self, *a):
        pass

    def reply(self, code, body=b"", kind="application/json"):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def stream(self):
        """The live picture as one long MJPEG stream: each new frame is pushed the
        moment ffmpeg writes it, with no asking and waiting per frame."""
        if not live_on(self.rec.cfg):
            return self.reply(409, {"error": "Live view is off"})
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        last, quiet_since = None, time.monotonic()
        while live_on(self.rec.cfg):
            self.rec.preview.wanted = time.monotonic()
            try:
                stamp = PREVIEW.stat().st_mtime_ns
                data = PREVIEW.read_bytes() if stamp != last else None
            except OSError:
                stamp, data = None, None
            if data:
                last, quiet_since = stamp, time.monotonic()
                self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                                 + str(len(data)).encode() + b"\r\n\r\n" + data + b"\r\n")
                self.wfile.flush()
            elif time.monotonic() - quiet_since > 8:
                return   # no picture: the page opens a new stream when one comes back
            time.sleep(0.02)

    def library(self):
        """The recordings folder, only while idle so recording always comes first."""
        if not self.rec.idle():
            raise RuntimeError("Recordings are available when the recorder is idle")
        return STICK.ensure("read") / FOLDER

    def do_GET(self):
        path, _, query = self.path.partition("?")
        path = urllib.parse.unquote(path)
        rec = self.rec
        try:
            if path == "/":
                self.reply(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            elif path in ("/manifest.json", "/icon-180.png", "/icon-512.png"):
                kind = "application/manifest+json" if path.endswith("json") else "image/png"
                self.reply(200, (PAGE.parent / path[1:]).read_bytes(), kind)
            elif path == "/api/status":
                if query == "view":   # the page is open and showing the live picture
                    rec.preview.wanted = time.monotonic()
                self.reply(200, {**rec.status(), "live": picture_fresh()})
            elif path == "/stream.mjpg":
                self.stream()
            elif path == "/api/level":
                self.reply(200, {"levels": rec.meter.now(), "audio": rec.has_audio})
            elif path == "/wifi-qr.svg":   # phones join the Pi's network by scanning this
                info = hotspot_info()
                if not info:
                    return self.reply(404, {"error": "No hotspot set up"})
                esc = lambda t: re.sub(r'([\\;,:"])', r"\\\1", t)
                qr = subprocess.run(["qrencode", "-t", "SVG", "-m", "2", "-o", "-",
                                     f"WIFI:T:WPA;S:{esc(info['ssid'])};P:{esc(info['password'])};;"],
                                    capture_output=True, check=True).stdout
                self.reply(200, qr, "image/svg+xml")
            elif path == "/api/hotspot":   # lets the phone app learn the Pi's network
                info = hotspot_info()
                self.reply(200 if info else 404, info or {"error": "No hotspot set up"})
            elif path == "/api/share":
                info = share_info()
                self.reply(200 if info else 404, info or {"error": "The network folder isn't set up. Run the installer again"})
            elif path == "/api/update":
                self.reply(200, check_update())
            elif path == "/api/update/progress":
                self.reply(200, update_progress())
            elif path == "/api/diagnostics":
                self.reply(200, diagnostics(rec))
            elif path == "/api/settings":
                keys = ("standard", "input", "aspect", "auto_record", "split", "date_stamp",
                        "performance")
                self.reply(200, {**{k: rec.cfg[k] for k in keys}, "inputs": list_inputs(),
                                 "model": pi_model(), "light": light_mode(rec.cfg)})
            elif path == "/preview.jpg":
                rec.preview.wanted = time.monotonic()
                try:
                    fresh = time.time() - PREVIEW.stat().st_mtime < 3
                    data = PREVIEW.read_bytes() if fresh else b""
                except OSError:
                    data = b""
                self.reply(200 if data else 404, data, "image/jpeg")
            elif path == "/api/files":
                folder = self.library()
                self.reply(200, {"files": list_media(folder),
                                 "free": shutil.disk_usage(MOUNT).free})
            elif path.startswith("/thumbs/") and valid_name(path[8:]):
                self.reply(200, thumbnail(self.library(), path[8:]), "image/jpeg")
            elif path.startswith("/files/") and valid_name(path[7:]):
                self.send_file(path[7:], query == "download")
            else:
                self.reply(404, {"error": "Not found"})
        except (ConnectionError, TimeoutError):
            self.close_connection = True
        except FileNotFoundError:
            self.reply(404, {"error": "Not found"})
        except (RuntimeError, OSError, subprocess.SubprocessError) as e:
            self.reply(409, {"error": str(e)})

    def send_file(self, name, download):
        kinds = {".mp4": "video/mp4", ".mkv": "video/x-matroska", ".jpg": "image/jpeg"}
        with open(self.library() / name, "rb") as f:
            size = os.fstat(f.fileno()).st_size
            first, last, code = 0, size - 1, 200
            # iPhones only play video from servers that support ranges
            m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
            if m and (m[1] or m[2]):
                code = 206
                if m[1]:
                    first = int(m[1])
                    last = min(int(m[2] or last), last)
                else:
                    first = max(0, size - int(m[2]))
                if first > last:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    return self.end_headers()
            self.send_response(code)
            self.send_header("Content-Type", kinds[Path(name).suffix.lower()])
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(last - first + 1))
            if code == 206:
                self.send_header("Content-Range", f"bytes {first}-{last}/{size}")
            if download:
                plain = re.sub(r"[^A-Za-z0-9._ -]", "_", name)
                self.send_header("Content-Disposition", f'attachment; filename="{plain}"; '
                                 f"filename*=UTF-8''{urllib.parse.quote(name)}")
            self.end_headers()
            f.seek(first)
            left = last - first + 1
            while left:
                if not self.rec.idle():
                    self.close_connection = True   # recording goes first
                    return
                data = f.read(min(262144, left))
                if not data:
                    self.close_connection = True
                    return
                self.wfile.write(data)
                left -= len(data)

    def do_POST(self):
        rec = self.rec
        length = int(self.headers.get("Content-Length") or 0)
        # This header stops other websites from pressing the buttons
        if self.headers.get("X-Camcorder") != "1" or length > 4096:
            self.close_connection = True
            return self.reply(403, {"error": "Not allowed"})
        body = self.rfile.read(length)
        try:
            data = json.loads(body or b"{}")
            if not isinstance(data, dict):
                raise ValueError("Invalid request")
            if self.path in ("/api/start", "/api/stop"):
                rec.send(self.path[5:])
                return self.reply(202, {})
            if self.path == "/api/snapshot":
                return self.reply(200, {"name": rec.snapshot()})
            if self.path == "/api/live":   # works while recording too
                on = data.get("on")
                if not isinstance(on, bool):
                    raise ValueError("on must be true or false")
                save_conf(rec.cfg, {"live_view": "on" if on else "off"})
                if not on and rec.idle() and not rec.auto_on():
                    rec.preview.stop()
                log("live view", "on" if on else "off")
                return self.reply(200, {"live_view": on})
            if self.path == "/api/clock":
                return self.reply(200, {"source": set_clock(
                    data.get("time"), data.get("tz"), not rec.idle())})
            if self.path == "/api/wifi-test":
                action = data.get("action")
                if action == "start":
                    WIFI_TEST.start()
                    return self.reply(202, {"minutes": WifiTest.MINUTES})
                if action == "stop":
                    WIFI_TEST.stop()
                    return self.reply(202, {})
                return self.reply(400, {"error": "Unknown action"})
            if self.path not in ("/api/settings", "/api/shutdown", "/api/rename", "/api/update"):
                return self.reply(404, {"error": "Not found"})
            if not rec.idle():
                return self.reply(409, {"error": "Stop the recording first"})
            if self.path == "/api/rename":
                return self.reply(200, {"name": rec.rename(data.get("name"), data.get("to", ""))})
            if self.path == "/api/update":
                start_update()
                return self.reply(202, {})
            if self.path == "/api/shutdown":
                self.reply(202, {})
                subprocess.Popen(["systemctl", "poweroff"])
                return
            ok = {"standard": r"PAL|NTSC", "aspect": r"4:3|16:9", "input": r"\d",
                  "auto_record": r"on|off", "split": "|".join(SPLITS), "date_stamp": r"on|off",
                  "performance": r"auto|full|light"}
            if not data or not all(k in ok and re.fullmatch(ok[k], str(v)) for k, v in data.items()):
                return self.reply(400, {"error": "Invalid setting"})
            save_conf(rec.cfg, {k: str(v) for k, v in data.items()})
            if "performance" in data and light_mode(rec.cfg):
                threading.Thread(target=hw_encoder, daemon=True).start()
            if "auto_record" in data:
                rec.auto_blocked = False
                log("automatic recording", data["auto_record"])
            if data.keys() - {"auto_record", "split"}:
                rec.preview.stop()   # start the live picture again with the new settings
            self.reply(200, {})
        except ValueError as e:
            self.reply(400, {"error": str(e) or "Invalid request"})
        except (RuntimeError, subprocess.SubprocessError) as e:
            self.reply(409, {"error": str(e)})
        except OSError as e:
            self.reply(500, {"error": str(e)})


def start_web(rec, port):
    Web.rec = rec
    ThreadingHTTPServer.daemon_threads = True
    server = ThreadingHTTPServer(("", port), Web)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def housekeeping():
        while True:
            for job in (rec.preview.tick, lambda: STICK.tick(rec)):
                try:
                    job()
                except Exception as e:
                    log("warning:", e)
            time.sleep(0.5)
    threading.Thread(target=housekeeping, daemon=True).start()
    return server


# ---------------------------------------------------------------- keypads and remotes

def keypads():
    """Keyboards, keypads, presenters and Bluetooth camera remotes."""
    try:
        import evdev
    except ImportError:
        return []
    found = []
    for path in evdev.list_devices():
        try:
            d = evdev.InputDevice(path)
            keys = d.capabilities().get(evdev.ecodes.EV_KEY, [])
            # real keys, not mouse buttons. vc4-hdmi is the TV remote over HDMI.
            if any(k < 0x100 for k in keys) and not d.name.startswith("vc4-hdmi"):
                found.append(d)
            else:
                d.close()
        except OSError:
            pass
    return found


def watch_keys(rec):
    """Any key on any keypad or remote starts or stops recording."""
    try:
        import evdev
        import select
    except ImportError:
        log("python3-evdev missing, keypads and remotes are off")
        return
    devices, last, scanned = {}, 0, 0
    while True:
        if time.monotonic() - scanned > 3:   # remotes can connect at any time
            scanned = time.monotonic()
            for d in keypads():
                if d.path in devices:
                    d.close()
                else:
                    devices[d.path] = d
                    log("keypad/remote connected:", d.name)
        if not devices:
            time.sleep(1)
            continue
        ready, _, _ = select.select(list(devices.values()), [], [], 1)
        for d in ready:
            try:
                for e in d.read():
                    # value 1 = key down. Camera remotes send two keys at once,
                    # so presses within a second count as one.
                    if (e.type == evdev.ecodes.EV_KEY and e.value == 1 and e.code < 0x100
                            and time.monotonic() - last > 1):
                        last = time.monotonic()
                        rec.send("toggle")
            except OSError:
                log("keypad/remote disconnected:", d.name)
                devices.pop(d.path, None)


# ---------------------------------------------------------------- the Pi's own Wi-Fi

HOTSPOT = "camcorder-hotspot"
HOTSPOT_IP = "10.42.0.1"


def hotspot_info():
    """Name and password of the Pi's own network, or None if it has none."""
    r = subprocess.run(["nmcli", "-s", "-g", "802-11-wireless.ssid,802-11-wireless-security.psk",
                        "connection", "show", HOTSPOT], capture_output=True, text=True)
    lines = r.stdout.splitlines()
    if r.returncode or len(lines) < 2:
        return None
    return {"ssid": lines[0], "password": lines[1], "address": HOTSPOT_IP}


def wifi_connected():
    out = subprocess.run(["nmcli", "-t", "-f", "TYPE,STATE", "device"],
                         capture_output=True, text=True).stdout
    return any(l.startswith("wifi:connected") for l in out.splitlines())


_active = [0.0, False]   # when it was checked, and the answer


def hotspot_active():
    """Is the Pi on its own network right now? Checked at most every 5 seconds."""
    if time.monotonic() - _active[0] > 5:
        try:
            out = subprocess.run(["nmcli", "-t", "-f", "NAME", "connection", "show", "--active"],
                                 capture_output=True, text=True, timeout=3).stdout
            _active[1] = HOTSPOT in out.splitlines()
        except (OSError, subprocess.SubprocessError):
            _active[1] = False
        _active[0] = time.monotonic()
    return _active[1]


class WifiTest:
    """Turns on the Pi's own network for a few minutes, so a phone can join it once
    and remember it, then goes back to the normal Wi-Fi by itself."""
    MINUTES = 10

    def __init__(self):
        self.until = 0
        self.lock = threading.Lock()

    def left(self):
        return max(0, int(self.until - time.monotonic()))

    def start(self):
        with self.lock:
            if self.left():
                self.until = time.monotonic() + self.MINUTES * 60   # already on: extend
                return
            if not hotspot_info():
                raise RuntimeError("The Pi has no Wi-Fi network of its own. "
                                   "Run: sudo camcorder hotspot auto")
            if hotspot_active():
                raise RuntimeError("The Camcorder Wi-Fi is already on")
            self.until = time.monotonic() + self.MINUTES * 60
        threading.Thread(target=self._run, daemon=True).start()

    def stop(self):
        self.until = 0

    def _run(self):
        time.sleep(2)   # let the page get its answer before the network changes
        log(f"Camcorder Wi-Fi on for {self.MINUTES} minutes")
        r = subprocess.run(["nmcli", "connection", "up", HOTSPOT], capture_output=True, text=True)
        if r.returncode:
            log("could not start the Camcorder Wi-Fi:", (r.stderr or r.stdout).strip())
            self.until = 0
        _active[0] = 0
        while self.left():
            time.sleep(1)
        subprocess.run(["nmcli", "connection", "down", HOTSPOT], capture_output=True)
        subprocess.run(["nmcli", "device", "connect", "wlan0"], capture_output=True)
        time.sleep(5)
        _active[0] = 0
        if wifi_connected():
            log("back on the normal Wi-Fi")
        else:
            # never leave the Pi with no network at all
            log("normal Wi-Fi not found, keeping the Camcorder Wi-Fi on")
            subprocess.run(["nmcli", "connection", "up", HOTSPOT], capture_output=True)
            _active[0] = 0


WIFI_TEST = WifiTest()


def wifi_state():
    return {"own": hotspot_active(), "test_left": WIFI_TEST.left()}


def hotspot(mode):
    """auto: own network only when no known Wi-Fi is found. always / off."""
    cfg = load_conf()
    if mode == "off":
        if hotspot_info():
            subprocess.run(["nmcli", "connection", "delete", HOTSPOT], check=True)
        save_conf(cfg, {"hotspot": "off"})
        log("Hotspot off. The Pi only uses your normal Wi-Fi.")
        return
    if not hotspot_info():
        password = "".join(secrets.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(10))
        subprocess.run(["rfkill", "unblock", "wifi"])
        subprocess.run([
            "nmcli", "connection", "add", "type", "wifi", "ifname", "wlan0",
            "con-name", HOTSPOT, "ssid", "Camcorder", "autoconnect", "no",
            "802-11-wireless.mode", "ap", "802-11-wireless.band", "bg",
            "ipv4.method", "shared", "ipv4.addresses", HOTSPOT_IP + "/24",
            "wifi-sec.key-mgmt", "wpa-psk", "wifi-sec.proto", "rsn",
            "wifi-sec.pairwise", "ccmp", "wifi-sec.group", "ccmp",
            "wifi-sec.pmf", "disable", "wifi-sec.psk", password],
            check=True, stdout=subprocess.DEVNULL)
    always = mode == "always"
    subprocess.run(["nmcli", "connection", "modify", HOTSPOT,
                    "connection.autoconnect", "yes" if always else "no",
                    "connection.autoconnect-priority", "100" if always else "0"], check=True)
    save_conf(cfg, {"hotspot": mode})
    info = hotspot_info()
    log(f"Wi-Fi network:  {info['ssid']}")
    log(f"Password:       {info['password']}")
    log(f"Address:        http://{socket.gethostname()}.local  (or http://{HOTSPOT_IP})")
    # iPhone and Android cameras join Wi-Fi from this code
    qr = f"WIFI:T:WPA;S:{info['ssid']};P:{info['password']};;"
    if shutil.which("qrencode"):
        log("Scan this with your phone's camera to join:")
        subprocess.run(["qrencode", "-t", "ansiutf8", qr])
        png = Path("/usr/local/share/camcorder/wifi-qr.png")
        if subprocess.run(["qrencode", "-s", "12", "-o", str(png), qr]).returncode == 0:
            log(f"Printable copy: {png}")
    if always:
        log("The Pi now leaves your normal Wi-Fi, so an SSH session over Wi-Fi will drop.")
        subprocess.run(["nmcli", "connection", "up", HOTSPOT], check=True)
    else:
        log("The Pi starts this network by itself when it finds no known Wi-Fi")
        log("within 45 seconds of switching on, for example outdoors.")
        log("To add it to your phone now, run:  sudo camcorder hotspot try")


def auto_hotspot(cfg):
    time.sleep(45)   # give the home Wi-Fi time to connect first
    if cfg.get("hotspot", "off") == "auto" and not wifi_connected() and hotspot_info():
        log("no known Wi-Fi found, starting the Camcorder network")
        subprocess.run(["nmcli", "connection", "up", HOTSPOT])


# ---------------------------------------------------------------- start-up and commands

def run():
    cfg = load_conf()
    rec = Recorder(cfg)
    try:
        from gpiozero import LED, Button
        button = Button(cfg.getint("button_gpio"), bounce_time=0.05)
        button.when_pressed = lambda: rec.send("toggle")
        led = LED(cfg.getint("led_gpio"))
        threading.Thread(target=led_loop, args=(rec, led), daemon=True).start()
    except Exception as e:
        log("no button/LED available, use 'sudo camcorder toggle':", e)
    signal.signal(signal.SIGUSR1, lambda *_: rec.send("toggle"))

    def bye(*_):
        rec.quit = True
    signal.signal(signal.SIGTERM, bye)
    signal.signal(signal.SIGINT, bye)
    threading.Thread(target=watch_keys, args=(rec,), daemon=True).start()
    threading.Thread(target=auto_hotspot, args=(cfg,), daemon=True).start()
    threading.Thread(target=stamp_loop, args=(cfg,), daemon=True).start()
    if light_mode(cfg):   # find out now, so the first recording doesn't wait for it
        threading.Thread(target=hw_encoder, daemon=True).start()
    try:
        start_web(rec, cfg.getint("web_port"))
    except OSError as e:
        log("phone control is off:", e)   # the button still works
    log("ready")
    rec.loop()


def show_share():
    info = share_info()
    if not info:
        sys.exit("The network folder isn't set up. Run: sudo bash install.sh")
    log(f"Windows:  \\\\{info['host']}.local\\{info['share']}")
    for ip in info["ips"]:
        log(f"          \\\\{ip}\\{info['share']}")
    log(f"Mac:      smb://{info['host']}.local/{info['share']}")
    log(f"User:     {info['user']}")
    log(f"Password: {info['password']}")
    if not info["on"]:
        log("The file sharing service isn't running. Try: sudo systemctl restart smbd")


def check():
    v = find_video()
    if v:
        log(f"Dongle:    OK  {v[0]} ({v[1]})")
        if v[1] == "uvcvideo":
            fmt, size = uvc_format(v[0], load_conf()["standard"].upper() == "PAL")
            log(f"Picture:   {size} {fmt or '(format not listed)'}")
        log(f"Sound:     {find_audio(v[2]) or 'NOT FOUND'}")
        subprocess.run(["v4l2-ctl", "-d", v[0], "--list-inputs"])
    else:
        log("Dongle:    NOT FOUND (run lsusb to see what is plugged in)")
    s = find_stick()
    log(f"USB stick: {'OK  ' + s[0] if s else 'NOT FOUND (format it as exFAT)'}")
    if not s:
        subprocess.run(["lsblk", "-o", "PATH,TRAN,HOTPLUG,FSTYPE,MOUNTPOINT"])
    pads = keypads()
    log("Remotes:   " + (", ".join(d.name for d in pads) if pads else "none connected (optional)"))
    port = load_conf()["web_port"]
    log(f"Phone:     http://{socket.gethostname()}.local" + ("" if port == "80" else ":" + port))
    info = share_info()
    if info:
        log(f"Network folder: \\\\{info['host']}.local\\{info['share']}  "
            "(user and password: sudo camcorder share)")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "check"
    if cmd == "run":
        run()
    elif cmd == "check":
        check()
    elif cmd == "share":
        show_share()
    elif cmd == "toggle":
        sys.exit(subprocess.run(["systemctl", "kill", "--kill-whom=main",
                                 "-s", "USR1", "camcorder"]).returncode)
    elif cmd == "hotspot" and sys.argv[2:3] in (["auto"], ["always"], ["off"], ["on"]):
        hotspot({"on": "always"}.get(sys.argv[2], sys.argv[2]))
    elif cmd == "hotspot" and sys.argv[2:] == ["try"]:
        info = hotspot_info()
        if not info:
            sys.exit("The Pi has no Wi-Fi network of its own. Run: sudo camcorder hotspot auto")
        req = urllib.request.Request(
            f"http://127.0.0.1:{load_conf()['web_port']}/api/wifi-test",
            data=b'{"action": "start"}', headers={"X-Camcorder": "1"})
        try:
            urllib.request.urlopen(req, timeout=5)
        except Exception as e:
            sys.exit(f"The recorder didn't answer ({e}). Is it running? "
                     "Try: sudo systemctl restart camcorder")
        log(f"In a few seconds the Pi switches to its own Wi-Fi for {WifiTest.MINUTES} minutes.")
        log(f"Network: {info['ssid']}   Password: {info['password']}")
        log("Join it on your phone now; it remembers it after that.")
        log(f"This connection will drop. Meanwhile the Pi is at {HOTSPOT_IP}.")
        log("Afterwards it goes back to your normal Wi-Fi by itself.")
    elif cmd == "hotspot" and len(sys.argv) == 2:
        info = hotspot_info()
        log(f"Mode: {load_conf().get('hotspot', 'off')}")
        if info:
            log(f"Wi-Fi network: {info['ssid']}  Password: {info['password']}")
            if shutil.which("qrencode"):
                subprocess.run(["qrencode", "-t", "ansiutf8",
                                f"WIFI:T:WPA;S:{info['ssid']};P:{info['password']};;"])
    else:
        sys.exit("usage: camcorder [run|check|toggle|share|hotspot [auto|always|off|try]]")
