"""Oran aralığı tarayıcı testleri (sahte veriyle, internetsiz)."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from iddia import aralik, benzer, config, data  # noqa: E402
from test_model import synthetic  # noqa: E402


def _with_odds(df: pd.DataFrame) -> pd.DataFrame:
    """Sahte maçlara takım gücünden türeyen oranlar ekle."""
    rng = np.random.default_rng(3)
    s = {f"T{i}": v for i, v in enumerate(np.linspace(1.6, 0.6, 10))}
    r = df["home"].map(s) / df["away"].map(s)
    p1 = (0.45 * r / (r + 0.6)).clip(0.08, 0.85) + 0.1
    p2 = (0.45 / (r + 0.6) / 1.4).clip(0.05, 0.75)
    px = (1 - p1 - p2).clip(0.1, 0.35)
    tot = p1 + px + p2
    df = df.copy()
    df["o_1"] = (tot / p1 / 1.05).round(2)
    df["o_x"] = (tot / px / 1.05).round(2)
    df["o_2"] = (tot / p2 / 1.05).round(2)
    df["o_ust"] = rng.uniform(1.4, 2.4, len(df)).round(2)
    df["o_alt"] = (1 / (1.06 - 1 / df["o_ust"])).round(2)
    df["div"] = "T1"
    return df


@pytest.fixture
def fake(monkeypatch):
    df = _with_odds(synthetic(n_rounds=6))
    played = df.iloc[:-30]
    fixtures = df.iloc[-30:].copy()
    today = fixtures["date"].min().normalize()
    monkeypatch.setattr(config, "LEAGUES", {"T1": "Süper Lig"})

    def load_results(div):
        if div != "T1":
            raise FileNotFoundError(div)
        return played.copy()

    monkeypatch.setattr(data, "load_results", load_results)
    monkeypatch.setattr(data, "load_fixtures", lambda: fixtures.copy())
    monkeypatch.setattr(config, "REPORT_DAYS", 30)
    return played, fixtures, today


def test_aralik_siniri():
    assert aralik.in_range(1.50, 1.40, 1.60)
    assert not aralik.in_range(1.40, 1.40, 1.60)   # 1.40'tan büyük olmalı
    assert not aralik.in_range(1.60, 1.40, 1.60)   # 1.60'tan küçük olmalı
    assert not aralik.in_range(float("nan"), 1.40, 1.60)


def test_puan_durumu():
    df = pd.DataFrame({
        "date": pd.to_datetime(["2025-08-10", "2025-08-17", "2025-08-24", "2025-05-01"]),
        "home": ["A", "B", "A", "A"], "away": ["B", "C", "C", "C"],
        "hg": [2, 1, 0, 5], "ag": [0, 1, 0, 0],
    })
    t = aralik.puan_durumu(df, "2025-09-01")   # önceki sezonun maçı sayılmaz
    assert t.loc["A", "P"] == 4 and t.loc["A", "O"] == 2 and t.loc["A", "Sira"] == 1
    assert t.loc["C", "P"] == 2 and t.loc["B", "P"] == 1
    assert aralik.puan_durumu(df, "2025-08-17").loc["A", "O"] == 1   # geleceğe bakmaz


def test_form_gelecegi_gormez(fake):
    played, _, _ = fake
    cut = played["date"].iloc[200]
    a = aralik.form(played, "T0", cut)
    b = aralik.form(played[played["date"] < cut], "T0", cut)
    assert a == b and a["n"] == config.ARALIK_FORM_N


def test_rapor(fake):
    _, fixtures, today = fake
    text = aralik.build(today, 1.40, 1.60)
    assert "Oran Aralığı Taraması 1.40 – 1.60" in text
    assert "Sakatlık" in text
    # tablodaki her oran gerçekten aralıkta
    oranlar = [float(l.split("|")[5]) for l in text.splitlines()
               if l.startswith("| ") and l.count("|") > 10 and not l.startswith("| Tarih")]
    assert oranlar and all(1.40 < o < 1.60 for o in oranlar)


def test_backtest_calisir(fake):
    out = aralik.backtest(1.40, 1.60, last_n=120)
    assert "Aralıktaki tüm seçimler" in out
    assert "en az 3 sinyal" in out


def test_benzer_oran_gelecegi_gormez(fake):
    played, _, _ = fake
    pool = played.assign(lig="Süper Lig")
    row = played.iloc[300]
    n, _ = aralik.benzer_oran(pool, row, "1", before=row.date)
    sim = benzer.similar(pool, row.o_1, row.o_x, row.o_2, before=row.date)
    assert n == len(sim) and (sim["date"] < row.date).all()


def test_sinyaller_python_bool():
    import numpy as np
    tablo = pd.DataFrame({"O": [5, 5], "Sira": [1, 2], "PO": [np.float64(2.5), np.float64(1.0)],
                          "AG": [10, 5], "YG": [3, 6]}, index=["A", "B"])
    f = {"n": 6, "po": np.float64(2.0), "ust": np.float64(0.7), "seri": ""}
    s = aralik.signals("1", 0.7, 0.65, 40, 0.7, tablo, "A", "B", f, {**f, "po": np.float64(1.0)}, f, f)
    assert all(v is True or v is False for v in s.values())
    assert aralik.puanla(s) == (4, 4)
