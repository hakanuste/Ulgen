import json
import os
import re
import unittest
from unittest import mock

from ulgen import ayar, niyet, ongoru
from tests.temel import TemizVeri

SON_GUN = 1796000000          # ≈ Aralık 2026


def _kapanislar(sembol, n):
    s = ongoru._sentetik(n, sum(map(ord, sembol)))
    return [float(x) for x in s.values]


def sahte_indir_kur(kes=0, bozuk=()):
    """Yahoo grafik ucunu taklit eder; sembole göre rastgele ama sabit seri."""
    def sahte(adres):
        sembol = re.search(r"/chart/([^?]+)", adres).group(1)
        if sembol in bozuk:
            return json.dumps({"chart": {"result": None}})
        aralik = re.search(r"range=(\w+)", adres).group(1)
        n = {"10y": 3000, "5y": 1800, "2y": 730}[aralik]
        kap = _kapanislar(sembol, n)
        if kes:
            kap = kap[:-kes]
        n = len(kap)
        return json.dumps({"chart": {"result": [{
            "meta": {"regularMarketPrice": kap[-1], "chartPreviousClose": kap[-2],
                     "regularMarketTime": SON_GUN, "currency": "USD"},
            "timestamp": [SON_GUN - 86400 * (kes + n - 1 - i) for i in range(n)],
            "indicators": {"quote": [{"close": kap}]}}]}})
    return sahte


class Cozme(unittest.TestCase):

    def test_gram_altin_ve_gumus(self):
        self.assertEqual(ongoru.varlik_coz("gram altın öngörü")[0], "GRAM:GC=F")
        self.assertEqual(ongoru.varlik_coz("gram gümüş ne olur")[0], "GRAM:SI=F")

    def test_kripto_adlari(self):
        self.assertEqual(ongoru.varlik_coz("solana öngörü")[0], "SOL-USD")
        self.assertEqual(ongoru.varlik_coz("bitcoin cash öngörü")[0], "BCH-USD")
        self.assertEqual(ongoru.varlik_coz("bitcoin öngörü")[0], "BTC-USD")
        self.assertEqual(ongoru.varlik_coz("ethereum classic öngörü")[0], "ETC-USD")

    def test_sozcukle_karisan_simge_yalniz_buyuk_harfle(self):
        self.assertIsNone(ongoru.varlik_coz("sol tarafta ne olur"))
        self.assertEqual(ongoru.varlik_coz("SOL öngörü")[0], "SOL-USD")

    def test_bulunan_varlik_kullanilir(self):
        v = ongoru.varlik_coz("thy hissesi öngörü", lambda: ("THYAO.IS", "THY (THYAO)"))
        self.assertEqual(v, ("THYAO.IS", "THY (THYAO)", "TL"))

    def test_ilgili(self):
        self.assertTrue(ongoru.ilgili("bitcoin öngörü"))
        self.assertTrue(ongoru.ilgili("Akça: öngörü karnesi"))
        self.assertTrue(ongoru.ilgili("kripto tara"))
        self.assertFalse(ongoru.ilgili("bitcoin kaç dolar"))
        self.assertFalse(ongoru.ilgili("anadolu efes analiz et"))


class Model(unittest.TestCase):

    def test_rastgele_veride_ustunluk_bulunmaz(self):
        t = ongoru.sinama(ongoru._sentetik(3000, 5), 20)
        self.assertFalse(t["ustun"])
        self.assertFalse(ongoru.saglam_mi(t))

    def test_aralik_kapsamasi_hedefe_yakin(self):
        t = ongoru.sinama(ongoru._sentetik(3000, 11), 5)
        self.assertGreater(t["kapsama90"], 0.82)
        self.assertLess(t["kapsama90"], 0.97)
        self.assertGreater(t["kapsama50"], 0.40)
        self.assertLess(t["kapsama50"], 0.60)

    def test_gelecek_sizmaz(self):
        """Son 30 günün değeri değişse, daha önceki bir günün öngörüsü değişmemeli."""
        s = ongoru._sentetik(2000, 3)
        a = ongoru.bugun(s.iloc[:-40], 5)
        s2 = s.copy()
        s2.iloc[-30:] = s2.iloc[-30:] * 3
        b = ongoru.bugun(s2.iloc[:-40], 5)
        self.assertEqual(a["p_yukari"], b["p_yukari"])
        self.assertEqual(a["alt90"], b["alt90"])

    def test_yetersiz_gecmis(self):
        s = ongoru._sentetik(400, 2)
        self.assertIsNone(ongoru.bugun(s, 5))
        self.assertIsNone(ongoru.sinama(s, 5))


class Rapor(TemizVeri):

    def test_rapor_yapisi_ve_emir_icermez(self):
        r = ongoru.rapor("BTC-USD", "Bitcoin (USD)", "dolar", sahte_indir_kur())
        for parca in ("olasılıklı öngörü", "5 işlem günü ileri", "20 işlem günü ileri",
                      "%90 olasılıkla", "Aralık sınaması", "yatırım önerisi değildir"):
            self.assertIn(parca, r)
        self.assertNotRegex(r.lower(), r"\b(satın al|sat\b|kesin yüksel|garanti)")

    def test_gunluk_yazilir_tekrarda_cogalmaz(self):
        indir = sahte_indir_kur()
        ongoru.rapor("ETH-USD", "Ethereum (USD)", "dolar", indir)
        ilk = len(ongoru._gunluk_oku())
        ongoru.rapor("ETH-USD", "Ethereum (USD)", "dolar", indir)
        self.assertEqual(ilk, 2)                  # 5 ve 20 günlük
        self.assertEqual(len(ongoru._gunluk_oku()), ilk)

    def test_karne_gercekle_karsilastirir(self):
        ongoru.rapor("BTC-USD", "Bitcoin (USD)", "dolar", sahte_indir_kur(kes=25))
        r1 = ongoru.karne(sahte_indir_kur(kes=25))
        self.assertIn("Henüz süresi dolan öngörü yok", r1)
        r2 = ongoru.karne(sahte_indir_kur())      # 25 gün sonrası: süresi doldu
        self.assertIn("Öngörü karnesi", r2)
        self.assertIn("Bitcoin (USD), 5 gün", r2)
        self.assertIn("Bitcoin (USD), 20 gün", r2)
        satirlar = ongoru._gunluk_oku()
        self.assertTrue(all(r["gercek"] for r in satirlar))

    def test_karne_bos(self):
        self.assertIn("henüz boş", ongoru.karne(sahte_indir_kur()))

    def test_gram_altin_turetilir(self):
        r = ongoru.rapor("GRAM:GC=F", "Gram altın (TL)", "TL", sahte_indir_kur())
        self.assertIn("Gram altın (TL) – olasılıklı öngörü", r)
        self.assertIn("TL'den kapandı", r)

    def test_veri_yoksa_anlasilir_ileti(self):
        indir = sahte_indir_kur(bozuk=("BTC-USD",))
        self.assertIn("Öngörü hesaplanamadı", ongoru.yanit("bitcoin öngörü", None, indir))


class Tarama(TemizVeri):

    def test_tarama_eler_ve_simgesiz_olmaz(self):
        kucuk = ongoru.KRIPTO[:4]
        with mock.patch.object(ongoru, "KRIPTO", kucuk), \
                mock.patch.object(ongoru, "yanlis_alarm_orani", return_value=0.0):
            r = ongoru.tarama(sahte_indir_kur(bozuk=("ETH-USD",)))
        self.assertIn("Kripto taraması", r)
        self.assertIn("ETH (Ethereum): ELENDİ: veri alınamadı", r)
        self.assertIn("Sıra bir öneri değildir", r)
        self.assertIn("salt şansla", r)
        self.assertIn("yatırım önerisi değildir", r)

    def test_yanlis_alarm_orani_aralikta(self):
        ongoru._ALARM.clear()
        o = ongoru.yanlis_alarm_orani(k=6)
        self.assertGreaterEqual(o, 0.0)
        self.assertLessEqual(o, 1.0)


class AkcaBaglantisi(TemizVeri):

    def test_bitcoin_ongoru_akcaya_gider(self):
        ad, yanit = niyet.yonlendir("bitcoin öngörü", sahte_indir_kur())
        self.assertEqual(ad, "AKÇA")
        self.assertIn("olasılıklı öngörü", yanit)

    def test_akca_adiyla_karne(self):
        ad, yanit = niyet.yonlendir("Akça: öngörü karnesi", sahte_indir_kur())
        self.assertEqual(ad, "AKÇA")
        self.assertIn("henüz boş", yanit)

    def test_kripto_tara_akcaya_gider(self):
        with mock.patch.object(ongoru, "KRIPTO", ongoru.KRIPTO[:2]), \
                mock.patch.object(ongoru, "yanlis_alarm_orani", return_value=0.0):
            ad, yanit = niyet.yonlendir("kripto paraları tara", sahte_indir_kur())
        self.assertEqual(ad, "AKÇA")
        self.assertIn("Kripto taraması", yanit)

    def test_eski_davranis_bozulmadi(self):
        # fiyat sorusu hâlâ piyasa fiyatına gider, öngörüye değil
        sonuc = niyet.yonlendir("bitcoin kaç dolar", sahte_indir_kur())
        self.assertIsNotNone(sonuc)
        self.assertNotIn("olasılıklı öngörü", sonuc[1])

    def test_ilgisiz_tahmin_beyne_kalir(self):
        self.assertIsNone(niyet.yonlendir("yarınki hava tahmini nasıl", sahte_indir_kur()))


if __name__ == "__main__":
    unittest.main()
