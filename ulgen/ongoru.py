"""Olasılıklı öngörü ve dürüst sınama: AKÇA'nın hesap katmanı.

Bu modülde hiçbir sayıyı model uydurmaz (AKÇA'nın "fiyat tahmin etme" kuralı
model için olduğu gibi kalır). Her sayı kodda, geçmiş kapanışlardan hesaplanır
ve yazılımın KENDİ SINAMA SONUCUYLA birlikte verilir:

* Olasılıklı aralık: oynaklığa göre ölçeklenmiş getirilerin geçmiş dağılımından
  %50 ve %90 aralıkları (5 ve 20 işlem günü ileri).
* Yön olasılığı: düzgelenmiş lojistik bağlanım. Yalnızca yürüyen ileri
  sınamada gerçekten üstünlük gösterirse "küçük üstünlük var" denir; yoksa
  açıkça "üstünlük YOK, yönü önemsemeyin" yazılır.
* Sağlam sınama: model her gün yalnızca o güne dek bilinenle eğitilir
  (geleceği görmez, sızıntı yok).
* Öngörü günlüğü: her öngörü ÜlgenVeri/ongoru_gunlugu.csv dosyasına yazılır;
  süresi dolanlar gerçekle karşılaştırılır ("öngörü karnesi").
* Kripto taraması: ELLE seçilmiş büyük kriptolar; eleme + katı sınama +
  "salt şansla geçme oranı" (rastgele veride aynı ölçütü geçen oran).

Kesin sonuç, al/sat emri ya da kazanç sözü vermez. Yeni bir sunucuya
bağlanmaz: yalnızca piyasa.gecmis'in kullandığı Yahoo grafik ucu.
Gerekenler: numpy ve pandas (requirements.txt'te pandas var, numpy onunla gelir).
"""

import csv
import math
import os
import re
import time

from . import analiz, ayar, obsidyen, piyasa

UFUKLAR = (5, 20)                 # işlem günü
OUNS_GRAM = 31.1034768
GUNLUK_AD = "ongoru_gunlugu.csv"
KANTILLAR = (0.05, 0.25, 0.5, 0.75, 0.95)
GUNLUK_ALANLAR = ["gun", "anahtar", "ad", "sure", "son", "p_yukari", "alt90",
                  "alt50", "ust50", "ust90", "gercek", "yon_dogru", "ic50", "ic90"]
UYARI = ("> Bu bir yatırım önerisi değildir. Gelecek kesin bilinemez; %90'lık "
         "aralık bile on durumdan birinde aşılır. Geçmişteki sınama, geleceği "
         "kesin kılmaz.")

# (simge, ad, adlar). Yahoo sembolü: SİMGE-USD. Çakışma olasılığı olan simgeler
# (UNI, TON, PEPE gibi) bilerek yok: yanlış varlığın verisini almamak için.
KRIPTO = [
    ("BTC", "Bitcoin", ("bitcoin", "btc")),
    ("ETH", "Ethereum", ("ethereum", "eth")),
    ("XRP", "XRP (Ripple)", ("ripple", "xrp")),
    ("BNB", "BNB", ("binance coin", "bnb")),
    ("SOL", "Solana", ("solana",)),
    ("DOGE", "Dogecoin", ("dogecoin", "doge")),
    ("ADA", "Cardano", ("cardano",)),
    ("TRX", "TRON", ("tron", "trx")),
    ("AVAX", "Avalanche", ("avalanche", "avax")),
    ("LINK", "Chainlink", ("chainlink",)),
    ("DOT", "Polkadot", ("polkadot",)),
    ("LTC", "Litecoin", ("litecoin", "ltc")),
    ("BCH", "Bitcoin Cash", ("bitcoin cash",)),
    ("XLM", "Stellar", ("stellar", "xlm")),
    ("ETC", "Ethereum Classic", ("ethereum classic",)),
    ("XMR", "Monero", ("monero", "xmr")),
    ("ATOM", "Cosmos", ("cosmos",)),
    ("ALGO", "Algorand", ("algorand",)),
    ("HBAR", "Hedera", ("hedera", "hbar")),
    ("SHIB", "Shiba Inu", ("shiba inu", "shiba")),
]
KRIPTO_SIM = {s: (s + "-USD", ad) for s, ad, _ in KRIPTO}

ONGORU = re.compile(
    r"\b(ongoru\w*|tahmin\w*|olasilik\w*|aralig\w*|nereye gid\w*|yukselir mi|"
    r"duser mi|yukari mi|asagi mi|gelecek hafta|onumuzdeki)\b")
KARNE = re.compile(r"\b(karne\w*|(ongoru|tahmin)\w*\s+(sonuc|gunluk|dogruluk|basari)\w*)\b")

_ALARM = {}


# ───────────────────────── yardımcılar ─────────────────────────
def _kutuphaneler():
    try:
        import numpy as np
        import pandas as pd
    except ImportError:
        raise RuntimeError("Öngörü hesabı için numpy ve pandas gerekir: "
                           "pip install numpy pandas")
    return np, pd


def _f(x, b=2):
    return analiz._f(x, b)


def _yuz(x, b=0):
    return piyasa.tr_sayi(100 * x, b)


def ilgili(metin):
    k = obsidyen.normal(metin or "")
    return bool(KARNE.search(k) or ONGORU.search(k) or _tarama_mi(k))


def _tarama_mi(k):
    return ("kripto" in k or "coin" in k) and bool(re.search(r"\btara", k))


# ───────────────────────── varlık çözme ─────────────────────────
def kripto_bul(metin):
    """Metindeki kripto: (simge, ad) ya da None. Kısa sözcüklerle karışan
    simgeler (SOL, ADA, DOT, LINK) yalnızca BÜYÜK harfle ya da tam adla."""
    k = obsidyen.normal(metin or "")
    adlar = sorted([(a, s) for s, _, ags in KRIPTO for a in ags], key=lambda x: -len(x[0]))
    for a, s in adlar:
        if re.search(r"(?<!\w)%s(?!\w)" % re.escape(a), k):
            return s, KRIPTO_SIM[s][1]
    for w in re.findall(r"\b[A-Z]{2,5}\b", metin or ""):
        if w in KRIPTO_SIM:
            return w, KRIPTO_SIM[w][1]
    return None


def varlik_coz(metin, bulunan=None):
    """-> (anahtar, ad, birim) ya da None.
    anahtar: 'BTC-USD' gibi Yahoo sembolü ya da 'GRAM:GC=F' (türetilmiş TL serisi).
    bulunan: istenirse (sembol, ad) döndüren işlev (niyet.varlik_bul)."""
    k = obsidyen.normal(metin or "")
    if re.search(r"(?<!\w)gram(?!\w)", k):
        if re.search(r"gumus", k):
            return "GRAM:SI=F", "Gram gümüş (TL)", "TL"
        if re.search(r"alt[ıi]n", k):
            return "GRAM:GC=F", "Gram altın (TL)", "TL"
    c = kripto_bul(metin)
    if c:
        return KRIPTO_SIM[c[0]][0], c[1] + " (USD)", "dolar"
    b = bulunan() if callable(bulunan) else bulunan
    if b:
        return b[0], b[1], analiz.birim(b[0])
    return None


# ───────────────────────── veri ─────────────────────────
def _seri_tek(sembol, indir=None):
    np, pd = _kutuphaneler()
    son_hata = None
    for aralik in ("10y", "5y", "2y"):
        try:
            cift = piyasa.gecmis(sembol, aralik, indir)
            break
        except ValueError as hata:
            son_hata = hata
    else:
        raise ValueError("Veri alınamadı: %s (%s)" % (sembol, str(son_hata)[:80]))
    s = pd.Series([c for _, c in cift], index=pd.to_datetime([t for t, _ in cift]),
                  dtype="float64")
    s = s[~s.index.duplicated(keep="last")].sort_index()
    return s[s > 0]


def seri(anahtar, indir=None):
    np, pd = _kutuphaneler()
    if anahtar.startswith("GRAM:"):
        a = _seri_tek(anahtar[5:], indir)
        b = _seri_tek("TRY=X", indir)
        d = pd.concat([a, b], axis=1, keys=["a", "b"]).ffill().dropna()
        return d["a"] / OUNS_GRAM * d["b"]
    return _seri_tek(anahtar, indir)


def _sentetik(n, tohum):
    """Rastgele (öngörülemez) seri: sınama düzeneğinin doğru çalıştığını görmek için."""
    np, pd = _kutuphaneler()
    rng = np.random.default_rng(tohum)
    r = np.zeros(n)
    sg = np.full(n, 0.01)
    for i in range(1, n):
        sg[i] = math.sqrt(2e-6 + 0.08 * r[i - 1] ** 2 + 0.90 * sg[i - 1] ** 2)
        r[i] = sg[i] * rng.standard_t(5) / math.sqrt(5 / 3)
    gunler = pd.date_range(end="2026-01-01", periods=n, freq="D")
    return pd.Series(100 * np.exp(np.cumsum(r)), index=gunler)


# ───────────────────────── model ─────────────────────────
def _ozellikler(s):
    np, pd = _kutuphaneler()
    ls = np.log(s)
    lr = ls.diff()
    d = s.diff()
    art = d.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    azal = (-d.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    rsi = 100 - 100 / (1 + art / azal.replace(0, np.nan))
    X = pd.DataFrame({
        "g1": lr, "g5": ls.diff(5), "g20": ls.diff(20), "g60": ls.diff(60),
        "oynak20": lr.rolling(20).std(), "oynak60": lr.rolling(60).std(),
        "rsi": (rsi - 50) / 50,
        "ort200": np.log(s / s.rolling(200).mean()),
        "tepe252": np.log(s / s.rolling(252).max()),
    })
    sig = np.sqrt((lr ** 2).ewm(alpha=0.06, adjust=False).mean())   # EWMA oynaklık
    return X, sig


def _hazirla(s, h):
    np, pd = _kutuphaneler()
    X, sig = _ozellikler(s)
    ls = np.log(s)
    ileri = ls.shift(-h) - ls                       # gerçekleşen h günlük getiri
    z = ileri / (sig * np.sqrt(h))                  # oynaklığa göre ölçeklenmiş
    gecerli = (X.notna().all(axis=1) & sig.notna()).values
    ilk = int(np.argmax(gecerli)) if gecerli.any() else len(s)
    return X.values, sig.values, ileri.values, z.values, ilk


def _sigmoid(x):
    np, _ = _kutuphaneler()
    return 1 / (1 + np.exp(-np.clip(x, -30, 30)))


def _lojistik(X, y, kisit=5.0, tur=100):
    np, _ = _kutuphaneler()
    n, d = X.shape
    Xb = np.hstack([np.ones((n, 1)), X])
    w = np.zeros(d + 1)
    R = np.eye(d + 1) * kisit
    R[0, 0] = 0
    for _ in range(tur):
        p = _sigmoid(Xb @ w)
        g = Xb.T @ (p - y) + R @ w
        H = Xb.T @ (Xb * (p * (1 - p))[:, None]) + R + 1e-6 * np.eye(d + 1)
        adim = np.linalg.solve(H, g)
        w -= adim
        if np.max(np.abs(adim)) < 1e-7:
            break
    return w


def _egit(Xv, ileri, zv, tr):
    """tr: eğitime girecek sıra numaraları (sonucu o güne dek belli olmuş olanlar)."""
    np, _ = _kutuphaneler()
    Xt = Xv[tr]
    mu, sd = Xt.mean(0), Xt.std(0) + 1e-12
    y = (ileri[tr] > 0).astype(float)
    w = _lojistik((Xt - mu) / sd, y)
    zt = zv[tr]
    zt = zt[~np.isnan(zt)]
    return dict(w=w, mu=mu, sd=sd, taban=float(y.mean()), kant=np.quantile(zt, KANTILLAR))


def _olasilik(m, x):
    return float(_sigmoid(m["w"][0] + ((x - m["mu"]) / m["sd"]) @ m["w"][1:]))


def sinama(s, h, ilk_orneklem=750, adim=5, yenile=21):
    """Yürüyen ileri sınama. Yetersiz geçmişte None."""
    np, pd = _kutuphaneler()
    Xv, sig, ileri, zv, ilk = _hazirla(s, h)
    n = len(s)
    t0 = ilk + ilk_orneklem
    if t0 >= n - h - 30:
        return None
    m, son_egitim, satirlar = None, -10 ** 9, []
    for t in range(t0, n - h, adim):
        if m is None or t - son_egitim >= yenile:
            m = _egit(Xv, ileri, zv, np.arange(ilk, t - h + 1))   # i + h <= t: sızıntı yok
            son_egitim = t
        p = _olasilik(m, Xv[t])
        q = m["kant"] * sig[t] * math.sqrt(h)
        g = ileri[t]
        satirlar.append((p, m["taban"], float(g > 0),
                         bool(q[0] <= g <= q[4]), bool(q[1] <= g <= q[3]),
                         (math.exp(q[4]) - math.exp(q[0])) * 100))
    d = pd.DataFrame(satirlar, columns=["p", "taban", "y", "ic90", "ic50", "genislik90"])
    brier = ((d.p - d.y) ** 2).mean()
    brier_t = ((d.taban - d.y) ** 2).mean()
    dogruluk = ((d.p > 0.5) == (d.y > 0.5)).mean()
    dogruluk_t = ((d.taban > 0.5) == (d.y > 0.5)).mean()
    beceri = 1 - brier / brier_t

    def _beceri(x):
        bt = ((x.taban - x.y) ** 2).mean()
        return float(1 - ((x.p - x.y) ** 2).mean() / bt)
    yar = len(d) // 2
    yarilar = (_beceri(d.iloc[:yar]), _beceri(d.iloc[yar:]))
    ustun = bool(beceri > 0.01 and dogruluk - dogruluk_t > 0.02 and len(d) >= 60)
    return dict(n=len(d), dogruluk=float(dogruluk), dogruluk_taban=float(dogruluk_t),
                beceri=float(beceri), beceri_yarilar=yarilar, ustun=ustun,
                kapsama50=float(d.ic50.mean()), kapsama90=float(d.ic90.mean()),
                genislik90=float(d.genislik90.median()))


def bugun(s, h):
    """Son kapanıştan h işlem günü ileri aralıklar ve yön olasılığı; yetersizse None."""
    np, pd = _kutuphaneler()
    Xv, sig, ileri, zv, ilk = _hazirla(s, h)
    n = len(s)
    if n < 2 or np.isnan(Xv[-1]).any() or np.isnan(sig[-1]) or n - h - ilk < 500:
        return None
    m = _egit(Xv, ileri, zv, np.arange(ilk, n - h))
    son = float(s.iloc[-1])
    q = son * np.exp(m["kant"] * sig[-1] * math.sqrt(h))
    return dict(sure=h, son=son, p_yukari=_olasilik(m, Xv[-1]),
                alt90=float(q[0]), alt50=float(q[1]), orta=float(q[2]),
                ust50=float(q[3]), ust90=float(q[4]))


def saglam_mi(t):
    """Katı ölçüt: sınamada üstünlük VE sınama döneminin iki yarısında da olumlu beceri."""
    return bool(t and t["ustun"] and min(t["beceri_yarilar"]) > 0)


def yanlis_alarm_orani(k=30, h=20):
    """Rastgele (öngörülemez) veride aynı ölçütü geçen oran = salt şansla 'bulgu'
    çıkma olasılığının (iyimser) ölçüsü. İşlem başına bir kez hesaplanır."""
    if (k, h) not in _ALARM:
        gecen = sum(saglam_mi(sinama(_sentetik(3000, 1000 + i), h)) for i in range(k))
        _ALARM[(k, h)] = gecen / k
    return _ALARM[(k, h)]


# ───────────────────────── öngörü günlüğü ─────────────────────────
def _gunluk_yolu():
    return os.path.join(ayar.KLASOR, GUNLUK_AD)


def _gunluk_oku():
    yol = _gunluk_yolu()
    if not os.path.exists(yol):
        return []
    with open(yol, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _gunluk_yaz(satirlar):
    ayar.klasor_hazirla()
    yol = _gunluk_yolu()
    gecici = yol + ".tmp"
    with open(gecici, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=GUNLUK_ALANLAR)
        w.writeheader()
        w.writerows(satirlar)
    os.replace(gecici, yol)


def gunluge_ekle(anahtar, ad, gun, ongoruler):
    mevcut = _gunluk_oku()
    var = {(r["gun"], r["anahtar"], str(r["sure"])) for r in mevcut}
    yeni = 0
    for b in ongoruler:
        if (gun, anahtar, str(b["sure"])) in var:
            continue
        mevcut.append(dict(gun=gun, anahtar=anahtar, ad=ad, sure=b["sure"], son=repr(b["son"]),
                           p_yukari=round(b["p_yukari"], 4), alt90=repr(b["alt90"]),
                           alt50=repr(b["alt50"]), ust50=repr(b["ust50"]), ust90=repr(b["ust90"]),
                           gercek="", yon_dogru="", ic50="", ic90=""))
        yeni += 1
    if yeni:
        _gunluk_yaz(mevcut)
    return yeni


def karne(indir=None):
    """Süresi dolan öngörüleri gerçekle karşılaştırır; özet metin döndürür."""
    np, pd = _kutuphaneler()
    satirlar = _gunluk_oku()
    if not satirlar:
        return ("Öngörü günlüğü henüz boş. 'Akça: bitcoin öngörü' gibi bir soru sorun; "
                "öngörüler günlüğe yazılır, süresi dolunca burada gerçekle karşılaştırılır.")
    onbellek = {}
    for r in satirlar:
        if r.get("gercek"):
            continue
        a = r["anahtar"]
        if a not in onbellek:
            try:
                onbellek[a] = seri(a, indir)
            except Exception:
                onbellek[a] = None
        s = onbellek[a]
        if s is None:
            continue
        ts = pd.Timestamp(r["gun"])
        konum = int(s.index.searchsorted(ts))
        h = int(r["sure"])
        if konum >= len(s) or s.index[konum] != ts or konum + h >= len(s):
            continue                                     # süresi henüz dolmadı
        g, son, p = float(s.iloc[konum + h]), float(r["son"]), float(r["p_yukari"])
        r["gercek"] = repr(g)
        r["yon_dogru"] = str(int((g > son) == (p > 0.5)))
        r["ic50"] = str(int(float(r["alt50"]) <= g <= float(r["ust50"])))
        r["ic90"] = str(int(float(r["alt90"]) <= g <= float(r["ust90"])))
    _gunluk_yaz(satirlar)
    bitmis = [r for r in satirlar if r.get("gercek")]
    cikti = ["# Öngörü karnesi", "",
             "Günlükte %d öngörü var; %d tanesinin süresi doldu ve gerçekle karşılaştırıldı."
             % (len(satirlar), len(bitmis)), ""]
    if not bitmis:
        cikti.append("Henüz süresi dolan öngörü yok; 5 ya da 20 işlem günü sonra tekrar sorun.")
    gruplar = {}
    for r in bitmis:
        gruplar.setdefault((r["ad"], int(r["sure"])), []).append(r)
    for (ad, h), g in sorted(gruplar.items()):
        y = [float(float(r["gercek"]) > float(r["son"])) for r in g]
        brier = sum((float(r["p_yukari"]) - yy) ** 2 for r, yy in zip(g, y)) / len(g)
        dog = sum(int(r["yon_dogru"]) for r in g) / len(g)
        i50 = sum(int(r["ic50"]) for r in g) / len(g)
        i90 = sum(int(r["ic90"]) for r in g) / len(g)
        not_ = "" if len(g) >= 30 else " (örnek az: güvenmeyin)"
        cikti.append("- %s, %d gün: %d öngörü; yön doğruluğu %%%s; Brier %s (0,25 = yazı-tura); "
                     "%%50 aralık %%%s, %%90 aralık %%%s kapsadı%s." % (
                         ad, h, len(g), _yuz(dog), piyasa.tr_sayi(brier, 3),
                         _yuz(i50), _yuz(i90), not_))
    cikti += ["", "Beklenti: %50 aralık yaklaşık %50'sini, %90 aralık yaklaşık %90'ını kapsamalı. "
              "Yön doğruluğu %50'ye yakınsa yönün değeri yok demektir.", "", UYARI]
    return "\n".join(cikti)


# ───────────────────────── tek varlık raporu ─────────────────────────
def _yon_notu(t):
    if t is None:
        return "sınama için yeterli geçmiş yok → yönü önemsemeyin"
    if t["ustun"]:
        return "sınamada küçük de olsa üstünlük var (zayıf bir ipucu, kanıt değil)"
    return "sınamada üstünlük YOK → yönü önemsemeyin (yazı-tura düzeyi)"


def rapor(anahtar, ad, bir, indir=None):
    s = seri(anahtar, indir)
    gun = str(s.index[-1].date())
    son = float(s.iloc[-1])
    sat = ["# %s – olasılıklı öngörü" % ad, "",
           "%s günü %s, %s %s kapandı." % (analiz._tarih(gun), ad, _f(son),
                                           analiz.BIRIM_DEN.get(bir, bir)), ""]
    ongoruler = []
    for h in UFUKLAR:
        b, t = bugun(s, h), sinama(s, h)
        sat.append("## %d işlem günü ileri" % h)
        if not b:
            sat += ["- Yeterli geçmiş yok (en az yaklaşık 3,5 yıllık günlük veri gerekir).", ""]
            continue
        ongoruler.append(b)
        sat += ["- Orta değer: %s %s" % (_f(b["orta"]), bir),
                "- %%50 olasılıkla: %s – %s %s" % (_f(b["alt50"]), _f(b["ust50"]), bir),
                "- %%90 olasılıkla: %s – %s %s" % (_f(b["alt90"]), _f(b["ust90"]), bir),
                "- Yön: %%%s yukarı; %s." % (_yuz(b["p_yukari"]), _yon_notu(t))]
        if t:
            sat += ["- Sınama (%d gün, geçmişi görmeden): yön doğruluğu %%%s (hep çoğunluk yönünü "
                    "söyleseydi %%%s); olasılık becerisi %s%%." % (
                        t["n"], _yuz(t["dogruluk"], 1), _yuz(t["dogruluk_taban"], 1),
                        ("+" if t["beceri"] >= 0 else "-") + piyasa.tr_sayi(abs(100 * t["beceri"]), 1)),
                    "- Aralık sınaması: %%90 aralık gerçeği %%%s kapsadı (amaç 90), %%50 aralık "
                    "%%%s (amaç 50)." % (_yuz(t["kapsama90"]), _yuz(t["kapsama50"]))]
        sat.append("")
    sat += ["## Nasıl okunur?",
            "Aralıklar, geçmiş oynaklığa göre sayılır; sonradan çıkacak olayları (savaş, ansızın "
            "gelen bir bildiri) bilmez. Yön olasılığı yalnızca sınamada üstünlük gösterdiğinde "
            "değer taşır. "
            "Önemli olan, bu yazılımın geçmişte kendini nasıl sınadığıdır; öngörüler günlüğe "
            "yazılır, 'Akça: öngörü karnesi' diyerek gerçekle karşılaştırmasını görebilirsiniz.",
            "", "Kaynak: Yahoo Finance günlük kapanışları (gecikmeli olabilir). Sayımlar Ülgen'de yapıldı.",
            "", UYARI]
    try:
        gunluge_ekle(anahtar, ad, gun, ongoruler)
    except Exception:
        pass
    return "\n".join(sat)


# ───────────────────────── kripto taraması ─────────────────────────
def tarama(indir=None, en_az_yil=2.0):
    np, pd = _kutuphaneler()
    kayitlar = []
    for sim, ad, _ in KRIPTO:
        r = dict(sim=sim, ad=ad, neden="", t=None)
        try:
            s = _seri_tek(sim + "-USD", indir)
        except Exception:
            r["neden"] = "veri alınamadı"
            kayitlar.append(r)
            continue
        if indir is None:
            time.sleep(0.3)
        lr = np.log(s).diff().dropna()
        yil = s.iloc[-365:]
        r.update(yas=(s.index[-1] - s.index[0]).days / 365.25,
                 g90=float(s.iloc[-1] / s.iloc[-91] - 1) if len(s) > 91 else None,
                 oynak=float(lr.iloc[-365:].std() * math.sqrt(365)),
                 dusus=float((yil / yil.cummax() - 1).min()))
        if r["yas"] < en_az_yil:
            r["neden"] = "%s yıldan genç" % piyasa.tr_sayi(en_az_yil, 0)
        else:
            r["t"] = sinama(s, 20)
        r["saglam"] = (not r["neden"]) and saglam_mi(r["t"])
        kayitlar.append(r)
    alarm = yanlis_alarm_orani()
    sinanan = [r for r in kayitlar if not r["neden"] and r["t"] is not None]
    gecen = [r for r in kayitlar if r.get("saglam")]
    sat = ["# Kripto taraması (elle seçilmiş %d büyük kripto)" % len(KRIPTO), "",
           "Sınanan: %d | elenen ya da verisiz: %d | katı ölçütü geçen: %d" % (
               len(sinanan), len(kayitlar) - len(sinanan), len(gecen)), ""]
    for r in kayitlar:
        if "yas" not in r:
            sat.append("- %s (%s): ELENDİ: %s" % (r["sim"], r["ad"], r["neden"]))
            continue
        if r["neden"]:
            durum = "ELENDİ: " + r["neden"]
        elif r["t"] is None:
            durum = "sınama için veri yetmiyor"
        elif r["saglam"]:
            durum = "katı ölçüt GEÇİLDİ (beceri %+.1f%%) – öneri değil, aşağıdaki nota bakın" % (
                100 * r["t"]["beceri"])
        else:
            durum = "üstünlük yok (beceri %+.1f%%)" % (100 * r["t"]["beceri"])
        g90 = "—" if r["g90"] is None else "%+.0f%%" % (100 * r["g90"])
        sat.append("- %s (%s): son 90 günde %s; yıllık oynaklık %%%s; son yılın en büyük düşüşü "
                   "%%%s; %s" % (r["sim"], r["ad"], g90, _yuz(r["oynak"]),
                                 _yuz(abs(r["dusus"])), durum))
    sat += ["", "## Not",
            "Rastgele (öngörülemez) veride bu katı ölçütü geçme oranı %%%s; yani %d varlıkta salt "
            "şansla yaklaşık %s varlığın geçmesi beklenir. Rastgele veri gerçek piyasadan 'temiz'dir; "
            "gerçekte şansla geçme oranı bundan yüksek olabilir. Geçen sayısı bu beklentiyi belirgin "
            "aşmıyorsa geçenler büyük olasılıkla şanstır." % (
                _yuz(alarm), len(sinanan), piyasa.tr_sayi(alarm * len(sinanan), 1)),
            "Liste elle seçilmiştir (sıra piyasa değerine göre kabaca) ve işlem büyüklüğü bu "
            "sürümde sınanmaz. Sıra bir öneri değildir; elemeyi ya da ölçütü geçmek 'al' demek değildir.",
            "", UYARI]
    return "\n".join(sat)


# ───────────────────────── giriş noktası ─────────────────────────
def yanit(metin, bulunan=None, indir=None):
    """niyet.akca'dan çağrılır. Bu iş değilse None."""
    k = obsidyen.normal(metin or "")
    try:
        if KARNE.search(k):
            return karne(indir)
        if _tarama_mi(k):
            return tarama(indir)
        if ONGORU.search(k):
            v = varlik_coz(metin, bulunan)
            if not v:
                return None
            return rapor(v[0], v[1], v[2], indir)
    except RuntimeError as hata:
        return str(hata)
    except Exception as hata:
        return "Öngörü hesaplanamadı: %s" % str(hata)[:160]
    return None
