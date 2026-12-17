"""KI-Backends: Claude (Cloud) und OpenAI-kompatibel (Ollama/Open-WebUI/KI-Core).

Beide Provider liefern dasselbe Ergebnis-Dict:
    {<feldname>: {"wert": ..., "confidence_prozent": int, "begruendung": str}, ...,
     "gesamt_confidence": int, "zusammenfassung": str}
"""

import json
import re
import urllib.request

from stonebook.ai.analysis_schema import AI_FIELDS, build_tool, field_definitions_text
from stonebook.migration.csv_loaders import normalize_numeric_locale

# Fuehrende Zahl (mit Komma- oder Punkt-Dezimal, optional Vorzeichen) aus einem
# Freitext-Wert extrahieren. Faengt KI-Antworten wie "41.0g", "6.5 Mohs",
# "-12°C", "2,65 g/cm³" ab — die fruehere split()[0]-Strategie hat "41.0g" verworfen.
_LEADING_NUMBER = re.compile(r"[-+]?\d+(?:[.,]\d+)?")

SYSTEM_PROMPT = """Du bist ein erfahrener Mineraloge und bestimmst Gesteins- und \
Mineralproben anhand von Fotos (Tageslicht, Mikroskop/Makro, UV 365/395 nm) und \
vorhandenen Felddaten einer privaten Sammlung aus der Schweiz (v.a. Region St. Gallen, \
Geröll/Schotter-Funde).

Regeln:
- Nur belegbare Aussagen treffen; bei Unsicherheit konservative Confidence-Werte vergeben.
- Felder ohne belastbare Grundlage: wert=null.
- Maße/Gewicht nur schätzen, wenn ein Maßstab erkennbar ist (kariertes Papier 5mm, Lineal); sonst null.
- Wertangaben (CHF/USD) sind grobe Schätzungen für Sammlerstücke dieser Art und Größe.
- Alle Texte auf Deutsch.

Felddefinitionen:
{felder}"""


def _known_data_text(object_data: dict) -> str:
    known = {k: v for k, v in object_data.items() if v is not None and str(v).strip()}
    return (
        "Bereits erfasste Felddaten des Objekts (als Kontext, ggf. korrigieren):\n"
        + json.dumps(known, ensure_ascii=False, indent=1)
        + "\n\nBestimme das Objekt und fülle alle ableitbaren Felder aus."
    )


def _coerce_confidence(raw) -> int:
    """Robuste Konvertierung eines Confidence-Werts auf ``int`` in ``[0, 100]``.

    KI-Modelle geben Confidence-Werte gern in Text-Notation zurueck ("80%",
    "80 %", "80 Prozent", "80 percent") oder als Float-String ("80.5",
    "80,5" mit DE-Komma-Dezimal) - beide sind semantisch klar 80, wurden
    aber vom Vor-Fix-Pfad ``int(entry.get("confidence_prozent") or 0)``
    still auf 0 abgewiesen (``int("80%")`` und ``int("80.5")`` werfen beide
    ``ValueError``, der in einem Bare-``except (ValueError, TypeError)``-
    Zweig auf ``conf = 0`` fiel). Aus dem typischen Modell-Antwort-Pfad
    entstand damit silent-data-loss auf jeder Confidence-Achse mit einem
    Trailing-Einheit-Token oder Dezimal-Anteil - der Feld-Confidence-Wert
    landete als 0 in der DB, obwohl das Modell 80 gemeint hatte.

    Der Fix wendet dieselbe Zahl-Extraktions-Kette wie fuer den ``wert``-
    Kanal an: :func:`normalize_numeric_locale` strippt Locale-Tausender
    (kommt bei Confidence 0..100 nicht vor, aber schadet nicht) und
    normalisiert Whitespace-/Apostroph-Tausender; :data:`_LEADING_NUMBER`
    extrahiert die fuehrende Zahl (mit optionalem Vorzeichen, Punkt-/
    Komma-Dezimal); ``float`` konvertiert und ``int`` schneidet die
    Dezimalstellen ab (80.5 -> 80). Anschliessend wird das Ergebnis auf
    ``[0, 100]`` geklemmt (spiegelt die vorhandene Clamp-Semantik).

    ``bool`` ist eine Subklasse von ``int``, aber semantisch keine
    Confidence-Zahl - ``True``/``False`` von einem KI-Modell ist ein
    Formatfehler, nicht 1%/0%; wir liefern 0 statt eines irrefuehrenden
    ``True -> 1`` / ``False -> 0``.
    """
    if raw is None or isinstance(raw, bool):
        return 0
    if isinstance(raw, (int, float)):
        try:
            return max(0, min(100, int(raw)))
        except (ValueError, OverflowError):
            return 0
    text = str(raw).strip()
    if not text:
        return 0
    cleaned = normalize_numeric_locale(text)
    m = _LEADING_NUMBER.search(cleaned)
    if m is None:
        return 0
    try:
        num = float(m.group(0).replace(",", "."))
    except (ValueError, OverflowError):
        return 0
    return max(0, min(100, int(num)))


def coerce_result(raw: dict) -> dict:
    """Validiert/normalisiert eine (ggf. unsaubere) Modellantwort in das Standardformat."""
    result: dict = {}
    num_fields = {f.name for f in AI_FIELDS if f.ftype in ("int", "scale")}
    float_fields = {f.name for f in AI_FIELDS if f.ftype == "float"}
    valid = {f.name for f in AI_FIELDS}
    for name, entry in raw.items():
        if name not in valid:
            continue
        if not isinstance(entry, dict):
            entry = {"wert": entry, "confidence_prozent": 0}
        wert = entry.get("wert")
        if isinstance(wert, str) and not wert.strip():
            wert = None
        if wert is not None and (name in num_fields or name in float_fields):
            # Locale-Tausender ('1.500,00 CHF' / '1,500.00 CHF' / '1\'500.00' /
            # '1\xa0500.00') vor der Zahl-Extraktion strippen - sonst zerlegt
            # _LEADING_NUMBER die EN-Notation '1,500.00' in '1,500' (= 1.5) und
            # die DE-Notation '1.500,00' in '1.500' (= 1.5) statt 1500.0. KI-
            # Modelle geben Preise gern mit der Lokal-Formatierung des System-
            # Prompts wieder (DE-Prompt -> DE-Format), und Tausender-Pfade
            # entstehen rasch bei Sammler-/Industrie-Wertschaetzungen.
            cleaned = normalize_numeric_locale(str(wert))
            m = _LEADING_NUMBER.search(cleaned)
            if m is None:
                wert = None
            else:
                try:
                    num = float(m.group(0).replace(",", "."))
                    wert = int(num) if name in num_fields else num
                except ValueError:
                    wert = None
        result[name] = {
            "wert": wert,
            "confidence_prozent": _coerce_confidence(entry.get("confidence_prozent")),
            "begruendung": str(entry.get("begruendung") or ""),
        }
    result["gesamt_confidence"] = _coerce_confidence(raw.get("gesamt_confidence"))
    result["zusammenfassung"] = str(raw.get("zusammenfassung") or "")
    return result


def extract_json(text: str) -> dict:
    """Holt das erste vollständige JSON-Objekt aus einem (evtl. umrahmten) Text."""
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fence:
        text = fence.group(1)
    start = text.find("{")
    if start < 0:
        raise ValueError("Keine JSON-Struktur in der Antwort gefunden.")
    depth, in_str, esc = 0, False, False
    for i in range(start, len(text)):
        c = text[i]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return json.loads(text[start : i + 1])
    raise ValueError("Unvollständiges JSON in der Antwort.")


class AnthropicProvider:
    name = "Claude (Anthropic Cloud)"

    def __init__(self, api_key: str, model: str, timeout: float = 180.0):
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    def analyse(self, images: list[tuple[str, str, str]], object_data: dict) -> dict:
        import anthropic

        content = []
        for label, b64, media_type in images:
            content.append({"type": "text", "text": label})
            content.append(
                {
                    "type": "image",
                    "source": {"type": "base64", "media_type": media_type, "data": b64},
                }
            )
        content.append({"type": "text", "text": _known_data_text(object_data)})

        client = anthropic.Anthropic(api_key=self.api_key)
        tool = build_tool()
        msg = client.messages.create(
            model=self.model,
            max_tokens=8000,
            timeout=self.timeout,
            system=SYSTEM_PROMPT.format(felder=field_definitions_text()),
            tools=[tool],
            tool_choice={"type": "tool", "name": tool["name"]},
            messages=[{"role": "user", "content": content}],
        )
        for block in msg.content:
            if block.type == "tool_use" and block.name == tool["name"]:
                return coerce_result(block.input)
        raise RuntimeError("Keine strukturierte Antwort vom Modell erhalten.")


class OpenAICompatProvider:
    """Ollama, Open-WebUI, LM Studio, OpenClaw-Gateway / KI-Core — alles OpenAI-/chat-kompatibel."""

    name = "Lokal / OpenAI-kompatibel"

    def __init__(
        self, base_url: str, model: str, api_key: str = "", timeout: float = 180.0
    ):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout = timeout

    def _json_instructions(self) -> str:
        keys = ", ".join(f'"{f.name}"' for f in AI_FIELDS)
        return (
            "\n\nAntworte AUSSCHLIESSLICH mit einem einzigen JSON-Objekt, ohne weiteren Text.\n"
            'Form: jedes Feld ist ein Objekt {"wert": <Wert oder null>, '
            '"confidence_prozent": <0-100>, "begruendung": <kurzer Text>}.\n'
            f"Erlaubte Feld-Schlüssel: {keys}.\n"
            'Zusätzlich auf oberster Ebene: "gesamt_confidence": <0-100> und '
            '"zusammenfassung": <2-4 Sätze>.'
        )

    def analyse(self, images: list[tuple[str, str, str]], object_data: dict) -> dict:
        content = []
        for label, b64, media_type in images:
            content.append({"type": "text", "text": label})
            content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:{media_type};base64,{b64}"},
                }
            )
        content.append(
            {
                "type": "text",
                "text": _known_data_text(object_data) + self._json_instructions(),
            }
        )

        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "system",
                    "content": SYSTEM_PROMPT.format(felder=field_definitions_text()),
                },
                {"role": "user", "content": content},
            ],
            "temperature": 0.2,
            "stream": False,
            "response_format": {"type": "json_object"},
        }
        text = self._post(payload)
        return coerce_result(extract_json(text))

    def _post(self, payload: dict) -> str:
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/chat/completions", data=data, method="POST"
        )
        req.add_header("Content-Type", "application/json")
        if self.api_key:
            req.add_header("Authorization", f"Bearer {self.api_key}")
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        try:
            return body["choices"][0]["message"]["content"]
        except (KeyError, IndexError) as e:
            raise RuntimeError(f"Unerwartete Antwortstruktur des Servers: {e}") from e

    def test_connection(self) -> str:
        """Listet Modelle (GET /models) — wirft bei Fehler eine Exception."""
        req = urllib.request.Request(f"{self.base_url}/models", method="GET")
        if self.api_key:
            req.add_header("Authorization", f"Bearer {self.api_key}")
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        models = [m.get("id", "?") for m in body.get("data", [])]
        return f"Verbindung OK – {len(models)} Modelle verfügbar."
