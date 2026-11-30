// Repositories and plugin resolution for the Android build.
//
// Two things here are not boilerplate.
//
// 1. resolutionStrategy maps the `com.android.*` plugin ids straight onto the
//    com.android.tools.build:gradle artifact. Normally Gradle's plugins {} DSL first
//    fetches a tiny "plugin marker" module, which lives only on dl.google.com — so on a
//    machine that cannot reach it, the build fails with "plugin not found in any of the
//    following sources", which reads like a wrong version number. Mapping the id directly
//    skips the marker and uses the artifact, which is also what every Gradle project did
//    before the plugins {} DSL existed, and what the Dioxus CLI still does. On a machine
//    that has built an Android app before, that artifact is often already in
//    ~/.gradle/caches — `doctor android` says which versions are, and
//    NATIVE_MIRROR_AGP_VERSION picks one.
//
// 2. The repository list can be extended from outside, for the same unreachable-repository
//    case:
//
//      NATIVE_MIRROR_MAVEN_MIRRORS=https://maven.myket.ir
//
//    ctrl sets it when you pass --maven-mirror. Mirrors are tried first and the real
//    repositories stay in the list after them, so a mirror missing an artifact costs
//    nothing.
//
// Gradle evaluates pluginManagement in an earlier pass than the rest of this file, so
// nothing declared at the top level is visible inside it. That is why the two env lookups
// are repeated rather than shared: a helper above pluginManagement fails to compile.

pluginManagement {
    repositories {
        for (mirror in (System.getenv("NATIVE_MIRROR_MAVEN_MIRRORS") ?: "").split(",")) {
            if (mirror.isNotBlank()) maven { url = uri(mirror.trim()) }
        }
        google()
        mavenCentral()
        gradlePluginPortal()
    }

    resolutionStrategy {
        eachPlugin {
            if (requested.id.id.startsWith("com.android")) {
                // Keep the default in step with AGP_PINNED in __ctrl__/lib/toolchain.py.
                val version = System.getenv("NATIVE_MIRROR_AGP_VERSION") ?: "8.7.3"
                useModule("com.android.tools.build:gradle:$version")
            }
        }
    }
}

dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        for (mirror in (System.getenv("NATIVE_MIRROR_MAVEN_MIRRORS") ?: "").split(",")) {
            if (mirror.isNotBlank()) maven { url = uri(mirror.trim()) }
        }
        google()
        mavenCentral()
    }
}

rootProject.name = "native-mirror-android"
include(":app")
