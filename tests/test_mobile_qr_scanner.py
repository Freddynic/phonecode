from __future__ import annotations

import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
WEB = PROJECT_ROOT / "codphone" / "web"


class MobileQrScannerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mobile = (WEB / "mobile.html").read_text(encoding="utf-8")
        cls.pair = (WEB / "pair.html").read_text(encoding="utf-8")

    def test_expired_session_displays_in_app_camera_action(self):
        self.assertIn('id="scanQr"', self.mobile)
        self.assertIn('Escanear novo QR', self.mobile)
        self.assertIn('scanQr.hidden = state !== "expired"', self.mobile)
        self.assertIn('id="scannerOverlay"', self.mobile)
        self.assertIn('id="qrVideo"', self.mobile)

    def test_scanner_uses_camera_only_after_explicit_action(self):
        self.assertIn('$("scanQr").addEventListener("click", openQrScanner)', self.mobile)
        self.assertIn('navigator.mediaDevices.getUserMedia', self.mobile)
        self.assertIn('facingMode: { ideal: "environment" }', self.mobile)
        self.assertIn('new window.BarcodeDetector({ formats: ["qr_code"] })', self.mobile)

    def test_scanner_accepts_only_pairing_qr_from_same_https_origin(self):
        self.assertIn('scanned.origin !== window.location.origin', self.mobile)
        self.assertIn('scanned.protocol !== "https:"', self.mobile)
        self.assertIn('["/pair", "/paring"].includes(scanned.pathname)', self.mobile)
        self.assertIn('api("/api/pair"', self.mobile)

    def test_scanner_ignores_extra_qr_options_and_hands_the_camera_to_the_android_app(self):
        # 0.10.0: the QR may be "…/pair#CODE&fp=<sha256>"; only CODE goes to /api/pair.
        self.assertIn('scanned.hash.slice(1).split("&")[0]', self.mobile)
        self.assertIn('window.PhoneCodeApp.scan()', self.mobile)
        self.assertIn('id="installTip"', self.mobile)

    def test_notification_controls_exist_only_inside_the_android_app_and_stay_off_by_default(self):
        self.assertIn('id="appNotifyBlock" class="about-block" hidden', self.mobile)
        self.assertIn('window.PhoneCodeApp', self.mobile)
        self.assertIn('bridge.setNotifications(!bridge.notificationsEnabled())', self.mobile)
        self.assertIn('window.__phoneCodeNotify = render', self.mobile)
        self.assertIn('Os avisos não mostram o conteúdo da conversa', self.mobile)

    def test_voice_button_only_inside_the_app_and_text_goes_to_the_box_for_review(self):
        self.assertIn('id="voiceBtn" class="voice-btn" type="button" hidden', self.mobile)
        self.assertIn('typeof bridge.listen !== "function"', self.mobile)
        self.assertIn('window.__phoneCodeVoice = (text, problem)', self.mobile)
        # it fills the box; sending stays a deliberate tap
        voice = self.mobile.split("function setupVoiceInput", 1)[1].split("})();", 1)[0]
        self.assertIn("box.value =", voice)
        self.assertNotIn("requestSubmit", voice)
        self.assertNotIn("streamChat", voice)

    def test_scanner_stops_camera_on_cancel_or_pagehide(self):
        self.assertIn('for (const track of scannerStream.getTracks()) track.stop()', self.mobile)
        self.assertIn('$("scannerCancel").addEventListener("click", () => closeQrScanner())', self.mobile)
        self.assertIn('window.addEventListener("pagehide", () => closeQrScanner())', self.mobile)

    def test_device_label_is_saved_for_next_pairing(self):
        self.assertIn('localStorage.setItem("ycp_device_name",deviceName)', self.pair)
        self.assertIn('localStorage.getItem("ycp_device_name")', self.mobile)


if __name__ == "__main__":
    unittest.main()
