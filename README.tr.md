<p align="center"><img src="docs/assets/logo.svg" alt="Klipper" width="360"></p>

<p align="center">Uzun Türkçe kayıtları kendi Mac'inizde, çevrimdışı ve ücretsiz, altyazılı dikey kliplere dönüştürün.</p>

[English](README.md)

<p align="center">
<a href="https://github.com/kayraozerk/klipper-tr/actions/workflows/ci.yml"><img src="https://github.com/kayraozerk/klipper-tr/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
<img src="https://img.shields.io/github/v/release/kayraozerk/klipper-tr?include_prereleases&label=s%C3%BCr%C3%BCm" alt="Sürüm">
<a href="LICENSE"><img src="https://img.shields.io/badge/lisans-MIT-green" alt="MIT"></a>
<img src="https://img.shields.io/badge/Python-3.11-blue" alt="Python 3.11">
<img src="https://img.shields.io/badge/hedef-Apple%20Silicon-black" alt="Apple Silicon">
</p>

<p align="center"><img src="docs/assets/hero.gif" alt="Klipper'ın sentetik bir demo kayıttan ürettiği altyazılı dikey klip" width="270"></p>

<sub>Yukarıdaki demo gerçek bir kayıt değil; sentetik bir test videosu ve metin okuma sesiyle üretildi.</sub>

> **Durum.** v1.1.1. Klipper Türkçe bir kaydın ana argümanlarını bulur ve her
> argümandan tek klip üretir; isteğe bağlı yerel LLM ile "Derin analiz" yapar.
> Seçim kalitesi yedi kayıtlık bir değerlendirme setinde ölçüldü ve henüz hedefin
> altında; her klibi izleyin. Bkz. [sürüm notları](docs/release-notes/v1.1.1.md).

## Neden Klipper?

- **Çevrimdışı ve ücretsiz.** Model bir kez indirildikten sonra döküm, klip seçimi ve üretim bilgisayarınızda çalışır. Hesap ve yükleme yok.
- **Türkçeye özen.** Kendi tuttuğunuz özel ad sözlüğüyle Whisper large-v3-turbo, konuşma dili kontrolü, ses izi seçimi ve Türkçe cümle yapısını okuyan seçim kuralları.
- **Kadrajı siz seçersiniz.** Görüntünün tamamını sığdırın ya da logo ve konuk gibi korunan bölgelerle sabit 9:16 kırpma kullanın; altyazı alt banda göre konumlanır, ses iki geçişte normalleştirilir (-14 LUFS, hazır şablonların varsayılan hedefidir).
- **Kontrol sizde.** Her aday neden seçildiğini ve nelere bakmanız gerektiğini (olumsuzluk, tavsiye, özel ad) gösterir. Zamanı ve altyazıyı düzeltin, provayı izleyin, onaylayın, sonra dışa aktarın. Her CLI komutu masaüstünde de vardır.

## Hızlı başlangıç

macOS (Apple Silicon) ve [Homebrew](https://brew.sh) ile:

```sh
brew install ffmpeg-full uv git && export PATH="$(brew --prefix ffmpeg-full)/bin:$PATH"
git clone https://github.com/kayraozerk/klipper-tr.git && cd klipper-tr
uv sync --group gui --group asr --group deep
uv run hf download mlx-community/whisper-large-v3-turbo   # bir kez, ~1,5 GB, internet gerekir
uv run klipper doctor --download-models                   # isteğe bağlı, ~5 GB: derin analiz
uv run klipper gui                                        # masaüstü uygulaması
```

**Derin analiz** (varsayılan açık) ana argümanları bulmak için yerel Qwen3
modellerini (Apache-2.0) kullanır. Modeller yoksa Klipper bunu söyler ve hızlı,
kural tabanlı seçimle devam eder. `--fast` derin analizi atlar.

Terminali tercih ediyorsanız son komut yerine
`uv run klipper auto ~/Desktop/video.mp4` çalıştırın. Klipler
`çıktılar/<video adı>/` klasörüne `c1.mp4`, `c1.srt` ve `c1.json` olarak yazılır.

**Çevrimdışı hazırlık.** İnternet yalnızca `brew install`, `git clone`, `uv sync` ve
model indirme için gerekir. Sonrasında `uv run --offline` ile ağ kapalıyken çalışır.
`uv run klipper doctor` FFmpeg'i (libass ve loudnorm ile), Python'u, Apple Silicon'u ve boş diski denetler; `uv run klipper doctor --json-progress` modeli, yazı tipini ve çevrimdışı kipi de bildirir.
`ffmpeg-full` formülü altyazı için gereken libass'ı içerir; kalıcı olması için `bin` dizinini kabuk profilinizdeki `PATH`'e ekleyin.

Adım adım kılavuz: [docs/kullanim.md](docs/kullanim.md).

## Ekran görüntüleri

| Başlangıç | Adaylar |
| --- | --- |
| ![Başlangıç ekranı](docs/assets/screen-home.png) | ![Aday inceleme](docs/assets/screen-candidates.png) |
| **Düzelt (zaman, altyazı)** | **Kadraj (kırpma ve korunan bölge)** |
| ![Düzelt ekranı](docs/assets/screen-edit.png) | ![Kadraj sekmesi](docs/assets/screen-framing.png) |
| **Araçlar (her komut bir form)** | |
| ![Araçlar ekranı](docs/assets/screen-tools.png) | |

**Önce ve sonra:** kaynak kare (solda) ve altyazılı 9:16 klip (sağda), sentetik demodan.

![Önce ve sonra](docs/assets/before-after.png)

## Nasıl çalışır?

```mermaid
flowchart LR
    A[Video dosyası<br/>ses akışlı] --> B[Ses izi seçimi<br/>ve dil kontrolü]
    B --> C[Çevrimdışı döküm<br/>MLX üzerinde Whisper]
    C --> D[Her ana argüman için bir klip<br/>15-90 sn, en çok 180 sn, gerekçeyle]
    D --> E[Düzelt<br/>zaman, altyazı, adlar]
    E --> F[Prova<br/>tam klibi izle]
    F --> G[Onay]
    G --> H[Dışa aktar<br/>MP4 + SRT + JSON makbuz]
```

`klipper auto` bütün hattı çalıştırır ve klipleri otomatik onaylar; masaüstü
uygulaması ve komut satırı her adımı kendiniz yapmanıza da izin verir.

## Altyazı şablonları

Marka şablonları `sablonlar/` altındaki küçük YAML dosyalarıdır:

```yaml
ad: reels
font: {aile: Inter, kalinlik: 700, boyut: 68, dizin: fonts/}
renk: {metin: "#FFFFFF", kontur: "#000000", vurgu: "#FFE45E", kutu: null, dolgu: "#000000"}
altyazi: {y_konum: 0.72, max_satir: 2, buyuk_harf: true, max_kr_sn: 17, kontur_px: 7, grup_kelime: 3}
ust_bant: {metin: "{konuk_adi} · {program}", y: 0.12, goster: false}
logo: null
ses: {lufs: -14}
```

## M2 üzerinde ölçüm

Apple M2 MacBook Air, 16 GB, sentetik Türkçe kayıtlar (147 sn röportaj, 149 sn monolog):

| Ne | Sonuç |
| --- | --- |
| Yalnız döküm, large-v3-turbo | 19,5 sn, 1,9 GB tepe |
| Yalnız döküm, small | 11,8 sn, 1,0 GB tepe (sayı ve kelime hataları) |
| `klipper auto`, ilk çalıştırma (3 klip) | 67-70 sn |
| `klipper auto`, aynı kayıt ikinci kez | 2 sn |
| `klipper auto`, 149 sn monolog | 47 sn, 1,86 GB tepe |
| Sentetik TTS konuşmada çıktı ses seviyesi | -14,2 ile -14,4 LUFS |

Bu sayılar sentetik kayıtlarda elle ölçüldü (`klipper bench` ile değil); gerçek bir yayında yeniden ölçülecek.
Ayrıntı ve yöntem: [docs/benchmarks.md](docs/benchmarks.md).

## Etik ve izin

**Klipper hiçbir şey yayımlamaz.** Yalnızca bilgisayarınıza dosya yazar.
Kendi kayıtlarınızı veya düzenleme izniniz olan kayıtları kullanın; kaydı kullanma
izni ile demoda gösterme iznini ayrı tutun (uygulama ikisini ayrı sorar).
`auto` klipleri sizin yerinize onaylar; paylaşmadan önce her klibi izleyin, özel
adları, sayıları ve olumsuzlukları kontrol edin. Depodaki örnek medya sentetiktir.

## Yol haritası

| Sürüm | Kapsam | Durum |
| --- | --- | --- |
| v0.1.0 | Paket, komut satırı, proje dosyaları, medya kontrolleri, `klipper cut` | Yayımlandı |
| v0.2.0 | Çevrimdışı Türkçe döküm, prova, onay ve dışa aktarma | Yayımlandı |
| v0.3.0 | Klip önerileri, `klipper auto`, pilot ölçümler | Yayımlandı |
| v0.4.0 | Masaüstü uygulaması ve ses güvenceleri | Yayımlandı |
| v0.5.0 | Masaüstünde düzenleme (Düzelt ekranı, `klipper edit`) | Yayımlandı |
| v0.6.0 | Sabit 9:16 kırpma, korunan bölgeler, alt bant, iki geçişli ses seviyesi, kullanıcı şablonları | Yayımlandı |
| v1.0.0 | Kararlı sürüm, README vitrini, ölçümler | Yayımlandı |
| v1.1.0 | Argüman tabanlı klipler, otomatik sayı, Derin analiz, Türkçe arayüz, güvenilirlik | Yayımlandı |
| v1.1.1 | Gerçek tepe düzeyi düzeltmesi, Türkçe doctor çıktısı, aday inceleme ve masaüstü formu düzeltmeleri | Yayımlandı |

## Katkı

[CONTRIBUTING.md](CONTRIBUTING.md) dosyasını okuyun. `uv sync --locked --all-groups`
sonrasında `uv run ruff check`, `uv run ruff format --check` ve `uv run pytest`
çalıştırın. Güvenlik bildirimleri: [SECURITY.md](SECURITY.md). Davranış kuralları:
[CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md). Demo GIF'ini ve ekran görüntülerini
sentetik medyadan yeniden üretmek için [scripts/make_demo.sh](scripts/make_demo.sh)
ve [scripts/make_screenshots.py](scripts/make_screenshots.py); README komutlarını temiz
bir klonda doğrulamak için [scripts/check_readme.sh](scripts/check_readme.sh).

## Lisans

[MIT](LICENSE) · [Değişiklik geçmişi](CHANGELOG.md) · [Üçüncü taraf bildirimleri](THIRD_PARTY_NOTICES.md) · [Güvenlik](SECURITY.md)

## Teşekkür

Döküm için [OpenAI Whisper](https://github.com/openai/whisper) ve
[MLX Whisper](https://github.com/ml-explore/mlx-examples), medya için
[FFmpeg](https://ffmpeg.org), masaüstü için [Qt for Python](https://doc.qt.io/qtforpython-6/),
altyazılar için [Inter](https://rsms.me/inter/), kurulum için
[uv](https://docs.astral.sh/uv/).

## Daha fazlası

Elle akış, proje düzeni, ses izleri ve döküm ayrıntıları gibi diğer komutlar [kullanım kılavuzunda](docs/kullanim.md) ve `uv run klipper --help` çıktısında anlatılır.
