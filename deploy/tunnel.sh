#!/bin/sh
# Runs only in the RADIUS container network namespace. No host routing changes.
set -eu
ip link del efir0 2>/dev/null || true
ip link add dev efir0 type wireguard
trap 'ip link del efir0; exit 0' TERM INT
ip addr add 10.245.91.1/24 dev efir0
wg setconf efir0 /run/tunnel/wg.conf
ip link set mtu 1380 dev efir0
rule() { chain=$1; shift; iptables -C "$chain" "$@" 2>/dev/null || iptables -I "$chain" 1 "$@"; }
rule FORWARD -i efir0 -j DROP
rule FORWARD -o efir0 -j DROP
rule INPUT -i efir0 -j DROP
rule INPUT -i efir0 -d 10.245.91.1 -p icmp --icmp-type echo-request -j ACCEPT
rule INPUT -i efir0 -d 10.245.91.1 -p udp -m multiport --dports 1812,1813 -j ACCEPT
ip link set efir0 up
while :; do sleep 3600 & wait $!; done
