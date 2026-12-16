"""Folder Agent watchdog integration. Only fixed commands run on the phone."""
import json
import re
import subprocess
import sys
import time

TITLE = "UCLRCDE phone status"
NOTICE = "Practice mode: use made-up details only."
ADDRESS = re.compile(r"Open in Chrome: (http://127\.0\.0\.1:([0-9]{1,5})/)")


def eligible():
    def read(command):
        return json.loads(subprocess.check_output(
            [command], timeout=8, stderr=subprocess.DEVNULL))

    battery = read("termux-battery-status")
    return (battery["status"].upper() in ("CHARGING", "FULL")
            and battery["plugged"].upper() != "UNPLUGGED"
            and read("termux-wifi-connectioninfo")["supplicant_state"].upper() == "COMPLETED")


def publish(runner, message):
    cache = runner.home / ".uclrcde-status"
    if cache.exists() and cache.read_text() == message:
        return
    repo = ["--repo", "someonee12345678-hue/workflows"]
    issues = runner._gh_json(["issue", "list", *repo, "--search", f'"{TITLE}" in:title',
                              "--json", "number,title"])
    number = next((i["number"] for i in issues if i["title"] == TITLE), None)
    action = ["edit", str(number)] if number else ["create", "--title", TITLE]
    runner._gh(["issue", *action, *repo, "--body", message])
    cache.write_text(message)


def launch(runner, script, lock):
    log = runner.home / ".uclrcde-start.log"
    with log.open("wb") as output:
        child = subprocess.Popen([sys.executable, str(script)], stdout=output,
                                 stderr=subprocess.STDOUT, start_new_session=True,
                                 pass_fds=(lock.fileno(),))
    try:
        for _ in range(150):
            with log.open("rb") as stream:
                startup = stream.read(4096).decode(errors="replace")
            if child.poll() is not None:
                if "No free port" in startup or "Cannot assign requested address" in startup:
                    return "Port failed to bind."
                return "Process failed during startup."
            for line in startup.splitlines():
                match = ADDRESS.fullmatch(line)
                if match and 0 < int(match[2]) <= 65535:
                    runner.legal_ready = f"{NOTICE}\n\nOpen in Chrome: {match[1]}"
                    runner.legal_child = child
                    return runner.legal_ready
            time.sleep(0.1)
        return "Process failed to report a listening port."
    finally:
        if getattr(runner, "legal_child", None) is not child and child.poll() is None:
            child.kill()
            child.wait()


def check(runner, force=False):
    import fcntl
    checkout = runner.repos_dir / "uclrcde"
    script = checkout / "code" / "uclrcde_start.py"
    child = getattr(runner, "legal_child", None)
    if child and child.poll() is not None:
        runner.legal_child = None
        return "Process stopped unexpectedly. Watchdog will retry."
    if child and not force:
        return runner.legal_status
    with (runner.home / ".uclrcde-lock").open("a+") as lock:
        if not child:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                # A server survived a runner restart and still owns the lock.
                with (runner.home / ".uclrcde-start.log").open() as stream:
                    for line in stream.read(4096).splitlines():
                        match = ADDRESS.fullmatch(line)
                        if match:
                            return f"{NOTICE}\n\nOpen in Chrome: {match[1]}"
                return "Process has not reported its port."
        return sync_and_start(runner, checkout, script, child, lock)


def sync_and_start(runner, checkout, script, child, lock):
    import fcntl
    if not eligible():
        return runner.legal_ready if child else "Waiting for Wi-Fi and charging."
    stage = "Pull" if (checkout / ".git").is_dir() else "Clone"
    try:
        runner.sync_repo("uclrcde")
    except Exception:
        return f"{stage} failed." + ("\n" + runner.legal_ready if child else "")
    if child:
        child.terminate()
        child.wait(timeout=5)
        runner.legal_child = None
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return launch(runner, script, lock)


def update(runner, force=False):
    try:
        message = check(runner, force)
    except Exception as error:
        message = f"Process or Termux power/Wi-Fi check failed ({type(error).__name__})."
    runner.legal_status = message
    try:
        publish(runner, message)
    except Exception as error:
        runner.log(f"UCLRCDE status issue failed ({type(error).__name__}): {message}")
    return message
