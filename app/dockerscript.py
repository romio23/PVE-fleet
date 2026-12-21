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

wait_healthy() {
  # 0 = alles draait, 1 = iets start niet, 2 = nog niet klaar na ruim anderhalve minuut (geen reden om terug te draaien)
  n=0; badn=0; sleep "${PVEFLEET_WAIT:-8}"
  while :; do
    bad=0; pend=0
    for cid in $(docker ps -a -q --filter "label=com.docker.compose.project=$proj" 2>/dev/null); do
      st=$(docker inspect --format '{{.State.Status}} {{.State.ExitCode}} {{if .State.Health}}{{.State.Health.Status}}{{else}}-{{end}}' "$cid" 2>/dev/null) || continue
      case "$st" in
        "running 0 -"|"running 0 healthy"|"exited 0 "*) ;;
        "running 0 starting"|"created "*) pend=1 ;;
        *) bad=1; BADWHAT="$(docker inspect --format '{{.Name}}' "$cid" 2>/dev/null | sed 's|^/||') ($st)" ;;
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
  OLD="$TMP/$proj.old"; : > "$OLD"
  for im in $($DC -p "$proj" "$@" config --images 2>/dev/null | sort -u); do
    id=$(docker image inspect --format '{{.Id}}' "$im" 2>/dev/null)
    [ -n "$id" ] && echo "$im $id" >> "$OLD"
  done
  echo "[$proj] nieuwe images ophalen"
  out=$($DC -p "$proj" "$@" pull --ignore-buildable 2>&1); rc=$?
  case "$out" in *"unknown flag"*|*"unknown option"*|*"no such option"*|*"unrecognized arguments"*) out=$($DC -p "$proj" "$@" pull 2>&1); rc=$? ;; esac
  echo "$out" | tail -n 12
  [ $rc -eq 0 ] || { echo "PVEFLEET-DOCKER $proj fail de nieuwe images ophalen mislukte (niets is veranderd)"; return 1; }
  changed=0; [ -s "$OLD" ] || changed=1
  while read -r im id; do
    nid=$(docker image inspect --format '{{.Id}}' "$im" 2>/dev/null)
    [ "$nid" = "$id" ] || changed=1
  done < "$OLD"
  if [ $changed -eq 0 ]; then echo "PVEFLEET-DOCKER $proj current er was niets nieuws"; return 0; fi
  echo "[$proj] containers met een nieuwe image opnieuw starten"
  out=$($DC -p "$proj" "$@" up -d 2>&1); rc=$?
  echo "$out" | tail -n 15
  if [ $rc -eq 0 ]; then
    wait_healthy; hs=$?
  else
    hs=1; BADWHAT="docker compose up gaf foutcode $rc"
  fi
  if [ $hs -eq 0 ]; then echo "PVEFLEET-DOCKER $proj ok bijgewerkt en gestart"; return 0; fi
  if [ $hs -eq 2 ]; then echo "PVEFLEET-DOCKER $proj warn bijgewerkt, maar nog niet 'healthy' na anderhalve minuut; kijk even of de app werkt"; return 0; fi
  echo "[$proj] $BADWHAT start niet goed: terugdraaien naar de vorige images"
  while read -r im id; do docker tag "$id" "$im" 2>&1 | tail -n 2; done < "$OLD"
  $DC -p "$proj" "$@" up -d 2>&1 | tail -n 10
  echo "PVEFLEET-DOCKER $proj rollback $BADWHAT; de vorige images draaien weer. De gegevens van de app zijn niet teruggedraaid (een nieuwe versie kan de database al hebben aangepast)."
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
