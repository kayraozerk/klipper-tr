# Klipper kullanım kılavuzu

Bu kılavuz, uzun bir Türkçe konuşma kaydından altyazılı dikey klipler üretmeyi adım adım anlatır. Teknik bilgi gerekmez. Komutları Terminal uygulamasına (Launchpad, Diğer, Terminal) yapıştırıp Enter'a basmanız yeterlidir. Kılavuz Apple Silicon (M1 ve sonrası) işlemcili Mac içindir.

## 1. Gerekenler

[Homebrew](https://brew.sh) kurulu olmalı. Sonra şunu çalıştırın:

```sh
brew install ffmpeg-full uv git
export PATH="$(brew --prefix ffmpeg-full)/bin:$PATH"
```

`PATH` satırını kabuk profilinize (örn. `~/.zshrc`) de ekleyin; böylece kalıcı olur.

- `ffmpeg-full`: video ve ses işleme. Altyazı için gereken libass bunda vardır; düz `ffmpeg` formülünde yoktur.
- `uv`: Klipper'ın Python ortamını kurar.
- `git`: Klipper'ı indirir.

## 2. Kurulum

```sh
git clone https://github.com/kayraozerk/klipper-tr.git
cd klipper-tr
uv sync --group asr
```

Sonraki komutların hepsini bu `klipper-tr` klasöründe çalıştırın.

## 3. Modeli bir kez indirin

Konuşma tanıma modeli yaklaşık 1,5 GB'tır. Bu adım internet gerektirir ve yalnızca bir kez yapılır.

```sh
uv run hf download mlx-community/whisper-large-v3-turbo
```

### Derin analiz modelleri (isteğe bağlı)

Derin analiz varsayılan olarak açıktır. Videonun ana argümanlarını yerel bir dil modeliyle (Qwen3, Apache-2.0) bulur. Modelleri bir kez, internet açıkken indirin (yaklaşık 5 GB; 16 GB'tan az belleği olan Mac'lerde daha küçük model, yaklaşık 2,7 GB):

```sh
uv sync --group deep
uv run klipper doctor --download-models
```

İndirme `Ctrl+C` ile durdurulabilir; aynı komut kaldığı yerden sürer. Modeller yoksa, yüklenemezse veya bellek yetmezse Klipper "Derin analiz kullanılamadı: <neden>; hızlı seçim kullanıldı." der ve kural tabanlı hızlı seçimle devam eder. Hızlı seçimi doğrudan istemek için `--fast` kullanın. Derin analiz 20 dakikalık bir konuşmaya yaklaşık 2–5 dakika ekler; sonuç `.klipper/cache/deep/` altında saklanır, aynı dökümde `--max` veya hassasiyet değiştiğinde model yeniden çalışmaz.

## 4. Ortamı kontrol edin

```sh
uv run klipper doctor
```

Tablodaki her satır `OK` olmalıdır. Bir satır `OK` değilse "Solution" sütunundaki yönergeye bakın veya 9. bölüme geçin.

## Masaüstü uygulaması

İlk kurulumda yukarıdaki model indirme adımını tamamlayın. Ardından proje klasöründe şu iki komutu çalıştırın.

```sh
uv sync --group gui
uv run klipper gui
```

Aynı pencereyi `uv run klipper-gui` ile de açabilirsiniz. Apple Silicon Mac'te `gui` grubu konuşma tanıma bağımlılıklarını da kurar. Model dosyaları ayrıca indirilir. Pencere açıldıktan sonra bütün işlemler arayüzden yapılabilir.

### Ana Menü: tek tıkla klip hazırlama

Pencerenin üstünde **Ana Menü · Adaylar · Düzenle · Klipler** sekmeleri, sağda **⋯** menüsü ve **⚙ Ayarlar** bulunur. Proje açık değilken yalnız **Ana Menü** görünür; proje sekmeleri bir proje açılınca gelir.

1. Alt satırdaki **Sistem hazır ✓** rozeti modeli, internetsiz çalışmayı, video araçlarını (FFmpeg/libass) ve yazı tipini özetler. Sorun varsa rozet **Sistemde N sorun var ›** olur; tıklayınca ayrıntı görünür. Ayrıntılı denetim için **⋯ › Gelişmiş komutlar** altında **Sistemi kontrol et** komutunu çalıştırın.
2. Videoyu pencereye sürükleyin veya **Video seç…** (⌘O) ile seçin. **Hazırla** paneli açılır:
   - **En fazla [Otomatik | N] klip**: Varsayılan **Otomatik**. Klipper ana fikirleri bulur ve her biri için bir klip hazırlar; bir sayı girerseniz bu sayıyı aşmaz, daha az güçlü fikir bulursa daha az üretir. Terminal karşılığı `--max N` (Otomatik için bayrak verilmez).
   - **Hassasiyet** (Seçici / Dengeli / Cömert): bir bölümün ana fikir sayılması için ne kadar güçlü olması gerektiği. Terminal karşılığı `--sensitivity selective|balanced|generous`.
   - **Yalnız bu aralık (isteğe bağlı)**: tutamaçları sürükleyin veya `10:00-25:00` yazın. Aralık hem **Klipleri hazırla** hem **Adım adım ilerle** akışında geçerlidir (`--section`).
   - **Bu videoyu kullanma iznim var** ve **Tanıtım materyallerinde de kullanılabilir** izinleri ayrı ayrı işaretlenir. İzin varsayılan olarak kapalıdır; yalnız izniniz olan videoları işleyin.
   - **Kayıt yeri** kliplerin gideceği klasörü gösterir. **Değiştir…** yalnız bu video için başka bir klasör seçer, **Finder'da göster** klasörü açar.
3. **Klipleri hazırla** düğmesine basın. Panelde aşamalar (video okundu → konuşma metne dökülüyor → ana fikirler aranıyor → klipler oluşturuluyor), alt satırda aşama, sayaç ve kalan süre tahmini görünür. Günlük **Ayrıntılar ▸** altında kapalı durur; hata olunca kendiliğinden açılır. **İptal** sonrasında **Tekrar dene** aynı işi tekrar çalıştırır; tamamlanan konuşma metni parçaları yeniden kullanılır. Tahmini hazırlama süresi 10 dakikayı aşarsa Klipper önce onay ister.
4. **Klipler** ekranında her klibi seçip oynatın. Otomatik akış klipleri kendi onaylar. Paylaşmadan önce özellikle özel adları, sayıları ve olumsuz ifadeleri kontrol edin. Ekran kayıt yerini gösterir; **Finder'da göster** videoyu, SRT altyazısını ve JSON makbuzunu bulur.
5. Hiç klip çıkmazsa **Adaylar** ekranında nedenleri okuyun. Önceki bir çalışmaya **Son projeler** listesinden veya **Mevcut projeyi aç…** düğmesinden dönebilirsiniz. Klasörde `project.json` bulunmalıdır.

**Kayıt yeri önceliği:** bu video için seçilen klasör → `KLIPPER_OUTPUT_DIR` ortam değişkeni → **Ayarlar**'da kaydedilen çıktı klasörü → varsayılan (depo içindeki `çıktılar/<video adı>/`, depo yoksa `~/Movies/Klipper`). Masaüstü kayıtlı tercihi terminale `--out` olarak geçirir, böylece iki yüzey aynı klasörü kullanır.

**⚙ Ayarlar** (⌘,): çıktı klasörü, varsayılan klip sınırı (Otomatik veya bir sayı), varsayılan hassasiyet ve yeni videolarda kullanım izninin işaretli gelip gelmeyeceği. Ayarlar yalnız yeni çalıştırmaların başlangıç değerleridir; Hazırla panelinde her video için değiştirilebilir.

### Adım adım inceleme

1. Videoyu seçin, isterseniz aralığı belirleyin ve **Adım adım ilerle ›** bağlantısına basın. Proje açılır ve **Adaylar** ekranı gelir.
2. **Yazıya dök** ve **Ana fikirleri bul** düğmelerini sırayla kullanın. Her işlemin tamamlanmasını bekleyin. Sonraki çalıştırmalarda düğmeler **Yeniden yazıya dök** ve **Ana fikirleri yeniden ara** olur.
3. Listeden veya zaman çizelgesinden bir aday seçin. Her satırda süre ve **Ana fikir** yazar. Sağdaki **Neden bu aday?** bölümü adayın gücünü (●●●●○), neden seçildiğini ve dikkat edilecek ifadeleri gösterir. **‹ Önceki 10 sn** ve **Sonraki 10 sn ›** videonun sınırlarına kadar oynatır. Adaya dönmek için satırına yeniden tıklayın.
4. **Soruyu da ekle** seçimi süreyi yeniden denetler. Soru eklendiğinde 15–180 saniye sınırının dışına çıkılırsa önceki aralık korunur. **Ele** bu bilgisayardaki inceleme listesinde adayı işaretler; **Geri al** ile yeniden değerlendirebilirsiniz. Bu işaret otomatik seçimi değiştirmez.
5. Altyazı stilini seçin. **Taslak izle** hızlı önizlemeyi oynatır. **Onayla** tam kalitede hazırlar ve doğrulanan sürümü onaylar. **Dışa aktar** onaylı dosyayı altyazı ve makbuzuyla kaydeder.
6. **⋯ › Pilot ölçümü** penceresinde klibin kullanılıp kullanılmadığını, düzeltme sayısını ve aktif çalışma süresini girin. **Kaydet** proje klasöründeki `olcum.csv` dosyasına bir satır ekler.

### Düzenle: süre, altyazılar ve kadraj

**Adaylar** ekranında bir aday seçip **Düzenle** düğmesine basın. Seçim kaydedilir ve **Düzenle** sekmesi açılır. Bu ekrandaki her düğme arka planda `klipper edit` komutunu çalıştırır. Aynı düzeltmeyi terminalden de yapabilirsiniz. Her düzeltme proje revizyonunu bir artırır ve onayı düşürür. Üstte **Onay bekliyor** rozeti görünür; dışa aktarmadan önce yeniden **Onayla** gerekir. Onaylı prova, güncel render tarifine artık uymuyorsa (ör. ses normalleştirmesi değiştiyse) rozet **Değişti, yeniden onaylayın** olur ve dışa aktarma kapanır; **Onayla** ile yeni tam prova alın.

- **Süre**: Başlangıç ve bitiş için **◀ 1 kelime** / **1 kelime ▶** düğmeleri sınırı bir kelime kaydırır. Dökümde bir kelimeye tıklayınca, seçili sınır (başlangıç veya bitiş) o kelimeye oturur. **Cümle başına/sonuna hizala** işaretliyse cümlenin başına veya sonuna oturur. Alt (⌥) tuşuyla tıklamak tıklanan noktadan serbest keser. Cümle ortasındaki kesimler ⚠ ile, süre 15–180 sn sınırına göre ✓/✗ ile gösterilir (tercihen 90 sn'ye kadar).
- **Altyazılar**: Tabloda her altyazının zamanı, metni ve durumu yer alır: ✗ satıra sığmıyor işareti güvenli alana sığmayan satırı, ⚠ hızlı işareti okuma hızı aşımını gösterir. Satırı seçin, metni düzeltip **Kaydet** ile kaydedin. Yeni satır, altyazıyı iki satıra böler. **İkiye böl** imlecin bulunduğu kelimeden ikiye ayırır. **Sonrakiyle birleştir** iki altyazıyı birleştirir. **Bul / Değiştir** bütün altyazılarda uygulanır. **Doğru yazımı hatırla** doğru yazımı sonraki dökümlerde kullanılmak üzere kullanıcı sözlüğüne (`names.txt`) ekler. Metin düzeltmeleri dökümü yeniden çalıştırmaz. Elle düzeltilen altyazılarda kelime vurgusu kapanır. **Değişiklikleri geri al (otomatik altyazı)** düzeltmeleri siler. Şablon (Reels/Sade) da bu sekmeden değiştirilebilir.
- **Kadraj**: **Görüntü** listesinden **Tamamını göster** (varsayılan, görüntünün tamamı düz renk dolguyla 9:16 çerçeveye sığar) veya **Kırp (9:16)** seçilir. Solda kaynağın bir karesi görünür. Kırpmada 9:16 dikdörtgeni fareyle sürükleyin, tekerlekle büyütüp küçültün. Logo veya konuğu korumak için **Korunan alan çiz** düğmesine basıp kare üzerinde dikdörtgen çizin; **Sonuncuyu sil** ve **Tümünü temizle** düzeltir. **Kadrajı kaydet** kırpmayı ve bölgeleri tek revizyonda kaydeder. Kırpma korunan bir bölgeyi keserse (bölge dikdörtgenin dışında kalırsa) klip otomatik olarak sığdırılır ve ⚠ uyarısı görünür. Sağdaki 9:16 önizleme sonucu, Instagram Reels güvenli alanını ve altyazı konumunu gösterir. Kaynağın alt %25'inde sabit, yüksek kontrastlı bir alt bant (lower third) algılanırsa altyazı banttan uzaklaştırılır. Kırpmada bant tuvalin altında kalır, altyazı bandın **üstüne** çıkar. Sığdırmada (fit) 16:9 görüntü altyazı çizgisinin üstünde biter ve bant görüntünün alt kenarındadır. Burada yukarı çıkmak altyazıyı konuşanın yüzüne taşırdı, bu yüzden altyazı görüntünün **altındaki** düz dolguya iner. Her iki durumda da güvenli alan içindeki en kısa yol seçilir. Kadraj değişikliği dökümü yeniden çalıştırmaz; revizyonu artırır ve onayı düşürür.

Sağdaki **Taslak oluştur** 540×960 boyutunda hızlı bir önizleme üretir. **Her değişiklikte taslağı yenile** işaretliyse bu prova her düzeltmeden sonra kendiliğinden yapılır. **Onayla** son çözünürlükte tam prova üretir ve tam olarak o revizyonu onaylar. **Dışa aktar** (⌘E) penceresinde şablonu ve çıktı klasörünü seçersiniz. Kaydedilecek dosya adı önceden gösterilir. `c1.mp4` doluysa dosyanın üzerine yazılmaz; `c1_2.mp4` önerilir. Dışa aktarılan MP4 onaylanan provanın aynısıdır. Ardından düzeltme sayısı ve aktif süre önceden doldurulmuş **Pilot ölçümü** formu açılır.

Terminal karşılıkları:

```sh
uv run klipper edit <proje> 1                          # durumu ve altyazı tablosunu göster
uv run klipper edit <proje> 1 --start-word 1           # başlangıcı bir kelime ileri al
uv run klipper edit <proje> --start 12.4 --snap word   # en yakın kelime başına oturt (sentence, free)
uv run klipper edit <proje> --replace "Atölye" "Dükkân"
uv run klipper edit <proje> --cue 2 --text "Yeni metin"
uv run klipper edit <proje> --cue 2 --split            # --split-at K, --merge, --reset-captions
uv run klipper edit <proje> --add-term "Ayşe Yılmaz"
uv run klipper edit <proje> --frame crop               # ortalanmış 9:16 kırpma
uv run klipper edit <proje> --crop 0.3,0,0.3164,1      # x,y,genişlik,yükseklik (0–1, kaynağa göre)
uv run klipper edit <proje> --protect 0.82,0.04,0.15,0.1 --protect 0.1,0.2,0.3,0.6
uv run klipper edit <proje> --clear-protect --frame fit
uv run klipper export <proje> --dry-run                # kullanılacak dosya adını göster
```

`<proje>` olarak kayıt klasörünü (`çıktılar/video`) vermeniz yeterli. İçinde `.klipper/project.json` varsa her zaman o proje kullanılır; masaüstü de aynı kuralı izler. Koordinatlar kaynağın **görüntülenen** karesine göredir: kare olmayan pikselli (SAR) kayıtlar önce kare piksele çevrilir, döndürülmüş kayıtlar döndürülmüş hâliyle ölçülür. Kırpma dikdörtgeni bu karede 9:16 olmalıdır (yüzde 2 tolerans): 1920×1080 kaynakta genişlik = yükseklik × 0,3164. Kaydedilen dikdörtgen çift piksele yuvarlanır (kenara dayalı kırpma kenarda kalır); genişlik en az 64 görüntü pikselidir, kısa karelerde karenin izin verdiği kadardır. Masaüstündeki tekerlek ve sürükleme de aynı yuvarlamayı kullanır, bu yüzden çizilen her kırpma kaydedilebilir. Korunan bölge denetimi, önizleme ve render bu tek yuvarlanmış dikdörtgeni kullanır; kırpma tuvali kenar boşluğu bırakmadan doldurur. Kayıtlı bir kırpma 9:16 değilse veya kaydın dönüşü 90°'nin katı değilse klip sığdırılır ve ⚠ uyarısı görünür. `--crop` tek başına kırpma modunu açar. `--protect` verilen bölgeleri kaydedilmiş listenin yerine koyar; birden çok bölge için tekrarlayın. `--clear-protect` bütün bölgeleri kaldırır. `klipper edit --json-progress` çıktısındaki `frame` alanı istenen ve uygulanan kadrajı, fit'e dönüşü, alt bandı ve altyazı yüksekliğini gösterir.

Sınırı daraltınca elle düzeltilmiş altyazılar silinmez. Kenardaki altyazı yeni sınıra kırpılır ve metni korunur. Tamamen dışarıda kalanlar projede saklanır; sınırı geri aldığınızda geri gelir. Aynı metni yeniden kaydetmek düzeltme sayılmaz. Masaüstündeki her komut ekrandaki adayı ve revizyonu da gönderir. Proje başka bir yerde değiştiyse komut reddedilir ve ekran yeniden yüklenir. Terminalde aynı denetim için `--candidate` ve `--expect-revision N` seçeneklerini kullanabilirsiniz.

Sözlüğe eklenen terim sonraki dökümlerin girdisine girer. Bu nedenle aynı kaydı yeniden döküme sokarken `transcribe --force` veya `auto --fresh` gerekir.

### Gelişmiş komutlar ve kısayollar

**⋯ › Gelişmiş komutlar** (⌘⇧G) her CLI komutu için bir form açar; her form terminaldeki `klipper <komut>` ile aynıdır ve bayrak adları alan etiketinin altında gri olarak görünür. Listeden komutu seçin, yıldızlı alanları doldurun ve **Çalıştır** düğmesine basın. **Terminal komutunu kopyala** aynı çağrıyı terminal komutu olarak panoya alır. **Bu komutun yardımı** özgün CLI yardımını günlükte gösterir. Örneğin **auto** formunda en fazla klip sayısını (boş: Otomatik) ve hassasiyeti seçebilirsiniz. Boş alanlar komutun kendi varsayılanlarını kullanır. Aynı video için mevcut projeye devam edilirken ilk izinler korunur. İzinler değiştiyse **yeni proje** seçeneğini (`--fresh`) kullanın.

Hata mesajları hem masaüstünde hem terminalde aynı Türkçe katalogdan gelir. Masaüstü hatanın ne olduğunu metinden değil, CLI'ın gönderdiği koddan anlar (`KLIPPER_ERROR_EVENTS=1` ortam değişkeniyle terminal de son satırda `{"error": "<kod>", ...}` JSON satırı basar).

| Kısayol | İşlem |
| --- | --- |
| ⌘O | Video seç |
| ⌘, | Ayarlar |
| ⌘⇧G | Gelişmiş komutlar |
| ⌘1 | Ana Menü |
| Boşluk | Oynat veya duraklat |
| J / K / L | 5 saniye geri git / duraklat / 5 saniye ileri git |
| 1 … 9 | İlgili adaya git |
| R | Adayı ele veya geri al |
| ⌘E | Onaylı klibi dışa aktar (Düzenle ekranında dışa aktarma penceresini açar) |
| [ / ] | Düzenle: başlangıcı bir kelime geri / ileri al |
| { / } | Düzenle: bitişi bir kelime geri / ileri al |

## 5. Klip üretin

```sh
uv run klipper auto ~/Desktop/video.mp4
```

Klipper sırasıyla projeyi hazırlar, konuşmayı yazıya döker, en iyi anları önerir ve her biri için altyazılı klip üretir. Aynı bilgisayarda, internet olmadan çalışır. Kısa bir röportaj birkaç on saniye sürer; uzun kayıtlar daha uzun sürer. Aynı kayıt ve ses izi için yeniden çalıştırdığınızda Klipper dili tekrar kontrol eder ve uyumlu dökümü önbellekten okur.

**Çıktılar nereye gider?** Varsayılan çıktı kökü deponun içindeki `çıktılar/` klasörüdür. Örneğin `Şehir Röportajı.mp4` için `çıktılar/Şehir Röportajı/` açılır. Türkçe harfler ve boşluklar korunur. Uzantı ile dosya adında kullanılamayan karakterler çıkarılır. `project.json`, döküm, önbellek ve provalar video klasörünün içindeki gizli `.klipper/` dizininde tutulur. Çıktı kökünü `--out` veya `KLIPPER_OUTPUT_DIR` ile ayarlayabilirsiniz. Depo bulunamazsa varsayılan `~/Movies/Klipper` olur.

Her klip için üç dosya oluşur. İlk klibin dosyaları `c1.mp4`, `c1.srt` ve `c1.json` adını alır. Sonraki klipler `c2`, `c3`… ile devam eder; numara klibin konuşmadaki sırasıdır.

- `.mp4`: altyazılı, 1080×1920 dikey klip. Ses iki geçişte (ölç → uygula) -14 LUFS'a, gerçek tepe -1,5 dBTP sınırıyla normalleştirilir. Hedef şablondaki `ses.lufs` değeridir; sığdırma dolgusu `renk.dolgu`, yazı tipi, renkler ve altyazı yüksekliği (`altyazi.y_konum`) de şablondan gelir.
- `.srt`: klibin altyazı dosyası. Zamanlar sıfırdan başlar; başka bir programda altyazıyı düzenlemek veya yüklemek için kullanılır.
- `.json`: makbuz. Kaynak kaydın izi, kullanılan aralık, model ve onay türü (`"approval": "auto"`) burada yazar.

**Şablonlar.** `--style` (ve masaüstündeki şablon listeleri) paketle gelen `reels` ve `sade` şablonlarını, ayrıca kullanıcı şablon klasöründeki `*.yaml` dosyalarını adlarıyla listeler. Kullanıcı klasörü macOS'ta `~/Library/Application Support/Klipper/sablonlar/`, diğer sistemlerde `~/.config/klipper/sablonlar/` klasörüdür; `KLIPPER_HOME` ayarlıysa `$KLIPPER_HOME/sablonlar/` kullanılır. Aynı ada sahip bir dosya paketteki şablonun yerine geçmez. Herhangi bir YAML dosyası yol olarak da verilebilir: `uv run klipper edit çıktılar/video --style ~/Desktop/ulke-tv.yaml`. Biçim için `sablonlar/reels.yaml` dosyasına bakın.

Aynı kaydı tekrar verdiğinizde mevcut proje ve tamamlanmış klipler kullanılır. `--fresh` önceki çalışmayı korur ve `Şehir Röportajı (2)/` gibi yeni bir klasör açar. Elle tekrar dışa aktarmada aynı ad doluysa dosya adlarına `_2`, `_3` gibi ekler gelir.

0.3.0'dan kalan bir projeyi sürdürmek için önceki çıktı kökünü seçin, örneğin `--out ~/Movies/Klipper`. Klipper, o kökün `projeler/` dizinindeki çalışma dosyalarını yeni video klasörüne kopyalar ve klipleri yeni adlarıyla dışa aktarır.

### Ses izi ve dil

Birden fazla ses izi varsa `auto` ve `init` izlerin dilini, başlığını ve seçilen izi gösterir. Klipper önce Türkçe etiketli (`tur` veya `tr`) izi, ardından özgün (`original`), varsayılan (`default`) ve son olarak ilk izi tercih eder. Ses izleri **0’dan** başlar. Örneğin ikinci izi seçmek için `uv run klipper auto video.mp4 --audio-track 1` kullanın. Elle çalışırken izi `klipper init video.mp4 --audio-track 1` ile seçin.

Klipper ilk 90 saniyeden üç kısa örnek dinler. En az %50 olasılıkla Türkçe algılanan bir örnek varsa devam eder; hiç Türkçe örnek yoksa ve başka bir dil en az %50 olasılıkla algılanırsa durur. Bu durumda geride dökümsüz bir proje klasörü kalabilir; zararsızdır, farklı bir iz seçerseniz ayrı bir `(2)` klasörü açılır. Önce seçilen izi dinleyin. Dosyada yalnız dublaj varsa Türkçe ses içeren bir kayıt kullanın. Dil yanlış algılandıysa `auto` veya `transcribe` komutuna `--allow-language-mismatch` ekleyerek yalnızca dil kontrolünü atlayabilirsiniz.

Tekrar döngüleri, bilinen kalıplar ve İngilizce görünen cümleler adaylardan çıkarılır. Cümlelerin %30’undan fazlası güvenilmezse `auto` klip yazmadan durur.

## 6. Özet tabloyu okuma

İş bitince şuna benzer bir tablo görürsünüz:

```text
Aday  Zaman                         Puan  Uyarılar     Çıktı
1     00:00:12.000–00:00:58.000      6    olumsuzluk×1  c1.mp4
```

- **Aday**: önerilen klibin sırası. En iyi öneri 1'dir.
- **Süre**: klibin kaydın neresinde olduğu (saat:dakika:saniye).
- **Puan**: önerinin kural tabanlı puanı. Yüksek olan daha iyi bir aday demektir; kesin kalite ölçüsü değildir.
  - `Konu eşleşmesi +3`, `Bölüm başlangıcı +2`, `Bölüm sonu +1`, `Selamlama veya kapanış -1`
  - **Bilgi yoğunluğu** (“20 dakika”, “ekranı kapatın”, “çünkü”) · 1/5 (%20) → +1 · 2/5 (%40) → +2 · 5/5 (%100) → +2
  - **Uyarılar** · `Tavsiye (kalkın) +0`, `Olumsuzluk (değil) +0`, `Soru eksik (Neden?) +0`, `Kişi veya kurum adı (Ayşe Hanım) +0`
- **Uyarılar**: izlerken dikkat etmeniz gereken noktalar:
  - *Olumsuzluk*: cümlede "değil", "yok", "hayır" gibi bir olumsuzluk var. Klip bağlamdan kopunca anlam tersine dönebilir.
  - *Tavsiye*: konuşmacı bir öneri veriyor ("şunu yapın"). Tavsiye olarak paylaşılması sorumluluk doğurabilir.
  - *Kişi veya kurum adı*: bir kişi ya da kurum anılıyor. Adın doğru yazıldığını ve anılan kişinin bu bağlamda paylaşılmasının uygun olduğunu kontrol edin.
  - *Soru eksik*: cevap, sorusu olmadan başlıyor. Klip bağlamsız ya da anlaşılmaz olabilir.
  - `×2` gibi bir ek, aynı uyarının iki kez bulunduğunu gösterir.
- **Çıktı**: oluşan MP4'ün adı. "Dışa aktarılamadı" yazıyorsa o aday için bir hata oluşmuştur; ekranda hata mesajı görünür.

**Klibi neden paylaşmadan izlemelisiniz?** `klipper auto` klipleri sizin yerinize otomatik onaylar. Konuşma tanıma özel isimleri ve sayıları yanlış yazabilir, kural tabanlı aday seçimi gerçek yayınlarda henüz ölçülmedi. Her klibi baştan sona izleyin, altyazıyı kontrol edin, ancak ondan sonra paylaşın.

## 7. Sık kullanılan seçenekler

| Seçenek | Ne yapar |
| --- | --- |
| `--max 5` | Klip sayısına üst sınır koyar (1–999 arası tam sayı). Verilmezse **Otomatik**: eşiği geçen her ana argüman için bir klip. Klipper daha az argüman bulursa daha az, hiç bulamazsa 0 klip üretir ve nedenini yazar. `auto`, `suggest` ve `bench` aynı kuralı kullanır. |
| `--sensitivity balanced` | Bir bölümün argüman sayılması için gereken güven: `selective` (Seçici, daha az ve daha emin), `balanced` (Dengeli, varsayılan), `generous` (Cömert, daha çok aday). |
| `--yes` | Tahmini render süresi 10 dakikayı aşınca sorulan onayı önceden verir. Terminalde Klipper sorar; betiklerde ve masaüstünde bu bayrak gerekir. |
| `--out ~/Desktop/klipler` | Video klasörlerini bu kökün altında açar. |
| `--fresh` | Aynı kayıt için numaralı bir klasörde yeni proje başlatır. |
| `--model mlx-community/whisper-small-mlx` | Başka bir Hugging Face modeli kullanır (varsayılan: `mlx-community/whisper-large-v3-turbo`). Küçük (small) modeller hızlıdır ama sayılarda ve adlarda daha çok hata yapar. Modeli önce 3. bölümdeki gibi indirmeniz gerekir. |
| `--use-permission` | Kaydın sahibinin bu klibin kullanımına izin verdiğini işaretler. v1.1'den beri varsayılan **hayır** (masaüstüyle aynı); eski betiklerinize bu bayrağı ekleyin. |
| `--demo-permission` | Klibin tanıtımlarda kullanılmasına izin verildiğini işaretler (varsayılan: hayır). |

Örnek: `uv run klipper auto ~/Desktop/video.mp4 --max 5 --use-permission --out ~/Desktop/klipler`

Klip süresi tercihen 15–90 saniyedir. Bir argümanın kurulumu ve sonucu 90 saniyeye sığmıyorsa klip 180 saniyeye kadar uzayabilir; adayın gerekçesinde "Uzun (…): …" satırı nedenini gösterir. 180 saniyeden uzun klip üretilmez. Adayların başlığı, anahtar cümlesi ve güveni `.klipper/cache/selection.json` dosyasında tutulur; `project.json` biçimi v1.0 ile aynı kalır. Devam eden bir `auto`, aday kimliği ve güncel render tarifi eşleşen klibi yeniden yazmaz; sıra veya üst sınır değişse de çift dosya oluşmaz. Üst sınır otomatik seçime uygulanır. Elle düzelttiğiniz adaylar listede kalır ve `review <kimlik>` ile açılabilir.

## 8. Elle akış

Adım adım ve kendiniz onaylayarak ilerlemek isterseniz:

```sh
# 1. Proje oluştur (çıktılar/video/.klipper klasörü açılır; komutlara
#    kayıt klasörünü (çıktılar/video) vermek yeterlidir)
uv run klipper init ~/Desktop/video.mp4 --use-permission
# Kaydın yalnızca bir bölümü için: --section 10:00-25:00

# 2. Konuşmayı yazıya dök
uv run klipper transcribe çıktılar/video

# 3. Adayları listele
uv run klipper suggest çıktılar/video

# 4. Bir adayı önizle (aday kimliği veya satır numarası)
uv run klipper review çıktılar/video 1

# 5. Prova üret: önce hızlı, sonra tam
uv run klipper proof çıktılar/video --quick
uv run klipper proof çıktılar/video

# 6. Tam provayı izleyin, sonra onaylayın (3 yerine proof'un bildirdiği revizyonu yazın)
uv run klipper approve çıktılar/video --revision 3

# 7. Dışa aktar (varsayılan çıktılar/video, isteğe bağlı -o KLASÖR)
uv run klipper export çıktılar/video
```

`review` için `--include-question` (klibi görüşmecinin sorusundan başlatır), `--context SANİYE` (iki yandaki bağlam) ve `--at KONUM` (önizleme konumunu kaydeder) seçenekleri vardır. Yalnızca en son tam prova onaylanabilir.

Pilot ölçümü kaydetmek için (`olcum.csv` dosyasına satır ekler):

```sh
uv run klipper measure çıktılar/video --used yes --edits 2 --active-min 6
```

## 9. Sorun giderme

- **`doctor` bir satırda hata veriyor.** "Solution" sütunundaki yönergeyi uygulayın. Altyazı (`libass/subtitles`) satırı hata verirse `brew install ffmpeg-full` kurun ve `$(brew --prefix ffmpeg-full)/bin` dizinini `PATH`'e ekleyin. Disk doluysa yer açın.
- **"Missing or incomplete local model ..." mesajı.** Model indirilmemiş ya da yarım kalmış. İnternete bağlıyken 3. bölümdeki `hf download` komutunu yeniden çalıştırın.
- **"Ses izi yok" / "ses tamamen sessiz".** Seçtiğiniz videoda duyulan bir konuşma yok. Sesli bir video seçin.
- **"Uygun aday bulunamadı."** Klipper, kuralları sağlayan bir bölüm bulamadı; ekranda nedenleri listelenir. Daha uzun, konuşma ağırlıklı bir kayıt deneyin.
- **Yarıda kesildi (Ctrl-C, uyku, elektrik).** Aynı komutu tekrar çalıştırın; biten bölümler ve klipler yeniden yapılmaz, kaldığı yerden sürer.
- **"Bu kayıt için başka ayarlarla döküm var."** Model veya döküm ayarları değişmiş olabilir. Önceki projeyi koruyarak yeni döküm almak için `auto` komutuna `--fresh` ekleyin.
- **İzin veya disk dolu hataları.** Çıktı klasörünüze yazma izniniz ve yeterli boş alanınız olduğundan emin olun.

## 10. Gizlilik

Her şey bilgisayarınızda çalışır. Model indirildikten sonra internet gerekmez; kaydınız ve klipleriniz hiçbir yere gönderilmez. Klipper bir yere paylaşım yapmaz. Yalnızca kendinizin olan veya düzenleme izniniz bulunan içerikleri kullanın.
