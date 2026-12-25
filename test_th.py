"""
Faz 2 (Tahsilat) akış testi — ŞABLONSUZ mimari; gerçek TOKBYS yerine sahte sayfa (sahte_fis.py) ile.
Çalıştırma:  py -m unittest test_th -v
"""
import tempfile
import threading
import unittest
from decimal import Decimal
from pathlib import Path

import browser as b
from ayarlar import Ayarlar, DESTEK_EPOSTA, ctk_tema_modu, son_islem_kaydet
from parser import Kayit, tl
from sahte_fis import SahteFis


def girdi(n, baslangic=1):
    sonuc = []
    for i in range(baslangic, baslangic + n):
        k = Kayit(sira=i, islem_tarihi="06.10.2026", uye_must_no=f"{i:08d}", ad_soyad=f"ORTAK {i}",
                  kp_no=f"0181-KP{i:06d}", tutar=Decimal(f"{1000 + i * 7}.{i % 100:02d}"), txn="KPGK")
        dh = b.DetayHesap(ID=f"ID{i}", KOD=f"{i:06d}", ACIKLAMA=f"ORTAK {i}")
        sonuc.append((k, dh))
    return sonuc


def calistir(sahte, n, oto=False, durdur=None, olaylar=None, ayar=None):
    g = girdi(n)
    toplam = sum((k.tutar for k, _ in g), Decimal("0.00"))
    motor = b.TahsilatMotoru(sahte, [], lambda m: None, durdur or threading.Event(),
                             (lambda *o: olaylar.append(o)) if olaylar is not None else None, ayar=ayar)
    return motor.calistir(g, "06.10.2026", toplam, oto), g, toplam


class TestTahsilat(unittest.TestCase):
    def _kontrol_son_fis(self, sahte, g, toplam, oto, borc="91101", alacak="91001", aciklama="TH."):
        rows = [r for r in sahte.rows if r["hesapid"]] if not oto else sahte.kayitli[-1]["rows"]
        self.assertEqual(len(rows), 2 * len(g))
        for i, (k, dh) in enumerate(g):
            br, al = rows[2 * i], rows[2 * i + 1]
            self.assertEqual((br["hesapno"], br["detayno"], br["borc"], br["alacak"], br["aciklama"]),
                             (borc, dh.KOD, tl(k.tutar), "0,00", aciklama))
            self.assertEqual((al["hesapno"], al["detayno"], al["alacak"], al["borc"], al["aciklama"]),
                             (alacak, dh.KOD, tl(k.tutar), "0,00", aciklama))
        self.assertEqual(sum((b.tr_decimal(r["borc"]) for r in rows), Decimal("0")), toplam)

    def test_sablon_yok_hesaplar_bir_kez_cozulur(self):
        s = SahteFis()
        sonuc, g, toplam = calistir(s, 8)
        self.assertEqual((sonuc.yazilan, sonuc.ara_kayit, sonuc.kaydedildi), (8, 0, False))
        self.assertIn("Kaydet'e basabilirsiniz", sonuc.mesaj)
        self.assertEqual(s.kayitli, [])                      # güvenli test modu: kaydedilmedi
        self.assertEqual(s.aciklama, "06/10/2026 TH.")
        self.assertEqual(s.cozulen, [["91101", "91001"]])    # hesap bilgisi yalnızca 1 kez çekildi
        self.assertFalse([r for r in s.rows if not r["hesapid"]])   # boş satır kalmadı
        self._kontrol_son_fis(s, g, toplam, False)

    def test_coklu_dekont_ayni_ortak_coklu_kayit_sirayla_yazilir(self):
        s = SahteFis()
        # Aynı ortağa ait 2 ayrı dekont satırı
        dh = b.DetayHesap(ID="ID1", KOD="000001", ACIKLAMA="ORTAK 1")
        k1 = Kayit(sira=1, islem_tarihi="06.10.2026", uye_must_no="00000001", ad_soyad="ORTAK 1",
                   kp_no="0181-KP000001", tutar=Decimal("500.00"), txn="KPGK")
        k2 = Kayit(sira=2, islem_tarihi="06.10.2026", uye_must_no="00000001", ad_soyad="ORTAK 1",
                   kp_no="0181-KP000002", tutar=Decimal("750.00"), txn="KPGK")
        g = [(k1, dh), (k2, dh)]
        toplam = Decimal("1250.00")
        motor = b.TahsilatMotoru(s, [], lambda m: None, threading.Event(), None)
        sonuc = motor.calistir(g, "06.10.2026", toplam, oto_kaydet=False)
        self.assertEqual(sonuc.yazilan, 2)
        self._kontrol_son_fis(s, g, toplam, False)

    def test_coklu_dekont_farkli_gunler_en_kucuk_gunu_secer(self):
        s = SahteFis()
        dh1 = b.DetayHesap(ID="ID1", KOD="000001", ACIKLAMA="ORTAK 1")
        dh2 = b.DetayHesap(ID="ID2", KOD="000002", ACIKLAMA="ORTAK 2")
        dh3 = b.DetayHesap(ID="ID3", KOD="000003", ACIKLAMA="ORTAK 3")
        k1 = Kayit(sira=1, islem_tarihi="25.10.2026", uye_must_no="00000001", ad_soyad="ORTAK 1",
                   kp_no="0181-KP000001", tutar=Decimal("500.00"), txn="KPGK")
        k2 = Kayit(sira=2, islem_tarihi="23.10.2026", uye_must_no="00000002", ad_soyad="ORTAK 2",
                   kp_no="0181-KP000002", tutar=Decimal("600.00"), txn="KPGK")
        k3 = Kayit(sira=3, islem_tarihi="24.10.2026", uye_must_no="00000003", ad_soyad="ORTAK 3",
                   kp_no="0181-KP000003", tutar=Decimal("700.00"), txn="KPGK")
        g = [(k1, dh1), (k2, dh2), (k3, dh3)]
        toplam = Decimal("1800.00")
        ayar = Ayarlar(coklu_dekont_modu=True)
        motor = b.TahsilatMotoru(s, [], lambda m: None, threading.Event(), None, ayar=ayar)
        sonuc = motor.calistir(g, "25.10.2026", toplam, oto_kaydet=False)
        self.assertEqual(sonuc.yazilan, 3)
        self.assertEqual(motor._tarih, "23.10.2026")
        self.assertEqual(s.aciklama, "23/10/2026 TH.")

    def test_60_kisi_tek_fis_ara_kayit_yok(self):
        s = SahteFis()
        sonuc, g, toplam = calistir(s, 60)
        self.assertEqual((sonuc.yazilan, sonuc.ara_kayit), (60, 0))
        self.assertEqual(s.mod, "Yeni")
        self.assertEqual(s.kayitli, [])
        self._kontrol_son_fis(s, g, toplam, False)

    def test_otomatik_kaydet_tek_fis(self):
        s = SahteFis()
        sonuc, g, toplam = calistir(s, 30, oto=True)
        self.assertTrue(sonuc.kaydedildi)
        self.assertEqual(len(s.kayitli), 1)
        self.assertEqual(s.kayitli[0]["aciklama"], "06/10/2026 TH.")
        self.assertEqual(len(s.kayitli[0]["rows"]), 60)
        self._kontrol_son_fis(s, g, toplam, True)

    def test_parcali_kayit_ayari(self):
        s = SahteFis()
        sonuc, g, toplam = calistir(s, 58, ayar=Ayarlar(parca_kisi=25))
        self.assertEqual((sonuc.yazilan, sonuc.ara_kayit), (58, 2))
        self.assertEqual(s.mod, "Guncelleme")
        self.assertEqual(s.aciklama, "06/10/2026 TH.")
        self.assertEqual(len(s.kayitli), 1)
        self.assertEqual(s.kayitli[0]["aciklama"], "06/10/2026 TH.")
        self.assertEqual(len(s.kayitli[0]["rows"]), 100)     # ilk iki parça (50 kişi) kaydedildi
        self.assertFalse([r for r in s.rows if not r["hesapid"]])
        self._kontrol_son_fis(s, g, toplam, False)

    def test_fis_aciklamasi_sonunda_yeniden_yazilir(self):
        s = SahteFis()
        s.hook = lambda sahte: setattr(sahte, "aciklama", "SIFIRLANDI") if sum(1 for r in sahte.rows if r["detayid"]) >= 4 else None
        calistir(s, 5)
        self.assertEqual(s.aciklama, "06/10/2026 TH.")

    def test_ozel_hesap_kodlari_ve_aciklama(self):
        s = SahteFis()
        ayar = Ayarlar(th_borc="912.05", th_alacak="913.07", th_aciklama="TAHSILAT")
        sonuc, g, toplam = calistir(s, 5, ayar=ayar)
        self.assertEqual(s.cozulen, [["91205", "91307"]])
        self._kontrol_son_fis(s, g, toplam, False, borc="91205", alacak="91307", aciklama="TAHSILAT")

    def test_hesap_bulunamazsa_durur(self):
        s = SahteFis(eksik_hesaplar={"91001"})
        with self.assertRaises(b.TahsilatHatasi) as cm:
            calistir(s, 5)
        self.assertIn("Hesap planında '910.01' hesabı bulunamadı", str(cm.exception))
        self.assertFalse([r for r in s.rows if r["detayid"]])

    def test_durum_olaylari(self):
        olaylar = []
        calistir(SahteFis(), 30, olaylar=olaylar)
        yazildi = [o for o in olaylar if o[0] == "th_durum" and o[2] == "Yazıldı"]
        self.assertEqual(len(yazildi), 30)

    def test_acil_durdur(self):
        durdur = threading.Event()
        s = SahteFis()
        s.hook = lambda sahte: durdur.set() if sum(1 for r in sahte.rows if r["detayid"]) >= 12 else None
        sonuc, g, toplam = calistir(s, 30, durdur=durdur)
        self.assertTrue(sonuc.durduruldu)
        self.assertLess(sonuc.yazilan, 30)
        self.assertEqual(s.kayitli, [])

    def test_hatali_satir_dogrulamada_durur(self):
        with self.assertRaises(b.TahsilatHatasi) as cm:
            calistir(SahteFis(bozuk_tutar=True), 5)
        self.assertIn("doğrulanamadı", str(cm.exception))

    def test_yeni_degil_ekran_reddedilir(self):
        s = SahteFis()
        s.mod = "Guncelleme"
        with self.assertRaises(b.TahsilatHatasi):
            calistir(s, 5)

    def test_dolu_satirli_yeni_fis_reddedilir(self):
        s = SahteFis()
        s.rows[0].update(hesapid="HX", hesapno="10201002")
        with self.assertRaises(b.TahsilatHatasi) as cm:
            calistir(s, 5)
        self.assertIn("hesap girilmiş satırlar", str(cm.exception))

    def test_oto_sablon_varsayilan_kapali(self):
        s = SahteFis()
        ayar = Ayarlar()
        self.assertFalse(ayar.oto_sablon_kaydet)
        sonuc, _, _ = calistir(s, 3, oto=True, ayar=ayar)
        self.assertTrue(sonuc.kaydedildi)
        self.assertFalse(sonuc.sablon_kaydedildi)
        self.assertEqual(s.sablonlar, [])

    def test_oto_kaydet_sonrasi_oto_sablon_kaydeder(self):
        s = SahteFis()
        ayar = Ayarlar(oto_sablon_kaydet=True)
        sonuc, _, _ = calistir(s, 3, oto=True, ayar=ayar)
        self.assertTrue(sonuc.kaydedildi)
        self.assertTrue(sonuc.sablon_kaydedildi)
        self.assertTrue(sonuc.fis_silindi)
        self.assertEqual(sonuc.sablon_adi, "06/10/2026 TH.")
        self.assertEqual(len(s.sablonlar), 1)
        self.assertEqual(s.sablonlar[0]["ad"], "06/10/2026 TH.")
        self.assertEqual(s.sablonlar[0]["satir"], 6)
        self.assertEqual(s.kayitli, [])
        self.assertEqual(len(s.silinen_fisler), 1)
        self.assertEqual(s.mod, "Yeni")


class TestAyarlar(unittest.TestCase):
    def test_varsayilanlar_kaydet_yukle(self):
        with tempfile.TemporaryDirectory() as t:
            yol = Path(t) / "ayarlar.json"
            a = Ayarlar.yukle(yol)                       # dosya yok -> varsayılan
            self.assertEqual((a.th_borc, a.th_alacak, a.th_aciklama), ("911.01", "910.01", "TH."))
            self.assertEqual((a.kom_banka, a.kom_banka_detay, a.kom_gelir, a.kom_aciklama),
                             ("102.01.002", "4", "600.01", "KOM."))
            a.th_borc, a.kom_gelir, a.parca_kisi = "912.01", "601.02", 20
            self.assertEqual(a.tema, "acik")
            self.assertEqual(ctk_tema_modu(a.tema), "Light")
            a.tema = "koyu"
            a.kaydet(yol)
            y = Ayarlar.yukle(yol)
            self.assertEqual((y.th_borc, y.kom_gelir, y.parca_kisi, y.tema), ("912.01", "601.02", 20, "koyu"))
            self.assertEqual(ctk_tema_modu(y.tema), "Dark")
            self.assertEqual(ctk_tema_modu("sistem"), "System")

    def test_gecersiz_kod_kaydedilmez(self):
        with tempfile.TemporaryDirectory() as t:
            with self.assertRaises(ValueError):
                Ayarlar(th_borc="abc").kaydet(Path(t) / "a.json")
            with self.assertRaises(ValueError):
                Ayarlar(kom_banka_detay="x").kaydet(Path(t) / "a.json")
            with self.assertRaises(ValueError):
                Ayarlar(tema="mavi").kaydet(Path(t) / "a.json")

    def test_son_islem_bilgisi_kaydedilir(self):
        with tempfile.TemporaryDirectory() as t:
            yol = Path(t) / "ayarlar.json"
            son_islem_kaydet("16/10/2026 TH. (53 Kişi - 13.11.2026 10:00)", yol=yol)
            y = Ayarlar.yukle(yol)
            self.assertEqual(y.son_islem_bilgisi, "16/10/2026 TH. (53 Kişi - 13.11.2026 10:00)")

    def test_coklu_dekont_ayarlari(self):
        with tempfile.TemporaryDirectory() as t:
            yol = Path(t) / "ayarlar.json"
            vars_a = Ayarlar()
            self.assertFalse(vars_a.coklu_dekont_modu)
            vars_a.coklu_dekont_modu = True
            vars_a.kaydet(yol)
            yuklenen = Ayarlar.yukle(yol)
            self.assertTrue(yuklenen.coklu_dekont_modu)

    def test_destek_eposta_sabiti(self):
        self.assertEqual(DESTEK_EPOSTA, "umutmtal319@gmail.com")


class TestYardimcilar(unittest.TestCase):
    def test_tr_decimal(self):
        self.assertEqual(b.tr_decimal("1.089.644,63"), Decimal("1089644.63"))
        self.assertEqual(b.tr_decimal("0,23"), Decimal("0.23"))
        self.assertEqual(b.tr_decimal(""), Decimal("0"))


class TestCokluDekontHalkbankYukle(unittest.TestCase):
    def _rapor_yaz(self, dizin: Path, dosya_adi: str, tarih_iso: str, tutar_str: str, ad: str) -> Path:
        from test_parser import BASLIK, satir
        yol = dizin / dosya_adi
        icerik = (
            BASLIK.format(sayfa=1)
            + satir(tarih_iso, "05061115", ad[:10], "0181-KP010195", "0.00", tutar_str, "KPGK",
                    f"0181 KP010195 5061115 {ad}")
            + f"X ŞB.        ŞUBE TOPLAMI :      0.00      {tutar_str}      {tutar_str} ALACAK\n"
        )
        yol.write_text(icerik, encoding="windows-1254")
        return yol

    def test_halkbank_txt_yukle_coklu_dekont_acik_ve_kapali(self):
        import app
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as d:
            dizin = Path(d)
            f1 = self._rapor_yaz(dizin, "25_ekim.txt", "2026-10-25", "100.00", "AHMET YILMAZ")
            f2 = self._rapor_yaz(dizin, "23_ekim.txt", "2026-10-23", "200.00", "MEHMET DEMIR")

            with patch.object(app, "OTURUM_DOSYASI", dizin / "oturum.json"), \
                 patch.object(app, "TASLAK_DOSYASI", dizin / "taslak.json"):

                # 1) Çoklu Dekont Modu KAPALI iken art arda yükleme: Tablo sıfırlanır, son yüklenen kalır
                u = app.Uygulama()
                try:
                    u.update()
                    u.withdraw()
                    u.ayar.coklu_dekont_modu = False

                    u._halkbank_dosya_yukle(f1)
                    self.assertEqual(len(u.kayitlar), 1)
                    self.assertEqual(u.kayitlar[0].tutar, Decimal("100.00"))

                    u._halkbank_dosya_yukle(f2)
                    self.assertEqual(len(u.kayitlar), 1)
                    self.assertEqual(u.kayitlar[0].tutar, Decimal("200.00"))
                    self.assertEqual(u.kayitlar[0].islem_tarihi, "23.10.2026")
                finally:
                    u.destroy()

                (dizin / "oturum.json").unlink(missing_ok=True)

                # 2) Çoklu Dekont Modu AÇIK iken art arda yükleme: Tablo sıfırlanmaz, yeni satırlar altına eklenir
                u2 = app.Uygulama()
                try:
                    u2.update()
                    u2.withdraw()
                    u2.ayar.coklu_dekont_modu = True

                    u2._halkbank_dosya_yukle(f1)
                    self.assertEqual(len(u2.kayitlar), 1)
                    self.assertEqual(u2.kayitlar[0].sira, 1)

                    u2._halkbank_dosya_yukle(f2)
                    self.assertEqual(len(u2.kayitlar), 2)
                    self.assertEqual(u2.kayitlar[0].sira, 1)
                    self.assertEqual(u2.kayitlar[1].sira, 2)
                    self.assertEqual(u2.kayitlar[0].tutar, Decimal("100.00"))
                    self.assertEqual(u2.kayitlar[1].tutar, Decimal("200.00"))
                    self.assertEqual(u2.rapor_sonucu.sube_toplami_tahsilat, Decimal("300.00"))

                    # Eşleştirme yap ve Tahsilat başlatmayı test et: en küçük gün (23) seçilmeli
                    dh1 = b.DetayHesap("ID1", "0031", "AHMET")
                    dh2 = b.DetayHesap("ID2", "0032", "MEHMET")
                    u2.ortaklar = {
                        1: b.OrtakSonucu(b.DURUM_BULUNDU, secilen=dh1),
                        2: b.OrtakSonucu(b.DURUM_BULUNDU, secilen=dh2),
                    }
                    with patch.object(app.OzelMesajKutusu, "soru", return_value=True), \
                         patch.object(u2, "_komut") as komut_mock:
                        u2._th_baslat()
                        komut_mock.assert_called_once()
                        c_ad, c_girdiler, c_tarih, c_toplam, *_ = komut_mock.call_args[0]
                        self.assertEqual(c_ad, "th")
                        self.assertEqual(len(c_girdiler), 2)
                        self.assertEqual(c_tarih, "23.10.2026")  # 25 ve 23 arasından en küçük gün seçildi
                        self.assertEqual(c_toplam, Decimal("300.00"))
                finally:
                    u2.destroy()

    def test_saglama_hatasinda_evet_ile_devam_edilir(self):
        import app
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as d:
            dizin = Path(d)
            f1 = self._rapor_yaz(dizin, "hatali.txt", "2026-10-31", "100.00", "AHMET YILMAZ")
            with patch.object(app, "OTURUM_DOSYASI", dizin / "oturum.json"), \
                 patch.object(app, "TASLAK_DOSYASI", dizin / "taslak.json"):
                u = app.Uygulama()
                try:
                    u.update()
                    u.withdraw()
                    u._halkbank_dosya_yukle(f1)
                    # Sağlama hatasını simüle et (eksik şube toplamı / ayrıştırılamayan satır)
                    u.rapor_sonucu.sagl_tamam = False
                    u.rapor_sonucu.uyarilar = ["ŞUBE TOPLAMI satırı bulunamadı!"]
                    u.rapor_sonucu.sube_toplami_tahsilat = Decimal("0.00")
                    u.ortaklar = {
                        1: b.OrtakSonucu(b.DURUM_BULUNDU, secilen=b.DetayHesap("ID1", "0031", "AHMET")),
                    }

                    # Hayır seçilirse başlatılmaz
                    with patch.object(app.OzelMesajKutusu, "soru", return_value=False), \
                         patch.object(u, "_komut") as komut_mock:
                        u._th_baslat()
                        komut_mock.assert_not_called()

                    # Evet seçilirse sağlama ve toplam uyuşmazlığına takılmadan başlatılır
                    sorulan_basliklar = []
                    def _evet(parent, baslik, mesaj, **kwargs):
                        sorulan_basliklar.append(baslik)
                        return True

                    with patch.object(app.OzelMesajKutusu, "soru", side_effect=_evet), \
                         patch.object(u, "_komut") as komut_mock:
                        u._th_baslat()
                        self.assertIn("Sağlama Hatası", sorulan_basliklar)
                        self.assertIn("Tahsilat Fişi", sorulan_basliklar)
                        self.assertNotIn("Toplam Uyuşmazlığı", sorulan_basliklar)
                        komut_mock.assert_called_once()
                        self.assertEqual(komut_mock.call_args[0][0], "th")
                finally:
                    u._kapaniyor = True
                    u._anim_iptal()
                    u.isci.durdur.set()
                    u.isci.gonder("cikis")
                    u.isci.join(timeout=2)
                    u.destroy()

    def test_gun_secici_20_gun_butonlar_gorunur(self):
        import app
        import parser as p
        import customtkinter as ctk
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as d:
            dizin = Path(d)
            with patch.object(app, "OTURUM_DOSYASI", dizin / "oturum.json"), \
                 patch.object(app, "TASLAK_DOSYASI", dizin / "taslak.json"):
                u = app.Uygulama()
                try:
                    u.update()
                    u.withdraw()
                    gunler = [f"{i:02d}.10.2026" for i in range(1, 21)]
                    kayitlar = [
                        p.Kayit(i, g, f"10000{i}", f"Üye {i}", f"KP{i}", Decimal("100.00"))
                        for i, g in enumerate(gunler, start=1)
                    ]
                    sonuc = p.RaporSonucu(kayitlar=kayitlar, sagl_tamam=True)

                    with patch.object(ctk.CTkToplevel, "wait_window") as wait_mock:
                        def _kontrol():
                            pen = [w for w in u.winfo_children() if isinstance(w, ctk.CTkToplevel)][-1]
                            pen.update()
                            def _butonlar(w):
                                res = []
                                for ch in w.winfo_children():
                                    if isinstance(ch, ctk.CTkButton):
                                        res.append(ch)
                                    res.extend(_butonlar(ch))
                                return res
                            btns = {btn.cget("text"): btn for btn in _butonlar(pen)}
                            self.assertIn("Yükle", btns)
                            self.assertIn("İptal", btns)
                            self.assertIn("Tümünü Seç/Bırak", btns)
                            pen_yuk = pen.winfo_height()
                            for ad in ("Yükle", "İptal", "Tümünü Seç/Bırak"):
                                b_w = btns[ad]
                                alt_y = b_w.winfo_rooty() - pen.winfo_rooty() + b_w.winfo_height()
                                self.assertGreater(b_w.winfo_height(), 0)
                                self.assertLessEqual(alt_y, pen_yuk + 2)
                            btns["Yükle"].invoke()
                        wait_mock.side_effect = _kontrol
                        secilen = u._gun_secici_penceresi(sonuc, gunler)
                    self.assertEqual(secilen, gunler)
                finally:
                    u._kapaniyor = True
                    u._anim_iptal()
                    u.isci.durdur.set()
                    u.isci.gonder("cikis")
                    u.isci.join(timeout=2)
                    u.destroy()


if __name__ == "__main__":
    unittest.main()
