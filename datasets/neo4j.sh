#!/usr/bin/env bash
# Five Neo4j 5.26 copies of the datasets, one per database, on localhost.
#
#   datasets/neo4j.sh setup TARBALL DOWNLOADS   create the copies
#   datasets/neo4j.sh start|stop [DATASET ...]  start or stop them
#
# TARBALL: neo4j-community-5.26.0-unix.tar.gz. DOWNLOADS must contain
# wwc2019-50.dump, stackoverflow-50.dump, fincen-50.dump, icij.dump, and
# ILPG.cypher (see README.md). The copies go to $NEO4J_DIR (default
# ./neo4j), with a fresh password in $NEO4J_DIR/.neo4j_pw.
set -euo pipefail
NEO4J_DIR="${NEO4J_DIR:-neo4j}"
DATASETS=(wwc2019 stackoverflow fincen ilpg icij)
declare -A BOLT=([wwc2019]=7701 [stackoverflow]=7702 [fincen]=7703 [ilpg]=7704 [icij]=7705)
declare -A DUMP=([wwc2019]=wwc2019-50.dump [stackoverflow]=stackoverflow-50.dump [fincen]=fincen-50.dump [icij]=icij.dump)

configure() {   # localhost only, own ports, 8 GB heap and page cache
  local ds=$1 conf="$NEO4J_DIR/$1/conf/neo4j.conf" bolt=${BOLT[$1]}
  cat >> "$conf" <<CONF
server.default_listen_address=127.0.0.1
server.bolt.listen_address=127.0.0.1:$bolt
server.bolt.advertised_address=127.0.0.1:$bolt
server.http.listen_address=127.0.0.1:$((bolt + 100))
server.http.advertised_address=127.0.0.1:$((bolt + 100))
server.https.enabled=false
server.memory.heap.initial_size=4g
server.memory.heap.max_size=8g
server.memory.pagecache.size=8g
CONF
}

setup() {
  local tarball=$1 dl=$2
  mkdir -p "$NEO4J_DIR"
  [ -f "$NEO4J_DIR/.neo4j_pw" ] || (umask 077; openssl rand -hex 16 > "$NEO4J_DIR/.neo4j_pw")
  local pw; pw="$(cat "$NEO4J_DIR/.neo4j_pw")"
  for ds in "${DATASETS[@]}"; do
    local dst="$NEO4J_DIR/$ds"
    [ -d "$dst" ] && { echo "$ds exists, skipped"; continue; }
    mkdir -p "$dst"
    tar -xzf "$tarball" -C "$dst" --strip-components=1
    configure "$ds"
    "$dst/bin/neo4j-admin" dbms set-initial-password "$pw" > /dev/null
    if [ "$ds" = ilpg ]; then
      "$dst/bin/neo4j" start > /dev/null
      until "$dst/bin/cypher-shell" -a "bolt://127.0.0.1:${BOLT[$ds]}" -u neo4j -p "$pw" "RETURN 1" > /dev/null 2>&1; do sleep 5; done
      "$dst/bin/cypher-shell" -a "bolt://127.0.0.1:${BOLT[$ds]}" -u neo4j -p "$pw" -f "$dl/ILPG.cypher"
      "$dst/bin/neo4j" stop > /dev/null
    else
      local tmp; tmp="$(mktemp -d)"
      ln -s "$(realpath "$dl/${DUMP[$ds]}")" "$tmp/neo4j.dump"
      "$dst/bin/neo4j-admin" database load neo4j --from-path="$tmp" --overwrite-destination=true
      rm -rf "$tmp"
    fi
    echo "$ds ready on bolt port ${BOLT[$ds]}"
  done
}

case "${1:-}" in
  setup) setup "$2" "$3" ;;
  start|stop)
    cmd=$1; shift
    [ $# -gt 0 ] || set -- "${DATASETS[@]}"
    for ds in "$@"; do "$NEO4J_DIR/$ds/bin/neo4j" "$cmd"; done ;;
  *) sed -n '2,10p' "$0"; exit 1 ;;
esac
