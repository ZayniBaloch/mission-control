#!/usr/bin/env python3
"""Native GTK4 + WebKitGTK 6.0 desktop window for Mission Control."""

import asyncio
import os
import sys
import threading

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("WebKit", "6.0")
from gi.repository import Gdk, Gio, Gtk, WebKit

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
                if self.mc:
                    self.mc.close_all()
                if self.runner:
                    self.loop.run_until_complete(self.runner.cleanup())
            except Exception:
                pass
            self.loop.close()

    def _stop_server(self):
        if self.loop and self.loop.is_running():
            if self.mc:
                self.loop.call_soon_threadsafe(self.mc.close_all)
            self.loop.call_soon_threadsafe(self.loop.stop)

    def do_activate(self):
        t = threading.Thread(target=self._run_server_thread, daemon=True)
        t.start()
        self.ready_evt.wait(timeout=10)
        if self.server_err or not self.port:
            sys.stderr.write(f"Mission Control backend failed: {self.server_err}\n")
            self.quit()
            return

        # Force crisp dark GTK4 chrome matching #0c0e13
        settings = Gtk.Settings.get_default()
        if settings:
            if hasattr(Gtk, "InterfaceColorScheme") and settings.find_property("gtk-interface-color-scheme"):
                settings.set_property("gtk-interface-color-scheme", Gtk.InterfaceColorScheme.DARK)
            else:
                settings.set_property("gtk-application-prefer-dark-theme", True)

        css = Gtk.CssProvider()
        css.load_from_string("""
            window, headerbar {
                background-color: #0c0e13;
                color: #dce3f0;
            }
            headerbar {
                min-height: 30px;
                border-bottom: 1px solid #1d2230;
                box-shadow: none;
            }
        """)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

        win = Gtk.ApplicationWindow(application=self)
        win.set_title(f"Mission Control — {os.path.basename(self.initial_dir)}")
        win.set_default_size(1440, 860)

        hb = Gtk.HeaderBar()
        hb.set_show_title_buttons(True)
        title_lbl = Gtk.Label(label=f"✦ Mission Control  ·  {os.path.basename(self.initial_dir)}")
        hb.set_title_widget(title_lbl)
        win.set_titlebar(hb)

        webview = WebKit.WebView()
        rgba = Gdk.RGBA()
        rgba.parse("#07080b")
        webview.set_background_color(rgba)

        ws = webview.get_settings()
        ws.set_enable_javascript(True)
        ws.set_javascript_can_access_clipboard(True)
        ws.set_enable_developer_extras(False)

        webview.load_uri(f"http://127.0.0.1:{self.port}/")
        win.set_child(webview)
        win.connect("close-request", lambda *_: (self._stop_server(), False)[1])
        win.present()


def main():
    target = sys.argv[1] if len(sys.argv) > 1 else os.getcwd()
    if not os.path.isdir(os.path.expanduser(target)):
        target = os.path.expanduser("~")
    app = MissionControlApp(target)
    app.run([])


if __name__ == "__main__":
    main()
