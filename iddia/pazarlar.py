"""Bütün bahis pazarları: İY, İY/MS, tüm alt/üstler, takım golleri, handikaplı MS, KG, tek/çift...

Her pazarın sonucu ilk yarı + maç sonu skorundan hesaplanır, bu yüzden football-data'daki
her geçmiş maç için bütün pazarların tutup tutmadığı bilinir. Olasılık iki kaynaktan gelir:

- **Benzer**: aynı oranlarla oynanmış geçmiş maçlarda bu pazar ne sıklıkla tuttu
  (eşleştirme MS 1/X/2 + varsa 2.5 Alt/Üst oranı + varsa Asya handikap çizgisi ile)
- **Model**: Poisson takım gücü modelinden ilk yarı ve ikinci yarı gol dağılımı

Kullanım:
    python -m iddia tercih Galatasaray Fenerbahçe       # tek maç, oranexcel tarzı tercih
    python -m iddia tercih X Y --oran 1.85 3.50 4.20 --ust 1.90
    python -m iddia pazar-tara --min 1.40 --max 1.60      # haftanın bütün maçları, bütün pazarlar
    python -m iddia pazar-test                            # olasılıklar geçmişte tuttu mu?
"""
from __future__ import annotations

from datetime import date
from math import exp, factorial

import numpy as np
import pandas as pd

from . import aralik, benzer, config, data, model

# ------------------------------------------------------------------ pazar tanımları
# Her pazar: (anahtar, ad, grup, fonksiyon(iyh, iya, h, a) -> bool dizi)
# iyh/iya = ilk yarı golleri, h/a = maç sonu golleri


def _hc(d):  # handikaplı MS: ev sahibinin skoruna d eklenir (iddaa'daki "Handikaplı MS")
    return [
        (f"h{d:+d}_1", f"Handikap ({d:+d}) 1", "Handikaplı MS", lambda i, j, h, a, d=d: h + d > a),
        (f"h{d:+d}_x", f"Handikap ({d:+d}) X", "Handikaplı MS", lambda i, j, h, a, d=d: h + d == a),
        (f"h{d:+d}_2", f"Handikap ({d:+d}) 2", "Handikaplı MS", lambda i, j, h, a, d=d: h + d < a),
    ]


def _au(prefix, label, group, fn, lines):
    out = []
    for ln in lines:
        k = str(ln).replace(".", "")
        out.append((f"{prefix}{k}_alt", f"{label} {ln} Alt".strip(), group, lambda i, j, h, a, ln=ln: fn(i, j, h, a) < ln))
        out.append((f"{prefix}{k}_ust", f"{label} {ln} Üst".strip(), group, lambda i, j, h, a, ln=ln: fn(i, j, h, a) > ln))
    return out


def _sonuc(x, y):
    return np.where(x > y, 1, np.where(x == y, 0, 2))


_IYMS = {(r1, r2): f"{a}/{b}" for r1, a in ((1, "1"), (0, "X"), (2, "2")) for r2, b in ((1, "1"), (0, "X"), (2, "2"))}

PAZARLAR = (
    [
        ("ms_1", "MS 1", "Maç sonucu", lambda i, j, h, a: h > a),
        ("ms_x", "MS X", "Maç sonucu", lambda i, j, h, a: h == a),
        ("ms_2", "MS 2", "Maç sonucu", lambda i, j, h, a: h < a),
        ("cs_1x", "ÇŞ 1-X", "Çifte şans", lambda i, j, h, a: h >= a),
        ("cs_12", "ÇŞ 1-2", "Çifte şans", lambda i, j, h, a: h != a),
        ("cs_x2", "ÇŞ X-2", "Çifte şans", lambda i, j, h, a: h <= a),
        ("iy_1", "İY 1", "İlk yarı", lambda i, j, h, a: i > j),
        ("iy_x", "İY X", "İlk yarı", lambda i, j, h, a: i == j),
        ("iy_2", "İY 2", "İlk yarı", lambda i, j, h, a: i < j),
        ("iycs_1x", "İY ÇŞ 1-X", "İlk yarı", lambda i, j, h, a: i >= j),
        ("iycs_x2", "İY ÇŞ X-2", "İlk yarı", lambda i, j, h, a: i <= j),
        ("2y_1", "2.Y 1", "İkinci yarı", lambda i, j, h, a: h - i > a - j),
        ("2y_x", "2.Y X", "İkinci yarı", lambda i, j, h, a: h - i == a - j),
        ("2y_2", "2.Y 2", "İkinci yarı", lambda i, j, h, a: h - i < a - j),
    ]
    + [
        (f"iyms_{v.replace('/', '')}", f"İY/MS {v}", "İY/MS",
         lambda i, j, h, a, r1=r1, r2=r2: (_sonuc(i, j) == r1) & (_sonuc(h, a) == r2))
        for (r1, r2), v in _IYMS.items()
    ]
    + _au("au", "", "Alt/Üst", lambda i, j, h, a: h + a, [0.5, 1.5, 2.5, 3.5, 4.5, 5.5])
    + _au("iyau", "İY", "İlk yarı alt/üst", lambda i, j, h, a: i + j, [0.5, 1.5, 2.5])
    + _au("2yau", "2.Y", "İkinci yarı alt/üst", lambda i, j, h, a: (h - i) + (a - j), [0.5, 1.5, 2.5])
    + _au("ev", "Ev", "Takım golleri", lambda i, j, h, a: h, [0.5, 1.5, 2.5])
    + _au("dep", "Dep", "Takım golleri", lambda i, j, h, a: a, [0.5, 1.5, 2.5])
    + _au("eviy", "Ev İY", "Takım golleri", lambda i, j, h, a: i, [0.5, 1.5])
    + _au("depiy", "Dep İY", "Takım golleri", lambda i, j, h, a: j, [0.5, 1.5])
    + _hc(-2) + _hc(-1) + _hc(1) + _hc(2)
    + [
        ("kg_var", "KG Var", "Karşılıklı gol", lambda i, j, h, a: (h > 0) & (a > 0)),
        ("kg_yok", "KG Yok", "Karşılıklı gol", lambda i, j, h, a: (h == 0) | (a == 0)),
        ("iykg_var", "İY KG Var", "Karşılıklı gol", lambda i, j, h, a: (i > 0) & (j > 0)),
        ("iykg_yok", "İY KG Yok", "Karşılıklı gol", lambda i, j, h, a: (i == 0) | (j == 0)),
        ("2ykg_var", "2.Y KG Var", "Karşılıklı gol", lambda i, j, h, a: (h - i > 0) & (a - j > 0)),
        ("tek", "Tek", "Tek/Çift", lambda i, j, h, a: (h + a) % 2 == 1),
        ("cift", "Çift", "Tek/Çift", lambda i, j, h, a: (h + a) % 2 == 0),
        ("tg_01", "Toplam gol 0-1", "Toplam gol aralığı", lambda i, j, h, a: h + a <= 1),
        ("tg_23", "Toplam gol 2-3", "Toplam gol aralığı", lambda i, j, h, a: (h + a >= 2) & (h + a <= 3)),
        ("tg_45", "Toplam gol 4-5", "Toplam gol aralığı", lambda i, j, h, a: (h + a >= 4) & (h + a <= 5)),
        ("tg_6", "Toplam gol 6+", "Toplam gol aralığı", lambda i, j, h, a: h + a >= 6),
        ("ilkyari_fazla", "Daha çok gol: 1. yarı", "Yarı", lambda i, j, h, a: (i + j) > (h + a - i - j)),
        ("esit_yari", "Daha çok gol: eşit", "Yarı", lambda i, j, h, a: (i + j) == (h + a - i - j)),
        ("ikinciyari_fazla", "Daha çok gol: 2. yarı", "Yarı", lambda i, j, h, a: (i + j) < (h + a - i - j)),
        ("ms1_ust", "MS 1 & 2.5 Üst", "Kombine", lambda i, j, h, a: (h > a) & (h + a > 2.5)),
        ("ms1_kg", "MS 1 & KG Var", "Kombine", lambda i, j, h, a: (h > a) & (a > 0)),
        ("ms2_ust", "MS 2 & 2.5 Üst", "Kombine", lambda i, j, h, a: (h < a) & (h + a > 2.5)),
        ("cs1x_15ust", "ÇŞ 1-X & 1.5 Üst", "Kombine", lambda i, j, h, a: (h >= a) & (h + a > 1.5)),
        ("csx2_15ust", "ÇŞ X-2 & 1.5 Üst", "Kombine", lambda i, j, h, a: (h <= a) & (h + a > 1.5)),
    ]
)
KEYS = [p[0] for p in PAZARLAR]
AD = {p[0]: p[1] for p in PAZARLAR}
GRUP = {p[0]: p[2] for p in PAZARLAR}
IY_GEREKLI = {p[0] for p in PAZARLAR if p[2] in ("İlk yarı", "İkinci yarı", "İY/MS", "İlk yarı alt/üst",
                                                   "İkinci yarı alt/üst", "Yarı")
              or p[0].startswith(("eviy", "depiy", "iykg", "2ykg"))}
# football-data'da gerçek oranı olan pazarlar -> fikstür sütunu
GERCEK_ORAN = {"ms_1": "o_1", "ms_x": "o_x", "ms_2": "o_2", "au25_ust": "o_ust", "au25_alt": "o_alt"}


def sonuclar(iyh, iya, h, a) -> np.ndarray:
    """N maç x len(PAZARLAR) True/False matrisi. İY skoru bilinmeyen maçta İY pazarları NaN."""
    iyh, iya, h, a = (np.asarray(x, float) for x in (iyh, iya, h, a))
    out = np.empty((len(h), len(PAZARLAR)))
    iy_yok = np.isnan(iyh) | np.isnan(iya)
    for c, (k, _, _, fn) in enumerate(PAZARLAR):
        v = fn(np.nan_to_num(iyh), np.nan_to_num(iya), h, a).astype(float)
        if k in IY_GEREKLI:
            v[iy_yok] = np.nan
        out[:, c] = v
    return out


# ------------------------------------------------------------------ model: iki yarı Poisson

def _pois(lam, n):
    return np.array([exp(-lam) * lam**k / factorial(k) for k in range(n)])


_G = 7  # yarı başına 0..6 gol
_I, _J, _K, _L = np.meshgrid(*[np.arange(_G)] * 4, indexing="ij")
_GRID = sonuclar(_I.ravel(), _J.ravel(), (_I + _K).ravel(), (_J + _L).ravel())


def model_olasilik(lh: float, la: float, iy_pay: float) -> np.ndarray:
    """Maç sonu gol beklentisi (lh, la) ve ilk yarıdaki gol payından bütün pazarların olasılığı."""
    p = np.einsum("i,j,k,l->ijkl", _pois(lh * iy_pay, _G), _pois(la * iy_pay, _G),
                  _pois(lh * (1 - iy_pay), _G), _pois(la * (1 - iy_pay), _G)).ravel()
    p /= p.sum()
    return p @ _GRID


def iy_payi(df: pd.DataFrame) -> float:
    d = df.dropna(subset=["iyh", "iya"])
    tot = (d["hg"] + d["ag"]).sum()
    return float(((d["iyh"] + d["iya"]).sum() / tot)) if tot else 0.45


# ------------------------------------------------------------------ benzer maçlar

class Havuz:
    """Tüm liglerin oranı bilinen maçları + her maçın bütün pazar sonuçları (bir kez hesaplanır)."""

    def __init__(self, pool: pd.DataFrame | None = None):
        self.df = (pool if pool is not None else benzer.load_pool()).reset_index(drop=True)
        for c in ("iyh", "iya", "o_ust", "ah"):
            if c not in self.df:
                self.df[c] = np.nan
        self.sonuc = sonuclar(self.df["iyh"], self.df["iya"], self.df["hg"], self.df["ag"])

    def esles(self, o1, ox, o2, o_ust=None, ah=None, before=None):
        """En sıkı eşleşmeden gevşeğe: (seviye adı, maske). İlk yeterli olanı seçmek çağırana kalmış."""
        d, t = self.df, config.SIMILAR_TOL
        ms = ((d["o_1"] / o1 - 1).abs() <= t) & ((d["o_x"] / ox - 1).abs() <= t) & ((d["o_2"] / o2 - 1).abs() <= t)
        if before is not None:
            ms &= d["date"] < pd.Timestamp(before)
        seviyeler = []
        if o_ust is not None and np.isfinite(o_ust):
            au = ms & ((d["o_ust"] / o_ust - 1).abs() <= t)
            if ah is not None and np.isfinite(ah):
                seviyeler.append(("MS + 2.5 AÜ + handikap çizgisi", (au & (d["ah"] == ah)).to_numpy()))
            seviyeler.append(("MS + 2.5 Alt/Üst oranı", au.to_numpy()))
        seviyeler.append(("MS 1/X/2 oranı", ms.to_numpy()))
        return seviyeler

    def sec(self, o1, ox, o2, o_ust=None, ah=None, before=None):
        """Örnek sayısı yeterli olan en sıkı eşleşme (seviye, maske)."""
        sev = self.esles(o1, ox, o2, o_ust, ah, before)
        for ad, m in sev:
            if m.sum() >= config.SIMILAR_MIN_N:
                return ad, m
        return sev[-1]

    def oranlar(self, mask) -> tuple[np.ndarray, np.ndarray]:
        """Her pazarın tutma oranı ve kaç maça dayandığı."""
        s = self.sonuc[mask]
        n = np.sum(~np.isnan(s), axis=0)
        with np.errstate(invalid="ignore"):
            r = np.nanmean(s, axis=0) if len(s) else np.full(len(KEYS), np.nan)
        return r, n


# ------------------------------------------------------------------ birleştirme ve tercih

def birlestir(r_benzer, n_benzer, p_model) -> np.ndarray:
    """Benzer maç yeterliyse benzer ile modelin ortalaması, değilse model."""
    yeterli = n_benzer >= config.SIMILAR_MIN_N
    return np.where(yeterli & np.isfinite(r_benzer), (r_benzer + p_model) / 2, p_model)


def tercihler(p: np.ndarray, r_benzer, n_benzer, p_model) -> dict:
    """oranexcel tarzı: ana tercih, alternatifler, canlı (ilk yarı) tercih, İY/MS, skor yerine en olası aralık."""
    idx = {k: c for c, k in enumerate(KEYS)}
    min_p = 1 / config.TERCIH_MIN_ADIL     # çok düşük oranlı (0.5 Üst gibi) bariz pazarları ele
    uyum = lambda c: (n_benzer[c] < config.SIMILAR_MIN_N) or (  # noqa: E731
        abs(r_benzer[c] - p_model[c]) <= config.TERCIH_UYUM)
    aday = [c for c in range(len(KEYS)) if p[c] <= min_p and np.isfinite(p[c]) and uyum(c)
            and GRUP[KEYS[c]] not in ("İY/MS", "Kombine")]
    aday.sort(key=lambda c: -p[c])
    ana = aday[0] if aday else None
    alt, gruplar = [], {GRUP[KEYS[ana]]} if ana is not None else set()
    for c in aday[1:]:
        if len(alt) == 2:
            break
        if GRUP[KEYS[c]] not in gruplar:
            alt.append(c)
            gruplar.add(GRUP[KEYS[c]])
    canli = next((c for c in aday if KEYS[c].startswith(("iy_", "iycs", "iyau", "iykg", "eviy", "depiy"))), None)
    iyms = max((idx[k] for k in KEYS if k.startswith("iyms_")), key=lambda c: p[c])
    tg = max((idx[k] for k in KEYS if k.startswith("tg_")), key=lambda c: p[c])
    return {"ana": ana, "alternatif": alt, "canli": canli,
            "iyms": iyms if p[iyms] >= config.TERCIH_IYMS_MIN else None, "tg": tg}


def _pct(x) -> str:
    return "-" if x is None or not np.isfinite(x) else f"%{x * 100:.0f}"


def _adil(x) -> str:
    return "-" if not np.isfinite(x) or x <= 0 else f"{1 / x:.2f}"


# ------------------------------------------------------------------ tek maç raporu

def _iyms_harf(iyh, iya, h, a) -> str:
    if not (np.isfinite(iyh) and np.isfinite(iya)):
        return "-"
    f = lambda x, y: "1" if x > y else "X" if x == y else "2"  # noqa: E731
    return f"{f(iyh, iya)}/{f(h, a)}"


def tercih_raporu(home_q: str, away_q: str, div: str | None = None, oran=None, ust=None,
                  today: date | None = None, havuz: Havuz | None = None) -> str:
    from . import analiz
    hdiv, home = analiz.find_team(home_q, div)
    adiv, away = analiz.find_team(away_q, div or hdiv)
    if hdiv != adiv:
        raise SystemExit(f"{home} ve {away} farklı liglerde.")
    df = data.load_results(hdiv)
    today = pd.Timestamp(today or date.today())
    mdl = model.fit(df)
    lh, la = mdl.rates(home, away)
    pm = model_olasilik(lh, la, iy_payi(df))

    fx = analiz._fixture_odds(hdiv, home, away)
    ah = None
    if oran is None and fx and np.isfinite(fx[1]).all():
        when, oran = fx
        row = data.load_fixtures()
        row = row[(row["div"] == hdiv) & (row["home"] == home) & (row["away"] == away)].iloc[0]
        ust = row.get("o_ust") if ust is None else ust
        ah = row.get("ah")
    else:
        when = today
    havuz = havuz or Havuz()
    L = [f"# {home} – {away} · Tüm pazarlar", "", f"{config.LEAGUES[hdiv]} · {pd.Timestamp(when):%d.%m.%Y}", ""]

    if oran is not None:
        o1, ox, o2 = oran
        seviye, mask = havuz.sec(o1, ox, o2, ust, ah, before=when)
        rb, nb = havuz.oranlar(mask)
        L += [f"Oranlar: MS 1 = {o1:.2f}, X = {ox:.2f}, 2 = {o2:.2f}"
              + (f", 2.5 Üst = {ust:.2f}" if ust is not None and np.isfinite(ust) else "")
              + (f", handikap çizgisi {ah:+.2f}" if ah is not None and np.isfinite(ah) else ""),
              f"Eşleştirme: **{seviye}** (±%{config.SIMILAR_TOL * 100:.0f}) → **{int(mask.sum())} benzer maç**", ""]
    else:
        rb, nb = np.full(len(KEYS), np.nan), np.zeros(len(KEYS), int)
        mask = None
        L += ["Bu maçın oranı fikstürde yok; yalnız model kullanıldı. Oranları biliyorsan `--oran 1 X 2` ver.", ""]

    p = birlestir(rb, nb, pm)
    t = tercihler(p, rb, nb, pm)
    satir = lambda c: (f"**{AD[KEYS[c]]}** — olasılık {_pct(p[c])}, adil oran {_adil(p[c])} "  # noqa: E731
                       f"(benzer {_pct(rb[c])} / {nb[c]} maç, model {_pct(pm[c])})")
    L += ["## Tercihler", ""]
    L.append("- 🎯 ANA TERCİH: " + (satir(t["ana"]) if t["ana"] is not None else "uygun pazar yok"))
    for c in t["alternatif"]:
        L.append("- 🥈 ALTERNATİF: " + satir(c))
    L.append("- 📍 CANLI (ilk yarı): " + (satir(t["canli"]) if t["canli"] is not None else "uygun pazar yok"))
    L.append("- 🥉 İY/MS: " + (satir(t["iyms"]) if t["iyms"] is not None else
                               f"belirsiz (hiçbir İY/MS %{config.TERCIH_IYMS_MIN * 100:.0f}'i geçmiyor)"))
    L.append("- 🔢 Toplam gol: " + satir(t["tg"]))
    L += ["", f"Adil oran = 1 / olasılık. iddaa'daki oran adil orandan **yüksekse** seçim değerlidir.",
          f"Tercih seçerken adil oranı {config.TERCIH_MIN_ADIL:.2f}'den düşük bariz pazarlar (0.5 Üst gibi) ve "
          f"benzer maç ile modelin %{config.TERCIH_UYUM * 100:.0f}'den fazla ayrıştığı pazarlar elendi.", ""]

    if mask is not None and mask.sum():
        sim = havuz.df[mask].sort_values("date", ascending=False).head(config.SIMILAR_SHOW)
        L += ["## Benzer oranlı maçlar (en yeni)", "",
              "| Tarih | Lig | Ev sahibi | Deplasman | 1 | X | 2 | İY | MS | İY/MS |", "|---|---|---|---|---|---|---|---|---|---|"]
        for g in sim.itertuples():
            iy = f"{int(g.iyh)}-{int(g.iya)}" if np.isfinite(g.iyh) and np.isfinite(g.iya) else "-"
            L.append(f"| {g.date:%d.%m.%Y} | {g.lig} | {g.home} | {g.away} | {g.o_1:.2f} | {g.o_x:.2f} | {g.o_2:.2f} "
                     f"| {iy} | {int(g.hg)}-{int(g.ag)} | {_iyms_harf(g.iyh, g.iya, g.hg, g.ag)} |")
        L.append("")

    L += ["## Bütün pazarlar", "", "| Grup | Pazar | Benzer maç | Model | Birleşik | Adil oran |", "|---|---|---|---|---|---|"]
    for c, k in enumerate(KEYS):
        L.append(f"| {GRUP[k]} | {AD[k]} | {_pct(rb[c])} ({nb[c]}) | {_pct(pm[c])} | {_pct(p[c])} | {_adil(p[c])} |")
    L += ["", "---", "Olasılıklar geçmişe dayanır, garanti değildir. Sakatlık/ceza bilgisi yok; oynamadan önce kontrol et."]
    return "\n".join(L) + "\n"


# ------------------------------------------------------------------ haftalık bütün pazar taraması

def tara(today: date | None = None, lo: float = None, hi: float = None) -> list[dict]:
    lo = config.ARALIK_MIN if lo is None else lo
    hi = config.ARALIK_MAX if hi is None else hi
    today = pd.Timestamp(today or date.today())
    fx = data.load_fixtures()
    fx = fx[(fx["date"] >= today) & (fx["date"] <= today + pd.Timedelta(days=config.REPORT_DAYS))]
    havuz = Havuz()
    out = []
    for div, name in config.LEAGUES.items():
        games = fx[fx["div"] == div]
        if games.empty:
            continue
        try:
            df = data.load_results(div)
            mdl = model.fit(df, as_of=today)
        except (FileNotFoundError, ValueError):
            continue
        pay = iy_payi(df)
        tablo = aralik.puan_durumu(df, today)
        for g in games.itertuples():
            if min(mdl.matches_of(g.home), mdl.matches_of(g.away)) < config.MIN_TEAM_MATCHES:
                continue
            out += _mac_secimleri(g, name, mdl, pay, havuz, tablo, df, lo, hi, before=today)
    out.sort(key=lambda c: (-c["guven"], -c["p"]))
    return out


def _mac_secimleri(g, lig, mdl, pay, havuz, tablo, df, lo, hi, before):
    lh, la = mdl.rates(g.home, g.away)
    pm = model_olasilik(lh, la, pay)
    if np.isfinite([g.o_1, g.o_x, g.o_2]).all():
        _, mask = havuz.sec(g.o_1, g.o_x, g.o_2, getattr(g, "o_ust", None), getattr(g, "ah", None), before=before)
        rb, nb = havuz.oranlar(mask)
        marj = 1 / g.o_1 + 1 / g.o_x + 1 / g.o_2 - 1   # bu maçta bahis şirketinin payı
    else:
        rb, nb, marj = np.full(len(KEYS), np.nan), np.zeros(len(KEYS), int), 0.06
    p = birlestir(rb, nb, pm)
    sira = lambda t: int(tablo.loc[t, "Sira"]) if t in tablo.index else None  # noqa: E731
    out = []
    for c, k in enumerate(KEYS):
        if not np.isfinite(p[c]) or p[c] <= 0:
            continue
        gercek = getattr(g, GERCEK_ORAN[k]) if k in GERCEK_ORAN else np.nan
        tahmini = not np.isfinite(gercek)
        oran = 1 / (p[c] * (1 + marj)) if tahmini else float(gercek)
        if not (lo < oran < hi):
            continue
        yeterli = nb[c] >= config.SIMILAR_MIN_N
        # güven: benzer maç ve model aynı şeyi söylüyor mu, oran adil orandan iyi mi
        guven = int(yeterli and abs(rb[c] - pm[c]) <= config.TERCIH_UYUM) + int(pm[c] * oran > 1) \
            + int(yeterli and rb[c] * oran > 1)
        out.append({"row": g, "lig": lig, "k": k, "oran": oran, "tahmini": tahmini, "p": p[c],
                    "rb": rb[c], "nb": int(nb[c]), "pm": pm[c], "guven": guven,
                    "sira": f"{sira(g.home) or '-'} – {sira(g.away) or '-'}"})
    return out


def tarama_raporu(today: date | None = None, lo: float = None, hi: float = None) -> str:
    lo = config.ARALIK_MIN if lo is None else lo
    hi = config.ARALIK_MAX if hi is None else hi
    today = pd.Timestamp(today or date.today())
    sec = tara(today, lo, hi)
    L = [f"# Bütün Pazarlar Taraması {lo:.2f} – {hi:.2f} · {today:%d.%m.%Y}", "",
         f"{len(KEYS)} pazar tarandı (MS, ÇŞ, İY, 2.Y, İY/MS, 0.5–5.5 Alt/Üst, İY ve 2.Y Alt/Üst, takım golleri, "
         "handikaplı MS, KG, tek/çift, toplam gol aralığı, kombineler).", "",
         "- **Oran**: MS 1/X/2 ve 2.5 Alt/Üst'te gerçek piyasa oranı. Diğer pazarlarda bu oranlar veride yok; "
         "olasılık ve maçın kendi kasa payıyla hesaplanan **tahmini oran (≈)** gösterilir. iddaa'daki gerçek oranı kontrol et.",
         "- **Güven (0-3)**: benzer maç ile model aynı fikirde mi, model olasılığı × oran > 1 mi, "
         "benzer maç oranı × oran > 1 mi.", "",
         "⚠️ Sakatlık/ceza bilgisi yok. Kesin kazanç yoktur.", ""]
    if not sec:
        return "\n".join(L + ["Bu aralıkta seçim bulunamadı."]) + "\n"
    L += ["| Tarih | Lig | Maç | Sıra | Pazar | Oran | Olasılık | Benzer (n) | Model | Güven |",
          "|---|---|---|---|---|---|---|---|---|---|"]
    for c in sec[: config.TARAMA_SHOW]:
        g = c["row"]
        L.append(f"| {g.date:%d.%m} | {c['lig']} | {g.home} – {g.away} | {c['sira']} | {AD[c['k']]} "
                 f"| {'≈' if c['tahmini'] else ''}{c['oran']:.2f} | {_pct(c['p'])} | {_pct(c['rb'])} ({c['nb']}) "
                 f"| {_pct(c['pm'])} | {c['guven']}/3 |")
    if len(sec) > config.TARAMA_SHOW:
        L.append(f"\n(En güvenli {config.TARAMA_SHOW} seçim gösterildi, toplam {len(sec)}.)")
    L += ["", "Tek maçın bütün pazarları için: Actions > **Tüm pazar tercih** > ev / deplasman takımı."]
    return "\n".join(L) + "\n"


# ------------------------------------------------------------------ olasılıklar geçmişte tuttu mu?

def test(lo: float = None, hi: float = None, last_n: int = 380) -> str:
    """Her ligin son maçlarında, maç gününden önceki veriyle hesaplanan olasılık ile gerçek
    sonucu kıyaslar. Oranı olmayan pazarlarda getiri hesaplanamaz; bunun yerine
    'dediğimiz olasılık gerçekleşti mi' (kalibrasyon) gösterilir."""
    lo = config.ARALIK_MIN if lo is None else lo
    hi = config.ARALIK_MAX if hi is None else hi
    havuz = Havuz()
    kayit = []
    for div, name in config.LEAGUES.items():
        try:
            df = data.load_results(div)
        except FileNotFoundError:
            continue
        test_df = df.tail(last_n)
        week = test_df["date"].dt.to_period("W").dt.start_time
        for start, games in test_df.groupby(week):
            try:
                mdl = model.fit(df, as_of=start)
            except ValueError:
                continue
            pay = iy_payi(df[df["date"] < start])
            for g in games.itertuples():
                if min(mdl.matches_of(g.home), mdl.matches_of(g.away)) < config.MIN_TEAM_MATCHES:
                    continue
                gercek = sonuclar([g.iyh], [g.iya], [g.hg], [g.ag])[0]
                for c in _mac_secimleri(g, name, mdl, pay, havuz, _BOS, df, lo, hi, before=g.date):
                    sonuc = gercek[KEYS.index(c["k"])]
                    if np.isnan(sonuc):
                        continue
                    kayit.append({"k": c["k"], "grup": GRUP[c["k"]], "p": c["p"], "tuttu": bool(sonuc),
                                  "oran": c["oran"], "tahmini": c["tahmini"], "guven": c["guven"],
                                  "kar": (c["oran"] - 1) if sonuc else -1.0})
    if not kayit:
        return "Veri yok."
    t = pd.DataFrame(kayit)

    def satir(ad, d, kar=False):
        if d.empty:
            return f"{ad:<30} {0:>6}"
        s = f"{ad:<30} {len(d):>6}  {d['p'].mean():>8.0%}  {d['tuttu'].mean():>7.0%}"
        if kar:
            s += f"  {d['kar'].mean():>+7.1%}"
        return s

    out = [f"Bütün pazarlar · oran {lo:.2f} – {hi:.2f} · her ligin son {last_n} maçı", "",
           "Gerçek oranlı pazarlar (MS 1/X/2, 2.5 Alt/Üst) — getiri hesaplanabilir:",
           f"{'Kural':<30} {'Bahis':>6}  {'Beklenen':>8}  {'Gerçek':>7}  {'Getiri':>7}"]
    g = t[~t["tahmini"]]
    out.append(satir("Hepsi", g, True))
    for v in (1, 2, 3):
        out.append(satir(f"güven en az {v}", g[g["guven"] >= v], True))
    out += ["", "Tahmini oranlı pazarlar — sadece 'dediğimiz olasılık tuttu mu':",
            f"{'Grup':<30} {'Seçim':>6}  {'Beklenen':>8}  {'Gerçek':>7}"]
    h = t[t["tahmini"]]
    for grp, d in h.groupby("grup"):
        out.append(satir(grp, d))
    out.append(satir("Hepsi", h))
    for v in (1, 2, 3):
        out.append(satir(f"güven en az {v}", h[h["guven"] >= v]))
    out += ["", "Beklenen ≈ Gerçek ise olasılıklar doğru ayarlı demektir. Gerçek, beklenenden belirgin",
            "düşükse sistem o pazarda kendine fazla güveniyordur. Doğru olasılık tek başına kazanç değildir:",
            "iddaa'nın oranı adil orandan yüksek olmalı."]
    return "\n".join(out)


_BOS = pd.DataFrame(columns=["O", "Sira"])


def yaz(name: str, text: str, today: date | None = None):
    today = today or date.today()
    config.REPORT_DIR.mkdir(parents=True, exist_ok=True)
    path = config.REPORT_DIR / f"{name}-{today:%Y-%m-%d}.md"
    path.write_text(text, encoding="utf-8")
    return path
