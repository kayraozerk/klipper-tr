"""Coded, user-facing errors with one Turkish catalogue for the CLI and desktop.

Every error a user can see carries a stable ``code``. The CLI prints the
catalogue text for that code, and the desktop decides what to do from the
code, never from the wording. Technical detail (paths, FFmpeg output) stays
in ``detail`` for logs.
"""

import errno
import json
from dataclasses import dataclass, field
from string import Formatter

DOCTOR_TEXT = {
    "check": "Kontrol",
    "status": "Durum",
    "detail": "Ayrıntı",
    "solution": "Çözüm",
    "ok": "TAMAM",
    "warning": "UYARI",
    "error": "HATA",
    "disk": "Boş disk alanı",
    "deep": "Derin analiz",
    "subtitles": "Altyazı (libass)",
}

# Placeholders are named so a translation may reorder them safely.
CATALOG: dict[str, str] = {
    # Proof, approval and export
    "proof_missing": "Önce tam kalite sürümü oluşturun.",
    "proof_outdated": (
        "Tam kalite sürümü güncel düzenlemeye ait değil. Klibi yeniden onaylayın."
    ),
    "recipe_changed": "Klip ayarları değişti; klibi yeniden onaylayın.",
    "proof_corrupt": "Klip dosyası doğrulanamadı (bozulmuş olabilir). Yeniden onaylayın.",
    "approve_revision": "Yalnız en son düzenleme onaylanabilir.",
    "approval_required": "Dışa aktarmadan önce klibi onaylayın.",
    "render_conflict": "Klip hazırlanırken proje değişti. Tekrar deneyin.",
    "proof_conflict": "Klip hazırlanmadan önce proje değişti. Tekrar deneyin.",
    "edit_required": "Önce bir aday seçin.",
    "transcript_required": "Önce konuşmayı yazıya dökün.",
    "audio_required": "Projede ses kanalı seçilmemiş. Videoyu yeniden ekleyin.",
    "source_changed": (
        "Video dosyası proje oluşturulduktan sonra değişmiş. "
        "Bu video için yeni proje başlatın."
    ),
    "source_changed_late": (
        "Kaynak video ilk kontrolden sonra değişti. Eski çıktılar kullanılmadı. "
        "Değişikliği geri alın veya --fresh ile yeni proje başlatın."
    ),
    "output_changed": (
        "Önceki çıktı planlamadan sonra değişti. Klipler onaysız hazırlanmadı; "
        "komutu yeniden çalıştırın."
    ),
    "no_captions": "Seçilen aralıkta konuşma yok.",
    "end_beyond_source": "Bitiş zamanı videonun süresini aşıyor ({seconds} sn).",
    # Candidates and review
    "candidate_changed": "Aday değişti. Ana fikirleri yeniden arayın.",
    "candidate_required": "Önce bir aday seçin.",
    "candidate_unknown": "“{reference}” adlı aday bulunamadı.",
    "project_stale": "Proje başka yerde değişti, yeniden yükleyin.",
    "question_transcript": "Soruyu eklemek için önce konuşmayı yazıya dökün.",
    "question_missing": "Bu bölümden önce sorulan bir soru bulunamadı.",
    "question_limit": (
        "Soru eklenince klip {low}–{high} sn sınırının dışına çıkıyor. "
        "Soruyu eklemeden devam edin ya da Düzenle'den kısaltın."
    ),
    "question_unreliable": (
        "Soru eklenince klip güvenilmez yazıya dökülmüş bir bölüm içeriyor."
    ),
    "position_outside": "Konum önizleme aralığının içinde olmalı.",
    "clip_too_long": "Klip süresi en fazla {seconds} saniye olabilir.",
    "max_invalid": (
        "Klip sınırı 1–{high} arasında bir tam sayı olmalı; "
        "sınırsız için Otomatik bırakın."
    ),
    "sensitivity_unknown": "Bilinmeyen hassasiyet: {value}.",
    # Transcription
    "transcript_missing": "Konuşma metni yok. Önce konuşmayı yazıya dökün.",
    "transcript_failed": "Konuşma metni oluşturulamadı.",
    "transcript_unreliable": (
        "Konuşma metni güvenilmez ({count}/{total} cümle). Klip oluşturulmadı. "
        "Ses kanalının Türkçe olduğunu kontrol edin ve doğru kanalı seçin."
    ),
    "transcript_old": (
        "Bu proje eski bir sürümle hazırlanmış. Yeni proje olarak başlatın (--fresh)."
    ),
    "recognition_changed": (
        "Tanıma ayarları değişti. Güncellemek için konuşmayı yeniden yazıya dökün "
        "(--force)."
    ),
    "transcription_busy": (
        "Bu projede yazıya dökme işlemi zaten çalışıyor. O işlem bitince tekrar "
        "deneyin; tamamlanan bölümler yeniden kullanılır."
    ),
    "transcription_conflict": "Metne dökülürken proje değişti. Tekrar deneyin.",
    "language_mismatch": "Bu ses kanalı Türkçe görünmüyor.",
    "audio_extract": "Ses videodan ayrılamadı.",
    "model_missing": (
        "Konuşma tanıma modeli ({model}) eksik veya yarım. İnternete bağlıyken "
        "`hf download {model}` ile kurun, sonra internetsiz tekrar deneyin."
    ),
    "model_corrupt": "Konuşma tanıma modelinin dosyaları bulunamadı. Modeli yeniden kurun.",
    "asr_missing": (
        "Konuşma tanıma motoru (MLX Whisper) kurulu değil. Apple Silicon'da "
        "`uv sync --group asr` çalıştırın."
    ),
    # Project store and concurrency
    "project_busy": (
        "Başka bir Klipper işi bu projeyi kullanıyor{where}. "
        "O iş bitince aynı komutu tekrar çalıştırın."
    ),
    "project_locked": (
        "Proje klasörü kilitli, başka bir Klipper işi yazıyor: {path}. "
        "O iş bitince aynı komutu tekrar çalıştırın."
    ),
    "project_unfinished": "Proje kaydı tamamlanamadı: {path}. Aynı komutu tekrar çalıştırın.",
    "project_conflict": "Proje başka bir işlem tarafından değiştirildi. Tekrar deneyin.",
    "archive_conflict": "Proje arşivinde çakışma var: {path}",
    "transcript_link": "Proje ile konuşma metni birbirini tutmuyor. Yeni proje başlatın.",
    "schema_unsupported": (
        "Bu proje Klipper'ın tanımadığı bir sürümle kaydedilmiş. Klipper'ı güncelleyin."
    ),
    "already_running": "Klipper zaten açık; mevcut pencere öne getirildi.",
    # Media and files
    "file_missing": "Dosya veya klasör bulunamadı: {path}",
    "permission_denied": "Erişim izni yok: {path}. Klasör iznini kontrol edin.",
    "disk_full": "Diskte yeterli boş alan yok. Yer açıp tekrar deneyin.",
    "file_failed": "Dosya işlemi başarısız oldu: {reason}",
    "invalid_video": (
        "Bu dosya video olarak okunamadı. MP4, MOV veya MKV gibi bir video seçin."
    ),
    "no_audio": "Bu videoda ses yok. Sesli bir video seçin.",
    "silent_audio": "Bu videonun sesi tamamen sessiz. Sesli bir video seçin.",
    "invalid_track": "Geçersiz ses kanalı: {track}.",
    "ffmpeg_missing": (
        "Video araçları (FFmpeg) bulunamadı veya çalışmıyor. FFmpeg'i kurun ya da "
        "güncelleyin; ffmpeg ve ffprobe PATH üzerinde olmalı."
    ),
    "media_failed": "Video işlenemedi. Ayrıntılar kayıtta.",
    "save_failed": "Klip kaydedilemedi: {path}",
    # Doctor details and remedies
    "doctor_tool_unavailable": "{tool} bulunamadı veya çalışmıyor.",
    "doctor_ffmpeg_install": "FFmpeg'i kurun veya güncelleyin; ffmpeg ve ffprobe PATH üzerinde olmalı.",
    "doctor_ffmpeg_check": "Çalışan bir FFmpeg sürümü kurup sistem kontrolünü yineleyin.",
    "doctor_feature_unchecked": "FFmpeg özelliği denetlenemedi.",
    "doctor_feature_available": "Kullanılabilir",
    "doctor_feature_missing": "Gerekli FFmpeg özelliği eksik.",
    "doctor_feature_install": (
        "{name} desteği olan bir FFmpeg sürümü kurun. macOS'te brew install ffmpeg-full "
        "komutunu çalıştırıp $(brew --prefix ffmpeg-full)/bin yolunu PATH'e ekleyin."
    ),
    "doctor_disk_unavailable": "Boş disk alanı ölçülemedi ({path}).",
    "doctor_disk_retry": "Sistem kontrolünü erişilebilir bir klasörden çalıştırın.",
    "doctor_disk_free": "{amount} GiB boş",
    "doctor_disk_cleanup": "En az 1 GiB yer açıp yeniden deneyin.",
    "doctor_python_required": "Klipper'ı Python 3.11 ile çalıştırın.",
    "doctor_arm64_required": "MLX ile yazıya dökmek için Apple Silicon Mac'te arm64 Python kullanın.",
    "doctor_model_missing": "İndirilmemiş (~{size} GB, {license})",
    "doctor_model_install": (
        "İnternete bağlıyken klipper doctor --download-models komutunu çalıştırın. "
        "O zamana kadar hızlı seçim kullanılır."
    ),
    "doctor_deep_models_missing": "modeller indirilmemiş (klipper doctor --download-models)",
    "doctor_deep_unavailable": "Kullanılamıyor: {reason}",
    "doctor_deep_fallback": "Bunun yerine hızlı seçim kullanılır.",
    "doctor_deep_ready": "Hazır (çevrimdışı)",
    # Deep analysis (local language models); reasons fill deep_fallback
    "deep_fallback": "Derin analiz kullanılamadı: {reason}; hızlı seçim kullanıldı.",
    "deep_disabled": "{variable} ile kapatıldı",
    "deep_platform": "bu bilgisayarda MLX çalışmıyor (Apple Silicon Mac gerekir)",
    "deep_package": "derin analiz paketi kurulu değil (`uv sync --group deep`)",
    "deep_memory": "bellek yetersiz ({gb} GB; en az 8 GB gerekir)",
    "deep_memory_run": "dil modeli çalışırken bellek yetmedi",
    "deep_model_missing": "{model} indirilmemiş (`klipper doctor --download-models`)",
    "deep_model_load": "{model} yüklenemedi",
    "deep_output_invalid": "dil modelinin çıktısı okunamadı ({problem})",
    "deep_permission": "model dosyalarına erişim izni yok ({path})",
    "deep_failed": "derin analiz beklenmedik biçimde durdu ({problem})",
    "deep_download_unavailable": "Modeller indirilemez: {reason}.",
    "deep_download_failed": "Model indirilemedi: {problem}",
    "deep_download_revision": "{model}: beklenmeyen sürüm indirildi",
    "deep_download_cancelled": (
        "İndirme durduruldu. Aynı komut kaldığı yerden sürdürür."
    ),
    "deep_download_ready": "Derin analiz modelleri hazır.",
    # Command input
    "minutes_invalid": "Toplam süre aktif süreden kısa olamaz.",
    "replace_pair_invalid": "Aranacak metni ve yerine geçecek metni birlikte girin.",
    "render_budget": (
        "{clips} klip için tahmini hazırlama süresi yaklaşık {minutes} dk; "
        "{limit} dk sınırını aşıyor."
    ),
    "interrupted": "İşlem kesildi. Aynı komutu tekrar çalıştırırsanız kaldığı yerden sürer.",
    "invalid_input": "{detail}",
    "unknown": "Beklenmeyen bir hata oluştu: {detail}",
}

# Codes whose own exception text is already Turkish and more specific than
# the catalogue line (it names tracks, words or limits). The catalogue line
# is the fallback when the text is empty.
_OWN_TEXT = {"language_mismatch", "invalid_input"}


class _Blank(dict):
    def __missing__(self, key: str) -> str:
        return ""


def message(code: str, **params: object) -> str:
    """Format the catalogue text for ``code``; unknown codes fall back safely."""
    template = CATALOG.get(code, CATALOG["unknown"])
    return template.format_map(_Blank({k: _text(v) for k, v in params.items()}))


def fields(code: str) -> set[str]:
    """Named placeholders a catalogue entry expects."""
    return {name for _, name, _, _ in Formatter().parse(CATALOG[code]) if name}


def _text(value: object) -> str:
    return "" if value is None else str(value)


class KlipperError(ValueError):
    """A user-facing error with a catalogue code and formatting parameters.

    It is a ``ValueError`` so existing callers keep catching it.
    """

    def __init__(self, code: str, detail: str = "", **params: object) -> None:
        self.code = code
        self.params = params
        self.detail = detail
        super().__init__(message(code, **params))


@dataclass(frozen=True)
class Described:
    """The code, Turkish text and technical detail of one failure."""

    code: str
    message: str
    params: dict[str, object] = field(default_factory=dict)
    detail: str = ""

    def event(self) -> str:
        """One JSON line for the desktop, which resolves ``code`` itself."""
        return json.dumps(
            {
                "error": self.code,
                "message": self.message,
                "params": {k: _text(v) for k, v in self.params.items()},
                "detail": self.detail,
            },
            ensure_ascii=False,
        )


def describe(exc: BaseException) -> Described:
    """Classify any exception into a catalogue code and Turkish message."""
    code = getattr(exc, "code", None)
    params = dict(getattr(exc, "params", {}) or {})
    detail = str(getattr(exc, "detail", "") or "")
    if not isinstance(code, str) or code not in CATALOG:
        code, params = _classify(exc, params)
    if code in _OWN_TEXT and str(exc):
        text = str(exc)
    elif code == "unknown":
        text = message(code, detail=str(exc) or type(exc).__name__)
        params = {"detail": text}
    else:
        text = message(code, **params)
    if not detail and text != str(exc):
        detail = str(exc)
    return Described(code, text, params, detail)


def _classify(
    exc: BaseException, params: dict[str, object]
) -> tuple[str, dict[str, object]]:
    if isinstance(exc, KeyboardInterrupt):
        return "interrupted", {}
    if isinstance(exc, OSError):
        name = exc.filename or ""
        if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
            return "project_busy", {"where": f" ({name})" if name else ""}
        if isinstance(exc, PermissionError):
            return "permission_denied", {"path": name or "dosya"}
        if isinstance(exc, FileNotFoundError):
            return "file_missing", {"path": name or str(exc)}
        if exc.errno == errno.ENOSPC:
            return "disk_full", {}
        return "file_failed", {"reason": exc.strerror or "bilinmeyen hata"}
    if isinstance(exc, ImportError):
        return "asr_missing", {}
    if isinstance(exc, ValueError) and _turkish(str(exc)):
        # Plain validation messages written in Turkish at their source.
        return "invalid_input", {"detail": str(exc)}
    return "unknown", params


_TURKISH = set("çğıöşüÇĞİÖŞÜ")


def _turkish(text: str) -> bool:
    return bool(_TURKISH.intersection(text))
