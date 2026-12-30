"""Maaş Bordrosu (PDF) birim ve entegrasyon testleri (gerçek Kasım 2026 verileriyle)."""
from __future__ import annotations

import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import browser as b
import maas_parser as mp
from ayarlar import Ayarlar
from parser import tl
from sahte_fis import SahteFis

KASIM_2026_METIN = """
2026 - Kasım Ayı Maaş Bordrosu
İŞVEREN : KREDİ KOOP
S.N. Adı Soyadı Kanun No Günlük Brüt Ücr. Aylık Ücreti Ücret Nev'i Normal Gün Hafta Sonu Tatil Gün Toplam Gün Normal Kazanç Topl. Ek Kazanç Toplamı Sosyal/Ek Ödemeler SGK Prime Esas Kaz. Toplam Kazanç Kesinti Toplamı Özel Kes. Toplamı Net Ödenen
1 ABUZER ASLANTÜRK 6.700,51 135.000,0 N.A 25 5 0 30 201.015,24 0,00 0,00 0,00 201.015,24 66.015,24 0,00 135.000,0
0 0
SGK Sicil No TC Kimlik No İşe Giriş T. İşten Çıkış T. Küm.Gelir V.Mat. Gelir V.Matrahı Gelir V. Toplamı DamgaV.T. Gelir V. Öde. DamgaV.Öde SGK İşv. Kes. SGK İşçi Kes. İşsiz. İşv. İşsiz. İşçi Hazine İnd. Otm.Bes
13858376630 - - 2.213.532,23 201.015,24 70.355,33 1.525,71 64.740,23 1.275,01 0,00 0,00 0,00 0,00 0,00 0,00
2 AHMET TAŞ 2.267,14 55.000,00 N.A 25 5 0 30 68.014,29 0,00 0,00 0,00 68.014,29 13.014,29 0,00 55.000,00
SGK Sicil No TC Kimlik No İşe Giriş T. İşten Çıkış T. Küm.Gelir V.Mat. Gelir V.Matrahı Gelir V. Toplamı DamgaV.T. Gelir V. Öde. DamgaV.Öde SGK İşv. Kes. SGK İşçi Kes. İşsiz. İşv. İşsiz. İşçi Hazine İnd. Otm.Bes
23212067272 - - 709.398,03 68.014,29 18.363,86 516,23 12.748,76 265,53 0,00 0,00 0,00 0,00 0,00 0,00
3 ŞEVKET ÇALĞAN 1.239,87 35.000,00 N.A 25 5 0 30 37.196,06 0,00 0,00 0,00 37.196,06 2.196,06 0,00 35.000,00
SGK Sicil No TC Kimlik No İşe Giriş T. İşten Çıkış T. Küm.Gelir V.Mat. Gelir V.Matrahı Gelir V. Toplamı DamgaV.T. Gelir V. Öde. DamgaV.Öde SGK İşv. Kes. SGK İşçi Kes. İşsiz. İşv. İşsiz. İşçi Hazine İnd. Otm.Bes
15052339480 - - 404.861,84 37.196,06 7.779,54 282,32 2.164,44 31,62 0,00 0,00 0,00 0,00 0,00 0,00
4 MAHMUT YÜCEL 05510 1.239,87 35.000,00 N.A 25 5 0 30 37.196,06 0,00 0,00 0,00 37.196,06 2.196,06 0,00 35.000,00
SGK Sicil No TC Kimlik No İşe Giriş T. İşten Çıkış T. Küm.Gelir V.Mat. Gelir V.Matrahı Gelir V. Toplamı DamgaV.T. Gelir V. Öde. DamgaV.Öde SGK İşv. Kes. SGK İşçi Kes. İşsiz. İşv. İşsiz. İşçi Hazine İnd. Otm.Bes
19333199244 - - 404.861,84 37.196,06 7.779,54 282,32 2.164,44 31,62 0,00 0,00 0,00 0,00 0,00 0,00
5 NEDİM BOYNUKARA 1.239,87 35.000,00 N.A 25 5 0 30 37.196,06 0,00 0,00 0,00 37.196,06 2.196,06 0,00 35.000,00
SGK Sicil No TC Kimlik No İşe Giriş T. İşten Çıkış T. Küm.Gelir V.Mat. Gelir V.Matrahı Gelir V. Toplamı DamgaV.T. Gelir V. Öde. DamgaV.Öde SGK İşv. Kes. SGK İşçi Kes. İşsiz. İşv. İşsiz. İşçi Hazine İnd. Otm.Bes
39349812784 08.07.2021 - 404.861,84 37.196,06 7.779,54 282,32 2.164,44 31,62 0,00 0,00 0,00 0,00 0,00 0,00
6 ZİYA DURANAY 666,67 20.000,00 N.A 25 5 0 30 20.000,00 0,00 0,00 0,00 20.000,00 0,00 0,00 20.000,00
SGK Sicil No TC Kimlik No İşe Giriş T. İşten Çıkış T. Küm.Gelir V.Mat. Gelir V.Matrahı Gelir V. Toplamı DamgaV.T. Gelir V. Öde. DamgaV.Öde SGK İşv. Kes. SGK İşçi Kes. İşsiz. İşv. İşsiz. İşçi Hazine İnd. Otm.Bes
14383365014 23.01.2023 - 220.000,00 20.000,00 4.000,00 151,80 0,00 0,00 0,00 0,00 0,00 0,00 0,00 0,00
7 TURABİ BAYIR 666,67 20.000,00 N.A 25 5 0 30 20.000,00 0,00 0,00 0,00 20.000,00 0,00 0,00 20.000,00
SGK Sicil No TC Kimlik No İşe Giriş T. İşten Çıkış T. Küm.Gelir V.Mat. Gelir V.Matrahı Gelir V. Toplamı DamgaV.T. Gelir V. Öde. DamgaV.Öde SGK İşv. Kes. SGK İşçi Kes. İşsiz. İşv. İşsiz. İşçi Hazine İnd. Otm.Bes
12610421670 16.03.2025 - 220.000,00 20.000,00 4.000,00 151,80 0,00 0,00 0,00 0,00 0,00 0,00 0,00 0,00
8 VEDAT ÇALĞAN 05510 4.303,74 85.000,00 N.A 25 5 0 30 129.112,26 0,00 0,00 129.112,26 129.112,26 44.112,26 0,00 85.000,00
SGK Sicil No TC Kimlik No İşe Giriş T. İşten Çıkış T. Küm.Gelir V.Mat. Gelir V.Matrahı Gelir V. Toplamı DamgaV.T. Gelir V. Öde. DamgaV.Öde SGK İşv. Kes. SGK İşçi Kes. İşsiz. İşv. İşsiz. İşçi Hazine İnd. Otm.Bes
3402199823888 14935343316 01.05.2009 - 1.127.909,23 109.745,42 29.631,26 979,96 24.016,16 729,26 25.499,67 18.075,72 2.582,25 1.291,12 2.582,25 0,00
9 MEDİHA SEVİNÇ DOĞAN 05510 4.031,82 80.000,00 N.A 25 5 0 30 120.954,45 0,00 0,00 120.954,45 120.954,45 40.954,45 0,00 80.000,00
SGK Sicil No TC Kimlik No İşe Giriş T. İşten Çıkış T. Küm.Gelir V.Mat. Gelir V.Matrahı Gelir V. Toplamı DamgaV.T. Gelir V. Öde. DamgaV.Öde SGK İşv. Kes. SGK İşçi Kes. İşsiz. İşv. İşsiz. İşçi Hazine İnd. Otm.Bes
22105009 24094038886 01.03.1997 - 1.019.978,14 102.811,29 27.759,05 918,04 22.143,95 667,34 23.888,50 16.933,62 2.419,09 1.209,54 2.419,09 0,00
10 ŞAHİN YETKİNER 00000 3.701,20 80.000,00 N.A 25 5 0 30 111.035,85 0,00 0,00 111.035,85 111.035,85 31.035,85 0,00 80.000,00
SGK Sicil No TC Kimlik No İşe Giriş T. İşten Çıkış T. Küm.Gelir V.Mat. Gelir V.Matrahı Gelir V. Toplamı DamgaV.T. Gelir V. Öde. DamgaV.Öde SGK İşv. Kes. SGK İşçi Kes. İşsiz. İşv. İşsiz. İşçi Hazine İnd. Otm.Bes
16198298914 02.11.2015 - 1.018.954,98 102.708,16 27.731,20 842,76 22.116,10 592,06 27.481,37 8.327,69 0,00 0,00 0,00 0,00
11 MEHMET KARBA 00000 2.453,05 55.000,00 N.A 25 5 0 30 73.591,64 0,00 0,00 73.591,64 73.591,64 18.591,64 0,00 55.000,00
SGK Sicil No TC Kimlik No İşe Giriş T. İşten Çıkış T. Küm.Gelir V.Mat. Gelir V.Matrahı Gelir V. Toplamı DamgaV.T. Gelir V. Öde. DamgaV.Öde SGK İşv. Kes. SGK İşçi Kes. İşsiz. İşv. İşsiz. İşçi Hazine İnd. Otm.Bes
15904308336 20.03.2023 - 664.283,47 68.072,27 18.379,51 558,56 12.764,41 307,86 18.213,93 5.519,37 0,00 0,00 0,00 0,00
12 ABUZER GAZİ AĞDAĞ 05510 2.672,18 55.000,00 N.A 25 5 0 30 80.165,44 0,00 0,00 80.165,44 80.165,44 25.165,44 0,00 55.000,00
SGK Sicil No TC Kimlik No İşe Giriş T. İşten Çıkış T. Küm.Gelir V.Mat. Gelir V.Matrahı Gelir V. Toplamı DamgaV.T. Gelir V. Öde. DamgaV.Öde SGK İşv. Kes. SGK İşçi Kes. İşsiz. İşv. İşsiz. İşçi Hazine İnd. Otm.Bes
21826113408 01.03.2023 - 664.950,44 68.140,63 18.397,97 608,46 12.782,87 357,76 15.832,67 11.223,16 1.603,31 801,65 1.603,31 0,00
13 AYSEL ELİTAŞ 05510 2.400,25 50.000,00 N.A 25 5 0 30 72.007,64 0,00 0,00 72.007,64 72.007,64 22.007,64 0,00 50.000,00
SGK Sicil No TC Kimlik No İşe Giriş T. İşten Çıkış T. Küm.Gelir V.Mat. Gelir V.Matrahı Gelir V. Toplamı DamgaV.T. Gelir V. Öde. DamgaV.Öde SGK İşv. Kes. SGK İşçi Kes. İşsiz. İşv. İşsiz. İşçi Hazine İnd. Otm.Bes
0201201007559 20878144194 01.09.2020 - 603.930,05 61.206,49 16.525,75 546,54 10.910,65 295,84 14.221,51 10.081,07 1.440,15 720,08 1.440,15 0,00
Toplam Listelenen: 13
Çalışma Gün Toplamı: 390
Toplam Kazanç Toplamı: 1.007.484,99
İşçi SGK Prim Kesinti Toplamı: 70.160,63
İşveren SGK Prim Kesinti Toplamı: 125.137,65
İşçi İşsizlik Kesinti Toplamı: 4.022,39
İşveren İşsizlik Kesinti Toplamı: 8.044,80
Hazine İndirimi Toplamı 8.044,80
Ödenecek Gelir Vergisi Toplamı: 188.716,45
Ödenecek Damga Vergisi Toplamı: 4.585,52
Net Ödeme Toplamı: 740.000,00
"""


class TestMaasBordrosu(unittest.TestCase):
    def test_kasim_2026_tam_ayristirma_ve_denge(self):
        sonuc = mp.bordro_metnini_coz(
            KASIM_2026_METIN,
            dosya_adi="Kasim_2026_Bordro.pdf",
            personel_listesi=mp.VARSAYILAN_PERSONEL,
        )
        self.assertEqual(sonuc.yil, "2026")
        self.assertEqual(sonuc.ay, "KASIM")
        self.assertEqual(sonuc.fis_aciklama, "KASIM MAAŞ")
        self.assertEqual(len(sonuc.kisiler), 13)
        self.assertEqual(sonuc.eslesmeyenler, [])
        self.assertEqual(sonuc.saglama_hatalari, [])
        self.assertEqual(sonuc.uyarilar, [])

        # 1. sıradaki Abuzer Aslantürk satıra bölünmüş 135.000,00 doğru okunmalı
        k1 = sonuc.kisiler[0]
        self.assertEqual(k1.kod, "000001")
        self.assertEqual(k1.net_odenen, Decimal("135000.00"))
        self.assertEqual(k1.toplam_kazanc, Decimal("201015.24"))
        self.assertEqual(k1.gelir_v_ode, Decimal("64740.23"))
        self.assertEqual(k1.damga_v_ode, Decimal("1275.01"))

        # Hazine indirimi hariç ve dahil toplamlar
        self.assertEqual(sonuc.hazine_haric_toplam, Decimal("1140667.44"))
        self.assertEqual(sonuc.hazine_toplam, Decimal("8044.80"))
        self.assertEqual(sonuc.toplam_borc, Decimal("1148712.24"))
        self.assertEqual(sonuc.toplam_alacak, Decimal("1148712.24"))
        self.assertEqual(sonuc.fark, Decimal("0.00"))
        self.assertTrue(sonuc.dengeli)
        self.assertTrue(sonuc.basima_hazir)

    def test_satir_sirasi_hesap_kodlari_ve_hazine_sonda(self):
        sonuc = mp.bordro_metnini_coz(
            KASIM_2026_METIN,
            personel_listesi=mp.VARSAYILAN_PERSONEL,
        )
        # 6 Borç + 13 Net + 11 GV + 11 DV + 6 SGK İşçi + 6 SGK İşv + 4 İşsiz İşçi + 4 İşsiz İşv + 8 Hazine = 69
        self.assertEqual(len(sonuc.satirlar), 69)

        ilk_6 = [(s.hesap_no, s.detay_kod, s.aciklama, s.borc, s.alacak) for s in sonuc.satirlar[:6]]
        self.assertEqual(
            ilk_6,
            [
                ("770.01.001", "", "BAŞKAN MAAŞI", Decimal("201015.24"), Decimal("0.00")),
                ("770.01.004", "", "YÖNETİM KURULU ÜCRETLERİ", Decimal("179602.47"), Decimal("0.00")),
                ("770.01.005", "", "DENETİM KURULU ÜCRETLERİ", Decimal("40000.00"), Decimal("0.00")),
                ("770.02.001", "", "KASIM AYI PERSONEL ÜCRETLERİ", Decimal("586867.28"), Decimal("0.00")),
                ("770.02.002", "", "İŞVEREN SGK PİRM KESİNTİ TOPLAMI", Decimal("125137.65"), Decimal("0.00")),
                ("770.02.003", "", "SGK İŞVEREN İŞSİZLİK KESİNTİ TOPLAMI", Decimal("8044.80"), Decimal("0.00")),
            ],
        )

        # Grup net hesapları
        net_satirlar = [s for s in sonuc.satirlar if s.bolum == "B-NET"]
        self.assertEqual(len(net_satirlar), 13)
        self.assertEqual(net_satirlar[0].hesap_no, "335.01.001.001")
        self.assertEqual(net_satirlar[0].detay_kod, "000001")
        self.assertEqual(net_satirlar[0].aciklama, "A.ASLANTÜRK")
        self.assertEqual(net_satirlar[1].hesap_no, "335.01.001.004")
        self.assertEqual(net_satirlar[5].hesap_no, "335.01.002")
        self.assertEqual(net_satirlar[7].hesap_no, "335.01.003")

        # 0,00 TL olan Ziya/Turabi GV & DV satırları üretilmemeli
        gv_kodlar = [s.detay_kod for s in sonuc.satirlar if s.bolum == "B-GV"]
        self.assertNotIn("000006", gv_kodlar)
        self.assertNotIn("000007", gv_kodlar)
        self.assertEqual(len(gv_kodlar), 11)

        # Hazine İndirimi satırları EN SONDA olmalı (son 8 satır)
        hazine_satirlar = sonuc.satirlar[-8:]
        self.assertTrue(all(s.bolum == "C-HAZINE" for s in hazine_satirlar))
        self.assertEqual(
            [(s.hesap_no, s.detay_kod, s.borc, s.alacak) for s in hazine_satirlar[:2]],
            [
                ("361.01.002", "000008", Decimal("2582.25"), Decimal("0.00")),
                ("602.01", "000008", Decimal("0.00"), Decimal("2582.25")),
            ],
        )
        # Hazine dışındaki hiçbir satır C-HAZINE olmamalı
        self.assertTrue(all(s.bolum != "C-HAZINE" for s in sonuc.satirlar[:-8]))

    def test_listede_olmayan_yeni_kisi_uyari_ve_kilit(self):
        ek_satir = """
14 YENİ PERSONEL 666,67 20.000,00 N.A 25 5 0 30 20.000,00 0,00 0,00 0,00 20.000,00 0,00 0,00 20.000,00
SGK Sicil No TC Kimlik No İşe Giriş T. İşten Çıkış T. Küm.Gelir V.Mat. Gelir V.Matrahı Gelir V. Toplamı DamgaV.T. Gelir V. Öde. DamgaV.Öde SGK İşv. Kes. SGK İşçi Kes. İşsiz. İşv. İşsiz. İşçi Hazine İnd. Otm.Bes
99999999990 01.11.2026 - 20.000,00 20.000,00 0,00 0,00 0,00 0,00 0,00 0,00 0,00 0,00 0,00 0,00
"""
        metin = KASIM_2026_METIN.replace("Toplam Listelenen: 13", ek_satir + "\nToplam Listelenen: 14")
        sonuc = mp.bordro_metnini_coz(metin, personel_listesi=mp.VARSAYILAN_PERSONEL)
        self.assertEqual(len(sonuc.eslesmeyenler), 1)
        self.assertEqual(sonuc.eslesmeyenler[0].ad_soyad, "YENİ PERSONEL")
        self.assertFalse(sonuc.basima_hazir)
        self.assertTrue(any(s.eslesmedi for s in sonuc.satirlar))

    def test_bir_kurus_toplam_farki_yakalanir(self):
        bozuk = KASIM_2026_METIN.replace("Net Ödeme Toplamı: 740.000,00", "Net Ödeme Toplamı: 740.000,01")
        sonuc = mp.bordro_metnini_coz(bozuk, personel_listesi=mp.VARSAYILAN_PERSONEL)
        self.assertTrue(sonuc.saglama_hatalari)
        self.assertTrue(any("0,01" in h for h in sonuc.saglama_hatalari))

    def test_dengesiz_fis_motor_tarafindan_reddedilir(self):
        sonuc = mp.bordro_metnini_coz(KASIM_2026_METIN, personel_listesi=mp.VARSAYILAN_PERSONEL)
        bozuk_satirlar = list(sonuc.satirlar)
        bozuk_satirlar[0] = mp.MaasFisSatiri(
            sira=1, hesap_no="770.01.001", detay_kod="", aciklama="BAŞKAN MAAŞI",
            borc=Decimal("201015.25"), alacak=Decimal("0.00"), bolum="A",
        )
        sahte = SahteFis()
        motor = b.MaasMotoru(sahte, [], log=lambda _m: None)
        with self.assertRaises(b.TahsilatHatasi):
            motor.calistir(bozuk_satirlar, "KASIM MAAŞ", oto_kaydet=False)
        self.assertEqual(len([r for r in sahte.rows if r["hesapid"]]), 0)

    def test_sahte_fis_maas_motoru_uctan_uca_ve_sablon_silme(self):
        sonuc = mp.bordro_metnini_coz(KASIM_2026_METIN, personel_listesi=mp.VARSAYILAN_PERSONEL)
        sahte = SahteFis()
        olaylar = []
        ayar = Ayarlar(oto_sablon_kaydet=True)
        motor = b.MaasMotoru(sahte, [], log=lambda _m: None, olay=lambda *a: olaylar.append(a), ayar=ayar)
        res = motor.calistir(sonuc.satirlar, "KASIM MAAŞ", oto_kaydet=True)

        self.assertEqual(res.yazilan, 69)
        self.assertTrue(res.kaydedildi)
        self.assertTrue(res.sablon_kaydedildi)
        self.assertTrue(res.fis_silindi)
        self.assertEqual(sahte.sablonlar[0]["ad"], "KASIM MAAŞ")
        self.assertEqual(sahte.sablonlar[0]["satir"], 69)
        self.assertEqual(len(sahte.silinen_fisler), 1)
        self.assertEqual(len(sahte.kayitli), 0)

        yazilan_satirlar = sahte.silinen_fisler[0]["rows"]
        self.assertEqual(len(yazilan_satirlar), 69)
        # 770.* satırlarında detay BOŞ olmalı
        for r in yazilan_satirlar[:6]:
            self.assertTrue(r["hesapno"].startswith("770"))
            self.assertEqual(r["detayid"], "")
        # Personel detay satırları dolu olmalı
        for r in yazilan_satirlar[6:]:
            self.assertTrue(r["detayid"].startswith("PERS-"))
        # Toplam borç == alacak == 1.148.712,24 TL
        bt = sum((b.tr_decimal(r["borc"]) for r in yazilan_satirlar), Decimal("0.00"))
        at = sum((b.tr_decimal(r["alacak"]) for r in yazilan_satirlar), Decimal("0.00"))
        self.assertEqual(bt, Decimal("1148712.24"))
        self.assertEqual(at, Decimal("1148712.24"))

    def test_personel_json_kaydet_yukle(self):
        with tempfile.TemporaryDirectory() as d:
            yol = Path(d) / "maas_personel.json"
            ilk = mp.personel_listesi_yukle(yol)
            self.assertTrue(yol.exists())
            self.assertEqual(len(ilk), 13)
            ilk.append(mp.PersonelKaydi("000014", "DENEME KİŞİ", "D.KİŞİ", "11111111110", "personel"))
            mp.personel_listesi_kaydet(ilk, yol)
            sonra = mp.personel_listesi_yukle(yol)
            self.assertEqual(len(sonra), 14)
            bulunan = mp.personel_eslestir("11111111110", "", sonra)
            self.assertIsNotNone(bulunan)
            self.assertEqual(bulunan.kod, "000014")
            # TC yoksa Türkçe karakter toleranslı isim eşleşmesi
            bulunan2 = mp.personel_eslestir("", "abuzer aslanturk", sonra)
            self.assertIsNotNone(bulunan2)
            self.assertEqual(bulunan2.kod, "000001")

    def test_arayuz_denge_kilidi_ve_yan_menu(self):
        import app
        import ayarlar

        with tempfile.TemporaryDirectory() as d:
            dp = Path(d)
            with patch.object(app, "OTURUM_DOSYASI", dp / "o.json"), \
                 patch.object(app, "TASLAK_DOSYASI", dp / "t.json"), \
                 patch.object(ayarlar, "AYARLAR_DOSYASI", dp / "a.json"), \
                 patch.object(b, "ESLESME_DOSYASI", dp / "e.json"), \
                 patch.object(mp, "MAAS_PERSONEL_DOSYASI", dp / "mp.json"):
                u = app.Uygulama()
                try:
                    u.update()
                    u.withdraw()
                    self.assertTrue(hasattr(u, "btn_maas"))
                    u._maas_bordrosu_penceresi()
                    u.update()
                    pen = u._maas_pen
                    self.assertIsNotNone(pen)

                    def _walk(w):
                        r = []
                        for ch in w.winfo_children():
                            r.append(ch)
                            r.extend(_walk(ch))
                        return r

                    btn_bas = next(
                        w for w in _walk(pen)
                        if isinstance(w, app.ctk.CTkButton) and w.cget("text") == "TOKBYS'e Bas"
                    )
                    # PDF yokken kilitli
                    self.assertEqual(btn_bas.cget("state"), "disabled")

                    # Dengeli bordro -> açık
                    dengeli = mp.bordro_metnini_coz(KASIM_2026_METIN, dosya_adi="Kasim.pdf")
                    u._maas_yukle_uygula(dengeli)
                    pen.update()
                    self.assertEqual(btn_bas.cget("state"), "normal")

                    # Gerçek "TOKBYS'e Bas" tıklaması -> onay sorulmalı ve isci.gonder('maas', ...) çağrılmalı
                    sorulan_basliklar = []
                    def _onayla(_parent, baslik, _mesaj, **_kwargs):
                        sorulan_basliklar.append(baslik)
                        return True

                    with patch.object(app.OzelMesajKutusu, "soru", side_effect=_onayla), \
                         patch.object(u.isci, "gonder") as gonder_mock:
                        btn_bas.invoke()
                        pen.update()

                    self.assertIn("Maaş Bordrosu Fişi", sorulan_basliklar)
                    gonder_mock.assert_called_once()
                    args = gonder_mock.call_args[0]
                    self.assertEqual(args[0], "maas")
                    self.assertEqual(len(args[1]), 69)
                    self.assertEqual(args[2], "KASIM MAAŞ")
                    u.mesgul = False

                    # Dengesiz bordro -> kilitli
                    dengesiz = mp.MaasBordroSonucu(
                        dosya_adi="Bozuk.pdf", yil="2026", ay="KASIM", fis_aciklama="KASIM MAAŞ",
                        kisiler=dengeli.kisiler, pdf_toplamlari=dengeli.pdf_toplamlari,
                        satirlar=dengeli.satirlar, toplam_borc=Decimal("100.00"),
                        toplam_alacak=Decimal("99.50"),
                    )
                    u._maas_yukle_uygula(dengesiz)
                    pen.update()
                    self.assertEqual(btn_bas.cget("state"), "disabled")
                    pen.destroy()
                finally:
                    u._kapaniyor = True
                    u._anim_iptal()
                    u.isci.durdur.set()
                    u.isci.gonder("cikis")
                    u.isci.join(timeout=2)
                    u.destroy()


if __name__ == "__main__":
    unittest.main()
