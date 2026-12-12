"""Private D-Bus, headless parent compositor, nested Hyprland and optional audio graph."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "fixture.py"


def eventually(test, timeout=8):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = test()
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError(f"Timed out waiting for {test}")


def run(*args):
    return subprocess.check_output(args, text=True, timeout=10).strip()


def hypr(*args):
    return run("hyprctl", *args)


def query(name):
    return json.loads(hypr("-j", name))


def dispatch(expression):
    result = hypr("dispatch", expression)
    assert result == "ok", result


def events(title):
    log = Path(os.environ["XDG_RUNTIME_DIR"]) / f"{title}.jsonl"
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


class Session:
    def __init__(self, root, log):
        self.root = root
        self.log = log
        self.processes = []

    def start(self, *command, **env):
        process = subprocess.Popen(command, env={**os.environ, **env}, stdout=self.log,
                                   stderr=self.log, start_new_session=True)
        self.processes.append(process)
        return process

    def close(self):
        for process in reversed(self.processes):
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()

    def desktop(self):
        root = self.root
        self.start("dbus-daemon", "--session", "--nofork", f"--address=unix:path={root}/bus")
        eventually((root / "bus").is_socket)
        self.start("/usr/lib/at-spi-bus-launcher", "--launch-immediately")
        eventually((root / "at-spi/bus").is_socket)
        self.start("/usr/lib/at-spi2-registryd")
        config = root / "sway.conf"
        config.write_text("output * mode 1440x960\n")
        render_node = next(Path("/dev/dri").glob("renderD*"), None)
        if not render_node:
            raise RuntimeError("The nested desktop requires access to a DRM render node")
        self.start("sway", "-c", config, WLR_BACKENDS="headless", WLR_LIBINPUT_NO_DEVICES="1",
                   WLR_RENDERER="gles2", WLR_RENDER_DRM_DEVICE=str(render_node))
        eventually((root / "wayland-1").is_socket)
        lua = root / "hyprland.lua"
        lua.write_text("""
hl.config({misc={disable_hyprland_logo=true,disable_splash_rendering=true},
           animations={enabled=false}, xwayland={enabled=false}})
hl.monitor({output="",mode="preferred",position="auto",scale=1})
hl.monitor({output="TEST-1",mode="1920x1080@60",position="0x0",scale=2})
""")
        self.start("Hyprland", "-c", lua, LIBSEAT_BACKEND="noop", WAYLAND_DISPLAY="wayland-1")
        socket = root / "wayland-2"
        eventually(socket.is_socket)
        ipc, = eventually(lambda: list(root.glob("hypr/*/.socket.sock")))
        os.environ.update(WAYLAND_DISPLAY=socket.name, HYPRLAND_INSTANCE_SIGNATURE=ipc.parent.name)
        assert hypr("configerrors") in ("", "ok")
        assert hypr("output", "create", "headless", "TEST-1") == "ok"
        eventually(lambda: any(m["name"] == "TEST-1" for m in query("monitors")))
        seat = root / "seat"
        run("cc", HERE / "seat.c", "-o", seat, "-lwayland-client", "-lxkbcommon")
        self.start(seat, SELVEDGE_TEST_SOCKET=str(socket))
        eventually(lambda: "ready" in (root / "session.log").read_text(errors="replace").splitlines())
        apps = root / "applications"
        apps.mkdir(exist_ok=True)
        for name in ["Mail", "Notes"]:
            (apps / f"Test {name}.desktop").write_text(
                f"[Desktop Entry]\nName={name}\nType=Application\nExec=/usr/bin/true\n"
                f"StartupWMClass=chrome-{name}-Default\n")
        for entry, name, title in (("Test App", "Selvedge Launcher", "Launched"),
                                   ("Ordinary", "Ordinary launch", "Ordinary")):
            (apps / f"{entry}.desktop").write_text(f"""[Desktop Entry]
Name={name}
Type=Application
Exec="{sys.executable}" "{FIXTURE}" {title}
StartupWMClass=org.selvedge.{title}
""")

    def fixture(self, title, **env):
        process = self.start(sys.executable, FIXTURE, title, **env)
        eventually(lambda: any(w["pid"] == process.pid for w in query("clients")))
        return process.pid

    def lock(self):
        protocol = Path("/usr/share/wayland-protocols/staging/ext-session-lock/ext-session-lock-v1.xml")
        run("wayland-scanner", "client-header", protocol, self.root / "lock-protocol.h")
        generated = self.root / "lock-protocol.c"
        run("wayland-scanner", "private-code", protocol, generated)
        lock = self.root / "lock"
        run("cc", HERE / "lock.c", "-I", self.root, generated, "-o", lock, "-lwayland-client")
        self.start(lock, SELVEDGE_TEST_SOCKET=str(self.root / "wayland-2"))
        eventually(lambda: query("locked")["locked"])

    def audio(self):
        self.start("pipewire")
        eventually((self.root / "pipewire-0").is_socket)
        # Load linking policy alone. No host sinks, sources or hardware discovery.
        self.start("wireplumber", "-p", "policy")
        run("pw-cli", "create-node", "adapter",
            "{ factory.name=support.null-audio-sink node.name=fixture media.class=Audio/Sink "
            "object.linger=true audio.position=[ FL FR ] }")
        self.start("pipewire-pulse")
        eventually((self.root / "pulse/native").is_socket)


@contextmanager
def isolated():
    original = os.environ.copy()
    with tempfile.TemporaryDirectory(prefix="selvedge-", dir="/tmp") as tmp:
        root = Path(tmp)
        os.environ.clear()
        os.environ.update(PATH=original["PATH"], HOME=tmp, LANG="C.UTF-8", XDG_RUNTIME_DIR=tmp,
                          XDG_CONFIG_HOME=f"{tmp}/config", XDG_CACHE_HOME=f"{tmp}/cache", XDG_STATE_HOME=f"{tmp}/state",
                          XDG_DATA_HOME=tmp, XDG_DATA_DIRS="/usr/local/share:/usr/share",
                          DBUS_SESSION_BUS_ADDRESS=f"unix:path={tmp}/bus", XDG_SESSION_TYPE="wayland",
                          XDG_CURRENT_DESKTOP="Hyprland", GDK_BACKEND="wayland", GTK_THEME="Adwaita",
                          GTK_A11Y="atspi", XKB_DEFAULT_LAYOUT="us", OMARCHY_OCR_LANGS="eng")
        with (root / "session.log").open("w") as log:
            session = Session(root, log)
            try:
                session.desktop()
                yield session
            except Exception:
                print((root / "session.log").read_text(errors="replace")[-1500:], file=sys.stderr)
                raise
            finally:
                session.close()
                os.environ.clear()
                os.environ.update(original)
