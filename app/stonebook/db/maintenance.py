"""DB-Wartung: Vacuum (Kompaktierung), Groesse, SQLite-Selbstpruefung."""

from __future__ import annotations

import sqlite3
from pathlib import Path


def page_count(conn: sqlite3.Connection) -> int:
    """Gesamt-Seitenzahl der DB-Datei (``PRAGMA page_count``).

    Spiegelt :func:`free_page_count` (Freilist-Seiten) auf die Gesamt-Achse
    der Seiten-Zaehlung: waehrend ``free_page_count`` die durch VACUUM
    freigebbaren Seiten liefert, beantwortet ``page_count`` direkt "wieviele
    Seiten hat die DB-Datei insgesamt?" - ohne dass der Caller den PRAGMA-
    Wert selbst abfragen muss. Vervollstaendigt gemeinsam mit
    :func:`free_page_count` die Rand-Sicht auf die Seiten-Belegung analog
    zum Bytes-Triplett :func:`database_size_bytes` /
    :func:`used_bytes` / :func:`free_bytes`: hier die Rand-Achse
    ``page_count`` (Gesamt) und ``free_page_count`` (Freilist) auf der
    reinen Seiten-Zaehler-Ebene ohne Bytes-Rundungs-Wechsel.

    Nuetzlich fuer Debugging und den direkten Vergleich mit
    ``PRAGMA page_count``-Output aus der SQLite-CLI (identischer Zaehler,
    keine Byte-Umrechnung dazwischen); die Bytes-Sicht liefert
    :func:`database_size_bytes` per ``page_count * page_size``. Der Aufruf
    ist idempotent und liest nur Metadaten (keine Tabellen-Scans), ist
    damit sicher im Cron-Reporter zusammen mit :func:`free_page_count` in
    einer einzigen Health-Check-Rundreise aufrufbar. Bei einer frisch
    angelegten (leeren) DB liefert SQLite typischerweise ``2`` Seiten
    (Header + eine System-Seite fuer den Katalog); der genaue Wert ist
    SQLite-Version- und Schema-abhaengig, aber immer > 0.
    """
    return int(conn.execute("PRAGMA page_count").fetchone()[0])


def database_size_bytes(conn: sqlite3.Connection) -> int:
    """Logische Datenbankgroesse in Bytes (Seitenzahl x Seitengroesse).

    Bezieht sich auf die Hauptdatei, ohne WAL/SHM, ohne Free-Pages-Defrag.
    Zum Vergleich vor/nach :func:`vacuum`. Reuse-Pfad: nutzt
    :func:`page_count` als single-source-of-truth fuer den Seiten-Zaehler
    (kein zweiter PRAGMA-Roundtrip parallel zu ``page_count``).
    """
    page_size = conn.execute("PRAGMA page_size").fetchone()[0]
    return page_count(conn) * int(page_size)


def free_page_count(conn: sqlite3.Connection) -> int:
    """Zahl der nicht belegten Seiten (Indikator: lohnt sich ein VACUUM?)."""
    return int(conn.execute("PRAGMA freelist_count").fetchone()[0])


def free_bytes(conn: sqlite3.Connection) -> int:
    """Nicht belegte Bytes in der DB-Datei (``free_page_count`` in Bytes).

    Spiegelt :func:`database_size_bytes` (Gesamt-Bytes = Page-Count x
    Page-Size) auf die Freilist-Achse: waehrend ``database_size_bytes`` die
    logische Gesamt-Groesse der DB-Datei liefert, beantwortet ``free_bytes``
    direkt "wieviel Bytes koennte ein VACUUM freigeben?" - ohne dass der
    Caller ``free_page_count() * page_size()`` selbst berechnen muss.
    Vervollstaendigt gemeinsam mit :func:`database_size_bytes` die Rand-
    Sicht auf die Datei-Belegung: total_bytes - free_bytes ergibt die
    tatsaechlich belegten Bytes ("Netto-Nutzung"), free_bytes / total_bytes
    die Fragmentierungs-Quote. Beide Kennzahlen zusammen entscheiden im
    Wartungs-Cron, ob ein VACUUM sich lohnt (typische Faustregel: VACUUM
    ausfuehren, wenn free_bytes > 10 MB oder free_bytes / total_bytes > 25 %,
    weil VACUUM die gesamte DB-Datei neu schreibt und selbst Zeit/IO kostet).

    Waehrend :func:`free_page_count` die Freilist als Seiten-Zaehler
    ausliefert (natuerlich fuer Debugging und Vergleich mit PRAGMA-Output),
    ist ``free_bytes`` die caller-freundliche Bytes-Achse fuer Reporter/
    Dashboards, die den Wert direkt mit der Datei-Groesse (in MB/GB)
    vergleichen. Der Aufruf ist idempotent und liest nur Metadaten (keine
    Tabellen-Scans), ist damit sicher im Cron-Reporter zusammen mit
    :func:`database_size_bytes` und :func:`db_file_bytes` in einer
    einzigen Health-Check-Rundreise aufrufbar. Bei einer frisch angelegten
    (leeren) DB liegt ``free_bytes`` auf ``0`` (keine geloeschten Seiten in
    der Freilist), spiegelt die Grenzfall-Konvention von
    :func:`free_page_count`.
    """
    page_size = int(conn.execute("PRAGMA page_size").fetchone()[0])
    return free_page_count(conn) * page_size


def used_bytes(conn: sqlite3.Connection) -> int:
    """Tatsaechlich belegte Bytes in der DB-Datei (``database_size_bytes - free_bytes``).

    Spiegelt :func:`free_bytes` auf die Gegen-Achse der Datei-Belegung:
    waehrend ``free_bytes`` die durch VACUUM freigebbaren Bytes beziffert,
    beantwortet ``used_bytes`` direkt "wieviel Bytes traegt der
    tatsaechliche Datenbestand?" - die reine Netto-Nutzung ohne
    Fragmentierungs-Overhead. Vervollstaendigt gemeinsam mit
    :func:`database_size_bytes` (Gesamt) und :func:`free_bytes` (Freilist)
    das klassische Datei-Belegungs-Triplett total/used/free, spiegelt
    damit das Muster ``df``/``du``-Reporter aus dem Betriebssystem-
    Vokabular auf die SQLite-DB-Ebene. Beantwortet in einem Schritt "wie
    viele Nutzdaten-Bytes stehen in meiner Sammlung?" ohne dass der
    Caller ``database_size_bytes() - free_bytes()`` selbst berechnen muss;
    besonders praktisch fuer Reporter-Ausgaben, die die Netto-Nutzung
    ueber die Zeit (nach Datenpflege-Sessions) unabhaengig von der
    Fragmentierung verfolgen wollen. Der Aufruf ist idempotent und liest
    nur Metadaten (PRAGMA page_count / page_size / freelist_count), ist
    damit sicher im Cron-Reporter zusammen mit :func:`database_size_bytes`
    / :func:`free_bytes` / :func:`db_file_bytes` in einer einzigen
    Health-Check-Rundreise aufrufbar (kein Tabellen-Scan).

    Reuse-Pfad: berechnet als ``database_size_bytes() - free_bytes()``
    aus den bereits vorhandenen Helpern (single-source-of-truth fuer
    Page-Count und Freilist, keine dritte parallele PRAGMA-Auswertung).
    Bei einer frisch angelegten (leeren) DB kollabiert ``used_bytes`` auf
    ``database_size_bytes`` (kein Free-Anteil abzuziehen), spiegelt die
    Grenzfall-Konvention von :func:`free_bytes` == 0 bei leerer DB. Nach
    einem VACUUM ist die Freilist wieder leer, entsprechend faellt
    ``used_bytes`` erneut mit ``database_size_bytes`` zusammen - das
    macht ``used_bytes`` zum stabilsten der drei Werte gegenueber
    Fragmentierungs-Schwankungen (spiegelt die vacuum-Idempotenz-
    Konvention).
    """
    return database_size_bytes(conn) - free_bytes(conn)


def fragmentierungs_quote_prozent(conn: sqlite3.Connection) -> float | None:
    """Anteil freigebbarer Bytes an der DB-Datei in Prozent (``free_bytes / total_bytes * 100``).

    Skalen-unabhaengige Wartungs-Achse zur VACUUM-Entscheidung: waehrend
    :func:`free_bytes` die absolute Freilist-Groesse in Bytes ausliefert
    (sinnvoll fuer harte MB/GB-Schwellwerte), beantwortet
    ``fragmentierungs_quote_prozent`` direkt "wie stark ist die Datei
    fragmentiert?" - also den Anteil der Datei, den ein VACUUM zurueck-
    gewinnen wuerde, unabhaengig davon, ob die DB gerade wenige MB oder
    viele GB gross ist. Damit spiegelt der Wert die
    ``variationskoeffizient_bytes_prozent``-Konvention aus dem
    Backup-Volume-Bereich (dimensionslose Prozent-Achse ueber der
    absoluten Bytes-Achse) auf die Wartungs-/Fragmentierungs-Achse und
    schliesst die Symmetrie-Luecke: bisher lag die Prozent-Sicht nur auf
    der Backup-Volume-Achse vor, waehrend die DB-Datei-Belegung nur die
    absoluten Bytes-Achsen kannte.
    Wartungs-Faustregel aus dem SQLite-Umfeld: VACUUM lohnt sich ab
    ~25 % Fragmentierung (Kosten fuer die volle Datei-Neuschreibung
    lohnen sich erst dann gegenueber dem Gewinn). Cron-Reporter koennen
    die Schwelle in einer Zeile pruefen (``if quote >= 25: ...``) ohne
    manuellen Bytes-Vergleich mit :func:`database_size_bytes`. Fuer
    Trend-Reports ueber Monate ist die Prozent-Achse robuster als die
    Bytes-Achse: eine wachsende Sammlung skaliert die Bytes-Achse
    natuerlicherweise hoch, waehrend die Prozent-Achse den
    Fragmentierungs-Zustand unabhaengig von der Groesse zeigt.

    Reuse-Pfad: berechnet als ``free_bytes() / database_size_bytes() *
    100`` aus den bereits vorhandenen Helpern (single-source-of-truth
    fuer Freilist und Gesamt-Bytes, keine parallele PRAGMA-Auswertung,
    konsistent zu ``free_bytes``/``used_bytes``). Der Aufruf ist
    idempotent und liest nur Metadaten (kein Tabellen-Scan), ist damit
    sicher im Cron-Reporter zusammen mit :func:`database_size_bytes` /
    :func:`free_bytes` / :func:`used_bytes` in einer einzigen
    Health-Check-Rundreise aufrufbar.

    Bei einer frisch angelegten (leeren) DB kollabiert
    ``fragmentierungs_quote_prozent`` auf ``0.0`` (kein Free-Anteil,
    spiegelt die ``free_bytes == 0``-Grenzfall-Konvention). Nach einem
    ``VACUUM`` faellt der Wert erneut auf ``0.0`` (Freilist wieder
    leer, spiegelt die vacuum-Idempotenz-Konvention). Bei
    ``database_size_bytes == 0`` (theoretisch nur bei einer abgebrochenen
    Datei-Anlage, praktisch nie erreicht) liefert die Funktion
    ``None`` statt Division-by-Zero - spiegelt die None-Konvention der
    Streuungs-Achsen in :mod:`stats` (``koordinaten_radius_variationskoeffizient_prozent``,
    ``variationskoeffizient_bytes_prozent``), die bei fehlender Bezugs-
    groesse ebenfalls ``None`` zurueckgeben statt einer irrefuehrenden 0.
    """
    total = database_size_bytes(conn)
    if total <= 0:
        return None
    return free_bytes(conn) / total * 100.0


def vacuum(conn: sqlite3.Connection) -> tuple[int, int]:
    """Fuehrt ``VACUUM`` aus; gibt (bytes_vorher, bytes_nachher) zurueck.

    Schreibt die DB-Datei komplett neu, gibt Speicherplatz frei und defragmentiert.
    Erfordert keine offene Transaktion; SQLite oeffnet/schliesst sie selbst.
    """
    before = database_size_bytes(conn)
    conn.execute("VACUUM")
    after = database_size_bytes(conn)
    return before, after


def analyze(conn: sqlite3.Connection) -> int:
    """Fuehrt ``ANALYZE`` aus; gibt die Zahl der erfassten ``sqlite_stat1``-Eintraege zurueck.

    ``ANALYZE`` sammelt Verteilungs-Kennzahlen ueber alle Indizes und legt sie in
    der internen Tabelle ``sqlite_stat1`` ab. Der Query-Planner nutzt sie, um die
    selektivere von zwei alternativen Index-Strategien zu waehlen - z.B. bei
    Filter-Kombinationen aus :func:`ObjectRepo.list_objects`, die ueber mehrere
    Spalten gleichzeitig filtern. Sinnvoll nach groesseren Datenaenderungen
    (Migration, Stapel-Import, Massenarchivierung) und vor ``VACUUM`` im
    Wartungsfenster, weil ``VACUUM`` die DB komplett neu schreibt, aber die
    Statistiken nicht aktualisiert. Idempotent; mehrfacher Aufruf veraendert nur
    die Statistik, nicht die Nutzdaten. Spiegelt :func:`vacuum` als zweite
    optimierende Wartungsoperation: ``VACUUM`` reduziert die Datei-Groesse,
    ``ANALYZE`` verbessert die Query-Plaene.
    """
    conn.execute("ANALYZE")
    conn.commit()
    row = conn.execute(
        "SELECT COUNT(*) FROM sqlite_master WHERE name='sqlite_stat1'"
    ).fetchone()
    if not row[0]:
        return 0
    return int(conn.execute("SELECT COUNT(*) FROM sqlite_stat1").fetchone()[0])


def optimize(conn: sqlite3.Connection) -> int:
    """Fuehrt ``PRAGMA optimize`` aus; gibt die Zahl der ``sqlite_stat1``-Eintraege zurueck.

    ``PRAGMA optimize`` ist die SQLite-empfohlene periodische Wartungs-Operation
    auf der Query-Planner-Achse und spiegelt :func:`analyze` als selektive
    Variante: waehrend ``ANALYZE`` immer eine vollstaendige Verteilungs-
    Erfassung ueber alle Indizes erzwingt (unabhaengig davon, ob sich die
    Tabellen-Inhalte seit dem letzten Lauf merklich geaendert haben),
    untersucht ``PRAGMA optimize`` zunaechst die Tabellen und fuehrt
    ``ANALYZE`` nur dort aus, wo SQLite die bestehenden Statistiken als
    veraltet einstuft (z.B. nach merklicher Aenderung der Zeilenzahl seit dem
    letzten Lauf; die Heuristik liegt in den Header-Kommentaren der SQLite-
    Quellen unter ``sqlite3Optimize`` dokumentiert). Damit ist ``PRAGMA
    optimize`` die leichtgewichtige Operation fuer regelmaessige Wartungs-
    Cron-Jobs (taeglich/wochentags ohne Performance-Einbruch), waehrend
    ``ANALYZE`` als manueller Voll-Refresh nach Migration / Stapel-Import /
    Massenarchivierung gedacht ist. Idempotent: zwei Aufrufe in Folge sind
    sicher; SQLite ueberspringt die zweite Iteration komplett, weil die
    Statistiken bereits frisch sind. Liefert die Anzahl der vorhandenen
    Index-Statistik-Eintraege zurueck - spiegelt :func:`analyze` im Rueckgabe-
    Format, damit beide Operationen austauschbar in CLI/JSON-Reportern sind.
    """
    conn.execute("PRAGMA optimize")
    conn.commit()
    row = conn.execute(
        "SELECT COUNT(*) FROM sqlite_master WHERE name='sqlite_stat1'"
    ).fetchone()
    if not row[0]:
        return 0
    return int(conn.execute("SELECT COUNT(*) FROM sqlite_stat1").fetchone()[0])


def fts_integrity_check(conn: sqlite3.Connection) -> list[str]:
    """SQLite-FTS5-eigene Konsistenzpruefung des ``objects_fts``-Index.

    Spiegelt :func:`quick_check`/:func:`deep_check` (Page-/Index-Korruption der
    Basistabellen) und :func:`foreign_key_check` (referentielle Achse) auf die
    FTS-Achse: ``INSERT INTO objects_fts(objects_fts) VALUES('integrity-check')``
    laesst die FTS5-Engine ihre internen Segment-Strukturen gegen den
    Content-Table (``content='objects'``) abgleichen und meldet Inkonsistenzen
    als ``sqlite3.DatabaseError`` (typisch nach manueller DB-Edition mit
    ``PRAGMA foreign_keys=OFF``, JSON-Restore aus partiellen Backups oder
    abgebrochenen Migrations-Laeufen, die die FTS-Trigger nicht durchlaufen
    haben). Liefert ``[]`` bei intaktem FTS-Index, sonst die Fehler-Meldungen
    der Engine als String-Liste - spiegelt das Listen-Format von
    :func:`quick_check`/:func:`deep_check` exakt, damit Cron-Reporter und
    JSON-CLI-Pfade die gleiche Auswertung nutzen koennen.

    Behoben wird ein gemeldeter Schaden ueber :func:`fts_rebuild`, das den
    FTS-Index vollstaendig aus dem Content-Table neu aufbaut.

    Verwendet die FTS5-Variante ``('integrity-check', 1)``: das ``rank=1``-
    Argument schaltet die zusaetzliche Pruefung gegen den Content-Table
    (``content='objects'``) frei - ohne dieses Argument prueft FTS5 nur die
    internen Index-Strukturen (B-Tree-Konsistenz), nicht aber die Spiegelung
    zwischen Content-Table und Index-Eintraegen, sodass Trigger-Bypass-
    Inkonsistenzen unentdeckt blieben.
    """
    try:
        conn.execute(
            "INSERT INTO objects_fts(objects_fts, rank) VALUES('integrity-check', 1)"
        )
        return []
    except sqlite3.DatabaseError as exc:
        return [str(exc)]


def fts_optimize(conn: sqlite3.Connection) -> None:
    """Fuehrt ``INSERT INTO objects_fts(objects_fts) VALUES('optimize')`` aus.

    Spiegelt :func:`optimize` (Query-Planner-Statistiken) auf die FTS-Achse:
    waehrend ``PRAGMA optimize`` die ``sqlite_stat1``-Verteilungen pflegt,
    pflegt ``fts_optimize`` den FTS5-Segment-Layout. Nach vielen
    Update/Delete-Operationen liegt der FTS-Index fragmentiert in vielen
    kleinen Segmenten, die jede MATCH-Suche linear durchsuchen muss; die
    Optimize-Operation merged sie zu einem einzigen grossen Segment und
    macht die Suche deutlich schneller. Idempotent: zwei Aufrufe in Folge
    sind sicher; SQLite ueberspringt die zweite Iteration komplett, weil
    der Index bereits maximal kompakt ist.

    Geeignet fuer Wartungs-Cron neben :func:`optimize` und :func:`vacuum`:
    ``vacuum`` reduziert die Datei-Groesse, ``optimize`` die Query-Plaene,
    ``fts_optimize`` die FTS-Such-Latenz. Liefert ``None`` zurueck (kein
    sinnvolles Mass wie bei ``optimize``/``analyze`` - die Engine meldet
    weder die vorherige Segment-Zahl noch die neue im SQL-Interface).
    """
    conn.execute("INSERT INTO objects_fts(objects_fts) VALUES('optimize')")
    conn.commit()


def fts_rebuild(conn: sqlite3.Connection) -> int:
    """Baut den ``objects_fts``-Index vollstaendig aus den Inhalten neu auf.

    Spiegelt :func:`fts_integrity_check` als die zugehoerige Reparatur-
    Operation: wenn der Integrity-Check eine FTS-Inkonsistenz meldet (typisch
    nach manuellem Direkt-Insert in ``objects`` ohne die Insert-Trigger, nach
    JSON-Restore aus einem Backup, dessen FTS-Tabelle leer war, oder nach
    Schema-Aenderungen, die die FTS-Trigger nicht durchlaufen haben), stellt
    ``INSERT INTO objects_fts(objects_fts) VALUES('rebuild')`` den Index
    bit-genau aus dem Content-Table (``content='objects'``) wieder her.

    Liefert die Anzahl Zeilen in ``objects_fts`` nach dem Rebuild zurueck -
    spiegelt damit das Rueckgabe-Format von :func:`analyze`/:func:`optimize`
    (Zaehler) und macht den Erfolg fuer Cron-Reporter messbar (Anzahl muss
    der ``objects``-Zeilenzahl entsprechen).
    """
    conn.execute("INSERT INTO objects_fts(objects_fts) VALUES('rebuild')")
    conn.commit()
    return int(conn.execute("SELECT COUNT(*) FROM objects_fts").fetchone()[0])


def quick_check(conn: sqlite3.Connection) -> list[str]:
    """SQLite-eigene Konsistenzpruefung (Schnell-Variante).

    Liefert ``[]`` bei intakter DB; sonst eine Liste mit Befund-Strings,
    die SQLite zurueckgibt. Erkennt Korruption an Indizes/Bloeben, NICHT
    inhaltliche Inkonsistenzen (dafuer :func:`stonebook.db.integrity.check_integrity`).
    """
    rows = conn.execute("PRAGMA quick_check").fetchall()
    msgs = [r[0] for r in rows]
    return [] if msgs == ["ok"] else msgs


def deep_check(conn: sqlite3.Connection) -> list[str]:
    """SQLite-eigene Konsistenzpruefung (Voll-Variante, ``PRAGMA integrity_check``).

    Liefert ``[]`` bei intakter DB; sonst eine Liste mit Befund-Strings, die
    SQLite zurueckgibt. Spiegelt :func:`quick_check` exakt im Output-Format
    (Liste von Strings, leer = ok), aber laeuft die vollstaendige Pruefung der
    DB-Datei statt der schnellen Stichproben - inklusive Index-Konsistenz
    gegen die Basistabellen, NULL-Spalten mit NOT-NULL-Constraint und
    UNIQUE-Constraint-Verletzungen, die ``quick_check`` ueberspringt. Aequivalent
    zu ``quick_check`` fuer Cron/Health-Probe (gleiche Liste-Semantik), aber als
    deep-scan vor Backup, Release oder vor dem manuellen Wiederherstellungsplan
    geeignet. Performance: O(DB-Groesse) statt O(DB-Groesse) mit Sampling -
    fuer die StoneBook-DB im MB-Bereich vernachlaessigbar, fuer multi-GB-DBs
    aber merklich langsamer. Komplementaer zu :func:`foreign_key_check`
    (referentielle Achse, separate PRAGMA): zusammen decken die drei Funktionen
    die drei orthogonalen SQLite-Korruptions-Achsen ab - Page/Index-Schaden
    (quick_check), Voll-Pruefung inkl. UNIQUE/NOT-NULL (deep_check) und FK-
    Verletzungen (foreign_key_check).
    """
    rows = conn.execute("PRAGMA integrity_check").fetchall()
    msgs = [r[0] for r in rows]
    return [] if msgs == ["ok"] else msgs


def foreign_key_check(
    conn: sqlite3.Connection,
) -> list[tuple[str, int | None, str, int]]:
    """SQLite-eigene Foreign-Key-Pruefung (``PRAGMA foreign_key_check``).

    Liefert ``[]`` bei intakter DB; sonst eine Liste von
    ``(table, rowid, parent_table, fkid)``-Tupels - genau das Format, das
    SQLite zurueckgibt. Spiegelt :func:`quick_check` (Page-/Index-Korruption)
    auf die referentielle Achse: ``foreign_key_check`` erkennt verwaiste Zeilen,
    deren Foreign Key auf eine nicht (mehr) existierende Eltern-Zeile zeigt -
    unabhaengig davon, ob ``PRAGMA foreign_keys`` zur Schreibzeit aktiv war
    (genau die Faelle, die orphan_images / alias_to_missing aus
    :mod:`stonebook.db.integrity` ueber SQL-Joins ebenfalls finden, aber dort
    je Beziehung einzeln; ``foreign_key_check`` deckt alle drei
    Cascade-Beziehungen objects-images, objects-aliases, objects-ki_analysen
    in einem PRAGMA-Aufruf ab).

    ``rowid`` ist ``None`` fuer WITHOUT-ROWID-Tabellen (StoneBook hat keine,
    aber das Format gehoert zur Spezifikation); ``fkid`` ist der numerische
    Index des FK in der Constraint-Liste der Kind-Tabelle (vgl.
    ``PRAGMA foreign_key_list(<table>)``), damit bei Mehrfach-FKs eindeutig
    bleibt, welche Beziehung verletzt ist.
    """
    return [
        (r[0], r[1], r[2], r[3])
        for r in conn.execute("PRAGMA foreign_key_check").fetchall()
    ]


def db_file_bytes(db_file: Path) -> int:
    """Tatsaechliche Dateigroesse der SQLite-Datei in Bytes (oder 0, wenn fehlt)."""
    p = Path(db_file)
    return p.stat().st_size if p.is_file() else 0


def delete_orphan_images(conn: sqlite3.Connection) -> int:
    """Entfernt Bild-Eintraege, deren ``obj_id`` auf kein Objekt mehr verweist.

    Pendant zu ``IntegrityReport.orphan_images`` aus
    :mod:`stonebook.db.integrity`: dort wird das Problem erkannt, hier behoben.
    Im Normalbetrieb erzeugt das ``ON DELETE CASCADE`` der FK-Beziehung nie
    Orphans; sie entstehen durch ``PRAGMA foreign_keys=OFF`` (manuelle DB-
    Editierung, JSON-Restore aus partiellen Backups, fehlerhafte Migrations-
    skripte). Gibt die Anzahl tatsaechlich geloeschter Zeilen zurueck.
    """
    cur = conn.execute(
        "DELETE FROM images WHERE obj_id NOT IN (SELECT obj_id FROM objects)"
    )
    conn.commit()
    return cur.rowcount


def delete_orphan_ki_analysen(conn: sqlite3.Connection) -> int:
    """Entfernt KI-Analyse-Eintraege ohne zugehoeriges Objekt.

    Spiegelt :func:`delete_orphan_images` auf die ``ki_analysen``-Tabelle:
    auch hier sorgt ``ON DELETE CASCADE`` im Schema fuer Sauberkeit im
    regulaeren Betrieb; Orphans treten nur ueber die gleichen
    PRAGMA-OFF-Pfade auf. Pendant zu ``IntegrityReport.orphan_ki_analysen``.
    """
    cur = conn.execute(
        "DELETE FROM ki_analysen WHERE obj_id NOT IN (SELECT obj_id FROM objects)"
    )
    conn.commit()
    return cur.rowcount


def delete_dangling_aliases(conn: sqlite3.Connection) -> int:
    """Entfernt Alias-Eintraege, deren Kanon-Objekt fehlt.

    Pendant zu ``IntegrityReport.alias_to_missing``: in der regulaeren Anwendung
    (delete-Pfad ueber ObjectRepo) niemals erzeugt - das FK auf objects(obj_id)
    mit ON DELETE CASCADE haelt das sauber. Sie koennen aber durch JSON-Restore
    aus einem partiellen Backup (nur aliases-Tabelle ohne die zugehoerigen
    canonical-Objekte), direkte DB-Editierung mit PRAGMA foreign_keys=OFF oder
    fehlerhafte Migrations-Skripte entstehen. Gibt die Anzahl tatsaechlich
    geloeschter Zeilen zurueck.
    """
    cur = conn.execute(
        "DELETE FROM aliases WHERE canonical_id NOT IN (SELECT obj_id FROM objects)"
    )
    conn.commit()
    return cur.rowcount
