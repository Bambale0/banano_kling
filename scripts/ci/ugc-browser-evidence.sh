#!/usr/bin/env bash
# Observational command-level evidence, not a feature-level attestation.
set -euo pipefail

report=${UGC_BROWSER_EVIDENCE_PATH:-ugc-browser-evidence.jsonl}
if [[ -n ${GITHUB_WORKSPACE:-} ]]; then
  # Playwright's container user may differ from the checkout owner. Trust only
  # the CI checkout for this invocation; never change global Git configuration.
  sha=$(git -c safe.directory="$GITHUB_WORKSPACE" -C "$GITHUB_WORKSPACE" rev-parse HEAD)
  [[ $sha == "${GITHUB_SHA:?CI checkout SHA is required}" ]]
else
  sha=$(git rev-parse HEAD)
fi
[[ $sha =~ ^[0-9a-f]{40}$ ]]
printf '{"type":"session","sha":"%s"}\n' "$sha" > "$report"

run_case() {
  local id=$1 status=0
  shift
  [[ $id =~ ^[a-z0-9._-]+$ ]] || return 2
  "$@" || status=$?
  printf '{"type":"command","id":"%s","exit_code":%d}\n' "$id" "$status" >> "$report"
  return "$status"
}

run_case christmas-components npm test -- --runInBand components/christmas-theme.test.tsx components/mini-app-loader.test.tsx
run_case happywan-repeat npm test -- --runInBand __tests__/happywan-repeat.test.tsx --json --outputFile=ugc-happywan-repeat-jest.json
node -e 'const fs=require("fs");const cp=require("child_process");const p="ugc-happywan-repeat-jest.json";const r=JSON.parse(fs.readFileSync(p,"utf8"));const w=process.env.GITHUB_WORKSPACE;r.checkout_sha=process.env.GITHUB_SHA;r.source_blob=cp.execFileSync("git",["-c","safe.directory="+w,"-C",w,"rev-parse",r.checkout_sha+":frontend/miniapp-v0/__tests__/happywan-repeat.test.tsx"],{encoding:"utf8"}).trim();fs.writeFileSync(p,JSON.stringify(r,null,2)+"\n")'
run_case landing-login node e2e/landing-login.mjs
run_case payment-browser node e2e/payment-browser.mjs
run_case critical-flows node e2e/critical-flows.mjs
run_case reference-picker node e2e/reference-picker.mjs
run_case vk-chat-delivery node e2e/vk-chat-delivery.mjs
run_case trend-category-showcase node e2e/trend-category-showcase.mjs
run_case astro-reports node e2e/astro-reports.mjs
run_case astro-paid-reports node e2e/astro-paid-reports.mjs
run_case trend-share-clipboard node e2e/trend-share-clipboard.mjs
run_case hidden-repeat-prompt node e2e/hidden-repeat-prompt.mjs
run_case video-repeat-reference-slots node e2e/video-repeat-reference-slots.mjs
run_case bot-start-gate node e2e/bot-start-gate.mjs
run_case bot-start-media-targets node e2e/bot-start-media-targets.mjs
run_case bot-start-media-targets-native env BOT_WRITE_NATIVE_E2E=1 node e2e/bot-start-media-targets.mjs
run_case bot-start-genjutsu node e2e/bot-start-genjutsu.mjs
run_case creator-tariff node e2e/creator-tariff.mjs
run_case kling4 node e2e/kling4.mjs
printf '{"type":"complete","exit_code":0}\n' >> "$report"
