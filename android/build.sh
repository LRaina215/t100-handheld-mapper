#!/usr/bin/env bash
# Build with stock Android SDK tools and a JDK. No external dependencies.
set -eo pipefail
cd "$(dirname "$0")"
: "${ANDROID_HOME:?Set ANDROID_HOME to the Android SDK}"
: "${JAVA_HOME:?Set JAVA_HOME to the JDK}"
export PATH="$JAVA_HOME/bin:$PATH"
bt="$ANDROID_HOME/build-tools/${BUILD_TOOLS_VERSION:-36.1.0}"
api="$ANDROID_HOME/platforms/${ANDROID_PLATFORM:-android-36.1}/android.jar"
d=build
mkdir -p "$d/classes" "$d/dex"
javac -encoding UTF-8 --release 8 -classpath "$api" -d "$d/classes" app/src/main/java/dev/t100/scan/*.java
jar cf "$d/classes.jar" -C "$d/classes" .
"$bt/d8" --min-api 24 --lib "$api" --output "$d/dex" "$d/classes.jar"
"$bt/aapt2" compile --dir app/src/main/res -o "$d/resources.zip"
"$bt/aapt2" link -I "$api" -A app/src/main/assets --manifest app/src/main/AndroidManifest.xml -o "$d/base.apk" "$d/resources.zip"
(cd "$d/dex" && zip -q ../base.apk classes.dex)
"$bt/zipalign" -f 4 "$d/base.apk" "$d/aligned.apk"
key="${T100_KEYSTORE:-$HOME/.android/debug.keystore}"
if [[ ! -e "$key" ]];then mkdir -p "$(dirname "$key")";keytool -genkeypair -keystore "$key" -storepass android -alias androiddebugkey -keypass android -keyalg RSA -keysize 2048 -validity 10000 -dname "CN=Android Debug,O=Android,C=US";fi
"$bt/apksigner" sign --ks "$key" --ks-key-alias androiddebugkey --ks-pass pass:android --out "$d/T100-Scan.apk" "$d/aligned.apk"
"$bt/apksigner" verify "$d/T100-Scan.apk"
