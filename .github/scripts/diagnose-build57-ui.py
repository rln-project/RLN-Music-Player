"""Reproduce the build 57 gate's Control 56 Settings navigation with synthetic data."""
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import time
import xml.etree.ElementTree as ET


LABELS = {
    "Account and settings", "Settings", "Search settings", "Home", "Quick picks",
    "You're offline", "Try again", "RLN QA legacy", "Close app", "Wait",
    "RLN Music Player isn't responding",
}
ANR_SECTIONS = re.compile(r"^----- (?:pid \d+ at [\d: .+-]+|end \d+) -----$")
STACK = re.compile(
    r"\s*(?:at [\w.$<>]+\((?:[\w.$-]+:\d+|Native method|Unknown Source|unavailable)\)"
    r"|native: #\d+ pc [0-9a-f]+ /[\w./-]+(?: \([\w.$:+<> -]+\))?"
    r"|\| sysTid=\d+(?: [\w= -]+)?"
    r"|- (?:locked|waiting on|waiting to lock) <0x[0-9a-f]+> "
    r"\(a [\w.$]+\)(?: held by thread \d+)?)\s*", re.I
)
LOG_TAGS = (
    "*:S", "ActivityManager:I", "ActivityTaskManager:I", "AndroidRuntime:E",
    "InputDispatcher:I", "am_anr:I", "am_proc_start:I", "am_proc_died:I",
    "am_activity_launch_time:I",
)


def load_driver():
    spec = importlib.util.spec_from_file_location("build57", Path(__file__).with_name("verify-build57.py"))
    driver = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(driver)
    return driver


def anr_reason(line):
    for reason in ("does not have a focused window", "Input dispatching timed out",
                   "Broadcast of Intent", "executing service",
                   "Context.startForegroundService()", "ContentProvider not responding"):
        if reason.lower() in line.lower():
            wait = re.search(r"\bWaited (\d{1,8})ms\b", line)
            return reason + (f" ({wait[1]} ms)" if wait else "")
    return "details omitted"


def system_events(text, package):
    """Keep structured system events and stack frames, omitting log message payloads."""
    related_anr = False
    app_crashes = set()
    for line in text.splitlines():
        match = re.match(
            r"^\s*(?P<stamp>\d+(?:\.\d+)?)\s+(?P<pid>\d+)\s+(?P<tid>\d+)\s+"
            r"[A-Z]\s+(?P<tag>\w+)\s*:\s*(?P<message>.*)$", line,
        )
        if not match:
            continue
        stamp, pid, tid, tag, message = match.groups()
        prefix = f"{stamp} {pid} {tid} {tag}"
        if tag == "ActivityManager" and message.startswith("ANR in "):
            related_anr = message.split()[2:3] == [package]
        if (tag == "am_anr" and package in message.split(",")) or (
            tag == "ActivityManager" and related_anr and message.startswith(("ANR in ", "Reason:"))
        ):
            yield f"{prefix} {package}: {anr_reason(message)}"
        elif tag != "AndroidRuntime" and re.search(rf"\b{re.escape(package)}\b", message):
            yield f"{prefix} {package}: {anr_reason(message)}"
        elif tag == "AndroidRuntime":
            process = re.fullmatch(r"Process: ([\w.]+), PID: (\d+)", message)
            if process and process.groups() == (package, pid):
                app_crashes.add(pid)
                yield f"{prefix} {package}: fatal exception"
            elif pid in app_crashes and STACK.fullmatch(message):
                yield f"{prefix} {message}"


def last_anr(text, package):
    if not re.search(rf"\b{re.escape(package)}\b", text):
        return
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("Reason:"):
            yield "Reason: " + anr_reason(line)
        elif re.fullmatch(r"(?:PID: \d+|ANR time: [\d:./ +-]+)", line):
            yield line


def app_threads(text, package):
    """Retain only stack records in the app process, never command or log payloads."""
    active = False
    header = None
    for line in text.splitlines():
        if line.startswith("----- pid") or line.startswith("----- end"):
            active = False
            header = line if ANR_SECTIONS.fullmatch(line) else None
        elif line.startswith("Cmd line: "):
            active = line == f"Cmd line: {package}"
            if active:
                if header is not None:
                    yield header
                yield line
        elif active:
            thread = re.fullmatch(r'"[^"]*" (?:daemon )?prio=\d+ tid=(\d+) (\w+).*', line)
            if thread:
                name = '"main" ' if line.startswith('"main" ') else ""
                yield f"{name}tid={thread[1]} state={thread[2]}"
            elif STACK.fullmatch(line):
                yield line


def safe_hierarchy(tree):
    for node in tree.iter("node"):
        for attr in ("text", "content-desc"):
            if node.get(attr, "") not in LABELS:
                node.set(attr, "")
    return tree


def is_anr(tree):
    return any(node.get("package") == "android" and node.get("resource-id") == "android:id/aerr_wait"
               for node in tree.iter("node"))


class Probe:
    def __init__(self, driver, folder):
        self.driver = driver
        self.folder = folder
        self.folder.mkdir(exist_ok=True)
        self.adb = driver.adb
        self.tree = driver.ui_tree
        self.started = time.monotonic_ns()
        self.dumps = 0

    def event(self, stage, **details):
        with (self.folder / "timeline.jsonl").open("a") as out:
            print(json.dumps({"elapsed_ms": (time.monotonic_ns() - self.started) // 1_000_000,
                              "unix_ms": time.time_ns() // 1_000_000, "stage": stage, **details}), file=out)

    def traced_adb(self, *args, **kwargs):
        tracked = args[:3] in {
            ("shell", "am", "start"), ("shell", "am", "force-stop"),
            ("shell", "input", "tap"), ("shell", "uiautomator", "dump"),
        }
        operation = " ".join(args[1:3])
        if tracked:
            details = {"point": args[3:5]} if args[1:3] == ("input", "tap") else {}
            self.event(operation + " start", **details)
        try:
            result = self.adb(*args, **kwargs)
        except subprocess.SubprocessError as error:
            if tracked:
                self.event(operation + " failed", error=type(error).__name__)
            raise
        if tracked:
            fields = dict(re.findall(r"^(Status|TotalTime|WaitTime): (ok|timeout|\d+)$", result, re.M))
            if operation == "uiautomator dump":
                fields["dump_written"] = "hierchary dumped to:" in result.lower()
            self.event(operation + " returned", **fields)
        return result

    def screenshot(self, name):
        with (self.folder / f"{name}.png").open("wb") as file:
            subprocess.run(("adb", "exec-out", "screencap", "-p"), stdout=file, timeout=10, check=True)

    def observe_tree(self):
        tree = self.tree()
        self.dumps += 1
        if tree is None:
            self.event("hierarchy unavailable")
            return None
        self.event(
            "hierarchy", index=self.dumps,
            account=self.driver.ui_element(("Account and settings",), tree, actionable=True),
            settings=self.driver.ui_element(("Settings",), tree, actionable=True),
            search=self.driver.ui_element(("Search settings",), tree),
            anr=is_anr(tree),
        )
        ET.ElementTree(safe_hierarchy(tree)).write(self.folder / f"ui-{self.dumps:03d}.xml", encoding="utf-8")
        if is_anr(tree):
            raise AssertionError("Android displayed an ANR before Settings responsiveness was confirmed")
        return tree

    def finish_navigation(self, tree, stage):
        self.event(stage)

    def capture(self, name, capture):
        try:
            lines = list(capture())
            (self.folder / name).write_text("\n".join(lines) + "\n" if lines else "")
            self.event("capture", artifact=name, records=len(lines))
        except subprocess.SubprocessError as error:
            self.event("capture unavailable", artifact=name, error=type(error).__name__)

    def traces(self):
        files = self.adb("shell", "ls", "-1t", "/data/anr", check=False, timeout=5).splitlines()
        for filename in files[:8]:
            if re.fullmatch(r"anr_[\w.-]+", filename):
                trace = self.adb("shell", "head", "-c", "1000000", f"/data/anr/{filename}", timeout=5)
                yield from app_threads(trace, self.driver.PACKAGE)

    def collect(self):
        try:
            self.screenshot("terminal")
        except subprocess.SubprocessError as error:
            self.event("screenshot unavailable", error=type(error).__name__)
        self.capture("focused-window.txt", lambda: (
            line for line in self.adb("shell", "dumpsys", "window", "windows", timeout=10).splitlines()
            if re.fullmatch(r"\s*(?:mCurrentFocus|mFocusedApp)=(?:null|[\w.$ /{}-]+)", line)
        ))
        self.capture("logcat.txt", lambda: system_events(
            self.adb("logcat", "-b", "main", "-b", "system", "-b", "events", "-b", "crash",
                     "-v", "epoch", "-d", "-t", "5000", *LOG_TAGS, timeout=12), self.driver.PACKAGE
        ))
        self.capture("last-anr.txt", lambda: last_anr(
            self.adb("shell", "dumpsys", "activity", "lastanr", timeout=10), self.driver.PACKAGE
        ))
        self.capture("anr-app-stacks.txt", self.traces)

    def run(self):
        driver = self.driver
        self.adb("root")
        self.adb("wait-for-device")
        assert self.adb("shell", "id", "-u").strip() == "0", "Use a disposable root-capable emulator"
        self.adb("shell", "cmd", "connectivity", "airplane-mode", "enable")
        for setting in ("window_animation_scale", "transition_animation_scale", "animator_duration_scale"):
            self.adb("shell", "settings", "put", "global", setting, "0")
        assert "Success" in self.adb("install", "-g", driver.apk(56, "control"), timeout=90)
        driver.adb = self.traced_adb
        driver.ui_tree = self.observe_tree
        driver.save_navigation_evidence = self.finish_navigation
        self.event("first launch")
        driver.verify_launch()
        self.event("seed synthetic legacy data")
        driver.seed(driver.fixture("legacy"))
        self.adb("shell", "rm", "-f", f"{driver.DOWNLOADS}/{driver.LEGACY_BACKUP}")
        driver.adb("shell", "am", "force-stop", driver.PACKAGE)
        self.event("launch before Settings")
        driver.verify_launch()
        driver.open_settings_menu()
        driver.tap("Search settings")

        def search_focused():
            tree = driver.ui_tree()
            return tree is not None and any(
                node.get("package") == driver.PACKAGE and node.get("focused") == "true"
                and node.get("class") == "android.widget.EditText" for node in tree.iter("node")
            )

        driver.wait_for(search_focused, "focus in Settings search", seconds=15)
        self.event("Settings responded to input")


if __name__ == "__main__":
    probe = Probe(load_driver(), Path(os.environ["RUNNER_TEMP"]) / "rln-57-ui-diagnostics")
    try:
        probe.run()
    except (AssertionError, subprocess.SubprocessError) as error:
        probe.event("probe failed", error=type(error).__name__)
        raise SystemExit("Control 56 did not complete Settings navigation; see the diagnostic artifact") from None
    finally:
        probe.collect()
