#!/usr/bin/env python3
"""Babycare 480x320 SPI LCD Touch Kiosk launcher.

Defaults to the ultra-fast zero-browser Native GTK3+Cairo engine (`kiosk_native.py`,
~28 MB RAM, ~5-15 ms/frame, instant touch-down navigation, zero emoji tofu boxes).
Pass `--engine webkit` to fall back to the legacy WebKit2GTK web wrapper.
"""
import argparse
import os
import signal
import sys


def _run_webkit(args):
    import gi
    gi.require_version('Gtk', '3.0')
    gi.require_version('Gdk', '3.0')
    gi.require_version('WebKit2', '4.0')
    from gi.repository import Gdk, GLib, Gtk, WebKit2

    css = Gtk.CssProvider()
    css.load_from_data(b"""
        window.kiosk-main { background-color: #090e14; }
        window.kiosk-pill { background-color: transparent; }
        button.return-pill {
            background: #0d9488; color: #ffffff; font-weight: 800; font-size: 13px;
            border-radius: 14px; border: 2px solid #5eead4; padding: 3px 10px;
        }
        button.return-pill:active { background: #0f766e; }
    """)
    Gtk.StyleContext.add_provider_for_screen(
        Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )

    win = Gtk.Window(title='Babycare 触控看板')
    if not args.windowed:
        win.set_role('rdk-touch-direct')
    win.get_style_context().add_class('kiosk-main')
    win.set_default_size(args.width, args.height)
    win.set_decorated(False)

    pill_win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL, title='返回Babycare')
    pill_win.get_style_context().add_class('kiosk-pill')
    pill_win.set_decorated(False)
    pill_win.set_type_hint(Gdk.WindowTypeHint.UTILITY)
    pill_win.set_keep_above(True)
    pill_win.set_skip_taskbar_hint(True)
    pill_win.set_skip_pager_hint(True)
    pill_win.set_accept_focus(False)
    pill_win.stick()
    pill_win.set_default_size(116, 34)
    pill_btn = Gtk.Button(label='◀ 返回看板')
    pill_btn.get_style_context().add_class('return-pill')
    pill_win.add(pill_btn)

    def show_desktop():
        win.hide()
        scr = Gdk.Screen.get_default()
        sw = scr.get_width() if scr else args.width
        pill_win.move(max(4, sw - 122), 36)
        pill_win.show_all()

    def show_kiosk(_btn=None):
        pill_win.hide()
        win.show_all()
        if not args.windowed:
            win.fullscreen()
        win.present()

    pill_btn.connect('clicked', show_kiosk)

    view = WebKit2.WebView()
    settings = view.get_settings()
    settings.set_enable_javascript(True)
    settings.set_enable_developer_extras(False)
    settings.set_enable_smooth_scrolling(True)
    view.connect('close', lambda _v: show_desktop())
    view.connect(
        'load-failed',
        lambda _v, _ev, _uri, _err: (GLib.timeout_add_seconds(3, lambda: (view.load_uri(args.url), False)[1]), True)[1],
    )
    win.connect('destroy', Gtk.main_quit)

    def _on_key(_w, ev):
        if ev.keyval == Gdk.KEY_Escape:
            show_desktop()
            return True
        if ev.keyval in (Gdk.KEY_q, Gdk.KEY_Q) and (ev.state & Gdk.ModifierType.CONTROL_MASK):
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


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--url', default='http://127.0.0.1:8088/kiosk')
    p.add_argument('--width', type=int, default=480)
    p.add_argument('--height', type=int, default=320)
    p.add_argument('--windowed', action='store_true', help='Do not fullscreen (debug mode)')
    p.add_argument('--engine', choices=('native', 'webkit'), default=os.environ.get('BABYCARE_KIOSK_ENGINE', 'native'))
    p.add_argument('--bench', action='store_true', help='Run offscreen Cairo paint benchmark and exit')
    args = p.parse_args()

    if args.engine == 'webkit':
        return _run_webkit(args)

    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    from kiosk_native import NativeKioskApp, try_activate_existing
    if not args.bench and not args.windowed and try_activate_existing():
        return 0
    app = NativeKioskApp(url=args.url, width=args.width, height=args.height, windowed=args.windowed)
    if args.bench:
        import json
        print(json.dumps(app.run_benchmark(), ensure_ascii=False))
        return 0
    return app.run()


if __name__ == '__main__':
    sys.exit(main())
