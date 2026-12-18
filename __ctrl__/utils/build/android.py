"""The Android client: Gradle over a handful of Java files, with no dependencies at all.

ctrl renders the manifest and the resources, writes mirror.properties for build.gradle.kts
to read, and calls gradlew. The Java package never changes, so the one generated source is
MirrorExtensions: the extensions a store's build carries (extensions/android/), or none.
"""

from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path

from lib import icons, signing
from lib.config import COLOR_MODES, build_app, is_light, load_app_file
from lib.paths import STATIC, client_dir
from lib.render import render_file, xml_text
from lib.shell import CTRL_NAME, die, echo, run, warn
from lib.toolchain import (
    ANDROID_MIN_SDK_TO_COMPILE,
    ANDROID_TARGET_SDK,
    adb_path,
    agp_version,
    android_build_tool,
    android_build_tools,
    android_compile_sdk,
    android_target_sdk,
    android_devices,
    android_env,
    android_jdk,
    android_platforms,
    android_sdk,
    google_maven_reachable,
    gradle_wrapper_version,
    java_version,
    maven_mirror_hint,
    offline_agp_candidates,
)
from utils.build.common import (
    Target,
    base_values,
    cleartext_allowed,
    devtools_on,
    extension_config,
    offline_page,
    rendered,
    report,
    user_agent,
)

CLIENT_DIR = client_dir("android")

ORIENTATION = {"any": "fullUser", "portrait": "portrait", "landscape": "landscape"}

GRADLE_TASK = {
    ("apk", False): "assembleRelease",
    ("apk", True): "assembleDebug",
    ("aab", False): "bundleRelease",
    ("aab", True): "bundleDebug",
}

ARTIFACT = {
    ("apk", False): Path("app/build/outputs/apk/release/app-release.apk"),
    ("apk", True): Path("app/build/outputs/apk/debug/app-debug.apk"),
    ("aab", False): Path("app/build/outputs/bundle/release/app-release.aab"),
    ("aab", True): Path("app/build/outputs/bundle/debug/app-debug.aab"),
}

# The values the google-services Gradle plugin would generate, which ctrl writes itself so
# that the plugin never enters this build.
FIREBASE_RESOURCES = (
    ("google_app_id", "client/client_info/mobilesdk_app_id"),
    ("gcm_defaultSenderId", "project_info/project_number"),
    ("default_web_client_id", "client/oauth_client/client_id"),
    ("google_api_key", "client/api_key/current_key"),
    ("google_crash_reporting_api_key", "client/api_key/current_key"),
    ("project_id", "project_info/project_id"),
    ("google_storage_bucket", "project_info/storage_bucket"),
)


def _app_dir(target: Target) -> Path:
    return target.source / "app"


def _generated(target: Target) -> Path:
    """android/app/.generated — where build.gradle.kts looks for everything."""
    folder = _app_dir(target) / ".generated"
    if folder.exists() and not target.keep:
        shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _deep_link_filters(hosts: list[str]) -> str:
    if not hosts:
        return "            <!-- no deep_link_hosts set for this app -->"
    lines = [
        '            <intent-filter android:autoVerify="true">',
        '                <action android:name="android.intent.action.VIEW" />',
        '                <category android:name="android.intent.category.DEFAULT" />',
        '                <category android:name="android.intent.category.BROWSABLE" />',
        '                <data android:scheme="https" />',
    ]
    lines += [f'                <data android:host="{xml_text(host)}" />' for host in hosts]
    lines.append("            </intent-filter>")
    return "\n".join(lines)


def _push_manifest(enabled: bool) -> str:
    if not enabled:
        return "        <!-- push is off for this app: no services, no Firebase -->"
    # Indented to sit inside <application> in the rendered manifest.
    return """        <service
            android:name="app.nativemirror.shell.MirrorPushService"
            android:exported="false">
            <intent-filter>
                <action android:name="com.google.firebase.MESSAGING_EVENT" />
            </intent-filter>
        </service>
        <meta-data
            android:name="com.google.firebase.messaging.default_notification_icon"
            android:resource="@drawable/ic_notification" />
        <meta-data
            android:name="com.google.firebase.messaging.default_notification_color"
            android:resource="@color/mirror_primary" />"""


def _extension_registry(target: Target, generated: Path) -> list[str]:
    """Write MirrorExtensions.java and return the source folders the extensions' Java lives in."""
    active = target.active_extensions()
    creates = ",\n".join(f"                new {item.manifest['class']}()" for item in active)
    body = f"new MirrorExtension[]{{\n{creates}\n        }}" if active else "new MirrorExtension[0]"
    folder = generated / "java" / "app" / "nativemirror" / "shell"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "MirrorExtensions.java").write_text(
        "// Written by native-mirror-ctrl for this build. Do not edit: it is overwritten and git-ignored.\n"
        "package app.nativemirror.shell;\n\n"
        "/** The extensions this build carries, from extensions/android/ of this copy. */\n"
        "final class MirrorExtensions {\n\n"
        "    private MirrorExtensions() {\n    }\n\n"
        "    static MirrorExtension[] create() {\n"
        f"        return {body};\n"
        "    }\n}\n",
        encoding="utf-8",
    )
    sources: list[str] = []
    for item in active:
        java = (item.folder / item.manifest.get("java", "java")).resolve()
        if not java.is_dir():
            raise die(f"{item.where}: no Java sources at {java}")
        if java.as_posix() not in sources:
            sources.append(java.as_posix())
    if active:
        echo(f"[android] extensions: {', '.join(f'{item.name} {item.version}'.strip() for item in active)}")
    return sources


def _extension_manifest(target: Target) -> tuple[str, str, str]:
    """The permissions, the <manifest> parts (such as <queries>) and the <application> parts the extensions add."""
    active = target.active_extensions()
    permissions: list[str] = []
    for item in active:
        for name in item.manifest.get("permissions", []):
            if name not in permissions:
                permissions.append(name)
    permission_xml = "\n".join(
        f'    <uses-permission android:name="{xml_text(name)}" />' for name in permissions
    ) or "    <!-- no extensions in this build -->"

    def fragments(key: str) -> list[str]:
        return [
            (item.folder / item.manifest[key]).read_text(encoding="utf-8").rstrip()
            for item in active
            if item.manifest.get(key)
        ]

    manifest_xml = "\n".join(fragments("manifest")) or "    <!-- no extension manifest entries in this build -->"
    application_xml = "\n".join(fragments("application")) or "        <!-- no extension components in this build -->"
    return permission_xml, manifest_xml, application_xml


def _string_array_items(hosts: list[str]) -> str:
    if not hosts:
        return "        <!-- none -->"
    return "\n".join(f"        <item>{xml_text(host)}</item>" for host in hosts)


def _dig(data: dict, path: str) -> str | None:
    """Pull a value out of google-services.json, stepping into the first client/array."""
    node: object = data
    for key in path.split("/"):
        if isinstance(node, list):
            if not node:
                return None
            node = node[0]
        if not isinstance(node, dict) or key not in node:
            return None
        node = node[key]
    if isinstance(node, list):
        node = node[0] if node else None
    return None if node is None else str(node)


def _firebase_resources(target: Target, generated: Path) -> None:
    """Turn the app's google-services.json into the resources Firebase reads at runtime."""
    source = STATIC / "google-services.json"
    if not source.is_file():
        source = _app_dir(target) / "google-services.json"
    if not source.is_file():
        raise die(
            f"{target.app.id!r} has \"push\": true but no google-services.json.\n"
            f"       Create a Firebase project, add an Android app with applicationId\n"
            f"       {target.app.bundle_id}, download google-services.json, and put it at\n"
            f"       assets/{target.app.id}/google-services.json\n"
            f"       Or build without push:  --set push=false"
        )

    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise die(f"cannot read {source}: {exc}") from None

    # Keep only the client entry whose package matches, so one file can serve many apps.
    clients = data.get("client", [])
    matching = [
        item
        for item in clients
        if _dig(item, "client_info/android_client_info/package_name") == target.app.bundle_id
    ]
    if not matching:
        packages = ", ".join(
            str(_dig(item, "client_info/android_client_info/package_name")) for item in clients
        )
        raise die(
            f"{source.name} has no Android app for {target.app.bundle_id}.\n"
            f"       It covers: {packages or '(none)'}\n"
            f"       Add that applicationId in the Firebase console, or set bundle_id to one of those."
        )
    scoped = {"project_info": data.get("project_info", {}), "client": matching}

    lines = ['<?xml version="1.0" encoding="utf-8"?>', "<resources>"]
    for name, path in FIREBASE_RESOURCES:
        value = _dig(scoped, path)
        if value:
            lines.append(
                f'    <string name="{name}" translatable="false">{xml_text(value)}</string>'
            )
    lines.append("</resources>")
    values = generated / "res" / "values"
    values.mkdir(parents=True, exist_ok=True)
    (values / "firebase.xml").write_text("\n".join(lines) + "\n", encoding="utf-8")
    echo(f"[android] Firebase values from {source}")


def _properties(
    target: Target, compile_sdk: int, plan: signing.Plan, extension_sources: list[str]
) -> dict[str, str]:
    app = target.app
    out = {
        "applicationId": app.bundle_id,
        "versionName": app.version,
        "versionCode": str(app.version_code),
        "compileSdk": str(compile_sdk),
        "targetSdk": str(android_target_sdk(compile_sdk)),
        "push": "true" if app.push else "false",
        "extensionSources": ";".join(extension_sources),
    }
    if not plan.is_debug:
        # A release signing config exists only when there is a real key to put in it.
        # Without one, build.gradle.kts falls back to the debug config and `build` warns.
        out["keystore"] = plan.keystore.as_posix()
        out["keyAlias"] = plan.alias
    return out


def _write_properties(generated: Path, values: dict[str, str]) -> None:
    lines = [
        "# Written by native-mirror-ctrl before each build. Do not edit:",
        "# it is overwritten and git-ignored. Change the app in __ctrl__/static/app.json.",
    ]
    lines += [f"{key}={value}" for key, value in values.items()]
    (generated / "mirror.properties").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_signing_properties(generated: Path, plan: signing.Plan) -> Path | None:
    """The password Gradle needs, written for one build and deleted the moment it ends.

    Gradle cannot ask for a password, and a command-line property would stand in every
    process list, so it travels in a file inside `.generated/`: git-ignored, wiped by the
    next build, and unlinked in a `finally` as soon as Gradle returns.
    """
    if plan.is_debug:
        return None
    path = generated / "signing.properties"
    lines = ["# Written for one build and deleted straight after. Never commit this."]
    lines += [f"{key}={value}" for key, value in plan.properties().items()]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return path


def _prepare(target: Target, plan: signing.Plan) -> tuple[dict[str, str], int]:
    sdk = android_sdk()
    if sdk is None:
        raise die("Android SDK not found. Run: native-mirror-ctrl doctor android")

    compile_sdk = android_compile_sdk(sdk)
    if compile_sdk is None:
        installed = ", ".join(str(level) for level in android_platforms(sdk)) or "(none)"
        raise die(
            f"no usable Android platform installed (found: {installed}).\n"
            f'       Install one:  sdkmanager "platforms;android-{ANDROID_TARGET_SDK}"'
        )
    if compile_sdk < ANDROID_TARGET_SDK:
        echo(
            f"[android] building against API {compile_sdk}, so targetSdk is {compile_sdk}; Google Play asks for "
            f"{ANDROID_TARGET_SDK}\n"
            f'           to get it:  sdkmanager "platforms;android-{ANDROID_TARGET_SDK}"'
        )

    env = android_env()
    generated = _generated(target)
    app = target.app

    values = base_values(target)
    permission_xml, manifest_xml, application_xml = _extension_manifest(target)
    values.update(
        {
            "app_name_xml": xml_text(app.name),
            "url_xml": xml_text(app.url),
            "user_agent_suffix_xml": xml_text(user_agent(target)),
            "internal_hosts_xml": _string_array_items(app.internal_hosts),
            "external_hosts_xml": _string_array_items(app.external_hosts),
            **{f"{mode}_bars": "true" if is_light(app.colors[mode]["surface"]) else "false" for mode in COLOR_MODES},
            "zoom": "true" if app.zoom else "false",
            "fullscreen": "true" if app.fullscreen else "false",
            "devtools": "true" if devtools_on(target) else "false",
            "dev": "true" if target.dev else "false",
            "kit_version": xml_text(str(values["kit_version"])),
            "store": xml_text(str(values["store"])),
            "push": "true" if app.push else "false",
            "cleartext": "true" if cleartext_allowed(target) else "false",
            "extension_permissions": permission_xml,
            "extension_manifest": manifest_xml,
            "extension_application": application_xml,
            "orientation": ORIENTATION[app.orientation],
            "deep_link_filters": _deep_link_filters(app.deep_link_hosts),
            "push_manifest": _push_manifest(app.push),
        }
    )

    render_file(_app_dir(target) / "mirror.xml.tmpl", generated / "res" / "values" / "mirror.xml", values)
    render_file(
        _app_dir(target) / "mirror_night.xml.tmpl", generated / "res" / "values-night" / "mirror_night.xml", values
    )
    render_file(
        _app_dir(target) / "AndroidManifest.xml.tmpl", generated / "AndroidManifest.xml", values
    )

    assets = generated / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    (assets / "offline.html").write_text(offline_page(app), encoding="utf-8")
    (assets / "extensions.json").write_text(extension_config(target), encoding="utf-8")
    extension_sources = _extension_registry(target, generated)

    # res/mipmap-*, the adaptive layers and the notification silhouette.
    icons.copy_tree(
        icons.ensure("android", app.icon, background=app.icon_background, app_id=app.id), generated
    )

    if app.push:
        _firebase_resources(target, generated)

    _write_properties(generated, _properties(target, compile_sdk, plan, extension_sources))
    return env, compile_sdk


def _repositories(target: Target, env: dict[str, str]) -> None:
    """Hand settings.gradle.kts any extra Maven repositories, and warn when it needs some.

    The Android Gradle plugin lives on dl.google.com, which is not served in every
    country. Finding that out from Gradle's own resolution error takes two minutes and
    reads like a missing version.
    """
    # settings.gradle.kts maps the com.android.* plugin ids onto this artifact, so no
    # plugin marker is ever fetched.
    env["NATIVE_MIRROR_AGP_VERSION"] = agp_version()

    mirrors = list(target.maven_mirrors)
    existing = env.get("NATIVE_MIRROR_MAVEN_MIRRORS", "").strip()
    if existing:
        mirrors = [*mirrors, *(part.strip() for part in existing.split(",") if part.strip())]

    echo(f"[android] Android Gradle plugin {env['NATIVE_MIRROR_AGP_VERSION']}")
    if mirrors:
        env["NATIVE_MIRROR_MAVEN_MIRRORS"] = ",".join(dict.fromkeys(mirrors))
        echo(f"[android] extra Maven repositories: {', '.join(dict.fromkeys(mirrors))}")
        return

    env.pop("NATIVE_MIRROR_MAVEN_MIRRORS", None)
    if google_maven_reachable() is False:
        echo("")
        echo(f"  warning: {maven_mirror_hint()}")
        echo("")


def _gradle(target: Target, env: dict[str, str], task: str) -> None:
    wrapper = target.source / ("gradlew.bat" if sys.platform == "win32" else "gradlew")
    if not wrapper.is_file():
        raise die(f"the Gradle wrapper is missing: {wrapper}")
    _repositories(target, env)
    args = [str(wrapper), task, "--console=plain"]
    run(args, cwd=target.source, env=env)


def _collect(target: Target) -> Path:
    produced = target.source / ARTIFACT[(target.fmt, target.dev)]
    if not produced.is_file():
        raise die(f"Gradle finished but {produced} is missing")
    out = target.fresh_out()
    suffix = "-debug" if target.dev else ""
    final = out / f"{target.app.product}-{target.app.version}{suffix}.{target.fmt}"
    shutil.copy2(produced, final)
    return final


def _signer_fingerprint(plan: signing.Plan) -> str | None:
    """The SHA-256 of the certificate a build signs with, read out of the keystore."""
    return signing.certificate_fingerprint(plan.keystore, plan.alias, plan.store_password)


def _verify(
    target: Target, plan: signing.Plan, artifact: Path, env: dict[str, str]
) -> str | None:
    """apksigner's verdict on what was just built, and the certificate it carries.

    Gradle has already signed it, so this is a check rather than a step - it catches an
    unsigned or half-signed APK here instead of on a phone. apksigner will not read an
    AAB, so for a bundle the keystore is read instead.
    """
    if target.fmt == "apk":
        apksigner = android_build_tool("apksigner")
        if apksigner is None:
            echo("[android] apksigner not installed; skipping the signature check")
        else:
            fingerprint = signing.apksigner_verify(apksigner, artifact, env)
            if fingerprint == "":
                raise die(
                    f"{artifact.name} does not verify as a signed APK. See for yourself:"
                    "\n"
                    f"       apksigner verify --print-certs \"{artifact}\""
                )
            if fingerprint:
                return fingerprint
    return _signer_fingerprint(plan)


def _signing_report(plan: signing.Plan, fingerprint: str | None) -> None:
    echo(f"  signed with {plan.label}")
    echo(f"  {plan.keystore}   alias {plan.alias}")
    if fingerprint:
        echo(f"  SHA-256  {fingerprint}")
    echo("")


def _assetlinks(target: Target, fingerprint: str | None, label: str) -> None:
    """Print the file the site must serve before App Links will open the app."""
    if not target.app.deep_link_hosts:
        return
    if not fingerprint:
        echo("[android] could not read the signing certificate; skipping the assetlinks hint")
        return

    document = [
        {
            "relation": ["delegate_permission/common.handle_all_urls"],
            "target": {
                "namespace": "android_app",
                "package_name": target.app.bundle_id,
                "sha256_cert_fingerprints": [fingerprint],
            },
        }
    ]
    echo("")
    echo(f"  App Links  ({label})")
    echo("  Serve this, then Android will open the app for those links:")
    for host in target.app.deep_link_hosts:
        echo(f"    https://{host}/.well-known/assetlinks.json")
    echo("")
    for line in json.dumps(document, indent=2).splitlines():
        echo(f"    {line}")
    echo("")


def _plan(target: Target) -> signing.Plan:
    """Which key this build signs with. --render compiles nothing, so it never asks."""
    if target.render_only:
        return signing.debug_plan()
    return signing.resolve(
        target.app.id,
        dev=target.dev,
        key=target.key,
        keystore=target.keystore,
        key_alias=target.key_alias,
        keystore_pass=target.keystore_pass,
    )


# --- commands ----------------------------------------------------------------------------------


def build(target: Target) -> Path:
    target.check()
    target.banner()

    plan = _plan(target)
    env, _ = _prepare(target, plan)
    if target.render_only:
        rendered(target, _app_dir(target) / ".generated")
        return _app_dir(target) / ".generated"
    if plan.is_debug:
        warn(
            "no release key: this build is signed with the DEBUG key."
            "\n"
            "         It installs and runs, but no store accepts it, and a phone holding"
            "\n"
            "         a properly signed copy refuses to update to it."
            "\n"
            f"         The key is made once, here:  {CTRL_NAME} keys init"
        )
    else:
        echo(f"[android] signing with {plan.label}: {plan.keystore}")

    secrets = _write_signing_properties(_app_dir(target) / ".generated", plan)
    try:
        _gradle(target, env, GRADLE_TASK[(target.fmt, target.dev)])
    finally:
        # The password was on disk for exactly as long as the build needed it.
        if secrets is not None:
            secrets.unlink(missing_ok=True)

    artifact = _collect(target)
    fingerprint = _verify(target, plan, artifact, env)
    signing.check_against_record(plan, fingerprint)
    report(target, artifact)
    _signing_report(plan, fingerprint)
    _assetlinks(target, fingerprint, plan.label)
    return artifact


def dev(target: Target) -> Path:
    target.banner()
    devices = android_devices()
    ready = [serial for serial, state in devices if state == "device"]
    if not ready:
        raise die(
            "no device or emulator attached.\n"
            "       Plug in a phone with USB debugging on, or start an emulator, then:\n"
            "         adb devices"
        )
    serial = target.device or ready[0]
    if serial not in ready:
        raise die(f"device {serial!r} is not attached. Attached: {', '.join(ready)}")
    if len(ready) > 1 and not target.device:
        echo(f"[android] {len(ready)} devices attached, using {serial} (pick with --device)")

    env, _ = _prepare(target, signing.debug_plan())
    _gradle(target, env, "assembleDebug")
    artifact = _collect(target)

    adb = adb_path()
    if adb is None:
        raise die("adb not found; cannot install. Run: native-mirror-ctrl doctor android")

    # A dev server on this machine is reachable from the phone only through a reverse
    # forward of the same port.
    match = re.match(r"https?://(?:localhost|127\.0\.0\.1)(?::(\d+))?", target.app.url)
    if match:
        port = match.group(1) or ("443" if target.app.url.startswith("https") else "80")
        echo(f"[android] adb reverse tcp:{port} -> this machine")
        run([str(adb), "-s", serial, "reverse", f"tcp:{port}", f"tcp:{port}"], env=env, check=False)

    run([str(adb), "-s", serial, "install", "-r", str(artifact)], env=env)
    run(
        [
            str(adb), "-s", serial, "shell", "am", "start",
            "-n", f"{target.app.bundle_id}/app.nativemirror.shell.MirrorActivity",
        ],
        env=env,
    )
    report(target, artifact)
    echo(f"  logs:  adb -s {serial} logcat --pid=$(adb -s {serial} shell pidof {target.app.bundle_id})")
    echo("")
    return artifact


def clean(target: Target) -> None:
    for folder in (_app_dir(target) / ".generated", target.source / "app" / "build", target.out):
        if folder.exists():
            shutil.rmtree(folder, ignore_errors=True)
            echo(f"removed {folder}")


def _signing_row() -> tuple[bool, str, str]:
    """What a release build would sign with, before it is run. Never a failure: an app
    that is only being sideloaded for a test is fine with the debug key."""
    try:
        app_id = build_app(load_app_file()).id
    except SystemExit:
        return (True, "signing", "no app configured yet")
    key_id = signing.default_key_id()
    keystore = signing.keystore_path(app_id, key_id)
    if not keystore.is_file():
        return (
            True,
            "signing",
            (
                f"no {key_id} key - a release would be DEBUG-signed."
                "\n"
                f"                      make it once:  {CTRL_NAME} keys init "
                f"--family {key_id}"
            ),
        )
    detail = f"{key_id} key: {keystore}"
    if not signing.store_password(key_id):
        detail += (
            "\n"
            f"                      {signing.password_var(key_id)} is not in "
            f"__ctrl__/.env, so a build stops to ask"
        )
    return (True, "signing", detail)


def doctor() -> list[tuple[bool, str, str]]:
    rows: list[tuple[bool, str, str]] = []

    sdk = android_sdk()
    rows.append(
        (
            sdk is not None,
            "Android SDK",
            str(sdk)
            if sdk
            else "set ANDROID_HOME, or install Android Studio / the command line tools",
        )
    )

    jdk = android_jdk(sdk)
    if jdk is None:
        rows.append(
            (False, "JDK 17+", "winget install -e --id EclipseAdoptium.Temurin.17.JDK")
        )
    else:
        version = java_version(jdk)
        rows.append(
            (
                version is None or version >= 17,
                "JDK 17+",
                f"{jdk}" + (f"  (Java {version})" if version else ""),
            )
        )

    if sdk is not None:
        levels = android_platforms(sdk)
        chosen = android_compile_sdk(sdk)
        rows.append(
            (
                chosen is not None and chosen >= ANDROID_MIN_SDK_TO_COMPILE,
                "platform",
                f"will build against API {chosen}, installed: "
                f"{', '.join(str(level) for level in levels) or '(none)'}"
                if chosen
                else f'sdkmanager "platforms;android-{ANDROID_TARGET_SDK}"',
            )
        )
        tools = android_build_tools(sdk)
        rows.append(
            (
                bool(tools),
                "build-tools",
                ", ".join(tools) if tools else 'sdkmanager "build-tools;35.0.0"',
            )
        )

        rows.append(_signing_row())

        wanted = agp_version()
        gradle = gradle_wrapper_version(CLIENT_DIR)
        detail = f"AGP {wanted}" + (f", Gradle wrapper {gradle}" if gradle else "")
        usable = offline_agp_candidates(gradle)
        if usable and wanted not in usable:
            detail += (
                "\n                      already cached, so it would need no network: "
                + ", ".join(usable)
                + f"\n                      use one with  NATIVE_MIRROR_AGP_VERSION={usable[-1]}"
            )
        elif wanted in usable:
            detail += " — cached, builds with no network"
        rows.append((True, "Gradle plugin", detail))

        reachable = google_maven_reachable()
        if reachable is None:
            rows.append((True, "Google Maven", "could not check (offline?)"))
        elif reachable:
            rows.append((True, "Google Maven", "dl.google.com reachable"))
        else:
            rows.append((False, "Google Maven", maven_mirror_hint()))

        adb = adb_path()
        if adb is None:
            rows.append((False, "adb", 'sdkmanager "platform-tools"'))
        else:
            devices = android_devices()
            ready = [serial for serial, state in devices if state == "device"]
            rows.append(
                (
                    True,
                    "adb",
                    f"{len(ready)} device(s) ready"
                    + (f": {', '.join(ready)}" if ready else " — needed only for `dev`"),
                )
            )

    return rows
