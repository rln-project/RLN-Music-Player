"""Capture the signed Control 56 UI around the account-menu tap."""
import importlib.util
import os
from pathlib import Path
import subprocess
import time

spec = importlib.util.spec_from_file_location("build57", Path(__file__).with_name("verify-build57.py"))
driver = importlib.util.module_from_spec(spec)
spec.loader.exec_module(driver)
out = Path(os.environ["RUNNER_TEMP"]) / "rln-57-ui-diagnostics"
out.mkdir(exist_ok=True)


def snapshot(name):
    with (out / f"{name}.png").open("wb") as file:
        subprocess.run(["adb", "exec-out", "screencap", "-p"], stdout=file, check=True, timeout=15)
    tree = driver.ui_tree()
    if tree is None:
        (out / f"{name}.xml").write_text("<!-- uiautomator did not return a hierarchy -->\n")
    else:
        (out / f"{name}.xml").write_text((driver.TEMP / "latest-ui.xml").read_text())
    windows = driver.adb("shell", "dumpsys", "window", "windows")
    (out / f"{name}-focus.txt").write_text(
        "\n".join(line for line in windows.splitlines()
                  if any(word in line for word in ("mCurrentFocus", "mFocusedApp", "Window #", "mViewVisibility", "mFrame=")))
        + "\n"
    )
    return tree


def report_target(target, tree):
    if tree is None:
        return
    for node in tree.iter("node"):
        if target in (node.get("text"), node.get("content-desc")):
            print("Target:", {key: node.get(key) for key in ("text", "content-desc", "bounds", "class", "clickable", "enabled", "package")}, flush=True)


driver.adb("root")
driver.adb("wait-for-device")
assert driver.adb("shell", "id", "-u").strip() == "0"
driver.adb("shell", "cmd", "connectivity", "airplane-mode", "enable")
for setting in ("window_animation_scale", "transition_animation_scale", "animator_duration_scale"):
    driver.adb("shell", "settings", "put", "global", setting, "0")
(out / "display.txt").write_text(driver.adb("shell", "wm", "size") + driver.adb("shell", "wm", "density"))
assert "Success" in driver.adb("install", "-g", driver.apk(56, "control"), timeout=90)
driver.verify_launch()
driver.seed(driver.fixture("legacy"))
driver.verify_launch()
label = "Account and settings"
point = driver.wait_for(lambda: driver.ui_element((label,), driver.ui_tree()), label)
before = snapshot("01-home-before-tap")
report_target(label, before)
print(f"Original test tap: {point}", flush=True)
driver.tap_point(point)
after = snapshot("02-home-after-tap")
time.sleep(1)
settled = snapshot("03-home-settled-after-tap")
print("Settings after the original tap:", bool(driver.ui_element(("Settings",), settled or after)), flush=True)
if driver.ui_element(("Settings",), settled or after):
    driver.tap("Settings")
    snapshot("04-settings-from-original-menu")
else:
    driver.adb("shell", "am", "force-stop", driver.PACKAGE)
    driver.verify_launch()
    driver.tap("Explore")
    explore = snapshot("04-explore-before-tap")
    report_target(label, explore)
    report_target("Settings", explore)
    point = driver.ui_element((label, "Settings"), explore)
    if point:
        driver.tap_point(point)
        snapshot("05-explore-after-tap")
