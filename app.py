#!/usr/bin/env python3
"""Native GTK4 + WebKitGTK 6.0 desktop window for Mission Control."""

import asyncio
import os
import platform
import sys
import threading

# Prevent blank WebKitGTK frames on ARM Mali/Adreno/Panfrost GPUs unless explicitly overridden.
if platform.machine().lower().startswith(("arm", "aarch")):
    os.environ.setdefault("WEBKIT_DISABLE_DMABUF_RENDERER", "1")


def _resolve_initial_dir(argv=None) -> str:
    args = sys.argv if argv is None else argv
    target = args[1] if len(args) > 1 else os.getcwd()
    expanded = os.path.abspath(os.path.expanduser(target))
    if not os.path.isdir(expanded):
        sys.stderr.write(f"Not a directory: {target}\n")
        sys.exit(1)
    return expanded


# Validate the project directory before GTK/WebKit imports so a bad path
# fails even on machines where the desktop libraries are missing.
if __name__ == "__main__":
    _INITIAL_DIR = _resolve_initial_dir()
else:
    _INITIAL_DIR = None

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("WebKit", "6.0")
from gi.repository import Gdk, Gio, GLib, Gtk, WebKit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from server import start_server


class MissionControlApp(Gtk.Application):
    def __init__(self, initial_dir: str):
        super().__init__(
            application_id="dev.zayn.MissionControl",
            flags=Gio.ApplicationFlags.NON_UNIQUE,
        )
        self.initial_dir = os.path.abspath(os.path.expanduser(initial_dir))
        self.mc = None
        self.runner = None
        self.loop = None
        self.port = 0
        self.ready_evt = threading.Event()
        self.stopped_evt = threading.Event()
        self.stopping = False
        self.server_err = None

    def _run_server_thread(self):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        try:
            self.mc, self.runner, self.port = self.loop.run_until_complete(
                start_server(self.initial_dir, 0)
            )
            self.ready_evt.set()
            self.loop.run_forever()
        except Exception as e:
            self.server_err = e
            self.ready_evt.set()
        finally:
            try:
                if not self.stopping:
                    if self.mc:
                        self.mc.close_all()
                    if self.runner:
                        self.loop.run_until_complete(self.runner.cleanup())
            except Exception:
                pass
            self.stopped_evt.set()
            self.loop.close()

    def _stop_server(self):
        if not self.loop or not self.loop.is_running() or self.stopping:
            return
        self.stopping = True

        async def shutdown():
            try:
                # Close terminal websockets first so runner.cleanup() doesn't wait
                # on live PTY connections while the window is going away.
                if self.mc:
                    for session in list(self.mc.sessions.values()):
                        for pty in session.ptys.values():
                            for ws in list(pty.clients):
                                try:
                                    await ws.close()
                                except Exception:
                                    pass
                    self.mc.close_all()
                if self.runner:
                    await self.runner.cleanup()
            finally:
                self.loop.stop()

        asyncio.run_coroutine_threadsafe(shutdown(), self.loop)
        self.stopped_evt.wait(timeout=5)

    def do_activate(self):
        t = threading.Thread(target=self._run_server_thread, daemon=True)
        t.start()
        self.ready_evt.wait(timeout=10)
        if self.server_err or not self.port:
            sys.stderr.write(f"Mission Control backend failed: {self.server_err}\n")
            self.quit()
            return

        GLib.set_prgname("dev.zayn.MissionControl")
        GLib.set_application_name("Mission Control")
        Gtk.Window.set_default_icon_name("dev.zayn.MissionControl")

        # Force crisp dark GTK4 chrome matching #0b0d13 and slim 26px titlebar
        settings = Gtk.Settings.get_default()
        if settings:
            if hasattr(Gtk, "InterfaceColorScheme") and settings.find_property("gtk-interface-color-scheme"):
                settings.set_property("gtk-interface-color-scheme", Gtk.InterfaceColorScheme.DARK)
            else:
                settings.set_property("gtk-application-prefer-dark-theme", True)

        css = Gtk.CssProvider()
        css.load_from_string("""
            window {
                background-color: #0b0d13;
                color: #dce3f0;
            }
            headerbar.mc-header,
            headerbar.mc-header:backdrop {
                min-height: 26px;
                padding: 0 6px;
                margin: 0;
                background-color: #0b0d13;
                background-image: none;
                border-bottom: 1px solid #191e2b;
                box-shadow: none;
            }
            headerbar.mc-header > windowhandle > box {
                min-height: 26px;
                padding-top: 0;
                padding-bottom: 0;
                margin: 0;
            }
            headerbar.mc-header windowcontrols {
                padding: 0 4px;
                margin: 0;
            }
            headerbar.mc-header windowcontrols > button {
                min-height: 16px;
                min-width: 16px;
                padding: 0;
                margin: 0 1px;
            }
            .mc-title-text {
                font-size: 11px;
                font-weight: 600;
                letter-spacing: 0.04em;
                color: #9aa5be;
                margin: 0;
                padding: 0;
            }
        """)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_USER + 1
        )

        win = Gtk.ApplicationWindow(application=self)
        win.set_title("Mission Control")
        win.set_icon_name("dev.zayn.MissionControl")
        win.set_default_size(1440, 860)

        hb = Gtk.HeaderBar()
        hb.add_css_class("mc-header")
        hb.set_show_title_buttons(True)

        title_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        icon_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "mission-control.svg")
        if os.path.isfile(icon_path):
            logo_img = Gtk.Image.new_from_file(icon_path)
            logo_img.set_pixel_size(15)
            title_box.append(logo_img)
        title_lbl = Gtk.Label(label="Mission Control")
        title_lbl.add_css_class("mc-title-text")
        title_box.append(title_lbl)
        hb.set_title_widget(title_box)
        win.set_titlebar(hb)

        # Tune WebKitGTK 6.0 for a lean single-page cockpit footprint
        # Note: set_strict_threshold MUST precede set_conservative_threshold!
        web_mps = WebKit.MemoryPressureSettings()
        web_mps.set_memory_limit(140)
        web_mps.set_strict_threshold(0.80)
        web_mps.set_conservative_threshold(0.55)
        web_mps.set_kill_threshold(0.0)  # Never kill WebProcess; only trigger GC/cache trim
        web_mps.set_poll_interval(10.0)

        net_mps = WebKit.MemoryPressureSettings()
        net_mps.set_memory_limit(40)
        net_mps.set_strict_threshold(0.85)
        net_mps.set_conservative_threshold(0.60)
        net_mps.set_kill_threshold(0.0)
        WebKit.NetworkSession.set_memory_pressure_settings(net_mps)

        web_ctx = WebKit.WebContext(memory_pressure_settings=web_mps)
        web_ctx.set_cache_model(WebKit.CacheModel.DOCUMENT_VIEWER)

        webview = WebKit.WebView(web_context=web_ctx)
        rgba = Gdk.RGBA()
        rgba.parse("#07080b")
        webview.set_background_color(rgba)

        ws = webview.get_settings()
        ws.set_enable_javascript(True)
        ws.set_javascript_can_access_clipboard(True)
        ws.set_enable_developer_extras(False)
        ws.set_enable_page_cache(False)
        ws.set_enable_webgl(False)
        ws.set_enable_webrtc(False)
        ws.set_enable_media(False)
        ws.set_enable_media_stream(False)
        ws.set_enable_mediasource(False)
        ws.set_enable_encrypted_media(False)
        ws.set_enable_dns_prefetching(False)
        ws.set_enable_html5_database(False)
        ws.set_enable_offline_web_application_cache(False)
        ws.set_enable_site_specific_quirks(False)
        ws.set_enable_2d_canvas_acceleration(False)
        if os.environ.get("MC_LOW_RAM") == "1":
            ws.set_hardware_acceleration_policy(WebKit.HardwareAccelerationPolicy.NEVER)

        webview.load_uri(f"http://127.0.0.1:{self.port}/?token={self.mc.auth_token}")
        win.set_child(webview)
        win.connect("close-request", lambda *_: (self._stop_server(), False)[1])
        win.present()


def main():
    target = _INITIAL_DIR or _resolve_initial_dir()
    GLib.set_prgname("dev.zayn.MissionControl")
    GLib.set_application_name("Mission Control")
    app = MissionControlApp(target)
    app.run([])


if __name__ == "__main__":
    main()
