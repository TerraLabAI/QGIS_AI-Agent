# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later





















from __future__ import annotations

import json
import os
import re
import struct
import tempfile
import time
import xml.etree.ElementTree as ET  # nosec B405

try:
    from defusedxml.ElementTree import parse as _safe_parse
except ImportError:
    _safe_parse = ET.parse

from qgis.core import QgsApplication, QgsSettings
from qgis.PyQt.QtCore import QCoreApplication, QLocale, Qt, QTranslator
from qgis.PyQt.QtGui import QGuiApplication





_translations: dict[str, dict[str, str]] = {}
_context_order: list = []


_overrides: dict[str, dict[str, str]] = {}

_loaded = False

LANGUAGE_FALLBACKS = {
    "pt": "pt_BR",
    "pt_PT": "pt_BR",
    "es_MX": "es",
    "es_AR": "es",



    "zh": "zh_CN",
    "zh_Hans": "zh_CN",
    "zh_SG": "zh_CN",
    "zh_Hant": "zh_TW",
    "zh_HK": "zh_TW",
    "zh_MO": "zh_TW",
}


def locale_variants(locale: str) -> list[str]:





    variants: list[str] = []
    normalized = (locale or "").replace("-", "_")
    if not normalized:
        return variants
    parts = normalized.split("_")
    lang = parts[0]
    if "_" in normalized:
        variants.append(normalized)
        if len(parts) >= 3:



            lang_script = f"{parts[0]}_{parts[1]}"
            variants.append(lang_script)
            if lang_script in LANGUAGE_FALLBACKS:
                variants.append(LANGUAGE_FALLBACKS[lang_script])
        variants.append(lang)
        if normalized in LANGUAGE_FALLBACKS:
            variants.append(LANGUAGE_FALLBACKS[normalized])
        if lang in LANGUAGE_FALLBACKS:
            variants.append(LANGUAGE_FALLBACKS[lang])
    else:
        variants.append(lang)
        if lang in LANGUAGE_FALLBACKS:
            variants.append(LANGUAGE_FALLBACKS[lang])
    return variants


_CHINESE_SCRIPTS = {"hans": "zh_CN", "hant": "zh_TW"}
_CHINESE_REGIONS = ("CN", "TW", "HK", "MO", "SG")


def plugin_locale(tag: str) -> str:








    parts = str(tag or "").replace("_", "-").split("-")
    if parts[0].lower() == "zh" and len(parts) > 1 and parts[1].lower() in _CHINESE_SCRIPTS:
        region = parts[2].upper() if len(parts) > 2 else ""
        return "zh_" + region if region in _CHINESE_REGIONS else _CHINESE_SCRIPTS[parts[1].lower()]
    return str(tag or "")[:5]


def qgis_locale_names() -> tuple[str, str]:








    try:
        system = str(QLocale.system().name() or "")
    except Exception:  # noqa: BLE001
        system = ""
    override = ""
    try:
        store = QgsSettings()
        if store.value("locale/overrideFlag", False, type=bool):
            override = str(store.value("locale/userLocale", "", type=str) or "")
        else:
            spoken = str(QgsApplication.instance().translation() or "")
            if spoken.replace("-", "_").lower() != system.lower():
                override = spoken
    except Exception:  # noqa: BLE001  # nosec B110
        pass
    return override, system




UI_LANGUAGES = (
    ("en", "English"),
    ("ar", "العربية"),
    ("de", "Deutsch"),
    ("es", "Español"),
    ("fr", "Français"),
    ("id", "Bahasa Indonesia"),
    ("it", "Italiano"),
    ("ja", "日本語"),
    ("ko", "한국어"),
    ("nl", "Nederlands"),
    ("pl", "Polski"),
    ("pt_BR", "Português (Brasil)"),
    ("ru", "Русский"),
    ("tr", "Türkçe"),
    ("uk", "Українська"),
    ("vi", "Tiếng Việt"),
    ("zh_CN", "简体中文"),
    ("zh_TW", "繁體中文"),
)


UI_LANGUAGE_KEY = "TerraLab/AIAgent/ui_language"


_user_locale: str | None = None


def chosen_ui_language() -> str:

    try:
        value = str(QgsSettings().value(UI_LANGUAGE_KEY, "", type=str) or "")
    except Exception:  # noqa: BLE001
        return ""
    return value if any(code == value for code, _name in UI_LANGUAGES) else ""


def current_locale() -> str:


    global _user_locale
    if _user_locale is None:
        override, system = qgis_locale_names()
        _user_locale = chosen_ui_language() or plugin_locale(override or system or "en")
    return _user_locale


def contact_language() -> str:


    name = current_locale().replace("-", "_")
    return name[:5] if name.startswith("zh_") else (name[:2].lower() or "en")


def words_locale() -> QLocale:






    name = current_locale()
    return QLocale(name) if name else QLocale()



RTL_LETTER = re.compile("[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufefc]")
_LTR_LETTER = re.compile("[A-Za-z\u00c0-\u024f\u0370-\u03ff\u0400-\u04ff]")


def reads_right_to_left(text: str) -> bool:

    if not RTL_LETTER.search(text):
        return False
    return len(RTL_LETTER.findall(text)) > len(_LTR_LETTER.findall(text))


def speaks_right_to_left() -> bool:

    shipped = {code for code, _native in UI_LANGUAGES}
    spoken = next((name for name in locale_variants(current_locale()) if name in shipped), "")
    return bool(spoken) and QLocale(spoken).textDirection() == Qt.LayoutDirection.RightToLeft


def layout_direction():







    if speaks_right_to_left():
        return Qt.LayoutDirection.RightToLeft
    return QGuiApplication.layoutDirection()


def day_pattern(year: bool = True, short_month: bool = False) -> str:






    locale = words_locale()
    pattern = locale.dateFormat(QLocale.FormatType.LongFormat)
    pattern = re.sub(r"[,\s]*dddd[,\s]*", " ", pattern).strip()
    if not year:
        pattern = re.sub(r"[,\s]*(?:'[^']*'\s*)?y+年?", "", pattern).strip()
    pattern = re.sub(r"(?<!d)dd(?!d)", "d", pattern)
    if short_month:
        pattern = pattern.replace("MMMM", "MMM")
    if "d" not in pattern or "M" not in pattern:
        return ("d MMM" if short_month else "d MMMM") + (" yyyy" if year else "")
    return pattern


def reset_locale_cache() -> None:







    global _user_locale, _loaded
    _user_locale = None
    _loaded = False
    _translations.clear()
    _overrides.clear()


def _load_translations() -> None:





    global _loaded

    if _loaded:
        return





    try:
        _load_translations_body()
        _overrides.update(_kept_served_text())
    finally:
        _loaded = True


def _load_translations_body() -> None:
    ts_path = None
    try:
        locale = current_locale()
        if not locale:
            return

        if locale.startswith("en"):
            return


        plugin_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

        for variant in locale_variants(locale):
            candidate = os.path.join(plugin_dir, "i18n", f"ai_agent_{variant}.ts")
            if os.path.exists(candidate):
                ts_path = candidate
                break

        if ts_path is None:
            return

        tree = _safe_parse(ts_path)
        root = tree.getroot()




        parsed: dict[str, dict[str, str]] = {}

        for context in root.findall("context"):
            name_el = context.find("name")
            context_name = name_el.text if name_el is not None else ""
            bucket = parsed.setdefault(context_name or "", {})

            for message in context.findall("message"):
                source = message.find("source")
                translation = message.find("translation")

                if source is None or translation is None:
                    continue

                source_text = source.text or ""



                translation_text = translation.text
                if translation_text is None:
                    forms = translation.findall("numerusform")
                    if forms:
                        translation_text = forms[0].text or ""
                    else:
                        translation_text = "".join(translation.itertext())

                if translation_text and translation.get("type") != "unfinished":
                    bucket[source_text] = translation_text

        _translations.update(parsed)


        _context_order[:] = sorted(_translations)

    except Exception as e:  # noqa: BLE001
        try:
            from qgis.core import Qgis, QgsMessageLog

            from .log_scrub import scrub_sensitive

            QgsMessageLog.logMessage(
                scrub_sensitive(f"Failed to load translations from {ts_path}: {e}"),
                "AI Agent",
                level=Qgis.MessageLevel.Warning,
            )
        except Exception:  # nosec B110
            pass  # nosec B110


def lookup(context: str, source_text: str) -> str | None:









    if not _loaded:
        _load_translations()
    reworded = _overrides.get(context, {}).get(source_text)
    if reworded:
        return reworded
    bucket = _translations.get(context)
    if bucket:
        found = bucket.get(source_text)
        if found:
            return found
    for context_name in _context_order or sorted(_translations):
        found = _translations.get(context_name, {}).get(source_text)
        if found:
            return found
    return None






_QM_MAGIC = bytes((0x3C, 0xB8, 0x64, 0x18, 0xCA, 0xEF, 0x9C, 0x95,
                   0xCD, 0x21, 0x1C, 0xBF, 0x60, 0xA1, 0xBD, 0xDD))
_QM_HASHES, _QM_MESSAGES = 0x42, 0x69
_TAG_END, _TAG_TRANSLATION, _TAG_SOURCE, _TAG_CONTEXT = 1, 3, 6, 7


def _elf_hash(data: bytes) -> int:
    h = 0
    for byte in data:
        h = ((h << 4) + byte) & 0xFFFFFFFF
        g = h & 0xF0000000
        if g:
            h ^= g >> 24
        h &= ~g & 0xFFFFFFFF
    return h or 1













_SERVED_TEXT_KEY = "TerraLab/AIAgent/served_text"
SERVED_TEXT_KEPT_DAYS = 30
MAX_SERVED_ROWS = 300
MAX_SERVED_CHARS = 600



_FILLED = re.compile(r"\{[^{}]*\}|%\d+|%n|%\([a-z_]+\)[sd]|%[sd]|<[^<>]*>|&(?=\w)")


def served_text_row(key, text) -> tuple[str, str, str] | None:

    if not isinstance(key, str) or not isinstance(text, str) or "|" not in key:
        return None
    context, _bar, source = key.partition("|")
    text = text.strip()
    if not source or not text or len(text) > MAX_SERVED_CHARS or len(text) > 4 * len(source) + 40:
        return None
    if "%n" in source or any(ord(ch) < 32 and ch != "\n" for ch in text):
        return None
    try:
        source.encode("utf-8")
        text.encode("utf-16-be")
    except UnicodeError:
        return None
    if sorted(_FILLED.findall(source)) != sorted(_FILLED.findall(text)):
        return None
    if re.search(r"[{}]", _FILLED.sub("", text)):
        return None
    return context, source, text


def keep_served_text(copy) -> None:


    rows = {key: text for key, text in copy.items() if served_text_row(key, text)} \
        if isinstance(copy, dict) else {}
    try:
        store = QgsSettings()
        if rows:
            store.setValue(_SERVED_TEXT_KEY, json.dumps(
                {"at": int(time.time()), "lang": current_locale(),
                 "rows": dict(list(rows.items())[:MAX_SERVED_ROWS])}))
        elif store.contains(_SERVED_TEXT_KEY):
            store.remove(_SERVED_TEXT_KEY)
    except Exception as exc:  # noqa: BLE001
        _log_warning(f"Served wording not kept: {exc}")


def _kept_served_text() -> dict[str, dict[str, str]]:


    try:
        kept = json.loads(str(QgsSettings().value(_SERVED_TEXT_KEY, "", type=str) or "null"))
        if not isinstance(kept, dict) or not isinstance(kept.get("rows"), dict):
            return {}
        at = kept.get("at")
        if not isinstance(at, (int, float)) or not 0 <= time.time() - at <= SERVED_TEXT_KEPT_DAYS * 86400:
            return {}
        if kept.get("lang") != current_locale():
            return {}
        rows = [row for row in (served_text_row(key, text)
                                for key, text in list(kept["rows"].items())[:MAX_SERVED_ROWS]) if row]
        if not rows:
            return {}
        said = _plugin_strings()
        out: dict[str, dict[str, str]] = {}
        for context, source, text in rows:
            for name in ([context] if context else sorted(said)):
                if source in said.get(name, ()):
                    out.setdefault(name, {})[source] = text
        return out
    except Exception as exc:  # noqa: BLE001
        _log_warning(f"Served wording not read: {exc}")
        return {}


def _plugin_strings() -> dict[str, set]:


    plugin_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    said: dict[str, set] = {}
    for variant in dict.fromkeys(["en", *locale_variants(current_locale())]):
        path = os.path.join(plugin_dir, "i18n", f"ai_agent_{variant}.ts")
        if not os.path.exists(path):
            continue
        for context in _safe_parse(path).getroot().findall("context"):
            name = context.findtext("name") or ""
            sources = said.setdefault(name, set())
            sources.update(message.findtext("source") or "" for message in context.findall("message"))
    return said


def build_qm(translations: dict[str, dict[str, str]], overrides: dict[str, dict[str, str]] | None = None) -> bytes:













    messages = bytearray()
    index: list[tuple[int, int]] = []

    def add(context: bytes | None, source: bytes, text: str) -> None:
        encoded = text.encode("utf-16-be")
        offset = len(messages)
        messages.append(_TAG_TRANSLATION)
        messages.extend(struct.pack(">I", len(encoded)))
        messages.extend(encoded)
        if context is not None:
            messages.append(_TAG_CONTEXT)
            messages.extend(struct.pack(">I", len(context)))
            messages.extend(context)
        messages.append(_TAG_SOURCE)
        messages.extend(struct.pack(">I", len(source)))
        messages.extend(source)
        messages.append(_TAG_END)
        index.append((_elf_hash(source), offset))

    overrides = overrides or {}
    fallback: dict[str, str] = {}
    for context_name in sorted(name for name in overrides if name):
        for source_text, text in overrides[context_name].items():
            add(context_name.encode("utf-8"), source_text.encode("utf-8"), text)
    for context_name in sorted(translations):
        context = context_name.encode("utf-8")
        reworded = overrides.get(context_name, {})
        for source_text, text in translations[context_name].items():
            if not source_text or not text:
                continue
            if source_text not in reworded:
                add(context, source_text.encode("utf-8"), text)
            fallback.setdefault(source_text, text)
    for source_text, text in fallback.items():
        add(None, source_text.encode("utf-8"), text)

    hashes = b"".join(struct.pack(">II", h, offset) for h, offset in sorted(index))
    return (_QM_MAGIC
            + bytes((_QM_HASHES,)) + struct.pack(">I", len(hashes)) + hashes
            + bytes((_QM_MESSAGES,)) + struct.pack(">I", len(messages)) + bytes(messages))














_WARM_CONTEXT = "AIAgentI18n"
_translator: QTranslator | None = None


def _warm_up() -> None:
    QCoreApplication.translate(_WARM_CONTEXT, "warm up")


def _load_qm(image: bytes) -> QTranslator | None:


    fd, path = tempfile.mkstemp(prefix="ai_agent_", suffix=".qm")
    translator = QTranslator()
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(image)
        loaded = translator.load(path)
    finally:
        try:
            os.remove(path)
        except OSError as exc:
            _log_warning(f"Translation image not removed: {exc}")
    return translator if loaded else None


def _log_warning(text: str) -> None:
    try:
        from qgis.core import Qgis, QgsMessageLog

        from .log_scrub import scrub_sensitive

        QgsMessageLog.logMessage(scrub_sensitive(text), "AI Agent", level=Qgis.MessageLevel.Warning)
    except Exception:  # nosec B110
        return


def install() -> None:







    global _translator
    if _translator is not None:
        return
    app = QCoreApplication.instance()
    if app is None:
        return
    _load_translations()
    if not _translations and not _overrides:
        return
    try:
        translator = _load_qm(build_qm(_translations, _overrides))
    except Exception as exc:  # noqa: BLE001
        _log_warning(f"Translations not installed: {exc}")
        return
    if translator is None:
        _log_warning("Translations not installed: Qt refused the translation image.")
        return
    _translator = translator
    app.installTranslator(translator)
    _warm_up()


def uninstall() -> None:

    global _translator
    if _translator is None:
        return
    app = QCoreApplication.instance()
    if app is not None:
        try:
            app.removeTranslator(_translator)
        except Exception:  # nosec B110
            pass
    _translator = None
