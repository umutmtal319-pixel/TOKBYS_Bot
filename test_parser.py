"""parser.py birim testleri:  py -m unittest test_parser -v"""
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

import parser as p

KLASOR = Path(__file__).parent
ORNEK = sorted(KLASOR.glob("*PKOPI021*.txt"))

BASLIK = (
    "HALKBANK A.Ş.                                    KOOPERATİF ÜYELERİ ANAPARA HAREKETLERİ LİSTESİ                   TARİH : 08/09/2026\n"
    "RAPOR KODU : PKOPI021                                                                                             SAYFA :     {sayfa}\n"
    "\n"
    "İŞLEM TAR. ÜYE MÜŞT   MÜŞTERİ SOYAD / AD / ÜNVAN   ÜYE HESAP NO     KULLANDIRIM TUTARI          TAHSİLAT TUTARI       TXN.               EKSTRE AÇIKLAMASI\n"
    "---------- -------- ------------------------------ ------------ -------------------------- -------------------------- ----- ----------------------------------------\n"
)


def satir(tarih, must, kisa, kp, kul, tah, txn, ekstre):
    return (f"{tarih} {must}{kisa:>31} {kp}{kul:>27}{tah:>27} {txn:<5} {ekstre}\n")


class TestYardimcilar(unittest.TestCase):
    def test_tarih(self):
        self.assertEqual(p.tarih_cevir("2026-09-07"), "07.09.2026")

    def test_sonek(self):
        for ek in ("KO", "KOO", "KOOP", "KOOPE", "KOOPER", "KOOPERA", "KOOPERAT", "KOOPERATİ", "KOOPERATIF"):
            self.assertEqual(p.sonek_temizle(f"ALİ VELİ {ek}", True, True)[0], "ALİ VELİ", ek)
        self.assertEqual(p.sonek_temizle("HÜSEYİN FERHAT KA", True, False)[0], "HÜSEYİN FERHAT KA")
        self.assertEqual(p.sonek_temizle("AHMET YILMAZ K", True, True)[0], "AHMET YILMAZ")
        self.assertEqual(p.sonek_temizle("AHMET YILMAZ K", False, True)[0], "AHMET YILMAZ K")
        self.assertEqual(p.sonek_temizle("KOOP", True, True)[0], "KOOP")  # tek kelime silinmez

    def test_tutar_coz(self):
        self.assertEqual(p.tutar_coz("1.234,56"), Decimal("1234.56"))
        self.assertEqual(p.tutar_coz("1,234.56"), Decimal("1234.56"))
        self.assertEqual(p.tutar_coz("1250"), Decimal("1250.00"))
        self.assertEqual(p.tutar_coz("1.250"), Decimal("1250.00"))
        self.assertEqual(p.tutar_coz("12,5"), Decimal("12.50"))
        self.assertEqual(p.tutar_coz(0.1 + 0.2), Decimal("0.30"))
        self.assertEqual(p.tl(Decimal("1089644.63")), "1.089.644,63")

    def test_isim_uyumu(self):
        self.assertTrue(p.isim_uyumlu("HÜSEYİN FERHAT KA", "HÜSEYİN FERHAT KAYA"))
        self.assertTrue(p.isim_uyumlu("İBRAHİM IŞIK", "Ibrahim Işık"))
        self.assertFalse(p.isim_uyumlu("ERKAN KAPLAN", "ERCAN KAPLAN"))

    def test_ortak_kodu(self):
        self.assertEqual(p.ortak_kodu_normalize("31"), "000031")
        self.assertEqual(p.ortak_kodu_normalize("0031"), "000031")


class TestSentetikRapor(unittest.TestCase):
    def _yaz(self, icerik: str) -> Path:
        f = tempfile.NamedTemporaryFile("wb", suffix=".txt", delete=False)
        f.write(icerik.encode("cp1254"))
        f.close()
        self.addCleanup(Path(f.name).unlink)
        return Path(f.name)

    def test_cok_sayfali(self):
        icerik = (
            BASLIK.format(sayfa=63)
            + satir("2026-09-07", "05061115", "AHMET YILM", "0181-KP010195", "0.00", "1,234.56", "KPGK",
                    "181 KP010195 5061115 AHMET YILMAZ KOOPERA")
            + "\x0c" + BASLIK.format(sayfa=64)
            + satir("2026-09-07", "05061115", "AHMET YILM", "0181-KP010196", "0.00", "100.00", "KPKO",
                    "0181 KP010196 05061115 AHMET YILMAZ")
            + satir("2026-09-07", "12345678", "VELİ DEMİR", "0181-KP010200", "5,000.00", "0.00", "KPAK",
                    "00181 KP010200 12345678 KOOPERATIF KREDI")
            + "-" * 100 + "\nADIYAMAN ŞB.        ŞUBE TOPLAMI :      5,000.00      1,334.56      3,665.44 BORÇ\n"
        )
        s = p.oku_halkbank_txt(self._yaz(icerik))
        self.assertTrue(s.sagl_tamam, s.uyarilar)
        self.assertEqual(len(s.kayitlar), 3)
        self.assertEqual(len(s.islenecekler), 2)
        k1, k2, k3 = s.kayitlar
        self.assertEqual((k1.islem_tarihi, k1.uye_must_no, k1.ad_soyad, k1.kp_no, k1.tutar),
                         ("07.09.2026", "05061115", "AHMET YILMAZ", "0181-KP010195", Decimal("1234.56")))
        self.assertEqual(k2.kp_no, "0181-KP010196")
        self.assertTrue(k3.atlandi)
        self.assertEqual(k3.ad_soyad, "VELİ DEMİR")

    def test_bozuk_satir_saglamayi_bozar(self):
        icerik = (
            BASLIK.format(sayfa=1)
            + satir("2026-09-07", "05061115", "AHMET YILM", "0181-KP010195", "0.00", "100.00", "KPGK",
                    "0181 KP010195 5061115 AHMET YILMAZ")
            + "2026-09-07 BOZUK SATIR\n"
            + "X ŞB.        ŞUBE TOPLAMI :      0.00      100.00      100.00 ALACAK\n"
        )
        s = p.oku_halkbank_txt(self._yaz(icerik))
        self.assertFalse(s.sagl_tamam)

    def test_toplam_farki(self):
        icerik = (
            BASLIK.format(sayfa=1)
            + satir("2026-09-07", "05061115", "AHMET YILM", "0181-KP010195", "0.00", "100.00", "KPGK",
                    "0181 KP010195 5061115 AHMET YILMAZ")
            + "X ŞB.        ŞUBE TOPLAMI :      0.00      100.01      100.01 ALACAK\n"
        )
        self.assertFalse(p.oku_halkbank_txt(self._yaz(icerik)).sagl_tamam)


class TestKomisyon(unittest.TestCase):
    def test_manuel_iki_format(self):
        kayitlar = p.oku_manuel_liste("31;1.250,00\n# yorum\n05061606;Erdal Alp;500\n0045\t75,5\n", "04.11.2026")
        self.assertEqual(len(kayitlar), 3)
        self.assertEqual((kayitlar[0].ortak_kodu, kayitlar[0].tutar), ("000031", Decimal("1250.00")))
        self.assertEqual((kayitlar[1].uye_must_no, kayitlar[1].ad_soyad), ("05061606", "ERDAL ALP"))
        self.assertEqual(kayitlar[2].tutar, Decimal("75.50"))
        self.assertTrue(all(k.txn == "KOM" for k in kayitlar))

    def test_hatali_manuel(self):
        with self.assertRaises(ValueError):
            p.oku_manuel_liste("sadece_bir_alan")


@unittest.skipUnless(ORNEK, "Örnek PKOPI021 dosyası yok")
class TestOrnekDosya(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = p.oku_halkbank_txt(ORNEK[0])

    def test_saglama(self):
        self.assertTrue(self.s.sagl_tamam, self.s.uyarilar)
        self.assertEqual(self.s.hesaplanan_tahsilat, self.s.sube_toplami_tahsilat)

    def test_sayilar(self):
        self.assertEqual(len(self.s.kayitlar), 43)
        self.assertEqual(len(self.s.islenecekler), 42)
        self.assertEqual(self.s.sube_toplami_tahsilat, Decimal("1089644.63"))

    def test_isimler(self):
        adlar = {k.kp_no: k.ad_soyad for k in self.s.kayitlar}
        self.assertEqual(adlar["0181-KP011785"], "ERDAL ALP")
        self.assertEqual(adlar["0181-KP012070"], "ZEHRİBAN DÜNDAR")
        self.assertEqual(adlar["0181-KP010351"], "HÜSEYİN FERHAT KA")
        self.assertFalse([k for k in self.s.kayitlar if k.uyari])

    def test_ayni_kisi_iki_kp(self):
        besin = [k for k in self.s.kayitlar if k.uye_must_no == "27534284"]
        self.assertEqual([k.kp_no for k in besin], ["0181-KP010750", "0181-KP010751"])


class TestCokluDekont(unittest.TestCase):
    def test_coklu_dekont_grupla(self):
        k1 = p.Kayit(1, "05.10.2026", "111", "Ahmet", "KP1", Decimal("100.00"))
        k2 = p.Kayit(2, "05.10.2026", "222", "Mehmet", "KP2", Decimal("200.00"))
        k3 = p.Kayit(3, "06.10.2026", "333", "Ali", "KP3", Decimal("300.00"))
        gruplar = p.coklu_dekont_grupla([k1, k2, k3])
        self.assertEqual(len(gruplar), 2)
        self.assertEqual(len(gruplar["05.10.2026"]), 2)
        self.assertEqual(len(gruplar["06.10.2026"]), 1)

    def test_coklu_dekont_tespit_ve_sayim(self):
        k1 = p.Kayit(1, "05.10.2026", "111", "Ahmet", "KP1", Decimal("100.00"))
        k2 = p.Kayit(2, "05.10.2026", "111", "Ahmet", "KP2", Decimal("150.00"))
        k3 = p.Kayit(3, "05.10.2026", "222", "Mehmet", "KP3", Decimal("200.00"))
        coklu = p.coklu_dekont_tespit_et([k1, k2, k3])
        self.assertEqual(len(coklu), 1)
        self.assertEqual(p.ayni_uye_coklu_dekont_sayisi([k1, k2, k3]), 2)

    def test_coklu_dekont_birlestir(self):
        k1 = p.Kayit(1, "05.10.2026", "111", "Ahmet", "KP1", Decimal("100.00"), kullandirim=Decimal("50.00"))
        k2 = p.Kayit(2, "05.10.2026", "111", "Ahmet", "KP2", Decimal("150.00"), kullandirim=Decimal("75.00"))
        k3 = p.Kayit(3, "05.10.2026", "222", "Mehmet", "KP3", Decimal("200.00"))
        birlestirilmis = p.coklu_dekont_birlestir([k1, k2, k3])
        self.assertEqual(len(birlestirilmis), 2)
        ahmet = birlestirilmis[0]
        self.assertEqual(ahmet.tutar, Decimal("250.00"))
        self.assertEqual(ahmet.kullandirim, Decimal("125.00"))
        self.assertEqual(ahmet.kp_no, "KP1 + KP2")
        self.assertIn("birleştirildi", ahmet.uyari)
        self.assertEqual(birlestirilmis[1].tutar, Decimal("200.00"))

    def test_en_kucuk_tarih_sec(self):
        tarihler = ["25.10.2026", "23.10.2026", "24.10.2026"]
        self.assertEqual(p.en_kucuk_tarih_sec(tarihler), "23.10.2026")
        self.assertEqual(p.en_kucuk_tarih_sec(["15.11.2026"]), "15.11.2026")
        self.assertEqual(p.en_kucuk_tarih_sec(["08.09.2026", "02.09.2026", "05.09.2026"]), "02.09.2026")
        # Ay sonu + ay başı birleşik raporlarda kronolojik olarak en eski tarihi seçmeli
        self.assertEqual(p.en_kucuk_tarih_sec(["01.11.2026", "31.10.2026", "30.10.2026"]), "30.10.2026")
        self.assertEqual(p.en_kucuk_tarih_sec(["02.01.2027", "30.12.2026"]), "30.12.2026")

    def test_tarihli_toplam_ve_ondalik_kod_duzeltmeleri(self):
        self.assertEqual(p.ortak_kodu_normalize("31.0"), "000031")
        icerik = (
            "2026-10-31 05061606 ERDAL ALP   0181-KP011785      0.00      500.00 KPGK  181 KP011785 5061606 ERDAL ALP\n"
            "2026-10-31 TARIHLI TOPLAM : 0.00 500.00\n"
            "X ŞB.        ŞUBE TOPLAMI :      0.00      500.00      500.00 ALACAK\n"
        )
        with tempfile.TemporaryDirectory() as d:
            yol = Path(d) / "tarihli_toplam.txt"
            yol.write_text(icerik, encoding="windows-1254")
            sonuc = p.oku_halkbank_txt(yol)
        self.assertTrue(sonuc.sagl_tamam, sonuc.uyarilar)
        self.assertEqual(len(sonuc.kayitlar), 1)

    def test_rapor_birlestir(self):
        k1 = p.Kayit(1, "25.10.2026", "111", "Ahmet", "KP1", Decimal("100.00"), kullandirim=Decimal("50.00"))
        r1 = p.RaporSonucu(
            kayitlar=[k1],
            sube_toplami_tahsilat=Decimal("100.00"),
            sube_toplami_kullandirim=Decimal("50.00"),
            hesaplanan_tahsilat=Decimal("100.00"),
            hesaplanan_kullandirim=Decimal("50.00"),
            sagl_tamam=True,
        )
        k2 = p.Kayit(1, "23.10.2026", "222", "Mehmet", "KP2", Decimal("200.00"), kullandirim=Decimal("100.00"))
        r2 = p.RaporSonucu(
            kayitlar=[k2],
            sube_toplami_tahsilat=Decimal("200.00"),
            sube_toplami_kullandirim=Decimal("100.00"),
            hesaplanan_tahsilat=Decimal("200.00"),
            hesaplanan_kullandirim=Decimal("100.00"),
            sagl_tamam=True,
        )
        birlesik = p.rapor_birlestir(r1, r2)
        self.assertEqual(len(birlesik.kayitlar), 2)
        self.assertEqual(birlesik.kayitlar[0].sira, 1)
        self.assertEqual(birlesik.kayitlar[1].sira, 2)
        self.assertEqual(birlesik.sube_toplami_tahsilat, Decimal("300.00"))
        self.assertEqual(birlesik.hesaplanan_tahsilat, Decimal("300.00"))
        self.assertTrue(birlesik.sagl_tamam)

    def test_rapor_gun_filtrele_cok_gunlu_txt(self):
        icerik = (
            "2026-10-30 05061606 ERDAL ALP   0181-KP011785      0.00      500.00 KPGK  181 KP011785 5061606 ERDAL ALP\n"
            "2026-10-31 05061607 VELI KAYA   0181-KP011786      0.00      250.00 KPGK  181 KP011786 5061607 VELI KAYA\n"
            "2026-11-01 05061608 ALI DEMIR   0181-KP011787      0.00      300.00 KPGK  181 KP011787 5061608 ALI DEMIR\n"
            "X ŞB.        ŞUBE TOPLAMI :      0.00    1,050.00    1,050.00 ALACAK\n"
        )
        with tempfile.TemporaryDirectory() as d:
            yol = Path(d) / "birlesik.txt"
            yol.write_text(icerik, encoding="windows-1254")
            tam = p.oku_halkbank_txt(yol)
        suzulmus = p.rapor_gun_filtrele(tam, ["30.10.2026", "31.10.2026"])
        self.assertEqual(len(suzulmus.kayitlar), 2)
        self.assertEqual([k.sira for k in suzulmus.kayitlar], [1, 2])
        self.assertEqual(suzulmus.hesaplanan_tahsilat, Decimal("750.00"))
        self.assertEqual(suzulmus.sube_toplami_tahsilat, Decimal("750.00"))
        self.assertTrue(suzulmus.sagl_tamam)


if __name__ == "__main__":
    unittest.main()

