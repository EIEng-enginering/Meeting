plugins {
    id("com.android.application")
    // The Flutter Gradle Plugin must be applied after the Android and Kotlin Gradle plugins.
    id("dev.flutter.flutter-gradle-plugin")
}

// Release signing. The key file is made once by the owner (tools/make_android_key.ps1) and kept outside the project.
// Its password is never written down here: tools/build_android.ps1 asks for it and passes it through the environment.
val signingStore = providers.environmentVariable("EIE_KEYSTORE").orNull?.let { file(it) }
val signingPassword = providers.environmentVariable("EIE_KEYSTORE_PASSWORD").orNull
val signingReady = signingStore?.isFile == true && !signingPassword.isNullOrEmpty()

android {
    namespace = "au.com.eieng.minutes"
    compileSdk = flutter.compileSdkVersion
    ndkVersion = flutter.ndkVersion

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    defaultConfig {
        applicationId = "au.com.eieng.minutes"
        // You can update the following values to match your application needs.
        // For more information, see: https://flutter.dev/to/review-gradle-config.
        // Stage 4.3 (owner decision S4-5): Android 12 (API 31) and later. Audio foreground services are stricter from Android 12/14; the test phone runs Android 16.
        minSdk = 31
        targetSdk = flutter.targetSdkVersion
        // Uses the version code from pubspec.yaml. When using split APKs, 1000 * ABI_VERSION
        // is added automatically by Flutter. (https://developer.android.com/studio/build/configure-apk-splits#configure-APK-versions)
        // You can force using the value of versionCode by specifying the `-P force-version-code-ignoring-abi=true`
        // flag during build.
        versionCode = flutter.versionCode
        versionName = flutter.versionName
    }

    signingConfigs {
        if (signingReady) create("release") {
            storeFile = signingStore
            storePassword = signingPassword
            keyAlias = "eie-minutes"
            keyPassword = signingPassword
        }
    }

    buildTypes {
        release {
            // Without the owner's key the build is signed with the debug key: for testing only, never to be given out.
            signingConfig = signingConfigs.getByName(if (signingReady) "release" else "debug")
        }
    }
}

kotlin {
    compilerOptions {
        jvmTarget = org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17
    }
}

flutter {
    source = "../.."
}
