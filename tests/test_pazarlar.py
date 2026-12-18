"""Bütün pazarlar testleri (sahte veriyle, internetsiz)."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from iddia import config, data, pazarlar  # noqa: E402
from test_aralik import _with_odds  # noqa: E402
from test_model import synthetic  # noqa: E402

K = pazarlar.KEYS.index


def _sonuc(iy, ms):
    return pazarlar.sonuclar([iy[0]], [iy[1]], [ms[0]], [ms[1]])[0]


def test_pazar_sonuclari():
    s = _sonuc((1, 0), (2, 2))           # Mannheim – Schweinfurt örneği
    assert s[K("iyms_1X")] == 1 and s[K("iyms_11")] == 0
    assert s[K("ms_x")] == 1 and s[K("iy_1")] == 1
    assert s[K("au35_ust")] == 1 and s[K("au45_alt")] == 1
    assert s[K("iyau05_ust")] == 1 and s[K("iyau15_alt")] == 1
    assert s[K("ev15_ust")] == 1 and s[K("kg_var")] == 1 and s[K("cift")] == 1
    assert s[K("h-1_2")] == 1 and s[K("h+1_1")] == 1
    assert s[K("2y_2")] == 1 and s[K("ikinciyari_fazla")] == 1
    s = _sonuc((0, 0), (0, 0))
    assert s[K("au05_alt")] == 1 and s[K("tg_01")] == 1 and s[K("kg_yok")] == 1 and s[K("h-1_2")] == 1


def test_iy_bilinmiyorsa_iy_pazari_bos():
    s = pazarlar.sonuclar([np.nan], [np.nan], [2], [1])[0]
    assert np.isnan(s[K("iy_1")]) and np.isnan(s[K("iyms_11")])
    assert s[K("ms_1")] == 1 and s[K("au25_ust")] == 1


def test_model_olasiliklari_tutarli():
    p = pazarlar.model_olasilik(1.7, 1.1, 0.45)
    toplam = lambda pre: sum(p[K(k)] for k in pazarlar.KEYS if k.startswith(pre))  # noqa: E731
    assert abs(p[K("ms_1")] + p[K("ms_x")] + p[K("ms_2")] - 1) < 1e-6
    assert abs(toplam("iyms_") - 1) < 1e-6 and abs(toplam("tg_") - 1) < 1e-6
    assert abs(p[K("au25_ust")] + p[K("au25_alt")] - 1) < 1e-9
    assert p[K("au05_ust")] > p[K("au15_ust")] > p[K("au25_ust")] > p[K("au35_ust")]
    assert p[K("ms_1")] > p[K("ms_2")]


@pytest.fixture
def fake(monkeypatch):
    df = _with_odds(synthetic(n_rounds=6))
    rng = np.random.default_rng(5)
    df["iyh"] = rng.binomial(df["hg"], 0.45)
    df["iya"] = rng.binomial(df["ag"], 0.45)
    df["ah"] = np.nan
    played, fixtures = df.iloc[:-30], df.iloc[-30:].copy()
    names = {"T0": "Galatasaray", "T1": "Fenerbahce"}
    for d in (played, fixtures):
        d["home"] = d["home"].replace(names)
        d["away"] = d["away"].replace(names)
    monkeypatch.setattr(config, "LEAGUES", {"T1": "Süper Lig"})
    monkeypatch.setattr(config, "REPORT_DAYS", 30)
    monkeypatch.setattr(data, "load_results", lambda div: played.copy())
    monkeypatch.setattr(data, "load_fixtures", lambda: fixtures.copy())
    return played, fixtures, fixtures["date"].min().normalize()


def test_tercih_raporu(fake):
    text = pazarlar.tercih_raporu("Galatasaray", "Fenerbahçe", oran=[1.6, 4.0, 5.0], ust=1.8)
    for s in ("ANA TERCİH", "ALTERNATİF", "CANLI", "İY/MS", "## Bütün pazarlar", "Handikap (-1) 1", "İY 1.5 Üst"):
        assert s in text


def test_tarama_aralikta(fake):
    _, _, today = fake
    sec = pazarlar.tara(today, 1.40, 1.60)
    assert sec and all(1.40 < c["oran"] < 1.60 for c in sec)
    assert any(c["tahmini"] for c in sec)
    assert "Bütün Pazarlar Taraması" in pazarlar.tarama_raporu(today, 1.40, 1.60)


def test_havuz_gelecegi_gormez(fake):
    played, _, _ = fake
    h = pazarlar.Havuz(played.assign(lig="Süper Lig"))
    cut = played["date"].iloc[300]
    _, m = h.sec(1.8, 3.6, 4.2, before=cut)
    assert (h.df.loc[m, "date"] < cut).all()


def test_gecmis_test(fake):
    out = pazarlar.test(1.40, 1.60, last_n=120)
    assert "Tahmini oranlı pazarlar" in out
