"""Normal Takip (TAKIP) ve Takip Tahsilatı (TKTH) ayrıştırma, muhasebe ve ayrı fiş testleri."""
import threading
import unittest
from decimal import Decimal

import browser as b
import parser as p
from ayarlar import Ayarlar
from sahte_fis import SahteFis


def _dh(kod: str, ad: str, did: str | None = None) -> b.DetayHesap:
    return b.DetayHesap(
        ID=did or f"D{kod}",
        KOD=kod.zfill(6),
        ACIKLAMA=ad,
        TIP="4",
    )


def _takip_calistir(girdiler, *, tarih="16.11.2026", bakiye_haritasi=None, oto_kaydet=False, ayar=None):
    sahte = SahteFis(bakiye_haritasi=bakiye_haritasi)
    toplam = sum((k.tutar for k, _ in girdiler), Decimal("0.00"))
    loglar = []
    olaylar = []
    motor = b.TakipMotoru(
        sahte, [], loglar.append, threading.Event(),
        lambda *a: olaylar.append(a), ayar=ayar or Ayarlar(),
    )
    sonuc = motor.calistir(girdiler, tarih, toplam, oto_kaydet=oto_kaydet)
    dolu_satirlar = [r for r in sahte.rows if r["hesapid"]]
    return sahte, sonuc, dolu_satirlar, loglar, olaylar


def _kom_calistir(girdiler, *, tarih="16.11.2026", oto_kaydet=False, ayar=None):
    sahte = SahteFis()
    toplam = sum((k.tutar for k, _ in girdiler), Decimal("0.00"))
    motor = b.KomisyonMotoru(
        sahte, [], lambda m: None, threading.Event(), None, ayar=ayar or Ayarlar(),
    )
    sonuc = motor.calistir(girdiler, tarih, toplam, oto_kaydet=oto_kaydet)
    dolu_satirlar = [r for r in sahte.rows if r["hesapid"]]
    return sahte, sonuc, dolu_satirlar


class TakipParserTest(unittest.TestCase):
    def test_murat_gurbuz_coklu_faiz_toplama(self):
        metin = (
            "TAKIP_AP;44801111;MURAT GÜRBÜZ;KP011528;41.666,66\n"
            "TAKIP_FAIZ;44801111;MURAT GÜRBÜZ;KP011528;26.425,11\n"
            "TAKIP_FAIZ;44801111;MURAT GÜRBÜZ;KP011528;833,34\n"
        )
        kayitlar = p.oku_birlesik_liste(metin, "16.11.2026")
        self.assertEqual(len(kayitlar), 1)
        k = kayitlar[0]
        self.assertEqual(k.txn, "TAKIP")
        self.assertEqual(k.uye_must_no, "44801111")
        self.assertEqual(k.ad_soyad, "MURAT GÜRBÜZ")
        self.assertEqual(k.kp_no, "KP011528")
        self.assertIsInstance(k.anapara, Decimal)
        self.assertIsInstance(k.faiz, Decimal)
        self.assertIsInstance(k.tutar, Decimal)
        self.assertEqual(k.anapara, Decimal("41666.66"))
        self.assertEqual(k.faiz, Decimal("27258.45"))
        self.assertEqual(k.tutar, Decimal("68925.11"))

    def test_ayni_kisi_farkli_kp_ayri_kayit(self):
        metin = (
            "TAKIP_AP;44803566;SEDAT DOĞAN;KP001;62.500,00\n"
            "TAKIP_FAIZ;44803566;SEDAT DOĞAN;KP001;70.640,18\n"
            "TAKIP_AP;44803566;SEDAT DOĞAN;KP002;10.000,00\n"
        )
        kayitlar = p.oku_birlesik_liste(metin, "16.11.2026")
        self.assertEqual(len(kayitlar), 2)
        self.assertEqual(kayitlar[0].kp_no, "KP001")
        self.assertEqual(kayitlar[0].anapara, Decimal("62500.00"))
        self.assertEqual(kayitlar[0].faiz, Decimal("70640.18"))
        self.assertEqual(kayitlar[1].kp_no, "KP002")
        self.assertEqual(kayitlar[1].anapara, Decimal("10000.00"))
        self.assertEqual(kayitlar[1].faiz, Decimal("0.00"))

    def test_oku_manuel_liste_birlesik_ve_eski_uyumu(self):
        metin = (
            "KOM;44802222;VELİ KAYA;468,75\n"
            "44803333;ALİ DEMİR;250,00\n"
            "TAKİP_AP;44801111;MURAT GÜRBÜZ;KP011528;41.666,66\n"
            "TAKİP_FAİZ;44801111;MURAT GÜRBÜZ;KP011528;27.258,45\n"
            "TKTH_AP;44805116;FIRAT TAŞ;44.500,00\n"
            "TKTH_FAIZ;44805116;FIRAT TAŞ;15.982,96\n"
        )
        kayitlar = p.oku_manuel_liste(metin, "16.11.2026")
        self.assertEqual([k.txn for k in kayitlar], ["KOM", "KOM", "TAKIP", "TKTH"])
        self.assertEqual(kayitlar[0].tutar, Decimal("468.75"))
        self.assertEqual(kayitlar[1].tutar, Decimal("250.00"))
        self.assertEqual(kayitlar[2].tutar, Decimal("68925.11"))
        self.assertEqual(kayitlar[3].anapara, Decimal("44500.00"))
        self.assertEqual(kayitlar[3].faiz, Decimal("15982.96"))

    def test_tkth_sadece_anapara_veya_sadece_faiz(self):
        metin = (
            "TKTH_AP;10000001;BİRİNCİ ÜYE;5.000,00\n"
            "TKTH_FAIZ;10000002;İKİNCİ ÜYE;1.250,50\n"
        )
        kayitlar = p.oku_birlesik_liste(metin, "16.11.2026")
        self.assertEqual(len(kayitlar), 2)
        self.assertEqual(kayitlar[0].anapara, Decimal("5000.00"))
        self.assertEqual(kayitlar[0].faiz, Decimal("0.00"))
        self.assertEqual(kayitlar[1].anapara, Decimal("0.00"))
        self.assertEqual(kayitlar[1].faiz, Decimal("1250.50"))


class TakipMuhasebeTest(unittest.TestCase):
    def test_tkth_faiz_bol_kurallari(self):
        # Fırat Taş: 15.982,96 ödeme, 11.780,99 kalan borç -> 4.201,97 geçmiş gün faiz
        self.assertEqual(
            b.tkth_faiz_bol(Decimal("15982.96"), Decimal("11780.99")),
            (Decimal("11780.99"), Decimal("4201.97")),
        )
        # İbrahim Boybay: kalan borç >= ödeme -> tamamı 120.02.001, 649.01 yok
        self.assertEqual(
            b.tkth_faiz_bol(Decimal("5000.00"), Decimal("12500.00")),
            (Decimal("5000.00"), Decimal("0.00")),
        )
        # Kalan borç eşit
        self.assertEqual(
            b.tkth_faiz_bol(Decimal("5000.00"), Decimal("5000.00")),
            (Decimal("5000.00"), Decimal("0.00")),
        )
        # Kalan borç 0 -> tamamı 649.01
        self.assertEqual(
            b.tkth_faiz_bol(Decimal("3200.45"), Decimal("0.00")),
            (Decimal("0.00"), Decimal("3200.45")),
        )
        # Alacak bakiye (negatif borç) -> tamamı 649.01
        self.assertEqual(
            b.tkth_faiz_bol(Decimal("3200.45"), Decimal("-500.00")),
            (Decimal("0.00"), Decimal("3200.45")),
        )

    def test_murat_gurbuz_takip_4_satir(self):
        kayitlar = p.oku_birlesik_liste(
            "TAKIP_AP;44801111;MURAT GÜRBÜZ;KP011528;41.666,66\n"
            "TAKIP_FAIZ;44801111;MURAT GÜRBÜZ;KP011528;26.425,11\n"
            "TAKIP_FAIZ;44801111;MURAT GÜRBÜZ;KP011528;833,34\n",
            "16.11.2026",
        )
        dh = _dh("008123", "MURAT GÜRBÜZ")
        sahte, sonuc, satirlar, _, _ = _takip_calistir([(kayitlar[0], dh)], oto_kaydet=True)
        self.assertTrue(sonuc.kaydedildi)
        self.assertEqual(len(sahte.kayitli), 1)
        kayitli_satirlar = sahte.kayitli[0]["rows"]
        self.assertEqual(len(kayitli_satirlar), 4)
        beklenen_aciklama = "TAKİP 8123 MURAT GÜRBÜZ"
        self.assertEqual(
            [(r["hesapno"], r["detayno"], r["borc"], r["alacak"], r["aciklama"]) for r in kayitli_satirlar],
            [
                ("10201001001", "001", "0,00", "41.666,66", beklenen_aciklama),
                ("12001001", "008123", "41.666,66", "0,00", beklenen_aciklama),
                ("10201002", "004", "0,00", "27.258,45", beklenen_aciklama),
                ("12002001", "008123", "27.258,45", "0,00", beklenen_aciklama),
            ],
        )

    def test_takip_faizsiz_sadece_2_satir(self):
        kayitlar = p.oku_birlesik_liste(
            "TAKIP_AP;44809999;MEHMET YILMAZ;KP099;15.000,00\n"
            "TAKIP_FAIZ;44809999;MEHMET YILMAZ;KP099;0,00\n",
            "16.11.2026",
        )
        dh = _dh("009999", "MEHMET YILMAZ")
        sahte, sonuc, satirlar, _, _ = _takip_calistir([(kayitlar[0], dh)])
        self.assertEqual(len(satirlar), 2)
        self.assertEqual([r["hesapno"] for r in satirlar], ["10201001001", "12001001"])
        self.assertEqual(satirlar[0]["alacak"], "15.000,00")
        self.assertEqual(satirlar[1]["borc"], "15.000,00")

    def test_ibrahim_boybay_kalan_borc_yeterli_649_acmaz(self):
        kayitlar = p.oku_birlesik_liste(
            "TKTH_AP;44808091;İBRAHİM BOYBAY;62.500,00\n"
            "TKTH_FAIZ;44808091;İBRAHİM BOYBAY;37.500,00\n",
            "16.11.2026",
        )
        dh = _dh("008091", "İBRAHİM BOYBAY", did="IB8091")
        sahte, sonuc, satirlar, _, _ = _takip_calistir(
            [(kayitlar[0], dh)],
            bakiye_haritasi={("12002001", "IB8091"): Decimal("45000.00")},
        )
        beklenen_aciklama = "TK.TH.8091 İBRAHİM BOYBAY"
        self.assertEqual(len(satirlar), 4)
        self.assertFalse(any(r["hesapno"] == "64901" for r in satirlar))
        self.assertEqual(
            [(r["hesapno"], r["detayno"], r["borc"], r["alacak"], r["aciklama"]) for r in satirlar],
            [
                ("10201001001", "001", "62.500,00", "0,00", beklenen_aciklama),
                ("12001001", "008091", "0,00", "62.500,00", beklenen_aciklama),
                ("10201002", "004", "37.500,00", "0,00", beklenen_aciklama),
                ("12002001", "008091", "0,00", "37.500,00", beklenen_aciklama),
            ],
        )

    def test_firat_tas_kismi_faiz_bolme_649(self):
        kayitlar = p.oku_birlesik_liste(
            "TKTH_AP;44805116;FIRAT TAŞ;44.500,00\n"
            "TKTH_FAIZ;44805116;FIRAT TAŞ;15.982,96\n",
            "16.11.2026",
        )
        dh = _dh("005116", "FIRAT TAŞ", did="FT5116")
        sahte, sonuc, satirlar, _, _ = _takip_calistir(
            [(kayitlar[0], dh)],
            bakiye_haritasi={("12002001", "FT5116"): Decimal("11780.99")},
        )
        beklenen_aciklama = "TK.TH.5116 FIRAT TAŞ"
        self.assertEqual(len(satirlar), 5)
        self.assertEqual(
            [(r["hesapno"], r["detayno"], r["borc"], r["alacak"], r["aciklama"]) for r in satirlar],
            [
                ("10201001001", "001", "44.500,00", "0,00", beklenen_aciklama),
                ("12001001", "005116", "0,00", "44.500,00", beklenen_aciklama),
                ("10201002", "004", "15.982,96", "0,00", beklenen_aciklama),
                ("12002001", "005116", "0,00", "11.780,99", beklenen_aciklama),
                ("64901", "005116", "0,00", "4.201,97", beklenen_aciklama),
            ],
        )

    def test_kalan_borc_sifir_tamami_649(self):
        kayitlar = p.oku_birlesik_liste(
            "TKTH_FAIZ;44805091;MAHMUT YÜCEL;3.250,00\n",
            "16.11.2026",
        )
        dh = _dh("005091", "MAHMUT YÜCEL", did="MY5091")
        sahte, sonuc, satirlar, _, _ = _takip_calistir(
            [(kayitlar[0], dh)],
            bakiye_haritasi={("12002001", "MY5091"): Decimal("0.00")},
        )
        beklenen_aciklama = "TK.TH.5091 MAHMUT YÜCEL"
        self.assertEqual(len(satirlar), 2)
        self.assertFalse(any(r["hesapno"] == "12002001" for r in satirlar))
        self.assertEqual(
            [(r["hesapno"], r["detayno"], r["borc"], r["alacak"], r["aciklama"]) for r in satirlar],
            [
                ("10201002", "004", "3.250,00", "0,00", beklenen_aciklama),
                ("64901", "005091", "0,00", "3.250,00", beklenen_aciklama),
            ],
        )

    def test_kritik_kom_takip_fisinde_reddedilir(self):
        metin = (
            "KOM;44801001;KOM ÜYE;400,00\n"
            "TAKIP_AP;44801002;TAKİP ÜYE;KP1;10.000,00\n"
        )
        kayitlar = p.oku_birlesik_liste(metin, "16.11.2026")
        with self.assertRaises(b.TahsilatHatasi):
            _takip_calistir([
                (kayitlar[0], _dh("001001", "KOM ÜYE")),
                (kayitlar[1], _dh("001002", "TAKİP ÜYE")),
            ])

    def test_kritik_siralama_once_tum_takip_sonra_tum_tkth(self):
        metin = (
            "TKTH_AP;44805116;FIRAT TAŞ;44.500,00\n"
            "TAKIP_AP;44808192;SEDAT DOĞAN;KP1;62.500,00\n"
            "TKTH_AP;44808091;İBRAHİM BOYBAY;20.000,00\n"
            "TAKIP_AP;44807223;FATOŞ İLHAN;KP2;8.024,48\n"
        )
        kayitlar = p.oku_birlesik_liste(metin, "16.11.2026")
        girdiler = [
            (kayitlar[0], _dh("005116", "FIRAT TAŞ")),
            (kayitlar[1], _dh("008192", "SEDAT DOĞAN")),
            (kayitlar[2], _dh("008091", "İBRAHİM BOYBAY")),
            (kayitlar[3], _dh("007223", "FATOŞ İLHAN")),
        ]
        sahte, sonuc, satirlar, _, _ = _takip_calistir(girdiler)
        aciklamalar = [r["aciklama"] for r in satirlar]
        # Önce tüm TAKİP kayıtları (Sedat, Fatoş), ardından tüm TK.TH. kayıtları (Fırat, İbrahim)
        self.assertEqual(
            aciklamalar,
            [
                "TAKİP 8192 SEDAT DOĞAN",
                "TAKİP 8192 SEDAT DOĞAN",
                "TAKİP 7223 FATOŞ İLHAN",
                "TAKİP 7223 FATOŞ İLHAN",
                "TK.TH.5116 FIRAT TAŞ",
                "TK.TH.5116 FIRAT TAŞ",
                "TK.TH.8091 İBRAHİM BOYBAY",
                "TK.TH.8091 İBRAHİM BOYBAY",
            ],
        )

    def test_ayri_fis_akisi_kom_ve_takip_birlikte_karismaz(self):
        metin = (
            "KOM;44802222;VELİ KAYA;468,75\n"
            "44803333;ALİ DEMİR;250,00\n"
            "TAKIP_AP;44808192;SEDAT DOĞAN;KP1;62.500,00\n"
            "TAKIP_FAIZ;44808192;SEDAT DOĞAN;KP1;1.000,00\n"
            "TKTH_FAIZ;44808192;SEDAT DOĞAN;1.200,00\n"
        )
        kayitlar = p.oku_birlesik_liste(metin, "16.11.2026")
        kom_girdi = [
            (kayitlar[0], _dh("002222", "VELİ KAYA")),
            (kayitlar[1], _dh("003333", "ALİ DEMİR")),
        ]
        takip_girdi = [
            (kayitlar[2], _dh("008192", "SEDAT DOĞAN", did="SD8192")),
            (kayitlar[3], _dh("008192", "SEDAT DOĞAN", did="SD8192")),
        ]

        # 1. Fiş: Sadece KOM
        sahte_kom, sonuc_kom, _ = _kom_calistir(kom_girdi, oto_kaydet=True)
        self.assertTrue(sonuc_kom.kaydedildi)
        self.assertEqual(len(sahte_kom.kayitli[0]["rows"]), 3)
        self.assertEqual(sahte_kom.kayitli[0]["rows"][0]["borc"], "718,75")

        # 2. Fiş: Sadece TAKİP + TK.TH. (fiş içi 1.000 TL 120.02.001 borcu TK.TH.'de hesaba katılır)
        sahte_tk, sonuc_tk, _, _, _ = _takip_calistir(
            takip_girdi,
            bakiye_haritasi={("12002001", "SD8192"): Decimal("0.00")},
            oto_kaydet=True,
        )
        self.assertTrue(sonuc_tk.kaydedildi)
        rows = sahte_tk.kayitli[0]["rows"]
        # TAKİP: 4 satır + TK.TH. FAİZ: 102.01.002 (1.200) + 120.02.001 (1.000 fiş içi!) + 649.01 (200)
        self.assertEqual(len(rows), 7)
        self.assertEqual(rows[4]["hesapno"], "10201002")
        self.assertEqual(rows[4]["borc"], "1.200,00")
        self.assertEqual(rows[5]["hesapno"], "12002001")
        self.assertEqual(rows[5]["alacak"], "1.000,00")
        self.assertEqual(rows[6]["hesapno"], "64901")
        self.assertEqual(rows[6]["alacak"], "200,00")


class GuclendirmeFonuTest(unittest.TestCase):
    def test_takip_guc_ap_faiz_sirali_6_satir(self):
        metin = (
            "TAKIP_AP;44808192;SEDAT DOĞAN;KP01;10.000,00\n"
            "TAKİP_GÜÇ;44808192;SEDAT DOĞAN;KP01;5.000,00\n"
            "TAKIP_FAIZ;44808192;SEDAT DOĞAN;KP01;1.250,50\n"
        )
        kayitlar = p.oku_manuel_liste(metin, "16.11.2026")
        self.assertEqual(len(kayitlar), 1)
        k = kayitlar[0]
        self.assertEqual(k.anapara, Decimal("10000.00"))
        self.assertEqual(k.guclendirme, Decimal("5000.00"))
        self.assertEqual(k.guclendirme_kalemleri, [Decimal("5000.00")])
        self.assertEqual(k.faiz, Decimal("1250.50"))
        self.assertEqual(k.tutar, Decimal("16250.50"))

        dh = _dh("008192", "SEDAT DOĞAN")
        sahte, sonuc, satirlar, _, _ = _takip_calistir([(k, dh)], oto_kaydet=True)
        self.assertTrue(sonuc.kaydedildi)
        beklenen = "TAKİP 8192 SEDAT DOĞAN"
        self.assertEqual(
            [(r["hesapno"], r["detayno"], r["borc"], r["alacak"], r["aciklama"]) for r in sahte.kayitli[0]["rows"]],
            [
                ("10201001001", "001", "0,00", "10.000,00", beklenen),
                ("12001001", "008192", "10.000,00", "0,00", beklenen),
                ("10201001003", "003", "0,00", "5.000,00", beklenen),
                ("12001003", "008192", "5.000,00", "0,00", beklenen),
                ("10201002", "004", "0,00", "1.250,50", beklenen),
                ("12002001", "008192", "1.250,50", "0,00", beklenen),
            ],
        )

    def test_tkth_coklu_guc_kalemi_korunur_ve_bloke_guc_faiz_sirasi(self):
        metin = (
            "TKTH_FAIZ;44805116;FIRAT TAŞ;4.000,00\n"
            "TKTH_GUC;44805116;FIRAT TAŞ;62.370,68\n"
            "TKTH_AP;44805116;FIRAT TAŞ;15.000,00\n"
            "TKTH_GUC;44805116;FIRAT TAŞ;900,00\n"
        )
        kayitlar = p.oku_birlesik_liste(metin, "16.11.2026")
        self.assertEqual(len(kayitlar), 1)
        k = kayitlar[0]
        self.assertEqual(k.anapara, Decimal("15000.00"))
        self.assertEqual(k.guclendirme, Decimal("63270.68"))
        self.assertEqual(k.guclendirme_kalemleri, [Decimal("62370.68"), Decimal("900.00")])
        self.assertEqual(k.faiz, Decimal("4000.00"))
        self.assertEqual(k.tutar, Decimal("82270.68"))

        dh = _dh("005116", "FIRAT TAŞ", did="FT5116")
        sahte, sonuc, satirlar, _, _ = _takip_calistir(
            [(k, dh)],
            bakiye_haritasi={("12002001", "FT5116"): Decimal("10000.00")},
            oto_kaydet=True,
        )
        self.assertTrue(sonuc.kaydedildi)
        beklenen = "TK.TH.5116 FIRAT TAŞ"
        # Aynı kişi bloğu içinde: Bloke (AP) -> Güçlendirme #1 (62.370,68) -> Güçlendirme #2 (900,00) -> Faiz
        self.assertEqual(
            [(r["hesapno"], r["detayno"], r["borc"], r["alacak"], r["aciklama"]) for r in sahte.kayitli[0]["rows"]],
            [
                ("10201001001", "001", "15.000,00", "0,00", beklenen),
                ("12001001", "005116", "0,00", "15.000,00", beklenen),
                ("10201001003", "003", "62.370,68", "0,00", beklenen),
                ("12001003", "005116", "0,00", "62.370,68", beklenen),
                ("10201001003", "003", "900,00", "0,00", beklenen),
                ("12001003", "005116", "0,00", "900,00", beklenen),
                ("10201002", "004", "4.000,00", "0,00", beklenen),
                ("12002001", "005116", "0,00", "4.000,00", beklenen),
            ],
        )

    def test_karisik_fis_siralamasi_once_normal_takipler_sonra_tahsilatlar(self):
        metin = (
            "TKTH_GUC;44805116;FIRAT TAŞ;900,00\n"
            "TAKIP_GUC;44808192;SEDAT DOĞAN;KP01;2.500,00\n"
            "TKTH_FAIZ;44805116;FIRAT TAŞ;300,00\n"
            "TAKIP_FAIZ;44808192;SEDAT DOĞAN;KP01;400,00\n"
            "TKTH_AP;44805116;FIRAT TAŞ;1.000,00\n"
            "TAKIP_AP;44808192;SEDAT DOĞAN;KP01;5.000,00\n"
        )
        kayitlar = p.oku_birlesik_liste(metin, "16.11.2026")
        self.assertEqual([k.txn for k in kayitlar], ["TKTH", "TAKIP"])
        girdiler = [
            (kayitlar[0], _dh("005116", "FIRAT TAŞ", did="FT5116")),
            (kayitlar[1], _dh("008192", "SEDAT DOĞAN", did="SD8192")),
        ]
        sahte, sonuc, _, _, _ = _takip_calistir(
            girdiler,
            bakiye_haritasi={("12002001", "FT5116"): Decimal("500.00")},
            oto_kaydet=True,
        )
        self.assertTrue(sonuc.kaydedildi)
        ozet = [(r["hesapno"], r["aciklama"]) for r in sahte.kayitli[0]["rows"]]
        self.assertEqual(
            ozet,
            [
                ("10201001001", "TAKİP 8192 SEDAT DOĞAN"),
                ("12001001", "TAKİP 8192 SEDAT DOĞAN"),
                ("10201001003", "TAKİP 8192 SEDAT DOĞAN"),
                ("12001003", "TAKİP 8192 SEDAT DOĞAN"),
                ("10201002", "TAKİP 8192 SEDAT DOĞAN"),
                ("12002001", "TAKİP 8192 SEDAT DOĞAN"),
                ("10201001001", "TK.TH.5116 FIRAT TAŞ"),
                ("12001001", "TK.TH.5116 FIRAT TAŞ"),
                ("10201001003", "TK.TH.5116 FIRAT TAŞ"),
                ("12001003", "TK.TH.5116 FIRAT TAŞ"),
                ("10201002", "TK.TH.5116 FIRAT TAŞ"),
                ("12002001", "TK.TH.5116 FIRAT TAŞ"),
            ],
        )

    def test_oturum_kaydet_yukle_guclendirme_kalemlerini_korur(self):
        import tempfile
        from pathlib import Path
        import app

        kayitlar = p.oku_birlesik_liste(
            "TKTH_GUC;44805116;FIRAT TAŞ;62.370,68\n"
            "TKTH_GUC;44805116;FIRAT TAŞ;900,00\n",
            "16.11.2026",
        )
        with tempfile.TemporaryDirectory() as tmp:
            yol = Path(tmp) / "son_oturum.json"
            app.oturum_kaydet(kayitlar, "BIRLESIK", "BİRLEŞİK | 1 TK.TH.", yol=yol)
            yuk = app.oturum_yukle(yol=yol)
            self.assertIsNotNone(yuk)
            k = yuk["kayitlar"][0]
            self.assertEqual(k.guclendirme, Decimal("63270.68"))
            self.assertEqual(k.guclendirme_kalemleri, [Decimal("62370.68"), Decimal("900.00")])
            self.assertEqual(k.tutar, Decimal("63270.68"))

            taslak_yol = Path(tmp) / "taslak.json"
            app.taslak_kaydet(kayitlar, "16.11.2026", yol=taslak_yol, mod="BIRLESIK")
            t_yuk = app.taslak_yukle(yol=taslak_yol)
            self.assertIsNotNone(t_yuk)
            tk = t_yuk[0][0]
            self.assertEqual(tk.guclendirme, Decimal("63270.68"))
            self.assertEqual(tk.guclendirme_kalemleri, [Decimal("62370.68"), Decimal("900.00")])


class YeniOzelliklerVeDenetimTest(unittest.TestCase):
    def test_tarih_komutu_tek_ve_coklu_en_dusuk(self):
        metin = (
            "TARIH;28.11.2026\n"
            "TARİH;26.11.2026\n"
            "TAKIP_AP;44808192;SEDAT DOĞAN;KP01;10.000,00\n"
            "KOM;44802222;VELİ KAYA;300,00\n"
        )
        en_eski, tum = p.tarih_komutlarini_coz(metin)
        self.assertEqual(en_eski, "26.11.2026")
        self.assertEqual(tum, ["28.11.2026", "26.11.2026"])

        kayitlar = p.oku_manuel_liste(metin, "01.01.2027")
        self.assertEqual([k.txn for k in kayitlar], ["TAKIP", "KOM"])
        self.assertEqual(kayitlar[0].islem_tarihi, "26.11.2026")
        self.assertEqual(kayitlar[1].islem_tarihi, "26.11.2026")

        with self.assertRaises(ValueError):
            p.tarih_komutlarini_coz("TARIH;99.99.2026\n")

    def test_cift_dogrulama_turkce_tolerans_ve_uyusmazlik_kilidi(self):
        # Türkçe karakter toleransı
        k_turkce = p.oku_birlesik_liste("TAKIP_AP;44808192;SEDAT DOGAN;KP1;1.000,00", "26.11.2026")[0]
        self.assertIsNone(b.isim_kod_dogrula(k_turkce, _dh("008192", "SEDAT DOĞAN")))

        # Uyuşmazlıkta KESİNLİKLE yazılmaz, loglanır ve diğer satırlarla bakiye 0,00 olur
        metin = (
            "TAKIP_AP;44801111;AHMET YILMAZ;KP1;5.000,00\n"
            "TAKIP_AP;44808192;SEDAT DOĞAN;KP2;2.000,00\n"
        )
        kayitlar = p.oku_birlesik_liste(metin, "26.11.2026")
        dh_yanlis = _dh("001111", "MEHMET DEMİR")
        dh_dogru = _dh("008192", "SEDAT DOĞAN")
        sahte, sonuc, satirlar, loglar, _ = _takip_calistir([
            (kayitlar[0], dh_yanlis),
            (kayitlar[1], dh_dogru),
        ])
        self.assertEqual(len(sonuc.atlananlar), 1)
        self.assertIn("AHMET YILMAZ", sonuc.atlananlar[0])
        self.assertIn("MEHMET DEMİR", sonuc.atlananlar[0])
        self.assertIn("İSİM/KOD UYUŞMAZLIĞI", sonuc.atlananlar[0])
        self.assertEqual(sonuc.yazilan, 1)
        self.assertEqual(len(satirlar), 2)
        self.assertEqual([r["aciklama"] for r in satirlar], ["TAKİP 8192 SEDAT DOĞAN", "TAKİP 8192 SEDAT DOĞAN"])

    def test_cift_kilit_uyusmazlik_coklu_ve_sifir_kayit(self):
        t = b.TokbysTarayici(log=lambda m: None)
        t.baglam = {"FirmaId": "F1", "FirmaYilId": "2026"}

        # 1) 8 haneli kod eşleşip isim uyuşmuyorsa DURUM_KONTROL
        k = p.oku_birlesik_liste("TAKIP_AP;44801111;AHMET YILMAZ;KP1;1.000,00", "26.11.2026")[0]
        t.detay_hesap_ara = lambda **kw: (
            [b.DetayHesap("ID1", "001111", "MEHMET DEMİR", "4", ["001111", "44801111", "MEHMET DEMİR"])]
            if kw.get("grup") else []
        )
        s = t.ortak_bul(k)
        self.assertEqual(s.durum, b.DURUM_KONTROL)
        self.assertIn("İSİM/KOD UYUŞMAZLIĞI", s.mesaj)
        self.assertIn("AHMET YILMAZ", s.mesaj)
        self.assertIn("MEHMET DEMİR", s.mesaj)

        # 2) Aynı kodla 2 uyumlu kayıt -> rastgele ilkini seçmez
        t._bellek.clear()
        k2 = p.oku_birlesik_liste("TAKIP_AP;44802222;VELİ KAYA;KP1;1.000,00", "26.11.2026")[0]
        t.detay_hesap_ara = lambda **kw: (
            [
                b.DetayHesap("ID1", "002222", "VELİ KAYA", "4", ["002222", "44802222"]),
                b.DetayHesap("ID2", "002223", "VELİ KAYA", "4", ["002223", "44802222"]),
            ]
            if kw.get("grup") else []
        )
        s2 = t.ortak_bul(k2)
        self.assertEqual(s2.durum, b.DURUM_COKLU)
        self.assertIsNone(s2.secilen)

        # 3) 8 haneli kodla 0 kayıt ama isimle 1 kayıt -> TAKIP için otomatik seçmez
        t._bellek.clear()
        k3 = p.oku_birlesik_liste("TAKIP_AP;44803333;ALİ CAN;KP1;1.000,00", "26.11.2026")[0]
        t.detay_hesap_ara = lambda **kw: (
            [b.DetayHesap("ID3", "003333", "ALİ CAN", "4", ["003333", "ALİ CAN"])]
            if kw.get("aciklama") else []
        )
        s3 = t.ortak_bul(k3)
        self.assertEqual(s3.durum, b.DURUM_KONTROL)
        self.assertIsNone(s3.secilen)

    def test_mahsup_fisi_turu_ve_tarih_esitleme(self):
        k = p.oku_birlesik_liste("TAKIP_AP;44808192;SEDAT DOĞAN;KP1;5.000,00", "26.11.2026")[0]
        dh = _dh("008192", "SEDAT DOĞAN")

        # Tahsil Fişi açılmışsa reddetmeli
        sahte_yanlis = SahteFis(fis_turu="3", fis_turu_ad="Tahsil Fişi")
        motor_y = b.TakipMotoru(sahte_yanlis, [], lambda m: None, threading.Event(), None, ayar=Ayarlar())
        with self.assertRaises(b.TahsilatHatasi):
            motor_y.calistir([(k, dh)], "26.11.2026", Decimal("5000.00"), oto_kaydet=False)

        # fis_tarihi_guncelle=True #FisTarih alanını eşitlemeli
        sahte = SahteFis()
        sahte.tarih = "01.01.2026"
        motor = b.TakipMotoru(sahte, [], lambda m: None, threading.Event(), None, ayar=Ayarlar())
        sonuc = motor.calistir([(k, dh)], "26.11.2026", Decimal("5000.00"), oto_kaydet=False, fis_tarihi_guncelle=True)
        self.assertEqual(sahte.tarih, "26.11.2026")
        self.assertEqual(sonuc.yazilan, 1)

    def test_firma_yil_degisince_onbellek_temizlenir(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            ek = b.EslesmeKaydi(Path(tmp) / "eslesme.json")
            dh_2025 = _dh("008192", "SEDAT DOĞAN", did="OLD2025")
            dh_2026 = _dh("008192", "SEDAT DOĞAN", did="NEW2026")
            ek.onbellek_kaydet("F1", dh_2025, must_no="44808192", firma_yil_id="2025")
            self.assertEqual(ek.onbellek_al("44808192", "F1", "2025").ID, "OLD2025")
            self.assertIsNone(ek.onbellek_al("44808192", "F1", "2026"))
            ek.onbellek_kaydet("F1", dh_2026, must_no="44808192", firma_yil_id="2026")
            self.assertEqual(ek.onbellek_al("44808192", "F1", "2026").ID, "NEW2026")

        t = b.TokbysTarayici(log=lambda m: None)
        t._baglam_guncelle({"FirmaId": "F1", "FirmaYilId": "2025"})
        t._bellek[("F1", "2025", "44808192", "SEDAT DOGAN")] = b.OrtakSonucu(b.DURUM_BULUNDU, "grup", dh_2025)
        t._baglam_guncelle({"FirmaId": "F1", "FirmaYilId": "2026"})
        self.assertEqual(t._bellek, {})

    def test_takip_parcali_ara_kayit(self):
        metin = "\n".join(
            f"TAKIP_AP;4480819{i};ÜYE {i};KP{i};1.000,00" for i in range(1, 5)
        )
        kayitlar = p.oku_birlesik_liste(metin, "26.11.2026")
        girdiler = [(k, _dh(f"00819{i}", f"ÜYE {i}")) for i, k in enumerate(kayitlar, start=1)]
        sahte, sonuc, _, _, _ = _takip_calistir(
            girdiler, tarih="26.11.2026", oto_kaydet=True, ayar=Ayarlar(parca_kisi=2)
        )
        self.assertTrue(sonuc.kaydedildi)
        self.assertEqual(sonuc.ara_kayit, 1)
        self.assertEqual(len(sahte.kayitli), 1)
        self.assertEqual(len(sahte.kayitli[0]["rows"]), 8)


if __name__ == "__main__":
    unittest.main()
