"""
Sahte TOKBYS Fiş sayfası (test altyapısı) — Fis.js davranışını taklit eder; ŞABLON KULLANILMAZ.

  * Yeni modda tablo 30 boş (hesapid='') satırla açılır; bot boş satırları siler, satırları FisSatir() gibi ekler.
  * Kaydet(): bakiye 0 değilse facebox hatası; Yeni modda 1 sn sonra yeni boş fiş + "« Önceki Fiş" linki,
    Guncelleme modda 1 sn sonra aynı fişi yeniden yükler (+30 boş satır, 50ms sonra aktif satır = 1).
  * « Önceki Fiş -> $.MDConfirm (#MDConfirmAlan) -> fiş Guncelleme modunda yüklenir.
  * FisBakiyesiniIslemSatirinaAktar(): aktif satırın kendi tutarı hariç fiş bakiye farkını aktif satıra yazar.
"""
from decimal import Decimal

import browser as b
from parser import tl


def blank(n=30):
    return [dict(hesapid="", hesapno="", detayid="", detayno="", borc="0,00", alacak="0,00", aciklama="")
            for _ in range(n)]


class SahteFis:
    def __init__(self, bozuk_tutar=False, eksik_hesaplar=(), kimlik="FIS", bakiye_haritasi=None,
                 fis_turu="1", fis_turu_ad="Mahsup Fişi"):
        self.saat = 0
        self.zamanlayici = []          # (vakit, fn, ajax)
        self.mod, self.fis_id = "Yeni", f"{kimlik}-1"
        self.fis_turu, self.fis_turu_ad = str(fis_turu), str(fis_turu_ad)
        self.kimlik = kimlik
        self.sayac = 1
        self.rows = blank()
        self.kayitli = []              # [{id, rows}]
        self.silinen_fisler = []       # [{id, rows}]
        self.sablonlar = []            # [{ad, fis_id, satir}]
        self.aciklama, self.tarih = "", "06.10.2026"
        self.degisiklik, self.aktif = False, -1
        self.facebox, self.popup, self.onceki = "", False, False
        self.bozuk_tutar = bozuk_tutar
        self.eksik_hesaplar = set(eksik_hesaplar)
        self.bakiye_haritasi = dict(bakiye_haritasi or {})
        self.cozulen = []
        self.hook = lambda sahte: None

    # ---- zaman ----
    def wait_for_timeout(self, ms):
        self.saat += ms
        for z in [z for z in self.zamanlayici if z[0] <= self.saat]:
            self.zamanlayici.remove(z)
            z[1]()
        self.hook(self)

    def _ertele(self, ms, fn, ajax=True):
        self.zamanlayici.append((self.saat + ms, fn, ajax))

    # ---- toplamlar ----
    def _toplam(self):
        bt = sum((b.tr_decimal(r["borc"]) for r in self.rows if r["hesapid"]), Decimal("0"))
        at = sum((b.tr_decimal(r["alacak"]) for r in self.rows if r["hesapid"]), Decimal("0"))
        return bt, at

    def _durum(self):
        bt, at = self._toplam()
        fark = bt - at
        return dict(
            islemTuru=self.mod, fisId=self.fis_id, duzenlenecek=True, sayfali=False, aktifSayfa=1,
            fisTuru=self.fis_turu, fisTuruAd=self.fis_turu_ad,
            degisiklik=self.degisiklik, kaydetDurum=True, aktifSatir=self.aktif,
            aciklama=self.aciklama, tarih=self.tarih, borcTop=tl(bt), alacakTop=tl(at),
            borcBak=tl(fark) if fark > 0 else "0,00", alacakBak=tl(-fark) if fark < 0 else "0,00",
            facebox=self.facebox, ajax=sum(1 for z in self.zamanlayici if z[2]), oncekiLink=self.onceki,
            satirlar=[dict(r, idx=i + 1) for i, r in enumerate(self.rows)])

    # ---- Playwright yüzeyi ----
    def evaluate(self, js, arg=None):
        if js is b._JS_FIS_DURUM:
            return self._durum()
        if js is b._JS_ACIKLAMA_YAZ:
            self.aciklama, self.degisiklik = arg, True
            return self.aciklama
        if js is b._JS_TARIH_YAZ:
            self.tarih, self.degisiklik = str(arg), True
            return self.tarih
        if js is b._JS_HESAP_COZ:
            self.cozulen.append(list(arg))
            return {k: (None if k in self.eksik_hesaplar else
                        dict(HESAPID=f"H{k}", HESAPKOD=k, HESAPAD=f"HESAP {k}", MASKE="000.00", DETAYHESAPTIP="4"))
                    for k in arg}
        if js is b._JS_BOS_SATIR_SIL:
            n = sum(1 for r in self.rows if not r["hesapid"] and not r["detayid"])
            self.rows = [r for r in self.rows if r["hesapid"] or r["detayid"]]
            self.aktif, self.degisiklik = -1, True
            return n
        if js is b._JS_SATIR_EKLE:
            return self._satir_ekle(arg)
        if js is b._JS_SATIR_OKU:
            r = self.rows[arg - 1]
            return dict(r, idx=arg)
        if js is b._JS_FACEBOX_KAPAT:
            self.facebox = ""
            return None
        if js is b._JS_BANKA_DETAY_SEC:
            r = self.rows[arg["idx"] - 1]
            assert r["hesapid"] and not r["detayid"], f"Banka satırı uygun değil: {r}"
            kod_s = str(arg.get("kod", "004")).lstrip("0") or "0"
            r["detayid"], r["detayno"] = f"BANKA-{kod_s}", kod_s.zfill(3)
            self.aktif, self.degisiklik = arg["idx"], True
            return {"ID": f"BANKA-{kod_s}", "KOD": kod_s.zfill(3), "ACIKLAMA": f"BANKA {kod_s.zfill(3)}"}
        if js is b._JS_BANKA_DETAY_COZ:
            kod_s = str(arg.get("kod", "004")).lstrip("0") or "0"
            return {"ID": f"BANKA-{kod_s}", "KOD": kod_s.zfill(3), "ACIKLAMA": f"BANKA {kod_s.zfill(3)}", "TIP": "5"}
        if js is b._JS_PERSONEL_DETAY_COZ:
            kod_s = str(arg.get("kod", "000001")).lstrip("0") or "0"
            ad = str(arg.get("ad") or f"PERSONEL {kod_s.zfill(6)}")
            return {"ID": f"PERS-{kod_s}", "KOD": kod_s.zfill(6), "ACIKLAMA": ad, "TIP": "1"}
        if js is b._JS_DETAY_BAKIYE_OKU:
            hid = str(arg.get("hesapId") or "")
            did = str(arg.get("detayHesapId") or "")
            ham = self.bakiye_haritasi.get((hid, did))
            if ham is None:
                ham = self.bakiye_haritasi.get((hid.lstrip("H"), did))
            if ham is None:
                ham = self.bakiye_haritasi.get(did, Decimal("0.00"))
            bak = Decimal(str(ham)).quantize(Decimal("0.01"))
            borc = bak if bak > Decimal("0.00") else Decimal("0.00")
            alacak = -bak if bak < Decimal("0.00") else Decimal("0.00")
            return {
                "bulundu": True,
                "detayId": did,
                "kod": "",
                "aciklama": "",
                "bakiye": f"{bak:.2f}",
                "borcBakiye": f"{borc:.2f}",
                "alacakBakiye": f"{alacak:.2f}",
                "domBorc": tl(borc),
                "domAlacak": tl(alacak),
            }
        if js is b._JS_BAKIYE_AKTAR:
            return self._bakiye_aktar(arg)
        if js is b._JS_KAYDET:
            return self._kaydet()
        if js is b._JS_SABLON_OLUSTUR:
            assert self.mod != "Yeni", "Yeni fiş şablon olarak kaydedilemez"
            dolu = [dict(r) for r in self.rows if r["hesapid"]]
            assert dolu, "Boş fiş şablon olarak kaydedilemez"
            self.sablonlar.append({"ad": str(arg), "fis_id": self.fis_id, "satir": len(dolu)})
            return {"ok": True, "ad": str(arg), "satir": len(dolu)}
        if js is b._JS_FIS_SIL:
            assert self.mod == "Guncelleme", "Sadece güncelleme modundaki fiş silinebilir"
            hedef_id = str(arg or self.fis_id)
            assert hedef_id == self.fis_id, f"FisId uyuşmuyor: {hedef_id} != {self.fis_id}"
            kalan = []
            for f in self.kayitli:
                if f["id"] == hedef_id:
                    self.silinen_fisler.append(f)
                else:
                    kalan.append(f)
            self.kayitli = kalan
            return {"ok": True, "fisId": hedef_id}
        if js is b._JS_YENI_FIS:
            self.sayac += 1
            self.mod, self.fis_id = "Yeni", f"{self.kimlik}-{self.sayac}"
            self.rows, self.aktif, self.degisiklik, self.facebox = blank(), -1, False, ""
            self.aciklama = ""
            return None
        if js is b._JS_POPUP_OK:
            return "Fişi Düzenlemek İçin İstiyorum" if self.popup else None
        if js is b._JS_SAYFALAR:
            return []
        raise AssertionError(f"Bilinmeyen/şablon JS çağrıldı: {js[:45]}")

    def click(self, secici):
        if "Önceki Fiş" in secici:
            assert self.onceki, "Önceki Fiş linki yok"
            self.popup = True
        elif secici == b.MDCONFIRM_TAMAM:
            assert self.popup
            self.popup = False
            self._ertele(300, self._onceki_yukle)
        else:
            raise AssertionError(secici)

    # ---- Fis.js taklidi ----
    def _satir_ekle(self, a):
        self.hook(self)
        h, d = a["hesap"], a["dh"]
        borc, alacak = Decimal(a["borc"]), Decimal(a["alacak"])
        if self.bozuk_tutar and (borc or alacak):
            borc, alacak = (borc + Decimal("0.01") if borc else borc), (alacak + Decimal("0.01") if alacak else alacak)
        assert a["borc"].count(".") == 1 and "," not in a["borc"], "FisSatir sayı bekler"
        self.rows.append(dict(hesapid=h["HESAPID"], hesapno=h["HESAPKOD"],
                              detayid=str(d["id"]) if d else "", detayno=d["kod"] if d else "",
                              borc=tl(borc), alacak=tl(alacak), aciklama=a["aciklama"]))
        self.degisiklik = True
        return len(self.rows)

    def _bakiye_aktar(self, idx):
        r = self.rows[idx - 1]
        assert r["hesapid"], "Hesapsız satıra bakiye aktarılamaz"
        self.aktif = idx
        bt, at = self._toplam()
        bakiye = (bt - b.tr_decimal(r["borc"])) - (at - b.tr_decimal(r["alacak"]))
        if bakiye > 0:
            r["alacak"], r["borc"] = tl(bakiye), "0,00"
        else:
            r["borc"], r["alacak"] = tl(-bakiye), "0,00"
        self.degisiklik = True
        return {"aktif": idx, "borc": r["borc"], "alacak": r["alacak"]}

    def _kaydet(self):
        bt, at = self._toplam()
        if bt != at:
            self.facebox = "Fişin Borç Alacak Tutarı Eşit Değil."
            return False
        self.facebox = ("Fiş Başarıyla Oluşturuldu.\nYeni Fiş Ekranı Oluşturuluyor..." if self.mod == "Yeni"
                        else "Fiş Başarıyla Güncellendi.")
        dolu = [dict(r) for r in self.rows if r["hesapid"]]
        if self.mod == "Yeni":
            self.kayitli.append(dict(id=self.fis_id, aciklama=self.aciklama, rows=dolu))

            def yeni():
                self.sayac += 1
                self.mod, self.fis_id = "Yeni", f"{self.kimlik}-{self.sayac}"
                self.rows, self.aktif, self.degisiklik, self.onceki = blank(), -1, False, True
                self.aciklama = ""
            self._ertele(1000, yeni)
        else:
            for f in self.kayitli:
                if f["id"] == self.fis_id:
                    f["aciklama"] = self.aciklama
                    f["rows"] = dolu

            def yeniden():
                self.rows, self.aktif, self.degisiklik = [dict(r) for r in dolu] + blank(), -1, False
                self._ertele(50, lambda: setattr(self, "aktif", 1), ajax=False)
            self._ertele(1000, yeniden)
        return None

    def _onceki_yukle(self):
        f = self.kayitli[-1]
        self.mod, self.fis_id = "Guncelleme", f["id"]
        self.rows, self.aktif, self.degisiklik = [dict(r) for r in f["rows"]] + blank(), -1, False
        self.facebox = ""
        self._ertele(50, lambda: setattr(self, "aktif", 1), ajax=False)    # FisCagirArka 50ms focus

