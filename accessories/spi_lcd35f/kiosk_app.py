#!/usr/bin/env python3
"""Lightweight GTK3 + WebKit2 frameless 480x320 touch kiosk for Babycare SPI LCD.

Renders ``http://127.0.0.1:8088/kiosk`` pixel-perfect on the Waveshare 3.5"
ST7796S + GT911 capacitive touchscreen mirrored by ``rdk-lcd35f``.
"""
import argparse
import signal
import sys

import gi

gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
gi.require_version('WebKit2', '4.0')

from gi.repository import Gdk, GLib, Gtk, WebKit2  # noqa: E402


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--url', default='http://127.0.0.1:8088/kiosk')
    p.add_argument('--width', type=int, default=480)
    p.add_argument('--height', type=int, default=320)
    p.add_argument('--windowed', action='store_true', help='Do not fullscreen (debug mode)')
    args = p.parse_args()

    win = Gtk.Window(title='Babycare 触控看板')
    win.set_default_size(args.width, args.height)
    win.set_decorated(False)

    # Dark background so startup never flashes bright white in a dark nursery
    css = Gtk.CssProvider()
    css.load_from_data(b'window { background-color: #0d131a; }')
    Gtk.StyleContext.add_provider_for_screen(
        Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )

    view = WebKit2.WebView()
    settings = view.get_settings()
    settings.set_enable_javascript(True)
    settings.set_enable_developer_extras(False)
    settings.set_enable_smooth_scrolling(True)

    # Allow page JS (window.close() button) to cleanly exit kiosk back to desktop
    view.connect('close', lambda _v: Gtk.main_quit())

    # Retry load automatically if 8088 portal is still starting up after boot
    def _on_load_failed(_v, _ev, failing_uri, _err):
        GLib.timeout_add_seconds(3, lambda: (view.load_uri(args.url), False)[1])
        return True

    view.connect('load-failed', _on_load_failed)
    win.connect('destroy', Gtk.main_quit)

    # ESC or Ctrl+Q exits cleanly back to XFCE desktop
    def _on_key(_w, ev):
        if ev.keyval == Gdk.KEY_Escape or (
            ev.keyval in (Gdk.KEY_q, Gdk.KEY_Q) and (ev.state & Gdk.ModifierType.CONTROL_MASK)
        ):
            Gtk.main_quit()
            return True
        return False

    win.connect('key-press-event', _on_key)
    win.add(view)
    win.show_all()
    if not args.windowed:
        win.fullscreen()

    view.load_uri(args.url)
    signal.signal(signal.SIGINT, lambda *_: GLib.idle_add(Gtk.main_quit))
    signal.signal(signal.SIGTERM, lambda *_: GLib.idle_add(Gtk.main_quit))
    Gtk.main()
    return 0


if __name__ == '__main__':
    sys.exit(main())
