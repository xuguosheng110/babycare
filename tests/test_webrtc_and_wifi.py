"""Unit tests for WebRTC/fMP4 proxy, offline Wi-Fi AP fallback, and babycare doctor."""
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
import json
import os
import tempfile
import threading
import unittest
import urllib.request

from babycare import doctor, wifi_manager
from babycare.portal_v2 import PortalApp, make_handler


class _FakeGo2RtcHandler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path.startswith('/api/stream.mp4'):
            body = b'\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isomFAKEFMP4'
            self.send_response(200)
            self.send_header('Content-Type', 'video/mp4; codecs="avc1.640029"')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        if self.path.startswith('/api/webrtc'):
            ln = int(self.headers.get('Content-Length') or 0)
            _ = self.rfile.read(ln)
            ans = b'v=0\r\no=- 1 1 IN IP4 127.0.0.1\r\ns=go2rtc\r\n'
            self.send_response(200)
            self.send_header('Content-Type', 'application/sdp')
            self.send_header('Content-Length', str(len(ans)))
            self.end_headers()
            self.wfile.write(ans)
        else:
            self.send_response(404)
            self.end_headers()


class WebRtcAndWifiTests(unittest.TestCase):
    def test_portal_proxies_webrtc_and_fmp4_and_serves_wifi_page(self):
        upstream = HTTPServer(('127.0.0.1', 0), _FakeGo2RtcHandler)
        uport = upstream.server_address[1]
        ut = threading.Thread(target=upstream.serve_forever, daemon=True)
        ut.start()
        try:
            with tempfile.TemporaryDirectory() as d:
                app = PortalApp(
                    os.path.join(d, 'data'),
                    run_dir=os.path.join(d, 'run'),
                    etc_dir=os.path.join(d, 'etc'),
                    go2rtc_url=f'http://127.0.0.1:{uport}/api/frame.jpeg?src=ipc_sub',
                )
                srv = ThreadingHTTPServer(('127.0.0.1', 0), make_handler(app))
                port = srv.server_address[1]
                t = threading.Thread(target=srv.serve_forever, daemon=True)
                t.start()
                try:
                    # 1. WebRTC SDP signaling proxy
                    req = urllib.request.Request(
                        f'http://127.0.0.1:{port}/api/webrtc?src=ipc_sub',
                        data=b'v=0\r\ns=offer\r\n',
                        headers={'Content-Type': 'application/sdp'},
                        method='POST',
                    )
                    with urllib.request.urlopen(req, timeout=5) as r:
                        self.assertEqual(r.status, 200)
                        sdp = r.read().decode('utf-8')
                        self.assertIn('s=go2rtc', sdp)

                    # 2. Zero-transcode fMP4 passthrough proxy
                    with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/stream/mp4?src=ipc_sub', timeout=5) as r:
                        self.assertEqual(r.status, 200)
                        self.assertIn('video/mp4', r.headers.get('Content-Type', ''))
                        self.assertIn(b'ftypmp42', r.read())

                    # 3. Offline Wi-Fi provisioning HTML & status API
                    with urllib.request.urlopen(f'http://127.0.0.1:{port}/wifi', timeout=5) as r:
                        self.assertEqual(r.status, 200)
                        self.assertIn('Babycare 离线配网', r.read().decode('utf-8'))
                    with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/wifi/status', timeout=5) as r:
                        st = json.loads(r.read())
                        self.assertIn('ap_ssid', st)
                finally:
                    app.live_hub.close()
                    srv.shutdown()
                    srv.server_close()
        finally:
            upstream.shutdown()
            upstream.server_close()

    def test_wifi_connect_failure_auto_rolls_back_to_ap_and_watchdog_triggers(self):
        state = {'ap': False, 'online': False, 'ip': ''}

        def fake_runner(cmd, timeout=15.0):
            if cmd[:4] == ['nmcli', '-t', '-f', 'DEVICE,TYPE,STATE,CONNECTION']:
                if state['ap']:
                    return 0, 'wlan0:wifi:connected:babycare-ap\n', ''
                if state['online']:
                    return 0, 'wlan0:wifi:connected:HomeWiFi\n', ''
                return 0, 'wlan0:wifi:disconnected:\n', ''
            if cmd[:4] == ['nmcli', '-t', '-f', 'IP4.ADDRESS']:
                ip = '10.42.0.1/24' if state['ap'] else (state['ip'] + '/24' if state['ip'] else '')
                return 0, f'IP4.ADDRESS[1]:{ip}\n' if ip else '', ''
            if cmd[:4] == ['nmcli', '-t', '-f', 'ACTIVE,SSID']:
                return 0, 'yes:HomeWiFi\n' if state['online'] else '', ''
            if cmd[:4] == ['nmcli', '-t', '-f', 'SSID,SIGNAL,SECURITY,IN-USE']:
                return 0, 'HomeWiFi:92:WPA2:*\nMaternity_5G:75:WPA2: \nHomeWiFi:60:WPA2: \n', ''
            if cmd[:3] == ['nmcli', 'con', 'add']:
                return 0, 'added', ''
            if cmd[:4] == ['nmcli', '--wait', '15', 'con'] and 'up' in cmd:
                state['ap'] = True
                return 0, 'up', ''
            if cmd[:3] == ['nmcli', 'con', 'down']:
                state['ap'] = False
                return 0, 'down', ''
            if 'connect' in cmd and 'BadWiFi' in cmd:
                return 4, '', 'Secrets were required, but not provided'
            if 'connect' in cmd and 'HomeWiFi' in cmd:
                state['online'] = True
                state['ip'] = '192.168.1.100'
                return 0, 'connected', ''
            return 0, '', ''

        cfg = {'enabled': True, 'iface': 'wlan0', 'ap_conn_name': 'babycare-ap',
               'ap_ssid': 'Babycare-Setup-TEST', 'ap_password': 'babycare88',
               'ap_ip': '10.42.0.1', 'offline_trigger_s': 90.0, 'portal_port': 8088}

        # 1. Scan deduplicates HomeWiFi keeping highest signal (92)
        sc = wifi_manager.scan_wifi(cfg=cfg, runner=fake_runner)
        self.assertTrue(sc['ok'])
        self.assertEqual([n['ssid'] for n in sc['networks']], ['HomeWiFi', 'Maternity_5G'])
        self.assertEqual(sc['networks'][0]['signal'], 92)

        # 2. Watchdog respects 90s grace period then automatically raises AP
        with tempfile.TemporaryDirectory() as d:
            wd = wifi_manager.OfflineAPWatchdog(cfg=cfg, runner=fake_runner, status_path=os.path.join(d, 'w.json'))
            self.assertEqual(wd.tick(now=100.0)['action'], 'offline_grace')
            self.assertEqual(wd.tick(now=150.0)['action'], 'offline_grace')
            r_ap = wd.tick(now=195.0)
            self.assertEqual(r_ap['action'], 'started_ap')
            self.assertTrue(r_ap['status']['ap_active'])

        # 3. Wrong Wi-Fi password automatically rolls back to AP mode
        fail_res = wifi_manager.connect_wifi('BadWiFi', 'wrongpass', cfg=cfg, fallback_ap=True, runner=fake_runner)
        self.assertFalse(fail_res['ok'])
        self.assertTrue(fail_res['rolled_back_to_ap'])
        self.assertTrue(state['ap'])

        # 4. Valid Wi-Fi connects cleanly and exits AP mode
        ok_res = wifi_manager.connect_wifi('HomeWiFi', 'goodpass', cfg=cfg, fallback_ap=True, runner=fake_runner)
        self.assertTrue(ok_res['ok'])
        self.assertEqual(ok_res['status']['ip'], '192.168.1.100')
        self.assertFalse(state['ap'])

    def test_wifi_waits_for_delayed_dhcpv4_and_detects_pure_wpa3_without_sae(self):
        # Reproduces the real OpenWrt IPv6-first race: nmcli connect returns rc=0
        # before DHCPv4 finishes, then IPv4 appears on poll #3 -> must NOT roll back!
        st = {'ap': True, 'connected': False, 'ip_polls': 0}

        def dual_stack_runner(cmd, timeout=15.0):
            if cmd[:4] == ['nmcli', '-t', '-f', 'SSID,SIGNAL,SECURITY,IN-USE']:
                return 0, (
                    'OpenWrt:100:WPA2 WPA3: \n'
                    'OpenWrt:100:WPA3: \n'
                    'PureWPA3Net:90:WPA3: \n'
                ), ''
            if cmd[:4] == ['wpa_cli', '-i', 'wlan0', 'get_capability']:
                return 0, 'NONE IEEE8021X WPA-EAP WPA-PSK FT-PSK\n', ''
            if cmd[:3] == ['nmcli', 'con', 'down']:
                st['ap'] = False
                return 0, 'down', ''
            if cmd[:4] == ['nmcli', '--wait', '15', 'con'] and 'up' in cmd:
                st['ap'] = True
                return 0, 'up', ''
            if 'connect' in cmd and 'OpenWrt' in cmd:
                st['connected'] = True
                st['ip_polls'] = 0
                return 0, 'Device successfully activated', ''
            if cmd[:4] == ['nmcli', '-t', '-f', 'DEVICE,TYPE,STATE,CONNECTION']:
                if st['ap']:
                    return 0, 'wlan0:wifi:connected:babycare-ap\n', ''
                if st['connected']:
                    return 0, 'wlan0:wifi:connected:OpenWrt\n', ''
                return 0, 'wlan0:wifi:disconnected:\n', ''
            if cmd[:4] == ['nmcli', '-t', '-f', 'IP4.ADDRESS']:
                if st['ap']:
                    return 0, 'IP4.ADDRESS[1]:10.42.0.1/24\n', ''
                if st['connected']:
                    st['ip_polls'] += 1
                    # Empty on first 2 checks (IPv6 ready, DHCPv4 still in flight), ready on poll #3!
                    if st['ip_polls'] >= 3:
                        return 0, 'IP4.ADDRESS[1]:192.168.2.232/24\n', ''
                return 0, '', ''
            if cmd[:4] == ['nmcli', '-t', '-f', 'ACTIVE,SSID']:
                return 0, 'yes:OpenWrt\n' if st['connected'] else '', ''
            return 0, '', ''

        cfg = {'enabled': True, 'iface': 'wlan0', 'ap_conn_name': 'babycare-ap',
               'ap_ssid': 'Babycare-Setup-TEST', 'ap_password': 'babycare88',
               'ap_ip': '10.42.0.1', 'offline_trigger_s': 90.0, 'portal_port': 8088}

        # 1. Scan marks OpenWrt as WPA2-compatible (wpa3_only=False) and PureWPA3Net as wpa3_only=True
        sc = wifi_manager.scan_wifi(cfg=cfg, runner=dual_stack_runner)
        by_s = {n['ssid']: n for n in sc['networks']}
        self.assertFalse(by_s['OpenWrt']['wpa3_only'])
        self.assertTrue(by_s['PureWPA3Net']['wpa3_only'])

        # 2. Connecting to OpenWrt waits for delayed DHCPv4 and SUCCEEDS without rolling back to AP!
        res = wifi_manager.connect_wifi('OpenWrt', 'testpass1234', cfg=cfg, fallback_ap=True, runner=dual_stack_runner)
        self.assertTrue(res['ok'])
        self.assertEqual(res['status']['ip'], '192.168.2.232')
        self.assertFalse(st['ap'])

        # 3. Connecting to a pure-WPA3-only SSID on a non-SAE driver gives clear Chinese guidance
        st['connected'] = False
        res3 = wifi_manager.connect_wifi('PureWPA3Net', 'secret123', cfg=cfg, fallback_ap=True, runner=dual_stack_runner)
        self.assertFalse(res3['ok'])
        self.assertTrue(res3.get('wpa3_unsupported'))
        self.assertIn('纯 WPA3', res3['error'])
        self.assertTrue(res3['rolled_back_to_ap'])

        # 4. Watchdog skips tick while another Wi-Fi operation holds _WIFI_OP_BUSY
        wifi_manager._WIFI_OP_BUSY.set()
        try:
            wd = wifi_manager.OfflineAPWatchdog(cfg=cfg, runner=dual_stack_runner)
            self.assertEqual(wd.tick(now=100.0)['action'], 'busy_skip')
        finally:
            wifi_manager._WIFI_OP_BUSY.clear()

    def test_doctor_runs_cleanly_on_any_host(self):
        with tempfile.TemporaryDirectory() as d:
            rep = doctor.run_doctor(data_root=d, etc_dir=d, run_dir=d, go2rtc_api='http://127.0.0.1:1/none')
            self.assertIn('checks', rep)
            self.assertIn('urls', rep)
            self.assertIn('offline_ap', rep)
            txt = doctor.format_report(rep)
            self.assertIn('Babycare Edge Doctor', txt)
            self.assertIn('babycare88', txt)
            self.assertIn('http://10.42.0.1:8088/wifi', txt)
            guide = wifi_manager.format_wifi_guide(
                cfg={'enabled': True, 'iface': 'wlan0', 'ap_conn_name': 'babycare-ap',
                     'ap_ssid': 'Babycare-Setup-DEMO', 'ap_password': 'babycare88',
                     'ap_ip': '10.42.0.1', 'offline_trigger_s': 90.0, 'portal_port': 8088},
                st={'ap_active': False, 'online': True, 'mode': 'wifi', 'ssid': 'Home',
                    'ip': '192.168.1.10', 'ap_ssid': 'Babycare-Setup-DEMO',
                    'ap_password': 'babycare88', 'ap_ip': '10.42.0.1'},
            )
            self.assertIn('Babycare-Setup-DEMO', guide)
            self.assertIn('babycare88', guide)
            self.assertIn('http://10.42.0.1:8088/wifi', guide)
            self.assertIn('90 秒', guide)

    def test_wifi_unix_rpc_roundtrip(self):
        import socket as _sock
        if not hasattr(_sock, 'AF_UNIX'):
            self.skipTest('AF_UNIX unavailable')
        with tempfile.TemporaryDirectory() as d:
            sp = os.path.join(d, 'wifi.sock')
            cfg = {'enabled': True, 'iface': 'wlan0', 'ap_conn_name': 'babycare-ap',
                   'ap_ssid': 'Babycare-Setup-RPC', 'ap_password': 'babycare88',
                   'ap_ip': '10.42.0.1', 'offline_trigger_s': 90.0, 'portal_port': 8088}
            fake = lambda cmd, timeout=15.0: (0, 'HomeNet:88:WPA2:*\n', '') if 'list' in cmd else (0, '', '')
            srv = wifi_manager.start_rpc_server(cfg=cfg, sock_path=sp, runner=fake)
            try:
                res = wifi_manager.rpc_call({'cmd': 'scan'}, sock_path=sp, timeout=5.0)
                self.assertTrue(res['ok'])
                self.assertEqual(res['networks'][0]['ssid'], 'HomeNet')
            finally:
                srv.close()


if __name__ == '__main__':
    unittest.main()
