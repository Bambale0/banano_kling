#!/usr/bin/env bash
# The protected production operator workflow calls this exact deployed file.
# Stdin is private JSON. Only a coarse command result is printed on stdout.
set -Eeuo pipefail

project="${1:?project path required}"
release="${2:?exact deployed SHA required}"
[[ "$release" =~ ^[0-9a-f]{40}$ && "$(id -u)" == 0 ]] || exit 1
cd -- "$project"
[[ "$(git branch --show-current)" == tanyapi && "$(git rev-parse HEAD)" == "$release" ]] || exit 1
exec 9>/var/lock/banano-kling-production-deploy.lock
flock -w 20 9 || exit 1
[[ "$(git rev-parse HEAD)" == "$release" ]] || exit 1

container=banano-kling-bot
[[ "$(docker inspect --format '{{.State.Health.Status}} {{index .Config.Labels "org.opencontainers.image.revision"}}' "$container")" == "healthy $release" ]] || exit 1
[[ "$(docker inspect --format '{{.HostConfig.UsernsMode}}' "$container")" != host ]] || exit 1
[[ "$(docker exec --user 0 "$container" id -u)" == 0 ]] || exit 1
mapfile -t python_processes < <(docker top "$container" -eo user,comm | awk 'NR > 1 {print $1 " " $2}')
[[ "${#python_processes[@]}" == 1 && "${python_processes[0]}" == "10001 python" ]] || exit 1

data_dir="$(realpath -e -- "$project/data")"
[[ "$data_dir" == "$project/data" && -f "$data_dir/price.json" && ! -L "$data_dir/price.json" ]] || exit 1
mapfile -t running < <(docker ps -q)
[[ "${#running[@]}" -ge 1 ]] || exit 1
mounts="$(docker inspect --format '{"Name":{{json .Name}},"Mounts":{{json .Mounts}}}' "${running[@]}" | jq -sc .)"
jq -e --arg src "$data_dir" '
  map(. as $c | .Mounts[]? | . as $m | select($m.RW and
    ($m.Source == $src or ($src | startswith($m.Source + "/")) or ($m.Source | startswith($src + "/"))))
    | {name: $c.Name, source: $m.Source, dest: $m.Destination})
  == [{"name":"/banano-kling-bot","source":$src,"dest":"/app/data"}]
' <<<"$mounts" >/dev/null

marker="$data_dir/.nano3-operator-target"
pending=""
cleanup() {
  if [[ -n "$pending" ]]; then rm -f -- "$pending"; fi
  if [[ -f "$marker" && ! -L "$marker" && "$(stat -c '%u' -- "$marker")" == 0 ]]; then
    rm -f -- "$marker"
  fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
pending="$(mktemp "$data_dir/.nano3-operator-admission.XXXXXX")"
printf '%s\n' "$release" >"$pending"
chmod 0444 -- "$pending"
mv -fT -- "$pending" "$marker"
pending=""

# Requests and responses stay in memory and on stdin. The protected job is
# manually approved before "publish"; preview and CAS apply then run under the
# same host deploy lock. No rate, digest, or provider details reach GitHub logs.
request="$(head -c 4097)"
[[ "${#request}" -le 4096 ]] || exit 1
mode="$(jq -er '.action | select(. == "preview" or . == "publish" or . == "reconcile")' <<<"$request")"
if [[ "$mode" == reconcile ]]; then
  request="$(jq -ce --arg release "$release" '. + {release:$release}' <<<"$request")"
else
  request="$(jq -ce --arg release "$release" '. + {action:"preview", release:$release}' <<<"$request")"
fi
invoke() {
  printf '%s' "$1" | docker exec --user 0 -i "$container" python -B -m bot.services.nano_banana_3_operator
}
reply="$(invoke "$request")" || {
  echo "Nano Banana 3 operator command rejected; use protected diagnostics."
  exit 1
}
if [[ "$mode" == publish ]]; then
  digest="$(jq -er 'select(.status == "preview") | .preview | select(test("^[0-9a-f]{64}$"))' <<<"$reply")"
  apply="$(jq -ce --arg digest "$digest" '. + {action:"apply", preview:$digest}' <<<"$request")"
  reply="$(invoke "$apply")" || {
    echo "Nano Banana 3 operator apply rejected; check protected audit."
    exit 1
  }
fi
jq -er '
  .status | if . == "preview" or . == "applied" or . == "already_applied" or
       . == "reconciled_applied" or . == "reconciled_not_applied" then .
  else error("invalid operator result") end
' <<<"$reply"
