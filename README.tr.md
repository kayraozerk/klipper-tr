# Klipper

[English](README.md)

[![CI](https://github.com/kayraozerk/klipper-tr/actions/workflows/ci.yml/badge.svg)](https://github.com/kayraozerk/klipper-tr/actions/workflows/ci.yml)
![Sürüm](https://img.shields.io/github/v/release/kayraozerk/klipper-tr?include_prereleases&label=sürüm)
![Python](https://img.shields.io/badge/Python-3.11-blue)
![Hedef](https://img.shields.io/badge/hedef-Apple%20Silicon-black)
[![Lisans](https://img.shields.io/badge/lisans-MIT-green)](LICENSE)

Klipper, uzun Türkçe yayınları kendi bilgisayarınızda altyazılı dikey kliplere dönüştürmenizi amaçlıyor.

**v0.6.0** — Türkçe masaüstü uygulaması (`klipper gui`) ve `klipper auto` komutu, Türkçe bir kaydı altyazılı dikey kliplere dönüştürür.
Apple Silicon üzerinde çalışır; model bir kez indirildikten sonra tamamen çevrimdışıdır.
`auto` klipleri otomatik onayladığı için paylaşmadan önce her klibi izleyin.

## Hızlı başlangıç

macOS (Apple Silicon) ve [Homebrew](https://brew.sh) ile:

```sh
brew install ffmpeg uv git
git clone https://github.com/kayraozerk/klipper-tr.git && cd klipper-tr
uv sync --group asr
uv run hf download mlx-community/whisper-large-v3-turbo   # bir kez, ~1,5 GB, internet gerekir
uv run klipper auto ~/Desktop/video.mp4
```

Klipper Türkçe ses izini tercih eder ve konuşma dilini kontrol eder. İzi elle seçmek için `auto` veya `init` komutuna `--audio-track N` ekleyin. İlk iz 0’dır.

Her kaydın klipleri ve ek dosyaları, deponun içindeki `çıktılar/<video adı>/`
klasörüne `c1.mp4`, `c1.srt`, `c1.json` gibi adlarla yazılır. Klasör adında
Türkçe harfler ve boşluklar korunur, uzantı ve dosya adında kullanılamayan
karakterler çıkarılır. Proje dosyaları, döküm, önbellek ve provalar bu
klasörün içindeki gizli `.klipper/` dizininde tutulur.
Aynı kayıt ve ses iziyle mevcut proje sürdürülür. Farklı bir iz ayrı klasörde tutulur. `--fresh` ile
`<video adı> (2)/` gibi yeni bir klasör açılır. Çıktı kökünü `--out` veya
`KLIPPER_OUTPUT_DIR` ile değiştirebilirsiniz. Depo bulunamazsa varsayılan
`~/Movies/Klipper` olur.

Adım adım anlatım için [docs/kullanim.md](docs/kullanim.md) dosyasına bakın.

Masaüstü için modeli indirdikten sonra `uv sync --group gui` ve ardından `uv run klipper gui` çalıştırın.
Masaüstü hızlı akışı klipleri `çıktılar/<video adı>/` altına kaydeder.

## Neden Klipper?

Hedef, Türkçe konuşma içeren kayıtları ücretsiz ve çevrimdışı işleyebilmek.
Dökümde kullanılacak özel adları ekleyebilir, altyazıları provada gözden
geçirip dışa aktarmadan önce onaylayabilirsiniz.
Klipper paylaşım yapmaz. Kendi kayıtlarınızı veya düzenleme izniniz olan kayıtları kullanın.

## Durum ve yol haritası

| Sürüm | Kapsam | Durum |
| --- | --- | --- |
| v0.1.0 | Paket, komut satırı, proje dosyaları, medya kontrolleri, `klipper cut` | Yayımlandı |
| v0.2.0 | Çevrimdışı Türkçe döküm, prova, onay ve dışa aktarma (sığdırma kadrajı) | Yayımlandı |
| v0.3.0 | Komut satırında klip önerileri, `klipper auto`, pilot ölçümler | Yayımlandı |
| v0.4.0 | Masaüstü uygulaması + ses güvenceleri | Yayımlandı |
| v0.5.0 | Masaüstünde düzenleme (Düzelt ekranı, `klipper edit`) | Yayımlandı |
| v0.6.0 | Sabit 9:16 kırpma, korunan bölgeler, iki geçişli ses normalizasyonu, kullanıcı şablonları | Yayımlandı |
| v1.0 | Kararlı sürüm | Planlandı |

## Kaynak koddan kurulum

[uv](https://docs.astral.sh/uv/getting-started/installation/) ve Git'i kurun.
İlk kurulumda bağımlılıkları ve gerekirse Python 3.11'i indirmek için internet bağlantısı gerekir.
`doctor` komutunu çalıştırmadan önce libass destekli FFmpeg kurun. macOS’ta
`brew install ffmpeg-full` komutunu çalıştırın ve `$(brew --prefix ffmpeg-full)/bin`
dizinini `PATH` değişkenine ekleyin. Ubuntu’da `ffmpeg` paketini apt ile kurun.

```sh
git clone https://github.com/kayraozerk/klipper-tr.git
cd klipper-tr
uv sync --locked
uv run --offline klipper --version
uv run --offline klipper doctor
```

İsteğe bağlı masaüstü arayüzü bağımlılıkları için [katkı rehberine](CONTRIBUTING.md)
bakın. Konuşma tanıma aşağıda anlatılıyor.

## Döküm çıkarma

Apple Silicon'da ASR grubunu kurun ve modeli bir kez çevrimiçiyken indirin.

```sh
uv sync --group asr
uv run --no-sync hf download mlx-community/whisper-large-v3-turbo
```

`project.json` içeren bir proje dizini kullanın. İsteğe bağlı olarak yanına,
her satırda bir özel ad olan UTF-8 bir `names.txt` koyabilirsiniz. Kullanıcı
dosyası macOS'ta `~/Library/Application Support/Klipper/names.txt` yolundadır;
`KLIPPER_HOME` ile dizin değiştirilebilir.

```sh
uv run --offline --no-sync klipper transcribe /path/to/project --json-progress
```

Ctrl-C ile durdurup yeniden çalıştırırsanız biten beş dakikalık parçalar
`cache/` altından yeniden kullanılır. Adları değiştirdikten sonra
`klipper transcribe --force /path/to/project` çalıştırın.

## Prova, onay ve dışa aktarma

`edit.style_id` değerini `reels` (kelime vurgusu) veya `sade` yapın.

```sh
uv run klipper proof /path/to/project --quick
uv run klipper proof /path/to/project
# Tam MP4'ü izleyin; 3 yerine bildirilen revizyonu yazın.
uv run klipper approve /path/to/project --revision 3
uv run klipper export /path/to/project
```

Yalnızca son tam 1080×1920 prova onaylanabilir. Dışa aktarma, MP4, sıfırdan
başlayan SRT ve JSON makbuzunu video klasöründe `.klipper/` yanına yazar.
`--output-dir PATH` ile üç dosyayı doğrudan başka bir klasöre yazabilirsiniz.

## Lisans

[MIT](LICENSE) · [Değişiklik geçmişi](CHANGELOG.md) · [Güvenlik](SECURITY.md)
