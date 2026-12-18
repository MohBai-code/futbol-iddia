# futbol-iddia — Claude Code için proje notları

Kullanıcı Türkçe konuşur; yanıtları ve rapor metinlerini Türkçe yaz. Adım adım, pratik anlat.
Bahis terimleri Türkçe: MS, KG Var/Yok, ÇŞ (çifte şans), 2.5 Alt/Üst.

## Amaç
`config.LEAGUES` içindeki ligler için maç olasılığı üretmek, piyasa oranıyla kıyaslayıp
değerli seçimleri bulmak ve haftalık Markdown raporu yazmak. Seçim tarzı temkinli:
yüksek olasılık, küçük kasa payı.

## Komutlar
- `python -m iddia indir` — veriyi güncelle (data/raw/, git'e girmez)
- `python -m iddia rapor` — reports/YYYY-AA-GG.md
- `python -m iddia backtest` — model + kural sınaması
- `python -m iddia mac <lig> <ev> <deplasman>`
- `python -m iddia benzer <ms1> <msx> <ms2>` — bu oranlarla açılmış geçmiş maçlar
- `python -m iddia analiz <ev> <deplasman> [--lig T1] [--kaydet]` — tek maç analizi (form, aralarındaki maçlar, tahmin, yorum)
- `python -m iddia benzer-rapor` — reports/benzer-YYYY-AA-GG.md
- `python -m iddia aralik [--min 1.40 --max 1.60]` — oranı aralıktaki seçimleri model, benzer oran, puan durumu ve formla tarar → reports/aralik-YYYY-AA-GG.md
- `python -m iddia aralik-test` — aralık kurallarının geçmiş sınaması
- `python -m iddia tercih <ev> <dep> [--oran 1 X 2] [--ust o]` — 98 pazar, benzer maçlar (İY/MS skorlu), ana/alternatif/canlı tercih
- `python -m iddia pazar-tara` / `pazar-test` — bütün pazarlar oran aralığı taraması ve kalibrasyon sınaması
- `python -m pytest` — testler

## Otomasyon
`.github/workflows/rapor.yml` salı ve cuma akşamı veriyi indirir, backtest + raporu
`reports/` altına yazıp commit eder. Kullanıcı raporları GitHub'dan okur; bilgisayarında
kurulum yok. `.github/workflows/sorgu.yml` elle çalışır: üç MS oranı alır, benzer
maç tablosunu çalışma özetine yazar. `.github/workflows/analiz.yml` elle çalışır: iki takım
adı alır, maç analizini özete ve `reports/analiz/` altına yazar.
`.github/workflows/aralik.yml` elle çalışır: oran aralığı alır, aralık taramasını özete ve
`reports/` altına yazar. Kullanıcının istediği aralık: 1.40'tan büyük, 1.60'tan küçük.

## Kurallar
- Ücretsiz veri ve araçlarla kal; ücretli API önerme (kullanıcı sormadıkça).
- `config.py` içindeki bir eşiği ya da modeli değiştirince önce/sonra `backtest`
  çalıştır ve farkı göster. Backtest'i iyileştirmek için eşikleri geçmişe uydurma
  (overfit); değişikliğin bir gerekçesi olsun.
- `model.fit(df, as_of=...)` yalnızca `as_of` öncesi maçları kullanır. Bu geleceğe
  bakmama kuralını bozma; `tests/test_model.py` bunu sınar.
- Kesin kazanç vaat eden ifade yazma. Raporlarda olasılık ve belirsizlik açık olsun.
- Veri: football-data.co.uk. Sütunlar `data.py` içindeki `ODDS_COLS` ile eşlenir;
  KG ve çifte şans oranı bu kaynakta yok, o yüzden "en az oran" gösteriliyor.

## Bilinen durum (16.11.2026 ilk gerçek backtest)
Değerli oran kuralları 16 ligin 15'inde zarar etti (lig başına -%0,4 ile -%27 arası),
model log kaybı her ligde piyasadan kötü. Yani "Değerli oranlar" bölümü şu haliyle
para yatırmaya uygun değil; öncelik modeli iyileştirmek.

## Bütün pazarlar (iddia/pazarlar.py)
`PAZARLAR` listesi pazar tanımlarıdır (İY + MS skorundan sonuç). Oranı veride olan pazarlar
`GERCEK_ORAN`; diğerlerinde tahmini oran = 1 / (olasılık × (1 + maçın MS kasa payı)).
iddaa bülteninden gerçek oran çekmek düşünüldü; resmi API değil, kullanıcı onayı olmadan
uç nokta denemesi yapılmadı.

## Sıradaki fikirler
- Sakatlık/ceza verisi: ücretsiz ve güncel sezonu kapsayan bir kaynak bulunursa aralik sinyallerine ekle
- `kupon` komutu: oynanan bahisleri CSV'ye kaydet, kâr/zarar ve isabet takibi
- Şut/isabetli şut verisiyle (HS, HST sütunları) gol beklentisini güçlendirme
- Raporu her pazartesi otomatik üretme (Windows Görev Zamanlayıcı)
