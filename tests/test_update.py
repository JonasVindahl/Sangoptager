import pytest

from sangoptager.update import file_sha256, is_newer, parse_sha256


@pytest.mark.parametrize("remote,current,expected", [
    ("v1.2.0", "1.1.0", True),
    ("v1.1.1", "1.1.0", True),
    ("2.0.0", "1.9.9", True),
    ("v1.1.0", "1.1.0", False),
    ("v1.0.9", "1.1.0", False),
    ("v1.10.0", "1.9.0", True),     # numerisk, ikke leksikografisk
    ("ugyldig-tag", "1.1.0", False),
    ("", "1.1.0", False),
])
def test_is_newer(remote, current, expected):
    assert is_newer(remote, current) is expected


# ── Udskiftning af installationen (i appens egen proces) ────────────────────

def _fake_install(tmp_path, version="1.0"):
    """Efterligner en PyInstaller-mappe: exe i roden, resten i _internal."""
    root = tmp_path / "install"
    (root / "_internal").mkdir(parents=True)
    (root / "Sangoptager.exe").write_text(f"exe {version}")
    (root / "_internal" / "qt.dll").write_text(f"dll {version}")
    return root


def _fake_download(tmp_path, version="2.0"):
    new = tmp_path / "ny"
    (new / "_internal").mkdir(parents=True)
    (new / "Sangoptager.exe").write_text(f"exe {version}")
    (new / "_internal" / "qt.dll").write_text(f"dll {version}")
    return new


def test_swap_replaces_files_and_keeps_old_aside(tmp_path):
    from sangoptager.update import BACKUP_SUFFIX, swap_in_new_version

    install = _fake_install(tmp_path)
    new = _fake_download(tmp_path)

    assert swap_in_new_version(str(new), str(install)) == 2
    assert (install / "Sangoptager.exe").read_text() == "exe 2.0"
    assert (install / "_internal" / "qt.dll").read_text() == "dll 2.0"
    # De gamle er flyttet til side, ikke overskrevet — det er dét, der gør at
    # filer i brug kan udskiftes på Windows
    assert (install / ("Sangoptager.exe" + BACKUP_SUFFIX)).read_text() == "exe 1.0"


def test_swap_keeps_users_own_files(tmp_path):
    """Den gamle robocopy /MIR slettede alt, der ikke var i kilden."""
    from sangoptager.update import swap_in_new_version

    install = _fake_install(tmp_path)
    (install / "mine noter.txt").write_text("vigtigt")
    swap_in_new_version(str(_fake_download(tmp_path)), str(install))
    assert (install / "mine noter.txt").read_text() == "vigtigt"


def test_swap_rolls_back_when_a_file_cannot_be_written(tmp_path, monkeypatch):
    """Halvfærdig installation er værre end ingen opdatering."""
    import shutil as _shutil

    from sangoptager.update import swap_in_new_version

    install = _fake_install(tmp_path)
    new = _fake_download(tmp_path)

    ægte_copy = _shutil.copy2
    kald = {"n": 0}

    def fejler_på_anden_fil(src, dst, *a, **kw):
        kald["n"] += 1
        if kald["n"] == 2:
            raise OSError("adgang nægtet")
        return ægte_copy(src, dst, *a, **kw)

    monkeypatch.setattr("sangoptager.update.shutil.copy2", fejler_på_anden_fil)
    with pytest.raises(OSError):
        swap_in_new_version(str(new), str(install))

    # Alt skal være som før forsøget
    assert (install / "Sangoptager.exe").read_text() == "exe 1.0"
    assert (install / "_internal" / "qt.dll").read_text() == "dll 1.0"


def test_cleanup_removes_leftovers_from_previous_update(tmp_path):
    from sangoptager.update import (
        BACKUP_SUFFIX,
        cleanup_old_versions,
        swap_in_new_version,
    )

    install = _fake_install(tmp_path)
    swap_in_new_version(str(_fake_download(tmp_path)), str(install))
    assert (install / ("Sangoptager.exe" + BACKUP_SUFFIX)).exists()

    assert cleanup_old_versions(str(install)) == 2
    assert not (install / ("Sangoptager.exe" + BACKUP_SUFFIX)).exists()
    # De nye filer må naturligvis ikke røres
    assert (install / "Sangoptager.exe").read_text() == "exe 2.0"


def test_swap_survives_a_leftover_backup(tmp_path):
    """Kunne den gamle sikkerhedskopi ikke slettes sidst, må opdateringen
    ikke gå i stå på den."""
    from sangoptager.update import BACKUP_SUFFIX, swap_in_new_version

    install = _fake_install(tmp_path)
    (install / ("Sangoptager.exe" + BACKUP_SUFFIX)).write_text("gammel rest")
    swap_in_new_version(str(_fake_download(tmp_path)), str(install))
    assert (install / "Sangoptager.exe").read_text() == "exe 2.0"


@pytest.mark.parametrize("text,expected", [
    ("a" * 64 + "  Sangoptager-windows.zip", "a" * 64),
    ("A" * 64, "a" * 64),                       # normaliseres til småt
    ("Sangoptager-windows.zip: " + "b" * 64, "b" * 64),
    ("ikke en hash", None),
    ("c" * 63, None),                           # for kort
])
def test_parse_sha256(text, expected):
    assert parse_sha256(text) == expected


@pytest.mark.parametrize("tag,current,expected", [
    ("v1.5.0", "1.5.0", True),    # exe blev udskiftet
    ("v1.5.0", "1.6.0", True),    # endnu nyere — også fint
    ("v1.5.0", "1.4.0", False),   # kører stadig den gamle → mislykkedes
    ("noget-vrøvl", "1.5.0", False),
])
def test_update_took_effect(tag, current, expected):
    from sangoptager.update import update_took_effect

    assert update_took_effect({"tag": tag}, current) is expected


def test_pending_marker_roundtrip(tmp_path, monkeypatch):
    """Markøren skal kunne skrives og læses. Læses den i samme proces, som
    skrev den (main_window rydder op efter en udskiftning der blev rullet
    tilbage), er den væk bagefter; ellers ville næste opstart advare om en
    opdatering, brugeren allerede har fået besked om."""
    import sangoptager.update as upd

    monkeypatch.setattr(upd, "_config_dir", lambda: str(tmp_path))
    assert upd.take_pending_update() is None      # ingen markør endnu

    upd.mark_update_pending("v1.5.0")
    marker = upd.take_pending_update()
    assert marker is not None and marker["tag"] == "v1.5.0"

    assert upd.take_pending_update() is None      # forbrugt


def test_file_sha256_matches_hashlib(tmp_path):
    import hashlib

    path = tmp_path / "fil.bin"
    data = b"sangoptager" * 1000
    path.write_bytes(data)
    assert file_sha256(str(path)) == hashlib.sha256(data).hexdigest()


# ── Oprydning efter manifest (U3) ───────────────────────────────────────────

def _strangers(install):
    """Uvedkommende filer med '.gammel' i navnet, som ikke er updaterens."""
    names = [
        "noter.gammel.txt",
        "Sangoptager.gammel.bak",
        "mine.gammel",
        "_internal/brugerens.gammel",
        "gammel-sang.mp3.gammel2",
        "qt.dll.gammelt",
        "Sangoptager.exe.gamle",
        "eksport/tekst.gammel",
    ]
    for rel in names:
        path = install / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("uvedkommende")
    return [install / rel for rel in names]


def test_cleanup_leaves_unrelated_gammel_files_alone(tmp_path):
    from sangoptager.update import cleanup_old_versions, swap_in_new_version

    install = _fake_install(tmp_path)
    strangers = _strangers(install)
    swap_in_new_version(str(_fake_download(tmp_path)), str(install))

    assert cleanup_old_versions(str(install)) == 2
    for path in strangers:
        assert path.exists(), path


def test_cleanup_without_manifest_deletes_nothing(tmp_path, monkeypatch):
    """Uden manifest og uden en netop gennemført opdatering røres intet."""
    import sangoptager.update as upd
    from sangoptager.update import BACKUP_SUFFIX, cleanup_old_versions

    monkeypatch.setattr(upd, "_config_dir", lambda: str(tmp_path / "config"))
    install = _fake_install(tmp_path)
    leftover = install / ("Sangoptager.exe" + BACKUP_SUFFIX)
    leftover.write_text("gammel")
    strangers = _strangers(install)

    assert cleanup_old_versions(str(install)) == 0
    assert leftover.exists()
    for path in strangers:
        assert path.exists(), path


def test_cleanup_after_update_by_a_version_without_manifest(
        tmp_path, monkeypatch):
    """Første opstart efter en opdatering, som en ældre version udførte.

    Den skrev intet manifest, men efterlod en sikkerhedskopi ved siden af
    hver fil, den udskiftede. Uden denne overgang ville omkring 250 filer
    blive liggende på brugerens disk til næste opdatering.
    """
    import json

    import sangoptager.update as upd
    from sangoptager.update import BACKUP_SUFFIX, cleanup_old_versions

    config = tmp_path / "config"
    config.mkdir()
    monkeypatch.setattr(upd, "_config_dir", lambda: str(config))
    monkeypatch.setattr(upd, "__version__", "1.5.0")
    (config / "opdatering_ventende.json").write_text(
        json.dumps({"tag": "v1.5.0", "fra": "1.4.0"}), "utf-8")

    install = _fake_install(tmp_path)
    exe_backup = install / ("Sangoptager.exe" + BACKUP_SUFFIX)
    dll_backup = install / "_internal" / ("qt.dll" + BACKUP_SUFFIX + "2")
    exe_backup.write_text("exe gammel")
    dll_backup.write_text("dll gammel")
    strangers = _strangers(install)

    assert cleanup_old_versions(str(install)) == 2
    assert not exe_backup.exists() and not dll_backup.exists()
    assert (install / "Sangoptager.exe").exists()
    for path in strangers:
        assert path.exists(), path
    # Markøren er ikke oprydningens at fjerne
    assert (config / "opdatering_ventende.json").exists()


def test_legacy_cleanup_needs_an_update_that_took_effect(
        tmp_path, monkeypatch):
    """En markør for en opdatering, der IKKE slog igennem, udløser ingen
    oprydning: så er .gammel-filerne måske den eneste kopi, der virker."""
    import json

    import sangoptager.update as upd
    from sangoptager.update import BACKUP_SUFFIX, cleanup_old_versions

    config = tmp_path / "config"
    config.mkdir()
    monkeypatch.setattr(upd, "_config_dir", lambda: str(config))
    monkeypatch.setattr(upd, "__version__", "1.4.0")
    (config / "opdatering_ventende.json").write_text(
        json.dumps({"tag": "v1.5.0", "fra": "1.4.0"}), "utf-8")

    install = _fake_install(tmp_path)
    leftover = install / ("Sangoptager.exe" + BACKUP_SUFFIX)
    leftover.write_text("gammel")

    assert cleanup_old_versions(str(install)) == 0
    assert leftover.exists()


def test_manifest_is_written_before_the_swap_touches_anything(
        tmp_path, monkeypatch):
    """Dør processen midt i udskiftningen, skal manifestet allerede ligge der."""
    import json
    import os as _os

    import sangoptager.update as upd

    install = _fake_install(tmp_path)
    seen = {}
    ægte_rename = _os.rename

    def first_rename(src, dst):
        if "manifest" not in seen:
            path = install / upd.SWAP_MANIFEST_NAME
            seen["manifest"] = json.loads(path.read_text("utf-8"))
        return ægte_rename(src, dst)

    monkeypatch.setattr("sangoptager.update.os.rename", first_rename)
    upd.swap_in_new_version(str(_fake_download(tmp_path)), str(install))

    listed = sorted(p.replace("\\", "/") for p in seen["manifest"]["filer"])
    assert listed == ["Sangoptager.exe", "_internal/qt.dll"]


def test_cleanup_keeps_a_backup_whose_original_is_gone(tmp_path):
    """Mangler originalen (fx en tilbagerulning, der ikke lykkedes helt), er
    sikkerhedskopien den eneste udgave af filen og må ikke slettes."""
    from sangoptager.update import (
        BACKUP_SUFFIX,
        cleanup_old_versions,
        swap_in_new_version,
    )

    install = _fake_install(tmp_path)
    swap_in_new_version(str(_fake_download(tmp_path)), str(install))
    (install / "Sangoptager.exe").unlink()
    only_copy = install / ("Sangoptager.exe" + BACKUP_SUFFIX)

    assert cleanup_old_versions(str(install)) == 1      # kun qt.dll.gammel
    assert only_copy.exists()


def test_cleanup_removes_manifest_when_done(tmp_path):
    import sangoptager.update as upd

    install = _fake_install(tmp_path)
    upd.swap_in_new_version(str(_fake_download(tmp_path)), str(install))
    upd.cleanup_old_versions(str(install))
    assert not (install / upd.SWAP_MANIFEST_NAME).exists()
    # Næste opstart: intet at gøre
    assert upd.cleanup_old_versions(str(install)) == 0


def test_cleanup_keeps_entries_it_could_not_delete(tmp_path, monkeypatch):
    """En backup der stadig er låst, skal prøves igen ved næste opstart."""
    import os as _os

    import sangoptager.update as upd

    install = _fake_install(tmp_path)
    upd.swap_in_new_version(str(_fake_download(tmp_path)), str(install))
    locked = str(install / ("Sangoptager.exe" + upd.BACKUP_SUFFIX))
    ægte_remove = _os.remove

    def låst(path):
        if path == locked:
            raise PermissionError("i brug")
        return ægte_remove(path)

    monkeypatch.setattr("sangoptager.update.os.remove", låst)
    assert upd.cleanup_old_versions(str(install)) == 1
    monkeypatch.setattr("sangoptager.update.os.remove", ægte_remove)

    assert _os.path.exists(locked)
    assert upd.cleanup_old_versions(str(install)) == 1
    assert not _os.path.exists(locked)


# ── Markøren for en opdatering der ikke slog igennem (U4) ────────────────────

def test_failed_update_marker_survives_until_version_is_reached(
        tmp_path, monkeypatch):
    """Tidligere forsvandt markøren ved første læsning, så 'Hent manuelt'
    kun blev vist ved hver anden opstart."""
    import sangoptager.update as upd

    monkeypatch.setattr(upd, "_config_dir", lambda: str(tmp_path))
    monkeypatch.setattr(upd, "__version__", "1.4.0")
    upd.mark_update_pending("v1.5.0")

    for _opstart in range(3):
        marker = upd.take_pending_update()
        assert marker is not None and marker["tag"] == "v1.5.0"
        assert not upd.update_took_effect(marker, "1.4.0")


def test_marker_is_removed_once_version_is_reached(tmp_path, monkeypatch):
    import sangoptager.update as upd

    monkeypatch.setattr(upd, "_config_dir", lambda: str(tmp_path))
    monkeypatch.setattr(upd, "__version__", "1.4.0")
    upd.mark_update_pending("v1.5.0")

    monkeypatch.setattr(upd, "__version__", "1.5.0")   # udskiftningen virkede
    marker = upd.take_pending_update()
    assert marker is not None and upd.update_took_effect(marker, "1.5.0")
    assert upd.take_pending_update() is None


def test_newer_completed_update_replaces_old_marker(tmp_path, monkeypatch):
    import sangoptager.update as upd

    monkeypatch.setattr(upd, "_config_dir", lambda: str(tmp_path))
    monkeypatch.setattr(upd, "__version__", "1.4.0")
    upd.mark_update_pending("v1.5.0")              # slog ikke igennem
    assert upd.take_pending_update()["tag"] == "v1.5.0"

    upd.mark_update_pending("v1.6.0")              # ny opdatering forsøges
    monkeypatch.setattr(upd, "__version__", "1.6.0")
    assert upd.take_pending_update()["tag"] == "v1.6.0"
    assert upd.take_pending_update() is None


def test_clear_pending_update_removes_the_marker(tmp_path, monkeypatch):
    """Rulles udskiftningen tilbage, er der ingen fejlet opdatering at melde
    ved næste opstart. Hovedvinduet fjerner da markøren udtrykkeligt."""
    import sangoptager.update as upd

    monkeypatch.setattr(upd, "_config_dir", lambda: str(tmp_path))
    monkeypatch.setattr(upd, "__version__", "1.4.0")
    upd.mark_update_pending("v1.5.0")
    assert upd.take_pending_update() is not None     # læsning fjerner den ikke

    upd.clear_pending_update()
    assert upd.take_pending_update() is None
    upd.clear_pending_update()                       # tåler at den er væk
