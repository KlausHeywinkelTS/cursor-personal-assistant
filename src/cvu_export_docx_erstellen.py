"""Erzeugt aus der aufbereiteten CVU-Report-Datei eine Word-Datei (.docx) mit Übersichtstabelle
und vorformuliertem Teams-Posting.

Inhalt der Tabelle wie Schritt 4 des Skills cvu-export-aufbereiten: alle Postings mit Text im
Zeitraum, aufsteigend nach Erstellzeit. Ausgeschlossen wird der Ankündigungspost (AUSGESCHLOSSENE_TITEL).

Spalte 1 (Title) und Spalte 3 (Product response) werden mit manuellen Zeilenumbrüchen auf maximal
25 Zeichen je Zeile gebrochen.

Titel kommen aus der Rohdatei (Feld `subject`), Zuordnung über die Message-ID aus `teams_link`.

Aufruf:
    py -B src/cvu_export_docx_erstellen.py reports/cvu-export-<Zeitraum>.json --raw "<Pfad zur Rohdatei>"

Ausgabe: gleicher Dateiname wie die JSON, Endung .docx. Nur Standardbibliothek, kein python-docx nötig.
Exit-Code 0 = ok, 1 = Fehler (z. B. fehlender Titel in der Rohdatei).
"""

import argparse
import json
import re
import sys
import zipfile
from datetime import date
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from cvu_export_aufbereiten import to_ms

MAX_ZEICHEN = 25
AUSGESCHLOSSENE_TITEL = {"What happened with feedback you shared here?"}
MONATE = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
KOPF_FARBE_FUELLUNG = "D9E2F3"
RAHMEN_FARBE = "BFBFBF"

W_NS = (
    'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
)


def warn(msg: str) -> None:
    print(f"Hinweis: {msg}", file=sys.stderr)


def umbrechen(text: str) -> list[str]:
    """Greedy-Umbruch an Leerzeichen, jede Zeile hat höchstens MAX_ZEICHEN Zeichen."""
    text = " ".join(text.split())
    if not text:
        return []
    zeilen: list[str] = []
    cur = ""
    for wort in text.split(" "):
        while len(wort) > MAX_ZEICHEN:
            warn(f"Wort länger als {MAX_ZEICHEN} Zeichen, wird hart getrennt: {wort!r}")
            if cur:
                zeilen.append(cur)
                cur = ""
            zeilen.append(wort[:MAX_ZEICHEN])
            wort = wort[MAX_ZEICHEN:]
        if not cur:
            cur = wort
        elif len(cur) + 1 + len(wort) <= MAX_ZEICHEN:
            cur += " " + wort
        else:
            zeilen.append(cur)
            cur = wort
    if cur:
        zeilen.append(cur)
    return zeilen


def lade_zeilen(report: dict, raw_path: str) -> tuple[list[dict], list[str]]:
    raw = json.loads(Path(raw_path).read_text(encoding="utf-8"))
    titel_je_ms = {to_ms(m["created-at"]): (m.get("subject") or "").strip() for m in raw}

    zeilen, fehlend = [], []
    for p in report["postings"]:
        if p.get("text") is None:
            continue
        ms = int(re.search(r"/l/message/[^/]+/(\d+)", p["teams_link"]).group(1))
        titel = titel_je_ms.get(ms)
        if not titel:
            fehlend.append(p["created_at"])
            continue
        if titel in AUSGESCHLOSSENE_TITEL:
            continue
        pr = p.get("product-response")
        zeilen.append(
            {
                "ms": ms,
                "title": titel,
                "votes": p.get("votes", 0),
                "summary": pr["sales_summary"] if isinstance(pr, dict) else "",
                "link": p["teams_link"],
            }
        )
    zeilen.sort(key=lambda z: z["ms"])
    return zeilen, fehlend


def zeitraum_phrase(von: date, bis: date) -> str:
    tage = (bis - von).days + 1
    if tage == 7:
        return "past week"
    if tage == 14:
        return "past two weeks"
    if tage == 21:
        return "past three weeks"
    return (
        f"period from {von.day} {MONATE[von.month - 1]} {von.year} "
        f"to {bis.day} {MONATE[bis.month - 1]} {bis.year}"
    )


def run(text: str, *, bold=False, color=None, size=None, hyperlink=False, lang="en-US") -> str:
    props = ""
    if hyperlink:
        props += '<w:rStyle w:val="Hyperlink"/>'
    if bold:
        props += "<w:b/><w:bCs/>"
    if color:
        props += f'<w:color w:val="{color}"/>'
    if size:
        props += f'<w:sz w:val="{size}"/><w:szCs w:val="{size}"/>'
    if hyperlink:
        props += '<w:u w:val="single"/>'
    props += f'<w:lang w:val="{lang}"/>'
    return f'<w:r><w:rPr>{props}</w:rPr><w:t xml:space="preserve">{escape(text)}</w:t></w:r>'


def absatz(inhalt: str = "", *, style: str | None = None, after: int | None = None) -> str:
    ppr = ""
    if style:
        ppr += f'<w:pStyle w:val="{style}"/>'
    if after is not None:
        ppr += f'<w:spacing w:after="{after}"/>'
    ppr_xml = f"<w:pPr>{ppr}</w:pPr>" if ppr else ""
    return f"<w:p>{ppr_xml}{inhalt}</w:p>"


def zellen_absatz(lines: list[str], *, bold=False, jc: str | None = None, hyperlink_url=None) -> str:
    """Eine Zelle mit einem Absatz; Zeilen mit <w:br/> getrennt."""
    ppr = '<w:spacing w:before="0" w:after="0" w:line="240" w:lineRule="auto"/>'
    if jc:
        ppr += f'<w:jc w:val="{jc}"/>'
    if hyperlink_url:
        link = (
            f"<w:hyperlink r:id={quoteattr(hyperlink_url[0])} w:history=\"1\">"
            + run("Link to message", hyperlink=True, color="0563C1", size=19)
            + "</w:hyperlink>"
        )
        return f"<w:p><w:pPr>{ppr}</w:pPr>{link}</w:p>"
    if not lines:
        return f"<w:p><w:pPr>{ppr}</w:pPr></w:p>"
    inhalt = ""
    for i, zeile in enumerate(lines):
        if i > 0:
            inhalt += "<w:br/>"
        inhalt += f'<w:t xml:space="preserve">{escape(zeile)}</w:t>'
    props = ""
    if bold:
        props += "<w:b/><w:bCs/>"
    props += '<w:sz w:val="19"/><w:szCs w:val="19"/><w:lang w:val="en-US"/>'
    run_xml = f"<w:r><w:rPr>{props}</w:rPr>{inhalt}</w:r>"
    return f"<w:p><w:pPr>{ppr}</w:pPr>{run_xml}</w:p>"


def zelle(breite: int, inhalt: str, *, shade: str | None = None) -> str:
    rahmen = "".join(
        f'<w:{seite} w:val="single" w:sz="4" w:space="0" w:color="{RAHMEN_FARBE}"/>'
        for seite in ("top", "left", "bottom", "right")
    )
    shd = f'<w:shd w:val="clear" w:color="auto" w:fill="{shade}"/>' if shade else ""
    tcpr = (
        f'<w:tcW w:w="{breite}" w:type="dxa"/>'
        f"<w:tcBorders>{rahmen}</w:tcBorders>{shd}"
        '<w:tcMar><w:top w:w="70" w:type="dxa"/><w:left w:w="100" w:type="dxa"/>'
        '<w:bottom w:w="70" w:type="dxa"/><w:right w:w="100" w:type="dxa"/></w:tcMar>'
    )
    return f"<w:tc><w:tcPr>{tcpr}</w:tcPr>{inhalt}</w:tc>"


SPALTEN = [3600, 900, 8538, 1800]


def tabelle(zeilen: list[dict], hyperlink_rids: list[str]) -> str:
    kopf_zeile = (
        "<w:tr><w:trPr><w:tblHeader/></w:trPr>"
        + zelle(SPALTEN[0], zellen_absatz(["Title"], bold=True), shade=KOPF_FARBE_FUELLUNG)
        + zelle(SPALTEN[1], zellen_absatz(["Votes"], bold=True, jc="center"), shade=KOPF_FARBE_FUELLUNG)
        + zelle(SPALTEN[2], zellen_absatz(["Product response"], bold=True), shade=KOPF_FARBE_FUELLUNG)
        + zelle(SPALTEN[3], zellen_absatz(["Link"], bold=True), shade=KOPF_FARBE_FUELLUNG)
        + "</w:tr>"
    )
    daten = ""
    for z, rid in zip(zeilen, hyperlink_rids):
        daten += (
            "<w:tr>"
            + zelle(SPALTEN[0], zellen_absatz(umbrechen(z["title"])))
            + zelle(SPALTEN[1], zellen_absatz([str(z["votes"])], jc="center"))
            + zelle(SPALTEN[2], zellen_absatz(umbrechen(z["summary"])))
            + zelle(SPALTEN[3], zellen_absatz([], hyperlink_url=(rid,)))
            + "</w:tr>"
        )
    grid = "".join(f'<w:gridCol w:w="{b}"/>' for b in SPALTEN)
    tblpr = (
        f'<w:tblPr><w:tblW w:w="{sum(SPALTEN)}" w:type="dxa"/>'
        '<w:tblLayout w:type="fixed"/>'
        '<w:tblLook w:val="04A0" w:firstRow="1" w:lastRow="0" w:firstColumn="1" '
        'w:lastColumn="0" w:noHBand="0" w:noVBand="1"/></w:tblPr>'
    )
    return f"<w:tbl>{tblpr}<w:tblGrid>{grid}</w:tblGrid>{kopf_zeile}{daten}</w:tbl>"


def dokument_xml(zeilen: list[dict], kopfzeile: str, anzahl: int, phrase: str, hyperlink_rids: list[str]) -> str:
    body = ""
    body += absatz(run("Customer voice feedback and product responses", bold=True), style="Heading1", after=80)
    body += absatz(run(kopfzeile, color="595959"), after=200)
    body += tabelle(zeilen, hyperlink_rids)
    body += absatz()
    body += absatz(run("Posting:"), style="Heading1")
    body += absatz()
    body += absatz(run("What happened with feedback you shared here?", bold=True))
    body += absatz()
    body += absatz(run("Hello everyone!"))
    body += absatz()
    body += absatz(
        run(f"Over the {phrase}, ")
        + run(f"{anzahl} pieces of customer feedback", bold=True)
        + run(" have been shared.")
    )
    body += absatz()
    body += absatz(run("Below you'll find an overview of the topics, together with the product department's assessment for each one."))
    body += absatz()
    body += absatz(
        run("Note", bold=True)
        + run(
            ': The “votes” refer to the number of affected or similarly interested customers (D-number) '
            "mentioned in the thread for a given customer feedback."
        )
    )
    sect = (
        '<w:sectPr><w:pgSz w:w="16838" w:h="11906" w:orient="landscape"/>'
        '<w:pgMar w:top="1000" w:right="1000" w:bottom="1000" w:left="1000" '
        'w:header="708" w:footer="708" w:gutter="0"/></w:sectPr>'
    )
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f"<w:document {W_NS}><w:body>{body}{sect}</w:body></w:document>"
    )


STYLES_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    f"<w:styles {W_NS}>"
    '<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Calibri"/>'
    '<w:sz w:val="21"/><w:szCs w:val="21"/><w:lang w:val="en-US"/></w:rPr></w:rPrDefault>'
    '<w:pPrDefault><w:pPr><w:spacing w:after="160" w:line="259" w:lineRule="auto"/></w:pPr></w:pPrDefault>'
    "</w:docDefaults>"
    '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/></w:style>'
    '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/>'
    '<w:next w:val="Normal"/><w:uiPriority w:val="9"/><w:qFormat/>'
    '<w:pPr><w:keepNext/><w:keepLines/><w:spacing w:before="240" w:after="120"/><w:outlineLvl w:val="0"/></w:pPr>'
    '<w:rPr><w:b/><w:bCs/><w:color w:val="2F5496"/><w:sz w:val="28"/><w:szCs w:val="28"/></w:rPr></w:style>'
    '<w:style w:type="character" w:default="1" w:styleId="DefaultParagraphFont">'
    '<w:name w:val="Default Paragraph Font"/><w:uiPriority w:val="1"/><w:semiHidden/></w:style>'
    '<w:style w:type="character" w:styleId="Hyperlink"><w:name w:val="Hyperlink"/>'
    '<w:basedOn w:val="DefaultParagraphFont"/><w:uiPriority w:val="99"/><w:unhideWhenUsed/>'
    '<w:rPr><w:color w:val="0563C1"/><w:u w:val="single"/></w:rPr></w:style>'
    '<w:style w:type="table" w:default="1" w:styleId="TableNormal"><w:name w:val="Normal Table"/>'
    '<w:semiHidden/><w:tblPr><w:tblInd w:w="0" w:type="dxa"/><w:tblCellMar>'
    '<w:top w:w="0" w:type="dxa"/><w:left w:w="108" w:type="dxa"/>'
    '<w:bottom w:w="0" w:type="dxa"/><w:right w:w="108" w:type="dxa"/></w:tblCellMar></w:tblPr></w:style>'
    "</w:styles>"
)

CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
    '<Override PartName="/word/styles.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
    '<Override PartName="/docProps/core.xml" '
    'ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
    "</Types>"
)

ROOT_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
    'Target="word/document.xml"/>'
    '<Relationship Id="rId2" '
    'Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" '
    'Target="docProps/core.xml"/>'
    "</Relationships>"
)

CORE_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
    'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
    'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
    "<dc:title>Customer voice feedback and product responses</dc:title>"
    "</cp:coreProperties>"
)


def schreibe_docx(path: Path, zeilen: list[dict], kopfzeile: str, anzahl: int, phrase: str) -> None:
    links = [z["link"] for z in zeilen]
    rids = [f"rIdLink{i}" for i in range(1, len(links) + 1)]
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rIdStyles" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
    )
    for rid, url in zip(rids, links):
        rels += (
            f'<Relationship Id="{rid}" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" '
            f'Target={quoteattr(url)} TargetMode="External"/>'
        )
    rels += "</Relationships>"

    doc = dokument_xml(zeilen, kopfzeile, anzahl, phrase, rids)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", CONTENT_TYPES)
        z.writestr("_rels/.rels", ROOT_RELS)
        z.writestr("word/document.xml", doc)
        z.writestr("word/_rels/document.xml.rels", rels)
        z.writestr("word/styles.xml", STYLES_XML)
        z.writestr("docProps/core.xml", CORE_XML)


def main() -> int:
    parser = argparse.ArgumentParser(description="CVU-Report-JSON als Word-Datei mit Tabelle und Posting erzeugen.")
    parser.add_argument("report", help="Pfad zur aufbereiteten JSON, z. B. reports/cvu-export-2026-11-16_bis_2026-11-29.json")
    parser.add_argument("--raw", required=True, help="Pfad zur Rohdatei des Exports (für die Titel)")
    args = parser.parse_args()

    report_path = Path(args.report)
    report = json.loads(report_path.read_text(encoding="utf-8"))
    zeilen, fehlend = lade_zeilen(report, args.raw)

    if fehlend:
        print("Prüfung fehlgeschlagen: kein Titel in der Rohdatei für Postings um:", ", ".join(fehlend))
        return 1
    if not zeilen:
        print("Prüfung fehlgeschlagen: keine Postings mit Text im Zeitraum.")
        return 1

    meta = report["meta"]
    von, bis = date.fromisoformat(meta["from"]), date.fromisoformat(meta["to"])
    kanal = meta.get("channel", "Teams")
    kopfzeile = (
        f"{kanal} · {von.day} {MONATE[von.month - 1]} – {bis.day} {MONATE[bis.month - 1]} {bis.year}"
    )
    out = report_path.with_suffix(".docx")
    try:
        schreibe_docx(out, zeilen, kopfzeile, len(zeilen), zeitraum_phrase(von, bis))
    except PermissionError:
        print(f"Fehler: {out} ist gesperrt (vermutlich in Word geöffnet). Bitte schließen und erneut starten.")
        return 1

    print(f"Word-Datei geschrieben: {out}")
    print(f"Zeilen in der Tabelle: {len(zeilen)} (Ankündigungspost ausgeschlossen)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
