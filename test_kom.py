"""
Faz 3 (Komisyon - KOM) akış testi — ŞABLONSUZ mimari; sahte sayfa (sahte_fis.py) ile.
Çalıştırma:  py -m unittest test_kom -v
"""
import tempfile
import threading
import unittest
from decimal import Decimal
from pathlib import Path

import browser as b
import parser as p
from ayarlar import Ayarlar
from parser import Kayit, tl
from sahte_fis import SahteFis


def kom_girdi(n, ilk_tutar=None):
    sonuc = []
    for i in range(1, n + 1):
        t = ilk_tutar if (i == 1 and ilk_tutar is not None) else Decimal(f"{250 + i * 5}.{i % 100:02d}")
        k = Kayit(sira=i, islem_tarihi="06.10.2026", uye_must_no="", ad_soyad=f"ÜYE {i}",
                  kp_no="", tutar=t, txn="KOM", ortak_kodu=f"{i:06d}")
        dh = b.DetayHesap(ID=f"ID{i}", KOD=f"{i:06d}", ACIKLAMA=f"ÜYE {i}")
        sonuc.append((k, dh))
    return sonuc


def calistir_kom(sahte, n, oto=False, durdur=None, olaylar=None, ilk_tutar=None, ayar=None):
    g = kom_girdi(n, ilk_tutar=ilk_tutar)
    toplam = sum((k.tutar for k, _ in g), Decimal("0.00"))
    motor = b.KomisyonMotoru(
        sahte, [], lambda m: None, durdur or threading.Event(),
        (lambda *o: olaylar.append(o)) if olaylar is not None else None, ayar=ayar,
    )
    return motor.calistir(g, "06.10.2026", toplam, oto), g, toplam


class TestKomisyonOtomasyonu(unittest.TestCase):
    def _kontrol_son_fis(self, sahte, g, toplam, oto, banka="10201002", gelir="60001", aciklama="KOM."):
        rows = [r for r in sahte.rows if r["hesapid"]] if not oto else sahte.kayitli[-1]["rows"]
        self.assertEqual(len(rows), len(g) + 1)              # 1 banka + N gelir satırı
        self.assertEqual(
            (rows[0]["hesapno"], rows[0]["detayno"], rows[0]["borc"], rows[0]["alacak"], rows[0]["aciklama"]),
            (banka, "004", tl(toplam), "0,00", aciklama))
        for i, (k, dh) in enumerate(g):
            kom = rows[i + 1]
            self.assertEqual((kom["hesapno"], kom["detayno"], kom["alacak"], kom["borc"], kom["aciklama"]),
                             (gelir, dh.KOD, tl(k.tutar), "0,00", aciklama))
        self.assertEqual(sum((b.tr_decimal(r["alacak"]) for r in rows[1:]), Decimal("0")), toplam)

    def test_8_kisi_sablonsuz_bakiye_bankaya_aktarilir(self):
        s = SahteFis(kimlik="KOM")
        sonuc, g, toplam = calistir_kom(s, 8)
        self.assertEqual((sonuc.yazilan, sonuc.ara_kayit, sonuc.kaydedildi), (8, 0, False))
        self.assertEqual(s.aciklama, "06/10/2026 KOM.")
        self.assertEqual(s.cozulen, [["10201002", "60001"]])
        self.assertEqual(s.kayitli, [])
        self.assertFalse([r for r in s.rows if not r["hesapid"]])
        self._kontrol_son_fis(s, g, toplam, False)

    def test_ilk_uye_tutari_1_tl_olsa_bile_dogru_yazilir(self):
        s = SahteFis(kimlik="KOM")
        sonuc, g, toplam = calistir_kom(s, 3, ilk_tutar=Decimal("1.00"))
        self.assertEqual(sonuc.yazilan, 3)
        self._kontrol_son_fis(s, g, toplam, False)

    def test_60_kisi_tek_fis_ara_kayit_yok(self):
        s = SahteFis(kimlik="KOM")
        sonuc, g, toplam = calistir_kom(s, 60)
        self.assertEqual((sonuc.yazilan, sonuc.ara_kayit), (60, 0))
        self.assertEqual(s.mod, "Yeni")
        self._kontrol_son_fis(s, g, toplam, False)

    def test_parcali_kayit_ayari_tek_banka_satiri(self):
        s = SahteFis(kimlik="KOM")
        sonuc, g, toplam = calistir_kom(s, 55, ayar=Ayarlar(parca_kisi=25))
        self.assertEqual((sonuc.yazilan, sonuc.ara_kayit), (55, 2))
        self.assertEqual(s.mod, "Guncelleme")
        self.assertEqual(s.aciklama, "06/10/2026 KOM.")
        self.assertEqual(s.kayitli[0]["aciklama"], "06/10/2026 KOM.")
        self.assertEqual(len(s.kayitli[0]["rows"]), 51)      # 1 banka + 50 üye (2 ara kayıt)
        self.assertEqual(len([r for r in s.rows if r["hesapno"] == "10201002"]), 1)
        self._kontrol_son_fis(s, g, toplam, False)

    def test_komisyon_coklu_dekont_farkli_gunler_en_kucuk_gunu_secer(self):
        s = SahteFis(kimlik="KOM")
        dh1 = b.DetayHesap(ID="ID1", KOD="000001", ACIKLAMA="ORTAK 1")
        dh2 = b.DetayHesap(ID="ID2", KOD="000002", ACIKLAMA="ORTAK 2")
        dh3 = b.DetayHesap(ID="ID3", KOD="000003", ACIKLAMA="ORTAK 3")
        k1 = p.Kayit(sira=1, islem_tarihi="25.10.2026", uye_must_no="00000001", ad_soyad="ORTAK 1",
                     kp_no="KP1", tutar=Decimal("50.00"), txn="KOM")
        k2 = p.Kayit(sira=2, islem_tarihi="23.10.2026", uye_must_no="00000002", ad_soyad="ORTAK 2",
                     kp_no="KP2", tutar=Decimal("60.00"), txn="KOM")
        k3 = p.Kayit(sira=3, islem_tarihi="24.10.2026", uye_must_no="00000003", ad_soyad="ORTAK 3",
                     kp_no="KP3", tutar=Decimal("70.00"), txn="KOM")
        g = [(k1, dh1), (k2, dh2), (k3, dh3)]
        toplam = Decimal("180.00")
        ayar = Ayarlar(coklu_dekont_modu=True)
        motor = b.KomisyonMotoru(s, [], lambda m: None, threading.Event(), None, ayar=ayar)
        sonuc = motor.calistir(g, "25.10.2026", toplam, oto_kaydet=False)
        self.assertEqual(sonuc.yazilan, 3)
        self.assertEqual(motor._tarih, "23.10.2026")
        self.assertEqual(s.aciklama, "23/10/2026 KOM.")

    def test_otomatik_kaydet(self):
        s = SahteFis(kimlik="KOM")
        sonuc, g, toplam = calistir_kom(s, 28, oto=True)
        self.assertTrue(sonuc.kaydedildi)
        self.assertEqual(s.kayitli[-1]["aciklama"], "06/10/2026 KOM.")
        self.assertEqual(len(s.kayitli[-1]["rows"]), 29)
        self._kontrol_son_fis(s, g, toplam, True)

    def test_fis_aciklamasi_format_ve_son_dogrulama(self):
        self.assertEqual(b.fis_aciklama_metni("16.10.2026", "TH"), "16/10/2026 TH.")
        self.assertEqual(b.fis_aciklama_metni("16.10.2026", "KOM"), "16/10/2026 KOM.")
        s = SahteFis(kimlik="KOM")
        s.hook = lambda sahte: setattr(sahte, "aciklama", "SILINDI") if sum(1 for r in sahte.rows if r["hesapno"] == "60001") >= 3 else None
        calistir_kom(s, 4)
        self.assertEqual(s.aciklama, "06/10/2026 KOM.")

    def test_ozel_hesap_kodlari(self):
        s = SahteFis(kimlik="KOM")
        ayar = Ayarlar(kom_banka="102.01.005", kom_gelir="601.02", kom_aciklama="KOMISYON")
        sonuc, g, toplam = calistir_kom(s, 4, ayar=ayar)
        self.assertEqual(s.cozulen, [["10201005", "60102"]])
        self._kontrol_son_fis(s, g, toplam, False, banka="10201005", gelir="60102", aciklama="KOMISYON")

    def test_hesap_bulunamazsa_durur(self):
        s = SahteFis(kimlik="KOM", eksik_hesaplar={"60001"})
        with self.assertRaises(b.TahsilatHatasi) as cm:
            calistir_kom(s, 3)
        self.assertIn("Hesap planında '600.01' hesabı bulunamadı", str(cm.exception))

    def test_acil_durdur(self):
        durdur = threading.Event()
        s = SahteFis(kimlik="KOM")
        s.hook = lambda sahte: (durdur.set() if sum(1 for r in sahte.rows if r["hesapno"] == "60001") >= 5 else None)
        sonuc, _, _ = calistir_kom(s, 20, durdur=durdur)
        self.assertTrue(sonuc.durduruldu)
        self.assertLess(sonuc.yazilan, 20)
        self.assertEqual(s.kayitli, [])

    def test_hatali_satir_dogrulamada_durur(self):
        with self.assertRaises(b.TahsilatHatasi) as cm:
            calistir_kom(SahteFis(kimlik="KOM", bozuk_tutar=True), 3)
        self.assertIn("doğrulanamadı", str(cm.exception))

    def test_kom_oto_sablon_kaydeder(self):
        s = SahteFis(kimlik="KOM")
        ayar = Ayarlar(oto_sablon_kaydet=True)
        sonuc, _, _ = calistir_kom(s, 4, oto=True, ayar=ayar)
        self.assertTrue(sonuc.kaydedildi)
        self.assertTrue(sonuc.sablon_kaydedildi)
        self.assertTrue(sonuc.fis_silindi)
        self.assertEqual(sonuc.sablon_adi, "06/10/2026 KOM.")
        self.assertEqual(len(s.sablonlar), 1)
        self.assertEqual(s.sablonlar[0]["ad"], "06/10/2026 KOM.")
        self.assertEqual(s.sablonlar[0]["satir"], 5)
        self.assertEqual(s.kayitli, [])
        self.assertEqual(len(s.silinen_fisler), 1)
        self.assertEqual(s.mod, "Yeni")

    def test_manuel_liste_bosluklu_ve_4_haneli_kod(self):
        kayitlar = p.oku_manuel_liste(
            "31 1250\n0045 750,50\n007133:96,87\n05061606 500\n05061606 ERDAL ALP 900,25", "06.10.2026"
        )
        self.assertEqual(len(kayitlar), 5)
        self.assertEqual((kayitlar[0].ortak_kodu, kayitlar[0].tutar), ("000031", Decimal("1250.00")))
        self.assertEqual((kayitlar[1].ortak_kodu, kayitlar[1].tutar), ("000045", Decimal("750.50")))
        self.assertEqual((kayitlar[2].ortak_kodu, kayitlar[2].tutar), ("007133", Decimal("96.87")))
        self.assertEqual((kayitlar[3].uye_must_no, kayitlar[3].ortak_kodu), ("05061606", ""))
        self.assertEqual((kayitlar[4].uye_must_no, kayitlar[4].ad_soyad, kayitlar[4].tutar),
                         ("05061606", "ERDAL ALP", Decimal("900.25")))


class TestKomisyonKalkanlari(unittest.TestCase):
    def test_taslak_kaydet_yukle_ve_sil(self):
        import tempfile
        from pathlib import Path
        import app

        with tempfile.TemporaryDirectory() as d:
            yol = Path(d) / "son_komisyon_taslak.json"
            satirlar = p.oku_manuel_liste("4884 1250\n0031 750,50", "06.10.2026")
            satirlar[0].ad_soyad = "ABUZER AKDAĞ"
            dh1 = b.DetayHesap(ID="991", KOD="004884", ACIKLAMA="ABUZER AKDAĞ")
            ortaklar = {1: b.OrtakSonucu(b.DURUM_BULUNDU, "kod", dh1, [dh1])}
            app.taslak_kaydet(satirlar, "06.10.2026", "2.000,50", ortaklar, yol=yol)
            self.assertTrue(yol.exists())

            yuklenen = app.taslak_yukle(yol=yol)
            self.assertIsNotNone(yuklenen)
            y_satirlar, y_tarih, y_kagit, y_dh = yuklenen
            self.assertEqual(y_tarih, "06.10.2026")
            self.assertEqual(y_kagit, "2.000,50")
            self.assertEqual(len(y_satirlar), 2)
            self.assertEqual((y_satirlar[0].ortak_kodu, y_satirlar[0].ad_soyad, y_satirlar[0].tutar),
                             ("004884", "ABUZER AKDAĞ", Decimal("1250.00")))
            self.assertEqual(y_dh[1].ACIKLAMA, "ABUZER AKDAĞ")

            app.taslak_sil(yol=yol)
            self.assertFalse(yol.exists())

    def test_onbellek_isim_onizleme(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as d:
            ek = b.EslesmeKaydi(Path(d) / "ortak_eslesme.json")
            dh = b.DetayHesap(ID="555", KOD="004884", ACIKLAMA="ABUZER AKDAĞ")
            ek.onbellek_kaydet(12, dh, must_no="05061606")
            # 4 haneli kodla (4884) veya 6 haneli kodla (004884) veya müşteri no ile anında bulunmalı
            for aranan in ("4884", "004884", "05061606", "5061606"):
                bulunan = ek.onbellek_al(aranan, firma_id=12)
                self.assertIsNotNone(bulunan, f"Bulunamadı: {aranan}")
                self.assertEqual((bulunan.KOD, bulunan.ACIKLAMA), ("004884", "ABUZER AKDAĞ"))
            # Kayıtsız kod None dönmeli
            self.assertIsNone(ek.onbellek_al("9999", firma_id=12))

    def test_kagit_dip_toplami_ve_fark_hesabi(self):
        import app

        satirlar = p.oku_manuel_liste("4884 1250\n0031 750,50", "06.10.2026")
        metin_esit, stil_esit = app.kagit_fark_hesapla(satirlar, "2.000,50")
        self.assertIn("TOPLAM EŞLEŞTİ", metin_esit)
        self.assertEqual(stil_esit, "SaglamaOk.TLabel")

        metin_fark, stil_fark = app.kagit_fark_hesapla(satirlar, "2.500,50")
        self.assertIn("500,00", metin_fark)
        self.assertEqual(stil_fark, "SaglamaHata.TLabel")

    def test_mukerrer_kod_ve_asiri_tutar_kontrolu(self):
        import app

        k1 = p._komisyon_kaydi(1, ortak_kodu="4884", tutar="1250", tarih="06.10.2026")
        k2 = p._komisyon_kaydi(2, ortak_kodu="004884", tutar="30000", tarih="06.10.2026")
        self.assertEqual(app._kod_anahtari(k1), app._kod_anahtari(k2))
        self.assertGreater(k2.tutar, app.KOMISYON_ASIRI_TUTAR_ESIK)

    def test_oturum_cik_gir_hafizasi(self):
        import tempfile
        from pathlib import Path
        import app

        with tempfile.TemporaryDirectory() as d:
            yol = Path(d) / "son_oturum.json"
            satirlar = p.oku_manuel_liste("007133:96,87\n007486:171,87", "06.10.2026")
            dh1 = b.DetayHesap(ID="101", KOD="007133", ACIKLAMA="ORTAK BİR")
            ortaklar = {1: b.OrtakSonucu(b.DURUM_BULUNDU, "kod", dh1, [dh1])}
            th_durum = {1: ("Yazıldı", "ok")}
            app.oturum_kaydet(
                satirlar, "KOM", "KOM · komisyon listesi (2 kayıt)",
                ortaklar=ortaklar, th_durum=th_durum, kagit_toplam="268,74", yol=yol,
            )
            self.assertTrue(yol.exists())

            yuk = app.oturum_yukle(yol=yol)
            self.assertIsNotNone(yuk)
            self.assertEqual(yuk["mod"], "KOM")
            self.assertEqual(yuk["kagit_toplam"], "268,74")
            self.assertEqual(len(yuk["kayitlar"]), 2)
            self.assertEqual(yuk["ortaklar"][1].secilen.ACIKLAMA, "ORTAK BİR")
            self.assertEqual(yuk["th_durum"][1], ("Yazıldı", "ok"))

            app.oturum_sil(yol=yol)
            self.assertFalse(yol.exists())

    def test_bos_taslak_dosyayi_siler(self):
        import tempfile
        from pathlib import Path
        import app

        with tempfile.TemporaryDirectory() as d:
            yol = Path(d) / "son_komisyon_taslak.json"
            satirlar = p.oku_manuel_liste("4884 1250", "06.10.2026")
            app.taslak_kaydet(satirlar, "06.10.2026", yol=yol)
            self.assertTrue(yol.exists())
            app.taslak_kaydet([], "06.10.2026", yol=yol)
            self.assertFalse(yol.exists())
            yol.write_text('{"tarih":"06.10.2026","satirlar":[]}', encoding="utf-8")
            self.assertIsNone(app.taslak_yukle(yol=yol))

    def test_silme_kaliciligi_ctrl_z_ve_pencere_duzeni(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        import app
        import ayarlar

        def _uyg_temizle(u):
            u._kapaniyor = True
            u._anim_iptal()
            u._oturumu_kaydet()
            u.isci.durdur.set()
            u.isci.gonder("cikis")
            u.isci.join(timeout=2)
            u.destroy()

        def _yeniden_acilis_simule(u):
            u.kayitlar = []
            u.mod = None
            u.rapor_sonucu = None
            u.ortaklar = {}
            u.th_durum = {}
            u._kagit_toplam_son = ""
            u.dosya_yazi.set("Henüz liste yüklenmedi")
            u._tabloyu_doldur(kaydet=False)
            u._oturum_baslangicta_yukle()

        with tempfile.TemporaryDirectory() as d:
            dp = Path(d)
            oturum_yol = dp / "son_oturum.json"
            taslak_yol = dp / "son_komisyon_taslak.json"
            ayar_yol = dp / "ayarlar.json"
            eslesme_yol = dp / "ortak_eslesme.json"

            with patch.object(app, "OTURUM_DOSYASI", oturum_yol), \
                 patch.object(app, "TASLAK_DOSYASI", taslak_yol), \
                 patch.object(ayarlar, "AYARLAR_DOSYASI", ayar_yol), \
                 patch.object(b, "ESLESME_DOSYASI", eslesme_yol), \
                 patch.object(app.OzelMesajKutusu, "soru", return_value=True):

                u = app.Uygulama()
                try:
                    u.update()
                    u.withdraw()
                    self.assertTrue(u.geometry().startswith("1160x700"))
                    self.assertNotEqual(u.state(), "zoomed")
                    self.assertLessEqual(u.winfo_reqwidth(), 1160)
                    self.assertLessEqual(u.winfo_reqheight(), 700)
                    self.assertEqual(app.RENK["zemin"], ("#F4F5F8", "#111318"))
                    self.assertEqual(app.RENK["kart"], ("#FFFFFF", "#1C2029"))
                    self.assertEqual(app.RENK["kenar"], ("#E6E8EF", "#2A303C"))
                    self.assertEqual(app.RENK["yazi"], ("#0F172A", "#F1F5F9"))
                    self.assertEqual(app.ctk.get_appearance_mode(), "Light")
                    u._tema_uygula("koyu")
                    self.assertEqual(app.ctk.get_appearance_mode(), "Dark")
                    u._tema_uygula("acik")
                    self.assertEqual(app.ctk.get_appearance_mode(), "Light")
                    self.assertTrue(bool(u.bind("<Control-z>")))
                    self.assertTrue(bool(u.bind("<Control-Z>")))

                    # 1) 3 satır yükle -> 1 satır sil -> kapat/açta silinen satır geri gelmemeli
                    satirlar = p.oku_manuel_liste("4884 100\n0031 200\n0077 300", "06.10.2026")
                    u._yeni_liste(satirlar, "KOM", "KOM | komisyon listesi (3 kayıt)")
                    self.assertTrue(oturum_yol.exists())
                    self.assertTrue(taslak_yol.exists())

                    u.tablo.selection_set("2")
                    u._secilileri_sil()
                    self.assertEqual([k.sira for k in u.kayitlar], [1, 2])
                    u._oturumu_kaydet()
                    _yeniden_acilis_simule(u)
                    self.assertEqual([k.sira for k in u.kayitlar], [1, 2])
                    self.assertEqual(u.tablo.get_children(), ("1", "2"))

                    # 2) Tüm listeyi temizle -> kapat/açta kesinlikle geri gelmemeli
                    u._ekrani_temizle()
                    self.assertEqual(u.kayitlar, [])
                    self.assertEqual(u.tablo.get_children(), ())
                    self.assertFalse(oturum_yol.exists())
                    self.assertFalse(taslak_yol.exists())
                    u._oturumu_kaydet()
                    _yeniden_acilis_simule(u)
                    self.assertEqual(u.kayitlar, [])
                    self.assertEqual(u.tablo.get_children(), ())
                    self.assertFalse(oturum_yol.exists())
                    self.assertFalse(taslak_yol.exists())

                    # 3) Ctrl+Z geri alma akışı: geri yükle ve diske anında kaydet -> yeniden açılışta kalıcı
                    u._geri_al()
                    self.assertEqual([k.sira for k in u.kayitlar], [1, 2])
                    self.assertEqual(u.tablo.get_children(), ("1", "2"))
                    self.assertTrue(oturum_yol.exists())
                    self.assertTrue(taslak_yol.exists())

                    u._geri_al()
                    self.assertEqual([k.sira for k in u.kayitlar], [1, 2, 3])
                    self.assertEqual(u.tablo.get_children(), ("1", "2", "3"))
                    _yeniden_acilis_simule(u)
                    self.assertEqual([k.sira for k in u.kayitlar], [1, 2, 3])
                finally:
                    _uyg_temizle(u)

    def test_tek_tikla_secim_kutusu_ve_temizlenen_liste_geri_gelmez(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        import app
        import ayarlar

        with tempfile.TemporaryDirectory() as d:
            dp = Path(d)
            oturum_yol = dp / "son_oturum.json"
            taslak_yol = dp / "son_komisyon_taslak.json"
            with patch.object(app, "OTURUM_DOSYASI", oturum_yol), \
                 patch.object(app, "TASLAK_DOSYASI", taslak_yol), \
                 patch.object(ayarlar, "AYARLAR_DOSYASI", dp / "ayarlar.json"), \
                 patch.object(b, "ESLESME_DOSYASI", dp / "ortak_eslesme.json"), \
                 patch.object(app.OzelMesajKutusu, "soru", return_value=True):
                u = app.Uygulama()
                try:
                    u.update()
                    u.withdraw()
                    satirlar = p.oku_manuel_liste("4884 100\n0031 200\n0077 300", "06.10.2026")
                    u._yeni_liste(satirlar, "KOM", "KOM | komisyon listesi (3 kayıt)")

                    # Ctrl'siz tek tıkla işaretleme: kutucuk ☑ olur, tekrar tıklayınca ☐ olur
                    class _Ev:
                        state = 0
                        x = 10
                        y = 10
                    with patch.object(u.tablo, "identify_region", return_value="cell"), \
                         patch.object(u.tablo, "identify_row", side_effect=["1", "3", "1"]):
                        self.assertEqual(u._tablo_tikla(_Ev()), "break")
                        self.assertEqual(u._tablo_tikla(_Ev()), "break")
                        self.assertEqual(set(u.tablo.selection()), {"1", "3"})
                        u._secim_gostergesi_guncelle()
                        self.assertEqual(u.tablo.set("1", "sec"), "☑")
                        self.assertEqual(u.tablo.set("2", "sec"), "☐")
                        self.assertEqual(u.btn_sec_sil.cget("text"), "Seçilileri Sil (2)")
                        u._tablo_tikla(_Ev())
                        self.assertEqual(set(u.tablo.selection()), {"3"})

                    # Üstteki kutucuk hepsini işaretler / kaldırır
                    u._tumunu_sec_veya_kaldir()
                    self.assertEqual(len(u.tablo.selection()), 3)
                    u._tumunu_sec_veya_kaldir()
                    self.assertEqual(len(u.tablo.selection()), 0)

                    # Listeyi temizle -> kapat -> yeniden aç: liste geri gelmemeli (TH modu da dahil)
                    u._yeni_liste(satirlar, "TH", "TH | test.txt")
                    self.assertTrue(oturum_yol.exists())
                    u._ekrani_temizle()
                    u._oturumu_kaydet()          # uygulama kapanırken yapılan kayıt
                    self.assertFalse(oturum_yol.exists())
                    self.assertFalse(taslak_yol.exists())
                    self.assertIsNone(app.oturum_yukle())
                    self.assertIsNone(app.taslak_yukle())
                finally:
                    u._kapaniyor = True
                    u._anim_iptal()
                    u.isci.durdur.set()
                    u.isci.gonder("cikis")
                    u.isci.join(timeout=2)
                    u.destroy()

    def test_komisyon_1000_tl_uyari_kalkani(self):
        from unittest.mock import patch, MagicMock
        import app
        import ayarlar

        # 1. parser.komisyon_yuksek_tutarli_kayitlar birim kontrolü
        k_normal = Kayit(1, "06.10.2026", "", "Ahmet", "", Decimal("750.00"), txn="KOM", ortak_kodu="0031")
        k_sinir = Kayit(2, "06.10.2026", "", "Mehmet", "", Decimal("1000.00"), txn="KOM", ortak_kodu="0032")
        k_yuksek = Kayit(3, "06.10.2026", "", "Ali", "", Decimal("1450.00"), txn="KOM", ortak_kodu="0033")
        k_atlanan = Kayit(4, "06.10.2026", "", "Veli", "", Decimal("2000.00"), txn="KOM", ortak_kodu="0034", atlandi=True)

        kayitlar = [k_normal, k_sinir, k_yuksek, k_atlanan]

        # 1.000 TL ve altı uyarısız geçer; sadece 1.000 TL üstü yakalanır
        yuksekler = p.komisyon_yuksek_tutarli_kayitlar(kayitlar, limit=1000.0)
        self.assertEqual([k.sira for k in yuksekler], [3])

        # Limit 0 girilirse uyarı kapalı olmalı (boş liste)
        self.assertEqual(p.komisyon_yuksek_tutarli_kayitlar(kayitlar, limit=0), [])

        # Limit 500 yapıldığında 500 TL üstü yakalanmalı
        self.assertEqual([k.sira for k in p.komisyon_yuksek_tutarli_kayitlar(kayitlar, limit=500)], [1, 2, 3])

        # 2. Ayarlar doğrulama kontrolü
        ayar = ayarlar.Ayarlar()
        self.assertEqual(ayar.komisyon_uyari_limiti, 1000.0)
        ayar.komisyon_uyari_limiti = 500.0
        ayar.dogrula()
        self.assertEqual(ayar.komisyon_uyari_limiti, 500.0)
        ayar.komisyon_uyari_limiti = -10
        with self.assertRaises(ValueError):
            ayar.dogrula()

        # 3. Arayüz akışı (_kom_baslat): 1000 TL üzeri satırda uyarı penceresi AÇILMAMALI
        with tempfile.TemporaryDirectory() as d:
            dp = Path(d)
            oturum_yol = dp / "son_oturum.json"
            taslak_yol = dp / "son_komisyon_taslak.json"
            ayar_yol = dp / "ayarlar.json"
            eslesme_yol = dp / "ortak_eslesme.json"

            def _uyg_temizle(u):
                u._kapaniyor = True
                u._anim_iptal()
                u.isci.durdur.set()
                u.isci.gonder("cikis")
                u.isci.join(timeout=2)
                u.destroy()

            with patch.object(app, "OTURUM_DOSYASI", oturum_yol), \
                 patch.object(app, "TASLAK_DOSYASI", taslak_yol), \
                 patch.object(ayarlar, "AYARLAR_DOSYASI", ayar_yol), \
                 patch.object(b, "ESLESME_DOSYASI", eslesme_yol):

                u = app.Uygulama()
                try:
                    u.update()
                    u.withdraw()

                    # Sahte eşleşmiş kayıtlar ekle
                    kom_satirlar = [
                        Kayit(1, "06.10.2026", "", "Ahmet", "", Decimal("500.00"), txn="KOM", ortak_kodu="0031"),
                        Kayit(2, "06.10.2026", "", "Ali", "", Decimal("1450.00"), txn="KOM", ortak_kodu="0032"),
                    ]
                    u._yeni_liste(kom_satirlar, "KOM", "KOM Test")
                    dh1 = b.DetayHesap("ID1", "0031", "Ahmet")
                    dh2 = b.DetayHesap("ID2", "0032", "Ali")
                    u.ortaklar = {
                        1: b.OrtakSonucu(b.DURUM_BULUNDU, secilen=dh1),
                        2: b.OrtakSonucu(b.DURUM_BULUNDU, secilen=dh2),
                    }

                    sorulan_basliklar = []
                    def _sahte_soru_evet(parent, baslik, mesaj, **kwargs):
                        sorulan_basliklar.append(baslik)
                        return True

                    with patch.object(app.OzelMesajKutusu, "soru", side_effect=_sahte_soru_evet), \
                         patch.object(u, "_komut") as komut_mock:
                        u._kom_baslat()

                    self.assertNotIn("Yüksek Komisyon Tutarı Uyarısı", sorulan_basliklar)
                    self.assertIn("Komisyon Fişi (KOM)", sorulan_basliklar)
                    komut_mock.assert_called_once()
                    self.assertEqual(komut_mock.call_args[0][0], "kom")

                    # 4. Tahsilat (TH) modülünün bu limitten kesinlikle etkilenmediğinin doğrulanması
                    th_satirlar = [
                        Kayit(1, "06.10.2026", "1111", "Müşteri 1", "", Decimal("50000.00"), txn="KPGK"),
                    ]
                    rapor_sonucu = p.RaporSonucu(
                        kayitlar=th_satirlar,
                        sagl_tamam=True,
                        sube_toplami_tahsilat=Decimal("50000.00"),
                        hesaplanan_tahsilat=Decimal("50000.00"),
                    )
                    u._yeni_liste(th_satirlar, "TH", "TH Test", rapor_sonucu)
                    u.ortaklar = {
                        1: b.OrtakSonucu(b.DURUM_BULUNDU, secilen=b.DetayHesap("ID1", "0031", "Müşteri 1")),
                    }

                    th_sorulan_basliklar = []
                    def _sahte_th_soru(parent, baslik, mesaj, **kwargs):
                        th_sorulan_basliklar.append(baslik)
                        return True

                    with patch.object(app.OzelMesajKutusu, "soru", side_effect=_sahte_th_soru), \
                         patch.object(u, "_komut") as th_komut_mock:
                        u._th_baslat()

                    # TH modunda tutar 50.000 TL olmasına rağmen "Yüksek Komisyon Tutarı Uyarısı" ASLA sorulmamalı
                    self.assertNotIn("Yüksek Komisyon Tutarı Uyarısı", th_sorulan_basliklar)
                    self.assertIn("Tahsilat Fişi", th_sorulan_basliklar)
                    th_komut_mock.assert_called_once()
                    self.assertEqual(th_komut_mock.call_args[0][0], "th")

                    # 5. Elle Liste Gir penceresi:
                    #    - Tekil elle girişte uyarı ÇIKMALI
                    #    - Toplu Yapıştır'da uyarı ÇIKMAMALI
                    u._yeni_liste([], None, "Henüz liste yüklenmedi")
                    u.ortaklar = {}
                    u._manuel_liste()
                    u.update()
                    pen = next(
                        c for c in u.winfo_children()
                        if isinstance(c, app.ctk.CTkToplevel) and "Elle Liste Gir" in c.title()
                    )
                    try:
                        def _tum_widgetlar(kok):
                            sonuc = []
                            for ch in kok.winfo_children():
                                sonuc.append(ch)
                                sonuc.extend(_tum_widgetlar(ch))
                            return sonuc

                        tum = _tum_widgetlar(pen)
                        ent_kod = next(
                            w for w in tum
                            if isinstance(w, app.ctk.CTkEntry) and int(w.cget("width")) == 180
                        )
                        ent_tutar = next(
                            w for w in tum
                            if isinstance(w, app.ctk.CTkEntry) and int(w.cget("width")) == 170
                        )
                        metin_kutu = next(w for w in tum if isinstance(w, app.ctk.CTkTextbox))
                        btn_aktar = next(
                            w for w in tum
                            if isinstance(w, app.ctk.CTkButton) and "Tabloya Aktar" in (w.cget("text") or "")
                        )
                        tree = next(w for w in tum if isinstance(w, app.ttk.Treeview))

                        # 5A) Tekil elle giriş -> False: uyarı sorulur ve satır eklenmez
                        tekil_basliklar = []
                        def _soru_hayir(parent, baslik, mesaj, **kwargs):
                            tekil_basliklar.append(baslik)
                            return False

                        ent_kod.delete(0, "end")
                        ent_kod.insert(0, "0032")
                        ent_tutar.delete(0, "end")
                        ent_tutar.insert(0, "1450")
                        onceki_sayi = len(tree.get_children())
                        with patch.object(app.OzelMesajKutusu, "soru", side_effect=_soru_hayir):
                            pen.focus_force()
                            ent_tutar._entry.focus_set()
                            pen.update()
                            ent_tutar._entry.event_generate("<Return>")
                            pen.update()
                        self.assertIn("Yüksek Komisyon Tutarı Uyarısı", tekil_basliklar)
                        self.assertEqual(len(tree.get_children()), onceki_sayi)

                        # 5B) Tekil elle giriş -> True: uyarı sorulur ve satır eklenir
                        tekil_basliklar.clear()
                        with patch.object(app.OzelMesajKutusu, "soru", side_effect=_sahte_soru_evet):
                            sorulan_basliklar.clear()
                            pen.focus_force()
                            ent_tutar._entry.focus_set()
                            pen.update()
                            ent_tutar._entry.event_generate("<Return>")
                            pen.update()
                        self.assertIn("Yüksek Komisyon Tutarı Uyarısı", sorulan_basliklar)
                        self.assertEqual(len(tree.get_children()), onceki_sayi + 1)

                        # 5C) Toplu Yapıştır -> uyarı sorulmamalı ve satır eklenmeli
                        sorulan_basliklar.clear()
                        metin_kutu.delete("1.0", "end")
                        metin_kutu.insert("1.0", "KOM;0033;VELİ;2500,00")
                        onceki_sayi = len(tree.get_children())
                        with patch.object(app.OzelMesajKutusu, "soru", side_effect=_sahte_soru_evet):
                            btn_aktar.invoke()
                            pen.update()
                        self.assertNotIn("Yüksek Komisyon Tutarı Uyarısı", sorulan_basliklar)
                        self.assertEqual(len(tree.get_children()), onceki_sayi + 1)
                    finally:
                        pen.destroy()
                finally:
                    _uyg_temizle(u)

    def test_baglan_ve_eslestir_ayri_butonlar(self):
        from unittest.mock import patch
        import app
        import ayarlar
        import browser as b
        with tempfile.TemporaryDirectory() as d:
            dp = Path(d)
            with patch.object(app, "OTURUM_DOSYASI", dp / "son_oturum.json"), \
                 patch.object(app, "TASLAK_DOSYASI", dp / "son_komisyon_taslak.json"), \
                 patch.object(ayarlar, "AYARLAR_DOSYASI", dp / "ayarlar.json"), \
                 patch.object(b, "ESLESME_DOSYASI", dp / "ortak_eslesme.json"):
                u = app.Uygulama()
                try:
                    u.update()
                    u.withdraw()
                    self.assertIsNot(u.btn_tarayici_ac, u.btn_baglan)
                    self.assertIsNot(u.btn_baglan, u.btn_eslestir)
                    self.assertEqual(u.btn_tarayici_ac.cget("state"), "normal")
                    self.assertEqual(u.btn_tarayici_ac.cget("text"), "Tarayıcıyı Aç")
                    self.assertEqual(u.btn_baglan.cget("state"), "normal")
                    self.assertEqual(u.btn_baglan.cget("text"), "Tarayıcıya Bağlan")
                    self.assertIn("Tahsilat", u.btn_txt.cget("text"))
                    self.assertTrue(u.btn_havuz.cget("text").startswith("Kayıtlı Günler"))
                    self.assertEqual(u.btn_manuel.cget("text"), "KOM • Takip / Elle Gir")
                    self.assertEqual(u.btn_eslestir.cget("state"), "disabled")
                    # Tek dinamik başlat butonu boşken pasif ve "Önce Veri Yükleyin"
                    self.assertEqual(u.btn_baslat.cget("state"), "disabled")
                    self.assertEqual(u.btn_baslat.cget("text"), "Önce Veri Yükleyin")
                    # Acil Durdur boştayken pasif
                    self.assertEqual(u.btn_durdur.cget("state"), "disabled")
                    # Boş ekranda tablo araç çubuğu butonları pasif
                    self.assertEqual(u.btn_bul.cget("state"), "disabled")
                    self.assertEqual(u.btn_sec_tumu.cget("state"), "disabled")
                    self.assertEqual(u.btn_sec_sil.cget("state"), "disabled")
                    self.assertEqual(u.btn_liste_temizle.cget("state"), "disabled")
                    # Müşteri No sütunu kırpılmayacak genişlikte
                    self.assertGreaterEqual(int(u.tablo.column("must", "width")), 100)
                    # Liste boşken 4 kartlı açılış ekranı açık, boş tablo/özet şeridi TAMAMEN GİZLİ
                    self.assertEqual(u.ana_sayfa_cerceve.winfo_manager(), "grid")
                    self.assertEqual(u.ozet_serit.winfo_manager(), "")
                    self.assertEqual(u.tablo_kart.winfo_manager(), "")
                    self.assertTrue(hasattr(u, "kart_txt"))
                    self.assertTrue(hasattr(u, "kart_manuel"))
                    self.assertTrue(hasattr(u, "kart_maas"))
                    self.assertTrue(hasattr(u, "kart_havuz"))
                    self.assertEqual(u.kart_havuz_baslik_var.get(), u.btn_havuz.cget("text"))

                    # Bağlanınca buton yeşile dönüp "✓ TOKBYS Bağlı" yazmalı
                    u.baglanti_yazi.set("Fiş ekranı hazır")
                    u.update()
                    self.assertEqual(u.btn_baglan.cget("text"), "✓ TOKBYS Bağlı")

                    u._yeni_liste([Kayit(1, "06.10.2026", "1111", "Müşteri 1", "", Decimal("100.00"), txn="KPGK")], "TH", "Test")
                    u.update()
                    # Liste yüklenince 4 kartlı ekran gizlenip çalışma ekranı görünür
                    self.assertEqual(u.ana_sayfa_cerceve.winfo_manager(), "")
                    self.assertEqual(u.ozet_serit.winfo_manager(), "grid")
                    self.assertEqual(u.tablo_kart.winfo_manager(), "grid")
                    # ← Ana Sayfa ile 4 kartlı ekrana dönülür, Listeye Dön → ile listeye dönülür
                    u.btn_ana_sayfa.invoke()
                    u.update()
                    self.assertEqual(u.ana_sayfa_cerceve.winfo_manager(), "grid")
                    self.assertEqual(u.btn_listeye_don.winfo_manager(), "pack")
                    u.btn_listeye_don.invoke()
                    u.update()
                    self.assertEqual(u.tablo_kart.winfo_manager(), "grid")

                    self.assertEqual(u.btn_tarayici_ac.cget("state"), "normal")
                    self.assertEqual(u.btn_baglan.cget("state"), "normal")
                    self.assertEqual(u.btn_eslestir.cget("state"), "normal")
                    self.assertEqual(u.btn_baslat.cget("state"), "normal")
                    self.assertEqual(u.btn_baslat.cget("text"), "▶ Tahsilat (TH) Başlat")
                    self.assertEqual(u.btn_bul.cget("state"), "normal")
                    self.assertEqual(u.btn_sec_tumu.cget("state"), "normal")
                    self.assertEqual(u.btn_sec_sil.cget("state"), "normal")
                    self.assertEqual(u.btn_liste_temizle.cget("state"), "normal")

                    # KOM listesi yüklendiğinde metin otomatik değişmeli
                    u._yeni_liste([Kayit(1, "06.10.2026", "", "Ahmet", "", Decimal("50.00"), txn="KOM", ortak_kodu="0001")], "KOM", "KOM | komisyon listesi (1 kayıt)")
                    self.assertEqual(u.btn_baslat.cget("text"), "▶ Komisyon (KOM) Başlat")

                    # Çalışırken Acil Durdur aktif olmalı
                    u.mesgul = True
                    u._butonlari_guncelle()
                    self.assertEqual(u.btn_durdur.cget("state"), "normal")
                    u.mesgul = False
                    u._butonlari_guncelle()
                    self.assertEqual(u.btn_durdur.cget("state"), "disabled")

                    # Çift pencere açılma regresyon testi:
                    # 1) Kartın iç _canvas widget'ına tek tıklama yalnızca 1 kez çağrı yapmalı
                    u._ana_sayfaya_don()
                    u.update()
                    with patch.object(u, "_manuel_liste") as manuel_mock:
                        hedef_canvas = u.kart_manuel._canvas
                        hedef_canvas.event_generate("<Button-1>")
                        u.update()
                    self.assertLessEqual(manuel_mock.call_count, 1)

                    # 2) _manuel_liste() art arda 2 kez çağrılınca yalnızca 1 pencere açılmalı
                    u._manuel_liste()
                    u._manuel_liste()
                    u.update()
                    acik_man = [
                        c for c in u.winfo_children()
                        if isinstance(c, app.ctk.CTkToplevel) and "Elle Liste Gir" in c.title()
                    ]
                    self.assertEqual(len(acik_man), 1)
                    for p in acik_man:
                        p.destroy()
                finally:
                    u._kapaniyor = True
                    u._anim_iptal()
                    u.isci.durdur.set()
                    u.isci.gonder("cikis")
                    u.isci.join(timeout=2)
                    u.destroy()

    def test_elle_liste_penceresi_butonlar_gorunur(self):
        from unittest.mock import patch
        import app
        import ayarlar
        import browser as b
        import customtkinter as ctk
        with tempfile.TemporaryDirectory() as d:
            dp = Path(d)
            with patch.object(app, "OTURUM_DOSYASI", dp / "son_oturum.json"), \
                 patch.object(app, "TASLAK_DOSYASI", dp / "son_komisyon_taslak.json"), \
                 patch.object(ayarlar, "AYARLAR_DOSYASI", dp / "ayarlar.json"), \
                 patch.object(b, "ESLESME_DOSYASI", dp / "ortak_eslesme.json"):
                u = app.Uygulama()
                try:
                    u.update()
                    u.withdraw()
                    u._manuel_liste()
                    u.update()
                    pencereler = [w for w in u.winfo_children() if isinstance(w, ctk.CTkToplevel)]
                    self.assertTrue(pencereler)
                    pen = pencereler[-1]
                    pen.update()

                    def _butonlar(w):
                        res = []
                        for ch in w.winfo_children():
                            if isinstance(ch, ctk.CTkButton):
                                res.append(ch)
                            res.extend(_butonlar(ch))
                        return res

                    butonlar = {btn.cget("text"): btn for btn in _butonlar(pen)}
                    self.assertIn("📥 Tabloya Aktar / Ayrıştır", butonlar)
                    self.assertIn("✔ Listeyi Ana Ekrana Aktar", butonlar)
                    pen_yuk = pen.winfo_height()
                    for ad in ("📥 Tabloya Aktar / Ayrıştır", "✔ Listeyi Ana Ekrana Aktar"):
                        btn = butonlar[ad]
                        alt_y = btn.winfo_rooty() - pen.winfo_rooty() + btn.winfo_height()
                        self.assertGreater(btn.winfo_height(), 0)
                        self.assertLessEqual(alt_y, pen_yuk + 2)
                    pen.destroy()
                finally:
                    u._kapaniyor = True
                    u._anim_iptal()
                    u.isci.durdur.set()
                    u.isci.gonder("cikis")
                    u.isci.join(timeout=2)
                    u.destroy()

    def test_secilileri_sil_yeniden_numaralar_ve_taslak_mod_korur(self):
        from unittest.mock import patch
        import app
        import ayarlar
        import browser as b
        with tempfile.TemporaryDirectory() as d:
            dp = Path(d)
            taslak_yol = dp / "son_komisyon_taslak.json"
            th_satir = [Kayit(1, "06.10.2026", "", "Ahmet", "", Decimal("250.00"), txn="KPGK", ortak_kodu="000031")]
            app.taslak_kaydet(th_satir, "06.10.2026", yol=taslak_yol, mod="TH")
            yuk = app.taslak_yukle(taslak_yol)
            self.assertIsNotNone(yuk)
            self.assertEqual(yuk[0][0].txn, "KPGK")

            with patch.object(app, "OTURUM_DOSYASI", dp / "son_oturum.json"), \
                 patch.object(app, "TASLAK_DOSYASI", taslak_yol), \
                 patch.object(ayarlar, "AYARLAR_DOSYASI", dp / "ayarlar.json"), \
                 patch.object(b, "ESLESME_DOSYASI", dp / "ortak_eslesme.json"):
                u = app.Uygulama()
                try:
                    u.update()
                    u.withdraw()
                    k1 = Kayit(1, "06.10.2026", "111", "Bir", "", Decimal("100.00"), txn="KOM", ortak_kodu="000001")
                    k2 = Kayit(2, "06.10.2026", "222", "İki", "", Decimal("200.00"), txn="KOM", ortak_kodu="000002")
                    k3 = Kayit(3, "06.10.2026", "333", "Üç", "", Decimal("300.00"), txn="KOM", ortak_kodu="000003")
                    u._yeni_liste([k1, k2, k3], "KOM", "Test")
                    u.ortaklar = {
                        1: b.OrtakSonucu(b.DURUM_BULUNDU, secilen=b.DetayHesap("1", "000001", "Bir")),
                        2: b.OrtakSonucu(b.DURUM_BULUNDU, secilen=b.DetayHesap("2", "000002", "İki")),
                        3: b.OrtakSonucu(b.DURUM_BULUNDU, secilen=b.DetayHesap("3", "000003", "Üç")),
                    }
                    u._tabloyu_doldur(kaydet=False)
                    u.tablo.selection_set("2")
                    with patch.object(app.OzelMesajKutusu, "soru", return_value=True):
                        u._secilileri_sil()
                    self.assertEqual([k.sira for k in u.kayitlar], [1, 2])
                    self.assertEqual(u.ortaklar[2].secilen.ACIKLAMA, "Üç")
                    # Çoklu dekont birleştirmede silinmiş sıra ile çakışmadan max(sira)+1'den devam etmeli
                    import parser as pr
                    r_eski = pr.RaporSonucu(kayitlar=list(u.kayitlar), sagl_tamam=True)
                    r_yeni = pr.RaporSonucu(
                        kayitlar=[Kayit(1, "07.10.2026", "444", "Dört", "", Decimal("400.00"))],
                        sagl_tamam=True,
                    )
                    birlesik = pr.rapor_birlestir(r_eski, r_yeni)
                    self.assertEqual([k.sira for k in birlesik.kayitlar], [1, 2, 3])
                finally:
                    u._kapaniyor = True
                    u._anim_iptal()
                    u.isci.durdur.set()
                    u.isci.gonder("cikis")
                    u.isci.join(timeout=2)
                    u.destroy()

    def test_tabloda_bul_checkboxlari_bozmaz(self):
        from unittest.mock import patch
        import app
        import ayarlar
        import browser as b
        with tempfile.TemporaryDirectory() as d:
            dp = Path(d)
            with patch.object(app, "OTURUM_DOSYASI", dp / "son_oturum.json"), \
                 patch.object(app, "TASLAK_DOSYASI", dp / "son_komisyon_taslak.json"), \
                 patch.object(ayarlar, "AYARLAR_DOSYASI", dp / "ayarlar.json"), \
                 patch.object(b, "ESLESME_DOSYASI", dp / "ortak_eslesme.json"):
                u = app.Uygulama()
                try:
                    u.update()
                    u.withdraw()
                    self.assertLessEqual(u.winfo_reqwidth(), 1160)
                    k1 = Kayit(1, "06.10.2026", "111", "AHMET YILMAZ", "", Decimal("100.00"), txn="KOM", ortak_kodu="000001")
                    k2 = Kayit(2, "06.10.2026", "222", "PINAR ÇAKMA", "", Decimal("250.00"), txn="KOM", ortak_kodu="006947")
                    u._yeni_liste([k1, k2], "KOM", "Test")
                    # Checkbox seçimi varken Bul kutusu seçimi (checkbox) bozmamalı
                    u.tablo.selection_set("1")
                    u.ara_var.set("pinar")
                    u._kayit_bul()
                    self.assertEqual(u.tablo.focus(), "2")
                    self.assertEqual(u.tablo.selection(), ("1",))
                    self.assertEqual(u._ara_vurgulu_iid, "2")
                finally:
                    u._kapaniyor = True
                    u._anim_iptal()
                    u.isci.durdur.set()
                    u.isci.gonder("cikis")
                    u.isci.join(timeout=2)
                    u.destroy()


if __name__ == "__main__":
    unittest.main()

