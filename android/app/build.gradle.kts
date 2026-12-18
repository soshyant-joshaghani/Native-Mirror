// The Android client: one Activity, one WebView, and the secure channel to the page.
//
// Everything app-specific is read from .generated/mirror.properties, which ctrl renders
// before calling Gradle. The Java package never changes — only applicationId does — so
// the one generated source is MirrorExtensions, the list of the extensions a build carries.
//
// Dependencies: none. Not AndroidX, not Kotlin, not Compose. The `push` switch in
// apps.json is the one thing that adds any, and it adds exactly firebase-messaging.

import java.util.Properties

plugins {
    id("com.android.application")
}

val mirror = Properties().apply {
    val file = file(".generated/mirror.properties")
    if (file.exists()) file.inputStream().use { load(it) }
}

// Keystore passwords, written by ctrl just before this build and deleted the moment it
// ends. They are kept out of mirror.properties so that the file Gradle caches, prints and
// leaves behind never holds one.
val secrets = Properties().apply {
    val file = file(".generated/signing.properties")
    if (file.exists()) file.inputStream().use { load(it) }
}

fun setting(key: String, fallback: String): String = mirror.getProperty(key) ?: fallback
fun secret(key: String, fallback: String): String =
    secrets.getProperty(key) ?: mirror.getProperty(key) ?: fallback
fun flag(key: String): Boolean = setting(key, "false").toBoolean()

val pushEnabled = flag("push")

// Which platform to compile against. ctrl picks the best one installed on the machine and
// writes it here, so a build does not demand an SDK download that was never asked for.
val compileLevel = setting("compileSdk", "36").toInt()

android {
    // Fixed: it names the R class and nothing else. The installed identity is applicationId.
    namespace = "app.nativemirror.shell"
    compileSdk = compileLevel

    defaultConfig {
        applicationId = setting("applicationId", "app.nativemirror.shell")
        minSdk = 26
        targetSdk = setting("targetSdk", "36").toInt()
        versionCode = setting("versionCode", "1").toInt()
        versionName = setting("versionName", "0.1.0")
    }

    // Keeps the APK free of the language resources a mirror has no use for.
    androidResources {
        localeFilters += "en"
    }

    sourceSets.getByName("main") {
        manifest.srcFile(".generated/AndroidManifest.xml")
        java.directories.clear()
        // .generated/java holds MirrorExtensions, the list of the extensions this build carries; their sources
        // come from the copy's extensions/android/, only for a store whose entry says "extensions": true.
        java.directories += listOf("src/main/java", ".generated/java")
        if (pushEnabled) java.directories += "src/push/java"
        for (folder in setting("extensionSources", "").split(";")) {
            if (folder.isNotBlank()) java.directories += folder
        }
        res.directories.clear()
        res.directories += listOf("src/main/res", ".generated/res")
        assets.directories.clear()
        assets.directories += ".generated/assets"
    }

    // A release signing config only exists when ctrl resolved a real key (see
    // __ctrl__/lib/signing.py); otherwise the release build is signed with the debug key
    // and ctrl says so loudly.
    val keystorePath = setting("keystore", "")
    if (keystorePath.isNotEmpty()) {
        signingConfigs.create("release") {
            storeFile = file(keystorePath)
            storePassword = secret("keystorePassword", "")
            keyAlias = setting("keyAlias", "")
            keyPassword = secret("keyPassword", secret("keystorePassword", ""))
        }
    }

    buildTypes {
        getByName("release") {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro",
            )
            signingConfig =
                if (keystorePath.isNotEmpty()) signingConfigs.getByName("release")
                else signingConfigs.getByName("debug")
        }
        getByName("debug") {
            isMinifyEnabled = false
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    // No BuildConfig, no resource shrinking surprises, no Compose compiler.
    buildFeatures {
        buildConfig = false
        aidl = false
        shaders = false
    }

    packaging {
        resources.excludes += setOf("META-INF/*.version", "kotlin/**", "DebugProbesKt.bin")
    }
}

dependencies {
    // Deliberately empty unless the app asked for push. ctrl writes the Firebase values
    // into .generated/res itself, reading google-services.json — so there is no
    // google-services Gradle plugin in this build either.
    if (pushEnabled) {
        implementation("com.google.firebase:firebase-messaging:24.1.0")
    }
}
