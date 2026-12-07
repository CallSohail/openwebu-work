"""
title: Knowledge Visuals
author: Muhammad Sohail
version: 1.0.0
license: MIT
required_open_webui_version: 0.13.4
description: Visual answers for models that use Legacy function calling with knowledge bases (RAG). When a visual helps, the model adds a small JSON description after its answer; the filter hides it while the answer streams, renders it as safe, theme-aware HTML and shows it in Open WebUI's own built-in Visualization frame. Interactive step-by-step guides, checklists, timelines, flowcharts, charts, comparison cards, key figures, cards and tables. The RAG pipeline, citations, streaming and the model's settings are untouched; no switch to Native mode, no core changes.
"""

# Icons: Lucide (https://lucide.dev), ISC License, Copyright (c) Lucide Icons and Contributors.
# Permission to use, copy, modify, and/or distribute this software for any purpose with or without fee is hereby
# granted, provided that the above copyright notice and this permission notice appear in all copies.

import copy
import html
import json
import math
import re
import time
import unicodedata
import uuid
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

# ====================================================================== constants

VISUALIZATION_TOOL = "render_visualization"
TOOL_ID = "builtin:render_visualization"
CALL_PREFIX = "call_kv_"
MARKER = "<knowledge_visuals>"
MARKER_END = "</knowledge_visuals>"
MAX_HTML_BYTES = 256 * 1024  # what Open WebUI's Visualization accepts
MAX_BLOCK_CHARS = 120_000  # a visual description larger than this is not a summary
TYPES = ["steps", "checklist", "timeline", "flowchart", "chart", "comparison", "stats", "cards", "table"]
FENCE_NAMES = ("visual", "visualization", "visualisation", "kv-visual")
RTL = {"ar", "he", "fa", "ur"}

ICONS = {
    "check": "<path d='M20 6 9 17l-5-5'/>",
    "x": "<path d='M18 6 6 18'/><path d='m6 6 12 12'/>",
    "info": "<circle cx='12' cy='12' r='10'/><path d='M12 16v-4'/><path d='M12 8h.01'/>",
    "tip": "<path d='M15 14c.2-1 .7-1.7 1.5-2.5 1-.9 1.5-2.2 1.5-3.5A6 6 0 0 0 6 8c0 1 .2 2.2 1.5 3.5.7.7 1.3 1.5 1.5 2.5'/><path d='M9 18h6'/><path d='M10 22h4'/>",
    "warn": "<path d='m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3'/><path d='M12 9v4'/><path d='M12 17h.01'/>",
    "calendar": "<path d='M8 2v3'/><path d='M16 2v3'/><rect x='3' y='3' width='18' height='18' rx='2'/><path d='M3 9h18'/>",
    "ask": "<path d='M2.992 16.342a2 2 0 0 1 .094 1.167l-1.065 3.29a1 1 0 0 0 1.236 1.168l3.413-.998a2 2 0 0 1 1.099.092 10 10 0 1 0-4.777-4.719'/>",
    "source": "<path d='M6 22a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1 1.704.706l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2z'/><path d='M14 2v5a1 1 0 0 0 1 1h5'/><path d='M10 9H8'/><path d='M16 13H8'/><path d='M16 17H8'/>",
}

# Words of the visual itself, by language. The model sets "lang"; otherwise the language of the question is guessed.
STRINGS: dict[str, dict[str, str]] = {
    "en": {"back": "Back", "next": "Next", "all": "Show all", "guided": "Step by step", "step": "Step {n} of {t}", "done": "{d} of {t} done",
           "required": "Required", "optional": "Optional", "data": "Data", "sources": "Sources", "pros": "Pros", "cons": "Cons",
           "ask": "Ask next", "text": "Text version", "preparing": "Preparing a visual…",
           "t_steps": "Steps", "t_checklist": "Checklist", "t_timeline": "Timeline", "t_flowchart": "Flowchart", "t_chart": "Chart",
           "t_comparison": "Comparison", "t_stats": "Key figures", "t_cards": "Overview", "t_table": "Table"},
    "fr": {"back": "Précédent", "next": "Suivant", "all": "Tout afficher", "guided": "Étape par étape", "step": "Étape {n} sur {t}",
           "done": "{d} sur {t} fait(s)", "required": "Obligatoire", "optional": "Facultatif", "data": "Données", "sources": "Sources",
           "pros": "Avantages", "cons": "Inconvénients", "ask": "Questions suivantes", "text": "Version texte", "preparing": "Préparation d’un visuel…",
           "t_steps": "Étapes", "t_checklist": "Liste de contrôle", "t_timeline": "Calendrier", "t_flowchart": "Logigramme", "t_chart": "Graphique",
           "t_comparison": "Comparaison", "t_stats": "Chiffres clés", "t_cards": "Vue d’ensemble", "t_table": "Tableau"},
    "es": {"back": "Atrás", "next": "Siguiente", "all": "Ver todo", "guided": "Paso a paso", "step": "Paso {n} de {t}", "done": "{d} de {t} hechos",
           "required": "Obligatorio", "optional": "Opcional", "data": "Datos", "sources": "Fuentes", "pros": "Ventajas", "cons": "Inconvenientes",
           "ask": "Preguntas siguientes", "text": "Versión de texto", "preparing": "Preparando un visual…",
           "t_steps": "Pasos", "t_checklist": "Lista de control", "t_timeline": "Cronología", "t_flowchart": "Diagrama de flujo", "t_chart": "Gráfico",
           "t_comparison": "Comparación", "t_stats": "Cifras clave", "t_cards": "Resumen", "t_table": "Tabla"},
    "de": {"back": "Zurück", "next": "Weiter", "all": "Alle anzeigen", "guided": "Schritt für Schritt", "step": "Schritt {n} von {t}",
           "done": "{d} von {t} erledigt", "required": "Erforderlich", "optional": "Optional", "data": "Daten", "sources": "Quellen",
           "pros": "Vorteile", "cons": "Nachteile", "ask": "Weiter fragen", "text": "Textfassung", "preparing": "Visualisierung wird erstellt…",
           "t_steps": "Schritte", "t_checklist": "Checkliste", "t_timeline": "Zeitplan", "t_flowchart": "Ablaufdiagramm", "t_chart": "Diagramm",
           "t_comparison": "Vergleich", "t_stats": "Kennzahlen", "t_cards": "Überblick", "t_table": "Tabelle"},
    "it": {"back": "Indietro", "next": "Avanti", "all": "Mostra tutto", "guided": "Passo per passo", "step": "Passo {n} di {t}",
           "done": "{d} di {t} completati", "required": "Obbligatorio", "optional": "Facoltativo", "data": "Dati", "sources": "Fonti",
           "pros": "Vantaggi", "cons": "Svantaggi", "ask": "Domande successive", "text": "Versione testuale", "preparing": "Preparazione di un visual…",
           "t_steps": "Passaggi", "t_checklist": "Lista di controllo", "t_timeline": "Cronologia", "t_flowchart": "Diagramma di flusso",
           "t_chart": "Grafico", "t_comparison": "Confronto", "t_stats": "Dati chiave", "t_cards": "Panoramica", "t_table": "Tabella"},
    "pt": {"back": "Voltar", "next": "Seguinte", "all": "Mostrar tudo", "guided": "Passo a passo", "step": "Passo {n} de {t}",
           "done": "{d} de {t} feitos", "required": "Obrigatório", "optional": "Opcional", "data": "Dados", "sources": "Fontes", "pros": "Vantagens",
           "cons": "Desvantagens", "ask": "Perguntas seguintes", "text": "Versão em texto", "preparing": "A preparar um visual…",
           "t_steps": "Passos", "t_checklist": "Lista de verificação", "t_timeline": "Cronologia", "t_flowchart": "Fluxograma", "t_chart": "Gráfico",
           "t_comparison": "Comparação", "t_stats": "Números-chave", "t_cards": "Visão geral", "t_table": "Tabela"},
    "nl": {"back": "Terug", "next": "Volgende", "all": "Alles tonen", "guided": "Stap voor stap", "step": "Stap {n} van {t}",
           "done": "{d} van {t} klaar", "required": "Verplicht", "optional": "Optioneel", "data": "Gegevens", "sources": "Bronnen", "pros": "Voordelen",
           "cons": "Nadelen", "ask": "Vervolgvragen", "text": "Tekstversie", "preparing": "Visual wordt gemaakt…",
           "t_steps": "Stappen", "t_checklist": "Checklist", "t_timeline": "Tijdlijn", "t_flowchart": "Stroomdiagram", "t_chart": "Grafiek",
           "t_comparison": "Vergelijking", "t_stats": "Kerncijfers", "t_cards": "Overzicht", "t_table": "Tabel"},
    "ar": {"back": "السابق", "next": "التالي", "all": "عرض الكل", "guided": "خطوة بخطوة", "step": "الخطوة {n} من {t}", "done": "تم {d} من {t}",
           "required": "مطلوب", "optional": "اختياري", "data": "البيانات", "sources": "المصادر", "pros": "المزايا", "cons": "العيوب",
           "ask": "أسئلة تالية", "text": "نسخة نصية", "preparing": "جارٍ إعداد عرض مرئي…",
           "t_steps": "الخطوات", "t_checklist": "قائمة التحقق", "t_timeline": "الجدول الزمني", "t_flowchart": "مخطط انسيابي", "t_chart": "رسم بياني",
           "t_comparison": "مقارنة", "t_stats": "أرقام رئيسية", "t_cards": "نظرة عامة", "t_table": "جدول"},
    "zh": {"back": "上一步", "next": "下一步", "all": "显示全部", "guided": "分步查看", "step": "第 {n} 步，共 {t} 步", "done": "已完成 {d}/{t}",
           "required": "必需", "optional": "可选", "data": "数据", "sources": "来源", "pros": "优点", "cons": "缺点", "ask": "继续提问",
           "text": "文字版", "preparing": "正在生成图示…",
           "t_steps": "步骤", "t_checklist": "清单", "t_timeline": "时间线", "t_flowchart": "流程图", "t_chart": "图表", "t_comparison": "对比",
           "t_stats": "关键数字", "t_cards": "概览", "t_table": "表格"},
}

# A few very common words per language, to guess the language of a question when the model gives none
LANG_WORDS = {
    "fr": {"le", "la", "les", "des", "est", "pour", "comment", "quels", "quelles", "quel", "quelle", "je", "mon", "ma", "mes", "une", "du",
           "dans", "avec", "sont", "pourquoi", "quand", "faut", "puis", "inscription", "etudiant", "etudiants", "et", "ou", "qui", "que"},
    "es": {"el", "los", "las", "es", "para", "como", "cuales", "cual", "yo", "mi", "una", "del", "con", "son", "por", "que", "cuando", "puedo"},
    "de": {"der", "die", "das", "ist", "und", "fur", "wie", "welche", "ich", "mein", "eine", "mit", "sind", "warum", "wann", "kann", "nicht"},
    "it": {"il", "lo", "gli", "le", "per", "come", "quali", "quale", "io", "mio", "una", "con", "sono", "perche", "quando", "posso", "della"},
    "pt": {"o", "os", "as", "para", "como", "quais", "qual", "eu", "meu", "uma", "com", "sao", "porque", "quando", "posso", "nao", "voce"},
    "nl": {"de", "het", "een", "is", "en", "voor", "hoe", "welke", "ik", "mijn", "met", "zijn", "waarom", "wanneer", "kan", "niet"},
    "en": {"the", "is", "are", "for", "how", "what", "which", "i", "my", "a", "an", "with", "why", "when", "can", "do", "does", "to", "of"},
}

# Messages that need nothing: greetings, thanks, acknowledgements and goodbyes in several languages
SMALLTALK = {
    "hi", "hello", "hey", "heya", "hiya", "yo", "greetings", "morning", "evening", "afternoon", "good", "night",
    "bonjour", "bonsoir", "salut", "coucou", "allo", "hola", "buenas", "buenos", "dias", "tardes", "noches", "hallo", "moin", "servus", "guten",
    "tag", "morgen", "abend", "ciao", "buongiorno", "buonasera", "ola", "oi", "bom", "dia", "salam", "salaam", "marhaba",
    "thanks", "thank", "thx", "ty", "cheers", "merci", "gracias", "danke", "grazie", "obrigado", "obrigada", "shukran", "appreciate",
    "ok", "okay", "okey", "k", "kk", "yes", "yeah", "yep", "yup", "no", "nope", "nah", "sure", "cool", "nice", "great", "perfect", "awesome",
    "super", "parfait", "genial", "top", "oui", "non", "si", "ja", "nein", "vale", "bien", "tres", "bon", "daccord", "d'accord", "entendu",
    "bye", "goodbye", "cya", "later", "adieu", "revoir", "au", "bientot", "plus", "tchao", "adios", "tschuss", "arrivederci",
    "how", "are", "you", "u", "doing", "whats", "what's", "up", "ca", "va", "comment", "vas", "tu", "allez", "vous", "que", "tal", "como", "estas",
    "wie", "gehts", "geht", "es", "dir",
}
FILLER = {
    "there", "everyone", "all", "guys", "folks", "team", "friend", "sir", "madam", "madame", "monsieur", "a", "tous", "toi", "beaucoup", "so",
    "much", "very", "lot", "again", "for", "the", "help", "your", "that", "this", "it", "and", "et", "le", "la", "ton", "votre", "aide",
    "muchas", "mille", "fois", "vielen", "assistant", "bot", "today", "of", "course", "sur", "my", "dear", "mon", "ma", "cher", "chere",
}
PLAIN = re.compile(r"\b(no (visual|visuals|chart|charts|graphics|diagram)s?|text only|plain text|without (a )?(visual|chart|graphic|diagram)|"
                   r"just (the )?text|sans (visuel|graphique|schema|diagramme)s?|texte seulement|juste (du )?texte|uniquement (du )?texte|"
                   r"solo texto|sin (grafico|visual)|nur text|ohne (grafik|diagramm))\b")
WANTS_VISUAL = re.compile(r"\b(visuali[sz]\w*|visual|visuel\w*|chart|graph\w*|plot|diagram\w*|diagramme|schema\w*|schem\w*|flowchart|"
                          r"flow chart|logigramme|organigramme|infographi\w*|timeline|chronolog\w*|frise|checklist|check-list|"
                          r"liste de controle|step[- ]by[- ]step|etape par etape|paso a paso|schritt fur schritt|tableau|table|"
                          r"comparison table|compare|comparer|comparaison|dessine|montre[- ]moi|show me|draw|illustr\w*)\b")


# ====================================================================== small helpers


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", str(text).lower())
    return "".join(c for c in text if not unicodedata.combining(c)).replace("’", "'")


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text)


def guess_language(text: str) -> str:
    """Best guess of a message's language, from its script or its most common words; English when unsure."""
    sample = str(text or "")[:2000]
    if re.search(r"[؀-ۿ]", sample):
        return "ar"
    if re.search(r"[一-鿿]", sample):
        return "zh"
    words = _words(_fold(sample))
    if not words:
        return "en"
    scores = {lang: sum(1 for w in words if w in vocab) for lang, vocab in LANG_WORDS.items()}
    best = max(scores, key=lambda k: scores[k])
    return best if scores[best] > 0 else "en"


def lang_code(value: Any, fallback: str = "en") -> str:
    code = str(value or "").strip().lower().replace("_", "-").split("-")[0]
    return code if re.fullmatch(r"[a-z]{2,3}", code or "") else fallback


def strings_for(lang: str) -> dict[str, str]:
    return {**STRINGS["en"], **STRINGS.get(lang, {})}


def icon(name: str, cls: str = "") -> str:
    return (f'<svg class="kv-ico {cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" '
            f'stroke-linejoin="round" aria-hidden="true" focusable="false">{ICONS[name]}</svg>')


def esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


CITE_RE = re.compile(r"\[(\d{1,3}(?:\s*[,;]\s*\d{1,3})*)\]")


def rich(text: Any) -> str:
    """Escaped text with a little inline formatting: **bold**, `code`, and citation markers such as [1] or [1, 2]."""
    out = esc(text)
    out = re.sub(r"`([^`\n]{1,200})`", r"<code>\1</code>", out)
    out = re.sub(r"\*\*([^*\n]{1,300})\*\*", r"<strong>\1</strong>", out)
    out = CITE_RE.sub(lambda m: "".join(f'<sup class="kv-cite">[{n}]</sup>' for n in re.split(r"\s*[,;]\s*", m.group(1))), out)
    return out


def cited_numbers(spec: Any) -> list[int]:
    found: list[int] = []

    def walk(value: Any) -> None:
        if isinstance(value, str):
            for m in CITE_RE.finditer(value):
                for n in re.split(r"\s*[,;]\s*", m.group(1)):
                    if int(n) not in found:
                        found.append(int(n))
        elif isinstance(value, dict):
            for v in value.values():
                walk(v)
        elif isinstance(value, list):
            for v in value:
                walk(v)

    walk(spec)
    return found


def _text(value: Any, limit: int = 400) -> str:
    """Any value a model may write where text is expected, as plain text."""
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, (int, float)):
        return _number_text(value)
    if isinstance(value, dict):
        for key in ("text", "label", "title", "name", "value", "description", "content"):
            if key in value:
                return _text(value[key], limit)
        return ""
    if isinstance(value, list):
        return ", ".join(t for t in (_text(v, limit) for v in value) if t)[:limit]
    text = re.sub(r"\s+", " ", str(value)).strip()
    # Leftover Markdown that has no meaning in a short label
    text = re.sub(r"^(?:[-*+]|\d+[.)])\s+", "", text)
    text = re.sub(r"(?<!\*)\*(?!\*)|__", "", text)
    return text[:limit].rstrip()


def _number_text(value: float) -> str:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value)


def _first(item: dict, *keys: str) -> Any:
    for key in keys:
        if key in item and item[key] not in (None, "", [], {}):
            return item[key]
    return None


def _list(value: Any, limit: int) -> list:
    if value is None:
        return []
    if isinstance(value, str):
        return [line for line in (re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", ln).strip() for ln in value.splitlines()) if line][:limit]
    if isinstance(value, dict):
        return [{"label": k, "value": v} for k, v in list(value.items())[:limit]]
    if isinstance(value, list):
        return value[:limit]
    return [value]


def _num(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(value) else None
    if isinstance(value, str):
        cleaned = value.strip().replace(" ", "").replace(" ", "")
        cleaned = re.sub(r"[^\d,.\-+eE]", "", cleaned)
        if cleaned.count(",") == 1 and "." not in cleaned:
            cleaned = cleaned.replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
        try:
            number = float(cleaned)
        except ValueError:
            return None
        return number if math.isfinite(number) else None
    return None


TONES = {"good": "good", "success": "good", "positive": "good", "ok": "good", "green": "good", "up": "good",
         "warn": "warn", "warning": "warn", "caution": "warn", "amber": "warn", "orange": "warn", "attention": "warn",
         "bad": "bad", "danger": "bad", "error": "bad", "negative": "bad", "red": "bad", "down": "bad", "critical": "bad",
         "info": "info", "note": "info", "blue": "info", "neutral": ""}


def _tone(value: Any) -> str:
    return TONES.get(_fold(_text(value, 20)), "")


def _bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        folded = _fold(value)
        if folded in ("true", "yes", "oui", "si", "ja", "required", "obligatoire", "mandatory", "1"):
            return True
        if folded in ("false", "no", "non", "nein", "optional", "facultatif", "0"):
            return False
    if isinstance(value, (int, float)):
        return bool(value)
    return default


# ====================================================================== reading what the model wrote


def parse_json_loose(raw: str) -> Optional[Any]:
    """The JSON a model wrote, forgiving the usual slips: a stray prefix, trailing commas, typographic quotes, or an answer cut off."""
    text = str(raw or "").strip()
    if not text or len(text) > MAX_BLOCK_CHARS:
        return None
    try:
        return json.loads(text)
    except Exception:
        pass
    start = min([i for i in (text.find("{"), text.find("[")) if i != -1], default=-1)
    if start == -1:
        return None
    text = text[start:]
    candidates = [text]
    end = max(text.rfind("}"), text.rfind("]"))
    if end != -1:
        candidates.append(text[: end + 1])
    for candidate in list(candidates):
        candidates.append(re.sub(r",\s*([}\]])", r"\1", candidate))
        candidates.append(re.sub(r",\s*([}\]])", r"\1", candidate.replace("“", '"').replace("”", '"')))
    candidates.append(_close_json(text))
    for candidate in candidates:
        try:
            return json.loads(candidate)
        except Exception:
            continue
    return None


def _close_json(text: str) -> str:
    """Close the strings, arrays and objects a cut-off answer left open."""
    stack: list[str] = []
    in_string = False
    escaped = False
    last_safe = 0
    for i, c in enumerate(text):
        if in_string:
            if escaped:
                escaped = False
            elif c == "\\":
                escaped = True
            elif c == '"':
                in_string = False
                last_safe = i + 1
            continue
        if c == '"':
            in_string = True
        elif c in "{[":
            stack.append("}" if c == "{" else "]")
        elif c in "}]":
            if stack:
                stack.pop()
            last_safe = i + 1
        elif c not in " \t\r\n,:":
            last_safe = i + 1
    body = text
    if in_string:
        body += '"'
    else:
        body = text[:last_safe] if last_safe else text
    body = re.sub(r"[,:\s]+$", "", body)
    # A key left without a value: drop it
    body = re.sub(r',?\s*"[^"]*"\s*$', "", body) if re.search(r'[{,]\s*"[^"]*"\s*$', body) else body
    return body + "".join(reversed(stack))


TYPE_ALIASES = {
    "steps": "steps", "step": "steps", "guide": "steps", "howto": "steps", "how-to": "steps", "procedure": "steps", "process": "steps",
    "stepper": "steps", "instructions": "steps", "tutorial": "steps", "etapes": "steps", "pasos": "steps",
    "checklist": "checklist", "check-list": "checklist", "check_list": "checklist", "todo": "checklist", "tasks": "checklist",
    "requirements": "checklist", "documents": "checklist",
    "timeline": "timeline", "schedule": "timeline", "calendar": "timeline", "deadlines": "timeline", "roadmap": "timeline",
    "chronology": "timeline", "milestones": "timeline",
    "flowchart": "flowchart", "flow": "flowchart", "flow-chart": "flowchart", "decision": "flowchart", "diagram": "flowchart",
    "decision-tree": "flowchart", "decision_tree": "flowchart", "graph": "flowchart",
    "chart": "chart", "bar": "chart", "line": "chart", "pie": "chart", "doughnut": "chart", "donut": "chart", "histogram": "chart",
    "comparison": "comparison", "compare": "comparison", "versus": "comparison", "vs": "comparison", "options": "comparison",
    "stats": "stats", "kpi": "stats", "kpis": "stats", "figures": "stats", "metrics": "stats", "numbers": "stats", "key-figures": "stats",
    "cards": "cards", "card": "cards", "grid": "cards", "concepts": "cards", "overview": "cards", "info": "cards", "contacts": "cards",
    "table": "table", "matrix": "table", "grid-table": "table",
}
CHART_KINDS = {"bar": "bar", "column": "bar", "columns": "bar", "histogram": "bar", "hbar": "hbar", "horizontal": "hbar",
               "horizontalbar": "hbar", "horizontal-bar": "hbar", "line": "line", "area": "line", "trend": "line",
               "pie": "pie", "doughnut": "doughnut", "donut": "doughnut"}


def _infer_type(spec: dict) -> str:
    if spec.get("nodes"):
        return "flowchart"
    if spec.get("options"):
        return "comparison"
    if spec.get("series") or spec.get("datasets") or (spec.get("labels") and spec.get("values")):
        return "chart"
    if spec.get("columns") and spec.get("rows"):
        return "table"
    items = spec.get("items") or spec.get("events") or spec.get("steps")
    if isinstance(items, list) and items and all(isinstance(i, dict) for i in items):
        if all(_first(i, "date", "when", "deadline", "period") for i in items):
            return "timeline"
        if all(_first(i, "value", "figure", "number") is not None for i in items):
            return "stats"
    if spec.get("steps"):
        return "steps"
    return ""


def normalize(spec: Any, allowed: list[str]) -> Optional[dict]:
    """A clean, bounded description of one visual, or None when it cannot make a useful one."""
    if isinstance(spec, list):
        spec = {"items": spec}
    if not isinstance(spec, dict):
        return None
    kind = TYPE_ALIASES.get(_fold(_text(_first(spec, "type", "kind", "visual", "component"), 40)).replace(" ", "-"), "")
    chart_hint = _fold(_text(_first(spec, "type", "kind"), 40))
    if not kind:
        kind = _infer_type(spec)
    if kind not in allowed:
        return None
    out: dict[str, Any] = {"type": kind}
    out["title"] = _text(_first(spec, "title", "name", "heading"), 120)
    out["lang"] = lang_code(spec.get("lang") or spec.get("language"), "")
    out["summary"] = _text(_first(spec, "summary", "subtitle", "description", "caption"), 300)
    followups = [_text(q, 160) for q in _list(_first(spec, "followups", "follow_ups", "followUps", "questions", "next_questions"), 3)]
    out["followups"] = [q for q in followups if q]
    builder = {
        "steps": _norm_steps, "checklist": _norm_checklist, "timeline": _norm_timeline, "flowchart": _norm_flowchart,
        "chart": _norm_chart, "comparison": _norm_comparison, "stats": _norm_stats, "cards": _norm_cards, "table": _norm_table,
    }[kind]
    body = builder(spec, chart_hint) if kind == "chart" else builder(spec)
    if not body:
        return None
    out.update(body)
    return out


def _items(spec: dict, *keys: str, limit: int = 24) -> list:
    return _list(_first(spec, *keys), limit)


def _norm_steps(spec: dict) -> Optional[dict]:
    steps = []
    for item in _items(spec, "items", "steps", "instructions"):
        if isinstance(item, dict):
            title = _text(_first(item, "title", "name", "label", "step", "action", "heading"), 160)
            text = _text(_first(item, "text", "detail", "details", "description", "content", "body", "explanation"), 700)
            if not title and text:
                title, text = text, ""
            entry = {"title": title, "text": text,
                     "tip": _text(_first(item, "tip", "hint", "note"), 300),
                     "warning": _text(_first(item, "warning", "caution", "important", "alert"), 300)}
        else:
            entry = {"title": _text(item, 200), "text": "", "tip": "", "warning": ""}
        if entry["title"]:
            steps.append(entry)
    return {"items": steps} if len(steps) >= 2 else None


def _norm_checklist(spec: dict) -> Optional[dict]:
    items = []
    for item in _items(spec, "items", "checklist", "tasks", "requirements", "documents"):
        if isinstance(item, dict):
            text = _text(_first(item, "text", "label", "title", "item", "task", "name", "document"), 200)
            optional = _first(item, "optional")
            required = (not _bool(optional)) if optional is not None else _bool(_first(item, "required", "mandatory"), True)
            has_flag = _first(item, "required", "mandatory", "optional") is not None
            entry = {"text": text, "detail": _text(_first(item, "detail", "details", "description", "note", "text_detail"), 400),
                     "required": required if has_flag else None, "done": _bool(_first(item, "done", "checked"), False)}
            if entry["detail"] == text:
                entry["detail"] = ""
        else:
            entry = {"text": _text(item, 200), "detail": "", "required": None, "done": False}
        if entry["text"]:
            items.append(entry)
    return {"items": items} if len(items) >= 2 else None


STATUS = {"done": "done", "completed": "done", "complete": "done", "past": "done", "passed": "done", "termine": "done", "fait": "done",
          "current": "current", "now": "current", "active": "current", "ongoing": "current", "in progress": "current", "en cours": "current",
          "upcoming": "upcoming", "future": "upcoming", "next": "upcoming", "planned": "upcoming", "a venir": "upcoming"}


def _norm_timeline(spec: dict) -> Optional[dict]:
    items = []
    for item in _items(spec, "items", "events", "milestones", "dates", "deadlines", "steps"):
        if not isinstance(item, dict):
            continue
        entry = {"date": _text(_first(item, "date", "when", "time", "period", "deadline", "start"), 60),
                 "title": _text(_first(item, "title", "event", "name", "label", "milestone"), 160),
                 "text": _text(_first(item, "text", "detail", "details", "description", "note"), 500),
                 "status": STATUS.get(_fold(_text(_first(item, "status", "state"), 20)), "")}
        if not entry["title"] and entry["text"]:
            entry["title"], entry["text"] = entry["text"], ""
        if entry["title"] or entry["date"]:
            items.append(entry)
    return {"items": items} if len(items) >= 2 else None


NODE_KINDS = {"start": "start", "begin": "start", "debut": "start", "terminal": "start", "end": "end", "stop": "end", "finish": "end",
              "fin": "end", "decision": "decision", "condition": "decision", "question": "decision", "choice": "decision",
              "diamond": "decision", "if": "decision", "step": "step", "process": "step", "action": "step", "task": "step",
              "io": "step", "input": "step", "output": "step", "document": "step"}


def _norm_flowchart(spec: dict) -> Optional[dict]:
    raw_nodes = _items(spec, "nodes", "steps", "items", limit=30)
    nodes: list[dict] = []
    links: list[dict] = []  # the raw node behind each kept node, for links written on the node itself
    ids: dict[str, int] = {}
    for index, node in enumerate(raw_nodes):
        if isinstance(node, dict):
            label = _text(_first(node, "label", "text", "title", "name"), 120)
            nid = _text(_first(node, "id", "key", "name"), 60) or f"n{index + 1}"
            kind = NODE_KINDS.get(_fold(_text(_first(node, "kind", "type", "shape", "role"), 20)), "step")
        else:
            label, nid, kind = _text(node, 120), f"n{index + 1}", "step"
        if not label or nid in ids:
            continue
        if kind == "step" and label.rstrip().endswith("?"):
            kind = "decision"
        ids[nid] = len(nodes)
        nodes.append({"id": nid, "label": label, "kind": kind})
        links.append(node if isinstance(node, dict) else {})
    if len(nodes) < 2:
        return None
    edges = []
    seen = set()
    for edge in _items(spec, "edges", "links", "connections", "arrows", limit=60):
        if isinstance(edge, (list, tuple)) and len(edge) >= 2:
            edge = {"from": edge[0], "to": edge[1], "label": edge[2] if len(edge) > 2 else ""}
        if not isinstance(edge, dict):
            continue
        a = _text(_first(edge, "from", "source", "start", "src"), 60)
        b = _text(_first(edge, "to", "target", "end", "dst"), 60)
        if a in ids and b in ids and a != b and (a, b) not in seen:
            seen.add((a, b))
            edges.append({"from": a, "to": b, "label": _text(_first(edge, "label", "text", "condition", "when"), 40)})
    # Nodes may name where they go: {"id":"a","next":["b","c"]} or {"yes":"b","no":"c"}
    for node, raw in zip(nodes, links):
        for key in ("next", "to", "children"):
            for target in _list(raw.get(key), 6):
                t = _text(target, 60)
                if t in ids and t != node["id"] and (node["id"], t) not in seen:
                    seen.add((node["id"], t))
                    edges.append({"from": node["id"], "to": t, "label": ""})
        for key in ("yes", "no", "oui", "non", "true", "false"):
            t = _text(raw.get(key), 60)
            if t in ids and t != node["id"] and (node["id"], t) not in seen:
                seen.add((node["id"], t))
                edges.append({"from": node["id"], "to": t, "label": key.capitalize() if key not in ("true", "false") else ""})
    if not edges:
        edges = [{"from": nodes[i]["id"], "to": nodes[i + 1]["id"], "label": ""} for i in range(len(nodes) - 1)]
    return {"nodes": nodes, "edges": edges}


def _norm_chart(spec: dict, hint: str = "") -> Optional[dict]:
    kind = CHART_KINDS.get(_fold(_text(_first(spec, "chart", "chart_type", "chartType", "style", "variant"), 20)).replace(" ", ""), "")
    kind = kind or CHART_KINDS.get(hint, "") or "bar"
    labels = [_text(label, 60) for label in _list(_first(spec, "labels", "categories", "x", "xLabels"), 60)]
    series: list[dict] = []
    raw = _first(spec, "series", "datasets")
    if raw is None:
        data = _first(spec, "data", "values", "points", "items")
        if isinstance(data, list) and data and all(isinstance(p, dict) for p in data):
            labels = [_text(_first(p, "label", "name", "x", "category"), 60) for p in data]
            raw = [{"name": _text(spec.get("series_name") or spec.get("name") or "", 60),
                    "values": [_first(p, "value", "y", "count", "amount") for p in data]}]
        elif isinstance(data, list):
            raw = [{"name": "", "values": data}]
        elif isinstance(data, dict):
            labels = [_text(k, 60) for k in data.keys()]
            raw = [{"name": "", "values": list(data.values())}]
    for s in _list(raw, 8):
        if isinstance(s, dict):
            values = [_num(v) for v in _list(_first(s, "values", "data", "points"), 60)]
            series.append({"name": _text(_first(s, "name", "label", "title"), 60), "values": values})
        elif isinstance(s, list):
            series.append({"name": "", "values": [_num(v) for v in s[:60]]})
    if not labels and series:
        labels = [str(i + 1) for i in range(max(len(s["values"]) for s in series))]
    count = len(labels)
    clean = []
    for s in series:
        values = (s["values"] + [None] * count)[:count]
        if sum(v is not None for v in values) >= 1:
            clean.append({"name": s["name"], "values": values})
    if count < 2 or not clean:
        return None
    if kind in ("pie", "doughnut"):
        clean = clean[:1]
        if any(v is not None and v < 0 for v in clean[0]["values"]):
            kind = "bar"
    return {"chart": kind, "labels": labels, "series": clean, "unit": _text(_first(spec, "unit", "units", "suffix"), 20),
            "x_label": _text(_first(spec, "x_label", "xLabel", "x_title"), 60), "y_label": _text(_first(spec, "y_label", "yLabel", "y_title"), 60)}


def _norm_comparison(spec: dict) -> Optional[dict]:
    options = []
    for item in _items(spec, "options", "items", "choices", "columns", limit=6):
        if isinstance(item, dict):
            name = _text(_first(item, "name", "title", "label", "option"), 80)
            options.append({
                "name": name,
                "summary": _text(_first(item, "summary", "description", "text", "detail"), 400),
                "badge": _text(_first(item, "badge", "tag", "label_badge"), 40) or ("★" if _bool(_first(item, "recommended", "highlight", "best")) else ""),
                "highlight": _bool(_first(item, "recommended", "highlight", "best")),
                "pros": [t for t in (_text(p, 200) for p in _list(_first(item, "pros", "advantages", "strengths", "avantages"), 8)) if t],
                "cons": [t for t in (_text(p, 200) for p in _list(_first(item, "cons", "disadvantages", "weaknesses", "inconvenients"), 8)) if t],
                "points": [t for t in (_text(p, 200) for p in _list(_first(item, "points", "features", "facts", "details", "bullets"), 8)) if t],
            })
        elif _text(item, 80):
            options.append({"name": _text(item, 80), "summary": "", "badge": "", "highlight": False, "pros": [], "cons": [], "points": []})
    options = [o for o in options if o["name"]]
    if len(options) < 2:
        return None
    criteria = []
    for row in _items(spec, "criteria", "rows", "attributes", "features_table", limit=20):
        if isinstance(row, dict):
            label = _text(_first(row, "label", "criterion", "name", "feature", "title"), 80)
            values = _first(row, "values", "cells", "data")
            if isinstance(values, dict):
                values = [values.get(o["name"], "") for o in options]
            values = [_text(v, 160) for v in _list(values, len(options))]
        elif isinstance(row, list) and row:
            label, values = _text(row[0], 80), [_text(v, 160) for v in row[1: len(options) + 1]]
        else:
            continue
        if label and any(values):
            criteria.append({"label": label, "values": (values + [""] * len(options))[: len(options)]})
    if not any(o["summary"] or o["pros"] or o["cons"] or o["points"] for o in options) and not criteria:
        return None
    return {"options": options, "criteria": criteria}


def _norm_stats(spec: dict) -> Optional[dict]:
    items = []
    for item in _items(spec, "items", "stats", "figures", "metrics", "kpis", limit=12):
        if not isinstance(item, dict):
            continue
        value = _first(item, "value", "figure", "number", "amount", "count")
        entry = {"label": _text(_first(item, "label", "name", "title", "metric"), 100), "value": _text(value, 40),
                 "note": _text(_first(item, "note", "detail", "description", "text", "context"), 200),
                 "tone": _tone(_first(item, "tone", "status", "trend", "color"))}
        if entry["label"] and entry["value"]:
            items.append(entry)
    return {"items": items} if items else None


def _norm_cards(spec: dict) -> Optional[dict]:
    items = []
    for item in _items(spec, "items", "cards", "concepts", "sections", limit=12):
        if isinstance(item, dict):
            entry = {"title": _text(_first(item, "title", "name", "label", "heading"), 120),
                     "text": _text(_first(item, "text", "description", "detail", "content", "body", "summary"), 600),
                     "tag": _text(_first(item, "tag", "badge", "category", "label_tag"), 40),
                     "tone": _tone(_first(item, "tone", "status", "color")),
                     "points": [t for t in (_text(p, 200) for p in _list(_first(item, "points", "bullets", "items"), 6)) if t]}
        else:
            entry = {"title": _text(item, 120), "text": "", "tag": "", "tone": "", "points": []}
        if entry["title"]:
            items.append(entry)
    return {"items": items} if len(items) >= 2 else None


def _norm_table(spec: dict) -> Optional[dict]:
    columns = [_text(c, 80) for c in _list(_first(spec, "columns", "headers", "header"), 8)]
    rows = []
    for row in _items(spec, "rows", "data", "items", limit=60):
        if isinstance(row, dict):
            if not columns:
                columns = [_text(k, 80) for k in list(row.keys())[:8]]
            cells = [_text(row.get(c, row.get(c.lower(), "")), 300) for c in columns]
        elif isinstance(row, list):
            cells = [_text(c, 300) for c in row[:8]]
        else:
            continue
        if any(cells):
            rows.append(cells)
    if not rows:
        return None
    width = max(len(columns), max(len(r) for r in rows))
    if width < 2:
        return None
    columns = (columns + [""] * width)[:width]
    rows = [(r + [""] * width)[:width] for r in rows]
    return {"columns": columns, "rows": rows}


# ====================================================================== drawing the visual

CSS = """
.kv{--kv-good:#15803d;--kv-warn:#b45309;--kv-bad:#b91c1c;--kv-info:var(--owui-accent);display:grid;gap:.5rem;min-width:0}
:root[data-theme=dark] .kv{--kv-good:#4ade80;--kv-warn:#fbbf24;--kv-bad:#f87171}
.kv p{margin:0}.kv ul,.kv ol{margin:0}
.kv-muted{color:var(--owui-muted)}
.kv-small{font-size:.8125rem}
.kv-ico{width:1.05em;height:1.05em;flex:none;vertical-align:-.17em}
.kv-good{color:var(--kv-good)}.kv-warn{color:var(--kv-warn)}.kv-bad{color:var(--kv-bad)}.kv-info{color:var(--kv-info)}
.kv sup.kv-cite{font-size:.68em;color:var(--owui-muted);margin-inline-start:.08em}
.kv code{font-family:ui-monospace,monospace;font-size:.85em;background:var(--owui-surface);border-radius:.25rem;padding:0 .2rem}
.kv-summary{color:var(--owui-muted)}
.kv-sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
.kv-badge{display:inline-block;font-size:.72rem;line-height:1.3;padding:0 .4rem;border-radius:999px;border:1px solid var(--owui-border);color:var(--owui-muted);white-space:nowrap}
.kv-badge.kv-req{border-color:color-mix(in srgb,var(--kv-warn) 45%,transparent);color:var(--kv-warn)}
.kv-bar{height:.3rem;border-radius:999px;background:var(--owui-surface);overflow:hidden}
.kv-bar>span{display:block;height:100%;width:0;background:var(--kv-good);border-radius:inherit;transition:width .2s}
.kv-note{display:flex;gap:.35rem;align-items:flex-start;font-size:.8125rem;margin-top:.25rem}
.kv-steps-rail{display:flex;flex-wrap:wrap;gap:.25rem;align-items:center}
.kv-steps-rail button{min-width:1.75rem;height:1.75rem;padding:0 .35rem;border-radius:999px;font-size:.78rem;line-height:1}
.kv-steps-rail button[aria-current=step]{background:var(--owui-accent);border-color:var(--owui-accent);color:#fff}
.kv-steps-rail button.kv-seen{color:var(--kv-good);border-color:color-mix(in srgb,var(--kv-good) 50%,transparent)}
.kv-step-list{list-style:none;padding:0;display:grid;gap:.4rem}
.kv-step{display:grid;grid-template-columns:auto 1fr;gap:.25rem .6rem;align-items:start}
.kv-num{display:inline-grid;place-items:center;width:1.6rem;height:1.6rem;border-radius:999px;border:1px solid var(--owui-border);font-size:.8rem;background:var(--owui-surface)}
.kv-step.kv-seen .kv-num{color:var(--kv-good);border-color:color-mix(in srgb,var(--kv-good) 50%,transparent)}
.kv-step-title{font-weight:500;padding-top:.15rem}
.kv-step-body{grid-column:2;display:grid;gap:.15rem}
.kv-js .kv-step{padding:.5rem .6rem;border:1px solid var(--owui-border);border-radius:.5rem}
.kv-nav{display:flex;flex-wrap:wrap;gap:.4rem;align-items:center}
.kv-nav .kv-count{margin-inline-end:auto;color:var(--owui-muted);font-size:.8125rem}
.kv-check-list{list-style:none;padding:0;display:grid;gap:.15rem}
.kv-check-list label{display:flex;gap:.5rem;align-items:flex-start;margin:0;padding:.3rem .2rem;border-radius:.375rem;cursor:pointer}
.kv-check-list label:hover{background:var(--owui-surface)}
.kv-check-list input{margin-top:.2rem;width:1rem;height:1rem;flex:none;padding:0}
.kv-check-list .kv-done .kv-check-text{text-decoration:line-through;color:var(--owui-muted)}
.kv-check-head{display:grid;gap:.25rem}
.kv-timeline{list-style:none;padding:0;margin:0;display:grid;gap:0}
.kv-tl{position:relative;padding:0 0 .7rem 1.35rem}
.kv-tl::before{content:"";position:absolute;inset-inline-start:.38rem;top:.55rem;bottom:-.1rem;border-inline-start:2px solid var(--owui-border)}
.kv-tl:last-child::before{display:none}
.kv-tl-dot{position:absolute;inset-inline-start:0;top:.25rem;width:.8rem;height:.8rem;border-radius:999px;border:2px solid var(--owui-accent);background:var(--owui-background)}
.kv-tl.kv-st-done .kv-tl-dot{background:var(--kv-good);border-color:var(--kv-good)}
.kv-tl.kv-st-current .kv-tl-dot{background:var(--owui-accent);box-shadow:0 0 0 .2rem color-mix(in srgb,var(--owui-accent) 25%,transparent)}
.kv-tl.kv-st-upcoming .kv-tl-dot{border-color:var(--owui-muted)}
.kv-date{display:inline-flex;gap:.3rem;align-items:center;font-size:.78rem;color:var(--owui-muted)}
.kv-tl-title{font-weight:500}
.kv-grid{display:grid;gap:.5rem;grid-template-columns:repeat(auto-fit,minmax(11rem,1fr))}
.kv-grid.kv-wide{grid-template-columns:repeat(auto-fit,minmax(13.5rem,1fr))}
.kv-tile{border:1px solid var(--owui-border);border-radius:.5rem;padding:.55rem .65rem;display:grid;gap:.2rem;align-content:start;min-width:0}
.kv-tile.kv-t-good{border-inline-start:3px solid var(--kv-good)}.kv-tile.kv-t-warn{border-inline-start:3px solid var(--kv-warn)}
.kv-tile.kv-t-bad{border-inline-start:3px solid var(--kv-bad)}.kv-tile.kv-t-info{border-inline-start:3px solid var(--kv-info)}
.kv-tile.kv-hl{border-color:var(--owui-accent);box-shadow:inset 0 0 0 1px var(--owui-accent)}
.kv-value{font-size:1.35rem;line-height:1.2;font-weight:500;overflow-wrap:anywhere}
.kv-tile-head{display:flex;gap:.4rem;align-items:center;justify-content:space-between;flex-wrap:wrap}
.kv-tile-title{font-weight:500}
.kv-plist{list-style:none;padding:0;display:grid;gap:.15rem;font-size:.84rem}
.kv-plist li{display:flex;gap:.35rem;align-items:flex-start}
.kv-plist .kv-ico{margin-top:.12rem}
.kv-table-wrap{overflow-x:auto;min-width:0}
.kv-table-wrap table{font-size:.84rem}
.kv-table-wrap th{color:var(--owui-muted);font-weight:500;white-space:nowrap}
.kv-table-wrap tbody tr:nth-child(even){background:color-mix(in srgb,var(--owui-surface) 55%,transparent)}
.kv-fc svg{display:block;width:100%;height:auto;margin-inline:auto}
.kv-fc .kv-node{fill:var(--owui-surface);stroke:var(--owui-border);stroke-width:1.2}
.kv-fc .kv-node.kv-start{fill:color-mix(in srgb,var(--kv-good) 14%,var(--owui-background));stroke:var(--kv-good)}
.kv-fc .kv-node.kv-end{fill:color-mix(in srgb,var(--owui-accent) 14%,var(--owui-background));stroke:var(--owui-accent)}
.kv-fc .kv-node.kv-decision{fill:color-mix(in srgb,var(--kv-warn) 12%,var(--owui-background));stroke:var(--kv-warn)}
.kv-fc text{fill:var(--owui-text);font-size:13px;font-family:system-ui,sans-serif}
.kv-fc .kv-edge{fill:none;stroke:var(--owui-muted);stroke-width:1.4}
.kv-fc .kv-arrow{fill:var(--owui-muted)}
.kv-fc .kv-elabel rect{fill:var(--owui-background)}
.kv-fc .kv-elabel text{fill:var(--owui-muted);font-size:11.5px}
.kv-data summary{font-size:.8125rem;color:var(--owui-muted)}
.kv-ask{display:flex;flex-wrap:wrap;gap:.35rem;align-items:center}
.kv-ask button{display:inline-flex;gap:.35rem;align-items:center;border-radius:999px;font-size:.8125rem;padding:.2rem .6rem;text-align:start}
.kv-sources{display:flex;flex-wrap:wrap;gap:.2rem .6rem;font-size:.75rem;color:var(--owui-muted);border-top:1px solid var(--owui-border);padding-top:.35rem}
.kv-sources span{overflow-wrap:anywhere}
@media (max-width:30rem){.kv-grid,.kv-grid.kv-wide{grid-template-columns:1fr}.kv-value{font-size:1.2rem}}
"""


class Visual:
    """Builds the HTML of one visual from its normalized description."""

    def __init__(self, spec: dict, lang: str, sources: dict[int, str], interactive: bool, follow_ups: bool) -> None:
        self.spec = spec
        self.lang = lang
        self.t = strings_for(lang)
        self.sources = sources
        self.interactive = interactive
        self.follow_ups = follow_ups
        self.uid = "kv" + uuid.uuid4().hex[:10]
        self.scripts: list[str] = []
        self.libraries: list[str] = []

    def title(self) -> str:
        return self.spec.get("title") or self.t.get("t_" + self.spec["type"], "Visualization")

    def build(self) -> dict:
        kind = self.spec["type"]
        body = getattr(self, "_" + kind)()
        parts = [f"<style>{CSS}</style>"]
        direction = ' dir="rtl"' if self.lang in RTL else ""
        parts.append(f'<div class="kv kv-{kind}" id="{self.uid}" lang="{esc(self.lang)}"{direction}>')
        if self.spec.get("summary"):
            parts.append(f'<p class="kv-summary">{rich(self.spec["summary"])}</p>')
        parts.append(body)
        parts.append(self._followups())
        parts.append(self._sources())
        parts.append("</div>")
        if self.scripts and self.interactive:
            code = "".join(self.scripts).replace("</", "<\\/")
            parts.append(f"<script>(function(){{var root=document.getElementById({json.dumps(self.uid)});if(!root)return;{code}}})();</script>")
        return {"title": self.title()[:160], "html": "".join(parts), "libraries": self.libraries}

    # -------------------------------------------------------------- pieces shared by every type

    def _js(self, value: Any) -> str:
        return json.dumps(value, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")

    def _followups(self) -> str:
        questions = self.spec.get("followups") or []
        if not (questions and self.follow_ups and self.interactive):
            return ""
        buttons = "".join(f'<button type="button">{icon("ask")}<span>{esc(q)}</span></button>' for q in questions)
        self.scripts.append(
            "var ask=root.querySelector('.kv-ask');if(ask){ask.hidden=false;ask.querySelectorAll('button').forEach(function(b){"
            "b.addEventListener('click',function(){if(window.openwebui&&openwebui.sendMessage)openwebui.sendMessage(b.textContent.trim());});});}"
        )
        return f'<div class="kv-ask" hidden aria-label="{esc(self.t["ask"])}">{buttons}</div>'

    def _sources(self) -> str:
        numbers = [n for n in cited_numbers(self.spec) if n in self.sources]
        if not numbers:
            return ""
        entries = "".join(f"<span>[{n}] {esc(self.sources[n])}</span>" for n in numbers[:8])
        return f'<div class="kv-sources">{icon("source")}<span class="kv-sr">{esc(self.t["sources"])}</span>{entries}</div>'

    @staticmethod
    def _note(text: str, kind: str) -> str:
        if not text:
            return ""
        name, cls = ("tip", "kv-info") if kind == "tip" else ("warn", "kv-warn")
        return f'<p class="kv-note"><span class="{cls}">{icon(name)}</span><span>{rich(text)}</span></p>'

    # -------------------------------------------------------------- steps: an interactive guide

    def _steps(self) -> str:
        items = self.spec["items"]
        rows = []
        for i, step in enumerate(items):
            body = ""
            if step["text"] or step["tip"] or step["warning"]:
                text = "<p>" + rich(step["text"]) + "</p>" if step["text"] else ""
                body = (f'<div class="kv-step-body">{text}'
                        f'{self._note(step["tip"], "tip")}{self._note(step["warning"], "warn")}</div>')
            rows.append(f'<li class="kv-step"><span class="kv-num" aria-hidden="true">{i + 1}</span>'
                        f'<span class="kv-step-title">{rich(step["title"])}</span>{body}</li>')
        rail = "".join(f'<button type="button" aria-label="{esc(self.t["step"].replace("{n}", str(i + 1)).replace("{t}", str(len(items))))}">{i + 1}</button>'
                       for i in range(len(items)))
        nav = (f'<div class="kv-nav" hidden><span class="kv-count" aria-live="polite"></span>'
               f'<button type="button" data-kv="prev">{esc(self.t["back"])}</button>'
               f'<button type="button" data-kv="next">{esc(self.t["next"])}</button>'
               f'<button type="button" data-kv="all">{esc(self.t["all"])}</button></div>')
        if len(items) >= 3:
            self.scripts.append(
                "var steps=[].slice.call(root.querySelectorAll('.kv-step')),rail=root.querySelector('.kv-steps-rail'),"
                "dots=[].slice.call(rail.querySelectorAll('button')),nav=root.querySelector('.kv-nav'),count=nav.querySelector('.kv-count'),"
                "prev=nav.querySelector('[data-kv=prev]'),next=nav.querySelector('[data-kv=next]'),all=nav.querySelector('[data-kv=all]'),"
                f"T={self._js({'step': self.t['step'], 'all': self.t['all'], 'guided': self.t['guided']})},cur=0,showAll=false;"
                "function draw(){steps.forEach(function(s,i){s.hidden=!showAll&&i!==cur;s.classList.toggle('kv-seen',i<cur);});"
                "dots.forEach(function(d,i){d.setAttribute('aria-current',!showAll&&i===cur?'step':'false');d.classList.toggle('kv-seen',i<cur);});"
                "count.textContent=showAll?'':T.step.replace('{n}',cur+1).replace('{t}',steps.length);prev.hidden=next.hidden=showAll;"
                "prev.disabled=cur===0;next.disabled=cur===steps.length-1;all.textContent=showAll?T.guided:T.all;}"
                "function go(i){cur=Math.max(0,Math.min(steps.length-1,i));showAll=false;draw();}"
                "prev.addEventListener('click',function(){go(cur-1);});next.addEventListener('click',function(){go(cur+1);});"
                "all.addEventListener('click',function(){showAll=!showAll;draw();});"
                "dots.forEach(function(d,i){d.addEventListener('click',function(){go(i);});});"
                "root.addEventListener('keydown',function(e){if(showAll||e.target.tagName==='INPUT')return;"
                "var rtl=getComputedStyle(root).direction==='rtl';if(e.key===(rtl?'ArrowLeft':'ArrowRight')){go(cur+1);e.preventDefault();}"
                "else if(e.key===(rtl?'ArrowRight':'ArrowLeft')){go(cur-1);e.preventDefault();}});"
                "root.classList.add('kv-js');rail.hidden=false;nav.hidden=false;draw();"
            )
        return (f'<div class="kv-steps-rail" hidden role="group" aria-label="{esc(self.t["t_steps"])}">{rail}</div>'
                f'<ol class="kv-step-list">{"".join(rows)}</ol>{nav if len(items) >= 3 else ""}')

    # -------------------------------------------------------------- checklist

    def _checklist(self) -> str:
        items = self.spec["items"]
        rows = []
        for item in items:
            badge = ""
            if item["required"] is True:
                badge = f' <span class="kv-badge kv-req">{esc(self.t["required"])}</span>'
            elif item["required"] is False:
                badge = f' <span class="kv-badge">{esc(self.t["optional"])}</span>'
            detail = f'<br><span class="kv-muted kv-small">{rich(item["detail"])}</span>' if item["detail"] else ""
            checked = " checked" if item["done"] else ""
            done = ' class="kv-done"' if item["done"] else ""
            rows.append(f'<li{done}><label><input type="checkbox"{checked}><span><span class="kv-check-text">{rich(item["text"])}</span>{badge}{detail}</span></label></li>')
        initial = sum(1 for i in items if i["done"])
        self.scripts.append(
            f"var T={self._js(self.t['done'])},boxes=[].slice.call(root.querySelectorAll('.kv-check-list input')),"
            "label=root.querySelector('.kv-check-head .kv-count'),bar=root.querySelector('.kv-check-head .kv-bar>span');"
            "function sync(){var n=0;boxes.forEach(function(b){if(b.checked)n++;b.closest('li').classList.toggle('kv-done',b.checked);});"
            "label.textContent=T.replace('{d}',n).replace('{t}',boxes.length);bar.style.width=(100*n/boxes.length)+'%';}"
            "boxes.forEach(function(b){b.addEventListener('change',sync);});sync();"
        )
        count = esc(self.t["done"].replace("{d}", str(initial)).replace("{t}", str(len(items))))
        width = round(100 * initial / len(items))
        return (f'<div class="kv-check-head"><span class="kv-count kv-muted kv-small" aria-live="polite">{count}</span>'
                f'<div class="kv-bar" aria-hidden="true"><span style="width:{width}%"></span></div></div>'
                f'<ul class="kv-check-list">{"".join(rows)}</ul>')

    # -------------------------------------------------------------- timeline

    def _timeline(self) -> str:
        rows = []
        for item in self.spec["items"]:
            status = f" kv-st-{item['status']}" if item["status"] else ""
            date = f'<div class="kv-date">{icon("calendar")}<span>{rich(item["date"])}</span></div>' if item["date"] else ""
            title = f'<div class="kv-tl-title">{rich(item["title"])}</div>' if item["title"] else ""
            text = f'<div class="kv-muted kv-small">{rich(item["text"])}</div>' if item["text"] else ""
            rows.append(f'<li class="kv-tl{status}"><span class="kv-tl-dot" aria-hidden="true"></span>{date}{title}{text}</li>')
        return f'<ol class="kv-timeline">{"".join(rows)}</ol>'

    # -------------------------------------------------------------- key figures and cards

    def _stats(self) -> str:
        tiles = []
        for item in self.spec["items"]:
            tone = f" kv-t-{item['tone']}" if item["tone"] else ""
            note = f'<div class="kv-muted kv-small">{rich(item["note"])}</div>' if item["note"] else ""
            tiles.append(f'<div class="kv-tile{tone}"><div class="kv-muted kv-small">{rich(item["label"])}</div>'
                         f'<div class="kv-value">{rich(item["value"])}</div>{note}</div>')
        return f'<div class="kv-grid">{"".join(tiles)}</div>'

    def _cards(self) -> str:
        tiles = []
        for item in self.spec["items"]:
            tone = f" kv-t-{item['tone']}" if item["tone"] else ""
            tag = f'<span class="kv-badge">{esc(item["tag"])}</span>' if item["tag"] else ""
            text = f'<p class="kv-small">{rich(item["text"])}</p>' if item["text"] else ""
            points = ""
            if item["points"]:
                points = '<ul class="kv-plist">' + "".join(f'<li><span class="kv-muted">{icon("check")}</span><span>{rich(p)}</span></li>'
                                                           for p in item["points"]) + "</ul>"
            tiles.append(f'<div class="kv-tile{tone}"><div class="kv-tile-head"><span class="kv-tile-title">{rich(item["title"])}</span>{tag}</div>{text}{points}</div>')
        return f'<div class="kv-grid kv-wide">{"".join(tiles)}</div>'

    # -------------------------------------------------------------- comparison

    def _comparison(self) -> str:
        options = self.spec["options"]
        cards = []
        for option in options:
            badge = f'<span class="kv-badge">{esc(option["badge"])}</span>' if option["badge"] else ""
            summary = f'<p class="kv-small">{rich(option["summary"])}</p>' if option["summary"] else ""
            lists = ""
            for key, name, cls, label in (("points", "check", "kv-muted", ""), ("pros", "check", "kv-good", self.t["pros"]),
                                          ("cons", "x", "kv-bad", self.t["cons"])):
                if option[key]:
                    hidden = f'<span class="kv-sr">{esc(label)}: </span>' if label else ""
                    lists += f'<ul class="kv-plist" aria-label="{esc(label or option["name"])}">' + "".join(
                        f'<li><span class="{cls}">{icon(name)}</span><span>{hidden}{rich(p)}</span></li>' for p in option[key]) + "</ul>"
            highlight = " kv-hl" if option["highlight"] else ""
            cards.append(f'<div class="kv-tile{highlight}"><div class="kv-tile-head"><span class="kv-tile-title">{rich(option["name"])}</span>{badge}</div>'
                         f'{summary}{lists}</div>')
        out = f'<div class="kv-grid kv-wide">{"".join(cards)}</div>'
        if self.spec["criteria"]:
            head = "<th></th>" + "".join(f"<th>{rich(o['name'])}</th>" for o in options)
            body = "".join("<tr><th scope=\"row\">" + rich(row["label"]) + "</th>" + "".join(f"<td>{rich(v)}</td>" for v in row["values"]) + "</tr>"
                           for row in self.spec["criteria"])
            out += f'<div class="kv-table-wrap"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'
        return out

    # -------------------------------------------------------------- table

    def _table(self) -> str:
        columns = self.spec["columns"]
        head = "".join(f'<th scope="col">{rich(c)}</th>' for c in columns) if any(columns) else ""
        body = "".join("<tr>" + "".join(f"<td>{rich(c)}</td>" for c in row) + "</tr>" for row in self.spec["rows"])
        return f'<div class="kv-table-wrap"><table>{f"<thead><tr>{head}</tr></thead>" if head else ""}<tbody>{body}</tbody></table></div>'

    # -------------------------------------------------------------- chart (Chart.js, bundled by Open WebUI)

    def _chart(self) -> str:
        spec = self.spec
        unit = spec["unit"]
        self.libraries = ["chartjs"]

        def cell(v: Optional[float]) -> str:
            return "–" if v is None else esc(_number_text(v) + (f" {unit}" if unit else ""))

        head = "<th></th>" + "".join(f"<th>{esc(s['name'] or self.t['data'])}</th>" for s in spec["series"])
        rows = "".join(f"<tr><th scope=\"row\">{esc(label)}</th>" + "".join(f"<td>{cell(s['values'][i])}</td>" for s in spec["series"]) + "</tr>"
                       for i, label in enumerate(spec["labels"]))
        data = {"kind": spec["chart"], "labels": spec["labels"], "series": spec["series"], "unit": unit,
                "x": spec["x_label"], "y": spec["y_label"]}
        self.scripts.append(
            f"var d={self._js(data)};if(!window.Chart)return;var css=getComputedStyle(document.documentElement);"
            "var pal=['#3b82f6','#10b981','#f59e0b','#ef4444','#8b5cf6','#06b6d4','#ec4899','#84cc16'];"
            "var round=d.kind==='pie'||d.kind==='doughnut',h=d.kind==='hbar',lang=root.lang||undefined;"
            "function fmt(v){return(typeof v==='number'?v.toLocaleString(lang):v)+(d.unit?' '+d.unit:'');}"
            "var sets=d.series.map(function(s,i){var c=pal[i%pal.length];return{label:s.name,data:s.values,"
            "backgroundColor:round?d.labels.map(function(_,j){return pal[j%pal.length];}):(d.kind==='line'?c+'26':c+'d9'),"
            "borderColor:round?(css.getPropertyValue('--owui-background').trim()||'#fff'):c,borderWidth:round?2:(d.kind==='line'?2:0),"
            "borderRadius:d.kind==='line'||round?0:4,tension:.3,fill:d.kind==='line'&&d.series.length===1,pointRadius:3,spanGaps:true};});"
            "var axis={beginAtZero:true,ticks:{callback:function(v){return fmt(v);}},title:{display:!!d.y,text:d.y}};"
            "var cat={title:{display:!!d.x,text:d.x}};"
            "var scales=round?{}:(h?{x:axis,y:cat}:{x:cat,y:axis});"
            "var rm=window.openwebui&&openwebui.context&&openwebui.context.reducedMotion;"
            "new Chart(root.querySelector('canvas'),{type:h?'bar':d.kind,data:{labels:d.labels,datasets:sets},options:{responsive:true,"
            "maintainAspectRatio:false,indexAxis:h?'y':'x',animation:rm?false:{duration:350},scales:scales,plugins:{legend:{display:round||d.series.length>1,"
            "position:'bottom'},tooltip:{callbacks:{label:function(c){var v=round?c.parsed:(h?c.parsed.x:c.parsed.y);"
            "return(c.dataset.label?c.dataset.label+': ':(round?c.label+': ':''))+fmt(v);}}}}}});"
            "var t=root.querySelector('.kv-data');if(t)t.open=false;"
        )
        height = "17rem" if spec["chart"] in ("pie", "doughnut") else ("max(13rem," + str(round(len(spec["labels"]) * 1.7, 1)) + "rem)" if spec["chart"] == "hbar" else "15rem")
        label = esc(self.title())
        return (f'<div class="chart-container" style="height:{height}"><canvas role="img" aria-label="{label}"></canvas></div>'
                f'<details class="kv-data" open><summary>{esc(self.t["data"])}</summary><div class="kv-table-wrap"><table>'
                f'<thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table></div></details>')

    # -------------------------------------------------------------- flowchart (laid out here, drawn as SVG)

    def _flowchart(self) -> str:
        nodes = self.spec["nodes"]
        edges = self.spec["edges"]
        layout = layout_flowchart(nodes, edges)
        svg = draw_flowchart(layout, self.title())
        # The same chart in words, for screen readers and for anyone who prefers to read it
        names = {n["id"]: n["label"] for n in nodes}
        lines = []
        for node in nodes:
            outs = [e for e in edges if e["from"] == node["id"]]
            if outs:
                targets = "; ".join((f"{e['label']}: " if e["label"] else "") + names[e["to"]] for e in outs)
                lines.append(f"<li>{esc(node['label'])} → {esc(targets)}</li>")
            else:
                lines.append(f"<li>{esc(node['label'])}</li>")
        return f'<div class="kv-fc">{svg}</div><details class="kv-data"><summary>{esc(self.t["text"])}</summary><ol class="kv-small">{"".join(lines)}</ol></details>'


# ---------------------------------------------------------------------- flowchart layout

FC_W = 176
FC_DW = 196
FC_GAP_X = 30
FC_GAP_Y = 46
FC_LINE = 16
FC_CHARS = 22


def _visual_len(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text)


def wrap_label(text: str, width: int = FC_CHARS, max_lines: int = 4) -> list[str]:
    words = text.split()
    if not words:
        return [""]
    lines: list[str] = []
    current = ""
    for word in words:
        while _visual_len(word) > width:
            # A very long word, or text without spaces (Chinese): cut it
            cut = width
            while _visual_len(word[:cut]) > width:
                cut -= 1
            if current:
                lines.append(current)
                current = ""
            lines.append(word[:cut])
            word = word[cut:]
        candidate = f"{current} {word}".strip()
        if _visual_len(candidate) <= width:
            current = candidate
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1][: max(1, width - 1)].rstrip() + "…"
    return lines


def layout_flowchart(nodes: list[dict], edges: list[dict]) -> dict:
    """Layered layout, top to bottom: ranks by longest path (loops ignored), order within a rank by the position of the parents."""
    order = {n["id"]: i for i, n in enumerate(nodes)}
    children: dict[str, list[str]] = {n["id"]: [] for n in nodes}
    for e in edges:
        children[e["from"]].append(e["to"])
    # Edges that close a loop are drawn on the side and ignored for ranking
    back: set[tuple[str, str]] = set()
    state: dict[str, int] = {}

    def visit(v: str) -> None:
        state[v] = 1
        for w in children[v]:
            if state.get(w) == 1:
                back.add((v, w))
            elif w not in state:
                visit(w)
        state[v] = 2

    incoming = {n["id"]: 0 for n in nodes}
    for e in edges:
        incoming[e["to"]] += 1
    roots = [n["id"] for n in nodes if n["kind"] == "start"] + [n["id"] for n in nodes if incoming[n["id"]] == 0 and n["kind"] != "start"]
    for r in roots + [n["id"] for n in nodes]:
        if r not in state:
            visit(r)
    forward = [(e["from"], e["to"]) for e in edges if (e["from"], e["to"]) not in back]
    rank = {n["id"]: 0 for n in nodes}
    indeg = {n["id"]: 0 for n in nodes}
    for a, b in forward:
        indeg[b] += 1
    queue = [n["id"] for n in nodes if indeg[n["id"]] == 0]
    while queue:
        v = queue.pop(0)
        for a, b in forward:
            if a == v:
                rank[b] = max(rank[b], rank[v] + 1)
                indeg[b] -= 1
                if indeg[b] == 0:
                    queue.append(b)
    levels: dict[int, list[str]] = {}
    for n in nodes:
        levels.setdefault(rank[n["id"]], []).append(n["id"])
    # One sweep down: sort each rank by the mean position of its parents
    position: dict[str, float] = {}
    for r in sorted(levels):
        row = levels[r]
        if r > 0:
            def key(v: str) -> tuple:
                parents = [position[a] for a, b in forward if b == v and a in position]
                return (sum(parents) / len(parents) if parents else 1e9, order[v])
            row.sort(key=key)
        for i, v in enumerate(row):
            position[v] = i - (len(row) - 1) / 2
    labels = {n["id"]: wrap_label(n["label"], FC_CHARS - (3 if n["kind"] == "decision" else 0)) for n in nodes}
    kinds = {n["id"]: n["kind"] for n in nodes}
    size: dict[str, tuple[int, int]] = {}
    for v in labels:
        lines = len(labels[v])
        if kinds[v] == "decision":
            size[v] = (FC_DW, lines * FC_LINE + 40)
        else:
            size[v] = (FC_W, max(38, lines * FC_LINE + 18))
    widest = max(len(row) for row in levels.values())
    col = FC_DW + FC_GAP_X
    back_count = len([e for e in edges if (e["from"], e["to"]) in back])
    width = widest * col - FC_GAP_X + 16 + (22 + 14 * back_count if back_count else 0)
    center = (widest * col - FC_GAP_X) / 2 + 8
    y = 8
    boxes: dict[str, dict] = {}
    for r in sorted(levels):
        row = levels[r]
        height = max(size[v][1] for v in row)
        for v in row:
            w, h = size[v]
            cx = center + position[v] * col
            boxes[v] = {"x": cx - w / 2, "y": y + (height - h) / 2, "w": w, "h": h, "cx": cx, "lines": labels[v], "kind": kinds[v]}
        y += height + FC_GAP_Y
    return {"width": width, "height": y - FC_GAP_Y + 8, "boxes": boxes, "edges": edges, "back": back,
            "right": widest * col - FC_GAP_X + 8}


def _f(v: float) -> str:
    return f"{v:.1f}".rstrip("0").rstrip(".")


def draw_flowchart(layout: dict, title: str) -> str:
    boxes = layout["boxes"]
    shapes = []
    for v, b in boxes.items():
        x, y, w, h, kind = b["x"], b["y"], b["w"], b["h"], b["kind"]
        if kind == "decision":
            cx, cy = x + w / 2, y + h / 2
            shape = f'<polygon class="kv-node kv-decision" points="{_f(cx)},{_f(y)} {_f(x + w)},{_f(cy)} {_f(cx)},{_f(y + h)} {_f(x)},{_f(cy)}"/>'
        else:
            radius = h / 2 if kind in ("start", "end") else 8
            shape = f'<rect class="kv-node kv-{kind}" x="{_f(x)}" y="{_f(y)}" width="{_f(w)}" height="{_f(h)}" rx="{_f(radius)}"/>'
        lines = b["lines"]
        top = y + h / 2 - (len(lines) - 1) * FC_LINE / 2 + 4.5
        spans = "".join(f'<tspan x="{_f(x + w / 2)}" y="{_f(top + i * FC_LINE)}">{esc(line)}</tspan>' for i, line in enumerate(lines))
        shapes.append(f'{shape}<text text-anchor="middle">{spans}</text>')
    paths = []
    labels = []
    lane = 0
    for e in layout["edges"]:
        a, b = boxes[e["from"]], boxes[e["to"]]
        if (e["from"], e["to"]) in layout["back"] or b["y"] <= a["y"]:
            # A loop back up: leave on the right, run up the margin, come back in from the right
            lane += 1
            xr = layout["right"] + 6 + lane * 14
            sy, ty = a["y"] + a["h"] / 2, b["y"] + b["h"] / 2
            sx, tx = a["x"] + a["w"], b["x"] + b["w"]
            paths.append(f'<path class="kv-edge" d="M{_f(sx)},{_f(sy)} H{_f(xr)} V{_f(ty)} H{_f(tx + 6)}"/>')
            paths.append(f'<polygon class="kv-arrow" points="{_f(tx)},{_f(ty)} {_f(tx + 7)},{_f(ty - 4)} {_f(tx + 7)},{_f(ty + 4)}"/>')
            lx, ly = xr, (sy + ty) / 2
        else:
            sx, sy = a["cx"], a["y"] + a["h"]
            tx, ty = b["cx"], b["y"]
            if a["kind"] == "decision" and abs(tx - sx) > 4:
                # Leave a decision from its left or right corner toward the branch
                sx = a["x"] + (a["w"] if tx > sx else 0)
                sy = a["y"] + a["h"] / 2
                d = f"M{_f(sx)},{_f(sy)} H{_f(tx)} V{_f(ty - 6)}"
                lx, ly = (sx + tx) / 2, sy - 7
            else:
                mid = (sy + ty) / 2
                d = f"M{_f(sx)},{_f(sy)} C{_f(sx)},{_f(mid)} {_f(tx)},{_f(mid)} {_f(tx)},{_f(ty - 6)}"
                lx, ly = (sx + tx) / 2 + (10 if abs(tx - sx) < 4 else 0), mid
            paths.append(f'<path class="kv-edge" d="{d}"/>')
            paths.append(f'<polygon class="kv-arrow" points="{_f(tx)},{_f(ty)} {_f(tx - 4)},{_f(ty - 7)} {_f(tx + 4)},{_f(ty - 7)}"/>')
        if e["label"]:
            text = e["label"][:24]
            w = _visual_len(text) * 6.6 + 10
            anchor_x = lx if not (abs(lx - a["cx"]) < 4) else lx + w / 2 - 4
            labels.append(f'<g class="kv-elabel"><rect x="{_f(anchor_x - w / 2)}" y="{_f(ly - 9)}" width="{_f(w)}" height="17" rx="4"/>'
                          f'<text x="{_f(anchor_x)}" y="{_f(ly + 4)}" text-anchor="middle">{esc(text)}</text></g>')
    width, height = layout["width"], layout["height"]
    return (f'<svg viewBox="0 0 {_f(width)} {_f(height)}" style="max-width:{_f(width)}px" role="img" aria-label="{esc(title)}" '
            f'xmlns="http://www.w3.org/2000/svg">{"".join(paths)}{"".join(shapes)}{"".join(labels)}</svg>')


def render(spec: dict, lang: str, sources: dict[int, str], interactive: bool = True, follow_ups: bool = True) -> Optional[dict]:
    """The arguments of a render_visualization call for one normalized visual, or None if it would not fit."""
    result = Visual(spec, lang, sources, interactive, follow_ups).build()
    if len(result["html"].encode("utf-8")) > MAX_HTML_BYTES or not result["title"].strip():
        return None
    return result


# ====================================================================== hiding the block while the answer streams

OPENER_RE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})[ \t]*(" + "|".join(FENCE_NAMES) + r")(?![\w-])[^`\n]*$", re.I)
FENCE_RE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")


class FenceStripper:
    """Takes the text of an answer piece by piece, gives back what to show, and keeps aside the ```visual blocks."""

    def __init__(self) -> None:
        self.pending = ""
        self.line = ""  # what has been shown of the current line
        self.capturing = False
        self.fence = ""
        self.capture: list[str] = []
        self.blocks: list[str] = []
        self.code_fence = ""  # inside an ordinary code block, nothing is ever hidden
        self.opened = False

    @staticmethod
    def _maybe_opener(line: str) -> bool:
        """Whether an unfinished line could still become a ```visual opening line."""
        if len(line) <= 3 and line.strip(" \t") == "":
            return True
        m = re.fullmatch(r"[ \t]{0,3}(`+|~+)([ \t]*)([A-Za-z_-]*)([^`\n]*)", line)
        if not m:
            return False
        if len(m.group(1)) < 3:
            return m.group(2) == "" and m.group(3) == "" and m.group(4) == ""
        word = m.group(3).lower()
        if m.group(4):
            # Something follows the word ("```visual json"): only a full name can still open a block
            return word in FENCE_NAMES
        return word == "" or any(name.startswith(word) or word.startswith(name) for name in FENCE_NAMES)

    def _close(self) -> None:
        block = "".join(self.capture).strip()
        if block:
            self.blocks.append(block)
        self.capture = []
        self.capturing = False

    def _track_code(self, line: str) -> None:
        m = FENCE_RE.match(line)
        if not m:
            return
        if not self.code_fence:
            self.code_fence = m.group(1)
        elif m.group(1)[0] == self.code_fence[0] and len(m.group(1)) >= len(self.code_fence) and line.strip(" \t") == m.group(1):
            self.code_fence = ""

    def feed(self, chunk: str) -> str:
        buf = self.pending + (chunk or "")
        self.pending = ""
        out: list[str] = []
        while buf:
            nl = buf.find("\n")
            line, complete = (buf, False) if nl == -1 else (buf[:nl], True)
            if self.capturing:
                if not complete:
                    self.pending = line
                    break
                stripped = line.strip(" \t")
                if stripped and stripped == stripped[0] * len(stripped) and stripped[0] == self.fence[0] and len(stripped) >= len(self.fence):
                    self._close()
                elif sum(len(c) for c in self.capture) < MAX_BLOCK_CHARS:
                    self.capture.append(line + "\n")
                buf = buf[nl + 1:]
                continue
            at_start = self.line == ""
            if at_start and not self.code_fence:
                if complete:
                    m = OPENER_RE.match(line)
                    if m:
                        self.capturing, self.fence, self.opened = True, m.group(1), True
                        buf = buf[nl + 1:]
                        continue
                elif self._maybe_opener(line):
                    self.pending = line
                    break
            if complete:
                out.append(line + "\n")
                self._track_code(self.line + line)
                self.line = ""
                buf = buf[nl + 1:]
            else:
                out.append(line)
                self.line += line
                break
        return "".join(out)

    def finish(self) -> str:
        """End of the answer: an unclosed block still counts; any text held back goes out."""
        rest = self.pending
        self.pending = ""
        if self.capturing:
            if rest.strip(" \t") and not (rest.strip(" \t") and set(rest.strip(" \t")) <= {"`", "~"}):
                self.capture.append(rest)
            self._close()
            return ""
        if rest:
            m = OPENER_RE.match(rest) if self.line == "" and not self.code_fence else None
            if m:
                return ""
        return rest


def split_answer(text: str) -> tuple[str, list[str]]:
    """The text of a whole answer without its ```visual blocks, and the blocks."""
    stripper = FenceStripper()
    visible = stripper.feed(text) + stripper.finish()
    return visible, stripper.blocks


def tidy(text: str) -> str:
    """Spacing left behind where a block was taken out."""
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.rstrip() + ("\n" if text.endswith("\n") and text.strip() else "")


# ====================================================================== what the model is told

TYPE_LINES = {
    "steps": 'steps: a procedure or how-to -> "items":[{"title","text"?,"tip"?,"warning"?}]',
    "checklist": 'checklist: documents, requirements or tasks -> "items":[{"text","detail"?,"required"?:true|false}]',
    "timeline": 'timeline: dates, deadlines or phases -> "items":[{"date","title","text"?,"status"?:"done"|"current"|"upcoming"}]',
    "flowchart": 'flowchart: a decision or branching process -> "nodes":[{"id","label","kind":"start"|"step"|"decision"|"end"}],"edges":[{"from","to","label"?}]',
    "chart": 'chart: numbers to compare or a trend -> "chart":"bar"|"hbar"|"line"|"pie"|"doughnut","labels":[...],"series":[{"name","values":[numbers]}],"unit"?',
    "comparison": 'comparison: options side by side -> "options":[{"name","summary"?,"pros"?:[],"cons"?:[],"badge"?}],"criteria"?:[{"label","values":[one per option]}]',
    "stats": 'stats: a few key figures -> "items":[{"label","value","note"?,"tone"?:"good"|"warn"|"bad"}]',
    "cards": 'cards: a few related concepts, services or contacts -> "items":[{"title","text","tag"?}]',
    "table": 'table: structured facts in several columns -> "columns":[...],"rows":[[...]]',
}

WHEN = {
    "auto": "Add it only when it makes the answer clearer: a procedure, requirements, dates or deadlines, a decision, numbers or options to compare, "
            "key figures. Write no block for greetings, one-line facts, simple definitions, or when the sources do not contain enough.",
    "always": "Add one to every substantive answer; skip it only for greetings and one-line facts.",
    "requested": "The user asked for a visual: add one that fits the question.",
}

RULES = """<knowledge_visuals>
You can attach ONE visual summary to your answer; the chat draws it as an interactive card below your text.
{when}
Format: after your complete written answer, add a fenced block with the language `visual` holding one JSON object, for example:
```visual
{"type":"steps","title":"Short title","lang":"{lang}","items":[{"title":"First action","text":"Detail [1]"}]}
```
Types (choose the one that fits the content; never force one):
{types}
Rules:
- Valid JSON only: double quotes, no comments. Short labels; details go in "text".
- Use only facts from your answer and the provided sources; never invent dates, numbers, names or links. Keep citation markers such as [1] in text fields.
- Same language as your answer; set "lang" to its code.
- Your written answer stays complete without the visual. Never mention the block, JSON or the word "visual".
- Optional "followups": up to 3 short questions the user could ask next.{extra}
</knowledge_visuals>"""


def build_rules(mode: str, types: list[str], lang: str, extra: str = "") -> str:
    lines = "\n".join("- " + TYPE_LINES[t] for t in types if t in TYPE_LINES)
    extra = ("\n- " + extra.strip()) if extra and extra.strip() else ""
    return (RULES.replace("{when}", WHEN.get(mode, WHEN["auto"])).replace("{lang}", lang).replace("{types}", lines)
            .replace("{extra}", extra))


def classify(text: str) -> str:
    """skip, auto or requested: whether a message needs nothing, may get a visual, or asks for one. Pure, so it is easy to test."""
    folded = _fold(text).strip()
    if not folded:
        return "skip"
    if PLAIN.search(folded):
        return "skip"
    words = _words(folded)
    if not words:
        return "skip"
    if len(words) <= 8 and all(w in SMALLTALK or w in FILLER for w in words) and any(w in SMALLTALK for w in words):
        return "skip"
    if WANTS_VISUAL.search(folded):
        return "requested"
    if len(words) <= 2 and "?" not in folded:
        return "skip"
    return "auto"


# ====================================================================== the filter


def _new_id(prefix: str) -> str:
    return f"{prefix}{uuid.uuid4().hex[:24]}"


def source_names(sources: Any) -> dict[int, str]:
    """Citation numbers as Open WebUI gives them to the model (one per distinct source, in order), with a readable name for each."""
    numbers: dict[str, int] = {}
    names: dict[int, str] = {}
    if not isinstance(sources, list):
        return names
    for source in sources:
        if not isinstance(source, dict):
            continue
        documents = source.get("document") or []
        metadata = source.get("metadata") or []
        info = source.get("source") if isinstance(source.get("source"), dict) else {}
        for _, meta in zip(documents, metadata):
            meta = meta if isinstance(meta, dict) else {}
            key = meta.get("source") or info.get("id") or "N/A"
            if key not in numbers:
                numbers[key] = len(numbers) + 1
                name = meta.get("name") or meta.get("title") or info.get("name") or str(key)
                page = meta.get("page")
                label = _text(name, 80)
                if isinstance(page, int):
                    label += f" p.{page + 1}"
                names[numbers[key]] = label
    return names


class Filter:
    class Valves(BaseModel):
        priority: int = Field(default=0, description="Order among filters; lower runs first.")
        enabled: bool = Field(default=True, description="Turn Knowledge Visuals off without uninstalling it.")
        visuals: Literal["auto", "always"] = Field(
            default="auto",
            description="auto: the model adds a visual when it makes the answer clearer (procedures, requirements, dates, decisions, numbers, options). always: on every substantive answer.",
        )
        legacy_only: bool = Field(
            default=True,
            description="Act only for models whose Function Calling is set to Legacy. Turn off to also serve Native models that do not have the built-in Visualizations tool switched on.",
        )
        require_knowledge: bool = Field(
            default=False,
            description="Act only when the model has knowledge attached, or the chat has files. Leave off when you attach the filter only to your knowledge-base models.",
        )
        types: str = Field(
            default=",".join(TYPES),
            description="Visual types the model may use, comma separated: " + ", ".join(TYPES) + ".",
        )
        max_visuals: int = Field(default=1, ge=1, le=3, description="How many visuals one answer may show.")
        placement: Literal["after", "before"] = Field(default="after", description="Show the visual after the written answer, or before it.")
        interactive: bool = Field(default=True, description="Interactive visuals: step-by-step navigation, ticking checklists, charts. Off gives static visuals without scripts.")
        follow_ups: bool = Field(default=True, description="Let a visual offer up to three follow-up questions as buttons (the person confirms before anything is sent).")
        show_status: bool = Field(default=True, description="Show a short status line while the visual is being written, hidden once it is ready.")
        skip_phrases: str = Field(default="", description="Extra messages to leave alone, comma separated, compared without case or accents.")
        extra_instructions: str = Field(default="", description="Your own extra rule for the model about visuals, added to its instructions (optional).")

    class UserValves(BaseModel):
        enabled: bool = Field(default=True, description="Show visuals in my answers.")
        visuals: Literal["default", "auto", "always"] = Field(default="default", description="default follows the administrator's setting.")

    def __init__(self) -> None:
        self.valves = self.Valves()
        # One state per answer being written: what was hidden while it streamed
        self._streams: dict[str, dict] = {}

    # ---------------------------------------------------------- helpers

    @staticmethod
    def _user_valves(user: Optional[dict]) -> "Filter.UserValves":
        raw = (user or {}).get("valves")
        if isinstance(raw, Filter.UserValves):
            return raw
        if isinstance(raw, BaseModel):
            raw = raw.model_dump()
        try:
            return Filter.UserValves(**(raw if isinstance(raw, dict) else {}))
        except Exception:
            return Filter.UserValves()

    def _types(self) -> list[str]:
        wanted = [TYPE_ALIASES.get(_fold(t).strip(), "") for t in self.valves.types.split(",")]
        types = [t for t in TYPES if t in wanted]
        return types or list(TYPES)

    @staticmethod
    def _last_user_text(messages: list) -> str:
        for message in reversed(messages or []):
            if isinstance(message, dict) and message.get("role") == "user":
                content = message.get("content")
                if isinstance(content, str):
                    return content
                if isinstance(content, list):
                    return " ".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text")
                return ""
        return ""

    @staticmethod
    def _function_calling(model: Optional[dict], metadata: Optional[dict]) -> str:
        params = (metadata or {}).get("params") or {}
        value = params.get("function_calling") or (((model or {}).get("info") or {}).get("params") or {}).get("function_calling")
        return str(value or "native")

    @staticmethod
    def _native_visualization(model: Optional[dict]) -> bool:
        meta = ((model or {}).get("info") or {}).get("meta") or {}
        return bool((meta.get("builtinTools") or {}).get("visualizations", False)) and (meta.get("capabilities") or {}).get("builtin_tools", True) is not False

    @staticmethod
    def _has_knowledge(body: dict, model: Optional[dict], metadata: Optional[dict]) -> bool:
        meta = ((model or {}).get("info") or {}).get("meta") or {}
        return bool(meta.get("knowledge") or (metadata or {}).get("files") or body.get("files"))

    @staticmethod
    def _key(metadata: Optional[dict]) -> Optional[str]:
        metadata = metadata or {}
        key = metadata.get("message_id") or metadata.get("chat_id")
        return str(key) if key else None

    def _evict(self) -> None:
        now = time.monotonic()
        for key in [k for k, v in self._streams.items() if now - v["at"] > 1800]:
            self._streams.pop(key, None)
        while len(self._streams) > 500:
            self._streams.pop(next(iter(self._streams)))

    def _skip_phrase(self, text: str) -> bool:
        wanted = [_fold(p).strip() for p in self.valves.skip_phrases.split(",") if p.strip()]
        plain = re.sub(r"\s+", " ", re.sub(r"[^\w' ]+", " ", _fold(text))).strip()
        return bool(wanted) and plain in wanted

    @staticmethod
    def _inject(body: dict, text: str) -> None:
        messages = body.get("messages")
        if not isinstance(messages, list):
            return
        for message in messages:
            if isinstance(message, dict) and message.get("role") == "system":
                content = message.get("content")
                if isinstance(content, str):
                    if MARKER in content:
                        start = content.index(MARKER)
                        end = content.find(MARKER_END, start)
                        content = (content[:start] + (content[end + len(MARKER_END):] if end != -1 else "")).strip()
                    message["content"] = (content + "\n\n" + text).strip()
                    return
                if isinstance(content, list):
                    content[:] = [p for p in content if not (isinstance(p, dict) and MARKER in str(p.get("text", "")))]
                    content.append({"type": "text", "text": text})
                    return
        messages.insert(0, {"role": "system", "content": text})

    @staticmethod
    def _forget_own_calls(messages: list) -> None:
        """Earlier visuals are saved as render_visualization calls; a model without tools should see only the text of those answers."""
        if not isinstance(messages, list):
            return
        dropped: set[str] = set()
        for message in messages:
            if not isinstance(message, dict) or message.get("role") != "assistant" or not isinstance(message.get("tool_calls"), list):
                continue
            keep = []
            for call in message["tool_calls"]:
                call_id = str((call or {}).get("id") or "")
                name = ((call or {}).get("function") or {}).get("name")
                if call_id.startswith(CALL_PREFIX) and name == VISUALIZATION_TOOL:
                    dropped.add(call_id)
                else:
                    keep.append(call)
            if len(keep) != len(message["tool_calls"]):
                if keep:
                    message["tool_calls"] = keep
                else:
                    message.pop("tool_calls", None)
                    if message.get("content") is None:
                        message["content"] = ""
        if not dropped:
            return
        messages[:] = [m for m in messages if not (isinstance(m, dict) and m.get("role") == "tool" and m.get("tool_call_id") in dropped)]
        # Two assistant turns in a row (text, then the visual's call) become one
        merged: list = []
        for m in messages:
            if (merged and isinstance(m, dict) and isinstance(merged[-1], dict) and m.get("role") == "assistant" and merged[-1].get("role") == "assistant"
                    and not m.get("tool_calls") and not merged[-1].get("tool_calls")
                    and isinstance(m.get("content"), str) and isinstance(merged[-1].get("content"), str)):
                merged[-1]["content"] = "\n\n".join(p for p in (merged[-1]["content"], m["content"]) if p)
                continue
            merged.append(m)
        messages[:] = [m for m in merged if not (isinstance(m, dict) and m.get("role") == "assistant" and m.get("content") == "" and not m.get("tool_calls"))]

    async def _status(self, emitter: Any, description: str, done: bool, hidden: bool = False) -> None:
        if not (emitter and self.valves.show_status):
            return
        try:
            await emitter({"type": "status", "data": {"description": description, "done": done, "hidden": hidden}})
        except Exception:
            pass

    # ---------------------------------------------------------- Open WebUI hooks

    async def inlet(
        self,
        body: dict,
        __user__: Optional[dict] = None,
        __metadata__: Optional[dict] = None,
        __model__: Optional[dict] = None,
    ) -> dict:
        if not self.valves.enabled or not isinstance(body, dict):
            return body
        metadata = __metadata__ or {}
        messages = body.get("messages")
        # Whatever happens next, a model without tools never sees an earlier visual as a tool call
        try:
            self._forget_own_calls(messages)
        except Exception:
            pass
        # Titles, tags, follow-ups and other background tasks are not answers
        if metadata.get("task") or body.get("task"):
            return body
        user_valves = self._user_valves(__user__)
        if not user_valves.enabled:
            return body
        calling = self._function_calling(__model__, metadata)
        if calling != "legacy":
            if self.valves.legacy_only or self._native_visualization(__model__):
                return body
        if self.valves.require_knowledge and not self._has_knowledge(body, __model__, metadata):
            return body
        text = self._last_user_text(messages or [])
        if self._skip_phrase(text):
            return body
        decision = classify(text)
        if decision == "skip":
            return body
        setting = self.valves.visuals if user_valves.visuals == "default" else user_valves.visuals
        mode = "requested" if decision == "requested" else setting
        lang = guess_language(text)
        self._inject(body, build_rules(mode, self._types(), lang, self.valves.extra_instructions))
        key = self._key(metadata)
        if key:
            self._evict()
            self._streams[key] = {"at": time.monotonic(), "lang": lang, "strippers": {}, "status": False}
        return body

    async def stream(self, event: dict, __metadata__: Optional[dict] = None, __event_emitter__: Any = None) -> dict:
        key = self._key(__metadata__)
        state = self._streams.get(key) if key else None
        if not state or not isinstance(event, dict):
            return event
        try:
            for index, choice in enumerate(event.get("choices") or []):
                if not isinstance(choice, dict):
                    continue
                delta = choice.get("delta")
                if not isinstance(delta, dict):
                    delta = {}
                stripper = state["strippers"].setdefault(index, FenceStripper())
                content = delta.get("content")
                if isinstance(content, str) and content:
                    delta["content"] = stripper.feed(content)
                if choice.get("finish_reason"):
                    rest = stripper.finish()
                    if rest:
                        delta["content"] = (delta.get("content") or "") + rest
                    choice["delta"] = delta
                if stripper.opened and not state["status"]:
                    state["status"] = True
                    await self._status(__event_emitter__, strings_for(state["lang"])["preparing"], False)
            # Responses API text, should a provider's events reach the filter as they are
            if event.get("type") == "response.output_text.delta" and isinstance(event.get("delta"), str):
                stripper = state["strippers"].setdefault("r:" + str(event.get("item_id") or 0), FenceStripper())
                event["delta"] = stripper.feed(event["delta"])
        except Exception:
            # Never break an answer: on any surprise, the chunk goes through as it came
            return event
        state["at"] = time.monotonic()
        return event

    async def outlet(
        self,
        body: dict,
        __metadata__: Optional[dict] = None,
        __event_emitter__: Any = None,
        __user__: Optional[dict] = None,
    ) -> dict:
        key = self._key(__metadata__)
        state = self._streams.pop(key, None) if key else None
        if not self.valves.enabled or not isinstance(body, dict):
            return body
        try:
            return await self._finish(body, state, __metadata__ or {}, __event_emitter__)
        except Exception:
            # The written answer is always there; without a visual, it simply stays text
            if state and state.get("status"):
                await self._status(__event_emitter__, strings_for(state.get("lang", "en"))["preparing"], True, hidden=True)
            return body

    async def _finish(self, body: dict, state: Optional[dict], metadata: dict, emitter: Any) -> dict:
        messages = body.get("messages")
        if not isinstance(messages, list) or not messages:
            return body
        message_id = metadata.get("message_id")
        target = next((m for m in reversed(messages) if isinstance(m, dict) and m.get("role") == "assistant" and message_id and m.get("id") == message_id), None)
        if target is None:
            target = messages[-1] if isinstance(messages[-1], dict) and messages[-1].get("role") == "assistant" else None
        if target is None:
            return body
        # Blocks hidden while streaming, and any still in the text (a non-streamed answer, or a stream the filter did not see)
        blocks: list[str] = []
        if state:
            for stripper in state["strippers"].values():
                if stripper.capturing or stripper.pending:
                    stripper.finish()
                blocks += stripper.blocks
        changed = False
        content = target.get("content")
        if isinstance(content, str) and content:
            visible, found = split_answer(content)
            if found or visible != content:
                blocks += found
                target["content"] = tidy(visible)
                changed = True
        output = target.get("output")
        if isinstance(output, list):
            output = copy.deepcopy(output)
            for item in output:
                if not isinstance(item, dict) or item.get("type") != "message" or not isinstance(item.get("content"), list):
                    continue
                for part in item["content"]:
                    if isinstance(part, dict) and isinstance(part.get("text"), str) and part["text"]:
                        visible, found = split_answer(part["text"])
                        if found:
                            blocks += [b for b in found if b not in blocks]
                            part["text"] = tidy(visible)
                            changed = True
        if not blocks:
            if state and state.get("status"):
                await self._status(emitter, strings_for(state.get("lang", "en"))["preparing"], True, hidden=True)
            if changed:
                if isinstance(output, list):
                    target["output"] = output
            return body
        # Turn each block into the arguments of Open WebUI's own visualization call
        allowed = self._types()
        lang_fallback = (state or {}).get("lang") or guess_language(self._last_user_text(messages))
        sources = source_names(target.get("sources"))
        visuals = []
        seen: set[str] = set()
        for raw in blocks:
            if raw in seen:
                continue
            seen.add(raw)
            parsed = parse_json_loose(raw)
            candidates = parsed.get("visuals") if isinstance(parsed, dict) and isinstance(parsed.get("visuals"), list) else [parsed]
            for candidate in candidates:
                spec = normalize(candidate, allowed)
                if not spec:
                    continue
                lang = spec["lang"] if spec["lang"] in STRINGS else lang_fallback
                args = render(spec, lang, sources, self.valves.interactive, self.valves.follow_ups)
                if args:
                    visuals.append(args)
                if len(visuals) >= self.valves.max_visuals:
                    break
            if len(visuals) >= self.valves.max_visuals:
                break
        if not isinstance(output, list) or not output:
            text = target.get("content") if isinstance(target.get("content"), str) else ""
            output = [{"type": "message", "id": _new_id("msg_"), "status": "completed", "role": "assistant",
                       "content": [{"type": "output_text", "text": text}]}] if text else []
        items = []
        for args in visuals:
            call_id = _new_id(CALL_PREFIX)
            arguments = {"title": args["title"], "html": args["html"]}
            if args["libraries"]:
                arguments["libraries"] = args["libraries"]
            items.append({"type": "function_call", "id": call_id, "call_id": call_id, "name": VISUALIZATION_TOOL,
                          "arguments": json.dumps(arguments, ensure_ascii=False), "status": "completed",
                          "tool_id": TOOL_ID, "tool_type": "builtin"})
            items.append({"type": "function_call_output", "id": _new_id("fco_kv_"), "call_id": call_id,
                          "output": [{"type": "input_text", "text": json.dumps({"status": "accepted"})}], "status": "completed"})
        if items:
            if self.valves.placement == "before":
                first = next((i for i, item in enumerate(output) if isinstance(item, dict) and item.get("type") == "message"), 0)
                output[first:first] = items
            else:
                output.extend(items)
        target["output"] = output
        if state and state.get("status"):
            await self._status(emitter, strings_for(state.get("lang", "en"))["preparing"], True, hidden=True)
        if emitter and items:
            # The page shows the visual at once; Open WebUI saves the same output right after this hook
            try:
                await emitter({"type": "chat:completion", "data": {"output": output}})
            except Exception:
                pass
        return body
