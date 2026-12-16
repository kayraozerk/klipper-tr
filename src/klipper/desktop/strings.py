"""Turkish interface copy. CLI identifiers and log lines stay verbatim."""

TITLE = "Klipper"
HOME = "Başlangıç"
REVIEW = "Adaylar"
TOOLS = "Araçlar"
RESULTS = "Çıktılar"
OPEN = "Dosya Aç"
OPEN_PROJECT = "Proje klasörünü aç"
DROP = "Kaydı buraya sürükleyin"
INTRO = "Uzun bir kayıttan en fazla üç altyazılı dikey klip oluşturun."
RECENT = "Son projeler"
RECENT_NONE = "Henüz proje yok. Bir kayıt veya proje klasörü açın."
RECENT_ROW = "{}    ·    {} aday   /   {} çıktı"
USE = "Kaydı kullanma iznim var"
DEMO = "Demo ve README için ayrıca izin verildi"
AUTO = "Otomatik klip çıkar"
STEP = "Projeyi aç / adım adım"
SECTION = "Bölüm seçimi (isteğe bağlı)   10:00-25:00"
SECTION_NOTE = "Bölüm seçimi adım adım akışta geçerlidir."
CHECKING = "Ortam denetleniyor…"
STATUS = "Model  {} {}     ·     Çevrimdışı {}     ·     FFmpeg / libass {}     ·     Yazı tipi {}"
CHECK_FAILED = "Ortam denetlenemedi. Araçlar → doctor ile ayrıntıları görün."
START = "Çalıştır"
CANCEL = "İptal"
RETRY = "Yeniden başlat"
STOPPED = "İş iptal edildi."
READY = "Hazır"
DONE = "Tamamlandı"
FAIL = "İş başarısız oldu"
RUNNING = "{} çalışıyor…"
MISSING = "Bu alanı doldurun: {}"
INVALID = "Değeri kontrol edin: {}"
REQUIRED = "* Zorunlu alan"
HELP = "Komut yardımı"
GENERAL_HELP = "Genel yardım"
VERSION = "Sürüm"
DEFAULT = "Varsayılan"
DEFAULT_HINT = "Varsayılan: {}"
BROWSE = "Seç…"
FILE = "Dosya seçin"
FOLDER = "Klasör seçin"
SAVE = "Çıktı dosyasını seçin"
COMMANDS = {
    "doctor": "Ortamı denetle",
    "auto": AUTO,
    "init": "Proje oluştur",
    "transcribe": "Döküm oluştur",
    "suggest": "Adayları bul",
    "review": "Adayı incele",
    "proof": "Prova oluştur",
    "approve": "Provayı onayla",
    "export": "Dışa aktar",
    "measure": "Ölçüm kaydet",
    "cut": "Dikey kesit oluştur",
    "bench": "Performansı ölç",
    "gui": "Ana ekranı aç",
}
FIELDS = {
    "source": "Kaynak video",
    "project": "Proje klasörü",
    "candidate": "Aday kimliği veya sıra numarası",
    "start": "Başlangıç (sn)",
    "end": "Bitiş (sn)",
    "audio_track": "Ses izi (0 ilk iz)",
    "output": "Çıktı dosyası",
    "force": "Eski dökümü arşivle ve bağlı düzenlemeleri sıfırla",
    "json_progress": "İlerlemeyi JSON satırlarıyla bildir",
    "quick": "Hızlı prova (540 × 960)",
    "revision": "Onaylanacak güncel revizyon",
    "output_dir": "Çıktı klasörü",
    "out": "Çıktı klasörü",
    "section": "Bölüm (ör. 10:00-25:00)",
    "use_permission": USE,
    "demo_permission": DEMO,
    "include_question": "Soruyu dahil et",
    "context": "İki taraftaki bağlam (sn)",
    "at": "Kaynakta konum (sn)",
    "used": "Klip kullanıldı mı?",
    "edits": "Düzeltme sayısı",
    "active_min": "Aktif çalışma (dk)",
    "total_min": "Bekleme dahil toplam (dk)",
    "method": "Yöntem",
    "fresh": "Önceki projeyi sürdürmeden yeni proje aç",
    "maximum": "En fazla klip sayısı",
    "model": "Yerel model",
    "allow_language_mismatch": "Dil uyuşmazlığına rağmen devam et",
    "select_only": "Bağlam videosu üretmeden seçimi kaydet",
    "style": "Altyazı şablonu",
}
CHOICES = {
    "yes": "Evet",
    "no": "Hayır",
    "manual": "Elle",
    "klipper": "Klipper",
    "reels": "Reels",
    "sade": "Sade",
}
PREVIEW = "Önizleme   /   9:16"
INSPECT = "İnceleme"
BEFORE = "‹ 10 sn öncesi"
AFTER = "10 sn sonrası ›"
NO_CONTEXT = "Bu yönde başka görüntü yok."
PLAY = "Oynat / Duraklat"
BACK = "−5 sn"
FORWARD = "+5 sn"
NO_MEDIA = "Qt Multimedia yüklenemedi. Oynatma kullanılamıyor."
PLAY_ERROR = "Video oynatılamadı"
CANDIDATE = "{}    {} – {}    ·    {:g} sn\n{}"
POINTS = "Puan  {:g}"
WARNINGS = {
    "soru_eksik": "Soru eksik",
    "olumsuzluk": "Olumsuzluk",
    "kisi_kurum_adi": "Kişi veya kurum adı",
    "tavsiye": "Tavsiye",
}
NO_FLAGS = "Eşleşen uyarı yok."
NONE = "Uygun aday bulunamadı."
NEXT_TRANSCRIBE = "Önce kaydı yazıya dökün."
NEXT_SUGGEST = "Döküm hazır. Adayları bulmak için taramayı başlatın."
REJECT = "Reddet"
REJECTED = "Reddedildi"
RESTORE = "Geri al"
PROOF = "Prova"
APPROVE = "Onayla"
EXPORT = "Dışa aktar"
APPROVAL = "Onay gerekli"
APPROVED = "Onaylandı"
FORMAT = "1080 × 1920   ·   H.264   ·   AAC   ·   −14 LUFS\nMP4 + SRT + JSON"
MEASURE = "Ölçüm"
SAVE_MEASURE = "Ölçümü kaydet"
CLOSE = "Kapat"
SHOW = "Klasörde göster"
WATCH = "Paylaşmadan önce her klibi izleyin ve altyazıları kontrol edin."
OPEN_ERROR = "Proje açılamadı"
QUESTION_LIMIT = "Soru eklenince süre 30–60 sn sınırını aşıyor. Bu seçim elendi."
NO_QUESTION = "Bu adayla ilişkili soru bulunamadı."
MISSING_GUI = "Masaüstü için uv sync --group gui çalıştırın."
TRANSCRIBED = "Döküm bölümü {}/{}"
NO_MODEL = "Yerel model bulunamadı veya eksik. Model kurulumunu kontrol edin."
MINUTES_ERROR = "Toplam süre aktif süreden kısa olamaz."
