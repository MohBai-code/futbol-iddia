"""Oran aralığı tarayıcı: önümüzdeki maçlarda oranı ARALIK_MIN ile ARALIK_MAX arasında
(varsayılan 1.40'tan büyük, 1.60'tan küçük) olan seçimleri bulur ve her birini dört
sinyalle sınar:

1. Model    — Poisson modelinin olasılığı, oranın ima ettiği olasılıktan yüksek mi?
2. Benzer   — aynı oranlarla oynanmış geçmiş maçlarda bu seçim ima edilenden sık mı tuttu?
3. Puan     — puan durumu seçimi destekliyor mu? (sıra ve maç başı puan farkı)
4. Form     — son maçlardaki form seçimi destekliyor mu?

Sakatlık / ceza bilgisi ücretsiz veri kaynağında yok; raporda elle kontrol için hatırlatılır.

Kullanım:
    python -m iddia aralik                 # 1.40 < oran < 1.60
    python -m iddia aralik --min 1.30 --max 1.50
    python -m iddia aralik-test            # bu kuralların geçmişte nasıl sonuç verdiği
"""
from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd

from . import benzer, config, data, markets, model

# Oranı veri kaynağında bulunan pazarlar
PAZAR = {"1": "MS 1", "x": "MS X", "2": "MS 2", "ust": "2.5 Üst", "alt": "2.5 Alt"}
ODDS_KEY = {"1": "o_1", "x": "o_x", "2": "o_2", "ust": "o_ust", "alt": "o_alt"}
SINYALLER = ("model", "benzer", "puan", "form")


# ---------------------------------------------------------------- yardımcılar

def in_range(o, lo: float, hi: float) -> bool:
    """Kullanıcının istediği gibi: lo'dan büyük, hi'dan küçük."""
    return o is not None and np.isfinite(o) and lo < o < hi


def implied_prob(row, key: str) -> float:
    """Bahis sitesinin payı çıkarılmış olasılık."""
    if key in ("1", "x", "2"):
        o = (row.o_1, row.o_x, row.o_2)
        if not np.isfinite(o).all():
            return 1 / getattr(row, ODDS_KEY[key])
        return dict(zip(("1", "x", "2"), markets.implied(*o)))[key]
    u, a = row.o_ust, row.o_alt
    if np.isfinite(u) and np.isfinite(a):
        return (1 / u if key == "ust" else 1 / a) / (1 / u + 1 / a)
    return 1 / (u if key == "ust" else a)


def won(key: str, hg: int, ag: int) -> bool:
    return {
        "1": hg > ag, "x": hg == ag, "2": hg < ag,
        "ust": hg + ag >= 3, "alt": hg + ag < 3,
    }[key]


def season_start(d) -> pd.Timestamp:
    d = pd.Timestamp(d)
    return pd.Timestamp(year=d.year if d.month >= 7 else d.year - 1, month=7, day=1)


def puan_durumu(df: pd.DataFrame, as_of) -> pd.DataFrame:
    """`as_of` öncesi, o sezonun puan tablosu (O, G, B, M, AG, YG, AV, P, PO, Sıra)."""
    as_of = pd.Timestamp(as_of)
    s = df[(df["date"] >= season_start(as_of)) & (df["date"] < as_of)]
    rows = []
    for side, gf, ga in (("home", "hg", "ag"), ("away", "ag", "hg")):
        t = pd.DataFrame({"takim": s[side], "ag": s[gf], "yg": s[ga]})
        rows.append(t)
    t = pd.concat(rows, ignore_index=True) if rows else pd.DataFrame(columns=["takim", "ag", "yg"])
    if t.empty:
        return pd.DataFrame(columns=["O", "G", "B", "M", "AG", "YG", "AV", "P", "PO", "Sira"])
    t["G"] = (t["ag"] > t["yg"]).astype(int)
    t["B"] = (t["ag"] == t["yg"]).astype(int)
    t["M"] = (t["ag"] < t["yg"]).astype(int)
    g = t.groupby("takim").agg(O=("ag", "size"), G=("G", "sum"), B=("B", "sum"), M=("M", "sum"),
                               AG=("ag", "sum"), YG=("yg", "sum"))
    g["AV"] = g["AG"] - g["YG"]
    g["P"] = 3 * g["G"] + g["B"]
    g["PO"] = g["P"] / g["O"]
    g = g.sort_values(["P", "AV", "AG"], ascending=False)
    g["Sira"] = range(1, len(g) + 1)
    return g


def form(df: pd.DataFrame, team: str, as_of, venue: str | None = None, n: int = None) -> dict:
    """`as_of` öncesi son n maç: maç başı puan, 2.5 üst oranı, seri."""
    n = n or config.ARALIK_FORM_N
    d = df[df["date"] < pd.Timestamp(as_of)]
    if venue == "ev":
        g = d[d["home"] == team]
    elif venue == "dep":
        g = d[d["away"] == team]
    else:
        g = d[(d["home"] == team) | (d["away"] == team)]
    g = g.tail(n)
    if g.empty:
        return {"n": 0, "po": float("nan"), "ust": float("nan"), "seri": "-"}
    gf = np.where(g["home"] == team, g["hg"], g["ag"])
    ga = np.where(g["home"] == team, g["ag"], g["hg"])
    pts = np.where(gf > ga, 3, np.where(gf == ga, 1, 0))
    seri = " ".join("G" if p == 3 else "B" if p == 1 else "M" for p in pts)
    return {"n": len(g), "po": float(pts.mean()), "ust": float(((gf + ga) >= 3).mean()), "seri": seri}


def benzer_oran(pool: pd.DataFrame, row, key: str, before) -> tuple[int, float]:
    """Benzer oranlı geçmiş maçlarda bu seçimin tutma oranı (maç sayısı, oran)."""
    if key in ("1", "x", "2"):
        if not np.isfinite([row.o_1, row.o_x, row.o_2]).all():
            return 0, float("nan")
        sim = benzer.similar(pool, row.o_1, row.o_x, row.o_2, before=before)
    else:
        o = getattr(row, ODDS_KEY[key])
        col = ODDS_KEY[key]
        m = ((pool[col] / o - 1).abs() <= config.SIMILAR_TOL) & (pool["date"] < pd.Timestamp(before))
        sim = pool[m]
    if sim.empty:
        return 0, float("nan")
    hits = np.array([won(key, h, a) for h, a in zip(sim["hg"].astype(int), sim["ag"].astype(int))])
    return len(sim), float(hits.mean())


# ---------------------------------------------------------------- sinyaller

def signals(key, p_model, p_imp, sim_n, sim_rate, tablo, home, away, fh, fa, fh_ev, fa_dep) -> dict:
    """Her sinyal: True (destekliyor), False (karşı), None (veri yetersiz)."""
    s = {"model": p_model > p_imp}

    s["benzer"] = None if sim_n < config.SIMILAR_MIN_N else sim_rate > p_imp

    if home in tablo.index and away in tablo.index and min(tablo.loc[home, "O"], tablo.loc[away, "O"]) >= 4:
        h, a = tablo.loc[home], tablo.loc[away]
        fark = h["PO"] - a["PO"]   # ev sahibinin maç başı puan üstünlüğü
        if key == "1":
            s["puan"] = h["Sira"] < a["Sira"] and fark >= 0.3
        elif key == "2":
            s["puan"] = a["Sira"] < h["Sira"] and fark <= -0.3
        elif key == "x":
            s["puan"] = abs(fark) < 0.3
        else:  # gol pazarları: iki takımın maç başı toplam gol ortalaması
            gol = ((h["AG"] + h["YG"]) / h["O"] + (a["AG"] + a["YG"]) / a["O"]) / 2
            s["puan"] = gol >= 2.7 if key == "ust" else gol <= 2.4
    else:
        s["puan"] = None

    if min(fh["n"], fa["n"]) >= 4:
        # genel form + ev/deplasman formu birlikte
        ev = (fh["po"] + fh_ev["po"]) / 2 if fh_ev["n"] else fh["po"]
        dep = (fa["po"] + fa_dep["po"]) / 2 if fa_dep["n"] else fa["po"]
        if key == "1":
            s["form"] = ev - dep >= 0.4
        elif key == "2":
            s["form"] = dep - ev >= 0.4
        elif key == "x":
            s["form"] = abs(ev - dep) < 0.4
        elif key == "ust":
            s["form"] = (fh["ust"] + fa["ust"]) / 2 >= 0.6
        else:
            s["form"] = (fh["ust"] + fa["ust"]) / 2 <= 0.4
    else:
        s["form"] = None
    return {k: None if v is None else bool(v) for k, v in s.items()}


def puanla(s: dict) -> tuple[int, int]:
    """(destekleyen sinyal sayısı, bilgisi olan sinyal sayısı)"""
    known = [v for v in s.values() if v is not None]
    return sum(bool(v) for v in known), len(known)


def _secimleri_bul(df, mdl, pool, games, lo, hi):
    """Verilen maçlar için aralıktaki tüm seçimleri ve sinyallerini üretir."""
    out = []
    for g in games.itertuples():
        if min(mdl.matches_of(g.home), mdl.matches_of(g.away)) < config.MIN_TEAM_MATCHES:
            continue
        keys = [k for k in PAZAR if in_range(getattr(g, ODDS_KEY[k]), lo, hi)]
        if not keys:
            continue
        p = markets.probabilities(mdl.score_matrix(g.home, g.away))
        tablo = puan_durumu(df, g.date)
        fh, fa = form(df, g.home, g.date), form(df, g.away, g.date)
        fh_ev, fa_dep = form(df, g.home, g.date, "ev"), form(df, g.away, g.date, "dep")
        for k in keys:
            o = float(getattr(g, ODDS_KEY[k]))
            pi = implied_prob(g, k)
            n, rate = benzer_oran(pool, g, k, before=g.date)
            s = signals(k, p[k], pi, n, rate, tablo, g.home, g.away, fh, fa, fh_ev, fa_dep)
            dest, bilgi = puanla(s)
            sira = lambda t: int(tablo.loc[t, "Sira"]) if t in tablo.index else None  # noqa: E731
            out.append({
                "row": g, "pazar": k, "oran": o, "p_model": p[k], "p_imp": pi,
                "sim_n": n, "sim_rate": rate, "sinyal": s, "dest": dest, "bilgi": bilgi,
                "sira_ev": sira(g.home), "sira_dep": sira(g.away),
                "seri_ev": fh["seri"], "seri_dep": fa["seri"],
            })
    return out


# ---------------------------------------------------------------- rapor

def _pct(p) -> str:
    return "-" if p is None or p != p else f"%{p * 100:.0f}"


def _isaret(v) -> str:
    return "✅" if v is True else "❌" if v is False else "➖"


def build(today: date | None = None, lo: float = None, hi: float = None) -> str:
    lo = config.ARALIK_MIN if lo is None else lo
    hi = config.ARALIK_MAX if hi is None else hi
    today = pd.Timestamp(today or date.today())
    end = today + pd.Timedelta(days=config.REPORT_DAYS)
    fx = data.load_fixtures()
    fx = fx[(fx["date"] >= today) & (fx["date"] <= end)]
    pool = benzer.load_pool()

    secim = []
    for div, name in config.LEAGUES.items():
        games = fx[fx["div"] == div]
        if games.empty:
            continue
        try:
            df = data.load_results(div)
            mdl = model.fit(df, as_of=today)
        except (FileNotFoundError, ValueError):
            continue
        for c in _secimleri_bul(df, mdl, pool, games, lo, hi):
            c["lig"] = name
            secim.append(c)

    secim.sort(key=lambda c: (-c["dest"], -(c["p_model"] - c["p_imp"]), c["row"].date))
    L = [
        f"# Oran Aralığı Taraması {lo:.2f} – {hi:.2f} · {today:%d.%m.%Y}",
        "",
        f"Kapsam: {today:%d.%m} – {end:%d.%m}, {len(config.LEAGUES)} lig. Oranı **{lo:.2f}'ten büyük, "
        f"{hi:.2f}'ten küçük** olan her seçim (MS 1/X/2, 2.5 Alt/Üst) dört sinyalle sınandı:",
        "",
        "- **Model**: Poisson modelinin olasılığı oranın ima ettiğinden yüksek mi",
        f"- **Benzer**: aynı oranlarla oynanmış geçmiş maçlarda (±%{config.SIMILAR_TOL * 100:.0f}) bu seçim "
        "ima edilenden sık tuttu mu (en az " + str(config.SIMILAR_MIN_N) + " maç gerekir)",
        "- **Puan**: puan durumu (sıra, maç başı puan; gol pazarlarında maç başı gol) destekliyor mu",
        f"- **Form**: son {config.ARALIK_FORM_N} maç (genel + ev/deplasman) destekliyor mu",
        "",
        "✅ destekliyor · ❌ karşı · ➖ veri yetersiz. Sıralama: önce destekleyen sinyal sayısı.",
        "",
        "⚠️ **Sakatlık ve cezalar** ücretsiz veride yok. Oynamadan önce iki takımın eksiklerine "
        "mutlaka bak (Mackolik, Sofascore, Flashscore). Önemli bir oyuncu yoksa sinyaller geçersiz olabilir.",
        "",
    ]
    if not secim:
        L.append("Bu aralıkta oranı olan seçim bulunamadı (fikstür oranları henüz yayımlanmamış olabilir).")
        return "\n".join(L) + "\n"

    guclu = [c for c in secim if c["dest"] >= 3]
    L += [f"## Öne çıkanlar (en az 3 sinyal destekliyor): {len(guclu)} seçim", ""]
    L += _tablo(guclu) if guclu else ["Bu hafta 3 ya da 4 sinyalin aynı anda desteklediği seçim yok.", ""]

    L += [f"## Aralıktaki tüm seçimler: {len(secim)}", ""]
    L += _tablo(secim)

    L += ["## Öne çıkanların ayrıntısı", ""]
    for c in guclu:
        g = c["row"]
        L += [
            f"### {g.date:%d.%m} {g.home} – {g.away} · {PAZAR[c['pazar']]} @ {c['oran']:.2f}",
            "",
            f"- Lig: {c['lig']} · Puan durumu: {g.home} {c['sira_ev'] or '-'}. sırada, "
            f"{g.away} {c['sira_dep'] or '-'}. sırada",
            f"- Form (eskiden yeniye): {g.home} `{c['seri_ev']}` · {g.away} `{c['seri_dep']}`",
            f"- Oranın ima ettiği {_pct(c['p_imp'])} · model {_pct(c['p_model'])} · "
            f"benzer {c['sim_n']} maçta {_pct(c['sim_rate'])} tuttu",
            "- Sinyaller: " + ", ".join(f"{k} {_isaret(c['sinyal'][k])}" for k in SINYALLER),
            f"- Ayrıntı için: Actions > Maç analiz et > `{g.home}` / `{g.away}`",
            "",
        ]
    L += [
        "---",
        "Sinyaller garanti değildir. Bu oran aralığında bahis şirketleri genelde isabetlidir; kuralların "
        "geçmişteki sonucu için `reports/aralik-backtest.txt` dosyasına bak. Kaybetmeyi göze "
        "alamayacağın parayla oynama.",
    ]
    return "\n".join(L) + "\n"


def _tablo(rows) -> list[str]:
    L = [
        "| Tarih | Lig | Maç | Seçim | Oran | İma | Model | Benzer (n) | Sıra | Model | Benzer | Puan | Form | Destek |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for c in rows:
        g, s = c["row"], c["sinyal"]
        L.append(
            f"| {g.date:%d.%m} | {c['lig']} | {g.home} – {g.away} | {PAZAR[c['pazar']]} | {c['oran']:.2f} "
            f"| {_pct(c['p_imp'])} | {_pct(c['p_model'])} | {_pct(c['sim_rate'])} ({c['sim_n']}) "
            f"| {c['sira_ev'] or '-'} – {c['sira_dep'] or '-'} "
            f"| {_isaret(s['model'])} | {_isaret(s['benzer'])} | {_isaret(s['puan'])} | {_isaret(s['form'])} "
            f"| {c['dest']}/{c['bilgi']} |"
        )
    L.append("")
    return L


def write(today: date | None = None, lo: float = None, hi: float = None):
    today = today or date.today()
    config.REPORT_DIR.mkdir(parents=True, exist_ok=True)
    path = config.REPORT_DIR / f"aralik-{today:%Y-%m-%d}.md"
    path.write_text(build(today, lo, hi), encoding="utf-8")
    return path


# ---------------------------------------------------------------- geçmişe dönük test

def backtest(lo: float = None, hi: float = None, last_n: int = 380) -> str:
    """Her ligin son `last_n` maçında: model haftalık yeniden kurulur, benzer maçlar, puan
    durumu ve form yalnızca maç gününden ÖNCEKİ veriden hesaplanır (geleceğe bakmaz)."""
    lo = config.ARALIK_MIN if lo is None else lo
    hi = config.ARALIK_MAX if hi is None else hi
    pool = benzer.load_pool()
    kayit = []
    for div, name in config.LEAGUES.items():
        try:
            df = data.load_results(div)
        except FileNotFoundError:
            continue
        test = df.tail(last_n)
        week = test["date"].dt.to_period("W").dt.start_time
        for start, games in test.groupby(week):
            try:
                mdl = model.fit(df, as_of=start)
            except ValueError:
                continue
            for c in _secimleri_bul(df, mdl, pool, games, lo, hi):
                g = c["row"]
                ok = won(c["pazar"], int(g.hg), int(g.ag))
                kayit.append({"lig": name, "pazar": c["pazar"], "dest": c["dest"], "bilgi": c["bilgi"],
                              "kar": c["oran"] - 1 if ok else -1.0, "tuttu": ok, "oran": c["oran"],
                              **{f"s_{k}": c["sinyal"][k] for k in SINYALLER}})
    if not kayit:
        return "Veri yok."
    t = pd.DataFrame(kayit)

    def satir(ad, d):
        if d.empty:
            return f"{ad:<34} {0:>6}"
        return (f"{ad:<34} {len(d):>6}  {d['tuttu'].mean():>6.0%}  {d['oran'].mean():>5.2f}"
                f"  {d['kar'].mean():>+7.1%}")

    out = [
        f"Oran aralığı {lo:.2f} < oran < {hi:.2f} · her ligin son {last_n} maçı",
        "",
        f"{'Kural':<34} {'Bahis':>6}  {'İsabet':>6}  {'Ort.o':>5}  {'Getiri':>7}",
        satir("Aralıktaki tüm seçimler", t),
    ]
    for k in PAZAR:
        out.append(satir(f"  sadece {PAZAR[k]}", t[t["pazar"] == k]))
    for k in SINYALLER:
        out.append(satir(f"{k} sinyali ✅", t[t[f"s_{k}"] == True]))  # noqa: E712
    for d in (2, 3):
        out.append(satir(f"en az {d} sinyal destekliyor", t[t["dest"] >= d]))
    out.append(satir("4 sinyalin 4'ü de destekliyor", t[(t["dest"] == 4) & (t["bilgi"] == 4)]))
    out += [
        "",
        "Getiri: her bahse 1 birim yatırılsa bahis başına ortalama kâr/zarar.",
        "Bahis şirketi payı yüzünden 'tüm seçimler' satırı genelde %-3 ile %-7 arası çıkar.",
        "Bir kural ancak yüzlerce bahiste sürekli artıda kalırsa anlamlıdır; 100'den az bahis şanstır.",
    ]
    return "\n".join(out)
