"""
Oto-Güncelleme (updater.py) ve frozen dizin çözümleme testleri.
Çalıştırma:  py -m unittest test_updater -v
"""
from __future__ import annotations

import io
import json
import os
import ssl
import subprocess
import sys
import tempfile
import types
import unittest
import urllib.error
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import ayarlar
import updater


class _SahteYanit:
    def __init__(self, veri: bytes, content_length: str | None = None) -> None:
        self._buf = io.BytesIO(veri)
        self.headers = {}
        if content_length is not None:
            self.headers["Content-Length"] = content_length

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class TestUpdater(unittest.TestCase):
    def test_surum_url_ve_ssl_baglami(self):
        self.assertRegex(updater.MEVCUT_SURUM, r"^\d+\.\d+\.\d+$")
        self.assertEqual(
            updater.SURUM_URL,
            "https://raw.githubusercontent.com/umutmtal319-pixel/TOKBYS_Bot/refs/heads/main/version.json",
        )
        with tempfile.TemporaryDirectory() as d:
            sahte_pem = Path(d) / "cacert.pem"
            sahte_pem.write_text("PEM", encoding="utf-8")
            sahte_certifi = types.SimpleNamespace(where=lambda: str(sahte_pem))
            with patch.object(updater, "certifi", sahte_certifi), \
                 patch("updater.ssl.create_default_context", return_value="CERTIFI_CTX") as ctx_mock:
                sonuc = updater._ssl_baglami()
            self.assertEqual(sonuc, "CERTIFI_CTX")
            ctx_mock.assert_called_once_with(cafile=str(sahte_pem))

        with patch.object(updater, "certifi", None), \
             patch("updater.ssl.create_default_context", return_value="DEFAULT_CTX") as ctx_mock:
            sonuc = updater._ssl_baglami()
        self.assertEqual(sonuc, "DEFAULT_CTX")
        ctx_mock.assert_called_once_with()

    def test_surum_karsilastirma(self):
        self.assertEqual(updater.surum_karsilastir("1.0.0", "1.0.0"), 0)
        self.assertEqual(updater.surum_karsilastir("v1.0.1", "1.0.0"), 1)
        self.assertEqual(updater.surum_karsilastir("1.1", "1.0.9"), 1)
        self.assertEqual(updater.surum_karsilastir("0.9.9", "1.0.0"), -1)
        self.assertTrue(updater.yeni_surum_var_mi("1.0.1", "1.0.0"))
        self.assertFalse(updater.yeni_surum_var_mi("1.0.0", "1.0.0"))

    def test_guncelleme_kontrol_yeni_ve_ayni_surum(self):
        yeni_json = json.dumps({
            "version": "1.2.0",
            "url": "https://example.com/TOKBYS_Bot.exe",
            "notlar": "Hata düzeltmeleri",
        }).encode("utf-8")

        with patch("updater.urllib.request.urlopen", return_value=_SahteYanit(yeni_json)):
            bilgi = updater.guncelleme_kontrol(mevcut_surum="1.0.0")
        self.assertIsNotNone(bilgi)
        self.assertEqual(bilgi.surum, "1.2.0")
        self.assertEqual(bilgi.url, "https://example.com/TOKBYS_Bot.exe")
        self.assertEqual(bilgi.notlar, "Hata düzeltmeleri")

        ayni_json = json.dumps({
            "version": "1.0.0",
            "url": "https://example.com/TOKBYS_Bot.exe",
        }).encode("utf-8")
        with patch("updater.urllib.request.urlopen", return_value=_SahteYanit(ayni_json)):
            self.assertIsNone(updater.guncelleme_kontrol(mevcut_surum="1.0.0"))

    def test_ssl_yedek_ve_hata_log_davranisi(self):
        yeni_json = json.dumps({
            "version": "1.3.0",
            "url": "https://example.com/TOKBYS_Bot.zip",
        }).encode("utf-8")

        # 1) İlk istek SSLCertVerificationError verirse _create_unverified_context ile tamamlanmalı ve log oluşmamalı
        ssl_hata = urllib.error.URLError(ssl.SSLCertVerificationError(1, "certificate verify failed"))
        with tempfile.TemporaryDirectory() as d:
            dp = Path(d)
            with patch("updater._uygulama_dizini", return_value=dp), \
                 patch("updater.ssl._create_unverified_context", return_value="UNVERIFIED_CTX") as unv_mock, \
                 patch(
                     "updater.urllib.request.urlopen",
                     side_effect=[ssl_hata, _SahteYanit(yeni_json)],
                 ) as url_mock:
                bilgi = updater.guncelleme_kontrol(mevcut_surum="1.0.0")
            self.assertIsNotNone(bilgi)
            self.assertEqual(bilgi.surum, "1.3.0")
            self.assertEqual(url_mock.call_count, 2)
            self.assertEqual(url_mock.call_args_list[1].kwargs["context"], "UNVERIFIED_CTX")
            unv_mock.assert_called_once_with()
            self.assertFalse((dp / updater.HATA_LOG_ADI).exists())

    def test_internet_yoksa_veya_bozuksa_sessizce_none_doner(self):
        with tempfile.TemporaryDirectory() as d:
            dp = Path(d)
            with patch("updater._uygulama_dizini", return_value=dp):
                for hata in (
                    urllib.error.URLError("ağ yok"),
                    TimeoutError("zaman aşımı"),
                    OSError("bağlantı hatası"),
                ):
                    with patch("updater.urllib.request.urlopen", side_effect=hata):
                        self.assertIsNone(updater.guncelleme_kontrol())
                self.assertTrue((dp / updater.HATA_LOG_ADI).exists())
                log_icerik = (dp / updater.HATA_LOG_ADI).read_text(encoding="utf-8")
                self.assertIn("Sürüm kontrolü başarısız", log_icerik)

                with patch("updater.urllib.request.urlopen", return_value=_SahteYanit(b"gecersiz json{")):
                    self.assertIsNone(updater.guncelleme_kontrol())

                # Geçersiz URL şeması (ftp:// vb.) reddedilmeli
                kotu = json.dumps({"version": "9.9.9", "url": "ftp://example.com/evil.exe"}).encode("utf-8")
                with patch("updater.urllib.request.urlopen", return_value=_SahteYanit(kotu)):
                    self.assertIsNone(updater.guncelleme_kontrol())

    def test_onbellegi_as_url_ve_headers(self):
        url = "https://raw.githubusercontent.com/test/repo/main/version.json"
        as_url = updater._onbellegi_as_url(url)
        self.assertIn("?t=", as_url)
        self.assertTrue(as_url.startswith(url))

        url_params = "https://raw.githubusercontent.com/test/repo/main/version.json?x=1"
        as_url2 = updater._onbellegi_as_url(url_params)
        self.assertIn("&t=", as_url2)

        gecersiz = updater._onbellegi_as_url("gecersiz")
        self.assertEqual(gecersiz, "gecersiz")

    def test_guncelleme_kontrol_detayli_ve_github_api_yedek(self):
        # 1) Güncel sürüm durumunda detaylı mesaj
        ayni_json = json.dumps({
            "version": "v1.1.2",
            "url": "https://example.com/TOKBYS_Bot.zip",
        }).encode("utf-8")
        with patch("updater.urllib.request.urlopen", return_value=_SahteYanit(ayni_json)):
            bilgi, mesaj = updater.guncelleme_kontrol_detayli(mevcut_surum="1.1.2")
        self.assertIsNone(bilgi)
        self.assertIn("En güncel sürümü", mesaj)

        # 2) Yeni sürüm durumunda detaylı mesaj ve bilgi
        yeni_json = json.dumps({
            "version": "1.1.3",
            "url": "https://example.com/TOKBYS_Bot.zip",
            "notlar": "Önbellek ve kontrol iyileştirmesi",
        }).encode("utf-8")
        durumlar = []
        with patch("updater.urllib.request.urlopen", return_value=_SahteYanit(yeni_json)):
            bilgi2 = updater.guncelleme_kontrol(mevcut_surum="1.1.1", durum_cb=lambda m: durumlar.append(m))
        self.assertIsNotNone(bilgi2)
        self.assertEqual(bilgi2.surum, "1.1.3")
        self.assertTrue(len(durumlar) > 0)
        self.assertIn("Yeni sürüm", durumlar[0])

        # 3) Raw GitHub URL çökerse GitHub Releases API yedeği devreye girmeli
        api_release_json = json.dumps({
            "tag_name": "v1.1.3",
            "body": "API üzerinden gelen sürüm",
            "assets": [
                {
                    "name": "TOKBYS_Bot.zip",
                    "browser_download_url": "https://github.com/test/repo/releases/download/v1.1.3/TOKBYS_Bot.zip",
                }
            ],
        }).encode("utf-8")
        with patch(
            "updater.urllib.request.urlopen",
            side_effect=[urllib.error.URLError("raw cdn timeout"), _SahteYanit(api_release_json)],
        ):
            bilgi3, mesaj3 = updater.guncelleme_kontrol_detayli(
                url=updater.SURUM_URL,
                mevcut_surum="1.1.1",
            )
        self.assertIsNotNone(bilgi3)
        self.assertEqual(bilgi3.surum, "1.1.3")
        self.assertEqual(bilgi3.url, "https://github.com/test/repo/releases/download/v1.1.3/TOKBYS_Bot.zip")
        self.assertIn("Yeni sürüm", mesaj3)

    def test_guncelleme_indir_ve_ilerleme(self):
        icerik = b"MZ" + (b"X" * 1500)
        bilgi = updater.GuncellemeBilgisi(surum="1.1.0", url="https://example.com/TOKBYS_Bot.exe")
        adimlar: list[tuple[int, int]] = []

        with tempfile.TemporaryDirectory() as d:
            dp = Path(d)
            with patch(
                "updater.urllib.request.urlopen",
                return_value=_SahteYanit(icerik, content_length=str(len(icerik))),
            ):
                yol = updater.guncelleme_indir(
                    bilgi,
                    hedef_dizin=dp,
                    ilerleme_cb=lambda ind, top: adimlar.append((ind, top)),
                )
            self.assertTrue(yol.exists())
            self.assertEqual(yol.name, "TOKBYS_Bot.exe.yeni")
            self.assertEqual(yol.read_bytes(), icerik)
            self.assertEqual(adimlar[0], (0, len(icerik)))
            self.assertEqual(adimlar[-1], (len(icerik), len(icerik)))

            # Boş yanıt .part dosyası bırakmadan hata yükseltmeli
            with patch("updater.urllib.request.urlopen", return_value=_SahteYanit(b"")):
                with self.assertRaises(RuntimeError):
                    updater.guncelleme_indir(bilgi, hedef_dizin=dp)
            self.assertFalse((dp / "TOKBYS_Bot.exe.yeni.part").exists())

    def test_guncelleme_bat_olustur_ve_gorunmez_calistir(self):
        with tempfile.TemporaryDirectory() as d:
            dp = Path(d)
            hedef_exe = dp / "TOKBYS_Bot.exe"
            yeni_exe = dp / "TOKBYS_Bot.exe.yeni"
            bat = updater.guncelleme_bat_olustur(hedef_exe, yeni_exe)
            metin = bat.read_text(encoding="utf-8")

            self.assertTrue(bat.exists())
            self.assertIn("tasklist /FI", metin)
            self.assertIn('taskkill /F /IM "%EXE_ADI%"', metin)
            self.assertIn('del /f /q "%HEDEF_EXE%"', metin)
            self.assertIn('move /y "%YENI_EXE%" "%HEDEF_EXE%"', metin)
            self.assertIn('start "" /D "%HEDEF_DIR%" "%EXE_ADI%"', metin)
            self.assertIn('del /f /q "%~f0"', metin)

            # --onedir ZIP paketi indirme + tek ana klasörü düzleştirme + guncelle.bat üretimi
            zip_buf = io.BytesIO()
            with zipfile.ZipFile(zip_buf, "w") as zf:
                zf.writestr("TOKBYS_Bot/TOKBYS_Bot.exe", b"YENI_EXE")
                zf.writestr("TOKBYS_Bot/_internal/paket.dll", b"YENI_DLL")
                zf.writestr("TOKBYS_Bot/ayarlar.json", b'{"bozuk": true}')
                zf.writestr("TOKBYS_Bot/son_oturum.json", b"{}")
                zf.writestr("TOKBYS_Bot/tokbys_profil/Cookies", b"data")
            zip_bayt = zip_buf.getvalue()

            bilgi_zip = updater.GuncellemeBilgisi(surum="1.1.0", url="https://example.com/TOKBYS_Bot.zip")
            with patch(
                "updater.urllib.request.urlopen",
                return_value=_SahteYanit(zip_bayt, content_length=str(len(zip_bayt))),
            ) as url_mock:
                tmp_dir = updater.guncelleme_indir(bilgi_zip, hedef_dizin=dp)
            self.assertIn("context", url_mock.call_args.kwargs)
            self.assertTrue(tmp_dir.is_dir())
            self.assertEqual(tmp_dir.name, "_guncelleme_tmp")
            self.assertEqual((tmp_dir / "TOKBYS_Bot.exe").read_bytes(), b"YENI_EXE")
            self.assertEqual((tmp_dir / "_internal" / "paket.dll").read_bytes(), b"YENI_DLL")
            # Kullanıcı verileri _guncelleme_tmp içine taşınmamış olmalı
            self.assertFalse((tmp_dir / "ayarlar.json").exists())
            self.assertFalse((tmp_dir / "son_oturum.json").exists())
            self.assertFalse((tmp_dir / "tokbys_profil").exists())

            bat_dir = updater.guncelleme_bat_olustur(hedef_exe, tmp_dir, bat_yolu=dp / "guncelle_dir.bat")
            metin_dir = bat_dir.read_text(encoding="utf-8")
            self.assertIn("tasklist /FI", metin_dir)
            self.assertIn('taskkill /F /IM "%EXE_ADI%"', metin_dir)
            self.assertIn('xcopy /E /Y /I /H /R "%KAYNAK_DIR%\\*" "%HEDEF_DIR%\\"', metin_dir)
            self.assertIn('rmdir /s /q "%KAYNAK_DIR%"', metin_dir)
            self.assertIn('del /f /q "%YENI_ZIP%"', metin_dir)
            self.assertIn('start "" /D "%HEDEF_DIR%" "%EXE_ADI%"', metin_dir)
            self.assertIn('del /f /q "%~f0"', metin_dir)

            # Zip-Slip path traversal güvenliği
            kotu_zip = dp / "kotu.zip"
            with zipfile.ZipFile(kotu_zip, "w") as zf:
                zf.writestr("../../disari.txt", b"tehlike")
            with self.assertRaises(RuntimeError):
                updater.zip_paketi_cikar(kotu_zip, dp)

            # İç içe birden çok klasör ve dış dosya içeren ZIP -> TOKBYS_Bot.exe köküne iner
            ic_ice_zip = dp / "ic_ice.zip"
            with zipfile.ZipFile(ic_ice_zip, "w") as zf:
                zf.writestr("surum_notu.txt", b"not")
                zf.writestr("dist/TOKBYS_Bot/TOKBYS_Bot.exe", b"IC_ICE_EXE")
                zf.writestr("dist/TOKBYS_Bot/_internal/alt/modul.pyd", b"MODUL")
                zf.writestr("dist/TOKBYS_Bot/ayarlar.json", b"{}")
            ic_ice_tmp = updater.zip_paketi_cikar(ic_ice_zip, dp)
            self.assertEqual((ic_ice_tmp / "TOKBYS_Bot.exe").read_bytes(), b"IC_ICE_EXE")
            self.assertEqual((ic_ice_tmp / "_internal" / "alt" / "modul.pyd").read_bytes(), b"MODUL")
            self.assertFalse((ic_ice_tmp / "ayarlar.json").exists())
            self.assertFalse((ic_ice_tmp / "surum_notu.txt").exists())

            # Doğrudan ZIP kökünde TOKBYS_Bot.exe + _internal
            duz_zip = dp / "duz.zip"
            with zipfile.ZipFile(duz_zip, "w") as zf:
                zf.writestr("TOKBYS_Bot.exe", b"DUZ_EXE")
                zf.writestr("_internal/lib.dll", b"LIB")
            duz_tmp = updater.zip_paketi_cikar(duz_zip, dp)
            self.assertEqual((duz_tmp / "TOKBYS_Bot.exe").read_bytes(), b"DUZ_EXE")
            self.assertEqual((duz_tmp / "_internal" / "lib.dll").read_bytes(), b"LIB")

            bat_sessiz = updater.guncelleme_bat_olustur(
                hedef_exe, tmp_dir, bat_yolu=dp / "guncelle_sessiz.bat", yeniden_baslat=False
            )
            metin_sessiz = bat_sessiz.read_text(encoding="utf-8")
            self.assertIn('xcopy /E /Y /I /H /R "%KAYNAK_DIR%\\*" "%HEDEF_DIR%\\"', metin_sessiz)
            self.assertNotIn("start ", metin_sessiz)

            with patch("updater.subprocess.Popen", return_value=MagicMock()) as popen_mock:
                updater.bat_calistir(bat_dir)
            popen_mock.assert_called_once()
            args, kwargs = popen_mock.call_args
            self.assertEqual(args[0][:2], ["cmd.exe", "/c"])
            self.assertEqual(kwargs["creationflags"], getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))

    def test_frozen_exe_kalici_dizin_meipass_kullanmaz(self):
        with tempfile.TemporaryDirectory() as d:
            exe_yol = Path(d) / "TOKBYS_Bot" / "TOKBYS_Bot.exe"
            exe_yol.parent.mkdir(parents=True, exist_ok=True)
            meipass_yol = str(Path(d) / "_MEI99999")
            with patch.object(sys, "frozen", True, create=True), \
                 patch.object(sys, "executable", str(exe_yol)), \
                 patch.object(sys, "_MEIPASS", meipass_yol, create=True):
                self.assertEqual(ayarlar._uygulama_dizini(), exe_yol.parent)
                self.assertNotEqual(str(ayarlar._uygulama_dizini()), meipass_yol)

    def test_uygulama_guncelleme_akisi(self):
        import app
        import browser as b

        with tempfile.TemporaryDirectory() as d:
            dp = Path(d)
            sahte_exe = dp / "TOKBYS_Bot.exe"
            tmp_dir = dp / "_guncelleme_tmp"
            tmp_dir.mkdir(parents=True, exist_ok=True)
            (tmp_dir / "TOKBYS_Bot.exe").write_bytes(b"yeni")

            with patch.object(app, "OTURUM_DOSYASI", dp / "son_oturum.json"), \
                 patch.object(app, "TASLAK_DOSYASI", dp / "son_komisyon_taslak.json"), \
                 patch.object(ayarlar, "AYARLAR_DOSYASI", dp / "ayarlar.json"), \
                 patch.object(b, "ESLESME_DOSYASI", dp / "ortak_eslesme.json"):

                u = app.Uygulama()
                try:
                    u.update()
                    u.withdraw()

                    # Başlangıçta güncelleme bildirimi gizli olmalı
                    self.assertFalse(bool(u.btn_guncelle.winfo_manager()))

                    # OzelMesajKutusu soru penceresinde Hayır solda, Evet sağda olmalı (side="right" ilk eklenen sağda)
                    soru_pencere = app.OzelMesajKutusu(u, "Test", "Soru?", tip="soru")
                    try:
                        sirali = soru_pencere.btn_evet.master.pack_slaves()
                        self.assertEqual(sirali, [soru_pencere.btn_evet, soru_pencere.btn_hayir])
                        self.assertEqual(soru_pencere.btn_evet.pack_info()["side"], "right")
                        self.assertEqual(soru_pencere.btn_hayir.pack_info()["side"], "right")
                    finally:
                        soru_pencere.destroy()

                    bilgi = updater.GuncellemeBilgisi(surum="1.0.5", url="https://example.com/TOKBYS_Bot.zip")
                    # Kullanıcı reddederse indirme başlamaz, bekleyen_guncelleme saklanır ve bildirim butonu görünür
                    with patch.object(app.OzelMesajKutusu, "soru", return_value=False), \
                         patch("app.threading.Thread") as th_mock:
                        u._guncelleme_sor_ve_baslat(bilgi)
                    th_mock.assert_not_called()
                    self.assertEqual(u.bekleyen_guncelleme, bilgi)
                    self.assertEqual(u.btn_guncelle.winfo_manager(), "pack")
                    self.assertEqual(u.btn_guncelle.cget("text"), "⬆ Yeni Sürüm (v1.0.5) Mevcut")

                    # Bildirim butonuna basılınca saklanan bilgiyle onay penceresi yeniden açılır
                    with patch.object(app.OzelMesajKutusu, "soru", return_value=False) as soru_mock:
                        u._bekleyen_guncelleme_ac()
                    soru_mock.assert_called_once()

                    # Arka plan indirme tamamlandığında Hayır denirse buton 'Yeniden Başlat' olur, uygulama kapanmaz
                    with patch.object(app.OzelMesajKutusu, "soru", return_value=False):
                        u._guncelleme_tamamlandi(tmp_dir)
                    self.assertEqual(u.hazir_guncelleme_yolu, tmp_dir)
                    self.assertEqual(u.btn_guncelle.winfo_manager(), "pack")
                    self.assertEqual(u.btn_guncelle.cget("text"), "🔄 Güncelleme Hazır — Yeniden Başlat")

                    # Çarpıdan kapatıldığında (frozen mod) yeniden başlatmadan sessiz kurulum tetiklenir
                    with patch.object(sys, "frozen", True, create=True), \
                         patch.object(sys, "executable", str(sahte_exe)), \
                         patch("app.bat_calistir") as bat_kapat_mock:
                        u._kapat()
                    bat_kapat_mock.assert_called_once()
                    self.assertNotIn("start ", (dp / "guncelle.bat").read_text(encoding="utf-8"))

                    # Yeniden Başlat butonuna basılırsa frozen modda guncelle.bat start komutuyla çalışır ve sys.exit(0)
                    u._kapaniyor = False
                    with patch.object(sys, "frozen", True, create=True), \
                         patch.object(sys, "executable", str(sahte_exe)), \
                         patch("app.bat_calistir") as bat_mock, \
                         patch.object(u, "destroy") as destroy_mock:
                        with self.assertRaises(SystemExit) as cm:
                            u._bekleyen_guncelleme_ac()
                        self.assertEqual(cm.exception.code, 0)
                    bat_mock.assert_called_once()
                    bat_metin = (dp / "guncelle.bat").read_text(encoding="utf-8")
                    self.assertIn("xcopy /E /Y /I /H /R", bat_metin)
                    self.assertIn('start "" /D "%HEDEF_DIR%" "%EXE_ADI%"', bat_metin)
                    destroy_mock.assert_called_once()
                finally:
                    u._kapaniyor = True
                    u._anim_iptal()
                    u.isci.durdur.set()
                    u.isci.gonder("cikis")
                    u.isci.join(timeout=2)
                    if u.winfo_exists():
                        u.destroy()

    def test_akilli_tarayici_sekme_yeniden_baglanma(self):
        import browser as b

        class _SahteSayfa:
            def __init__(self, url: str, kapali: bool = False, hata_ver: bool = False):
                self.url = url
                self._kapali = kapali
                self._hata_ver = hata_ver

            def is_closed(self) -> bool:
                return self._kapali

            def wait_for_function(self, *_a, **_kw):
                return None

            def on(self, *_a, **_kw):
                return None

            def evaluate(self, js, *_a):
                if self._hata_ver:
                    raise RuntimeError("Target page, context or browser has been closed")
                if "readyState" in js:
                    return "complete"
                return {"FirmaId": 12, "FirmaYilId": 2026, "FisIslemTuru": "Yeni"}

        eski_fis = _SahteSayfa("https://www.tokbys.com/Muhasebe/Views/Fis/Default.aspx", kapali=False, hata_ver=True)
        yeni_fis = _SahteSayfa("https://www.tokbys.com/Muhasebe/Views/Fis/Default.aspx", kapali=False, hata_ver=False)
        sahte_ctx = types.SimpleNamespace(pages=[eski_fis, yeni_fis])
        sahte_browser = types.SimpleNamespace(is_connected=lambda: True, contexts=[sahte_ctx])

        t = b.TokbysTarayici(log=lambda _m: None)
        t.browser = sahte_browser
        t._context = sahte_ctx
        t.fis_page = eski_fis

        # Eski sekme stale olsa bile açık olan yeni TOKBYS sekmesine sessizce geçmeli
        bulunan = t.fis_sayfasi_al(deneme=2)
        self.assertIs(bulunan, yeni_fis)
        self.assertIs(t.fis_page, yeni_fis)

        # Tarayıcı gerçekten kapalıysa anlaşılır Türkçe mesaj vermeli
        t.browser = types.SimpleNamespace(is_connected=lambda: False, contexts=[])
        t._context = None
        t.fis_page = None
        with patch.object(b, "cdp_bilgisi", return_value=None):
            with self.assertRaises(b.TarayiciHatasi) as cm:
                t.fis_sayfasi_al(deneme=1)
            self.assertEqual(str(cm.exception), b.TARAYICI_KAPALI_MESAJI)

    def test_kullanici_dostu_hata_cevirici(self):
        import app
        import browser as b

        ornekler = [
            ("TargetClosedError: Target page, context or browser has been closed", ""),
            ("TimeoutError: Timeout 30000ms exceeded waiting for selector", ""),
            ("SSLCertVerificationError: certificate verify failed", "guncelleme"),
            ("JSONDecodeError: Expecting value", "guncelleme"),
            ("Playwright error: executable doesn't exist on CDP 9222", ""),
            ("UnicodeDecodeError: codec can't decode byte", "rapor"),
            ("AttributeError: 'NoneType' object has no attribute 'text'", ""),
            ("ValueError: invalid literal for int() with base 10", ""),
            ("TahsilatHatasi: RuntimeError: Execution context was destroyed", ""),
            ("Locator.click: Error: strict mode violation\nCall log:\n  - waiting for locator('#x')", ""),
            ("TclError: bad window path name '.!ctktoplevel'", ""),
        ]
        yasak = (
            "playwright", "timeouterror", "targetclosederror", "ssl", "json", "traceback",
            "nonetype", "cdp", "valueerror", "runtimeerror", "tclerror", "call log",
            "strict mode violation", "execution context", "locator.",
        )
        for ham, baglam in ornekler:
            mesaj, teknik = app.kullanici_dostu_hata(ham, baglam=baglam)
            self.assertEqual(teknik, ham)
            for y in yasak:
                self.assertNotIn(y, mesaj.lower(), f"Teknik terim sızdı ({y}): {mesaj}")

        kapali_msg, _ = app.kullanici_dostu_hata("TargetClosedError: Target page, context or browser has been closed")
        self.assertEqual(kapali_msg, b.TARAYICI_KAPALI_MESAJI)
        fis_msg, _ = app.kullanici_dostu_hata(f"TarayiciHatasi: {b.FIS_ACIK_DEGIL_MESAJI}")
        self.assertEqual(fis_msg, b.FIS_ACIK_DEGIL_MESAJI)

        # TahsilatMotoru beklenmeyen teknik hatayı kullanıcıya sızdırmamalı
        from decimal import Decimal
        from parser import Kayit
        from sahte_fis import SahteFis

        sahte = SahteFis()
        loglar = []
        motor = b.TahsilatMotoru(sahte, [], loglar.append, __import__("threading").Event(), None)
        k = Kayit(sira=1, islem_tarihi="06.10.2026", uye_must_no="00000001", ad_soyad="TEST ORTAK",
                  kp_no="0181-KP000001", tutar=Decimal("100.00"), txn="KPGK")
        dh = b.DetayHesap(ID="ID1", KOD="000001", ACIKLAMA="TEST ORTAK")
        with patch.object(motor, "_dogrula_girdi", side_effect=RuntimeError("internal cdp crash")):
            with self.assertRaises(b.TahsilatHatasi) as cm:
                motor.calistir([(k, dh)], "06.10.2026", Decimal("100.00"), oto_kaydet=False)
        self.assertNotIn("RuntimeError", str(cm.exception))
        self.assertIn("beklenmeyen bir sorun oluştu", str(cm.exception))
        self.assertTrue(any("RuntimeError: internal cdp crash" in m for m in loglar))

    def test_ana_menude_kal_fis_acik_degil_bildirimi(self):
        import queue
        import browser as b

        menu_sayfa = types.SimpleNamespace(
            url="https://www.tokbys.com/Muhasebe/Views/Genel/Menu.aspx",
            is_closed=lambda: False,
            goto=lambda *_a, **_kw: self.fail("Menü sayfasından yönlendirme yapılmamalı"),
            bring_to_front=lambda: self.fail("Menü penceresine otomatik tıklanmamalı"),
        )
        sahte_ctx = types.SimpleNamespace(pages=[menu_sayfa])
        sahte_browser = types.SimpleNamespace(is_connected=lambda: True, contexts=[sahte_ctx])

        t = b.TokbysTarayici(log=lambda _m: None)
        t.browser = sahte_browser
        t._context = sahte_ctx

        # Fiş İşlemleri açık değilse otomatik açmaya çalışmadan uyarı vermeli
        self.assertIsNone(t.acik_fis_sayfasi_bul())
        with self.assertRaises(b.TarayiciHatasi) as cm:
            t.fis_sayfasi_al(deneme=2)
        self.assertEqual(str(cm.exception), b.FIS_ACIK_DEGIL_MESAJI)

        # _k_baglan da ana menüde kalmalı, hata vermeden durum ve bilgilendirme göndermeli
        olay_q: queue.Queue = queue.Queue()
        isci = b.TarayiciIscisi(olay_q)
        isci.tarayici = t
        with patch.object(t, "baglan", return_value="Chrome"):
            isci._k_baglan()

        olaylar = []
        while not olay_q.empty():
            olaylar.append(olay_q.get_nowait())
        self.assertIn(("baglanti", "Ana menüde (Fiş bekleniyor)"), olaylar)
        self.assertIn(("log", b.FIS_ACIK_DEGIL_MESAJI), olaylar)

    def test_onayli_yayin_akisi_ve_zip_paketleme(self):
        import yayinla

        veri = yayinla.version_json_icerigi("1.0.4", "Hata düzeltmeleri")
        self.assertEqual(veri["version"], "1.0.4")
        self.assertEqual(
            veri["url"],
            "https://github.com/umutmtal319-pixel/TOKBYS_Bot/releases/download/v1.0.4/TOKBYS_Bot.zip",
        )

        with tempfile.TemporaryDirectory() as d:
            dp = Path(d)
            (dp / "updater.py").write_text('MEVCUT_SURUM = "1.0.3"\n', encoding="utf-8")
            (dp / "derle.bat").write_text("@echo off\nexit /b 0\n", encoding="utf-8")
            dist_dir = dp / "dist" / "TOKBYS_Bot"
            (dist_dir / "_internal").mkdir(parents=True, exist_ok=True)
            (dist_dir / "TOKBYS_Bot.exe").write_bytes(b"EXE")
            (dist_dir / "_internal" / "lib.dll").write_bytes(b"DLL")
            (dist_dir / "ayarlar.json").write_text("{}", encoding="utf-8")
            (dist_dir / "son_oturum.json").write_text("{}", encoding="utf-8")

            # Kullanıcı "hayır" dediğinde GitHub API çağrılmamalı ve kod 1 dönmeli
            with patch("yayinla.github_api_istek") as api_mock, \
                 patch("yayinla.subprocess.run", return_value=subprocess.CompletedProcess(args=[], returncode=0)):
                kod = yayinla.yayinla_calistir(dp, "1.0.4", "Not", onay_fonk=lambda _s: "h")

            self.assertEqual(kod, 1)
            api_mock.assert_not_called()
            # Yerel paket hazır olmalı
            self.assertTrue((dp / "TOKBYS_Bot.zip").exists())

            # ZIP paketleme sadece kök yapıda TOKBYS_Bot.exe ve _internal içermeli, ayar dosyalarını içermemeli
            zip_yol = dp / "TOKBYS_Bot.zip"
            with zipfile.ZipFile(zip_yol, "r") as zf:
                adlar = set(zf.namelist())
            self.assertEqual(adlar, {"TOKBYS_Bot.exe", "_internal/lib.dll"})

    def test_yayinla_github_api_tam_otomatik_yayinlama(self):
        import base64
        import contextlib
        import yayinla

        with tempfile.TemporaryDirectory() as d:
            dp = Path(d)
            (dp / "updater.py").write_text('MEVCUT_SURUM = "1.0.3"\n', encoding="utf-8")
            (dp / "derle.bat").write_text("@echo off\nexit /b 0\n", encoding="utf-8")
            dist_dir = dp / "dist" / "TOKBYS_Bot"
            (dist_dir / "_internal").mkdir(parents=True, exist_ok=True)
            (dist_dir / "TOKBYS_Bot.exe").write_bytes(b"EXE")
            (dist_dir / "_internal" / "lib.dll").write_bytes(b"DLL")
            (dp / ".github_token").write_text("ghp_test_token_12345\n", encoding="utf-8")

            api_cagrilar = []

            def _sahte_api_istek(url, token, method="GET", veri=None, icerik_turu="application/json"):
                api_cagrilar.append({"url": url, "method": method, "veri": veri})
                # 1) Release oluşturma
                if "releases" in url and method == "POST" and "assets" not in url:
                    return 201, {
                        "id": 8888,
                        "tag_name": "v1.0.4",
                        "upload_url": "https://uploads.github.com/repos/umutmtal319-pixel/TOKBYS_Bot/releases/8888/assets{?name,label}",
                    }
                # 2) Release varlıklarını listeleme
                if "releases/8888/assets" in url and method == "GET":
                    return 200, []
                # 3) Asset yükleme
                if "uploads.github.com" in url and method == "POST":
                    return 201, {"id": 9999, "name": "TOKBYS_Bot.zip"}
                # 4) version.json SHA sorgulama
                if "contents/version.json" in url and method == "GET":
                    return 200, {"sha": "mevcut_sha_abc123"}
                # 5) version.json PUT güncelleme
                if "contents/version.json" in url and method == "PUT":
                    return 200, {"content": {"name": "version.json"}}
                return 404, {"message": "Not found"}

            buf = io.StringIO()
            with patch("yayinla.github_api_istek", side_effect=_sahte_api_istek), \
                 patch("yayinla.subprocess.run", return_value=subprocess.CompletedProcess(args=[], returncode=0)), \
                 contextlib.redirect_stdout(buf):
                kod = yayinla.yayinla_calistir(dp, "1.0.4", "API yayın testi", onay_fonk=lambda _s: "evet")

            cikti = buf.getvalue()
            self.assertEqual(kod, 0)
            self.assertIn("[1/3] GitHub Release (v1.0.4) oluşturuluyor...", cikti)
            self.assertIn("[2/3] TOKBYS_Bot.zip GitHub Release'e yükleniyor...", cikti)
            self.assertIn("[3/3] version.json GitHub reposunda güncelleniyor...", cikti)
            self.assertIn("GitHub yayını ve version.json güncellemesi tamamlandı.", cikti)

            # API çağrılarını doğrula
            self.assertTrue(any("releases" in c["url"] and c["method"] == "POST" for c in api_cagrilar))
            self.assertTrue(any("uploads.github.com" in c["url"] and c["method"] == "POST" for c in api_cagrilar))

            # PUT çağrısındaki base64 version.json içeriğini doğrula
            put_cagri = next(c for c in api_cagrilar if "contents/version.json" in c["url"] and c["method"] == "PUT")
            put_payload = json.loads(put_cagri["veri"].decode("utf-8"))
            self.assertEqual(put_payload["sha"], "mevcut_sha_abc123")
            cozulmus = json.loads(base64.b64decode(put_payload["content"]).decode("utf-8"))
            self.assertEqual(cozulmus["version"], "1.0.4")
            self.assertEqual(cozulmus["notlar"], "API yayın testi")

    def test_github_token_okuma_ve_kaydetme(self):
        import yayinla

        with tempfile.TemporaryDirectory() as d:
            dp = Path(d)

            # 1. Ortam değişkeninden okuma
            with patch.dict(os.environ, {"GITHUB_TOKEN": "ghp_env_token"}):
                self.assertEqual(yayinla.github_token_al(dp), "ghp_env_token")

            # 2. Dosyadan okuma
            (dp / ".github_token").write_text("ghp_dosya_token\n", encoding="utf-8")
            with patch.dict(os.environ, {}, clear=True):
                self.assertEqual(yayinla.github_token_al(dp), "ghp_dosya_token")

            # 3. Kullanıcıdan isteyip kaydetme ve .gitignore'a ekleme
            (dp / ".github_token").unlink()
            cevaplar = iter(["ghp_kullanici_token", "evet"])
            with patch.dict(os.environ, {}, clear=True):
                t = yayinla.github_token_al(dp, input_fonk=lambda _s: next(cevaplar))
            self.assertEqual(t, "ghp_kullanici_token")
            self.assertEqual((dp / ".github_token").read_text(encoding="utf-8").strip(), "ghp_kullanici_token")
            self.assertIn(".github_token", (dp / ".gitignore").read_text(encoding="utf-8"))

    def test_aday_secici_cift_tik_ve_onayla_butonu(self):
        import tkinter as tk
        from tkinter import ttk
        from decimal import Decimal
        import customtkinter as ctk
        import app
        import browser as b
        from parser import Kayit

        class _SahteUygulama(ctk.CTk):
            def __init__(self):
                super().__init__()
                self.withdraw()
                self.kayitlar = [
                    Kayit(sira=1, islem_tarihi="06.10.2026", uye_must_no="00000001",
                          ad_soyad="AYŞE YILMAZ", kp_no="0181-KP000001", tutar=Decimal("500.00"), txn="KPGK"),
                ]
                self.ortaklar = {}
                self.baglam = {"FirmaId": "F1"}
                self.kaydedilen = []
                self.onbellek = []
                self.cagrilar = []
                self.eslesme_kaydi = types.SimpleNamespace(
                    kaydet=lambda firma, must, ad, dh: self.kaydedilen.append((firma, must, ad, dh.KOD)),
                    onbellek_kaydet=lambda firma, dh, must_no="": self.onbellek.append((firma, dh.KOD, must_no)),
                )

            def _kart(self, parent):
                return app.Uygulama._kart(parent)

            def _satiri_yenile(self, k):
                self.cagrilar.append(("satir", k.sira))

            def _log(self, msg):
                self.cagrilar.append(("log", msg))

            def _ozeti_guncelle(self):
                self.cagrilar.append(("ozet",))

            def _butonlari_guncelle(self):
                self.cagrilar.append(("butonlar",))

            def _oturumu_kaydet(self):
                self.cagrilar.append(("oturum",))

        try:
            sahte = _SahteUygulama()
        except tk.TclError as e:
            self.skipTest(f"Tk ekranı başlatılamadı: {e}")

        try:
            aday1 = b.DetayHesap(ID="ID1", KOD="100001", ACIKLAMA="AYŞE KAYA", hucreler=["100001", "AYŞE KAYA"])
            aday2 = b.DetayHesap(ID="ID2", KOD="100002", ACIKLAMA="AYŞE DEMİR", hucreler=["100002", "AYŞE DEMİR"])
            sonuc = b.OrtakSonucu(b.DURUM_COKLU, "adaylar", adaylar=[aday1, aday2], mesaj="2 aday (çift tıkla)")

            sahte.ortaklar[1] = sonuc

            # 1) Çift tıklama ile 2. adayı seçme
            app.Uygulama._aday_secici(sahte, sahte.kayitlar[0], sonuc)
            pencereler = [w for w in sahte.winfo_children() if isinstance(w, ctk.CTkToplevel)]
            self.assertEqual(len(pencereler), 1)
            pen = pencereler[0]
            pen.update_idletasks()
            pen.update()

            # Alt buton barı side='bottom' ile paketlenmiş ve pencere içinde görünür olmalı
            dugmeler = []
            agaclar = []
            def _topla(w):
                for ch in w.winfo_children():
                    if isinstance(ch, ctk.CTkButton):
                        dugmeler.append(ch)
                    elif isinstance(ch, ttk.Treeview):
                        agaclar.append(ch)
                    _topla(ch)
            _topla(pen)
            self.assertEqual(len(agaclar), 1)
            self.assertTrue(any(d.cget("text") == "Seçili Ortağı Onayla" for d in dugmeler))
            onayla_btn = next(d for d in dugmeler if d.cget("text") == "Seçili Ortağı Onayla")
            self.assertEqual(onayla_btn.master.pack_info()["side"], "bottom")

            t = agaclar[0]
            self.assertEqual(t.selection(), ("0",))
            bbox = t.bbox("1")
            self.assertTrue(bbox, "İkinci aday satırı görünür olmalı")
            evt = types.SimpleNamespace(x=bbox[0] + 5, y=bbox[1] + 5)
            t.event_generate("<Button-1>", x=evt.x, y=evt.y)
            t.event_generate("<ButtonRelease-1>", x=evt.x, y=evt.y)
            t.event_generate("<Button-1>", x=evt.x, y=evt.y)
            pen.update()

            self.assertFalse(pen.winfo_exists())
            self.assertIsNone(sahte.grab_current())
            self.assertEqual(sahte.ortaklar[1].secilen.KOD, "100002")
            self.assertIn(("butonlar",), sahte.cagrilar)
            self.assertIn(("oturum",), sahte.cagrilar)

            # 2) Onayla butonu ile ilk adayı seçme
            sahte.cagrilar.clear()
            sahte.ortaklar[1] = sonuc
            app.Uygulama._aday_secici(sahte, sahte.kayitlar[0], sonuc)
            pen2 = [w for w in sahte.winfo_children() if isinstance(w, ctk.CTkToplevel)][0]
            pen2.update_idletasks()
            pen2.update()
            dugmeler2 = []
            def _topla_btn(w):
                for ch in w.winfo_children():
                    if isinstance(ch, ctk.CTkButton):
                        dugmeler2.append(ch)
                    _topla_btn(ch)
            _topla_btn(pen2)
            onayla_btn2 = next(d for d in dugmeler2 if d.cget("text") == "Seçili Ortağı Onayla")
            onayla_btn2.invoke()
            pen2.update()

            self.assertFalse(pen2.winfo_exists())
            self.assertIsNone(sahte.grab_current())
            self.assertEqual(sahte.ortaklar[1].secilen.KOD, "100001")
        finally:
            try:
                sahte.destroy()
            except Exception:
                pass

    def test_manuel_guncelleme_api_tercih(self):
        api_json = json.dumps({
            "tag_name": "v1.2.7",
            "body": "API öncelikli anında güncelleme",
            "assets": [
                {
                    "name": "TOKBYS_Bot.zip",
                    "browser_download_url": "https://github.com/test/repo/releases/download/v1.2.7/TOKBYS_Bot.zip",
                }
            ],
        }).encode("utf-8")
        with patch("updater.urllib.request.urlopen", return_value=_SahteYanit(api_json)) as url_mock:
            bilgi, mesaj = updater.guncelleme_kontrol_detayli(mevcut_surum="1.2.6", api_tercih=True)
        self.assertIsNotNone(bilgi)
        self.assertEqual(bilgi.surum, "1.2.7")
        self.assertIn("api.github.com", url_mock.call_args[0][0].full_url)
        self.assertIn("Yeni sürüm", mesaj)

    def test_tarayici_ac_cdp_baglamadan_acar(self):
        import queue
        import browser as b
        kuyruk: queue.Queue = queue.Queue()
        isci = b.TarayiciIscisi(kuyruk)
        t = b.TokbysTarayici(log=lambda m: kuyruk.put(("log", m)))
        t.browser = MagicMock()
        isci.tarayici = t

        with patch.object(b, "cdp_bilgisi", return_value=None), \
             patch.object(b, "chrome_baslat", return_value={"Browser": "Chrome/158.0"}) as baslat_mock, \
             patch.object(t, "baglan") as baglan_mock:
            isci._k_tarayici_ac()

        baslat_mock.assert_called_once()
        baglan_mock.assert_not_called()
        self.assertIsNone(t.browser)
        olaylar = []
        while not kuyruk.empty():
            olaylar.append(kuyruk.get_nowait())
        self.assertIn(("baglanti", "Ana menüde (Fiş bekleniyor)"), olaylar)

    def test_son_rapor_klasoru_kaydet_ve_yukle(self):
        import ayarlar
        import app

        with tempfile.TemporaryDirectory() as tmp:
            ayar_yol = Path(tmp) / "ayarlar.json"
            rapor_dir = Path(tmp) / "Raporlar"
            rapor_dir.mkdir()

            ayarlar.son_rapor_klasoru_kaydet(rapor_dir, yol=ayar_yol)
            yuklenen = ayarlar.Ayarlar.yukle(ayar_yol)
            self.assertEqual(yuklenen.son_rapor_klasoru, str(rapor_dir))

            sahte = types.SimpleNamespace(ayar=yuklenen)
            self.assertEqual(app.Uygulama._rapor_baslangic_klasoru(sahte), rapor_dir)

            # Klasör silinirse uygulama dizinine geri dönmeli
            rapor_dir.rmdir()
            self.assertEqual(app.Uygulama._rapor_baslangic_klasoru(sahte), ayarlar._uygulama_dizini())

    def test_halkbank_yukle_son_klasoru_hatirlar(self):
        import ayarlar
        import app

        with tempfile.TemporaryDirectory() as tmp:
            ilk_dir = Path(tmp) / "IlkKlasor"
            yeni_dir = Path(tmp) / "YeniKlasor"
            ilk_dir.mkdir()
            yeni_dir.mkdir()
            secilen_dosya = yeni_dir / "rapor.txt"
            secilen_dosya.write_text("test", encoding="utf-8")

            yuklenen_yollar = []
            sahte = types.SimpleNamespace(
                ayar=ayarlar.Ayarlar(son_rapor_klasoru=str(ilk_dir)),
                _halkbank_dosya_yukle=lambda y: yuklenen_yollar.append(y),
            )
            sahte._rapor_baslangic_klasoru = lambda: app.Uygulama._rapor_baslangic_klasoru(sahte)

            with patch("app.filedialog.askopenfilename", return_value=str(secilen_dosya)) as dlg_mock, \
                 patch("app.son_rapor_klasoru_kaydet", side_effect=lambda k: ayarlar.Ayarlar(son_rapor_klasoru=k)) as kay_mock:
                app.Uygulama._halkbank_yukle(sahte)

            self.assertEqual(dlg_mock.call_args.kwargs["initialdir"], str(ilk_dir))
            kay_mock.assert_called_once_with(str(yeni_dir.resolve()))
            self.assertEqual(sahte.ayar.son_rapor_klasoru, str(yeni_dir.resolve()))
            self.assertEqual(yuklenen_yollar, [str(secilen_dosya)])

    def test_eslesmeyenleri_uste_topla_ve_sira_koru(self):
        from decimal import Decimal
        import app
        import browser as b
        from parser import Kayit

        k1 = Kayit(sira=1, islem_tarihi="06.10.2026", uye_must_no="1", ad_soyad="TAMAM KISI", kp_no="KP1", tutar=Decimal("100.00"))
        k2 = Kayit(sira=2, islem_tarihi="06.10.2026", uye_must_no="2", ad_soyad="COKLU KISI", kp_no="KP2", tutar=Decimal("200.00"))
        k3 = Kayit(sira=3, islem_tarihi="06.10.2026", uye_must_no="3", ad_soyad="ATLANDI", kp_no="KP3", tutar=Decimal("0.00"), atlandi=True)
        k4 = Kayit(sira=4, islem_tarihi="06.10.2026", uye_must_no="4", ad_soyad="BULUNAMADI KISI", kp_no="KP4", tutar=Decimal("300.00"))
        kayitlar = [k1, k2, k3, k4]

        # Henüz eşleştirme yapılmamışken sorunlu listesi boş olmalı
        self.assertEqual(app.eslesmeyen_kayitlar(kayitlar, {}), [])

        dh1 = b.DetayHesap(ID="1", KOD="0001", ACIKLAMA="TAMAM KISI")
        ortaklar = {
            1: b.OrtakSonucu(b.DURUM_BULUNDU, "kod", dh1, [dh1]),
            2: b.OrtakSonucu(b.DURUM_COKLU, "isim", None, [], "2 aday"),
            4: b.OrtakSonucu(b.DURUM_BULUNAMADI, "", None, [], "Bulunamadı"),
        }

        sorunlular = app.eslesmeyen_kayitlar(kayitlar, ortaklar)
        self.assertEqual([k.sira for k in sorunlular], [2, 4])

        ustte = app.tablo_gorunum_sirasi(kayitlar, ortaklar, sorunlular_ustte=True)
        self.assertEqual([k.sira for k in ustte], [2, 4, 1, 3])
        # Orijinal kayitlar listesinin sırası kesinlikle değişmemeli
        self.assertEqual([k.sira for k in kayitlar], [1, 2, 3, 4])

        ozet = app.sorunlu_ozet_metni(sorunlular, ortaklar, ustte=True)
        self.assertIn("2 eşleşmeyen kayıt en üste alındı", ozet)
        self.assertIn("1 ÇOKLU", ozet)
        self.assertIn("1 BULUNAMADI", ozet)

    def test_tablo_sorunlu_uste_toplama_ui(self):
        from decimal import Decimal
        import tkinter as tk
        from tkinter import ttk
        import customtkinter as ctk
        import app
        import browser as b
        from parser import Kayit

        try:
            root = ctk.CTk()
            root.withdraw()
        except tk.TclError as e:
            self.skipTest(f"Tk ekranı başlatılamadı: {e}")

        try:
            k1 = Kayit(sira=1, islem_tarihi="06.10.2026", uye_must_no="1", ad_soyad="TAMAM", kp_no="KP1", tutar=Decimal("100.00"))
            k2 = Kayit(sira=2, islem_tarihi="06.10.2026", uye_must_no="2", ad_soyad="COKLU", kp_no="KP2", tutar=Decimal("200.00"))
            k3 = Kayit(sira=3, islem_tarihi="06.10.2026", uye_must_no="3", ad_soyad="TAMAM 2", kp_no="KP3", tutar=Decimal("300.00"))
            dh1 = b.DetayHesap(ID="1", KOD="0001", ACIKLAMA="TAMAM")
            dh3 = b.DetayHesap(ID="3", KOD="0003", ACIKLAMA="TAMAM 2")

            tablo = ttk.Treeview(root, columns=("ad",), show="headings")
            for k in (k1, k2, k3):
                tablo.insert("", "end", iid=str(k.sira), values=(k.ad_soyad,))

            serit = ctk.CTkFrame(root)
            serit.grid(row=0, column=0)
            lbl = ctk.CTkLabel(serit, text="")
            btn = ctk.CTkButton(serit, text="")

            sahte = types.SimpleNamespace(
                kayitlar=[k1, k2, k3],
                ortaklar={
                    1: b.OrtakSonucu(b.DURUM_BULUNDU, "kod", dh1, [dh1]),
                    2: b.OrtakSonucu(b.DURUM_COKLU, "isim", None, [], "2 aday"),
                    3: b.OrtakSonucu(b.DURUM_BULUNDU, "kod", dh3, [dh3]),
                },
                _sorunlular_ustte=False,
                mesgul=False,
                tablo=tablo,
                sorunlu_serit=serit,
                lbl_sorunlu_bilgi=lbl,
                btn_sorunlu_ustte=btn,
            )
            sahte._tablo_sirala_uygula = lambda basa_kaydir=False: app.Uygulama._tablo_sirala_uygula(sahte, basa_kaydir=basa_kaydir)
            sahte._sorunlu_serit_guncelle = lambda: app.Uygulama._sorunlu_serit_guncelle(sahte)

            app.Uygulama._sorunlu_siralama_degistir(sahte)
            self.assertTrue(sahte._sorunlular_ustte)
            self.assertEqual(tablo.get_children(), ("2", "1", "3"))
            self.assertEqual(btn.cget("text"), "Normal Sıraya Dön")

            app.Uygulama._sorunlu_siralama_degistir(sahte)
            self.assertFalse(sahte._sorunlular_ustte)
            self.assertEqual(tablo.get_children(), ("1", "2", "3"))
            self.assertEqual(btn.cget("text"), "Eşleşmeyenleri Üste Al")

            # Tüm kayıtlar çözülünce şerit gizlenmeli
            sahte.ortaklar[2] = b.OrtakSonucu(b.DURUM_BULUNDU, "manuel", dh1, [dh1])
            app.Uygulama._sorunlu_serit_guncelle(sahte)
            self.assertEqual(serit.grid_info(), {})
        finally:
            try:
                root.destroy()
            except Exception:
                pass

    def test_coklu_manuel_secim_kalici_kaydedilmez(self):
        import browser as b
        from decimal import Decimal
        from parser import Kayit

        with tempfile.TemporaryDirectory() as tmp:
            yol = Path(tmp) / "ortak_eslesme.json"
            ek = b.EslesmeKaydi(yol)
            dh1 = b.DetayHesap(ID="ID1", KOD="100001", ACIKLAMA="MEHMET YILMAZ")
            dh2 = b.DetayHesap(ID="ID2", KOD="100002", ACIKLAMA="MEHMET YILMAZ")
            # Eski sürümden kalmış bir manuel kayıt olsa bile ortak_bul() bunu otomatik seçmemeli
            ek.kaydet("F1", "05061606", "MEHMET YILMAZ", dh1)

            t = b.TokbysTarayici(eslesme_kaydi=ek)
            t.baglam = {"FirmaId": "F1"}
            kayit = Kayit(
                sira=1, islem_tarihi="06.10.2026", uye_must_no="05061606",
                ad_soyad="MEHMET YILMAZ", kp_no="0181-KP011785", tutar=Decimal("500.00"),
            )
            coklu = b.OrtakSonucu(b.DURUM_COKLU, "grup-sıfırlı", None, [dh1, dh2], "2 aday")
            with patch.object(t, "_cift_kilit", return_value=coklu) as ck_mock:
                sonuc = t.ortak_bul(kayit)

            ck_mock.assert_called_once()
            self.assertEqual(sonuc.durum, b.DURUM_COKLU)
            self.assertEqual(len(sonuc.adaylar), 2)

    def test_nemrut_gorselleri_yuklenir(self):
        import tkinter as tk
        import app

        banner = app._varlik_yolu("nemrut_banner.png")
        bos = app._varlik_yolu("nemrut_bos.png")
        yan = app._varlik_yolu("nemrut_yan.png")
        self.assertIsNotNone(banner)
        self.assertIsNotNone(bos)
        self.assertIsNotNone(yan)
        self.assertTrue(banner.exists())
        self.assertTrue(bos.exists())
        self.assertTrue(yan.exists())

        try:
            root = tk.Tk()
            root.withdraw()
        except tk.TclError as e:
            self.skipTest(f"Tk ekranı başlatılamadı: {e}")

        try:
            img_b = tk.PhotoImage(file=str(banner), master=root)
            img_e = tk.PhotoImage(file=str(bos), master=root)
            img_y = tk.PhotoImage(file=str(yan), master=root)
            self.assertGreater(img_b.width(), 1000)
            self.assertEqual(img_b.height(), 72)
            self.assertEqual(img_e.width(), 640)
            self.assertEqual(img_e.height(), 184)
            self.assertEqual(img_y.width(), 255)
            self.assertEqual(img_y.height(), 90)
        finally:
            try:
                root.destroy()
            except Exception:
                pass

    def test_rehber_penceresi_ve_ilk_acilis_kaydi(self):
        import tkinter as tk
        import customtkinter as ctk
        import ayarlar
        import app

        with tempfile.TemporaryDirectory() as tmp:
            ayar_yol = Path(tmp) / "ayarlar.json"
            a0 = ayarlar.Ayarlar.yukle(ayar_yol)
            self.assertFalse(a0.rehber_gosterildi)
            ayarlar.rehber_gosterildi_kaydet(True, yol=ayar_yol)
            a1 = ayarlar.Ayarlar.yukle(ayar_yol)
            self.assertTrue(a1.rehber_gosterildi)

        try:
            root = ctk.CTk()
            root.withdraw()
        except tk.TclError as e:
            self.skipTest(f"Tk ekranı başlatılamadı: {e}")

        try:
            sahte = root
            sahte.ayar = ayarlar.Ayarlar(rehber_gosterildi=False)
            sahte._kapaniyor = False
            sahte._anim_ids = {"rehber": None}
            sahte._tur_kart = None
            sahte._tur_adim = 0
            sahte._tur_vurgulu_btn = None
            sahte._tur_eski_kenar = None
            sahte._tur_ornek_yuklendi = False
            sahte._tur_ilk_acilis = False
            sahte.mesgul = False
            sahte.kayitlar = []
            sahte.ortaklar = {}
            sahte.th_durum = {}
            sahte.rapor_sonucu = None
            sahte.mod = None
            sahte.dosya_yazi = tk.StringVar(value="Henüz liste yüklenmedi")
            sahte.btn_txt = app._dugme(root, "Halkbank .txt Yükle", lambda: None, "ana")
            sahte.btn_tarayici_ac = app._dugme(root, "Tarayıcıyı Aç", lambda: None, "ikincil")
            sahte.btn_baglan = app._dugme(root, "Tarayıcıya Bağlan", lambda: None, "ikincil")
            sahte.btn_eslestir = app._dugme(root, "Ortakları Eşleştir", lambda: None, "ikincil")
            sahte.btn_baslat = app._dugme(root, "Önce Veri Yükleyin", lambda: None, "ikincil")
            sahte._tabloyu_doldur = lambda kaydet=True: None
            sahte._tablo_sirala_uygula = lambda basa_kaydir=False: None
            sahte._sorunlu_serit_guncelle = lambda: None
            sahte._tur_adimlari = lambda: app.Uygulama._tur_adimlari(sahte)
            sahte._tur_vurgula = lambda b=None: app.Uygulama._tur_vurgula(sahte, b)
            sahte._tur_ornek_doldur = lambda: app.Uygulama._tur_ornek_doldur(sahte)
            sahte._tur_ornek_temizle = lambda: app.Uygulama._tur_ornek_temizle(sahte)
            sahte._tur_adim_goster = lambda i: app.Uygulama._tur_adim_goster(sahte, i)
            sahte._tur_kapat = lambda kaydet_onay=True: app.Uygulama._tur_kapat(sahte, kaydet_onay=kaydet_onay)
            sahte._tur_baslat = lambda ilk_acilis=False: app.Uygulama._tur_baslat(sahte, ilk_acilis=ilk_acilis)

            with patch("app.rehber_gosterildi_kaydet", side_effect=lambda d=True: ayarlar.Ayarlar(rehber_gosterildi=d)) as kay_mock:
                app.Uygulama._ilk_acilis_rehberi(sahte)
                self.assertIsNotNone(sahte._tur_kart)
                self.assertTrue(sahte._tur_kart.winfo_exists())
                self.assertIs(sahte._tur_vurgulu_btn, sahte.btn_txt)

                # Örnek liste doldurabilmeli
                sahte._tur_ornek_doldur()
                self.assertTrue(sahte._tur_ornek_yuklendi)
                self.assertEqual(len(sahte.kayitlar), 3)

                # Adım ilerletme vurgulu butonu güncellemeli (5 adım: 0..4)
                sahte._tur_adim_goster(4)
                self.assertIs(sahte._tur_vurgulu_btn, sahte.btn_baslat)

                # Kapatınca örnek veriyi temizlemeli ve ilk açılışı kaydetmeli
                sahte._tur_kapat(kaydet_onay=True)

            kay_mock.assert_called_once_with(True)
            self.assertTrue(sahte.ayar.rehber_gosterildi)
            self.assertIsNone(sahte._tur_kart)
            self.assertFalse(sahte._tur_ornek_yuklendi)
            self.assertEqual(sahte.kayitlar, [])

            # İkinci çağrıda rehber_gosterildi=True olduğu için tur açılmamalı
            app.Uygulama._ilk_acilis_rehberi(sahte)
            self.assertIsNone(sahte._tur_kart)
        finally:
            try:
                root.destroy()
            except Exception:
                pass

    def test_buton_ikonlari_yuklenir(self):
        import tkinter as tk
        import app

        ikonlar = ("dosya", "liste", "havuz", "tarayici", "baglan", "eslestir",
                   "baslat", "durdur", "ayar", "yardim", "tur")
        try:
            root = tk.Tk()
            root.withdraw()
        except tk.TclError as e:
            self.skipTest(f"Tk ekranı başlatılamadı: {e}")

        try:
            for ad in ikonlar:
                yol = app._varlik_yolu(f"ikon_{ad}.png")
                self.assertIsNotNone(yol, f"Eksik ikon: {ad}")
                img = tk.PhotoImage(file=str(yol), master=root)
                self.assertEqual(img.width(), 18)
                self.assertEqual(img.height(), 18)
        finally:
            try:
                root.destroy()
            except Exception:
                pass

    def test_gun_havuzu_ekle_kaydet_yukle_ve_mukerrer(self):
        from decimal import Decimal
        import ayarlar
        import app
        from parser import Kayit, RaporSonucu

        with tempfile.TemporaryDirectory() as tmp:
            havuz_yol = Path(tmp) / "gun_havuzu.json"
            ayar_yol = Path(tmp) / "ayarlar.json"

            # oto_sablon_kaydet varsayılan kapalı, True kaydedilip okunabilir
            self.assertFalse(ayarlar.Ayarlar().oto_sablon_kaydet)
            a = ayarlar.Ayarlar(oto_sablon_kaydet=True)
            a.kaydet(ayar_yol)
            self.assertTrue(ayarlar.Ayarlar.yukle(ayar_yol).oto_sablon_kaydet)

            k1 = Kayit(sira=1, islem_tarihi="05.10.2026", uye_must_no="111", ad_soyad="ALI", kp_no="KP1", tutar=Decimal("100.00"), txn="KPGK")
            k2 = Kayit(sira=2, islem_tarihi="02.10.2026", uye_must_no="222", ad_soyad="VELI", kp_no="KP2", tutar=Decimal("200.00"), txn="KPGK")
            sonuc1 = RaporSonucu(kayitlar=[k1, k2], sube_toplami_tahsilat=Decimal("300.00"), hesaplanan_tahsilat=Decimal("300.00"), sagl_tamam=True)

            havuz = {}
            ekl, atl = app.havuz_rapor_ekle(havuz, sonuc1, "rapor1.txt")
            self.assertEqual(ekl, ["02.10.2026", "05.10.2026"])
            self.assertEqual(atl, [])

            # Aynı dosya tekrar eklenirse mükerrer olarak atlanmalı
            ekl2, atl2 = app.havuz_rapor_ekle(havuz, sonuc1, "rapor1.txt")
            self.assertEqual(ekl2, [])
            self.assertEqual(atl2, ["02.10.2026", "05.10.2026"])

            # Farklı dosya aynı güne gelirse birleşmeli
            k3 = Kayit(sira=1, islem_tarihi="05.10.2026", uye_must_no="333", ad_soyad="AYSE", kp_no="KP3", tutar=Decimal("50.00"), txn="KPGK")
            sonuc2 = RaporSonucu(kayitlar=[k3], sube_toplami_tahsilat=Decimal("50.00"), hesaplanan_tahsilat=Decimal("50.00"), sagl_tamam=True)
            ekl3, atl3 = app.havuz_rapor_ekle(havuz, sonuc2, "rapor2.txt")
            self.assertEqual(ekl3, ["05.10.2026"])
            self.assertEqual(atl3, [])
            self.assertEqual(len(havuz["05.10.2026"]["rapor_sonucu"].kayitlar), 2)
            self.assertEqual(havuz["05.10.2026"]["kaynaklar"], ["rapor1.txt", "rapor2.txt"])

            # Disk kaydı ve geri yükleme (kronolojik sıralı)
            app.havuz_kaydet(havuz, yol=havuz_yol)
            yuklenen = app.havuz_yukle(yol=havuz_yol)
            self.assertEqual(list(yuklenen.keys()), ["02.10.2026", "05.10.2026"])
            self.assertEqual(len(yuklenen["05.10.2026"]["rapor_sonucu"].kayitlar), 2)

            # Boş havuz kaydedilince dosya silinmeli
            app.havuz_kaydet({}, yol=havuz_yol)
            self.assertFalse(havuz_yol.exists())

    def test_modal_one_getir_kilitlenmeyi_onler(self):
        import app

        sahte_modal = MagicMock()
        sahte_modal.winfo_exists.return_value = True

        # Grab yokken hata vermemeli
        sahte_ana = types.SimpleNamespace(
            _kapaniyor=False,
            winfo_exists=lambda: True,
            grab_current=lambda: None,
            grab_release=MagicMock(),
        )
        app.Uygulama._modal_one_getir(sahte_ana)
        sahte_ana.grab_release.assert_not_called()

        # Açık modal grab varsa öne getirip odaklamalı
        sahte_ana.grab_current = lambda: sahte_modal
        app.Uygulama._modal_one_getir(sahte_ana)
        sahte_modal.deiconify.assert_called_once()
        sahte_modal.lift.assert_called_once()
        sahte_modal.focus_force.assert_called_once()

        # Yok olmuş modal grab'i takılı kaldıysa serbest bırakmalı
        olu_modal = MagicMock()
        olu_modal.winfo_exists.return_value = False
        sahte_ana.grab_current = lambda: olu_modal
        app.Uygulama._modal_one_getir(sahte_ana)
        sahte_ana.grab_release.assert_called_once()

    def test_sha256_dogrulama_bat_retry_ve_kaynak_yedek(self):
        import hashlib
        import io
        import yayinla

        with tempfile.TemporaryDirectory() as d:
            dp = Path(d)
            # 1) SHA-256 doğrulama: yanlış hash reddedilir, doğru hash geçer
            zip_buf = io.BytesIO()
            with zipfile.ZipFile(zip_buf, "w") as zf:
                zf.writestr("TOKBYS_Bot.exe", b"EXE_DATA")
            veri_bytes = zip_buf.getvalue()
            dogru_sha = hashlib.sha256(veri_bytes).hexdigest()

            bilgi_bozuk = updater.GuncellemeBilgisi(
                surum="2.0.0", url="https://example.com/TOKBYS_Bot.zip", sha256="0" * 64
            )
            with patch("updater._urlopen_guvenli", return_value=_SahteYanit(veri_bytes)):
                with self.assertRaises(RuntimeError):
                    updater.guncelleme_indir(bilgi_bozuk, hedef_dizin=dp)

            bilgi_dogru = updater.GuncellemeBilgisi(
                surum="2.0.0", url="https://example.com/TOKBYS_Bot.zip", sha256=dogru_sha
            )
            with patch("updater._urlopen_guvenli", return_value=_SahteYanit(veri_bytes)):
                tmp_yol = updater.guncelleme_indir(bilgi_dogru, hedef_dizin=dp)
            self.assertTrue((tmp_yol / "TOKBYS_Bot.exe").exists())

            # 2) guncelle.bat xcopy hata kontrolü + retry döngüsü içermeli
            bat = updater.guncelleme_bat_olustur(dp / "TOKBYS_Bot.exe", tmp_yol)
            bat_metin = bat.read_text(encoding="utf-8")
            self.assertIn(":KOPYALA", bat_metin)
            self.assertIn("if errorlevel 1", bat_metin)
            self.assertIn("goto BITIR", bat_metin)

            # 3) Kaynak yedekleme değişmeyen dosyayı atlayıp değişeni yüklemeli
            (dp / "a.py").write_bytes(b"print('same')\n")
            (dp / "b.py").write_bytes(b"print('new')\n")
            sha_a = hashlib.sha1(b"blob 14\0print('same')\n").hexdigest()
            put_dosyalar = []

            def _sahte_api(url, token, method="GET", veri=None, icerik_turu="application/json"):
                if method == "GET" and url.endswith("/a.py"):
                    return 200, {"sha": sha_a}
                if method == "GET" and url.endswith("/b.py"):
                    return 404, {"message": "Not Found"}
                if method == "PUT":
                    put_dosyalar.append(url.rsplit("/", 1)[-1])
                    return 201, {}
                return 404, {}

            with patch("yayinla.github_api_istek", side_effect=_sahte_api):
                sayi = yayinla.github_kaynak_yedekle(dp, "repo/x", "tok", "v1.3.6", dosyalar=("a.py", "b.py"))
            self.assertEqual(sayi, 1)
            self.assertEqual(put_dosyalar, ["b.py"])


if __name__ == "__main__":
    unittest.main()

