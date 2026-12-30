"""Run the pinned, real JustDid Android verifier and Compose/DivKit registry tests.

Requires explicitly selected disposable CI emulator; never signs or trusts candidate
code, never modifies the Android repository, never installs a production package.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
import zipfile

ANDROID_COMMIT = "cbbb65646180ea2aefb51c7bf48889594223fac9"
APP = "com.zhouyp.justdid.visual"
TEST_APP = APP + ".test"
RUNNER = TEST_APP + "/androidx.test.runner.AndroidJUnitRunner"
CLASS = "com.zhouyp.justdid.ui.theme.RegistryCandidateTest"
TESTS = 3
METHODS = {
    "unsignedCandidateUsesRealAndroidVerifierAndBothAppearances",
    "light320NativeHomeAndDynamicDiary",
    "dark320NativeHomeAndDynamicDiary",
}


def passed_methods(output):
    """Require exact completed methods from AndroidJUnitRunner raw status bundles."""
    completed = []
    fields = {}
    for line in output.splitlines():
        if line.startswith("INSTRUMENTATION_STATUS: "):
            key, _, value = line.removeprefix("INSTRUMENTATION_STATUS: ").partition("=")
            fields[key] = value
        elif line.startswith("INSTRUMENTATION_STATUS_CODE: "):
            code = line.rsplit(": ", 1)[1].strip()
            if code == "0":
                if fields.get("class") != CLASS or fields.get("test") not in METHODS:
                    raise RuntimeError("Unexpected completed Android test")
                completed.append(fields["test"])
            elif code != "1":
                raise RuntimeError("Android test failed or skipped: " + code)
            fields = {}
    if (len(completed) != TESTS or set(completed) != METHODS or
        not re.search(r"OK\s*\(3 tests?\)", output) or
        "INSTRUMENTATION_CODE: -1" not in output or
        re.search(r"FAILURES!!!|INSTRUMENTATION_FAILED", output)):
        raise RuntimeError("Real Android instrumentation did not pass all three exact tests")
    return sorted(completed)


def collect_synthetic_ui_evidence(adb_path, serial, dest, *, runner=subprocess.run):
    # Only fixed filenames from the verified disposable test target.
    if not re.fullmatch(r"emulator-\d+",serial):
        raise ValueError("Explicit disposable emulator required for UI evidence")
    files=[]
    for mode in ("light","dark"):
        for state in ("offline","connected"):
            for ext in ("txt","png"):
                name=f"registry-{mode}-{state}.{ext}"
                try:
                    p=runner([str(adb_path),"-s",serial,"exec-out","run-as",APP,
                              "cat","files/"+name],stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                             timeout=15,check=False)
                    data=p.stdout
                    if p.returncode or not data or len(data)>8*1024*1024:
                        continue
                    if ext=="png" and (not data.startswith(b"\x89PNG\r\n\x1a\n") or not data.endswith(b"IEND\xaeB`\x82")):
                        continue
                    if ext=="txt":
                        data.decode("utf-8",errors="strict")
                    path=Path(dest)/name
                    with path.open("xb") as out:
                        out.write(data)
                    files.append({"name":name,"sha256":hashlib.sha256(data).hexdigest(),"bytes":len(data)})
                except (OSError,UnicodeError,subprocess.SubprocessError):
                    # Evidence is diagnostic, never changes test pass/fail or skips cleanup.
                    continue
    return files


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--package", required=True, type=Path)
    p.add_argument("--android-dir", required=True, type=Path,
                   help="Trusted Android repository containing the pinned commit (read-only source)")
    p.add_argument("--device", default=os.environ.get("ANDROID_SERIAL"),
                   help="Explicit disposable Android emulator serial, e.g. emulator-5554")
    p.add_argument("--report", required=True, type=Path)
    p.add_argument("--adb", default="adb")
    a = p.parse_args()
    report = a.report.resolve()
    report.parent.mkdir(parents=True, exist_ok=True)
    log = report.with_suffix(".log")
    result = {"status": "failed", "androidCommit": ANDROID_COMMIT, "testsExpected": TESTS,
              "packageSha256": None, "device": a.device, "log": log.name}
    stage = "arguments"
    installed = []
    def run(argv, cwd=None, timeout=300):
        with log.open("a", encoding="utf-8") as out:
            out.write("\n$ " + " ".join(map(str,argv)) + "\n")
            out.flush()
            proc = subprocess.run(list(map(str,argv)), cwd=cwd, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, timeout=timeout, text=True,
                                  encoding="utf-8", errors="replace", check=False)
            out.write(proc.stdout)
        if proc.returncode:
            raise RuntimeError(f"{argv[0]} exited {proc.returncode}")
        return proc.stdout

    def adb(*args, timeout=120):
        return run([a.adb, "-s", a.device, *args], timeout=timeout)

    try:
        log.write_text("",encoding="utf-8")
        if not a.package.is_file() or not 0 < a.package.stat().st_size <= 10*1024*1024:
            raise ValueError("Candidate file missing or outside Android archive limit")
        result["packageSha256"] = hashlib.sha256(a.package.read_bytes()).hexdigest()
        with zipfile.ZipFile(a.package) as candidate:
            if "manifest.sig" in candidate.namelist():
                raise ValueError("Registry input must be unsigned (no manifest.sig)")
        if not a.device or not re.fullmatch(r"emulator-\d+", a.device):
            raise ValueError("Explicit disposable emulator serial required; physical devices prohibited")
        stage = "emulator-preflight"
        if adb("shell","getprop","ro.kernel.qemu").strip() != "1":
            raise RuntimeError("Selected device is not an emulator")
        if adb("shell","getprop","sys.boot_completed").strip() != "1":
            raise RuntimeError("Emulator not booted")
        for package in (APP,TEST_APP):
            if ("package:"+package) in adb("shell","pm","list","packages",package).splitlines():
                raise RuntimeError("Refusing to overwrite an existing isolated package: "+package)
        stage = "pinned-source"
        with tempfile.TemporaryDirectory(prefix="justdid-registry-") as root:
            tmp = Path(root)
            checkout = tmp/"android"
            checkout.mkdir()
            archive = tmp/"source.tar"
            git = ["git","-C",str(a.android_dir.resolve())]
            actual = run(git+["rev-parse","--verify",ANDROID_COMMIT+"^{commit}"]).strip()
            if actual != ANDROID_COMMIT:
                raise RuntimeError("Pinned commit missing or mismatched")
            run(git+["archive","--format=tar","--output",str(archive),ANDROID_COMMIT])
            with tarfile.open(archive) as tar:
                for member in tar.getmembers():
                    path = Path(member.name)
                    if path.is_absolute() or ".." in path.parts or not (member.isfile() or member.isdir()):
                        raise RuntimeError("Unexpected source archive member")
                tar.extractall(checkout,filter="data")
            testroot = checkout/"app/src/androidTest"
            testfile = testroot/"java/com/zhouyp/justdid/ui/theme/RegistryCandidateTest.kt"
            assets = testroot/"assets/registry"
            if testfile.exists() or assets.exists():
                raise RuntimeError("Trusted overlay collision")
            testfile.parent.mkdir(parents=True,exist_ok=True)
            assets.mkdir(parents=True)
            shutil.copyfile(Path(__file__).parent/"android/RegistryCandidateTest.kt",testfile)
            shutil.copyfile(a.package,assets/"candidate.jdtheme")
            if hashlib.sha256((assets/"candidate.jdtheme").read_bytes()).hexdigest()!=result["packageSha256"]:
                raise RuntimeError("Candidate changed during copy")
            # Pin the upstream wrapper transport and official digest in the
            # isolated source only; the Android repository is not modified.
            wrapper_properties = checkout/"gradle/wrapper/gradle-wrapper.properties"
            props = wrapper_properties.read_text(encoding="utf-8")
            if "gradle-9.3.1-bin.zip" not in props:
                raise RuntimeError("Unexpected wrapper distribution for pinned Android commit")
            props = re.sub(r"(?m)^distributionUrl=.*$", lambda _: "distributionUrl=https\\://services.gradle.org/distributions/gradle-9.3.1-bin.zip", props)
            props = re.sub(r"(?m)^#?distributionSha256Sum=.*\n?", "", props)
            props = re.sub(r"(?m)^#?validateDistributionUrl=.*\n?", "", props)
            props += "\ndistributionSha256Sum=b266d5ff6b90eada6dc3b20cb090e3731302e553a27c5d3e4df1f0d76beaff06\nvalidateDistributionUrl=true\n"
            wrapper_properties.write_text(props,encoding="utf-8")
            stage = "gradle-build"
            wrapper = ["cmd","/c","gradlew.bat"] if os.name=="nt" else ["bash","gradlew"]
            run(wrapper+["--no-daemon","-PjdThemeVisualFixture=true","-PjdUseOfficialRepositories=true",":app:assembleDebug",":app:assembleDebugAndroidTest"],cwd=checkout,timeout=1800)
            stage = "install-isolated"
            for package,apk in [(APP,"app/build/outputs/apk/debug/app-debug.apk"),
                                (TEST_APP,"app/build/outputs/apk/androidTest/debug/app-debug-androidTest.apk")]:
                if "Success" not in adb("install",str(checkout/apk),timeout=180):
                    raise RuntimeError("APK installation failed")
                installed.append(package)
            if RUNNER+" (target="+APP+")" not in adb("shell","pm","list","instrumentation"):
                raise RuntimeError("Expected isolated instrumentation target absent")
            stage = "android-instrumentation"
            output = adb("shell","am","instrument","-w","-r","-e","class",CLASS,RUNNER,timeout=360)
            methods = passed_methods(output)
            result.update(status="passed", testsPassed=TESTS, methods=methods, verification="UNVERIFIED",
                          scopes=["Android package/runtime validator", "actual light 320dp DynamicHome/diary",
                                  "actual dark 320dp DynamicHome/diary"])
    except Exception as exc:
        result.update(status="failed", stage=stage, error=str(exc))
    finally:
        if stage=="android-instrumentation" and APP in installed:
            result["syntheticUiEvidence"]=collect_synthetic_ui_evidence(a.adb,a.device,report.parent)
        for package in reversed(installed):
            try:
                adb("uninstall",package)
            except Exception as exc:
                result.update(status="failed", stage="cleanup", error=str(exc))
        report.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(result,ensure_ascii=False))
    return 0 if result["status"]=="passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
