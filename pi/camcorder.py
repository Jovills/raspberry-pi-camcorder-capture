#!/usr/bin/env python3
"""Camcorder recorder with button and phone control.
Commands: run | check | toggle | hotspot [auto|always|off]"""
import collections, configparser, json, os, queue, re, secrets, shutil, signal, socket
import subprocess, sys, threading, time, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

CONF = "/etc/camcorder.conf"
MOUNT = Path("/media/camcorder")
MOUNT_RO = Path("/media/camcorder-view")   # read-only, for the phone's file list
PAGE = Path("/usr/local/share/camcorder/index.html")
PREVIEW = Path(os.environ.get("RUNTIME_DIRECTORY", "/tmp")) / "preview.jpg"
MIN_FREE = 300 * 1024 * 1024
# Linux drivers used by analog capture dongles
DRIVERS = {"stk1160", "usbtv", "em28xx", "cx231xx", "uvcvideo"}


def load_conf():
    c = configparser.ConfigParser()
    c.read_dict({"camcorder": {
        "standard": "PAL", "input": "0", "aspect": "4:3", "crf": "18",
        "preset": "superfast", "motion": "normal", "button_gpio": "17", "led_gpio": "27",
        "web_port": "80", "auto_record": "off", "auto_threshold": "6"}})
    c.read(CONF)
    return c["camcorder"]


def save_conf(cfg, changes):
    """Change values in the config file but keep its comments."""
    text = Path(CONF).read_text() if Path(CONF).exists() else "[camcorder]\n"
    for k, v in changes.items():
        cfg[k] = v
        text, n = re.subn(rf"(?m)^{k}\s*=.*$", f"{k} = {v}", text)
        if not n:
            text = text.rstrip("\n") + f"\n{k} = {v}\n"
    tmp = Path(CONF + ".new")
    tmp.write_text(text)
    tmp.replace(CONF)


LOG = collections.deque(maxlen=80)   # recent messages, for the diagnostics panel


def log(*a):
    msg = " ".join(str(x) for x in a)
    print(msg, flush=True)
    if not LOG or not LOG[-1].endswith(" " + msg):   # skip repeats
        LOG.append(time.strftime("%H:%M:%S ") + msg)


def log_output(proc, prefix):
    """Copy a program's error messages into the log."""
    def run():
        for line in proc.stderr:
            line = line.strip()
            if line and "deprecated pixel format" not in line:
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


def preview_args(cfg):
    size = "640:360" if cfg["aspect"] == "16:9" else "480:360"
    return ["-map", "0:v", "-vf", f"fps=5,scale={size},format=yuvj420p", "-q:v", "6",
            "-f", "image2", "-update", "1", "-atomic_writing", "1", "-y", str(PREVIEW)]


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


def mount_stick():
    s = find_stick()
    if not s:
        raise RuntimeError("no formatted USB stick found")
    part, where = s
    if where:
        return Path(where)
    MOUNT.mkdir(parents=True, exist_ok=True)
    subprocess.run(["mount", part, str(MOUNT)], check=True)
    return MOUNT


def unmount_stick(where):
    subprocess.run(["sync"])
    subprocess.run(["umount", str(where)])


def next_name(folder):
    # Numbered, because a Pi has no clock when it is offline
    used = [int(m[1]) for f in folder.iterdir()
            if (m := re.match(r"CAM_(\d+)\.", f.name))]
    return f"CAM_{max(used, default=0) + 1:04d}"


class Preview:
    """Live picture while not recording. Only runs while a phone is watching."""
    def __init__(self, rec):
        self.rec, self.lock = rec, threading.Lock()
        self.proc, self.wanted, self.retry = None, 0, 0

    def tick(self):
        with self.lock:
            idle = self.rec.state in ("ready", "error")
            watching = time.monotonic() - self.wanted < 6
            if self.proc and (self.proc.poll() is not None or not watching or not idle):
                self._stop()
                self.retry = time.monotonic() + 3
            elif not self.proc and watching and idle and time.monotonic() > self.retry:
                try:
                    args, _ = capture_args(self.rec.cfg)
                except RuntimeError:
                    self.retry = time.monotonic() + 3
                    return
                self.proc = subprocess.Popen(
                    ["ffmpeg", "-loglevel", "error", "-nostdin", *args,
                     *preview_args(self.rec.cfg)], start_new_session=True,
                    stderr=subprocess.PIPE, text=True, errors="replace")
                log_output(self.proc, "preview:")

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

    def stop(self):
        with self.lock:
            self._stop()
            self.retry = 0


class Library:
    """Read-only view of the stick, unmounted again when nobody uses it."""
    def __init__(self, rec):
        self.rec, self.lock = rec, threading.Lock()
        self.root, self.ours, self.refs, self.last = None, False, 0, 0

    def open(self):
        with self.lock:
            if self.rec.state not in ("ready", "error"):
                raise RuntimeError("Recordings are available when the recorder is idle")
            s = find_stick()
            if not s:
                self._close(lazy=True)
                raise RuntimeError("No USB stick found")
            if not self.root:
                part, where = s
                if where:
                    self.root, self.ours = Path(where), where == str(MOUNT_RO)
                else:
                    MOUNT_RO.mkdir(parents=True, exist_ok=True)
                    subprocess.run(["mount", "-o", "ro", part, str(MOUNT_RO)], check=True)
                    self.root, self.ours = MOUNT_RO, True
            self.refs += 1
            return self.root / "CAMCORDER"

    def release(self):
        with self.lock:
            self.refs -= 1
            self.last = time.monotonic()

    def _close(self, lazy=False):
        if self.root and self.ours:
            subprocess.run(["umount", *(["-l"] if lazy else []), str(self.root)], check=True)
        self.root = None

    def tick(self):
        with self.lock:
            if self.root and not self.refs and time.monotonic() - self.last > 10:
                self._close()

    def close(self):
        """Called before recording. Running transfers stop because state changed."""
        end = time.monotonic() + 8
        while self.refs and time.monotonic() < end:
            time.sleep(0.1)
        with self.lock:
            self._close()


class Recorder:
    def __init__(self, cfg):
        self.cfg = cfg
        self.proc = None
        self.state = "ready"
        self.commands = queue.Queue()   # "start", "stop" or "toggle"
        self.message = ""
        self.started = 0
        self.file = self.root = None
        self.quit = False
        self.preview = Preview(self)
        self.library = Library(self)
        # automatic recording
        self.level = None
        self.seen_since = self.lost_since = None
        self.auto_blocked = False   # set when you stop by hand, until the picture goes
        self.auto_retry_at = 0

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

    def status(self):
        s = {"state": self.state, "message": self.message, "auto": self.auto_on(),
             "level": self.level, "wifi": wifi_state()}
        if self.state == "recording":
            s["seconds"] = int(time.monotonic() - self.started)
            s["file"] = self.file.stem
            try:
                free = shutil.disk_usage(self.root).free
                s["free"] = free
                size = self.file.stat().st_size
                if s["seconds"] > 20 and size:
                    # a still or dark picture compresses to almost nothing, so assume
                    # at least 300 KB/s (typical for camcorder video) to stay realistic
                    rate = max(size / s["seconds"], 300_000)
                    s["minutes_left"] = max(0, int((free - MIN_FREE) / rate / 60))
            except OSError:
                pass
        return s

    def start(self):
        self.message = ""
        self.state = "starting"
        self.preview.stop()
        self.library.close()
        args, has_audio = capture_args(self.cfg)
        self.root = mount_stick()
        try:
            folder = self.root / "CAMCORDER"
            folder.mkdir(exist_ok=True)
            if shutil.disk_usage(folder).free < MIN_FREE * 2:
                raise RuntimeError("USB stick is full")
            # MKV survives a power cut; it is turned into MP4 after stopping
            self.file = folder / (next_name(folder) + ".mkv")
            cmd = ["ffmpeg", "-hide_banner", "-loglevel", "warning", "-nostdin", *args,
                   "-map", "0:v"]
            if has_audio:
                cmd += ["-map", "1:a", "-af", "aresample=async=1000",
                        "-c:a", "aac", "-b:a", "192k"]
            else:
                log("warning: dongle has no sound device, recording picture only")
            # 25/30 fps keeps the camcorder look. "smooth" gives 50/60 fps
            mode = "send_field" if self.cfg["motion"] == "smooth" else "send_frame"
            cmd += ["-vf", f"bwdif=mode={mode},format=yuv420p,setdar="
                    + self.cfg["aspect"].replace(":", "/"),
                    "-c:v", "libx264", "-preset", self.cfg["preset"],
                    "-crf", self.cfg["crf"], "-g", "50", str(self.file)]
            cmd += preview_args(self.cfg)
            self.proc = subprocess.Popen(cmd, start_new_session=True,
                                         stderr=subprocess.PIPE, text=True, errors="replace")
            log_output(self.proc, "ffmpeg:")
        except Exception:
            unmount_stick(self.root)
            raise
        self.started = time.monotonic()
        self.seen_since = self.lost_since = None
        self.state = "recording"
        log("recording", self.file.name)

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
        try:
            if self.file.exists() and self.file.stat().st_size == 0:
                self.file.unlink()
            elif self.file.exists() and convert:
                self.to_mp4()
        except OSError as e:
            ok = False
            log("could not finish file:", e)
        unmount_stick(self.root)
        self.state = "ready"
        log("saved, USB stick can be removed")
        return ok

    def to_mp4(self):
        size = self.file.stat().st_size
        if shutil.disk_usage(self.file.parent).free < size * 1.05:
            log("not enough space to make an MP4, keeping the MKV")
            return
        tmp = self.file.with_suffix(".part")
        r = subprocess.run(["ffmpeg", "-loglevel", "error", "-nostdin", "-y",
                            "-i", str(self.file), "-c", "copy", "-f", "mp4", str(tmp)])
        if r.returncode == 0:
            tmp.rename(self.file.with_suffix(".mp4"))
            self.file.unlink()
        else:
            tmp.unlink(missing_ok=True)
            log("MP4 conversion failed, keeping the MKV")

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
                        full = shutil.disk_usage(self.root).free < MIN_FREE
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
    s = find_stick()
    if s:
        free = ""
        where = rec.root if rec.state == "recording" else s[1]
        if where:
            try:
                free = f", {shutil.disk_usage(where).free / 1e9:.1f} GB free"
            except OSError:
                pass
        add("USB stick", s[0] + free, True)
    else:
        add("USB stick", "not found. Use one formatted as exFAT", False)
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
    try:
        add("Version", (PAGE.parent / "version").read_text().strip())
    except OSError:
        pass
    return {"items": items, "log": list(LOG)[-40:]}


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

    def do_GET(self):
        path, _, query = self.path.partition("?")
        rec = self.rec
        try:
            if path == "/":
                self.reply(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            elif path in ("/manifest.json", "/icon-180.png", "/icon-512.png"):
                kind = "application/manifest+json" if path.endswith("json") else "image/png"
                self.reply(200, (PAGE.parent / path[1:]).read_bytes(), kind)
            elif path == "/api/status":
                self.reply(200, rec.status())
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
            elif path == "/api/diagnostics":
                self.reply(200, diagnostics(rec))
            elif path == "/api/settings":
                self.reply(200, {**{k: rec.cfg[k] for k in ("standard", "input", "aspect",
                                                         "auto_record")},
                                 "inputs": list_inputs()})
            elif path == "/preview.jpg":
                rec.preview.wanted = time.monotonic()
                try:
                    fresh = time.time() - PREVIEW.stat().st_mtime < 3
                    data = PREVIEW.read_bytes() if fresh else b""
                except OSError:
                    data = b""
                self.reply(200 if data else 404, data, "image/jpeg")
            elif path == "/api/files":
                folder = rec.library.open()
                try:
                    files = [{"name": f.name, "size": f.stat().st_size}
                             for f in sorted(folder.glob("CAM_*.m*"), reverse=True)]
                    free = shutil.disk_usage(folder.parent).free
                finally:
                    rec.library.release()
                self.reply(200, {"files": files, "free": free})
            elif m := re.fullmatch(r"/files/(CAM_\d+\.(mp4|mkv))", path):
                self.send_video(m[1], m[2], query == "download")
            else:
                self.reply(404, {"error": "Not found"})
        except (ConnectionError, TimeoutError):
            self.close_connection = True
        except (RuntimeError, OSError, subprocess.SubprocessError) as e:
            self.reply(409, {"error": str(e)})

    def send_video(self, name, ext, download):
        folder = self.rec.library.open()
        try:
            try:
                f = open(folder / name, "rb")
            except FileNotFoundError:
                return self.reply(404, {"error": "Not found"})
            with f:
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
                self.send_header("Content-Type",
                                 "video/mp4" if ext == "mp4" else "video/x-matroska")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(last - first + 1))
                if code == 206:
                    self.send_header("Content-Range", f"bytes {first}-{last}/{size}")
                if download:
                    self.send_header("Content-Disposition", f'attachment; filename="{name}"')
                self.end_headers()
                f.seek(first)
                left = last - first + 1
                while left:
                    if self.rec.state not in ("ready", "error"):
                        self.close_connection = True   # recording goes first
                        return
                    data = f.read(min(262144, left))
                    if not data:
                        self.close_connection = True
                        return
                    self.wfile.write(data)
                    left -= len(data)
        finally:
            self.rec.library.release()

    def do_POST(self):
        rec = self.rec
        length = int(self.headers.get("Content-Length") or 0)
        # This header stops other websites from pressing the buttons
        if self.headers.get("X-Camcorder") != "1" or length > 4096:
            self.close_connection = True
            return self.reply(403, {"error": "Not allowed"})
        body = self.rfile.read(length)
        try:
            if self.path in ("/api/start", "/api/stop"):
                rec.send(self.path[5:])
                return self.reply(202, {})
            if self.path == "/api/wifi-test":
                action = json.loads(body or b"{}").get("action")
                if action == "start":
                    WIFI_TEST.start()
                    return self.reply(202, {"minutes": WifiTest.MINUTES})
                if action == "stop":
                    WIFI_TEST.stop()
                    return self.reply(202, {})
                return self.reply(400, {"error": "Unknown action"})
            if self.path not in ("/api/settings", "/api/shutdown"):
                return self.reply(404, {"error": "Not found"})
            if rec.state not in ("ready", "error"):
                return self.reply(409, {"error": "Stop the recording first"})
            if self.path == "/api/shutdown":
                self.reply(202, {})
                subprocess.Popen(["systemctl", "poweroff"])
                return
            new = json.loads(body)
            ok = {"standard": r"PAL|NTSC", "aspect": r"4:3|16:9", "input": r"\d",
                  "auto_record": r"on|off"}
            if not isinstance(new, dict) or not all(
                    k in ok and re.fullmatch(ok[k], str(v)) for k, v in new.items()):
                return self.reply(400, {"error": "Invalid setting"})
            save_conf(rec.cfg, {k: str(v) for k, v in new.items()})
            if "auto_record" in new:
                rec.auto_blocked = False
                log("automatic recording", new["auto_record"])
            else:
                rec.preview.stop()
            self.reply(200, {})
        except ValueError:
            self.reply(400, {"error": "Invalid setting"})
        except RuntimeError as e:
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
            for part in (rec.preview, rec.library):
                try:
                    part.tick()
                except Exception as e:
                    log("warning:", e)
            time.sleep(0.5)
    threading.Thread(target=housekeeping, daemon=True).start()
    return server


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
    try:
        start_web(rec, cfg.getint("web_port"))
    except OSError as e:
        log("phone control is off:", e)   # the button still works
    log("ready")
    rec.loop()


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


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "check"
    if cmd == "run":
        run()
    elif cmd == "check":
        check()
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
        sys.exit("usage: camcorder [run|check|toggle|hotspot [auto|always|off|try]]")
