#!/usr/bin/env bash
# Holt das TeamTalk-5-SDK für Android und legt es unter libs/android/ ab:
#   libs/android/TeamTalk5.jar
#   libs/android/jniLibs/<abi>/libTeamTalk5-jni.so
#
# Quelle: das Build-Artefakt "teamtalksdk-android" der offiziellen CI von
# BearWare/TeamTalk5 (Open Source, Lizenz: LICENSE.txt im BearWare-Repo).
# Benötigt die GitHub-CLI (gh) mit Anmeldung bzw. GH_TOKEN.
#
# Alternativ: TEAMTALK_ANDROID_SDK_ZIP=/pfad/zum/sdk.zip setzen (gleiche Struktur).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DEST="$ROOT/libs/android"
ABIS="${TEAMTALK_ANDROID_ABIS:-arm64-v8a armeabi-v7a}"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

ZIP="${TEAMTALK_ANDROID_SDK_ZIP:-}"
if [ -z "$ZIP" ]; then
  ID=$(gh api 'repos/BearWare/TeamTalk5/actions/artifacts?per_page=100&name=teamtalksdk-android' \
        --jq '[.artifacts[] | select(.expired == false)][0].id')
  if [ -z "$ID" ] || [ "$ID" = "null" ]; then
    echo "Kein aktuelles teamtalksdk-android-Artefakt bei BearWare/TeamTalk5 gefunden." >&2
    exit 1
  fi
  echo "Lade TeamTalk-Android-SDK (Artefakt $ID) …"
  gh api "repos/BearWare/TeamTalk5/actions/artifacts/$ID/zip" > "$WORK/sdk.zip"
  ZIP="$WORK/sdk.zip"
fi

FILES="Library/TeamTalkJNI/libs/TeamTalk5.jar"
for abi in $ABIS; do
  FILES="$FILES Library/TeamTalkJNI/libs/$abi/libTeamTalk5-jni.so"
done
# shellcheck disable=SC2086
unzip -q -o "$ZIP" $FILES -d "$WORK/x"

rm -rf "$DEST"
mkdir -p "$DEST/jniLibs"
cp "$WORK/x/Library/TeamTalkJNI/libs/TeamTalk5.jar" "$DEST/"
for abi in $ABIS; do
  mkdir -p "$DEST/jniLibs/$abi"
  cp "$WORK/x/Library/TeamTalkJNI/libs/$abi/libTeamTalk5-jni.so" "$DEST/jniLibs/$abi/"
done
echo "TeamTalk-Android-SDK bereit in $DEST:"
find "$DEST" -type f -exec ls -lh {} \; | awk '{print "  " $5 "  " $9}'
