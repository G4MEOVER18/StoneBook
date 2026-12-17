"""DB-Wartung: vacuum, Groesse, quick_check, foreign_key_check, Orphan-Cleanup."""

from stonebook.db.database import open_db
from stonebook.db.maintenance import (
    analyze,
    database_size_bytes,
    db_file_bytes,
    deep_check,
    delete_dangling_aliases,
    delete_orphan_images,
    delete_orphan_ki_analysen,
    foreign_key_check,
    fragmentierungs_quote_prozent,
    free_bytes,
    free_page_count,
    fts_integrity_check,
    fts_optimize,
    fts_rebuild,
    optimize,
    page_count,
    quick_check,
    used_bytes,
    vacuum,
)
from stonebook.db.repository import ObjectRepo


def test_database_size_und_dateigroesse_positiv(tmp_path):
    f = tmp_path / "x.sqlite3"
    c = open_db(f)
    try:
        assert database_size_bytes(c) > 0
        assert db_file_bytes(f) > 0
    finally:
        c.close()


def test_quick_check_neu_angelegte_db_ok(tmp_path):
    c = open_db(tmp_path / "ok.sqlite3")
    try:
        assert quick_check(c) == []
    finally:
        c.close()


def test_vacuum_verkleinert_db_nach_loesch(tmp_path):
    c = open_db(tmp_path / "v.sqlite3")
    repo = ObjectRepo(c)
    try:
        # Genug Objekte anlegen, damit nach dem Loeschen Free-Pages anfallen
        for i in range(1, 401):
            repo.create(
                f"OBJ_{i:04d}",
                Name=f"Name {i}" * 50,
                Reaktionshinweis="Wartungs-Test " * 50,
            )
        bytes_voll = database_size_bytes(c)
        # Alles loeschen → Free-Pages
        c.execute("DELETE FROM objects")
        c.commit()
        assert free_page_count(c) > 0
        before, after = vacuum(c)
        # VACUUM defragmentiert und gibt die Free-Pages frei
        assert after <= before
        assert after < bytes_voll
        assert free_page_count(c) == 0
    finally:
        c.close()


def test_page_count_leere_db_positiv(tmp_path):
    """Frisch angelegte DB hat mindestens eine allokierte Seite.

    Spiegelt database_size_bytes > 0 auf der Seiten-Achse: SQLite legt
    beim Anlegen der Datei mindestens den Header und eine Katalog-Seite
    an. Der genaue Wert ist SQLite-Version- und Schema-abhaengig, aber
    strikt positiv - eine DB mit page_count == 0 wuerde eine leere Datei
    ohne Header bedeuten und ist nur waehrend eines abgebrochenen
    Erstellungs-Pfads moeglich.
    """
    c = open_db(tmp_path / "empty.sqlite3")
    try:
        assert page_count(c) > 0
    finally:
        c.close()


def test_page_count_stimmt_mit_database_size_bytes_durch_page_size(tmp_path):
    """Konsistenz-Invariante: page_count == database_size_bytes / page_size.

    page_count ist der Seiten-Zaehler, database_size_bytes die Bytes-Form
    (page_count * page_size); beide Kennzahlen muessen strikt zusammen-
    passen, damit Wartungs-Reporter die Seiten- und Bytes-Achsen ohne
    Divergenz nebeneinander zeigen koennen. Reuse-Path-Sanity: nach dem
    Refactoring nutzt database_size_bytes den page_count-Helper als
    single-source-of-truth, statt PRAGMA page_count parallel abzufragen -
    dieser Test bewacht die Konsistenz gegen Regressionen.
    """
    c = open_db(tmp_path / "v.sqlite3")
    repo = ObjectRepo(c)
    try:
        # Genug Datenmenge, dass mehrere Seiten belegt werden.
        for i in range(1, 201):
            repo.create(f"OBJ_{i:04d}", Name=f"Name {i}" * 50)
        page_size = int(c.execute("PRAGMA page_size").fetchone()[0])
        assert page_count(c) > 1
        assert database_size_bytes(c) == page_count(c) * page_size
    finally:
        c.close()


def test_page_count_ist_hoechstens_gleich_und_nie_kleiner_free_page_count(tmp_path):
    """Rand-Achsen-Invariante: page_count >= free_page_count.

    Die Freilist ist per Definition eine Teilmenge der allokierten Seiten,
    daher ist page_count die Obergrenze fuer free_page_count. Spiegelt
    die free_bytes <= database_size_bytes-Invariante auf die Seiten-Ebene
    und schuetzt gegen kuenstlich manipulierte PRAGMA-Werte, bei denen
    ``freelist_count`` groesser als ``page_count`` sein koennte.
    """
    c = open_db(tmp_path / "v.sqlite3")
    repo = ObjectRepo(c)
    try:
        for i in range(1, 201):
            repo.create(f"OBJ_{i:04d}", Name=f"Name {i}" * 50)
        # Nach Loesch-Zyklus liegt Freilist > 0.
        c.execute(
            "DELETE FROM objects WHERE substr(obj_id, -1) IN ('0','1','2','3','4')"
        )
        c.commit()
        assert free_page_count(c) > 0
        assert page_count(c) >= free_page_count(c)
        # Nach VACUUM ist die Freilist leer; page_count kann strikt groesser sein
        # (die verbliebenen Objekte belegen weiterhin Seiten).
        vacuum(c)
        assert free_page_count(c) == 0
        assert page_count(c) > 0
    finally:
        c.close()


def test_free_bytes_leere_db_ist_null(tmp_path):
    """Frisch angelegte DB hat keine Freilist-Eintraege - free_bytes == 0.

    Spiegelt free_page_count == 0 auf der Bytes-Achse: eine leere DB hat
    keine geloeschten Seiten, die zurueckgewonnen werden koennten.
    """
    c = open_db(tmp_path / "empty.sqlite3")
    try:
        assert free_bytes(c) == 0
    finally:
        c.close()


def test_free_bytes_stimmt_mit_free_page_count_mal_page_size(tmp_path):
    """Konsistenz-Invariante: free_bytes == free_page_count * page_size.

    free_bytes ist die Bytes-Form von free_page_count auf der Freilist-
    Achse; beide Kennzahlen muessen strikt zusammenpassen, damit
    Wartungs-Reporter beide Achsen gleichzeitig zeigen koennen ohne
    Divergenz zwischen Seiten-Zaehler und Bytes-Zaehler.
    """
    c = open_db(tmp_path / "v.sqlite3")
    repo = ObjectRepo(c)
    try:
        for i in range(1, 401):
            repo.create(
                f"OBJ_{i:04d}",
                Name=f"Name {i}" * 50,
                Reaktionshinweis="Wartungs-Test " * 50,
            )
        c.execute("DELETE FROM objects")
        c.commit()
        page_size = int(c.execute("PRAGMA page_size").fetchone()[0])
        assert free_page_count(c) > 0
        assert free_bytes(c) == free_page_count(c) * page_size
        # Nach VACUUM ist die Freilist leer, entsprechend auch die Bytes-Achse.
        vacuum(c)
        assert free_page_count(c) == 0
        assert free_bytes(c) == 0
    finally:
        c.close()


def test_free_bytes_ist_hoechstens_database_size_bytes(tmp_path):
    """free_bytes darf nie groesser sein als die logische Gesamt-Groesse.

    Konsistenz-Invariante zwischen den beiden Rand-Achsen (Netto-Nutzung
    = total - free): die Freilist ist per Definition eine Teilmenge der
    allokierten Seiten und kann daher nie mehr Bytes beziffern als die
    ganze DB-Datei ausmacht - schuetzt gegen Rechen-Fehler in der
    free_bytes-Formel bei kuenstlich manipulierten PRAGMA-Werten.
    """
    c = open_db(tmp_path / "v.sqlite3")
    repo = ObjectRepo(c)
    try:
        for i in range(1, 201):
            repo.create(f"OBJ_{i:04d}", Name=f"Name {i}" * 50)
        c.execute(
            "DELETE FROM objects WHERE substr(obj_id, -1) IN ('0','1','2','3','4')"
        )
        c.commit()
        assert free_bytes(c) <= database_size_bytes(c)
    finally:
        c.close()


def test_used_bytes_leere_db_ist_database_size_bytes(tmp_path):
    """Frisch angelegte DB hat keine Freilist - used_bytes == database_size_bytes.

    Grenzfall-Konvention: ohne Freilist gibt es keinen Abzug, die
    tatsaechliche Nutzung faellt mit der Gesamt-Groesse zusammen. Spiegelt
    die free_bytes == 0-Konvention auf die used-Achse (total - 0 == total).
    """
    c = open_db(tmp_path / "empty.sqlite3")
    try:
        assert used_bytes(c) == database_size_bytes(c)
        # Und die used/free-Zerlegung geht auf: total = used + free.
        assert used_bytes(c) + free_bytes(c) == database_size_bytes(c)
    finally:
        c.close()


def test_used_bytes_ist_total_minus_free(tmp_path):
    """Konsistenz-Invariante: used_bytes == database_size_bytes - free_bytes.

    Klassische df/du-Triplett-Zerlegung total = used + free auf die
    SQLite-DB-Ebene: die drei Rand-Achsen der Datei-Belegung muessen
    strikt auf einander passen, damit Wartungs-Reporter alle drei
    gleichzeitig zeigen koennen ohne Divergenz.
    """
    c = open_db(tmp_path / "v.sqlite3")
    repo = ObjectRepo(c)
    try:
        for i in range(1, 401):
            repo.create(
                f"OBJ_{i:04d}",
                Name=f"Name {i}" * 50,
                Reaktionshinweis="Wartungs-Test " * 50,
            )
        c.execute("DELETE FROM objects")
        c.commit()
        assert free_bytes(c) > 0
        # Kern-Invariante (used = total - free) direkt gegen die Helper-Formel:
        assert used_bytes(c) == database_size_bytes(c) - free_bytes(c)
        # Und die Additivitaet (total = used + free) als Roundtrip:
        assert used_bytes(c) + free_bytes(c) == database_size_bytes(c)
    finally:
        c.close()


def test_used_bytes_nach_vacuum_stabil_gegen_fragmentierung(tmp_path):
    """Nach VACUUM ist die Freilist wieder leer - used == total (kein Free-Abzug).

    Damit ist used_bytes der stabilste der drei Werte gegenueber
    Fragmentierungs-Schwankungen: waehrend total_bytes und free_bytes
    durch Insert-Delete-Zyklen schwanken (total waechst, free waechst
    ebenfalls), zeigt used_bytes die tatsaechliche Nutzdaten-Menge, die
    sich nach dem VACUUM erneut mit total_bytes deckt.
    """
    c = open_db(tmp_path / "v.sqlite3")
    repo = ObjectRepo(c)
    try:
        for i in range(1, 201):
            repo.create(f"OBJ_{i:04d}", Name=f"Name {i}" * 50)
        c.execute(
            "DELETE FROM objects WHERE substr(obj_id, -1) IN ('0','1','2','3','4')"
        )
        c.commit()
        assert free_bytes(c) > 0  # Fragmentierung nach Delete-Zyklus
        vacuum(c)
        # Nach VACUUM: Freilist leer, used == total (spiegelt die
        # Idempotenz-Konvention von vacuum auf die used-Achse).
        assert free_bytes(c) == 0
        assert used_bytes(c) == database_size_bytes(c)
    finally:
        c.close()


def test_fragmentierungs_quote_prozent_leere_db_ist_null(tmp_path):
    """Frisch angelegte DB hat keine Freilist-Eintraege - Quote == 0.0.

    Grenzfall-Konvention: eine leere DB kann keine Fragmentierung
    beziffern (kein Free-Anteil abzuziehen), die Quote kollabiert auf
    0.0 - spiegelt die free_bytes == 0-Grenzfall-Konvention auf die
    Prozent-Achse. Wichtig: der Wert bleibt strikt 0.0 (nicht None),
    weil die DB-Datei zwar leer, aber angelegt ist - der Divisor
    (database_size_bytes) ist > 0.
    """
    c = open_db(tmp_path / "empty.sqlite3")
    try:
        quote = fragmentierungs_quote_prozent(c)
        assert quote is not None
        assert quote == 0.0
    finally:
        c.close()


def test_fragmentierungs_quote_prozent_ist_free_geteilt_durch_total_mal_100(tmp_path):
    """Konsistenz-Invariante: quote == free_bytes / database_size_bytes * 100.

    Die Prozent-Achse ist die skalen-unabhaengige Sicht auf die Bytes-
    Achse; beide Kennzahlen muessen strikt zusammenpassen, damit
    Wartungs-Reporter absolute und relative Fragmentierung parallel
    zeigen koennen ohne Divergenz. Reuse-Path-Sanity: nach dem
    Refactoring nutzt die Prozent-Achse die bereits vorhandenen
    Helper (free_bytes / database_size_bytes) als single-source-of-
    truth, statt PRAGMA-Werte parallel abzufragen - dieser Test
    bewacht die Konsistenz gegen Regressionen.
    """
    c = open_db(tmp_path / "v.sqlite3")
    repo = ObjectRepo(c)
    try:
        for i in range(1, 401):
            repo.create(
                f"OBJ_{i:04d}",
                Name=f"Name {i}" * 50,
                Reaktionshinweis="Wartungs-Test " * 50,
            )
        c.execute("DELETE FROM objects")
        c.commit()
        assert free_bytes(c) > 0
        total = database_size_bytes(c)
        assert total > 0
        quote = fragmentierungs_quote_prozent(c)
        assert quote is not None
        # Kern-Formel (Bytes-Achse -> Prozent-Achse) exakt gegen Helper-Werte:
        assert quote == free_bytes(c) / total * 100.0
        # Range-Invariante: Quote liegt in [0, 100] (Freilist ist Teilmenge der
        # Gesamt-Bytes, deshalb kann free_bytes / total * 100 nie > 100 sein).
        assert 0.0 <= quote <= 100.0
    finally:
        c.close()


def test_fragmentierungs_quote_prozent_nach_vacuum_null(tmp_path):
    """Nach VACUUM ist die Freilist wieder leer - Quote faellt erneut auf 0.0.

    Spiegelt die vacuum-Idempotenz-Konvention auf die Prozent-Achse:
    nach dem Neuschreiben der DB-Datei ist der Free-Anteil weg,
    entsprechend faellt die Fragmentierungs-Quote unabhaengig vom
    vorherigen Wert auf 0.0 (kein persistenter Offset). Bewacht damit
    den Cron-Reporter-Vertrag "unmittelbar nach VACUUM ist die Quote
    strikt 0" gegen Regressionen.
    """
    c = open_db(tmp_path / "v.sqlite3")
    repo = ObjectRepo(c)
    try:
        for i in range(1, 201):
            repo.create(f"OBJ_{i:04d}", Name=f"Name {i}" * 50)
        c.execute(
            "DELETE FROM objects WHERE substr(obj_id, -1) IN ('0','1','2','3','4')"
        )
        c.commit()
        assert fragmentierungs_quote_prozent(c) > 0
        vacuum(c)
        assert free_bytes(c) == 0
        assert fragmentierungs_quote_prozent(c) == 0.0
    finally:
        c.close()


def test_deep_check_neu_angelegte_db_ok(tmp_path):
    """Frisch angelegte DB hat keine Korruption (spiegelt quick_check)."""
    c = open_db(tmp_path / "deep_ok.sqlite3")
    try:
        assert deep_check(c) == []
    finally:
        c.close()


def test_deep_check_findet_quick_check_subset(tmp_path):
    """deep_check meldet auf der intakten DB exakt das gleiche wie quick_check
    (beide leer); dies fixiert die Kontrakt-Symmetrie der zwei Selbst-Pruefungen.
    """
    c = open_db(tmp_path / "deep_eq.sqlite3")
    ObjectRepo(c).create("OBJ_0001", Name="Test")
    try:
        assert deep_check(c) == quick_check(c) == []
    finally:
        c.close()


def test_deep_check_idempotent(tmp_path):
    """Wiederholter Aufruf darf weder DB-State noch Ergebnis veraendern."""
    c = open_db(tmp_path / "deep_idem.sqlite3")
    ObjectRepo(c).create("OBJ_0001", Name="Test")
    try:
        first = deep_check(c)
        second = deep_check(c)
        assert first == second == []
        assert (
            c.execute("SELECT Name FROM objects WHERE obj_id='OBJ_0001'").fetchone()[
                "Name"
            ]
            == "Test"
        )
    finally:
        c.close()


def test_foreign_key_check_neu_angelegte_db_ok(tmp_path):
    """Frisch migrierte DB hat keine FK-Verletzungen (Schema mit ON DELETE CASCADE)."""
    c = open_db(tmp_path / "fk_ok.sqlite3")
    try:
        assert foreign_key_check(c) == []
    finally:
        c.close()


def test_foreign_key_check_orphan_image_erkannt(tmp_path):
    """``PRAGMA foreign_key_check`` erkennt Orphans, die durch deaktivierte
    Foreign-Keys eingefuegt wurden - die ueblichen Faelle aus JSON-Restore
    partieller Backups, direkter DB-Editierung oder fehlerhaften Migrations-
    skripten. Spiegelt das ``orphan_images``-Pattern aus
    :mod:`stonebook.db.integrity`, aber auf SQLite-PRAGMA-Ebene statt SQL-Join.
    """
    c = open_db(tmp_path / "fk_orph.sqlite3")
    try:
        # FK deaktivieren, um den Orphan-Pfad zu simulieren (regulaer wuerde
        # SQLite den Insert mit aktivem PRAGMA blockieren). PRAGMA wirkt nur
        # ausserhalb von Transaktionen, daher Commit zwischen den Schritten.
        c.commit()
        c.execute("PRAGMA foreign_keys = OFF")
        c.execute(
            "INSERT INTO images (obj_id, kategorie, rel_path) VALUES (?, ?, ?)",
            ("OBJ_0099_ghost", "Kamera", "objects/OBJ_0099/foto.jpg"),
        )
        c.commit()
        c.execute("PRAGMA foreign_keys = ON")
        rows = foreign_key_check(c)
        # Genau eine Verletzung: images-Zeile zeigt auf nicht existentes objects.
        assert len(rows) == 1
        table, rowid, parent, fkid = rows[0]
        assert table == "images"
        assert parent == "objects"
        assert isinstance(rowid, int)
        assert isinstance(fkid, int)
    finally:
        c.close()


def test_foreign_key_check_idempotent(tmp_path):
    """Wiederholter Aufruf darf weder DB-State noch Ergebnis veraendern."""
    c = open_db(tmp_path / "fk_idem.sqlite3")
    ObjectRepo(c).create("OBJ_0001", Name="Test")
    try:
        first = foreign_key_check(c)
        second = foreign_key_check(c)
        assert first == second == []
        # Daten ueberleben
        assert (
            c.execute("SELECT Name FROM objects WHERE obj_id='OBJ_0001'").fetchone()[
                "Name"
            ]
            == "Test"
        )
    finally:
        c.close()


def _insert_orphan_image(
    c, obj_id="OBJ_0099_ghost", rel_path="objects/OBJ_0099/foto.jpg"
):
    """Erzeugt ein verwaistes Bild ueber den FK-OFF-Pfad (Simulation von Korrekt-DB-Editierung)."""
    c.commit()
    c.execute("PRAGMA foreign_keys = OFF")
    c.execute(
        "INSERT INTO images (obj_id, kategorie, rel_path) VALUES (?, ?, ?)",
        (obj_id, "Kamera", rel_path),
    )
    c.commit()
    c.execute("PRAGMA foreign_keys = ON")


def _insert_orphan_ki_analyse(c, obj_id="OBJ_0099_ghost"):
    c.commit()
    c.execute("PRAGMA foreign_keys = OFF")
    c.execute(
        "INSERT INTO ki_analysen (obj_id, zeitpunkt, modell, antwort_json) "
        "VALUES (?, ?, ?, ?)",
        (obj_id, "2025-01-01 00:00:00", "claude-sonnet-4-6", "{}"),
    )
    c.commit()
    c.execute("PRAGMA foreign_keys = ON")


def _insert_dangling_alias(c, alias_id="OBJ_9999", canonical_id="OBJ_0099_ghost"):
    c.commit()
    c.execute("PRAGMA foreign_keys = OFF")
    c.execute(
        "INSERT INTO aliases (alias_id, canonical_id, merge_quelle) VALUES (?, ?, ?)",
        (alias_id, canonical_id, "test"),
    )
    c.commit()
    c.execute("PRAGMA foreign_keys = ON")


def test_delete_orphan_images_entfernt_nur_orphans(tmp_path):
    c = open_db(tmp_path / "orph.sqlite3")
    repo = ObjectRepo(c)
    try:
        repo.create("OBJ_0001")
        c.execute(
            "INSERT INTO images (obj_id, kategorie, rel_path) VALUES (?, ?, ?)",
            ("OBJ_0001", "Kamera", "objects/OBJ_0001/x.jpg"),
        )
        c.commit()
        _insert_orphan_image(c)
        deleted = delete_orphan_images(c)
        assert deleted == 1
        # Echtes Bild bleibt
        assert c.execute("SELECT COUNT(*) FROM images").fetchone()[0] == 1
    finally:
        c.close()


def test_delete_orphan_images_leer_no_op(tmp_path):
    c = open_db(tmp_path / "clean.sqlite3")
    try:
        assert delete_orphan_images(c) == 0
    finally:
        c.close()


def test_delete_orphan_ki_analysen_entfernt_nur_orphans(tmp_path):
    c = open_db(tmp_path / "orph_ki.sqlite3")
    repo = ObjectRepo(c)
    try:
        repo.create("OBJ_0001")
        c.execute(
            "INSERT INTO ki_analysen (obj_id, zeitpunkt, modell, antwort_json) "
            "VALUES (?, ?, ?, ?)",
            ("OBJ_0001", "2025-01-01 00:00:00", "claude-sonnet-4-6", "{}"),
        )
        c.commit()
        _insert_orphan_ki_analyse(c)
        deleted = delete_orphan_ki_analysen(c)
        assert deleted == 1
        assert c.execute("SELECT COUNT(*) FROM ki_analysen").fetchone()[0] == 1
    finally:
        c.close()


def test_delete_dangling_aliases_entfernt_nur_dangling(tmp_path):
    c = open_db(tmp_path / "dang.sqlite3")
    repo = ObjectRepo(c)
    try:
        repo.create("OBJ_0001")
        # Gueltiger Alias auf existierendes Objekt
        c.execute(
            "INSERT INTO aliases (alias_id, canonical_id, merge_quelle) "
            "VALUES (?, ?, ?)",
            ("OBJ_0002", "OBJ_0001", "merge"),
        )
        c.commit()
        _insert_dangling_alias(c)
        deleted = delete_dangling_aliases(c)
        assert deleted == 1
        assert c.execute("SELECT COUNT(*) FROM aliases").fetchone()[0] == 1
    finally:
        c.close()


def test_orphan_cleanup_macht_foreign_key_check_sauber(tmp_path):
    """Nach delete_orphan_images darf foreign_key_check keine Verletzung mehr melden."""
    c = open_db(tmp_path / "fixed.sqlite3")
    try:
        _insert_orphan_image(c)
        assert len(foreign_key_check(c)) == 1
        delete_orphan_images(c)
        assert foreign_key_check(c) == []
    finally:
        c.close()


def test_analyze_erzeugt_sqlite_stat1_eintraege(tmp_path):
    """ANALYZE legt sqlite_stat1 an und liefert die Zahl der Eintraege."""
    c = open_db(tmp_path / "an.sqlite3")
    repo = ObjectRepo(c)
    try:
        # Mehrere Objekte, damit der Planner ueberhaupt Index-Verteilungen sammelt
        for i in range(1, 21):
            repo.create(
                f"OBJ_{i:04d}",
                Name=f"Stueck {i}",
                Mineral_Primaer="Quarz" if i % 2 else "Calcit",
            )
        n = analyze(c)
        # ANALYZE muss mindestens einen Stat-Eintrag pro genutztem Index liefern
        assert n > 0
        # sqlite_stat1 ist materialisiert
        assert (
            c.execute(
                "SELECT 1 FROM sqlite_master WHERE name='sqlite_stat1'"
            ).fetchone()
            is not None
        )
        # Daten ueberleben unangetastet
        assert c.execute("SELECT COUNT(*) FROM objects").fetchone()[0] == 20
    finally:
        c.close()


def test_analyze_leere_db_kein_crash(tmp_path):
    """ANALYZE auf einer frisch initialisierten DB ohne Inhalte bleibt unkritisch."""
    c = open_db(tmp_path / "an_leer.sqlite3")
    try:
        n = analyze(c)
        # Ohne Daten liefert SQLite typisch 0 Stat-Eintraege; auf jeden Fall >= 0
        assert n >= 0
        assert quick_check(c) == []
    finally:
        c.close()


def test_analyze_idempotent(tmp_path):
    """Mehrfacher ANALYZE-Aufruf liefert dieselbe Anzahl Stat-Eintraege."""
    c = open_db(tmp_path / "an_idem.sqlite3")
    repo = ObjectRepo(c)
    try:
        for i in range(1, 11):
            repo.create(f"OBJ_{i:04d}", Mineral_Primaer="Quarz")
        first = analyze(c)
        second = analyze(c)
        assert first == second
        assert quick_check(c) == []
    finally:
        c.close()


def test_optimize_leere_db_kein_crash(tmp_path):
    """PRAGMA optimize auf einer frisch initialisierten DB ist sicher.

    Spiegelt test_analyze_leere_db_kein_crash auf die selektive Variante.
    """
    c = open_db(tmp_path / "opt_leer.sqlite3")
    try:
        n = optimize(c)
        assert n >= 0
        assert quick_check(c) == []
    finally:
        c.close()


def test_optimize_konsistent_mit_analyze(tmp_path):
    """Nach ANALYZE liefert PRAGMA optimize denselben Statistik-Stand.

    PRAGMA optimize ist die selektive Variante - nach einer vorhergehenden
    vollstaendigen ANALYZE auf unveraendertem Datenbestand bleibt der
    sqlite_stat1-Stand stabil; beide Funktionen melden dieselbe Eintragsanzahl.
    """
    c = open_db(tmp_path / "opt_konsistent.sqlite3")
    repo = ObjectRepo(c)
    try:
        for i in range(1, 21):
            repo.create(
                f"OBJ_{i:04d}",
                Name=f"Stueck {i}",
                Mineral_Primaer="Quarz" if i % 2 else "Calcit",
            )
        analyze_count = analyze(c)
        optimize_count = optimize(c)
        assert optimize_count == analyze_count
        assert quick_check(c) == []
    finally:
        c.close()


def test_optimize_idempotent(tmp_path):
    """Mehrfacher PRAGMA-optimize-Aufruf bleibt stabil und liefert dasselbe."""
    c = open_db(tmp_path / "opt_idem.sqlite3")
    repo = ObjectRepo(c)
    try:
        for i in range(1, 11):
            repo.create(f"OBJ_{i:04d}", Mineral_Primaer="Quarz")
        first = optimize(c)
        second = optimize(c)
        assert first == second
        assert quick_check(c) == []
    finally:
        c.close()


def test_fts_integrity_check_leere_db_ok(tmp_path):
    """FTS-Integrity-Check auf frischer DB ohne Inhalte ist sauber.

    Spiegelt :func:`test_deep_check_neu_angelegte_db_ok` auf die FTS-Achse:
    leere Tabellen erzeugen einen leeren FTS-Index, der per Definition
    konsistent zum Content-Table ist. Output-Vertrag: leere Liste = OK.
    """
    c = open_db(tmp_path / "fts_ok.sqlite3")
    try:
        assert fts_integrity_check(c) == []
    finally:
        c.close()


def test_fts_integrity_check_nach_inserts_ok(tmp_path):
    """Nach regulaeren Inserts pflegen die Trigger den FTS-Index konsistent."""
    c = open_db(tmp_path / "fts_inserts.sqlite3")
    repo = ObjectRepo(c)
    try:
        for i in range(1, 11):
            repo.create(
                f"OBJ_{i:04d}",
                Name=f"Stueck {i}",
                Mineral_Primaer="Quarz" if i % 2 else "Calcit",
                notizen="Test-Beschreibung",
            )
        assert fts_integrity_check(c) == []
        # Daten ueberleben unangetastet
        assert c.execute("SELECT COUNT(*) FROM objects").fetchone()[0] == 10
    finally:
        c.close()


def test_fts_integrity_check_idempotent(tmp_path):
    """Mehrfacher Aufruf bleibt stabil und meldet konsistent das gleiche."""
    c = open_db(tmp_path / "fts_idem.sqlite3")
    ObjectRepo(c).create("OBJ_0001", Name="Test", Mineral_Primaer="Quarz")
    try:
        first = fts_integrity_check(c)
        second = fts_integrity_check(c)
        assert first == second == []
    finally:
        c.close()


def test_fts_integrity_check_erkennt_kaputten_index(tmp_path):
    """Wenn der FTS-Index aus dem Sync mit objects laeuft, wird das gemeldet.

    Simuliert den Pfad ``manueller direkt-Insert in objects ohne die FTS-
    Trigger`` (typisch nach JSON-Restore aus einem partiellen Backup ohne FTS-
    Tabelle, oder nach Schema-Aenderungen). Der FTS-Integrity-Check muss die
    Diskrepanz erkennen und mindestens eine Meldung liefern.
    """
    c = open_db(tmp_path / "fts_broken.sqlite3")
    try:
        # Insert ohne FTS-Trigger: erst Trigger entfernen, dann einfuegen.
        c.execute("DROP TRIGGER objects_ai")
        c.execute("INSERT INTO objects(obj_id, Name) VALUES ('OBJ_X', 'Geist')")
        c.commit()
        messages = fts_integrity_check(c)
        assert messages != []
    finally:
        c.close()


def test_fts_optimize_leere_db_kein_crash(tmp_path):
    """FTS-Optimize auf einer leeren DB ist sicher; Index bleibt konsistent."""
    c = open_db(tmp_path / "fts_opt_leer.sqlite3")
    try:
        fts_optimize(c)
        assert fts_integrity_check(c) == []
    finally:
        c.close()


def test_fts_optimize_idempotent(tmp_path):
    """Mehrfacher FTS-Optimize bleibt stabil; Inhalte ueberleben unveraendert."""
    c = open_db(tmp_path / "fts_opt_idem.sqlite3")
    repo = ObjectRepo(c)
    try:
        for i in range(1, 11):
            repo.create(f"OBJ_{i:04d}", Mineral_Primaer="Quarz")
        fts_optimize(c)
        fts_optimize(c)
        assert fts_integrity_check(c) == []
        assert c.execute("SELECT COUNT(*) FROM objects").fetchone()[0] == 10
    finally:
        c.close()


def test_fts_rebuild_repariert_kaputten_index(tmp_path):
    """Rebuild stellt den FTS-Index aus objects wieder her; Integrity-Check OK.

    Spiegelt das ``check`` -> ``fix``-Pattern aus :func:`delete_orphan_images`/
    :func:`foreign_key_check` auf die FTS-Achse: erst Inkonsistenz feststellen,
    dann reparieren, dann erneut pruefen.
    """
    c = open_db(tmp_path / "fts_repair.sqlite3")
    try:
        c.execute("DROP TRIGGER objects_ai")
        c.execute("INSERT INTO objects(obj_id, Name) VALUES ('OBJ_X', 'Geist')")
        c.commit()
        assert fts_integrity_check(c) != []
        n = fts_rebuild(c)
        assert n == 1
        assert fts_integrity_check(c) == []
    finally:
        c.close()


def test_fts_rebuild_zaehler_passt_zu_objects(tmp_path):
    """Nach Rebuild stimmt die Zeilenzahl im FTS-Index mit objects ueberein."""
    c = open_db(tmp_path / "fts_count.sqlite3")
    repo = ObjectRepo(c)
    try:
        for i in range(1, 8):
            repo.create(f"OBJ_{i:04d}", Mineral_Primaer="Quarz")
        n = fts_rebuild(c)
        assert n == 7
        assert c.execute("SELECT COUNT(*) FROM objects_fts").fetchone()[0] == n
    finally:
        c.close()


def test_vacuum_quick_check_idempotent(tmp_path):
    """Mehrfach hintereinander VACUUM darf die DB-Pruefung nicht beschaedigen."""
    c = open_db(tmp_path / "i.sqlite3")
    ObjectRepo(c).create("OBJ_0001", Name="Test")
    try:
        vacuum(c)
        vacuum(c)
        assert quick_check(c) == []
        # Daten ueberleben
        assert (
            c.execute("SELECT Name FROM objects WHERE obj_id='OBJ_0001'").fetchone()[
                "Name"
            ]
            == "Test"
        )
    finally:
        c.close()
