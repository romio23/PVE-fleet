"""Het script dat in een VM of container draait om Docker Compose-projecten bij te werken.

Per compose-project (herkend aan de labels van de draaiende containers):
  1. de ID's van de huidige images onthouden;
  2. `docker compose pull`;
  3. is er niets nieuws, dan is het project klaar; anders `docker compose up -d` (alleen gewijzigde services worden vervangen);
  4. wachten tot de containers draaien (en 'healthy' zijn als ze een healthcheck hebben);
  5. start er iets niet (herstart steeds, stopt met een foutcode, 'unhealthy'), dan de oude images weer onder hun naam zetten
     en opnieuw `up -d` (terugdraaien). De gegevens van de app worden NIET teruggedraaid.
Containers die niet met compose zijn gestart (`docker run`) worden overgeslagen en gemeld. Er wordt niets verwijderd of opgeruimd.

Uitvoer die PVE Fleet leest: regels die beginnen met `PVEFLEET-DOCKER <project> <ok|current|skip|fail|rollback|warn> <tekst>`,
`PVEFLEET-FAIL <tekst>` en `PVEFLEET-OK`. Geen drie enkele aanhalingstekens achter elkaar in dit script (het staat in een Python-tekst).
"""

DOCKERUP_SH = r'''#!/bin/sh
# PVE Fleet: Docker Compose-projecten in deze gast bijwerken (pull + up -d), met terugdraaien als iets niet start.
export LC_ALL=C
command -v docker >/dev/null 2>&1 || { echo "PVEFLEET-FAIL Docker is niet geinstalleerd in deze gast"; exit 2; }
docker info >/dev/null 2>&1 || { echo "PVEFLEET-FAIL de Docker-dienst draait niet (of dit script mag hem niet gebruiken)"; exit 2; }
if docker compose version >/dev/null 2>&1; then DC="docker compose"
elif command -v docker-compose >/dev/null 2>&1; then DC="docker-compose"
else echo "PVEFLEET-FAIL docker compose is niet geinstalleerd in deze gast"; exit 2; fi
TMP=$(mktemp -d /tmp/pvefleet-dock.XXXXXX) || exit 2
trap 'rm -rf "$TMP"' EXIT
OKPATH='^/[A-Za-z0-9._/-]+$'
BADWHAT=""

containers_of() { docker ps -a -q --filter "label=com.docker.compose.project=$proj" --filter "label=com.docker.compose.oneoff=False" 2>/dev/null; }
state_of() { docker inspect --format '{{.State.Status}} {{.State.ExitCode}} {{if .State.Health}}{{.State.Health.Status}}{{else}}-{{end}}' "$1" 2>/dev/null; }
name_of() { docker inspect --format '{{.Name}}' "$1" 2>/dev/null | sed 's|^/||'; }

broken_already() {
  # 0 = er loopt nu al iets vast (herstart steeds, unhealthy of dead); twee keer kijken, want een herstart duurt maar even
  for round in 1 2; do
    for cid in $(containers_of); do
      st=$(state_of "$cid") || continue
      case "$st" in "restarting "*|*" unhealthy"|"dead "*) BADID=$cid; BADWHAT="$(name_of "$cid") ($st)"; return 0 ;; esac
    done
    [ $round -eq 1 ] && sleep "${PVEFLEET_WAIT:-8}"
  done
  return 1
}

show_log() {
  # de laatste regels van de container die niet start; het woord waaraan de uitslag wordt herkend, halen we eruit
  [ -n "$BADID" ] || return 0
  echo "[$proj] laatste logregels van $(name_of "$BADID"):"
  docker logs --tail 15 "$BADID" 2>&1 | tr -d '\r\013\014\034\035\036' | sed 's/PVEFLEET/PVE-FLEET/g; s/^/  log: /' | cut -c1-300
}

free_kb() {
  if [ -n "${PVEFLEET_FREE_KB:-}" ]; then echo "$PVEFLEET_FREE_KB"; return; fi
  root=$(docker info --format '{{.DockerRootDir}}' 2>/dev/null)
  for d in "${root:-/var/lib/docker}" /var/lib/containerd; do
    [ -d "$d" ] && df -Pk "$d" 2>/dev/null | awk 'NR==2 {print $4}'
  done | sort -n | head -n 1
}

short() {
  # de oorzaak staat meestal achteraan een lange foutregel: begin en eind bewaren
  awk '{ if (length($0) > 160) print substr($0, 1, 50) " ... " substr($0, length($0) - 99); else print }'
}

wait_healthy() {
  # 0 = alles draait, 1 = iets start niet, 2 = nog niet klaar na ruim anderhalve minuut (geen reden om terug te draaien)
  n=0; badn=0; sleep "${PVEFLEET_WAIT:-8}"
  while :; do
    bad=0; pend=0
    for cid in $(containers_of); do
      st=$(state_of "$cid") || continue
      case "$st" in
        "running 0 -"|"running 0 healthy"|"exited 0 "*) ;;
        "running 0 starting"|"created "*) pend=1 ;;
        *) bad=1; BADID=$cid; BADWHAT="$(name_of "$cid") ($st)" ;;
      esac
    done
    if [ $bad -eq 1 ]; then badn=$((badn+1)); [ $badn -ge 2 ] && return 1; else badn=0; [ $pend -eq 0 ] && return 0; fi
    n=$((n+1)); [ $n -ge 28 ] && return 2
    sleep "${PVEFLEET_POLL:-3}"
  done
}

update_project() {
  proj=$1; wd=$2; cfs=$3
  case "$proj" in ""|*[!A-Za-z0-9._-]*) echo "PVEFLEET-DOCKER ? skip ongeldige projectnaam"; return 0 ;; esac
  if ! echo "$wd" | grep -Eq "$OKPATH" || [ ! -d "$wd" ]; then echo "PVEFLEET-DOCKER $proj skip de map van dit project bestaat niet meer: $wd"; return 0; fi
  set --
  for f in $(echo "$cfs" | tr ',' ' '); do
    if echo "$f" | grep -Eq "$OKPATH" && [ -f "$f" ]; then set -- "$@" -f "$f"; fi
  done
  [ $# -gt 0 ] || { echo "PVEFLEET-DOCKER $proj skip het compose-bestand is niet gevonden"; return 0; }
  cd "$wd" || return 0
  if docker ps --filter "label=com.docker.compose.project=$proj" --format '{{.Image}}' 2>/dev/null | grep -Eq '(^|/)kasmweb/'; then
    echo "PVEFLEET-DOCKER $proj skip Kasm heeft een eigen upgradescript (upgrade.sh van Kasm); niet via Docker bijwerken"; return 0; fi
  BADID=""; BADWHAT=""
  # onthouden wat er echt draait (niet waar de tag nu naar wijst: die kan al verzet zijn door een eerdere download)
  OLD="$TMP/$proj.old"
  for cid in $(containers_of); do docker inspect --format '{{.Config.Image}} {{.Image}}' "$cid" 2>/dev/null; done | awk 'NF==2' | sort -u > "$OLD"
  # Alleen downloaden wat van een register komt. Een image die hier zelf gebouwd wordt (build:) bestaat nergens online, ook niet
  # voor andere services die dezelfde image gebruiken zonder eigen build: (anders: "pull access denied").
  $DC -p "$proj" "$@" config > "$TMP/$proj.cfg" 2> "$TMP/$proj.err" || { echo "PVEFLEET-DOCKER $proj fail het compose-bestand kan niet worden gelezen (niets is veranderd): $(grep -v '^$' "$TMP/$proj.err" | tail -n 1 | cut -c1-160)"; return 1; }
  awk '
    /^[^ ]/ { insvc = ($0 == "services:"); next }
    !insvc { next }
    /^  [^ ].*:$/ { s = $1; sub(/:$/, "", s); order[++n] = s; next }
    /^    build:/ { built[s] = 1; next }
    /^    image: / { v = $0; sub(/^    image: */, "", v); gsub(/"/, "", v); img[s] = v; next }
    END {
      for (i = 1; i <= n; i++) { s = order[i]; if (built[s] && img[s] != "") loc[img[s]] = 1 }
      for (i = 1; i <= n; i++) { s = order[i]; if (!built[s] && img[s] != "" && !(img[s] in loc)) print "pull " s " " img[s] }
      for (i = 1; i <= n; i++) { s = order[i]; if (built[s]) print "local " s }
    }' "$TMP/$proj.cfg" > "$TMP/$proj.svc"
  svcs=$(awk '$1=="pull" && $2 ~ /^[A-Za-z0-9._-]+$/ {print $2}' "$TMP/$proj.svc")
  note=""; grep -q "^local " "$TMP/$proj.svc" && note=" (zelf gebouwde images worden niet bijgewerkt)"
  if [ -z "$svcs" ]; then echo "PVEFLEET-DOCKER $proj skip er is niets te downloaden: dit project bouwt zijn images zelf"; return 0; fi
  if broken_already; then
    show_log
    echo "PVEFLEET-DOCKER $proj fail $BADWHAT draaide al niet goed voor het bijwerken; niet bijgewerkt (niets is veranderd)"; return 1; fi
  imgs=$(awk '$1=="pull" {print $3}' "$TMP/$proj.svc" | sort -u)
  free=$(free_kb); free=${free:-0}; low=""
  need=0; for im in $imgs; do sz=$(docker image inspect --format '{{.Size}}' "$im" 2>/dev/null); case "$sz" in ""|*[!0-9]*) ;; *) need=$((need + sz / 1024)) ;; esac; done
  if [ "$free" -gt 0 ] && [ "$free" -lt 1048576 ]; then
    echo "PVEFLEET-DOCKER $proj fail te weinig vrije schijfruimte: $((free / 1024)) MB vrij, minimaal 1024 MB nodig (niets is veranderd)"; return 1; fi
  if [ "$free" -gt 0 ] && [ "$free" -lt $((need + 524288)) ]; then
    low=" (weinig schijfruimte: $((free / 1024)) MB vrij, huidige images $((need / 1024)) MB)"
    echo "[$proj] let op: weinig schijfruimte, $((free / 1024)) MB vrij en de huidige images zijn $((need / 1024)) MB"; fi
  PRE="$TMP/$proj.pre"; : > "$PRE"
  for im in $imgs; do id=$(docker image inspect --format '{{.Id}}' "$im" 2>/dev/null); [ -n "$id" ] && echo "$im $id" >> "$PRE"; done
  echo "[$proj] nieuwe images ophalen"
  out=$($DC -p "$proj" "$@" pull $svcs 2>&1); rc=$?
  echo "$out" | grep -Ev '(Downloading|Extracting|Waiting|Verifying Checksum|Pulling fs layer|Download complete|Pull complete|Already exists)' | tail -n 12 | short
  if [ $rc -ne 0 ]; then
    why=$(echo "$out" | grep -Ei 'error|failed|denied|no space|not permitted|invalid argument' | tail -n 1 | short)
    echo "PVEFLEET-DOCKER $proj fail de nieuwe images ophalen mislukte (niets is veranderd)$low: ${why:-onbekende fout}"; return 1; fi
  changed=0; [ -s "$OLD" ] || changed=1
  for im in $imgs; do
    nid=$(docker image inspect --format '{{.Id}}' "$im" 2>/dev/null)
    # anders dan wat er draait, of anders dan voor deze download
    cat "$OLD" "$PRE" | awk -v n="$im" -v i="$nid" '$1==n && $2!=i {found=1} END {exit !found}' && changed=1
  done
  if [ $changed -eq 0 ]; then echo "PVEFLEET-DOCKER $proj current er was niets nieuws$note"; return 0; fi
  echo "[$proj] containers met een nieuwe image opnieuw starten"
  out=$($DC -p "$proj" "$@" up -d 2>&1); rc=$?
  echo "$out" | tail -n 15
  if [ $rc -eq 0 ]; then
    wait_healthy; hs=$?
  else
    hs=1; BADWHAT="docker compose up gaf foutcode $rc"
  fi
  if [ $hs -eq 0 ]; then echo "PVEFLEET-DOCKER $proj ok bijgewerkt en gestart$note"; return 0; fi
  if [ $hs -eq 2 ]; then echo "PVEFLEET-DOCKER $proj warn bijgewerkt, maar nog niet 'healthy' na anderhalve minuut; kijk even of de app werkt"; return 0; fi
  echo "[$proj] $BADWHAT start niet goed: terugdraaien naar de vorige images"
  show_log
  first=$BADWHAT; untagged=""
  while read -r im id; do
    cur=$(docker image inspect --format '{{.Id}}' "$im" 2>/dev/null)
    [ "$cur" = "$id" ] && continue
    [ -n "$cur" ] && echo "[$proj] de tag $im wees naar $cur en gaat terug naar $id"
    docker tag "$id" "$im" >/dev/null 2>&1 || untagged="$untagged $im"
  done < "$OLD"
  $DC -p "$proj" "$@" up -d --force-recreate 2>&1 | tail -n 10
  BADID=""; BADWHAT=""; wait_healthy; back=$?
  if [ -n "$untagged" ]; then
    echo "PVEFLEET-DOCKER $proj fail terugdraaien is NIET gelukt voor$untagged; zet de snapshot terug ($first startte niet)"
  elif [ $back -eq 1 ]; then
    show_log
    echo "PVEFLEET-DOCKER $proj fail terugdraaien heeft niet geholpen: $BADWHAT start nog steeds niet; zet de snapshot terug"
  elif [ $back -eq 2 ]; then
    echo "PVEFLEET-DOCKER $proj rollback $first; teruggedraaid, maar nog niet 'healthy': controleer of de app werkt. De gegevens zijn niet teruggedraaid."
  else
    echo "PVEFLEET-DOCKER $proj rollback $first; de vorige images draaien weer en alles is gestart. De gegevens van de app zijn niet teruggedraaid (een nieuwe versie kan de database al hebben aangepast)."
  fi
  return 1
}

docker ps --format '{{.Label "com.docker.compose.project"}}|{{.Label "com.docker.compose.project.working_dir"}}|{{.Label "com.docker.compose.project.config_files"}}' 2>/dev/null | sort -u | grep -v '^|' > "$TMP/projects"
docker ps --format '{{.Names}}|{{.Label "com.docker.compose.project"}}' 2>/dev/null | awk -F'|' '$2=="" {print $1}' > "$TMP/loose"
if [ ! -s "$TMP/projects" ] && [ ! -s "$TMP/loose" ]; then echo "PVEFLEET-FAIL er draaien geen Docker-containers in deze gast"; exit 2; fi
FAILED=0
while IFS='|' read -r p w c; do
  [ -n "$p" ] || continue
  update_project "$p" "$w" "$c" </dev/null || FAILED=1
done < "$TMP/projects"
while read -r nm; do
  [ -n "$nm" ] && echo "PVEFLEET-DOCKER $nm skip niet met docker compose gestart: zelf bijwerken (docker pull en opnieuw starten)"
done < "$TMP/loose"
[ $FAILED -eq 0 ] && echo "PVEFLEET-OK"
exit $FAILED
'''
