"""Verify installed signed builds with synthetic data on an isolated Android emulator."""
from copy import deepcopy
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

PACKAGE = os.environ["PACKAGE_NAME"]
APP_DATA = f"/data/user/0/{PACKAGE}"
DOWNLOADS = "/sdcard/Download"
LEGACY_BACKUP = "opentune-backup.json"
BACKUP = "RLN-Music-Player-backup.json"
TEMP = Path(os.environ["RUNNER_TEMP"]) / "rln-58-device"
TEMP.mkdir(exist_ok=True)
DATA_FILES = (
    "files/queue.json",
    "files/library.json",
    "files/history.json",
    "shared_prefs/settings.xml",
    "shared_prefs/rln_upgrade_probe.xml",
)


def adb(*args, check=True, timeout=30):
    """Run ADB with its runner-selected serial."""
    return subprocess.run(
        ("adb", *args), check=check, timeout=timeout, text=True,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    ).stdout.replace("\r", "")


def verify_launch():
    adb("shell", "input", "keyevent", "KEYCODE_WAKEUP")
    adb("shell", "wm", "dismiss-keyguard")
    result = adb("shell", "am", "start", "-W", "-n", f"{PACKAGE}/com.opentune.MainActivity")
    assert re.search(r"^Status: ok$", result, re.M), result
    for _ in range(15):
        if adb("shell", "pidof", PACKAGE, check=False).strip().isdigit():
            return
        time.sleep(1)
    raise AssertionError("The installed app did not remain running")


def first_install():
    dump = adb("shell", "dumpsys", "package", PACKAGE)
    result = re.search(r"^\s*firstInstallTime=(.+)$", dump, re.M)
    assert result, "The package has no first install time"
    return result[1]


def uid():
    value = adb("shell", "stat", "-c", "%u", APP_DATA).strip()
    assert value.isdigit(), f"Unexpected application owner {value!r}"
    return value


def fixture(marker):
    song = {"videoId": "rlnQaTest01", "title": f"RLN QA {marker}", "artist": "RLN"}
    return {
        "files/queue.json": {"songs": [song], "index": 0, "positionMs": 2500},
        "files/library.json": {"playlists": [{"id": f"rln-{marker}", "name": f"RLN {marker}", "songs": [song]}]},
        "files/history.json": [dict(song, playedAt=1760000000000, listenedMs=10000 if marker == "retained" else 14000)],
        "shared_prefs/settings.xml": {
            "ui": {"welcome": "SEEN", "liteChecked": True, "reduceAnimation": True},
            "playback": {"autoplay": marker == "legacy"},
        },
        "shared_prefs/rln_upgrade_probe.xml": marker,
    }


def seed(data):
    adb("shell", "am", "force-stop", PACKAGE)
    owner = uid()
    adb("shell", f"mkdir -p '{APP_DATA}/files' '{APP_DATA}/shared_prefs'; "
        f"chown '{owner}:{owner}' '{APP_DATA}/files' '{APP_DATA}/shared_prefs'")
    for path, model in data.items():
        local = TEMP / Path(path).name
        if path.endswith(".xml"):
            root = ET.Element("map")
            key = "state_v2" if path.endswith("settings.xml") else "marker"
            ET.SubElement(root, "string", name=key).text = json.dumps(model) if key == "state_v2" else model
            ET.ElementTree(root).write(local, encoding="utf-8", xml_declaration=True)
        else:
            local.write_text(json.dumps(model))
        adb("push", str(local), f"{APP_DATA}/{path}")
        adb("shell", f"chown '{owner}:{owner}' '{APP_DATA}/{path}'; "
            f"chmod 600 '{APP_DATA}/{path}'; restorecon '{APP_DATA}/{path}'")


def read_state(path):
    raw = adb("exec-out", "cat", f"{APP_DATA}/{path}")
    if path.endswith("settings.xml"):
        return json.loads(ET.fromstring(raw).findtext("string[@name='state_v2']"))
    if path.endswith(".xml"):
        return ET.fromstring(raw).findtext("string[@name='marker']")
    return json.loads(raw)


def assert_data(data):
    def assert_subset(actual, expected):
        if isinstance(expected, dict):
            for key, value in expected.items():
                assert key in actual, f"Missing field {key}"
                assert_subset(actual[key], value)
        elif isinstance(expected, list):
            assert len(actual) == len(expected), (actual, expected)
            for value, expected_value in zip(actual, expected):
                assert_subset(value, expected_value)
        else:
            assert actual == expected, (actual, expected)

    for path in DATA_FILES:
        assert_subset(read_state(path), data[path])


def wait_for(predicate, description, seconds=45):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        result = predicate()
        if result is not None and result is not False:
            return result
        time.sleep(0.7)
    raise AssertionError(f"Timed out waiting for {description}")


def ui_tree():
    try:
        # Removing the previous dump prevents matching a stale window after a timeout.
        adb("shell", "rm", "-f", "/data/local/tmp/rln-58-ui.xml")
        adb("shell", "uiautomator", "dump", "/data/local/tmp/rln-58-ui.xml", timeout=15)
        dump = adb("exec-out", "cat", "/data/local/tmp/rln-58-ui.xml", timeout=5)
        (TEMP / "latest-ui.xml").write_text(dump)
        return ET.fromstring(dump)
    except (subprocess.SubprocessError, ET.ParseError):
        return None


def ui_element(labels, tree, *, actionable=False, node_filter=None):
    if tree is None:
        return None
    wanted = {label.casefold() for label in labels}
    parents = {child: parent for parent in tree.iter() for child in parent} if actionable else {}
    for node in tree.iter("node"):
        if node_filter is not None and not node_filter(node):
            continue
        values = (node.get("text", "").strip(), node.get("content-desc", "").strip())
        if not any(value.casefold() in wanted for value in values):
            continue
        target = node
        if actionable:
            # Compose frequently exposes the label on a child of the clickable Surface.
            while target is not None and target.get("enabled") != "false" and target.get("clickable") != "true":
                target = parents.get(target)
            if target is None or target.get("enabled") == "false":
                continue
        coords = [int(value) for value in re.findall(r"\d+", target.get("bounds", ""))]
        if len(coords) == 4 and coords[0] < coords[2] and coords[1] < coords[3]:
            return ((coords[0] + coords[2]) // 2, (coords[1] + coords[3]) // 2)
    return None


def tap_point(point):
    adb("shell", "input", "tap", *map(str, point))


def tap(*labels):
    def point():
        tree = ui_tree()
        return ui_element(labels, tree, actionable=True) or ui_element(labels, tree)

    tap_point(wait_for(point, "/".join(labels)))


def tap_action(labels, description, window, node_filter):
    point = wait_for(lambda: ui_element(labels, window(), actionable=True, node_filter=node_filter), description)
    tap_point(point)


def save_navigation_evidence(tree, stage):
    folder = Path(os.environ["RUNNER_TEMP"]) / "rln-58-ui-gate"
    folder.mkdir(exist_ok=True)
    name = f"{time.monotonic_ns()}-{stage}"
    if tree is not None:
        ET.ElementTree(tree).write(folder / (name + ".xml"), encoding="utf-8", xml_declaration=True)
    with (folder / (name + ".png")).open("wb") as screenshot:
        subprocess.run(["adb", "exec-out", "screencap", "-p"], stdout=screenshot, timeout=10, check=True)


def open_settings_menu():
    # The transient offline banner can move the app header between an XML
    # dump and input injection. Re-observe the target and the actual navigation
    # result, even if a tap arrives during another layout shift.
    previous = None
    deadline = time.monotonic() + 55
    while time.monotonic() < deadline:
        tree = ui_tree()
        if ui_element(("Search settings",), tree):
            save_navigation_evidence(tree, "settings-open")
            return
        target = "Settings"
        point = ui_element((target,), tree, actionable=True)
        if point is None:
            target = "Account and settings"
            point = ui_element((target,), tree, actionable=True)
        current = (target, point)
        if point is not None and current == previous:
            print(f"Settings navigation tap {target} at {point}", flush=True)
            tap_point(point)
            previous = None
        else:
            previous = current
        time.sleep(0.35)
    save_navigation_evidence(ui_tree(), "settings-timeout")
    raise AssertionError("Timed out navigating from Home to the searchable Settings screen")


def open_setting(title):
    adb("shell", "am", "force-stop", PACKAGE)
    verify_launch()
    open_settings_menu()
    tap("Search settings")

    def search_focused():
        tree = ui_tree()
        return tree is not None and any(
            node.get("package") == PACKAGE and node.get("focused") == "true"
            and node.get("class") == "android.widget.EditText" for node in tree.iter("node")
        )

    wait_for(search_focused, "focus in Settings search", seconds=15)
    adb("shell", "input", "text", title.replace(" ", "%s"))
    # The search box itself now has the same text as the result being clicked.
    tap_action((title,), f"Settings result {title}", ui_tree, lambda node: (
        node.get("package") == PACKAGE and node.get("class") == "android.widget.TextView"
    ))
    wait_for(documents_tree, f"Android document picker after {title}")


def document_node(node, resource=None):
    if not node.get("package", "").endswith(".documentsui"):
        return False
    return resource is None or node.get("resource-id", "").partition(":id/")[2] == resource


def documents_tree():
    tree = ui_tree()
    if tree is not None and any(document_node(node) for node in tree.iter("node")):
        return tree
    return None


def document_container(tree, resource):
    if tree is None:
        return None
    return next((node for node in tree.iter("node") if document_node(node, resource)), None)


def downloads_open(tree):
    toolbar = document_container(tree, "toolbar")
    return ui_element(("Downloads",), toolbar, node_filter=lambda node: (
        document_node(node) and node.get("class") == "android.widget.TextView"
    )) is not None


def open_downloads_if_needed():
    tree = wait_for(documents_tree, "Android document picker")
    if downloads_open(tree):
        return
    if document_container(tree, "roots_list") is None:
        tap_action(("Show roots", "Open navigation drawer"), "DocumentsUI roots menu", documents_tree, document_node)
    tap_action(("Downloads",), "Downloads root in DocumentsUI",
               lambda: document_container(documents_tree(), "roots_list"),
               lambda node: document_node(node, "title"))
    wait_for(lambda: downloads_open(documents_tree()), "Downloads header in DocumentsUI")


def document_name_present(name):
    return ui_element((name,), documents_tree(), node_filter=lambda node: (
        document_node(node, "title") and node.get("class") == "android.widget.EditText"
    ))


def read_backup(name):
    result = adb("exec-out", "cat", f"{DOWNLOADS}/{name}", check=False)
    try:
        doc = json.loads(result)
    except json.JSONDecodeError:
        return None
    assert doc["version"] == 1 and doc["app"] == "RLN Music Player", doc
    assert set(doc) >= {"settings", "history", "library"}, doc
    return doc


def export_backup(name, marker):
    adb("shell", "rm", "-f", f"{DOWNLOADS}/{name}")
    open_setting("Export data")
    wait_for(lambda: document_name_present(name), f"default export filename {name}")
    open_downloads_if_needed()
    tap_action(("Save",), "enabled DocumentsUI save button", documents_tree,
               lambda node: document_node(node, "button1"))
    doc = wait_for(lambda: read_backup(name), f"saved backup {name}")
    assert doc["settings"]["playback"]["autoplay"] is (marker == "legacy")
    assert f"rln-{marker}" in {p["id"] for p in doc["library"]["playlists"]}
    assert any(h["listenedMs"] == (14000 if marker == "legacy" else 10000) for h in doc["history"])
    return doc


def verify_backup():
    export_backup(BACKUP, "retained")
    open_setting("Import data")
    open_downloads_if_needed()
    tap_action((LEGACY_BACKUP,), "legacy backup file in Downloads", documents_tree,
               lambda node: document_node(node, "title") and node.get("class") == "android.widget.TextView")
    # Check that the signed app persisted the imported preferences, playlist and history,
    # distinct from the fixtures used for the in-place upgrade checks.
    wait_for(
        lambda: any(entry["id"] == "rln-legacy" for entry in read_state("files/library.json")["playlists"])
        and any(entry["listenedMs"] == 14000 for entry in read_state("files/history.json"))
        and read_state("shared_prefs/settings.xml")["playback"]["autoplay"] is True,
        "persisted legacy settings, playlist and history",
    )
    print("New backup filename and import of a backup exported by signed build 57 verified", flush=True)


def apk(version, mode):
    if version == 57:
        return f"baseline/RLN-Global-1.2.5-build57-{mode}.apk"
    return f"dist/RLN-Global-1.2.6-build58-{mode}.apk"


def verify_install_matrix(probe):
    adb("root")
    adb("wait-for-device")
    assert adb("shell", "id", "-u").strip() == "0", "Use a disposable root-capable emulator"
    adb("shell", "cmd", "connectivity", "airplane-mode", "enable")
    adb("shell", "settings", "put", "global", "window_animation_scale", "0")
    adb("shell", "settings", "put", "global", "transition_animation_scale", "0")
    adb("shell", "settings", "put", "global", "animator_duration_scale", "0")
    for start in ("control", "beta"):
        for target in ("control", "beta"):
            probe.event("matrix path", source=f"{start} 57", target=f"{target} 58")
            print(f"Starting {start} 57 → {target} 58", flush=True)
            # Fresh sandbox between the four paths; every replacement within a path is -r.
            if adb("shell", "pm", "path", PACKAGE, check=False).startswith("package:"):
                assert "Success" in adb("uninstall", PACKAGE)
            assert "Success" in adb("install", "-g", apk(57, start), timeout=90)
            verify_launch()
            seed(fixture("legacy"))
            probe.event("export legacy backup", variant=f"{start} 57")
            export_backup(BACKUP, "legacy")
            # Build 57 exports with the current name. Keep a distinct legacy-named
            # copy for the import check after 58 writes its own export.
            adb("shell", "mv", f"{DOWNLOADS}/{BACKUP}", f"{DOWNLOADS}/{LEGACY_BACKUP}")
            print(f"{start} 57 exported and verified {LEGACY_BACKUP}", flush=True)
            retained = fixture("retained")
            seed(retained)
            installed_at, owner = first_install(), uid()
            opposite = "beta" if target == "control" else "control"
            previous = f"{start} 57"
            for mode in (target, opposite):
                replacement = f"{mode} 58"
                probe.event("replace APK in place", source=previous, target=replacement)
                adb("shell", "am", "force-stop", PACKAGE)
                assert "Success" in adb("install", "-r", apk(58, mode), timeout=90)
                dump = adb("shell", "dumpsys", "package", PACKAGE)
                assert re.search(r"\bversionCode=58\b", dump), "Android did not install build 58"
                assert first_install() == installed_at
                assert uid() == owner
                assert_data(retained)
                verify_launch()
                adb("shell", "am", "force-stop", PACKAGE)
                assert_data(retained)
                print(f"{previous} → {replacement} with data preserved", flush=True)
                previous = replacement
            probe.event("verify named export and legacy restore", variant=previous)
            verify_backup()
            probe.event("matrix path passed", source=f"{start} 57", target=f"{target} 58")
            print(f"Completed {start} 57 → {target} 58 including variant replacement and backup roundtrip", flush=True)


def verify_with_evidence():
    diagnostics = runpy.run_path(str(Path(__file__).with_name("diagnose-build57-ui.py")))
    driver = sys.modules[__name__]
    probe = diagnostics["Probe"](driver, TEMP.parent / "rln-58-ui-gate")
    raw_tree = driver.ui_tree

    def observed_tree():
        tree = raw_tree()
        # The probe redacts its copy. Keep the document-picker labels for the test.
        probe.tree = lambda: deepcopy(tree)
        probe.observe_tree()
        return tree

    driver.adb = probe.traced_adb
    driver.ui_tree = observed_tree
    driver.save_navigation_evidence = probe.finish_navigation
    try:
        verify_install_matrix(probe)
    except Exception as error:
        probe.event("matrix failed", error=type(error).__name__)
        raise
    finally:
        probe.collect()


if __name__ == "__main__":
    verify_with_evidence()
